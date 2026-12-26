"""Timing analyzer adapter for external-controller schedules and archived pin replay."""
import argparse
import json
from pathlib import Path
import sys

from .timing import ROOT, analyze, render
from .timing_trace import record
from .asm import assemble
sys.path.insert(0, str(ROOT / "test"))
from target_peer import P, HALF, frame, inspect, schedule

POLL = (ROOT / "examples/target/mode0.asm").read_text()
BLOCK = (ROOT / "test/target_blocking.asm").read_text()
PAIR = POLL.replace("LY 1", "LY 2")


def scenario(plan, tx):
    changes = [[1,"P0",0],[1,"P1",0]]
    last = 8
    for t, pins in plan["events"]:
        tick = (t+HALF)//P + 1
        for bit in (0, 1, 3):
            if (last ^ pins) & (1 << bit):
                changes.append([tick, "P"+str(bit), (pins >> bit) & 1])
        last = pins
    return dict(inputs=changes, tx=list(tx), cycles=plan["cycles"])


def vectors(trace):
    result = [[0,0,0]]
    for r in trace["timeline"]:
        pair = [r["data"], r["oe"]]
        if result[-1][1:] != pair:
            result.append([(r["retire"]-1)*P+HALF, *pair])
    return result


def predict(src, batch, tx=None, end_idle=24):
    plan = schedule(batch, end_idle)
    if tx is None:
        tx = bytes.fromhex("".join(s["rx"] for s in batch))
    trace = record(assemble(src), scenario(plan, tx))
    outputs = vectors(trace)
    rx = bytes(r["byte"] for r in trace["timeline"] if r["op"] == "PUSH" and r["rx"][0] < 8)
    return inspect(plan, outputs), rx.hex(), trace, outputs


def crosscheck(path):
    """Replay the recorded controller inputs, comparing every P output and OE edge."""
    group = path.stem
    src = BLOCK if group == "blocking" else PAIR if group == "pair" else POLL
    rows = json.loads(path.read_text())
    matched = 0
    for key, row in rows.items():
        if "batch" not in row or group == "mutations":
            continue
        plan = schedule(row["batch"],4096 if row["mode"] == "stuck" else 24)
        trace = record(assemble(src),scenario(plan,bytes.fromhex(row["prefill"])))
        if vectors(trace) != row["outputs"]:
            raise ValueError(f"output mismatch {group}/{key}")
        received = bytes(r["byte"] for r in trace["timeline"] if r["op"]=="PUSH").hex()
        if received != row["received"]:
            raise ValueError(f"payload mismatch {group}/{key}")
        matched += 1
    return matched


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--records",type=Path,help="directory of raw RTL or GLS group JSON files")
    args = parser.parse_args()
    args.directory.mkdir(exist_ok=True,parents=True)
    for name,src,batch in [
        ("poll",POLL,[frame(85,170)]),
        ("pair",PAIR,[frame([85,150],[170,170],extra=8)]),
        ("abort",POLL,[frame(abort="l3",delta=1,phase=HALF+1),frame(85,51)]),
        ("blocking",BLOCK,[frame(85,170)]),
        ("stuck",BLOCK,[frame(abort="h3")])]:
        plan = schedule(batch)
        doc = json.loads((ROOT/"contracts/spi_target.json").read_text()) if name=="poll" else {}
        doc["scenario"] = scenario(plan,bytes.fromhex("".join(s["rx"] for s in batch)))
        result = analyze(src,doc)
        if name=="poll" and result["verdict"]!="PASS":
            raise ValueError("target contract failed")
        (args.directory/(name+".json")).write_text(json.dumps(result,indent=2),encoding="utf8")
        (args.directory/(name+".md")).write_text(render(result,name),encoding="utf8")
        print(name, result["words"], result["static"]["status"], result["observed"]["pending"])
    if args.records:
        counts = {p.stem:crosscheck(p) for p in sorted(args.records.glob("*.json"))}
        if not counts or not sum(counts.values()):
            raise ValueError("no pin observations")
        print("Model and pin matches",counts)
        (args.directory/"matches.json").write_text(json.dumps(counts,indent=2))


if __name__=="__main__":
    main()
