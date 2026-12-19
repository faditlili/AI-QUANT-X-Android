"""Append-only API for data-lifecycle audit events.

The log is operational evidence, not a tamper-proof security boundary. This
module deliberately accepts only a small allowlist of non-secret metadata.
"""
from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import stat
import threading
from typing import Mapping

from .manager import PROTECTED_COMPONENTS


_ALLOWED_EVENTS = frozenset({
    "scan_completed", "candidate_skipped", "quarantine_completed",
    "restore_completed", "purge_completed", "operation_failed",
})
_ALLOWED_FIELDS = frozenset({
    "path", "category", "owner", "reason", "sha256", "size_bytes",
    "action", "status", "error_code",
})


class AuditLog:
    """Append JSONL records beneath an existing, explicitly supplied root."""

    def __init__(self, root: str | os.PathLike[str], relative_path: str):
        self.root = Path(root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("audit root must be an existing directory")
        if (not isinstance(relative_path, str) or not relative_path or
                "\x00" in relative_path or "\\" in relative_path):
            raise ValueError("invalid audit path")
        rel = Path(relative_path)
        raw_parts = relative_path.split("/")
        if (rel.is_absolute() or
                any(p in ("", ".", "..") for p in raw_parts)):
            raise ValueError("invalid audit path")
        if any(part.lower() in PROTECTED_COMPONENTS for part in rel.parts):
            raise ValueError("audit path is inside a protected location")
        current = self.root
        for part in rel.parts[:-1]:
            current = current / part
            if current.is_symlink() or not current.is_dir():
                raise ValueError("audit parent must be an existing real directory")
        self.path = self.root.joinpath(rel)
        if self.path.is_symlink():
            raise ValueError("audit file must not be a symlink")
        if self.path.exists() and not self.path.is_file():
            raise ValueError("audit destination must be a regular file")
        self._lock = threading.Lock()

    def append(self, event: str, details: Mapping[str, object] | None = None,
               *, now: datetime | None = None) -> dict:
        if not isinstance(event, str) or event not in _ALLOWED_EVENTS:
            raise ValueError("unsupported audit event")
        if details is None:
            details = {}
        if not isinstance(details, Mapping):
            raise TypeError("audit details must be a mapping")
        unknown = set(details) - _ALLOWED_FIELDS
        if unknown:
            raise ValueError("unsupported audit detail field")
        clean = {}
        for key, value in details.items():
            if not isinstance(key, str):
                raise ValueError("audit detail keys must be text")
            if value is not None and type(value) not in (str, int, float, bool):
                raise ValueError("audit detail values must be scalar")
            if isinstance(value, float) and (value != value or abs(value) == float("inf")):
                raise ValueError("audit detail numbers must be finite")
            clean[key] = value
        timestamp = now or datetime.now(timezone.utc)
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("audit timestamp must be timezone-aware")
        record = {
            "schema_version": 1,
            "timestamp": timestamp.astimezone(timezone.utc).isoformat(),
            "event": event,
            "details": clean,
        }
        payload = (json.dumps(record, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        if len(payload) > 16 * 1024:
            raise ValueError("audit record exceeds maximum size")
        # Fail closed rather than silently dropping the no-follow guarantees.
        if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
            raise OSError("secure filesystem flags are unavailable")
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
        flags |= getattr(os, "O_NONBLOCK", 0)
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        directory_flags |= getattr(os, "O_CLOEXEC", 0)
        with self._lock:
            # Resolve each parent from an open directory descriptor. This
            # prevents a swapped parent symlink from redirecting the append.
            parent_fd = os.open(self.root, directory_flags)
            fd = None
            try:
                for part in self.path.relative_to(self.root).parts[:-1]:
                    next_fd = os.open(part, directory_flags, dir_fd=parent_fd)
                    os.close(parent_fd)
                    parent_fd = next_fd
                leaf = self.path.relative_to(self.root).parts[-1]
                fd = os.open(leaf, flags, 0o600, dir_fd=parent_fd)
                # flock coordinates independent AuditLog objects and processes;
                # the in-process lock alone is not sufficient for JSONL framing.
                fcntl.flock(fd, fcntl.LOCK_EX)
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("audit destination must be a singly-linked regular file")
                view = memoryview(payload)
                while view:
                    written = os.write(fd, view)
                    if written <= 0:
                        raise OSError("audit append made no progress")
                    view = view[written:]
                os.fsync(fd)
            finally:
                if fd is not None:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    finally:
                        os.close(fd)
                os.close(parent_fd)
        return record
