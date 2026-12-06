# JARVIS and its optional language model (local or cloud)

JARVIS understands typed and spoken sentences with fixed rules (`backend/app/jarvis.py`). It can also use a language
model, either **on this laptop** (Ollama with Qwen3 1.7B, since Stage 2.3.2) or **in the cloud** (Groq with GPT-OSS 20B,
since Stage 2.3.3). The model has one job: **for a question that the rules did not understand, choose which read-only
house tool can answer it.** It never answers by itself and it never controls anything. It is off unless you turn it on,
and the cloud is only used when you also allow it.

## Local or cloud: what is different

| | Local (Ollama) | Cloud (Groq) |
|---|---|---|
| Where the model runs | On this laptop | On Groq's servers, over the internet |
| What leaves the laptop | Nothing | The question, the fixed instructions and the answer format (see "What is sent") |
| Needs | Ollama and the downloaded model, about 1.5 GB of GPU memory | Internet and your own Groq API key |
| Cost | None | Free tier (no billing set up). It has limits per minute and per day |
| Speed (measured, through the server) | About 0.24 s once loaded; about 11 s to load | About 0.72 s (most of it the internet) |
| Accuracy on the 84 test questions | 78 / 84 | 76 / 84 (4 timeouts); 76 / 80 answered |
| Turned on with | `HOME_LLM_PROVIDER=ollama` | `HOME_LLM_PROVIDER=groq` **and** `HOME_LLM_CLOUD_ALLOWED=true` and a key |

Both use the same rules in front, the same nine tools, the same checks on the reply and the same answer code. Only one
provider is used at a time, chosen in the settings. There is no automatic switching between them (that is Stage 2.3.4).

### Why Groq and not Gemini

Gemini was the plan, but the Google Cloud account had reached its limit of projects, so a key could not be made. Groq
has a free tier without billing, a documented strict JSON-schema output for `openai/gpt-oss-20b` (the reply can only be
one of the allowed shapes), and an OpenAI-style API that works with the `httpx` library the server already uses, so no
new package was needed.

## How a sentence is handled

```text
text from the app, chat.py or the voice program (speech is turned into text first)
  -> POST /api/jarvis (the API token is checked)
  -> jarvis.interpret(): the rules, exactly as before
       a command ("turn on the fan")            -> the command path and every safety check, as before
       a question the rules know                -> the house tools -> jarvis_answers.py, as before
       a question about the past or a trend     -> "I only know the latest readings ...", as before
       a refusal (unlock, disarm, "not", later) -> the same refusal, as before
       "unknown" (the rules did not understand) -> only now, and only if a model is on:
  -> two fixed checks, before any model:
       asks for a password, token, key or settings  -> refused ("I cannot share ...")
       asks to change something (turn, power, reset, unlock, ...) -> refused ("I have not done anything")
  -> llm.py: the one configured provider gets ONLY the question and the fixed instructions
       Ollama (local)  or  Groq (cloud: only if allowed, a key is set, and under the limits)
  -> the model chooses: one read-only tool and its focus, "action", or "unsupported"
  -> llm.py checks the choice (anything else is refused)
  -> jarvis.py reads the house NOW with that tool, and jarvis_answers.py writes the answer
  -> {"ok", "reply", "intent", "understood_by": "rules" | "local_model" | "cloud_model"}
```

