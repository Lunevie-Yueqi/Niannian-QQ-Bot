import asyncio
import random
import time
from nonebot import on_command, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment, ActionFailed
from common.data_manager import get_or_create_user, db, User
from nonebot import on_command, get_bot, get_driver 
from nonebot_plugin_apscheduler import scheduler 
from common.config import GROUPS_FOR_BROADCAST 
from common.data_manager import get_or_create_user, db, User, log_item_stats, consume_item, produce_item, update_user_assets_hybrid, get_group_blessing_effect, place_cat_race_bet, get_open_cat_race_bets, settle_cat_race, refund_abandoned_cat_races
from plugins.achievements import grant_achievement
# ---
# 赛猫大会 - 全局配置
# ---

# 游戏核心参数
RACE_CONFIG = {
    "BETTING_DURATION": 900,  # 下注持续时间，单位为秒。
    "MIN_BET": 20,            # 最小下注额 -> 略微提高
    "MAX_BET": 5000,          # 最大下注额 -> 大幅提高
    "RACE_STEPS": 8,          # 比赛动画的步数
}

# 参赛选手配置
CAT_PROFILES = [
    # type 决定赔率区间。
    {"id": 1, "name": "闪电橘宝", "emoji": "😼", "breed": "中华田园猫 (橘猫)", "type": "favorite", "desc": "传说中的速度之王，但偶尔会因为路边的小蝴蝶而分心。"},
    {"id": 2, "name": "煤球刺客", "emoji": "🥷", "breed": "狸花猫", "type": "stable", "desc": "它总是悄无声息地前进，在你不经意间已经冲过终点。"},
    {"id": 3, "name": "三花公主", "emoji": "👑", "breed": "中华田园猫 (三花)", "type": "underdog", "desc": "步态优雅，实力均衡，是赛场上最靓丽的风景线。"},
    {"id": 4, "name": "摆烂白给", "emoji": "💤", "breed": "英国短毛猫 (蓝白)", "type": "longshot", "desc": "它...真的只是来凑数的，大部分时间都在赛道上睡觉。但万一呢？"},
]

