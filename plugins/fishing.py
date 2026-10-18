import random
import time
import copy
import math
import asyncio
from collections import Counter
from datetime import date, datetime

from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment
from nonebot.typing import T_State

from common.data_manager import add_user_memory, get_or_create_user, db, User, increase_daily_popularity, update_user_assets_hybrid, update_user_and_vault, settle_gambler_hook, settle_secret_shop_discount_bribe, refresh_secret_shop, settle_secret_shop_restock_bribe, purchase_secret_bait
from common.config import bot_state, save_bot_state, adjust_niannian_vault
from .daily_tasks import update_task_progress
from .achievements import grant_achievement  
from .gardening import NEW_FISHING_ITEM
from common.data_manager import activate_weather_preparation, get_weather_preparation, log_item_stats, produce_item, consume_item, consume_item_durability, discover_home_furniture_recipe, get_group_blessing_effect
from common.world_weather import daily_weather, is_heavy_weather, weather_family, weather_icon


# 钓鱼系统配置
FISHING_COST = 10  # 每次钓鱼花费10小鱼干 (鱼饵)
MAX_STAMINA = 100  # 每日最大体力
FISHING_STAMINA_COST = 10  # 每次钓鱼消耗10体力
BRIBE_STAMINA_REWARD = 20  # 每次贿赂恢复20体力
BRIBE_COST = 50  # 贿赂的花费
FISHING_COOLDOWN = 30  # 冷却时间缩短为30秒，因为有了体力限制
TRASH_KING_ASSASSINATION_CHANCE = 0.01
TRASH_KING_FATAL_CATCHES = frozenset({
    "断线水鬼",
    "克苏鲁的触须",
    "深渊凝视者之眼",
})
TRASH_KING_ASSASSINATION_EVENTS = (
    (
        "鱼漂猛地一沉，你刚一拉竿，水面上竟然浮起一个巨大的、还在冒泡的麻袋！\n"
        "没等你看清，【小杂鱼之王】就被套在麻袋里从水底抛了上来，紧接着密密麻麻的普通小杂鱼蜂拥而上，手里还挥舞着生锈的鱼骨钢刀一阵狂捅！\n"
        "“喵？！这是什么极道组织的黑吃黑现场吗？！”年年吓得直接跳到了你的肩膀上。\n"
        "伴随着几声惨叫，麻袋沉入水底。水面上只飘起了一顶破破烂烂的王冠和几片带血的鱼鳞。\n"
        "（【小杂鱼之王】惨遭底层鱼民套麻袋围殴，当场殒命。）"
    ),
    (
        "你正准备收线，却见【小杂鱼之王】翻着白肚子从水里漂了上来，嘴边还吐着诡异的紫色泡沫。\n"
        "岸边几条平时唯唯诺诺的溪哥鱼和白条鱼正端着空了一半的河蚌壳，冷漠地站在一旁擦拭着鱼鳍。\n"
        "“喵……这死法，怎么看都是被篡权夺位的宫廷剧本吧？”年年嫌弃地用树枝戳了戳那条翻肚皮的鱼王。\n"
        "还没等你想明白，那几条叛乱的小杂鱼已经大摇大摆地瓜分了王冠，潜回了水底。\n"
        "（【小杂鱼之王】未能防范来自内部的饮食安全问题，中毒身亡。）"
    ),
    (
        "水面突然传来一声沉闷的“轰隆”闷响，巨大的水花夹杂着焦糊味扑面而来！\n"
        "等水雾散去，【小杂鱼之王】已经变成了一条外焦里嫩的“烤鱼”，直挺挺地浮在水面上。\n"
        "远处的几条小杂鱼正鬼鬼祟祟地把一截用完了的电鳗放电腺体扔进水草堆里。\n"
        "“喵个乖乖……现在的杂鱼连高科技定点爆破都会了吗？这鱼塘太危险了，本猫娘想回岸上……”年年目瞪口呆地看着这一幕。\n"
        "（【小杂鱼之王】遭遇了来自水底高科技阵营的精确打击。）"
    ),
    (
        "水面上突然传来一阵极其妖娆的鱼尾拍打声。只见一条平日里最不起眼的小白条鱼，正扭动着身子把【小杂鱼之王】引诱到水草的阴影深处。\n"
        "紧接着，暗影里突然闪过数十道寒光，伴随着一阵密集的“咔嚓咔嚓”声，那是鱼骨头被彻底嚼碎的动静。\n"
        "“啧啧，英雄难过美人关啊，连鱼都逃不过这一劫……”年年摇了摇头，老气横秋地叹了口气。\n"
        "几秒钟后，那条小白条鱼戴着抢来的王冠浮出水面，冲你们挑衅地吐了个泡泡。\n"
        "（【小杂鱼之王】沉迷美色，惨遭桃色陷阱无情做掉。）"
    ),
    (
        "鱼漂猛地一沉，你用力拉竿，却发现拉上来的不是鱼，而是一场水下的王权更迭！\n"
        "只见你的【小杂鱼之王】刚一露头，水面下突然窜出数百条眼冒红光的普通小杂鱼。\n"
        "“喵？！造反啦？！”年年吓得赶紧往后躲。\n"
        "那些小杂鱼如同训练有素的刺客，疯狂撕咬着昔日的王。小杂鱼之王连挣扎都没来得及，就被这群愤怒的底层杂鱼拖回了深水区，只留下一串凄厉的水泡……\n"
        "水面恢复了平静，只浮上来一顶被咬得稀巴烂的破水草王冠。\n"
        "年年咽了口唾沫，心有余悸地拍了拍胸口：“这也太黑恶势力了吧……看来这片鱼塘的水，比我想象的还要深啊……”\n"
        "（你的【小杂鱼之王】死于一场卑鄙的刺杀。这就是王者的宿命吗？）"
    ),
)

# 频率神罚系统参数
SPAM_FISHING_LIMIT = 4          # 在时间窗口内最多允许钓鱼的次数
SPAM_FISHING_TIMEFRAME = 180    # 时间窗口为 180 秒 (3分钟)
SPAM_PUNISHMENT_PENALTY_RATE = 0.1 # 惩罚扣除当前小鱼干的10%
SPAM_PUNISHMENT_MIN_PENALTY = 50   # 最小惩罚数量为50条小鱼干


# 鱼池和物品池
# 结构: (物品名称, 最小重量kg, 最大重量kg, 每kg价格, 权重)
# 特殊物品的重量和价格为0，因为它们有特殊效果
FISH_POOL = [
    # 垃圾 (权重: 55)
    ("破靴子", 0, 0, 0, 20),
    ("水草", 0, 0, 0, 20),
    ("破渔网", 0, 0, 0, 15),
    ("一小撮奇怪的沙子", 0, 0, 0, 10), 

    # 常见鱼类 (权重: 128)
    ("小杂鱼", 0.1, 0.5, 15, 30),
    ("泥鳅", 0.05, 0.2, 18, 25),
    ("罗非鱼", 0.3, 0.9, 16, 25),
    ("小龙虾", 0.1, 0.4, 20, 20),
    ("螃蟹", 0.2, 0.8, 22, 18),
    ("河虾", 0.05, 0.2, 25, 5),
    ("黄鳝", 0.2, 1.2, 30, 3),
    ("皮皮虾", 0.1, 0.5, 35, 2),


    # 不常见鱼类 (权重: 36)
    ("鲫鱼", 0.3, 1.0, 20, 10),
    ("鲤鱼", 0.8, 2.5, 25, 8),
    ("青鱼", 1.5, 6.0, 30, 5),
    ("鲶鱼", 1.0, 5.0, 28, 6),
    ("草鱼", 1.0, 7.5, 26, 4),
    ("鳜鱼", 0.6, 2.0, 40, 2),
    ("带鱼", 0.3, 1.5, 38, 1),
    ("蓝腮太阳鱼", 0.2, 0.6, 30, 8),     
    ("银光刀鱼", 0.3, 0.8, 40, 5),   
    ("河豚宝宝", 0.1, 0.4, 25, 15),  
    ("七彩神仙鱼", 0.1, 0.3, 35, 10),   
    ("断线水鬼", 0, 0, 0, 10), 

    # 稀有鱼类 (权重: 18)
    ("鲈鱼", 1.0, 4.0, 35, 4),
    ("黑鱼", 0.5, 3.0, 40, 3),
    ("鳗鱼", 1.5, 6.0, 50, 2),
    ("河豚", 0.5, 1.5, 70, 1.5),
    ("虹鳟鱼", 2.0, 5.0, 55, 1),
    ("多宝鱼", 0.5, 2.5, 65, 0.5),
    ("三文鱼", 1.5, 8.0, 60, 3),
    ("鳕鱼", 1.0, 10.0, 45, 2),
    ("大闸蟹", 0.15, 0.5, 100, 0.5),
    ("海胆", 0.1, 0.4, 120, 0.5),
    ("幽灵虾", 0.05, 0.1, 45, 6),      
    ("锦绣龙虾", 0.6, 1.8, 60, 4),      
    ("发光水母", 0.5, 1.5, 90, 2),         
 
    # 非常稀有 (权重: 3)
    ("甲鱼", 0.5, 2.0, 65, 0.8),
    ("鲟鱼", 5.0, 20.0, 100, 0.5),
    ("龙鱼", 1.0, 4.0, 200, 0.2),
    ("鲍鱼", 0.1, 0.6, 150, 0.5),
    ("象拔蚌", 1.0, 3.0, 240, 0.3),
    ("帝王蟹", 2.0, 8.0, 150, 0.2),
    ("波士顿龙虾", 0.8, 2.5, 150, 0.4),
    ("深海灯笼鱼", 0.5, 2.0, 175, 1),      
    ("巨型鱿鱼", 15.0, 60.0, 35, 0.2),
    ("皇带鱼", 3.0, 11.0, 180, 0.4),
    ("翻车鱼", 100.0, 500.0, 5, 0.2),
    ("吸血鬼乌贼", 0.8, 2.0, 180, 0.25),

    # 特殊物品/彩蛋 (总权重: 9.8)
    ("万老师的原味上衣", 0, 0, 0, 2.0),
    ("猫神的玩偶", 0, 0, 0, 1.5),
    ("年年的日记本", 0, 0, 0, 1.5),
    ("黯淡的宝可梦球", 0, 0, 0, 0.5),
    ("奇怪的天线", 0, 0, 0, 0.5),
    ("瓶中信", 0, 0, 0, 0.3),
    ("克苏鲁的触须", 0, 0, 0, 0.03),  
    ("年年的私房钱", 0, 0, 0, 1.5),
    ("生锈的宝箱", 0, 0, 0, 0.2),
    ("会唱歌的贝壳", 0, 0, 0, 0.3),
    ("一瓶漂流的拉姆尼", 0, 0, 0, 0.4),
    ("《家常小炒入门》", 0, 0, 0, 2.5),
    ("装在瓶子里的星光", 0, 0, 0, 0.1),
    ("《山野珍馐集》", 0, 0, 0, 0.1),
    ("迷路的萤火虫", 0, 0, 0, 0.3),       
    ("《元气食堂的秘密》", 0, 0, 0, 3.5),
    ("《开拓者的食谱》", 0, 0, 0, 0.15),
    ("《失落的星辰菜谱》", 0, 0, 0, 0.008), 
    ("开发者的假发", 0, 0, 0, 0.8),
    ("星光水母", 0.5, 1.5, 90, 3),
    ("《深海盛宴图鉴》", 0, 0, 0, 0.1),
    ("月光贝", 0.2, 0.5, 350, 1.5),
    ("一袋彩色玻璃珠", 0, 0, 0, 0.2),
    ("海绵宝宝", 0, 0, 0, 0.03),
    ("《神话时代的食谱残章》", 0, 0, 0, 0.005),
    ("《丰饶之家的秘典》", 0, 0, 0, 0.04),
    ("派大星", 0, 0, 0, 0.02),
    ("神秘海螺", 0, 0, 0, 0.2),
    ("沉重的、密封的铁盒", 0, 0, 0, 0.3),
    ("河神的提问", 0, 0, 0, 0.5),
    ("深渊盲眼鱼", 0.5, 3.0, 80, 0.05),
    ("畸变缝合兽", 2.0, 10.0, 120, 0.03),
    ("深渊凝视者之眼", 0, 0, 0, 0.01),

    # 传说级 (权重: 0.25)
    ("金枪鱼", 10.0, 50.0, 300, 0.1),
    ("幻彩琉璃鱼", 0.4, 1.0, 800, 0.1),
    ("黄金锦鲤", 1.0, 5.0, 400, 0.1),
    ("天使的羽毛", 0, 0, 0, 0.01),  
    ("粉钻锦鲤", 1.0, 5.0, 600, 0.02),
    ("空棘鱼", 5.0, 15.0, 500, 0.05),
    ("彩虹海参", 0.3, 1.2, 1200, 0.015),
    ("遗忘之蝶", 0.1, 0.3, 0, 0.01),
    ("时间的沙漏", 0, 0, 0, 0.01), 
]


TREASURE_ITEMS = {
    "万老师的原味上衣", "猫神的玩偶", "年年的日记本", "黯淡的宝可梦球",
    "奇怪的天线", "瓶中信", "克苏鲁的触须", "年年的私房钱",
    "生锈的宝箱", "会唱歌的贝壳", "一瓶漂流的拉姆尼", "《家常小炒入门》",
    "装在瓶子里的星光", "《山野珍馐集》", "迷路的萤火虫", "《元气食堂的秘密》",
    "《开拓者的食谱》", "《失落的星辰菜谱》", "开发者的假发", "星光水母",
    "《深海盛宴图鉴》", "月光贝", "一袋彩色玻璃珠", "海绵宝宝",
    "《神话时代的食谱残章》", "派大星", "神秘海螺", "沉重的、密封的铁盒",
    "河神的提问",
}

FISH_RARITY_LABELS = {
    # 垃圾
    "破靴子": "垃圾", 
    "水草": "垃圾", 
    "破渔网": "垃圾", 
    "一小撮奇怪的沙子": "垃圾",
    
    # 常见鱼类
    "小杂鱼": "常见", "泥鳅": "常见", "罗非鱼": "常见", "小龙虾": "常见", "螃蟹": "常见", 
    "河虾": "常见", "黄鳝": "常见", "皮皮虾": "常见",

    # 不常见鱼类
    "鲫鱼": "不常见", "鲤鱼": "不常见", "青鱼": "不常见", "鲶鱼": "不常见", "草鱼": "不常见", 
    "鳜鱼": "不常见", "带鱼": "不常见", "蓝腮太阳鱼": "不常见", "银光刀鱼": "不常见", 
    "河豚宝宝": "不常见", "七彩神仙鱼": "不常见", "断线水鬼": "不常见",

    # 稀有鱼类
    "鲈鱼": "稀有", "黑鱼": "稀有", "鳗鱼": "稀有", "河豚": "稀有", "虹鳟鱼": "稀有", 
    "多宝鱼": "稀有", "三文鱼": "稀有", "鳕鱼": "稀有", "大闸蟹": "稀有", "海胆": "稀有", 
    "幽灵虾": "稀有", "锦绣龙虾": "稀有", "发光水母": "稀有",
 
    # 非常稀有
    "甲鱼": "非常稀有", "鲟鱼": "非常稀有", "龙鱼": "非常稀有", "鲍鱼": "非常稀有", 
    "象拔蚌": "非常稀有", "帝王蟹": "非常稀有", "波士顿龙虾": "非常稀有", "深海灯笼鱼": "非常稀有", 
    "巨型鱿鱼": "非常稀有", "皇带鱼": "非常稀有", "翻车鱼": "非常稀有", "吸血鬼乌贼": "非常稀有",
    "深渊盲眼鱼": "非常稀有", "畸变缝合兽": "非常稀有",

    # 特殊物品/彩蛋
    "万老师的原味上衣": "特殊", "猫神的玩偶": "特殊", "年年的日记本": "特殊", "黯淡的宝可梦球": "特殊", 
    "奇怪的天线": "特殊", "瓶中信": "特殊", "克苏鲁的触须": "特殊", "年年的私房钱": "特殊", 
    "生锈的宝箱": "特殊", "会唱歌的贝壳": "特殊", "一瓶漂流的拉姆尼": "特殊", "《家常小炒入门》": "特殊", 
    "装在瓶子里的星光": "特殊", "《山野珍馐集》": "特殊", "迷路的萤火虫": "特殊", "《元气食堂的秘密》": "特殊", 
    "《开拓者的食谱》": "特殊", "《失落的星辰菜谱》": "特殊", "开发者的假发": "特殊", "星光水母": "特殊", 
    "《深海盛宴图鉴》": "特殊", "月光贝": "特殊", "一袋彩色玻璃珠": "特殊", "海绵宝宝": "特殊", 
    "《神话时代的食谱残章》": "特殊", "派大星": "特殊", "神秘海螺": "特殊", "沉重的、密封的铁盒": "特殊", "河神的提问": "特殊",
    "《丰饶之家的秘典》": "特殊","深渊凝视者之眼": "特殊",

    # 传说级
    "金枪鱼": "传说", "幻彩琉璃鱼": "传说", "黄金锦鲤": "传说", "天使的羽毛": "传说", 
    "粉钻锦鲤": "传说", "空棘鱼": "传说", "彩虹海参": "传说", "遗忘之蝶": "传说", "时间的沙漏": "传说",
}

# 时间段判断函数
def get_time_period():
    """根据当前小时返回“白天”、“黄昏”或“夜晚”"""
    current_hour = datetime.now().hour
    if 6 <= current_hour < 18:
        return "白天"
    elif 18 <= current_hour < 20:
        return "黄昏"
    else:
        return "夜晚"


# 解包以方便使用
fishes, min_weights, max_weights, prices, weights = zip(*FISH_POOL)


# 鱼到食材的映射字典，用于在钓到特定鱼时额外奖励食材
FISH_TO_INGREDIENT_MAP = {
    # 普通食材
    "小杂鱼": "新鲜的鱼肉",
    "泥鳅": "滑溜溜的泥鳅段",
    "河虾": "Q弹的虾仁",
    "螃蟹": "鲜美的蟹腿肉",
    "鳗鱼": "肥美的鳗鱼片",
    "黄鳝": "柔韧的鳝段",
    "带鱼": "处理好的带鱼",
    "鲈鱼": "精选鲈鱼肉",
    "银光刀鱼": "银光闪闪的鱼柳",
    "幽灵虾": "晶莹剔透的虾球",
    "海胆": "黄金海胆酱",
    "龙鱼": "至尊龙鱼肉",
    "河豚宝宝": "河豚的嫩肉",
    "发光水母": "发光的蘑菇", 
    "七彩神仙鱼": "彩虹鳞片",
    "锦绣龙虾": "龙虾的精华",
    "星光水母": "星之凝胶",
    "月光贝": "月光珍珠",
    "深海灯笼鱼": "深海之光",
    "巨型鱿鱼": "巨型鱿鱼的触手",
    "鲍鱼": "弹牙的鲍鱼肉", 
    "象拔蚌": "脆嫩的象拔蚌片", 
    # 传说食材
    "黄金锦鲤": "神圣的金色鱼肉",
    "粉钻锦鲤": "闪耀的粉色鱼肉",
    "幻彩琉璃鱼": "琉璃之心",
    "深渊盲眼鱼": "散发黑气的盲眼鱼肉",
    "畸变缝合兽": "不可名状的腐肉块",
    "深渊凝视者之眼": "深渊的凝视水晶",
}


# ---
# 绝密鱼饵工坊 数据配置
# ---
TOP_SECRET_BAITS = {
    "极鲜的泥浆小虫": {
        "targets": ["小杂鱼", "泥鳅", "螃蟹", "河虾", "黄鳝"],
        "desc": "特制的沉底腥味诱饵，泥沼底层的生物最爱。",
        "detailed_desc": "底层泥沼的虾蟹视觉退化，全靠嗅觉和触觉觅食。为了精准打击，年年用沉甸甸的“鹅卵石”带着诱饵直坠泥底，中心用“兽肉”散发浓郁腥味，最外层缠满大量越攒越多的“揉秃的猫毛”。这在水下摸起来、闻起来，就是一只肥美多汁的巨型落水毛毛虫，泥鳅和螃蟹根本把持不住！",
        "costs": {"一撮被揉秃的猫毛": 3, "多汁的兽肉": 1, "冰凉的鹅卵石": 1}
    },
    "香气浓郁的特制海胆酱": {
        "targets": ["鲍鱼", "象拔蚌", "海胆", "月光贝"],
        "desc": "专供顶级带壳珍馐和高贵贝类舔食的特制糊糊。",
        "detailed_desc": "鲍鱼和海胆生性懒惰，通常附着在礁石上舔食碎屑。年年巧妙地用‘鹅卵石’作为人造礁石基底，将‘兽肉’剁成细腻的肉泥，再混入“鸟蛋”发酵成特制的香气糊糊，厚厚地涂抹在石头上。丢下水后直接落在礁石堆里，成为专供顶级贝类享用的奢华大餐。",
        "costs": {"冰凉的鹅卵石": 2, "多汁的兽肉": 2, "奇异的鸟蛋": 2}
    },
    "活蹦乱跳的银鳞小鱼": {
        "targets": ["鲈鱼", "黑鱼", "鳗鱼", "龙鱼", "鳜鱼", "带鱼"],
        "desc": "自带声光双重特效的硬核仿生路亚饵！食肉猛鱼的最爱！",
        "detailed_desc": "凶猛的食肉鱼类只对挣扎的活物和水下反光敏感！年年把绝对滞销的“银光鱼柳”牢牢贴在富有弹性的“鳝段”外侧，并在其腹腔巧妙地塞入‘彩色玻璃珠’。入水后，借由鳝段的韧性，诱饵会在水流中疯狂扭动；表面的鱼柳不断折射出耀眼的光芒，而内部的玻璃珠则在碰撞中发出清脆的声响——这简直是一个自带声、光双重特效的硬核仿生假饵！",
        "costs": {"银光闪闪的鱼柳": 4, "柔韧的鳝段": 3, "一袋彩色玻璃珠": 2}
    },
    "沉甸甸的腥味肉骨": {
        "targets": ["巨型鱿鱼", "锦绣龙虾", "幽灵虾", "帝王蟹", "波士顿龙虾", "鲟鱼"],
        "desc": "重装深渊配重，能直达海床，专门招待那些挥舞着巨钳的庞然大物和深海巨兽！",
        "detailed_desc": "想要钓起波龙和帝王蟹，普通诱饵根本沉不到海床！年年把“坏掉的专业钓竿”直接锯断，取其高密度的碳素杆和重金属件作为核心骨架，绑上沉重的“暗影晶体”作为深渊配重，再配合混沌之核的混沌波动威慑浅水区小鱼，最后，她将整整两大块精选的‘鲈鱼肉’牢牢包裹在骨架外侧。一份专为深海巨兽定制的重装带骨大肉，就此诞生！",
        "costs": {"[损坏的]专业钓鱼竿": 1, "暗影晶体": 20, "精选鲈鱼肉": 2, "混沌之核": 5}
    },
    "闪着幽光的深海孢子": {
        "targets": ["发光水母", "星光水母", "深海灯笼鱼", "银光刀鱼"],
        "desc": "如霓虹灯般高频闪烁的魔法孢子，吸引趋光生物。",
        "detailed_desc": "生活在极渊深处的发光鱼类，全靠趋光性来捕食。年年将大量二脚兽不需要的“星之凝胶”进行高压混合，注入“遗落的星辉”作为魔法光源，为了防止在深水中消散，她天才般地使用了‘奇异鸟蛋’的透明蛋清作为外层防水薄膜。将它丢进幽暗的极渊中，简直就像一颗在黑暗中如霓虹灯般高频闪烁的魔法孢子。",
        "costs": {"星之凝胶": 2, "遗落的星辉": 1, "奇异的鸟蛋": 1}
    },
    "极致清甜的素食团子": {
        "targets": ["草鱼", "七彩神仙鱼", "蓝腮太阳鱼", "虹鳟鱼", "河豚宝宝"],
        "desc": "散发着极致清甜的纯天然素食，专为素食鱼类准备。",
        "detailed_desc": "素食鱼类极度抗拒腥味。年年把对二脚兽来说毫无卵用的甜品“小饼干”和“猫咪饼干”全部碾成碳水粉末，拌入切碎的“新鲜的蘑菇”增添清香，最后，她奢侈地使用‘野蜂蜜’充当高级粘合剂，将其揉捏成在水中极不易散开、且持续散发着极致清甜的纯天然素食面团。",
        "costs": {"“今天也要开心”小饼干": 2, "一盒没送出去的猫咪饼干": 1, "新鲜的蘑菇": 1, "野蜂蜜": 1}
    },
    "散发不祥气息的肉块": {
        "targets": ["深渊盲眼鱼", "畸变缝合兽", "深渊凝视者之眼"],
        "desc": "只有深渊中那些不可名状的畸变体才会将其视为美味。",
        "detailed_desc": "年年将整整100块令人作呕的‘虚空残渣’强行压缩在一起，并冒着极大的风险，用20个‘暗影晶体’的能量进行爆破式防腐处理。最终诞生的，是一块散发着极度绝望与腐败气息的不可名状之物。普通的鱼类只要稍微闻到一丝气味就会落荒而逃，唯有深渊中那些迷失心智的畸变体，才会将其视为无上的美味。",
        "costs": {"虚空残渣": 100, "暗影晶体": 20}
    },
    "亮闪闪的金属假饵": {
        "targets": list(TREASURE_ITEMS), 
        "desc": "玄学拖网，专刮水底沉船遗物和被遗忘的宝箱。",
        "detailed_desc": "真正的钓鱼佬都知道，钓宝箱根本不需要鱼饵，需要的是玄学和硬核工具！年年将大量‘褪色的藏宝图’撕碎，以此来提供神秘的寻宝因果律加持，然后用断裂的“寻宝鱼线”将它们死死缝合在满是破洞的“怀旧渔网”上。这哪里是鱼饵，分明是一张专刮水底沉船遗物的玄学打捞网！",
        "costs": {"褪色的藏宝图": 3, "[损坏的]寻宝鱼线": 1, "怀旧的渔网": 1}
    },
    "闪耀夺目的琉璃幻饵": {
        "targets": ["金枪鱼", "黄金锦鲤", "粉钻锦鲤", "幻彩琉璃鱼", "空棘鱼", "彩虹海参"],
        "desc": "水下的米其林三星大餐，传说级生物的最爱。",
        "detailed_desc": "像空棘鱼和幻彩琉璃鱼这样高贵的存在，只会被最顶级的大餐打动。两脚兽包里那些难以成菜的四样“高级边角料”，被年年用极致厨艺缝合：35片彩虹鳞片做外表闪耀伪装，内核是极品的河豚肉、虾球与龙虾精华。这就如同水下的米其林三星大餐，足以让沉睡千年的传说鱼疯狂咬钩！",
        "costs": {"彩虹鳞片": 35, "河豚的嫩肉": 25, "龙虾的精华": 20, "晶莹剔透的虾球": 20}
    }
}

PLOT_ITEMS_FOR_BRIBE = ["一串数字ID卡", "一张模糊的照片", "损坏的研究员ID卡", "褪色的猫咪项圈"]

def get_or_refresh_top_secret_shop(force_refresh=False, bypass_cost=False):
    """获取或刷新今日的黑市鱼饵店状态（SQLite）。"""
    today_str = date.today().isoformat()
    stock_cost = 1000
    chosen_baits = random.sample(list(TOP_SECRET_BAITS.keys()), 2)
    new_stock = {bait: 3 for bait in chosen_baits}
    return refresh_secret_shop(
        today_str, new_stock, stock_cost=stock_cost,
        force_refresh=force_refresh, bypass_cost=bypass_cost,
    )

