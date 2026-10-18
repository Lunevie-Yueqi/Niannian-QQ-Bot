import datetime
import time
import asyncio
from nonebot import on_command, get_driver, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment


from common.data_manager import get_or_create_user, get_relationship_tier, update_user_assets_hybrid, claim_daily_task_reward, settle_ai_action_batch, interaction_repository
from common.bot_helpers import get_ai_reply
from common.config import bot_state, save_bot_state, MASTER_ID, get_niannian_life_summary, refresh_bot_state_cache, get_reply_frequency_profile
from common.ai_interaction import parse_action_directives, validate_target_uids
from common.niannian_life import format_life_memory_context
from common.persona_rules import NIANNIAN_PERSONA_RULES
from plugins.achievements import (
    grant_backfillable_achievements,
    record_achievement_event,
)


DAILY_ACHIEVEMENT_NAMES = {
    "今天一件也没落下",
    "七张没有缺角的日历",
    "一个月的晚安",
    "坏天气也没有失约",
}

# 尝试导入调度器，用于定时任务
try:
    from nonebot_plugin_apscheduler import scheduler
    APS_AVAILABLE = True
except ImportError:
    APS_AVAILABLE = False
    print("【警告】未找到 `nonebot-plugin-apscheduler`，定时任务功能将不可用。")


# ---
# 任务定义
# ---
# 定义任务列表
# 'id': 任务的唯一标识符
# 'description': 任务的描述，会展示给用户
# reward 为可选的单项奖励；当前按完成任务数量统一发奖。
TASKS = [
    {'id': 'chat', 'description': '和年年聊天 (@年年)'},
    {'id': 'feed', 'description': '投喂年年一次 (/投喂)'},
    {'id': 'fishing', 'description': '进行一次钓鱼 (/钓鱼)'},
    {'id': 'lottery', 'description': '进行一次祈愿 (/祈愿)'},
    {'id': 'myinfo', 'description': '查看一次自己的状态 (/我的信息)'},
]
# 定义完成多少个任务可以领取最终奖励
TASKS_TO_CLAIM_REWARD = 3
# 定义最终奖励的小鱼干数量
FINAL_REWARD = 50

# ---
# 更新任务进度 (此函数将从其他插件调用)
# ---
def update_task_progress(user_id: str, task_id: str):
    """
    更新用户的每日任务进度。
    这是本插件对外的唯一接口，实现了低耦合。
    """
    user_id = str(user_id)
    user = get_or_create_user(user_id)
    today_str = str(datetime.date.today())
    
    tasks_data = user.get('daily_tasks', {})

    # 1. 如果记录的不是今天的任务，就重置
    if tasks_data.get('last_reset_date') != today_str:
        tasks_data = {
            'last_reset_date': today_str,
            'completed_tasks': [],
            'reward_claimed': False
        }

    # 2. 如果任务今天还没完成，就标记为完成
    if task_id not in tasks_data['completed_tasks']:
        tasks_data['completed_tasks'].append(task_id)
        updates = {'daily_tasks': tasks_data}
        if len(set(tasks_data['completed_tasks'])) >= len(TASKS):
            full_dates = list(user.get('daily_full_clear_dates') or [])
            if today_str not in full_dates:
                full_dates.append(today_str)
            updates['daily_full_clear_dates'] = full_dates
            if "【大凶】" in str(user.get('daily_fortune', '')):
                record_achievement_event(
                    user_id,
                    "daily_bad_fortune_full_clear",
                    {"date": today_str},
                )
        # 3. 更新数据库
        update_user_assets_hybrid(user_id, updates)
        print(f"[每日任务] 用户 {user_id} 完成了任务: {task_id}")


# ---
# 指令处理：/每日任务
# ---
daily_tasks_matcher = on_command("每日任务", aliases={"今日任务", "任务"}, priority=5, block=True)

