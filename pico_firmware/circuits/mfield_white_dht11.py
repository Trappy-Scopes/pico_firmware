## Mfield field unit (picof): one white LED (constant-current), DHT11, status beacon.
## Same pins and objects as the circuit running on picof (2026-12-18), a local
## edit of 4ch_voltctrl_pwm_v1_proto.

## Pin assignements
pins = {"ch": {"white": 9},
		"sensor1": 15,
		"sensor2": 7,
		"beacon" : 14
}


## Device initalization
from pico_firmware.beacon import Beacon
beacon = Beacon(pins["beacon"])
status = beacon.devicestatus

from pico_firmware.actuators.lights.channels.pwm_cc_channel import PwmCCchannel

white = PwmCCchannel(pins["ch"]["white"])


from pico_firmware.sensors.tandhsensor import TandHSensor
tandh = TandHSensor(pins["sensor1"], "dh11")
status("busy")
