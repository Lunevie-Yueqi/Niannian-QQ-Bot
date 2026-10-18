"""年年分层长期记忆的规则与文本组织。"""
from __future__ import annotations

import re
from typing import Any, Mapping


_POLICIES = {
    "achievement": {"kind": "fact", "importance": 90, "days": None, "permanent": True},
    "wish": {"kind": "fact", "importance": 90, "days": None, "permanent": True},
    "past": {"kind": "fact", "importance": 85, "days": None, "permanent": True},
    "corruption": {"kind": "fact", "importance": 85, "days": None, "permanent": True},
    "gift": {"kind": "event", "importance": 70, "days": 30, "permanent": False},
    "rare_fish": {"kind": "event", "importance": 60, "days": 21, "permanent": False},
    "victory": {"kind": "event", "importance": 65, "days": 21, "permanent": False},
    "duel_win": {"kind": "event", "importance": 65, "days": 21, "permanent": False},
    "roulette_loss": {"kind": "event", "importance": 55, "days": 14, "permanent": False},
    "special_event": {"kind": "event", "importance": 75, "days": 30, "permanent": False},
    "market_confiscated": {"kind": "event", "importance": 55, "days": 14, "permanent": False},
    "market_npc_buy": {"kind": "event", "importance": 50, "days": 14, "permanent": False},
    "good_deed": {"kind": "event", "importance": 75, "days": 30, "permanent": False},
    "dream": {"kind": "event", "importance": 70, "days": 30, "permanent": False},
}


def memory_policy(memory_type: str) -> dict[str, Any]:
    return dict(_POLICIES.get(str(memory_type), {
        "kind": "event", "importance": 50, "days": 14, "permanent": False,
    }))


def _keywords(text: str) -> set[str]:
    value = str(text).lower()
    tokens = {
        token for token in re.findall(r"[a-z0-9_]{2,}", value)
        if len(token) >= 2
    }
    for sequence in re.findall(r"[\u4e00-\u9fff]+", value):
        for width in (2, 3):
            tokens.update(
                sequence[index:index + width]
                for index in range(max(0, len(sequence) - width + 1))
            )
    return tokens


def select_relevant_memories(
    records: list[Mapping[str, Any]], message: str, *, limit: int = 8,
) -> list[Mapping[str, Any]]:
    message_words = _keywords(message)
    scored = []
    for record in records:
        content = str(record.get("content", ""))
        overlap = len(message_words & _keywords(content))
        if overlap <= 0:
            continue
        importance = int(record.get("importance", 50) or 50)
        permanent = int(bool(record.get("permanent", False)))
        score = importance + overlap * 40 + permanent * 30
        scored.append((score, float(record.get("created_ts", 0) or 0), record))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [record for _, _, record in scored[:max(1, int(limit))]]


def render_memory_context(records: list[Mapping[str, Any]]) -> str:
    if not records:
        return ""
    labels = {"fact": "长期事实", "event": "事件记忆", "impression": "人物印象"}
    lines = ["【与这个人有关的分层记忆】"]
    for record in records:
        kind = str(record.get("memory_kind") or record.get("kind") or "event")
        label = labels.get(kind, kind)
        content = str(record.get("content", "")).strip()
        if content:
            lines.append(f"- [{label}] {content}")
    lines.append("只在当前话题相关时自然提起；不要把主观印象说成客观事实。")
    return "\n".join(lines)
