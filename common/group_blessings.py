"""群投资永久祝福的统一效果定义。"""
from __future__ import annotations

import time
from typing import Any


BLESSING_EFFECTS: dict[str, dict[str, Any]] = {
    "丰收的祭典": {"signin_min": 10, "signin_max": 30},
    "渔获的恩泽": {"fishing_trash_weight_multiplier": 0.30},
    "繁荣的商路": {"transfer_tax_rate": 0.01},
    "工匠的灵光": {"craft_fee_multiplier": 0.50},
    "胜利的预兆": {"cat_race_loss_refund_rate": 0.25},
    "信用的加护": {"loan_interest_multiplier": 0.70},
    "神明的怜悯": {"plead_success_bonus": 0.15},
    "神启的宝运": {"gacha_high_rarity_weight_multiplier": 1.50},
    "神龛的低语": {"work_cooldown_multiplier": 0.80, "home_income_multiplier": 1.20},
    "月光的恩泽": {"plant_mutation_bonus": 0.20, "plant_growth_multiplier": 0.80},
    "星辰的指引": {"adventure_daily_bonus": 1, "adventure_rare_bonus": 0.10},
    "潮汐的恩赐": {"fishing_stamina_cost": 5, "fishing_restore_multiplier": 1.50, "fishing_daily_bonus": 5},
    "匠心的神运": {"craft_success_bonus": 0.20, "cooking_success_bonus": 0.20, "recipe_fee_multiplier": 0.50},
    "命运的启示": {"gacha_ten_pull_pity_limit": 5},
    "猫神的财宝": {"basic_income_multiplier": 1.20},
}


def active_blessing_names(group: dict[str, Any] | None) -> set[str]:
    if not group:
        return set()
    return {
        value.get("name") for value in group.get("active_buffs", [])
        if isinstance(value, dict)
        and value.get("type") == "permanent_shrine_buff"
        and isinstance(value.get("name"), str)
    }


def effect_value(group: dict[str, Any] | None, effect: str, default: Any = None) -> Any:
    permanent_value = None
    for name in active_blessing_names(group):
        values = BLESSING_EFFECTS.get(name, {})
        if effect in values:
            permanent_value = values[effect]
            break

    timed_values = []
    now = time.time()
    for buff in (group or {}).get("active_buffs", []):
        if (
            isinstance(buff, dict)
            and float(buff.get("expires_at", 0) or 0) > now
            and isinstance(buff.get("effects"), dict)
            and effect in buff["effects"]
        ):
            timed_values.append(buff["effects"][effect])

    values = (
        ([permanent_value] if permanent_value is not None else [])
        + timed_values
    )
    if not values:
        return default
    if all(isinstance(value, (int, float)) for value in values):
        if str(effect).endswith("_multiplier"):
            result = 1.0
            for value in values:
                result *= float(value)
            return result
        return sum(values)
    return values[-1]


def keep_group_buff(buff: dict[str, Any], now: float) -> bool:
    """永久祝福不失效；限时增益需要尚未到期。"""
    return bool(buff.get("permanent") or buff.get("type") == "permanent_shrine_buff" or buff.get("expires_at", 0) > now)
