import time
import random   
import asyncio  
import datetime 
import re
from collections import Counter
import nonebot 
from nonebot import on_command, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageEvent, MessageSegment, Message
from nonebot.permission import SUPERUSER  
from nonebot_plugin_apscheduler import scheduler 
from common.sqlite_documents import Query

from common.data_manager import db, User, get_or_create_user, log_item_stats, produce_item, consume_item, update_user_assets_hybrid, settle_runtime_stock_trade, get_runtime_state_field, get_item_supply_snapshot, get_recent_item_flow_snapshot, get_recent_trader_acquisition_snapshot
from common.rift_economy import acquisition_effective_supply, acquisition_stock_bounds, calculate_acquisition_price, recipe_materials, replenish_trader_treasury, should_trader_restock
from common.progression_sources import (
    is_open_random_reward,
    is_open_random_trade_target,
)
from common.config import bot_state, GROUPS_FOR_BROADCAST
from .achievements import grant_achievement

# 神秘商人配置
TRADER_STAY_HOURS = 2      # 商人出现后，停留的时间 (3小时)
TRADER_CHECK_INTERVAL_MINUTES = 240 # 每隔多久检查一次商人是否出现 (4小时)
TRADER_TREASURY_INITIAL = 200000
TRADER_TREASURY_TARGET = 200000
TRADER_TREASURY_DAILY_REFILL = 25000
TRADER_TREASURY_RESERVE = 30_000
TRADER_NATURAL_SPAWN_STATE = "mysterious_trader_next_natural_spawn"

# 两位商人的自然到访都使用持久化的一周冷却；定时任务只负责检查到期，
# 道具或管理员召唤仍可提前请来商人，但实际出现后会重新计算下一次自然到访。
TRADER_NATURAL_SPAWN_INTERVAL_SECONDS = 7 * 24 * 60 * 60




# 定义商人可能高价收购的物品池
TRADER_WANTS_POOL = {
    "闪耀的宝石": (2000, 2500), 
    "古老的金币": (500, 800),
    "黄金锦鲤": (5000, 12000),
    "粉钻锦鲤": (8000, 22000),
    "金枪鱼": (12000, 18000),
    "空棘鱼": (11000, 25000),
    "年年的金色呆毛": (15000, 20000), 
    "生命药水": (800, 1200),
    "幻彩琉璃鱼": (4000, 7000),  
    "神圣的金色鱼肉": (6000, 9000),         
    "金年年玩偶": (500, 3000),           
    "银年年玩偶": (500, 3000),            
    "残破的勘探设备": (5000, 18000),     
    "失落的鉴定师徽章": (3000, 11000),   
    "空白的乐谱": (3000, 9500),          
    "一份涂黑的实验报告": (3500, 10000),    
    "世界树的嫩芽": (12000, 35000),        
    "第一行代码的备份": (5000, 18000),      
    "禁忌的创世之核": (10000, 80000),    
    "始源之喵刃·创世纪": (20000, 45000),    
    "拉赫姆的残破核心": (22000, 48000),   
    # 真实库存过量时低价回收，帮助材料重新流动；报价仍由统一供需曲线继续折价。
    "虚空残渣": (100, 600),
    "混沌之核": (800, 2500),
    "破碎的梦境碎片": (300, 1500),
    "机械齿轮": (50, 300),


}

# 神秘商人出售的稀有道具池
TRADER_SELLS_POOL = {
    "特工侦察镜": {
        "price": 800,
        "description": "“哔哔哔...发现目标！”拥有后，你的「/侦察」指令会升级，能看到更精确的情报！(永久道具)",
        "type": "permanent",
        "duration": 0, # 无持续时间
        "stock": 1 # 商人每次只带一件
    },
    "匿踪符": {
        "price": 550,
        "description": "“让你找不到我~”使用后获得一个持续24小时的匿踪Buff，期间任何对你的「/侦察」都会被无效化！(一次性Buff)",
        "type": "buff",
        "duration": 86400, # 24小时
        "stock": 3 # 每次带3件
    },
    "替身玩偶": {
        "price": 400,
        "description": "“不是我，不是我！”一个制作粗糙的玩偶。放在背包里，当你「/奇袭」他人失败时，它会代替你承受损失！(被动消耗品)",
        "type": "passive",
        "duration": 0,
        "stock": 2 # 每次带2件
    },
    "烟雾弹": {
        "price": 888,
        "description": "“三十六计，走为上计！”在裂隙探索的战斗中，使用它可以让你和年年立刻从战斗中脱离，不会受到任何惩罚！但探索消耗的体力不会返还。(在战术选择阶段输入‘跑路’或‘烟雾弹’即可使用)",
        "type": "consumable",
        "duration": 0,
        "stock": (2, 4) # 商人每次会带来2到4个
    },
    "月神的眼泪": {
        "price": 5000,
        "description": "“一滴由月光凝结而成的泪珠，充满了生命的气息。”据说用它来浇灌花盆里的植物，即使是枯萎的种子也能再次焕发生机。(特殊消耗品)",
        "type": "consumable",
        "duration": 0,
        "stock": 3
    },
    "命运的交易凭证": {
        "price": 3500,
        "description": "“时间就是金钱，朋友。如果你等不及下一次的偶遇，这个或许能...为你破例一次。我只卖给那些，渴望抓住命运的人。”(特殊消耗品)",
        "type": "consumable",
        "duration": 0,
        "stock": 1 # 极为稀有，每次只带一张
    },
    "混沌催化剂": {
        "price": 2800,
        "description": "“厌倦了等待？一滴这个，就能让事物的本质发生扭曲。当然，结果是惊喜还是惊吓，我可不保证。呵。”(特殊消耗品)",
        "type": "consumable",
        "duration": 0,
        "stock": 1
    },
    "命运的硬币": {
        "price": 777, # 高昂且带有玄学意味的价格
        "description": "“一枚刻有未知天体轨迹的硬币，据说能给你一次与命运博弈的机会...当然，大多数与命运对赌的人，都输了。”(消耗品)",
        "type": "consumable",
        "duration": 0,
        "stock": (1, 3) # 商人每次只会少量携带1-3枚
    },
    "地狱火附魔石": {
        "price": 1500,
        "description": "“从‘那边’带回来的纪念品，充满了狂躁的能量。在面对那些‘杂音’时，它能让你和你的猫娘爆发出更强的力量。”(一次性Buff)",
        "type": "buff",
        "duration": 0,
        "stock": 2
    },
    "深海赌徒的鱼钩": {
        "price": 888,
        "description": "“深渊里的鱼...也在凝视着你的钱包。这东西能让你有机会获得三倍的回报，当然，也可能是一无所有。你敢赌吗？”(消耗品)",
        "type": "consumable",
        "duration": 0,
        "stock": 1
    },
    "龙神的垂钓之契": {
        "price": 9999,
        "description": "“我曾见过龙神垂钓于次元之海，这张契约就是从祂的钓竿上偷...咳，借来的。据说能让你的猫娘也体验一把神的力量。”(特殊消耗品)",
        "type": "consumable",
        "duration": 0,
        "stock": 1 # 传说级物品，独一无二
    },
    "灵猫的探云手套": {
        "price": 4200, # 设定一个较高的价格，需要玩家努力积攒。
        "description": "“哼...想做些‘法外之事’吗？这副手套是我从一位传奇大盗的房顶上‘借’来的。它能让你做到很多有趣的事，当然，价格可不便宜。”(消耗品)",
        "type": "consumable",
        "duration": 0,
        "stock": 1 
    },
    "幽影行者风衣": {
        "price": 7850,
        "description": "“一件能融入阴影的大衣，上面附着着裂隙的微风。穿上它，你和你的猫娘会变得更难被察觉。当然，这是比喻。”(永久道具)",
        "type": "permanent",
        "duration": 0,
        "stock": 1
    },
    "恒心守望者胸甲": {
        "price": 8850,
        "description": "“用废都的特殊合金打造的胸甲，上面刻着永不熄灭的守护符文。据说，再猛烈的虚空风暴也无法撼动穿戴者的决心。”(永久道具)",
        "type": "permanent",
        "duration": 0,
        "stock": 1
    },
    "灵猫之敏捷软甲": {
        "price": 7850,
        "description": "“用传说中灵猫的幻影与柔韧的虚空物质鞣制而成，轻便且坚韧，能让年年的动作像真正的猫一样，更加迅捷、致命。”(永久道具)",
        "type": "permanent",
        "duration": 0,
        "stock": 1
    },
    "开拓者的远足干粮": {
        "price": 1250, # 定价适中，让玩家有购买的动力
        "description": "“...有时候，一次探索并不足够。这东西...能让森林忘记你来过，给你第二次机会。当然，代价是少不了的。”(特殊消耗品)",
        "type": "consumable",
        "duration": 0,
        "stock": 2 # 每次限量供应，保持稀有度
    }
}

TRADER_SELLS_MATERIALS_POOL = {
    "小杂鱼": {
        "price": 30, # 定价略高于它本身的价值，体现商人本色
        "stock": (10, 200), # 每次随机带10-100个
        "description": "“哼，这些小家伙虽然不起眼，但很有用。我这里刚好有一批货。”"
    },
    "水草": {
        "price": 28,
        "stock": (15, 30),
        "description": "“潮湿、新鲜的水草，是制作某些东西的好材料。要来点吗？”"
    },
    "破渔网": {
        "price": 22,
        "stock": (5, 20),
        "description": "“别看它破，补一补还能用...或者，把它变成别的东西。我只卖给识货的人。”"
    },
    "破靴子": {
        "price": 25,
        "stock": (5, 25),
        "description": "“为什么有人会买这个？我不知道，但这东西总有人需要，不是吗？”"
    },
    "金丝草": {
        "price": 850,
        "stock": (1, 3), # 每次只带1-3个，体现其稀有性
        "description": "“这东西…是从好运本身的缝隙里长出来的。我只把它卖给那些，渴望扭转命运的人。”"
    },
    "水晶花": {
        "price": 1300,
        "stock": (1, 3), # 同样稀有
        "description": "“别看它只是一朵花，它听得懂鱼的语言。用它做成的面包…呵，鱼王都会为你让路。”"
    },
    "虚空残渣": {
        "price": 580,
        "stock": (1, 5),
        "description": "“刚从‘裂隙’那边带回来的，还很‘新鲜’。它在低语...别听太久，用它来锻造你的信物吧，年轻人。”"
    },
    "龙骨草种子": {
        "price": 1250,
        "stock": (1, 2),
        "description": "“传闻这东西只在龙陨之地生长。我不在乎传闻，我只在乎价值。敢种下它，就要有面对收获的觉悟。”"
    }
}

