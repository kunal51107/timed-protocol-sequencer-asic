# How to check the result

A simulator can agree with the RTL for the wrong reason. Both could get
bit order backwards. That’s why the 1-Wire target in [rom_peer.py](tests/rom_peer.py)
can see only the output data and enable pins and a tick count. It has to
decode the command from pulse widths before it supplies the ROM bits.

## Start with the failure

The old loader checked the top byte of a reply for zero. That sounded
reasonable until a reset between COMMIT and POLL returned `00050000`.
The top byte is zero, but the program has vanished. A successful commit
with empty queues should return `00450000`.

The read case is worse. The byte may already have left the FIFO.
[The driver](tools/rp2350_loader.py) treats the result as uncertain if
the response is lost or its state is inconsistent. It checks the image
again after RX_READ because reset can arrive halfway through the reply.
It never retries an uncertain read. The test counts destructive requests,
so returning an exception after silently reading twice would still fail.

There is no transaction ID or reply checksum on the wire. A corrupted
reply that still looks valid can escape these checks. A reset after the
last observation also remains possible. Applications need a transaction
boundary, such as discarding a damaged ROM and starting a fresh bus reset.

## Reproduce it

Run from the root with Python 3.11+, GNU Make, Icarus and vvp available.

```sh
python -m pip install -r test/requirements.txt
python -m pytest -q -s tests/test_driver.py tests/test_reload.py
python -m pytest -q -rs tests
make -C test
python -m cocotb_tools.check_results test/results.xml
```

The first pytest command works without HDL tools. The full Make target
requires them. A skip from pytest alone leaves the RTL comparison open.
The runner saves `test/tb.fst` and `test/results.xml` with the test run.

| Evidence | Expected behavior and observed result |
|---|---|
| [Driver fault injection](tests/test_driver.py), 16 cases | Inject reset after BEGIN, WORD, COMMIT, PROGRESS, TX_WRITE, RUN and RX_READ. Check lost, truncated and zero responses, bad CRC, full queues, partial writes, timeout and recovery. All passed on the model. |
| [Runtime reload and bus margins](tests/test_reload.py), 8 cases | Reprogram through real driver frames, exercise presence at both timing extremes, a delayed zero, slow release, missing or held-low devices and bad ROM CRC. All passed on the model. |
| [Architectural checks](tests/test_milestone1.py) | The original 16 tests cover the eight golden images, all-word legality in the model, timing boundaries, malformed loads and FIFO collisions. Passed. |
| [Lockstep](tests/test_rtl_lockstep.py) | Icarus compares 33 fields, 293 bits per rising edge. The unchanged generator produced 1,440,631 edges in the baseline review. The test checks the exact generated count against vvp output. Passed on the CI runner. |
| [Reset and pulse](test/test.py) | Sample OE during RUN and POLL. Require one low tick, interrupt a WORD, deselect during a blocked drive and load a short program. Passed on RTL. |
| [UART](test/uart_tx.py) and [external peers](test/protocols.py) | Decode both UART directions, all four SPI modes and six I²C speed and response cases. Passed on RTL. |
| [Pin-level reload](test/reload.py) | One reset, UART 55, STOP, new image, then command 33 and 64 read slots. The RTL returned `28 5A 01 80 7F 00 42 A1`. |

[Run 51402739440](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51402739440)
at `2a825cb` reports **41 pytest cases and 15 cocotb cases passed**.
The 24 additional Python cases use the actual driver or the model directly.
The driver runs against [driver_wire.py](tests/driver_wire.py).
It advances simulated time through all four SPI bytes and the CS delays.
The nominal reload case took 728 host frames and 682,944 model clocks
including the test waits. The bare Read ROM program used 145,269 clocks
from its first instruction through HALT. These are different measurements.

### What the waveform should show

Open the run’s FST in Surfer or GTKWave. In `reload.uart_to_read_rom`,
look at `clk`, `rst_n`, `ena`, `ui_in[6:4]`, `uo_out[7:4]` and P0 on
all three `uio` buses. After the last UART stop bit, OE drops. The next
host upload changes how P0 behaves. During Read ROM, output data stays
zero and OE produces the pulses. The resolved input goes low during
presence even though OE is zero. That’s the target answering.

The host helper defers validation of RUN until the next frame. Its first
reply belongs to the preceding request. Waiting for another whole SPI
frame before monitoring P0 would hide the first UART transitions.
A short program can finish before the host has read its RUN response.

### Gates and formal checks

The [original gate job](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/46642848199/job/142675888118)
passed two tests. The [new Makefile](test/Makefile) selects the same
15 pin tests for gates and RTL. Consult the [branch GDS run](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51402739490)
for the expanded gate result. The internal-register lockstep test stays
on RTL since synthesis can rename or remove its observation points.
To replay the gate suite, use a matching Tiny Tapeout gate netlist at
`test/gate_level_netlist.v`, the PDK root from that build and
`make -C test GATES=yes PDK=ihp-sg13cmos5l`. Check results.xml again.

With Yosys installed, run `python formal/check.py`. The two [contracts](formal/contracts.v)
each compare adjacent states with reset tied inactive. FIFO inputs are
qualified using the old count. The check asks whether a legal count can
leave 0–8 or disagree with a widened independent calculation. The engine
check covers pin release on fault or clear, preservation of open-drain
safety under the applied mask, push/pop guards, PC holds, NOP wrap and
unconditional jumps. Each proof must report PASS. These checks leave
the host loader, asynchronous reset and full program behavior to other
tests. At top level `execute = mode == RUN && !clear_exec` in
[src/project.v](src/project.v) gates execution. The invalid-image
interlock has simulation coverage and no separate formal proof here.

No test on this page measures board rise time, metastability, jitter or
behavior of fabricated silicon.
