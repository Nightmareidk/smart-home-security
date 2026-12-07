# Frontend tests

These use only Node's built-in tools, so there is nothing extra to install. You need **Node 22.6 or newer**
(the app itself needs Node 20).

Run them in `frontend/`, **one at a time**. Each event loop, server and browser uses some of the computer's
temporary network ports, so do not run many copies at once.

## Calculations and sentences (about a second)

```powershell
npm test
```

`chart.test.mjs` tests `src/lib/chart.ts` and the date and time text in `src/lib/format.ts`: where points go, gaps,
single points, real zeros, flat lines, partial buckets, both value scales, and time labels in several time zones
(including when the clocks change).

`inspect.test.mjs` tests choosing a time on a chart, moving earlier and later, gaps, and the simpler Overview charts.
`freshness.test.mjs` tests how old readings are and what the app says about them, including danger that is old and an
older server. `reliability.test.mjs` tests the label of a danger saved before a restart, and the hints under switches.
`climate.test.mjs` tests the labels of separate climate readings, and what the app says about mold when
readings are missing. `alerts.test.mjs` tests the alert lists: pages, live changes during a slow request, and failures.
`summaries.test.mjs` tests the sentences on the Overview cards, including that they never make claims the readings
cannot prove. `ts-imports.mjs` is not a test: it lets Node load the app's plain TypeScript files.

## The real app in a browser (about 10 minutes, or longer if the computer is low on memory)

Set up the backend first (see `docs/RUNNING.md`). You also need Chrome or Edge. If neither is found, set
`CHROME_PATH` to the browser's full path. It has only been run on Windows so far.

```powershell
npm run test:browser
```

`browser/analytics.mjs` runs the checks. `browser/overview.mjs` has the ones for Overview mode and for choosing a time
on a chart, and `browser/harness.mjs` starts what they need. Every chart point, sentence and chosen time is compared
with the server's answer without using the app's own calculations. Touch is only a browser's version of touch. The checks also cover old answers,
errors, navigation, the other screens and whether the Android code builds. **They do not run the app on a phone.**

`browser/safety.mjs` has the checks whose names start with `S`: how old readings are, critical alerts, and silencing
the alarm. They stop the simulator, and use pretend boards (`browser/boards.py`) that send exactly what each check
needs and record every command. **They do not test a real alarm.**

`browser/mqtt.mjs` has the checks whose names start with `M`: MQTT logins, topic rules, a server with the wrong
password, and that no password reaches the app, the API or the logs. The whole browser test uses Mosquitto with
passwords, topic rules and TLS, made for that run by `backend/tools/secure_broker.py`, so **Mosquitto must be
installed**. `browser/probe.py` is one MQTT client that the checks use.

`browser/llm.mjs` has the checks whose names start with `L`: JARVIS's optional local language model. The model is a
pretend Ollama (`browser/fake_ollama.py`) with fixed answers, so **they do not need Ollama or a GPU and do not test the
real model's accuracy** (that is `backend/tools/llm_eval.py`). They check the status line, that the answer is the real
reading, that action requests are never done, that a slow model holds up nothing, and that JARVIS works without it.

`browser/cloud.mjs` has the checks whose names start with `G`: the same for the cloud model (Groq). The cloud is a
pretend Groq on 127.0.0.1 (`browser/fake_groq.py`) with a fake key, reached through `browser/cloud_app.py`, which starts
the real server with Groq's address replaced. **They never contact the real Groq, need no key and use no free quota.**
They also check that nothing is sent without permission, that only the question is sent, and the usage limit message.

`browser/modes.mjs` has the checks whose names start with `I`: the intelligence modes (Stage 2.3.4). Both models are
pretend (the same `fake_ollama.py` and `fake_groq.py`). They change the mode in Settings without a restart, and check
the privacy text, automatic mode (local first, the cloud only after a local problem and only with permission), rules
only, that earlier answers keep their labels, that both models give the same words, that the cloud's limit is kept
across mode changes, the token and the allowed modes, a refused change, a fire alarm during a slow answer, recovery
of the local model, and the layout at 320 to 1280 pixels.

`browser/nlu.mjs` has the checks whose names start with `N`: how JARVIS understands a sentence (Stage 2.3.5), with
the same pretend models. Clear questions stay with the rules; weak keyword matches go to the selected model (local,
cloud or automatic), or get a question back in rules-only mode; air humidity and soil moisture, and the plant lamp and
the plants, are told apart; secrets, orders that are not exact commands, stories and questions about the past are
refused before any model, with nothing sent to the pretend cloud; a question back shows buttons that only fill the
message box; both models give the same words; a fire alarm during a slow answer; exact commands still work; and the
question back fits 320 to 1280 pixels. To run only these: `$env:ONLY = '^N'`.

`browser/reliability.mjs` has the checks whose names start with `R`: invalid flame, gas and soil readings, dangers
that survive a restart of the server, and toggle. `R60` uses the real simulator. **They do not test a real alarm.**

`browser/climate.mjs` has the checks whose names start with `C`: each climate sensor on its own, a gap in the saved
history, and the mold timer. It uses the same pretend boards, with much shorter times, and then the real simulator.
**They do not test real sensors or real mold.** One check takes 1 to 2 minutes, because it waits for a whole minute
without a humidity reading.

Check 96 compares the height of two pages. A sentence with two dates can need one more line, so the height used to depend
on the time of day. It now always uses the minute and time zone in which the first design was measured.

It is kept away from your own setup:

- It uses ports 18000 to 18002, 18090, 18883 and 19222. If one is busy, it stops without closing anything.
- It never uses port 8081, because another Expo project may be there. It checks the page title before testing.
- It makes new databases with fake data in a temporary folder, and deletes them afterwards. It will not run if that
  folder is in OneDrive. It never opens `backend/data/home.db`.
- It uses a random token and a temporary browser profile.

Expo may update the ignored files in `frontend/.expo`, such as its list of screens.

Options are environment variables. In PowerShell, remove them afterwards with `Remove-Item Env:ONLY` (and so on):

| Variable | Example | What it does |
|---|---|---|
| `ONLY` | `$env:ONLY = '^4'` | Runs only the checks whose names match. `^4` is the Detailed chart checks, `^7` is Overview, `^8` is choosing a time, `^S` is safety, `^C` is climate and mold, `^R` is Stage 2.2.3, `^M` is MQTT security, `^L` is the local language model, `^G` the cloud one, and `^I` the intelligence modes |
| `REPEAT` | `$env:REPEAT = '10'` | Repeats each check, to find ones that only fail sometimes |
| `SHOTS` | `$env:SHOTS = "$env:TEMP\jarvis-shots"` | Saves screenshots in this folder |
