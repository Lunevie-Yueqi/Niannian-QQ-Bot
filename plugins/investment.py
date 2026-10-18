import time
import asyncio
import random
import datetime
from collections import Counter
from nonebot import on_command, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import GroupMessageEvent, Bot
from nonebot import get_driver
from nonebot_plugin_apscheduler import scheduler
from common.sqlite_documents import Query
from nonebot.permission import SUPERUSER

from common.data_manager import (
    db, get_or_create_user, User, update_user_assets_hybrid,
    invest_user_fish, complete_group_investment,
    cast_group_investment_vote, settle_group_investment_dividends,
)
from common.data_manager import log_item_stats, produce_item, consume_item
from .achievements import grant_achievement, grant_recorded_achievement
from common.investment_state import current_phase, normalize_group_investment
# 神社投资贡献等级体系
WEEKLY_DIVIDEND_RATE = 0.03  # 基础周分红率上调为 3%

INVESTMENT_TIERS = {
    # 门槛: { "title": "头衔", "bonus": 分红加成, "reward": {"type": "类型", "value": "值", "desc": "描述"} }
    500:   {"title": "常驻香客",       "bonus": 0.02, "reward": {"type": "currency", "value": 500, "desc": "500 小鱼干"}},
    2000:  {"title": "手水舍番人",     "bonus": 0.05, "reward": {"type": "item", "value": ("幸运四叶草饼干", 2), "desc": "【幸运四叶草饼干】x2"}},
    5000:  {"title": "鸟居的建立者",   "bonus": 0.08, "reward": {"type": "item", "value": ("鱼王面包", 2), "desc": "【鱼王面包】x2"}},
    10000: {"title": "神乐的献舞者",   "bonus": 0.12, "reward": {"type": "buff", "value": {"name": "月神之眷", "duration": 10800}, "desc": "持续3小时的强力祝福【月神之眷】"}},
    15000: {"title": "神龛的守护者",   "bonus": 0.15, "reward": {"type": "item", "value": ("命运的交易凭证", 5), "desc": "能随时召唤神秘商人的【命运的交易凭证】x5"}},
    20000: {"title": "年年的眷属",     "bonus": 0.20, "reward": {"type": "item", "value": ("猫神渔凭", 5), "desc": "能必定钓到神物的【猫神渔凭】x5"}},
    35000: {"title": "神之代行者",     "bonus": 0.25, "reward": {"type": "item_bundle", "value": [("混沌催化剂", 2), ("月神的眼泪", 2)], "desc": "【混沌催化剂】x2 和【月神的眼泪】x2"}},
    50000: {"title": "尘世的猫神",     "bonus": 0.30, "reward": {"type": "item", "value": ("梦境沙漏", 5), "desc": "能让时光倒流的传说级道具【梦境沙漏】x5"}},
}

SHRINE_BUFF_OPTIONS = {
    "1": {"name": "丰收的祭典", "emoji": "🌾", "description": "所有成员每日 `/签到` 的小鱼干收益永久提升至10-30条。"},
    "2": {"name": "渔获的恩泽", "emoji": "🎣", "description": "所有成员 `/钓鱼` 时，钓到垃圾的概率永久降低70%！"},
    "3": {"name": "繁荣的商路", "emoji": "🤝", "description": "所有成员 `/转账` 的手续费永久从5%降低至1%！"},
    "4": {"name": "工匠的灵光", "emoji": "🛠️", "description": "所有成员 `/合成` 道具时，永久免除50%手续费！"},
    "5": {"name": "胜利的预兆", "emoji": "🏁", "description": "所有成员参与 `/开启赛猫`，若下注失败，将永久返还25%的下注金额！"},
    "6": {"name": "信用的加护", "emoji": "📜", "description": "所有成员申请 `/借钱` 时，所有贷款选项的利息永久降低30%！"},
    "7": {"name": "神明的怜悯", "emoji": "🙏", "description": "所有成员使用 `/恳求` 时，基础成功率永久提升15%！"},
    "8": {"name": "神启的宝运", "emoji": "🔮", "description": "所有成员进行 `/扭蛋` 时， SR、SSR、UR 奖品的出现权重永久提升50%！这将使SR及以上获取率从约29%提升至约38%！"},
}

