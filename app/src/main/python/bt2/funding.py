"""Funding payments for a held position. Rule (documented, conservative on the exit side):
a payment at time F is charged when  entry_time < F < exit_bar_end  (the exit bar counts fully, because the intrabar
exit time is unknown). Notional = qty * price at F (open of the bar containing F). Sign: accounting.funding_payment
(positive = trader pays; long pays when rate > 0)."""
import math

import accounting
from timestamp_utils import integer_vector


def clean_events(events):
    """Validate Binance-shaped funding events and return unique, sorted (integer_ms, rate) pairs."""
    if events is None:
        return []
    try:
        iterator = iter(events)
    except TypeError as exc:
        raise ValueError("funding events must be an iterable of mappings") from exc

    out, seen = [], set()
    for event in iterator:
        if not isinstance(event, dict) or "fundingTime" not in event or "fundingRate" not in event:
            raise ValueError("each funding event must contain fundingTime and fundingRate")
        raw_ts, raw_rate = event["fundingTime"], event["fundingRate"]
        if isinstance(raw_ts, bool) or isinstance(raw_rate, bool):
            raise ValueError("funding timestamp and rate must be numeric, not boolean")
        try:
            ts = int(integer_vector([raw_ts], "fundingTime", positive=True)[0])
            rate = float(raw_rate)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("funding timestamp and rate must be valid numeric values") from exc
        if not math.isfinite(rate) or abs(rate) > 0.05:
            raise ValueError("invalid funding event %r" % (event,))
        if ts in seen:
            raise ValueError("duplicate funding timestamp %d" % ts)
        seen.add(ts)
        out.append((ts, rate))
    return sorted(out)


def funding_cost(side, qty, events, t_in, t_out, price_at):
    total = 0.0
    for ts, rate in events:
        if t_in < ts < t_out:
            total += accounting.funding_payment(side, qty * price_at(ts), rate)
    return total
