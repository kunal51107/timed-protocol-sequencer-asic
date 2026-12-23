"""Inspect a downloaded Tiny Tapeout build without opening design files in EDA tools.

Pass the directory populated by gh run download, or just a tt_submission.zip.
"""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import zipfile


def report(read, sha):
    identity = json.loads(read("commit_id.json"))
    print("Build", identity["workflow_url"], identity["commit"])
    if sha and identity["commit"] != sha:
        raise ValueError("wrong build for the requested commit")
    config = json.loads(read("resolved.json"))
    for key in ("CLOCK_PERIOD", "DIE_AREA", "PL_TARGET_DENSITY_PCT", "RUN_CTS",
                "RUN_LVS", "RUN_KLAYOUT_DRC", "RUN_MAGIC_DRC", "RUN_KLAYOUT_XOR",
                "GRT_ALLOW_CONGESTION", "SIGNOFF_SDC_FILE", "PNR_SDC_FILE"):
        print(key, config.get(key))
    stats = read("stats/synthesis-stats.txt")
    for line in stats.splitlines():
        if "Chip area" in line or "sequential elements" in line:
            print(line.strip())
    for key, value in csv.reader(io.StringIO(read("stats/metrics.csv"))):
        if key.startswith(("design__instance__utilization", "design__core__area",
                           "design__instance__area__stdcell", "design__max_",
                           "design__lvs_error", "timing__setup__ws", "timing__hold__ws",
                           "design__power_grid_violation", "route__drc", "magic__drc",
                           "route__antenna", "design__lint", "timing__unconstrained")):
            print(key, value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("--sha")
    args = parser.parse_args()
    if args.build.is_file():
        print("SHA256", hashlib.sha256(args.build.read_bytes()).hexdigest())
        with zipfile.ZipFile(args.build) as z:
            report(lambda name: z.read("tt_submission/" + name).decode(), args.sha)
        return
    ids = list(args.build.rglob("tt_submission/commit_id.json"))
    if len(ids) != 1:
        raise ValueError("supply exactly one extracted tt_submission artifact")
    report(lambda name: (ids[0].parent / name).read_text(), args.sha)
    found = 0
    for path in sorted(args.build.rglob("*.rpt")):
        if "openroad-stapostpnr" not in str(path).lower():
            continue
        if path.name in ("min.rpt", "max.rpt"):
            found += 1
            print("PATH", path.parent.name, path.name)
            lines = path.read_text(errors="replace").splitlines()
            # Keep the first reported path with arrival, required time and margin.
            for line in lines[:180]:
                if re.search(r"Startpoint:|Endpoint:|Path (Group|Type):|data (arrival|required) time|slack", line):
                    print("  ", line.strip())
                if "slack" in line:
                    break
        elif path.name in ("checks.rpt", "unconstrained.rpt"):
            lines = path.read_text(errors="replace").splitlines()
            print("CHECKS", path.parent.name, path.name, len(lines), "lines")
            print("\n".join("  " + line for line in lines[:10]))
    if not found:
        print("No post-route path reports found. Include GDS_logs for path detail.")


if __name__ == "__main__":
    main()