# 定义投资项目
INVESTMENT_PROJECTS = {
    "神社扩建": {
        "target": 20000,
        "description": "众人拾柴火焰高，一起为神社的未来添砖加瓦吧！完成后将从备选祝福中永久激活一个！使用 /神社祝福 查看详情。！",
    }
}

INVESTMENT_PROJECTS_PHASE_2 = {
    "神殿拔擢": {
        "target": 200000,
        "description": "神社的力量已经不足以承载我们的羁绊了！让我们一起将它升级为宏伟的‘神殿’，解锁能改变世界法则的奇迹祝福吧！",
    }
}

# 【第二期】神殿祝福选项
SHRINE_BUFF_OPTIONS_PHASE_2 = {
    "1": {"name": "神龛的低语", "emoji": "🏡", "description": "“家是心灵的港湾喵~”所有成员的「/打工」与「/家园工作」冷却时间永久缩短20%，并且每日从家具和舒适度获得的被动收益永久提升20%！"},
    "2": {"name": "月光的恩泽", "emoji": "🌙", "description": "“月亮大人会保佑每一颗努力生长的种子~”所有成员的「/种植」基础变异概率永久提升20%，并且所有作物的成熟时间永久缩短20%！"},
    "3": {"name": "星辰的指引", "emoji": "✨", "description": "“向着星辰与深渊！...不对，是向着宝藏出发！”所有成员每日可额外进行一次「/探险」，并且在探险中获得稀有道具的概率永久提升！"},
    "4": {"name": "潮汐的恩赐", "emoji": "🎣", "description": "“大海的宝藏，我全都要！”所有成员的「/钓鱼」体力消耗永久-5（从10降至5），并且通过「/请求钓鱼」恢复的体力永久+50%（从20增至30），同时大幅提高每日钓鱼上限！"},
    "5": {"name": "匠心的神运", "emoji": "🛠️", "description": "“我看到啦！幸运的猫神正在你的肩膀上打盹呢！”所有成员的「/合成」与「/烹饪」成功率永久+20%，且所有配方的小鱼干手续费永久减免50%！"},
    "6": {"name": "命运的启示", "emoji": "🌈", "description": "“非酋什么的，不存在的！”为所有成员永久开启「十连扭蛋SSR保底」系统！个人每日累计5次十连抽未获得SSR及以上奖励，下次十连必出SSR！"},
    "7": {"name": "猫神的财宝", "emoji": "💰", "description": "“小鱼干！更多的小鱼干！”财富的神迹降临了！所有成员从「/签到」、「/打工」和「/家园工作」中获得的小鱼干基础收益永久提升20%！"},
}

# 获取或创建群组数据的辅助函数
def get_or_create_group(group_id: str):
    Group = Query()
    group_table = db.table('groups')
    result = group_table.get(Group.id == group_id)
    if result:
        normalized, changed = normalize_group_investment(dict(result), str(group_id))
        if changed:
            group_table.update(normalized, Query().id == str(group_id))
        return normalized
    else:
        # 新群从第一阶段开始；每个群拥有完全独立的进度、投票与祝福。
        new_group_data = {
            'id': str(group_id), 'investment_stage': 1, 'investments': {},
            'active_buffs': [], 'shrine_buff_votes': {}, 'shrine_vote_stage': 1,
        }
        group_table.insert(new_group_data)
        return new_group_data


