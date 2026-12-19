"""Create consistent SQLite snapshots without copying live database/WAL files."""
from __future__ import annotations

import ctypes
import errno
import os
import sqlite3
import tempfile
import time
from pathlib import Path


def _rename_noreplace(source_path: Path, destination_path: Path) -> None:
    """Atomically publish a file without replacing a destination that appeared meanwhile."""
    try:
        renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        raise OSError(errno.ENOSYS, "atomic no-replace rename is unavailable") from None
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    result = renameat2(-100, os.fsencode(source_path), -100, os.fsencode(destination_path), 1)
    if result != 0:  # RENAME_NOREPLACE
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(source_path), str(destination_path))


def _publish_snapshot(temporary_path: Path, destination_path: Path) -> None:
    """Prefer hard-link publication; use atomic no-replace rename where links are unavailable."""
    try:
        os.link(temporary_path, destination_path)
    except AttributeError:
        _rename_noreplace(temporary_path, destination_path)
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EPERM, errno.ENOSYS,
                             errno.EOPNOTSUPP, errno.ENOTSUP):
            raise
        _rename_noreplace(temporary_path, destination_path)


def create_sqlite_snapshot(source_path, destination_path, *, attempts=6,
                           busy_timeout_ms=30000, retry_delay=0.25):
    """Use SQLite's online backup API; never copy a live .db/.wal/.shm trio.

    The resulting file is a standalone, committed snapshot. Writers may continue
    using the source database while this function runs.
    """
    source_path = Path(source_path).expanduser().resolve()
    destination_path = Path(destination_path).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError("SQLite source database does not exist")
    if source_path == destination_path:
        raise ValueError("SQLite snapshot destination must differ from its source")
    if destination_path.exists():
        raise FileExistsError("SQLite snapshot destination already exists")
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
        raise ValueError("attempts must be a positive integer")

    destination_path.parent.mkdir(parents=True, exist_ok=True)
    last_error = None
    for attempt in range(attempts):
        source = target = None
        fd, temporary_name = tempfile.mkstemp(
            prefix="." + destination_path.name + ".", suffix=".snapshot.tmp",
            dir=str(destination_path.parent),
        )
        os.close(fd)
        temporary_path = Path(temporary_name)
        try:
            source = sqlite3.connect(str(source_path), timeout=busy_timeout_ms / 1000)
            source.execute("PRAGMA busy_timeout=%d" % busy_timeout_ms)
            source.execute("PRAGMA query_only=ON")
            target = sqlite3.connect(str(temporary_path), timeout=busy_timeout_ms / 1000)
            target.execute("PRAGMA busy_timeout=%d" % busy_timeout_ms)
            source.backup(target, pages=256, sleep=0.1)
            target.commit()
            result = target.execute("PRAGMA quick_check").fetchone()
            if result != ("ok",):
                raise RuntimeError("SQLite snapshot failed quick_check")
            target.close()
            target = None
            source.close()
            source = None
            if temporary_path.stat().st_size <= 0:
                raise RuntimeError("SQLite snapshot is unexpectedly empty")
            # Publish only a complete, validated file without overwriting a concurrent destination.
            _publish_snapshot(temporary_path, destination_path)
            try:
                directory_fd = os.open(
                    str(destination_path.parent),
                    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
                )
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
            return destination_path
        except sqlite3.OperationalError as exc:
            last_error = exc
            message = str(exc).lower()
            if "locked" not in message and "busy" not in message:
                raise
            if attempt + 1 >= attempts:
                break
            time.sleep(min(retry_delay * (2 ** attempt), 3.0))
        finally:
            for connection in (target, source):
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        pass
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass

    raise RuntimeError("Could not create a consistent SQLite snapshot after retries") from last_error
