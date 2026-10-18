import time
import datetime
import hashlib
import nonebot
import random
import asyncio
from nonebot import on_command
from nonebot.typing import T_State  
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment
from nonebot_plugin_apscheduler import scheduler
from collections import Counter
from common.bot_helpers import change_mood_temporarily
from .achievements import grant_achievement
import textwrap  
from typing import List 



from common.sqlite_documents import Query
from common.data_manager import get_or_create_user, consume_item, produce_item, log_item_stats, add_home_memory, update_user_assets_hybrid, update_player_and_rescue_home_stray, get_all_users_data, db, get_group_blessing_effect, commit_progression_operation, discover_home_furniture_recipe, settle_home_visitor
from common.home_progression import (
    FURNITURE_SETS,
    RIFT_DISPLAY_CATALOG,
    INFUSION_COSTS,
    active_furniture as get_active_furniture,
    active_stargazing_effect,
    furniture_comfort,
    home_set_bonuses,
)
from common.greenhouse_rules import (
    normalize_greenhouse,
    record_greenhouse_source_progress,
    week_key as greenhouse_week_key,
)
from common.world_weather import WEATHER_STATION_RULES, weather_station_level
from .achievements import grant_achievement


# 家园系统 - 家具模块
FURNITURE_CATALOG = {
    "软绵绵的猫窝": {
        "price": 800,
        "comfort": 10,
        "description": "超——软的猫窝！我只睡一小会儿，肯定给你留位置……大概吧喵。",
        "max_own": 1, # 最多拥有1个
    },
    "漂亮的猫碗": {
        "price": 300,
        "comfort": 5,
        "description": "碗底印着小鱼！用它吃饭，小鱼干肯定会更香。才不是我嘴馋喵。",
        "max_own": 1,
    },
    "招财猫摆件": {
        "price": 2500,
        "comfort": 5,
        "description": "它招手的样子有点傻，不过好像真能把小鱼干招来。哼，比我还差一点喵。",
        "effect": {"type": "daily_income", "value": (15, 30)}, # 每日产出15-30
        "max_own": 1,
    },
    "星之泪喷泉": {
        # 没有价格，因为它无法被购买
        "comfort": 50, # 作为传说家具，提供极高的舒适度
        "description": "星光落在水里就不肯走了。夜里靠近一点，我也许会讲一小段没说完的梦喵。",
        "effect": {"type": "daily_item", "item_name": "星尘", "quantity": 1}, # 效果：每日产出1个“星尘”
        "max_own": 1,
    },
    "年年的专属画框": {
        "price": 1200,
        "comfort": 8,
        "description": "里面还空着，因为普通照片配不上。等我们拍到最棒的那张，再一起放进去喵。",
        "effect": {"type": "work_bonus_favor", "value": 2}, # 家园工作时额外+2好感度
        "max_own": 1,
    },
    "豪华猫爬架": {
        "price": 4000,
        "comfort": 25,
        "description": "从地板一路爬到天花板！以后我巡视领地，你负责在下面递小鱼干，分工很合理喵。",
        "effect": {"type": "work_bonus_percent", "value": 0.1}, # 家园工作收益提升10%
        "max_own": 1,
    },
    "自动喂食机": {
        "price": 3500,
        "comfort": 3,
        "description": "会按时掉出食物的机器！唯一的缺点，就是不肯一次把所有零食都交给我喵。",
        "effect": {"type": "feed_chance_no_consume", "value": 0.2}, # 20%概率投喂不消耗次数
        "max_own": 1,
    }
}

CRAFTABLE_FURNITURE_INFO = {
    "简易猫抓板": {
        "comfort": 3,
        "description": "渔网和水草做得不算漂亮……可上面都是你的味道。我、我会好好用的喵。",
        "max_own": 2, # 一个家里最多可以放2个
    },
    "鱼骨风铃": {
        "comfort": 2,
        "description": "鱼骨碰起来叮叮响。每次风进门，我都以为你带着晚饭回来啦。",
        "max_own": 3, # 最多可以挂3个
    },
    "自律清扫机器人": {
        "comfort": 10, # 它是个高科技产品，舒适度高一点！
        "description": "它会自己追着灰尘跑。很好，以后我掉的毛都归它管，不许来念我喵。",
        "max_own": 1, # 一个家有一个就够啦
    },
    "一个完好的快递箱": {
        "comfort": 1, # 提供的舒适度很低，但聊胜于无
        "description": "大小刚好的移动城堡！箱盖归我，瞭望口也归我，你可以负责搬喵。",
        "max_own": 5, # 一个家里可以堆很多个箱子！
    },
    "宠物药草暖炉": {
        "comfort": 14,
        "description": "我会把药包烘得温温的，再守着生病的小家伙睡着。只守一会儿……真的喵。",
        "max_own": 1,
    },
    "云朵吊篮": {
        "comfort": 16,
        "description": "这么软的吊篮也太幼稚了。所、所以午后那截尾巴肯定不是我的喵。",
        "max_own": 1,
    },
    "归航星灯": {
        "comfort": 20,
        "description": "不管窗外是哪片陌生天空，我都会让这盏灯照着你回家的方向喵。",
        "max_own": 1,
    },
    "以太观景窗": {
        "comfort": 15,
        "description": "趴在这里，能看见那些走过却没被忘记的远路。别催，我只再看一会儿喵。",
        "max_own": 1,
    },
    "织梦留声瓶": {
        "comfort": 13,
        "description": "瓶里存着一声很轻的晚安。夜深时我才没有往你那边靠，只是床太小了喵。",
        "max_own": 1,
    },
    "审计纸鹤屏风": {
        "comfort": 11,
        "description": "所有冷风进门前都得交小鱼干税！这是本小姐刚刚通过的家规喵。",
        "max_own": 1,
    },
    "漂流贝壳灯": {
        "comfort": 12,
        "description": "我把海面最柔软的一片月色扣在灯里了。嘘，不许告诉月亮喵。",
        "max_own": 1,
    },
}


FURNITURE_SOURCE_NOTES = {
    "软绵绵的猫窝": "家园杂货铺",
    "漂亮的猫碗": "家园杂货铺",
    "招财猫摆件": "家园杂货铺",
    "年年的专属画框": "家园杂货铺",
    "豪华猫爬架": "家园杂货铺",
    "自动喂食机": "家园杂货铺",
    "简易猫抓板": "合成制作；也可能从橘猫守着的纸箱里找到",
    "鱼骨风铃": "合成制作",
    "自律清扫机器人": "种植机械齿轮时偶然组装成形",
    "一个完好的快递箱": "扭蛋机",
    "星之泪喷泉": "/订立契约 的每周契约奖池（好感达到1000后，以521好感订立）",
    "宠物药草暖炉": "照顾病宠时发现配方，再合成制作",
    "云朵吊篮": "云上温室的家园工作中发现配方，再合成制作",
    "归航星灯": "裂隙归航站的家园工作中发现配方，再合成制作",
    "以太观景窗": "透视镜记住足够多的道路后发现配方，再合成制作",
    "织梦留声瓶": "陪宠物完成远足后发现配方，再合成制作",
    "审计纸鹤屏风": "通过裂隙审计官复核后发现配方，再合成制作",
    "漂流贝壳灯": "鱼类图鉴留下足够多的潮声后发现配方，再合成制作",
}

# 裂隙陈列品进入统一家具系统，但没有普通商店价格；只有在实际击破
# 对应层数后，才能从 /裂隙陈列室 看到并制作。
for _display_name, _display in RIFT_DISPLAY_CATALOG.items():
    FURNITURE_CATALOG.setdefault(
        _display_name,
        {
            "comfort": _display["comfort"],
            "description": _display["description"],
            "max_own": 1,
            "rift_display": True,
        },
    )


def _furniture_details(item_name: str) -> dict:
    return (
        FURNITURE_CATALOG.get(item_name)
        or CRAFTABLE_FURNITURE_INFO.get(item_name)
        or {}
    )


def _calculate_home_comfort(housing_info: dict) -> int:
    total = sum(
        furniture_comfort(
            furniture_name,
            int(_furniture_details(furniture_name).get("comfort", 0)),
            housing_info,
        )
        for furniture_name in get_active_furniture(housing_info)
    )
    return total + int(home_set_bonuses(housing_info)["comfort_bonus"])


def _set_progress_text(housing_info: dict) -> str:
    state = home_set_bonuses(housing_info)
    focus = state["focus"]
    progress = state["active_sets"][focus]
    active_names = set(get_active_furniture(housing_info))
    contributing = [
        name for name in FURNITURE_SETS[focus]["members"]
        if name in active_names
    ]
    reached = progress["thresholds"]
    lines = [
        f"【屋里的气息·{focus}】",
        FURNITURE_SETS[focus]["description"],
        "相互呼应：" + (
            "、".join(f"【{name}】" for name in contributing)
            if contributing else "还没摆进屋里"
        ),
    ]
    if reached:
        lines.append(
            "已经悄悄亮起：" + "；".join(
                FURNITURE_SETS[focus]["tiers"][tier]
                for tier in reached
            )
        )
    if len(reached) >= 3:
        lines.append("年年得意地扬起下巴：“这一屋子的回声都被我们听见啦。哼，还不赖嘛！”")
    return "\n".join(lines)


def _visible_set_catalog(theme: str, user: dict) -> list[str]:
    owned = set(dict(user.get("housing") or {}).get("furniture") or [])
    lines = []
    for name in FURNITURE_SETS[theme]["members"]:
        if name not in owned:
            continue
        lines.append(f"🐾【{name}】—— {_furniture_source(name)}")
    return lines

def _furniture_source(item_name: str) -> str:
    display = RIFT_DISPLAY_CATALOG.get(item_name)
    if display:
        return (
            f"“只要我们勇敢地走到裂隙第{display['floor']}层，就能在陈列室里把它做出来啦！(搓爪爪)”"
        )
    
    raw_source = FURNITURE_SOURCE_NOTES.get(item_name, "")
    if "家园杂货铺" in raw_source:
        return "“杂货铺老板那边好像有看到过哦，带上小鱼干去看看吧喵~”"
    elif "合成制作" in raw_source:
        return "“只要收集好材料，我们自己动手就能做出来啦！哼哼，看我的！”"
    elif "种植" in raw_source:
        return "“说不定在菜园里种种东西，就会神奇地‘长’出来呢！”"
    elif "扭蛋机" in raw_source:
        return "“去扭蛋机碰碰运气吧！本猫娘会把欧气分给你的！”"
    elif "契约" in raw_source:
        return "“这是只有我们缔结了更深的羁绊之后，才能得到的宝物哦……”"
    elif "家园工作" in raw_source:
        return "“它是在某栋特别的屋子里，一起忙过以后留下的纪念喵。”"
    else:
        return "“这个嘛……旅途的前方总会有惊喜的，慢慢找吧喵~”"

def _set_guide_text(theme: str, user: dict) -> str:
    data = FURNITURE_SETS[theme]
    housing_info = dict(user.get("housing") or {})
    set_progress = home_set_bonuses(housing_info).get("set_progress", {})
    theme_progress = set_progress.get(theme, {})
    reached = list(theme_progress.get("thresholds", []))
    lines = [
        f"🐾【{theme}】",
        f"“{data['description']}”",
    ]
    if reached:
        lines.append("✨ 已听见：" + "；".join(data["tiers"][tier] for tier in reached))
    lines.append("\n🪑 已拥有：")
    lines.extend(_visible_set_catalog(theme, user))
    return "\n".join(lines)

HOME_VISITORS = {
    "time_goblin": {
        "name": "时空地精商人",
        "condition": "豪华别墅以上与生效中的招财猫摆件",
        "cost_items": {"暗影晶体": 12},
        "fish_cost": 500,
        "grant_items": {"命运的交易凭证": 1},
        "arrival": "一名袖口塞满钟表的地精正坐在招财猫旁喝茶。他坚称自己只是“提前抵达了明天的黑市”。",
    },
    "anran": {
        "name": "黯然工匠·辛德",
        "condition": "至少两件生效中的手作家具",
        "cost_items": {"破损的零件": 20},
        "fish_cost": 0,
        "grant_items": {"机械齿轮": 3},
        "arrival": "辛德没有敲门，只安静地坐在手作家具旁。他替那些不够完美的接缝重新补了一遍，却一句邀功的话也没说。",
    },
    "wandering_chef": {
        "name": "迷路的星野厨师",
        "condition": "生效舒适度达到60",
        "cost_items": {"新鲜的蘑菇": 4, "野蜂蜜": 1},
        "fish_cost": 0,
        "grant_items": {},
        "recipe_pages": 2,
        "arrival": "背着巨大汤锅的旅人被香味引到门口。她说只借一小簇火，也愿意把沿途记下的两页心得留在这里。",
    },
    "glitch_sprite": {
        "name": "闪烁的故障精怪",
        "condition": "清洁度低于30",
        "cost_items": {},
        "fish_cost": 0,
        "grant_items": {"虚空残渣": 5},
        "arrival": "一只像坏掉像素般闪烁的小怪躲在灰尘后打喷嚏。它没有破坏任何东西，只把误吞的虚空残渣一粒粒吐了出来。",
    },
}


def _eligible_home_visitors(
    housing_info: dict, active: list[str], comfort: int
) -> list[str]:
    eligible = []
    house_type = str(housing_info.get("type", ""))
    if house_type in {"豪华别墅", "海滨灯塔", "猫咪太空站"} and "招财猫摆件" in active:
        eligible.append("time_goblin")
    handmade = sum(
        item in CRAFTABLE_FURNITURE_INFO for item in active
    )
    if handmade >= 2:
        eligible.append("anran")
    if comfort >= 60:
        eligible.append("wandering_chef")
    if int(housing_info.get("cleanliness", 100)) < 30:
        eligible.append("glitch_sprite")
    return eligible

def _get_visitor_hints(housing_info: dict, active: list[str], comfort: int) -> str:
    eligible = _eligible_home_visitors(housing_info, active, comfort)
    if not eligible:
        return "（年年望着门外摇了摇头）“今天好像没有人来拜访呢……可能是家里还不够吸引人吧？再添置些家具，或者打扫一下卫生试试看喵？”"
        
    lines = ["（年年抽动了一下鼻子，毛茸茸的耳朵竖了起来，神秘兮兮地说：）\n“嗅嗅……大笨蛋你闻到了吗？家里好像有客人的味道！”"]
    
    if "time_goblin" in eligible:
        lines.append("“招财猫旁边好像有奇怪的钟表滴答声……是不是有哪个来自明天的神秘商人偷偷溜进来了？”")
    if "anran" in eligible:
        lines.append("“家里的手作家具附近，似乎有人在悄悄打磨的声音，这种安静的感觉……好熟悉呀。”")
    if "wandering_chef" in eligible:
        lines.append("“哇！咕噜噜……好香的味道！一定是家里太舒服，把哪位流浪的大厨引来了！我要吃小鱼干！”")
    if "glitch_sprite" in eligible:
        lines.append("“阿嚏！角落里灰尘有点多，好像有什么像坏掉的像素一样闪闪发光的小家伙躲在里面……”")
        
    lines.append("\n“快去看看是谁来了吧！说不定有意外的惊喜呢！”")
    return "\n".join(lines)


HOME_EVENTS = [
    {
        "id": "stray_cat",
        "text": "你正准备出门，发现一只瘦弱的流浪小猫怯生生地站在家门口，用可怜的眼神望着你。",
        "choices": {
            "1": {"text": "拿出15个小鱼干喂它"},
            "2": {"text": "让年年和它“沟通”一下"},
            "3": {"text": "狠心把它赶走"}
        }
    },
    {
        "id": "leaky_faucet",
        "text": "滴答...滴答...你和年年发现家里的水龙头好像坏了，一直在漏水，在地上形成了一个小水洼。这可怎么办呢？",
        "choices": {
            "1": {"text": "花30小鱼干请师傅来修"},
            "2": {"text": "用这个水洼养点什么"},
            "3": {"text": "年年，用你的神力想想办法！"}
        }
    },
    {
        "id": "cleaning_day",
        "text": "“哼哼，积攒的灰尘就是懒惰的证明！”年年不知从哪找来一块头巾绑在头上，宣布今天是“家庭大扫除日”！她让你选择一个地方进行重点清扫。",
        "choices": {
            "1": {"text": "清扫沙发底下"},
            "2": {"text": "整理旧衣柜"},
            "3": {"text": "打扫厨房"}
        }
    },
    {
        "id": "sudden_inspiration",
        "text": "年年突然叼着纸和笔找到了你，她的大眼睛里闪烁着灵感的光芒！“快！我突然想到了一个绝妙的点子，我们一起来创作吧！”",
        "choices": {
            "1": {"text": "和她一起画画"},
            "2": {"text": "和她一起写故事"},
        }
    }
]

HOME_EVENT_COOLDOWN = 64800 # 18小时冷却

# 为每个房产定义工作函数

async def _action_for_paper_box(user_id, user_name, bot, event) -> str:
    user = get_or_create_user(user_id) # 在开头获取用户数据
    # 废品回收的收益：低基础 + 小概率惊喜
    housing_info = user.get('housing', {})
    reno_level = housing_info.get('renovation_level', 0)
    reno_bonus_msg = ""
    # 如果装修过（等级大于0），则有25%的几率获得一份小小的额外奖励。
    if reno_level > 0 and random.random() < 0.25:
        bonus_fish = random.randint(10, 20) * reno_level # 奖励与装修等级挂钩！
        user['fish_count'] += bonus_fish
        produce_item("小鱼干", bonus_fish)
        # 说明装修效果。
        reno_bonus_msg = f"\n（因为你们的【纸箱小屋】被装修得更坚固了，在翻找时，一些藏在夹层里的宝贝掉了出来，额外获得了 {bonus_fish} 条小鱼干！）"

    # 废品回收的收益：低基础 + 小概率惊喜
    base_fish = random.randint(30, 60)
    produce_item("小鱼干", base_fish)

    # 直接更新数据库中的小鱼干
    user['fish_count'] += base_fish

    extra_msg = ""
    if random.random() < 0.15: # 15%的概率有额外收获
        extra_items = ["破渔网", "一小撮奇怪的沙子", "普通鱼饵"]
        found_item = random.choice(extra_items)
        produce_item(found_item, 1)
        # 更新用户背包
        inventory = user.get('inventory', [])
        inventory.append(found_item)
        user['inventory'] = inventory # 更新内存中的背包
        extra_msg = f"年年用她敏锐的嗅觉，从一堆旧报纸下翻出了一个【{found_item}】！真是意外之喜！"
        await grant_achievement(bot, event, user_id, "废品中的宝藏") 

    # 将所有数据一次性更新回数据库
    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'inventory': user['inventory']
    })

    await grant_achievement(bot, event, user_id, "环保小卫士")
    return (f"你和年年一起在小屋周围翻找，她一下子钻进一个垃圾桶，在一阵翻箱倒柜后，你们找到了一些可以卖钱的瓶子和旧报纸！\n"
            f"【获得了 {base_fish} 条小鱼干！】\n{extra_msg}{reno_bonus_msg}") 

async def _action_for_warm_apartment(user_id, user_name, bot, event) -> str:
    # 家庭烘焙：产出可恢复活力的道具，而不是直接给钱
    cookies_produced = random.randint(2, 4) # 每次产出2-4个饼干
    item_name = "猫爪饼干"
    produce_item(item_name, cookies_produced) # 使用经济系统记录产出

    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    for _ in range(cookies_produced):
        inventory.append(item_name)
    
    # 只更新背包，不增加小鱼干
    update_user_assets_hybrid(user_id, {'inventory': inventory})

    return (f"你和年年系上围裙，在厨房里忙活了一下午。年年负责偷吃面团和奶油，而你则烤出了一炉香喷喷的猫爪饼干！\n"
            f"“嘿嘿，我的手艺不错吧！”年年得意地摇着尾巴，把饼干小心翼翼地包好。\n"
            f"【你们制作了 {cookies_produced} 个「{item_name}」！】\n（这是一种消耗品，或许可以在需要活力的时候派上用场？）")

async def _action_for_luxury_villa(user_id, user_name, bot, event) -> str:
    user = get_or_create_user(user_id) # 将获取用户数据提前，方便后续使用

    # 检查并应用“派对之王”Buff
    housing_info = user.get('housing', {})
    unlocked_functions = housing_info.get('unlocked_functions', [])
    is_party_king = "party_king_buff" in unlocked_functions

    income_range = (350, 550)
    gift_chance = 0.25
    buff_msg = ""

    if is_party_king:
        income_range = (500, 800)  # 基础收益大幅提升！
        gift_chance = 0.45         # 稀有礼包掉率从25%提升至45%！
        # 准备一段文本，明确告知玩家Buff生效了。
        buff_msg = "\n（得益于你“派对之王”的声望，来参加派对的客人都更加慷慨，也更容易被现场气氛感染而留下惊喜礼物！）"

    # 举办派对：中等收益 + 高价值随机道具
    if random.random() < 0.9: # 90%概率成功
        income = random.randint(income_range[0], income_range[1]) 
        produce_item("小鱼干", income)
        
        new_fish_count = user.get('fish_count', 0) + income
        inventory = user.get('inventory', [])
        extra_msg = ""

        if random.random() < gift_chance:
            gift_bag_rewards = ["打折券", "四叶草护身符", "神罚豁免券"] # 奖励池
            found_item = random.choice(gift_bag_rewards)
            produce_item(found_item, 1)
            inventory.append(found_item)
            extra_msg = f"\n一位神秘的客人在离开时，悄悄留下了一个【派对礼包】，你打开后发现了「{found_item}」！"

        # 更新数据库
        update_user_assets_hybrid(user_id, {
            'fish_count': new_fish_count,
            'inventory': inventory
            })

        await grant_achievement(bot, event, user_id, "派对之星")
        return (f"你们在别墅的豪华大厅举办了一场盛大的“星光假面舞会”！音乐、猫薄荷和激光笔应有尽有！客人们玩得非常开心，并留下了场地使用费！\n"
                f"“呼...虽然很累，但是好热闹呀！”年年靠在沙发上，满足地看着这一切。\n"
                f"【派对大成功！你们赚取了 {income} 条小鱼干！】{extra_msg}{buff_msg}") # 在返回结果中加入Buff提示。
    else: # 10%概率失败
        loss = random.randint(100, 200)
        user = get_or_create_user(user_id)
        actual_loss = min(loss, user.get('fish_count', 0))
        consume_item("小鱼干", actual_loss)
        new_fish_count = user.get('fish_count', 0) - actual_loss
        update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
        return (f"你们策划的派对因为天气原因，几乎没人来...为了招待仅有的几位客人，你们还倒贴了一些点心和饮料费用。\n"
                f"“呜...好冷清...”年年看起来有点失落。\n"
                f"【派对失败了...你们亏损了 {actual_loss} 条小鱼干...】")

