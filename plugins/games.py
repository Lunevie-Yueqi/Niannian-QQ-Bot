import random
import time
import re
import asyncio
from nonebot import on_command, on_message
from nonebot.typing import T_State
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import (
    Bot,
    Message,
    GroupMessageEvent,
    MessageSegment,
    ActionFailed,
)

from common.data_manager import get_or_create_user, record_command_usage, add_user_memory, update_last_interaction, update_user_assets_hybrid, settle_duel
from common.config import MASTER_ID

# 使用相对路径从同级的 achievements.py 导入成就授予函数

try:
    from .achievements import grant_achievement
except ImportError:
    # 如果 achievements.py 不存在或导入失败，提供一个临时的替代函数，避免报错
    async def grant_achievement(bot: Bot, event: GroupMessageEvent, user_id: str, achievement_name: str):
        print(f"[警告] 成就模块导入失败！无法授予成就：{achievement_name}")
        pass

# 游戏全局变量
# 用来存储当前正在进行的决斗和轮盘游戏
active_duels = {}
active_roulettes = {}

# 游戏常量设定
MIN_MUTE_SECONDS = 10
MAX_MUTE_SECONDS = 3600
MIN_WAGER = 1
MAX_WAGER = 500

# 游戏台词库
# 禁言失败时的台词
timeout_failure_messages = [
    "然而，群里的风纪委员（管理员）好像在盯着呢，年年的禁言魔法失败了喵！「{loser_name}」似乎有后台，这次就放过你啦！",
    "然而，就在年年准备施法时，「{loser_name}」突然从口袋里掏出一袋小鱼干，悄悄塞了过来。年年舔了舔嘴唇，假装什么都没看见，吹着口哨走开了。看来，小鱼干真的可以为所欲为...",
    "然而，当年年试图靠近「{loser_name}」时，一股无形的气场将她弹开！‘我...我的爪子动不了！’ 年年惊恐地发现，有些大人物，是规则无法束缚的！惹不起惹不起，溜了溜了喵...",
]

# 决斗结果的台词
duel_outcomes = [
    {"winner_text": "是群里爪速最快的猫！在{loser_name}的肉垫碰到键盘之前，吐槽已经发射出去了喵！", "loser_text": "甚至没来得及反应，就呆在了原地。", "loser_reaction": "一切都发生得太快了，{loser_name}的脸上还保持着错愕的表情。", "mute_seconds": 180, "weight": 30},
    {"winner_text": "在吐槽发射的瞬间侧身翻滚，精准地用一个表情包堵住了{loser_name}的嘴！", "loser_text": "的键盘被打飞，只能痛苦地捂住嘴巴。", "loser_reaction": "屏幕上只剩下那个嘲讽的表情包，{loser_name}单膝跪地，他知道这场对决已经结束了。", "mute_seconds": 120, "weight": 20},
    {"winner_text": "的吐槽击中了{loser_name}旁边的奶茶，飞溅的珍珠让其阵脚大乱！", "loser_text": "被吓了一跳，狼狈地放弃了抵抗。", "loser_reaction": "{loser_name}心有余悸地看着脚边的珍珠，庆幸奶茶没有洒在键盘上。", "mute_seconds": 60, "weight": 15},
    {"winner_text": "在最关键的时刻，{loser_name}的网络居然卡了！真是天意喵！", "loser_text": "绝望地看着转圈的菊花，迎接了命运的审判。", "loser_reaction": "“不...不应该是这样的！” {loser_name}愤怒地拍了一下桌子。", "mute_seconds": 240, "weight": 10},
    {"is_draw": True, "draw_text": "尘土飞扬，两人同时出手！两串神秘代码在空中碰撞，擦出耀眼的火花！这场对决，不分胜负喵！", "mute_seconds": 10, "weight": 5},
    {"reversal": True, "story": "「{initiator_name}」的爪速快如闪电，眼看胜利在望...但就在这千钧一发之际，「{challenger_name}」的眼神变了！他竟然用两根手指稳稳地接住了对方的所有吐槽！\n\n...但是！\n\n“你的速度很快，”「{challenger_name}」缓缓开口，指尖仿佛还冒着青烟，“但不够萌。” 说罢，随手发出了一个「(>^ω^<)喵」，可爱暴击！", "reaction": "面对这超乎常理的萌力，「{initiator_name}」愣在了原地，冷汗浸湿了他的衣背，他知道，这次他踢到钢板了。", "mute_seconds": 600, "weight": 3}
]


