"""AI 调用与测试共用的独立判定规则。"""
from __future__ import annotations


_EXTERNAL_FACT_TERMS = (
    "新闻", "热搜", "天气", "现在几点", "最新", "当前价格", "汇率",
    "网络梗", "是什么梗", "什么意思", "是谁", "发生了什么",
)
_GAME_MECHANIC_TERMS = (
    "概率", "爆率", "掉率", "机制", "数值", "价格", "收购",
    "buff", "叠加", "冷却", "保底", "奖励", "扣款", "怎么算",
)


def should_preload_web_search(message: str) -> bool:
    """判断用户当前消息是否需要外部资料核实。"""
    normalized = str(message or "").strip().lower()
    if len(normalized) < 2:
        return False
    return any(term in normalized for term in _EXTERNAL_FACT_TERMS)


def needs_verified_lookup(message: str) -> bool:
    """判断问题是否需要联网事实或本地游戏代码检索。"""
    normalized = str(message or "").strip().lower()
    return any(term in normalized for term in _EXTERNAL_FACT_TERMS + _GAME_MECHANIC_TERMS)
