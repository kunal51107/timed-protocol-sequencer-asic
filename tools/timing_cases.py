"""Reproducible external stimuli for the supplied example contracts only."""
from fractions import Fraction
from math import ceil


def bridge(s):
    # Continuous 8N1 source. Round absolute times to capture edges only once.
    bit = Fraction(24000000 * 100, 115200 * s.get("rate", 100))
    edges = {}
    for j, byte in enumerate(s["requests"]):
        start = 300 + Fraction(str(s.get("phase", 0))) + j * (10 * bit + s.get("idle", 0))
        for i, value in enumerate([0] + [(byte >> k) & 1 for k in range(8)] + [1]):
            edges[ceil(start + i * bit)] = value
    replies = iter(s["responses"])
    launch = {}
    rx = miso = cs = 1
    clk = shift = left = 0

    def drive(t, m, external):
        nonlocal rx, miso, cs, clk, shift, left
        rx = edges.get(t, rx)
        new_cs = m.pads() >> 3 & 1
        new_clk = m.pads() & 1
        if not new_cs and (cs or (clk and not new_clk and left)):
            if cs:
                shift, left = next(replies, 255), 8
            left -= 1
            launch[t + s.get("extra", 0)] = shift >> 7 & 1
            shift <<= 1
        if t in launch:
            drive.events["available P2"].append(t)
        miso = launch.get(t, miso)
        cs, clk = new_cs, new_clk
        return m.pads((external & ~20) | rx << 4 | miso << 2)
    drive.events = {"available P2": []}
    return drive


def i2c(s):
    # Released clock counts include the repeated START between bytes 2 and 3.
    n = until = old = 0

    def drive(t, m, external):
        nonlocal n, until, old
        if old & 2 and not m.p_oe & 2:
            n += 1
            until = t + (s.get("stretch", 0) if n == 1 else 0)
        old = m.p_oe
        if n in (9, 18, 28) and not old & 2:
            external &= ~1
        if t < until:
            external &= ~2
        return m.pads(external)
    return drive


def onewire(s):
    release = low = None

    def drive(t, m, external):
        nonlocal release, low
        if m.p_oe & 1:
            if low is None:
                low = t
        elif low is not None:
            if t - low > 10000:
                release = t
            low = None
        if release and 1000 <= t - release < 3000:
            external &= ~1
        return m.pads(external)
    return drive


def stimulus(s):
    if "peer" not in s:
        return None
    factory = {"bridge": bridge, "i2c": i2c, "onewire": onewire}.get(s["peer"])
    if not factory:
        raise ValueError("unknown stimulus peer")
    return factory(s)
