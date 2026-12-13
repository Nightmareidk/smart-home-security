# How JARVIS knows about the house

JARVIS answers questions about the house **right now**. This page explains where the facts come from, when JARVIS
trusts them, and how a language model uses the same facts. Since Stage 2.3.2 an optional local model, and since Stage
2.3.3 an optional cloud model, can choose one of these tools for a question the rules did not understand
(`docs/JARVIS_LLM.md`). Since Stage 2.3.4 the intelligence mode decides which of them may be asked. Neither ever gets
their results, and both get the same answer, word for word, for the same choice.

Since Stage 2.3.5 a model is also asked when the rules only matched loose keywords of two different things (a "weak"
match, such as "Is the lamp for the plants on?"), and JARVIS can ask back which of two things was meant. Each question
back is one of these tools with one focus (`llm.CLARIFY_OPTIONS`). The tools themselves did not change; the models'
descriptions of them now say what each one is **not**, where two are easily mixed up (air or soil, the grow light or the
plants, the siren or the alerts, the door lock or security). See `docs/JARVIS_LLM.md`, "Tool boundaries".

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
| `missing` | Never received. If a sensor is left out of a message, its last value just gets older |
| `invalid` | The newest value cannot be right. `value` is the last valid one, if there is one. It stays invalid until **that sensor** sends a valid live value |
| `unknown_time` | The broker had stored the message, so nobody knows how old it is |
| `restored` | Flame and gas only: a danger that was saved before the server restarted (see below). It is never current |
| `disconnected` | The server has lost the broker, or the board is offline. `problem` says which |

The limit is **60 seconds**. This is a first choice, and **the hardware team still has to confirm it**. All the sensors
have the same planned interval, so they have the same limit. Both can be changed in `backend/.env`:

```
HOME_READING_FRESH_SECONDS=60
HOME_READING_FRESH_SECONDS_BY_SOURCE={"soil": 600}
```

The sources are `environment`, `soil` and `fire`.

The limit is not how often a board sends readings. A board that sends one every 10 seconds can miss several before its
reading is outdated.

### Times and how old something is

There are two kinds of time, and they are used for different things:

| | The normal clock (wall clock) | The steady clock (monotonic) |
|---|---|---|
| What it is | The date and time on the computer | A counter that only moves forward while the server runs |
| Can someone change it? | Yes, and the computer can correct it by itself | No |
| Used for | Times that people read, and the times saved in the database | How long ago something happened, while the server runs |
| After a restart | Still means the same | Starts again, so it is never saved |

**The age of a reading is the larger of the two ages.** If the clock is moved back, the steady clock still knows the
real age, so an old reading cannot look new. If the clock is moved forward, or a laptop sleeps, a reading can look older
until the next one arrives, which is the safe direction. The same is used for how long a command has waited, and for
the saving interval of the history, so moving the clock back no longer stops the history from being saved. The app does
the same with the clocks on the phone, so a phone's clock cannot make a reading look newer either.

## Each climate sensor is separate

One message can have the temperature, humidity, air quality and air pressure, or only some of them. A board leaves out
a sensor that it cannot read (`docs/CONTRACT.md`), so this did not need a change to the contract. **Each one is checked,
timed and saved on its own**:

| The message | Temperature | Humidity |
|---|---|---|
| `{"temp_c": 24.1, "humidity": 52}` | New value and time | New value and time |
| `{"temp_c": 25.3}` or `{"temp_c": 25.3, "humidity": null}` | New value and time | Keeps its last value, which gets older |
| `{"temp_c": 25.3, "humidity": 900}` | New value and time | `invalid`, and keeps its last valid value and time |
| `{"humidity": 65}`, and no temperature has ever arrived | `missing`, never 0 | New value and time |
| A stored (retained) message | Only used if this sensor has sent nothing. Its time is unknown | The same |

- **An invalid sensor stays `invalid` until it sends a valid value.** If it is only left out of the next message, its
  older value does not look fresh again.
- The allowed values have not changed: -40 to 85 °C, 0 to 100% humidity, 0 to 100 air quality and 300 to 1100 hPa. A
  real 0 is a reading, except for air pressure.
- `env.ts` in the app's data is when **any** climate reading last arrived. Do not use it as the age of one sensor. Use
  `live.environment.readings`, which has the age of each one.

**What is saved:** only valid readings that arrived live in that message. A last known, missing, invalid or stored value
is never saved again. Temperature, humidity and air quality each have their own timer (one reading every 10 seconds at
most), so one never holds up another. Air pressure is not saved, as before. If the humidity stops, its Analytics chart
has a gap while the temperature chart continues, and the statistics only use saved readings. The database already had
one row for each reading, so its layout did not need to change.

## Mold risk

The limits have not changed: at least 70% humidity, and 20 to 30 °C, for 120 seconds (`HOME_MOLD_HOLD_SECONDS`).
`docs/ARCHITECTURE.md` calls them a draft, and 120 seconds is for demos. **The biology team still has to confirm them.**
The timer is in `backend/app/rules.py`. It uses the statuses from `HouseTools`, so a warning and an answer cannot
disagree about the air.

