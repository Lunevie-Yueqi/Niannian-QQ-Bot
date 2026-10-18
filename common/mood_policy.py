"""年年重大情绪事件的强制心情规则。"""
from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any


def active_mood_lock(state: Mapping[str, Any], now: float | None = None) -> dict[str, Any] | None:
    current_time = time.time() if now is None else float(now)
    lock_until = float(state.get("mood_lock_until", 0.0) or 0.0)
    lock_value = str(state.get("mood_lock_value", "") or "")
    if lock_value and lock_until > current_time:
        return {
            "mood": lock_value,
            "until": lock_until,
            "reason": str(state.get("mood_lock_reason", "") or "重大生活事件"),
        }
    return None


def mood_change_allowed(
    state: Mapping[str, Any], requested_mood: str, now: float | None = None,
) -> bool:
    lock = active_mood_lock(state, now)
    return lock is None or str(requested_mood) == lock["mood"]

