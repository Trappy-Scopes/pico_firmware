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
## These are ORDINARY peristaltic pumps: fast mode and pulsed slow mode.
## Cleaning is a host-side script now.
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

from pico_firmware.actuators import pumprig

## EVERY pin this circuit touches is declared here and nowhere else.
pins = {"buzzer": 17,
		"airpump": {"ppm": 22},
		"board1": {"ain1":  2, "ain2":  3, "bin1":  5, "bin2":  4, "slp":  7},
		"board2": {"ain1": 10, "ain2": 11, "bin1": 13, "bin2": 12, "slp": 14}}

## RIG tags every pump name on this board (pump1_4ch, airpump_4ch).
RIG = "4ch"

## Default pump head for this circuit. The head a board actually has goes in
## that board's board.py -- pump_heads = "vendor-model" (all channels) or
## {1: "...", 2: "..."} -- see pumprig.board_heads(). Part of each pump's
## identity on the host (shelf + calibration), so set it before calibrating.
HEAD = "unknown"

## Default safety band, used until the host sets its own. No speeds or
## directions here: the board restores the last state it was set to.
LIMITS = (0.03, 0.20)

## 9 Dec 2026: routes()/set_reverse() removed; direction is pump state.
## AI Generated (Claude).
PUMPS = {1: {"driver": "drv8833", "board": "board1", "ch": 0, "head": HEAD},
		 2: {"driver": "drv8833", "board": "board1", "ch": 1, "head": HEAD},
		 3: {"driver": "drv8833", "board": "board2", "ch": 0, "head": HEAD},
		 4: {"driver": "drv8833", "board": "board2", "ch": 1, "head": HEAD},
		 ## DFR0523 aerator on GP22, PIO state machine 0
		 5: {"driver": "dfr0523", "pin": "airpump", "sm": 0}}

pumprig.build(globals(), RIG, "4ch_drv8833_pumpctrl", pins, PUMPS, limits=LIMITS)
pumprig.report(pumpset, pins)
