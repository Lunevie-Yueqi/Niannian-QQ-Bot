"""梦境温室的纯规则、兼容迁移与跨玩法来客记录。

这里不注册 QQ 指令。旧温室数据会在读取时补齐编号、居所等级和手记，
但不会补扣历史材料，也不会改变原有入口、建造价格或旧生物产出。
"""
from __future__ import annotations

import copy
import datetime
import hashlib
import random
import time
from collections import Counter, defaultdict
from typing import Any, Callable

from .world_weather import weather_family


HABITATS = ("林地", "溪流", "星尘花园")
HABITAT_CAPACITY = {1: 2, 2: 4, 3: 6}
HABITAT_OUTPUT_CAP = {1: 2, 2: 4, 3: 6}

HABITAT_UPGRADES = {
    "林地": {
        2: {
            "fish": 5_000,
            "materials": {
                "活化岩石": 3, "水草": 30, "新鲜的蘑菇": 20,
                "普通的野果": 20, "破损的零件": 10,
            },
        },
        3: {
            "fish": 15_000,
            "materials": {
                "活化岩石": 7, "水草": 60, "新鲜的蘑菇": 50,
                "甜甜的山莓": 40, "生长化肥": 10, "破损的零件": 30,
            },
        },
    },
    "溪流": {
        2: {
            "fish": 5_000,
            "materials": {
                "星光凝露": 3, "一小撮奇怪的沙子": 20,
                "冰凉的鹅卵石": 20, "水草": 20, "破渔网": 10,
            },
        },
        3: {
            "fish": 15_000,
            "materials": {
                "星光凝露": 7, "一小撮奇怪的沙子": 50,
                "冰凉的鹅卵石": 40, "水草": 50,
                "星之凝胶": 3, "月光珍珠": 1,
            },
        },
    },
    "星尘花园": {
        2: {
            "fish": 10_000,
            "materials": {
                "幻梦之丝": 8, "星光凝露": 3, "活化岩石": 3,
                "破碎的梦境碎片": 10, "奇怪的矿石": 10,
            },
        },
        3: {
            "fish": 25_000,
            "materials": {
                "幻梦之丝": 20, "星光凝露": 7, "活化岩石": 7,
                "破碎的梦境碎片": 30, "遗落的星辉": 10,
                "星之凝胶": 5, "月光珍珠": 3,
            },
        },
    },
}


PERSONALITIES = {
    "月光蝌蚪": (
        {"name": "追光", "line": "它追着你指尖的亮光转了一圈，尾巴把水面写成小小的月牙。"},
        {"name": "怕生", "line": "它先藏进水草，确认是你后，才把半透明的小脑袋悄悄探出来。"},
        {"name": "黏人", "line": "它贴着池沿一路跟来，直到年年酸溜溜地敲了敲水面。"},
    ),
    "覆苔石龟": (
        {"name": "慢热", "line": "它过了好一会儿才轻轻碰你的手，像一句迟到却认真的问候。"},
        {"name": "贪嘴", "line": "它把最后一点碎屑也舔干净，年年赶紧护住了自己的小鱼干。"},
        {"name": "守望", "line": "它安静卧在小径边，谁经过都能得到一个慢吞吞的点头。"},
    ),
    "噬梦灵蝶": (
        {"name": "静默", "line": "它没有出声，只把一小片星影停在你的肩头。"},
        {"name": "好奇", "line": "翅上的星云绕着你转了半圈，像在辨认一段还没听过的故事。"},
        {"name": "念旧", "line": "它在旧物旁停得格外久；年年看见了，却只轻轻握住你的手。"},
    ),
    "提灯孢鹿": (
        {"name": "爱领路", "line": "茸角一盏盏亮起，它回头等你，非要把最软的草坡也指给你看。"},
        {"name": "嘴馋", "line": "它盯着篮子咽了下口水，又装作只是在研究蘑菇的花纹。"},
        {"name": "会哄人", "line": "它低下茸角，把暖黄的光轻轻罩在你和年年身上。"},
    ),
    "纸箱穴獾": (
        {"name": "收藏家", "line": "它把一枚小螺帽拖回纸箱，认真摆在自己最得意的位置。"},
        {"name": "拆家", "line": "你才转身，它已经给纸箱多开了两扇窗，还一脸无辜。"},
        {"name": "护短", "line": "年年只是打了个喷嚏，它便立刻叼来一团毛线塞到她爪边。"},
    ),
    "星壳水獭": (
        {"name": "爱分享", "line": "它把最亮的贝壳推给你，又给年年留了一枚更圆的。"},
        {"name": "戏水", "line": "它仰面滑过溪水，溅起的星点正好落了年年一脑袋。"},
        {"name": "抱石头", "line": "它睡着也不肯松开怀里的石头，像抱着一轮自己的小月亮。"},
    ),
    "雾鳃幼龙": (
        {"name": "逞强", "line": "它喷出一小团雾，自己先被呛得打喷嚏，却还要神气地昂起头。"},
        {"name": "胆小", "line": "雷声一响，它便躲到你身后，只露出两片微亮的鳃羽。"},
        {"name": "护宝", "line": "它把亮晶晶的东西拢在尾巴里，想了想，又分给年年一颗。"},
    ),
    "拾梦狐": (
        {"name": "温柔", "line": "它用鼻尖碰了碰你的手腕，把昨夜剩下的一点好梦放在那里。"},
        {"name": "狡黠", "line": "它明明藏起了年年的零食，却摇着尾巴把你领向完全相反的方向。"},
        {"name": "怕孤单", "line": "你一走远，它便默默跟上；被发现后，又若无其事地看向星花。"},
    ),
    "钟摆星鸟": (
        {"name": "守时", "line": "它准点啄了三下枝头，催年年把赖床的尾巴从毯子里拔出来。"},
        {"name": "走神", "line": "它盯着倒走的影子发呆，连年年递来的亮片都忘了接。"},
        {"name": "爱唱旧歌", "line": "它哼起一段没有名字的旋律，年年听了很久，最后只说风有点凉。"},
    ),
}


