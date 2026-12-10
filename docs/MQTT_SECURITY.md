# MQTT security: logins, topic rules and TLS

The boards, the server and the AI programs talk through an MQTT broker (`docs/CONTRACT.md`). Until Stage 2.2.4, anyone
who could reach the broker could connect without a password, read every message, and send any message, including
"unlock the door" or "silence the buzzer" straight to a board. That skipped every check in the server. A test showed
it: a stranger sent both commands and a fake "no fire" reading, and the pretend board received all three.

Now the broker is **Mosquitto 2**, set up so that:

1. **Nobody connects without a username and password** (authentication: who are you?).
2. **Each identity may only use its own topics** (authorization: what may you do?). Everything else is denied.
3. **Messages can be encrypted with TLS**, and the broker's certificate is always checked.

## Authentication and authorization

| | What it answers | Where it is |
|---|---|---|
| Authentication | Is this really the plant board? | A password file with only password hashes (`mosquitto_passwd`) |
| Authorization | May the plant board send a buzzer command? | The topic rules in `mosquitto/acl` |

A correct login is not enough: the plant board can log in, but the broker still refuses a buzzer command from it.

**This protects who may send what. It cannot prove that a reading is true.** A board with a broken sensor, or a board
that someone has taken over, can still send false readings on its own topics. The server's other checks (freshness,
invalid values, saved danger) stay in place for that reason.

## Who may use which topic

`mosquitto/acl` is the only list. It denies everything that is not in it, including `$SYS` and any topic not listed.

| Identity | What it is | May publish | May receive |
|---|---|---|---|
| `home-server` | The house server | `home/actuator/+/command`, `home/door/command`, `home/security/armed`, `home/alert`, `home/jarvis/say` | Every sensor, `home/door/state`, `home/door/access`, `home/actuator/+/state`, `home/camera/event`, `home/node/+/status` |
| `plant-board` | ESP32-C3 | `home/env/bathroom`, `home/plant/soil`, `home/sensor/fire`, `home/node/plant/status`, and the state of the light, grow light, pump, fan and humidifier | The commands for those five devices |
| `door-board` | ESP32-S3 T-Display | `home/door/state`, `home/door/access`, `home/node/door/status`, `home/actuator/buzzer/state` | `home/door/command`, `home/actuator/buzzer/command`, `home/security/armed` |
| `cam-board` | ESP32-CAM | `home/node/cam/status` | Nothing |
| `camera-ai` | `ai/vision` (the one camera program: people and faces) | `home/camera/event` | Nothing |
| `face-ai` | Not used since Stage 3.1 (faces are in the camera program). The login is kept | `home/camera/event` | Nothing |
| `jarvis-voice` | `ai/jarvis/voice.py` | Nothing | `home/jarvis/say` |

Development only (`mosquitto/acl-simulator`, never used with the real boards):

| Identity | May publish | May receive |
|---|---|---|
| `sim-plant` | Like `plant-board`, plus the state of every device (the simulator has the buzzer and heater on this board) | Every device command |
| `sim-door` | `home/door/state`, `home/door/access`, `home/node/door/status` | `home/door/command` |
| `sim-cam` | `home/node/cam/status`, `home/camera/event` | `home/sim/scenario` |
| `sim-control` | `home/sim/scenario` | Nothing |

- **Only `home-server` may send commands.** So every command goes through the server's checks: the alarm rules, the
  door rules, toggle, and JARVIS's list of commands. A board can still report its own state (`.../state`).
- **The buzzer and the heater:** `docs/ARCHITECTURE.md` and `hardware/PINS.md` put the buzzer on the door board, so only
  `door-board` has it. No document says which board has the heater, so **no board may use it** until the hardware team
  says. The simulator puts both on its plant board, which is why `sim-plant` is different.
- **Wildcards** (`#`, `+`, `home/#`) are accepted by the broker, but **only messages the identity may read are delivered**.
  The same is true for `$SYS`, shared subscriptions (`$share/...`) and saved sessions.
