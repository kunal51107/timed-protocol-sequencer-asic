# A UART pin that reads a thermometer’s serial number

With the UART program loaded, P0 sends the byte `55`. The alternating
bits make each interval easy to measure. The host then stops the engine,
writes a new image through the same SPI pins and runs it. P0 pulls low
for half a millisecond, lets go and listens for a 1-Wire presence pulse.

There is one instance of the sequencer in [the testbench](test/tb.v).
[The test](test/reload.py) resets it once, before the UART transmission.
The RTL has no idea what a thermometer is. In fact, the entire Read ROM
command is the constant `33` in [a 52-word program](examples/onewire.asm).
The remaining 76 words are padding. The target in this test is simulated.

## What the host pays for

The RP2350 supplies a mask, 128 words and a CRC over the mask and all
256 payload bytes. BEGIN invalidates the old image. COMMIT makes the
new image runnable only after the loader has accepted all the words in
order and checked the CRC. It takes another command to start execution.

This design spends time loading firmware to keep host latency out of
individual bits. At 1 MHz, the MicroPython driver's four-byte SPI frame
takes at least 38 µs including the three 2 µs delays. Each request needs a following POLL to collect its reply. A load now takes 264 frames, about 10.03 ms before
Python overhead. Repeating a measurement needs only a new RUN and
a clean pair of queues. Reset or deselection loses the image.

## Why the timer has an anchor

Counted delays work well until two paths through a loop take different
amounts of time. In Read ROM, the eighth bit has to push a byte and reset
a counter. If the firmware slept for the same interval after every bit,
each byte boundary would slip.

`MARK` records an origin. `AT n` waits until that origin is at least n
cycles old. `PER n` also moves the origin to the edge on which the wait
actually finished. In the read loop both paths reach PER before the
deadline. The next low edge lands 1,680 ticks after the previous one.

Here is a detail worth checking in the listing. The jump back from PER
costs one tick, so the falling edge is two ticks after the anchor.
`AT 315` retires on tick 315 and `INR P0` retires on tick 316.
INR sees the pad captured two ticks earlier. Relative to the falling edge
that leaves 316 − 2 − 2 = 312 ticks, exactly 13 µs.

The [I²C program](examples/fast.asm) uses the other property of PER.
If the target holds SCL low, the engine waits for the observed high and
can miss the original deadline. PER starts the next period from that
late edge. The following clock still gets its full low interval.

## One wire, two drivers

The example follows the standard-speed [DS18B20 timing table and Read ROM
description](https://www.analog.com/media/en/technical-documentation/data-sheets/DS18B20.pdf)
on pages 3 and 11 and the slot diagrams later in the data sheet.
Connect **one** externally powered 3.3 V device, a common ground and a
pull-up from P0 to 3.3 V. Start with 4.7 kΩ on a short bus and measure
the rise time. Disconnect the UART endpoint before wiring the sensor.
The testbench changes the external peer at the same point.

| Action | Clocks at 24 MHz | Time |
|---|---:|---:|
| Reset low | 12,000 | 500 µs |
| Presence sample after release | 1,680 | 70 µs |
| Write one low | 144 | 6 µs |
| Write zero low | 1,512 | 63 µs |
| Read initiation low | 72 | 3 µs |
| Read sample after falling edge | 312 | 13 µs |
| Successive slot starts | 1,680 | 70 µs |

The mask `01` makes a high output release P0. A target can then pull it
low. OUTL sends the command least significant bit first. INR shifts each
reply bit into the high end of R. After eight shifts, PUSH stores the byte
in the correct order. The response fills the entire RX FIFO.

The first version kept a zero low for 64 µs. With a simulated 5 µs rise,
the line was still low at the recovery check, about 68.54 µs into the
slot. Releasing at 63 µs fixed that test. The margin is small. Measure
it with the intended cable and pull-up before using a real device.

Trap 03 means no presence at the sample. Trap 04 means the line was low
when it should have recovered. The host checks the ROM’s CRC-8 separately
from the loader’s CRC-16. A successful Read ROM returns a family code,
a six-byte serial number and a checksum. Temperature conversion, parasite
power and multi-device enumeration are outside this example.

## Why keep one engine at 24 MHz?

A single 12-bit delay covers 170.67 µs at 24 MHz. For a 500 µs reset,
the program uses three delays and counts the edge that releases the line.
At 48 and 60 MHz a single delay covers 85.33 and 68.27 µs. A 9,600 baud
bit takes 2,500 ticks here and would require 5,000 or 6,250 ticks there.
Longer delays are possible with loops. They cost words and instructions.

A faster clock buys more instructions per short bit and finer edge
placement. It also shortens the delay range, tightens timing and increases
clock switching for a given activity and voltage. No power comparison
has been measured. Doubling the clock would require new firmware timing,
rechecked I/O assumptions and a fresh physical run.

A single program can interleave work. For instance, between UART edges
it can use GET I0 and OUTB O0 to copy an input then wait at PER. That
works only if every path reaches the deadline. A blocked FALL, PULL or
HIGH can stall the entire program. There is no second PC to keep an
unrelated stream running.

The [ISA reference](SPEC.md) specifies the eight original programs.
The [physical results](PHYSICAL_DESIGN.md) explain why the instruction
store still uses flip-flops.
