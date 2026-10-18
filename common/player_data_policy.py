"""生成兼容旧结构的玩家记录时使用的规则。"""
from __future__ import annotations

from collections.abc import Iterable


def preserve_and_extend_titles(
    existing: Iterable[str], reconstructed: Iterable[str]
) -> list[str]:
    """按原有顺序合并称号，保留已经获得的称号。历史重建只补齐数据；撤销称号必须由明确的玩法操作或迁移执行，读取玩家数据时不撤销。"""
    result: list[str] = []
    seen: set[str] = set()
    for title in (*existing, *reconstructed):
        if isinstance(title, str) and title and title not in seen:
            result.append(title)
            seen.add(title)
    return result
