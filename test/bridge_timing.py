"""Pin-only timing measurements in core clocks, independent of the assembler."""
from itertools import groupby

# Require an integer duration that covers a whole 115200-baud unit interval.
STOP_MIN = 209


class ShortStop(AssertionError):
    """A physical high interval ended before one complete nominal bit."""


def check_stop(width):
    if width < STOP_MIN:
        raise ShortStop("short UART stop", width, STOP_MIN)


def uart_timing(line, starts, values):
    """Check runs of adjacent identical symbols without inventing hidden edges."""
    stops, observed_bits, starts_low = [], [], []
    for i, (a, value) in enumerate(zip(starts, values)):
        b = starts[i+1] if i+1 < len(starts) else len(line)
        bits = [0] + [(value >> k) & 1 for k in range(8)] + [1]
        runs = [(v,len(list(group))) for v, group in groupby(line[a:b])]
        expected = [(v,len(list(group))) for v, group in groupby(bits)]
        assert [v for v,_ in runs] == [v for v,_ in expected], (i, runs, expected)
        n = elapsed = 0
        for j, ((_, width), (_, count)) in enumerate(zip(runs, expected)):
            if j == len(runs)-1:
                # Last run may also contain one or more high data symbols.
                if count == 1:
                    check_stop(width)
                    stops.append(width)
                else:
                    assert width >= 208*(count-1)+STOP_MIN, (i, runs)
                assert all(line[b-STOP_MIN:b]), (i, "stop not continuously high")
            else:
                n += count
                elapsed += width
                assert 208*count <= width <= 209*count, (i, width, count)
                assert abs(3*elapsed - 625*n) <= 3, (i, elapsed, n)
                if count == 1:
                    (starts_low if j == 0 else observed_bits).append(width)
    return stops, starts_low, observed_bits


def spi_timing(samples, starts):
    """Second observer. Reconstruct SPI timing solely from sampled pad changes."""
    windows, gaps, high, low, cs_pre, cs_post = [], [], [], [], [], []
    setup, hold, miso_setup, miso_hold, clocks = [], [], [], [], []
    old = 8
    mosi_changes, miso_changes = [], []
    for tick, val in enumerate(samples):
        delta = old ^ val
        if delta & 2:
            mosi_changes.append(tick)
        if delta & 4:
            miso_changes.append(tick)
        if delta & 8:
            if val & 8:
                windows.append((cs,tick))
                assert len(edges) == 16 and edges[0][1] == 1
                cs_pre.append(edges[0][0]-cs)
                cs_post.append(tick-edges[-1][0])
                for (a, lvl), (b, _) in zip(edges, edges[1:]):
                    (high if lvl else low).append(b-a)
            else:
                cs, edges = tick, []
        if delta & 1:
            assert not val & 8
            edges.append((tick,val&1))
            if val & 1:
                clocks.append(tick)
        old = val
    assert len(windows) == len(starts)
    for i,(a,b) in enumerate(windows):
        assert a > starts[i]
        if i+1 < len(starts):
            gaps.append(starts[i+1]-b)
    assert set(high) == set(low) == {5}
    assert set(cs_pre) == {5} and set(cs_post) == {6}
    for tick in clocks:
        for changes, lead, trail in [(mosi_changes, setup, hold), (miso_changes, miso_setup, miso_hold)]:
            before = [v for v in changes if v <= tick]
            after = [v for v in changes if v > tick]
            if before:
                lead.append(tick-before[-1])
            if after:
                trail.append(after[0]-tick)
    # A MOSI transition may occur two ticks after the falling edge.
    assert min(setup, default=3) >= 3 and min(hold, default=7) >= 7
    return dict(gaps=gaps, high=high, low=low, cs_setup=cs_pre, cs_hold=cs_post,
                mosi_setup=setup, mosi_hold=hold, miso_lead=miso_setup,
                miso_trail=miso_hold, select_offsets=[a-s for (a,b),s in zip(windows,starts)])