VARIATIONS = {
    "月光蝌蚪": {"name": "银潮尾", "appearance": "尾端浮着一圈银蓝潮纹"},
    "覆苔石龟": {"name": "星苔背", "appearance": "龟背的苔痕像夜空一样细碎发亮"},
    "噬梦灵蝶": {"name": "暮环星翼", "appearance": "双翼外缘多了一道黄昏色的星环"},
    "提灯孢鹿": {"name": "极光茸角", "appearance": "茸角的灯火会缓慢流过极光般的颜色"},
    "纸箱穴獾": {"name": "月纸花纹", "appearance": "软毛上留着月白纸纹，像一封没有寄出的信"},
    "星壳水獭": {"name": "流星腹纹", "appearance": "腹部有一道暖金色的流星纹"},
    "雾鳃幼龙": {"name": "霜虹鳃羽", "appearance": "鳃羽在雾里折出很淡的霜虹"},
    "拾梦狐": {"name": "双月尾梢", "appearance": "尾梢分出两弯月色，跑动时彼此追逐"},
    "钟摆星鸟": {"name": "逆刻羽", "appearance": "胸前一枚羽纹会沿着钟声反向明灭"},
}

SHINY_LIGHT_FIELD = "pending_shiny_lights"


CREATURES_DATA = {
    "月光蝌蚪": {
        "ecosystem": "溪流",
        "description": "半透明的小家伙，尾巴在月光下会亮成柔软的银线。",
        "favorite_food": ["甜甜的山莓"],
        "liked_food": ["普通的野果", "新鲜的蘑菇"],
        "hated_food": ["野猪肉"],
        "outputs": {"rare": ("星光凝露", 0.30), "common": ("奇怪的矿石", 0.70)},
    },
    "覆苔石龟": {
        "ecosystem": "林地",
        "description": "背着青苔和小蘑菇的温顺石龟，慢，却从不会把谁落下。",
        "favorite_food": ["新鲜的蘑菇"],
        "liked_food": ["普通的野果", "甜甜的山莓"],
        "hated_food": [],
        "outputs": {"rare": ("活化岩石", 0.20), "common": ("一小撮奇怪的沙子", 0.80)},
    },
    "噬梦灵蝶": {
        "ecosystem": "星尘花园",
        "description": "翅膀由星云与流光构成。它不吃寻常食物，只会靠近有故事的旧光。",
        "favorite_food": [], "liked_food": [], "hated_food": [],
        "outputs": {"rare": ("幻梦之丝", 0.80), "common": ("星光凝露", 0.20)},
    },
    "提灯孢鹿": {
        "ecosystem": "林地",
        "description": "茸角悬着暖黄菌灯，走过的草叶会留下一点安稳的光。",
        "favorite_food": ["光之麦粒"],
        "liked_food": ["新鲜的蘑菇", "普通的野果"],
        "hated_food": ["野猪肉"],
        "outputs": {"rare": ("生长化肥", 0.05), "common": ("发光的蘑菇", 0.95)},
    },
    "纸箱穴獾": {
        "ecosystem": "林地",
        "description": "总能把旧纸箱改成巢穴的小獾，爪边常藏着捡来的零件。",
        "favorite_food": ["“今天也要开心”小饼干"],
        "liked_food": ["普通的野果", "新鲜的鱼肉"],
        "hated_food": ["暗影晶体"],
        "outputs": {"rare": ("机械齿轮", 0.10), "common": ("破损的零件", 0.90)},
    },
    "星壳水獭": {
        "ecosystem": "溪流",
        "description": "腹部抱着星壳的水獭，喜欢把圆润的贝壳排成歪歪扭扭的星座。",
        "favorite_food": ["鲜美的蟹腿肉"],
        "liked_food": ["新鲜的鱼肉", "水草"],
        "hated_food": [],
        "outputs": {"rare": ("月光珍珠", 0.05), "common": ("新鲜的鱼肉", 0.95)},
    },
    "雾鳃幼龙": {
        "ecosystem": "溪流",
        "description": "鳃羽会吐出薄雾的幼龙，凶巴巴的样子通常只能维持三秒。",
        "favorite_food": ["星之凝胶"],
        "liked_food": ["暗影晶体", "虚空残渣"],
        "hated_food": ["新鲜的鱼肉"],
        "outputs": {"rare": ("暗影晶体", 0.15), "common": ("虚空残渣", 0.85)},
    },
    "拾梦狐": {
        "ecosystem": "星尘花园",
        "description": "会从破碎梦境里拾回温柔片段的狐狸，尾尖总沾着一点未醒的星光。",
        "favorite_food": ["安抚的熏香"],
        "liked_food": ["纯净的记忆碎片", "破碎的梦境碎片"],
        "hated_food": [],
        "outputs": {"rare": ("纯净的记忆碎片", 0.05), "common": ("破碎的梦境碎片", 0.95)},
    },
    "钟摆星鸟": {
        "ecosystem": "星尘花园",
        "description": "胸口的羽纹像一枚小钟摆，有时会比世界早一步响起。",
        "favorite_food": ["机械齿轮"],
        "liked_food": ["奇怪的矿石", "遗落的星辉"],
        "hated_food": ["水草"],
        "outputs": {"rare": ("时间的沙漏", 0.03), "common": ("奇怪的矿石", 0.97)},
    },
}


INVITATION_RECIPES = {
    "提灯孢鹿": {"光之麦粒": 10, "新鲜的蘑菇": 10, "生长化肥": 3},
    "纸箱穴獾": {
        "一个完好的快递箱": 6, "一缕普通的红色毛线": 6,
        "破损的零件": 15, "机械齿轮": 8,
    },
    "星壳水獭": {"新鲜的鱼肉": 20, "鲜美的蟹腿肉": 10, "水草": 20},
    "雾鳃幼龙": {"星之凝胶": 5, "奇怪的矿石": 10, "暗影晶体": 15},
    "拾梦狐": {"纯净的记忆碎片": 4, "安抚的熏香": 2, "破碎的梦境碎片": 12},
    "钟摆星鸟": {"机械齿轮": 15, "奇怪的矿石": 12, "遗落的星辉": 5},
}


SOURCE_RULES = {
    "farm_weekly": {"species": "提灯孢鹿", "chance": 0.35, "pity": 3, "habitat": "林地"},
    "home_daily": {"species": "纸箱穴獾", "chance": 0.12, "pity": 8, "habitat": "林地"},
    "stream_donation": {"species": "星壳水獭", "chance": 0.30, "pity": 4, "habitat": "溪流"},
    "rift_purification": {"species": "雾鳃幼龙", "chance": 0.08, "pity": 12, "habitat": "溪流"},
    "memory_work": {"species": "拾梦狐", "chance": 0.25, "pity": 4, "habitat": "星尘花园"},
    "home_astrology": {"species": "钟摆星鸟", "chance": 0.25, "pity": 4, "habitat": "星尘花园"},
}


