"""OCR for scanned pages. PaddleOCR is optional and imported only when first needed."""

import logging
import math
import os
import statistics
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.extraction.errors import OcrUnavailableError
from app.extraction.layout import Segment

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OcrBox:
    text: str
    # Corners clockwise from top left, in image pixels.
    polygon: tuple[tuple[float, float], ...]
    confidence: float | None


class OcrEngine(Protocol):
    def read(self, rgb: bytes, width: int, height: int) -> list[OcrBox]: ...


def boxes_to_segments(boxes: list[OcrBox], scale: float) -> list[Segment]:
    """Convert to page coordinates, straightening a slightly rotated scan first."""
    angles = []
    for box in boxes:
        (x0, y0), (x1, y1) = box.polygon[0], box.polygon[1]
        height = math.dist(box.polygon[0], box.polygon[3])
        if math.dist((x0, y0), (x1, y1)) > 4 * height:  # Long boxes give reliable angles.
            angles.append(math.atan2(y1 - y0, x1 - x0))
    angle = statistics.median(angles) if angles else 0.0
    cos, sin = math.cos(-angle), math.sin(-angle)

    segments = []
    for box in boxes:
        points = [(x * cos - y * sin, x * sin + y * cos) for x, y in box.polygon]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        text = box.text.strip()
        if text:
            segments.append(
                Segment(
                    text,
                    min(xs) * scale,
                    min(ys) * scale,
                    max(xs) * scale,
                    max(ys) * scale,
                    box.confidence,
                )
            )
    return segments


class PaddleOcrEngine:
    """Loads the models once. Calls are serialised because Paddle is not thread safe."""

    def __init__(
        self, detection_model: str, recognition_model: str, cache_dir: Path, max_side: int
    ) -> None:
        self._detection_model = detection_model
        self._recognition_model = recognition_model
        self._cache_dir = cache_dir
        # Larger pages are shrunk to this size to find text, which is much faster on a CPU.
        self._max_side = max_side
        self._engine = None
        self._lock = threading.Lock()

    def _load(self):
        if self._engine is None:
            os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(self._cache_dir))
            try:
                from paddleocr import PaddleOCR
            except ImportError as error:
                raise OcrUnavailableError(
                    "This file is scanned and OCR is not installed. "
                    "Install backend/requirements-ocr.txt."
                ) from error
            logger.info("Loading OCR models (the first run downloads them)")
            try:
                self._engine = PaddleOCR(
                    text_detection_model_name=self._detection_model,
                    text_recognition_model_name=self._recognition_model,
                    use_doc_orientation_classify=False,
                    use_doc_unwarping=False,
                    use_textline_orientation=False,
                    text_det_limit_side_len=self._max_side,
                    text_det_limit_type="max",
                    # oneDNN fails on some CPU builds of PaddlePaddle 3.x.
                    enable_mkldnn=False,
                )
            except Exception as error:
                logger.exception("OCR could not start")
                raise OcrUnavailableError("OCR could not start. See the server log.") from error
        return self._engine

    def read(self, rgb: bytes, width: int, height: int) -> list[OcrBox]:
        with self._lock:
            engine = self._load()
            import numpy

            image = numpy.frombuffer(rgb, dtype=numpy.uint8).reshape(height, width, 3)
            results = engine.predict(image[:, :, ::-1].copy())  # Paddle expects BGR.
        boxes = []
        for page in results:
            for text, score, polygon in zip(
                page["rec_texts"], page["rec_scores"], page["rec_polys"], strict=True
            ):
                points = tuple((float(x), float(y)) for x, y in polygon)
                boxes.append(OcrBox(text, points, round(float(score), 4)))
        return boxes
