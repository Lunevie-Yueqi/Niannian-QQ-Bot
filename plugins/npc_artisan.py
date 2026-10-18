import random
import asyncio
import datetime
import time
from collections import Counter

from nonebot import on_command, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment, Message
from nonebot_plugin_apscheduler import scheduler
from common.sqlite_documents import Query

# 导入通用配置与状态
from common.config import bot_state, GROUPS_FOR_BROADCAST
from common.data_manager import db, get_or_create_user, consume_item, produce_item, log_item_stats, User, update_user_assets_hybrid
from common.data_manager import (
    update_user_assets_hybrid, get_all_users_data, get_user_by_id,
    complete_artisan_commission, discover_artisan_clue, forge_artisan_recipe,
    learn_artisan_blueprint, purchase_artisan_blueprint,
    advance_rift_lens_commission, charge_rift_lens,
    settle_omen_talisman,
    upgrade_tactical_analyzer,
)
# 导入外部系统依赖
from .achievements import grant_achievement
from .rift_data import (
    ARTISAN_FORGING_RECIPES,
    EQUIPMENT_STATS,
    TACTICAL_ANALYZER_BLUEPRINT_ITEM,
    TACTICAL_ANALYZER_UPGRADE_REQUIRED_FLOOR,
    TACTICAL_ANALYZER_UPGRADE_FISH_COST,
    TACTICAL_ANALYZER_UPGRADE_MATERIALS,
)
from .rift_omen import (
    OMEN_ARTISAN_FRAGMENT_THRESHOLD,
    OMEN_MIRROR_DURATION_SECONDS,
    is_t4_or_higher,
)

# 定义可进行锻造升级的装备列表 (T3传说, T4神话, T5天启, T6禁忌)
ARTISAN_UPGRADEABLE_ITEMS = [
    # T3
    "虚空漫游者大衣", "不屈壁垒之铠", "瞬影奇袭之服", "破邪猫铃·纯光", 
    "净化的猫爪刃 (地狱火)", "星绒守护披肩",
    # T4
    "神罚之爪·天启", "不朽龙心战铠", "星辰壁垒胸甲", "永恒盟约之证", "真理之眼",
    # T5
    "始源之喵刃·创世纪",
    # T6
    "禁忌的创世之核",
    "誓约胜利之剑"
]

# 根据等级计算锻造消耗。
def get_artisan_upgrade_cost(item_name: str, level: int) -> dict:
    """根据装备和目标等级，动态计算锻造消耗。"""
    if level > 10: return None # 最高10级

    # 1. 根据装备品阶设定基础消耗系数
    tier = EQUIPMENT_STATS.get(item_name, {}).get("tier", "")
    if "禁忌" in tier: # T6
        tier_multiplier = 3.0
    elif "天启" in tier: # T5
        tier_multiplier = 2.0
    elif "神话" in tier: # T4
        tier_multiplier = 1.5
    else: # T3
        tier_multiplier = 1.0

    # 2. 设计非线性的成长公式
    cost = {
        "fish": int(5000 * tier_multiplier * (level ** 1.7)),
        "materials": {
            # 大量
            "虚空残渣": int(80 * tier_multiplier * (level ** 1.6)),
            "破损的零件": int(100 * tier_multiplier * (level ** 1.6)),
            "机械齿轮": int(50 * tier_multiplier * (level ** 1.5)),
            "混沌之核": int(20 * tier_multiplier * (level ** 1.4)),
            # 中量
            "遗落的星辉": int(10 * tier_multiplier * (level ** 1.3)),
            # 少量
            "旧时代的齿轮": int(5 * tier_multiplier * (level ** 1.2)),
            "奇怪的矿石": int(2 * tier_multiplier * (level ** 1.15)),
            "命运的丝线": int(1 * tier_multiplier * (level ** 1.1)),
            "真·猫神的祝福": int(1 * tier_multiplier * (level ** 1.05)),
        }
    }
    # 确保最稀有的材料至少需要1个
    if level > 3 and cost["materials"]["真·猫神的祝福"] < 2:
        cost["materials"]["真·猫神的祝福"] = int(1 * tier_multiplier * (level-2))
        
    return cost

# ---
# 角色黯然工匠·辛德 & 装备强化系统
# ---

# 工匠配置
ARTISAN_APPEAR_CHANCE = 0.12  # 每次检查时，工匠出现的概率 (12%)
ARTISAN_STAY_HOURS = 3      # 工匠出现后，停留的时间 (3小时)
ARTISAN_CHECK_INTERVAL_MINUTES = 300 # 每隔多久检查一次 (5小时)

ARTISAN_COMMISSIONS = {
    "警钟回火": {
        "task_id": "boss_parts_vanguard", "min_floor": 5, "fragment_cost": 350,
        "item_costs": {"虚空残渣": 25, "破损的零件": 8}, "reputation_reward": 84,
        "story": "替辛德擦亮三件从旧路上拆下来的小工具，让炉火先认得警戒、先锋与神谕留下的痕迹。",
    },
    "逆流承压": {
        "task_id": "boss_parts_counter", "min_floor": 15, "fragment_cost": 700,
        "item_costs": {"暗影晶体": 20, "机械齿轮": 8, "混沌之核": 6}, "reputation_reward": 192,
        "story": "让一面试锻护板连续接住三次炉锤；辛德只记录真正承受下来的冲击。",
    },
    "破晓辨伤": {
        "task_id": "boss_parts_insight", "min_floor": 18, "fragment_cost": 1050,
        "item_costs": {"虚空残渣": 45, "梦境稳定剂": 3, "混沌之核": 10}, "reputation_reward": 306,
        "story": "替三枚混在梦雾里的碎片找出各自的裂口，再把看错的那一枚也完整带回来。",
    },
    "三路回火": {
        "task_id": "boss_parts_rotation", "min_floor": 21, "fragment_cost": 1400,
        "item_costs": {"暗影晶体": 50, "机械齿轮": 20, "混沌之核": 15}, "reputation_reward": 414,
        "story": "轮流照看刃口、甲片与饰坠的火色；任何一边烧过头，整炉都要重新来。",
    },
    "逐痕锻刃": {
        "task_id": "boss_parts_hunter", "min_floor": 25, "fragment_cost": 1900,
        "item_costs": {"旧时代的齿轮": 30, "遗落的星辉": 10, "混沌催化剂": 2}, "reputation_reward": 528,
        "story": "沿三道不同伤痕磨出刃路；辛德不收只会反复砍在同一处的废铁。",
    },
    "余页续火": {
        "task_id": "boss_parts_last_stand", "min_floor": 40, "fragment_cost": 2600,
        "item_costs": {"法则碎片": 2, "星辰之泪": 2, "命运的丝线": 3}, "reputation_reward": 680,
        "story": "把一页快要烧尽的旧纸从炉心里托出来；火不能替人活下去，却能多照亮一次回来的路。",
    },
    "余烬试火": {
        "task_id": "first_embers", "min_floor": 25, "fragment_cost": 800,
        "item_costs": {"旧时代的齿轮": 50}, "reputation_reward": 80,
        "story": "替辛德校准一座从旧时代废都里带出的微型熔炉。",
    },
    "星泪定型": {
        "task_id": "star_tears", "min_floor": 35, "fragment_cost": 1200,
        "item_costs": {"梦境稳定剂": 20, "星辰之泪": 2}, "reputation_reward": 100,
        "story": "让一滴本该坠落的星泪，在熔炉中保持完整的形状。",
    },
    "法则校准": {
        "task_id": "law_trial", "min_floor": 45, "fragment_cost": 1800,
        "item_costs": {"法则碎片": 3, "空白的创世页码": 1}, "reputation_reward": 140,
        "story": "修复辛德那把已经无法测量现实误差的旧标尺。",
    },
    "原初炉心": {
        "task_id": "origin_fire", "min_floor": 48, "fragment_cost": 2200,
        "item_costs": {"旧时代的齿轮": 100, "法则碎片": 5}, "reputation_reward": 160,
        "story": "从创世熔炉带回足以令旧炉心重新跳动的火种。",
    },
    "终焉留名": {
        "task_id": "final_vow", "min_floor": 50, "fragment_cost": 3000,
        "item_costs": {"空白的创世页码": 2, "星辰之泪": 8}, "reputation_reward": 220,
        "story": "在故事尽头替一个已经覆灭的故乡留下不会被抹去的名字。",
    },
}

