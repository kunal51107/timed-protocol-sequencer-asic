# Timed Protocol Sequencer

[Run the firmware SPI target](SPI_TARGET.md) on the existing sequencer.
The controller determines SCK and select timing. See the guard time before sharing MISO.

[Analyze a program's timing](TIMING.md) with `python tools/timing.py examples/bridge.asm`.
The report separates cycle-model measurements, static bounds and contract failures.

P0 sends a UART byte. The host stops the engine, loads a different program
and reads a 64-bit 1-Wire serial number on the same pin. There's no chip
reset between transfers. [Watch the sequence in the RTL test](test/reload.py)
or replay it with the real host driver against the Python model.

```sh
python -m pip install -r test/requirements.txt
python -m pytest -q -s tests/test_reload.py::test_runtime_reload
```

The test sends `55`, then reads `28 5A 01 80 7F 00 42 A1` from a simulated
target. [How the timing works](DESIGN.md) · [Test results](VERIFICATION.md)
· [Layout and timing reports](PHYSICAL_DESIGN.md) · [AI use](AI_USAGE.md).

A single 24 MHz engine executes a volatile 128 × 16-bit image. The RP2350 uses a dedicated mode-0 SPI port to load the image and exchange bytes. Firmware controls all eight bidirectional pads, four dedicated outputs, and sampling of four dedicated inputs. The target is Tiny Tapeout IHP CMOS5L, 8×4 tiles.

## UART to SPI bridge

[Run the 16-request bridge and inspect the measured timing](docs/bridge.md).
The sequencer returns an initial marker and 16 replies at 115,200 baud.
At nominal input speed the revised program accepts consecutive frames.
Faster input requires extra idle to preserve a full output stop bit.

## Write and run firmware

From the repository root, use Python 3.8+ to assemble a padded, high-byte-first image or inspect simulated pin activity.

```sh
python tools/asm.py examples/tx.asm -o uart.bin
python tools/sim.py examples/tx.asm --tx a55a --cycles 5000 --vcd uart.vcd
```

The assembler reports the OD mask and commit CRC. Each file below is an independent program. The example hex bytes in the last column are FIFO payloads.

| File in examples/ | Pins | Behavior | TX prefill |
|---|---|---|---|
| tx.asm | P0 TX | 115200 baud, 8N1, idle high when the queue empties | A5 5A |
| bridge.asm | P0–P3 SPI, P4 RX, P5 TX | 16 requests, 2.4 MHz mode 0, marker 96 then replies | none |
| rx.asm | P0 RX | 115200 baud, false-start filtering, framing diagnostics | none |
| spi0.asm through spi3.asm | P0 SCK, P1 MOSI, P2 MISO, P3 CS_N | 1 MHz, 64 full-duplex bits per chip selection | eight bytes |
| fast.asm and std.asm | P0 SDA, P1 SCL | 400/100 kHz combined transaction, writes register index then reads two bytes | A4 37 A5 for address 0x52 |
| onewire.asm | P0 DQ | Standard-speed 1-Wire Read ROM, one externally powered target | none |

The I²C examples require external pull-ups and a single controller. SPI bursts assume eight TX bytes and an empty RX FIFO. UART TX and RX use separate images. A blocked wait keeps BUSY high until its condition is met or the host stops the engine.

## Host connection

The host drives CS_N, SCK and MOSI on UI4–UI6 and reads MISO, READY, BUSY and IRQ on UO4–UO7. Tie UI7 low. Use a point-to-point, 3.3 V connection. With the design selected and the core clock running, configure the host SPI controller at 1 MHz or slower, polarity 0, phase 0, MSB first. Use manual chip select. Verify setup, hold and phase widths against Section 3 of SPEC.md for your host hardware.

Copy tools/rp2350_loader.py and uart.bin to a MicroPython host. With spi, cs_n and ready bound to the pins wired to the chip, run:

```python
from rp2350_loader import Sequencer
chip = Sequencer(spi, cs_n, ready)
chip.load("uart.bin", 0x00, 0x7E24)
chip.run(bytes([0xA5, 0x5A]))
```

For the four bundled SPI programs, use `chip.spi_burst(eight_bytes)`.
It waits for completion and drains the eight received bytes. For I²C,
call `chip.run(bytes([0xA4, 0x37, 0xA5]))`, then `chip.wait_done()` and read
two bytes with `chip.read_rx()`. UART streams wait indefinitely by design.
These helpers expect the default CFG=03, a valid image and empty queues
before each new run. The host uses the mask and CRC to recognize bundled
images. That pair is a convenience for these examples and can collide
with a custom program. The wire format has no program ID.

To read one externally powered 1-Wire device, assemble
`python tools/asm.py examples/onewire.asm -o onewire.bin`. Copy
`tools/onewire.py` and the binary to the MicroPython host. Connect the
external pull-up as described in [the wiring notes](docs/info.md).

```python
from onewire import read_rom
chip.load("onewire.bin", 0x01, 0xEFCE)
print(read_rom(chip))
```

On a timeout or fault inspect `chip.last_failure`. To interrupt a run,
`chip.recover()` records diagnostics, PC and counts before STOP. STOP
preserves unread bytes. Drain wanted data only if the transaction is
known. When intentionally abandoning a transfer, use
`chip.recover(discard=True)` to flush and clear it. Never retry a lost
RX_READ. After a reset, deselection, failed load or uncertain read,
reload the firmware and restart the application transaction. A software
deadline cannot interrupt a blocked MicroPython SPI call. Check that
the bus is idle before restarting a peripheral.

## Verify

Install Icarus Verilog with vvp, GNU Make, Python 3.11+ and the packages in test/requirements.txt. From the root run:

```sh
python -m pip install -r test/requirements.txt
make -C test
```

The RTL target runs the assembler and behavioral regressions, cycle-by-cycle differential comparison, and independent cocotb peers attached to the top-level pins. It requires Icarus. For waveform inspection, open test/tb.fst. The gate-level target uses the netlist and cell models supplied by the Tiny Tapeout GL workflow and runs the pre-existing pin-level suite. The bridge tests are RTL-only. The project uses the same clock for every functional update. Reset assertion is asynchronous, with functional operation starting on the third rising edge after release.

The hardening period is 41.666 ns. Use the GDS workflow's post-route STA for the final commit to assess clock closure. Board propagation, peer timing, metastability, actual I²C rise times and fabricated-silicon behavior require separate electrical verification. The host example has been designed for MicroPython; a board demonstration is pending.

## Design and verification sources

- [Architecture, instruction encodings, loader and timing ledgers](SPEC.md)
- [Assembler](tools/asm.py) and [cycle model](tools/sim.py)
- [Instruction engine](src/sequencer_engine.v), [FIFO](src/sequencer_fifo.v) and [host/top](src/project.v)
- [Golden listings and model peers](tests/test_milestone1.py), [lockstep](tests/test_rtl_lockstep.py), [UART transmitter](test/uart_tx.py) and [external protocol peers](test/protocols.py)

The [AI disclosure](AI_USAGE.md) covers design, implementation and testing.
SWD remains an experiment. The firmware in this repository demonstrates
UART, SPI, I²C and the single-device 1-Wire ROM command.