def _phase_config(group_data: dict):
    phase = current_phase(group_data)
    if phase == 1:
        return 1, "神社扩建", INVESTMENT_PROJECTS["神社扩建"], SHRINE_BUFF_OPTIONS
    if phase == 2:
        return 2, "神殿拔擢", INVESTMENT_PROJECTS_PHASE_2["神殿拔擢"], SHRINE_BUFF_OPTIONS_PHASE_2
    return None, None, None, None

invest_matcher = on_command("投资", aliases={"集体投资"}, priority=5, block=True)
@invest_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    group_id = str(event.group_id)
    
    try:
        amount = int(args.extract_plain_text().strip())
        if amount <= 0:
            await matcher.finish("投资金额必须是正数哦！")
            return
    except ValueError:
        await matcher.finish("欸？要投资多少小鱼干呀？请告诉年年一个数字哦，格式是「/投资 [数量]」喵~")
        return
    
    group_data = get_or_create_group(group_id)
    group_table = db.table('groups')

    phase, project_name, project_details, current_buff_options = _phase_config(group_data)
    if phase is None:
        await matcher.finish("我们神殿的力量已经达到了顶峰！感谢每一位贡献者，现在是享受祝福的时刻啦！")
        return

    # 扣款、群进度、个人群贡献和终身贡献必须同时成功或同时回滚。
    target = project_details['target']
    try:
        investment_result = invest_user_fish(
            user_id, group_id, amount, phase, project_name, target, INVESTMENT_TIERS
        )
    except ValueError as error:
        if "phase changed" in str(error) or "target reached" in str(error):
            await matcher.finish("投资阶段刚刚被其他成员完成啦！请重新查看「/投资进度」后再试一次喵~")
        elif "remaining target" in str(error):
            group_data = get_or_create_group(group_id)
            progress = group_data.get('investments', {}).get(project_name, {})
            current = int(progress.get('total', 0)) if isinstance(progress, dict) else int(progress or 0)
            await matcher.finish(f"这个阶段只差 {max(0, target - current)} 条小鱼干就完成啦！请不要投入超过剩余目标的数量喵~")
        else:
            await matcher.finish("喵呜！你的小鱼干好像不太够呢...攒多一点再来为神社添砖加瓦吧！")
        return
    consume_item("小鱼干", amount)
    current_total = investment_result["current_total"]
    personal_total = investment_result["personal_total"]
    new_lifetime_total = investment_result["lifetime_total"]

    if new_lifetime_total >= 5000:
        await grant_achievement(bot, event, user_id, "赛钱箱的头号金主")
    if new_lifetime_total >= 50000:
        await grant_achievement(bot, event, user_id, "每一块砖都认得你")

    response_text = (
        f"哇！太谢谢你啦！你为【{project_name}】项目贡献了 {amount} 条亮晶晶的小鱼干！年年代表月亮大人感谢你~！\n"
        f"当前总进度: {current_total} / {target} ({current_total/target:.2%})\n"
        f"--------------------\n"
        f"使用「/我的投资」看看自己贡献了多少\n"
        f"使用「/神社祝福」偷看未来的奇迹祝福\n"
        f"使用「/祝福票数」为你心仪的祝福加油打气！"
    )

    milestone_bonuses = investment_result.get("milestone_bonuses", [])
    if investment_result.get("reward_fish", 0):
        produce_item("小鱼干", investment_result["reward_fish"])
    for item_name, quantity in Counter(investment_result.get("reward_items", [])).items():
        produce_item(item_name, quantity)

    if milestone_bonuses:
        response_text += "\n\n" + "\n".join(milestone_bonuses)

    # 确保无论如何都发送回执消息
    await matcher.send(response_text)

    # 当投资目标达成时
    if current_total >= target:
        bot = get_bot()
        # 重新获取最新的群组数据
        group_data = get_or_create_group(group_id) 
        votes_data = group_data.get('shrine_buff_votes', {})
        chosen_buff_id = None
        vote_summary = "本阶段还没有收到有效投票，猫神从备选祝福中作出了选择！"

        if votes_data:
            # 找出票数最高的选项(们)
            max_votes = -1
            top_voted_ids = []
            for buff_id, data in votes_data.items():
                # 确保检查的ID在当前阶段的祝福池里
                if buff_id in current_buff_options:
                    current_votes = data.get('votes', 0)
                    if current_votes > max_votes:
                        max_votes = current_votes
                        top_voted_ids = [buff_id]
                    elif current_votes == max_votes:
                        top_voted_ids.append(buff_id)
            
            if top_voted_ids: # 确保有有效的投票
                top_choice_id = random.choice(top_voted_ids)
                # 从当前阶段的祝福池里获取信息
                top_voted_info = current_buff_options[top_choice_id]
                vote_summary = f"经过统计，【{top_voted_info['name']}】获得了最多的票数！猫神听取了大家的愿望..."
                chosen_buff_id = top_choice_id

        if not chosen_buff_id:
            # 从当前阶段的祝福池里随机选择
            chosen_buff_id = random.choice(list(current_buff_options.keys()))

        # 从当前阶段的祝福池里获取最终信息
        chosen_buff_info = current_buff_options[chosen_buff_id]

        blessing = {
            "name": chosen_buff_info['name'],
            "type": "permanent_shrine_buff",
            "permanent": True,
            "stage": phase,
        }
        completed = complete_group_investment(
            group_id, phase, project_name, target, blessing
        )
        if completed:
            await bot.send_group_msg(group_id=int(group_id), message=f"🎉🎉🎉 目标达成！【{project_name}】已完成！\n{vote_summary}")
            await asyncio.sleep(2)
            await bot.send_group_msg(group_id=int(group_id), message=f"最终决定赐予本群的祝福是——\n✨ **{chosen_buff_info['name']} {chosen_buff_info['emoji']}** ✨\n效果：{chosen_buff_info['description']}\n（这是一个永久的祝福！）")

