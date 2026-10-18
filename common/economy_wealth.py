"""只读经济统计。区分可用货币、房产和道具资产，不修改玩家数据或决定玩法价格。"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Iterable, Mapping


def _non_negative_int(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def calculate_player_wealth(
    user: Mapping,
    *,
    housing_values: Mapping[str, int],
    item_values: Mapping[str, int],
    furniture_values: Mapping[str, int],
) -> dict:
    """返回可观测的资产组成，不为缺失价格的物品推定价格。"""
    cash = _non_negative_int(user.get("fish_count", 0))
    bank_data = user.get("bank_savings") or {}
    bank = _non_negative_int(bank_data.get("balance", 0)) if isinstance(bank_data, Mapping) else 0

    housing = user.get("housing") or {}
    if not isinstance(housing, Mapping):
        housing = {}
    house_name = housing.get("type")
    house_value = _non_negative_int(housing_values.get(house_name, 0))
    renovation = housing.get("invested_in_renovation") or {}
    renovation_fish = (
        _non_negative_int(renovation.get("fish", 0))
        if isinstance(renovation, Mapping) else 0
    )

    unpriced = Counter()
    furniture_value = 0
    for name, quantity in Counter(housing.get("furniture") or []).items():
        if name in furniture_values:
            furniture_value += _non_negative_int(furniture_values[name]) * quantity
        else:
            unpriced[str(name)] += quantity

    inventory_value = 0
    for name, quantity in Counter(user.get("inventory") or []).items():
        if name in item_values:
            inventory_value += _non_negative_int(item_values[name]) * quantity
        else:
            unpriced[str(name)] += quantity

    equipment_value = 0
    equipment = user.get("nian_equipment") or {}
    equipped_names = equipment.values() if isinstance(equipment, Mapping) else []
    for name, quantity in Counter(name for name in equipped_names if name).items():
        if name in item_values:
            equipment_value += _non_negative_int(item_values[name]) * quantity
        else:
            unpriced[str(name)] += quantity

    liquid = cash + bank
    property_wealth = house_value + renovation_fish + furniture_value
    observable = liquid + property_wealth + inventory_value + equipment_value
    return {
        "cash": cash,
        "bank": bank,
        "liquid_wealth": liquid,
        "house_value": house_value,
        "renovation_fish": renovation_fish,
        "furniture_wealth": furniture_value,
        "property_wealth": property_wealth,
        "inventory_wealth": inventory_value,
        "equipped_wealth": equipment_value,
        "observable_wealth": observable,
        "unpriced_items": [
            {"name": name, "quantity": quantity}
            for name, quantity in unpriced.items()
        ],
    }


def summarize_asset_ledger(rows: Iterable[Mapping]) -> dict[str, int]:
    """汇总小鱼干与银行流水；背包变动不作为货币流入流出。"""
    income = 0
    spending = 0
    for row in rows:
        if row.get("reason") == "opening_balance":
            continue
        if row.get("asset_type") not in {"fish_count", "bank_savings"}:
            continue
        try:
            delta = int(row.get("delta", 0))
        except (TypeError, ValueError):
            continue
        if delta > 0:
            income += delta
        elif delta < 0:
            spending += -delta
    return {"income": income, "spending": spending, "net_flow": income - spending}


def summarize_group_activity(records: Iterable[Mapping], group_id: str) -> dict[str, int]:
    """统计指定群中各用户的活跃天数。"""
    active_dates: dict[str, set[str]] = defaultdict(set)
    expected_group = str(group_id)
    for record in records:
        if str(record.get("group_id")) != expected_group:
            continue
        activity_date = str(record.get("date", ""))
        for user_id in set(record.get("interacted_users") or []):
            active_dates[str(user_id)].add(activity_date)
    ranked = sorted(active_dates.items(), key=lambda item: (-len(item[1]), item[0]))
    return {user_id: len(dates) for user_id, dates in ranked}
