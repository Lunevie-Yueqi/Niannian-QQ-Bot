"""时光之轮的数值与判定规则。不依赖 NoneBot，也不读写玩家数据；交互和结算由插件负责。"""
from __future__ import annotations

from collections import Counter
from typing import Any


SLEEPING_HUB = "沉睡的岁月轮毂"
DISLOCATED_GEAR = "错位的星轨齿轮"
PARADOX_POINTER = "悖论的游丝指针"
TIME_WHEEL = "时光之轮"
TIME_WHEEL_COMPONENTS = (SLEEPING_HUB, DISLOCATED_GEAR, PARADOX_POINTER)


# 轮毂是第一项长期工程：齿轮是主门槛，其他材料把扭蛋、裂隙、
# 许愿、商店兑换与修复系统的闲置产出重新拉回循环。

# 数量不能只按“当前库存”或某一层裂隙的掉率来定。这里按现有全服
# 产销记录、普通星愿大奖、扭蛋、成就、旅商、裂隙商店与多层掉落
# 一并估算：认真定向准备约三至五周，而不是靠倾家荡产拖上几个月。
HUB_FORGE_COST = {
    "items": {
        "机械齿轮": 99,
        "破损的零件": 180,
        "虚空残渣": 480,
        "暗影晶体": 180,
        "混沌之核": 60,
        "遗落的星辉": 40,
        "时之砂": 12,
    },
    "fish": 30_000,
    "rift_fragments": 50_000,
}


# 藏宝图可由掉落和裂隙商店定向取得。十二张负责拼出十二个互相矛盾
# 的深层坐标；其余材料分别稳定机械、空间、梦境与时间法则。
ACHERON_SUMMON_COST = {
    "items": {
        "裂隙深处的藏宝图": 12,
        "机械齿轮": 12,
        "暗影晶体": 120,
        "混沌之核": 40,
        "破碎的梦境碎片": 18,
        "混沌催化剂": 5,
        "时之砂": 3,
    },
    "fish": 30_000,
    "rift_fragments": 12_000,
}

ACHERON_MAX_HP = 30_000_000
ACHERON_DURATION_SECONDS = 36 * 3600
ACHERON_ATTACK_COOLDOWN = 90 * 60
ACHERON_OVERCLOCK_COOLDOWN = 3 * 3600
ACHERON_ATTACK_FRAGMENT_COST = 300
ACHERON_MIN_PARTICIPANTS = 3
ACHERON_REWARD_DAMAGE = 1_500_000
ACHERON_REWARD_TIME_SAND = 5
ACHERON_RECOMMENDED_BOND = 1_550
ACHERON_WATCH_DURATION = 3 * 3600
ACHERON_WATCH_DAMAGE_MULTIPLIER = 1.35
ACHERON_WATCH_SUPPORT_SCORE = 250_000
ACHERON_PAST_END_RATIO = 0.70
ACHERON_PRESENT_END_RATIO = 0.35
ACHERON_CALIBRATIONS = {
    "机械齿轮": {"quantity": 1, "cap": 3, "label": "稳定刻度"},
    "暗影晶体": {"quantity": 3, "cap": 3, "label": "击穿空间护盾"},
    "破碎的梦境碎片": {"quantity": 2, "cap": 3, "label": "预见下一相位"},
}
ACHERON_FUTURE_ACTIONS = ("记录过去", "守住现在", "选择未来")


FATE_REQUIREMENTS = {
    "rift_floor": 20,
    "total_fishing_count": 400,
    "total_signin_days": 30,
    "work_proficiency_total": 60,
    "cooking_skill": 100,
    "favorability": 800,
}

POINTER_WEAVE_COST = {
    "items": {
        "命运的丝线": 15,
        "破碎的梦境碎片": 60,
        "遗落的星辉": 60,
        "混沌催化剂": 10,
        "时之砂": 10,
    },
    "fish": 20_000,
    "rift_fragments": 30_000,
}


# 完整星象图有扭蛋碎片合成、裂隙直掉等真实产出，不能因为当前持有
# 为零就视为不存在。两幅星图分别固定“已经发生”和“仍可改变”，
# 第三条未来由玩家与三件 UR 组件共同写下。
TIME_WHEEL_CREATION_COST = {
    "items": {
        SLEEPING_HUB: 1,
        DISLOCATED_GEAR: 1,
        PARADOX_POINTER: 1,
        "完整的星象图": 2,
        "废弃的核心": 1,
        "时之砂": 25,
        "命运的丝线": 20,
        "遗落的星辉": 80,
        "暗影晶体": 399,
        "混沌之核": 120,
        "混沌催化剂": 15,
        "破碎的梦境碎片": 99,
    },
    "fish": 50_000,
    "rift_fragments": 80_000,
}


TIME_WHEEL_ABILITIES = {
    "万物催熟": {
        "items": {"时之砂": 3, "月神的眼泪": 1},
        "cooldown": 3 * 24 * 3600,
    },
    "赎罪回溯": {
        "items": {"时之砂": 5, "命运的后悔药": 1, "遗落的星辉": 10},
        "cooldown": 30 * 24 * 3600,
    },
    "岁月流金": {
        "items": {"时之砂": 8, "一张来自星际银行的错账单": 1},
        "cooldown": 60 * 24 * 3600,
    },
    "命运回溯": {
        "items": {"时之砂": 10, "命运的后悔药": 1, "命运的丝线": 5},
        "cooldown": 14 * 24 * 3600,
    },
    "时空撕裂·旅商": {
        "items": {"时之砂": 5, "星界旅商的邀请函": 3, "裂隙深处的藏宝图": 2},
        "cooldown": 14 * 24 * 3600,
    },
    "时空撕裂·黑市": {
        "items": {"时之砂": 5, "命运的交易凭证": 3, "暗影晶体": 100},
        "cooldown": 14 * 24 * 3600,
    },
}


