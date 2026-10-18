import time
import random
import asyncio
from nonebot import on_command, get_bot
from common.sqlite_documents import Query
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment
from nonebot.params import CommandArg
from common.data_manager import (
    get_or_create_user,
    db,
    User,
    update_user_assets_hybrid,
    get_group_blessing_effect,
    plant_item,
    commit_gardening_operation,
)
from common.config import bot_state
from common.data_manager import log_item_stats, produce_item, consume_item
from .achievements import grant_achievement

# 1. 提升钓鱼概率的道具
NEW_FISHING_ITEM = "愿者上钩香料"
# 2. 提升扭蛋概率的道具
NEW_GACHA_ITEM = "猫爪在上符"

ITEM_INSTANT_GROWTH = "月神的眼泪"
ITEM_FORCE_MUTATION = "混沌催化剂"

# 变异产物
MUT_CATNIP_SPROUT = "猫薄荷幼苗"
MUT_GLOWING_MUSHROOM = "发光的蘑菇"
MUT_WEEPING_SEED = "哭泣的种子"
MUT_GOLDEN_GRASS = "金丝草"
MUT_CRYSTAL_FLOWER = "水晶花"
ING_SWEET_NECTAR = "甜蜜花蜜"
ING_GRAINS_OF_LIGHT = "光之麦粒"
ITEM_GHOST_PEPPER = "幽灵辣椒"
ING_GHOSTFIRE_CHILI = "鬼火辣椒"
MUT_HELLFIRE_CHILI = "地狱火辣椒"
MUT_SPICY_WHISKER = "一根被辣哭的猫须"
ITEM_MECHANICAL_GEAR = "机械齿轮"
FURNITURE_CLEANING_ROBOT = "自律清扫机器人"
ITEM_OVERCLOCK_CORE = "超频核心"
ITEM_DULL_POKEBALL = "黯淡的宝可梦球"
ITEM_COOL_PEBBLE = "冰凉的鹅卵石"
ING_ODDISH_LEAF = "走路草的叶子"
ITEM_DITTO = "百变怪"
ITEM_SHINY_POKEBALL = "闪光的宝可梦球"
ING_ICE_MINT = "冰晶薄荷"
ITEM_GLOWING_MYSTERY_SEED = "发光的神秘种子"
MUT_LIVING_EYEBALL_1 = "凝视深渊的活体眼球(幼生)"
MUT_LIVING_EYEBALL_2 = "凝视深渊的活体眼球(觉醒)"
MUT_LIVING_EYEBALL_3 = "凝视深渊的活体眼球(完全体)"

