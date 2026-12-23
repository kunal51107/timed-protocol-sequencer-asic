"""Read the ID of one externally powered 1-Wire device using onewire.asm."""


def crc8(data):
    crc = 0
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8C if crc & 1 else 0)
    return crc


def read_rom(chip, timeout_ms=100):
    """Caller loads onewire.bin first. Connect exactly one device on P0."""
    if chip.image != (1, 0xEFCE):
        raise ValueError("load the Read ROM image first")
    chip.run()
    chip.wait_done(timeout_ms)
    data = chip._read_eight()
    if not any(data) or crc8(data[:7]) != data[7]:
        raise ValueError("invalid ROM or 1-Wire CRC")
    return data