def inventory_counts(inventory: list[str]) -> Counter[str]:
    return Counter(str(item) for item in inventory)


def missing_cost(
    inventory: list[str],
    fish: int,
    rift_fragments: int,
    cost: dict[str, Any],
) -> dict[str, int]:
    counts = inventory_counts(inventory)
    missing = {
        item: quantity - counts[item]
        for item, quantity in cost.get("items", {}).items()
        if counts[item] < quantity
    }
    if int(fish) < int(cost.get("fish", 0)):
        missing["小鱼干"] = int(cost["fish"]) - int(fish)
    if int(rift_fragments) < int(cost.get("rift_fragments", 0)):
        missing["裂隙碎片"] = int(cost["rift_fragments"]) - int(rift_fragments)
    return missing


def fate_progress(user: dict[str, Any]) -> dict[str, tuple[int, int, bool]]:
    work_total = sum(
        max(0, int(value))
        for value in dict(user.get("work_proficiency") or {}).values()
    )
    current = {
        "rift_floor": int(user.get("rift_floor", 0)),
        "total_fishing_count": int(user.get("total_fishing_count", 0)),
        "total_signin_days": int(user.get("total_signin_days", 0)),
        "work_proficiency_total": work_total,
        "cooking_skill": int(user.get("cooking_skill", 0)),
        "favorability": int(user.get("favorability", 0)),
    }
    return {
        key: (current[key], target, current[key] >= target)
        for key, target in FATE_REQUIREMENTS.items()
    }


def calculate_acheron_damage(
    bond_power: int,
    participant_count: int,
    tactic: str,
    variance: float,
) -> int:
    """羁绊是基础伤害，人数只提供很小的协同而不会凭空制造战力。

    三名达到推荐总羁绊的活跃玩家是挑战基线；中段玩家队伍仍会自然
    输给时限。超频以更长冷却换取更高的单次伤害和碎片效率，但持续
    输出略低于按时校准，不能代替协作与未来相位的三人行动。
    """
    bond = max(1, int(bond_power))
    team_bonus = {1: 1.0, 2: 1.03, 3: 1.06}.get(
        max(1, int(participant_count)), 1.08
    )
    tactic_bonus = {
        "校准": 1.00,
        "超频": 1.80,
        "守望": 0.82,
    }.get(str(tactic), 1.00)
    bounded_variance = min(1.05, max(0.95, float(variance)))
    return int(bond * 900 * team_bonus * tactic_bonus * bounded_variance)


def acheron_phase(current_hp: int, max_hp: int = ACHERON_MAX_HP) -> str:
    hp = max(0, int(current_hp))
    maximum = max(1, int(max_hp))
    if hp > int(maximum * ACHERON_PAST_END_RATIO):
        return "过去"
    if hp > int(maximum * ACHERON_PRESENT_END_RATIO):
        return "现在"
    return "未来"


def acheron_damage_multiplier(phase: str, calibrations: dict[str, int]) -> float:
    """根据队伍的材料选择计算阶段护盾。"""
    counts = {str(key): max(0, int(value)) for key, value in calibrations.items()}
    if phase == "过去":
        # 初始只造成四成伤害；三次暗影校准后完整击穿。
        return min(1.0, 0.40 + 0.20 * min(3, counts.get("暗影晶体", 0)))
    if phase == "现在":
        # 梦境碎片在过去相位留下预演，每次削去十五个百分点的错位。
        return min(1.0, 0.55 + 0.15 * min(3, counts.get("破碎的梦境碎片", 0)))
    return 1.0


def acheron_can_fall(
    current_hp: int,
    participant_count: int,
    future_actions: dict[str, str] | None = None,
) -> bool:
    enough_people = int(participant_count) >= ACHERON_MIN_PARTICIPANTS
    if future_actions is None:
        # 保留纯规则旧调用的兼容语义；实战插件始终传入行动记录。
        actions_complete = True
    else:
        completed = {
            str(action): str(user_id)
            for action, user_id in future_actions.items()
            if action in ACHERON_FUTURE_ACTIONS
        }
        actions_complete = (
            set(completed) == set(ACHERON_FUTURE_ACTIONS)
            and len(set(completed.values())) >= ACHERON_MIN_PARTICIPANTS
        )
    return int(current_hp) <= 0 and enough_people and actions_complete


def work_cooldown_multiplier(inventory: list[str]) -> float:
    if TIME_WHEEL in inventory:
        return 0.80
    if SLEEPING_HUB in inventory:
        return 0.90
    return 1.0


def signin_reward_multiplier(inventory: list[str]) -> float:
    """签到仍按自然日结算；时间立场只增加当日被留住的收获。"""
    if TIME_WHEEL in inventory:
        return 1.20
    if SLEEPING_HUB in inventory:
        return 1.10
    return 1.0


def rift_reward_multiplier(inventory: list[str]) -> float:
    """【星轨折跃】提高裂隙碎片收益，不绕过原有掉落供给控制。"""
    if TIME_WHEEL in inventory:
        return 1.20
    if DISLOCATED_GEAR in inventory:
        return 1.12
    return 1.0
