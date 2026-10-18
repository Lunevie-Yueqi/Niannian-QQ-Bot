"""家园及关联玩法共用的成长规则。"""
from __future__ import annotations

import datetime
from collections import Counter
from typing import Any, Iterable, Mapping


RIFT_DISPLAY_CATALOG: dict[str, dict[str, Any]] = {
    "废都守卫微缩模型": {
        "floor": 5,
        "boss": "废都守卫",
        "comfort": 12,
        "cost": {
            "fish": 12_000,
            "items": {
                "遗落的星辉": 4,
                "破损的零件": 25,
                "混沌之核": 2,
            },
        },
        "description": "沉默守卫仍捧着那条没能送抵旧都的小鱼。灯亮时，它会朝家门而不是废墟站岗。",
    },
    "铁锈王座发条剧场": {
        "floor": 8,
        "boss": "铁锈之王",
        "comfort": 16,
        "cost": {
            "fish": 28_000,
            "items": {
                "遗落的星辉": 6,
                "机械齿轮": 30,
                "混沌之核": 6,
            },
        },
        "description": "每到整点，锈蚀王座便自行解体，再拼成一座守护小屋的发条城。",
    },
    "故障神谕悖论屏": {
        "floor": 12,
        "boss": "故障神谕",
        "comfort": 20,
        "cost": {
            "fish": 45_000,
            "items": {
                "遗落的星辉": 10,
                "机械齿轮": 30,
                "混沌催化剂": 4,
            },
        },
        "description": "屏幕每天显示一句自相矛盾的神谕；年年坚持认为其中三成都在预言晚饭。",
    },
    "熵增核心逆流仪": {
        "floor": 15,
        "boss": "熵增核心",
        "comfort": 24,
        "cost": {
            "fish": 65_000,
            "items": {
                "遗落的星辉": 14,
                "混沌之核": 25,
                "混沌催化剂": 5,
            },
        },
        "description": "一粒正在走向终结的微型宇宙，却在你们回家时倒流一秒——只为再看一次灯亮。",
    },
    "翡翠古树之灵投影": {
        "floor": 25,
        "boss": "翡翠古树之灵",
        "comfort": 32,
        "cost": {
            "fish": 90_000,
            "items": {
                "遗落的星辉": 20,
                "世界树的嫩芽": 1,
                "混沌催化剂": 5,
            },
        },
        "description": "翡翠枝影会在窗边落成一片不会枯萎的森林。孤独的古树终于有了会说“欢迎回来”的邻居。",
    },
    "镜界魅影双生镜": {
        "floor": 30,
        "boss": "镜界魅影",
        "comfort": 36,
        "cost": {
            "fish": 110_000,
            "items": {
                "遗落的星辉": 25,
                "梦境稳定剂": 15,
                "命运的丝线": 5,
            },
        },
        "description": "镜中倒影会晚半拍抬手，却永远学不会年年偷偷藏小鱼干时那一点心虚。",
    },
    "始源奇美拉法则模型": {
        "floor": 35,
        "boss": "始源奇美拉",
        "comfort": 42,
        "cost": {
            "fish": 150_000,
            "items": {
                "遗落的星辉": 35,
                "空白的创世页码": 1,
                "混沌催化剂": 12,
            },
        },
        "description": "无数可能性在透明模型里生灭，最终总会稳定成一只趴在灯下打盹的小兽。",
    },
    "未被书写的神·留白碑": {
        "floor": 50,
        "boss": "未被书写的神",
        "comfort": 55,
        "cost": {
            "fish": 240_000,
            "items": {
                "遗落的星辉": 50,
                "空白的创世页码": 2,
                "世界树的嫩芽": 2,
                "命运的丝线": 10,
            },
        },
        "description": "碑上没有胜者的名字，只留着一句尚未写完的话：故事承认你存在，余下的明天由你自己落笔。",
    },
}


