# Firmware SPI target

[mode0.asm](examples/target/mode0.asm) implements a selected, MSB-first
mode 0 endpoint on the programmable pins. Connect external SCK to P0,
MOSI to P1, MISO to P2 and active-low select to P3. The P2 output is
push-pull only while the firmware owns the bus. Use an idle-low clock,
high select and a separate management SPI connection.

## Controller contract

This is a fixed-length endpoint at a 24 MHz core clock. The conservative
single-byte profile uses at most 1 MHz SCK. Use core-clock units for all
of the following timing constraints. One tick is about 41.667 ns.

- Wait at least 16 ticks after RUN before selection. After selecting,
  wait at least 16 ticks before the first rise. P2 becomes enabled ten
  ticks after the captured select, or up to eleven ticks after the pin edge.
- Use high and low intervals of at least ten ticks each, with a period of
  at least 24. The edge monitor requires at least one full tick of MISO
  setup and hold, and stable data for the selected high phase. These are
  explicit engineering checks on ideal digital pins.
- Present MOSI at least two ticks before rising SCK and keep it valid for at
  least six ticks after. The INL instruction sees a later synchronized level.
  Changing data on the falling edge satisfies this with the stated widths.
- Allow eight ticks from final falling SCK to deselection and 16 ticks
  deselected between transactions. Allow up to 12 ticks (500 ns) for
  output release, including cancellations. Another driver must remain
  off throughout that guard. This endpoint cannot guarantee immediate
  shared-bus turnaround. Verify the electrical guard separately.
- The default image transfers exactly one byte. For a fixed two-byte
  transaction assemble the same source with LY 2 in place of LY 1. Extend
  the low interval between bytes to at least 20 ticks. Use a separate
  select per frame. Extra SCK edges after completion are ignored until CS
  rises. Arbitrary streaming and dynamic frame lengths are unsupported.

## Host and cancellation

Use BEGIN with OD mask 0, all 128 WORD frames with zero padding, and COMMIT
with the assembler CRC. Use TX_WRITE (20 hex) for one response per byte
before RUN (13 hex). Poll the reply to each command on the next frame.
Start with RX empty. Each FIFO holds eight bytes. Between bursts, query
COUNTS (18 hex), read complete bytes with RX_READ (21 hex) and refill TX.
No host operation is required during data transfer.

The firmware pops TX at byte entry before enabling MISO. A started byte
consumes that response even when cancelled. A partial byte never reaches
PUSH. The next eight shifts overwrite the partial value. A complete byte
needs an eighth falling SCK observation and a subsequent low CS check.
Raising CS after only the eighth rise can discard it. A short final hold
is outside the contract. For two-byte operation the first complete byte
remains queued after a later cancellation. The next response can already
have been popped when CS changes near a byte boundary. Read COUNTS or
STOP, drain RX, FLUSH and reload responses to resynchronize a cancelled
burst if that matters to the application.

With CS high the release path executes Z P2 and rearms. With CS low and SCK
frozen the device remains selected indefinitely. There is no internal timeout.
STOP (14 hex) clears execution and releases the pin on command acceptance.
Reset invalidates the image. An empty TX at selection traps with detail 11,
a full RX with TX available traps with detail 12 before another pop. Both
faults release P2. Use DIAG (17 hex), STOP, service the queues, CLEAR
(16 hex) and RUN. If both conditions hold, the empty check comes first.

## Timing analysis

HIGH and LOW are safe for initial CS synchronization with the outputs off.
While shifting, each poll comprises GET CS, JB cancel, GET SCK and a
conditional branch. Each consumes one edge. A sampled SCK change can wait
zero to three ticks for polling and two more for synchronization. INL sees
the pin two ticks after the successful SCK capture, making the effective
MOSI offset two to five capture ticks after the rise. After a falling level
the branch, DX and OUTH update MISO five to eight ticks after the captured
edge. A freshly entered byte also checks both FIFOs and initializes X.

A CS sample followed by a taken branch and Z needs four ticks from capture.
The same-phase loop checks CS every four ticks. The longest interval
between checks on the byte rollover path is eight. This gives a conservative
12-tick external release budget including capture phase. It is a conditional
digital bound for these instructions, without host interference. A pulse
shorter than the polling interval can be missed. With the blocking comparison
image a stopped clock at RISE or FALL prevents the program from reaching Z.

## Reproduction

Run from the project root. See [TIMING.md](TIMING.md) for interpretation.
Input events in the analyzer are explicit fixture changes at the first
capture edge. Physical sub-tick intervals are measured by the independent
controller. A model capture time is an inference about the two-flop path.

```sh
python tools/timing.py examples/target/mode0.asm --contract contracts/spi_target.json --listing
python -m tools.target_study target-reports
python -m pytest -q tests/test_spi_target.py
python -m pip install -r test/requirements.txt
TARGET_GROUP=abort make -C test COCOTB_TEST_MODULES=target_tests
python -m cocotb_tools.check_results test/results.xml
```

Use data0 through data3, sweep, blocking, abort, pair, lifecycle and mutations
as TARGET_GROUP. The controller schedules all edges before observing the DUT.
It uses the existing physical management loader, pin directions and sampled
data, then drains RX over the management bus. The old blocking image and
all deliberate defects are isolated in test/. Negative probes retain the
measured faults even when the test detecting them passes.

The SPI target workflow runs RTL first. Gate jobs reuse the exact original
submission, verify its source, archive, GDS, netlist and PDK file digests,
and compare the nine shared JSON records byte for byte. Download the group
JSON files into a single directory and pass --records DIRECTORY to the
target study to check the model against observed pins. These checks do not
cover delay annotation, metastability, board timing or physical signoff.
