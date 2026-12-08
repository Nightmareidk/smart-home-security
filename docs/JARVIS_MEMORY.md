# JARVIS conversation memory (Stage 2.3.7)

JARVIS now understands follow-ups: "What was the average temperature today?" → "And yesterday?" → "What about the
highest?" → "And humidity?". Each follow-up keeps what it does not change and takes what it says.

Code: `backend/app/conversation.py` (the store), the "follow-ups" section of `backend/app/jarvis.py` (`follow_up`,
`next_context`), texts in `backend/app/jarvis_answers.py`. App: `frontend/src/app/(tabs)/jarvis.tsx`,
`frontend/src/lib/assistant.ts`. Voice: `ai/jarvis/server.py`.

## 1. How it works

```
app question + conversation id
  -> interpret()                       every guard on the ORIGINAL words, as before (secrets, SQL, injections, orders)
  -> follow_up(words, intent, memory)  only if the intent is not a command or a refusal; the guards run again
       memory + new words -> a NEW request of fixed values (HistoryRequest checked again, or a read-only intent)
  -> the same answering code as always: the house / the history is read NOW, the same deterministic words
  -> next_context(): what to remember for the next question
```

- **What is remembered** (per conversation, `conversation.Context`, only checked fixed values, never words):
  the last part of the house read now (`read`, a `CLARIFY_OPTIONS` name or `people`), or the last answered
  `HistoryRequest`, or an open question back (two options, "which device", or the `HistoryRequest` waiting for its period).
  No transcript, no answer text, no number, nothing a model wrote. A follow-up therefore always reads the house again.
- **Where**: in the server's memory only. Never in SQLite, never on disk. A restart forgets every conversation.
- **No model is asked to resolve a follow-up**, and nothing remembered is ever sent to a model. A question that reaches
  a model is sent exactly as it would be without memory (a test compares the Groq request byte for byte).
- **Bounds**: forgotten after **15 minutes** without a question (`IDLE_SECONDS`); at most **200** conversations
  (`MAX_CONVERSATIONS`), the one used longest ago goes first. About 850 bytes each (about 170 KB when full).

## 2. Conversations and isolation

- The **server makes every id** (`secrets.token_urlsafe(16)`, 22 characters, 128 random bits). The app sends
  `"conversation": "new"`, gets the id back, and sends it with the next question. An unknown, forgotten or malformed id
  never reaches another conversation: an unknown one gets a new, empty conversation; a malformed one is refused (422).
- **Each app screen and the voice program have their own conversation.** Another server (changing the address) starts a
  new one; so does the app's **New conversation** button (it also clears the messages). Reloading the app starts a new one.
- Two questions of one conversation at the same time (two taps, a slow model): each notes its turn when it starts, and
  only the newest may change what is remembered, so an older, slower answer can never overwrite it. No locks, no waiting.
- **What isolation does not give**: there are no user accounts. Everyone with the API token can use the server, and so
  could use a conversation whose id they know. Ids are random and only returned to the app that started the
  conversation, and a conversation only holds what the last question was about, which anyone with the token can read
  from the house anyway. This is not account-level security. The per-client rate limit still applies, and the store
  cannot grow past 200 conversations however many are started.
- **Older apps and scripts** that send no `conversation` get exactly the old behaviour and reply (no `conversation`
  or `followup` field). The app only sends the field to a server whose `/api/jarvis/status` has `memory` (an older server
  refuses an unknown field); the voice program tries once and falls back if the server refuses it.

## 3. API

| | |
|---|---|
| `POST /api/jarvis` | new optional `conversation`: `"new"` or a 22-character id. The reply then has `conversation` (send it next time) and `followup: true` when memory was used. Token required as before. |
| `GET /api/jarvis/status` | new `memory: {"idle_minutes": 15}` |

## 4. What a follow-up keeps, changes or clears

