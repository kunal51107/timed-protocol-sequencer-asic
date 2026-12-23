"""Run two universal single-transition checks on the actual RTL with Yosys."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]

for unit in ("fifo", "engine"):
    top = unit + "_contract"
    script = (
        f"read_verilog -formal src/sequencer_{unit}.v formal/contracts.v; "
        f"prep -top {top} -flatten; memory_map; opt; async2sync; opt_clean; "
        "sat -seq 2 -prove-skip 1 -prove ok 1 -verify -show-ports"
    )
    subprocess.run(["yosys", "-p", script], cwd=ROOT, check=True)
    print("PASS", top, flush=True)
