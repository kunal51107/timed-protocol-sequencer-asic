"""Cocotb RTL tests for the 16-request bridge. No hierarchy below tb pins."""
from random import Random

import cocotb

from bridge_pins import Management, SPITarget, UARTSource, capture, image, receive_uart
from bridge_timing import STOP_MIN, ShortStop, check_stop, spi_timing, uart_timing
from bridge_trace import export

SEED = 0xB71D6E
REQUESTS = bytes(range(16))
ZEROS = bytes(16)
ALT = bytes([0x55])*16
PROFILE = [(98, 0), (99, 0), (100, 0), (101, 21), (102, 42)]


async def boot(dut, original=False):
    program = image("bridge_fast" if original else "bridge")
    assert (program.used, program.crc) == (93, 0xBFB2 if original else 0x7500)
    host = Management(dut)
    await host.boot(program)
    return host


def stop_study(res):
    decoded, starts = receive_uart(res.tx)
    assert bytes(res.target.words) == REQUESTS and decoded == b"\x96" + ZEROS
    # A zero stays low through D7, so its stop start is physically visible.
    # Exclude the marker and the final, separately timed drain frame.
    line, spans = res.tx, []
    for a,b in zip(starts[1:15], starts[2:16]):
        rise = line.index(1, a, b)
        assert all(line[rise:b])
        spans.append([b-a, rise-a, b-rise])
    assert len(spans) == 14
    return spans


def validate(res, requests, replies):
    decoded, starts = receive_uart(res.tx)
    assert bytes(res.target.words) == requests, ("MOSI", res.target.words, requests)
    assert decoded == b"\x96" + replies, ("UART return", decoded, replies)
    assert len(starts) == 17 and len(res.target.words) == 16
    assert [a-b for a,b in zip(starts, res.source.starts)] == [65]*16
    # Cross-check the stimulus clock against the input level actually sampled.
    for tick in res.source.starts:
        assert res.samples[tick-1] & 16 and not res.samples[tick] & 16
    stops, start_bits, data_bits = uart_timing(res.tx, starts, decoded)
    timing = spi_timing(res.samples, res.source.starts)
    assert set(timing["select_offsets"]) == {1950}
    assert min(timing["gaps"]) >= 47, timing["gaps"]
    assert starts[-1] - res.source.starts[-1] == 2195
    if res.target.delay is not None:
        # MISO is driven on falling core edges. Integer lead excludes 0.5 tick.
        delay = res.target.delay
        assert min(timing["miso_lead"], default=4-delay) >= 4-delay
        assert min(timing["miso_trail"], default=6+delay) >= 6+delay
    assert res.done is not None and res.done-starts[-1] >= 2084
    assert all(res.tx[res.done-209:]), "drain did not hold idle"
    timing.update(stop=stops, start=start_bits, data=data_bits)
    return {k:[min(v),max(v)] for k,v in timing.items() if v}


@cocotb.test()
async def original_stop_reproduction(dut):
    """Unmodified reference. Check known violations rather than accepting them."""
    host = await boot(dut, original=True)
    cases = {}
    for rate, expected in [(98, (249,250)), (100, (207,208)),
                           (101, (186,187)), (102, (166,167))]:
        if cases:
            await host.restart()
        res = await capture(host, UARTSource(REQUESTS,rate), SPITarget(ZEROS),
                            name=f"original_{rate}" if rate in (100,102) else None)
        spans = cases[rate] = stop_study(res)
        low,high = min(v[2] for v in spans),max(v[2] for v in spans)
        dut._log.info("STOP_STUDY rate=%d low=1876 stop=%d..%d n=14 decoded=17",rate,low,high)
        assert {x[1] for x in spans} == {1876}
        assert (low,high) == expected
        assert sum(x[2] < STOP_MIN for x in spans) == (0 if rate == 98 else 14)
    export("original_spans",cases)