TRADER_SELLS_RECIPE_BOOKS_POOL = {
    # 菜谱书名: { "price": 价格, "stock": 库存, "description": "描述" }
    "《家常小炒入门》": {
        "price": 1200,
        "stock": 1,
        "description": "“看你笨手笨脚的，这本书就便宜卖你了！”"
    },
    "《元气食堂的秘密》": {
        "price": 2500,
        "stock": 1,
        "description": "“这可是能做出充满活力的料理的秘籍！一般人我可不卖给他！”"
    },
    "《星与月的耳语》": {
        "price": 4200,
        "stock": 1,
        "description": "“这本书里记载的，是星与月之间的悄悄话...想听懂它们的话，可是要付出代价的。”"
    },
    "《无光之海的食谱》": {
        "price": 5000,
        "stock": 1,
        "description": "“在没有光的海底，食物不仅仅是果腹之物，更是希望...这本食谱，只卖给懂得希望之人。”"
    },
    "《林间甜点派对》": {
        "price": 5800,
        "stock": 1,
        "description": "“甜食能带来好心情...当然，也能带来好价钱。这本书，你应该会喜欢。”"
    },
    "《灵魂料理的艺术》": {
        "price": 8500,
        "stock": 1,
        "description": "“真正的大厨，是用灵魂来烹饪。这本书...或许能让你窥见一二。价格可不便宜。”"
    },
    "《星运食典》": {
        "price": 18888, # 设定一个高昂且吉利的价格，符合其传说地位
        "stock": 1,
        "description": "“这本书...它记载的不是普通的料理，而是能与‘命运’对话的秘法。你...确定要触碰这份力量吗？”"
    },
    "《深海盛宴图鉴》": {
        "price": 9500,
        "stock": 1,
        "description": "“深海的馈赠，可不是谁都有资格享用的。这本图鉴，能让你明白什么是真正的‘盛宴’。”"
    }
}

# 商人出售的心情道具池
TRADER_SELLS_MOOD_ITEM_POOL = {
    "阳光猫薄荷饼干": {
        "price": 950,
        "stock": (2, 5), # 每次带2-5个
        "description": "“我看到她最近好像有点没精神...你把这个带给她，她一定会立刻开心起来的。别说是我给你的！”"
    },
    "安抚的熏香": {
        "price": 650,
        "stock": (2, 4),
        "description": "“她似乎...有些不安。点燃这个，香气能抚平最混乱的思绪。别问我为什么知道，这只是交易的一部分。”"
    },
    "虹色心情糖豆": {
        "price": 1800,
        "stock": (1, 3),
        "description": "“我本不屑于贩卖‘快乐’，但这种糖豆的工艺实在有趣。一颗就能扭转情感的光谱。让她尝尝吧，你会得到你想要的反应。”"
    }
}

# 星界旅商配置
ASTRAL_TRAVELER_STAY_HOURS = 3      # 旅商出现后，停留的时间 (3小时)
ASTRAL_TRAVELER_CHECK_INTERVAL_MINUTES = 300 # 每隔多久检查一次旅商是否出现 (5小时)
ASTRAL_TRAVELER_NATURAL_SPAWN_STATE = "astral_traveler_next_natural_spawn"


def _weekly_natural_spawn_is_due(state_name: str, now_timestamp: float):
    """读取持久化的自然到访时间；首次启用时从当前时刻起等待一周。"""
    global_state_table = db.table('global_state')
    StateQuery = Query()
    state_record = global_state_table.get(StateQuery.name == state_name)

    try:
        next_spawn_at = float(state_record.get('next_spawn_at', 0)) if state_record else 0.0
    except (TypeError, ValueError):
        next_spawn_at = 0.0

    if next_spawn_at <= 0:
        next_spawn_at = float(now_timestamp) + TRADER_NATURAL_SPAWN_INTERVAL_SECONDS
        global_state_table.upsert(
            {'name': state_name, 'next_spawn_at': next_spawn_at},
            StateQuery.name == state_name,
        )
        return False, next_spawn_at

    return float(now_timestamp) >= next_spawn_at, next_spawn_at


def _reset_weekly_natural_spawn(state_name: str, now_timestamp: float):
    """任何来源的实际到访都会把下一次自然到访顺延整整七天。"""
    next_spawn_at = float(now_timestamp) + TRADER_NATURAL_SPAWN_INTERVAL_SECONDS
    global_state_table = db.table('global_state')
    StateQuery = Query()
    global_state_table.upsert(
        {'name': state_name, 'next_spawn_at': next_spawn_at},
        StateQuery.name == state_name,
    )
    return next_spawn_at



# 星界旅商出售的独特商品
ASTRAL_TRAVELER_SELLS_POOL = {
    "次元保险箱": {
        "price": 23333, # 初始购买价格不菲
        "description": "“这可不是凡物...它连接着无数个‘可能性’的夹缝。把你的宝贝放进来，除非你自己打开，否则就算是‘命运’也无法轻易窥探其中的秘密。当然，初次使用，只能放一点点东西。”(购买后解锁保险箱功能，初始2个槽位)",
        "type": "unique_feature", # 特殊类型，用于购买逻辑
        "stock": 1 
    },
    "一缕月光": {
        "price": 2800,
        "description": "“我从一个月亮快要睡着的夜晚收集来的，它很纯粹，能让一些冰冷的东西变得温暖...或许能用在你的‘信物’上？”(用于升级信物的稀有材料)",
        "type": "consumable",
        "stock": (1, 2)
    },
    "时之砂": {
        "price": 3500,
        "description": "“时间流逝时，从指缝间漏下的一些碎屑。我把它们收集了起来。它蕴含着让‘过去’重现的力量，据说能让那些因使用而磨损的物品恢复如初...”（可用于修复损坏的道具，也是某些传说级合成的关键材料）",
        "type": "consumable",
        "stock": (1, 3)
    },
    "遗失的昨日星轨": {
        "price": 5000,
        "description": "“时间是一条单行道，但偶尔...会有几缕星光迷失在昨天的缝隙里。拿着它，或许能为你找回一段令人惋惜的断层。”(被动道具：当你不小心漏签时，系统会自动消耗对应漏签天数数量的星轨，为你无缝衔接断掉的签到天数！缺几天就需要几张哦！)",
        "type": "passive",
        "stock": (1, 2) # 每次出现随机带1到2个，保持一定稀有度
    },
    "裂隙透视镜": {
        "price": 28888,
        "description": "时之砂与月光磨成的小镜子。年年把它护在怀里：“每天只醒一次，也只肯照一层哦。亲眼见过的东西，它会乖乖说出名字、数量和机会；陌生的秘密，本小姐才不许它提前剧透。”（永久道具，可使用「/勘探裂隙 层数」）",
        "type": "permanent",
        "stock": 1
    },
    "星旅者的罗盘": {
        "price": 3200,
        "description": "“它指向的不是北方，而是‘可能性’富集的方向。带着它，你或许能在混沌中找到更多惊喜。”(使用后，在你的下3次裂隙探索中，小幅提升稀有材料/道具的发现概率)",
        "type": "consumable",
        "stock": (1, 2)
    }
}

# 星界旅商随机交易时，可能给予玩家的物品池
ASTRAL_TRAVELER_GIVES_POOL = [
    "星尘瓶", "命运的硬币", "混沌催化剂", "月神的眼泪", "空白的创世页码", "裂隙深处的藏宝图"
]


async def despawn_trader():
    """
    一个专门用于让商人消失并广播通知的函数。
    """
    bot = get_bot()
    trader_info = get_runtime_state_field("mysterious_trader", {})
    
    # 双重保险，确认商人的确是激活状态
    if trader_info and trader_info.get("is_active"):
        print("[神秘商人] 神秘商人的停留时间已到，准备离开...")

        # 补持久化本次销售数据
        item_stats_table = db.table('item_stats')
        Item = Query()
        sells_snapshot = trader_info.get("sells_snapshot", {}) 

        for item_key, details in sells_snapshot.items():
            # 从 item_key 中提取原始的、干净的物品名称
            original_item_name = item_key.replace("【市场紧俏】", "").replace("【基础材料】", "").replace("【秘籍】", "").replace("【特效药】", "").replace("【奸商的远见】", "").strip()

            # 从当前的商人状态中获取最终的销售情况
            final_details = trader_info.get("sells", {}).get(item_key, {})
            last_sales = final_details.get('sales_count', 0) # 本次销量
            last_stock = details.get('stock', 0) # 原始库存
            
            # 获取该物品的旧记录
            stat = item_stats_table.get(Item.name == original_item_name)
            if not stat:
                # 为尚无记录的物品创建临时条目
                stat = {'name': original_item_name, 'produced_count': 0, 'consumed_count': 0, 'trader_sellout_streak': 0}

            # 判断是否售罄
            was_sellout = (last_stock > 0 and last_sales >= last_stock)
            current_streak = stat.get('trader_sellout_streak', 0)
            
            new_streak = current_streak + 1 if was_sellout else 0 # 售罄则连击+1，否则中断
            
            # 准备更新载荷
            update_payload = {
                'name': original_item_name,
                'trader_last_stock': last_stock,
                'trader_last_sales': last_sales,
                'trader_sellout_streak': new_streak
            }
            item_stats_table.upsert(update_payload, Item.name == original_item_name)
            print(f"[商人数据结算] 物品【{original_item_name}】: 上次库存={last_stock}, 销量={last_sales}, 售罄连击={new_streak}")
        
        # 清理商人的状态
        trader_info["is_active"] = False
        trader_info["wants"] = {}
        trader_info["sells"] = {}
        trader_info["sells_snapshot"] = {} # 清理快照
        bot_state["mysterious_trader"] = trader_info
        
        # 设计一条符合年年性格的广播
        disappear_message = "喵...？(四处张望) 好像...刚才那个戴着兜帽的可疑商人已经不见了！动作真快呀，下次再见到他不知道是什么时候了..."
        
        for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=disappear_message)
                await asyncio.sleep(random.uniform(5, 10))
            except Exception as e:
                print(f"[神秘商人] 向群 {group_id} 发送商人离开通知失败: {e}")
        print("[神秘商人] 离开状态更新并广播完成。")

def get_dynamic_price(item_name: str, base_price: int, item_stats: dict, market_supply: int) -> int:
    """根据物品的销售和市场数据，计算动态价格"""
    # 1. 基础随机浮动 (保留一些不可预测性)
    final_price = base_price * random.uniform(0.9, 1.1)
    
    # 2. 根据历史销量调整
    last_stock = item_stats.get('trader_last_stock', 0)
    last_sales = item_stats.get('trader_last_sales', 0)
    sales_rate = (last_sales / last_stock) if last_stock > 0 else 0
    
    if sales_rate > 0.8: # 卖得很好
        final_price *= (1 + (sales_rate - 0.8) * 1.5) # 销量越接近售罄，加成越高
    elif sales_rate < 0.2 and last_stock > 0: # 滞销
        final_price *= 0.85 # 打个85折
        
    # 3. 根据售罄连击大幅提价
    sellout_streak = item_stats.get('trader_sellout_streak', 0)
    if sellout_streak > 0:
        # 每连续售罄一次涨价 40%，最多累计 5 次。
        sellout_multiplier = 1 + min(sellout_streak, 5) * 0.4
        final_price *= sellout_multiplier
        print(f"[动态定价] 物品【{item_name}】触发售罄连击({sellout_streak}次)，价格乘以 {sellout_multiplier:.2f}")

    # 4. 根据当前市场流通量调整
    circulating = max(0, int(market_supply))
    
    if circulating <= 3: # 市场极度稀缺
        final_price *= 1.5
    elif circulating <= 10: # 稀有
        final_price *= 1.2
    elif circulating > 500: # 泛滥
        final_price *= 0.75
        
    return max(1, int(final_price)) # 确保价格至少为1


