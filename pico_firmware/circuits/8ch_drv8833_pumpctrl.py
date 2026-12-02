## 8ch_drv8833_pumpctrl
##
## Eight peristaltic pumps on four Adafruit DRV8833 breakouts, plus a DFRobot
## DFR0523 on its own PIO-driven PPM line.
##
## Supersedes 4ch_drv8833_cleanpump_perfusion.py (boards 1 and 2 keep that
## file's exact wiring) and the 8ch_drv6833_pumpctrl_proto.py stub. These are
## ORDINARY peristaltic pumps: fast mode and pulsed slow mode, same as the
## Kitronik rig. No cleaning mode, no deep clean, no interlocks.
##
##   pump1_8ch, pump2_8ch  -- board1  (left header, GP6-GP10)
##   pump3_8ch, pump4_8ch  -- board2  (left header, GP11-GP15)
##   pump5_8ch, pump6_8ch  -- board3  (right header, near USB)
##   pump7_8ch, pump8_8ch  -- board4  (right header, below board3)
##   airpump_8ch   -- DFR0523 aerator, pump number 9, on GP28, PIO PPM
##
## PIN BUDGET -- read before changing anything here.
##
## Each DCMotor opens two PWM objects, so eight motors consume all 16 RP2040
## PWM channels (8 slices x 2). There is no spare:
##
##   board1  AIN1 GP6  3A   AIN2 GP7  3B   BIN1 GP9  4B   BIN2 GP8  4A
##   board2  AIN1 GP12 6A   AIN2 GP13 6B   BIN1 GP15 7B   BIN2 GP14 7A
##   board3  AIN1 GP27 5B   AIN2 GP26 5A   BIN1 GP20 2A   BIN2 GP21 2B
##   board4  AIN1 GP19 1B   AIN2 GP18 1A   BIN1 GP16 0A   BIN2 GP17 0B
##
## Consequences, all deliberate:
##  - The buzzer moved off GP26 to GP4. GP26 is the only pin on the right header
##    that reaches slice 5A, so the eighth motor channel needs it. The buzzer is
##    plain GPIO and costs no slice, so it goes anywhere.
##  - Every board has its own nSLEEP: GP10, GP11, GP5, GP22. None carries PWM,
##    so their slice collisions (GP5 with GP21, GP22 with GP6) are irrelevant --
##    they are plain Pin(OUT), driven high at init. GP5 is on the LEFT header
##    (pin 7) while board3 sits on the right, so that one is a long jumper.
##  - GP28 is the last pin left and also cannot carry PWM (collides with GP12,
##    6A), hence the PIO driver rather than machine.PWM for the DFR0523.
##  - ADC0, ADC1 and ADC2 are all gone.
##
## main.py was checked on 28 Nov 2026: the hardcoded `# cid : 3` block that used
## to build motor1/motor2 on GP2/3 and GP6/7 is gone, so nothing contends for
## board1's A channel. main.py falls through to execfile() on circuits/<cid>.py,
## which is how this file gets run.

from pico_firmware.controllers.adafruit_drv8833 import DRV8833
from pico_firmware.actuators.peristaltic import PeristalticPump, PumpSet, _read_state_file
from pico_firmware.actuators.dfrpump import make_dfr_pump
from pico_firmware.actuators.dumbbeacon import DumbBeacon

## EVERY pin this circuit touches is declared here and nowhere else.
pins = {"buzzer": 4,
		"airpump": {"ppm": 28},
		"board1": {"ain1":  6, "ain2":  7, "bin1":  9, "bin2":  8, "slp": 10},
		"board2": {"ain1": 12, "ain2": 13, "bin1": 15, "bin2": 14, "slp": 11},
		"board3": {"ain1": 27, "ain2": 26, "bin1": 20, "bin2": 21, "slp":  5},
		"board4": {"ain1": 19, "ain2": 18, "bin1": 16, "bin2": 17, "slp": 22}}

## RIG tags every pump name on this board. Several Picos with different pump
## counts get plugged into one host and their pumps pooled into a single set,
## so a bare `pump1` would collide three ways. The module-level names carry the
## rig instead -- pump1_8ch, airpump_8ch -- and those are what
## Handshake.obj_list() shows the host. The NUMBERS in pumpset are unchanged,
## because the wire protocol addresses pumps by number on one board at a time.
RIG = "8ch"

DFR_SM_ID = 0              ## PIO state machine index -- not a pin.
                           ## DumbBeacon uses none, so 0 is free.

## Operating envelope for the eight DRV8833 pumps -- edit here for a different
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