# 鱼类图鉴数据
FISH_DEX_COMMENTS = {
    # 常见鱼类
    "小杂鱼": "这种小鱼虽然不起眼，但晒成鱼干磨成粉，是极好的调味料！哼，别小看它！",
    "泥鳅": "滑溜溜的，抓都抓不住！不过炸得酥脆的话...嘿嘿，口感一流！",
    "罗非鱼": "刺好多呀！每次吃都好麻烦...不过烤着吃还行，勉强及格！",
    "小龙虾": "这个红色的家伙！剥开壳就是超Q弹的肉！配上辣辣的酱汁，简直是人间美味！",
    "螃蟹": "秋天的螃蟹最肥美了！特别是那个金灿灿的蟹黄...（吸溜）...不行，口水要流出来了！",
    "河虾": "小小的，但是很鲜甜！油爆河虾或者做成虾仁滑蛋，我都喜欢！",
    "黄鳝": "虽然黏糊糊的，但是切成段红烧，味道浓郁，超级下饭！",
    "皮皮虾": "我们走！去找个椒盐来！这个家伙虽然带刺，但肉质鲜美，值得为它剥一次壳！",
    # 不常见鱼类
    "鲫鱼": "拿来炖汤最好了！汤白白的，味道鲜美，喝下去全身都暖洋洋的~",
    "鲤鱼": "听人类说这个可以带来好运？不管了，做成糖醋的肯定很好吃！红烧也不错！",
    "青鱼": "好大的鱼！感觉它的中段部分做成熏鱼会特别香！",
    "鲶鱼": "长得有点丑...但是肉质很嫩，没什么小刺，适合我这种优雅的猫娘！",
    "草鱼": "它只吃草，所以肉里都带着一股清香！做成水煮鱼一定很棒！",
    "鳜鱼": "“西塞山前白鹭飞，桃花流水鳜鱼肥。”...哼，我也会念诗！这鱼肉质紧实，做成臭鳜鱼闻着臭，吃着香！",
    "带鱼": "银闪闪的，像一把长刀！裹上薄薄的面粉炸至金黄，连骨头都酥了！",
    "河豚宝宝": "好小一只河豚，气鼓鼓的样子真可爱！不过...这么小也有毒吗？",
    "七彩神仙鱼": "哇！是活着的彩虹！它的鳞片在阳光下闪闪发光，太美了，舍不得吃掉...",
    "蓝腮太阳鱼": "它的鱼鳃边上有像太阳一样的蓝色斑纹耶！看起来好温暖...清蒸一下应该能保留它本身的鲜甜味道！",
    "银光刀鱼": "哇！这条鱼在挣扎的时候，身上会反射出银色的光，像一把锋利的刀！...嗯，这么有活力的鱼，肉质一定很紧实！",
    "发光水母": "软软的，亮亮的，像一盏水里的小夜灯。看着它，感觉烦躁的心情都平静下来了...",
    "断线水鬼": "呜哇！是这家伙！它最喜欢潜伏在水草里，专门咬断别人的鱼线！我的好几副高级鱼钩都被它弄丢了！真是个可恶的坏蛋！",
    # 稀有鱼类
    "鲈鱼": "这种鱼清蒸最能体现它的鲜美了！肉质像蒜瓣一样，入口即化...",
    "黑鱼": "看起来凶巴巴的，但它的肉很有营养！做成鱼片汤对身体好哦！",
    "鳗鱼": "烤鳗鱼！配上甜甜的酱汁和米饭...呜喵~这是神仙才能吃到的食物吧！",
    "河豚": "（小心翼翼地戳）鼓起来的样子好可爱！不过听说有剧毒...你可要处理干净点！不然我可饶不了你！",
    "虹鳟鱼": "鱼肉是漂亮的橙红色，做成刺身一定很滑嫩！再配上一点点芥末...",
    "多宝鱼": "长得好扁呀！不过肉质很细腻，蒜蓉清蒸是它的宿命！",
    "三文鱼": "漂亮的橘红色，脂肪纹理清晰可见！厚切！一定要厚切！蘸上一点酱油就足够美味了！",
    "鳕鱼": "肉质像雪花一样洁白细腻，几乎没有刺，最适合做成鱼排了！你什么时候做给我吃？",
    "大闸蟹": "秋风起，蟹脚痒！我不管，我宣布现在就是吃大闸蟹的季节！蟹黄、蟹膏，一个都不能少！",
    "海胆": "海里的黄金！打开它就像开盲盒一样，新鲜的海胆入口即化，是海洋的味道！",
    "幽灵虾": "身体是半透明的！好神奇的虾，像是水里的小幽灵。不知道吃起来是什么味道...",
    "锦绣龙虾": "好华丽的龙虾！感觉像是龙虾里的王族！它的肉一定非常紧实鲜美！",
    # 非常稀有
    "甲鱼": "它的裙边胶质满满，听说对女孩子皮肤好！嘿嘿，多吃点，变得更可爱！",
    "鲟鱼": "传说中的活化石！它的鱼子酱是世界上最顶级的美味之一！你真是太好运了！",
    "龙鱼": "哇！是龙鱼！它在灯光下闪闪发光，像一件艺术品！...不过，艺术品应该也能吃吧？",
    "鲍鱼": "口感Q弹有嚼劲，用鲍汁那么一烧...啧啧，是高级料理的感觉！",
    "象拔蚌": "长得奇奇怪怪的...但...但是听说切成薄片涮火锅，脆嫩爽口，是极品！",
    "帝王蟹": "哇！好大的螃蟹！它的腿比我的胳膊还粗！里面的肉肯定塞得满满当当！",
    "波士顿龙虾": "看这两个大钳子！用蒜蓉和黄油烤一下，钳子里的肉一丝一丝的，太满足了！",
    "深海灯笼鱼": "哇！它头上的小灯笼还会发光！深海里一定很黑吧，有了它就不会迷路了！",
    "巨型鱿鱼": "好——大——的鱿鱼！它的触手比我的尾巴还要长好多倍！感觉可以做成好多好多的烤鱿鱼须...（¯﹃¯）",
    # 传说级
    "金枪鱼": "这、这是...传说中的“海洋里的牛肉”！大腹、中腹、赤身...啊啊啊，我全都要！",
    "黄金锦鲤": "全身都是金色的！这已经超越了食物的范畴，是神！必须供起来...等一下，我先尝尝味道...",
    "粉钻锦鲤": "天哪！比黄金锦鲤还要稀有！它身上的鳞片像粉色的钻石一样闪闪发光！...不行，这个太好看了，我舍不得吃...",
    "幻彩琉璃鱼": "天哪...它的身体像琉璃一样透明，还能看到里面有一颗跳动的心...这一定是神明的造物...",
    "天使的羽毛": "一根洁白无瑕的羽毛，从天上缓缓飘落...它身上有种很温暖、很怀念的味道...就像妈妈的拥抱一样。",
    "彩虹海参": "天哪！它的颜色像彩虹一样在变化！太梦幻了！这一定是海里最美丽的生物了...吃、吃起来会是什么味道呢...我、我只是好奇！",
    "时间的沙漏": "一个精致的沙漏，里面的沙子是金色的。把它倒过来的时候，我好像看到了很多过去和未来的画面...头好晕...",
    # 特殊物品/彩蛋
    "猫神的玩偶": "这是猫神大人最喜欢的玩具！你怎么把它钓上来了？快还回去！...嗯，不过它身上有猫神祝福的味道，真好闻...",
    "年年的私房钱": "（你钓上来一个沉甸甸的防水荷包，打开一看，里面居然是年年藏起来的小鱼干！）...呀！我的私房钱！你、你怎么把它钓上来了！快还给我！",
    "开发者的假发": "（一顶在水中沉浮的假发...）年年闻了闻，一脸凝重：“这是...那个天天写代码的家伙的味道！他终于也和我一样开始掉毛了！”",
    "会唱歌的贝壳": "一个漂亮的贝壳，你把它放到耳边，它居然唱起了：“我是一只修行千年的白狐，千年修行千年孤独...”",
    "一瓶漂流的拉姆尼": "是一个玻璃瓶，里面有颗弹珠！摇起来会发出‘咔啦咔啦’的声音，真好玩！里面的汽水...嗯，是夏天的味道！",
    "迷路的萤火虫": "一只迷路的小家伙，它身上的光忽明忽暗的，好像在说它想家了。我们...能送它回家吗？",
    "一袋彩色玻璃珠": "亮晶晶的，在阳光下很漂亮。年年立刻扑上来，把它们当成了新的玩具，玩得不亦乐乎。",
    "海绵宝宝": "你钓上来一块黄色的、有很多洞的东西...它对你眨了眨眼：“准备好了吗，孩子们？”",
    "派大星": "一个粉色的海星，它懒洋洋地趴在你的鱼钩上说：“我叫派大星，我没什么事，我只是过来粘着海绵宝宝的。”",
    "克苏鲁的触须": "（一段散发着混沌气息、蠕动的触须...）你和年年都感到了发自内心的恐惧，理智正在飞速下降！SAN值-10！",
    "瓶中信": "一个古老的玻璃瓶，里面可能藏着年年的小秘密，也可能是一个冷笑话。",
    "生锈的宝箱": "一个沉重的箱子，里面可能装满了小鱼干，也可能空空如也，全看运气！",
    "神秘海螺": "一个神奇的海螺，把它放在耳边，似乎能听到来自大海深处的回响...",
    "万老师的原味上衣": "一件散发着熟悉味道的衣服...年年很嫌弃它，但也许对某些人来说是宝物？",
    "星光水母": "一闪一闪的，像天上的星星掉进了水里！它软乎乎的，不知道能不能吃...",
    "月光贝": "在月光下才会张开的贝壳...里面有颗珍珠在发光！这是大海的眼泪吗？",
    "年年的日记本": "你竟然把它钓上来了！上面记载着年年的一些小秘密，不过看完还是快扔回水里吧！",
    "黯淡的宝可梦球": "一个破旧的精灵球，按下按钮似乎能召唤出什么奇怪的生物。",
    "奇怪的天线": "一根能接收到异次元信号的神奇天线。",
    "皇带鱼": "传说是龙宫的信使，身体那么长，是用来给龙王大人当腰带的吗？",
    "翻车鱼": "虽然它看起来傻乎乎的，整天只知道晒太阳，但...这也是一种生活态度嘛！有点羡慕...",
    "吸血鬼乌贼": "名字听起来很可怕，但其实是个胆小鬼啦！你看它，一有动静就把自己包起来，像个小粽子。",
    "空棘鱼": "是活着的历史呀...它见证过恐龙的时代，也看过冰川的消融。不知道在它漫长的生命里，会不会感到孤独呢？",
    "遗忘之蝶": "（年年看到它时，眼神变得很悲伤，她什么也没说，只是静静地看着它飞走。）",
    "装在瓶子里的星光": "把天上的星星装进瓶子里送给我...哼，你、你这家伙，还挺会讨我欢心的嘛！",
    "《失落的星辰菜谱》": "（这本书的封面上镶嵌着会发光的宝石，年年看到它时，眼神变得无比庄重）“这、这本书...记载的不是料理，而是奇迹...”",
    "《丰饶之家的秘典》": "（这本厚重的书封皮由奇异的树叶制成，散发着大地和阳光的气息）“这本书...好像在教人怎么和自己的家园更好地相处...哼，你要是学会了，我们的家一定会变得更棒吧！”", 
    "《山野珍馐集》": "哼，我才不需要这种菜谱呢！大海里的食材才是最棒的！...不过，也许可以参考一下...",
    "深渊盲眼鱼": "呜哇！它连眼睛都没有，满嘴都是利齿！深渊里怎么会孕育出这么可怕的东西...快拿开，我绝对不要吃它！",
    "畸变缝合兽": "（年年吓得捂住了眼睛）这到底是由多少种海洋生物缝合在一起的怪物啊！它...它好像还在抽搐！太恶心了！",
    "深渊凝视者之眼": "（一颗巨大的、布满血丝的眼球，即使离开了深渊也依然在转动。）当你凝视它时，你能感觉到它也在凝视你的理智。年年吓得直接钻进了纸箱里，死活不肯出来。",
}



# 筛选出所有“可被图鉴记录的鱼”，并计算总数
all_collectible_fish = [
    fish_name for fish_name in fishes
    if fish_name in FISH_DEX_COMMENTS
]
total_dex_fish_count = len(all_collectible_fish)
DEX_REWARD_TIERS = {
    5: {"type": "currency", "value": 300, "text": "图鉴收集5种鱼类", "title": "见习投喂官"},
    10: {"type": "item", "value": "幸运鱼饵", "count": 2, "text": "图鉴收集10种鱼类", "title": "有点用处的两脚兽"},
    20: {"type": "currency", "value": 2000, "text": "图鉴收集20种鱼类", "title": "鱼塘承包者"},
    25: {"type": "item", "value": "真·猫神的祝福", "count": 5, "text": "图鉴收集25种鱼类", "title": "海鲜御厨"},
    30: {"type": "item", "value": "猫神渔凭", "count": 1, "text": "图鉴收集30种鱼类", "title": "海之征服者"},
    35: {"type": "item", "value": "年年的金色鱼钩", "count": 1, "text": "图鉴收集35种鱼类", "title": "深海的知己"},
    40: {"type": "item", "value": "梦境沙漏", "count": 1, "text": "图鉴收集40种鱼类", "title": "神钓侠侣"},
    45: {"type": "currency", "value": 5000, "text": "图鉴收集45种鱼类", "title": "海洋的低语者"},
    50: {"type": "item", "value": "猫爪在上符", "count": 5, "text": "图鉴收集50种鱼类", "title": "灵魂渔者"},
    55: {"type": "item", "value": "混沌催化剂", "count": 3, "text": "图鉴收集55种鱼类", "title": "深海垂钓客"},
    60: {"type": "currency", "value": 10000, "text": "图鉴收集60种鱼类", "title": "传说观测者"},
    65: {"type": "item", "value": "命运的交易凭证", "count": 10, "text": "图鉴收集65种鱼类", "title": "汐语者"},
    total_dex_fish_count: {"type": "item", "value": "猫神渔凭", "count": 10, "text": f"图鉴全收集({total_dex_fish_count}种)", "title": "年年的专属海王"},
}


TITLE_DESCRIPTIONS = {
    "见习投喂官": "哼，看在你这么努力的份上，就勉强承认你是我的见习投喂官好了！",
    "有点用处的两脚兽": "你这个两脚兽...好像也不是完全没用嘛。继续努力，不许偷懒！",
    "鱼塘承包者": "不错嘛，这个鱼塘以后就由你为我承包了！钓上来的好东西都要优先交给我哦！",
    "海鲜御厨": "你钓上来的鱼都好新鲜！感觉你就是我的专属御厨一样！今晚想吃清蒸鲈鱼！",
    "海之征服者": "哇...你好像什么鱼都能钓上来，简直像支配了这片大海一样...好厉害...",
    "深海的知己": "连那么深海里的孩子们的秘密你都知道了...感觉你比我自己还要了解这片大海。能认识你，真好。",
    "神钓侠侣": "我们一起钓鱼，一起探险...感觉我们就像传说中的神钓侠侣一样！有你在身边，再大的风浪我也不怕了！",
    "海洋的低语者": "我感觉...鱼儿们会主动向你诉说它们的秘密。你好像能听到大海的声音...那是一种，很温柔，又有些悲伤的声音...",
    "灵魂渔者": "你所钓上来的，早已不是鱼，而是一个个沉睡在深海中的灵魂。你和这片大海的连接，已经超出了我的理解...但是，也别忘了和我聊聊天，好吗？",
    "深海垂钓客": "你这家伙，连那么深海里的鱼都能钓上来...你身上是不是有什么吸引鱼的特殊体质啊？",
    "传说观测者": "传说中的鱼...在你这里好像也变得不那么遥远了。每次看你钓鱼，都像在看一场精彩的冒险故事。",
    "汐语者": "你好像能听懂潮汐的低语，鱼群的迁徙都瞒不过你的眼睛...真厉害。有你在，我就再也不会饿肚子了！",
    "年年的专属海王": "恭喜你达成了全图鉴！从今天起，你就是我的专属海王！这片大海和...我都属于你了啦，笨蛋！"
}


# 台词库
MOCKING_LINES = [
    "“噗嗤...你管这个叫钓鱼？我看是捞垃圾吧！” 年年在一旁毫不留情地嘲笑着。",
    "年年看着你拉上来的东西，同情地拍了拍你的肩膀：“没事，不是每次都有收获的...就像我藏起来的玩具，也总被主人找到。”",
    "年年看着你的“收获”，同情地拍了拍你的肩膀：“没事，爱护鱼塘环境也是很重要的...嗯！一定是这样的！你是在做好事！”",
    "“噗嗤...我的小鱼干呢？怎么变成这个了！” 年年绕着你钓上来的东西转了一圈，用爪子碰了碰，一脸嫌弃。",
    "“哼，技术不行就别怪鱼不咬钩！” 年年叉着腰，一脸“我就知道”的表情。",
    "“咦？这个东西...说不定可以拿去卖给那个收破烂的万老师？” 年年摸着下巴，开始思考它的剩余价值。",
    "你沉默地看着鱼线末端的东西，年年也沉默地看着你，空气中充满了快活的气氛。",
]

RANDOM_JOKES = [
    "你知道为什么猫咪走路没有声音吗？因为它穿着“静步鞋”喵~",
    "从前有一只猫，它总是掉毛，后来它就变成了“无毛猫”！",
    "什么东西天气越热，爬得越高？是温度计呀，笨蛋！",
]

NIAN_NIAN_SECRETS = [
    "我、我才不会告诉你，我偷偷藏了一箱顶级的猫薄荷在主人的床底下呢...",
    "哼，别看我平时很凶，其实...其实我超怕打雷的...",
    "上次打碎的那个花瓶，其实是我干的...我跟主人说是隔壁的笨狗干的，嘿嘿。",
    "我尾巴的根部最敏感了...不、不许碰！谁碰我跟谁急！",
    "虽然我总说两脚兽是笨蛋，但...其实我挺喜欢看你们笑的样子的。",
    "我每天晚上都会偷偷巡视一遍我的领地（这个家），确保没有危险！我可是很可靠的！",
    "我最喜欢的睡觉地点是...刚用过的笔记本电脑键盘上，因为那里暖烘烘的。",
    "我能听懂你们说的每一句话，只是有时候懒得理你们而已。",
    "那个红点点...我知道是假的！我只是...只是配合你们玩一下而已！",
    "我曾经想学游泳，结果差点淹死在浴缸里...这是绝对的秘密！",
    "我做梦的时候，会梦到自己在天上飞，像一只长了翅膀的猫！",
    "我超——讨厌吃青椒！谁要是喂我吃青椒，我一辈子都不会原谅他！",
    "有时候我会对着镜子练习怎么摆出更威严的表情，但好像...总是会忍不住笑场。",
    "我给群里的每个人都偷偷起了只有我知道的代号，比如你，代号就是“移动的猫抓板”。",
    "上次你说梦话叫了我的名字...我、我都听到了！哼，你是有多喜欢我啊！",
    "我其实会用后脚站立，但我只在没人的时候这么做，因为被看到会很害羞。",
    "我藏在沙发垫下面的那条小鱼干...是你放的对不对？...谢、谢谢啦...",
    "我最治愈的声音不是咕噜声，而是开罐头时的“咔啦”声。",
    "别看我只是一只猫娘，我的理想是...征服世界！然后让全世界的人都给我铲屎！",
    "如果有一天我消失了，就去后山的那个大榕树下找我，我喜欢在那里看日落。",
    "有时候，我感觉自己像个坏掉的收音机，总能听到一些奇怪的...滋滋声...从很远的地方传来。",
    "昨晚做了个噩梦...梦到天上裂开了一道黑色的口子，好多眼睛在看着我...好可怕...",
    "那个能接收到奇怪信号的天线...有时候，我会在夜深人静的时候，偷偷用它听一些很遥远、很悲伤的歌...就好像，在听妈妈的摇篮曲一样。",
    "我为什么会在这里？我好像...忘记了一件非常、非常重要的事情...",
    "（一张被泪水浸湿的纸条，上面只有三个字）...对不起..."
]


FRESHWATER_CATCHES = frozenset({
    "小杂鱼", "泥鳅", "罗非鱼", "小龙虾", "螃蟹", "河虾", "黄鳝", "皮皮虾",
    "鲫鱼", "鲤鱼", "青鱼", "鲶鱼", "草鱼", "鳜鱼", "蓝腮太阳鱼", "银光刀鱼",
    "河豚宝宝", "七彩神仙鱼", "鲈鱼", "黑鱼", "鳗鱼", "虹鳟鱼", "大闸蟹",
})
BOTTOM_OR_TREASURE_CATCHES = frozenset({
    "泥鳅", "螃蟹", "河虾", "黄鳝", "皮皮虾", "鲶鱼", "鳗鱼", "大闸蟹",
    "海胆", "幽灵虾", "锦绣龙虾", "甲鱼", "鲍鱼", "象拔蚌", "帝王蟹",
    "波士顿龙虾", "吸血鬼乌贼", "巨型鱿鱼",
}) | frozenset(TREASURE_ITEMS)
DEEP_WATER_CATCHES = frozenset({
    "鳗鱼", "黑鱼", "鳕鱼", "甲鱼", "鲟鱼", "龙鱼", "帝王蟹", "波士顿龙虾",
    "深海灯笼鱼", "巨型鱿鱼", "皇带鱼", "吸血鬼乌贼", "空棘鱼",
    "克苏鲁的触须", "深渊盲眼鱼", "深渊凝视者之眼",
})

FISHING_WEATHER_NOTES = {
    "晴朗": "水面很亮，各处的动静都和平时差不多。",
    "烈日": "水面晒得发白，近岸的影子都往阴凉处缩。",
    "细雨": "雨点把河湾敲醒了，淡水里的影子比平时活跃。",
    "暴雨": "水位涨得很快，活物都在抢着换藏身处。",
    "和风": "水纹被轻轻推开，浮漂还肯安稳站着。",
    "狂风": "浮漂站不稳，贴着水底的动静反而更容易摸清。",
    "薄雾": "远处看不真切，漂来的怪东西却格外显眼。",
    "浓雾": "岸和水几乎连成一片，只有贴近的漂影还看得清。",
    "霜风": "浅水凉了下来，鱼影慢慢往深处挪。",
    "寒潮": "浅水安静下来，深处偶尔传来沉甸甸的拉扯。",
    "暖热": "水面暖得发懒，背阴处偶尔荡开一圈小纹。",
    "酷暑": "近岸晒得滚热，深处的拉扯比水面更干脆。",
    "远雷": "远处雷声滚过，鱼群时不时突然换一个方向。",
    "雷暴": "雷雨把水面砸得乱响，鱼线也跟着一阵阵绷紧。",
    "涨潮": "咸湿的水漫高了一截，新的鱼影跟着潮水靠岸。",
    "风暴潮": "浪头不断抬高鱼线，水下却混进了平日少见的影子。",
}


def _apply_fishing_weather(current_weights, fish_names, price_values, weather):
    adjusted = list(current_weights)
    for index, fish_name in enumerate(fish_names):
        rarity = FISH_RARITY_LABELS.get(fish_name, "常见")
        is_living_catch = rarity not in {"垃圾", "特殊"} and (
            price_values[index] > 0 or min_weights[index] > 0
        )
        factor = 1.0
        family = weather_family(weather)
        heavy = is_heavy_weather(weather)
        if family == "降雨" and fish_name in FRESHWATER_CATCHES:
            factor = 1.20 if heavy else 1.12
        elif family == "降雨" and not is_living_catch:
            factor = 0.90 if heavy else 0.96
        elif family == "风势":
            if fish_name in BOTTOM_OR_TREASURE_CATCHES:
                factor = 1.15 if heavy else 1.08
            elif is_living_catch:
                factor = 0.85 if heavy else 0.94
        elif family == "雾气" and rarity in {"特殊", "传说"}:
            factor = 1.18 if heavy else 1.10
        elif family == "寒冷":
            if fish_name in DEEP_WATER_CATCHES:
                factor = 1.18 if heavy else 1.10
            elif is_living_catch:
                factor = 0.88 if heavy else 0.95
        elif family == "炎热":
            if fish_name in DEEP_WATER_CATCHES:
                factor = 1.15 if heavy else 1.06
            elif is_living_catch:
                factor = 0.90 if heavy else 0.97
        elif family == "雷云":
            factor = (1.12 if heavy else 1.06) if is_living_catch else 0.94
        elif family == "潮汐":
            if fish_name not in FRESHWATER_CATCHES and is_living_catch:
                factor = 1.20 if heavy else 1.10
            elif fish_name in FRESHWATER_CATCHES:
                factor = 0.90 if heavy else 0.96
        adjusted[index] *= max(0.70, min(1.40, factor))
    return adjusted


def fishing_line_break_chance(weather: str, protected: bool = False) -> float:
    """只有三种重天气会断线；压浪整备降低风险但不承诺绝对安全。"""

    chance = {"狂风": 0.10, "雷暴": 0.12, "风暴潮": 0.15}.get(str(weather), 0.0)
    return chance * 0.20 if protected else chance


def _apply_fishing_preparation(current_weights, fish_names, option_name):
    """在普通渔获池内平移 10% 相对权重，不碰特殊物与传说概率。"""

    adjusted = list(current_weights)
    normal_indices = [
        index for index, name in enumerate(fish_names)
        if FISH_RARITY_LABELS.get(name, "常见") not in {"特殊", "传说"}
    ]
    target_labels = {
        "近岸": {"常见", "不常见"},
        "深水": {"稀有", "非常稀有"},
        "漂流物": {"垃圾"},
    }.get(str(option_name), set())
    target_indices = [
        index for index in normal_indices
        if FISH_RARITY_LABELS.get(fish_names[index], "常见") in target_labels
    ]
    other_indices = [index for index in normal_indices if index not in target_indices]
    target_total = sum(adjusted[index] for index in target_indices)
    other_total = sum(adjusted[index] for index in other_indices)
    if target_total <= 0 or other_total <= 0:
        return adjusted
    boosted_target_total = min(target_total * 1.10, target_total + other_total)
    other_factor = max(
        0.0, (target_total + other_total - boosted_target_total) / other_total
    )
    for index in target_indices:
        adjusted[index] *= 1.10
    for index in other_indices:
        adjusted[index] *= other_factor
    return adjusted


def calculate_current_weights(base_weights, fishes, prices, mood, is_pond_cursed, time_period, active_event,
                              trash_weight_multiplier=1.0, weather=None):
    """
    根据当前状态动态计算并返回当前的物品权重列表
    """
    if active_event and time.time() >= active_event.get('end_time', float('inf')):
        bot_state['active_event'] = None
        is_pond_cursed = False # 如果事件过期了，这里的诅咒状态也应为False
        active_event = None # 同时清空本地的 active_event 变量，确保后续逻辑正确

    current_weights = list(base_weights)

    # 根据时间段调整权重
    if time_period == "夜晚":
        for i, fish_name in enumerate(fishes):
            # 提升夜行鱼类和神秘物品的权重
            if fish_name in ["鳗鱼", "鲶鱼", "黄鳝", "神秘海螺", "克苏鲁的触须"]:
                current_weights[i] *= 1.5
    elif time_period == "黄昏":
        # 黄昏是窗口期，小幅提升所有稀有鱼类的权重
        for i, price in enumerate(prices):
            if price > 35:  # 价格高于35的算稀有鱼
                current_weights[i] *= 1.1

    # 根据心情和事件，动态修改权重
    # 正面Buff
    if mood == "开心":
        for i, fish_name in enumerate(fishes):
            if fish_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 0.5  # 垃圾权重减半
            elif prices[i] > 25:  # 对比较值钱的鱼（单价>25）
                current_weights[i] *= 1.2  # 权重增加20%

    # 负面Buff
    if is_pond_cursed:
        for i, fish_name in enumerate(fishes):
            if fish_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 2  # 垃圾权重翻倍


# 负面Buff
    is_abyss_cursed = active_event and active_event.get('name') == "深渊污染"
    
    if is_pond_cursed and not is_abyss_cursed:
        for i, fish_name in enumerate(fishes):
            if fish_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 2  # 垃圾权重翻倍


    if is_abyss_cursed:
        abyss_boost_targets = ["断线水鬼", "幽灵虾", "吸血鬼乌贼", "克苏鲁的触须", "深渊盲眼鱼", "畸变缝合兽", "深渊凝视者之眼"]
        trash_targets = ["破靴子", "水草", "破渔网", "一小撮奇怪的沙子"]
        for i, fish_name in enumerate(fishes):
            if fish_name in trash_targets:
                current_weights[i] *= 8.0  # 垃圾浓度暴增8倍
            elif fish_name in abyss_boost_targets:
                current_weights[i] *= 30.0 # 深渊恐怖生物概率疯狂拉升30倍！
            else:
                current_weights[i] *= 0.1  # 普通鱼类和正常稀有鱼被深渊气息吓跑，概率锐减至10%

    # 全局事件：黄金涨潮
    is_golden_tide = active_event and active_event.get('name') == "黄金涨潮"
    if is_golden_tide:
        for i, price in enumerate(prices):
            # 价格大于0的都是鱼或者特殊物品，统一提升概率
            if price > 0:
                current_weights[i] *= 1.3 # 权重增加30%
            # 对稀有和传说级的鱼，再额外提升
            if price > 60:
                current_weights[i] *= 1.2 # 额外增加20%

    if mood == "烦躁":
        for i, fish_name in enumerate(fishes):
            if fish_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 1.5  # 垃圾权重增加50%

    elif mood == "好奇":
        for i, f_name in enumerate(fishes):
             # 提升所有“特殊物品/彩蛋”的出现概率
            if f_name in ["万老师的原味上衣", "猫神的玩偶", "年年的日记本", "黯淡的宝可梦球", "奇怪的天线", "瓶中信", "年年的私房钱", "生锈的宝箱", "会唱歌的贝壳", "《家常小炒入门》", "装在瓶子里的星光", "《山野珍馐集》", "《元气食堂的秘密》", "《开拓者的食谱》", "开发者的假发", "星光水母", "月光贝", "一袋彩色玻璃珠", "海绵宝宝", "派大星", "神秘海螺", "沉重的、密封的铁盒", "河神的提问"]:
                current_weights[i] *= 1.3 # 好奇心使年年更容易注意到水里奇怪的东西
    
    elif mood == "伤感":
        for i, price in enumerate(prices):
            # 略微降低所有高价值鱼（价格>40）的出现概率
            if price > 40:
                current_weights[i] *= 0.9 # 心不在焉，错过了大鱼的信号

    elif mood == "慵懒":
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 1.2
    elif mood == "不安":
        for i in range(len(fishes)):
            # 所有非垃圾的权重都降低，因为她害怕得不敢好好拉竿
            if fishes[i] not in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 0.5
    elif mood == "嫉妒":
        for i, price in enumerate(prices):
             # 所有值钱的鱼都不想上钩
            if price > 20:
                current_weights[i] *= 0.75
    elif mood == "愤怒":
        for i, price in enumerate(prices):
            # 年年的怒火让所有鱼都躲了起来，只有最没心没肺的垃圾敢露头
            if price > 0: # 只要不是垃圾（价格>0）
                current_weights[i] *= 0.2 # 权重暴跌至20%
            else: # 是垃圾
                current_weights[i] *= 2.0 # 垃圾权重翻倍

    elif mood == "得意":
        for i, price in enumerate(prices):
            # 得意的时候，本猫娘觉得什么大鱼都能钓上来！
            if price > 30: # 对比较值钱的鱼
                current_weights[i] *= 1.15 # 权重增加15%
            elif fishes[i] in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 0.8 # 垃圾的概率降低20%

    elif mood == "撒娇":
         for i, f_name in enumerate(fishes):
            # 对你撒娇的时候，当然是希望你能钓到些好玩的东西来哄我啦！
            if f_name in ["会唱歌的贝壳", "星光水母", "月光贝", "七彩神仙鱼"]:
                 current_weights[i] *= 1.5 # 这些漂亮又有趣的东西概率提升50%

    elif mood == "满足":
        for i, price in enumerate(prices):
            # 吃饱喝足，心满意足，只想安稳地钓鱼，不想钓到垃圾，也不太奢望能有惊天收获。
            if fishes[i] in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 0.6 # 垃圾概率降低40%
            elif price > 60: # 对非常稀有的鱼
                current_weights[i] *= 0.9 # 概率微降10%，因为心思不在钓大鱼上

    elif mood == "期待":
        for i, price in enumerate(prices):
            # 期待着能有好事发生！比如钓到传说中的宝物！
            if price > 40: # 稀有或更高级的鱼
                current_weights[i] *= 1.25 # 权重增加25%
            if fishes[i] in ["生锈的宝箱", "瓶中信", "金枪鱼", "黄金锦鲤"]:
                current_weights[i] *= 1.3 # 特别期待的东西权重再额外提升！

    elif mood == "困倦":
        for i, price in enumerate(prices):
            # 困倦的时候...眼皮都快睁不开了...
            if price > 30: # 对比较值钱的鱼
                current_weights[i] *= 0.85 # 权重降低15%，因为反应慢了
            elif fishes[i] in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 1.2 # 垃圾权重增加20%，因为分不清咬钩的信号

    if trash_weight_multiplier != 1.0:
        for i, fish_name in enumerate(fishes):
            if FISH_RARITY_LABELS.get(fish_name) == "垃圾":
                current_weights[i] *= float(trash_weight_multiplier)
    if weather:
        current_weights = _apply_fishing_weather(
            current_weights, fishes, prices, str(weather)
        )
    return current_weights


