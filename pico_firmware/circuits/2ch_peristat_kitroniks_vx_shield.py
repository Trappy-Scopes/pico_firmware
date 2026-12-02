## 2ch_peristat_kitroniks_vx_shield
##
## Three peristaltic pumps driven by the Pimoroni RGB keypad through the host:
##   pump1_2ch, pump2_2ch -- Kitronik Compact Motor Driver shield (GP2/3, GP6/7)
##   airpump_2ch  -- DFRobot DFR0523 aerator, PPM on GP1, own 5-6 V supply
##                   (pump number 3 in the set; the NAME is what host code uses)
##
##   FAST  mode : continuous run at fast_speed (default 0.5). All pumps.
##   PULSE mode : pump1/2 -- 5 s on / 55 s off, starting at 0.083, adjustable in
##                           0.03 - 0.2.
##                pump3   -- CONTINUOUS, 0.10 - 0.30, starting at 0.15. No duty
##                           cycle. A kick at the start breaks stiction; the
##                           running speed itself stays low.
##
## Both pumps and the limits are retunable at runtime from the host:
##
##   pump1_2ch.fast_on()             pump1_2ch.toggle_pulse()
##   pump1_2ch.set_fast_speed(0.6)   pump1_2ch.set_slow_limits(0.05, 0.25)
##   pump1_2ch.set_pulse_duty(5, 55) pump1_2ch.set_percent(40)
##   pump1_2ch.state()               pumpset.state()
##
## Keypad wire lines are applied directly, so the host can forward whatever the
## keypad queued without translating anything:
##
##   pumpset.command("PUMP 1 POWER ON")
##   pumpset.commands(["PUMP 2 PULSE ON", "PUMP 2 SPEED 40"])
##
## NOTE: delete the hardcoded `# cid : 3` block in pico_firmware/main.py before
## using this file -- otherwise that block builds motor1/motor2 on these same
## pins first and this circuit re-PWMs them.

from pico_firmware.actuators.dcmotor import DCMotor
from pico_firmware.actuators.dfrpump import (make_dfr_pump,
			DFR_FAST_SPEED, DFR_SLOW_MIN, DFR_SLOW_MAX, DFR_SLOW_START,
			DFR_KICK_SPEED, DFR_KICK_MS)
from pico_firmware.actuators.peristaltic import PeristalticPump, PumpSet

## Kitronik Compact Motor Driver shield for Pico
## https://resources.kitronik.co.uk/pdf/5331-compact-motor-driver-raspberry-pi-pico-datasheet.pdf
## pump3 is a DFRobot DFR0523 on its own 5-6 V supply: one PPM signal pin, with
## the supply ground tied back to Pico GND.
## EVERY pin this circuit touches is declared here and nowhere else. "buzzer"
## is None because the Kitronik shield covers the header and none was wired --
## set it to a free GPIO (GP4, GP5, GP8-GP22, GP27, GP28 are unused here) and
## the buzzer appears, no other edit needed.
pins = {"buzzer": None,
		"airpump": {"ppm": 1},
		"m1": {"fwd": 2, "rev": 3},
		"m2": {"fwd": 6, "rev": 7},
		"potentiometer": 26}

## RIG tags every pump name on this board. Several Picos with different pump
## counts get plugged into one host and their pumps pooled into a single set,
## so a bare `pump1` would collide three ways. The module-level names carry the
## rig instead -- pump1_2ch, airpump_2ch -- and those are what
## Handshake.obj_list() shows the host. The NUMBERS in pumpset are unchanged,
## because the wire protocol addresses pumps by number on one board at a time.
RIG = "2ch"

DFR_SM_ID = 0              ## PIO state machine index -- not a pin

## beep() returns False rather than raising when no buzzer is fitted, so host
## code that blips on every keypress runs unchanged on this board.

## Every channel here is independently wired, so nothing is aliased. Kept so
## host code can call routes() / pumps() against any rig unchanged -- see the
## 8-channel circuit, where two heads share one bridge.
PUMP_ROUTE = {}

## Operating envelope -- edit here for a different default, or call the
## set_* functions at runtime.
FAST_SPEED = 0.5           ## fast mode, continuous
SLOW_MIN   = 0.03          ## slowest the pulse mode may run
SLOW_MAX   = 0.2           ## fastest the pulse mode may run
PULSE_ON_S = 5             ## seconds running per cycle
PULSE_PERIOD_S = 60        ## one pulse per minute -> 5 s on / 55 s off
PULSE_OFF_S = PULSE_PERIOD_S - PULSE_ON_S
SLOW_START = 0.083         ## perfusion pulse-mode speed on a fresh boot (31% of the band).
                           ## A board with a saved pumpstate.txt restores its own speed instead.

