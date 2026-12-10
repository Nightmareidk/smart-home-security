"""Downloads the three camera models, once, from their official sources:

    yolov8n.pt                           people          github.com/ultralytics/assets (release v8.4.0, else v8.3.0)
    face_detection_yunet_2023mar.onnx    faces           github.com/opencv/opencv_zoo
    face_recognition_sface_2021dec.onnx  who it is       github.com/opencv/opencv_zoo

    python get_models.py

The camera program never downloads anything by itself: if a file is missing it says so and stops.
Prints each file's size and SHA-256, so you can check that nothing has changed it later.
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(1, str(HERE.parent / "face"))

from engine import DETECTOR, RECOGNISER  # noqa: E402  (the face models' places, ai/face/models)

YOLO = HERE / "models" / "yolov8n.pt"
ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models"
FILES = [
    (YOLO, [f"https://github.com/ultralytics/assets/releases/download/{tag}/yolov8n.pt" for tag in ("v8.4.0", "v8.3.0")], 5_000_000),
    (DETECTOR, [f"{ZOO}/face_detection_yunet/face_detection_yunet_2023mar.onnx"], 200_000),
    (RECOGNISER, [f"{ZOO}/face_recognition_sface/face_recognition_sface_2021dec.onnx"], 30_000_000),
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(target: Path, urls: list[str], min_bytes: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    for url in urls:
        try:
            print(f"{target.name}: downloading from {url}")
            urllib.request.urlretrieve(url, part)
        except OSError as e:
            print(f"  failed: {e}")
            continue
        if part.stat().st_size >= min_bytes:
            part.replace(target)
            return
        print(f"  too small ({part.stat().st_size} bytes): not the model")
    part.unlink(missing_ok=True)
    raise SystemExit(f"{target.name}: could not be downloaded. Nothing else was changed.")


def main() -> None:
    for target, urls, min_bytes in FILES:
        if target.exists() and target.stat().st_size >= min_bytes:
            print(f"{target.name}: already there")
        else:
            fetch(target, urls, min_bytes)
        print(f"  {target}  {target.stat().st_size:,} bytes  sha256 {sha256(target)}")


if __name__ == "__main__":
    main()
