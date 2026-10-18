"""逢魔之刻的纯规则、生态关系与玩家可见文本。

本模块不读写数据库，也不依赖 NoneBot。探索插件负责把这里给出的
场景接入原有战斗；资产、体力和奖励仍只走原来的裂隙结算事务。
"""
from __future__ import annotations

import datetime
import random
from typing import Any, Mapping, Sequence


OMEN_START_HOUR = 17
OMEN_END_HOUR = 19
OMEN_NATURAL_CHANCE = 0.50
OMEN_DIFFICULTY_MULTIPLIER = 2.0
OMEN_REWARD_MULTIPLIER = 2.0
OMEN_ARTISAN_FRAGMENT_THRESHOLD = 50_000
OMEN_MIRROR_DURATION_SECONDS = 24 * 60 * 60


OMEN_OPENING_TEXT = (
    "黄昏像被谁从中间撕开，裂口里渗出的光一寸寸暗了下去。\n"
    "年年忽然停住脚步。她没有像平时那样立刻扑上去，只把你往身后拽了半步：\n"
    "“……逢魔之刻到了。里面的家伙不只在等我们，它们也在找彼此。”"
)


# 用户提供的四段文本是锁定素材。后续只能按对应生态结果整段调用，
# 不允许拆句、润色或用模板重写。
WHISPERING_SHADOW_SWARM_TEXT = (
    "“喵呜！两脚兽你看！”年年紧紧抱住你的大腿，尾巴上的毛炸成了一把小伞。裂隙中，密密麻麻的【低语之影】像一锅沸腾的黑芝麻糊一样挤在一起，足足有二三十只！\n"
    "“虽然它们单个很弱，但聚在一起连本小姐都觉得有点麻烦了……不过！”年年突然眼睛一亮，擦了擦口水，“打赢了的话，掉落的虚空残渣是不是可以换好多好多小鱼干？两脚兽，为了零食仓库，冲鸭！”"
)

GLITCH_SPRITE_DEVOUR_TEXT = (
    "裂隙的阴影中，几只【闪烁的故障精怪】正在漫无目的地游荡。突然，一股令人窒息的死寂降临。一只巨大的高阶虚空巨兽撕裂空间，连咀嚼都没有，一口便将精怪们吞噬殆尽，随后满眼猩红地盯上了你们！\n"
    "“呜哇！太残暴了！它连骨头都不吐！”年年吓得躲到了你背后，但小爪子却死死抓着你的衣角，“等、等一下！那个大怪物肚子里，是不是还亮着精怪掉落的晶体？两脚兽，把它揍趴下，我们要把它吃进去的战利品全爆出来喵！”"
)

HELLFIRE_CHRONO_HEAVY_TEXT = (
    "透过裂隙的迷雾，你们目睹了一场惨烈的领地争夺。浑身沐浴着地狱火的恶兽与挥舞着时钟秒针的机械蜂战作一团！伴随着一阵震耳欲聋的轰鸣，机械蜂被撕成碎片，而恶兽也大口喘着粗气，身上布满了恐怖的齿轮割伤，暗红色的血液滴落在地。\n"
    "“它受伤了！它快不行了！”年年从你身后探出半个小脑袋，蓝色的眼眸里闪烁着狡黠的光芒。她轻轻推了推你的后背：“现在它就像被拔了刺的仙人掌！趁他病，要他命！去吧，两脚兽，本小姐在精神上给予你最高级别的声援！”"
)

COLLECTOR_FLEE_TEXT = (
    "【收藏家】正准备对你们的背包下手，裂隙深处突然传来了一声属于神话级巨兽的咆哮。收藏家的动作僵在半空，发出一声怪叫，连滚带爬地钻进虚空逃走了，慌乱中，他的口袋里掉出了几个闪亮的东西。\n"
    "巨兽缓缓踱步而出。年年一边警惕地盯着巨兽，一边用尾巴悄悄把收藏家掉落的【暗影晶体】扫到自己脚下：“哼，算他跑得快。不过这家伙掉的零花钱，本小姐就勉为其难地收下啦。接下来……就剩眼前这个大麻烦了。”"
)


