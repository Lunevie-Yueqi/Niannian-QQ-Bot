"""裂隙牧场的纯规则与事务服务。

这个领域只接住裂隙战斗留下的“可收容窗口”，不改动原战斗的体力、
掉落、胜率、首通与隐藏发现。牧场资产、造物状态和玩家资产在同一
SQLite 事务中结算，避免离线生产、投喂与暴动同时发生时复制物品。
"""
from __future__ import annotations

import copy
import datetime
import json
import math
import random
import time
from collections import Counter
from contextlib import contextmanager
from typing import Any, Iterable, Mapping

from .farm_rules import CROPS, current_season


WORK_CYCLE_SECONDS = 4 * 60 * 60
MAX_OFFLINE_CYCLES = 6
CAPTURE_WINDOW_SECONDS = 30 * 60
MAX_FEED_CYCLES = 36.0

RANCH_OPEN_REQUIREMENT = {
    "floor": 5,
    "fish": 24_000,
    "items": {"机械齿轮": 6},
    "groups": (
        {
            "name": "裂隙封泥",
            "quantity": 60,
            "items": (
                "虚空残渣", "混沌之核", "破碎的梦境碎片", "遗落的星辉",
                "暗影晶体", "破损的零件",
            ),
        },
        {
            "name": "棚屋骨架",
            "quantity": 12,
            "items": (
                "一个完好的快递箱", "彩虹鳞片", "冰凉的鹅卵石",
                "一缕普通的红色毛线", "机械齿轮", "破损的零件",
            ),
        },
        {
            "name": "第一批储粮",
            "quantity": 24,
            "items": (
                "新鲜的鱼肉", "鲜美的蟹腿肉", "新鲜的蘑菇",
                "普通的野果", "“今天也要开心”小饼干", "小杂鱼",
                "肥美的鳗鱼片", "银光闪闪的鱼柳", "河豚的嫩肉",
                "晶莹剔透的虾球", "甜甜的山莓", "光之麦粒",
            ),
        },
    ),
}

CONTAINER_RECIPES = {
    "裂隙收容匣": {
        "fish": 600,
        "items": {
            "一个完好的快递箱": 1,
            "虚空残渣": 8,
            "破损的零件": 4,
            "机械齿轮": 1,
            "一缕普通的红色毛线": 1,
        },
        "capture_bonus": 0.0,
        "unlock_species": 0,
    },
    "星辉收容匣": {
        "fish": 1_500,
        "items": {
            "裂隙收容匣": 1,
            "遗落的星辉": 3,
            "破碎的梦境碎片": 5,
            "月光珍珠": 1,
            "混沌之核": 2,
            "破损的零件": 2,
        },
        "capture_bonus": 0.18,
        "unlock_species": 3,
    },
}

RANCH_LEVELS = {
    1: {"capacity": 3, "work_slots": 2},
    2: {
        "capacity": 5,
        "work_slots": 3,
        "fish": 45_000,
        "fragments": 1_500,
        "items": {
            "虚空残渣": 80,
            "破损的零件": 50,
            "机械齿轮": 20,
            "混沌之核": 20,
            "一个完好的快递箱": 16,
            "破碎的梦境碎片": 15,
            "“今天也要开心”小饼干": 12,
            "温顺的裂隙凝露": 12,
        },
    },
    3: {
        "capacity": 8,
        "work_slots": 5,
        "fish": 140_000,
        "fragments": 5_000,
        "items": {
            "虚空残渣": 180,
            "破损的零件": 120,
            "机械齿轮": 60,
            "混沌之核": 60,
            "一个完好的快递箱": 30,
            "破碎的梦境碎片": 45,
            "遗落的星辉": 30,
            "彩虹鳞片": 30,
            "温顺的裂隙凝露": 50,
        },
    },
    4: {
        "capacity": 12,
        "work_slots": 8,
        "fish": 360_000,
        "fragments": 15_000,
        "items": {
            "虚空残渣": 400,
            "破损的零件": 250,
            "机械齿轮": 150,
            "混沌之核": 150,
            "一个完好的快递箱": 60,
            "破碎的梦境碎片": 100,
            "遗落的星辉": 80,
            "彩虹鳞片": 80,
            "一缕普通的红色毛线": 40,
            "月光珍珠": 20,
            "“今天也要开心”小饼干": 40,
            "温顺的裂隙凝露": 160,
        },
    },
}

JOBS = {
    "drying": {"name": "鱼干风柜", "output": "小鱼干"},
    "assembly": {"name": "碎片拼装台", "output": "扭蛋碎片"},
    "mining": {"name": "裂隙矿井", "output": "随造物变化"},
    "farming": {"name": "星尘边田", "output": "当季农产"},
    "special": {"name": "凝露静室", "output": "温顺的裂隙凝露"},
}

JOB_ALIASES = {
    "鱼干": "drying",
    "鱼干风柜": "drying",
    "风柜": "drying",
    "碎片": "assembly",
    "扭蛋碎片": "assembly",
    "碎片拼装台": "assembly",
    "拼装": "assembly",
    "挖矿": "mining",
    "矿井": "mining",
    "裂隙矿井": "mining",
    "种地": "farming",
    "农田": "farming",
    "星尘边田": "farming",
    "凝露": "special",
    "特殊": "special",
    "凝露静室": "special",
    "休息": "",
    "歇着": "",
    "待命": "",
}

INTENSITIES = {
    "care": {
        "name": "轻手照料", "efficiency": 0.75, "input": 0.80,
        "resentment": -2.0, "loyalty": 0.8, "wear": 0.55,
    },
    "normal": {
        "name": "按时开工", "efficiency": 1.0, "input": 1.0,
        "resentment": 2.0, "loyalty": 0.0, "wear": 1.0,
    },
    "rush": {
        "name": "催灯赶工", "efficiency": 1.25, "input": 1.35,
        "resentment": 7.0, "loyalty": -0.8, "wear": 1.55,
    },
    "squeeze": {
        "name": "榨尽余光", "efficiency": 1.55, "input": 1.80,
        "resentment": 13.0, "loyalty": -2.0, "wear": 2.35,
    },
}

INTENSITY_ALIASES = {
    "轻手": "care",
    "照料": "care",
    "轻手照料": "care",
    "摸鱼": "care",
    "常规": "normal",
    "按时": "normal",
    "按时开工": "normal",
    "赶工": "rush",
    "催灯": "rush",
    "催灯赶工": "rush",
    "压榨": "squeeze",
    "榨尽": "squeeze",
    "榨尽余光": "squeeze",
}

# 年年的每一种现有心情都会真实影响当次离线结算。
MOOD_EFFECTS = {
    "开心": {"efficiency": 1.10, "resentment": -1.0, "incident": 0.00,
           "line": "年年一路哼着跑调的小曲，连拧螺丝都像在给你准备惊喜。"},
    "平静": {"efficiency": 1.00, "resentment": -1.0, "incident": 0.00,
           "line": "年年把每只爪印都记得整整齐齐，安静得只剩风柜转动声。"},
    "困倦": {"efficiency": 0.84, "resentment": 0.0, "incident": 0.00,
           "line": "年年抱着小本本点了好几次头，醒来还嘴硬说自己只是在数机器声。"},
    "烦躁": {"efficiency": 0.90, "resentment": 3.0, "incident": 0.18,
           "incident_resentment": 6,
           "line": "年年的尾巴把地面拍得啪啪响；有个倒霉蛋因为偷懒挨了她一记软爪。"},
    "好奇": {"efficiency": 1.08, "resentment": 0.0, "incident": 0.00,
           "line": "年年拆开半块护板研究了好久，居然真的让齿轮少空转了一圈。"},
    "伤感": {"efficiency": 0.88, "resentment": -2.0, "incident": 0.00,
           "line": "年年没有催谁，只把灯调暖了一点。她大概比谁都记得挨饿时的眼神。"},
    "得意": {"efficiency": 1.12, "resentment": 0.0, "incident": 0.00,
           "line": "年年踩着空木箱巡视了三圈，仿佛这座棚子已经写进了她的伟大传记。"},
    "慵懒": {"efficiency": 0.82, "resentment": -1.0, "incident": 0.00,
           "line": "年年瘫在账本上，只肯用尾巴尖给流水线打拍子。"},
    "不安": {"efficiency": 0.94, "resentment": -1.0, "incident": 0.00,
           "line": "每次机器一响，年年都会先回头确认你还在；安全闸倒是被她检查得格外仔细。"},
    "嫉妒": {"efficiency": 1.04, "resentment": 2.0, "incident": 0.10,
           "incident_resentment": 4,
           "line": "年年不许你夸别的家伙能干，硬是抱着账本和它们较了一整天的劲。"},
    "愤怒": {"efficiency": 1.15, "resentment": 5.0, "incident": 0.28,
           "incident_resentment": 9,
           "line": "年年把袖子一卷亲自追进工棚，产量是上去了，里面的低吼也明显多了。"},
    "撒娇": {"efficiency": 0.91, "resentment": -1.0, "incident": 0.00,
           "line": "年年总往门口看，显然监工是假，等你来陪她才是真。"},
    "满足": {"efficiency": 1.07, "resentment": -2.0, "incident": 0.00,
           "line": "吃饱的年年难得大方，把自己藏的小零嘴也分给了最安静的那一只。"},
    "期待": {"efficiency": 1.10, "resentment": 0.0, "incident": 0.00,
           "line": "年年早早擦亮了收获箱，尾巴尖每隔一会儿就去敲敲门，等你回来开箱。"},
}

# 投喂不是通用燃料。被收容后才会展示对应食谱，不提前泄露陌生造物。
DIETS = {
    "fish": {
        "小杂鱼": (0.50, 1.0, 0.4),
        "新鲜的鱼肉": (0.75, 1.2, 0.5),
        "滑溜溜的泥鳅段": (0.75, 1.3, 0.5),
        "银光闪闪的鱼柳": (0.85, 1.5, 0.6),
        "柔韧的鳝段": (0.85, 1.5, 0.6),
        "肥美的鳗鱼片": (1.00, 1.8, 0.7),
        "精选鲈鱼肉": (1.00, 1.8, 0.7),
        "晶莹剔透的虾球": (1.00, 1.8, 0.7),
        "河豚的嫩肉": (1.00, 2.0, 0.7),
        "料理·猫的报恩（烤鱼）": (2.0, 5.0, 2.0),
        "料理·盐烤秋刀鱼": (2.2, 6.0, 2.2),
    },
    "scrap": {
        "破损的零件": (0.50, 0.8, 0.2),
        "机械齿轮": (0.75, 1.2, 0.4),
        "虚空残渣": (0.50, 0.6, 0.1),
        "暗影晶体": (0.75, 1.0, 0.3),
        "一个完好的快递箱": (0.75, 1.2, 0.3),
        "冰凉的鹅卵石": (0.50, 0.8, 0.2),
        "一缕普通的红色毛线": (0.50, 1.0, 0.3),
        "被咬过的充电线": (0.50, 0.8, 0.2),
        "一个空的猫粮袋": (0.50, 0.8, 0.2),
        "超频核心": (1.50, 3.0, 1.0),
    },
    "greens": {
        "普通的野果": (0.50, 1.0, 0.4),
        "新鲜的蘑菇": (0.60, 1.0, 0.4),
        "甜甜的山莓": (0.50, 1.0, 0.4),
        "光之麦粒": (0.60, 1.2, 0.4),
        "金丝草": (0.80, 1.5, 0.6),
        "发光的蘑菇": (0.80, 1.5, 0.6),
        "水草": (0.50, 0.8, 0.3),
        "星露萝卜": (1.00, 2.0, 0.7),
        "暖阳番茄": (1.00, 2.0, 0.7),
        "月铃南瓜": (1.25, 2.5, 0.9),
        "料理·山珍野菌汤": (2.0, 5.0, 2.0),
    },
    "sweets": {
        "“今天也要开心”小饼干": (0.60, 1.5, 0.6),
        "猫爪饼干": (1.00, 3.0, 1.2),
        "甜甜的山莓": (0.50, 1.0, 0.4),
        "光之麦粒": (0.50, 1.0, 0.3),
        "野蜂蜜": (0.75, 1.8, 0.6),
        "料理·蜂蜜松饼": (2.0, 5.0, 2.0),
        "入口即化的猫爪果冻": (2.2, 6.0, 2.2),
    },
    "dream": {
        "破碎的梦境碎片": (0.60, 1.2, 0.3),
        "一滴凝固的眼泪": (0.75, 2.0, 0.6),
        "梦境稳定剂": (1.25, 4.0, 1.2),
        "料理·禅意安神茶": (2.2, 7.0, 2.5),
        "星海之露": (2.2, 6.0, 2.2),
    },
    "light": {
        "遗落的星辉": (0.75, 1.5, 0.5),
        "星之凝胶": (0.60, 1.2, 0.4),
        "彩虹鳞片": (0.60, 1.2, 0.4),
        "月光珍珠": (1.00, 2.5, 0.8),
        "猫神的祝福": (0.75, 2.0, 0.7),
        "装在瓶子里的星光": (1.50, 4.0, 1.4),
        "琉璃星光糖": (1.50, 4.5, 1.5),
        "星海之露": (2.2, 6.0, 2.2),
    },
    "meat": {
        "鲜美的蟹腿肉": (0.60, 1.2, 0.4),
        "多汁的兽肉": (0.60, 1.2, 0.4),
        "野猪肉": (0.75, 1.5, 0.5),
        "肥美的鹿肉": (0.90, 1.8, 0.7),
        "河豚的嫩肉": (0.75, 1.5, 0.5),
        "龙虾的精华": (1.00, 2.0, 0.8),
        "料理·蜜汁烤肉": (2.0, 5.0, 2.0),
        "料理·灵草鹿肉排": (2.4, 7.0, 2.8),
    },
}


