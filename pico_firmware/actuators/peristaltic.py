## peristaltic.py -- peristaltic pump with fast and pulsed (slow) modes.
##
## Wraps a DC motor driver (DCMotor, DFR0523, ...) and adds the operating modes
## the host drives:
##
##   FAST  : continuous run at one fixed speed (priming, flushing).
##   PULSE : repeating duty cycle -- e.g. 5 s running, 55 s idle -- whose
##           running speed is set as a LEVEL (0 - 100 %) inside the pump's
##           LIMITS. The limits are the safety band: the pulse speed can never
##           leave it, whatever the host sends.
##   TEST  : a bench run at any speed and direction, for checking wiring.
##           Never saved, never counted, and it overrides the other modes
##           until stop_test().
##
## The board keeps only what must survive a power cycle: the last state it was
## set to (modes, fast speed, level, direction, duty, continuous) and the
## limits. Everything else -- calibration, the % scale, which pumps are used --
## lives on the host. See the persistence section below.
##
## The pulse cycle runs off a single PERIODIC machine.Timer ticking every
## PULSE_TICK_MS. The callback only does integer maths and duty writes -- no
## sleeping, no allocation, no printing -- because it runs in soft-IRQ context.
##
## 9 Dec 2026 rework: direction is pump state (set_direction), limits have
## their own setter, test runs, save-on-change, kick fixes, buzzer and info()
## on the PumpSet. The pin-swap set_reverse() and the channel aliasing are
## gone. AI Generated (Claude).

from machine import Timer

PULSE_TICK_MS = 250        ## pulse cycle resolution

## PWM frequency: None means "leave whatever the driver set" (DCMotor: 10 Hz).
## Raising it was tried and made things worse on the Kitronik shield -- at low
## duty the driver needs the long on-time of a slow PWM period to get the head
## moving at all. Pass pwm_freq=<hz> per pump to override.
PWM_FREQ_HZ = None


## ---------------------------------------------------------------- persistence
## The pumps must keep running whatever happens to the host, and must come back
## in the same state when the board restarts or the host re-runs main.py.
##
##   host disconnects / hangs   -- nothing to do. The duty cycle is a board-side
##                                 timer and the PWM is hardware.
##   board re-runs main.py or   -- everything is rebuilt from scratch, so the
##   is power cycled               last state is written to a small file and
##                                 handed back to each pump as it is built.
##
## Saved on every change, never from the timer callback: a flash write inside a
## soft IRQ is exactly the kind of thing that hangs a board. A save that finds
## nothing changed writes nothing.
##
## File format: {pump number: snapshot dict}. Files from before 9 Dec 2026
## held (fast, pulse, level) tuples; those are ignored, so a board on the old
## file comes up idle with its circuit's default limits.

STATE_FILE = "pumpstate.txt"


def _read_state_file(path=STATE_FILE):
	try:
		with open(path) as f:
			data = eval(f.read())          ## a dict literal; json may be absent
	except Exception:
		return {}
	if not isinstance(data, dict):
		return {}
	return dict((n, snap) for n, snap in data.items() if isinstance(snap, dict))


def _write_state_file(data, path=STATE_FILE):
	try:
		with open(path, "w") as f:
			f.write(repr(data))
		return True
	except Exception:
		return False


def _unit(x):
	return min(1.0, max(0.0, float(x)))