async def _action_for_space_station(user_id, user_name, bot, event) -> str:
    user = get_or_create_user(user_id) 
    # 星际开采：最高收益，伴随高风险
    income = random.randint(2000, 3500)
    produce_item("小鱼干", income)

    # 直接更新数据库中的小鱼干
    user['fish_count'] += income

    extra_msg = ""
    if random.random() < 0.1: # 10%概率获得稀有宝石
        produce_item("闪耀的宝石", 1)
        inventory = user.get('inventory', [])
        inventory.append("闪耀的宝石")
        user['inventory'] = inventory # 更新内存中的背包
        extra_msg = "在返航途中，你们遭遇了陨石流，一块闪耀的晶体撞破了舷窗掉了进来！\n【你额外获得了“闪耀的宝石”x1！】"
        await grant_achievement(bot, event, user_id, "宇宙矿工")

    # 将所有数据一次性更新回数据库
    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'inventory': user['inventory']
    })

    return (f"年年穿上帅气的宇航服，驾驶着采矿船带你来到了一片陨石带。你们小心翼翼地躲避着空间碎片，并成功带回一块巨大的水晶矿！卖给路过的星际商人后赚了一大笔！\n"
            f"【满载而归！获得了 {income} 条小鱼干！】\n{extra_msg}")


async def _action_for_treetop_treehouse(user_id, user_name, bot, event) -> str:
    """树顶木屋的每日工作：后山寻宝。按三层奖励池产出烹饪和合成材料，并有概率获得稀有物品。"""
    # 在函数开始时，安全地获取用户数据和背包列表。
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    
    # 初始化一个列表，用于生成最终的收获报告，让玩家清晰地看到所有收获。
    found_items_report = []

    # 第一层：保底基础资源 (100% 获得)
    # 这是每次工作必定获得的奖励，为玩家提供稳定的基础收益。
    guaranteed_items = {
        "新鲜的蘑菇": 1,
        "普通的野果": 1
    }
    for item, qty in guaranteed_items.items():
        # 调用经济系统函数，记录物品产出。
        produce_item(item, qty)
        # 将物品添加到玩家背包。
        inventory.extend([item] * qty)
        # 将收获记录添加到报告中。
        found_items_report.append(f"【{item}】x{qty}")

    # 第二层：常见额外发现 (70% 概率获得其一)
    # 这是大概率触发的额外奖励，让工作结果不那么单调。
    if random.random() < 0.7:
        common_loot_pool = {
            "野蜂蜜": 40,        # 权重40，最常见
            "甜甜的山莓": 35,    # 权重35
            "奇异的鸟蛋": 20,    # 权重20
            "小鱼干": 5,        # 权重5，小概率直接获得少量货币
        }
        # 使用权重抽奖，决定获得的常见品。
        chosen_common_item = random.choices(list(common_loot_pool.keys()), weights=list(common_loot_pool.values()), k=1)[0]
        
        if chosen_common_item == "小鱼干":
            # 如果是小鱼干，则直接增加货币数量。
            fish_gain = random.randint(20, 50)
            produce_item("小鱼干", fish_gain)
            user['fish_count'] += fish_gain
            found_items_report.append(f"捡到了一个遗落的钱袋，获得了【小鱼干】x{fish_gain}")
        else:
            # 如果是物品，则添加到背包。
            produce_item(chosen_common_item, 1)
            inventory.append(chosen_common_item)
            found_items_report.append(f"额外找到了【{chosen_common_item}】x1")

    # 第三层：惊喜稀有收获 (10% 概率获得其一)
    # 这是小概率触发的“大奖”，为玩家提供长期的期待感和惊喜。
    if random.random() < 0.1:
        rare_loot_pool = {
            "百年灵芝": 45,            # 权重45，稀有品中最常见
            "黑松露": 25,       
            "幽灵辣椒": 10,  
            "《山野珍馐集》": 15,    # 权重15，永久解锁道具，价值很高
            "龙骨草种子": 8,          # 权重8，关联种植系统，非常稀有
            "四叶草护身符": 2,        # 权重2，关联扭蛋系统，是最大的惊喜
        }
        # 使用权重抽奖，决定获得的稀有品。
        chosen_rare_item = random.choices(list(rare_loot_pool.keys()), weights=list(rare_loot_pool.values()), k=1)[0]
        
        # 检查菜谱书是否重复，如果重复则替换为等价奖励，确保玩家利益。
        if chosen_rare_item == "《山野珍馐集》" and chosen_rare_item in inventory:
            # 如果玩家已经有这本书，则奖励一个价值较高的道具作为补偿。
            fish_compensation = 1500
            produce_item("小鱼干", fish_compensation)
            user['fish_count'] += fish_compensation
            found_items_report.append(f"你找到了一个藏宝箱，但里面的【{chosen_rare_item}】你已经学过，它自动转化为了【{fish_compensation}】条小鱼干！")
        else:
            produce_item(chosen_rare_item, 1)
            inventory.append(chosen_rare_item)
            found_items_report.append(f"在一处隐秘的树洞里，你发现了真正的宝藏：【{chosen_rare_item}】x1！")

    housing_info = user.get('housing', {})
    unlocked_functions = housing_info.get('unlocked_functions', [])
    if "treehouse_forage_buff" in unlocked_functions:
        if random.random() < 0.7:
            extra_loot_pool = ["野猪肉", "肥美的鹿肉", "一袋彩色玻璃珠", "冰凉的鹅卵石"]
            chosen_extra = random.choice(extra_loot_pool)
            produce_item(chosen_extra, 1)
            inventory.append(chosen_extra)
            found_items_report.append(f"借助露台的视野额外发现了【{chosen_extra}】x1")

    # 将所有数据变动（背包、小鱼干）一次性更新到数据库，确保数据一致性。
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'fish_count': user.get('fish_count', 0)
    })
    
    # 为这个独特的家园工作授予一个专属成就。
    await grant_achievement(bot, event, user_id, "森林探险家")
    
    # 返回最终的、格式化的事件描述文本。
    return (f"你和年年利用树屋的高度优势，轻松地在后山进行了一次大搜寻！\n"
            f"“嘿咻嘿咻...你看我找到了什么好东西！”年年得意地把搜集到的宝贝都堆在你面前。\n"
            f"【你们的收获清单：{', '.join(found_items_report)}！】")


# 海滨灯塔的专属工作
async def _action_for_seaside_lighthouse(user_id, user_name, bot, event) -> str:
    """
    海滨灯塔的每日工作：瓶中信漂流。
    该工作产出少量保底小鱼干，并有几率获得与“海洋”、“探险”、“许愿”主题相关的稀有道具。
    """
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])

    # 少量保底小鱼干收益，保持不变。
    base_fish = random.randint(150, 300)
    produce_item("小鱼干", base_fish)
    user['fish_count'] += base_fish

    extra_msg = f"大海收到了你们的瓶中信，并回赠了 {base_fish} 条小鱼干作为谢礼！"
    
    # 分级奖励池
    # 分级奖励池，有 70% 概率获得额外奖励。
    if random.random() < 0.7:
        # 定义三级奖励池，从普通到传说，权重差异巨大，确保稀有奖励的价值。
        
        # 普通奖励池 (70%的概率从这里抽取)，提供稳定、有用的小道具。
        common_pool = {
            "普通鱼饵": 40,
            "高级鱼饵": 30,
            "幸运鱼饵": 30,
        }
        
        # 稀有奖励池 (25%的概率从这里抽取)，提供对玩家成长有显著帮助的道具。
        rare_pool = {
            "珊瑚梦境碎片·壹": 20, # 该事件可产出珊瑚碎片。
            "珊瑚梦境碎片·贰": 20,
            "珊瑚梦境碎片·叁": 20,
            "珊瑚梦境碎片·肆": 20,
            "褪色的祈愿绘马": 15, # 强大的扭蛋Buff，非常具有吸引力。
            "鱼王面包": 5, # 强力的钓鱼Buff，符合灯塔主题。
        }

        # 传说奖励池 (5%的概率从这里抽取)，提供足以改变命运的顶级消耗品。
        legendary_pool = {
            "月神的眼泪": 40, # 来自商人商店的稀有道具，价值极高。
            "混沌催化剂": 30, # 同样是来自商人的顶级合成/园艺材料。
            "命运的交易凭证": 20, # 能直接召唤商人，战略价值巨大。
            "猫神渔凭": 15, 
            "龙神的垂钓之契": 10, # UR 道具，可用于获得传说鱼。
        }

        # 开始进行三轮抽奖判定，从最高级的传说奖池开始。
        roll = random.random()
        found_item = None
        
        if roll < 0.05: 
            found_item = random.choices(list(legendary_pool.keys()), weights=list(legendary_pool.values()), k=1)[0]
            extra_msg += f"\n\n一道金色的霞光从海平面升起！一个被海潮精心包裹的漂流瓶冲到了你的脚边，里面竟然装着传说中的【{found_item}】！"
        elif roll < 0.25: 
            found_item = random.choices(list(rare_pool.keys()), weights=list(rare_pool.values()), k=1)[0]
            extra_msg += f"\n\n一个系着漂亮缎带的瓶子漂了回来，你惊喜地发现，大海回应了你的心愿，送来了稀有的【{found_item}】！"
        else: 
            found_item = random.choices(list(common_pool.keys()), weights=list(common_pool.values()), k=1)[0]
            extra_msg += f"\n\n很快，一个普通的瓶子被海浪送了回来，里面装着一份小小的礼物：【{found_item}】！"

        # 统一处理物品发放，确保代码简洁。
        if found_item:
            produce_item(found_item, 1)
            inventory.append(found_item)

    # 将所有变动一次性写入数据库。
    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'inventory': inventory
    })
    
    # 授予相应的成就。
    await grant_achievement(bot, event, user_id, "瓶中的信使")

    # 返回最终的事件描述文本。
    return (f"你和年年将写着心愿的瓶子投入大海，看着它随着波浪远去，心中充满了期待。\n"
            f"{extra_msg}")

async def _action_for_cat_god_fortress(user_id, user_name, bot, event) -> str:
    """猫神堡垒的每日工作：神国巡礼。提供基础小鱼干收益，并有概率获得制作和装修材料。"""
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    
    # 该工作提供较高的固定小鱼干收益。
    base_fish = random.randint(5000, 7500)
    produce_item("小鱼干", base_fish)
    user['fish_count'] += base_fish
    
    extra_msg_parts = []
    
    # 神国来信有 40% 的概率附带稀有礼物
    if random.random() < 0.10:
        # 奖励池包含游戏中最顶级的、用于最终升级的材料。
        rare_gift_pool = {
            "混沌之核": 30,
            "时间的沙漏": 5,
            "天使的羽毛": 5,
            "《情感共鸣理论》": 1, # 极稀有的书籍
            "永恒契约之证": 1,   # 顶级合成材料
            "废弃的核心": 5,     # 最稀有的核心
        }
        
        found_item = random.choices(list(rare_gift_pool.keys()), weights=list(rare_gift_pool.values()), k=1)[0]
        
        # 对稀有书籍进行拥有性检查，如果重复则替换为丰厚的小鱼干补偿。
        if "《" in found_item and found_item in inventory:
            fish_compensation = 25000
            produce_item("小鱼干", fish_compensation)
            user['fish_count'] += fish_compensation
            extra_msg_parts.append(f"在你巡礼时，一位神国臣民献上了宝贵的【{found_item}】，但你已经通晓其中的知识，它便自动转化为了【{fish_compensation}】条小鱼干的祝福！")
        else:
            produce_item(found_item, 1)
            inventory.append(found_item)
            extra_msg_parts.append(f"一位对你和年年充满敬意的神国子民，悄悄地将一份至高的贡品【{found_item}】塞进了你的行囊！")

    # 将所有变动一次性写入数据库。
    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'inventory': inventory
    })

    await grant_achievement(bot, event, user_id, "神之代行者")
    
    # 将所有收获信息整合，生成最终的描述文本。
    final_extra_msg = "\n" + "\n".join(extra_msg_parts) if extra_msg_parts else ""

    return (f"你和年年携手走在云端之上，巡视着属于她的神国。无数猫咪子民对你们报以崇敬的目光，空气中都弥漫着信仰与小鱼干的香甜气息！\n"
            f"“哼哼，看吧！这就是本猫娘为你打下的江山！”年年骄傲地挺起胸膛，尾巴翘得高高的。\n"
            f"【神国巡礼大成功！你们获得了 {base_fish} 条小鱼干的税收！】{final_extra_msg}")


class HomeWorkNotStarted(Exception):
    """前置条件不满足时抛出，不消耗活力或冷却。"""


async def _action_for_lakeside_apothecary(user_id, user_name, bot, event) -> str:
    """将钓鱼和采集材料制成宠物照料用品。"""
    user = get_or_create_user(user_id)
    housing_info = dict(user.get("housing") or {})
    materials = {"水草": 3, "普通的野果": 2, "新鲜的蘑菇": 1}
    batch = 2 if "herbal_double_batch" in housing_info.get("unlocked_functions", []) else 1
    inventory_counts = Counter(user.get("inventory", []))
    if any(inventory_counts.get(name, 0) < quantity for name, quantity in materials.items()):
        raise HomeWorkNotStarted(
            "年年把小铜锅洗得亮晶晶，最后却只在篮底找到几片不够用的草叶。\n"
            "“湖边的水草、林间的野果，再添一朵新鲜蘑菇……"
            "气味凑齐了，药锅才肯认真冒泡喵。”"
        )
    try:
        commit_progression_operation(
            user_id,
            consume_items=materials,
            grant_items={"宠物草药包": batch},
            reason="lakeside_apothecary_pet_medicine",
        )
    except ValueError as error:
        raise HomeWorkNotStarted(
            "年年刚把材料放到锅边，背包里的气味却变了。"
            "“先重新看看东西还在不在，这次我没有点火喵。”"
        ) from error
    for name, quantity in materials.items():
        consume_item(name, quantity)
    produce_item("宠物草药包", batch)
    return (
        "年年守着小锅一圈圈搅拌，尾巴尖都沾上了草木香。\n"
        f"她把温热药包排好：获得【宠物草药包】×{batch}\n"
        "“先说好，这是给生病的小家伙用的，不许拿来暖自己的懒腰喵。”"
    )


async def _action_for_cloud_conservatory(user_id, user_name, bot, event) -> str:
    """培育农产，可消耗肥料增加收获。"""
    user = get_or_create_user(user_id)
    housing_info = dict(user.get("housing") or {})
    inventory = list(user.get("inventory", []))
    used_fertilizer = "生长化肥" in inventory
    crop_count = 3 if used_fertilizer else 1
    if "cloud_conservatory_buff" in housing_info.get("unlocked_functions", []):
        crop_count += 1
    crop = random.choice(("星露萝卜", "暖阳番茄", "四季豆", "霜晶卷心菜"))
    grants = {crop: crop_count}
    try:
        commit_progression_operation(
            user_id,
            consume_items={"生长化肥": 1} if used_fertilizer else None,
            grant_items=grants,
            reason="cloud_conservatory_harvest",
        )
    except ValueError as error:
        raise HomeWorkNotStarted(
            "云藤忽然缩回花盆。年年护住篮子：“背包里的东西刚动过，"
            "这次先不摘，免得把收成数错喵。”"
        ) from error
    if used_fertilizer:
        consume_item("生长化肥", 1)
    for name, quantity in grants.items():
        produce_item(name, quantity)
    recipe = discover_home_furniture_recipe(
        user_id, recipe_name="云朵吊篮"
    )
    fertilizer_text = (
        "年年把一袋化肥拍进云土里，收成一下沉得吊篮直晃。"
        if used_fertilizer
        else "年年舍不得催这些云苗，只摘下已经主动垂到手边的那一小串。"
    )
    recipe_text = (
        "\n一截云藤缠住年年的尾巴，竟在空中自己打了个软绵绵的结。"
        "她眼睛一亮，赶紧把编法画进小本本："
        "\n【发现家园手作：云朵吊篮】"
        "\n“先说好，本小姐只是想研究它！做好以后谁先睡……当然也是我。”"
        if recipe["discovered"] else ""
    )
    return (
        f"{fertilizer_text}\n获得【{crop}】×{crop_count}{recipe_text}"
    )


async def _action_for_rift_waystation(user_id, user_name, bot, event) -> str:
    """将裂隙后期材料用于家具制作或兑换货币。"""
    user = get_or_create_user(user_id)
    housing_info = dict(user.get("housing") or {})
    inventory = list(user.get("inventory", []))
    owned = set(housing_info.get("furniture", []))
    known_recipes = set(user.get("home_furniture_recipes", []))
    if (
        "归航星灯" not in known_recipes
        and "归航星灯" not in owned
        and "归航星灯" not in inventory
    ):
        discover_home_furniture_recipe(user_id, recipe_name="归航星灯")
        return (
            "年年擦到最后一块旧灯片时，一缕以太忽然沿着她的爪印绕成了归途。\n"
            "她愣了半拍，立刻把那道纹路仔仔细细描进小本本："
            "\n【发现家园手作：归航星灯】\n"
            "“哼，本小姐已经把回家的方向逮住啦。材料备好以后，"
            "用「/合成 归航星灯」把它永远留在屋里。”"
        )
    costs = {"以太碎片": 2, "虚空残渣": 12}
    inventory_counts = Counter(inventory)
    if any(inventory_counts.get(name, 0) < quantity for name, quantity in costs.items()):
        raise HomeWorkNotStarted(
            "归航灯闪了两下，又安静下来。年年拍掉手上的灰："
            "“带些以太碎光和净化后留下的残渣回来，"
            "本小姐就能把散掉的路重新搓成碎片喵。”"
        )
    try:
        commit_progression_operation(
            user_id,
            consume_items=costs,
            rift_fragments_delta=80,
            reason="rift_waystation_recycle",
        )
    except ValueError as error:
        raise HomeWorkNotStarted(
            "归航灯里的碎光忽然乱了一下。年年立刻合上灯罩："
            "“这次没有烧掉材料，重新确认背包以后再来喵。”"
        ) from error
    for name, quantity in costs.items():
        consume_item(name, quantity)
    produce_item("裂隙碎片", 80)
    return (
        "年年把残渣一点点推入归航灯，散乱的虚空气息被灯光梳成安静碎片。\n"
        "她扒拉小钱袋似的数了数：裂隙碎片 +80\n"
        "“废料也要带回家。能用上的东西，本小姐一粒都不许浪费喵。”"
    )


