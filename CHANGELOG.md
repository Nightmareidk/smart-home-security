# Changelog

How versions work is in `CONTRIBUTING.md`. Newest first.

## Door safety fixes (13 December 2026)

- **A face can no longer open the door through the server.** `POST /api/door` with `source: face` was still accepted when a name was given; it is now always refused (403). The voice refusal no longer suggests the face.
- **One finger touch counts once** (door board). A held finger was read again and again, which filled the log and could start the lockout from a single wrong touch.

## Stage 3.1 (camera and face recognition)

- **One camera program** (`ai/vision/main.py`): opens the camera once (webcam or ESP32-CAM stream), finds people
  (YOLOv8n) and recognises enrolled faces (YuNet + SFace) on the CPU. One event per visit; each person in the picture
  is judged on their own, so a recognised person never hides an unknown one. A name needs a clear face matched in 3
  pictures in a row. Reconnects to the camera by itself; never falls behind a live stream.
- **Opening the door by face is switched off**: no camera program can unlock. (The old `--allow-unlock` path is gone.)
- **Enrolment** needs the consent form's reference and checks every photo (one clear, sharp, big enough face; one
  person). **Deletion** applies within a second without a restart. A damaged face file is never overwritten and names
  nobody.
- **Face data moved out of OneDrive**: `%LOCALAPPDATA%\jarvis-data\face`. Event pictures are off by default (testing
  only, one per unknown visit, `--delete-pictures`).
- The server no longer treats an unnamed person from the camera program as "probably the known person" (`visit`).
- `get_models.py` downloads the three models; nothing is downloaded at run time. Ultralytics is kept offline.

## Beta 1.3

- **Jarvis has a voice** (`ai/jarvis/voice.py`): say "Hey Jarvis", then a command or a question. It listens (Whisper, on this laptop), the house server understands and acts, and Jarvis answers out loud (Piper). Nothing is recorded or kept.
- **Spoken alerts:** fire, intruder, mold risk and door alerts are spoken on their own, without repeating the same sentence within 20 seconds.
- **Push-to-talk and file modes** for testing, and a clear warning when Windows picks a silent virtual microphone or speaker.
- Tested with spoken test sentences, the wake word on synthetic speech, and the simulator. **Not yet tested with a real person speaking.**
- Tests: 70 server, 12 face, 6 camera AI, 8 voice.

## Beta 1.2

- **Face recognition** (`ai/face/`): enrol people (with consent), recognise them on a camera, and report their name. Known people show as Home in the app. Unknown faces raise an intruder alert when the system is armed.
- **Open the door by face** (off by default): only for people enrolled with permission to, with a strict match, several matches in a row, and the `--allow-unlock` switch. Every opening is logged with the method `face` and the name. *(Removed in Stage 3.1.)*
- **Fewer false alarms:** an unnamed person seen within 15 seconds of a recognised person is treated as that same person.
- Faces are stored only on the laptop as numbers (not photos), in a folder git ignores. Anyone can be deleted with one command.
- Tests: 70 server tests, 12 face tests, 6 camera AI tests.

## Beta 1.1

- **Jarvis, typed.** The server understands commands and questions ("turn on the fan", "is there a mold risk?", "who is home?") through `POST /api/jarvis`. The app's Jarvis tab is now a chat. Jarvis never unlocks the door.
- **Camera AI version 1** (`ai/vision/`): finds people in a webcam, video or camera stream and reports them. Fire and smoke work once a trained model is given.
- **Door re-lock:** every unlock now carries a time (default 5 seconds, at most 30) and the board locks itself again.
- **Contract:** camera picture addresses, door re-lock time and how claps are reported are written down in `docs/CONTRACT.md`.
- **Simulator:** the pretend door re-locks by itself, and a new `clap` scenario toggles the light.
- Tests: 65 server tests, 6 camera AI tests.
- Screenshots: `screenshots/v1.1/`

## Beta 1.0

The first working version of the software side. Runs fully on the simulator, no hardware needed.

- Message contract between boards, server and app (`docs/CONTRACT.md`)
- Server: live state, saved readings and alerts, alert rules (mold risk, fire, intruder, thirsty plant, failed door attempts, board offline), token protection
- Simulator for the door, plant and camera boards, with test scenarios
- Phone app: Home, Security, Plants, Alerts, Settings, Lab result form; Jarvis tab is a placeholder
- Placeholder look
- Screenshots: `screenshots/v1.0/`
