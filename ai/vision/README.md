# Camera AI (people and faces, one program)

One program opens the camera **once**, finds people (YOLOv8n), recognises enrolled faces (YuNet + SFace, from
`ai/face/`) and tells the house about each **visit** on `home/camera/event` (see `docs/CONTRACT.md`). The server
decides what is an alert (an unknown person while armed is an intruder alert). Everything runs on this laptop, on the
CPU. Nothing is uploaded.

**It never opens the door.** It only says who it sees. Opening by face is switched off (Stage 3.1); fingerprint and PIN
on the door board are the ways in.

## Set up (once)

```powershell
cd ai\vision
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python get_models.py      # YOLOv8n (6.5 MB), YuNet (0.2 MB), SFace (38.7 MB): prints their SHA-256
```

The program never downloads anything by itself: a missing model file stops it with a message. Ultralytics is kept
offline (no usage statistics, no automatic installs) and keeps its settings in `%LOCALAPPDATA%\jarvis-data\camera`.

## Run it

In PowerShell, load the camera's broker login first (see `docs/MQTT_SECURITY.md`), then start it in the same window:

```powershell
function Import-MqttLogin($name) {
  Get-Content "$env:LOCALAPPDATA\jarvis-data\mqtt\$name.env" | ForEach-Object { $key, $value = $_ -split '=', 2; Set-Item "Env:$key" $value }
}
Import-MqttLogin camera-ai
cd ai\vision
.venv\Scripts\python main.py --source 0                          # laptop webcam (the broker address comes from the login)
.venv\Scripts\python main.py --source 0 --show                   # ... with a preview window (q to stop)
.venv\Scripts\python main.py --source http://<camera-ip>/stream  # the ESP32-CAM
```

To try it without the house: `--dry-run` prints the events instead of sending them. `--image photo.jpg` prints who is
in one picture. Only one program can use a webcam at a time: close the camera app (and the enrolment) first.

## What it reports

One event per visit (a person followed from picture to picture), and again only if the answer changes:

| Seen | Event |
|---|---|
| An enrolled person's clear face, matched in 3 pictures in a row | `{"type": "face", "name": "sara", "confidence": 0.81, "visit": "...", "people": 1}` |
| A clear face of nobody enrolled | `{"type": "face", "confidence": 0.93, "visit": "...", "people": 1}` (no name) |
| A person without a clear face for 1 second | `{"type": "person", "confidence": 0.88, "visit": "...", "people": 1}` (no name) |

- A person must be seen in **3 pictures in a row** (`--frames`) with YOLO confidence **0.6** (`--confidence`).
- A name needs: one clear face (at least 40 px, YuNet score 0.85) inside that person's own box, a match of at least
  **0.45** (`--match`), clearly better than any other enrolled person, in 3 pictures in a row. Anything less is no name.
- Each person is judged on their own: a recognised person never hides an unknown one next to them.
- A visit ends 2 seconds after the person is last seen (`--lost-after`). A recognised person still there is reported
  again every 5 minutes. A deletion (`python enrol.py delete NAME`) applies within a second, without a restart.

## When something goes wrong

| Problem | What it does |
|---|---|
| Camera missing, unplugged, ESP32 stream stops | Logs it, tries again after 1, 2, 5, then every 10 s. Visits end; nothing is reported meanwhile |
| A broken picture | Skipped |
| A model file missing | Stops before opening the camera, and says which file |
| Face file missing | Everybody is reported without a name |
| Face file damaged | Says so; nobody is recognised (everybody unknown) until it is repaired or removed |
| Broker unreachable | Keeps watching; a visit's event waits and is sent once the broker is back (while the visit lasts) |

A live camera is read in the background and only the newest picture is used, so the program never falls behind.

## Event pictures (testing only)

Off by default. `--save-pictures` keeps **one** picture per visit of an **unknown** person (never of recognised people,
never video) in `%LOCALAPPDATA%\jarvis-data\camera\pictures`, at most 100. Delete them all after testing:

```powershell
.venv\Scripts\python main.py --delete-pictures
```

## Speed on this laptop (i5-12450HX, 8 GB, CPU only)

Measured with the sample pictures that come with Ultralytics. Alone: YOLOv8n 37-47 ms, YuNet 26 ms, SFace 32 ms per
face. With the server, the phone speech service and Qwen3 also running: about 4 pictures a second on average, the
first event 1.1 to 2.6 seconds after people appear. **Memory is the limit**: with the usual apps open, under 1 GB was
free, so close browsers and other large programs before tests.

## Files

| File | What it does |
|---|---|
| `main.py` | The program: camera, models, events |
| `scene.py` | Joins faces to people, follows visits, decides what to report (tested) |
| `camera.py` | Opens the camera once, newest picture only, reconnects (tested) |
| `detector.py` | YOLOv8n, offline |
| `publisher.py` | Checks each event against the contract and sends it as `camera-ai` (tested) |
| `pictures.py` | Optional event pictures, and deleting them (tested) |
| `confirm.py` | "Seen in several pictures in a row" for the optional fire model |
| `get_models.py` | Downloads the three models |
| `tests/` | `.venv\Scripts\python -m pytest tests` |

The face parts (`engine.py`, `matcher.py`, `store.py`, `enrol.py`) are in `ai/face/`.