def _apply_passive_fishing_buffs(current_weights, user_data):
    """
    一个辅助函数，用于将用户被动状态（如好感度、装备、成就等）应用到钓鱼权重上。
    它只应用“被动”效果，不处理消耗品或主动技能。
    """
    # 从用户数据中安全地获取所需信息
    inventory = user_data.get('inventory', [])
    total_fishing_count = user_data.get('total_fishing_count', 0)
    consecutive_fishing_days = user_data.get('consecutive_fishing_days', 0)
    favorability = user_data.get('favorability', 0)

    # 逻辑完全来自原有的 fishing_matcher 和 pond_checker
    # 钓鱼大师的专注 (total_fishing_count >= 100 or consecutive_fishing_days >= 5)
    if total_fishing_count >= 100 or consecutive_fishing_days >= 5:
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 0.8
            elif prices[i] > 28:
                current_weights[i] *= 1.15

    # 年年的认可 (favorability > 100)
    if favorability > 100:  
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 0.9
            elif prices[i] > 25:
                current_weights[i] *= 1.1

    # 从用户数据中获取装备等级
    equipment_levels = user_data.get('equipment_levels', {})

    # 按强化等级计算专业钓鱼竿加成。
    if "专业钓鱼竿" in inventory:
        level = equipment_levels.get("专业钓鱼竿", 0)
        bonus_multiplier = 1 + (0.1 * (1.1 ** level))
        for i, f_name in enumerate(fishes):
            if max_weights[i] > 1.0 and min_weights[i] > 0:
                current_weights[i] *= bonus_multiplier

    # 装备加成: 寻宝鱼线
    if "寻宝鱼线" in inventory:
        level = equipment_levels.get("寻宝鱼线", 0)
        bonus_multiplier = 1 + (0.2 * (1.1 ** level))
        for i, f_name in enumerate(fishes):
            if f_name in TREASURE_ITEMS:
                current_weights[i] *= bonus_multiplier

    if "年年的金色鱼钩" in inventory:
        for i, f_name in enumerate(fishes):
            # 效果1：大幅降低钓到垃圾的概率
            if f_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 0.5 # 垃圾概率减半
            # 效果2：小幅提升所有“值钱”的鱼的概率
            elif prices[i] > 25:
                current_weights[i] *= 1.15 # 值钱的鱼概率提升15%
            # 效果3：显著提升“传说级”物品的出现概率
            elif f_name in ["金枪鱼", "幻彩琉璃鱼", "黄金锦鲤", "粉钻锦鲤", "空棘鱼", "遗忘之蝶"]:
                 current_weights[i] *= 1.5 # 传说级概率提升50%

    return current_weights


# 钓鱼冷却追踪器
fishing_cooldowns = {}


# 贿赂恢复体力：指令与后续回复处理。
bribe_for_stamina_matcher = on_command("贿赂年年钓鱼", aliases={"请求钓鱼", "全力注入", "拉满体力"}, priority=5, block=True)
FULL_RESTORE_COST = 200 

@log_item_stats
@bribe_for_stamina_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    restore_amount = int(BRIBE_STAMINA_REWARD * float(get_group_blessing_effect(
        str(event.group_id), "fishing_restore_multiplier", 1.0
    )))
    user = get_or_create_user(user_id)
    stamina = user.get('daily_stamina', 0)

    if stamina >= MAX_STAMINA:
        await matcher.finish("你的体力满满的，不需要再贿赂我啦！快去钓鱼吧！")
        return

# 截获快捷指令通道
    msg_text = event.get_plaintext().strip()
    if "2" in msg_text or "全力" in msg_text or "拉满" in msg_text:
        if user['fish_count'] < FULL_RESTORE_COST:
            await matcher.finish(f"呜...你的小鱼干好像不够支付【全力注入】的 {FULL_RESTORE_COST} 条哦！")
            return
            
        new_fish_count = user['fish_count'] - FULL_RESTORE_COST
        update_user_and_vault(user_id, {
            'fish_count': new_fish_count, 
            'daily_stamina': MAX_STAMINA
        }, FULL_RESTORE_COST, "鱼塘经营(贿赂)")
        consume_item("小鱼干", FULL_RESTORE_COST)
        try:
            await grant_achievement(bot, event, user_id, "拿小鱼干考验干部？")
        except Exception as e:
            print(f"[成就] 触发拿小鱼干考验干部失败: {e}")
        await matcher.finish(f"“嘿咻！感受猫娘的全力注入吧！”年年将双手贴在你的背后，一股暖流涌遍全身！\n（系统提示：已扣除 {FULL_RESTORE_COST} 条小鱼干，体力完全恢复：{MAX_STAMINA}/{MAX_STAMINA}）")
        return

    # 如果体力耗尽，提供选择
    if stamina <= 0:
        if user['fish_count'] < BRIBE_COST:
             await matcher.finish(f"哎呀，你连贿赂我恢复少量体力的 {BRIBE_COST} 条小鱼干都没有...心有余而力不足呀！")
             return
        
        # 设置状态，准备接收下一步回复
        state["step"] = "stamina_choice" 
        
        options_text = (
            f"“看你累得像条小狗一样，真拿你没办法。” 年年叹了口气，对你伸出两根手指：\n\n"
            f"“给你两个选择：”\n"
            f"1. 【普通恢复】：给我 `{BRIBE_COST}` 条小鱼干，我帮你捏捏肩膀稍微放松一下！\n"
            f"2. 【全力注入】：给我 `{FULL_RESTORE_COST}` 条小鱼干，本猫娘用魔法让你瞬间生龙活虎！\n\n"
            f"（选项1恢复 `{restore_amount}` 点体力；选项2恢复全部 `{MAX_STAMINA}` 点体力。回复 1 或 2，也可直接发送「/全力注入」）"
        )
        await matcher.send(options_text)
        return # 发送问题后，退出handle，等待receive处理

    # 如果体力未耗尽，则执行原有的少量恢复逻辑
    if user['fish_count'] < BRIBE_COST:
        await matcher.finish(f"哼，想贿赂我？你连 {BRIBE_COST} 条小鱼干都拿不出来！没门！")
        return

    new_fish_count = user['fish_count'] - BRIBE_COST
    new_stamina = min(MAX_STAMINA, stamina + restore_amount)

    update_user_and_vault(user_id, {
        'fish_count': new_fish_count,
        'daily_stamina': new_stamina
    }, BRIBE_COST, "鱼塘经营(贿赂)")
    consume_item("小鱼干", BRIBE_COST)

    await matcher.finish(f"哼，看在【{BRIBE_COST}条小鱼干】的份上，年年就帮你恢复一点精力好了！\n（你的体力恢复了{restore_amount}点，当前为：{new_stamina}/{MAX_STAMINA}）")

@bribe_for_stamina_matcher.receive()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    restore_amount = int(BRIBE_STAMINA_REWARD * float(get_group_blessing_effect(
        str(event.group_id), "fishing_restore_multiplier", 1.0
    )))
    user_choice = event.get_plaintext().strip()
    step = state.get("step")

    if step == "stamina_choice":
        user_data = get_or_create_user(user_id)
        
        if "1" in user_choice:
            if user_data['fish_count'] < BRIBE_COST:
                await matcher.finish("哎呀，你的小鱼干不够支付普通恢复的费用哦！")
                return
            
            new_fish_count = user_data['fish_count'] - BRIBE_COST
            new_stamina = min(MAX_STAMINA, user_data.get('daily_stamina', 0) + restore_amount)

            update_user_and_vault(user_id, {
                'fish_count': new_fish_count, 
                'daily_stamina': new_stamina
            }, BRIBE_COST, "鱼塘经营(贿赂)")
            consume_item("小鱼干", BRIBE_COST)
            
            await matcher.finish(f"“好~选择普通恢复！”年年帮你按摩了一下肩膀，你感觉精力恢复了一些。\n（体力恢复了{restore_amount}点，当前为：{new_stamina}/{MAX_STAMINA}）")

        elif "2" in user_choice:
            if user_data['fish_count'] < FULL_RESTORE_COST:
                await matcher.finish(f"呜...你的小鱼干好像不够支付【全力注入】的 {FULL_RESTORE_COST} 条哦！")
                return
                
            new_fish_count = user_data['fish_count'] - FULL_RESTORE_COST
            new_stamina = MAX_STAMINA

            update_user_and_vault(user_id, {
                'fish_count': new_fish_count, 
                'daily_stamina': new_stamina
            }, FULL_RESTORE_COST, "鱼塘经营(贿赂)")
            consume_item("小鱼干", FULL_RESTORE_COST)
            try:
                await grant_achievement(bot, event, user_id, "拿小鱼干考验干部？")
            except Exception as e:
                print(f"[成就] 触发拿小鱼干考验干部失败: {e}")
            await matcher.finish(f"“嘿咻！感受猫娘的全力注入吧！”年年将双手贴在你的背后，一股暖流涌遍全身！\n（你的体力已完全恢复，当前为：{new_stamina}/{MAX_STAMINA}）")
        
        else:
            # 如果输入无效，使用 reject 重新提问
            await matcher.reject("年年没听清你的选择，请重新回复 1 或 2 哦！")


# ---
# 自动吃鱼干（自动恢复体力）系统开关
# ---
auto_bribe_matcher = on_command("自动打赏", aliases={"自动吃鱼干", "自动恢复体力"}, priority=5, block=True)

@auto_bribe_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    # 获取并切换状态
    current_state = user.get('auto_stamina_restore', False)
    new_state = not current_state
    update_user_assets_hybrid(user_id, {'auto_stamina_restore': new_state})
    
    if new_state:
        await grant_achievement(bot, event, user_id, "全自动猫娘提款机")
        await matcher.finish("“诶？以后只要你累了，我就可以直接从你的口袋里拿小鱼干买零食吃了吗？”\n年年眼睛一亮，尾巴开心地摇了起来：“好耶！一言为定！以后钓鱼没力气了，本猫娘会自动给你【全力注入】的喵！”\n（已开启【自动打赏】：钓鱼时体力不足，将自动扣除200小鱼干恢复全部体力）")
    else:
        await matcher.finish("“哼，小气鬼，还怕我多吃你几条小鱼干不成！”年年撇了撇嘴。\n（已关闭【自动打赏】：体力不足时将停止钓鱼并给出提示）")


# 5. 钓鱼主指令
fishing_matcher = on_command("钓鱼", priority=5, block=True)

# 钓鱼神罚系统参数
FISHING_PUNISHMENT_TRIGGER_COUNT = 21 # 每日钓鱼达到21次，将触发神罚
FISHING_PUNISHMENT_PENALTY_RATE = 0.2 # 惩罚扣除当前小鱼干的20%
FISHING_PUNISHMENT_MIN_PENALTY = 100 # 最小惩罚数量为100条小鱼干

@fishing_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    print("--- [诊断] 进入 fishing_matcher ---")
    user_id = str(event.user_id)
    stamina_cost = int(get_group_blessing_effect(
        str(event.group_id), "fishing_stamina_cost", FISHING_STAMINA_COST
    ))
    fishing_trigger_count = FISHING_PUNISHMENT_TRIGGER_COUNT + int(get_group_blessing_effect(
        str(event.group_id), "fishing_daily_bonus", 0
    ))
    # 在函数开始时，一次性读取所有需要的数据到“工作副本”中
    # 后续所有操作都先修改这些本地变量，最后统一写入数据库
    user_data = get_or_create_user(user_id)
    vault_profit = 0

# 在所有操作开始前，拍下最初始的完整快照，存为不可变的参照物
    original_active_buffs = copy.deepcopy(user_data.get('active_buffs', []))
    
    # 正常加载供后续操作和消耗的 buff 列表
    active_buffs = user_data.get('active_buffs', [])


    # “深海赌徒的抉择”超时惩罚机制
    pending_fish_data = user_data.get('gambler_hook_pending_fish')
    if pending_fish_data:
        # 设定5分钟的超时时间 (300秒)
        if time.time() - pending_fish_data.get('timestamp', 0) > 300:
            fish_name = pending_fish_data['name']
            
            # 执行惩罚：仅清空数据库中的状态，不发还任何渔获
            user_data['gambler_hook_pending_fish'] = None # 首先更新内存中的数据副本
            update_user_assets_hybrid(user_id, {
                'gambler_hook_pending_fish': None # 将数据库中的暂存状态清空
            })
            
            # 发送惩罚通知。
            await matcher.send(f"“哼，动作太慢了！”年年看着你犹豫不决的样子摇了摇头，“因为你的迟疑，上次钓到的【{fish_name}】已经挣脱鱼线，溜回深渊里去了！下次可要果断一点！”")
            # 此处不使用 matcher.finish()，让程序在提示后继续向下执行本次的钓鱼指令

    inventory = user_data.get('inventory', [])

    active_buffs = user_data.get('active_buffs', [])
    fish_count = user_data.get('fish_count', 0)
    daily_stamina = user_data.get('daily_stamina', 0)
    total_fishing_count = user_data.get('total_fishing_count', 0)
    favorability = user_data.get('favorability', 0)
    consecutive_fishing_days = user_data.get('consecutive_fishing_days', 0)

    # 在所有逻辑开始前，先增加人气值
    increase_daily_popularity(user_id, str(event.group_id))
    # ---

    # a. 体力与日期重置 (仅在内存中修改)
    today = date.today().isoformat()
    last_fishing_date_str = user_data.get('last_fishing_date', '1970-01-01')
    daily_fishing_count = user_data.get('daily_fishing_count', 0)
    is_new_day = False 

    if last_fishing_date_str != today:
        # 如果是新的一天，重置每日钓鱼计数
        daily_fishing_count = 0
        is_new_day = True 
        daily_stamina = MAX_STAMINA # 重置钓鱼体力。

    # 钓鱼次数+1
    daily_fishing_count += 1
    # 将新的钓鱼次数暂时存入 user_data，以便后续统一更新
    user_data['daily_fishing_count'] = daily_fishing_count

    if daily_fishing_count > fishing_trigger_count:
        inventory = user_data.get('inventory', [])
        if '神罚豁免券' in inventory:
            inventory.remove('神罚豁免券')
            consume_item("神罚豁免券", 1)

            daily_fishing_count = 1
            user_data['daily_fishing_count'] = 1
            user_data['inventory'] = inventory 

            update_user_assets_hybrid(user_id, {
                    'inventory': inventory, 
                    'daily_fishing_count': 1
            }) 
            
            response_text = (
                    "“呜哇！这、这个神圣的光芒...好耀眼！”\n"
                    "年年看到【神罚豁免券】化作的光之护盾，惊讶得捂住了嘴，随即叉着腰，有点不甘心地哼了一声：\n"
                    "“哼，好吧好吧！看在这东西的份上，本姑娘今天就大发慈悲，假装忘记你已经钓了多少次好了！”\n\n"
                    "（金光似乎也影响了你的记忆，你感觉精力充沛，仿佛今天才刚刚开始。你的每日钓鱼次数已被重置！）"
            )
            await matcher.send(MessageSegment.at(user_id) + " " + response_text)
            # 豁免后，依然可以继续后续的钓鱼流程

        elif '一枚勿忘我' in inventory and random.random() < 0.5:
            daily_fishing_count = 1
            user_data['daily_fishing_count'] = 1
            
            update_user_assets_hybrid(user_id, {
                'daily_fishing_count': 1
            }) 
            
            response_text = (
                "“喂！你这家伙钓得也太多了吧！鱼塘里的鱼都……”\n"
                "年年刚想一把抢过你的鱼竿，目光却忽然落在了你带着的【一枚勿忘我】上。微弱的光芒让她动作一滞。\n"
                "“……好啦好啦，看在这个的份上，今天就对你网开一面吧，不过下不为例哦！”\n"
                "（那柔和的光芒安抚了年年，你的每日钓鱼次数已被重置！）"
            )
            await matcher.send(MessageSegment.at(user_id) + " " + response_text)
        else:
            # 计算惩罚值
            penalty = max(FISHING_PUNISHMENT_MIN_PENALTY, int(user_data['fish_count'] * FISHING_PUNISHMENT_PENALTY_RATE))
            penalty = min(penalty, user_data['fish_count']) # 最多罚到倾家荡产

            if penalty > 0:
                new_fish_count = user_data['fish_count'] - penalty
                update_user_and_vault(
                    user_id, {'fish_count': new_fish_count}, penalty, "没收罚款"
                )
                consume_item("小鱼干", penalty)
                try:
                    await grant_achievement(bot, event, user_id, "钓鱼界的时间管理大师")
                except Exception as e:
                    print(f"[成就] 触发钓鱼界的时间管理大师失败: {e}")
                await matcher.finish(f"“喂！你这家伙钓得也太多了吧！鱼塘里的鱼都被你吓跑了，我都要没东西吃了！”\n年年气鼓鼓地叉着腰，一把抢过你的鱼竿：“作为惩罚，没收你【{penalty}】条小鱼干！今天不许再钓了！哼！”")
                return
            else: # 如果身上没钱，就只给个警告
                await matcher.finish("“你这家伙，不仅把鱼塘都快钓空了，自己口袋里也是空空如也！”\n年年叹了口气：“算了算了，今天不许再钓了，快去赚点小鱼干再来吧！”")
                return

    # 检查连续钓鱼频率。
    fishing_timestamps = user_data.get('fishing_timestamps', [])

    # 1. 过滤掉所有不在时间窗口内的时间戳，只保留最近的记录
    now = time.time()
    valid_timestamps = [t for t in fishing_timestamps if now - t < SPAM_FISHING_TIMEFRAME]

    # 2. 检查在时间窗口内的钓鱼次数是否超限
    if len(valid_timestamps) >= SPAM_FISHING_LIMIT:
        if '神罚豁免券' in inventory:
            inventory.remove('神罚豁免券')
            consume_item("神罚豁免券", 1)
            user_data['inventory'] = inventory
            # 豁免后，仍然记录本次行为，但不触发惩罚
            valid_timestamps.append(now)
            user_data['fishing_timestamps'] = valid_timestamps
            update_user_assets_hybrid(user_id, {'inventory': inventory, 'fishing_timestamps': valid_timestamps})
            
            await matcher.send(MessageSegment.at(user_id) + " " + "“你怎么钓得这么快呀！我都快跟不上啦！”年年刚想抱怨，但你背包里的【神罚豁免券】发出了一阵柔和的光芒，安抚了她焦躁的情绪。\n“好吧好吧，看在这个的份上，这次就不说你啦！但你慢一点嘛！”\n（你的“神罚豁免券”保护了你免受频率惩罚）")
            # 注意：此处不中断，让玩家可以继续钓鱼

        elif '一枚勿忘我' in inventory and random.random() < 0.5:
            # 豁免后，仍然记录本次行为，但不触发惩罚，不消耗道具
            valid_timestamps.append(now)
            user_data['fishing_timestamps'] = valid_timestamps
            update_user_assets_hybrid(user_id, {'fishing_timestamps': valid_timestamps})
            
            response_text = (
                "“你钓得也太……”年年刚想发作，却看到你身上的【一枚勿忘我】闪着微光。“……算了，慢慢钓吧，别把线弄断了。”\n"
                "（你的“一枚勿忘我”发挥了作用，安抚了年年，免除了本次的频率惩罚）"
            )
            await matcher.send(MessageSegment.at(user_id) + " " + response_text)

        else:
            # 执行频率惩罚
            penalty = max(SPAM_PUNISHMENT_MIN_PENALTY, int(user_data['fish_count'] * SPAM_PUNISHMENT_PENALTY_RATE))
            penalty = min(penalty, user_data['fish_count']) # 最多罚到倾家荡产

            if penalty > 0:
                new_fish_count = user_data['fish_count'] - penalty
                consume_item("小鱼干", penalty)
            # 将没收的罚款计入年年小金库
                # ---
                # 惩罚后，清空时间戳记录，相当于让用户“冷静期”结束，可以重新开始计数
                user_data['fishing_timestamps'] = []
                update_user_and_vault(
                    user_id,
                    {'fish_count': new_fish_count, 'fishing_timestamps': []},
                    penalty,
                    "没收罚款",
                )
                await matcher.finish(MessageSegment.at(user_id) + " " + f"“喂！你是不是太激动啦！钓那么快，鱼线都要打结了！”\n年年双手叉腰，气鼓鼓地按住你的鱼竿：“休息，休息一下！你这样会把鱼都吓跑的！作为惩罚，没收你【{penalty}】条小鱼干冷静一下！”\n（由于你在短时间内钓鱼过于频繁，受到了惩罚）")
                return
            else:
                user_data['fishing_timestamps'] = []
                update_user_assets_hybrid(user_id, {'fishing_timestamps': []})
                await matcher.finish("“停停停！你钓得太快了，而且你都没有小鱼干了！”\n年年叉着腰看着你：“没钱还这么激动，真拿你没办法！先去赚点小鱼干再来吧，记得要慢一点哦！”")
                return

    # 3. 如果没有超限，记录本次钓鱼的时间戳，并更新到工作副本中
    valid_timestamps.append(now)
    user_data['fishing_timestamps'] = valid_timestamps

    # b. 先检查冷却；冷却中的指令绝不能触发自动打赏扣款。
    current_time = time.time()
    if user_id in fishing_cooldowns and current_time - fishing_cooldowns[user_id] < FISHING_COOLDOWN:
        print(f"--- [诊断] 用户 {user_id} 处于冷却中，准备退出 ---")
        remaining = int(FISHING_COOLDOWN - (current_time - fishing_cooldowns[user_id]))
        await matcher.finish(f"鱼塘也需要休息一下，请 {remaining} 秒后再来钓鱼吧！")
        return

    # c. 检查体力
    auto_restored_text = ""
    if daily_stamina < stamina_cost:
        # 拦截：检查是否开启了自动打赏
        if user_data.get('auto_stamina_restore', False):
            FULL_RESTORE_COST = 200
            if fish_count >= FULL_RESTORE_COST:
                # 后台静默扣费与体力拉满
                consume_item("小鱼干", FULL_RESTORE_COST)
                fish_count -= FULL_RESTORE_COST
                user_data['fish_count'] = fish_count
                daily_stamina = MAX_STAMINA
                user_data['daily_stamina'] = daily_stamina
                
                update_user_and_vault(
                    user_id,
                    {'fish_count': fish_count, 'daily_stamina': daily_stamina},
                    FULL_RESTORE_COST,
                    "鱼塘经营(贿赂)",
                )
                
                auto_restored_text = "（🐾 体力耗尽触发【自动打赏】：已自动上供200小鱼干，年年为你进行了全力注入！）\n"
            else:
                print(f"--- [诊断] 用户 {user_id} 自动打赏失败：余额不足 ---")
                await matcher.finish(f"你今天的体力耗尽啦！而且你的小鱼干（当前：{fish_count}条）不足以触发自动打赏（需要{FULL_RESTORE_COST}条）。\n年年叹了口气：“想让我加班，钱又没带够，乖乖休息去吧！”")
                return
        else:
            print(f"--- [诊断] 用户 {user_id} 体力不足({daily_stamina})，准备退出 ---")
            await matcher.finish(f"你今天的体力已经耗尽啦（{daily_stamina}/{MAX_STAMINA}）！\n（提示：使用「/全力注入」可一键拉满体力，或使用「/自动打赏」开启无缝连续钓鱼~）")
            return

    if "小杂鱼之王" in inventory:
        last_king_trigger = user_data.get('last_trash_king_trigger_date', '1970-01-01')
        if last_king_trigger != today and random.random() < 0.15: # 每日限1次，15%概率触发
            daily_stamina -= stamina_cost # 依然正常消耗体力，防止白嫖刷鱼
            
            produce_item("小杂鱼", 10)
            produce_item("新鲜的鱼肉", 10)
            for _ in range(10):
                inventory.append("小杂鱼")
                inventory.append("新鲜的鱼肉")
            
            update_user_assets_hybrid(user_id, {
                'inventory': inventory,
                'last_trash_king_trigger_date': today,
                'daily_stamina': daily_stamina,
                'last_fishing_date': today,
                'daily_fishing_count': daily_fishing_count,
                'total_fishing_count': total_fishing_count + 1
            })
            
            update_task_progress(user_id, 'fishing')
            fishing_cooldowns[user_id] = current_time
            
            response = (
                f"{auto_restored_text}你正准备挂鱼饵，背包里的【小杂鱼之王】突然发出了威严的“吧唧吧唧”声！\n"
                f"水面瞬间沸腾了，十条【小杂鱼】像听到号召的士兵一样，排着整齐的队列自动跃出水面，跳进了你的桶里！\n"
                f"“喵啊？！”年年瞪大了眼睛，下巴都快掉下来了，“这、这就是王者的霸气吗...但是为什么全是最不值钱的杂鱼啊喂！今晚只能吃杂鱼宴了吗呜呜呜...”\n"
                f"（你未消耗鱼饵，但消耗了{stamina_cost}点体力。由于【小杂鱼之王】的威压，你获得了【小杂鱼】x10，【新鲜的鱼肉】x10！）"
            )
            await matcher.finish(MessageSegment.at(user_id) + "\n" + response)
            return

    # 2. 成本计算（消耗物品或鱼干）
    use_lucky_bait = False
    use_advanced_bait = False
    use_catgod_proof = False
    print(f"--- [诊断] 用户 {user_id} 所有检查通过，准备执行核心钓鱼逻辑 ---")
    cost_is_covered = False
    paid_with_fish = False  # 所有分支共用，避免特殊事件重复扣除鱼饵费用。
    cost_message = ""

    # a. 检查并消耗主动Buff，优先度: 猫神渔凭 > 幸运鱼饵
    # 创建一个临时列表用于安全迭代和删除
    temp_buff_list = list(active_buffs)
    # 优先检查并消耗“猫神渔凭”
    for buff in temp_buff_list:
        if isinstance(buff, dict) and buff.get("name") == "猫神渔凭":
            use_catgod_proof = True
            cost_is_covered = True
            consume_item("猫神渔凭", 1) # 记录消耗
            active_buffs.remove(buff)
            cost_message = "你使用了神圣的【猫神渔凭】"
            break  # 消耗成功，跳出循环

    # 如果没有使用最高级凭证，再检查“幸运鱼饵”
    if not use_catgod_proof:
        for buff in temp_buff_list:
            if isinstance(buff, dict) and buff.get("name") == "幸运鱼饵":
                use_lucky_bait = True
                cost_is_covered = True
                consume_item("幸运鱼饵", 1) 
                active_buffs.remove(buff)  
                cost_message = "你使用了为这次钓鱼精心准备的【幸运鱼饵】"
                break

# b. 如果没有主动Buff，则检查并消耗背包中的鱼饵
    use_top_secret_bait = None # 记录使用了哪款绝密鱼饵
    
    if not cost_is_covered:
        # 首先检查是否有绝密鱼饵（优先级最高）
        for secret_bait in TOP_SECRET_BAITS.keys():
            if secret_bait in inventory:
                use_top_secret_bait = secret_bait
                cost_is_covered = True
                consume_item(secret_bait, 1)
                inventory.remove(secret_bait)
                cost_message = f"你小心翼翼地挂上了绝密鱼饵【{secret_bait}】"
                break
                
        # 如果没有绝密鱼饵，则检查高级鱼饵
        if not cost_is_covered and "高级鱼饵" in inventory:
            use_advanced_bait = True
            cost_is_covered = True
            consume_item("高级鱼饵", 1) # 记录消耗
            inventory.remove("高级鱼饵")  # 在内存中的列表上操作
            cost_message = "你使用了1個【高级鱼饵】"
        # 检查普通鱼饵
        elif not cost_is_covered and "普通鱼饵" in inventory:
            cost_is_covered = True
            consume_item("普通鱼饵", 1) # 记录消耗。
            inventory.remove("普通鱼饵")  # 在内存中的列表上操作
            cost_message = "你使用了1個【普通鱼饵】"

    # c. 如果都没有，则消耗小鱼干
    if not cost_is_covered:
        if fish_count >= FISHING_COST:
            consume_item("小鱼干", FISHING_COST) # 记录消耗
            fish_count -= FISHING_COST  # 在内存中的变量上操作
            paid_with_fish = True
            cost_message = f"你花费了 {FISHING_COST} 条小鱼干买了鱼饵"

            vault_profit = 3

        else:
            await matcher.finish(f"{auto_restored_text}哎呀，你的鱼饵用完了，小鱼干也不够啦！你需要拥有特殊鱼饵或至少{FISHING_COST}条小鱼干才能钓鱼哦。")
            return

    # 设置冷却
    fishing_cooldowns[user_id] = current_time

    # 钓鱼道具耐久度消耗
    durability_break_messages = []
    # 检查专业钓鱼竿
    if "专业钓鱼竿" in inventory:
        user_data, break_message = consume_item_durability(user_data, "专业钓鱼竿")
        if break_message:
            durability_break_messages.append(break_message)
    
    # 检查寻宝鱼线
    if "寻宝鱼线" in inventory:
        user_data, break_message = consume_item_durability(user_data, "寻宝鱼线")
        if break_message:
            durability_break_messages.append(break_message)
    
    # 在发送钓鱼消息前，先播报损坏信息
    if durability_break_messages:
        await grant_achievement(bot, event, user_id, "断竿之痛")
        await bot.send(event, message="\n".join(durability_break_messages))
        await asyncio.sleep(1)

    # 3. 发送等待消息
    final_send_message = ""
    if use_catgod_proof:
        final_send_message = (f"{cost_message}，你感到整个鱼竿都在嗡嗡作响、散发着金光！\n"
                              f"你消耗了{stamina_cost}点体力，将这股力量注入鱼线奋力抛出！\n"
                              f"一道圣光砸入水中，整个鱼塘都沸腾了，仿佛水下的所有生物都在朝拜！")
    elif use_lucky_bait:
        # 描述使用幸运鱼饵并一次性抛出的动作
        final_send_message = (f"{cost_message}，你将其挂上鱼钩，"
                              f"消耗了{stamina_cost}点体力后奋力将鱼竿甩出！\n"
                              f"闪闪发光的鱼饵在空中划出漂亮的弧线，落水后，整个鱼群都骚动了起来！")
    elif use_advanced_bait:
        # 描述使用高级鱼饵并抛出的动作，然后描述水中效果
        final_send_message = (f"{cost_message}，你消耗了{stamina_cost}点体力将鱼线抛入水中。\n"
                              f"鱼饵在水下散发着诱人的微光，你感觉水底传来阵阵异动...")
    else:
        # 普通鱼饵的描述，使其更连贯
        final_send_message = (f"{cost_message}，你将鱼饵仔细挂好，"
                              f"消耗了{stamina_cost}点体力后熟练地甩出鱼竿，静静等待鱼儿上钩...")

