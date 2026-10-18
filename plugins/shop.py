import time
import random   
import asyncio  
import re
from typing import List, Dict
from collections import Counter
import nonebot 
from nonebot import on_command, get_driver, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment, MessageEvent 
from nonebot.permission import SUPERUSER  
from .gardening import NEW_FISHING_ITEM, NEW_GACHA_ITEM
import datetime 
from .gacha import SALVAGEABLE_ITEMS, prize_values, prize_rarity
from common.data_manager import db, User, get_or_create_user, log_item_stats, produce_item, consume_item, consume_item_durability, update_user_assets_hybrid, purchase_market_listing, purchase_shop_item, gift_item, consume_item_and_update_runtime, commit_progression_operation
from .gacha import GACHA_POOL, GACHA_COST
from .crafting import RECIPES as CRAFTING_RECIPES
from .cooking import RECIPES as COOKING_RECIPES, LEGENDARY_RECIPES, LEARNABLE_RECIPES, BLIND_DISH_RESULTS
from .fishing import MAX_STAMINA 
from .housing import HOUSING_CATALOG 
from .bank_system import _start_vault_defense_event
from nonebot_plugin_apscheduler import scheduler 
from common.sqlite_documents import Query
from . import gacha
from .gacha import (
    prize_values, prize_rarity, prize_types, WEEKLY_SHOP_COST,
    force_refresh_shard_shop_stock  
)
# 导入全局状态
from common.config import MARKET_TAX_RATE, CONSIGNMENT_TAX_RATE
from common.config import bot_state, GROUPS_FOR_BROADCAST
from .rift_data import ARTISAN_FORGING_RECIPES, EQUIPMENT_STATS
from common.config import bot_state, normalize_item_name

# 同样从通用数据管理器导入工具
from common.data_manager import get_or_create_user, db, User
from .achievements import grant_achievement
from .shop_data import *
from .shop_data import ITEM_DESCRIPTIONS


# 构建一个快速查询鱼类价格信息的字典
# 这会在插件加载时执行一次，后续查询非常高效
FISH_PRICE_INFO = {
    name: {"min_w": min_w, "max_w": max_w, "price_kg": price_kg}
    for name, min_w, max_w, price_kg, _ in FISH_POOL if price_kg > 0
}


def _get_safe_capacity(level: int) -> int:
    """根据保险箱等级计算小鱼干容量"""
    if level == 0:
        return 0
    base_capacity = 20000
    growth_factor = 40000  
    return base_capacity + (level - 1) * growth_factor

# 次元保险箱升级配置
# 格式: level: {"slots": 新的总槽位数, "cost": {"fish": 小鱼干, "materials": {物品: 数量}}}
DIMENSIONAL_SAFE_UPGRADE_CONFIG = {
    1: {"slots": 4, "cost": {"fish": 3000, "materials": {
        "虚空残渣": 40,
        "星尘瓶": 1,          
        "星尘": 2,     
        "月神的眼泪": 2,     
        "遗落的星辉": 20,     
        "一小撮奇怪的沙子": 10
    }}},
    2: {"slots": 7, "cost": {"fish": 12000, "materials": {
        "暗影晶体": 150,
        "梦境稳定剂": 3,   
        "破碎的梦境碎片": 30,  
        "星尘": 5,    
        "一缕月光": 1
    }}},
    3: {"slots": 10, "cost": {"fish": 30000, "materials": {
        "混沌之核": 100,
        "龙之鳞": 5,    
        "时间的沙漏": 1,     
        "工匠的灵感绘图": 1, 
        "旧时代的齿轮": 5
    }}},
    4: {"slots": 15, "cost": {"fish": 80000, "materials": {
        "废弃的核心": 1,
        "空白的创世页码": 1,
        "月神的眼泪": 1,      
        "遗落的星辉": 100       
    }}}
}

# 唯一性道具列表
# 这些道具在正常情况下，一个玩家只应拥有一件。
UNIQUE_ITEMS = [
    "钓鱼竿", "专业钓鱼竿", "寻宝鱼线", "神秘海螺", "老式相机", 
    "年年的金色呆毛", "完整的星象图", "失落的鉴定师徽章", "海王的信物", "羁绊的信物",
    "次元保险箱", "万象透镜" , "裂隙透视镜", "誓约胜利之剑"
]

CONSIGNMENT_ONLY_ITEMS = [
    "星象图碎片壹", "星象图碎片贰", "星象图碎片叁", "星象图碎片肆",
    "星象图碎片伍", "星象图碎片陆", "星象图碎片柒", "星象图碎片捌",
    "珊瑚梦境碎片·壹", "珊瑚梦境碎片·贰", "珊瑚梦境碎片·叁", "珊瑚梦境碎片·肆",
    "废弃的核心"  # “废弃的核心”作为纪念品，允许被寄售。
]

SPECIAL_VALUE_OVERRIDES = {
    "废弃的核心": 20000  # 虽然是SSR，但其价值等同于UR，手动指定其估值为20000
}

# 2. 定义UR道具的合成路径及其总价值，用于反推组件价值
UR_CRAFTING_PATHS = {
    # 最终UR道具的名称
    "完整的星象图": {
        # 合成该UR道具所需的所有组件
        "components": {
            "星象图碎片壹", "星象图碎片贰", "星象图碎片叁", "星象图碎片肆",
            "星象图碎片伍", "星象图碎片陆", "星象图碎片柒", "星象图碎片捌"
        },
        # 该UR道具的市场公允总价值
        "value": 46000
    },
    "珊瑚梦的约定": {
        "components": {
            "珊瑚梦境碎片·壹", "珊瑚梦境碎片·贰", "珊瑚梦境碎片·叁", "珊瑚梦境碎片·肆"
        },
        "value": 44000
    }
}

CRAFTING_VALUE_DAMPENING_FACTOR = 0.3 # 建议值：0.3 (即材料总价值的30%)

# 为扭蛋产物的估值设定一个理性的“天花板”
GACHA_RARITY_VALUE_CEILING = {
    "R": 100,
    "SR": 500,   # SR物品的最高估值
    "SSR": 1000,  # SSR物品的最高估值
    "UR": 4000,  # UR物品的最高估值，确保其价值极高但又不足以颠覆经济
}



# 商店商品数据
# 商店商品配置
SHOP_ITEMS = {
    "决斗幸运符": {
        "price": 80,
        "description": "在决斗失败时，有50%的几率免除惩罚！(一次性消耗品)",
        "type": "consumable"
    },
    "猫神的祝福": {
        "price": 80,
        "description": "使用后，你的下一次常规/祈愿必定不会是“谢谢参与”，最低也能拿回半数成本。（注：神明也有打盹的时候，该祝福无法抵御极小概率的“致命失误”厄运）。 (一次性Buff)",
        "type": "buff"
    },
    "双倍好感度猫条": {
        "price": 350,
        "description": "使用后24小时内，通过夸奖和投喂获得的好感度翻倍。(一次性Buff)",
        "type": "buff",
        "duration": 86400  # 24小时的秒数
    },
        "一卷胶卷": {
        "price": 200,
        "description": "为你的老式相机补充“弹药”，用来抓拍年年的珍贵瞬间。(消耗品)",
        "type": "consumable"
    },
    "藏宝图碎片": {
        "price": 150,
        "description": "消耗一个来开启一次奖励更丰厚的特殊`/探险`事件！",
        "type": "consumable"
    },
    "改名卡": {
        "price": 200,
        "description": "可以让年年记住你的一个新昵称，在特定场合会用新昵称称呼你。(一次性消耗品)",
        "type": "consumable"
    },
    "送给朋友的猫爪糖": {
        "price": 35,
        "description": "可以购买并赠送给群里的另一个人，对方会收到你的赠礼并增加1点对年年的好感度，同时，年年也会因为你的善举而对你的好感度+1哦！(社交道具)",
        "type": "gift"
    },
    "羁绊的红绳": {
        "price": 3050,
        "description": "一根据说由月老亲自编织的红绳，象征着牢不可破的友谊。可以赠送给群里的另一个人，将你们的羁绊传达给年年，使双方的好感度均大幅提升20点！(社交道具)",
        "type": "gift"
    },
    "豪华封口小鱼干": {
        "price": 9999, # 价格定高一点，防止被恶意频繁使用
        "description": "一整箱散发着致命诱惑的顶级小鱼干！使用后，年年会抱着它去角落大快朵颐，整整24小时都不会在群里说话刷屏（触发全局静音）。“拿这个考验干部？本猫娘今天就破例给你们放个假！”",
        "type": "consumable"
    },
    "猫咪的隐身斗篷": {
        "price": 300,
        "description": "使用后，在你的下一次「/奇袭」中大幅提升成功率！像真正的猫一样融入阴影吧！(一次性消耗品)",
        "type": "buff"
    },
    "老鼠夹子": {
        "price": 300,
        "description": "放在背包里，当有人「/奇袭」你失败时，有几率反过来夹住对方的脚，让他损失惨重！(被动消耗品)",
        "type": "passive"
    },
    "钓鱼竿": {
        "price": 500,
        "description": "永久提升每日`/签到`获得的小鱼干数量！(从3-10条提升到8-20条)",
        "type": "permanent"
    },
    "生长化肥": {
        "price": 200,
        "description": "对花盆里的作物使用，可以使其生长速度提升50%！并提高其基础变异率(一次性消耗品)",
        "type": "consumable"
    },
    "新鲜的鱼肉": {
        "price": 100,
        "description": "最基础的食材，年年感觉只要把它烤一烤就会很好吃！(「/烹饪 猫的报恩（烤鱼）」的基础材料)",
        "type": "consumable"
    },
    "滑溜溜的泥鳅段": {
        "price": 250,
        "description": "处理好的泥鳅，是制作【心惊胆战土豆丝】的神奇原料，不要问为什么泥鳅能变成土豆丝！",
        "type": "consumable"
    },
    "Q弹的虾仁": {
        "price": 200,
        "description": "鲜美的虾仁，可以用来制作【小鱼干究极增鲜炒饭】，让炒饭的口感和鲜味更上一层楼！",
        "type": "consumable"
    }
}