# 花盆系统核心设定
PLANTABLE_ITEMS = {
    "休眠的龙蛋": {
        "growth_time": 259200,  # 72小时（3天）漫长的孵化期
        "description": "为了保护你们而耗尽能量的龙蛋，摸上去还有些温热。年年时不时会凑过来用脸颊蹭蹭它，盼着它早点破壳。",
        "harvest": {
            # 基础产物：必定重新获得汐流之龙
            "base": [
                ("汐流之龙", 1, "item"),
            ],
            # 浇水奖励：龙蛋吸收水分的同时，偶尔会反哺一些能量
            "water_bonus": {
                "chance": 0.15, # 每次浇水有15%概率触发
                "pool": [
                    (100, 200, "fish_count"),
                    ("新鲜的鱼肉", 3, "item")
                ]
            }
        },
        "mutation": {
            "base_chance": 0.05, # 5%几率在破壳时带来额外伴生物
            "outcomes": [
                ("龙之鳞", 1, "item", "伴随着龙蛋的破裂，一片流光溢彩的伴生龙鳞掉落在了土壤里！"),
                ("月神的眼泪", 1, "item", "龙蛋在破壳前吸收了月光，凝聚出了一滴珍贵的【月神的眼泪】！")
            ]
        }
    },
    ITEM_GLOWING_MYSTERY_SEED: {
        "growth_time": 259200,  # 成熟时间为 72 小时。
        "description": "散发着不祥的微光，你甚至能感觉到有微弱的脉搏在种子里跳动。年年很讨厌靠近它。",
        "harvest": {
            "base": [] # 没有任何基础产物，必须依赖催化剂变异
        },
        "mutation": {
            "base_chance": 0.01, # 极低基础变异率，逼迫玩家使用混沌催化剂
            "outcomes": [] # 产物在收获时根据阶段动态生成
        }
    },
    "神秘的种子": {        "growth_time": 86400,  # 24小时 (单位：秒)
        "description": "一颗充满未知力量的种子，不知道会长出什么...",
        "harvest": {
            # 基础产物：必定获得其中之一
            "base": [
                (200, 300, "fish_count"), # 获得200-300小鱼干
                ("生命药水", 1, "item"),
                (NEW_FISHING_ITEM, 1, "item"),
                (NEW_GACHA_ITEM, 1, "item"),
            ],
            # 浇水奖励：每浇水一次，就有几率额外获得
            "water_bonus": {
                "chance": 0.3, # 每次浇水有30%概率触发额外奖励
                "pool": [
                    (50, 100, "fish_count"),
                    ("神秘的种子", 1, "item"), # 有几率再获得一颗种子！
                ]
            }
        },
        # 变异系统
        "mutation": {
            "base_chance": 0.05, # 5%基础变异率
            "outcomes": [
                # 格式: (物品名, 数量, 类型, '年年的专属惊叹文本')
                (MUT_CATNIP_SPROUT, 1, "item", "哇！种子里居然长出了一株鲜嫩的猫薄荷！年年已经控制不住自己了！(扑上去开始打滚)"),
                (MUT_GLOWING_MUSHROOM, 2, "item", "种子长成了一丛发光的小蘑菇，在黑暗中散发着柔和的光芒，好漂亮！"),
                (MUT_WEEPING_SEED, 1, "item", "种子……又长成了一颗种子？但它看起来很悲伤，还在微微颤抖。"),
                (ING_SWEET_NECTAR, 2, "item", "种子开出了一朵前所未见的花朵，花蕊中正滴下金色的蜜露！空气里都是甜甜的味道！"),
            ]
        }
    },
    "龙骨草种子": {
        "growth_time": 64800, # 18小时
        "description": "一颗看起来像兽骨化石的奇特种子，埋进土里似乎能听到龙的低吟。",
        "harvest": {
            # 基础产物：必定获得其中之一
            "base": [
                ("龙骨草", 2, "item"), 
            ],
            # 浇水奖励
            "water_bonus": {
                "chance": 0.2, # 每次浇水有20%概率触发额外奖励
                "pool": [
                    (80, 120, "fish_count"),
                ]
            }
        },
        # 变异系统
        "mutation": {
            "base_chance": 0.08, # 8%基础变异率
            "outcomes": [
                ("龙之鳞", 1, "item", "种子吸收了大地精华，竟然长出了一片坚硬而温暖的龙鳞！这可是传说中的素材！"),
            ]
        }
    },
    "破靴子": {
        "growth_time": 3600, # 1小时
        "description": "也许...它还能再利用一下？",
        "harvest": {
            "base": [
                ("水草", 3, "item"),
                ("小杂鱼", 5, "item"), # 这里的“小杂鱼”是一个物品，需要后续在合成系统中使用
                (10, 20, "fish_count")
            ] 
        }  # 破靴子太垃圾了，就不给它变异机会了
    },
    "鲤鱼王": {
        "growth_time": 172800,  # 48小时（需要漫长的等待，才显得珍贵！）
        "description": "“你、你真的要把鱼种进土里吗？！虽然是我说的...但你这家伙的脑回路还是让年年感到震惊...好吧，让我们看看会发生什么奇迹吧！”",
        "harvest": {
            # 基础产物：必定获得进化后的鲤鱼王
            "base": [
                ("蓄势待发的鲤鱼王", 1, "item"),
            ]
        }
    },
    "小杂鱼": {
        "growth_time": 14400, # 4小时
        "description": "把小鱼种进土里...真的能长出大鱼吗？年年对此表示怀疑。",
        "harvest": {
            "base": [
                # 稳定产出25-60小鱼干，或是有几率产出更高价值的物品
                (25, 60, "fish_count"),
                ("普通鱼饵", 5, "item"),
                ("高级鱼饵", 1, "item")
            ],
            # 小杂鱼浇水也有几率获得额外小鱼干
            "water_bonus": {
                "chance": 0.25, # 25%概率
                "pool": [
                    (10, 30, "fish_count")
                ] 
            }
        },
        "mutation": {
            "base_chance": 0.1, # 10%基础变异率
            "outcomes": [
                (MUT_GOLDEN_GRASS, 1, "item", "天哪！鱼的养分让土里长出了一根金色的草！它看起来很值钱！"),
                (ING_GRAINS_OF_LIGHT, 5, "item", "鱼儿的生命力让土地焕发了生机，竟然长出了几株闪耀着柔和光芒的麦穗！"),
            ]
        }
    },
    ITEM_MECHANICAL_GEAR: { # "机械齿轮"
        "growth_time": 10800, # 3小时
        "description": "一块不知从哪个精密仪器上掉下来的零件，它似乎在渴望着重新组合。",
        "harvest": {
            # 基础产物：稳定产出科技类垃圾和碎片
            "base": [
                ("破损的零件", 3, "item"),
                ("扭蛋碎片", 3, "gacha_shards"),
        ]
    },
    "mutation": {
        "base_chance": 0.05, # 5%基础变异率
        "outcomes": [
            (FURNITURE_CLEANING_ROBOT, 1, "item", "天哪！齿轮竟然吸引了周围的金属零件，自我组装成了一个小巧的扫地机器人！它正一板一眼地开始打扫你的小屋！你获得了新的【家具】！"),
            (ITEM_OVERCLOCK_CORE, 1, "item", "齿轮的核心部件发生了超载，形成了一枚不稳定的能量核心！使用它可以让下一次「/打工」的收益和效率临时大幅提升！"),
            ]
        }
    },
    MUT_CATNIP_SPROUT: { # "猫薄荷幼苗"
        "growth_time": 21600, # 6小时
        "description": "一株鲜嫩的猫薄荷幼苗，已经散发出令猫无法抗拒的香气。年年似乎对它很感兴趣...",
        "harvest": {
            # 这个植物没有常规产出，它的收获逻辑是特殊的
            "base": [], 
        }
    },
    "一小撮奇怪的沙子": {
        "growth_time": 7200, # 2小时
        "description": "来自未知沙盒的纪念品，埋进土里说不定会因为思念故乡而长出什么...",
        "harvest": {
            "base": [
                (30, 50, "fish_count"),
                ("破损的零件", 2, "item"),
            ]
        },
        "mutation": {
            "base_chance": 0.08, # 8%基础变异率
            "outcomes": [
                (MUT_CRYSTAL_FLOWER, 1, "item", "沙子中竟然长出了一朵晶莹剔透的水晶花！这可比玻璃珠漂亮多了！"),
                ("扭蛋碎片", 5, "gacha_shards", "沙子下似乎连接着扭蛋机的废料口...你从中挖出了5个【扭蛋碎片】！"),
            ]
        }
    },
    ITEM_GHOST_PEPPER: { # "幽灵辣椒"
        "growth_time": 36000, # 10小时
        "description": "一根在月光下会散发着惨白磷光的恐怖辣椒，据说能让胆小鬼变得勇敢，也能让勇者流下眼泪。",
        "harvest": {
            # 基础产物：必定获得一个料理素材
            "base": [
                (ING_GHOSTFIRE_CHILI, 1, "item"), 
            ],
            # 浇水奖励：有几率触发负面效果！
            "water_bonus": {
                "chance": 0.15, # 每次浇水有15%概率吓到年年
                "pool": [
                    (-20, -10, "fish_count"), # 随机损失 10 至 20 条小鱼干。
                ]
            }
        },
        "mutation": {
            "base_chance": 0.1, # 10%基础变异率
            "outcomes": [
                (MUT_HELLFIRE_CHILI, 1, "item", "辣椒吸收了你所有的勇气（和水分），变异成了燃烧着地狱之火的究极形态！光是闻一下，年年就感觉要喷火了！"),
                (MUT_SPICY_WHISKER, 1, "item", "年年因为好奇偷偷舔了一下，结果被辣得满地打滚，还掉了一根珍贵的胡须...呜...都怪你！这个赔给你了！"),
            ]
        }
    },
    MUT_WEEPING_SEED: { # "哭泣的种子"
        "growth_time": 43200, # 12小时
        "description": "一颗看起来很悲伤的种子，你甚至能感觉到它的啜泣。将它种下，既感觉残忍，又像是一种救赎。",
        "harvest": {
            "base": [
                ("一滴凝固的眼泪", 1, "item"), # 材料
            ],
            "water_bonus": {
                "chance": 0.4, # 浇水有40%几率安抚它
                "pool": [
                    (40, 80, "fish_count"), # 获得一些小鱼干，像是它感激的泪珠
                ]
            }
        },
        "mutation": {
            "base_chance": 0.1, # 10%基础变异率
            "outcomes": [
                ("生命药水", 1, "item", "种子不再哭泣，它感受到了你的温柔与善意，在最后绽放出璀璨的生命力，凝结成了一瓶【生命药水】！"),
            ]
        }
    },
    ITEM_DULL_POKEBALL: { # "黯淡的宝可梦球"
        "growth_time": 43200,  # 12小时，像一个孵化期
        "description": "“把一个球种在土里...真的会有东西长出来吗？年年虽然觉得很奇怪，但又有点小期待呢！”",
        "harvest": {
            # 基础产物：模拟开球，结果有好有坏
            "base": [
                (20, 40, "fish_count"),          # 结果1：开出少量能量（小鱼干）
                ("破损的零件", 2, "item"),      # 结果2：是个坏掉的球，开出零件
                (ING_ODDISH_LEAF, 1, "item"),    # 结果3：开出一片可以用的叶子！
            ],
            # 浇水奖励：像是给球充能
            "water_bonus": {
                "chance": 0.2, # 每次浇水有20%概率“充能”
                "pool": [
                    (1, 3, "gacha_shards"), # 漏出一点点能量（扭蛋碎片）
                ]
            }
        },
        # 变异系统：发生奇迹了！
        "mutation": {
            "base_chance": 0.08, # 8%基础变异率
            "outcomes": [
                (ITEM_DITTO, 1, "item", "“喵啊啊啊——！” 年年震惊地看着从土里钻出来的一坨软乎乎的紫色胶状物，“它、它刚刚是不是变成了我的样子？！又变回去了！这是什么神奇生物啊！”"),
                (ITEM_SHINY_POKEBALL, 1, "item", "“哇！你看你看！” 年年兴奋地指着花盆，“那个球球不但活过来了，还变得闪闪发光！像星星一样漂亮！这一定是好运的象征！”"),
            ]
        }
    },
    ITEM_COOL_PEBBLE: { # "冰凉的鹅卵石"
        "growth_time": 21600, # 6小时，培育石头里的能量
        "description": "“虽然夏天没有这个石头趴着会有点热...但年年更好奇，你对它这么好，它会用什么来报答你呢？”",
        "harvest": {
            # 基础产物：释放其中蕴含的安抚能量
            "base": [
                ("纯净的记忆碎片", 1, "item"),
                (50, 80, "fish_count")
            ],
            # 浇水奖励：滋养能量
            "water_bonus": {
                "chance": 0.3, # 30%概率
                "pool": [
                    (15, 25, "fish_count"),
                ]
            }
        },
        # 变异系统：能量结晶！
        "mutation": {
            "base_chance": 0.1, # 10%基础变异率
            "outcomes": [
                (ING_ICE_MINT, 1, "item", "石头周围的土壤结出了一层薄霜，从中长出了一株散发着清凉气息的薄荷！“哇！是冰冰凉凉的薄荷诶！夏天泡水喝一定很舒服！”"),
                ("安抚的熏香", 1, "item", "石头里蕴含的安抚能量完全实体化了！“你看，它变成了能让人心情平静下来的熏香！你真是个温柔的人，连石头都被你感动了。”"),
            ]
        }
    }
}
# 核心指令