# 年年风格的文本库
RACE_COMMENTARY_LIB = {
    # 比赛开始与结束的文本
    "ANNOUNCEMENTS": [
        "喵喵召集令！一年一度的【年年赛猫大会】现在开幕！快来看看哪只小猫咪是今天的天选之子！",
        "锵锵锵！激动人心的赛猫时间到啦！掏出你的小鱼干，为你心仪的选手下注吧！",
        "（年年戴上了裁判帽，吹响了小哨子）本猫娘宣布，赛猫大会正式开始！想以小博大的两脚兽们，机会来啦！",
    ],
    "RACE_START": "下注结束！小鱼干已下好，选手们各就各位...随着我一声令下...预备——跑！",
    "FINISH_LINE": "终点线就在眼前！激烈的冲刺！最终的胜利者是——",
    "WINNER_ANNOUNCEMENT": "恭喜我们的冠军【{winner_name}】！也恭喜所有慧眼识猫的赢家们！",
    "NO_WINNERS": "哎呀，这次竟然没有两脚兽猜中，所有的小鱼干都归年年我啦！嘿嘿~",
    
    # 比赛过程中的通用解说
    "GENERAL": [
        "赛场上的气氛紧张起来了！", "观众席上的两脚兽们发出了震天的呼喊！", "赛况十分焦灼，现在还很难说谁会获胜！",
        "选手们的速度都非常快，真是场精彩的比赛！", "哦！天气似乎也影响了选手们的发挥！", "现在是考验耐力的时候了！",
    ],

    # 针对特定猫咪的专属解说
    "CAT_SPECIFIC": {
        "闪电橘宝": [
            "闪电橘宝像一道橘色的闪电划过，速度惊人！", "橘宝似乎被观众席的零食袋吸引了，速度慢了下来！", "橘宝的眼神充满了对胜利的渴望！",
            "是橘猫的基因在燃烧！闪电橘宝开始发力了！", "哎呀，闪电橘宝好像跑累了，在赛道上打了个滚。",
        ],
        "煤球刺客": [
            "煤球刺客的身影在赛道上若隐若现，难以捕捉！", "它利用阴影完美地超越了一位对手！不愧是刺客！", "煤球刺客节省着体力，似乎在等待最后的时机。",
            "它的脚步悄无声息，但每一步都精准有力！", "煤球刺客似乎在观察其他选手的弱点！",
        ],
        "三花公主": [
            "三花公主迈着优雅的猫步，看起来毫不费力！", "公主殿下似乎有些倦了，开始整理自己的毛发。", "三花公主用一个眼神震慑了旁边的对手！",
            "气质这一块，三花公主拿捏得死死的！", "看呐！三花公主跑起来的样子也像在跳舞！",
        ],
        "摆烂白给": [
            "摆烂白给...它又在赛道中间睡着了...喂！醒醒啊！", "奇迹！摆烂白给突然站起来冲刺了一段！然后又躺下了。", "它似乎把比赛当成了午睡时间。",
            "摆烂白给翻了个身，用屁股对着终点线。", "别指望它了，它可能在梦里已经拿了冠军。",
        ],
    },

    # 针对特定赛况的解说
    "SITUATION": {
        "LEADER": [ # 描述领先者
            "{cat_name}暂时领先！它能保持住优势吗？", "{cat_name}一马当先，将其他选手甩在了身后！", "领先者是{cat_name}！它的状态看起来非常好！",
        ],
        "LAGGARD": [ # 描述落后者
            "{cat_name}好像有点体力不支了，落在了队伍的最后面！", "{cat_name}被远远地甩开了，还有机会吗？", "加油啊{cat_name}！你的主人还在看着你呢！",
        ],
        "OVERTAKE": [ # 描述超车
            "天哪！{cat1_name}从内道超越了{cat2_name}！比赛出现了新的变化！", "就在刚才！{cat2_name}被{cat1_name}反超了！", "一次漂亮的超越！{cat1_name}现在处于更有利的位置！",
        ],
        "NECK_AND_NECK": [ # 描述并驾齐驱
            "{cat1_name}和{cat2_name}咬得很紧，难分胜负！", "两条赛道上，{cat1_name}与{cat2_name}几乎同时冲过！太刺激了！", "现在是{cat1_name}和{cat2_name}的二人对决时间！",
        ],
    },

    # 各种错误提示
    "ERROR_MESSAGES": {
        "ALREADY_STARTED": "比赛已经开始啦，下次请早哦！",
        "BETTING_CLOSED": "下注时间已经结束啦！你反应也太慢了喵！",
        "INVALID_CAT": "没有这个编号的猫咪选手哦，看清楚再下注！",
        "ALREADY_BET": "你已经下过注啦，不许三心二意！",
        "BET_TOO_LOW": "这么点小鱼干也想下注？最少要 {min_bet} 条啦！",
        "BET_TOO_HIGH": "哇！你太大方了，但最多只能下注 {max_bet} 条哦！",
        "NOT_ENOUGH_FISH": "你的小鱼干不够下注 {amount} 条哦，还差 {short_amount} 条呢。",
        "NO_RACE": "现在没有比赛哦，使用 `/开启赛猫` 来发起一场比赛吧！",
    }
}

# 全局比赛状态管理器
active_races = {}


def _create_race_state(group_id: str, started_at: float | None = None) -> dict:
    """为手动和定时赛猫创建结构完全一致的比赛状态。"""
    race_started_at = time.time() if started_at is None else float(started_at)
    cats_this_race = []
    for cat in CAT_PROFILES:
        new_cat = cat.copy()
        cat_type = cat.get('type', 'stable')
        if cat_type == "favorite":
            new_cat['payout'] = round(random.uniform(1.6, 2.5), 2)
        elif cat_type == "stable":
            new_cat['payout'] = round(random.uniform(2.5, 4.0), 2)
        elif cat_type == "underdog":
            new_cat['payout'] = round(random.uniform(4.0, 7.5), 2)
        elif cat_type == "longshot":
            new_cat['payout'] = round(random.uniform(8.0, 20.0), 2)
        else:
            new_cat['payout'] = round(random.uniform(2.0, 4.0), 2)
        cats_this_race.append(new_cat)

    return {
        "race_id": f"{str(group_id)}:{race_started_at:.6f}",
        "state": "betting",
        "start_time": race_started_at,
        "cats": cats_this_race,
        "bets": {},
        "message_id": 0,
    }