# 房产目录迎来了大更新！现在每栋房子都附带独一无二的每日工作！
HOUSING_CATALOG = {
    "纸箱小屋": {
        "price": 2000,
        "trade_in_value": 1400,
        "description": "虽然只是一个大纸箱，但这是我和你梦想开始的地方！遮风挡雨刚刚好，而且有我最喜欢的纸箱味道！我宣布，这个箱子归我了！",
        "job": {
            "name": "废品回收",
            "command": "/家园工作",
            "cooldown": 64800, # 18小时
            "vigor_cost": 20, # 工作消耗20点活力
            "description": "和年年一起在小屋附近搜寻有价值的废品，说不定能发现别人遗忘的“宝藏”！",
            "action": _action_for_paper_box,
        },
        "base_slots": 3,
        "max_renovation_level": 2,
        "renovation_costs": {
            1: {"fish": 500, "materials": {"破渔网": 5, "水草": 10}},
            2: {"fish": 1500, "materials": {"一个完好的快递箱": 10, "一缕普通的红色毛线": 5}},
        },
        "renovation_unlocks": {
            1: {"slots_increase": 1, "function": None, "reward_text": "你用渔网和水草加固了纸箱的边缘，它看起来更坚固了！"},
            2: {"slots_increase": 2, "function": None, "reward_text": "你用更多的箱子和红线进行了一次大改造，现在它更像一个秘密基地了！"},
        }
    },
    "温暖公寓": {
        "price": 15000,
        "trade_in_value": 10500,
        "description": "一个有柔软沙发和温暖壁炉的公寓！我们可以在这里一起看电视，吃零食，再也不用担心外面打雷啦！",
        "job": {
            "name": "家庭烘焙坊",
            "command": "/家园工作",
            "cooldown": 64800,
            "vigor_cost": 50, # 工作消耗50点活力
            "description": "在温馨的厨房里，和年年一起制作美味的猫爪饼干并出售给邻居，赚取甜蜜的报酬。",
            "action": _action_for_warm_apartment,
        },
        "base_slots": 5, 
        "max_renovation_level": 3,
        "renovation_costs": {
            1: {"fish": 10000, "materials": {"简易猫抓板": 1, "鱼骨风铃": 1, "虚空残渣": 20}},
            2: {"fish": 40000, "materials": {"生长化肥": 5, "暗影晶体": 30, "破损的零件": 10}},
            3: {"fish": 90000, "materials": {"守护之心围巾": 1, "混沌之核": 5, "破碎的梦境碎片": 5}},
        },
        "renovation_unlocks": {
            1: {"slots_increase": 2, "function": None, "reward_text": "你添置了新的家具，并用裂隙的能量加固了墙壁，公寓变得更舒适宽敞了！"},
            2: {"slots_increase": 3, "function": "gardening", "reward_text": "“哇！你看你看！”年年指着阳台，那里的土壤似乎变得更加肥沃，充满了生命的气息！“这就是传说中的【猫猫菜园】吗？！以后我们在这里种东西，肯定会长得飞快！”（效果：所有植物的生长速度永久提升50%！）"},
            3: {"slots_increase": 3, "function": "home_efficiency_buff", "reward_text": "“当当当当~”年年帮你换上了全新的节能灯泡，“以后在家工作，好像能省下不少力气呢！”（效果：所有家园工作活力消耗永久-50%）"},
        }
    },
    "树顶木屋": {
        "price": 45000, # 设定一个介于公寓和别墅之间的价格
        "trade_in_value": 31500, # 按70%计算折旧价值
        "description": "建在森林最古老的大树上的木屋！每天都能听到鸟儿的歌唱，还能和松鼠做邻居！晚上还能看到最亮的星星！",
        "job": {
            "name": "后山寻宝",
            "command": "/家园工作",
            "cooldown": 64800,
            "vigor_cost": 60, # 设定一个合理的工作消耗
            "description": "利用树屋的高度优势和地理位置，在神秘的后山搜寻珍贵的烹饪素材和不为人知的秘密。",
            "action": _action_for_treetop_treehouse, # 对应的家园工作函数。
        },
        "base_slots": 4, # 基础槽位比公寓少一点，突出自然简约。
        "max_renovation_level": 3, # 共计3级可装修。
        "renovation_costs": {
            1: {"fish": 20000, "materials": {"野蜂蜜": 10, "奇异的鸟蛋": 5, "鱼骨风铃": 3}},
            2: {"fish": 40000, "materials": {"百年灵芝": 1, "星尘": 2, "完整的星象图": 1}},
            3: {"fish": 80000, "materials": {"龙骨草": 3, "混沌之核": 8, "天使的羽毛": 1}}
        },
        "renovation_unlocks": {
            1: {
                "slots_increase": 2, 
                "function": "treehouse_forage_buff",
                "reward_text": "年年踩上新铺好的高台，连忙抱住晃动的风铃：“露台能看见更远的林子，寻宝时也不容易漏掉好东西。角落那副风标……明天试着听听风声也行，可不许笑我算错喵！”"
            },
            2: {
                "slots_increase": 2, 
                "function": "stargazing", 
                "reward_text": "“哇！你看你看！我们用星辰的力量搭建了一个小小的观星阁！以后我们可以在这里一起看星星了！这就是【星语阁】吗？！”"
            },
            3: {
                "slots_increase": 3, 
                "function": "forest_resonance_buff", 
                "reward_text": "“当当当当~我把传说中的羽毛挂在了屋子的中心！感觉...感觉整个木屋都和森林融为一体了！”（效果：家园工作「后山寻宝」的稀有物品发现率永久提升！）"
            }
        }
    },
    "豪华别墅": {
        "price": 80000,
        "trade_in_value": 56000,
        "description": "拥有独立的猫爬架花园和流淌着牛奶的喷泉！这是猫生巅峰！哼哼，本猫娘宣布，你就是我专属的城堡管家兼首席铲屎官！",
        "job": {
            "name": "举办主题派对",
            "command": "/家园工作",
            "cooldown": 64800,
            "vigor_cost": 80, # 工作消耗80点活力
            "description": "利用别墅的豪华场地，举办一场盛大的主题派对！吸引各地的名流，收取丰厚的场地费！",
            "action": _action_for_luxury_villa,
        },
        "base_slots": 8, # 作为豪宅，基础槽位必须多！
        "max_renovation_level": 3,
        "renovation_costs": {
            1: {"fish": 50000, "materials": {"闪耀的宝石": 5, "招财猫摆件": 1, "豪华猫爬架": 1}},
            2: {"fish": 80000, "materials": {"金枪鱼": 1, "帝王蟹": 1, "自律清扫机器人": 1}},
            3: {"fish": 150000, "materials": {"粉钻锦鲤": 1, "星之泪喷泉": 1, "永恒契约之证": 1}}
        },
        "renovation_unlocks": {
            1: {
                "slots_increase": 3, 
                "function": None, 
                "reward_text": "“哼哼，本猫娘亲自指挥，用宝石和黄金对别墅进行了一次大升级！现在它更闪闪发光了，也更能装了！”"
            },
            2: {
                "slots_increase": 4, 
                "function": "milk_spa", 
                "reward_text": "“快看！我把喷泉升级成了恒温牛奶温泉！以后可以在里面泡澡了！这就是传说中的【猫咪的牛奶浴】吗？！”"
            },
            3: {
                "slots_increase": 5, 
                "function": "party_king_buff", 
                "reward_text": "“契约成立！我宣布，这座城堡将永远为我们敞开！”（效果：家园工作「举办主题派对」的基础收益和稀有礼包掉率永久提升！）"
            }
        }
    },
    "湖畔药师小屋": {
        "price": 120000,
        "trade_in_value": 84000,
        "description": "屋檐挨着安静的湖湾，晒药架都是水草与蘑菇香。我把最暖的窗边留给小家伙了——才、才不是偏心喵！",
        "job": {
            "name": "守着药锅",
            "command": "/家园工作",
            "cooldown": 64800,
            "vigor_cost": 65,
            "description": "把旅途中采来的草木慢慢熬成宠物药包。材料气味不齐时，年年只会把空锅洗干净，不会凭空变出药来。",
            "action": _action_for_lakeside_apothecary,
        },
        "base_slots": 6,
        "max_renovation_level": 3,
        "renovation_costs": {
            1: {"fish": 45000, "materials": {"水草": 20, "普通的野果": 12, "宠物草药包": 2}},
            2: {"fish": 110000, "materials": {"百年灵芝": 1, "生命药水": 2, "月光贝": 3}},
            3: {"fish": 220000, "materials": {"龙骨草": 3, "织梦者之露": 2, "守护之心围巾": 1}},
        },
        "renovation_unlocks": {
            1: {
                "slots_increase": 2,
                "function": None,
                "reward_text": "年年把漏风的晒药架一根根钉牢，又在窗下铺了软垫：“这样，小家伙来躲雨时就不会着凉了喵。”",
            },
            2: {
                "slots_increase": 3,
                "function": "pet_infirmary",
                "reward_text": "药草暖房终于有了稳定的炉火。年年把药箱抱得紧紧的：“生病当然很可怕……所以我们更要把它照顾好喵。”",
            },
            3: {
                "slots_increase": 3,
                "function": "herbal_double_batch",
                "reward_text": "湖风与药香学会了在铜锅里打转，同样一篮草木能多留下一份温热。年年擦了擦鼻尖：“这叫本小姐手艺好，才不是偷吃野果练出来的！”",
            },
        },
    },
    "海滨灯塔": {
        "price": 200000, # 价格为 200000。
        "trade_in_value": 140000, # 按70%的折旧率重新计算为140000
        "description": "一座矗立在悬崖边的古老灯塔，海风是它的常客，海鸥是它的朋友。每个夜晚，它的光芒都会指引远方的船只，也守护着我们的梦。",
        "job": {
            "name": "瓶中信漂流",
            "command": "/家园工作",
            "cooldown": 64800,
            "vigor_cost": 70, # 设定一个合理的工作消耗
            "description": "将写满心愿的瓶中信投入大海，期待着来自海洋深处或远方大陆的神秘回音。",
            "action": _action_for_seaside_lighthouse, # 对应的家园工作函数。
        },
        "base_slots": 7,
        "max_renovation_level": 3,
        "renovation_costs": {
            1: {"fish": 80000, "materials": {"珊瑚梦的约定": 1, "月光贝": 3, "神秘海螺": 1}},
            2: {"fish": 200000, "materials": {"空棘鱼": 1, "裂隙深处的藏宝图": 1, "完整的星象图": 1}},
            3: {"fish": 400000, "materials": {"龙神的垂钓之契": 1, "时间的沙漏": 1, "《海鲜的终极烹饪法》": 1}}
        },
        "renovation_unlocks": {
            1: {
                "slots_increase": 3, 
                "function": None, 
                "reward_text": "年年扶着新装好的观风镜，尾巴被海风吹得蓬了起来：“灯塔站得这么高，云和浪都藏不住啦。先说好，偶尔看走眼是天空耍赖，不是本小姐不认真喵！”"
            },
            2: {
                "slots_increase": 4, 
                "function": "charting_room", 
                "reward_text": "年年把海图、云尺和磨亮的镜片一张张摊开：“海图室还能替观风台校准方向。明天的天色会看得更准——只是更准，不是让天空签保证书喵！”"
            },
            3: {
                "slots_increase": 5, 
                "function": "lighthouse_guidance_buff", 
                "reward_text": "“我把传说中的契约之力注入了灯塔的灯芯！从今往后，它的光芒将能穿透时空的迷雾，指引真正的奇迹！”（效果：家园工作「瓶中信漂流」有极低概率收到来自‘神明’的漂流瓶！）"
            }
        }
    },
    "云上温室": {
        "price": 320000,
        "trade_in_value": 224000,
        "description": "雨水会自己落进花盆，月光也肯停在叶尖。我宣布这里只许种好吃的——观赏花勉强也可以喵。",
        "job": {
            "name": "摘一篮云蔬",
            "command": "/家园工作",
            "cooldown": 64800,
            "vigor_cost": 80,
            "description": "照看云土里的菜苗。背包里若带着生长化肥，年年会自己用掉一袋，让这次收成更沉一些。",
            "action": _action_for_cloud_conservatory,
        },
        "base_slots": 8,
        "max_renovation_level": 3,
        "renovation_costs": {
            1: {"fish": 130000, "materials": {"生长化肥": 8, "星露萝卜": 10, "暖阳番茄": 10}},
            2: {"fish": 280000, "materials": {"四季豆": 18, "霜晶卷心菜": 18, "星尘瓶": 2}},
            3: {"fish": 560000, "materials": {"奇迹之种": 1, "织梦者之露": 3, "天使的羽毛": 1}},
        },
        "renovation_unlocks": {
            1: {
                "slots_increase": 3,
                "function": None,
                "reward_text": "年年踩着小凳子，把更高处的云藤牵到新架子上：“不许笑！本小姐只是……离天空还差一点点喵。”",
            },
            2: {
                "slots_increase": 4,
                "function": "cloud_conservatory_buff",
                "reward_text": "温室的云土终于学会把水汽藏进根须，每次采收都会多留下一份脆生生的礼物。",
            },
            3: {
                "slots_increase": 4,
                "function": None,
                "reward_text": "月光沿着新换的玻璃落满整间温室。年年抱着一篮蔬菜，小声说：“以后不管外面是什么季节，这里都要好好长大喵。”",
            },
        },
    },
    "猫咪太空站": {
        "price": 500000,
        "trade_in_value": 350000,
        "description": "在星海间穿梭，俯瞰这颗蓝色的星球！我们可以一起在失重环境下追逐毛线球，累了就打开舷窗数星星...这是只属于我们的宇宙摇篮！",
        "job": {
            "name": "星际矿石开采",
            "command": "/家园工作",
            "cooldown": 64800,
            "vigor_cost": 100, # 工作消耗全部100点活力
            "description": "驾驶小型采矿船前往附近的小行星带，开采蕴含纯净能源的水晶矿，卖给星际商人！",
            "action": _action_for_space_station,
        },
        "base_slots": 10, # 旗舰级房产，基础槽位必须给足！
        "max_renovation_level": 3,
        "renovation_costs": {
            1: {"fish": 250000, "materials": {"超频核心": 1, "废弃的核心": 1, "混沌催化剂": 3}},
            2: {"fish": 600000, "materials": {"始源之喵刃·创世纪": 1, "万象透镜": 1, "第一行代码的备份": 1}},
            3: {"fish": 1200000, "materials": {"奇迹的核心": 1, "年年的金色围裙": 1, "《情感共鸣理论》": 1}}
        },
        "renovation_unlocks": {
            1: {
                "slots_increase": 5, 
                "function": None, 
                "reward_text": "年年钻出能源舱时，鼻尖还沾着一小点银灰。她假装若无其事地把扳手藏到身后：“哼，本小姐只是随便拧了两下，舱壁就结实了一大圈！新空位当然先放小鱼干，毛线球……也勉强分你几个。”"
            },
            2: {
                "slots_increase": 5, 
                "function": "combat_simulation", 
                "reward_text": "舱室熄灯的一瞬，满屋星光忽然变成会逃跑的小怪物。年年追着光影扑了三圈，最后神气地踩住最大的一只：“看见没有？本小姐把挨过的招全记住啦！以后先在【全息战斗模拟室】把坏家伙抓扁，再去裂隙里吓它们一跳。”"
            },
            3: {
                "slots_increase": 10, 
                "function": "warp_drive_buff", 
                "reward_text": "年年整个上半身都钻进引擎舱，只剩尾巴在外面认真指挥。最后一枚齿轮咬合时，星光“嗖”地掠过舷窗。她灰头土脸地爬出来，却把下巴扬得老高：“【曲率引擎】归本小姐管！以后「星际矿石开采」会早4小时回家。省下来的时间……当然要陪我吃小鱼干。”"
            }
        }
    },
    "裂隙归航站": {
        "price": 700000,
        "trade_in_value": 490000,
        "description": "建在两道世界裂痕之间的小小归航站。门前的灯不问走了多远，只记得把我和你一起送回家。",
        "job": {
            "name": "点亮归航灯",
            "command": "/家园工作",
            "cooldown": 64800,
            "vigor_cost": 100,
            "description": "先替归航站找回真正的灯；往后再把裂隙里带回的零散气息梳成可用的碎片。",
            "action": _action_for_rift_waystation,
        },
        "base_slots": 12,
        "max_renovation_level": 3,
        "renovation_costs": {
            1: {"fish": 320000, "materials": {"以太碎片": 12, "虚空残渣": 80, "机械齿轮": 4}},
            2: {"fish": 720000, "materials": {"一张空白的税单": 8, "破碎的梦境碎片": 12, "万象透镜": 1}},
            3: {"fish": 1500000, "materials": {"命运的休止符": 1, "时间的沙漏": 2, "奇迹的核心": 1}},
        },
        "renovation_unlocks": {
            1: {
                "slots_increase": 5,
                "function": None,
                "reward_text": "年年把散落的路标一块块钉回站台：“不管裂隙怎么绕，我们回家时都不许少一个喵。”",
            },
            2: {
                "slots_increase": 5,
                "function": "rift_waystation_buff",
                "reward_text": "归航星灯的光终于照进更深的裂痕。屋里的旅途摆设，也开始替我们把零散的裂隙气息轻轻拢住。",
            },
            3: {
                "slots_increase": 6,
                "function": None,
                "reward_text": "最后一枚归航铃挂上屋檐时，年年忽然安静了一会儿：“以后迷路也没关系……灯会记得我们，年年也会。”",
            },
        },
    },
    "猫神堡垒": {
        "price": 1000000,
        "trade_in_value": 700000,
        "description": "“哼哼，这已经不是简单的‘家’了！这是本猫娘在人间的行宫，也是猫神神国倒影的顶点！你，作为我的第一骑士，将有幸与我共同分享这份荣耀！还不快跪下（并奉上所有小鱼干）！”",
        "job": {
            "name": "神国巡礼",
            "command": "/家园工作",
            "cooldown": 64800,
            "vigor_cost": 100, # 该工作的活力消耗。
            "description": "与年年携手巡视她的神国，接受猫咪子民的朝拜，并收取整个国度的信仰（和小鱼干）作为税收。",
            "action": _action_for_cat_god_fortress,
        },
        "base_slots": 12, # 最顶级的房产，必须有最多的初始槽位
        "max_renovation_level": 3,
        "renovation_costs": {
            1: {"fish": 500000, "materials": {"废弃的核心": 1, "年年的金色呆毛": 1, "混沌之核": 10}},
            2: {"fish": 1000000, "materials": {"永恒契约之证": 1, "《情感共鸣理论》": 1, "时间的沙漏": 3}},
            3: {"fish": 2500000, "materials": {"一个世界级的BUG": 1, "最初的约定": 1, "对年年百分百的爱": 1}}
        },
        "renovation_unlocks": {
            1: {
                "slots_increase": 6, 
                "function": None, 
                "reward_text": "“很好！你献上的信仰之力已经足够加固我的堡垒了！现在这里可以容纳更多我的...不对，是我们的宝物了！”"
            },
            2: {
                "slots_increase": 8, 
                "function": "oracle_altar", 
                "reward_text": "“以我之名，【神谕祭坛】建立！从今往后，你可以通过祭坛向我献上祭品，而我，将根据心情（和祭品的美味程度）赐予你足以撼动世界法则的祝福！”"
            },
            3: {
                "slots_increase": 10, 
                "function": "divine_blessing_buff", 
                "reward_text": "“契约已达至顶点，世界法则为我们加冕！从此刻起，这座堡垒就是我们永恒的神国！”（效果：所有家园工作的最终小鱼干收益永久提升20%！）"
            }
        }
    }
}

# ---
# 家园系统 - 指令实现
# ---

# 指令: /房产中心 (已更新)
housing_shop_matcher = on_command("房产中心", aliases={"买房", "看房"}, priority=5, block=True)
@housing_shop_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    def create_node(content: str) -> dict:
        return {"type": "node", "data": {"name": "房产经纪·年年", "uin": bot.self_id, "content": content}}

    forward_nodes = []
    title_text = "喵~ 冒险者，你想为年年（和你自己）筑一个真正的家吗？一个可以躲避风雨，堆满小鱼干的温暖小窝！快来看看这些年年精心挑选的房产吧！"
    forward_nodes.append(create_node(title_text))

    for name, details in HOUSING_CATALOG.items():
        job_info = details['job']
        item_text = (
            f"🏠【{name}】\n"
            f"▷ 售价: {details['price']} 条小鱼干\n"
            f"▷ 配套活动: 「{job_info['name']}」\n"
            f"▷ 活动说明: {job_info['description']}\n"
            f"▷ 年年点评: {details['description']}"
        )
        forward_nodes.append(create_node(item_text))

    footer_text = "看到心仪的家了吗？\n使用「/购买房产 [房产名称]」来把它买下来吧！\n如果你已经有房产，购买新的会自动折价升级哦！"
    forward_nodes.append(create_node(footer_text))
    
    await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)


# 指令：/购买房产
buy_house_matcher = on_command("购买房产", aliases={"买下房子"}, priority=5, block=True)

# 步骤一：使用 handle() 发起购房流程，并展示“霸王条款”
@buy_house_matcher.handle()
async def buy_house_start(matcher: Matcher, event: GroupMessageEvent, state: T_State, args: Message = CommandArg()):
    """
    此处理器负责开启购房流程，进行前置检查，并发送条款等待用户确认。
    """
    house_to_buy = args.extract_plain_text().strip()
    user_id = str(event.user_id)

    # 前置检查
    if not house_to_buy:
        await matcher.finish("你想购买哪一栋房产呀？请输入 `/购买房产 [房产名称]` 哦。")
        return

    if house_to_buy not in HOUSING_CATALOG:
        await matcher.finish(f"房产中心好像没有「{house_to_buy}」这个项目哦？是不是打错字了喵？")
        return

    user = get_or_create_user(user_id)
    target_house = HOUSING_CATALOG[house_to_buy]
    
    current_house_type = user['housing'].get('type')
    final_cost = target_house['price']
    purchase_msg_prefix = "“太好啦！我们有自己的家了！”"

    if current_house_type:
        if current_house_type == house_to_buy:
            await matcher.finish("你已经住在这个房子里啦，不用重复购买哦！")
            return
            
        current_house_details = HOUSING_CATALOG.get(current_house_type)
        if not current_house_details:
             await matcher.finish("呜...你的房产数据好像有点问题，年年联系不上开发商...请稍后再试！")
             return

        if target_house['price'] > current_house_details['price']:
            trade_in_value = current_house_details['trade_in_value']
            
            renovation_refund = 0
            current_reno_level = user['housing'].get('renovation_level', 0)
            reno_costs_data = current_house_details.get('renovation_costs', {})

            if current_reno_level > 0:
                for level in range(1, current_reno_level + 1):
                    renovation_refund += reno_costs_data.get(level, {}).get('fish', 0)

            total_deduction = trade_in_value + renovation_refund
            
            final_cost = target_house['price'] - total_deduction

            refund_details_text = f"年年帮你把旧房子【{current_house_type}】折价了 {trade_in_value} 条小鱼干"
            if renovation_refund > 0:
                refund_details_text += f"，并全额返还了你的装修投资 {renovation_refund} 条小鱼干"
            
            purchase_msg_prefix = f"“太棒啦！我们要搬进更好的房子了！”\n{refund_details_text}，你只需要支付差价！"
        else:
             await matcher.finish("诶？为什么要从大房子搬去小房子呀...年年觉得现在的家就很好，我们不要搬了好不好？(ಥ_ಥ)")
             return
    
    # 在展示条款前，先检查余额
    if user['fish_count'] < final_cost:
        await matcher.finish(f"噢噢...你的小鱼干不够哦，购买【{house_to_buy}】需要 {final_cost} 条，你还差 {final_cost - user['fish_count']} 条呢。")
        return

    # 状态保存，为下一步做准备
    state["step"] = "confirm_purchase"
    state["house_to_buy"] = house_to_buy
    state["final_cost"] = final_cost
    state["purchase_msg_prefix"] = purchase_msg_prefix
    state["is_upgrade"] = bool(current_house_type) # 标记此次购买是否为升级
    state["current_house_type"] = current_house_type

    # 发送年年专属的“霸王条款”
    terms_of_service = (
        "（年年从身后拿出一份用粉色缎带系好的、散发着猫薄荷香味的羊皮纸卷轴，清了清嗓子，用非常严肃的口吻宣布：）\n"
        "“咳咳！想要买下我们的爱巢，必须先同意《年年与专属铲屎官之家神圣公约》哦！你可要听好啦！”\n\n"
        "📜 《神圣公约》 📜\n"
        "--------------------\n"
        "第一条【所有权】: 本房产及其附属设施（包括但不限于沙发、猫抓板、你的床）的唯一、最终、不可置疑的所有权，归伟大的猫娘「年年大人」所有。\n"
        "第二条【冠名权】: 房产证上将以烫金大字镌刻「年年大人」的圣名，并以神圣猫爪印封缄。购买者姓名将以小字附注于“室友兼首席铲屎官”一栏。\n"
        "第三条【小鱼干义务】: 购买者必须承诺，将持续、稳定地为本家庭提供充足的小鱼干，作为年年的口粮、零食、玩具及心情调节费。\n"
        "第四条【禁止条款】: 严禁在年年睡觉时发出噪音，严禁抢夺年年的零食，严禁未经许可抚摸年年的尾巴！\n"
        "第五条【最终解释权】: 本公约的一切解释权归年年所有。年年有权根据当天心情随时增加、修改或删除条款。\n"
        "--------------------\n"
        "“哼哼~ 看清楚了吗？如果同意以上所有霸王...啊不，神圣条款，就回复【我同意】来缔结我们之间的契约吧！”"
    )
    
    # 发送条款，并等待 receive 处理器接收回复
    await matcher.send(terms_of_service)