# 1. /种植 [物品名称]
plant_matcher = on_command("种植", priority=5, block=True)
@plant_matcher.handle()
@log_item_stats
# 通过 CommandArg() 接收指令参数。
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    # 提取参数文本。
    item_to_plant = args.extract_plain_text().strip()

    if not item_to_plant:
        await matcher.finish("你要种植什么呀？指令格式：/种植 [物品名称]")

    if item_to_plant not in PLANTABLE_ITEMS:
        await matcher.finish(f"“哼，花盆可不是什么都能种的！” 年年叉着腰说，“「{item_to_plant}」可不能种哦。”")

    if user['flower_pot'].get('item_name'):
        await matcher.finish(f"你的花盆里已经种着【{user['flower_pot']['item_name']}】啦，等收获了才能种新的哦！")

    inventory = user.get('inventory', [])
    if item_to_plant not in inventory:
        await matcher.finish(f"你的背包里没有【{item_to_plant}】哦。")

    # ---
    # 首次发现奖励模块
    # ---
    SPECIAL_PLANT_DISCOVERIES = {
        "破靴子": {
            "achievement": "大地炼金术士",
            "reward_fish": 1000,
            "reward_text": "1000条小鱼干"
        },
        "鲤鱼王": {
            "achievement": "陆地养鱼人",
            "reward_fish": 1500,
            "reward_text": "1500条小鱼干"
        },
        "一小撮奇怪的沙子": {
            "achievement": "跨次元农夫",
            "reward_fish": 800,
            "reward_item": ("神秘的种子", 1),
            "reward_text": "800条小鱼干和一颗【神秘的种子】"
        }
    }

    discovery_info = SPECIAL_PLANT_DISCOVERIES.get(item_to_plant)
    flower_pot = {
        'item_name': item_to_plant,
        'plant_time': time.time(),
        'water_count': 0,
        'fertilizer_effect': 1.0,
        'water_time_reduction': 0.0, # 记录因浇水缩短的总时间
        'mutation_mod': 0.0 # 变异概率的初始修正值为 0。
    }
    result = plant_item(user_id, item_to_plant, flower_pot, discovery_info)
    consume_item(item_to_plant, 1) # 记录消耗

    if result['first_discovery']:
        bot = get_bot()
        await grant_achievement(bot, event, user_id, discovery_info["achievement"])
        fish_reward = result['reward_fish']
        item_reward = result['reward_item']
        reward_text = discovery_info["reward_text"]
        if fish_reward > 0:
            produce_item("小鱼干", fish_reward)
        if item_reward:
            produce_item(item_reward[0], item_reward[1])
        announcement = ""
        if item_to_plant == "破靴子":
            announcement = f"喵喵喵？！(揉眼睛)\n你、你竟然把【破靴子】给种进了花盆里？！这是什么脑回路啊喂！\n但是...土地好像真的对它产生了反应！你这家伙...说不定是个隐藏的炼金术天才！\n\n✨ **作为第一个发现这种神奇用法的人，年年决定特别奖励你！** ✨\n你获得了【{reward_text}】和专属成就【{discovery_info['achievement']}】！"
        elif item_to_plant == "鲤鱼王":
            announcement = f"等一下！住手啊！你真的要把【鲤鱼王】埋进土里吗？！\n(年年震惊地看着你完成了操作)\n......\n呜喵！花盆里的鲤鱼王非但没有窒息，反而好像很开心的样子！你、你这家伙，难道开创了全新的养鱼方式？！\n\n✨ **作为第一个敢于把鱼种在土里的勇者，年年要给你颁发勋章！** ✨\n你获得了【{reward_text}】和专属成就【{discovery_info['achievement']}】！"
        elif item_to_plant == "一小撮奇怪的沙子":
            announcement = f"咦？你把那撮沙子种下去了？年年还以为你会用它来打磨宝石呢...嗯？\n(年年凑近花盆，感受到了微弱的时空波动)\n这、这种感觉...这沙子好像因为它回到了‘土壤’里而感到了喜悦！你真是个温柔的人呀！\n\n✨ **作为第一个理解了异世界沙粒思乡之情的人，年年要给你一份特别的礼物！** ✨\n你获得了【{reward_text}】和专属成就【{discovery_info['achievement']}】！"
        await matcher.send(MessageSegment.at(user_id) + announcement)

    final_response = f"你小心翼翼地将【{item_to_plant}】种进了花盆里，现在开始耐心等待它的成长吧！\n使用「/我的花盆」可以随时查看状态哦。"

    # 对特定植物的种植反馈
    if item_to_plant == ITEM_GHOST_PEPPER:
        final_response += "\n\n“喵！？这、这个辣椒看起来好可怕，上面好像还有鬼火在飘...”年年躲在你身后，只敢探出半个脑袋，“你确定要种它吗？年年光是看着就感觉舌头麻麻的...”"

    await matcher.finish(final_response)