FURNITURE_SETS: dict[str, dict[str, Any]] = {
    "猫猫日常": {
        "members": (
            "软绵绵的猫窝",
            "漂亮的猫碗",
            "年年的专属画框",
            "豪华猫爬架",
            "自动喂食机",
            "简易猫抓板",
            "一个完好的快递箱",
        ),
        "description": "把吃饭、打盹和等你回家都认真摆进同一个房间。",
        "identity": "入门与访客风格",
        "slot_strategy": "成员主要来自家园杂货铺，最容易凑齐；用较低的单件舒适度换取更稳定的访客机会。",
        "tiers": {
            3: "暖窝：生效舒适度额外提高12",
            5: "候客铃：每日访客到来的机会稍微提高",
            7: "长明灯：每日访客到来的机会进一步提高",
        },
    },
    "手作余温": {
        "members": (
            "年年的专属画框",
            "简易猫抓板",
            "鱼骨风铃",
            "自律清扫机器人",
            "一个完好的快递箱",
            "招财猫摆件",
            "软绵绵的猫窝",
        ),
        "description": "不必件件昂贵，只要还留着一起修补和布置时的温度。",
        "identity": "手作与家园工作风格",
        "slot_strategy": "材料制作与普通来源较多，成形较早；占用五至七格后换取更短的家园工作等待时间。",
        "tiers": {
            3: "掌心余温：生效舒适度额外提高12",
            5: "熟练搭档：家园工作等待时间缩短半小时",
            7: "心有灵犀：家园工作等待时间共缩短一小时",
        },
    },
    "机巧钟声": {
        "members": (
            "自动喂食机",
            "自律清扫机器人",
            "招财猫摆件",
            "废都守卫微缩模型",
            "铁锈王座发条剧场",
            "故障神谕悖论屏",
            "熵增核心逆流仪",
        ),
        "description": "让齿轮各司其职，也给偶尔偷懒的猫留一点余地。",
        "identity": "清洁与机械风格",
        "slot_strategy": "前三件容易取得，完整套装需要裂隙5—15层的四件投影；适合不想频繁清扫的家园。",
        "tiers": {
            3: "齿轮合奏：生效舒适度额外提高12",
            5: "自检回路：每日积灰速度减半",
            7: "精密轮转：每日积灰速度降至四分之一",
        },
    },
    "归巢星语": {
        "members": (
            "星之泪喷泉",
            "年年的专属画框",
            "鱼骨风铃",
            "翡翠古树之灵投影",
            "镜界魅影双生镜",
            "始源奇美拉法则模型",
            "未被书写的神·留白碑",
        ),
        "description": "走得再远，星光最后也会落在窗边那盏等你回来的灯上。",
        "identity": "占星选择风格",
        "slot_strategy": "前期只有三件常规家具，五件效果至少需要裂隙25层投影；七件是深层裂隙后的占星终局搭配。",
        "tiers": {
            3: "星灯入梦：生效舒适度额外提高12",
            5: "双星问路：占星时可从两种星兆中选择",
            7: "群星应答：占星时可在全部星兆中选择",
        },
    },
    "裂隙星海": {
        "members": tuple(RIFT_DISPLAY_CATALOG),
        "description": "把亲自走过的险路化作微光；每一件都只承认真实抵达过的脚步。",
        "identity": "裂隙收益与高舒适度风格",
        "slot_strategy": "八件投影中任选七件即可满套，不要求第50层投影；成本最高，但单件舒适度和裂隙联动也最高。",
        "tiers": {
            3: "倒影共鸣：生效舒适度额外提高12",
            5: "归途星屑：裂隙基础碎片提高5%",
            7: "时隙余响：家园工作等待时间缩短一小时",
        },
    },
    "旅途归巢": {
        "members": (
            "宠物药草暖炉",
            "云朵吊篮",
            "归航星灯",
            "以太观景窗",
            "织梦留声瓶",
            "审计纸鹤屏风",
            "漂流贝壳灯",
        ),
        "description": "把湖风、云影和裂隙尽头的微光，都带回有人等候的屋檐下。",
        "identity": "宠物照护与跨系统手作风格",
        "slot_strategy": "成员散落在家园工作、合成、钓鱼与裂隙所得之中；成形较慢，但能照顾生病的小家伙。",
        "tiers": {
            3: "归巢暖意：生效舒适度额外提高12",
            5: "暖炉守夜：照顾病中宠物时更容易稳定药性",
            7: "远路回声：暖炉守夜更稳，裂隙碎片也会多带回少许",
        },
    },
}

# 兼容仍从旧常量读取“默认主题”的代码；真正的套装计算由
# FURNITURE_SETS 完成，同一件家具可以出现在多个候选风格中，但玩家
# 同一时间只能选择一个风格生效。
FURNITURE_THEMES = {
    item: theme
    for theme, data in FURNITURE_SETS.items()
    for item in data["members"]
}


INFUSION_COSTS = {
    1: {"遗落的星辉": 6},
    2: {"遗落的星辉": 12},
    3: {"遗落的星辉": 20},
}
INFUSION_MULTIPLIERS = {0: 1.0, 1: 1.25, 2: 1.50, 3: 2.0}