# 查询个人投资指令
my_investment_matcher = on_command("我的投资", aliases={"查询投资"}, priority=5, block=True)
@my_investment_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    group_id = str(event.group_id)
    group_data = get_or_create_group(group_id)
    

    records = []
    for project_name in ("神社扩建", "神殿拔擢"):
        progress = group_data.get('investments', {}).get(project_name, {})
        if isinstance(progress, dict):
            amount = int(progress.get('contributors', {}).get(user_id, 0))
            if amount > 0:
                records.append(f"【{project_name}】{amount} 条")

    if records:
        await matcher.finish("我看看...找到了喵！你在本群的投资记录是：\n" + "\n".join(records) + "\n每一条小鱼干都闪耀着你的心意哦~谢谢你！")
    else:
        await matcher.finish(f"喵？年年翻了翻账本，好像还没有你的投资记录呢...快使用「/投资 [金额]」来和大家一起建设我们的家园吧！")

# 查询总进度的指令
progress_matcher = on_command("投资进度", priority=5, block=True)
@progress_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id)
    group_data = get_or_create_group(group_id)
    

    phase, project_name, project_details, _ = _phase_config(group_data)
    active_names = [buff.get('name') for buff in group_data.get('active_buffs', []) if isinstance(buff, dict)]
    blessing_text = "、".join(name for name in active_names if name) or "暂无"
    if phase is None:
        await matcher.finish(f"我们神殿的力量已经达到了顶峰！太棒啦！\n本群当前永久祝福：{blessing_text}")
        return
    progress = group_data.get('investments', {}).get(project_name, {})
    current_progress = int(progress if isinstance(progress, int) else progress.get("total", 0))
    target = project_details['target']
    await matcher.send(
        f"当前项目【{project_name}】投资进度: {current_progress} / {target} ({current_progress/target:.2%})\n"
        f"本群当前永久祝福：{blessing_text}"
    )

