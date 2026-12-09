"""Stage 2.5: which Whisper set-up hears this house's sentences best on this laptop. SYNTHETIC speech (Piper), never a
person: a small, focused comparison, not a measure of real accuracy.

    .venv\\Scripts\\python.exe tests\\asr_compare.py --out results.json

The 50 fixed sentences of tests/voice_checklist.json, said by Piper at normal speed, faster (length_scale 0.8) and with
room noise added (about 10 dB signal to noise), are transcribed by each set-up. Nothing is saved but the words. The
models are downloaded once into models/whisper (small.en: about 480 MB) if missing.
"""
import argparse
import ctypes
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from speech import MODELS, SAMPLE_RATE, Speaker, resample  # noqa: E402

PROMPT = ("Jarvis, turn on the fan, turn off the light, grow light, humidifier, heater, water the plants, lock the front "
          "door, temperature, humidity, air quality, soil moisture, alerts, yesterday, average, highest.")
SETUPS = [("base.en", None), ("base.en", PROMPT), ("small.en", None), ("small.en", PROMPT)]


def ram_mb() -> float:
    class C(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("f", ctypes.c_ulong), ("peak", ctypes.c_size_t), ("work", ctypes.c_size_t),
                    *[(f"x{i}", ctypes.c_size_t) for i in range(6)]]
    c = C()
    c.cb = ctypes.sizeof(C)
    k, p = ctypes.windll.kernel32, ctypes.windll.psapi
    k.GetCurrentProcess.restype = ctypes.c_void_p
    p.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(C), ctypes.c_ulong]
    p.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return round(c.work / 2**20, 1)


def words(text: str) -> list[str]:
    return "".join(ch for ch in text.lower() if ch.isalnum() or ch == " ").split()


def wer(said: str, heard: str) -> float:
    a, b = words(said), words(heard)
    d = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(b) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (a[i - 1] != b[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(b)] / max(len(a), 1)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    args = p.parse_args()
    lists = json.loads((HERE / "voice_checklist.json").read_text(encoding="utf-8"))
    sentences = [x["say"] for x in lists["r7_commands"]] + [x["say"] for x in lists["r4_unlock_attempts"]]
    from piper.config import SynthesisConfig

    speaker = Speaker()
    rng = np.random.default_rng(7)
    clips = []
    for s in sentences:
        for variant, cfg in (("normal", None), ("fast", SynthesisConfig(length_scale=0.8))):
            chunks = [c.audio_int16_array for c in speaker.voice.synthesize(s, syn_config=cfg)]
            audio = resample(np.concatenate(chunks), speaker.voice.config.sample_rate, SAMPLE_RATE)
            clips.append((s, variant, audio))
        clean = clips[-2][2].astype(np.float32)
        noise = rng.normal(0, np.sqrt(np.mean(clean ** 2) / 10), len(clean))  # about 10 dB SNR
        clips.append((s, "noisy", np.clip(clean + noise, -32768, 32767).astype(np.int16)))
    from faster_whisper import WhisperModel

    results = []
    for size, prompt in SETUPS:
        before = ram_mb()
        t = time.perf_counter()
        model = WhisperModel(size, device="cpu", compute_type="int8", download_root=str(MODELS / "whisper"))
        load = time.perf_counter() - t
        loaded = ram_mb()
        rows, times = [], []
        for said, variant, audio in clips:
            t = time.perf_counter()
            segments, _ = model.transcribe(audio.astype(np.float32) / 32768.0, language="en", beam_size=1, vad_filter=True,
                                           condition_on_previous_text=False, initial_prompt=prompt)
            heard = " ".join(s.text.strip() for s in segments).strip()
            times.append(time.perf_counter() - t)
            rows.append({"said": said, "variant": variant, "heard": heard, "exact": words(heard) == words(said), "wer": round(wer(said, heard), 3)})
        name = f"{size}{' + prompt' if prompt else ''}"
        results.append({
            "setup": name, "load_s": round(load, 1), "ram_added_mb": round(loaded - before), "clips": len(rows),
            "exact": sum(r["exact"] for r in rows), "wer": round(statistics.mean(r["wer"] for r in rows), 3),
            "by_variant": {v: sum(r["exact"] for r in rows if r["variant"] == v) for v in ("normal", "fast", "noisy")},
            "seconds_median": round(statistics.median(times), 2), "seconds_p95": round(sorted(times)[int(0.95 * len(times))], 2),
            "rows": rows,
        })
        print(json.dumps({k: v for k, v in results[-1].items() if k != "rows"}), flush=True)
        del model
    Path(args.out).write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
