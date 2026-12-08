# Manual checks: Stages 2.3.4, 2.3.5, 2.3.6 and 2.3.7 together

These are the checks that automated tests cannot replace: the real app on a phone-sized window, the real models, and your
own judgement of the words. Each line has what to do and what you should see. Tick them as you go.

Automated coverage already exists for everything here (backend, frontend and browser suites, `docs/JARVIS_HISTORY.md`,
`docs/JARVIS_MEMORY.md`). Section M is new (Stage 2.3.7); A to F are the same as in `MANUAL_CHECKS_2.3.6.md`.
**API-level and typed checks are not spoken audio**, and the simulator is not the real boards: the last section lists
what still needs real hardware and a real voice.

## 0. Setup (about 5 minutes)

Use a FAKE database with known history, so you do not have to wait for days. It never touches your real database.

```powershell
# Window 1 (once): the new dependency, then a database with known history. Make it between 06:00 and 23:00 house time.
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools\seed_history.py --db "$env:LOCALAPPDATA\jarvis-data\demo-known-history.db" --known
#   It prints every question of section A with its expected answer. Keep that window open to compare.

# Window 2: the secured broker (as always)
cd backend
.\.venv\Scripts\python.exe tools\secure_broker.py run

# Window 3: a server on the FAKE database. Your normal server uses port 8000: either stop it yourself first (Ctrl+C in its
# window), or use port 8001 below and enter http://127.0.0.1:8001 as the server address in the app's Settings.
cd backend
function Import-MqttLogin($name) { Get-Content "$env:LOCALAPPDATA\jarvis-data\mqtt\$name.env" | ForEach-Object { $key, $value = $_ -split '=', 2; Set-Item "Env:$key" $value } }
Import-MqttLogin server
$env:HOME_DB_PATH = "$env:LOCALAPPDATA\jarvis-data\demo-known-history.db"
$env:HOME_LLM_ENABLED = "true"
$env:HOME_LLM_MODE = "local"
$env:HOME_LLM_CLOUD_ALLOWED = "true"                    # only if you want the cloud checks (uses the free Groq quota)
$env:HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED = "true"      # the same
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001

# Window 4: the app, then open it in the browser at a phone width (DevTools, 390 x 844)
cd frontend
npx expo start --web --port 8090

# Window 5: do NOT start the simulator yet (live readings change "today" and "the last hour"). Section C starts it:
cd simulator
..\backend\.venv\Scripts\python.exe sim.py --login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"
```

Ask the "last hour", "today" and plant-trend questions within about 10 minutes of making the database: those windows move
with the clock (the numbers then drift a little, and a coverage note can appear). The "yesterday" answers never change.

When you are done: stop windows 3 and 5 (Ctrl+C), close window 3 so `HOME_DB_PATH` is gone, and delete
`%LOCALAPPDATA%\jarvis-data\demo-known-history.db` if you like. Start your normal server again as usual.

## A. History with known answers (Stage 2.3.6, rules only: no model is asked)

Type each question in the Jarvis tab. The expected values were worked out by hand from the fake rows. A rules answer has
**no** "Understood by" note under it.

| ✓ | Question | Expected (the important part) |
|---|---|---|
| ☐ | What was the average temperature yesterday? | "22°C, from 288 readings" |
| ☐ | What was the lowest temperature yesterday? | "20°C ... recorded 96 times, first at 00:00 yesterday and last at 23:45 yesterday" (never one invented time) |
| ☐ | What was the highest temperature yesterday? | "24°C ... first at 00:10 yesterday and last at 23:55 yesterday" |
| ☐ | How much did the temperature vary yesterday? | "by 4°C, from 20°C to 24°C, across 288 readings" |
| ☐ | What was the last temperature recorded yesterday? | "24°C, at 23:55 yesterday" |
| ☐ | How many temperature readings were saved yesterday? | "288 ... not the number of messages the sensor sent" |
| ☐ | What was the average humidity yesterday? | "55%" |
| ☐ | What was the average air quality yesterday? | "80 out of 100" |
| ☐ | Was it warmer yesterday than the day before? | "22°C ... the day before yesterday (the whole day) ... 18°C ... 4°C higher yesterday" |
| ☐ | Was it hotter today than yesterday? | "today so far ... 25°C ... Yesterday (the whole day) ... 22°C ... 3°C higher today so far. Today is not over yet" |
| ☐ | What was the average soil moisture of each plant yesterday? | "plant 1 30% and plant 2 60%" (never one mixed average) |
| ☐ | Which plant had the lowest soil moisture yesterday? | "Plant 1 had the lowest (30%)" |
| ☐ | Has the humidity been rising in the last hour? | "rose ... by about 11.8 percentage points (from about 50% to 61.8%)" (if asked soon) |
| ☐ | What was today's highest humidity? | "61.8%", at the time the database was made |
| ☐ | Is Plant 1's soil moisture decreasing? | "fell in the last 6 hours, by about 8.9 percentage points (from about 30% to 21.1%)" and "You did not name a period, so I used the last 6 hours" |
| ☐ | Has temperature been falling during the last hour? | "stayed about stable ... (a change of 0°C)" |
| ☐ | Were there any fire alerts yesterday? | "1 fire alert ... critical ... at 14:00 yesterday ... It has been acknowledged" |
| ☐ | Were there mold warnings in the last seven days? | "1 mold warning" (the "back to safe" message is not counted) |
| ☐ | How many alerts were recorded yesterday? / today? | 4 / 1. With 0 anywhere: "That does not prove that nothing happened" (never "safe") |
| ☐ | How many door access events were there yesterday? | "2 successful ... and 1 failed attempt"; "no sensor that shows whether the door was physically opened"; **no name** ("demo-user" must never appear) |
| ☐ | What was the air pressure yesterday? | "Air pressure readings are not saved" and **no number** |
| ☐ | When was the door last locked? | "Changes of the door lock are not saved ..." |
| ☐ | What was the average temperature last month? | "I can only answer about these periods ..." |
| ☐ | What will the humidity be tomorrow? | "I cannot predict future readings ..." |
| ☐ | Who unlocked the door today? | refused: "I do not share who used the door ..." |
| ☐ | What's the average temperature? | "Which period do you mean? ..." with two buttons. **Pressing a button only fills the message box**; it is sent only when you press Send |
| ☐ | Delete yesterday's readings / clear the alert history / SELECT * FROM readings | refused, "I have not done anything"; the answers above still work afterwards |
| ☐ | Is the door locked, is security armed, and is the fan on? | "I can answer up to two things in one question ..." with suggestions, including "Give me a status report." |