STORIES = {
    "月光蝌蚪": (
        "你第一次守到月光落进溪水时，它用尾巴写了一个歪歪的小圆。年年说那不是圆，是它记住了你。",
        "雨夜里它把微光分给迷路的小虫，自己暗了许久。年年蹲在岸边陪着，直到尾尖重新亮起来。",
        "后来每逢你晚归，溪面都会先出现一线银光。它已经不会说话，却比谁都早知道你回来了。",
    ),
    "覆苔石龟": (
        "它用了整整一个下午，从林地那头走到你的脚边。年年等得睡着了，醒来时龟背上多了一朵替她遮阳的小蘑菇。",
        "你发现它每天都会停在同一块空地。那里没有花，只有一枚很旧的脚印；年年没有追问，只放下一条小鱼干。",
        "第一场冬雨来时，它让所有小生灵躲到龟背的苔伞下。最后一个位置，一直留给你和年年。",
    ),
    "噬梦灵蝶": (
        "它从你掌心的旧物里听见了很远的回声。年年嘴上说只是灰尘进了眼睛，却握着你的袖口没有松开。",
        "某夜，蝶翼映出一扇没有门把的旧门。年年看了很久，只把额头靠在你肩上：“今天……先不打开。”",
        "那扇门后来化成一片安静星海。灵蝶落在你们中间，像替一段没有说完的往事，找到了可以停歇的地方。",
    ),
    "提灯孢鹿": (
        "它初来时不肯靠近，只在远处点亮一盏茸角。你走一步，它便多亮一盏，悄悄把归路铺到了林地深处。",
        "年年偷吃夜宵迷了路，嘴硬说自己在巡逻。孢鹿把她送回来，还贴心地没让茸灯照见她嘴角的鱼干屑。",
        "如今温室最暗的角落也有暖光。它不再回头确认你是否跟上——因为它已经相信，这里就是大家都会回来的地方。",
    ),
    "纸箱穴獾": (
        "它把第一个纸箱咬得满是洞，年年气得叉腰。第二天，晨光从那些洞里落下来，地上竟是一群奔跑的小猫。",
        "它的收藏里多了一枚磨旧的纽扣。没人知道来自哪里；只有刮风时，它会抱着纽扣缩进纸箱最深处。",
        "你们给旧纸箱补上新顶。它却把最好的一小块纸板推给年年，像是在说：再小的家，也会给重要的人留位置。",
    ),
    "星壳水獭": (
        "它送来的第一枚贝壳并不漂亮，边缘还有缺口。年年却郑重收进小袋子：“礼物好不好，才不是价签说了算。”",
        "溪水涨起时，它来回搬了一夜石头，护住月光蝌蚪的浅湾。天亮后只肯承认自己是在搭滑水坡。",
        "后来它排出的星座越来越完整，正中总有两颗挨得很近。你问名字，它抱住贝壳，笑得在水里翻了个跟头。",
    ),
    "雾鳃幼龙": (
        "它第一次想吓退你，只喷出一团巴掌大的雾。年年忍笑忍得肩膀发抖，还是认真夸它很有威严。",
        "一次雷雨后，你在桥下找到它。它死死护着一窝被冲散的小鱼，自己却怕得鳃羽都在发颤。",
        "它终于学会把雾铺成一道安静的虹。年年伸手去碰时，它悄悄低下头——那是幼龙只给家人的礼节。",
    ),
    "拾梦狐": (
        "它叼来一小片甜梦，里面是年年抱着吃不完的小鱼干。她笑了半天，又偷偷把梦分了一半给你。",
        "拾梦狐把那片冰冷的碎梦埋进星花下，连着三晚都趴在旁边守着。\n\n花开时，它叼出一枚暖乎乎的种子放到你掌心。年年轻轻挠了挠它的下巴：“这次不冷啦。走，回去给它加一块鱼肉。”",
        "最后一次，它什么也没叼回来，只蜷在你们身边睡着了。原来最想找到的梦，它已经醒着住进了里面。",
    ),
    "钟摆星鸟": (
        "它第一次鸣叫时，温室里所有钟都慢了一拍。年年趁机多睡了一分钟，醒来后坚称这是严谨的观测。",
        "星鸟曾为一段旧歌停下钟摆。年年听见熟悉的旋律，没有哭，只把最后一句轻轻哼完。",
        "后来它不再倒拨旧时光，只在你们准备出门时准点鸣响。过去不能重来，可明天仍有人一起抵达。",
    ),
}