**Only time between real readings counts.** The time starts when both readings are known to be damp and warm. It goes up
to the older of the two newest readings, because after that only one of them has been measured again.

| What happens | The timer | A warning |
|---|---|---|
| New readings are damp and warm | Counts | Raised after 120 seconds, and only once |
| A reading becomes outdated, or its newest value is invalid | Starts again | Stays. The risk is `unknown` |
| The server loses the broker, or the sensor board goes offline | Starts again, and after the server reconnects it needs a new reading of both | Stays. The risk is `unknown` |
| Other messages arrive, or none do | Cannot continue it | Cannot raise or end one |
| Both readings are fresh, and the air is not damp and warm | Stops | Ends: "Humidity and temperature are back to safe levels." |
| The server restarts | Starts again | The saved alert stays open, but the server forgets that the risk was active |

- **Only a new reading can raise a warning.** The check every second can only stop the timer. The timer is also checked
  before each climate message, so a gap is noticed even if the computer was asleep.
- **Missing information is not good news.** It never ends a warning, and one good reading cannot show that both are
  good. Pressing **Got it** does not end a risk either.
- **After a gap, a warning that has not ended is not raised again.** The app and JARVIS say that the air is damp and
  warm, and that the time is being measured again. They do not say that it was damp during the gap.
- **The clock:** the length of time is measured with a clock that nobody can change. Changing the computer's clock can
  make the time start again, which can delay a warning. It can never cause one.
- `mold` has `status` (now, or `unknown`), `last_known`, `damp_and_warm`, `measured_seconds` and `needed_seconds`.
- JARVIS also says how many mold warnings are open, including ones from before a restart.
- This is about conditions that mold likes. **Only the lab test can show if there is mold.**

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
- **The app's switches show the last report.** Under a switch, the app says **Not confirmed** if its state is not
  `reported`, and **Command … sent · Not confirmed yet** while a command waits. The switch does not move until the board
  reports.

### Toggle

On and off do not need to know the current state. **Toggle does**, because it has to work out the opposite, so the server
never guesses. `Hub._opposite` decides it for the app, every direct request and JARVIS (JARVIS used to work it out
itself). It refuses, and sends nothing, if:

| The device | Why it cannot be toggled |
|---|---|
| Has never reported | Nothing is known |
| Was last reported by a stored message | It may be old, for example after the server restarted |
| Has not reported since the server reconnected to the broker | A change could have been missed |
| Is on a board that is offline, or the broker is lost | Nothing new can arrive |
| Sent an invalid report | Its state is not known |
| Has a command waiting for its report | Nobody knows if that command worked, so a second one could undo or repeat it |

The answer is 403 with the reason, and JARVIS suggests "turn on" or "turn off" instead. **Age alone never stops toggle**,
because devices only report changes. Toggling the buzzer is also checked by the alarm rules below. Messages are handled
on the same loop as commands, so nothing can arrive between the check and the command. If two toggles arrive at once,
the second one sees that the first is waiting, and is refused.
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
  danger. A message that leaves the sensor out, a stored message, an invalid value, a lost connection, a restart and
  pressing **Got it** do not end it. If both sensors showed danger, one that recovers does not end the other.
- **An invalid flame or gas reading stays invalid** until that sensor sends a valid live value, even if other messages
  leave it out. Before Stage 2.2.3, the older value looked fresh again, which could have allowed the alarm to be
  silenced.

### A danger survives a restart

When a flame or gas reading **starts or ends a danger**, the server saves it straight away in the existing `settings`
table, as `danger.flame` and `danger.gas`. It is not held back like the history, and nothing is saved while nothing
changes, so it adds very few writes. **No new table was needed.** Both sensors of one message are saved in **one
transaction**, so a crash cannot save one of them and lose the other.

```json
{"danger": true, "value": 85, "at": 1764680000.0}
```

After a restart, a saved danger is loaded before the server connects to the broker. Its status is `restored`: it is
shown as a last known danger, with its time, but it is **never** fresh, and silencing the alarm is refused. A stored
(retained) message from the broker cannot end it. A new live, valid reading of that sensor can, as before.

**If saving or loading fails** (a locked or damaged database, a full disk), the server writes an error to its log, keeps
the danger in memory, and refuses to silence the alarm with the reason `storage`. While saving fails, it tries again with
every new reading. It only trusts the saved state again once both sensors have sent a new live reading, and both were
saved. A saved value that is not in the right form counts as a failure, never as "no danger".
- `status` is `danger` (current), `last_known_danger` (not current), `unknown`, or `no_danger_detected`. The last one is
  only used when **both** sensors have a fresh reading with no danger.
- JARVIS says any danger first, then any open critical alert, whatever was asked about.
- **JARVIS never says that the house is safe.** If safety information is missing or old, it says which.
- This is a student project, not a certified fire or gas alarm.

## Sounding the alarm (S06)

The buzzer on the door board is the house alarm. `backend/app/alarm.py` decides when the server sounds it by itself:

