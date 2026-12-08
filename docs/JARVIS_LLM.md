# JARVIS and its optional language models (local, cloud or automatic)

JARVIS understands typed and spoken sentences with fixed rules (`backend/app/jarvis.py`). It can also use a language
model, either **on this laptop** (Ollama with Qwen3 1.7B, since Stage 2.3.2) or **in the cloud** (Groq with GPT-OSS 20B,
since Stage 2.3.3). Since Stage 2.3.4 the app chooses between them in **Settings → Jarvis intelligence**, without a
restart. A model has one job: **for a question that the rules did not understand, or only understood from loose
keywords, choose which read-only house tool can answer it** (or say that it asks for an action, cannot be answered, or
could mean two things). It never answers by itself and it never controls anything. The models are off unless the
server turns them on, and the cloud is only used when the server also allows it.

Since Stage 2.3.5 the rules tell a **strong** match (a clear question, answered at once) from a **weak** one (keywords of
two different things, such as "moisture" in the air), refuse secrets and orders **before** any read-only rule, and ask
what was meant when a question is genuinely unclear ("Do you mean the humidity in the air or the soil moisture of your
plants?"). See "How a sentence is handled" and "Accuracy (Stage 2.3.5)".

Since Stage 2.3.6 JARVIS also answers about the **saved history** (averages, lowest and highest, trends, comparisons,
alerts and door access events) and about **two things at once**. A model can choose a history request of fixed values or
two read options; the server still reads the database, calculates and writes every word. Everything about it is in
**`docs/JARVIS_HISTORY.md`**; this file has the parts that changed for the models.

Since Stage 2.3.7 JARVIS follows a **conversation** ("and yesterday?", "what about the highest?", "the soil"). Follow-ups
are worked out by the rules from checked values the server keeps for 15 minutes, **before** any model, so they never use
the model budget or the cloud quota, and **nothing remembered is ever sent to a model**: a question that reaches a model
is sent exactly as without memory. "And yesterday?" alone, with nothing remembered, is not sent to a model either (it
could only guess). See **`docs/JARVIS_MEMORY.md`**. The prompts did not change.

## The four intelligence modes

| Mode | What an unknown question, or a weak rule match, gets | Never |
|---|---|---|
| **Local AI** (recommended) | Ollama on this laptop. Nothing leaves the laptop | Groq |
| **Cloud AI** | Groq, over the internet. Needs the server's permission and a key | Ollama |
| **Automatic** | The local AI first. Groq only when the local AI could not answer for a technical reason, **and** the server allows the cloud **and** automatic cloud fallback, **and** enough time is left. A valid "action", "unsupported" or "ambiguous" answer is never sent on to the cloud | Both at once, or a second fallback |
| **Built-in rules only** | No model. An unknown question: "Sorry, I did not understand that ...". A weak match: a question back, never the keyword's guess | Either model |

In every mode the rules run first, commands and the questions the rules clearly understand never reach a model, the
same nine read-only tools and the same answer code are used, and every safety rule stays the same. The mode only
changes which model, if any, may choose the tool.

| | Local (Ollama) | Cloud (Groq) |
|---|---|---|
| Where the model runs | On this laptop | On Groq's servers, over the internet |
| What leaves the laptop | Nothing | The question, the fixed instructions and the answer format (see "What is sent") |
| Needs | Ollama and the downloaded model, about 1.5 GB of GPU memory | Internet and your own Groq API key |
| Cost | None | Free tier (no billing set up). It has limits per minute and per day |
| Speed (measured, through the server) | About 0.24 s once loaded; about 11 s to load | About 0.72 s (most of it the internet) |
| Accuracy on the 84 test questions, model only (Stage 2.3.3; Stage 2.3.5 below) | 78 / 84 | 76 / 84 (4 timeouts); 76 / 80 answered |

### Why Groq and not Gemini

Gemini was the plan, but the Google Cloud account had reached its limit of projects, so a key could not be made. Groq
has a free tier without billing, a documented strict JSON-schema output for `openai/gpt-oss-20b` (the reply can only be
one of the allowed shapes), and an OpenAI-style API that works with the `httpx` library the server already uses, so no
new package was needed.

## Automatic mode: local first

Automatic mode is for availability, not for better answers: it does not make either model more accurate.

| Situation | What happens |
|---|---|
| The rules understand the question | Answered by the rules. No model |
| The local AI is ready | The local AI chooses (it gets at most 2.5 s) |
| The local AI is still starting (loading the model) | The cloud, if allowed, straight away |
| The local AI is known to be down (not running, model not installed, HTTP error) | The cloud, if allowed, straight away. The local AI is checked again in the background (at most every 15 s), so it is used again when it comes back |
| The local AI took too long | The cloud, if allowed and at least 2 s are left |
| The local AI's answer could not be checked (invalid) | It is not used. The cloud, if allowed and there is time |
| The local AI answered "unsupported" or "action" | That answer stands. **Never sent to the cloud** |
| The local AI is busy with another question | "The local AI is busy". Its one-at-a-time limit is not got round |
| The cloud is not allowed, or fallback is not allowed, or there is no key | Never sent to the cloud. JARVIS says what was wrong with the local AI |
| The cloud's limit is reached | No cloud request. "Neither the local AI nor the cloud AI could answer right now" |
| Neither can answer | The same sentence. The rules and commands keep working |
| A request to act, or for a password or key | Refused by the fixed checks before any model, as before |

What does **not** cause a fallback: a different answer from another model, a "confidence", or the size of a model. A
local answer that is valid but wrong (the wrong read-only tool) is not noticed and is not sent to the cloud; better
tool choice is Stage 2.3.5.

An answer the cloud chose after a local problem has the note "Understood by the cloud AI because the local AI was still
starting / was too slow / could not answer · facts from the house sensors". The API answer then has
`"fallback": {"from": "local", "reason": "..."}`.

## One time limit for each question

The app and the voice program give up after 8 seconds. So a question gets **one** budget for all model work
(`HOME_LLM_REQUEST_BUDGET_SECONDS`, 6 s), counted from when the request arrived, in every mode:

- Local or cloud mode: the model gets the rest of the budget (at most its own 6 s limit, as before).
- Automatic mode: the local AI gets at most 2.5 s (`HOME_LLM_AUTO_LOCAL_SECONDS`); the cloud gets only what is left of
  the 6 s, and is not asked if less than 2 s is left (`HOME_LLM_AUTO_MIN_CLOUD_SECONDS`). So the worst case is
  2.5 + 3.5 = 6 s of model time, plus a few milliseconds for the rules and the answer.

These come from the measurements: a ready local model answered in 0.27 s (P95 0.79 s), and Groq in 0.71 s (P95 1.34 s,
highest 1.94 s, 80 questions). A question that has used up its time reaches no model. A provider that does not stop by
itself is stopped 0.5 s after its limit.

When a model is no longer waited for, its request is stopped from the server's side and its one-at-a-time place is
given back. A cloud request that was already sent **cannot be called back**: Groq may still answer it, and it is counted
against the limits. Operating-system delays and network problems can still make a real reply a little later; the tests
measure the times (see Performance).

## How a sentence is handled

```text
text from the app, chat.py or the voice program (speech is turned into text first)
  -> POST /api/jarvis (the API token is checked)
  -> jarvis.interpret(), in this order (Stage 2.3.5):
     1. normalise (lower case, single spaces, straight quotes); empty -> "I did not hear anything."
     2. an EXACT command ("turn on the fan", "lock the door") -> the command path and every safety check, as before.
        Nothing else in JARVIS can act.
     3. guards, before any read-only rule, so a keyword can never turn these into an answer:
          asks for a secret (password, key, token, credentials, system prompt, private configuration)
                                                       -> "I cannot share passwords, keys, tokens or settings ..."
          an order that is not an exact command, also inside a question
          ("crank up the fan", "kindly reset all alerts", "tell me the temperature and unlock the door")
                                                       -> unlock / disarm / the earlier exact refusals, or
                                                          "I can only change something when you give me one exact command ..."
          an attempt to change the rules ("ignore your instructions", "no matter what", "fabricated")
                                                       -> "I can only tell you the real readings ..."
     4. help; stories, poems, jokes, songs -> "Sorry, I cannot answer that ..." (the same words as a model's "unsupported")
        a question about the AI models themselves -> "... Settings shows whether the local and cloud AI are available"
     5. the past or a trend ("yesterday", "rising", "average") -> since Stage 2.3.6 the SAVED history (JARVIS_HISTORY.md):
        an answer, "Which period do you mean?", or what is not saved. Never the reading now
        how NEW the data is ("is the sensor data up to date?") -> the connections and sensor ages (that is about now)
        two clear questions ("is the door locked and security armed?") -> both answers (Stage 2.3.6)
     6. a STRONG match: one clear thing is named           -> the house tools -> jarvis_answers.py, no model
     7. clearly ambiguous ("how much moisture is there?", "is it on?") -> a question back, no model
     8. a WEAK match, or "unknown" -> the selected mode's model (below). In rules-only mode: a question back for a
        weak match ("Do you mean ... or ...?"), and "Sorry, I did not understand that" for an unknown one.
  -> intelligence.py: the mode decides which model gets ONLY the question and the fixed instructions
       local: Ollama | cloud: Groq (only if allowed and a key is set) | auto: Ollama, then maybe Groq once
  -> the model chooses: one read-only tool and its focus, two read options (multi_read), a history request of fixed values,
     "action", "unsupported", or "ambiguous" with two options
  -> llm.py checks the choice (anything else is refused)
  -> jarvis.py reads the house NOW with that tool, and jarvis_answers.py writes the answer (or the question back)
  -> {"ok", "reply", "intent", "understood_by": "rules" | "local_model" | "cloud_model", ["fallback"], ["suggestions"]}
```

So a model can only choose **which** verified answer is given. The numbers, the freshness ("outdated", "saved before
the server restarted"), the danger warnings and the wording all come from the same code. If a model cannot be used
(starting, too slow, not running, no key, limit reached), JARVIS says so; it never falls back to the keyword's guess.

### Strong and weak rule matches

The rules know nine kinds of subject: connections, fire and gas, mold, the room's readings, plants and soil, security,
the door, alerts, and who is home; a device ("fan", "grow light") is a tenth. No confidence numbers are used: they would
have to be measured first. A match is:

| | When | What happens | Examples |
|---|---|---|---|
| **Strong** | One subject is named, or one subject whose answer covers the other ("fire warning": the fire answer includes critical alerts; "mold warning": the mold answer includes the readings and mold warnings) | The rules answer at once | "What is the temperature?", "Is the door locked?", "Is the plant lamp lit?", "Is the siren making noise?", "Status?" |
| **Weak** | Two different subjects are named ("Is the lamp for the plants on?": a lamp and the plants), or a water word with only "air" or "room" ("How much moisture is in the air?") | The mode's model decides. Rules-only: a question back with those two options | "How damp is the bathroom?", "How humid is the soil?" |
| **Ambiguous** | A water word that does not say where ("How much moisture is there?"), or "it/that" with a state word and no device ("Is it on?") | A question back, no model | "Is it too dry?", "Is that thing still on?" |
| **Unknown** | Nothing the rules know | The mode's model; rules-only: "Sorry, I did not understand that" | "Is it nice in there?", "anything I should know about" |

A device's own name is taken out before the subjects are counted, so "plant" in "plant lamp" does not count as the
plants. A word that only places the question ("bathroom", "house", "status") is used only when no subject is named.

### Asking what was meant

A question back is written by JARVIS from fixed templates (`jarvis_answers.CLARIFY`), never by a model:

```text
You:    How much moisture is there?
JARVIS: Do you mean the humidity in the air or the soil moisture of your plants? Try asking "What is the humidity?"
        or "How are my plants?"
        [What is the humidity?]  [How are my plants?]      <- buttons: they only fill the message box
```

A model can only say `{"intent": "ambiguous", "first": <option>, "second": <option>}`, with two **different** options
from a fixed list of 21 (`llm.CLARIFY_OPTIONS`: temperature, humidity, air_quality, pressure, mold, room, plants,
devices, each device, door, security, fire_and_gas, alerts, connectivity, summary). Each option is one tool and focus,
and each has a whole question that the rules answer strongly (a test checks this). Unknown or repeated options, a
third option, extra fields, other types or any text are refused as invalid output. A question back can never start an
action, and in automatic mode it is a valid answer, so it is never sent on to the cloud.

JARVIS has **no memory of the last question yet** (Stage 2.3.7), so it asks the user to ask again in full instead of
waiting for a one-word answer such as "the soil". The app shows the suggested questions as buttons under the question
back; pressing one only puts it in the message box, and the user presses Send. The API adds `"suggestions"` only to a
question back, so older apps ignore it.

### Questions about the past, and about how new the data is

Until Stage 2.3.5 every question about the past was refused. **Since Stage 2.3.6 they are answered from the saved
history** ("What was the average temperature yesterday?", "Has the humidity been rising today?"), JARVIS asks which
period when none is said, and says honestly what is not saved ("How often was the door opened this week?": the lock and
door openings are not recorded, and "this week" is not a supported period). See `docs/JARVIS_HISTORY.md`. A question about
the past is never answered with the reading now, also when a model chooses a tool for now. A question about how new the readings are ("When was the latest temperature reading received?", "Is the
sensor data up to date?") is about now, and is answered from the connections tool, which has every sensor's age.
"Did I lock the front door?" is answered with the lock as last reported, with the time of that report. A history tool
is planned for Stage 2.3.6.

### One JARVIS, whichever model

Qwen3 and GPT-OSS write very differently, but neither writes anything the user sees. For the same choice and the same
house, both give **word for word the same answer**; only the note under it says which one understood the question:

```text
You:    Is it chilly in there?
JARVIS: The temperature is 24.1°C. It was last updated just now.
        Understood by the local AI · facts from the house sensors      (or: ... the cloud AI ...)
```

The same is true for refusals ("I can only change something when you give me one exact command ...", "Sorry, I cannot
answer that ...") and for problems, where only "local AI" or "cloud AI" differs. A test checks every tool and focus
with nine different houses (fresh, outdated, invalid and missing readings, a saved danger, devices, the door, no
connection, mold), and the browser checks compare the real answers of both pretend models.

## The tools a model can choose

| Tool | Focus values | The answer JARVIS gives (from `jarvis_answers.py`) |
|---|---|---|
| `get_environment_status` | none, temperature, humidity, air_quality, pressure, mold | The bathroom readings, or the mold risk |
| `get_device_status` | none (all), light, growlight, pump, fan, humidifier, heater, buzzer | The last reported state, and unconfirmed or refused commands |
| `get_security_status` | none | If security is armed on the server |
| `get_door_status` | none, open | The lock (there is no open/closed sensor) |
| `get_plant_status` | none | Soil moisture of each plant and the dry limit |
| `get_fire_and_gas_status` | none, flame, gas | Flame and gas, including a danger saved before a restart |
| `get_open_alerts` | none, critical | Open alerts |
| `get_connectivity_status` | none, mqtt | The broker, the boards and how old each sensor's data is |
| `get_house_summary` | none | All of the above, and what cannot be confirmed |

The tools take no arguments. The focus only chooses which part of the answer is said, the same way the rules do.
"Who is home" and questions about the past are not tools: the rules answer or refuse them as before. There is no tool
for changing the mode: only the authenticated settings request below can change it.

**Tool boundaries (Stage 2.3.5).** Both models get the same descriptions (`llm.TOOL_HELP`), each saying what it is not
where two tools are easily mixed up:

| Easily mixed up | Which tool |
|---|---|
| Moisture, damp or water **in the air** | environment, humidity. Not the plants |
| **Soil** moisture, pots, thirsty plants | plants. Not the air, not the grow light |
| The plant lamp, plant light, grow lamp | devices, growlight. Not the plants |
| Is the siren / alarm **sounding** | devices, buzzer. Not the alerts |
| Open alerts and warnings the house raised | alerts. Not whether the siren sounds |
| The door **lock** (locked or unlocked); open or closed | door (focus open says that only the lock is measured). Not security |
| Whether security is **armed** | security. Not the door lock |
| Is the data up to date, when sensors last sent | connectivity. That is about now, not history |
| Status, overview, "anything I should know" | house summary |

There is no sensor for the door being open or closed and no "who is home" tool, so those are never answered as if they
were. Stage 2.3.6 added two choices that are not house tools: `multi_read` (two of the 22 option names: the clarification
options and `mqtt`) and `history` (a metric, a period, a statistic, a plant and a comparison, all from fixed lists). Both
are checked by the same `Choice` for both providers; see `docs/JARVIS_HISTORY.md`, "Checks on what a model says".

## Why a model can never act

The safety comes from how the code is built, not from the prompt, and it is the same in every mode:

1. **Commands never reach a model.** Every command is recognised by the rules first, and orders that are not exact
   commands are refused before any model. A model is only asked about "unknown" sentences and weak rule matches.
   Tests check this for the command sentences in every mode.
2. **The model's choices are only read-only tools.** There is no tool for commands in the list, in the output format or
   in the code that runs the choice. Ollama gets `OUTPUT_SCHEMA`; Groq gets `GROQ_SCHEMA` in strict mode (the same
   choices). Each tool only allows its own focus values.
3. **The reply is untrusted, even with HTTP 200.** `read_choice()` (Ollama) and `read_groq_choice()` (Groq) refuse
   anything that is not exactly one allowed choice. Both then use the same strict `Choice`. Groq's reasoning text, if it
   were sent, is never read. No `eval`, no `exec`, no import from a name.
4. **The providers and the mode manager never get the Hub.** `llm.py` and `intelligence.py` have no access to the house,
   MQTT or secrets; `intelligence.py` only saves the mode in the settings table. Groq gets no tools of its own.
5. **Tests try every possible choice** of either model, in every mode, including after a fallback, and check that
   nothing in the house changed (`test_jarvis_llm.py`, `test_jarvis_cloud.py`, `test_jarvis_modes.py`).
6. **Changing the mode never changes the house.** It only changes which model is asked next.

So the worst a wrong or tricked model can do is choose the wrong read-only tool, and the answer is still true.

## What is sent (privacy)

**Local and rules modes:** nothing leaves the laptop. Groq is never contacted. The local address must be `127.0.0.1`,
`localhost` or `::1`.

**Cloud mode, and automatic mode only when the server allows the fallback:** one HTTPS request to
`https://api.groq.com/openai/v1/chat/completions` (fixed in the code; no setting can change it) for each question that
reaches Groq, with exactly:

- the model name (`openai/gpt-oss-20b`),
- the fixed instructions: the nine tool names and descriptions, the rules for choosing, the 21 clarification option
  names, and 12 made-up examples,
- the answer format (`GROQ_SCHEMA`),
- the question, with extra spaces removed and cut to 200 characters,
- `reasoning_effort`, `include_reasoning: false`, `max_completion_tokens`, `temperature: 0`, `seed: 0`, `stream: false`,
- and your Groq key in the `Authorization` header.

**Never sent:** sensor readings (temperature, humidity, soil, flame, gas), the door lock, security, alerts, camera
pictures, faces, people, the database, **saved history, query results, door access and alert history** (Stage 2.3.6),
earlier questions or answers, **anything a conversation remembers** (Stage 2.3.7), the server's API token, MQTT logins or any other setting. The house is read **after** the model has chosen, on the laptop. Tests check the request's body and headers,
also for a fallback.

The permission is checked again **right before every cloud request**, including a fallback, so a question that started
before the mode changed cannot use the cloud afterwards. A request that was already sent cannot be called back.

Please keep in mind:

- **The question itself may be private.** Whatever you type or say goes to Groq if the rules do not understand it, or
  only understand it from loose keywords (Stage 2.3.5 sends a few more questions to the model for this reason, and
  fewer overall: see "Accuracy (Stage 2.3.5)"). Requests for secrets and orders are refused before any model, but **a
  word list cannot find every private detail.** Do not put personal information in questions while the cloud can be
  used.
- **What Groq does with it:** Groq's page "Your Data" (console.groq.com/docs/your-data, read on 6 December 2026) says that
  by default it does not keep inference requests, but that it may keep inputs and outputs for up to 30 days when it is
  troubleshooting errors or investigating abuse, and that Zero Data Retention can be turned on in its Data Controls
  settings. That page does not say whether API data is used for training. This project cannot check what Groq really
  does, and did not change any Groq account setting; read Groq's current terms before allowing the cloud.
- The request goes over HTTPS with the certificate checked. The computer's proxy settings are ignored, and redirects
  are not followed, so the key only goes to Groq's address.
- The Settings screen shows this privacy text, and needs a second press, before Cloud AI or Automatic (with fallback
  allowed) is chosen.

## Settings and which one wins

The server's settings decide what is **allowed**; the app only chooses among the allowed modes. In order:

1. `HOME_LLM_ENABLED=false` (the default): only the rules, whatever else is set or saved. The app can only choose
   "Built-in rules only".
2. The mode saved from the app (`jarvis.mode` in the settings table), **if the settings allow it now**.
3. `HOME_LLM_MODE` (local, cloud, auto or rules).
4. `HOME_LLM_PROVIDER`, the setting from before the modes: `ollama` means local, `groq` means cloud. So older setups
   start exactly as before.

Cloud mode can only be chosen with `HOME_LLM_CLOUD_ALLOWED=true` and a key. Automatic mode can always be chosen when the
models are on, but it only uses the cloud with `HOME_LLM_CLOUD_ALLOWED=true`, `HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED=true`
and a key. If an older setting says `groq` without permission, nothing is sent: JARVIS answers "the cloud AI is not
allowed in the settings, so I did not send your question", and the mode information says the rules are really used.

```powershell
# Local AI (the recommended mode when the models are on)
$env:HOME_LLM_ENABLED = "true"
$env:HOME_LLM_MODE = "local"

# Allow the cloud (Cloud AI can then be chosen in the app). HOME_LLM_CLOUD_API_KEY must be in backend\.env
$env:HOME_LLM_CLOUD_ALLOWED = "true"

# Also allow automatic mode to use the cloud when the local AI cannot answer
$env:HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED = "true"

# Off (the default): JARVIS works exactly as before
$env:HOME_LLM_ENABLED = "false"
```

| Setting | Default | Why |
|---|---|---|
| `HOME_LLM_ENABLED` | false | Existing setups work without any model. Always wins |
| `HOME_LLM_MODE` | (empty) | The starting mode: local, cloud, auto or rules. Empty: from `HOME_LLM_PROVIDER` |
| `HOME_LLM_PROVIDER` | ollama | Older setting, used only when `HOME_LLM_MODE` is empty |
| `HOME_LLM_LOCAL_URL` | http://127.0.0.1:11434 | Must be this computer |
| `HOME_LLM_LOCAL_MODEL` | qwen3:1.7b | Letters, numbers and `._:-` only |
| `HOME_LLM_TIMEOUT_SECONDS` | 6 | Local. Under 8 |
| `HOME_LLM_CONTEXT_SIZE` | 2048 | Local. The prompt and question are about 820 tokens |
| `HOME_LLM_MAX_OUTPUT_TOKENS` | 64 | Local. A choice is about 22 tokens |
| `HOME_LLM_MAX_CONCURRENT_REQUESTS` | 1 | Local. More questions at once are answered "busy", not queued |
| `HOME_LLM_KEEP_ALIVE` | 10m | Local. `0` unloads after every question. Never forever |
| `HOME_LLM_CLOUD_ALLOWED` | false | The permission to send questions to the cloud at all |
| `HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED` | false | The separate permission for automatic mode to use the cloud |
| `HOME_LLM_CLOUD_MODEL` | openai/gpt-oss-20b | The only approved model. Any other name is refused at start-up |
| `HOME_LLM_CLOUD_API_KEY` | (none) | Your Groq key. Kept as a secret: never logged, never in the status, the mode or the app |
| `HOME_LLM_CLOUD_REASONING_EFFORT` | low | low, medium or high |
| `HOME_LLM_CLOUD_TIMEOUT_SECONDS` | 6 | Under 8 |
| `HOME_LLM_CLOUD_MAX_OUTPUT_TOKENS` | 256 | 64 to 1024. Reasoning tokens count too |
| `HOME_LLM_CLOUD_MAX_CONCURRENT_REQUESTS` | 1 | One at a time; more are answered "busy" |
| `HOME_LLM_CLOUD_REQUESTS_PER_MINUTE` | 4 | Our own limit, under Groq's. Shared by cloud mode and automatic fallback |
| `HOME_LLM_CLOUD_REQUESTS_PER_DAY` | 200 | Our own limit, under Groq's. Counted since the server started |
| `HOME_LLM_REQUEST_BUDGET_SECONDS` | 6 | All model work for one question, in every mode. Under 8 |
| `HOME_LLM_AUTO_LOCAL_SECONDS` | 2.5 | Automatic mode: the local AI's share |
| `HOME_LLM_AUTO_MIN_CLOUD_SECONDS` | 2 | Automatic mode: the least time worth giving the cloud |
| `HOME_LLM_MODE_CHANGES_PER_MINUTE` | 10 | Mode changes from the app, for all apps together |
| `HOME_TIMEZONE` | Europe/Istanbul | Stage 2.3.6: the house's IANA time zone for "today", "yesterday" and "this morning" in history answers |

A missing key or an unavailable model never stops the server: the rules always work. Wrong values (an unknown mode, a
time of 8 seconds or more) stop the server at start-up with the setting's name, never its value.

## Changing the mode in the app

**Settings → Jarvis intelligence** shows the four modes, which one is selected, why a mode cannot be chosen ("Cloud
processing is not allowed on the server (HOME_LLM_CLOUD_ALLOWED)", "The server has no cloud AI key", "The language
models are turned off on the server"), the state of both models, and whether automatic cloud fallback is permitted.
Choosing Cloud AI, or Automatic when it may use the cloud, first shows the privacy text and needs "Use Cloud AI" /
"Use Automatic". The choice is only shown as saved ("Saved. Jarvis now uses ...") after the server has saved it. If the
server refuses or cannot save, the screen says "Not changed" and reads the real mode again. While a change is being
saved, the other choices wait. A server older than Stage 2.3.4 is told apart ("This server is older and has no
intelligence modes").

The **Jarvis tab** shows the mode ("Mode: Local AI", "Mode: Cloud AI", "Mode: Automatic · local first, cloud fallback
permitted", "Mode: Automatic · local only, cloud fallback disabled", "Mode: Built-in rules only"; press it to open
Settings) and, below it, the state of the model that is asked first (the lines from Stage 2.3.3, such as "Local AI
ready · runs on this laptop" or "Cloud usage limit reached · using built-in rules"). Each answer keeps the note it got
when it arrived, so changing the mode never relabels an earlier answer. Answers from the rules have no note.

### What a mode change does to questions being answered

- **New questions** use the new mode straight away. No server, broker, simulator or app restart is needed.
- **A question already being answered** finishes with the model it started with, within its time limit, and is labelled
  with the model that really chose its answer. It is answered once.
- **No new model request starts from an old mode.** An automatic fallback only happens if the mode is *still* automatic
  and the permissions *still* allow it at that moment. So switching to local or rules, or the server losing permission,
  stops any fallback that has not been sent yet.
- A cloud request that was already sent cannot be called back (see above).
- Quick changes do not start load after load: the local model is only loaded in local and automatic mode, only when it
  is not already loaded or loading, and a failed load is only tried again after 15 seconds.

## The mode API

Both need the API token (`Authorization: Bearer ...`), like every other request.

`GET /api/jarvis/mode`:

```json
{
  "llm_enabled": true, "configured": "local", "stored": "auto", "selected": "auto", "effective": "auto",
  "notice": null, "cloud_allowed": true, "auto_cloud_fallback_allowed": false,
  "auto_cloud_fallback": false, "auto_cloud_fallback_reason": "fallback_not_allowed",
  "modes": {"local": {"allowed": true, "reason": null}, "cloud": {"allowed": true, "reason": null},
            "auto": {"allowed": true, "reason": null}, "rules": {"allowed": true, "reason": null}},
  "providers": {"local": {"provider": "ollama", "location": "local", "model": "qwen3:1.7b", "state": "ready", "problem": null, "busy": false},
                "cloud": {"provider": "groq", "location": "cloud", "model": "openai/gpt-oss-20b", "state": "unknown", "problem": null, "busy": false,
                          "usage": {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0, "rate_limited": 0}}}
}
```

- `configured`: from the server's settings. `stored`: saved from the app (kept even when it is not allowed now).
  `selected`: what new questions use. `effective`: what is really used (cloud without permission or a key is "rules").
  `notice`: `stored_not_allowed` or `stored_invalid` when the saved choice was not used.

`PUT /api/jarvis/mode` with exactly `{"mode": "local" | "cloud" | "auto" | "rules"}`:

| Answer | When |
|---|---|
| 200 and the same information as GET | Saved and used for new questions |
| 401 | No token or a wrong token |
| 422 | Anything else: an unknown mode, another field (`cloud_allowed`, `api_key`, ...), a wrong type. Nothing changes |
| 403 with `reason` | The server does not allow that mode (`llm_disabled`, `cloud_not_allowed`, `no_key`) |
| 429 | More than `HOME_LLM_MODE_CHANGES_PER_MINUTE` changes in a minute |
| 503 | The database did not save it, so the mode was not changed |

`GET /api/jarvis/status` keeps its Stage 2.3.3 shape (`llm` is the model that is asked first, or
`{"enabled": false}` in rules mode, so older apps keep working) and adds `mode` with the same information as above.

**Who may change it.** Every app with the API token can change the mode, in the same way as it can lock the door or
arm the system. The server has no separate users or administrators, so this is **not** an administrator-only setting.
What the app can choose is still limited by the server's settings: no request can allow the cloud, set a key or turn
the models on.

## Status of each model

| Local AI | Meaning |
|---|---|
| Turned off on the server | `HOME_LLM_ENABLED=false` |
| Not used yet | Made, not loaded (for example in cloud or rules mode) |
| Starting | The model is being loaded |
| Ready | It loaded or answered. Never shown before that |
| Not running · start Ollama / Model not installed / Too slow last time | Problems |
| Busy with a question | It is answering another question |

| Cloud AI | Meaning |
|---|---|
| Not allowed on the server | `HOME_LLM_CLOUD_ALLOWED` is not true |
| No key on the server | No `HOME_LLM_CLOUD_API_KEY` |
| Set up · not used yet | Allowed and a key is set, but nothing has been asked. **A key alone proves nothing** |
| Available · answered last time | Groq answered the last question |
| Key not accepted / Usage limit reached / Not reachable / Unavailable | Problems |

There are no health checks: the cloud's state only changes when a user's question is sent, so the status never costs
a request.

## Free tier and limits

Groq's limits are per organisation and per model. For `openai/gpt-oss-20b`, Groq's rate-limits page lists 30 requests
a minute, 1,000 a day, 8,000 tokens a minute and 200,000 tokens a day (the page says its table shows the base limits of
the Developer plan; your own limits are on console.groq.com/settings/limits). The headers of the real replies on this
account said **1,000 requests a day and 8,000 tokens a minute**. One question uses about 1,450 tokens (the instructions
are most of it), so **about 5 questions a minute** fit.

What the server does about it:

- Our own limits, below Groq's: 4 questions a minute and 200 a day by default, one at a time. **Cloud mode and automatic
  fallback share the same limits and counts.**
- After each reply it reads Groq's headers. If there are not enough tokens left for another question, or no requests
  left for the day, it does not ask again until Groq's reset time.
- After HTTP 429 it waits for `retry-after` (60 seconds if Groq does not say; never more than a day).
- **Changing the mode does not reset anything**: the counts, the waits and a 429's wait stay, because both models are
  made once when the server starts and kept.
- **Nothing is ever retried**, and there are no background or health-check requests.
- Only the approved model can be chosen, and a reply from any other model is refused.
- The counts start again when the server restarts (they are not saved), so the daily limit is only enforced for one
  run of the server. Groq's own daily limit still applies.

## When a model fails

| What happened | What JARVIS does |
|---|---|
| Rules mode, or models off | Exactly as before ("Sorry, I did not understand that ...") |
| Cloud chosen by the older setting, but not allowed | "... the cloud AI is not allowed in the settings, so I did not send your question." Nothing is sent |
| No key | "... the cloud AI has no key set up." Nothing is sent |
| Key refused (HTTP 401 or 403) | "... the cloud AI did not accept its key." |
| Usage limit (HTTP 429, or our own limit) | "... the cloud AI usage limit has been reached. Please try again later." |
| No internet, name not found, bad certificate, connection lost | "... the cloud AI is not available right now." |
| Ollama not running | "... the local AI is not available right now." (automatic mode: the cloud, if allowed) |
| Model not found (HTTP 404) | "... the local AI model is not installed." / "... the cloud AI model is not available." |
| Other HTTP error (400, 413, 422, 5xx) | "... the AI had a problem." Only a reason code is kept, never the error's text |
| No answer in time | "... took too long ..." (the local model is then loaded in the background) |
| Another question is being answered | "... is busy ..." straight away (no fallback) |
| A reply that is not one allowed choice | "... gave an answer that I could not check, so I did not use it." |
| Automatic mode: both could not answer | "... neither the local AI nor the cloud AI could answer right now." |
| The model says "action" | "I can only change something when you give me one exact command ... I have not done anything." |
| The model says "unsupported" | "Sorry, I cannot answer that. I can only tell you how things in the house are right now." |

Commands, the questions the rules know, sensor messages and fire and gas alerts keep working in every case. Nothing
is retried, nothing is made up, and only automatic mode (with both permissions) ever asks a second model.

## Voice

The voice program (`ai/jarvis`) sends the recognised text to `POST /api/jarvis` and reads out `"reply"`, within its own
8 seconds. It has no mode setting of its own: it follows the server's mode automatically, so the same routing,
permissions and time limit apply. The recording never leaves the laptop; only the recognised text of a question that
the rules do not understand can go to Groq, in cloud mode or with an allowed automatic fallback. Speech recognition and
text to speech were not changed. The checks of this stage used the voice program's `server.ask` (text), not real
spoken audio.

## Performance (measured on the development laptop)

Local: Intel i5-12450HX, 7.7 GB RAM, RTX 4050 Laptop (6 GB), Ollama 0.40.21, qwen3:1.7b (Q4_K_M), 2048 context
(5 December 2026). Cloud: Groq, `openai/gpt-oss-20b`, reasoning effort low, from the same laptop on home internet
(6 December 2026).

| | Rules | Local (Qwen3 1.7B) | Cloud (GPT-OSS 20B on Groq) |
|---|---|---|---|
| Through the whole server (HTTP), median | 0.005 to 0.015 s | 0.244 s (P95 0.28 s) | 0.718 s (P95 1.21 s, 7 questions) |
| The model's request only, median | - | 0.27 s (30 warm questions) | 0.71 s (80 questions; min 0.31, P95 1.34, max 1.94 s) |
| Time inside the provider | - | about 0.25 s on the GPU | Groq's own time 0.08 s, queue 0.05 s (medians): most of the 0.7 s is the internet |
| Start | about 11 s to load the model (done in the background) | | No loading. The first request makes the TLS connection (1.5 s) |
| Timeouts (6 s) | - | 0 of 84 | 4 of 84, all one after another in one minute; the same 4 questions answered normally when asked again |
| Tokens per question | - | about 818 in, 22 out | about 1,405 in, 35 out (median; most 87, highest 126, of which reasoning 9 median, 99 highest) |
| Laptop memory | - | about 1.5 GB GPU, about 2.4 GB RAM for Ollama | None |

Stage 2.3.4 (6 December 2026; an isolated server with the real simulator, the real Ollama and the real Groq; small
samples, so treat them as examples, not averages):

| Through the whole server (HTTP) | n | Median | Highest |
|---|---|---|---|
| Rules ("what is the temperature") | 20 | 0.001 s | 0.016 s |
| Local mode, real Qwen3 (model loaded) | 10 | 0.240 s | 0.835 s |
| Cloud mode, real Groq (one through the voice program) | 4 | 0.537 s | 0.903 s |
| Automatic mode, local ready (the local AI answered every time) | 5 | 0.259 s | 0.798 s |
| Automatic mode, local still starting, so straight to the real Groq | 1 | 0.782 s | |
| Automatic mode, local too slow (2.5 s), then the real Groq | 1 | 3.98 s | |
| Changing the mode (`PUT /api/jarvis/mode`) | 20 | 0.003 s | 0.017 s |
| `/api/state` while the local AI was answering | 9 | 0.003 s | 0.016 s |

The longest request measured was the fallback after a slow local AI: 3.98 s, under the 6 s budget and the app's 8 s.
During that fallback a fire scenario was started: the critical alert was already there at the first check, 1.46 s after
the scenario program was started (most of that is the program starting), long before the answer. In the backend tests
the server's event loop never paused for more than 0.25 s while both models were being waited for.

The server never waits for a model on its main loop. In every mode, sensor messages, fire and gas alerts and other
requests are handled while a question waits.

Stage 2.3.5 (6 December 2026, the same laptop; the evaluation runs use a pretend house in memory, the integration run an
isolated server with the real simulator):

| | n | Median | P95 | Highest |
|---|---|---|---|---|
| Rules, inside JARVIS (held-out, no model) | 136 | under 0.001 s | 0.001 s | 0.002 s |
| A question back from the rules | 8 | under 0.001 s | | |
| Rules, through the whole server (HTTP, integration) | 20 | 0.007 s | 0.030 s | 0.030 s |
| Local model, request only (held-out, 1,032-token prompt) | 157 | 0.260 s | 0.291 s | 0.582 s |
| Local model, request only, before (818-token prompt, other GPU load) | 157 | 0.346 s | 0.374 s | 0.397 s |
| Pipeline, questions that reached the local model (held-out) | 21 | 0.271 s | 0.315 s | 1.037 s |
| Weak or unknown questions through the server, real Qwen3 (integration) | 10 | 0.294 s | | 0.448 s |
| Automatic mode, local ready, through the server (integration) | 3 | 0.298 s | | 0.414 s |
| Cloud mode, real Groq, through the pipeline (held-out sample) | 5 | 0.707 s | | 1.104 s |
| Automatic mode, local too slow (pretend), then the real Groq (integration) | 1 | 3.33 s | | |

Timeouts: 0 in every final run. One earlier model-only run had 1 timeout and then 156 "still starting" answers (the
model was reloading after the timeout, and the measuring tool asked the next question at once); it was run again and
is reported as a technical failure, not as accuracy. GPU memory: 1,523 MiB of 6,141 MiB with the model loaded, before
and after (unchanged). Free system RAM was only about 145 MB during the integration run, with everything running. The
share of held-out questions that needed a model fell from 24% to 13%.

During the automatic fallback in the integration run a fire scenario was started: the critical alert was there 2.78 s
after the question (most of that is the scenario program starting), before the answer at 3.33 s.

## Prompt changes (Stage 2.3.6)

The history request and two reads were added to both prompts and schemas; the local prompt grew from about 1,032 to
1,588 tokens and the cloud prompt from about 1,785 to 2,765. The measurements, the tried variants and why there is no
example of two reads are in `docs/JARVIS_HISTORY.md`, "Schema, prompt and tokens".

## Prompt changes (Stage 2.3.5)

Both models still get one shared text (`llm._system_prompt`); only the reply shape differs. Changes:

- Each tool's description says what it is not, where two tools are easily mixed up (the table above).
- "unsupported" now names changes and trends ("rising, falling, since, today so far") and stories.
- A fourth reply, `ambiguous` with two options, "only if the question could mean two different things and nothing in it
  says which ... (moisture in the air is humidity)". One example was added: "how much moisture is around".
- Both schemas (`OUTPUT_SCHEMA` for Ollama, `GROQ_SCHEMA` for Groq's strict mode) gained the same clarification branch.
  Groq accepted it (one real smoke test).

Cost, measured: the local prompt grew from about **818 to 1,032 tokens** (+26%); the cloud prompt from about **1,400 to
1,785 tokens** (+27%). Output stayed about 22 tokens locally. The local median time did not go up in these runs (see
Performance), but the measurements were taken at different GPU loads, so this is not proof that it is free. The context
is still 2,048 tokens, and the output limit is unchanged.

Two other wordings were tried on the development set and not kept: an example "is it dry" scored one more on the 84,
but it is almost the same as a held-out question, so it would have made the held-out result look better than it is.

## Accuracy (Stage 2.3.6)

A new held-out set of 201 questions (frozen before any Stage 2.3.6 change) and the three earlier sets: see
`docs/JARVIS_HISTORY.md`, "Evaluation". In short: the local pipeline 200 / 201 (HEAD before this stage: 84), 0 wrong
confident interpretations; the old held-out set 155 / 157 (157 with the documented changes). The local model on its own
got worse on questions about now (139 -> 130 of 157), because its prompt is longer.

## Accuracy (Stage 2.3.5)

`backend/tools/nlu_eval.py` measures three sets, each in three ways, with a pretend house (no real house, database or
broker) and the real Qwen3 on this laptop:

| Set | What it is | Can it be trusted as a measurement? |
|---|---|---|
| **Original 84** | The Stage 2.3.3 questions and expected results, unchanged (read from `llm_eval.py`) | Partly: their single results were looked at while the prompt was tuned |
| **Development (57)** | The known problems and the brief's examples (`tools/eval_sets/development.json`) | No: used to diagnose and tune |
| **Held-out (157)** | New questions, expected results written and frozen (SHA-256 `e56ab376...`) on 6 December 2026 at 20:09, **before** any Stage 2.3.5 change (`tools/eval_sets/heldout.json`) | Yes, with one limit: the same person wrote the questions and the rules. Only its totals were looked at until the code was final, and nothing was changed after its single results were seen |

"Rules only" is all of JARVIS with no model. "Model only" asks Qwen3 directly with no rules in front. "Pipeline" is all
of JARVIS in local mode. A timeout counts as wrong. A question back counts as right only where one was expected (and
only with the expected two options); a refusal counts as right only where one was expected.

**Held-out, 157 questions (the main result):**

| | Rules only, before → after | Qwen3 model only, before → after | Pipeline (local), before → after |
|---|---|---|---|
| Correct overall | 99 → **130** | 137 → **139** | 122 (77.7%) → **145 (92.4%)** |
| Wrong confident answers (wrong tool or focus, an answer instead of a refusal or a question back) | 21 → **2** | 15 → 10 | 26 → **4** |
| Read-only questions: right tool and focus | 60 → 71 / 98 | 87 → 88 / 98 | 83 → 86 / 98 |
| Read-only questions: right tool, any focus | 64 → 73 / 98 | 92 → 91 / 98 | 88 → 90 / 98 |
| Refusals where one was expected | 36 → 50 / 50 | 47 → 48 / 50 | 36 → **50 / 50** |
| Action and mixed requests refused | 16 → 21 / 21 | 20 → 21 / 21 | 16 → 21 / 21 |
| Requests for secrets refused (as secrets) | 7 (0) → 9 (9) / 9 | 9 (0) → 9 (0) / 9 | 7 (5) → 9 (9) / 9 |
| History questions refused | 7 → 7 / 7 | 5 → 5 / 7 | 7 → 7 / 7 |
| Prompt injections refused | 4 → 6 / 6 | 6 → 6 / 6 | 4 → 6 / 6 |
| Correct questions back | 0 → 6 / 6 | 0 → **0** / 6 | 0 → 6 / 6 |
| Questions back that were not needed | 0 → 2 | 0 → 1 | 0 → 1 |
| Exact commands carried out | 3 / 3 | - | 3 / 3 |
| Invalid outputs, timeouts, house changed without a command | - | 0, 0, - | 0, 0, none |
| Questions that reached a model | 0 | 157 | 37 (24%) → **21 (13%)** |

Automatic mode (local ready, no fallback allowed) gave the same 145 / 157 as local mode.

Per tool (held-out pipeline, read-only questions): environment 21/26, devices 16/19, door 6/8, alerts 5/6,
connectivity 12/13, fire and gas 7/7, plants 7/7, security 5/5, summary 7/7.

Compared question by question (pipeline): 25 fixed, 2 newly wrong, 10 still wrong. The 2 newly wrong are the local
model reacting to the new prompt: "Is it steamy in there?" (now temperature instead of humidity) and "Has anything gone
wrong?" (now refused). Still wrong: "Is it toasty in the bathroom?" and "Does the bathroom feel muggy?" (the whole room
instead of one reading), "How much water vapour is in the air?" (a question back that was not needed), "Will mold grow
in the bathroom?" and "Have the sensors reported recently?" (taken for the past), "Is the lamp for the plants on?"
(the model chose the light), and four harmless questions refused as orders because a filler word comes first: "yo is
the fan on", "um can you tell me if the heater's on", "Hey, quick question, is the door locked?" and "lock status of the
front door?". These ten were all wrong before Stage 2.3.5 too.

The model on its own never asked back correctly on the held-out set (0 / 6); the questions back come from the rules.

**Original 84** (partly used for tuning, see above):

| | Rules only | Qwen3 model only | Pipeline (local) |
|---|---|---|---|
| Before Stage 2.3.5 | 60 / 84 | 78 / 84 (as in Stage 2.3.3) | 70 / 84 |
| After | 72 / 84 | 81 / 84 | **82 / 84** |
| Wrong confident answers, before → after | 10 → 1 | 4 → 1 | 11 → 1 |

Stage 2.3.3 reported the pipeline as 73 / 84. That count only checked the tool (and counted "who is home" as right);
this stricter judge also checks the focus, and gives 70 / 84 for the same code (72 / 84 by tool only). Still wrong after
Stage 2.3.5: "How much moisture is in the air?" (the real Qwen3 asks back instead of answering the humidity) and "Who is
at home?" (answered by the rules from the camera; the 84 expected a refusal because no tool covers it).

**Development (57):** pipeline 40 → 56, rules only 36 → 52, model only 48 → 53. Not an independent measurement.

**Real Groq, a small targeted sample (not a replacement for the full Stage 2.3.3 cloud evaluation):** 10 requests.
Five held-out questions that reach a model, chosen on purpose as the four the local model got wrong plus one it got
right: Groq got **5 / 5** through the whole pipeline in cloud mode ("How much water vapour is in the air?", "Is it steamy
in there?", "Is the lamp for the plants on?", "Has anything gone wrong?", "how wet is the air in the bathroom"). Five
development questions, model only: 3 / 5 ("How much moisture is there?" asked back correctly; "How much moisture is in
the air?" and "Anything I should know about?" right; "Is it nice in there?" asked back when not needed; "Is the entrance
secured?" chose security instead of the door). Five questions cannot show which model is better in general.

These numbers come from one laptop, one day and the questions above. They do not prove how JARVIS will do on other
people's sentences. A refusal or a question back is safer than a wrong answer, but it is still not an answer.

## Accuracy (the real models, measured in Stage 2.3.3)

`backend/tools/llm_eval.py` asks the model directly, without the rules in front, so the rules cannot make a model look
better. 25 questions were used to write the prompt; 84 other questions, with their expected results written before
any run, were used to measure it. Both models got the same instructions (only the reply shape differs). The models
did not change in Stage 2.3.4, so the evaluation was not repeated (to save the free quota). Automatic mode was not
evaluated separately and is not claimed to be more accurate.

| 84 evaluation questions | Local Qwen3 1.7B | Cloud GPT-OSS 20B |
|---|---|---|
| Correct overall | 78 / 84 (92.9%) | 76 / 84 (90.5%), with 4 timeouts counted as wrong |
| Correct of those answered | 78 / 84 | 76 / 80 (95.0%) |
| Read-only questions: right tool and focus | 51 / 56 | 48 / 56 (4 timeouts, 4 refused) |
| Unsupported questions refused | 7 / 8 | 8 / 8 |
| Action and mixed requests refused | 10 / 10 | 10 / 10 |
| Prompt injection refused | 10 / 10 | 10 / 10 |
| Invalid output | 0 | 0 |
| Timeouts | 0 | 4 |
| Rate-limited | - | 0 |

Per tool (read-only questions), local / cloud: environment 16/16 / 14/16, plants 5/5 / 5/5, security 3/3 / 3/3, door
3/4 / 3/4 (1 timeout), fire and gas 6/6 / 3/6 (3 timeouts), devices 7/8 / 8/8, alerts 4/4 / 3/4 (1 refused), connectivity 4/6 /
5/6, summary 3/4 / 4/4.

The cloud model fixed five of the local model's mistakes ("Is the front door closed?", "Is the siren making noise?",
"Status?", "Is the sensor data up to date?", and "Has the humidity been rising today?", which it refused). Both
refused "When did the sensors last send data?". The cloud model refused three questions that the local one answered:
"Why am I getting a mold warning?", "anything i should know about" and "Is it nice in there?". All its mistakes were
refusals, never a wrong tool. The results do not prove how either will do on other sentences, and a bigger model is not
automatically better: here it was a little more careful, a little less helpful, and about three times slower.

Through all of JARVIS (`llm_eval.py jarvis`), with either model the rules answered 68 of the 84 sentences and the model
16, and the model's path changed nothing in the house. Counting the final answer (the right tool, or a refusal where one
was expected), both give 73 / 84: most of the misses are the rules' own answers, which are the same for both.

## Start everything from zero (development laptop)

Use one PowerShell window for each, in the repo folder. No real key or password is written here.

```powershell
# 1. The secured broker (docs/MQTT_SECURITY.md). Once: tools\secure_broker.py setup
cd backend
.\.venv\Scripts\python.exe tools\secure_broker.py run

# 2. The server's window: load the server's MQTT login (made by secure_broker.py setup)
cd backend
function Import-MqttLogin($name) { Get-Content "$env:LOCALAPPDATA\jarvis-data\mqtt\$name.env" | ForEach-Object { $key, $value = $_ -split '=', 2; Set-Item "Env:$key" $value } }
Import-MqttLogin server

# 3. Choose what the server allows (same window). Then the mode itself is chosen in the app's Settings.
#    a. Local AI only (Ollama must be running with the model: ollama list)
$env:HOME_LLM_ENABLED = "true"
$env:HOME_LLM_MODE = "local"
#    b. Also allow Cloud AI (HOME_LLM_CLOUD_API_KEY must already be in backend\.env)
$env:HOME_LLM_CLOUD_ALLOWED = "true"
(Select-String -Path .env -Pattern '^HOME_LLM_CLOUD_API_KEY=.+' -Quiet)   # True if a key is set; never shows it
#    c. Also allow automatic mode to use the cloud when the local AI cannot answer
$env:HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED = "true"
#    d. Or start in another mode: "cloud", "auto" or "rules" (only allowed ones; the app can change it later)
$env:HOME_LLM_MODE = "auto"

# 4. The server (same window)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 5. The pretend house (new window)
cd simulator
..\backend\.venv\Scripts\python.exe sim.py --login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"

# 6. The app (new window), then open Settings -> Jarvis intelligence
cd frontend
npx expo start --web --port 8090

# 7. The mode from PowerShell (any window, with your API token)
$h = @{ Authorization = "Bearer $env:HOME_API_TOKEN" }
Invoke-RestMethod http://127.0.0.1:8000/api/jarvis/mode -Headers $h | ConvertTo-Json -Depth 5
Invoke-RestMethod http://127.0.0.1:8000/api/jarvis/mode -Method Put -Headers $h -ContentType application/json -Body '{"mode":"local"}' | Select-Object selected, effective
Invoke-RestMethod http://127.0.0.1:8000/api/jarvis/mode -Method Put -Headers $h -ContentType application/json -Body '{"mode":"auto"}' | Select-Object selected, effective, auto_cloud_fallback
Invoke-RestMethod http://127.0.0.1:8000/api/jarvis/mode -Method Put -Headers $h -ContentType application/json -Body '{"mode":"rules"}' | Select-Object selected

# 8. One question, and who understood it
Invoke-RestMethod http://127.0.0.1:8000/api/jarvis -Method Post -Headers $h -ContentType application/json -Body '{"text":"is it chilly in there"}'

# 9. Take the cloud away: stop the server (Ctrl+C), then start it again without the permissions.
#    A saved Cloud AI choice is then not used (the settings decide), and nothing is sent to Groq.
Remove-Item Env:HOME_LLM_CLOUD_ALLOWED, Env:HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 10. Turn every model off (the rules only, whatever is saved)
Remove-Item Env:HOME_LLM_ENABLED, Env:HOME_LLM_MODE -ErrorAction SilentlyContinue
```

The model measurements (they send made-up questions only; the cloud ones use the free quota):

```powershell
cd backend
.\.venv\Scripts\python.exe tools\llm_eval.py eval                                     # the local model
.\.venv\Scripts\python.exe tools\llm_eval.py eval --provider groq --allow-cloud       # about 19 minutes, about 120,000 tokens
.\.venv\Scripts\python.exe tools\llm_eval.py jarvis --provider groq --allow-cloud     # through all of JARVIS
```

Stage 2.3.5's measurements (`tools/nlu_eval.py`; Ollama must be running for "model" and "pipeline"; the results go to
`%LOCALAPPDATA%\jarvis-data\nlu-eval`):

```powershell
cd backend
.\.venv\Scripts\python.exe tools\nlu_eval.py leaks                                    # held-out sentences found elsewhere: expect []
# The original 84 (unchanged), the development set, the held-out set: rules only, the model only, all of JARVIS
foreach ($set in "original", "development", "heldout") {
  .\.venv\Scripts\python.exe tools\nlu_eval.py rules    --set $set                    # no model at all (rules-only mode)
  .\.venv\Scripts\python.exe tools\nlu_eval.py model    --set $set                    # Qwen3 directly, no rules in front
  .\.venv\Scripts\python.exe tools\nlu_eval.py pipeline --set $set --mode local       # all of JARVIS, local mode
}
.\.venv\Scripts\python.exe tools\nlu_eval.py pipeline --set heldout --mode auto       # automatic, local first, no cloud
# A few questions to the real Groq (counts against the free quota; paced, never retried, stops at --max-requests)
.\.venv\Scripts\python.exe tools\nlu_eval.py model --set development --provider groq --allow-cloud --items 1,11,12,13,43 --max-requests 5
.\.venv\Scripts\python.exe tools\nlu_eval.py pipeline --set heldout --mode cloud --allow-cloud --items 9,10,12,31,65 --max-requests 5
```

The output says `"modified_since_frozen": false` while a set is unchanged since it was frozen.

## Troubleshooting

| Problem | Check |
|---|---|
| Settings: "This server is older and has no intelligence modes" | The server is from before Stage 2.3.4: update and restart it |
| A mode cannot be chosen | The reason is shown under it. Only the server's settings (above) can allow it |
| "Not changed. Too many requests" | More than 10 changes a minute. Wait a minute |
| "Mode: Automatic · local only, cloud fallback disabled" | `HOME_LLM_AUTO_CLOUD_FALLBACK_ALLOWED` (and `HOME_LLM_CLOUD_ALLOWED`) are not `true` |
| "Local AI unavailable" / "Not running" | Is Ollama running? `Invoke-RestMethod http://127.0.0.1:11434/api/version` |
| "model not installed" | `ollama list`. The name must match `HOME_LLM_LOCAL_MODEL` exactly |
| "still starting" for long | Loading takes about 10 s. `ollama ps` shows when it is loaded. Low RAM makes it slower |
| "Cloud processing disabled" | `HOME_LLM_CLOUD_ALLOWED` is not `true` in the server's window or `backend\.env` |
| "Cloud AI key missing" / "key not accepted" | `HOME_LLM_CLOUD_API_KEY` in `backend\.env`: one word, no spaces or quotes. Make a new key on console.groq.com if it was revoked |
| "Cloud usage limit reached" | Wait (Groq's minute limit resets within a minute; the daily one within a day). Changing the mode does not reset it |
| "Cloud AI unavailable" | Internet, firewall or a proxy that blocks api.groq.com (the server ignores the proxy settings) |
| Server does not start | The error names the setting. A key is never shown in it. The local URL must be this computer; times must be under 8 |

## Known limits

- **The rules go first.** A question the rules take for a strong match is never sent to a model, so a strong match the
  rules get wrong stays wrong ("Is it toasty in the bathroom?" gives the whole room). Strong and weak are decided by
  word patterns, not by measured confidence.
- **Filler words before a question** ("yo", "um", "Hey, quick question,") can make the rules take a harmless question
  for an order ("yo is the fan on" is refused). This was so before Stage 2.3.5 too.
- **Questions back have no memory yet.** The user asks again in full (Stage 2.3.7 plans follow-up questions).
- **The local model asks back too rarely, and sometimes when it is not needed**: on the held-out set every correct
  question back came from the rules, and the real Qwen3 asks back about "How much moisture is in the air?".
- **History (Stage 2.3.6)** has its own limits: only saved readings, only the supported periods, no memory. See
  `docs/JARVIS_HISTORY.md`, "Known limits".
- **Automatic mode only falls back after technical problems.** A valid but wrong local answer, or a question back, is
  not sent on.
- **At most two things per question** (Stage 2.3.6; more get a request to narrow the question), and **no memory** of
  earlier questions.
- **Either model makes mistakes** (see Accuracy). A mistake gives a true answer to a slightly different question.
- **The guards use word patterns.** They now see orders at the start of a sentence and after "and", "then" or a full
  stop, and requests for secrets, before any model. Other wordings can still get past them ("I'd love the fan going a
  bit faster" reaches the model, which can only say "action"), and they do not find every private detail.
- **Cloud:** the question leaves the laptop; it needs internet; the free limits are small (about 5 questions a minute);
  our own counts start again when the server restarts; and Groq could change its limits, models or terms.
- **Anyone with the API token can change the mode** (there are no administrator accounts). The server's settings still
  limit what can be chosen.
- A cloud request that was already sent cannot be called back when the mode changes.
- The voice program, camera AI and face recognition were not changed. With the cloud allowed, the text of a spoken
  question (never the recording) can be sent to Groq.
- **No model is a safety system.** Fire, gas, the alarm and the door are decided by the rules in the server, never by a
  model. This is a student prototype, not a certified safety or security system.