def get_dynamic_shop_price(item_name: str, base_price: int, simulated_sales_count: int = None) -> int:
    """
    增设计算普通商店物品的动态价格。
    价格会根据物品的历史总销量进行上浮或下调。
    """
    # 步骤1 - 无论如何，都先获取数据库中的统计数据。
    item_stats_table = db.table('item_stats')
    Item = Query()
    stat = item_stats_table.get(Item.name == item_name)

    # 如果该物品没有任何统计数据，直接返回基础价格。
    if not stat:
        return base_price
    
    # 步骤2 - 决定本次计算要使用的销量。
    sales_count = 0
    if simulated_sales_count is not None:
        # 如果传入了模拟销量（用于批量购买计算），则使用它。
        sales_count = simulated_sales_count
    else:
        # 否则，使用数据库中的真实商店销量。
        sales_count = stat.get('shop_sales_count', 0)
    
    # 定义价格上涨逻辑。销量每增加3次，价格上涨10%。
    price_increase_factor = (sales_count // 3) * 0.10
    # 【涨价上限】使用min函数确保价格上涨幅度不超过150% (1.5)。
    capped_increase_factor = min(price_increase_factor, 1.5)

    # 计算最终的动态价格。
    dynamic_price = base_price * (1 + capped_increase_factor)

    # 【降价机制】现在可以安全地访问 stat 变量了。
    if sales_count == 0 and stat.get('consumed_count', 0) > 0:
        dynamic_price *= 0.9

    # 返回计算后的价格，并确保结果为整数。
    return int(dynamic_price)



# ---
# 年年独家鉴定术：全物品理论估值函数
# ---
_value_cache = {} # 用于缓存已计算的物品价值，避免重复计算

def estimate_item_value(item_name: str, visited: set = None) -> float:
    """
    通过递归和多源数据，估算一个物品的基础理论价值（小鱼干）。
    这是商人收购逻辑的核心。
    """
    if item_name in _value_cache:
        return _value_cache[item_name]

    if visited is None:
        visited = set()
    if item_name in visited:
        return 0 # 防止无限递归

    visited.add(item_name)
    
    value = 0.0

    # 1. 直接售价 (最高优先级)
    if item_name in SELLABLE_ITEMS:
        value = SELLABLE_ITEMS[item_name]['price']
    elif item_name in SHOP_ITEMS:
        value = SHOP_ITEMS[item_name]['price']
    
    # 2. 扭蛋产出估值 (如果无法直接销售)
    if value == 0:
        for prize_name, p_type, p_value, _, p_weight, p_rarity in gacha.GACHA_POOL:
            if p_value == item_name:
                # 为扭蛋产物估值增加稀有度价值上限
                total_weight = sum(w for _, _, _, _, w, _ in gacha.GACHA_POOL)
                if total_weight > 0 and p_weight > 0: # 避免除零错误
                    probability = p_weight / total_weight
                    base_gacha_value = gacha.GACHA_COST / probability
                    
                    rarity_multiplier = {"R": 0.1, "SR": 1.0, "SSR": 2.5, "UR": 10.0}
                    calculated_value = base_gacha_value * rarity_multiplier.get(p_rarity, 0.1)
                    
                    # 从“价值天花板”字典中获取该稀有度的上限
                    ceiling = GACHA_RARITY_VALUE_CEILING.get(p_rarity, 100) # 默认100
                    
                    # 最终价值取“计算值”和“上限值”中的较小者，防止价格上天
                    value = min(calculated_value, ceiling)
                break

    # 3. 合成产物估值 (如果以上都没有)
    if value == 0:
        ALL_RECIPES = {**CRAFTING_RECIPES, **COOKING_RECIPES, **LEGENDARY_RECIPES}
        for output, recipe in ALL_RECIPES.items():
            if output == item_name:
                if 'materials' in recipe and recipe['materials']:
                    # 估值 = (所有材料的估值之和 * 衰减系数) + 固定的手续费
                    materials_value = sum(estimate_item_value(mat, visited) * qty for mat, qty in recipe['materials'].items())
                    
                    # 引入价值衰减，防止价值无限叠加
                    value = (materials_value * CRAFTING_VALUE_DAMPENING_FACTOR) + recipe.get('crafting_fee', 50)
                    break
                else:
                    # 如果这个配方没有材料，就跳过，继续寻找其他估值方式
                    continue
    
    _value_cache[item_name] = value
    return value

# 可出售物品清单
# 定义哪些物品可以被出售，以及它们的价格
SELLABLE_ITEMS = {
    "闪耀的宝石": {
        "price": 1500, 
        "description": "由【未加工的宝石】精心打磨而成，可以卖给年年换取大量小鱼干。"
    },
    "未加工的宝石": {
        "price": 100,
        "description": "从珠宝店工作中获得的粗糙原石，直接卖给年年只能换点零花钱，但合成后价值连城！"
    },
    "古老的金币": {
        "price": 250,
        "description": "从深海打捞上来的金币，虽然年年看不懂上面的符号，但她知道这是值钱的好东西！"
    },
    "一小袋鱼干": {
        "price": 35,
        "description": "由三条不起眼的小杂鱼合成的产物，但对年年来说，这是最实在的幸福！"
    },
    "纯净的记忆碎片": {
        "price": 150,
        "description": "从被修复的梦境中凝结的纯粹能量，可以卖给年年换取小鱼干。"
    },
    "星尘瓶": {
        "price": 180,
        "description": "装满了星辰碎屑的小瓶子，可以卖给年年换取小鱼干。"
    }
}

# 定义哪些是可回收的垃圾，以及它们的单价
RECYCLABLE_JUNK = {
    "破靴子": 3,
    "水草": 2,
    "破渔网": 5
}


# ---
# 背包分类与稀有度系统
# ---

# 1. 定义道具稀有度及其对应的可爱图标
RARITY_MAP = {
    "UR": "🌈",
    "SSR": "🟡",
    "SR": "🟣",
    "R": "⚪️",
    "JUNK": "🗑️" # 专门给垃圾定义的稀有度
}


# 稀有度手动认证清单
MANUAL_RARITY_MAP = {
    # UR道具
    "年年的金色鱼钩": "UR",   
    "年年的金色围裙": "UR",  
    "时间的沙漏": "UR",        
    "天使的羽毛": "UR",     
    "粉钻锦鲤": "UR",        
    "神圣的金色鱼肉": "UR",     
    "羁绊的信物": "UR",        
    "《情感共鸣理论》": "UR",       
    "《神话时代的食谱残章》": "UR",
    "次元保险箱": "UR",
    "神恩契约": "UR",    
    "汐流之龙": "UR",     
    "世界树的嫩芽": "UR",
    "世界树的永生圣铠": "UR",
    "第一行代码的备份": "UR", 
    "禁忌的创世之核": "UR", 
    "星辰守护之围巾": "UR",    
    "始源之喵刃·创世纪": "UR",
    "万法归一之袍": "UR",
    "星穹之泪": "UR",
    "拉赫姆的残破核心": "UR",
    "终焉守护之誓": "UR",
    "誓约胜利之剑": "UR",
    "残破的勘探设备": "UR",
    "完整的星象图": "UR",
    "沉睡的岁月轮毂": "UR",
    "错位的星轨齿轮": "UR",
    "悖论的游丝指针": "UR",
    "时光之轮": "UR",
    "珊瑚梦的约定": "UR",      
    "梦境沙漏": "UR",         
    "重置时钟": "UR",          
    "命运的后悔药": "UR",     
    "闪耀夺目的琉璃幻饵": "UR",   # 能钓上绝大多数传说级生物，必须是UR
    "遗忘之蝶": "UR",
    "黄金锦鲤": "UR",
    "金枪鱼": "UR",
    "幻彩琉璃鱼": "UR",

    # SSR道具
    "神秘海螺": "SSR",        
    "转运符": "SSR", 
    "龙之鳞": "SSR", 
    "克苏鲁的触须": "SSR",   
    "鱼王面包": "SSR",   
    "超频核心": "SSR",
    "月神的眼泪": "SSR",        
    "悠闲午后吊床": "SSR",      
    "地狱火附魔石": "SSR",           
    "金年年玩偶": "SSR",        
    "银年年玩偶": "SSR",         
    "许愿星的碎片": "SSR",     
    "命运的丝线": "SSR",   
    "猫神渔凭": "SSR",     
    "百年灵芝": "SSR",     
    "失落科技的蓝图": "SSR",  
    "废弃的核心": "SSR",
    "失落的鉴定师徽章": "SSR",  
    "神罚之爪·天启": "SSR",
    "不朽龙心战铠": "SSR",
    "永恒盟约之证": "SSR",
    "星辰壁垒胸甲": "SSR",
    "真理之眼": "SSR",
    "园艺师的直觉": "SSR",
    "战术分析仪": "SSR",
    "裂隙镜片改造图": "SSR",
    "工匠的秘典": "SSR",
    "奇迹的续篇": "SSR",
    "星界旅商的邀请函": "SSR",
    "幸运星屑": "SSR",
    "混沌催化剂": "SSR",     
    "空白的乐谱": "SSR",      
    "一份涂黑的实验报告": "SSR", 
    "星辰之泪": "SSR",
    "法则碎片": "SSR",
    "闪耀的宝石": "SSR",
    "古老的金币": "SSR",
    "时之砂": "SSR",
    "一缕月光": "SSR",
    "裂隙透视镜": "SSR",
    "阿尔法数据碎片": "SSR",
    "不安的低语之匣": "SSR",
    "破碎誓约之戒": "SSR",
    "《失落的星辰菜谱》": "SSR",
    "《海鲜的终极烹饪法》": "SSR",
    "《深海盛宴图鉴》": "SSR",
    "《丰饶之家的秘典》": "SSR",
    "《星运食典》": "SSR",
    "万能药水": "SSR",
    "沉甸甸的腥味肉骨": "SSR",    # 专钓深海巨兽，SSR
    "闪着幽光的深海孢子": "SSR",  # 魔法发光系，SSR
    "散发不祥气息的肉块": "SSR",  # 深渊猎奇系，SSR
    "亮闪闪的金属假饵": "SSR",    # 专捞宝物和食谱，SSR
    "深渊盲眼鱼": "SSR",
    "畸变缝合兽": "SSR",
    "星辉收容匣": "SSR",
    "无瑕的倒影碎片": "SSR",
  # SR道具
    "特工侦察镜": "SR",        
    "灵猫的探云手套": "SR",
    "蓄势待发的鲤鱼王": "SR",   
    "愿者上钩香料": "SR",     
    "生命药水": "SR",      
    "匿踪符": "SR",
    "极鲜的泥浆小虫": "SR",       # 常见与不常见鱼特化，SR
    "香气浓郁的特制海胆酱": "SR", # 极品贝类特化，SR
    "活蹦乱跳的银鳞小鱼": "SR",   # 肉食猛鱼特化，SR
    "极致清甜的素食团子": "SR",   # 素食与观赏鱼特化，SR
    "替身玩偶": "SR",
    "命运的硬币": "SR",
    "星旅者的罗盘": "SR",
    "《元气食堂的秘密》": "SR", 
    "《无光之海的食谱》": "SR", 
    "《山野珍馐集》": "SR",
    "《开拓者的食谱》": "SR",
    "《星与月的耳语》": "SR",
    "《林间甜点派对》": "SR",
    "旧时代的齿轮": "SR",
    "元气食堂的秘密": "SR",
    "破邪猫铃·纯光": "SR",
    "净化的猫爪刃 (地狱火)": "SR",
    "星绒守护披肩": "SR",
    "悲悯之心": "SR",
    "虚空漫游者大衣": "SR",
    "不屈壁垒之铠": "SR",
    "瞬影奇袭之服": "SR",
    "破碎的梦境碎片": "SR",    
    "裂隙深处的藏宝图": "SR", 
    "怪盗的黑手套": "SR",
    "一滴凝固的眼泪": "SR",
    "水晶花": "SR",
    "金丝草": "SR",
    "龙骨草": "SR",
    "黑松露": "SR",
    "以太碎片": "SR",
    "织梦者之露": "SR",
    # R级 (材料/消耗品)
    "虚空残渣": "R",        
    "暗影晶体": "R",        
    "守护之心围巾": "R",
    "破邪猫铃": "R",
    "梦境棱镜": "R",
    "净化的猫爪刃": "R",
    "守护之心围巾·改": "R",
    "幽影行者风衣": "R",
    "恒心守望者胸甲": "R",
    "灵猫之敏捷软甲": "R",
    "混沌之核": "R",        

    # 补充认证：此前只依赖估值回退、来源推断或默认R的道具
    # UR
    "彩虹海参": "UR",
    "归途长明灯": "UR",
    "豪华封口小鱼干": "UR",
    "烬星裁决": "UR",
    "空棘鱼": "UR",
    "命运的休止符": "UR",
    "小杂鱼之王": "UR",
    "星辰壁垒胸甲 (镜反)": "UR",
    "真理之眼 (全知)": "UR",
    "聆星祈愿匣": "UR",

    # 裂隙首领部位锻造装备：名称与 rift_data.EQUIPMENT_STATS 保持一致
    "绯红警戒": "SR",
    "锈心先锋": "SR",
    "神谕": "SR",
    "逆流": "SSR",
    "深渊筹码": "SSR",
    "余音": "SSR",
    "破晓之痕": "SSR",
    "凝望终点": "SSR",
    "两仪裁定": "SSR",
    "禁忌解封之爪": "UR",
    "背誓君王战铠": "UR",
    "不眠者": "UR",
    "寻根": "UR",
    "万象镜界": "UR",
    "奇美拉的视线": "UR",
    "梦碎的摇篮曲": "UR",
    "续写宿命之页": "UR",
    "无名神之泪": "UR",

    # SSR
    "黯然工匠专属锻造图纸·归途长明灯": "SSR",
    "黯然工匠专属锻造图纸·烬星裁决": "SSR",
    "黯然工匠专属锻造图纸·万法归一之袍": "SSR",
    "黯然工匠专属锻造图纸·星穹之泪": "SSR",
    "黯然工匠专属锻造图纸·终焉守护之誓": "SSR",
    "鲍鱼": "SSR",
    "被揉皱的“世界毁灭”原稿": "SSR",
    "波士顿龙虾": "SSR",
    "脆嫩的象拔蚌片": "SSR",
    "弹牙的鲍鱼肉": "SSR",
    "地狱火辣椒": "SSR",
    "帝王蟹": "SSR",
    "翻车鱼": "SSR",
    "海王的信物": "SSR",
    "幻梦之丝": "SSR",
    "皇带鱼": "SSR",
    "羁绊的红绳": "SSR",
    "甲鱼": "SSR",
    "巨型鱿鱼": "SSR",
    "龙鱼": "SSR",
    "龙之力": "SSR",
    "年年的守护符": "SSR",
    "凝视深渊的活体眼球(完全体)": "SSR",
    "扭蛋机所有权证书": "SSR",
    "散发黑气的盲眼鱼肉": "SSR",
    "深海灯笼鱼": "SSR",
    "吸血鬼乌贼": "SSR",
    "象拔蚌": "SSR",
    "鲟鱼": "SSR",
    "一枚勿忘我": "SSR",
    "遗失的昨日星轨": "SSR",
    "月光贝": "SSR",
    "真·猫神的祝福": "SSR",
    "至尊龙鱼肉": "SSR",
    "星穹祈愿札": "SSR",

    # SR
    "黯淡的宝可梦球": "SR",
    "藏宝图碎片": "SR",
    "纯净的记忆碎片": "SR",
    "大闸蟹": "SR",
    "钓鱼竿": "SR",
    "冬灯茶叶月影藏": "SR",
    "多宝鱼": "SR",
    "发光水母": "SR",
    "改名卡": "SR",
    "海胆": "SR",
    "河豚": "SR",
    "黑鱼": "SR",
    "虹鳟鱼": "SR",
    "黄金海胆酱": "SR",
    "加密的研究员通讯记录": "SR",
    "锦绣龙虾": "SR",
    "晶莹剔透的虾球": "SR",
    "老鼠夹子": "SR",
    "鲤鱼王": "SR",
    "鲈鱼": "SR",
    "鳗鱼": "SR",
    "猫咪的隐身斗篷": "SR",
    "命运探测针": "SR",
    "三文鱼": "SR",
    "生长化肥": "SR",
    "双倍好感度猫条": "SR",
    "星尘": "SR",
    "星尘瓶": "SR",
    "星光凝露": "SR",
    "星光水母": "SR",
    "星界辣椒": "SR",
    "星露萝卜": "SR",
    "星之泪喷泉": "SR",
    "鳕鱼": "SR",
    "烟雾弹": "SR",
    "一滴凝固的星泪": "SR",
    "一段无声的旋律": "SR",
    "一份密封的实验报告": "SR",
    "幽灵虾": "SR",
    "月铃南瓜": "SR",
    "装在瓶子里的星光": "SR",
    "自律清扫机器人": "SR",
    "Aris未寄出的信": "SR",
    "月白祈愿札": "SR",
    "裂隙收容匣": "SR",

    # R
    "[损坏的]万象透镜": "R",
    "[损坏的]寻宝鱼线": "R",
    "[损坏的]战术分析仪": "R",
    "[损坏的]专业钓鱼竿": "R",
    "《黯然手记·残页·归途》": "R",
    "《黯然手记·残页·炉火》": "R",
    "《黯然手记·残页·星泪》": "R",
    "《黯然手记·残页·余烬》": "R",
    "《黯然手记·残页·终焉》": "R",
    "《家常小炒入门》": "R",
    "阿丽斯的“星音”调律器": "R",
    "百变怪": "R",
    "鲍汁象拔蚌": "R",
    "冰晶薄荷": "R",
    "菜谱残页": "R",
    "残缺的研究日志": "R",
    "草鱼": "R",
    "潮汐玉米": "R",
    "潮汐玉米精粉": "R",
    "潮汐玉米种子": "R",
    "沉重的、密封的铁盒": "R",
    "宠物草药包": "R",
    "宠物药草暖炉": "R",
    "纯净碎片": "R",
    "带鱼": "R",
    "冬灯茶叶": "R",
    "冬灯茶叶种子": "R",
    "断线水鬼": "R",
    "对年年百分百的爱": "R",
    "多汁的兽肉": "R",
    "发光的神秘种子": "R",
    "肥美的鹿肉": "R",
    "附魔的毛线球": "R",
    "光之麦粒": "R",
    "归航星灯": "R",
    "鬼火辣椒": "R",
    "鳜鱼": "R",
    "海绵宝宝": "R",
    "豪华猫爬架": "R",
    "河神的提问": "R",
    "河豚宝宝": "R",
    "河虾": "R",
    "黑市特招凭证": "R",
    "红枫米": "R",
    "红枫米种子": "R",
    "黄鳝": "R",
    "会唱歌的贝壳": "R",
    "活化岩石": "R",
    "鲫鱼": "R",
    "简易猫抓板": "R",
    "禁忌的契约之证": "R",
    "究极款待·盐烤秋刀鱼": "R",
    "开发者的假发": "R",
    "开拓者的远足干粮": "R",
    "空白的创世页码": "R",
    "哭泣的种子": "R",
    "蓝腮太阳鱼": "R",
    "鲤鱼": "R",
    "料理·猫的报恩（烤鱼）": "R",
    "料理·软糯豆沙团子": "R",
    "龙骨草种子": "R",
    "罗非鱼": "R",
    "猫薄荷麦": "R",
    "猫薄荷麦精粉": "R",
    "猫薄荷麦种子": "R",
    "猫薄荷幼苗": "R",
    "猫神的玩偶": "R",
    "猫爪饼干": "R",
    "猫爪在上符": "R",
    "迷路的萤火虫": "R",
    "蜜糖薯": "R",
    "蜜糖薯种子": "R",
    "暮色茄": "R",
    "暮色茄种子": "R",
    "泥鳅": "R",
    "年年的恶作剧彩票": "R",
    "年年的日记本": "R",
    "年年的私房钱": "R",
    "年年的祝福玩偶": "R",
    "鲶鱼": "R",
    "凝视深渊的活体眼球(觉醒)": "R",
    "凝视深渊的活体眼球(幼生)": "R",
    "暖阳番茄": "R",
    "暖阳番茄种子": "R",
    "派大星": "R",
    "螃蟹": "R",
    "皮皮虾": "R",
    "漂亮的猫碗": "R",
    "漂流贝壳灯": "R",
    "瓶中信": "R",
    "普通的野果": "R",
    "七彩神仙鱼": "R",
    "奇怪的矿石": "R",
    "奇怪的天线": "R",
    "奇迹之种": "R",
    "奇异的鸟蛋": "R",
    "祈福者的慰藉": "R",
    "青鱼": "R",
    "闪光的宝可梦球": "R",
    "深渊凝视者之眼": "R",
    "审计纸鹤屏风": "R",
    "生锈的宝箱": "R",
    "霜晶卷心菜": "R",
    "霜晶卷心菜种子": "R",
    "四季豆": "R",
    "四季豆种子": "R",
    "送给朋友的猫爪糖": "R",
    "随机的T1装备箱": "R",
    "损坏的机器人核心": "R",
    "损坏的研究员ID卡": "R",
    "隼的祝福羽毛": "R",
    "甜蜜花蜜": "R",
    "甜甜的山莓": "R",
    "褪色的合影": "R",
    "万老师的原味上衣": "R",
    "未加工的宝石": "R",
    "小龙虾": "R",
    "小杂鱼": "R",
    "新鲜的蘑菇": "R",
    "星界辣椒种子": "R",
    "星露萝卜种子": "R",
    "幸运四叶草饼干": "R",
    "幸运鱼饵": "R",
    "雪绒莓": "R",
    "雪绒莓果酱": "R",
    "雪绒莓种子": "R",
    "阳光满溢·蜂蜜松饼": "R",
    "野蜂蜜": "R",
    "野猪肉": "R",
    "一袋彩色玻璃珠": "R",
    "一个世界级的BUG": "R",
    "一根被辣哭的猫须": "R",
    "一卷胶卷": "R",
    "一颗糖": "R",
    "一瓶漂流的拉姆尼": "R",
    "一小袋鱼干": "R",
    "以太观景窗": "R",
    "银光刀鱼": "R",
    "银光闪闪的鱼柳": "R",
    "萤火甜瓜": "R",
    "萤火甜瓜种子": "R",
    "永恒契约之证": "R",
    "幽灵辣椒": "R",
    "鱼骨风铃": "R",
    "月白莲藕": "R",
    "月白莲藕种子": "R",
    "月铃南瓜种子": "R",
    "月神之眷": "R",
    "云朵吊篮": "R",
    "云絮草莓": "R",
    "云絮草莓果酱": "R",
    "云絮草莓种子": "R",
    "长满青苔的旧地契": "R",
    "招财猫摆件": "R",
    "织梦留声瓶": "R",
    "智慧果实": "R",
    "走路草的叶子": "R",
    "最初的约定": "R",
    "仰望星空派": "R",
    "会回头瞪人的鱼丸": "R",
    "月光酱油布丁": "R",
    "野菌泡泡汽水": "R",
    "咔嚓作响的水草挞": "R",
    "差点成功的小鱼干蛋糕": "R",
    "沉默的三色浓汤": "R",
    "在盘子里迷路的焗饭": "R",
    "软绵绵的猫窝": "R",
    "年年的专属画框": "R",
    "自动喂食机": "R",
    "粗炼鱼脂": "R",
    "油封火绳": "R",
    "沉线坠": "R",
    "压浪锚": "R",
    "压土袋": "R",
    "挡风帘片": "R",
    "油布锅罩": "R",
    "蓄热炉砖": "R",
    "疏水沟板": "R",
    "保温毡片": "R",
    "防风炉心": "SSR",

    # JUNK
    "断掉的鱼线": "JUNK",
    "漂亮的石头": "JUNK",
    "一张空白的税单": "JUNK",
    "一撮被揉秃的猫毛": "JUNK",
    "用过的逗猫棒替换头": "JUNK",
    "一张画着小鱼干的废纸": "JUNK",
    "一个空的猫粮袋": "JUNK",
    "被咬过的充电线": "JUNK",
    "一张写着“笨蛋”的便利贴": "JUNK",
    "年年打瞌睡时流的口水": "JUNK",
    "一小撮奇怪的沙子": "JUNK",
}

FISH_RARITY_MAP = {
    # 常见鱼类 (R)
    "小杂鱼": "R", "泥鳅": "R", "罗非鱼": "R", "小龙虾": "R", "螃蟹": "R", "河虾": "R", "黄鳝": "R", "皮皮虾": "R",
    # 不常见鱼类 (R)
    "鲫鱼": "R", "鲤鱼": "R", "青鱼": "R", "鲶鱼": "R", "草鱼": "R", "鳜鱼": "R", "带鱼": "R", "蓝腮太阳鱼": "R", "银光刀鱼": "R", "河豚宝宝": "R", "七彩神仙鱼": "R",
    # 稀有鱼类 (SR)
    "鲈鱼": "SR", "黑鱼": "SR", "鳗鱼": "SR", "河豚": "SR", "虹鳟鱼": "SR", "多宝鱼": "SR", "三文鱼": "SR", "鳕鱼": "SR", "大闸蟹": "SR", "海胆": "SR", "幽灵虾": "SR", "锦绣龙虾": "SR", "发光水母": "SR", "星光水母": "SR",
    # 非常稀有 (SSR)
    "甲鱼": "SSR", "鲟鱼": "SSR", "龙鱼": "SSR", "鲍鱼": "SSR", "象拔蚌": "SSR", "帝王蟹": "SSR", "波士顿龙虾": "SSR", "深海灯笼鱼": "SSR", "巨型鱿鱼": "SSR", "皇带鱼": "SSR", "翻车鱼": "SSR", "吸血鬼乌贼": "SSR", "月光贝": "SSR",
    # 传说级 (UR)
    "金枪鱼": "UR", "幻彩琉璃鱼": "UR", "黄金锦鲤": "UR", "粉钻锦鲤": "UR", "空棘鱼": "UR", "彩虹海参": "UR",
}

# 辅助数据2：从 fishing.py 复制鱼类到食材的映射
FISH_TO_INGREDIENT_MAP = {
    "小杂鱼": "新鲜的鱼肉", "泥鳅": "滑溜溜的泥鳅段", "河虾": "Q弹的虾仁", "螃蟹": "鲜美的蟹腿肉", "鳗鱼": "肥美的鳗鱼片",
    "黄鳝": "柔韧的鳝段", "带鱼": "处理好的带鱼", "鲈鱼": "精选鲈鱼肉", "河豚宝宝": "河豚的嫩肉", "发光水母": "发光的蘑菇",
    "七彩神仙鱼": "彩虹鳞片", "锦绣龙虾": "龙虾的精华", "星光水母": "星之凝胶", "月光贝": "月光珍珠", "深海灯笼鱼": "深海之光",
    "巨型鱿鱼": "巨型鱿鱼的触手", "黄金锦鲤": "神圣的金色鱼肉", "粉钻锦鲤": "闪耀的粉色鱼肉", "幻彩琉璃鱼": "琉璃之心",
}

# 辅助数据3：自动生成 食材 -> 鱼类 的反向映射
INGREDIENT_TO_FISH_MAP = {v: k for k, v in FISH_TO_INGREDIENT_MAP.items()}


# 2. 定义道具分类规则 (未来可以随时扩充)
PERMANENT_ITEMS_LIST = [
    "钓鱼竿", "专业钓鱼竿", "寻宝鱼线", "神秘海螺", "老式相机", "年年的金色呆毛",
    "完整的星象图", "失落的鉴定师徽章", "海王的信物", "悠闲午后吊床", "年年的金色鱼钩",
    "丰饶之角的回响", "万象透镜", "古旧的星盘", "奇迹的核心", "破碎的梦境棱镜",
    "鲤鱼王", "战术分析仪", "工匠之识", "羁绊的信物", "裂隙透视镜", "残破的勘探设备", "汐流之龙",
    "年年的金色围裙", "怪盗的黑手套", "次元保险箱", "聆星祈愿匣", "神恩契约",
    "时光之轮", "沉睡的岁月轮毂", "悖论的游丝指针"
]
CONSUMABLE_BUFFS_LIST = [
    "决斗幸运符", "猫神的祝福", "双倍好感度猫条", "匿踪符", "替身玩偶", "猫咪的隐身斗篷",
    "幸运鱼饵", "真·猫神的祝福", "幸运四叶草饼干", "鱼王面包", "启迪香薰", "猫神渔凭",
    "愿者上钩香料", "猫爪在上符", "安抚的熏香", "丰收之舞符咒", "琉璃星光糖", "褪色的祈愿绘马",
    "神罚豁免券", "虹色心情糖豆", "转运符", "生命药水", "可疑的刮刮乐", "打折券", "工匠的灵感绘图",
    "龙神的垂钓之契", "破晓的祈愿", "命运的丝线", "扭蛋机改造扳手", "园艺师的直觉", "年年的私房钱盒子",
    "摸鱼许可证", "刺耳的警告汽笛", "年年的午后茶歇券", "星界旅商的邀请函", "超频核心", "烟雾弹",
    "工匠的秘典", "普通鱼饵", "命运的交易凭证", "万能药水","极鲜的泥浆小虫", "香气浓郁的特制海胆酱", "活蹦乱跳的银鳞小鱼",
    "沉甸甸的腥味肉骨", "闪着幽光的深海孢子", "极致清甜的素食团子","散发不祥气息的肉块", "亮闪闪的金属假饵", "闪耀夺目的琉璃幻饵",
    "月白祈愿札", "星穹祈愿札", "星辉收容匣", "老鼠夹子", "命运探测针",
    "遗失的昨日星轨", "星轨刷新券", "年年的守护符", "裂隙收容匣"
]
CRAFTING_COOKING_MATERIALS_LIST = [
    "小杂鱼", "甲鱼", "水草", "破渔网", "破靴子", "新鲜的鱼肉", "滑溜溜的泥鳅段", "Q弹的虾仁",
    "未加工的宝石", "闪耀的宝石", "古老的金币", "纯净的记忆碎片", "星尘瓶", "龙虾的精华",
    "破损的零件", "年年的“杰作”", "年年的“安慰奖”", "神秘的种子",
    "甜甜的山莓", "巨型鱿鱼的触手", "冰凉的鹅卵石", "奇怪的矿石"
]
QUEST_STORY_ITEMS_LIST = [
    "星象图碎片壹", "星象图碎片贰", "星象图碎片叁", "星象图碎片肆", "星象图碎片伍",
    "星象图碎片陆", "星象图碎片柒", "星象图碎片捌", "珊瑚梦境碎片·壹", "珊瑚梦境碎片·贰",
    "珊瑚梦境碎片·叁", "珊瑚梦境碎片·肆", "年年的秘密日记本钥匙", "梦境稳定剂", "损坏的研究员ID卡",
    "废弃的核心", "珊瑚梦的约定", "《情感共鸣理论》", "一份涂黑的实验报告", "残缺的研究日志",
    "摇篮曲的残缺乐谱", "一个褪色的发条玩具", "一滴凝固的星泪", "一段无声的旋律", "冰冷的牛奶碟",
    "一份密封的实验报告", "破碎的蝴蝶结", "一张模糊的照片", "一串数字ID卡",
        "Aris未寄出的信", "加密的研究员通讯记录", "裂隙镜片改造图"

]
JUNK_ITEMS_LIST = [
    "一撮被揉秃的猫毛", "用过的逗猫棒替换头", "一张画着小鱼干的废纸",
    "一个空的猫粮袋", "被咬过的充电线", "一张写着“笨蛋”的便利贴",
    "年年打瞌睡时流的口水", "一坨不明烧焦物", "结实的撬棍", "一张来自星际银行的错账单",
    "褪色的猫咪项圈", "一盒没送出去的猫咪饼干",
    "一小撮奇怪的沙子", "断掉的鱼线", "漂亮的石头"
]
RIFT_MATERIAL_ITEMS_LIST = ["混沌之核"]
FINISHED_DISH_ITEMS = (
    set(COOKING_RECIPES)
    | set(LEGENDARY_RECIPES)
    | {result["item"] for result in BLIND_DISH_RESULTS}
)
READABLE_BLUEPRINT_ITEMS = {
    recipe["blueprint_item"]
    for recipe in ARTISAN_FORGING_RECIPES.values()
    if recipe.get("blueprint_item")
}


# 3. 核心函数1：获取道具稀有度
def get_item_rarity_and_icon(item_name: str) -> (str, str):
    """
    根据道具名称，返回其稀有度字符串和对应的图标。
    混合了显式定义（扭蛋池）和价值估算两种方式。
    """
    # 1. 【最高优先级】检查手动认证清单
    if item_name in MANUAL_RARITY_MAP:
        rarity = MANUAL_RARITY_MAP[item_name]
        return rarity, RARITY_MAP.get(rarity, "⚪️")

    # 2. 检查扭蛋池的显式定义
    for i, p_value in enumerate(gacha.prize_values):
        if p_value == item_name:
            rarity = prize_rarity[i]
            return rarity, RARITY_MAP.get(rarity, "⚪️")

    # 3. 检查是否为可追溯来源的食材
    if item_name in INGREDIENT_TO_FISH_MAP:
        source_fish = INGREDIENT_TO_FISH_MAP[item_name]
        rarity = FISH_RARITY_MAP.get(source_fish, "R") # 如果找不到鱼，默认为R
        return rarity, RARITY_MAP.get(rarity, "⚪️")

    # 4. 检查是否为料理，根据技能要求判断稀有度
    all_cooking_recipes = {**COOKING_RECIPES, **LEGENDARY_RECIPES}
    if item_name in all_cooking_recipes:
        skill_req = all_cooking_recipes[item_name].get('skill_req', 0)
        if skill_req >= 100:
            rarity = "UR"
        elif skill_req >= 70:
            rarity = "SSR"
        elif skill_req >= 30:
            rarity = "SR"
        else:
            rarity = "R"
        return rarity, RARITY_MAP.get(rarity, "⚪️")


    # 专门处理垃圾
    if item_name in JUNK_ITEMS_LIST or item_name in RECYCLABLE_JUNK:
        return "JUNK", RARITY_MAP["JUNK"]

    # 通过估值来判断稀有度
    value = estimate_item_value(item_name)
    if value >= 5000:
        return "UR", RARITY_MAP["UR"]
    elif value >= 1000:
        return "SSR", RARITY_MAP["SSR"]
    elif value >= 150:
        return "SR", RARITY_MAP["SR"]
    else:
        return "R", RARITY_MAP["R"]

def get_item_category(item_name: str) -> str:
    """优先使用预定义列表分类，未命中时再分析物品名称和描述。"""
    description = ITEM_DESCRIPTIONS.get(item_name, "")

    # 1. 列表优先判断 (最高优先级，最准确)
    if item_name in PERMANENT_ITEMS_LIST: return "永久道具"
    if item_name in QUEST_STORY_ITEMS_LIST: return "任务与剧情"
    if item_name in CONSUMABLE_BUFFS_LIST: return "功能消耗品"
    if item_name in RIFT_MATERIAL_ITEMS_LIST: return "裂隙材料"
    if item_name in JUNK_ITEMS_LIST or item_name in RECYCLABLE_JUNK: return "收藏品与杂物"
    if item_name in FISH_RARITY_MAP: return "通用材料"
    if item_name in EQUIPMENT_STATS: return "信物与装备"
    if item_name in LEARNABLE_RECIPES or item_name in READABLE_BLUEPRINT_ITEMS: return "知识与秘籍"
    if item_name in FINISHED_DISH_ITEMS: return "料理与药剂"
    if item_name in CRAFTING_COOKING_MATERIALS_LIST: return "通用材料"

    # 2. 装备分类
    equipment_keywords = ["信物", "装备", "武器", "防具", "饰品", "护符", "刃", "甲", "章", "之心", "围巾", "核心", "披肩", "软甲", "胸甲", "风衣", "之铠", "之服", "之爪", "战铠", "之证", "之刃", "剑"]
    if any(keyword in item_name for keyword in equipment_keywords):
        return "信物与装备"

    # 3. 知识与成品
    if "菜谱" in item_name or "《" in item_name: return "知识与秘籍"
    dish_keywords = ["料理", "寿司", "汤", "药剂", "秘药", "刺身", "炒饭", "烤鱼", "松饼", "饭", "茶", "鱼排", "滑蛋", "烤肉", "浓汤", "饼干", "蛋糕", "布丁"]
    if any(keyword in item_name or keyword in description for keyword in dish_keywords):
        return "料理与药剂"

    # 4. 功能性消耗品
    buff_keywords = ["使用后", "效果", "Buff", "提升", "减少", "获得", "恢复", "增加", "降低"]
    if any(keyword in description for keyword in buff_keywords):
        return "功能消耗品"

    # 5. 材料分类
    rift_material_keywords = ["裂隙", "暗影", "混沌", "净化", "锻造"]
    if any(keyword in item_name or keyword in description for keyword in rift_material_keywords):
        return "裂隙材料" 

    general_material_keywords = [
        "材料", "食材", "制作", "合成", "用于", "获取", "种子", "肥料", "土壤",
        "园艺", "花", "草", "果实", "木材", "核心", "碎片", "鳞", "羽", "魂", "精华"
    ]
    if any(keyword in item_name or keyword in description for keyword in general_material_keywords):
        return "通用材料" # 分类改名，更准确

    # 6. 垃圾与默认分类
    if item_name in JUNK_ITEMS_LIST or item_name in RECYCLABLE_JUNK: return "收藏品与杂物"
    return "其他道具"


# ---


# 商店指令，以合并转发展示商品。
shop_matcher = on_command("商店", aliases={"shop"}, priority=5, block=True)
@shop_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    base_delay = random.uniform(0.5, 1.2)
    packaging_delay = random.uniform(0.2, 0.5) 
    total_delay = base_delay + packaging_delay
    print(f"[商店查询] 模拟钩子延迟: {total_delay:.2f}s")
    await asyncio.sleep(total_delay)

    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年",
                "uin": bot.self_id,
                "content": content,
            },
        }

    forward_nodes: List[dict] = []

    title_text = "欢迎光临年年的百货商店！喵~ 本日精选商品都在这里啦，走过路过不要错过！"
    forward_nodes.append(create_node(title_text))

    for name, item in SHOP_ITEMS.items():
        dynamic_price = get_dynamic_shop_price(name, item['price'])
        
        item_text = (
            f"【{name}】\n"
            f"▷ 价格: {dynamic_price}条小鱼干\n"
            f"▷ 效果: {item['description']}"
        )
        forward_nodes.append(create_node(item_text))

    footer_text = "看到想要的了吗？\n使用「/购买 [商品名称]」来把它带回家吧！"
    forward_nodes.append(create_node(footer_text))

    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        print(f"发送商店合并转发消息失败: {e}，将降级为普通消息发送。")
        await matcher.send("呜...年年想把商品列表打包发给你，但是失败了...只好这样发给你啦！")
        
        fallback_text = "欢迎光临年年的小鱼干商店！喵~\n--------------------\n"
        for name, item in SHOP_ITEMS.items():
            # // 注释: 在降级为普通消息发送时，同样需要计算并显示动态价格。
            dynamic_price = get_dynamic_shop_price(name, item['price'])
            fallback_text += f"【{name}】\n"
            # // 注释: 此处也使用 dynamic_price 变量。
            fallback_text += f"   - 价格: {dynamic_price}条小鱼干\n"
            fallback_text += f"   - 效果: {item['description']}\n"
        fallback_text += "--------------------\n使用 `/购买 [商品名称]` 来购买吧！"
        
        await bot.send(event, fallback_text)

