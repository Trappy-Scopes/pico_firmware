"""
Host-side test for circuits/multi_temp_sensor_array_proto_v1.py.

The circuit is execfile()'d by main.py on every connect, so what matters is
that it builds, reads, survives a re-exec, and degrades rather than dies when
a sensor is absent. None of that needs a board.

Simulates the I2C traffic of three AHT20s and one MCP9808. Run:

    python3 tests/test_multi_temp_array.py
"""

import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
FW = os.path.dirname(HERE)
CIRCUIT = os.path.join(FW, "pico_firmware", "circuits",
                       "multi_temp_sensor_array_proto_v1.py")

AHT_ADDR = 0x38
MCP_ADDR = 0x18


# --------------------------------------------------------------- device sims

class FakeAHT20:
    """Answers the ahtx0 command set. temp/humidity are settable."""

    def __init__(self, temp=21.5, humidity=47.0, calibrated=True):
        self.temp = temp
        self.humidity = humidity
        self.calibrated = calibrated
        self.resets = 0
        self.triggers = 0

    def writeto(self, data):
        if data[0] == 0xBA:
            self.resets += 1
        elif data[0] in (0xBE, 0xE1):
            pass                      # initialize
        elif data[0] == 0xAC:
            self.triggers += 1

    def readfrom_into(self, buf):
        raw_t = int(round((self.temp + 50) * 0x100000 / 200.0))
        raw_h = int(round(self.humidity * 0x100000 / 100.0))
        status = 0x08 if self.calibrated else 0x00     # calibrated, not busy
        buf[0] = status
        buf[1] = (raw_h >> 12) & 0xFF
        buf[2] = (raw_h >> 4) & 0xFF
        buf[3] = ((raw_h & 0x0F) << 4) | ((raw_t >> 16) & 0x0F)
        buf[4] = (raw_t >> 8) & 0xFF
        buf[5] = raw_t & 0xFF


class FakeMCP9808:
    def __init__(self, temp=21.0):
        self.temp = temp
        self.resolution = 3
        self.config = 0x0000

    def readfrom_mem(self, reg, n):
        if reg == 0x05:
            raw = int(round(self.temp / 0.0625)) & 0x1FFF
            if self.temp < 0:
                raw = (int(round((self.temp + 256) / 0.0625)) & 0x0FFF) | 0x1000
            return bytes(((raw >> 8) & 0xFF, raw & 0xFF))
        if reg == 0x06:
            return b"\x00\x54"
        if reg == 0x07:
            return b"\x04\x00"
        if reg == 0x08:
            return bytes((self.resolution,))
        if reg == 0x01:
            return bytes(((self.config >> 8) & 0xFF, self.config & 0xFF))
        raise OSError(5)

    def writeto_mem(self, reg, data):
        if reg == 0x08:
            self.resolution = data[0] & 0x03
        elif reg == 0x01:
            self.config = (data[0] << 8) | data[1]


class FakeBus:
    def __init__(self, devices, label):
        self.devices = devices          # {address: sim}
        self.label = label

    def _dev(self, addr):
        if addr not in self.devices:
            raise OSError(5)            # ENODEV, what a real bus raises
        return self.devices[addr]

    def scan(self):
        return sorted(self.devices)

    def writeto(self, addr, data):
        self._dev(addr).writeto(data)

    def readfrom_into(self, addr, buf):
        self._dev(addr).readfrom_into(buf)

    def readfrom_mem(self, addr, reg, n):
        return self._dev(addr).readfrom_mem(reg, n)

    def writeto_mem(self, addr, reg, data):
        self._dev(addr).writeto_mem(reg, data)


# --------------------------------------------------------- micropython shims

