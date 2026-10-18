import time
import asyncio
import random
import anyio
from nonebot import get_bot
from nonebot import on_command, get_driver
from nonebot_plugin_apscheduler import scheduler
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import (
    Bot,
    Message,
    GroupMessageEvent,
    MessageSegment,
)

# 相对路径导入
from common.data_manager import get_all_users_data, update_user_assets_hybrid, get_or_create_user, log_item_stats, produce_item, consume_item, settle_revenge, settle_bank_rob, settle_pocket_raid
from common.config import MASTER_ID
from .achievements import grant_achievement
from common.config import bot_state
from common.config import bot_state, GROUPS_FOR_BROADCAST 

# 奇袭系统核心配置
ATTACK_COST = 50  # 每次奇袭的情报费用
ATTACKER_COOLDOWN = 6 * 3600  # 攻击者冷却时间 (6小时)
VICTIM_COOLDOWN = 12 * 3600  # 受害者保护时间 (12小时)
NEWBIE_PROTECTION_THRESHOLD = 1000  # 新手保护总资产阈值
MIN_POCKET_RESERVE = 50  # 遇袭后最低保留鱼干
STEAL_PERCENTAGE_RANGE = (0.2, 0.4)  # 偷取口袋鱼干的百分比范围
ATTACKER_KEEP_RATIO = 0.7  # 攻击者得手后能保留的比例

# 注册指令
attack_matcher = on_command("奇袭", aliases={"偷袭"}, priority=5, block=True)