# ---
    remaining_stamina = daily_stamina - stamina_cost
    
    # 针对不同体力状态，设计可爱的猫娘动态文案
    if remaining_stamina > 30:
        final_send_message += f"\n（🐾 你今天还剩 {remaining_stamina}/{MAX_STAMINA} 点体力哦，继续加油喵！）"
    elif remaining_stamina > 0:
        final_send_message += f"\n（🐾 体力只剩 {remaining_stamina}/{MAX_STAMINA} 点了哦...）"
    else:
        final_send_message += f"\n（🐾 呼...体力已经耗尽啦（0/{MAX_STAMINA}）！钓完这次就乖乖去休息，或者用「/自动打赏」让我帮你代劳吧喵~）"
    # ---

    final_send_message = auto_restored_text + final_send_message
    await matcher.send(MessageSegment.at(user_id) + "\n" + final_send_message)

    # 在此处立即扣除体力并写入数据库，确保任何中断流程的事件(如深海赌徒)发生前，体力已被消耗。
    daily_stamina -= stamina_cost
    update_user_assets_hybrid(user_id, {'daily_stamina': daily_stamina})

    await asyncio.sleep(random.uniform(2, 4))

    # 这些稀有随行事件必须发生在一次合法钓鱼已经通过日期、次数、频率、
    # 冷却、体力与鱼饵检查之后。概率和原有剧情保持不变，但不能再靠
    # 无体力、冷却中或无鱼饵的指令反复碰运气。
    def settle_companion_event(extra_updates=None):
        fresh_user_data = get_or_create_user(user_id)
        actual_cost = FISHING_COST if paid_with_fish else 0
        payload = {
            'fish_count': max(
                0, fresh_user_data.get('fish_count', 0) - actual_cost
            ),
            'inventory': inventory,
            'daily_stamina': daily_stamina,
            'last_fishing_date': today,
            'daily_fishing_count': daily_fishing_count,
            'total_fishing_count': (
                fresh_user_data.get('total_fishing_count', 0) + 1
            ),
            'fishing_timestamps': user_data.get('fishing_timestamps', []),
            'item_durability': user_data.get('item_durability', {}),
        }
        if active_buffs != original_active_buffs:
            payload['active_buffs'] = active_buffs
        if extra_updates:
            payload.update(extra_updates)
        if vault_profit:
            update_user_and_vault(
                user_id, payload, vault_profit, "鱼塘经营(鱼饵)"
            )
        else:
            update_user_assets_hybrid(user_id, payload)
        update_task_progress(user_id, 'fishing')

    # 【小杂鱼王庭事件】
    # 只有一次合法抛竿完成后才判定，冷却中、体力不足或没有鱼饵时不会碰运气。
    if (
        "小杂鱼之王" in inventory
        and random.random() < TRASH_KING_ASSASSINATION_CHANCE
    ):
        inventory.remove("小杂鱼之王")
        consume_item("小杂鱼之王", 1)
        settle_companion_event()
        await matcher.finish(random.choice(TRASH_KING_ASSASSINATION_EVENTS))
        return

    # 【鲤鱼王跃龙门事件】
    if (
        "蓄势待发的鲤鱼王" in inventory
        and random.random() < 0.005
    ):
        consume_item("蓄势待发的鲤鱼王", 1)
        inventory.remove("蓄势待发的鲤鱼王")

        # 同类吞噬机制：如果已有龙，直接化为10点进度
        if "瀚海龙神" in inventory or "汐流之龙" in inventory:
            dragon_name = (
                "瀚海龙神" if "瀚海龙神" in inventory else "汐流之龙"
            )
            if dragon_name == "瀚海龙神":
                # 满级龙吞噬，不加无效进度，改为恢复护主次数
                shield_count = max(
                    0, user_data.get('dragon_shield_count', 0) - 1
                )
                settle_companion_event({
                    'dragon_shield_count': shield_count,
                })
                await matcher.finish(
                    "就在鲤鱼王即将跃过龙门的瞬间，你背包里的【瀚海龙神】化作一道温柔的水流冲天而起！\n"
                    "它优雅地绕着跃入半空的【蓄势待发的鲤鱼王】盘旋了一圈，鲤鱼王化作点点星光融入了它的鳞片中。\n"
                    "（龙吸收了同族的星光，恢复了 1 次护主抵挡次数！）"
                )
                return

            # 汐流之龙吞噬，增加进度并判断是否当场进化
            new_progress = user_data.get('dragon_rare_fish_count', 0) + 10
            if new_progress >= 100:
                inventory.remove("汐流之龙")
                consume_item("汐流之龙", 1)
                inventory.append("瀚海龙神")
                produce_item("瀚海龙神", 1)
                settle_companion_event({'dragon_rare_fish_count': 0})
                await matcher.finish(
                    "就在鲤鱼王奋力跃向半空的瞬间，你背包里的【汐流之龙】化作一道清澈的水流冲天而起！\n"
                    "它温柔地将鲤鱼王包裹，两者的光芒在半空中交汇融合！\n"
                    "水花四溅，甚至溅了旁边看热闹的年年一身！在彩虹般的折射光中，【汐流之龙】褪去了稚嫩的鳞片，化作了更加神圣优雅的——【瀚海龙神】！"
                )
                return

            settle_companion_event({
                'dragon_rare_fish_count': new_progress,
            })
            await matcher.finish(
                "就在鲤鱼王奋力跃向半空的瞬间，你背包里的【汐流之龙】化作水流冲天而起！\n"
                "它一口将鲤鱼王化作的星光吞下，满意地打了个水嗝。\n"
                f"（你的龙吸收了同类的奇妙能量，进化进度大幅增加 +10！当前进度：{new_progress}/100）"
            )
            return

        evolved_dragon = "汐流之龙"
        produce_item(evolved_dragon, 1)
        inventory.append(evolved_dragon)
        settle_companion_event()
        await grant_achievement(bot, event, user_id, "这也能变龙？！")
        response = (
            "就在你抛出鱼竿的瞬间，水面泛起了一阵奇异的涟漪。一道如梦似幻的微型水柱升腾而起，在月光下折射出‘龙门’的幻影！\n\n"
            "你背包里的【蓄势待发的鲤鱼王】仿佛受到了某种感召，自己蹦了出来，甩着尾巴奋力向着水柱逆流而上！\n"
            "“哇啊！它、它自己动了！加油啊笨鱼！别掉下来啦！” 年年紧张地抓着你的袖子，耳朵都竖了起来。\n\n"
            "在经历数次跌落后，它终于跃过了水柱的顶端！一阵温暖的蓝色光芒包裹了它，光芒散去后，一条身姿轻盈、如水流般优雅的【汐流之龙】绕着你们欢快地游动了一圈，随后化作一枚水滴印记，融入了你的背包。\n\n"
            "【恭喜！你的鲤鱼王完成了华丽的蜕变，化为了“汐流之龙”！】\n"
            "（你获得了永久伙伴【汐流之龙】，使用「/与龙共鸣」听听它的声音吧！）"
        )
        await matcher.finish(response)
        return

    if (
        "海绵宝宝" in inventory
        and "派大星" in inventory
        and "海王的信物" not in inventory
        and random.random() < 0.005
    ):
        consume_item("海绵宝宝", 1)
        consume_item("派大星", 1)
        produce_item("海王的信物", 1)
        inventory.remove("海绵宝宝")
        inventory.remove("派大星")
        inventory.append("海王的信物")
        settle_companion_event()
        await grant_achievement(bot, event, user_id, "谁住在深海的大菠萝里？")
        response = (
            "就在你抛出鱼竿的瞬间，你背包里的【海绵宝宝】和【派大星】突然自己跳了出来，手拉着手，散发出奇妙的光芒！\n"
            "它们在空中融合成一个光球，缓缓落入你的手中，变成了一枚刻有三叉戟的古老信物！\n\n"
            "“哔哔哔...我的朋友...大海的...秘密...”\n"
            "你似乎听到了来自信物的微弱声音。\n"
            "【你失去了“海绵宝宝”和“派大星”，但获得了传说中的“海王的信物”！】"
        )
        await matcher.finish(response)
        return

    # 4. 核心概率计算
    mood = bot_state.get("current_mood")
    active_event = bot_state.get('active_event')
    # 检查事件是否存在且尚未过期
    if active_event and time.time() >= active_event.get('end_time', float('inf')):
        # 在清除事件前，先将其名称保存下来，用于日志打印
        expired_event_name = active_event.get('name', '未知事件') 
        
        # 安全地清除事件
        bot_state['active_event'] = None # 事件已过期，主动清除
        save_bot_state()
        active_event = None # 清除本地变量
        
        # 使用保存好的名称来打印日志，避免访问 NoneType
        print(f"[全局事件检查] 检测到过期的事件 “{expired_event_name}” 并已自动清除。")

    is_pond_cursed = active_event and active_event.get('name') in ["神罚降临", "深渊污染"]
    time_period = get_time_period()  
    current_weather = daily_weather()
    current_weights = calculate_current_weights(
        weights, fishes, prices, mood, is_pond_cursed, time_period, active_event,
        get_group_blessing_effect(str(event.group_id), "fishing_trash_weight_multiplier", 1.0),
        weather=current_weather,
    )

    # a. 应用被动Buff和装备效果
    current_weights = _apply_passive_fishing_buffs(current_weights, user_data)

    # b. 应用并消耗计次型Buff
    buffs_to_remove = []
    temp_buff_list_for_use = list(active_buffs)
    for buff in temp_buff_list_for_use:
        if not isinstance(buff, dict):
            continue

        buff_name = buff.get("name")
        if buff_name == "鱼塘清洁工":
            for i, f_name in enumerate(fishes):
                if f_name in ["破靴子", "水草", "破渔网"]:
                    current_weights[i] *= 0.1
            buff['uses'] -= 1
        elif buff_name == NEW_FISHING_ITEM:  # "愿者上钩香料"
            for i, f_name in enumerate(fishes):
                if prices[i] > 35:
                    current_weights[i] *= 1.2
            buff['uses'] -= 1
        elif buff_name == "鱼王面包":
            # 排除垃圾渔获。
            for i, f_name in enumerate(fishes):
                if f_name in ["破靴子", "水草", "破渔网"]:
                    current_weights[i] = 0
            # 效果2：大幅提升稀有鱼概率
            for i, price in enumerate(prices):
                if price >= 35:  # 稀有鱼的标准 (价格>=35)
                    current_weights[i] *= 3  # 概率提升至3倍
            buff['uses'] -= 1
        # 应用钓鱼增益效果。
        elif buff_name == "怀旧渔网之忆":
            # 效果：大幅提升所有“垃圾”和“小杂鱼”的权重
            for i, f_name in enumerate(fishes):
                if f_name in ["破靴子", "水草", "破渔网", "一小撮奇怪的沙子", "小杂鱼"]:
                    current_weights[i] *= 20.5 # 权重提升至20.5倍，效果更显著！
            buff['uses'] -= 1 # 消耗一次使用次数
        
        elif buff_name == "龙之力":
            expire_time = buff.get("expires_at", buff.get("timestamp", 0) + buff.get("duration", 0))
            if time.time() < expire_time:
                bonus_multiplier = buff.get("fishing_bonus", 1.3)
                for i, f_name in enumerate(fishes):
                    if max_weights[i] > 5.0 and prices[i] > 0:
                        current_weights[i] *= bonus_multiplier
            else:
                # 过期则加入清理列表
                if buff not in buffs_to_remove:
                    buffs_to_remove.append(buff)

        if buff.get('uses', -1) == 0:
            buffs_to_remove.append(buff)

    if buffs_to_remove:
        active_buffs[:] = [b for b in active_buffs if b not in buffs_to_remove]

# c. 应用主动使用的鱼饵效果
    if use_catgod_proof:
        # 猫神渔凭效果：必定获得稀有或以上品质的物品！
        for i, f_name in enumerate(fishes):
            # 1. 安全获取该物品在图鉴中定义的稀有度，如果没有定义则默认为"常见"
            rarity = FISH_RARITY_LABELS.get(f_name, "常见")
            
            # 2. 动态拦截：凡是归类为垃圾、常见、不常见的，权重全部无情清零
            if rarity in ["垃圾", "常见", "不常见"]:
                current_weights[i] = 0
            # 3. 动态提权：价格>25的，或者属于特殊彩蛋、传说的物品，权重放大10倍
            elif prices[i] > 25 or rarity in ["特殊", "传说"]:
                current_weights[i] *= 10

    elif use_top_secret_bait:
        targets = TOP_SECRET_BAITS[use_top_secret_bait]["targets"]
        
        # 根据动态权重计算鱼饵加成，目标概率下限为 50%，叠加上限为 85%。
        # 第一步：清理垃圾并初步压制非目标鱼类
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网", "一小撮奇怪的沙子"]:
                current_weights[i] = 0  # 绝密鱼饵自带防空军属性！
            elif f_name not in targets:
                current_weights[i] *= 0.5  # 进一步压制非目标鱼类的权重
                
        # 第二步：计算当前（已包含其他Buff）的目标与非目标总权重
        target_weight_sum = sum(current_weights[i] for i, f_name in enumerate(fishes) if f_name in targets)
        other_weight_sum = sum(current_weights[i] for i, f_name in enumerate(fishes) if f_name not in targets)
        
        if target_weight_sum > 0:
            if other_weight_sum == 0:
                pass # 已经100%是目标鱼，无需额外处理
            else:
                # 鱼饵的基础保底目标概率设为 55%
                base_target_prob = 0.55
                # 计算当前已被buff加成后的实际目标概率
                current_prob = target_weight_sum / (target_weight_sum + other_weight_sum)
                
                # 动态目标概率：在当前概率基础上额外提升40%，但硬封顶在85%，防止概率爆炸
                final_target_prob = max(base_target_prob, min(0.85, current_prob + 0.40))
                
                # 反推为了达到 final_target_prob，目标鱼类需要的总权重
                target_weight_sum_new = (final_target_prob * other_weight_sum) / (1.0 - final_target_prob)
                
                # 计算需要对目标鱼施加的最终倍率
                dynamic_multiplier = target_weight_sum_new / target_weight_sum
                
                for i, f_name in enumerate(fishes):
                    if f_name in targets:
                        current_weights[i] *= dynamic_multiplier

    elif use_lucky_bait:
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 0.05
            elif prices[i] > 30:
                current_weights[i] *= 5
    elif use_advanced_bait:
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网"]:
                current_weights[i] *= 0.5
            elif prices[i] > 20:
                current_weights[i] *= 1.5

    prepared_fishing = None
    pending_fishing_plan = get_weather_preparation(user_id)
    if (
        pending_fishing_plan
        and str(pending_fishing_plan.get("target_date")) == date.today().isoformat()
        and str(pending_fishing_plan.get("system_name")) == "钓鱼"
        and str(pending_fishing_plan.get("option_name", "")).startswith("压浪")
    ):
        prepared_fishing = activate_weather_preparation(
            user_id,
            target_date=date.today().isoformat(),
            system_name="钓鱼",
            consume_use=True,
        )

    if random.random() < fishing_line_break_chance(
        current_weather, protected=bool(prepared_fishing)
    ):
        inventory.append("断掉的鱼线")
        produce_item("断掉的鱼线", 1)
        settle_companion_event()
        protection_text = "\n压浪锚已经替鱼线卸掉大半冲力，可这一股浪还是钻过了绳结。" if prepared_fishing else ""
        await matcher.finish(
            f"{weather_icon(current_weather)} 鱼线忽然绷成一条直线，紧接着“啪”地断开。"
            f"{protection_text}\n\n"
            "年年扑过去按住差点滑进水里的鱼竿，耳朵紧紧压低：\n"
            "“鱼饵被带走了……可断线我捡回来了。先把结怎么开的记住，别只顾着跟浪生气喵。”\n"
            "🧵 断掉的鱼线×1"
        )
        return

    # d. 抽奖
    chosen_index = random.choices(range(len(fishes)), weights=current_weights, k=1)[0]
    fish_name = fishes[chosen_index]

    fish_gain = 0
    response = ""
    bonus_text = ""
    bonus_details = [] 
    if prepared_fishing:
        bonus_text += (
            f"\n\n⚓ 提前绑好的压浪锚替鱼线卸着浪，"
            f"还护得住 {prepared_fishing['uses_remaining']} 竿。"
        )

    is_fish_king_bread_active = False
    temp_active_buffs = user_data.get('active_buffs', [])
    for buff in temp_active_buffs:
        if isinstance(buff, dict) and buff.get("name") == "鱼王面包" and buff.get("uses", 0) > 0:
            is_fish_king_bread_active = True
            break 

    # 鱼王面包生效时，将垃圾结果替换为鱼类
    if is_fish_king_bread_active and fish_name in ["破靴子", "水草", "破渔网", "一小撮奇怪的沙子"]:
        original_catch = fish_name
        # 强制替换为一条最常见的鱼，并重新获取其所有属性
        fish_name = "小杂鱼"
        chosen_index = fishes.index(fish_name)
        
        bonus_text += (
            f"\n\n【奇迹发生！】就在你拉上【{original_catch}】的瞬间，"
            "你背包里的【鱼王面包】突然发出一阵圣光，将其变成了一条活蹦乱跳的【小杂鱼】！"
            "（鱼王面包的效果保护了你免受空军之苦！）"
        )
        print(f"[鱼王面包|防线] 触发最终防线，将【{original_catch}】替换为【小杂鱼】。")

    # 5. 事件判定与奖励计算

    # 愤怒心情下的特殊事件判定
    if mood == "愤怒" and random.random() < 0.4: # 愤怒时，有40%的概率触发特殊事件
        if random.random() < 0.5: # 有 50% 概率损失本次渔获。
            # 事件1：毁掉渔获
            response = (
                f"你感觉鱼线一沉，刚要把【{fish_name}】拉出水面，年年突然“喵”地一声扑了过来！\n"
                f"“烦死了！不许钓！”她不由分说地对着你的鱼一通乱抓，可怜的【{fish_name}】瞬间变得破破烂烂，掉回了水里。\n"
                f"（年年毁掉了你的渔获，你什么都没得到，还损失了体力和鱼饵...）"
            )
            final_payload = {
                'fish_count': fish_count, # fish_count 在事件发生前已被扣除成本
                'inventory': inventory, # 背包可能消耗了鱼饵
                'active_buffs': active_buffs, # 主动buff可能被消耗
                'daily_stamina': daily_stamina,
                'last_fishing_date': today,
                'daily_fishing_count': daily_fishing_count,
                'total_fishing_count': total_fishing_count + 1,
                'fishing_timestamps': user_data.get('fishing_timestamps', []),
                'item_durability': user_data.get('item_durability', {}) 
            }
            update_user_assets_hybrid(user_id, final_payload)
            update_task_progress(user_id, 'fishing') # 别忘了更新每日任务
            await matcher.finish(response)
            return

        else:
            # 事件2：亲自下水抓鱼
            # 覆盖掉之前抽到的结果，直接给予奖励
            fish_name = "鳜鱼"
            chosen_index = fishes.index(fish_name)
            weight = round(random.uniform(min_weights[chosen_index], max_weights[chosen_index]), 2)
            value = int(weight * prices[chosen_index])
            fish_gain = value
            
            # 构建专属回复
            response = (
                f"正当你感觉一无所获时，年年突然气鼓鼓地一头扎进了水里！\n"
                f"“真是个没用的家伙，看我的！”片刻之后，她湿淋淋地从水里冒出头，嘴里还叼着一条肥美的【{fish_name}】！\n"
                f"她把鱼甩到你面前：“喏！拿去！({weight}kg)，价值【{value}】条小鱼干！别说我没照顾你！”\n"
                f"（虽然年年很生气，但她还是为你抓来了一条鱼！）"
            )

            fish_dex = user_data.get('fish_dex', {})
            if fish_name not in fish_dex:
                fish_dex[fish_name] = {'heaviest': weight, 'count': 1}
                response += f"\n\n【✨新发现!】你解锁了图鉴中的鱼类：{fish_name}！"
            else:
                fish_dex[fish_name]['count'] += 1
                if weight > fish_dex[fish_name]['heaviest']:
                    fish_dex[fish_name]['heaviest'] = weight
                    response += f"\n\n【破纪录!】你钓上来的这条{fish_name}重达{weight}kg，刷新了你的个人纪录！"
            
            # 2. 授予成就 (简化版，仅授予相关的)
            await grant_achievement(bot, event, user_id, "钓鱼佬绝不空军")
            await grant_achievement(bot, event, user_id, "稀有鱼捕获") # 鳜鱼属于稀有鱼

            # 3. 记录产出；鱼饵成本已在进入钓鱼流程时统一处理。
            produce_item("小鱼干", fish_gain)

           # 4. 更新数据库
            final_payload = {
                'fish_count': fish_count + fish_gain,
                'daily_stamina': daily_stamina, 
                'total_fishing_count': total_fishing_count + 1,
                'last_fishing_date': today, # 确保日期更新
                'daily_fishing_count': daily_fishing_count,
                'fish_dex': fish_dex,
                'inventory': inventory,                     # 补充遗漏的背包数据（消耗的鱼饵、损坏的鱼竿）
                # 【删除】 'active_buffs': active_buffs, (理由：交由下方的安全判定处理)
                'item_durability': user_data.get('item_durability', {}) # 补充耐久度更新
                
            }
            # 安全判定写入
            if active_buffs != original_active_buffs:
                final_payload['active_buffs'] = active_buffs

            update_user_assets_hybrid(user_id, final_payload)

            # 5. 调用每日任务
            update_task_progress(user_id, 'fishing')

            # 6. 发送消息并结束
            await matcher.finish(response)
            return

    fail_payload = {
        'fish_count': fish_count, 
        'inventory': inventory, 
        # 【删除】 'active_buffs': active_buffs, (理由：防止无条件全量覆盖引发的并发回档)
        'daily_stamina': daily_stamina,
        'last_fishing_date': today,
        'daily_fishing_count': daily_fishing_count,
        'total_fishing_count': total_fishing_count + 1,
        'fishing_timestamps': user_data.get('fishing_timestamps', []),
        'favorability': favorability, 
        'item_durability': user_data.get('item_durability', {})
    }
    
    # 将你优秀的防并发逻辑同步应用于失败结算
    if active_buffs != original_active_buffs:
        fail_payload['active_buffs'] = active_buffs

    if mood == "烦躁" and random.random() < 0.3:
        update_user_assets_hybrid(user_id, fail_payload)
        update_task_progress(user_id, 'fishing')
        await matcher.finish("“嘿！” 年年突然从旁边跳出来，对着你的鱼线就是一通喵喵拳！鱼线被弄得一团糟，鱼全吓跑了。\n“哼，让你钓鱼！吵死了！”她看起来很得意。")
        return

    if is_pond_cursed and random.random() < 0.2:
# 龙的护主判定 (3次抵挡机制)
        if "汐流之龙" in inventory or "瀚海龙神" in inventory:
            dragon_name = "瀚海龙神" if "瀚海龙神" in inventory else "汐流之龙"
            shield_count = user_data.get('dragon_shield_count', 0) + 1
            
            if shield_count >= 3:
                inventory.remove(dragon_name)
                consume_item(dragon_name, 1)
                inventory.append("休眠的龙蛋")
                produce_item("休眠的龙蛋", 1)
                fail_payload['inventory'] = inventory
                fail_payload['dragon_shield_count'] = 0
                update_user_assets_hybrid(user_id, fail_payload)
                update_task_progress(user_id, 'fishing')
                await matcher.finish(f"突然！一股阴冷黏稠的怪力从水下死死拽住了你的鱼竿！\n就在这千钧一发之际，背包里的【{dragon_name}】化作一道湛蓝的水幕挡在你的身前，替你承受了这恶毒的诅咒！\n然而，剧烈的冲击让它耗尽了力量，它发出微弱的呜咽，化作了一枚【休眠的龙蛋】落入你的手中...\n年年吓得死死抱住你的大腿：“呜呜呜...那是什么鬼东西...小龙它没事吧...”\n（你的龙为你抵挡了第3次灾难，免除了惩罚！请将龙蛋种入花盆重新孵化。）")
                return
            else:
                fail_payload['dragon_shield_count'] = shield_count
                update_user_assets_hybrid(user_id, fail_payload)
                update_task_progress(user_id, 'fishing')
                await matcher.finish(f"突然！一股阴冷黏稠的怪力从水下死死拽住了你的鱼竿！\n【{dragon_name}】发出一声清脆的龙吟跃出水面，纯净的水流瞬间将那股诅咒冲刷得一干二净！\n（你的龙为你抵挡了神罚诅咒，免除了好感度惩罚！当前抵挡疲劳度：{shield_count}/3）")
                return
        fail_payload['favorability'] -= 10
        update_user_assets_hybrid(user_id, fail_payload)
        update_task_progress(user_id, 'fishing')
        await matcher.finish("突然！一股阴冷而不祥的巨力从水下传来！你的鱼竿弯成了满月！\n“啪！”的一声，鱼线断了...你感觉这一定是来自鱼塘深处的诅咒。\n年年用看笨蛋的眼神看着你：“都说了现在水里有怪东西，你就是不听！真是个没用的家伙！”(好感度-10)")
        return

    is_abyss_cursed = active_event and active_event.get('name') == "深渊污染"
    if is_abyss_cursed and random.random() < 0.35: # 深渊污染断线概率极高 (35%)
