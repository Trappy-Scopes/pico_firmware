## 8ch_drv8833_pumpctrl
##
## Eight peristaltic pumps on four Adafruit DRV8833 breakouts, plus a DFRobot
## DFR0523 on its own PIO-driven PPM line.
##
## ORDINARY peristaltic pumps: fast mode and pulsed slow mode, same as the
## Kitronik rig. Cleaning is a host-side script now (actuators/pumps/cleaning.py
## in trappyscopes), built on test runs.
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

from pico_firmware.actuators import pumprig

## EVERY pin this circuit touches is declared here and nowhere else.
pins = {"buzzer": 4,
		"airpump": {"ppm": 28},
		"board1": {"ain1":  6, "ain2":  7, "bin1":  9, "bin2":  8, "slp": 10},
		"board2": {"ain1": 12, "ain2": 13, "bin1": 15, "bin2": 14, "slp": 11},
		"board3": {"ain1": 27, "ain2": 26, "bin1": 20, "bin2": 21, "slp":  5},
		"board4": {"ain1": 19, "ain2": 18, "bin1": 16, "bin2": 17, "slp": 22}}

## RIG tags every pump name on this board (pump1_8ch, airpump_8ch), so pumps
## from several Picos never share a name on the host. The NUMBERS in pumpset
## are per board, because the wire protocol addresses one board at a time.
RIG = "8ch"

## Default pump head for this circuit. The head a board actually has goes in
## that board's board.py -- pump_heads = "vendor-model" (all channels) or
## {1: "...", 2: "..."} -- see pumprig.board_heads(). Part of each pump's
## identity on the host (shelf + calibration), so set it before calibrating.
HEAD = "unknown"

## Default safety band for the pulse speed, used until the host sets its own
## (set_limits survives a power cycle). No speeds, directions or durations are
## stored here: the board restores the last state it was set to.
LIMITS = (0.03, 0.20)

## No channel aliasing: the 1 Dec 2026 PUMP_ROUTE patch (5->6, 7->8) and the
## pin-swap set_reverse() were removed on 9 Dec 2026 for the rewiring. Direction
## is pump state now: pumpset.set_direction(n, -1). AI Generated (Claude).
PUMPS = {1: {"driver": "drv8833", "board": "board1", "ch": 0, "head": HEAD},
		 2: {"driver": "drv8833", "board": "board1", "ch": 1, "head": HEAD},
		 3: {"driver": "drv8833", "board": "board2", "ch": 0, "head": HEAD},
		 4: {"driver": "drv8833", "board": "board2", "ch": 1, "head": HEAD},
		 5: {"driver": "drv8833", "board": "board3", "ch": 0, "head": HEAD},
		 6: {"driver": "drv8833", "board": "board3", "ch": 1, "head": HEAD},
		 7: {"driver": "drv8833", "board": "board4", "ch": 0, "head": HEAD},
		 8: {"driver": "drv8833", "board": "board4", "ch": 1, "head": HEAD},
		 ## DFR0523 aerator on GP28 via PIO (no PWM slice left), state machine 0
		 9: {"driver": "dfr0523", "pin": "airpump", "sm": 0}}

## main.py runs on every connect, so this file is re-executed often.
## pumprig.build() retires the previous build's timers and PIO state machine
## first; PWM outputs are untouched, so a perfusion does not stutter.
pumprig.build(globals(), RIG, "8ch_drv8833_pumpctrl", pins, PUMPS, limits=LIMITS)
pumprig.report(pumpset, pins)
