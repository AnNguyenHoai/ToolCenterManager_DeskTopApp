# -*- coding: utf-8 -*-
"""PDF generation using ReportLab."""
from threading import Lock
from xml.sax.saxutils import escape

# ReportLab keeps its fonts and styles in module globals, and server mode builds
# reports in the background, where two may run at the same time.
PDF_BUILD_LOCK = Lock()


def plain(text) -> str:
    """User text for a ``Paragraph``, which would read ``<`` and ``&`` as markup."""
    return escape(str(text))
