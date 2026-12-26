"""Decode assembler output and explore finite instruction paths without sim.py."""
import re

from .asm import IDENT, DRIVES, SAMPLES, SYSTEM, assemble

WAIT = SAMPLES[:4]


def decode(w):
    op, arg = w >> 12, w & 4095
    if op == 0:
        return SYSTEM[arg]
    if op in (3, 4):
        return (DRIVES if op == 3 else SAMPLES)[w & 15]
    if op == 7:
        return "DY" if w & 128 else "DX"
    if op == 10:
        return ("V", "E", "APPLY")[arg >> 8]
    return {1: "D", 2: "AT", 5: "LIT", 6: "BR", 8: "CALL", 9: "TRAP", 11: "PER"}[op]


def pin(w):
    i = (w & 4095) >> 4
    return f"P{i}" if i < 8 else ("O" if w >> 12 == 3 else "I") + str(i - 8)


def classify(w):
    op = decode(w)
    if op == "D":
        return f"{(w & 4095)+1} occupied"
    if op in ("AT", "PER"):
        return f"until anchor+{w & 4095}, >=1" + (", reanchor" if op == "PER" else "")
    if op in WAIT:
        return "1..infinite, synchronized " + pin(w)
    if op in SAMPLES:
        return "1, capture " + pin(w) + " at retire-2"
    if op in DRIVES:
        return "1, update " + pin(w)
    return {"PULL": "1 or wait/fault on empty", "PUSH": "1, full faults/drops",
            "MARK": "1, set anchor", "BR": "1 either way", "DX": "1, --X mod 256",
            "DY": "1, --Y mod 256", "CALL": "1, push PC+1 or fault",
            "RET": "1, pop or fault", "HALT": "1, retain pads", "TRAP": "1, release",
            "V": "1, stage value", "E": "1, stage enables",
            "APPLY": "1, commit both banks P[7:0]"}.get(op, "1")


def listing(source):
    image = assemble(source)
    rows, labels = [], []
    for n, raw in enumerate(source.splitlines(), 1):
        s = re.split(r"[;#]", raw, maxsplit=1)[0].strip()
        while match := re.match(rf"({IDENT})\s*:\s*", s):
            labels.append(match[1])
            s = s[match.end():]
        if not s or s.upper().startswith(".OD"):
            continue
        pc = len(rows)
        w = image.words[pc]
        op, dest = decode(w), w & 127
        targets = [(pc + 1) % 128]
        if op in ("HALT", "TRAP", "RET"):
            targets = ["stack"] if op == "RET" else []
        elif op in ("BR", "DX", "DY", "CALL"):
            targets = [dest] + ([] if op == "CALL" or w >> 7 == 0xC0 else targets)
        rows.append(dict(pc=pc, line=n, labels=labels, word=f"{w:04X}", source=s,
                         op=op, timing=classify(w), successors=targets))
        labels = []
    assert len(rows) == image.used
    return image, rows


def bounds(image, tx=0, cfg=3, wait_max=None, limit=50000):
    """No host service. Split opaque branches. Track bounds on time and anchor age.

    Per-wait caps are inclusive attempts. An uncapped sample wait can finish on
    its first attempt or arbitrarily late. Never infer a finite bound at cutoff.
    """
    wait_max = wait_max or {}
    for key, value in wait_max.items():
        if not isinstance(value, int) or value < 1 or (key != "*" and not key.isdecimal()):
            raise ValueError("use positive wait caps keyed by decimal PC or *")
    # pc, X, Y, stack, TX occupancy, RX occupancy
    todo = [((0, 0, 0, (), tx, 0), 0, 0, 0, 0)]
    active, issues, ends, visits = set(), set(), {}, {}
    steps = forks = max_depth = 0

    def merge(table, key, low, high):
        a, b = table.get(key, (low, high))
        table[key] = [min(a, low), None if b is None or high is None else max(b, high)]

    while todo:
        state, *times = todo.pop()
        if not times:
            active.remove(state)
            continue
        pc, x, y, stack, tx, rx = state
        if state in active:
            issues.add(f"possible cycle at PC {pc}")
            continue
        if steps >= limit:
            issues.add("exploration limit")
            break
        steps += 1
        active.add(state)
        todo.append((state,))
        lo, hi, age_min, age_max = times
        merge(visits, pc, lo + 1, None if hi is None else hi + 1)
        w = image.words[pc]
        op, arg, dest = decode(w), w & 4095, w & 127
        following = (pc + 1) % 128
        pcs, end = [following], None
        cost = cap = arg + 1 if op == "D" else 1
        if op in WAIT:
            cap = wait_max.get(str(pc), wait_max.get("*"))
            if cap is None:
                issues.add(f"unbounded {op} at PC {pc}")
        elif op == "PULL":
            if tx:
                tx -= 1
            elif cfg & 1:
                issues.add(f"blocked PULL at PC {pc} without refill")
                continue
            else:
                end = "TX underflow"
        elif op == "PUSH":
            if rx < 8:
                rx += 1
            elif cfg & 2:
                end = "RX overflow"
            else:
                issues.add(f"possible dropped byte at PC {pc}")
        elif op == "LIT":
            if arg >> 8 == 2:
                x = w & 255
            if arg >> 8 == 3:
                y = w & 255
        elif op in ("DX", "DY"):
            v = ((x if op == "DX" else y) - 1) % 256
            if op == "DX":
                x = v
            else:
                y = v
            if v:
                pcs = [dest]
        elif op == "BR":
            cond = arg >> 7
            known = {0: True, 7: tx == 0, 8: rx == 8, 9: x == 0, 10: y == 0}
            if cond not in known:
                forks += 1
                pcs = sorted({dest, following})
            elif known[cond]:
                pcs = [dest]
        elif op == "CALL":
            if len(stack) == 2:
                end = "stack overflow"
            else:
                stack += (following,)
                max_depth = max(max_depth, len(stack))
                pcs = [dest]
        elif op == "RET":
            if stack:
                pcs, stack = [stack[-1]], stack[:-1]
            else:
                end = "stack underflow"
        elif op in ("HALT", "TRAP"):
            end = op if op == "HALT" else f"TRAP {arg}"

        # Within a fixed path segment, earlier wait choices cannot postpone
        # retirement. MARK/PER reset age on both extremal paths.
        if op in ("AT", "PER"):
            cost = max(1, arg - age_min)
            if age_max is not None:
                cap = max(1, arg - age_max)
        lo += cost
        age_min += cost
        hi = None if hi is None or cap is None else hi + cap
        age_max = None if age_max is None or cap is None else age_max + cap
        if op in ("MARK", "PER"):
            age_min = age_max = 0
        if end:
            merge(ends, end, lo, hi)
        else:
            for nxt in pcs:
                todo.append(((nxt, x, y, stack, tx, rx), lo, hi, age_min, age_max))

    status = "conditional" if wait_max else "bounded"
    if any(s.startswith(("blocked", "unbounded")) for s in issues):
        status = "unbounded"
    elif any(s.startswith(("possible cycle", "exploration")) for s in issues):
        status = "unknown"
    upper = max((b for a, b in ends.values()), default=None) if status in (
        "conditional", "bounded") else None
    return dict(status=status, latest_terminal=upper, terminal_ranges=ends,
                issue_ranges=visits, diagnostics=sorted(issues), wait_max=wait_max,
                explored=steps, opaque_forks=forks, max_depth=max_depth)
