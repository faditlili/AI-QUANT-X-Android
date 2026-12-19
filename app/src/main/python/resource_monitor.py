"""Lightweight resource snapshot for Linux/Android/Termux/Railway (reads /proc, no extra dependencies)."""
import os
import shutil


def parse_meminfo(text):
    out = {}
    for line in text.splitlines():
        parts = line.replace(":", " ").split()
        if len(parts) >= 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])                     # kB
    return out


def parse_rss_mb(status_text):
    for line in status_text.splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            if len(parts) < 2:
                return None
            try:
                value = int(parts[1])
            except (TypeError, ValueError, OverflowError):
                return None
            return value / 1024.0 if value >= 0 else None
    return None


def snapshot(db_path=None, proc="/proc"):
    """Never raises: any value that cannot be read is None (Android restricts parts of /proc)."""
    snap = {"mem_available_mb": None, "mem_total_mb": None, "process_rss_mb": None, "load_1m": None,
            "disk_free_mb": None, "db_size_mb": None, "status": "UNKNOWN"}
    try:
        with open(os.path.join(proc, "meminfo")) as f:
            m = parse_meminfo(f.read())
        if "MemAvailable" in m:
            snap["mem_available_mb"] = round(m["MemAvailable"] / 1024.0, 1)
        if "MemTotal" in m:
            snap["mem_total_mb"] = round(m["MemTotal"] / 1024.0, 1)
    except (OSError, ValueError):
        pass
    try:
        with open(os.path.join(proc, "self", "status")) as f:
            rss = parse_rss_mb(f.read())
        snap["process_rss_mb"] = None if rss is None else round(rss, 1)
    except (OSError, ValueError):
        pass
    try:
        snap["load_1m"] = round(os.getloadavg()[0], 2)
    except (OSError, AttributeError):
        pass
    try:
        target = os.path.dirname(db_path) if db_path and os.path.dirname(db_path) else "."
        snap["disk_free_mb"] = round(shutil.disk_usage(target).free / 1048576.0, 1)
        if db_path and os.path.exists(db_path):
            snap["db_size_mb"] = round(os.path.getsize(db_path) / 1048576.0, 2)
    except OSError:
        pass
    avail, free = snap["mem_available_mb"], snap["disk_free_mb"]
    if avail is None and free is None:
        snap["status"] = "UNKNOWN"
    elif (avail is not None and avail < 200) or (free is not None and free < 100):
        snap["status"] = "CRITICAL"
    elif (avail is not None and avail < 500) or (free is not None and free < 500):
        snap["status"] = "LOW"
    else:
        snap["status"] = "OK"
    return snap