# 2. /我的花盆
pot_status_matcher = on_command("我的花盆", aliases={"花盆"}, priority=5, block=True)
@pot_status_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    pot = user['flower_pot']

    if not pot.get('item_name'):
        await matcher.finish("你的花盆现在空着呢，快用「/种植 [物品名称]」来种点什么吧！")
        return

    item_name = pot['item_name']
    plant_info = PLANTABLE_ITEMS[item_name]
    plant_time = pot['plant_time']
    fertilizer_effect = pot.get('fertilizer_effect', 1.0)
    water_reduction = pot.get('water_time_reduction', 0.0) 

    
    # 检查并应用“猫猫菜园”的速度加成
    # 默认速度加成为1.0（无加成）。
    gardening_buff = 1.0
    housing_info = user.get('housing', {})
    unlocked_functions = housing_info.get('unlocked_functions', [])
    # 如果玩家已解锁“gardening”功能，则将加成倍率提升至1.5 (速度提升50%)。
    if "gardening" in unlocked_functions:
        gardening_buff = 1.5

    # 在计算总生长需求时间时，额外除以菜园的速度加成。
    group_growth_multiplier = float(get_group_blessing_effect(
        str(event.group_id), "plant_growth_multiplier", 1.0
    ))
    growth_time_needed = (
        (plant_info['growth_time'] / fertilizer_effect) / gardening_buff
    ) * group_growth_multiplier
    time_elapsed = time.time() - plant_time
    
    if time_elapsed + water_reduction >= growth_time_needed:
        status_text = "🎉 已经成熟啦！快使用「/收获」指令来收获你的劳动成果吧！"
    else:
        time_remaining = growth_time_needed - (time_elapsed + water_reduction)
        hours, rem = divmod(time_remaining, 3600)
        minutes, _ = divmod(rem, 60)
        status_text = f"⏳ 正在茁壮成长中...\n预计还需要 {int(hours)}小时 {int(minutes)}分钟 才能成熟。"

    response = (
        f"年年的观察日记：\n"
        f"--------------------\n"
        f"🌱 当前作物：【{item_name}】\n"
        f"📝 描述：{plant_info['description']}\n"
        f"💧 浇水次数：{pot['water_count']} 次\n"
        f"🚀 生长速度：{fertilizer_effect * 100}%\n"
        f"--------------------\n"
        f"{status_text}"
    )
    
    # 变异预兆
    if pot.get('mutation_mod', 0.0) > 0.08 and random.random() < 0.3: # 变异值超过8%时，有30%几率触发
        response += "\n\n年年凑近闻了闻：“唔...总感觉这个花盆里有点不一样的味道...是错觉吗？”"

# 针对发光神秘种子的专属阶段性状态反馈
    if item_name == ITEM_GLOWING_MYSTERY_SEED:
        cat_count = pot.get('catalyst_count', 0)
        if cat_count >= 10:
            response += "\n\n⚠️ 【不可名状】现实的法则在花盆边缘彻底崩塌。那里盘踞着一团由纯粹的绝望编制的活体悖论，仅仅是直视它，理智就像被浸泡在强酸中剥离。\n年年没有跑，她浑身炸毛，像一只护食的小野兽般死死挡在你身前，尽管她自己抖得连站都站不稳，眼泪在打转：“不许过来！你这怪物！他、他是本小姐的专属两脚兽！绝对不会让你把他带走……”"
        elif cat_count >= 5:
            response += "\n\n⚠️ 【深渊注视】花盆上方的光线变得扭曲，一道不属于这个维度的裂隙正缓缓开合。你们的脑海里不断回荡着令人作呕的黏稠低语。\n“呜……”年年死死抓着你的衣角，平时的姿态荡然无存，声音带着压抑的哭腔，“大笨蛋，快把它赶走……它在跟我说话……它知道我以前的那些事……”"
        elif cat_count > 0:
            response += "\n\n⚠️ 【异常波动】泥土呈现出违背几何常理的螺旋状，空气中弥漫着一股极度扭曲的、像放了三个世纪的发酵小鱼干味。\n年年嫌弃地挥了挥爪子，但尾巴却不安地低垂着：“喂，你种的这到底是什么怪东西？要是弄脏了我的零食仓库，我绝对饶不了你……喵呜，为什么有点冷？”"

    await matcher.finish(response)