RIFT_LENS_COMMISSION_NAME = "透镜回火"
RIFT_LENS_COMMISSION_MIN_FLOOR = 15
RIFT_LENS_COMMISSION_STAGES = (
    [
        {
            "fragment_cost": 5000,
            "item_costs": {"虚空残渣": 20, "破损的零件": 3},
        }
        for _ in range(4)
    ]
    + [
        {
            "fragment_cost": 5000,
            "item_costs": {"机械齿轮": 6},
        }
        for _ in range(4)
    ]
    + [
        {
            "fragment_cost": 5000,
            "item_costs": {"混沌之核": 20},
        }
        for _ in range(4)
    ]
)

RIFT_LENS_CHARGE_COSTS = {
    10: {
        "fragment_cost": 1500,
        "item_costs": {"虚空残渣": 20, "混沌之核": 5},
    },
    20: {
        "fragment_cost": 4000,
        "item_costs": {
            "虚空残渣": 40, "机械齿轮": 4, "混沌之核": 12,
        },
    },
    30: {
        "fragment_cost": 8000,
        "item_costs": {
            "虚空残渣": 80, "机械齿轮": 8, "混沌之核": 25,
        },
    },
    40: {
        "fragment_cost": 15000,
        "item_costs": {
            "虚空残渣": 140, "机械齿轮": 15,
            "混沌之核": 45, "混沌催化剂": 1,
        },
    },
    50: {
        "fragment_cost": 25000,
        "item_costs": {
            "虚空残渣": 220, "机械齿轮": 25,
            "混沌之核": 80, "混沌催化剂": 3,
        },
    },
}

# 装备升级配置
# 结构: "装备名": { level: {"cost": {"fish": 小鱼干, "materials": {材料: 数量}}, "success_rate": 成功率} }
UPGRADE_CONFIG = {
    "专业钓鱼竿": {
        1: {"cost": {"fish": 1000, "materials": {"旧时代的齿轮": 10, "失落科技的蓝图": 1}}, "success_rate": 1.0},
        2: {"cost": {"fish": 5000, "materials": {"旧时代的齿轮": 25, "失落科技的蓝图": 3}}, "success_rate": 1.0},
        3: {"cost": {"fish": 15000, "materials": {"旧时代的齿轮": 50, "失落科技的蓝图": 8}}, "success_rate": 1.0}
    },
    "寻宝鱼线": {
        1: {"cost": {"fish": 1000, "materials": {"旧时代的齿轮": 10, "失落科技的蓝图": 1}}, "success_rate": 1.0},
        2: {"cost": {"fish": 5000, "materials": {"旧时代的齿轮": 25, "失落科技的蓝图": 3}}, "success_rate": 1.0},
        3: {"cost": {"fish": 15000, "materials": {"旧时代的齿轮": 50, "失落科技的蓝图": 8}}, "success_rate": 1.0}
    }
}

async def despawn_artisan():
    """让工匠辛德消失并广播通知的函数。"""
    bot = get_bot()
    artisan_info = bot_state.get("artisan_cinder")
    if artisan_info and artisan_info.get("is_active"):
        print("[黯然工匠] 辛德的停留时间已到，准备离开...")
        artisan_info["is_active"] = False
        disappear_message = "（年年看着后巷空空如也的角落，小声地对你说：“那个工匠先生...又走了。他每次离开的时候，都像是在逃离什么...真希望他有一天能找到一个可以安心待着的地方，每天都有吃不完的小鱼干。”）"
        for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=disappear_message)
                await asyncio.sleep(random.uniform(2, 4))
            except Exception as e:
                print(f"[黯然工匠] 向群 {group_id} 发送离开通知失败: {e}")
        print("[黯然工匠] 离开状态更新并广播完成。")

async def spawn_and_broadcast_artisan(bot: Bot):
    """生成工匠辛德、激活状态并广播出现信息。"""
    now = datetime.datetime.now()
    artisan_info = bot_state.get("artisan_cinder")
    print("[黯然工匠] 触发工匠生成逻辑...")

    artisan_info["is_active"] = True
    artisan_info["end_time"] = now + datetime.timedelta(hours=ARTISAN_STAY_HOURS)
    
    msg = (
        "喵...！(年年突然竖起耳朵，尾巴尖紧张地小幅度摆动，她把你拉到一边小声说：)\n"
        "“嘘...那个气息...是那个沉默的工匠先生。他又出现在后巷的阴影里了...”\n"
        "“他身上...有种很悲伤的味道，像生了锈的旧铁，又像快要熄灭的火。年年有点怕，但又觉得他不是坏人...”\n\n"
        "【黯然工匠·辛德】\n"
        "“...旧时代的残响，需要被重新锻造。或者...被遗忘。”\n\n"
        "他似乎可以强化来自“旧时代”的遗物，例如【专业钓鱼竿】和【寻宝鱼线】，甚至能锻造那些与“裂隙”有关的强大信物。\n"
        f"“他、他好像只会待上 {ARTISAN_STAY_HOURS} 个小时...如果你有需要的东西，就快去找他吧。记得...多带点小鱼干，感觉他会很需要补充能量。”\n"
        "使用「/工匠」可以随时查看他的状态，使用「/请求强化 [装备名]」来升级你的装备吧！"
    )

    for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=msg)
                await asyncio.sleep(random.uniform(0.5, 1.2))
            except Exception as e:
                print(f"[黯然工匠] 向群 {group_id} 发送广播失败: {e}")
    print(f"[黯然工匠] 广播完成。")

    end_time = artisan_info.get("end_time")
    if end_time:
        if scheduler.get_job("despawn_artisan_job"):
            scheduler.remove_job("despawn_artisan_job")
        scheduler.add_job(
            despawn_artisan, 
            "date", 
            run_date=end_time, 
            id="despawn_artisan_job"
        )
        print(f"[黯然工匠] 已成功安排离开任务，预计离开时间: {end_time.strftime('%Y-%m-%d %H:%M:%S')}")

@scheduler.scheduled_job("interval", minutes=ARTISAN_CHECK_INTERVAL_MINUTES, id="artisan_spawn_check_job")
async def check_and_spawn_artisan_job():
    """由 APScheduler 调度的工匠刷新检查任务。"""
    if bot_state.get("is_sleeping", False):
        print("[工匠检查任务] 任务跳过，因为年年正在睡眠中。")
        return

    artisan_info = bot_state.get("artisan_cinder")
    if artisan_info is None:
        bot_state["artisan_cinder"] = {}
        artisan_info = bot_state["artisan_cinder"]

    if artisan_info.get("is_active"):
        end_time = artisan_info.get("end_time")
        if not isinstance(end_time, datetime.datetime) or end_time <= datetime.datetime.now():
            await despawn_artisan()
            return
        else:
            # APScheduler 的 date 任务不会跨进程保存；重启后按 SQLite
            # 中的结束时间恢复同一个任务，避免 NPC 永久卡在活跃状态。
            if scheduler.get_job("despawn_artisan_job"):
                scheduler.remove_job("despawn_artisan_job")
            scheduler.add_job(
                despawn_artisan, "date", run_date=end_time, id="despawn_artisan_job"
            )
            return
        
    PITY_THRESHOLD = 10 
    pity_counter = artisan_info.get("pity_counter", 0)

    if pity_counter >= PITY_THRESHOLD or random.random() < ARTISAN_APPEAR_CHANCE:
        print(f"[工匠检查任务] 概率命中或已达到保底({pity_counter}/{PITY_THRESHOLD})！准备召唤工匠...")
        try:
            bot = get_bot()
            await spawn_and_broadcast_artisan(bot)
            artisan_info["pity_counter"] = 0
        except Exception as e:
            print(f"[工匠检查任务] 召唤工匠时发生错误: {e}")
    else:
        artisan_info["pity_counter"] = pity_counter + 1
        print(f"[工匠检查任务] 概率未命中。保底计数: {artisan_info['pity_counter']}/{PITY_THRESHOLD}")

