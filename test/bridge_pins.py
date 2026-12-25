"""External, digital bridge peers. All observations are package pins."""
from pathlib import Path
import sys
from math import ceil

from cocotb.triggers import FallingEdge, Timer
from host import Board
from bridge_trace import Trace, PERIOD

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.asm import assemble

CLK_PS = PERIOD                      # match Board.reset
BIT = 24_000_000 / 115200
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
            self.starts.append(ceil(start - 1e-9))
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
        if self.delay is None:
            return 1  # detached device, testbench pull-up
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
            self.due = t + 1 + (self.delay or 0)
        self.old = pins


def stop_frame():
    """One management STOP. CS rises at offset 784, recognized two ticks later."""
    waveform = [0]*8
    for i in reversed(range(32)):
        mosi = (0x14000000 >> i & 1) << 6
        waveform.extend([mosi]*12 + [mosi | 32]*12)
    return waveform + [0]*8 + [16]*8


class Capture:
    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.samples = bytearray()
        self.released = self.done = None
        self.last = self.last_data = None
        self.trace = None

    @property
    def tx(self):
        return [p>>5 & 1 for p in self.samples]


async def capture(host, source, target, *, name=None, abort=None, at=None,
                  fault=False, case=""):
    """Drive independent external pins and observe settled outputs each clock.

    t=0 is the first rising edge after entry. Offsets are ps from the preceding
    falling edge. During a normal exchange UI is held at management idle.
    """
    dut = host.dut
    result = Capture(source,target)
    traced = result.trace = Trace(host)
    rx = 1
    frame = stop_frame()
    ui, rst = 16, 1
    oe, data, out = host.oe, host.data, host.out
    previous = None
    failure = True
    try:
        for t in range(source.end + 2800):
            if abort == "reset" and t == at:
                rst = 0
                dut.rst_n.value = 0
            if abort == "stop":
                idx = t - (at - 786)
                ui = frame[idx] if 0 <= idx < len(frame) else 16
                dut.ui_in.value = ui
            miso = target.drive(t)
            pad = (data & oe) | (rx << 4) | (miso << 2) | (0xEB & ~oe)
            if previous != (pad, ui, rst):
                dut.uio_in.value = pad
                traced.inputs(t*CLK_PS, ui, pad, rst)
                previous = (pad, ui, rst)
            sampled = pad
            if not rst and t == at:
                await Timer(2, unit="ps")
                assert host.oe == host.data == host.out == 0, "asynchronous release"
                traced.outputs(t*CLK_PS+2,0,0,0)
            if t in source.schedule:
                off, rx = source.schedule[t]
                await Timer(off, unit="ps")
                pad = (pad & ~16) | (rx << 4)
                dut.uio_in.value = pad
                traced.inputs(t*CLK_PS+off, ui, pad, rst)
                previous = (pad, ui, rst)
                if off < CLK_PS//2:
                    sampled = pad
            await FallingEdge(dut.clk)
            traced.length = t+1
            if int(dut.ui_in.value) != ui:
                raise AssertionError(("unexpected management activity", t))
            cur, enabled, status = host.data, host.oe, host.out
            if (cur,enabled,status) != (data,oe,out):
                traced.outputs(t*CLK_PS+CLK_PS//2,cur,enabled,status)
            data,oe,out = cur,enabled,status
            result.last, result.last_data = out,data
            if result.done is None and not out & 64:
                result.done = t
            if not oe:
                if result.released is None:
                    result.released = t
                assert abort or fault, ("unexpected release", t, out)
                assert not data and not out & 64, ("drive after abort", t)
                if t >= result.released+32:
                    break
                continue
            assert result.released is None, ("re-drive", t)
            assert oe == MASK, ("driver conflict", t, oe)
            pins = (cur & MASK) | (sampled & ~MASK)
            result.samples.append(pins)
            target.observe(t,pins)
        if abort or fault:
            assert result.released is not None
            if abort:
                assert result.released == at, (abort, result.released, at)
            if fault:
                assert result.last & 0xE0 == 0xA0
        else:
            assert result.last & 0xE0 == 0x20 and not target.active
        failure = False
        return result
    finally:
        if name or failure:
            traced.save(name or "unexpected", dict(case=case, rx_starts=source.starts,
                        abort=abort, at=at, delay=target.delay))