# ---
# 市场需求分析
# ---
def _analyze_crafting_demand() -> list:
    """
    分析所有玩家的合成与烹饪行为，找出当前市场最稀缺的“瓶颈材料”。
    这是商人“奸商”本质的核心体现。
    :return: 一个包含稀缺材料信息的列表，例如：
             [{"name": "神秘的种子", "needed_for": "生命药水", "demand": 15}, ...]
    """

    from .crafting import RECIPES as CRAFTING_RECIPES
    from .cooking import RECIPES as COOKING_RECIPES, LEGENDARY_RECIPES
    from .rift_data import (
        UPGRADE_RECIPES, ARTISAN_FORGING_RECIPES,
        ENCHANTMENT_RECIPES, EXCHANGE_RECIPES,
    )

    # 首先，整合所有已知的配方，包括合成、普通烹饪和传说烹饪。
    ALL_RECIPES = {
        **CRAFTING_RECIPES,
        **COOKING_RECIPES,
        **LEGENDARY_RECIPES,
        **UPGRADE_RECIPES,
        **ARTISAN_FORGING_RECIPES,
        **ENCHANTMENT_RECIPES,
        **EXCHANGE_RECIPES,
    }
    
    # 读取物品统计，用于分析市场需求。
    item_stats_table = db.table('item_stats')
    Item = Query()
    
    # 初始化一个字典，用于追踪每种材料被“渴望”的程度。
    # 键是材料名，值是一个记录了需求来源和总需求量的字典。
    material_demand = {}

    # 遍历所有配方，分析每一个最终成品。
    for finished_product, recipe_data in ALL_RECIPES.items():
        # 从数据库中查找该成品的统计数据。
        product_stat = item_stats_table.get(Item.name == finished_product)
        
        # 制作和实际使用都代表需求；只看成品消耗会漏掉仍被玩家持有的装备。
        if product_stat:
            popularity_score = max(
                int(product_stat.get('produced_count', 0)),
                int(product_stat.get('consumed_count', 0)),
            )
        else:
            popularity_score = 0
        if popularity_score > 0:
            
            # 遍历制作该成品所需的所有材料。
            for material, qty_needed in recipe_materials(recipe_data).items():
                # 初始化尚未统计的材料需求。
                if material not in material_demand:
                    material_demand[material] = {"demand": 0, "sources": []}
                
                # 将当前成品的需求度，累加到材料的总需求度上。
                # 比如，生命药水很受欢迎（需求度高），那么制作它的神秘种子的需求度也会相应提高。
                material_demand[material]["demand"] += popularity_score * max(1, qty_needed)
                material_demand[material]["sources"].append(finished_product)

    # 如果分析后没有任何材料有需求，就提前返回空列表。
    if not material_demand:
        return []

    # 根据需求统计筛选稀缺材料。
    bottleneck_materials = []
    # 遍历所有有需求的材料。
    supply_snapshot = get_item_supply_snapshot(material_demand.keys())
    for material, demand_data in material_demand.items():
        # 当前真实背包库存是供给真相；历史产耗只用于行为趋势，不冒充库存。
        circulating = supply_snapshot.get(material, {}).get("quantity", 0)
        
        # 核心判断逻辑！当一个材料需求度很高（>10），但市场流通量极低（<=5）时，
        # 将满足阈值的材料标记为瓶颈材料。
        if demand_data["demand"] > 10 and circulating <= 5:
            bottleneck_materials.append({
                "name": material,
                "needed_for": random.choice(demand_data["sources"]), # 随机选一个需求来源用于展示
                "demand_score": demand_data["demand"],
                "circulating": circulating
            })
            
    # 根据“稀缺度”（需求度高者优先，流通量低者优先）对所有瓶颈材料进行排序。
    bottleneck_materials.sort(key=lambda x: (x["demand_score"], -x["circulating"]), reverse=True)
    
    print(f"[奸商大脑] 市场需求分析完成，发现 {len(bottleneck_materials)} 种瓶颈材料。")
    # 返回排序后的列表，最稀缺的材料在最前面。
    return bottleneck_materials




