"""Read-only phase-one lifecycle manager.

This module deliberately has no unlink, rename, shutil, or database mutation path.
Only explicitly registered runtime artifacts can be considered, and every run is
a deterministic dry-run report.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import errno
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import stat
from typing import Iterable


PROTECTED_COMPONENTS = frozenset({
    ".git", ".venv", "venv", "data", "datasets", "market_data",
    "training_data", "models", "model", "backups", "backup",
    "reports", "report", "experiments", "results", "logs_archive",
    "simulation", "paper", "ledger", "config", "secrets",
})
ALLOWED_CATEGORIES = frozenset({"cache", "temporary", "rotated_log"})


@dataclass(frozen=True)
class ArtifactRegistration:
    """An application-owned artifact explicitly registered by its producer.

    expires_at is an ISO-8601 UTC timestamp. Expiry is necessary but never
    sufficient: ownership, category, producer completion and lease state are
    independently required.
    """
    relative_path: str
    category: str
    owner: str
    producer_completed: bool
    expires_at: str
    active_lease: bool = False


class LifecycleManager:
    """Inspect a single explicitly configured runtime root without mutation."""

    def __init__(self, root: str | os.PathLike[str],
                 registrations: Iterable[ArtifactRegistration] = ()):
        self.root = Path(root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("lifecycle root must be an existing directory")
        self.registrations = tuple(registrations)
        for item in self.registrations:
            if not isinstance(item, ArtifactRegistration):
                raise TypeError("registrations must contain ArtifactRegistration values")
            if not isinstance(item.relative_path, str) or not item.relative_path:
                raise ValueError("relative_path must be non-empty text")
            if not isinstance(item.category, str):
                raise ValueError("category must be text")
            if not isinstance(item.owner, str):
                raise ValueError("owner must be text")
            if type(item.producer_completed) is not bool or type(item.active_lease) is not bool:
                raise ValueError("producer_completed and active_lease must be booleans")
            if not isinstance(item.expires_at, str) or not item.expires_at:
                raise ValueError("expires_at must be non-empty ISO-8601 text")
        paths = [item.relative_path for item in self.registrations]
        if len(paths) != len(set(paths)):
            raise ValueError("duplicate artifact registration")

    def _inspect_candidate(self, relative_path: str) -> tuple[dict | None, str | None]:
        """Open and hash a candidate through no-follow directory descriptors.

        The file is inspected through the same descriptor that was validated;
        no path-based reopen is used for size or checksum collection.
        """
        if (not relative_path or "\x00" in relative_path or
                relative_path.startswith("/") or "\\" in relative_path):
            return None, "invalid_relative_path"
        parts = relative_path.split("/")
        if any(part in ("", ".", "..") for part in parts):
            return None, "invalid_relative_path"
        if any(part.lower() in PROTECTED_COMPONENTS for part in parts):
            return None, "protected_path"
        if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
            return None, "secure_open_unavailable"

        directory_flags = (os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW |
                           getattr(os, "O_CLOEXEC", 0))
        file_flags = (os.O_RDONLY | os.O_NOFOLLOW |
                      getattr(os, "O_NONBLOCK", 0) |
                      getattr(os, "O_CLOEXEC", 0))
        parent_fd = None
        file_fd = None
        try:
            parent_fd = os.open(self.root, directory_flags)
            for part in parts[:-1]:
                entry = os.stat(part, dir_fd=parent_fd, follow_symlinks=False)
                if stat.S_ISLNK(entry.st_mode):
                    return None, "symlink_not_allowed"
                if not stat.S_ISDIR(entry.st_mode):
                    return None, "parent_not_directory"
                next_fd = os.open(part, directory_flags, dir_fd=parent_fd)
                os.close(parent_fd)
                parent_fd = next_fd

            leaf_entry = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
            if stat.S_ISLNK(leaf_entry.st_mode):
                return None, "symlink_not_allowed"
            file_fd = os.open(parts[-1], file_flags, dir_fd=parent_fd)
            before = os.fstat(file_fd)
            if not stat.S_ISREG(before.st_mode):
                return None, "not_regular_file"
            if before.st_nlink != 1:
                return None, "hardlink_not_allowed"

            digest = hashlib.sha256()
            while True:
                chunk = os.read(file_fd, 1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)

            after = os.fstat(file_fd)
            identity_before = (before.st_dev, before.st_ino, before.st_size,
                               before.st_mtime_ns, before.st_ctime_ns, before.st_nlink)
            identity_after = (after.st_dev, after.st_ino, after.st_size,
                              after.st_mtime_ns, after.st_ctime_ns, after.st_nlink)
            if identity_before != identity_after or after.st_nlink != 1:
                return None, "file_changed_during_scan"

            # Confirm the directory entry still names the inspected inode.
            current = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
            if (not stat.S_ISREG(current.st_mode) or
                    (current.st_dev, current.st_ino) != (after.st_dev, after.st_ino)):
                return None, "path_changed_during_scan"

            return {"size_bytes": after.st_size, "sha256": digest.hexdigest()}, None
        except FileNotFoundError:
            return None, "missing"
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return None, "symlink_not_allowed"
            return None, "stat_or_secure_open_failed"
        except ValueError:
            return None, "stat_or_secure_open_failed"
        finally:
            if file_fd is not None:
                os.close(file_fd)
            if parent_fd is not None:
                os.close(parent_fd)

    def plan(self, *, now: datetime | None = None) -> dict:
        """Return an inspect-only plan. This method never changes the filesystem."""
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        current = current.astimezone(timezone.utc)
        entries = []
        for item in sorted(self.registrations, key=lambda row: row.relative_path):
            record = asdict(item)
            record.update({"action": "keep", "reason": "not_eligible"})
            if item.category not in ALLOWED_CATEGORIES:
                record["reason"] = "category_not_allowed"
            elif not item.owner.strip():
                record["reason"] = "missing_owner"
            elif not item.producer_completed:
                record["reason"] = "producer_not_completed"
            elif item.active_lease:
                record["reason"] = "active_lease"
            else:
                try:
                    expiry = datetime.fromisoformat(item.expires_at.replace("Z", "+00:00"))
                    if expiry.tzinfo is None or expiry.utcoffset() is None:
                        raise ValueError("expiry must include timezone")
                    if expiry.astimezone(timezone.utc) > current:
                        record["reason"] = "retention_not_elapsed"
                    else:
                        inspection, reason = self._inspect_candidate(item.relative_path)
                        if reason is not None:
                            record["reason"] = reason
                        else:
                            record.update({
                                "action": "candidate_for_quarantine_review",
                                "reason": "registered_owned_expired_artifact",
                                **inspection,
                            })
                except (TypeError, ValueError, OSError):
                    record["reason"] = "invalid_expiry_or_unreadable"
            entries.append(record)
        return {
            "mode": "dry_run",
            "mutations_performed": False,
            "root": str(self.root),
            "generated_at": current.isoformat(),
            "entries": entries,
            "candidate_count": sum(e["action"] == "candidate_for_quarantine_review" for e in entries),
        }