@scheduler.scheduled_job(
    "cron", day_of_week="mon", hour=5, minute=20,
    id="weekly_investment_dividends"
)
async def settle_weekly_dividends():
    """每周结算投资分红，并以合并转发发送结果。"""
    bot = get_bot()
    print("[定时任务] 开始执行每周投资分红结算 (V2.2)...")
    
    groups_table = db.table('groups')
    all_groups = groups_table.all()

    # 辅助函数：创建转发节点
    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年财务总管",
                "uin": bot.self_id,
                "content": content,
            },
        }

    for group_data in all_groups:
        group_id = group_data['id']
        group_data = get_or_create_group(group_id)
        phase, project_name, _, _ = _phase_config(group_data)
        if int(group_data.get('investment_stage', 1)) == 3:
            # 两阶段都完成后，第二阶段的长期分红仍继续结算。
            phase, project_name = 3, "神殿拔擢"
        if not phase or not project_name:
            continue
        investments = group_data.get('investments', {})
        project_progress = investments.get(project_name)

        if not project_progress or project_progress.get("total", 0) == 0 or not project_progress.get("contributors"):
            continue

        iso_week = datetime.date.today().isocalendar()
        settlement_key = f"{iso_week.year}-W{iso_week.week:02d}"
        tier_rules = {
            threshold: {"title": info["title"], "bonus": info["bonus"]}
            for threshold, info in INVESTMENT_TIERS.items()
        }
        settlement = settle_group_investment_dividends(
            group_id, phase, project_name, settlement_key,
            WEEKLY_DIVIDEND_RATE, tier_rules,
        )
        if settlement is None:
            continue
        total_investment = settlement["total_investment"]
        dividend_pool = settlement["dividend_pool"]

        has_awarded_anything = False
        forward_nodes = []
        
        # 头部节点
        header_text = (
            f"🎉 年年神社投资周报 🎉\n"
            f"本周【{project_name}】项目分红结算！\n"
            f"基于总投资额 {total_investment} 条小鱼干，本周分红池总计: {dividend_pool} 条小鱼干！\n"
            f"以下是各位投资人的收益与福利详情："
        )
        forward_nodes.append(create_node(header_text))

        user_details_chunk = [] # 用于把多个用户合并到一个节点，避免节点过多被TX拦截

        for award in settlement["awards"]:
            user_id = award["user_id"]
            personal_amount = award["personal_amount"]
            user = get_or_create_user(user_id)
            user_name = user.get('custom_nickname') or user.get('id')
            current_title = award["title"]
            bonus_multiplier = award["bonus_multiplier"]
            dividend = award["dividend"]
            
            item_announcement = "里程碑奖励已在投资时即时发放！"

            if dividend > 0:
                has_awarded_anything = True

            if personal_amount > 0:
                has_awarded_anything = True

            user_str = f"> 【{current_title}】{user_name}\n  分红: {dividend}鱼干 (加成{(bonus_multiplier-1.0):.0%}) | {item_announcement}"
            user_details_chunk.append(user_str)

            # 每凑满5个人，塞入一个新的转发节点，防止单节点过长
            if len(user_details_chunk) >= 5:
                forward_nodes.append(create_node("\n".join(user_details_chunk)))
                user_details_chunk = []

        # 把剩下的尾巴塞进去
        if user_details_chunk:
            forward_nodes.append(create_node("\n".join(user_details_chunk)))

        if has_awarded_anything:
            footer_text = "感谢各位的慷慨解囊！你们的贡献头衔已更新！\n（使用「/我的信息」可查看头衔）"
            forward_nodes.append(create_node(footer_text))
            try:
                await bot.send_group_forward_msg(group_id=int(group_id), messages=forward_nodes)
                await asyncio.sleep(1)
            except Exception as e:
                print(f"[投资分红] 向群 {group_id} 发送合并转发失败: {e}。将降级为长文本发送...")
                fallback_text = "\n\n".join([node['data']['content'] for node in forward_nodes])
                await bot.send_group_msg(group_id=int(group_id), message=fallback_text)

    print("[定时任务] 每周投资分红结算完成 (V2.2)。")

