"""全服共用的每日天气与观测结果。

同一个自然日内，烹饪、钓鱼、农场与梦境温室读取到的天气必须一致。
天气以持续 2～3 天的锋面生成；观测结果同样按日期与玩家稳定，不能靠重复指令刷新。
"""
from __future__ import annotations

import datetime
import hashlib
from dataclasses import dataclass
from functools import lru_cache


WEATHER_FAMILIES = {
    "晴空": ("晴朗", "烈日"),
    "降雨": ("细雨", "暴雨"),
    "风势": ("和风", "狂风"),
    "雾气": ("薄雾", "浓雾"),
    "寒冷": ("霜风", "寒潮"),
    "炎热": ("暖热", "酷暑"),
    "雷云": ("远雷", "雷暴"),
    "潮汐": ("涨潮", "风暴潮"),
}

# 权重对应天气家族，而非轻重两档。合计必须为 100。
WORLD_WEATHER_WEIGHTS = (
    ("晴空", 22),
    ("降雨", 16),
    ("风势", 14),
    ("雾气", 10),
    ("寒冷", 11),
    ("炎热", 11),
    ("雷云", 8),
    ("潮汐", 8),
)

WEATHER_ICONS = {
    "晴朗": "☀️", "烈日": "🌞",
    "细雨": "🌦️", "暴雨": "🌧️",
    "和风": "🍃", "狂风": "🌬️",
    "薄雾": "🌫️", "浓雾": "🌁",
    "霜风": "🍂", "寒潮": "❄️",
    "暖热": "🌤️", "酷暑": "♨️",
    "远雷": "🌩️", "雷暴": "⛈️",
    "涨潮": "🌊", "风暴潮": "🌀",
}

FAMILY_ADJACENCY = {
    "晴空": ("风势", "炎热"),
    "降雨": ("雷云", "潮汐", "雾气"),
    "风势": ("晴空", "寒冷", "降雨"),
    "雾气": ("降雨", "寒冷"),
    "寒冷": ("风势", "雾气"),
    "炎热": ("晴空", "雷云"),
    "雷云": ("降雨", "炎热", "风势"),
    "潮汐": ("降雨", "风势"),
}

FORECAST_FAMILY_ACCURACY = {1: 0.55, 2: 0.68, 3: 0.88}
FORECAST_INTENSITY_ACCURACY = {1: 0.45, 2: 0.58, 3: 0.78}

WEATHER_STATION_RULES = {
    1: {"durability": 12, "guest_limit": 2, "visitor_cost": 300},
    2: {"durability": 18, "guest_limit": 4, "visitor_cost": 600},
    3: {"durability": 26, "guest_limit": 6, "visitor_cost": 1000},
}

# 维护量是各级耐久的一半；材料与小鱼干成本按近期真实流通量设置。
WEATHER_STATION_MAINTENANCE = {
    1: {
        "durability_gain": 6,
        "fish_cost": 1_200,
        "materials": {
            "一袋彩色玻璃珠": 1,
            "一小撮奇怪的沙子": 8,
            "破损的零件": 12,
        },
    },
    2: {
        "durability_gain": 9,
        "fish_cost": 3_500,
        "materials": {
            "一袋彩色玻璃珠": 2,
            "一小撮奇怪的沙子": 14,
            "破损的零件": 20,
        },
    },
    3: {
        "durability_gain": 13,
        "fish_cost": 8_500,
        "materials": {
            "一袋彩色玻璃珠": 3,
            "一小撮奇怪的沙子": 22,
            "破损的零件": 32,
        },
    },
}

_FRONT_EPOCH = datetime.date(2020, 1, 1)
_FRONT_PATTERNS = {
    2: (("轻", "轻"), ("轻", "重"), ("重", "轻"), ("重", "重")),
    3: (
        ("轻", "轻", "轻"), ("轻", "轻", "重"),
        ("轻", "重", "轻"), ("轻", "重", "重"),
        ("重", "重", "轻"), ("重", "轻", "轻"),
    ),
}
_FRONT_PATTERN_WEIGHTS = {2: (45, 25, 20, 10), 3: (30, 20, 20, 10, 10, 10)}


@dataclass(frozen=True)
class WeatherState:
    day: datetime.date
    family: str
    intensity: str
    name: str
    front_start: datetime.date
    front_day: int
    front_duration: int


def _digest_int(key: str) -> int:
    return int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big")


def _weighted_pick(entries: tuple, roll: int):
    boundary = 0
    for value, weight in entries:
        boundary += int(weight)
        if roll < boundary:
            return value
    return entries[-1][0]


def _front_duration(start: datetime.date) -> int:
    return 2 if _digest_int(f"world-front-duration:{start.isoformat()}") % 100 < 65 else 3


