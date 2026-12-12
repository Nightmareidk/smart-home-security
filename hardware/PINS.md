# Pin map

To be filled in during Phase 0. Fill in the pin numbers once the boards are on the table.

Rules to remember:

- Analog sensors (MQ-2, soil sensors, the microphone) must go on ADC1 pins on the ESP32-S3, and
  the same idea on the C3: pins that still work when Wi-Fi is on.
- The T-Display S3 uses many pins for its screen, so only about 12 are free. The fingerprint sensor
  needs 2 and a 4x4 keypad needs 8. A 3x4 keypad needs 7.
- Keep high-power parts (lock, pump, humidifier, heater) on relays with their own power supply.

**13 December 2026:** the room sensors moved to one ESP32-S3-CAM board with an INMP441 microphone. Its wiring, and the
door drawing points to check, are in [docs/TEAM_NOTES.md](../docs/TEAM_NOTES.md). The C3 table below is the old plan.

## Door node (ESP32-S3 T-Display)

| Part | Pins | Pin numbers |
|---|---|---|
| Fingerprint AS608 | 2 (serial) | proposed: 44 (from the sensor's TX) and 43 |
| Keypad | 7 or 8 | proposed 3 x 4: rows 10, 11, 12, 13, columns 16, 17, 18 |
| Lock relay | 1 | proposed: 1 |
| Buzzer | 1 | proposed: 2 |

The door sketch is written (`firmware/door-node/`). The numbers are PROPOSED: the team's Proteus file shows the parts but not
which pin each wire goes to in a form I could read, so please check them against the drawing and edit `config.h` if they differ.

## Plant node (ESP32-C3 Super Mini)

PROPOSED numbers, the same as `firmware/plant-node/plant-node.ino`. They fit: 12 of the 13 usable pins. The four analog
sensors are on ADC1 (GPIO 0 to 4), which keeps working with Wi-Fi on. Change them in the sketch if the wiring differs.

| Part | Pins | Pin numbers |
|---|---|---|
| BME680 | 2 (I2C) | SDA 8, SCL 9 |
| Soil sensor 1 and 2 | 2 (analog) | 0 and 1 |
| MQ-2 (analog output) | 1 (analog) | 2 |
| MAX9814 microphone | 1 (analog) | 3 |
| Flame sensor (digital output) | 1 | 4 |
| Light relay | 1 | 5 |
| Grow light relay | 1 | 6 |
| Pump relay | 1 | 7 |
| Fan relay | 1 | 10 |
| Humidifier relay | 1 | 20 |