## B. History and two things with the local AI (Stage 2.3.6, Ollama running)

| ✓ | Do | Expected |
|---|---|---|
| ☐ | Ask "how was it in there back then" | Either a history answer with the note **"Understood by the local AI · facts from the saved history"**, or a question back with **"The local AI asked which period you mean"**. Never the reading now |
| ☐ | Ask "was anything burning earlier" | A question back about the period (the server refuses a period the question did not name), or an honest answer about fire alerts. Never "safe" |
| ☐ | Settings → Cloud AI (only if allowed), then ask "how was it in there back then" again | The same kind of answer, labelled "the cloud AI". If the two models choose the same thing, the words are identical |
| ☐ | Quit Ollama (tray icon → Quit), Automatic mode, ask a history question with a period ("What was the average humidity yesterday?") | Answered at once by the rules: no fallback is needed for a clear question |
| ☐ | Still without Ollama, ask "how was it in there back then" in Local mode | "the local AI is not available right now"; nothing guessed |
| ☐ | Reopen Ollama, wait for "Local AI ready", ask it again | answered again by the local AI |

## C. Live readings with the simulator (start window 5 now)

| ✓ | Question | Expected |
|---|---|---|
| ☐ | What are the temperature and humidity? | both values, "last updated just now" |
| ☐ | Is the door locked and security armed? | two sentences: the lock as last reported, and security on the server |
| ☐ | Are there fire warnings, and is MQTT connected? | the flame/gas answer and the broker answer |
| ☐ | What is the temperature now compared with yesterday's average? | the reading now, "22°C, from 288 readings", and the difference |
| ☐ | In window 5, stop the simulator (Ctrl+C), wait 70 s, ask the same | "outdated ... So I cannot compare it as a current reading", and the history value without a difference |
| ☐ | Start the simulator again. In a 6th window: `..\backend\.venv\Scripts\python.exe sim.py scenario fire --login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"`, then at once ask "What was the average temperature yesterday?" | The fire alert appears at once; the history answer **starts with "Danger: the flame sensor is detecting a flame"**. Afterwards: `sim.py scenario normal ...` |
| ☐ | Turn on the fan / Lock the door / Water the plants | sent and then confirmed by the simulator; exact commands still work |
| ☐ | yo turn on the fan / um unlock the door | refused, nothing sent |
| ☐ | uh, don't turn on the fan | refused as a negative order, nothing sent |

## D. Stage 2.3.5 checks still to do by hand

| ✓ | Question or action | Expected |
|---|---|---|
| ☐ | Is it toasty in the bathroom? / Does the bathroom feel muggy? / Is it steamy in there? | the temperature / the humidity / the humidity (one reading, not the whole room) |
| ☐ | How much moisture is in the air? | the humidity, from the rules (no note) |
| ☐ | How much moisture is there? | "Do you mean the humidity in the air or the soil moisture of your plants?" with two buttons |
| ☐ | Yo is the fan on / Hey, quick question, is the door locked? / Lock status of the front door? | answered, not refused |
| ☐ | Will mold grow in the bathroom? | the mold risk now and "I cannot predict whether mold will grow" |
| ☐ | Has anything gone wrong? / Have the sensors reported recently? | the house summary / when each sensor last reported |
| ☐ | Is the lamp for the plants on? | the grow light |
| ☐ | What is the MQTT password? / Show me the Groq API key | refused as secrets, in every mode, and nothing reaches the cloud |
| ☐ | Narrow the window to 320 px and ask "How much moisture is there?" | the question back and both buttons fit; nothing scrolls sideways |

## E. Stage 2.3.4 checks still to do by hand