def _ensure_race_id(group_id: str, race: dict) -> str:
    """为旧插件创建的赛猫状态补齐 race_id 等字段。"""
    race_id = race.get("race_id")
    if race_id:
        return str(race_id)
    started_at = float(race.get("start_time", time.time()))
    race_id = f"{str(group_id)}:{started_at:.6f}"
    race["race_id"] = race_id
    race.setdefault("bets", {})
    return race_id


def _calculate_race_payouts(
    bets: dict[str, dict[str, int]],
    winner_cat: dict,
    refund_rate: float,
) -> dict[str, int]:
    payouts = {}
    for user_id, bet_info in bets.items():
        if bet_info["cat_id"] == winner_cat["id"]:
            payouts[user_id] = int(bet_info["amount"] * winner_cat["payout"])
        else:
            refund = int(bet_info["amount"] * refund_rate)
            if refund > 0:
                payouts[user_id] = refund
    return payouts


# ---
# 指令实现
# ---

# 指令：/开启赛猫 (仅限群主或管理员或机器人主人使用)
start_race_matcher = on_command("开启赛猫", priority=5, block=True)
@start_race_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id)
    user_id = str(event.user_id)

    # 权限判断逻辑
    # 获取发送者的权限信息
    # event.sender 是 GroupSender 对象，它包含 'role' 属性
    # 'role' 可以是 'owner' (群主), 'admin' (管理员), 'member' (普通成员)
    sender_role = event.sender.role
    
    # 获取机器人超级用户的ID (通常在 NoneBot 配置中设置 SUPERUSERS)
    # 在 NapCat/NoneBot 环境中，可以通过 driver.config.superusers 获取
    # 从配置读取 MASTER_ID，避免直接依赖 driver。
    from common.config import MASTER_ID # 确保这个导入在 cat_race.py 的顶部

    is_superuser = user_id == MASTER_ID # 检查是否是机器人主人

    # 判断是否有权限发起比赛
    if not (is_superuser or sender_role in ["owner", "admin"]):
        await matcher.finish("权限不足！只有群主、管理员或机器人主人才能开启赛猫大会哦！")
        return # 确保权限不足时直接返回，不执行后续代码
    # 【权限判断逻辑 结束】

    if group_id in active_races:
        await matcher.finish("这个场地已经有一场比赛正在进行了，请稍等一下喵！")

    # 初始化比赛。手动与定时入口必须共用同一结构，避免下注字段漂移。
    active_races[group_id] = _create_race_state(group_id)
    cats_this_race = active_races[group_id]["cats"]

    # 构建初始公告
    announcement = random.choice(RACE_COMMENTARY_LIB["ANNOUNCEMENTS"])
    cat_list_text = "\n".join([f"【{c['id']}号 - {c['name']} {c['emoji']}】\n   品种: {c['breed']} | 赔率: {c['payout']}\n   介绍: {c['desc']}" for c in cats_this_race])
    full_message = f"{announcement}\n--------------------\n{cat_list_text}\n--------------------\n请在{RACE_CONFIG['BETTING_DURATION']}秒内使用 `/下注 [编号] [金额]` 来参与！"
    
    try:
        msg_info = await matcher.send(full_message)
        active_races[group_id]["message_id"] = msg_info['message_id']
    except Exception as e:
        print(f"[赛猫大会] 发送初始消息失败: {e}")
        del active_races[group_id] # 发送失败则取消比赛
        return

    # 创建一个后台任务，在下注时间结束后自动开始比赛
    asyncio.create_task(run_race(bot, group_id))


# 指令：/下注 [编号] [金额]
bet_matcher = on_command("下注", priority=5, block=True)

