"""Minimal stub of MicroPython's machine module for host-side testing."""
class Pin:
    OUT = 1
    def __init__(self, n, mode=None, value=None): self.n=n; self.v=value
    def __call__(self, v=None):
        if v is None: return self.v
        self.v=v
    ## 9 Dec 2026: what DRV8833 / DumbBeacon / the PIO shim call
    IN = 0
    def value(self, v=None): return self(v)
    def on(self): self.v = 1
    def off(self): self.v = 0
    def init(self, *a, **k): pass

class I2C:
    def __init__(self, *a, **k): self.buttons = 0xFFFF  # active low: no press
    def writeto(self, addr, data): pass
    def readfrom(self, addr, n): return bytes([self.buttons & 0xFF, self.buttons >> 8])
    def readfrom_into(self, addr, buf):
        buf[0] = self.buttons & 0xFF; buf[1] = (self.buttons >> 8) & 0xFF

class SPI:
    def __init__(self, *a, **k): self.writes = 0
    def write(self, buf): self.writes += 1

class Timer:
    PERIODIC = 1
    instances = []
    def __init__(self, id=-1): self.cb=None; self.alive=True; Timer.instances.append(self)
    def init(self, period=None, mode=None, callback=None): self.cb=callback; self.period=period
    def deinit(self): self.alive=False; self.cb=None

class PWM:
    """PWM stub: records frequency and the last duty written. 9 Dec 2026."""
    def __init__(self, pin, freq=None, duty_u16=None):
        self.pin = pin; self.freq_ = freq or 0; self.duty = duty_u16 or 0
    def freq(self, hz=None):
        if hz is None: return self.freq_
        self.freq_ = hz
    def duty_u16(self, v=None):
        if v is None: return self.duty
        self.duty = int(v)
    def deinit(self): self.duty = 0

def unique_id(): return b"\xe6\x61\x38\x52\x83\x1a\x2b\x2c"

class ADC:
    def __init__(self, pin): self.pin = pin
    def read_u16(self): return 0
