"""OCRエンジンの登録と生成。"""
from __future__ import annotations

from .base import OcrEngineBase
from .windows_ocr import WindowsOcrEngine
from .tesseract_ocr import TesseractOcrEngine
from .paddle_ocr import PaddleOcrEngine
from .rapid_ocr import RapidOcrEngine

ENGINES: dict[str, type[OcrEngineBase]] = {
    "rapidocr": RapidOcrEngine,
    "windows": WindowsOcrEngine,
    "tesseract": TesseractOcrEngine,
    "paddle": PaddleOcrEngine,
}


def create_engine(name: str, cfg) -> OcrEngineBase | None:
    if not name or name == "none":
        return None
    if name == "tesseract":
        return TesseractOcrEngine(cmd=cfg.tesseract_cmd, lang=cfg.tesseract_lang)
    cls = ENGINES.get(name)
    if cls is None:
        raise ValueError(f"未知のOCRエンジン: {name}")
    return cls()


def engine_choices() -> list[tuple[str, str]]:
    return [(k, v.display_name) for k, v in ENGINES.items()]
