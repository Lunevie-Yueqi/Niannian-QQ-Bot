"""藏品收藏家限时追回道具的规则。"""
from __future__ import annotations

import time
from typing import Any, Iterable, Mapping


COLLECTOR_RECOVERY_SECONDS = 30 * 60


def collector_recovery_cost(floor: int) -> dict[str, Any]:
    """按遭遇强度计算追逐费用，并限制费用上限。"""

    safe_floor = max(1, int(floor))
    return {
        "items": {"暗影晶体": min(5, 1 + safe_floor // 15)},
        "rift_fragments": min(1_500, 150 + safe_floor * 20),
    }


def active_collector_records(
    records: Iterable[Mapping[str, Any]], *, now: float | None = None
) -> list[dict[str, Any]]:
    current = time.time() if now is None else float(now)
    return [
        dict(record)
        for record in records
        if float(record.get("expires_at", 0)) > current
        and str(record.get("item_name", ""))
    ]


def append_collector_record(
    records: Iterable[Mapping[str, Any]],
    item_name: str,
    *,
    floor: int,
    now: float | None = None,
    theft_id: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    current = time.time() if now is None else float(now)
    active = active_collector_records(records, now=current)
    record = {
        "theft_id": str(theft_id or f"{time.time_ns()}"),
        "item_name": str(item_name),
        "stolen_at": current,
        "expires_at": current + COLLECTOR_RECOVERY_SECONDS,
        "floor": max(1, int(floor)),
        "cost": collector_recovery_cost(floor),
    }
    active.append(record)
    # 限制存活记录数量，避免异常旧数据无限增长。
    
    return active[-8:], record