# 3. /浇水
water_matcher = on_command("浇水", priority=5, block=True)
@water_matcher.handle()
@log_item_stats  
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    pot = user['flower_pot']
    
    if not pot.get('item_name'):
        await matcher.finish("花盆里什么都没有，你要浇什么呀？")
        return
        
    item_name = pot['item_name']
    plant_info = PLANTABLE_ITEMS[item_name]
    cost = 20 # 每次浇水消耗20小鱼干
    if user['fish_count'] < cost:
        await matcher.finish(f"“水也是要钱的喵！” 年年拦住了你，“你连 {cost} 条小鱼干都拿不出来了！”")
        return

    # 过度浇水惩罚

    # 1. 无论结果如何，先扣除本次浇水的成本
    consume_item("小鱼干", cost)
    user['fish_count'] -= cost

    # 2. 检查是否触发死亡机制 (从第3次浇水开始，即浇水前次数>=2)
    # water_count: 2 (第3次浇水) -> (2-1)*0.2 = 20%
    # water_count: 3 (第4次浇水) -> (3-1)*0.2 = 40% ...
    if pot['water_count'] >= 2:
        death_chance = (pot['water_count'] - 1) * 0.2
        if random.random() < death_chance:
            # 植物死亡
            death_message = (
                f"“喵啊——！你、你浇太多水啦！” 年年看着花盆里变得蔫巴巴的【{item_name}】，心疼地快要哭出来了，"
                f"“它...它好像被你的爱淹没了...呜...再好的东西，太多了也是负担呀...”\n\n"
                f"你的【{item_name}】因为过度浇水而枯萎了，花盆现在又空了。你还是被收取了 {cost} 条小鱼干作为处理枯萎植物的费用。"
            )
            # 清空花盆数据
            user['flower_pot'] = {
                'item_name': None, 'plant_time': 0.0, 'water_count': 0, 
                'fertilizer_effect': 1.0, 'water_time_reduction': 0.0, 'mutation_mod': 0.0
            }
            # 更新数据库并结束
            update_user_assets_hybrid(user_id, {'fish_count': user['fish_count'], 'flower_pot': user['flower_pot']})

            bot = get_bot()
            await grant_achievement(bot, event, user_id, "溺爱的代价")
            await matcher.finish(death_message)
            return

    # 3. 如果植物存活，则正常执行浇水效果
    time_reduction_per_water = 3600
    pot['water_time_reduction'] = pot.get('water_time_reduction', 0.0) + time_reduction_per_water
    
    bonus_hint = ""
    if 'water_bonus' in plant_info['harvest']:
        water_bonus_info = plant_info['harvest']['water_bonus']
        if random.random() < water_bonus_info['chance']:
            bonus_hint = "\n你感觉土壤里传来一阵温暖的气流，似乎有什么好事发生了！"

    # 在所有检查完成后，才增加浇水次数
    pot['water_count'] += 1
    pot['mutation_mod'] = pot.get('mutation_mod', 0.0) + 0.02

    # 更新数据库
    update_user_assets_hybrid(user_id, {'fish_count': user['fish_count'], 'flower_pot': pot})
    
    # 4. 构造带有警告的回复
    base_response = f"你花费了 {cost} 条小鱼干，为【{item_name}】浇了一次水，它的成长时间缩短了1小时！\n它看起来更精神了！"
    
    warning_hint = ""
    # 从第3次浇水开始（即本次浇水后次数>2），给予玩家风险提示
    if pot['water_count'] > 2:
        warning_hint = (
            f"\n\n“喵...等、等一下！” 年年拉了拉你的衣角，小声提醒道，“你好像有点太热情了哦...虽然它看起来很开心，"
            f"但再这样浇下去，我怕它会承受不住的...要小心一点呀。”"
        )

    final_response = (
        f"{base_response}\n（当前浇水次数：{pot['water_count']}）"
        f"{warning_hint}"
        f"{bonus_hint}"
    )
    await matcher.finish(final_response)

# 4. /施肥
fertilize_matcher = on_command("施肥", priority=5, block=True)
@fertilize_matcher.handle()
@log_item_stats  
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    pot = user['flower_pot']

    if not pot.get('item_name'):
        await matcher.finish("花盆里什么都没有，可不能浪费肥料哦。")
        return
        
    item_name = "生长化肥"
    inventory = user.get('inventory', [])
    if item_name not in inventory:
        await matcher.finish(f"你的背包里没有【{item_name}】哦，快去商店买一个吧！")
        return

    # 消耗肥料并施加效果
    consume_item(item_name, 1) # 记录消耗
    inventory.remove(item_name)
    pot['fertilizer_effect'] = pot.get('fertilizer_effect', 1.0) * 1.5 # 每次施肥，生长速度提升50%
    pot['mutation_mod'] = pot.get('mutation_mod', 0.0) + 0.10 # 每次施肥，变异概率大幅提升10%
    update_user_assets_hybrid(user_id, {
    'inventory': inventory, 
    'flower_pot': pot, 
    'fish_count': user.get('fish_count', 0)
})

    await matcher.finish(f"你使用了【{item_name}】，【{pot['item_name']}】的生长速度大幅提升了！")


# 5. /收获
harvest_matcher = on_command("收获", priority=5, block=True)
@harvest_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    pot = user['flower_pot']

    if not pot.get('item_name'):
        await matcher.finish("花盆里空空如也，没什么可以收获的。")
        return

    item_name = pot['item_name']
    plant_info = PLANTABLE_ITEMS[item_name]
    plant_time = pot['plant_time']
    fertilizer_effect = pot.get('fertilizer_effect', 1.0)
    

    gardening_buff = 1.0
    housing_info = user.get('housing', {})
    unlocked_functions = housing_info.get('unlocked_functions', [])
    if "gardening" in unlocked_functions:
        gardening_buff = 1.5

    group_growth_multiplier = float(get_group_blessing_effect(
        str(event.group_id), "plant_growth_multiplier", 1.0
    ))
    growth_time_needed = (
        (plant_info['growth_time'] / fertilizer_effect) / gardening_buff
    ) * group_growth_multiplier
    # 计算总共经过的时间 = (当前时间 - 种植时间) + 浇水缩短的总时间
    time_elapsed = (time.time() - plant_time) + pot.get('water_time_reduction', 0.0)

    if time_elapsed < growth_time_needed:
        await matcher.finish("作物还没成熟呢，再耐心等等吧！")
        return

    # 猫薄荷幼苗特殊收获逻辑
    if item_name == MUT_CATNIP_SPROUT:
        favor_gain = random.randint(25, 40)
        new_favor = user.get('favorability', 0) + favor_gain

        # 清空花盆
        user['flower_pot'] = {
                'item_name': None, 'plant_time': 0.0, 'water_count': 0, 
                'fertilizer_effect': 1.0, 'water_time_reduction': 0.0, 'mutation_mod': 0.0
        }
        
        update_user_assets_hybrid(user_id, {
            'favorability': new_favor,
            'flower_pot': user['flower_pot']
        })

        response = (
            f"你刚要伸手收获，年年就像一道闪电冲了过来，对着花盆里的猫薄荷又蹭又滚，发出了极为满足的咕噜声。\n"
            f"她看起来非常非常开心，用脸颊蹭了蹭你的手以示感谢。\n"
            f"【年年对你的好感度大幅提升了 {favor_gain} 点！】"
        )
        await matcher.finish(response)
        return # 处理完毕后直接结束，不执行后续逻辑

    # 变异判定
    if 'mutation' in plant_info:
        mutation_info = plant_info['mutation']
        base_chance = mutation_info['base_chance']
        modifier = pot.get('mutation_mod', 0.0)
        # 神社祝福属于当前群，和肥料、心情加成一起参与本次收获判定。
        final_chance = base_chance + modifier + float(get_group_blessing_effect(
            str(event.group_id), "plant_mutation_bonus", 0.0
        ))

        # 年年的心情作为隐藏加成
        mood = bot_state.get("current_mood")
        mood_text = ""
        if mood == "开心":
            final_chance *= 1.2 # 开心时，变异率提升20%
            mood_text = "\n（因为年年今天心情很好，花盆里的植物似乎也感受到了这份喜悦！）"
        elif mood == "烦躁":
            final_chance *= 0.8 # 烦躁时，变异率降低20%

        if random.random() < min(1.0, final_chance):
