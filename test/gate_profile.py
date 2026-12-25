"""Split only the 80-batch workload by rate. The RTL peers and checks are unchanged."""
import os
from random import Random

import cocotb
import bridge_tests as b


@cocotb.test()
async def gate_profile(dut):
    rate_requested = int(os.environ["GATE_RATE"])
    host = await b.boot(dut)
    rng = Random(b.SEED)
    rows = []
    for rate, idle in b.PROFILE:
        req, rsp = list(range(256)), list(range(256))
        rng.shuffle(req)
        rng.shuffle(rsp)
        for index in range(16):
            # Consume the same PRNG sequence as the unpartitioned RTL test.
            phase = rng.randrange(1, 997) / 997
            if rate != rate_requested:
                continue
            if rows:
                await host.restart()
            start = 16 * index
            data, answer = bytes(req[start:start+16]), bytes(rsp[start:start+16])
            delay = index % 4
            key = f"matrix_{rate}_{index}"
            source = b.UARTSource(data, rate, phase, idle)
            target = b.SPITarget(answer, delay)
            res = await b.capture(host, source, target, case=key,
                                  name=key if index == 0 and rate in (100,102) else None)
            row = dict(rate=rate, idle=idle, phase=phase, delay=delay, tx=data.hex(),
                       reply=answer.hex(), case=key, seed=b.SEED)
            try:
                row["timing"] = b.validate(res, data, answer)
            except Exception:
                res.trace.save("failure_" + key, row)
                raise
            rows.append(row)
    assert len(rows) == 16
    for field in ("tx", "reply"):
        assert sorted(v for r in rows for v in bytes.fromhex(r[field])) == list(range(256))
    dut._log.info("BRIDGE_MATRIX rate=%d idle=%d 16 batches 256 bytes each direction",
                  rate_requested, rows[0]["idle"])
    b.export(f"profile_{rate_requested}", rows)