def install_shims(buses):
    """buses: {(sda, scl): FakeBus} plus key 0 and 1 for the hardware blocks."""
    machine = types.ModuleType("machine")

    class Pin:
        OUT, IN = 1, 0

        def __init__(self, n, mode=None):
            self.n = n

    def _hw_i2c(block, sda=None, scl=None, freq=None):
        return buses[block]

    class I2C:
        def __new__(cls, block, sda=None, scl=None, freq=None):
            return buses[block]

    class SoftI2C:
        def __new__(cls, sda=None, scl=None, freq=None):
            return buses[("soft", sda.n, scl.n)]

    machine.Pin = Pin
    machine.I2C = I2C
    machine.SoftI2C = SoftI2C
    sys.modules["machine"] = machine

    utime = types.ModuleType("utime")
    utime.sleep_ms = lambda ms: None
    sys.modules["utime"] = utime

    mp = types.ModuleType("micropython")
    mp.const = lambda x: x
    sys.modules["micropython"] = mp

    t = types.ModuleType("time")
    t.sleep_ms = lambda ms: None
    t.sleep = lambda s: None
    sys.modules["time"] = t


def run_circuit(ns=None):
    """execfile() the circuit the way main.py does, into a namespace."""
    if ns is None:
        ns = {}
    with open(CIRCUIT) as f:
        src = f.read()
    exec(compile(src, CIRCUIT, "exec"), ns)
    return ns


# ------------------------------------------------------------------- asserts

FAILS = []


def check(label, cond, detail=""):
    if cond:
        print("  ok    {}".format(label))
    else:
        print("  FAIL  {} {}".format(label, detail))
        FAILS.append(label)


def approx(a, b, tol=0.2):
    return a is not None and abs(a - b) <= tol