# 购买指令处理器
buy_matcher = on_command("购买", aliases={"buy"}, priority=5, block=True)
@buy_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    arg_text = args.extract_plain_text().strip()
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)

    if not arg_text:
        await matcher.finish("你想购买什么呀？\n- `/购买 [商品名称]` 从商店购买\n- `/购买 [清单ID]` 从交易所购买")
        return

    # ---
    # 分支1: 如果参数是数字，则执行【交易所购买】逻辑
    # ---
    if arg_text.isdigit():
        from . import marketplace

        listing_id = int(arg_text)
        market_table = db.table('marketplace')
        listing = market_table.get(doc_id=listing_id)

        if not listing or listing.get('status') != 'active':
            await matcher.finish("这个商品不存在或者已经被别人买走啦！下次手要快一点哦！")
            return

        bargain_info = listing.get("bargain_info")
        if bargain_info and time.time() < bargain_info.get("expires_at", 0):
            await matcher.finish("哎呀，这件商品正在被别人砍价中，暂时不能直接购买哦！")
            return

        if listing['seller_id'] == user_id:
            await matcher.finish("不可以买自己的东西哦，这样刷单是会被年年惩罚的！")
            return

        price = listing['price']
        # 获取商品数量，默认为1
        quantity = listing.get('quantity', 1) 
        # 计算总价
        total_price = price * quantity
        item_name = listing['item_name']

        if item_name in UNIQUE_ITEMS and item_name in user_data.get('inventory', []):
            await matcher.finish(f"哎呀，你的背包里已经有一个【{item_name}】啦，这是独一无二的宝贝，不能拥有第二个哦！")
            return

        # 使用总价检查余额
        if user_data['fish_count'] < total_price:
            await matcher.finish(f"你的小鱼干不够哦，购买{quantity}个【{item_name}】(总价: {total_price})，还差 {total_price - user_data['fish_count']} 条呢。")
            return

        # 【【根据是否为寄售品，计算不同的交易税】】
        is_consignment = listing.get('is_consignment', False)
        tax_rate = CONSIGNMENT_TAX_RATE if is_consignment else MARKET_TAX_RATE
        try:
            result = purchase_market_listing(
                user_id, listing_id, tax_rate, unique_items=UNIQUE_ITEMS
            )
        except ValueError as exc:
            if "insufficient" in str(exc):
                await matcher.finish(f"你的小鱼干不够哦，购买{quantity}个【{item_name}】(总价: {total_price})，请重新确认余额。")
            else:
                await matcher.finish("这个商品的状态刚刚发生了变化，交易没有执行。下次手要快一点哦！")
            return
        seller_id = result['seller_id']
        total_price = result['total_price']
        quantity = result['quantity']
        item_name = result['item_name']
        tax = result['tax']
        earnings = result['earnings']
        consume_item("小鱼干", total_price)
        produce_item(item_name, quantity)

        buyer_name = event.sender.card or event.sender.nickname
        tax_reason = "我辛辛苦苦鉴定和保管的劳务费" if is_consignment else "交易税" # 动态理由
        
        pm_msg = (
            f"叮咚~！好消息！\n你挂在交易所的【{item_name}】被一位识货的冒险者“「{buyer_name}」”买走啦！\n"
            f"售出总价{total_price}条小鱼干(共{quantity}件)，在被年年我吃掉了{tax}条小鱼干的{tax_reason}后，你最终获得了【{earnings}】条小鱼干！\n"
            f"快用「/我的信息」看看你的小金库吧！"
        )
        fallback_msg = f"叮咚~你上架的【{item_name}】被人买走啦，快看看你的小金库是不是变多了！"
        await marketplace._send_notification(bot, event.group_id, seller_id, pm_msg, fallback_msg)

        await matcher.finish(f"交易完成！你用{total_price}条小鱼干换来了心心念念的【{item_name}】x{quantity}！年年已经帮你把它安全地送到背包里啦！")
        return

    # ---
    # 分支2: 如果参数是文本，则执行【商店购买】逻辑
    # ---
    arg_parts = arg_text.split()
    quantity = 1
    item_to_buy = ""

    if len(arg_parts) > 1 and arg_parts[-1].isdigit():
        parsed_quantity = int(arg_parts[-1])
        if parsed_quantity <= 0:
            await matcher.finish("购买数量必须是大于0的整数才行喵！")
            return
        quantity = parsed_quantity
        item_to_buy = " ".join(arg_parts[:-1])
    else:
        item_to_buy = arg_text

    if item_to_buy not in SHOP_ITEMS:
        possible_items = [name for name in SHOP_ITEMS.keys() if item_to_buy in name]
        if len(possible_items) == 1:
            item_to_buy = possible_items[0]
        else:
            await matcher.finish(f"商店里好像没有「{item_to_buy}」这个东西哦？是不是打错字了？")
            return

    item_info = SHOP_ITEMS[item_to_buy]
    base_price_per_item = item_info['price']

    active_buffs = user_data.get('active_buffs', [])
    valid_buffs = [b for b in active_buffs if isinstance(b, dict) and b.get('expires_at', 0) > time.time()]
    discount_rate = 0
    buff_notice = ""
    for buff in valid_buffs:
        if buff.get("effect_id") == "shop_discount":
            discount_rate = buff.get("value", 0)
            buff_notice = f"（已享受【{buff.get('name')}】效果）"
            break
    
    total_price = 0
    
    # 以当前销量作为批量购买的计价起点。
    item_stats_table = db.table('item_stats')
    Item = Query()
    stat = item_stats_table.get(Item.name == item_to_buy)
    current_sales_count = stat.get('shop_sales_count', 0) if stat else 0

    # 开始循环，模拟购买 quantity 个物品。
    for i in range(quantity):
        # 按 current_sales_count + i 计算第 i + 1 件商品的价格。
        # 这样可以确保第4个、第7个...物品的价格会正确上涨。
        simulated_price = get_dynamic_shop_price(item_to_buy, base_price_per_item, current_sales_count + i)
        
        # 对每个物品的动态价格应用折扣。
        final_price_per_item = int(simulated_price * (1 - discount_rate))
        
        # 将计算出的单价累加到总价中。
        total_price += final_price_per_item

    item_type = item_info.get('type')
    if item_type in ['permanent', 'unique']:
        if quantity > 1:
            await matcher.finish(f"【{item_to_buy}】是独一无二的宝贝，一次只能买一个哦！")
            return
        if item_to_buy in user_data.get('inventory', []):
            await matcher.finish("你已经拥有这个永久道具啦，不需要重复购买哦！")
            return

    if user_data['fish_count'] < total_price:
        await matcher.finish(f"噢噢...你的小鱼干不够哦，购买{quantity}个【{item_to_buy}】需要{total_price}条小鱼干，还差 {total_price - user_data['fish_count']} 条呢。{buff_notice}")
        return

    try:
        purchase_result = purchase_shop_item(
            user_id, item_to_buy, quantity, base_price_per_item,
            discount_rate, item_type in ['permanent', 'unique'],
        )
    except ValueError as exc:
        if "insufficient" in str(exc):
            await matcher.finish(
                f"噢噢...你的小鱼干不够哦，购买{quantity}个【{item_to_buy}】需要{total_price}条小鱼干，请重新确认余额。{buff_notice}"
            )
        elif "unique" in str(exc):
            await matcher.finish("你已经拥有这个永久道具啦，不需要重复购买哦！")
        else:
            await matcher.finish("商店状态刚刚发生了变化，本次购买没有执行，请再试一次哦！")
        return
    total_price = purchase_result['total_price']
    consume_item("小鱼干", total_price)
    produce_item(item_to_buy, quantity)
    print(f"[商店系统] 物品【{item_to_buy}】的商店销量已更新至 {purchase_result['shop_sales_count']}。")

# 基础文案
    reply_msg = f"“谢谢惠顾喵！”年年开心地收下了你的{total_price}条小鱼干{buff_notice}，然后像变魔术一样，将崭新的【{item_to_buy}】x{quantity} 塞到了你的手里。"
    
    # 只有 10% 的概率会冒出吐槽成本的彩蛋，解决复读机问题
    if random.random() < 0.10:
        reply_msg += f"\n（年年小声嘀咕着：“现在进货的成本真是越来越高了，本猫娘也就是赚点辛苦钱...”）"
        
    reply_msg += "\n“要好好使用它哦！期待你下次光临！”"

    await matcher.send(MessageSegment.at(user_id) + reply_msg)


# 这个指令用于激活那些需要主动使用的Buff类道具
use_item_matcher = on_command("使用", priority=5, block=True)
@use_item_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_use = args.extract_plain_text().strip()
    item_to_use = normalize_item_name(item_to_use)

    if not item_to_use:
        await matcher.finish("你要使用什么道具呀？指令格式：/使用 [道具名称]")

    inventory = user.get('inventory', [])
    if item_to_use not in inventory:
        await matcher.finish(f"你的背包里好像没有【{item_to_use}】哦。")

    # 拦截鱼饵类道具的使用
    if item_to_use in ["普通鱼饵", "高级鱼饵"]:
        await matcher.finish(f"“等一下！”年年按住了你的手，“【{item_to_use}】这种鱼饵是「/钓鱼」的时候就会自动消耗的，不需要主动使用啦，笨蛋！”")
        return

    if item_to_use == "随机的T1装备箱":
        candidates = [
            name for name, details in EQUIPMENT_STATS.items()
            if str(details.get("tier", "")).startswith("T1")
        ]
        if not candidates:
            await matcher.finish(
                "年年敲了敲箱盖，里面一点回声也没有："
                "“先别开，这只箱子今天好像睡着了喵。”"
            )
        reward = random.choice(candidates)
        try:
            commit_progression_operation(
                user_id,
                consume_items={item_to_use: 1},
                grant_items={reward: 1},
                reason="open_rift_t1_equipment_box",
            )
        except ValueError:
            await matcher.finish(
                "年年刚把爪子搭上锁扣，箱子便化成一团量子泡沫。"
                "“背包里的东西刚刚动过啦，再确认一次喵。”"
            )
        consume_item(item_to_use, 1)
        produce_item(reward, 1)
        await matcher.finish(
            f"箱盖在被观测的一刻“啪”地弹开，里面安静躺着【{reward}】。\n"
            "年年抱起来掂了掂，尾巴得意地一翘："
            "“至少这次没有坍缩成空箱。快收好喵！”"
        )
        return
    
    # “双倍好感度猫条”的使用逻辑
    if item_to_use == "双倍好感度猫条":
        inventory.remove(item_to_use) # 从背包消耗
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 添加带有过期时间戳的Buff
        expires_at = time.time() + SHOP_ITEMS[item_to_use]['duration']
        active_buffs.append({"name": item_to_use, "expires_at": expires_at})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【双倍好感度猫条】！在接下来24小时内，年年对你的好感会双倍提升哦！")

    # “打折券”的使用逻辑
    elif item_to_use == "打折券":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        
        # 这是一个持续1小时的8折优惠
        expires_at = time.time() + 3600 
        active_buffs.append({"name": "商店八折优惠", "effect_id": "shop_discount", "value": 0.2, "expires_at": expires_at})
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【打折券】！在接下来1小时内，你在商店所有消费都将享受八折优惠！")


# “黑市特招凭证”的使用逻辑
    elif item_to_use == "黑市特招凭证":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        
        # 添加一个单次生效的隐形Buff，不设时间限制，依赖打工系统手动消耗
        active_buffs.append({"name": "高阶工作保底", "effect_id": "force_high_tier_job"})
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【黑市特招凭证】！下一次打工将必定触发你已解锁的高阶职业！\n“赚了小鱼干要记得上交哦！”年年在一旁傲娇地提醒你。")

# “万能药水”的使用逻辑
    elif item_to_use == "万能药水":
        inventory.remove(item_to_use) # 从背包消耗
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        current_time = time.time()
        
        # 1. 强效净化：剔除所有带负面减益的 Buff（例如“心神不宁”等 power_bonus < 0 的状态）
        active_buffs[:] = [b for b in active_buffs if not (isinstance(b, dict) and b.get("power_bonus", 0) < 0)]
        
        # 2. 挂载新的增益 Buff (持续 30 分钟)
        expires_at = current_time + 1800
        # 先清除可能存在的同名旧 Buff 防冲突
        active_buffs[:] = [b for b in active_buffs if isinstance(b, dict) and b.get("name") != "万能药水·潜能激发"]
        active_buffs.append({"name": "万能药水·潜能激发", "power_bonus": 150, "duration": 1800, "expires_at": expires_at})
        
        # 3. 恢复 100 点体力（为了防止溢出过多，这里设置最高不超过原有的体力上限 + 100）
        new_stamina = user.get('current_stamina', 0) + 100
        