# 工匠查询指令
artisan_status_matcher = on_command("工匠", aliases={"辛德"}, priority=5, block=True)
@artisan_status_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    artisan_info = bot_state.get("artisan_cinder")
    if not artisan_info or not artisan_info.get("is_active"):
        await matcher.finish("“我刚刚看了一圈，没发现那个沉默的工匠先生喵。”年年摇了摇头，“也许他今天有别的事要忙吧。”")
        return

    end_time = artisan_info["end_time"]
    time_left = end_time - datetime.datetime.now()
    hours, remainder = divmod(int(time_left.total_seconds()), 3600)
    minutes, _ = divmod(remainder, 60)

    # 一个描述工匠当前状态的文本池
    artisan_scenes = [
        "一位神情黯然的工匠正在后巷的临时工坊里，用一块粗糙的布，反复擦拭着一枚早已失去光泽的【旧时代的齿轮】。",
        "辛德正对着一堆废弃的零件发呆，他的眼神空洞，仿佛透过这些冰冷的金属，看到了某个早已化为废都的故乡。",
        "工匠的熔炉正燃烧着，但他没有在工作，只是静静地凝视着火焰。年年说，她感觉那火焰的颜色...和‘裂隙’深处的很像。",
        "你看到工匠正在一张【失落科技的蓝图】上写写画画，他的眉头紧锁，似乎在试图修复一个早已无法挽回的错误。",
        "“叮...”一声轻响，辛德完成了一次完美的锻造，但他脸上没有任何喜悦，只是将滚烫的金属浸入了冷却液中，蒸汽模糊了他落寞的身影。"
    ]
    
    # 随机选择一个场景
    scene_description = random.choice(artisan_scenes)

    response = (
        f"{scene_description}\n"
        f"他似乎还会停留约 {hours}小时{minutes}分钟。\n\n"
        "“......有事吗？” 他察觉到你的视线，抬起头看了你一眼，又继续埋头于手中的工作。\n\n"
        "你可以使用「/请求强化 [装备名]」来为信物注入更强的力量。\n"
        "也可以使用「/请求锻造 [目标装备] 使用 [基础装备]」来铸造传说中的神兵。"
    )
    await matcher.finish(response)


artisan_panel_matcher = on_command("黯然锻造", aliases={"黯然工匠配方", "专属锻造"}, priority=5, block=True)


@artisan_panel_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    unlocked = set(user.get("artisan_unlocked_recipes", []))
    clues = set(user.get("artisan_discovered_clues", []))
    inventory = set(user.get("inventory", []))
    reputation = int(user.get("anran_reputation", 0))
    lines = [
        "🔥【黯然工匠·封存锻造册】",
        f"辛德声望：{reputation}",
        "年年踮起脚，替你按住那本会自己合上的黑色锻造册：",
    ]
    visible_count = 0
    sealed_count = 0
    for name, recipe in ARTISAN_FORGING_RECIPES.items():
        if name in unlocked:
            visible_count += 1
            materials = "、".join(f"{item}×{count}" for item, count in recipe["materials"].items())
            bases = "／".join(recipe["base_items"])
            lines.append(
                f"\n✅【{name}】已解锁"
                f"\n基础装备：{bases}"
                f"\n材料：{materials}｜小鱼干：{recipe['cost']}"
            )
        elif name in clues:
            visible_count += 1
            materials = "、".join(f"{item}×{count}" for item, count in recipe["materials"].items())
            lines.append(
                f"\n🔥【{name}】炉火已经认出它"
                f"\n残页留下的材料：{materials}"
                f"\n还需 {recipe['reputation_required']} 黯然声望兑换图纸，再使用「/研读黯然图纸 {name}」。"
            )
        elif recipe["page_item"] in inventory:
            visible_count += 1
            lines.append(
                "\n📄【一页尚未读懂的手记】"
                f"\n背包中的【{recipe['page_item']}】正与这一页封蜡互相共鸣。"
                "\n使用「/阅读黯然残页」让辛德辨认它。"
            )
        else:
            sealed_count += 1
    if not visible_count:
        lines.append(
            "\n册页被炉灰粘在一起，辛德没有伸手去揭。"
            "\n“等它自己从裂隙里找到你。”他只说了这一句。"
        )
    elif sealed_count:
        lines.append(
            "\n余下的纸页仍压在封蜡下面，连年年的爪尖也拨不开。"
        )
    lines.append(
        "\n\n可用指令：/黯然委托｜/阅读黯然残页｜"
        "/兑换黯然图纸 装备名｜/研读黯然图纸 装备名"
    )
    await matcher.finish("\n".join(lines))


artisan_commission_matcher = on_command("黯然委托", aliases={"工匠委托"}, priority=5, block=True)


def _lens_cost_text(cost: dict) -> str:
    pieces = [f"裂隙碎片×{int(cost['fragment_cost'])}"]
    pieces.extend(
        f"{item_name}×{count}"
        for item_name, count in cost["item_costs"].items()
    )
    return "、".join(pieces)


def _omen_mirror_notice(result: dict, user_id: str) -> str:
    heat = result.get("omen_heat") if isinstance(result, dict) else None
    if (
        not isinstance(heat, dict)
        or not heat.get("threshold_reached")
        or str(user_id) not in set(map(str, heat.get("granted_users", [])))
    ):
        return ""
    return (
        "\n\n辛德往炉火里添了一把旧时代的齿轮，火光将他的影子拉得很长。"
        "\n“黄昏的界限模糊了。”"
        "\n他抬起那面被烟熏黑的小镜。镜中没有你们的倒影，只有几双彼此追逐的眼睛。"
        "\n“【黯然的观星镜】。”辛德擦去镜背的炉灰，“它只替你照亮一次路。”"
        "\n“今晚，裂隙里的东西会先找到彼此。”"
        "\n年年的耳朵轻轻一抖，嘴上还逞强地哼了一声，却把你的手攥得更紧："
        "\n“那就让它们闹。本小姐会把最后还站着的那个揍趴下……不过，你不许离我太远。”"
    )


@artisan_commission_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    completed = set(user.get("artisan_completed_tasks", []))
    response = [
        "📜【辛德没有寄出的委托单】",
        f"当前黯然声望：{int(user.get('anran_reputation', 0))}",
    ]
    reached_floor = int(user.get("rift_floor", 0))
    visible_tasks = [
        (name, task)
        for name, task in ARTISAN_COMMISSIONS.items()
        if task["task_id"] in completed or reached_floor >= int(task["min_floor"])
    ]
    for name, task in visible_tasks:
        mark = "✅ 已完成" if task["task_id"] in completed else "⬛ 未完成"
        items = "、".join(f"{item}×{count}" for item, count in task["item_costs"].items())
        response.append(
            f"\n{mark}｜{name}｜需抵达裂隙{task['min_floor']}层"
            f"\n提交：裂隙碎片×{task['fragment_cost']}、{items}"
            f"\n回报：黯然声望+{task['reputation_reward']}"
            f"\n“{task['story']}”"
        )
    if visible_tasks:
        response.append("\n使用「/提交黯然委托 委托名」。辛德会在炉火熄灭前清点好每一样东西。")
    else:
        response.append(
            "\n辛德把空白的纸重新折好：“你走过的裂隙还太浅。"
            "等炉火真正需要你时，字会自己浮出来。”"
        )
    inventory = set(user.get("inventory", []))
    if "裂隙透视镜" in inventory:
        lens_progress = dict(user.get("rift_lens_commission", {}))
        progress = min(
            len(RIFT_LENS_COMMISSION_STAGES),
            max(0, int(lens_progress.get("progress", 0))),
        )
        if user.get("rift_lens_upgraded", False):
            charge = user.get("rift_lens_charge")
            if isinstance(charge, dict):
                lens_status = (
                    f"镜心里正压着一簇 {int(charge.get('reduction_percent', 0))}% "
                    "的幽蓝余烬，只等下一场真正需要出爪的战斗。"
                )
            else:
                lens_status = (
                    "镜心空空的。本小姐才没有催你备料……"
                    "只是下一只怪物可不会乖乖排队挨打哦。"
                )
            response.append(
                "\n🔥【辛德与本小姐的秘密改造】"
                f"\n{lens_status}"
                "\n用「/透镜注能」翻开余烬刻度。"
            )
        elif reached_floor >= RIFT_LENS_COMMISSION_MIN_FLOOR:
            next_stage = RIFT_LENS_COMMISSION_STAGES[progress]
            response.append(
                "\n🔥【透镜回火】"
                f"\n年年把镜框抱得紧紧的，尾巴却忍不住往炉边翘："
                f"“今天只许修这一小格！本小姐会亲自盯着辛德，才不会让他把镜子烧坏呢。”"
                f"\n炉纹：{progress}/{len(RIFT_LENS_COMMISSION_STAGES)}"
                f"\n今日：{_lens_cost_text(next_stage)}"
                f"\n使用「/提交黯然委托 {RIFT_LENS_COMMISSION_NAME}」。"
            )
        else:
            response.append(
                "\n🔥【镜框里沉睡的余烬】"
                "\n辛德只在裂纹旁点了一粒灰。年年立刻把镜子护进怀里："
                "“还不到时候啦。等本小姐闻见更深处的炉火味，再来找他算这笔工钱！”"
            )
    await matcher.finish("\n".join(response))


