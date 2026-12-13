# Project guide: start here

Read this file first. It explains what the project is, how it is built, what is already done, what to do next,
and the rules to follow. It is written for anyone joining the project, including a person or an assistant who
has never seen it. Keep it up to date when things change.

Other files to read when you need detail: `README.md` (overview), `docs/CONTRACT.md` (the messages between all
parts), `docs/RUNNING.md` (how to start everything), `docs/ROADMAP.md` (the plan), `CHANGELOG.md` (what each
version added), and the README inside each folder.

## 1. The project in plain words

A **smart home security system** built on a small model house. It:

- watches the door with a camera and AI (finds people), and recognises known faces so it knows who is home,
- opens the door by fingerprint, PIN or the app (never by voice or face recognition), and logs every try,
- warns about fire and smoke (camera AI, a flame sensor and a gas sensor),
- warns when a damp, warm area (a "bathroom corner") reaches conditions where mold grows (a **mold-risk** alert),
- looks after plants (soil sensors, a pump with a time limit, a grow light),
- switches the light when you clap twice,
- has a voice assistant called **Jarvis** ("Hey Jarvis ...") that runs on the laptop,
- is controlled from a **phone app**.

It is a university design project (course "Interdisciplinary Design Project"). The final demonstration is in
Week 13. The mold part also has a lab test (DNA) done by the biology student, which is not code.

## 2. The team and the three groups

| Group | Folders | Builds |
|---|---|---|
| Software (2 people) | `backend/`, `frontend/`, `ai/`, `simulator/` | server, phone app, camera AI, face recognition, Jarvis |
| Computer Engineering (2 people) | `firmware/`, `hardware/` | the three ESP32 boards, sensors, wiring, power, the model house |
| Molecular Biology and Genetics (1 person) | `molecular/` | tests every sensor with moldy and smoky set-ups, and the lab test that confirms mold |

Hardware and software are built **separately** and joined at the end. They only fit because both follow the
message contract in `docs/CONTRACT.md`. A simulator (`simulator/sim.py`) pretends to be the three boards, so
software can be built and tested without hardware.

## 3. How the pieces fit

```
 PHONE APP  <-- talks only to the server -->  SERVER (laptop)  <--  JARVIS (voice, on the laptop)
                                                  ^   ^
 CAMERA AI + FACE RECOGNITION (laptop) -----------+   |  short messages (MQTT) through a message broker
                                                      |
                              DOOR board (ESP32-S3)   SENSOR board (ESP32-C3)   CAMERA board (ESP32-CAM)
```

- **Boards** send sensor readings and obey commands as short MQTT messages (topics and shapes: `docs/CONTRACT.md`).
- **Server** (`backend/`, Python FastAPI + SQLite): keeps the live state, saves history, runs the alert rules,
  and is the only thing the app and Jarvis talk to. Alert rules are in `backend/app/rules.py`.
- **App** (`frontend/`, React Native with Expo): Home, Security, Plants, Jarvis (typing chat) and Alerts tabs, a
  Settings screen and a Lab result form. It talks to the server over HTTP and a live WebSocket.
- **Jarvis**: the "brain" is in the server (`backend/app/jarvis.py`, `POST /api/jarvis`). `ai/jarvis/` adds the
  ears and voice (Whisper, Piper, the "Hey Jarvis" wake word) and speaks house alerts. An optional language
  model (`backend/app/llm.py`: Ollama on the laptop, or Groq in the cloud when that is allowed) can choose a read-only
  tool for questions the rules do not understand, or only match by loose keywords; it never controls anything.
  `backend/app/intelligence.py` keeps the intelligence mode chosen in the app's Settings (local, cloud, automatic
  local-first, or rules only) and decides which model a question may reach. Secrets and orders are refused before any
  rule or model, and JARVIS asks back when a question could mean two things (`docs/JARVIS_LLM.md`).
- **Camera AI** (`ai/vision/`): YOLO finds people (and fire or smoke if given a trained model).
- **Face recognition** (`ai/face/`): OpenCV face models; faces are stored only as numbers, on the laptop.

## 4. Where we are (version Beta 1.3)

**Done and tested on a laptop with the simulator:**

- Server with 70 automatic tests; alert rules for mold risk, fire, intruder, unknown person, thirsty plant,
  repeated failed door tries and board offline; token on every request; request limit; input checks.
- Door unlock always carries a re-lock time (default 5 s, at most 30 s); the board is expected to lock itself again.
- Simulator with scenarios: mold, fire, intruder, known, dry, failed, offline, clap.
- Phone app (tried in a browser): all tabs, Settings, Lab result form, live updates, auto-reconnect.
- Jarvis typed (app tab and `ai/jarvis/chat.py`) and spoken (`ai/jarvis/voice.py`), including spoken alerts.
  Spoken test sentences go through Whisper, the server and the simulator correctly.
- Camera AI (Stage 3.1): one program finds people and recognises enrolled faces, one event per visit. Enrolment
  needs a consent form reference; deletion applies at once. Opening the door by face is switched off. Tested with
  sample pictures, a pretend ESP32-CAM stream and an isolated secured broker; not yet with real people or the ESP32-CAM.

**Not done or not yet tested:**