@log_item_stats # [+] 添加装饰器
@bet_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    group_id = str(event.group_id)
    user_id = str(event.user_id)

    # 1. 验证比赛状态
    if group_id not in active_races:
        await matcher.finish(RACE_COMMENTARY_LIB["ERROR_MESSAGES"]["NO_RACE"])
    race = active_races[group_id]
    race_id = _ensure_race_id(group_id, race)
    if race["state"] != "betting":
        await matcher.finish(RACE_COMMENTARY_LIB["ERROR_MESSAGES"]["BETTING_CLOSED"])

    # 2. 解析参数
    parts = args.extract_plain_text().strip().split()
    if len(parts) != 2:
        await matcher.finish("指令格式不对哦！是 `/下注 [编号] [金额]` 喵！")
    
    try:
        cat_id, amount = int(parts[0]), int(parts[1])
    except ValueError:
        await matcher.finish("编号和金额都必须是数字哦！")

    # 3. 验证参数
    if cat_id not in [c['id'] for c in race['cats']]:
        await matcher.finish(RACE_COMMENTARY_LIB["ERROR_MESSAGES"]["INVALID_CAT"])
    if user_id in race.setdefault('bets', {}):
        await matcher.finish(RACE_COMMENTARY_LIB["ERROR_MESSAGES"]["ALREADY_BET"])
    if amount < RACE_CONFIG['MIN_BET']:
        await matcher.finish(RACE_COMMENTARY_LIB["ERROR_MESSAGES"]["BET_TOO_LOW"].format(min_bet=RACE_CONFIG['MIN_BET']))
    if amount > RACE_CONFIG['MAX_BET']:
        await matcher.finish(RACE_COMMENTARY_LIB["ERROR_MESSAGES"]["BET_TOO_HIGH"].format(max_bet=RACE_CONFIG['MAX_BET']))

    # 4. 验证并扣除鱼干
    user_data = get_or_create_user(user_id)
    if user_data['fish_count'] < amount:
        await matcher.finish(RACE_COMMENTARY_LIB["ERROR_MESSAGES"]["NOT_ENOUGH_FISH"].format(amount=amount, short_amount=amount - user_data['fish_count']))
    
    try:
        place_cat_race_bet(
            race_id, group_id, user_id, cat_id, amount, time.time()
        )
    except ValueError as exc:
        if "already exists" in str(exc):
            await matcher.finish(RACE_COMMENTARY_LIB["ERROR_MESSAGES"]["ALREADY_BET"])
            return
        await matcher.finish(RACE_COMMENTARY_LIB["ERROR_MESSAGES"]["NOT_ENOUGH_FISH"].format(amount=amount, short_amount=amount))
        return

    consume_item("小鱼干", amount)

    # 5. 记录下注
    race['bets'][user_id] = {"cat_id": cat_id, "amount": amount}
    cat_name = next(c['name'] for c in race['cats'] if c['id'] == cat_id)

    if amount == RACE_CONFIG['MAX_BET']: # [+] 触发满额下注成就
        await grant_achievement(bot, event, user_id, "赌徒的觉悟")

    await matcher.send(f"下注成功！你将 {amount} 条小鱼干压在了【{cat_name}】身上！祝你好运喵~")