def _species(
    name: str,
    temperament: str,
    story: str,
    aptitudes: Mapping[str, int],
    diet: str,
    craving: str,
    capture_rate: float,
    riot_power: int,
    mine_item: str = "虚空残渣",
    resentment_mod: float = 0.0,
) -> dict[str, Any]:
    return {
        "name": name,
        "temperament": temperament,
        "story": story,
        "aptitudes": dict(aptitudes),
        "diet": diet,
        "craving": craving,
        "capture_rate": float(capture_rate),
        "riot_power": int(riot_power),
        "mine_item": mine_item,
        "resentment_mod": float(resentment_mod),
    }


# 人形、具有清晰社会身份者、纯概念、神祇与无法稳定装匣的天体均不收容。
# 这里只列可收容者；未遇见、未拥有时，玩家界面不会遍历或展示这个表。
RANCH_SPECIES = {
    "flickering_glitch_sprite": _species(
        "闪烁的故障精怪", "贪玩·坐不住",
        "它会把拼错的碎片偷偷换个方向，再装作什么都没做。流水线停电时，往往也是它笑得最大声的时候。",
        {"assembly": 4, "special": 1}, "sweets", "猫爪饼干", 0.64, 28,
        resentment_mod=0.5,
    ),
    "aberrant_eye": _species(
        "畸变之眼", "警惕·讨厌背后有人",
        "它不需要转身就能同时盯住三条传送带。被夸奖时瞳孔会悄悄放大，但千万别说你看见了。",
        {"assembly": 2, "mining": 2, "special": 2}, "meat", "肥美的鹿肉", 0.55, 44,
        mine_item="暗影晶体", resentment_mod=1.0,
    ),
    "gluttonous_slime": _species(
        "贪食的虚空史莱姆", "贪吃·很好哄",
        "掉在地上的边角料都会被它舔得干干净净。年年一度怀疑它不是工人，而是一块会移动的洗碗布。",
        {"drying": 2, "farming": 3, "special": 1}, "greens", "月铃南瓜", 0.58, 48,
        resentment_mod=-1.0,
    ),
    "glitched_mimic": _species(
        "故障宝箱怪", "贪财·爱藏东西",
        "它能把一整箱零件吞进去再按尺寸吐出来。若怨气太重，它也会记得银行金库闻起来是什么味道。",
        {"assembly": 3, "mining": 2}, "scrap", "机械齿轮", 0.48, 66,
        mine_item="破损的零件", resentment_mod=1.0,
    ),
    "anxious_gear_swarm": _species(
        "焦躁的齿轮群", "焦急·集体行动",
        "三百多枚小齿轮永远觉得下一秒就要迟到。让它们拼装很快，让它们下班则需要年年拿扫帚逐个赶走。",
        {"assembly": 5, "mining": 2}, "scrap", "超频核心", 0.34, 176,
        mine_item="机械齿轮", resentment_mod=2.0,
    ),
    "echoing_nightmare": _species(
        "回响梦魇", "阴郁·怕温暖",
        "它会把工棚里的噪声吞进肚子，夜里再小声吐成别人的梦。暖灯能让它安静，也会让它别扭地躲远一点。",
        {"special": 4, "assembly": 2}, "dream", "料理·禅意安神茶", 0.38, 96,
        resentment_mod=1.0,
    ),
    "void_leviathan_larva": _species(
        "虚空利维坦的幼体", "黏人·胃口惊人",
        "还是幼体就已经能拖动整车矿石。它最信任喂饱自己的人，饿着时则会把能看见的木板都当成前菜。",
        {"drying": 3, "mining": 4}, "fish", "料理·盐烤秋刀鱼", 0.40, 92,
        mine_item="混沌之核", resentment_mod=1.5,
    ),
    "catnip_elemental": _species(
        "猫薄荷精", "热情·过分亲近年年",
        "它经过的土壤会变得松软，经过年年身边时则会引发一场尊严尽失的打滚事故。年年坚称那是战术翻滚。",
        {"farming": 5, "drying": 2, "special": 2}, "greens", "星露萝卜", 0.42, 88,
        resentment_mod=-1.0,
    ),
    "origami_dragon": _species(
        "折纸神龙", "骄傲·怕水",
        "纸翼能把风精确送进每一格风柜。下雨天它会躲进年年的帽子里，露出两只纸折的小角假装自己不存在。",
        {"drying": 4, "assembly": 3, "special": 2}, "sweets", "“今天也要开心”小饼干", 0.30, 168,
        resentment_mod=0.5,
    ),
    "ruined_capital_sentinel": _species(
        "废都守卫", "忠诚·只懂旧口令",
        "它会一丝不苟地搬运矿车，却总在不存在的城门前立正。年年每晚都对它说一句“今天守住啦”，它才肯坐下。",
        {"mining": 4, "assembly": 2}, "scrap", "机械齿轮", 0.36, 152,
        mine_item="混沌之核",
    ),
    "chrono_wasp": _species(
        "时之侵蚀者", "急性子·记仇",
        "它能从机器卡住的那一秒里偷出一点时间。若有人故意拖延放饭，它也会把那笔账记得比钟还准。",
        {"assembly": 4, "farming": 2, "special": 2}, "sweets", "料理·蜂蜜松饼", 0.31, 142,
        mine_item="机械齿轮", resentment_mod=1.5,
    ),
    "grief_harvester": _species(
        "悲伤收割者", "沉默·会替别人难过",
        "它挥镰时没有杀气，只会收走田里积着的坏梦。年年从不在它面前强装开心，因为它连藏起来的眼泪也看得见。",
        {"farming": 3, "special": 4}, "dream", "一滴凝固的眼泪", 0.30, 158,
        resentment_mod=0.5,
    ),
    "crystalline_cactoid": _species(
        "结晶仙人掌", "慢热·怕拥抱",
        "晒够星光后，刺尖会结出细小晶屑。年年给它做了“禁止突然抱抱”的木牌，主要是提醒她自己。",
        {"farming": 4, "mining": 4, "special": 2}, "light", "装在瓶子里的星光", 0.32, 180,
        mine_item="暗影晶体", resentment_mod=-0.5,
    ),
    "data_wraith": _species(
        "记忆的残响", "怀旧·容易走神",
        "它会沿着老旧线路重复早已结束的动作。若在旁边放一盏灯，它偶尔会记起自己不是必须永远工作。",
        {"assembly": 3, "special": 4}, "dream", "梦境稳定剂", 0.27, 208,
        resentment_mod=1.0,
    ),
    "obsidian_golem": _species(
        "黑曜石魔像", "可靠·反应很慢",
        "一拳能敲开最硬的矿壁，听懂“停手”却要半分钟。年年因此准备了三块牌子：慢点、停下、真的停下。",
        {"mining": 5, "special": 1}, "scrap", "机械齿轮", 0.26, 230,
        mine_item="遗落的星辉", resentment_mod=-0.5,
    ),
    "ink_stained_leviathan": _species(
        "墨涌巨兽", "文静·占地方",
        "墨触能同时照看几排幼苗，也会在偷懒时给年年的账本添满小鱼涂鸦。她嘴上生气，一张也没舍得撕。",
        {"farming": 4, "special": 4, "drying": 2}, "fish", "料理·猫的报恩（烤鱼）", 0.24, 238,
        resentment_mod=0.5,
    ),
    "starforged_guardian": _species(
        "星骸守护者", "克制·保护弱小",
        "它总把最重的矿车留给自己，休息时则站在矮小造物外侧挡风。过度压榨同伴会比压榨它自己更快惹怒它。",
        {"mining": 5, "assembly": 3, "special": 2}, "light", "遗落的星辉", 0.22, 300,
        mine_item="遗落的星辉", resentment_mod=0.5,
    ),
    "voracious_archive": _species(
        "贪噬书库", "博学·什么都想吃",
        "把操作手册塞进左边，它会从右边吐出一份更工整的版本；把年年的食谱塞进去，则会被她追着打三条走廊。",
        {"assembly": 4, "special": 3}, "dream", "梦境稳定剂", 0.22, 282,
        resentment_mod=1.0,
    ),
    "silent_watcher": _species(
        "寂静观测者", "寡言·极其专注",
        "它能连续几小时盯着同一枚螺丝，直到发现肉眼看不见的裂纹。年年和它比赛过不眨眼，输得眼泪汪汪。",
        {"assembly": 4, "mining": 3, "special": 3}, "light", "琉璃星光糖", 0.21, 290,
        mine_item="混沌之核",
    ),
    "paradox_engine": _species(
        "悖论机芯", "较真·讨厌错误答案",
        "它会同时尝试两种装法，再把失败的那一条时间线拧成废铁。效率惊人，脾气也像一份没有标准答案的考卷。",
        {"assembly": 5, "mining": 3, "special": 3}, "scrap", "超频核心", 0.18, 330,
        mine_item="混沌催化剂", resentment_mod=2.0,
    ),
    "sandman_of_shattered_dreams": _species(
        "碎梦沙人", "温吞·害怕铃声",
        "它筛过的土像月光一样细，最适合护住脆弱根须。破邪猫铃一响，它就会散成一地装睡的沙。",
        {"farming": 4, "special": 5}, "dream", "料理·禅意安神茶", 0.19, 336,
        resentment_mod=-0.5,
    ),
    "memory_devourer": _species(
        "记忆噬者", "健忘·本能护食",
        "它能从废料里嗅出残存能量，却经常忘记自己刚吃过饭。年年给它的食盆系了六个响铃，仍然防不住它装可怜。",
        {"mining": 3, "special": 5}, "dream", "梦境稳定剂", 0.17, 352,
        mine_item="混沌之核", resentment_mod=1.5,
    ),
    "reality_shredder": _species(
        "现实撕裂者", "凶猛·服从强者",
        "它的前爪能把矿层连同距离一起撕短。休息不足时，它也会尝试把围栏和银行之间的距离撕成零。",
        {"mining": 5, "drying": 3}, "meat", "料理·灵草鹿肉排", 0.15, 410,
        mine_item="混沌催化剂", resentment_mod=2.0,
    ),
    "nyan_02_omega": _species(
        "Nyan-02-Omega", "冷淡·暗中模仿年年",
        "它声称自己不理解猫科习惯，却会在年年伸懒腰后延迟零点三秒做出同样动作。两只都拒绝承认是谁学谁。",
        {"assembly": 5, "mining": 4, "special": 4}, "scrap", "超频核心", 0.13, 520,
        mine_item="遗落的星辉", resentment_mod=1.0,
    ),
    "moonlit_moth": _species(
        "月光蛾", "温柔·容易受惊",
        "翅粉落在幼苗上会变成淡淡月霜。它只肯在灯光柔和时工作，年年为此把最刺眼的灯泡全拧了下来。",
        {"farming": 4, "special": 5}, "light", "装在瓶子里的星光", 0.15, 560,
        resentment_mod=-1.0,
    ),
    "echoing_pixie": _species(
        "回声妖精", "话多·喜欢被夸",
        "它会把一句口令分给十几个回声，让整条流水线同时听见。若一天没被夸，回声就会故意学年年打喷嚏。",
        {"assembly": 4, "farming": 3, "special": 4}, "sweets", "入口即化的猫爪果冻", 0.14, 590,
        resentment_mod=0.5,
    ),
    "crystalline_scorpion": _species(
        "水晶蝎", "冷静·领地意识强",
        "晶螯能沿矿脉最细的纹路切开岩层。它不喜欢别人碰自己的矿车，连年年贴的小鱼贴纸也得先征得同意。",
        {"mining": 5, "assembly": 2, "special": 3}, "meat", "料理·蜜汁烤肉", 0.12, 650,
        mine_item="以太碎片", resentment_mod=1.0,
    ),
    "deepdream_jellyfish": _species(
        "深梦水母", "梦游·没有时间观念",
        "触须会在半梦半醒间凝出露珠。它常把下班铃当作开工铃，年年只能举着枕头把它慢慢赶回水池。",
        {"special": 5, "farming": 3}, "dream", "星海之露", 0.11, 690,
        resentment_mod=-0.5,
    ),
    "guardian_drake": _species(
        "星穹守护幼龙", "护短·自尊心很强",
        "它能背起整车矿石，却会把最柔软的翅根留给年年躲雨。伤害牧场里的弱小同伴，会让它第一个撞开围栏。",
        {"mining": 5, "drying": 4, "special": 4}, "meat", "料理·灵草鹿肉排", 0.09, 820,
        mine_item="遗落的星辉", resentment_mod=0.5,
    ),
    "primordial_chimera": _species(
        "始源奇美拉", "多变·三颗脑袋各有主意",
        "一颗头挖矿，一颗头看风柜，最后一颗专门和年年吵今天吃什么。它不是效率最高的那个，却一定是工棚最热闹的那个。",
        {"mining": 5, "drying": 5, "farming": 3, "special": 4}, "meat", "料理·灵草鹿肉排", 0.08, 920,
        mine_item="混沌催化剂", resentment_mod=2.0,
    ),
    "moonshadow_moth": _species(
        "月影魂蝶", "安静·厌恶强光",
        "它会把影子铺在幼苗根部，替它们挡住过盛星光。只有年年压低声音讲故事时，它才肯落在窗框上休息。",
        {"farming": 5, "special": 5}, "dream", "料理·禅意安神茶", 0.10, 960,
        resentment_mod=-1.0,
    ),
    "starlight_elemental": _species(
        "星光元素", "坦率·藏不住情绪",
        "高兴时它会亮得整间棚子不用点灯，生气时也会红得像警报。想知道它会不会暴动，抬头看一眼就够了。",
        {"special": 5, "assembly": 4, "farming": 3}, "light", "琉璃星光糖", 0.09, 980,
        resentment_mod=0.5,
    ),
    "runic_guardian": _species(
        "符文巨像", "守序·命令必须说清楚",
        "它会严格执行每一个字，包括年年气急时喊出的“都给我停下”。那次整座牧场停工半天，谁也没敢先笑。",
        {"mining": 5, "assembly": 5}, "scrap", "超频核心", 0.075, 1_020,
        mine_item="工匠的秘典", resentment_mod=0.5,
    ),
    "sands_of_time_wyrm": _species(
        "时之沙虫", "古怪·喜欢把饭留到昨天吃",
        "它钻过的矿道会短暂跳过几分钟。喂食记录因此经常先出现“吃完”，过一会儿才补上“开饭”。",
        {"mining": 5, "special": 5}, "meat", "料理·灵草鹿肉排", 0.065, 1_080,
        mine_item="命运的丝线", resentment_mod=1.5,
    ),
}