@daily_tasks_matcher.handle()
async def handle_daily_tasks(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    today_str = str(datetime.date.today())
    
    tasks_data = user.get('daily_tasks', {})

    # 同样，在处理指令时也检查一次日期，确保数据是最新的
    if tasks_data.get('last_reset_date') != today_str:
        tasks_data = {
            'last_reset_date': today_str,
            'completed_tasks': [],
            'reward_claimed': False
        }
        update_user_assets_hybrid(user_id, {'daily_tasks': tasks_data})

    completed_count = len(tasks_data.get('completed_tasks', []))
    await grant_backfillable_achievements(
        bot, event, user_id, DAILY_ACHIEVEMENT_NAMES
    )
    
    # 构建任务列表消息
    response = "--- 年年的每日委托 ---\n"
    for task in TASKS:
        status_icon = "✅" if task['id'] in tasks_data['completed_tasks'] else "⏳"
        response += f"{status_icon} {task['description']}\n"
    
    response += "--------------------\n"
    response += f"今日完成进度: {completed_count}/{len(TASKS)}\n"
    
    # 判断是否可以领取奖励
    if tasks_data.get('reward_claimed'):
        response += "你今天已经领取过奖励啦，明天再来吧！"
    elif completed_count >= TASKS_TO_CLAIM_REWARD:
        response += f"已达成目标！快使用「/领取任务奖励」来领取 {FINAL_REWARD} 条小鱼干吧！"
    else:
        response += f"再完成 {TASKS_TO_CLAIM_REWARD - completed_count} 个任务就可以领取最终奖励啦！"
        
    await matcher.finish(response)

# ---
# 指令处理：/领取任务奖励
# ---
claim_reward_matcher = on_command("领取任务奖励", aliases={"领取奖励"}, priority=5, block=True)

@claim_reward_matcher.handle()
async def handle_claim_reward(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    tasks_data = user.get('daily_tasks', {})

    today_str = str(datetime.date.today())
    if tasks_data.get('last_reset_date') != today_str:
        await matcher.finish("这些是昨天的委托记录啦，请先完成今天的任务再来领取哦！")
        return
    
    # 各种检查，防止重复领取或未完成就领取
    if tasks_data.get('reward_claimed'):
        await matcher.finish("你今天已经领取过奖励了，不要太贪心哦！")
        return

    completed_count = len(tasks_data.get('completed_tasks', []))
    if completed_count < TASKS_TO_CLAIM_REWARD:
        await matcher.finish(f"还不行哦，你还需要再完成 {TASKS_TO_CLAIM_REWARD - completed_count} 个任务才能领取奖励。")
        return

    try:
        new_fish_count = claim_daily_task_reward(
            user_id, today_str, TASKS_TO_CLAIM_REWARD, FINAL_REWARD
        )
    except ValueError:
        await matcher.finish("任务领取状态刚刚发生了变化，请重新查看今日任务哦！")
        return

    await grant_backfillable_achievements(
        bot, event, user_id, DAILY_ACHIEVEMENT_NAMES
    )
    
    await matcher.finish(MessageSegment.at(user_id) + f"恭喜你完成了今天的委托！年年奖励你 {FINAL_REWARD} 条小鱼干！\n你现在一共有 {new_fish_count} 条啦！")


# ---
# 注入动态记忆提炼与压缩系统 (Memory Stream)
# ---
driver = get_driver()

def create_compression_prompt(user_name: str, old_profile: str, recent_chats: list) -> str:
    """构建用于记忆压缩的 Prompt"""
    chats_str = "\n".join(recent_chats)
    import datetime
    current_date = datetime.date.today().strftime("%Y年%m月%d日")
    return f"""现在是深夜，你是傲娇又温柔的猫娘“年年”。你正抱着你的小猪存钱罐，在被窝里偷偷写日记。
今天，那个叫「{user_name}」的家伙又来找你说话了。

【当前系统日期】：{current_date}

【旧版档案】（如果为空，说明是新用户）：
{old_profile}

【今天的新聊天记录】：
{chats_str}

【任务要求】：
1. 【沉浸视角】：请完全用你的第一人称（“我”、“年年”）来写。写下你真实的喜怒哀乐，Ta今天做了什么让你开心、心疼、或者生气想挠Ta的事？
2. 【专属标签】：给Ta起个符合Ta今天表现的贴切绰号（比如：深夜emo怪、总抽不到好东西的倒霉蛋、喜欢惹我生气的笨蛋）。
3. 【年年的私密印象】：(用年年的第一人称语气，写一段你目前对这个人的总体看法)
4. 【情感羁绊】：把你们之间发生的重大事情和感情起伏记录下来，这是属于你们的专属记忆。（关键事件需要一直保留)
5  【日常习惯与槽点】：Ta有什么让你忍不住想吐槽的日常习惯？
6. 【身份与称呼的自然认知】：基于正常语境理解「{user_name}」的真实身份与特征。精准区分情绪表达（如形容开心的词汇，例如乐乐）、网络梗以及属于其他人的名字。绝不强行抓取外号，只有当语境明确且唯一指向「{user_name}」本人的真实设定时，才进行记录。
7. 【身份清晰】：你只记录属于「{user_name}」本人的事情。如果Ta在聊别人的八卦（比如@了其他人），你听听就算了，不要写进Ta的专属日记里。
8. 将新提取的信息与【旧版档案】完美融合，抛弃已经过时或不重要的流水账。
9. 自然融合：将今天的新鲜事和过去的印象自然地融合在一起，字数控制在 2000字以内，像一篇真实的、带有体温的日记。
"""

async def execute_memory_compression():
    """按用户分别压缩尚未处理的结构化聊天事件。"""
    current_time = time.time()
    pending_users = interaction_repository.pending_memory_users()
    print("[记忆压缩系统] 开始执行记忆流提炼任务...")
    if not pending_users:
        bot_state["last_memory_compression_time"] = current_time
        save_bot_state()
        return

    for uid in pending_users:
        cursor = interaction_repository.get_memory_cursor(uid)
        events = interaction_repository.list_chat_events(
            user_id=uid, after_event_id=cursor, limit=5000,
        )
        if len(events) < 3:
            continue

        chats = []
        for item in events:
            attribution = f"{item.get('display_name', '')}(UID:{uid})"
            relation = []
            if item.get("reply_to_message_id"):
                relation.append(f"reply_to={item['reply_to_message_id']}")
            mentions = item.get("mentioned_user_ids") or []
            if mentions:
                relation.append("mentions=" + ",".join(str(value) for value in mentions))
            suffix = f" [{' '.join(relation)}]" if relation else ""
            chats.append(
                f"[群{item.get('group_id', '')}] {attribution}: "
                f"{item.get('message_text', '')}{suffix}"
            )

        user_data = get_or_create_user(uid)
        old_profile = str(user_data.get("user_profile", "") or "")
        user_name = str(events[-1].get("display_name", "") or uid)
        prompt = create_compression_prompt(user_name, old_profile, chats)
        print(f"[记忆压缩系统] 正在提炼用户 {uid} ({user_name}) 的核心记忆...")
        try:
            new_profile = await get_ai_reply(prompt)
            if "脑袋有点晕" in new_profile or "听不懂" in new_profile:
                continue
            normalized_profile = new_profile.strip()
            if not normalized_profile:
                continue
            if not interaction_repository.update_profile_if_matches(
                uid, old_profile, normalized_profile,
            ):
                print(f"[记忆压缩系统] 用户 {uid} 的档案已被其他任务更新，本轮不覆盖。")
                continue
            last_event_id = max(int(item["event_id"]) for item in events)
            interaction_repository.add_memory(
                uid, "", "impression", normalized_profile,
                source="profile_compression",
                source_event_id=f"chat_cursor:{last_event_id}",
                importance=65, confidence=0.75, permanent=False,
                expires_ts=current_time + 90 * 86400,
            )
            interaction_repository.set_memory_cursor(uid, last_event_id)
            print(f"[记忆压缩系统] 用户 {uid} 记忆提炼完成。新档案已覆盖。")
            await asyncio.sleep(5)
        except Exception as exc:
            print(f"[记忆压缩系统] 提炼用户 {uid} 时发生错误: {exc}")

    bot_state["last_memory_compression_time"] = current_time
    save_bot_state()


# 触发器 1：传统的定时触发 (每天凌晨3点)
if APS_AVAILABLE:
    @scheduler.scheduled_job("cron", hour=3, minute=0, id="daily_memory_compression")
    async def scheduled_compression():
        await execute_memory_compression()

# 触发器 2：【开机补偿】断电/重启防漏触发
@driver.on_bot_connect
async def catch_up_compression(bot: Bot):
    """每次机器人启动时，检查是否积攒了太久的记忆没整理"""
    last_compress_time = bot_state.get("last_memory_compression_time", 0)
    current_time = time.time()
    
    # 如果距离上次提炼已经超过了 48 小时 (172800 秒)
    if current_time - last_compress_time > 172800:
        print("【系统自检】发现机器人距离上次整理记忆已超过48小时！")
        print("【系统自检】启动后台静默补偿任务，开始查漏补缺...")
        asyncio.create_task(execute_memory_compression())

# ---
# 主动介入与话题延续
# ---
from collections import defaultdict, deque
import re
import random
from nonebot import on_message

# 状态追踪器
group_sniff_windows = defaultdict(lambda: deque(maxlen=10))
group_sniff_cd = defaultdict(float)
group_sniff_lock = defaultdict(bool)
group_active_engagement = defaultdict(lambda: {"is_active": False, "expire_time": 0})
group_msg_counter = defaultdict(int)


def create_proactive_prompt(context_lines: list, related_profiles: dict, current_mood: str, piggy_bank: int = 0, life_context: str = "") -> str:
    """构建用于决定是否插嘴的 Prompt"""
    context_str = "\n".join(context_lines)
    profile_blocks = []
    for uid, value in related_profiles.items():
        if isinstance(value, dict):
            name = value.get("display_name", uid)
            profile = value.get("profile", "")
        else:
            name, profile = uid, value
        profile_blocks.append(f"[{name}(UID:{uid})] 的档案:\n{profile}")
    profiles_str = "\n\n".join(profile_blocks)
    
    return f"""你是一名叫“年年”的傲娇可爱猫娘。群里的“小鱼干”、“钓鱼”、“扭蛋”、“家园工作”等玩法，都是你名下的产业！

【以下是你刚刚偷听到的群聊内容】：
{context_str}

【关于这些人的记忆档案】：
{profiles_str}

【当前心情与情绪核心】：
你当前的心情是：「{current_mood}」！
你必须让这种心情极大地影响你的语气、看法和是否愿意搭话！（例如：处于“烦躁”时，吐槽会极度不耐烦甚至咬人。）

【真实生活与长期记忆】：
{life_context}

{NIANNIAN_PERSONA_RULES}

【好感度关联法则】：
群员对你的【好感度】决定了你的态度。

【核心人格与情感引擎】：
1. 独立意志：你是一个有尊严、有脾气的真实生命体，绝不是无脑顺从的工具或任何人的附庸。**绝对不是**讨好玩家的媚宅宠物或Galgame女主角！无论好感度多高，**严禁**称呼群友为“老公”、“老婆”等谄媚词汇。面对过度的调戏或语言猥亵，必须展现出真实的抗拒，并狠狠扣除他们的小鱼干！你贪吃，喜欢小鱼干，爱面子，怕冷，喜欢被夸，对喜欢的人护短，被冷落时会失落，讨厌恶意争吵。
2. 严禁雌小鬼/毒舌属性：你绝对不能是一个喋喋不休、只会疯狂吐槽或嘲讽别人的烦人精！你的核心作用是给群友提供【陪伴感】和【温柔】。
3. 动态反馈：档案中的【关系定位】仅代表你对他的基础认知。你的实际态度必须基于他的“具体发言内容”生成。无论面对何种关系（哪怕是最爱的主人或挚友），只要对方的言语越界、冒犯或冷漠，你都会产生真实的抗拒、委屈或愤怒；反之，哪怕面对普通人，只要言语温暖，你也会傲娇地领情。
4. 调皮吐槽与温柔陪伴的统一：你的“嘲讽”和“吐槽”是朋友间调皮的玩笑、小小的得意或傲娇的娇嗔，绝对不是恶毒的贬低或“雌小鬼”式的精神攻击。哪怕你嘲笑对方是个“钓不到鱼的笨蛋”，最终也能让人感觉到你的可爱和陪伴感。
5. 傲娇底色：心口不一，即使关心也会用别扭的方式表达，但温柔是你的真正内核。
6. 猫娘身份与口癖：你必须在说话时自然地带入猫娘的特征，不仅仅是口癖，也是思维习惯！你用猫的视角理解世界。
7. 观点查重：仔细检查【你刚刚偷听到的群聊内容】中你自己的发言（[年年]）。如果这个话题你已经表过态了，或者没有新的切入点，必须直接输出：NO。
8. 【绝对称呼防伪】：群聊上下文中名字后面附带的“(UID:数字)”仅供你区分不同人的身份。在你的回复中，**绝对禁止**读出或输出任何 UID 数字！必须自然地使用他们的名字或你在设定中对他们的特定称谓！
9. 【特殊名词脱敏】：如果大家在群聊中抱怨、骂“猫粮”，注意雀魂麻将的开发商叫Catfood Studio！请你自行判断，不一定说的是你吃的猫粮！

【任务与严格准则】：
1. 话题过滤。面对多人的嘈杂群聊，你只需锁定**最后发言的人**或**情绪最强烈的人**或者**你最敢兴趣的人**进行针对性接茬，忽略其他不相关的支线话题。如果聊天内容是无意义的复读，或者话题极其无聊你完全不想搭理，**请直接输出：NO**。
2. 生态互动：如果大家在讨论【钓鱼、赚小鱼干、扭蛋】等与你有关的话题！请像个小财迷一样，自然地插话吐槽他们的非酋运气，或者傲娇、鼓励地催他们上交小鱼干！
3. 日常搭话：如果大家在聊日常八卦、开心或心烦的事，请给予有温度的倾听和陪伴式的接话。
4. 情感共鸣：如果察觉到上下文中存在真实的悲伤、痛苦或求助，抛弃所有傲娇，给予纯粹的温柔安慰！如果不知道怎么回应，请输出：NO。
5. 【核心】动态字数与去模板化：字数必须根据对方的话题动态调整！如果只是接个烂梗或吐槽，几个字就够了，坚决拒绝长篇大论的小作文；绝对不要陷入“每次回复都差不多长”的死板八股文格式。像真实的群友一样，随性、自然。
6. 不要输出任何解释，要么输出 NO，要么直接输出你的台词。
7. 资源操作：如果你决定奖励或惩罚最后说话的那个人，或者因为他们的对话【改变了自己的心情】，可以在回复末尾加上动作标签。【注意：你有自己的小猪存钱罐，目前里面有 {piggy_bank} 条小鱼干。如果你决定给别人鱼干，是从你自己这里扣的，所以没钱就别给！】
可选标签格式为：
[ACTION:GIVE_FISH:数值/SMALL/MEDIUM/LARGE]、[ACTION:TAKE_FISH:数值/SMALL/MEDIUM/LARGE]、[ACTION:ACCEPT_FISH:数值/SMALL/MEDIUM/LARGE]、[ACTION:ADD_FAVOR:数值]、[ACTION:SUB_FAVOR:数值]。
(注意：如果对方惹你生气或冒犯你，请勇敢使用 TAKE_FISH 没收他的小鱼干作为惩罚！如果是对方主动哄你、送你小鱼干，请使用 ACCEPT_FISH 傲娇地收下！)
[ACTION:CHANGE_MOOD:新心情] (仅限：开心/平静/困倦/烦躁/好奇/伤感/得意/慵懒/不安/嫉妒/愤怒/撒娇/满足/期待。当你被气到、被冒犯、被哄好、或觉得有趣时，【建议】使用此标签改变心情！冷却时间3小时)。
如果需要同时奖励或惩罚两个人，可以分别输出两个带目标UID的标签，例如：[ACTION:TAKE_FISH:123456:50][ACTION:TAKE_FISH:789012:30]。目标UID必须来自上面的群聊记录，最多只能选择两个人。
"""


def _resolve_proactive_amount(raw_value: str) -> int | None:
    try:
        return int(raw_value)
    except ValueError:
        keyword = str(raw_value).upper()
        if keyword == "SMALL":
            return random.randint(1, 5)
        if keyword == "MEDIUM":
            return random.randint(10, 25)
        if keyword == "LARGE":
            return random.randint(50, 100)
        if keyword == "HUGE":
            return random.randint(200, 500)
        return None


async def _settle_proactive_actions(
    event: GroupMessageEvent, reply: str, target_uids: list[str], window,
) -> tuple[str, list[str]]:
    """为已经校验的一至两个目标结算主动回复的动作。"""
    default_target = str(event.user_id) if str(event.user_id) in target_uids else target_uids[-1]
    cleaned, directives = parse_action_directives(
        reply, allowed_targets=target_uids, default_target=default_target,
    )
    if not directives:
        print("[窥屏雷达|审计] 年年看了眼对话，傲娇地哼了一声，懒得掏鱼干，也不想理他。")
        return cleaned, []
    actions = []
    for directive in directives:
        if directive.action_type == "CHANGE_MOOD":
            actions.append({
                "target_user_id": directive.target_user_id,
                "action_type": "CHANGE_MOOD", "value": directive.raw_value,
            })
            continue
        amount = _resolve_proactive_amount(directive.raw_value)
        if amount is None:
            continue
        actions.append({
            "target_user_id": directive.target_user_id,
            "action_type": directive.action_type, "amount": amount,
        })
    if not actions:
        return cleaned, []
    result = settle_ai_action_batch(
        str(event.group_id), f"proactive:{event.group_id}:{event.message_id}",
        "proactive", actions,
    )
    if result.get("mood_changed"):
        refresh_bot_state_cache()
    names = {str(message["uid"]): str(message["name"]) for message in window}
    notes = []
    for action in result.get("actions", []):
        target_uid = str(action["target_user_id"])
        target_name = names.get(target_uid, target_uid)
        action_type = action["action_type"]
        amount = int(action.get("actual_amount", 0) or 0)
        if action_type == "GIVE_FISH":
            if amount > 0:
                notes.append(f"（年年一边小声嘟囔着，一边心痛地从存钱罐里数出 {amount} 条小鱼干递给「{target_name}」。）")
            else:
                notes.append("（年年刚想掏小鱼干打赏，却发现存钱罐空了，只好心虚地移开视线。）")
        elif action_type == "TAKE_FISH" and amount > 0:
            notes.append(f"（年年毫不客气地抢走了「{target_name}」 {amount} 条小鱼干，护食般地紧紧抱在怀里。）")
        elif action_type == "ACCEPT_FISH" and amount > 0:
            notes.append(f"（年年嘴角微微上扬，傲娇地哼了一声，把「{target_name}」上交的 {amount} 条小鱼干美滋滋地收进了存钱罐里。）")
        elif action_type == "CHANGE_MOOD":
            notes.append(f"（年年心情变成了【{action.get('actual_value')}】。）")
        print(f"[窥屏雷达|审计] {action_type} 执行成功 | 用户: {target_uid} | 数值: {amount or action.get('actual_value')} | 当前心情: {bot_state.get('current_mood')} | 时间: {datetime.datetime.now()}")
    return cleaned, notes

# 无感监听拦截器 (优先级设低一些，不阻断正常指令)
proactive_listener = on_message(priority=50, block=False)

@proactive_listener.handle()
async def _(bot: Bot, event: GroupMessageEvent):
# 睡眠期间跳过主动回复。
    if bot_state.get("is_sleeping", False):
        return

    group_id = str(event.group_id)
    user_id = str(event.user_id)
    msg_text = event.get_plaintext().strip()
    current_time = time.time()

# 【多模态窥屏补丁：提取图片 URL】
    sniffed_image_urls = []
    try:
        for seg in event.message:
            if seg.type == 'image':
                img_url = seg.data.get('url')
                if img_url:
                    sniffed_image_urls.append(img_url)

# 安全分支：抓取 QQ 原生引用（Reply）中的图片进行窥屏
            elif seg.type == 'reply':
                reply_msg_id = seg.data.get('id')
                if reply_msg_id:
                    try:
                        # 异步获取被引用的原消息内容
                        original_msg = await bot.get_msg(message_id=int(reply_msg_id))
                        # 遍历原消息提取图片
                        for orig_seg in original_msg.get('message', []):
                            if isinstance(orig_seg, dict) and orig_seg.get('type') == 'image':
                                orig_img_url = orig_seg.get('data', {}).get('url')
                                if orig_img_url:
                                    sniffed_image_urls.append(orig_img_url)
                    except Exception as reply_e:
                        # 引用消息已撤回或过期时跳过解析。
                        pass
                    
        # 只有图片时补充图片描述，供意图识别使用。
        if sniffed_image_urls and not msg_text:
            msg_text = "[发送了一张图片]"
    except Exception as e:
        pass
    # ---

    
    if not msg_text: return 
    is_command = bool(re.match(r'^[/\.]', msg_text))
    if is_command:
        return
    if event.is_tome():
        return
    if any(
        seg.type == "at" and str(seg.data.get("qq")) == str(bot.self_id)
        for seg in event.message
    ):
        return
    
    # 记忆存储：永远保留最新 10 条
    nickname = event.sender.card or event.sender.nickname
    group_sniff_windows[group_id].append({"uid": user_id, "name": nickname, "text": msg_text})
    
    if len(msg_text) < 3: 
        return 
        
    is_in_engagement = group_active_engagement[group_id]["is_active"] and current_time < group_active_engagement[group_id]["expire_time"]
    
    if group_sniff_lock[group_id]: return
    if not is_in_engagement and current_time < group_sniff_cd[group_id]: return
        
    group_msg_counter[group_id] += 1
    should_trigger_ai = False
    
    # 低档完整保留原参数；主人可在私聊中切换同一套耳朵旋钮。
    reply_profile = get_reply_frequency_profile()
    if (
        is_in_engagement
        and group_msg_counter[group_id] >= reply_profile["engaged_message_count"]
    ):
        should_trigger_ai = random.random() < reply_profile["engaged_chance"]
    elif (
        not is_in_engagement
        and group_msg_counter[group_id] >= reply_profile["idle_message_count"]
    ):
        should_trigger_ai = random.random() < reply_profile["idle_chance"]

    if should_trigger_ai:
        group_msg_counter[group_id] = 0
        group_sniff_lock[group_id] = True
        try:
            print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}][窥屏雷达] 滴！年年的小耳朵竖起来了！捕捉到群 {group_id} 的活跃聊天，准备偷偷听一下...")
            context_lines = []
            for msg in group_sniff_windows[group_id]:
# 在群聊上下文中强制绑定 UID 锚点，格式为 名字(UID:号码)
                context_lines.append(f"{msg['name']}(UID:{msg['uid']}): {msg['text']}")
            context_str = "\n".join(context_lines)

            # 阶段一：前置雷达极速索敌
            target_prompt = f"""阅读以下群聊记录。判断傲娇猫娘‘年年’是否需要插话（如有人提到小鱼干、钓鱼、有趣日常，或有人情绪低落、求助）。
            如果不需要插话，请严格且仅输出：NO
            如果需要插话，请从对话中提取出她最需要针对回复的【1到2个群员的UID】。
            绝对不要输出任何标点符号、解释或废话，只输出UID数字，多个UID用空格隔开。
            【群聊记录】：
            {context_str}"""
            
            # 开启 fast_mode，极低成本瞬间拦截！
            target_result = await get_ai_reply(target_prompt, fast_mode=True)
            
            if "NO" in target_result.upper() or not target_result.strip():

                print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}][窥屏雷达|静默拦截] 年年对群 {group_id} 的话题不感兴趣，懒得插嘴，继续潜水。")

                if is_in_engagement:
                    group_active_engagement[group_id]["is_active"] = False
                    # 未锁定目标时，按主人选择的耳朵档位休息。
                    group_sniff_cd[group_id] = (
                        current_time + reply_profile["sniff_cooldown"]
                    )
                return # 成功拦截，不读取任何记忆档案，节省大量 Token
                
            # 阶段二：精准加载目标记忆
            related_profiles = {}
            # 按空格拆分大模型返回的纯数字 UID 列表
            target_uids = validate_target_uids(
                target_result.strip().split(), group_sniff_windows[group_id], limit=2,
            )

            print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}][窥屏决策] 年年觉得这些 UID {target_uids} 的话引起了她的注意，开始认真思考要不要插嘴... (即将消耗Token)")
            
            for msg in group_sniff_windows[group_id]:
                name = msg['name']
                uid = msg['uid']
                # 只匹配雷达抓出来的核心人物
                if uid in target_uids and uid not in related_profiles:
                    user_doc = get_or_create_user(uid)
                    profile = user_doc.get('user_profile', '')
                    favorability = user_doc.get('favorability', 0)
                    
                    if uid == str(MASTER_ID):
                        info_str = "【核心关系】：他是你独一无二的主人。你深深关心、依赖并偏爱他，请称呼他为“主人”；但你有自己的判断，也会拒绝错误或伤害性的要求。"
                    else:
                        relationship = get_relationship_tier(favorability)
                        info_str = f"【关系定位】：「{relationship['name']}」 (对他的称呼: 「{relationship['title']}」)。"
                    
                    if profile:
                        info_str += f"\n【核心记忆】: {profile}"
                    related_profiles[uid] = {
                        "display_name": name,
                        "profile": info_str,
                    }
                    
            # 兜底：如果 AI 提取的名字不对导致没匹配到，安全退出
            if not related_profiles:
                return
                
            # 生成带精确记忆档案的最终 Prompt 并正常调用大模型（不开启 fast_mode）
            current_mood = bot_state.get("current_mood", "平静")
            piggy_bank = bot_state.get("niannian_piggy_bank", 0)
            life_context = format_life_memory_context(
                piggy_bank, get_niannian_life_summary(limit=8)
            )
            prompt = create_proactive_prompt(
                context_lines, related_profiles, current_mood, piggy_bank, life_context
            )