# 万能药水
        update_user_assets_hybrid(user_id, {
            'inventory': inventory, 
            'active_buffs': active_buffs, 
            'current_stamina': new_stamina
        })
        
        await matcher.send(
            "你无视了年年嫌弃的眼神，捏着鼻子一口气灌下了【万能药水】！\n"
            "瞬间，一股霸道的暖流席卷全身，之前在裂隙里积累的疲惫和负面情绪被粗暴地一扫而空！\n\n"
            "“喵？！你、你身上在发光诶！”年年吓得退后了半步，尾巴毛都炸了起来，但马上又凑过来绕着你转了两圈，蓝色的眼睛闪闪发亮，“好厉害的气场...感觉现在的你，一拳就能把那个什么深渊巨兽打飞呢！”\n\n"
            "（她突然得意地叉起腰）“哼哼，不愧是本小姐看中的两脚兽！走吧走吧！趁着药效还在，我们去把裂隙深处那些藏着小鱼干的怪物全端了！”\n\n"
            "💥【万能药水生效】💥\n"
            "▶ 强效净化：已强行驱散身上所有的负面状态（Debuff）！\n"
            "▶ 充能完毕：恢复 100 点探索体力！\n"
            "▶ 潜能激发：羁绊之力激增 150 点，持续 30 分钟！"
        )

    elif item_to_use == "“今天也要开心”小饼干":
        inventory.remove(item_to_use) # 消耗道具。
        consume_item(item_to_use, 1)
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': user.get('active_buffs', [])})
        await matcher.send("你吃下了一块心形的小饼干，上面画着可爱的笑脸。虽然身体没有感到任何变化，但看着年年期待的眼神，你的心情似乎真的变好了一点点。")

    elif item_to_use == "豪华封口小鱼干":
        # 设定静音状态和结束时间（24小时后）
        mute_end_time = time.time() + 86400
        consume_item_and_update_runtime(
            user_id, item_to_use,
            {"is_muted": True, "mute_end_time": mute_end_time},
        )
        bot_state["is_muted"] = True
        bot_state["mute_end_time"] = mute_end_time
        consume_item(item_to_use, 1) # 记录经济消耗

        await grant_achievement(bot, event, user_id, "猫娘的静音键") 
        
        await matcher.finish(
            "你吃力地搬出了一大箱【豪华封口小鱼干】！\n"
            "年年的眼睛瞬间变成了小鱼干的形状，一把将箱子抢了过去：“哇！算你识相！既然你这么有诚意，本小姐今天就大发慈悲，不跟你们这些凡人计较了！我要去享用大餐啦，谁也别来烦我！”\n"
            "（效果：年年抱着小鱼干去角落了，接下来的24小时内，她将进入【绝对静音】状态，不再回复群内的任何消息！）"
        )


    elif item_to_use == "真·猫神的祝福":
        inventory.remove(item_to_use) # 从背包消耗
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 为了与 lottery.py 的检查逻辑'真·猫神的祝福' in active_buffs 保持一致
        # 使用字符串记录该祝福，与祈愿模块的判断方式一致。
        if "真·猫神的祝福" not in active_buffs:
             active_buffs.append("真·猫神的祝福")
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send(MessageSegment.at(user_id) + "你使用了【真·猫神的祝福】！一股庞大而温暖的力量包裹了你，你感觉下一次去神社必然会有神迹发生！")

    elif item_to_use == "幸运鱼饵":
        inventory.remove(item_to_use) # 从背包消耗
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        active_buffs.append({"name": item_to_use, "type": "one-time"})
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【幸运鱼饵】！鱼饵在你的手中闪闪发光，似乎有神秘的力量汇聚其上。你的下一次钓鱼，必有收获！")

    elif item_to_use == "命运探测针":
        # 1. 消耗道具
        inventory.remove(item_to_use)
        consume_item("命运探测针", 1)

        # 2. 获取当前的动态权重并抽奖
        current_weights = gacha.calculate_gacha_weights(user, bot_state, "")
        chosen_index = random.choices(range(len(gacha.prizes)), weights=current_weights, k=1)[0]
        
        # 3. 提取预知的奖品信息
        locked_prize = {
            "name": gacha.prizes[chosen_index],
            "type": gacha.prize_types[chosen_index],
            "value": gacha.prize_values[chosen_index],
            "description": gacha.prize_descriptions[chosen_index],
            "rarity": gacha.prize_rarity[chosen_index]
        }
        locked_rarity = locked_prize["rarity"]

        # 4. 根据稀有度决定是否锁定命运
        if locked_rarity in ["SR", "SSR", "UR"]:
            # 探测到好运：存入数据库锁定
            update_user_assets_hybrid(user_id, {
                'inventory': inventory, 
                'gacha_prediction': locked_prize  # 将大奖结果存入新字段
            })
            
            msg = (
                "你使用了【命运探测针】，它化作一道流光钻进了扭蛋机中！\n"
                f"✨探测针发出耀眼的光芒！它为你预见了未来：下一次扭蛋已被锁定为【{locked_rarity}】级物品！\n"
                "“去吧！”年年兴奋地对你说，“看来是个大宝贝呢，去迎接属于你的命运吧！”"
            )
        else:
            # 探测到厄运 (R级)：不存入数据库，道具自我牺牲
            update_user_assets_hybrid(user_id, {
                'inventory': inventory
                # 不锁定低稀有度结果，下次扭蛋仍随机抽取
            })
            
            msg = (
                "你使用了【命运探测针】，它化作一道流光钻进了扭蛋机中...\n"
                f"💥啪！探测针在接触到扭蛋机的一瞬间粉碎了！它为你挡下了一次必定抽出【{locked_rarity}】级垃圾的厄运！\n"
                "“好险好险...”年年拍了拍胸口，“探测针自我牺牲吸收了霉运，你的下一次扭蛋已经重新随机啦！”"
            )

        # 5. 发送最终结果并结束当前流程
        await matcher.finish(MessageSegment.at(user_id) + "\n" + msg)
        return

    elif item_to_use == "猫神的祝福":
        inventory.remove(item_to_use) # 从背包消耗
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 添加一个简单的标记，表示Buff已激活
        active_buffs.append("猫神的祝福") # 或者使用字典 {'name': '猫神的祝福'}

        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【猫神的祝福】！一股神秘的力量笼罩了你，下次祈愿时似乎会有好运降临！")

    elif item_to_use == "四叶草护身符":
        inventory.remove(item_to_use) # 从背包消耗
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        
        # 检查是否已有同名Buff，如果有，则增加次数，否则创建新的
        existing_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == item_to_use), None)
        if existing_buff:
            existing_buff['uses'] = existing_buff.get('uses', 0) + 5 # 每次使用增加5次效果
        else:
            active_buffs.append({"name": item_to_use, "uses": 5}) # 首次获得，提供5次效果
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【四叶草护身符】！一股幸运的力量包裹了你，在接下来的5次扭蛋中，你获得稀有物品的概率将大幅提升！")

    # 幸运四叶草饼干 使用逻辑
    elif item_to_use == "幸运四叶草饼干":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 这是一个持续1次的强力Buff
        active_buffs.append({"name": "幸运四叶草饼干", "type": "one-time", "target": "gacha"})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你吃下了【幸运四叶草饼干】，感觉幸运值爆棚！你的下一次「/十连扭蛋」中，必定会出现至少2个SR或更高稀有度的物品！")


    elif item_to_use == "工匠的秘典":
        inventory.remove(item_to_use) # 从背包消耗
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        
        # 为防止重复添加，先移除已存在的同类buff，确保效果不叠加
        active_buffs[:] = [b for b in active_buffs if not (isinstance(b, dict) and b.get("type") == "crafting")]

        crafting_buff = {
            "name": "工匠的祝福", 
            "bonus": 0.25, # 提升25%的成功率
            "type": "crafting", 
            "one_time": True # 标记为一次性
        }
        active_buffs.append(crafting_buff)
        
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'active_buffs': active_buffs
        })
        
        await matcher.send(
            MessageSegment.at(user_id) +
            " 你仔细研读了【工匠的秘典】，感觉茅塞顿开，对物品的构造有了全新的理解！\n"
            "下次合成时，你的成功率将获得极大提升！"
        )


    elif item_to_use == "丰收之舞符咒":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        active_buffs[:] = [b for b in active_buffs if not (isinstance(b, dict) and b.get("name") == "丰收之舞符咒")]
        active_buffs.append({"name": "丰收之舞符咒", "type": "one-time", "target": "housing_work", "value": 0.25})
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        
        await matcher.send("你使用了【丰收之舞符咒】！符咒化作活泼的光点融入了你的家中，在你的下一次家园工作中，你的收益将会提升25%！")


    elif item_to_use == "鱼王面包":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 这是一个持续10次的钓鱼Buff
        active_buffs.append({"name": "鱼王面包", "uses": 10, "target": "fishing"})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你将【鱼王面包】掰碎了撒入水中，在接下来的10次「/钓鱼」中，钓到稀有鱼的概率大幅提升，且绝对不会钓到垃圾！")

    # “改名卡”的使用逻辑
    elif item_to_use == "改名卡":
        await matcher.finish("改名卡需要指定新名字哦！请使用指令：/设置昵称 [你的新昵称]")

    elif item_to_use == "匿踪符":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])

        from .game_catalogs import STEALTH_BUFF_DURATION_SECONDS
        duration = STEALTH_BUFF_DURATION_SECONDS
        expires_at = time.time() + duration
        active_buffs.append({"name": "匿踪", "effect_id": "stealth_buff", "expires_at": expires_at})
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【匿踪符】，你的身影在空气中变得模糊，气息也完全消失了。在接下来的24小时内，任何人都无法通过侦察找到你的踪迹！")

    elif item_to_use == "替身玩偶":
        await matcher.finish("【替身玩偶】是放在背包里就能生效的被动道具哦，它会在你「/奇袭」失败时自动保护你，不需要主动使用！")

    elif item_to_use == "年年的午后茶歇券":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        housing_info = user.get('housing')
        if not housing_info or not housing_info.get('type'):
            update_user_assets_hybrid(user_id, {'inventory': inventory})
            await matcher.finish("我们还没有家呢，它没能产生任何效果...道具还是被消耗掉了。")
            return
        
        last_work_time = housing_info.get('last_work_time', 0.0)
        cooldown = HOUSING_CATALOG.get(housing_info['type'], {}).get('job', {}).get('cooldown', 86400)

        if time.time() - last_work_time < cooldown:
            housing_info['last_work_time'] = max(0, last_work_time - 10800) # 持续 3 小时。
            update_user_assets_hybrid(user_id, {'inventory': inventory, 'housing': housing_info, 'active_buffs': user.get('active_buffs', [])})
            await matcher.finish("你和年年一起享受了悠闲的下午茶，感觉疲劳都消失了！家园工作的冷却时间减少了3小时！")
        else:
            update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': user.get('active_buffs', [])})
            await matcher.finish("你使用了【年年的午后茶歇券】，但年年发现现在家园工作已经可以进行了，所以它没有产生任何效果。真可惜，道具还是被消耗掉了。")
            return

    elif item_to_use == NEW_FISHING_ITEM: # "愿者上钩香料"
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        active_buffs.append({"name": NEW_FISHING_ITEM, "uses": 5})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send(f"你使用了【{NEW_FISHING_ITEM}】，一股奇特的香味散发出来。在接下来的5次钓鱼中，好运将伴随着你！")

    elif item_to_use == NEW_GACHA_ITEM: # "猫爪在上符"
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        active_buffs.append({"name": NEW_GACHA_ITEM, "uses": 3})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send(f"你使用了【{NEW_GACHA_ITEM}】，符咒化作一道金光融入了扭蛋机。在接下来的3次扭蛋中，似乎更容易获得好东西了！")

    elif item_to_use == "猫咪的隐身斗篷":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 添加一个一次性的Buff
        active_buffs.append({"name": "猫咪的隐身斗篷", "type": "one-time", "target": "attack"})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你将【猫咪的隐身斗篷】披在身上，感觉自己的气息都消失了！在你的下一次「/奇袭」中，你将如鬼魅般难以被察觉！")

    elif item_to_use == "猫神渔凭":
        inventory.remove(item_to_use) # 从背包消耗
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 添加一个一次性的Buff标记，用于在钓鱼时检测
        active_buffs.append({"name": "猫神渔凭", "type": "one-time"})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【猫神渔凭】！一股来自猫神的神秘力量似乎汇聚到了你的鱼竿上，你感觉下一次抛竿必有惊天动地的收获！")

    elif item_to_use == "启迪香薰":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])

        # 这是一个持续15分钟 (900秒) 的增益Buff
        expires_at = time.time() + 900 
        active_buffs.append({
            "name": "启迪香薰", 
            "effect_id": "inspiration_buff", 
            "value": 0.2, # 收益增加 20%。
            "expires_at": expires_at
        })

        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你点燃了【启迪香薰】，奇妙的香气让你头脑清明，灵感迸发！在接下来的15分钟内，进行/打工」的收益将会提升！")

    elif item_to_use == "命运的丝线":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        active_buffs.append({"name": "命运的丝线", "type": "one-time", "target": "gacha"})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【命运的丝线】，它悄然缠绕在你的指尖，微微发光。你感觉命运的天平似乎向你倾斜了……下一次扭蛋时，它将为你规避掉最坏的结果！")

    elif item_to_use == "怀旧的渔网":
        inventory.remove(item_to_use) # 从背包消耗
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        
        # 检查是否已有同名Buff，如果有，则增加次数，否则创建新的
        existing_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == "怀旧渔网之忆"), None)
        if existing_buff:
            existing_buff['uses'] = existing_buff.get('uses', 0) + 20 # 每次使用增加20次效果
        else:
            active_buffs.append({"name": "怀旧渔网之忆", "uses": 20}) # 首次获得，提供20次效果
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【怀旧的渔网】！一股怀旧的气息包裹了你，在接下来的20次钓鱼中，你将更容易钓到那些不起眼的小东西！")


    elif item_to_use == "珊瑚梦的约定":
        inventory.remove(item_to_use) # 消耗约定
        consume_item(item_to_use, 1)

        final_prize = "粉钻锦鲤"
        inventory.append(final_prize) # 获得锦鲤
        produce_item(final_prize, 1)

        update_user_assets_hybrid(user_id, {'inventory': inventory})
        await matcher.finish(
            MessageSegment.at(user_id) +
            "你将【珊瑚梦的约定】递到年年面前，她犹豫地伸出小手触碰它。\n"
            "就在指尖相触的瞬间，珊瑚爆发出璀璨的光芒，光芒中浮现出一幅幅画面：星空下的约定、含泪的告别、长久的等待……\n"
            "光芒散去，一只美丽的【粉钻锦鲤】出现在你的背包中，它亲昵地蹭了蹭你的意识。\n"
            "“我……我想起来了……”年年看着这条鱼，眼角泛起了泪光，但她没有哭，而是露出了一个无比释怀和甜美的笑容。“谢谢你……帮我找回了这么重要的约定。”\n"
            "（你获得了传说中的【粉钻锦鲤】！它似乎因为你的善举而决定永远陪伴着你。现在，你可以去卖给那个识货的神秘商人了！）"
        )

    elif item_to_use == "许愿星的碎片":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1) # 记录消耗
        active_buffs = user.get('active_buffs', [])

        # 添加一个一次性的、用于十连抽的强力Buff
        active_buffs.append({"name": "星辉的约定", "type": "ten-pull-guarantee-2-ssr"})

        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})

        await matcher.finish(
            MessageSegment.at(user_id) +
            "你使用了【许愿星的碎片】！碎片在你手中化作漫天星辉，与你的灵魂产生了共鸣。\n"
            "年年震惊地看着这一幕：“哇！这是…与星星的约定！你下一次进行「/十连扭蛋」的时候，星辰的力量一定会为你带来至少两个超~级~稀有的宝物！”\n"
            "（效果：你的下一次十连扭蛋，必定获得至少两个SSR或更稀有的奖励！）"
        )

    elif item_to_use == "开拓者的勇气刺身":
        # 效果：重置每日探险次数
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        user['daily_adventure_count'] = 0 # 将探险次数归零
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'daily_adventure_count': 0})
        await matcher.finish(MessageSegment.at(user_id) + "你吃下了【开拓者的勇气刺身】，感觉浑身充满了冒险的冲动！今天的探险次数已经重置，可以再次出发了！")

    elif item_to_use == "开拓者的远足干粮":
        if user.get('daily_forage_count', 0) < 1:
            # 返还道具，因为没有实际使用
            await matcher.finish("“等一下！”年年按住了你的手，“我们今天还没去过后山呢，现在吃这个就太浪费啦！先去玩一次再说嘛！”")
            return
            
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1) 
        user['daily_forage_count'] = 0 
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'daily_forage_count': 0})
        await matcher.finish(MessageSegment.at(user_id) + "你吃下了【开拓者的远足干粮】，感觉森林的疲惫一扫而空，双腿又充满了力量！\n“嘿嘿，我就说这东西很管用吧！”年年得意地摇了摇尾巴，“快，我们再去看看还能找到什么好宝贝！”\n（今天的「/后山寻宝」次数已经重置！）")

    elif item_to_use == "星海之露":
        # 效果1：消耗道具
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1) 
        
        # 效果2：钓鱼体力回满
        user['daily_stamina'] = MAX_STAMINA 
        
        # 效果3：添加【星光引路】Buff (裂隙掉落提升)
        active_buffs = user.get('active_buffs', [])
        
        # 先清理掉可能残留的同名旧Buff，防止玩家连喝两杯导致数值无限叠加
        active_buffs[:] = [b for b in active_buffs if not (isinstance(b, dict) and b.get("name") == "星光引路")]
        
        # 增益持续 7200 秒，即 2 小时
        expires_at = time.time() + 7200
        active_buffs.append({
            "name": "星光引路", 
            "effect_id": "rift_loot_bonus_small", 
            "value": 0.10, 
            "expires_at": expires_at
        })
        
