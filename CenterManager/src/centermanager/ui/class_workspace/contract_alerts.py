# -*- coding: utf-8 -*-
"""The notice about contracts that end soon or have ended (BUG-042)."""
from __future__ import annotations

from typing import Optional


def alert_text(counts: Optional[dict]) -> str:
    """One line for the counts of ``ClassService.get_contract_alerts``; empty for none."""
    if not counts:
        return ""
    parts = []
    if counts["ended"]:
        parts.append(f"{counts['ended']} em đã hết hợp đồng")
    if counts["ending"]:
        parts.append(f"{counts['ending']} em sắp hết hợp đồng")
    return " · ".join(parts)


__all__ = ["alert_text"]
