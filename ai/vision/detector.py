import os
from dataclasses import dataclass
from pathlib import Path

MODEL = Path(__file__).resolve().parent / "models" / "yolov8n.pt"


def keep_ultralytics_local(data: Path) -> None:
    """Before Ultralytics is imported: no downloads, no usage statistics sent, no packages installed by itself, and
    its settings file in jarvis-data instead of the user's roaming profile."""
    os.environ["YOLO_OFFLINE"] = "1"
    os.environ["YOLO_AUTOINSTALL"] = "False"
    os.environ.setdefault("YOLO_CONFIG_DIR", str(data / "camera" / "ultralytics"))


@dataclass
class Detection:
    label: str
    confidence: float
    box: tuple[int, int, int, int]  # left, top, right, bottom


class YoloDetector:
    """Finds people in a picture with YOLOv8n, on the CPU. Never downloads a model: a missing file stops the program."""

    def __init__(self, model_path: str | Path, labels: set[str], min_confidence: float, data: Path):
        path = Path(model_path)
        if not path.is_file():
            raise SystemExit(f"Missing model file: {path}. Run:  python ai\\vision\\get_models.py")
        keep_ultralytics_local(data)
        from ultralytics import YOLO  # imported here so the tests do not need the heavy package

        self.model = YOLO(str(path))
        self.names = self.model.names
        self.labels = {name.lower() for name in labels}
        self.classes = [i for i, n in self.names.items() if str(n).lower() in self.labels]
        self.min_confidence = min_confidence

    def warm_up(self) -> None:
        """One picture through the model before the camera opens: the first real picture is not slow."""
        import numpy as np

        self.detect(np.zeros((480, 640, 3), np.uint8))

    def detect(self, frame) -> list[Detection]:
        result = self.model(frame, verbose=False, conf=self.min_confidence, classes=self.classes)[0]
        found = []
        for box in result.boxes:
            name = str(self.names[int(box.cls[0])]).lower()
            if name in self.labels:
                left, top, right, bottom = (int(v) for v in box.xyxy[0].tolist())
                found.append(Detection(name, float(box.conf[0]), (left, top, right, bottom)))
        return found
