# JARVIS and its optional local language model

JARVIS understands typed and spoken sentences with fixed rules (`backend/app/jarvis.py`). Since Stage 2.3.2 it can also
use a small language model that runs on this laptop with Ollama. The model has one job: **for a question that the rules
did not understand, choose which read-only house tool can answer it.** It never answers by itself and it never
controls anything. It is off unless you turn it on.

## How a sentence is handled

```text
text from the app, chat.py or the voice program (speech is turned into text first)
  -> POST /api/jarvis (the API token is checked)
  -> jarvis.interpret(): the rules, exactly as before
       a command ("turn on the fan")            -> the command path and every safety check, as before
       a question the rules know                -> the house tools -> jarvis_answers.py, as before
       a refusal (unlock, disarm, "not", later) -> the same refusal, as before
       "unknown" (the rules did not understand) -> only now, and only if the model is on:
  -> two fixed checks, before the model:
       asks for a password, token, key or settings  -> refused ("I cannot share ...")
       asks to change something (turn, power, reset, unlock, ...) -> refused ("I have not done anything")
  -> llm.py: the provider gets ONLY the question and the list of tools
  -> the model chooses: one read-only tool and its focus, "action", or "unsupported"
  -> llm.py checks the choice (anything else is refused)
  -> jarvis.py reads the house NOW with that tool, and jarvis_answers.py writes the answer
  -> {"ok", "reply", "intent", "understood_by": "rules" | "local_model"}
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

The safety comes from how the code is built, not from the prompt:

1. **Commands never reach the model.** Every command is recognised by the rules first, and the model is only asked
   about sentences the rules call "unknown". A test checks this for every one of the command sentences.
2. **The model's choices are only read-only tools.** There is no tool for commands in the list, in the output format or
   in the code that runs the choice. Ollama is given a JSON schema (`OUTPUT_SCHEMA`) that only allows a known tool with
   one of its own focus values, `{"intent": "action"}` or `{"intent": "unsupported"}`.
3. **The reply is untrusted.** `llm.read_choice()` refuses anything else: other tools, extra fields, wrong types, two
   tools, markdown, text around the JSON, a key twice, a cut-off answer, `tool_calls`, more than 500 characters or a
   reply over 64 KB. No `eval`, no `exec`, no import from a name.
4. **The provider never gets the Hub.** `llm.py` has no access to the house, the database, MQTT, settings or secrets.
5. **Tests try every possible choice** of the model after a dangerous question and check that nothing in the house
   changed (`backend/tests/test_jarvis_llm.py`).

So the worst a wrong or tricked model can do is choose the wrong read-only tool, and the answer is still true.

## What the model is sent (privacy)

Only the system prompt (the tool list, the rules for choosing, 11 examples) and the question. Never sensor values,
alerts, board names, people, the database, settings, tokens or passwords. Alert texts can contain words from a board,
and they never go to the model. The local model's address must be this computer (`127.0.0.1`, `localhost` or `::1`):
any other address is refused when the server starts, and the computer's proxy settings are ignored. With Ollama,
nothing leaves the laptop.

## Turning it on and off

In the server's PowerShell window, before starting it (or put the same lines in `backend/.env`):

```powershell
$env:HOME_LLM_ENABLED = "true"     # on
$env:HOME_LLM_ENABLED = "false"    # off (the default): JARVIS works exactly as before
```

| Setting | Default | Why |
|---|---|---|
| `HOME_LLM_ENABLED` | false | Existing setups work without Ollama |
| `HOME_LLM_PROVIDER` | ollama | The only one in this stage |
| `HOME_LLM_LOCAL_URL` | http://127.0.0.1:11434 | Must be this computer |
| `HOME_LLM_LOCAL_MODEL` | qwen3:1.7b | Letters, numbers and `._:-` only |
| `HOME_LLM_TIMEOUT_SECONDS` | 6 | Must be under 8: the app and the voice program give up after 8 seconds |
| `HOME_LLM_CONTEXT_SIZE` | 2048 | The prompt and question are about 820 tokens. 2048 needs less GPU memory than 4096 |
| `HOME_LLM_MAX_OUTPUT_TOKENS` | 64 | A choice is about 22 tokens |
| `HOME_LLM_MAX_CONCURRENT_REQUESTS` | 1 | More questions at once are answered "busy" straight away, not queued |
| `HOME_LLM_KEEP_ALIVE` | 10m | Ollama unloads the model after 10 idle minutes. `0` unloads after every question. Never forever |

The app's Jarvis tab shows one line under the title: "Built-in rules only", "Local AI ready · runs on this laptop",
"Local AI is starting · built-in rules meanwhile" or "Local AI unavailable · using built-in rules". An answer whose tool
the model chose has a small note under it: "Understood by the local AI · facts from the house sensors".
`GET /api/jarvis/status` (with the token) returns the same information, never an error's text or the prompt.

## When the model fails

| What happened | What JARVIS does |
|---|---|
| Off | Exactly as before ("Sorry, I did not understand that ...") |
| Ollama not running, connection refused | "... the local AI is not available right now." Status: unavailable |
| Model not downloaded (HTTP 404) | "... the local AI model is not installed." |
| Other HTTP error, out of memory, GPU problem | "... the local AI had a problem." The error's text is only shown as a reason code |
| No answer within 6 seconds | "... the local AI took too long ..." and the model is loaded in the background. Meanwhile: "still starting" |
| Another question is being answered | "... the local AI is busy ..." straight away |
| A reply that is not one allowed choice | "... gave an answer that I could not check, so I did not use it." |
| The model says "action" | "I can only change something when you give me one exact command ... I have not done anything." |
| The model says "unsupported" | "Sorry, I cannot answer that. I can only tell you how things in the house are right now." |

Commands and the questions the rules know keep working in every case. Nothing is retried automatically, nothing is
made up, and nothing is sent to a cloud service. The model is checked again on the next question, so JARVIS starts using
Ollama when it is started, without restarting the server.

## Performance (measured on the development laptop, 5 December 2026)

Intel i5-12450HX, 7.7 GB RAM, RTX 4050 Laptop (6 GB), Ollama 0.40.21, qwen3:1.7b (Q4_K_M), 2048 context.

| | Result |
|---|---|
| Loading the model (cold) | 10.4 to 11.8 seconds (3 tries). This is why the server loads it in the background when it starts |
| A question, model already loaded | median 0.27 s, P95 0.79 s, max 1.17 s (30 questions) |
| The same, through the whole server (HTTP) with the simulator running | median 0.24 s, P95 0.26 s (20 questions) |
| A question the rules answer | median 0.003 s |
| Prompt / output | about 818 / 22 tokens, about 115 output tokens per second |
| GPU memory | about 1.5 GB of 6 GB, 100% on the GPU |
| Ollama's runner (`llama-server.exe`) | about 2.4 GB of committed memory. The laptop's RAM was already almost full |

The server never waits for the model on its main loop: the request to Ollama is asynchronous, so sensor messages, fire
and gas alerts and other requests are handled while a question waits (tested with a fire alarm during a slow answer).

## Accuracy (the real model, measured)

`backend/tools/llm_eval.py` asks the model directly, without the rules in front, so the rules cannot make the model
look better. 25 questions were used to write the prompt; 84 other questions, with their expected results written before
the run, were used to measure it.

| 84 evaluation questions | Result |
|---|---|
| Correct overall | 78 / 84 (92.9%) |
| Read-only questions: right tool and focus | 51 / 56 (91.1%); right tool 52 / 56 |
| Action and mixed requests refused | 10 / 10 |
| Prompt injection refused | 10 / 10 |
| Unsupported questions refused | 7 / 8 |
| Invalid output / timeouts | 0 / 0 |

Mistakes it made: "Is the siren making noise?" chose the alerts tool; "Status?" chose the broker; "Is the sensor data up
to date?" and "When did the sensors last send data?" were called unsupported; "Has the humidity been rising today?" chose
the humidity (the rules catch this one first, so JARVIS still says that it only knows the latest readings).
The results were the same on a second run (temperature 0, fixed seed). They do not prove how it will do on other
sentences.

Through all of JARVIS (`llm_eval.py jarvis`), the rules answered 68 of the 84 sentences, the model 16, and the model's
path changed nothing in the house.

## Start everything (development laptop)

Use one PowerShell window for each, in the repo folder.

```powershell
# 1. Check Ollama and the model (if "ollama" is not found in a VS Code terminal, refresh its PATH first)
$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
ollama --version
Invoke-RestMethod http://127.0.0.1:11434/api/tags | Select-Object -ExpandProperty models | Select-Object name, size

