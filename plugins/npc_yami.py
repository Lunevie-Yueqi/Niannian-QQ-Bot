import time
import random
import asyncio
import datetime
from collections import Counter

import nonebot
from nonebot import on_command, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment
from nonebot_plugin_apscheduler import scheduler
from common.sqlite_documents import Query

# 导入全局状态和基础工具
from common.config import bot_state, GROUPS_FOR_BROADCAST
from common.data_manager import db, User, get_or_create_user, consume_item, produce_item, log_item_stats, get_all_interacted_users_in_group, update_user_assets_hybrid, settle_inventory_interaction, settle_yami_cleanup

# 从 shop 模块跨文件导入亚米需要的核心常量和函数
from .shop import UNIQUE_ITEMS, get_item_rarity_and_icon
from .achievements import grant_achievement


# 怪盗亚米配置
YAMI_APPEAR_CHANCE = 0.10  # 每次检查时，亚米出现的概率 (10%)
YAMI_STAY_HOURS = 1        # 亚米出现后，停留(活跃)的时间 (1小时)
YAMI_CHECK_INTERVAL_MINUTES = 360 # 每隔多久检查一次亚米是否出现 (6小时)
YAMI_KEY_ITEM = "怪盗的黑手套" # 亚米掉落的、开启潜行技能学习的关键道具


@scheduler.scheduled_job("interval", minutes=YAMI_CHECK_INTERVAL_MINUTES, id="yami_spawn_check_job")
async def check_and_spawn_yami_job():
    """由 APScheduler 调度的、稳定可靠的怪盗亚米刷新检查任务。"""
    if bot_state.get("is_sleeping", False):
        print("[怪盗亚米检查任务] 任务跳过，因为年年正在睡眠中。")
        return

    yami_info = bot_state.get("yami_klepto_cat")
    if yami_info is None:
        bot_state["yami_klepto_cat"] = {}
        yami_info = bot_state["yami_klepto_cat"]

    if yami_info.get("is_active"):
        end_time = yami_info.get("end_time")
        if not isinstance(end_time, datetime.datetime) or end_time <= datetime.datetime.now():
            await despawn_yami()
            return
        else:
            if scheduler.get_job("despawn_yami_job"):
                scheduler.remove_job("despawn_yami_job")
            scheduler.add_job(
                despawn_yami, "date", run_date=end_time, id="despawn_yami_job"
            )
            print(f"[怪盗亚米检查任务] 跳过，因为亚米当前正在活跃。")
            return
        
    PITY_THRESHOLD = 8 # 保底触发次数 (6小时一次，8次即48小时内必出)
    pity_counter = yami_info.get("pity_counter", 0)

    if pity_counter >= PITY_THRESHOLD or random.random() < YAMI_APPEAR_CHANCE:
        print(f"[怪盗亚米检查任务] 概率命中或已达到保底({pity_counter}/{PITY_THRESHOLD})！准备召唤怪盗亚米...")
        try:
            bot = get_bot()
            await spawn_and_broadcast_yami(bot)
            yami_info["pity_counter"] = 0
            print("[怪盗亚米检查任务] 怪盗亚米已成功召唤，保底计数器已清零。")
        except Exception as e:
            print(f"[怪盗亚米检查任务] 召唤亚米时发生错误: {e}")
    else:
        yami_info["pity_counter"] = pity_counter + 1
        print(f"[怪盗亚米检查任务] 概率未命中。保底计数: {yami_info['pity_counter']}/{PITY_THRESHOLD}")