@attack_matcher.handle()
@log_item_stats # 添加装饰器
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    attacker_id = str(event.user_id)
    attacker_data = get_or_create_user(attacker_id)
    attacker_name = event.sender.card or event.sender.nickname

    # 1. 解析目标
    mentions = [msg.data['qq'] for msg in args if msg.type == 'at']
    if not mentions:
        await matcher.finish("你要对谁发起奇袭？请 @ 一个目标。")
        return

    victim_id = mentions[0]
    
    # 前置检查
    
    # a. 基础目标检查
    if victim_id == attacker_id:
        await matcher.finish("你不能奇袭自己哦，太怪了！")
        return
    if victim_id == str(bot.self_id):
        await matcher.finish("（年年瞬间躲到了你的身后）呜！为什么要奇袭年年！我、我可没有小鱼干的！")
        return
    if victim_id == MASTER_ID:
        await matcher.finish("（年年张开双臂，挡在了你和主人之间）不许对主人出手！你想都别想！")
        return

    victim_data = get_or_create_user(victim_id)
    try:
        victim_info = await bot.get_group_member_info(group_id=event.group_id, user_id=int(victim_id))
        victim_name = victim_info.get('card') or victim_info.get('nickname')
    except Exception:
        victim_name = "那位神秘人"

    current_time = time.time()


    force_success = False

    # b. 攻击者冷却检查
    if current_time - attacker_data.get('last_attack_time', 0.0) < ATTACKER_COOLDOWN:
        remaining_time = int((attacker_data.get('last_attack_time', 0.0) + ATTACKER_COOLDOWN - current_time) / 60)
        await matcher.finish(f"你的体力还没恢复呢，每次行动后都需要休息一下。大约还需要 {remaining_time} 分钟才能再次出动。")
        return

    # c. 受害者保护期检查
    if current_time < victim_data.get('under_protection_until', 0.0):
        await matcher.finish(f"对方现在警惕性很高，我们还是等他放松一点再动手吧！他现在还处于被保护的状态。")
        return

    # d. 新手保护检查
    victim_total_assets = victim_data['fish_count'] + victim_data['bank_savings']['balance']
    if victim_total_assets < NEWBIE_PROTECTION_THRESHOLD:
        await matcher.finish("“放过他吧...” 年年拉了拉你的衣角，“他还只是个可怜的新人，我们去找个更‘富有’的目标怎么样？”")
        return

    # e. 检查情报费
    if attacker_data['fish_count'] < ATTACK_COST:
        await matcher.finish(f"情报费都不够付呀！发起一次奇袭需要 {ATTACK_COST} 条小鱼干，你身上的钱不够哦。")
        return

    # 道具使用判定
    active_buffs = attacker_data.get('active_buffs', [])
    used_item_text = ""
    success_chance_bonus = 0

    # 侦察Buff检测逻辑
    scout_bonus = 0
    scout_buff_applied = False # 设置一个标志位，用于后续判断是否需要清除Buff
    scout_buff = attacker_data.get('scout_buff')

    # 检查Buff是否存在、是否对当前目标有效、是否在有效期内
    if scout_buff and isinstance(scout_buff, dict) and time.time() < scout_buff.get('expires_at', 0):
        if scout_buff.get('target_id') == victim_id:
            scout_bonus = scout_buff.get('bonus', 0)
            used_item_text += f"\n💡你事先进行的侦察派上了用场，让你对目标的行动了如指掌！(成功率提升{int(scout_bonus*100)}%！)"
            scout_buff_applied = True 

    # 检查是否使用了“隐身斗篷”Buff
    cloak_buff_index = -1
    for i, buff in enumerate(active_buffs):
        if isinstance(buff, dict) and buff.get("name") == "猫咪的隐身斗篷":
            cloak_buff_index = i
            break
    
    if cloak_buff_index != -1:
        success_chance_bonus = 0.20 # 斗篷提供20%的成功率加成
        used_item_text = "\n你披上了【猫咪的隐身斗篷】，身影在阴影中若隐若现，行动变得更加诡秘！(成功率大幅提升！)"

    # 检查“恶魔之怒”Buff
    demon_wrath_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("effect_id") == "demon_wrath_buff"), None)
    if demon_wrath_buff and demon_wrath_buff.get("expires_at", 0) > current_time:
        # 未配置增益幅度时，默认使用 30%。
        bonus = demon_wrath_buff.get("attack_success_rate", 0.3) 
        success_chance_bonus += bonus # 使用 += 是为了可以和斗篷等其他Buff叠加
        used_item_text += f"\n你感觉体内充满了来自【恶魔之怒】的狂野力量，眼神变得极具攻击性！(成功率提升{int(bonus*100)}%！)"
        
    # 年年的守护符判定
    # 在进行任何成功率计算之前，优先检查受害者是否被守护符保护
    victim_inventory = victim_data.get('inventory', [])
    if "年年的守护符" in victim_inventory:
        settle_pocket_raid(
            attacker_id, victim_id, current_time, outcome="guard_charm",
            info_fee=ATTACK_COST, stolen_amount=0, kept_amount=0,
            minimum_reserve=MIN_POCKET_RESERVE,
            attacker_cooldown=ATTACKER_COOLDOWN,
            victim_cooldown=VICTIM_COOLDOWN,
            cloak_used=cloak_buff_index != -1,
        )
        consume_item("小鱼干", ATTACK_COST)
        consume_item("年年的守护符", 1)
        if cloak_buff_index != -1:
            consume_item("猫咪的隐身斗篷", 1)

        # 授予攻击者“撞上铁板”成就
        await grant_achievement(bot, event, attacker_id, "撞上铁板")

        await matcher.finish(
            f"你的行动被一道突如其来的金色光芒阻止了！\n"
            f"光芒中，年年的声音在你脑海中响起：“不许伤害我的家人！”\n"
            f"【奇袭失败】「{victim_name}」似乎被一股神秘的力量守护着，你感觉自己撞在了一面温暖而坚不可摧的墙上！"
        )
        return
    
    # 核心判定

    # 基础成功率 55%
    success_chance = 0.55 + success_chance_bonus + scout_bonus
    
    # 好感度修正
    attacker_favor = attacker_data.get('favorability', 0)
    victim_favor = victim_data.get('favorability', 0)
    
    # 攻击方好感度加成 (最高+10%)
    if attacker_favor > 50:
        success_chance += min(0.10, (attacker_favor - 50) * 0.0001)
    # 攻击方好感度惩罚 (最高-10%)
    elif attacker_favor < 0:
        success_chance -= min(0.10, abs(attacker_favor) * 0.0002)

    # 检查受害者是否处于“恶魔之怒”状态
    victim_active_buffs = victim_data.get('active_buffs', [])
    victim_demon_wrath_buff = next((b for b in victim_active_buffs if isinstance(b, dict) and b.get("effect_id") == "demon_wrath_buff"), None)
    if victim_demon_wrath_buff and victim_demon_wrath_buff.get("expires_at", 0) > current_time:
        debuff_bonus = victim_demon_wrath_buff.get("be_attacked_rate", 0.15)
        success_chance += debuff_bonus
        # 给攻击者一个明确的提示，让他知道为什么成功率变高了
        used_item_text += f"\n你发现对方似乎因为某种力量而变得大意，浑身都是破绽！(你的成功率提升了{int(debuff_bonus*100)}%！)"


    # 年年的庇护：好感度减益
    # 年年对朋友的守护将直接转化为对攻击者成功率的减益，让战斗结果更具策略性。
    favor_penalty = 0
    shelter_level = 0  # 庇护等级，用于后续失败时触发特殊剧情
    shelter_text = ""  # 庇护提示文本

    if victim_favor > 1500:
        favor_penalty = 0.40  # 成为“家人”的目标极难被奇袭
        shelter_level = 3
        shelter_text = "\n（年年的目光似乎穿透了阴影，正关切地注视着对方，你感到一股无形的压力...）"
    elif victim_favor > 800:
        favor_penalty = 0.25  # “挚友”身边仿佛有羁绊之力在守护
        shelter_level = 2
        shelter_text = "\n（你似乎听到了年年的轻哼，她好像对你的目标很熟悉...）"
    elif victim_favor > 300:
        favor_penalty = 0.15  # 对“好朋友”下手，会引起年年的注意
        shelter_level = 1
    
    # 应用好感度减益
    success_chance -= favor_penalty
    
    # 提示斗篷效果已生效。
    if success_chance_bonus > 0 and favor_penalty > 0:
        used_item_text += f"但斗篷的魔力似乎正在努力抵消那股来自年年的神秘力量！"

    if shelter_level > 1: # 仅在对方是挚友或家人时进行高风险提示
        await bot.send(event, message=f"你支付了 {ATTACK_COST} 小鱼干作为情报费。{shelter_text}\n你察觉到这次行动的风险非同寻常，但箭已在弦，不得不发！祝你好运喵...")
        await asyncio.sleep(1.5) # 短暂暂停1.5秒，用于营造氛围

    
    # 随机roll点判定成功
    if force_success or random.random() < success_chance:
        # 奇袭成功

        # 计算可偷窃的最大金额
        max_stealable = max(0, victim_data['fish_count'] - MIN_POCKET_RESERVE)
        if max_stealable == 0:
             settle_pocket_raid(
                 attacker_id, victim_id, current_time, outcome="empty_success",
                 info_fee=ATTACK_COST, stolen_amount=0, kept_amount=0,
                 minimum_reserve=MIN_POCKET_RESERVE,
                 attacker_cooldown=ATTACKER_COOLDOWN,
                 victim_cooldown=VICTIM_COOLDOWN,
                 cloak_used=cloak_buff_index != -1,
             )
             consume_item("小鱼干", ATTACK_COST)
             if cloak_buff_index != -1:
                 consume_item("猫咪的隐身斗篷", 1)
             await matcher.finish(f"你成功地接近了「{victim_name}」，却发现他口袋里空空如也，连{MIN_POCKET_RESERVE}条备用鱼干都凑不齐。你只好无奈地放弃了。")
             return

        # 实际偷窃金额
        steal_percent = random.uniform(STEAL_PERCENTAGE_RANGE[0], STEAL_PERCENTAGE_RANGE[1])
        stolen_amount = min(max_stealable, int(victim_data['fish_count'] * steal_percent))
        
        # 攻击者实际获得
        kept_amount = int(stolen_amount * ATTACKER_KEEP_RATIO)

        settlement = settle_pocket_raid(
            attacker_id, victim_id, current_time, outcome="success",
            info_fee=ATTACK_COST, stolen_amount=stolen_amount,
            kept_amount=kept_amount, minimum_reserve=MIN_POCKET_RESERVE,
            attacker_cooldown=ATTACKER_COOLDOWN,
            victim_cooldown=VICTIM_COOLDOWN,
            cloak_used=cloak_buff_index != -1,
            scout_used=scout_buff_applied,
        )
        bounty_reward = settlement['bounty_reward']
        is_victim_wanted = bounty_reward > 0
        if is_victim_wanted:
            # Repository 已在同一事务内持久化移除悬赏；这里只同步内存视图。
            dict.pop(bot_state.get("wanted_list", {}), victim_id, None)
        consume_item("小鱼干", ATTACK_COST + stolen_amount)
        produce_item("小鱼干", kept_amount + bounty_reward)
        if cloak_buff_index != -1:
            consume_item("猫咪的隐身斗篷", 1)
        
        # 成就判定
        if settlement['rob_success_count'] == 1:
            await grant_achievement(bot, event, attacker_id, "初次作案")
        if settlement['times_robbed_count'] == 1:
            await grant_achievement(bot, event, victim_id, "破财消灾")

       # 上榜判定
        # 只有在受害者不是通缉犯时，攻击者才有可能因为这次攻击而上榜
        if not is_victim_wanted:
            WANTED_THRESHOLD = 3 # 每周成功奇袭3次上榜
            if settlement['weekly_attack_success_count'] >= WANTED_THRESHOLD and attacker_id not in bot_state.get("wanted_list", {}):
                # 成为通缉犯
                new_bounty = random.randint(300, 500)
                reason = f"一周内掠夺次数过多，是个惯犯！"
                bot_state["wanted_list"][attacker_id] = {"bounty": new_bounty, "reason": reason}

                # 授予“江洋大盗”成就
                await grant_achievement(bot, event, attacker_id, "江洋大盗")

                # 全服广播
                try:
                    bot = get_bot()
                    broadcast_message = (
                        f"🚨 全境通缉令！ 🚨\n"
                        f"“喵！各位注意！” 年年吹响了警哨，“江洋大盗「{attacker_name}」因短时间内频繁作案，现已被正式通缉！\n"
                        f"当前悬赏金为【{new_bounty}】小鱼干！请各位勇者行动起来，维护正义（和瓜分赏金）吧！”"
                    )
                    for group_id in GROUPS_FOR_BROADCAST:
                        await bot.send_group_msg(group_id=int(group_id), message=broadcast_message)
                        await asyncio.sleep(1)
                except Exception as e:
                    print(f"[通缉系统] 广播通缉令失败: {e}")

            
        # 发送战报
        bounty_text = ""
        if bounty_reward > 0:
            bounty_text = f"\n你成功击败了通缉犯，额外获得了【{bounty_reward}】小鱼干的悬赏金！真是为民除害！"
            # 授予“五星好市民”成就
            await grant_achievement(bot, event, attacker_id, "五星好市民")

        response = (
            f"夜黑风高，正是行动的好时机！{used_item_text}\n"  # 加入道具使用文本
            f"你悄悄地接近了「{victim_name}」... 得手了！\n"
            f"你成功地从他身上拿走了【{stolen_amount}】条小鱼干！\n"
            f"但在慌乱的撤退中，有{stolen_amount - kept_amount}条掉进了路边的草丛里...可惜！\n"
            f"--------------------\n"
            f"最终你获得了【{kept_amount}】条小鱼干！{bounty_text}\n" # 加入悬赏金文本
            f"（你的行动被年年看在眼里，她对你的好感度降低了！）"
        )
        await matcher.finish(response)

    else:
        # 奇袭失败
        
        # 优先判定是否因为“年年的庇护”而失败，并触发特殊剧情
        if shelter_level > 0:
            # 等级三：家人的守护 (好感度 > 300)
            if shelter_level == 3:
                settle_pocket_raid(
                    attacker_id, victim_id, current_time, outcome="shelter_3",
                    info_fee=ATTACK_COST, stolen_amount=0, kept_amount=0,
                    minimum_reserve=MIN_POCKET_RESERVE,
                    attacker_cooldown=ATTACKER_COOLDOWN,
                    victim_cooldown=VICTIM_COOLDOWN,
                    cloak_used=cloak_buff_index != -1,
                )
                consume_item("小鱼干", ATTACK_COST)
                produce_item("年年的守护符", 1)
                if cloak_buff_index != -1:
                    consume_item("猫咪的隐身斗篷", 1)
                
                await grant_achievement(bot, event, victim_id, "年年的守护")
                await matcher.finish(
                    f"你的行动彻底失败了！空气仿佛凝固，年年的身影如幻影般出现，她的双眸中闪烁着你从未见过的金色光芒。\n"
                    f"“我的家人，不容许任何人伤害。” 她轻声说道，一股温暖而强大的力量将你远远弹开！\n"
                    f"【奇袭失败】年年不仅保护了「{victim_name}」，还在他的背包里悄悄留下了一枚【年年的守护符】作为礼物！"
                )
                return

            # 等级二：羁绊的反击 (好感度 > 200)
            elif shelter_level == 2:
                settlement = settle_pocket_raid(
                    attacker_id, victim_id, current_time, outcome="shelter_2",
                    info_fee=ATTACK_COST, stolen_amount=0, kept_amount=0,
                    minimum_reserve=MIN_POCKET_RESERVE,
                    attacker_cooldown=ATTACKER_COOLDOWN,
                    victim_cooldown=VICTIM_COOLDOWN,
                    cloak_used=cloak_buff_index != -1,
                )
                penalty_loss = settlement['penalty_loss']
                consume_item("小鱼干", ATTACK_COST + penalty_loss)
                if cloak_buff_index != -1:
                    consume_item("猫咪的隐身斗篷", 1)
                
                await grant_achievement(bot, event, victim_id, "年年的守护")
                await matcher.finish(
                    f"你的行动被年年看穿了！她迅速冲到「{victim_name}」身前，并对你做了一个可爱的鬼脸。\n"
                    f"“略略略！想欺负我喜欢的人，门都没有！” 一道看不见的屏障出现，你撞了上去，反而摔了一跤，口袋里的【{penalty_loss}】条小鱼干都飞了出去！\n"
                    f"【奇袭失败】你受到了羁绊之力的反击，损失惨重！"
                )
                return

            # 等级一：年年的庇护 (好感度 > 100)
            elif shelter_level == 1:
                settle_pocket_raid(
                    attacker_id, victim_id, current_time, outcome="shelter_1",
                    info_fee=ATTACK_COST, stolen_amount=0, kept_amount=0,
                    minimum_reserve=MIN_POCKET_RESERVE,
                    attacker_cooldown=ATTACKER_COOLDOWN,
                    victim_cooldown=VICTIM_COOLDOWN,
                    cloak_used=cloak_buff_index != -1,
                )
                consume_item("小鱼干", ATTACK_COST)
                if cloak_buff_index != -1:
                    consume_item("猫咪的隐身斗篷", 1)
                await grant_achievement(bot, event, victim_id, "年年的守护")
                await matcher.finish(
                    f"就在你即将得手时，年年突然闪现到「{victim_name}」面前！\n"
                    f"“不许欺负他！” 她气鼓鼓地瞪着你，身上散发出不容侵犯的气场。\n"
                    f"【奇袭失败】你被年年的气势震慑，只好灰溜溜地放弃了行动。"
                )
                return

        # 如果不是因为庇护，或者庇护等级不足以触发特殊剧情，则执行标准失败流程
        # 老鼠夹子与替身玩偶判定
        victim_inventory = victim_data.get('inventory', [])
        trap_triggered = False
        if "老鼠夹子" in victim_inventory and random.random() < 0.40:
            trap_triggered = True

        attacker_inventory = attacker_data.get('inventory', [])
        scapegoat_triggered = False
        if "替身玩偶" in attacker_inventory:
            scapegoat_triggered = True

        settlement = settle_pocket_raid(
            attacker_id, victim_id, current_time, outcome="standard_failure",
            info_fee=ATTACK_COST, stolen_amount=0, kept_amount=0,
            minimum_reserve=MIN_POCKET_RESERVE,
            attacker_cooldown=ATTACKER_COOLDOWN,
            victim_cooldown=VICTIM_COOLDOWN,
            cloak_used=cloak_buff_index != -1,
            scout_used=scout_buff_applied,
            trap_triggered=trap_triggered,
            scapegoat_triggered=scapegoat_triggered,
        )
        penalty_loss = settlement['penalty_loss']
        compensation = settlement['compensation']
        consume_item("小鱼干", ATTACK_COST + penalty_loss)
        produce_item("小鱼干", compensation)
        if cloak_buff_index != -1:
            consume_item("猫咪的隐身斗篷", 1)
        if trap_triggered:
            consume_item("老鼠夹子", 1)
        if scapegoat_triggered:
            consume_item("替身玩偶", 1)

        if get_or_create_user(attacker_id).get('rob_fail_count', 0) == 1:
            await grant_achievement(bot, event, attacker_id, "倒霉蛋")

        # 组合标准失败战报
        if trap_triggered:
             trap_text = (
                f"你的鬼祟行踪被「{victim_name}」发现了！\n"
                f"慌不择路之间，你感觉脚下“咔嚓”一声！原来是对方早就布置好的【老鼠夹子】！\n"
                f"剧痛让你发出惨叫，口袋里的【{penalty_loss}】条小鱼干也因此掉了一地！\n"
            )
        else:
             trap_text = (
                f"你的鬼祟行踪被「{victim_name}」发现了！\n"
                f"“你想干嘛！” 对方一声大喝，吓得你脚下一滑，不仅什么都没拿到，还从自己口袋里摔出了【{penalty_loss}】条小鱼干！\n"
            )