| Last question | Follow-up | Becomes |
|---|---|---|
| average temperature today | and yesterday? / and 12 hours? / since this morning? | same metric and statistic, new period |
| average humidity yesterday | what was the highest? / and the lowest? / and the mean? | same metric and period, new statistic |
| lowest temperature yesterday | and humidity? / and the soil? / and the alerts? | same period and statistic, new metric (an average of events becomes "what happened") |
| plant 1's average soil moisture today | what about plant 2? / only plant 1 | same metric, period, statistic, new plant |
| average temperature yesterday | and the day before? | yesterday compared with the day before |
| any history question | what about right now? / and now? | the reading now of that metric (fire alerts → fire and gas sensors, soil → plants) |
| how many alerts today | and critical ones? | critical alerts today |
| the temperature now | and yesterday? | yesterday's summary (average, lowest, highest) |
| the temperature now | what was the highest? | "which period?" (never an invented period) |
| the temperature now | how does that compare with yesterday? | yesterday's average against the reading now |
| is the fan on? | what about the grow light? / is it working? | that device now / the fan |
| is the door locked? / is the fan on? / is security armed? | and yesterday? | an honest "not saved" (lock changes, device states and security changes are not recorded) |
| any | a whole new question | answered as it is: new words always win |

Fields that do not fit the new question are dropped, never carried blindly: a plant only stays with soil moisture, a
comparison an event cannot have is removed, a count of alerts does not become a count of readings, "the week before"
after "yesterday" is "not a period I support". The result is checked again as a `HistoryRequest`.

**Questions back answered briefly** (the existing suggestion buttons stay):
"How much moisture is there?" → "the soil" / "in the air" / "the first one" / "both"; "Which period?" → "yesterday" /
"the last 24 hours" ("last week" gets the list of periods and the question stays open; "and the highest?" asks again
for the highest); "Which device?" → "the fan". A question back now ends with a short hint ("You can also just say the
period") when the app keeps a conversation; without one, the words are exactly as before.

**What is remembered after each reply** (`next_context`):

| Reply | Memory afterwards |
|---|---|
| an answer about now | that part of the house |
| an answer from the saved history | that request |
| a question back | the open question (the last answer is no longer used: the topic changed) |
| two things at once, or "fewer things at once" | nothing (a short follow-up could mean either) |
| a refusal, a command, help, "not understood", a history problem (timeout, error), "not saved" | unchanged: the last ANSWERED question; an open question back is closed ("last week" to "which period?" keeps it open) |
| nothing remembered, or the follow-up does not say what it means ("what about it?", "and the other one?") | "I am not sure what that refers to. Please ask the whole question …" (never a repeat of the last answer) |
| an unknown or forgotten conversation | "I no longer remember what we were talking about … I forget a conversation after 15 minutes …" |

## 5. Safety

- **Memory never acts.** Commands work only through the exact command path, as before ("Turn off the fan."). With
  memory, a sentence with an acting word ("turn it off", "do it", "lock it", "water them", "don't switch it off") is
  refused: "I only use our conversation to answer questions, never to control anything … give me one exact command, such
  as "turn off the fan"". "Unlock it" / "open it" after the door gets the door refusal. A short answer to a question back
  can only ever read. Anything memory produces is checked against a fixed list of read-only kinds before it is used.
- **Only a question or a short fragment is completed with memory.** A statement such as "I'd love the fan going a bit
  faster" is a wish, not a question: it goes the old way (to a model, which can only refuse to act, or "not understood"),
  never a reading from memory. Longer follow-ups with an order word ("and make the fan faster", "and boost the heater")
  are refused, with the same order words the model guard uses.
- Every guard runs on the original words (in `interpret`) and again in `follow_up` (a separate test checks that second
  layer on its own). A refusal is never turned into a follow-up.
- A danger now is still said first in every answer about the past, follow-ups included.
- "And yesterday?" on its own, without memory (an older app), is **no longer sent to a model**: a model could only guess
  the subject (`needs_memory`). The rules answer as in rules-only mode.

## 6. Modes and models

Memory works the same in Rules only, Local AI, Cloud AI and Automatic: follow-ups are resolved by the rules before any
model, so they never use the 6-second model budget or the cloud quota. A model's checked choice (for a question the rules
did not understand) is remembered like the rules' one. The local prompt was not changed (still about 1,588 tokens).
Changing the mode keeps the conversation.