## pump3 (DFR0523, aeration) does not pulse: its "slow mode" runs continuously,
## and it is driven hard, deliberately. Its envelope now lives in
## actuators/dfrpump.py, shared with the 8-channel DRV8833 rig -- see that file
## for why the numbers are what they are (torque floor at ~0.5 unit speed).
##
## The P3_* constants that used to sit here were 0.275 / 0.10-0.30 / 0.15 under
## a comment claiming they had been halved. They were closer to a quarter, and
## they sat UNDER the torque floor: the pump was commanded on and delivering
## nothing. Removed rather than corrected, so there is one set of numbers.
## To override on this board only, pass the keywords to make_dfr_pump().


## trappyscopes runs main.py on every connect, so this file is re-executed
## often. Two things follow, and both are handled here:
##
##   the previous build's timers are still armed -- retire them, or two pulse
##   cycles end up fighting over the same motor. The PWM outputs are untouched,
##   so the pumps keep running through the rebuild.
##
##   whatever was commanded before must come back -- so the saved state is read
##   once and handed to each pump as it is constructed.
try:
	pumpset.deinit()
except NameError:
	pass

## NameError on a cold boot. The DFR0523 holds a PIO state machine, so the
## previous build must give it back before a new StateMachine(0, ...) is made.
try:
	airpump_2ch.motor.deinit()
except (NameError, AttributeError):
	pass
except Exception as e:
	print("2ch: DFR0523 deinit failed -- {}".format(e))

from pico_firmware.actuators.peristaltic import _read_state_file
_saved = _read_state_file()


from pico_firmware.actuators.dumbbeacon import DumbBeacon
buzzer = None if pins["buzzer"] is None else DumbBeacon(pins["buzzer"])


## Device initalization
## The motor / driver objects are deliberately NOT bound to module-level names. They
## live only as pump1.motor / pump2.motor, which keeps them out of
## Handshake.obj_list() -- the host sees pumps, not half-owned H-bridges, and
## nobody can drive a motor behind its pump's back and desync pump.state().
## They are still reachable for debugging as an attribute chain:
##     pump1_2ch.motor.fwd(0.9)      pump1_2ch.motor.release()
## Pump direction is a RUNTIME property on every rig -- set_reverse(n) below.
## It used to be read from board.py at construction time, which meant a
## reflash to change which way a head turned.


def _motor(n, key):
	fwd, rev = pins[key]["fwd"], pins[key]["rev"]
	return DCMotor(fwd, rev)


pump1_2ch = PeristalticPump(_motor(1, "m1"),
						name="pump1_" + RIG,
						fast_speed=FAST_SPEED,
						slow_min=SLOW_MIN, slow_max=SLOW_MAX,
						pulse_on_s=PULSE_ON_S, pulse_off_s=PULSE_OFF_S,
						slow_speed=SLOW_START,
						restore=_saved.get(1))

pump2_2ch = PeristalticPump(_motor(2, "m2"),
						name="pump2_" + RIG,
						fast_speed=FAST_SPEED,
						slow_min=SLOW_MIN, slow_max=SLOW_MAX,
						pulse_on_s=PULSE_ON_S, pulse_off_s=PULSE_OFF_S,
						slow_speed=SLOW_START,
						restore=_saved.get(2))

## pump3: DFRobot DFR0523, continuous slow mode instead of a duty cycle.
## Built by actuators/dfrpump.py -- the same call the 8-channel DRV8833 rig
## makes, so one definition and one envelope serve both boards. The P3_* block
## above is kept only as an override hook; the defaults now live in dfrpump.py
## and are the 13 Aug values, which are above the head's torque floor.
airpump_2ch = make_dfr_pump(pins["airpump"]["ppm"], n=3,
						name="airpump_" + RIG, sm_id=DFR_SM_ID,
						restore=_saved.get(3))

pumpset = PumpSet({1: pump1_2ch, 2: pump2_2ch, 3: airpump_2ch})


## Host-facing helpers --------------------------------------------------------
def command(line):
	"""Apply one keypad wire line, e.g. command("PUMP 1 POWER ON")."""
	return pumpset.command(line)