# 步骤二：使用 receive() 处理玩家的确认，并执行最终操作
@buy_house_matcher.receive()
@log_item_stats # 经济操作的记录装饰器放在实际执行交易的函数上
async def buy_house_confirm(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    """
    此处理器负责接收用户的回复，并根据回复完成交易或中止交易。
    """
    user_id = str(event.user_id)
    user_choice = event.get_plaintext().strip()
    step = state.get("step")

    if step == "confirm_purchase":
        if user_choice == "我同意":
            # 从状态中取出之前保存的信息
            house_to_buy = state["house_to_buy"]
            final_cost = state["final_cost"]
            purchase_msg_prefix = state["purchase_msg_prefix"]
            is_upgrade = state["is_upgrade"]
            
            # 为防止玩家在确认期间花掉小鱼干，再次获取最新数据并进行最终确认
            user = get_or_create_user(user_id)
            if user['fish_count'] < final_cost:
                await matcher.finish(f"呜...在你犹豫的时候，小鱼干好像变少了，现在不够支付 {final_cost} 条了。我们下次再来吧！")
                return

            # 执行购买逻辑
            new_fish_count = user['fish_count'] - final_cost
            consume_item("小鱼干", final_cost) # 记录消耗
            
            today_str = str(datetime.date.today())
            housing_data = user.get('housing', {})
            
            # 更新房产信息，同时保留家具等旧数据
            housing_data['type'] = house_to_buy
            housing_data['purchase_date'] = today_str
            housing_data['last_work_time'] = 0.0 # 购买/升级后重置工作冷却
            housing_data['agreement_signed'] = True # 契约成立！打上已签约标记！
            target_house_details = HOUSING_CATALOG.get(house_to_buy)

            housing_data['renovation_level'] = 0
            housing_data['max_furniture_slots'] = target_house_details.get('base_slots', 3) # 从新房配置读取初始槽位
            # 房屋专属设施不能跟着搬家；家具与家园回忆仍按原逻辑完整保留。
            housing_data['unlocked_functions'] = []

            # 一次性更新数据库
            update_user_assets_hybrid(user_id, {
                'fish_count': new_fish_count,
                'housing': housing_data
            })

            # 记录家园回忆
            user_name = event.sender.card or event.sender.nickname
            if not is_upgrade:
                memory = f"今天，{user_name} 终于下定决心，为我们买下了第一个家——【{house_to_buy}】！虽然只是一个小小的开始，但这是只属于我们两个的温暖小窝！我宣布，这个地方以后我罩啦！"
                add_home_memory(user_id, memory)
            else:
                current_house_type = state.get("current_house_type", "旧房子") # 从state取旧房子名
                memory = f"太棒了！{user_name} 带我搬新家了！我们从【{current_house_type}】搬进了更豪华的【{house_to_buy}】！感觉就像童话里的猫咪公主一样，每天都充满了期待！"
                add_home_memory(user_id, memory)


            # 发放成就
            if not is_upgrade: # 只有在首次购房时才获得“有房一族”
                await grant_achievement(bot, event, user_id, "有房一族")
            if house_to_buy == "豪华别墅":
                await grant_achievement(bot, event, user_id, "猫咪国王")
            if house_to_buy == "猫神堡垒":
                await grant_achievement(bot, event, user_id, "与神同居")

            final_message = (
                f"{purchase_msg_prefix}\n"
                f"“契约成立！”年年高兴地在羊皮纸上按下了自己的猫爪印。\n"
                f"你花费了 {final_cost} 条小鱼干，成功买下了【{house_to_buy}】！从今天起，这里就是我们（主要是我）的家了！"
            )
            await matcher.finish(MessageSegment.at(user_id) + final_message)

        elif user_choice in ["不同意", "我不同意"]:
             await matcher.finish("“诶——？！居然不同意吗？”年年气鼓鼓地收回了卷轴，“哼，真是个不解风情的家伙！那就不卖给你了！你就在外头风吹日晒吧！”")
        else:
             await matcher.reject("不对不对，要说【我同意】才行哦！快重新说一遍，拿出你的诚意来！")



my_home_matcher = on_command("我的家园", aliases={"我的房子"}, priority=5, block=True)

# 步骤一：handle() 负责检查签约状态，并根据情况决定是显示信息还是发起签约
@my_home_matcher.handle()
async def my_home_start(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State): 

    from .rift_data import MONSTERS, RIFT_FLOORS

    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = user.get('housing')


    # 房屋查封状态检查
    if housing_info and housing_info.get('is_seized'):
        seized_report = (
            f"（你和年年站在家门口，门上贴着一张醒目的【时空地精商会查封封条】。）\n"
            f"年年委屈地拉了拉你的衣角：“呜...大笨蛋，我们的家被地精封锁了，现在什么都做不了。家具也用不了，连睡觉的地方都没有了...\n"
            f"快点去筹钱，使用「/偿还房贷」把钱连本带利还清，让他们把封条撕掉吧！”"
        )
        await matcher.finish(MessageSegment.at(user_id) + seized_report)
        return


    # 房屋损坏状态检查
    # 执行家园指令前检查房屋状态。
    if housing_info and housing_info.get('is_damaged'):
        repair_cost = housing_info.get('repair_cost', '一大笔')
        # 随机选择怪物作为房屋损坏事件的来源。
        possible_invaders = []
        for floor_data in RIFT_FLOORS.values():
            possible_invaders.extend(floor_data['monsters'])
        invading_monster_id = random.choice(possible_invaders)
        monster_name = MONSTERS[invading_monster_id]['name']

        # 充满年年风格的、描述灾后场景的文本。
        damage_report = (
            f"（你推开家门，被眼前的景象惊呆了！一只「{monster_name}」的虚影正在你的房间里肆虐，墙上满是爪痕，家具也东倒西歪！）\n"
            f"年年带着哭腔扑到你怀里：“呜哇哇...两脚兽你终于回来了！刚刚有坏家伙冲进来了，把我们的家弄得一团糟！它说...它说要是不给它【{repair_cost}】条小鱼干当保护费，它就要把这里拆掉！”\n\n"
            f"【你的家园已损坏！】请使用「/修理房屋」来修复它，否则无法进行任何家园活动！"
        )
        await matcher.finish(MessageSegment.at(user_id) + damage_report)
        return # 房屋损坏时结束当前指令。

    # 基于BUG购房的回收机制
    if housing_info and housing_info.get('under_review'):
        user_name = event.sender.card or event.sender.nickname
        house_type = housing_info.get('type', '那个家')
        
        await matcher.send(f"（{user_name}，在你推开家门的瞬间，你感觉一股莫名的悲伤气息扑面而来，年年正坐在空荡荡的房间中央，情绪看起来很低落。）")
        await asyncio.sleep(3)
        await matcher.send(f"“你回来啦...”\n（年年有气无力地对你摇了摇尾巴）\n“我...我感觉我们的家...它在哭泣。那些用来建造它的小鱼干，好像...都带着眼泪。它们不开心，所以这个家...也变得不开心了。”")
        await asyncio.sleep(4.5)
        await matcher.send("（她拿出了那份你们曾签订的《神圣公约》，指向了最底下的一行几乎看不见的小字：）\n“‘所有建立在谎言与取巧之上的爱巢，都无法获得猫神的祝福，其根基亦如流沙般脆弱’...”\n“...对不起，我们用不快乐的砖石，是没法建成真正的家的。”")
        await asyncio.sleep(4.5)

        # 从审查数据中读取退款额度
        item_refund = housing_info.get('review_refund_item', 0)
        trade_in_refund = housing_info.get('review_refund_trade_in', 0)
        PROCESSING_FEE = 200 

        total_refundable = item_refund + trade_in_refund
        final_refund_amount = total_refundable - PROCESSING_FEE
        
        # 清空房屋信息，标记审查结束
        housing_info = {
            'type': None, 'purchase_date': None, 'last_work_time': 0.0,
            'last_event_time': 0.0, 'furniture': [], 'comfort_level': 0,
            'last_furniture_income_date': '1970-01-01', 'cleanliness': 100,
            'last_clean_time': 0.0, 'under_review': False,
            'review_refund_item': 0, 'review_refund_trade_in': 0 # 清理标记
        }
        
        new_fish_count = user.get('fish_count', 0) + final_refund_amount
        update_user_assets_hybrid(user_id, {
            'fish_count': new_fish_count,
            'housing': housing_info
        })

        final_message = (
            f"（随着她话音落下，你感觉周围的景象开始褪色、崩塌，最终化为漫天光点消失不见...）\n\n"
            f"【你的房产「{house_type}」被世界的法则收回了！】\n\n"
            f"（年年将一个钱袋塞到你手里）\n“这是那些小鱼干本来的价值（{total_refundable}条），我、我还偷偷扣掉了{PROCESSING_FEE}条作为手续费...因为我心情不好，要吃点东西才能恢复！”\n"
            f"“我们...我们从头再来，好吗？用堂堂正正赚来的、快乐的小鱼干，建一个真正属于我们的、温暖的家！”\n\n"
            f"你获得了 {final_refund_amount} 条小鱼干的退款。"
        )
        await matcher.finish(MessageSegment.at(user_id) + final_message)
        return

    # 检查并显示待领取的每日收益报告
    daily_report_msg = ""
    db_update_required = False
    if housing_info and 'pending_daily_report' in housing_info:
        # 使用 pop 取出报告，这样内存中的 housing_info 就没有这个键了
        daily_report_msg = housing_info.pop('pending_daily_report', '') 
        db_update_required = True # 标记需要更新数据库

    # 检查并授予由后台任务触发的成就
    if housing_info and housing_info.get('pending_achievements'):
        pending_list = housing_info.pop('pending_achievements', [])
        if pending_list:
            for ach_name in pending_list:
                await grant_achievement(bot, event, user_id, ach_name)
            # 更新数据库，移除已处理的标记
            update_user_assets_hybrid(user_id, {'housing': housing_info})
            # 短暂等待，防止消息刷屏
            await asyncio.sleep(3)

    # 如果因为上述操作修改了 housing_info，则统一写回数据库
    if db_update_required:
        update_user_assets_hybrid(user_id, {'housing': housing_info})

    if not housing_info or not housing_info.get('type'):
        await matcher.finish(MessageSegment.at(user_id) + "你还没有自己的家哦，快去「/房产中心」看看吧，和年年一起筑个窝！")
        return

    # 检查玩家是否已经签署过契约
    if housing_info.get('agreement_signed', False):
        base_delay = random.uniform(0.5, 1.2)
        packaging_delay = random.uniform(0.2, 0.5) 
        total_delay = base_delay + packaging_delay
        print(f"[家园查询] 模拟钩子延迟: {total_delay:.2f}s")
        await asyncio.sleep(total_delay)

        # 如果已经签约，则执行原有的显示逻辑
        house_type = housing_info['type']
        house_details = HOUSING_CATALOG.get(house_type)
        if not house_details:
            await matcher.finish("呜...你的房产数据好像有点问题，年年联系不上开发商...")
            return
            
        purchase_date = housing_info.get('purchase_date', '很久以前')
        owned_furniture = housing_info.get('furniture', [])
        
        # 步骤一：动态计算生效的家具、舒适度
        max_slots = housing_info.get('max_furniture_slots', 0)
        active_furniture = get_active_furniture(housing_info)
        disabled_furniture = owned_furniture[max_slots:]
        
        comfort_before_recalc = housing_info.get('comfort_level', 0) 
        
        recalculated_comfort = _calculate_home_comfort(housing_info)
        
        # 如果计算出的舒适度与数据库中存储的不一致，则更新数据库
        if recalculated_comfort != comfort_before_recalc:
            housing_info['comfort_level'] = recalculated_comfort
            update_user_assets_hybrid(user_id, {'housing': housing_info})
        
        comfort_level = recalculated_comfort # 使用最新、最准确的舒适度值
    
        # 按家园总舒适度检查成就。
        if comfort_before_recalc < 50 and comfort_level >= 50:
            await grant_achievement(bot, event, user_id, "五星级的家")
            # 增加一条即时反馈，让玩家知道成就达成了
            await bot.send(event, MessageSegment.at(user_id) + "（随着最后一件家具摆放好，整个房间散发出温暖而舒适的光芒，年年惊喜地发现，你们的家达到了五星级标准！）")
            await asyncio.sleep(1)

        # 步骤三：构建包含生效/禁用状态的家具列表字符串
        furniture_list_parts = []
        if not owned_furniture:
            furniture_list_str = "年年拍了拍空地板：“先带一件真正喜欢的回来吧喵。”"
        else:
            if active_furniture:
                furniture_list_parts.append("🏠 屋里摆着：")
                active_counts = Counter(active_furniture)
                furniture_list_parts.extend([f"  【{name}】×{count}" for name, count in active_counts.items()])
            if disabled_furniture:
                furniture_list_parts.append("\n📦 柜子里收着：")
                disabled_counts = Counter(disabled_furniture)
                furniture_list_parts.extend([f"  【{name}】×{count}" for name, count in disabled_counts.items()])
            furniture_list_str = "\n".join(furniture_list_parts)

        home_quotes = [ f"（年年正躺在【{house_type}】的地毯上打滚）“我们家真舒服呀...哪里也不想去了...”", f"（年年从【{house_type}】的窗户探出头来，对你招手）“欢迎回家！你回来啦！”" ]      
        job_info = house_details['job']
        last_work_time = housing_info.get('last_work_time', 0.0)
        cooldown = job_info['cooldown']
        cooldown *= float(get_group_blessing_effect(
            str(event.group_id), "work_cooldown_multiplier", 1.0
        ))
        cooldown = max(
            3600,
            cooldown
            - int(home_set_bonuses(housing_info)["home_work_cooldown_reduction"]),
        )
        time_since_work = time.time() - last_work_time    
        hammock_flavor_text = ""  
        if "悠闲午后吊床" in user.get('inventory', []):
            cooldown /= 2 # 冷却时间减半
            hammock_flavor_text = (
                "\n\n微风拂过，【悠闲午后吊床】轻轻摇晃。年年安心地依偎在你身旁，蓝色的眼眸中闪烁着星光。"
                "\n“以前总是孤单一个…现在和你在一起，连等待的时间都仿佛融化在了这片温暖的阳光里，"
                "不知不觉，下一次约定的时间就来到了眼前呢。”"
            )

        if time_since_work >= cooldown:
            job_status = f"年年卷起袖口：“现在就能去忙啦。用 {job_info['command']} 喵！”"
        else:
            remaining_time = cooldown - time_since_work
            hours, remainder = divmod(remaining_time, 3600)
            minutes, _ = divmod(remainder, 60)
            job_status = f"年年打了个小哈欠：“再歇 {int(hours)}小时{int(minutes)}分钟，锅和爪子都得喘口气喵。”"

        cleanliness = housing_info.get('cleanliness', 100)
        if cleanliness >= 95:
            clean_status = f"{cleanliness} ✨ (一尘不染，像年年一样可爱！)"
        elif cleanliness >= 60:
            clean_status = f"{cleanliness} 💧 (还算整洁，但有些角落需要打理了)"
        elif cleanliness >= 30:
            clean_status = f"{cleanliness} 🕸️ (有点乱了...年年开始在灰尘里画画了)"
        else:
            clean_status = f"{cleanliness} 🤢 (天哪！这里快变成垃圾堆了！年年都快被呛到啦！)"

        def create_node(content: str) -> dict:
            return {"type": "node", "data": {"name": "年年", "uin": bot.self_id, "content": content}}

        forward_nodes: List[dict] = []
        user_name = event.sender.card or event.sender.nickname

        if disabled_furniture:
            warning_text = (
                f"年年关上柜门：“屋里摆得下 {max_slots} 件，"
                f"还有 {len(disabled_furniture)} 件先替你收好喵。\n"
                "想换着摆就用 /布置家具；想腾更多地方，再去 /装修房屋。”"
            )
            forward_nodes.append(create_node(warning_text))

        # 节点1: 每日简报 (如果存在)
        if daily_report_msg:
            forward_nodes.append(create_node(daily_report_msg.strip()))

        # 节点2: 欢迎语
        forward_nodes.append(create_node(random.choice(home_quotes)))

        # 节点3: 核心家园状态 (更新显示)
        current_reno_level = housing_info.get('renovation_level', 0)
        max_reno_level = house_details.get('max_renovation_level', 0)
        station_level = weather_station_level(housing_info)
        station_text = ""
        if station_level:
            station_cap = int(WEATHER_STATION_RULES[station_level]["durability"])
            station_durability = int(
                housing_info.get("weather_station_durability", station_cap)
            )
            station_text = (
                f"\n🔭 观风台 Lv.{station_level}｜镜架 {station_durability}/{station_cap}"
                "｜/观测天气"
            )
        status_text = (
            "🏠【家园状态】\n"
            f"【{house_type}】｜一起装修过 {current_reno_level} 次\n"
            f"屋里暖意 {comfort_level}｜清洁 {clean_status}\n"
            f"摆着 {len(active_furniture)}/{max_slots} 件｜一共带回 {len(owned_furniture)} 件"
            f"{station_text}"
        )
        forward_nodes.append(create_node(status_text))

        # 节点4: 家具列表 (使用新的带状态的列表)
        furniture_text = (
            f"年年拉开房门和收纳柜：\n{furniture_list_str}"
        )
        forward_nodes.append(create_node(furniture_text))

        forward_nodes.append(
            create_node("🧩 调整屋里的搭配：/家园风格")
        )

        # 节点5: 配套活动状态
        job_text = (
            f"🏡【{job_info['name']}】\n{job_status}"
        )
        forward_nodes.append(create_node(job_text))

        # 节点6: 结尾与吊床彩蛋 (如果存在)
        footer_parts = []
        if hammock_flavor_text:
            footer_parts.append(hammock_flavor_text)
        footer_parts.append("“回来就好。至于屋里的活……哼，当然要和年年一起做喵。”")
        forward_nodes.append(create_node("\n\n".join(footer_parts)))

        # 发送合并转发消息，并设置失败时的降级方案
        try:
            await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
        except Exception as e:
            print(f"发送家园信息合并转发失败: {e}，将降级为多条普通消息发送。")
            await matcher.send(MessageSegment.at(user_id) + "呜...年年想把家园报告打包发给你，但是失败了...只好这样发给你啦！")
            for node in forward_nodes:
                await bot.send(event, node["data"]["content"])
                await asyncio.sleep(1) # 每条之间停顿一下，避免刷屏
        
        await matcher.finish() # 使用 finish() 结束交互
        return
    else:
        # 如果尚未签约，则发起补签流程
        state["step"] = "sign_retroactive_agreement"
        
        # 准备补签的开场白和条款
        trigger_message = (
            "（在你查看家园信息时，年年突然叫住了你，手里还拿着那份熟悉的、散发着猫薄荷香味的羊皮纸卷轴）\n"
            "“等等！我想起来了，我们之间还少了一道最重要的手续！为了巩固我们之间的神圣羁绊，你必须先在这份《神圣公约》上签下你的名字！”\n\n"
            "📜 《神圣公约》 📜\n"
            "--------------------\n"
            "第一条【所有权】: 本房产及其附属设施（包括但不限于沙发、猫抓板、你的床）的唯一、最终、不可置疑的所有权，归伟大的猫娘「年年大人」所有。\n"
            "第二条【冠名权】: 房产证上将以烫金大字镌刻「年年大人」的圣名，并以神圣猫爪印封缄。购买者姓名将以小字附注于“室友兼首席铲屎官”一栏。\n"
            "第三条【小鱼干义务】: 购买者必须承诺，将持续、稳定地为本家庭提供充足的小鱼干，作为年年的口粮、零食、玩具及心情调节费。\n"
            "第四条【禁止条款】: 严禁在年年睡觉时发出噪音，严禁抢夺年年的零食，严禁未经许可抚摸年年的尾巴！\n"
            "第五条【最终解释权】: 本公约的一切解释权归年年所有。年年有权根据当天心情随时增加、修改或删除条款。\n"
            "--------------------\n"
            "“怎么样，快回复【我同意】，完成我们之间最后的约定吧！”"
        )
        await matcher.send(trigger_message)


# 步骤二：receive() 负责处理玩家的签约决定
@my_home_matcher.receive()
async def my_home_agreement(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user_choice = event.get_plaintext().strip()
    step = state.get("step")

    if step == "sign_retroactive_agreement":
        user = get_or_create_user(user_id)
        housing_info = user.get('housing', {})

        if user_choice == "我同意":
            # 玩家同意，更新签约状态并结束
            housing_info['agreement_signed'] = True
            update_user_assets_hybrid(user_id, {'housing': housing_info})
            
            success_message = (
                "“太好啦！我就知道你心里是有我的！”\n"
                "（年年开心地在卷轴上按下了爪印，你们的契约正式生效了！）\n"
                "“从今往后，我们就要永远在一起啦！那么，这是你要看的家园信息哦：”"
            )
            await matcher.send(success_message)
            
            # 因为流程被中断，所以在签约成功后，重新为玩家执行一次 /我的家园 的显示逻辑
            await my_home_start(bot, event, matcher, state)
            await matcher.finish() # 确保流程结束

        elif user_choice in ["不同意", "我不同意"]:
            # 玩家不同意，收回房产并退还所有投资
            house_type = housing_info.get('type')
            house_details = HOUSING_CATALOG.get(house_type, {})
            
            # 1. 计算房屋本身的折旧价值
            trade_in_value = house_details.get('trade_in_value', 0)
            
            # 2. 增计算装修投资退款 (仅限小鱼干部分)
            renovation_refund = 0
            current_reno_level = housing_info.get('renovation_level', 0)
            reno_costs_data = house_details.get('renovation_costs', {})
            if current_reno_level > 0:
                for level in range(1, current_reno_level + 1):
                    renovation_refund += reno_costs_data.get(level, {}).get('fish', 0)

            # 3. 增计算已购家具退款 (仅限小鱼干购买的)
            furniture_refund = 0
            owned_furniture = housing_info.get('furniture', [])
            for item_name in owned_furniture:
                # 只退还在家具商店 (FURNITURE_CATALOG) 中有价格的家具
                if item_name in FURNITURE_CATALOG and 'price' in FURNITURE_CATALOG[item_name]:
                    furniture_refund += FURNITURE_CATALOG[item_name].get('price', 0)
            
            # 4. 计算总退款额
            total_refund = trade_in_value + renovation_refund + furniture_refund
            
            # 5. 更新用户数据：增加总退款额，清空房产信息
            new_fish_count = user.get('fish_count', 0) + total_refund
            update_user_assets_hybrid(user_id, {
                'fish_count': new_fish_count,
                'housing': {} # 仍然清空家园信息，因为家被收回了
            })

            # 6. 构建包含详细退款信息的、符合年年性格的文案
            refund_details_text = (
                f"房屋折旧费: {trade_in_value}条\n"
                f"装修投资返还: {renovation_refund}条\n"
                f"家具购置费返还: {furniture_refund}条\n"
                f"总计: 【{total_refund}】条小鱼干"
            )
            confiscation_message = textwrap.dedent(f"""
                （年年听到你的回答，震惊地睁大了眼睛，随后眼神变得无比失望，她收回了卷轴，小声地、带着哭腔说：）
                “……是吗。原来我们之间的回忆，对你来说什么都不是……”
                （她挥了挥手，你感觉周围的景象开始变得模糊、褪色...）
                “既然你无意遵守我们的约定，那这个【家】也就没有存在的意义了。”

                【你的房产「{house_type}」被年年含泪收回了！】
                （她将一个比之前沉重得多的钱袋塞给你，别过了头，不让你看见她的表情。）
                “这些...是你为这个家付出的一切，我一件不差地还给你。我们...两清了。”
                
                --- 退款清单 ---
                {refund_details_text}
                
                “以后…别再来「我的家园」了。”
            """)
            await matcher.finish(MessageSegment.at(user_id) + confiscation_message)
        else:
            await matcher.reject("不对哦，年年正在等你一个明确的答复呢！请回复【我同意】或者【不同意】吧。")


home_memory_matcher = on_command("家园回忆", aliases={"家园日记"}, priority=5, block=True)

@home_memory_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    housing_info = user.get('housing')
    if not housing_info or not housing_info.get('type'):
        await matcher.finish(MessageSegment.at(user_id) + "我们还没有家呢，自然也就没有共同的回忆啦。快去「/房产中心」开启我们的故事吧！")
        return

    home_memories = user.get('home_memories', [])
    if not home_memories:
        await matcher.finish(MessageSegment.at(user_id) + "（年年歪着头想了半天）...我们之间好像还没有发生什么值得被写进日记本的特别事情呢...快来多陪陪我，创造更多只属于我们的回忆吧！")
        return

    def create_node(content: str) -> dict:
        return {"type": "node", "data": {"name": "年年的秘密日记本", "uin": bot.self_id, "content": content}}

    forward_nodes = []
    user_name = event.sender.card or event.sender.nickname
    title_text = (f"“嘘...{user_name}，这可是我的秘密日记本，只给你一个人看哦！”\n"
                  "(你看到年年小心翼翼地捧出一本封面画着小鱼干的可爱本子，上面记录着和你的点点滴滴。)")
    forward_nodes.append(create_node(title_text))

    # 从后往前展示，最新的回忆在最前面
    for memory_entry in reversed(home_memories):
        memory_text = (
            f"【日期：{memory_entry['date']}】\n"
            f"--------------------\n"
            f"{memory_entry['memory']}"
        )
        forward_nodes.append(create_node(memory_text))

    footer_text = "“嘿嘿，我们的故事，未完待续哦...”"
    forward_nodes.append(create_node(footer_text))
    
    await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)

# 设 /家园琐事 指令
home_event_matcher = on_command("家园琐事", aliases={"家园事件"}, priority=5, block=True)

@home_event_matcher.handle()
async def home_event_start(event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = user.get('housing')

    if not housing_info or not housing_info.get('type'):
        await matcher.finish("我们还没有家呢，自然也不会有什么家事发生啦。先去「/房产中心」看看吧！")
        return

    if housing_info.get('is_seized'):
        await matcher.finish("“房子都被地精查封了，现在可没心情管什么琐事！”年年眼泪汪汪地看着你，“快点去打工还债把家赎回来喵！”")
        return


    # 1. 冷却检查
    last_event_time = housing_info.get('last_event_time', 0.0)
    if time.time() - last_event_time < HOME_EVENT_COOLDOWN:
        remaining_time = HOME_EVENT_COOLDOWN - (time.time() - last_event_time)
        hours, rem = divmod(remaining_time, 3600)
        minutes, _ = divmod(rem, 60)
        await matcher.finish(f"今天家里的事情已经处理完啦，年年也要休息一下。请在 {int(hours)}小时{int(minutes)}分钟 后再来看看吧！")
        return

    # 2. 随机选择一个事件
    chosen_event = random.choice(HOME_EVENTS)
    # 使用 'step' 来追踪状态，与探险逻辑一致
    state["step"] = chosen_event["id"] 

    # 3. 构建并发送事件描述和选项
    prompt = chosen_event["text"] + "\n\n"
    for key, choice in chosen_event["choices"].items():
        prompt += f"{key}. 【{choice['text']}】\n"
    prompt += "\n请回复数字进行选择哦~"
    
    # 4. 使用 send 发送问题，并将控制权交给 receive 处理器
    await matcher.send(prompt)
    # 函数在此处结束，等待 receive 处理器


@home_event_matcher.receive()
async def home_event_logic(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user_choice = event.get_plaintext().strip()
    # 读取 'step' 状态
    step = state.get("step")

    if not step: # 安全检查
        await matcher.finish("呜...年年好像忘记我们要做什么了，我们下次再试吧！")
        return
        
    user = get_or_create_user(user_id)
    housing_info = user.get('housing')
    response = ""
    stray_rescue_requested = False

    # 事件处理中心
    # 使用 step 进行判断
    if step == "stray_cat":
        if user_choice == "1":
            if user['fish_count'] >= 15:
                user['fish_count'] -= 15
                user['favorability'] += 5
                stray_rescue_requested = True
                response = "你拿出了15条小鱼干喂给了小猫，它狼吞虎咽地吃完后，亲昵地蹭了蹭你的裤腿才离开。\n年年在一旁看着，赞许地点了点头：“你这家伙，还挺善良的嘛。”\n【你的善举被年年看在眼里，好感度+5】"
                # 记录家园回忆
                user_name = event.sender.card or event.sender.nickname
                memory = f"今天家门口来了一只流浪的小可怜。虽然我有点点、就一点点嫉妒它分走了{user_name}的注意力，但看到{user_name}那么温柔地喂它小鱼干，心里还是暖洋洋的。哼，果然不愧是我选中的铲屎官！"
                add_home_memory(user_id, memory)
            else:
                response = "你摸了摸口袋，发现小鱼干不够了...小猫失望地“喵”了一声，跑开了。"
        elif user_choice == "2":
            if user['favorability'] > 50:
                user['favorability'] += 2
                found_item = "普通鱼饵"
                user['inventory'].append(found_item)
                produce_item(found_item, 1) # 记录产出
                response = f"年年上前，发出一连串威严又可爱的喵喵声。那只小野猫像是听懂了命令，乖乖地从旁边的草丛里叼来一个亮晶晶的【{found_item}】作为贡品，然后飞快地溜走了。\n“哼，敢在我的地盘晃悠，总得留下点什么。”年年得意地说。\n【获得了 {found_item}x1，年年对你的信任让她更自信了，好感度+2】"
            else:
                response = "年年有些害怕，只是远远地对着小猫“哈”了一下，结果两只猫对峙了半天，谁也没敢上前，最后小猫自己跑掉了。"
        elif user_choice == "3":
            user['favorability'] -= 3
            response = "你狠下心把小猫赶走了。年年看着小猫夹着尾巴跑走的背影，转过头，用一种难以言喻的眼神看着你，轻轻‘喵’了一声，像是在叹气。\n【年年觉得你有点冷漠，好感度-3】"
        else:
            await matcher.reject("没有这个选项哦，请重新输入数字选择！")

    elif step == "cleaning_day":
        if user_choice == "1":
            if random.random() < 0.5:
                found_fish = random.randint(5, 20)
                user['fish_count'] += found_fish
                response = f"你们合力把沙发抬起来，发现底下除了灰尘，还有被遗忘的 {found_fish} 条小鱼干！\n“哇！是我的私房钱！”年年高兴地宣布（虽然可能不是）。\n【意外之喜！获得了 {found_fish} 条小鱼干】"
            else:
                response = "沙发底下只有一堆灰尘和年年掉的毛。你们打扫了半天，虽然家里变干净了，但并没有什么特别的发现。"
        elif user_choice == "2":
            if random.random() < 0.2:
                found_item = "褪色的藏宝图"
                user['inventory'].append(found_item)
                produce_item(found_item, 1) 
                response = f"在旧衣柜的角落，你们发现了一件不穿的旧衣服，口袋里竟然掉出了一张【{found_item}】！\n“这是什么时候留下来的？”年年也很好奇。\n【意外收获！获得了 {found_item}x1】"
            else:
                user['favorability'] += 2
                response = "你们在衣柜里发现了一本旧相册，里面是你和年年初次见面的照片。你们一起回忆着过去，感觉彼此的距离更近了。\n【一份温暖的回忆，好感度+2】"
                # 记录家园回忆
                user_name = event.sender.card or event.sender.nickname
                memory = f"大扫除的时候，我们翻出了一本旧相册，里面有我们第一次见面的照片。那时候的 {user_name} 看起来傻傻的，不过……现在也是。能遇见他，真好。"
                add_home_memory(user_id, memory)
        elif user_choice == "3":
            response = "你负责擦洗油腻的灶台，年年则负责用她的爪子‘检测’地板的干净程度。在你们的共同努力下，厨房焕然一新！为了奖励你，年年忍痛从她的秘密宝库里，拿出了一根顶级的金枪鱼猫条递给你！\n【虽然没有物质收获，但你们的家更美好了！好感度+1】"
        else:
            await matcher.reject("没有这个选项哦，请重新输入数字选择！")
            
    elif step == "sudden_inspiration":
        user['favorability'] += 5
        if user_choice == "1":
            response = "你拿起画笔，和年年一起涂鸦。虽然最后画出了一只谁也看不懂的四不像生物，但你们都笑得很开心。\n【和年年一起度过了充满创造力的下午，好感度+5】"
            # 记录家园回忆
            user_name = event.sender.card or event.sender.nickname
            memory = f"灵感突然来了！我和 {user_name} 一起画了一下午的画，虽然最后画出来的东西谁也看不懂，但我们笑得肚子好痛！和他在一起的时光总是这么开心。"
            add_home_memory(user_id, memory)
        elif user_choice == "2":
            response = "你和年年头脑风暴，共同创作了一个关于猫咪勇者拯救世界、并获得了无数小鱼干的冒险故事！\n“嘿嘿，主角当然是我！”年年自豪地说。\n【你们的故事虽然幼稚，但充满了快乐，好感度+5】"
            # 记录家园回忆
            user_name = event.sender.card or event.sender.nickname
            memory = f"今天和 {user_name} 一起写了一个故事！主角当然是伟大的猫娘我啦！故事的最后，我打败了所有坏蛋，获得了堆积如山的小鱼干，然后……把它们全都分给了他一半。"
            add_home_memory(user_id, memory)
        else:
            await matcher.reject("没有这个选项哦，请重新输入数字选择！")

    elif step == "leaky_faucet":
        if user_choice == "1":
            if user['fish_count'] >= 30:
                user['fish_count'] -= 30
                response = "你花掉了30条小鱼干请来了修理师傅，他三下五除二就修好了水龙头。\n年年在一旁监工，确认修好后满意地点点头：“哼，花钱能解决的问题都不是问题！”"
            else:
                response = "你的小鱼干不够请修理师傅，水龙头还在滴答滴答...真是让人头疼。"
        elif user_choice == "2":
            found_item = "水草"
            user['inventory'].append(found_item)
            produce_item(found_item, 1) # 记录产出
            response = f"你决定将错就错，在这个小水洼里养点什么。第二天，你惊喜地发现，水洼里竟然真的长出了一株【{found_item}】！\n年年震惊地看着：“你、你还真种出来了？！”\n【获得了 {found_item}x1】"
        elif user_choice == "3":
            if user['favorability'] > 80:
                response = "年年深吸一口气，将爪子按在水龙头上，口中念念有词...突然！水龙头冒出一阵白烟，然后奇迹般地不漏了！\n“小、小菜一碟！”年年擦了擦额头的汗（虽然并没有），“本猫娘的力量岂是凡人可以想象的！”"
                # 记录家园回忆
                user_name = event.sender.card or event.sender.nickname
                memory = f"家里的水龙头坏了，{user_name} 竟然拜托我用神力解决！哼哼，当然是小菜一碟啦！看到他崇拜的眼神，感觉尾巴都要翘到天上去了！守护他和这个家，是我的使命嘛。"
                add_home_memory(user_id, memory)
            else:
                user['fish_count'] = max(0, user['fish_count'] - 50) # 避免负数
                response = "年年对着水龙头使用了一通喵喵拳，结果“砰”的一声，水管彻底爆了！你们手忙脚乱地抢修，最后还赔了50条小鱼干。\n“我、我不是故意的...”年年看起来快哭了。\n【你失去了50条小鱼干】"
        else:
            await matcher.reject("没有这个选项哦，请重新输入数字选择！")
            
    # 更新冷却时间并写入数据库
    housing_info['last_event_time'] = time.time()
    event_payload = {
        'fish_count': user['fish_count'],
        'favorability': user['favorability'],
        'inventory': user['inventory'],
        'housing': housing_info
    }
    rescue = None
    if stray_rescue_requested:
        from common.config import bot_state
        rescue = update_player_and_rescue_home_stray(
            user_id, event_payload, bot_state.get("current_mood", "平静")
        )
    else:
        update_user_assets_hybrid(user_id, event_payload)

    if stray_rescue_requested:
        if rescue.get("status") == "adopted":
            pet_name = rescue["pet_name"]
            response += (
                f"\n\n傍晚，那只小猫又悄悄回到了门口。年年这次没有让它离开，"
                f"而是把自己的旧软垫拖到屋檐下，小声宣布：“从今天起，它叫【{pet_name}】。"
                "既然进了这个家，我就会认真照顾它。”\n"
                f"【{pet_name}住进了家里】往后的饭点、玩耍和每一次平安归来，"
                "都会留在年年的照顾手册里。"
            )
            user_name = event.sender.card or event.sender.nickname
            add_home_memory(
                user_id,
                f"那只被 {user_name} 喂过的小流浪猫傍晚又回来了。我给它取名叫{pet_name}。"
                "这次不是一段会被忘掉的小插曲——我要让它有饭吃、有地方睡，也有一个真正的家。",
            )
            await change_mood_temporarily("开心", 120)
        else:
            response += (
                "\n\n傍晚，小猫又回来了一次。年年虽然很舍不得，但家里已经有两只需要"
                "认真照顾的小家伙了。她给小猫准备好食物，又联系了可靠的救助人家。"
                "\n临走前，年年蹲下来碰了碰它的额头：“不是不要你。是已经答应过要把"
                "屋里的孩子照顾好，也要替你找一个不会挨饿的家喵。”"
            )

    await grant_achievement(bot, event, user_id, "家庭插曲") 
    
    await matcher.finish(response)



home_work_matcher = on_command("家园工作", aliases={"在家打工"}, priority=5, block=True)
@home_work_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = user.get('housing')

    if housing_info and housing_info.get('is_seized'):
        await matcher.finish(MessageSegment.at(user_id) + "“房子都被查封了，连门都进不去，怎么工作呀！”年年气鼓鼓地指着门上的封条，“快去赚钱还房贷啦！”")
        return


    # 房屋损坏状态检查
    # 在工作前，也要检查房屋状态。房子都坏了，可没心情工作呀！
    if housing_info and housing_info.get('is_damaged'):
        await matcher.finish(
            MessageSegment.at(user_id) + 
            "“现在不是工作的时候！”（年年拉住了正准备出门的你，指了指一片狼藉的房间）"
            "“我们的家都被坏蛋弄成这样了，得先把它修好才行！快「/修理房屋」吧！”"
        )
        return

    # 每日活力恢复逻辑
    today_str = str(datetime.date.today())
    if housing_info.get('last_vigor_recovery_date') != today_str:
        housing_info['home_vigor'] = 100  # 每天恢复到100
        housing_info['last_vigor_recovery_date'] = today_str
        # 注意：这里只在内存中修改，最后统一写入数据库

    # 前置审查锁
    if housing_info and housing_info.get('under_review'):
        await matcher.finish(MessageSegment.at(user_id) + "“等等！”（年年拉住了你的手，表情看起来很不安）“我感觉我们的家现在状态不太对...在解决这个问题之前，我们还是先不要做别的事情了。要不，我们先回「/我的家园」看看究竟发生了什么？”")
        return

    if not housing_info or not housing_info.get('type'):
        await matcher.finish(MessageSegment.at(user_id) + "我们还没有家，没法在家工作呀...先去「/房产中心」买个房子吧！")
        return

    house_type = housing_info['type']
    house_details = HOUSING_CATALOG.get(house_type)
    job_info = house_details['job']
 

    vigor_cost = job_info.get('vigor_cost', 20) # 如果没设置，默认消耗20

    unlocked_functions = housing_info.get('unlocked_functions', [])
    if "home_efficiency_buff" in unlocked_functions:
        vigor_cost = int(vigor_cost * 0.5)
        await matcher.send("（公寓里永恒灯泡的光芒让你精神百倍，工作效率大幅提升，消耗的活力显著减少了！）")
        await asyncio.sleep(1) # 短暂等待，增加节奏感

    current_vigor = housing_info.get('home_vigor', 0)
    if current_vigor < vigor_cost:
        await matcher.finish(f"“呜喵...今天太累啦，没有足够的活力来做「{job_info['name']}」了...”\n（需要活力: {vigor_cost}，当前活力: {current_vigor}）\n年年说，活力每天都会自动回满的，明天再来吧！")
        return
   
    last_work_time = housing_info.get('last_work_time', 0.0)
    cooldown = job_info['cooldown']
    cooldown *= float(get_group_blessing_effect(
        str(event.group_id), "work_cooldown_multiplier", 1.0
    ))
    cooldown = max(
        3600,
        cooldown
        - int(home_set_bonuses(housing_info)["home_work_cooldown_reduction"]),
    )
    
    # 检查吊床效果
    if "悠闲午后吊床" in user.get('inventory', []):
        cooldown /= 2 # 冷却时间减半

    if time.time() - last_work_time < cooldown:
        remaining_time = cooldown - (time.time() - last_work_time)
        hours, remainder = divmod(remaining_time, 3600)
        minutes, _ = divmod(remainder, 60)

        # 根据是否有吊床，提供完全不同的、更温馨的提示
        if "悠闲午后吊床" in user.get('inventory', []):
            tip_message = (f"“哎呀，还不能开始工作呢。”年年拉了拉你的衣角，指着吊床，"
                           f"“不过没关系，和我在吊床上再打个盹儿吧！感觉很快就能恢复精力了！”"
                           f"\n（还需要等待 {int(hours)}小时{int(minutes)}分钟 哦~）")
        else:
            tip_message = f"今天的工作已经结束啦，要劳逸结合才行！请在 {int(hours)}小时{int(minutes)}分钟 后再来吧！"

        await matcher.finish(tip_message)
        return
        
    # 保留工作前后的状态，用于计算收益和加成。
    fish_before_work = user['fish_count']

    # 执行工作并获取结果
    user_name = event.sender.card or event.sender.nickname
    try:
        work_result_msg = await job_info['action'](user_id, user_name, bot, event)
    except HomeWorkNotStarted as error:
        await matcher.finish(MessageSegment.at(user_id) + str(error))
        return

    
    # 重新从数据库获取最新的用户数据，此数据包含了工作本身带来的收益。
    updated_user = get_or_create_user(user_id)

    # 计算工作本身带来的最纯粹的收益（可能为负数）。这是所有后续加成和惩罚的基础。
    work_base_income = updated_user['fish_count'] - fish_before_work
    income_multiplier = float(get_group_blessing_effect(
        str(event.group_id), "basic_income_multiplier", 1.0
    ))
    if work_base_income > 0 and income_multiplier != 1.0:
        work_base_income = int(work_base_income * income_multiplier)


    # 每次重新计算加成、惩罚与提示信息
    cleanliness_msg = ""
    penalty_amount = 0
    furniture_bonus_favor = 0
    furniture_bonus_fish = 0
    buff_bonus_fish = 0
    furniture_bonus_lines = []
    buff_bonus_lines = []
    
    # 检查并计算清洁度带来的惩罚。惩罚只在有正收益时生效。
    if work_base_income > 0:
        current_cleanliness = housing_info.get('cleanliness', 100)
        cleanliness_penalty_rate = 0.0
        if current_cleanliness < 30:
            cleanliness_penalty_rate = 0.5
            cleanliness_msg = f"（因为家里太乱了(清洁度仅剩{current_cleanliness})，年年都没什么干劲，工作收益大幅下降了...）"
        elif current_cleanliness < 60:
            cleanliness_penalty_rate = 0.2
            cleanliness_msg = f"（家里有点乱(清洁度{current_cleanliness})，年年分心去拍灰尘了，工作收益受到了一些影响。）"
        
        if cleanliness_penalty_rate > 0:
            penalty_amount = int(work_base_income * cleanliness_penalty_rate)

    # 检查并计算家具带来的额外收益（好感度或小鱼干）。
    owned_furniture = get_active_furniture(updated_user.get('housing', {}))
    if "年年的专属画框" in owned_furniture:
        favor_bonus = FURNITURE_CATALOG["年年的专属画框"]["effect"]["value"]
        furniture_bonus_favor += favor_bonus
        furniture_bonus_lines.append(f"（家里的【年年的专属画框】让你充满了干劲，年年对你的好感度提升了 {favor_bonus} 点！）")

    if "豪华猫爬架" in owned_furniture and work_base_income > 0:
        percent_bonus = FURNITURE_CATALOG["豪华猫爬架"]["effect"]["value"]
        work_bonus = int(work_base_income * percent_bonus)
        furniture_bonus_fish += work_bonus
        furniture_bonus_lines.append(f"（【豪华猫爬架】让年年心情愉悦，玩耍之余也帮你提升了工作效率，你额外获得了 {work_bonus} 条小鱼干！）")

    # 应用丰收之舞符咒等主动增益的收益加成。
    active_buffs = updated_user.get('active_buffs', [])
        

    work_buffs_priority = {
        "神国恩典": 1.00,
        "大地恩惠": 0.50,
        "丰收之舞符咒": 0.25
        
    }

    applied_buff = False 
    for buff_name, bonus_rate in work_buffs_priority.items(): 
        if applied_buff: break 

        target_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == buff_name and b.get("type") == "one-time"), None) 
            
        if target_buff and work_base_income > 0: 
            work_bonus_from_buff = int(work_base_income * bonus_rate) 
            buff_bonus_fish += work_bonus_from_buff 
                
            buff_bonus_lines.append(f"（在【{buff_name}】的祝福下，你的辛勤劳动获得了超额回报，额外获得了 {work_bonus_from_buff} 条小鱼干！）") 
                
            active_buffs.remove(target_buff) 
            buff_bonus_lines.append(f"（【{buff_name}】的力量已用完，消失了。）") 
            applied_buff = True



    # 根据所有计算出的加成和惩罚，得出最终的小鱼干和好感度。
    final_fish_count = fish_before_work + work_base_income - penalty_amount + furniture_bonus_fish + buff_bonus_fish
    final_favorability = updated_user.get('favorability', 0) + furniture_bonus_favor

    # “情感共鸣”技能 - 根据心情提供额外加成
    from common.config import bot_state 
    mood = bot_state.get("current_mood", "平静")
    if updated_user.get('has_emotional_resonance') and mood in ["满足", "开心", "得意", "撒娇", "期待"]:
        if work_base_income > 0: 
            # “满足”心情下的家园工作收益提升20%。
            satisfaction_bonus = int(work_base_income * 0.2)
            final_fish_count += satisfaction_bonus
            furniture_bonus_lines.append(f"💖 情感共鸣: 年年的好心情({mood})让家里的氛围更加温馨，家园工作收益提升了 {satisfaction_bonus} 条小鱼干！")
    
    # 设置本次工作的时间戳，以激活冷却。
    housing_info['last_work_time'] = time.time()
    housing_info['home_vigor'] = current_vigor - vigor_cost 

    worked_in_houses = updated_user.get('worked_in_houses', [])
    if house_type not in worked_in_houses:
        worked_in_houses.append(house_type)
        if len(worked_in_houses) == len(HOUSING_CATALOG):
            await grant_achievement(bot, event, user_id, "百业通晓")

    # 将所有需要更新的数据整合到一个字典中。
    final_update_data = {
        'fish_count': final_fish_count,
        'favorability': final_favorability,
        'housing': housing_info,
        'worked_in_houses': worked_in_houses,
        'active_buffs': active_buffs,
        'last_gameplay_group_id': str(event.group_id),
    }
    
    # 执行一次数据库写入，确保所有数据同步更新。
    update_user_assets_hybrid(user_id, final_update_data)
    
    # 构造并发送最终的活动报告
    
    # 使用列表来动态构造报告，避免空行和格式混乱。
    response_parts = [
        f"年年把【{job_info['name']}】的收获摊在桌上：",
        work_result_msg
    ]
    if cleanliness_msg: response_parts.append(cleanliness_msg)
    response_parts.extend(furniture_bonus_lines)
    response_parts.extend(buff_bonus_lines) # 确保Buff提示信息能被正确添加。
    # 计算并添加最终的小鱼干变化总结。
    total_change = final_fish_count - fish_before_work
    response_parts.append(
        f"年年扒拉小钱袋：{fish_before_work} → {final_fish_count}"
        f"（{'+' if total_change >= 0 else ''}{total_change}）"
    )
    
    # 将所有部分用换行符连接成最终的报告文本。
    final_response = "\n".join(response_parts)
    
    await matcher.send(MessageSegment.at(user_id) + final_response)


# 设指令: /打扫房间
clean_home_matcher = on_command("打扫房间", aliases={"大扫除"}, priority=5, block=True)
@clean_home_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = user.get('housing')

    if not housing_info or not housing_info.get('type'):
        await matcher.finish("我们都还没有家呢，哪里需要打扫呀！先去「/房产中心」看看吧！")
        return
        
    if housing_info.get('cleanliness', 0) >= 95:
        await matcher.finish("“我们的家现在已经很干净啦，不用再打扫了！”年年满意地摇着尾巴说。")
        return

    # 打扫需要消耗资源
    cost = 100 # 每次打扫消耗 100 条小鱼干。
    if user['fish_count'] < cost:
        await matcher.finish(f"“呜...想要买清洁工具，但是小鱼干不够了...”年年失落地说，“还差 {cost - user['fish_count']} 条呢。”")
        return
        
    # 执行打扫
    consume_item("小鱼干", cost)
    user['fish_count'] -= cost
    housing_info['cleanliness'] = 100 # 恢复到100
    user['favorability'] += 2 # 爱干净的孩子有奖励

    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'favorability': user['favorability'],
        'housing': housing_info
    })
    
    await grant_achievement(bot, event, user_id, "家务小能手") # 授予新成就
    await matcher.send(
        MessageSegment.at(user_id) + 
        "你花费了100条小鱼干购买了清洁用品，和年年一起进行了彻底的大扫除！"
        "她负责用爪子测试地板的光洁度，而你负责把所有东西都擦得闪闪发光！\n"
        "“呼...果然还是干净的家最舒服了！”年年满足地躺在地板上打滚，蹭了蹭你的腿。\n"
        "【家园清洁度已恢复至100！】【年年对你的好感度+2】"
    )


