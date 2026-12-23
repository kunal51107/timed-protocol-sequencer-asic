"""MicroPython host for the sequencer. Pass a configured mode-0 MSB-first SPI
object (at most 1 MHz) and initialized machine.Pin objects for CS_N and READY.
Use distinct pins for the protocol under test. The carrier supplies core clk.
"""
from time import sleep_us, ticks_diff, ticks_ms


class UncertainTransaction(OSError):
    """The command may have executed. Never replay a destructive read."""


# Fingerprints of the four fixed-length examples, not a general SPI restriction.
_SPI_IMAGES = (0x008D, 0xE36B, 0x9868, 0xBB84)


class Sequencer:
    def __init__(self, spi, select_n, ready):
        self.spi = spi
        self.select_n = select_n
        self.ready = ready
        self.select_n(1)
        self.image = None
        self.uncertain = True
        self.last_failure = None

    def frame(self, request):
        tx = request.to_bytes(4, "big")
        rx = bytearray(4)
        self.select_n(0)
        try:
            sleep_us(2)
            self.spi.write_readinto(tx, rx)
            sleep_us(2)
        finally:
            self.select_n(1)
            sleep_us(2)
        return int.from_bytes(rx, "big")

    def command(self, request):
        """One request, then one POLL to clock out its saved response."""
        op = request >> 24
        try:
            self.frame(request)
            reply = self.frame(0)
        except OSError:
            self.uncertain = True
            raise UncertainTransaction("SPI failed during %08x" % request)
        if reply >> 24:
            raise ValueError("command %08x rejected: reply %08x" % (request, reply))
        status = (reply >> 16) & 255
        data = reply & 65535
        if op in (0x10, 0x11):
            expected = 0 if op == 0x10 else ((request >> 16) & 255) + 1
            ok = status == 0x85 and data == expected
        else:
            ok = (status & 0xC0) == 0x40
            if op == 0x12:
                ok = reply == 0x00450000
            elif op == 0x13:
                ok = ok and (status & 0x30) == 0x10 and data == 0
            elif op == 0:
                ok = ok and data >> 8 in (2, 3, 4) and (data & 255) <= 3
            elif op == 0x19:
                ok = ok and (data & 255) == 128 and data < 0x8000
            elif op == 0x18:
                ok = ok and data >> 8 <= 8 and (data & 255) <= 8
            elif op == 0x21:
                ok = ok and data < 256
            elif op != 0x17:
                ok = ok and data == 0
        if not ok:
            self.uncertain = True
            raise UncertainTransaction("unexpected reply %08x to %08x" % (reply, request))
        return reply

    def load(self, path, mask, crc, timeout_ms=1000):
        with open(path, "rb") as source:
            data = source.read(257)
        if len(data) != 256 or not 0 <= mask <= 255 or not 0 <= crc <= 65535:
            raise ValueError("expected 256 payload bytes, an 8-bit mask and a 16-bit CRC")
        self.image = None
        self.uncertain = True
        start = ticks_ms()
        while not self.ready():
            if ticks_diff(ticks_ms(), start) >= timeout_ms:
                raise OSError("host READY timed out")
            sleep_us(10)
        self.command(0x10000000 | (mask << 16))
        for address in range(128):
            word = data[2*address] << 8 | data[2*address+1]
            self.command(0x11000000 | address << 16 | word)
        self.command(0x12000000 | crc)
        if self.command(0) != 0x00450203 or self.command(0x19000000) != 0x00450080:
            raise UncertainTransaction("load state mismatch, reload from BEGIN")
        self.image = (mask, crc)
        self.uncertain = False

    def _known(self):
        if self.uncertain or self.image is None:
            raise UncertainTransaction("reload or explicitly discard the interrupted transfer")

    def counts(self):
        data = self.command(0x18000000)
        return (data >> 8) & 255, data & 255

    def snapshot(self):
        """Sequential observations. A running engine may advance between frames."""
        diag = self.command(0x17000000)
        progress = self.command(0x19000000)
        return {"error": diag & 255, "detail": (diag >> 8) & 255,
                "pc": (progress >> 8) & 127, "accepted": progress & 255,
                "counts": self.counts()}

    def run(self, tx=b""):
        self._known()
        if len(tx) > 8 or any(not 0 <= b <= 255 for b in tx):
            raise ValueError("expected up to eight bytes")
        spi = self.image[0] == 0 and self.image[1] in _SPI_IMAGES
        if spi and len(tx) != 8:
            raise ValueError("the bundled SPI images require exactly eight bytes")
        if self.command(0) != 0x00450203 or self.counts() != (0, 0):
            raise OSError("need READY, CFG=03, no errors and empty queues")
        try:
            for byte in tx:
                self.command(0x20000000 | byte)
            if self.counts() != (len(tx), 0):
                raise UncertainTransaction("prefill mismatch")
            self.command(0x13000000)
            self.command(0)  # A short image can already be back in READY.
        except (ValueError, OSError):
            self.uncertain = True
            raise

    def stop(self):
        self.command(0x14000000)

    def read_rx(self):
        self._known()
        try:
            value = self.command(0x21000000) & 255
            self.command(0)  # Catch reset after STATUS but before the last data bit.
            return value
        except (OSError, ValueError):
            self.uncertain = True
            raise

    def recover(self, discard=False):
        """Record evidence before STOP. Leave both queues intact by default."""
        was_uncertain = self.uncertain
        self.uncertain = True
        self.last_failure = self.snapshot()
        self.stop()
        if discard:
            self.command(0x22000000)
            self.command(0x16000000)
            if self.counts() != (0, 0) or self.command(0) != 0x00450203:
                raise UncertainTransaction("recovery failed, reload")
            self.uncertain = self.image is None
        else:
            self.uncertain = was_uncertain
        return self.last_failure

    def wait_done(self, timeout_ms=100):
        """Finite images only. A failed transaction leaves a diagnostic snapshot."""
        self._known()
        start = ticks_ms()
        while True:
            reply = self.command(0)
            mode = (reply >> 8) & 255
            if mode == 4 or reply & 0x200000:
                self.recover()
                raise OSError("sequencer fault, inspect last_failure")
            if mode == 2:
                return
            if ticks_diff(ticks_ms(), start) >= timeout_ms:
                self.recover()
                raise OSError("sequencer timed out, inspect last_failure")
            sleep_us(10)

    def spi_burst(self, tx, timeout_ms=100):
        self._known()
        if self.image[0] or self.image[1] not in _SPI_IMAGES:
            raise ValueError("load a bundled SPI example first")
        self.run(tx)
        self.wait_done(timeout_ms)
        return self._read_eight()

    def _read_eight(self):
        if self.counts() != (0, 8):
            self.recover()
            raise OSError("expected eight fresh RX bytes")
        data = bytes(self.read_rx() for _ in range(8))
        if self.counts() != (0, 0):
            self.recover()
            raise UncertainTransaction("unexpected residual data")
        return data
