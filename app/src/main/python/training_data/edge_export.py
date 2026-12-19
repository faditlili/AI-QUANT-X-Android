"""Read-only export of allowlisted public EdgeStore observations.

The earliest-availability timestamp is retained verbatim for point-in-time research.
No account, position, credential, or private user data is accepted or exported.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from edge.client import PERIOD_MS

EDGE_KINDS = frozenset({
    "oi_now", "oi_hist", "ls_global_account", "ls_top_account",
    "ls_top_position", "taker", "premium", "funding_hist", "cvd", "liq",
})
EDGE_COLUMNS = ("kind", "symbol", "period", "ts", "available_at", "uid", "payload")
SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,20}$")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def export_edge_data(db_path: str | os.PathLike[str], output_dir: str | os.PathLike[str]) -> dict:
    """Publish a complete, verified Edge export generation."""
    from .atomic_export import publish_export_directory
    return publish_export_directory(
        output_dir, lambda staging: _export_edge_data_generation(db_path, staging)
    )


def _export_edge_data_generation(db_path: str | os.PathLike[str],
                                  output_dir: str | os.PathLike[str]) -> dict:
    """Export allowlisted EdgeStore rows into deterministic UTC-month gzip partitions."""
    source = Path(db_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError("Edge database does not exist: %s" % source)
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    uri = source.as_uri() + "?mode=ro"
    reader = sqlite3.connect(uri, uri=True, timeout=30)
    reader.row_factory = sqlite3.Row
    reader.execute("PRAGMA query_only=ON")
    reader.execute("BEGIN")
    files = []
    try:
        check = reader.execute("PRAGMA quick_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError("Edge database failed SQLite quick_check")
        columns = {row[1] for row in reader.execute("PRAGMA table_info(edge_series)")}
        if not set(EDGE_COLUMNS).issubset(columns):
            raise ValueError("Edge database schema is missing required public observation columns")
        cursor = reader.execute(
            "SELECT kind,symbol,period,ts,available_at,uid,payload FROM edge_series "
            "WHERE kind IN (%s) ORDER BY kind,symbol,period,ts,uid"
            % ",".join("?" for _ in EDGE_KINDS),
            tuple(sorted(EDGE_KINDS)),
        )
        active = None

        def finish(state):
            if state is None:
                return
            state["text"].flush()
            state["text"].detach()
            state["compressed"].close()
            state["raw"].close()
            os.replace(state["temp_name"], state["target"])
            files.append({
                "path": state["relative"].as_posix(),
                "sha256": _sha256(state["target"]),
                "bytes": state["target"].stat().st_size,
                "rows": state["rows"],
                "kind": state["kind"],
                "symbol": state["symbol"],
                "period": state["period"],
                "month_utc": state["month"],
                "first_ts_ms": state["first_ts"],
                "last_ts_ms": state["last_ts"],
                "first_available_at_ms": state["first_available"],
                "last_available_at_ms": state["last_available"],
            })

        def start(kind, symbol, period, month):
            import io
            period_dir = period or "none"
            relative = Path("edge_data") / kind / symbol / period_dir / (month + ".csv.gz")
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
            )
            os.close(fd)
            raw = open(temp_name, "wb")
            compressed = gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0)
            text = io.TextIOWrapper(compressed, encoding="utf-8", newline="", write_through=True)
            writer = csv.writer(text, lineterminator="\n")
            writer.writerow(EDGE_COLUMNS)
            return {
                "kind": kind, "symbol": symbol, "period": period, "month": month,
                "relative": relative, "target": target, "temp_name": temp_name,
                "raw": raw, "compressed": compressed, "text": text, "writer": writer,
                "rows": 0, "first_ts": None, "last_ts": None,
                "first_available": None, "last_available": None,
            }

        try:
            while True:
                batch = cursor.fetchmany(5000)
                if not batch:
                    break
                for record in batch:
                    kind, symbol, period = record["kind"], record["symbol"], record["period"]
                    if not isinstance(kind, str):
                        raise ValueError("Edge archive kind must be text")
                    if kind not in EDGE_KINDS:
                        continue
                    if not isinstance(symbol, str) or not SYMBOL_RE.fullmatch(symbol):
                        raise ValueError("Edge archive contains an invalid symbol")
                    if not isinstance(period, str) or (period and period not in PERIOD_MS):
                        raise ValueError("Edge archive contains an unsupported period")
                    ts, available = record["ts"], record["available_at"]
                    if (isinstance(ts, bool) or not isinstance(ts, int)
                            or isinstance(available, bool) or not isinstance(available, int)
                            or ts <= 0 or available < ts):
                        raise ValueError("Edge archive contains invalid point-in-time timestamps")
                    uid = record["uid"]
                    if not isinstance(uid, str):
                        raise ValueError("Edge archive uid must be text")
                    try:
                        payload = json.loads(record["payload"])
                    except (TypeError, json.JSONDecodeError):
                        raise ValueError("Edge archive contains invalid JSON payload") from None
                    if not isinstance(payload, dict):
                        raise ValueError("Edge archive payload must be a JSON object")
                    month = datetime.fromtimestamp(ts // 1000, tz=timezone.utc).strftime("%Y-%m")
                    key = (kind, symbol, period, month)
                    active_key = None if active is None else (
                        active["kind"], active["symbol"], active["period"], active["month"]
                    )
                    if active_key != key:
                        finish(active)
                        active = start(*key)
                    active["writer"].writerow((
                        kind, symbol, period, ts, available, uid,
                        json.dumps(payload, separators=(",", ":"), sort_keys=True, allow_nan=False),
                    ))
                    if active["first_ts"] is None:
                        active["first_ts"] = ts
                        active["first_available"] = available
                    active["last_ts"] = ts
                    active["last_available"] = available
                    active["rows"] += 1
            finish(active)
            active = None
        except Exception:
            if active is not None:
                try:
                    active["text"].close()
                except Exception:
                    pass
                try:
                    active["raw"].close()
                except Exception:
                    pass
                try:
                    os.unlink(active["temp_name"])
                except FileNotFoundError:
                    pass
            raise
    finally:
        reader.close()

    files.sort(key=lambda item: item["path"])
    manifest = {
        "schema_version": 1,
        "dataset_type": "public_edge_observations",
        "research_only": True,
        "contains_account_or_position_data": False,
        "contains_public_aggregate_account_position_metrics": True,
        "timestamp_unit": "unix_milliseconds_utc",
        "availability_semantics": "available_at is the earliest time this observation may be used",
        "partitioning": "kind/symbol/period/UTC-month",
        "files": files,
        "total_rows": sum(item["rows"] for item in files),
    }
    manifest_path = root / "manifests" / "edge_data_manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    temp = manifest_path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, manifest_path)
    return manifest
