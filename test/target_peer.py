"""Independent 1 ps SPI controller schedule and package-pin observer.

No sequencer imports, DUT hierarchy, instruction callbacks or predicted edges.
Times are relative to a falling core edge. No input is changed on a rising edge.
"""
from bisect import bisect_right

P = 41666
HALF = P // 2
SEED = 0x5EED40
PHASES = [11, P//8, P//4, HALF-1, HALF+1, 5*P//8, 3*P//4, P-11]
# These limits are external controller requirements, in core clocks.
SETUP, HOLD, RELEASE = 1, 1, 12


def octets(values):
    return bytes(sum(b << (7-i) for i, b in enumerate(values[n:n+8]))
                 for n in range(0, len(values), 8))


def frame(tx=0xA5, rx=0xAA, *, high=12, low=12, phase=11, select=16, tail=10,
          gap=20, extra=0, lead=None, keep=None, abort=None, delta=None, stall=0):
    """tx is the controller's MOSI payload, rx is its expected MISO payload.
    A cut hN stops with clock high on bit N. lN stops after falling edge N.
    delta optionally moves CS relative to that last edge in core ticks.
    """
    tx = bytes([tx]) if isinstance(tx, int) else bytes(tx)
    rx = bytes([rx]) if isinstance(rx, int) else bytes(rx)
    assert len(tx) == len(rx)
    return dict(tx=tx.hex(), rx=rx.hex(), high=high, low=low, phase=phase,
                select=select, tail=tail, gap=gap, extra=extra, lead=lead,
                keep=keep, abort=abort, delta=delta, stall=stall)


def schedule(batch, end_idle=24):
    """Build the entire exchange before running the device."""
    changes = {}
    frames = []

    def set_pin(t, bit, level):
        t = round(t)
        assert t % P != HALF, ("input on core edge", t)
        changes.setdefault(t, {})[bit] = level

    base = 12*P
    for s in batch:
        cs = base + s["phase"]
        set_pin(cs, 3, 0)
        bits = [b >> k & 1 for b in bytes.fromhex(s["tx"]) for k in reversed(range(8))]
        rises, falls = [], []
        rise = cs + s["select"]*P
        cut = s["abort"]
        off = cs + s["select"]*P
        for index, bit in enumerate(bits, 1):
            if cut == "pre":
                break
            start = (falls[-1] if falls else cs) if s["lead"] is None else rise-s["lead"]*P
            set_pin(start, 1, bit)
            rises.append(round(rise))
            set_pin(rise, 0, 1)
            if s["keep"] is not None:
                set_pin(rise+s["keep"]*P, 1, 1-bit)
            if cut == "h"+str(index):
                off = rise + (s["delta"] if s["delta"] is not None else s["high"]/2)*P
                break
            fall = rise+s["high"]*P
            falls.append(round(fall))
            set_pin(fall, 0, 0)
            off = fall+s["tail"]*P
            if cut == "l"+str(index):
                off = fall + (s["delta"] if s["delta"] is not None else s["tail"])*P
                break
            rise = fall+(s["low"]+(s["extra"] if index % 8 == 0 else 0))*P
        off = round(off+s["stall"]*P)
        set_pin(off, 3, 1)
        frames.append(dict(cs=cs, off=off, rises=rises, falls=falls, spec=s))
        base = off+round(s["gap"]*P)-s["phase"]
        if len(rises) != len(falls) and s is not batch[-1]:
            # Restore mode-0 idle only after the release deadline has elapsed.
            set_pin(off+14*P, 0, 0)
    pins, events = 8, []
    for t, group in sorted(changes.items()):
        before = pins
        for i, v in group.items():
            pins = (pins & ~(1 << i)) | v << i
        if pins != before:
            events.append([t, pins])
    return dict(events=events, frames=frames, cycles=(max(changes)+P-1)//P + end_idle)


def inspect(plan, outputs):
    """Vector changes are [ps, output data, output enable]. Never infer OE from data."""
    assert outputs[0][0] == 0 and outputs[0][2] == 0
    assert all(oe in (0, 4) and not data & ~4 for _, data, oe in outputs), outputs[:5]
    ts = [t for t, _, _ in outputs]
    reports = []
    for j, f in enumerate(plan["frames"]):
        cs, off, rises = f["cs"], f["off"], f["rises"]
        stop = plan["frames"][j+1]["cs"] if j+1 < len(plan["frames"]) else plan["cycles"]*P
        within = [(t, d, oe) for t, d, oe in outputs if cs <= t < stop]
        starts = [t for t, d, oe in within if oe and not outputs[bisect_right(ts,t)-2][2]]
        ends = [t for t, d, oe in within if not oe]
        errors, bits, setups, holds = [], [], [], []
        if len(starts) != 1 or starts[0] >= off:
            errors.append("ownership")
        if len(ends) != 1 or not off <= ends[0] <= off+RELEASE*P:
            errors.append("release")
        for k,t in enumerate(rises):
            if t >= off:
                continue
            idx = bisect_right(ts, t)-1
            previous, data, oe = outputs[idx]
            if oe != 4:
                errors.append("undriven")
            bits.append(data >> 2 & 1)
            setups.append(t-previous)
            nxt = ts[idx+1] if idx+1 < len(ts) else stop
            holds.append(nxt-t)
            if setups[-1] < SETUP*P:
                errors.append("setup")
            if holds[-1] < HOLD*P:
                errors.append("hold")
            if k < len(f["falls"]) and nxt < min(off, f["falls"][k]):
                errors.append("changed_high")
        expected = [b >> i & 1 for b in bytes.fromhex(f["spec"]["rx"]) for i in reversed(range(8))]
        if bits != expected[:len(bits)]:
            errors.append("miso")
        if not f["spec"]["abort"] and len(bits) != len(expected):
            errors.append("length")
        if any(oe for t, d, oe in within if t >= off+RELEASE*P):
            errors.append("late_drive")
        reports.append(dict(faults=sorted(set(errors)),
            first_ps=starts[0]-cs if starts else None,
            release_ps=ends[0]-off if ends else None,
            setup_ps=min(setups, default=None), hold_ps=min(holds, default=None),
            sampled="".join(map(str,bits)), final_oe=outputs[bisect_right(ts,stop-1)-1][2]))
    return reports