# ---
        # 基于实际胜率的复盘感叹
        regret_text = ""
        if success_chance >= 0.75:
            regret_text = "你明明已经算好了一切，直觉告诉你胜券在握，却偏偏在最关键的一步出现了致命的意外……\n"
        elif success_chance <= 0.35:
            regret_text = "你心里清楚这本就是火中取栗，实力的悬殊让你的试探付出了惨痛的代价……\n"
        # ---

        response = (
            trap_text +
            regret_text + # 将感叹文本拼接入最终回复
            f"--------------------\n"
            f"【奇袭失败】真是偷鸡不成蚀把米！年年对你的好感度也大幅降低了。\n"
            f"（你的部分情报费被年年拿去补偿给了「{victim_name}」，他获得了{compensation}条小鱼干作为精神损失费。）"
        )
        
        if scapegoat_triggered:
            response += "\n\n就在你即将遭受损失时，你背包里的【替身玩偶】突然跳了出来，代替你摔了个粉碎！“嘿嘿，抓不到我吧！”玩偶的碎片似乎还在嘲笑对方。\n【你的小鱼干被保住了！】"

        await matcher.finish(response)

# 通缉榜查询指令
bounty_board_matcher = on_command("通缉榜", aliases={"悬赏榜"}, priority=5, block=True)
@bounty_board_matcher.handle()
async def _(matcher: Matcher):
    wanted_list = bot_state.get("wanted_list", {})
    if not wanted_list:
        await matcher.finish("（年年看了看公告板）太好了！今天天下太平，没有需要被通缉的坏蛋！")
        return

    response = "🚨 年年悬赏通缉榜 🚨\n--------------------\n"
    for user_id, info in wanted_list.items():
        at_user = MessageSegment.at(user_id)
        response += (
            f"👤【通缉对象】: {at_user}\n"
            f"💰【悬赏金额】: {info['bounty']} 小鱼干\n"
            f"⚖️【上榜理由】: {info['reason']}\n"
            f"--------------------\n"
        )
    response += "成功「/奇袭」通缉犯的勇者，可以获得额外的悬赏金哦！"
    await matcher.finish(response)

