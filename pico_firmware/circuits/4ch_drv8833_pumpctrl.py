## 4ch_drv8833_pumpctrl
##
## Four peristaltic pumps on two Adafruit DRV8833 breakouts, plus a DFRobot
## DFR0523 on GP22. Same stack and same host API as 8ch_drv8833_pumpctrl.py,
## on a smaller board with a completely different pin map.
##
##   pump1_4ch, pump2_4ch  -- board1  (left header, GP2-GP7)
##   pump3_4ch, pump4_4ch  -- board2  (left header, GP10-GP14)
##   airpump_4ch   -- DFR0523 aerator, pump number 5, on GP22
##
## These are ORDINARY peristaltic pumps: fast mode and pulsed slow mode. No
## cleaning mode, no deep clean, no interlocks.
##
## PIN MAP -- the two DRV8833 boards sit on the LEFT header, the DFR0523 and
## the buzzer on the RIGHT, where there is room and spare ground pins.
##
##   board1  AIN1 GP2  1A   AIN2 GP3  1B   BIN1 GP5  2B   BIN2 GP4  2A
##   board2  AIN1 GP10 5A   AIN2 GP11 5B   BIN1 GP13 6B   BIN2 GP12 6A
##   nSLEEP  board1 GP7 (pin 10), board2 GP14 (pin 19)
##   DFR0523 D  GP22 (pin 29), GND on pin 28 right below it
##   buzzer     GP17 (pin 22), with GND on pin 23 right below it
##
## Four motors take PWM slices 1, 2, 5 and 6, so slices 0, 3, 4 and 7 are free
## -- unlike the 8-channel board, which has none. GP22 was chosen over the
## 8-channel board's GP28 precisely for this: GP28 is slice 6A, which board2's
## BIN2 (GP12) already owns, whereas GP22 is slice 3A and free. So the DFR0523
## can use hardware PWM here. make_dfr_pump() still defaults to PIO so all three
## rigs run one code path; pass use_pio=False for the slice version.
##
## GP26, GP27 and GP28 are left untouched, so all three ADC inputs stay free.
##
## nSLEEP must be HIGH for a DRV8833 to leave sleep. DRV8833.__init__ drives
## GP7 and GP14 high at init. A floating nSLEEP is an undefined input, not an
## enabled one: the board may wake, may not, and may change its mind on noise.
##
## DO NOT confuse this board with the 8-channel one. GP10 and GP11 are motor
## inputs here and nSLEEP lines there, so a board running the wrong circuit_id
## drives its enable pins as PWM outputs. Set board.py circuit_id to
## "4ch_drv8833_pumpctrl".

from pico_firmware.controllers.adafruit_drv8833 import DRV8833
from pico_firmware.actuators.peristaltic import PeristalticPump, PumpSet, _read_state_file
from pico_firmware.actuators.dfrpump import make_dfr_pump
from pico_firmware.actuators.dumbbeacon import DumbBeacon

## EVERY pin this circuit touches is declared here and nowhere else.
pins = {"buzzer": 17,
		"airpump": {"ppm": 22},
		"board1": {"ain1":  2, "ain2":  3, "bin1":  5, "bin2":  4, "slp":  7},
		"board2": {"ain1": 10, "ain2": 11, "bin1": 13, "bin2": 12, "slp": 14}}

## RIG tags every pump name on this board. Several Picos with different pump
## counts get plugged into one host and their pumps pooled into a single set,
## so a bare `pump1` would collide three ways. The module-level names carry the
## rig instead -- pump1_4ch, airpump_4ch -- and those are what
## Handshake.obj_list() shows the host. The NUMBERS in pumpset are unchanged,
## because the wire protocol addresses pumps by number on one board at a time.
RIG = "4ch"

DFR_SM_ID = 0              ## PIO state machine index -- not a pin.
                           ## DumbBeacon uses none, so 0 is free.

## Operating envelope for the four DRV8833 pumps -- edit here for a different
## default, or call the set_* functions at runtime. The DFR0523 carries its own
## envelope in actuators/dfrpump.py, because both rigs share it.
FAST_SPEED = 0.12          ## fast mode, continuous. The rig's working rate.
SLOW_MIN   = 0.03          ## slowest the pulse mode may run
SLOW_MAX   = 0.20          ## fastest the pulse mode may run
PULSE_ON_S = 5             ## seconds running per cycle
PULSE_PERIOD_S = 60        ## one pulse per minute -> 5 s on / 55 s off
PULSE_OFF_S = PULSE_PERIOD_S - PULSE_ON_S
SLOW_START = 0.083         ## pulse-mode speed on a fresh boot. A board with a
                           ## saved pumpstate.txt restores its own speed instead.

## No stiction kick on these heads, deliberately: a burst at the top of every
## dosing cycle is a pressure transient into the chip, which is the thing that
## breaks. PWM stays at DCMotor's 10 Hz -- raising it made low duty worse.
KICK_SPEED = 0.0
KICK_MS = 0

## Every channel on this board is independently wired, so nothing is aliased.
## Kept so host code can call routes() / pumps() against either rig unchanged
## -- see the 8-channel circuit, where two heads share a bridge.
PUMP_ROUTE = {}


