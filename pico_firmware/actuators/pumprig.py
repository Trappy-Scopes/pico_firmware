## pumprig.py -- build one pump board from its circuit's tables.
##
## Every pump circuit (2ch Kitronik, 4ch and 8ch DRV8833) is now just a table:
## which pins, which driver behind each pump number, which head, and the
## default safety limits. This file turns that table into the pumps, the
## board's PumpSet and its buzzer, and binds them as module-level names so
## Handshake.obj_list() shows them to the host:
##
##     pump1_8ch ... pump8_8ch, airpump_8ch, pumpset, buzzer
##
## The host needs only `pumpset`: pumpset.info() describes the board and every
## pump, pumpset.beep() is the buzzer, and every verb is reachable through it.
##
## Nothing here stores speeds or directions as constants. The last state each
## pump was set to (and its limits) is restored from pumpstate.txt; everything
## else is the host's to push.
##
## 9 Dec 2026. AI Generated (Claude).

from pico_firmware.actuators.peristaltic import (PeristalticPump, PumpSet,
												_read_state_file)

LIMITS = (0.03, 0.20)      ## default safety band for a peristaltic head on a
                           ## DC driver, used until the host sets its own


def _uid():
	try:
		import machine
		import ubinascii
		return ubinascii.hexlify(machine.unique_id()).decode()
	except Exception:
		return None


def _retire(g):
	"""Release the previous build's timers and PIO, if main.py is re-run."""
	prev = g.get("pumpset")
	if prev is not None:
		try:
			prev.deinit()
		except Exception as e:
			print("pumprig: previous pumpset deinit failed -- {}".format(e))


def _motor(spec, pins, boards):
	"""The driver object for one DC pump spec."""
	drv = spec["driver"]
	if drv == "drv8833":
		key = spec["board"]
		if key not in boards:
			from pico_firmware.controllers.adafruit_drv8833 import DRV8833
			p = pins[key]
			boards[key] = DRV8833(p["ain1"], p["ain2"], p["bin1"], p["bin2"], p["slp"])
		return boards[key].motors[spec["ch"]]
	if drv == "kitronik":
		from pico_firmware.actuators.dcmotor import DCMotor
		p = pins[spec["motor"]]
		return DCMotor(p["fwd"], p["rev"])
	raise ValueError("pumprig: unknown driver {!r}".format(drv))


def board_heads(pumps, heads=None):
	"""The heads THIS board has fitted, from board.py, over the circuit's
	defaults. The circuit file is shared by every board of its kind; which
	head sits on which channel belongs to the board, so it lives in board.py
	(which a wipe keeps, and configure board edits):

	    pump_heads = "wellman-xyz"                    ## every peristaltic channel
	    pump_heads = {1: "wellman-xyz", 4: "other"}   ## per pump number

	The air pump (dfr0523) keeps its own head. Returns a new pumps dict.
	10 Dec 2026, AI Generated (Claude)."""
	if heads is None:
		try:
			import board as _board
			heads = getattr(_board, "pump_heads", None)
		except ImportError:
			heads = None
	if not heads:
		return pumps
	out = {}
	for n, spec in pumps.items():
		spec = dict(spec)
		if spec.get("driver") != "dfr0523":
			head = heads.get(n) if isinstance(heads, dict) else heads
			if head:
				spec["head"] = str(head)
		out[n] = spec
	return out


def build(g, rig, circuit, pins, pumps, limits=LIMITS):
	"""Build the board and bind its names into `g` (the circuit's globals()).

	pumps: {number: spec}. A spec is a dict with
	    driver  "drv8833" (board, ch) | "kitronik" (motor) | "dfr0523" (pin key)
	    head    vendor/model of the pump head, e.g. "wellman-..."
	    role    "pump" (default) or "air"
	    limits  optional per-pump default band
	Returns the PumpSet.
	"""
	_retire(g)
	pumps = board_heads(pumps)
	saved = _read_state_file()
	boards = {}
	built = {}
	names = {}
	for n in sorted(pumps):
		spec = pumps[n]
		if spec["driver"] == "dfr0523":
			from pico_firmware.actuators.dfrpump import make_dfr_pump
			kw = {}
			if "head" in spec:
				kw["head"] = spec["head"]
			if "limits" in spec:
				kw["limits"] = spec["limits"]
			name = "airpump_" + rig
			pump = make_dfr_pump(pins[spec.get("pin", "airpump")]["ppm"], n=n,
								name=name, sm_id=spec.get("sm", 0),
								restore=saved.get(n), **kw)
		else:
			name = "pump{}_{}".format(n, rig)
			info = {"driver": spec["driver"], "head": spec.get("head", "unknown"),
					"role": spec.get("role", "pump")}
			for key in ("board", "ch", "motor"):
				if key in spec:
					info[key] = spec[key]
			pump = PeristalticPump(_motor(spec, pins, boards), name=name,
									limits=spec.get("limits", limits),
									info=info, restore=saved.get(n))
		built[n] = pump
		names[name] = pump

	buzzer = None
	if pins.get("buzzer") is not None:
		from pico_firmware.actuators.dumbbeacon import DumbBeacon
		buzzer = DumbBeacon(pins["buzzer"])

	pumpset = PumpSet(built, buzzer=buzzer,
						info={"circuit": circuit, "rig": rig, "uid": _uid()})
	names["pumpset"] = pumpset
	names["buzzer"] = buzzer
	for key, value in names.items():
		g[key] = value
	return pumpset


def report(pumpset, pins):
	"""One-screen summary printed at the end of a circuit."""
	info = pumpset.info()
	print("{} : {} pumps on rig {}, pumpset ready".format(
			info["circuit"], len(info["pumps"]), info["rig"]))
	for n in sorted(info["pumps"]):
		p = info["pumps"][n]
		print("  {:>2} {:<12} {:<9} {:<18} limits {}-{}  dir {:+d}  {}".format(
				n, p["name"], p["driver"], p.get("head", "?"),
				p["limits"][0], p["limits"][1],
				pumpset[n].direction(), pumpset[n].mode()))
	print("  buzzer GP{}".format(pins.get("buzzer")))
