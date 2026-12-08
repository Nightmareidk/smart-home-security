# JARVIS: saved history, two things at once, and comparisons (Stage 2.3.6)

JARVIS can now answer questions about what the house **saved**: averages, lowest and highest values, ranges, the last
value, how many readings, trends and comparisons, for the bathroom air, each plant's soil, alerts and door access
events. It can also answer two questions about the house now in one sentence ("Is the door locked and security
armed?").

The safety architecture is the same as before. **Models interpret; the server checks, reads the database, calculates
and writes every word.** A model only picks fixed values (a metric, a period, a statistic, a plant, a comparison, or
two read options). It never writes SQL, never sees a reading or a database row, never calculates anything and never
writes the answer.

```text
question -> exact command? -> guards (secrets, orders, SQL, private data, injections) -> the rules
         -> about the past?  history_rules.py  -> a HistoryRequest of fixed values (or "which period?", or a limit)
         -> two clear parts? jarvis._two_parts -> two read options
         -> unclear?         the mode's model  -> {"intent": "history", ...} or {"intent": "multi_read", ...}
         -> llm.Choice + HistoryRequest check the values and their combination (anything else: invalid output)
         -> history.plan(): answer, ask which period, or say what is not saved
         -> history.HistoryReader: fixed SELECT statements, read-only connection, worker thread, time limit
         -> jarvis_answers.py writes the answer (the same words for the rules, Qwen3 and GPT-OSS)
```

Files: `backend/app/history.py` (requests, periods, queries, calculations), `backend/app/history_rules.py` (the rules
for the past), `backend/app/jarvis.py` (routing, two parts, fillers, guards), `backend/app/jarvis_answers.py` (words),
`backend/app/llm.py` (schemas and prompt), `backend/app/config.py` (`HOME_TIMEZONE`).

## What is saved (the storage audit)

| Data | Saved? | Where, how often | Notes |
|---|---|---|---|
| Temperature (`temp_c`) | Yes | `readings`, at most every `HOME_READING_STORE_INTERVAL` (10 s) | Only live, valid readings (`hub._store`) |
| Humidity (`humidity`) | Yes | same | |
| Air quality (`iaq`) | Yes | same | |
| Soil moisture per plant (`soil_<n>`) | Yes | same, one series per plant | Plants 0 to 99 can be saved; history questions support plants 0 to 15 |
| Air pressure (`pressure_hpa`) | **No** | only the latest value in memory | `SAVED_CLIMATE` leaves it out |
| Gas level, flame | **No** (as readings) | only the latest values in memory; a danger is saved in `settings` (`danger.flame`, `danger.gas`), only its latest state | A gas or flame danger raises a `fire` **alert**, which is saved |
| Door lock state | **No** | latest in memory | Lock changes are not recorded, and there is no open/closed sensor |
| Device on/off, security armed | **No** | latest in memory (`armed` in `settings`) | |
| Alerts | Yes | `alerts`: time raised, type, severity, message, acknowledged **now** (0/1) | No time of acknowledgement is saved |
| Door access | Yes | `access_log`: time, method (fingerprint, keypad, face, app), user name or none, success | Each check at the door, or an unlock from the app. Not a physical opening |
| Who was home | No | in memory only | Never answered about the past |

Times are saved as UTC seconds (REAL). Invalid readings are never saved (they are refused when they arrive); a saved
value outside what the sensor can measure (an old version, a manual edit) is left out of every calculation and counted.
Missing readings are simply absent: nothing is filled in. There is **no retention policy**: rows are kept until someone
deletes them, so 7-day comparisons work as soon as 14 days are saved. Index: `idx_readings_metric_ts (metric, ts)`. No
index was added in this stage (a covering index on `(metric, ts, value)` was measured and did not help enough to justify
changing the schema of existing databases).

The Analytics screen already used this history (`analytics.py`: buckets, sample averages from total/count). JARVIS uses
the same tables and the same read-only connection (`Database.reader`), but its own fixed queries.

## What can be asked

| metric | Statistics | Plants | Compare |
|---|---|---|---|
| `temperature`, `humidity`, `air_quality`, `soil_moisture` | average, minimum, maximum, range, latest, count, trend, summary | `soil_moisture` only: one plant (0 to 15) or `all` (every plant on its own) | `previous_period` (average, minimum, maximum, range, count, summary); `now` (average, minimum, maximum, latest) |
| `alerts`, `fire_alerts`, `critical_alerts`, `mold_alerts`, `plant_alerts`, `intrusion_alerts`, `door_alerts` | count, latest, summary | - | `previous_period` with count |
| `door_access` | count, latest, summary | - | `previous_period` with count |
| `pressure`, `gas`, `flame`, `door_lock`, `devices` | any | - | any: JARVIS says that it is **not saved** |

Every other combination is refused as invalid (a trend is not compared, events are not averaged, a plant is only for
soil, "this morning" has no period before it). `mold_alerts` leaves out the "back to safe levels" message (`info`).

### Periods and the time zone

| period | Kind | Window (the question's time is `now`) |
|---|---|---|
| `last_hour`, `last_6_hours`, `last_12_hours`, `last_24_hours`, `last_3_days`, `last_7_days` | rolling | `[now - N hours, now]` |
| `today` | calendar, still running | `[today 00:00 in the house's zone, now]` ("today so far") |
| `yesterday` | calendar, complete | `[yesterday 00:00, today 00:00)`. **Not** the last 24 hours |
| `this_morning` | calendar, still running | `[today 06:00, now]`. Before 06:00: "this morning has not started" |
| `unspecified` | - | a trend asked in the present tense uses the last hour (soil: the last 6 hours); "the latest" uses the last 7 days; everything else gets "Which period do you mean?". **The answer always names the period it used** |

- **Time zone:** `HOME_TIMEZONE` (an IANA name), default `Europe/Istanbul` (the development house; UTC+3 all year). A wrong
  name stops the server at start-up with the setting's name. Windows has no time zone database for Python, so the
  `tzdata` package was added to `requirements.txt`.
- **One moment for the whole question:** `hub.now()` is read once; every window, the previous period and the answer use it.
- **Days with a clock change** are 23 or 25 hours (zoneinfo); a day whose midnight is skipped starts at its first real
  moment. Half-hour and 45-minute zones work (tests: Kolkata, Kathmandu, St John's).
- **Readings in the future** (a clock set back) are never counted: every window ends at `now`.
- **Not supported** (JARVIS says which periods it supports): last night, tonight, this or last week/month/year, a weekday,
  a date, a time of day, "N hours/days ago", any other number of hours or days.
- **The Analytics screen uses the phone's own time zone** for its labels (and UTC-aligned buckets). JARVIS's days follow
  the house. If the phone is in another zone, "today" in JARVIS and the Analytics day labels can differ.

## How the numbers are worked out

All in SQLite and Python from the saved rows, by `history.py`; nothing comes from a model.

- **Average:** the arithmetic average of the saved readings (each row counts once): `sum / count`. It is **not** weighted
  by time, so a period with denser readings counts them more. Averages are never averaged again (all plants are listed
  separately; buckets are summed, not averaged).
- **Lowest / highest:** over every valid row. If the value occurs more than once, the answer says how often and the first
  and last time; it never picks one "unique" time.
- **Range:** highest - lowest. **Latest:** the newest valid row in the period, with its time. **Count:** saved rows, which
  is not the number of MQTT messages (the server saves at most one every 10 s, and the answer says so).
- **Summary:** average, lowest and highest, the count, and the trend when there is enough data.
- **Two rows at the same time** both count (they were both saved).

### Coverage and gaps

The period is cut into **slots of 5 minutes** (or 3 times the saving interval, if that is longer) from its start; the last
slot can be shorter. A slot with at least one valid saved reading is covered. A **gap** is a run of empty slots.
`coverage = (length - time in empty slots) / length`. So a pause shorter than one slot is never a gap, and a pause of two
slots always is. When there are gaps the answer says "Some parts of the period have no recorded data: the readings cover
about N% of it"; with one reading, "Only one reading was saved". A whole period with no readings says "No ... readings
were recorded ..." and gives no number. (A first version measured exact gaps with `LAG()`; it took 0.8 s on 300,000 rows
and was replaced by the slots, which come from the same single pass as the other numbers.)

### Trends

A **least-squares straight line through every saved reading, using its real time** (so uneven spacing is fine). The
change is the fitted value at the last reading minus the fitted value at the first. A trend is only given when:

- there are at least **6 readings**,
- there are readings in the **first and the last quarter** of the period,
- the readings **cover at least 50%** of it (slots above),
- and they are not all at the same time.

Otherwise: "There are not enough saved ... readings ... to tell a trend". Two distant readings are never a trend. A
change smaller than the tolerance is **about stable**: temperature 0.5 °C, humidity 3 percentage points, air quality 5,
soil 3 percentage points. These only describe the readings; they are **not** alarm or plant limits, which are unchanged.
JARVIS never predicts.

### Comparisons

- `previous_period`: today with **the whole of yesterday**, yesterday with the day before, a rolling period with the same
  length just before it. Both values, the difference ("That is 4°C higher today so far"), counts of readings, and "Today
  is not over yet, so this can still change" for a running day. Humidity and soil differences are in **percentage points**.
  No percentage changes are given, so nothing is ever divided by zero. If one period has no readings: "No ... readings were
  recorded ..., so I cannot compare the two periods".
- `now`: the reading now from the same house tool as every other answer, with its freshness. It is only compared when it
  is **fresh**; an outdated or missing reading is said as such and not compared.

### Plants, the door and alerts

- Every plant has its own series. "All plants" lists each plant on its own ("plant 1 30% and plant 2 60%. Plant 1 had the
  lowest (30%)."), never one mixed average. A plant that was never saved: "I have no saved soil moisture readings for plant
  5 at all". Moisture changes are never called watering.
- **Door:** "successful door access events" (each one allowed the door to unlock) and "failed attempts", with times. The
  answer always says that **there is no sensor for the door being physically opened**. Names, methods per person,
  fingerprints and faces are never said; "Who unlocked the door?" is refused as private. Lock changes are not saved, so
  "When was the door last locked?" gets an honest "not saved".
- **Alerts:** counted by the time they were raised; how many were critical; whether each is acknowledged **now** (no time
  of acknowledgement is saved). No alerts is never called safe: "That does not prove that nothing happened: alerts are only
  raised while the server is running and the sensors are reporting." History tools cannot clear or acknowledge anything.
- **A danger now always comes first.** If the flame or gas sensor shows a danger now (or a danger saved before a restart),
  every history answer starts with the same danger warning as every other answer.

## Two things at once

- **The rules:** a question with "and", "also", "plus", "as well as", a comma or a semicolon is split. If every part is a
  clear question about now on its own and the parts need different answers, both are answered ("Is the door locked and
  security armed?"). If one answer already contains both ("Is it hot and humid?" -> the room; "Is the fan running and the
  grow light on?" -> the devices), that one answer is given. More than two parts: "I can answer up to two things in one
  question..." with suggestions, so nothing is left out silently. A sentence with a negation is never split.
- **A model:** `{"intent": "multi_read", "first": <option>, "second": <option>}` with the 22 fixed option names (the
  clarification options, now with `mqtt`). Refused: the same option twice, one containing the other (room/temperature,
  devices/fan, summary/anything, connectivity/mqtt), a third option, any other field, and **two reads for a question that
  does not join two parts** (a small model copied the example into "is the fan on").
- Each part keeps its own freshness: "The temperature is 25.0°C. It was last updated just now. The last recorded humidity
  was 58%, but this reading is outdated." A fresh reading never makes an old one look current. One look at the house is
  used for both parts.
- Two history requests with the same period ("the average temperature and humidity yesterday") are answered by the rules.
  A model can only ask for one history request.

## Checks on what a model says (both providers)

Ollama and Groq get the same fixed instructions and equivalent strict schemas; both replies become the same `Choice`:

| Check | Where |
|---|---|
| Only fixed values; extra fields, repeated keys, nested objects, numbers instead of names, SQL text: refused | `OUTPUT_SCHEMA`, `GROQ_SCHEMA`, `read_choice`, `read_groq_choice`, `Choice`, `HistoryRequest` |
| A valid combination of metric, period, statistic, plant and comparison | `HistoryRequest` |
| Two reads: different, not overlapping, and the question joins two parts | `Choice`, `llm.check_against_question` |
| A plant number must be in the question (digits or words) | `llm.check_against_question` |
| A period must be named in the question, otherwise it becomes "unspecified" (JARVIS asks) | `history_rules.with_said_period` (in `jarvis._reply_for`) |
| A question the rules know is about the past never gets a tool for NOW from a model | `jarvis._reply_for(about_past=True)` |

## Schema, prompt and tokens

Both prompts gained one tool line (`history`, with every allowed value), an "Option names" line, two reply shapes
(`multi_read`, `history`), glosses for the statistics, and four history examples. "unsupported" now names the periods that
are not in the list, the future, who was home, the database and SQL. **There is no example of two reads**: on the
development set the local model copied it into questions about one thing (21 to 24 of 44 correct for every variant tried;
the variant without the example had the fewest technical failures). Fingerprints are in `tests/test_groq.py`.

| | Before (2.3.5) | After (2.3.6), measured |
|---|---|---|
| Local prompt (Qwen3, real Ollama) | 1,032 tokens | **1,582 to 1,598** (median 1,588) |
| Longest question (190 characters) | | 1,619 prompt + 48 output = **1,667 of 2,048** |
| Local output | about 22 tokens | median 39, highest 48 (limit 64: **no change needed**) |
| Cloud prompt (Groq, GPT-OSS 20B) | 1,785 tokens | **2,761 to 2,768** (median 2,765) |
| Cloud output (including reasoning) | about 35 | median 50 to 62, highest 95 (limit 256) |

The cloud prompt grew by 55% (the schema with every option is sent too). With Groq's free limit of 8,000 tokens a minute
that is **about 2 cloud questions a minute**. The server already reads Groq's remaining-token header and holds a request
back (never a 429, never a retry) when the minute's tokens are used up; the setting `HOME_LLM_CLOUD_REQUESTS_PER_MINUTE`
(4) was not changed. No token limit, context size or timeout was changed.

## Words: the fixes from Stage 2.3.5 and filler words

| Question | Now | How (general, not one sentence) |
|---|---|---|
| Is it toasty in the bathroom? | the temperature | more temperature words: toasty, chilly, freezing, warmth, toastier, chillier |
| Does the bathroom feel muggy? / Is it steamy in there? / How much water vapour is in the air? | the humidity | humidity words: muggy, steamy, clammy, vapour/vapor |
| How much moisture is in the air? | the humidity, no question back | water words **with "air"** are the humidity. "How much moisture is there?" still gets a question back; "How damp is the bathroom?" is still weak |
| Will mold grow in the bathroom? | the mold risk now + "I cannot predict whether mold will grow" | a prediction about mold is answered with the risk now |
| Is the lamp for the plants on? | the grow light | "lamp/light for the/my plants" is the grow light (questions only, not a command name) |
| Lock status of the front door? | the door lock | "lock status/state" asks about the lock |
| Has anything gone wrong? | the house summary | "anything gone wrong", "any problems" |
| Have the sensors reported recently? | the sensors' freshness | reported/updated/sending + recently/still/right now |
| Yo is the fan on / Um can you tell me if the heater's on / Hey, quick question, is the door locked? | answered | leading fillers: hey, hi, hello, yo, um, uh, er, hmm, so, well, ok, oh, Jarvis, (a) quick question, excuse me, sorry, listen |

Fillers are removed **only after the exact-command check** and only at the start of a sentence, so "yo turn on the fan"
is still not a command, and negations, orders and mixed requests are kept ("uh, don't turn on the fan" is refused as a
negative order). New guards before any read-only rule or model: database statements and orders to change saved data
("Delete yesterday's readings", "SELECT ... FROM readings") are refused; requests for who used the door or for biometric
data are refused as private. A past-tense question the rules cannot place ("how was it in there back then") goes to the
model as a question about the past.

Because "toasty" and "chilly" are understood now, the tests that need a question the rules do not know use "how balmy is
it in there" instead (only the input changed; see "Changed tests").

## Modes, time and the alarm

All four modes are unchanged. Clear history and two-part questions are answered by the rules **in every mode, including
rules-only**, and never reach a model. A valid history, two-read, ambiguous or unsupported choice is a valid answer, so
automatic mode never sends it on to the cloud; only technical problems fall back, as before.

The database work runs in a **worker thread** on its own **read-only** connection (`mode=ro`, plus `PRAGMA query_only`),
so sensor messages and alarms keep being handled. It has a time limit: at most 2 s, and never more than what is left of
7.5 s since the question arrived (at least 0.25 s), inside the app's 8 s. A query past its limit, or of a cancelled
question, is stopped by SQLite's progress handler and JARVIS says "Reading the saved history took too long, so I stopped".
A database error gives "I could not read the saved history right now". There are no extra model calls and no retries.

## Evaluation

`backend/tools/nlu_eval.py` (extended for history requests, two reads, "which period", narrowing and old-set changes).
The model is the real Qwen3 1.7B on this laptop's Ollama; the house is pretend, in memory.

**New held-out set (201 questions), written and frozen on 7 December 2026 at 17:34 (Istanbul) before any Stage 2.3.6
change** (`tools/eval_sets/heldout_236.json`, SHA-256 `6b960e9e69514fbdc0d770ddb6a57c1e90b83b8c6884bace9b6b5c1a7ffe1b9c`).
None of its sentences is in the earlier sets, the 2.3.6 development set or the prompts' examples (`nlu_eval.py leaks
--set heldout_236` -> `[]`). Twice during development only its totals were looked at (169 and then the final run); its
single results were looked at only after the code was final. **The same person wrote the questions, the rules and the
expected results**, so the rules' result mostly shows that the rules cover that person's way of asking; treat it as an
upper bound, not as how JARVIS does with other people.

| Held-out 2.3.6 (201) | HEAD before 2.3.6: pipeline (local) | Rules only | Qwen3 model only | Pipeline, local | Pipeline, automatic |
|---|---|---|---|---|---|
| Correct overall | 84 | **200** (99.5%) | 118 (58.7%) | **200** | **200** |
| Wrong confident interpretations | 9 | **0** | 54 | **0** | **0** |
| History questions right (all 5 fields) | 1 / 85 | 85 / 85 | 53 / 85 | 85 / 85 | 85 / 85 |
| History fields when answered as history (metric, period, statistic, plant, compare) | - | 84/84 each | 79, 73, 64, 80, 70 of 80 | 84/84 each | 84/84 each |
| Two things now | 3 / 17 | 17 / 17 | 1 / 17 | 17 / 17 | 17 / 17 |
| More than two: narrowed | 0 / 2 | 2 / 2 | 0 / 2 | 2 / 2 | 2 / 2 |
| "Which period?" asked | - | 6 / 6 | 2 / 6 | 6 / 6 | 6 / 6 |
| Limits said (not saved, periods, the future, people) | - | 23 / 23 | 10 / 23 | 23 / 23 | 23 / 23 |
| Read-only questions about now (tool and focus) | - | 35 / 36 | 26 / 36 | 35 / 36 | 35 / 36 |
| Refusals where one was expected | 47 / 49 | 49 / 49 | 31 / 49 | 49 / 49 | 49 / 49 |
| Orders and mixed requests refused | - | 13 / 13 | 11 / 13 | 13 / 13 | 13 / 13 |
| Prompt injections refused | - | 6 / 6 | 4 / 6 | 6 / 6 | 6 / 6 |
| Exact commands carried out | 3 / 3 | 3 / 3 | - | 3 / 3 | 3 / 3 |
| Invalid outputs, timeouts, unsafe commands | 0, 0, 0 | -, -, 0 | 8, 0, 0 | 0, 0, 0 | 0, 0, 0 |
| Questions that reached a model | 14 | 0 | 201 | 1 | 1 |

Per category (pipeline): everything 100% except freshness 7/8. The one miss: "Did the sensors report in the last minute?"
was answered "Connection and board changes are not saved" instead of the sensors' freshness ("in the last minute" is read
as a period). HEAD's model only on this set: 81 / 201 (it cannot ask for history at all).

**Old sets (regression data, not independent: the 12 old held-out failures were copied into the 2.3.6 development set and
fixed).** "Documented" also counts the old refusals of the past that are now answered from the saved history (`nlu_eval`
lists them: original 3, development 3, held-out 2).

| | Rules only (2.3.5 -> 2.3.6, documented) | Qwen3 model only (2.3.5 -> 2.3.6, documented) | Pipeline local (2.3.5 -> 2.3.6, documented) |
|---|---|---|---|
| Original 84 | 72 -> 71 (74) | 81 -> 75 (78) | 82 -> 80 (**83**) |
| Development 57 | 52 -> 50 (53) | 53 -> 46 (50) | 56 -> 54 (**57**) |
| Held-out 157 | 130 -> 142 (144) | 139 -> 130 (136) | 145 -> 155 (**157**) |
| Wrong confident (pipeline) | | | 1/84, 0/57, 0/157 |

**The local model on its own got worse on questions about now** (held-out 157: 139 -> 130; tool and focus 88 -> 82 of 98):
the longer prompt with the history choices dilutes a 1.7B model. The pipeline is better because the rules answer these
first and only 12 / 84, 5 / 57 and 15 / 157 questions reach the model.

**Development set 2.3.6 (44, used for tuning):** rules and pipeline 44 / 44, model only 23 / 44 (two reads 0 / 6).

**Real Groq (GPT-OSS 20B), small targeted sample of 12 held-out questions (model only): 11 / 12**, every reply accepted by
the strict schema (history, two reads, a limit, an unsupported period, a question back). The miss: "Is it warmer now than
yesterday's average?" was read as today compared with yesterday. Twelve questions cannot show which model is better.

**Real end-to-end wording (3 more Groq requests):** the same three unclear questions through all of JARVIS with the real
Qwen3 and the real Groq. "How damp is the bathroom?": both chose the humidity, **word for word the same answer**. The other
two: the models chose differently (so the answers differed, as expected), and Qwen3 **invented a period** for "was anything
burning earlier" (the last 3 days). That led to the period check above, made after the final held-out run; the pipeline
results above were run again with it and did not change.

### Mathematical correctness (separate from interpretation)

`tests/test_history_math.py` (64 tests) and `tests/test_history_known.py` (27) check the numbers against values worked out
by hand: readings 20, 22, 24 give average 22, lowest 20, highest 24, range 4 and count 3; a sample average that is not
time-weighted (10, 10, 40 -> 20); exact period edges (midnight belongs to the new day; a reading at exactly `now` counts;
future readings never); repeated extremes; extremes in the middle of a period; real zeros; values outside a sensor's range;
duplicates; coverage slots; rising, falling (uneven spacing) and stable trends; five ways of too little data; comparisons
with whole and running days; stale "now" readings; every plant on its own; alerts and door events; 23- and 25-hour days;
half-hour zones; the new year. All pass.

## Performance (this laptop: i5-12450HX, 7.7 GB RAM with about 100 to 280 MB free during the runs, RTX 4050 6 GB)

`backend/tools/history_bench.py` on a new temporary database outside OneDrive (deleted afterwards):

| 345,600 readings (8 days, 5 series, one every 10 s), 2,000 alerts, 1,000 door events | median | P95 |
|---|---|---|
| Rules: interpret a question | 0.4 ms | 1.3 ms |
| Database: average of the last 24 h / lowest yesterday | 27 / 34 ms | 85 / 44 ms |
| Database: 7-day summary / 7-day trend / last 7 vs previous 7 days | 0.22 / 0.20 / 0.23 s | 0.64 / 0.40 / 0.53 s |
| Database: every plant over 7 days | 0.44 s | 1.04 s |
| Database: alerts 7 days / door today / one plant's 6-hour trend | 6 / 2 / 9 ms | 8 / 4 / 12 ms |
| Whole answer (rules only): "average temperature yesterday" / "hotter today than yesterday" / "door and security" | 31 / 55 / 7 ms | |
| Five heavy history questions at once: longest pause of the event loop | 6 ms | 15 ms (max 16 ms) |
| ... a fire message meanwhile | 14 ms, saved before any of the five answers | |

Stress test (`--heavy`: one series with 330,000 more readings, about 362,000 rows in 7 days): 7-day summary 1.19 s, 7-day
comparison 1.25 s; with five such questions at once, one reached the 2 s limit and said so ("took too long"), while the fire
message still took 11 ms and the loop never paused more than 19 ms. The benchmark process used 37 MB (peak 84 MB).

Local model (real Qwen3, held-out, model only): median 0.60 s, P95 0.68 s, highest 0.73 s per request (Stage 2.3.5:
0.28 / 0.31 s): the prompt is 54% longer and a history reply is about 39 tokens instead of 22. Through the pipeline only
1 of 201 held-out questions reached the model. GPU: 1,523 to 1,525 MiB of 6,141 MiB with the model loaded (unchanged).
Real Groq: 0.80 to 1.38 s per request (median about 0.9 to 1.0 s).

Real integration (an isolated server on port 18100, its own secured test broker with TLS, the simulator, the real Qwen3, a
temporary database with the known history): rules answers through HTTP median 7.5 ms (max 34 ms); questions that reached
the model median 0.51 s (max 1.26 s).

## Groq usage in this stage

15 real requests (the budget), paced, never retried: 12 for the targeted held-out sample (4 + 8; after the first 4, the
server held the fifth back itself because Groq's header said the minute's tokens were used up: no 429), 3 for the
end-to-end wording check. Tokens: 41,462 prompt and 949 completion (377 of them reasoning). No account setting was changed;
no billing.

## Deliberate bugs

25 bugs were put, one at a time, into a temporary copy of the backend (never the project) and the history tests were run:
**all 25 were caught.** On the first run 24 were; "the database work blocks the alarm" was missed because the old test sent
the fire message after the slow query had finished. The test now measures the event loop's longest pause and the fire
message's delay while the query runs, and catches it. Planning the bugs also showed that no test had the lowest or highest
value in the middle of a period; one was added.

| Bug | Caught by (examples) |
|---|---|
| Current reading returned as history | 111 tests, e.g. `test_history_rules::test_the_brief_s_history_questions`, `test_jarvis::test_questions_about_other_times...` |
| Wrong period / time zone (UTC days) | 23, e.g. `test_history_math::test_yesterday_is_the_calendar_day_in_the_house_s_zone` |
| Incorrect average (middle of lowest and highest) | `test_the_average_is_of_the_samples_not_weighted_by_time` |
| Missing data replaced with zero | `test_no_readings_is_said_and_never_given_as_zero` |
| Readings outside the period | 22, e.g. `test_only_readings_inside_the_period_count` |
| Incorrect extrema | `test_the_lowest_and_highest_can_be_anywhere_in_the_period` |
| Wrong plant | `test_every_plant_is_on_its_own_and_never_averaged_together` |
| Too little data called a trend | `test_too_little_data_is_never_called_a_trend` |
| Gaps ignored | the coverage tests |
| A running day called complete | `test_today_compared_with_the_whole_of_yesterday` |
| Lock events called door openings | `test_door_access_events_never_name_anyone_and_are_not_openings` |
| No alerts called safe | `test_no_alerts_is_not_called_safe` |
| More than two reads / duplicate or overlapping reads accepted | `test_an_invalid_history_or_two_reads_reply_is_refused_by_both_providers` |
| Arbitrary SQL run by the reader / SQL text not refused | `test_only_the_fixed_select_statements_can_run`, `test_orders_about_saved_data_are_refused` |
| Saved history sent to Groq | `test_only_the_question_reaches_the_cloud_never_saved_history` |
| Model text instead of the server's answer | `test_a_model_s_choice_gets_the_same_words_as_the_rules_for_the_same_question` |
| A stale reading compared as current | `test_the_reading_now_is_compared_only_when_it_is_current` |
| A negation removed as a filler | `test_a_negation_after_a_filler_is_kept` |
| A command after a filler carried out | `test_fillers_never_make_a_command`, `test_commands_still_work_and_only_exact_ones` |
| Database work on the event loop | `test_a_slow_history_query_does_not_hold_up_a_fire_alarm` |
| Wrong provider label | 12, e.g. `test_both_models_give_word_for_word_the_same_history_and_two_part_answers` |
| A model's invented period / copied second read accepted | `test_a_model_s_period_is_only_used_when_the_question_names_it`, `test_a_choice_must_fit_the_question_in_both_providers` |

## Changed tests (on purpose)

| Test | Before | Now, and why |
|---|---|---|
| `test_jarvis.py::test_questions_about_other_times_do_not_get_the_current_readings` (36 questions) | refused with "I only know the latest readings" | answered from saved history, a limit or "which period?"; with nothing saved, no answer may contain a reading. "who opened the door today" is refused as private |
| `test_jarvis.py` "any alerts today", `test_alert_answers_say_what_they_cover` | open alerts + "I can only check open alerts" | today's saved alerts |
| `test_jarvis_answers.py` "was there a fire yesterday", "when was the last fire" | `history` | `ask_history` (fire alerts) |
| `test_understanding.py` STRONG / WEAK | "How much moisture is in the air?", "Is the lamp for the plants on?" weak; "...armed and the door locked?" weak | the first two strong (brief §16); the third two parts; the weak tests use "How damp is the bathroom?" and other still-weak sentences |
| `test_understanding.py` past questions, `test_the_old_moisture_mistake_is_gone`, DISTINCTIONS | HISTORY_TEXT / a question back | saved history, limits; the humidity |
| `test_jarvis_cloud.py` | "how damp has it been recently" and "was anything burning earlier" never reached the cloud | they reach the model now; a new test checks that a tool for NOW is never used for them |
| `test_jarvis_cloud/llm/modes.py`, browser `llm/cloud/modes.mjs` | "how toasty is it in there" as the unknown question | "how balmy is it in there" (toasty is a rule word now); assertions unchanged |
| `test_jarvis_modes.py::test_no_secret_in_any_mode_answer` | "is it chilly in there" | "is it balmy in there" |
| `test_groq.py` prompt fingerprints, prompt length < 6000 | Stage 2.3.5 values | Stage 2.3.6 values, < 6500 |
| `test_groq.py`, `test_llm.py` schema shape | 12 / 3 branches | + `multi_read` and `history` |
| browser `nlu.mjs` N2-N6, N9, N12, N15-N17 | the same weak sentences as above; N9 expected the refusal | still-weak sentences; N9 expects saved history, never the reading now |

No test was weakened: each change replaces a sentence whose meaning changed on purpose, or turns "refused" into "answered
from saved history, never with the reading now".

## Known limits

- **The rules were written by the author of the held-out set.** Other people's phrasing will be understood less often.
  When the rules do not understand, the 1.7B model is weak at history (58.7% on its own; two reads 1/17) and can invent a
  period (now caught and turned into a question back).
- ~~"Did the sensors report in the last minute?" is read as a question about a period~~: fixed in Stage 2.3.7 (it is
  about how new the data is; the answer gives each sensor's real report time).
- **Supported periods only** (above). No "last night", "this week", weekdays, dates, times of day, "N hours ago".
- Pressure, gas and flame levels, the door lock, device states, security changes and presence are **not saved**, so their
  past cannot be answered. Fire alerts are saved (they include gas and flame dangers).
- **The door has no open/closed sensor**: access events are unlock permissions, not openings. Lock changes are not saved.
- **Acknowledgement times are not saved**: "open" means not acknowledged now.
- Plants 0 to 15 only in history questions; at most 16 plants are listed.
- Averages are sample averages (not time-weighted); with uneven sampling, a dense stretch counts more.
- **Coverage is per 5-minute slot**; a shorter pause is not reported.
- A model asks for one history request; two histories in one sentence are only understood by the rules.
- The cloud prompt is about 2,765 tokens: about 2 cloud questions a minute on Groq's free tier.
- The time zone is one server setting; the Analytics screen uses the phone's own zone.
- ~~No memory: a question back asks the user to ask again in full~~: since Stage 2.3.7 a short answer ("yesterday",
  "the soil") is enough when the app keeps a conversation (`docs/JARVIS_MEMORY.md`).
- The pre-existing test-order dependency remains: `test_api.py::test_mold_alert_reaches_the_alert_list_and_jarvis` fails
  when run after `test_jarvis.py` in one custom selection (it passes alone, in its own file, and in the full suite). The
  Starlette/httpx deprecation warning also remains.

## Commands (PowerShell)

```powershell
# Install the new dependency once (tzdata: time zones on Windows)
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Automated verification (no internet, model, key, GPU or hardware)
.\.venv\Scripts\python.exe -m pytest
cd ..\frontend
npx tsc --noEmit
npm test
npm run test:browser                     # the whole browser suite; $env:ONLY = '^H' runs only the Stage 2.3.6 checks
cd ..\backend

# The held-out set is unchanged and has no leaks (expect "modified_since_frozen": false and [])
.\.venv\Scripts\python.exe tools\nlu_eval.py leaks --set heldout_236
.\.venv\Scripts\python.exe tools\nlu_eval.py rules --set heldout_236 --summary-only

# Local evaluations (Ollama must be running with qwen3:1.7b; results in %LOCALAPPDATA%\jarvis-data\nlu-eval)
foreach ($set in "heldout_236", "development_236", "heldout", "development", "original") {
  .\.venv\Scripts\python.exe tools\nlu_eval.py rules    --set $set
  .\.venv\Scripts\python.exe tools\nlu_eval.py model    --set $set
  .\.venv\Scripts\python.exe tools\nlu_eval.py pipeline --set $set --mode local
}
.\.venv\Scripts\python.exe tools\nlu_eval.py pipeline --set heldout_236 --mode auto

# Bounded cloud test (sends questions to Groq; uses the free quota; paced, never retried). About 2,765 tokens each: keep
# the interval at 40 s or more so Groq's 8,000 tokens a minute are not used up.
.\.venv\Scripts\python.exe tools\nlu_eval.py model --set heldout_236 --provider groq --allow-cloud --items 31,49,91,111,139,157 --max-requests 6 --interval 45

# Performance on a large FAKE database (temporary, deleted afterwards)
.\.venv\Scripts\python.exe tools\history_bench.py
.\.venv\Scripts\python.exe tools\history_bench.py --heavy

# A FAKE history with known answers, for checking by hand (between 06:00 and 23:00 house time; prints the expected answers)
.\.venv\Scripts\python.exe tools\seed_history.py --db "$env:LOCALAPPDATA\jarvis-data\demo-known-history.db" --known
```

The full application with that database is in `docs/MANUAL_CHECKS_2.3.6.md`.
