"""Pin-only single-drop target. No access to host traffic or sequencer state."""

# Synthetic DS18B20 family code, serial number and independently fixed CRC byte.
ROM = bytes.fromhex("28 5a 01 80 7f 00 42 a1")


class RomPeer:
    def __init__(self, rom=ROM, presence=(30, 120), response_us=5, rise_ticks=0):
        assert len(rom) == 8
        self.rom = rom
        self.presence = presence
        self.response = 24 * response_us
        self.rise = rise_ticks
        self.now = 0
        self.low = self.reset_end = None
        self.last_release = -100000
        self.starts = []
        self.widths = []
        self.command = 0

    def __call__(self, oe, data):
        # Only P0 may drive, and only low. Resolve target drive by wired AND.
        assert oe in (0, 1) and not (oe & data)
        self.now += 1
        if oe and self.low is None:
            self.low = self.now
            if self.reset_end is not None:
                assert self.now - self.reset_end >= 480 * 24
                if self.starts:
                    assert self.now - self.starts[-1] == 70 * 24
                self.starts.append(self.now)
                assert len(self.starts) <= 72
        if not oe and self.low is not None:
            width = self.now - self.low
            self.low = None
            self.last_release = self.now
            self.widths.append(width)
            if self.reset_end is None:
                assert width == 500 * 24
                self.reset_end = self.now
            elif len(self.starts) <= 8:
                assert width in (6 * 24, 63 * 24)
                self.command |= (width < 15 * 24) << (len(self.starts) - 1)
                if len(self.starts) == 8:
                    assert self.command == 0x33
            else:
                assert width == 3 * 24
        pull_low = self.now - self.last_release < self.rise
        if self.reset_end is not None and not self.starts and self.presence:
            start, duration = self.presence
            pull_low |= 24 * start <= self.now - self.reset_end < 24 * (start + duration)
        if len(self.starts) > 8:
            bit = len(self.starts) - 9
            age = self.now - self.starts[-1]
            value = self.rom[bit // 8] >> (bit % 8) & 1
            pull_low |= not value and self.response <= age < 45 * 24
        return 254 if pull_low else 255

    def check(self):
        assert self.command == 0x33 and len(self.starts) == 72
        assert len(self.widths) == 73 and self.low is None
        assert self.now - self.starts[-1] >= 60 * 24