submit_commission_matcher = on_command("提交黯然委托", priority=5, block=True)


@submit_commission_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    task_name = args.extract_plain_text().strip()
    if task_name == RIFT_LENS_COMMISSION_NAME:
        contribution_date = (
            datetime.datetime.now() - datetime.timedelta(hours=5)
        ).date().isoformat()
        try:
            result = advance_rift_lens_commission(
                user_id,
                contribution_date=contribution_date,
                min_floor=RIFT_LENS_COMMISSION_MIN_FLOOR,
                stages=RIFT_LENS_COMMISSION_STAGES,
                omen_threshold=OMEN_ARTISAN_FRAGMENT_THRESHOLD,
                omen_spent_at=time.time(),
                omen_charge_duration=OMEN_MIRROR_DURATION_SECONDS,
            )
        except ValueError as error:
            error_text = str(error)
            if "already advanced today" in error_text:
                await matcher.finish(
                    "年年“啪”地合上材料盒，鼓起脸颊："
                    "“今天的炉纹已经喂饱啦！再塞就会把本小姐的宝贝镜子撑坏。"
                    "明天再来，不许偷偷加餐！”"
                )
            elif "already upgraded" in error_text or "already complete" in error_text:
                await matcher.finish(
                    "年年举起镜子转了半圈，幽蓝火纹顺着猫耳映进蓝眸："
                    "“早就修好啦，笨蛋！该用「/透镜注能」让坏家伙尝尝本小姐的厉害了。”"
                )
            else:
                await matcher.finish(
                    "辛德用锤柄轻轻挡住炉口。年年趴在材料盒边，一件件扒拉："
                    "“少一点都不行哦。镜子和本小姐一样金贵，才不给你用歪歪扭扭的材料糊弄！”\n"
                    "用「/黯然委托」看看今天缺的那一份。"
                )
            return
        for item_name, count in result["item_costs"].items():
            consume_item(item_name, count)
        if result["fragment_cost"]:
            consume_item("裂隙碎片", result["fragment_cost"])
        omen_notice = _omen_mirror_notice(result, user_id)
        if result["completed"]:
            await matcher.finish(
                "最后一锤落下，镜框里的十二道炉纹同时睁开，像一圈小小的蓝色猫瞳。\n"
                "年年先是呆住，随即把透视镜高高举过头顶，尾巴骄傲得快翘到天上："
                "“看、看见没有！辛德只负责敲锤子，真正守住火候的可是本小姐！”\n"
                "【裂隙透视镜已完成回火】\n"
                "用「/透镜注能」选择下一战的余烬刻度。"
                f"{omen_notice}"
            )
        await matcher.finish(
            "辛德把材料推进炉心，镜框“叮”地亮起一道新火纹。\n"
            f"年年抱着镜子蹭了蹭，又立刻装作什么都没做："
            f"“哼，今天也只差一点点啦。炉纹已经亮了 {result['progress']}/"
            f"{result['total_stages']}，明天记得继续陪本小姐来！”"
            f"{omen_notice}"
        )
        return
    task = ARTISAN_COMMISSIONS.get(task_name)
    if not task:
        await matcher.finish(
            "年年把委托单翻来覆去，又狐疑地瞥了你一眼："
            "“这名字连本小姐的猫耳都没听过。哼，肯定是你记错啦！"
            "去用「/黯然委托」重新抄一遍，不许赖我。”"
        )
        return
    try:
        result = complete_artisan_commission(user_id, **{
            key: task[key] for key in (
                "task_id", "min_floor", "item_costs", "fragment_cost", "reputation_reward"
            )
        }, omen_threshold=OMEN_ARTISAN_FRAGMENT_THRESHOLD,
            omen_spent_at=time.time(),
            omen_charge_duration=OMEN_MIRROR_DURATION_SECONDS)
    except ValueError:
        await matcher.finish(
            f"辛德只看了一眼便把材料推了回来：“条件还没齐。”\n"
            f"年年用爪尖逐项核对：“【{task_name}】需要抵达{task['min_floor']}层，"
            f"还要准备完整的委托材料；已经完成过的委托也不能重复领奖哦。”"
        )
        return
    for item_name, count in task["item_costs"].items():
        consume_item(item_name, count)
    if task["fragment_cost"]:
        consume_item("裂隙碎片", task["fragment_cost"])
    await matcher.finish(
        f"辛德把最后一枚材料放进炉心。沉寂多年的机械忽然发出一下很轻、却很像心跳的声响。\n"
        f"年年愣了一会儿，才悄悄笑起来：“他没有说谢谢……但耳朵听得出来，这次锤声没那么孤单了。”\n"
        f"【{task_name}完成｜黯然声望 +{task['reputation_reward']}｜当前 {result['reputation']}】"
        f"{_omen_mirror_notice(result, user_id)}"
    )


lens_charge_matcher = on_command(
    "透镜注能", aliases={"透视镜注能"}, priority=5, block=True
)


@lens_charge_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if (
        "裂隙透视镜" not in user.get("inventory", [])
        or not user.get("rift_lens_upgraded", False)
    ):
        await matcher.finish(
            "年年把透视镜藏到身后，只露出一对警惕的猫耳："
            "“现在还不能往里面塞材料啦。先把辛德那张真正的回火委托找出来再说！”"
        )
        return
    charge = user.get("rift_lens_charge")
    if isinstance(charge, dict):
        await matcher.finish(
            f"镜心里已经蜷着一簇 {int(charge.get('reduction_percent', 0))}% "
            "的幽蓝余烬。\n"
            "年年用肉垫死死按住镜框：“不许贪心！先让下一只怪物吃掉这一发，"
            "再回来给本小姐装新的。”"
        )
        return

    requested = args.extract_plain_text().strip().rstrip("%％")
    if not requested:
        lines = [
            "🔥【本小姐的余烬刻度】",
            "年年趴在辛德的工作台上，尾巴尖挨个点过五团蓝火：",
            "“材料喂得越多，下一场战斗里的坏家伙就越没力气。"
            "只生效一次哦——本小姐的绝招当然很贵！”",
        ]
        for percent, cost in RIFT_LENS_CHARGE_COSTS.items():
            lines.append(f"\n{percent}%｜{_lens_cost_text(cost)}")
        lines.append("\n使用「/透镜注能 10~50中的一个刻度」。")
        await matcher.finish("\n".join(lines))
        return
    try:
        percent = int(requested)
    except ValueError:
        percent = 0
    cost = RIFT_LENS_CHARGE_COSTS.get(percent)
    if cost is None:
        await matcher.finish(
            "年年一爪拍住乱跳的刻度盘：“只许选 10、20、30、40、50！"
            "再乱拧，本小姐就先削弱你的晚饭。”"
        )
        return
    try:
        result = charge_rift_lens(
            user_id,
            reduction_percent=percent,
            item_costs=cost["item_costs"],
            fragment_cost=cost["fragment_cost"],
            charged_at=time.time(),
            omen_threshold=OMEN_ARTISAN_FRAGMENT_THRESHOLD,
            omen_charge_duration=OMEN_MIRROR_DURATION_SECONDS,
        )
    except ValueError:
        await matcher.finish(
            "蓝火刚舔到镜框就“噗”地灭了。\n"
            "年年把空材料盒倒过来晃了晃，耳朵不高兴地抖了两下："
            "“不够就是不够啦！本小姐才不做会半路漏气的绝招。"
            "照着「/透镜注能」把这一档备齐再来。”"
        )
        return
    for item_name, count in result["item_costs"].items():
        consume_item(item_name, count)
    if result["fragment_cost"]:
        consume_item("裂隙碎片", result["fragment_cost"])
    await matcher.finish(
        f"材料在镜中烧成一圈 {percent}% 的幽蓝猫瞳，连辛德都停锤看了一眼。\n"
        "年年叉着腰，努力装作尾巴没有得意地乱晃："
        "“哼哼，下一场战斗只要敢拦路，本小姐就先把它的威风咬掉一大口！”\n"
        f"【余烬已装填｜下一场战斗的怪物力量压低 {percent}%｜生效一次】"
        f"{_omen_mirror_notice(result, user_id)}"
    )