home_visitor_matcher = on_command(
    "家园访客", aliases={"今日访客"}, priority=5, block=True
)


@home_visitor_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    housing_info = dict(user.get("housing") or {})
    visitor_state = dict(housing_info.get("home_visitor") or {})
    visitor = HOME_VISITORS.get(str(visitor_state.get("visitor_id", "")))
    today = datetime.date.today().isoformat()
    if visitor_state.get("date") != today or not visitor:
        await matcher.finish(
            "🚪【家园访客】\n"
            "门廊现在安安静静的。年年趴在窗边甩了甩尾巴："
            "“没有敲门声喵。”"
        )
        return
    status = "已经招待过" if visitor_state.get("interacted") else "正在停留"
    costs = [
        *(f"{name}×{quantity}" for name, quantity in visitor["cost_items"].items()),
        *(
            [f"小鱼干×{visitor['fish_cost']}"]
            if visitor["fish_cost"] else []
        ),
    ]
    rewards = "、".join(
        f"{name}×{quantity}"
        for name, quantity in visitor["grant_items"].items()
    )
    await matcher.finish(
        f"🚪【今日访客·{visitor['name']}｜{status}】\n"
        f"{visitor['arrival']}\n"
        f"\n📊 招待准备：{'、'.join(costs) if costs else '无需材料'}\n"
        f"🎁 回礼：{rewards}\n\n"
        + (
            "使用：/招待家园访客"
            if not visitor_state.get("interacted")
            else "今天这段相遇已经写进家园回忆。杯子还能添热，临别的小礼物可没有第二份喵。"
        )
    )


