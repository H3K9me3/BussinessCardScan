"""連絡先（vCard）のQRコード生成。iPhone / Android のカメラで読むと「連絡先に追加」が出る。

QRコードは画面に表示するだけで、ファイル保存・送信はしない（個人情報を外に出さない）。
生成には segno（純Python・BSDライセンス・外部通信なし）を使う。
"""
from __future__ import annotations

import io

from .export import vcard_text
from .models import CardRecord


class QrTooLong(ValueError):
    pass


def vcard_qr_png(rec: CardRecord, scale: int = 8) -> bytes:
    """名刺1枚の vCard を QR コードの PNG（バイト列）にする。
    文字数が多い場合は誤り訂正レベルを下げて収める。それでも入らなければ QrTooLong。"""
    import segno
    text = vcard_text(rec, compact=True)
    last_err = None
    for level in ("m", "l"):
        try:
            qr = segno.make(text, error=level, micro=False, boost_error=False, encoding="utf-8")
            buf = io.BytesIO()
            qr.save(buf, kind="png", scale=scale, border=4)
            return buf.getvalue()
        except Exception as e:  # DataOverflowError など
            last_err = e
    raise QrTooLong(f"QRコードに収まりません: {last_err}")