# 每周自动重置任务
@scheduler.scheduled_job("cron", day_of_week="mon", hour=5, minute=0, id="weekly_bounty_reset")
async def weekly_bounty_reset():
    """每周一凌晨5点，清空通缉榜和用户的周常计数"""
    print("[通缉系统] 开始执行每周重置任务...")
    
    # 1. 清空通缉榜
    bot_state["wanted_list"] = {}
    
    # 2. 重置所有用户的周常计数字段
    all_users = get_all_users_data()
    for user_doc in all_users:
        # 只有在字段存在时才更新，避免为不活跃用户写入数据
        if 'weekly_attack_success_count' in user_doc and user_doc['weekly_attack_success_count'] > 0:
            update_user_assets_hybrid(user_doc['id'], {'weekly_attack_success_count': 0})

    print("[通缉系统] 每周重置任务完成！通缉榜和用户计数已清零。")

# 复仇指令

revenge_matcher = on_command("复仇", priority=4, block=True)
@log_item_stats 
@revenge_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    attacker_id = str(event.user_id)
    attacker_data = get_or_create_user(attacker_id)
    attacker_name = event.sender.card or event.sender.nickname
    current_time = time.time()

    # 1. 检查是否有复仇目标
    revenge_info = attacker_data.get('revenge_target')
    if not revenge_info or not isinstance(revenge_info, dict):
        await matcher.finish("你现在没有需要复仇的目标。君子报仇，先得有仇！")
        return

    # 2. 检查复仇是否已过期
    if current_time > revenge_info.get('expires_at', 0):
        # 清理掉过期的复仇目标
        update_user_assets_hybrid(attacker_id, {'revenge_target': None})
        await matcher.finish("你的复仇之心已经冷却，目标也早已消失在人海...下次手脚要快点！")
        return

    victim_id = revenge_info['id']
    victim_data = get_or_create_user(victim_id)
    try:
        victim_info = await bot.get_group_member_info(group_id=event.group_id, user_id=int(victim_id))
        victim_name = victim_info.get('card') or victim_info.get('nickname')
    except Exception:
        victim_name = "那个家伙"

    # 复仇没有冷却和费用，但会消耗复仇机会
    # 成功率大幅提升！
    success_chance = 0.80 # 基础80%成功率

    # 判定成功
    if random.random() < success_chance:
        # 奇袭成功
        max_stealable = max(0, victim_data['fish_count'] - MIN_POCKET_RESERVE)
        if max_stealable == 0:
            settle_revenge(
                attacker_id, victim_id, current_time, stolen_amount=0,
                kept_amount=0, minimum_reserve=MIN_POCKET_RESERVE,
            )
            await matcher.finish(f"你燃起复仇的怒火，找到了「{victim_name}」，却发现他已经穷困潦倒。你叹了口气，放弃了这次复仇。")
            return

        # 偷取金额也更高
        steal_percent = random.uniform(0.3, 0.5) 
        stolen_amount = min(max_stealable, int(victim_data['fish_count'] * steal_percent))
        kept_amount = int(stolen_amount * 0.9) # 复仇时自己能保留更多

        consume_item("小鱼干", stolen_amount) 
        produce_item("小鱼干", kept_amount)   

        settle_revenge(
            attacker_id, victim_id, current_time, stolen_amount=stolen_amount,
            kept_amount=kept_amount, minimum_reserve=MIN_POCKET_RESERVE,
        )
        
        # 授予成就
        await grant_achievement(bot, event, attacker_id, "君子报仇，十年不晚")

        response = (
            f"“以牙还牙，以眼还眼！”你胸中燃起复仇的火焰，对「{victim_name}」发起了宿命的对决！\n"
            f"对方显然没想到你敢回来，被你的气势所震慑！你成功夺回了本该属于你的【{stolen_amount}】条小鱼干！\n"
            f"“这是我的！”你将战利品紧紧抱在怀里，这次只在匆忙中掉落了{stolen_amount - kept_amount}条。\n"
            f"--------------------\n"
            f"最终你净赚【{kept_amount}】条小鱼干！年年看到了你的决心，对你的好感悄悄提升了。毕竟，自己的东西就要靠自己拿回来嘛！"
        )
        await matcher.finish(response)
    else:
        # 复仇失败
        settle_revenge(
            attacker_id, victim_id, current_time, stolen_amount=0,
            kept_amount=0, minimum_reserve=MIN_POCKET_RESERVE,
        )
        await matcher.finish(f"你试图向「{victim_name}」复仇，但对方似乎早有准备，你的行动失败了...看来只能暂避锋芒，另寻时机。")