## ---------------------------------------------------------------------------
## PATCH -- 1 Dec 2026.  TEMPORARY.  Remove once the wiring is redone.
##
## board3 AIN1 (GP27) is dead, and both of board4's A inputs are dead. Old wire,
## cold joints. Rather than lose two pumps, both A-channel heads were moved onto
## their own board's B terminals:
##
##     pump5 head -> board3 B  (shares the bridge with pump6)
##     pump7 head -> board4 B  (shares the bridge with pump8)
##
## Two heads on one H-bridge cannot be driven separately, so pump numbers 5 and
## 7 are ALIASES for 6 and 8. See PUMP_ROUTE below and pumpset.routes().
##
## WATCH THE CURRENT. One DRV8833 channel now carries two heads. At the working
## rate (0.12) that is fine; driving either pair near 1.0 could trip the
## bridge's overcurrent, and the board latches until it is power-cycled.
PUMP_ROUTE = {5: 6, 7: 8}       ## {} once the A channels are repaired
## ---------------------------------------------------------------------------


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
	airpump_8ch.motor.deinit()
except (NameError, AttributeError):
	pass
except Exception as e:
	print("8ch: DFR0523 deinit failed -- {}".format(e))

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
## pump1_8ch.motor.fwd(0.9) / pump1_8ch.motor.release().
_board1 = _board("board1", 1, 2)
_board2 = _board("board2", 3, 4)
_board3 = _board("board3", 5, 6)
_board4 = _board("board4", 7, 8)

_motors = {1: _board1.motors[0], 2: _board1.motors[1],
			3: _board2.motors[0], 4: _board2.motors[1],
			5: _board3.motors[0], 6: _board3.motors[1],
			7: _board4.motors[0], 8: _board4.motors[1]}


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


## Only the channels that are physically driven get a pump. Under the patch the
## two dead A channels are skipped: their DCMotor objects still exist inside the
## DRV8833 and their pins are configured, they are simply never commanded.
## Reach them for repair testing as _motors[5] / _motors[7].
_pumps = {}
for _n in sorted(_motors):
	if _n not in PUMP_ROUTE:
		_pumps[_n] = _build(_n)

## Aliasing at the dict is what routes every verb at once -- command(), state(),
## stop_all() and the keypad all resolve through pumpset.get(n).
for _src, _dst in PUMP_ROUTE.items():
	_pumps[_src] = _pumps[_dst]

pump1_8ch = _pumps[1]
pump2_8ch = _pumps[2]
pump3_8ch = _pumps[3]
pump4_8ch = _pumps[4]
pump5_8ch = _pumps[5]
pump6_8ch = _pumps[6]
pump7_8ch = _pumps[7]
pump8_8ch = _pumps[8]

## The DFR0523 is built by actuators/dfrpump.py, the same call the Kitronik rig
## makes, so both rigs run one definition and one envelope. Wrapped so a wiring
## or PIO problem cannot stop the eight DRV8833 pumps from coming up.
## Built unconditionally, whether or not a head is plugged into it. The driver
## is one PPM output and draws nothing on its own, and keeping it means the pump
## numbering never shifts between boots -- host code can count on pump9 being
## the DFR0523 on every rig.
airpump_8ch = make_dfr_pump(pins["airpump"]["ppm"], n=9,
						name="airpump_" + RIG, sm_id=DFR_SM_ID,
						restore=_saved.get(9))
_pumps[9] = airpump_8ch

pumpset = PumpSet(_pumps)


## Host-facing helpers --------------------------------------------------------
def command(line):
	"""Apply one keypad wire line, e.g. command("PUMP 1 POWER ON")."""
	return pumpset.command(line)


def commands(lines):
	"""Apply a list of keypad wire lines."""
	return pumpset.commands(lines)


def state():
	"""State of every pump number, keyed by pump number.

	Aliased numbers report the same dict, because they are the same pump.
	"""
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
	"""Fast-mode speed for every DRV8833 pump, 0.0 - 1.0."""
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
	resynchronise. Note _motors[5] and _motors[7] are the DEAD A channels, not
	the heads that pump5/pump7 currently drive.
	"""
	pump = pumpset.get(n)
	return None if pump is None else pump.motor


## End -> Indicate end of circuit creation
print("8ch_drv8833_pumpctrl : {} channels as pumpN_{}, pumpset ready".format(
		len(pumps()), RIG))
print("  fast {}  band {}-{}  start {}  duty {}s/{}s  no kick  pwm 10 Hz".format(
		FAST_SPEED, SLOW_MIN, SLOW_MAX, SLOW_START, PULSE_ON_S, PULSE_OFF_S))
print("  boards 1-4 on GP6-15 / GP16-21,26-27   nSLEEP 10,11,5,22   buzzer GP{}".format(
		pins["buzzer"]))
print("  airpump dfr0523 GP{} (PIO sm{}) as pump number {}".format(
		pins["airpump"]["ppm"], DFR_SM_ID, 9))
if PUMP_ROUTE:
	print("  PATCHED: {} -- two heads per bridge, A channels dead".format(
			", ".join("pump{}->pump{}".format(a, b) for a, b in sorted(PUMP_ROUTE.items()))))