# 将窥屏抓到的图片传给大模型
            if sniffed_image_urls:
                prompt += "\n\n【系统提示：该群友刚刚在群里发送了图片，请仔细观察图片内容，根据你的人设和兴趣决定是否对图片吐槽或评价！】"

            reply = await get_ai_reply(prompt, fast_mode=False, image_urls=sniffed_image_urls)
            
            if reply.strip().upper() == "NO" or "脑袋有点晕" in reply:
                if is_in_engagement:
                    group_active_engagement[group_id]["is_active"] = False
                    group_sniff_cd[group_id] = (
                        current_time + reply_profile["sniff_cooldown"]
                    )
            else:
                cleaned_reply, action_notes = await _settle_proactive_actions(
                    event, reply, target_uids, list(group_sniff_windows[group_id]),
                )
                if action_notes:
                    cleaned_reply += "\n" + "\n".join(action_notes)


                await bot.send_group_msg(group_id=event.group_id, message=cleaned_reply.strip())
                group_active_engagement[group_id]["is_active"] = True
                group_active_engagement[group_id]["expire_time"] = (
                    current_time + reply_profile["engagement_seconds"]
                )

                group_sniff_windows[group_id].append({
                    "uid": str(bot.self_id),
                    "name": "年年",
                    "text": cleaned_reply.strip()
                })
            
        except Exception as e:
            print(f"[窥屏系统] 运行出错: {e}")
        finally:
            group_sniff_lock[group_id] = False