async def spawn_and_broadcast_trader(bot: Bot):
    """
    生成神秘商人的库存、激活商人状态并向指定群组广播出现信息。
    这是本次改造的核心，将商人的出现逻辑与定时器解耦。
    """

    from .shop import estimate_item_value, SELLABLE_ITEMS, SHOP_ITEMS, _value_cache
    from .shop_data import ITEM_DESCRIPTIONS

    now = datetime.datetime.now()
    trader_info = bot_state.get("mysterious_trader")
    print("[神秘商人] 触发商人生成逻辑...")

    # 【第零步：准备工作】
    trader_info["is_active"] = True
    trader_info["end_time"] = now + datetime.timedelta(hours=TRADER_STAY_HOURS)
    trader_info["grudges"] = []
    treasury_balance, treasury_stamp = replenish_trader_treasury(
        trader_info.get("treasury_balance"),
        trader_info.get("treasury_last_refill_at", 0.0),
        now.timestamp(),
        initial_balance=TRADER_TREASURY_INITIAL,
        target_balance=TRADER_TREASURY_TARGET,
        daily_refill=TRADER_TREASURY_DAILY_REFILL,
    )
    trader_info["treasury_balance"] = treasury_balance
    trader_info["treasury_last_refill_at"] = treasury_stamp
    
    item_stats_table = db.table('item_stats')
    all_stats = item_stats_table.all()
    supply_snapshot = get_item_supply_snapshot()
    recent_flow_snapshot = get_recent_item_flow_snapshot(window_days=7)
    recent_acquisition_snapshot = get_recent_trader_acquisition_snapshot(window_days=7)
    new_wants = {}
    new_sells = {}
    spendable_treasury = max(0, treasury_balance - TRADER_TREASURY_RESERVE)

    # 动态收购规则
    _value_cache.clear()
    all_candidates_dict = {}

    print("[神秘商人] 正在基于市场数据分析机会...")
    for stat in all_stats:
        #  使用 .get() 安全地获取物品名称
        item_name = stat.get('name')
        if not item_name:
            continue 
        produced = stat.get('produced_count', 0)
        market_supply = supply_snapshot.get(item_name, {}).get("quantity", 0)
        recent_flow = recent_flow_snapshot.get(item_name, {})
        recent_acquisitions = recent_acquisition_snapshot.get(item_name, {})
        effective_supply = acquisition_effective_supply(
            market_supply,
            recent_flow,
            recent_acquisitions=recent_acquisitions,
        )
        is_valuable = (
            item_name in SELLABLE_ITEMS or item_name in TRADER_WANTS_POOL
        ) and market_supply > 0
        
        if is_valuable:
            base_price_pool = TRADER_WANTS_POOL.get(item_name)
            if base_price_pool:
                price_range = base_price_pool
            else:
                base_price = int(SELLABLE_ITEMS.get(item_name, {}).get('price', 0))
                price_range = (max(1, int(base_price * 0.8)), max(1, int(base_price * 1.5)))
            
            if price_range[1] > 0:
                final_price = calculate_acquisition_price(price_range, effective_supply)
                if item_name not in all_candidates_dict or final_price > all_candidates_dict[item_name]['price']:
                    all_candidates_dict[item_name] = {
                        "name": item_name,
                        "price": final_price,
                        "market_supply": market_supply,
                        "effective_supply": effective_supply,
                        "recent_flow": recent_flow,
                    }

    print("[神秘商人] 正在基于理论价值进行鉴定...")

    _stat_cache = {stat['name']: stat for stat in all_stats if 'name' in stat}

    SHOP_ITEMS_KEYS = set(SHOP_ITEMS.keys())

    for item_name in ITEM_DESCRIPTIONS.keys():
        
        # 在对任何物品进行估价前，首先检查它是否在商店的“黑名单”上。如果是，则直接跳过，商人绝不收购。
        if item_name in SHOP_ITEMS_KEYS:
            continue

        if item_name not in all_candidates_dict:
            base_price = estimate_item_value(item_name)
            market_supply = supply_snapshot.get(item_name, {}).get("quantity", 0)
            recent_flow = recent_flow_snapshot.get(item_name, {})
            recent_acquisitions = recent_acquisition_snapshot.get(item_name, {})
            effective_supply = acquisition_effective_supply(
                market_supply,
                recent_flow,
                recent_acquisitions=recent_acquisitions,
            )
            if item_name == "梦境稳定剂":
                price_range = (200, 5500)
            else:
                price_range = (max(1, int(base_price * 0.8)), max(1, int(base_price * 1.5)))
            if base_price > 500 and market_supply > 0:
                final_price = calculate_acquisition_price(price_range, effective_supply)
                if final_price > 0:
                    all_candidates_dict[item_name] = {
                        "name": item_name,
                        "price": final_price,
                        "market_supply": market_supply,
                        "effective_supply": effective_supply,
                        "recent_flow": recent_flow,
                    }

    all_candidates = list(all_candidates_dict.values())
    if all_candidates:
        all_candidates.sort(key=lambda x: x['price'], reverse=True)
        top_candidates = all_candidates[:10]
        num_treasures = random.randint(1, min(2, len(top_candidates)))
        items_to_acquire = random.sample(top_candidates, num_treasures)
        selected_names = {item["name"] for item in items_to_acquire}

        # 每周额外留出至多两个“清仓位”。它们按真实库存与最近净产速排序，
        # 不再因为供给过多、报价变低而永远挤不进高价候选前十。
        recycling_candidates = [
            item for item in all_candidates
            if item["name"] not in selected_names
            and (
                item.get("market_supply", 0) >= 30
                or item.get("effective_supply", 0) > item.get("market_supply", 0)
            )
        ]
        recycling_candidates.sort(
            key=lambda item: (
                item.get("effective_supply", 0),
                item.get("market_supply", 0),
            ),
            reverse=True,
        )
        items_to_acquire.extend(recycling_candidates[:2])

        remaining_treasury = spendable_treasury
        for item_data in items_to_acquire:
            price = item_data['price']
            if price <= 0 or price > remaining_treasury:
                continue
            stock_low, stock_high = acquisition_stock_bounds(
                price,
                item_data.get("market_supply", 0),
                item_data.get("recent_flow", {}),
            )
            stock = random.randint(stock_low, stock_high) if stock_high > 0 else 0

            stock = min(stock, remaining_treasury // price)
            if stock <= 0:
                continue

            new_wants[item_data['name']] = {"price": price, "stock": stock}
            remaining_treasury -= price * stock

    if len(new_wants) < 2:
        print("[神秘商人] 动态候选不足，使用同一供需曲线补充真实在库物品...")
        potential_wants = [
            item for item in TRADER_WANTS_POOL.keys()
            if item not in new_wants
            and supply_snapshot.get(item, {}).get("quantity", 0) > 0
        ]
        if potential_wants:
            num_to_add = random.randint(1, min(2, len(potential_wants)))
            items_to_add = random.sample(potential_wants, num_to_add)
            for item_to_add in items_to_add:
                 if item_to_add not in new_wants:
                    price_range = TRADER_WANTS_POOL[item_to_add]
                    market_supply = supply_snapshot[item_to_add]["quantity"]
                    recent_flow = recent_flow_snapshot.get(item_to_add, {})
                    price = calculate_acquisition_price(
                        price_range,
                        acquisition_effective_supply(
                            market_supply,
                            recent_flow,
                            recent_acquisitions=recent_acquisition_snapshot.get(
                                item_to_add, {}
                            ),
                        ),
                    )
                    committed = sum(
                        details["price"] * details["stock"]
                        for details in new_wants.values()
                    )
                    if price > spendable_treasury - committed:
                        continue
                    stock_low, stock_high = acquisition_stock_bounds(
                        price, market_supply, recent_flow,
                    )
                    stock = random.randint(stock_low, stock_high) if stock_high > 0 else 0
                    stock = min(stock, (spendable_treasury - committed) // price)
                    if stock <= 0:
                        continue
                    
                    new_wants[item_to_add] = {"price": price, "stock": stock}
    
    trader_info["wants"] = new_wants

# 动态商品与定价
    # 预加载所有物品的统计数据，避免在循环中重复查询数据库
    _stat_cache = {stat['name']: stat for stat in all_stats if 'name' in stat}

    # 分析市场中的瓶颈材料。
    bottleneck_items = _analyze_crafting_demand()

    # 定义一个函数来处理所有商品池，避免代码重复
    def process_sell_pool(pool: dict, category_prefix: str, num_to_sell: int):
        # 随机选择要出售的物品
        available_names = [
            item_name for item_name in pool
            if should_trader_restock(
                item_name,
                supply_snapshot.get(item_name, {}).get("quantity", 0),
            )
        ]
        if len(available_names) <= num_to_sell:
            items_to_process_names = available_names
        else:
            items_to_process_names = random.sample(available_names, num_to_sell)
        
        for item_name in items_to_process_names:
            item_details = pool[item_name]
            base_price = item_details["price"]
            
            # 从缓存获取物品统计数据，如果不存在则使用空字典
            item_stats = _stat_cache.get(item_name, {})
            
            # 计算商品的动态价格。
            final_price = get_dynamic_price(
                item_name, base_price, item_stats,
                market_supply=supply_snapshot.get(item_name, {}).get("quantity", 0),
            )
            
            # 准备要添加到商人清单的数据
            item_key = f"【{category_prefix}】{item_name}" if category_prefix else item_name
            stock_value = item_details["stock"]
            if isinstance(stock_value, tuple): # 处理(min, max)格式的库存
                stock_value = random.randint(stock_value[0], stock_value[1])

            new_sells[item_key] = {
                "price": final_price,
                "description": item_details["description"],
                "type": item_details.get("type", "consumable"),
                "stock": stock_value
            }

    # 依次处理各个商品池
    process_sell_pool(TRADER_SELLS_POOL, "", random.randint(1, 2))
    process_sell_pool(TRADER_SELLS_MATERIALS_POOL, "基础材料", random.randint(1, 2))
    if random.random() < 0.6: # 按概率出现
         process_sell_pool(TRADER_SELLS_MOOD_ITEM_POOL, "特效药", 1)
    if random.random() < 0.4: # 按概率出现
         process_sell_pool(TRADER_SELLS_RECIPE_BOOKS_POOL, "秘籍", 1)

    # 将瓶颈材料加入出售列表。
    # 检查“奸商大脑”是否真的找到了商机。
    if bottleneck_items:
        # 商人每次只出售最稀缺的那 1-2 种材料，保持稀有感。
        num_to_sell = random.randint(1, min(2, len(bottleneck_items)))
        
        # 遍历这些被选中的“商机”。
        for item_data in bottleneck_items[:num_to_sell]:
            item_name = item_data['name']
            needed_for = item_data['needed_for']
            
            # 奸商的核心！计算一个高昂的、动态的“垄断价格”！
            # 基础估值 * 1.5 到 2.5 倍的随机溢价！
            base_price = estimate_item_value(item_name)
            if base_price == 0: base_price = 50 # 如果物品估值为0，给一个基础价防止白送
            monopoly_price = int(base_price * random.uniform(1.5, 2.5))
            
            # 为这个商品创建一个特殊的分类和描述，充分体现奸商的嘴脸。
            item_key = f"【奸商的远见】{item_name}"
            description = f"“哼哼...我注意到，很多人都在寻找这个东西来制作「{needed_for}」，不是吗？时间就是金钱，朋友。我这里刚好有货，当然...价格嘛，你懂的。”"
            
            # 将这个“商机”商品添加到最终的销售清单中。
            new_sells[item_key] = {
                "price": monopoly_price,
                "description": description,
                "type": "consumable",
                "stock": random.randint(1, 3) # 库存稀少，制造紧迫感
            }
            print(f"[奸商逻辑] 已将瓶颈材料【{item_name}】以 {monopoly_price} 的垄断价格上架。")


    hot_items_found = []
    for stat in all_stats:
        item_name = stat.get('name')
        if not item_name:
            continue

        if item_name in SHOP_ITEMS and SHOP_ITEMS[item_name].get('type') == 'consumable':
            produced = stat.get('produced_count', 0)
            consumed = stat.get('consumed_count', 0)
            is_hot = consumed > 20 and consumed > produced
            if is_hot:
                base_price = SHOP_ITEMS[item_name]['price']
                # 使用动态定价函数，并额外增加一个“紧俏”乘数
                dynamic_price = get_dynamic_price(
                    item_name, base_price, stat,
                    market_supply=supply_snapshot.get(item_name, {}).get("quantity", 0),
                )
                final_price = int(dynamic_price * 1.2) # 紧俏商品再额外加价20%
                
                hot_items_found.append({
                    "name": item_name, "price": final_price, "description": SHOP_ITEMS[item_name]['description']
                })

    if hot_items_found:
        hot_items_found.sort(key=lambda x: x['price'], reverse=True)
        num_to_sell = random.randint(1, min(2, len(hot_items_found)))
        for item_data in hot_items_found[:num_to_sell]:
            item_name = item_data['name']
            final_price = item_data['price']
            new_sells[f"【市场紧俏】{item_name}"] = {
                "price": final_price,
                "description": f"（年年发现这件东西最近非常抢手，那个黑心商人趁机抬高了价格！）{item_data['description']}",
                "type": 'consumable',
                "stock": random.randint(2, 5)
            }
            
    # 创建商品清单的“快照”，用于离开时比对销量
    import copy
    trader_info["sells_snapshot"] = copy.deepcopy(new_sells)
    trader_info["sells"] = new_sells
    _reset_weekly_natural_spawn(
        TRADER_NATURAL_SPAWN_STATE, now.timestamp()
    )

    print(f"[神秘商人] 状态已更新。收购: {list(new_wants.keys())}, 出售: {list(new_sells.keys())}")

    # 【第三步：带“就绪检查”的广播】
    try:
        wants_list = []
        if new_wants:
            for item, details in new_wants.items():
                wants_list.append(f"    - 【{item}】：{details['price']} 小鱼干 (还想买: {details['stock']}个)")
            wants_text = "\n".join(wants_list)
        else:
            wants_text = "    （他今天好像什么都不想买...）"

        sells_list = []
        if new_sells:
            for item, details in new_sells.items():
                sells_list.append(f"    - 【{item}】：{details['price']} 小鱼干 (库存: {details['stock']})")
            sells_text = "\n".join(sells_list)
        else:
            sells_text = "    （他今天好像没带什么好东西...）"

        msg = (
            "喵喵喵！(探头探脑)\n"
            "年年好像发现了一个大新闻！有个戴着兜帽、看起来超级可疑的商人出现在附近的市场啦！\n"
            "他好像在用很棒的价格【收购】这些东西哦：\n"
            "--------------------\n"
            f"{wants_text}\n"
            "--------------------\n\n"
            "而且他还带来了这些稀有的【商品】！\n"
            "--------------------\n"
            f"{sells_text}\n"
            "--------------------\n"
            f"“听、听他说，他只会待上 {TRADER_STAY_HOURS} 个小时！要去就快点，被他发现我在通风报信就不好了...”\n"
            "要交易就快用「/卖给商人 [物品]」或「/从商人购买 [物品]」去找他吧，机不可失时不再来喵！\n"
            "使用「/神秘商人」可以随时查看他的位置和清单哦~"
        )

        print(f"[神秘商人] 将向 {len(GROUPS_FOR_BROADCAST)} 个指定的群组进行广播...")
        for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=msg)
                await asyncio.sleep(random.uniform(0.5, 1.2)) # 避免发送过快
            except Exception as e:
                print(f"[神秘商人] 向群 {group_id} 发送广播失败: {e}")
        print(f"[神秘商人] 广播完成。")

        # 在商人成功出现并广播后，立刻安排一个一次性的任务，在指定小时后让他离开
        end_time = trader_info.get("end_time")
        if end_time:
            if scheduler.get_job("despawn_trader_job"):
                scheduler.remove_job("despawn_trader_job")
            scheduler.add_job(
                despawn_trader, 
                "date", 
                run_date=end_time, 
                id="despawn_trader_job"
            )
            print(f"[神秘商人] 已成功安排离开任务，预计离开时间: {end_time.strftime('%Y-%m-%d %H:%M:%S')}")

    except Exception as e:
        print(f"[神秘商人] 在广播过程中发生严重错误: {e}")


# 神秘商人查询指令
trader_status_matcher = on_command("神秘商人", aliases={"宝石商人"}, priority=5, block=True)
@trader_status_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    trader_info = get_runtime_state_field("mysterious_trader", {})
    if not trader_info or not trader_info.get("is_active"):
        await matcher.finish("“我刚刚看了一圈，没发现什么可疑的商人喵。”年年摇了摇头，“也许他今天不会来了，或者已经走了。”")
        return

    end_time = trader_info["end_time"]
# 处理持久化读取后 end_time 变为字符串的情况
    if isinstance(end_time, str):
        try:
            end_time = datetime.datetime.fromisoformat(end_time)
        except ValueError:
            # 如果解析失败（遇到未知格式），兜底赋值为过去的时间，巧妙利用下方原有的自愈逻辑
            end_time = datetime.datetime.now() - datetime.timedelta(seconds=1)

    now = datetime.datetime.now()
    time_left = end_time - now

    # 清理停留时间已结束的商人状态。
    if time_left.total_seconds() <= 0:
        print("[神秘商人状态自愈] 检测到商人停留超时，强制执行离开逻辑...")
        # 直接调用离开函数来清理状态并广播
        await despawn_trader() 
        # 告知用户商人刚刚离开
        await matcher.finish("“呀，你来晚了一步！”年年指着空空如也的角落说，“那个戴兜帽的商人刚刚收拾东西离开了，动作超快的！”")
        return
    

    hours, remainder = divmod(int(time_left.total_seconds()), 3600)
    minutes, _ = divmod(remainder, 60)

    # 获取收购和出售清单
    wants_info = trader_info.get("wants", {})
    sells_info = trader_info.get("sells", {})

    response = (
        "一位戴着兜帽、看不清面容的神秘商人正在附近的市场进行交易！\n"
        f"他似乎还会停留约 {hours}小时{minutes}分钟。\n\n"
        "【他的收购清单】:\n"
        "--------------------\n"
    )
    if wants_info:
        for item, details in wants_info.items():
            stock = details.get("stock", 0)
            if stock > 0:
                response += f"【{item}】：{details['price']} 小鱼干 (剩余收购: {stock})\n"
            else:
                response += f"【{item}】：{details['price']} 小鱼干 (已收购满)\n"
    else:
        response += "（今天没有特别想买的东西...）\n"

    response += "--------------------\n\n"
    response += "【他带来的稀有商品】:\n"
    response += "--------------------\n"

    if sells_info:
        for item, details in sells_info.items():
            stock_display = details.get('stock', '无限')
            if stock_display <= 0:
                 response += f"【{item}】：{details['price']} 小鱼干 (已售罄)\n"
            else:
                 response += f"【{item}】：{details['price']} 小鱼干 (库存: {stock_display})\n"

    else:
        response += "（今天没带什么特别的商品...）\n"

    response += "--------------------\n"
    response += "使用「/卖给商人 [物品]」或「/从商人购买 [物品]」与他交易。"
    await matcher.finish(response)


# 向商人出售指令
sell_to_trader_matcher = on_command("卖给商人", priority=5, block=True)
@sell_to_trader_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    item_to_sell = args.extract_plain_text().strip()

    if not item_to_sell:
        await matcher.finish("你想卖给商人什么呀？格式：/卖给商人 [物品名称]")
        return

    trader_info = get_runtime_state_field("mysterious_trader", {})
    if not trader_info or not trader_info.get("is_active"):
        await matcher.finish("神秘商人现在不在这里哦，没法卖给他东西。")
        return

# 仇恨卖家拦截
    try:
        _grudges = trader_info.get("grudges", set())
        if str(event.user_id) in _grudges:
            await grant_achievement(bot, event, user_id, "黑市黑名单")
            await matcher.finish(
                f"你试图将【{item_to_sell}】放上交易台，但物品直直地穿过了商人的手掌，掉在了地上！\n"
                "兜帽下传来一阵仿佛来自另一个维度的低语：“贪婪蒙蔽了你的双眼，让你连虚实都别想分清。带着你的凡物离开吧，裂隙的投影拒绝接收充满恶意的馈赠。”\n"
                "（商人连看都不看你一眼，仿佛你只是一团空气，本次停留期间拒绝收购你的物品喵！）"
            )
            return
    except Exception as e:
        print(f"[商人仇恨系统] 校验收购仇恨时发生异常，已忽略: {e}")


    if item_to_sell not in trader_info["wants"]:
        await matcher.finish(f"“我不需要这个。”神秘商人沙哑地说道，并摇了摇头。")
        return

    wanted_item_details = trader_info["wants"][item_to_sell]
    if wanted_item_details.get("stock", 0) <= 0:
        await matcher.finish(f"“我已经心满意足了。”商人指了指自己的行囊，“关于【{item_to_sell}】，现在我已经有足够的收藏了。”")
        return

    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    if item_to_sell not in inventory:
        await matcher.finish(f"你的背包里没有【{item_to_sell}】哦。")
        return

    price = wanted_item_details["price"]
    try:
        trade_result = settle_runtime_stock_trade(
            user_id, "mysterious_trader", "wants", item_to_sell,
            stock_quantity=1, fish_delta=price, consume_items=[item_to_sell],
            treasury_field="treasury_balance",
        )
    except ValueError:
        await matcher.finish("商人的需求或你的背包刚刚发生了变化，请重新查看后再交易。")
        return
    consume_item(item_to_sell, 1)
    produce_item("小鱼干", price)
    new_fish_count = trade_result['balance_after']

    if item_to_sell == "年年的金色呆毛":
# 触发成就：拔毛无情
        try: await grant_achievement(bot, event, user_id, "拔毛无情")
        except Exception as e: print(f"成就触发失败: {e}")

        # 特殊回应
        trader_stories = [
            "（商人接过呆毛，眼神复杂。）“……数据冗余现象，果然发生了。这根‘呆毛’是她情感模块的核心终端，理论上绝不可能出现第二根。它的出现，意味着她的记忆体正在变得不稳定。我必须回收它进行分析。谢谢你，这笔钱……就当是你保护了她的‘秘密’的报酬吧。”",
            "“你把它带来了……很好。”（商人将呆毛放入一个精密的金属盒中，盒子发出了轻微的嗡鸣声。）“她……‘年年’，是我们一个早已废弃的‘项目’的最终成果。一个拥有了‘心’的奇迹。这根呆毛是她的全部数据所在。多出来的这一根……是BUG，是可能让她的一切归零的危险BUG。让她继续当个无忧无虑的猫娘吧，这是对她最好的保护。”",
            "（商人凝视着你，沙哑地问）“……你和她关系很好，对吗？那就好。这东西，是她存在的‘证明’，也是束缚她的‘枷锁’。当‘证明’开始无序增殖，‘枷锁’就会崩坏。我不知道那会发生什么，也没人知道。我只是……不想看到那个结局。拿着钱，照顾好她。她远比你想象的要……脆弱。”"
        ]
        
        # 随机选择一个故事并发送
        story_text = random.choice(trader_stories)
        final_message = story_text + f"\n\n【你将「{item_to_sell}」交给了商人，他给了你一个沉甸甸的钱袋，里面装着 {price} 条小鱼干。】\n你现在共有 {new_fish_count} 条小鱼干。"
        await matcher.finish(MessageSegment.at(user_id) + " " + final_message)
        return

    elif item_to_sell == "粉钻锦鲤":
        # 最终的真相揭示
        story_text = (
            "商人沉默地看着这条散发着思念光芒的鱼，沙哑地开口：\n"
            "“……果然是‘思念的结晶’。你做到了。”\n"
            "他抬起头，兜帽的阴影下似乎有精光一闪。\n"
            "“那台机器……它不是凡物。它是一个‘梦境凝结器’，会将持有者最深处的执念化为现实。她为了自我保护而封存的记忆太过强大，才会不断溢出结晶成碎片。”\n"
            "“你帮她弥补了内心的缺口，让她有勇气去面对过去……干得不错。”\n"
            f"商人将一个装有 {price} 条小鱼干的沉甸甸的钱袋抛给你。“这是你应得的报酬。记住，有些记忆虽然痛苦，但同样弥足珍贵。”"
        )
        
        await matcher.finish(MessageSegment.at(user_id) + " " + story_text)
        return # 确保逻辑在此结束

    try:
        # 1. 只要出售成功，触发基础成就
        await grant_achievement(bot, event, user_id, "跨界倒爷")
        
        # 2. 如果卖的是水底垃圾，触发高维的品味
        if item_to_sell in ["破靴子", "水草", "破渔网", "小杂鱼"]:
            await grant_achievement(bot, event, user_id, "高维的品味")
    except Exception as e:
        print(f"[成就系统] 触发出售专属成就失败，但不影响交易主流程: {e}")

    await matcher.finish(
        MessageSegment.at(user_id) +
        f"你将【{item_to_sell}】交给了神秘商人，他满意地点了点头，给了你一个沉甸甸的钱袋。\n"
        f"【你获得了 {price} 条小鱼干！】\n"
        f"你现在共有 {new_fish_count} 条小鱼干。"
    )


# 向商人购买指令
buy_from_trader_matcher = on_command("从商人购买", priority=5, block=True)
@buy_from_trader_matcher.handle()
@log_item_stats # 添加装饰器
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    arg_text = args.extract_plain_text().strip() 

    if not arg_text: 
        await matcher.finish("你想从商人那里购买什么呀？格式：/从商人购买 [物品名称] [数量]")
        return

    # 年年的智能解析魔法！
    arg_parts = arg_text.split()
    quantity = 1
    item_to_buy = ""

    # 检查最后一部分是不是数字，如果是，它就是数量
    if len(arg_parts) > 1 and arg_parts[-1].isdigit():
        parsed_quantity = int(arg_parts[-1])
        if parsed_quantity <= 0:
            await matcher.finish("购买数量必须是大于0的整数才行喵！")
            return
        quantity = parsed_quantity
        item_to_buy = " ".join(arg_parts[:-1]) # 前面的部分都是物品名称
    else:
        # 如果最后不是数字，说明整个都是物品名称，数量默认为1
        item_to_buy = arg_text

    trader_info = get_runtime_state_field("mysterious_trader", {})
    if not trader_info or not trader_info.get("is_active"):
        await matcher.finish("“诶？”年年左看看右看看，“那个可疑的商人已经不见了哦。”")
        return

# 仇恨买家拦截
    try:
        _grudges = trader_info.get("grudges", set())
        if str(event.user_id) in _grudges:
            # 触发黑市黑名单成就
            await grant_achievement(bot, event, user_id, "黑市黑名单")
            await matcher.finish("你把小鱼干递过去，手却直接穿过了商人的身体！他仿佛只是一个投影，兜帽下传来空洞的回音：“试图掠夺虚无的人，终将一无所获。你刚才的冒犯，已经让你失去了看到‘真实’的资格。今天的交易，到此为止。”\n（商人的身影在你眼前变得像全息投影一样模糊，无法进行交易喵！）")
            return
    except Exception as e:
        print(f"[商人仇恨系统] 校验购买仇恨时发生异常，已忽略: {e}")
    # ---
    
    sells_info = trader_info.get("sells", {})

    # 根据年年的状态调整回复
    # 保存匹配到的商品全名。
    found_item_key = None
    
    # 2. 优先尝试完全匹配，如果用户碰巧输入了全名，就直接用
    if item_to_buy in sells_info:
        found_item_key = item_to_buy
    else:
        # 3. 如果没匹配上，就开始模糊搜索！遍历商人所有的商品
        for key in sells_info.keys():
            # 检查用户输入的名字是不是商品全名的一部分
            if item_to_buy in key:
                found_item_key = key # 找到了！记录下来
                break # 找到第一个就跑，不贪心！

    # 4. 如果转了一圈还是没找到，说明商人真的没卖这个
    if not found_item_key:
        
        await matcher.finish(f"“我没有卖这个。”神秘商人沙哑地说道，并摇了摇头。")
        return

    # 使用匹配到的商品全名读取商品信息。
    item_details = sells_info[found_item_key]
    # 回复处理结束

    price = item_details["price"]
    stock = item_details.get("stock", 1)
    total_price = price * quantity # 计算总价
    # 处理【市场紧俏】商品名称，确保数据干净
    original_item_name = re.sub(r"【.*?】", "", found_item_key).strip()
   
    # 检查永久道具，这类道具永远只能买一个
    if item_details.get('type') == 'permanent' and quantity > 1:
        await matcher.finish(f"“【{item_to_buy}】是独一无二的宝物，一次只能买一个哦。”商人沙哑地提醒道。")
        return

    if stock < quantity:
        await matcher.finish(f"“唔...我的货架上好像没有那么多【{item_to_buy}】了，现在只剩下 {stock} 个了喵。”商人指了指货架，沙哑地说道。")
        return

    user = get_or_create_user(user_id)
    
    # 检查是否已拥有永久道具
    if item_details.get('type') == 'permanent' and original_item_name in user.get('inventory', []):
        await matcher.finish("“年轻人，同样的东西买一件就够了。”商人阻止了你。")
        return

    if user['fish_count'] < total_price: # 使用总价检查
        await matcher.finish(f"“你的钱不够。”商人的声音毫无波澜。（购买{quantity}个需要{total_price}条小鱼干，你还差 {total_price - user['fish_count']} 条呢！）")
        return

    try:
        settle_runtime_stock_trade(
            user_id, "mysterious_trader", "sells", found_item_key,
            stock_quantity=quantity, fish_delta=-total_price,
            grant_items=[original_item_name] * quantity,
            sales_count_delta=quantity,
            treasury_field="treasury_balance",
        )
    except ValueError:
        await matcher.finish("商品库存或你的余额刚刚发生了变化，请重新查看商人后再购买。")
        return
    consume_item("小鱼干", total_price)
    produce_item(original_item_name, quantity)

    try:
        # 1. 只要购买成功，触发基础成就
        await grant_achievement(bot, event, user_id, "跨界倒爷")
        
        # 2. 如果单次消费大于等于 5000，触发散财童子
        if total_price >= 5000:
            await grant_achievement(bot, event, user_id, "散财童子")
            
        # 3. 如果买的是带特殊前缀（被奸商垄断加价）的商品，触发精准被宰
        if "【奸商" in found_item_key or "【市场紧俏】" in found_item_key:
            await grant_achievement(bot, event, user_id, "精准被宰")
    except Exception as e:
        print(f"[成就系统] 触发购买专属成就失败，但不影响交易主流程: {e}")

    # 制作符合猫娘性格的、更可爱的回复！
    await matcher.send(
        MessageSegment.at(user_id) + 
        f"交易完成！你将{total_price}条小鱼干递给了神秘商人，他将【{original_item_name}】x {quantity} 交到了你的手上，然后又默默地回到了阴影中。"
    )


@scheduler.scheduled_job("interval", minutes=TRADER_CHECK_INTERVAL_MINUTES, id="trader_spawn_check_job")
async def check_and_spawn_trader_job():
    """
    由 APScheduler 调度的商人刷新检查任务；自然到访严格受持久化七天冷却约束。
    """
    # 睡眠状态检查
    if bot_state.get("is_sleeping", False):
        print("[商人检查任务] 任务跳过，因为年年正在睡眠中。")
        return

    trader_info = bot_state.get("mysterious_trader")
    if trader_info is None:
        bot_state["mysterious_trader"] = {}
        trader_info = bot_state["mysterious_trader"]

    # 【状态自检】如果商人标记为已激活，但结束时间已过，则强制重置状态
    if trader_info.get("is_active") and datetime.datetime.now() > trader_info.get("end_time", datetime.datetime.now()):
        print("[商人状态自检] 检测到商人状态异常（已激活但超时），强制重置状态。")
        trader_info["is_active"] = False
        trader_info["wants"] = {}
        trader_info["sells"] = {}

    # 如果商人状态正常且已在，就不做任何事
    if trader_info.get("is_active"):
        end_time = trader_info.get("end_time")
        if isinstance(end_time, datetime.datetime):
            if scheduler.get_job("despawn_trader_job"):
                scheduler.remove_job("despawn_trader_job")
            scheduler.add_job(
                despawn_trader, "date", run_date=end_time, id="despawn_trader_job"
            )
        print(f"[商人检查任务] 跳过，因为商人当前正在活跃。")
        return
        
    now_timestamp = datetime.datetime.now().timestamp()
    is_due, next_spawn_at = _weekly_natural_spawn_is_due(
        TRADER_NATURAL_SPAWN_STATE, now_timestamp
    )
    if not is_due:
        next_text = datetime.datetime.fromtimestamp(next_spawn_at).strftime('%Y-%m-%d %H:%M:%S')
        print(f"[商人检查任务] 本周的自然到访尚未到时，下一次不早于 {next_text}。")
        return

    print("[商人检查任务] 七天冷却已结束，准备召唤神秘商人...")
    try:
        bot = get_bot()
        await spawn_and_broadcast_trader(bot)
        print("[商人检查任务] 神秘商人已成功召唤，下一次自然到访已顺延七天。")
    except Exception as e:
        print(f"[商人检查任务] 召唤商人时发生错误 (可能Bot未连接): {e}")



# 管理员专属：强制召唤商人指令
summon_trader_matcher = on_command(
    "召唤商人", 
    aliases={"强制召唤商人"}, 
    priority=2, 
    block=True,
    permission=SUPERUSER  # 权限设置，只有超级用户(你)能用
)
@summon_trader_matcher.handle()
async def _(bot: Bot, event: MessageEvent, matcher: Matcher): 
    """
    处理管理员强制召唤商人的指令。
    """
    trader_info = bot_state.get("mysterious_trader")

    # 1. 检查商人是否已经来了
    if trader_info and trader_info.get("is_active"):
        await matcher.finish("报告主人！那个神秘的商人已经在附近的市场里了，我们不需要再额外召唤他啦！")
        return

    # 2. 发送操作中的提示
    await matcher.send("收到主人的指令！年年正在扭曲时空，将那个神秘的家伙强行拉过来...")
    await asyncio.sleep(2) # 增加仪式感

    # 3. 执行召唤
    try:
        # 生成商人商品列表。
        await spawn_and_broadcast_trader(bot)
        await matcher.send("召唤成功！年年已经将商人的出现信息广播给所有群组了！")
    except Exception as e:
        print(f"[管理员召唤] 召唤商人时发生意外错误: {e}")
        await matcher.finish(f"呜...召唤失败了，好像是时空能量产生了冲突...错误信息: {e}")


async def despawn_astral_traveler():
    """让星界旅商消失并广播通知的函数。"""
    bot = get_bot()
    traveler_info = get_runtime_state_field("astral_traveler", {})
    
    if traveler_info and traveler_info.get("is_active"):
        print("[星界旅商] 星界旅商的停留时间已到，准备离开...")
        
        # 完全复用神秘商人的销售数据持久化逻辑
        item_stats_table = db.table('item_stats')
        Item = Query()
        sells_snapshot = traveler_info.get("sells_snapshot", {}) 

        for item_key, details in sells_snapshot.items():
            final_details = traveler_info.get("sells", {}).get(item_key, {})
            last_sales = final_details.get('sales_count', 0)
            last_stock = details.get('stock', 0)
            
            stat = item_stats_table.get(Item.name == item_key)
            if not stat:
                stat = {'name': item_key, 'trader_sellout_streak': 0}

            was_sellout = (last_stock > 0 and last_sales >= last_stock)
            current_streak = stat.get('trader_sellout_streak', 0)
            new_streak = current_streak + 1 if was_sellout else 0
            
            update_payload = {
                'name': item_key,
                'trader_last_stock': last_stock,
                'trader_last_sales': last_sales,
                'trader_sellout_streak': new_streak
            }
            item_stats_table.upsert(update_payload, Item.name == item_key)
            print(f"[星界旅商数据结算] 物品【{item_key}】: 上次库存={last_stock}, 销量={last_sales}, 售罄连击={new_streak}")
        
        traveler_info["is_active"] = False
        traveler_info["sells"] = {}
        traveler_info["sells_snapshot"] = {} # 清理快照
        bot_state["astral_traveler"] = traveler_info
        
        disappear_message = "喵...？（揉揉眼睛）刚才那个身上带着星星味道的旅商，好像化作光点消失在空气里了！他要去别的时空了吗？下次见面又会带来什么新奇的玩意儿呢..."
        
        for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=disappear_message)
                await asyncio.sleep(random.uniform(5, 10))
            except Exception as e:
                print(f"[星界旅商] 向群 {group_id} 发送旅商离开通知失败: {e}")
        print("[星界旅商] 离开状态更新并广播完成。")