class PeristalticPump:
	"""One peristaltic pump: fast mode, pulsed slow mode, test runs."""

	def __init__(self, motor, name="pump",
					limits=(0.03, 0.2),
					fast_speed=0.5,
					pulse_on_s=5, pulse_off_s=55,
					continuous=False, level=0.5,
					kick_speed=0.0, kick_ms=400,
					info=None, restore=None,
					pwm_freq=PWM_FREQ_HZ):
		self.motor = motor
		self.name = name
		self.info_ = dict(info or {})  ## driver, head, role -- set by the circuit
		self.on_change = None          ## PumpSet hooks its save() in here

		## -- safety band and envelope ----------------------------------------
		self.slow_min_, self.slow_max_ = self.__band__(*limits)
		self.fast_speed_ = _unit(fast_speed)
		self.pulse_on_s_ = max(0, int(pulse_on_s))
		self.pulse_off_s_ = max(0, int(pulse_off_s))
		## Kick start: a short burst at a higher speed at the top of every ON
		## phase (or when a continuous pump starts), to break stiction. 0 = off.
		self.kick_speed_ = _unit(kick_speed)
		self.kick_ms_ = max(0, int(kick_ms))
		## continuous: "pulse mode" runs steadily instead of duty-cycling.
		## For heads that cannot tolerate stop/start dosing, e.g. the DFR0523.
		self.continuous_ = bool(continuous)

		## -- live state -------------------------------------------------------
		self.fast_ = False         ## fast mode engaged
		self.pulse_ = False        ## pulse mode engaged
		self.dir_ = +1             ## +1 forward, -1 reverse
		self.level_ = _unit(level) ## 0.0 - 1.0 position within the limits
		self.test_ = None          ## (speed, dir) while a test run is on
		self.phase_ = "idle"       ## "idle" | "on" | "off"
		self.ticks_ = 0            ## ticks elapsed in the current phase
		self.cycles_ = 0           ## completed pulse ON phases since boot
		self.verbose = False       ## keep False: printing from an IRQ is unsafe
		self.tick_errors_ = 0      ## timer callback failures, see __tick__
		self.tick_last_error_ = 0

		if pwm_freq is not None:
			self.set_pwm_freq(pwm_freq)
		if restore is not None:
			## before the first __apply__, so the first duty written is the
			## restored one and the pump does not blip through zero
			self.restore(restore)

		self.timer = Timer(-1)
		self.timer.init(period=PULSE_TICK_MS, mode=Timer.PERIODIC,
						callback=self.__tick__)
		self.__apply__()

	## -- change notification ---------------------------------------------------
	def __changed__(self):
		"""Called by every setter that changes saved state. Never raises."""
		cb = self.on_change
		if cb is not None:
			try:
				cb()
			except Exception:
				pass

	## -- limits (the safety band) ---------------------------------------------
	@staticmethod
	def __band__(low, high):
		low, high = _unit(low), _unit(high)
		if high < low:
			low, high = high, low
		return low, high

	def set_limits(self, low, high):
		"""Speed band the pulse mode may use. Survives a power cycle.

		The LEVEL is kept, so the same % lands at the same place in the new
		band -- that is how the host's calibration rescales a pump.
		"""
		self.slow_min_, self.slow_max_ = self.__band__(low, high)
		self.__apply__()
		self.__changed__()
		return (self.slow_min_, self.slow_max_)

	def limits(self):
		return (self.slow_min_, self.slow_max_)

	## Older name, still used by host code and Thonny habits.
	set_slow_limits = set_limits
	slow_limits = limits

	## -- envelope ----------------------------------------------------------------
	def set_fast_speed(self, speed):
		"""Speed used by fast mode. Clamped to 0.0 - 1.0."""
		self.fast_speed_ = _unit(speed)
		self.__apply__()
		self.__changed__()
		return self.fast_speed_

	def fast_speed(self):
		return self.fast_speed_

	def set_pwm_freq(self, hz):
		"""Change the motor PWM frequency. Default is DCMotor's 10 Hz."""
		hz = int(hz)
		self.motor.fwdpin.freq(hz)
		self.motor.revpin.freq(hz)
		self.__apply__()
		return hz

	def set_pulse_duty(self, on_s, off_s):
		"""Seconds running and seconds idle per pulse cycle."""
		self.pulse_on_s_ = max(0, int(on_s))
		self.pulse_off_s_ = max(0, int(off_s))
		self.ticks_ = 0
		self.__changed__()
		return (self.pulse_on_s_, self.pulse_off_s_)

	def pulse_duty(self):
		return (self.pulse_on_s_, self.pulse_off_s_)

	def set_kick(self, speed, ms=400):
		"""Speed and duration of the stiction kick at the start of each burst.

		set_kick(0) disables it. Not saved: the circuit sets it per driver.
		"""
		self.kick_speed_ = _unit(speed)
		self.kick_ms_ = max(0, int(ms))
		return (self.kick_speed_, self.kick_ms_)

	def kick(self):
		return (self.kick_speed_, self.kick_ms_)

	def set_continuous(self, flag):
		"""True: slow mode runs steadily. False: slow mode duty-cycles."""
		self.continuous_ = bool(flag)
		if self.pulse_:
			self.phase_ = "on"
			self.ticks_ = 0
		self.__apply__()
		self.__changed__()
		return self.continuous_

	def is_continuous(self):
		return self.continuous_

	## -- direction ---------------------------------------------------------------
	def set_direction(self, direction):
		"""+1 forward, -1 reverse. Survives a power cycle.

		A pump that is running when its direction actually changes is stopped
		first: reversing a loaded head mid-run slams the bridge. Start it again
		afterwards.
		"""
		d = -1 if int(direction) < 0 else +1
		if d != self.dir_:
			if self.fast_ or self.pulse_:
				self.fast_ = False
				self.pulse_ = False
				self.phase_ = "idle"
				self.ticks_ = 0
			self.motor.release()
			self.dir_ = d
			self.__apply__()
			self.__changed__()
		return self.dir_

	def direction(self):
		return self.dir_

	## -- speed within the limits ---------------------------------------------------
	def set_level(self, level):
		"""Position within the limits, 0.0 (slowest) to 1.0 (fastest)."""
		self.level_ = _unit(level)
		self.__apply__()
		self.__changed__()
		return self.level_

	def set_percent(self, pct):
		"""Same as set_level but takes 0 - 100."""
		return self.set_level(float(pct) / 100.0)

	def level(self):
		return self.level_

	def percent(self):
		return int(round(self.level_ * 100))

	def slow_speed(self):
		"""Actual unit speed the pulse mode will use at the current level."""
		return self.slow_min_ + (self.slow_max_ - self.slow_min_) * self.level_

	def set_slow_speed(self, unit_speed):
		"""Set the slow-mode speed as a unit speed; clamped into the limits."""
		span = self.slow_max_ - self.slow_min_
		if span <= 0:
			return self.set_level(0.0)
		return self.set_level((float(unit_speed) - self.slow_min_) / span)

	def speed_up(self, step=0.05):
		return self.set_level(self.level_ + step)

	def speed_down(self, step=0.05):
		return self.set_level(self.level_ - step)

	## -- modes -------------------------------------------------------------------
	def fast_on(self):
		self.fast_ = True
		self.__apply__()
		self.__changed__()
		return True

	def fast_off(self):
		self.fast_ = False
		self.__apply__()
		self.__changed__()
		return False

	def set_fast(self, on):
		return self.fast_on() if on else self.fast_off()

	def toggle_fast(self):
		return self.set_fast(not self.fast_)

	def is_fast(self):
		return self.fast_

	def pulse_on(self):
		"""Start the pulse cycle at the beginning of an ON phase."""
		self.pulse_ = True
		self.phase_ = "on"
		self.ticks_ = 0
		self.__apply__()
		self.__changed__()
		return True

	def pulse_off(self):
		self.pulse_ = False
		self.phase_ = "idle"
		self.ticks_ = 0
		self.__apply__()
		self.__changed__()
		return False

	def set_pulse(self, on):
		return self.pulse_on() if on else self.pulse_off()

	def toggle_pulse(self):
		return self.set_pulse(not self.pulse_)

	def is_pulse(self):
		return self.pulse_

	def stop(self):
		"""Everything off, test run included. The safe state."""
		self.test_ = None
		self.fast_ = False
		self.pulse_ = False
		self.phase_ = "idle"
		self.ticks_ = 0
		self.__apply__()
		self.__changed__()

	## -- test runs (bench wiring checks) --------------------------------------------
	def run_test(self, speed, direction=+1):
		"""Run at `speed` in `direction` until stop_test(). Not saved.

		Overrides fast and pulse mode while it lasts; they resume afterwards.
		Not clamped to the limits -- it is for checking a channel turns at all.
		"""
		d = -1 if int(direction) < 0 else +1
		if self.test_ is not None and self.test_[1] != d:
			self.motor.release()           ## no hard reversal under load
		self.test_ = (_unit(speed), d)
		self.__apply__()
		return self.test_

	def stop_test(self):
		self.test_ = None
		self.motor.release()
		self.__apply__()
		return True

	def is_testing(self):
		return self.test_ is not None

	## -- priming -------------------------------------------------------------------
	def prime_start(self, speed=None):
		"""Begin priming at `speed` (default 1.0) and return immediately.

		The host times it. Same as run_test in the saved direction.
		"""
		return self.run_test(1.0 if speed is None else speed, self.dir_)

	def prime_stop(self):
		"""End priming; whatever mode was running carries on."""
		return self.stop_test()

	## -- introspection -------------------------------------------------------------
	## No __repr__ on purpose: Handshake.obj_list() discovers globals by looking
	## for "object" in str(value), so a custom repr would hide this pump from the
	## host. Use state() instead.
	def state(self):
		return {"name": self.name,
				"mode": self.mode(),
				"fast": self.fast_,
				"pulse": self.pulse_,
				"phase": self.phase_,
				"level": round(self.level_, 3),
				"percent": self.percent(),
				"speed": round(self.speed(), 4),
				"fast_speed": self.fast_speed_,
				"limits": (self.slow_min_, self.slow_max_),
				"slow_limits": (self.slow_min_, self.slow_max_),
				"pulse_duty": (self.pulse_on_s_, self.pulse_off_s_),
				"continuous": self.continuous_,
				"kick": (self.kick_speed_, self.kick_ms_),
				"tick_errors": self.tick_errors_,
				"cycles": self.cycles_,
				"dir": self.dir_,
				"test": self.test_}

	def info(self):
		"""What this pump is: name, driver, head, role, limits."""
		d = dict(self.info_)
		d["name"] = self.name
		d["limits"] = (self.slow_min_, self.slow_max_)
		return d

	def mode(self):
		if self.test_ is not None:
			return "test"
		if self.fast_:
			return "fast"
		if self.pulse_:
			return "slow" if self.continuous_ else "pulse"
		return "idle"

	def speed(self):
		"""Unit speed being written to the motor right now (magnitude)."""
		if self.test_ is not None:
			return self.test_[0]
		if self.fast_:
			return self.fast_speed_
		if self.pulse_ and (self.continuous_ or self.phase_ == "on"):
			return self.slow_speed()
		return 0.0

	def running(self):
		return self.speed() > 0.0

	def seconds_left(self):
		"""Seconds remaining in the current pulse phase. 0 when not pulsing."""
		if not self.pulse_ or self.continuous_:
			return 0
		total = self.pulse_on_s_ if self.phase_ == "on" else self.pulse_off_s_
		return max(0, total - int(self.ticks_ * PULSE_TICK_MS / 1000))

	## -- internals -------------------------------------------------------------
	def __kicking__(self):
		return (not self.fast_ and self.pulse_ and self.phase_ == "on"
				and self.kick_speed_ > 0
				and self.ticks_ * PULSE_TICK_MS < self.kick_ms_)

	def __apply__(self):
		"""Push the resolved speed and direction to the motor.

		Test overrides fast, fast overrides pulse.
		"""
		if self.test_ is not None:
			speed, d = self.test_
		else:
			speed, d = self.speed(), self.dir_
			if speed > 0 and self.__kicking__() and self.kick_speed_ > speed:
				speed = self.kick_speed_
		if speed <= 0.0:
			self.motor.release()
			self.motor.speed_ = 0.0
		elif d < 0:
			self.motor.rev(speed)
		else:
			self.motor.fwd(speed)

	def __tick__(self, _timer):
		"""Soft-IRQ: advance the pulse cycle. MUST NOT RAISE, MUST NOT PRINT.

		This is the single most dangerous function in the firmware. It runs from
		a soft timer, and MicroPython prints a traceback when a timer callback
		raises. That traceback goes to USB CDC -- which the host only drains
		while it is running a command over the raw REPL. Once the CDC buffer
		fills, the next write BLOCKS INSIDE THIS CALLBACK and the interpreter
		stops: the board hangs, hard.

		So everything is swallowed. Failures are counted and surfaced through
		state(), which the host can read, instead of being printed where nobody
		is listening.
		"""
		try:
			self.__tick_body__()
		except Exception:
			## deliberately bare: no print, no re-raise, no traceback
			self.tick_errors_ += 1
			self.tick_last_error_ = 1

	def __tick_body__(self):
		if not self.pulse_ or self.fast_ or self.test_ is not None:
			return
		kick_end = self.kick_speed_ > 0 and self.phase_ == "on" and \
					self.ticks_ * PULSE_TICK_MS < self.kick_ms_
		if self.continuous_:
			## Only the kick window needs ticking. Before 9 Dec this returned
			## straight away, so a continuous pump's kick never expired and the
			## air pump ran its whole slow mode at the kick speed.
			if kick_end:
				self.ticks_ += 1
				if self.ticks_ * PULSE_TICK_MS >= self.kick_ms_:
					self.__apply__()
			return
		self.ticks_ += 1
		elapsed_s = self.ticks_ * PULSE_TICK_MS / 1000
		## the kick expires mid-phase, so the speed has to be rewritten
		if kick_end and self.ticks_ * PULSE_TICK_MS >= self.kick_ms_:
			self.__apply__()

		if self.phase_ == "on" and elapsed_s >= self.pulse_on_s_:
			self.phase_ = "off"
			self.ticks_ = 0
			self.cycles_ += 1
			self.__apply__()
		elif self.phase_ == "off" and elapsed_s >= self.pulse_off_s_:
			self.phase_ = "on"
			self.ticks_ = 0
			self.__apply__()

	def snapshot(self):
		"""What has to survive a restart: last set state and the limits."""
		return {"fast": self.fast_,
				"pulse": self.pulse_,
				"level": round(self.level_, 4),
				"dir": self.dir_,
				"fast_speed": round(self.fast_speed_, 4),
				"limits": (round(self.slow_min_, 4), round(self.slow_max_, 4)),
				"duty": (self.pulse_on_s_, self.pulse_off_s_),
				"continuous": self.continuous_}

	def restore(self, snap):
		"""Reinstate a snapshot dict. Missing keys keep the built defaults.

		Never raises on a malformed one: every field is tried on its own and a
		bad field is skipped. Values are clamped, so a corrupt file cannot
		command a speed outside 0 - 1 or a level outside the limits.
		"""
		if not isinstance(snap, dict):
			return False
		ok = True
		try:
			if "limits" in snap:
				self.slow_min_, self.slow_max_ = self.__band__(*snap["limits"])
		except Exception:
			ok = False
		for key, fn in (("fast_speed", lambda v: setattr(self, "fast_speed_", _unit(v))),
						("level", lambda v: setattr(self, "level_", _unit(v))),
						("dir", lambda v: setattr(self, "dir_", -1 if int(v) < 0 else 1)),
						("continuous", lambda v: setattr(self, "continuous_", bool(v))),
						("fast", lambda v: setattr(self, "fast_", bool(v))),
						("pulse", lambda v: setattr(self, "pulse_", bool(v)))):
			if key in snap:
				try:
					fn(snap[key])
				except Exception:
					ok = False
		try:
			if "duty" in snap:
				on_s, off_s = snap["duty"]
				self.pulse_on_s_, self.pulse_off_s_ = max(0, int(on_s)), max(0, int(off_s))
		except Exception:
			ok = False
		self.phase_ = "on" if self.pulse_ else "idle"
		self.ticks_ = 0
		return ok

	def tick_errors(self):
		"""How many times the timer callback has failed since boot."""
		return self.tick_errors_

	def deinit(self):
		self.timer.deinit()
		self.stop()