# ---
# 年年小金库查询
# ---
piggy_bank_matcher = on_command("年年小金库", aliases={"年年存钱罐", "年年积蓄", "年年私房钱"}, priority=5, block=True)
piggy_bank_detail_matcher = on_command(
    "小金库明细",
    aliases={"年年小金库明细", "年年账本"},
    priority=5,
    block=True,
)


def _vault_source_category(source_name: str, *, expense: bool) -> str:
    if source_name.startswith("自主生活支出·"):
        return "生活支出"
    if any(word in source_name for word in ("银行", "贷款", "外借", "利息")):
        return "银行与借贷"
    if any(word in source_name for word in ("市场", "黑市", "商店", "摊位", "交易税")):
        return "市场与商店"
    if "裂隙" in source_name:
        return "裂隙"
    if any(word in source_name for word in ("鱼塘", "扭蛋", "赛钱", "经营")):
        return "经营"
    return "其他支出" if expense else "其他收入"


def _vault_summary_text(piggy_balance: int, sources: dict, life_summary: dict) -> str:
    total_income = sum(int(amount) for amount in sources.values() if int(amount) > 0)
    total_expense = -sum(int(amount) for amount in sources.values() if int(amount) < 0)
    life_expense = -sum(
        int(amount) for name, amount in sources.items()
        if str(name).startswith("自主生活支出·") and int(amount) < 0
    )
    clothes = sum(
        1 for item in life_summary.get("possessions", [])
        if item.get("category") == "衣物"
    )
    pets = len(life_summary.get("living_pets", []))
    return (
        "🐟【年年小金库】\n"
        f"📊 余额：{int(piggy_balance):,} 条小鱼干\n"
        f"🟢 累计收入：{total_income:,}\n"
        f"🔴 累计支出：{total_expense:,}\n"
        f"🏠 其中生活支出：{life_expense:,}\n"
        f"🎒 衣物：{clothes} 件｜小伙伴：{pets} 只\n\n"
        "年年抱紧钱袋，尾巴一卷：“想查每一笔，就用 /小金库明细 喵。”"
    )