# 群体数量与协作强度逐怪配置。这里没有按战力区间套用的通用分档；
# 每个数量都来自该怪物原有形态、行动方式和群体组织能力。
PACK_PROFILES: dict[str, dict[str, Any]] = {
    "whispering_shadow": {
        "count": (20, 30), "formation_base": 7.2, "per_extra": 0.10,
        "cooperation": 1.25, "loot_pool": 4,
        "buff_name": "众影同声",
        "text": WHISPERING_SHADOW_SWARM_TEXT,
    },
    "flickering_glitch_sprite": {
        "count": (14, 22), "formation_base": 6.4, "per_extra": 0.12,
        "cooperation": 1.20, "loot_pool": 4,
        "buff_name": "错帧换位",
        "text": (
            "彩色乱码忽然一层叠上一层，成群的【闪烁的故障精怪】互相借着残影换位。"
            "每当你看清一只，另外几只便从它刚才的位置钻出来。\n"
            "年年被晃得耳朵直抖，索性用尾巴遮住半边眼睛："
            "“别追亮光，盯住最先发出滋滋声的那只！它们在拿彼此当门用喵！”"
        ),
    },
    "gluttonous_slime": {
        "count": (6, 10), "formation_base": 4.2, "per_extra": 0.22,
        "cooperation": 1.18, "loot_pool": 3,
        "buff_name": "黏潮分担",
        "text": (
            "几团【贪食的史莱姆】挤成一堵会呼吸的软墙，前排吞下冲击，后排立刻从缝隙里伸出黏滑触须。\n"
            "年年护住自己的小鱼干袋，脸色一下认真起来："
            "“它们不是在排队吃饭，是想连锅一起端走！先把黏在最下面的那团揪出来！”"
        ),
    },
    "anxious_gear_swarm": {
        "count": (2, 4), "formation_base": 2.4, "per_extra": 0.48,
        "cooperation": 1.35, "loot_pool": 3,
        "buff_name": "无尽啮合",
        "text": (
            "数股【焦虑的齿轮群】彼此咬合，细碎零件迅速拼成一台没有固定形状的战争机械。"
            "一处刚被打散，另一处便把缺口重新补齐。\n"
            "年年贴着地面听了听震动，抬爪指向转得最慢的一环："
            "“它们把害怕藏在转声里了。咬住那枚不敢加速的齿轮，整团都会乱掉！”"
        ),
    },
    "echoing_nightmare": {
        "count": (4, 7), "formation_base": 3.5, "per_extra": 0.28,
        "cooperation": 1.16, "loot_pool": 3,
        "buff_name": "恐惧叠唱",
        "text": (
            "数只【回声梦魇】把同一声哭喊来回传递，声音每绕过一具身体就沉重一分，最后像铁锤般砸向意识。\n"
            "年年用两只手捂住你的耳朵，自己却疼得咬紧小虎牙："
            "“听本小姐的心跳，不许听它们！真正的声音只有一个，剩下的都在撒谎。”"
        ),
    },
    "void_leviathan_larva": {
        "count": (5, 8), "formation_base": 4.0, "per_extra": 0.30,
        "cooperation": 1.22, "loot_pool": 3,
        "buff_name": "环渊护幼",
        "text": (
            "一群【虚空利维坦幼体】首尾相衔，在半空盘成不断收紧的黑色漩涡。"
            "它们没有争抢猎物，反而轮流替同伴挡下最危险的方向。\n"
            "年年盯着漩涡中心，爪尖缓缓亮起金光："
            "“小的不代表笨。它们在护着中间那只——把圈撕开，不然会一起咬下来！”"
        ),
    },
    "catnip_elemental": {
        "count": (4, 7), "formation_base": 3.4, "per_extra": 0.26,
        "cooperation": 1.30, "loot_pool": 3,
        "buff_name": "猫薄荷风暴狂热",
        "text": (
            "几只【猫薄荷精】把香气拧成看不见的绳索，一缕诱人靠近，一缕悄悄缠住脚踝。\n"
            "年年的瞳孔一下放大，又猛地抱住自己的尾巴，憋得脸颊通红："
            "“卑、卑鄙！居然拿这个考验猫……你走前面，本小姐绝对没有腿软！”"
        ),
    },
    "data_wraith": {
        "count": (3, 6), "formation_base": 3.0, "per_extra": 0.32,
        "cooperation": 1.24, "loot_pool": 3,
        "buff_name": "残页覆写",
        "text": (
            "数只【数据怨灵】互相覆盖残缺的身体，一只负责抹去道路，一只篡改距离，另一只把你们刚才的动作重新播放。\n"
            "年年在地上重重踩下一枚爪印："
            "“记住这里！它们能改眼前的路，改不了本小姐刚刚留下的抓痕。”"
        ),
    },
    "moonlit_moth": {
        "count": (5, 9), "formation_base": 3.6, "per_extra": 0.24,
        "cooperation": 1.18, "loot_pool": 3,
        "buff_name": "伪月鳞幕",
        "text": (
            "成群【月光蛾】轮番振翅，银白鳞粉在空中叠成一轮虚假的满月，月影所照之处连方向都变得温柔而危险。\n"
            "年年把额头贴到你的手背上，强迫自己移开视线："
            "“那轮月亮在哄人睡觉……别抬头。跟着本小姐的尾巴尖走！”"
        ),
    },
    "echoing_pixie": {
        "count": (4, 8), "formation_base": 3.2, "per_extra": 0.27,
        "cooperation": 1.26, "loot_pool": 3,
        "buff_name": "回声齐奏",
        "text": (
            "一群【回声精灵】把彼此的笑声藏进翅膀，每一次振翅都会从不同方向放出同一道法术。\n"
            "年年伏低身体，蓝眸只追着地上的影子："
            "“天上全是假动作。影子不会替它们说谎——等重叠的时候一起扑！”"
        ),
    },
    "moonshadow_moth": {
        "count": (3, 5), "formation_base": 2.7, "per_extra": 0.36,
        "cooperation": 1.28, "loot_pool": 2,
        "buff_name": "影翅同拍",
        "text": (
            "几只【月影蛾】分别藏进不同深浅的阴影，翅膀却保持着同一节拍。"
            "月光每暗一分，扑来的利影便多上一层。\n"
            "年年反手握紧你，声音压得很轻："
            "“别数影子，数翅膀。它们共用一个拍子，我们只需要打断一次。”"
        ),
    },
}