omen_talisman_matcher = on_command(
    "黯然护符",
    aliases={"查看黯然护符", "逢魔之烬", "查看逢魔之烬"},
    priority=5,
    block=True,
)
omen_talisman_craft_matcher = on_command(
    "熔铸黯然护符", priority=5, block=True
)
omen_inscription_unlock_matcher = on_command(
    "铭刻黯然护符", priority=5, block=True
)
omen_inscription_equip_matcher = on_command(
    "佩戴黯然刻痕", aliases={"更换黯然刻痕"}, priority=5, block=True
)


def _artisan_is_present() -> bool:
    artisan_info = bot_state.get("artisan_cinder")
    return bool(artisan_info and artisan_info.get("is_active"))


@omen_talisman_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    embers = max(0, int(user.get("omen_embers", 0)))
    if not _artisan_is_present():
        await matcher.finish(
            "后巷的炉火已经冷了。年年蹲在余灰旁闻了闻，轻轻摇头："
            f"“这东西只有辛德在的时候才肯醒。先收好小布袋里的 {embers} 枚灰，"
            "不许乱吹。”"
        )
        return
    if not user.get("omen_talisman_owned", False):
        if embers <= 0:
            await matcher.finish(
                "辛德把一只空模具放在炉边，没有写名字，也没有标价。"
                "年年凑近嗅了嗅，只闻见很淡的黄昏："
                "“现在里面什么都没有。等裂隙真的烧下一点东西，我们再回来问。”"
            )
            return
        await matcher.finish(
            "辛德把你带回的灰烬倒进模具，黑色火星在里面缓缓拼成一枚护符的轮廓。\n"
            f"年年翻开小本本，把你的小钱袋压在纸角："
            f"“灰烬有 {embers} 枚。想让它真正成形，还要留下 12 枚，"
            "再给炉心添 3000 颗裂隙碎片。\n"
            "准备好后使用「/熔铸黯然护符」。"
        )
        return

    unlocked = list(user.get("omen_inscriptions_unlocked", []))
    active = str(user.get("omen_active_inscription", ""))
    lines = [
        "🔥【掌心里的黯然余火】",
        f"年年扒拉开小布袋，里面安静躺着 {embers} 枚逢魔之烬。",
    ]
    if active:
        lines.append(f"护符现在亮着【{active}】。一次只能让一道刻痕醒着。")
    if unlocked:
        lines.append("\n已经认得你的刻痕：")
        lines.extend(f"- 【{name}】" for name in unlocked)
        lines.append("使用「/佩戴黯然刻痕 刻痕名」更换。")
    else:
        lines.append(
            "\n护符表面仍旧平整。辛德说，每留下 6 枚灰烬，"
            "就能请炉火记住一种走法。"
        )
    lines.append(
        "\n当你真正准备铭刻时，护符上会依次浮出它愿意承受的名字。"
        "使用「/铭刻黯然护符」查看。"
    )
    await matcher.finish("\n".join(lines))


@omen_talisman_craft_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    if not _artisan_is_present():
        await matcher.finish("辛德不在，冷掉的模具没有回应。")
        return
    user_id = str(event.user_id)
    try:
        result = settle_omen_talisman(
            user_id,
            action="craft",
            omen_threshold=OMEN_ARTISAN_FRAGMENT_THRESHOLD,
            omen_spent_at=time.time(),
            omen_charge_duration=OMEN_MIRROR_DURATION_SECONDS,
        )
    except ValueError:
        await matcher.finish(
            "炉火只亮了一瞬便缩了回去。年年赶紧把灰烬和钱袋重新数了一遍："
            "“已经有护符就不许再做第二枚；还没有的话，就是灰烬或碎片没备齐。"
            "一样都不许少哦。”"
        )
        return
    consume_item("裂隙碎片", 3000)
    consume_item("逢魔之烬", 12)
    await matcher.finish(
        "辛德落下最后一锤，十二点暗红余火同时缩进一枚小小的黑色护符。\n"
        "年年先用指尖碰了碰，确认不烫，才把它认真系到你的手腕："
        "“它不会替你赢，只会在最乱的时候帮我们看清一条路。"
        "所以……不许仗着有它就乱冲。”\n"
        f"她合上小本本。布袋里还剩 {result['omen_embers']} 枚逢魔之烬。"
        f"{_omen_mirror_notice(result, user_id)}"
    )


@omen_inscription_unlock_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    if not _artisan_is_present():
        await matcher.finish("辛德不在，护符上的暗纹没有亮起来。")
        return
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if not user.get("omen_talisman_owned", False):
        await matcher.finish(
            "年年摊开你的掌心看了半天，疑惑地抬起耳朵："
            "“护符都还没有，要把刻痕写在空气上吗？”"
        )
        return
    requested = args.extract_plain_text().strip()
    descriptions = {
        "断群刻痕": "看见兽群交替时最短的一步，把它们紧咬的阵形从那里拆开。",
        "观伤刻痕": "从呼吸、脚步和血迹里辨认争斗胜者还剩下多少凶气。",
        "余火刻痕": "每天第一次败给逢魔怪物时，替你护住一半散落的碎片、零食与心意。",
    }
    unlocked = set(user.get("omen_inscriptions_unlocked", []))
    available = [name for name in descriptions if name not in unlocked]
    if not requested:
        if not available:
            await matcher.finish(
                "三道刻痕都已经认得你了。年年把护符擦得亮了一点："
                "“不许再拿灰烬乱烧，想换哪一道就用「/佩戴黯然刻痕」。”"
            )
            return
        lines = [
            "辛德用锤尖轻敲护符，尚未铭刻的纹路才从黑铁里慢慢浮出。",
        ]
        lines.extend(f"\n【{name}】\n{descriptions[name]}" for name in available)
        lines.append("\n每道需要留下 6 枚逢魔之烬。使用「/铭刻黯然护符 刻痕名」。")
        await matcher.finish("\n".join(lines))
        return
    if requested not in descriptions:
        await matcher.finish(
            "年年用爪尖把你写歪的名字抹掉："
            "“护符没有认出这道纹。先不带名字地看看它愿意留下什么。”"
        )
        return
    try:
        result = settle_omen_talisman(
            user_id, action="unlock", inscription=requested
        )
    except ValueError:
        await matcher.finish(
            "火星没有落进刻痕。年年护住小布袋："
            "“已经刻过的不能再烧一次；没刻过，就是还凑不出六枚灰烬。”"
        )
        return
    consume_item("逢魔之烬", 6)
    await matcher.finish(
        f"辛德的锤尖沿着【{requested}】走完最后一笔，暗红火线随即沉进护符。\n"
        f"年年把它举到眼前看了又看：“记住啦。现在还剩 {result['omen_embers']} 枚灰烬，"
        "想让这道刻痕醒来，就把它的名字告诉本小姐。”"
    )


@omen_inscription_equip_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    requested = args.extract_plain_text().strip()
    if not requested:
        await matcher.finish("年年托起护符：“想叫醒哪一道刻痕？把完整名字告诉我。”")
        return
    try:
        settle_omen_talisman(
            str(event.user_id), action="equip", inscription=requested
        )
    except ValueError:
        await matcher.finish(
            "护符安安静静的。年年摇了摇头："
            "“这道刻痕还不认识你，或者名字写错啦。先去辛德那里把它真正留下。”"
        )
        return
    await matcher.finish(
        f"年年用指腹轻轻擦过【{requested}】，其余火纹随之暗下，只留下这一道贴着你的脉搏发亮。\n"
        "“一次只走一条路。选好了，就别在裂隙里东张西望。”"
    )


read_page_matcher = on_command("阅读黯然残页", aliases={"阅读工匠残页"}, priority=5, block=True)