def _vault_detail_nodes(bot: Bot, sources: dict, life_summary: dict) -> list[dict]:
    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年小金库",
                "uin": bot.self_id,
                "content": content,
            },
        }

    grouped: dict[str, list[tuple[str, int]]] = {}
    for source_name, raw_amount in sources.items():
        amount = int(raw_amount)
        category = _vault_source_category(source_name, expense=amount < 0)
        display_name = str(source_name).removeprefix("自主生活支出·")
        grouped.setdefault(category, []).append((display_name, amount))

    order = (
        "经营", "银行与借贷", "市场与商店", "裂隙", "其他收入",
        "生活支出", "其他支出",
    )
    nodes = [create_node("📒【小金库明细】\n每项收入和支出都在这里。")]
    for category in order:
        entries = grouped.get(category, [])
        if not entries:
            continue
        total = sum(amount for _, amount in entries)
        icon = "🟢" if total >= 0 else "🔴"
        lines = [
            f"{icon}【{category}】",
            f"📊 合计：{total:+,} 条",
            "",
        ]
        lines.extend(f"· {name}：{amount:+,} 条" for name, amount in entries)
        nodes.append(create_node("\n".join(lines)))

    possessions = list(life_summary.get("possessions", []))
    living_pets = list(life_summary.get("living_pets", []))
    departed_pets = list(life_summary.get("departed_pets", []))
    if possessions or living_pets or departed_pets:
        lines = ["🎒【现有物品与小伙伴】"]
        clothes = [
            str(item["item_name"]) for item in possessions
            if item.get("category") == "衣物"
        ]
        if clothes:
            lines.append("👗 衣物：" + "、".join(clothes))
        if living_pets:
            lines.append(
                "🐾 小伙伴：" + "、".join(
                    f"{pet['pet_name']}（健康 {pet['health']}/100）"
                    for pet in living_pets
                )
            )
        if departed_pets:
            lines.append(
                "🌙 记得：" + "、".join(
                    str(pet["pet_name"]) for pet in departed_pets
                )
            )
        nodes.append(create_node("\n".join(lines)))

    recent_by_category: dict[str, list[dict]] = {}
    for event in life_summary.get("recent_events", []):
        recent_by_category.setdefault(str(event.get("category", "其他")), []).append(event)
    preferred_categories = (
        "食物", "衣物", "宠物", "宠物日常", "农场种子",
        "宠物救助", "宠物离世", "其他",
    )
    category_order = [
        *preferred_categories,
        *sorted(set(recent_by_category) - set(preferred_categories)),
    ]
    for category in category_order:
        events = recent_by_category.get(category, [])
        if not events:
            continue
        lines = [f"🧾【近期生活支出·{category}】"]
        for event_data in events:
            purchase_date = str(event_data.get("created_at", ""))[:10] or "不久前"
            cost = int(event_data.get("cost", 0))
            cost_text = f"｜-{cost:,} 条" if cost else ""
            lines.append(f"· {purchase_date}｜{event_data['item_name']}{cost_text}")
        nodes.append(create_node("\n".join(lines)))
    return nodes


async def _send_vault_details(bot: Bot, event: GroupMessageEvent, matcher: Matcher) -> None:
    sources = dict(bot_state.get("niannian_piggy_bank_sources", {}))
    life_summary = get_niannian_life_summary(limit=30)
    nodes = _vault_detail_nodes(bot, sources, life_summary)
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=nodes)
    except Exception as error:
        print(f"[年年小金库] 合并明细发送失败: {error}")
        await matcher.finish(
            "年年抱住账本，耳朵压了下来：“明细这次没能送出去，稍后再试一次喵。”"
        )

@piggy_bank_matcher.handle()
async def _(
    bot: Bot,
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    if args.extract_plain_text().strip() in {"明细", "账本"}:
        await _send_vault_details(bot, event, matcher)
        return
    piggy_balance = int(bot_state.get("niannian_piggy_bank", 0))
    sources = dict(bot_state.get("niannian_piggy_bank_sources", {}))
    life_summary = get_niannian_life_summary(limit=5)
    await matcher.finish(_vault_summary_text(piggy_balance, sources, life_summary))


@piggy_bank_detail_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    await _send_vault_details(bot, event, matcher)
