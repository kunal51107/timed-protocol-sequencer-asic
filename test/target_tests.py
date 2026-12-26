"""SPI target acceptance on either RTL or the original gate netlist, pins only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import zlib

import cocotb
from cocotb.triggers import FallingEdge, Timer
from host import Board
from target_peer import P, HALF, frame, schedule, inspect, RELEASE, octets
from target_scenarios import groups, expected_rx, mutations

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.asm import assemble

POLL = (ROOT / "examples/target/mode0.asm").read_text()
BLOCK = (ROOT / "test/target_blocking.asm").read_text()
PAIR = POLL.replace("LY 1", "LY 2")


def save(group, result):
    raw = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    out = ROOT/"test"/"output"
    out.mkdir(exist_ok=True)
    (out/(group+".json")).write_bytes(raw)
    packed = base64.b64encode(zlib.compress(raw, 9)).decode()
    for offset in range(0,len(packed),700):
        print("SPI_RECORD", group, offset, packed[offset:offset+700], flush=True)
    print("SPI_HASH",group,hashlib.sha256(raw).hexdigest(),flush=True)


async def command(b, word):
    await b.frame(word)
    reply = await b.frame(0)
    assert reply >> 24 == 0, (hex(word), hex(reply))
    return reply & 65535


async def prepare(b, image, tx, first):
    # No management frame is sent inside a scheduled payload.
    b.dut.uio_in.value = 8
    if first:
        await b.load(image, tx)
    else:
        words = [0x14000000,0x22000000,0x16000000]
        words.extend(0x20000000|x for x in tx)
        words.append(0x13000000)
        for word in words:
            assert (await b.frame(word)) >> 24 == 0
    assert b.oe == 0 and b.out & 64


async def capture(b, plan):
    dut = b.dut
    edges = plan["events"]
    i, pins = 0, 8
    outputs = [[0,b.data,b.oe]]
    for tick in range(plan["cycles"]):
        now = tick*P
        while i < len(edges) and edges[i][0] < (tick+1)*P:
            t,pins = edges[i]
            if t > now:
                await Timer(t-now,unit="ps")
            dut.uio_in.value = pins | (b.data & b.oe)
            now = t
            i += 1
        await FallingEdge(dut.clk)
        assert int(dut.ui_in.value) == 16
        data, oe = b.data, b.oe
        if outputs[-1][1:] != [data,oe]:
            outputs.append([tick*P+HALF,data,oe])
    assert i == len(edges)
    return outputs


def responses(batch):
    # A partial first byte consumes only that byte. Never pad the aborted
    # two-byte workload with a second reply that was not requested.
    return bytes.fromhex("".join(
        s["rx"][:2] if s["abort"] == "h5" else s["rx"] for s in batch))


async def exercise(b, result, key, batch, mode, image, first, mutant=None):
    tx = responses(batch)
    await prepare(b,image,tx,first)
    plan = schedule(batch, 4096 if mode == "stuck" else 24)
    outputs = await capture(b,plan)
    reports = inspect(plan,outputs)
    busy = bool(b.out & 64)
    # Query before any consumption. Reading the entire RX FIFO also checks order.
    counts = await command(b,0x18000000)
    rx = await b.receive(counts & 255) if counts & 255 else b""
    faults = sorted(set(err for r in reports for err in r["faults"]))
    if rx.hex() != expected_rx(batch):
        faults.append("mosi")
    if counts >> 8:
        faults.append("unconsumed")
    if not busy:
        faults.append("not_running")
    result[key] = dict(batch=batch, prefill=tx.hex(), received=rx.hex(), counts=counts,
                       outputs=outputs, reports=reports, faults=faults, mode=mode,
                       cycles=plan["cycles"])
    if mutant:
        assert mutant in faults,(key,mutant,faults)
    elif mode in ("pass","recover"):
        assert not faults,(key,faults,rx.hex(),expected_rx(batch),reports)
    elif mode == "stuck":
        assert "release" in faults and b.oe==4 and not rx and busy
    elif mode == "boundary":
        assert busy and b.oe==0 and all(0 <= r["release_ps"] <= RELEASE*P for r in reports)
        assert rx.hex() in (("",batch[0]["tx"]) if batch[0]["abort"]=="l8" else ("",))
    else:
        assert mode=="probe"
        if key.startswith("half_"):
            assert faults, ("expected negative control", key)
        if key in ("pair_0","select_10","keep_1","gap_2","tail_1"):
            assert faults, ("negative control missed", key)
    if mode == "recover":
        assert counts >> 8 == 0 and all(r["final_oe"] == 0 for r in reports)


async def lifecycle(b, result):
    # A ninth response is deliberately absent.
    image = assemble(POLL)
    await prepare(b,image,[],True)
    empty = await capture(b,schedule([frame()]))
    assert b.oe == 0 and not b.out & 64 and all(o[2]==0 for o in empty)
    assert await command(b,0x17000000) == 0x0b80
    result["empty"] = dict(detail=11,outputs=empty)
    await prepare(b,image,bytes(range(8)),False)
    batch=[frame(i,i) for i in range(8)]
    plan=schedule(batch)
    data=await capture(b,plan)
    assert not any(r["faults"] for r in inspect(plan,data))
    assert await command(b,0x18000000)==8
    await command(b,0x20000066)
    full=await capture(b,schedule([frame()]))
    assert b.oe==0 and not b.out & 64 and all(o[2]==0 for o in full)
    assert await command(b,0x17000000)==0x0c80
    assert await command(b,0x18000000)==0x108
    assert await b.receive(8)==bytes(range(8))
    result["full"]=dict(detail=12,tx_left=1,rx=list(range(8)),outputs=full)

    for action in ("stop","reset"):
        await prepare(b,image,[0x55],False)
        # Start a byte, then freeze the clock high with CS held low.
        for _ in range(20):
            await b.tick(0)
        for _ in range(16):
            await b.tick(3)
        assert b.oe==4
        if action=="stop":
            vec=[]
            b.monitor=lambda oe,data: vec.append(oe)
            await b.frame(0x14000000)
            b.monitor=None
            assert vec.index(0)==786 and all(v==0 for v in vec[786:])
            assert b.oe==0 and not b.out & 64
            assert await command(b,0x18000000)==0
            result[action]=dict(oe_from=4,oe_to=0,first_released_edge=786)
        else:
            b.dut.rst_n.value=0
            await Timer(2,unit="ps")
            assert b.oe==b.data==b.out==0
            result[action]=dict(oe_from=4,oe_to=0,observed_after_ps=2)
            for _ in range(3):
                await b.tick(8)
            b.dut.rst_n.value=1
            for _ in range(4):
                await b.tick(8)
            assert b.out==32
            # Reset invalidates the in-flight RUN response in the host mailbox.
            # Check the reset reply explicitly before the new BEGIN frame.
            b.run_pending=False
            assert await b.frame(0)==0x00050000
        await exercise(b,result,"after_"+action,[frame()], "pass",image,action=="reset")

    # No reset between the target, controller, and restored target.
    await b.frame(0x14000000)
    message=bytes.fromhex("96 3c a5 81 00 ff 7e 42")
    await b.load(assemble((ROOT/"examples/spi0.asm").read_text()),message)
    bits=[]
    for _ in range(1650):
        old=b.pads()
        await b.tick(255)
        if not old&1 and b.pads()&1 and not b.pads()&8:
            bits.append(b.pads()>>1&1)
    assert len(bits)==64 and octets(bits)==message and not b.out&64
    assert await b.receive(8)==bytes([255]*8)
    result["controller"]=dict(sent=octets(bits).hex(),received="ff"*8)
    await exercise(b,result,"restored",[frame(51,102)],"pass",image,True)


@cocotb.test()
async def target(dut):
    group=os.environ["TARGET_GROUP"]
    b=Board(dut)
    await b.reset()
    results={}
    try:
        if group=="lifecycle":
            await lifecycle(b,results)
        elif group=="mutations":
            for key,source,f,diagnostic in mutations(POLL):
                await exercise(b,results,key,[f],"mutant",assemble(source),True,diagnostic)
        else:
            image=assemble(BLOCK if group=="blocking" else PAIR if group=="pair" else POLL)
            for j,(key,batch,mode) in enumerate(groups(group)):
                await exercise(b,results,key,batch,mode,image,j==0)
            assert results
    finally:
        save(group,results)