# 工具函数
def parse_duration(time_str: str):
    if not time_str: return None
    match = re.match(r"(\d+)\s*(s|秒|m|分|分钟|h|时|小时)", time_str, re.I)
    if not match: return None
    value, unit = int(match.group(1)), match.group(2).lower()
    if unit in ("s", "秒"): seconds = value
    elif unit in ("m", "分", "分钟"): seconds = value * 60
    elif unit in ("h", "时", "小时"): seconds = value * 3600
    else: return None
    if MIN_MUTE_SECONDS <= seconds <= MAX_MUTE_SECONDS: return seconds
    else: return None

def format_seconds(seconds):
    if seconds < 60: return f"{seconds}秒"
    elif seconds < 3600: return f"{int(seconds / 60)}分钟"
    else: return f"{int(seconds / 3600)}小时"


# 指令处理程序

# 决斗
duel_matcher = on_command("决斗", priority=5, block=True)
@duel_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    record_command_usage(str(event.user_id), '决斗')

    group_id = event.group_id
    args_text = args.extract_plain_text().strip()

    # 赌注解析逻辑
    wager = 0
    # 尝试从参数中解析出数字作为赌注
    wager_match = re.search(r'(\d+)', args_text)
    if wager_match:
        try:
            potential_wager = int(wager_match.group(1))
            if MIN_WAGER <= potential_wager <= MAX_WAGER:
                wager = potential_wager
            else:
                await matcher.finish(f"赌注只能在 {MIN_WAGER} 到 {MAX_WAGER} 条小鱼干之间哦！")
                return
        except ValueError:
            pass # 如果解析失败，则无赌注

    if group_id not in active_duels:
        # 发起决斗
        initiator_data = get_or_create_user(str(event.user_id))
        if initiator_data['fish_count'] < wager:
            await matcher.finish(f"你想赌 {wager} 条小鱼干，但你的口袋里只有 {initiator_data['fish_count']} 条，不够哦！")
            return

        parsed_seconds = parse_duration(args_text) # 禁言时间解析保持不变
        duration_text = f"败者要戴上猫耳被关禁闭【{format_seconds(parsed_seconds)}】！" if parsed_seconds else "败者将被随机禁言！"
        wager_text = f"此外，双方将赌上【{wager}】条小鱼干的荣耀！" if wager > 0 else "本次为友好切磋，没有小鱼干赌注。"

        active_duels[group_id] = {
            'initiator': event.sender,
            'timestamp': time.time(),
            'custom_duration': parsed_seconds,
            'wager': wager # 存储赌注
        }
        initiator_name = event.sender.card or event.sender.nickname
        await matcher.send(
            f"😼 神圣的爪速对决现在开始！\n"
            f"挑战者「{initiator_name}」跳上了桌子，目光锐利。他的爪爪，已经悬停在键盘之上。\n"
            f"【赌注】: {duration_text}\n{wager_text}\n"
            f"*(应战者，请同样发送「决斗」。若 2 分钟内无人回应，决斗将自动取消...)*"
        )
    else:
        # 决斗结束或异常时由 finally 清理状态。
        try:
            duel_data = active_duels[group_id]
            initiator = duel_data['initiator']
            # 读取赌注。
            wager = duel_data['wager']
            initiator_name = initiator.card or initiator.nickname

            if time.time() - duel_data['timestamp'] > 120:

