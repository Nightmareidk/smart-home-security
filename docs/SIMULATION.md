# Simulating the boards before the hardware arrives

There are two kinds of simulation in `simulator/`:

| | What it pretends | How close to a real board |
|---|---|---|
| `sim.py` | The three boards, at message level. It invents the numbers. | Good for building the app and the server |
| `hardware/plant_sim.py` | The plant board and its parts, at signal level | **The board's real code runs** |
| `hardware/door_sim.py` | The door board with the parts of the team's Proteus file | **The board's real code runs** |
| `hardware/cam_sim.py` | The ESP32-CAM as the laptop AI sees it | The same web addresses, picture format and limits |

## Plant board (`hardware/plant_sim.py`)
A physical model makes what the parts would put on the pins: ADC counts for the two soil sensors, the MQ-2 and the
MAX9814 microphone, the flame module's pin, and the BME680's temperature, humidity, pressure and gas resistance, with
noise, delay, warm-up and faults. The board's real logic, `firmware/plant-node/plant_core.cpp`, is compiled for the laptop
and fed those signals. It makes the messages, which go to the broker with the **real** `plant-board` login and TLS, so the
topic rules are tested too. The relays it switches change the room (humidifier, fan, pump, lights).

Tested by `simulator/tests/test_plant_hardware.py` (virtual clock, no broker) and, against the live server and alert
rules, by `hardware/e2e_check.py`.

## Door board (`hardware/door_sim.py`)
Built from the parts in `door_sys_simul.pdsprj` (T-Display S3, R307/AS608 fingerprint sensor, 3 x 4 keypad, relay with a
2N2222 and flyback diode, buzzer). The real logic `firmware/door-node/door_core.cpp` runs with a keypad that has human
typing speed, a fingerprint sensor that takes about a second and rejects an enrolled finger 3 times in 100, a relay and
lock that take 15 to 40 ms, and a buzzer. Tested by `simulator/tests/test_door_hardware.py` (24 tests, and the PIN check was
broken on purpose to prove the tests catch it) and by `e2e_check.py` (app unlock, PIN, finger, lockout, failed-attempt alert).
The simulation PIN is `482916`. It is not a real PIN.

**About the Proteus file itself:** its board is a TheEngineeringProjects model that runs a sketch built with THEIR Arduino
board package (it emulates an AVR), not a normal ESP32 build. Our sketch cannot be loaded into it as it is. The Proteus drawing
shows the parts and the wiring; the pin numbers in `door-node/config.h` are still proposed and must be matched to the wires in it.

## Camera board (`hardware/cam_sim.py`)
Serves `/stream` (MJPEG, 640 x 480) and `/capture` like the ESP32-CAM, one viewer at a time, with sensor noise in the
dark and hard JPEG compression. It says online on the broker with the `cam-board` login. A "visitor" photo can walk in, so
the real person detector in `ai/vision` has something to find.

## Run it
Start the broker, the server, then:
```
python hardware/plant_sim.py --login <folder with logins.json>
python hardware/door_sim.py  --login <folder with logins.json>
python hardware/cam_sim.py   --login <folder with logins.json>
python main.py --source http://127.0.0.1:8081/stream --model yolov8n.pt      (in ai/vision)
python hardware/e2e_check.py
```
Control panel while it runs: `http://127.0.0.1:8770/state` (plant) and `:8771` (camera). Make things happen with
`POST /inject/<what>`: plant: `clap`, `shower`, `fire`, `fire_out`, `dry`, `bme_dead`, `soil1_unplugged`, `repair`,
`humidity?value=70`; door: `type?value=482916%23` (%23 is the # key), `finger?value=1`, `stranger`, `keypad_dead`, `finger_dead`, `repair` (port 8772); camera: `visitor?value=15`, `leave`, `night`, `day`, `freeze`, `offline`, `online`.

## What it does NOT prove
It cannot give the readings of your real parts. Real sensors differ from the model, so:
- **Calibration:** `plant_core.h` has typical numbers (dry and wet soil counts, MQ-2 clean and full counts, clap size).
  Measure the real parts and change them there. In the simulation the second soil sensor reads about 4 % high on purpose,
  to show this kind of error.
- **BME680 air quality:** the simulation uses a simple guide from gas resistance, not Bosch's BSEC value.
- **Wi-Fi, power, wiring, relay noise, the real camera's frame rate** are not simulated beyond a simple frame-rate limit.
- **The board's Arduino code** (`plant-node.ino`, `cam-node.ino`, `board_net.h`) compiles for the real chips, but has not run
  on a board. Only the logic in `plant_core.cpp` is exercised here.
