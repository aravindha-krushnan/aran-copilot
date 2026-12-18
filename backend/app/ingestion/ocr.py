"""Local OCR for image and scanned-PDF sources, backed by RapidOCR (ONNX, no system binary)."""

from functools import lru_cache

import numpy as np
from PIL import Image
from rapidocr_onnxruntime import RapidOCR


@lru_cache(maxsize=1)
def _engine() -> RapidOCR:
    """Create the OCR engine once; model loading is the expensive part."""
    return RapidOCR()


def ocr_image(image: Image.Image) -> str:
    """Return the text recognised in a PIL image, one detected line per output line."""
    rgb = np.asarray(image.convert("RGB"))
    result, _elapse = _engine()(rgb)
    if not result:
        return ""
    return "\n".join(text for _box, text, _score in result).strip()
