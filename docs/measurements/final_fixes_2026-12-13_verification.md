# Final fixes: verification, 13 December 2026

Three fixes, each with automated tests. The files below are the raw output of each run; only the project folder's and
the work folder's full paths were replaced with `<repo>` and `<work>`. **Everything here is automated tests and
simulations. No physical hardware, real alarm or real person was tested.**

1. **Door access log.** Each app unlock used to be saved twice (by the server when it sent the command, and again from the
   door board's report), and an unlock command that never reached the door was saved as a successful access. Now only
   the door board's report is saved: one row for each unlock it carried out. Fingerprint, keypad and failed attempts are
   saved as before. JARVIS's history answers count from the same log.
2. **S06: the alarm sounds by itself** (`backend/app/alarm.py`). Every critical alert from a live message sounds the door
   board's buzzer for up to 600 s (fire from the flame sensor, gas sensor or camera; an unknown person or failed door
   attempts while armed). A new mold-risk warning gives a 5 s beep when no alarm is or may be sounding. Stored or old
   readings and restarts never sound it. The rules for silencing it are unchanged. Not done, on purpose: unlocking the
   door in a fire, and switching the fan on for mold.
3. **R14: touch targets of at least 48 x 48.** The JARVIS "Stop speaking" button and example questions, the saved
   conversations and their buttons, the "Keep for" choices, the lab result choices and the text boxes. **Not changed:** the
   five on/off switches (40 x 20 px in a browser), because R14 is a Could requirement; check 38 lists them on every run.

| File | What | Result |
|---|---|---|
| `final_fixes_2026-12-13_pytest_backend.log` | `python -m pytest tests` in `backend/` | 3245 passed (30 new: `test_alarm_sound.py`, `test_door_access_log.py`) |
| `final_fixes_2026-12-13_pytest_ai_jarvis.log` | `ai/jarvis` tests | 21 passed |
| `final_fixes_2026-12-13_pytest_ai_vision.log` | `ai/vision` tests | 75 passed |
| `final_fixes_2026-12-13_pytest_ai_face.log` | `ai/face` tests (vision environment) | 37 passed |
| `final_fixes_2026-12-13_pytest_simulator.log` | `simulator/tests` (the real board code) | 52 passed |
| `final_fixes_2026-12-13_npm_test_frontend.log` | `npm test` in `frontend/` | 162 passed (2 new: `touch-targets.test.mjs`) |
| `final_fixes_2026-12-13_browser_regression.log` | `npm run test:browser` (its own servers, broker and temporary databases) | 192 passed, 0 failed (1 new: check 38) |
| `final_fixes_2026-12-13_e2e_separate_stack.log` | `simulator/hardware/e2e_check.py` against a separate broker, server and plant, door and camera simulations on other ports, with a new database and the mold hold of 120 s. Script: `final_fixes_2026-12-13_e2e_separate_stack.py` | 24 of 24 passed, and the access log shows each unlock once |
| `final_fixes_2026-12-13_r14_measured_before_fix.log` | Check 38 before the styles were changed | 38 controls under 48 px, by screen and width |

## How the tests changed

- `e2e_check.py`: three new steps. The fire alert sounds the door buzzer; while a critical alert is open, the app can
  neither cut the alarm short nor silence it and it keeps sounding; once the fire is out and the alerts are seen, it can
  be silenced and the buzzer stops. Its old last step ("the app cannot switch the buzzer on, and the buzzer stays
  silent") only passed because the fire alert of the same run was still open; the new steps test that refusal directly.
- Two backend tests and the browser checks S30 and S33 checked that a refused silence sends nothing, by expecting **no**
  buzzer command at all. A live danger now sounds the alarm by itself, so they check that the refused request adds no
  command: in the browser, no buzzer command other than the automatic 600 s alarm.
- `test_api.py`: an app unlock is in the access log after the door board reports it, not before.

## Notes

- The browser run before the S30/S33 change had 39 failures: S30, S33 and S60 for the reason above, and 36 more because
  S60 stopped without stopping the simulator, which went on sending its fire scenario to the checks after it.
- `backend/tests/test_safety_api.py` fails when run on its own (51 of 185 tests); this was already so before these
  changes. See `docs/RUNNING.md`.
- The running system was not changed: these runs used separate databases, brokers and ports. Its server runs the new
  code only after a restart.