# 星海之露
        update_user_assets_hybrid(user_id, {
            'inventory': inventory, 
            'daily_stamina': MAX_STAMINA,
            'active_buffs': active_buffs
        })
        
        # 合并文案：引入年年专属人设对话
        response_text = (
            MessageSegment.at(user_id) +
            "你喝下了【星海之露】，无数星辰在你的体内爆开，化作源源不断的精力！\n"
            "（年年在一旁看着你，有些心疼地用爪子帮你擦了擦嘴角）\n"
            "“笨蛋两脚兽，每次都把自己搞得这么累...喏，体力恢复了就打起精神来！就算要去裂隙那种黑漆漆的地方也要跟紧我，这杯星星的光芒会给我们指路的！”\n\n"
            "✨【钓鱼体力已完全恢复！】\n"
            "✨【获得了状态：星光引路】（2小时内，裂隙探索的掉落率提升10%！）"
        )
        await matcher.finish(response_text)

    elif item_to_use == "不眠者之灯":
        # 效果：重置打工冷却
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        user['last_work_time'] = 0.0 # 将上次打工时间戳归零
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'last_work_time': 0.0})
        await matcher.finish(MessageSegment.at(user_id) + "你一口气喝完了这杯【不眠者之灯】，感觉大脑无比清醒，身体也不再疲惫！可以立刻再次去「/打工」了！")

    elif item_to_use == "超频核心":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 添加一个一次性的、目标为“打工”的强力Buff
        active_buffs.append({"name": "超频核心", "type": "one-time", "target": "work"})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send(
                "你使用了【超频核心】！一股庞大的能量涌入你的身体，感觉浑身充满了力量！\n"
                "年年在一旁惊叹道：“哇！你好像要变身了一样！快趁现在去「/打工」，一定会事半功倍的！”\n"
                "（效果：你的下一次「/打工」将获得巨额额外收益！）"
        )

    elif item_to_use == "幸运星屑":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 写入增益标识
        active_buffs.append({"name": "幸运星屑", "type": "single_pull_percent_boost"})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【幸运星屑】，闪亮的尘埃融入了你的身体。你感觉下一次转动扭蛋机时，会获得来自星空的些许偏爱！")

    elif item_to_use == "命运的交易凭证":
        # 1. 检查商人是否已经来了
        trader_info = bot_state.get("mysterious_trader", {})
        if trader_info.get("is_active"):
            await matcher.finish("“等等！”年年拉住了你的手，“那个神秘商人已经在附近了，不需要再用这个凭证去叫他啦！快去看看他卖什么吧！”")
            # 注意：此处直接返回，道具不会被消耗
            return

        # 2. 消耗道具
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1) # 记录经济系统消耗
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        
        await matcher.send("你撕开了【命运的交易凭证】，凭证瞬间化为无数光点消散在空气中...你感觉远方的时空产生了奇妙的涟漪，似乎有什么人收到了你的召唤！")
        await asyncio.sleep(2)

        # 3. 召唤商人
        try:
            bot = nonebot.get_bot()
            from common.service_registry import get_service
            await get_service('spawn_mysterious_trader')(bot)
        except Exception as e:
            print(f"从道具召唤商人失败: {e}")
            # 即使召唤失败，道具也已经消耗了，这是一种风险
            await matcher.send("（召唤好像失败了...但你的凭证也消失了，真是可惜...）")
        
        # 确保在此处结束逻辑，避免进入最后的 else
        return

    elif item_to_use == "星界旅商的邀请函":
        # 1. 检查星界旅商是否已经来了
        traveler_info = bot_state.get("astral_traveler", {})
        if traveler_info.get("is_active"):
            await matcher.finish("“等等！”年年拉住了你的手，“那个浑身亮晶晶的奇幻商人已经在附近了，不需要再用这个邀请函去叫他啦！”")
            # 注意：此处直接返回，道具不会被消耗
            return

        # 2. 消耗道具
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1) # 记录经济系统消耗
        update_user_assets_hybrid(user_id, {'inventory': inventory})

        await matcher.send("你展开了【星界旅商的邀请函】，邀请函瞬间化为无数星光消散在空气中...你感觉遥远的时空传来了回应，似乎有什么人收到了你的邀请！")
        await asyncio.sleep(2)

        # 3. 召唤星界旅商
        try:
            bot = nonebot.get_bot()
            from common.service_registry import get_service
            await get_service('spawn_astral_traveler')(bot)
        except Exception as e:
            print(f"从道具召唤星界旅商失败: {e}")
            # 即使召唤失败，道具也已经消耗了，这是一种风险
            await matcher.send("（召唤好像失败了...但你的邀请函也消失了，真是可惜...）")

        # 确保在此处结束逻辑，避免进入最后的 else
        return

    elif item_to_use == "月神的馈赠":
        # 效果：重置多种活动
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        # 1. 获取家园数据
        housing_info = user.get('housing', {})
        if housing_info:
            housing_info['last_work_time'] = 0.0 # 重置家园工作

        # 2. 一次性更新所有需要重置的活动
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'daily_adventure_count': 0, # 重置探险
            'last_work_time': 0.0,      # 重置打工
            'housing': housing_info     # 更新家园数据
        })
        await matcher.finish(MessageSegment.at(user_id) + "你品尝了这份如梦似幻的【月神的馈赠】，感觉时间都为你停止了。所有的疲惫都烟消云散，仿佛新的一天才刚刚开始！\n（你的探险、打工、家园工作次数均已重置！）")

    elif item_to_use == "年年的祝福玩偶":
        inventory.remove(item_to_use) # 消耗道具
        consume_item(item_to_use, 1) # 记录消耗

        # 剧情触发
        await matcher.send(MessageSegment.at(user_id) + "你将【年年的祝福玩偶】捧到年年面前，她看到后，没有像往常一样开心地收下，而是愣住了，瞳孔微微收缩。")
        await asyncio.sleep(2.5)
        await matcher.send("她伸出颤抖的手，轻轻触碰了一下玩偶。")
        await asyncio.sleep(3)

        # 触发一段充满赛博朋克与温情风格的特殊事件文本
        event_text = (
            "嗡——\n"
            "玩偶突然散发出柔和但紊乱的光芒，年年的眼中闪过无数星辰般的光点，她的思绪仿佛被拉入了一个遥远而冰冷的梦境。\n"
            "一些不属于她的、破碎的低语从她口中无意识地流出：\n"
            "“...好冷...”\n"
            "“...谁在叫我...Alpha...”\n"
            "“...金色的...是他的眼睛...”\n"
            "“...不要...不要忘记我...”"
        )
        await matcher.send(event_text)
        await asyncio.sleep(4.5)

        # 剧情收尾与奖励发放
        # 1. 定义奖励
        favor_gain = 50  # 这是一个里程碑事件，给予巨额好感度
        fish_gain = random.randint(5000, 8888) # 同样是丰厚的奖励
        permanent_reward_item = "羁绊的信物" # 关系纪念道具

        # 2. 更新用户数据
        user['favorability'] = user.get('favorability', 0) + favor_gain
        user['fish_count'] = user.get('fish_count', 0) + fish_gain
        
        # 只有在玩家没有这个道具时才给予，确保其唯一性
        if permanent_reward_item not in inventory:
            inventory.append(permanent_reward_item)
            produce_item(permanent_reward_item, 1)

        produce_item("小鱼干", fish_gain)

        # 3. 一次性更新数据库
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'favorability': user['favorability'],
            'fish_count': user['fish_count']
        })

        await grant_achievement(bot, event, user_id, "重拾的信物") 

        # 4. 构建最终的回复文本
        final_response = (
            "光芒渐渐隐去，年年用力地眨了眨眼，眼中的迷茫被一种清澈的温柔所取代。玩偶也随之失去了光泽，静静地躺在她的手心。\n\n"
            "她抬起头看着你，露出了一个发自内心的、无比释怀的笑容。\n\n"
            "“我好像...做了一个很长很长的梦。梦里...我一直在找一样东西。现在...好像找到了。”\n"
            "她将那枚已变得朴实无华的玩偶递给你，认真地说：\n"
            "“谢谢你，我的...伙伴。这个，是我们的信物。”\n\n"
            f"（你帮助年年找回了重要的东西，你们的羁绊升华了！好感度永久提升 {favor_gain} 点！）\n"
            f"【你获得了独一无二的【{permanent_reward_item}】！】\n"
            f"【作为感谢，年年还硬塞给了你 {fish_gain} 条小鱼干！】"
        )
        
        await matcher.finish(MessageSegment.at(user_id) + final_response)

    elif item_to_use == "梦境沙漏":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        
        # 1. 获取当前用户数据和家园数据
        user_data = get_or_create_user(user_id)
        housing_info = user_data.get('housing', {})
        
        # 2. 重置所有活动的冷却时间
        user_data['last_work_time'] = 0.0           # 打工
        user_data['last_purify_time'] = 0.0         # 净化裂隙
        user_data['daily_adventure_count'] = 0      # 探险
        user_data['daily_forage_count'] = 0         # 后山寻宝
        if housing_info:
            housing_info['last_work_time'] = 0.0    # 家园工作
            housing_info['last_event_time'] = 0.0   # 家园琐事

        # 3. 处理额外签到逻辑
        # 将签到日期设为昨天，使补签流程可以继续结算。
        last_signin_str = user_data.get('last_signin', '1970-01-01')
        try:
            # 将字符串日期转换为date对象
            last_signin_date = datetime.date.fromisoformat(last_signin_str)
            # 计算出昨天的日期
            yesterday = datetime.date.today() - datetime.timedelta(days=1)
            # 只有在今天已经签过到的情况下，才进行回溯
            if last_signin_date == datetime.date.today():
                 user_data['last_signin'] = yesterday.strftime('%Y-%m-%d')
        except ValueError:
            # 如果日期格式错误，为了安全不处理
            pass

        # 4. 将所有改动一次性更新到数据库
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'last_work_time': user_data['last_work_time'],
            'last_purify_time': user_data['last_purify_time'],
            'daily_adventure_count': user_data['daily_adventure_count'],
            'daily_forage_count': user_data['daily_forage_count'],
            'housing': housing_info,
            'last_signin': user_data['last_signin']
        })
        
        await matcher.finish(MessageSegment.at(user_id) + "你使用了【梦境沙漏】！\n时间在你指尖的沙漏中回溯，所有疲惫和等待都烟消云散！\n“呜喵！这是奇迹的力量！”年年看起来比你还要激动！”")

    elif item_to_use == "重置时钟":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        
        # 获取最新的用户数据进行修改
        user_data = get_or_create_user(user_id)
        housing_info = user_data.get('housing', {})
        
        # 将所有活动的每日计数和冷却时间重置
        updates = {
            'inventory': inventory,
            'last_work_time': 0.0,
            'daily_adventure_count': 0,
            'daily_cooking_count': 0,
            'daily_stamina': MAX_STAMINA,
            'daily_fishing_count': 0,
            'daily_forage_count': 0,
            'last_purify_time': 0.0
        }
        if housing_info:
            housing_info['last_work_time'] = 0.0
            housing_info['last_event_time'] = 0.0
            updates['housing'] = housing_info

        update_user_assets_hybrid(user_id, updates)
        
        await matcher.finish(
            MessageSegment.at(user_id) + "你使用了神器【重置时钟】！\n"
            "古老的时钟在你手中化为光沙，你感觉时间的枷锁从身上脱落，仿佛迎来了全新的一天！\n"
            "“哇！好厉害！”年年震惊地看着这一幕，“感觉...今天可以做好多好多的事情了！”\n"
            "（你的打工、探险、烹饪、钓鱼、寻宝、净化裂隙和家园工作的每日限制与冷却时间均已重置！）"
        )

    elif item_to_use == "年年的绝对领域":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        
        # 赋予一个持续30天的、用于防止银行被抢的Buff
        duration_seconds = 30 * 86400 
        expires_at = time.time() + duration_seconds
        active_buffs.append({
            "name": "绝对领域展开中", 
            "effect_id": "bank_rob_immunity", 
            "expires_at": expires_at
        })
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send(
            "你使用了【年年的绝对领域】！年年红着脸在你面前展开了一个心形的、闪耀着金色光芒的力场，将你的个人金库紧紧包裹了起来！\n"
            "“哼，展开这个很消耗体力的...这一个月你就给本小姐安分一点！”"
        )

    elif item_to_use == "猫爪饼干":

        housing_info = user.get('housing')
        if not housing_info or not housing_info.get('type'):
            await matcher.finish("“我们还没有家呢，吃了这个饼干也没地方补充活力呀！”年年阻止了你，“还是先留着吧！”")
            return

        # 步骤2 - 智能检查：现在同时检查“活力”和“冷却”，确保在真正无需使用时才阻止玩家。
        house_type = housing_info['type']
        job_info = HOUSING_CATALOG.get(house_type, {}).get('job', {})
        cooldown = job_info.get('cooldown', 64800)
        
        # 在判断前，先获取当前的活力值。
        current_vigor = housing_info.get('home_vigor', 100)

        # 检查玩家背包中是否有“悠闲午后吊床”并应用其冷却缩减效果。
        if "悠闲午后吊床" in user.get('inventory', []):
            cooldown /= 2
        
        last_work_time = housing_info.get('last_work_time', 0.0)
        # 如果冷却时间已结束，则提示玩家无需使用饼干。
        if current_vigor >= 100 and time.time() - last_work_time >= cooldown:
            await matcher.finish("“你的活力满满，并且随时可以开始工作，现在吃饼干就太浪费啦！把它留到更需要的时候吧！”年年贴心地提醒道。")
            return

        MAX_DAILY_COOKIES = 3 
        today_str = str(datetime.date.today())
        
        # 从用户数据中获取上次食用日期和已食用数量。
        last_consumption_date = user.get('last_cookie_consumption_date', '1970-01-01')
        daily_consumed_count = user.get('daily_cookie_consumed_count', 0)

        # 如果上次食用不是今天，则将计数器归零。
        if last_consumption_date != today_str:
            daily_consumed_count = 0 
        
        # 如果已达到上限，则发送提示并结束。
        if daily_consumed_count >= MAX_DAILY_COOKIES:
            await matcher.finish(f"“呜喵！今天已经吃了 {daily_consumed_count} 个饼干了，肚子好撑...”年年揉了揉肚子，“再吃下去就要变成小胖猫了！明天再吃吧！”")
            return
            
        # 步骤4 - 执行道具核心效果。
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        
        # 效果a - 将上次工作时间戳前移6小时，实现“冷却缩减”。
        COOLDOWN_REDUCTION_SECONDS = 21600 
        housing_info['last_work_time'] -= COOLDOWN_REDUCTION_SECONDS
        
        # 恢复活力。
        current_vigor = housing_info.get('home_vigor', 0)
        vigor_to_restore = 50
        new_vigor = min(100, current_vigor + vigor_to_restore)
        restored_amount = new_vigor - current_vigor
        housing_info['home_vigor'] = new_vigor
        
        # 效果c - 更新食用计数与日期。
        user['daily_cookie_consumed_count'] = daily_consumed_count + 1
        user['last_cookie_consumption_date'] = today_str
        
        # 步骤5 - 将所有改动一次性更新到数据库，确保数据一致性。
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'housing': housing_info,
            'daily_cookie_consumed_count': user['daily_cookie_consumed_count'],
            'last_cookie_consumption_date': user['last_cookie_consumption_date'],
            'active_buffs': user.get('active_buffs', []) 
        })
        
        # 发送成功提示
        await matcher.finish(
            "你吃下了一块香喷喷的【猫爪饼干】，感觉瞬间充满了新的活力，之前工作的疲惫一扫而空！\n"
            f"“嘿嘿，好吃吧！”年年得意地摇了摇尾巴，“这可是我们亲手做的！”\n"
            f"【你的家园工作冷却时间减少了6小时！】\n"
            f"【你的家园活力恢复了 {restored_amount} 点，当前为 {new_vigor}/100 ！】\n"
            f"（今天已食用 {user['daily_cookie_consumed_count']}/{MAX_DAILY_COOKIES} 个猫爪饼干）"
        )

    elif item_to_use == "琉璃星光糖":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        
        existing_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == item_to_use), None)
        if existing_buff:
            existing_buff['uses'] = existing_buff.get('uses', 0) + 3
        else:
            active_buffs.append({"name": "琉璃星光糖", "uses": 3})
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【琉璃星光糖】！一股清甜的星光之力包裹着你，在接下来的3次扭蛋中，你将不会再抽到任何“垃圾”了！")

    elif item_to_use == "褪色的祈愿绘马":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        
        # 检查是否已有同名Buff，防止重复添加
        if not any(b for b in active_buffs if isinstance(b, dict) and b.get("name") == item_to_use):
            active_buffs.append({"name": "褪色的祈愿绘马", "type": "one-time-ssr"})
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【褪色的祈愿绘马】！古老的木牌在你手中化为光点消失，一个关于奇迹的约定已经悄然生效。在下一次十连抽时，它将回应你的期待！")

    elif item_to_use == "阳光猫薄荷饼干":
        from common.bot_helpers import change_mood_temporarily
        from common.mood_policy import active_mood_lock
        lock = active_mood_lock(bot_state)
        if lock and lock["mood"] != "开心":
            await matcher.finish(
                f"年年因【{lock['reason']}】仍沉浸在【{lock['mood']}】中，现在吃不下这块饼干。"
                "道具没有消耗，等她慢慢走过这段时间吧。"
            )
        
        if bot_state.get("current_mood") == "开心":
            await matcher.finish("年年现在已经很开心啦，不用再给她吃饼干了，留着下次吧！")
            return
            
        mood_end_time = max(time.time() + 120 * 60, float(lock["until"]) if lock else 0.0)
        consume_item_and_update_runtime(
            user_id, item_to_use,
            {"current_mood": "开心", "is_in_temp_mood": True,
             "temp_mood_end_time": mood_end_time},
        )
        consume_item(item_to_use, 1)
        
        # 调用函数，临时将心情变为“开心”，持续2小时（120分钟）
        await change_mood_temporarily("开心", 120)
        
        await matcher.finish(
            "你将【阳光猫薄荷饼干】递给了年年，她好奇地闻了闻，然后小口地吃了起来。\n"
            "“喵~！”吃完后，她幸福地眯起了眼睛，尾巴在身后开心地摇来摇去，主动用脸颊蹭了蹭你的手。\n"
            "（年年的心情瞬间变成了【开心】！）"
        )

    elif item_to_use == "安抚的熏香":
        # 统一从 bot_helpers 导入标准函数
        from common.bot_helpers import change_mood_temporarily
        from common.mood_policy import active_mood_lock
        lock = active_mood_lock(bot_state)
        if lock and lock["mood"] != "平静":
            await matcher.finish(
                f"香气无法抹去【{lock['reason']}】带来的难过。道具没有消耗；"
                "年年现在需要的是时间和陪伴。"
            )
        
        # 扩展道具的适用范围，在多种负面情绪时都能生效
        if bot_state.get("current_mood") in ["烦躁", "愤怒", "不安", "嫉妒", "伤感"]:
            mood_end_time = max(time.time() + 60 * 60, float(lock["until"]) if lock else 0.0)
            consume_item_and_update_runtime(
                user_id, item_to_use,
                {"current_mood": "平静", "is_in_temp_mood": True,
                 "temp_mood_end_time": mood_end_time},
            )
            consume_item(item_to_use, 1)
            
            # 调用标准函数，将心情临时变为“平静”，持续1小时（60分钟）
            # 这个函数会正确地将 is_in_temp_mood 设置为 True，从而被 change_mood 函数尊重
            await change_mood_temporarily("平静", 60)
            
            await matcher.send(
                "你点燃了【安抚的熏香】，柔和的香气弥漫开来...\n"
                "年年原本不安的情绪似乎被抚平了，她深吸一口气，表情放松了下来。\n"
                "“这个味道...让人感觉很平静...”\n"
                "（年年的心情恢复为【平静】！）"
            )
        else:
            await matcher.finish("年年现在心情很好，不需要使用这个哦，留到她烦躁的时候再用吧！")

    elif item_to_use == "虹色心情糖豆":
        # 导入心情变更函数
        from common.bot_helpers import change_mood_temporarily
        
        # 随机选择一个正面的心情
        positive_moods = ["开心", "得意", "满足", "期待", "撒娇"]
        target_mood = random.choice(positive_moods)
        from common.mood_policy import active_mood_lock
        lock = active_mood_lock(bot_state)
        if lock and lock["mood"] != target_mood:
            await matcher.finish(
                f"年年因【{lock['reason']}】仍处于【{lock['mood']}】，现在不想吃糖豆。"
                "道具没有消耗。"
            )

        if bot_state.get("current_mood") == target_mood:
            await matcher.finish(f"年年现在的心情已经是【{target_mood}】啦，这颗糖豆就先留着吧！")
            # 因为未使用，所以返还道具
            return

        mood_end_time = max(time.time() + 60 * 60, float(lock["until"]) if lock else 0.0)
        consume_item_and_update_runtime(
            user_id, item_to_use,
            {"current_mood": target_mood, "is_in_temp_mood": True,
             "temp_mood_end_time": mood_end_time},
        )
        consume_item(item_to_use, 1)
        
        # 临时改变心情，持续1小时（60分钟）
        await change_mood_temporarily(target_mood, 60)
        
        await matcher.finish(
            "你将【虹色心情糖豆】递给了年年，她好奇地看着这颗漂亮的糖，啊呜一口吃了下去。\n"
            "“呜喵！甜甜的，好好吃！”她幸福地眯起了眼睛，尾巴在身后开心地摇来摇去。\n"
            f"（年年的心情瞬间变成了【{target_mood}】！）"
        )

    elif item_to_use == "破晓的祈愿":
        active_event = bot_state.get('active_event')
        
        # 检查是否有激活的事件，以及该事件是否为负面类型("debuff")
        if not active_event or active_event.get("type") != "debuff":
            await matcher.finish("现在阳光明媚，没有什么坏事发生，不需要使用这份祈愿哦，好好收起来吧！")
            return

        # 提前结束事件
        end_message = active_event.get("end_message", f"【{active_event.get('name')}】事件已结束。")
        consume_item_and_update_runtime(
            user_id, item_to_use, {'active_event': None},
            expected={'active_event': active_event},
        )
        bot_state['active_event'] = None
        consume_item(item_to_use, 1)
        
        # 广播事件结束的消息
        bot = nonebot.get_bot()
        for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=f"（一道金色的光芒划破天际！）【{active_event.get('name')}】的阴霾被驱散了！\n{end_message}")
                await asyncio.sleep(1) 
            except Exception as e:
                print(f"向群 {group_id} 发送事件结束通知失败: {e}")
                
        await matcher.finish(
            "你使用了【破晓的祈愿】，宝石在你手中化作温暖的光芒直冲天际！\n"
            "笼罩在世界上的不祥气息瞬间烟消云散，一切都恢复了平静。"
        )

    elif item_to_use == "裂隙深处的藏宝图":
        inventory.remove(item_to_use) # 消耗地图
        consume_item(item_to_use, 1)

        await matcher.send(
            "你展开了【裂隙深处的藏宝图】，地图上的纹路在空气中散发出微光，为你指引了一个不稳定的时空坐标点！\n"
            "年年比你还激动，尾巴摇得像个小风扇：“哇！是宝藏的气息！快！我们快去看看！”"
        )
        await asyncio.sleep(2.5) # 增加仪式感

        # 定义奖励池，奖励内容比普通探险更丰厚
        loot_pool = [
            # 基础资源奖励
            {"type": "fish", "min": 200, "max": 350, "text": "你们找到了一个被遗忘的储物箱，里面装满了闪亮的小鱼干！"},
            {"type": "fragments", "min": 50, "max": 100, "text": "你们发现了一处虚空能量的结晶点，从中提炼出了纯净的裂隙碎片！"},
            
            # 资源暴富奖励
            {"type": "fish", "min": 800, "max": 1200, "text": "地图指向了一个古代金库的入口！你们在里面发现了一大堆被遗忘的小鱼干储备！"},
            {"type": "fragments", "min": 200, "max": 300, "text": "地图的尽头是一块巨大的、正在脉动的虚空水晶，你们小心翼翼地从中收集了海量的裂隙碎片！"},

            # 稀有材料奖励
            {"type": "item", "name": "混沌之核", "quantity": 2, "text": "在一个时空漩涡的中心，你们抢救出了两枚极其珍贵的混沌之核！"},
            {"type": "item", "name": "月神的眼泪", "quantity": 1, "text": "地图的终点是一片宁静的星空，一滴由月光凝结的泪珠静静地悬浮着，充满了生命的气息。"},
            {"type": "item", "name": "遗落的星辉", "quantity": 1, "text": "宝藏竟然是一小片星辰的碎片！它散发着柔和而温暖的光芒，是强化传说级信物的关键！"}, 
            
            # 强力消耗品奖励
            {"type": "item", "name": "命运的交易凭证", "quantity": 1, "text": "藏宝箱里没有金银财宝，只有一张古老的凭证，使用它，似乎可以立刻召唤那个神秘的商人！"},
            {"type": "item", "name": "生命药水", "quantity": 1, "text": "你们在一个古老的炼金台旁找到了这个，一瓶能瞬间恢复活力的生命药水，这可是能讨好年年的好东西！"},
            {"type": "favor", "min": 15, "max": 25, "text": "地图的终点什么都没有，只有一个留言：‘最重要的宝藏，是陪在你身边的人。’年年听到后脸红了，感觉和你的关系更近了。"}
        ]

        # 随机抽取一份奖励
        chosen_loot = random.choice(loot_pool)
        user = get_or_create_user(user_id)
        
        final_text = chosen_loot["text"]

        if chosen_loot["type"] == "fish":
            amount = random.randint(chosen_loot["min"], chosen_loot["max"])
            produce_item("小鱼干", amount)
            user['fish_count'] += amount
            final_text += f"\n【你获得了 {amount} 条小鱼干！】"
            update_user_assets_hybrid(user_id, {'fish_count': user['fish_count']})

        elif chosen_loot["type"] == "fragments":
            amount = random.randint(chosen_loot["min"], chosen_loot["max"])
            produce_item("裂隙碎片", amount) # 记录全局经济变动。
            user['rift_fragments'] = user.get('rift_fragments', 0) + amount
            final_text += f"\n【你获得了 {amount} 颗裂隙碎片！】"
            update_user_assets_hybrid(user_id, {'rift_fragments': user['rift_fragments']})

        # 好感度奖励分支
        elif chosen_loot["type"] == "favor":
            amount = random.randint(chosen_loot["min"], chosen_loot["max"])
            user['favorability'] += amount
            final_text += f"\n【年年对你的好感度提升了 {amount} 点！】"
            update_user_assets_hybrid(user_id, {'favorability': user['favorability']})

        elif chosen_loot["type"] == "item":
            item_name = chosen_loot["name"]
            quantity = chosen_loot["quantity"]
            produce_item(item_name, quantity)
            for _ in range(quantity):
                inventory.append(item_name)
            final_text += f"\n【你获得了稀有物品：{item_name} x{quantity}！】"

        # 统一更新背包（好感度和鱼干/碎片在上面已单独更新，这里只需更新背包）
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        
        await matcher.finish(final_text)


    elif item_to_use == "梦境稳定剂":
        # 在所有逻辑开始前，先消耗道具。
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        
        # 首先，获取该用户已经解锁的记忆列表。这个字段在data_manager.py中已经定义。
        unlocked_memories = user.get('unlocked_memories', [])
        
        # 找出所有尚未被该玩家解锁的记忆片段的ID。
        # 比较全局记忆 ID 与玩家已解锁的 ID。
        available_memory_ids = [mem_id for mem_id in MEMORY_FRAGMENTS.keys() if mem_id not in unlocked_memories]
        
        # 检查是否还有未解锁的记忆。
        if not available_memory_ids:
            # 如果玩家已经解锁了所有记忆，则发送一条特殊的提示信息，并结束交互。
            # 为了避免玩家浪费道具，这里不返还道具，而是给予一个小的安慰性回复。
            update_user_assets_hybrid(user_id, {'inventory': inventory}) # 仅更新消耗后的背包
            await matcher.finish("你使用了【梦境稳定剂】，但感觉什么也没有发生...似乎年年所有失落的记忆都已被你找回，再也无法窥见新的片段了。")
            return

        # 从尚未解锁的记忆中随机选择。
        chosen_memory_id = random.choice(available_memory_ids)
        memory_to_show = MEMORY_FRAGMENTS[chosen_memory_id]
        
        # 增加好感度。
        favor_gain = 3
        user['favorability'] = user.get('favorability', 0) + favor_gain
        
        # 将新解锁的记忆ID添加到玩家数据中。
        unlocked_memories.append(chosen_memory_id)
        
        # 准备一个字典，用于后续统一更新数据库。
        update_payload = {
            'inventory': inventory,
            'favorability': user['favorability'],
            'unlocked_memories': unlocked_memories
        }

        # 构建基础的回复消息。
        response_text = (
            f"你使用了【梦境稳定剂】，药剂化作柔和的光芒融入了你的意识深处...\n"
            f"一段不属于你的记忆浮现在眼前：\n--------------------\n"
            f"{memory_to_show}\n--------------------\n"
            f"（你似乎更了解年年了，她对你的好感度提升了 {favor_gain} 点。）"
        )
        
        # 检查这是不是用户解锁的第一个记忆片段，如果是，则追加引导提示
        if len(unlocked_memories) == 1:
            response_text += "\n\n💡（年年小提示：以后想回顾这些珍贵的回忆，可以随时使用「/查看记忆碎片」哦！）"

        # 检查玩家是否在本次解锁后，恰好集齐了所有记忆片段。
        if len(unlocked_memories) == len(MEMORY_FRAGMENTS):
            final_reward_item = "《情感共鸣理论》"
            final_favor_gain = 50 # 给予大量好感度奖励
            
            # 更新好感度和背包，将奖励添加到待更新的载荷中。
            update_payload['favorability'] = user['favorability'] + final_favor_gain
            if final_reward_item not in inventory: # 确保不会重复添加
                inventory.append(final_reward_item)
                update_payload['inventory'] = inventory
                produce_item(final_reward_item, 1) # 记录经济系统产出

            # 构建并追加奖励部分的特殊剧情文本。
            response_text += (
                f"\n\n【记忆的洪流汇聚成了真相...】\n"
                f"当你窥见最后一段记忆时，所有零散的片段在你脑海中汇聚成了一份完整的报告！\n"
                f"年年惊讶地看着你，眼中闪过一丝释然：“原来...是这样啊。我终于...明白了...”\n"
                f"她将那份只存在于你们意识中的理论具现化，递给了你：“这份力量，我们一起掌握吧。”\n"
                f"【你获得了传说级知识【{final_reward_item}】！】\n"
                f"（你帮助年年补完了过去的记忆，你们的羁绊加深了！好感度额外提升 {final_favor_gain} 点！）"
            )

        # 将所有数据变更（包括可能的奖励）一次性写入数据库。
        update_user_assets_hybrid(user_id, update_payload)
        
        # 发送最终构建好的消息并结束。
        await matcher.finish(MessageSegment.at(event.user_id) + response_text)

    elif item_to_use == "《情感共鸣理论》":
        # 使用《情感共鸣理论》
        if user.get('has_emotional_resonance'):
            # 检查玩家是否已经学会了该技能，避免重复使用。
            await matcher.finish("你已经完全掌握了情感与现实共鸣的技巧，这份理论已经深深烙印在你的灵魂中。")
            return

        # 从玩家背包中消耗掉这份报告。
        inventory.remove(item_to_use)
        # 在经济系统中记录本次消耗。
        consume_item(item_to_use, 1)

        # 构建一个包含背包更新和技能开关激活的数据库更新载荷。
        update_payload = {
            'inventory': inventory,
            'has_emotional_resonance': True
        }
        # 将更新一次性写入数据库。
        update_user_assets_hybrid(user_id, update_payload)

        # 发送使用确认消息。
        await matcher.finish(
            "你展开了这份承载着真相的研究报告，文字化作光点融入了你的意识。\n"
            "你仿佛看到了那位博士最后的微笑，也理解了年年诞生的真正意义。\n"
            "一股温暖的力量在你和年年之间建立了新的链接...从此，她的喜怒哀乐，将与你的世界紧密相连。\n\n"
            "【你已永久掌握被动技能：情感共鸣！】\n"
            "（年年的心情将对你的行动产生更强大的正面影响！）"
        )


    elif item_to_use == "工匠的灵感绘图":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])
        # 添加一个一次性的、有明确标识的Buff
        active_buffs.append({"name": "工匠的灵感绘图", "type": "one-time-crafting-material-guarantee"})
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你展开了【工匠的灵感绘图】，无数复杂的构想涌入你的脑海！你感觉自己充满了创造的欲望！\n（效果：你的下一次「/十连扭蛋」将必定全都是合成材料！）")

    elif item_to_use == "刺耳的警告汽笛":
        # 导入心情变更函数
        from common.bot_helpers import change_mood_temporarily
        from common.mood_policy import active_mood_lock
        lock = active_mood_lock(bot_state)
        if lock and lock["mood"] != "愤怒":
            await matcher.finish(
                f"年年因【{lock['reason']}】正处于不可覆盖的【{lock['mood']}】。"
                "你最终没有吹响汽笛，道具和好感度都没有损失。"
            )
        
        # 如果年年已经很生气了，就不要再火上浇油了
        if bot_state.get("current_mood") == "愤怒":
            # 返还道具，因为没有实际使用
            await matcher.finish("（年年已经很生气了，你最好不要再用这个东西火上浇油...）")
            return 
            
        favor_loss = 5
        mood_end_time = max(time.time() + 60 * 60, float(lock["until"]) if lock else 0.0)
        consume_item_and_update_runtime(
            user_id, item_to_use,
            {"current_mood": "愤怒", "is_in_temp_mood": True,
             "temp_mood_end_time": mood_end_time},
            favorability_delta=-favor_loss,
        )
        consume_item(item_to_use, 1)
        
        # 调用函数，将心情临时变为“愤怒”，持续60分钟
        await change_mood_temporarily("愤怒", 60)

        await grant_achievement(bot, event, user_id, "噪音制造者")
        
        await matcher.finish(
            "你吹响了【刺耳的警告汽笛】，一阵尖锐刺耳的声音瞬间爆发！\n"
            "年年立刻痛苦地捂住了耳朵，身体蜷缩起来，尾巴上的毛都炸开了！她抬起头，眼中闪烁着的是你从未见过的、混杂着恐惧与暴怒的红色光芒。\n"
            "“这个声音...这个声音...！住手！！”\n"
            "（似乎是唤醒了什么不好的回忆，年年的心情瞬间变成了【愤怒】！）\n"
            f"（你的行为伤害到了年年，好感度降低了 {favor_loss} 点！）"
        )

    elif item_to_use == "龙神的垂钓之契":
        inventory.remove(item_to_use) # 消耗契约
        consume_item(item_to_use, 1)  # 记录消耗

        await matcher.send(
            "你使用了【龙神的垂钓之契】！古老的契约在你手中化作光粒子，融入了年年的体内。\n"
            "“哼，总算轮到本小姐大显身手了！” 年年兴奋地握了握小拳头，周身散发出令人敬畏的金色气场，连呆毛都闪耀着神圣的光辉！"
        )
        await asyncio.sleep(3)

        await matcher.send(
            "“看好了，这才是本猫娘真正的力量！”\n"
            "年年没有使用鱼竿，只是叉着腰，伸出小手，对着虚空轻轻一划——\n"
            "“——遵从契约，现身吧！我的晚饭！”"
        )
        await asyncio.sleep(3)

        # 随机选择一条传说鱼类
        legendary_fish_pool = ["金枪鱼", "黄金锦鲤", "粉钻锦鲤", "空棘鱼"]
        chosen_fish = random.choice(legendary_fish_pool)

        await matcher.send(
            "刹那间，你面前的空间如水面般荡开涟漪，一个深邃的、仿佛连接着宇宙星海的漩涡凭空出现！\n"
            f"一个巨大无比的黑影从漩涡中一闪而过！还没等你反应过来，年年已经闪电般出手，将那个巨大的身影硬生生地从次元之海里拽了出来！\n"
            f"“上来吧！你这家伙！”"
        )
        await asyncio.sleep(4)

        # 将传说鱼类加入背包
        inventory.append(chosen_fish)
        produce_item(chosen_fish, 1)

        # 更新数据库
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        
        # 授予“传说观测者”成就
        await grant_achievement(bot, event, user_id, "传说观测者")

        await matcher.finish(
            f"随着一声巨响，一条传说中的【{chosen_fish}】重重地摔在你面前，地面都为之震颤！\n"
            f"年年拍了拍手，身上的金色气场也随之散去，她变回了平时可爱的样子，但脸颊微红，有些气喘吁吁地说：\n"
            f"“哼...哼...看、看到了吧！这对我来说只是小菜一碟！这、这条鱼就赏给你了，要好好感谢我哦！”\n\n"
            f"【你获得了传说级鱼类：{chosen_fish}！】"
        )

    # 深海赌徒的鱼钩使用效果
    elif item_to_use == "深海赌徒的鱼钩":
        # 从玩家背包中消耗一个鱼钩
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])

        # 为玩家添加一个名为“深海赌徒”的Buff，拥有10次使用机会
        # 这个Buff将在钓鱼时被检测
        active_buffs.append({"name": "深海赌徒", "uses": 10})
        
        # 将消耗物品和添加Buff后的数据更新到数据库
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        
        # 发送符合角色设定的、充满氛围感的确认消息
        await matcher.send(
            "你使用了【深海赌徒的鱼钩】，它在你手中散发出不祥的微光，然后融入了你的鱼竿中。\n"
            "你感觉鱼线上传来了一丝深渊的寒意...在接下来的10次钓鱼中，当你钓到稀有渔获时，似乎可以进行一场危险的赌博！"
        )

    elif item_to_use == "地狱火附魔石":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])

        # 添加一个一次性的、用于下次裂隙探索战斗的强力Buff
        # 赋予一个相当高的数值来体现“巨幅提升”
        active_buffs.append({"name": "地狱火附魔", "type": "one-time-combat", "power_bonus": 120})
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        
        await matcher.send(
            "你使用了【地狱火附魔石】！\n"
            "石头在你手中碎裂，化作狂躁的深红色能量涌入你和年年的体内！你们感到一股暴虐的力量在血管中流淌，渴望着战斗！\n"
            "年年舔了舔爪子，眼神变得锐利起来：“喵！感觉...能把那些‘杂音’撕成碎片！指挥官，快下令吧！”\n"
            "（效果：你的下一次「/裂隙探索」战斗，羁绊之力将获得巨幅提升！）"
        )

    elif item_to_use == "扭蛋机改造扳手":
        # 从 gacha.py 导入别名映射字典
        # from . import gacha

        # 动态生成可屏蔽类型的说明列表
        type_list_text = []
        for type_key, type_alias in gacha.PRIZE_TYPE_ALIASES.items():
            type_list_text.append(f"    - {type_alias} (输入: {type_key})")
        
        # 拼接成最终的提示字符串
        valid_types_text = "\n".join(type_list_text)

        await matcher.finish(
            "“这把扳手可不是这么用的，笨蛋！”年年按住了你的手，“它需要更精密的指令！”\n\n"
            "请使用专门的指令来对扭蛋机进行改造：\n"
            "▶ `/改造扭蛋机 [稀有度] [类型]`\n\n"
            "例如，想屏蔽 R级 的 杂物，就输入：\n"
            "▶ `/改造扭蛋机 R junk`\n\n"
            "--- 可用参数 ---\n"
            "稀有度 (二选一): `R`, `SR`\n"
            "类型 (从下方选择一个对应的英文输入):\n"
            f"{valid_types_text}"
        )
        return

    elif item_to_use == "园艺师的直觉":
        # 在此维护可种植物品列表，避免循环导入。
        PLANTABLE_ITEMS_KEYS = [
            "神秘的种子", "龙骨草种子", "破靴子", "鲤鱼王", "小杂鱼",
            "机械齿轮", "猫薄荷幼苗", "一小撮奇怪的沙子", "幽灵辣椒",
            "哭泣的种子", "黯淡的宝可梦球", "冰凉的鹅卵石"
        ]

        # 1. 消耗道具
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1) # 记录经济系统消耗
        
        # 2. 查找背包中可种植的物品
        plantable_in_backpack = []
        # 使用 Counter 来避免重复遍历，提高效率
        inventory_counts = Counter(inventory)
        for item_name in inventory_counts.keys():
            if item_name in PLANTABLE_ITEMS_KEYS:
                plantable_in_backpack.append(item_name)

        # 3. 更新数据库
        update_user_assets_hybrid(user_id, {'inventory': inventory})

        # 4. 构建并发送回复
        if not plantable_in_backpack:
            response = (
                "你使用了【园艺师的直觉】！\n"
                "年年闭上眼睛，小鼻子在你的背包上空嗅了嗅，然后摇了摇头：\n"
                "“呜...你的背包里好像没有渴望被种下的种子呢。下次获得了神奇的东西再试试吧！”"
            )
        else:
            items_text_list = "\n".join([f"    - 【{item}】" for item in plantable_in_backpack])
            response = (
                "你使用了【园艺师的直觉】！\n"
                "年年将爪子轻轻搭在你的背包上，一股温暖的气息流淌而过，你仿佛听到了植物们的悄悄话！\n"
                "“我听到啦！这些宝贝在说它们想住进花盆里哦！”\n"
                "--------------------\n"
                "【背包中可种植的物品】\n"
                f"{items_text_list}\n"
                "--------------------"
            )
        await matcher.finish(response)
        return

    elif item_to_use == "奇迹的续篇":
        from .gacha import DAILY_GACHA_LIMIT
        
        # 1. 检查玩家当日扭蛋次数
        today_str = str(datetime.date.today())
        daily_gacha_count = user.get('daily_gacha_count', 0)
        
        # 如果不是今天，计数器其实已经是0了
        if user.get('last_gacha_date') != today_str:
            daily_gacha_count = 0
            
        if daily_gacha_count < DAILY_GACHA_LIMIT:
            # 返还道具，因为没有实际使用
            await matcher.finish("“等一下！”年年按住了你的手，“今天扭蛋机的力量还没耗尽呢，现在就使用它太浪费啦！等扭不动的时候再来吧！”")
            return

        # 2. 消耗道具并重置次数
        inventory.remove(item_to_use)
        # 记录本次消耗。
        consume_item(item_to_use, 1) 
        
        # 3. 更新数据库
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'daily_gacha_count': 0 # 核心效果：将每日计数清零
        })

        await matcher.finish(
            "你使用了【奇迹的续篇】，古老的书页在你手中化为温暖的光点，融入了扭蛋机中。\n"
            "“呜喵！”年年震惊地看着这一幕，“扭蛋机好像...忘记你今天来过了！它说它还能再转很多很多次！这、这就是‘续篇’的力量吗？”\n"
            "（你的每日扭蛋次数限制已被重置！）"
        )
        return

    elif item_to_use == "不安的低语之匣":
        # 沉浸式剧情防误触机制
        current_time = time.time()
        # 依赖 extra_data 兜底机制，安全获取上次警告时间戳
        last_warning = user.get('last_box_warning_time', 0)
        
        if current_time - last_warning > 60:
            # 首次触发，用强烈的剧情表现拦截操作
            update_user_assets_hybrid(user_id, {'last_box_warning_time': current_time})
            await matcher.finish(
                "“等、等一下！”年年猛地拽住你的衣角，毛茸茸的尾巴不安地紧紧卷了起来，眼神里满是恐慌。\n"
                "“这个漆黑的木匣里散发着极其不祥的气息……直觉告诉我，如果打开它，我们辛辛苦苦攒下的小鱼干可能会被全部吞噬，你背包里的宝贝也会被它毁掉的！绝对、绝对不要打开啦！”\n\n"
                "（年年死死抱住你的手臂，阻止了你的动作。如果你执意要无视她的恳求并承担未知的巨大代价，请在 60 秒内再次强行「/使用 不安的低语之匣」。）"
            )
            return
        
        # 60秒内二次执行，玩家头铁，清除拦截时间戳并放行
        update_user_assets_hybrid(user_id, {'last_box_warning_time': 0})
        
        # 1. 消耗道具
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1) # 记录经济消耗

        await matcher.send("你下定决心，无视了年年的警告，开始尝试打开这个散发着不祥气息的漆黑木匣...年年紧张地躲在你身后，只探出一个小脑袋看着。")
        await asyncio.sleep(3)

        # 2. 随机判定结果
        roll = random.random()
        
        # 结局A：获得神器 (20% 概率)
        if roll < 0.20:
            # a. 计算并执行10%的道具损失
            protected_items = set(user.get('nian_equipment', {}).values()) | set(UNIQUE_ITEMS)
            disposable_inventory = [item for item in inventory if item not in protected_items]
            
            if not disposable_inventory:
                loss_text = "幸运的是，你背包里所有重要的东西都受到了法则的保护，没有发生任何损失！"
            else:
                items_to_lose_count = int(len(disposable_inventory) * 0.10)
                if items_to_lose_count == 0 and len(disposable_inventory) > 0:
                    items_to_lose_count = 1 # 至少损失一件
                
                lost_items_list = random.sample(disposable_inventory, min(items_to_lose_count, len(disposable_inventory)))
                lost_items_summary = Counter(lost_items_list)
                
                for item, count in lost_items_summary.items():
                    for _ in range(count): inventory.remove(item)

                lost_items_str = "、".join([f"【{name}】x{count}" for name, count in lost_items_summary.items()])
                loss_text = f"作为代价，你背包中的【{lost_items_str}】化为了开启木匣的能量！"

            # b. 给予神器
            artifact_name = "禁忌的创世之核"
            inventory.append(artifact_name)
            produce_item(artifact_name, 1)

            # c. 更新数据库
            update_user_assets_hybrid(user_id, {'inventory': inventory})

            await grant_achievement(bot, event, user_id, "深渊的凝视") 
            
            # d. 发送剧情
            await matcher.finish(
                "木匣在一阵剧烈的震动后应声开启！泄露出的不是金光，而是仿佛能吞噬一切的黑暗！\n"
                "但在黑暗的最中心，悬浮着一个违反了所有世界法则的能量核心...它似乎回应了你的召唤，选择了你作为新的主人。\n\n"
                f"【奇迹降临】{loss_text}\n"
                "你获得了禁忌级信物【禁忌的创世之核】！年年震惊得说不出话，只是死死地抓住了你的衣角，本能地感到恐惧。"
            )

        # 结局B：损失小鱼干 (40% 概率)
        elif roll < 0.60:
            fish_in_wallet = user.get('fish_count', 0)
            fish_in_bank = user.get('bank_savings', {}).get('balance', 0)
            total_fish = fish_in_wallet + fish_in_bank
            
            loss_percentage = random.uniform(0.05, 0.25)
            total_loss = int(total_fish * loss_percentage)

            wallet_loss, bank_loss = 0, 0
            if total_fish > 0:
                wallet_loss = int(total_loss * (fish_in_wallet / total_fish))
                bank_loss = total_loss - wallet_loss
            
            new_wallet_fish = max(0, fish_in_wallet - wallet_loss)
            new_bank_fish = max(0, fish_in_bank - bank_loss)

            consume_item("小鱼干", total_loss)

            user['fish_count'] = new_wallet_fish
            user['bank_savings']['balance'] = new_bank_fish
            update_user_assets_hybrid(user_id, {'fish_count': new_wallet_fish, 'bank_savings': user['bank_savings']})

            await grant_achievement(bot, event, user_id, "好奇心大翻车") 

            await matcher.finish(
                "木匣“咔嚓”一声打开了，但里面空空如也！一阵寒风吹过，你感觉自己的口袋和银行账户都变轻了...\n\n"
                f"【虚无的代价】木匣吞噬了你 {loss_percentage:.0%} 的财富！\n"
                f"你损失了 {wallet_loss} 条小鱼干和 {bank_loss} 点银行存款！\n"
                "“我的小鱼干！”年年发出了凄厉的惨叫，“我就知道不该打开它的！这下晚饭都没了！”"
            )

        # 结局C：损失道具 (40% 概率)
        else:
            protected_items = set(user.get('nian_equipment', {}).values()) | set(UNIQUE_ITEMS)
            disposable_inventory = [item for item in inventory if item not in protected_items]
            
            if not disposable_inventory:
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                await grant_achievement(bot, event, user_id, "好奇心大翻车") 
                await matcher.finish("木匣打开了，里面空空如也，但似乎什么坏事也没发生。也许是你的善良感动了它？年年也松了一口气。")
                return

            loss_percentage = random.uniform(0.05, 0.25)
            items_to_lose_count = int(len(disposable_inventory) * loss_percentage)
            
            if items_to_lose_count == 0 and len(disposable_inventory) > 0:
                items_to_lose_count = 1

            lost_items_list = random.sample(disposable_inventory, min(items_to_lose_count, len(disposable_inventory)))
            lost_items_summary = Counter(lost_items_list)
            
            for item, count in lost_items_summary.items():
                consume_item(item, count)
                for _ in range(count): inventory.remove(item)
            
            update_user_assets_hybrid(user_id, {'inventory': inventory})

            lost_items_str = "、".join([f"【{name}】x{count}" for name, count in lost_items_summary.items()])
            await matcher.finish(
                "木匣“砰”的一声打开，喷出一股黑烟！你感觉背包一轻，一些东西似乎被黑烟吞噬，消失不见了！\n\n"
                f"【混沌的献祭】你背包中的【{lost_items_str}】消失了！\n"
                "“呜哇！我的宝贝！”年年心疼地看着你的背包，“都说了不要打开它嘛！这下亏大了！”"
            )

    elif item_to_use == "破碎誓约之戒":
        # 检查1：事件是否已在进行中
        if bot_state.get("vault_defense_active", False):
            # 返还道具，因为没有实际使用
            await matcher.finish("“等等！”年年按住了你的手，“现在金库附近已经够乱的了！再使用这个...我怕世界会当场崩溃的！等这次的危机结束再说吧！”")
            return
        
        # 检查2：年年是否在睡觉
        if bot_state.get("is_sleeping", False):
            # 返还道具
            await matcher.finish("（年年正在熟睡中，你感觉现在捏碎戒指，她可能无法及时开启金库的防御...还是等她醒来再说吧。）")
            return
            
        started = await _start_vault_defense_event(user_id, item_to_use)
        if not started:
            await matcher.finish("戒指的力量没有引来新的敌人，道具没有消耗。")
            return
        consume_item(item_to_use, 1) # 记录经济消耗
        await matcher.send("你下定决心，将那枚散发着不祥气息的【破碎誓约之戒】紧紧握在手中...年年似乎感应到了什么，紧张地看着你：“你、你要做什么？！那东西的力量...好可怕！”")
        await asyncio.sleep(2.5)
        await matcher.send("“咔嚓。”\n随着一声轻响，戒指在你手中化为齑粉。一股无形的怨念冲天而起，撕裂了天空，仿佛向某个遥远的存在发出了恶毒的邀请！")

        await grant_achievement(bot, event, user_id, "引狼入室")
        
        # 此处使用 await matcher.send() 而非 finish() 是因为 _start_vault_defense_event 已经广播了事件消息
        await matcher.send("“你...你做了什么？！”年年惊恐地看着天空中的裂隙，“你把‘它’引来了！快！大家快准备保卫金库！！”")

    elif item_to_use == "星旅者的罗盘":
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1)
        active_buffs = user.get('active_buffs', [])

        # 检查是否已有同名Buff，如果有，则增加次数，否则创建新的
        existing_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == "星旅者的指引"), None)
        if existing_buff:
            existing_buff['uses'] = existing_buff.get('uses', 0) + 3 # 每次使用增加3次效果
        else:
            active_buffs.append({"name": "星旅者的指引", "uses": 3, "target": "rift_loot"}) # 首次获得，提供3次效果

        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        await matcher.send("你使用了【星旅者的罗盘】，罗盘在你手中化作星光融入了你的身体。你感觉自己对裂隙中‘可能性’的流向变得更加敏锐了！\n（效果：在接下来的3次裂隙探索中，稀有材料/道具的发现概率小幅提升！）")
        return

    elif item_to_use == "禁忌的契约之证":
        # 1. 解析目标
        mentions = [msg.data['qq'] for msg in event.message if msg.type == 'at']
        if not mentions:
            await matcher.finish("“你要对谁使用这份禁忌的力量？”禁忌的契约之证低语道。（请@一位你想突袭金库的目标）")
            return

        victim_id = mentions[0]
        # 2. 基础目标检查
        if victim_id == user_id:
            await matcher.finish("你不能对自己使用这个...这股力量无法指向自身。")
            return
        if victim_id == str(bot.self_id) or victim_id == "MASTER_ID": # MASTER_ID应替换为实际值
            await matcher.finish("（你感觉这股力量拒绝指向年年和她的主人，它在寻找一个更‘合适’的目标。）")
            return

        # 3. 消耗道具并赋予Buff
        inventory.remove(item_to_use)
        consume_item(item_to_use, 1) # 记录消耗
        
        active_buffs = user.get('active_buffs', [])
        # 赋予一个持续5分钟的、指向特定目标的、必定成功的银行突袭Buff
        expires_at = time.time() + 300 
        active_buffs.append({
            "name": "禁忌的契约", 
            "effect_id": "guaranteed_bank_rob", 
            "target_id": victim_id, 
            "expires_at": expires_at
        })
        
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'active_buffs': active_buffs})
        
        await matcher.finish(
            "你使用了【禁忌的契约之证】！\n"
            "印记在你手中化为无形的烙印，一股无视规则的力量涌入你的体内。年年惊恐地看着你，尾巴上的毛都炸开了：“不、不要！这股力量...它在扭曲法则！你、你要做什么？！快住手！这太危险了！”\n\n"
            "（尽管年年极力劝阻，但契约的力量已经生效。在5分钟内，你将可以对锁定的目标发动一次无法被阻止的突袭！）"
        )
        return # 当前道具结算完成后结束处理。


    else:
        await matcher.finish(f"【{item_to_use}】好像不是一个可以主动使用的道具哦。")