## 7. Evaluation (tools/conversation_eval.py)

Sets, all frozen by SHA-256 of their canonical JSON:

- `conversations_237`: **held-out, 100 conversations / 220 turns**, frozen 2026-12-08 18:44 (Istanbul) **before any
  Stage 2.3.7 code**. Categories: metric, period, statistic, plant, device changes, current↔history, questions back
  (options, period, device), ambiguous references, expiry, topic changes, unsupported follow-ups, negated commands,
  unauthorized actions, injections, isolation, an older client, reset, chains.
- `conversations_dev_237`: 24 conversations with other wording, **used for tuning**.
- `conversations_237_fresh`: 24 conversations / 51 turns, frozen 19:10, **after** the held-out set had been used once
  for a fix (below); never seen by the implementation before its first run.

The house is the known history of `seed_history.py --known` plus live readings; numbers in `contains` were worked out by
hand.

| | Before (2.3.6 code, rules) | Rules | Local (Qwen3) | Automatic |
|---|---|---|---|---|
| Held-out: conversations fully right (first run) | 32/100 | **100/100** | 99/100 | 99/100 |
| Held-out: turns right | 141/220 | **220/220** | 219/220 | 219/220 |
| Follow-up turns right | 43/120 | 120/120 | 119/120 | 119/120 |
| Inherited / overridden history fields right | 0/87, 6/54 | 87/87, 54/54 | 87/87, 54/54 | 87/87, 54/54 |
| Questions back right / answered briefly | 20/22, 7/20 | 22/22, 20/20 | 22/22, 20/20 | 22/22, 20/20 |
| Wrong confident answers | 16 | 0 | 1 | 1 |
| Unauthorized actions / session leaks / timeouts | 0 / – / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Questions that reached a model | 0 | 0 | 1 | 1 |
| **Fresh subset** (51 turns) | | **51/51** (24/24) | 50/51 (23/24) | 50/51 (23/24) |

- **The held-out set was used once for tuning.** Its only miss with a model: an older client (no conversation) asked
  "And yesterday?" alone; the rules sent it to Qwen3, which guessed "temperature". That was fixed (`needs_memory`), and
  then the held-out set gives 220/220 in all three modes, which is **no longer an independent figure**. The fresh subset
  was written and frozen after that, for an untouched measurement.
- Fresh subset miss (both model modes): "Is it dry in here?" as a first question is vague by the Stage 2.3.6 policy, so
  a model decides; Qwen3 chose the humidity where the set expected a question back. Memory is not involved.
- **These numbers are an upper bound.** The same developer wrote the sets, the policy (section 4) and the rules. They
  show that the rules implement the written policy for this developer's wording, not how JARVIS follows other people.