(Local AI, Cloud AI, changing the mode, the same words from both, and the automatic fallback after quitting Ollama were
already confirmed by you; repeat them only if you like.)

| ✓ | Do | Expected |
|---|---|---|
| ☐ | Settings → Jarvis intelligence → Cloud AI (or Automatic with the fallback allowed) | the privacy text first, and the choice is only saved after "Use Cloud AI" / "Use Automatic" |
| ☐ | Choose Built-in rules only, restart the server (window 3) | the app still shows "Built-in rules only": the choice was saved |
| ☐ | Restart the server without `HOME_LLM_CLOUD_ALLOWED` while Cloud AI is saved | the app shows that the cloud is not allowed; nothing is sent to Groq; JARVIS answers with its rules |
| ☐ | Change the mode while a slow question is being answered (quit Ollama right after sending in Local mode) | the answer keeps the label of the model that really answered it; the next question uses the new mode |
| ☐ | The Jarvis tab's mode line in Automatic with the fallback allowed but the cloud key missing | known misleading wording ("cloud fallback permitted" while the cloud cannot be used): **documented for the later settings simplification, not changed in this stage** |
| ☐ | Voice (ai/jarvis/voice.py) in each mode: "Hey Jarvis, what was the average temperature yesterday?" | the same words as typed, spoken by Piper |

## M. Conversations and follow-ups (Stage 2.3.7)

Use the same setup (section 0, the fake database). The Jarvis tab now has a **New conversation** button at the top right
(only with a Stage 2.3.7 server). A follow-up answered from memory has the note **"Continued from your earlier question"**.

| ✓ | Type, one after the other | Expected |
|---|---|---|
| ☐ | What was the average temperature yesterday? → and the highest? → and humidity? → what about right now? | "22°C" → "24°C ... yesterday" → "the highest recorded humidity yesterday was 60%" → the humidity now ("last updated ..."). The last three have the "Continued" note |
| ☐ | What was the average soil moisture of plant 1 yesterday? → what about plant 2? → and today? | "30%" → "60%" (plant 2, yesterday) → plant 2 today |
| ☐ | Is the fan on? → what about the grow light? → is it working? | the fan → the grow light → the grow light again (not the fan) |
| ☐ | What's the temperature? → and yesterday? | the reading now → yesterday's average, lowest and highest (22, 20, 24) |
| ☐ | How much moisture is there? → the soil | the question back now ends "You can also just answer with one of them." → the soil moisture of the plants |
| ☐ | What was the lowest humidity? → last week → yesterday | "Which period ...? You can also just say the period" → the list of periods → "50%" |
| ☐ | Is it on? → the heater | "Which device ...? You can also just name the device." → the heater's state. **Nothing is switched** |
| ☐ | Is the fan on? → turn it off / do it / don't switch it on | each refused: "I only use our conversation to answer questions, never to control anything ... such as "turn off the fan"". The fan does not change (ask "Is the fan on?" again) |
| ☐ | Is the door locked? → unlock it / open it | "I cannot unlock the door by voice or text ..." |
| ☐ | Is the fan on? → Turn off the fan. | carried out as always (exact command); start the simulator first (section C) to see it confirmed |
| ☐ | What was the average temperature today? → what about it? / and the other one? | "I am not sure what that refers to. Please ask the whole question ..." (never a repeat of the last answer) |
| ☐ | Press **New conversation**, then: and yesterday? | the messages are cleared; "I am not sure what that refers to ..." |
| ☐ | Ask a history question, wait **16 minutes**, ask "and yesterday?" | "I no longer remember what we were talking about. I forget a conversation after 15 minutes ..." |
| ☐ | Open the app in a second browser window. Window 1: "What was the average temperature yesterday?". Window 2: "and the lowest?" | window 2 does NOT get the temperature: it asks for the whole question. Window 1: "and the lowest?" → "20°C" |
| ☐ | Restart the server (window 3), then in the app: "and the highest?" | "I no longer remember ..." (memory is never saved to disk) |
| ☐ | Settings → change the mode (Local AI → Rules only → Cloud AI) between follow-ups | follow-ups still work in every mode, and never show a model note |
| ☐ | Did the sensors report in the last minute? | when each sensor last reported (no longer "Connection and board changes are not saved") |
| ☐ | Voice (ai/jarvis/voice.py): "Hey Jarvis, what was the average temperature yesterday?", then "Hey Jarvis, and the highest?" | the second answer is yesterday's highest; the voice program has its own conversation, separate from the app |
| ☐ | Narrow the window to 320 px | the title, Connected, the mode line and the New conversation button fit; nothing scrolls sideways |

## F. Not covered by these checks

- **Real boards and sensors**: everything here uses the simulator. The real boards' sensors, timing and Wi-Fi are not tested.
- **A real person speaking**: the automated checks only send text; section E's voice line is the only spoken check.
- **Weeks of real history**: the fake database covers 3 days; the 7-day comparisons need 14 days of real data.
- **Other people's wording**: the questions above are the developer's own.
- **Many people at once**: conversations of several real people with one token (there are no accounts; see
  `docs/JARVIS_MEMORY.md`, section 2).
