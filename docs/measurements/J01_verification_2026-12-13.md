# J01 verification, 13 December 2026

J01: the server refuses to unlock the door by face recognition (HTTP 403), as it already did for voice. JARVIS no
longer suggests the face as a way to open the door. The files below are the raw output of each run, saved unchanged.
They are automated tests and simulations. **No physical hardware and no real person was tested.**

| File | What | Result |
|---|---|---|
| `J01_backend_config_check_2026-12-13.log` | The running server's mold hold time, read from its process. It was checked before the end-to-end run; this log is the same check repeated at 20:52:57, after it | 120 s |
| `e2e_check_J01_2026-12-13.log` | `simulator/hardware/e2e_check.py --mold-hold 120` against the running server, broker, plant, door and camera simulators, 20:43:32 to 20:47:40 | 21 of 21 passed |
| `J01_live_door_checks_2026-12-13.log` | Refused face and voice unlocks on the running system, watched with a read-only MQTT listener on `home/door/command`; then app, keypad and fingerprint unlocks. Script: `J01_live_door_checks_2026-12-13.py` | 16 of 16 passed |
| `J01_browser_regression_2026-12-13.log` | `npm run test:browser` in `frontend/` (its own servers, broker and temporary databases) | 191 passed, 0 failed |
| `J01_pytest_backend_2026-12-13.log` | `python -m pytest tests` in `backend/` | 3215 passed, 1 warning |
| `J01_pytest_ai_jarvis_2026-12-13.log` | `python -m pytest tests` in `ai/jarvis/` | 21 passed, 1 warning |
| `J01_pytest_ai_vision_2026-12-13.log` | `python -m pytest tests` in `ai/vision/` | 75 passed |
| `J01_pytest_ai_face_2026-12-13.log` | `python -m pytest tests` in `ai/face/` (with the `ai/vision` environment) | 37 passed |
| `J01_pytest_simulator_2026-12-13.log` | `python -m pytest simulator/tests` | 52 passed |
| `J01_npm_test_frontend_2026-12-13.log` | `npm test` in `frontend/` | 160 passed, 0 failed |

The test suites were run again at 20:47:53 to 20:52:35, after the end-to-end run, so that their full output could be
saved. The first runs, earlier the same day, gave the same counts, but only the backend run's last lines were kept.

The two warnings are library deprecation notices (`starlette.testclient` and the `piper` package name). They are not
test failures.

## Changes made to the files before they were added to Git
- In 9 lines of the logs (pytest's `rootdir` lines, the two deprecation warnings and the two `cwd` lines), the
  project folder's full path on the test laptop was replaced with `<repo>`. Nothing else in any log was changed.
- `J01_live_door_checks_2026-12-13.py` had the test laptop's broker-login folder and `.env` file written in. They are
  now the options `--login` (default `%LOCALAPPDATA%\jarvis-data\mqtt`, the folder `backend/tools/secure_broker.py`
  makes) and `--env-file` (default this repository's `backend/.env`), the same files as in the run. The checks did not
  change.

## Notes
- Each app unlock is logged twice in the access log, about 10 ms apart. The server logs it when it sends the command,
  and the door board's own `app` access report is logged again. The code was the same before J01; not changed.
- The live checks and the end-to-end run added rows to the running system's database: access rows (app, keypad,
  fingerprint, failed PINs) and alerts (mold, dry plant, fire, failed attempts). The refused face and voice requests
  added nothing.