- The real boards: `firmware/` is empty. Nothing has been joined with real hardware yet.
- The app on a real phone, Jarvis and the wake word with real voices, face recognition on real people.
- The ESP32-CAM picture feed (planned address `http://<camera-ip>/stream`), a fire/smoke model.
- Phone notifications (a Telegram bot is the plan). The app still has a plain placeholder look.
- The model house, the sensor tests, the moldy set-up and the lab test.
- A Proteus circuit simulation is planned (`hardware/proteus/`); it can test circuits but not Wi-Fi.

## 5. What to do next

**Software group** (in this order):

1. Run everything once (section 6) and try the app on a real phone (same Wi-Fi, use the laptop's address, allow port 8000).
2. Try Jarvis by voice with real voices; tune `--wake-threshold` and the speech model size.
3. Enrol a few team members' faces (with written consent) and measure it, including a printed-photo test.
4. Phone notifications; a camera tab in the app; a fire/smoke model; then the final look of the app (choose a
   direction first, then apply it through `frontend/src/theme.ts`).
5. Join with the real boards once Computer Engineering has them (replace the simulator; check every message against the contract).

**Computer Engineering:** fill `hardware/PINS.md` (both small boards are nearly out of free pins: decide how to
save pins), write firmware for the door, sensor and camera boards that sends and obeys exactly the contract,
power and wiring safely (low voltage only, diodes across the lock and pump), build the model house.
The simulator in `simulator/sim.py` shows exactly what a real board must do.

**Molecular Biology and Genetics:** get lab permission and a slot, write the sensor test plan, start the moldy
set-up early (mold needs days to grow), run smoke and flame tests with the safety rules, run the DNA test
(fungal ITS region, with positive and negative controls), enter the result in the app's Lab result form, and
write the consent forms for face and fingerprint enrolment.

## 6. How to run and test

Windows commands, from the repository folder. Python 3.11 or newer and Node 20 or newer.

```bash
# message broker (Mosquitto with passwords: run tools\secure_broker.py setup once, see docs/MQTT_SECURITY.md)
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python tools\dev_broker.py

# server (second terminal). Copy backend\.env.example to backend\.env and set HOME_API_TOKEN first
cd backend
.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# pretend house (third terminal)
cd simulator
..\backend\.venv\Scripts\python sim.py --speed 5
..\backend\.venv\Scripts\python sim.py scenario list        # make things happen

# phone app (fourth terminal)
cd frontend
npm install
npx expo start
```

Tests (run them after every change): `python -m pytest` in `backend/` (70), `ai/vision/` (75), `ai/face/` (37, with the vision environment),
`ai/jarvis/` (8), and `npx tsc --noEmit` in `frontend/`. Full details: `docs/RUNNING.md`.

## 7. Rules to follow

**Safety and design rules that must not be broken**

- The door is **never unlocked by voice or typed text** (the server refuses it). Opening by face recognition was **removed**: the server refuses it too.
- The pump always has a time limit (10 s default, 60 s at most). Unlock always has a re-lock time.
- Everything runs on low voltage. Fire tests use tiny, supervised flames only. Mold work uses only harmless,
  supervisor-approved molds in the lab. The product is not a certified smoke alarm and makes no health claim.
- The mold alert says **risk**, never "mold found". Only the lab test can confirm mold.

**Privacy**

- Faces and fingerprints need written consent. Face data is kept only on the laptop as numbers (not photos) in
  `%LOCALAPPDATA%\jarvis-data\face`, outside the project and OneDrive. Never commit face data, photos of people, or recordings.

**Working rules**

- `git pull` and read `git log` before you start. Work in your own group's folders. Small commits, clear messages.
- The contract is the agreement between hardware and software. To change a message, **edit `docs/CONTRACT.md` first**
  and tell the other group.
- Never commit secrets (tokens, Wi-Fi passwords): they go in `.env` or `secrets.h`. Models, virtual environments
  and databases are ignored by git.
- Every error case should be handled and every input checked. Add or update tests with each change.
- Versions: Beta 1.0, 1.1, 1.2 ... for normal updates, 2.0 for a major update. For each release change `VERSION`,
  `backend/app/version.py` and `frontend/app.json`, add a `CHANGELOG.md` entry, put screenshots in
  `screenshots/v<number>/`, then commit and tag (`git tag v1.4`, `git push --tags`).
- Write documents and replies in simple everyday words.

## 8. Known gotchas

- **Windows may pick a silent virtual microphone or speaker** (for example "Steam Streaming"). List devices with
  `python -m sounddevice` and use `--mic N --speaker N` with `ai/jarvis/voice.py`.
- **Port 8081 may already be used by another Expo project.** Start this app with `npx expo start --web --port 8090`
  and set `HOME_CORS_ORIGINS=["http://localhost:8090"]` in `backend/.env` for browser use.
- Run only **one simulator** at a time: copies use the same connection names and kick each other off.
- First runs download models (Whisper, Piper voice, wake word, YOLO, the two face models). They are ignored by git.
- In the simulator, running the fan and the humidifier together keeps humidity below the mold-risk limit; that is intended.
- Older notes may mention Flask or a web-page app. The server is FastAPI and the app is a React Native phone app.

## 9. If you are an assistant starting work here

1. Read this file, then `README.md`, `docs/CONTRACT.md` and the README of the folder you will work in.
2. Ask which group the person is in and what they want to do today. Do not guess.
3. Run `git pull`, then the tests, so you know the starting point.
4. Work one step at a time from section 5. Say which file each change belongs to. Follow section 7.
5. Do not invent parts, prices, message names or test results. If something is not written down, ask.
6. When you finish a piece, update `CHANGELOG.md` and this guide if the state of the project changed.