_FACILITY_CURRENCIES = {
    2: {"fish": 30_000, "fragments": 1_000},
    3: {"fish": 90_000, "fragments": 3_500},
    4: {"fish": 240_000, "fragments": 10_000},
}

FACILITY_UPGRADE_COSTS = {
    "drying": {
        2: {"items": {
            "新鲜的鱼肉": 30, "鲜美的蟹腿肉": 12, "肥美的鳗鱼片": 6,
            "破损的零件": 20, "虚空残渣": 40, "一个完好的快递箱": 8,
        }},
        3: {"items": {
            "新鲜的鱼肉": 80, "鲜美的蟹腿肉": 30, "肥美的鳗鱼片": 15,
            "银光闪闪的鱼柳": 20, "破损的零件": 60,
            "虚空残渣": 100, "一个完好的快递箱": 20,
        }},
        4: {"items": {
            "新鲜的鱼肉": 200, "鲜美的蟹腿肉": 80, "肥美的鳗鱼片": 40,
            "银光闪闪的鱼柳": 60, "晶莹剔透的虾球": 60,
            "破损的零件": 150, "虚空残渣": 250,
            "一个完好的快递箱": 50,
        }},
    },
    "assembly": {
        2: {"items": {
            "一个完好的快递箱": 12, "虚空残渣": 40,
            "破损的零件": 40, "机械齿轮": 15,
            "一缕普通的红色毛线": 10, "冰凉的鹅卵石": 10,
        }},
        3: {"items": {
            "一个完好的快递箱": 30, "虚空残渣": 120,
            "破损的零件": 100, "机械齿轮": 45,
            "一缕普通的红色毛线": 25, "冰凉的鹅卵石": 30,
        }},
        4: {"items": {
            "一个完好的快递箱": 80, "虚空残渣": 300,
            "破损的零件": 250, "机械齿轮": 120,
            "一缕普通的红色毛线": 60, "冰凉的鹅卵石": 80,
            "彩虹鳞片": 80,
        }},
    },
    "mining": {
        2: {"items": {
            "虚空残渣": 60, "破损的零件": 35, "混沌之核": 15,
            "机械齿轮": 12, "冰凉的鹅卵石": 10,
        }},
        3: {"items": {
            "虚空残渣": 180, "破损的零件": 100, "混沌之核": 50,
            "机械齿轮": 40, "冰凉的鹅卵石": 30,
            "破碎的梦境碎片": 30,
        }},
        4: {"items": {
            "虚空残渣": 450, "破损的零件": 260, "混沌之核": 140,
            "机械齿轮": 110, "冰凉的鹅卵石": 80,
            "破碎的梦境碎片": 90, "遗落的星辉": 45,
        }},
    },
    "farming": {
        2: {"items": {
            "新鲜的蘑菇": 30, "普通的野果": 25, "甜甜的山莓": 15,
            "光之麦粒": 12, "金丝草": 5, "破损的零件": 20,
        }},
        3: {"items": {
            "新鲜的蘑菇": 80, "普通的野果": 60, "甜甜的山莓": 35,
            "光之麦粒": 30, "金丝草": 15, "生长化肥": 20,
            "破损的零件": 60,
        }},
        4: {"items": {
            "新鲜的蘑菇": 200, "普通的野果": 150, "甜甜的山莓": 90,
            "光之麦粒": 80, "金丝草": 40, "生长化肥": 60,
            "发光的蘑菇": 60, "破损的零件": 150,
        }},
    },
    "special": {
        2: {"items": {
            "破碎的梦境碎片": 20, "遗落的星辉": 12, "月光珍珠": 6,
            "彩虹鳞片": 15, "星之凝胶": 8, "破损的零件": 20,
        }},
        3: {"items": {
            "破碎的梦境碎片": 55, "遗落的星辉": 35, "月光珍珠": 15,
            "彩虹鳞片": 45, "星之凝胶": 25, "混沌之核": 30,
            "破损的零件": 60,
        }},
        4: {"items": {
            "破碎的梦境碎片": 140, "遗落的星辉": 90, "月光珍珠": 40,
            "彩虹鳞片": 120, "星之凝胶": 60, "混沌之核": 90,
            "猫神的祝福": 60, "破损的零件": 150,
        }},
    },
}

for _job_costs in FACILITY_UPGRADE_COSTS.values():
    for _level, _cost in _job_costs.items():
        _cost.update(_FACILITY_CURRENCIES[_level])


STABILITY_MATERIALS = (
    "虚空残渣", "混沌之核", "破碎的梦境碎片", "遗落的星辉",
    "暗影晶体", "破损的零件", "彩虹鳞片",
)

FISH_WORK_MATERIALS = (
    "新鲜的鱼肉", "鲜美的蟹腿肉", "滑溜溜的泥鳅段",
    "银光闪闪的鱼柳", "柔韧的鳝段", "肥美的鳗鱼片",
    "精选鲈鱼肉", "晶莹剔透的虾球", "河豚的嫩肉",
    "龙虾的精华", "Q弹的虾仁", "小杂鱼",
)

STRUCTURE_WORK_MATERIALS = (
    "一个完好的快递箱", "机械齿轮", "破损的零件",
    "一缕普通的红色毛线", "冰凉的鹅卵石", "彩虹鳞片",
    "破渔网", "水草", "一个空的猫粮袋", "被咬过的充电线",
)

FARM_WORK_MATERIALS = (
    "新鲜的蘑菇", "普通的野果", "甜甜的山莓", "光之麦粒",
    "金丝草", "发光的蘑菇", "水草", "生长化肥",
    "猫薄荷幼苗", "神秘的种子",
)

MYSTIC_WORK_MATERIALS = (
    "破碎的梦境碎片", "混沌之核", "遗落的星辉", "彩虹鳞片",
    "星之凝胶", "月光珍珠", "暗影晶体", "混沌催化剂",
    "猫神的祝福", "一滴凝固的眼泪",
)

MINING_TOOL_MATERIALS = (
    "机械齿轮", "奇怪的矿石", "冰凉的鹅卵石", "破损的零件",
    "一个完好的快递箱", "虚空残渣",
)

WORK_ORDER_REQUIREMENTS = {
    "drying": {
        "fixed": {"破损的零件": 1},
        "groups": ((STABILITY_MATERIALS, 1), (FISH_WORK_MATERIALS, 1)),
    },
    "assembly": {
        "fixed": {"破损的零件": 1},
        "groups": ((STABILITY_MATERIALS, 1), (STRUCTURE_WORK_MATERIALS, 1)),
    },
    "mining": {
        "fixed": {"破损的零件": 1},
        "groups": ((STABILITY_MATERIALS, 1), (MINING_TOOL_MATERIALS, 1)),
    },
    "farming": {
        "fixed": {"破损的零件": 1},
        "groups": ((STABILITY_MATERIALS, 1), (FARM_WORK_MATERIALS, 2)),
    },
    "special": {
        "fixed": {"破损的零件": 1},
        "groups": ((STABILITY_MATERIALS, 1), (MYSTIC_WORK_MATERIALS, 2)),
    },
}

SAME_JOB_DIMINISHING = (1.0, 0.75, 0.55, 0.40, 0.30, 0.25, 0.20, 0.15)

JOB_DAILY_CAPS = {
    "drying": 3_200,
    "assembly": 12,
    "farming": 24,
    "special": 30,
}

MINING_DAILY_CAPS = {
    "机械齿轮": 2,
    "混沌之核": 2,
    "遗落的星辉": 1,
    "混沌催化剂": 1,
    "命运的丝线": 1,
    "工匠的秘典": 1,
    "以太碎片": 2,
}

RARE_MINING_RULES = {
    "机械齿轮": {"chance": 0.18, "cap": 2},
    "混沌之核": {"chance": 0.12, "cap": 2},
    "遗落的星辉": {"chance": 0.08, "cap": 1},
    "混沌催化剂": {"chance": 0.03, "cap": 1},
    "命运的丝线": {"chance": 0.012, "cap": 1},
    "工匠的秘典": {"chance": 0.006, "cap": 1},
    "以太碎片": {"chance": 0.10, "cap": 2},
}

