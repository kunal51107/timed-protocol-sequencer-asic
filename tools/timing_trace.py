"""Observe the existing cycle model. All times relative to accepted RUN."""
from collections import defaultdict

from .sim import Simulator
from .timing_paths import DRIVES, SAMPLES, WAIT, decode, pin


def started(image, tx=(), cfg=3):
    m = Simulator()
    for _ in range(3):
        m.tick()
    m.load(image)
    for b in tx:
        if m.command(0x20, lo=b) >> 24:
            raise ValueError("TX prefill exceeds capacity")
    if m.command(0x15, lo=cfg) >> 24 or m.command(0x13) >> 24:
        raise ValueError("CONFIG or RUN rejected")
    return m


def record(image, scenario, peer=None):
    m = started(image, scenario.get("tx", []), scenario.get("cfg", 3))
    events, rows, diagnostics = defaultdict(list), [], []
    changes = defaultdict(list)
    for t, name, v in scenario.get("inputs", []):
        if t < 1 or name not in [f"P{i}" for i in range(8)] + [f"I{i}" for i in range(4)] or v not in (0, 1):
            raise ValueError("expected [positive tick, P0..P7 or I0..I3, 0 or 1]")
        changes[t].append((name, v))
    commands = dict(scenario.get("commands", []))
    if len(commands) != len(scenario.get("commands", [])) or any(t < 1 for t in commands):
        raise ValueError("host commands require distinct positive ticks")
    last = max(commands, default=0)
    if last > scenario.get("cycles", 10000):
        raise ValueError("host command beyond horizon")
    external, ui, anchor, issue = 255, 0x10, 0, 1
    events["RUN"].append(0)
    events["anchor"].append(0)
    pending = None
    for t in range(1, scenario.get("cycles", 10000) + 1):
        for name, v in changes[t]:
            i = int(name[1])
            prior = (external if name[0] == "P" else ui) >> i & 1
            if v != prior:
                events[("input rise " if v else "input fall ") + name].append(t)
            if name[0] == "P":
                external = (external & ~(1 << i)) | v << i
            else:
                ui = (ui & ~(1 << i)) | v << i
        pad = m.pads(external) if peer is None else peer(t, m, external)
        pc, busy = m.pc, m.busy
        w = image.words[pc]
        op, arg = decode(w), w & 4095
        before = m.p_data | m.o << 8
        oe, tx, rx, depth = m.p_oe, m.tx.count, m.rx.count, m.depth
        command = commands.get(t)
        cmd = {"STOP": 0x14, "RUN": 0x13, "CLEAR": 0x16}.get(command)
        if command == "RESET":
            m.set_reset(False)
            m.set_reset(True)
            events["RESET"].append(t)
            pending = None
        else:
            if command and cmd is None:
                raise ValueError("unknown host command")
            if busy and t == issue and cmd != 0x14:
                events[f"issue {op}"].append(t)
                events[f"issue @{pc}"].append(t)
            if busy and op in SAMPLES:
                i = arg >> 4
                level, prev = (m.f2 >> i) & 1, (m.h >> i) & 1
            if busy and op == "BR":
                taken = (True, m.b, not m.b, m.q, not m.q, m.t & 1, m.t >> 7,
                         not tx, rx == 8, not m.x, not m.y)[arg >> 7]
            if busy and op in ("AT", "PER"):
                waiting = m.age + 1 < arg
            reply = m.tick(ui_in=ui, uio_in=pad, decoded=(cmd << 24, 32) if cmd else None)
            if cmd:
                if reply >> 24:
                    raise ValueError(f"{command} rejected at {t}")
                events[command].append(t)
                if command in ("STOP", "RUN"):
                    busy, pending, issue = False, None, t + 1
                    if command == "RUN":
                        anchor = t
                        events["anchor"].append(t)

        after = m.p_data | m.o << 8
        mask = before ^ after
        while mask:
            bit = mask & -mask
            i = bit.bit_length() - 1
            name = f"P{i}" if i < 8 else f"O{i-8}"
            events["edge " + name].append(t)
            events[("rise " if after & bit else "fall ") + name].append(t)
            mask ^= bit
        mask = oe ^ m.p_oe
        while mask:
            bit = mask & -mask
            i = bit.bit_length() - 1
            events[("enable " if m.p_oe & bit else "release ") + f"P{i}"].append(t)
            mask ^= bit
        if not busy or command == "RESET":
            if t >= last and not m.busy:
                break
            continue
        held = ((op == "D" and m.delay) or (op == "PULL" and not tx and m.busy)
                or (op in ("AT", "PER") and waiting)
                or (op in WAIT and not (not level, level, level > prev, level < prev)[arg & 15]))
        if held:
            pending = dict(pc=pc, issue=issue, op=op)
            continue
        pending = None
        events[op].append(t)
        events[f"@{pc}"].append(t)
        row = dict(pc=pc, op=op, issue=issue, retire=t, cost=t-issue+1, next=m.pc,
                   data=after, oe=m.p_oe, mode=m.mode.name)
        if op in SAMPLES:
            row.update(capture=t-2, level=level)
            events[f"sample {op} {pin(w)}"].append(t-2)
        if op in DRIVES:
            events[f"write {op} {pin(w)}"].append(t)
        if op in ("PUSH", "PULL"):
            row.update(tx=[tx, m.tx.count], rx=[rx, m.rx.count], byte=m.r if op == "PUSH" else m.t)
            if op == "PUSH" and rx == 8 and m.busy:
                diagnostics.append(f"DROP at PC {pc}, tick {t}")
        if op in ("BR", "DX", "DY"):
            row["taken"] = bool(taken if op == "BR" else m.x if op == "DX" else m.y)
        if op in ("CALL", "RET"):
            row["depth"] = [depth, m.depth]
        if op in ("AT", "PER"):
            due = anchor + arg
            row.update(deadline=due, slack=due-issue, late=max(0, issue-due))
            if issue > due:
                events["late " + op].append(t)
                diagnostics.append(f"LATE {op} at PC {pc}, tick {t}, by {issue-due}")
        if op in ("MARK", "PER"):
            anchor = row["anchor"] = t
            events["anchor"].append(t)
        if m.mode.name == "FAULT":
            row.update(errors=m.errors, detail=m.detail)
            events["FAULT"].append(t)
            diagnostics.append(f"FAULT at PC {pc}, tick {t}, errors {m.errors}, detail {m.detail}")
        rows.append(row)
        issue = t + 1
        if not m.busy and t >= last:
            break
    else:
        diagnostics.append("HORIZON reached")
    events.update(getattr(peer, "events", {}))
    return dict(cycles=t, state=m.mode.name, errors=m.errors, pending=pending, events=dict(events),
                timeline=rows, diagnostics=diagnostics)