# 龙的护主判定 (3次抵挡机制)
        if "汐流之龙" in inventory or "瀚海龙神" in inventory:
            dragon_name = "瀚海龙神" if "瀚海龙神" in inventory else "汐流之龙"
            shield_count = user_data.get('dragon_shield_count', 0) + 1
            
            if shield_count >= 3:
                inventory.remove(dragon_name)
                consume_item(dragon_name, 1)
                inventory.append("休眠的龙蛋")
                produce_item("休眠的龙蛋", 1)
                fail_payload['inventory'] = inventory
                fail_payload['dragon_shield_count'] = 0
                update_user_assets_hybrid(user_id, fail_payload)
                update_task_progress(user_id, 'fishing')
                await matcher.finish(f"猛然间！一条布满恶心吸盘的黑色触须破水而出，带着令人作呕的深渊气息扑向你！\n【{dragon_name}】毫不犹豫地冲上前，用水流凝结的利刃切断了触须！\n但深渊的污染让它痛苦地蜷缩起来，最终化作了一枚【休眠的龙蛋】...\n年年红着眼睛躲在你身后：“它...它为了保护我们...你一定要把它孵出来呀！”\n（你的龙为你抵挡了第3次灾难，免除了惩罚！请将龙蛋种入花盆重新孵化。）")
                return
            else:
                fail_payload['dragon_shield_count'] = shield_count
                update_user_assets_hybrid(user_id, fail_payload)
                update_task_progress(user_id, 'fishing')
                await matcher.finish(f"猛然间！一条布满恶心吸盘的黑色触须破水而出，带着令人作呕的深渊气息扑向你！\n【{dragon_name}】猛地窜出，召唤出一道漩涡将那恶心的触须狠狠绞碎！\n（你的龙为你抵挡了深渊污染，免除了好感度惩罚！当前抵挡疲劳度：{shield_count}/3）")
                return

        fail_payload['favorability'] -= 15
        update_user_assets_hybrid(user_id, fail_payload)
        update_task_progress(user_id, 'fishing')
        await matcher.finish("猛然间！一条粗壮且布满吸盘的黑色触须死死缠住了你的鱼钩！一股令人作呕的深渊气息将鱼线瞬间绷断！\n年年吓得眼泪都快出来了，全身的毛炸成了一团：“呜哇啊！水里有怪物！快跑呀两脚兽！”(好感度-15)")
        return

    if (
        fish_name in TRASH_KING_FATAL_CATCHES
        and "小杂鱼之王" in inventory
    ):
        inventory.remove("小杂鱼之王")
        consume_item("小杂鱼之王", 1)
        bonus_text += (
            f"\n\n你刚把【{fish_name}】拖近岸边，【小杂鱼之王】便挡在鱼群前，"
            "那顶小小的水草王冠在黑影里一闪，随后安静地漂回了水面。\n"
            "年年一把将王冠攥进爪心，尾巴慢慢垂了下来：“……不许看。本小姐会替它收好。水里的坏东西，迟早要还这笔账。”\n"
            "（四周的杂鱼悄悄散开，再没有谁发出声音。）"
        )

    # 处理特殊物品
    if fish_name == "年年的私房钱":
        # (1) 设置状态，表明下一步是处理私房钱选择
        state["step"] = "money_choice"

        # (2) 发送提问消息
        question_text = (
            MessageSegment.at(user_id) +
            "（你钓上来一个沉甸甸的防水荷包，打开一看，里面居然是年年藏起来的小鱼干！）\n"
            "年年看到后大惊失色：“呀！我的私房钱！你、你怎么把它钓上来了！快还给我！”\n\n"
            "你要怎么做？\n"
            "1. 【还给她】\n"
            "2. 【自己留下】\n"
            "（请直接回复 1 或 2）"
        )
        await matcher.send(question_text)

        # 结束当前处理，等待 receive 接收回复
        return

    # 处理“河神的提问”事件
    if fish_name == "河神的提问":
        # (1) 设置状态，表明下一步是处理金银年年选择
        state["step"] = "nian_choice"
        
        # (2) 发送提问消息
        question_text = (
            MessageSegment.at(user_id) +
            "你感觉鱼线一沉，但拉上来的不是鱼，而是一位...穿着白色连衣裙的迷你年年？！\n"
            "她悬浮在水面上，庄严地举起两只手，左手托着一个闪闪发光的【金年年玩偶】，右手托着一个亮晶晶的【银年年玩偶】。\n\n"
            "她用空灵的声音问你：“诚实的年轻人呦，你掉的是这个金年年，还是这个银年年呢？”\n\n"
            "你要怎么回答？\n"
            "1. 【金年年】\n"
            "2. 【银年年】\n"
            "3. 【都不是我掉的】\n"
            "（请直接回复 1, 2, 或 3）"
        )
        await matcher.send(question_text)
        
        # 结束当前处理，等待 receive 接收回复
        return

    if fish_name == "瓶中信":
        if random.random() < 0.6:  # 60%概率是秘密
            message_content = f"（年年的小秘密）：{random.choice(NIAN_NIAN_SECRETS)}"
        else:  # 40%概率是笑话
            message_content = f"（一则冷笑话）：{random.choice(RANDOM_JOKES)}"
        response = f"你钓上来一个古老的玻璃瓶，里面装着一张泛黄的纸条！\n上面写着：\n“{message_content}”"

    elif fish_name == "猫神的玩偶":
        # 增加一个随机判断，让事件更多样化
        if random.random() < 0.1: # 10%的概率触发获得月神的眼泪
            gift_item = "月神的眼泪"
            produce_item(gift_item, 1)
            inventory.append(gift_item)
            response = (
                f"你从水里捞上来一个湿漉漉的、但异常可爱的猫咪玩偶！\n"
                f"你注意到玩偶的眼睛里似乎噙着泪水，一滴晶莹的液体从眼角滑落，落入你的掌心，化作一颗蕴含着时光之力的【{gift_item}】！\n"
                f"（年年小声说：这是猫神大人因为思念谁而流下的眼泪吗...）"
            )
        else: # 90%的概率获得原有的猫神祝福
            gift_item = "猫神的祝福"
            produce_item(gift_item, 1) 
            inventory.append(gift_item)
            response = (
                f"你从水里捞上来一个湿漉漉的、但异常可爱的猫咪玩偶！\n"
                f"年年看到它后，眼睛一亮，用尊敬的语气说：“哇！这是传说中由猫神大人亲手制作并赐福的玩偶！我只在最古老的绘本上见过...你看，它脖子上的护身符，就是【{gift_item}】的证明！”\n"
                f"她小心翼翼地帮你取下护身符：“这份来自猫神大人的祝福，你就好好收下吧！这下钓鱼一定会有好运的！”"
            )

    elif fish_name == "万老师的原味上衣":
        response = "你钓上来一件湿漉漉的衣服，上面还残留着熟悉的味道...【万老师的原味上衣】？！\n年年闻了闻，嫌弃地后退一步：“呜哇！好浓的两脚兽的味道！快丢掉快丢掉！”"

    elif fish_name == "年年的日记本":
        diary_secrets = [
            "“X月X日，今天主人夸我可爱了，尾巴忍不住摇了一天，好耶！”",
            "“X月X日，那个叫[USER]的家伙又来钓鱼了，看他钓到破靴子的样子真好笑，噗...”",
            "“X月X日，偷偷藏在沙发底下的猫条被发现了，我装作不是我干的，应该没被发现吧...”",
            "“X月X日，梦想是有一天能拥有吃不完的小鱼干，然后开一家猫咪咖啡店，让所有两脚兽都来服务我！”"
        ]
        secret = random.choice(diary_secrets).replace("[USER]", event.sender.card or event.sender.nickname)
        response = f"你钓上来一个粉色的、带锁的日记本，但锁已经锈坏了。你好奇地翻开一页，上面写着：\n“{secret}”\n（趁年年没发现，你赶紧把日记本扔回了水里！）"

    elif fish_name == "黯淡的宝可梦球":
        inventory.append(fish_name)
        produce_item(fish_name, 1)
        pokemons = ["鲤鱼王", "可达鸭", "呆呆兽", "小拳石"]
        reactions = ["它使用了水溅跃，但什么都没有发生。", "它歪着脑袋看着你，头上冒出了一个问号。", "它打了个哈欠，又躺下了。", "它一动不动，好像真的是块石头。"]
        choice = random.randint(0, 3)
        response = f"你钓上来一个红白相间的球，上面布满了划痕。你擦掉污渍，按下了中间的按钮！\n一道光闪过，一只【{pokemons[choice]}】出现在你面前！\n{reactions[choice]}\n\n（【黯淡的宝可梦球】已放入你的背包）"

    elif fish_name == "奇怪的天线":
        inventory.append(fish_name)
        produce_item(fish_name, 1)
        messages = [
            "“...滋...呼叫总部...这里是烤鱼干7号...请求...滋滋...请求补给...”",
            "“...滴...滴滴...---...---...（是某种密码吗？）”",
            "“...（一段激昂的演歌，唱得荡气回肠）...”",
            "“...警告！您的免费试用会员已到期，请立即充值...”"
        ]
        response = f"这是一根还在微微震动、发出微弱光芒的【奇怪的天线】。你把它举过头顶，一阵电流声后，你听到了断断续续的信号：\n{random.choice(messages)}\n\n（【奇怪的天线】已放入你的背包）"

    elif fish_name == "神秘海螺":
        if fish_name not in inventory:  # 避免重复添加（虽然钓鱼池里只有一个）
            inventory.append(fish_name)
            produce_item(fish_name, 1) # 记录物品产出
        conch_answers = [
            "“问问神奇的海螺吧...我觉得...行！”", "“也许吧。”", "“我觉得不行。”", "“再试一次。”",
            "“放弃吧，梦里啥都有。”", "“咕噜噜...（海螺正在睡觉，不想理你）”"
        ]
        response = f"你钓上来一个漂亮的【神秘海螺】，你把它放到耳边，似乎听到了来自大海深处的回响：\n{random.choice(conch_answers)}\n\n（【神秘海螺】已作为永久道具放入你的背包！）"

    elif fish_name == "生锈的宝箱":
        response = "“宝箱！快打开看看里面是不是我藏的小鱼干！”年年在一旁催促道。\n"
        if random.random() < 0.7:
            found_fish = random.randint(50, 150)
            # 记录下获得的鱼干数量
            fish_gain = found_fish
            response += f"你费力地砸开锁，金光一闪——里面果然装满了小鱼干！\n“哼，算你运气好，”年年故作镇定地说，“这次就分你 {found_fish} 条好了！”\n【恭喜！你获得了 {found_fish} 条小鱼干！】"
        else:
            response += "你费力地砸开锁，结果里面空空如也，只有一只螃蟹对你挥了挥钳子，然后迅速溜走了。\n年年失望地叹了口气：“什么嘛，原来不是我的宝藏啊...”"

    elif fish_name == "一袋彩色玻璃珠":
        favorability += 15  # 直接修改将在最后被保存的 favorability 变量
        # 在函数末尾的 update_data 中，这个变化会被统一处理
        response = ("亮晶晶的，在阳光下很漂亮。年年立刻扑上来，把它们当成了新的玩具，玩得不亦乐乎。\n"
                    f"她看起来很喜欢这个新玩具。（好感度+15）")

    elif fish_name == "开发者的假发":
        bonus_fish = random.randint(10, 30)
        fish_gain += bonus_fish  # 为 fish_gain 增加收益
        response = ("（一顶在水中沉浮的假发...）年年闻了闻，一脸凝重：“这是...那个天天写代码的家伙的味道！他终于也和我一样开始掉毛了！”\n"
                    f"“看他这么可怜，他口袋里掉出来的这 {bonus_fish} 条小鱼干就归你好了。”")

    elif fish_name == "会唱歌的贝壳":
        songs = [
            "“我是一只修行千年的白狐，千年修行千年孤独...”",
            "“你爱我，我爱你，小鱼干甜蜜蜜~”",
            "“在山的那边海的那边有一群蓝精灵~”"
        ]
        inventory.append(fish_name)
        produce_item(fish_name, 1) # 记录物品产出
        response = f"你钓上来一个漂亮的【会唱歌的贝壳】，你把它放到耳边，它居然唱起了：“{random.choice(songs)}”\n（这个有趣的玩意已放入你的背包）"

    # 处理铁盒的逻辑
    elif fish_name == "沉重的、密封的铁盒":
        badge_name = "失落的鉴定师徽章"
        # 仅在玩家没有此道具时才给予，避免重复获得
        if badge_name not in inventory:
            produce_item(badge_name, 1) # 记录产出
            inventory.append(badge_name)
            response = (
                f"你感觉鱼线异常沉重，费了九牛二虎之力才拉上来一个【沉重的、密封的铁盒】！\n"
                f"你和年年好奇地撬开了它，里面没有金银财宝，只有一枚古朴的徽章静静地躺在天鹅绒的衬垫上。\n"
                f"（你获得了【{badge_name}】！它似乎是一件非常有来头的物品，你可以使用「/这是什么 {badge_name}」来让年年帮你看看。）"
            )
        else:
            # 如果玩家已经有了，就给一个安慰奖
            fish_gain = 500
            response = (
                f"你又钓上来一个一模一样的【沉重的、密封的铁盒】！\n"
                f"年年看了一眼说：“这个你不是已经有了嘛！看来是哪个倒霉蛋大师丢了一整套徽章在河里...喏，这个就拿去换成 {fish_gain} 条小鱼干吧！”"
            )


    elif fish_name == "断线水鬼":
            response = (f"你感觉鱼线猛地一紧，一股前所未有的巨力传来！你拼命地与之搏斗，但突然‘啪’的一声，鱼线被瞬间绷断！\n"
                                f"水面上只留下一个巨大的漩涡和一个嘲弄般的黑影...你的鱼饵和鱼钩都消失了。\n"
                                f"年年气得直跺脚：“可恶的【断线水鬼】！又让它给跑了！我们的鱼饵白白浪费了！”")
            final_payload = {
                        'fish_count': fish_count,
                        'inventory': inventory,
                        'active_buffs': active_buffs,
                        'daily_stamina': daily_stamina,
                        'last_fishing_date': today,
                        'daily_fishing_count': daily_fishing_count,
                        'total_fishing_count': total_fishing_count + 1,
                        'fishing_timestamps': user_data.get('fishing_timestamps', []),
                        'item_durability': user_data.get('item_durability', {})
            }
            update_user_assets_hybrid(user_id, final_payload)
            update_task_progress(user_id, 'fishing') 
            await matcher.finish(response + bonus_text)
            return

    elif fish_name == "派大星":
        produce_item(fish_name, 1) 
        inventory.append(fish_name) 
        response = f"一个粉色的海星，它懒洋洋地趴在你的鱼钩上说：“我叫派大星，我没什么事，我只是过来粘着海绵宝宝的。”"

    elif fish_name == "海绵宝宝":
        produce_item(fish_name, 1) # 记录产出
        inventory.append(fish_name)
        response = "你钓上来一块黄色的、有很多洞的东西...它对你眨了眨眼：“准备好了吗，孩子们？”\n年年：“船长，我准备好了！”\n（【海绵宝宝】加入了你的背包）"

    elif fish_name == "克苏鲁的触须":
        if random.random() < 0.15: # 15%的概率“以毒攻毒”
            gift_item = "混沌催化剂"
            produce_item(gift_item, 1)
            inventory.append(gift_item)
            response = (
                f"你钓上来一段仍在蠕动、散发着混沌气息的触须...！\n"
                f"就在你和年年都感到恐惧时，你突然想起万博士实验室里的某些理论，鼓起勇气用特殊的容器将其封存了起来。\n"
                f"“喵？！你、你居然不怕这个吗？”年年震惊地看着你，“你把它变成了...一瓶看起来更危险的东西！”\n"
                f"（你将这股混沌的力量转化，获得了【{gift_item}】！）"
            )
        else: # 85%的概率触发原有的负面事件
            favorability -= 35
            await grant_achievement(bot, event, user_id, "直面不可名状")
            response = "你钓上来一段仍在蠕动、散发着混沌气息的触须...！\n你和年年都感到了发自内心的恐惧，理智正在飞速下降！\n【好感度-35！】\n年年炸着毛躲在你身后：“这、这是什么东西！感觉好可怕！快、快扔掉！我不要这个！这个不值钱！”"

    elif fish_name == "《家常小炒入门》":
        inventory.append(fish_name)
        produce_item(fish_name, 1)
        response = (f"你钓上来一本崭新的书，封面上写着《家常小炒入门》！\n"
                    f"年年看了一眼，评价道：“哼，看起来是给两脚兽初学者准备的嘛！不过...也许你可以学学，然后做给我吃？”\n（你获得了【{fish_name}】）")

    elif fish_name == "《元气食堂的秘密》":
        inventory.append(fish_name)
        produce_item(fish_name, 1)
        response = (f"一本画风可爱的菜谱《元气食堂的秘密》被你钓了上来！\n"
                    f"年年眼睛一亮：“哇！我知道这个！里面的菜看起来都超有活力的！快！学会了做给我吃！”\n（你获得了【{fish_name}】）")

    elif fish_name == "《开拓者的食谱》":
        inventory.append(fish_name)
        produce_item(fish_name, 1)
        response = (f"你钓上来一本厚重的、边角有些磨损的菜谱——《开拓者的食谱》！\n"
                    f"年年好奇地凑了过来：“开拓者...听起来就像是那些喜欢到处探险的家伙！这里面会不会记载了什么奇怪生物的烹饪方法？快让我看看！”\n（你获得了【{fish_name}】）")

    elif fish_name == "《深海盛宴图鉴》":
        inventory.append(fish_name)
        produce_item(fish_name, 1)
        response = (f"你感觉鱼线异常沉重，拉上来一看，竟然是一本被防水油布包裹得严严实实的厚重图鉴——《深海盛宴图鉴》！\n"
                    f"年年凑过来闻了闻，眼睛一亮：“哇！是深海的味道！这里面一定记载了怎么把那些大家伙做得更好吃的方法！太棒了！”\n（你获得了【{fish_name}】）")


    elif fish_name == "《神话时代的食谱残章》":
        inventory.append(fish_name)
        produce_item(fish_name, 1)
        response = (f"鱼线上没有任何重量，但你却感到一股神圣而威严的气息。你收回鱼线，发现鱼钩上挂着的并非渔获，而是一页散发着微光的古老书页——《神话时代的食谱残章》！\n"
                    f"年年看到它时，神情变得无比庄重：“这...这不是凡人能够书写的东西...它记载的，是能让神明都为之动容的料理...”\n（你获得了传说中的【{fish_name}】）")

    elif fish_name == "《失落的星辰菜谱》":
        inventory.append(fish_name)
        produce_item(fish_name, 1)
        response = (f"你钓上来一本散发着微光的古书，封面上镶嵌着会发光的宝石，正是传说中的《失落的星辰菜谱》！\n"
                    f"年年看到它时，眼神变得无比庄重：“这、这本书...记载的不是料理，而是奇迹...”\n（你获得了【{fish_name}】）")


    elif fish_name == "深渊凝视者之眼":
        inventory.append(fish_name)
        produce_item(fish_name, 1)
       # 龙的护主判定 (3次抵挡机制)
        if "汐流之龙" in inventory or "瀚海龙神" in inventory:
            dragon_name = "瀚海龙神" if "瀚海龙神" in inventory else "汐流之龙"
            shield_count = user_data.get('dragon_shield_count', 0) + 1
            
            if shield_count >= 3:
                inventory.remove(dragon_name)
                consume_item(dragon_name, 1)
                inventory.append("休眠的龙蛋")
                produce_item("休眠的龙蛋", 1)
                update_user_assets_hybrid(user_id, {'inventory': inventory, 'dragon_shield_count': 0})
                response = (f"鱼线异常沉重，你拉上来一颗巨大的、布满血丝的眼球——【深渊凝视者之眼】！\n"
                            f"就在它试图凝视你的理智时，【{dragon_name}】发出震耳欲聋的咆哮冲出，用强大的龙息将其压制！\n"
                            f"但对抗深渊耗尽了它最后的力量，它化作了一枚【休眠的龙蛋】...\n"
                            f"（你的龙为你抵挡了第3次灾难，免除了好感度惩罚！请将龙蛋重新孵化。）")
            else:
                update_user_assets_hybrid(user_id, {'dragon_shield_count': shield_count})
                response = (f"鱼线异常沉重，你拉上来一颗巨大的、布满血丝的眼球——【深渊凝视者之眼】！\n"
                            f"【{dragon_name}】瞬间现身，庞大的身躯挡在了你和眼球之间，彻底隔绝了精神污染！\n"
                            f"（你的龙为你抵挡了精神污染，免除了好感度惩罚！当前抵挡疲劳度：{shield_count}/3）")
        else:
            favorability -= 20
            response = (f"鱼线异常沉重，你拉上来一颗巨大的、布满血丝的眼球——【深渊凝视者之眼】！\n"
                        f"即使离开了深渊水域，它依然在直勾勾地盯着你。你感到了发自内心的战栗，理智正在飞速流失！\n"
                        f"年年吓得直接钻进了旁边的纸箱里，死活不肯出来，浑身瑟瑟发抖：“呜呜呜...快把它拿开...好可怕...”\n"
                        f"（【深渊凝视者之眼】散发着不祥的气息进入了你的背包，年年受到了惊吓，好感度 -20！）")


    else:  # 处理鱼类和垃圾渔获。
        # 严格在此处才计算重量和价值，避免了过早计算的问题
        min_w, max_w, price_per_kg = min_weights[chosen_index], max_weights[chosen_index], prices[chosen_index]

        if prices[chosen_index] == 0 and min_weights[chosen_index] == 0:
            # 这是一个垃圾物品
            # 将钓到的垃圾存入背包
            produce_item(fish_name, 1) # 记录垃圾的产出
            inventory.append(fish_name)  # 此时 fish_name 为破靴子或水草。

            mocking_text = random.choice(MOCKING_LINES)
            response = (f"感觉鱼线沉了一下，你用力一拉...结果钓上来一个【{fish_name}】。\n"
                        f"{mocking_text}\n（【{fish_name}】x1 已放入你的背包）")
        else:
            # 这是一条有价值的鱼
            weight = round(random.uniform(min_w, max_w), 2)
            value = int(weight * price_per_kg)

            # ---
            # 深海赌徒的鱼钩：触发与选择处理
            from .game_catalogs import FISH_RARITY_MAP

            gambler_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == "深海赌徒"), None)
            fish_rarity = FISH_RARITY_MAP.get(fish_name, "R") # 安全地获取鱼的稀有度，默认为R

            # 玩家有“深海赌徒”Buff AND 钓到的鱼是SR或更高等级
            if gambler_buff and fish_rarity in ["SR", "SSR", "UR"]:
                
                # 消耗一次Buff的使用次数
                gambler_buff['uses'] -= 1
                if gambler_buff['uses'] <= 0:
                    # 如果次数用尽，则从列表中移除此Buff
                    active_buffs.remove(gambler_buff)
                    
                # 将待决策的鱼的信息暂存到用户数据中，防止玩家同时进行多场赌博
                user_data['gambler_hook_pending_fish'] = {
                    "name": fish_name,
                    "rarity": fish_rarity,
                    "weight": weight, # 将重量和价值也存起来，方便后续处理
                    "value": value,
                    'timestamp': time.time() # 记录赌博触发的精确时间戳，用于超时惩罚判断
                }

                update_user_assets_hybrid(user_id, {
                    'active_buffs': active_buffs,
                    'gambler_hook_pending_fish': user_data['gambler_hook_pending_fish'],
                    'inventory': inventory,                                  
                    'item_durability': user_data.get('item_durability', {}), 
                    'fish_count': fish_count,     
                    'daily_fishing_count': daily_fishing_count,             # 补充每日次数
                    'total_fishing_count': total_fishing_count + 1,         # 补充总钓鱼次数
                    'last_fishing_date': today                         
                })

                buff_uses_left_text = f"（鱼钩的魔力剩余 {gambler_buff.get('uses', 0)} 次）" if gambler_buff.get('uses', 0) > 0 else "（鱼钩的魔力已耗尽！）"
                await matcher.finish(
                    f"！！！\n你钓到了一条【{fish_name}】({fish_rarity})！但它身上散发着深渊的能量！\n"
                    f"【深海赌徒的鱼钩】生效了！这是一个危险的机会...\n\n"
                    f"你可以选择 `/收手` 将这条鱼安稳地收入囊中，\n"
                    f"或者，支付200小鱼干进行一场赌博，输入 `/加倍` ！\n"
                    f"{buff_uses_left_text}"
                )
                return # 必须在此处结束，中断正常的钓鱼发奖流程

    # 当鱼的基础价值超过150，且运气不好时（12%几率）触发
            if value > 150 and random.random() < 0.12:
                original_value = value
                
                value = random.randint(1, 5)
                fish_gain = value  # 本次钓鱼的最终收益就是这么点儿了
                
                response = (f"就在你马上要将一条价值连城的【{fish_name}】({weight}kg)拉出水面的瞬间，一群红眼的【贪吃的食人鱼群】猛地窜出，疯狂地撕咬着你的猎物！\n"
                            f"等你最终把它拉上岸时，原本价值【{original_value}】的大鱼只剩下了一副一文不值的骨架...你最终只拿到了【{fish_gain}】条小鱼干作为“精神损失费”。\n"
                            "年年被这突如其来的一幕吓得躲到你身后，只探出个小脑袋，看着那副凄惨的鱼骨头，心疼地快要哭出来了：‘我、我的晚饭...我的豪华海鲜大餐...呜...都被这群可恶的家伙抢走了！’")
                produce_item("小鱼干", fish_gain)

                final_payload = {
                    'fish_count': fish_count + fish_gain,
                    'inventory': inventory,
                    'active_buffs': active_buffs,
                    'daily_stamina': daily_stamina,
                    'total_fishing_count': total_fishing_count + 1,
                    'last_fishing_date': today, 
                    'daily_fishing_count': daily_fishing_count,
                    'item_durability': user_data.get('item_durability', {})
                    # 此事件不计入图鉴和成就进度。
                }
                if is_new_day:
                    final_payload['last_fishing_date'] = today

                update_user_assets_hybrid(user_id, final_payload)
                update_task_progress(user_id, 'fishing')
                await matcher.finish(response)
                return

            else:
            # 每日悬赏检查逻辑
                bounty_info = bot_state.get("daily_bounty", {})
                bounty_earned_this_turn = 0  # 仅用于追踪本回合是否真凭实力赢得了悬赏金
                
                if (bounty_info.get("fish_name") == fish_name and
                        bounty_info.get("winner_id") is None and
                        bounty_info.get("announced", False)):
                    # 恭喜！成为第一名！
                    bounty_reward = bounty_info["reward"]
                    value += bounty_reward  # 将奖励直接加到本次收益
                    bounty_earned_this_turn = bounty_reward  # 记录下本回合赢取的金额
                    bounty_info["winner_id"] = user_id  # 记录胜利者，防止重复领取
                    save_bot_state()  # 状态变更后立即保存，防止重启导致状态丢失或被重复领取

                    # 准备一个特别的广播消息
                    winner_name = event.sender.card or event.sender.nickname
                    broadcast_message = (
                        f"🎉 悬赏完成！🎉\n"
                        f"恭喜【{winner_name}】成功钓到了年年今天最想要的【{fish_name}】！\n"
                        f"作为奖励，年年赠送的 {bounty_reward} 条小鱼干已经发放啦！"
                    )
                    try:
                        # 使用 asyncio.create_task 在后台发送广播，不阻塞当前流程
                        asyncio.create_task(bot.send_group_msg(group_id=event.group_id, message=broadcast_message))
                    except Exception as e:
                        print(f"发送悬赏完成广播失败: {e}")

                    # 在给玩家的私聊回复中也追加提示
                    bonus_text += f"\n\n【每日悬赏完成!】你成功钓到了今日悬赏鱼，额外获得 {bounty_reward} 条小鱼干！"

                # 钓鱼大赛逻辑
                group_id = str(event.group_id)
                contests_state = bot_state.get("fishing_contests", {})
                if contests_state.get(group_id, {}).get("is_active"):
                    # 只有钓到鱼才记录成绩，所以重量计算需要保留在内部
                    if 'weight' in locals(): # 检查是否已计算重量（即钓到了鱼）
                        contest = contests_state[group_id]
                        user_name = event.sender.card or event.sender.nickname

                        # 获取或创建参赛者记录
                        participant = contest["participants"].get(user_id, {
                            "nickname": user_name,
                            "total_weight": 0.0,
                            "heaviest_fish": {"name": "", "weight": 0.0}
                        })

                        # 更新总重量
                        participant["total_weight"] += weight
                        participant["total_weight"] = round(participant["total_weight"], 2)

                        # 检查并更新最重单体鱼
                        if weight > participant["heaviest_fish"]["weight"]:
                            participant["heaviest_fish"] = {"name": fish_name, "weight": weight}
                        
                        contest["participants"][user_id] = participant
                        save_bot_state() 
                    
                    # 将提示信息安全地追加到 bonus_text
                    bonus_text += " (比赛成绩已记录!)"

                if fish_name == "小杂鱼":
                    # 小杂鱼本身不产生收益。
                    if bounty_earned_this_turn > 0:
                        fish_gain = bounty_earned_this_turn

                    produce_item(fish_name, 1) # 记录物品“小杂鱼”的产出
                    inventory.append(fish_name)

                    ingredient_name = FISH_TO_INGREDIENT_MAP.get(fish_name) # 安全获取食材名
                    if ingredient_name:
                        produce_item(ingredient_name, 1)
                        inventory.append(ingredient_name)

                    response = (
                        f"鱼漂猛地一沉！你钓上来一条【{fish_name}】({weight}kg)，赶紧收进了背包里。\n"
                        f"（年年小声嘀咕：这种小鱼，直接吃掉太可惜了...说不定种在花盆里能长出大家伙呢？）"
                    )
                    
                    bonus_text += f"\n\n“锵锵~年年帮你处理好啦！”（你额外获得了食材【{ingredient_name}】x1！）"

                else:  
                    favor_bonus = 0
                    mood_bonus = 0
                    bonus_reasons = []

                    if favorability > 100:
                        favor_bonus = int(value * 0.15)
                        bonus_reasons.append("💖年年很喜欢你")

                    if mood == "开心":
                        # 基于已叠加 favor_bonus 的 value 计算，保留好感加成
                        mood_bonus = int((value + favor_bonus) * 0.1)
                        bonus_reasons.append("😺年年心情很好")
                        
                    # 将所有加成汇总，并生成最终描述
                    total_passive_bonus = favor_bonus + mood_bonus
                    if total_passive_bonus > 0:
                        value += total_passive_bonus
                        # 使用 "和" 来连接原因，使文本更自然
                        reason_text = "和".join(bonus_reasons)
                        bonus_details.append(f"因为{reason_text}，额外获得了 {total_passive_bonus} 条小鱼干！")


                        active_buffs_copy = list(user_data.get('active_buffs', [])) # 创建一个副本以安全迭代
                        current_time = time.time()
                        for buff in active_buffs_copy:
                            if isinstance(buff, dict) and buff.get("name") == "月神之眷" and buff.get("expires_at", 0) > current_time:
                                moon_blessing_bonus = int(value * 0.8) # 收益提升80%
                                value += moon_blessing_bonus
                                bonus_details.append(
                                    f"🌙 月神之眷：在皎洁的月光祝福下，你的鱼仿佛被月光浸润，价值飙升，额外获得了【{moon_blessing_bonus}】条小鱼干！"
                                )
                                break 

                    # 将最终收益记录到待增加的变量中
                    fish_gain = value

                    if bonus_details:
                        # 用一段符合年年性格的话作为引子
                        bonus_summary = "\n\n“哼哼，本猫娘帮你清点了一下这次的额外收获哦~”\n"
                        # 将列表中的每一项奖励都格式化并拼接起来
                        bonus_summary += "\n".join([f"✨ {detail}" for detail in bonus_details])
                        # 将这个总结好的文本块，加到 bonus_text 的最前面
                        bonus_text += bonus_summary

                    if fish_name in FISH_TO_INGREDIENT_MAP:
                        ingredient_name = FISH_TO_INGREDIENT_MAP[fish_name]
                        produce_item(ingredient_name, 1) # 记录产出
                        inventory.append(ingredient_name) # 放入背包
                        bonus_text += f"\n\n“锵锵~年年帮你处理好啦！”（你额外获得了食材【{ingredient_name}】x1！）"


                    # 按鱼类生成回复。
                    if fish_name == "黄金锦鲤":
                        response = (f"✨✨金光一闪！你感觉一股巨大的力量传来，经过一番搏斗，你钓上来一条传说中的【黄金锦鲤】！✨✨\n"
                                    f"“哇啊！是、是活的宝石！”年年震惊地看着这条 {weight} kg 的鱼，“这可不能吃...但是好漂亮！我出高价买下来收藏了！喏，这些小鱼干都给你！”\n你获得了【{value}】条小鱼干！")
                        add_user_memory(user_id, 'rare_fish', '黄金锦鲤')
                    elif fish_name == "金枪鱼":
                        response = (f"你的鱼竿突然被一股巨力拖拽，差点被拉下水！你使出浑身解数，终于钓上来一条巨大的【金枪鱼】！\n"
                                    f"“天哪！是金枪鱼！”年年激动得尾巴都竖起来了，“这下有吃不完的Toro了！干得好，这是你的报酬！”\n你获得了【{value}】条小鱼干！")
                    elif fish_name == "帝王蟹":
                        response = (f"你感觉鱼线上传来一股霸道的力量，拉上来一看，竟然是一只巨大的【帝王蟹】！\n"
                                    f"“哇啊啊！好大的螃蟹！它的腿比我的胳膊还粗！”年年激动地比划着，“里面的肉肯定塞得满满当当！快！卖给我！这些小鱼干够不够？”\n你获得了【{value}】条小鱼干。")
                    elif fish_name == "鲟鱼":
                        response = (f"你钓上来一条外形古老的【鲟鱼】！听说它的鱼子酱非常值钱。\n"
                                    f"“哦哦！是鲟鱼！”年年眼睛一亮，凑上前来，“这家伙的鱼子可是极品！黑色的黄金！我正好想尝尝…咳，我是说，正好需要一点研究素材！这条 {weight} kg 的我收了，这【{value}】条小鱼干是你的辛苦费！”")
                    elif fish_name == "粉钻锦鲤":
                        response = (f"一道难以言喻的璀璨光芒从水下浮现，你感觉整个世界都安静了...你钓上来了一条传说中的【粉钻锦鲤】！\n"
                                    f"年年揉了揉眼睛，不敢相信地看着它：“（颤抖）...我、我没看错吧...它身上的鳞片像粉色的钻石一样...不行，这个太好看了，我、我舍不得吃...也舍不得让你卖给别人！”\n"
                                    f"她深吸一口气，眼神变得无比坚定：“我买了！我倾家荡产也要买下来！这些小鱼干【{value}】条全都给你！从今天起，你就是年年最好的朋友了！”")
                    elif fish_name == "河豚":
                        response = (f"你钓上来一条圆滚滚的【河豚】！它生气地鼓着脸颊，看起来很好玩。\n"
                                    f"“噗！好可爱！”年年戳了戳它鼓起的肚子，然后叉着腰说：“别担心，本美食家可是有专业执照的！保证处理得干干净净，让你尝到最顶级的美味！这条 {weight} kg 的河豚，就用【{value}】条小鱼干跟你换啦！”")
                    elif fish_name == "甲鱼":
                        response = (f"鱼线上感觉沉甸甸的，你拉上来一只正在划水的【甲鱼】。\n"
                                    f"“是甲鱼呀，”年年摸着下巴打量着，“都说这东西很补，吃了毛色会更亮…正好最近感觉尾巴有点干枯。好！为了我的尾巴！这条 {weight} kg 的甲鱼，我用【{value}】条小鱼干买下了！”")
                    elif fish_name == "皇带鱼":
                        response = (f"你感觉鱼线上传来一股沉重而绵长的力量，拉上来一看，竟然是一条巨大的【皇带鱼】！它银色的身体像一条来自神话的绶带。\n"
                                    f"“哇...是‘地震鱼’...”年年小声说，眼神里带着一丝敬畏，“传说它出现的地方，都会有大事发生...你可要小心一点。这条 {weight} kg 的鱼，我用【{value}】条小鱼干跟你换，我们都沾点好运...或者说，别沾上霉运。”")
                    elif fish_name == "翻车鱼":
                        response = (f"你的鱼竿被一股笨拙而巨大的力量拽弯了！你费了九牛二虎之力，才拖上来一条...巨大的【翻车鱼】！它正悠闲地晒着太阳，好像根本不知道自己被钓上来了。\n"
                                    f"“噗...是Mola mola！”年年忍不住笑出声，“这家伙也太蠢萌了吧！虽然重得离谱 ({weight} kg)，但好像没什么用...喏，这【{value}】条小鱼干给你当辛苦费好了！”")
                    elif fish_name == "吸血鬼乌贼":
                        response = (f"你从深水中拉上来一个黑红色的身影，它张开布满尖刺的“斗篷”，露出了巨大的眼睛！是【吸血鬼乌贼】！\n"
                                    f"“呀！吸、吸血鬼！”年年害怕地躲到你身后，但又偷偷探出头来看，“它、它看起来好凶...但...但是这种稀有的东西肯定很值钱！你快把它卖给我，我给你【{value}】条小鱼干，然后我们快跑！”")
                    elif fish_name == "龙鱼":
                        response = (f"你钓上来一条身姿优美的【龙鱼】！它在阳光下闪闪发光，像一件活着的艺术品！\n"
                                    f"“哇！是龙鱼！”年年发出一声惊叹，“它身上的鳞片好漂亮...不过，艺术品应该也能吃吧？我出高价买下它研究一下吃法！喏，这【{value}】条小鱼干是你的报酬！”")
                    elif fish_name == "鲍鱼":
                        response = (f"经过一番努力，你从礁石边上钓上来一只肥美的【鲍鱼】！\n"
                                    f"“是鲍鱼！”年年眼睛一亮，“口感Q弹有嚼劲，用鲍汁那么一烧...啧啧，是高级料理的感觉！你这家伙，还挺会弄好东西的嘛！这【{value}】条小鱼干赏你了！”")
                    elif fish_name == "锦绣龙虾":
                        response = (f"你感到一股强劲的拉力，钓上来一只色彩斑斓、威风凛凛的【锦绣龙虾】！\n"
                                    f"“哇！好华丽的龙虾！感觉像是龙虾里的王族！”年年激动地围着它转，“它的肉一定非常紧实鲜美！快，卖给我！这些小鱼干【{value}】都给你！”")
                    elif fish_name == "幽灵虾":
                        response = (f"你提竿时感觉几乎没有重量，结果发现鱼钩上挂着一只身体半透明的【幽灵虾】！\n"
                                    f"“好神奇的虾，像是水里的小幽灵！”年年好奇地戳了戳它，“虽然看起来没什么肉，但这种稀有的东西一定很值钱！我用【{value}】条小鱼干跟你换！”")
                    elif fish_name == "深海灯笼鱼":
                        response = (f"你从深水中拉起一个发光的小点，竟然是一条【深海灯笼鱼】！它头上的小灯笼还在一闪一闪。\n"
                                    f"“哇！它头上的小灯笼还会发光！”年年惊叹道，“深海里一定很黑吧，有了它就不会迷路了！这么神奇的鱼，我出【{value}】条小鱼干买下来研究一下！”")
                    elif fish_name == "星光水母":
                        response = (f"你钓上来一个软乎乎、像果冻一样的东西，它在阳光下散发着点点星光，是一只【星光水母】！\n"
                                    f"“一闪一闪的，像天上的星星掉进了水里！”年年被它的美丽吸引了，“它软乎乎的，不知道能不能吃...但是这么漂亮，一定能卖个好价钱！【{value}】条小鱼干，成交！”")
                    elif fish_name == "装在瓶子里的星光":
                        inventory.append("装在瓶子里的星光")
                        produce_item("装在瓶子里的星光", 1)
                        response = (f"你钓上来一个漂亮的玻璃瓶，里面装满了像星星一样闪烁的液体，是【装在瓶子里的星光】！\n"
                                    f"“哇！好漂亮！”年年开心地捧着瓶子，“这比天上的星星还好看！谢谢你钓到它！这个就送给你啦！”\n（你获得了道具【装在瓶子里的星光】）")
                    elif fish_name == "《山野珍馐集》":
                        inventory.append("《山野珍馐集》")
                        produce_item("《山野珍馐集》", 1)
                        response = (f"你钓上来一本被油纸包得很好的旧书，打开一看，是菜谱《山野珍馐集》！\n"
                                    f"“嗯？这是什么？”年年凑过来看了看，“好像是记录怎么用山里的东西做菜的书...哼，反正我也不会去爬山，就便宜你好了！”\n（你获得了【《山野珍馐集》】）")
                    elif fish_name == "月光贝":
                        response = (f"你钓上来一个紧闭的贝壳，它在接触到空气的瞬间，在月光下缓缓张开，露出了里面一颗发光的珍珠！这是一只【月光贝】！\n"
                                    f"“这是大海的眼泪吗？”年年被这梦幻的一幕迷住了，“太美了...我一定要收藏它！这些小鱼干【{value}】全都给你，快把它给我！”")
                    elif fish_name == "幻彩琉璃鱼":
                        response = (f"一道难以言喻的璀璨光芒从水下浮现，你钓上来一条身体像琉璃一样透明、内部仿佛有彩色光芒流转的【幻彩琉璃鱼】！\n"
                                    f"年年揉了揉眼睛，不敢相信地看着它：“天哪...它的身体像琉璃一样透明，还能看到里面有一颗跳动的心...这一定是神明的造物...我、我必须得到它！我所有的【{value}】条小鱼干都给你！”")
                    elif fish_name == "象拔蚌":
                        response = (f"你钓上来一个外形奇特的生物...是【象拔蚌】！\n"
                                    f"年年看到后，脸颊微微一红：“（小声）...这、这个长得奇奇怪怪的东西是什么呀！...但、但是听说切成薄片涮火锅，脆嫩爽口，是极品！哼，我、我才不是因为想吃才买的呢，只是对它的生态结构感到好奇而已！这【{value}】条小鱼干拿去！”")
                    elif fish_name == "波士顿龙虾":
                        response = (f"水花四溅，一只挥舞着大钳子的【波士顿龙虾】被你钓了上来！\n"
                                    f"“波士顿龙虾！快看这两个大钳子！”年年兴奋地指着，“用蒜蓉和黄油烤一下，钳子里的肉一丝一丝的，太满足了！哼，你今天表现不错，值得表扬！这【{value}】条小鱼干拿去！”")
                    elif fish_name == "空棘鱼":
                        response = (f"你钓上来一条外形极其古老的鱼，它的鳍像是小小的脚。你和年年都认出了它——是活化石【空棘鱼】！\n"
                                    f"“天哪...是活着的历史...”年年抚摸着它粗糙的鳞片，眼神悠远，“看到它，我好像想起了一些很久、很久以前的事情...在还没有猫娘，也没有人类的时候...”\n她回过神来，认真地对你说：“这条 {weight} kg 的鱼，我用【{value}】条小鱼干买下。谢谢你，让我看到了过去。”")
                        add_user_memory(user_id, 'rare_fish', '空棘鱼') # 记录特殊回忆
                    elif fish_name == "遗忘之蝶":
                        favorability += 30
                        memory_fragment = random.choice([
                            "你的脑海中闪过一个画面：在一个樱花飞舞的庭院里，年幼的年年正追着一只蝴蝶嬉戏，她的身边似乎还有一个模糊的身影...",
                            "一阵微风拂过，你仿佛听到年年在用梦呓般的声音说：‘妈妈...不要走...’",
                            "你似乎看到了无垠的星空下，年年孤独地坐在一颗破碎的星球上，抱着膝盖，哼着不知名的歌谣。",
                            "一个温柔的女声在你耳边响起：‘要好好...照顾她...’，声音随风而逝，仿佛从未出现过。"
                        ])
                        response = (f"鱼线上没有任何重量，但你却看到一只散发着磷光的蝴蝶停在鱼钩上，是传说中的【遗忘之蝶】！它扇动翅膀，一些亮晶晶的粉末飘向你。\n"
                                    f"{memory_fragment}\n（你似乎窥见了年年被遗忘的记忆碎片，你们之间的羁绊加深了。好感度+30）")

                    elif fish_name == "深渊盲眼鱼":
                        response = (f"水面一阵翻滚，你拽上来一条没有眼睛、满嘴利齿的【深渊盲眼鱼】！\n"
                                    f"“呜哇！快拿开！”年年吓得浑身炸毛，瞬间窜到了树上，“深渊里怎么会孕育出这么可怕的东西！虽然它重达 {weight} kg，但我绝对不吃！不过...听说有些追求刺激的两脚兽愿意花高价收购，这【{value}】条小鱼干给你，快把它从我眼前处理掉！”")
                                    
                    elif fish_name == "畸变缝合兽":
                        response = (f"你感觉拉上来一团沉重且不断蠕动的肉块...是一只【畸变缝合兽】！它仿佛是由无数海洋生物残骸缝合而成的深渊怪物！\n"
                                    f"“呕...”年年捂住嘴巴，脸色苍白地后退了好几步，“太恶心了！它居然还在抽搐！你赶紧把它拿走！看在它重达 {weight} kg 的份上，我捏着鼻子给你【{value}】条小鱼干换走它，别再让我看到这个鬼东西！”")

                    elif fish_name == "小龙虾":
                        response = (f"鱼线上传来一阵快速的抖动，你钓上来一只活蹦乱跳的【小龙虾】！\n"
                                    f"“这个红色的家伙！”年年指着它的大钳子，“剥开壳就是超Q弹的肉！配上辣辣的酱汁，简直是人间美味！这条 {weight} kg 的我收了，换给你【{value}】条小鱼干！”")
                    elif fish_name == "螃蟹":
                        response = (f"你感觉鱼钩好像挂底了，结果拉上来一只正在横着走的【螃蟹】！\n"
                                    f"“秋天的螃蟹最肥美了！”年年仿佛已经看到了金灿灿的蟹黄，“不行，口水要流出来了！这条 {weight} kg 的螃蟹，我用【{value}】条小鱼干跟你换，今晚就吃它了！”")
                    elif fish_name == "巨型鱿鱼":
                        response = (f"你的鱼竿被一股巨大的力量拽弯了！经过一番搏斗，你从水里拖上来一只巨大的【巨型鱿鱼】！\n"
                                    f"“好——大——！”年年震惊地看着这只 {weight} kg 的大家伙，“它的触手可以做成好多好多烤串...（吸溜）...咳咳，我是说，这东西很有研究价值！这些【{value}】条小鱼干给你，它归我了！”")
                    elif fish_name == "彩虹海参":
                        response = (f"一道七彩的光芒从水底缓缓升起，你钓上来一条梦幻般的【彩虹海参】！\n"
                                    f"“天哪...是活着的彩虹...”年年被它的美丽迷住了，小声说：“传说吃到它就能实现一个愿望...我、我愿意用【{value}】条小鱼干来买下这个愿望！拜托了！”")
                    elif fish_name == "一瓶漂流的拉姆尼":
                        inventory.append(fish_name)
                        produce_item(fish_name, 1)
                        response = (f"你钓上来一个奇怪的玻璃瓶，瓶口被一颗弹珠堵住了。是【一瓶漂流的拉姆尼】！\n"
                                    f"“这是什么呀？”年年好奇地摇了摇，发出‘咔啦咔啦’的声音，“好像是人类的饮料...瓶子真好玩！送给你啦，也许喝完会有好运呢！”\n（你获得了【一瓶漂流的拉姆尼】）")
                    elif fish_name == "《海鲜的终极烹饪法》":
                        inventory.append(fish_name)
                        produce_item(fish_name, 1)
                        response = (f"你钓上来一本用防水油布包好的古书，书名叫《海鲜的终极烹饪法》！\n"
                                    f"年年凑过来看了一眼，眼睛瞬间亮了：“这、这本书...我好像在妈妈的笔记里见过！里面记载的都是失传的烹饪方法！太好了！有了它，我就能做出世界上最~好~吃的小鱼干了！这本书就交给我保管啦！”\n（你获得了【《海鲜的终极烹饪法》】，并把它交给了年年）")
                    elif fish_name == "迷路的萤火虫":
                        favorability += 10
                        response = (f"鱼钩上没有鱼，只有一只忽明忽暗的小光点。你仔细一看，是一只【迷路的萤火虫】。\n"
                                    f"年年看着它，眼神变得很温柔：“它好像找不到回家的路了...”她轻轻地把它捧在手心，吹了一口气，萤火虫朝着森林的方向飞去。“谢谢你，你真是个温柔的人。”\n（你和年年的羁绊加深了，好感度+10）")
                    elif fish_name == "天使的羽毛":
                        produce_item(fish_name, 1)
                        inventory.append(fish_name)
                        response = (f"鱼线轻轻一动，你收回来时，发现鱼钩上挂着一根洁白无瑕的【天使的羽毛】。\n"
                                    f"年年看到它时，愣住了，她轻轻抚摸着羽毛，眼角似乎有些湿润。“...是很怀念的味道...好像，妈妈就在身边一样...”\n（你获得了传说物品【天使的羽毛】）")

                    elif fish_name == "时间的沙漏":
                        add_user_memory(user_id, 'special_event', 'times_hourglass')
                        response = (f"你钓上来一个古老而精致的【时间的沙漏】，里面的沙子闪烁着金色的光芒。\n"
                                    f"年年触摸到它的一瞬间，你们的脑海中同时闪过无数破碎的画面：星辰的诞生、文明的兴衰、以及...一个孤独的猫娘在破碎星球上的歌唱...“呜...”年年头晕地晃了晃，“这东西...承载了太多的记忆...我需要时间来消化它...”\n（你窥见了世界的片段，并触发了特殊记忆「时间的沙漏」）")

                    else:  # 其他所有普通鱼的通用回复
                        # 根据价值设置不同等级的回复
                        final_response_text = ""
                        
                        # 定义价值阈值
                        LOW_VALUE_THRESHOLD = 40
                        HIGH_VALUE_THRESHOLD = 300

                        # 根据价值决定年年的台词列表
                        if value < LOW_VALUE_THRESHOLD:
                            # 低价值回复
                            purchase_lines = [
                                f"年年看了一眼这条 {weight} kg 的鱼，撇了撇嘴：“嗯...这个嘛，也就值【{value}】条小鱼干吧，不能再多了！”",
                                f"“好小一条哦...”年年勉为其难地收下：“好吧，给你【{value}】条小鱼干，下次钓个大的来！”",
                            ]
                        elif value > HIGH_VALUE_THRESHOLD:
                            # 高价值回复
                            purchase_lines = [
                                f"“哇！这条 {weight} kg 的鱼好肥美！”年年双眼放光，“太棒了！这些【{value}】条小鱼干你快收好，鱼就归我啦！”",
                                f"“干得漂亮！”年年激动地拍了拍你的后背，“这条 {weight} kg 的【{fish_name}】品质上乘！我出【{value}】条小鱼干买下了！”",
                            ]
                        else:
                            # 中等价值回复 (原逻辑)
                            purchase_lines = [
                                f"年年打量了一下这条 {weight} kg 的鱼，满意地点了点头：“嗯，还不错，这【{value}】条小鱼干你拿去吧！”",
                                f"“晚饭！晚饭！”年年开心地接过这条 {weight} kg 的鱼，眼睛闪闪发光，仿佛已经看到了它被烤得金黄酥脆的样子，“辛苦啦辛苦啦，这是你的报酬，【{value}】条小鱼干！”",
                                f"“嘿咻！”你拉上来一条 {weight} kg 的【{fish_name}】，年年立刻凑了上来：“这条看起来好肥！我出【{value}】条小鱼干买下了！”"
                            ]
                        
                        # 从选定的台词列表中随机挑一句
                        final_response_text = random.choice(purchase_lines)


                        response = (f"鱼漂猛地一沉！你用力一拉，钓上来一条活蹦乱跳的【{fish_name}】！\n"
                                    f"{final_response_text}")

    # 鱼类图鉴记录与奖励逻辑
    # 只要钓上来的东西是图鉴目标，就进行记录
    if fish_name in FISH_DEX_COMMENTS:
        # 安全地获取重量。
        # 如果物品有重量(即上面的else块被执行)，weight变量就存在。
        # 无重量的特殊物品按 0.0 处理。
        
        weight_val = locals().get('weight', 0.0)

        fish_dex = user_data.get('fish_dex', {})
        is_new_catch = fish_name not in fish_dex
        is_new_record = False

        if is_new_catch:
            # 首次捕获，记录 weight_val。
            fish_dex[fish_name] = {'heaviest': weight_val, 'count': 1}
            bonus_text += f"\n\n【✨新发现!】你解锁了图鉴中的鱼类：{fish_name}！\n（使用「/鱼类图鉴」查看已收集的鱼类吧！）"
        else:
            # 重复捕获，更新 weight_val。
            fish_dex[fish_name]['count'] += 1
            if weight_val > fish_dex[fish_name]['heaviest']:
                is_new_record = True
                fish_dex[fish_name]['heaviest'] = weight_val
                bonus_text += f"\n\n【破纪录!】你钓上来的这条{fish_name}重达{weight_val}kg，刷新了你的个人纪录！"

        # 更新工作副本中的图鉴数据，准备写入
        user_data['fish_dex'] = fish_dex

        # 检查收集奖励
        collected_fish_count = len(fish_dex)
        claimed_rewards = user_data.get('claimed_dex_rewards', [])
        if collected_fish_count >= 20:
            recipe = discover_home_furniture_recipe(
                user_id, recipe_name="漂流贝壳灯"
            )
            if recipe["discovered"]:
                bonus_text += (
                    "\n\n年年把这些天听过的潮声一笔笔连起来，"
                    "小本本上的贝壳竟亮起了柔软的月光。"
                    "\n【发现家园手作：漂流贝壳灯】"
                    "\n“这盏灯要放在家里！夜里想看海的时候，"
                    "本小姐才不要一个人偷偷听浪。”"
                )

        # 从高到低检查，避免重复触发
        for required_count, reward_info in sorted(DEX_REWARD_TIERS.items(), key=lambda item: item[0], reverse=True):
            if collected_fish_count >= required_count and required_count not in claimed_rewards:
                reward_type = reward_info['type']
                reward_value = reward_info['value']

                if reward_type == 'currency':
                    fish_gain += reward_value
                    produce_item("小鱼干", reward_value) # 记录小鱼干产出
                    bonus_text += f"\n\n【图鉴奖励!】恭喜你收集了{required_count}种鱼，获得 {reward_value} 条小鱼干！"
                elif reward_type == 'item':
                    count = reward_info['count']
                    for _ in range(count):
                        inventory.append(reward_value)
                    produce_item(reward_value, count) # 记录道具产出
                    bonus_text += f"\n\n【图鉴奖励!】恭喜你收集了{required_count}种鱼，获得「{reward_value}」x{count}！"

                # 授予称号
                if 'title' in reward_info:
                    title = reward_info['title']
                    unlocked_titles = user_data.get('unlocked_titles', [])
                    if title not in unlocked_titles:
                        unlocked_titles.append(title)
                        user_data['unlocked_titles'] = unlocked_titles
                    # 自动装备新称号
                    user_data['custom_title'] = title
                    # 从描述字典中获取描述，如果找不到则使用默认文本
                    description = TITLE_DESCRIPTIONS.get(title, "一个很厉害的称号！")
                    bonus_text += f"\n\n【称号授予！】你获得了新称号：【{title}】！\n年年对你的评价是：“{description}”"

                claimed_rewards.append(required_count)
                user_data['claimed_dex_rewards'] = claimed_rewards
                break  # 每次只触发一个最高级的奖励


    # 7. 最终数据整合与写入

    # 在所有计算结束后，统一记录本次钓鱼的小鱼干总产出
    if fish_gain > 0:
        produce_item("小鱼干", fish_gain)

    fresh_user_data = get_or_create_user(user_id)

    actual_cost_this_turn = FISHING_COST if paid_with_fish else 0

    # 基于“最新数据”计算最终鱼干数。
    # 公式：(刷新后的鱼干数 - 本次钓鱼成本 + 本次钓鱼收益)
    final_fish_count = fresh_user_data.get('fish_count', 0) - actual_cost_this_turn + fish_gain

    final_payload = {
        'fish_count': final_fish_count,
        'favorability': favorability,
        # 使用本次钓鱼已更新的背包和增益状态。
        'inventory': inventory,
        'daily_stamina': daily_stamina,
        'last_fishing_date': today,
        'daily_fishing_count': daily_fishing_count,
        'total_fishing_count': fresh_user_data.get('total_fishing_count', 0) + 1,
        'consecutive_fishing_days': fresh_user_data.get('consecutive_fishing_days', 0), # 连续签到逻辑比较复杂，此处仅做同步
        'fish_dex': user_data['fish_dex'],  
        'claimed_dex_rewards': user_data.get('claimed_dex_rewards', []),  
        'fishing_timestamps': user_data.get('fishing_timestamps', []),
        'custom_title': user_data.get('custom_title'),
        'unlocked_titles': user_data.get('unlocked_titles', []),
        'item_durability': user_data.get('item_durability', {}), 
    }