MEMORY_DUPLICATE_MATERIALS = (
    "一张模糊的照片", "褪色的猫咪项圈", "一串数字ID卡",
    "褪色的合影", "年年的“杰作”",
)

MEMORY_PROJECTS = {
    1: {
        "name": "旧相框",
        "fish": 6_000,
        "memory_pieces": 6,
        "items": {
            "一个完好的快递箱": 3,
            "一缕普通的红色毛线": 3,
        },
    },
    2: {
        "name": "记忆走廊",
        "fish": 18_000,
        "memory_pieces": 14,
        "items": {
            "一个完好的快递箱": 8,
            "一缕普通的红色毛线": 8,
            "破碎的梦境碎片": 6,
        },
    },
    3: {
        "name": "暖灯角",
        "fish": 30_000,
        "memory_pieces": 24,
        "items": {
            "一个完好的快递箱": 12,
            "“今天也要开心”小饼干": 10,
            "破碎的梦境碎片": 12,
            "遗落的星辉": 6,
        },
    },
}


def resolve_job(value: str) -> str | None:
    raw = str(value).strip()
    if raw in JOBS or raw == "":
        return raw
    return JOB_ALIASES.get(raw)


def resolve_intensity(value: str) -> str | None:
    raw = str(value).strip()
    if raw in INTENSITIES:
        return raw
    return INTENSITY_ALIASES.get(raw)


def known_species(monster_id: str) -> bool:
    return str(monster_id) in RANCH_SPECIES


def diet_for_species(species_id: str) -> dict[str, tuple[float, float, float]]:
    species = RANCH_SPECIES[str(species_id)]
    return copy.deepcopy(DIETS[species["diet"]])


def _decode(raw: Any, fallback: Any) -> Any:
    if raw is None:
        return copy.deepcopy(fallback)
    if isinstance(raw, (dict, list)):
        return copy.deepcopy(raw)
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return copy.deepcopy(fallback)
    return value


def _plan_adaptive_materials(
    inventory: Mapping[str, int],
    *,
    fixed: Mapping[str, int] | None = None,
    groups: Iterable[tuple[Iterable[str], int]] = (),
    reserves: Mapping[str, int] | None = None,
) -> tuple[Counter, list[dict[str, Any]]]:
    """优先消耗符合条件的大堆材料，保留受保护物品的最后一份。"""
    working = Counter({
        str(name): max(0, int(quantity))
        for name, quantity in inventory.items()
    })
    protected = Counter({
        str(name): max(0, int(quantity))
        for name, quantity in dict(reserves or {}).items()
    })
    consumed = Counter()
    missing: list[dict[str, Any]] = []

    for item_name, quantity in dict(fixed or {}).items():
        item_name = str(item_name)
        quantity = max(0, int(quantity))
        available = max(0, working[item_name] - protected[item_name])
        taken = min(available, quantity)
        if taken:
            working[item_name] -= taken
            consumed[item_name] += taken
        if taken < quantity:
            missing.append({
                "type": "fixed",
                "name": item_name,
                "quantity": quantity - taken,
            })

    for pool, quantity in groups:
        pool = tuple(dict.fromkeys(str(name) for name in pool))
        quantity = max(0, int(quantity))
        taken = 0
        for _ in range(quantity):
            candidates = [
                (working[name] - protected[name], -index, name)
                for index, name in enumerate(pool)
                if working[name] > protected[name]
            ]
            if not candidates:
                break
            _, _, chosen = max(candidates)
            working[chosen] -= 1
            consumed[chosen] += 1
            taken += 1
        if taken < quantity:
            missing.append({
                "type": "group",
                "items": pool,
                "quantity": quantity - taken,
            })
    return consumed, missing


