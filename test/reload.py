"""Two different wire protocols on P0 in one uninterrupted simulation."""
from pathlib import Path
import sys

import cocotb
from host import Board

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from tools.asm import assemble
from rom_peer import ROM, RomPeer


@cocotb.test()
async def uart_to_read_rom(dut):
    board = Board(dut)
    await board.reset()
    await board.load(assemble((ROOT / "examples/tx.asm").read_text()), [0x55])
    for _ in range(220):
        if board.oe == 1 and board.data == 0:
            break
        await board.tick()
    else:
        raise AssertionError("missing UART start")
    for i, width in enumerate([208, 208, 209] * 3 + [208]):
        for _ in range(width):
            assert board.oe == 1 and board.data == i % 2
            await board.tick()
    await board.check_run()
    await board.frame(0x14000000)
    assert (await board.frame(0)) == 0x00450000
    assert board.oe == 0

    # Do not reset the core, reload the instruction store over its own host pins.
    image = assemble((ROOT / "examples/onewire.asm").read_text())
    assert (image.od, image.used, image.crc) == (1, 52, 0xEFCE)
    await board.load(image)
    peer = RomPeer(presence=(60, 240), response_us=12, rise_ticks=72)
    for _ in range(150000):
        await board.tick(peer(board.oe, board.data))
        if not board.out & 64:
            break
    else:
        raise AssertionError("Read ROM timed out")
    peer.check()
    assert board.oe == 0
    await board.check_run()
    await board.frame(0x18000000)
    assert (await board.frame(0)) == 0x00490008
    assert await board.receive(8) == ROM
    assert board.out == 0x20
    dut._log.info("Same core, UART 55 then Read ROM %s, %d slots", ROM.hex(), len(peer.starts))
