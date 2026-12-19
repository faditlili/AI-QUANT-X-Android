"""Publish a verified, data-only snapshot to a non-deploying Git branch.

The snapshot branch is rebuilt as an orphaned data-only snapshot on each change.
Its tree contains only training_data/ artifacts, not source-code backups.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from .store import INTERVAL_MS
from .edge_export import EDGE_KINDS, SYMBOL_RE as EDGE_SYMBOL_RE, export_edge_data
from .sqlite_snapshot import create_sqlite_snapshot
from edge.client import PERIOD_MS

API_ROOT = "https://api.github.com"
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
DATA_BRANCH = "training-data"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")


def _request_json(token: str, method: str, path: str, payload=None):
    body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        API_ROOT + path,
        data=body,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "AI-QUANT-training-data-publisher",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            exc.close()
            return None
        # Keep diagnostics useful without exposing headers, tokens, or request URLs.
        detail = ""
        try:
            error_body = json.loads(exc.read(4096).decode("utf-8"))
            message = error_body.get("message") if isinstance(error_body, dict) else None
            if isinstance(message, str):
                message = re.sub(r"[\x00-\x1f\x7f]", " ", message).strip()[:240]
                if message:
                    detail = ": " + message
            errors = error_body.get("errors", []) if isinstance(error_body, dict) else []
            if isinstance(errors, list):
                fields = []
                for item in errors[:3]:
                    if isinstance(item, dict):
                        parts = [str(item[key])[:80] for key in ("resource", "field", "code")
                                 if isinstance(item.get(key), (str, int))]
                        if parts:
                            fields.append("/".join(parts))
                if fields:
                    detail += " [" + "; ".join(fields) + "]"
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            pass
        finally:
            exc.close()
        raise RuntimeError("GitHub API request failed with HTTP %d (%s %s)%s" %
                           (exc.code, method, path.split("?")[0], detail)) from None
    except urllib.error.URLError:
        raise RuntimeError("GitHub API connection failed (%s %s)" %
                           (method, path.split("?")[0])) from None
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError("GitHub API returned a non-JSON response") from None


def _git_blob_sha(data: bytes) -> str:
    header = ("blob %d\0" % len(data)).encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _collect_snapshot(output_dir, *, max_file_bytes=MAX_FILE_BYTES,
                      max_total_bytes=MAX_TOTAL_BYTES):
    root = Path(output_dir).resolve()
    manifest_path = root / "manifests" / "market_data_manifest.json"
    if not manifest_path.is_file() or not manifest_path.resolve().is_relative_to(root):
        raise ValueError("training-data manifest is missing or unsafe")
    if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError("training-data manifest exceeds the size limit")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("training-data manifest is unreadable") from None
    if not isinstance(manifest, dict):
        raise ValueError("training-data manifest must be a JSON object")
    if (type(manifest.get("schema_version")) is not int or manifest.get("schema_version") != 1
            or manifest.get("dataset_type") != "closed_market_candles"
            or manifest.get("contains_account_or_position_data") is not False
            or manifest.get("timestamp_unit") != "unix_milliseconds_utc"
            or manifest.get("timestamp_semantics") != "candle_open_time_ms; close_time_ms is inclusive"
            or manifest.get("partitioning") != "source/symbol/interval/UTC-month"):
        raise ValueError("manifest does not describe the approved market-only archive")
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise ValueError("manifest files must be a list")
    manifest_rows = manifest.get("total_rows")
    if type(manifest_rows) is not int:
        raise ValueError("manifest total_rows must be an integer")
    if manifest_rows < 0 or ((manifest_rows == 0) != (len(entries) == 0)):
        raise ValueError("manifest rows and files are inconsistent")
    files = []
    seen = set()
    total_rows = 0
    total = 0
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("manifest contains a malformed file entry")
        rel_text = item.get("path")
        if not isinstance(rel_text, str):
            raise ValueError("manifest file path must be text")
        rel = PurePosixPath(rel_text)
        if (rel.is_absolute() or ".." in rel.parts or "." in rel.parts
                or rel.as_posix() != rel_text or "\\" in rel_text
                or len(rel.parts) != 5 or rel.parts[0] != "market_data"
                or rel.parts[1] not in ("spot", "futures")
                or rel.parts[3] not in INTERVAL_MS
                or not re.fullmatch(r"\d{4}-\d{2}\.csv\.gz", rel.parts[4])):
            raise ValueError("manifest contains a path outside market_data")
        if rel_text in seen:
            raise ValueError("manifest contains duplicate file paths")
        seen.add(rel_text)
        path = (root / Path(*rel.parts)).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("manifest references a missing or unsafe file")
        size = path.stat().st_size
        if size <= 0 or size > max_file_bytes:
            raise ValueError("training-data partition exceeds the per-file size limit")
        declared_bytes, declared_rows = item.get("bytes"), item.get("rows")
        if type(declared_bytes) is not int or type(declared_rows) is not int:
            raise ValueError("manifest byte and row counts must be integers")
        if declared_rows <= 0:
            raise ValueError("manifest partition row count must be positive")
        if (size != declared_bytes or not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256", "")))
                or _sha256_file(path) != item.get("sha256")):
            raise ValueError("training-data partition failed manifest integrity validation")
        if (item.get("source") != rel.parts[1]
                or item.get("symbol") != rel.parts[2]
                or item.get("interval") != rel.parts[3]
                or item.get("month_utc") != rel.parts[4][:-7]):
            raise ValueError("manifest partition metadata does not match its path")
        total_rows += declared_rows
        total += size
        if total > max_total_bytes:
            raise ValueError("training-data snapshot exceeds the total GitHub size limit")
        files.append((rel_text, path, size))
    if total_rows != manifest_rows:
        raise ValueError("manifest total_rows does not match its partition row counts")
    if manifest_rows:
        manifest_size = manifest_path.stat().st_size
        total += manifest_size
        if total > max_total_bytes:
            raise ValueError("training-data snapshot plus manifest exceeds the total GitHub size limit")
        files.append(("manifests/market_data_manifest.json", manifest_path, manifest_size))

    edge_manifest_path = root / "manifests" / "edge_data_manifest.json"
    if edge_manifest_path.is_file():
        if not edge_manifest_path.resolve().is_relative_to(root):
            raise ValueError("Edge manifest path is unsafe")
        if edge_manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
            raise ValueError("Edge manifest exceeds the size limit")
        try:
            edge_manifest = json.loads(edge_manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Edge manifest is unreadable") from None
        if not isinstance(edge_manifest, dict):
            raise ValueError("Edge manifest must be a JSON object")
        if (type(edge_manifest.get("schema_version")) is not int or edge_manifest.get("schema_version") != 1
                or edge_manifest.get("dataset_type") != "public_edge_observations"
                or edge_manifest.get("contains_account_or_position_data") is not False
                or edge_manifest.get("timestamp_unit") != "unix_milliseconds_utc"
                or edge_manifest.get("availability_semantics") != "available_at is the earliest time this observation may be used"
                or edge_manifest.get("partitioning") != "kind/symbol/period/UTC-month"):
            raise ValueError("Edge manifest does not describe the approved public Edge archive")
        edge_entries = edge_manifest.get("files")
        if not isinstance(edge_entries, list):
            raise ValueError("Edge manifest files must be a list")
        edge_rows = edge_manifest.get("total_rows")
        if type(edge_rows) is not int:
            raise ValueError("Edge manifest total_rows must be an integer")
        if edge_rows < 0 or (edge_rows == 0) != (len(edge_entries) == 0):
            raise ValueError("Edge manifest rows and files are inconsistent")
        edge_seen = set()
        edge_total_rows = 0
        for item in edge_entries:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                raise ValueError("Edge manifest contains a malformed file entry")
            rel_text = item["path"]
            rel = PurePosixPath(rel_text)
            if (rel.is_absolute() or ".." in rel.parts or "." in rel.parts
                    or rel.as_posix() != rel_text or "\\" in rel_text
                    or len(rel.parts) != 5 or rel.parts[0] != "edge_data"
                    or rel.parts[1] not in EDGE_KINDS
                    or not EDGE_SYMBOL_RE.fullmatch(rel.parts[2])
                    or (rel.parts[3] != "none" and rel.parts[3] not in PERIOD_MS)
                    or not re.fullmatch(r"\d{4}-\d{2}\.csv\.gz", rel.parts[4])):
                raise ValueError("Edge manifest contains a path outside the public Edge archive")
            if rel_text in edge_seen:
                raise ValueError("Edge manifest contains duplicate paths")
            edge_seen.add(rel_text)
            path = (root / Path(*rel.parts)).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError("Edge manifest references a missing or unsafe file")
            size = path.stat().st_size
            declared_bytes, declared_rows = item.get("bytes"), item.get("rows")
            if type(declared_bytes) is not int or type(declared_rows) is not int:
                raise ValueError("Edge manifest byte and row counts must be integers")
            if (size <= 0 or size > max_file_bytes or declared_rows <= 0
                    or size != declared_bytes
                    or not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256", "")))
                    or _sha256_file(path) != item.get("sha256")):
                raise ValueError("Edge partition failed size or checksum validation")
            if (item.get("kind") != rel.parts[1]
                    or item.get("symbol") != rel.parts[2]
                    or item.get("period", "") != ("" if rel.parts[3] == "none" else rel.parts[3])
                    or item.get("month_utc") != rel.parts[4][:-7]):
                raise ValueError("Edge partition metadata does not match its path")
            edge_total_rows += declared_rows
            total += size
            if total > max_total_bytes:
                raise ValueError("training-data snapshot exceeds the total GitHub size limit")
            files.append((rel_text, path, size))
        if edge_total_rows != edge_rows:
            raise ValueError("Edge manifest total_rows does not match partition row counts")
        # Keep an explicit empty Edge manifest when another dataset is present;
        # otherwise an old remote Edge manifest could silently remain authoritative.
        if edge_rows or files:
            edge_manifest_size = edge_manifest_path.stat().st_size
            total += edge_manifest_size
            if total > max_total_bytes:
                raise ValueError("training-data snapshot plus manifests exceeds the total GitHub size limit")
            files.append(("manifests/edge_data_manifest.json", edge_manifest_path, edge_manifest_size))
    return files


MAX_TREE_ENTRIES_PER_REQUEST = 100
MAX_TREE_PAYLOAD_BYTES = 1_000_000


def _create_tree_in_batches(request_fn, owner_repo: str, entries: list[dict], *,
                            base_tree_sha: str | None = None,
                            max_entries: int = MAX_TREE_ENTRIES_PER_REQUEST,
                            max_payload_bytes: int = MAX_TREE_PAYLOAD_BYTES) -> tuple[str, int, int]:
    """Build one cumulative Git tree through bounded requests; caller creates one commit."""
    if not isinstance(entries, list) or not entries:
        raise ValueError("tree entries must be a non-empty list")
    if type(max_entries) is not int or max_entries < 1:
        raise ValueError("max_entries must be a positive integer")
    if type(max_payload_bytes) is not int or max_payload_bytes < 128:
        raise ValueError("max_payload_bytes must be at least 128")

    current_tree_sha = base_tree_sha
    batch = []
    batch_count = 0
    max_observed_payload_bytes = 0

    def submit(items):
        nonlocal current_tree_sha, batch_count, max_observed_payload_bytes
        payload = {"tree": items}
        if current_tree_sha:
            payload["base_tree"] = current_tree_sha
        encoded_size = len(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        if encoded_size > max_payload_bytes:
            raise ValueError("a Git tree batch exceeds the configured payload limit")
        created = request_fn("POST", owner_repo + "/git/trees", payload)
        next_sha = (created or {}).get("sha")
        if not isinstance(next_sha, str) or not next_sha:
            raise RuntimeError("GitHub did not create a training-data tree batch")
        current_tree_sha = next_sha
        batch_count += 1
        max_observed_payload_bytes = max(max_observed_payload_bytes, encoded_size)

    for entry in entries:
        candidate = batch + [entry]
        payload = {"tree": candidate}
        if current_tree_sha:
            payload["base_tree"] = current_tree_sha
        candidate_size = len(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        if batch and (len(candidate) > max_entries or candidate_size > max_payload_bytes):
            submit(batch)
            batch = [entry]
            payload = {"tree": batch, "base_tree": current_tree_sha} if current_tree_sha else {"tree": batch}
            candidate_size = len(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        else:
            batch = candidate
        if candidate_size > max_payload_bytes:
            raise ValueError("a Git tree entry exceeds the configured payload limit")
    if batch:
        submit(batch)
    return current_tree_sha, batch_count, max_observed_payload_bytes


def publish_snapshot(output_dir, *, token: str, repository: str,
                     branch: str = "training-data", base_branch: str = "main",
                     request_fn=None, max_file_bytes=MAX_FILE_BYTES,
                     max_total_bytes=MAX_TOTAL_BYTES) -> dict:
    """Verify and atomically publish a data-only snapshot; never updates the code branch."""
    if not isinstance(token, str) or not token.strip():
        raise ValueError("TRAINING_DATA_GITHUB_TOKEN is required")
    if not isinstance(repository, str) or not REPO_RE.fullmatch(repository):
        raise ValueError("repository must use owner/name form")
    if (branch != DATA_BRANCH or branch == base_branch):
        raise ValueError("publisher is restricted to the dedicated non-deploying training-data branch")
    if not isinstance(base_branch, str) or not BRANCH_RE.fullmatch(base_branch):
        raise ValueError("base branch name is invalid")
    request_fn = request_fn or (lambda method, path, payload=None:
                                _request_json(token.strip(), method, path, payload))
    files = _collect_snapshot(output_dir, max_file_bytes=max_file_bytes,
                               max_total_bytes=max_total_bytes)
    if not files:
        return {"published": False, "reason": "empty_dataset", "files": 0, "bytes": 0}

    owner_repo = "/repos/" + repository
    branch_ref = request_fn("GET", owner_repo + "/git/ref/heads/" +
                            urllib.parse.quote(branch, safe="/"))
    existing_blobs = {}
    if branch_ref:
        commit_sha = branch_ref.get("object", {}).get("sha")
        if not commit_sha:
            raise RuntimeError("snapshot branch reference is malformed")
        old_commit = request_fn("GET", owner_repo + "/git/commits/" + commit_sha)
        tree_sha = (old_commit or {}).get("tree", {}).get("sha")
        if not tree_sha:
            raise RuntimeError("snapshot branch commit tree could not be resolved")
        old_tree = request_fn("GET", owner_repo + "/git/trees/" + tree_sha + "?recursive=1")
        if not old_tree or old_tree.get("truncated"):
            raise RuntimeError("snapshot branch tree is unavailable or truncated")
        existing_blobs = {
            item["path"]: item["sha"] for item in old_tree.get("tree", [])
            if item.get("type") == "blob" and isinstance(item.get("path"), str)
        }
        if any(not path.startswith("training_data/") for path in existing_blobs):
            raise RuntimeError("training-data branch contains an unexpected non-data path; refusing to modify it")

    expected_paths = {"training_data/" + relative for relative, _, _ in files}
    if len(expected_paths) != len(files):
        raise ValueError("snapshot contains duplicate Git tree paths")

    # Reject archive shrink before creating any remote Git blobs.
    missing_historical = sorted(
        path for path in existing_blobs
        if (path.startswith("training_data/market_data/") or path.startswith("training_data/edge_data/"))
        and path not in expected_paths
    )
    if missing_historical:
        raise RuntimeError(
            "new snapshot omits previously published data partitions; refusing archive shrink"
        )

    # Compare changed manifests with the prior committed manifests. Path-only
    # protection is insufficient when an existing monthly partition loses rows.
    local_files = {"training_data/" + relative: path for relative, path, _ in files}
    for manifest_name in ("market_data_manifest.json", "edge_data_manifest.json"):
        git_path = "training_data/manifests/" + manifest_name
        old_sha = existing_blobs.get(git_path)
        local_path = local_files.get(git_path)
        if not old_sha or local_path is None:
            continue
        current_bytes = local_path.read_bytes()
        if _git_blob_sha(current_bytes) == old_sha:
            continue
        remote_blob = request_fn("GET", owner_repo + "/git/blobs/" + old_sha)
        if not isinstance(remote_blob, dict) or remote_blob.get("encoding") != "base64":
            raise RuntimeError("previous training-data manifest cannot be verified; refusing publication")
        try:
            encoded_content = remote_blob.get("content")
            if not isinstance(encoded_content, str):
                raise ValueError("GitHub blob content is not text")
            # GitHub may wrap base64 payloads in CR/LF; strip only ASCII
            # whitespace, then retain strict validation of the actual alphabet.
            encoded_content = re.sub(r"[ \t\r\n]", "", encoded_content)
            old_bytes = base64.b64decode(encoded_content, validate=True)
            old_manifest = json.loads(old_bytes.decode("utf-8"))
            new_manifest = json.loads(current_bytes.decode("utf-8"))
        except (TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeError("previous training-data manifest is unreadable; refusing publication") from None
        if not isinstance(old_manifest, dict) or not isinstance(new_manifest, dict):
            raise RuntimeError("training-data manifests must be JSON objects; refusing publication")
        old_entries = old_manifest.get("files")
        new_entries = new_manifest.get("files")
        if (not isinstance(old_entries, list) or not isinstance(new_entries, list)
                or type(old_manifest.get("total_rows")) is not int
                or type(new_manifest.get("total_rows")) is not int
                or old_manifest.get("total_rows") < 0
                or new_manifest.get("total_rows") < 0):
            raise RuntimeError("training-data manifest row metadata is invalid; refusing publication")
        if new_manifest["total_rows"] < old_manifest["total_rows"]:
            raise RuntimeError("new snapshot contains fewer rows than the published archive; refusing shrink")
        new_rows = {}
        for item in new_entries:
            if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                    or type(item.get("rows")) is not int or item.get("rows") <= 0
                    or item["path"] in new_rows):
                raise RuntimeError("new training-data manifest entries are invalid; refusing publication")
            new_rows[item["path"]] = item["rows"]
        old_paths = set()
        for item in old_entries:
            if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                    or type(item.get("rows")) is not int or item.get("rows") <= 0
                    or item["path"] in old_paths):
                raise RuntimeError("previous training-data manifest entries are invalid; refusing publication")
            old_paths.add(item["path"])
            if new_rows.get(item["path"], -1) < item["rows"]:
                raise RuntimeError("new snapshot reduces rows in a published partition; refusing shrink")

    tree_entries = []
    total_bytes = 0
    changed = 0
    for relative, path, size in files:
        data = path.read_bytes()
        total_bytes += size
        expected_blob = _git_blob_sha(data)
        git_path = "training_data/" + relative
        blob_sha = existing_blobs.get(git_path)
        if blob_sha != expected_blob:
            created = request_fn(
                "POST", owner_repo + "/git/blobs",
                {"content": base64.b64encode(data).decode("ascii"), "encoding": "base64"},
            )
            blob_sha = (created or {}).get("sha")
            if blob_sha != expected_blob:
                raise RuntimeError("GitHub created a blob with an unexpected SHA")
            changed += 1
            tree_entries.append({
                "path": git_path, "mode": "100644", "type": "blob", "sha": blob_sha,
            })

    # Reject file/directory prefix collisions before asking GitHub to build a tree.
    for git_path in expected_paths:
        parts = git_path.split("/")
        if any("/".join(parts[:index]) in expected_paths for index in range(1, len(parts))):
            raise ValueError("snapshot contains a Git tree file/directory path collision")

    # Published partitions are append-only: a smaller or incomplete local export
    # must never delete historical data already present on the remote branch.
    deleted_paths = []

    if branch_ref and not tree_entries:
        return {"published": False, "reason": "unchanged", "files": len(files), "bytes": total_bytes}

    # Bound each Git Trees API request. Each batch layers onto the previous
    # tree SHA, while the branch is updated only once after the final tree exists.
    tree_sha, tree_batches, max_tree_payload_bytes = _create_tree_in_batches(
        request_fn, owner_repo, tree_entries,
        base_tree_sha=tree_sha if branch_ref else None,
    )
    commit = request_fn("POST", owner_repo + "/git/commits", {
        "message": "Refresh isolated training-data snapshot",
        "tree": tree_sha,
        "parents": [commit_sha] if branch_ref else [],
    })
    new_commit_sha = (commit or {}).get("sha")
    if not new_commit_sha:
        raise RuntimeError("GitHub did not create the training-data snapshot commit")

    if branch_ref:
        # Detect concurrent publishers before moving the ref. The non-force update
        # additionally rejects a stale/non-fast-forward update at GitHub.
        latest_ref = request_fn("GET", owner_repo + "/git/ref/heads/" +
                                urllib.parse.quote(branch, safe="/"))
        latest_sha = (latest_ref or {}).get("object", {}).get("sha")
        if latest_sha != commit_sha:
            raise RuntimeError("training-data branch changed during publication; retry from a fresh snapshot")
        updated = request_fn(
            "PATCH", owner_repo + "/git/refs/heads/" + urllib.parse.quote(branch, safe="/"),
            {"sha": new_commit_sha, "force": False},
        )
    else:
        updated = request_fn("POST", owner_repo + "/git/refs", {
            "ref": "refs/heads/" + branch,
            "sha": new_commit_sha,
        })
    if not updated:
        raise RuntimeError("GitHub did not update the training-data branch")
    return {
        "published": True, "reason": "updated", "branch": branch,
        "commit": new_commit_sha, "files": len(files), "changed_files": changed,
        "bytes": total_bytes, "deleted_files": len(deleted_paths),
        "tree_entries": len(tree_entries), "tree_batches": tree_batches,
        "max_tree_payload_bytes": max_tree_payload_bytes,
    }


def publish_store_snapshot(store, *, token: str, repository: str,
                           branch: str = "training-data", base_branch: str = "main",
                           edge_db_path: str | None = None,
                           request_fn=None) -> dict:
    """Publish one verified snapshot built from independent online SQLite backups.

    The live collectors keep writing while SQLite's backup API captures a committed
    point-in-time image. Raw database, WAL and SHM files are never uploaded.
    """
    with TemporaryDirectory(prefix="ai-quant-training-") as temporary:
        root = Path(temporary)
        snapshots = root / ".sqlite-snapshots"
        snapshots.mkdir()
        market_snapshot = snapshots / "market.sqlite3"
        create_sqlite_snapshot(store.path, market_snapshot)
        from .store import TrainingDataStore
        snapshot_store = TrainingDataStore(market_snapshot)
        try:
            manifest = snapshot_store.export_csv_gz(root)
        finally:
            snapshot_store.close()

        edge_manifest = None
        if edge_db_path and Path(edge_db_path).is_file():
            edge_snapshot = snapshots / "edge.sqlite3"
            create_sqlite_snapshot(edge_db_path, edge_snapshot)
            edge_manifest = export_edge_data(edge_snapshot, root)

        if not manifest.get("total_rows") and not (edge_manifest and edge_manifest.get("total_rows")):
            return {"published": False, "reason": "empty_dataset", "files": 0, "bytes": 0}
        return publish_snapshot(
            root, token=token, repository=repository,
            branch=branch, base_branch=base_branch, request_fn=request_fn,
        )