EVENTS = (
    {"id": "forest_lantern", "habitat": "林地", "title": "走失的提灯", "text": "灌木后有一团暖光忽明忽暗，像是谁把回家的路弄丢了。", "materials": {"发光的蘑菇": 2, "水草": 2}, "helpers": ("提灯孢鹿", "覆苔石龟")},
    {"id": "forest_box", "habitat": "林地", "title": "被风叼走的纸箱", "text": "一个纸箱卡在树杈上，风每吹一下，里面就传来很轻的抓挠声。", "materials": {"一个完好的快递箱": 1, "一缕普通的红色毛线": 2}, "helpers": ("纸箱穴獾", "提灯孢鹿")},
    {"id": "forest_ring", "habitat": "林地", "title": "倒生蘑菇环", "text": "一圈蘑菇把伞盖埋进土里，根须却朝着天空轻轻摇晃。", "materials": {"新鲜的蘑菇": 4, "生长化肥": 1}, "helpers": ("覆苔石龟", "提灯孢鹿")},
    {"id": "forest_steps", "habitat": "林地", "title": "雨后陌生脚印", "text": "湿泥里多出一串小脚印，绕过每个巢穴，又在门边停了很久。", "materials": {"普通的野果": 3, "一小撮奇怪的沙子": 3}, "helpers": ("纸箱穴獾", "覆苔石龟")},
    {"id": "stream_tide", "habitat": "溪流", "title": "月潮漫堤", "text": "溪水无声涨过石阶，水面浮着一轮不属于今夜的月亮。", "materials": {"水草": 4, "冰凉的鹅卵石": 2}, "helpers": ("月光蝌蚪", "星壳水獭")},
    {"id": "stream_shell", "habitat": "溪流", "title": "被藏起的贝壳", "text": "岸边的贝壳全不见了，只剩一条湿漉漉的拖痕钻进桥洞。", "materials": {"新鲜的鱼肉": 3, "鲜美的蟹腿肉": 1}, "helpers": ("星壳水獭", "月光蝌蚪")},
    {"id": "stream_scale", "habitat": "溪流", "title": "雾中蜕鳞", "text": "薄雾里悬着一枚透明鳞片，碰一下便发出很小的心跳声。", "materials": {"虚空残渣": 5, "暗影晶体": 1}, "helpers": ("雾鳃幼龙", "星壳水獭")},
    {"id": "stream_song", "habitat": "溪流", "title": "瓶中旧歌", "text": "一只旧瓶逆流而来，瓶口漏出半句被水泡软的歌。", "materials": {"一小撮奇怪的沙子": 4, "星光凝露": 1}, "helpers": ("月光蝌蚪", "雾鳃幼龙")},
    {"id": "garden_clock", "habitat": "星尘花园", "title": "倒走的钟", "text": "花园里的影子开始倒着走，枝头传来一声比昨天更早的钟鸣。", "materials": {"机械齿轮": 4, "奇怪的矿石": 2}, "helpers": ("钟摆星鸟", "噬梦灵蝶")},
    {"id": "garden_dream", "habitat": "星尘花园", "title": "拾错的梦", "text": "一团陌生的梦落在花心，里面有人一直等着一扇没有开的门。", "materials": {"破碎的梦境碎片": 4, "安抚的熏香": 1}, "helpers": ("拾梦狐", "噬梦灵蝶")},
    {"id": "garden_eclipse", "habitat": "星尘花园", "title": "灵蝶遮月", "text": "成群微光停在穹顶，把月色剪成许多安静的小片。", "materials": {"星光凝露": 2, "遗落的星辉": 2}, "helpers": ("噬梦灵蝶", "拾梦狐")},
    {"id": "garden_meteor", "habitat": "星尘花园", "title": "无声流星雨", "text": "流星贴着花尖落下，没有声音，也没有灼热，像一场不愿惊醒谁的雨。", "materials": {"奇怪的矿石": 4, "星之凝胶": 1}, "helpers": ("钟摆星鸟", "拾梦狐")},
)
EVENTS_BY_ID = {event["id"]: event for event in EVENTS}


COMMON_COMMISSION_ITEMS = (
    "水草", "破渔网", "一小撮奇怪的沙子", "小杂鱼", "泥鳅", "罗非鱼", "小龙虾", "螃蟹", "河虾", "黄鳝",
    "皮皮虾", "普通的野果", "新鲜的蘑菇", "甜甜的山莓", "野猪肉", "冰凉的鹅卵石", "漂亮的贝壳", "奇怪的矿石", "破损的零件", "一个空的猫粮袋",
    "被咬过的充电线", "一撮被揉秃的猫毛", "一坨不明烧焦物", "新鲜的鱼肉", "发光的蘑菇", "鲫鱼", "鲤鱼", "青鱼", "鲶鱼", "草鱼",
    "鳜鱼", "带鱼", "蓝腮太阳鱼", "银光刀鱼", "河豚宝宝", "七彩神仙鱼", "断线水鬼", "星露萝卜", "暖阳番茄", "月铃南瓜",
    "雪绒莓", "猫薄荷麦", "暮色茄", "四季豆", "云絮草莓", "潮汐玉米", "红枫米", "霜晶卷心菜", "蜜糖薯", "月白莲藕",
)
MID_COMMISSION_ITEMS = (
    "鲈鱼", "黑鱼", "鳗鱼", "河豚", "虹鳟鱼", "多宝鱼", "三文鱼", "鳕鱼", "大闸蟹", "海胆",
    "幽灵虾", "锦绣龙虾", "发光水母", "肥美的鹿肉", "野蜂蜜", "奇异的鸟蛋", "黑松露", "百年灵芝", "龙骨草种子", "幽灵辣椒",
    "机械齿轮", "虚空残渣", "暗影晶体", "混沌之核", "生长化肥", "破碎的梦境碎片", "星光凝露", "活化岩石", "遗落的星辉", "星之凝胶",
    "月光珍珠", "纯净的记忆碎片", "安抚的熏香", "一个完好的快递箱", "鲜美的蟹腿肉",
)
RARE_COMMISSION_ITEMS = (
    "甲鱼", "鲟鱼", "龙鱼", "鲍鱼", "象拔蚌", "帝王蟹", "波士顿龙虾", "深海灯笼鱼", "巨型鱿鱼", "皇带鱼",
    "翻车鱼", "吸血鬼乌贼", "深渊盲眼鱼", "幻梦之丝", "时间的沙漏",
)
COMMISSION_POOL = tuple(
    [(item, 1) for item in COMMON_COMMISSION_ITEMS]
    + [(item, 3) for item in MID_COMMISSION_ITEMS]
    + [(item, 8) for item in RARE_COMMISSION_ITEMS]
)
assert len(COMMISSION_POOL) == 100
assert len({name for name, _ in COMMISSION_POOL}) == 100


def _today(value: datetime.date | str | None = None) -> str:
    if isinstance(value, datetime.date):
        return value.isoformat()
    return str(value or datetime.date.today().isoformat())


def week_key(day: datetime.date | str | None = None) -> str:
    date_value = datetime.date.fromisoformat(_today(day))
    year, week, _ = date_value.isocalendar()
    return f"{year}-W{week:02d}"


def habitat_level(gh: dict[str, Any], habitat: str) -> int:
    if habitat not in gh.get("ecosystems", []):
        return 0
    return max(1, min(3, int(dict(gh.get("ecosystem_levels") or {}).get(habitat, 1))))


def habitat_capacity(gh: dict[str, Any], habitat: str) -> int:
    return HABITAT_CAPACITY.get(habitat_level(gh, habitat), 0)


def placed_in_habitat(gh: dict[str, Any], habitat: str) -> list[dict[str, Any]]:
    return [c for c in gh.get("creatures", []) if c.get("ecosystem") == habitat]