def _front_family(start: datetime.date, previous: str) -> str:
    choices = tuple((name, weight) for name, weight in WORLD_WEATHER_WEIGHTS if name != previous)
    total = sum(weight for _, weight in choices)
    return _weighted_pick(choices, _digest_int(f"world-front-family:{start.isoformat()}") % total)


def _front_pattern(start: datetime.date, duration: int) -> tuple[str, ...]:
    patterns = _FRONT_PATTERNS[duration]
    weights = _FRONT_PATTERN_WEIGHTS[duration]
    index = _weighted_pick(
        tuple((i, weight) for i, weight in enumerate(weights)),
        _digest_int(f"world-front-strength:{start.isoformat()}") % 100,
    )
    return patterns[index]


@lru_cache(maxsize=4096)
def _daily_weather_state(day: datetime.date) -> WeatherState:
    """返回某日的全服天气状态，包含锋面位置与轻重档。"""

    # 线上玩法从 2020 年后开始；更早日期也稳定映射，主要供旧存档和测试读取。
    if day < _FRONT_EPOCH:
        family = _weighted_pick(WORLD_WEATHER_WEIGHTS, _digest_int(f"world-old:{day}") % 100)
        intensity = "重" if _digest_int(f"world-old-strength:{day}") % 100 < 30 else "轻"
        name = WEATHER_FAMILIES[family][int(intensity == "重")]
        return WeatherState(day, family, intensity, name, day, 1, 1)

    start = _FRONT_EPOCH
    previous = ""
    while True:
        duration = _front_duration(start)
        family = _front_family(start, previous)
        end = start + datetime.timedelta(days=duration)
        if day < end:
            front_day = (day - start).days
            intensity = _front_pattern(start, duration)[front_day]
            name = WEATHER_FAMILIES[family][int(intensity == "重")]
            return WeatherState(day, family, intensity, name, start, front_day + 1, duration)
        previous = family
        start = end


def daily_weather_state(day: datetime.date | None = None) -> WeatherState:
    # 不缓存 None，避免常驻两年的机器人跨过午夜后仍拿到昨天的天气。
    return _daily_weather_state(day or datetime.date.today())


def daily_weather(day: datetime.date | None = None) -> str:
    return daily_weather_state(day).name


def tomorrow_weather(day: datetime.date | None = None) -> str:
    """内部结算可读取真实次日天气；普通天气界面不得直接展示它。"""

    day = day or datetime.date.today()
    return daily_weather(day + datetime.timedelta(days=1))


def weather_family(weather: str) -> str:
    weather = str(weather)
    for family, names in WEATHER_FAMILIES.items():
        if weather == family or weather in names:
            return family
    return "晴空"


def weather_intensity(weather: str) -> str:
    weather = str(weather)
    for names in WEATHER_FAMILIES.values():
        if weather == names[1]:
            return "重"
        if weather == names[0]:
            return "轻"
    return "轻"


def is_heavy_weather(weather: str) -> bool:
    return weather_intensity(weather) == "重"


def weather_station_level(housing: dict | None) -> int:
    """从既有房产与装修进度读取观风台等级，不覆盖原装修功能。"""

    housing = dict(housing or {})
    house_type = str(housing.get("type", ""))
    renovation = max(0, int(housing.get("renovation_level", 0) or 0))
    if house_type == "树顶木屋" and renovation >= 1:
        return 2 if renovation >= 2 else 1
    if house_type == "海滨灯塔" and renovation >= 1:
        return 3 if renovation >= 2 else 2
    return 0


def weather_station_level(housing: dict | None) -> int:
    """从既有房产与装修进度读取观风台等级，不覆盖原装修功能。"""

    housing = dict(housing or {})
    house_type = str(housing.get("type", ""))
    renovation = max(0, int(housing.get("renovation_level", 0) or 0))
    if house_type == "树顶木屋" and renovation >= 1:
        return 2 if renovation >= 2 else 1
    if house_type == "海滨灯塔" and renovation >= 1:
        return 3 if renovation >= 2 else 2
    return 0


def weather_icon(weather: str) -> str:
    return WEATHER_ICONS.get(str(weather), "🌙")


