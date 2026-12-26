"""Protocol-independent integer tick checks on named event streams."""
from bisect import bisect_left, bisect_right


def select(events, spec):
    if isinstance(spec, str):
        return events.get(spec, [])
    if set(spec) - {"event", "start", "stop", "step"}:
        raise ValueError(f"unknown selector field in {spec}")
    return events.get(spec["event"], [])[slice(spec.get("start"), spec.get("stop"), spec.get("step"))]


def evaluate(events, rule):
    """Closed intervals. No interpolation or implicit truncation on unequal streams."""
    kind, name = rule.get("kind", "pair"), rule["name"]
    if set(rule) - {"kind", "name", "from", "to", "min", "max"}:
        raise ValueError(f"unknown check field in {name}")
    low, high = rule.get("min"), rule.get("max")
    if low is None and high is None:
        raise ValueError("specify min and/or max")
    a = select(events, rule["from"])
    missing = None
    if kind == "count":
        pairs = [(0, len(a))]
    elif kind == "period":
        pairs = list(zip(a, a[1:]))
    else:
        b = select(events, rule["to"])
        if kind == "pair":
            if len(a) != len(b):
                missing = f"unequal counts {len(a)} vs {len(b)}"
            pairs = list(zip(a, b))
        elif kind in ("setup", "hold"):
            # Search around each reference edge, including coincident changes.
            pairs = []
            for t in a:
                i = bisect_right(b, t)-1 if kind == "setup" else bisect_left(b, t)
                if i < 0 or i >= len(b):
                    missing = f"no bounding transition at {t}"
                    break
                pairs.append((b[i], t) if kind == "setup" else (t, b[i]))
        else:
            raise ValueError(f"unknown rule kind {kind}")
    if not pairs:
        missing = missing or "no observations"
    values = [end-start for start, end in pairs]
    margins = [min(([v-low] if low is not None else []) + ([high-v] if high is not None else []))
               for v in values]
    worst = margins.index(min(margins)) if margins else None
    return dict(name=name, kind=kind, observations=len(values), minimum=min(values, default=None),
                maximum=max(values, default=None), margin=min(margins, default=None),
                witness=pairs[worst] if margins else None, missing=missing,
                status="MISSING" if missing else "FAIL" if min(margins) < 0 else "PASS")
