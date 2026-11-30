# How JARVIS knows about the house

JARVIS answers questions about the house **right now**. This page explains where the facts come from, when JARVIS
trusts them, and how a language model could use the same facts later. There is no language model yet.

## The idea

Finding the facts, choosing the words, and understanding the question are three separate jobs:

```
"Is the fan running?"
        |
jarvis.py           works out what was asked. Only an exact command can do something.
        |
house_tools.py      gets the facts, as structured data. It can only read.
        |
jarvis_answers.py   turns the facts into a sentence. It cannot look up or change anything.
        |
"The fan was last reported as on 5 seconds ago."
```

The tools are not given the `Hub` (which can send commands) or the database. They only get the state in memory, the
settings, the time, and one function that counts alerts through a read-only connection. A test checks that asking
every question and using every tool changes nothing.

## The tools

They are methods of `HouseTools` in `backend/app/house_tools.py`, and the server has one at `hub.tools`. They have no
web routes of their own. JARVIS uses them after `/api/jarvis` has checked the token.

| Tool | What it returns |
|---|---|
| `get_environment_status` | Temperature, humidity, air quality, air pressure, and mold risk |
| `get_device_status` | The last reported state of each device, and commands that are not confirmed |
| `get_security_status` | If security is armed on the server. The boards do not confirm this |
| `get_door_status` | The last reported state of the **lock**. Nothing measures if the door is open |
| `get_plant_status` | The soil moisture of each plant, each with its own time |
| `get_fire_and_gas_status` | The flame and gas sensors, and if either shows danger |
| `get_open_alerts` | How many alerts are open, of which kinds, and the latest ones |
| `get_connectivity_status` | The server, its connection to the broker, the boards, and the time of each sensor reading |
| `get_house_summary` | All of these, and which safety information cannot be confirmed |

An example of one reading:

```json
{
  "sensor": "temperature", "value": 24.1, "unit": "C",
  "last_updated": "2026-11-30T12:00:00+00:00", "age_seconds": 4.0,
  "status": "fresh", "fresh_seconds": 60.0, "problem": null
}
```

Something that was never received is `null`. It is never 0, "off" or "no flame". Times are the server's, in UTC,
because the boards do not send any. The time zone of the laptop does not change them.

## When a sensor reading is current

Sensors should send a reading every 2 to 10 seconds (`docs/CONTRACT.md`), so an old one means that something is wrong.

| Status | Meaning |
|---|---|
| `fresh` | Not older than the limit. This is the only status that counts as current |
| `stale` | Older than the limit |
| `missing` | Never received, or left out of the newest message (only air quality and air pressure) |
| `invalid` | The newest one had a value that cannot be right. `value` is the last valid one, if there is one |
| `unknown_time` | The broker had stored the message, or the clock was set back, so nobody knows how old it is |
| `disconnected` | The server has lost the broker, or the board is offline. `problem` says which |

The limit is **60 seconds**. This is a first choice, and **the hardware team still has to confirm it**. All the sensors
have the same planned interval, so they have the same limit. Both can be changed in `backend/.env`:

```
HOME_READING_FRESH_SECONDS=60
HOME_READING_FRESH_SECONDS_BY_SOURCE={"soil": 600}
```

The sources are `environment`, `soil` and `fire`.

## When a device or door state is current

Devices and the door **only report a change**. A light that has been on for two days has a report that is two days old,
and that is normal. So **age alone never makes a state doubtful**. These things do:

| Status | Meaning |
|---|---|
| `reported` | The last report, with no sign that a newer one was missed |
| `stale` | The server has reconnected to the broker since the report, so it could have missed a change |
| `unknown_time` | The broker sent a stored state, for example after the server restarted. Nobody knows when it was reported |
| `unknown` | Never reported |
| `invalid`, `disconnected` | The same as for sensors |

- **A sent command is not a report.** It is in `pending_command` until the board sends a new report. A stored message
  or an invalid one does not count. This is only kept in memory, so it is forgotten when the server restarts.
- **A report is not proof.** It can say that the fan is switched on, but not that the fan is turning.
- **Stored (retained) messages:** the broker marks them when it sends them again, and marks new messages as live. The
  server uses this mark, so the MQTT contract did not need to change.

Which board each device is on comes from `docs/ARCHITECTURE.md`, `docs/CONTRACT.md` and `hardware/PINS.md`. No document
says where the **heater** is, so its board is unknown.

## What "connected" means

| Connection | How it is known |
|---|---|
| App or voice to server | The server received the question |
| Server to broker | The server's own MQTT connection. It may not notice a failed network straight away (it checks with the broker every 30 seconds, and the delay has not been measured) |
| Board to broker | The board's status message, or the broker's "last will" message when the board disappears |
| Sensor data | The time of the last reading |

They are separate. **A connected broker does not mean that a board is connected, and an online board does not mean that
its sensors or devices work.** A board can be:

| Status | Meaning |
|---|---|
| `online`, `offline` | What the broker last said |
| `unknown` | There has never been a status message |
| `not_confirmed` | There has been no status message since the server reconnected to the broker |
| `cannot_check` | The server is not connected to the broker |
| `conflicting` | It was reported offline, but newer data has arrived from it |

The server cannot tell if missing readings are caused by a sensor, its wiring, the program on the board, or its Wi-Fi.
The camera board sends no data to the server (camera events come from the laptop), so only its status is known.