@read_page_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = set(user.get("inventory", []))
    requested = args.extract_plain_text().strip()
    pending = [
        (name, data)
        for name, data in ARTISAN_FORGING_RECIPES.items()
        if data["page_item"] in inventory
        and name not in set(user.get("artisan_discovered_clues", []))
    ]
    target = requested
    recipe = ARTISAN_FORGING_RECIPES.get(target)
    if recipe is None and requested:
        matched = [
            (name, data)
            for name, data in ARTISAN_FORGING_RECIPES.items()
            if requested == data["page_item"]
        ]
        if len(matched) == 1:
            target, recipe = matched[0]
    if not requested and len(pending) == 1:
        target, recipe = pending[0]
    elif not requested and len(pending) > 1:
        pages = "\n".join(f"·【{data['page_item']}】" for _, data in pending)
        await matcher.finish(
            "几张烧焦的残页同时在背包里发烫，年年手忙脚乱地用尾巴压住它们："
            "“一张一张来啦！把残页的名字告诉辛德，不然它们会把彼此的墨迹吵乱喵。”\n"
            f"{pages}\n\n使用：/阅读黯然残页 [残页名]"
        )
        return
    if not recipe:
        await matcher.finish(
            "年年把封存锻造册抖了抖，只有一点炉灰落下来："
            "“背包里没有会回应炉火的纸页哦。等它愿意开口了，我们再一起来读喵。”"
        )
        return
    if recipe["page_item"] not in inventory:
        await matcher.finish(
            "辛德没有接过你指向的那一页，只把锻造册慢慢合上。"
            "\n“炉火还不认识它。”"
            "\n年年轻轻拽了拽你的袖口：“走吧。该遇见的时候，它会留下痕迹的喵。”"
        )
        return
    try:
        discover_artisan_clue(
            user_id, target_item=target, page_item=recipe["page_item"]
        )
    except ValueError:
        await matcher.finish(f"年年在背包里找了半天：“没有【{recipe['page_item']}】呀……它还留在裂隙的某段故事里。”")
        return
    consume_item(recipe["page_item"], 1)
    materials = "、".join(f"【{name}】×{count}" for name, count in recipe["materials"].items())
    await matcher.finish(
        f"残页被炉火映亮，原先涂黑的字一点点浮现：\n"
        f"【{target}】需要 {materials}，并以【{'／'.join(recipe['base_items'])}】作为锻造根基。\n"
        "年年读到纸角那句“我没能把他们带回家”时，声音忽然轻了下来："
        "“那这一次，我们替他把配方带到终点。不是为了证明伤口有多深，是为了让它终于能愈合。”"
    )


exchange_blueprint_matcher = on_command("兑换黯然图纸", priority=5, block=True)


@exchange_blueprint_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    target = args.extract_plain_text().strip()
    recipe = ARTISAN_FORGING_RECIPES.get(target)
    user = get_or_create_user(str(event.user_id))
    if not recipe:
        await matcher.finish("辛德没有抬头：“锻造册里没有这个名字。”")
        return
    if target not in set(user.get("artisan_discovered_clues", [])):
        await matcher.finish(
            "“封蜡还没有认出你呢。”年年把锻造册合上，认真地摇摇头，"
            "“炉火不肯照亮的那一页，硬掰也只会剩下一手纸灰。"
            "走吧，等裂隙里的风把它遗失的那一角送来，我们自然会认出来的喵。”"
        )
        return
    try:
        result = purchase_artisan_blueprint(
            str(event.user_id), target_item=target,
            blueprint_item=recipe["blueprint_item"],
            reputation_cost=recipe["reputation_required"],
        )
    except ValueError:
        await matcher.finish(
            f"辛德压住图纸，淡淡地说：“还不够。”\n"
            f"兑换【{target}】需要 {recipe['reputation_required']} 黯然声望；"
            "已拥有或已经研读过的图纸也不会重复兑换。"
        )
        return
    produce_item(recipe["blueprint_item"], 1)
    await matcher.finish(
        f"辛德从最底层的铁匣里取出【{recipe['blueprint_item']}】。纸上每一道折痕都像一道没说出口的告别。\n"
        f"“拿稳啦，”年年小心替你托住另一角，“还要使用「/研读黯然图纸 {target}」，让炉火记住上面的线条哦。”\n"
        f"【剩余黯然声望：{result['reputation']}】"
    )


learn_blueprint_matcher = on_command("研读黯然图纸", priority=5, block=True)


@learn_blueprint_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    target = args.extract_plain_text().strip()
    recipe = ARTISAN_FORGING_RECIPES.get(target)
    if not recipe:
        await matcher.finish("年年歪着脑袋：“这张图纸的名字对不上哦，再看看封面嘛。”")
        return
    try:
        learn_artisan_blueprint(
            str(event.user_id), target_item=target, blueprint_item=recipe["blueprint_item"]
        )
    except ValueError:
        await matcher.finish(f"背包里没有可研读的【{recipe['blueprint_item']}】，或者这份配方早已解锁。")
        return
    consume_item(recipe["blueprint_item"], 1)
    await matcher.finish(
        f"图纸上的线条化作幽蓝火星，一道道烙进锻造册。【{target}】终于从炉灰里亮了起来。\n"
        "年年望着那团光，尾巴轻轻缠住你的手腕：“以后就算纸页被风吹走，这份配方也不会再被忘记。"
        "……我们已经很擅长记住重要的东西了，对吧？”"
    )

