"""Crash-recoverable publication of complete training-data export generations.

Exporters build and validate a sibling staging directory while holding an inter-process
lock. The completed directory is then published with same-filesystem renames. Existing
files are hard-linked into staging (copied when hard links are unavailable), so unknown
user files remain present and unchanged. A previous generation is retained only across
the brief publication window and restored automatically if a process dies mid-swap.
"""
from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import json
import os
import shutil
import stat
import tempfile
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Callable, TypeVar

T = TypeVar("T")


def _fsync_directory(path: Path) -> None:
    """Best-effort directory durability; unsupported filesystems must not undo a publish."""
    try:
        fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass



def _exchange_directories(left: Path, right: Path) -> bool:
    """Atomically exchange two sibling directories when Linux renameat2 is available."""
    try:
        renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        return False
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    result = renameat2(-100, os.fsencode(left), -100, os.fsencode(right), 2)  # RENAME_EXCHANGE
    if result == 0:
        return True
    error = ctypes.get_errno()
    if error in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP, errno.ENOTSUP):
        return False
    raise OSError(error, os.strerror(error), str(left), str(right))

def _clone_tree(source: Path, destination: Path) -> None:
    """Clone regular files without following links; preserve unknown files."""
    for entry in os.scandir(source):
        src = Path(entry.path)
        dst = destination / entry.name
        info = entry.stat(follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            raise RuntimeError("export directory contains a symlink; refusing unsafe generation copy")
        if stat.S_ISDIR(info.st_mode):
            dst.mkdir(mode=stat.S_IMODE(info.st_mode))
            _clone_tree(src, dst)
            shutil.copystat(src, dst, follow_symlinks=False)
        elif stat.S_ISREG(info.st_mode):
            try:
                os.link(src, dst, follow_symlinks=False)
            except (OSError, AttributeError):
                # Some platforms (including Android/Termux) do not expose hard links.
                # A regular copy preserves the existing export contents safely.
                shutil.copy2(src, dst, follow_symlinks=False)
        else:
            raise RuntimeError("export directory contains a non-regular file; refusing generation copy")


def _validate_generation(root: Path) -> None:
    """Verify every manifest and every referenced partition before publication."""
    manifests = root / "manifests"
    if not manifests.exists():
        raise RuntimeError("export generation did not produce a manifests directory")
    if manifests.is_symlink() or not manifests.is_dir():
        raise RuntimeError("export generation manifests directory is unsafe")
    found = 0
    for manifest_path in sorted(manifests.glob("*_manifest.json")):
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise RuntimeError("export generation contains an unsafe manifest")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeError("export generation contains an unreadable manifest") from None
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
            raise RuntimeError("export generation manifest has an invalid structure")
        if type(manifest.get("total_rows")) is not int or manifest["total_rows"] < 0:
            raise RuntimeError("export generation manifest has invalid total_rows")
        seen = set()
        rows = 0
        for item in manifest["files"]:
            if not isinstance(item, dict):
                raise RuntimeError("export generation manifest contains an invalid file entry")
            relative = item.get("path")
            if not isinstance(relative, str):
                raise RuntimeError("export generation manifest path must be text")
            rel = PurePosixPath(relative)
            if (rel.is_absolute() or not rel.parts or ".." in rel.parts or "." in rel.parts
                    or rel.as_posix() != relative or "\\" in relative):
                raise RuntimeError("export generation manifest contains an unsafe path")
            if relative in seen:
                raise RuntimeError("export generation manifest contains duplicate paths")
            seen.add(relative)
            target = root.joinpath(*rel.parts)
            parent = root
            for part in rel.parts[:-1]:
                parent = parent / part
                if parent.is_symlink() or not parent.is_dir():
                    raise RuntimeError("export generation references a missing or unsafe partition")
            if (not target.is_file() or target.is_symlink()
                    or not target.resolve().is_relative_to(root.resolve())):
                raise RuntimeError("export generation references a missing or unsafe partition")
            size = target.stat().st_size
            declared_size, declared_rows = item.get("bytes"), item.get("rows")
            expected_hash = item.get("sha256")
            if (type(declared_size) is not int or declared_size <= 0 or size != declared_size
                    or type(declared_rows) is not int or declared_rows <= 0
                    or not isinstance(expected_hash, str) or len(expected_hash) != 64):
                raise RuntimeError("export generation partition metadata is invalid")
            digest = hashlib.sha256()
            with target.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != expected_hash:
                raise RuntimeError("export generation partition checksum mismatch")
            rows += declared_rows
        if rows != manifest["total_rows"]:
            raise RuntimeError("export generation manifest row total does not match partitions")
        found += 1
    if not found:
        raise RuntimeError("export generation did not produce a recognized manifest")


def _recover_previous(root: Path, parent: Path, prefix: str) -> None:
    backups = sorted(parent.glob(prefix + ".previous-*"), key=lambda item: item.name, reverse=True)
    if not root.exists() and backups:
        candidate = backups[0]
        if candidate.is_symlink() or not candidate.is_dir():
            raise RuntimeError("interrupted export backup is unsafe; manual recovery is required")
        os.replace(candidate, root)
        _fsync_directory(parent)


def publish_export_directory(output_dir: str | os.PathLike[str],
                             build: Callable[[Path], T]) -> T:
    """Build a full generation and atomically publish it, serializing all exporters."""
    requested = Path(output_dir).expanduser()
    if requested.name in ("", ".", ".."):
        raise ValueError("export output must name a dedicated directory; refusing to replace its parent")
    parent = requested.parent.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    root = parent / requested.name
    if root.is_symlink():
        raise RuntimeError("export output directory must not be a symlink")
    prefix = "." + root.name + ".export"
    lock_path = parent / (prefix + ".lock")
    lock_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    lock_fd = os.open(str(lock_path), lock_flags, 0o600)
    lock_info = os.fstat(lock_fd)
    if not stat.S_ISREG(lock_info.st_mode) or lock_info.st_nlink != 1:
        os.close(lock_fd)
        raise RuntimeError("export lock path is not a private regular file")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        _recover_previous(root, parent, prefix)
        if root.exists() and not root.is_dir():
            raise RuntimeError("export output path exists and is not a directory")
        stage = Path(tempfile.mkdtemp(prefix=prefix + ".staging-", dir=str(parent)))
        backup = None
        try:
            if root.exists():
                _clone_tree(root, stage)
                shutil.copystat(root, stage, follow_symlinks=False)
            result = build(stage)
            _validate_generation(stage)
            # Flush the complete generation before changing the visible directory.
            for current, dirs, files in os.walk(stage, topdown=False, followlinks=False):
                current_path = Path(current)
                for name in dirs:
                    directory_path = current_path / name
                    if directory_path.is_symlink() or not directory_path.is_dir():
                        raise RuntimeError("export generation contains an unsafe directory")
                for name in files:
                    file_path = current_path / name
                    if file_path.is_symlink() or not file_path.is_file():
                        raise RuntimeError("export generation contains an unsafe file")
                    fd = os.open(str(file_path), os.O_RDONLY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                _fsync_directory(current_path)
            if root.exists() and _exchange_directories(stage, root):
                # One kernel operation switches readers from the old complete tree
                # to the new complete tree; stage now names the previous generation.
                _fsync_directory(parent)
                backup = stage
            else:
                if root.exists():
                    backup = parent / (prefix + ".previous-" + str(time.time_ns()) + "-" + uuid.uuid4().hex)
                    os.replace(root, backup)
                    _fsync_directory(parent)
                try:
                    os.replace(stage, root)
                    _fsync_directory(parent)
                except BaseException:
                    if backup is not None and backup.exists() and not root.exists():
                        os.replace(backup, root)
                        _fsync_directory(parent)
                    raise
            # The new generation contains the complete prior tree plus updates.
            # Removing this temporary rollback copy cannot remove unknown files.
            if backup is not None:
                try:
                    shutil.rmtree(backup)
                    _fsync_directory(parent)
                except OSError:
                    # A valid new generation is already visible; leave the backup
                    # for inspection rather than report a false export failure.
                    pass
            return result
        except BaseException:
            if stage.exists():
                try:
                    shutil.rmtree(stage)
                except OSError:
                    pass
            raise
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)