# 角色怪盗亚米 & 重复道具清理系统
# ---
async def spawn_and_broadcast_yami(bot: Bot):
    """
    生成怪盗亚米，自动清理全服重复的唯一道具，并向指定群组广播事件信息。
    """
    now = datetime.datetime.now()
    yami_info = bot_state.get("yami_klepto_cat")
    print("[怪盗亚米] 触发亚米生成逻辑...")

    # 1. 激活亚米状态
    yami_info["is_active"] = True
    yami_info["end_time"] = now + datetime.timedelta(hours=YAMI_STAY_HOURS)

    # 2. 广播亚米出现的消息
    appearance_messages = [
        "喵喵喵！(竖起耳朵) 年年好像感知到了一股非常特别的气息...一道黑色的影子在市场的屋顶上一闪而过！他好快！",
        "（一张黑色的卡片悄无声息地插在了公告板上，上面用银色的字写着：‘今夜，我将取走不应存于此世的‘冗余’。——怪盗亚米’）",
        "“总感觉...好像有人在暗中观察我们...”年年不安地缩了缩脖子，“你，我们今晚要不要早点回家？”"
    ]
    msg = random.choice(appearance_messages)
    for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=msg)
                await asyncio.sleep(random.uniform(0.5, 1.2))
            except Exception as e:
                print(f"[怪盗亚米] 向群 {group_id} 发送出现广播失败: {e}")
    
    await asyncio.sleep(5) # 增加悬念

    # 3. 核心逻辑：巡视所有玩家，清理重复道具
    from common.data_manager import get_all_interacted_users_in_group
    
    all_users_in_broadcast_groups = set()
    for group_id in GROUPS_FOR_BROADCAST:
        all_users_in_broadcast_groups.update(get_all_interacted_users_in_group(group_id))
    compensation_counts = {
        str(user_id): random.randint(3, 5) for user_id in all_users_in_broadcast_groups
    }
    cleanup_candidates = []
    for user_id in all_users_in_broadcast_groups:
        counts = Counter(get_or_create_user(user_id).get('inventory', []))
        if any(item in UNIQUE_ITEMS and count > 1 for item, count in counts.items()):
            cleanup_candidates.append(str(user_id))
    preferred_lucky = random.choice(cleanup_candidates) if cleanup_candidates else None
    cleanup = settle_yami_cleanup(
        all_users_in_broadcast_groups, unique_items=UNIQUE_ITEMS,
        compensation_item="猫爪饼干", compensation_counts=compensation_counts,
        key_item=YAMI_KEY_ITEM, lucky_user_id=preferred_lucky,
    )
    cleaned_up_players = {
        user_id: [f"【{item}】x{count}" for item, count in removed.items()]
        for user_id, removed in cleanup['removed'].items()
    }
    for user_id, removed in cleanup['removed'].items():
        for item, count in removed.items():
            consume_item(item, count)
        produce_item("猫爪饼干", cleanup['compensation'][user_id])
    lucky_player_id = cleanup['lucky_user_id']
    if cleanup['key_granted']:
        produce_item(YAMI_KEY_ITEM, 1)
        print(f"[怪盗亚米] 已将关键道具【{YAMI_KEY_ITEM}】赠予玩家 {lucky_player_id}")
        try:
            await grant_achievement(bot, None, str(lucky_player_id), "怪盗的馈赠")
        except Exception:
            pass

    # 4. 发送总结广播
    if not cleaned_up_players:
        summary_msg = "“呼...”年年松了口气，“那个黑影好像只是路过，什么也没发生。大家的宝贝都还在，太好了！”"
    else:
        summary_msg = (
            "“呜哇！真的来了！”年年发出了惊呼！\n"
            "怪盗亚米如同一阵黑色的旋风，优雅地巡视了整个市场。他似乎对单一的宝物不感兴趣，但对那些扰乱了世界法则的“重复之物”毫不留情！\n\n"
            "--- 怪盗的巡视报告 ---\n"
        )

        reference_group_id = GROUPS_FOR_BROADCAST[0] if GROUPS_FOR_BROADCAST else None

        for user_id, items in cleaned_up_players.items():
            nickname = user_id # 默认回退到使用QQ号

            # 仅当参考群号存在时，才尝试获取更详细的昵称
            if reference_group_id:
                try:
                    # 使用正确的 get_group_member_info API
                    member_info = await bot.get_group_member_info(group_id=int(reference_group_id), user_id=int(user_id))
                    # 优先使用群名片(card)，其次是QQ昵称(nickname)
                    nickname = member_info.get('card') or member_info.get('nickname') or user_id
                except Exception as e:
                    print(f"[怪盗亚米] 在群 {reference_group_id} 中获取玩家 {user_id} 昵称失败: {e}，将使用QQ号代替。")
            
            items_str = "、".join(items)
            summary_msg += f"▶ 从「{nickname}」处取走了多余的{items_str}，并留下了一小袋猫爪饼干作为歉礼。\n"
        
        summary_msg += "--------------------\n"
        summary_msg += "“...他、他好像还在那位幸运儿的背包里，留下了一只漆黑的手套...那是什么东西呀？”\n\n"
        summary_msg += f"怪盗亚米的身影消失在了月色中，他似乎还会在附近停留 {YAMI_STAY_HOURS} 小时。"
        
    for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=summary_msg)
                await asyncio.sleep(random.uniform(0.5, 1.2))
            except Exception as e:
                print(f"[怪盗亚米] 向群 {group_id} 发送总结广播失败: {e}")
            
    # 5. 安排离开任务
    end_time = yami_info.get("end_time")
    if end_time:
        if scheduler.get_job("despawn_yami_job"):
            scheduler.remove_job("despawn_yami_job")
        scheduler.add_job(
            despawn_yami, 
            "date", 
            run_date=end_time, 
            id="despawn_yami_job"
        )
        print(f"[怪盗亚米] 已成功安排离开任务，预计离开时间: {end_time.strftime('%Y-%m-%d %H:%M:%S')}")