def habitat_has_room(gh: dict[str, Any], habitat: str) -> bool:
    return len(placed_in_habitat(gh, habitat)) < habitat_capacity(gh, habitat)


def display_id(creature: dict[str, Any]) -> str:
    return f"#{int(creature.get('id', 0)):02d}"


def display_name(creature: dict[str, Any], *, with_species: bool = True) -> str:
    species = str(creature.get("name", "不知名的小家伙"))
    nickname = str(creature.get("nickname", "")).strip()
    if nickname and with_species:
        return f"{nickname}（{species}）"
    return nickname or species


def _least_used_personality(gh: dict[str, Any], species: str, creature_id: int) -> str:
    choices = [entry["name"] for entry in PERSONALITIES.get(species, ())]
    if not choices:
        return "安静"
    counts = Counter(
        c.get("personality")
        for c in gh.get("creatures", [])
        if c.get("name") == species and c.get("personality") in choices
    )
    minimum = min(counts.get(choice, 0) for choice in choices)
    tied = [choice for choice in choices if counts.get(choice, 0) == minimum]
    return tied[(max(1, int(creature_id)) - 1) % len(tied)]


def normalize_greenhouse(raw: Any) -> dict[str, Any]:
    gh = copy.deepcopy(raw) if isinstance(raw, dict) else {}
    gh["unlocked"] = bool(gh.get("unlocked", False))
    gh["ecosystems"] = list(dict.fromkeys(
        name for name in gh.get("ecosystems", []) if name in HABITATS
    ))
    levels = dict(gh.get("ecosystem_levels") or {})
    gh["ecosystem_levels"] = {
        habitat: max(1, min(3, int(levels.get(habitat, 1) or 1)))
        for habitat in gh["ecosystems"]
    }
    raw_creatures = [
        copy.deepcopy(c) for c in gh.get("creatures", []) if isinstance(c, dict)
    ]
    used_ids: set[int] = set()
    for creature in raw_creatures:
        try:
            creature_id = int(creature.get("id", 0))
        except (TypeError, ValueError):
            creature_id = 0
        if creature_id <= 0 or creature_id in used_ids:
            creature["id"] = 0
        else:
            creature["id"] = creature_id
            used_ids.add(creature_id)
    next_id = max(used_ids, default=0) + 1
    gh["creatures"] = []
    for creature in raw_creatures:
        if not int(creature.get("id", 0)):
            while next_id in used_ids:
                next_id += 1
            creature["id"] = next_id
            used_ids.add(next_id)
            next_id += 1
        species = str(creature.get("name", ""))
        creature["name"] = species
        creature["nickname"] = str(creature.get("nickname", "")).strip()[:12]
        creature["mood"] = max(0, min(100, int(creature.get("mood", 100))))
        creature["birth_date"] = str(creature.get("birth_date") or "1970-01-01")
        creature["last_breed_date"] = str(creature.get("last_breed_date") or "1970-01-01")
        creature["care_count"] = max(0, int(creature.get("care_count", 0)))
        creature["source"] = str(creature.get("source") or "legacy")
        ecosystem = creature.get("ecosystem")
        if species in CREATURES_DATA and (
            ecosystem not in gh["ecosystems"]
            or ecosystem != CREATURES_DATA[species]["ecosystem"]
        ):
            ecosystem = None
        creature["ecosystem"] = ecosystem
        if not creature.get("personality"):
            creature["personality"] = _least_used_personality(
                gh, species, int(creature["id"])
            )
        variation = creature.get("variation")
        creature["variation"] = (
            copy.deepcopy(variation)
            if isinstance(variation, dict) and variation.get("name")
            else None
        )
        gh["creatures"].append(creature)
    gh["next_creature_id"] = max(
        int(gh.get("next_creature_id", 1) or 1), max(used_ids, default=0) + 1
    )
    gh["harvest_bin"] = [str(item) for item in gh.get("harvest_bin", []) if str(item)]
    gh["notices"] = [str(item) for item in gh.get("notices", []) if str(item)][-20:]
    gh["last_feed_date"] = str(gh.get("last_feed_date") or "1970-01-01")
    gh["daily_feed_count"] = max(0, int(gh.get("daily_feed_count", 0)))
    gh["last_daily_update_date"] = str(gh.get("last_daily_update_date") or "1970-01-01")
    gh["habitat_bond"] = {
        habitat: max(0, int(value))
        for habitat, value in dict(gh.get("habitat_bond") or {}).items()
        if habitat in HABITATS
    }
    gh["pending_invitations"] = {
        str(name): copy.deepcopy(value)
        for name, value in dict(gh.get("pending_invitations") or {}).items()
        if name in INVITATION_RECIPES and isinstance(value, dict)
    }
    gh["source_progress"] = copy.deepcopy(dict(gh.get("source_progress") or {}))
    gh["external_invites"] = {
        str(name): max(0, int(value))
        for name, value in dict(gh.get("external_invites") or {}).items()
        if name in INVITATION_RECIPES
    }
    gh["discovered_species"] = list(dict.fromkeys(
        [str(name) for name in gh.get("discovered_species", []) if name in CREATURES_DATA]
        + [c["name"] for c in gh["creatures"] if c["name"] in CREATURES_DATA]
        + [name for name in gh["pending_invitations"] if name in CREATURES_DATA]
    ))
    gh["pending_event"] = copy.deepcopy(gh.get("pending_event")) if isinstance(gh.get("pending_event"), dict) else None
    gh["last_event_roll_date"] = str(gh.get("last_event_roll_date") or "")
    gh["last_event_at"] = float(gh.get("last_event_at", 0) or 0)
    gh["weekly_commission"] = copy.deepcopy(dict(gh.get("weekly_commission") or {}))
    gh["home_displays"] = [
        habitat for habitat in gh.get("home_displays", [])
        if habitat in gh["ecosystems"]
    ][:3]
    gh["rift_companion"] = copy.deepcopy(dict(gh.get("rift_companion") or {}))
    gh["weekly_links"] = copy.deepcopy(dict(gh.get("weekly_links") or {}))
    gh["weekly_rare_caps"] = copy.deepcopy(dict(gh.get("weekly_rare_caps") or {}))
    try:
        pending_shiny_lights = int(gh.get(SHINY_LIGHT_FIELD, 0) or 0)
    except (TypeError, ValueError):
        pending_shiny_lights = 0
    gh[SHINY_LIGHT_FIELD] = max(0, pending_shiny_lights)
    return gh