- **Retained messages:** only the identity that may publish a topic can replace its stored message.
- **Last Will:** a will is only sent if the identity may publish its topic. The camera cannot make the plant board look
  offline.
- **Client IDs:** Mosquitto uses the **username** as the client ID (`use_username_as_clientid`), so nobody can take over
  another identity's connection by using its client ID. One identity has one connection: a second copy of the same
  program (for example two simulators) makes the first one disconnect.

These were all tested against the real broker (`backend/tests/test_mqtt_security.py`).

## Development on this laptop

Install Mosquitto once (the Windows service is not used, and stays stopped):

```powershell
winget install EclipseFoundation.Mosquitto
```

Make the passwords, certificates and settings once. They go in `%LOCALAPPDATA%\jarvis-data\mqtt`, which only your Windows
account can read, and **no password is ever printed**:

```powershell
cd backend
.\.venv\Scripts\python.exe tools\secure_broker.py setup
.\.venv\Scripts\python.exe tools\secure_broker.py run
```

The broker listens on **127.0.0.1 only**: port 8883 with TLS, and port 1883 without (for tools such as `mosquitto_sub`).

| File in that folder | What it is | Who uses it |
|---|---|---|
| `passwd` | Only password hashes | The broker |
| `acl` | `mosquitto/acl` and `mosquitto/acl-simulator` | The broker |
| `ca.crt` | The certificate authority that signed the broker's certificate. Not secret | Every program |
| `ca.key`, `server.key` | **Private keys** | Only to make certificates, and the broker |
| `server.env`, `camera-ai.env`, `face-ai.env`, `jarvis-voice.env` | The login and TLS settings of one program | That program |
| `simulator.json` | The simulator's logins | The simulator |
| `logins.json` | Every password, including the boards' | You, to give each board its own |

Load a program's login into its PowerShell window **without showing it**, then start the program in the same window:

```powershell
function Import-MqttLogin($name) {
  Get-Content "$env:LOCALAPPDATA\jarvis-data\mqtt\$name.env" | ForEach-Object { $key, $value = $_ -split '=', 2; Set-Item "Env:$key" $value }
}
Import-MqttLogin server
```

The simulator gets its file with `--login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"`. The full steps are in
`docs/RUNNING.md`.

To make new passwords (for example if one was shared by mistake), stop everything, delete the folder and run `setup` again.

## TLS

A username and password do not encrypt anything. **Without TLS, anyone on the same Wi-Fi can read the passwords and the
messages.** On this laptop, port 1883 only accepts programs on the laptop itself, so nothing goes over the network.

With TLS (port 8883):