# 怪群不再只是“同一条血量乘一个数量”。behavior 决定玩家该怎样拆散阵形，
# cohesion 是阵形能承受的有效干扰次数；两者都随征兆写进本场状态。
PACK_BEHAVIOR_PROFILES: dict[str, tuple[str, int]] = {
    "whispering_shadow": ("echo", 4),
    "flickering_glitch_sprite": ("relay", 3),
    "gluttonous_slime": ("wall", 4),
    "anxious_gear_swarm": ("mesh", 3),
    "echoing_nightmare": ("chorus", 3),
    "void_leviathan_larva": ("ring", 4),
    "catnip_elemental": ("scent", 3),
    "data_wraith": ("rewrite", 3),
    "moonlit_moth": ("powder", 3),
    "echoing_pixie": ("sync", 3),
    "moonshadow_moth": ("shadow", 4),
}


# 界域死斗使用逐怪招式名，结果卡不会把不同怪物的攻击写成同一套模板。
RIVALRY_ATTACK_NAMES = {
    "primordial_chimera": "万相吞噬",
    "hellfire_beast": "狱火撕咬",
    "chrono_wasp": "断秒蜂针",
    "glitched_mimic": "错码噬咬",
    "the_collector": "藏品锁链",
    "paradox_engine": "矛盾崩解",
    "voracious_archive": "合页封噬",
    "memory_devourer": "记忆啃蚀",
    "black_hole_sun": "视界坠落",
    "starforged_guardian": "燃星贯枪",
    "gatekeeper_of_silence": "沉默横断",
    "forgotten_hero_echo": "无名旧剑",
    "mirror_realm_phantom": "镜界折返",
    "doppelganger": "伪身逆袭",
    "sands_of_time_wyrm": "千年沙蚀",
    "runic_guardian": "镇界符拳",
    "scribe_of_fate": "宿命定稿",
    "weaver_of_fate": "断命丝网",
    "null_sentinel": "归零裁断",
    "primordial_spirit": "原初迸发",
}


ALLIANCE_SCENES: tuple[dict[str, Any], ...] = (
    {
        "members": ("aberrant_eye", "whispering_shadow"),
        "winner": "aberrant_eye", "difficulty": 1.80, "loot_pool": 2,
        "text": (
            "【畸变之眼】悬在裂隙上空，替地面的低语之影锁住每一个视线死角。"
            "影子则沿着它目光扫过的缝隙悄无声息地爬近。\n"
            "年年背贴着你，尾巴在两人脚边圈出一小块安全地："
            "“眼睛负责找，影子负责咬。它眨眼时一起换方向，别让它们把我们分开！”"
        ),
    },
    {
        "members": ("mist_singer", "deepdream_jellyfish"),
        "winner": "deepdream_jellyfish", "difficulty": 1.72, "loot_pool": 2,
        "text": (
            "【迷雾歌者】把歌声揉进【深梦水母】的伞膜，水母每一次收缩，雾里便多出一段会让人沉睡的旋律。\n"
            "年年掐了掐自己的脸，疼得眼角泛起一点水光："
            "“先别心疼本小姐！捂住口鼻，歌是从它身体里呼出来的。”"
        ),
    },
    {
        "members": ("stardust_siren", "moonlit_moth"),
        "winner": "stardust_siren", "difficulty": 1.76, "loot_pool": 2,
        "text": (
            "【星尘海妖】的歌声牵引月光蛾群，银鳞沿着旋律排列成一条通往深渊的假路。\n"
            "年年一爪抓碎脚边最亮的鳞粉，冲你露出小虎牙："
            "“唱歌的负责骗耳朵，扑翅膀的负责骗眼睛。那就两个都别信，只信本小姐！”"
        ),
    },
    {
        "members": ("runic_guardian", "celestial_chanter"),
        "winner": "runic_guardian", "difficulty": 1.82, "loot_pool": 2,
        "text": (
            "【天穹咏唱者】每念出一个古老音节，【符文守卫】身上的石纹便亮起一层，攻守像被同一份乐谱牢牢扣住。\n"
            "年年踩住滚到脚边的碎石，仰头盯住咏唱者换气的一瞬："
            "“石头听歌才会动。让它先闭嘴，本小姐就能把大块头拆开！”"
        ),
    },
    {
        "members": ("crystalline_scorpion", "starlight_elemental"),
        "winner": "crystalline_scorpion", "difficulty": 1.68, "loot_pool": 2,
        "text": (
            "【星光元素】钻进水晶蝎的甲壳，让每一块晶面都能折出致命光束；蝎尾则替它守住无法凝形的核心。\n"
            "年年眯起被晃疼的眼睛，指向甲壳下一点不肯发亮的暗斑："
            "“它们把弱点藏在彼此身体里了。打那块不反光的地方！”"
        ),
    },
    {
        "members": ("guardian_drake", "stardust_siren"),
        "winner": "guardian_drake", "difficulty": 1.74, "loot_pool": 2,
        "text": (
            "【深渊守护幼龙】用双翼替星尘海妖挡住正面，海妖的歌则沿鳞片缝隙钻出，替它扰乱所有来袭者。\n"
            "年年没有贸然扑上去，只把爪尖轻轻抵住你的掌心："
            "“一个护得太认真，一个躲得太安心。把歌声逼出翅膀，它们就顾不上彼此了。”"
        ),
    },
)


