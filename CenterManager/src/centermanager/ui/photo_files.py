# -*- coding: utf-8 -*-
"""Photos are made smaller before they are attached: vouchers and student photos."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QImageReader

from centermanager.core.private_files import private_files

logger = logging.getLogger(__name__)

MAX_IMAGE_EDGE = 1600
JPEG_QUALITY = 80
_SHRINK_THRESHOLD_BYTES = 1024 * 1024


def shrink_large_photo(path: str) -> str:
    """Return a smaller copy of large photos; other files are returned as-is.

    Phone photos are typically 3-5 MB. Scaling to a 1600 px long edge at JPEG
    quality 80 keeps receipts legible at roughly 200-400 KB, which keeps the
    shared data repository small (QA-004). PDFs and small images are unchanged.
    """
    source = Path(path)
    if source.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        return str(source)
    try:
        reader = QImageReader(str(source))
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            return str(source)
        too_large = max(image.width(), image.height()) > MAX_IMAGE_EDGE
        if not too_large and source.stat().st_size <= _SHRINK_THRESHOLD_BYTES:
            return str(source)
        if too_large:
            image = image.scaled(
                MAX_IMAGE_EDGE, MAX_IMAGE_EDGE,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        keep_png = image.hasAlphaChannel()
        suffix = ".png" if keep_png else ".jpg"
        target = private_files().new_path(f"{source.stem}{suffix}")
        if keep_png:
            ok = image.save(str(target), "PNG")
        else:
            ok = image.convertToFormat(QImage.Format.Format_RGB32).save(str(target), "JPG", JPEG_QUALITY)
        if not ok or target.stat().st_size >= source.stat().st_size:
            return str(source)
        return str(target)
    except Exception:
        logger.exception("Shrinking a photo failed; using original file")
        return str(source)


__all__ = ["JPEG_QUALITY", "MAX_IMAGE_EDGE", "shrink_large_photo"]
