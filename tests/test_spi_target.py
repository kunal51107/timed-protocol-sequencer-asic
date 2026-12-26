"""Regression of input-event timing and application-level predictions."""
import json
import pytest

from tools.target_study import ROOT, POLL, BLOCK, PAIR, analyze, frame, predict, P, HALF
from target_scenarios import mutations


def test_contract():
    contract = json.loads((ROOT/"contracts/spi_target.json").read_text())
    r = analyze(POLL,contract)
    assert r["words"] == 29 and r["verdict"] == "PASS"
    assert r["static"]["latest_terminal"] is None
    assert r["observed"]["events"]["input rise P3"] == [219]
    assert r["observed"]["events"]["input fall P3"] == [13]
    assert r["observed"]["events"]["release P2"] == [222]
    assert [v["byte"] for v in r["observed"]["timeline"] if v["op"]=="PUSH"] == [85]


def test_blocking_counterexample():
    for cut in ("pre","h2","l7"):
        b = [frame(abort=cut)]
        stuck,rx,t,_ = predict(BLOCK,b)
        assert not rx and stuck[0]["final_oe"] == 4 and t["pending"]["op"] in ("RISE","FALL")
        result,rx,t,_ = predict(POLL,b)
        assert result[0]["release_ps"] <= 12*P and not rx and not result[0]["faults"]


@pytest.mark.parametrize("half", [10,11,12,16,24,30,60,120])
def test_clock(half):
    batch = [frame(0x55,0xaa,high=half,low=half,phase=p) for p in (HALF-1,HALF+1)]
    r,rx,_,_ = predict(POLL,batch)
    assert rx=="5555" and all(not i["faults"] for i in r)


def test_byte_boundary():
    for extra in (0,8):
        r,rx,_,_ = predict(PAIR,[frame([0x96,0x22],[0xaa,0xaa],extra=extra)])
        assert rx=="9622" and bool(r[0]["faults"]) == (extra==0)


def test_mutations():
    for name,source,f,expected in mutations(POLL):
        reports,rx,_,_ = predict(source,[f])
        if expected=="mosi":
            assert rx != ("" if f["abort"] else f["tx"]),name
        else:
            assert expected in reports[0]["faults"],name