host_home_visitor_matcher = on_command(
    "招待家园访客", aliases={"与家园访客互动"}, priority=5, block=True
)


@host_home_visitor_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = dict(user.get("housing") or {})
    visitor_state = dict(housing_info.get("home_visitor") or {})
    visitor = HOME_VISITORS.get(str(visitor_state.get("visitor_id", "")))
    today = datetime.date.today().isoformat()
    if visitor_state.get("date") != today or not visitor:
        await matcher.finish("年年探头看了看空荡荡的客厅：“今天没有访客可以招待啦，别对着空气端茶喵。”")
        return
    if visitor_state.get("interacted"):
        await matcher.finish("今天已经招待过这位客人了。年年抱走空杯子：“回礼只能收一次，热茶倒是可以再添一壶喵。”")
        return
    try:
        settlement = settle_home_visitor(
            user_id,
            expected_date=today,
            expected_visitor_id=str(visitor_state["visitor_id"]),
            consume_items=visitor["cost_items"],
            grant_items=visitor["grant_items"],
            fish_cost=int(visitor["fish_cost"]),
            recipe_pages=int(visitor.get("recipe_pages", 0)),
        )
    except ValueError:
        await matcher.finish(
            "茶点和交换材料还没有准备齐。年年轻轻把门留了一条缝："
            "“别急，客人还在呢。先把该装进托盘里的东西一件件找齐，"
            "空盘子端出去可是会被笑话的喵。”"
        )
        return
    if settlement["status"] == "already_interacted":
        await matcher.finish(
            "年年抱走空杯子：“刚才已经收过回礼啦。茶可以再添，"
            "可不能趁客人没反应过来收第二份喵。”"
        )
        return
    if visitor["fish_cost"]:
        consume_item("小鱼干", int(visitor["fish_cost"]))
    for item_name, quantity in visitor["cost_items"].items():
        consume_item(item_name, quantity)
    for item_name, quantity in visitor["grant_items"].items():
        produce_item(item_name, quantity)
    reward_text = "、".join(
        f"【{name}】×{quantity}"
        for name, quantity in visitor["grant_items"].items()
    )
    if visitor.get("recipe_pages"):
        reward_text = (
            f"{reward_text}、" if reward_text else ""
        ) + f"【菜谱残页】×{int(visitor['recipe_pages'])}"
    await matcher.finish(
        f"你和年年认真招待了【{visitor['name']}】，获得回礼：{reward_text}。\n"
        "门关上以后，年年把用过的杯子洗得很慢。"
        "“高等级的家不只是会产东西的箱子呀。有人愿意循着灯光来坐一会儿，"
        "离开时还记得这里的温度……这才叫家，对吧？”"
        "她说完立刻别开脸，“当、当然，你回来也算啦，只算一点点喵。”"
    )


home_set_guide_matcher = on_command(
    "家园套装总表",
    aliases={"套装总表", "家具来源总表"},
    priority=5,
    block=True,
)


@home_set_guide_matcher.handle()
async def _(
    bot: Bot,
    event: GroupMessageEvent,
    matcher: Matcher,
):
    user = get_or_create_user(str(event.user_id))
    owned = set(dict(user.get("housing") or {}).get("furniture") or [])
    visible_themes = [
        theme for theme, data in FURNITURE_SETS.items()
        if owned.intersection(data["members"])
    ]
    if not visible_themes:
        await matcher.finish(
            "🧩【家园套装】\n"
            "年年抱着尾巴看了一圈：“家里还没有能凑成搭配的摆设喵。”"
        )
        return

    intro = "🧩【家园套装】"

    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "家园搭配·年年",
                "uin": bot.self_id,
                "content": content,
            },
        }

    node_texts = [intro] + [
        _set_guide_text(theme, user) for theme in visible_themes
    ]
    try:
        await bot.send_group_forward_msg(
            group_id=event.group_id,
            messages=[create_node(text) for text in node_texts],
        )
    except Exception:
        await matcher.finish("\n\n".join(node_texts))


home_style_matcher = on_command(
    "家园风格", aliases={"家具套装", "套装图鉴"}, priority=5, block=True
)


@home_style_matcher.handle()
async def _(
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = dict(user.get("housing") or {})
    if not housing_info.get("type"):
        await matcher.finish(
            "年年抱住你的手臂往房产中心拽：“先有个家，才能摆家具喵。”"
        )
        return

    requested = args.extract_plain_text().strip()
    state = home_set_bonuses(housing_info)
    owned = set(housing_info.get("furniture") or [])
    visible_themes = [
        theme for theme, data in FURNITURE_SETS.items()
        if owned.intersection(data["members"])
    ]
    if not requested:
        if not visible_themes:
            await matcher.finish(
                "🧩【家园风格】\n"
                "年年抱着尾巴看了一圈：“家里还没有能凑成搭配的摆设喵。”"
            )
            return
        lines = ["🧩【家园风格】"]
        if state["focus"] in visible_themes:
            lines.extend([_set_progress_text(housing_info), ""])
        selectable_themes = [
            theme for theme in visible_themes if theme != state["focus"]
        ]
        if state["focus"] not in visible_themes:
            selectable_themes = visible_themes
        if selectable_themes:
            lines.append("🪑 已拥有的其他搭配：")
        for theme in selectable_themes:
            data = FURNITURE_SETS[theme]
            lines.append(
                f"◇【{theme}｜{data['identity']}】{data['description']}"
            )
        lines.append(
            "\n采用并查看当前进度：/家园风格 [完整风格名]\n"
            "翻看已经带回家的家具与来处：/家园套装总表"
        )
        await matcher.finish("\n".join(lines))
        return

    if requested not in visible_themes:
        await matcher.finish(
            "年年摇摇头：“手边没有这个搭配喵。”"
        )
        return

    original_housing = dict(housing_info)
    housing_info["furniture_set_focus"] = requested
    housing_info["comfort_level"] = _calculate_home_comfort(housing_info)
    try:
        commit_progression_operation(
            user_id,
            updates={"housing": housing_info},
            expected_attributes={"housing": original_housing},
            reason=f"home_set_focus:{requested}",
        )
    except ValueError:
        await matcher.finish(
            "家里的摆设刚刚发生了变化，这次没有覆盖新的布置。"
            "请重新使用 /家园风格 选择一次。"
        )
        return
    member_lines = _visible_set_catalog(requested, user)
    await matcher.finish(
        f"年年把【{requested}】那一页摊平，又把家里的摆设挪了挪："
        "“好啦，现在只听这一组家具的回响。别把不同的气味全挤在一起喵。”\n\n"
        f"{_set_progress_text(housing_info)}\n\n"
        "【已经带回家的摆设】\n" + "\n".join(member_lines)
    )


rift_gallery_matcher = on_command(
    "裂隙陈列室", aliases={"家园图鉴", "裂隙投影"}, priority=5, block=True
)


@rift_gallery_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    housing_info = dict(user.get("housing") or {})
    if not housing_info.get("type"):
        await matcher.finish("“连家都还没有，投影要摆在空气里吗？”年年叉着腰催你先去 /房产中心 看看。")
        return
    reached_floor = int(user.get("rift_floor", 0))
    owned = Counter(housing_info.get("furniture", []))
    unlocked = [
        (name, data)
        for name, data in RIFT_DISPLAY_CATALOG.items()
        if reached_floor >= int(data["floor"])
    ]
    lines = [
        "🌌【裂隙陈列室·已被你带回现实的倒影】",
        f"年年翻开走过的路：最深抵达第 {reached_floor} 层。",
    ]
    if not unlocked:
        await matcher.finish(
            "🌌【裂隙陈列室】\n"
            "年年敲了敲空基台：“现在还没有能摆出来的倒影喵。”"
        )
        return
    for name, data in unlocked:
        costs = "、".join(
            f"{item}×{quantity}"
            for item, quantity in data["cost"]["items"].items()
        )
        mark = "✅已制作" if owned[name] else "◇可制作"
        lines.append(
            f"\n{mark}【{name}】｜{data['boss']}之影｜舒适度+{data['comfort']}"
            f"\n小鱼干×{data['cost']['fish']:,}、{costs}"
            f"\n{data['description']}"
        )
    lines.append("\n制作：/制作裂隙投影 [完整名称]")
    await matcher.finish("\n".join(lines))


make_rift_display_matcher = on_command(
    "制作裂隙投影", aliases={"制作BOSS模型"}, priority=5, block=True
)


@make_rift_display_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    requested = args.extract_plain_text().strip()
    user = get_or_create_user(user_id)
    display = RIFT_DISPLAY_CATALOG.get(requested)
    if not display or int(user.get("rift_floor", 0)) < int(display["floor"]):
        await matcher.finish(
            "年年轻轻敲了敲空基台：“这里没有这个名字喵。”"
        )
        return
    housing_info = dict(user.get("housing") or {})
    if not housing_info.get("type"):
        await matcher.finish("投影需要一个真正能被称作“家”的坐标。先去 /房产中心 安顿下来吧。")
        return
    furniture = list(housing_info.get("furniture", []))
    if requested in furniture:
        await matcher.finish("家里已经保存着这段倒影。裂隙记忆无法用同一场胜利反复复制。")
        return
    furniture.append(requested)
    housing_info["furniture"] = furniture
    housing_info["comfort_level"] = _calculate_home_comfort(housing_info)
    try:
        commit_progression_operation(
            user_id,
            consume_items=display["cost"]["items"],
            fish_delta=-int(display["cost"]["fish"]),
            updates={"housing": housing_info},
            reason=f"home_rift_display:{requested}",
        )
    except ValueError:
        costs = "、".join(
            f"{name}×{quantity}"
            for name, quantity in display["cost"]["items"].items()
        )
        await matcher.finish(
            f"投影炉没能点亮。完整制作需要小鱼干×{display['cost']['fish']:,}、{costs}。"
            "\n“星辉要一粒粒从裂隙带回来，首领留下的东西也不能用赝品替代。"
            "慢一点没关系，我们摆进家里的必须是真正走过的路喵。”"
        )
        return
    consume_item("小鱼干", int(display["cost"]["fish"]))
    for item_name, quantity in display["cost"]["items"].items():
        consume_item(item_name, quantity)
    await matcher.finish(
        f"【{requested}】在星辉中一点点成形。\n{display['description']}\n"
        "它已经收入家园家具序列；若当前槽位已满，它会安全留在收纳区，"
        "可用 /布置家具 调整生效顺序。\n"
        "年年趴在投影前看了很久，声音忽然轻下来："
        "“原来打败一个敌人，不一定要把它彻底忘掉。"
        "把那一刻带回家，也是在告诉过去的我们——真的走出来了喵。”"
    )


infuse_furniture_matcher = on_command(
    "星辉灌注", aliases={"家具附魔"}, priority=5, block=True
)


@infuse_furniture_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    item_name = args.extract_plain_text().strip()
    user = get_or_create_user(user_id)
    housing_info = dict(user.get("housing") or {})
    owned = list(housing_info.get("furniture", []))
    if not housing_info.get("type"):
        await matcher.finish(
            "先有一个能安放家具的家，星辉才知道该落在哪里。"
            "年年推着你往 /房产中心 走：“别想给空气灌注喵。”"
        )
        return
    if not item_name:
        levels = dict(housing_info.get("furniture_infusions") or {})
        active = set(get_active_furniture(housing_info))
        candidates = [
            name
            for name in dict.fromkeys(owned)
            if int(_furniture_details(name).get("max_own", 99)) == 1
        ]
        lines = [
            "✨【星辉灌注手册】",
            "灌注只提高这件家具的舒适度，不增加套装件数；"
            "家具必须位于生效槽，提升后的舒适度才会计入家园。",
            "倍率：1级×1.25｜2级×1.50｜3级×2.00",
            "逐级消耗：遗落的星辉×6 / ×12 / ×20（从0到3共38）",
        ]
        if not candidates:
            lines.append("当前没有可灌注的唯一家具或裂隙投影。")
        for name in candidates:
            current_level = min(3, max(0, int(levels.get(name, 0))))
            base = int(_furniture_details(name).get("comfort", 0))
            effective = furniture_comfort(name, base, housing_info)
            next_text = (
                "已满级"
                if current_level >= 3
                else f"下一级需星辉×{INFUSION_COSTS[current_level + 1]['遗落的星辉']}"
            )
            slot_text = "生效槽中" if name in active else "收纳区"
            lines.append(
                f"·【{name}】{slot_text}｜{current_level}/3｜"
                f"舒适度 {base}→{effective}｜{next_text}"
            )
        lines.append("使用：/星辉灌注 [完整家具名]")
        lines.append(
            "自动喂食机达到3级后，每日家园结算另有3%机会掉出幸运鱼饵×1。"
        )
        await matcher.finish("\n".join(lines))
        return
    if item_name not in owned:
        await matcher.finish("年年把星辉捧在爪心：“家里没有这件家具呀。灌注必须落在真正拥有的东西上，不能对着名字施法喵。”")
        return
    details = _furniture_details(item_name)
    if int(details.get("max_own", 99)) != 1:
        await matcher.finish("同名的手作家具可能有好几件，星辉暂时分不清要落在哪一件上。只有唯一家具和裂隙投影可以灌注。")
        return
    levels = dict(housing_info.get("furniture_infusions") or {})
    current_level = min(3, max(0, int(levels.get(item_name, 0))))
    if current_level >= 3:
        await matcher.finish(
            f"【{item_name}】里的星辉已经安稳下来，再靠近也只会映亮年年的"
            "胡须尖。“喂，别拿珍贵的星辉当夜灯玩啦！”"
        )
        return
    target_level = current_level + 1
    cost = INFUSION_COSTS[target_level]
    levels[item_name] = target_level
    housing_info["furniture_infusions"] = levels
    housing_info["comfort_level"] = _calculate_home_comfort(housing_info)
    try:
        commit_progression_operation(
            user_id,
            consume_items=cost,
            updates={"housing": housing_info},
            reason=f"home_furniture_infusion:{item_name}:{target_level}",
        )
    except ValueError:
        await matcher.finish(
            f"第 {target_level} 次灌注需要遗落的星辉×{cost['遗落的星辉']}。"
            "年年把仅有的星光重新放回你手心：“不够就不要硬烧。"
            "它们都是从裂隙里带回来的路标，不许浪费喵。”"
        )
        return
    consume_item("遗落的星辉", cost["遗落的星辉"])
    hidden = ""
    if target_level == 3 and item_name == "自动喂食机":
        hidden = (
            "\n喂食机的齿轮忽然多转了半圈，出料口闪过一缕暖光。"
            "年年立刻把爪子伸过去守着：“它以后说不定会偶尔掉出奇怪的小零食……"
            "我、我只是替你检查机器喵！”"
        )
    await matcher.finish(
        f"星辉沿着【{item_name}】的旧划痕慢慢流淌。"
        f"\n【灌注 {target_level}/3｜屋里暖意 {housing_info['comfort_level']}】"
        f"{hidden}\n"
        "年年装作不在意地转过脸，尾巴却悄悄缠住家具一角："
        "“旧东西也会记得被认真珍惜的感觉。才不是只有新的才最好喵。”"
    )


stargazing_matcher = on_command(
    "星语阁占星", aliases={"星语占卜", "家园占星"}, priority=5, block=True
)


@stargazing_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = dict(user.get("housing") or {})
    if "stargazing" not in set(housing_info.get("unlocked_functions", [])):
        await matcher.finish("屋顶还没有能听见星星的地方。树顶木屋完成对应装修后，星语阁才会真正亮起来。")
        return
    today = datetime.date.today().isoformat()
    set_state = home_set_bonuses(housing_info)
    choice_count = int(set_state["stargazing_choices"])
    current = dict(housing_info.get("stargazing_blessing") or {})
    if current.get("date") == today:
        await matcher.finish(
            f"🌠【今日星兆·{current.get('label', '无名星兆')}】\n"
            f"{current.get('description', '星光仍在今天的道路上生效。')}\n"
            f"占星时采用的家园风格：【{current.get('set_focus', set_state['focus'])}】"
            f"（本次规则为 {int(current.get('choice_count', choice_count))} 个候选）\n"
            "“一天只能问群星一次啦。老是改答案的话，命运也会被你问烦的喵。”"
        )
        return
    effects = [
        ("rift_fragments", "裂隙巡星", "今日裂隙探索基础碎片 +5%"),
        ("cooking_success", "灶火伴星", "今日烹饪成功率 +5%"),
        ("farm_quality", "丰穗微光", "今日农场品质判定 +5%"),
        ("home_income", "归巢星灯", "下一次今日家园结算收益 +10%"),
    ]
    requested = args.extract_plain_text().strip()
    if choice_count > 1:
        seed = int.from_bytes(
            hashlib.sha256(f"{user_id}:{today}:home-stars".encode("utf-8")).digest()[:8],
            "big",
        )
        available = random.Random(seed).sample(
            effects, min(choice_count, len(effects))
        )
        if not requested:
            await matcher.finish(
                "今晚有几颗星同时回应了你：\n"
                + "\n".join(
                    f"【{label}】{description}"
                    for _, label, description in available
                )
                + f"\n\n当前采用【{set_state['focus']}】，所以能看见"
                f" {len(available)} 个候选；尚未选择，不消耗星辉。\n"
                "选择：/星语阁占星 [星兆名称]\n"
                "年年用尾巴护住星盘：“慢慢选，没点头以前，星辉一粒也不会少喵。”"
            )
            return
        selected = next(
            (effect for effect in available if requested == effect[1]),
            None,
        )
        if selected is None:
            await matcher.finish(
                "星盘没有回应这个名字。年年把刚才亮起的星兆重新指给你看：\n"
                + "、".join(f"【{label}】" for _, label, _ in available)
            )
            return
        effect_id, label, description = selected
    else:
        effect_id, label, description = random.choice(effects)
    housing_info["stargazing_blessing"] = {
        "date": today,
        "effect_id": effect_id,
        "label": label,
        "description": description,
        "set_focus": set_state["focus"],
        "choice_count": choice_count,
    }
    try:
        commit_progression_operation(
            user_id,
            consume_items={"遗落的星辉": 3},
            updates={"housing": housing_info},
            reason=f"home_stargazing:{effect_id}",
        )
    except ValueError:
        await matcher.finish("占星需要遗落的星辉×3。年年合拢手掌护住黯淡的星盘：“等我们真的从裂隙带回星光，再问它今天的路喵。”")
        return
    consume_item("遗落的星辉", 3)
    greenhouse_note = ""
    try:
        source_result = record_greenhouse_source_progress(
            user_id,
            "home_astrology",
            event_key=f"home-astrology:{greenhouse_week_key(today)}",
        )
        if source_result.get("status") == "encounter":
            greenhouse_note = "\n\n" + str(source_result.get("notice", ""))
    except Exception as error:
        print(f"[梦境温室联动] 家园占星来客记录失败: {error}")
    await matcher.finish(
        f"三粒星辉在阁顶排成一条从未见过的星座。\n"
        f"【今日星兆·{label}】{description}\n"
        f"采用风格：【{set_state['focus']}】｜本次候选规则：{choice_count} 个\n"
        "年年仰着脸看了很久，忽然把一条小鱼干塞进你手里："
        "“星星只负责指路，真正走过去的还是我们。"
        "所、所以你不许把功劳全算给它们喵！”"
        + greenhouse_note
    )


# 指令: /家具商店
furniture_shop_matcher = on_command("家具商店", aliases={"买家具"}, priority=5, block=True)
@furniture_shop_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    def create_node(content: str) -> dict:
        return {"type": "node", "data": {"name": "家园杂货铺·年年", "uin": bot.self_id, "content": content}}

    forward_nodes = []
    title_text = "年年把价签一张张压平：“只看真正能买走的。喜欢哪件就告诉我，别乱摸喵。”"
    forward_nodes.append(create_node(title_text))

    for name, details in FURNITURE_CATALOG.items():
        if 'price' in details:
            item_text = (
                f"🛋️【{name}】\n"
                f"年年扒拉小钱袋：{details['price']} 条小鱼干\n"
                f"摆进屋里会添 {details['comfort']} 点暖意\n"
                f"“{details['description']}”"
            )
            forward_nodes.append(create_node(item_text))
    
    footer_text = "“看中了就用 /购买家具 [家具名称]。屋里摆不下的，我会先收进柜子，不会把它丢掉喵。”"
    forward_nodes.append(create_node(footer_text))
    
    await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)