# 指令：/神社祝福
shrine_buffs_preview_matcher = on_command("神社祝福", aliases={"扩建预览"}, priority=5, block=True)
@shrine_buffs_preview_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher): # 增加 bot 参数
    group_id = str(event.group_id)
    group_data = get_or_create_group(group_id)

    phase, _, _, current_buff_options = _phase_config(group_data)
    
    # 辅助函数：创建转发节点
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

    if phase == 1:
        forward_nodes.append(create_node("哼，想知道神社扩建后有什么好处吗？喏，都在这里了！"))
        for id, buff in SHRINE_BUFF_OPTIONS.items():
            forward_nodes.append(create_node(f"【{id}】 {buff['name']} {buff['emoji']}\n效果: {buff['description']}"))
        forward_nodes.append(create_node("投资完成后，将从以上祝福中永久激活一个！\n使用 `/投票祝福 [编号]` 为你喜欢的祝福投票，票数最高的祝福有更大几率被选中哦！"))
    elif phase == 2:
        forward_nodes.append(create_node("喵~！我们的神社正在向着更宏伟的神殿迈进！完成后，我们可以获得下面这些更~厉害的祝福哦！"))
        for id, buff in SHRINE_BUFF_OPTIONS_PHASE_2.items():
            forward_nodes.append(create_node(f"【{id}】 {buff['name']} {buff['emoji']}\n效果: {buff['description']}"))
        forward_nodes.append(create_node("快来为你心仪的神殿祝福投上一票吧！使用 `/投票祝福 [编号]`！"))
    else:
        active_names = [buff.get('name') for buff in group_data.get('active_buffs', []) if isinstance(buff, dict)]
        forward_nodes.append(create_node("本群两个投资阶段都已完成啦！\n当前永久祝福：" + ("、".join(active_names) or "暂无")))
        
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        print(f"[神社祝福] 发送合并转发失败: {e}，降级为普通消息。")
        fallback_text = "\n".join([node['data']['content'] for node in forward_nodes])
        await matcher.finish(fallback_text)

# 指令：/投票祝福 [编号]
shrine_buff_vote_matcher = on_command("投票祝福", priority=5, block=True)
@shrine_buff_vote_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    group_id = str(event.group_id)
    

    group_data = get_or_create_group(group_id)
    
    phase, _, _, current_buff_options = _phase_config(group_data)
    if phase is None:
        await matcher.finish("本群的投资阶段已经全部完成，不需要再投票啦！")
        return

    vote_id = args.extract_plain_text().strip()
    if not vote_id or vote_id not in current_buff_options: # 使用当前阶段的祝福池判断
        await matcher.finish("请输入有效的祝福编号哦！使用 `/神社祝福` 查看所有选项。")
        return

    try:
        recorded, previous_id = cast_group_investment_vote(
            group_id, user_id, phase, vote_id
        )
    except ValueError:
        await matcher.finish("投票阶段刚刚发生变化，请重新使用 `/神社祝福` 查看选项哦！")
        return
    if not recorded:
        voted_buff_name = current_buff_options.get(previous_id, {}).get('name', '某个祝福')
        await matcher.finish(f"你已经为【{voted_buff_name}】投过票啦，每人只有一票哦！")
        return

    await grant_recorded_achievement(
        get_bot(),
        event,
        user_id,
        "investment_first_vote",
        "把愿望压在票角",
        {"group_id": group_id, "phase": phase, "vote_id": vote_id},
    )
    
    chosen_buff_name = current_buff_options[vote_id]['name']
    await matcher.finish(f"投票成功！你为【{chosen_buff_name}】投出了宝贵的一票！")

