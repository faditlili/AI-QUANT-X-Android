"""Scan coverage for the full market universe (public data only, no trading).

Separates four different numbers that must never be confused:
  * universe size   - every eligible symbol of one market (spot and futures are tracked separately);
  * batch           - what one scan pass manages to analyze inside its time budget;
  * coverage        - share of the universe analyzed during the CURRENT cycle;
  * cycle           - one complete pass over the whole universe.

State (cursor, cycle progress, failures, last-analyzed times, universe changes) is stored as JSON in the
database `state` table, so a restart resumes where it stopped instead of re-scanning the same head of the list.
Nothing here touches the network.
"""
import json
import logging
import time

log = logging.getLogger(__name__)

MAX_FAILED_TRACKED = 200
MAX_CHANGES_KEPT = 20
RETRY_BASE_SECONDS = 60
RETRY_MAX_SECONDS = 1800


class CoverageTracker:
    def __init__(self, source, db=None, stale_seconds=21600, clock=time.time):
        self.source = source
        self.db = db
        self.stale_seconds = stale_seconds
        self.clock = clock
        self.cursor = None          # last symbol of the rotating part that was attempted
        self.cycle_started = None
        self.cycle_done = set()     # symbols attempted in the current cycle
        self.cycles_completed = 0
        self.last_cycle_seconds = None
        self.last_completed_cycle = None
        self.last_seen = {}         # symbol -> epoch of last SUCCESSFUL analysis
        self.failed = {}            # transient failures with bounded exponential retry
        self.deferred = {}          # known history warm-up symbols with time-based retry
        self.universe_prev = []
        self.changes = []           # [{"at":..., "added":[...], "removed":[...]}]
        self.excluded = {}          # reason -> count (set by the caller, informational)
        self._load()

    # ------------------------------------------------------------------ persistence
    def _key(self):
        return "coverage:" + self.source

    def _load(self):
        if self.db is None:
            return
        raw = self.db.get_state(self._key())
        if not raw:
            return
        try:
            d = json.loads(raw)
            self.cursor = d.get("cursor")
            self.cycle_started = d.get("cycle_started")
            self.cycle_done = set(d.get("cycle_done", []))
            self.cycles_completed = int(d.get("cycles_completed", 0))
            self.last_cycle_seconds = d.get("last_cycle_seconds")
            self.last_completed_cycle = d.get("last_completed_cycle")
            self.last_seen = {k: float(v) for k, v in d.get("last_seen", {}).items()}
            self.failed = dict(d.get("failed", {}))
            self.deferred = dict(d.get("deferred", {}))
            self.universe_prev = list(d.get("universe_prev", []))
            self.changes = list(d.get("changes", []))
        except (ValueError, TypeError, AttributeError) as error:
            log.warning("Coverage state for %s is unreadable (%s); starting a fresh cycle", self.source, error)

    def save(self):
        if self.db is None:
            return
        failed = dict(sorted(self.failed.items(), key=lambda kv: kv[1].get("at", 0), reverse=True)[:MAX_FAILED_TRACKED])
        payload = {"cursor": self.cursor, "cycle_started": self.cycle_started, "cycle_done": sorted(self.cycle_done),
                   "cycles_completed": self.cycles_completed, "last_cycle_seconds": self.last_cycle_seconds,
                   "last_completed_cycle": self.last_completed_cycle,
                   "last_seen": self.last_seen, "failed": failed, "deferred": self.deferred,
                   "universe_prev": self.universe_prev,
                   "changes": self.changes[-MAX_CHANGES_KEPT:]}
        self.db.set_state(self._key(), json.dumps(payload, separators=(",", ":")))

    # ------------------------------------------------------------------ universe
    def update_universe(self, universe):
        """Record additions/removals compared with the previous known universe. Returns (added, removed)."""
        current = set(universe)
        previous = set(self.universe_prev)
        added = sorted(current - previous) if previous else []
        removed = sorted(previous - current)
        if added or removed:
            self.changes.append({"at": self.clock(), "added": added[:50], "removed": removed[:50],
                                 "n_added": len(added), "n_removed": len(removed)})
            log.info("Universe change (%s): +%d / -%d symbols", self.source, len(added), len(removed))
        self.universe_prev = list(universe)
        # symbols that left the universe no longer count toward the current cycle or the failure list
        self.cycle_done &= current
        for sym in list(self.failed):
            if sym not in current:
                del self.failed[sym]
        for sym in list(self.deferred):
            if sym not in current:
                del self.deferred[sym]
        # Warm-up symbols remain part of the universe but are already accounted
        # for in each cycle until their history threshold is expected to be met.
        # Once due, remove the mark so the symbol is eligible for a fresh attempt.
        now = self.clock()
        for sym in current:
            deferred = self.deferred.get(sym)
            if deferred:
                if float(deferred.get("retry_at", 0) or 0) > now:
                    self.cycle_done.add(sym)
                else:
                    self.cycle_done.discard(sym)
        return added, removed

    def plan(self, universe, priority=()):
        """Prioritize unattempted symbols, then rotate through the remaining unattempted universe."""
        universe = list(dict.fromkeys(universe))
        uset = set(universe)
        now = self.clock()
        eligible = {s for s in uset
                    if float(self.failed.get(s, {}).get("retry_at", 0) or 0) <= now
                    and float(self.deferred.get(s, {}).get("retry_at", 0) or 0) <= now}
        pending = [s for s in universe if s not in self.cycle_done and s in eligible]
        prio = [s for s in dict.fromkeys(priority) if s in uset and s not in self.cycle_done and s in eligible]
        pset = set(prio)
        rest = [s for s in pending if s not in pset]
        if rest and self.cursor in rest:
            start = rest.index(self.cursor) + 1
            rest = rest[start:] + rest[:start]
        return prio + rest

    # ------------------------------------------------------------------ results
    def record(self, symbol, ok, error=None, rotating=True):
        now = self.clock()
        if self.cycle_started is None:
            self.cycle_started = now
        self.cycle_done.add(symbol)
        if rotating:
            self.cursor = symbol
        self.deferred.pop(symbol, None)
        if ok:
            self.last_seen[symbol] = now
            self.failed.pop(symbol, None)
        else:
            prev = self.failed.get(symbol, {})
            count = int(prev.get("count", 0)) + 1
            delay = min(RETRY_BASE_SECONDS * (2 ** min(count - 1, 10)), RETRY_MAX_SECONDS)
            self.failed[symbol] = {"error": str(error)[:120], "at": now, "count": count,
                                   "retry_at": now + delay}

    def record_deferred(self, symbol, error, retry_at, rotating=True):
        """Record a known history warm-up without classifying it as a transient failure."""
        now = self.clock()
        if self.cycle_started is None:
            self.cycle_started = now
        self.cycle_done.add(symbol)
        if rotating:
            self.cursor = symbol
        self.failed.pop(symbol, None)
        self.deferred[symbol] = {"error": str(error)[:160], "at": now,
                                 "retry_at": max(now + 60.0, float(retry_at))}

    def end_pass(self, universe):
        """Close the pass: if every symbol of the universe was attempted this cycle, a cycle is complete."""
        uset = set(universe)
        if uset and uset <= self.cycle_done:
            now = self.clock()
            attempted = len(uset & self.cycle_done)
            failed = len(uset & set(self.failed))
            warming_up = len(uset & set(self.deferred))
            successful = attempted - failed - warming_up
            self.cycles_completed += 1
            self.last_cycle_seconds = (now - self.cycle_started) if self.cycle_started else None
            self.last_completed_cycle = {
                "number": self.cycles_completed, "completed_at": now,
                "universe_size": len(uset), "attempted": attempted,
                "analyzed": successful, "failed": failed, "warming_up": warming_up,
                "coverage_pct": round(100.0 * successful / len(uset), 1),
                "duration_seconds": self.last_cycle_seconds,
            }
            self.cycle_started = None
            self.cycle_done = set()
        for sym in list(self.last_seen):
            if sym not in uset:
                del self.last_seen[sym]
        self.save()

    # ------------------------------------------------------------------ report
    def report(self, universe):
        now = self.clock()
        uset = set(universe)
        n = len(uset)
        attempted = len(self.cycle_done & uset)
        failed_now = len(set(self.failed) & self.cycle_done & uset)
        warming_up_now = len(set(self.deferred) & self.cycle_done & uset)
        done = attempted - failed_now - warming_up_now  # only fully analyzed symbols count as coverage
        stale = sorted(s for s in uset if now - self.last_seen.get(s, 0) > self.stale_seconds)
        never = sum(1 for s in uset if s not in self.last_seen)
        elapsed = (now - self.cycle_started) if self.cycle_started else 0.0
        eta = None
        if attempted > 0 and elapsed > 0 and n > attempted:
            eta = elapsed / attempted * (n - attempted)
        return {"source": self.source, "universe_size": n, "analyzed_this_cycle": done, "attempted_this_cycle": attempted,
                "failed_this_cycle": failed_now, "warming_up_this_cycle": warming_up_now,
                "warming_up": sum(1 for s in uset if s in self.deferred), "waiting": n - attempted,
                "coverage_pct": round(100.0 * done / n, 1) if n else 0.0,
                "cycles_completed": self.cycles_completed, "last_cycle_seconds": self.last_cycle_seconds,
                "last_completed_cycle": self.last_completed_cycle,
                "deferred_for_retry": sum(1 for s in uset if
                                           max(float(self.failed.get(s, {}).get("retry_at", 0) or 0),
                                               float(self.deferred.get(s, {}).get("retry_at", 0) or 0)) > now),
                "warming_up_sample": {s: v["error"] for s, v in list(self.deferred.items()) if s in uset},
                "eta_seconds": eta, "never_analyzed": never, "stale": len(stale), "stale_sample": stale[:10],
                "failed": len(self.failed),
                "failed_sample": {s: v["error"] for s, v in list(self.failed.items())[:10]},
                "excluded": dict(self.excluded),
                "recent_universe_changes": self.changes[-5:]}