async def despawn_yami():
    """让怪盗亚米消失并广播通知的函数。"""
    bot = get_bot()
    yami_info = bot_state.get("yami_klepto_cat")
    
    if yami_info and yami_info.get("is_active"):
        print("[怪盗亚米] 停留时间已到，准备离开...")
        yami_info["is_active"] = False
        
        disappear_message = """“呼...” 年年长舒了一口气，“那个神出鬼没的怪盗终于走了！大家快检查一下自己的背包，看看有没有被他‘光顾’过吧！”"""
        
        for group_id in GROUPS_FOR_BROADCAST:
            if str(group_id) in bot_state.get("disabled_groups", []):
                print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送商人出现通知。")
                continue
            try:
                await bot.send_group_msg(group_id=int(group_id), message=disappear_message)
                await asyncio.sleep(random.uniform(1, 2))
            except Exception as e:
                print(f"[怪盗亚米] 向群 {group_id} 发送离开通知失败: {e}")
        print("[怪盗亚米] 离开状态更新并广播完成。")

# 技能妙手空空 (练习与实战)

THIEVERY_PRACTICE_LIMIT = 5 # 每日最多练习5次
THIEVERY_PRACTICE_COST = 50 # 每次练习消耗50小鱼干
SLEIGHT_OF_HAND_COOLDOWN = 3600 # 妙手空空技能冷却时间 (1小时)

# 技能等级定义
THIEVERY_TIERS = {
    # 熟练度: {等级名称, 可偷稀有度, 成功率加成, [解锁的被动特长]}
    0:    {"name": "笨拙的学徒", "max_rarity": ["JUNK"], "success_bonus": 0.0, "perks": []},
    50:   {"name": "鬼祟的跟屁虫", "max_rarity": ["JUNK"], "success_bonus": 0.03, "perks": ["初级隐匿"]},
    100:  {"name": "入门的窃贼", "max_rarity": ["JUNK", "R"], "success_bonus": 0.05, "perks": ["初级隐匿"]},
    200:  {"name": "街角的影贼", "max_rarity": ["JUNK", "R"], "success_bonus": 0.08, "perks": ["初级隐匿", "直觉闪避"]},
    300:  {"name": "熟练的怪盗", "max_rarity": ["JUNK", "R"], "success_bonus": 0.12, "perks": ["初级隐匿", "直觉闪避"]},
    500:  {"name": "夜幕的舞者", "max_rarity": ["JUNK", "R", "SR"], "success_bonus": 0.15, "perks": ["中级隐匿", "直觉闪避"]},
    750:  {"name": "无声的访客", "max_rarity": ["JUNK", "R", "SR"], "success_bonus": 0.18, "perks": ["中级隐匿", "直觉闪避", "双重惊喜"]},
    1000: {"name": "潜行的宗师", "max_rarity": ["JUNK", "R", "SR"], "success_bonus": 0.22, "perks": ["中级隐匿", "直觉闪避", "双重惊喜"]},
    1500: {"name": "月下的幻影", "max_rarity": ["JUNK", "R", "SR"], "success_bonus": 0.25, "perks": ["高级隐匿", "直觉闪避", "双重惊喜"]},
    2000: {"name": "法则的盗火者", "max_rarity": ["JUNK", "R", "SR"], "success_bonus": 0.30, "perks": ["高级隐匿", "直觉闪避", "双重惊喜", "宗师威压"]}
}