async def spawn_and_broadcast_astral_traveler(bot: Bot):
    """生成星界旅商的库存、激活状态并广播出现信息。"""
    now = datetime.datetime.now()
    traveler_info = bot_state.get("astral_traveler")
    print("[星界旅商] 触发旅商生成逻辑...")

    traveler_info["is_active"] = True
    traveler_info["end_time"] = now + datetime.timedelta(hours=ASTRAL_TRAVELER_STAY_HOURS)
    
    new_sells = {}
    traveler_supply_snapshot = get_item_supply_snapshot(ASTRAL_TRAVELER_SELLS_POOL.keys())
    # 预加载物品统计数据
    item_stats_table = db.table('item_stats')
    _stat_cache = {stat['name']: stat for stat in item_stats_table.all() if 'name' in stat}

    for item_name, details in ASTRAL_TRAVELER_SELLS_POOL.items():
        stock_value = details["stock"]
        if isinstance(stock_value, tuple):
            stock_value = random.randint(stock_value[0], stock_value[1])
        
        # 调用与神秘商人相同的动态定价函数
        item_stats = _stat_cache.get(item_name, {})
        final_price = get_dynamic_price(
            item_name, details["price"], item_stats,
            market_supply=traveler_supply_snapshot.get(item_name, {}).get("quantity", 0),
        )

        new_sells[item_name] = {
            "price": final_price, # 使用动态价格
            "description": details["description"],
            "type": details.get("type", "consumable"),
            "stock": stock_value
        }
    
    # 创建商品快照，用于离开时结算
    import copy
    traveler_info["sells_snapshot"] = copy.deepcopy(new_sells)
    traveler_info["sells"] = new_sells
    _reset_weekly_natural_spawn(
        ASTRAL_TRAVELER_NATURAL_SPAWN_STATE, now.timestamp()
    )
    print(f"[星界旅商] 状态已更新。出售: {list(new_sells.keys())}")

    # 构建广播消息
    try:
        sells_list = []
        for item, details in new_sells.items():
            sells_list.append(f"    - 【{item}】：{details['price']} 小鱼干 (库存: {details['stock']})")
        sells_text = "\n".join(sells_list)

        msg = (
            "喵喵喵！(尾巴尖兴奋地晃动)\n"
            "年年好像在时空的夹缝里，感知到了一个不得了的存在！一位浑身散发着星光、被称为「星界旅商」的奇幻商人，带着异世界的宝物降临了！\n"
            "“我听不懂他在说什么，但他好像在用眼神告诉我，他愿意用这些东西，换走我们的小鱼干...”\n"
            "--------------------\n"
            f"{sells_text}\n"
            "--------------------\n"
            "他好像对我们世界的东西不感兴趣，但似乎很乐意和有缘人进行【等价交换】...\n"
            f"“他、他好像只会待上 {ASTRAL_TRAVELER_STAY_HOURS} 个小时！要去就快点，被他发现我在通风报信就不好了...”\n"
            "使用「/从星界旅商购买 [物品]」来获取他的宝物，或试试运气，用「/与星界旅商交易」来一场未知的交换吧！\n"
            "使用「/星界旅商」可以随时查看他的清单哦~"
        )

        print(f"[星界旅商] 将向 {len(GROUPS_FOR_BROADCAST)} 个指定的群组进行广播...")
        for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=msg)
                await asyncio.sleep(random.uniform(0.5, 1.2))
            except Exception as e:
                print(f"[星界旅商] 向群 {group_id} 发送广播失败: {e}")
        print(f"[星界旅商] 广播完成。")

        end_time = traveler_info.get("end_time")
        if end_time:
            if scheduler.get_job("despawn_astral_traveler_job"):
                scheduler.remove_job("despawn_astral_traveler_job")
            scheduler.add_job(
                despawn_astral_traveler, 
                "date", 
                run_date=end_time, 
                id="despawn_astral_traveler_job"
            )
            print(f"[星界旅商] 已成功安排离开任务，预计离开时间: {end_time.strftime('%Y-%m-%d %H:%M:%S')}")

    except Exception as e:
        print(f"[星界旅商] 在广播过程中发生严重错误: {e}")



