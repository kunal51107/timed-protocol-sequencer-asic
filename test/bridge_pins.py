"""External, digital bridge peers. All observations are package pins."""
from pathlib import Path
import sys

import cocotb
from cocotb.triggers import FallingEdge, Timer
from host import Board

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.asm import assemble

CLK_PS = 41666                      # match Board.reset
BIT = 24_000_000 / 115200
OUT = Path(__file__).resolve().parent / "output"
MASK = 0x2B                         # SCK, MOSI, CS_N, UART TX


def image(name="bridge_fast"):
    return assemble((ROOT / "examples" / (name + ".asm")).read_text())


class Management(Board):
    """Board implements mode 0, 32-bit frames, response one frame later."""

    async def boot(self, program):
        await self.reset()
        await self.load(program)
        assert self.out & 0xE0 == 0x60

    async def command(self, cmd):
        await self.frame(cmd << 24)
        reply = await self.frame(0)
        assert reply >> 24 == 0, hex(reply)
        return reply

    async def restart(self):
        # Drain the previous RUN response before starting another batch.
        assert (await self.command(0)) == 0x00450203
        await self.frame(0x13000000)
        assert self.out & 0xE0 == 0x60


class UARTSource:
    """External 8N1 transmitter. Accumulate bit times before quantization."""

    def __init__(self, data, rate=100, phase=0.0, idle=0, glitch=0, bad=None):
        self.events, self.starts = [], []
        self.width = BIT * 100 / rate
        if glitch:
            self.events.extend([(80., 0), (80. + glitch, 1)])
        for i, byte in enumerate(data):
            start = 300 + phase + i * (10 * self.width + idle)
            self.starts.append(round(start))
            bits = [0] + [(byte >> k) & 1 for k in range(8)] + [int(i != bad)]
            self.events.extend((start + j * self.width, b) for j, b in enumerate(bits))
        self.end = round(start + 10 * self.width)
        self.events.append((self.end, 1))
        self.schedule = {}
        last = 1
        for at, val in self.events:
            if last != val:
                # t=0 is the first rising edge. Place transitions away from it.
                t = round(at)
                off = min(CLK_PS - 1, max(1, round((at - t + 0.5) * CLK_PS)))
                self.schedule[t] = (off if off != CLK_PS//2 else off - 10, val)
            last = val


def receive_uart(line):
    """Resynchronize on TX falling edges, decode with our own 115200 clock."""
    starts, result = [], []
    t = 1
    while t < len(line):
        if line[t-1] == 1 and line[t] == 0:
            starts.append(t)
            assert t + round(9.5 * BIT) < len(line), ("truncated", t)
            bits = [line[t + round((k + 0.5) * BIT)] for k in range(10)]
            assert bits[0] == 0 and bits[9] == 1, ("UART framing", t, bits)
            result.append(sum(bits[k+1] << k for k in range(8)))
            t += round(9.5 * BIT)
        else:
            t += 1
    return bytes(result), starts


class SPITarget:
    """Mode 0 target. Launch from observed CS/falling SCK, sample on rises."""

    def __init__(self, data, delay=0):
        self.data, self.delay = data, delay
        self.old, self.miso = 8, 1
        self.due, self.words, self.windows = -1, [], []
        self.edges = []
        self.active = False

    def drive(self, t):
        if t == self.due:
            self.miso = self.pending
        return self.miso

    def observe(self, t, pins):
        changed = pins ^ self.old
        if changed & 8:
            assert not pins & 1 and not changed & 1, ("CS while SCK active", t)
            if pins & 8:
                assert self.active and len(self.edges) == 16, ("short SPI", t, self.edges)
                assert all(b-a == 5 for a,b in zip(self.edges,self.edges[1:]))
                assert self.edges[0]-self.selected == 5 and t-self.edges[-1] == 6
                self.windows.append((self.selected,t))
                self.words.append(self.word)
                self.active = False
            else:
                assert len(self.words) < len(self.data), ("unexpected CS", t)
                self.active = True
                self.selected, self.word, self.edges = t, 0, []
        if changed & 1:
            assert self.active, ("unselected clock", t)
            self.edges.append(t)
            if pins & 1:
                self.word = (self.word << 1) | ((pins >> 1) & 1)
        if self.active and changed & 9 and not pins & 1 and len(self.edges) < 16:
            self.pending = self.data[len(self.words)] >> (7 - len(self.edges)//2) & 1
            self.due = t + 1 + self.delay
        self.old = pins


async def capture(host, source, target):
    """Falling-edge observation of registered outputs after each rising edge."""
    dut = host.dut
    rx = 1
    line = []
    for t in range(source.end + 2800):
        miso = target.drive(t)
        pad = (host.data & MASK) | (rx << 4) | (miso << 2) | 0xC0
        dut.uio_in.value = pad
        if t in source.schedule:
            off, rx = source.schedule[t]
            await Timer(off, unit="ps")
            dut.uio_in.value = (pad & ~16) | (rx << 4)
        await FallingEdge(dut.clk)
        assert int(dut.ui_in.value) == 16, ("management activity", t)
        assert host.oe == MASK, ("drive error", t, host.oe)
        pins = host.data
        line.append(pins >> 5 & 1)
        target.observe(t, pins)
    assert host.out & 0xE0 == 0x20 and not target.active
    return line