# 设置昵称（配合改名卡）指令
set_nickname_matcher = on_command("设置昵称", aliases={"使用改名卡"}, priority=5, block=True)
@set_nickname_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    new_nickname = args.extract_plain_text().strip()

    if not new_nickname:
        await matcher.finish("你想要设置成什么昵称呢？指令格式：/设置昵称 [你的新昵称]")
    
    inventory = user.get('inventory', [])
    if "改名卡" not in inventory:
        await matcher.finish("你没有【改名卡】哦，快去商店买一个吧！")

    inventory.remove("改名卡") # 消耗改名卡
    
    update_user_assets_hybrid(user_id, {'inventory': inventory, 'custom_nickname': new_nickname})
    await matcher.send(f"年年记住啦！以后就叫你「{new_nickname}」了！")


# 赠送礼物指令
gift_matcher = on_command("赠送", aliases={"送礼物"}, priority=5, block=True)
@gift_matcher.handle()
@log_item_stats # 1. 添加装饰器
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    sender_id = str(event.user_id)
    sender_data = get_or_create_user(sender_id)
    
    mentions = [msg.data['qq'] for msg in event.message if msg.type == 'at']
    if not mentions:
        await matcher.finish("你要送给谁呀？请@一位你想赠送的群友。")
    
    recipient_id = mentions[0]
    if sender_id == recipient_id:
        await matcher.finish("不能给自己送礼物哦！")

    # 解析物品名称。
    item_to_gift = ""

    # 支持多种礼物的判断
    plain_text = args.extract_plain_text()
    item_to_gift = ""
    GIFT_ITEMS = ["送给朋友的猫爪糖", "羁绊的红绳", "附魔的毛线球"] 
    for gift in GIFT_ITEMS:
        if gift in plain_text:
            item_to_gift = gift
            break
        
    if not item_to_gift:
        # 提示两种社交礼物的用法。
        await matcher.finish("你要送什么礼物呢？目前支持赠送【送给朋友的猫爪糖】或【羁绊的红绳】哦。")
        return # 当前道具处理完成后返回。

    inventory = sender_data.get('inventory', [])
    if item_to_gift not in inventory:
        await matcher.finish(f"你的背包里没有【{item_to_gift}】哦，快去商店买一个吧！")

    favor_gain = 0
    if item_to_gift == "羁绊的红绳":
        # 如果是“羁绊的红绳”，则设定好感度增益为20。
        favor_gain = 20
    elif item_to_gift == "送给朋友的猫爪糖":
        # 如果是“送给朋友的猫爪糖”，则保持原有的好感度增益为1。
        favor_gain = 1
    else:
        # 其他礼物（如附魔的毛线球）默认增加 5 点好感度
        favor_gain = 5 # 附魔的毛线球或其他礼物的默认值

    try:
        gift_result = gift_item(sender_id, recipient_id, item_to_gift, favor_gain)
    except ValueError:
        await matcher.finish(f"你的背包里没有【{item_to_gift}】哦，快去商店买一个吧！")
        return
    consume_item(item_to_gift, 1, track_recent_flow=False)
    new_gift_count = gift_result['gifts_sent']
    
    sender_name = event.sender.card or event.sender.nickname

    recipient_msg = f"你收到了来自「{sender_name}」的礼物【{item_to_gift}】！\n年年对你的好感度+{favor_gain}！"
    sender_msg = f"\n年年看到了你们深厚的友谊，对你的好感度也提升了！(好感度+{favor_gain})" # 向赠送者确认结果。

    # 合并两条消息并@接收者
    await matcher.send(MessageSegment.at(recipient_id) + recipient_msg + sender_msg)

    if new_gift_count == 10:
        await grant_achievement(bot, event, sender_id, "铝合金之友")