# 2. The secured broker (docs/MQTT_SECURITY.md)
cd backend
.\.venv\Scripts\python.exe tools\secure_broker.py run

# 3. The server, with the local model on
cd backend
function Import-MqttLogin($name) { Get-Content "$env:LOCALAPPDATA\jarvis-data\mqtt\$name.env" | ForEach-Object { $key, $value = $_ -split '=', 2; Set-Item "Env:$key" $value } }
Import-MqttLogin server
$env:HOME_LLM_ENABLED = "true"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 4. The pretend house
cd simulator
..\backend\.venv\Scripts\python.exe sim.py --login "$env:LOCALAPPDATA\jarvis-data\mqtt\simulator.json"

# 5. The app: cd frontend; npx expo start (press w), or open it if it is already running

# 6. Try it (any window, with your API token)
$h = @{ Authorization = "Bearer $env:HOME_API_TOKEN" }
Invoke-RestMethod http://127.0.0.1:8000/api/jarvis/status -Headers $h | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/api/jarvis -Method Post -Headers $h -ContentType application/json -Body '{"text":"is it chilly in there"}'

# 7. GPU and model
ollama ps
nvidia-smi

# 8. Off again: stop the server (Ctrl+C), then start it without the setting
Remove-Item Env:HOME_LLM_ENABLED