@cocotb.test()
async def measured_envelope(dut):
    """Test both continuous and paced senders, with explicit negative controls."""
    host = await boot(dut)
    rows=[]
    for rate, idle in PROFILE + [(101,0),(102,0)]:
        if rows:
            await host.restart()
        label = f"zero_{rate}_{idle}"
        res = await capture(host,UARTSource(REQUESTS,rate,idle=idle),SPITarget(ZEROS),
                            name=label)
        spans = stop_study(res)
        assert {x[1] for x in spans} == {1874}
        w = [x[2] for x in spans]
        gap = min(a-b for a,(_,b) in zip(res.source.starts[1:],res.target.windows))
        expected_pass = (rate,idle) in PROFILE
        if expected_pass:
            validate(res,REQUESTS,ZEROS)
        else:
            assert all(n < STOP_MIN for n in w)
            assert (min(w), max(w)) == {101:(188,189), 102:(168,169)}[rate]
            try:
                check_stop(min(w))
            except ShortStop as err:
                assert err.args == ("short UART stop", min(w), STOP_MIN)
            else:
                raise AssertionError("short stop escaped the monitor")
        dut._log.info("STOP_ENVELOPE rate=%d extra=%d stop=%d..%d gap=%d accepted=%s",
                      rate,idle,min(w),max(w),gap,expected_pass)
        rows.append(dict(rate=rate,extra=idle,spans=spans,gap=gap,accepted=expected_pass))
    export("stop_envelope",rows)


@cocotb.test()
async def sample_boundaries(dut):
    """Locate sampling edges by changing inputs, then decode at external pins."""
    host = await boot(dut)
    observed = {}
    offsets = (313,521,729,938,1146,1354,1563,1771)
    for step in (-1,0,1):
        if observed:
            await host.restart()
        src = UARTSource(ZEROS)
        for a in src.starts:
            for k in offsets:
                # A one-tick impulse localizes the digital capture edge.
                src.schedule[a+k+step] = (5000,1)
                src.schedule[a+k+step+1] = (5000,0)
        res = await capture(host,src,SPITarget(ALT),name="uart_aperture" if not step else None)
        received = bytes(res.target.words)
        assert received == (bytes([255])*16 if step==0 else ZEROS), received
        observed[f"uart_{step}"] = received.hex()

    # First short pulse is 61 ticks. Next start is 62 ticks, data stays high.
    await host.restart()
    src = UARTSource(bytes([255])*16,glitch=61)
    del src.schedule[round(300+src.width)]
    src.schedule[362] = (5000,1)
    res = await capture(host,src,SPITarget(ALT))
    validate(res, bytes([255])*16, ALT)

    for off in (1944,1945):
        await host.restart()
        src=UARTSource(ZEROS)
        del src.schedule[round(300+9*src.width)]
        src.schedule[300+off]=(5000,1)
        res=await capture(host,src,SPITarget(ALT),fault=off==1945)
        if off==1944:
            validate(res,ZEROS,ALT)
        else:
            assert not res.target.windows and not res.target.active
            assert (await host.command(0x17)) & 65535 == 0x0580
            await host.command(0x14)
            await host.command(0x16)

    for delay in (3,4,5):
        await host.restart()
        res = await capture(host,UARTSource(REQUESTS),SPITarget(ALT,delay),
                            name="late_miso" if delay==5 else None)
        decoded,_ = receive_uart(res.tx)
        assert bytes(res.target.words) == REQUESTS
        if delay < 5:
            validate(res,REQUESTS,ALT)
        else:
            assert decoded == b"\x96"+bytes([0xAA])*16, decoded
            assert decoded[1:] != ALT  # absent data-valid signal, silent corruption
        observed[f"miso_extra_{delay}"]=decoded.hex()
    observed.update(start_sample=61,data_samples=offsets,stop_sample=1944)
    export("probe_results",observed)
    dut._log.info("PIN_PROBE UART=61/%s/1944 MISO=rise, one tick late detected",offsets)


@cocotb.test()
async def malformed_and_missing(dut):
    host = await boot(dut)
    # A 48-clock pulse midway through idle must not launch a transfer.
    res=await capture(host,UARTSource(REQUESTS,glitch=48),SPITarget(ALT),name="false_start")
    validate(res,REQUESTS,ALT)
    assert res.target.windows[0][0] == 2250
    await host.restart()
    res=await capture(host,UARTSource(REQUESTS,bad=3),SPITarget(ALT),
                      fault=True,name="bad_stop")
    assert bytes(res.target.words) == REQUESTS[:3] and not res.target.active
    assert (await host.command(0x17)) & 65535 == 0x0580
    await host.command(0x14)
    await host.command(0x16)
    await host.restart()
    # Force the next start into the 2037 idle check after a good first byte.
    src = UARTSource(REQUESTS)
    src.schedule[300+2037] = (5000,0)
    res = await capture(host,src,SPITarget(ALT),fault=True,name="overrun")
    assert bytes(res.target.words) == REQUESTS[:1] and not res.target.active
    assert (await host.command(0x17)) & 65535 == 0x0680
    await host.command(0x14)
    await host.command(0x16)
    await host.restart()
    # Missing slave has no detectable handshake. Explicit pull-up gives FF.
    res=await capture(host,UARTSource(REQUESTS),SPITarget(ZEROS,None),
                      name="missing_target")
    validate(res,REQUESTS,bytes([255])*16)
    assert res.last & 0x80 == 0
    dut._log.info("FAULT_CASES glitch rejected, bad stop trap 05 after 3 SPI bytes, overrun trap 06 after 1, detached FF")


