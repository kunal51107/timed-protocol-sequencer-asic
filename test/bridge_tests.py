"""First establish the unmodified bridge's measured timing on the RTL."""
import cocotb
from bridge_pins import Management, SPITarget, UARTSource, capture, image, receive_uart


@cocotb.test()
async def original_stop_reproduction(dut):
    """Characterization, including known short stops. This is not acceptance."""
    program = image()
    assert (program.used, program.crc) == (93, 0xBFB2)
    host = Management(dut)
    await host.boot(program)
    for rate, expected in [(98, (249, 250)), (100, (207, 208)),
                           (101, (186, 187)), (102, (166, 167))]:
        if rate != 98:
            await host.restart()
        requests = bytes(range(16))
        slave = SPITarget(bytes(16))
        line = await capture(host, UARTSource(requests, rate), slave)
        rx, start = receive_uart(line)
        assert bytes(slave.words) == requests and rx == b"\x96" + bytes(16)
        # Every zero reply stays low until the stop. Exclude marker and drain.
        spans = []
        for a,b in zip(start[1:15],start[2:16]):
            rise = line.index(1,a,b)
            assert all(line[rise:b])
            spans.append((b-a,rise-a,b-rise))
        low, high = min(v[2] for v in spans), max(v[2] for v in spans)
        dut._log.info("STOP_STUDY rate=%d starts=%s low=%s stop=%d..%d n=%d decoded=17",
                      rate, sorted(set(v[0] for v in spans)),
                      sorted(set(v[1] for v in spans)), low, high, len(spans))
        assert len(spans) == 14 and (low, high) == expected