# 让 Python 自动判断是否发生过增、删、改（哪怕只是某项 uses 减了 1）
    # 只要经历了真实的消耗，新旧比对必然为 True，安全写回数据库。
    # 只要完全没变过，比对为 False，绝不拿着旧数据去瞎覆盖。
    if active_buffs != original_active_buffs:
        final_payload['active_buffs'] = active_buffs

# 龙的进化进度与沉睡判定
    if "汐流之龙" in inventory or "瀚海龙神" in inventory:
        # 进化判定 (仅限汐流之龙，且钓到了稀有及以上级别的鱼)
        rarity = FISH_RARITY_LABELS.get(fish_name, "常见")
        if rarity in ["非常稀有", "传说"] and "汐流之龙" in inventory:
            current_rare_count = user_data.get('dragon_rare_fish_count', 0) + 1
            if current_rare_count >= 100:
                inventory.remove("汐流之龙")
                consume_item("汐流之龙", 1)
                inventory.append("瀚海龙神")
                produce_item("瀚海龙神", 1)
                final_payload['dragon_rare_fish_count'] = 0
                final_payload['inventory'] = inventory
                bonus_text += "\n\n【奇迹降临！】伴随着一阵清脆的碎裂声，你背包里的【汐流之龙】吸收了足够的珍稀灵气！它褪去了原本的形态，在绚丽的水光中，蜕变进化为更为华美威严的——【瀚海龙神】！\n年年眼睛都看直了：“哇...感觉它越来越好吃了...啊不对，越来越威风了！”"
            else:
                final_payload['dragon_rare_fish_count'] = current_rare_count

    # c. 执行唯一的一次数据库写入
    if vault_profit:
        update_user_and_vault(user_id, final_payload, vault_profit, "鱼塘经营(鱼饵)")
    else:
        update_user_assets_hybrid(user_id, final_payload)

    # d. 调用每日任务
    update_task_progress(user_id, 'fishing')

    # 1. 成就检查
    # 只要成功执行到这一步，就说明玩家进行了一次有效的钓鱼行为
    await grant_achievement(bot, event, user_id, "钓鱼佬绝不空军")

    # 根据 FISH_POOL 的实际结构，重新定义品质判断逻辑，确保成就正确授予
    item_quality = "未知" # 默认值
    fish_name = fishes[chosen_index] # 获取鱼的真实名称

    # 定义品质分类，这里的名称与 `achievements.py` 的描述对应
    trash_items = ["破靴子", "水草", "破渔网"]
    rare_fish = ["鲈鱼", "黑鱼", "鳗鱼", "河豚", "虹鳟鱼", "多宝鱼", "三文鱼", "鳕鱼", "大闸蟹", "海胆"]
    very_rare_fish = ["甲鱼", "鲟鱼", "龙鱼", "鲍鱼", "象拔蚌", "帝王蟹", "波士顿龙虾"]
    legendary_fish = ["金枪鱼", "黄金锦鲤", "粉钻锦鲤"]
    
    # 开始判断品质
    if fish_name in trash_items:
        item_quality = "垃圾"
    elif fish_name in rare_fish or fish_name in very_rare_fish:
        item_quality = "稀有或以上"
    elif fish_name in legendary_fish:
        item_quality = "传说"

    # 按结算品质检查成就。
    if item_quality == "垃圾":
        # 哼，钓上来这种东西，也算是一种“才能”吧！
        await grant_achievement(bot, event, user_id, "这是...什么？")
    elif item_quality == "稀有或以上":
        # 哇！你钓到了很厉害的鱼呢！继续加油，我会为你鼓掌的！
        await grant_achievement(bot, event, user_id, "稀有鱼捕获")
    elif item_quality == "传说":
        # 天哪！是传说中的鱼！你就是被选中的钓鱼之人吗？！
        # 传说品质的鱼，当然也满足“稀有或以上”的条件啦！
        await grant_achievement(bot, event, user_id, "稀有鱼捕获")
        await grant_achievement(bot, event, user_id, "海洋收藏家")

    if total_fishing_count + 1 >= 100:
        await grant_achievement(bot, event, user_id, "小鱼干收割机")

    # 深海猎手：累计捕获稀有及以上品质鱼类10条（从图鉴统计）
    fish_dex = user_data.get('fish_dex', {})
    rare_total = 0
    for f_name, data in fish_dex.items():
        rarity = FISH_RARITY_LABELS.get(f_name, "常见")
        if rarity in ["稀有", "非常稀有", "传说"]:
            rare_total += data.get('count', 0)
    if rare_total >= 10:
        await grant_achievement(bot, event, user_id, "深海猎手")


    # e. 发送最终消息
    await matcher.finish(MessageSegment.at(user_id) + " " + response + bonus_text)


pond_checker = on_command("看看鱼塘", aliases={"查看鱼塘", "鱼塘有什么"}, priority=5, block=True)


def _format_combined_chances(base_weights, final_weights, fishes_tuple, categories_dict) -> str:
    response_lines = []
    base_total_weight = sum(base_weights)
    final_total_weight = sum(final_weights)

    if base_total_weight == 0 or final_total_weight == 0:
        return "数据异常，无法计算鱼塘概率。\n"

    for category_name, items_in_category in categories_dict.items():
        base_category_weight = sum(base_weights[fishes_tuple.index(item)] for item in items_in_category if item in fishes_tuple)
        final_category_weight = sum(final_weights[fishes_tuple.index(item)] for item in items_in_category if item in fishes_tuple)

        base_percentage = (base_category_weight / base_total_weight) * 100
        final_percentage = (final_category_weight / final_total_weight) * 100

        difference = final_percentage - base_percentage

        change_str = ""
        # 仅当变化足够大时才显示
        if abs(difference) > 0.01:
            sign = "↑" if difference > 0 else "↓"
            change_str = f" ({sign}{abs(difference):.1f}%)"

        line = f"🐾 {category_name}：约 {final_percentage:.2f}%{change_str}"
        response_lines.append(line)

    return "\n".join(response_lines)


