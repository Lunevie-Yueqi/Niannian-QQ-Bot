"""个人农场的纯经营规则。

重天气可以暂停一部分不适应的作物，但永远不会让作物枯死或丢失；
其他地块仍照常结算，避免一次天气把整片农场锁死。
"""
from __future__ import annotations

import copy
import datetime
import hashlib
from typing import Any

from .world_weather import (
    daily_weather as world_daily_weather,
    is_heavy_weather,
    weather_family,
)


FARM_DEED = "长满青苔的旧地契"

FARM_UNLOCK_REQUIREMENTS = {
    "total_forage_count": 10,
    "total_signin_days": 7,
    "favorability": 100,
    "rift_floor": 3,
}

FARM_REPAIR_STAGES = (
    {
        "name": "清理荒地",
        "items": {"普通的野果": 15, "新鲜的蘑菇": 10, "破损的零件": 8},
        "fish": 2_500,
    },
    {
        "name": "重启灌溉",
        "items": {"冰凉的鹅卵石": 12, "机械齿轮": 6, "虚空残渣": 30},
        "fish": 3_500,
    },
    {
        "name": "唤醒土壤",
        "items": {"野蜂蜜": 5, "生长化肥": 5, "破碎的梦境碎片": 5},
        "fish": 5_000,
    },
)

SEASONS = ("春", "夏", "秋", "冬")
SEASON_LENGTH_DAYS = 14
SEASON_EPOCH = datetime.date(2026, 1, 5)

CROPS = {
    "星露萝卜": {
        "season": ("春", "冬"), "seed_price": 600, "growth_hours": 18,
        "yield": (2, 4), "sell_price": 260, "unlock_level": 1,
        "category": "蔬菜",
    },
    "暖阳番茄": {
        "season": ("夏",), "seed_price": 900, "growth_hours": 30,
        "yield": (3, 5), "sell_price": 330, "regrow_hours": 20,
        "unlock_level": 1, "category": "蔬菜",
    },
    "月铃南瓜": {
        "season": ("秋",), "seed_price": 1800, "growth_hours": 54,
        "yield": (2, 3), "sell_price": 900, "unlock_level": 2,
        "category": "蔬菜",
    },
    "雪绒莓": {
        "season": ("冬",), "seed_price": 1200, "growth_hours": 36,
        "yield": (3, 6), "sell_price": 420, "unlock_level": 1,
        "category": "水果",
    },
    "猫薄荷麦": {
        "season": ("春", "夏"), "seed_price": 750, "growth_hours": 24,
        "yield": (2, 5), "sell_price": 300, "unlock_level": 1,
        "category": "谷物",
    },
    "暮色茄": {
        "season": ("秋", "冬"), "seed_price": 1400, "growth_hours": 42,
        "yield": (2, 4), "sell_price": 620, "unlock_level": 2,
        "category": "蔬菜",
    },
    "四季豆": {
        "season": SEASONS, "seed_price": 1100, "growth_hours": 40,
        "yield": (2, 4), "sell_price": 480, "regrow_hours": 24,
        "unlock_level": 1, "category": "蔬菜",
    },
    "星界辣椒": {
        "season": ("夏", "秋"), "seed_price": 2600, "growth_hours": 72,
        "yield": (1, 3), "sell_price": 1600, "unlock_level": 3,
        "category": "蔬菜",
    },
    "云絮草莓": {
        "season": ("春",), "seed_price": 1500, "growth_hours": 38,
        "yield": (3, 5), "sell_price": 560, "regrow_hours": 28,
        "unlock_level": 2, "category": "水果",
    },
    "潮汐玉米": {
        "season": ("夏",), "seed_price": 1700, "growth_hours": 48,
        "yield": (3, 5), "sell_price": 650,
        "unlock_level": 2, "category": "谷物",
    },
    "红枫米": {
        "season": ("秋",), "seed_price": 2100, "growth_hours": 58,
        "yield": (3, 5), "sell_price": 820,
        "unlock_level": 3, "category": "谷物",
    },
    "霜晶卷心菜": {
        "season": ("冬",), "seed_price": 1900, "growth_hours": 50,
        "yield": (2, 4), "sell_price": 920,
        "unlock_level": 3, "category": "蔬菜",
    },
    "萤火甜瓜": {
        "season": ("夏",), "seed_price": 3200, "growth_hours": 80,
        "yield": (2, 3), "sell_price": 1750,
        "unlock_level": 4, "category": "水果",
    },
    "蜜糖薯": {
        "season": ("秋",), "seed_price": 2800, "growth_hours": 70,
        "yield": (2, 4), "sell_price": 1250,
        "unlock_level": 4, "category": "蔬菜",
    },
    "月白莲藕": {
        "season": ("冬", "春"), "seed_price": 3500, "growth_hours": 86,
        "yield": (2, 3), "sell_price": 1900,
        "unlock_level": 5, "category": "蔬菜",
    },
    "冬灯茶叶": {
        "season": ("冬",), "seed_price": 4200, "growth_hours": 96,
        "yield": (2, 4), "sell_price": 2100, "regrow_hours": 60,
        "unlock_level": 6, "category": "茶叶",
    },
}