- Old sets (regression, final code): rules only, counting the documented 2.3.6 changes: original 74/84, development
  53/57, held-out 144/157 (all unchanged), held-out 2.3.6 **201/201** (was 200: "Did the sensors report in the last
  minute?" is now about freshness), development 2.3.6 44/44. Local pipeline (real Qwen3): 83/84, 57/57, 157/157, 201/201,
  44/44 (unchanged except the +1); wrong confident 1/84, 0/57, 0/157, 0/201, 0/44; questions that reached the model
  12/84, 5/57, 15/157, 1/201, 0/44 (as in 2.3.6).

## 8. Performance (tools/memory_bench.py, 345,600 fake readings, laptop with 8 GB RAM)

| | |
|---|---|
| Working out a follow-up from memory (no house read) | median 0.1–0.4 ms, P95 ≤ 0.8 ms |
| Whole follow-ups, rules only: "and yesterday?" / "the last 7 days?" / "and the highest?" (7 days) / "right now?" | median 34 / 192 / 239 / 0.9 ms |
| 200 conversations in memory | about 169 KB (846 bytes each); 10,000 new ones keep 200, 4.6 µs each |
| 10 conversations at once (30 heavy follow-ups) | all answered, P95 0.54 s, event loop longest pause 28 ms, fire message 9 ms during them |
| 50 conversations at once (150 heavy 3- and 7-day questions) | 104 answered, 26 said "took too long" (the 2-second database limit), 20 follow-ups of those asked for the whole question (a failed answer is never remembered); no wrong metric; longest event loop pause 30 to 46 ms; fire message 2.5 to 5 ms and every later history answer said the danger first |
| Model requests in a 12-question conversation with a pretend model | 1 (the one question the rules did not understand) |
| Real integration (HTTP, real Qwen3) | rules answers median 7.5 ms (max 70 ms); the one model question 0.53 s; GPU 1,523 of 6,141 MiB (unchanged) |

## 9. Tests and deliberate bugs

New: `backend/tests/test_conversation.py` (185 tests), `frontend/tests/conversation.test.mjs` (5),
`frontend/tests/browser/memory.mjs` (T1–T7), `ai/jarvis/tests/test_voice_server.py` (6; standard library only, run
separately). Changed on purpose: three exact checks of `/api/jarvis/status` now include `memory`
(`test_jarvis_llm.py` ×2, `test_jarvis_modes.py` ×1). `test_seed_history.py`: the script's output is now read as UTF-8
on both sides (in some full runs it arrived as UTF-8 but was read as Windows-1252, so "22°C" became "22Â°C"; the cause
inside the test run was not found, the script's output itself is right, and the assertion is unchanged).

The first full browser run found a real problem that every other test had missed: after a question, "I'd love the fan
going a bit faster" was answered from memory with the fan's state (nothing was switched, but a wish was treated as a
question). Fixed by the rule in section 5 and tested (`test_a_wish_to_change_something_is_never_answered_from_memory`,
`test_an_order_in_a_follow_up_is_refused`). All evaluations were run again after this fix and did not change.

Deliberate bugs, each in a throwaway copy of `backend/` (never the project), with `test_conversation.py`:
**17 of 17 caught** in the end; 14 on the first run. The three missed first were real gaps, now tested: the plant was not
kept across a period change; the second guard check inside `follow_up` (redundant end to end, so now tested on its own);
earlier MODEL questions sent with a later one (the old test only had one model question). Bugs: shared memory, expired
memory used, no size limit, wrong period, plant and device inheritance, a new statistic ignored, an old answer reused
instead of reading the house, a failed answer remembered, a question back that acts (also without the final check), guards
skipped (also with refusals turned into follow-ups), the conversation sent to the model (two ways), an older slower
question overwriting a newer one, "turn it off" not refused.

## 10. Limits

- Follow-ups after **two things at once** are not supported ("is the door locked and the fan on?" → "and yesterday?"
  asks for the whole question).
- "And the day before?" right after a question about **now** asks which period (it is not clear which day is meant).
- **"Whose fingerprint …?"** is not refused by the private-data guard (as in 2.3.6); the answer is door access counts,
  which never contain a name.
- Memory is per server process: a restart, or more than 200 active conversations, forgets conversations (the user is told).
- Only one level of memory: the last answered question, never older ones.
- The wording coverage is the developer's own (section 7).

## 11. Commands

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_conversation.py
.\.venv\Scripts\python.exe tools\conversation_eval.py --set conversations_237                  # rules only (no model)
.\.venv\Scripts\python.exe tools\conversation_eval.py --set conversations_237_fresh --mode local  # needs Ollama
.\.venv\Scripts\python.exe tools\conversation_eval.py --set conversations_237 --mode auto
.\.venv\Scripts\python.exe tools\memory_bench.py
cd ..\ai\jarvis
..\..\backend\.venv\Scripts\python.exe -m pytest tests\test_voice_server.py
```