@pond_checker.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    # 1. 获取所有需要的状态和数据
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])
    active_buffs = user_data.get('active_buffs', [])
    mood = bot_state.get("current_mood")
    active_event = bot_state.get('active_event')
    is_divine_punishment = active_event and active_event.get('name') == "神罚降临"
    is_abyss_cursed = active_event and active_event.get('name') == "深渊污染"
    is_golden_tide = active_event and active_event.get('name') == "黄金涨潮" 

    # 2. 定义分类，用于统计和播报
    categories = {
        "一堆破烂": [
            "破靴子", "水草", "破渔网"
        ],
        "常见的小鱼小虾": [
            "小杂鱼", "泥鳅", "罗非鱼", "小龙虾", "螃蟹", "河虾", "黄鳝", "皮皮虾"
        ],
        "不那么常见的鱼": [
            "鲫鱼", "鲤鱼", "青鱼", "鲶鱼", "草鱼", "鳜鱼", "带鱼", 
            "蓝腮太阳鱼", "银光刀鱼", "河豚宝宝", "七彩神仙鱼"
        ],
        "值钱的稀有鱼": [
            "鲈鱼", "黑鱼", "鳗鱼", "河豚", "虹鳟鱼", "多宝鱼", "三文鱼", "鳕鱼", "大闸蟹", "海胆",
            "幽灵虾", "锦绣龙虾", "发光水母"
        ],
        "非常稀有的大家伙": [
            "甲鱼", "鲟鱼", "龙鱼", "鲍鱼", "象拔蚌", "帝王蟹", "波士顿龙虾",
            "深海灯笼鱼", "皇带鱼", "翻车鱼", "吸血鬼乌贼", "巨型鱿鱼"
        ],
        "传说中的宝贝": [
            "金枪鱼", "幻彩琉璃鱼", "黄金锦鲤", "粉钻锦鲤", "空棘鱼", "遗忘之蝶",
            "天使的羽毛", "时间的沙漏", "彩虹海参" 
        ],
        "一些奇怪的东西": [
            "万老师的原味上衣", "猫神的玩偶", "年年的日记本", "黯淡的宝可梦球", "奇怪的天线", 
            "瓶中信", "年年的私房钱", "生锈的宝箱", "会唱歌的贝壳", "《家常小炒入门》", 
            "装在瓶子里的星光", "《山野珍馐集》", "《元气食堂的秘密》", "《开拓者的食谱》", 
            "开发者的假发", "星光水母", "月光贝", "一袋彩色玻璃珠", "海绵宝宝", "派大星", 
            "神秘海螺", "沉重的、密封的铁盒", "克苏鲁的触须", "一瓶漂流的拉姆尼",
            "《海鲜的终极烹饪法》", "迷路的萤火虫", "深渊凝视者之眼"
        ]
    }

    # a. 获取当前时间
    time_period = get_time_period()  

    # b. 计算基础权重
    weather = daily_weather()
    base_weights = calculate_current_weights(
        weights, fishes, prices, mood, is_divine_punishment, time_period, active_event,
        get_group_blessing_effect(str(event.group_id), "fishing_trash_weight_multiplier", 1.0),
        weather=weather,
    )

    # c. 计算最终权重
    final_weights = list(base_weights)  
    active_buff_descriptions = []

    # 应用所有被动加成
    final_weights = _apply_passive_fishing_buffs(list(base_weights), user_data)  

    # 检查并构建加成描述文本 (这部分逻辑保留，因为它只用于显示)
    if user_data.get('total_fishing_count', 0) >= 100 or user_data.get('consecutive_fishing_days', 0) >= 5:
        active_buff_descriptions.append("✨钓鱼大师的专注")
    if user_data.get('favorability', 0) > 100:
        active_buff_descriptions.append("💖年年的认可")
    if "专业钓鱼竿" in inventory:
        active_buff_descriptions.append("🎣专业钓鱼竿")
    if "寻宝鱼线" in inventory:
        active_buff_descriptions.append("💎寻宝鱼线")
    if "年年的金色鱼钩" in inventory:
        active_buff_descriptions.append("⚜️年年的金色鱼钩")

    for buff in active_buffs:
        if isinstance(buff, dict):
            buff_name = buff.get("name")
            uses = buff.get('uses', 0)
            
            if buff_name == "鱼塘清洁工":
                active_buff_descriptions.append("🧹鱼塘清洁工")
                for i, fish_name in enumerate(fishes):
                    if fish_name in categories["一堆破烂"]:
                        final_weights[i] *= 0.1
            elif buff_name == NEW_FISHING_ITEM:  # "愿者上钩香料"
                active_buff_descriptions.append(f"🌿愿者上钩香料(剩{uses}次)")
                for i, price in enumerate(prices):
                    if price > 35:
                        final_weights[i] *= 1.2
            elif buff_name == "鱼王面包":
                active_buff_descriptions.append(f"🍞鱼王面包(剩{uses}次)")
                for i, fish_name in enumerate(fishes):
                    if fish_name in categories["一堆破烂"]:
                        final_weights[i] = 0
                for i, price in enumerate(prices):
                    if price >= 35:
                        final_weights[i] *= 3
            elif buff_name == "龙之力":
                expire_time = buff.get("expires_at", buff.get("timestamp", 0) + buff.get("duration", 0))
                if time.time() < expire_time:
                    rem_mins = math.ceil((expire_time - time.time()) / 60)
                    active_buff_descriptions.append(f"🐉龙之力(剩约{rem_mins}分钟)")
                    bonus_multiplier = buff.get("fishing_bonus", 1.3)
                    for i, f_name in enumerate(fishes):
                        if max_weights[i] > 5.0 and prices[i] > 0:
                            final_weights[i] *= bonus_multiplier
            elif buff_name == "怀旧渔网之忆":
                active_buff_descriptions.append(f"🕸️怀旧渔网之忆(剩{uses}次)")
                for i, f_name in enumerate(fishes):
                    if f_name in ["破靴子", "水草", "破渔网", "一小撮奇怪的沙子", "小杂鱼"]:
                        final_weights[i] *= 20.5
            elif buff_name == "幸运鱼饵":
                active_buff_descriptions.append("✨幸运鱼饵(下次有效)")
                for i, f_name in enumerate(fishes):
                    if f_name in categories["一堆破烂"]:
                        final_weights[i] *= 0.05
                    elif prices[i] > 30:
                        final_weights[i] *= 5
            elif buff_name == "猫神渔凭":
                active_buff_descriptions.append("⚜️猫神渔凭(下次有效)")
                for i, f_name in enumerate(fishes):
                    # 将“不那么常见的鱼”也加入清零列表
                    if f_name in categories["一堆破烂"] or f_name in categories["常见的小鱼小虾"] or f_name in categories["不那么常见的鱼"]:
                        final_weights[i] = 0
                    elif prices[i] > 25 or f_name in categories["一些奇怪的东西"]:
                        final_weights[i] *= 10


    # 检查背包中即将自动消耗的绝密鱼饵，以确保 UI 显示概率正确
    use_top_secret_bait_for_display = None
    
    # 前提是玩家没有使用更高优先级的“猫神渔凭”或“幸运鱼饵”
    has_higher_priority_buff = any(isinstance(b, dict) and b.get("name") in ["猫神渔凭", "幸运鱼饵"] for b in active_buffs)
    
    if not has_higher_priority_buff:
        for secret_bait in TOP_SECRET_BAITS.keys():
            if secret_bait in inventory:
                use_top_secret_bait_for_display = secret_bait
                break
                
 # 避免无渔获结果。
    if use_top_secret_bait_for_display:
        active_buff_descriptions.append(f"🧪绝密鱼饵({use_top_secret_bait_for_display})")
        targets = TOP_SECRET_BAITS[use_top_secret_bait_for_display]["targets"]
        
        # 按实际钓鱼规则计算绝密鱼饵效果。
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网", "一小撮奇怪的沙子"]:
                final_weights[i] = 0 # 让 UI 显示准确防空军
            elif f_name not in targets:
                final_weights[i] *= 0.5 
                
        target_weight_sum = sum(final_weights[i] for i, f_name in enumerate(fishes) if f_name in targets)
        other_weight_sum = sum(final_weights[i] for i, f_name in enumerate(fishes) if f_name not in targets)
        
        if target_weight_sum > 0:
            if other_weight_sum == 0:
                pass
            else:
                base_target_prob = 0.55
                current_prob = target_weight_sum / (target_weight_sum + other_weight_sum)
                final_target_prob = max(base_target_prob, min(0.85, current_prob + 0.40))
                target_weight_sum_new = (final_target_prob * other_weight_sum) / (1.0 - final_target_prob)
                dynamic_multiplier = target_weight_sum_new / target_weight_sum
                
                for i, f_name in enumerate(fishes):
                    if f_name in targets:
                        final_weights[i] *= dynamic_multiplier

    # 4. 构建回复
    response = "哼，想偷看我的鱼塘笔记？好吧，就让你瞧瞧好了！\n"
    response += "年年我呀，刚刚偷偷观察了一下，发现鱼塘里现在...\n"
    response += (
        f"{weather_icon(weather)}【今日水面｜{weather}】"
        f"{FISHING_WEATHER_NOTES[weather]}\n"
    )
    response += "--------------------\n"

    if active_buff_descriptions:
        response += f"因为有【{'、'.join(active_buff_descriptions)}】这些奇奇怪怪的东西影响，现在水底下的动静大概是这样的喵：\n"
    else:
        response += "水底下看起来还算平静，大概的情况是这样的喵：\n"

    response += _format_combined_chances(base_weights, final_weights, fishes, categories)

    response += "\n--------------------\n"

    # 根据当前状态添加年年的评论
    comment = ""
    if mood == "开心":
        comment = "（因为我今天心情超——好！所以偷偷往水里多丢了点好东西！钓到宝贝的概率UP UP！）"
    elif mood == "烦躁":
        comment = "（我今天有点烦躁，看什么都不顺眼，你最好别指望能钓到什么好东西！）"
    elif mood == "好奇":
        comment = "（年年今天对什么都很好奇，东张西望的...说不定会更容易发现水里那些奇怪的玩意儿？）"
    elif mood == "伤感":
        comment = "（年年今天看起来有些失落，只是静静地看着水面发呆，钓鱼的运气...可能会受到一点影响吧...）"
    elif mood == "得意":
        comment = "（年年哼着歌，尾巴翘得高高的，她相信今天所有的大鱼都会主动游到她的钩边！）"
    elif mood == "慵懒":
        comment = "（年年趴着快睡着了，鱼竿就随意地丢在一边，能不能钓到东西全看缘分了……）"
    elif mood == "不安":
        comment = "（年年今天好像很不安，一直躲在你身后，钓鱼的时候也心不在焉的，可能会错过大鱼的信号哦。）"
    elif mood == "嫉妒":
        comment = "（年年今天在闹别扭，看你钓鱼的眼神都带着一丝不满，感觉水里的鱼都不敢上钩了！）"
    elif mood == "愤怒":
        comment = "（年年的怒火让所有鱼都躲了起来，只有最没心没肺的垃圾敢露头！）"
    elif mood == "撒娇":
        comment = "（年年正抱着你的手臂撒娇，钓鱼什么的好像已经不重要了...不过，说不定你的好运能钓上什么让她开心的东西呢？）"
    elif mood == "满足":
        comment = "（年年懒洋洋地躺在你旁边，感觉快要睡着了。现在是享受安宁的时刻，钓到什么都随缘啦~）"
    elif mood == "期待":
        comment = "（年年的眼睛亮晶晶的，她总觉得水下有什么好东西在闪闪发光，正期待着你把它钓上来呢！）"
    elif mood == "困倦":
        comment = "（年年已经困得睁不开眼了，小脑袋一点一点的，鱼竿都快拿不稳了...这种状态下，感觉很难钓到什么好东西呀...）"

    if is_divine_punishment:
        if comment:
            comment += "\n"
        comment += "（而且...年年小声说...感觉水里有股不祥的气息，你可要小心点哦。）"
    elif is_abyss_cursed:
        if comment:
            comment += "\n"
        comment += "（水面咕噜咕噜地冒着黑色的粘稠气泡...年年躲得远远的，紧紧抓着你的衣角颤抖：“水底下...好像有很可怕的怪物在游动...我们今天不要钓鱼了好不好...”）"
    elif is_golden_tide:
        if comment:
            comment += "\n"
        comment += "（现在正是【黄金涨潮】！大海变得格外慷慨，是钓大鱼的最好时机！）"

    time_comment = ""
    if time_period == "夜晚":
        time_comment = "（现在是夜晚，一些喜欢在晚上活动的生物似乎更活跃了...）"
    elif time_period == "黄昏":
        time_comment = "（太阳快下山了，水面泛着金光，感觉是鱼群最活跃的窗口期！）"

    if time_comment:
        if comment:
            comment += "\n"
        comment += time_comment
    # 时间评论结束

    if comment:
        response += comment + "\n"

    response += "\n好啦好啦，就这么多！快去「钓鱼」吧，别烦我了！"

    await matcher.finish(response)


# 清理鱼塘指令
clean_pond_matcher = on_command("清理鱼塘", priority=5, block=True)


@clean_pond_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])

    TRASH_ITEMS = {"破靴子", "水草", "破渔网"}
    CLEAN_REQUIREMENT = 5  # 每次需要清理5个垃圾

    user_trash = [item for item in inventory if item in TRASH_ITEMS]

    if len(user_trash) < CLEAN_REQUIREMENT:
        await matcher.finish(f"你的背包里垃圾不够呀，需要攒够{CLEAN_REQUIREMENT}个破烂（破靴子、水草、破渔网）才能进行一次大扫除哦！当前拥有: {len(user_trash)}个。")
        return

    # 清理垃圾
    cleaned_count = 0
    new_inventory = []
    for item in inventory:
        if item in TRASH_ITEMS and cleaned_count < CLEAN_REQUIREMENT:
            consume_item(item, 1) 
            cleaned_count += 1
        else:
            new_inventory.append(item)

    # 更新数据
    trash_cleaned_total = user.get('trash_cleaned_count', 0) + cleaned_count
    active_buffs = user.get('active_buffs', [])

    update_payload = {
        'inventory': new_inventory,
        'trash_cleaned_count': trash_cleaned_total
    }

    # 为清理鱼塘增加好感度奖励
    favor_gain = 1
    user['favorability'] = user.get('favorability', 0) + favor_gain
    update_payload['favorability'] = user['favorability']

    response_text = f"你消耗了 {cleaned_count} 个垃圾物品，为鱼塘的环境做出了贡献！年年对你投来了赞许的目光。(好感度+{favor_gain})"

    # 检查是否达成里程碑并领取奖励
    CLEANER_MILESTONE = 25 # 定义里程碑所需的数量
    claimed_milestones = user.get('claimed_trash_milestones', [])

    # 判断条件：
    # 1. 玩家清理后的总数达到了里程碑数量。
    # 2. 玩家从未领取过这个里程碑的奖励。
    if trash_cleaned_total >= CLEANER_MILESTONE and CLEANER_MILESTONE not in claimed_milestones:
        # 1. 授予Buff
        cleaner_buff = {"name": "鱼塘清洁工", "uses": 20}
        active_buffs.append(cleaner_buff)
        update_payload['active_buffs'] = active_buffs
        
        # 2. 永久标记该里程碑为“已领取”
        claimed_milestones.append(CLEANER_MILESTONE)
        update_payload['claimed_trash_milestones'] = claimed_milestones
        
        response_text += "\n\n【清道夫的奇迹！】你持之以恒地清理了超过 25 个垃圾，清澈的池水泛起微光，鱼塘仿佛在向你道谢！\n（你获得了神秘加持【鱼塘清洁工】：接下来的 20 次钓鱼中，钓到垃圾的概率大幅降低！）"

    update_user_assets_hybrid(user_id, update_payload)

    # 检查“鱼塘清道夫”成就（累计清理50个垃圾）
    updated_user = get_or_create_user(user_id)
    if updated_user.get('trash_cleaned_count', 0) >= 50:
        await grant_achievement(bot, event, user_id, "鱼塘清道夫")

    await matcher.finish(response_text)


contest_rank_matcher = on_command("钓鱼大赛排名", aliases={"比赛排名", "钓鱼排名"}, priority=5, block=True)

@contest_rank_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id)
    contest_info = bot_state.get("fishing_contests", {}).get(group_id)

    if not contest_info or not contest_info.get("is_active"):
        await matcher.finish("现在没有正在进行的钓鱼大赛哦。")
        return

    participants = contest_info.get("participants", {})
    if not participants:
        await matcher.finish("目前还没有人钓到鱼，快去成为第一个吃螃蟹...不，钓鱼的人吧！")
        return

    # 排名计算
    # 总重排名
    sorted_by_total = sorted(participants.items(), key=lambda x: x[1]['total_weight'], reverse=True)
    # 单体重排名
    sorted_by_heaviest = sorted(participants.items(), key=lambda x: x[1]['heaviest_fish']['weight'], reverse=True)

    # 消息构建
    time_left = int(contest_info['end_time'] - time.time())
    minutes, seconds = divmod(time_left, 60)

    response = f"🏆 钓鱼大赛实时战报 (剩余时间: {minutes}分{seconds}秒) 🏆\n"
    response += "--------------------\n"

    # 总重榜
    response += "【总重量排行榜】\n"
    for i, (uid, data) in enumerate(sorted_by_total[:5]):  # 只显示前5名
        response += f"第{i+1}名: {data['nickname']} - {data['total_weight']}kg\n"

    response += "--------------------\n"

    # 单体榜
    response += "【单体最重榜】\n"
    for i, (uid, data) in enumerate(sorted_by_heaviest[:5]):
        heaviest = data['heaviest_fish']
        if heaviest['weight'] > 0:
            response += f"第{i+1}名: {data['nickname']} - {heaviest['weight']}kg ({heaviest['name']})\n"

    response += "--------------------\n"
    response += "加油！下一个冠军可能就是你！"

    await matcher.finish(response)


fish_dex_matcher = on_command("鱼类图鉴", aliases={"我的图鉴", "fishdex"}, priority=5, block=True)


@fish_dex_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    user_dex = user_data.get('fish_dex', {})

    # a. 定义创建消息节点的辅助函数
    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年",
                "uin": bot.self_id,
                "content": content,
            },
        }

    forward_nodes = []

    # 后筛选逻辑与总数计算保持一致
    all_collectible_fish = [
        fish_name for fish_name in fishes
        if fish_name in FISH_DEX_COMMENTS
    ]
    total_fish_species = len(all_collectible_fish)
    collected_count = len(user_dex)

    # b. 创建标题节点
    sender_name = event.sender.card or event.sender.nickname
    title_text = (
        f"这是「{sender_name}」的专属鱼类图鉴！\n"
        f"年年帮你整理好啦，快看看你的收集进度吧！\n"
        f"【进度: {collected_count}/{total_fish_species}】"
    )
    forward_nodes.append(create_node(title_text))

    # c. 遍历所有可收集的鱼，创建内容节点
    for fish_name in all_collectible_fish:
        if fish_name in user_dex:
            dex_entry = user_dex[fish_name]
            heaviest = dex_entry.get('heaviest', 0.0)
            count = dex_entry.get('count', 0)
            comment = FISH_DEX_COMMENTS.get(fish_name, "年年还没想好怎么评价它...")

            rarity = FISH_RARITY_LABELS.get(fish_name, "未知")

            entry_text = (
                f"【{fish_name}】\n"
                f"稀有度: {rarity}\n"
                f"捕获数量: {count} 条\n"
                f"最重纪录: {heaviest} kg\n"
                f"年年评语: “{comment}”"
            )
            forward_nodes.append(create_node(entry_text))
        else:
            # 未收集的鱼显示为问号
            entry_text = "【？？？】\n年年说: “这片水域里似乎还有未知的鱼类...快去钓上来给我看看！”"
            forward_nodes.append(create_node(entry_text))

    # d. 创建结尾节点，显示奖励信息
    footer_text = "--- 图鉴收集奖励 ---\n"
    claimed_rewards = user_data.get('claimed_dex_rewards', [])
    for required, reward in DEX_REWARD_TIERS.items():
        status = "✅ (已领取)" if required in claimed_rewards else f"({len(user_dex)}/{required})"
        footer_text += f"收集 {required} 种鱼: {reward['text']} {status}\n"
    footer_text += "\n继续努力，成为真正的海洋之王吧！"
    forward_nodes.append(create_node(footer_text))


    base_delay = random.uniform(1.2, 3.2)
    packaging_delay = random.uniform(0.2, 0.5)
    total_delay = base_delay + packaging_delay
    print(f"[鱼类图鉴] 模拟钩子延迟: {total_delay:.2f}s")
    await asyncio.sleep(total_delay)

    # e. 发送合并转发消息
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        await matcher.finish(f"呜...图鉴太大，年年打包失败了...错误: {e}")


@fishing_matcher.receive()
async def _(event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user_choice = event.get_plaintext().strip()
    step = state.get("step")

    # 1. 处理“私房钱”事件的回复
    if step == "money_choice": 
        user_data = get_or_create_user(user_id)
        if "1" in user_choice or "还给她" in user_choice:
            favor_change = 25
            bonus_item = "幸运鱼饵"
            produce_item(bonus_item, 1)
            
            inventory = user_data.get('inventory', [])
            inventory.append(bonus_item)
            new_favor = user_data['favorability'] + favor_change
            
            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'inventory': inventory})
            
            await matcher.finish(f"你把荷包还给了年年，她松了一口气，脸红着小声说：“谢、谢谢你...这个...就当作谢礼好了！”\n你归还了私房钱，年年对你的信任和好感大幅提升了！(好感度+{favor_change})\n【年年送给了你一个“{bonus_item}”作为谢礼！】")

        elif "2" in user_choice or "自己留下" in user_choice:
            favor_change = -40
            money_gain = random.randint(150, 300)
            produce_item("小鱼干", money_gain)

            new_favor = user_data['favorability'] + favor_change
            new_fish_count = user_data['fish_count'] + money_gain

            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'fish_count': new_fish_count})
            
            await matcher.finish(f"你决定将这笔横财收入囊中。年年眼睁睁地看着你拿走了她的小金库，气得浑身发抖，眼角泛起了泪光。\n“呜...你这个...坏蛋！我再也不理你了！”\n你获得了【{money_gain}】条小鱼干，但年年对你的好感度降到了冰点。(好感度{favor_change})")
        
        else:
            await matcher.reject("年年没听清你的选择，请重新回复 1 或 2 哦！")

    # 2. 处理“金年年与银年年”事件的回复
    elif step == "nian_choice":
        user_data = get_or_create_user(user_id)
        inventory = user_data.get('inventory', [])
        
        # 诚实的选择
        if "3" in user_choice or "不" in user_choice:
            favor_change = 20
            produce_item("金年年玩偶", 1)
            produce_item("银年年玩偶", 1)
            inventory.extend(["金年年玩偶", "银年年玩偶"])
            
            new_favor = user_data['favorability'] + favor_change
            
            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'inventory': inventory})
            
            await matcher.finish(f"年年赞许地看着你：“你真是一个诚实的好孩子！为了奖励你的诚实，这两个都送给你啦！”\n你诚实的品格赢得了年年的赞赏！(好感度+{favor_change})\n【你获得了“金年年玩偶”和“银年年玩偶”！】")

        # 贪心的选择
        elif "1" in user_choice or "金" in user_choice or "2" in user_choice or "银" in user_choice:
            favor_change = -10
            new_favor = user_data['favorability'] + favor_change

            update_user_assets_hybrid(user_id, {'favorability': new_favor})
            
            await matcher.finish(f"“哼！贪心的家伙！”年年双手抱胸，鼓起了脸颊，“你太不诚实了，我什么都不会给你的！”\n说完，两个闪闪发光的年年玩偶都消失在了水波中。\n（你的贪心让年年有些失望，好感度{favor_change}）")
        
        else:
            await matcher.reject("年年没听懂你的回答，请重新回复 1, 2, 或 3 哦！")


dragon_resonate_matcher = on_command("与龙共鸣", aliases={"呼唤神龙"}, priority=5, block=True)

@log_item_stats
@dragon_resonate_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])

    dragon_name = None
    if "瀚海龙神" in inventory:
        dragon_name = "瀚海龙神"
    elif "汐流之龙" in inventory:
        dragon_name = "汐流之龙"

    if not dragon_name:
        await matcher.finish("“嗯？”年年疑惑地看着你，“你在和谁说话呀？空气里并没有龙的气息哦。”")
        return

    dragon_state = user.get('dragon_state', 'active')
    if dragon_state == 'sleeping':
        await matcher.finish(f"你的【{dragon_name}】正蜷缩在背包深处沉睡着...它现在听不到你的呼唤。\n需要使用「/唤醒龙」和【月神的眼泪】才能叫醒它。")
        return

    today = date.today().isoformat()
    last_feed_date = user.get('last_dragon_feed_date', '1970-01-01')
    if last_feed_date != today:
        # 饥饿惩罚机制
        produce_item("破靴子", 3)
        inventory.append("破靴子")
        inventory.append("破靴子")
        inventory.append("破靴子")
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'last_dragon_resonate_date': today})
        await matcher.finish(f"空气中传来【{dragon_name}】极其虚弱的一声叹息...它今天还饿着肚子，连现身回应你的力气都没有了。\n水面咕嘟咕嘟冒了几个泡，浮上来3个【破靴子】。\n（提示：龙每天需要吃掉至少1条稀有或以上级别的鱼，使用「/喂龙 [鱼名]」来喂食！）")
        return

    # 每日冷却判断
    last_resonate_date = user.get('last_dragon_resonate_date', '1970-01-01')
    if last_resonate_date == today:
        await matcher.finish("“汐流之龙今天似乎有些疲惫了，还是让它好好休息一下吧。”年年小声劝说道，“明天再来呼唤它吧。”")
        return

    intro_texts = [
        "你轻轻拍了拍背包，小声呼唤着里面那个神奇的小家伙...",
        "你拿出一条小鱼干在半空中晃了晃，试图引起伙伴的注意...",
        "你在心里默默呼唤着伙伴的名字，感觉周围的空气变得湿润起来...",
    ]
    appearance_texts = [
        "伴随着“咕噜噜”的水泡声，【汐流之龙】的虚影从半空中钻了出来，它开心地围着你绕圈圈，还调皮地用尾巴扫了一下年年的鼻子。",
        "一阵清爽的水汽扑面而来，【汐流之龙】乘着一朵小水花悄然现身，它亲昵地蹭了蹭你的脸颊，发出了像小猫一样的呼噜声。",
        "一团蓝色的光芒汇聚成形，【汐流之龙】打着哈欠出现了。年年在一旁抱起手臂：“哼，这贪睡的家伙终于舍得出来啦？”",
    ]
    
    reward_pool = {
        "fish_count_large": {
            "type": "fish_count", "min": 1000, "max": 2000, "weight": 3, # 数量下调
            "text": "汐流之龙调皮地喷出一口水花，水花在半空中居然变成了一场“小鱼干雨”！足足有 {amount} 条！年年兴奋地在下面用裙子接：“发财啦发财啦！”",
        },
        "fish_count_tiny": {
            "type": "fish_count", "min": 88, "max": 288, "weight": 25, # 权重最高
            "text": "汐流之龙打了个响亮的喷嚏，水珠溅到你和年年身上，变成了 {amount} 条小鱼干。年年一边擦脸一边嘟囔：“看在小鱼干的份上，原谅你了！”",
        },
        "normal_bait": {
            "type": "item", "name": "普通鱼饵", "quantity": 3, "weight": 20,
            "text": "龙息拂过水面，三团水草凝聚成了【普通鱼饵】x3，静静地漂浮到你面前。",
        },
        "favorability_boost_small": {
            "type": "favor", "min": 3, "max": 8, "weight": 18,
            "text": "汐流之龙用头蹭了蹭年年，年年开心地眯起了眼睛，对你的好感度提升了 {amount} 点。",
        },
        "advanced_bait": {
            "type": "item", "name": "高级鱼饵", "quantity": 1, "weight": 12,
            "text": "龙吟声似乎惊动了水底的某些生物，一枚【高级鱼饵】被水流托起，送到了你的手中。",
        },
        "lucky_bait": {
            "type": "item", "name": "幸运鱼饵", "quantity": 1, "weight": 8,
            "text": "汐流之龙的尾巴在水里搅了搅，竟然卷上来一枚闪闪发光的【幸运鱼饵】！",
        },
        "favorability_boost_medium": {
            "type": "favor", "min": 10, "max": 15, "weight": 5,
            "text": "汐流之龙为你和年年表演了一段优雅的水中舞蹈，年年被深深迷住了，觉得拥有你这样的伙伴是全天下最棒的事！(好感度提升了 {amount} 点！)",
        },
        "dragon_scale": {
            "type": "item", "name": "龙之鳞", "quantity": 1, "weight": 2,
            "text": "汐流之龙温和地看着你，从额间轻轻剥下一片流光溢彩的【龙之鳞】，递到了你的手中。这片龙鳞蕴含着纯粹的力量。",
        },
        "cat_god_proof": {
            "type": "item", "name": "猫神渔凭", "quantity": 1, "weight": 1,
            "text": "龙吟声中，你仿佛听到了大海的呼唤。一枚刻着猫神印记的【猫神渔凭】在水中凝聚成形，飞入了你的背包。这是来自海洋与猫神的双重祝福。",
        },
        "moon_tear": {
            "type": "item", "name": "月神的眼泪", "quantity": 1, "weight": 1.5,
            "text": "汐流之龙仰天长啸，引来一缕月光。月光在它爪中凝聚成一滴晶莹的【月神的眼泪】，充满了生命的气息。",
        },
        "chaos_catalyst": {
            "type": "item", "name": "混沌催化剂", "quantity": 1, "weight": 0.5, # 权重极低
            "text": "龙的眼中闪过一丝混沌，它从时空的裂隙中抓出了一瓶不断翻腾的【混沌催化剂】。它似乎在示意你，可以用这份危险的力量去创造奇迹。",
        },
        "favorability_boost": {
            "type": "favor", "min": 10, "max": 20, "weight": 1,
            "text": "汐流之龙什么也没给，只是静静地看着你和年年，发出一声满足的低吼。年年被这威严又温柔的样子迷住了，她觉得拥有你这样的伙伴，是全天下最棒的事！(好感度提升了 **{amount}** 点！)",
        },
    }

    # 首次/后续奖励数量判断
    is_first_time = not user.get('dragon_first_resonated', False)
    
    if is_first_time:
        # 如果是首次，奖励数量为2-3个，并设置一个更华丽的提示文本。
        num_rewards = random.randint(2, 3)
        reward_intro_text = "初次呼唤似乎让汐流之龙格外兴奋，它为你带来了数件闪耀着光芒的赠礼！"
    else:
        # 如果不是首次，固定只奖励1个。
        num_rewards = 1
        reward_intro_text = "龙吟过后，一件赠礼从虚影中缓缓落下..."

    response_lines = [random.choice(intro_texts), random.choice(appearance_texts), reward_intro_text]
    
    # 执行共鸣与奖励
    # 使用权重进行抽样，确保稀有道具的产出得到控制。
    pool_keys = list(reward_pool.keys())
    pool_weights = [reward_pool[key]['weight'] for key in pool_keys]
    chosen_reward_keys = random.choices(pool_keys, weights=pool_weights, k=num_rewards)
    
    fish_gain = 0
    favor_gain = 0
    inventory = user.get('inventory', [])
    
    for key in chosen_reward_keys:
        reward = reward_pool[key]
        item_name = "" # 初始化变量
        
        if reward['type'] == 'fish_count':
            amount = random.randint(reward['min'], reward['max'])
            fish_gain += amount
            response_lines.append(f"✨ {reward['text'].format(amount=amount)}")
        elif reward['type'] == 'favor':
            amount = random.randint(reward['min'], reward['max'])
            favor_gain += amount
            response_lines.append(f"💖 {reward['text'].format(amount=amount)}")
        elif reward['type'] == 'item':
            item_name = reward['name']
            quantity = reward['quantity']
            for _ in range(quantity):
                inventory.append(item_name)
            produce_item(item_name, quantity)
            # 将随机鱼名填入提示文本
            response_lines.append(f"🎁 {reward['text'].format(item_name=item_name)}")
            
    produce_item("小鱼干", fish_gain)
    
    # 更新用户数据，并标记首次使用
    user['fish_count'] += fish_gain
    user['favorability'] = user.get('favorability', 0) + favor_gain
    
    update_payload = {
        'fish_count': user['fish_count'],
        'favorability': user['favorability'],
        'inventory': inventory,
        'last_dragon_resonate_date': today
    }
    
    # 如果是首次使用，就在数据库中永久记录下来。
    if is_first_time:
        update_payload['dragon_first_resonated'] = True

        await grant_achievement(bot, event, user_id, "驯龙高手（见习）")
    
    update_user_assets_hybrid(user_id, update_payload)

# 动态将硬编码的“汐流之龙”替换为玩家实际拥有的龙的名称
    final_text = "\n\n".join(response_lines)
    if dragon_name == "瀚海龙神":
        final_text = final_text.replace("汐流之龙", "瀚海龙神")
    
    await matcher.finish("\n\n".join(response_lines))


def _update_dex_for_gambler(user_data: dict, fish_name: str, weight: float, quantity: int = 1) -> (dict, str):
    """
    一个专门为“深海赌徒”事件设计的辅助函数，用于更新鱼类图鉴并返回提示文本。
    它接收用户数据、鱼名、重量和数量，返回更新后的用户数据副本和一条结果消息。
    """
    # 从传入的用户数据中安全地获取图鉴字典。
    fish_dex = user_data.get('fish_dex', {})
    bonus_text = "" # 初始化返回的提示消息为空。

    # 检查这条鱼是否是第一次被捕获。
    if fish_name not in fish_dex:
        # 如果是首次捕获，创建新的图鉴条目。
        fish_dex[fish_name] = {'heaviest': weight, 'count': quantity}
        # 准备一条“新发现”的提示消息。
        bonus_text = f"\n\n【✨新发现!】你解锁了图鉴中的鱼类：{fish_name}！"
    else:
        # 如果不是首次捕获，则累加数量。
        fish_dex[fish_name]['count'] += quantity
        # 检查本次捕获的重量是否打破了最重纪录。
        if weight > fish_dex[fish_name].get('heaviest', 0.0):
            fish_dex[fish_name]['heaviest'] = weight
            # 准备一条“破纪录”的提示消息。
            bonus_text = f"\n\n【破纪录!】你钓上来的这条{fish_name}重达{weight}kg，刷新了你的个人纪录！"

    # 将更新后的图鉴数据放回用户数据副本中。
    user_data['fish_dex'] = fish_dex
    # 返回更新后的用户数据副本和生成的提示消息。
    return user_data, bonus_text