@cocotb.test()
async def stop_and_reload(dut):
    host=await boot(dut)
    for t in (1200,2277):
        if t != 1200:
            await host.restart()
        res=await capture(host,UARTSource(REQUESTS),SPITarget(ALT),
                          abort="stop",at=t,name=f"stop_{t}")
        assert res.target.active == (t == 2277) and not res.target.words
        assert res.last == 0x20 and res.last_data == 0
        host.run_pending = False  # STOP frame already shifted out RUN
        assert await host.frame(0) == 0x00450000
    await host.restart()
    res=await capture(host,UARTSource(REQUESTS),SPITarget(ALT))
    validate(res,REQUESTS,ALT)
    # Replace the image with TX and then restore the bridge via the same host.
    await host.load(image("tx"),[0x55])
    for _ in range(2400):
        await host.tick()
        assert host.oe == 1
    await host.command(0x14)
    assert host.oe == 0
    await host.load(image("bridge"))
    res=await capture(host,UARTSource(ALT),SPITarget(REQUESTS),name="reloaded")
    validate(res,ALT,REQUESTS)
    dut._log.info("RECOVERY STOP 1200/2277 release, rerun, bridge -> UART -> bridge without reset")


@cocotb.test()
async def reset_and_reload(dut):
    host=await boot(dut)
    for t in (1100,2277):
        res=await capture(host,UARTSource(REQUESTS),SPITarget(ALT),
                          abort="reset",at=t,name=f"reset_{t}")
        assert res.target.active == (t == 2277) and not res.target.words
        assert res.last == res.last_data == 0
        host.run_pending = False
        dut.rst_n.value=1
        for status in (0,0,32):
            await host.tick()
            assert host.out == status and host.oe == 0
        assert await host.command(0) == 0x00050003  # EMPTY, default CFG
        await host.load(image("bridge"))
    res=await capture(host,UARTSource(REQUESTS),SPITarget(ALT))
    validate(res,REQUESTS,ALT)
    dut._log.info("RECOVERY asynchronous reset 1100/2277, EMPTY, reload and valid exchange")


@cocotb.test()
async def bridge_matrix(dut):
    """No host frame between RUN and all 16 SPI responses plus final drain."""
    host=await boot(dut)
    rng=Random(SEED)
    rows=[]
    for rate,idle in PROFILE:
        req=list(range(256))
        rsp=list(range(256))
        rng.shuffle(req)
        rng.shuffle(rsp)
        for index in range(16):
            if rows:
                await host.restart()
            phase=rng.randrange(1,997)/997
            delay=index%4
            data=bytes(req[index*16:index*16+16])
            answer=bytes(rsp[index*16:index*16+16])
            key=f"matrix_{rate}_{index}"
            src=UARTSource(data,rate,phase,idle)
            target=SPITarget(answer,delay)
            res=await capture(host,src,target,case=key,
                              name=key if index==0 and rate in (100,102) else None)
            row=dict(rate=rate,idle=idle,phase=phase,delay=delay,tx=data.hex(),
                     reply=answer.hex(),case=key,seed=SEED)
            try:
                row["timing"]=validate(res,data,answer)
            except Exception:
                res.trace.save("failure_"+key,row)
                raise
            rows.append(row)
        for field in ("tx","reply"):
            assert sorted(b for r in rows[-16:] for b in bytes.fromhex(r[field])) == list(range(256))
        dut._log.info("BRIDGE_MATRIX rate=%d idle=%d 16 batches 256 bytes each direction",rate,idle)
    export("matrix",rows)
    assert len(rows)==80