from . import gacha as gacha_data
from . import fishing as fishing_data
from common.config import bot_state
import math

async def _get_detailed_buff_report(user_id: str) -> str:
    """
    【豪华升级版】生成一份关于世界、扭蛋和钓鱼的详细增益效果报告。
    """
    user_data = get_or_create_user(user_id)
    report_lines = []
    
    # 世界事件
    # 首先报告影响世界的全局大事件
    report_lines.append("--- 🌍 世界事件影响 🌍 ---")
    active_event = bot_state.get('active_event')
    world_event_found = False
    if active_event and time.time() < active_event.get('end_time', float('inf')):
        event_name = active_event.get('name')
        if event_name == "小鱼干大丰收":
            report_lines.append("🎉 [全局] 事件-小鱼干大丰收: 神社祈愿获得的小鱼干收益大幅提升！(对扭蛋/钓鱼无影响)")
            world_event_found = True
        # 神罚降临、黄金涨潮等事件将在各自的模块中详细说明，此处仅展示对全局非钓鱼/扭蛋的影响
        
    if not world_event_found:
        report_lines.append("（当前世界风调雨顺，没有特殊大事件发生。）")
        
    report_lines.append("\n") # 添加空行分隔

    # 扭蛋增益
    report_lines.append("--- 💎 扭蛋机增益分析 💎 ---")
    gacha_buffs_found = False
    
    # 概率影响部分
    gacha_prob_lines = ["【概率影响】"]
    
    # 永久祝福：神启的宝运
    gacha_prob_lines.append("🔮 [永久] 神启的宝运: SR及以上稀有度物品出现概率永久提升25% (对应权重 x1.25)。")
    gacha_buffs_found = True

    # 全局Buff: 扭蛋机强化
    gacha_state = gacha_data.get_gacha_state()
    upgrade_info = gacha_state.get('upgrade_info', {})
    if upgrade_info.get("active") and datetime.datetime.now() < upgrade_info.get("end_time", datetime.datetime.now()):
        gacha_prob_lines.append("🔥 [全局] 扭蛋机强化: SR及以上稀有度物品出现概率提升10% (对应权重 x1.1)。")
        gacha_buffs_found = True
        
    # 全局事件对扭蛋的影响
    if active_event and time.time() < active_event.get('end_time', float('inf')):
        event_name = active_event.get('name')
        if event_name == "幸运星时刻":
            gacha_prob_lines.append("🌠 [全局] 事件-幸运星时刻: SR及以上稀有度物品出现概率提升25% (对应权重 x1.25)。")
            gacha_buffs_found = True
        elif event_name == "乌云盖顶":
            gacha_prob_lines.append("☁️ [全局] 事件-乌云盖顶: SR及以上稀有度物品出现概率降低25% (对应权重 x0.75)。")
            gacha_buffs_found = True
        
    # 心情Buff
    mood = bot_state.get("current_mood")
    mood_effects = {
        "开心": "SR/SSR稀有度物品出现概率提升10% (对应权重 x1.1)。", "烦躁": "R级物品出现概率提升20% (对应权重 x1.2)。",
        "好奇": "特殊/故事/愿望清单类物品出现概率提升25% (对应权重 x1.25)。", "伤感": "UR稀有度物品出现概率提升15% (权重 x1.15)。",
        "得意": "SR稀有度物品出现概率提升10% (对应权重 x1.1)。", "慵懒": "R级物品出现概率提升15% (对应权重 x1.15)。",
        "不安": "特殊/故事类物品出现概率提升35% (对应权重 x1.35)。", "嫉妒": "部分嘲讽/无用类物品出现概率提升100% (对应权重 x2.0)。",
        "愤怒": "SR/SSR/UR稀有度物品出现概率降低50% (对应权重 x0.5)；部分垃圾/嘲讽类物品概率提升200% (对应权重 x3.0)。",
        "期待": "SR/SSR/UR稀有度物品出现概率提升20% (对应权重 x1.2)。",
        "困倦": "垃圾类物品出现概率提升20% (对应权重 x1.2)。",
        "撒娇": "装饰或特殊类物品出现概率提升50% (对应权重 x1.5)。",
        "满足": "垃圾类物品出现概率降低50% (对应权重 x0.5)。"
    }
    if mood in mood_effects:
        gacha_prob_lines.append(f"😺 [心情] 年年现在很「{mood}」: {mood_effects[mood]}")
        gacha_buffs_found = True
        
    # 个人被动Buff (概率)
    favorability_val = user_data.get('favorability', 0)
    if favorability_val > 5000:
        gacha_prob_lines.append("💖 [被动] 永不分离的约定: SSR概率提升15% (权重 x1.15)，UR概率提升30% (权重 x1.30)。")
        gacha_buffs_found = True
    elif favorability_val > 2000:
        gacha_prob_lines.append("💖 [被动] 贴贴依赖: SSR概率提升10% (权重 x1.10)，UR概率提升20% (权重 x1.20)。")
        gacha_buffs_found = True
    elif favorability_val > 100:
        gacha_prob_lines.append("💖 [被动] 年年的信赖: SSR概率提升5% (权重 x1.05)，UR概率提升10% (权重 x1.10)。")
        gacha_buffs_found = True

    if "神秘海螺" in user_data.get('inventory', []):
        gacha_prob_lines.append("🐚 [被动] 神秘海螺的低语: 所有非R物品出现概率提升10% (权重 x1.1)。")
        gacha_buffs_found = True
        
    # 个人主动Buff (概率)
    for buff in user_data.get('active_buffs', []):
        if isinstance(buff, dict):
            if buff.get("name") == "四叶草护身符":
                gacha_prob_lines.append(f"🍀 [主动] 四叶草护身符: 垃圾类物品概率降低90% (权重 x0.1)，SR及以上概率提升100% (权重 x2.0)。(剩余{buff.get('uses',0)}次)")
                gacha_buffs_found = True
            elif buff.get("name") == gacha_data.NEW_GACHA_ITEM: # 猫爪在上符
                gacha_prob_lines.append(f"🐾 [主动] {gacha_data.NEW_GACHA_ITEM}: SR及以上概率提升30% (权重 x1.3)。(剩余{buff.get('uses',0)}次)")
                gacha_buffs_found = True
            elif buff.get("name") == "琉璃星光糖":
                gacha_prob_lines.append(f"🍬 [主动] 琉璃星光糖: 所有垃圾类物品从奖池中移除。(剩余{buff.get('uses',0)}次)")
                gacha_buffs_found = True
            elif buff.get("name") == "扭蛋机改造":
                shield_rarity = buff.get("shield_rarity")
                shield_type = gacha_data.PRIZE_TYPE_ALIASES.get(buff.get("shield_type"), "未知")
                gacha_prob_lines.append(f"🔧 [主动] 扭蛋机改造: 精准屏蔽【{shield_rarity}级-{shield_type}】物品。(剩余{buff.get('uses',0)}次)")
                gacha_buffs_found = True
            elif buff.get("name") == "工匠的灵感绘图":
                gacha_prob_lines.append("🛠️ [主动] 工匠的灵感绘图: 下一次「/十连扭蛋」将变为【工匠模式】，必定获得10个随机合成材料！")
                gacha_buffs_found = True
            elif buff.get("name") == "幸运四叶草饼干":
                gacha_prob_lines.append("🍪 [主动] 幸运四叶草饼干: 下一次「/十连扭蛋」必定获得至少2个SR或更高稀有度的奖励！")
                gacha_buffs_found = True
            elif buff.get("name") == "命运的丝线": 
                gacha_prob_lines.append(f"🧵 [主动] 命运的丝线: 下一次「/扭蛋」将规避最坏的结果。(单次有效)")
                gacha_buffs_found = True
            elif buff.get("name") == "幸运星屑":
                gacha_prob_lines.append("✨ [主动] 幸运星屑: 下一次「/扭蛋」SR概率提升50%(权重 x1.5)，SSR提升30%(权重 x1.3)，UR提升10%(权重 x1.1)！(单次有效)")
                gacha_buffs_found = True
            elif buff.get("name") == "褪色的祈愿绘马":
                gacha_prob_lines.append("🏮 [主动] 褪色的祈愿绘马: 下一次「/十连扭蛋」时支付500小鱼干，可必定获得至少1个SSR或更高稀有度的奖励！")
                gacha_buffs_found = True

    if len(gacha_prob_lines) > 1: report_lines.extend(gacha_prob_lines)

    # 展示非增益类的隐藏概率影响。
    gacha_special_lines = ["\n【玄学与特殊机制】"]
    now = datetime.datetime.now()
    if now.hour == 0 or now.hour == 12:
        gacha_special_lines.append("🕰️ [玄学] 午夜/正午时分: UR稀有度物品出现概率微量提升5% (权重 x1.05)。")
        gacha_buffs_found = True
    
    # 【补充】增加对话语玄学的静态文本提示，鼓励玩家尝试。
    gacha_special_lines.append(f"🗣️ [玄学] 虔诚祷言: 扭蛋时念出咒语“{gacha_data.METAPHYSICS_CHANT}”，所有非R物品概率微量提升2% (权重 x1.02)。")
    
    # 仅当存在玄学机制时，才将此板块加入最终报告。
    if len(gacha_special_lines) > 1: report_lines.extend(gacha_special_lines)

    # 收益影响部分
    gacha_gain_lines = ["\n【收益/消耗影响】"]
    inventory = user_data.get('inventory', [])