take_it_matcher = on_command("收手", aliases={"拿走"}, priority=4, block=True)
@take_it_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    pending_fish_data = user.get('gambler_hook_pending_fish')
    if not pending_fish_data:
        await matcher.finish("你当前没有需要做出抉择的渔获哦。")
        return

    fish_name = pending_fish_data['name']
    fish_weight = pending_fish_data.get('weight', 0.0)
    
    inventory = user.get('inventory', [])
    inventory.append(fish_name)
    produce_item(fish_name, 1)

    user, dex_bonus_text = _update_dex_for_gambler(user, fish_name, fish_weight, 1)


    update_user_assets_hybrid(user_id, {
        'inventory': user['inventory'], 
        'gambler_hook_pending_fish': None,
        'fish_dex': user['fish_dex'] 
    })
    await matcher.finish(f"明智的选择。你放弃了赌博，将【{fish_name}】稳稳地放入了背包。{dex_bonus_text}")


double_down_matcher = on_command("加倍", priority=4, block=True)
@double_down_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    # 同样检查是否有待决策的鱼
    pending_fish_data = user.get('gambler_hook_pending_fish')
    if not pending_fish_data:
        await matcher.finish("你当前没有可以加倍的渔获哦。")
        return

    fish_name = pending_fish_data['name']
    bet_cost = 200

    # 检查玩家的小鱼干是否足够支付赌注
    if user.get('fish_count', 0) < bet_cost:
        await matcher.finish(f"你的小鱼干不足{bet_cost}条，无法支付赌注！赌博取消了。")
        return
        
    is_success = random.random() < 0.25
    dex_bonus_text = ""
    if is_success:
        fish_weight = pending_fish_data.get('weight', 0.0)
        user, dex_bonus_text = _update_dex_for_gambler(
            user, fish_name, fish_weight, 3
        )
        grant_items = [fish_name] * 3
        fish_dex = user['fish_dex']
    else:
        grant_items = ["断掉的鱼线"]
        fish_dex = None
    try:
        settle_gambler_hook(
            user_id, bet_cost, pending_fish_data, grant_items,
            fish_dex=fish_dex,
        )
    except ValueError:
        await matcher.finish("赌徒鱼钩的暂存渔获或余额刚刚发生了变化，本次没有扣款，请重新确认后再试。")
        return
    consume_item("小鱼干", bet_cost) # 记录消耗
    for item_name, count in Counter(grant_items).items():
        produce_item(item_name, count)

    await matcher.send("你将鱼和200小鱼干一同抛回深渊作为祭品...水面下暗流涌动，等待着命运的判决！")
    await asyncio.sleep(2.5) # 增加仪式感

    if is_success:
        # 成功
        await grant_achievement(bot, event, user_id, "梭哈是一种智慧")
        await matcher.finish(
            f"✨奇迹发生了！✨\n深渊回应了你的贪婪！三条一模一样的【{fish_name}】跃出水面，被你收入囊中！一场豪赌，大获全胜！{dex_bonus_text}"
        )

    else:
        # 失败
        await grant_achievement(bot, event, user_id, "血本无归")
        await matcher.finish(
            "水面恢复了平静，仿佛什么都没发生过...你的鱼、你的小鱼干，都消失了。\n"
            "只有一根【断掉的鱼线】飘了上来，仿佛在嘲笑你的贪婪。\n"
            "年年拍了拍你的肩膀：“哼，都说了不要贪心啦，笨蛋！”"
        )
# ---



# ---
# 绝密鱼饵工坊指令系统
# ---
top_secret_shop_matcher = on_command("绝密鱼饵铺", aliases={"鱼饵工坊"}, priority=5, block=True)

@top_secret_shop_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    shop = get_or_refresh_top_secret_shop()
    
    if shop.get("is_closed"):
        await matcher.finish(f"（门上挂着一块歪歪扭扭的牌子：今日停业）\n年年气鼓鼓地抱怨：“都怪你们平时太抠门！{shop.get('closed_reason')}”")
        return
        
    stock = shop.get("stock", {})
    if not stock or all(v == 0 for v in stock.values()):
        await matcher.finish("“哎呀，今天的绝密鱼饵已经全部卖光啦！”年年摊了摊手，“要想补货的话，可以使用「/贿赂年年进货」哦...不过可是要出代购费的！”")
        return
        
    # 构建合并转发节点
    forward_nodes = []
    
    # 辅助函数
    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年",
                "uin": bot.self_id,
                "content": content,
            },
        }
        
    intro_text = (
        "🐾 【年年的绝密鱼饵工坊】🐾\n"
        "（嘘...这些可是本猫娘精心调配的好东西，能帮你钓到特定的猎物哦！全群限量，先到先得！）\n"
        "使用指令「/购买绝密鱼饵 鱼饵名称」来进行兑换！"
    )
    forward_nodes.append(create_node(intro_text))

    for idx, (bait_name, amount) in enumerate(stock.items(), 1):
        if amount <= 0:
            forward_nodes.append(create_node(f"🚫 【{bait_name}】\n今日已售罄！"))
            continue
        
        bait_info = TOP_SECRET_BAITS[bait_name]
        # 原本的 cost_str 生成逻辑，引入半价计算和UI提示
        is_discounted = (bait_name == shop.get("discounted_bait"))
        cost_strs = []
        for k, v in bait_info['costs'].items():
            final_cost = max(1, v // 2) if is_discounted else v
            cost_strs.append(f"{k}×{final_cost}")
        cost_str = " + ".join(cost_strs)
        
        discount_tag = " ✨【今日半价】" if is_discounted else ""
        
        bait_text = (
            f"🐟 鱼饵 {idx}: 【{bait_name}】{discount_tag} (今日剩余: {amount}个)\n\n"
        
            f"🎯 【隐秘目标】：{bait_info['desc']}\n"
            f"⚙️ 【制作与设计档案】\n{bait_info['detailed_desc']}\n\n"
            f"💰 【所需材料】\n{cost_str}"
        )
        forward_nodes.append(create_node(bait_text))
        
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        await matcher.finish(f"呜...商品目录太厚，年年没拿稳掉地上了...错误: {e}")

buy_secret_bait_matcher = on_command("购买绝密鱼饵", priority=5, block=True)

@buy_secret_bait_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    args = event.get_plaintext().replace("/购买绝密鱼饵", "").strip()
    
    if not args:
        await matcher.finish("你要买哪个呀？格式：/购买绝密鱼饵 鱼饵名称")
        return
        
    shop = get_or_refresh_top_secret_shop()
    if shop.get("is_closed"):
        await matcher.finish("今天没钱进货，停业啦！")
        return

    # 支持玩家输入商品序号（1或2）自动转换
    stock_keys = list(shop.get("stock", {}).keys())
    if args.isdigit():
        idx = int(args) - 1
        if 0 <= idx < len(stock_keys):
            args = stock_keys[idx] # 自动将序号转换为完整的鱼饵名称
        
    if args not in shop.get("stock", {}):
        await matcher.finish("店里今天没有卖这个鱼饵，或者你名字打错啦！可以使用「/绝密鱼饵铺」查看今日库存。")
        return
        
    if shop["stock"][args] <= 0:
        await matcher.finish("哎呀，这个鱼饵已经被别人买光啦！")
        return
        
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])
    costs = TOP_SECRET_BAITS[args]["costs"]
    
    # 材料不足的提前校验应用半价逻辑
    is_discounted_check = (args == shop.get("discounted_bait"))
    
    # 检查材料
    for item_name, count_needed in costs.items():
        final_cost_check = max(1, count_needed // 2) if is_discounted_check else count_needed
        if inventory.count(item_name) < final_cost_check:
            await matcher.finish(f"你的材料不够哦！需要【{item_name}】×{final_cost_check}，你只有 {inventory.count(item_name)} 个。")
            return

            
    try:
        settlement = purchase_secret_bait(user_id, args, costs)
    except ValueError:
        await matcher.finish("太可惜了！就在你掏出材料的瞬间，库存或材料状态发生了变化，这次没有成交。")
        return
    for item_name, actual_count in settlement["actual_costs"].items():
        consume_item(item_name, actual_count)
    produce_item(args, 1)

    try:
        await grant_achievement(bot, event, user_id, "黑市里的冤大头")
    except Exception as e:
        print(f"[成就] 触发黑市里的冤大头失败: {e}")
    await matcher.finish(f"“交易成立！不许跟别人说哦！”年年小心翼翼地把一个散发着诡异气息的包裹递给你。\n（你获得了【{args}】×1，可以在下次钓鱼时自动使用！）")

bribe_restock_matcher = on_command("贿赂年年进货", priority=5, block=True)

@bribe_restock_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])
    

    # 读取疲劳度并进行拦截
    shop = get_or_refresh_top_secret_shop()
    bribe_count = shop.get("bribe_count", 0)

    if bribe_count >= 3:
        await matcher.finish("（年年瘫倒在猫窝里，痛苦地摆了摆手）\n“不行了不行了...我今天跑黑市跑得腿都断了，那些守卫看我的眼神都不对了！打死我也不去了！明天再说吧喵！”")
        return

    # 动态增加疲劳风险费
    fatigue_penalty_fish = bribe_count * 1000
    fatigue_penalty_rift = bribe_count * 50

    base_fish_cost = 2000 + fatigue_penalty_fish
    base_rift_cost = 1000 + fatigue_penalty_rift
    
    # 检索剧情道具
    found_plot_items = []
    for item in PLOT_ITEMS_FOR_BRIBE:
        if item in inventory:
            count = inventory.count(item)
            found_plot_items.extend([item] * count)
            
    # 最多使用3个剧情道具进行减免
    used_items = found_plot_items[:3]
    discount_fish = len(used_items) * 500
    # 每个道具抵扣 200 碎片。
    discount_rift = len(used_items) * 200 
    
    
    final_fish_cost = max(500, base_fish_cost - discount_fish)
    final_rift_cost = max(5, base_rift_cost - discount_rift)
    
    if user_data.get('fish_count', 0) < final_fish_cost or user_data.get('rift_fragments', 0) < final_rift_cost:
        if used_items:
            await matcher.finish(f"“就算你拿出了这些...让人有些在意的旧东西...”年年别过头去，试图掩饰眼神里的波动，“该给的跑腿费也是不能少的！你至少还得凑齐 {final_fish_cost} 条小鱼干和 {final_rift_cost} 个裂隙碎片！”")
        else:
            await matcher.finish(f"“哼，就这点家当也想收买我？”年年双手叉腰，“想让我去那种危险的地方跑腿，至少得给我准备 {final_fish_cost} 条小鱼干和 {final_rift_cost} 个裂隙碎片！本猫娘的出场费可是很贵的！”")
        return
        
    state["final_fish_cost"] = final_fish_cost
    state["final_rift_cost"] = final_rift_cost
    state["used_items"] = used_items
    state["step"] = "confirm_bribe"
    
    if used_items:
        item_counts = {}
        for item in used_items:
            item_counts[item] = item_counts.get(item, 0) + 1
        # 格式化为 "一张模糊的照片x3" 的形式，如果只有1个就不显示数量
        item_str = "、".join([f"{k}x{v}" if v > 1 else k for k, v in item_counts.items()])
    else:
        item_str = "无"
    
    msg = (f"“想让本猫娘去黑市跑一趟补货？”年年打量着你。\n"
           f"当前基础代购费：{base_fish_cost}小鱼干 + {base_rift_cost}裂隙碎片。\n")
           
    if used_items:
        # 基于玩家提供的设定，针对特定道具定制特殊文本
        lore_triggers = {
            "一串数字ID卡": "她盯着那张冰冷的金属卡片，指尖轻轻拂过上面的‘Nyan-03-Alpha’字样。她沉默了很久，小声说：‘…虽然我不喜欢这个冷冰冰的名字，但…它证明了那个人曾经存在过…’",
            "一张模糊的照片": "她的目光落在那张失焦的老旧照片上，看着那个穿着白色研究服的人影。她的眼神变得无比柔软，像是在做梦一样：‘这个人……我虽然不记得名字了，但每次看到他，总觉得心里好暖和……’",
            "损坏的研究员ID卡": "她看着那张沾着污渍的ID卡，身体微微颤抖了一下。‘…白色的房间，红色的警报…不要吵了…’她喃喃自语，痛苦地闭上了眼睛。",
            "褪色的猫咪项圈": "她小心翼翼地把项圈捧在手里，似乎想起了很久以前，在一个很温暖的怀抱里，有人轻轻为她戴上它的那个下午。"
        }
        
        # 随机抽取其中一个被消耗的道具来触发回忆（避免文字堆叠过多）
        trigger_item = used_items[0]
        lore_text = lore_triggers.get(trigger_item, f"她的眼神在看到【{trigger_item}】时闪过一丝不易察觉的悲伤，仿佛陷入了某种遥远的回忆...")
        
        msg += f"（你拿出了 {item_str} ...）\n{lore_text}\n\n"
        msg += f"年年深吸了一口气，回过神来，故意用傲娇的语气掩饰刚才的失态：“哼，看...看在这些东西的份上，我就算你便宜点好了！才不是因为别的什么原因呢！”\n"
        
    msg += f"最终需要支付：【{final_fish_cost}小鱼干】和【{final_rift_cost}裂隙碎片】。"
    if used_items:
        msg += f"（将会消耗掉你包里的 {item_str}）"
        
    msg += "\n\n是否确认贿赂并刷新商店？(请回复 确认 / 取消)"
    await matcher.send(MessageSegment.at(user_id) + "\n" + msg)

@bribe_restock_matcher.receive()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    if state.get("step") != "confirm_bribe": return
    user_choice = event.get_plaintext().strip()
    
    if "取消" in user_choice or "不" in user_choice:
        await matcher.finish("“哼，没钱就别来烦我！”年年撇了撇嘴。")
        return
        
    if "确认" in user_choice:
        user_id = str(event.user_id)
        user_data = get_or_create_user(user_id)
        
        fish_cost = state["final_fish_cost"]
        rift_cost = state["final_rift_cost"]
        used_items = state["used_items"]
        
        if user_data.get('fish_count', 0) < fish_cost or user_data.get('rift_fragments', 0) < rift_cost:
            await matcher.finish("你刚刚是不是偷偷把钱花掉了！余额不足，交易取消！")
            return
            
        chosen_baits = random.sample(list(TOP_SECRET_BAITS.keys()), 2)
        new_stock = {bait: 3 for bait in chosen_baits}
        try:
            settlement = settle_secret_shop_restock_bribe(
                user_id, fish_cost, rift_cost, used_items,
                date.today().isoformat(), new_stock,
            )
        except ValueError:
            await matcher.finish("你确认得太晚啦，黑市行情或背包状态已经变化，这次没有扣款。请重新发起进货请求！")
            return
        
        for item in used_items:
            consume_item(item, 1)
        consume_item("小鱼干", fish_cost)
        consume_item("裂隙碎片", rift_cost)
        
        shop = settlement["shop"]

        await matcher.finish(f"“收到你的诚意啦！看在这么多小鱼干的份上...本猫娘就勉为其难再去黑市跑一趟吧！（今日疲劳度：{shop['bribe_count']}/3）”\n（黑市鱼饵库已刷新！使用「/绝密鱼饵铺」查看新货吧！）")



bribe_discount_matcher = on_command("贿赂年年打折", aliases={"塞红包"}, priority=5, block=True)

@bribe_discount_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    shop = get_or_refresh_top_secret_shop()
    
    if shop.get("is_closed"):
        await matcher.finish("“我都关门歇业啦，塞红包也没用！”年年把你的手推了回来。")
        return
        
    stock = shop.get("stock", {})
    available_baits = [bait for bait, amount in stock.items() if amount > 0]
    
    if not available_baits:
        await matcher.finish("“货都卖光啦！打折也没东西卖给你呀，笨蛋！”")
        return
        
    if shop.get("discounted_bait"):
        await matcher.finish(f"“贪心鬼！今天【{shop['discounted_bait']}】已经打过折啦，本猫娘可是要亏本的，明天再说！”")
        return
        
    bribe_cost = 1000
    user_data = get_or_create_user(user_id)
    if user_data.get('fish_count', 0) < bribe_cost:
        await matcher.finish(f"“没钱还想套近乎？”年年白了你一眼，“这可是黑市，没个 {bribe_cost} 条小鱼干，休想让我去和供货商砍价！”")
        return
        
    # 随机选择一种仍在售的鱼饵打折
    chosen_bait = random.choice(available_baits)
    try:
        settle_secret_shop_discount_bribe(user_id, bribe_cost, chosen_bait)
    except ValueError:
        await matcher.finish("“慢着，黑市的价签好像刚被别人动过了！”年年把小鱼干推了回来，“这次不算，重新看看货架再说！”")
        return
    consume_item("小鱼干", bribe_cost)
    
    await matcher.finish(f"年年飞快地把 {bribe_cost} 条小鱼干揣进兜里，清了清嗓子：\n“咳咳，看在你这么懂事的份上...我刚才去偷偷改了价签！”\n✨今日惊喜：【{chosen_bait}】所需制作材料全部减半！快去「/绝密鱼饵铺」看看吧！")




# ---
# 龙的投喂与唤醒系统
# ---
feed_dragon_matcher = on_command("喂龙", aliases={"喂食龙"}, priority=5, block=True)
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Message

@log_item_stats
@feed_dragon_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    
    dragon_name = None
    if "瀚海龙神" in inventory:
        dragon_name = "瀚海龙神"
    elif "汐流之龙" in inventory:
        dragon_name = "汐流之龙"

    if not dragon_name:
        await matcher.finish("“嗯？”年年疑惑地看着你，“你连龙都没有，要喂空气吗？”")
        return

    today = date.today().isoformat()
    if user.get('last_dragon_feed_date') == today:
        await matcher.finish(f"你的【{dragon_name}】今天已经吃饱啦，它满意地打了个饱嗝，让你明天再来喂它。")
        return

    fish_to_feed = args.extract_plain_text().strip()
    if not fish_to_feed:
        await matcher.finish("你想喂什么给它吃呀？指令格式：/喂龙 [鱼名]\n（提示：龙很挑食，每天需要吃掉品质为“稀有”或以上的鱼。喂食同类“鲤鱼王”可以大幅增加进化进度！）")
        return

    if fish_to_feed not in inventory:
        await matcher.finish(f"你的背包里没有【{fish_to_feed}】哦！")
        return

    progress_gain = 1
    # 吞噬逻辑喂食鲤鱼王直接给10点进度
    if fish_to_feed in ["鲤鱼王", "蓄势待发的鲤鱼王"]:
        progress_gain = 10
    else:
        rarity = FISH_RARITY_LABELS.get(fish_to_feed, "未知")
        if rarity not in ["稀有", "非常稀有", "传说"]:
            await matcher.finish(f"“吼...”【{dragon_name}】嫌弃地看了一眼【{fish_to_feed}】({rarity}品质)，把头转了过去。它只吃“稀有”及以上级别的鱼！")
            return

    # 喂食成功
    inventory.remove(fish_to_feed)
    consume_item(fish_to_feed, 1)
    
    if dragon_name == "瀚海龙神":
        # 满级龙只更新喂食日期，不加无用进度
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'last_dragon_feed_date': today
        })
        await matcher.finish(f"你将肥美的【{fish_to_feed}】抛向空中，【瀚海龙神】优雅地腾空而起，一口将其吞下，还开心地吐了个泡泡！\n年年在旁边咽了咽口水，小声抗议：“呜...它吃的比我都好！那可是本猫娘最喜欢的鱼！”\n（龙今天已经吃饱了，对你充满了感激，快使用「/与龙共鸣」看看它的回馈吧！）")
        return

    new_progress = user.get('dragon_rare_fish_count', 0) + progress_gain
    
    if new_progress >= 100:
        # 当场触发进化机制
        inventory.remove("汐流之龙")
        consume_item("汐流之龙", 1)
        inventory.append("瀚海龙神")
        produce_item("瀚海龙神", 1)
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'last_dragon_feed_date': today,
            'dragon_rare_fish_count': 0
        })
        await matcher.finish(f"你将【{fish_to_feed}】抛向空中，【汐流之龙】一口将其接住吞下！\n【奇迹降临！】似乎是这顿大餐成为了契机，【汐流之龙】在一阵耀眼的水色光芒中，褪去了稚嫩的形态，蜕变进化为华美威严的——【瀚海龙神】！\n年年惊呆了：“吃了一条鱼就变大了？！要是年年也多吃点，是不是也能长高...”")
        return
    else:
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'last_dragon_feed_date': today,
            'dragon_rare_fish_count': new_progress
        })
        
        extra_msg = ""
        if progress_gain == 10:
            extra_msg = f"\n（同族的星光蕴含着奇妙的能量！龙的进化进度大幅增加 +10！当前：{new_progress}/100）"
        else:
            extra_msg = f"\n（吸收了美味的灵气！龙的进化进度增加 +1！当前：{new_progress}/100）"
            
        await matcher.finish(f"你将【{fish_to_feed}】抛向空中，【汐流之龙】欢快地转了个圈，一口将其接住吞下！{extra_msg}\n年年在旁边气鼓鼓地跺脚：“我的！那本来应该是我的晚饭！你这个偏心鬼！”\n（龙今天已经吃饱了，快使用「/与龙共鸣」看看它的回馈吧！）")


wake_dragon_matcher = on_command("唤醒龙", aliases={"唤醒神龙"}, priority=5, block=True)

@log_item_stats
@wake_dragon_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    
    if "瀚海龙神" not in inventory and "汐流之龙" not in inventory:
        await matcher.finish("你并没有龙需要唤醒哦。")
        return

    if user.get('dragon_state', 'active') != 'sleeping':
        await matcher.finish("你的龙现在精神奕奕，并没有在沉睡呀！")
        return

    if "月神的眼泪" not in inventory:
        await matcher.finish("唤醒沉睡的巨龙需要极其珍贵的【月神的眼泪】，你的背包里似乎没有这件物品。")
        return

    inventory.remove("月神的眼泪")
    consume_item("月神的眼泪", 1)
    
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'dragon_state': 'active'
    })
    await matcher.finish("你将一滴珍贵的【月神的眼泪】轻轻滴在沉睡的巨龙额头上。\n一圈温柔的蓝色光晕荡漾开来，它缓缓睁开眼睛，伸了个大大的懒腰，带起的水汽把年年的头发都吹乱了！\n“呸呸呸！这笨龙，一醒来就捣乱！”年年一边整理头发一边抱怨，但摇晃的尾巴出卖了她开心的心情。\n（你的龙已经苏醒，恢复了往日的活力！）")


# 龙的放生与压榨，需要再次确认。
release_dragon_matcher = on_command("放生龙", aliases={"压榨龙"}, priority=5, block=True)

@release_dragon_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    
    dragon_name = None
    if "瀚海龙神" in inventory:
        dragon_name = "瀚海龙神"
    elif "汐流之龙" in inventory:
        dragon_name = "汐流之龙"

    if not dragon_name:
        await matcher.finish("“嗯？”年年疑惑地歪了歪脑袋，“你连龙都没有，要放生空气吗？”")
        return

    # 识别玩家使用的是“放生”还是“压榨”，并存入state
    cmd_text = event.get_plaintext().strip()
    is_squeeze = "压榨" in cmd_text
    state["action_type"] = "squeeze" if is_squeeze else "release"
    state["dragon_name"] = dragon_name
    state["step"] = "confirm_dragon_action"

    if is_squeeze:
        await matcher.send(
            MessageSegment.at(user_id) +
            f"\n【警告】你正准备压榨【{dragon_name}】以获取它的全部力量结晶！\n"
            f"这是一个不可逆的残酷决定，失去龙后你将无法再获得它的庇护。\n"
            f"确定要这么做吗？（请回复 确认 / 取消）"
        )
    else:
        await matcher.send(
            MessageSegment.at(user_id) +
            f"\n【提示】你正准备放生【{dragon_name}】，让它重归自然。\n"
            f"它会留下极其珍贵的礼物作为感谢，但你将失去这个伙伴。\n"
            f"确定要解开契约吗？（请回复 确认 / 取消）"
        )

@release_dragon_matcher.receive()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    if state.get("step") != "confirm_dragon_action":
        return
        
    user_choice = event.get_plaintext().strip()
    if "取消" in user_choice or "不" in user_choice:
        await matcher.finish("年年松了一口气：“呼...吓死我了，我还以为你真的不要它了呢。”\n（操作已取消）")
        return
        
    if "确认" in user_choice:
        user_id = str(event.user_id)
        user = get_or_create_user(user_id)
        inventory = user.get('inventory', [])
        dragon_name = state["dragon_name"]
        is_squeeze = state["action_type"] == "squeeze"

        if dragon_name not in inventory:
            await matcher.finish("你的龙好像察觉到了危险，提前溜走了...（背包里没有龙）")
            return

        # 从背包移除龙
        inventory.remove(dragon_name)
        consume_item(dragon_name, 1)

        import random
        reward_counts = {}
        given_rewards = []
        reward_lore_text = ""
        favor_change = 0 # 记录好感度变化。
        fish_gain = 0    # 初始化，防范随机未抽中报错
        rift_gain = 0    # 初始化，防范随机未抽中报错
        
        # 区分压榨与放生的奖励逻辑与好感度
        if is_squeeze:
            favor_change = -200 # 压榨狂扣好感度
            
            squeeze_pool = [
                {"name": "龙之鳞", "count": random.randint(20, 50), "desc": "它身上最坚硬的本命鳞片被你无情地一片片活生生剥落，鲜血淋漓。"},
                {"name": "混沌催化剂", "count": random.randint(15, 55), "desc": "巨龙在绝望与痛苦中死去，纯净的灵气被极度的怨念与恶意彻底污染，最终坍缩成了大量散发着不祥气息的危险物质。"},
                {"name": "裂隙碎片", "count": random.randint(3500, 19999), "desc": "龙魂痛苦碎裂的瞬间，暴走的能量撕裂了空间，掉落了大量碎片。"},
                {"name": "小鱼干", "count": random.randint(8000, 15000), "desc": "龙陨落时的浓烈血气引来了深渊的嗜血鱼群，被你顺手一网打尽尽数化为干粮..."}
            ]
            
            # 压榨龙，获得材料和污染的深渊物品。
            selected_rewards = random.sample(squeeze_pool, 3)
            
            lore_lines = []
            for r in selected_rewards:
                lore_lines.append(f"【{r['name']}】x{r['count']}：{r['desc']}")
                if r['name'] == "裂隙碎片":
                    rift_gain = r['count']
                elif r['name'] == "小鱼干":
                    fish_gain = r['count']
                else:
                    given_rewards.extend([r['name']] * r['count'])
                    
            reward_lore_text = "\n".join(lore_lines)

        else:
            favor_change = 100 # 放生大幅增加好感度
            
            release_pool = [
                {"name": "月神的眼泪", "count": random.randint(10, 15), "desc": "龙在腾空离去时，感恩的泪水在月光照射下化作了漫天纯净的结晶。"},
                {"name": "猫神渔凭", "count": random.randint(10, 15), "desc": "这是它在无尽海域中寻得的深海秘宝，临行前倾囊相授，全数托付给了值得信任的你。"},
                {"name": "时间的沙漏", "count": random.randint(10, 15), "desc": "这是它在无尽海域中寻得的深海秘宝，临行前倾囊相授，全数托付给了值得信任的你。"},
                {"name": "龙之鳞", "count": random.randint(10, 15), "desc": "它主动褪下了大片流光溢彩的本命鳞片，作为你们羁绊的永恒见证。"},
                {"name": "小鱼干", "count": random.randint(20000, 35000), "desc": "作为临别的最高谢礼，它用最后的龙威，为你将漫山遍野的鱼群驱赶到了岸边！"},
                {"name": "裂隙碎片", "count": random.randint(200, 500), "desc": "它在穿梭位面重归自由时，龙尾震落的些许时空涟漪。"}
            ]
            
            # 放生逻辑：龙的感恩，大海的馈赠，倾囊相授
            selected_rewards = random.sample(release_pool, 2)
            
            lore_lines = []
            for r in selected_rewards:
                lore_lines.append(f"【{r['name']}】x{r['count']}：{r['desc']}")
                if r['name'] == "裂隙碎片":
                    rift_gain = r['count']
                elif r['name'] == "小鱼干":
                    fish_gain = r['count']
                else:
                    given_rewards.extend([r['name']] * r['count'])
                    
            reward_lore_text = "\n".join(lore_lines)

        for r in given_rewards:
            reward_counts[r] = reward_counts.get(r, 0) + 1
            inventory.append(r)
            produce_item(r, 1)
            
        if fish_gain > 0:
            produce_item("小鱼干", fish_gain)
        if rift_gain > 0:
            produce_item("裂隙碎片", rift_gain)

        # 获取并计算新的好感度
        current_favor = user.get('favorability', 0)
        new_favor = current_favor + favor_change

        # 同步重置龙的相关状态，注入巨额资产，并写入好感度
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'dragon_rare_fish_count': 0,
            'dragon_shield_count': 0,
            'dragon_state': 'active',
            'last_dragon_feed_date': '1970-01-01',
            'fish_count': user.get('fish_count', 0) + fish_gain,
            'rift_fragments': user.get('rift_fragments', 0) + rift_gain,
            'favorability': new_favor
        })

        if is_squeeze:
            response = (
                f"你毫不留情地将【{dragon_name}】的力量强行抽干！\n"
                f"伴随着一声令人心碎的悲鸣，它的身躯化作暗淡的光芒碎裂，庞大的能量与怨念涌入你的背包...\n"
                f"年年吓得尾巴上的毛都炸开了，她躲在旁边的纸箱后面瑟瑟发抖，眼眶红红的，声音带着极度的恐惧与厌恶：“呜...你、你好可怕...它明明那么乖的...为什么一定要这样...我、我不要理你了！”\n\n"
                f"（你冷酷地压榨了龙，换来了以下力量结晶：\n{reward_lore_text}）\n"
                f"【注意：年年对你的残忍感到恐惧与极度失望，好感度暴跌 200 点！当前好感度：{new_favor}】"
            )
        else:
            response = (
                f"你轻轻抚摸着【{dragon_name}】的额头，温柔地解开了你们之间的契约。\n"
                f"它依依不舍地绕着你们盘旋了三圈，发出一声空灵的龙吟，化作一阵清润的水汽飞向远方。在它消失的地方，留下了满地的宝藏。\n"
                f"年年静静地看着它离开的方向，眼神温柔却带着一丝感伤，她轻轻拽了拽你的衣角：“再见啦，小家伙...外面的世界很大，你要好好的哦...还有，谢谢你的礼物。”\n\n"
                f"（你温柔地放生了龙，获得了它的真挚馈赠：\n{reward_lore_text}）\n"
                f"【提示：你温柔善良的抉择深深打动了年年，好感度提升 100 点！当前好感度：{new_favor}】"
            )

        await matcher.finish(response)