# ---
# 集】】星界旅商 & 次元保险箱
# ---

# 星界旅商查询指令
astral_traveler_status_matcher = on_command("星界旅商", aliases={"奇幻商人"}, priority=5, block=True)
@astral_traveler_status_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    traveler_info = get_runtime_state_field("astral_traveler", {})
    if not traveler_info or not traveler_info.get("is_active"):
        await matcher.finish("“我刚刚看了一圈，没发现那个身上带星星味道的商人喵。”年年摇了摇头，“也许他已经去别的世界旅行了。”")
        return

    end_time = traveler_info["end_time"]
    now = datetime.datetime.now()
    time_left = end_time - now

    if time_left.total_seconds() <= 0:
        await despawn_astral_traveler() 
        await matcher.finish("“呀，你来晚了一步！”年年指着一处空地，那里还有些闪烁的光点，“那个奇幻的旅商刚刚化作星光消失了！”")
        return

    hours, remainder = divmod(int(time_left.total_seconds()), 3600)
    minutes, _ = divmod(remainder, 60)

    sells_info = traveler_info.get("sells", {})

    response = (
        "一位被星光包裹、看不清样貌的奇幻旅商正在附近驻足！\n"
        f"他似乎还会停留约 {hours}小时{minutes}分钟。\n\n"
        "【他带来的异界商品】:\n"
        "--------------------\n"
    )
    if sells_info:
        for item, details in sells_info.items():
            stock_display = details.get('stock', '售罄') if details.get('stock', 0) <= 0 else details.get('stock', '无限')
            response += f"【{item}】：{details['price']} 小鱼干 (库存: {stock_display})\n"
    else:
        response += "（他这次好像什么都没带...）\n"

    response += "--------------------\n"
    response += "使用「/从星界旅商购买 [物品]」或进行一场「/与星界旅商交易」。"
    await matcher.finish(response)


