# Team notes (13 December 2026)

For Arqam and anyone who continues the work. Read this first, then `docs/SIMULATION.md`.

## What changed

- The room sensors and the camera now go on **one ESP32-S3-CAM board**. The small ESP32-CAM does not have enough free
  pins, so it is now a spare.
- The microphone is now an **INMP441** (digital, three signal wires), not the MAX9814.
- The five relays are driven through a **PCF8574** pin expander.
- The room board was tried in the Mokxi online simulator: sensors, relays, pump time limit and the new microphone.
- The final report is written. It is kept outside this repository (ask Syed).

## Open the room board simulation

Open `simulator/mokxi/room_board.mokxi.json` in <https://app.mokxi.com>, or copy the link in
`simulator/mokxi/room_board_link.txt` into the browser. Press **Run**.

- Clap switch: click the microphone, keep **sound** on "tone" and set **level** to 110. The light relay switches while
  the loud tone plays. At level 70 it must stay off.
- The simulator is very slow with the microphone. Give it a minute.
- Relay and pump commands: type them in the serial box, for example `home/actuator/pump/command {"action": "on"}`.

If you change the code or the wiring, edit `room_board_test.ino`, `mic_level.h` or `diagram.json` and run
`python simulator/mokxi/build.py`.

## Room board wiring (ESP32-S3-CAM)

| Part | Board pin |
|---|---|
| DHT22 | 21 |
| Soil sensor 1 / 2 | 3 / 2 |
| Flame sensor | 39 |
| MQ-2 (digital output) | 38, through 10k on top and 20k to ground. Power it from 5 V |
| Buzzer | 47 |
| BME680 and PCF8574 | SDA 41, SCL 42 |
| INMP441 | VDD **3V3** (never 5 V), GND, L/R to GND, SCK 14, WS 40, SD 1 |
| Relays on PCF8574 | P0 room light, P1 grow light, P2 pump, P3 fan, P4 fog. Low = on |

## Parts

- **Bought:** ESP32-CAM and its programmer (spare now), AS608 fingerprint sensor, LED strip, terminal blocks, two soil
  sensors, flame sensor, 12 V pump, 12 V lock, PCF8574, DC plugs, fog module, DHT22, BME680, MQ-2, fan, keypad,
  buzzer, two relays and one single relay module, INMP441, T-Display S3, 12 V 2 A adapter, LM2596, small parts.
- **Still to buy:** ESP32-S3-CAM (N16R8, OV3660) and one 8 channel 5 V relay board.
- **Power:** set the LM2596 to 5 V with a meter **before** connecting a board. One 2 A adapter is not enough if the
  lock, the pump and all the 5 V parts run together.

## Door board: please check before wiring

The Proteus drawing is in `hardware/door_sys_simul.pdsprj`. From reading the drawing, these look wrong:

1. Transistor Q1 has both collector and emitter on ground, so the relay coil never switches. The collector should go to
   the coil.
2. The lock is on the relay's normally closed contact. It should be on normally open.
3. A 9 V battery feeds a 12 V lock.
4. There is an extra wire from IO16 to ground.
5. The AS608 reader most likely needs 3.3 V, not 5 V. Check its label.

The pins in the drawing are **not** the pins in `firmware/door-node/config.h`. Pick one and change the other:

| | Drawing | Program |
|---|---|---|
| Keypad rows | 1, 2, 3, 10 | 10, 11, 12, 13 |
| Keypad columns | 11, 12, 13 | 16, 17, 18 |
| Lock relay | 21 | 1 |
| Buzzer | 44 | 2 |
| Finger reader (board RX, TX) | 18, 17 | 44, 43 |

## Still to do

1. Buy the two missing parts.
2. Write the real firmware for the ESP32-S3-CAM: camera, sensors and microphone together. `firmware/plant-node/` is
   still the ESP32-C3 version with the old microphone. The test sketch in `simulator/mokxi/` is the starting point.
3. Fix the door drawing or the door pins.
4. Test on real parts. **Nothing here has been run on a real board yet.** The microphone sensitivity (`MIC_SHIFT` in
   `mic_level.h`) will probably need tuning.
5. Build the model house.
6. Test voice and alerts with real people, and do the lab mold test.

## Report measurements

`simulator/hardware/report_measure.py` and `report_measure_fix.py` made the test numbers in the report. Their headers
say how to run them.
