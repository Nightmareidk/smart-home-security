# Face recognition: enrolment, deletion and the face models

Tells the house **who is at the camera**: enrolled people by name (they show as Home in the app), everybody else as
unknown. It runs inside the one camera program (`ai/vision/main.py`); this folder has the face parts and the
enrolment tool. **It never opens the door**: opening by face is switched off (Stage 3.1).

Use the `ai\vision` environment for everything here (it has OpenCV). The models are downloaded by
`ai\vision\get_models.py`.

## Privacy

- **Only volunteers who have signed the written consent form** are enrolled. The form's reference is saved with them.
- Only numbers describing the face are saved (128 per photo), **not the photos**, in
  `%LOCALAPPDATA%\jarvis-data\face\people.json`: on this laptop, outside the project folder (which is in OneDrive) and
  outside Git. Nothing is uploaded.
- Anyone can withdraw at any time. Deleting takes effect within a second, even while the camera program runs.
- Earlier versions used `ai\face\data\people.json` (inside OneDrive). It is not used or moved; delete it yourself if
  it exists.

## Enrol a volunteer (they do it themselves, with the signed form in hand)

Close any program that uses the webcam first (including the camera program). In PowerShell:

```powershell
cd ai\face
..\vision\.venv\Scripts\python enrol.py add sara --consent-ref CF-2026-01 --source 0
```

It shows what will be saved, asks "Has sara signed consent form CF-2026-01? Type yes", then takes 6 photos, about one
a second. Look at the camera and turn the head a little between photos, in the light the door will have.
A photo is skipped if there is not exactly one face, the face is small (under 80 px: come closer), unclear or blurred.
At least 3 good photos of the same person are needed, or nothing is saved. A face already enrolled under another name
is refused. Photos instead of the webcam: `--images a.jpg b.jpg c.jpg`.

```powershell
..\vision\.venv\Scripts\python enrol.py list            # names, number of samples, consent form, date
..\vision\.venv\Scripts\python enrol.py delete sara     # withdraw: deleted at once, a stranger from then on
```

## Test recognition, then deletion

1. Start the camera program with a preview: `cd ..\vision` then `.venv\Scripts\python main.py --source 0 --show --dry-run`.
2. The volunteer stands in front of the camera: their box turns green with their name, and one event with their name is
   printed. Someone not enrolled: a red box and an event without a name.
3. In a second window: `..\vision\.venv\Scripts\python enrol.py delete sara` (from `ai\face`). Within a second the
   preview shows sara as unknown and an event without a name is printed. `enrol.py list` no longer shows her.
4. Write down what happened. Nothing here proves real-world accuracy: that is measured in the walk-in trials.

## Files

| File | What it does |
|---|---|
| `engine.py` | Finds faces (YuNet) and turns them into numbers (SFace), with OpenCV |
| `matcher.py` | Compares faces (tested) |
| `store.py` | The face file: consent reference, checks, never overwrites a damaged file, notices changes (tested) |
| `enrol.py` | Add, list and delete people (tested) |
| `main.py` | Replaced: points to the one camera program |
| `tests/` | `..\vision\.venv\Scripts\python -m pytest tests` |

## Honest limits

- A face system like this **can be fooled by a printed photo or a screen**. That is why it never opens the door.
- Poor light, hats, masks and strong angles lower the score: the person is then reported as unknown, never as
  someone else.