# 被动特长效果描述
THIEVERY_PERKS = {
    "初级隐匿": "冷却时间小幅缩短10%。",
    "中级隐匿": "冷却时间缩短25%。",
    "高级隐匿": "冷却时间大幅缩短40%。",
    "直觉闪避": "失败时，有15%的几率免受小鱼干损失。",
    "双重惊喜": "成功时，有5%的几率额外获得一件随机垃圾。",
    "宗师威压": "你的行动变得难以捉摸，目标的反制手段（如守护符）有10%几率失效。",
}

def get_thievery_tier(proficiency: int) -> dict:
    """根据熟练度获取当前技能等级信息"""
    current_tier = THIEVERY_TIERS[0]
    # 按熟练度门槛从低到高检查。
    for p_threshold in sorted(THIEVERY_TIERS.keys()):
        if proficiency >= p_threshold:
            current_tier = THIEVERY_TIERS[p_threshold]
        else:
            break # 因为键是排序的，一旦不满足就可以提前退出循环
    return current_tier

practice_thievery_matcher = on_command("练习妙手", aliases={"练习潜行"}, priority=5, block=True)
@practice_thievery_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    # 1. 检查前置条件
    if YAMI_KEY_ITEM not in user.get('inventory', []):
        await matcher.finish(f"“你手上没有【{YAMI_KEY_ITEM}】，要怎么练习呀？”年年不解地看着你。")
        return
        
    if user.get('fish_count', 0) < THIEVERY_PRACTICE_COST:
        await matcher.finish(f"“练习也需要体力，也就是小鱼干啦！”年年拍了拍你的头，“你连{THIEVERY_PRACTICE_COST}条小鱼干都拿不出来，还是先去赚钱吧！”")
        return

    # 2. 检查每日练习次数
    today_str = str(datetime.date.today())
    if user.get('last_thievery_practice_date') == today_str:
        if user.get('daily_thievery_practice_count', 0) >= THIEVERY_PRACTICE_LIMIT:
            await matcher.finish("“今天已经练习得够多了，再练下去手就要抽筋啦！”年年心疼地按住你的手，“劳逸结合才是变强的秘诀，明天再来吧！”")
            return
    else:
        # 如果不是今天，则重置计数器
        user['daily_thievery_practice_count'] = 0

    # 3. 执行练习
    old_proficiency = user.get('thievery_proficiency', 0)
    old_tier = get_thievery_tier(old_proficiency)

    user['fish_count'] -= THIEVERY_PRACTICE_COST
    user['thievery_proficiency'] = old_proficiency + random.randint(1, 3) # 每次练习随机增加1-3点熟练度
    user['daily_thievery_practice_count'] += 1
    user['last_thievery_practice_date'] = today_str

    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'],
        'thievery_proficiency': user['thievery_proficiency'],
        'daily_thievery_practice_count': user['daily_thievery_practice_count'],
        'last_thievery_practice_date': user['last_thievery_practice_date']
    })

    new_tier = get_thievery_tier(user['thievery_proficiency'])
    response = (
        f"你花费了{THIEVERY_PRACTICE_COST}条小鱼干，戴上【{YAMI_KEY_ITEM}】练习了一番，感觉自己的手法更娴熟了！\n"
        f"【妙手空空熟练度】：{old_proficiency} -> {user['thievery_proficiency']}"
    )

    # 检查等级是否提升
    if new_tier['name'] != old_tier['name']:
        response += f"\n\n【等级提升！】你已经从「{old_tier['name']}」晋升为「{new_tier['name']}」！"

# 成就触发：法则的盗火者
        if user['thievery_proficiency'] >= 2000:
            try: await grant_achievement(bot, event, user_id, "法则的盗火者")
            except Exception as e: pass
        
        # 检查是否解锁了新的被动特长
        newly_unlocked_perks = set(new_tier['perks']) - set(old_tier['perks'])
        if newly_unlocked_perks:
            response += "\n你感觉自己领悟了新的技巧："
            for perk_name in newly_unlocked_perks:
                perk_description = THIEVERY_PERKS.get(perk_name, "一种神秘的技巧。")
                response += f"\n【新特长：{perk_name}】{perk_description}"
    
    await matcher.finish(response)


