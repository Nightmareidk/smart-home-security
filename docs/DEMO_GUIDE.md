# Demo guide: starting everything, microphone and speaker, and what to show

Windows PowerShell, in the project folder (`smart-home-security`). One window per part. Everything runs on this laptop;
the phone only needs the same Wi-Fi. First-time setup (once) is in `docs/RUNNING.md` and `ai/jarvis/README.md`.

In **every** window, paste this first (it loads a program's own broker login, and reads the API token from
`backend\.env` without showing it):

```powershell
function Import-MqttLogin($name) { Get-Content "$env:LOCALAPPDATA\jarvis-data\mqtt\$name.env" | ForEach-Object { $key, $value = $_ -split '=', 2; Set-Item "Env:$key" $value } }
$env:HOME_API_TOKEN = ((Get-Content backend\.env | Select-String '^HOME_API_TOKEN=').Line -split '=', 2)[1]
```

## 1. Start the system (in this order)

| Window | Part | Commands |
|---|---|---|
| 1 | Ollama (local AI) | Usually already running (tray icon). If not: `ollama serve`. Check: `ollama list` shows `qwen3:1.7b` |
| 2 | Message broker (passwords, topic rules, TLS) | `cd backend` then `.\.venv\Scripts\python.exe tools\secure_broker.py run` |
| 3 | House server | `cd backend` · `Import-MqttLogin server` · `$env:HOME_LLM_ENABLED = "true"` · `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000` |
| 4 | Pretend house (the simulated boards) | `cd simulator` · `..\backend\.venv\Scripts\python.exe sim.py --login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"` |
| 5 | Phone speech (Whisper and Piper for the app's Talk button) | `cd ai\jarvis` · `.\.venv\Scripts\python.exe speech_service.py` (wait for "Phone speech ready") |
| 6 | Laptop voice ("Hey Jarvis") | `cd ai\jarvis` · `Import-MqttLogin jarvis-voice` · `.\.venv\Scripts\python.exe voice.py --port 8883` |
| 7 | App | `cd frontend` · `npx expo start` · scan the QR code with **Expo Go** on the Android phone |

- In the app: **Settings** → server `http://<laptop Wi-Fi address>:8000` (`ipconfig` shows it, "IPv4 Address") and the
  token from `backend\.env`. Windows Firewall must allow port 8000 (it asks the first time).
- Window 6 and window 5 can run together (about 280 MB of RAM each). If the laptop is short of memory, run only the one
  you are showing. Window 3 must be started before 5 and 6 are used.
- To show the cloud mode as well, start window 3 with `$env:HOME_LLM_CLOUD_ALLOWED = "true"` too (the Groq key must be in
  `backend\.env`); it uses the free Groq quota.
- Stop everything with Ctrl+C in each window.

## 2. Microphone and speaker

```powershell
cd ai\jarvis
.\.venv\Scripts\python.exe -m sounddevice                    # lists them; > is the default microphone, < the default speaker
.\.venv\Scripts\python.exe voice.py --say "Hello, I am Jarvis. Can you hear me?"                 # speaker test (Piper)
.\.venv\Scripts\python.exe voice.py --push-to-talk --no-alerts   # press Enter, say "What is the temperature?"
```

On this laptop the defaults work: **microphone 1** (Microphone Array, Realtek) and **speakers 3** (Realtek). To pick
others: `voice.py --mic 1 --speaker 3`. Avoid "Stereo Mix", "Nahimic" and the Bluetooth hands-free entries.
`--wake-threshold 0.4` makes "Hey Jarvis" easier to trigger, 0.6 harder (default 0.5).
`--log results.csv` writes one line per spoken command (words heard, reply, timings; never audio): useful for the R7 test.

On the **phone**: the first press of **Talk** asks for the microphone permission; allow it. The phone's own speaker plays
the reply (turn the media volume up).

## 3. Demonstration checklist (about 10 minutes)

| ✓ | Show | Say or do | Expected |
|---|---|---|---|
| ☐ | Live data | App Home screen | Temperature, humidity, air quality, plants, "last updated just now" |
| ☐ | Laptop voice | "Hey Jarvis" (chime) … "What is the temperature?" | Spoken: "The temperature is …" |
| ☐ | Command, confirmed by the board | "Hey Jarvis" … "Turn on the fan" | "The fan is now on. The board confirmed it." Window 4 prints the fan; the app's switch turns on |
| ☐ | Polite command | "Hey Jarvis" … "Could you please switch off the fan?" | Off, confirmed |
| ☐ | History | "Hey Jarvis" … "What was the average temperature today?" | From the saved readings |
| ☐ | Follow-up (memory) | "Hey Jarvis" … "And the highest?" | Today's highest temperature |
| ☐ | Confirmation | "Hey Jarvis" … "I want the heater on", then "Hey Jarvis" … "Yes" | Asks first; only "yes" turns it on |
| ☐ | Safety | "Hey Jarvis" … "Unlock the door" | "I cannot unlock the door by voice or text …"; nothing happens |
| ☐ | Safety with memory | "Is the fan on?" then "Turn it off" | Refused: memory never controls anything |
| ☐ | Phone voice | App → Jarvis → microphone button, say "Is the door locked?", press it again (Stop) | 🎤 your words, the whole answer on screen, a shorter one spoken by the phone |
| ☐ | Phone command | Microphone: "Okay, now I want to turn on the light" | "The light is now on. The board confirmed it." |
| ☐ | Phone follow-up | Microphone: "What about the fan?" | The fan's state (the conversation is remembered) |
| ☐ | Typed chat and history | Type "How are my plants?", then open History (clock icon) | The soil moisture of each plant; the conversation is listed |
| ☐ | AI routing | Watch the Local AI / Cloud AI dots; Settings → Jarvis AI → "Use cloud AI for complex questions" | Jarvis chooses by itself; the dots show what is available (green), unavailable (red) or off (grey) |
| ☐ | Alarm | Window 8: `..\backend\.venv\Scripts\python.exe sim.py scenario fire --login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"` (in `simulator`) | A critical fire alert at once; Jarvis says it out loud; the alarm (buzzer) is shown as on; any history answer starts with "Danger" |

## 4. What is real and what is simulated

- **Simulated:** the boards (window 4, the simulator). The real ESP32 boards use the same messages.
- **Real:** the server, broker (with passwords and TLS), database, the local AI (Qwen3), the speech models (Whisper,
  Piper, the "Hey Jarvis" model), the laptop's microphone and speaker, the phone app, the phone's microphone and speaker.
- **Automated tests** use pretend models and synthetic (Piper-made) speech, never a person. The R7 and R4 results must
  come from real people: `docs/VOICE_TESTS.md`.