# 变异成功！
            mutated_item = None

# 发光的神秘种子的动态阶级变异逻辑
            if item_name == ITEM_GLOWING_MYSTERY_SEED:
                catalyst_used = pot.get('catalyst_count', 0)
                base_text = "光芒并非从花盆中炸裂，而是周围的光线被某种‘质量’极高的存在强行吞噬了！花盆粉碎，某种活着的、违背常理的共生体展露出了它的真容。"
                
                if catalyst_used >= 10:
                    mutated_item = (MUT_LIVING_EYEBALL_3, 1, "item", base_text + "\n【神话诞生】它甚至没有固定的形体，只是一团散发着绝望波动的虚空意志！年年脸色惨白地跌坐在地上：“这……这种连灵魂都会被冻结的感觉……两脚兽，把它封印起来！永远别碰它！”")
                elif catalyst_used >= 5:
                    mutated_item = (MUT_LIVING_EYEBALL_2, 1, "item", base_text + "\n【深渊觉醒】泥土化作了蠕动的血肉，一颗巨大的、长满倒刺的眼球从深渊中挤出。年年死死捂住自己的嘴巴，不让自己发出恐惧的尖叫，但眼泪已经不争气地掉了下来。")
                else:
                    mutated_item = (MUT_LIVING_EYEBALL_1, 1, "item", base_text + "\n【劣性突变】一只畸形的、布满血丝的幼体在地上痛苦地扭动。尽管因为能量不足而残缺，但那股阴冷的气息依然让年年不安地露出了尖牙：“好恶心的东西……它、它好像想要寄生在什么东西上！”")
            
            # 小杂鱼之王的独立高优判定逻辑
            if item_name == "小杂鱼":
                # 基础变异极低，若使用了混沌催化剂(modifier>=100.0)则提升概率
                king_chance = 0.05 if modifier >= 100.0 else 0.001
                if random.random() < king_chance:
                    mutated_item = ("小杂鱼之王", 1, "item", "喵啊啊啊！花盆里钻出来一个戴着王冠、浑身散发着霸气的小杂鱼！它甚至还在用鄙视的眼神看着我！这到底是什么鬼啊！")