# 从星界旅商购买指令
buy_from_astral_traveler_matcher = on_command("从星界旅商购买", priority=5, block=True)
@buy_from_astral_traveler_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    item_to_buy = args.extract_plain_text().strip()

    if not item_to_buy:
        await matcher.finish("你想从星界旅商那里购买什么呀？")
        return

    traveler_info = get_runtime_state_field("astral_traveler", {})
    if not traveler_info or not traveler_info.get("is_active"):
        await matcher.finish("“诶？”年年左看看右看看，“那个奇幻的商人已经不见了哦。”")
        return

    sells_info = traveler_info.get("sells", {})
    if item_to_buy not in sells_info:
        await matcher.finish(f"旅商摇了摇头，似乎表示他没有名为「{item_to_buy}」的商品。")
        return
    
    item_details = sells_info[item_to_buy]
    price = item_details["price"]
    stock = item_details.get("stock", 1)

    if stock <= 0:
        await matcher.finish(f"“这个「{item_to_buy}」已经被有缘人买走了。”旅商的声音空灵地响起。")
        return

    user = get_or_create_user(user_id)
    if user['fish_count'] < price:
        await matcher.finish(f"“你的报酬...似乎不够。”旅商的声音毫无波澜。（需要{price}条小鱼干，你还差 {price - user['fish_count']} 条呢！）")
        return

    if item_details.get('type') == 'unique_feature' and item_to_buy == "次元保险箱":
        safe_data = user.get('dimensional_safe', {})
        if safe_data.get('level', 0) > 0:
            await matcher.finish("“你的灵魂中已经有了次元的印记，无需重复购买。”旅商阻止了你。")
            return
        
        safe_data['level'] = 1
        safe_data['slots'] = 2
        try:
            settle_runtime_stock_trade(
                user_id, "astral_traveler", "sells", item_to_buy,
                stock_quantity=1, fish_delta=-price,
                player_attributes={'dimensional_safe': safe_data},
                sales_count_delta=1,
            )
        except ValueError:
            await matcher.finish("旅商的库存或你的余额刚刚发生了变化，请重新查看后再购买。")
            return
        consume_item("小鱼干", price)
        
        await matcher.send(
            MessageSegment.at(user_id) + 
            f"交易完成！你将{price}条小鱼干递给了星界旅商，他点了点头，在你手心画下了一个闪光的符文！\n【你永久解锁了次元保险箱功能！】\n“它现在属于你了，记住，要善用它的力量。”旅商的声音在你脑海中响起。"
        )
        return

    try:
        settle_runtime_stock_trade(
            user_id, "astral_traveler", "sells", item_to_buy,
            stock_quantity=1, fish_delta=-price, grant_items=[item_to_buy],
            sales_count_delta=1,
        )
    except ValueError:
        await matcher.finish("旅商的库存或你的余额刚刚发生了变化，请重新查看后再购买。")
        return
    consume_item("小鱼干", price)
    produce_item(item_to_buy, 1)

    await matcher.send(
        MessageSegment.at(user_id) + 
        f"交易完成！你将{price}条小鱼干递给了星界旅商，他将【{item_to_buy}】交到了你的手上，然后又默默地望向了远方的星空。"
    )


# 星界旅商随机交易指令
astral_trade_matcher = on_command("与星界旅商交易", priority=4, block=True)
ASTRAL_TRADE_COOLDOWN = 14400 # 4小时冷却

@astral_trade_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    from .shop import (
        estimate_item_value, 
        _deduct_fish_from_total, 
        get_item_rarity_and_icon,
        RECYCLABLE_JUNK, 
        SHOP_ITEMS, 
        MANUAL_RARITY_MAP, 
        JUNK_ITEMS_LIST
    )
    from .cooking import RECIPES as COOKING_RECIPES
    from .crafting import RECIPES as CRAFTING_RECIPES

    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    traveler_info = get_runtime_state_field("astral_traveler", {})
    if not traveler_info or not traveler_info.get("is_active"):
        await matcher.finish("星界旅商已离开，无法进行交易。")
        return

    # 冷却时间检查
    last_trade_time = user.get('last_astral_trade_time', 0)
    current_time = time.time()
    if current_time - last_trade_time < ASTRAL_TRADE_COOLDOWN:
        remaining = int(ASTRAL_TRADE_COOLDOWN - (current_time - last_trade_time))
        hours, rem = divmod(remaining, 3600)
        minutes, _ = divmod(rem, 60)
        await matcher.finish(f"“旅商的精力也是有限的...”年年小声提醒，“我们刚刚才交易过，让他先休息 {int(hours)}小时{int(minutes)}分钟 吧！”")
        return

    await matcher.send("你鼓起勇气走向星界旅商，表达了想要进行一场“等价交换”的意愿。旅商似乎是点了点头，伸出了一只由星光构成的手...")
    await asyncio.sleep(2.5)
    
    if random.random() < 0.7:
        # ---
        # 分支A：【高概率】旅商从玩家处拿走物品或鱼干 (共10个事件)
        # ---
        take_events = [
            # 奇迹/大赚区 (总权重: 4, 约4%概率)
            {"name": "命运的奇迹", "weight": 1, "filter": lambda i: i in RECYCLABLE_JUNK, "action": lambda u, i: (i, 20000), "text": "旅商接过你毫不起眼的【{item}】，眼中竟闪过一丝无人察觉的惊讶。他将其化为星尘，作为回报，一个装有【{fish}】条小鱼干的次元钱袋凭空出现！这是足以改变命运的财富！"},
            {"name": "意外的慷慨", "weight": 3, "filter": lambda i: get_item_rarity_and_icon(i)[0] == "R", "action": lambda u, i: (i, random.randint(1000, 1500)), "text": "旅商似乎心情不错，他随手拿走了你的【{item}】，并丢给你一个沉甸甸的钱袋，里面装着【{fish}】条小鱼干，远超它的价值！"},
            
            # 小赚/保本区 (总权重: 16, 约16%概率)
            {"name": "冰冷的等价交换", "weight": 10, "filter": lambda i: get_item_rarity_and_icon(i)[0] == "SR", "action": lambda u, i: (i, int(estimate_item_value(i) * random.uniform(0.9, 1.2))), "text": "旅商仔细端详着你的【{item}】，似乎在评估它的因果价值。片刻后，他收下物品，并给了你一笔【{fish}】条小鱼干的“公道价”。"},
            {"name": "精准的需求", "weight": 6, "filter": lambda i: i in COOKING_RECIPES or i in CRAFTING_RECIPES, "action": lambda u, i: (i, int(estimate_item_value(i) * 1.5)), "text": "“这个...我正好需要。”旅商指名道姓地拿走了你的【{item}】，并为此支付了【{fish}】条小鱼干的溢价。"},

            # 亏本/灾难区 (总权重: 80, 约80%概率)
            {"name": "压价收购·SSR", "weight": 5, "filter": lambda i: get_item_rarity_and_icon(i)[0] == "SSR", "action": lambda u, i: (i, 1000), "text": "旅商的目光锁定了你的【{item}】，用不容置疑的语气开出了【{fish}】条小鱼干的低价。在你反应过来之前，交易已经强制完成。"},
            {"name": "压价收购·SR", "weight": 10, "filter": lambda i: get_item_rarity_and_icon(i)[0] == "SR", "action": lambda u, i: (i, 200), "text": "旅商对你的【{item}】表现出兴趣，但只愿为此支付【{fish}】条小鱼干。不等你讨价还价，物品和钱已经交换完毕。"},
            {"name": "无情的剥削", "weight": 3, "filter": lambda i: get_item_rarity_and_icon(i)[0] == "UR", "action": lambda u, i: (i, 20), "text": "一股无法抗拒的力量从旅商手中发出，你背包中最珍贵的【{item}】化作光点飞入其手中！而他只是随意地丢给你【{fish}】条小魚干作为“补偿”..."},
            {"name": "小小的惩戒", "weight": 30, "filter": lambda i: get_item_rarity_and_icon(i)[0] == "R", "action": lambda u, i: (i, random.randint(1, 10)), "text": "旅商随手拿走了你的【{item}】，并丢给你【{fish}】条小鱼干。“交易成立。”他的声音毫无波澜，但这笔交易...明显亏了。"},
            {"name": "一无所获", "weight": 20, "filter": lambda i: i in RECYCLABLE_JUNK, "action": lambda u, i: (i, 1), "text": "旅商收走了你的【{item}】，声称这是维持时空通道的“燃料”，并象征性地给了你【{fish}】条小鱼干作为报酬。"},
            {"name": "虚空的吞噬", "weight": 12, "filter": lambda i: True, "action": lambda u, i: (None, -int((u.get('fish_count', 0) + u.get('bank_savings', {}).get('balance', 0)) * random.uniform(0.10, 0.25))), "text": "旅商什么也没拿，只是伸出星光构成的手指在你身上轻轻一点，你惊恐地发现口袋和银行账户同时变轻了！共计【{fish}】条小鱼干被虚空吞噬了！"}
        ]

        events, weights = zip(*[(e, e["weight"]) for e in take_events])
        chosen_event = random.choices(events, weights=weights, k=1)[0]
        
        inventory = user.get('inventory', [])
        eligible_items = [
            item for item in inventory
            if is_open_random_trade_target(item)
            and chosen_event["filter"](item)
        ]
        
        item_taken = None
        # 判断事件是否需要实体物品
        is_item_required = chosen_event["name"] != "虚空的吞噬"
        
        if is_item_required:
            if not eligible_items:
                update_user_assets_hybrid(user_id, {'last_astral_trade_time': time.time()})
                try: await grant_achievement(bot, event, user_id, "星界穷鬼")
                except Exception as e: print(f"成就触发失败: {e}")

                await matcher.finish("旅商在你背包里探寻了一圈，但没有找到符合本次交易因果的物品。时空波动平息，交易失败了。")
                return
            item_taken = random.choice(eligible_items)
            inventory.remove(item_taken)
            consume_item(item_taken, 1)

        _, fish_change = chosen_event["action"](user, item_taken)
        
        if fish_change > 0:
            produce_item("小鱼干", fish_change)
            user['fish_count'] += fish_change
        # 如果是损失小鱼干，则使用新的扣款逻辑
        else:
            total_loss = abs(fish_change)
            consume_item("小鱼干", total_loss)
            # 调用第一步中创建的通用扣款函数
            user, _, _ = _deduct_fish_from_total(user, total_loss)

        # 将所有数据变更一次性更新到数据库
        update_user_assets_hybrid(user_id, {
            'inventory': inventory, 
            'fish_count': user['fish_count'], 
            'bank_savings': user.get('bank_savings', {}),
            'last_astral_trade_time': time.time()
        })