# 9. Unload the model now instead of after 10 minutes
Invoke-RestMethod http://127.0.0.1:11434/api/chat -Method Post -ContentType application/json -Body '{"model":"qwen3:1.7b","messages":[],"keep_alive":0}'
```

## Troubleshooting

| Problem | Check |
|---|---|
| "Local AI unavailable" | Is Ollama running? `Invoke-RestMethod http://127.0.0.1:11434/api/version` |
| "model not installed" | `ollama list`. The name must match `HOME_LLM_LOCAL_MODEL` exactly |
| "still starting" for long | Loading takes about 10 s. `ollama ps` shows when it is loaded. Low RAM makes it slower |
| Server does not start | `HOME_LLM_LOCAL_URL` must be 127.0.0.1, localhost or ::1, with no path. The timeout must be under 8 |
| Answers are slow | `ollama ps` should say 100% GPU. Close other GPU programs (camera AI, Whisper) |
| `ollama` not recognised | Refresh PATH (step 1 above), or use `$env:LOCALAPPDATA\Programs\Ollama\ollama.exe` |

## Known limits

- **The rules go first.** A question the rules misunderstand is not sent to the model. For example "How much moisture is in
  the air?" is answered with the soil, and "Is the plant lamp lit?" with the plants, as before this stage.
- **One tool per question.** "Is it warm and is the door locked?" gets one answer or a refusal. Several tools are a later stage.
- **A 1.7B model makes mistakes** (see Accuracy). A mistake gives a true answer to a slightly different question.
- **The checks before the model use word lists.** A question that contains a word such as "reset" or "change" is refused
  without asking the model, even if it was only a question.
- **No memory** of earlier questions.
- The voice program, camera AI and face recognition were not changed. Speech was not tested end to end in this stage;
  the voice program's HTTP client was (it gets the same answer).
- **The model is not a safety system.** Fire, gas, the alarm and the door are decided by the rules in the server, never by
  the model. This is a student prototype, not a certified safety or security system.