def commands(lines):
	"""Apply a list of keypad wire lines."""
	return pumpset.commands(lines)


def state():
	"""State of both pumps, as a dict keyed by pump number."""
	return pumpset.state()


def stop():
	"""Safe-state both pumps."""
	pumpset.stop_all()
	return state()


def routes():
	"""Which pump numbers are aliases, and onto what.

	{} means every channel is independent. A non-empty map means two heads
	share one bridge -- see the 8-channel circuit's PUMP_ROUTE.
	"""
	return dict(PUMP_ROUTE)


def pumps():
	"""Pump numbers that address a distinct channel. Iterate this, not range()."""
	return sorted(n for n in pumpset.pumps if n not in PUMP_ROUTE)


def heads(n):
	"""Pump numbers whose physical head moves when pump `n` is commanded."""
	target = PUMP_ROUTE.get(n, n)
	return sorted([m for m in pumpset.pumps if PUMP_ROUTE.get(m, m) == target])


def beep(ms=35):
	"""Blip the board buzzer. False when the board has none.

	Blocks for `ms` -- do not call it from a timer callback.
	"""
	if buzzer is None:
		return False
	try:
		buzzer.tick(ms)
		return True
	except Exception:
		return False



def set_reverse(n, flag=True):
	"""Reverse pump `n` in software, now and until it is set back.

	This used to be a wiring-time setting read from board.py, which meant a
	board had to be reflashed to change it. It is a runtime property instead:
	on a DCMotor the forward and reverse pins trade places, and on the DFR0523
	-- which has one PPM pin and no pair to swap -- the forward and reverse
	pulse bands trade places. Both are the same thing from the pump's side:
	fwd() still means fwd(), it just turns the head the other way.

	The pump is stopped first. Reversing a loaded head mid-run slams the
	bridge, which is what DEEP_GAP_MS used to guard against.
	"""
	pump = pumpset.get(n)
	if pump is None:
		return None
	pump.stop()
	m = pump.motor
	if hasattr(m, "invert"):                      ## DFR0523 / DFR0523PIO
		m.invert = bool(flag)
	else:                                         ## DCMotor
		want = bool(flag)
		if getattr(m, "reversed_", False) != want:
			m.fwdpin, m.revpin = m.revpin, m.fwdpin
			m.pin_no["fwd"], m.pin_no["rev"] = m.pin_no["rev"], m.pin_no["fwd"]
		m.reversed_ = want
	return is_reversed(n)


def is_reversed(n):
	"""True when pump `n` is running reversed."""
	pump = pumpset.get(n)
	if pump is None:
		return None
	m = pump.motor
	return bool(getattr(m, "invert", False) or getattr(m, "reversed_", False))

def set_fast_speed(speed):
	"""Fast-mode speed for BOTH pumps. Per-pump: pump1.set_fast_speed(x)."""
	return pumpset.set_fast_speed(speed)


def set_slow_limits(low, high):
	"""Pulse-mode speed band for BOTH pumps."""
	return pumpset.set_slow_limits(low, high)


def set_pulse_duty(on_s, off_s):
	"""Pulse duty cycle in seconds for BOTH pumps."""
	return pumpset.set_pulse_duty(on_s, off_s)


def motor(n):
	"""Escape hatch: the raw DCMotor behind pump `n`, for bench debugging.

	Anything you do with it is invisible to the pump, so call pump.stop()
	afterwards to resynchronise.
	"""
	pump = pumpset.get(n)
	return None if pump is None else pump.motor


## End -> Indicate end of circuit creation
print("2ch_peristat_kitroniks_vx_shield : pump1_2ch, pump2_2ch, airpump_2ch, pumpset ready")
print("  pump1/2 kitronik : fast {}  slow {}-{}  duty {}s/{}s".format(
		FAST_SPEED, SLOW_MIN, SLOW_MAX, PULSE_ON_S, PULSE_OFF_S))
print("  buzzer  : {}".format(
		"GP{}".format(pins["buzzer"]) if buzzer else "not fitted"))
print("  airpump dfr0523  : fast {}  slow {}-{} continuous @ {} kick {}/{}ms".format(
		DFR_FAST_SPEED, DFR_SLOW_MIN, DFR_SLOW_MAX, DFR_SLOW_START,
		DFR_KICK_SPEED, DFR_KICK_MS))