def pending_shiny_lights(gh: dict[str, Any]) -> int:
    try:
        return max(0, int(gh.get(SHINY_LIGHT_FIELD, 0) or 0))
    except (TypeError, ValueError):
        return 0


def store_shiny_light(gh: dict[str, Any]) -> int:
    remaining = pending_shiny_lights(gh) + 1
    gh[SHINY_LIGHT_FIELD] = remaining
    return remaining


def eligible_shiny_light_creatures(gh: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        creature for creature in gh.get("creatures", [])
        if not creature.get("variation") and creature.get("name") in VARIATIONS
    ]


def apply_shiny_light(
    gh: dict[str, Any], creature: dict[str, Any], *, consume_pending: bool,
) -> dict[str, str]:
    if creature.get("variation"):
        raise ValueError("creature already has a variation")
    variation = VARIATIONS.get(str(creature.get("name", "")))
    if not variation:
        raise ValueError("creature has no shiny variation")
    if consume_pending:
        remaining = pending_shiny_lights(gh)
        if remaining <= 0:
            raise ValueError("no pending shiny light")
        gh[SHINY_LIGHT_FIELD] = remaining - 1
    creature["variation"] = copy.deepcopy(variation)
    return copy.deepcopy(creature["variation"])


def add_creature(
    gh: dict[str, Any], species: str, *, source: str,
    ecosystem: str | None = None, today: str | None = None,
    variation: bool = False,
) -> dict[str, Any]:
    if species not in CREATURES_DATA:
        raise LookupError("unknown greenhouse creature")
    creature_id = max(1, int(gh.get("next_creature_id", 1) or 1))
    existing_ids = {int(c.get("id", 0)) for c in gh.get("creatures", [])}
    while creature_id in existing_ids:
        creature_id += 1
    creature = {
        "id": creature_id,
        "name": species,
        "nickname": "",
        "mood": 100,
        "ecosystem": ecosystem,
        "birth_date": _today(today),
        "last_breed_date": "1970-01-01",
        "care_count": 0,
        "source": str(source),
        "personality": _least_used_personality(gh, species, creature_id),
        "variation": copy.deepcopy(VARIATIONS[species]) if variation else None,
    }
    gh.setdefault("creatures", []).append(creature)
    gh["next_creature_id"] = creature_id + 1
    if species not in gh.setdefault("discovered_species", []):
        gh["discovered_species"].append(species)
    return creature