sleight_of_hand_matcher = on_command("妙手空空", aliases={"空空"}, priority=4, block=True)
@sleight_of_hand_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)

    # 1. 检查前置条件
    # 检查是否拥有学习技能的前置道具。
    if YAMI_KEY_ITEM not in user_data.get('inventory', []):
        await matcher.finish(f"你没有【{YAMI_KEY_ITEM}】，无法施展这项绝技。")
        return
        
    proficiency = user_data.get('thievery_proficiency', 0)
    # 检查熟练度是否大于0，防止未练习就使用。
    if proficiency == 0:
        await matcher.finish("你还从未练习过这项技能，现在出手只会被当场抓住！快去「/练习妙手」吧！")
        return

    # 获取玩家当前的技能等级信息，包括所有被动特长。
    user_tier = get_thievery_tier(proficiency)
    
    # 【应用被动特长 "隐匿"】根据特长等级，动态计算技能冷却时间。
    current_cooldown = SLEIGHT_OF_HAND_COOLDOWN
    if "高级隐匿" in user_tier['perks']:
        current_cooldown *= 0.6 # 高级隐匿缩短40%冷却。
    elif "中级隐匿" in user_tier['perks']:
        current_cooldown *= 0.75 # 中级隐匿缩短25%冷却。
    elif "初级隐匿" in user_tier['perks']:
        current_cooldown *= 0.9 # 初级隐匿缩短10%冷却。

    last_use_time = user_data.get('last_sleight_of_hand_time', 0.0)
    # 使用动态计算出的冷却时间进行判断。
    if time.time() - last_use_time < current_cooldown:
        remaining = int(current_cooldown - (time.time() - last_use_time))
        minutes, seconds = divmod(remaining, 60)
        await matcher.finish(f"“刚刚才施展过绝技，现在需要隐藏气息才行！”年年小声说，“技能还在冷却中，剩余{minutes}分{seconds}秒。”")
        return

    # 2. 解析目标
    mentions = [msg.data['qq'] for msg in event.message if msg.type == 'at']
    if not mentions:
        await matcher.finish("你要对谁施展妙手空空呀？（请@一位群友）")
        return
    
    target_id = mentions[0]
    if user_id == target_id:
        await matcher.finish("你对着自己的口袋施展了半天，结果什么也没发生。")
        return

    # 3. 获取目标信息并检查安保
    target_data = get_or_create_user(target_id)
    target_inventory = target_data.get('inventory', [])
    
    # 【应用被动特长 "宗师威压"】在检查守护符之前，先判定是否触发了无视效果。
    talisman_check_passed = True
    if "宗师威压" in user_tier['perks'] and random.random() < 0.10: # 10%的几率触发。
        talisman_check_passed = False
        print(f"[妙手空空] 玩家 {user_id} 触发【宗师威压】，无视了目标的守护符！")

    # 如果威压未触发，或者目标有守护符，则执行常规的守护符判定。
    if talisman_check_passed and "年年的守护符" in target_inventory:
        now = time.time()
        settle_inventory_interaction(
            user_id, target_id, target_consume=["年年的守护符"],
            attacker_attributes={'last_sleight_of_hand_time': now},
            reason='sleight_guard_talisman',
        )
        consume_item("年年的守护符", 1)
        await matcher.finish("“呜哇！”你的手刚要得手，就被一道温暖的光弹开了！“他、他身上有我设置的守护结界！我的家人才不许别人欺负！”\n（目标的【年年的守护符】抵挡了你的妙手，技能进入冷却。）")
        return

    # 4. 筛选可偷窃的物品
    allowed_rarities = user_tier['max_rarity']
    stealable_items = []
    for item in target_inventory:
        rarity, _ = get_item_rarity_and_icon(item)
        # 筛选逻辑保持不变，确保技能等级和唯一性规则被遵守。
        if rarity in allowed_rarities and item not in UNIQUE_ITEMS:
            stealable_items.append(item)

    if not stealable_items:
        update_user_assets_hybrid(user_id, {'last_sleight_of_hand_time': time.time()})
        await matcher.finish("你悄悄地接近了目标，但发现对方的背包里没有任何你能得手的东西...只好悻悻而归。（技能进入冷却）")
        return

    # 5. 计算成功率并判定
    base_chance = 0.20
    favor_bonus = min(user_data.get('favorability', 0) / 5000, 0.15)
    success_chance = base_chance + user_tier['success_bonus'] + favor_bonus
    final_success_chance = min(success_chance, 0.80)

    if random.random() < final_success_chance:
        # 成功
        stolen_item = random.choice(stealable_items)
        rarity_stolen, _ = get_item_rarity_and_icon(stolen_item)
        extra_items = []
        
        success_message = f"得手了！你凭借娴熟的技巧，神不知鬼不觉地从目标背包里取走了【{stolen_item}】({rarity_stolen}级)！"

        # 【应用被动特长 "双重惊喜"】在成功后，判定是否获得额外奖励。
        if "双重惊喜" in user_tier['perks'] and random.random() < 0.05: # 5%的几率触发。
            extra_loot_pool = ["破靴子", "水草", "一个空的猫粮袋"]
            extra_item = random.choice(extra_loot_pool)
            extra_items.append(extra_item)
            success_message += f"\n【双重惊喜！】在混乱中，你还顺手摸到了一个【{extra_item}】！"

        try:
            settle_inventory_interaction(
                user_id, target_id, stolen_item=stolen_item,
                attacker_grants=extra_items,
                attacker_attributes={'last_sleight_of_hand_time': time.time()},
                reason='sleight_of_hand',
            )
        except ValueError:
            await matcher.finish("目标的背包状态刚刚发生了变化，这次妙手空空没有取到物品。")
            return
        for extra_item in extra_items:
            produce_item(extra_item, 1)
        
        await matcher.finish(success_message + f"\n（成功率: {final_success_chance:.0%}，技能冷却中...）")
    else:
        # 失败
        final_penalty = random.randint(50, 150)
        
        # 【应用被动特长 "直觉闪避"】在计算惩罚前，判定是否能免受损失。
        if "直觉闪避" in user_tier['perks'] and random.random() < 0.15: # 15%的几率触发。
            final_penalty = 0

        if final_penalty > 0:
            result = settle_inventory_interaction(
                user_id, target_id, fish_penalty=final_penalty,
                attacker_attributes={'last_sleight_of_hand_time': time.time()},
                reason='sleight_failure',
            )
            actual_penalty = result['actual_penalty']
            consume_item("小鱼干", actual_penalty)
            failure_message = f"失手了！你的动作被对方察觉，只好在对方的怒视下狼狈逃跑，慌乱中还弄丢了{actual_penalty}条小鱼干！"