# 请求强化指令
upgrade_matcher = on_command("请求强化", aliases={"升级装备"}, priority=5, block=True)
@upgrade_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    item_to_upgrade = args.extract_plain_text().strip()

    if not item_to_upgrade:
        await matcher.finish("“你要强化什么装备呀？得告诉工匠先生才行哦！”")
        return

    artisan_info = bot_state.get("artisan_cinder")
    if not artisan_info or not artisan_info.get("is_active"):
        await matcher.finish("工匠辛德现在不在这里，无法进行强化。")
        return

    if item_to_upgrade == "战术分析仪":
        user = get_or_create_user(user_id)
        inventory = list(user.get("inventory", []))
        if TACTICAL_ANALYZER_BLUEPRINT_ITEM not in inventory:
            await matcher.finish(f"“我...不处理这个。”工匠辛德看了一眼你手中的东西，冷淡地拒绝了。")
            return
        if "战术分析仪" not in inventory:
            await matcher.finish("辛德摊开图纸，又看了看你空着的手：“先把要改的镜片带来。”")
            return
        if user.get("tactical_analyzer_upgraded", False):
            await matcher.finish(
                "辛德只看了一眼镜片里游动的红线，便把工具推了回去。\n\n"
                "年年凑上去敲了敲，镜片立刻追着她的爪尖亮起来。她满意地翘起尾巴："
                "“已经醒得很精神啦，再敲下去可要把它敲笨了。”"
            )
            return
        if int(user.get("rift_floor", 0)) < TACTICAL_ANALYZER_UPGRADE_REQUIRED_FLOOR:
            await matcher.finish(
                "辛德把图纸压在镜片下，炉边的纹路却没有亮。\n\n"
                "年年盯着那点熄掉的光看了一会儿，把分析仪重新塞回你怀里："
                "“它还没看够裂隙里的东西。走啦，再陪本小姐往深处转转。”"
            )
            return

        inventory_counts = Counter(inventory)
        missing_lines = []
        if int(user.get("fish_count", 0)) < TACTICAL_ANALYZER_UPGRADE_FISH_COST:
            missing_lines.append(
                f"🐟 小鱼干还差 {TACTICAL_ANALYZER_UPGRADE_FISH_COST - int(user.get('fish_count', 0))} 条"
            )
        for material, required in TACTICAL_ANALYZER_UPGRADE_MATERIALS.items():
            missing = required - inventory_counts.get(material, 0)
            if missing > 0:
                missing_lines.append(f"📦 【{material}】还差 {missing} 个")
        if missing_lines:
            await matcher.finish(
                "辛德用炭笔在图纸边缘圈了几处空缺。年年扒着工作台逐行看完，"
                "赶紧护住自己的小鱼干袋。\n\n"
                "⚠️【还差这些】\n\n"
                + "\n\n".join(missing_lines)
                + "\n\n“先说好，缺的鱼干从你的钱袋出。本小姐这袋是今晚的！”"
            )
            return

        try:
            settlement = upgrade_tactical_analyzer(
                user_id,
                analyzer_item="战术分析仪",
                blueprint_item=TACTICAL_ANALYZER_BLUEPRINT_ITEM,
                required_floor=TACTICAL_ANALYZER_UPGRADE_REQUIRED_FLOOR,
                fish_cost=TACTICAL_ANALYZER_UPGRADE_FISH_COST,
                material_costs=TACTICAL_ANALYZER_UPGRADE_MATERIALS,
            )
        except ValueError:
            await matcher.finish(
                "辛德刚夹起镜片，炉火忽然一晃，又安静地落了回去。"
                "他把东西一件不少地推回桌边。\n\n"
                "年年立刻扑过去清点背包：“什么都没少。把材料重新收好，我们再来一次。”"
            )
            return

        consume_item("小鱼干", TACTICAL_ANALYZER_UPGRADE_FISH_COST)
        for material, quantity in TACTICAL_ANALYZER_UPGRADE_MATERIALS.items():
            consume_item(material, quantity)

        await matcher.finish(
            "辛德将图纸铺进幽蓝炉火，细密的星线一根根钻入镜片。"
            "最后一声轻响落下，原本漂浮的雪花全都聚成了会追踪目标的红线。\n\n"
            "✨【战术分析仪·深层扫描】\n\n"
            "🔍 敌人意图：已可辨认\n\n"
            "🛡️ 护甲／架势／异状：已可辨认\n\n"
            f"🐟 小鱼干：-{TACTICAL_ANALYZER_UPGRADE_FISH_COST}\n\n"
            "年年举着镜片左看右看，忽然把它扣回你手里，耳朵尖兴奋得直抖："
            "“这下那些藏起来的小动作，全都逃不过本小姐的眼睛啦！”"
        )
        return

    # 分支1：如果要升级的物品是高阶信物
    if item_to_upgrade in ARTISAN_UPGRADEABLE_ITEMS:
        user = get_or_create_user(user_id)
        inventory = user.get('inventory', [])
        
        # 检查玩家是否拥有该装备 (背包或身上)
        if item_to_upgrade not in inventory and all(val != item_to_upgrade for val in user.get('nian_equipment', {}).values()):
            await matcher.finish(f"“你手上没有【{item_to_upgrade}】。”工匠指出了一个简单的事实。")
            return

        artisan_upgrades = user.get('artisan_upgrades', {})
        current_level = artisan_upgrades.get(item_to_upgrade, 0)
        
        if current_level >= 10:
            await matcher.finish("“它已经...到极限了。”工匠摇了摇头，“再锻造下去，它的结构会崩溃的。”")
            return
            
        next_level = current_level + 1
        cost_data = get_artisan_upgrade_cost(item_to_upgrade, next_level)
        
        # 检查材料和费用
        if user['fish_count'] < cost_data['fish']:
            await matcher.finish(f"“报酬不够。”（还差 {cost_data['fish'] - user['fish_count']} 条小鱼干）")
            return

        inventory_counts = Counter(inventory)
        missing_materials = []
        for material, required in cost_data['materials'].items():
            if inventory_counts.get(material, 0) < required:
                missing_materials.append(f"【{material}】(还差{required - inventory_counts.get(material, 0)}个)")
        
        if missing_materials:
            materials_needed_text = "\n".join([f"  - {m}: {q}" for m, q in cost_data['materials'].items()])
            await matcher.finish(f"“材料不足。”\n锻造【{item_to_upgrade}】到 +{next_level} 需要:\n{materials_needed_text}\n\n你还缺少: {', '.join(missing_materials)}")
            return
        
        # 扣除材料和费用
        user['fish_count'] -= cost_data['fish']
        consume_item("小鱼干", cost_data['fish'])
        for material, required in cost_data['materials'].items():
            consume_item(material, required)
            for _ in range(required):
                inventory.remove(material)

        await matcher.send("“材料...报酬...都够了。”\n辛德接过你的装备和材料，转身走向了他的熔炉。他没有说话，但你能感觉到周围的空气都变得炽热而凝重。")
        await asyncio.sleep(random.uniform(1.5, 2.0))
        
        process_texts = [
            "熔炉的火焰不再是普通的红色，而是染上了一层深邃的、仿佛来自‘裂隙’的幽蓝色。辛德的眼中倒映着这怪异的火光，神情无比专注。",
            "“叮...当...！”每一次锤击都精准无比，火星四溅。年年惊讶地发现，那些飞溅的火星竟然在半空中凝聚成了早已失传的古代符文，然后又迅速烙印在装备上！",
            "你闻到了一股混杂着金属、星尘与“某种未知能量”的味道。年年紧张地抓住了你的衣角，小声说：“他...他好像在用自己的记忆锻造...这太危险了！”"
        ]
        await matcher.send(random.choice(process_texts))
        await asyncio.sleep(random.uniform(2, 3))

        # 更新装备的锻造等级
        artisan_upgrades[item_to_upgrade] = next_level
        upgrade_payload = {
            'fish_count': user['fish_count'],
            'inventory': inventory,
            'artisan_upgrades': artisan_upgrades
        }
        high_tier_omen_notice = ""
        if is_t4_or_higher(item_to_upgrade, EQUIPMENT_STATS):
            granted_at = time.time()
            upgrade_payload["omen_mirror_charge"] = {
                "granted_at": granted_at,
                "expires_at": granted_at + OMEN_MIRROR_DURATION_SECONDS,
                "source": "artisan_high_tier_upgrade",
            }
            high_tier_omen_notice = (
                "\n\n最后一点火星没有落地，而是在辛德掌中的【黯然的观星镜】上烧出一道细长的黄昏。"
                "\n年年盯着镜中一闪而过的兽影，悄悄挪到你身边："
                "“下一道裂隙会很吵……哼，本小姐只是提醒你把手空出来，等会儿要牵紧我。”"
            )
        update_user_assets_hybrid(user_id, upgrade_payload)

# 成就触发工匠强化阶段成就
        try:
            if next_level == 1:
                await grant_achievement(bot, event, user_id, "黯然的初见")
            if next_level == 10:
                await grant_achievement(bot, event, user_id, "强化的尽头")
        except Exception as e:
            print(f"[成就防崩溃] 触发工匠阶段成就失败: {e}")
        
        await matcher.finish(
            f"“...拿去吧。”\n辛德将锻造完成的装备递还给你，装备上流淌着肉眼可见的强大能量。\n"
            f"【{item_to_upgrade} 锻造成功！ 等级 -> {next_level}】\n"
            f"【羁绊之力获得巨幅提升: +10！】\n\n"
            "“用它...去守护你想守护的东西吧。”他低声说道，仿佛在对你，又像是在对自己说。“不要...像我一样，失去一切...”"
            f"{high_tier_omen_notice}"
        )
        return

    # 分支2：如果要升级的物品是旧的鱼竿
    elif item_to_upgrade in UPGRADE_CONFIG:
        # 鱼竿升级
        user = get_or_create_user(user_id)
        inventory = user.get('inventory', [])
        if item_to_upgrade not in inventory:
            await matcher.finish(f"“你手上没有【{item_to_upgrade}】。”工匠指出了一个简单的事实。")
            return

        equipment_levels = user.get('equipment_levels', {})
        current_level = equipment_levels.get(item_to_upgrade, 0)
        next_level = current_level + 1

        if next_level > max(UPGRADE_CONFIG[item_to_upgrade].keys()):
            await matcher.finish("“它已经...到极限了。”工匠摇了摇头，“再强化下去，只会让它回归尘土。”")
            return

        upgrade_details = UPGRADE_CONFIG[item_to_upgrade][next_level]
        cost = upgrade_details["cost"]
        
        if user['fish_count'] < cost['fish']:
            await matcher.finish(f"“报酬不够。”（还差 {cost['fish'] - user['fish_count']} 条小鱼干）")
            return

        inventory_counts = Counter(inventory)
        for material, required in cost['materials'].items():
            if inventory_counts.get(material, 0) < required:
                await matcher.finish(f"“材料不足。”（还差 {required - inventory_counts.get(material, 0)} 个【{material}】）")
                return
                
        user['fish_count'] -= cost['fish']
        consume_item("小鱼干", cost['fish'])
        for material, required in cost['materials'].items():
            consume_item(material, required)
            for _ in range(required):
                inventory.remove(material)

        await matcher.send("“材料...报酬...都够了。”\n辛德接过你的装备和材料，转身走向了他的熔炉。他没有说话，但你能感觉到周围的空气都变得炽热而凝重。")
        await asyncio.sleep(random.uniform(1.5, 2.0))
        
        process_texts = [
            "熔炉的火焰不再是普通的红色，而是染上了一层深邃的、仿佛来自‘裂隙’的幽蓝色。辛德的眼中倒映着这怪异的火光，神情无比专注。",
            "“叮...当...！”每一次锤击都精准无比，火星四溅。年年惊讶地发现，那些飞溅的火星竟然在半空中凝聚成了早已失传的古代符文，然后又迅速烙印在装备上！",
            "你闻到了一股混杂着金属、星尘与“某种未知能量”的味道。年年紧张地抓住了你的衣角，小声说：“他...他好像在用自己的记忆锻造...这太危险了！”"
        ]
        await matcher.send(random.choice(process_texts))
        await asyncio.sleep(random.uniform(2, 3))

        equipment_levels[item_to_upgrade] = next_level
        update_user_assets_hybrid(user_id, {
            'fish_count': user['fish_count'],
            'inventory': inventory,
            'equipment_levels': equipment_levels
        })

        upgrade_effect_text = ""
        if item_to_upgrade == "专业钓鱼竿":
            bonus_percentage = 0.1 * (1.1 ** next_level) * 100
            upgrade_effect_text = f"\n【效果提升】钓到大鱼的概率加成提升至 +{bonus_percentage:.2f}%！"
        elif item_to_upgrade == "寻宝鱼线":
            bonus_percentage = 0.2 * (1.1 ** next_level) * 100
            upgrade_effect_text = f"\n【效果提升】钓到特殊宝物的概率加成提升至 +{bonus_percentage:.2f}%！"

    # 数据落盘后，判定如果升到了该装备的最大等级（例如 Lv.3）则触发成就
        try:
            max_level = max(UPGRADE_CONFIG[item_to_upgrade].keys())
            if next_level >= max_level:
                await grant_achievement(bot, event, user_id, "突破极限之竿")
        except Exception as e:
            print(f"[成就防崩溃] 触发突破极限之竿成就失败: {e}")

        await matcher.finish(
            f"“...拿去吧。”\n辛德将强化过的装备递还给你，装备上似乎多了一层淡淡的光晕，那些旧日的划痕也消失了。\n"
            f"【{item_to_upgrade} 强化成功！ Lv.{current_level} -> Lv.{next_level}】"
            f"{upgrade_effect_text}\n\n"
            "“这东西...来自一个还充满希望的时代。”他低声说道，眼神里流露出一丝怀念。“好好用它，别让它再被遗忘了。”"
        )
        return
        
    # 分支3：如果物品无法被辛德处理
    else:
        await matcher.finish(f"“我...不处理这个。”工匠辛德看了一眼你手中的东西，冷淡地拒绝了。")
        return