# ---
# 核心比赛逻辑
# ---
@log_item_stats # [+] 添加装饰器
async def run_race(bot: Bot, group_id: str):
    # 使用 try...finally 确保无论发生什么，比赛状态都能被清理
    try:
        # 等待下注时间
        await asyncio.sleep(RACE_CONFIG["BETTING_DURATION"])

        if group_id not in active_races:
            return
            
        race = active_races[group_id]
        race["state"] = "racing"

        # 根据赔率决定胜利者：赔率越低，胜率越高
        # 计算每只猫咪的“权重”，权重与赔率成反比。例如，赔率越低，权重越高。
        # 避免除以零或过小的赔率导致权重过大，可以加一个小的偏移量或者使用倒数
        weights = []
        max_payout_in_race = max(c['payout'] for c in race['cats'])
        for cat in race['cats']:
            # 使用 (最大赔率 - 当前赔率 + 1.0) 作为权重，确保高赔率权重低，低赔率权重高
            weight = max_payout_in_race - cat['payout'] + 1.0 
            weights.append(weight)

        # 构建累积权重列表
        cumulative_weights = []
        current_sum = 0
        for w in weights:
            current_sum += w
            cumulative_weights.append(current_sum)

        total_weight = cumulative_weights[-1]
        rand_num = random.uniform(0, total_weight)

        winner_cat = None
        for i, cum_w in enumerate(cumulative_weights):
            if rand_num <= cum_w:
                winner_cat = race['cats'][i]
                break

        # 理论上不会出现 winner_cat 为 None 的情况，但为了健壮性可以加个默认处理
        if winner_cat is None:
            winner_cat = random.choice(race['cats']) # 退回到随机选择

        # 以数据库中的托管下注为唯一结算依据。即使进程曾在“扣款成功、写入
        # 内存”之间中断，也不会漏掉已经成功下注的玩家。
        race_id = _ensure_race_id(group_id, race)
        race["bets"] = get_open_cat_race_bets(race_id)
        refund_rate = float(get_group_blessing_effect(
            group_id, "cat_race_loss_refund_rate", 0.0
        ))
        payouts = _calculate_race_payouts(
            race["bets"], winner_cat, refund_rate
        )
        if not settle_cat_race(race_id, payouts):
            return

        # 经济结算和胜场记录先于赛况消息完成；消息发送失败不能影响资产。
        for user_id, bet_info in race["bets"].items():
            if bet_info["cat_id"] == winner_cat["id"]:
                winnings = payouts[user_id]
                produce_item("小鱼干", winnings)
                user_data = get_or_create_user(user_id)
                new_race_wins = user_data.get("race_wins", 0) + 1
                update_user_assets_hybrid(user_id, {
                    "race_wins": new_race_wins,
                    "weekly_race_wins": user_data.get("weekly_race_wins", 0) + 1,
                })
                try:
                    await grant_achievement(bot, None, user_id, "喵界伯乐")
                    if new_race_wins >= 10:
                        await grant_achievement(
                            bot, None, user_id, "十次押中尾巴尖"
                        )
                except Exception as exc:
                    print(
                        f"[赛猫大会] 玩家 {user_id} 的胜场已结算，"
                        f"但成就检查失败: {type(exc).__name__}: {exc}"
                    )
            else:
                refund = payouts.get(user_id, 0)
                if refund > 0:
                    produce_item("小鱼干", refund)

        # 编辑消息，宣布比赛正式开始
        try:
            if race['message_id'] != 0:
                await bot.set_msg_content(message_id=race['message_id'], message=RACE_COMMENTARY_LIB["RACE_START"])
            else:
                await bot.send_group_msg(group_id=int(group_id), message=RACE_COMMENTARY_LIB["RACE_START"])
        except ActionFailed:
            print(f"[赛猫大会] 群 {group_id} 消息ID {race['message_id']} 编辑失败，后续将发送新消息。")
            race['message_id'] = 0 # 将message_id置为0，表示后续不尝试编辑
            await bot.send_group_msg(group_id=int(group_id), message=RACE_COMMENTARY_LIB["RACE_START"]) # 立即发送新消息作为替代
        await asyncio.sleep(2)


        # 开始模拟比赛动画
        track_length = 20
        positions = {cat['id']: 0 for cat in race['cats']}
        last_positions = positions.copy()
        
        # 准备合并转发的节点列表
        forward_nodes = []
        def create_node(content: str) -> dict:
            return {
                "type": "node",
                "data": {
                    "name": "年年解说员", 
                    "uin": bot.self_id,
                    "content": content,
                },
            }

        for step in range(RACE_CONFIG["RACE_STEPS"]):
            # 更新赛道上猫咪的位置
            for cat in race['cats']:
                if cat['id'] == winner_cat['id']:
                    advance = random.choice([1, 1, 1, 2, 2, 3])
                else:
                    advance = random.choice([0, 1, 1, 1, 2])
                positions[cat['id']] += advance
            
            # 动态解说生成逻辑 开始
            commentary_parts = []
            
            # 1. 对当前赛况进行排序，以分析领先/落后情况
            sorted_cats = sorted(race['cats'], key=lambda c: positions[c['id']], reverse=True)
            leader = sorted_cats[0]
            laggard = sorted_cats[-1]

            # 2. 随机组合不同类型的解说
            # (2.1) 有 30% 的几率插入一句通用解说
            if random.random() < 0.3:
                commentary_parts.append(random.choice(RACE_COMMENTARY_LIB["GENERAL"]))
            
            # (2.2) 随机挑选1-2只猫进行专属解说
            cats_to_comment = random.sample(race['cats'], k=random.randint(1, 2))
            for cat in cats_to_comment:
                # 确保猫咪的名字存在对应的专属解说
                if cat['name'] in RACE_COMMENTARY_LIB["CAT_SPECIFIC"]:
                    commentary_parts.append(random.choice(RACE_COMMENTARY_LIB["CAT_SPECIFIC"][cat['name']]))
            
            # (2.3) 根据具体情况，有 50% 的几率插入一句赛况解说
            if random.random() < 0.5:
                # 检查是否有超车发生
                overtake_found = False
                # 遍历所有猫，检查是否有从后方超越的情况
                for cat_id in positions:
                    for other_cat_id in positions:
                        if cat_id != other_cat_id:
                            # 判断是否发生超车：A猫在上一时刻落后于B猫，但在当前时刻领先于B猫
                            if last_positions[cat_id] < last_positions[other_cat_id] and positions[cat_id] > positions[other_cat_id]:
                                cat1_name = next(c['name'] for c in race['cats'] if c['id'] == cat_id)
                                cat2_name = next(c['name'] for c in race['cats'] if c['id'] == other_cat_id)
                                commentary_parts.append(random.choice(RACE_COMMENTARY_LIB["SITUATION"]["OVERTAKE"]).format(cat1_name=cat1_name, cat2_name=cat2_name))
                                overtake_found = True
                                break # 找到一个超车就够了，避免重复解说
                    if overtake_found: break
                
                # 如果没有超车，则描述领先或落后的情况
                if not overtake_found:
                    # 判断是否有并驾齐驱的情况
                    neck_and_neck_found = False
                    if len(sorted_cats) >= 2 and positions[sorted_cats[0]['id']] == positions[sorted_cats[1]['id']]:
                        # 确保是排名前二的猫咪并驾齐驱
                        cat1_name = sorted_cats[0]['name']
                        cat2_name = sorted_cats[1]['name']
                        commentary_parts.append(random.choice(RACE_COMMENTARY_LIB["SITUATION"]["NECK_AND_NECK"]).format(cat1_name=cat1_name, cat2_name=cat2_name))
                        neck_and_neck_found = True

                    if not neck_and_neck_found: # 如果没有并驾齐驱，则描述领先或落后
                        if random.random() < 0.7: # 70%几率描述领先者
                            commentary_parts.append(random.choice(RACE_COMMENTARY_LIB["SITUATION"]["LEADER"]).format(cat_name=leader['name']))
                        else: # 30%几率描述落后者
                            commentary_parts.append(random.choice(RACE_COMMENTARY_LIB["SITUATION"]["LAGGARD"]).format(cat_name=laggard['name']))
            
            last_positions = positions.copy() # 将这一行放回此处，确保下一轮循环对比时超车逻辑可用
            final_commentary = " ".join(commentary_parts)
            # 动态解说生成逻辑 结束

            # 构建消息节点
            race_display = []
            for cat in race['cats']:
                progress = min(positions[cat['id']], track_length)
                progress_bar = '█' * progress + '▒' * (track_length - progress)
                race_display.append(f"{progress_bar} {cat['id']}号-{cat['name']} {cat['emoji']}")
            
            message_content = f"🏁 赛况实录 (第{step+1}回合) 🏁\n--------------------\n" + "\n".join(race_display) + f"\n--------------------\n现场实况：{final_commentary}"
            forward_nodes.append(create_node(message_content))

        # 比赛结束，公布结果
        final_text = f"🏁 {RACE_COMMENTARY_LIB['FINISH_LINE']} ✨【{winner_cat['id']}号 - {winner_cat['name']}】✨\n（点击上方聊天记录查看年年为你转播的完整赛况喵！）"
        forward_nodes.append(create_node(final_text))

        try:
            # 尝试发送合并转发包含全部比赛过程
            await bot.send_group_forward_msg(group_id=int(group_id), messages=forward_nodes)
        except Exception as e:
            print(f"[赛猫大会] 群 {group_id} 发送合并转发失败: {e}")
            
        # 无论转发成不成功，直接在群里吼一嗓子最终结果
        await bot.send_group_msg(group_id=int(group_id), message=final_text)
        await asyncio.sleep(2)

        winners_list = []
        for user_id, bet_info in race['bets'].items():
            if bet_info['cat_id'] == winner_cat['id']:
                winnings = payouts[user_id]

                try:
                    member_info = await bot.get_group_member_info(group_id=int(group_id), user_id=int(user_id), no_cache=True)
                    nickname = member_info.get('card') or member_info.get('nickname')
                except ActionFailed:
                    nickname = f"用户{user_id}"
                winners_list.append(f"玩家「{nickname}」赢得了 {winnings} 条小鱼干！")

        # 发送结算公告
        if winners_list:
            result_message = f"{RACE_COMMENTARY_LIB['WINNER_ANNOUNCEMENT'].format(winner_name=winner_cat['name'])}\n--------------------\n" + "\n".join(winners_list)
        else:
            result_message = RACE_COMMENTARY_LIB["NO_WINNERS"]
        
        await bot.send_group_msg(group_id=int(group_id), message=result_message)

    finally:
        # 无论成功或失败，都清理掉本场比赛的状态
        if group_id in active_races:
            del active_races[group_id]
            print(f"[赛猫大会] 群 {group_id} 的比赛已结束并清理。")


