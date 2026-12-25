# A 16-byte UART to SPI bridge on the unchanged sequencer

The RTL checkpoint is [2b169e4](https://github.com/kunal51107/timed-protocol-sequencer-asic/tree/2b169e4fb058bd88ccdadcb5127c4680b398fb50). Both bridge programs run on that hardware. This branch excludes its own pushes from the automatic GDS workflow. It leaves the gate suite alone.

## Reproduce with Icarus and Cocotb

From a clean checkout of this branch, use Python 3.11, Icarus Verilog 12 with vvp and GNU Make. The CI runner uses Ubuntu 24.04 and Cocotb 2.0.1. These commands run the original Python and RTL suites as well as the bridge tests.

```sh
python -m pip install -r test/requirements.txt
make -C test clean
make -C test
python -m cocotb_tools.check_results test/results.xml
```

To run only the bridge Cocotb module, use `make -C test COCOTB_TEST_MODULES=bridge_tests` after cleaning. The existing Makefile still runs the Python and differential tests. To replay only the original timing measurement add `COCOTB_TEST_FILTER=original_stop_reproduction`. Check the XML after every run. In CI, select the test workflow **for your exact commit**, then download the test-results artifact. The testbench writes the summary XML, the full tb.fst and the test/output directory.

- [Original lab image](../examples/bridge_fast.asm) has 93 words, open-drain mask 00 and CRC BFB2. Its name comes from the lab archive. It is the 2.4 MHz version.
- [Revised image](../examples/bridge.asm) has 93 words, mask 00 and CRC 7500. Nine AT operands changed. The loader always sends all 128 words including padding.
- [Physical peers](../test/bridge_pins.py) drive the package pins. Management uses [Board](../test/host.py) for mode-0 32-bit frames, delayed replies, BEGIN, 128 indexed WORDs, COMMIT, POLL and RUN. The SPI payload port is separate. The tests do not read internal signals. The assembler supplies bytes, with no cycle model involved.
- [Tests](../test/bridge_tests.py) use seed 0xB71D6E. [Timing checks](../test/bridge_timing.py) reconstruct edges independently of the byte decoders. [Trace writer](../test/bridge_trace.py) exports per-case pin changes and VCD files.

## Contract

The sequencer runs at nominal 24 MHz. The RTL clock is 41,666 ps. P4 accepts UART 8N1, LSB first, nominal 115,200 baud. P5 transmits a `0x96` marker followed by one reply per request. The host supplies no payload. It can request STOP explicitly. Pin P0 is mode-0 SCK, P1 is MOSI, P2 is MISO and P3 is active-low select. Each byte uses a separate select window, MSB first.

Send exactly 16 requests. The first 16 TX frames start 65 clocks after the corresponding first sampled falling edge on P4. While R collects the request, T shifts the prior answer. A valid incoming stop allows the SPI exchange. The final response drains without a dummy SPI transaction. After HALT the pins retain their idle values until STOP, BEGIN or reset.

A nominal bit occupies 625/3 core cycles. Require each visible start and data symbol to last 208 or 209 ticks and the high stop interval to cover at least one full nominal bit, rounded up to **209 clocks**. Consecutive equal symbols hide transitions. The tests check those runs as a group. Zero replies expose both stop boundaries. Alternating 55 hex replies expose every symbol. A trailing idle interval is a lower bound on the final stop.

## Observed defect and correction

[The first RTL run](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51729758095) used the original program alone for the bridge measurement. It decoded the marker and all 16 replies at every test rate. Fourteen adjacent zero replies per rate expose the stop, excluding the marker and separate drain. The stop interval is the spacing of the input starts minus the time from TX start to TX stop. TX retriggers from every request. Its data schedule remains fixed even when requests arrive sooner.

| Input change | Unpaced start spacing | Original stop | Revised stop with stated idle | Added idle ticks |
|---|---:|---:|---:|---:|
| −2% | 2125–2126 | 249–250 | 251–252 | 0 |
| −1% | 2104–2105 | — | 230–231 | 0 |
| Nominal | 2083–2084 | 207–208 | 209–210 | 0 |
| +1% | 2062–2063 | 186–187 | 209–210 | 21 |
| +2% | 2042–2043 | 166–167 | 210–211 | 42 |

The corrected nine-symbol prefix is 1,874 ticks instead of 1,876. Relative edges on the interleaved frames fall at 208, 416, 625, 833, 1041, 1250, 1458, 1666 and 1874. The receive checks, SPI exchange, drain and program depth remain the same. Require at least **2,083 captured clocks between input starts**. The two faster unpaced profiles still fail the stop check. At +1% the unpaced stop is 188–189 and at +2% it is 168–169. Their failures are explicit negative controls in the suite.

With these settings continuous input works at the tested −2%, −1% and nominal rates. The faster positive tests include inter-frame idle. At +2% this costs 1.75 µs per request gap, reducing the theoretical input rate from 11,750.4 to about 11,514 bytes/s. These are steady request rates, before final drain, reload and host overhead. A faster continuous source and full nominal-duration output frames cannot be guaranteed indefinitely without buffering or backpressure.

## Edge ledger

Use the core edge that first captures P4 low as tick 0. Word addresses below are decimal listing references only. The testbench never reads the execution address. Offsets come from the pin traces and perturbation tests, with the instruction timing in [SPEC.md](../SPEC.md) explaining the schedule.

| Word(s) | Path | External observation or accounting in ticks |
|---|---|---|
| 7–12 | FALL, MARK, AT, GET, JB, LO | An input captured at 0 is visible to FALL at 2. MARK anchors 3. GET reads the sample at 61. JB costs one cycle either way. A qualified start drives P5 low at 65. |
| 13–44 | Interleaved OUTL and INR | P5 data begins at 273, 481, 690, 898, 1106, 1315, 1523, 1731. P4 samples occur at 313, 521, 729, 938, 1146, 1354, 1563, 1771. |
| 45–49 | End of TX, incoming stop, JNB | P5 goes high at 1939. The stop decision uses P4 at 1944. A low sample branches to TRAP 5 before CS can fall. |
| 50–63 | R2T, LX, select, 8 clocks, deselect | CS falls at 1950. Rising SCK at 1955 + 10k, falling at 1960 + 10k for k from 0 through 7. INL consumes the sample two clocks after each rise. DX costs one on every bit. CS rises at 2036. |
| 64–65, 88–91 | R2T, DY, GET, JNB, J | DY takes one clock on both paths. The continuing path checks idle at 2037, then returns to FALL by 2042. That leaves 41 ticks from rearming to the earliest supported incoming start. The CS-to-input gap is 47 ticks or more. |
| 66–87 | Final reply | The last TX start is 2195 ticks after request 16. The preceding visible stop has 256 clocks. The drain prefix is 1875 ticks, followed by at least 209 high ticks through HALT. |

The data sample probe injects a one-clock pulse in each nominal zero data bit. It moves all pulses one tick earlier and later. Only the centered pulses change the SPI words from 00 to FF. Start pulses of 61 and 62 clocks bracket qualification. Moving the stop rise from 1944 to 1945 switches from a valid exchange to TRAP 5. For the accepted matrix, isolated start widths measured 208 ticks and isolated data widths measured 208 or 209. The five CS-to-input gaps were 89–90, 68–69, 47–48, 47–48 and 48–49 ticks respectively. These digital edge probes locate samples. They do not model analog setup, hold or metastability.

| Mode 0 check | Observed ticks | Time at 24 MHz |
|---|---:|---:|
| SCK high and low | 5 each | 208.33 ns each |
| Select to first rising edge | 5 | 208.33 ns |
| Last falling edge to release | 6 | 250 ns |
| MOSI minimum setup / hold about a rising edge | 3 / 7 | 125 / 291.67 ns |
| Shortest CS release to next captured start in accepted profiles | 47 | 1.958 µs |

MISO changes at the first falling **core** edge after CS assertion or falling SCK, plus a chosen whole-clock delay. The randomized matrix uses 0–3 added clocks, giving at least 1.5 ticks of digital lead. The boundary probe reaches **4.5 clocks** of total delay with half a tick left (20.83 ns). At 5.5 clocks a requested 55 hex becomes AA hex. The externally visible boundary is the rising SCK edge. A synchronous implementation consumes that sample two clocks later. The monitor's integer MISO lead measures from the first core rising edge seeing the changed value. Add half a tick to obtain the driven lead in the matrix.

The smallest accepted output stop is exactly the 209-tick threshold, **zero spare whole clocks**. That leaves 2/3 tick (27.78 ns) relative to the mathematical bit period. The schedule has no allowance for a one-tick loss at that minimum. Budget extra idle when source drift, jitter or board timing are uncertain. These are digital protocol intervals. They do not measure cell timing slack, pad delay, clock uncertainty or a fabricated chip.

## Verification scope and limits

[The first expanded run](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51730437853) passed the data matrix and 21 of 22 Cocotb tests. It failed while checking the expected rejection of a 188-clock stop. Cocotb rewrote the assertion message as text. The negative test now checks a specific ShortStop exception and its measured width. The 209-clock threshold remains unchanged. The final run is the test workflow on this revision.

The matrix has 80 batches. At each of the five declared profiles, two independently shuffled permutations cover all 256 request values and all 256 response values. That gives 1,280 UART requests, 1,280 SPI transactions and 1,360 TX frames including markers. The matrix varies initial fractional phase and target delay by batch. It does not cover the full byte-pair cross product, arbitrary jitter or all possible phases.

| Stimulus | Required observation |
|---|---|
| Ordinary batch | 16 complete, eight-bit CS windows, then the final answer. No extra selects, unselected clocks or management activity. |
| False start | A 48-clock glitch in idle is ignored. The first CS is still at tick 2250 in the test capture. A pulse still low at the qualification sample can be accepted. |
| Bad stop on request 4 | Exactly three SPI transactions complete. P pins release, IRQ asserts and DIAG reads 0580 hex. No transfer for the malformed byte. The concurrent UART reply can be cut short. |
| Next start too early | Force P4 low at the idle check after request 1. One SPI exchange completes, DIAG reads 0680 hex and the pads release. This is a specific overrun test. A shortened TX stop can occur well before any overrun trap. |
| Missing SPI response | A disconnected target modeled with a pull-up reads as FF. This is indistinguishable from a valid FF. A late response can silently change the data. Use framing or a known challenge at the application layer if detection is required. |
| Host STOP | A real 32-bit command takes effect during a UART frame and again inside a selected SPI byte. OE and output data go to zero, READY remains high and RUN can reuse the committed image. |
| External reset | Tested in the same two protocol phases. OE, data and status clear before the next clock. READY returns on the third rising edge after release. Status is EMPTY and the image must be reloaded. |
| Live reload | Without a reset, load the UART transmitter after the bridge, issue STOP, then reload and check another full bridge batch. |

STOP and reset can truncate an active byte. The receiver must discard a partial frame. Released CS and TX need external bias for defined idle levels. No timeout is promised if requests cease before the sixteenth byte. Use host STOP to abort. There is no automatic reply retry, payload queue or unbounded stream in this program.

### Reading the evidence

The VCDs in `test/output` are sparse pin captures with a regenerated periodic clock. Time zero is the falling core edge before the first observation after RUN. Each tick's outputs are observed after settling and assigned to that tick's rising edge. An asynchronous reset is checked separately 2 ps after assertion. Inspect `uio_oe` together with `cs_n` and `tx`. Those aliases show output latch values even on released pins. The native `tb.fst` in the Actions artifact covers loading and all tests.

Open `original_102.vcd`, `zero_102_0.vcd` and `zero_102_42.vcd` to compare original, revised unpaced and revised paced output. Use `matrix_100_0.vcd` for ordinary data and `late_miso.vcd` for the corruption case. The matrix exports the seed, phase, request bytes, reply bytes, delay and min/max measurements in `matrix.json`. Unexpected capture failures save pin data before raising. Failed matrix comparisons save a case-specific trace. The job log includes compressed pin data and its SHA-256 so each VCD can also be rebuilt with `python test/bridge_trace.py path/to/case.json`. Only pass a JSON trace with a transitions list.
