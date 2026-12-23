"""Firmware replacement through the real MicroPython loader on one core."""
import pytest

from tools.onewire import read_rom
from tools.sim import Mode, Simulator
from driver_wire import Wire, example
from rom_peer import ROM, RomPeer


def test_runtime_reload(tmp_path):
    w = Wire(tmp_path / "image.bin")
    core = w.s
    uart = []
    w.peer = lambda oe, data: uart.append((oe, data)) or 255
    w.load(example("tx"))
    w.driver.run(b"\x55")
    w.wait(100)
    start = uart.index((1, 0))
    # Alternating bits expose every boundary, including the stop transition.
    for i, width in enumerate([208, 208, 209] * 3):
        assert uart[start:start+width] == [(1, i % 2)] * width
        start += width
    assert uart[start:start+208] == [(1, 1)] * 208
    w.driver.stop()
    assert core.p_oe == 0
    w.peer = RomPeer()
    im = example("onewire")
    w.load(im)
    assert read_rom(w.driver) == ROM
    w.peer.check()
    assert w.s is core and core.mode == Mode.READY and core.p_oe == 0
    assert core.errors == 0 and not core.rx.count
    ops = [frame >> 24 for frame in w.frames if frame]
    assert ops.count(0x10) == ops.count(0x12) == ops.count(0x13) == 2
    assert ops.count(0x11) == 256 and ops.count(0x21) == 8
    print("UART 55 -> ROM", ROM.hex(), "frames", len(w.frames),
          "clocks", core.cycle, "reset", w.peer.widths[0], "slots", len(w.peer.starts))


@pytest.mark.parametrize("presence,response,rise", [
    ((15, 60), 3, 0), ((60, 240), 12, 72), ((35, 100), 8, 120)
])
def test_slot_margins(presence, response, rise):
    peer = RomPeer(presence=presence, response_us=response, rise_ticks=rise)
    s = Simulator()
    for _ in range(3):
        s.tick()
    s.load(example("onewire"))
    s.command(0x13)
    for i in range(150000):
        s.tick(pullups=peer(s.p_oe, s.p_data))
        if not s.busy:
            break
    assert i + 1 == 145269 and s.mode == Mode.READY
    assert not s.p_oe and not s.errors
    peer.check()
    assert bytes(s.command(0x21) & 255 for _ in range(8)) == ROM


@pytest.mark.parametrize("scenario,detail", [("absent", 3), ("low", 4), ("held", 4)])
def test_bus_faults(tmp_path, scenario, detail):
    w = Wire(tmp_path / "image.bin")
    w.load(example("onewire"))
    w.peer = {"absent": RomPeer(presence=None), "low": lambda oe, data: 254,
              "held": RomPeer(presence=(40, 800))}[scenario]
    with pytest.raises(OSError, match="fault"):
        read_rom(w.driver)
    assert w.driver.last_failure["detail"] == detail and not w.s.p_oe
    assert w.s.rx.count == 0


def test_data_crc(tmp_path):
    w = Wire(tmp_path / "image.bin")
    w.load(example("onewire"))
    w.peer = RomPeer(ROM[:-1] + b"\xa0")
    with pytest.raises(ValueError, match="CRC"):
        read_rom(w.driver)
    w.peer.check()