- The broker proves who it is with its certificate. Each program checks that it is signed by **our own certificate
  authority** (`ca.crt`) and that it is for the name it connected to (`127.0.0.1` or `localhost` on the laptop, or the
  laptop's name or address for the boards). `127.0.0.1` is faster on Windows, which first tries `localhost` as `::1`.
- **There is no setting to skip the check, and nothing falls back to a connection without TLS.** If the certificate is
  wrong, the program does not connect, and tries again later.
- Tested: a certificate from another authority, a certificate for another name, no certificate authority, and TLS to the
  port without TLS. None of them connected.

The certificates are only for this project. Nothing is added to Windows' trusted certificates.

## The server

`backend/.env` (never in Git) or the environment:

```
HOME_MQTT_HOST=127.0.0.1
HOME_MQTT_PORT=8883
HOME_MQTT_TLS=true
HOME_MQTT_CA_FILE=C:\Users\you\AppData\Local\jarvis-data\mqtt\ca.crt
HOME_MQTT_USERNAME=home-server
HOME_MQTT_PASSWORD=(from server.env)
```

- Outside development (`HOME_ENV` is not `dev`), the server **refuses to start without an MQTT login**.
- It uses MQTT 5, so the broker says when it refuses a message. (With MQTT 3 the broker answers "success" even when it
  drops a message.)
- **A refused login:** the server is shown as not connected, with the reason, in the app and in JARVIS. It tries again
  after 1, 2, 4 ... up to 30 seconds, so it cannot flood the broker. Nothing new arrives, so readings become outdated,
  saved dangers stay, and the alarm cannot be silenced.
- **A refused command:** it is not called waiting or done. The app and JARVIS say that the broker refused it.
- Its passwords never appear in the log, in the API, in the WebSocket messages or in the app. The app never gets an
  MQTT login: it only talks to the server.

## The AI programs

`ai/vision` (the camera program) and `ai/jarvis/voice.py` read `HOME_MQTT_USERNAME`, `HOME_MQTT_PASSWORD`, `HOME_MQTT_TLS` and
`HOME_MQTT_CA_FILE` from the environment. Load their file first (`Import-MqttLogin camera-ai` or
`jarvis-voice`); the camera program takes the broker's address and port from it. Their detection and speech code did not change.

## The real broker (Docker)

`docker-compose.yml` and `mosquitto/mosquitto.conf` use the same rules. Port 8883 (TLS) is open to the Wi-Fi for the
boards, and port 1883 only to the laptop. Before the first start, on the laptop that runs the broker:

1. Make `mosquitto/passwd` with one line `username:password` per identity in `mosquitto/acl` (long random passwords, and
   never the development ones), then hash it in place:
   `docker run --rm -v "${PWD}\mosquitto:/m" eclipse-mosquitto:2 mosquitto_passwd -U /m/passwd`
2. Put `server.crt` and `server.key` in `mosquitto/certs`. The certificate must be for the laptop's name or address on the
   Wi-Fi. `backend/tools/secure_broker.py` shows how one is made with OpenSSL.
3. `docker compose up -d`

`mosquitto/passwd` and `mosquitto/certs/` are in `.gitignore`. **The Docker setup has not been tested** (Docker was not
running). The same settings were tested with Mosquitto on Windows (`test_the_deployment_settings_refuse_anonymous_clients`).

## For the hardware team

There is no board code in the project yet, so nothing below has been tested on a board.

| Setting | Value |
|---|---|
| Broker | The laptop's address on the Wi-Fi, port **8883** (TLS) |
| Username and password | Your board's own, from the person who runs the broker. Never another board's |
| Client ID | Anything: the broker uses the username |
| Certificate authority | `ca.crt`, so the board can check the broker. Not secret |
| Publish | Only your board's topics in the table above |
| Subscribe | Only your board's command topics |
| Last Will | `home/node/<board>/status` with `{"online": false}`, retained |
| On connect | Publish `{"online": true}` (retained), and the state of every device you control (retained) |

- Keep the password in `secrets.h`, which Git ignores. Never print it to the serial monitor.
- On an ESP32, TLS needs `WiFiClientSecure` with `setCACert(ca.crt)`. **Never use `setInsecure()`**: it turns off the
  check. The ESP32-CAM has little memory, so check that TLS fits.
- Reconnect by yourself, and wait longer each time (for example 1, 2, 4 ... 30 seconds).
- Test: log in, publish one reading, and check that a wrong password and a topic of another board are refused.

## What this does not protect

- **A board that is not honest.** An identity can still send false data on its own topics.
- **A stolen password.** Anyone with a board's password can act as that board until the password is changed.
- **The laptop itself.** Anyone who can use your Windows account can read the login files.
- **The app's connection to the server.** It still uses one shared token (`HOME_API_TOKEN`), plain HTTP, and the token in
  the WebSocket address (`/ws?token=`), where it can end up in logs. Everyone who has it can do everything the app can. A
  login for each person, HTTPS, and sending the token after the WebSocket opens are planned for later.
- This is a student project, not a certified security or fire alarm system.