RIVALRY_SCENES: tuple[dict[str, Any], ...] = (
    {
        "members": ("flickering_glitch_sprite", "primordial_chimera"),
        "outcomes": ({
            "winner": "primordial_chimera", "injury": 1.0,
            "result": "full_kill", "text": GLITCH_SPRITE_DEVOUR_TEXT,
        },),
    },
    {
        "members": ("chrono_wasp", "hellfire_beast"),
        "outcomes": (
            {
                "winner": "hellfire_beast", "injury": 0.50,
                "result": "heavy", "text": HELLFIRE_CHRONO_HEAVY_TEXT,
            },
            {
                "winner": "chrono_wasp", "injury": 0.70,
                "result": "moderate",
                "text": (
                    "地狱火一次次扑向时之侵蚀者，却总被错开的秒针送回燃起之前。"
                    "最后一根蜂针贯穿恶兽的炉心，机械蜂的翅膀也被余焰烧得残缺不全。\n"
                    "年年盯住它断断续续的钟纹，轻轻推了你一下："
                    "“它赢了，可借来的时间快还不起啦。趁秒针还在发抖，上！”"
                ),
            },
            {
                "winner": "hellfire_beast", "injury": 0.85,
                "result": "light",
                "text": (
                    "恶兽用火焰封死每一条时间缝隙，逼得机械蜂只能正面迎击。"
                    "一声爆响后，断裂的秒针插在地上，恶兽只是肩侧多了一道冒烟的割痕。\n"
                    "年年抿紧嘴唇，把你往后拽了半步："
                    "“别被那点伤骗了，它的火还很凶。要打就跟紧本小姐，一步都不许慢！”"
                ),
            },
        ),
    },
    {
        "members": ("the_collector", "primordial_chimera"),
        "outcomes": ({
            "winner": "primordial_chimera", "injury": 0.90,
            "result": "flee", "text": COLLECTOR_FLEE_TEXT,
            "side_loot": {"暗影晶体": (2, 4)},
        },),
    },
    {
        "members": ("glitched_mimic", "the_collector"),
        "outcomes": (
            {
                "winner": "glitched_mimic", "injury": 0.85, "result": "light",
                "text": (
                    "收藏家刚把手伸进故障宝箱，箱盖便露出一排乱码般的尖牙。"
                    "他舍不得松开已经摸到的金币，硬生生被拖着撞了半条走廊，最后只剩一只袖子逃进黑暗。\n"
                    "年年看着还在嚼袖扣的宝箱，默默把自己的钱袋藏到身后："
                    "“贪心的跑了，嘴馋的还在。这个……本小姐一点也不同情他！”"
                ),
            },
            {
                "winner": "the_collector", "injury": 0.70, "result": "moderate",
                "text": (
                    "收藏家故意丢出一枚假金币。故障宝箱张口吞下的瞬间，他将整条锁链勒进箱缝，终于把乱咬的箱盖死死捆住。"
                    "可他的一只手套和半截衣袖也留在了牙缝里。\n"
                    "年年嫌弃地踢开那枚假金币："
                    "“两个骗子打架，剩下的当然还是骗子。盯紧背包，我们去讨账！”"
                ),
            },
        ),
    },
    {
        "members": ("chrono_wasp", "paradox_engine"),
        "outcomes": (
            {
                "winner": "paradox_engine", "injury": 0.50, "result": "heavy",
                "text": (
                    "机械蜂试图偷走悖论引擎的下一秒，引擎却同时宣告那一秒已经发生、从未发生。"
                    "钟翼在矛盾中碎裂，引擎自身也卡在两种结果之间反复震颤。\n"
                    "年年用爪尖点住它忽明忽暗的核心："
                    "“它把自己也绕晕啦。别等它想明白，快把两边一起按住！”"
                ),
            },
            {
                "winner": "chrono_wasp", "injury": 0.35, "result": "pyrrhic",
                "text": (
                    "秒针贯穿悖论核心的同时，矛盾的法则也沿蜂针爬进机械蜂体内。"
                    "引擎散架了，胜者却一会儿存在、一会儿只剩影子。\n"
                    "年年屏住呼吸，等它重新显形的刹那亮出爪尖："
                    "“它只剩这一秒是真的。抓住了，就别让它再借下一秒！”"
                ),
            },
        ),
    },
    {
        "members": ("voracious_archive", "memory_devourer"),
        "outcomes": (
            {
                "winner": "voracious_archive", "injury": 0.70, "result": "moderate",
                "text": (
                    "贪婪书库张开无数书页，要把记忆吞噬者连同它吃下的往事一起收录。"
                    "吞噬者撕走了大片目录，最终仍被合拢的书脊压进字缝。\n"
                    "年年捡起一张已经忘记标题的纸，难过只停了一瞬便把它护进怀里："
                    "“不许再吃了。别人的回忆不是你的夜宵。”"
                ),
            },
            {
                "winner": "memory_devourer", "injury": 0.50, "result": "heavy",
                "text": (
                    "记忆吞噬者从每一页里咬走“书库为何存在”的答案。"
                    "庞大的书架忘了该如何闭合，轰然倒塌；吞噬者也被成千上万段残忆撑得步履蹒跚。\n"
                    "年年没有去看散落的故事，只握紧你的手："
                    "“先把它揍趴下。我们的事，一点都不给它吃。”"
                ),
            },
        ),
    },
    {
        "members": ("starforged_guardian", "black_hole_sun"),
        "outcomes": (
            {
                "winner": "black_hole_sun", "injury": 0.85, "result": "light",
                "text": (
                    "星铸守护者将长枪钉入黑洞太阳，试图守住身后的残星。"
                    "枪身一寸寸被引力吞没，守护者最终连同誓言一起坠入暗日，只在其表面留下细长裂光。\n"
                    "年年望着那道几乎看不见的伤，声音压得很低："
                    "“它赢得太轻松了……但那个人守出来的裂缝还在。我们就从那里下爪。”"
                ),
            },
            {
                "winner": "starforged_guardian", "injury": 0.35, "result": "pyrrhic",
                "text": (
                    "守护者燃尽铠甲里的每一粒星尘，将黑洞太阳钉死在熄灭的长枪上。"
                    "暗日崩散时，它也只剩半副跪立的甲胄。\n"
                    "年年看了那副残甲一会儿，轻轻垂下尾巴："
                    "“它没有退。我们也认真一点……给这场守护一个不会被黑暗吞掉的结尾。”"
                ),
            },
        ),
    },
    {
        "members": ("forgotten_hero_echo", "gatekeeper_of_silence"),
        "outcomes": (
            {
                "winner": "gatekeeper_of_silence", "injury": 0.70, "result": "moderate",
                "text": (
                    "被遗忘的英雄一次次报出无人记得的名号，沉默看门人则用长戟挡住每一步。"
                    "最后一声名字消散后，英雄之影倒下，看门人的甲缝也被旧剑劈开。\n"
                    "年年悄悄记住了那段没说完的发音，随后朝看门人龇起小虎牙："
                    "“门守住了，可它忘了为什么守。我们去问个明白。”"
                ),
            },
            {
                "winner": "forgotten_hero_echo", "injury": 0.50, "result": "heavy",
                "text": (
                    "英雄之影没有试图破门，只把旧剑一次次落在同一道甲缝。"
                    "看门人终于跪倒，英雄也因耗尽最后一段传说而变得近乎透明。\n"
                    "年年轻轻吸了吸鼻子，嘴上仍倔强："
                    "“快点打赢它。至少这一次，有我们看见它站到最后。”"
                ),
            },
        ),
    },
    {
        "members": ("doppelganger", "mirror_realm_phantom"),
        "outcomes": (
            {
                "winner": "mirror_realm_phantom", "injury": 0.50, "result": "heavy",
                "text": (
                    "二重身复制镜界幻影，幻影又从镜面复制回去。"
                    "真假在无数次折返中越叠越薄，直到一面镜子突然碎裂，剩下的幻影也布满相同裂痕。\n"
                    "年年闭上一只眼，只看你脚下真实的影子："
                    "“别管它像谁。会陪本小姐回家的那个才是真的——剩下这只，揍碎！”"
                ),
            },
            {
                "winner": "doppelganger", "injury": 0.70, "result": "moderate",
                "text": (
                    "二重身故意露出一个并不存在的破绽。镜界幻影照着复制，反被那道错误从内部撕开。"
                    "胜者吞下破碎倒影，自己的轮廓也开始不断错位。\n"
                    "年年抓紧你的衣角，蓝眸一眨不眨："
                    "“它现在谁都像，就是不像自己。趁它还没挑好脸，出爪！”"
                ),
            },
        ),
    },
    {
        "members": ("runic_guardian", "sands_of_time_wyrm"),
        "outcomes": (
            {
                "winner": "sands_of_time_wyrm", "injury": 0.70, "result": "moderate",
                "text": (
                    "符文巨兵不断重写防壁，时之沙龙便让每一道新符文在完成前先老去千年。"
                    "石躯最终风化成沙，沙龙也被崩落的古老刻印割开数道深伤。\n"
                    "年年从沙里扒出一枚还亮着的符文，朝巨龙晃了晃："
                    "“它没能把这一笔熬坏。用这个照住伤口，别让它躲回时间里！”"
                ),
            },
            {
                "winner": "runic_guardian", "injury": 0.50, "result": "heavy",
                "text": (
                    "巨兵将守护符文刻进自己正在老去的身体，任由石甲化沙也没有松手。"
                    "时之沙龙被镇在断裂的法阵下，巨兵胸前的核心同样只剩微光。\n"
                    "年年望着那双仍不肯放下的石拳，小声嘀咕："
                    "“固执得像某个笨蛋……好啦，剩下这一架由我们接手。”"
                ),
            },
        ),
    },
    {
        "members": ("scribe_of_fate", "weaver_of_fate"),
        "outcomes": (
            {
                "winner": "scribe_of_fate", "injury": 0.50, "result": "heavy",
                "text": (
                    "命运织者牵动万千丝线，宿命书记官便把每一条可能逐字写成已经发生。"
                    "织网被墨迹压垮，书记官的笔尖也被反卷的丝线勒出裂口。\n"
                    "年年一爪按住还在自行书写的纸页："
                    "“不许替我们写结局。两脚兽，我们自己的那一页自己抢回来！”"
                ),
            },
            {
                "winner": "weaver_of_fate", "injury": 0.35, "result": "pyrrhic",
                "text": (
                    "织者把书记官落下的每个字拆成丝线，书记官又用最后一滴墨把所有丝线写成断裂。"
                    "纸页燃尽后，只剩命运织者挂在残网上，几乎无力落地。\n"
                    "年年用尾巴卷走一根试图缠上你的线："
                    "“它连自己都快织不住啦。趁现在，把爪子伸给本小姐！”"
                ),
            },
        ),
    },
    {
        "members": ("null_sentinel", "primordial_spirit"),
        "outcomes": (
            {
                "winner": "null_sentinel", "injury": 0.35, "result": "pyrrhic",
                "text": (
                    "原初之灵不断诞生新的可能，虚无看守便让每一种可能在成形前归于空白。"
                    "光与无在裂隙中央互相磨灭，最后只剩看守者半跪在一片失去颜色的地面。\n"
                    "年年望着消散的微光，眼里掠过一丝说不清的难过，很快又亮起爪尖："
                    "“别让它继续擦掉东西了……我们还在这里，就不许它把一切都变成空白。”"
                ),
            },
            {
                "winner": "primordial_spirit", "injury": 0.50, "result": "heavy",
                "text": (
                    "虚无看守抹去一层光，原初之灵便从空白里生出两层新的颜色。"
                    "看守最终崩解，原初之灵也因反复重塑而缩成一团不稳定的微光。\n"
                    "年年下意识朝那团光伸出手，又在触碰前停住："
                    "“好熟悉……不对，现在不是发呆的时候。它已经认不出我们了，小心！”"
                ),
            },
        ),
    },
)


