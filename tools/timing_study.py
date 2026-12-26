"""Generate reproducible per-program reports and bridge sensitivity runs."""
import argparse
import json
from pathlib import Path

from .timing import ROOT, analyze, contract_for, render


def simulate(original=False, **params):
    path = ROOT / "examples" / ("bridge_fast.asm" if original else "bridge.asm")
    contract = contract_for(path)
    contract["scenario"].update(params)
    return analyze(path.read_text(), contract)


def translation(report):
    """Recover driven bits at SPI rises and UART symbol writes."""
    e = report["observed"]["events"]
    rows = report["observed"]["timeline"]
    data = {r["retire"]: r["data"] for r in rows}

    def unpack(times, pin, lsb):
        bits = [(data[t] >> pin) & 1 for t in times]
        if len(bits) % 8:
            raise ValueError("incomplete stream")
        return bytes(sum(v << (k if lsb else 7-k) for k, v in enumerate(bits[i:i+8]))
                     for i in range(0, len(bits), 8)).hex()
    return unpack(e["rise P0"], 1, False), unpack(e["write OUTL P5"], 5, True)


def metrics(report):
    e = report["observed"]["events"]
    check = {r["name"]: r for r in report["checks"]}
    rise, fall = e["rise P0"], e["fall P0"]
    start = e["sample FALL P4"]
    # The zero-reply experiment exposes a physical rise after each low run.
    # Omit the marker and the separately timed drain for comparison with RTL.
    tx = e["write LO P5"]
    spans = []
    if not any(report["contract"]["scenario"]["responses"]):
        for a, b in zip(tx[1:15], tx[2:16]):
            mid, = [t for t in e["rise P5"] if a < t < b]
            spans.append([b-a, mid-a, b-mid])
    def limits(values):
        return [min(values), max(values)]
    periods = [v-u for i, (u, v) in enumerate(zip(rise, rise[1:])) if i % 8 != 7]
    return dict(spans=spans, mhz=24/max(periods), periods=limits(periods),
                cs_setup=limits([b-a for a, b in zip(e["fall P3"], rise[::8])]),
                cs_hold=limits([b-a for a, b in zip(fall[7::8], e["rise P3"][1:])]),
                gaps=limits([b-a for a, b in zip(e["rise P3"][1:], start[1:])]),
                select_offsets=limits([b-a for a, b in zip(start, e["fall P3"])]),
                high=limits([b-a for a, b in zip(rise, fall)]),
                low=limits([b-a for i, (a, b) in enumerate(zip(fall, rise[1:])) if i % 8 != 7]),
                offsets={k:v["minimum"] for k,v in check.items()},
                failures=[k for k, v in check.items() if v["status"] != "PASS"])


def study():
    results = {}
    for original in (False, True):
        for rate, idle in [(98, 0), (99, 0), (100, 0), (101, 0), (102, 0), (101, 21), (102, 42)]:
            r = simulate(original, rate=rate, idle=idle, requests=list(range(16)), responses=[0]*16)
            # Separately stress every MOSI edge using alternating bits.
            patterned = simulate(original, rate=rate, idle=idle)
            data = metrics(r)
            data.update(pattern_checks=patterned["checks"], pattern_verdict=patterned["verdict"],
                        translation=translation(r))
            results[f"{'original' if original else 'fixed'}_{rate}_{idle}"] = data
    for extra in (0, 1, 2, 3, 4, 5):
        r = simulate(extra=extra)
        request, response = translation(r)
        e = r["observed"]["events"]
        # Peer applies data on falling core edge after launch plus extra cycles.
        launches = sorted(e["fall P3"] + [t for i, t in enumerate(e["fall P0"]) if i % 8 != 7])
        lead = min(t-a-0.5-extra for t, a in zip(e["sample INL P2"], launches))
        results[f"miso_extra_{extra}"] = dict(lead_ticks=lead, lead_ns=lead*1000/24,
            request=request, response=response, correct=response == "96" + "55"*16,
            contract=r["verdict"])
    return results


def generate(directory):
    directory.mkdir(exist_ok=True, parents=True)
    for file in sorted((ROOT / "examples").glob("*.asm")):
        for stretch in ([0, 80] if file.stem in ("std", "fast") else [0]):
            doc = contract_for(file)
            if stretch:
                doc["scenario"]["stretch"] = stretch
            name = file.stem + ("_stretch" if stretch else "")
            r = analyze(file.read_text(encoding="utf-8"), doc)
            (directory / (name + ".md")).write_text(render(r, name), encoding="utf-8")
            (directory / (name + ".json")).write_text(json.dumps(r, indent=2), encoding="utf-8")
            print(name, r["verdict"], r["static"]["status"], r["observed"]["cycles"])
            if (r["verdict"] == "PASS") != (name != "bridge_fast"):
                raise ValueError(name)
    (directory / "bridge_study.json").write_text(json.dumps(study(), indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    generate(parser.parse_args().directory)
