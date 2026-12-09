## dfrpump.py -- the air pump: one DFRobot DFR0523, built the same way on
## every rig.
##
## This head does aeration, not perfusion, so it is called `airpump` at module
## level on all three circuits. Its pump NUMBER differs per board (3 on the
## Kitronik, 5 on the 4-channel, 9 on the 8-channel) because that depends on
## how many DRV8833 channels sit in front of it, but the name does not -- host
## code that wants the aerator asks for `airpump`, never for a number.
##
## Both rigs carry a DFR0523 for aeration: the Kitronik 2-channel board and the
## 8-channel DRV8833 board. They used to build it two different ways, with two
## different envelopes, and only one of the two was right. This is the single
## definition both circuits now call.
##
## DRIVER: PIO by default, hardware PWM as a fallback.
##   The 8-channel board has no PWM channel left (8 motors x 2 pins = all 16),
##   so it must use PIO. The 2-channel board has slices to spare and either
##   works there -- it uses PIO too, so the two rigs run identical code.
##
## ENVELOPE: the 13 Aug 2026 values, which are the ones that actually turn the
## head. The DFR0523 has a torque floor at roughly unit speed 0.5: below it the
## head hums and the rotor does not move. That reads as a control fault and is
## not one. An earlier round wound these back to 0.275 / 0.10-0.30 / 0.15 under
## a comment claiming the figures had been halved -- it was closer to a quarter,
## and it sat under the floor, so the pump was commanded ON and delivering
## nothing. Do not lower these to reduce flow. Duty-cycle it instead
## (continuous=False + pulse_duty): same drive per revolution, fewer of them.
##
## Stalling has twice been traced to a physically damaged pump head rather than
## to the numbers. Check the head before retuning.

from pico_firmware.actuators.peristaltic import PeristalticPump

DFR_FAST_SPEED = 1.0
DFR_SLOW_MIN   = 0.45
DFR_SLOW_MAX   = 1.00
DFR_SLOW_START = 0.60      ## where the continuous rate sits on boot
DFR_KICK_SPEED = 1.0       ## break stiction at the start of every run
DFR_KICK_MS    = 1000


def make_dfr_driver(pin, sm_id=0, use_pio=True, **kw):
	"""The DFR0523 driver object alone, without a pump wrapped round it."""
	if use_pio:
		try:
			from pico_firmware.actuators.dfr0523_pio import DFR0523PIO
			return DFR0523PIO(pin, sm_id=sm_id, **kw)
		except Exception as e:
			print("dfrpump: PIO driver unavailable on GP{} ({}), "
					"falling back to hardware PWM".format(pin, e))
	from pico_firmware.actuators.dfr0523 import DFR0523
	return DFR0523(pin, **kw)


def make_dfr_pump(pin, n=3, name="airpump", sm_id=0, use_pio=True,
					restore=None, head="dfrobot-dfr0523",
					fast_speed=DFR_FAST_SPEED,
					limits=(DFR_SLOW_MIN, DFR_SLOW_MAX),
					slow_speed=DFR_SLOW_START,
					kick_speed=DFR_KICK_SPEED, kick_ms=DFR_KICK_MS,
					continuous=True):
	"""A PeristalticPump driving a DFR0523 on `pin`.

	continuous=True by default: this head is meant to trickle, not to be
	stop/start dosed, so its slow mode runs steadily instead of duty-cycling.

	Direction is pump state (pump.set_direction(-1)); the driver's own rev()
	sends the reverse PPM band. The `invert` knob of the driver is left False.
	9 Dec 2026: limits instead of slow_min/slow_max, info for the host.
	AI Generated (Claude).
	"""
	lo, hi = limits
	span = hi - lo
	level = 0.0 if span <= 0 else (float(slow_speed) - lo) / span
	return PeristalticPump(make_dfr_driver(pin, sm_id=sm_id, use_pio=use_pio),
							name=name or "pump{}".format(n),
							limits=limits, fast_speed=fast_speed,
							continuous=continuous, level=level,
							kick_speed=kick_speed, kick_ms=kick_ms,
							info={"driver": "dfr0523", "head": head,
									"role": "air", "pin": pin},
							restore=restore)
