## adafruit_drv8833.py -- Adafruit DRV8833 dual H-bridge breakout.
## https://learn.adafruit.com/adafruit-drv8833-dc-stepper-motor-driver-breakout-board
## One board = two DCMotors (A and B channels) + one nSLEEP enable pin.

from machine import Pin

from pico_firmware.actuators.dcmotor import DCMotor

class DRV8833:

	def __init__(self, ain1, ain2, bin1, bin2, sleep):
		self.motors = [DCMotor(ain1, ain2), DCMotor(bin1, bin2)]

		self.sleep = Pin(sleep, Pin.OUT)

		## Enable board
		self.sleep.on()