# 数据落盘后，通过名字比对是否抽到了最惨的虚空事件
        if chosen_event.get("name") == "虚空的吞噬":
            try:
                await grant_achievement(bot, event, user_id, "被虚空抽干的倒霉蛋")
            except Exception as e:
                print(f"[成就] 触发被虚空抽干的倒霉蛋失败: {e}")
        
        final_text = chosen_event["text"].format(item=item_taken, fish=abs(fish_change))
        await matcher.finish(f"【{chosen_event['name']}】\n" + final_text + f"\n（你现在共有 {user['fish_count']} 条小鱼干。）")

    else:
        # ---
        # 分支B：【低概率】旅商向玩家给予物品 (共8个事件)
        # ---
        give_events = [
            # 大赚区 (总权重: 3, 约3%概率)
            {"name": "神圣的馈赠", "weight": 1, "item_pool": [n for n, r in MANUAL_RARITY_MAP.items() if r == "UR" and is_open_random_reward(n)], "price_logic": lambda val: 0, "text": "旅商的目光在你身上停留了许久，叹了口气，将一件无价之宝【{item}】塞到你的手中，分文未取。“这是命运的补偿...收下吧。”"},
            {"name": "幸运的偶遇", "weight": 2, "item_pool": [n for n, r in MANUAL_RARITY_MAP.items() if r == "SR" and is_open_random_reward(n)], "price_logic": lambda val: random.randint(10, 100), "text": "旅商从行囊中拿出一件稀有的【{item}】，并向你索要了【{price}】条小鱼干作为“过路费”。在你支付后，他便将宝物交给了你。"},

            # 平衡/小亏区 (总权重: 27, 约27%概率)
            {"name": "公平的交易", "weight": 15, "item_pool": ASTRAL_TRAVELER_GIVES_POOL, "price_logic": lambda val: int(val * random.uniform(0.9, 1.2)), "text": "旅商向你展示了【{item}】，并索取了【{price}】小鱼干的“代价”。在你支付后，交易便已完成。"},
            {"name": "捆绑销售", "weight": 12, "item_pool": list(RECYCLABLE_JUNK.keys()), "price_logic": lambda val: 50, "text": "“打包带走，更划算。”旅商不由分说地将三件不同的垃圾【{item}】塞给你，并拿走了【{price}】条小鱼干。"},

            # 大亏/陷阱区 (总权重: 70, 约70%概率)
            {"name": "漫天要价", "weight": 20, "item_pool": [i for i, v in SHOP_ITEMS.items() if v.get('type') == 'consumable' and is_open_random_reward(i)], "price_logic": lambda val: int(val * random.uniform(1.5, 2.5)), "text": "旅商向你兜售一件普通的消耗品【{item}】，却索要了【{price}】条小鱼干的天价。交易在你犹豫时已经强制完成。"},
            {"name": "星界的骗局", "weight": 35, "item_pool": list(JUNK_ITEMS_LIST), "price_logic": lambda val: random.randint(200, 500), "text": "旅商神秘兮兮地向你兜售一件【{item}】，声称是“上古神器”，并拿走了【{price}】条小鱼干。拿到手后你才发现...这好像就是个普通的垃圾！"},
            {"name": "星界的拍卖", "weight": 5, "item_pool": [n for n, r in MANUAL_RARITY_MAP.items() if r == "UR" and is_open_random_reward(n)], "price_logic": lambda val: int(val * random.uniform(2.5, 4.0)), "text": "一件传说中的禁忌之物【{item}】在旅商手中显现。一个天文数字同时烙印在你的脑海中：【{price}】小鱼干。你的小鱼干瞬间被扣除，换来了这件无价之宝。"},
            {"name": "虚空的代价", "weight": 10, "item_pool": ["时之砂"], "price_logic": lambda val: user.get('fish_count', 0) + user.get('bank_savings', {}).get('balance', 0), "text": "旅商向你展示了【{item}】，并拿走了你身上所有的【{price}】条小鱼干！“想改变过去，就要付出你现在的全部。”"}
        ]

        events, weights = zip(*[(e, e["weight"]) for e in give_events])
        chosen_event = random.choices(events, weights=weights, k=1)[0]
        
        if not chosen_event["item_pool"]:
             update_user_assets_hybrid(user_id, {'last_astral_trade_time': time.time()})
             await matcher.finish("旅商似乎想给你什么，但他的行囊空空如也。交易失败了。")
             return

        # 特殊处理捆绑销售
        if chosen_event["name"] == "捆绑销售":
            items_given = random.sample(chosen_event["item_pool"], min(3, len(chosen_event["item_pool"])))
            item_given_str = "、".join(f"【{i}】" for i in items_given)
        else:
            items_given = [random.choice(chosen_event["item_pool"])]
            item_given_str = f"【{items_given[0]}】"

        base_value = sum(estimate_item_value(item) for item in items_given)
        price_charged = chosen_event["price_logic"](base_value)
        
# 1. 检查总资产是否足够
        total_assets = user.get('fish_count', 0) + user.get('bank_savings', {}).get('balance', 0)
        if total_assets < price_charged:
            update_user_assets_hybrid(user_id, {'last_astral_trade_time': time.time()})
            # 【星界穷鬼 (钱不够买东西)】
            try: await grant_achievement(bot, event, user_id, "星界穷鬼")
            except Exception as e: print(f"成就触发失败: {e}")

            await matcher.finish(f"旅商向你展示了{item_given_str}，但你所有的小鱼干加起来也不足以支付【{price_charged}】的“代价”...交易失败了。")
            return

        # 2. 调用通用函数进行扣款
        user, deducted_pocket, deducted_bank = _deduct_fish_from_total(user, price_charged)
        consume_item("小鱼干", price_charged)

        inventory = user.get('inventory', [])
        for item in items_given:
            inventory.append(item)
            produce_item(item, 1)
        
        # 3. 更新数据库
        update_user_assets_hybrid(user_id, {
            'inventory': inventory, 
            'fish_count': user['fish_count'],
            'bank_savings': user.get('bank_savings', {}),
            'last_astral_trade_time': time.time()
        })

# 提交后按事件名称判断成就。
        try:
            event_name = chosen_event.get("name")
            if event_name == "神圣的馈赠":
                await grant_achievement(bot, event, user_id, "星神的私生子")
            elif event_name == "星界的骗局":
                await grant_achievement(bot, event, user_id, "交个异界朋友（冤大头）")
        except Exception as e:
            print(f"[成就] 星界商人分支B成就失败: {e}")

        # 4. 构造更详细的反馈消息
        deduction_detail = ""
        if deducted_pocket > 0 and deducted_bank > 0:
            deduction_detail = f"（{deducted_pocket}条来自你的口袋，{deducted_bank}条来自你的银行）"
        elif deducted_bank > 0:
            deduction_detail = f"（全部{deducted_bank}条均来自你的银行）"

        final_text = chosen_event["text"].format(item=item_given_str, price=price_charged)
        await matcher.finish(f"【{chosen_event['name']}】\n" + final_text + f" {deduction_detail}\n（你现在共有 {user['fish_count']} 条小鱼干。）")



@scheduler.scheduled_job("interval", minutes=ASTRAL_TRAVELER_CHECK_INTERVAL_MINUTES, id="astral_traveler_spawn_check_job")
async def check_and_spawn_astral_traveler_job():
    """由 APScheduler 调度的星界旅商刷新检查任务。"""
    if bot_state.get("is_sleeping", False):
        print("[星界旅商检查任务] 任务跳过，因为年年正在睡眠中。")
        return

    traveler_info = bot_state.get("astral_traveler")
    if traveler_info is None:
        bot_state["astral_traveler"] = {}
        traveler_info = bot_state["astral_traveler"]

    if traveler_info.get("is_active") and datetime.datetime.now() > traveler_info.get("end_time", datetime.datetime.now()):
        print("[星界旅商状态自检] 检测到旅商状态异常，强制重置。")
        traveler_info["is_active"] = False
        traveler_info["sells"] = {}

    if traveler_info.get("is_active"):
        end_time = traveler_info.get("end_time")
        if isinstance(end_time, datetime.datetime):
            if scheduler.get_job("despawn_astral_traveler_job"):
                scheduler.remove_job("despawn_astral_traveler_job")
            scheduler.add_job(
                despawn_astral_traveler, "date", run_date=end_time,
                id="despawn_astral_traveler_job",
            )
        print(f"[星界旅商检查任务] 跳过，因为旅商当前正在活跃。")
        return
        
    now_timestamp = datetime.datetime.now().timestamp()
    is_due, next_spawn_at = _weekly_natural_spawn_is_due(
        ASTRAL_TRAVELER_NATURAL_SPAWN_STATE, now_timestamp
    )
    if not is_due:
        next_text = datetime.datetime.fromtimestamp(next_spawn_at).strftime('%Y-%m-%d %H:%M:%S')
        print(f"[星界旅商检查任务] 本周的自然到访尚未到时，下一次不早于 {next_text}。")
        return

    print("[星界旅商检查任务] 七天冷却已结束，准备召唤星界旅商...")
    try:
        bot = get_bot()
        await spawn_and_broadcast_astral_traveler(bot)
        print("[星界旅商检查任务] 旅商已成功召唤，下一次自然到访已顺延七天。")
    except Exception as e:
        print(f"[星界旅商检查任务] 召唤旅商时发生错误: {e}")



# 管理员专属：强制召唤星界旅商指令
summon_astral_traveler_matcher = on_command(
    "召唤星界旅商", 
    aliases={"强制召唤星界旅商"}, 
    priority=2, 
    block=True,
    permission=SUPERUSER
)
@summon_astral_traveler_matcher.handle()
async def _(bot: Bot, event: MessageEvent, matcher: Matcher):
    traveler_info = bot_state.get("astral_traveler")

    if traveler_info and traveler_info.get("is_active"):
        await matcher.finish("报告主人！那位奇幻的旅商已经在附近了，我们不需要再额外召唤他啦！")
        return

    await matcher.send("收到主人的指令！年年正在拨动命运的丝线，将那位星界旅商从时空的洪流中牵引而来...")
    await asyncio.sleep(2)

    try:
        await spawn_and_broadcast_astral_traveler(bot)
        await matcher.send("召唤成功！年年已经将星界旅商的出现信息广播给所有群组了！")
    except Exception as e:
        print(f"[管理员召唤] 召唤星界旅商时发生意外错误: {e}")
        await matcher.finish(f"呜...召唤失败了，时空能量产生了剧烈的对冲...错误信息: {e}")


# 通过注册表提供能力，商店不直接导入此模块。
from common.service_registry import register_service

register_service('spawn_mysterious_trader', spawn_and_broadcast_trader)
register_service('spawn_astral_traveler', spawn_and_broadcast_astral_traveler)


