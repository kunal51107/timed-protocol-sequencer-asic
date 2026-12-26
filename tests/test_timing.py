"""Timing engine acceptance, architecture boundaries and isolated mutations."""
import json
import subprocess
import sys

import pytest
from tools.timing import ROOT, analyze, contract_for
from tools.timing_paths import listing, bounds
from tools.timing_rules import evaluate
from tools.timing_study import simulate, translation, metrics

BRIDGE = ROOT / "examples" / "bridge.asm"


def run(src, **scenario):
    return analyze(src, {"scenario": scenario})["observed"]


def test_aliases_and_label_lines():
    image, rows = listing("a:\n.od 1\nb: PIN P1,2 # a\nSENSE 3 5\nBR 0,A\nA200")
    assert rows[0]["labels"] == ["a", "b"] and rows[0]["line"] == 3
    assert [r["op"] for r in rows] == ["HI", "INL", "BR", "APPLY"]
    assert rows[2]["successors"] == [0] and image.used == 4


def test_delay_anchor_and_saturation():
    t = run("MARK\nD 1\nAT 4\nD 4096\nPER 4095\nAT 2\nAT 0\nHALT")
    rows = t["timeline"]
    assert [r["retire"] for r in rows] == [1, 2, 5, 4101, 4102, 4104, 4105, 4106]
    assert rows[4]["late"] == 6 and rows[6]["late"] == 3
    assert t["events"]["anchor"] == [0, 1, 4102]


def test_live_capture_and_od():
    t = run(".od 1\nV 3\nE 3\nAPPLY\nV 0\nAPPLY\nGET P0\nINL P0\nINR P0\nHALT")
    assert t["events"]["enable P1"] == [3] and t["events"]["enable P0"] == [5]
    assert [(r["capture"], r["level"]) for r in t["timeline"] if "level" in r] == [
        (4, 1), (5, 1), (6, 0)]
    assert t["timeline"][-1]["oe"] == 3


def test_branch_cost_self_loop_and_calls():
    for reg in "XY":
        src = f"L{reg} 0\nagain: D{reg} again\nCALL sub\nHALT\nsub: RET"
        r = analyze(src)
        assert r["static"]["latest_terminal"] == 260
        rows = r["observed"]["timeline"]
        assert len(rows) == 260 and rows[1]["taken"] and not rows[256]["taken"]
        assert all(row["cost"] == 1 for row in rows)
    assert bounds(listing("JB end\nD 9\nend: HALT")[0])["terminal_ranges"] == {"HALT": [2, 11]}


def test_wait_caps_and_cutoff():
    image = listing("MARK\nHIGH P0\nAT 7\nPER 8\nD 2\nHALT")[0]
    assert bounds(image)["latest_terminal"] is None
    assert bounds(image, wait_max={"1": 10})["terminal_ranges"] == {"HALT": [12, 16]}
    assert bounds(image, wait_max={"*": 10}, limit=1)["status"] == "unknown"
    assert bounds(listing("J 0")[0])["latest_terminal"] is None


def test_fifo_policy():
    assert run("PULL", cycles=20)["pending"]["op"] == "PULL"
    assert run("PULL", cfg=2)["errors"] == 8
    src = "PUSH\n"*9 + "HALT"
    assert run(src)["state"] == "FAULT"
    t = run(src, cfg=1)
    assert t["state"] == "READY" and t["errors"] == 16 and "DROP" in t["diagnostics"][0]
    assert bounds(listing(src)[0], cfg=1)["latest_terminal"] == 10


def test_stop_reset_and_fault():
    src = "HI P1\nD 6\nTRAP 5"
    trace = run(src, commands=[[3, "STOP"], [5, "RUN"]])
    assert trace["events"]["release P1"] == [3, 13]
    assert trace["timeline"][-1]["detail"] == 5 and trace["events"]["RUN"] == [0, 5]
    t = run(src, commands=[[3, "RESET"]])
    assert t["events"]["release P1"] == [3] and t["state"] == "EMPTY"


def test_missing_is_never_a_pass():
    rule = {"name": "width", "from": "a", "to": "b", "min": 3}
    assert evaluate({}, rule)["status"] == "MISSING"
    assert evaluate({"a": [1, 5], "b": [4]}, rule)["status"] == "MISSING"
    assert evaluate({"a": [3], "b": [3]}, dict(rule, kind="setup"))["margin"] == -3