class RiftRanchService:
    """复用 SQLiteStore 连接，使玩家与牧场状态一起提交。"""

    def __init__(self, store: Any, known_columns: Iterable[str]):
        self.store = store
        self.connection = store.connection
        self.known_columns = set(known_columns)
        self._migrate()

    def _migrate(self) -> None:
        with self.store._lock, self.connection:
            self.connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS rift_ranch_profiles (
                    user_id TEXT PRIMARY KEY,
                    level INTEGER NOT NULL DEFAULT 1,
                    durability INTEGER NOT NULL DEFAULT 100,
                    facilities TEXT NOT NULL DEFAULT '{}',
                    warehouse TEXT NOT NULL DEFAULT '{}',
                    wear_progress REAL NOT NULL DEFAULT 0,
                    capture_pity INTEGER NOT NULL DEFAULT 0,
                    capture_pity_by_species TEXT NOT NULL DEFAULT '{}',
                    capture_count INTEGER NOT NULL DEFAULT 0,
                    known_species TEXT NOT NULL DEFAULT '[]',
                    daily_output_date TEXT NOT NULL DEFAULT '',
                    daily_outputs TEXT NOT NULL DEFAULT '{}',
                    memory_level INTEGER NOT NULL DEFAULT 0,
                    opened_at REAL NOT NULL,
                    last_event TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS rift_ranch_creatures (
                    creature_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    species_id TEXT NOT NULL,
                    nickname TEXT NOT NULL DEFAULT '',
                    level INTEGER NOT NULL DEFAULT 1,
                    work_exp INTEGER NOT NULL DEFAULT 0,
                    job TEXT NOT NULL DEFAULT '',
                    intensity TEXT NOT NULL DEFAULT 'normal',
                    resentment REAL NOT NULL DEFAULT 8,
                    loyalty REAL NOT NULL DEFAULT 50,
                    feed_cycles REAL NOT NULL DEFAULT 0,
                    progress TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'idle',
                    last_tick REAL NOT NULL,
                    captured_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rift_ranch_creatures_user
                    ON rift_ranch_creatures(user_id, creature_id);
                CREATE TABLE IF NOT EXISTS rift_capture_windows (
                    user_id TEXT PRIMARY KEY,
                    monster_id TEXT NOT NULL,
                    floor INTEGER NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS rift_ranch_ledger (
                    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_rift_ranch_ledger_user
                    ON rift_ranch_ledger(user_id, entry_id);
                """
            )
            profile_columns = {
                str(row[1])
                for row in self.connection.execute(
                    "PRAGMA table_info(rift_ranch_profiles)"
                ).fetchall()
            }
            migrations = {
                "capture_pity_by_species":
                    "TEXT NOT NULL DEFAULT '{}'",
                "known_species":
                    "TEXT NOT NULL DEFAULT '[]'",
                "daily_output_date":
                    "TEXT NOT NULL DEFAULT ''",
                "daily_outputs":
                    "TEXT NOT NULL DEFAULT '{}'",
                "memory_level":
                    "INTEGER NOT NULL DEFAULT 0",
            }
            for column_name, declaration in migrations.items():
                if column_name not in profile_columns:
                    self.connection.execute(
                        f"ALTER TABLE rift_ranch_profiles "
                        f"ADD COLUMN {column_name} {declaration}"
                    )

    @contextmanager
    def _transaction(self):
        with self.store._lock:
            owns_transaction = not self.connection.in_transaction
            if owns_transaction:
                self.connection.execute("BEGIN IMMEDIATE")
            try:
                yield
                if owns_transaction:
                    self.connection.commit()
            except Exception:
                if owns_transaction:
                    self.connection.rollback()
                raise

    @contextmanager
    def _settled_action(
        self,
        user_id: str,
        mood: str,
        *,
        now: float,
        rng: random.Random | Any,
    ):
        """操作被拒绝时仍保留已经经过的牧场时间。先结算再创建保存点，校验失败只回滚本次操作，已发生的产出、磨损、暴动与盗窃仍由外层事务提交。"""
        caught: tuple[Exception, Any] | None = None
        with self._transaction():
            settlement = self._settle_locked(
                str(user_id), str(mood), now=float(now), rng=rng
            )
            self.connection.execute("SAVEPOINT rift_ranch_requested_action")
            try:
                yield settlement
            except Exception as error:
                caught = (error, error.__traceback__)
                self.connection.execute(
                    "ROLLBACK TO SAVEPOINT rift_ranch_requested_action"
                )
                self.connection.execute(
                    "RELEASE SAVEPOINT rift_ranch_requested_action"
                )
            else:
                self.connection.execute(
                    "RELEASE SAVEPOINT rift_ranch_requested_action"
                )
        if caught is not None:
            error, traceback = caught
            raise error.with_traceback(traceback)

    def _profile_row(self, user_id: str):
        return self.connection.execute(
            "SELECT * FROM rift_ranch_profiles WHERE user_id=?", (str(user_id),)
        ).fetchone()

    def _profile_dict(self, row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        result["facilities"] = _decode(result.get("facilities"), {})
        result["warehouse"] = _decode(result.get("warehouse"), {})
        result["capture_pity_by_species"] = _decode(
            result.get("capture_pity_by_species"), {}
        )
        result["known_species"] = _decode(result.get("known_species"), [])
        result["daily_outputs"] = _decode(result.get("daily_outputs"), {})
        return result

    def _creature_dict(self, row: Any) -> dict[str, Any]:
        result = dict(row)
        result["progress"] = _decode(result.get("progress"), {})
        result["species"] = copy.deepcopy(RANCH_SPECIES.get(result["species_id"], {}))
        return result

    def _creatures(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM rift_ranch_creatures WHERE user_id=? ORDER BY creature_id",
            (str(user_id),),
        ).fetchall()
        return [self._creature_dict(row) for row in rows]

    def _creature(self, user_id: str, creature_id: int) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM rift_ranch_creatures WHERE user_id=? AND creature_id=?",
            (str(user_id), int(creature_id)),
        ).fetchone()
        return self._creature_dict(row) if row else None

    def _save_profile(self, user_id: str, profile: Mapping[str, Any]) -> None:
        self.connection.execute(
            "UPDATE rift_ranch_profiles SET level=?,durability=?,facilities=?,"
            "warehouse=?,wear_progress=?,capture_pity=?,capture_pity_by_species=?,"
            "capture_count=?,known_species=?,daily_output_date=?,daily_outputs=?,"
            "memory_level=?,last_event=? "
            "WHERE user_id=?",
            (
                int(profile["level"]),
                max(0, min(100, int(profile["durability"]))),
                json.dumps(profile.get("facilities", {}), ensure_ascii=False),
                json.dumps(profile.get("warehouse", {}), ensure_ascii=False),
                float(profile.get("wear_progress", 0.0)),
                int(profile.get("capture_pity", 0)),
                json.dumps(
                    profile.get("capture_pity_by_species", {}),
                    ensure_ascii=False,
                ),
                int(profile.get("capture_count", 0)),
                json.dumps(profile.get("known_species", []), ensure_ascii=False),
                str(profile.get("daily_output_date", "")),
                json.dumps(profile.get("daily_outputs", {}), ensure_ascii=False),
                max(0, int(profile.get("memory_level", 0))),
                str(profile.get("last_event", "")),
                str(user_id),
            ),
        )

    def _save_creature(self, creature: Mapping[str, Any]) -> None:
        self.connection.execute(
            "UPDATE rift_ranch_creatures SET nickname=?,level=?,work_exp=?,job=?,"
            "intensity=?,resentment=?,loyalty=?,feed_cycles=?,progress=?,status=?,"
            "last_tick=? WHERE creature_id=? AND user_id=?",
            (
                str(creature.get("nickname", "")),
                int(creature.get("level", 1)),
                int(creature.get("work_exp", 0)),
                str(creature.get("job", "")),
                str(creature.get("intensity", "normal")),
                float(creature.get("resentment", 0)),
                float(creature.get("loyalty", 50)),
                float(creature.get("feed_cycles", 0)),
                json.dumps(creature.get("progress", {}), ensure_ascii=False),
                str(creature.get("status", "idle")),
                float(creature.get("last_tick", time.time())),
                int(creature["creature_id"]),
                str(creature["user_id"]),
            ),
        )

    def _ledger(self, user_id: str, event_type: str, payload: Mapping[str, Any]) -> None:
        self.connection.execute(
            "INSERT INTO rift_ranch_ledger(user_id,event_type,payload) VALUES (?,?,?)",
            (
                str(user_id), str(event_type),
                json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")),
            ),
        )

    def _attribute(self, user_id: str, key: str, default: Any = None) -> Any:
        row = self.connection.execute(
            "SELECT value FROM user_attributes WHERE user_id=? AND attribute_key=?",
            (str(user_id), str(key)),
        ).fetchone()
        return _decode(row[0], default) if row else copy.deepcopy(default)

    def _asset_change(
        self,
        user_id: str,
        *,
        consume_items: Mapping[str, int] | None = None,
        grant_items: Mapping[str, int] | None = None,
        fish_delta: int = 0,
        fragments_delta: int = 0,
        shards_delta: int = 0,
        bank_delta: int = 0,
        reason: str,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        row = self.connection.execute(
            "SELECT fish_count,bank_savings FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if row is None:
            raise LookupError("player missing")
        fish_before = int(row[0] or 0)
        bank = _decode(row[1], {})
        bank_before = int(bank.get("balance", 0))
        fragments_before = int(self._attribute(user_id, "rift_fragments", 0) or 0)
        shards_before = int(self._attribute(user_id, "gacha_shards", 0) or 0)
        inventory = self.store.get_inventory(user_id)
        after_inventory = list(inventory)

        for item_name, quantity in dict(consume_items or {}).items():
            quantity = max(0, int(quantity))
            if after_inventory.count(str(item_name)) < quantity:
                raise ValueError(f"insufficient item: {item_name}")
            for _ in range(quantity):
                after_inventory.remove(str(item_name))
        for item_name, quantity in dict(grant_items or {}).items():
            quantity = max(0, int(quantity))
            after_inventory.extend([str(item_name)] * quantity)

        fish_after = fish_before + int(fish_delta)
        fragments_after = fragments_before + int(fragments_delta)
        shards_after = shards_before + int(shards_delta)
        bank_after = bank_before + int(bank_delta)
        if min(fish_after, fragments_after, shards_after, bank_after) < 0:
            raise ValueError("insufficient currency")

        payload: dict[str, Any] = {}
        if after_inventory != inventory:
            payload["inventory"] = after_inventory
        if fish_after != fish_before:
            payload["fish_count"] = fish_after
        if fragments_after != fragments_before:
            payload["rift_fragments"] = fragments_after
        if shards_after != shards_before:
            payload["gacha_shards"] = shards_after
        if bank_after != bank_before:
            bank["balance"] = bank_after
            payload["bank_savings"] = bank
        if payload:
            self.store.update_player(user_id, payload, self.known_columns)

        self._ledger(user_id, reason, {
            "consume_items": dict(consume_items or {}),
            "grant_items": dict(grant_items or {}),
            "fish_delta": int(fish_delta),
            "fragments_delta": int(fragments_delta),
            "shards_delta": int(shards_delta),
            "bank_delta": int(bank_delta),
        })
        return {
            "inventory": after_inventory,
            "fish_count": fish_after,
            "rift_fragments": fragments_after,
            "gacha_shards": shards_after,
            "bank_balance": bank_after,
        }

    def is_open(self, user_id: str) -> bool:
        with self.store._lock:
            return self._profile_row(str(user_id)) is not None

    def _inventory_counts(self, user_id: str) -> Counter:
        return Counter(str(name) for name in self.store.get_inventory(str(user_id)))

    def _plan_open_materials(
        self, user_id: str
    ) -> tuple[Counter, list[dict[str, Any]]]:
        groups = tuple(
            (
                tuple(group["items"]),
                int(group["quantity"]),
            )
            for group in RANCH_OPEN_REQUIREMENT["groups"]
        )
        return _plan_adaptive_materials(
            self._inventory_counts(user_id),
            fixed=RANCH_OPEN_REQUIREMENT["items"],
            groups=groups,
        )

    def preview_open_ranch(self, user_id: str) -> dict[str, Any]:
        user_id = str(user_id)
        with self.store._lock:
            row = self.connection.execute(
                "SELECT fish_count FROM users WHERE id=?", (user_id,)
            ).fetchone()
            if row is None:
                raise LookupError("player missing")
            floor = int(self._attribute(user_id, "rift_floor", 0) or 0)
            consumed, missing = self._plan_open_materials(user_id)
            fish_count = int(row[0] or 0)
            return {
                "already_open": self._profile_row(user_id) is not None,
                "floor": floor,
                "floor_required": int(RANCH_OPEN_REQUIREMENT["floor"]),
                "fish": fish_count,
                "fish_required": int(RANCH_OPEN_REQUIREMENT["fish"]),
                "consume_items": dict(consumed),
                "missing": missing,
                "ready": (
                    floor >= int(RANCH_OPEN_REQUIREMENT["floor"])
                    and fish_count >= int(RANCH_OPEN_REQUIREMENT["fish"])
                    and not missing
                ),
            }

    def record_capture_opportunity(
        self, user_id: str, monster_id: str, floor: int, *, now: float | None = None
    ) -> dict[str, Any]:
        monster_id = str(monster_id)
        if monster_id not in RANCH_SPECIES:
            return {"catchable": False}
        now = float(now or time.time())
        with self._transaction():
            self.connection.execute(
                "INSERT INTO rift_capture_windows(user_id,monster_id,floor,expires_at,created_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "monster_id=excluded.monster_id,floor=excluded.floor,"
                "expires_at=excluded.expires_at,created_at=excluded.created_at",
                (
                    str(user_id), monster_id, int(floor),
                    now + CAPTURE_WINDOW_SECONDS, now,
                ),
            )
        return {
            "catchable": True,
            "species_name": RANCH_SPECIES[monster_id]["name"],
            "ranch_open": self.is_open(user_id),
            "expires_at": now + CAPTURE_WINDOW_SECONDS,
        }

    def open_ranch(self, user_id: str, *, now: float | None = None) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        with self._transaction():
            if self._profile_row(user_id):
                raise ValueError("already open")
            floor = int(self._attribute(user_id, "rift_floor", 0) or 0)
            if floor < int(RANCH_OPEN_REQUIREMENT["floor"]):
                raise PermissionError("rift trail too shallow")
            consume_items, missing = self._plan_open_materials(user_id)
            if missing:
                raise ValueError("insufficient opening materials")
            self._asset_change(
                user_id,
                consume_items=consume_items,
                fish_delta=-int(RANCH_OPEN_REQUIREMENT["fish"]),
                reason="rift_ranch_open",
            )
            facilities = {job: 1 for job in JOBS}
            self.connection.execute(
                "INSERT INTO rift_ranch_profiles("
                "user_id,level,durability,facilities,warehouse,wear_progress,"
                "capture_pity,capture_count,opened_at,last_event"
                ") VALUES (?,1,100,?,'{}',0,0,0,?,'')",
                (user_id, json.dumps(facilities, ensure_ascii=False), now),
            )
        result = self.snapshot(user_id)
        result["opening_cost"] = {
            "items": dict(consume_items),
            "fish": int(RANCH_OPEN_REQUIREMENT["fish"]),
        }
        return result

    def craft_container(
        self, user_id: str, container_name: str, quantity: int = 1
    ) -> dict[str, Any]:
        user_id = str(user_id)
        quantity = int(quantity)
        if container_name not in CONTAINER_RECIPES:
            raise LookupError("unknown container")
        if quantity <= 0 or quantity > 20:
            raise ValueError("invalid quantity")
        with self._transaction():
            profile = self._profile_dict(self._profile_row(user_id))
            if not profile:
                raise PermissionError("ranch closed")
            recipe = CONTAINER_RECIPES[container_name]
            captured_species = {
                str(row[0])
                for row in self.connection.execute(
                    "SELECT DISTINCT species_id FROM rift_ranch_creatures "
                    "WHERE user_id=?",
                    (user_id,),
                ).fetchall()
            }
            captured_species.update(
                str(species_id)
                for species_id in profile.get("known_species", [])
            )
            if len(captured_species) < int(recipe["unlock_species"]):
                raise PermissionError("recipe hidden")
            consume = {
                item: int(amount) * quantity
                for item, amount in recipe["items"].items()
            }
            result = self._asset_change(
                user_id,
                consume_items=consume,
                grant_items={container_name: quantity},
                fish_delta=-int(recipe["fish"]) * quantity,
                reason="rift_ranch_craft_container",
            )
        return {"name": container_name, "quantity": quantity, "assets": result}

    def capture(
        self,
        user_id: str,
        container_name: str = "裂隙收容匣",
        *,
        now: float | None = None,
        rng: random.Random | Any = random,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        if container_name not in CONTAINER_RECIPES:
            raise LookupError("unknown container")
        with self._transaction():
            profile = self._profile_dict(self._profile_row(user_id))
            if not profile:
                raise PermissionError("ranch closed")
            window = self.connection.execute(
                "SELECT * FROM rift_capture_windows WHERE user_id=?", (user_id,)
            ).fetchone()
            if not window or float(window["expires_at"]) < now:
                if window:
                    self.connection.execute(
                        "DELETE FROM rift_capture_windows WHERE user_id=?", (user_id,)
                    )
                raise LookupError("capture scent gone")
            species_id = str(window["monster_id"])
            if species_id not in RANCH_SPECIES:
                self.connection.execute(
                    "DELETE FROM rift_capture_windows WHERE user_id=?", (user_id,)
                )
                raise LookupError("unstable species")
            creatures = self._creatures(user_id)
            capacity = int(RANCH_LEVELS[int(profile["level"])]["capacity"])
            if len(creatures) >= capacity:
                raise OverflowError("ranch full")
            species = RANCH_SPECIES[species_id]
            species_limit = 2 if float(species["capture_rate"]) >= 0.30 else 1
            species_count = sum(
                1 for creature in creatures
                if str(creature["species_id"]) == species_id
            )
            if species_count >= species_limit:
                raise OverflowError("species limit")

            self._asset_change(
                user_id,
                consume_items={container_name: 1},
                reason="rift_ranch_capture_attempt",
            )
            pity_by_species = {
                str(key): max(0, int(value))
                for key, value in profile.get(
                    "capture_pity_by_species", {}
                ).items()
            }
            legacy_pity = (
                int(profile.get("capture_pity", 0))
                if not pity_by_species else 0
            )
            species_pity = int(pity_by_species.get(species_id, legacy_pity))
            pity_bonus = min(0.24, species_pity * 0.04)
            chance = min(
                0.95,
                float(species["capture_rate"])
                + float(CONTAINER_RECIPES[container_name]["capture_bonus"])
                + pity_bonus,
            )
            success = float(rng.random()) < chance
            self.connection.execute(
                "DELETE FROM rift_capture_windows WHERE user_id=?", (user_id,)
            )
            if success:
                pity_by_species[species_id] = 0
                profile["capture_count"] = int(profile["capture_count"]) + 1
                known_species = {
                    str(value) for value in profile.get("known_species", [])
                }
                known_species.add(species_id)
                profile["known_species"] = sorted(known_species)
                cursor = self.connection.execute(
                    "INSERT INTO rift_ranch_creatures("
                    "user_id,species_id,nickname,level,work_exp,job,intensity,"
                    "resentment,loyalty,feed_cycles,progress,status,last_tick,captured_at"
                    ") VALUES (?,?,?,1,0,'','normal',8,50,0,'{}','idle',?,?)",
                    (user_id, species_id, species["name"], now, now),
                )
                creature_id = int(cursor.lastrowid)
                profile["last_event"] = f"收容了{species['name']}"
                self._ledger(user_id, "rift_ranch_capture_success", {
                    "species_id": species_id, "creature_id": creature_id,
                    "container": container_name, "chance": chance,
                })
            else:
                pity_by_species[species_id] = species_pity + 1
                creature_id = None
                profile["last_event"] = f"{species['name']}挣脱了收容匣"
                self._ledger(user_id, "rift_ranch_capture_failed", {
                    "species_id": species_id, "container": container_name,
                    "chance": chance,
                    "pity_after": pity_by_species[species_id],
                })
            profile["capture_pity_by_species"] = pity_by_species
            profile["capture_pity"] = max(pity_by_species.values(), default=0)
            self._save_profile(user_id, profile)
        return {
            "success": success,
            "species_id": species_id,
            "species_name": species["name"],
            "creature_id": creature_id,
            "chance": chance,
            "pity_after": int(pity_by_species.get(species_id, 0)),
            "species_limit": species_limit,
            "species_count": species_count + (1 if success else 0),
        }

    def _seasonal_crop(self, user_id: str) -> str | None:
        farm = self._attribute(user_id, "farm_state", {}) or {}
        if not farm.get("unlocked"):
            return None
        farm_level = max(1, int(farm.get("level", 1)))
        season = current_season()
        available = [
            name for name, data in CROPS.items()
            if int(data.get("unlock_level", 1)) <= farm_level
            and season in data.get("season", ())
        ]
        return sorted(available)[0] if available else None

    def _plan_work_orders(
        self,
        inventory: Mapping[str, int],
        job: str,
        orders: int,
    ) -> tuple[Counter, list[dict[str, Any]]]:
        working = Counter({
            str(name): max(0, int(quantity))
            for name, quantity in inventory.items()
        })
        consumed = Counter()
        requirement = WORK_ORDER_REQUIREMENTS[str(job)]
        for _ in range(max(0, int(orders))):
            planned, missing = _plan_adaptive_materials(
                working,
                fixed=requirement["fixed"],
                groups=requirement["groups"],
            )
            if missing:
                return consumed, missing
            working.subtract(planned)
            consumed.update(planned)
        return consumed, []

    def _settle_locked(
        self,
        user_id: str,
        mood: str,
        *,
        now: float,
        rng: random.Random | Any,
    ) -> dict[str, Any]:
        profile = self._profile_dict(self._profile_row(user_id))
        if not profile:
            raise PermissionError("ranch closed")
        mood_effect = copy.deepcopy(
            MOOD_EFFECTS.get(str(mood), MOOD_EFFECTS["平静"])
        )
        memory_level = max(0, min(3, int(profile.get("memory_level", 0))))
        if memory_level and str(mood) in {
            "烦躁", "伤感", "不安", "嫉妒", "愤怒",
        }:
            mood_effect["resentment"] = (
                float(mood_effect["resentment"]) - 0.75 * memory_level
            )
            mood_effect["incident"] = (
                float(mood_effect.get("incident", 0.0))
                * max(0.40, 1.0 - 0.18 * memory_level)
            )
            mood_effect["line"] += (
                " 她经过暖灯时悄悄慢了一步，尾巴终于没绷得那么紧。"
            )
        warehouse = Counter({
            str(name): int(quantity)
            for name, quantity in profile.get("warehouse", {}).items()
            if int(quantity) > 0
        })
        facilities = {
            job: max(1, int(profile.get("facilities", {}).get(job, 1)))
            for job in JOBS
        }
        produced = Counter()
        consumed = Counter()
        events: list[str] = []
        total_work_cycles = 0
        new_rioters: list[dict[str, Any]] = []
        jobs_produced: set[str] = set()
        six_care_cycles = False
        squeeze_damage = False
        seasonal_crop = self._seasonal_crop(user_id)
        available_inventory = self._inventory_counts(user_id)
        same_job_counts = Counter()

        today = datetime.datetime.fromtimestamp(now).date().isoformat()
        if str(profile.get("daily_output_date", "")) != today:
            profile["daily_output_date"] = today
            profile["daily_outputs"] = {}
        daily_outputs = Counter({
            str(key): max(0, int(quantity))
            for key, quantity in profile.get("daily_outputs", {}).items()
        })

        def grant_capped_output(
            job: str,
            item_name: str,
            quantity: int,
            *,
            daily_key: str | None = None,
            cap: int | None = None,
        ) -> int:
            quantity = max(0, int(quantity))
            if not item_name or quantity <= 0:
                return 0
            key = str(daily_key or job)
            resolved_cap = (
                int(cap)
                if cap is not None
                else JOB_DAILY_CAPS.get(job)
            )
            if resolved_cap is not None:
                quantity = min(
                    quantity,
                    max(0, resolved_cap - int(daily_outputs[key])),
                )
            if quantity <= 0:
                return 0
            warehouse[item_name] += quantity
            produced[item_name] += quantity
            daily_outputs[key] += quantity
            jobs_produced.add(job)
            return quantity

        creatures = self._creatures(user_id)
        for creature in creatures:
            elapsed = max(0.0, now - float(creature.get("last_tick", now)))
            cycles = min(MAX_OFFLINE_CYCLES, int(elapsed // WORK_CYCLE_SECONDS))
            if cycles <= 0:
                continue
            # 超过一天的旧时间不会在下一次结算时再次吐出产物。
            creature["last_tick"] = now - (elapsed % WORK_CYCLE_SECONDS)
            species = creature["species"]
            if not species:
                creature["status"] = "idle"
                creature["job"] = ""
                self._save_creature(creature)
                continue
            if creature["status"] == "riot":
                self._save_creature(creature)
                continue
            job = str(creature.get("job", ""))
            if not job or job not in species["aptitudes"]:
                creature["resentment"] = max(
                    0.0, float(creature["resentment"]) - 3.0 * cycles
                )
                creature["loyalty"] = min(
                    100.0, float(creature["loyalty"]) + 0.6 * cycles
                )
                creature["status"] = "idle"
                self._save_creature(creature)
                continue

            if int(profile["durability"]) <= 0:
                creature["status"] = "idle"
                creature["job"] = ""
                events.append(
                    f"{species['name']}守在熄火的工棚门口，爪边只落了一层冷灰"
                )
                self._save_creature(creature)
                continue

            feed_budget = min(
                cycles, int(math.floor(float(creature.get("feed_cycles", 0.0))))
            )
            hungry_cycles = cycles - feed_budget
            if hungry_cycles:
                creature["resentment"] = min(
                    100.0, float(creature["resentment"]) + hungry_cycles * 1.5
                )
                creature["loyalty"] = max(
                    0.0, float(creature["loyalty"]) - hungry_cycles * 0.5
                )
            if feed_budget <= 0:
                events.append(
                    f"{species['name']}把空食盆推到过道中央，今天谁也别想装没看见"
                )
                self._save_creature(creature)
                continue
            if job == "farming" and not seasonal_crop:
                events.append(
                    f"{species['name']}在荒着的边田前守了半天，最后把口粮原样抱了回来"
                )
                self._save_creature(creature)
                continue

            aptitude = int(species["aptitudes"][job])
            intensity_key = str(creature.get("intensity", "normal"))
            intensity = INTENSITIES.get(intensity_key, INTENSITIES["normal"])
            progress = dict(creature.get("progress", {}))
            material_debt = max(
                0.0, float(progress.get("material_debt", 0.0))
            )
            work_cycles = 0
            planned_consumption = Counter()
            working_inventory = available_inventory.copy()
            material_blocked = False
            for _ in range(feed_budget):
                next_debt = material_debt + float(intensity["input"])
                order_count = int(math.floor(next_debt))
                cycle_consumption, missing = self._plan_work_orders(
                    working_inventory, job, order_count
                )
                if missing:
                    material_blocked = True
                    break
                working_inventory.subtract(cycle_consumption)
                planned_consumption.update(cycle_consumption)
                material_debt = next_debt - order_count
                work_cycles += 1

            progress["material_debt"] = material_debt
            if work_cycles <= 0:
                creature["progress"] = progress
                if material_blocked:
                    events.append(
                        f"{species['name']}抱着停转的工具等了又等，料槽里却只剩风声"
                    )
                self._save_creature(creature)
                continue
            if planned_consumption:
                self._asset_change(
                    user_id,
                    consume_items=planned_consumption,
                    reason="rift_ranch_work_materials",
                )
                available_inventory = working_inventory
                consumed.update(planned_consumption)
            creature["feed_cycles"] = max(
                0.0,
                float(creature.get("feed_cycles", 0.0)) - work_cycles,
            )
            if material_blocked:
                events.append(
                    f"{species['name']}干到半途便熄了工具，剩下的口粮还替你收在食盆里"
                )

            facility_level = facilities[job]
            loyalty_factor = 0.85 + float(creature["loyalty"]) * 0.003
            level_factor = 1.0 + max(0, int(creature["level"]) - 1) * 0.015
            durability_factor = (
                0.60 if int(profile["durability"]) < 25
                else 0.80 if int(profile["durability"]) < 50
                else 1.0
            )
            job_rank = int(same_job_counts[job])
            same_job_counts[job] += 1
            diminishing = SAME_JOB_DIMINISHING[
                min(job_rank, len(SAME_JOB_DIMINISHING) - 1)
            ]
            efficiency = (
                float(intensity["efficiency"])
                * float(mood_effect["efficiency"])
                * (1.0 + 0.15 * (facility_level - 1))
                * loyalty_factor
                * level_factor
                * durability_factor
                * diminishing
            )
            if job == "drying":
                raw = 12.0 * aptitude * work_cycles * efficiency
                output_name = "小鱼干"
            elif job == "assembly":
                raw = 0.18 * aptitude * work_cycles * efficiency
                output_name = "扭蛋碎片"
            elif job == "mining":
                raw = 0.30 * aptitude * work_cycles * efficiency
                mine_item = str(species.get("mine_item", "虚空残渣"))
                output_name = (
                    "奇怪的矿石"
                    if mine_item in RARE_MINING_RULES
                    else mine_item
                )
            elif job == "farming":
                raw = 0.12 * aptitude * work_cycles * efficiency
                output_name = str(seasonal_crop)
            else:
                raw = 0.12 * aptitude * work_cycles * efficiency
                output_name = "温顺的裂隙凝露"

            progress_key = f"{job}:{output_name or 'locked'}"
            accumulated = float(progress.get(progress_key, 0.0)) + raw
            quantity = int(math.floor(accumulated))
            progress[progress_key] = accumulated - quantity
            grant_capped_output(job, output_name, quantity)

            if job == "mining" and mine_item in RARE_MINING_RULES:
                rare_rule = RARE_MINING_RULES[mine_item]
                rare_hits = sum(
                    1 for _ in range(work_cycles)
                    if float(rng.random()) < float(rare_rule["chance"])
                )
                grant_capped_output(
                    job,
                    mine_item,
                    rare_hits,
                    daily_key=f"mining:{mine_item}",
                    cap=int(rare_rule["cap"]),
                )

            resentment_delta = (
                float(intensity["resentment"])
                + float(mood_effect["resentment"])
                + float(species.get("resentment_mod", 0.0))
            ) * work_cycles
            creature["resentment"] = max(
                0.0, min(100.0, float(creature["resentment"]) + resentment_delta)
            )
            creature["loyalty"] = max(
                0.0,
                min(
                    100.0,
                    float(creature["loyalty"])
                    + float(intensity["loyalty"]) * work_cycles,
                ),
            )
            incident_chance = float(mood_effect.get("incident", 0.0))
            if incident_chance and (
                float(rng.random()) < 1.0 - (1.0 - incident_chance) ** work_cycles
            ):
                creature["resentment"] = min(
                    100.0,
                    float(creature["resentment"])
                    + float(mood_effect.get("incident_resentment", 0)),
                )
                events.append(
                    f"年年和{species['name']}隔着传送带瞪了好一会儿，谁也没肯先挪眼"
                )

            creature["work_exp"] = int(creature["work_exp"]) + work_cycles
            creature["level"] = min(20, 1 + int(creature["work_exp"]) // 30)
            creature["progress"] = progress
            creature["status"] = "working"
            total_work_cycles += work_cycles
            wear_before = float(profile["wear_progress"])
            wear_added = (
                work_cycles
                * float(intensity["wear"])
                * (0.8 + aptitude * 0.05)
            )
            profile["wear_progress"] = wear_before + wear_added
            if (
                intensity_key == "squeeze"
                and int(profile["wear_progress"] // 10.0)
                > int(wear_before // 10.0)
            ):
                squeeze_damage = True
            if intensity_key == "care" and work_cycles >= 6:
                six_care_cycles = True
            if float(creature["resentment"]) >= 100.0:
                creature["resentment"] = 100.0
                creature["status"] = "riot"
                creature["job"] = ""
                new_rioters.append(creature)
            self._save_creature(creature)

        wear_points = int(float(profile["wear_progress"]) // 10.0)
        if wear_points:
            profile["wear_progress"] = float(profile["wear_progress"]) % 10.0
            profile["durability"] = max(
                0, int(profile["durability"]) - wear_points
            )
            if int(profile["durability"]) == 0:
                events.append("工棚最后一盏灯闪了两下，彻底熄灭了")

        theft = 0
        destroyed = Counter()
        if new_rioters:
            all_rioters = [
                creature for creature in self._creatures(user_id)
                if creature["status"] == "riot"
            ]
            collective = len(all_rioters) >= 3
            damage = (14 if collective else 8) * len(new_rioters)
            profile["durability"] = max(0, int(profile["durability"]) - damage)
            loss_ratio = min(0.55, 0.12 * len(new_rioters) * (1.5 if collective else 1.0))
            for item_name, quantity in list(warehouse.items()):
                lost = min(quantity, int(math.floor(quantity * loss_ratio)))
                if lost > 0:
                    warehouse[item_name] -= lost
                    destroyed[item_name] += lost
            bank_row = self.connection.execute(
                "SELECT bank_savings FROM users WHERE id=?", (str(user_id),)
            ).fetchone()
            bank = _decode(bank_row[0], {}) if bank_row else {}
            bank_balance = max(0, int(bank.get("balance", 0)))
            if bank_balance:
                theft = min(
                    bank_balance,
                    max(1, int(bank_balance * 0.02 * len(new_rioters))),
                )
                self._asset_change(
                    user_id, bank_delta=-theft, reason="rift_ranch_riot_theft"
                )
            profile["last_event"] = (
                f"{len(all_rioters)}只造物掀翻围栏"
                + ("，合成了一股暴动" if collective else "")
            )
            self._ledger(user_id, "rift_ranch_riot_started", {
                "new_rioters": [c["creature_id"] for c in new_rioters],
                "total_rioters": len(all_rioters),
                "collective": collective,
                "facility_damage": damage,
                "bank_theft": theft,
                "warehouse_destroyed": dict(destroyed),
            })
            events.append(profile["last_event"])

        profile["warehouse"] = {
            item_name: quantity
            for item_name, quantity in warehouse.items()
            if quantity > 0
        }
        profile["daily_outputs"] = dict(daily_outputs)
        if not new_rioters and produced:
            profile["last_event"] = "风柜和传送带留下了一批新收成"
        achievement_trace = {
            "jobs_produced": sorted(jobs_produced),
            "six_care_cycles": six_care_cycles,
            "squeeze_damage": squeeze_damage,
        }
        if jobs_produced or six_care_cycles or squeeze_damage:
            self._ledger(
                user_id, "rift_ranch_achievement_trace", achievement_trace
            )
        self._save_profile(user_id, profile)
        return {
            "produced": dict(produced),
            "consumed": dict(consumed),
            "events": events,
            "mood": str(mood),
            "mood_line": str(mood_effect["line"]),
            "work_cycles": total_work_cycles,
            "new_rioters": [c["creature_id"] for c in new_rioters],
            "bank_theft": theft,
            "destroyed": dict(destroyed),
            "achievement_trace": achievement_trace,
            "profile": copy.deepcopy(profile),
        }

    def settle(
        self,
        user_id: str,
        mood: str,
        *,
        now: float | None = None,
        rng: random.Random | Any = random,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        with self._transaction():
            return self._settle_locked(
                user_id, mood, now=float(now or time.time()), rng=rng
            )

    def settle_and_snapshot(
        self,
        user_id: str,
        mood: str,
        *,
        now: float | None = None,
        rng: random.Random | Any = random,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        with self._transaction():
            settlement = self._settle_locked(user_id, mood, now=now, rng=rng)
            snapshot = self._snapshot_locked(user_id, now=now)
        snapshot["settlement"] = settlement
        return snapshot

    def _snapshot_locked(self, user_id: str, *, now: float) -> dict[str, Any]:
        profile = self._profile_dict(self._profile_row(user_id))
        if not profile:
            return {"open": False}
        window = self.connection.execute(
            "SELECT * FROM rift_capture_windows WHERE user_id=?", (str(user_id),)
        ).fetchone()
        capture_window = None
        if window and float(window["expires_at"]) >= now:
            capture_window = dict(window)
            capture_window["species"] = copy.deepcopy(
                RANCH_SPECIES.get(capture_window["monster_id"], {})
            )
        creatures = self._creatures(user_id)
        riot_creatures = [c for c in creatures if c["status"] == "riot"]
        return {
            "open": True,
            "profile": profile,
            "creatures": creatures,
            "capture_window": capture_window,
            "riot_count": len(riot_creatures),
            "collective_riot": len(riot_creatures) >= 3,
            "limits": copy.deepcopy(RANCH_LEVELS[int(profile["level"])]),
        }

    def snapshot(self, user_id: str, *, now: float | None = None) -> dict[str, Any]:
        with self.store._lock:
            return self._snapshot_locked(str(user_id), now=float(now or time.time()))

    def assign(
        self,
        user_id: str,
        creature_id: int,
        job: str,
        mood: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        resolved = resolve_job(job)
        if resolved is None:
            raise LookupError("unknown job")
        with self._settled_action(
            user_id, mood, now=now, rng=random
        ):
            profile = self._profile_dict(self._profile_row(user_id))
            creature = self._creature(user_id, creature_id)
            if not creature:
                raise LookupError("creature missing")
            if creature["status"] == "riot":
                raise PermissionError("creature rioting")
            if resolved and resolved not in creature["species"]["aptitudes"]:
                raise ValueError("unsuitable job")
            if resolved:
                occupied = self.connection.execute(
                    "SELECT COUNT(*) FROM rift_ranch_creatures "
                    "WHERE user_id=? AND job<>'' AND status<>'riot' AND creature_id<>?",
                    (user_id, int(creature_id)),
                ).fetchone()[0]
                limit = int(RANCH_LEVELS[int(profile["level"])]["work_slots"])
                if int(occupied) >= limit:
                    raise OverflowError("work slots full")
                creature["status"] = "working"
            else:
                creature["status"] = "idle"
            creature["job"] = resolved
            creature["last_tick"] = now
            self._save_creature(creature)
            self._ledger(user_id, "rift_ranch_assign", {
                "creature_id": int(creature_id), "job": resolved,
            })
        return creature

    def set_intensity(
        self,
        user_id: str,
        creature_id: int,
        intensity: str,
        mood: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        resolved = resolve_intensity(intensity)
        if resolved is None:
            raise LookupError("unknown intensity")
        with self._settled_action(
            user_id, mood, now=now, rng=random
        ):
            creature = self._creature(user_id, creature_id)
            if not creature:
                raise LookupError("creature missing")
            if creature["status"] == "riot":
                raise PermissionError("creature rioting")
            creature["intensity"] = resolved
            creature["last_tick"] = now
            self._save_creature(creature)
            self._ledger(user_id, "rift_ranch_intensity", {
                "creature_id": int(creature_id), "intensity": resolved,
            })
        return creature

    def feed(
        self,
        user_id: str,
        creature_id: int,
        item_name: str,
        quantity: int,
        mood: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        quantity = int(quantity)
        if quantity <= 0 or quantity > 100:
            raise ValueError("invalid quantity")
        with self._settled_action(
            user_id, mood, now=now, rng=random
        ):
            creature = self._creature(user_id, creature_id)
            if not creature:
                raise LookupError("creature missing")
            if creature["status"] == "riot":
                raise PermissionError("creature rioting")
            diet = DIETS[creature["species"]["diet"]]
            if item_name not in diet:
                raise ValueError("food refused")
            cycles_each, relief_each, loyalty_each = diet[item_name]
            favorite = item_name == creature["species"]["craving"]
            cycle_gain = float(cycles_each) * quantity * (1.25 if favorite else 1.0)
            if float(creature["feed_cycles"]) + cycle_gain > MAX_FEED_CYCLES:
                raise OverflowError("feed reserve full")
            self._asset_change(
                user_id,
                consume_items={item_name: quantity},
                reason="rift_ranch_feed",
            )
            # 保存料理由背包中的“料理·菜名”和 cooking_saved_dishes 的
            # 奖励载荷共同组成。拿来投喂时，两者必须在同一事务里一起
            # 消失；否则以后“享用料理”会读到一份已经不存在的餐盒。
            discarded_dish_payloads = 0
            if item_name.startswith("料理·"):
                recipe_name = item_name[3:]
                table_exists = self.connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='cooking_saved_dishes'"
                ).fetchone()
                if table_exists:
                    for _ in range(quantity):
                        dish_row = self.connection.execute(
                            "SELECT dish_id FROM cooking_saved_dishes "
                            "WHERE user_id=? AND recipe_name=? "
                            "ORDER BY dish_id LIMIT 1",
                            (user_id, recipe_name),
                        ).fetchone()
                        if dish_row is None:
                            break
                        self.connection.execute(
                            "DELETE FROM cooking_saved_dishes WHERE dish_id=?",
                            (int(dish_row[0]),),
                        )
                        discarded_dish_payloads += 1
            creature["feed_cycles"] = float(creature["feed_cycles"]) + cycle_gain
            relief = float(relief_each) * quantity * (1.5 if favorite else 1.0)
            loyalty = float(loyalty_each) * quantity * (1.5 if favorite else 1.0)
            creature["resentment"] = max(
                0.0, float(creature["resentment"]) - relief
            )
            creature["loyalty"] = min(
                100.0, float(creature["loyalty"]) + loyalty
            )
            self._save_creature(creature)
            self._ledger(user_id, "rift_ranch_feed_result", {
                "creature_id": int(creature_id), "item": item_name,
                "quantity": quantity, "cycles": cycle_gain,
                "favorite": favorite,
                "discarded_dish_payloads": discarded_dish_payloads,
            })
        return {
            "creature": creature,
            "favorite": favorite,
            "cycle_gain": cycle_gain,
            "relief": relief,
        }

    def collect(
        self,
        user_id: str,
        mood: str,
        *,
        now: float | None = None,
        rng: random.Random | Any = random,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        with self._settled_action(
            user_id, mood, now=now, rng=rng
        ) as settlement:
            profile = self._profile_dict(self._profile_row(user_id))
            riot_count = self.connection.execute(
                "SELECT COUNT(*) FROM rift_ranch_creatures "
                "WHERE user_id=? AND status='riot'", (user_id,)
            ).fetchone()[0]
            if riot_count:
                raise PermissionError("riot blocks warehouse")
            warehouse = {
                str(name): int(quantity)
                for name, quantity in profile.get("warehouse", {}).items()
                if int(quantity) > 0
            }
            if not warehouse:
                return {"rewards": {}, "settlement": settlement}
            fish = warehouse.pop("小鱼干", 0)
            shards = warehouse.pop("扭蛋碎片", 0)
            self._asset_change(
                user_id,
                grant_items=warehouse,
                fish_delta=fish,
                shards_delta=shards,
                reason="rift_ranch_collect",
            )
            rewards = dict(warehouse)
            if fish:
                rewards["小鱼干"] = fish
            if shards:
                rewards["扭蛋碎片"] = shards
            profile["warehouse"] = {}
            profile["last_event"] = "你和年年一起清空了收获箱"
            self._save_profile(user_id, profile)
        return {"rewards": rewards, "settlement": settlement}

    def greenhouse_co_care(
        self,
        user_id: str,
        ranch_creature_id: int,
        greenhouse_output: str,
        mood: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        """在同一事务中结算牧场与温室的每周照料访问。"""
        from .greenhouse_rules import (
            discovered_output_items,
            normalize_greenhouse,
            placed_in_habitat,
            week_key,
        )

        user_id = str(user_id)
        now = float(now or time.time())
        current_week = week_key(datetime.date.fromtimestamp(now))
        with self._settled_action(
            user_id, str(mood), now=now, rng=random
        ):
            creature = self._creature(user_id, int(ranch_creature_id))
            if not creature:
                raise LookupError("ranch creature missing")
            if creature["status"] == "riot":
                raise PermissionError("ranch creature rioting")
            greenhouse = normalize_greenhouse(
                self._attribute(user_id, "dream_greenhouse", {})
            )
            if "星尘花园" not in greenhouse.get("ecosystems", []):
                raise LookupError("star garden missing")
            if str(greenhouse_output) not in discovered_output_items(greenhouse):
                raise LookupError("greenhouse output undiscovered")
            links = greenhouse.setdefault("weekly_links", {})
            if links.get("ranch_co_care") == current_week:
                raise ValueError("weekly greenhouse ranch care used")
            self._asset_change(
                user_id,
                consume_items={
                    "温顺的裂隙凝露": 1,
                    str(greenhouse_output): 3,
                },
                reason="greenhouse_ranch_co_care",
            )
            resentment_before = float(creature["resentment"])
            loyalty_before = float(creature["loyalty"])
            creature["resentment"] = max(0.0, resentment_before - 5.0)
            creature["loyalty"] = min(100.0, loyalty_before + 1.0)
            self._save_creature(creature)
            for companion in placed_in_habitat(greenhouse, "星尘花园"):
                companion["mood"] = min(
                    100, int(companion.get("mood", 0)) + 5
                )
            links["ranch_co_care"] = current_week
            self.store.update_player(
                user_id,
                {"dream_greenhouse": greenhouse},
                self.known_columns,
            )
            self._ledger(user_id, "greenhouse_ranch_co_care_result", {
                "ranch_creature_id": int(ranch_creature_id),
                "greenhouse_output": str(greenhouse_output),
                "resentment_before": resentment_before,
                "resentment_after": float(creature["resentment"]),
                "loyalty_before": loyalty_before,
                "loyalty_after": float(creature["loyalty"]),
                "week": current_week,
            })
        return {
            "ranch_creature_id": int(ranch_creature_id),
            "resentment": float(creature["resentment"]),
            "loyalty": float(creature["loyalty"]),
            "week": current_week,
        }

    def soothe(
        self, user_id: str, mood: str, *, now: float | None = None
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        with self._settled_action(
            user_id, mood, now=now, rng=random
        ):
            riot_count = self.connection.execute(
                "SELECT COUNT(*) FROM rift_ranch_creatures "
                "WHERE user_id=? AND status='riot'", (user_id,)
            ).fetchone()[0]
            if riot_count:
                raise PermissionError("already rioting")
            self._asset_change(
                user_id,
                consume_items={"安抚的熏香": 1},
                fish_delta=-200,
                reason="rift_ranch_soothe",
            )
            changed = 0
            for creature in self._creatures(user_id):
                before = float(creature["resentment"])
                creature["resentment"] = max(0.0, before - 15.0)
                creature["loyalty"] = min(100.0, float(creature["loyalty"]) + 2.0)
                if creature["resentment"] != before:
                    changed += 1
                self._save_creature(creature)
        return {"changed": changed}

    def repair(
        self, user_id: str, mood: str, *, now: float | None = None
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        with self._settled_action(
            user_id, mood, now=now, rng=random
        ):
            profile = self._profile_dict(self._profile_row(user_id))
            missing = 100 - int(profile["durability"])
            if missing <= 0:
                raise ValueError("nothing to repair")
            items = {
                "破损的零件": max(1, math.ceil(missing / 4)),
                "虚空残渣": max(1, math.ceil(missing / 2)),
            }
            fish = missing * 80
            self._asset_change(
                user_id,
                consume_items=items,
                fish_delta=-fish,
                reason="rift_ranch_repair",
            )
            profile["durability"] = 100
            profile["wear_progress"] = 0.0
            profile["last_event"] = "年年把最后一块护板敲回了原位"
            self._save_profile(user_id, profile)
        return {"repaired": missing, "items": items, "fish": fish}

    def upgrade_ranch(
        self, user_id: str, mood: str, *, now: float | None = None
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        with self._settled_action(
            user_id, mood, now=now, rng=random
        ):
            profile = self._profile_dict(self._profile_row(user_id))
            next_level = int(profile["level"]) + 1
            if next_level not in RANCH_LEVELS:
                raise OverflowError("ranch max")
            config = RANCH_LEVELS[next_level]
            self._asset_change(
                user_id,
                consume_items=config["items"],
                fish_delta=-int(config["fish"]),
                fragments_delta=-int(config["fragments"]),
                reason="rift_ranch_upgrade",
            )
            profile["level"] = next_level
            profile["durability"] = min(100, int(profile["durability"]) + 20)
            profile["last_event"] = f"旧棚子长出了第{next_level}圈星纹围栏"
            self._save_profile(user_id, profile)
        return {"level": next_level, "limits": copy.deepcopy(config)}

    def upgrade_facility(
        self,
        user_id: str,
        job: str,
        mood: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        resolved = resolve_job(job)
        if not resolved or resolved not in JOBS:
            raise LookupError("unknown facility")
        with self._settled_action(
            user_id, mood, now=now, rng=random
        ):
            profile = self._profile_dict(self._profile_row(user_id))
            current = int(profile["facilities"].get(resolved, 1))
            next_level = current + 1
            if next_level > int(profile["level"]):
                raise PermissionError("ranch level too low")
            if next_level not in FACILITY_UPGRADE_COSTS[resolved]:
                raise OverflowError("facility max")
            config = FACILITY_UPGRADE_COSTS[resolved][next_level]
            self._asset_change(
                user_id,
                consume_items=config["items"],
                fish_delta=-int(config["fish"]),
                fragments_delta=-int(config["fragments"]),
                reason="rift_ranch_facility_upgrade",
            )
            profile["facilities"][resolved] = next_level
            profile["last_event"] = f"{JOBS[resolved]['name']}换上了更稳的星纹轴承"
            self._save_profile(user_id, profile)
        return {"job": resolved, "level": next_level, "cost": copy.deepcopy(config)}

    def _plan_memory_project(
        self,
        user_id: str,
        level: int,
    ) -> tuple[Counter, list[dict[str, Any]]]:
        config = MEMORY_PROJECTS[int(level)]
        inventory = self._inventory_counts(user_id)
        reserves = {
            item_name: 1
            for item_name in MEMORY_DUPLICATE_MATERIALS
            if inventory[item_name] > 0
        }
        return _plan_adaptive_materials(
            inventory,
            fixed=config["items"],
            groups=((
                MEMORY_DUPLICATE_MATERIALS,
                int(config["memory_pieces"]),
            ),),
            reserves=reserves,
        )

    def preview_memory_project(self, user_id: str) -> dict[str, Any]:
        user_id = str(user_id)
        with self.store._lock:
            profile = self._profile_dict(self._profile_row(user_id))
            if not profile:
                raise PermissionError("ranch closed")
            next_level = int(profile.get("memory_level", 0)) + 1
            if next_level not in MEMORY_PROJECTS:
                return {
                    "complete": True,
                    "level": int(profile.get("memory_level", 0)),
                }
            config = MEMORY_PROJECTS[next_level]
            consume_items, missing = self._plan_memory_project(
                user_id, next_level
            )
            row = self.connection.execute(
                "SELECT fish_count FROM users WHERE id=?", (user_id,)
            ).fetchone()
            fish_count = int(row[0] or 0) if row else 0
            return {
                "complete": False,
                "level": next_level,
                "name": str(config["name"]),
                "fish": fish_count,
                "fish_required": int(config["fish"]),
                "consume_items": dict(consume_items),
                "missing": missing,
                "ready": fish_count >= int(config["fish"]) and not missing,
            }

    def upgrade_memory_corner(
        self,
        user_id: str,
        mood: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        with self._settled_action(
            user_id, mood, now=now, rng=random
        ):
            profile = self._profile_dict(self._profile_row(user_id))
            next_level = int(profile.get("memory_level", 0)) + 1
            if next_level not in MEMORY_PROJECTS:
                raise OverflowError("memory corner complete")
            config = MEMORY_PROJECTS[next_level]
            consume_items, missing = self._plan_memory_project(
                user_id, next_level
            )
            if missing:
                raise ValueError("insufficient memory materials")
            self._asset_change(
                user_id,
                consume_items=consume_items,
                fish_delta=-int(config["fish"]),
                reason="rift_ranch_memory_project",
            )
            profile["memory_level"] = next_level
            profile["last_event"] = (
                f"年年把{config['name']}边角的灰认真擦了三遍"
            )
            self._save_profile(user_id, profile)
            self._ledger(user_id, "rift_ranch_memory_project_complete", {
                "level": next_level,
                "name": str(config["name"]),
                "consume_items": dict(consume_items),
            })
        return {
            "level": next_level,
            "name": str(config["name"]),
            "consume_items": dict(consume_items),
            "fish": int(config["fish"]),
        }

    def suppress_riot(
        self,
        user_id: str,
        mood: str,
        *,
        bond_power: int,
        advanced_equipment: bool,
        now: float | None = None,
        rng: random.Random | Any = random,
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        with self._settled_action(
            user_id, mood, now=now, rng=rng
        ):
            rebels = [
                creature for creature in self._creatures(user_id)
                if creature["status"] == "riot"
            ]
            if not rebels:
                raise LookupError("no riot")
            if not advanced_equipment:
                raise PermissionError("advanced equipment required")
            rebel_power = sum(
                int(
                    creature["species"]["riot_power"]
                    * (0.85 + float(creature["resentment"]) / 200.0)
                    * (1.0 + (int(creature["level"]) - 1) * 0.02)
                )
                for creature in rebels
            )
            collective = len(rebels) >= 3
            chance = max(
                0.10,
                min(
                    0.90,
                    (float(bond_power) / max(1.0, float(bond_power + rebel_power)))
                    * 1.45,
                ),
            )
            success = float(rng.random()) < chance
            pocket_loss = 0
            if success:
                for creature in rebels:
                    creature["status"] = "idle"
                    creature["job"] = ""
                    creature["intensity"] = "care"
                    creature["resentment"] = 38.0
                    creature["loyalty"] = max(
                        0.0, float(creature["loyalty"]) - 5.0
                    )
                    creature["last_tick"] = now
                    self._save_creature(creature)
            else:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                fish = int(row[0] or 0) if row else 0
                pocket_loss = min(fish, max(0, int(fish * 0.06)))
                if pocket_loss:
                    self._asset_change(
                        user_id,
                        fish_delta=-pocket_loss,
                        reason="rift_ranch_riot_suppression_failed",
                    )
                profile = self._profile_dict(self._profile_row(user_id))
                profile["durability"] = max(
                    0, int(profile["durability"]) - 5 * len(rebels)
                )
                profile["last_event"] = "镇压失败，围栏又添了几道深深的爪痕"
                self._save_profile(user_id, profile)
            self._ledger(user_id, "rift_ranch_riot_suppression", {
                "success": success,
                "rebel_ids": [c["creature_id"] for c in rebels],
                "rebel_power": rebel_power,
                "bond_power": int(bond_power),
                "chance": chance,
                "collective": collective,
                "pocket_loss": pocket_loss,
            })
        return {
            "success": success,
            "rebel_count": len(rebels),
            "collective": collective,
            "rebel_power": rebel_power,
            "bond_power": int(bond_power),
            "chance": chance,
            "pocket_loss": pocket_loss,
            "names": [c["nickname"] or c["species"]["name"] for c in rebels],
        }

    def rename(self, user_id: str, creature_id: int, nickname: str) -> dict[str, Any]:
        nickname = str(nickname).strip()
        if not nickname or len(nickname) > 10 or "\n" in nickname:
            raise ValueError("invalid nickname")
        with self._transaction():
            creature = self._creature(str(user_id), creature_id)
            if not creature:
                raise LookupError("creature missing")
            creature["nickname"] = nickname
            self._save_creature(creature)
            self._ledger(str(user_id), "rift_ranch_rename", {
                "creature_id": int(creature_id), "nickname": nickname,
            })
        return creature

    def release(
        self, user_id: str, creature_id: int, mood: str, *, now: float | None = None
    ) -> dict[str, Any]:
        user_id = str(user_id)
        now = float(now or time.time())
        with self._settled_action(
            user_id, mood, now=now, rng=random
        ):
            creature = self._creature(user_id, creature_id)
            if not creature:
                raise LookupError("creature missing")
            if creature["status"] == "riot":
                raise PermissionError("creature rioting")
            self.connection.execute(
                "DELETE FROM rift_ranch_creatures WHERE user_id=? AND creature_id=?",
                (user_id, int(creature_id)),
            )
            self._ledger(user_id, "rift_ranch_release", {
                "creature_id": int(creature_id),
                "species_id": creature["species_id"],
            })
        return creature
