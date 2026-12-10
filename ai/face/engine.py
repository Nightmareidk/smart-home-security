from pathlib import Path

import numpy as np

MODELS = Path(__file__).resolve().parent / "models"
DETECTOR = MODELS / "face_detection_yunet_2023mar.onnx"
RECOGNISER = MODELS / "face_recognition_sface_2021dec.onnx"


def missing_models() -> list[str]:
    return [p.name for p in (DETECTOR, RECOGNISER) if not p.is_file()]


class FaceEngine:
    """Finds faces in a picture (YuNet) and turns each into 128 numbers (SFace). Both run inside OpenCV, on the CPU."""

    def __init__(self, min_score: float = 0.85):
        import cv2

        if missing := missing_models():
            raise SystemExit(f"Missing face model file(s): {', '.join(missing)}. Run:  python ai\\vision\\get_models.py")
        self.cv2 = cv2
        self.detector = cv2.FaceDetectorYN.create(str(DETECTOR), "", (320, 320), min_score, 0.3, 5000)
        self.recogniser = cv2.FaceRecognizerSF.create(str(RECOGNISER), "")

    def detect(self, frame) -> np.ndarray:
        """Returns one row per face: x, y, width, height, 10 landmark numbers, score."""
        h, w = frame.shape[:2]
        self.detector.setInputSize((w, h))
        _, faces = self.detector.detect(frame)
        return faces if faces is not None else np.empty((0, 15), dtype=np.float32)

    def embed(self, frame, face_row) -> np.ndarray:
        return self.recogniser.feature(self.recogniser.alignCrop(frame, face_row)).ravel()

    def warm_up(self) -> None:
        """Both models once before the camera opens: the first real picture is not slow."""
        self.detect(np.zeros((480, 640, 3), np.uint8))
        self.recogniser.feature(np.zeros((112, 112, 3), np.uint8))

    def sharpness(self, frame, face_row) -> float:
        """How sharp the aligned face is (variance of the Laplacian). A blurred photo scores low."""
        crop = self.recogniser.alignCrop(frame, face_row)
        return float(self.cv2.Laplacian(self.cv2.cvtColor(crop, self.cv2.COLOR_BGR2GRAY), self.cv2.CV_64F).var())