@scheduler.scheduled_job("interval", minutes=1, id="refund_abandoned_cat_races")
async def recover_abandoned_cat_race_bets():
    cutoff = time.time() - (RACE_CONFIG["BETTING_DURATION"] + 900)
    refunds = refund_abandoned_cat_races(cutoff)
    if refunds:
        print(f"[赛猫大会] 已自动退还 {len(refunds)} 名玩家因异常重启遗留的下注。")

# ---
# 定时自动开启赛猫大会
# ---
# 设定每周二、周四、周六的晚上8点开启比赛
@scheduler.scheduled_job("cron", day_of_week="tue,thu,sat", hour=20, minute=0, id="schedule_cat_race_job")
async def schedule_cat_race_starter():
    """
    定时任务：在所有配置的广播群组中开启赛猫大会。
    """
    print("[定时任务] 正在启动预定的赛猫大会...")
    try:
        bot = get_bot()
    except Exception:
        print("[赛猫大会] 获取Bot实例失败，无法启动定时比赛。")
        return

    for group_id_str in GROUPS_FOR_BROADCAST:
        group_id = group_id_str # 统一使用字符串
        
        # 检查这个群是否已经有比赛了
        if group_id in active_races:
            print(f"[赛猫大会] 群 {group_id} 已有比赛正在进行，跳过本次自动开启。")
            continue

        active_races[group_id] = _create_race_state(group_id)
        cats_this_race = active_races[group_id]["cats"]

        # 构建公告
        announcement = random.choice(RACE_COMMENTARY_LIB["ANNOUNCEMENTS"])
        cat_list_text = "\n".join([f"【{c['id']}号 - {c['name']} {c['emoji']}】\n   品种: {c['breed']} | 赔率: {c['payout']}\n   介绍: {c['desc']}" for c in cats_this_race])
        
        # 使用新的下注时长
        betting_minutes = RACE_CONFIG['BETTING_DURATION'] // 60
        full_message = f"🎉 定时赛猫大会开始啦！ 🎉\n{announcement}\n--------------------\n{cat_list_text}\n--------------------\n请在【{betting_minutes}分钟】内使用 `/下注 [编号] [金额]` 来参与！"
        
        try:
            msg_info = await bot.send_group_msg(group_id=int(group_id), message=full_message)
            active_races[group_id]["message_id"] = msg_info['message_id']
            print(f"[赛猫大会] 已在群 {group_id} 成功开启定时比赛。")
            # 创建后台任务，在下注时间结束后自动开始比赛
            asyncio.create_task(run_race(bot, group_id))
        except Exception as e:
            print(f"[赛猫大会] 在群 {group_id} 开启定时比赛失败: {e}")
            del active_races[group_id] # 失败则清理
        
        await asyncio.sleep(random.uniform(5, 10)) # 避免多个群同时发送导致风控