def main():
    sys.path.insert(0, FW)

    aht1 = FakeAHT20(temp=21.5, humidity=47.0)
    aht2 = FakeAHT20(temp=23.25, humidity=51.5)
    aht3 = FakeAHT20(temp=19.0, humidity=60.0)
    mcp = FakeMCP9808(temp=21.0625)

    buses = {
        0: FakeBus({AHT_ADDR: aht1, MCP_ADDR: mcp}, "i2c0"),
        1: FakeBus({AHT_ADDR: aht2}, "i2c1"),
        ("soft", 6, 7): FakeBus({AHT_ADDR: aht3}, "soft"),
    }
    install_shims(buses)

    print("\n[1] build")
    ns = run_circuit()
    check("all four sensors built", not ns["build_errors"], ns["build_errors"])
    check("names exposed for obj_list",
          all(k in ns for k in ("tandh_1", "tandh_2", "tandh_3",
                                "temp_mcp", "sensorset")))
    for name in ("tandh_1", "tandh_2", "tandh_3", "temp_mcp", "sensorset"):
        check("{} visible to Handshake.obj_list".format(name),
              "object" in str(ns[name]), repr(ns[name])[:60])

    print("\n[2] bus topology")
    scan = ns["sensorset"].scan()
    check("i2c0 holds 0x38 and 0x18", scan["i2c0"] == [0x18, 0x38], scan["i2c0"])
    check("i2c1 holds 0x38 only", scan["i2c1"] == [0x38], scan["i2c1"])
    check("soft bus holds 0x38 only", scan["soft"] == [0x38], scan["soft"])

    print("\n[3] reads")
    r = ns["sensorset"].read_all()
    check("tandh_1 temp", approx(r["tandh_1"]["temp"], 21.5), r["tandh_1"])
    check("tandh_2 temp", approx(r["tandh_2"]["temp"], 23.25), r["tandh_2"])
    check("tandh_3 temp", approx(r["tandh_3"]["temp"], 19.0), r["tandh_3"])
    check("tandh_1 humidity", approx(r["tandh_1"]["humidity"], 47.0), r["tandh_1"])
    check("temp_mcp temp", approx(r["temp_mcp"]["temp"], 21.0625, 0.01), r["temp_mcp"])
    check("temp_mcp humidity is None", r["temp_mcp"]["humidity"] is None)
    check("temperatures() shape",
          set(ns["sensorset"].temperatures()) ==
          {"tandh_1", "tandh_2", "tandh_3", "temp_mcp"})
    check("read('tandh_2') single", approx(ns["sensorset"].read("tandh_2")["temp"], 23.25))
    check("temp('temp_mcp') single", approx(ns["sensorset"].temp("temp_mcp"), 21.0625, 0.01))
    check("get('tandh_1') is the object", ns["sensorset"].get("tandh_1") is ns["tandh_1"])
    check("read of unknown name is None-shaped",
          ns["sensorset"].read("nope") == {"temp": None, "humidity": None})
    d = ns["sensorset"].delta()
    check("delta tandh_1 - temp_mcp", approx(d, 21.5 - 21.0625, 0.05), d)

    print("\n[3b] bus_health names the misleading faults")
    h = ns["sensorset"].bus_health()
    check("healthy bus reads ok", h["i2c0"][0] == "ok", h["i2c0"])

    class StuckLow:
        def scan(self): return list(range(0x08, 0x78))
    class Silent:
        def scan(self): return []
    saved = dict(ns["sensorset"].buses_)
    ns["sensorset"].buses_["soft"] = StuckLow()
    check("all-ACK named as stuck SDA",
          ns["sensorset"].bus_health()["soft"][0] == "SDA STUCK LOW",
          ns["sensorset"].bus_health()["soft"])
    ns["sensorset"].buses_["soft"] = Silent()
    check("empty scan named as silent",
          ns["sensorset"].bus_health()["soft"][0] == "silent")
    ns["sensorset"].buses_.update(saved)

    print("\n[4] MCP9808 sign and resolution")
    mcp.temp = -12.5
    check("negative temperature decodes",
          approx(ns["temp_mcp"].temperature(), -12.5, 0.01),
          ns["temp_mcp"].temperature())
    mcp.temp = 0.0
    check("zero decodes", approx(ns["temp_mcp"].temperature(), 0.0, 0.01))
    mcp.temp = 125.0
    check("top of range decodes", approx(ns["temp_mcp"].temperature(), 125.0, 0.01))
    mcp.temp = 21.0
    check("resolution set to 3 at build", ns["temp_mcp"].resolution() == 3)
    check("shutdown toggles", ns["temp_mcp"].shutdown(True) is True
          and ns["temp_mcp"].shutdown() is True)
    ns["temp_mcp"].shutdown(False)

    print("\n[5] re-exec (main.py runs on every connect)")
    first = ns["sensorset"]
    ns = run_circuit(ns)
    check("sensorset rebuilt", ns["sensorset"] is not first)
    check("re-exec clean", not ns["build_errors"], ns["build_errors"])
    r2 = ns["sensorset"].read_all()
    check("reads still good after re-exec", approx(r2["tandh_2"]["temp"], 23.25))

    print("\n[6] missing sensor degrades, does not kill the circuit")
    buses[("soft", 6, 7)] = FakeBus({}, "soft")      # unplug tandh_3
    ns = run_circuit(ns)
    check("tandh_3 reported in build_errors", "tandh_3" in ns["build_errors"],
          ns["build_errors"])
    check("tandh_3 is None", ns["tandh_3"] is None)
    check("other three still built",
          set(ns["sensorset"].names()) == {"tandh_1", "tandh_2", "temp_mcp"},
          ns["sensorset"].names())
    r3 = ns["sensorset"].read_all()
    check("surviving sensors still read", approx(r3["tandh_1"]["temp"], 21.5))
    check("scan shows empty soft bus", ns["sensorset"].scan()["soft"] == [])

    print("\n[7] wrong device at the MCP address is caught at build")
    buses[0] = FakeBus({AHT_ADDR: aht1, MCP_ADDR: FakeAHT20()}, "i2c0")
    ns = run_circuit(ns)
    check("temp_mcp refused", ns["temp_mcp"] is None, ns["build_errors"])
    check("tandh_1 unaffected", ns["tandh_1"] is not None)

    print("\n[8] no print() on any runtime path")
    import ast

    def calls_print(path):
        tree = ast.parse(open(path).read())
        return [n.lineno for n in ast.walk(tree)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id == "print"]

    bad = calls_print(CIRCUIT)
    check("circuit contains no print()", not bad, bad)
    bad = calls_print(os.path.join(FW, "pico_firmware", "sensors", "mcp9808.py"))
    check("mcp9808 contains no print()", not bad, bad)

    print("\n" + ("ALL PASS" if not FAILS else
                  "{} FAILURES: {}".format(len(FAILS), FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
