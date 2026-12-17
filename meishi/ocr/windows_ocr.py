"""Windows標準OCR（Windows.Media.Ocr）エンジン。

- Windows 10/11 に標準搭載。完全オフライン、追加のOCRソフト不要。
- 日本語のOCRには「日本語」言語パック（OCR機能）が必要。日本語版Windowsなら通常は入っている。
  確認: PowerShell で  Get-WindowsCapability -Online | ? Name -like 'Language.OCR*'
- Python からは pywinrt（pip: winrt-Windows.Media.Ocr ほか）経由で呼ぶ。
  旧パッケージ winsdk にもフォールバックする。
- 信頼度（confidence）は返さないため None とする。

単体診断:  python -m meishi.ocr.windows_ocr <画像ファイル>
"""
from __future__ import annotations

import asyncio
import sys
import numpy as np
import cv2

from .base import OcrEngineBase, join_tokens, union_bbox
from ..models import OcrLine


def _winrt_modules():
    try:
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat
        from winrt.windows.storage.streams import DataWriter
    except ImportError:
        from winsdk.windows.media.ocr import OcrEngine  # type: ignore
        from winsdk.windows.globalization import Language  # type: ignore
        from winsdk.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat  # type: ignore
        from winsdk.windows.storage.streams import DataWriter  # type: ignore
    return OcrEngine, Language, SoftwareBitmap, BitmapPixelFormat, DataWriter


def _ensure_mta() -> None:
    """ワーカースレッドからWinRTを呼ぶためにスレッドを初期化する（既に初期化済みなら何もしない）。"""
    if sys.platform != "win32":
        return
    try:
        from winrt.runtime import init_apartment, MTA  # pywinrt 2.x 以降
        init_apartment(MTA)
        return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.combase.RoInitialize(1)  # RO_INIT_MULTITHREADED（既に初期化済みなら無害）
    except Exception:
        pass


class WindowsOcrEngine(OcrEngineBase):
    name = "windows"
    display_name = "Windows標準OCR（推奨・オフライン）"

    def __init__(self, lang: str = "ja"):
        self.lang = lang
        self._engine = None

    def available(self) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "Windows以外では使えません"
        try:
            self._get_engine()
            return True, ""
        except ImportError:
            return False, "pywinrt が未インストールです（requirements.txt を参照）"
        except Exception as e:  # 言語パック未導入など
            return False, str(e)

    def _get_engine(self):
        if self._engine is None:
            _ensure_mta()
            OcrEngine, Language, *_ = _winrt_modules()
            eng = OcrEngine.try_create_from_language(Language(self.lang))
            if eng is None:
                raise RuntimeError(
                    f"OCR言語 '{self.lang}' が使えません。Windowsの設定→時刻と言語→言語で"
                    "日本語を追加し、OCR機能をインストールしてください。")
            self._engine = eng
        return self._engine

    def recognize(self, img_bgr: np.ndarray) -> list[OcrLine]:
        _ensure_mta()
        OcrEngine, Language, SoftwareBitmap, BitmapPixelFormat, DataWriter = _winrt_modules()
        engine = self._get_engine()

        h, w = img_bgr.shape[:2]
        scale = 1.0
        maxdim = int(OcrEngine.max_image_dimension)
        if max(h, w) > maxdim:
            scale = maxdim / max(h, w)
            img_bgr = cv2.resize(img_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            h, w = img_bgr.shape[:2]
        rgba = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGBA)

        data = rgba.tobytes()
        try:
            # pywinrt 2.x 以降は bytes（バッファプロトコル）をそのまま渡せる
            bmp = SoftwareBitmap.create_copy_from_buffer(data, BitmapPixelFormat.RGBA8, w, h)
        except TypeError:  # 古いバインディング（winsdk）は IBuffer を要求する
            writer = DataWriter()
            try:
                writer.write_bytes(data)
            except TypeError:
                writer.write_bytes(list(data))
            bmp = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.RGBA8, w, h)

        async def _run():
            return await engine.recognize_async(bmp)

        result = asyncio.run(_run())
        lines: list[OcrLine] = []
        for line in result.lines:
            words = list(line.words)
            if not words:
                continue
            boxes = []
            for wd in words:
                r = wd.bounding_rect
                boxes.append((r.x / scale, r.y / scale, r.width / scale, r.height / scale))
            text = join_tokens([wd.text for wd in words], boxes)
            lines.append(OcrLine(text=text, bbox=union_bbox(boxes), confidence=None,
                                 engine=self.name))
        return lines


if __name__ == "__main__":  # 診断用
    from ..imaging import imread
    eng = WindowsOcrEngine()
    ok, why = eng.available()
    print("available:", ok, why)
    if ok and len(sys.argv) > 1:
        for l in eng.recognize(imread(sys.argv[1])):
            print(l.bbox, l.text)