# 指令：/祝福票数
shrine_buff_results_matcher = on_command("祝福票数", aliases={"查看投票"}, priority=5, block=True)
@shrine_buff_results_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id)
    group_data = get_or_create_group(group_id)
    votes = group_data.get('shrine_buff_votes', {})
    
    if not votes:
        await matcher.finish("现在还没有人为任何祝福投票哦，快来投出第一票吧！")
        return
        
    phase, _, _, current_buff_options = _phase_config(group_data)
    if phase is None:
        await matcher.finish("本群的投资阶段已经全部完成啦！")
        return
    project_type = "神殿祝福" if phase == 2 else "神社祝福"
    
    response = f"目前{project_type}的投票情况如下：\n--------------------\n"
    # 按票数从高到低排序
    sorted_votes = sorted(votes.items(), key=lambda item: item[1].get('votes', 0), reverse=True)
    
    for buff_id, data in sorted_votes:
        # 从当前阶段的祝福列表中获取信息
        buff_info = current_buff_options.get(buff_id)
        if buff_info:
            response += f"【{buff_info['name']}】: {data.get('votes', 0)} 票\n"
            
    response += f"--------------------\n票数最高的祝福有更大几率在{project_type.replace('祝福','')}完成后被激活哦！"
    await matcher.finish(response)


from nonebot.adapters.onebot.v11 import MessageSegment
from nonebot import get_driver # 导入驱动器以获取配置

# ---
# 管理员指令：修正用户累计投资额。
# ---
admin_invest_adjust = on_command(
    "修正投资",
    aliases={"投资补偿", "手动投资"},
    permission=SUPERUSER, 
    priority=2, 
    block=True
)

@admin_invest_adjust.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    # 1. 权限检查：只有超级用户才能执行
    if str(event.user_id) not in get_driver().config.superusers:
        await matcher.finish("喵？这个指令只有年年的专属管理员才能使用哦！")
        return

    # 2. 解析参数：@用户 + 金额 或 QQ号 + 金额
    target_user_id = ""
    amount_to_add = 0
    
    # 遍历消息段的逻辑，使用 seg.type 进行判断
    for seg in args:
        if seg.type == "text": # 使用 seg.type == "text"
            # 尝试从文本部分解析金额
            text_content = seg.data["text"].strip()
            if text_content:
                try:
                    amount_to_add = int(text_content)
                except ValueError:
                    pass # 如果不是数字，则忽略
        elif seg.type == "at": # 使用 seg.type == "at"
            target_user_id = str(seg.data["qq"])

    # 如果没有@，则尝试解析 "QQ号 金额" 格式
    if not target_user_id:
        plain_text_parts = args.extract_plain_text().strip().split()
        if len(plain_text_parts) >= 2:
            target_user_id = plain_text_parts[0]
            try:
                amount_to_add = int(plain_text_parts[1])
            except ValueError:
                await matcher.finish("金额格式不正确哦，请确保第二个参数是数字。用法：/修正投资 [QQ号] [金额]")
                return
        
    # 3. 参数校验
    if not target_user_id or amount_to_add <= 0:
        await matcher.finish(
            "指令格式好像不对哦！\n"
            "用法1: /修正投资 @某个用户 [要补偿的金额]\n"
            "用法2: /修正投资 [用户的QQ号] [要补偿的金额]"
        )
        return

    # 4. 执行核心逻辑
    user_data = get_or_create_user(target_user_id)
    current_total = user_data.get('lifetime_investment', 0)
    new_total = current_total + amount_to_add
    
    # 更新数据库
    update_user_assets_hybrid(target_user_id, {'lifetime_investment': new_total})
    
    # 5. 发送成功反馈
    await matcher.send(
        f"操作成功！喵~\n"
        f"--------------------\n"
        f"已为用户 {target_user_id} 补偿了 {amount_to_add} 点终身投资额。\n"
        f"旧数额: {current_total}\n"
        f"新数额: {new_total}\n"
        f"--------------------\n"
        f"该用户的奖励阶梯已修正！"
    )