# 指令: /购买家具
buy_furniture_matcher = on_command("购买家具", priority=5, block=True)
@buy_furniture_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    item_to_buy = args.extract_plain_text().strip()

    if not item_to_buy:
        await matcher.finish("年年抱着小账本歪头：“想带哪件回家？用 /购买家具 [家具名称] 告诉我喵。”")
        return

    if item_to_buy not in FURNITURE_CATALOG:
        await matcher.finish(f"年年从头翻到尾：“价签上没有【{item_to_buy}】。名字是不是写歪了喵？”")
        return
    if "price" not in FURNITURE_CATALOG[item_to_buy]:
        await matcher.finish(
            "杂货铺的价签在你碰到它以前便化成了星屑。年年赶紧拍开你的手："
            "“这不是能花钱买走的普通家具啦！真正见过对应裂隙以后，"
            "去 /裂隙陈列室 找它留下的投影喵。”"
        )
        return
        
    user = get_or_create_user(user_id)
    housing_info = user.get('housing')

    if not housing_info or not housing_info.get('type'):
        await matcher.finish("年年按住你掏钱的手：“连家都还没有，先去 /房产中心 找个能放下它的地方喵。”")
        return

    target_item = FURNITURE_CATALOG[item_to_buy]
    cost = target_item['price']
    
    owned_furniture = housing_info.get('furniture', [])

    max_slots = housing_info.get('max_furniture_slots', 0)
    max_own = target_item.get('max_own', 99)
    if owned_furniture.count(item_to_buy) >= max_own:
        await matcher.finish(f"年年数了数柜子：“【{item_to_buy}】已经有 {max_own} 件啦。再买同样的，本小姐可不给你当仓库猫喵！”")
        return

    if user['fish_count'] < cost:
        await matcher.finish(f"年年晃了晃瘪掉的钱袋：“买【{item_to_buy}】还差 {cost - user['fish_count']} 条小鱼干。先忍住，不许赊账喵。”")
        return
        
    # 执行购买
    consume_item("小鱼干", cost)
    user['fish_count'] -= cost
    owned_furniture.append(item_to_buy)
    housing_info['furniture'] = owned_furniture

    # 立即重新计算并更新舒适度
    recalculated_comfort = _calculate_home_comfort(housing_info)
    housing_info['comfort_level'] = recalculated_comfort
 
    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'housing': housing_info
    })

    await grant_achievement(bot, event, user_id, "温馨小窝") 


    # 为购买特殊家具添加家园回忆
    user_name = event.sender.card or event.sender.nickname
    memory = None
    if item_to_buy == "软绵绵的猫窝":
        memory = f"{user_name} 给我买了一个新的猫窝！超——软的！我发誓我只会睡一小会儿，一定会给他留位置的……大概吧。嘿嘿。"
    elif item_to_buy == "豪华猫爬架":
        memory = f"天哪！{user_name} 居然把【豪华猫爬架】搬回了家！我的领地从地板直接扩张到了天花板！我宣布，我就是这个家的女王，而他，就是我最忠诚的骑士！"
    elif item_to_buy == "年年的专属画框":
        memory = f"他买下了【年年的专属画框】！虽然现在里面还是空的，但他说，这里要放上我们最棒的合影。我……我开始期待那一天的到来了。"
    
    if memory:
        add_home_memory(user_id, memory)

    placed_now = len(owned_furniture) <= max_slots
    placement_text = (
        f"年年把它摆进屋里，暖意 +{target_item['comfort']}。"
        if placed_now else
        "屋里暂时摆不下，年年仔细包好后收进了柜子。用 /布置家具 可以换它出来。"
    )
    await matcher.send(
        MessageSegment.at(user_id)
        + f"年年从小钱袋里数走 {cost} 条小鱼干，把【{item_to_buy}】抱回了家。\n{placement_text}"
    )

# 设 /布置家具 指令
place_furniture_matcher = on_command("布置家具", priority=5, block=True)
@place_furniture_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State, args: Message = CommandArg()):
    """
    带参数时从背包布置指定家具，不带参数时进入交互式整理。
    """
    user_id = str(event.user_id)
    item_to_place = args.extract_plain_text().strip()
    # 带参数时布置指定家具
    if item_to_place:
        
        if item_to_place not in CRAFTABLE_FURNITURE_INFO and item_to_place not in FURNITURE_CATALOG:
            await matcher.finish(f"“这个东西好像不能这么放哦...”年年歪着头说，“我们只能布置家具目录里的东西喵。”")
            return
        user = get_or_create_user(user_id)
        housing_info = user.get('housing', {})
        if not housing_info or not housing_info.get('type'):
            await matcher.finish("我们还没有家呢，得先有个家才能布置呀！快去「/房产中心」看看吧！")
            return
        target_item = CRAFTABLE_FURNITURE_INFO.get(item_to_place) or FURNITURE_CATALOG.get(item_to_place)
        owned_furniture = housing_info.get('furniture', [])
        max_slots = housing_info.get('max_furniture_slots', 0)
        inventory = user.get('inventory', [])
        if item_to_place not in inventory:
            await matcher.finish(f"年年把背包抖了抖：“里面没有【{item_to_place}】。真的带回来以后再摆喵。”")
            return
        max_own = target_item.get('max_own', 99)
        if owned_furniture.count(item_to_place) >= max_own:
            await matcher.finish(f"我们的家里已经有 {max_own} 个【{item_to_place}】啦，再多就放不下咯！")
            return
        
        consume_item(item_to_place, 1)
        inventory.remove(item_to_place)
        owned_furniture.append(item_to_place)
        housing_info['furniture'] = owned_furniture

        recalculated_comfort = _calculate_home_comfort(housing_info)
        housing_info['comfort_level'] = recalculated_comfort
        update_user_assets_hybrid(user_id, {'inventory': inventory, 'housing': housing_info})
        user_name = event.sender.card or event.sender.nickname
        memory = f"{user_name} 把他亲手制作的【{item_to_place}】布置在了家里。虽然上面有他的味道...这是我收到过的、最用心的礼物了。"
        add_home_memory(user_id, memory)
        await grant_achievement(bot, event, user_id, "手作的温暖")
        if len(owned_furniture) <= max_slots:
            final_text = (
                f"年年把【{item_to_place}】摆进屋里，蹭了蹭边角："
                "“真好闻……上面有你的味道。只、只是确认漆干没干喵。”"
            )
        else:
            final_text = (
                f"年年把【{item_to_place}】包好收进柜子：“屋里满了，但你的心意不会被丢掉。"
                "用 /布置家具 换它出来就好喵。”"
            )
        await matcher.finish(MessageSegment.at(user_id) + final_text)
        return # 确保结束

    # 不带参数时进入交互模式
    user = get_or_create_user(user_id)
    housing_info = user.get('housing', {})

    if not housing_info or not housing_info.get('type'):
        await matcher.finish("我们还没有家呢，得先有个家才能布置呀！快去「/房产中心」看看吧！")
        return

    owned_furniture = housing_info.get('furniture', [])
    if not owned_furniture:
        await matcher.finish("年年敲了敲空地板：“先去 /家具商店 看看，或者把亲手做好的家具带回来喵。”")
        return

    max_slots = housing_info.get('max_furniture_slots', 0)
    
    # 构造并发送引导信息
    furniture_list_str_parts = []
    for i, name in enumerate(owned_furniture, 1):
        status = "在屋里" if i <= max_slots else "在柜子里"
        furniture_list_str_parts.append(f"{i}. 【{name}】｜{status}")
    furniture_list_text = "\n".join(furniture_list_str_parts)

    instruction_text = (
        f"“按想摆进屋里的顺序回复编号，最多选 {max_slots} 件喵。\n"
        "例如：1 3 2\n回复【取消】就保持原样。”"
    )
    
    await matcher.send(f"年年卷起袖子：“要重新布置【{housing_info.get('type')}】吗？屋里摆得下 {max_slots} 件喵。”")
    await asyncio.sleep(0.5)
    await matcher.send(furniture_list_text)
    await asyncio.sleep(0.5)
    await matcher.send(instruction_text)

    # 保存状态，等待用户回复
    state["step"] = "arrange_furniture"
    state["owned_furniture"] = owned_furniture
    state["max_slots"] = max_slots

@place_furniture_matcher.receive()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    """
    增处理器
    负责接收并处理用户输入的家具排列顺序。
    """
    user_id = str(event.user_id)
    user_choice = event.get_plaintext().strip()
    step = state.get("step")

    # 忽略不属于当前会话流程的回复。
    if step != 'arrange_furniture':
        return

    if user_choice.lower() in ["取消", "cancel"]:
        await matcher.finish("年年把卷起的地毯放回去：“好吧，先保持原样喵。”")
        return

    # 输入验证
    owned_furniture = state['owned_furniture']
    max_slots = state['max_slots']
    
    try:
        selected_indices = [int(i) - 1 for i in user_choice.split()] # 转为0-based索引
    except ValueError:
        await matcher.reject("年年盯着纸条看了半天：“只写编号喵，比如 1 3 2。”")
        return
        
    if len(selected_indices) > max_slots:
        await matcher.reject(f"年年掰着爪子数了一遍：“屋里最多摆 {max_slots} 件，这张纸条写得太多啦。”")
        return

    if not all(0 <= i < len(owned_furniture) for i in selected_indices):
        await matcher.reject("年年摇摇头：“有个编号没对上，检查一下再写喵。”")
        return
        
    if len(set(selected_indices)) != len(selected_indices):
        await matcher.reject("年年用爪尖点住重复的数字：“同一件不能同时摆两个位置，重新写喵。”")
        return

    # 重排家具列表
    selected_furniture = [owned_furniture[i] for i in selected_indices]
    remaining_furniture = [item for i, item in enumerate(owned_furniture) if i not in selected_indices]
    new_furniture_order = selected_furniture + remaining_furniture
    
    # 更新数据库
    user = get_or_create_user(user_id)
    housing_info = user.get('housing', {})
    housing_info['furniture'] = new_furniture_order

    # 立即重新计算并更新舒适度
    active_furniture = get_active_furniture(housing_info)
    recalculated_comfort = _calculate_home_comfort(housing_info)
    housing_info['comfort_level'] = recalculated_comfort
    
    update_user_assets_hybrid(user_id, {'housing': housing_info})
    
    # 发送最终确认信息
    # 使用 Counter 来优雅地处理同名家具的显示
    active_counts = Counter(active_furniture)
    inactive_counts = Counter(new_furniture_order[max_slots:])

    active_list_str = "\n".join([f"  【{name}】×{count}" for name, count in active_counts.items()]) if active_counts else "  空着"
    inactive_list_str = "\n".join([f"  【{name}】×{count}" for name, count in inactive_counts.items()]) if inactive_counts else "  空着"
    
    final_message = (
        "年年拍拍沾灰的爪子：“当当——摆好啦！”\n"
        f"🏠 屋里：\n{active_list_str}\n\n"
        f"📦 柜子里：\n{inactive_list_str}\n\n"
        f"📊 屋里暖意：{recalculated_comfort}"
    )
    
    await matcher.finish(final_message)

# 设指令: /收纳家具
store_furniture_matcher = on_command("收纳家具", aliases={"撤走家具", "收起家具"}, priority=5, block=True)

@store_furniture_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    item_to_store = args.extract_plain_text().strip()

    if not item_to_store:
        await matcher.finish("你想收纳哪件家具呀？请输入 `/收纳家具 [家具名称]` 哦。")
        return

    user = get_or_create_user(user_id)
    housing_info = user.get('housing', {})

    if not housing_info or not housing_info.get('type'):
        await matcher.finish("我们还没有家呢，哪里有家具可以收纳呀！")
        return

    owned_furniture = housing_info.get('furniture', [])

    if item_to_store not in owned_furniture:
        await matcher.finish(f"“咦？我们家里好像没有摆放【{item_to_store}】哦？”年年找了一圈说道。")
        return

    # 执行收纳：从家园移除，加入背包
    owned_furniture.remove(item_to_store)
    housing_info['furniture'] = owned_furniture
    
    inventory = user.get('inventory', [])
    inventory.append(item_to_store)
    
    # 重新计算舒适度
    max_slots = housing_info.get('max_furniture_slots', 0)
    active_furniture = get_active_furniture(housing_info)
    recalculated_comfort = _calculate_home_comfort(housing_info)
    housing_info['comfort_level'] = recalculated_comfort

    # 更新数据库
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'housing': housing_info
    })

    await matcher.finish(MessageSegment.at(user_id) + f"你和年年一起把【{item_to_store}】仔细打包好，收进了背包里。\n“呼，这样家里就腾出地方啦！”年年拍了拍手说。\n（当前家具槽位: {len(owned_furniture)}/{max_slots}，生效舒适度: {recalculated_comfort}🌟）")


@scheduler.scheduled_job("cron", hour=5, minute=5, id="daily_furniture_income")
async def daily_furniture_income():
    print("[家园系统] 开始每日家具与舒适度收益结算...")
    all_users = get_all_users_data()
    today_str = str(datetime.date.today())
    bot = nonebot.get_bot()

    for user_data in all_users:
        user_id = user_data['id']
        housing_info = user_data.get('housing', {})
        
# 房屋查封期间暂停家具收益结算。
        if not housing_info.get('type') or housing_info.get('last_furniture_income_date') == today_str or housing_info.get('is_seized'):
            continue

        # 步骤一：只获取“生效中”的家具
        owned_furniture = housing_info.get('furniture', [])
        max_slots = housing_info.get('max_furniture_slots', 0)
        active_furniture = get_active_furniture(housing_info)
        
        if len(owned_furniture) > len(active_furniture):
            print(f"[家园系统|收益结算] 用户 {user_id} 有 {len(owned_furniture) - len(active_furniture)} 件家具因空间不足在此次结算中被禁用。")

        # 步骤二：基于“生效中”的家具列表来计算所有收益
        inventory = user_data.get('inventory', [])
        total_income = 0
        income_sources = []
        item_sources = []
        achieved_zhaocai = False
        visitor_notice = ""

        # 招财猫收益
        if "招财猫摆件" in active_furniture: # 使用 active_furniture
            furniture_details = FURNITURE_CATALOG["招财猫摆件"]
            if "effect" in furniture_details and furniture_details["effect"]["type"] == "daily_income":
                income_range = furniture_details["effect"]["value"]
                income = random.randint(income_range[0], income_range[1])
                total_income += income
                income_sources.append(f"【招财猫摆件】为你吸引来了 {income} 条")
                if "招财进宝" not in user_data.get('achievements', []):
                    pending_achievements = housing_info.get('pending_achievements', [])
                    if "招财进宝" not in pending_achievements:
                        pending_achievements.append("招财进宝")
                        housing_info['pending_achievements'] = pending_achievements
                        achieved_zhaocai = True

        # 星之泪喷泉收益
        if "星之泪喷泉" in active_furniture: # 使用 active_furniture
            fountain_details = FURNITURE_CATALOG["星之泪喷泉"]
            if "effect" in fountain_details and fountain_details["effect"]["type"] == "daily_item":
                item_name = fountain_details["effect"]["item_name"]
                quantity = fountain_details["effect"]["quantity"]
                for _ in range(quantity):
                    inventory.append(item_name)
                produce_item(item_name, quantity)
                item_sources.append(f"【星之泪喷泉】静静流淌，为你凝聚了【{item_name}】x{quantity}")

        infusion_levels = dict(housing_info.get("furniture_infusions") or {})
        if (
            "自动喂食机" in active_furniture
            and int(infusion_levels.get("自动喂食机", 0)) >= 3
            and random.random() < 0.03
        ):
            inventory.append("幸运鱼饵")
            produce_item("幸运鱼饵", 1)
            item_sources.append(
                "灌注至极限的【自动喂食机】咔哒一响，偷偷吐出了【幸运鱼饵】x1"
            )
        
        set_state = home_set_bonuses(housing_info)

        # 机器人效果（不产生收益，但影响清洁度）
        robot_active = "自律清扫机器人" in active_furniture # 使用 active_furniture

        # 重新动态计算一次生效舒适度
        comfort_level = _calculate_home_comfort(housing_info)
        
        # 将最新的准确舒适度更新回用户数据
        housing_info['comfort_level'] = comfort_level

        previous_visitor = dict(housing_info.get("home_visitor") or {})
        if previous_visitor.get("date") != today_str:
            visitor_candidates = _eligible_home_visitors(
                housing_info, active_furniture, comfort_level
            )
            visitor_id = ""
            visit_chance = min(
                0.66,
                min(0.50, 0.12 + comfort_level / 500)
                + float(set_state["visitor_chance_bonus"]),
            )
            if visitor_candidates and random.random() < visit_chance:
                visitor_id = random.choice(visitor_candidates)
                visitor_notice = (
                    f"🚪 今天家里迎来访客【{HOME_VISITORS[visitor_id]['name']}】。"
                    "可使用 /家园访客 查看并互动。"
                )
                greenhouse = normalize_greenhouse(
                    user_data.get("dream_greenhouse", {})
                )
                displays = greenhouse.get("home_displays", [])
                if displays:
                    display_index = int(
                        hashlib.sha256(
                            f"{user_id}:{today_str}:greenhouse-display".encode("utf-8")
                        ).hexdigest(),
                        16,
                    ) % len(displays)
                    visitor_notice += (
                        f" 访客在【{displays[display_index]}】带回家的小景前停了很久，"
                        "年年假装擦灰，其实尾巴已经得意地翘起来了。"
                    )
            housing_info["home_visitor"] = {
                "date": today_str,
                "visitor_id": visitor_id,
                "interacted": False,
            }

        # 舒适度收益
        if comfort_level > 0:
            comfort_income = int(comfort_level * random.uniform(2, 3))
            if comfort_income > 0:
                total_income += comfort_income
                income_sources.append(f"温馨的家(生效舒适度{comfort_level}🌟)让你和年年充满了干劲，带来了 {comfort_income} 条")

        # 清洁度下降
        if housing_info.get('cleanliness', 100) > 0:
            daily_mess = random.randint(5, 10)
            cleanliness_multiplier = float(set_state["cleanliness_multiplier"])
            if robot_active: # 使用上面计算出的布尔值
                cleanliness_multiplier = min(cleanliness_multiplier, 0.5)
            daily_mess = max(1, int(daily_mess * cleanliness_multiplier))
            housing_info['cleanliness'] = max(0, housing_info.get('cleanliness', 100) - daily_mess)

        # 步骤三: 根据计算结果, 更新内存中的 user_data 和 housing_info
        
        group_id = user_data.get('last_gameplay_group_id')
        if active_stargazing_effect(
            housing_info, "home_income", today=today_str
        ):
            total_income = int(total_income * 1.10)
            income_sources.append("【归巢星灯】让今日家园总收益额外提高了10%")
        if group_id:
            total_income = int(total_income * float(get_group_blessing_effect(
                str(group_id), "home_income_multiplier", 1.0
            )))
        if total_income > 0:
            produce_item("小鱼干", total_income)
            user_data['fish_count'] = user_data.get('fish_count', 0) + total_income

        housing_info['last_furniture_income_date'] = today_str

        # 生成待办报告 (仅当有收益时)
        if income_sources or item_sources:
            report_parts = ["\n\n--- 每日家园简报 ---"]
            income_details = "、".join(income_sources)
            item_details = "、".join(item_sources)

            report_parts.append("昨晚你不在家的时候，我们的小家也在努力为你赚小鱼干哦！")
            if income_details:
                report_parts.append(f"✨ {income_details}小鱼干！")
            if item_details:
                report_parts.append(f"🎁 {item_details}！")
            if visitor_notice:
                report_parts.append(visitor_notice)
            if total_income > 0:
                report_parts.append(f"\n共计 {total_income} 条小鱼干已悄悄溜进你的口袋！")
            report_parts.append("\n年年说这是她向猫神大人祈祷来的福气哦！")
            report_parts.append("--------------------")
            report_message = "\n".join(report_parts)

            if achieved_zhaocai:
                report_message += "\n(年年感觉，在招财猫微笑的时候，好像有什么特别的好运也一起降临了...下次回家时看看成就手册吧！)"
            
            housing_info['pending_daily_report'] = report_message
            print(f"[家园系统] 用户 {user_id} 的每日报告已生成并储存。")
        
        # 步骤4: 执行唯一、最终的数据库写入操作
        final_update_payload = {
            'fish_count': user_data['fish_count'], # 最新的小鱼干数量
            'inventory': inventory,               # 最新的背包 (可能含有星尘)
            'housing': housing_info               # 最新的家园信息 (包含所有变化)
        }
        update_user_assets_hybrid(user_id, final_update_payload)

        try:
            record_greenhouse_source_progress(
                user_id,
                "home_daily",
                event_key=f"home-daily:{today_str}",
            )
        except Exception as error:
            print(f"[梦境温室联动] 家园日结来客记录失败: {error}")
        
        if total_income > 0 or item_sources:
             print(f"[家园系统] 用户 {user_id} 从家园获得了 {total_income} 小鱼干和一些物品。数据已更新。")

    print("[家园系统] 每日家园收益结算完成。")



from nonebot.permission import SUPERUSER
from nonebot.adapters.onebot.v11 import MessageEvent # 确保顶部已导入

review_house_matcher = on_command(
    "审查房屋", 
    aliases={"标记房屋审查"}, 
    priority=2, 
    block=True, 
    permission=SUPERUSER # 仅超级用户可使用。
)

@review_house_matcher.handle()
async def _(bot: Bot, event: MessageEvent, matcher: Matcher, args: Message = CommandArg()):
    """
    将指定用户的房屋标记为待审查，并记录应退还资产；仅管理员可用。
    """
    params = args.extract_plain_text().strip().split()
    
    if len(params) != 3:
        await matcher.finish(
            "指令格式不正确！\n"
            "格式: /审查房屋 [QQ号] [道具公允价] [旧房折旧价]\n"
            "示例: /审查房屋 12345678 3000 1400"
        )
        return

    user_id_to_review, item_value_str, trade_in_value_str = params

    if not (user_id_to_review.isdigit() and item_value_str.isdigit() and trade_in_value_str.isdigit()):
        await matcher.finish("所有参数都必须是数字哦！请检查后重试。")
        return

    user_to_review = get_or_create_user(user_id_to_review)
    housing_info = user_to_review.get('housing', {})

    if not housing_info or not housing_info.get('type'):
        await matcher.finish(f"（年年悄悄告诉你：用户 {user_id_to_review} 还没有房子，无法进行审查。）")
        return
        
    if housing_info.get('under_review'):
        await matcher.finish(f"（年年悄悄告诉你：用户 {user_id_to_review} 的房屋已被标记，无需重复操作。）")
        return

    # 核心操作：设置审查标记，并存入退款所需的数据
    housing_info['under_review'] = True
    housing_info['review_refund_item'] = int(item_value_str)
    housing_info['review_refund_trade_in'] = int(trade_in_value_str)
    
    update_user_assets_hybrid(user_id_to_review, {'housing': housing_info})
    
    await matcher.finish(
        f"指令已执行！\n"
        f"用户 {user_id_to_review} 的房产已被标记为【待审查】。\n"
        f"回收时将退还：道具公允价({item_value_str}) + 旧房折旧({trade_in_value_str}) - 手续费"
    )



# 指令: /修理房屋
repair_house_matcher = on_command("修理房屋", aliases={"修复家园"}, priority=5, block=True)