## main.py runs on every connect, so this file is re-executed often. Retire the
## previous build's timers and PIO state machine first, or two cycle machines
## fight over one motor and StateMachine(0, ...) is claimed twice. PWM outputs
## are untouched, so a perfusion does not stutter through a rebuild.
try:
	pumpset.deinit()
except NameError:
	pass

## NameError on a cold boot. The DFR0523 holds a PIO state machine, so the
## previous build must give it back before a new StateMachine(0, ...) is made.
try:
	airpump_4ch.motor.deinit()
except (NameError, AttributeError):
	pass
except Exception as e:
	print("4ch: DFR0523 deinit failed -- {}".format(e))

_saved = _read_state_file()

## Pump direction is a RUNTIME property on every rig -- set_reverse(n) below.
## It used to be read from board.py at construction time, which meant a
## reflash to change which way a head turned.

buzzer = DumbBeacon(pins["buzzer"])


def _board(key, n_a, n_b):
	"""One DRV8833. n_a / n_b are the pump numbers on its A and B channels."""
	p = pins[key]
	return DRV8833(p["ain1"], p["ain2"], p["bin1"], p["bin2"], p["slp"])


## Boards and motors stay local. They are never bound at module level: they live
## as pump.motor, which keeps them out of Handshake.obj_list() so the host sees
## pumps rather than half-owned H-bridges and nobody can drive a motor behind
## its pump's back and desync pump.state(). Still reachable for bench work as
## pump1_4ch.motor.fwd(0.9) / pump1_4ch.motor.release().
_board1 = _board("board1", 1, 2)
_board2 = _board("board2", 3, 4)

_motors = {1: _board1.motors[0], 2: _board1.motors[1],
			3: _board2.motors[0], 4: _board2.motors[1]}


def _build(n):
	pump = PeristalticPump(_motors[n], name="pump{}_{}".format(n, RIG),
							fast_speed=FAST_SPEED,
							slow_min=SLOW_MIN, slow_max=SLOW_MAX,
							pulse_on_s=PULSE_ON_S, pulse_off_s=PULSE_OFF_S,
							slow_speed=SLOW_START,
							restore=_saved.get(n))
	if KICK_SPEED:
		pump.set_kick(KICK_SPEED, KICK_MS)
	return pump


_pumps = {}
for _n in sorted(_motors):
	if _n not in PUMP_ROUTE:
		_pumps[_n] = _build(_n)

for _src, _dst in PUMP_ROUTE.items():
	_pumps[_src] = _pumps[_dst]

pump1_4ch = _pumps[1]
pump2_4ch = _pumps[2]
pump3_4ch = _pumps[3]
pump4_4ch = _pumps[4]

## The DFR0523 is built by actuators/dfrpump.py, the same call the 8-channel rig
## and the Kitronik rig make, so all three run one definition and one envelope.
## Wrapped so a wiring or PIO problem cannot stop the DRV8833 pumps coming up.
## Built unconditionally, whether or not a head is plugged into it. The driver
## is one PPM output and draws nothing on its own, and keeping it means the pump
## numbering never shifts between boots -- host code can count on pump5 being
## the DFR0523 on every rig.
airpump_4ch = make_dfr_pump(pins["airpump"]["ppm"], n=5,
						name="airpump_" + RIG, sm_id=DFR_SM_ID,
						restore=_saved.get(5))
_pumps[5] = airpump_4ch

pumpset = PumpSet(_pumps)


## Host-facing helpers --------------------------------------------------------
def command(line):
	"""Apply one keypad wire line, e.g. command("PUMP 1 POWER ON")."""
	return pumpset.command(line)


def commands(lines):
	"""Apply a list of keypad wire lines."""
	return pumpset.commands(lines)


def state():
	"""State of every pump number, keyed by pump number."""
	return pumpset.state()


def stop():
	"""Safe-state every pump."""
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
	"""Fast-mode speed for every pump, 0.0 - 1.0."""
	return pumpset.set_fast_speed(speed)


def set_slow_limits(low, high):
	"""Pulse-mode speed band for every pump."""
	return pumpset.set_slow_limits(low, high)


def set_pulse_duty(on_s, off_s):
	"""Pulse duty cycle in seconds for every pump."""
	return pumpset.set_pulse_duty(on_s, off_s)




def motor(n):
	"""Escape hatch: the raw motor behind pump `n`, for bench debugging.

	Anything done with it is invisible to the pump -- call pump.stop() after to
	resynchronise.
	"""
	pump = pumpset.get(n)
	return None if pump is None else pump.motor


## End -> Indicate end of circuit creation
print("4ch_drv8833_pumpctrl : {} channels as pumpN_{}, pumpset ready".format(
		len(pumps()), RIG))
print("  fast {}  band {}-{}  start {}  duty {}s/{}s  no kick  pwm 10 Hz".format(
		FAST_SPEED, SLOW_MIN, SLOW_MAX, SLOW_START, PULSE_ON_S, PULSE_OFF_S))
print("  board1 GP2-5 slp GP7   board2 GP10-13 slp GP14   buzzer GP{}".format(
		pins["buzzer"]))
print("  airpump dfr0523 GP{} (PIO sm{}) as pump number {}".format(
		pins["airpump"]["ppm"], DFR_SM_ID, 5))