WIND_SENSITIVE_CROPS = frozenset({
    "暖阳番茄", "猫薄荷麦", "四季豆", "潮汐玉米", "冬灯茶叶",
})
WARM_SEASON_CROPS = frozenset({
    "暖阳番茄", "潮汐玉米", "星界辣椒", "萤火甜瓜",
})
COOL_SEASON_CROPS = frozenset({
    "星露萝卜", "雪绒莓", "霜晶卷心菜", "冬灯茶叶",
})
WATER_SENSITIVE_CROPS = frozenset({
    "星露萝卜", "月铃南瓜", "暮色茄", "蜜糖薯",
})

FACILITIES = {
    "果酱锅": {
        "unlock_level": 1,
        "build": {"机械齿轮": 4, "破损的零件": 12, "野蜂蜜": 3},
        "fish": 5_000,
        "hours": 12,
        "multiplier": 2.2,
        "suffix": "果酱",
        "categories": ("水果", "蔬菜"),
    },
    "谷物磨坊": {
        "unlock_level": 2,
        "build": {"机械齿轮": 8, "破损的零件": 20, "暗影晶体": 8},
        "fish": 8_000,
        "hours": 18,
        "multiplier": 2.8,
        "suffix": "精粉",
        "categories": ("谷物",),
    },
    "宠物食坊": {
        "unlock_level": 2,
        "build": {"机械齿轮": 6, "破损的零件": 15, "普通的野果": 10},
        "fish": 6_000,
        "hours": 8,
        "multiplier": 1.8,
        "suffix": "营养口粮",
        "categories": ("水果", "蔬菜", "谷物"),
    },
    "星露酿造桶": {
        "unlock_level": 3,
        "build": {"机械齿轮": 15, "破损的零件": 30, "遗落的星辉": 4},
        "fish": 15_000,
        "hours": 30,
        "multiplier": 4.0,
        "suffix": "星露酿",
        "categories": ("水果", "蔬菜"),
    },
    "月影发酵室": {
        "unlock_level": 5,
        "build": {
            "机械齿轮": 25, "暗影晶体": 20,
            "混沌之核": 6, "破碎的梦境碎片": 5,
        },
        "fish": 24_000,
        "hours": 48,
        "multiplier": 5.2,
        "suffix": "月影藏",
        "categories": ("茶叶", "水果", "谷物"),
    },
}

# 农场菜谱跟随土地经营进度解锁，不再把已经写进系统的七道料理悬空。
# 等级只决定“学会做法”，厨艺等级、食材与每日次数仍由烹饪系统检查。
FARM_RECIPE_UNLOCKS: dict[int, tuple[str, ...]] = {
    1: ("星露萝卜鱼汤",),
    2: ("暖阳番茄炖蟹",),
    3: ("云絮莓果酱松饼", "潮汐玉米脆鱼排", "月铃南瓜焗饭"),
    4: ("四季星露拼盘",),
    6: ("月影冬灯茶",),
}


def farm_recipes_for_level(level: int) -> tuple[str, ...]:
    """返回当前农场等级已经学会的全部农场菜谱，顺序稳定。"""
    unlocked: list[str] = []
    for unlock_level, recipes in FARM_RECIPE_UNLOCKS.items():
        if int(level) >= unlock_level:
            unlocked.extend(recipes)
    return tuple(unlocked)