# 决斗无人响应，发起者扣除好感度
                initiator_id = str(initiator.user_id)
                initiator_data = get_or_create_user(initiator_id)
                new_favor = initiator_data.get('favorability', 0) - 1
                update_user_assets_hybrid(initiator_id, {'favorability': new_favor})

                await matcher.send(f"⏳ 哈啊——（打哈欠）\n等了太久，「{initiator_name}」觉得无聊，收回了爪子，跳下桌子找地方晒太阳去了。\n年年觉得你发起了决斗又没人理的样子有点烦喵...(好感度-1)")
                # 退出时由 finally 清理。
                return

            if event.user_id == initiator.user_id:
                await matcher.send("和自己的影子玩有什么意思，换个对手吧喵！")
                return # 决斗尚未结束，保留会话状态。

            challenger = event.sender
            challenger_name = challenger.card or challenger.nickname
            
            
            # 检查应战者余额
            challenger_data = get_or_create_user(str(challenger.user_id))
            if challenger_data['fish_count'] < wager:
                await matcher.send(f"「{challenger_name}」想要应战，但掏了掏口袋，发现自己的小鱼干不够支付 {wager} 条的赌注！决斗无法开始。")
                return # 结束本次处理

            # 【记忆互动】
            # 记录应战者的互动行为，类型为 'duel'
            # 同样也记录发起者的，这样日记可以写他们中任何一个
            initiator_id_str = str(duel_data['initiator'].user_id)
            initiator_name = duel_data['initiator'].card or duel_data['initiator'].nickname
            update_last_interaction(initiator_id_str, initiator_name, 'duel', str(event.group_id))
            update_last_interaction(str(challenger.user_id), challenger_name, 'duel', str(event.group_id))
            # ---

            if str(initiator.user_id) == MASTER_ID or str(challenger.user_id) == MASTER_ID:
                await matcher.send(f"💥 “很好。”\n另一位挑战者「{challenger_name}」接受了挑战...等等，是主人！年年会为主人加油的喵！")
            else:
                await matcher.send(f"💥 “有意思。”\n另一位挑战者「{challenger_name}」从人群中走出，接受了这场爪速对决！空气瞬间充满了紧张的猫薄荷味...")

            await asyncio.sleep(3)

            chosen_outcome = random.choices(duel_outcomes, weights=[d['weight'] for d in duel_outcomes], k=1)[0]
            final_mute_seconds = duel_data['custom_duration'] if duel_data['custom_duration'] is not None else chosen_outcome["mute_seconds"]
            
            # 平局结算
            if chosen_outcome.get("is_draw"):
                await matcher.send(f"「{chosen_outcome['draw_text']}」")
                is_initiator_master = str(initiator.user_id) == MASTER_ID
                is_challenger_master = str(challenger.user_id) == MASTER_ID

                if is_initiator_master and is_challenger_master:
                     await matcher.send("主人和自己也能打成平手，太厉害了喵！")
                elif is_initiator_master:
                    await matcher.send(f"呜哇！是平局！但是...年年宣布，主人「{initiator_name}」因为太帅了，免除惩罚！至于「{challenger_name}」...哼哼，你可就没那么好运了！")
                    try:
                        await bot.set_group_ban(group_id=group_id, user_id=challenger.user_id, duration=final_mute_seconds)
                    except ActionFailed as e:
                        print(f"无法禁言 {challenger_name}: {e}")
                        await matcher.send(random.choice(timeout_failure_messages).format(loser_name=f"「{challenger_name}」"))
                elif is_challenger_master:
                    await matcher.send(f"呜哇！是平局！但是...年年宣布，主人「{challenger_name}」因为太可爱了，免除惩罚！至于「{initiator_name}」...哼哼，你可就没那么好运了！")
                    try:
                        await bot.set_group_ban(group_id=group_id, user_id=initiator.user_id, duration=final_mute_seconds)
                    except ActionFailed as e:
                        print(f"无法禁言 {initiator_name}: {e}")
                        await matcher.send(random.choice(timeout_failure_messages).format(loser_name=f"「{initiator_name}」"))
                else:
                    await matcher.send(f"根据猫猫法则，双方都要戴上猫耳，一起去小黑屋冷静【{format_seconds(final_mute_seconds)}】。")
                    try:
                        await bot.set_group_ban(group_id=group_id, user_id=initiator.user_id, duration=final_mute_seconds)
                    except ActionFailed as e:
                        print(f"无法禁言 {initiator_name}: {e}")
                        await matcher.send(random.choice(timeout_failure_messages).format(loser_name=f"「{initiator_name}」"))
                    try:
                        await bot.set_group_ban(group_id=group_id, user_id=challenger.user_id, duration=final_mute_seconds)
                    except ActionFailed as e:
                        print(f"无法禁言 {challenger_name}: {e}")
                        await matcher.send(random.choice(timeout_failure_messages).format(loser_name=f"「{challenger_name}」"))

            # 逆转结果结算
            elif chosen_outcome.get("reversal"):
                winner, loser = challenger, initiator
                winner_name, loser_name = challenger_name, initiator_name
                
                await matcher.send(chosen_outcome["story"].format(initiator_name=loser_name, challenger_name=winner_name))
                await asyncio.sleep(2)
                await matcher.send(chosen_outcome["reaction"].format(initiator_name=loser_name))
                await asyncio.sleep(2)

                loser_data = get_or_create_user(str(loser.user_id))
                consume_lucky_charm = "决斗幸运符" in loser_data['inventory']
                if consume_lucky_charm:
                    await matcher.send(f"就在「{loser_name}」即将被惩罚时，他身上的【决斗幸运符】发出了光芒！")
                    await asyncio.sleep(2)
                    if random.random() < 0.5:
                        settle_duel(
                            str(winner.user_id), str(loser.user_id), wager,
                            count_win=False, consume_lucky_charm=True,
                            charm_protected=True,
                        )
                        await matcher.send("光芒保护了他！本次惩罚被免除了！真是好运的家伙！")
                        return 
                    else:
                        await matcher.send("可惜...光芒熄灭了，幸运符没能生效...")

                count_win = str(loser.user_id) != MASTER_ID
                result = settle_duel(
                    str(winner.user_id), str(loser.user_id), wager,
                    count_win=count_win, consume_lucky_charm=consume_lucky_charm,
                    charm_protected=False,
                )
                if not count_win:
                    await matcher.send(f"哎呀！主人竟然失手了！不、这不可能！年年、年年怎么可能对主人出手呢... 这场决斗不算数，哼！主人永远是胜利者！")
                else:
                    new_wins = result['duel_wins']
                    add_user_memory(str(winner.user_id), 'victory', f"在决斗中帅气地击败了「{loser_name}」")
                    if new_wins == 1: await grant_achievement(bot, event, str(winner.user_id), "决斗萌新")
                    elif new_wins == 50: await grant_achievement(bot, event, str(winner.user_id), "常胜将军")
                    
                if wager > 0:
                    await matcher.send(f"「{winner_name}」从「{loser_name}」那里赢得了【{wager}】条小鱼干！")

                try:
                    await bot.set_group_ban(group_id=group_id, user_id=loser.user_id, duration=final_mute_seconds)
                    await matcher.send(f"惊天大反转！胜利者是「{winner_name}」！年年觉得你刚才帅爆了！(好感度+2)\n失败者「{loser_name}」将戴上猫耳被关禁闭【{format_seconds(final_mute_seconds)}】。")
                except ActionFailed as e:
                    print(f"无法禁言 {loser_name}: {e}")
                    await matcher.send(random.choice(timeout_failure_messages).format(loser_name=f"「{loser_name}」"))
            
            # 普通胜负结算
            else: 
                participants = [(initiator, initiator_name), (challenger, challenger_name)]
                random.shuffle(participants)
                winner, winner_name = participants[0]
                loser, loser_name = participants[1]
                
                await matcher.send(f"💨「{winner_name}」{chosen_outcome['winner_text'].format(loser_name=f'「{loser_name}」')}\n「{loser_name}」{chosen_outcome['loser_text']}")
                await asyncio.sleep(1)
                if chosen_outcome.get("loser_reaction"):
                    await matcher.send(chosen_outcome["loser_reaction"].format(loser_name=f"「{loser_name}」"))
                await asyncio.sleep(2)

                loser_data = get_or_create_user(str(loser.user_id))
                consume_lucky_charm = "决斗幸运符" in loser_data.get('inventory', [])
                if consume_lucky_charm:
                    await matcher.send(f"就在「{loser_name}」即将被惩罚时，他身上的【决斗幸运符】发出了光芒！")
                    await asyncio.sleep(2)
                    if random.random() < 0.5:
                        settle_duel(
                            str(winner.user_id), str(loser.user_id), wager,
                            count_win=False, consume_lucky_charm=True,
                            charm_protected=True,
                        )
                        await matcher.send("光芒保护了他！本次惩罚被免除了！真是好运的家伙！")
                        return
                    else:
                        await matcher.send("可惜...光芒熄灭了，幸运符没能生效...")

                count_win = str(loser.user_id) != MASTER_ID
                result = settle_duel(
                    str(winner.user_id), str(loser.user_id), wager,
                    count_win=count_win, consume_lucky_charm=consume_lucky_charm,
                    charm_protected=False,
                )
                if not count_win:
                    await matcher.send(f"哎呀！主人竟然失手了！不、这不可能！年年、年年怎么可能对主人出手呢... 这场决斗不算数，哼！主人永远是胜利者！")
                else:
                    new_wins = result['duel_wins']
                    add_user_memory(str(winner.user_id), 'victory', f"在决斗中帅气地击败了「{loser_name}」")
                    if new_wins == 1: await grant_achievement(bot, event, str(winner.user_id), "决斗萌新")
                    elif new_wins == 50: await grant_achievement(bot, event, str(winner.user_id), "常胜将军")

                if wager > 0:
                    await matcher.send(f"「{winner_name}」从「{loser_name}」那里赢得了【{wager}】条小鱼干！")       
                
                try:
                    await bot.set_group_ban(group_id=group_id, user_id=loser.user_id, duration=final_mute_seconds)
                    await matcher.send(f"胜利者是「{winner_name}」！年年觉得你刚才帅爆了！(好感度+2)\n失败者「{loser_name}」将戴上猫耳被关禁闭【{format_seconds(final_mute_seconds)}】。")
                except ActionFailed as e:
                    print(f"无法禁言 {loser_name}: {e}")
                    await matcher.send(random.choice(timeout_failure_messages).format(loser_name=f"「{loser_name}」"))
        
        # 结束决斗后清理状态。
        finally:
            if group_id in active_duels:
                del active_duels[group_id]