@pytest.mark.parametrize("path", sorted((ROOT / "examples").glob("*.asm")), ids=lambda p: p.stem)
def test_examples(path):
    r = analyze(path.read_text(), contract_for(path))
    assert r["verdict"] == ("FAIL" if path.stem == "bridge_fast" else "PASS")
    if path.stem.startswith("spi") or path.stem == "onewire":
        halt = r["observed"]["events"]["HALT"][0]
        assert r["static"]["terminal_ranges"]["HALT"] == [halt, halt]
    else:
        assert r["static"]["latest_terminal"] is None
    if path.stem.startswith("bridge"):
        assert r["words"] == 93
        assert metrics(r)["failures"] == (["stream stop"] if path.stem == "bridge_fast" else [])


@pytest.mark.parametrize("rate,idle,stop", [(98, 0, 251), (99, 0, 230), (100, 0, 209),
                                             (101, 21, 209), (102, 42, 210), (101, 0, 188),
                                             (102, 0, 168)])
def test_envelope(rate, idle, stop):
    r = simulate(rate=rate, idle=idle)
    m = metrics(r)
    assert m["offsets"]["stream stop"] == stop
    assert (r["verdict"] == "PASS") == (stop >= 209)
    assert translation(r) == ("aa"*16, "96" + "55"*16)
    assert m["mhz"] == 2.4 and m["cs_setup"] == [5, 5] and m["cs_hold"] == [6, 6]


def test_bridge_offsets():
    x = metrics(simulate())["offsets"]
    assert [x["RX bit " + str(k)] for k in range(8)] == [313, 521, 729, 938, 1146, 1354, 1563, 1771]
    assert [x[k] for k in ("start qualification", "reply latency", "RX stop", "prefix",
                            "CS assert", "CS release", "rearm", "CS gap", "rearm gap",
                            "MOSI setup", "MOSI hold")] == [61, 65, 1944, 1874, 1950, 2036, 2042, 47, 41, 3, 7]


def test_late_target():
    assert translation(simulate(extra=4))[1] == "96" + "55"*16
    late = simulate(extra=5)
    assert translation(late)[1] == "96" + "aa"*16
    assert metrics(late)["failures"] == ["MISO ready"]


@pytest.mark.parametrize("name,late", [("fast", 80), ("std", 74)])
def test_stretch(name, late):
    path = ROOT / "examples" / (name+".asm")
    doc = contract_for(path)
    doc["scenario"]["stretch"] = 80
    r = analyze(path.read_text(), doc)
    assert r["conditional"]["status"] == "conditional" and r["static"]["status"] == "unbounded"
    assert r["verdict"] == "PASS"
    periods = [row["late"] for row in r["observed"]["timeline"] if row["op"] == "PER"]
    assert periods == [late] + [0]*44


@pytest.mark.parametrize("old,new,check", [
    ("AT 1935", "AT 1938", "stream stop"),
    ("AT 269", "D 300", "deadlines"),
    ("AT 311", "AT 379", "RX bit 0"),
    ("D 2\nLO P0", "D 3\nLO P0", "SCK high"),
    ("LX 8", "LX 7", "SCK pulses"),
])
def test_mutate_bridge(old, new, check):
    source = BRIDGE.read_text()
    assert old in source
    r = analyze(source.replace(old, new, 1), contract_for(BRIDGE))
    assert check in [c["name"] for c in r["checks"] if c["status"] == "FAIL"]


def test_mutate_wait():
    r = analyze("D 2\nHIGH P0\nHALT", {"scenario": {"inputs": [[1, "P0", 0]], "cycles": 20}})
    assert r["static"]["status"] == "unbounded" and r["observed"]["pending"]["op"] == "HIGH"


def test_mutate_stack():
    r = analyze("CALL sub\nHALT\nsub: CALL sub\nRET")
    assert r["static"]["terminal_ranges"] == {"stack overflow": [3, 3]}
    assert r["observed"]["errors"] == 64


def test_mutate_oe():
    contract = {"rules": [{"name": "turnaround", "from": "RUN", "to": "enable P0", "min": 6}]}
    src = "D 5\nLO P0\nHALT"
    assert analyze(src, contract)["verdict"] == "PASS"
    assert analyze(src.replace("5", "2"), contract)["checks"][0]["margin"] == -3


def test_cli_failure(tmp_path):
    out, md = tmp_path / "timing.json", tmp_path / "report.md"
    proc = subprocess.run([sys.executable, "tools/timing.py", "examples/bridge_fast.asm",
                           "--json", out, "--report", md], cwd=ROOT, capture_output=True)
    assert proc.returncode == 1 and json.loads(out.read_text())["verdict"] == "FAIL"
    assert "Annotated assembly" in md.read_text()
