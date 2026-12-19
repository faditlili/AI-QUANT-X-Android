# Engineering Plan: Independent Data Lifecycle Manager

Date: 2026-12-11
Base: `main` at `6659f3f8fdeb5719ee4e6241e5aeda76a7944557`
Branch: `feature/data-lifecycle-manager`

## Goal

Add an independent, auditable subsystem that identifies genuinely disposable runtime artifacts and safely reclaims their storage without deleting market history, training evidence, models, backups, simulation records, configuration, or source files.

## Repository findings

- `backup.py` already rotates verified database backups, retaining the newest seven valid backup/manifest pairs. Invalid or unverifiable backups are preserved for manual inspection. This policy must remain unchanged.
- `training_data/store.py` implements a separate append-only archive of closed market candles and quarantines conflicting revisions. It must not be pruned by this subsystem.
- `training_data/sqlite_snapshot.py` creates consistent SQLite snapshots using SQLite's online backup API and removes only its own failed temporary destination.
- `training_data/github_sync.py` validates a data-only manifest, paths, sizes, row counts, and checksums before publishing. The lifecycle manager must not rewrite or prune published training snapshots.
- `ml_filter.py` currently writes the trained model directly with `joblib.dump(bundle, _model_path())`. Atomic model publication and model-version retention are a separate model-integrity task; the lifecycle manager must never touch model artifacts.

## Non-goals and immutable data

The manager must never delete, move, rewrite, truncate, or vacuum:
- `data/` market history or downloaded Binance datasets;
- the training archive database, WAL/SHM files, exported partitions, manifests, conflict evidence, or GitHub training-data branch;
- active, previous, candidate, or otherwise unknown model files and model metadata;
- database backups, backup manifests, restored databases, or unknown backup artifacts;
- paper-simulation databases, trades, decisions, accounting records, or audit evidence;
- reports, experiment results, ML2/BT2 evidence, datasets, source files, tests, configuration, environment files, or user-created files.

No policy may infer disposability from age, extension, filename, or size alone.

## Initial eligible scope

Phase 1 may inspect only explicitly registered runtime-owned locations and artifacts created by the application itself:
- cache entries whose producer and cache semantics are registered;
- temporary files created by known application workflows and carrying a verifiable ownership marker;
- rotated application logs only after their retention/consumption policy is explicitly registered and confirmed.

Unknown paths and files are report-only. No broad recursive cleanup of the repository, home directory, or data directory is permitted.

## Safety architecture

1. **Inventory/scanner**: enumerate only configured roots; do not follow symlinks; resolve every candidate and prove it remains under an approved root.
2. **Classifier**: assign an explicit rule ID and evidence to each candidate. Unknown and ambiguous items are protected.
3. **Policy**: require registered ownership, a completed producer lifecycle, no active lease/open-handle signal where available, and a retention rule. Age is only one condition, never sufficient by itself.
4. **Dry-run default**: initial and default mode produces a deterministic plan and does not mutate the filesystem.
5. **Quarantine first**: an explicitly enabled cleanup moves approved candidates into a dedicated same-filesystem quarantine using collision-safe names; it records original path, rule, size, timestamps, and SHA-256. It never immediately unlinks a candidate.
6. **Integrity gate**: stop all mutation if scanning, path validation, hashing, or audit persistence fails.
7. **Restore**: provide a verified restore operation that refuses path collisions and refuses destinations outside the original approved root.
8. **Purge**: permanent deletion is a separate opt-in operation after a configurable quarantine grace period, revalidation of the manifest and checksum, and a second eligibility check. Unknown or changed files remain quarantined.
9. **Audit**: append-only JSONL or SQLite audit records for scan, quarantine, restore, purge, skipped item, and failure. Do not log secrets or file contents.
10. **Concurrency**: one process-wide lock/lease; skip active jobs; bounded scan count and bytes; low-priority execution outside request/event-loop paths.

## Proposed package

- `data_lifecycle/__init__.py`
- `data_lifecycle/config.py`
- `data_lifecycle/scanner.py`
- `data_lifecycle/classifier.py`
- `data_lifecycle/policy.py`
- `data_lifecycle/quarantine.py`
- `data_lifecycle/audit.py`
- `data_lifecycle/manager.py`
- `tests/test_data_lifecycle_scanner.py`
- `tests/test_data_lifecycle_policy.py`
- `tests/test_data_lifecycle_quarantine.py`
- `tests/test_data_lifecycle_restore.py`
- `tests/test_data_lifecycle_protected_paths.py`
- `tests/test_data_lifecycle_audit.py`

## Rollout

- Stage A: implement inventory, classification, policy, and deterministic dry-run reports only.
- Stage B: add quarantine and restore, still disabled by default.
- Stage C: add separately gated purge after quarantine grace period; keep purge disabled by default until explicit configuration and tests.
- Stage D: integrate a low-priority scheduler only after standalone tests pass. Do not run cleanup in API request handlers or the trading/analysis loop.

## Required tests

- Path traversal, symlink escape, hard-link and path-collision handling.
- Protected-path matrix for every immutable category above.
- Unknown files and files lacking ownership evidence are never mutated.
- Age-only candidates are never eligible.
- Dry-run is side-effect free and deterministic.
- Quarantine preserves bytes and metadata evidence; checksum mismatch blocks restore/purge.
- Restore refuses overwrite and path escape.
- Purge requires explicit enablement, elapsed grace period, unchanged checksum, and a second eligibility pass.
- Audit failure, lock contention, active producer lease, permission errors, and interrupted operations fail closed.
- Large scans obey count/byte/time budgets and never block application request paths.
- Existing backup, training-data, model, simulation, and full test suites remain unchanged and pass.

## Acceptance criteria

- Default operation is dry-run and cannot mutate files.
- No eligible candidate can be selected solely by age or naming pattern.
- Protected data and unknown artifacts are never changed.
- Every state transition is auditable and quarantine is restorable.
- Purge is a distinct, explicitly gated phase.
- Full tests and targeted safety tests pass on the supported Termux/Python environment and CI before any deployment or default activation.
- No changes to trading behavior, risk settings, model acceptance thresholds, or live exchange access.