class PumpSet:
	"""The pumps on one board, addressed by number, plus the board's buzzer.

	The host needs only this object: every verb, the wire protocol, the
	buzzer and the board's description (info()) are reachable through it.

	    pumpset.command("PUMP 1 POWER ON", beep_ms=35)
	    pumpset.set_direction(2, -1)
	    pumpset.run_test(None, 0.2, +1)          ## every pump on the board
	    pumpset.info()

	POWER maps to fast mode, PULSE to the pulsed slow mode, SPEED to the level
	inside the limits. LIMIT is keypad UI feedback and is ignored.
	"""

	def __init__(self, pumps, buzzer=None, info=None, persist=True,
					state_file=STATE_FILE):
		## pumps: dict {1: pump1, 2: pump2}
		self.pumps = pumps
		self.buzzer = buzzer
		self.info_ = dict(info or {})
		self.state_file = state_file
		self.persist = persist
		self._written = None
		## Seed the diff with what is on the board now, so building the set
		## does not rewrite the file, and hook every pump's change callback.
		if persist:
			self._written = self.snapshot()
		for pump in pumps.values():
			pump.on_change = self.save

	def __getitem__(self, n):
		return self.pumps[n]

	def get(self, n):
		return self.pumps.get(n)

	def numbers(self):
		return sorted(self.pumps)

	def info(self):
		"""Board description for the host: circuit, rig, buzzer and pumps."""
		d = dict(self.info_)
		d["buzzer"] = self.buzzer is not None
		d["pumps"] = dict((n, p.info()) for n, p in self.pumps.items())
		return d

	## -- buzzer -------------------------------------------------------------------
	def beep(self, ms=35):
		"""Blip the board buzzer. False when the board has none.

		Blocks for `ms` -- do not call it from a timer callback.
		"""
		if self.buzzer is None or not ms:
			return False
		try:
			self.buzzer.tick(int(ms))
			return True
		except Exception:
			return False

	## -- wire protocol -------------------------------------------------------------
	def command(self, line, beep_ms=0):
		"""Apply one keypad wire line. Returns the pump's state, or None.

		beep_ms > 0 blips the buzzer after a line that was applied, in the same
		serial round trip.
		"""
		parts = str(line).strip().upper().split()
		if len(parts) != 4 or parts[0] != "PUMP":
			return None
		try:
			n = int(parts[1])
		except ValueError:
			return None
		pump = self.pumps.get(n)
		if pump is None:
			return None

		verb, arg = parts[2], parts[3]
		if verb == "POWER":
			pump.set_fast(arg == "ON")
		elif verb == "PULSE":
			pump.set_pulse(arg == "ON")
		elif verb == "SPEED":
			try:
				pump.set_percent(int(arg))
			except ValueError:
				return None
		elif verb == "LIMIT":
			return pump.state()          ## UI only, nothing to do
		else:
			return None
		self.beep(beep_ms)
		return pump.state()

	def commands(self, lines, beep_ms=0):
		"""Apply a list of wire lines, e.g. everything the keypad had queued."""
		out = [self.command(line) for line in (lines or [])]
		self.beep(beep_ms)
		return out

	## -- per pump -------------------------------------------------------------------
	def set_limits(self, n, low, high):
		pump = self.pumps.get(n)
		return None if pump is None else pump.set_limits(low, high)

	def set_direction(self, n, direction):
		pump = self.pumps.get(n)
		return None if pump is None else pump.set_direction(direction)

	def run_test(self, n, speed, direction=+1):
		"""Test-run pump `n`, or every pump on the board when n is None."""
		targets = self.pumps.values() if n is None else [self.pumps.get(n)]
		return [p.run_test(speed, direction) for p in targets if p is not None]

	def stop_test(self, n=None):
		targets = self.pumps.values() if n is None else [self.pumps.get(n)]
		return [p.stop_test() for p in targets if p is not None]

	## -- broadcast ---------------------------------------------------------------
	def stop_all(self, beep_ms=0):
		for pump in self.pumps.values():
			pump.stop()
		self.beep(beep_ms)

	def set_fast_speed(self, speed):
		return [p.set_fast_speed(speed) for p in self.pumps.values()]

	def set_slow_limits(self, low, high):
		return [p.set_limits(low, high) for p in self.pumps.values()]

	def set_pulse_duty(self, on_s, off_s):
		return [p.set_pulse_duty(on_s, off_s) for p in self.pumps.values()]

	def set_kick(self, speed, ms=400):
		"""Stiction kick on every pump. Before 9 Dec this set it on the set
		object itself, so it never reached a pump."""
		return [p.set_kick(speed, ms) for p in self.pumps.values()]

	def set_continuous(self, flag):
		return [p.set_continuous(flag) for p in self.pumps.values()]

	def state(self):
		return dict((n, p.state()) for n, p in self.pumps.items())

	## -- surviving a restart -------------------------------------------------
	def snapshot(self):
		return dict((n, p.snapshot()) for n, p in self.pumps.items())

	def save(self):
		"""Persist the last set state. No write when nothing changed."""
		if not self.persist:
			return False
		snap = self.snapshot()
		if snap == self._written:
			return False
		if _write_state_file(snap, self.state_file):
			self._written = snap
			return True
		return False

	def forget(self):
		"""Discard the saved state; the next build starts from defaults."""
		self._written = None
		return _write_state_file({}, self.state_file)

	def deinit(self):
		"""Stop the timers and release PIO drivers. Does NOT stop the pumps.

		Used when main.py is re-run: the old objects must release their timers
		(and the DFR0523's PIO state machine), but hardware PWM keeps the
		DRV8833 pumps running through the rebuild -- a perfusion should not
		stutter because the host restarted.
		"""
		for pump in self.pumps.values():
			pump.on_change = None
			try:
				pump.timer.deinit()
			except Exception:
				pass
			deinit = getattr(pump.motor, "deinit", None)
			if deinit is not None:
				try:
					deinit()
				except Exception:
					pass
