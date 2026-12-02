"""
MCP9808 -- Adafruit MCP9808 high-accuracy I2C temperature breakout.

Pure-register driver; no Adafruit CircuitPython dependencies.
Datasheet: Microchip DS25095A. Breakout: Adafruit #1782.

Address: 0x18 by default. A0/A1/A2 jumpers add 1/2/4 -> 0x18..0x1F.

Registers
    0x01 CONFIG      16-bit
    0x05 T_AMBIENT   16-bit, 0.0625 C/LSB, sign in bit 12
    0x06 MANUF_ID    0x0054
    0x07 DEVICE_ID   0x0400
    0x08 RESOLUTION  8-bit, 0..3

No print() anywhere: this runs on a board whose REPL is the host link.
Errors are counted, not announced.
"""

import time
from micropython import const

_REG_CONFIG = const(0x01)
_REG_AMBIENT = const(0x05)
_REG_MANUF_ID = const(0x06)
_REG_DEVICE_ID = const(0x07)
_REG_RESOLUTION = const(0x08)

_CONFIG_SHUTDOWN = const(0x0100)

# resolution code -> (C per LSB, worst-case conversion time in ms)
_RESOLUTION = {0: (0.5, 30), 1: (0.25, 65), 2: (0.125, 130), 3: (0.0625, 250)}


class MCP9808:
    """One MCP9808 on a given I2C or SoftI2C bus."""

    def __init__(self, i2c, address=0x18, resolution=3, check=True):
        self.i2c = i2c
        self.address = address
        self.errors_ = 0
        self._last = None
        self._step, self._conv_ms = _RESOLUTION[3]
        if check:
            self.check_id()
        self.resolution(resolution)

    # ------------------------------------------------------------- registers

    def _read16(self, reg):
        buf = self.i2c.readfrom_mem(self.address, reg, 2)
        return (buf[0] << 8) | buf[1]

    def _write16(self, reg, value):
        self.i2c.writeto_mem(self.address, reg,
                             bytes(((value >> 8) & 0xFF, value & 0xFF)))

    def check_id(self):
        """Raise if the device at this address is not an MCP9808."""
        manuf = self._read16(_REG_MANUF_ID)
        dev = self._read16(_REG_DEVICE_ID) >> 8
        if manuf != 0x0054 or dev != 0x04:
            raise RuntimeError(
                "not an MCP9808 at 0x{:02x} (manuf 0x{:04x}, dev 0x{:02x})".format(
                    self.address, manuf, dev))
        return True

    # -------------------------------------------------------------- settings

    def resolution(self, code=None):
        """Get or set the resolution code (0..3). 3 = 0.0625 C, 250 ms."""
        if code is None:
            return self.i2c.readfrom_mem(self.address, _REG_RESOLUTION, 1)[0] & 0x03
        if code not in _RESOLUTION:
            raise ValueError("resolution code must be 0..3")
        self.i2c.writeto_mem(self.address, _REG_RESOLUTION, bytes((code,)))
        self._step, self._conv_ms = _RESOLUTION[code]
        return code

    def shutdown(self, state=None):
        """Get or set low-power shutdown. True = shut down, no conversions."""
        cfg = self._read16(_REG_CONFIG)
        if state is None:
            return bool(cfg & _CONFIG_SHUTDOWN)
        if state:
            cfg |= _CONFIG_SHUTDOWN
        else:
            cfg &= ~_CONFIG_SHUTDOWN
        self._write16(_REG_CONFIG, cfg)
        return bool(state)

    # --------------------------------------------------------------- reading

    @staticmethod
    def _decode(raw):
        t = (raw & 0x0FFF) / 16.0
        if raw & 0x1000:
            t -= 256.0
        return t

    def temperature(self):
        """Ambient temperature in degrees C. None on a bus error."""
        try:
            raw = self._read16(_REG_AMBIENT)
        except Exception:
            self.errors_ += 1
            return None
        self._last = self._decode(raw)
        return self._last

    def flags(self):
        """Alert flags from the ambient register: (crit, upper, lower)."""
        try:
            raw = self._read16(_REG_AMBIENT)
        except Exception:
            self.errors_ += 1
            return None
        return (bool(raw & 0x8000), bool(raw & 0x4000), bool(raw & 0x2000))

    def wait_read(self):
        """Blocking read that waits out one full conversion first."""
        time.sleep_ms(self._conv_ms)
        return self.temperature()

    def read(self):
        """Same shape as ahtx0.AHT20.read(): {"temp": C, "humidity": None}."""
        return {"temp": self.temperature(), "humidity": None}

    def state(self):
        return {"address": self.address,
                "resolution": self.resolution(),
                "last": self._last,
                "errors": self.errors_}
