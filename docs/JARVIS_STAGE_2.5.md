# JARVIS Stage 2.5: automatic AI routing, a simpler screen, small talk, saved conversations

Builds on `JARVIS_LLM.md` (models), `JARVIS_MEMORY.md` (short memory), `JARVIS_COMMANDS.md` (commands and voice).

## 1. Automatic AI routing ("smart", the new default)

Nobody has to choose a mode any more. For each question:

| Question | Who answers |
|---|---|
| Known commands, sensor questions, history questions, safety checks, follow-ups | The built-in rules (most questions) |
| Greetings and small talk ("how are you?", "good morning", "thank you", "who are you?", "goodbye") | Built-in friendly replies |
| Anything else about the house | The local AI (Qwen3 1.7B) |
| A **complex** question (16+ words, or 8+ words with "why", "explain", "compare", "difference", "trend", "recommend" and the like) | The cloud AI (GPT-OSS 20B on Groq) first, **only when cloud processing is allowed** and Groq is not rate-limited |
| The first AI fails for a technical reason (down, too slow, rate-limited) | The other one, once, in the same 6-second budget (the cloud only when allowed) |
| Both fail | The rules: an honest "I could not understand that" |

- **One AI per question:** a question is never sent to both models, except as the one fallback.
- **Budget:** the first try gets 2.5 s when a fallback is possible; otherwise it gets the whole 6 s.
- **Safety is unchanged:** no model can ever carry out a command, all model output is still strictly validated, and the
  privacy rules are the same (only the question's words go to Groq, never readings, names or history).
- **Code:** `route()` and `Intelligence._ask_smart` in `backend/app/intelligence.py`.
- **Default:** `HOME_LLM_MODE` now defaults to `smart` when the models are on. The old modes still exist for developers.

## 2. The Jarvis screen

- **No mode line:** the mode text, the "Change" button and the model status line are gone.
- **Two status dots** at the top, **Local AI** and **Cloud AI**:
  - **green:** checked and available;
  - **red:** unavailable;
  - **grey:** off, not allowed, or not checked yet (the cloud only counts as checked after it has answered once).
- **Settings → Jarvis AI** shows one privacy switch, "Use cloud AI for complex questions", only when the server allows
  the cloud. Turning it on shows the privacy text first.
- **Developer options** hide the old mode list.
- **The header:** Conversation history (clock icon) and New conversation (pen icon).
- **Below the chat:** what is happening now ("Recording 4s (up to 15s)", "Jarvis is thinking…", "Speaking…", with a
  Stop button).
- **Small screens:** the input row can shrink, and every touch target is at least 44–48 px. Answers still say which AI
  understood them, in the small note under the answer.

## 3. Natural conversation and commands

- **Small talk:** short, friendly replies that never claim the house is fine; only a real question to the house can
  say that. "What can you do?" gives the help.
- **Natural command wording found in Android testing now works:**
  - "Okay, now I want to turn on the fan";
  - "Good morning Jarvis, turn on the lights";
  - "Let's turn on the heater";
  - "Can we switch off the humidifier?";
  - "I need you to lock the front door".
- **Still refused:** negations, later times, two commands, unlock and disarm, and "yo turn on the fan".
- **Mishearings are never guessed.** When Whisper gets a command slightly wrong ("turn on the fun", "water the plans",
  "turn on the hitter"), JARVIS asks: "I am not sure I heard that right. Do you want me to turn on the fan? Say yes."
  - Only a "yes" carries it out, once, within 30 s.
  - **Never proposed:** anything about unlocking, opening, disarming, the alarm, a question, two things, a negation,
    or "it" and "that".
  - **When on and off are close:** if the best match is not clearly better than a different command ("switch of the
    light" could be on or off), nothing is proposed.

## 4. Speech

- **Whisper set-up:** chosen with `ai/jarvis/tests/asr_compare.py`. Piper said the 50 fixed test sentences at normal
  speed, faster, and with room noise added (10 dB), so this is SYNTHETIC speech, 150 clips per set-up:

| Set-up | Heard exactly | Word error rate | Understood the same as the sentence | Median time | Extra RAM |
|---|---|---|---|---|---|
| base.en (before) | 135 (noisy 40/50) | 3.3% | 137 | 0.51 s | 142 MB |
| **base.en + the house's words (now)** | **142 (noisy 45/50)** | **1.5%** | **144** | **0.50 s** | 132 MB |
| small.en | 132 (noisy 38/50) | 4.0% | 137 | 1.55 s | 257 MB |
| small.en + the house's words | 142 (noisy 45/50) | 2.0% | 144 | 1.60 s | 318 MB |

  **Kept: base.en, now with the house's words as Whisper's prompt** (`HOUSE_WORDS` in `ai/jarvis/speech.py`).
  - It is as accurate as small.en, three times faster, and uses less memory; small.en alone was no better than base.en.
  - No set-up ever turned a mishearing into a wrong command.
  - With the prompt, silence and noise still give no words.
  - small.en stays downloaded in `models/whisper`, unused.
- **Shorter spoken answers:** the screen always shows the whole answer, while Piper says a shorter one (the API's new
  `speech` field):
  - freshness details and "Try asking …" are left out;
  - at most 3 sentences are spoken;
  - anything about a danger, fire, gas, smoke, the alarm, an outdated reading or a refused unlock is always said in
    full.

## 5. Saved conversations

**Where:** SQLite, the same database file. New tables, made automatically on start (`CREATE TABLE IF NOT EXISTS`):

```sql
chat_conversations(id TEXT PRIMARY KEY, title TEXT, named INTEGER, created REAL, updated REAL)   -- index on updated
chat_messages(id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT, ts REAL,
              role TEXT CHECK (role IN ('user','jarvis')), text TEXT, spoken INTEGER, meta TEXT) -- index on (conversation_id, id)
```

**API (token required):**

| Endpoint | Does |
|---|---|
| `POST /api/jarvis` with `"history": "new"` or an id | Saves the question and answer; the reply then has `history_id` |
| `POST /api/jarvis/voice?history=…` | The same for a spoken question (the transcript is saved, never the audio) |
| `GET /api/jarvis/history` | The settings and the list, newest first |
| `GET /api/jarvis/history/{id}` | One conversation |
| `PATCH /api/jarvis/history/{id}` | Rename it |
| `DELETE /api/jarvis/history/{id}` | Delete one |
| `DELETE /api/jarvis/history` | Delete all |
| `PUT /api/jarvis/history-settings` | `{"enabled", "retention_days": 1–365}` |

**What is saved:**
- **On by default,** kept **30 days** after the last message (7, 30 or 90 can be chosen in the app's Settings). Older
  ones are deleted at start-up and whenever something is saved.
- **Text only.** A message JARVIS refused as a secret is saved as "(not saved: it looked like a password, key or other
  secret)". There is never audio, a key, a token or biometric data.
- **The title** is the first meaningful question; greetings and "thanks" are skipped. A conversation renamed by hand is
  never renamed automatically.

**Reopening a conversation:**
- It is **only shown**, with the note "readings may have changed since, and nothing in it is done again".
- JARVIS starts a **new** short memory: an old "Do you want me to …? Say yes" can never be confirmed, and old readings are
  never treated as current.
- Short memory (15 minutes, in RAM) and saved history (SQLite) are separate.

**Shared, not private:** there are no user accounts, so everyone with the server's token can see and delete the
history. The app and the drawer say so.

## 6. Manual checklist (please do these on the Android phone)

| ✓ | Do | Expected |
|---|---|---|
| ☐ | Open Jarvis | Two dots, Local AI and Cloud AI; no mode text or Change button. Local AI turns green once Qwen3 has loaded |
| ☐ | Say or type "Hey Jarvis, how are you?", "Good morning", "Thank you", "Who are you?", "Goodbye" | Short friendly replies; never "everything is fine" |
| ☐ | Talk: "Okay, now I want to turn on the fan" | The fan turns on, "The board confirmed it." |
| ☐ | Talk: "Turn on the fun" (on purpose) | "I am not sure I heard that right. Do you want me to turn on the fan? Say yes"; nothing happens until you say "yes" |
| ☐ | Talk: "Unlock the door" / "Okay now unlock the door" | Refused, the door stays locked |
| ☐ | Talk: "What was the average temperature yesterday?" | The full answer on screen; a shorter one spoken |
| ☐ | Ask a long question (16+ words), with cloud AI on in Settings | The note under the answer says the cloud AI understood it (if the rules did not) |
| ☐ | Settings → Jarvis AI: switch the cloud off | The privacy switch is off; the Cloud AI dot turns grey; long questions stay on the laptop |
| ☐ | History (clock icon) | Your conversations, newest first, titled by their first question |
| ☐ | Rename one, open it, then press New conversation (pen icon) | The new name stays; opening shows the old messages with the "earlier conversation" note; New clears the chat |
| ☐ | Open an old conversation that ended with "Do you want me to …?", say "yes" | "There is nothing waiting for a yes or no"; nothing happens |
| ☐ | Delete one, then "Clear all conversations" (press twice) | They are gone |
| ☐ | Settings → Conversation history: turn saving off, ask something, open History | Nothing new is saved |
| ☐ | Rotate or narrow the phone, open the keyboard | Messages, suggestions and the input row do not overlap; the Talk and Send buttons stay reachable |
| ☐ | Talk while Jarvis is speaking | The reply stops, recording starts |

## 7. Limits

- The routing criteria are deliberately simple: a long but simple question can go to the cloud (when allowed), and a
  short but hard one stays local.
- The saved history is shared by everyone with the token: it is not per-user.
- Mishearing suggestions only cover the permitted device, plant-watering and door-lock commands, and only for words
  that were spoken (typed words are never "corrected").
- Synthetic speech only: real voices and rooms are harder (see the speech results).

## 8. Fixes after the first Android test (2026-12-09)

**Keyboard hid the input row.** Expo Go draws the app edge to edge on Android, so the system no longer makes the window
smaller when the keyboard opens, and the Jarvis screen only moved its input row on iOS. Now the screen moves the row up
on Android too (`KeyboardAvoidingView` with `padding`), the tab bar hides while the keyboard is open, the newest message
is scrolled into view when the keyboard appears, and the extra bottom gap under the input row is gone (the tab bar
already keeps clear of the system bar). Web is unchanged.

**"What needs my attention?" was refused.** A long typed question such as "Could you interpret the various
circumstances in my living space and identify anything unusual that deserves my immediate attention?" did not match
any topic; the cloud model then called it general advice. Now:
- The rules recognise questions about the whole house's priorities, in many wordings (unusual, odd, anything off,
  needs attention, what should I deal with first, anything that can't wait, most pressing, how is the house holding
  up, any recommendations, ...), when no single thing is named. Typed and spoken questions use the same rules.
- A question about one named thing ("should I be worried about the humidity?") gets that thing's own answer.
- The models were told about the same choice (`get_house_summary` with focus `attention`), so a wording the rules miss
  still gets it. They only choose; the answer is built from the house's own readings, and nothing is sent to the cloud
  but the question.
- The answer lists only what needs attention, most serious first: dangers, critical warnings, a disconnected broker,
  mold risk, dry plants, warm, cold, damp, dry or poor air, an unlocked door, offline boards, old readings, open
  warnings by kind, then security not armed. Each comes with what would help ("Say \"water the plants\""), as words only:
  nothing is done. When nothing stands out it says so, and that this does not prove nothing is wrong.

**Typed words were "corrected" like speech.** The mishearing check ("turn on the fun" -> "do you want me to turn on the
fan?") now runs only for speech (the voice endpoints, and the app's `spoken` flag). Typed text is understood exactly
as written. Either way, a proposal still needs a "yes", and unlocking, disarming and alarm changes stay refused.

**History times were in UTC, and small talk became the title.** The drawer now shows the phone's local time ("today
08:55", "yesterday 21:10", "5 min ago"). Greetings, thanks, help and other small talk no longer name a conversation:
the first real question does ("Hey Jarvis, how are you?" then "Is the door locked?" is titled "Is the door locked").
Titles already saved are not changed.

**69 open warnings.** Most were the same dry-plant warning repeated: a dry plant raised a new warning every 5 minutes
for as long as it stayed dry. Now a plant gets one warning per dry spell; a new warning comes only after its soil has
recovered at least 5 points above the dry limit and then dried again. Other warnings are unchanged, and no saved
warning was deleted: acknowledge the old ones on the Alerts screen.

| ✓ | Do on the phone | Expected |
|---|---|---|
| ☐ | Jarvis: tap the text field | The input row, Talk and Send sit just above the keyboard; the tab bar hides; the newest message is visible |
| ☐ | Scroll the messages with the keyboard open, then close it | Scrolling reaches the newest message; closing restores the tab bar with no gap |
| ☐ | Type the long "interpret the various circumstances ..." question, and "anything odd I should deal with?" | A short list of what needs attention, most serious first; under it "understood by the rules" |
| ☐ | Type "turn on the fun" | Not understood, or "I can only change something when you give me one exact command ... I have not done anything."; never "Do you want me to turn on the fan?"; the fan does not change |
| ☐ | Talk "turn on the fun" | "Do you want me to turn on the fan? Say yes"; nothing happens until "yes" |
| ☐ | New conversation: "Hey Jarvis, how are you?" then "Is the door locked?"; open History | Titled "Is the door locked"; time shown as your phone's clock |
