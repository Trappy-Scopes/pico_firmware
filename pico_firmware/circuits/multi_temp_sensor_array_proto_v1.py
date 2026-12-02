"""
multi_temp_sensor_array_proto_v1
================================

Three Adafruit AHT20 temperature/humidity boards on three separate buses, plus
one Adafruit MCP9808 sharing bus 0 with AHT20 #1.

    Sensor      Bus                      SDA              SCL
    tandh_1     I2C0 (hardware)          GP4,  pin 6      GP5,  pin 7
    tandh_2     I2C1 (hardware)          GP2,  pin 4      GP3,  pin 5
    tandh_3     SoftI2C (bit-banged)     GP6,  pin 9      GP7,  pin 10
    temp_mcp    I2C0, shared with tandh_1 (0x18)

Why SoftI2C for the third: GP6/GP7 are the *other* I2C1 pin pair, and I2C1 is
already taken by GP2/GP3. Two hardware blocks, three buses -> the third is
bit-banged, at 100 kHz. The hardware buses run at 400 kHz.

Addresses: AHT20 is fixed at 0x38 with no address pins, which is why each one
needs its own bus. MCP9808 defaults to 0x18, so it coexists with tandh_1.

Conventions
-----------
* main.py execfile()s this on EVERY host connect, so it is idempotent and
  retires the previous build before constructing a new one. The retire guard
  captures the old object BEFORE the name is rebound.
* No print() on any path -- a stray print desyncs the raw-REPL host link.
* Devices are bound to module-level names so Handshake.obj_list() sees them:
  tandh_1, tandh_2, tandh_3, temp_mcp, sensorset. No custom __repr__ on any of
  them, since obj_list() matches on "object" in str(value).
"""

from machine import Pin, I2C, SoftI2C
import time
import gc

from pico_firmware.sensors.tandh.ahtx0 import AHT20
from pico_firmware.sensors.mcp9808 import MCP9808

CID = "multi_temp_sensor_array_proto_v1"

pins = {"i2c0": {"sda": 4, "scl": 5},     # physical pins 6, 7
        "i2c1": {"sda": 2, "scl": 3},     # physical pins 4, 5
        "soft": {"sda": 6, "scl": 7}}     # physical pins 9, 10

HW_FREQ = 400_000
SOFT_FREQ = 100_000
MCP_ADDRESS = 0x18


class SensorArray:
    """Thin collection over the four sensors: read-all, scan, error counts."""

    def __init__(self, members, buses):
        # members: list of (name, object); buses: {label: bus}
        self.members_ = members
        self.buses_ = buses
        self.errors_ = 0

    def names(self):
        return [n for (n, _o) in self.members_]

    def read_all(self):
        """{name: {"temp": C, "humidity": pct or None}}. Values None on failure."""
        out = {}
        for name, obj in self.members_:
            try:
                out[name] = obj.read()
            except Exception:
                self.errors_ += 1
                out[name] = {"temp": None, "humidity": None}
        return out

    def get(self, name):
        """The sensor object by name, or None if it never built."""
        for n, o in self.members_:
            if n == name:
                return o
        return None

    def read(self, name):
        """One sensor by name: {"temp": C, "humidity": pct or None}.

        Same dict on failure or a missing sensor, with None values, so the
        host never has to branch on shape -- only on content.
        """
        obj = self.get(name)
        if obj is None:
            return {"temp": None, "humidity": None}
        try:
            return obj.read()
        except Exception:
            self.errors_ += 1
            return {"temp": None, "humidity": None}

    def temp(self, name):
        """Just the temperature of one sensor. None on failure."""
        return self.read(name)["temp"]

    def temperatures(self):
        """{name: temp_C} -- the common case, and cheaper over the serial link."""
        return {n: v["temp"] for n, v in self.read_all().items()}

    def delta(self, a="tandh_1", b="temp_mcp"):
        """Difference between two members. None if either read failed."""
        r = self.read_all()
        ta = r.get(a, {}).get("temp")
        tb = r.get(b, {}).get("temp")
        if ta is None or tb is None:
            return None
        return ta - tb

    def scan(self):
        """Addresses present on each bus -- first thing to run when one is silent."""
        found = {}
        for label, bus in self.buses_.items():
            try:
                found[label] = bus.scan()
            except Exception:
                found[label] = None
        return found

    def bus_health(self):
        """Classify each bus instead of handing back a wall of addresses.

        A scan that returns the whole address space (0x08..0x77) does not
        mean 112 devices -- it means SDA is stuck low, so every address
        appears to ACK. That is the most misleading symptom on I2C and the
        one worth naming outright.
        """
        out = {}
        for label, bus in self.buses_.items():
            try:
                found = bus.scan()
            except Exception as e:
                out[label] = ("bus error", repr(e))
                continue
            if len(found) > 20:
                out[label] = ("SDA STUCK LOW", "{} addrs -- not devices".format(len(found)))
            elif not found:
                out[label] = ("silent", "no ACK: check power, wiring, SDA/SCL order")
            else:
                out[label] = ("ok", [hex(a) for a in found])
        return out

    def state(self):
        return {"cid": CID,
                "members": self.names(),
                "errors": self.errors_,
                "build": build_errors}

    def retire(self):
        """Nothing is armed in this circuit; present so the guard stays uniform."""
        return True


### Retire the previous build. Capture BEFORE rebinding, or _previous is None
### and nothing is disarmed.
try:
    _previous = sensorset
except NameError:
    _previous = None

if _previous is not None:
    try:
        _previous.retire()
    except Exception:
        pass

sensorset = None
tandh_1 = None
tandh_2 = None
tandh_3 = None
temp_mcp = None
gc.collect()

### Buses
i2c0 = I2C(0, sda=Pin(pins["i2c0"]["sda"]), scl=Pin(pins["i2c0"]["scl"]), freq=HW_FREQ)
i2c1 = I2C(1, sda=Pin(pins["i2c1"]["sda"]), scl=Pin(pins["i2c1"]["scl"]), freq=HW_FREQ)
i2c_soft = SoftI2C(sda=Pin(pins["soft"]["sda"]), scl=Pin(pins["soft"]["scl"]),
                   freq=SOFT_FREQ)

# AHT20 wants 20 ms after power-up before it answers; ahtx0 sleeps 20 ms itself.
time.sleep_ms(40)

### Devices. A missing sensor must not take the whole circuit down -- the board
### still has to come up and talk to the host so the buses can be scanned.
build_errors = {}


def _build(name, fn):
    try:
        return fn()
    except Exception as e:
        build_errors[name] = repr(e)
        return None


tandh_1 = _build("tandh_1", lambda: AHT20(i2c0))
tandh_2 = _build("tandh_2", lambda: AHT20(i2c1))
tandh_3 = _build("tandh_3", lambda: AHT20(i2c_soft))
temp_mcp = _build("temp_mcp", lambda: MCP9808(i2c0, address=MCP_ADDRESS, resolution=3))

_members = [(n, o) for (n, o) in (("tandh_1", tandh_1),
                                  ("tandh_2", tandh_2),
                                  ("tandh_3", tandh_3),
                                  ("temp_mcp", temp_mcp)) if o is not None]

sensorset = SensorArray(_members, {"i2c0": i2c0, "i2c1": i2c1, "soft": i2c_soft})

del _members, _previous, _build
gc.collect()
