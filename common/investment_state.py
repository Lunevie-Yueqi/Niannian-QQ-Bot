"""指令、迁移和测试共用的投资状态规则。"""
from __future__ import annotations

from common.local_settings import get_setting

from copy import deepcopy
from typing import Any


MAIN_GROUP_ID = get_setting("NIANNIAN_MAIN_GROUP_ID")
PHASE_PROJECTS = {1: "神社扩建", 2: "神殿拔擢"}
PHASE_TARGETS = {1: 20_000, 2: 200_000}
PHASE_ONE_BLESSING_NAMES = {
    "丰收的祭典", "渔获的恩泽", "繁荣的商路", "工匠的灵光",
    "胜利的预兆", "信用的加护", "神明的怜悯", "神启的宝运",
}
PHASE_TWO_BLESSING_NAMES = {
    "神龛的低语", "月光的恩泽", "星辰的指引", "潮汐的恩赐",
    "匠心的神运", "命运的启示", "猫神的财宝",
}

# 旧 JSON 曾使用错误编码解码，只修正已知的项目名称。
# 玩家自由文本不进行猜测性转码。
LEGACY_PROJECT_NAMES = {
    "ÉñÉçÀ©½¨": "神社扩建",
    "Éñµî°Îßª": "神殿拔擢",
}


def _blessing_names(group: dict[str, Any]) -> set[str]:
    return {
        value.get("name") for value in group.get("active_buffs", [])
        if isinstance(value, dict) and isinstance(value.get("name"), str)
    }


def normalize_group_investment(group: dict[str, Any], group_id: str) -> tuple[dict[str, Any], bool]:
    """规范化群投资状态并保留已有进度。"""
    result = deepcopy(group)
    changed = False
    investments = dict(result.get("investments") or {})
    for old_name, new_name in LEGACY_PROJECT_NAMES.items():
        if old_name in investments:
            old_value = investments.pop(old_name)
            if new_name not in investments:
                investments[new_name] = old_value
            changed = True
    result["investments"] = investments

    names = _blessing_names(result)
    stage = result.get("investment_stage")
    if stage not in (1, 2, 3):
        if names & PHASE_TWO_BLESSING_NAMES:
            stage = 3
        elif names & PHASE_ONE_BLESSING_NAMES:
            stage = 2
        elif MAIN_GROUP_ID and str(group_id) == MAIN_GROUP_ID:
            stage = 2
        else:
            stage = 1
        result["investment_stage"] = stage
        changed = True

    buffs = list(result.get("active_buffs") or [])
    if MAIN_GROUP_ID and str(group_id) == MAIN_GROUP_ID and not (names & PHASE_ONE_BLESSING_NAMES):
        buffs.append({"name": "神启的宝运", "type": "permanent_shrine_buff", "permanent": True, "stage": 1})
        result["active_buffs"] = buffs
        changed = True

    vote_stage = result.get("shrine_vote_stage")
    if vote_stage not in (1, 2):
        result["shrine_vote_stage"] = min(int(stage), 2)
        changed = True
    result.setdefault("shrine_buff_votes", {})
    result.setdefault("active_buffs", buffs)
    return result, changed


def current_phase(group: dict[str, Any]) -> int | None:
    stage = int(group.get("investment_stage", 1))
    return stage if stage in (1, 2) else None


def current_project(group: dict[str, Any]) -> str | None:
    phase = current_phase(group)
    return PHASE_PROJECTS.get(phase) if phase else None