def active_furniture(housing: Mapping[str, Any]) -> list[str]:
    values = list(housing.get("furniture") or [])
    return values[: max(0, int(housing.get("max_furniture_slots", 0)))]


def furniture_comfort(
    item_name: str,
    base_comfort: int,
    housing: Mapping[str, Any],
) -> int:
    level = int(dict(housing.get("furniture_infusions") or {}).get(item_name, 0))
    level = min(3, max(0, level))
    return int(round(int(base_comfort) * INFUSION_MULTIPLIERS[level]))


def furniture_set_counts(furniture: Iterable[str]) -> Counter[str]:
    # 套装要求的是不同家具，而不是同名物品的堆叠数量。这样普通快递箱
    # 无法靠塞满七个槽位直接顶替完整套装。
    active_names = {str(item) for item in furniture}
    return Counter({
        theme: len(active_names.intersection(data["members"]))
        for theme, data in FURNITURE_SETS.items()
    })


def furniture_set_focus(housing: Mapping[str, Any]) -> str:
    requested = str(housing.get("furniture_set_focus") or "")
    if requested in FURNITURE_SETS:
        return requested
    counts = furniture_set_counts(active_furniture(housing))
    # 旧数据没有风格字段时，只自动选择进度最高的一套；不再把多套奖励
    # 同时叠加。并列时保持目录顺序，保证结果稳定。
    return max(FURNITURE_SETS, key=lambda theme: counts[theme])


def furniture_set_progress(housing: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    counts = furniture_set_counts(active_furniture(housing))
    return {
        theme: {
            "count": int(counts[theme]),
            "thresholds": [
                threshold for threshold in (3, 5, 7)
                if counts[theme] >= threshold
            ],
            "members": tuple(data["members"]),
        }
        for theme, data in FURNITURE_SETS.items()
    }


def home_set_bonuses(housing: Mapping[str, Any]) -> dict[str, Any]:
    progress = furniture_set_progress(housing)
    focus = furniture_set_focus(housing)
    count = int(progress[focus]["count"])
    bonuses: dict[str, Any] = {
        "comfort_bonus": 0,
        "rift_fragment_multiplier": 1.0,
        "home_work_cooldown_reduction": 0,
        "visitor_chance_bonus": 0.0,
        "cleanliness_multiplier": 1.0,
        "stargazing_choices": 1,
        "pet_treatment_bonus": 0.0,
        "focus": focus,
        "active_sets": {
            focus: {
                "count": count,
                "thresholds": list(progress[focus]["thresholds"]),
            },
        },
        "set_progress": progress,
    }
    if count >= 3:
        bonuses["comfort_bonus"] = 12
    if focus == "猫猫日常":
        if count >= 5:
            bonuses["visitor_chance_bonus"] = 0.08
        if count >= 7:
            bonuses["visitor_chance_bonus"] = 0.16
    elif focus == "手作余温":
        if count >= 5:
            bonuses["home_work_cooldown_reduction"] = 1800
        if count >= 7:
            bonuses["home_work_cooldown_reduction"] = 3600
    elif focus == "机巧钟声":
        if count >= 5:
            bonuses["cleanliness_multiplier"] = 0.50
        if count >= 7:
            bonuses["cleanliness_multiplier"] = 0.25
    elif focus == "归巢星语":
        if count >= 5:
            bonuses["stargazing_choices"] = 2
        if count >= 7:
            bonuses["stargazing_choices"] = 4
    elif focus == "裂隙星海":
        if count >= 5:
            bonuses["rift_fragment_multiplier"] = 1.05
        if count >= 7:
            bonuses["home_work_cooldown_reduction"] = 3600
    elif focus == "旅途归巢":
        if count >= 5:
            bonuses["pet_treatment_bonus"] = 0.04
        if count >= 7:
            bonuses["pet_treatment_bonus"] = 0.07
            bonuses["rift_fragment_multiplier"] = 1.03
    if "rift_waystation_buff" in set(housing.get("unlocked_functions") or []):
        bonuses["rift_fragment_multiplier"] *= 1.03
    return bonuses


def active_stargazing_effect(
    housing: Mapping[str, Any],
    effect_id: str,
    *,
    today: str | None = None,
) -> bool:
    blessing = dict(housing.get("stargazing_blessing") or {})
    return (
        str(blessing.get("date", ""))
        == str(today or datetime.date.today().isoformat())
        and str(blessing.get("effect_id", "")) == str(effect_id)
    )