def current_season(day: datetime.date | None = None) -> str:
    day = day or datetime.date.today()
    elapsed_days = max(0, (day - SEASON_EPOCH).days)
    return SEASONS[(elapsed_days // SEASON_LENGTH_DAYS) % len(SEASONS)]


def season_day(day: datetime.date | None = None) -> int:
    day = day or datetime.date.today()
    elapsed_days = max(0, (day - SEASON_EPOCH).days)
    return elapsed_days % SEASON_LENGTH_DAYS + 1


def daily_weather(day: datetime.date | None = None) -> str:
    return world_daily_weather(day)


def weather_growth_multiplier(weather: str) -> float:
    return {
        "晴朗": 1.00,
        "烈日": 0.98,
        "细雨": 1.08,
        "暴雨": 1.05,
        "和风": 1.03,
        "狂风": 0.92,
        "薄雾": 1.03,
        "浓雾": 0.96,
        "霜风": 0.97,
        "寒潮": 0.90,
        "暖热": 1.04,
        "酷暑": 0.92,
        "远雷": 1.02,
        "雷暴": 0.95,
        "涨潮": 1.03,
        "风暴潮": 0.93,
        # 兼容已经写入旧状态或旧测试数据的天气名称。
        "星风": 1.10,
    }.get(str(weather), 1.0)


def crop_weather_growth(
    crop: str, weather: str, *, protected: bool = False
) -> tuple[float, str]:
    """返回单个地块的天气倍率与暂停原因；防护只抵消负面，不额外增产。"""

    crop = str(crop)
    family = weather_family(weather)
    heavy = is_heavy_weather(weather)
    if heavy and family == "风势" and crop in WIND_SENSITIVE_CROPS:
        return (1.0, "") if protected else (0.0, "风把高秆和藤架压得抬不起头")
    if heavy and family == "寒冷" and crop in WARM_SEASON_CROPS:
        return (1.0, "") if protected else (0.0, "冻土让喜暖的根须暂时收紧")
    multiplier = weather_growth_multiplier(weather)
    if heavy and family in {"降雨", "潮汐"} and crop in WATER_SENSITIVE_CROPS:
        multiplier = min(multiplier, 0.72)
        if protected:
            multiplier = 1.0
    elif heavy and family == "炎热" and crop in COOL_SEASON_CROPS:
        multiplier = min(multiplier, 0.78)
    return multiplier, ""


def empty_plot() -> dict[str, Any]:
    return {
        "crop": None,
        "growth": 0.0,
        "last_tick": 0.0,
        "watered_date": "",
        "quality_bonus": 0.0,
        "fertilizer_bonus": 0.0,
        "fertilized": False,
        "regrowing": False,
    }


def clear_plot_at(state: dict[str, Any], plot_index: int) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """返回清空一个已占用地块后的农场副本。"""
    result = copy.deepcopy(state)
    plots = result.get("plots", [])
    if plot_index < 0 or plot_index >= len(plots):
        raise IndexError("farm plot out of range")
    removed = copy.deepcopy(plots[plot_index]) if plots[plot_index].get("crop") else None
    if removed is not None:
        plots[plot_index] = empty_plot()
    return result, removed


def initial_farm_state() -> dict[str, Any]:
    return {
        "unlocked": True,
        "level": 1,
        "plots": [empty_plot() for _ in range(4)],
        "barn": {},
        "facilities": [],
        "processing": [],
        "orders": [],
        "order_date": "",
        "reputation": 0,
        "farm_xp": 0,
        "crop_mastery": {},
        "harvest_count": 0,
        "orders_completed": 0,
        "weekly_contract": {},
        "story_chapter": 0,
        "nian_auto": False,
        "nian_plot": empty_plot(),
        "nian_last_action_date": "",
        "pet_feed_reserve": 0,
    }


def unlock_progress(user: dict[str, Any]) -> dict[str, tuple[int, int, bool]]:
    current = {
        key: int(user.get(key, 0))
        for key in FARM_UNLOCK_REQUIREMENTS
    }
    return {
        key: (current[key], target, current[key] >= target)
        for key, target in FARM_UNLOCK_REQUIREMENTS.items()
    }


def advance_plot(
    plot: dict[str, Any],
    now: float,
    *,
    weather: str,
    today: str,
    growth_multiplier: float | None = None,
) -> dict[str, Any]:
    result = dict(plot)
    crop = result.get("crop")
    if not crop or crop not in CROPS:
        return result
    previous = float(result.get("last_tick", now) or now)
    elapsed = max(0.0, float(now) - previous)
    watered_date_str = result.get("watered_date", "")
    
    valid_elapsed = 0.0
    
    # 精准分割跨日生长时间
    if watered_date_str == today or weather_family(weather) == "降雨":
        # 如果今天已经浇水，或者今天下雨，全程无缝生长
        valid_elapsed = elapsed
    elif watered_date_str:
        # 如果今天没浇水也没下雨，但之前浇过水
        # 结算从 previous 到【最后一次浇水那天的午夜 23:59:59】的时间
        try:
            watered_date_obj = datetime.date.fromisoformat(watered_date_str)
            # 计算那天的次日 00:00:00
            next_day = watered_date_obj + datetime.timedelta(days=1)
            midnight_dt = datetime.datetime.combine(next_day, datetime.time.min)
            next_day_midnight = midnight_dt.timestamp()
            previous_date = datetime.datetime.fromtimestamp(previous).date()

            # 只有上次结算确实落在浇水当天，才补算到午夜；异常旧时间戳
            # 不得凭一条过期浇水记录补出多年生长量。
            if previous_date == watered_date_obj:
                valid_elapsed = max(0.0, min(float(now), next_day_midnight) - previous)
        except ValueError:
            pass
            
    if valid_elapsed > 0:
        valid_elapsed *= (
            weather_growth_multiplier(weather)
            if growth_multiplier is None else float(growth_multiplier)
        )
        result["growth"] = float(result.get("growth", 0.0)) + valid_elapsed
        
    result["last_tick"] = float(now)
    return result


def crop_ready(plot: dict[str, Any]) -> bool:
    crop = plot.get("crop")
    if crop not in CROPS:
        return False
    return float(plot.get("growth", 0.0)) >= crop_growth_hours(plot) * 3600


def crop_growth_hours(plot: dict[str, Any]) -> float:
    """读取地块配置的首次生长或再生周期。"""
    crop = plot.get("crop")
    if crop not in CROPS:
        return 0.0
    data = CROPS[crop]
    if plot.get("regrowing") and data.get("regrow_hours"):
        return float(data["regrow_hours"])
    return float(data["growth_hours"])


def deterministic_yield(crop: str, harvest_count: int, quality_bonus: float = 0.0) -> tuple[int, str]:
    low, high = CROPS[crop]["yield"]
    quantity = low + (max(0, int(harvest_count)) % (high - low + 1))
    roll = (max(0, int(harvest_count)) * 37 + len(crop) * 11) % 100
    threshold = min(45.0, 10.0 + max(0.0, float(quality_bonus)) * 100)
    quality = "金星" if roll < threshold / 3 else "银星" if roll < threshold else "普通"
    return quantity, quality


def plot_capacity(level: int) -> int:
    return {1: 4, 2: 6, 3: 8, 4: 10, 5: 12}.get(max(1, int(level)), 15)


def crop_mastery_level(points: int) -> int:
    value = max(0, int(points))
    thresholds = (0, 10, 30, 70, 140, 250)
    return max(index for index, threshold in enumerate(thresholds) if value >= threshold)


def mastery_quality_bonus(points: int) -> float:
    return crop_mastery_level(points) * 0.025


def farm_rank(reputation: int) -> str:
    value = max(0, int(reputation))
    ranks = (
        (1500, "群星庄园"),
        (900, "远近闻名"),
        (450, "四季熟客"),
        (180, "独当一面"),
        (50, "新芽经营者"),
        (0, "荒地学徒"),
    )
    return next(name for threshold, name in ranks if value >= threshold)


def expansion_cost(next_level: int) -> dict[str, Any]:
    costs = {
        2: {
            "reputation": 50, "fish": 8_000,
            "items": {"破损的零件": 15, "机械齿轮": 6},
        },
        3: {
            "reputation": 180, "fish": 15_000,
            "items": {"暗影晶体": 30, "机械齿轮": 12, "混沌之核": 6},
        },
        4: {
            "reputation": 450, "fish": 25_000,
            "items": {"遗落的星辉": 8, "机械齿轮": 20, "混沌催化剂": 3},
        },
        5: {
            "reputation": 900, "fish": 40_000,
            "items": {"命运的丝线": 3, "混沌之核": 20, "机械齿轮": 30},
        },
        6: {
            "reputation": 1500, "fish": 60_000,
            "items": {"遗落的星辉": 20, "混沌催化剂": 8, "机械齿轮": 40},
        },
    }
    return costs.get(int(next_level), {})