## Fire, gas and safety

- **An old danger is still a danger.** It stays until a new, valid, live reading **from the same sensor** shows no
  danger. A message that leaves the sensor out, a stored message and an invalid value do not end it.
- `status` is `danger` (current), `last_known_danger` (not current), `unknown`, or `no_danger_detected`. The last one is
  only used when **both** sensors have a fresh reading with no danger.
- JARVIS says any danger first, then any open critical alert, whatever was asked about.
- **JARVIS never says that the house is safe.** If safety information is missing or old, it says which.
- This is a student project, not a certified fire or gas alarm.

## Silencing the alarm

`backend/app/alarm.py` has the only copy of the rules. `Hub.set_actuator` checks them just before it sends anything that
stops the buzzer. JARVIS, the **Silence alarm** button and every direct request go through it, so none of them can skip
the rules. **There is no override.**

"On for a number of seconds" counts too, because the board then turns the buzzer off by itself.

It is only allowed if **all** of these are confirmed. Anything missing, old or unexpected means no:

| What is needed | Reason that is given if not |
|---|---|
| No danger in the last flame and gas readings, **even if they are old** | `danger` |
| No open critical alerts, counting every one | `critical_alert`, or `alerts_unavailable` if they cannot be read |
| A fresh and valid reading from both the flame and the gas sensor | `sensors` |
| The server is connected to the broker | `mqtt` |
| The plant board (flame and gas sensors) and the door board (buzzer) are online | `boards` |

- Pressing **Got it** only means that someone has seen an alert. It does not end a danger.
- `GET /api/alarm` says if silencing is allowed now, and every reason if not. `POST /api/alarm/silence` needs
  `{"confirm": true}`, and **checks the rules again**. It answers 409 with the reasons, 503 if the command could not be
  delivered, or 200 if it was sent. Nothing is tried again.
- A sent command, and even a report that the buzzer is off, cannot prove that a real alarm is silent.
- A device that can send its own messages to the broker does not go through these rules. The broker needs passwords
  (planned for Stage 2.2.4).

## What the app shows

Every state message on `/ws` also has `live`, with the facts from these tools. Each reading has its age and its limit.
The app adds the time since the message arrived, so **a reading becomes outdated by itself, with no new message**. The
limit is always the server's: it is not written in the app (`frontend/src/lib/freshness.ts`).

- The server sends a state message at least every 10 seconds, and when its connection to the broker changes. If three
  are missed, the app says **Connection lost** and reconnects, even if the connection still looks open.
- The app uses two clocks on the device, and takes the one that says more time has passed. If one is changed, something
  can look older, but never newer.
- **Connected** is only about the connection, so it is blue. Green is only used for a confirmed state, such as a door
  that is reported as locked.
- If the server is too old to send `live`, nothing is shown as live.
- `GET /api/alerts/critical` has every open critical alert and the full count, in pages. The ordinary list only has the
  newest alerts, so an old critical alert might not be in it. When someone presses **Got it**, every open app is told.

## Alerts

- **Every** open alert is counted, by severity and type, even if it is too old to be in the app's list. Counting only
  reads. JARVIS never marks an alert as seen and never deletes one.
- **Dry soil:** only a new reading can raise an alert. Before, another plant's message could raise an alert from the
  old reading of a plant that had stopped reporting.
- **Fire:** only the values in the newest message can raise an alert. To be careful, a danger in a stored message also
  raises one if the server has no value from that sensor yet, for example after it restarts.
- **Mold:** the mold timer can still raise an alert if readings stop arriving. An older test requires this, so it needs
  a team decision. JARVIS does say when it cannot confirm the mold risk.
- **Boards:** if a board is offline, a new "board offline" alert can appear when the server restarts or reconnects.

## Known limits

- All of these details are kept in memory and start again when the server restarts. A danger reading is forgotten too,
  unless the broker had stored it. The alert stays saved, and while it is open it still blocks silencing the alarm.
  Silencing also stays blocked until there are new flame and gas readings.
- No document says for certain which board has the buzzer. `docs/ARCHITECTURE.md` and `hardware/PINS.md` say the door
  board, and the rules for silencing use that. The simulator sends it from the plant board. **The hardware team needs
  to confirm this.**
- The temperature and humidity are only accepted together. If one is missing or invalid, the other in that message is
  not used either.
- If a command asks for the state that a device already has, a real board might not report again. The command would
  then stay unconfirmed. **The hardware team needs to decide this** (the simulator always reports again).
- JARVIS still looks for words to work out what a question is about, so unusual wording can get the wrong answer. **A
  question can never start an action.**
- Only the simulator has been used for testing. No real boards have been tested.

## Using the tools with a language model (later)

`TOOLS` in `house_tools.py` lists every tool and what it is for. For a first version:

1. Give the model the question, and the names and descriptions in `TOOLS`. It chooses one of the tools.
2. **The server** checks that the name is in `TOOLS`, calls the tool, and writes the answer with `jarvis_answers.py`.
3. The model does not get the results, so it cannot change a value, and no readings leave the laptop. The question does,
   if the model runs in the cloud.

The model must never get the `Hub`, the database, MQTT or a command. `find_command()` stays the only way to start an
action.

If a later version gives results to a model, two things need to be decided first. Alert messages can contain text from
a board (such as its name), so someone could try to give the model instructions with them. Leave out `message`. Also
decide which house data is allowed to leave the laptop.