# 鲤鱼王的独立极低概率判定 (0.5%)
                elif random.random() < 0.005:
                    mutated_item = ("鲤鱼王", 1, "item", "你种下的小杂鱼...竟然变异成了【鲤鱼王】？！它在花盆里使用着水溅跃，但什么都没发生。")

            if mutated_item is None:
                mutated_item = random.choice(mutation_info['outcomes'])

            mut_name, mut_quantity, mut_type, mut_text = mutated_item

            first_event = "hatch_trash_king" if mut_name == "小杂鱼之王" else None
            first_reward_fish = 2000 if first_event else 0
            granted_items = []
            fish_gain = 0
            shards_gain = 0  # 初始化碎片收益变量

            if mut_type == "item":
                granted_items.extend([mut_name] * mut_quantity)
            elif mut_type == "fish_count":
                 fish_gain += mut_quantity
            elif mut_type == "gacha_shards":  # 对扭蛋碎片类型的处理
                 shards_gain += mut_quantity

            # 清空花盆
            user['flower_pot'] = {
                    'item_name': None,
                    'plant_time': 0.0,
                    'water_count': 0,
                    'fertilizer_effect': 1.0,
                    'water_time_reduction': 0.0,
                    'mutation_mod': 0.0
            }

            result = commit_gardening_operation(
                user_id, user['flower_pot'], grant_items=granted_items,
                fish_delta=fish_gain, shard_delta=shards_gain,
                first_event=first_event, first_reward_fish=first_reward_fish,
            )
            if mut_type == "item":
                produce_item(mut_name, mut_quantity)
            elif mut_type == "fish_count":
                produce_item("小鱼干", mut_quantity)
            elif mut_type == "gacha_shards":
                produce_item("扭蛋碎片", mut_quantity)
            if result['first_claimed']:
                produce_item("小鱼干", first_reward_fish)
                bot = get_bot()
                await grant_achievement(bot, event, user_id, "杂鱼中的霸主")
                mut_text += f"\n\n✨ 【首发培育】 ✨\n你成功培育出了传说中的【小杂鱼之王】！你获得了专属成就【杂鱼中的霸主】和 2000 条小鱼干！把它带在身上，钓鱼时说不定会有王者的奇效！"
            
            # 构建专属的变异回复
            mut_response = (
                f"‼️‼️‼️\n"
                f"就在你准备收获【{item_name}】时，花盆突然发出了奇怪的光芒！{mood_text}\n"
                f"光芒散去后，你发现里面的东西竟然变成了……\n\n"
                f"✨ **{mut_text}** ✨\n\n"
                f"你获得了：【{mut_name}】x{mut_quantity}！"
            )
            await matcher.finish(mut_response)
            return # 变异后直接结束，不执行后续普通收获

    # 开始计算收获
    harvest_results = []
    
    # 1. 基础收获
    base_pool = plant_info['harvest']['base']
    if base_pool:
        base_reward = random.choice(base_pool)
        harvest_results.append(base_reward)
    elif item_name == ITEM_GLOWING_MYSTERY_SEED:
        # 神秘种子未触发变异时的专属枯萎惩罚
        pass # 对应反馈在后续 response 中统一生成
    
    # 2. 浇水额外奖励
    if 'water_bonus' in plant_info['harvest']:
        water_bonus_info = plant_info['harvest']['water_bonus']
        for _ in range(pot['water_count']):
            if random.random() < water_bonus_info['chance']:
                bonus_reward = random.choice(water_bonus_info['pool'])
                harvest_results.append(bonus_reward)

    # 整理并更新用户数据
    granted_items = []
    fish_gain = 0
    shards_gain = 0  
    item_gain_text = []

    for reward_name, quantity, reward_type in harvest_results:
        if reward_type == "fish_count":
            fish_gain += random.randint(reward_name, quantity)
        elif reward_type == "gacha_shards": 
            shards_gain += quantity
            item_gain_text.append(f"【扭蛋碎片】x{quantity}")
        elif reward_type == "item":
            granted_items.extend([reward_name] * quantity)
            item_gain_text.append(f"【{reward_name}】x{quantity}")

    # 1. 在清空花盆前，保存原始作物名称
    original_item_name = pot.get('item_name') 

    # 清空花盆
    user['flower_pot'] = {
        'item_name': None,
        'plant_time': 0.0,
        'water_count': 0,
        'fertilizer_effect': 1.0,
        'water_time_reduction': 0.0, # 确保这个也清空
        'mutation_mod': 0.0 # 清空变异值
    }
    
    player_attributes = {}
    # 检查是否孵化出了龙，若是，必须强制重置其疲劳和状态，防止无限沉睡死锁
    if any(r[0] == "汐流之龙" for r in harvest_results):
        player_attributes.update(
            dragon_state='active', dragon_shield_count=0, dragon_rare_fish_count=0
        )
    result = commit_gardening_operation(
        user_id, user['flower_pot'], grant_items=granted_items,
        fish_delta=fish_gain, shard_delta=shards_gain,
        player_attributes=player_attributes,
    )
    for reward_name, quantity, reward_type in harvest_results:
        if reward_type == "item":
            produce_item(reward_name, quantity)
    if fish_gain > 0:
        produce_item("小鱼干", fish_gain)
    if shards_gain > 0:
        produce_item("扭蛋碎片", shards_gain)
    
    # 构建最终回复
    response = "🎉 丰收的时刻到啦！🎉\n"
    # 根据收获的物品，年年有不同反应
    if original_item_name == "神秘的种子":
        response += f"年年也好奇地凑过来，想看看“{original_item_name}”究竟长出了什么……\n"
    elif original_item_name == "破靴子":
        response += f"“哼，我倒要看看你种的靴子能长出什么花来！”年年叉着腰说。\n"
    elif original_item_name == "小杂鱼":
        response += f"“你还真把鱼种下去了啊？！”年年震惊地看着花盆里蹦出来的东西。\n"
    elif original_item_name == "龙骨草种子":
        response += "花盆里散发出一股古老而强大的气息，你种下的【龙骨草种子】终于结果啦！\n"
        response += "“哇！是龙骨草！它身上好像真的有龙的气息...好厉害！”年年在一旁惊叹道。\n"
    elif original_item_name == ITEM_GHOST_PEPPER:
        response += "花盆里散发出一股让你汗毛倒竖的辛辣气息，【幽灵辣椒】终于成熟了！\n"
        response += "“喵啊啊！终于熟了！你离它那么近，不觉得舌头发麻吗？”年年用尾巴捂住鼻子，满脸害怕，“快、快把它收起来，年年感觉要被辣晕了！”\n"
    elif original_item_name == "鲤鱼王":
        response += f"“哇！你种下去的【鲤鱼王】居然真的结果了！”年年震惊地看着从土里蹦出来的【蓄势待发的鲤鱼王】，“它、它好像和之前不太一样了...身上充满了力量，好像在期待着什么！要不...下次钓鱼的时候带上它试试？”\n"
    else:
        response += f"经过漫长的等待，你种下的【{original_item_name}】终于结果啦！\n"
        
    # 根据收获内容，生成不同的描述
    if item_gain_text and fish_gain > 0:
        # 情况一：既有物品，又有小鱼干
        gained_items_str = "、".join(item_gain_text)
        response += f"你从花盆里收获了：{gained_items_str}，以及 {fish_gain} 条小鱼干！"
        if random.random() < 0.5:
            response += "\n年年看着亮晶晶的小鱼干，眼睛都变成了小鱼干的形状！"
        else:
            response += "\n年年帮你把东西收拾好，然后熟练地把部分小鱼干藏进了自己的口袋里。"

    elif item_gain_text:
        # 情况二：只有物品
        gained_items_str = "、".join(item_gain_text)
        response += f"你从花盆里收获了：{gained_items_str}！"
        response += "\n“哇，看起来真不错！”年年评价道。"

    elif fish_gain > 0:
        # 情况三：只有小鱼干 (你提出的问题场景)
        if original_item_name == "小杂鱼":
            response += f"你翻了翻土，什么特别的物品也没发现... 但等等！泥土里居然藏着 {fish_gain} 条小鱼干！看来土地是把鱼的“精华”都吸收了！"
        else:
            response += f"你从花盆里收获了 {fish_gain} 条小鱼干！"
        response += f"\n“哇！是小鱼干！”年年一把扑了过去，差点把花盆打翻，“这些...这些都是年年的！”"

    else:
        # 情况四：什么都没有 (作为保险的 fallback)
        if original_item_name == ITEM_GLOWING_MYSTERY_SEED:
            response += "花盆里的泥土变成了死寂的灰白色。那颗种子耗尽了能量，化作了一滩发臭的黑色粘液...什么都没有留下。\n“呜...好恶心！”年年嫌弃地捂住鼻子，“本小姐早就说它很危险了吧！”"
        else:
            response += "你翻了翻土，但里面空空如也，什么都没有长出来...真是悲伤的故事。"
            response += "\n年年拍了拍你的肩膀：“没关系，失败是成功之母喵！...至少我们还有土。”"

    # 构建并添加最终的资源总结文本
    updated_fish_count = result['fish_count']
    updated_shards_count = result['gacha_shards']
    summary_text = f"\n你现在还有 {updated_fish_count} 条小鱼干和 {updated_shards_count} 个扭蛋碎片。"
    response += summary_text
    

    response += "\n\n花盆现在已经空出来了，快去种点新的东西吧！"
    await matcher.finish(response)

# 特殊灌溉指令
# ---

