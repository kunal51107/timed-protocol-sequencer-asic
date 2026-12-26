"""CLI and public entry point for the sequencer's cycle timing analyzer."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.timing_cases import stimulus
from tools.timing_paths import bounds, listing
from tools.timing_rules import evaluate
from tools.timing_trace import record

ROOT = Path(__file__).resolve().parents[1]


def contract_for(path):
    name = "bridge" if path.stem == "bridge_fast" else path.stem
    file = ROOT / "contracts" / (name + ".json")
    if path.resolve().parent == (ROOT / "examples").resolve() and file.is_file():
        return json.loads(file.read_text(encoding="utf-8"))
    return {}


def analyze(source, contract=None, limit=50000):
    contract = contract or {}
    if set(contract) - {"assumptions", "rules", "scenario", "wait_max"}:
        raise ValueError("unexpected contract property")
    image, rows = listing(source)
    s = contract.get("scenario", {})
    allowed = {"cycles", "tx", "cfg", "inputs", "commands", "peer"}
    allowed.update({"bridge": {"requests", "responses", "phase", "rate", "idle", "extra"},
                    "i2c": {"stretch"}}.get(s.get("peer"), set()))
    if set(s) - allowed:
        raise ValueError("unexpected scenario property")
    if any(s.get(k, 0) < 0 for k in ("idle", "extra", "stretch")) or s.get("rate", 100) <= 0:
        raise ValueError("invalid time or rate")
    if s.get("cycles", 1) < 1 or limit < 1:
        raise ValueError("cycle and search limits must be positive")
    inputs = (image, len(s.get("tx", [])), s.get("cfg", 3))
    predicted = bounds(*inputs, limit=limit)
    conditional = bounds(*inputs, contract["wait_max"], limit) if "wait_max" in contract else None
    trace = record(image, s, stimulus(s))
    checks = [evaluate(trace["events"], r) for r in contract.get("rules", [])]
    failed = any(c["status"] != "PASS" for c in checks)
    return dict(words=image.used, utilization_pct=100*image.used/128, od=image.od,
                image_sha256=sha256(bytes([image.od]) + image.payload).hexdigest(),
                source_sha256=sha256(source.encode()).hexdigest(), contract=contract,
                listing=rows, static=predicted, conditional=conditional,
                observed=trace, checks=checks,
                verdict="FAIL" if failed else "PASS" if checks else "UNCHECKED")


def render(report, name, full=True):
    trace = report["observed"]
    out = [f"# {name}  /  {report['verdict']}", "",
           f"{report['words']} of 128 words ({report['utilization_pct']:.2f}%). "
           f"Open-drain mask 0x{report['od']:02X}. All times in rising edges from RUN.",
           "", report["contract"].get("assumptions", "Default pullups, no host service."),
           "", "The verdict covers only the declared checks on this stimulus. "
           "The JSON includes the effective settings, all retirements and transitions.", "",
           "## Static estimates", "", "No host intervention. Ranges include conservative branches. "
           "A dash means no proven upper bound. A terminal range only describes explored paths."]
    for key in ("static", "conditional"):
        b = report[key]
        if not b:
            continue
        out += ["", f"- {key} / {b['status']}, {b['explored']} visits, "
                f"{b['opaque_forks']} opaque forks, maximum stack depth {b['max_depth']}. "
                f"Wait caps {b['wait_max'] or 'none'}."]
        for reason, (lo, hi) in b["terminal_ranges"].items():
            out.append(f"- {reason}  {lo} .. {hi if hi is not None else '-'}")
        out += ["- " + d for d in b["diagnostics"]]
    out += ["", "## Model observations", "",
            f"{len(trace['timeline'])} completed attempts in {trace['cycles']} ticks. "
            f"State {trace['state']}, error bits {trace['errors']}. Pending {trace['pending'] or 'none'}.", ""]
    for op in ("AT", "PER"):
        slacks = [r["slack"] for r in trace["timeline"] if r["op"] == op]
        if slacks:
            out += [f"- {op} minimum arrival slack {min(slacks)} ticks over {len(slacks)} instructions."]
    out += ["- " + d for d in trace["diagnostics"][:20]]
    if report["checks"]:
        out += ["", "## Observed checks", "", "|Check|Count|Min|Max|Margin|Witness|Result|",
                "|---|---:|---:|---:|---:|---|---|"]
        for c in report["checks"]:
            out.append(f"|{c['name']}|{c['observations']}|{c['minimum']}|{c['maximum']}|"
                       f"{c['margin']}|{c['missing'] or c['witness']}|{c['status']}|")
    if full:
        out += ["", "## Annotated assembly", "", "PC and successors in decimal, words in hex. "
                "Issue ranges cover explored paths without wait caps.", "",
                "|Line|PC|Labels|Word|Source|Timing|Next|First..last issue|",
                "|---:|---:|---|---|---|---|---|---|"]
        for row in report["listing"]:
            a, b = report["static"]["issue_ranges"].get(row["pc"], ("-", None))
            out.append(f"|{row['line']}|{row['pc']}|{', '.join(row['labels'])}|{row['word']}|"
                       f"{row['source']}|{row['timing']}|{row['successors']}|{a}..{b if b is not None else '-'}|")
        out += ["", "## Event index", "", "|Event|Count|First six ticks|Last|", "|---|---:|---|---:|"]
        for event, ticks in sorted(trace["events"].items()):
            out.append(f"|{event}|{len(ticks)}|{ticks[:6]}|{ticks[-1]}|")
    return "\n".join(out) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--limit", type=int, default=50000, help="static visit cap")
    parser.add_argument("--cycles", type=int)
    parser.add_argument("--stretch", type=int, help="extra ticks on first I2C clock")
    parser.add_argument("--listing", action="store_true")
    args = parser.parse_args()
    try:
        paths = [p.resolve() for p in (args.source, args.contract, args.report, args.json) if p]
        if len(paths) != len(set(paths)):
            raise ValueError("use separate input and output paths")
        doc = (json.loads(args.contract.read_text(encoding="utf-8"))
               if args.contract else contract_for(args.source))
        for k in ("cycles", "stretch"):
            if getattr(args, k) is not None:
                doc.setdefault("scenario", {})[k] = getattr(args, k)
        report = analyze(args.source.read_text(encoding="utf-8"), doc, args.limit)
        if args.report:
            args.report.write_text(render(report, args.source.name), encoding="utf-8")
        if args.json:
            args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(render(report, args.source.name, args.listing))
        return int(report["verdict"] == "FAIL")
    except (OSError, KeyError, ValueError, TypeError, IndexError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    sys.exit(main())