# 轮盘
roulette_matcher = on_command("轮盘", priority=5, block=True)
@roulette_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    group_id = event.group_id
    args_text = args.extract_plain_text().strip()

    if group_id not in active_roulettes:
        parsed_seconds = parse_duration(args_text)
        if args_text and not parsed_seconds:
            await matcher.finish(f"年年提示：时间格式不对啦！要输入 {format_seconds(MIN_MUTE_SECONDS)} 到 {format_seconds(MAX_MUTE_SECONDS)} 之间的时间哦。")
        
        duration = parsed_seconds if parsed_seconds is not None else 480
        duration_text = f"这次的赌注有点大...“中奖”的人要陪年年在小黑屋里待上整整【{format_seconds(duration)}】！"
        
        active_roulettes[group_id] = {'timestamp': time.time(),'custom_duration': parsed_seconds,'participants': [],'bullet_position': random.randint(1, 6),'current_pulls': 0}
        await matcher.send(f"我叫年年哦！(o´▽`o)ﾉ\n要来玩个心跳加速的奶油游戏吗？我这里有一把非常漂亮的奶油枪，「6」个槽位中，我悄悄填入了「五份甜奶油」和「一份芥末奶油」！\n接下来，谁敢发送「轮盘」，就是勇敢的挑战者！\n{duration_text}\n*(如果 5 分钟内游戏还没结束，奶油就要化掉了哦...)*")
    else:
        roulette_data = active_roulettes[group_id]
        sender_name = event.sender.card or event.sender.nickname

        if time.time() - roulette_data['timestamp'] > 300:
            del active_roulettes[group_id]
            await matcher.finish("唉...等了这么久，奶油都化了啦！真无聊~ 年年把枪收起来咯！下次再来找我玩吧！")
            
        if event.user_id in roulette_data['participants']:
            await matcher.finish(f"「{sender_name}」，你已经试过一次运气啦，把机会让给别人吧喵！")
            
        roulette_data['current_pulls'] += 1
        roulette_data['participants'].append(event.user_id)
        
        if roulette_data['current_pulls'] == roulette_data['bullet_position']:
            loser = event.sender
            loser_name = sender_name
            loser_id_str = str(loser.user_id)

            loser_data = get_or_create_user(loser_id_str)
            new_losses = loser_data.get('roulette_losses', 0) + 1
            update_user_assets_hybrid(loser_id_str, {'roulette_losses': new_losses})
            add_user_memory(loser_id_str, 'roulette_loss', f"在{roulette_data['current_pulls']}人参与的轮盘中倒下")

            if new_losses == 1:
                await grant_achievement(bot, event, loser_id_str, "芥末味的洗面奶")
            if new_losses == 10:
                await grant_achievement(bot, event, loser_id_str, "天字第一号倒霉蛋")
                
            await matcher.send(f"砰！\n随着一声可爱的声响，一大坨绿色的东西糊在了「{loser_name}」的脸上...")
            await asyncio.sleep(2)
            
            if loser_id_str == MASTER_ID:
                await matcher.send(f"诶？！中奖的竟然是主人！不、不行！这份芥末一定是过期的！年年要保护主人！这次不算，游戏直接结束！主人最棒了！")
            else:
                final_mute_seconds = roulette_data['custom_duration'] if roulette_data['custom_duration'] is not None else 480
                try:
                    await bot.set_group_ban(group_id=group_id, user_id=loser.user_id, duration=final_mute_seconds)
                    await matcher.send(f"看来你就是那个独一无二的“幸运儿”啦，满嘴芥末说不出话了吧！作为奖励，你要陪年年一起在小黑屋里待上【{format_seconds(final_mute_seconds)}】哦！\n游戏结束，谢谢大家！年年爱你们~")
                except ActionFailed as e:
                    print(f"无法禁言 {loser_name}: {e}")
                    await matcher.send(f"{random.choice(timeout_failure_messages).format(loser_name=f'「{loser_name}」')}\n游戏结束啦！")
            
            del active_roulettes[group_id]
        else:
            remaining_chambers = 6 - roulette_data['current_pulls']
            await matcher.send(f"咔哒...\n是甜甜的奶油味！「{sender_name}」松了一口气，真好运呢~\n现在，枪里还剩下「{remaining_chambers}」份奶油，下一位勇敢的人是谁呀？")