@repair_house_matcher.handle()
@log_item_stats # 修理需要花费小鱼干，所以要用经济系统来记录消耗。
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    """处理损坏房屋的修理。"""
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = user.get('housing')

    # 1. 检查房屋是否存在且真的损坏了
    if not housing_info or not housing_info.get('type'):
        await matcher.finish("我们还没有家呢，自然也就不需要修理啦！")
        return
        
    if not housing_info.get('is_damaged'):
        await matcher.finish("“我们的家现在很完好哦，不需要修理！”年年满意地拍了拍墙壁说。")
        return

    # 2. 获取维修费用并检查玩家余额
    repair_cost = housing_info.get('repair_cost', 99999) # 如果费用数据丢失，给个大数字防止意外。
    if user['fish_count'] < repair_cost:
        await matcher.finish(
            f"“呜...想要把家修好，但是小鱼干不够了...”年年失落地坐在废墟里，"
            f"“修理需要 {repair_cost} 条小鱼干，我们还差 {repair_cost - user['fish_count']} 条呢...”"
        )
        return

    # 3. 执行修理
    # 调用 consume_item 来正确记录小鱼干的消耗。
    consume_item("小鱼干", repair_cost)
    
    # 更新玩家数据。
    new_fish_count = user['fish_count'] - repair_cost
    housing_info['is_damaged'] = False
    housing_info['repair_cost'] = 0
    # 修理好家园是一件能增进感情的好事！
    new_favor = user['favorability'] + 10

    # 将所有变动一次性写入数据库。
    update_user_assets_hybrid(user_id, {
        'fish_count': new_fish_count,
        'housing': housing_info,
        'favorability': new_favor
    })
    
    # 4. 发送成功消息
    # 温馨的、充满成就感的文本，让玩家觉得这笔钱花得值！
    await matcher.send(
        MessageSegment.at(user_id) +
        f"你花费了 {repair_cost} 条小鱼干，购买了最好的工具和材料，和年年一起开始修复你们的家！"
    )
    await asyncio.sleep(2)
    await matcher.send(
        "你负责修补墙壁和家具，年年则用她的小爪子把歪掉的画扶正，还哼着歌为你加油打气！"
    )
    await asyncio.sleep(2)
    await matcher.finish(
        "在你们的共同努力下，家园很快就恢复了原样，甚至比以前更加温馨了！\n"
        "“太好啦！我们的家又回来啦！”年年开心地扑进你怀里蹭了蹭。\n"
        "【家园已修复！】【你们的羁绊加深了，好感度+10】"
    )


# 指令：/装修房屋
renovate_home_matcher = on_command("装修房屋", aliases={"装修"}, priority=5, block=True)

@renovate_home_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    """
    处理房屋内部装修的入口，展示本次装修信息并等待确认。
    """
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = user.get('housing', {})

    if not housing_info or not housing_info.get('type'):
        await matcher.finish("我们还没有家呢，得先有一个家才能装修呀！")
        return
        
    house_type = housing_info['type']
    house_details = HOUSING_CATALOG.get(house_type)

    if not house_details or "max_renovation_level" not in house_details:
        await matcher.finish("“呜...”年年绕着房子看了一圈，“这栋房子好像没有设计图纸，没法再装修了喵。”")
        return

    current_reno_level = housing_info.get('renovation_level', 0)
    max_reno_level = house_details['max_renovation_level']

    if current_reno_level >= max_reno_level:
        await matcher.finish(f"“我们的【{house_type}】已经装修到顶级（Lv.{current_reno_level}）啦！已经非常完美了！”年年满意地拍了拍墙壁。")
        return
        
    next_reno_level = current_reno_level + 1
    reno_cost_info = house_details['renovation_costs'].get(next_reno_level)
    reno_unlock_info = house_details['renovation_unlocks'].get(next_reno_level)

    if not reno_cost_info or not reno_unlock_info:
        print(
            f"[家园装修] {house_type} 缺少 Lv.{next_reno_level} "
            "renovation_costs 或 renovation_unlocks 配置"
        )
        await matcher.finish(
            "年年抱着卷尺绕了两圈，最后从墙缝里抽出半张被虫蛀坏的图纸。"
            "“这一页看不清了喵……今天先别动工，材料也都好好留在背包里。”"
        )
        return

    # 构建材料清单文本
    materials_list = [f"  - 【{name}】x{qty}" for name, qty in reno_cost_info['materials'].items()]
    materials_text = "\n".join(materials_list)
    new_slots = housing_info.get('max_furniture_slots', 0) + reno_unlock_info['slots_increase']

# 给冰冷的代码加上年年喜欢的翻译字典喵！
    function_translations = {
        "stargazing": "星语阁",
        "forest_resonance_buff": "森林共鸣",
        "gardening": "猫猫菜园",
        "home_efficiency_buff": "节能改造",
        "milk_spa": "牛奶浴",
        "party_king_buff": "派对之王",
        "charting_room": "海图绘制室",
        "lighthouse_guidance_buff": "灯塔指引",
        "combat_simulation": "全息战斗模拟室",
        "warp_drive_buff": "曲率引擎",
        "oracle_altar": "神谕祭坛",
        "divine_blessing_buff": "神之加冕",
        "pet_infirmary": "药草暖房",
        "herbal_double_batch": "湖风药锅",
        "cloud_conservatory_buff": "云土丰收",
        "rift_waystation_buff": "归航灯火",
    }
    
    func_id = reno_unlock_info['function']
    display_func_name = function_translations.get(func_id, func_id) if func_id else "无"
    
    
    preview_message = (
        f"“哼哼，要开始我们【{house_type}】的装修计划了吗？”年年拿出了一张设计图！\n"
        f"--- 🛠️ 房屋装修预览 (Lv.{current_reno_level} -> Lv.{next_reno_level}) ---\n"
        f"▷ 本次装修需要:\n"
        f"  - 小鱼干: {reno_cost_info['fish']} 条\n"
        f"{materials_text}\n"
        f"--------------------\n"
        f"▷ 装修后效果:\n"
        f"  - 最大家具槽位: {housing_info.get('max_furniture_slots', 0)} -> {new_slots}\n"
        f"  - 解锁新功能: {'无' if display_func_name == '无' else '【' + display_func_name + '】'}\n\n"
        f"“如果没问题，就回复【确认装修】来开工吧！”"
    )

    state["step"] = "confirm_renovation"
    state["reno_cost_info"] = reno_cost_info
    state["reno_unlock_info"] = reno_unlock_info
    state["next_reno_level"] = next_reno_level
    await matcher.send(preview_message)


@renovate_home_matcher.receive()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    """
    处理用户的装修确认。
    """
    user_id = str(event.user_id)
    user_choice = event.get_plaintext().strip()
    
    if state.get("step") == "confirm_renovation" and user_choice == "确认装修":
        user = get_or_create_user(user_id)
        housing_info = user.get('housing', {})
        reno_cost_info = state["reno_cost_info"]
        reno_unlock_info = state["reno_unlock_info"]
        next_reno_level = state["next_reno_level"]

        # 再次检查资源
        if user['fish_count'] < reno_cost_info['fish']:
            await matcher.finish("呜...你的小鱼干不够支付装修款了。")
            return
            
        inventory = user.get('inventory', [])
        inventory_counts = Counter(inventory)
        missing_materials = []
        for material, required_count in reno_cost_info['materials'].items():
            if inventory_counts.get(material, 0) < required_count:
                missing_materials.append(f"【{material}】x{required_count - inventory_counts.get(material, 0)}")

        if missing_materials:
            await matcher.finish(f"材料不足！我们还缺少：{'、'.join(missing_materials)}。装修暂停了！")
            return
            
        # 执行装修
        # 1. 消耗资源
        consume_item("小鱼干", reno_cost_info['fish'])
        user['fish_count'] -= reno_cost_info['fish']
        
        for material, required_count in reno_cost_info['materials'].items():
            consume_item(material, required_count)
            for _ in range(required_count):
                inventory.remove(material)
        
        # 2. 更新家园数据
        housing_info['renovation_level'] = next_reno_level
        housing_info['max_furniture_slots'] += reno_unlock_info['slots_increase']
        if reno_unlock_info['function']:
            unlocked = housing_info.get('unlocked_functions', [])
            if reno_unlock_info['function'] not in unlocked:
                unlocked.append(reno_unlock_info['function'])
            housing_info['unlocked_functions'] = unlocked

        # 3. 写入数据库
        update_user_assets_hybrid(user_id, {
            'fish_count': user['fish_count'],
            'inventory': inventory,
            'housing': housing_info
        })
        
        # 4. 记录家园回忆
        user_name = event.sender.card or event.sender.nickname
        house_type = housing_info.get('type')
        memory = (f"叮叮当当...今天我和 {user_name} 一起把我们的【{house_type}】装修到了Lv.{next_reno_level}！"
                  f"看着我们的家一点点变得更好，心里就充满了力量！")
        add_home_memory(user_id, memory)

        await matcher.finish(MessageSegment.at(user_id) + "装修完成！\n你和年年一起努力，成功让家园变得更好了！快用「/我的家园」看看新变化吧！")
    else:
        await matcher.finish("操作已取消。年年把设计图纸收起来了，下次再来吧！")


# 设指令: /泡温泉
milk_spa_matcher = on_command("泡温泉", aliases={"牛奶浴"}, priority=5, block=True)

@milk_spa_matcher.handle()
@log_item_stats # 因为泡温泉可能需要花费小鱼干，所以用经济系统记录。
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_info = user.get('housing', {})

    # 1. 前置检查：是否解锁了该功能
    unlocked_functions = housing_info.get('unlocked_functions', [])
    if "milk_spa" not in unlocked_functions:
        await matcher.finish("“咦？我们家好像没有温泉呀？”年年歪着头说，“听说把【豪华别墅】好好装修一下，就能拥有最棒的牛奶温泉了！”")
        return
    
    # 2. 冷却检查：每天只能泡一次
    today_str = str(datetime.date.today())
    if housing_info.get('last_spa_date') == today_str:
        await matcher.finish("“温泉虽好，可不能贪多哦！”年年拦住了你，“今天已经泡过一次啦，再泡下去皮都要皱了！明天再来吧！”")
        return

    # 3. 费用检查
    cost = 50 # 每次消耗50小鱼干作为牛奶和维护费
    if user['fish_count'] < cost:
        await matcher.finish(f"“呜...想要泡温泉，但是买牛奶的小鱼干不够了...”年年失落地说，“还差 {cost - user['fish_count']} 条呢。”")
        return
    
    # 4. 执行效果
    consume_item("小鱼干", cost)
    user['fish_count'] -= cost
    
    vigor_to_restore = 50
    # 不能超过活力上限100
    new_vigor = min(100, housing_info.get('home_vigor', 0) + vigor_to_restore)
    vigor_restored = new_vigor - housing_info.get('home_vigor', 0)
    
    housing_info['home_vigor'] = new_vigor
    housing_info['last_spa_date'] = today_str # 记录使用日期

    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'housing': housing_info
    })

    await grant_achievement(bot, event, user_id, "奢华的泡泡浴")

    # 5. 发送充满幸福感的反馈
    await matcher.send(
        MessageSegment.at(user_id) +
        f"你花费了 {cost} 条小鱼干，和年年一起跳进了恒温牛奶温泉！"
    )
    await asyncio.sleep(2)
    await matcher.finish(
        "温暖丝滑的牛奶没过你的肩膀，空气中弥漫着香甜的气息。年年惬意地漂浮在你身边，尾巴尖在水面上轻轻晃动。\n"
        "“哈——舒服得快要融化了喵...”\n"
        f"【你们的疲劳一扫而空，家园活力恢复了 {vigor_restored} 点！】"
    )


# ---
# 防钻空子版地精商会房贷系统
# ---

mortgage_matcher = on_command("申请房贷", aliases={"借房贷", "黑心房贷", "房贷"}, priority=5, block=True)

@mortgage_matcher.handle()
@log_item_stats
async def handle_mortgage(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_data = user.get('housing', {})
    mortgage_data = housing_data.get('mortgage', {})
    arg = args.extract_plain_text().strip()

    if not housing_data or not housing_data.get('type'):
        await matcher.finish(
            "（年年歪了歪头）\n"
            "“欸？你连房子都还没有买呢，拿什么去抵押呀？时空地精商会可不会把钱借给流浪汉哦！”"
        )
        return

    if mortgage_data.get('principal', 0) > 0:
        await matcher.finish(
            "（年年用力拉住了你的衣角）\n"
            "“大笨蛋！你身上已经背着地精商会的高额房贷了！先把旧的还清，不然他们会把你的家具全搬空的！”"
        )
        return

    # 风控：基于房产折旧价值计算额度
    house_type = housing_data['type']
    house_details = HOUSING_CATALOG.get(house_type, {})
    # 银行只认房子的残值 (trade_in_value)，而且非常黑心，最多只借出残值的 70%
    trade_in_value = house_details.get('trade_in_value', 0)
    max_loan_limit = int(trade_in_value * 0.7)

    if not arg or not arg.isdigit() or int(arg) <= 0:
        await matcher.finish(
            f"【时空地精房地产公告】\n"
            f"“桀桀桀...需要资金周转？只要你有房产抵押，本商会即刻放款！\n"
            f"▶ 经评估，您当前房产【{house_type}】的最高可贷额度为：【{max_loan_limit}】条小鱼干。\n"
            f"▶ 警告：利息固定为【50%】，限期【14天】内还清。逾期将直接没收您的房屋抵债！”\n\n"
            f"请使用 `/申请房贷 [金额]` 来办理。（年年在一旁瑟瑟发抖：“这利息太黑了！你真的要借吗...”）"
        )
        return
    
    principal = int(arg)

    if principal > max_loan_limit:
        await matcher.finish(
            f"【时空地精商会柜台】\n"
            f"“砰！”地精把你的申请表摔在桌上。\n"
            f"“桀桀桀！就凭你这破【{house_type}】也想贷出【{principal}】条小鱼干？我们这是正规高利贷，不搞慈善！你的房子最多只能抵押出【{max_loan_limit}】条小鱼干，填好了再来！”"
        )
        return
    # 风控模型结束

    interest = int(principal * 0.15) # 15%高利息
    total_due = principal + interest
    due_date_ts = time.time() + (14 * 86400) # 14天超短期限
    
    # 房贷放款入口袋
    user['fish_count'] += principal
    produce_item("小鱼干", principal)

    # 记录房贷
    housing_data['mortgage'] = {
        "principal": principal,
        "interest": interest,
        "due_date": due_date_ts,
        "is_defaulted": False
    }
    
    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'housing': housing_data
    })
    
    due_date_str = datetime.datetime.fromtimestamp(due_date_ts).strftime("%Y-%m-%d")
    
    await matcher.finish(
        f"【地精商会契约签订】\n"
        f"“桀桀，感谢光临！【{principal}】条小鱼干已发放。请务必在【{due_date_str}】前连本带利归还【{total_due}】条小鱼干！逾期收房，绝不通融！”\n\n"
        f"（年年在一旁看着那份长长的、写满不平等条约的抵押合同，急得直跺脚：“呜...你这个大笨蛋！以后每天都要拼命打工给地精还钱了啦！”）"
    )


# 偿还房贷指令
repay_mortgage_matcher = on_command("偿还房贷", aliases={"还房贷"}, priority=5, block=True)

@repay_mortgage_matcher.handle()
@log_item_stats
async def handle_repay_mortgage(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_data = user.get('housing', {})
    mortgage_data = housing_data.get('mortgage', {})

    if mortgage_data.get('principal', 0) == 0:
        await matcher.finish(
            "（年年白了你一眼）\n"
            "“你又没有背地精商会的房贷！突然跑去给他们送钱，是被高利贷吓出幻觉了吗？”"
        )
        return

    total_due = mortgage_data['principal'] + mortgage_data['interest']
    pocket_money = user.get('fish_count', 0)
    bank_balance = user.get('bank_savings', {}).get('balance', 0)
    total_assets = pocket_money + bank_balance

    if total_assets < total_due:
        diff = total_due - total_assets
        await matcher.finish(
            f"【地精商会柜台】\n"
            f"“桀桀桀，不够！不够！连本带息你还差【{diff}】条小鱼干呢！我们这里概不接受分期付款，凑够了再来！”\n"
            f"（年年小声提醒你：“快去再赚点钱吧...他们可没有年年这么好说话，拖欠了是真的会赶我们流落街头的...”）"
        )
        return
    
    # 优先从银行扣，不足再从口袋扣
    amount_to_pay = total_due
    from_bank = min(amount_to_pay, bank_balance)
    user['bank_savings']['balance'] -= from_bank
    amount_to_pay -= from_bank
    
    from_pocket = min(amount_to_pay, pocket_money)
    user['fish_count'] -= from_pocket
    
    consume_item("小鱼干", total_due)

 # 清空房贷并解除查封。
    housing_data['mortgage'] = {
        "principal": 0, "interest": 0, "due_date": 0.0, "is_defaulted": False
    }
    if housing_data.get('is_seized'):
        housing_data['is_seized'] = False
    
    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'bank_savings': user['bank_savings'],
        'housing': housing_data
    })
    
    await matcher.finish(
        f"【地精商会柜台】\n"
        f"“啧...算你利索。抵押契约销毁，你可以滚了。”\n\n"
        f"（年年长舒了一口气，拍了拍小胸脯：“太好了！沉重的房贷终于还清了！那些地精商人的脸可真臭...这下我们终于能安心在自己的小房子里睡觉啦！”）"
    )


# ---
# 弃房抵债
# ---

# 弃房抵债指令
surrender_house_matcher = on_command("弃房抵债", aliases={"放弃房产", "不要房子了"}, priority=5, block=True)

@surrender_house_matcher.handle()
@log_item_stats
async def handle_surrender_house_start(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing_data = user.get('housing', {})
    mortgage_data = housing_data.get('mortgage', {})
    arg = args.extract_plain_text().strip()

    if not housing_data or not housing_data.get('type'):
        await matcher.finish("（年年歪了歪头）\n“你连房子都没有，拿什么给地精商会抵债呀？”")
        return

    if mortgage_data.get('principal', 0) == 0:
        await matcher.finish("（年年白了你一眼）\n“你又没有背地精商会的房贷！好好的房子干嘛不要了，大笨蛋！”")
        return
        
    house_type = housing_data.get('type', '未知房产')

    if arg != "确认":
        await matcher.finish(
            f"【地精商会法务部警告】\n"
            f"“桀桀桀...你确定要放弃你的【{house_type}】来抵消所有债务吗？\n"
            f"⚠️ 警告：一旦弃房，您的房屋、以及房屋内【已放置的所有家具】将被全部没收作为惩罚！\n"
            f"如果您确定不要这套房子了，请发送「/弃房抵债 确认」。”\n"
            f"（年年紧紧抓着你的衣角，似乎很舍不得...）"
        )
        return

    # 确认弃房后清空房屋和房贷数据。
    user['housing'] = {} # 收回房屋。
    
    # 写入沉痛的回忆
    user_name = event.sender.card or event.sender.nickname
    memory_text = f"今天，{user_name} 决定放弃我们的【{house_type}】来抵偿地精商会的债务。房子没了，连带里面的家具都被商会搬空了。虽然很伤心，但至少我们不再背负沉重的债务了。从头再来吧！"
    add_home_memory(user_id, memory_text)
    
    update_user_assets_hybrid(user_id, {
        'housing': user['housing']
    })
    
    await matcher.finish(
        f"【地精商会强制收回】\n"
        f"“契约成立！这套【{house_type}】现在归我们了！你们的债务一笔勾销！”\n\n"
        f"（年年红着眼眶，默默地拉着你走出了大门，看着地精们无情地给房子贴上封条...）\n"
        f"“没关系的...只要我们在一起，总会再有新的家的。只是这次，绝对不能再借高利贷了哦...”\n"
        f"【惩罚已生效：你的房产及屋内家具已被彻底没收，房贷已清零】"
    )

# ---



# 定时任务：每日强制清算房贷
# 将任务设置在每天早晨9点35分，避开常规银行利息结算
from common.config import GROUPS_FOR_BROADCAST

@scheduler.scheduled_job("cron", hour=9, minute=35, id="check_mortgage_defaults")
async def check_mortgage_defaults():
    print("[家园系统] 开始每日例行地精商会房贷违约检查...")
    try:
        bot = nonebot.get_bot()
    except Exception as e:
        print(f"[家园系统] 获取机器人实例失败: {e}")
        return

    all_users = get_all_users_data()
    for user_data in all_users:
        user_id = user_data['id']
        # 上一个玩家的广播可能发生 await；处理下一个玩家前必须重新读取，
        # 防止用定时任务开始时的旧快照覆盖期间发生的正常指令资产变更。
        user_data = get_or_create_user(user_id)
        housing_data = user_data.get('housing', {})
        mortgage_data = housing_data.get('mortgage', {})

        # 如果有房贷，且尚未被查封，且时间已经逾期
        if mortgage_data.get('principal', 0) > 0 and not mortgage_data.get('is_defaulted', False):
            if time.time() > mortgage_data.get('due_date', 0):
                
                house_type = housing_data.get('type', '未知房产')
                
# 温和清算核心：不销毁房屋，清空资产抵债，房屋进入查封状态
                pocket_money = user_data.get('fish_count', 0)
                bank_balance = user_data.get('bank_savings', {}).get('balance', 0)
                total_assets = pocket_money + bank_balance
                total_due = mortgage_data['principal'] + mortgage_data['interest']
                
                # 强制清空玩家所有资金
                user_data['fish_count'] = 0
                if 'bank_savings' in user_data:
                    user_data['bank_savings']['balance'] = 0
                
                # 剩余债务挂在玩家头上，利息转为滞纳金，并查封房屋
                remaining_debt = total_due - total_assets if total_due > total_assets else int(total_due * 0.1)
                remaining_debt = max(10, remaining_debt) # 兜底防止出现负数或0
                
                housing_data['mortgage']['principal'] = remaining_debt
                housing_data['mortgage']['interest'] = int(remaining_debt * 0.20) # 生成20%的滞纳金
                housing_data['mortgage']['is_defaulted'] = True
                housing_data['is_seized'] = True # 房屋状态置为查封

                # 写入沉痛但充满希望的家园回忆
                memory_text = "今天，地精商会的执行队破门而入...因为还不上沉重的房贷，我们的家被贴上了查封的封条。所有的存款都被搜刮一空了。但是...只要房子还在，我们总有一天能把它赎回来！两脚兽，你要努力打工呀！"
                
                # 更新数据库
                update_user_assets_hybrid(user_id, {
                    'fish_count': user_data['fish_count'],
                    'bank_savings': user_data.get('bank_savings', {}),
                    'housing': housing_data
                })
                add_home_memory(user_id, memory_text)

                await grant_achievement(bot, None, user_id, "流落街头")

                # 向各群广播警示。
                try:
                    user_info = await bot.get_stranger_info(user_id=int(user_id))
                    nickname = user_info.get('nickname', user_id)
                except Exception:
                    nickname = user_id

                broadcast_msg = (
                    f"【🚨 地精商会强制查封公告 🚨】\n"
                    f"“桀桀桀！「{nickname}」的房贷已严重逾期！”\n"
                    f"地精执法队已强行清空其名下所有存款，并全面查封了【{house_type}】！在连本带利还清前，房屋将被冻结！\n\n"
                    f"（你看到年年站在贴着封条的家门外，眼眶红红的，委屈又傲娇地对你喊道：）\n"
                    f"“呜呜哇...大笨蛋！说好要给我买的小鱼干都没了，连家都被锁起来了啦...你、你必须要快点赚钱把门打开！听到了没有喵！”"
                )
