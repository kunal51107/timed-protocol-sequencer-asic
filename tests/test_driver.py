"""Exercise the unchanged MicroPython entry points through the host pins."""
import pytest

from tools.asm import assemble
from tools.sim import Mode
from driver_wire import Wire, example

ECHO = assemble("PULL\nT2R\nPUSH\nHALT")


@pytest.fixture
def w(tmp_path):
    return Wire(tmp_path / "program.bin")


@pytest.mark.parametrize("request_word", [
    0x10000000, 0x11200000, 0x12000000 | ECHO.crc, 0x19000000,
])
def test_reset_in_load(w, request_word):
    w.inject(request_word)
    with pytest.raises(w.module.UncertainTransaction):
        w.load(ECHO)
    assert not w.s.valid and w.driver.image is None
    with pytest.raises(OSError):
        w.driver.run(b"A")


@pytest.mark.parametrize("op", [0x200000A5, 0x13000000])
def test_reset_before_run_reply(w, op):
    w.load(ECHO)
    w.inject(op)
    with pytest.raises(OSError):
        w.driver.run(b"\xa5")
    assert w.driver.uncertain and not w.s.valid


@pytest.mark.parametrize("fault", ["reset", "lost", "late", "zero"])
def test_read_is_never_retried(w, fault):
    w.load(ECHO)
    w.driver.run(b"\xa5")
    w.inject(0x21000000, fault)
    with pytest.raises(w.module.UncertainTransaction):
        w.driver.read_rx()
    with pytest.raises(OSError):
        w.driver.read_rx()
    assert w.frames.count(0x21000000) == 1 and w.cs == 1


def test_bad_load_then_reuse(w):
    w.path.write_bytes(b"too short")
    with pytest.raises(ValueError):
        w.driver.load(str(w.path), 0, 0)
    assert not w.frames
    with pytest.raises(ValueError, match="05a5"):
        w.load(ECHO, flip=1)
    assert w.s.poison
    w.load(ECHO)
    for byte in (0, 165):
        w.driver.run(bytes([byte]))
        assert w.driver.read_rx() == byte
    assert w.s.mode == Mode.READY


def test_spi_contract_and_drain(w):
    w.load(example("spi0"))
    d = w.driver
    for count in (0, 1, 7, 9):
        with pytest.raises(ValueError):
            d.run(bytes(count))
    assert d.counts() == (0, 0)
    d.run(bytes(8))
    d.wait_done()
    d.stop()
    with pytest.raises(OSError):
        d.run(bytes(8))
    assert d.counts() == (0, 8)
    assert d.recover(discard=True)["counts"] == (0, 8)
    assert d.spi_burst(bytes(8)) == bytes([255] * 8)
    assert d.counts() == (0, 0)


def test_partial_write_and_full_queue(w):
    w.load(example("spi1"))
    d = w.driver
    w.inject(0x20000002, "lost")
    with pytest.raises(OSError):
        d.run(bytes(range(8)))
    assert d.counts() == (3, 0)
    with pytest.raises(OSError):
        d.run(bytes(8))
    assert d.recover(discard=True)["counts"] == (3, 0)
    for i in range(8):
        d.command(0x20000000 | i)
    with pytest.raises(OSError):
        d.run(bytes(8))
    assert d.counts() == (8, 0)


def test_timeout_captures_pc_before_stop(w):
    w.load(assemble("LO P0\nHIGH I0"))
    w.driver.run()
    with pytest.raises(OSError, match="timed out"):
        w.driver.wait_done(1)
    assert w.driver.last_failure["pc"] == 1
    assert w.s.mode == Mode.READY and w.s.pc == 0 and not w.s.p_oe


def test_fault_evidence_survives_stop(w):
    w.load(example("fast"))
    w.driver.run(b"\xa4\x37\xa5")
    with pytest.raises(OSError, match="fault"):
        w.driver.wait_done()
    assert w.driver.last_failure == dict(pc=27, detail=2, error=128, counts=(2, 0), accepted=128)
    w.driver.recover(discard=True)
    assert not w.s.errors and w.driver.counts() == (0, 0)


def test_ready_deadline_and_reset_while_running(w):
    w.path.write_bytes(ECHO.payload)
    w.s.set_reset(ena=False)
    with pytest.raises(OSError, match="READY timed out"):
        w.driver.load(str(w.path), 0, ECHO.crc, timeout_ms=1)
    w.s.set_reset()
    w.load(example("tx"))
    w.driver.run(b"A")
    assert w.s.busy and w.s.p_oe == 1
    w.reset()
    w.wait(3)
    assert not w.s.p_oe
    with pytest.raises(OSError):
        w.driver.wait_done()
