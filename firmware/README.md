# Firmware

Code for the ESP32 boards. Open the sketches in the Arduino IDE.

| Folder | Board | Job |
|---|---|---|
| `door-node/` | ESP32-S3 T-Display | Fingerprint, keypad, lock, buzzer, status screen |
| `plant-node/` | ESP32-C3 Super Mini | BME680, soil sensors, pump, lights, fan, humidifier, clap microphone |
| `cam-node/` | ESP32-CAM | Sends the camera picture to the laptop |

Wi-Fi name, password and the server address go in a `secrets.h` file in each sketch folder.
That file is ignored by git, so it never gets uploaded.

The room board is moving to the ESP32-S3-CAM with an INMP441 microphone. See [docs/TEAM_NOTES.md](../docs/TEAM_NOTES.md).

## Status
| Folder | State |
|---|---|
| `plant-node/` | Written and compiles for the ESP32-C3. The logic (`plant_core.cpp`) is tested in the simulation (`docs/SIMULATION.md`). Not run on a board yet |
| `cam-node/` | Written and compiles for the AI Thinker ESP32-CAM. Not run on a board yet |
| `door-node/` | Written and compiles for the T-Display S3. The logic (`door_core.cpp`) is tested in the simulation. Pins are PROPOSED: check them against the team's Proteus drawing. Not run on a board yet |

`board_net.h` (Wi-Fi, clock, MQTT over TLS) is the same file in all three folders. If you change one, copy it to the others.
Libraries (Arduino IDE, Library Manager): PubSubClient, Adafruit BME680 Library (plant), Adafruit Fingerprint Sensor Library,
Keypad, TFT_eSPI (door). Core: esp32 by Espressif 2.0.17. Copy `secrets.example.h` to `secrets.h` in each folder first.

**One-time screen setup (door board):** in your Arduino libraries folder, open `TFT_eSPI/User_Setup_Select.h`, comment out
`#include <User_Setup.h>` and remove the `//` before `#include <User_Setups/Setup206_LilyGo_T_Display_S3.h>`.