# 成就触发：常在河边走
            try: await grant_achievement(bot, event, user_id, "常在河边走")
            except Exception as e: pass
        else:
            # 如果免罚成功，则给予不同的文本反馈。
            settle_inventory_interaction(
                user_id, target_id,
                attacker_attributes={'last_sleight_of_hand_time': time.time()},
                reason='sleight_failure_evaded',
            )
            failure_message = "失手了！但你凭借敏锐的直觉，在被发现的瞬间成功脱身，没有损失任何东西！"
        
        await matcher.finish(failure_message + f"\n（成功率: {final_success_chance:.0%}，技能冷却中...）")



pilfer_matcher = on_command("顺手牵羊", aliases={"偷东西"}, priority=4, block=True)

@pilfer_matcher.handle()
@log_item_stats # 记录本次物品转移。
async def handle_pilfer(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    # 步骤1：获取攻击方和目标方的信息
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)

    # 从@中解析目标
    mentions = [msg.data['qq'] for msg in event.message if msg.type == 'at']
    if not mentions:
        await matcher.finish("“你要对谁动手呀？年年可不能帮你隔空取物哦！”（请@一位你想“借”东西的群友）")
        return
    
    target_id = mentions[0]
    if user_id == target_id:
        await matcher.finish("“不可以对自己使用啦！你又不是没有口袋！”年年叉着腰，一脸看笨蛋的表情。")
        return

    # 步骤2：检查“作案工具”
    item_to_use = "灵猫的探云手套"
    inventory = user_data.get('inventory', [])
    if item_to_use not in inventory:
        await matcher.finish(f"“诶？我们没有【{item_to_use}】哦，没有它，年年可没办法施展我那神乎其技的‘探云手’！”")
        return

    target_data = get_or_create_user(target_id)
    target_inventory = target_data.get('inventory', [])

    # 步骤4：判断目标是否有守护符
    protection_talisman = "年年的守护符"
    if protection_talisman in target_inventory:
        settle_inventory_interaction(
            user_id, target_id, attacker_consume=[item_to_use],
            target_consume=[protection_talisman], reason='pilfer_guard_talisman',
        )
        consume_item(item_to_use, 1)
        consume_item(protection_talisman, 1) # 记录守护符被消耗