# ---
# 突袭金库 (抢银行)
# ---

# 金库突袭系统配置
BANK_ROB_BASE_COST = 150  # 尝试突袭一次的成本
BANK_ROB_COST_SCALING_FACTOR = 0.01 # 成本随目标金库的增长系数 (1%)
BANK_ROB_MAX_COST = 10000 # 最高成本上限，防止成本无限膨胀
BANK_ROB_ATTACKER_COOLDOWN = 12 * 3600  # 攻击者冷却时间 (12小时)
BANK_ROB_VICTIM_PROTECTION = 72 * 3600  # 遇袭后受害者保护时间 (72小时)
BANK_ROB_MIN_VICTIM_ASSETS = 20000  # 目标银行至少需要10000存款才可被设为目标
BANK_ROB_STEAL_PERCENTAGE_RANGE = (0.05, 0.10)  # 成功后偷取银行存款的百分比范围 (5%~10%)
BANK_ROB_ATTACKER_KEEP_RATIO = 0.7  # 攻击者得手后能保留的比例 (70%)
BANK_ROB_BASE_SUCCESS_CHANCE = 0.15  # 基础成功率 (15%)
BANK_ROB_FAILURE_PENALTY_HOURS = 24 # 失败后银行账户冻结小时数

bank_rob_matcher = on_command("突袭金库", aliases={"抢银行"}, priority=4, block=True)