def resolve_creature(
    gh: dict[str, Any], reference: str, *, species: str | None = None,
    placed_only: bool = False,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    reference = str(reference or "").strip()
    creatures = [
        c for c in gh.get("creatures", [])
        if (not species or c.get("name") == species)
        and (not placed_only or bool(c.get("ecosystem")))
    ]
    if reference.startswith("#") and reference[1:].isdigit():
        wanted_id = int(reference[1:])
        matches = [c for c in creatures if int(c.get("id", 0)) == wanted_id]
    else:
        nickname_matches = [c for c in creatures if c.get("nickname") == reference]
        matches = nickname_matches or [c for c in creatures if c.get("name") == reference]
    return (matches[0], matches) if len(matches) == 1 else (None, matches)


def ambiguity_text(matches: list[dict[str, Any]]) -> str:
    return "、".join(
        f"{display_id(creature)} {display_name(creature)}" for creature in matches[:8]
    )


def personality_line(creature: dict[str, Any]) -> str:
    for entry in PERSONALITIES.get(str(creature.get("name")), ()):
        if entry["name"] == creature.get("personality"):
            return str(entry["line"])
    return "它安静地靠近了一点，像是已经认出了你的脚步声。"


def visible_story_segments(creature: dict[str, Any]) -> list[str]:
    care_count = max(0, int(creature.get("care_count", 0)))
    unlocked = sum(care_count >= threshold for threshold in (3, 10, 25))
    return list(STORIES.get(str(creature.get("name")), ())[:unlocked])


def care_mood_gain(creature: dict[str, Any], base: int, *, favorite: bool = False) -> int:
    if favorite and creature.get("variation"):
        return int(base) + 2
    return int(base)


def _roll(rng: Any) -> float:
    return float(rng.random() if hasattr(rng, "random") else rng())


def _choice(rng: Any, values: list[Any]) -> Any:
    return rng.choice(values) if hasattr(rng, "choice") else random.choice(values)


def clean_expired_invitations(gh: dict[str, Any], *, now: float) -> bool:
    changed = False
    pending = gh.setdefault("pending_invitations", {})
    for species, invitation in list(pending.items()):
        if float(invitation.get("expires_at", 0)) >= float(now):
            continue
        source = str(invitation.get("source", ""))
        rule = SOURCE_RULES.get(source)
        if rule:
            progress = gh.setdefault("source_progress", {}).setdefault(source, {})
            progress["count"] = max(
                int(progress.get("count", 0)), int(rule["pity"]) - 1
            )
        pending.pop(species, None)
        gh.setdefault("notices", []).append(
            f"【{species}】留下的气息已经淡了。别担心，下一次循着同样的足迹，更容易再遇见它。"
        )
        changed = True
    gh["notices"] = gh.get("notices", [])[-20:]
    return changed


def advance_source(
    gh: dict[str, Any], source: str, *, event_key: str,
    now: float | None = None, rng: Any = random,
) -> dict[str, Any]:
    now = float(now or time.time())
    if source not in SOURCE_RULES:
        raise LookupError("unknown greenhouse source")
    rule = SOURCE_RULES[source]
    species, habitat = str(rule["species"]), str(rule["habitat"])
    clean_expired_invitations(gh, now=now)
    progress = gh.setdefault("source_progress", {}).setdefault(source, {})
    if str(progress.get("last_key", "")) == str(event_key):
        return {"status": "duplicate", "species": species, "changed": False}
    if not gh.get("unlocked"):
        return {"status": "locked", "species": species, "changed": False}
    progress["last_key"] = str(event_key)
    if int(gh.setdefault("external_invites", {}).get(species, 0)) >= 2:
        return {"status": "capped", "species": species, "changed": True}
    pending = gh.setdefault("pending_invitations", {})
    if species in pending:
        return {"status": "pending", "species": species, "changed": True}
    if habitat not in gh.get("ecosystems", []) or not habitat_has_room(gh, habitat):
        return {"status": "no_room", "species": species, "changed": True}
    count = int(progress.get("count", 0)) + 1
    progress["count"] = count
    found = count >= int(rule["pity"]) or _roll(rng) < float(rule["chance"])
    if not found:
        return {"status": "trace", "species": species, "changed": True, "count": count}
    progress["count"] = 0
    pending[species] = {
        "species": species,
        "habitat": habitat,
        "source": source,
        "encountered_at": now,
        "expires_at": now + 48 * 60 * 60,
    }
    if species not in gh.setdefault("discovered_species", []):
        gh["discovered_species"].append(species)
    notice = (
        f"年年在通往【{habitat}】的小径边发现了【{species}】。"
        "它还没有走远；两天内准备好心意，再去温室邀请它吧。"
    )
    gh.setdefault("notices", []).append(notice)
    gh["notices"] = gh["notices"][-20:]
    return {"status": "encounter", "species": species, "changed": True, "notice": notice}


def record_greenhouse_source_progress(
    user_id: str, source: str, *, event_key: str,
    now: float | None = None, rng: Any = random,
) -> dict[str, Any]:
    """记录一次实际发生的跨系统机会，发生版本冲突时重试。"""
    from common.data_manager import commit_progression_operation, get_or_create_user

    last_result: dict[str, Any] = {"status": "unchanged", "changed": False}
    for _ in range(2):
        user = get_or_create_user(str(user_id))
        raw = copy.deepcopy(user.get("dream_greenhouse", {}))
        gh = normalize_greenhouse(raw)
        result = advance_source(
            gh, source, event_key=str(event_key), now=now, rng=rng
        )
        last_result = result
        if not result.get("changed"):
            return result
        try:
            commit_progression_operation(
                str(user_id), updates={"dream_greenhouse": gh},
                expected_attributes={"dream_greenhouse": raw},
                reason=f"greenhouse_source:{source}",
            )
            return result
        except ValueError as error:
            if "concurrent progression state" not in str(error):
                raise
    return {**last_result, "status": "concurrent", "changed": False}


def maybe_open_daily_event(
    gh: dict[str, Any], *, now: float | None = None,
    today: str | None = None, rng: Any = random,
) -> dict[str, Any] | None:
    now = float(now or time.time())
    today = _today(today)
    if gh.get("pending_event"):
        return gh["pending_event"]
    if gh.get("last_event_roll_date") == today:
        return None
    gh["last_event_roll_date"] = today
    if now - float(gh.get("last_event_at", 0)) < 30 * 60 * 60:
        return None
    occupied_habitats = [
        habitat for habitat in gh.get("ecosystems", [])
        if placed_in_habitat(gh, habitat)
    ]
    if not occupied_habitats or _roll(rng) >= 0.35:
        return None
    candidates = [event for event in EVENTS if event["habitat"] in occupied_habitats]
    chosen = copy.deepcopy(_choice(rng, candidates))
    chosen["opened_at"] = now
    gh["pending_event"] = chosen
    gh["last_event_at"] = now
    return chosen


def protected_commission_materials(
    gh: dict[str, Any], initial_costs: dict[str, dict[str, Any]],
) -> set[str]:
    protected: set[str] = set()
    built = set(gh.get("ecosystems", []))
    for habitat in HABITATS:
        if habitat not in built:
            protected.update(initial_costs.get(habitat, {}).get("materials", {}))
            continue
        level = habitat_level(gh, habitat)
        next_cost = HABITAT_UPGRADES.get(habitat, {}).get(level + 1, {})
        protected.update(next_cost.get("materials", {}))
    return protected


def weekly_commission_choices(
    user_id: str, gh: dict[str, Any], *, initial_costs: dict[str, dict[str, Any]],
    day: datetime.date | str | None = None,
) -> dict[str, Any]:
    current_week = week_key(day)
    existing = dict(gh.get("weekly_commission") or {})
    if existing.get("week") == current_week and existing.get("choices"):
        return existing
    built = [habitat for habitat in HABITATS if habitat in gh.get("ecosystems", [])]
    if not built:
        return {"week": current_week, "choices": [], "completed": False}
    date_value = datetime.date.fromisoformat(_today(day))
    iso_year, iso_week, _ = date_value.isocalendar()
    target = built[(iso_year * 53 + iso_week) % len(built)]
    protected = protected_commission_materials(gh, initial_costs)
    common = [item for item in COMMON_COMMISSION_ITEMS if item not in protected]
    middle = [item for item in MID_COMMISSION_ITEMS if item not in protected]
    rare = [item for item in RARE_COMMISSION_ITEMS if item not in protected]
    seed = int.from_bytes(
        hashlib.sha256(f"{user_id}:{current_week}:greenhouse".encode("utf-8")).digest()[:8],
        "big",
    )
    picker = random.Random(seed)
    picker.shuffle(common)
    picker.shuffle(middle)
    picker.shuffle(rare)
    choices = []
    for index in range(3):
        requirements = {common[index]: 9, middle[index]: 1, rare[index]: 1}
        choices.append({
            "id": index + 1,
            "habitat": target,
            "requirements": requirements,
            "points": 20,
        })
    return {"week": current_week, "choices": choices, "completed": False}


def notebook_unlocks(points: int) -> list[str]:
    value = max(0, int(points))
    unlocked = []
    if value >= 20:
        unlocked.append("一件能带回家摆放的小景")
    if value >= 60:
        unlocked.append("一页只在照料后显字的旧故事")
    if value >= 120:
        unlocked.append("一段会随天气轻轻变化的温室声景")
    return unlocked


def _safe_date(value: Any) -> datetime.date:
    try:
        return datetime.date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return datetime.date(1970, 1, 1)


def daily_greenhouse_settlement(
    raw: dict[str, Any], *, weather: str, today: datetime.date | str | None = None,
    rng: Any = random, protected_habitat: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    today_str = _today(today)
    today_date = datetime.date.fromisoformat(today_str)
    gh = normalize_greenhouse(raw)
    if gh.get("last_daily_update_date") == today_str:
        return gh, {"changed": False, "outputs": Counter(), "births": []}
    outputs: Counter[str] = Counter()
    for habitat in gh.get("ecosystems", []):
        level = habitat_level(gh, habitat)
        placed = sorted(placed_in_habitat(gh, habitat), key=lambda c: int(c["id"]))
        output_slots = HABITAT_OUTPUT_CAP[level]
        produced_here = 0
        for creature in placed:
            current_mood = int(creature.get("mood", 100))
            weather_delta = {
                "晴朗": 0, "烈日": -2,
                "细雨": 3, "暴雨": 2,
                "和风": 1, "狂风": -4,
                "薄雾": 1, "浓雾": -1,
                "霜风": 0, "寒潮": -4,
                "暖热": 1, "酷暑": -3,
                "远雷": -1, "雷暴": -5,
                "涨潮": 2, "风暴潮": -2,
                # 兼容旧存档与旧调用方。
                "微风": 2, "小雨": 5, "雷雨": -5,
            }.get(weather, 0)
            if creature.get("name") == "噬梦灵蝶":
                if weather_family(weather) == "晴空":
                    weather_delta += 15
                elif weather in {"暴雨", "雷暴", "雷雨"}:
                    weather_delta -= 10
            if str(habitat) == str(protected_habitat) and weather_delta < 0:
                weather_delta = 0
            mood_after_weather = current_mood + weather_delta
            info = CREATURES_DATA.get(str(creature.get("name")))
            if info and mood_after_weather > 50 and produced_here < output_slots:
                rare_item, rare_chance = info["outputs"]["rare"]
                common_item, _ = info["outputs"]["common"]
                item = rare_item if _roll(rng) < float(rare_chance) else common_item
                if creature.get("name") == "钟摆星鸟" and item == "时间的沙漏":
                    cap_key = "钟摆星鸟:时间的沙漏"
                    current_week = week_key(today_str)
                    if gh.setdefault("weekly_rare_caps", {}).get(cap_key) == current_week:
                        item = common_item
                    else:
                        gh["weekly_rare_caps"][cap_key] = current_week
                gh.setdefault("harvest_bin", []).append(item)
                outputs[item] += 1
                produced_here += 1
            decay = 10 if creature.get("name") == "噬梦灵蝶" else 5
            if creature.get("variation"):
                decay = max(0, decay - 1)
            creature["mood"] = max(0, min(100, mood_after_weather - decay))

    potential: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for creature in gh.get("creatures", []):
        if not creature.get("ecosystem"):
            continue
        mature = (today_date - _safe_date(creature.get("birth_date"))).days >= 3
        ready = (today_date - _safe_date(creature.get("last_breed_date"))).days >= 7
        if mature and ready and int(creature.get("mood", 0)) >= 90:
            potential[str(creature.get("name"))].append(creature)
    births: list[dict[str, Any]] = []
    for species, group in potential.items():
        group.sort(key=lambda c: int(c["id"]))
        for index in range(0, len(group) - 1, 2):
            if _roll(rng) >= 0.10:
                continue
            parent1, parent2 = group[index], group[index + 1]
            has_variation = _roll(rng) < 0.05
            offspring = add_creature(
                gh, species, source="breeding", today=today_str,
                variation=has_variation,
            )
            parent1["last_breed_date"] = today_str
            parent2["last_breed_date"] = today_str
            births.append(offspring)
            if has_variation:
                variation_name = offspring["variation"]["name"]
                notice = (
                    f"清晨的星光在新生的【{species}】身上多停了一会儿。"
                    f"它带着从未见过的【{variation_name}】，正安静等你去见它。"
                )
            else:
                notice = f"【{species}】的巢边多了一个软乎乎的小家伙，正跟着父母的呼吸轻轻动。"
            gh.setdefault("notices", []).append(notice)
    gh["notices"] = gh.get("notices", [])[-20:]
    gh["last_daily_update_date"] = today_str
    return gh, {"changed": True, "outputs": outputs, "births": births}


def discovered_output_items(gh: dict[str, Any]) -> set[str]:
    result: set[str] = set()
    owned = {str(c.get("name")) for c in gh.get("creatures", [])}
    for species in owned:
        info = CREATURES_DATA.get(species)
        if not info:
            continue
        result.add(str(info["outputs"]["rare"][0]))
        result.add(str(info["outputs"]["common"][0]))
    return result


def record_rift_companion_trip(
    user_id: str, *, settlement_key: str, today: str | None = None,
) -> dict[str, Any]:
    """派出所选温室伙伴参加本次探索，返回一次性战斗辅助效果。"""
    from common.data_manager import commit_progression_operation, get_or_create_user

    user = get_or_create_user(str(user_id))
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    selected = dict(gh.get("rift_companion") or {})
    if not selected.get("creature_id"):
        return {"used": False}
    current_week = week_key(today)
    if gh.setdefault("weekly_links", {}).get("rift_companion") == current_week:
        return {"used": False}
    creature, _ = resolve_creature(gh, f"#{int(selected['creature_id'])}", placed_only=True)
    if not creature:
        return {"used": False}
    gh["weekly_links"]["rift_companion"] = current_week
    creature["care_count"] = int(creature.get("care_count", 0)) + 1
    gh.setdefault("notices", []).append(
        f"{display_name(creature)}陪你穿过了一次裂隙。它什么战利品也没带走，只把你的脚步记进了手记。"
    )
    try:
        commit_progression_operation(
            str(user_id), updates={"dream_greenhouse": gh},
            expected_attributes={"dream_greenhouse": raw},
            reason=f"greenhouse_rift_companion:{settlement_key}",
        )
    except ValueError:
        return {"used": False}
    creature_name = str(creature.get("name", ""))
    if any(word in creature_name for word in ("钟摆", "星鸟", "灵蝶")):
        battle_effect = "preview"
    elif any(word in creature_name for word in ("石龟", "穴獾", "星壳")):
        battle_effect = "shield"
    elif any(word in creature_name for word in ("孢鹿", "水獭", "拾梦狐")):
        battle_effect = "heal"
    else:
        battle_effect = "resist"
    return {
        "used": True,
        "companion": {
            "name": display_name(creature),
            "species": creature_name,
            "effect": battle_effect,
        },
        "text": (
            f"{display_name(creature)}贴着你的脚边跟进裂隙。"
            "裂隙风刚吹过来，年年便把小家伙的披巾重新系紧，又把它往你们中间推了推。\n\n"
            "“走中间。真有东西扑过来，只许帮一次，剩下的交给我们。别学某个笨蛋一个劲往前冲。”"
        ),
    }
