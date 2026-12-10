"""PeristalticPump / PumpSet / pumprig under CPython, against the machine stub.

Covers the 9 Dec 2026 rework: save on change, restore + clamp after a power
cycle, direction as state, limits, test runs that are never saved, cycles,
continuous-kick expiry, the buzzer on the PumpSet, and building the three pump
circuits from their tables.

    python tests/test_peristaltic.py

AI Generated (Claude).
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)                       ## stub machine/time first
sys.path.insert(1, os.path.dirname(HERE))      ## the pico_firmware package
import mptime
sys.modules["time"] = mptime
import machine                                 ## the stub

os.chdir(tempfile.mkdtemp())                   ## pumpstate.txt lands here

from pico_firmware.actuators import peristaltic as P
from pico_firmware.actuators.dcmotor import DCMotor


def fresh(**kw):
    return P.PeristalticPump(DCMotor(2, 3), name="p", **kw)


def tick(pump, n=1):
    for _ in range(n):
        pump.timer.cb(pump.timer)


def duties(pump):
    m = pump.motor
    return m.fwdpin.duty, m.revpin.duty


def test_direction_drives_rev_pin():
    p = fresh(limits=(0.1, 0.3), fast_speed=0.5)
    p.fast_on()
    f, r = duties(p)
    assert f > 0 and r == 0, (f, r)
    p.set_direction(-1)                         ## stops a running pump first
    assert p.mode() == "idle" and duties(p) == (0, 0)
    p.fast_on()
    f, r = duties(p)
    assert f == 0 and r > 0, (f, r)
    assert p.state()["dir"] == -1


def test_limits_keep_level():
    p = fresh(limits=(0.1, 0.3), level=0.5)
    assert abs(p.slow_speed() - 0.2) < 1e-9
    p.set_limits(0.2, 0.6)
    assert abs(p.slow_speed() - 0.4) < 1e-9
    assert p.set_limits(0.9, 0.4) == (0.4, 0.9)  ## swapped, clamped
    assert p.set_slow_limits(0, 2) == (0.0, 1.0)


def test_test_run_not_saved_and_overrides():
    s = P.PumpSet({1: fresh(limits=(0.1, 0.3))})
    s[1].pulse_on()
    before = s.snapshot()
    s.run_test(None, 0.8, -1)
    assert s[1].mode() == "test" and duties(s[1])[1] > 0
    assert s.snapshot() == before
    tick(s[1], 100)                             ## no cycles while testing
    assert s[1].cycles_ == 0
    s.stop_test()
    assert s[1].mode() == "pulse"


def test_save_on_change_and_restore_clamped():
    path = "pumpstate.txt"
    if os.path.exists(path):
        os.remove(path)
    s = P.PumpSet({1: fresh(), 2: fresh()})
    assert not os.path.exists(path)             ## building writes nothing
    s[1].set_limits(0.05, 0.25)
    s[1].set_direction(-1)
    s[1].set_percent(40)
    s[2].pulse_on()
    saved = P._read_state_file(path)
    assert saved[1]["limits"] == (0.05, 0.25) and saved[1]["dir"] == -1
    assert saved[1]["level"] == 0.4 and saved[2]["pulse"] is True
    s.deinit()
    ## power cycle
    a = fresh(restore=saved[1])
    b = fresh(restore=saved[2])
    assert a.limits() == (0.05, 0.25) and a.direction() == -1 and a.level() == 0.4
    assert b.mode() == "pulse" and duties(b)[0] > 0
    ## a corrupt snapshot is clamped
    c = fresh(restore={"level": 7, "limits": (2, -1), "dir": -9, "fast_speed": 3})
    assert c.level() == 1.0 and c.limits() == (0.0, 1.0)
    assert c.direction() == -1 and c.fast_speed() == 1.0


def test_old_tuple_file_ignored():
    with open("old.txt", "w") as f:
        f.write(repr({1: (True, False, 0.5)}))
    assert P._read_state_file("old.txt") == {}


def test_no_write_when_unchanged():
    s = P.PumpSet({1: fresh()})
    s[1].set_percent(30)
    assert s.save() is False


def test_cycles_count_on_phases():
    p = fresh(pulse_on_s=1, pulse_off_s=1)
    p.pulse_on()
    tick(p, 4)                                  ## 1 s on
    assert p.cycles_ == 1 and p.phase_ == "off"
    tick(p, 4)
    tick(p, 4)
    assert p.cycles_ == 2


def test_continuous_kick_expires():
    p = fresh(limits=(0.4, 0.6), level=0.0, continuous=True,
              kick_speed=1.0, kick_ms=500)
    p.pulse_on()
    assert p.motor.speed_ == 1.0
    tick(p, 2)
    assert abs(p.motor.speed_ - 0.4) < 1e-9, p.motor.speed_


def test_pumpset_kick_reaches_pumps():
    s = P.PumpSet({1: fresh(), 2: fresh()})
    s.set_kick(0.7, 300)
    assert s[1].kick() == (0.7, 300) and s[2].kick() == (0.7, 300)


class Buzz:
    def __init__(self): self.n = 0
    def tick(self, ms): self.n += 1


def test_beep_and_command():
    bz = Buzz()
    s = P.PumpSet({1: fresh()}, buzzer=bz, info={"rig": "x"})
    st = s.command("PUMP 1 POWER ON", beep_ms=30)
    assert st["mode"] == "fast" and bz.n == 1
    s.stop_all(beep_ms=30)
    assert bz.n == 2 and s[1].mode() == "idle"
    assert s.beep(0) is False
    assert P.PumpSet({1: fresh()}).beep() is False
    info = s.info()
    assert info["rig"] == "x" and info["buzzer"] is True and info["pumps"][1]["name"] == "p"


def _run_circuit(name):
    src = os.path.join(os.path.dirname(HERE), "pico_firmware", "circuits", name + ".py")
    g = {"__name__": "circuit"}
    exec(compile(open(src).read(), src, "exec"), g)
    return g


def test_circuits_build():
    for name, rig, count, air in (("8ch_drv8833_pumpctrl", "8ch", 9, 9),
                                  ("4ch_drv8833_pumpctrl", "4ch", 5, 5),
                                  ("2ch_peristat_kitroniks_vx_shield", "2ch", 3, 3)):
        if os.path.exists("pumpstate.txt"):
            os.remove("pumpstate.txt")
        g = _run_circuit(name)
        ps = g["pumpset"]
        info = ps.info()
        assert info["rig"] == rig and info["circuit"] == name, info
        assert len(info["pumps"]) == count
        assert info["pumps"][air]["role"] == "air" and g["airpump_" + rig] is ps[air]
        assert g["pump1_" + rig] is ps[1] and g["buzzer"] is not None
        assert "routes" not in g and "set_reverse" not in g
        ## distinct motors everywhere: no aliasing left
        motors = [id(ps[n].motor) for n in ps.numbers()]
        assert len(set(motors)) == len(motors)
        ## re-running main.py rebuilds and restores
        ps[2].set_direction(-1)
        ps[2].set_percent(70)
        g2 = dict(g)
        src = os.path.join(os.path.dirname(HERE), "pico_firmware", "circuits", name + ".py")
        exec(compile(open(src).read(), src, "exec"), g2)
        assert g2["pumpset"] is not ps
        assert g2["pumpset"][2].direction() == -1 and g2["pumpset"][2].percent() == 70


def test_board_py_declares_heads():
    import types
    for heads, want in (("wellman-a", {1: "wellman-a", 2: "wellman-a"}),
                        ({2: "other-b"}, {1: "unknown", 2: "other-b"})):
        sys.modules["board"] = types.SimpleNamespace(name="t", pump_heads=heads)
        try:
            if os.path.exists("pumpstate.txt"):
                os.remove("pumpstate.txt")
            info = _run_circuit("2ch_peristat_kitroniks_vx_shield")["pumpset"].info()
        finally:
            del sys.modules["board"]
        got = dict((n, info["pumps"][n]["head"]) for n in (1, 2))
        assert got == want, got
        assert info["pumps"][3]["head"] == "dfrobot-dfr0523"   ## air pump keeps its own


def test_handshake_skips_private():
    import types
    sys.modules["board"] = types.SimpleNamespace(name="t", circuit_id="c")
    class RTC:
        def datetime(self): return ()
    machine.RTC = RTC
    import ubinascii_shim  # noqa: F401  (registers ubinascii)
    from pico_firmware.handshake import Handshake
    class Obj: pass
    names = Handshake.obj_list(globals_={"pumpset": Obj(), "_motors": Obj(),
                                         "f": len})
    assert names == ["pumpset"], names


if __name__ == "__main__":
    ## ubinascii for the handshake import
    import binascii
    import types
    sys.modules["ubinascii"] = binascii
    sys.modules["ubinascii_shim"] = types.ModuleType("ubinascii_shim")
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:
                failed += 1
                import traceback
                traceback.print_exc()
                print("FAIL", name, e)
    print("{} failed".format(failed))
    sys.exit(1 if failed else 0)
