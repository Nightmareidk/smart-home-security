# Running the software (no hardware needed)

You need Python 3.11+ and Node 20+. Open four terminals in the repo folder.

## 1. Message broker (the post office between boards, server and app)

The broker is Mosquitto, with a password for every program and rules for which topics each one may use (see
`docs/MQTT_SECURITY.md`). Install it once: `winget install EclipseFoundation.Mosquitto`. Its Windows service is not used.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python tools\secure_broker.py setup     # once: passwords and certificates, outside the project
.venv\Scripts\python tools\secure_broker.py run       # every time (the same as tools\dev_broker.py)
```

For the real boards on your Wi-Fi, use Mosquitto in Docker (`docker compose up -d`) after the steps in
`docs/MQTT_SECURITY.md`.

Each program loads its own login into its window first, without showing it:

```powershell
function Import-MqttLogin($name) {
  Get-Content "$env:LOCALAPPDATA\jarvis-data\mqtt\$name.env" | ForEach-Object { $key, $value = $_ -split '=', 2; Set-Item "Env:$key" $value }
}
```

## 2. Server

```powershell
cd backend
copy .env.example .env          # then set HOME_API_TOKEN to something of your own
Import-MqttLogin server
.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Check it: open http://localhost:8000/api/health. In development there is also an
interactive page at http://localhost:8000/docs.

Tests: `.venv\Scripts\python -m pytest` (inside `backend`).

Known limitation of the tests: run the whole `tests` folder. `tests/test_safety_api.py` run **on its own** fails (51
of its 185 tests, `'State' object has no attribute 'llm'`), because it uses the app's language-model state that other
test files set up first. It passes in the full run. This is a problem of the test file, not of the server, and it was
already there before the changes of 13 December 2026 (checked on the earlier commit).

## 3. Pretend house

```powershell
cd simulator
..\backend\.venv\Scripts\python sim.py --login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"
```

Scenarios need the login too, for example `sim.py scenario fire --login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"`.

In another terminal, make things happen:

```bash
..\backend\.venv\Scripts\python sim.py scenario list
..\backend\.venv\Scripts\python sim.py scenario mold
```

Add `--speed 5` to the first command to make everything happen five times faster.
For a quick mold-risk demo set `HOME_MOLD_HOLD_SECONDS=10` in `backend/.env`. The simulator has to keep running, because
only new readings can raise the warning.

## 4. Frontend (phone app)

```bash
cd frontend
npm install
npx expo start
```

- **On a phone:** install Expo Go, scan the QR code. In the app's Settings enter the laptop's
  Wi-Fi address, for example `http://192.168.1.20:8000`, and the token from `.env`.
  The phone and laptop must be on the same Wi-Fi, and Windows Firewall must allow port 8000.
- **In a browser (quick look):** press `w`. Add `HOME_CORS_ORIGINS=["http://localhost:8081"]`
  to `backend/.env` so the browser is allowed to talk to the server.

## Jarvis and the camera AI

- Open the **Jarvis** tab in the app and type, for example, "turn on the fan" or "is there a mold risk?". Or, in a terminal, run `python ai\jarvis\chat.py` (with `HOME_API_TOKEN` set).
- Optional: a language model for questions the rules do not understand, either on this laptop (Ollama) or in the cloud
  (Groq, which needs your own key and `HOME_LLM_CLOUD_ALLOWED=true`). It only chooses a read-only answer and never
  controls anything. It is off unless you set `$env:HOME_LLM_ENABLED = "true"` before starting the server. Then the
  app's **Settings → Jarvis intelligence** chooses Local AI, Cloud AI, Automatic (local first) or Built-in rules only,
  without a restart, among the modes the server allows. When a question could mean two things, Jarvis asks which one
  and shows whole questions to choose from (they only fill the message box). See `docs/JARVIS_LLM.md`.
- Camera AI (people and faces, one program): see `ai/vision/README.md`. After `get_models.py` and
  `Import-MqttLogin camera-ai`: `.venv\Scripts\python main.py --source 0 --show` watches your webcam.

## Jarvis voice

See `ai/jarvis/README.md`. After setup: `python voice.py --mic 2 --speaker 5`, then say "Hey Jarvis".

## Faces

See `ai/face/README.md`. In short, with the signed consent form: `..\vision\.venv\Scripts\python enrol.py add NAME
--consent-ref FORM-NUMBER --source 0` in `ai\face`. The camera program recognises them; it never opens the door.

## What to try

| Do this | You should see |
|---|---|
| `sim.py scenario mold`, wait for the hold time | A mold-risk banner and an alert |
| Flip the Fan switch in the app | The simulator prints `fan -> ON` and the switch stays on |
| Arm the system, then `scenario intruder` | An intruder alert |
| `scenario known` | Sara shows as home and the door opens for 5 seconds |
| `scenario failed` | A door-attempts alert |
| `scenario fire` | A critical fire alert |
