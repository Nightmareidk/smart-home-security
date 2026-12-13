# The contract: messages between boards, server and app

This file is the single agreement between the hardware team and the software team.
If the boards send and receive exactly these messages, everything connects. If you need to
change something, change it here first and tell the other team.

All messages are **MQTT** with a **JSON** body. Times are not sent by the boards; the server
adds its own time when a message arrives.

Rules for everyone:

- **Every board and program logs in with its own username and password, and may only use the topics in
  `mosquitto/acl`.** Boards on Wi-Fi use port 8883 with TLS. See `docs/MQTT_SECURITY.md`.
- Only the server sends commands. A board reports its own state on `.../state`, never on `.../command`.
- Topic names are lowercase and start with `home/`.
- Numbers are plain numbers, not text. Switches are `true` or `false`.
- A board that cannot read a sensor leaves that field out. It never sends made-up values.
- Each board sets a "last will" so the server knows when it goes offline (see Nodes).

## Nodes (is the board alive?)

Topic: `home/node/<name>/status`, retained, sent when the board connects.
The board's last will is the same topic with `offline`.

| Node name | Board |
|---|---|
| `door` | ESP32-S3 T-Display |
| `plant` | ESP32-C3 Super Mini |
| `cam` | ESP32-CAM |

```json
{"online": true}
```

## Sensors (boards send, every 2 to 10 seconds)

| Topic | From | Body |
|---|---|---|
| `home/env/bathroom` | plant | `{"temp_c": 24.3, "humidity": 58.2, "iaq": 80, "pressure_hpa": 1011}` (`iaq` and `pressure_hpa` optional; `iaq` is air quality, 0 bad to 100 good) |
| `home/plant/soil` | plant | `{"plants": [{"id": 1, "moisture_pct": 41}, {"id": 2, "moisture_pct": 18}]}` |
| `home/sensor/fire` | plant | `{"flame": false, "gas_level": 12}` (`gas_level` 0 to 100) |

## Actuators (switches the server or app can control)

Names: `light`, `growlight`, `pump`, `fan`, `humidifier`, `heater`, `buzzer`.

| Topic | From | Body |
|---|---|---|
| `home/actuator/<name>/command` | server | `{"action": "on"}` or `{"action": "off"}`. Optional `"seconds": 10` means turn off by itself after that long (the pump must always have a limit). |
| `home/actuator/<name>/state` | board | `{"on": true}` sent **retained** after every change, and when the board starts |

The board does the switching and confirms with `state`. The server never assumes it worked.

**The alarm (`buzzer`, on the door board).** The server sounds it by itself (`backend/app/alarm.py`): `{"action": "on", "seconds": 600}`
for every critical alert from a live message (a possible fire from the flame sensor, gas sensor or camera; an unknown
person, or failed door attempts, while security is armed), and `{"action": "on", "seconds": 5}` as a short beep for a
new mold-risk warning when nothing louder can be sounding. The board stops at the end of the last `on` it was given, and
never after more than 600 seconds. The app and JARVIS have no way to sound it (JARVIS does nothing for "turn on the
alarm"); they can only ask to silence it, which the server allows only when everything is confirmed as safe.
State messages are **retained**, so the server learns the current state straight away when it restarts.

## Door

| Topic | From | Body |
|---|---|---|
| `home/door/command` | server | `{"action": "lock"}` or `{"action": "unlock", "seconds": 5}`. **For unlock, `seconds` is how long the door stays open. The board locks itself again after that time** (default 5, never more than 30), and reports `locked: true`. |
| `home/door/state` | door | `{"locked": true}` sent **retained** after every change, and when the board starts |
| `home/door/access` | door | `{"method": "fingerprint", "user": "sara", "success": true}` for every attempt. `method` is `fingerprint`, `keypad` or `app` (`app`: the board has carried out an unlock command from the server). `user` is left out when unknown. These reports are the access log: the server saves nothing when it sends an unlock. `face` is no longer sent by anything (opening by face was removed); the server still accepts it, so older records stay valid. |

## Camera and AI (the laptop sends these)

Topic: `home/camera/event`

```json
{"type": "face", "confidence": 0.81, "name": "sara", "visit": "v1796892572-1", "people": 2}
{"type": "person", "confidence": 0.88, "visit": "v1796892572-2", "people": 2}
```

- `type`: `person`, `movement`, `fire`, `smoke` or `face`
- `name`: who the face belongs to. Left out or `null` means a stranger. The camera program (`ai/vision/main.py`) only
  sends a name with a `face` event, for a clear face matched in several pictures in a row.
- A `face` event with a `name` is a recognised person: the server marks them as home. A `face` event with no name is a stranger's face (an intruder alert if the system is armed).
- A `person` event with no name is somebody without a clear face (unknown).
- `visit` (optional, Stage 3.1): the camera program's name for one person's visit: one person followed from picture to
  picture. There is one event per visit, and another only if the answer changes (a stranger becomes recognised, or
  the other way round, for example after a deletion), plus a reminder every 5 minutes for a recognised person still
  there. Each person in the picture has their own visit.
- `people` (optional, Stage 3.1): how many people the camera program sees now.
- A `person` event with no name and **no** `visit`, seen within 15 seconds of a recognised person, is treated as that
  same person and raises no alert (for programs that do not tell people apart). With a `visit`, the camera program has
  already told them apart, so it is somebody else and counts.
- `snapshot`: optional file name of a saved event picture (only with `--save-pictures`, for testing; kept on the laptop)
- Camera events never open the door.

## Camera picture

The camera board serves a live picture over Wi-Fi. The laptop AI reads it.

| What | Address |
|---|---|
| Live picture (MJPEG video) | `http://<camera-ip>/stream` |
| One still picture (JPEG) | `http://<camera-ip>/capture` |

Default picture size 640 x 480. The camera board also sends its status like the other boards (`home/node/cam/status`).
Until the camera board is ready, the AI can use the laptop webcam instead.

## Claps

Claps are handled **on the sensor board**. Two sharp claps within about one second switch the light itself. The board then reports it the normal way, with `home/actuator/light/state` (`{"on": true}`, retained). No separate message is needed, and the app and server simply see the light change.

## Security state (the server owns this)

| Topic | From | Body |
|---|---|---|
| `home/security/armed` | server, retained | `{"armed": true}` (boards show it on their screens) |
| `home/alert` | server | `{"id": 7, "type": "mold_risk", "severity": "warning", "message": "...", "ts": 1761300000}` |
| `home/jarvis/say` | server | `{"text": "Warning, humidity has been high for two minutes."}` |

`severity` is `info`, `warning` or `critical`.

## Alert types

`mold_risk`, `fire`, `intrusion`, `unknown_person`, `plant_dry`, `door_failed_attempts`, `node_offline`.

## Testing without the real boards

`simulator/sim.py` speaks this contract and pretends to be all three boards. Hardware can use
it as the reference for what the server expects.