OMEN_EXCLUDED_MONSTERS = {
    "tear_stained_teddy", "quantum_squirrel", "the_auditor",
    "nyan_02_omega", "nyan_03_genesis_alpha", "god_is_typing",
    "the_unwritten_god",
}


def is_omen_period(moment: datetime.datetime) -> bool:
    """17:00（含）至19:00（不含）始终处于逢魔之刻。"""
    return OMEN_START_HOUR <= int(moment.hour) < OMEN_END_HOUR


def natural_omen_trigger(moment: datetime.datetime, roll: float) -> bool:
    return is_omen_period(moment) and float(roll) < OMEN_NATURAL_CHANCE


def equipment_tier_number(item_name: str, equipment_stats: Mapping[str, Any]) -> int:
    tier = str(dict(equipment_stats.get(item_name, {})).get("tier", ""))
    if not tier.startswith("T"):
        return 0
    digits = "".join(character for character in tier[1:] if character.isdigit())
    return int(digits or 0)


def is_t4_or_higher(item_name: str, equipment_stats: Mapping[str, Any]) -> bool:
    return equipment_tier_number(item_name, equipment_stats) >= 4


def _scenes_for(monster_id: str, scenes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [scene for scene in scenes if monster_id in scene["members"]]


def _injury_inscription_text(injury: float, active_inscription: str) -> str:
    if active_inscription != "观伤刻痕":
        return ""
    if injury >= 1.0:
        judgement = "呼吸没有乱，脚步也没有半分拖滞。它几乎没被刚才的争斗伤到"
    elif injury >= 0.85:
        judgement = "伤口很浅，真正的力气还牢牢压在四肢里"
    elif injury >= 0.70:
        judgement = "气息缺了一截，转身时会本能避开受伤的一侧"
    elif injury >= 0.50:
        judgement = "血已经压不住了，每一次发力都在把伤口重新撕开"
    else:
        judgement = "它只剩站立的本能，连下一次呼吸都接得断断续续"
    return (
        "\n\n护符上的观伤刻痕贴着你的脉搏亮起。"
        f"年年盯住胜者看了片刻，压低声音：“{judgement}。"
        "别看它赢了就发呆，这才是现在真正要打的样子。”"
    )


def _solo_intruder(
    base_monster_id: str,
    monsters: Mapping[str, Mapping[str, Any]],
    known_monsters: Sequence[str],
    rng: random.Random,
) -> dict[str, Any]:
    base_difficulty = int(monsters[base_monster_id].get("difficulty", 1))
    known_candidates = [
        monster_id for monster_id in known_monsters
        if monster_id in monsters
        and monster_id not in OMEN_EXCLUDED_MONSTERS
        and monsters[monster_id].get("type", "combat") in {"combat", "dynamic_difficulty"}
        and int(monsters[monster_id].get("difficulty", 0)) > base_difficulty
    ]
    candidates = known_candidates or [
        monster_id for monster_id, details in monsters.items()
        if monster_id not in OMEN_EXCLUDED_MONSTERS
        and details.get("type", "combat") in {"combat", "dynamic_difficulty"}
        and int(details.get("difficulty", 0)) > base_difficulty
    ]
    monster_id = rng.choice(candidates) if candidates else base_monster_id
    monster_name = monsters[monster_id]["name"]
    return {
        "kind": "intruder", "monster_id": monster_id,
        "difficulty_multiplier": 1.0, "loot_pool_multiplier": 1,
        "ember_reward": 1, "count": 1,
        "text": (
            "原本徘徊在这一层的气息忽然四散逃开。更深处的裂口被一只爪、"
            f"一截肢体，或者某种无法辨明的力量硬生生撑大，【{monster_name}】越过本不属于它的边界走了出来。\n"
            "年年没有后退，只把你的手握得更紧："
            "“它是闻着黄昏追过来的……别把它当成走错路的笨蛋。它就是来抢地盘的。”"
        ),
    }


def build_omen_encounter(
    base_monster_id: str,
    monsters: Mapping[str, Mapping[str, Any]],
    *,
    known_monsters: Sequence[str] = (),
    active_inscription: str = "",
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """按真实生态配置生成一场逢魔战斗；无合适专属文本时安全回退乱入。"""
    generator = rng or random.Random()
    if base_monster_id not in monsters:
        raise ValueError("unknown omen base monster")

    pack = PACK_PROFILES.get(base_monster_id)
    alliances = _scenes_for(base_monster_id, ALLIANCE_SCENES)
    rivalries = _scenes_for(base_monster_id, RIVALRY_SCENES)
    roll = generator.random()
    requested = (
        "intruder" if roll < 0.25 else
        "pack" if roll < 0.60 else
        "alliance" if roll < 0.80 else "rivalry"
    )

    if requested == "pack" and pack:
        minimum, maximum = pack["count"]
        count = generator.randint(int(minimum), int(maximum))
        formation = float(pack["formation_base"]) + (
            count - int(minimum)
        ) * float(pack["per_extra"])
        cooperation = float(pack["cooperation"])
        inscription_text = ""
        if active_inscription == "断群刻痕":
            cooperation = 1.0
            inscription_text = (
                "\n\n护符上的断痕忽然渗出一线暗红。年年顺着那道火光看见了兽群交替时漏出的空位："
                "“抓到了！它们抱得再紧，也总得给彼此让一步——从那里拆开！”"
            )
        behavior, cohesion = PACK_BEHAVIOR_PROFILES[base_monster_id]
        return {
            "kind": "pack", "monster_id": base_monster_id,
            "difficulty_multiplier": formation * cooperation,
            "formation_multiplier": formation,
            "cooperation_multiplier": cooperation,
            "pack_buff_name": str(pack["buff_name"]),
            "pack_buff_suppressed": active_inscription == "断群刻痕",
            "pack_behavior": behavior,
            "pack_cohesion": cohesion,
            "loot_pool_multiplier": int(pack["loot_pool"]),
            "ember_reward": 2, "count": count,
            "text": str(pack["text"]) + inscription_text,
        }

    if requested == "alliance" and alliances:
        scene = dict(generator.choice(alliances))
        return {
            "kind": "alliance", "monster_id": scene["winner"],
            "member_ids": list(scene["members"]),
            "difficulty_multiplier": float(scene["difficulty"]),
            "loot_pool_multiplier": int(scene["loot_pool"]),
            "ember_reward": 2, "count": 2, "text": scene["text"],
        }

    if requested == "rivalry" and rivalries:
        scene = generator.choice(rivalries)
        outcome = dict(generator.choice(scene["outcomes"]))
        loser = next(
            (member for member in scene["members"] if member != outcome["winner"]),
            None,
        )
        side_loot = {}
        for item_name, quantity_range in dict(outcome.get("side_loot", {})).items():
            side_loot[str(item_name)] = generator.randint(
                int(quantity_range[0]), int(quantity_range[1])
            )
        return {
            "kind": "rivalry", "monster_id": outcome["winner"],
            "defeated_monster_id": loser,
            "difficulty_multiplier": float(outcome["injury"]),
            "injury": float(outcome["injury"]),
            "rivalry_result": str(outcome["result"]),
            "loot_pool_multiplier": 1,
            "carry_defeated_loot": outcome["result"] != "flee",
            "side_loot": side_loot,
            "rivalry_attack_name": RIVALRY_ATTACK_NAMES.get(
                outcome["winner"], "裂隙猛击"
            ),
            "ember_reward": 2, "count": 2,
            "text": outcome["text"] + _injury_inscription_text(
                float(outcome["injury"]), active_inscription
            ),
        }

    # 请求的生态类型不可用时，优先保留有专属文本的真实关系；仍无可用
    # 关系才回落到高阶乱入，绝不拼接通用的怪物互殴模板。
    if rivalries:
        scene = generator.choice(rivalries)
        outcome = dict(generator.choice(scene["outcomes"]))
        loser = next(
            (member for member in scene["members"] if member != outcome["winner"]),
            None,
        )
        side_loot = {
            str(item_name): generator.randint(int(bounds[0]), int(bounds[1]))
            for item_name, bounds in dict(outcome.get("side_loot", {})).items()
        }
        return {
            "kind": "rivalry", "monster_id": outcome["winner"],
            "defeated_monster_id": loser,
            "difficulty_multiplier": float(outcome["injury"]),
            "injury": float(outcome["injury"]),
            "rivalry_result": str(outcome["result"]),
            "loot_pool_multiplier": 1,
            "carry_defeated_loot": outcome["result"] != "flee",
            "side_loot": side_loot,
            "rivalry_attack_name": RIVALRY_ATTACK_NAMES.get(
                outcome["winner"], "裂隙猛击"
            ),
            "ember_reward": 2, "count": 2,
            "text": outcome["text"] + _injury_inscription_text(
                float(outcome["injury"]), active_inscription
            ),
        }
    if alliances:
        scene = dict(generator.choice(alliances))
        return {
            "kind": "alliance", "monster_id": scene["winner"],
            "member_ids": list(scene["members"]),
            "difficulty_multiplier": float(scene["difficulty"]),
            "loot_pool_multiplier": int(scene["loot_pool"]),
            "ember_reward": 2, "count": 2, "text": scene["text"],
        }
    if pack:
        minimum, maximum = pack["count"]
        count = generator.randint(int(minimum), int(maximum))
        formation = float(pack["formation_base"]) + (
            count - int(minimum)
        ) * float(pack["per_extra"])
        cooperation = 1.0 if active_inscription == "断群刻痕" else float(pack["cooperation"])
        behavior, cohesion = PACK_BEHAVIOR_PROFILES[base_monster_id]
        return {
            "kind": "pack", "monster_id": base_monster_id,
            "difficulty_multiplier": formation * cooperation,
            "formation_multiplier": formation,
            "cooperation_multiplier": cooperation,
            "pack_buff_name": str(pack["buff_name"]),
            "pack_buff_suppressed": active_inscription == "断群刻痕",
            "pack_behavior": behavior,
            "pack_cohesion": cohesion,
            "loot_pool_multiplier": int(pack["loot_pool"]),
            "ember_reward": 2, "count": count, "text": str(pack["text"]),
        }
    return _solo_intruder(
        base_monster_id, monsters, known_monsters, generator
    )