- **Every critical alert** from a live message sounds it for up to 600 seconds (the board's own limit): a possible fire
  (flame sensor, gas sensor or camera), an unknown person while security is armed, and failed door attempts while armed.
  Each new critical alert sounds it again.
- A **new mold-risk warning** gives a 5-second beep, but only if nothing louder can be sounding (the buzzer reported on,
  a command not yet confirmed, an open critical alert, a fire or gas danger, or an alarm sounded in the last 600
  seconds): the board stops at the end of the last `on`, so a beep would cut the alarm short.
- A message that the broker had stored, a saved danger after a restart, and time passing never sound anything.
- Nothing else changes: an alert that does not reach the board is still saved and shown, and the rules below still
  decide when it may be silenced. The door is never unlocked and the fan is never switched on by an alarm.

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
| The saved fire and gas danger could be saved and loaded | `storage` |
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
- The temperature, humidity and air quality share one label while they are all live, with the age of the oldest one.
  Otherwise, a reading that is different gets its own label.
- If either reading is not current, Home says **Mold risk cannot be checked now**, or **Last known mold risk** if there
  was a warning. If it says neither, and there is no mold card, both readings are current and there is no warning.
- `GET /api/alerts/critical` has every open critical alert and the full count, in pages. The ordinary list only has the
  newest alerts, so an old critical alert might not be in it. When someone presses **Got it**, every open app is told.

## Alerts

- **Every** open alert is counted, by severity and type, even if it is too old to be in the app's list. Counting only
  reads. JARVIS never marks an alert as seen and never deletes one.
- **Dry soil:** only a new reading can raise an alert. Before, another plant's message could raise an alert from the
  old reading of a plant that had stopped reporting.
- **Fire:** only the values in the newest message can raise an alert. To be careful, a danger in a stored message also
  raises one if the server has no value from that sensor yet, for example after it restarts.
- **Mold:** only new readings of both the temperature and the humidity can raise or end a warning (see Mold risk above).
- **Boards:** if a board is offline, a new "board offline" alert can appear when the server restarts or reconnects.

## Known limits

- Most of these details are kept in memory and start again when the server restarts. Flame and gas dangers are saved
  (see above), and so are the alerts. A command that was waiting for its report is forgotten, but toggle stays refused
  until the device reports again.
- Only the start and the end of a danger are saved, with the value at that moment. If the gas level rises further, the
  saved value is the first dangerous one.
- No document says for certain which board has the buzzer. `docs/ARCHITECTURE.md` and `hardware/PINS.md` say the door
  board, and the rules for silencing use that. The simulator sends it from the plant board. **The hardware team needs
  to confirm this.**
- **Software cannot remove every race.** A danger that a sensor sees just after a silence command was checked and sent
  cannot stop that command. A board, the network or the broker can also lose a message. That is why a sent command is
  never called done.
- Starting the mold time again after a gap, instead of pausing it, is a first choice. **The biology team has to confirm
  it.** If readings are often missing for longer than the limit, or are often invalid, a real risk might never be
  measured for long enough to raise a warning.
- If the computer's clock is moved forward, or a laptop sleeps, readings look outdated until the next ones arrive. This
  can delay silencing the alarm or a mold warning by a few seconds, but it can never allow either too early.
- `get_connectivity_status` lists the temperature and the humidity, but not air quality, because a board does not have
  to send it.
- If a command asks for the state that a device already has, a real board might not report again. The command would
  then stay unconfirmed. **The hardware team needs to decide this** (the simulator always reports again).
- JARVIS still looks for words to work out what a question is about, so unusual wording can get the wrong answer. **A
  question can never start an action.**
- Only the simulator has been used for testing. No real boards have been tested.

## Using the tools with a language model

This is how Stages 2.3.2 (local), 2.3.3 (cloud) and 2.3.4 (the modes) do it (`backend/app/llm.py`, `docs/JARVIS_LLM.md`). `TOOLS` in `house_tools.py` lists every
tool and what it is for, and `llm.TOOL_FOCUS` must list exactly the same tools:

1. Give the model the question, and the names and descriptions in `TOOLS`. It chooses one of the tools.
2. **The server** checks that the name is in `TOOLS`, calls the tool, and writes the answer with `jarvis_answers.py`.
3. The model does not get the results, so it cannot change a value, and no readings leave the laptop. The question does,
   if the model runs in the cloud.

The model must never get the `Hub`, the database, MQTT or a command. `find_command()` stays the only way to start an
action.

If a later version gives results to a model, two things need to be decided first. Alert messages can contain text from
a board (such as its name), so someone could try to give the model instructions with them. Leave out `message`. Also
decide which house data is allowed to leave the laptop.

## History (Stage 2.3.6)

The tools above are about **now**. The saved history is read by `backend/app/history.py`, which has the same rules: it
only reads (a read-only connection with `query_only`, and only its own fixed SELECT statements), nothing missing is made
up, and a model only gives it fixed values, never SQL. It works in a worker thread with a time limit, so it never holds up
the house or an alarm. A danger now is always said before any answer about the past. Everything about it is in
`docs/JARVIS_HISTORY.md`.
