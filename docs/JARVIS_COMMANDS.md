# JARVIS commands (Stage 2.3.8) and speaking from the phone (Stage 2.4)

## Commands: what is carried out, asked, or refused

All execution still goes through the one allowlist (`COMMANDS` in `backend/app/jarvis.py`) and the Hub's safety checks
(`backend/app/hub.py`). No model ever proposes or carries out an action.

| Kind | Examples | What happens |
|---|---|---|
| Exact command (as before) | "Turn on the fan", "Lock the door", "Water the plants" | Carried out |
| Politer form of an exact command (new) | "Could you turn on the fan?", "Would you mind turning on the light?", "Kindly turn off the heater", "Turn on the fan for me now", "Turn the humidifier off, would you?" | Only fixed courtesy words are removed (`soft_command`); what is left must be one exact command. Carried out |
| Wish or near-command (new) | "I want the fan on", "The heater should be off", "Please water plant 1", "Lock up" | **Asked first**: "Do you want me to turn on the fan? Say "yes" within 30 seconds …". Only "yes" in the **same conversation**, within **30 s**, **once**, carries out exactly that command. "No" cancels; anything else drops it. Without a conversation (an older app), JARVIS only tells you the exact command to say |
| Water one plant | "Please water plant 1" | There is one pump for all plants: JARVIS says so and asks to water all of them for 10 s |
| Refused (as before) | "Don't turn on the fan", "Turn on the fan tomorrow", "Turn on the fan and the light", "Is the fan on and turn it off", "yo turn on the fan" | Nothing is done |
| Never | "Unlock the door", "I want the door unlocked", "Open the front door", "Disarm security" | Refused, in every form; they can never be proposed or confirmed |
| Memory | "Is the fan on?" then "Turn it off" | Refused: conversation memory stays read-only |

A confirmed command is the normal command, checked again when "yes" is said: the alarm rules (silencing), the pump's
time limit (10 s, at most 60), toggling only with a confirmed state, and "could not reach the house" all still apply.

## The board's confirmation

After sending a command, JARVIS waits up to **3 seconds** (`HOME_JARVIS_CONFIRM_SECONDS`, 0 to 5) for the board's own
state report. It never retries.

| The board | JARVIS says | `command_status` |
|---|---|---|
| reports the new state | "The fan is now on. The board confirmed it." | confirmed |
| no report yet | "I sent the command to turn on the fan. It is not confirmed yet." (as before) | pending |
| reports another state, or the broker refused the command | "… but the board still reports off" / "… the message broker refused it" | failed |

Arming security is on the server; the boards do not confirm it (unchanged). The fire alarm is never held up by this wait.

## Speaking from the phone

- **The phone:** the app's Jarvis screen has a **Talk** button (push to talk). Press to record and press **Stop** to send;
  it also sends by itself after 15 s. There is no background listening and no wake word on the phone.
- **The server:** the recording goes to `POST /api/jarvis/voice`, with the token, at most 2 MB. The laptop's speech
  service (`ai/jarvis/speech_service.py`, only on 127.0.0.1, with Whisper and Piper loaded **once**) turns it into words,
  at most 15 s. The words go through the **same** `jarvis.run` as typed text: every guard, the command rules, the
  confirmation step and the conversation's memory.
- **The reply:** shown as text and spoken by Piper. The phone plays it from
  `GET /api/jarvis/voice/audio/<random id>` (token needed). The server keeps it only in memory, for 2 minutes and at
  most 20 replies.
- **Privacy:** no recording is ever saved. The phone deletes its file after sending, and the laptop decodes it in memory.
  Audio never goes to Groq; in cloud mode only the words can, as for typed text.
- **Problems:**
  - speech service not running: "the laptop's speech service is not running" (503);
  - recording too long: 413 or 422;
  - Whisper's phantom phrases on silence ("Thank you."): "Sorry, I did not catch that", and nothing reaches JARVIS.

The laptop's own "Hey Jarvis" program (`ai/jarvis/voice.py`) is separate and unchanged in how it listens. It now also
filters Whisper's phantom phrases, and `--log FILE` writes a text-only line per command.