# 速配
ship_matcher = on_command("速配", aliases={"速配一下"}, priority=5, block=True)
@ship_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    mentions = [msg.data['qq'] for msg in event.message if msg.type == 'at']
    if len(mentions) != 2:
        await matcher.finish("年年提示：请艾特(@)两位你想为他们速配的群成员哦！喵~")

    user_id1, user_id2 = mentions[0], mentions[1]
    if user_id1 == user_id2:
        await matcher.finish("年年提示：自己和自己是100%匹配的啦，就像猫咪和它的尾巴！换个其他人试试看吧！")
        
    try:
        member1_info = await bot.get_group_member_info(group_id=event.group_id, user_id=user_id1)
        member2_info = await bot.get_group_member_info(group_id=event.group_id, user_id=user_id2)
        name1 = member1_info['card'] or member1_info['nickname']
        name2 = member2_info['card'] or member2_info['nickname']
    except ActionFailed as e:
        print(f"获取成员信息失败: {e}")
        await matcher.finish("哎呀，年年找不到你艾特的某些人信息，红线缠在一起看不清了喵。")
        return

    is_master_involved = str(MASTER_ID) in (user_id1, user_id2)
    score = random.randint(0, 100)
    if is_master_involved and score < 80: score = random.randint(80,100)
    
    other_person_name = name1 if user_id2 == str(MASTER_ID) else name2

    if score == 100 and is_master_involved:
        comment = f"天呐！你们的红线都打上死结了！我的主人和「{other_person_name}」的相遇是宇宙级的奇迹！哼，便宜你了！记得给年年准备双份小鱼干罐头！"
    elif score >= 95: comment = "灵魂伴侣！你们的相遇是宇宙级别的奇迹！快去结婚，份子钱记得给年年准备一份小鱼干罐头！"
    elif score > 80: comment = "天生一对！你们的默契和磁场，简直就像猫和猫薄荷，请快点在一起！年年都快被你们甜晕过去了喵~"
    elif score > 60: comment = "相当登对！你们在一起时，周围的空气都变得甜甜的，就像猫咪和逗猫棒，很有发展潜力！"
    elif score > 40: comment = "有点暧昧的火花哦！如果有人再勇敢一点点，主动蹭一蹭，故事可能就不一样了~"
    elif score > 20: comment = "是能一起聊天打游戏的朋友关系！但要更进一步？嗯...似乎还缺点什么，大概是一箱小鱼干的距离？"
    elif score > 0: comment = "就像两条平行线，虽然在同一个猫抓板上，但似乎永远不会碰到一起。还是做普通朋友吧！"
    else: comment = "呃... 你们俩的缘分可能比陌生人还浅，就像水和猫...建议保持安全距离，不然会炸毛的！"

    filled_blocks = int(score / 10)
    bar = '❤️' * filled_blocks + '🖤' * (10 - filled_blocks)
    response = (f"「💖 年年のCP匹配占卜 💖」\n--------------------\n让本天才猫娘为「{name1}」和「{name2}」占卜一下红线的长度...\n\n匹配指数: 【{score}%】\n缘分进度条: {bar}\n\n年年的悄悄话：\n{comment}")
    await matcher.finish(response)


