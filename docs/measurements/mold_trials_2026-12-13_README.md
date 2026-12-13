# Mold-risk timing trials, 13 December 2026

Made with `simulator/hardware/mold_trials.py` on the simulated plant board, against the real server, broker and alert
rules, with the server's **mold hold time of 120 seconds** (`HOME_MOLD_HOLD_SECONDS=120`). These are simulations: no real
sensor or real mold was used.

## The completed measurement: run 2 (use these numbers)

Files: `mold_trials_2026-12-13_run2.json` (every value, each marked as measured, client or derived) and
`mold_trials_2026-12-13_run2.log`. Run from 14:17:50 to 14:50:54; 815 server requests, none refused.

| Experiment | Trials | Mold-risk alerts | Seconds after the 120 s hold | From the first damp and warm reading to the alert |
|---|---|---|---|---|
| A: humidity set through the control port | 5 | 5 of 5 | 0.894 to 1.069 (mean 0.980) | 120.894 to 121.069 s (mean 120.980) |
| B: humidifier switched on through the app API | 5 | 5 of 5 | 0.926 to 1.000 (mean 0.956) | 120.926 to 121.000 s (mean 120.956) |

In B, the time from the humidifier command to the alert was 144.369 to 145.829 s (mean 145.047), because the room and
the sensor take about 24 s to reach 70 %. The alert comes about one second after the hold, because the board sends a
reading about every 5.04 s and the alert can only be raised when a reading arrives.

## The interrupted run: run 1 (not a completed test)

File: `mold_trials_2026-12-13.json`. It was started at 13:45:00 with the same program and settings, and **never
finished**: the file has no finish time, and experiment B never started. Its experiment A summary covers only the 3
trials below (2 alerts, and readings missed in A3).

- Trials A1 and A2 finished, with alerts 0.836 and 0.891 s after the hold.
- Trial A3 started at 13:52:50; its first damp and warm reading came at 13:52:54, and it has no alert. The laptop's power source changed at 13:52:48, it went to sleep at
  13:53:04 and was asleep until 14:02:25 (`system_sleep_event_2026-12-13.txt`), so the trial could not continue.
- At 14:03:45 the laptop shut down unexpectedly (`system_unexpected_shutdown_2026-12-13.txt`).

These are kept so that nothing is left out. A3's missing alert is explained by the laptop sleeping, not by the system,
but the run as a whole is **not** a result: run 2 repeated the whole measurement from the start.

The two `.txt` files are entries copied from the Windows event log (System) of the test laptop.
