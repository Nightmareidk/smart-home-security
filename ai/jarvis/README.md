# Jarvis

The house's voice assistant. Say **"Hey Jarvis"**, then a command or a question. Jarvis answers out loud.
**Jarvis never unlocks the door and never turns security off**, whether you speak or type.

> **The wake word is not a security check.** "Hey Jarvis" only wakes Jarvis up. It does not check who is speaking, so
> anyone near the microphone, or a recording, can use the commands below. See "Who can use Jarvis".

How it fits together:

```
microphone -> wake word ("Hey Jarvis") -> record until you stop -> Whisper (speech to text)
           -> house server  POST /api/jarvis  (backend/app/jarvis.py: understands it, does it, answers)
           -> Piper (text to speech) -> speakers
```

The "brain" lives in the server (`backend/app/jarvis.py`), so typing in the app, typing in a terminal and speaking
all use the same rules. This folder only adds the ears and the voice. If the server's optional language model is on
(local or cloud, `docs/JARVIS_LLM.md`), spoken questions use it too, with no change here: they follow the
intelligence mode chosen in the app (local, cloud, automatic or rules), and there is no separate voice setting. In
cloud mode, or when automatic mode is allowed to use the cloud, the words you said (as text, never the recording) can
be sent to Groq. Either way it answers within the 8 seconds that `server.py` waits. When a question could mean two
things, the server's reply is a question back ("Do you mean the humidity in the air or the soil moisture of your
plants? Try asking ..."), which is read out like any reply. Since Stage 2.3.7 a short answer is enough ("the soil"),
and follow-ups work ("And yesterday?"): the voice program has its own conversation with the server, separate from the
app's. Since Stage 2.3.8, a wish such as "I want the heater on" is asked back first; only "yes" carries it out
(`docs/JARVIS_COMMANDS.md`). The suggested questions are only shown in the app.

**Speaking from the phone (Stage 2.4):** the app's Talk button uses this laptop's Whisper and Piper through
`speech_service.py` (start it in its own window; see `docs/DEMO_GUIDE.md`). It is separate from `voice.py`, and both can
run at the same time.

Everything runs **on this laptop**. Nothing is recorded or kept: until it hears the wake word, the microphone sound
is thrown away straight away.

## Set up (once)

```bash
cd ai/jarvis
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python get_models.py       # downloads the speech, voice and wake-word models (about 250 MB, once)
```

## Pick the right microphone and speakers

Windows sometimes chooses a virtual device (for example "Steam Streaming") that has no real sound. List the devices:

```bash
.venv\Scripts\python -m sounddevice
```

Then use the numbers of your real microphone and speakers (on this laptop the defaults work: microphone 1, speakers 3):

```bash
.venv\Scripts\python voice.py --mic 1 --speaker 3
```

## Run it

```bash
set HOME_API_TOKEN=your-token                   # the same token as the server
.venv\Scripts\python voice.py --mic 1 --speaker 3                 # listens for "Hey Jarvis"
.venv\Scripts\python voice.py --push-to-talk --mic 2 --speaker 5  # press Enter, then speak (no wake word)
.venv\Scripts\python voice.py --file command.wav --no-speak       # understand one recording
.venv\Scripts\python voice.py --say "Hello" --speaker 5           # just speak
.venv\Scripts\python chat.py                                      # typed chat in the terminal
```

Start the house server and message broker first (see `docs/RUNNING.md`). For spoken alerts, `voice.py` logs in as
`jarvis-voice`: run `Import-MqttLogin jarvis-voice` first and add `--port 8883` (see `docs/MQTT_SECURITY.md`).

## What you can say

"Turn on the light" · "Turn off the fan" · "Water the plants" · "Lock the door" · "Arm the system" ·
"Silence the alarm" · "What is the temperature?" · "Is there a mold risk?" · "How are the plants?" · "Who is home?" ·
"Any alerts?" · "Is everything okay?" · "Help". "Unlock the door" and "disarm the system" are refused.

You can also ask: "What is the humidity?" · "How is the room environment?" · "Is the fan running?" ·
"Which devices are on?" · "Is the system armed?" · "Is there a fire?" · "Is there a gas leak?" · "Is my house safe?" ·
"Is the hardware online?" · "Is the MQTT broker connected?" · "When did the sensors last report?" ·
"Why am I not receiving sensor readings?"

- **Give one complete command.** Jarvis only does something when the whole sentence is a command it knows. You can add
  polite words, as in "Hey Jarvis, can you please turn on the fan?". Sentences such as "don't turn on the fan", "turn on
  the fan tomorrow" or "turn on the fan and the light" do nothing. Every allowed command is in `COMMANDS` in
  `backend/app/jarvis.py`.
- **"I sent the command ... It is not confirmed yet"** means that the message was accepted for sending. It does not
  mean that the device has changed. Ask, for example, "Is the fan on?" to hear the last state that the board reported.
- **Jarvis only knows the latest readings.** For past readings, use the Analytics screen in the app.
- **Jarvis says how old its information is.** It does not give an old reading as the current one, and it never says
  that the house is safe. `docs/HOUSE_TOOLS.md` explains the rules.

## Who can use Jarvis

Jarvis does not know who is speaking, and everyone with the server token can do the same things. This is why:

- It can arm security, but it cannot turn it off. Use the Security screen in the app.
- It cannot unlock the door.
- It does not silence the alarm while a critical alert is open, or while the last flame or gas reading shows danger,
  even if that reading is old. It also needs fresh flame and gas readings, and the broker and both boards must be
  connected. The app follows the same rules.
  First check the house. Then press **Got it** on the critical alert in the app.

Anyone near the microphone can still switch devices, water the plants, lock the door, arm security, silence the alarm
when none of these warnings apply, and ask who is home.

## Spoken alerts

While `voice.py` is running, important alerts from the house (fire, intruder, mold risk, door attempts) are spoken
out loud on their own. The same sentence is not repeated within 20 seconds. Use `--no-alerts` to turn this off.

## What was tested, and what was not

| Tested | Not tested yet |
|---|---|
| Spoken test sentences (made by the voice itself) go through Whisper, the server and the simulator, and the house reacts | A real person speaking, in a real room, with background noise |
| The "Hey Jarvis" model reacts to "Hey Jarvis" and not to other phrases (synthetic speech) | The wake word with real voices and accents |
| The microphone opens and reads; speakers play | The whole live loop with a person talking |
| Alerts from the simulator are picked up to be spoken | |

Please try it with real voices and tune `--wake-threshold` (lower = easier to wake, more false wakes) and `--whisper`
(`tiny.en` is faster, `small.en` is more accurate).

## Files

| File | What it does |
|---|---|
| `voice.py` | The program: listens, understands, answers, speaks |
| `speech.py` | Whisper (hear), Piper (speak), the wake word |
| `endpoint.py` | Decides when you have finished speaking (tested) |
| `alerts.py` | Speaks house alerts (tested) |
| `server.py` | Talks to the house server |
| `chat.py` | Typed chat for testing |
| `get_models.py` | Downloads the models |
| `tests/` | `python -m pytest tests` |