special_care_matcher = on_command("灌溉", priority=5, block=True)
@special_care_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_use = args.extract_plain_text().strip()

    if not item_to_use:
        await matcher.finish("“你要用什么好东西来灌溉花盆呀？” 年年好奇地探过头来，“指令是：/灌溉 [道具名] 哦！”")
        return

    # 定义可以用于此指令的特殊道具及其效果
    SPECIAL_ITEMS = {
        ITEM_INSTANT_GROWTH: "instant_growth",
        ITEM_FORCE_MUTATION: "force_mutation"
    }

    if item_to_use not in SPECIAL_ITEMS:
        await matcher.finish(f"“唔...” 年年闻了闻你手里的东西，“「{item_to_use}」好像不能用在这里哦，它没有那种神奇的力量。”")
        return

    inventory = user.get('inventory', [])
    if item_to_use not in inventory:
        await matcher.finish(f"“哎呀，你的背包里没有「{item_to_use}」呢！” 年年帮你翻了翻背包，“是不是已经用掉了，或者记错名字了？”")
        return

    pot = user['flower_pot']
    if not pot.get('item_name'):
        await matcher.finish("花盆里空空如也，现在用这么珍贵的东西太浪费啦！")
        return

    # 执行道具效果
    effect = SPECIAL_ITEMS[item_to_use]
    first_event = None
    pending_achievement = None
    response = ""

    if effect == "instant_growth":
        # 将种植时间往前拨，使其瞬间成熟
        pot['plant_time'] = 0 # 设置为0即可确保 time.time() - plant_time 足够大

# 如果对神秘种子使用，替换为专属血肉撕裂文本
        if pot['item_name'] == ITEM_GLOWING_MYSTERY_SEED:
            response = (
                f"你将【月神的眼泪】滴在诡异的泥土上。神圣的时间法则与深渊发生了惨烈的碰撞！\n"
                f"“嘶啦——”\n"
                f"伴随着犹如婴儿啼哭般的空间撕裂声，花盆上方的时间被强行快进！它似乎已经准备好被「/收获」了！\n"
                f"“喵啊！”年年吓得一把捂住耳朵，“刚才……刚才是不是有什么东西在惨叫？！”"
            )
        else:
            response = (
                f"你小心翼翼地将一滴【月神的眼泪】滴入花盆。\n"
                f"“哇啊啊！” 年年发出了惊呼！只见【{pot['item_name']}】在你眼前飞速生长、开花、结果，仿佛经历了一整个轮回！\n\n"
                f"它现在已经完全成熟了，快用「/收获」看看成果吧！"
            )

        pending_achievement = "时间魔法使"

    elif effect == "force_mutation":
        # 将变异修正值设为一个极大的数，确保变异
        pot['mutation_mod'] = 100.0 

# 记录混沌催化剂的叠加使用次数
        pot['catalyst_count'] = pot.get('catalyst_count', 0) + 1
        cat_count = pot['catalyst_count']

        if pot['item_name'] == ITEM_GLOWING_MYSTERY_SEED:
            if cat_count == 1:
                response = "你倒下【混沌催化剂】。紫红色的液体没有渗入泥土，反而像是被什么东西‘舔’干净了。年年正啃着小鱼干，突然竖起耳朵警惕地盯着花盆：“喂，两脚兽，刚才是不是有谁在咽口水？不是我！绝对不是我喵！”"
            elif cat_count < 5:
                response = f"第 {cat_count} 瓶催化剂。周围温度骤降，花盆表面凝结出黑色的冰霜。年年不自觉地往你怀里缩了缩，哪怕冻得打喷嚏还要嘴硬：“阿嚏！我、我才不是害怕，我只是想借你的衣服擦一下鼻涕！离那鬼东西远点！”"
            elif cat_count == 5:
                response = f"轰！第 5 瓶浇下，泥土中猛地张开一只没有瞳孔的惨白巨眼！它没有看着你们，而是看着你们‘身后’的虚无。年年吓得直接跳到了你的头顶上，死死抱住你的脑袋：“喵啊啊啊！它在看什么！我们背后有什么！快救命啊！”"
            elif cat_count < 10:
                response = f"第 {cat_count} 瓶。这已经不再是植物了，它长出了类似神经束的半透明触须，正试图解析周围的空气。年年的喉咙里发出低沉的威胁性呼噜声，但你能感觉到她贴着你的身体在剧烈颤抖，仿佛唤醒了她记忆深处的阴影。"
            elif cat_count == 10:
                response = f"第 10 瓶倾倒而下！容器周围的空间发生折射，巨眼分裂重组，化作了一团不可名状的疯狂概念体！脑海中传来撕裂般的耳鸣。年年紧紧闭上眼睛，用双手捂住你的耳朵带着哭腔大喊：“别听！两脚兽别听它说话！它想把我们拖进那个又冷又黑的地方！”"
            else:
                response = f"你竟然还在倒下第 {cat_count} 瓶！催化剂刚滴落就凭空蒸发。这具容器的形态已经达到了当前维度的极限。年年咬着牙，骑在你的头上拽着你的耳朵：“够了！你这个疯子！你想害死我们吗！本小姐命令你立刻停下！”"
        else:

            # 向右缩进了 4 个空格
            response = (
                f"你打开了【混沌催化剂】的瓶盖，一股不安的气息瞬间弥漫开来。\n"
                f"“喵！？这、这个东西感觉好危险！” 年年警惕地后退了两步，浑身的毛都快炸起来了。\n"
                f"你将液体倒进花盆，土壤发出了诡异的紫色光芒...可以肯定，下次收获时，一定会长出什么不得了的东西！"
            )

# 对“小杂鱼”使用催化剂的全服首发逻辑
        if pot['item_name'] == "小杂鱼":
            first_event = "catalyst_on_trash"

    result = commit_gardening_operation(
        user_id, pot, consume_items=[item_to_use], first_event=first_event,
        first_reward_fish=888 if first_event else 0,
    )
    consume_item(item_to_use, 1)
    bot = get_bot()
    if pending_achievement:
        await grant_achievement(bot, event, user_id, pending_achievement)
    if result['first_claimed']:
        produce_item("小鱼干", 888)
        await grant_achievement(bot, event, user_id, "疯狂的鱼类学家")
        response += f"\n\n✨ 【全服首发发现】 ✨\n“什么？！你居然把这么危险的东西倒在一条无辜的小杂鱼身上？！”年年震惊地看着你，尾巴都竖得笔直。\n你获得了成就【疯狂的鱼类学家】和首发奖励：888条小鱼干！"
    await matcher.finish(response)