def weather_sensory_hint(weather: str) -> str:
    """只描述玩家当下能观察到的线索，不直接给出应对答案。"""

    return {
        "晴朗": "阳光落在灶台上，火苗安安稳稳地舔着锅底。",
        "烈日": "晒热的窗框烫着爪垫，连盐罐都暖得发干。",
        "细雨": "细雨敲着窗，锅边的水汽比平时更柔软。",
        "暴雨": "雨声压得很低，潮湿的风一阵阵挤进窗缝。",
        "和风": "窗帘轻轻鼓起，灶上的火苗也跟着晃了晃。",
        "狂风": "风把烟道吹得呜呜响，灶火总想往一边躲。",
        "薄雾": "雾气贴在玻璃上，蒸汽与香味都散得很慢。",
        "浓雾": "窗外只剩模糊的白，锅沿凝着一圈细密水珠。",
        "霜风": "清早的风带着霜意，铁锅摸上去凉得缩手。",
        "寒潮": "窗沿结着厚霜，连灶膛都迟迟暖不起来。",
        "暖热": "屋里暖得有些发闷，冰水杯沿很快沁出水珠。",
        "酷暑": "热气贴着屋檐不肯走，刚切开的果子都像要冒汗。",
        "远雷": "远处偶尔滚过低雷，碗柜里的瓷勺轻轻碰响。",
        "雷暴": "雷声就在屋顶上炸开，火光和雨幕一同晃动。",
        "涨潮": "海风带来湿润的咸味，远处的浪声比往日更近。",
        "风暴潮": "咸湿水汽拍上窗面，远处的浪一阵高过一阵。",
    }.get(str(weather), "窗外很安静，灶火轻轻晃着。")


def free_tomorrow_omen(day: datetime.date | None = None) -> str:
    """免费线索只给相邻可能性，不公开明日的真实天气。"""

    day = day or datetime.date.today()
    tomorrow = daily_weather_state(day + datetime.timedelta(days=1))
    family = tomorrow.family
    if family in {"降雨", "风势", "雷云", "潮汐"}:
        return "傍晚时，西边的云层仍旧压得很低。\n\n年年按住被吹乱的纸页：\n“明天大概还不安稳……可到底是风，还是雨，我也闻不准喵。”"
    if family in {"寒冷", "雾气"}:
        return "暮色一落，窗边的水汽就比平时凉了一些。\n\n年年用爪尖蹭了蹭玻璃：\n“明早也许会冷，或者只是雾赖着不走……先别急着押答案喵。”"
    return "晚霞在屋檐上停了很久，风里却还留着一点闷热。\n\n年年眯起眼嗅了嗅：\n“明天大概还算安稳，可会不会一下热起来，我可不替天空保证喵。”"


def forecast_weather(
    observer_id: str,
    station_owner_id: str,
    observed_day: datetime.date,
    station_level: int,
) -> dict:
    """生成一次稳定的次日观测。错误只会落到相邻天气家族。"""

    level = max(1, min(3, int(station_level)))
    target_day = observed_day + datetime.timedelta(days=1)
    actual = daily_weather_state(target_day)
    seed = f"weather-forecast:{observer_id}:{station_owner_id}:{observed_day.isoformat()}:{level}"
    family_correct = (_digest_int(seed + ":family") % 10_000) < int(FORECAST_FAMILY_ACCURACY[level] * 10_000)
    intensity_correct = (_digest_int(seed + ":intensity") % 10_000) < int(FORECAST_INTENSITY_ACCURACY[level] * 10_000)
    if family_correct:
        predicted_family = actual.family
    else:
        adjacent = FAMILY_ADJACENCY[actual.family]
        predicted_family = adjacent[_digest_int(seed + ":adjacent") % len(adjacent)]
    predicted_intensity = actual.intensity if intensity_correct else ("轻" if actual.intensity == "重" else "重")
    predicted_name = WEATHER_FAMILIES[predicted_family][int(predicted_intensity == "重")]
    return {
        "observed_date": observed_day.isoformat(),
        "target_date": target_day.isoformat(),
        "station_level": level,
        "predicted_family": predicted_family,
        "predicted_intensity": predicted_intensity,
        "predicted_name": predicted_name,
        "family_correct": family_correct,
        "intensity_correct": intensity_correct,
    }


def weather_order_omen(weather: str) -> str:
    """给明日料理订单使用的生活化线索，不公开具体菜名。"""

    family = weather_family(weather)
    return {
        "晴空": "订单板晒得暖暖的，墨迹没有偏向哪一种味道。",
        "降雨": "纸页带着水汽，客人似乎惦记着慢慢煨出的香气。",
        "风势": "纸页被吹得直响，留下的字却没有一点烟火气。",
        "雾气": "墨迹被雾洇开了，只剩一团迟迟不肯散去的热气。",
        "寒冷": "纸面冷得发硬，客人像是在惦记一口热乎的东西。",
        "炎热": "纸角被晒得发卷，淡淡果香留在墨迹旁边。",
        "雷云": "纸面随着远雷轻颤，潦草的字迹像是催着快些上桌。",
        "潮汐": "纸页带着海盐的气息，角落还粘着一粒细沙。",
    }.get(family, "订单板安安静静的，暂时看不出客人的心思。")
