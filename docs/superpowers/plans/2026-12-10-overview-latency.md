# Engineering Plan: Pro Overview Latency and Event-Loop Blocking

Date: 2026-12-10
Base: `main` at `e4fa8437d27fb0561311c9d9452e92de819b7dcd`

## Goal

Make the Pro dashboard overview endpoint responsive under cold-cache and large-database conditions, without changing application behavior, persisted data, access controls, or the paper-simulation-only boundary.

## Evidence

- Railway production logs recorded `/api/pro/overview` requests returning HTTP 499 after the client closed the request, with durations from roughly 4.8s to 33.5s.
- The same logs recorded `engine.get_status()` taking 31.098s and the overview request taking about 31.36s.
- `Engine.get_status()` synchronously computes diagnostic payloads on its caller's event loop: `shadow_summary()` can read up to 50,000 intel rows and summarize them; `strategy_health()` reads up to 5,000 closed rows, analyzes them, and may persist review flags.
- `ui.pro_overview()` called `engine.get_status()` inline, and `/api/pro/system` plus legacy `/api/status` also call it. The same synchronous diagnostics therefore affect more than one route.
- The existing latency tests cover concurrent market reads and slow upstream market reads, but do not cover slow/cold diagnostics.

## Scope

1. Trace all callers and response-contract dependencies of `Engine.get_status()`.
2. Add regression tests proving a cold/slow diagnostics path cannot hold the overview response open or block the event loop.
3. Separate fast operational status from expensive diagnostic summaries. Keep the overview and liveness paths limited to lightweight, non-blocking state.
4. Preserve diagnostic visibility through a dedicated or cached diagnostics path, with bounded refresh work and safe failure behavior.
5. Add per-stage timing for diagnostics refresh so future latency reports identify the expensive substage.
6. Run focused tests, the full repository test suite, and static/syntax checks available in CI.
7. Review the final diff and verify that only the intended branch changed.

## Constraints

- Paper simulation only. No real-order functionality, exchange credentials, or execution pathways may be added or enabled.
- Do not change simulation accounting, financial/risk parameters, market-selection rules, or strategy behavior.
- Do not weaken authentication, CSRF, rate limiting, or cache-control headers.
- Do not run production mutations or deploy during this repair. Use a branch and pull request for review.
- Preserve the current JSON contract where practical; document any deliberate endpoint contract change and cover it with tests.

## Implementation Tasks

### Task 1 — Caller and contract inventory
- Search every `get_status()` call site and identify fields consumed by the UI, health endpoint, Telegram, and tests.
- Add a focused test for the current expensive diagnostic behavior using controlled fakes; assert that the overview path does not synchronously execute it.

### Task 2 — Fast status snapshot
- Introduce a lightweight status method or explicit diagnostics option that returns operational fields without running database-wide diagnostic analysis.
- Update `/api/pro/overview` and `/health` to use only the lightweight status snapshot.
- Make full `get_status()` preserve its response fields from cached diagnostic values only; no request handler may trigger a cold scan.
- Ensure no SQLite connection is used from a worker thread unless the database layer explicitly supports it.

### Task 3 — Bounded diagnostic refresh
- Move expensive diagnostic computation out of request handlers into a bounded background refresh path.
- Run the complete diagnostic refresh in one `asyncio.to_thread` worker. The current database layer explicitly opens SQLite with `check_same_thread=False` and serializes every query through its `RLock`; this permits the worker to call the existing database methods safely.
- Cache the last successful diagnostic result, expose freshness/last-error metadata, and avoid concurrent duplicate refreshes.
- Start one refresh loop with the engine lifecycle, deduplicate refreshes, and await the shielded worker during shutdown so the database is not closed while a worker still uses it.

### Task 4 — Observability and regression coverage
- Add separate timings for shadow-intel and strategy-health refresh stages.
- Test that status reads only cached values and that the background refresh populates both caches. Extend coverage to failure, cancellation, and stale-but-available behavior as implementation permits.
- Assert that the overview remains within a short deterministic test budget even when diagnostics are deliberately slow.

### Task 5 — Verification and review
- Run focused overview and status tests.
- Run the complete test suite and repository CI checks.
- Inspect the diff for accidental changes to simulation accounting, access controls, or deployment configuration.
- Open a draft PR; do not merge or deploy automatically.

## Review Focus

- Event-loop responsiveness while diagnostic refresh is running.
- SQLite thread ownership and lock discipline.
- Cache freshness, concurrent refresh deduplication, and cancellation safety.
- Compatibility of status fields consumed by existing clients.
- No change to paper-only behavior or security middleware.

## Acceptance Criteria

- `/api/pro/overview` does not synchronously run shadow-intel or strategy-health database analysis.
- Slow diagnostics cannot block the event loop or cause overview market-read timeouts.
- Existing status consumers retain the same diagnostic keys; before the first refresh they receive an explicit pending/empty shape instead of blocking on a cold scan.
- Tests cover cold/warm/failing/concurrent diagnostic refresh.
- Full tests pass, with fresh command output recorded.
- A draft PR is available for human review; no production deployment occurs as part of this task.
