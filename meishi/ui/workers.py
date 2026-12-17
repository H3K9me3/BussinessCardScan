"""時間のかかる処理（OCR・辞書構築）をUIを止めずに実行するスレッド。"""
from __future__ import annotations

import logging
import traceback

import numpy as np
from PySide6.QtCore import QThread, Signal

from ..imaging import warp_quad
from ..pipeline import trim_border

log = logging.getLogger(__name__)


class OcrJob:
    def __init__(self, page: np.ndarray, quads: list[np.ndarray], source_file: str, page_no: int):
        self.page, self.quads, self.source_file, self.page_no = page, quads, source_file, page_no


class OcrWorker(QThread):
    progress = Signal(int, int, str)     # 完了数, 総数, メッセージ
    finished_ok = Signal(list)           # 登録したレコードIDのリスト
    failed = Signal(str)

    def __init__(self, pipeline, jobs: list[OcrJob]):
        super().__init__()
        self.pipeline = pipeline
        self.jobs = jobs
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        ids = []
        total = sum(len(j.quads) for j in self.jobs)
        done = 0
        try:
            for job in self.jobs:
                for q in job.quads:
                    if self._stop:
                        self.finished_ok.emit(ids)
                        return
                    self.progress.emit(done, total, f"{job.source_file} p{job.page_no + 1} の {done + 1}/{total} 枚目をOCR中…")
                    card = trim_border(warp_quad(job.page, q))
                    rec = self.pipeline.process_card(card, job.source_file, job.page_no)
                    ids.append(rec.id)
                    done += 1
            self.progress.emit(total, total, "完了")
            self.finished_ok.emit(ids)
        except Exception as e:
            log.error("OCR failed: %s", traceback.format_exc())
            self.failed.emit(f"{type(e).__name__}: {e}")


class FuncWorker(QThread):
    """任意の関数を別スレッドで実行する（辞書構築など）。関数は progress(str) を受け取れる。"""
    message = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, func, *args, **kwargs):
        super().__init__()
        self.func, self.args, self.kwargs = func, args, kwargs

    def run(self):
        try:
            res = self.func(*self.args, progress=self.message.emit, **self.kwargs)
            self.done.emit(res)
        except Exception as e:
            log.error("worker failed: %s", traceback.format_exc())
            self.failed.emit(f"{type(e).__name__}: {e}")