So the model can only choose **which** verified answer is given. The numbers, the freshness ("outdated", "saved before
the server restarted"), the danger warnings and the wording all come from the same code as before.

## The tools the model can choose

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
"Who is home" and questions about the past are not tools: the rules answer or refuse them as before.

## Why the model can never act

The safety comes from how the code is built, not from the prompt, and it is the same for both providers:

1. **Commands never reach a model.** Every command is recognised by the rules first, and a model is only asked about
   sentences the rules call "unknown". A test checks this for every one of the command sentences.
2. **The model's choices are only read-only tools.** There is no tool for commands in the list, in the output format or
   in the code that runs the choice. Ollama gets `OUTPUT_SCHEMA`. Groq gets `GROQ_SCHEMA` in strict mode: the same
   choices, written so that Groq accepts them (an object at the top, and a `kind` that is the tool's name, `action` or
   `unsupported`). Each tool still only allows its own focus values.
3. **The reply is untrusted, even with HTTP 200.** `read_choice()` (Ollama) and `read_groq_choice()` (Groq) refuse
   anything that is not exactly one allowed choice: other tools, extra fields, wrong types, markdown, text around the
   JSON, a key twice, a cut-off answer, `tool_calls`, a refusal, more than one answer, another model's name, more than
   500 characters or a reply over 64 KB. Both then use the same strict `Choice`. Groq's reasoning text, if it were sent,
   is never read. No `eval`, no `exec`, no import from a name.
4. **The provider never gets the Hub.** `llm.py` has no access to the house, the database, MQTT, settings or secrets.
   Groq gets no tools of its own either: no web search, no code execution, no functions.
5. **Tests try every possible choice** of either model after a dangerous question and check that nothing in the house
   changed (`backend/tests/test_jarvis_llm.py`, `backend/tests/test_jarvis_cloud.py`).

So the worst a wrong or tricked model can do is choose the wrong read-only tool, and the answer is still true.

## What is sent (privacy)

**Local (Ollama):** nothing leaves the laptop. The address must be `127.0.0.1`, `localhost` or `::1`.

**Cloud (Groq):** one HTTPS request to `https://api.groq.com/openai/v1/chat/completions` (fixed in the code; no setting
can change it) for each question that reaches the model, with exactly:

- the model name (`openai/gpt-oss-20b`),
- the fixed instructions: the nine tool names and descriptions, the rules for choosing, and 11 made-up examples,
- the answer format (`GROQ_SCHEMA`),
- the question, with extra spaces removed and cut to 200 characters,
- `reasoning_effort`, `include_reasoning: false`, `max_completion_tokens`, `temperature: 0`, `seed: 0`, `stream: false`,
- and your Groq key in the `Authorization` header.

**Never sent:** sensor readings (temperature, humidity, soil, flame, gas), the door lock, security, alerts, camera
pictures, faces, people, the database, earlier questions, the server's API token, MQTT logins or any other setting.
The house is read **after** the model has chosen, on the laptop. Tests check the request's body and headers.

Please keep in mind:

- **The question itself may be private.** Whatever you type or say goes to Groq if the rules do not understand it. The
  checks before the model refuse questions with words such as "password", "token" or "key", but **a word list cannot
  find every private detail.** Do not put personal information in questions while the cloud is on.
- **What Groq does with it:** Groq's page "Your Data" (console.groq.com/docs/your-data, read on 6 December 2026) says that
  by default it does not keep inference requests, but that it may keep inputs and outputs for up to 30 days when it is
  troubleshooting errors or investigating abuse, and that Zero Data Retention can be turned on in its Data Controls
  settings. That page does not say whether API data is used for training. This project cannot check what Groq really
  does; read Groq's current terms before turning the cloud on.
- The request goes over HTTPS with the certificate checked. The computer's proxy settings are ignored, and redirects
  are not followed, so the key only goes to Groq's address.

## Turning it on and off

In the server's PowerShell window, before starting it (or put the same lines in `backend/.env`):

```powershell
# Local model
$env:HOME_LLM_ENABLED = "true"
$env:HOME_LLM_PROVIDER = "ollama"

# Cloud model: all three, and HOME_LLM_CLOUD_API_KEY in backend\.env (never type the key in a shared window or a chat)
$env:HOME_LLM_ENABLED = "true"
$env:HOME_LLM_PROVIDER = "groq"
$env:HOME_LLM_CLOUD_ALLOWED = "true"

# Off (the default): JARVIS works exactly as before
$env:HOME_LLM_ENABLED = "false"
```

If `HOME_LLM_PROVIDER=groq` but `HOME_LLM_CLOUD_ALLOWED` is not `true`, **nothing is sent**: JARVIS uses its rules and
the app says "Cloud processing disabled". If the key is missing, nothing is sent and the app says "Cloud AI key missing".
The server starts in both cases.

| Setting | Default | Why |
|---|---|---|
| `HOME_LLM_ENABLED` | false | Existing setups work without any model |
| `HOME_LLM_PROVIDER` | ollama | `ollama` (local) or `groq` (cloud) |
| `HOME_LLM_LOCAL_URL` | http://127.0.0.1:11434 | Must be this computer |
| `HOME_LLM_LOCAL_MODEL` | qwen3:1.7b | Letters, numbers and `._:-` only |
| `HOME_LLM_TIMEOUT_SECONDS` | 6 | Local. Under 8: the app and the voice program give up after 8 seconds |
| `HOME_LLM_CONTEXT_SIZE` | 2048 | Local. The prompt and question are about 820 tokens |
| `HOME_LLM_MAX_OUTPUT_TOKENS` | 64 | Local. A choice is about 22 tokens |
| `HOME_LLM_MAX_CONCURRENT_REQUESTS` | 1 | Local. More questions at once are answered "busy", not queued |
| `HOME_LLM_KEEP_ALIVE` | 10m | Local. `0` unloads after every question. Never forever |
| `HOME_LLM_CLOUD_ALLOWED` | false | The permission to send questions to the cloud |
| `HOME_LLM_CLOUD_MODEL` | openai/gpt-oss-20b | The only approved model. Any other name is refused at start-up |
| `HOME_LLM_CLOUD_API_KEY` | (none) | Your Groq key. Kept as a secret: never logged, never in the status or the app |
| `HOME_LLM_CLOUD_REASONING_EFFORT` | low | low, medium or high. Low is enough to choose a tool, and is the fastest |
| `HOME_LLM_CLOUD_TIMEOUT_SECONDS` | 6 | Under 8, like the local one |
| `HOME_LLM_CLOUD_MAX_OUTPUT_TOKENS` | 256 | 64 to 1024. Reasoning tokens count too (see "Accuracy" for what was used) |
| `HOME_LLM_CLOUD_MAX_CONCURRENT_REQUESTS` | 1 | One at a time; more are answered "busy" |
| `HOME_LLM_CLOUD_REQUESTS_PER_MINUTE` | 4 | Our own limit, under Groq's (see below) |
| `HOME_LLM_CLOUD_REQUESTS_PER_DAY` | 200 | Our own limit, under Groq's. Counted since the server started |

The app's Jarvis tab shows one line under the title:

| Line | When |
|---|---|
| Built-in rules only | No model is on |
| Local AI ready · runs on this laptop | The local model is loaded |
| Local AI is starting · built-in rules meanwhile / Local AI unavailable · using built-in rules | Local problems |
| Cloud AI on · questions may be sent to Groq | The cloud is allowed, but has not answered yet (a key alone proves nothing) |
| Cloud AI available · questions may be sent to Groq | Groq answered the last question |
| Cloud processing disabled · using built-in rules | Groq is chosen, but not allowed |
| Cloud usage limit reached · using built-in rules | Groq's limit, or our own, was reached |
| Cloud AI key missing / key not accepted / unavailable · using built-in rules | Other cloud problems |

An answer whose tool a model chose has a small note under it: "Understood by the local AI · facts from the house
sensors" or "Understood by the cloud AI · facts from the house sensors". Answers from the rules have no note.
`GET /api/jarvis/status` (with the token) returns the same information and, for the cloud, counts since the server
started (requests, tokens, times a limit stopped a question). Never the key, a prompt, a setting or an error's text.

## Free tier and limits

Groq's limits are per organisation and per model. For `openai/gpt-oss-20b`, Groq's rate-limits page lists 30 requests
a minute, 1,000 a day, 8,000 tokens a minute and 200,000 tokens a day (the page says its table shows the base limits of
the Developer plan; your own limits are on console.groq.com/settings/limits). The headers of the real replies on this
account said **1,000 requests a day and 8,000 tokens a minute**. One question uses about 1,450 tokens (the instructions
are most of it), so **about 5 questions a minute** fit.

What the server does about it:

- Our own limits, below Groq's: 4 questions a minute and 200 a day by default, one at a time.
- After each reply it reads Groq's headers. If there are not enough tokens left for another question, or no requests
  left for the day, it does not ask again until Groq's reset time.
- After HTTP 429 it waits for `retry-after` (60 seconds if Groq does not say; never more than a day).
- **Nothing is ever retried**, and there are no background or health-check requests: Groq is only contacted for a
  user's question that the rules did not understand and that passed the checks.
- While a limit applies, JARVIS answers at once with "the cloud AI usage limit has been reached", and its rules and
  commands work as usual. No other provider is used instead.
- Only the approved model can be chosen, and a reply from any other model is refused.

## When the model fails

| What happened | What JARVIS does |
|---|---|
| Off | Exactly as before ("Sorry, I did not understand that ...") |
| Groq chosen, but not allowed | "... the cloud AI is not allowed in the settings, so I did not send your question." Nothing is sent |
| No key | "... the cloud AI has no key set up." Nothing is sent |
| Key refused (HTTP 401 or 403) | "... the cloud AI did not accept its key." |
| Usage limit (HTTP 429, or our own limit) | "... the cloud AI usage limit has been reached. Please try again later." |
| No internet, name not found, bad certificate, connection lost | "... the cloud AI is not available right now." |
| Ollama not running | "... the local AI is not available right now." |
| Model not found (HTTP 404) | "... the local AI model is not installed." / "... the cloud AI model is not available." |
| Other HTTP error (400, 413, 422, 5xx) | "... the AI had a problem." Only a reason code is kept, never the error's text |
| No answer within 6 seconds | "... took too long ..." (the local model is then loaded in the background) |
| Another question is being answered | "... is busy ..." straight away |
| A reply that is not one allowed choice | "... gave an answer that I could not check, so I did not use it." |
| The model says "action" | "I can only change something when you give me one exact command ... I have not done anything." |
| The model says "unsupported" | "Sorry, I cannot answer that. I can only tell you how things in the house are right now." |

Commands, the questions the rules know, sensor messages and fire and gas alerts keep working in every case. Nothing
is retried, nothing is made up, and a failed cloud question is never sent to another provider.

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

The server never waits for a model on its main loop. With either provider, sensor messages, fire and gas alerts and
other requests are handled while a question waits (tested with a fire alarm during a slow answer: the critical alert
came in about 1.6 s and other requests took under 0.03 s).

## Accuracy (the real models, measured)

`backend/tools/llm_eval.py` asks the model directly, without the rules in front, so the rules cannot make a model look
better. 25 questions were used to write the prompt; 84 other questions, with their expected results written before
any run, were used to measure it. Both models got the same instructions (only the reply shape differs).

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

## Start everything (development laptop)

Use one PowerShell window for each, in the repo folder. No real key or password is written here.

```powershell
# 1. The secured broker (docs/MQTT_SECURITY.md)
cd backend
.\.venv\Scripts\python.exe tools\secure_broker.py run

# 2. Load the server's MQTT login into the server's window (made by secure_broker.py setup)
cd backend
function Import-MqttLogin($name) { Get-Content "$env:LOCALAPPDATA\jarvis-data\mqtt\$name.env" | ForEach-Object { $key, $value = $_ -split '=', 2; Set-Item "Env:$key" $value } }
Import-MqttLogin server

# 3a. Local model: Ollama must be running with the model (ollama list)
$env:HOME_LLM_ENABLED = "true"
$env:HOME_LLM_PROVIDER = "ollama"

# 3b. OR the cloud model: HOME_LLM_CLOUD_API_KEY must already be in backend\.env
$env:HOME_LLM_ENABLED = "true"
$env:HOME_LLM_PROVIDER = "groq"
$env:HOME_LLM_CLOUD_ALLOWED = "true"
# Check that the key is set, without showing it:
(Select-String -Path .env -Pattern '^HOME_LLM_CLOUD_API_KEY=.+' -Quiet)

# 4. The server (same window as 2 and 3)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 5. The pretend house (new window)
cd simulator
..\backend\.venv\Scripts\python.exe sim.py --login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"

# 6. The app (new window)
cd frontend
npx expo start --web --port 8090

# 7. The cloud evaluation (new window; sends the 84 made-up questions to Groq, about 19 minutes, about 120,000 tokens)
cd backend
.\.venv\Scripts\python.exe tools\llm_eval.py eval --provider groq --allow-cloud
.\.venv\Scripts\python.exe tools\llm_eval.py jarvis --provider groq --allow-cloud   # through all of JARVIS
.\.venv\Scripts\python.exe tools\llm_eval.py eval                                     # the local model, for comparison

# 8. The status of the model in use, and one question (any window, with your API token)
$h = @{ Authorization = "Bearer $env:HOME_API_TOKEN" }
Invoke-RestMethod http://127.0.0.1:8000/api/jarvis/status -Headers $h | ConvertTo-Json -Depth 4
Invoke-RestMethod http://127.0.0.1:8000/api/jarvis -Method Post -Headers $h -ContentType application/json -Body '{"text":"is it chilly in there"}'

# 9. Turn the cloud off: stop the server (Ctrl+C) in its window, then start it again without the cloud
Remove-Item Env:HOME_LLM_CLOUD_ALLOWED
Remove-Item Env:HOME_LLM_PROVIDER
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 10. Turn every model off
Remove-Item Env:HOME_LLM_ENABLED
```

## Troubleshooting

| Problem | Check |
|---|---|
| "Local AI unavailable" | Is Ollama running? `Invoke-RestMethod http://127.0.0.1:11434/api/version` |
| "model not installed" | `ollama list`. The name must match `HOME_LLM_LOCAL_MODEL` exactly |
| "still starting" for long | Loading takes about 10 s. `ollama ps` shows when it is loaded. Low RAM makes it slower |
| "Cloud processing disabled" | `HOME_LLM_CLOUD_ALLOWED` is not `true` in the server's window or `backend\.env` |
| "Cloud AI key missing" / "key not accepted" | `HOME_LLM_CLOUD_API_KEY` in `backend\.env`: one word, no spaces or quotes. Make a new key on console.groq.com if it was revoked |
| "Cloud usage limit reached" | Wait (Groq's minute limit resets within a minute; the daily one within a day). The status shows the counts |
| "Cloud AI unavailable" | Internet, firewall or a proxy that blocks api.groq.com (the server ignores the proxy settings) |
| Server does not start | The error names the setting. A key is never shown in it. The local URL must be this computer; timeouts must be under 8 |

## Known limits

- **The rules go first.** A question the rules misunderstand is never sent to a model. For example "How much moisture is
  in the air?" is answered with the soil, as before (a tool-choice improvement planned for Stage 2.3.5).
- **One tool per question**, and **no memory** of earlier questions.
- **Either model makes mistakes** (see Accuracy). A mistake gives a true answer to a slightly different question.
- **The checks before the model use word lists.** Some wordings get past them ("crank up the fan" is sent to the model,
  which then says "action"), and some harmless questions are refused because they contain a word such as "reset".
- **Cloud:** the question leaves the laptop; it needs internet; the free limits are small (about 5 questions a minute);
  our own day count starts again when the server restarts; and Groq could change its limits, models or terms.
- The voice program, camera AI and face recognition were not changed. With the cloud on, the text of a spoken question
  (never the recording) is sent to Groq.
- **No model is a safety system.** Fire, gas, the alarm and the door are decided by the rules in the server, never by a
  model. This is a student prototype, not a certified safety or security system.