from common.config import MASTER_ID

# 娶群友
marry_matcher = on_command("娶群友", aliases={"老婆"}, priority=5, block=True)
@marry_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    group_id = event.group_id
    sender_id = str(event.user_id) # 获取发送者的ID

    try:
        member_list = await bot.get_group_member_list(group_id=group_id)
    except ActionFailed as e:
        await matcher.finish(f"呜...年年看不清这个群里都有谁...可能是没有权限喵...({e})")
        return

    if not member_list:
        await matcher.finish("诶？这个群里怎么一个两脚兽都没有？年年找不到人给你喵...")
        return

    # 随机选择一个幸运儿
    chosen_one = random.choice(member_list)
    chosen_user_id = str(chosen_one['user_id'])
    chosen_name = chosen_one.get('card', '') or chosen_one.get('nickname', '神秘的群友')

    at_sender = MessageSegment.at(sender_id)
    avatar_url = f"https://q1.qlogo.cn/g?b=qq&nk={chosen_user_id}&s=640"
    
    # 判断逻辑
    
    # 1. 如果抽到的是机器人自己
    if chosen_user_id == str(event.self_id):
        response_text = "喵？！年年左看看右看看...啊！原来你想要的是我呀！\n哼哼，看在你这么有眼光的份上，今天就勉强当你一天老婆好了~"
        await grant_achievement(bot, event, sender_id, "喵喵喵？！抽到本小姐了？")
    
    # 2. 如果抽到的是主人
    elif chosen_user_id == MASTER_ID:
        # 2a. 如果是主人自己抽中了自己
        if sender_id == MASTER_ID:
            master_lines = [
                f"诶？！年、年年抓到了...主人「{chosen_name}」？！（脸瞬间变得通红，尾巴在身后疯狂摇摆）这、这是命运的安排吗...呜...那、那今天...就请多指教了...主人...",
                f"是主人！我抽到了主人！太棒了喵！我就知道我和主人「{chosen_name}」是天生一对！哼哼~今天一整天我都是主人的专属猫娘了哦！",
                f"（年年看了一眼手里的红线，另一端稳稳地连着主人「{chosen_name}」）哼哼，结果不是显而易见的嘛~除了主人，还会有谁呢~别的两脚兽就羡慕去吧！",
                f"遵命！根据神圣的猫猫法则，年年在此宣布，主人「{chosen_name}」大人从此刻起，正式成为我的新郎！...诶嘿嘿，开玩笑的啦主人~",
                f"（把抽到的名字紧紧抱在怀里）太好了...是「{chosen_name}」主人...年年、年年最喜欢主人了...这个结果，我谁都不给换！"
            ]
            response_text = random.choice(master_lines)
        # 2b. 增如果是普通群友抽中了主人
        else:
            jealous_lines = [
                f"（年年立刻护在主人「{chosen_name}」身前，警惕地看着你）你、你想对我的主人做什么？！哼，虽然天意如此，但想当主人的老婆，得先过我这关！要用三条小鱼干来收买我！",
                f"！你竟然抽中了我的主人「{chosen_name}」！你的运气真好...或者说，真不好...总之，你要是敢对主人不好的话，我的爪子可不是吃素的！听到了没！",
                f"呜...竟然是主人...好吧，看在你这么诚心的份上，本猫娘就暂时承认你好了。不过，主人「{chosen_name}」是大家的，不许独占哦！",
                f"天呐！你抽到了最稀有的SSR——我的主人「{chosen_name}」！好吧好吧，我宣布你们今天速配成功。但是！你必须保证每天给他带小鱼干，陪他玩，不许惹他生气！不然我就把你挠成大花猫！"
            ]
            response_text = random.choice(jealous_lines)

    # 3. 如果抽到的是普通群友
    else:
        marry_lines = [
            f"年年闭上眼睛，在群里随手一抓...就是TA了！恭喜你，从今天起「{chosen_name}」就是你的老婆了！",
            f"红线已经悄悄连接！经过本猫娘的精密计算，与你最有缘分的人就是...「{chosen_name}」！",
            f"命运的齿轮开始转动...叮咚！你的天降老婆「{chosen_name}」已送达，请注意查收！",
            f"别挑啦，本猫娘都替你决定好了！你的老婆就是这位可爱的「{chosen_name}」！",
        ]
        response_text = random.choice(marry_lines)

    # 统一构建并发送最终消息
    final_message = Message(at_sender + " " + response_text)
    try:
        final_message.append(MessageSegment.image(avatar_url))
    except Exception as e:
        print(f"获取娶群友头像失败: {e}")
        final_message.append(f"\n（呜...「{chosen_name}」的头像太害羞了，年年抓不出来喵...）")

    await matcher.finish(final_message)