@bank_rob_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    attacker_id = str(event.user_id)
    attacker_data = get_or_create_user(attacker_id)
    attacker_name = event.sender.card or event.sender.nickname
    current_time = time.time()

    # 1. 解析目标
    mentions = [msg.data['qq'] for msg in args if msg.type == 'at']
    if not mentions:
        await matcher.finish("你要对谁的金库下手？请 @ 一个目标。")
        return

    victim_id = mentions[0]

    # 核心逻辑：检查“禁忌的契约”Buff
    force_success = False
    attacker_buffs = attacker_data.get('active_buffs', [])
    buff_index_to_remove = -1

    # 检查攻击方是否持有“禁忌契约”
    for i, buff in enumerate(attacker_buffs):
        if (isinstance(buff, dict) and 
            buff.get("effect_id") == "guaranteed_bank_rob" and 
            time.time() < buff.get("expires_at", 0) and
            buff.get("target_id") == victim_id):
            
            force_success = True
            buff_index_to_remove = i
            break
    
    # 2. 基础目标检查
    if victim_id == attacker_id:
        await matcher.finish("你不能洗劫自己的金库，这太傻了！")
        return
    if victim_id == str(bot.self_id):
        await matcher.finish("“你...你疯了吗！？”（年年护住自己的小金库，尾巴毛都炸起来了）“这、这里面都是我的宝藏！你敢！”")
        return
    if victim_id == MASTER_ID:
        await matcher.finish("（年年坚定地挡在主人面前）“想对主人的资产动手？先从我的爪子上跨过去！”")
        return

    victim_data = get_or_create_user(victim_id)
    try:
        victim_info = await bot.get_group_member_info(group_id=event.group_id, user_id=int(victim_id))
        victim_name = victim_info.get('card') or victim_info.get('nickname')
    except Exception:
        victim_name = "那位储户"

    victim_bank_balance = victim_data.get('bank_savings', {}).get('balance', 0)

    victim_is_immune = False
    victim_active_buffs = victim_data.get('active_buffs', [])
    for buff in victim_active_buffs:
        if isinstance(buff, dict) and buff.get("effect_id") == "bank_rob_immunity" and buff.get("expires_at", 0) > time.time():
            victim_is_immune = True
            break

    # 核心判定：如果目标免疫，且攻击方没有强制成功的Buff，则行动失败
    if victim_is_immune and not force_success:
        await matcher.finish(
            f"（你刚准备对「{victim_name}」的金库下手，一道心形的光之壁突然在你面前展开，将你远远弹开！你似乎听到了年年模糊的声音在空气中回响：“不许...对我最重要的人出手！）"
        )
        return

    # 如果强制成功，则跳过所有常规前置检查
    actual_cost = 0
    if not force_success:
        # 3. 前置条件检查
        # a. 攻击者冷却检查
        if current_time - attacker_data.get('last_bank_rob_time', 0.0) < BANK_ROB_ATTACKER_COOLDOWN:
            remaining_time = int((attacker_data.get('last_bank_rob_time', 0.0) + BANK_ROB_ATTACKER_COOLDOWN - current_time) / 3600)
            await matcher.finish(f"（你回想起上次行动搞出的动静，整个银行现在都处于高度警戒状态。你的直觉告诉你，必须等风头过去...至少还需要【{remaining_time}】小时。）")
            return

        # b. 受害者保护期检查
        if current_time < victim_data.get('under_protection_until', 0.0):
            await matcher.finish(f"（你通过自己的情报渠道得知，目标「{victim_name}」的金库刚刚经历过一次安全升级，现在防卫森严。你似乎能感觉到暗处有精英守卫的锐利目光...现在动手无异于自投罗网。）")
            return

        # c. 目标资产检查
        if victim_bank_balance < BANK_ROB_MIN_VICTIM_ASSETS:
            await matcher.finish(f"（经过一番侦查，你发现目标「{victim_name}」的金库规模不大。为了这点可能的收益去冒巨大的风险，似乎并不划算...你决定寻找一个更“富有”的目标。）")
            return

        # d. 动态计算行动成本
        dynamic_cost = int(BANK_ROB_BASE_COST + (victim_bank_balance * BANK_ROB_COST_SCALING_FACTOR))
        actual_cost = min(dynamic_cost, BANK_ROB_MAX_COST)

        # e. 检查行动资金
        if attacker_data['fish_count'] < actual_cost:
            await matcher.finish(f"（你盘算了一下，发现要策划如此周密的行动，手头的【{actual_cost}】条小鱼干的准备资金还不够...计划只能暂时搁置。）")
            return

        # 行动开始的场景描述
        await bot.send(event, f"夜色如墨，你深吸一口气，将【{actual_cost}】条小鱼干作为本次行动的全部投入，购买了精密的工具并规划好了每一条路线。\n万事俱备，你悄无声息地潜入了年年银行的深处，目标——「{victim_name}」的私人金库！\n行动，开始了！")
        await asyncio.sleep(2) # 营造紧张感
    
    else: # 如果强制成功，则发送特殊提示
        await bot.send(event, "【禁忌的契约之证】的力量在你体内爆发，世界的法则为你让路！这次行动，无人能挡！\n就连年年布下的‘绝对领域’，在这股力量面前也如薄纸般破碎！")
        await asyncio.sleep(2)
     
    # 1. 获取15%的基准成功率
    success_chance = BANK_ROB_BASE_SUCCESS_CHANCE
    
    # 2. 计算双方好感度差距，得出唯一的“净优势修正值”
    attacker_favor = attacker_data.get('favorability', 0)
    victim_favor = victim_data.get('favorability', 0)
    favor_difference = attacker_favor - victim_favor
    
    advantage_modifier = 0
    # 判断攻击方是否具有优势
    if favor_difference > 100:
        if favor_difference >= 800: advantage_modifier = 0.15  # 巨大优势, 修正+15% (总计可达30%)
        elif favor_difference >= 500: advantage_modifier = 0.10  # 显著优势, 修正+10% (总计可达25%)
        elif favor_difference >= 300: advantage_modifier = 0.07  # 有效优势, 修正+7% (总计可达22%)
        else: advantage_modifier = 0.03  # 轻微优势, 修正+3% (总计可达18%)
    # 判断攻击方是否处于劣势
    elif favor_difference < -100:
        if favor_difference <= -800: advantage_modifier = -0.10 # 巨大劣势, 修正-10% (总计可达5%)
        elif favor_difference <= -500: advantage_modifier = -0.08 # 显著劣势, 修正-8% (总计可达7%)
        else: advantage_modifier = -0.05 # 轻微劣势, 修正-5% (总计可达10%)
    
    # 3. 将净优势修正值应用到基础成功率上
    success_chance += advantage_modifier
    
    # 4. 最后进行一次硬性上下限限制，确保最终成功率严格处于 5% ~ 30% 的区间内
    success_chance = max(0.05, min(success_chance, 0.30))

    # Roll点判定
    if force_success or random.random() < success_chance:
        # 行动成功
        stolen_percentage = random.uniform(BANK_ROB_STEAL_PERCENTAGE_RANGE[0], BANK_ROB_STEAL_PERCENTAGE_RANGE[1])
        stolen_amount = int(victim_bank_balance * stolen_percentage)

        if force_success:
            # 使用禁忌契约时，分毫未损
            kept_amount = stolen_amount
        else:
            # 常规成功时，保留70%
            kept_amount = int(stolen_amount * BANK_ROB_ATTACKER_KEEP_RATIO)
        
        settle_bank_rob(
            attacker_id, victim_id, current_time, success=True,
            forced=force_success, action_cost=actual_cost,
            stolen_amount=stolen_amount, kept_amount=kept_amount,
            attacker_cooldown=BANK_ROB_ATTACKER_COOLDOWN,
            victim_min_bank=BANK_ROB_MIN_VICTIM_ASSETS,
            success_protection=BANK_ROB_VICTIM_PROTECTION,
            failure_protection=BANK_ROB_ATTACKER_COOLDOWN,
            failure_freeze_seconds=BANK_ROB_FAILURE_PENALTY_HOURS * 3600,
        )
        consume_item("小鱼干", actual_cost + stolen_amount)
        produce_item("小鱼干", kept_amount)
        
        # 授予成就
        await grant_achievement(bot, event, attacker_id, "银行大盗")

        if force_success:
            # 禁忌契约的专属成功回复
            response = (
                f"伴随着法则的哀鸣，禁忌的力量撕裂了现实。年年银行固若金汤的防御系统在你面前如同泡影般瓦解。\n\n"
                f"年年的身影出现在金库前，但她的眼中闪过的不再是愤怒，而是难以置信的惊愕与一丝受伤。她所有的守护之力...在这股不讲道理的力量面前都失去了意义。\n"
                f"你如入无人之境，平静地从「{victim_name}」的金库中取走了【{stolen_amount}】条小鱼干。在契约之力的庇护下，你分毫未损，将【{kept_amount}】条小鱼干纳入囊中。\n"
                f"--------------------\n"
                f"【契约已履行】你获得了 {kept_amount} 条小鱼干。在你转身离去时，你似乎感觉到，你与年年之间的守护契约...出现了一道无法弥补的裂痕。"
            )
        else:
            # 原有的常规成功回复
            response = (
                f"警报！警报！ 你制造了巨大的混乱，趁着安保猫猫手忙脚乱的瞬间，成功地冲入了「{victim_name}」的私人金库！\n\n"
                f"“抓住他！” 年年气急败坏的声音在身后响起，你抓起一大袋小鱼干就玩命地向外跑！\n"
                f"你成功从金库中夺走了【{stolen_amount}】条小鱼干！但在逃跑的路上，年年用她的平底锅打掉了你袋子的一个角，【{stolen_amount - kept_amount}】条小鱼干洒了回去！\n"
                f"--------------------\n"
                f"【行动成功】你最终获得了 {kept_amount} 条小鱼干！年年已经把你加入了黑名单，最近还是低调点好！"
            )
        await matcher.finish(response)
    else:
        # 行动失败
        # 惩罚机制结合口袋与银行存款进行罚款，杜绝藏钱漏洞！
        settlement = settle_bank_rob(
            attacker_id, victim_id, current_time, success=False,
            forced=False, action_cost=actual_cost, stolen_amount=0, kept_amount=0,
            attacker_cooldown=BANK_ROB_ATTACKER_COOLDOWN,
            victim_min_bank=BANK_ROB_MIN_VICTIM_ASSETS,
            success_protection=BANK_ROB_VICTIM_PROTECTION,
            failure_protection=BANK_ROB_ATTACKER_COOLDOWN,
            failure_freeze_seconds=BANK_ROB_FAILURE_PENALTY_HOURS * 3600,
        )
        confiscated_from_pocket = settlement['penalty_pocket']
        confiscated_from_bank = settlement['penalty_bank']
        consume_item(
            "小鱼干", actual_cost + confiscated_from_pocket + confiscated_from_bank
        )

        await grant_achievement(bot, event, attacker_id, "法网恢恢")

        # 根据失败原因生成不同文本
        fail_reason_msg = ""
        if victim_favor > 800: # 如果是因为受害者好感度太高而失败
            fail_reason_msg = f"你刚一靠近，就看到年年正和「{victim_name}」开心地聊天！她立刻就发现了鬼鬼祟祟的你！“我最好的朋友你也敢动！”"
        else:
            fail_reason_msg = f"你的计划才进行到一半，就被巡逻的精英安保猫猫发现了！“站住！你这个形迹可疑的家伙！”"

        # 构建包含详细罚款来源的响应消息
        penalty_details = []
        if confiscated_from_pocket > 0:
            penalty_details.append(f"从你口袋里掏走了【{confiscated_from_pocket}】条小鱼干")
        if confiscated_from_bank > 0:
            penalty_details.append(f"从你的银行账户里划走了【{confiscated_from_bank}】条")
        
        total_penalty_amount = confiscated_from_pocket + confiscated_from_bank
        total_actual_loss = actual_cost + total_penalty_amount # 计算包括作案工具在内的真实总损失
        
        penalty_text = "、".join(penalty_details) if penalty_details else "发现你已经身无分文，只好对你摇了摇头。"

        response = (
            f"【行动失败】\n{fail_reason_msg}\n\n"
            f"你被从天而降的巨大猫爪网当场捕获！年年叉着腰，气鼓鼓地走到你面前。\n"
            f"“哼！我就知道你想干坏事！” 她不仅没收了你的作案工具，还{penalty_text}，总计让你损失了【{total_actual_loss}】条小鱼干！\n"
            f"--------------------\n"
            f"更糟糕的是，年年以银行行长的名义宣布，你的个人银行账户已被冻结【{BANK_ROB_FAILURE_PENALTY_HOURS}】小时！“好好反省去吧！大坏蛋！”"
        )
        await matcher.finish(response)
