# Frontend (phone app)

The phone app that controls the house (React Native with Expo, TypeScript).

| Tab | What it does |
|---|---|
| Home | Open critical alerts, fire and gas, climate, soil and security, each with how old it is, and quick switches |
| Security | Arm and disarm, silence the alarm (if the server agrees that it is safe), the door, who is home |
| Plants | Soil moisture and how old it is, water now, grow light |
| Jarvis | Chat with Jarvis by typing (voice comes later) |
| Alerts | Every open critical alert, then other recent alerts, with "Got it" |

Also: a Settings screen (server address and token, kept in the phone's secure storage) and a
Lab result form for the molecular biology student.

The look is a plain placeholder. Everything reads its colours and spacing from `src/theme.ts`,
so the final design can replace it without touching the screens.

Layout: `src/app` has the screens, `src/lib` the server connection (`connection.tsx` keeps a
live WebSocket and reconnects by itself), `src/components` the shared pieces.

Readings become outdated by themselves, with the limit set on the server. `docs/HOUSE_TOOLS.md` explains this, and the
rules for silencing the alarm. **An alert that is gone, or a normal reading, never proves that the house is safe.**

See `docs/RUNNING.md` to start it.
