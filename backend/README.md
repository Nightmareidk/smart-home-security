# Backend

The server on the laptop (Python, FastAPI). It:

- receives messages from the boards and the AI programs over MQTT (`docs/CONTRACT.md`),
- keeps the current state of the house and saves readings, alerts and door activity in SQLite,
- applies the alert rules (mold risk, fire, intruder, thirsty plant, failed unlocks, board offline),
- sends live updates to the app over a WebSocket,
- takes commands from the app (switches, door, armed) and sends them to the boards.

## Layout

| File | What it does |
|---|---|
| `app/main.py` | The web routes, token check and rate limit |
| `app/hub.py` | The middle: takes in messages, runs commands, raises alerts |
| `app/alarm.py` | The only copy of the rules for silencing the alarm |
| `app/rules.py` | The alert rules (pure logic, easy to test) |
| `app/jarvis.py` | Jarvis: works out what a typed or spoken sentence means. Only an exact command can do something |
| `app/house_tools.py` | Read-only facts about the house right now, as structured data (see `docs/HOUSE_TOOLS.md`) |
| `app/jarvis_answers.py` | Turns those facts into Jarvis's sentences |
| `app/llm.py` | Optional language model, local (Ollama) or cloud (Groq, only when allowed): only chooses a read-only tool for questions the rules do not understand (`docs/JARVIS_LLM.md`) |
| `app/intelligence.py` | JARVIS's intelligence modes (local, cloud, automatic local-first, rules): which model a question may reach, one time limit per question, and the mode saved from the app |
| `app/state.py` | The current picture of the house, with checks on every incoming value |
| `app/db.py` | SQLite storage |
| `app/mqtt.py` | The broker connection: its own login, TLS, MQTT 5, and reconnecting by itself |
| `app/config.py` | Settings, read from environment variables starting with `HOME_` |
| `tools/secure_broker.py` | Mosquitto with passwords, topic rules and TLS, for development (`dev_broker.py` starts it too) |
| `tools/llm_eval.py` | Measures a real model (Ollama, or Groq with `--allow-cloud`): accuracy on 84 questions, and speed. Not part of the tests |
| `tools/nlu_eval.py`, `tools/eval_sets/` | Stage 2.3.5: how well JARVIS understands questions, on the original 84, a development set and a frozen held-out set, with the rules only, a model only, or all of JARVIS. Not part of the tests (`docs/JARVIS_LLM.md`, "Accuracy (Stage 2.3.5)") |
| `tests/` | 70 tests: `python -m pytest` |

## Safety rules built in

- Every route except `/api/health` needs the access token.
- The broker needs a login for every program, and each one may only use its own topics. Only the server may send
  commands, so no board or program can skip its checks (see `docs/MQTT_SECURITY.md`).
- The door can never be unlocked with `source: "voice"`.
- Jarvis only acts when the whole sentence is in its list of commands. It cannot unlock the door or turn security off.
- Nothing can silence the alarm unless the flame and gas readings are fresh and normal, no critical alert is open, and
  the broker and both boards are connected. The `Hub` checks this for the app, Jarvis and every direct request. There
  is no override (see `docs/HOUSE_TOOLS.md`).
- Jarvis does not know who is speaking. The wake word is not a security check (see `ai/jarvis/README.md`).
- Jarvis never gives an old reading as the current one, and never says that the house is safe. An old danger is still
  a danger. Missing readings are never replaced with 0 or "no flame".
- Old readings of a plant that has stopped reporting cannot raise new dry plant alerts. An invalid flame, gas, soil or
  climate reading stays invalid until that sensor sends a valid one.
- A flame or gas danger is saved straight away, and is still a danger after a restart. If it cannot be saved or
  loaded, the alarm cannot be silenced.
- How old something is never depends only on the computer's clock, which can be changed.
- Toggle is refused unless the device's current state is confirmed. On and off still work.
- The temperature, humidity and air quality are checked, timed and saved separately. Old or missing readings cannot
  raise or end a mold warning (see `docs/HOUSE_TOOLS.md`).
- The pump always gets a time limit (10 s by default, 60 s at most).
- Messages with impossible values, bad JSON or too large a size are ignored.
- API docs are switched off unless `HOME_ENV=dev`. Outside dev, the server will not start with the default token.

See `docs/RUNNING.md` to start it.
