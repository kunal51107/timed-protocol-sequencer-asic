"""Record external pins only. Compact change lists keep CI evidence replayable."""
import base64
import hashlib
import json
from pathlib import Path
import zlib

OUT = Path(__file__).resolve().parent / "output"
PERIOD = 41666
SIGNALS = ("clk", "rst_n", "ena", "rx", "tx", "cs_n", "sck", "mosi",
           "miso", "h_cs_n", "h_sck", "h_mosi", "busy", "irq", "ready", "h_miso")
VECTORS = ("uio_oe", "uio_out", "uio_in", "ui_in", "uo_out")


def export(name, report):
    """Save raw transition data for audit and exact replay outside CI."""
    raw = json.dumps(report, separators=(",", ":"), sort_keys=True).encode()
    OUT.mkdir(exist_ok=True)
    (OUT / (name + ".json")).write_bytes(raw)
    # GitHub Actions job logs also carry the compact public pin evidence.
    packed = base64.b64encode(zlib.compress(raw, 9)).decode()
    for i in range(0, len(packed), 700):
        print("BRIDGE_DATA", name, i, packed[i:i+700], flush=True)
    print("BRIDGE_SHA256", name, hashlib.sha256(raw).hexdigest(), flush=True)


def render(report, path):
    """Render changes in ps. Time zero is a falling edge before the payload."""
    clk = report["period_ps"]
    length = report["cycles"]
    events = {}
    for ts, key, value in report["transitions"]:
        events.setdefault(ts, {})[key] = value
    with Path(path).open("w", encoding="ascii", newline="\n") as out:
        out.write("$timescale 1ps $end\n$scope module pins $end\n")
        for name in SIGNALS + VECTORS:
            width = 8 if name in VECTORS else 1
            out.write(f"$var wire {width} v{name} {name} $end\n")
        out.write("$upscope $end\n$enddefinitions $end\n")
        for t in sorted(set(events) | set(range(0, length*clk+1, clk//2))):
            out.write(f"#{t}\n")
            if t % (clk//2) == 0:
                out.write(f"{t//(clk//2)%2}vclk\n")
            for key,val in sorted(events.get(t, {}).items()):
                if key in VECTORS:
                    out.write(f"b{val:08b} v{key}\n")
                else:
                    out.write(f"{val}v{key}\n")


class Trace:
    def __init__(self, host):
        self.values, self.changes = {}, []
        self.length = 0
        self.set(0, ena=1, rst_n=1)
        self.outputs(0, host.data, host.oe, host.out)

    def set(self, ts, **values):
        for key, value in values.items():
            if self.values.get(key) != value:
                self.changes.append((ts, key, value))
                self.values[key] = value

    def inputs(self, ts, ui, pad, rst):
        self.set(ts, ui_in=ui, uio_in=pad, rst_n=rst, rx=pad>>4 & 1,
                 miso=pad>>2 & 1, h_cs_n=ui>>4 & 1, h_sck=ui>>5 & 1, h_mosi=ui>>6 & 1)

    def outputs(self, ts, data, oe, out):
        # Output aliases show latch values. OE distinguishes a released pad.
        self.set(ts, uio_oe=oe, uio_out=data, uo_out=out, sck=data & 1,
                 mosi=data>>1 & 1, cs_n=data>>3 & 1, tx=data>>5 & 1,
                 busy=out>>6 & 1, irq=out>>7 & 1, ready=out>>5 & 1, h_miso=out>>4 & 1)

    def save(self, name, context):
        report = dict(period_ps=PERIOD, cycles=self.length,
                      transitions=self.changes, context=context)
        export(name, report)
        render(report, OUT / (name+".vcd"))


if __name__ == "__main__":
    import sys
    for filename in sys.argv[1:]:
        p = Path(filename)
        render(json.loads(p.read_text()), p.with_suffix(".vcd"))