# 在数据落盘之后，拦截并触发大义灭亲成就
        try:
            await grant_achievement(bot, event, user_id, "大义灭亲的防盗网")
        except Exception as e:
            print(f"[成就] 触发大义灭亲防盗网失败: {e}")
        
        await matcher.finish("“呜哇！”年年刚伸出小手，就像触电一样缩了回来！“他、他身上有我留下的守护印记！我的力量不能攻击我的家人...行动失败了啦！”\n（目标的【年年的守护符】抵挡了你的企图并消失了。）")
        return

    # 步骤5：计算成功率
    favorability = user_data.get('favorability', 0)
    # 基础成功率40%，好感度每100点增加5%成功率，最高不超过85%
    success_chance = 0.40 + (favorability / 100) * 0.05
    final_success_chance = min(success_chance, 0.85)

    # 步骤6：执行判定
    if random.random() < final_success_chance:
        # 偷窃成功
        
        # 6a. 筛选可偷窃的物品
        stealable_items = []
        for item in target_inventory:
            rarity, _ = get_item_rarity_and_icon(item)
            # UR 和特殊物品不参与偷取。
            if rarity != "UR":
                stealable_items.append(item)
        
        if not stealable_items:
            # 如果对方背包没有可偷的东西
            settle_inventory_interaction(
                user_id, target_id, attacker_consume=[item_to_use],
                reason='pilfer_empty_target',
            )
            consume_item(item_to_use, 1)
            await matcher.finish("“喵呜...”年年垂头丧气地回来了，“那个人的口袋比我的脸还干净，什么都没有...白白浪费了我的手套...”")
            return
            
        # 6b. 随机选择一件并转移
        stolen_item = random.choice(stealable_items)
        
        try:
            settle_inventory_interaction(
                user_id, target_id, attacker_consume=[item_to_use],
                stolen_item=stolen_item, reason='pilfer_item',
            )
        except ValueError:
            await matcher.finish("目标的背包状态刚刚发生了变化，这次行动没有取得物品，也没有消耗手套。")
            return
        consume_item(item_to_use, 1)
        
        # 6d. 发送成功消息
        await matcher.send(f"“嘿嘿，得手了！”年年像一只偷到小鱼干的猫一样，悄悄地把一件【{stolen_item}】塞进了你的背包里！“嘘...我们快溜，被发现了就不好了！”\n（成功率: {final_success_chance:.0%}）")

        try:
            # 通过账号直接提及目标用户。
            # MessageSegment.at(target_id) 会自动在客户端显示为对方的群名片或昵称。
            public_notice = (
                f"{MessageSegment.at(target_id)} "
                "你突然感觉口袋里多了一张小卡片，拿出来一看，上面是年年留下的可爱猫爪印和一行小字：\n\n"
                f"“你最珍贵的【{stolen_item}】，我就满怀感激地收下啦！——神出鬼没的猫咪怪盗·年年”\n\n"
                "你大惊失色地检查背包，发现那件道具真的不见了！"
            )
            # 在发送通知前，增加一个小延迟，让攻击者的成功消息和受害者的通知消息稍微错开，更有节奏感。
            await asyncio.sleep(1.5)
            await matcher.send(public_notice)
        except Exception as e:
            # 即使是公开消息也可能失败（如机器人被禁言），做好日志记录。
            print(f"向被偷者 {target_id} 发送公开通知失败: {e}")

    else:
        # 偷窃失败
        failure_penalty = random.randint(50, 200) # 失败会损失小鱼干
        result = settle_inventory_interaction(
            user_id, target_id, attacker_consume=[item_to_use],
            fish_penalty=failure_penalty, reason='pilfer_failure',
        )
        actual_penalty = result['actual_penalty']
        consume_item(item_to_use, 1)
        consume_item("小鱼干", actual_penalty) # 记录小鱼干消耗

        try: await grant_achievement(bot, event, user_id, "常在河边走")
        except Exception as e: pass

        await matcher.finish(f"“喵啊！被发现了！”年年像一阵风一样窜了回来，心有余悸地拍着胸口，“差一点就被抓住了，好险好险...行动失败了啦...”\n（在慌乱中，你还不小心弄丢了 {actual_penalty} 条小鱼干！）（成功率: {final_success_chance:.0%}）")
