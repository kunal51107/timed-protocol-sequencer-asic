"""MicroPython SPI adapter. Every clock edge passes through Simulator.tick."""
import importlib.util
import time
from pathlib import Path
from unittest.mock import patch

from tools.asm import assemble
from tools.sim import Simulator

ROOT = Path(__file__).resolve().parents[1]


def example(name):
    return assemble((ROOT / "examples" / (name + ".asm")).read_text())


class Wire:
    def __init__(self, path):
        self.path = path
        self.s = Simulator()
        self.cs = 1
        self.frames = []
        self.peer = self.fault = None
        self.fail_at = None
        self.wait(2)
        spec = importlib.util.spec_from_file_location("loader", ROOT / "tools/rp2350_loader.py")
        self.module = importlib.util.module_from_spec(spec)
        with patch.multiple(time, create=True, sleep_us=self.wait, ticks_ms=lambda: self.s.cycle // 24000,
                            ticks_diff=lambda a, b: a - b):
            spec.loader.exec_module(self.module)
        self.driver = self.module.Sequencer(self, self.select, lambda: self.s.ready)

    def tick(self, ui):
        released = 255 if self.peer is None else self.peer(self.s.p_oe, self.s.p_data)
        self.s.tick(ui_in=ui, pullups=released)

    def wait(self, us):
        for _ in range(24 * us):
            self.tick(self.cs << 4)

    def inject(self, request, fault="reset"):
        self.fail_at, self.fault = request, fault

    def reset(self):
        self.s.set_reset(rst_n=False)
        self.s.set_reset()

    def select(self, value):
        if not value and self.frames and self.frames[-1] == self.fail_at and self.fault == "reset":
            self.fail_at = None
            self.reset()
            self.wait(2)
        self.cs = value

    def write_readinto(self, tx, rx):
        assert not self.cs and len(tx) == len(rx) == 4
        fault = None
        if self.frames and self.frames[-1] == self.fail_at:
            fault, self.fail_at = self.fault, None
        self.frames.append(int.from_bytes(tx, "big"))
        if fault == "lost":
            raise OSError("reply dropped")
        reply = 0
        for bit in reversed(range(32)):
            if fault == "late" and bit == 8:
                self.reset()
            mosi = ((self.frames[-1] >> bit) & 1) << 6
            for _ in range(12):
                self.tick(mosi)
            reply = (reply << 1) | (self.s.uo_out >> 4 & 1)
            for _ in range(12):
                self.tick(mosi | 32)
        rx[:] = (0 if fault == "zero" else reply).to_bytes(4, "big")

    def load(self, image, flip=0):
        self.path.write_bytes(image.payload)
        self.driver.load(str(self.path), image.od, image.crc ^ flip)
