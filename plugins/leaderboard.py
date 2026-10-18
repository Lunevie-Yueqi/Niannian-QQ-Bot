import time
import asyncio
import random
import datetime

from nonebot import on_command, get_bot
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot_plugin_apscheduler import scheduler
from common.sqlite_documents import Query

# 统一整理导入项
from common.config import GROUPS_FOR_BROADCAST, bot_state
from common.data_manager import db, User, get_all_interacted_users_in_group, get_all_users_data, prepare_weekly_stats, finalize_weekly_stats
from common.bot_helpers import get_user_nickname

# 读取 bot_state 的辅助函数
def get_bot_state():
    """读取 SQLite 中的运行状态。"""
    return bot_state

# 排行榜辅助函数
async def generate_leaderboard(title: str, data_key: str, unit: str, top_n: int, group_id: str, winner_title: str = "") -> str:
    """生成排行榜文本的通用函数"""
    try:
        bot = get_bot()
    except Exception:
        return "机器人实例获取失败，暂时无法生成排行榜。"

    users_in_group_ids = get_all_interacted_users_in_group(group_id)
    if not users_in_group_ids:
        return f"【{title}】\n本群目前还没有人上榜哦，快来和年年互动吧！"

    all_users = get_all_users_data()
    group_users_data = [u for u in all_users if u['id'] in users_in_group_ids]
    
    valid_users = [u for u in group_users_data if u.get(data_key, 0) > 0]
    
    if not valid_users:
        return f"【{title}】\n本群目前还没有人上榜哦，快去创造历史吧！"

    sorted_users = sorted(valid_users, key=lambda u: u.get(data_key, 0), reverse=True)
    
    board_text = f"🏆 {title} 🏆\n--------------------\n"
    
    for i, user in enumerate(sorted_users[:top_n]):
        nickname = await get_user_nickname(bot, int(group_id), int(user['id']))
        score = user.get(data_key, 0)
        
        rank_emoji = ""
        if i == 0: rank_emoji = "🥇"
        elif i == 1: rank_emoji = "🥈"
        elif i == 2: rank_emoji = "🥉"
        else: rank_emoji = f" {i+1}. "
        
        display_name = f"「{nickname}」"
        if i == 0 and winner_title:
            display_name += f" - {winner_title}"

        board_text += f"{rank_emoji} {display_name} - {score} {unit}\n"
        
    return board_text

# 排行榜指令
@on_command("富豪榜", priority=5, block=True).handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id) 
    board = await generate_leaderboard("小鱼干富豪榜", "fish_count", "条", 5, group_id, "鱼干大亨")
    await matcher.send(board)

@on_command("决斗王", priority=5, block=True).handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id)
    board = await generate_leaderboard("本周决斗王榜", "weekly_duel_wins", "胜", 3, group_id, "本周常胜将军")
    await matcher.send(board)

@on_command("天选之人", priority=5, block=True).handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id) 
    board = await generate_leaderboard("天选之人榜", "roulette_losses", "次", 3, group_id, "轮盘赌神")
    await matcher.send(board + "\n（轮盘中奖次数最多的人）")
    
@on_command("贴贴榜", aliases={"好感度排行"}, priority=5, block=True).handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id) 
    board = await generate_leaderboard("年年贴贴榜", "favorability", "点好感", 5, group_id, "年年最爱")
    await matcher.send(board)

@on_command("汪汪榜", aliases={"欧皇榜"}, priority=5, block=True).handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id)
    board = await generate_leaderboard("上周汪汪榜", "weekly_fish_gain", "条", 3, group_id, "天选招财猫")
    await matcher.send(board + "\n（年年点评：哼，运气真好...上周赚了这么多，下次记得分我一点！）")

@on_command("苦主榜", aliases={"非酋榜"}, priority=5, block=True).handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id)
    board = await generate_leaderboard("上周苦主榜", "weekly_fish_loss", "条", 3, group_id, "年年的ATM")
    await matcher.send(board + "\n（年年点评：哇！你花钱的样子真帅！下次买好吃的可以带上我吗？）")


# 依次更新数据、发送周报并重置每周计数。
@scheduler.scheduled_job("cron", day_of_week="mon", hour=10, minute=0, id="weekly_reset_and_report")
async def weekly_reset_and_report():
    print("[周度任务] 开始执行周度数据结算、播报与重置任务...")
    bot = get_bot()
    bot_state = get_bot_state()
    iso_week = datetime.date.today().isocalendar()
    period_key = f"{iso_week.year}-W{iso_week.week:02d}"

    # 步骤 1: 仅计算并保存盈亏快照 (保证周报的汪汪/苦主榜是最新的)
    prepare_weekly_stats(period_key)

    print("[周度任务] 步骤1完成：盈亏结算完毕，开始生成并发送群周报...")

    # 步骤 2: 生成并发送周报
    report_title = "📢 年年周报来啦！看看上周本群的明星都是谁！ 📢\n"
    for group_id in GROUPS_FOR_BROADCAST:
        if str(group_id) in bot_state.get("disabled_groups", []):
            print(f"[广播屏蔽] 跳过向被屏蔽的群聊 {group_id} 发送周报。")
            continue
        try:
            rich_board = await generate_leaderboard("小鱼干富豪榜", "fish_count", "条", 5, group_id, "鱼干大亨")
            fav_board = await generate_leaderboard("年年贴贴榜", "favorability", "点好感", 5, group_id, "年年最爱")
            gain_board = await generate_leaderboard("上周汪汪榜", "weekly_fish_gain", "条", 3, group_id, "天选招财猫")
            loss_board = await generate_leaderboard("上周苦主榜", "weekly_fish_loss", "条", 3, group_id, "年年的ATM")
            
            # 按本周决斗胜场排名。
            duel_board = await generate_leaderboard("本周决斗王榜", "weekly_duel_wins", "胜", 3, group_id, "常胜将军")
            race_board = await generate_leaderboard("本周慧眼识猫榜", "weekly_race_wins", "次冠军", 3, group_id, "本周相马大师")

            full_report = (
                f"{report_title}\n"
                f"{rich_board}\n\n"
                f"{fav_board}\n\n"
                f"{gain_board}\n\n"
                f"{loss_board}\n\n"
                f"{duel_board}\n\n"
                f"{race_board}\n\n"
                f"（新的一周开始了，各项周榜累计数据已为您自动重置！）"
            )
            
            await bot.send_group_msg(group_id=int(group_id), message=full_report)
            await asyncio.sleep(random.uniform(7, 12))
        except Exception as e:
            print(f"向群 {group_id} 发送周报失败: {e}")

    print("[周度任务] 步骤2完成：周报已全部发送，开始清理上周累积数据...")

    # 步骤 3: 播报完毕后，安全清零周度胜场等数据，迎接新的一周
    finalize_weekly_stats(period_key)

    print("[周度任务] 步骤3完成：周度数据结算与快照更新全部搞定！")
