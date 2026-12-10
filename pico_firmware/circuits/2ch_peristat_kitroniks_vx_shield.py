## 2ch_peristat_kitroniks_vx_shield
##
## Two peristaltic pumps on the Kitronik Compact Motor Driver shield, plus a
## DFRobot DFR0523 aerator:
##   pump1_2ch, pump2_2ch -- Kitronik shield (GP2/3, GP6/7)
##   airpump_2ch          -- DFR0523, PPM on GP1, own 5-6 V supply, pump number 3
##
## The board is a table now: pins, RIG, the head on each channel and the
## default safety limits. pumprig.build() makes the pumps, the PumpSet and the
## buzzer; the board restores the last state each pump was set to. The host
## drives everything through `pumpset`. 9 Dec 2026. AI Generated (Claude).
##
## Kitronik Compact Motor Driver shield for Pico
## https://resources.kitronik.co.uk/pdf/5331-compact-motor-driver-raspberry-pi-pico-datasheet.pdf
## The buzzer is on GP27 (header pin 32), with AGND on pin 33 next to it.
## GP26 is the potentiometer (ADC0), so this takes ADC1 and leaves ADC2 free.
##
## NOTE: delete the hardcoded `# cid : 3` block in pico_firmware/main.py before
## using this file -- otherwise that block builds motor1/motor2 on these same
## pins first and this circuit re-PWMs them.

from pico_firmware.actuators import pumprig

## EVERY pin this circuit touches is declared here and nowhere else.
pins = {"buzzer": 27,
		"airpump": {"ppm": 1},
		"m1": {"fwd": 2, "rev": 3},
		"m2": {"fwd": 6, "rev": 7},
		"potentiometer": 26}

## RIG tags every pump name on this board (pump1_2ch, airpump_2ch).
RIG = "2ch"

## Default pump head for this circuit. The head a board actually has goes in
## that board's board.py -- pump_heads = "vendor-model" (all channels) or
## {1: "...", 2: "..."} -- see pumprig.board_heads(). Part of each pump's
## identity on the host (shelf + calibration), so set it before calibrating.
HEAD = "unknown"

## Default safety band, used until the host sets its own.
LIMITS = (0.03, 0.20)

PUMPS = {1: {"driver": "kitronik", "motor": "m1", "head": HEAD},
		 2: {"driver": "kitronik", "motor": "m2", "head": HEAD},
		 3: {"driver": "dfr0523", "pin": "airpump", "sm": 0}}

pumprig.build(globals(), RIG, "2ch_peristat_kitroniks_vx_shield", pins, PUMPS,
				limits=LIMITS)
pumprig.report(pumpset, pins)