# ---
# 黯然工匠·锻造系统
# ---


forge_matcher = on_command("请求锻造", aliases={"锻造"}, priority=5, block=True)

@forge_matcher.handle()
@log_item_stats
async def handle_forge(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    
    # 1. 检查工匠是否在场
    artisan_info = bot_state.get("artisan_cinder")
    if not artisan_info or not artisan_info.get("is_active"):
        await matcher.finish("黯然工匠·辛德现在不在这里，无法进行锻造。")
        return

    # 2. 解析玩家输入
    arg_text = args.extract_plain_text().strip()
    
    # 指令格式: /请求锻造 [目标装备] 使用 [基础装备]
    if not arg_text or "使用" not in arg_text:
        await matcher.finish("“...指令格式错误。”\n（请输入：/请求锻造 [目标装备] 使用 [你拥有的基础装备]）")
        return

    target_item, _, base_item_input = arg_text.partition("使用")
    target_item = target_item.strip()
    base_item_input = base_item_input.strip()
    if not target_item or not base_item_input:
        await matcher.finish("“...指令不完整。”\n（请输入：/请求锻造 [目标装备] 使用 [你拥有的基础装备]）")
        return

    # 3. 验证配方和基础装备
    if target_item not in ARTISAN_FORGING_RECIPES:
        await matcher.finish(f"“...我无法锻造名为【{target_item}】的物品。”")
        return
        
    recipe = ARTISAN_FORGING_RECIPES[target_item]
    if base_item_input not in recipe["base_items"]:
        await matcher.finish(f"“...【{base_item_input}】并不能作为锻造【{target_item}】的基础。”")
        return

    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    equipment = user.get('nian_equipment', {})
    if target_item not in set(user.get("artisan_unlocked_recipes", [])):
        await matcher.finish(
            "辛德用锤柄挡住熔炉：“这团火还不认识你带来的名字。”\n"
            "年年把你拉回锻造册旁，小声说：“先听听那些真正落到我们手里的纸页吧。"
            "火候没到，硬敲只会把好材料烧坏喵。”"
        )
        return

    # 4. 检查玩家是否拥有基础装备
    if base_item_input not in inventory and all(val != base_item_input for val in equipment.values()):
        await matcher.finish(f"“你的背包和身上...都没有【{base_item_input}】。”")
        return

    # 5. 检查材料和费用
    if user['fish_count'] < recipe['cost']:
        await matcher.finish(f"“...报酬不够。”（还差 {recipe['cost'] - user['fish_count']} 条小鱼干）")
        return

    inventory_counts = Counter(inventory)
    missing_materials = []
    for material, required in recipe['materials'].items():
        if inventory_counts.get(material, 0) < required:
            missing_materials.append(f"【{material}】(还差{required - inventory_counts.get(material, 0)}个)")
    
    if missing_materials:
        await matcher.finish(f"“...材料不足。”\n锻造【{target_item}】需要: {', '.join(missing_materials)}")
        return
    
    # 6. 执行锻造
    await matcher.send(
        f"“你...真的要用【{base_item_input}】去锻造那件传说中的东西吗？”\n"
        f"年年看着你拿出的【{', '.join(recipe['materials'].keys())}】这些传说材料，紧张地攥紧了你的衣角，小声说：\n"
        f"“这些东西...每一个都像是世界的‘零件’...我感觉把它们凑在一起，会发生很不得了的事情...可能会引来怪物的！甚至...可能连小鱼干都会被爆炸炸飞！”\n\n"
        f"辛德沉默地接过所有材料，他空洞的眼神第一次有了波动，仿佛看到了早已覆灭的故乡。\n"
        f"“...决定了就不要回头。”\n"
        f"他转过身，熔炉的火焰瞬间从赤红变为深邃的幽蓝，仿佛倒映着一片正在死去的星空。整个后巷的空气都凝固了..."
    )
    await asyncio.sleep(4) # 延长等待时间，增加仪式感

    new_item_type = EQUIPMENT_STATS[target_item]['type']
    try:
        settlement = forge_artisan_recipe(
            user_id,
            target_item=target_item,
            base_item=base_item_input,
            allowed_base_items=recipe["base_items"],
            materials=recipe["materials"],
            fish_cost=recipe["cost"],
            equipment_type=new_item_type,
            omen_charge_granted_at=(
                time.time()
                if is_t4_or_higher(target_item, EQUIPMENT_STATS)
                else None
            ),
            omen_charge_duration=OMEN_MIRROR_DURATION_SECONDS,
        )
    except ValueError:
        await matcher.finish(
            "熔炉即将合拢时，辛德忽然停下了锤子：“状态变了。少了一件东西，或者报酬已经不够。”\n"
            "【本次锻造没有扣除任何材料、装备或小鱼干，请重新检查背包后再试。】"
        )
        return
    consume_item(base_item_input, 1)
    consume_item("小鱼干", recipe['cost'])
    for material, required in recipe['materials'].items():
        consume_item(material, required)
    produce_item(target_item, 1)
    forge_omen_notice = ""
    if settlement.get("omen_mirror_charge"):
        forge_omen_notice = (
            "\n\n熔炉熄暗后，【黯然的观星镜】仍亮着一线黄昏。"
            "\n年年飞快握住你的手，嘴上却还在逞强："
            "“看、看什么！下一道裂隙要是闹起来，本小姐才不许你一个人先冲进去。”"
        )

# 在数据安全落盘后触发锻造神兵成就
    try:
        await grant_achievement(bot, event, user_id, "法则之外的奇迹")
    except Exception as e:
        print(f"[成就防崩溃] 触发法则之外的奇迹成就失败: {e}")

    await matcher.send(
        "“叮——！”\n"
        "一声清脆到足以撕裂现实的锤音响彻云霄！熔炉的幽光冲天而起，整个世界的法则都在此刻发出不堪重负的哀鸣！\n"
        "年年惊恐地抱着头：“呜哇！我、我好像听到了星星哭泣的声音！世界的法则...好像被强行改写了！”"
    )
    await asyncio.sleep(4) # 再次延长等待，渲染气氛

    await matcher.finish(
        f"辛德的身影在刺眼的光芒中显得无比落寞，他将那件仿佛还燃烧着创世之火的【{target_item}】递给你，沙哑地低语：\n"
        f"“...拿去吧...用这件‘错误’，去守护你的‘正确’...不要...重蹈我的覆辙...”\n\n"
        f"光芒散去，【{target_item}】静静地悬浮在你面前，它的存在本身就在扭曲周围的空间，散发出令人敬畏的、毁天灭地的气息！\n\n"
        f"【法则之外的奇迹】\n"
        f"你获得了 {EQUIPMENT_STATS[target_item]['tier']} 级禁忌信物：【{target_item}】\n"
        f"（新的神兵感受到了你的意志，已自动为你装备！）"
        f"{forge_omen_notice}"
    )


