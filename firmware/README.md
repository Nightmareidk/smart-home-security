# Firmware

Code for the ESP32 boards. Open the sketches in the Arduino IDE.

| Folder | Board | Job |
|---|---|---|
| `door-node/` | ESP32-S3 T-Display | Fingerprint, keypad, lock, buzzer, status screen |
| `plant-node/` | ESP32-C3 Super Mini | BME680, soil sensors, pump, lights, fan, humidifier, clap microphone |
| `cam-node/` | ESP32-CAM | Sends the camera picture to the laptop |

Wi-Fi name, password and the server address go in a `secrets.h` file in each sketch folder.
That file is ignored by git, so it never gets uploaded.

## Status
| Folder | State |
|---|---|
| `plant-node/` | Written and compiles for the ESP32-C3. The logic (`plant_core.cpp`) is tested in the simulation (`docs/SIMULATION.md`). Not run on a board yet |
| `cam-node/` | Written and compiles for the AI Thinker ESP32-CAM. Not run on a board yet |
| `door-node/` | Only `config.h` (proposed pins) and `secrets.example.h`. The sketch is not written yet |

`board_net.h` (Wi-Fi, clock, MQTT over TLS) is the same file in all three folders. If you change one, copy it to the others.
Libraries (Arduino IDE, Library Manager): PubSubClient, Adafruit BME680 Library (plant), Adafruit Fingerprint Sensor Library,
Keypad, TFT_eSPI (door). Core: esp32 by Espressif 2.0.17. Copy `secrets.example.h` to `secrets.h` in each folder first.