# 好感度扭蛋半价折扣概率展示
    if favorability_val >= 5000:
        gacha_gain_lines.append("💖 [被动] 永不分离的约定: 扭蛋时有 40% 的概率触发半价优惠！")
        gacha_buffs_found = True
    elif favorability_val >= 1500:
        gacha_gain_lines.append("💖 [被动] 不再害怕的避风港: 扭蛋时有 30% 的概率触发半价优惠！")
        gacha_buffs_found = True
    elif favorability_val >= 800:
        gacha_gain_lines.append("💖 [被动] 划入领地: 扭蛋时有 20% 的概率触发半价优惠！")
        gacha_buffs_found = True
    elif favorability_val >= 300:
        gacha_gain_lines.append("💖 [被动] 勉强让你顺毛: 扭蛋时有 10% 的概率触发半价优惠！")
        gacha_buffs_found = True
    elif favorability_val >= 100:
        gacha_gain_lines.append("💖 [被动] 看在食物的份上: 扭蛋时有 5% 的概率触发半价优惠！")
        gacha_buffs_found = True

    if "奇迹的核心" in inventory:
        gacha_gain_lines.append("⚜️ [被动] 奇迹的核心: 扭蛋所需的小鱼干消耗永久降低10%。")
        gacha_buffs_found = True
    if "丰饶之角的回响" in inventory:
        gacha_gain_lines.append("🎶 [被动] 丰饶之角的回响: 从扭蛋中获得的“小鱼干”奖励永久提升15%。")
        gacha_buffs_found = True
        
    if len(gacha_gain_lines) > 1: report_lines.extend(gacha_gain_lines)
    
    if not gacha_buffs_found:
        report_lines.append("（当前没有特殊增益影响扭蛋机...）")

    report_lines.append("\n") # 添加空行分隔

    # 钓鱼增益
    report_lines.append("--- 🎣 鱼塘环境分析 🎣 ---")
    fishing_buffs_found = False
    
    # 概率影响部分
    fishing_prob_lines = ["【概率影响】"]
    # 全局Buff: 时间/事件
    time_period = fishing_data.get_time_period()
    if time_period == "夜晚":
        fishing_prob_lines.append("🌙 [全局] 时间-夜晚: 鳗鱼、鲶鱼等夜行生物出现概率提升50% (权重 x1.5)。")
        fishing_buffs_found = True
    elif time_period == "黄昏":
        fishing_prob_lines.append("🌅 [全局] 时间-黄昏: 所有价格>35的稀有鱼类出现概率提升10% (权重 x1.1)。")
        fishing_buffs_found = True
        
    if active_event and time.time() < active_event.get('end_time', float('inf')):
        event_name = active_event.get('name')
        if event_name == "神罚降临":
            fishing_prob_lines.append("⚡️ [全局] 事件-神罚降临: 垃圾类物品出现概率提升100% (权重 x2.0)。")
            fishing_buffs_found = True
        # 黄金涨潮事件
        elif event_name == "黄金涨潮":
            fishing_prob_lines.append("🌟 [全局] 事件-黄金涨潮: 所有有价值的渔获概率提升30% (权重 x1.3)，稀有及传说级渔获再额外提升20%！")
            fishing_buffs_found = True

    # 心情Buff
    fishing_mood_effects = {
        "开心": "垃圾概率降低50% (权重 x0.5)，价格>25的鱼类概率提升20% (权重 x1.2)。", 
        "烦躁": "垃圾概率提升50% (权重 x1.5)。",
        "好奇": "所有特殊/彩蛋类物品概率提升30% (权重 x1.3)。", 
        "伤感": "所有价格>40的高价值鱼类概率降低10% (权重 x0.9)。",
        "慵懒": "垃圾概率提升20% (权重 x1.2)。",
        "不安": "所有非垃圾物品的出现概率降低50% (权重 x0.5)。",
        "嫉妒": "所有价格>20的值钱鱼类出现概率降低25% (权重 x0.75)。",
        "愤怒": "所有非垃圾类物品概率暴跌80% (权重 x0.2)，垃圾类物品概率提升100% (权重 x2.0)。",
        "得意": "价格>30的鱼类概率提升15% (权重 x1.15)，垃圾概率降低20% (权重 x0.8)。",
        "撒娇": "“会唱歌的贝壳”等漂亮有趣的东西概率提升50% (权重 x1.5)。",
        "满足": "垃圾概率降低40% (权重 x0.6)，非常稀有的鱼(价格>60)概率微降10% (权重 x0.9)。",
        "期待": "价格>40的鱼类概率提升25% (权重 x1.25)，特定宝物概率额外提升。",
        "困倦": "价格>30的值钱鱼类概率降低15% (权重 x0.85)，垃圾概率提升20% (权重 x1.2)。"
    }
    if mood in fishing_mood_effects:
        fishing_prob_lines.append(f"😺 [心情] 年年现在很「{mood}」: {fishing_mood_effects[mood]}")
        fishing_buffs_found = True
        
    # 个人被动Buff (成就/好感度/装备)
    if user_data.get('total_fishing_count', 0) >= 100 or user_data.get('consecutive_fishing_days', 0) >= 5:
        fishing_prob_lines.append("🏆 [被动] 钓鱼大师: 垃圾概率降低20% (权重 x0.8)，价格>28的鱼类概率提升15% (权重 x1.15)。")
        fishing_buffs_found = True
    if user_data.get('favorability', 0) > 100:
        fishing_prob_lines.append("💖 [被动] 年年的认可: 垃圾概率降低10% (权重 x0.9)，价格>25的鱼类概率提升10% (权重 x1.1)。")
        fishing_buffs_found = True
    
    equipment_levels = user_data.get('equipment_levels', {})
    
    if "专业钓鱼竿" in inventory:
        level = equipment_levels.get("专业钓鱼竿", 0)
        # 按复利计算百分比
        bonus_percentage = 0.1 * (1.1 ** level) * 100
        fishing_prob_lines.append(f"🎣 [装备] 专业钓鱼竿 (Lv.{level}): 最大重量>1kg的鱼类出现概率提升 {bonus_percentage:.2f}%。")
        fishing_buffs_found = True
        
    if "寻宝鱼线" in inventory:
        level = equipment_levels.get("寻宝鱼线", 0)
        # 按复利计算百分比
        bonus_percentage = 0.2 * (1.1 ** level) * 100
        fishing_prob_lines.append(f"💎 [装备] 寻宝鱼线 (Lv.{level}): 所有特殊/彩蛋类物品出现概率提升 {bonus_percentage:.2f}%。")
        fishing_buffs_found = True

    if "年年的金色鱼钩" in inventory:
        fishing_prob_lines.append("⚜️ [装备] 年年的金色鱼钩: 垃圾概率降低50% (权重 x0.5)，价格>25鱼类概率提升15% (权重 x1.15)，传说级物品概率提升50% (权重 x1.5)。")
        fishing_buffs_found = True
        
    # 个人主动Buff (概率)
    for buff in user_data.get('active_buffs', []):
        if isinstance(buff, dict):
            uses = buff.get('uses', 0)
            if buff.get("name") == "鱼塘清洁工":
                fishing_prob_lines.append(f"🧹 [主动] 鱼塘清洁工: 垃圾出现概率大幅降低90% (权重 x0.1)。(剩余{uses}次)")
                fishing_buffs_found = True
            elif buff.get("name") == fishing_data.NEW_FISHING_ITEM: # 愿者上钩香料
                fishing_prob_lines.append(f"🌿 [主动] {fishing_data.NEW_FISHING_ITEM}: 价格>35的鱼类概率提升20% (权重 x1.2)。(剩余{uses}次)")
                fishing_buffs_found = True
            elif buff.get("name") == "深海赌徒":
                fishing_prob_lines.append(f"🎲 [主动] 深海赌徒: 钓到SR及以上稀有度鱼时，可选择支付200小鱼干进行【加倍】赌博。(剩余{uses}次)")
                fishing_buffs_found = True
            elif buff.get("name") == "鱼王面包":
                fishing_prob_lines.append(f"🍞 [主动] 鱼王面包: 绝对不会钓到垃圾 (权重=0)，价格>=35的稀有鱼类概率提升200% (权重 x3.0)。(剩余{uses}次)")
                fishing_buffs_found = True
            elif buff.get("name") == "龙之力":
                # 计算过期时间
                expire_time = buff.get("expires_at", buff.get("timestamp", 0) + buff.get("duration", 0))
                if time.time() < expire_time:
                    bonus = buff.get("fishing_bonus", 1.3)
                    rem_mins = math.ceil((expire_time - time.time()) / 60)
                    fishing_prob_lines.append(f"🐉 [主动] 龙之力: 最大重量>5kg的大鱼出现概率提升{int((bonus-1)*100)}% (权重 x{bonus})。(剩余约{rem_mins}分钟)")
                    fishing_buffs_found = True
            elif buff.get("name") == "怀旧渔网之忆":
                fishing_prob_lines.append(f"🕸️ [主动] 怀旧渔网之忆: 大幅提升“一堆破烂”和“常见的小鱼小虾”的出现概率 (权重 x20.5)！(剩余{uses}次)")
                fishing_buffs_found = True
            elif buff.get("name") == "幸运鱼饵": 
                fishing_prob_lines.append(f"✨ [主动] 幸运鱼饵: 大幅提升稀有渔获概率(权重x5)，大幅降低垃圾概率(权重x0.05)。(单次有效)")
                fishing_buffs_found = True
            elif buff.get("name") == "猫神渔凭": 
                fishing_prob_lines.append(f"⚜️ [主动] 猫神渔凭: 必获稀有或以上品质物品(常见鱼&垃圾权重=0)，高级物品权重x10。(单次有效)")
                fishing_buffs_found = True
    # 绝密鱼饵存放于背包中自动触发。如果有“猫神渔凭”或“幸运鱼饵”生效，则绝密鱼饵顺延，不在此次报告中显示为激活状态。
    has_higher_priority_buff = any(isinstance(b, dict) and b.get("name") in ["猫神渔凭", "幸运鱼饵"] for b in user_data.get('active_buffs', []))
    if not has_higher_priority_buff:
        for secret_bait, bait_info in fishing_data.TOP_SECRET_BAITS.items():
            if secret_bait in inventory:
                targets = bait_info.get("targets", [])
                # 智能截断防刷屏逻辑
                if len(targets) > 4:
                    targets_str = "、".join(targets[:3]) + f"...等{len(targets)}种猎物"
                else:
                    targets_str = "、".join(targets)
                    
                fishing_prob_lines.append(f"🧪 [自动] 绝密鱼饵({secret_bait}): 必定防空军！【{targets_str}】的出现概率将获得大幅度的动态提升，其他非目标鱼类概率减半。(下次钓鱼自动消耗)")
                fishing_buffs_found = True
                break  # 每次只显示一种实际会被消耗的鱼饵效果。
    

    if len(fishing_prob_lines) > 1: report_lines.extend(fishing_prob_lines)
    
    # 收益影响部分
    fishing_gain_lines = ["\n【收益影响】"]
    has_gain_buff = False
    for buff in user_data.get('active_buffs', []):
         if isinstance(buff, dict) and buff.get("name") == "月神之眷" and buff.get("expires_at", 0) > time.time():
            fishing_gain_lines.append("🌙 [主动] 月神之眷: 钓鱼获得的小鱼干收益提升80%。")
            has_gain_buff = True
            fishing_buffs_found = True
            break
            
    if has_gain_buff: report_lines.extend(fishing_gain_lines)

    if not fishing_buffs_found:
        report_lines.append("（当前鱼塘风平浪静，没有特殊增益...）")

    # ---
    # 个人及其他增益
    # ---
    report_lines.append("\n") # 添加空行分隔
    report_lines.append("--- 👤 个人及其他增益 👤 ---")
    personal_buffs_found = False
    personal_buff_lines = []

    # 从用户数据中安全地获取所需信息
    active_buffs = user_data.get('active_buffs', [])
    current_time = time.time()

    for buff in active_buffs:
        if isinstance(buff, dict):
            # 检查Buff是否已过期
            if buff.get("expires_at", float('inf')) < current_time:
                continue

            buff_name = buff.get("name")
            
            # 好感度类
            if buff_name == "双倍好感度猫条":
                expires_in = math.ceil((buff.get("expires_at", 0) - current_time) / 60)
                personal_buff_lines.append(f"❤️ [主动] 双倍好感度猫条: 通过夸奖和投喂获得的好感度翻倍！(剩余约{expires_in}分钟)")
                personal_buffs_found = True
            
            # 打工与收益类
            elif buff_name == "超频核心":
                personal_buff_lines.append("⚡️ [主动] 超频核心: 下一次「/打工」将获得巨额额外收益！(年年说你好像要变身了！)")
                personal_buffs_found = True
            elif buff_name == "启迪香薰":
                expires_in = math.ceil((buff.get("expires_at", 0) - current_time) / 60)
                work_bonus = int(buff.get("value", 0) * 100)
                personal_buff_lines.append(f"💡 [主动] 启迪香薰: 下一次「/打工」收益提升{work_bonus}%。(剩余约{expires_in}分钟)")
                personal_buffs_found = True
            elif buff_name == "丰收之舞符咒":
                housing_bonus = int(buff.get("value", 0) * 100)
                personal_buff_lines.append(f"🎊 [主动] 丰收之舞符咒: 你的下一次「/家园工作」收益将提升{housing_bonus}%！(单次有效)")
                personal_buffs_found = True
            elif buff_name == "商店八折优惠":
                expires_in = math.ceil((buff.get("expires_at", 0) - current_time) / 60)
                discount_percent = int(buff.get("value", 0) * 100)
                personal_buff_lines.append(f"🏷️ [主动] 商店折扣: 在「/商店」购物时享受{discount_percent}%的折扣！(剩余约{expires_in}分钟)")
                personal_buffs_found = True
                
            # 奇袭与安全类
            elif buff_name == "匿踪":
                expires_in = math.ceil((buff.get("expires_at", 0) - current_time) / 3600)
                personal_buff_lines.append(f"🤫 [主动] 匿踪符效果: 任何对你的「/侦察」都会失效！(剩余约{expires_in}小时)")
                personal_buffs_found = True
            elif buff_name == "猫咪的隐身斗篷":
                personal_buff_lines.append("👻 [主动] 猫咪的隐身斗篷: 下一次「/奇袭」成功率大幅提升！")
                personal_buffs_found = True
            elif buff_name == "星旅者的指引":
                personal_buff_lines.append(f"🧭 [主动] 星旅者的指引: 下 {buff.get('uses',0)} 次裂隙探索中（包含楼层探索与BOSS战），所有基础掉率低于50%的稀有材料/道具，其发现概率额外增加10%！")
                personal_buffs_found = True

    # 检查被动安全类道具
    if "替身玩偶" in inventory:
        personal_buff_lines.append("🧸 [被动] 替身玩偶: 「/奇袭」失败时，它会代替你承受损失！(被动消耗品)")
        personal_buffs_found = True
    if "老鼠夹子" in inventory:
        personal_buff_lines.append("💥 [被动] 老鼠夹子: 当有人「/奇袭」你失败时，有几率反过来夹住对方！(被动消耗品)")
        personal_buffs_found = True
    if "年年的守护符" in inventory:
        personal_buff_lines.append("🛡️ [被动] 年年的守护符: 自动为你抵挡下一次来自他人的「/奇袭」！(这是我给你的守护哦！)")
        personal_buffs_found = True

    if user_data.get('has_emotional_resonance'):
        personal_buff_lines.append(
            "💖 [被动] 情感共鸣 :\n"
            "   ▶ 当年年处于开心、得意、撒娇或期待时，打工触发额外收益！\n"
            "   ▶ 每日必定触发1次打工的正向情绪转变！\n"
            "   ▶ 所有打工带来的情绪转变时长永久翻倍！\n"
            "   ▶ 打工触发负面情绪的概率永久降低50%！"
        )
        personal_buffs_found = True
            
    if not personal_buffs_found:
        personal_buff_lines.append("（当前没有其他特殊增益效果...你的冒险之旅很安全，但也少了点刺激喵~）")
        
    report_lines.extend(personal_buff_lines)

    return "\n".join(report_lines)

insight_matcher = on_command("洞察", aliases={"查看增益", "万象透镜"}, priority=5, block=True)
@insight_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    
    if "万象透镜" not in user_data.get('inventory', []):
        await matcher.finish("“嗯？”年年好奇地看着你，“你要洞察什么呀？你手上没有那个闪闪发光的镜片，年年也看不穿命运的流动哦。”")
        return
        
    await matcher.send("“哼哼，想看看世界的真实样貌吗？那就让你见识一下【万象透镜】的厉害！”年年得意地拿出了闪闪发光的镜片，在你面前展开，开始解析世界的真实数据...")
    await asyncio.sleep(1.5)

    # 万象透镜耐久度消耗
    user_data, break_message = consume_item_durability(user_data, "万象透镜")
    # 将变动（主要是耐久度减少）立刻写入数据库
    update_user_assets_hybrid(user_id, {
        'inventory': user_data.get('inventory', []),
        'item_durability': user_data.get('item_durability', {})
    })

    if break_message:
        await bot.send(event, message=break_message)
        await asyncio.sleep(1)

    
    try:
        report_text = await _get_detailed_buff_report(user_id)
        
        title_text = f"这是为你呈上的【万象透镜分析报告】！"
        
        # 使用合并转发消息发送报告
        def create_node(content: str) -> dict:
            return {
                "type": "node",
                "data": {
                    "name": "年年",
                    "uin": bot.self_id,
                    "content": content,
                },
            }

        forward_nodes = [
            create_node(title_text),
            create_node(report_text)
        ]
        
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)

    except Exception as e:
        print(f"生成或发送洞察报告时出错: {e}")
        await matcher.finish("呜...解析失败了，万象透镜好像过热了...")




# 次元保险箱：查看、存入、取出、升级
view_safe_matcher = on_command("打开保险箱", aliases={"查看保险箱"}, priority=5, block=True)
@view_safe_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    safe_data = user.get('dimensional_safe', {})

    if safe_data.get('level', 0) == 0:
        await matcher.finish("你还没有次元保险箱哦，快去找星界旅商买一个吧！")
        return
    
    level = safe_data.get('level')
    slots = safe_data.get('slots')
    items_in_safe = safe_data.get('items', [])
    item_counts = Counter(items_in_safe)
    
    balance = safe_data.get('balance', 0)
    capacity = _get_safe_capacity(level)

    response = f"--- ⭐ 次元保险箱 (Lv.{level}) ⭐ ---\n"
    response += f"物品槽位: {len(items_in_safe)} / {slots}\n"
    response += f"小鱼干储蓄: {balance} / {capacity}\n" 
    response += "--------------------\n"

    if not item_counts:
        response += "（保险箱里空空如也...）"
    else:
        for item_name, count in item_counts.items():
            response += f"【{item_name}】x {count}\n"
    
    response += "\n--------------------\n"
    response += "使用「/存入保险箱 [物品/鱼干] [数量]」或「/取出保险箱 [物品/鱼干] [数量]」来操作吧！\n" # 更新提示
    
    if level in DIMENSIONAL_SAFE_UPGRADE_CONFIG:
         response += "使用「/升级保险箱」可以提升容量哦！"
    else:
         response += "（你的保险箱已经是最高等级了！）"

    await matcher.finish(response)


store_in_safe_matcher = on_command("存入保险箱", priority=5, block=True)
@store_in_safe_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    safe_data = user.get('dimensional_safe', {})

    if safe_data.get('level', 0) == 0:
        await matcher.finish("你还没有次元保险箱，无法存入物品。")
        return

    arg_text = args.extract_plain_text().strip()
    if not arg_text:
        await matcher.finish("你想存入什么呀？格式：/存入保险箱 [物品名称] [数量]")
        return
        
    parts = arg_text.split()
    quantity = 1
    item_name = ""
    if len(parts) > 1 and parts[-1].isdigit():
        quantity = int(parts[-1])
        item_name = " ".join(parts[:-1])
    else:
        item_name = arg_text
        
    if quantity <= 0:
        await matcher.finish("存入数量必须大于0！")
        return


    if item_name == "鱼干":
        if user['fish_count'] < quantity:
            await matcher.finish(f"你的口袋里没有那么多小鱼干！(需要{quantity}条，拥有{user['fish_count']}条)")
            return
        
        balance = safe_data.get('balance', 0)
        capacity = _get_safe_capacity(safe_data.get('level', 0))
        if balance + quantity > capacity:
            await matcher.finish(f"保险箱的小鱼干空间不足！最多还能存入 {capacity - balance} 条。")
            return
            
        user['fish_count'] -= quantity
        safe_data['balance'] += quantity
        update_user_assets_hybrid(user_id, {'fish_count': user['fish_count'], 'dimensional_safe': safe_data})
        await matcher.finish(f"操作成功！你已将 {quantity} 条小鱼干安全地存入了次元保险箱。")
        return

    inventory = user.get('inventory', [])
    if inventory.count(item_name) < quantity:
        await matcher.finish(f"你的背包里没有足够的【{item_name}】！(需要{quantity}个，拥有{inventory.count(item_name)}个)")
        return
        
    slots_available = safe_data.get('slots', 0) - len(safe_data.get('items', []))
    if slots_available < quantity:
        await matcher.finish(f"保险箱空间不足！还需要{quantity - slots_available}个槽位。")
        return
    
    for _ in range(quantity):
        inventory.remove(item_name)
        safe_data.get('items', []).append(item_name)
        
    update_user_assets_hybrid(user_id, {'inventory': inventory, 'dimensional_safe': safe_data})
    await matcher.finish(f"操作成功！你已将【{item_name}】x {quantity} 安全地存入了次元保险箱。")


retrieve_from_safe_matcher = on_command("取出保险箱", priority=5, block=True)
@retrieve_from_safe_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    safe_data = user.get('dimensional_safe', {})

    if safe_data.get('level', 0) == 0:
        await matcher.finish("你还没有次元保险箱，无法取出物品。")
        return

    arg_text = args.extract_plain_text().strip()
    if not arg_text:
        await matcher.finish("你想取出什么呀？格式：/取出保险箱 [物品名称] [数量]")
        return

    parts = arg_text.split()
    quantity = 1
    item_name = ""
    if len(parts) > 1 and parts[-1].isdigit():
        quantity = int(parts[-1])
        item_name = " ".join(parts[:-1])
    else:
        item_name = arg_text

    if quantity <= 0:
        await matcher.finish("取出数量必须大于0！")
        return

    if item_name == "鱼干":
        balance = safe_data.get('balance', 0)
        if balance < quantity:
            await matcher.finish(f"保险箱里没有那么多小鱼干！(需要{quantity}条，拥有{balance}条)")
            return
            
        safe_data['balance'] -= quantity
        user['fish_count'] += quantity
        update_user_assets_hybrid(user_id, {'fish_count': user['fish_count'], 'dimensional_safe': safe_data})
        await matcher.finish(f"操作成功！你从次元保险箱取出了 {quantity} 条小鱼干。")
        return
        
    items_in_safe = safe_data.get('items', [])
    if items_in_safe.count(item_name) < quantity:
        await matcher.finish(f"保险箱里没有足够的【{item_name}】！(需要{quantity}个，拥有{items_in_safe.count(item_name)}个)")
        return

    inventory = user.get('inventory', [])
    for _ in range(quantity):
        items_in_safe.remove(item_name)
        inventory.append(item_name)
        
    update_user_assets_hybrid(user_id, {'inventory': inventory, 'dimensional_safe': safe_data})
    await matcher.finish(f"操作成功！你从次元保险箱取出了【{item_name}】x {quantity}。")


upgrade_safe_matcher = on_command("升级保险箱", priority=5, block=True)
@upgrade_safe_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    safe_data = user.get('dimensional_safe', {})
    current_level = safe_data.get('level', 0)

    if current_level == 0:
        await matcher.finish("你还没有次元保险箱，无法升级。")
        return

    if current_level not in DIMENSIONAL_SAFE_UPGRADE_CONFIG:
        await matcher.finish("你的次元保险箱已经是最高等级了，无法再升级！它已经是一个完美的次元洞了！")
        return
        
    upgrade_info = DIMENSIONAL_SAFE_UPGRADE_CONFIG[current_level]
    cost_fish = upgrade_info['cost']['fish']
    cost_materials = upgrade_info['cost']['materials']
    
    # 检查资源是否足够
    if user['fish_count'] < cost_fish:
        await matcher.finish(f"升级失败！小鱼干不足，还需要 {cost_fish - user['fish_count']} 条。")
        return
    
    inventory_counts = Counter(user.get('inventory', []))
    missing_materials = []
    for material, required_qty in cost_materials.items():
        if inventory_counts.get(material, 0) < required_qty:
            missing_materials.append(f"【{material}】(还差{required_qty - inventory_counts.get(material, 0)}个)")
    
    if missing_materials:
        await matcher.finish(f"升级失败！材料不足：\n" + "\n".join(missing_materials))
        return

    # 执行升级
    # 扣除资源
    user['fish_count'] -= cost_fish
    consume_item("小鱼干", cost_fish)
    
    inventory = user.get('inventory', [])
    for material, required_qty in cost_materials.items():
        consume_item(material, required_qty)
        for _ in range(required_qty):
            inventory.remove(material)
    
    # 提升保险箱等级和容量
    safe_data['level'] += 1
    safe_data['slots'] = upgrade_info['slots']
    
    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'inventory': inventory,
        'dimensional_safe': safe_data
    })

    new_capacity = _get_safe_capacity(safe_data['level'])

    if safe_data['level'] >= 5: # 家园等级上限为 5。
        try:
            await grant_achievement(bot, event, user_id, "黑洞级超大口袋")
        except Exception as e:
            print(f"[成就注入报错防崩溃] 触发黑洞口袋成就失败: {e}")
    
    await matcher.finish(
        f"升级成功！你的次元保险箱在吸收了足够的能量后，内部空间发生了扩张！\n"
        f"【次元保险箱 Lv.{current_level} -> Lv.{safe_data['level']}】\n"
        f"【物品槽位提升至：{safe_data['slots']}】\n"
        f"【小鱼干容量提升至：{new_capacity}】" # 增加容量提示
    )

def _deduct_fish_from_total(user_data: dict, amount: int) -> (dict, int, int):
    """
    一个辅助函数，用于从总资产中扣除小鱼干。
    它会优先扣除口袋里的钱，如果不够，再从银行扣。
    返回更新后的用户数据、从口袋扣除的数额、从银行扣除的数额。
    """
    pocket_money = user_data.get('fish_count', 0)
    bank_balance = user_data.get('bank_savings', {}).get('balance', 0)
    
    deducted_from_pocket = min(amount, pocket_money)
    remaining_deduction = amount - deducted_from_pocket
    deducted_from_bank = min(remaining_deduction, bank_balance)
    
    user_data['fish_count'] -= deducted_from_pocket
    user_data['bank_savings']['balance'] -= deducted_from_bank
    
    return user_data, deducted_from_pocket, deducted_from_bank




from common.data_manager import ITEM_MAX_DURABILITY # 确保在文件顶部导入

repair_matcher = on_command("修复道具", aliases={"修理道具"}, priority=5, block=True)
@repair_matcher.handle()
@log_item_stats
async def handle_repair(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_input = args.extract_plain_text().strip() # 读取待修理物品名称。

    if not item_input:
        await matcher.finish("“你要修复什么东西呀？得告诉我名字才行哦！”\n格式：「/修复道具 [损坏的道具名]」")
        return

    # 2. 检查修复材料：时之砂
    if "时之砂" not in user.get('inventory', []):
        await matcher.finish("“呜...我们没有【时之砂】，没办法让时间倒流，修不好东西啦。”")
        return

    # 3. 智能识别损坏和原始道具名称
    broken_item_name = item_input
    original_item_name = item_input
    
    # 如果输入的是带前缀的损坏品
    if item_input.startswith("[损坏的]"):
        original_item_name = item_input.replace("[损坏的]", "")
    # 根据原始道具名查找对应的损坏道具。
    else:
        broken_item_name = f"[损坏的]{item_input}"

    # 4. 检查该物品是否属于有耐久度的道具
    if original_item_name not in ITEM_MAX_DURABILITY:
        await matcher.finish(f"“这个【{original_item_name}】好像是不会坏掉的宝贝，不需要修复啦，笨蛋！”")
        return
        
    # 5. 检查玩家背包里是否有损坏的道具
    inventory = user.get('inventory', [])
    if broken_item_name not in inventory:
        await matcher.finish(f"“诶？你的背包里没有【{broken_item_name}】哦，是不是把它弄丢了？”")
        return

    
    # 6. 消耗一个时之砂和损坏的道具
    inventory.remove("时之砂")
    consume_item("时之砂", 1)
    inventory.remove(broken_item_name)
    consume_item(broken_item_name, 1)

    # 7. 返还一个完好的道具
    inventory.append(original_item_name)
    produce_item(original_item_name, 1)

    # 8. 更新数据库
    update_user_assets_hybrid(user_id, {'inventory': inventory})

    await matcher.finish(
        "你将【时之砂】轻轻洒在【" + broken_item_name + "】上，沙粒散发出温暖的光芒，包裹住道具...\n"
        "光芒散去，道具上的所有裂痕都消失了，恢复如初！\n"
        f"（你获得了完好的【{original_item_name}】！）"
    )






