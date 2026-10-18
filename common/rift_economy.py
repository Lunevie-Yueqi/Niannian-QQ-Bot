"""裂隙插件共用的流程与数值规则。不依赖 NoneBot，可在不启动机器人、不访问玩家存档的情况下测试。"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any


RIFT_STOCK_TARGETS = {
    "虚空残渣": 250,
    "混沌之核": 150,
    "破碎的梦境碎片": 50,
}


def should_trader_restock(item_name: str, market_supply: int) -> bool:
    """库存过剩时，阻止商人继续投放该物品。"""
    target = RIFT_STOCK_TARGETS.get(str(item_name))
    return target is None or max(0, int(market_supply)) < target


def plan_exploration_event(
    floor: int,
    current_max_floor: int,
    floor_data: dict[str, Any],
    *,
    roll: float,
    choose: Callable[[Sequence[str]], str],
    random_event_allowed: bool = True,
) -> tuple[str, str | None]:
    """在扣除体力前确定探索事件。配置了首领的楼层需要击败首领才能首次通关；已通关剧情楼层可使用 repeat_monsters。怪物池为空时改为战利品事件，避免扣除体力后报错。"""
    boss_id = floor_data.get("boss")
    if boss_id and int(floor) > int(current_max_floor):
        return "boss", str(boss_id)

    if float(roll) < 0.70:
        monsters = list(floor_data.get("monsters") or floor_data.get("repeat_monsters") or [])
        if not monsters:
            return "loot", None
        return "monster", str(choose(monsters))
    if float(roll) < 0.85:
        return "loot", None
    if random_event_allowed:
        return "random_event", None

    # 每位玩家每天至多遭遇一次叙事事件。当天已经触发过时，不浪费
    # 本次探索，也不让高频对话拖慢节奏，而是回落到本层怪物池。
    monsters = list(floor_data.get("monsters") or floor_data.get("repeat_monsters") or [])
    if monsters:
        return "monster", str(choose(monsters))
    return "loot", None


def calculate_acquisition_price(price_range: tuple[int, int], market_supply: int) -> int:
    """按稀缺程度报价并保留配置锚点。配置上限对应首次发现或稀缺状态，库存增加后逐步折价，不在固定库存阈值处突变。"""
    low, high = sorted((max(1, int(price_range[0])), max(1, int(price_range[1]))))
    supply = max(0, int(market_supply))
    if supply <= 1:
        factor = 1.0
    elif supply <= 3:
        factor = 1.0 - (supply - 1) * 0.05
    elif supply <= 10:
        factor = 0.90 - (supply - 3) / 7 * 0.20
    elif supply <= 30:
        factor = 0.70 - (supply - 10) / 20 * 0.20
    elif supply <= 100:
        factor = 0.50 - (supply - 30) / 70 * 0.25
    elif supply <= 300:
        factor = 0.25 - (supply - 100) / 200 * 0.15
    else:
        factor = max(0.04, 0.10 - min(1.0, (supply - 300) / 300) * 0.06)
    # low 是价格锚点，不是最低价；严重过剩的物品允许低于该值。
    
    return max(1, min(high, int(round(high * factor))))


def acquisition_effective_supply(
    market_supply: int,
    recent_flow: dict[str, Any] | None,
    *,
    recent_acquisitions: dict[str, Any] | None = None,
    forecast_days: int = 7,
) -> int:
    """将近期产出和商人库存压力计入供给。玩家出售给商人属于转移，不算消耗：一份补回玩家持有量减少的部分，另一份反映商人库存压力，因此孤立的一次出售不能抬高下一次报价。"""
    supply = max(0, int(market_supply))
    flow = dict(recent_flow or {})
    acquisitions = dict(recent_acquisitions or {})
    try:
        acquired = max(0, int(acquisitions.get("acquired", 0) or 0))
    except (TypeError, ValueError):
        acquired = 0
    try:
        net_per_day = float(flow.get("net_per_day", 0.0) or 0.0)
    except (TypeError, ValueError):
        net_per_day = 0.0
    try:
        acquired_per_day = max(
            0.0, float(acquisitions.get("acquired_per_day", 0.0) or 0.0)
        )
    except (TypeError, ValueError):
        acquired_per_day = 0.0

    # 通用物品流把卖给商人记作“消耗”。先加回这部分速度，避免它抵消真实产出；
    # 随后再单独叠加收购饱和度，保证玩家越卖，后续报价压力越大。
    adjusted_net_per_day = net_per_day + acquired_per_day
    projected_surplus = math.ceil(
        max(0.0, adjusted_net_per_day) * max(0, int(forecast_days))
    )
    return supply + acquired * 2 + projected_surplus


def acquisition_stock_bounds(
    unit_price: int,
    market_supply: int,
    recent_flow: dict[str, Any] | None,
) -> tuple[int, int]:
    """根据价值、库存和近期盈余生成每周收购单。高价物品通常收购一至两件；低价材料不超过全服持有量，且通常不超过库存的十分之一，除非一周净产出更大。"""
    price = max(1, int(unit_price))
    supply = max(0, int(market_supply))
    if supply <= 0:
        return 0, 0

    flow = dict(recent_flow or {})
    try:
        weekly_surplus = math.ceil(
            max(0.0, float(flow.get("net_per_day", 0.0) or 0.0)) * 7
        )
    except (TypeError, ValueError):
        weekly_surplus = 0

    if price >= 15_000:
        base_low, hard_cap, drain_share = 1, 1, 0.01
    elif price >= 5_000:
        base_low, hard_cap, drain_share = 1, 2, 0.02
    elif price >= 1_000:
        base_low, hard_cap, drain_share = 2, 20, 0.05
    elif price >= 100:
        base_low, hard_cap, drain_share = 5, 100, 0.10
    else:
        base_low, hard_cap, drain_share = 10, 120, 0.10

    desired = max(base_low, math.ceil(supply * drain_share), weekly_surplus)
    upper = min(supply, hard_cap, desired)
    if upper <= 0:
        return 0, 0
    lower = min(upper, max(1, base_low, math.ceil(upper / 2)))
    return lower, upper


def recipe_materials(recipe: dict[str, Any]) -> dict[str, int]:
    """统一项目中两种配方结构。"""
    result: dict[str, int] = {}
    for field in ("ingredients", "materials"):
        for item_name, quantity in dict(recipe.get(field, {})).items():
            result[str(item_name)] = result.get(str(item_name), 0) + int(quantity)
    return result


def replenish_trader_treasury(
    balance: int | None,
    last_refill_at: float,
    now: float,
    *,
    initial_balance: int = 200_000,
    target_balance: int = 200_000,
    daily_refill: int = 25_000,
    minimum_balance: int = 50_000,
) -> tuple[int, float]:
    """按渐进额度结算收入，保留超出目标部分的收益。"""
    now = float(now)
    if balance is None:
        return int(initial_balance), now
    current = max(0, int(balance))
    previous = float(last_refill_at or now)
    elapsed_days = max(0, int((now - previous) // 86400))
    if elapsed_days:
        if current < int(target_balance):
            current = min(int(target_balance), current + elapsed_days * int(daily_refill))
        previous += elapsed_days * 86400
    current = max(int(minimum_balance), current)
    return current, previous


def calculate_controlled_drop_chance(
    base_chance: float,
    loot_bonus: float,
    market_supply: int,
    *,
    item_name: str | None = None,
) -> float:
    """应用有上下限的幸运倍率，不改写配置稀有度。market_supply 和 item_name 保留用于兼容旧调用；玩家库存不作为修改掉落概率的依据。"""
    base = max(0.0, min(1.0, float(base_chance)))
    bonus = max(0.0, min(0.80, float(loot_bonus)))
    return min(1.0, base * (1.0 + bonus))


def calculate_purification_success_chance(bond_power: int, difficulty: int) -> float:
    """计算净化的硬阈值成功率。"""
    bond_power, difficulty = int(bond_power), max(1, int(difficulty))
    raw = 0.5 + (bond_power - difficulty) * 0.05
    if bond_power >= difficulty * 1.5:
        return max(0.05, min(1.0, raw))
    if bond_power > difficulty:
        return max(0.05, min(0.95, raw))
    return max(0.05, min(1.0, raw))


def rift_equipment_success_bonus(user: dict[str, Any]) -> float:
    """读取装备对探索和净化的公共成功率加成。"""
    equipment = user.get("nian_equipment") or {}
    if isinstance(equipment, dict) and equipment.get("armor") == "世界树的永生圣铠":
        return 0.10
    return 0.0


def purification_spawn_candidates(
    monsters: dict[str, dict[str, Any]],
    max_server_power: int,
) -> tuple[list[str], list[float]]:
    """按成长阶段生成有数量上限的净化遭遇池。"""
    power = max(0, int(max_server_power))
    lower, upper = int(power * 0.30), power + 400
    candidates = [
        monster_id for monster_id, details in monsters.items()
        if lower <= int(details.get("difficulty", 0)) <= upper
    ]
    if not candidates and monsters:
        candidates = [min(monsters, key=lambda key: int(monsters[key].get("difficulty", 0)))]
    scale = max(100.0, power * 0.25)
    weights = [
        1.0 / (1.0 + abs(int(monsters[key].get("difficulty", 0)) - power) / scale)
        for key in candidates
    ]
    return candidates, weights
