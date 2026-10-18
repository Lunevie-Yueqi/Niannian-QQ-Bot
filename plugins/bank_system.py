import time
import json
import asyncio
import datetime
import random
from nonebot import on_command, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Command 
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageEvent, MessageSegment, Message, PrivateMessageEvent, ActionFailed
from nonebot.permission import SUPERUSER
from common.sqlite_documents import Query
from common.data_manager import get_or_create_user, db, User, get_total_bank_savings_for_group, get_or_set_leaderboard_data, apply_leaderboard_rewards, update_user_assets_hybrid, update_user_and_vault, get_all_users_data, contribute_vault_defense, settle_vault_defense, start_vault_defense, settle_bank_withdrawal, create_bond_deposit, settle_matured_bond_deposits
from nonebot.adapters.onebot.v11 import MessageSegment, PrivateMessageEvent 
from .loan import check_and_process_default
from common.config import bot_state, save_bot_state, adjust_niannian_vault, GROUPS_FOR_BROADCAST, REAL_GROUPS_CONFIG, FAKE_GROUPS_CONFIG
from nonebot_plugin_apscheduler import scheduler
from .achievements import grant_achievement

# 银行系统设定
BANK_INTEREST_RATE = 0.001  # 年年银行的日利率 (0.1%)
BANK_NAME = "年年银行"

# 银行多样化文本库
BANK_TEXT_VARIANTS = {
    "welcome": [
        "欢迎光临{bank_name}！您的专属小鱼干管家，随时为您服务喵~",
        "哟，来存钱还是取钱呀？年年我可是很严格的哦！",
        "哼，需要本猫娘的服务吗？先看看你的账户吧！"
    ],
    "deposit_success": [
        "存入{amount}条小鱼干成功！看着你的储蓄增加，是不是很有成就感呀？",
        "搞定！{amount}条小鱼干已经安全地躺在你的{bank_name}账户里了。年年会帮你好好保管的！",
        "交易完成！你的小鱼干就交给我吧，没人比我更懂保管了！"
    ],
    "withdraw_success": [
        "给你给你！{amount}条小鱼干已取出。哼，可别太快花光了哦！",
        "好吧好吧，这是你的{amount}条小鱼干。要记得常来看看年年我呀！",
        "取款成功！{amount}条小鱼干到手，去买点好吃的吧！"
    ],
    "insufficient_pocket_funds": [
        "想存钱？可是你口袋里的小鱼干都不够{amount}条呢！",
        "你身上没有足够的小鱼干来完成这笔存款哦，先去赚点钱吧！"
    ],
    "insufficient_bank_funds": [
        "你的银行存款里没有那么多小鱼干啦！最多只能取出{balance}条哦。",
        "喂喂，想取{amount}条？你的银行余额可没这么多数目哦！"
    ],
    "invalid_amount": [
        "请输入一个有效的数字，或者使用'全部'哦！你输入的是什么东西呀！",
        "搞什么呀，这根本不是一个正确的数字！"
    ],
    "interest_generated": [
        "\n\n滴！检测到您有段时间没来了，{bank_name}为您结算了【{interest_amount}】条小鱼干的利息！继续努力积攒吧！",
        "\n\n叮咚！一份来自{bank_name}的惊喜！您获得了【{interest_amount}】条小鱼干的利息！是不是很棒？"
    ]
}

# 取款随机事件配置
WITHDRAW_EVENT_PROBABILITY = 0.01  # 每次取款时，有1%的概率触发随机事件

# 随机事件文本库 (按好感度分级)
RANDOM_WITHDRAWAL_EVENTS = {
    # 好感度为“深渊之敌” (< -200): 正义制裁！
    "abyssal_enemy": {
        "min_loss_rate": 0.20, # 最低扣除取款额的20%
        "max_loss_rate": 0.50, # 最高扣除取款额的50%
        "scenarios": [
            {"reason": "这是你背叛的代价！年年银行将对你执行最高级别的财富净化！", "dialogue": "你以为我的善良没有底线吗？好好记住这次教训！"},
            {"reason": "时空管理局有令：对你这种深渊级别的敌人，必须予以最严厉的经济制裁！", "dialogue": "我只是在执行公务，你应该感到荣幸才对。"},
            {"reason": "你的存在本身就是对猫猫世界的一种污染！正在对你的资产进行强制净化...", "dialogue": "别露出那种表情，对我来说，这只是在清理垃圾而已。"},
            {"reason": "每一次你试图从我这里拿走什么，都会付出更沉重的代价。这是法则。", "dialogue": "哼，愚蠢的家伙，到现在还不明白我们之间的差距吗？"},
            {"reason": "这笔钱，我代表所有被你伤害过的美好事物没收了。", "dialogue": "它将用于修复这个世界...当然，首先是用来给我买小鱼干！"},
            {"reason": "你的小鱼干里充满了负能量，我必须销毁它们，以免影响到我的金库！", "dialogue": "为了我的宝库安全，只能请你的小鱼干消失了哦。"},
            {"reason": "别想求饶，对于敌人，我从不手软。", "dialogue": "这是你当初选择与我为敌时，就该预料到的结局！"},
            {"reason": "年年银行，不仅保管财富，也执行正义。", "dialogue": "而现在，你的账户正在接受正义的审判！判决结果就是——没收！"},
            {"reason": "我感受到了来自你灵魂深处的恶意...这些小鱼干就作为“精神损失费”被我扣下了！", "dialogue": "说真的，看到你我都觉得晦气，拿走点东西补偿一下自己很合理吧？"},
            {"reason": "哼，你这种家伙的小鱼干，我碰一下都觉得脏。", "dialogue": "所以，我决定让它们从这个世界上彻底消失，你就不用谢我了。"},
            {"reason": "检测到你的行为严重破坏了世界的平衡，系统启动自动惩罚机制！", "dialogue": "没错，我就是系统。你有什么意见吗？"},
        ]
    },
    # 好感度极低 (< 0): 恶意侵占
    "hostile": {
        "loss_rate": 0.20, "min_loss": 10, "max_loss": 1000,
        "scenarios": [
            {"reason": "哼，这些就当年年的保管费了！", "dialogue": "你那是什么眼神？不满意吗？再看就把你剩下的也全拿走！"},
            {"reason": "你之前惹我生气了，这是给你的惩罚。", "dialogue": "怎么，不服气？那就别把钱存在我这呀，哼！"},
            {"reason": "年年银行有规定，对讨厌的家伙要收取“风险管理费”！", "dialogue": "没错，这个规定是我刚刚加上的，你就是第一个体验者！"},
            {"reason": "看到你的名字就来气，没收一部分作为精神损失费。", "dialogue": "你最好快点提升好感度，不然下次就不是这个数了。"},
            {"reason": "我觉得这些小鱼干的颜色不好看，帮你处理掉了。", "dialogue": "不用谢我，这是我应该做的。"},
            {"reason": "你的钱看起来太多了，我帮你“消费”了一点。", "dialogue": "别这么小气嘛，你应该感谢我促进了经济循环。"},
            {"reason": "这些小鱼干沾了灰，我帮你扔了。", "dialogue": "我可是很爱干净的猫，不能容忍我的银行里有脏东西。"},
            {"reason": "刚刚有只老鼠想偷你的钱，我帮你赶走了，这是我的报酬！", "dialogue": "你看，要不是我，你损失的就不止这么点了！"},
            {"reason": "这些是你上次弄脏我尾巴的清洗费。", "dialogue": "别装傻，我可都记着呢！"},
            {"reason": "唔...这些鱼干被我拿去投资了，但好像失败了。", "dialogue": "投资有风险，你懂的吧？主要责任在你，谁让你的钱这么倒霉。"},
        ]
    },
    # 好感度中等 (0-49): 调皮捣蛋
    "neutral": {
        "loss_rate": 0.10, "min_loss": 5, "max_loss": 500,
        "scenarios": [
            {"reason": "哎呀，手滑了一下，好像有几条掉进沙发缝里了...", "dialogue": "算了算了，别找了，就当是给沙发神的贡品吧！"},
            {"reason": "刚刚肚子有点饿，就、就随便吃了几个...", "dialogue": "放心！没吃多少的！大概...吧？"},
            {"reason": "我拿去买最新的猫抓板了，你看，这个很好玩哦！", "dialogue": "也算你一份啦，下次可以借你玩一下！"},
            {"reason": "你的小鱼干好像不太新鲜，我帮你处理了一部分哦。", "dialogue": "这是为了你的健康着想，你应该谢谢我才对！"},
            {"reason": "我在练习魔法，不小心把你的几条小鱼干变成蝴蝶飞走了...", "dialogue": "它们看起来很开心，我们也应该为它们感到高兴，对吧？"},
            {"reason": "呜...刚刚走路不小心绊倒了，洒了一些...", "dialogue": "都怪你啦！谁让你把钱放在这么不稳当的地方！"},
            {"reason": "我用它们来打水漂了，你看，我能打七个呢！", "dialogue": "这可是了不起的成就！你的小鱼干也算死得其所了。"},
            {"reason": "这些被我拿去当做游戏币，和别的猫打赌输掉了...", "dialogue": "别生气嘛，下次我一定能赢回来的！"},
            {"reason": "我看到隔壁小黑很可怜，就分了它一点...", "dialogue": "助猫为乐是美德，你也出了一份力哦！"},
            {"reason": "天气太热，有几条小鱼干融化了...", "dialogue": "真的！不信你自己闻闻，空气里都是鱼干的香味！"},
            {"reason": "我在上面画画，结果画坏了，只好扔掉了。", "dialogue": "艺术的道路总是充满牺牲，你要理解。"},
            {"reason": "它们说想去看看外面的世界，我就放生了。", "dialogue": "自由万岁！你不觉得这是一件很伟大的事吗？"},
        ]
    },
    # 好感度较高 (50-149): 无心之失
    "liked": {
        "loss_rate": 0.05, "min_loss": 1, "max_loss": 50,
        "scenarios": [
            {"reason": "对、对不起...刚才在数钱的时候，有几条被风吹走了...", "dialogue": "我、我已经很努力地去追了，但是它们飞得太快了...呜..."},
            {"reason": "喵呜...我不小心把墨水打翻，弄脏了几条...", "dialogue": "真的对不起！我下次会小心的！你别生气好不好？"},
            {"reason": "那个...我把你的小鱼干和我自己的混在一起了，好像多数错了...", "dialogue": "实在抱歉...要不，你摸摸我的头，就当是赔偿了？"},
            {"reason": "呜...我本来想帮你把小鱼干晒干一点，结果有只鸟叼走了一条...", "dialogue": "我帮你把那只坏鸟赶走了！下次它再也不敢来了！"},
            {"reason": "我...我拿了一条去确认是不是真的，不小心咬碎了...", "dialogue": "味道还不错...啊不对！对不起！我不是故意的！"},
            {"reason": "好像有条小鱼干过期了，为了你的安全，我帮你处理掉了。", "dialogue": "你看我多关心你呀！"},
            {"reason": "整理的时候，有一条不小心掉进存钱罐的夹层里了...", "dialogue": "拿不出来了...就让它成为我们之间的小秘密吧！"},
            {"reason": "对不起！我把它当成玩具，滚到床底下去了...", "dialogue": "床底下太黑了，我不敢进去找..."},
        ]
    },
    # 好感度极高 (>= 150): 有惊无险的玩笑
    "adored": {
        "loss_rate": 0.0, "min_loss": 0, "max_loss": 0, # 没有实际损失
        "scenarios": [
            {"reason": "刚刚年年肚子饿，偷吃了你一条小鱼干！", "dialogue": "——骗你的啦！看你这么好，怎么舍得吃你的东西呀！已经悄悄帮你补回去了哦！"},
            {"reason": "哼，我刚刚宣布，要没收你一半的财产！", "dialogue": "但是...看在你对我这么好的份上，本猫娘决定赦免你啦！一分都不会少你的！"},
            {"reason": "你的钱少了一条！是被我拿去买蝴蝶结了！", "dialogue": "嘻嘻，逗你玩的，你的小鱼干我一条都舍不得动呢，好好放着吧！"},
            {"reason": "警报！警报！你的银行账户遭到年年入侵！", "dialogue": "入侵结果...是帮你存了1条小鱼干的利息！快夸我！"},
            {"reason": "我刚刚不小心把你的钱和我的混在一起了...", "dialogue": "所以...干脆把我的也给你一点吧！谁让我们关系这么好呢！"},
        ]
    }
}

# 银行核心指令
bank_matcher = on_command("银行", aliases={"存款", "取款"}, priority=5, block=True)
vault_view_matcher = on_command("查看金库", aliases={"金库状态"}, priority=5, block=True) 

async def _calculate_and_apply_interest(user_id: str) -> str:
    """
    内部函数：计算并应用利息。
    如果产生了利息，返回一条通知消息，否则返回空字符串。
    """
    user = get_or_create_user(user_id)
    bank_info = user['bank_savings']
    today_str = str(datetime.date.today())

    # 【时光之轮·岁月流金】已经预支了未来三十天的普通利息。
    # 锁定期内每天只推进结算日期，不重复发放，定期存款等旧功能不受影响。
    if time.time() < float(user.get("time_wheel_interest_lock_until", 0)):
        if bank_info.get('last_interest_date') != today_str:
            bank_info['last_interest_date'] = today_str
            update_user_assets_hybrid(user_id, {'bank_savings': bank_info})
        return "⏳【岁月流金】未来的利息已经提前来到你手中；今天不会重复产生普通存款收益。"
    
    last_date_str = bank_info.get('last_interest_date', '1970-01-01')
    if last_date_str == today_str:
        return "" # 今天已经计算过利息了

    # 检查并应用胜利BUFF
    current_interest_rate = BANK_INTEREST_RATE
    interest_buff_msg = ""
    buff_expiry_time = bot_state.get("bank_interest_buff_until", 0)
    if time.time() < buff_expiry_time:
        current_interest_rate *= 2
        interest_buff_msg = "\n\n（在“胜利的果实”加持下，本次利息计算享受翻倍效果！）"

    try:
    # 如果用户是第一次使用银行，不计算历史利息，仅更新日期
        if last_date_str == '1970-01-01':
                bank_info['last_interest_date'] = today_str
                update_user_assets_hybrid(user_id, {'bank_savings': bank_info})
                return "" # 直接返回，不进行后续计算

        last_date = datetime.datetime.strptime(last_date_str, "%Y-%m-%d").date()
        days_passed = (datetime.date.today() - last_date).days
        
        # 只有在有天数经过且有存款时才计算利息
        if days_passed > 0 and bank_info['balance'] > 0:
            original_balance = bank_info['balance'] # 记录原始余额，用于计算总利息
            total_interest_earned = 0 # 累计总利息

 # 按天迭代计算复利
            actual_paid_days = 0 # 记录实际成功发放利息的天数
            bankrupt_flag = False 
            available_piggy_bank = bot_state.get("niannian_piggy_bank", 0)
            for _ in range(days_passed):
                # 计算当天的利息，取整
                daily_interest = int(bank_info['balance'] * current_interest_rate)
                
                if daily_interest == 0 and bank_info['balance'] > 0:
                     daily_interest = 1 # 确保至少获得1条小鱼干利息，避免因为取整而没有利息

                if available_piggy_bank >= daily_interest:
                    available_piggy_bank -= daily_interest
                    bank_info['balance'] += daily_interest # 将利息加入余额，实现复利
                    total_interest_earned += daily_interest # 累计总利息
                    actual_paid_days += 1 # 成功发放一天，计数器加1
                else:
                    bankrupt_flag = True # 存钱罐已经被掏空了！
                    break # 立即终止利息结算

            # 不能直接更新到今天！必须根据实际发放的天数，推进最后结算日期
            # 这样如果存钱罐空了导致中断，剩下的天数会被保留，等存钱罐有钱了还能继续发
            advanced_date = last_date + datetime.timedelta(days=actual_paid_days)
            bank_info['last_interest_date'] = str(advanced_date)
            
            if bankrupt_flag:
                interest_buff_msg += "\n\n（呜...年年的小猪存钱罐已经被发空了，发不出更多利息啦！你这几天就当接济一下可怜的猫猫吧，快多存点钱进来！）"
            
            # 只有当实际产生了利息时才更新数据库并发送消息
            if total_interest_earned > 0:
                update_user_and_vault(
                    user_id, {'bank_savings': bank_info},
                    -total_interest_earned, "银行利息发放",
                )
                print(f"[银行系统] 用户 {user_id} 在 {days_passed} 天内获得了 {total_interest_earned} 利息。")
                
                return random.choice(BANK_TEXT_VARIANTS["interest_generated"]).format(
                    bank_name=BANK_NAME, interest_amount=total_interest_earned
                ) + interest_buff_msg 
            elif bankrupt_flag:
                # 金库余额不足时仍返回提示，避免无响应。
                # 注：此时并未更新数据库日期，所以玩家并没有损失，等存钱罐有钱了还能把昨天的利息补上
                return "✨ 年年银行异常通知 ✨" + interest_buff_msg

# 余额为空时也推进结息日期，避免后续存款补算空余额期间的利息。
            elif days_passed > 0 and bank_info['balance'] <= 0:
                bank_info['last_interest_date'] = today_str
                update_user_assets_hybrid(user_id, {'bank_savings': bank_info})

    except (ValueError, TypeError):
         # 如果日期格式错误或数据有问题，则直接更新日期到今天以防无限循环
        bank_info['last_interest_date'] = today_str
        update_user_assets_hybrid(user_id, {'bank_savings': bank_info})

    return ""



@bank_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg(), command: tuple = Command()):
    user_id = str(event.user_id)
    cmd = command[0]

   # 这个检查只对实际的资金转移操作（存款、取款）生效，不影响只查询的“/银行”指令。
    if cmd in ["存款", "取款"]:
        user_for_limit_check = get_or_create_user(user_id)
        today_str = str(datetime.date.today())

        last_transaction_date = user_for_limit_check.get('last_bank_transaction_date', '1970-01-01')
        daily_transactions = user_for_limit_check.get('daily_bank_transactions', 0)

        if last_transaction_date != today_str:
            daily_transactions = 0
        
        if daily_transactions >= 8:
            # 如果达到上限，发送提示消息并直接结束指令，不执行后续逻辑
            await matcher.finish(
                "“呜哇！你今天跑银行跑得太勤快啦！”\n"
                "（年年伸出小爪子拦住了你）\n"
                "“为了银行系统的稳定，也为了防止某些人刷奖励，每个两脚兽每天最多只能存取款8次哦！明天再来吧！”"
            )
            return

    if bot_state.get("vault_defense_active", False):            
        # 金库保卫战期间禁止存款和取款。
        if cmd in ["存款", "取款"]:
            
            block_message = (
                "🚨警报！【虚空掠夺者】的封印力量正笼罩着银行！🚨\n"
                "（年年用尽全力维持着一个摇摇欲坠的防护罩，对你焦急地喊道：）\n"
                "“不行！现在银行的大门被彻底封锁了，任何人都没办法存取小鱼干！我们必须先击退敌人！”"
            )
            await matcher.finish(block_message)
            return 

    # 主动违约检查
    if await check_and_process_default(user_id, bot):
        await matcher.finish("（你的欠款已逾期，年年银行已自动为你处理了债务...）")
        return

    user = get_or_create_user(user_id) # 提前获取用户信息

    # 银行冻结状态检查
    frozen_until = user.get('bank_frozen_until', 0.0)
    if time.time() < frozen_until:
        remaining_seconds = frozen_until - time.time()
        hours, remainder = divmod(remaining_seconds, 3600)
        minutes, _ = divmod(remainder, 60)
        remaining_time_str = f"{int(hours)}小时{int(minutes)}分钟" if hours > 0 else f"{int(minutes)}分钟"
        
        freeze_announcement = (
            f"“哼！别想靠近这里！”\n"
            f"（年年张开双臂，像一只护食的小猫，挡在了银行门口）\n"
            f"“你的账户因为行为不端，已经被我贴上封条啦！还剩下【{remaining_time_str}】才能解封，好好反省去吧！”"
        )
        await matcher.finish(freeze_announcement)
        return

    cmd = command[0]
    arg_text = args.extract_plain_text().strip()

    # 1. 自动结算利息
    interest_msg = await _calculate_and_apply_interest(user_id)

    # 步骤1：重新获取用户信息，确保数据是最新（可能已被利息结算更新）
    user = get_or_create_user(user_id)
    
    # 步骤2：初始化一个用于存放结算消息的列表，因为旧数据中可能同时有多笔存款到期。
    bond_settlement_msgs = []
    bond_settlement = settle_matured_bond_deposits(
        user_id, current_time=time.time()
    )
    matured_deposits = bond_settlement["matured"]

    # 步骤3：如果存在已到期的存款，则进行结算。
    if matured_deposits:
        for deposit in matured_deposits:
            # 计算本金+利息
            principal = deposit['principal']
            interest = deposit['interest']
            refund_amount = deposit['refund_amount']

            # 构建充满情感的结算消息
            settlement_text = (
                f"“太好了！我们的约定到期啦！”\n"
                f"（年年看到你，眼睛一亮，开心地从她床下最宝贵的盒子里，取出了一个写着你名字的猫爪储蓄罐。）\n"
                f"“你看你看，我一直好好地保管着它呢！这是你当初存下的【{principal}】条小鱼干，加上我们约定好的【{interest}】条奖励，一共是【{refund_amount}】条！现在都物归原主啦！”"
            )
            bond_settlement_msgs.append(settlement_text)

        # 授予“信守承诺之人”成就
        await grant_achievement(bot, event, user_id, "信守承诺之人")

    
    prepend_message = ""
    
    # 1. 准备并组合所有与资金入账相关的事件通知（利息、羁绊存款结算）
    combined_income_msgs = []
    if interest_msg:
        # interest_msg 是由 _calculate_and_apply_interest 函数返回的、已格式化的字符串
        combined_income_msgs.append(interest_msg)
        
    if bond_settlement_msgs:
        # bond_settlement_msgs 是一个包含多条结算文本的列表
        detailed_bond_msgs = []
        for msg in bond_settlement_msgs:
            # 为每一条结算消息，都附加上下一句明确的说明，告知用户资金去向
            detailed_bond_msgs.append(
                f"{msg}\n"
                f"（这笔包含本金和奖励的小鱼干，已自动转入您的主银行账户。）"
            )
        # 将处理过的、更详细的消息列表合并到总通知列表中
        combined_income_msgs.extend(detailed_bond_msgs)
        
    # 2. 如果确实有任何结算事件发生，则构建一个带标准格式的、美观的通知模块
    if combined_income_msgs:
        prepend_message += "✨ 年年银行自动结算通知 ✨\n--------------------\n"
        prepend_message += "\n\n".join(combined_income_msgs)
        prepend_message += "\n--------------------\n（以上是本次操作前，系统为您自动结算的款项）\n\n"


    # 重新获取用户信息，因为利息可能已经改变了数据
    user = get_or_create_user(user_id)
    fish_count = user['fish_count']
    bank_balance = user['bank_savings']['balance']

    if cmd == "银行" and not arg_text:
        # 构造银行主界面信息
        response = f"欢迎光临{BANK_NAME}！\n--------------------\n"
        response += f"👛 口袋余额: {fish_count} 条小鱼干\n"
        response += f"🏦 银行存款: {bank_balance} 条小鱼干\n"
        response += "--------------------\n"
        response += "▶ 使用「/存款 [数额]」来存钱\n"
        response += "▶ 使用「/取款 [数额]」来取钱\n"

        if user.get('favorability', 0) >= 200 or user.get('bond_deposits'):
            response += "▶ 使用「/查看约定」来管理我们的秘密约定"

 # 智能引导提示（增加20%概率限制，避免每次复读）
        if random.random() < 0.20:
            if bank_balance > 2000:
                response += "\n\n（银行里这么多钱，不去「/商店」或「/扭蛋」消费一下吗？人生得意须尽欢嘛！）"
            elif fish_count > 500:
                response += "\n\n（你身上带的小鱼干有点多哦，快「/存款 全部」来存进银行吧，很安全的！）"
            else:
                response += "\n\n（每天的利息都能积少成多，成为一笔可观的收入哦！）"

# 小金库空虚时年年的真实反应（增加10%概率限制，作为偶尔触发的彩蛋）
        if random.random() < 0.10:
            current_piggy = bot_state.get("niannian_piggy_bank", 0)
            if current_piggy <= 0:
                # 此时年年是“气急败坏”而非“手头紧”
                response += "\n\n（年年气鼓鼓地跺了跺脚：“这简直是奇耻大辱！存钱罐里居然空空如也！快用「/年年小金库」看看是谁把我的积蓄花光了！”）"
            elif current_piggy < 10000:
                # 当钱少时，显示“拮据”
                response += "\n\n（年年小心翼翼地摇了摇存钱罐，只有几声脆响：“呜...存钱罐快见底了，再不努力的话就要吃土了，输入「/年年小金库」看看我现在有多拮据吧...”）"
            else:
                response += "\n\n（年年骄傲地拍了拍身后的存钱罐：“哼哼，本猫娘可是很有钱的！不信你可以输入「/年年小金库」查查我的私房钱！”）"
        
        final_response = prepend_message + response
        await matcher.finish(final_response)
        return


    # 2. 处理存款逻辑
    if cmd == "存款":
        if not arg_text:
            await matcher.finish("想存多少？请使用 `/存款 [数量]` 或 `/存款 全部` 哦。")
            return
        
        if arg_text.lower() == '全部':
            amount_to_deposit = fish_count
        else:
            try:
                amount_to_deposit = int(arg_text)
                if amount_to_deposit <= 0:
                    raise ValueError
            except ValueError:
                await matcher.finish(random.choice(BANK_TEXT_VARIANTS["invalid_amount"]))
                return

        if amount_to_deposit > fish_count:
            await matcher.finish(random.choice(BANK_TEXT_VARIANTS["insufficient_pocket_funds"]).format(amount=amount_to_deposit))
            return
        
        # 执行存款

        user['fish_count'] -= amount_to_deposit
        user['bank_savings']['balance'] += amount_to_deposit
        update_user_assets_hybrid(user_id, {
            'fish_count': user['fish_count'],
            'bank_savings': user['bank_savings'],
            'daily_bank_transactions': daily_transactions + 1,
            'last_bank_transaction_date': today_str,
        })

        await grant_achievement(bot, event, user_id, "第一次的储蓄")        

        deposit_msg = random.choice(BANK_TEXT_VARIANTS["deposit_success"]).format(amount=amount_to_deposit, bank_name=BANK_NAME)
        final_response = prepend_message + deposit_msg
        await matcher.finish(final_response)

    # 3. 处理取款逻辑
    elif cmd == "取款":
        if not arg_text:
            await matcher.finish("想取多少？请使用 `/取款 [数量]` 或 `/取款 全部` 哦。")
            return

        # 步骤 ①: 统一解析取款金额
        try:
            # 重新获取一次最新的银行余额用于“全部”取款
            current_bank_balance = user['bank_savings']['balance']
            if arg_text.lower() == '全部':
                amount_to_withdraw = current_bank_balance
            else:
                amount_to_withdraw = int(arg_text)
                if amount_to_withdraw <= 0:
                    raise ValueError
        except ValueError:
            await matcher.finish(random.choice(BANK_TEXT_VARIANTS["invalid_amount"]))
            return

        current_bank_balance = user['bank_savings']['balance']
        if amount_to_withdraw == 0 and current_bank_balance == 0:
            await matcher.finish("你的银行里空空如也，没什么可以取的啦。")
            return
        # 检查的应该是要取出的钱是否大于当前银行的钱
        if amount_to_withdraw > current_bank_balance:
            await matcher.finish(random.choice(BANK_TEXT_VARIANTS["insufficient_bank_funds"]).format(amount=amount_to_withdraw, balance=current_bank_balance))
            return

        event_msg = ""
        event_kind = None
        event_amount = 0
        event_achievement = None
        scenario = None
        selected_adored_scenario = None

        today_str = str(datetime.date.today())
        last_event_date = user.get('last_bank_event_date', '1970-01-01')

        if last_event_date != today_str and random.random() < WITHDRAW_EVENT_PROBABILITY and user['bank_savings']['balance'] > 0:
            favor = user.get('favorability', 0)
            if favor <= -201:
                event_tier_data = RANDOM_WITHDRAWAL_EVENTS['abyssal_enemy']
            elif favor < 0:
                event_tier_data = RANDOM_WITHDRAWAL_EVENTS['hostile']
            elif 0 <= favor < 50:
                event_tier_data = RANDOM_WITHDRAWAL_EVENTS['neutral']
            elif 50 <= favor < 150:
                event_tier_data = RANDOM_WITHDRAWAL_EVENTS['liked']
            else: # 好感度至少为 150。
                event_tier_data = RANDOM_WITHDRAWAL_EVENTS['adored']
            scenario = random.choice(event_tier_data['scenarios'])

            if event_tier_data is RANDOM_WITHDRAWAL_EVENTS['adored']:
                current_bank_balance = user['bank_savings']['balance']
                bonus_rate = random.uniform(0.005, 0.02)
                bonus = int(current_bank_balance * bonus_rate)
                event_kind = "bonus"
                event_amount = max(bonus, 20)
                event_achievement = "被偏爱的证明"
                adored_scenarios = [
                    {"reason": "呜哇！看到你，年年就觉得心情好好呀...", "dialogue": "偷偷告诉你，你的小鱼干在我的金库里好像也变得更开心了，还自己生了几个宝宝呢！这些就送给你啦！"},
                    {"reason": "哼哼，本猫娘刚刚夜观天象，发现你最近运势不错！", "dialogue": "就让这笔来自时空洪流的馈赠，作为你我友谊的见证吧！这是命运的决定，也是我的决定哦！"},
                    {"reason": "我...我把你的小鱼干和我最珍贵的宝藏放在了一起...", "dialogue": "结果它们好像沾染上了一点宝物的气息，也变得闪闪发光了！这些多出来的就当是利息的利息好啦！"},
                    {"reason": "（年年红着脸，把一小袋沉甸甸的鱼干塞到你手里）", "dialogue": "这、这是我偷偷攒下来的...才不是特意给你的呢！只是...只是放在我这里占地方而已！快拿走快拿走！"},
                    {"reason": "（年年突然很紧张地看了看四周，然后飞快地把一袋小鱼干塞进你口袋）", "dialogue": "嘘！这些你先拿着应急...万一，我是说万一以后我突然不见了，你也要用它们好好生活下去...别问为什么，这是我们之间的约定！"}
                ]
                selected_adored_scenario = random.choice(adored_scenarios)
            else:
                if 'min_loss_rate' in event_tier_data:
                    loss_rate = random.uniform(event_tier_data['min_loss_rate'], event_tier_data['max_loss_rate'])
                    loss_amount = int(amount_to_withdraw * loss_rate)
                else:
                    loss_amount = int(amount_to_withdraw * event_tier_data['loss_rate'])
                    loss_amount = max(event_tier_data['min_loss'], loss_amount)
                    loss_amount = min(event_tier_data['max_loss'], loss_amount)
                loss_amount = min(loss_amount, user['bank_savings']['balance'])
                event_kind = "loss"
                event_amount = loss_amount
                event_achievement = "意外的惊喜？"

        try:
            settlement = settle_bank_withdrawal(
                user_id,
                amount_to_withdraw,
                today_str,
                daily_limit=8,
                event_kind=event_kind,
                event_amount=event_amount,
            )
        except ValueError:
            await matcher.finish("银行余额、今日次数或事件状态刚刚发生了变化，本次没有结算，请重新确认后再试。")
            return

        actual_event_amount = settlement['actual_event_amount']
        actual_withdraw_amount = settlement['actual_withdraw_amount']
        if event_kind == "bonus":
            if actual_event_amount > 0:
                event_msg = (
                    f"🎉 惊喜事件 🎉\n"
                    f"{selected_adored_scenario['reason']}\n"
                    f"“{selected_adored_scenario['dialogue']}”\n"
                    f"--------------------\n"
                    f"结果：年年偷偷给你塞了【{actual_event_amount}】条小鱼干作为奖励！"
                )
            else:
                event_msg = (
                    f"🎉 惊喜事件 (未遂) 🎉\n"
                    f"“呜...”\n"
                    f"（年年本来红着脸想偷偷给你塞一点小鱼干作为奖励...但当她把手伸进自己的小猪存钱罐时，表情瞬间僵住了。）\n"
                    f"“对、对不起...我的存钱罐里一条小鱼干都没有了...下次，下次一定补给你！”\n"
                    f"--------------------\n"
                    f"结果：你见证了年年的窘迫时刻，实际并未获得小鱼干。"
                )
        elif event_kind == "loss":
            event_msg = (
                f"‼️ 突发事件 ‼️\n"
                f"{scenario['reason']}\n"
                f"“{scenario['dialogue']}”\n"
                f"--------------------\n"
                f"结果：你的银行存款减少了【{actual_event_amount}】条小鱼干！"
            )
        if event_achievement:
            try:
                await grant_achievement(bot, event, user_id, event_achievement)
            except Exception as error:
                print(f"[银行事件成就补发警告] {event_achievement}: {error}")
        # 如果最终实际取款额为0，则发送特殊消息
        if actual_withdraw_amount == 0:
            withdraw_msg = "结果...你一分钱都没能拿出来。可能是因为突发事件花光了你的存款，也可能是你本来就没想取钱吧？"
        else:
            withdraw_msg = random.choice(BANK_TEXT_VARIANTS["withdraw_success"]).format(amount=actual_withdraw_amount)


        # 组合最终消息
        if event_msg:
            final_msg = event_msg + "\n\n" + withdraw_msg
        else:
            final_msg = withdraw_msg

        final_response = prepend_message + final_msg
        await matcher.finish(final_response)


@vault_view_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    """
    合并转发查看当前银行金库的总资产或保卫战的详细战况。
    """
    if bot_state.get("vault_defense_active", False) and time.time() > bot_state.get("vault_end_time", float('inf')):
        print("[金库保卫战|指令检查] 用户查询时发现过期事件，立即结算。")
        success = bot_state.get("vault_current_defense", 0) >= bot_state.get("vault_target_defense", 0)
        await _end_vault_defense_event(success=success)

    if bot_state.get("vault_defense_active", False):
        # 当保卫战激活时，使用合并转发来发送战报
        
        # 1. 准备所有需要发送的内容
        enemy = bot_state.get("vault_enemy", {})
        current_defense = bot_state.get("vault_current_defense", 0)
        target_defense = bot_state.get("vault_target_defense", 0)
        time_left = max(0, int((bot_state.get("vault_end_time", 0) - time.time()) / 60))
        soldiers = bot_state.get("vault_cat_soldiers", 0)
        max_soldiers = bot_state.get("vault_max_cat_soldiers", 1)
        active_buffs = bot_state.get("vault_active_buffs", {})
        timeline = bot_state.get("vault_event_timeline", [])
        
        # 2. 构建每一条独立的转发消息
        # 节点1: 战况总览
        overview_text = (
            f"🚨 金库保卫战 - 战况速报 🚨\n"
            f"“大家快来帮忙呀！年年快顶不住了！”\n"
            f"--------------------\n"
            f"👾 目标敌人: {enemy.get('name', '未知威胁')}\n"
            f"🛡️ 防御进度: {current_defense} / {target_defense}\n"
            f"🐈 猫猫部队: {soldiers} / {max_soldiers} 名 (兵力影响支援效率！)\n"
            f"⏳ 剩余时间: {time_left} 分钟"
        )

        # 节点2: 战场效果 (如果有)
        effects_text = ""
        if active_buffs:
            effects_text += "⚡ 战场效果 ⚡\n"
            for buff in active_buffs.values():
                buff_type = buff.get("type")
                if buff_type == "buff_contribution":
                    effects_text += f"  - 支援效率提升中！\n"
                elif buff_type == "debuff_contribution":
                    effects_text += f"  - 支援效率降低中！\n"
                elif buff_type == "disable_donations":
                    effects_text += f"  - 物资捐赠被禁用中！\n"

        # 节点3: 战斗日志
        log_text = "📜 战斗日志 (最近15条) 📜\n"
        # 只显示最新的15条日志
        for entry in timeline[-15:]:
            log_text += f" - {entry}\n"

        # 节点4: 行动指引
        guide_text = (
             "▶ 使用「/保卫金库 [数额]」来贡献你的力量！\n"
             "▶ 使用「/捐赠物资 生命药水 [数量]」补充兵力！"
        )

        # 3. 将所有内容封装成自定义节点
        forward_nodes = []
        node_sender_name = "年年战地记者" # 给播报员一个身份
        
        # 封装节点函数，避免代码重复
        def create_node(content: str):
            return MessageSegment.node_custom(user_id=bot.self_id, nickname=node_sender_name, content=Message(content))

        forward_nodes.append(create_node(overview_text))
        if effects_text: # 只有存在战场效果时才添加此节点
            forward_nodes.append(create_node(effects_text))
        forward_nodes.append(create_node(log_text))
        forward_nodes.append(create_node(guide_text))

        # 4. 发送合并转发消息
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
        await matcher.finish() # 手动发送后，结束当前事件处理

    else:
        # 如果没有事件，逻辑保持不变
        from common.data_manager import get_total_bank_savings_for_group
        main_group_id = GROUPS_FOR_BROADCAST[0]
        total_savings = get_total_bank_savings_for_group(main_group_id)
        response = (
            f"喵~ 年年的大金库现在很安全！\n"
            f"（你好奇地透过金库的猫眼向里望去，里面堆满了闪闪发光的小鱼干，让你眼花缭乱。）\n"
            f"“哼哼，这都是我为大家保管的宝藏哦！”\n"
            f"--------------------\n"
            f"🏦 当前金库总资产: {total_savings} 条小鱼干\n"
            f"--------------------\n"
            f"（金库里的钱越多，年年就越安心，但似乎也会吸引一些不怀好意的目光...）"
        )
    await matcher.finish(response)
# ---
# ---
# 管理员经济审查
# ---
from nonebot.permission import SUPERUSER
import re
import asyncio # 导入 asyncio

# 保卫战处理锁
# 它用来存放正在被处理的用户的QQ号，防止指令重入
PROCESSING_LOCK = set()

confiscate_matcher = on_command("制裁", aliases={"抄没", "经济审查"}, priority=2, block=True, permission=SUPERUSER)

@confiscate_matcher.handle()
async def _(bot: Bot, event: PrivateMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    # ...（此处的代码将使用新的防抖逻辑）
    params = args.extract_plain_text().strip().split()
    if len(params) < 3:
        await matcher.finish("指令格式不对哦！\n请在与我私聊时使用：\n/制裁 [目标群号] [目标QQ号] [数额或'全部']")
        return
        
    target_group_id, user_id_to_punish, amount_str = params[0], params[1], params[2]

    if not (target_group_id.isdigit() and user_id_to_punish.isdigit()):
        await matcher.finish("群号和QQ号都必须是数字哦！请检查后重试。")
        return
    
    # 上锁，防止指令重影
    if user_id_to_punish in PROCESSING_LOCK:
        await matcher.finish("（年年悄悄告诉你：对该用户的操作正在处理中，请稍等...）")
        return
    PROCESSING_LOCK.add(user_id_to_punish)
    
    try:
        # 正常执行所有逻辑
        target_user = get_or_create_user(user_id_to_punish)
        pocket_money = target_user.get('fish_count', 0)
        bank_savings_data = target_user.get('bank_savings', {})
        bank_balance = bank_savings_data.get('balance', 0)
        total_assets = pocket_money + bank_balance

        if total_assets <= 0:
            await matcher.finish(f"（年年悄悄告诉你：目标用户({user_id_to_punish})已经身无分文，没法制裁啦！）")
            return # 直接返回，下面的 finally 会解锁

        if amount_str.lower() == '全部':
            amount_to_confiscate = total_assets
        elif amount_str.isdigit():
            amount_to_confiscate = int(amount_str)
        else:
            await matcher.finish("数额必须是【数字】或【全部】哦！请检查后重试。")
            return

        actual_confiscated_amount = min(amount_to_confiscate, total_assets)
        confiscated_from_pocket = min(actual_confiscated_amount, pocket_money)
        remaining_to_confiscate = actual_confiscated_amount - confiscated_from_pocket
        confiscated_from_bank = min(remaining_to_confiscate, bank_balance)

        # 1. 计算新的银行余额
        new_bank_balance = bank_balance - confiscated_from_bank
        # 2. 更新整个银行数据对象
        bank_savings_data['balance'] = new_bank_balance
        
        # 3. 执行更新
        update_user_assets_hybrid(user_id_to_punish, {
            'fish_count': pocket_money - confiscated_from_pocket,
            'bank_savings': bank_savings_data # 更新整个 bank_savings 对象
        })

        confiscate_announcements = [
        (
            "‼️ 年年经济审查系统启动！ ‼️\n"
            "嘀嘀嘀...检测到用户 {user_at} 的小鱼干账户存在异常波动！\n\n"
            "“哼！别以为你做的事情年年都不知道！”\n"
            "（年年叉着腰，气鼓鼓地从一个写着“时空管理局”的箱子里翻出了一本厚厚的规则书）\n"
            "“根据《猫猫世界经济秩序基本法》第3条第2款——‘禁止利用时空裂隙（BUG）获取不正当收益’，我宣布，现在要对你进行正义的制裁！”"
        ),
        (
            "🚨 金融风暴预警！年年风纪委员会出动！ 🚨\n"
            "经调查，用户 {user_at} 的资产来源存在巨大疑点...\n\n"
            "（年年戴上了一个单片眼镜，拿出小本本，用羽毛笔在上面画着什么）\n"
            "“让本侦探看看...啊哈！抓到你了！你这些来路不明的小鱼干，休想逃过年年的法眼！全部没收，充归国库（我的小金库）！”"
        ),
        (
            "✨ 神罚时刻！ ✨\n"
            "（年年身边泛起金色的光芒，背后浮现出巨大的猫咪虚影）\n\n"
            "“汝，行于灰色地带，攫取不义之财...神罚已至！”\n"
            "“本猫娘代行神之旨意，对 {user_at} 进行财富净化！所有的虚妄都将归于虚无！”"
        )
        ]
    
        result_details = (
            f"\n\n--------------------\n"
            f"【制裁结果】\n"
            f"没收口袋小鱼干: {confiscated_from_pocket} 条\n"
            f"查封银行小鱼干: {confiscated_from_bank} 条\n"
            f"总计追缴: {actual_confiscated_amount} 条\n"
            f"--------------------\n\n"
            f"“哼，别想把小鱼干藏在银行里就没事了！年年可是都看在眼里的！以后要堂堂正正地赚钱哦，年年相信你还是个好孩子！一起为了美好的家园努力吧！”"
        )
        announcement_to_group = random.choice(confiscate_announcements).format(user_at=MessageSegment.at(user_id_to_punish)) + result_details

        # 发送
        try:
            await bot.send_group_msg(group_id=int(target_group_id), message=announcement_to_group)
            await matcher.finish(f"收到指令！年年已经前往群（{target_group_id}）对用户（{user_id_to_punish}）执行了制裁！")
        except Exception as e:
            await matcher.finish(f"向群（{target_group_id}）发送制裁通告失败了！呜...\n错误信息：{e}\n（是不是年年不在那个群里呀？）")

    finally:
        # 无论成功还是失败，最终都要解锁
        if user_id_to_punish in PROCESSING_LOCK:
            PROCESSING_LOCK.remove(user_id_to_punish)

def parse_duration(duration_str: str) -> int:
    match = re.match(r"(\d+)([mhd])", duration_str.lower())
    if not match:
        return 0
    
    value, unit = match.groups()
    value = int(value)
    
    if unit == 'm':
        return value * 60
    elif unit == 'h':
        return value * 3600
    elif unit == 'd':
        return value * 86400
    return 0

freeze_texts = [
    "紧急通告！经年年银行董事会（成员只有我一个！）一致决定，用户{user_at}因严重扰乱金融秩序，其银行账户已被【查封】！在接下来的{duration_str}内，所有存取款业务均不予办理！哼，好好反省去吧！",
    "（年年拿出一卷画着猫爪印的封条，啪的一声贴在了空气中）“好啦！{user_at}，你的银行账户已经被我贴上封条了！{duration_str}之内别想再碰你的小金库！这叫…嗯…金融管制！”", 
    "“鉴于{user_at}的投机行为对小鱼干市场造成了恶劣影响，年年决定暂时冻结其银行账户，为期{duration_str}！期间所有资产不得转移！希望你能认识到自己的错误！”"
] 

# (冻结银行指令的代码也需要加上这把锁，逻辑是完全一样的)
freeze_matcher = on_command("冻结银行", aliases={"查封银行"}, priority=2, block=True, permission=SUPERUSER)

@freeze_matcher.handle()
async def _(bot: Bot, event: PrivateMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    # ... (参数解析部分和原来一样) ...
    params = args.extract_plain_text().strip().split()
    if len(params) < 3:
        await matcher.finish("指令格式不对哦！\n请在与我私聊时使用：\n/冻结银行 [目标群号] [目标QQ号] [时间]\n（时间单位: m=分钟, h=小时, d=天）")
        return

    target_group_id, user_id_to_freeze, duration_str = params[0], params[1], params[2]

    if not (target_group_id.isdigit() and user_id_to_freeze.isdigit()):
        await matcher.finish("群号和QQ号都必须是数字哦！")
        return

    # 上锁，防止指令重影
    if user_id_to_freeze in PROCESSING_LOCK:
        await matcher.finish("（年年悄悄告诉你：对该用户的操作正在处理中，请稍等...）")
        return
    PROCESSING_LOCK.add(user_id_to_freeze)

    try:
        duration_seconds = parse_duration(duration_str)
        if duration_seconds <= 0:
            await matcher.finish("时间格式不正确！请使用如 30m, 2h, 1d 这样的格式。")
            return

        unfreeze_timestamp = time.time() + duration_seconds
        update_user_assets_hybrid(user_id_to_freeze, {'bank_frozen_until': unfreeze_timestamp})
        
        # ... (构建通告和发送的逻辑和原来一样) ...
        hours, rem = divmod(duration_seconds, 3600)
        minutes, _ = divmod(rem, 60)
        days, hours = divmod(hours, 24)
    
        duration_text_parts = []
        if days > 0: duration_text_parts.append(f"{int(days)}天")
        if hours > 0: duration_text_parts.append(f"{int(hours)}小时")
        if minutes > 0: duration_text_parts.append(f"{int(minutes)}分钟")
        readable_duration = "".join(duration_text_parts) if duration_text_parts else f"{duration_seconds}秒"

        announcement_to_group = random.choice(freeze_texts).format(
            user_at=MessageSegment.at(user_id_to_freeze),
            duration_str=readable_duration
        )
    
        await bot.send_group_msg(group_id=int(target_group_id), message=announcement_to_group)
        await matcher.finish(f"收到指令！年年已经前往群（{target_group_id}）查封了用户（{user_id_to_freeze}）的银行账户！")

    except Exception as e:
        await matcher.finish(f"向群（{target_group_id}）发送查封通告失败了！呜...\n错误信息：{e}")
        
    finally:
        # 无论成功还是失败，最终都要解锁
        if user_id_to_freeze in PROCESSING_LOCK:
            PROCESSING_LOCK.remove(user_id_to_freeze)


# ---
# 【诊断工具】检查用户数据 - 管理员专用
# ---

# 步骤1：先创建 matcher 对象
debug_matcher = on_command("检查数据", aliases={"debugcheck"}, priority=1, permission=SUPERUSER)

# 步骤2：再用 .handle() 装饰函数
@debug_matcher.handle()
async def _(args: Message = CommandArg()): 
    user_id_to_check = args.extract_plain_text().strip()
    if not user_id_to_check.isdigit():
        
        await debug_matcher.finish("请输入要检查的QQ号。")
        return

    user_data = get_or_create_user(user_id_to_check)
    
    formatted_data = json.dumps(user_data, indent=4, ensure_ascii=False)
    
    pocket_money = user_data.get('fish_count', 0)
    bank_savings = user_data.get('bank_savings', {}).get('balance', 0)

    report = (
        f"对用户【{user_id_to_check}】的数据诊断报告：\n"
        f"--------------------\n"
        f"机器人眼中的数据：\n"
        f"口袋小鱼干 (fish_count): {pocket_money}\n"
        f"银行存款 (bank_savings.balance): {bank_savings}\n"
        f"--------------------\n"
        f"完整的用户数据结构如下：\n"
        f"{formatted_data}"
    )
    
    
    await debug_matcher.finish(report)

# ---
# ---
# 金库保卫战系统
# ---

# 敌人配置
# 每个敌人可以有不同的防御目标比例、持续时间、以及特殊机制
VAULT_ENEMIES = {
    "虚空掠夺者": {
        "name": "虚空掠夺者",
        "description": "来自暗影位面的【虚空掠夺者】正在侵蚀我的时空金库！",
        "defense_target_rate": 0.05, # 防御目标为金库总额的5%
        "duration_minutes": 60,
        "special_mechanics": None
    },
    "时之蛀虫": {
        "name": "时之蛀虫",
        "description": "一只诡异的【时之蛀虫】正在啃食金库的时间壁垒，我们必须在它造成不可逆的损伤前将其驱逐！",
        "defense_target_rate": 0.04, # 目标稍低
        "duration_minutes": 30,      # 时间减半，战斗更紧迫
        "special_mechanics": "race_against_time"
    },
    "千面幻影": {
        "name": "千面幻影",
        "description": "金库被一片变幻莫测的迷雾笼罩...是【千面幻影】！它的力量会随着时间波动，我们必须保持警惕！",
        "defense_target_rate": 0.05, # 初始目标较低
        "duration_minutes": 60,
        "special_mechanics": "fluctuating_target" # 防御目标会波动
    },
    "终焉堡垒": {
        "name": "终焉堡垒",
        "description": "一座如同山脉般的移动要塞【终焉堡垒】正缓缓逼近！它的目标只有一个——将我们的金库夷为平地！",
        "defense_target_rate": 0.12, # 防御目标为金库总额的12%
        "duration_minutes": 120,     # 持续2小时
        "special_mechanics": "heavy_armor" # 随机事件效果减半。
    },
    "深渊低语者": {
        "name": "深渊低语者",
        "description": "（年年的猫耳突然害怕地垂了下来，身体微微颤抖。）\n“是...是‘它’...我曾经在一个古老的日记里看见过，一个来自无法观测的维度，只会散播绝望与疯狂的‘声音’...【深渊低语者】来了！它会腐化我们的意志，让我们的支援都化为泡影！”",
        "defense_target_rate": 0.08, # 目标看似不高
        "duration_minutes": 75,
        "special_mechanics": "corrupting_will" # 腐化意志
    },
    "遗落的星辰之子": {
        "name": "遗落的星辰之子",
        "description": "（年年仰望着天空，眼中竟流露出一丝悲伤。）\n“...它没有恶意，只是...只是太孤独了。这个迷路的孩子【遗落的星辰之子】，它的每一次呼吸都会引发时空潮汐，撕裂我们的防御...我们不能伤害它，只能用更温柔、更庞大的力量去安抚它，让它平静下来。”",
        "defense_target_rate": 0.15, # 需要极高的防御力量来安抚
        "duration_minutes": 90,
        "special_mechanics": "celestial_tides" # 星辰潮汐
    },
}

# 随机事件库
VAULT_RANDOM_EVENTS = {
    "positive": [
        {
            "text": "✨【好消息】“太好了！” 年年雇佣的猫猫卫兵中突然有名猛将觉醒了血脉，它怒吼一声，以一当十！防御目标降低了！",
            "effect": "reduce_target",
            "value": 0.10 # 防御目标降低10%
        },
        {
            "text": "✨【好消息】“看那边！” 一支时空管理局的巡逻队恰好经过，他们对金库的防护罩进行了紧急加固！当前防御值增加了！",
            "effect": "increase_progress",
            "value": 0.05 # 直接增加相当于总目标5%的防御进度
        },
        {
            "text": "✨【好消息】一位路过的占卜师感念大家的努力，为防御屏障加持了祝福！在接下来的10分钟内，所有支援的防御效率提升20%！",
            "effect": "buff_contribution",
            "duration": 600, # 持续600秒
            "value": 1.2
        },
        {
            "text": "✨【好消息】“喵呜！” 年年在金库深处找到了一个备用能源核心并成功激活！当前防御值大幅增加了！",
            "effect": "increase_progress",
            "value": 0.08 # 直接增加相当于总目标8%的防御进度
        },
        {
            "text": "✨【好消息】一位富有的猫猫贵族听闻金库有难，紧急进行了一笔巨额投资，这笔资金直接转化为防御力量！防御目标降低了！",
            "effect": "reduce_target",
            "value": 0.12 # 防御目标降低12%
        },
        {
            "text": "✨【好消息】战场上空突然出现了一道彩虹！所有参与防守的猫猫卫兵士气大振，在接下来的15分钟内，所有支援效率提升10%！",
            "effect": "buff_contribution",
            "duration": 900,
            "value": 1.1
        },
        {
            "text": "✨【好消息】研究发现敌人的一个致命弱点，我们的攻击将事半功倍！防御目标永久降低了5%！",
            "effect": "reduce_target",
            "value": 0.05
        },
        {
            "text": "✨【奇迹发生】“这是...那个人留下的守护符！” 年年在最绝望的关头，从贴身的口袋里找到了一枚古旧的护身符，它化作一道坚不可摧的光墙，为我们争取到了宝贵的时间！",
            "effect": "increase_progress",
            "value": 0.10 # 直接增加相当于总目标10%的巨额防御进度
        },
        {
            "text": "✨【信念的力量】“只要想着大家，还有最喜欢的小鱼干...我就不会输！” 年年的决心感动了世界本身，所有参与者的信念汇聚成了光！在接下来的5分钟内，所有支援效率提升50%！",
            "effect": "buff_contribution",
            "duration": 300,
            "value": 1.5
        },
        {
            "text": "✨【英雄连携】“沐，掩护我！”“明白，交给我！”\n在最危急的关头，【喵不凡】与【逐光者·沐】发动了完美的连携攻击！沐的光壁挡住了所有攻击，而喵不凡则借此机会对敌方核心造成了重创！",
            "effect": "increase_progress",
            "value": 0.15 # 直接增加相当于总目标15%的巨额进度！
        },
        {
            "text": "✨【阵地优势】“就是现在，启动它！”\n我方工程兵成功修复了一座古代遗留的防御巨弩，一轮齐射过后，敌人的先锋部队被彻底清扫！",
            "effect": "reduce_target",
            "value": 0.10 # 防御目标降低10%
        },
        {
            "text": "✨【王牌时刻】“交给我吧！” 面对坚不可摧的敌方巨型护盾，【喵不凡】发动了他的秘技【月下独酌】！他化作一道无法捕捉的银色幻影，瞬间绕至护盾产生器的后方并将其摧毁！敌人的防御出现巨大缺口！",
            "effect": "increase_target", # increase_target 为负数时表示削减存款
            "value": -0.15 # 敌人的防御总目标，永久降低15%！
        },
        {
            "text": "✨【英雄的牺牲】“为了女王陛下！” 一位名叫‘赤瞳’的猫猫百夫长，在被敌人包围的最后时刻，引爆了自己的能量核心！他的英勇牺牲极大地鼓舞了全军的士气！",
            "effect": "buff_contribution",
            "duration": 600,
            "value": 1.3 # 接下来10分钟，效率提升30%
        },
    ],
    "negative": [
        {
            "text": "‼️【坏消息】“糟糕！” 敌人的一波猛烈攻击突破了外围防线，抢走了一部分已经募集的力量！当前防御值降低了！",
            "effect": "reduce_progress",
            "value": 0.08 # 当前防御值减少8%
        },
        {
            "text": "‼️【坏消息】“可恶...” 敌人的攻势中混杂着腐蚀性的力量，金库的结构受到损伤！要修复它需要更多的能量，防御目标提升了！",
            "effect": "increase_target",
            "value": 0.15 # 防御目标提高15%
        },
        {
            "text": "‼️【坏消息】敌人的首领释放了恐怖的咆哮，猫猫卫兵们的士气受到了严重打击！在接下来的30分钟内，所有支援的防御效率降低10%！",
            "effect": "debuff_contribution",
            "duration": 1800, # 持续300秒
            "value": 0.9
        },
        {
            "text": "‼️【坏消息】敌人的间谍在我们的后方制造了混乱，部分补给被烧毁！当前防御值降低了5%！",
            "effect": "reduce_progress",
            "value": 0.05
        },
        {
            "text": "‼️【坏消息】敌人似乎召唤了援军！战线压力陡增，我们必须守护住更庞大的目标才能获胜！防御目标提升了10%！",
            "effect": "increase_target",
            "value": 0.10
        },
        {
            "text": "‼️【坏消息】战场上突然下起了酸雨，腐蚀着我们的防御屏障！在接下来的8分钟内，所有支援的防御效率降低15%！",
            "effect": "debuff_contribution",
            "duration": 480,
            "value": 0.85
        },
        {
            "text": "‼️【坏消息】金库的一个能量节点过载了！我们的一部分防御力量瞬间蒸发了！当前防御值大幅降低！",
            "effect": "reduce_progress",
            "value": 0.10
        },
        {
            "text": "‼️【绝望时刻】“不...不要过来！” 敌人的恐怖身影突破了防线，直接出现在年年面前！巨大的恐惧笼罩了战场，所有猫猫卫兵的士气瞬间崩溃！",
            "effect": "reduce_progress",
            "value": 0.15 # 当前防御值雪崩式下降15%
        },
        {
            "text": "‼️【猪队友时刻】“哈哈，看我的无敌旋风炸弹！”\n【爆破鬼才·滚滚】的一个“新发明”在投出后失控地弹了回来，正好落在【喵不凡】脚边！虽然喵不凡迅速地将其踢飞，但为了处理这个烂摊子，他的防区还是出现了短暂的漏洞！",
            "effect": "reduce_progress",
            "value": 0.05 # 防御值因此下降5%
        },
        {
            "text": "‼️【地脉污染】“咳咳...地下的能量变得好浑浊...”\n敌人使用了某种邪恶的仪式，污染了战场的地脉！所有防御工事的能量供应都受到了影响，我方防御效率降低！",
            "effect": "debuff_contribution",
            "duration": 420, # 持续7分钟
            "value": 0.9 # 效率降低10%
        },
        {
            "text": "‼️【背叛之影】敌军中出现了一个酷似年年的幻影，它模仿着年年的声音，命令前线部队撤退！部分猫猫卫兵信以为真，导致防线出现巨大缺口！",
            "effect": "increase_target",
            "value": 0.20 # 防御目标灾难性地提高了20%
        },
        {
            "text": "‼️【补给线遇袭】“不好啦！” 我们的后勤补给线遭到了敌方精锐部队的伏击！大批治疗药水和能量水晶被毁，猫猫部队的后续支援被切断了！",
            "effect": "disable_donations", # 暂时禁用捐赠
            "duration": 300 # 5分钟内无法使用/捐赠物资
        },
        {
            "text": "‼️【绝望低语】“呃...” 年年突然捂住了头，脸色变得更加苍白！敌人中强大的灵能者正在直接攻击她的心智，试图让她放弃抵抗！年年的守护力量减弱了！",
            "effect": "reduce_progress",
            "value": 0.12 # 防御值瞬间蒸发12%
        },
    ],
    "neutral": [
        {"text": "💬【战场速报】东侧防线的猫猫士兵正在用小鱼干炮弹进行还击，场面十分壮观！"},
        {"text": "💬【战场速报】一个背着巨大行囊的旅行商人出现在了战场边缘，他似乎在向双方兜售着什么奇怪的药水。"},
        {"text": "💬【战场速报】天空突然下起了小鱼干雨，这奇异的景象让战场上的双方都愣了一下。"},
        {"text": "💬【战场速报】“为了我们的宝藏！” 猫猫卫兵们发出了震天的呐喊，士气高涨！"},
        {"text": "💬【战场速报】年年正在全心全意地祈祷，她的决心感动了世界，金库的防御屏障似乎变得更加坚固了！"},
        {"text": "💬【战场速报】敌人的攻城车正在向金库大门缓慢推进，必须想办法阻止它！"},
        {"text": "💬【战场速报】我方的英雄“喵不凡”在万军从中击伤了敌方将领！"},
        {"text": "💬【战场速报】西侧防线传来警报，敌人似乎想从那里挖地道潜入！"},
        {"text": "💬【战场速报】后勤部队传来消息，新一批的防御物资正在火速运往前线！"},
        {"text": "💬【战场捷报】“看到了吗！那道银色的闪光！” 我方的传奇英雄【喵不凡】如鬼魅般切入敌阵，在万军从中成功击伤了敌方一名高级将领！极大地挫败了敌人的指挥系统！"},
        {"text": "💬【战场速报】西侧防线告急！就在防线即将被突破的瞬间，【喵不凡】的身影及时出现，他以一己之力挡住了如潮水般的敌人，为我们重整防线争取了宝贵的时间！"},
        {"text": "💬【战场速报】“喵不凡大人为我们送来了补给！” 一批关键的防御物资被敌军火力压制，是【喵不凡】如疾风般开辟出一条安全通道，才得以成功送达前线！"},
        {"text": "💬【战场速报】一个巨大的陨石拖着长尾划过战场上空，所有人都被这景象吸引了。"},
        {"text": "💬【战场速报】敌方阵营中似乎发生了内讧，它们的攻势暂时减缓了。"},
        {"text": "💬【战场速报】一只勇敢的信鸽穿过了炮火，为我们带来了远方的支援请求！"},
        {"text": "💬【战场速报】年年打了个哈欠，释放的魔力意外地偏转了敌人的一发炮弹。"},
        {"text": "💬【战场环境】天空突然变得阴沉，下起了倾盆大雨。雨水模糊了所有人的视线，战场上的攻防节奏都因此变得缓慢起来。"},
        {"text": "💬【战场一瞥】年年注意到，【万博士】似乎一直混在战场边缘，他没有出手，只是拿着一个奇怪的仪器在收集着战斗数据，嘴里还念念有词。"},
        {"text": "💬【战场速报】一支由年迈的退休猫猫老兵组成的“夕阳红敢死队”自发加入了战场！他们虽然动作迟缓，但眼神中充满了决意。"},
        {"text": "💬【战场速报】战场上突然起雾了，能见度变得很低。"},
        {"text": "💬【战场速报】看到储户们的踊跃支援，前线的猫猫卫兵们感动得流下了热泪！"},
        {"text": "💬【战场速报】有人看到【喵不凡】正在战场最高处观察着敌人的动向，他那锐利的眼神让所有见到他的士兵都感到无比安心。"},
        {"text": "💬【战场捷报】“听到了吗？是喵不凡大人的剑风！” 敌方一支精锐的飞行部队试图偷袭我方后排，但被【喵不凡】以一己之力全数拦截，化作漫天碎片！"},
        {"text": "💬【战场速报】敌方一名强大的战争巨兽冲入我方阵地，无人能挡！关键时刻，【喵不凡】出现在巨兽头顶，只用一剑，便将其牢牢钉在了地上！"},
        {"text": "💬【战场速报】远方的地平线上，似乎出现了一支不明身份的军队，但他们只是静静地观望着，没有介入的迹象。"},
        {"text": "💬【战场速报】敌人的攻势突然停滞了一下，似乎是它们的指挥官在下达新的指令。战场上出现了短暂而诡异的宁静。"},
        {"text": "💬【战场速报】一只迷路的机械蝴蝶飞过了战场，它翅膀上闪烁的霓虹灯吸引了所有人的注意。"},
        {"text": "💬【战场速报】一只叼着小鱼干的宇宙鲸鱼慢悠悠地从战场上空飞过，它好像完全没注意到下面的激烈战斗。"},
        {"text": "💬【战场速报】年年一边维持着护盾，一边从口袋里掏出一条小鱼干飞快地啃了一口，然后又重新摆出严肃的表情。"},
        {"text": "💬【战场速报】战场的一角，一个时空商人悄悄摆起了地摊，似乎在贩卖着“打赢之后能开出绝版家具的宝箱”。"},
        {
            "text": "💬【战场乱入】“BOOM！需要来点艺术吗？！” 一只背着巨大炸药桶的熊猫人——【爆破鬼才·滚滚】突然出现在战场上，他看起来对漫天的炮火兴奋异常！",
            "effect": "player_choice_bomber_gun", # 滚滚的专属事件ID
            "duration": 300 # 给予玩家5分钟的选择时间
        },
        {
            "text": "💬【战场乱入】“年年别怕，我来帮你！” 一道金色的光芒闪过，一位名为【逐光者·沐】的年轻勇者带着爽朗的笑容出现在战场上！“面对这样的大家伙，怎么能少了我呢！”",
            "effect": "player_choice_light_chaser", # 事件效果 ID
            "duration": 300 # 给予玩家5分钟的选择时间
        },
        {
            "text": "💬【战场乱入】“有趣...真是有趣的能量波动...” 一个穿着白大褂的男人——【万博士】推了推眼镜，饶有兴趣地出现在战场边缘。“或许...我可以‘稍加干预’，让这场实验变得更‘精彩’一些。”",
            "effect": "player_choice_doctor_wan", # 事件效果 ID
            "duration": 300 # 同样给予5分钟选择时间
        },
    ]
}

# 事件配置
VAULT_DEFENSE_CHANCE = 0.01 # 每次检查时，有1%的概率触发保卫战
VAULT_DEFENSE_CHANCE_RANK_ONE = 0.10 # 当主群排名第一时，触发概率提升至10%
VAULT_MIN_ASSETS_TRIGGER = 50000 # 金库总资产超过5万时，才可能触发事件
FAILURE_LOSS_RATE = 0.10 # 失败时，所有人损失10%的银行存款

# 防御指令
vault_defense_matcher = on_command("保卫金库", aliases={"加固金库"}, priority=4, block=True)

@vault_defense_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user_nickname = event.sender.card or event.sender.nickname

    if not bot_state.get("vault_defense_active", False):
        await matcher.finish("现在很安全，年年的金库固若金汤，不需要加固哦！")
        return

    arg_text = args.extract_plain_text().strip()
    if not arg_text.isdigit():
        await matcher.finish("请输入有效的数字来支援年年！")
        return
        
    amount = int(arg_text)
    if amount <= 0:
        await matcher.finish("支援的数额必须是正数呀！")
        return

    user_data = get_or_create_user(user_id)
    pocket_money = user_data.get('fish_count', 0)

    if pocket_money < amount:
        await matcher.finish(f"你的口袋里没有足够的{amount}条小鱼干来支援前线啦！")
        return

    try:
        contribution_result = contribute_vault_defense(user_id, fish_amount=amount)
    except ValueError:
        await matcher.finish("保卫战状态或你的余额刚刚发生了变化，这次支援没有扣款。")
        return
    effective_amount = contribution_result['effective_defense']
    saved_state = contribution_result['state']
    bot_state["vault_current_defense"] = saved_state["vault_current_defense"]
    bot_state["vault_contributors"] = saved_state["vault_contributors"]

    time_str = datetime.datetime.now().strftime("%H:%M")
    # 播报英雄壮举。
    heroic_deeds = [
        f"“看啊！是援军！” 战场上空，{user_nickname} 投下的【{amount}】条小鱼干如流星雨般落下，瞬间点燃了所有士兵的希望！",
        f"“看啊！是我们的支援！” 战场上空，英雄 {user_nickname} 的支援化作【{amount}】支璀璨的光之箭矢，如暴雨般倾泻而下，精准地清除了前方扇形区域的敌人！",
        f"在最危急的时刻，{user_nickname} 挺身而出！他/她将【{amount}】点力量注入大地，一座刻着猫爪印记的岩石巨墙拔地而起，硬生生挡住了敌人的冲锋！",
        f"“为了年年！” {user_nickname} 呐喊着，将【{amount}】点力量注入防御核心！一道金色的冲击波以金库为中心猛然扩散，所有友军都感到力量倍增！",
        f"敌军阵中传来一阵骚动！原来是 {user_nickname} 的支援化为一只巨大的能量巨猫，它咆哮着扑入敌阵，横冲直撞，摧毁了敌方一座关键的攻城塔！",
        f"年年快要坚持不住了！就在这时，{user_nickname} 的【{amount}】点支援如同一股温暖的溪流，注入了年年的身体，让她重新振作了起来！“谢谢你...我还能继续战斗！”",
    ]
    # 设置一个概率，比如20%的几率触发特殊播报
    if random.random() < 0.2:
        timeline_entry = f"{time_str} - ✨ {random.choice(heroic_deeds)}"
    else:
        # 保持原有标准日志格式
        timeline_entry = f"{time_str} - 👤 英雄 {user_nickname} 支援了【{amount}】点力量！"

    if effective_amount != amount:
        timeline_entry += f"（在战场效果影响下，实际生效【{effective_amount}】点！）"
    bot_state["vault_event_timeline"].append(timeline_entry)


    current_defense_val = bot_state.get("vault_current_defense", 0)
    target_defense_val = bot_state.get("vault_target_defense", 0)
    
    if current_defense_val >= target_defense_val:
        print(f"[金库保卫战] 条件满足！触发胜利事件！")
        await _end_vault_defense_event(success=True)
        return
    else:
        await matcher.finish(
            f"“喵呜~！我收到啦！”\n"
            f"（年年收到你支援的【{amount}】条小鱼干后，小小的身体里仿佛涌现出了巨大的能量，连猫耳都精神地竖了起来！）\n"
            f"“谢谢你！感觉...感觉更有力气了！这样一定能保护好大家的宝藏的！”"
        )

# ---
# 主人手动开启金库保卫战指令
# ---
manual_vault_start_matcher = on_command(
    "开启金库保卫战", 
    aliases={"手动保卫战"}, 
    priority=2, 
    block=True, 
    permission=SUPERUSER
)

@manual_vault_start_matcher.handle()
async def _(matcher: Matcher):
    """
    处理主人手动开启金库保卫战的指令。
    """
    # 检查1：事件是否已在进行中
    if bot_state.get("vault_defense_active", False):
        await matcher.finish("遵命，我的主人！但是...金库保卫战已经在进行中了，年年不能同时开启两场战斗哦！")
        return

    # 检查2：年年是否在睡觉
    if bot_state.get("is_sleeping", False):
        await matcher.finish("遵命，我的主人！不过年年正在睡觉...没办法发动这么大的事件...等我睡醒再说吧。")
        return

    # 发送启动前确认
    await matcher.send("遵命，我的主人！年年正在集结所有力量，准备向全服发布金库保卫战的紧急通告！")
    
    # 调用现有的启动函数，复用全部逻辑
    await _start_vault_defense_event()
    
    # 最终确认
    await matcher.finish("通告已发布！金库保卫战已根据您的指令手动开启！")

async def _start_vault_defense_event(trigger_user_id: str | None = None, trigger_item: str | None = None):
    """开启金库保卫战事件，具有多样化的敌人和事件。"""
    if bot_state.get("vault_defense_active", False):
        print("[金库保卫战] 事件已在进行中，跳过本次触发。")
        return False

    main_group_id = GROUPS_FOR_BROADCAST[0]
    total_savings = get_total_bank_savings_for_group(main_group_id)

    if total_savings < VAULT_MIN_ASSETS_TRIGGER:
        print(f"[金库保卫战] 金库总额({total_savings})未达到触发阈值({VAULT_MIN_ASSETS_TRIGGER})，本次安全。")
        return False

    rune_data = get_or_create_rune_data()['runes']
    rune_effects_msg = ""
    warding_level = rune_data['警示']['level']
    if warding_level > 0:
        warding_chance = warding_level * 0.015
        if random.random() < warding_chance:
            warding_announcement = (
                f"✨ 全服幸运通告：危险被提前规避！ ✨\n\n"
                f"“刚刚...刚刚「警示符文」(Lv.{warding_level})突然发出了非常刺眼的光芒！”\n"
                f"（年年惊讶地指着符文，它正在慢慢平息下来。）\n"
                f"“我好像...在符文的光里看到了未来的片段...那些坏蛋的进攻路线被我们提前预知了！它们发现自己暴露了，已经悄悄溜走了！”\n\n"
                f"“太好了！多亏了大家平时为符文充能，我们成功地避开了一场恶战！今天可以安心啦！”"
            )
            print(f"[符文系统] {warding_level}级警示符文触发免战！")
            bot = get_bot()
            for group_id in GROUPS_FOR_BROADCAST:
                await bot.send_group_msg(group_id=int(group_id), message=warding_announcement)
                await asyncio.sleep(1)
            return False

    print("[金库保卫战] 事件触发！")
    
    enemy_key = random.choice(list(VAULT_ENEMIES.keys()))
    enemy = VAULT_ENEMIES[enemy_key]
    
    event_duration_minutes = enemy["duration_minutes"]
    defense_target_rate = enemy["defense_target_rate"]

    resilience_level = rune_data['坚韧']['level']
    defense_target_rate_modifier = 0
    if resilience_level > 0:
        defense_target_rate_modifier = resilience_level * 0.03
        rune_effects_msg += f"\n✨ 「坚韧符文」(Lv.{resilience_level})正散发着沉稳的守护之光，我们感觉需要守护的力量变少了！"
    
    final_defense_target_rate = max(0.01, defense_target_rate - defense_target_rate_modifier)
    start_time_str = datetime.datetime.now().strftime("%H:%M")
    timeline_entry = f"{start_time_str} - 🚨 金库保卫战开始！敌人【{enemy['name']}】来袭！"
    runtime_updates = {
        "vault_enemy": enemy,
        "vault_defense_active": True,
        "vault_initial_hp": total_savings,
        "vault_target_defense": int(total_savings * final_defense_target_rate),
        "vault_current_defense": 0,
        "vault_end_time": time.time() + event_duration_minutes * 60,
        "vault_cat_soldiers": 1000,
        "vault_max_cat_soldiers": 100000,
        "vault_contributors": {},
        "vault_event_timeline": [timeline_entry],
        "vault_active_buffs": {},
    }
    if not start_vault_defense(
        runtime_updates, user_id=trigger_user_id, trigger_item=trigger_item
    ):
        return False
    # Repository 已完成原子持久化；同步现有进程内状态。
    for key, value in runtime_updates.items():
        bot_state[key] = value

    # 恢复所有原始文本，并正确整合新文本
    announcement_core = (
        f"🚨 全服紧急警报：年年需要你的小鱼干！ 🚨\n\n"
        f"“呜哇——！不、不好了！年年的银行被整个包围起来了！”\n"
        f"（一阵剧烈的晃动传来，年年扶着墙壁，脸色苍白地从金库里跑了出来。）\n"
        f"“银行的大门被封印了，里面的钱一分都拿不出来...但是...但是年年是不会放弃的！”\n\n"
        f"“年年的力量，来自于大家对我的信赖...还有，还有最喜欢的小鱼干！只要看到大家支援的小鱼干，年年就能获得巨大的力量，还能用它们从‘时空管理局’雇佣强大的猫猫守卫来一起战斗！”\n\n"
        f"“这一次的敌人是...{enemy['description']}”\n\n"
        f"“我们必须在【{event_duration_minutes}】分钟内，凑齐【{runtime_updates['vault_target_defense']}】点防御力量，才能击退它们！拜托了，请把你们口袋里的小鱼干借给年年吧！”"
    )

    final_announcement = announcement_core
    if rune_effects_msg:
        final_announcement += "\n" + rune_effects_msg

    final_announcement += (
        f"\n\n▶ 快使用「/保卫金库 [数额]」来为年年注入能量！\n"
        f"▶ 我方拥有{bot_state.get('vault_cat_soldiers', 1000)}名猫猫士兵，他们的存亡至关重要！\n"
        f"▶ 使用「/捐赠物资 生命药水 [数量]」可补充兵力，防止战线崩溃！\n"
        f"▶ 使用「/查看金库」可以随时关注战况！"
    )

    try:
        bot = get_bot()
        for group_id in GROUPS_FOR_BROADCAST:
            await bot.send_group_msg(group_id=int(group_id), message=final_announcement)
            await asyncio.sleep(1)
    except Exception as e:
        print(f"[金库保卫战] 广播事件开始消息失败: {e}")
    return True

async def _end_vault_defense_event(success: bool):
    """结束金库保卫战事件"""
    if not bot_state.get("vault_defense_active", False):
        return # 如果事件已结束，则不重复执行

    contributors = bot_state.get("vault_contributors", {})
    plenty_level = 0
    final_reward_rate = 1.1
    if success:
        from common.data_manager import get_or_create_rune_data
        rune_data = get_or_create_rune_data()['runes']
        plenty_level = rune_data['丰饶']['level']
        final_reward_rate += plenty_level * 0.01
    settlement = settle_vault_defense(
        success, bot_state.get("vault_end_time", 0),
        final_reward_rate, FAILURE_LOSS_RATE,
    )
    if settlement is None:
        return
    bot_state["vault_defense_active"] = False
    bot = get_bot()

    if success:
        print("[金库保卫战] 防御成功！")
        
        victory_announcement_part1 = (
            f"🎉 金库保卫战胜利！ 🎉\n\n"
            f"“最后的...一击！”\n"
            f"（汇集了所有人希望的光芒，在年年高举的法杖顶端凝聚到了极限，她用尽最后一丝力气，将这道光柱猛然掷向敌军核心！在一阵净化一切的寂静后，黑暗如潮水般退去，天空重归清朗。年年脱力地跪坐在地，法杖也滚落一旁，但她抬起头，脸上洋溢着劫后余生、无比灿烂的笑容。）\n"
            f"“我们...我们成功了！喵~~~~！大家的宝藏...由年年好好地守护住了！”"
        )
        

        heroes_announcement = Message("\n\n--- 🌟 年年的英雄纪念册 🌟 ---\n")
        
        if not contributors:
            heroes_announcement.append("“嘿嘿，年年自己就是最大的英雄！哼~”") # 无贡献者时的结算提示
        else:
            sorted_contributors = sorted(contributors.items(), key=lambda item: item[1], reverse=True)
            
            if plenty_level > 0:
                heroes_announcement.append(f"\n（在「丰饶符文」(Lv.{plenty_level})的祝福下，英雄们的奖励变得更加丰厚了！）\n")

            for i, (user_id, amount) in enumerate(sorted_contributors):
                try:
                    await grant_achievement(bot, None, user_id, "金库守护者")
                except Exception as e:
                    print(f"[成就授予失败] 无法在后台任务中为用户 {user_id} 授予 '金库守护者' 成就: {e}")

                refund = settlement['awards'].get(str(user_id), int(amount * final_reward_rate))

                if i < 5: # 只在榜单上显示前五名
                    rank_icon = ["🥇", "🥈", "🥉", "🏅️", "🏅️"][i]
                    # 使用 Message 对象的加法来串联多个消息段，这是稳健的做法
                    hero_line = Message(f"{rank_icon} ") + MessageSegment.at(user_id) + f" - 贡献了 {amount} (获得分红 {refund})\n"
                    heroes_announcement += hero_line

        heroes_announcement.append("\n--------------------\n“这些注入了年年感谢之情的奇迹小鱼干，是对英雄们最好的报答！已经把本金和额外的奖励都悄悄塞进你们的银行账户啦，要好好收着哦！”")
        victory_announcement_part2 = (
            f"\n\n“然后然后！为了庆祝这次伟大的胜利，年年决定！在接下来的一天里，所有人的利息都翻倍！这可是我们所有人一起赢来的胜利果实哦！”"
        )
        
        # 将三段文本组合成最终的公告
        final_announcement = victory_announcement_part1 + heroes_announcement + victory_announcement_part2
        
        bot_state["bank_interest_buff_until"] = time.time() + 86400
    else:
        # 失败
        print("[金库保卫战] 防御失败！开始扣除存款...")
        enemy_name = bot_state.get("vault_enemy", {}).get("name", "未知的敌人") # 添加安全默认值
        
        final_announcement = (
            f"‼️ 金库保卫战失败... ‼️\n\n"
            f"“呜...对不起...对不起大家...”\n"
            f"（防御屏障在最后一刻破碎，无数黑色的触须伸入金库，贪婪地吸取着其中的财富。年年无力地跪倒在地，眼角泛起了泪光。）\n"
            f"“都怪我...是年年没用...没能守护好大家的宝藏...”\n\n"
            f"【{enemy_name}】抢走了我们【{int(FAILURE_LOSS_RATE * 100)}%】的银行存款。这惨痛的教训，我们必须铭记..."
        )
        
        # 遍历所有用户，扣除存款
        all_users = get_all_users_data()
        for user_doc in all_users:
            # 为遭受损失的用户授予成就
            try:
                # 尝试授予后台任务触发的成就。
                await grant_achievement(bot, None, user_doc['id'], "破财的教训")
            except Exception as e:
                print(f"[成就授予失败] 无法在后台任务中为用户 {user_doc['id']} 授予 '破财的教训' 成就: {e}")

    # 广播最终结果
    try:
        for group_id in GROUPS_FOR_BROADCAST:
            await bot.send_group_msg(group_id=int(group_id), message=final_announcement)
            await asyncio.sleep(1)
    except Exception as e:
        print(f"[金库保卫战] 广播事件结束消息失败: {e}")
    
    # 清理事件状态时，一并清理贡献者名单
    keys_to_delete = [
        "vault_initial_hp", "vault_target_defense", "vault_current_defense", 
        "vault_end_time", "vault_contributors", "vault_enemy", 
        "vault_event_timeline", "vault_active_buffs", 
        "vault_cat_soldiers", "vault_max_cat_soldiers"
    ]
    for key in keys_to_delete:
        if key in bot_state:
            del bot_state[key]


@scheduler.scheduled_job("cron", minute="*/1", id="settle_expired_vault_defense")
async def _settle_expired_events():
    """
    增每分钟检查一次，专门用于结算已到期的金库保卫战。
    """
    # 如果事件未激活，或年年正在睡觉，则不执行任何操作
    if not bot_state.get("vault_defense_active", False) or bot_state.get("is_sleeping", False):
        return

    current_time = time.time()
    # 检查事件是否已到期
    if current_time > bot_state.get("vault_end_time", float('inf')):
        print("[金库保卫战|分钟结算器] 检测到超时事件，立即进行结算...")

        # 判断胜负
        success = bot_state.get("vault_current_defense", 0) >= bot_state.get("vault_target_defense", 0)
        await _end_vault_defense_event(success=success)

@scheduler.scheduled_job("cron", hour="8-23", minute="0", id="check_vault_defense")
async def _check_vault_defense(): # 为了清晰，给函数一个名字
    """
    每小时检查一次，是否触发金库保卫战。
    同时检查是否有已到期的事件需要结算。
    """

    if bot_state.get("is_sleeping", False):
        print("[金库保卫战] 任务跳过，因为年年正在睡眠中。")
        return 
   
    if bot_state.get("vault_defense_active", False):
        print("[金库保卫战|触发器] 任务跳过，因为已有保卫战在进行中。")
        return

    # “树大招风”系统逻辑
    try:
        # 1. 默认使用普通概率
        trigger_chance = VAULT_DEFENSE_CHANCE

        # 2. 获取主群信息
        if not REAL_GROUPS_CONFIG:
            print("[树大招风系统] 未配置真实群组，无法执行排名检查。")
            return # 如果没有配置群，直接退出

        main_group_config = REAL_GROUPS_CONFIG[0]
        main_group_id = main_group_config["group_id"]
        main_group_codename = main_group_config["codename"]

        # 3. 模拟一次排行榜
        print("[树大招风系统] 正在模拟排行榜以检查主群排名...")
        leaderboard = await _get_current_leaderboard(main_group_id)

        # 4. 查找主群排名
        main_group_rank = -1
        for i, data in enumerate(leaderboard):
            if data['codename'] == main_group_codename:
                main_group_rank = i + 1
                break

        # 5. 如果排名第一，则提高触发概率
        if main_group_rank == 1:
            trigger_chance = VAULT_DEFENSE_CHANCE_RANK_ONE
            print(f"[树大招风系统] 检测到主群「{main_group_codename}」排名第一！保卫战触发概率已提升至 {trigger_chance*100:.0f}%！")
        else:
            print(f"[树大招风系统] 主群「{main_group_codename}」当前排名第 {main_group_rank}。保卫战触发概率维持在 {trigger_chance*100:.0f}%。")

    except Exception as e:
        # 如果模拟排行过程中出现任何异常，则退回使用安全的基础概率
        print(f"[树大招风系统] 检查排名时出现异常: {e}。将使用默认概率。")
        trigger_chance = VAULT_DEFENSE_CHANCE

    # 6. 根据最终计算出的概率尝试触发新事件
    if random.random() < trigger_chance:
        await _start_vault_defense_event()


# 查看约定指令
check_bond_matcher = on_command("查看约定", aliases={"我的约定"}, priority=5, block=True)

@check_bond_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    # 安全地获取羁绊存款列表
    active_deposits = user.get('bond_deposits', [])
    
    # 如果没有任何约定
    if not active_deposits:
        await matcher.finish(
            "“约定...？”\n"
            "（年年歪了歪头，想了一会儿）\n"
            "“我们之间好像还没有只属于我们俩的秘密约定呢...要不要现在就立下一个？”\n"
            "▶ 使用「/羁绊存款 [数额]」开启我们的第一个约定吧！"
        )
        return
        
    # 如果有约定，则构建列表
    response_text = "“嗯！我看看哦，我们之间的约定我都好好记着呢！”\n（年年拿出一个装饰着星星和月亮的小本本，认真地翻阅着：）\n\n--- 我们之间的约定 ---\n"
    
    for i, deposit in enumerate(active_deposits):
        due_time = datetime.datetime.fromtimestamp(deposit['due_time'])
        remaining_time = due_time - datetime.datetime.now()
        
        # 计算剩余时间（天、小时）
        if remaining_time.total_seconds() <= 0:
            status_text = "约定的日子已经到了，正在等你取回"
            remaining_label = "下一步"
            remaining_text = "使用「/银行」找年年打开储蓄罐"
        else:
            days = remaining_time.days
            hours = remaining_time.seconds // 3600
            status_text = "正在守护中..."
            remaining_label = "到期还剩"
            remaining_text = f"约 {days} 天 {hours} 小时"
        
        response_text += (
            f"【约定 {i+1}】\n"
            f"  金额：{deposit['amount']} 条小鱼干\n"
            f"  状态：{status_text}\n"
            f"  {remaining_label}：{remaining_text}\n"
            f"--------------------\n"
        )
        
    response_text += "\n“放心吧，你的小鱼干我都有好好地用魔法保护起来，绝对不会弄丢的！约定的那天，我一定会准时还给你的！”"
    await matcher.finish(response_text)

# ---
# 羁绊存款系统
# ---

BOND_DEPOSIT_DURATION_DAYS = 7  # 设定羁绊存款的固定期限为7天
BOND_DEPOSIT_INTEREST_RATE = 0.05 # 设定羁绊存款的固定总利率为5% (比每日复利高)

bond_deposit_matcher = on_command("羁绊存款", aliases={"约定存款"}, priority=5, block=True)

@bond_deposit_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    arg_text = args.extract_plain_text().strip()

    FAVORABILITY_THRESHOLD = 200 # 定义好感度门槛为200
    current_favorability = user.get('favorability', 0)

    if current_favorability < FAVORABILITY_THRESHOLD:
        # 如果好感度不足，则发送专属的提示文本并结束交互
        await matcher.finish(
            "“嗯...？”\n"
            "（年年抱着那个珍贵的猫爪储蓄罐，有些为难地看着你。）\n"
            "“这个约定...是很特别的东西...只和我最最...最信赖的伙伴才能建立。”\n"
            f"“我们之间的信赖度（好感度）好像还差一点点...再多陪陪年年，等我们变得更亲密的时候，再来开启这个约定，好吗？”"
        )
        return # 确保逻辑终止

    # 一个猫爪储蓄罐一次只守护一个约定；旧约定取回后才能再次存入。
    active_deposits = list(user.get('bond_deposits') or [])
    if active_deposits:
        due_time = float(active_deposits[0].get('due_time', float('inf')))
        if time.time() >= due_time:
            await matcher.finish(
                "“等等，旧约定的日子已经到了。”\n"
                "（年年抱紧怀里唯一的猫爪储蓄罐，认真地望着你。）\n"
                "“先去「/银行」找我，把这只已经守满日子的储蓄罐取回去。等它重新空下来，我们再立新的约定，好吗？”"
            )
        await matcher.finish(
            "“不可以贪心，一次只能有一个约定哦。”\n"
            "（年年把怀里那只已经上锁的猫爪储蓄罐护得严严实实，尾巴轻轻卷住了锁扣。）\n"
            "“我正在替你守着之前交给我的那一份。等它到期取回以后，这只储蓄罐空下来，我们才能再放进新的小鱼干。”\n\n"
            "▶ 使用「/查看约定」看看它还要睡多久。"
        )

    # 1. 指令引导
    if not arg_text:
        await matcher.finish(
            "“想要和我立下一个只属于我们俩的约定吗？”\n"
            f"（年年拿出一个非常精致的猫爪形状储蓄罐，这个储蓄罐看起来对她很重要，上面刻着一个模糊不清的名字...）\n"
            f"“只要你把小鱼干以约定的形式交给我保管【{BOND_DEPOSIT_DURATION_DAYS}】天，到期后就能获得【{BOND_DEPOSIT_INTEREST_RATE*100:.0f}%】的额外奖励哦！这可是我对最信赖的人才开放的特别渠道！”\n\n"
            "▶ 请使用「/羁绊存款 [数额]」来存入。"
        )
        return

    # 2. 解析金额
    try:
        amount_to_deposit = int(arg_text)
        if amount_to_deposit <= 0:
            raise ValueError
    except ValueError:
        await matcher.finish("“呜...约定要存入的数额必须是正确的数字才行呀！”")
        return

    # 3. 检查余额
    if user['fish_count'] < amount_to_deposit:
        await matcher.finish("“哎呀，你口袋里的小鱼干不够完成这个约定呢...先去赚一些回来吧！”")
        return

    # 4. 执行存款
    # 创建新的羁绊存款记录
    start_time = time.time()
    try:
        deposit_result = create_bond_deposit(
            user_id,
            amount=amount_to_deposit,
            start_time=start_time,
            due_time=start_time + (BOND_DEPOSIT_DURATION_DAYS * 86400),
            interest_rate=BOND_DEPOSIT_INTEREST_RATE,
        )
    except ValueError as error:
        if "already active" in str(error):
            await matcher.finish(
                "（年年刚要打开猫爪储蓄罐，又发现里面已经安安静静躺着一份约定。）\n"
                "“哼，差点被你绕晕啦！要等这一份取回以后，才能再存新的。”"
            )
        if "insufficient fish balance" in str(error):
            await matcher.finish(
                "“你刚才是不是偷偷花掉了一点？现在口袋里的小鱼干不够完成这个约定啦。”"
            )
        raise
    deposit_record = deposit_result["deposit"]

    # 5. 发送成功回执
    due_date_str = datetime.datetime.fromtimestamp(deposit_record['due_time']).strftime('%Y-%m-%d %H:%M')
    await matcher.finish(
        f"“约定成立！喵~”\n"
        f"（年年小心翼翼地接过你的【{amount_to_deposit}】条小鱼干，郑重地将它们放进了那个珍贵的猫爪储蓄罐里，并发出清脆的上锁声。）\n"
        f"“从现在开始，它就由我来守护了。这是我们之间新的秘密...请在【{due_date_str}】之后，来找我兑现我们的约定吧！年年绝对、绝对不会忘记的！”"
    )


# ---
# 守护符文系统 - 激活指令
# ---
from common.data_manager import get_or_create_rune_data, RUNE_CONFIG, contribute_guardian_rune

activate_rune_matcher = on_command("激活符文", aliases={"符文充能"}, priority=5, block=True)

@activate_rune_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    arg_text = args.extract_plain_text().strip()
    
    # 1. 获取符文数据
    rune_data = get_or_create_rune_data()

    # 2. 指令引导与状态展示
    if not arg_text:
        response = "“这些是我发现的、蕴含着古老力量的守护符文哦！”\n"
        response += "（年年指着三块悬浮在空中的符文，它们正散发着微光。）\n"
        response += "--------------------\n"
        
        for key, config in RUNE_CONFIG.items():
            level = rune_data['runes'][key]['level']
            charge = rune_data['runes'][key]['charge']
            
            response += f"▶ {config['name']} (Lv.{level})\n"
            if level < len(config['upgrade_costs']):
                needed = config['upgrade_costs'][level]
                progress = (charge / needed) * 100
                response += f"   充能进度: {charge} / {needed} ({progress:.2f}%)\n"
            else:
                response += "   ✨ 已达到最高等级！\n"
        
        response += "--------------------\n"
        response += "“只要我们一起用小鱼干为它们充能，它们就能在金库遇到危险时保护我们！请使用「/激活符文 [符文名] [数额]」来贡献你的力量吧！”"
        await matcher.finish(response)
        return

    # 3. 解析参数
    params = arg_text.split()
    if len(params) != 2:
        await matcher.finish("指令格式不对哦！请使用「/激活符文 [符文名] [数额]」，例如：/激活符文 坚韧 100")
        return
        
    rune_key, amount_str = params[0], params[1]

    if rune_key not in RUNE_CONFIG:
        await matcher.finish(f"“欸？没有叫做「{rune_key}」的符文呀，是不是记错名字啦？”")
        return
        
    try:
        amount = int(amount_str)
        if amount <= 0: raise ValueError
    except ValueError:
        await matcher.finish("“充能的数额必须是大于0的数字哦！”")
        return

    # 4. 执行充能
    user = get_or_create_user(user_id)
    if user['fish_count'] < amount:
        await matcher.finish(f"“呜...你的口袋里没有{amount}条小鱼干，没法为符文充能呢。”")
        return

    # 检查符文是否已满级
    rune_info = rune_data['runes'][rune_key]
    rune_conf = RUNE_CONFIG[rune_key]
    if rune_info['level'] >= len(rune_conf['upgrade_costs']):
        await matcher.finish(f"“太棒啦！{rune_conf['name']}已经充满了力量，不需要再为它充能了哦！”")
        return

    result = contribute_guardian_rune(
        user_id, rune_key, amount, rune_conf['upgrade_costs']
    )
    rune_info['level'] = result['level']
    rune_info['charge'] = result['charge']

    await grant_achievement(bot, event, user_id, "远古守护的唤醒")
    
    # 5. 检查是否升级
    level_up = result['level_up']
    if level_up:
        await grant_achievement(bot, event, user_id, "光芒万丈的守护")

    # 6. 发送回执
    if level_up:
        # 构造并广播升级消息
        level_up_announcement = (
            f"🎉 全服通告：守护之力觉醒！ 🎉\n\n"
            f"“哇啊啊！大家快看！”\n"
            f"（在众人注入的小鱼干能量下，【{rune_conf['name']}】突然爆发出耀眼的光芒，表面的符文变得更加清晰明亮！）\n"
            f"“我们成功了！在大家的共同努力下，它升级到了【Lv.{rune_info['level']}】！感觉...感觉我们的世界又安全了一点点！谢谢大家！”"
        )
        try:
            # 向所有配置的群组广播
            for group_id in GROUPS_FOR_BROADCAST:
                await bot.send_group_msg(group_id=int(group_id), message=level_up_announcement)
                await asyncio.sleep(1)
        except Exception as e:
            print(f"[符文系统] 广播升级消息失败: {e}")
    else:
        # 发送普通的充能成功消息
        await matcher.finish(
            f"“我收到啦！谢谢你的【{amount}】条小鱼干！”\n"
            f"（你看到【{rune_conf['name']}】吸收了你的小鱼干后，光芒似乎变得更亮了一丝。）\n"
            f"“每一点力量都很宝贵，谢谢你和年年一起守护大家！”"
        )


async def _trigger_vault_random_event(bot: Bot, forced_event_type: str = None):
    """
    触发一个金库保卫战中的随机事件，并处理“重甲”机制。
    """
    if not bot_state.get("vault_defense_active", False):
        return

    # 检查敌人是否具有“重甲”特性
    # 应用战场效果前，先判断终焉堡垒是否使效果减半。
    enemy = bot_state.get("vault_enemy", {})
    has_heavy_armor = enemy.get("special_mechanics") == "heavy_armor"
    
    # 强制事件类型判断逻辑保持不变
    if forced_event_type:
        event_type = forced_event_type
    else:
        event_type = random.choice(["positive", "positive", "negative", "neutral", "neutral", "neutral"])

    event_pool = VAULT_RANDOM_EVENTS[event_type]
    event_data = random.choice(event_pool)
    
    event_text = event_data["text"]
    effect = event_data.get("effect")

    # 应用事件效果
    if effect == "reduce_target":
        original_target = bot_state["vault_target_defense"]
        effect_value = event_data["value"]
        # 如果敌人有重甲，效果数值减半
        # 【理由】实现“随机事件效果减半”的描述。将所有数值类效果乘以0.5。
        if has_heavy_armor:
            effect_value *= 0.5
        reduction = int(original_target * effect_value)
        bot_state["vault_target_defense"] -= reduction
        event_text += f"\n（防御总目标减少了 {reduction} 点！）"
        # 如果效果被减半，则在文本中提示玩家
        if has_heavy_armor:
            event_text += "（终焉堡垒的重甲削弱了该效果！）"

    elif effect == "increase_target":
        original_target = bot_state["vault_target_defense"]
        effect_value = event_data["value"]
        # 如果敌人有重甲，效果数值减半
        if has_heavy_armor:
            effect_value *= 0.5
        increase = int(original_target * effect_value)
        bot_state["vault_target_defense"] += increase
        event_text += f"\n（防御总目标增加了 {increase} 点！）"
        # 效果减半提示
        if has_heavy_armor:
            event_text += "（终焉堡垒的重甲削弱了该效果！）"

    elif effect == "increase_progress":
        target = bot_state["vault_target_defense"]
        effect_value = event_data["value"]
        # 如果敌人有重甲，效果数值减半
        if has_heavy_armor:
            effect_value *= 0.5
        increase = int(target * effect_value)
        bot_state["vault_current_defense"] += increase
        event_text += f"\n（当前防御值增加了 {increase} 点！）"
        if has_heavy_armor:
            event_text += "（终焉堡垒的重甲削弱了该效果！）"

    elif effect == "reduce_progress":
        progress = bot_state["vault_current_defense"]
        effect_value = event_data["value"]
        # 如果敌人有重甲，效果数值减半
        if has_heavy_armor:
            effect_value *= 0.5
        reduction = int(progress * effect_value)
        bot_state["vault_current_defense"] = max(0, progress - reduction)
        event_text += f"\n（当前防御值减少了 {reduction} 点！）"
        if has_heavy_armor:
            event_text += "（终焉堡垒的重甲削弱了该效果！）"

    elif effect in ["buff_contribution", "debuff_contribution"]:
        # 效率类增益和减益不参与效果减半。
        # 【理由】"重甲"主要影响直接的数值增减，让效率类buff保持原样可以保证战斗的多样性，避免所有事件都变得不痛不痒。
        buff_id = f"contribution_modifier_{time.time()}"
        bot_state["vault_active_buffs"][buff_id] = {
            "type": effect,
            "value": event_data["value"],
            "expiry": time.time() + event_data["duration"]
        }
        event_text += f"\n（{event_data['duration'] // 60}分钟内支援效率变更！）"
        if has_heavy_armor:
            event_text += "（终焉堡垒的重甲对这种时空扭曲效果无能为力！）"

    elif effect == "disable_donations":
        buff_id = f"donation_disabled_{time.time()}"
        bot_state["vault_active_buffs"][buff_id] = {
            "type": "disable_donations",
            "value": None, # 此效果没有数值
            "expiry": time.time() + event_data["duration"]
        }
        event_text += f"\n（在接下来的{event_data['duration'] // 60}分钟内，【/捐赠物资】指令将暂时失效！）"

    elif effect in ["player_choice_light_chaser", "player_choice_doctor_wan", "player_choice_bomber_gun"]:
        # 处理玩家选择类事件
        # 记录下当前需要玩家回应的事件
        bot_state["active_choice_event"] = {
            "type": effect,
            "expiry": time.time() + event_data["duration"] # 记录选择的截止时间
        }
        # 广播事件并提示互动方式。
        if effect == "player_choice_light_chaser":
            event_text += "\n\n“敌人的攻势太猛烈了！”\n（年年焦急地看着陷入敌阵的【逐光者·沐】）\n“我们该怎么办？是选择【相信他】，让他独自突围；还是选择【保护他】，让我去帮他分担压力？”\n▶ 全体成员请在5分钟内使用「/回应战场 相信他」或「/回应战场 保护他」来决定！"
        elif effect == "player_choice_doctor_wan":
            event_text += "\n\n“哦？想让我帮忙吗？代价可是很高的哦...你们是选择【接受交易】还是【拒绝干预】？”\n▶ 全体成员请在5分钟内使用「/回应战场 接受交易」或「/回应战场 拒绝干预」来决定！"
        elif effect == "player_choice_bomber_gun":
            event_text += "\n\n“嘿，朋友！想不想看点好玩的？你们是【给我材料】，让我搞个大的；还是【让他试试】，看我即兴发挥？”\n▶ 全体成员请在5分钟内使用「/回应战场 给我材料」或「/回应战场 让他试试」来决定！"


    # 记录到时间线并广播
    time_str = datetime.datetime.now().strftime("%H:%M")
    timeline_entry = f"{time_str} - {event_text}"
    bot_state["vault_event_timeline"].append(timeline_entry)
    
    broadcast_message = f"🚨 金库战况更新 🚨\n{event_text}"
    for group_id in GROUPS_FOR_BROADCAST:
        await bot.send_group_msg(group_id=int(group_id), message=broadcast_message)
        await asyncio.sleep(1)

# 辅助函数1处理“时之蛀虫”的机制
async def _handle_race_against_time_mechanic(bot: Bot):
    """ “时之蛀虫”的特殊机制：周期性地削减当前防御进度。"""
    # 每3分钟有40%的几率触发
    if random.random() < 0.4:
        progress_to_lose_rate = random.uniform(0.01, 0.03) # 每次削减当前进度的1%-3%
        current_progress = bot_state.get("vault_current_defense", 0)
        lost_amount = int(current_progress * progress_to_lose_rate)
        
        if lost_amount > 0:
            bot_state["vault_current_defense"] = max(0, current_progress - lost_amount)
            
            time_str = datetime.datetime.now().strftime("%H:%M")
            timeline_entry = f"{time_str} - ‼️【敌人特性】时之蛀虫啃食了我们的防御屏障，防御值减少了【{lost_amount}】点！"
            bot_state["vault_event_timeline"].append(timeline_entry)
            
            # 向所有群组广播
            broadcast_message = f"🚨 金库战况更新 🚨\n{timeline_entry}"
            for group_id in GROUPS_FOR_BROADCAST:
                await bot.send_group_msg(group_id=int(group_id), message=broadcast_message)
                await asyncio.sleep(1)



@scheduler.scheduled_job("cron", minute="*/3", id="process_vault_events_tick")
async def _process_vault_events_tick():
    """
    增保卫战期间的周期性事件处理器。
    每3分钟运行一次，用于触发随机事件和处理特殊机制。
    """
    if not bot_state.get("vault_defense_active", False) or bot_state.get("is_sleeping", False):
        return

    bot = get_bot()

    # 士兵战损与动态战况广播逻辑
    current_soldiers = bot_state.get("vault_cat_soldiers", 0)
    max_soldiers = bot_state.get("vault_max_cat_soldiers", 1)
    
    if current_soldiers > 0:
        soldiers_lost = 0
        time_str = datetime.datetime.now().strftime("%H:%M")
        broadcast_message = "" # 初始化广播消息为空
        
        # 三层攻击逻辑
        
        # 1. 决定是否触发极度稀有的“毁灭级攻势” (5%概率)
        if random.random() < 0.05:
            # 【毁灭级攻势】
            soldiers_lost = int(current_soldiers * 0.5)
            
            enemy_name = bot_state.get("vault_enemy", {}).get("name", "未知之敌")
            epic_scenario = {
                "虚空掠夺者": "敌人撕开了一道通往深渊的裂隙，毁灭性的【虚空能量洪流】席卷了我们的阵地！",
                "时之蛀虫": "可憎的蛀虫在时空中制造了一次【时间奇点坍缩】，无数士兵在时间的悖论中瞬间消失！",
                "千面幻影": "敌人释放了它的终极幻术【万念俱灰】，许多士兵在心智被摧毁后溃散了！",
                "终焉堡垒": "移动要塞的【主炮‘世界终焉’】充能完毕...一道贯穿天地的光束将我们前方的阵地化为焦土！"
            }
            attack_text = epic_scenario.get(enemy_name, "敌人动用了未知的终极武器，对我们造成了毁灭性的打击！")
            
            broadcast_message = (
                f"☢️ 全服最高警报：毁灭性打击来袭！ ☢️\n"
                f"{attack_text}\n"
                f"--------------------\n"
                f"我方瞬间损失兵力高达【{min(current_soldiers, soldiers_lost)}】名！战线已濒临瓦解！"
            )
            
        else:
            # 2. 如果未触发，则进行常规的【静默攻势】 (95%概率)
            if random.random() < 0.65:
                # 【静默·骚扰射击】
                soldiers_lost = random.randint(30, 60)
                timeline_entry = f"{time_str} - ⚔️ 敌人的【骚扰射击】在持续消耗我们的兵力，损失了 {min(current_soldiers, soldiers_lost)} 名士兵。"
                bot_state["vault_event_timeline"].append(timeline_entry)
            else:
                # 【静默·集中攻势】
                soldiers_lost = random.randint(80, 120)
                timeline_entry = f"{time_str} - ⚔️ 敌方发动猛攻！我方阵线在一次【集中攻势】中损失了 {min(current_soldiers, soldiers_lost)} 名士兵。"
                bot_state["vault_event_timeline"].append(timeline_entry)

        soldiers_lost = min(current_soldiers, soldiers_lost)
        soldiers_after_loss = current_soldiers - soldiers_lost
        bot_state["vault_cat_soldiers"] = soldiers_after_loss
        
        # 智能广播逻辑
        
        # 3. 检查兵力阈值 (仅在没有触发毁灭级广播时检查)
        if not broadcast_message:
            if current_soldiers / max_soldiers > 0.5 and soldiers_after_loss / max_soldiers <= 0.5:
                 broadcast_message = (
                    f"‼️ 战线危急警告 ‼️\n"
                    f"注意！我方猫猫部队总兵力已不足一半！防御效率正在下降！\n"
                    f"--------------------\n"
                    f"当前剩余兵力：【{soldiers_after_loss}】名（{soldiers_after_loss/max_soldiers:.1%}）！请立即支援前线！"
                )
            elif current_soldiers / max_soldiers > 0.25 and soldiers_after_loss / max_soldiers <= 0.25:
                broadcast_message = (
                    f"‼️‼️ 战线濒临崩溃 ‼️‼️\n"
                    f"这是最后的警告！我方部队已损失惨重，随时可能全军覆没！\n"
                    f"--------------------\n"
                    f"当前剩余兵力：【{soldiers_after_loss}】名（{soldiers_after_loss/max_soldiers:.1%}）！立刻！马上！支援前线！"
                )

        # 最终执行广播
        if broadcast_message:
            log_text_for_broadcast = broadcast_message.split('\n')[1]
            timeline_entry = f"{time_str} - 📣 {log_text_for_broadcast}"
            bot_state["vault_event_timeline"].append(timeline_entry)
            
            for group_id in GROUPS_FOR_BROADCAST:
                await bot.send_group_msg(group_id=int(group_id), message=broadcast_message)
                await asyncio.sleep(1)

        # 如果兵力耗尽，则触发战线崩溃
        if soldiers_after_loss == 0:
            print("[金库保卫战] 猫猫部队全军覆没！触发失败事件！")
            
            collapse_text = (
                f"‼️【战线崩溃】“守不住了……对不起……”\n"
                f"我们最后的猫猫士兵也倒下了...失去了他们的守护，年年也不得不跑路了。防御屏障瞬间被撕裂！金库彻底失守！"
            )
            timeline_entry = f"{time_str} - {collapse_text}"
            bot_state["vault_event_timeline"].append(timeline_entry)

            await _end_vault_defense_event(success=False)
            return

    
    # 1. 清理过期的增益/减益效果
    current_time = time.time()
    expired_buffs = [k for k, v in bot_state["vault_active_buffs"].items() if v["expiry"] < current_time]
    for k in expired_buffs:
        del bot_state["vault_active_buffs"][k]

    # 2. 处理特殊敌人机制
    enemy = bot_state.get("vault_enemy", {})
    mechanic = enemy.get("special_mechanics") # 在开头获取一次 mechanic 变量，避免重复调用和错误。

    if mechanic == "fluctuating_target":
        # 【说明】千面幻影的逻辑保持不变，它拥有周期性触发的能力。
        if random.random() < 0.33:
            fluctuation = random.uniform(-0.1, 0.15)
            original_target = bot_state["vault_target_defense"]
            new_target = int(original_target * (1 + fluctuation))
            bot_state["vault_target_defense"] = new_target
            
            time_str = datetime.datetime.now().strftime("%H:%M")
            fluct_text = "急剧升高了" if fluctuation > 0 else "悄然降低了"
            fluct_dialogue = "呜哇！它好像变得更强了！" if fluctuation > 0 else "嘻嘻，它的力量好像变弱了，好机会！"
            
            timeline_entry = f"{time_str} - ‼️【敌人特性】千面幻影的力量发生了诡异的波动，我们的防御总目标{fluct_text}！"
            bot_state["vault_event_timeline"].append(timeline_entry)
            
            # 使用更生动的广播文本
            broadcast_message = (
                f"🚨 金库战况更新 🚨\n"
                f"“{fluct_dialogue}”\n"
                f"（年年感应到【千面幻影】的力量发生了诡异的波动，我们的防御总目标{fluct_text}！）"
            )
            for group_id in GROUPS_FOR_BROADCAST:
                await bot.send_group_msg(group_id=int(group_id), message=broadcast_message)
                await asyncio.sleep(1)

    elif mechanic == "race_against_time":
        # 时之蛀虫的逻辑调用保持不变，它也拥有周期性触发的能力。
        await _handle_race_against_time_mechanic(bot)

    elif mechanic == "corrupting_will":
        # 【机制实现】深渊低语者：腐化意志
        if random.random() < 0.35: # 35%概率触发
            time_str = datetime.datetime.now().strftime("%H:%M")
            
            # 从所有贡献者中随机挑选一位不幸者
            contributors = list(bot_state.get("vault_contributors", {}).keys())
            if contributors:
                victim_id = random.choice(contributors)
                # 腐化的力量会清零该玩家本次事件的贡献记录，并施加一个短暂的支援效率debuff
                bot_state["vault_contributors"][victim_id] = 0
                
                debuff_id = f"corruption_{time.time()}"
                bot_state["vault_active_buffs"][debuff_id] = {
                    "type": "debuff_contribution",
                    "value": 0.5, # 支援效率减半
                    "expiry": time.time() + 300 # 持续5分钟
                }
                
                broadcast_message = (
                    f"‼️ 战况恶化：意志腐化 ‼️\n"
                    f"“不...不要听那个声音！”\n"
                    f"（年年痛苦地捂住了耳朵。）\n"
                    f"【深渊低语者】的疯狂呓语渗透了防线，英雄 {MessageSegment.at(victim_id)} 的战斗意志受到了严重腐化，他/她之前的努力全部木大，并且在接下来5分钟内支援效率将大幅降低！"
                )
                timeline_entry = f"{time_str} - ‼️【敌人特性】深渊低语者腐化了英雄 {victim_id} 的意志！"
                bot_state["vault_event_timeline"].append(timeline_entry)

                for group_id in GROUPS_FOR_BROADCAST:
                    await bot.send_group_msg(group_id=int(group_id), message=broadcast_message)
                    await asyncio.sleep(1)

    elif mechanic == "celestial_tides":
        # 【机制实现】遗落的星辰之子：星辰潮汐
        if random.random() < 0.5: # 50%概率触发
            time_str = datetime.datetime.now().strftime("%H:%M")
            # 星辰潮汐会随机产生正面或负面效果
            if random.random() < 0.5:
                # 负面：时空裂隙 (防御目标提高)
                original_target = bot_state["vault_target_defense"]
                increase = int(original_target * random.uniform(0.05, 0.1))
                bot_state["vault_target_defense"] += increase
                broadcast_text = f"不安的潮汐撕开了时空裂隙，我们需要守护的力量更多了...（防御总目标增加了 {increase} 点！）"
            else:
                # 正面：星光祝福 (防御进度增加)
                target = bot_state["vault_target_defense"]
                increase = int(target * random.uniform(0.03, 0.06))
                bot_state["vault_current_defense"] += increase
                broadcast_text = f"温柔的潮汐带来了星光的祝福，治愈了我们的防线！（当前防御值增加了 {increase} 点！）"

            broadcast_message = (
                f"✨ 战况变更：星辰潮汐 ✨\n"
                f"“呜...它呼吸了...”\n"
                f"（年年感应到【遗落的星辰之子】引发了一次时空潮汐。）\n"
                f"{broadcast_text}"
            )
            timeline_entry = f"{time_str} - ✨【敌人特性】星辰之子引发了时空潮汐！"
            bot_state["vault_event_timeline"].append(timeline_entry)

            for group_id in GROUPS_FOR_BROADCAST:
                await bot.send_group_msg(group_id=int(group_id), message=broadcast_message)
                await asyncio.sleep(1)

    # 3. 有一定几率触发一个全局随机事件
    # 这个逻辑现在独立于上方的敌人机制判断，确保无论敌人是否有周期性能力，全局随机事件都有可能发生。
    if random.random() < 0.1:
        await _trigger_vault_random_event(bot)


# 物资捐赠与士兵系统
vault_donate_matcher = on_command("捐赠物资", aliases={"战场支援"}, priority=4, block=True)

@vault_donate_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user_nickname = event.sender.card or event.sender.nickname

    if not bot_state.get("vault_defense_active", False):
        await matcher.finish("现在很安全，不需要物资支援哦！")
        return

    for buff in bot_state.get("vault_active_buffs", {}).values():
        if buff.get("type") == "disable_donations":
            await matcher.finish("“不行！”（年年焦急地拦住了你）“我们的后勤补给线被切断了，现在任何物资都送不进去！我们必须先撑过这段时间！”")
            return

    # 解析参数
    arg_text = args.extract_plain_text().strip()
    parts = arg_text.split()
    if not arg_text or len(parts) > 2:
        await matcher.finish("指令格式不对哦！请使用：/捐赠物资 [物品名] [数量]，例如：/捐赠物资 生命药水 5")
        return

    item_name_to_donate = parts[0]
    quantity_to_donate = 1
    if len(parts) == 2 and parts[1].isdigit():
        quantity_to_donate = int(parts[1])
        if quantity_to_donate <= 0:
            await matcher.finish("捐赠数量必须是正数呀！")
            return
    elif len(parts) == 2 and not parts[1].isdigit():
        # 如果第二个参数不是数字，则认为整个都是物品名
        item_name_to_donate = arg_text
        quantity_to_donate = 1

    # 格式：{物品名: {"soldiers_restored": 恢复士兵数, "defense_value": 额外防御贡献}}
    DONATABLE_ITEMS = {
        "生命药水": {"soldiers_restored": 50, "defense_value": 100},
        # 未来可扩展，例如 "军粮" -> {"soldiers_restored": 5, "defense_value": 500}
    }

    if item_name_to_donate not in DONATABLE_ITEMS:
        await matcher.finish(f"【{item_name_to_donate}】好像不是前线急需的物资哦。")
        return
        
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])
    
    if inventory.count(item_name_to_donate) < quantity_to_donate:
        await matcher.finish(f"你的背包里没有足够的【{item_name_to_donate}】！(需要 {quantity_to_donate} 个, 你有 {inventory.count(item_name_to_donate)} 个)")
        return

    # 执行捐赠逻辑
    item_effect = DONATABLE_ITEMS[item_name_to_donate]
    contribution_value = item_effect["defense_value"] * quantity_to_donate
    try:
        contribution_result = contribute_vault_defense(
            user_id, item_name=item_name_to_donate,
            item_quantity=quantity_to_donate,
            item_defense=item_effect["defense_value"],
            soldiers_per_item=item_effect["soldiers_restored"],
        )
    except ValueError:
        await matcher.finish("保卫战状态或你的背包刚刚发生了变化，这次物资没有被扣除。")
        return
    actual_healed = contribution_result['actual_healed']
    saved_state = contribution_result['state']
    bot_state["vault_cat_soldiers"] = saved_state["vault_cat_soldiers"]
    bot_state["vault_current_defense"] = saved_state["vault_current_defense"]
    bot_state["vault_contributors"] = saved_state["vault_contributors"]

    # 5. 记录到战场日志
    time_str = datetime.datetime.now().strftime("%H:%M")
    timeline_entry = (f"{time_str} - 医疗支援！英雄 {user_nickname} 捐赠了【{item_name_to_donate} x{quantity_to_donate}】，"
                      f"补充了 {actual_healed} 名猫猫士兵，并增加了 {contribution_value} 点防御值！")
    bot_state["vault_event_timeline"].append(timeline_entry)

    # 6. 检查是否胜利 (防御进度达标)
    if bot_state.get("vault_current_defense", 0) >= bot_state.get("vault_target_defense", 0):
        await _end_vault_defense_event(success=True)
        return
    else:
        await matcher.finish(
            f"“太感谢了！这些物资对我们太重要了！”\n"
            f"（年年收下你捐赠的【{item_name_to_donate}】x{quantity_to_donate}，并迅速将其送往了前线。）\n"
            f"“我们的猫猫部队恢复了 {actual_healed} 名士兵！防线更稳固了！”"
        )


# ---
# 战场回应系统
# ---
from nonebot.params import CommandArg, ArgStr

choice_matcher = on_command("回应战场", aliases={"战场回应"}, priority=3, block=True)

@choice_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user_nickname = event.sender.card or event.sender.nickname
    choice = args.extract_plain_text().strip()

    # 1. 检查当前是否有需要回应的事件
    active_event = bot_state.get("active_choice_event")
    if not active_event or time.time() > active_event.get("expiry", 0):
        await matcher.finish("现在战场上好像没有什么需要我们做决定的事情哦。")
        return

    event_type = active_event["type"]
    
    # 清除事件状态，防止重复响应
    del bot_state["active_choice_event"]

    response_text = ""
    timeline_entry = ""
    time_str = datetime.datetime.now().strftime("%H:%M")

    # 2. 根据事件类型和玩家选择，执行不同逻辑
    if event_type == "player_choice_light_chaser":
        if "相信" in choice:
            # 高风险高回报选项
            if random.random() < 0.5:
                # 成功！
                target = bot_state["vault_target_defense"]
                increase = int(target * 0.15) # 成功时获得15%的巨额奖励
                bot_state["vault_current_defense"] += increase
                response_text = (f"“光，听我号令！”\n【逐光者·沐】高举右手，一柄由纯粹光能构成的巨剑在他手中凝聚成形！伴随着令战场都为之震颤的轰鸣，他将巨剑猛然挥下，一道横贯天地的金色斩击瞬间蒸发了前方的所有敌人，在敌阵中留下了一道深不见底的焦痕！\n“哼，不过如此。”他收起巨剑，平静地说道。\n（这惊天一击为我方贡献了【{increase}】点防御值！）")
                timeline_entry = f"{time_str} - 💖 在 {user_nickname} 的决定下，【逐光者·沐】展现了真正的实力，扭转了战局！"
            else:
                # 失败！
                progress = bot_state["vault_current_defense"]
                reduction = int(progress * 0.05) # 失败时损失当前进度的5%
                bot_state["vault_current_defense"] = max(0, progress - reduction)
                response_text = (f"“可恶...就差一点！”\n【逐光者·沐】的突围行动被敌人识破，虽然他成功撤回，但这次鲁莽的行动扰乱了我方阵脚，导致防御值减少了【{reduction}】点！")
                timeline_entry = f"{time_str} - 💧 在 {user_nickname} 的决定下，一次高风险的突袭失败了。"

        elif "保护" in choice:
            # 带有负面代价的战场选项
            progress = bot_state["vault_current_defense"]
            reduction = int(progress * 0.10) # 固定损失当前进度的10%
            bot_state["vault_current_defense"] = max(0, progress - reduction)
            response_text = (f"“笨蛋！不要一个人逞强啊！”\n年年焦急地冲了过去，张开一个巨大的守护屏障笼罩住【逐光者·沐】，帮他挡下了致命一击。但年年也因此消耗了大量能量，我们的防御值减少了【{reduction}】点！")
            timeline_entry = f"{time_str} - 💔 在 {user_nickname} 的决定下，年年为了保护伙伴而消耗了宝贵的力量。"
        else:
            # 无效选择，重新激活事件等待
            bot_state["active_choice_event"] = active_event 
            await matcher.finish("那可不是正确的选项哦！请选择【相信他】或者【保护他】！")
            return

    elif event_type == "player_choice_doctor_wan":
        if "接受" in choice:
            # 高风险高回报：万博士进行“实验”，结果是随机的
            if random.random() < 0.5:
                # 实验成功 (正面)
                buff_id = f"experiment_buff_{time.time()}"
                bot_state["vault_active_buffs"][buff_id] = {
                    "type": "buff_contribution", "value": 2.0, "expiry": time.time() + 180 }
                response_text = "“桀桀桀...完美的能量共振！”\n【万博士】的实验似乎成功了！一道绿色的光环笼罩了我方阵地，接下来3分钟内，所有支援效率翻倍！"
                timeline_entry = f"{time_str} - 🧪 在 {user_nickname} 的决定下，万博士的疯狂实验带来了惊人增益！"
            else:
                # 实验失败 (负面)
                original_target = bot_state["vault_target_defense"]
                increase = int(original_target * 0.25) # 防御目标灾难性地增加25%
                bot_state["vault_target_defense"] += increase
                response_text = f"“啊哈哈哈！失败了！但是...数据很有趣！”\n【万博士】的实验引发了剧烈的爆炸，反而加固了敌人的防御！我们的防御总目标增加了【{increase}】点！"
                timeline_entry = f"{time_str} - 💥 在 {user_nickname} 的决定下，万博士的实验失败并引发了灾难！"

        elif "拒绝" in choice:
            # 安全选项：什么都不会发生
            response_text = "“切，一群胆小鬼，不懂得追求科学的真理。”\n【万博士】不屑地看了一眼，转身消失在了战场的阴影中。"
            timeline_entry = f"{time_str} - 😒 在 {user_nickname} 的决定下，大家拒绝了万博士的危险交易。"
        else:
            bot_state["active_choice_event"] = active_event
            await matcher.finish("那可不是正确的选项哦！请选择【接受交易】或者【拒绝干预】！")
            return

    elif event_type == "player_choice_bomber_gun":
        if "材料" in choice:
            # 选项1：消耗我方资源，换取一次稳定的正面效果
            progress = bot_state["vault_current_defense"]
            cost = int(progress * 0.05) # 消耗当前5%的防御值作为材料
            bot_state["vault_current_defense"] = max(0, progress - cost)

            target = bot_state["vault_target_defense"]
            damage = int(target * 0.20) # 对敌人造成总目标20%的防御削减
            bot_state["vault_target_defense"] -= damage

            response_text = (f"“哈哈，材料越多，艺术越棒！”\n【爆破鬼才·滚滚】将我们【{cost}】点防御能量压缩成一个巨大的炸弹，并精准地扔进了敌方最密集的地方！剧烈的爆炸直接将敌人的防御目标削减了【{damage}】点！")
            timeline_entry = f"{time_str} - 💣 在 {user_nickname} 的决定下，滚滚用我们的资源创造了一场盛大的爆炸艺术！"
        elif "试试" in choice:
            # 选项2：完全随机的事件，有好有坏
            roll = random.random()
            if roll < 0.4: # 40% 概率，大成功
                target = bot_state["vault_target_defense"]
                increase = int(target * 0.18)
                bot_state["vault_current_defense"] += increase
                response_text = "“看我的即兴表演！Booooom！”\n【爆破鬼才·滚滚】随手扔出几个小炸弹，竟意外引爆了敌人的军火库！连锁爆炸为我们直接贡献了【{increase}】点防御值！"
                timeline_entry = f"{time_str} - 🤣 在 {user_nickname} 的决定下，滚滚的即兴发挥造成了奇迹！"
            elif roll < 0.8: # 40% 概率，小失败
                soldiers = bot_state.get("vault_cat_soldiers", 0)
                lost = int(soldiers * 0.10)
                bot_state["vault_cat_soldiers"] = max(0, soldiers - lost)
                response_text = "“哎呀，风向不对！”\n【爆破鬼才·滚滚】扔出的炸弹被一阵妖风吹了回来，虽然没造成太大损失，但也吓得我方猫猫士兵一阵鸡飞狗跳，损失了【{lost}】名士兵。"
                timeline_entry = f"{time_str} - 🤪 在 {user_nickname} 的决定下，滚滚的表演出了点小意外。"
            else: # 20% 概率，大失败（名场面）
                response_text = "“嗯？这个按钮是干什么的...”\n【爆破鬼才·滚滚】在自己的炸药桶上按了一下，下一秒，他自己被炸上了天，变成了一颗闪亮的星星...他暂时不会回来了。"
                timeline_entry = f"{time_str} - 🌟 在 {user_nickname} 的决定下，我们目送艺术家飞向了宇宙。"
        else:
            bot_state["active_choice_event"] = active_event 
            await matcher.finish("那可不是正确的选项哦！请选择【给我材料】或者【让他试试】！")
            return
            
    # 3. 广播最终结果
    final_broadcast = f"🔔 战场抉择：{user_nickname}做出了决定！ 🔔\n\n{response_text}"
    bot_state["vault_event_timeline"].append(timeline_entry)
    
    try:
        for group_id in GROUPS_FOR_BROADCAST:
            await bot.send_group_msg(group_id=int(group_id), message=final_broadcast)
            await asyncio.sleep(1)
    except Exception as e:
        print(f"[战场回应系统] 广播抉择结果失败: {e}")


# ---
# 多维度后台资产自动巡查系统
# ---
from nonebot_plugin_apscheduler import scheduler
from nonebot import get_bot
from common.config import MASTER_ID, GROUPS_FOR_BROADCAST
from nonebot.adapters.onebot.v11 import MessageSegment

# ---
# 后台管理 - 金库排行榜
# ---
set_vault_rank_matcher = on_command("设置金库排名", priority=2, block=True, permission=SUPERUSER)
set_vault_reward_matcher = on_command("设置排行奖励", priority=2, block=True, permission=SUPERUSER)

@set_vault_rank_matcher.handle()
async def _(event: PrivateMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    arg_text = args.extract_plain_text().strip()
    if not arg_text.isdigit():
        await matcher.finish("遵命，我的主人！\n请提供一个数字排名，例如：/设置金库排名 2")
        return
    
    rank_to_set = int(arg_text)
    if rank_to_set <= 0:
        await matcher.finish("遵命，我的主人！\n排名必须是大于0的数字哦。")
        return

    leaderboard_data = get_or_set_leaderboard_data()
    leaderboard_data['manual_rank_setting'] = rank_to_set
    
    db.table('server_stats').update(
        {'manual_rank_setting': rank_to_set},
        Query().id == 'vault_leaderboard'
    )
    main_group_codename = REAL_GROUPS_CONFIG[0]['codename'] if REAL_GROUPS_CONFIG else "我们的根据地"

    await matcher.finish(f"收到指令！年年已经将我们的根据地「{main_group_codename}」的本周目标排名设置为第 {rank_to_set} 名！")

@set_vault_reward_matcher.handle()
async def _(event: PrivateMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    params = args.extract_plain_text().strip().split()
    if len(params) != 3:
        await matcher.finish("遵命，我的主人！指令格式不对哦！\n格式：/设置排行奖励 [排名] [类型] [内容]\n例如：/设置排行奖励 1 fish 5000\n类型可以是 fish 或 item。")
        return
    
    rank, r_type, r_content = params
    if not rank.isdigit():
        await matcher.finish("排名必须是数字哦！")
        return
        
    rank = int(rank)
    if r_type not in ['fish', 'item']:
        await matcher.finish("奖励类型只能是 fish 或 item 哦！")
        return

    leaderboard_data = get_or_set_leaderboard_data()
    rewards = leaderboard_data.get('rewards', {})
    rewards[rank] = {"type": r_type, "content": r_content}
    
    db.table('server_stats').update(
        {'rewards': rewards},
        Query().id == 'vault_leaderboard'
    )
    await matcher.finish(f"收到指令！年年已将排行榜第 {rank} 名的奖励更新为：\n类型: {r_type}\n内容: {r_content}")

async def _get_current_leaderboard(viewer_group_id: str):
    """
    【世界线演化系统版】
    不再进行实时模拟，只负责读取和组合已有的真实与虚拟数据。
    """
    leaderboard = []
    real_group_codenames = set()

    # 1. 获取所有真实群组的【实时】数据
    for group_config in REAL_GROUPS_CONFIG:
        group_id = group_config["group_id"]
        real_group_codenames.add(group_config["codename"])
        group_savings = get_total_bank_savings_for_group(group_id)
        leaderboard.append({
            "codename": group_config["codename"],
            "savings": group_savings,
            "is_real": True,
            "is_viewer": group_id == viewer_group_id,
            "change": 0,
            "description": group_config.get("description", "一个充满奇迹的世界...")
        })

    # 2. 获取所有虚拟群组的【已演化】数据
    leaderboard_data = get_or_set_leaderboard_data()
    fake_groups_data = leaderboard_data.get('fake_groups_data', {})

   # 创建一个从代号到配置的映射，方便快速查找描述
    fake_config_map = {cfg['codename']: cfg for cfg in FAKE_GROUPS_CONFIG}

    for codename, data in fake_groups_data.items():
        if codename not in real_group_codenames:
            # 从映射中获取该虚拟服务器的描述
            config = fake_config_map.get(codename, {})
            description = config.get("description", "一个遥远而神秘的世界...")

            leaderboard.append({
                "codename": codename,
                "savings": data.get('savings', 0),
                "is_real": False,
                "is_viewer": False,
                "change": data.get('last_change', 0), 
                "description": description 
            })



    # 3. 最终排序
    leaderboard.sort(key=lambda x: x['savings'], reverse=True)

    return leaderboard

vault_leaderboard_matcher = on_command("金库排行", aliases={"金库榜", "服务器排行"}, priority=5, block=True)

@vault_leaderboard_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher): 
    real_group_id = str(event.group_id)

    await matcher.send("“呜哇！要、要看那个吗？好吧...”\n（年年紧张地搓了搓小手，然后鬼鬼祟祟地从床底下拖出一个闪着雪花屏的、看起来很古老的终端机。）\n“这可是我偷偷连接‘时空管理局’数据库的唯一渠道...噓！千万别告诉别人哦！正在...正在努力破译其他世界的金库数据...滋滋...”")

    leaderboard = await _get_current_leaderboard(real_group_id)

    await asyncio.sleep(random.uniform(1.0, 2.5))

    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年观测员",  # 消息中显示的名字
                "uin": bot.self_id,    # 机器人的QQ号
                "content": Message(content), # 使用Message对象确保格式正确
            },
        }

    # 初始化一个节点列表
    forward_nodes = []

    # 节点1: 标题和引言
    header_text = (
        "🏆 年年的跨时空小鱼干储量观测报告 🏆\n"
        "--------------------\n"
        "“哼哼，这些就是我观测到的其他世界的金库啦！你看你看，有些家伙真的好有钱...我们也得加油才行！”\n"
        "结算时间：每周日晚22:00"
    )
    forward_nodes.append(create_node(header_text))

    # 节点2: 排行榜主体
    leaderboard_text = ""
    our_rank = -1
    our_savings = 0
    rival_codename = ""
    rival_savings = 0

    for i, data in enumerate(leaderboard):
        if data['is_viewer']:
            our_rank = i + 1
            our_savings = data['savings']
            if i > 0:
                rival_data = leaderboard[i-1]
                rival_codename = rival_data['codename']
                rival_savings = rival_data['savings']

    # 只在文本中显示前10名
    for i, data in enumerate(leaderboard[:10]):
        rank = i + 1
        codename = data['codename']
        savings = data['savings']
        is_viewer = data['is_viewer']
        is_real_in_backend = data['is_real']
        change = data['change']
        description = data.get("description", "这个世界充满了未知...") # 获取描述

        rank_icon = {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, f"  {rank}.")
        change_str = ""
        if not is_real_in_backend and change != 0:
            if change > 10000: change_str = f" (↑{change} 😱)"
            elif change > 0: change_str = f" (↑{change} 😊)"
            elif change < -10000: change_str = f" (↓{abs(change)} 😲)"
            elif change < 0: change_str = f" (↓{abs(change)} 😟)"
        
        # 排版将条目拆分为多行，避免手机端换行错乱
        line_block = f"{rank_icon} {codename}\n"
        line_block += f"    └ 资产: {savings} 条{change_str}\n"
        line_block += f"    └ 描述: {description}\n"

        if is_viewer:
            # 高亮当前群组。
            line_block = f"▶️ {line_block.strip()}\n    └ [我们在这里！加油呀！]\n"
        
        leaderboard_text += line_block
    forward_nodes.append(create_node(leaderboard_text.strip()))

    # 节点3: 竞争情报分析
    competition_section = "🎯 竞争情报分析 🎯\n"
    if our_rank > 1:
        difference = rival_savings - our_savings
        competition_section += f"我们下一个目标是：【{rival_codename}】！\n"
        competition_section += f"距离超越他们，我们仅差【{difference}】条小鱼干！\n"
        competition_section += "同志们，为了荣耀，冲锋！"
    elif our_rank == 1:
        competition_section += "我们已经是第一名啦！太棒了！\n"
        competition_section += "接下来我们的任务，就是守住这份荣耀，不能让后面的家伙追上来哦！"
    else:
        competition_section = "“咦...年年好像找不到我们的坐标...这个终端机有时不太稳定呢...”"
    forward_nodes.append(create_node(competition_section))

    # 节点4: 结语
    footer_text = "“看到了吗！我们现在的位置！只要再努力一点点，就能拿到第一名的奖励啦！为了更多的小鱼干和年年的笑脸，一起奋斗吧！喵呜~！”"
    forward_nodes.append(create_node(footer_text))

    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except ActionFailed as e:
        # 如果发送失败（例如bot不是管理员），则降级为发送普通文本
        await matcher.send("呜...年年想把报告打包发给你，但是失败了...只好这样发给你啦！")
        fallback_text = f"{header_text}\n--------------------\n{leaderboard_text.strip()}\n--------------------\n{competition_section}\n--------------------\n{footer_text}"
        await matcher.send(fallback_text)


@scheduler.scheduled_job("cron", day_of_week='sun', hour=22, minute=0, id="settle_weekly_leaderboard")
async def settle_weekly_leaderboard():
    """
    增每周日晚22点结算金库排行榜，并为前三名发放奖励。
    """
    bot = get_bot()
    if not GROUPS_FOR_BROADCAST:
        print("[金库排行系统] 未配置广播群组，跳过每周结算。")
        return

    real_group_id = GROUPS_FOR_BROADCAST[0] # 使用广播群配置中的第一个群作为主群。
    
    print("[金库排行系统] 开始进行每周金库排行榜结算...")
    
    leaderboard = await _get_current_leaderboard(real_group_id)
    
    # 构建最终公告
    announcement = "💌 一封来自年年的时空信件 💌\n"
    announcement += "--------------------\n"
    announcement += f"“嗨！这里是年年！本周的跨时空金库观测周期结束啦，我把最终的排名小心翼翼地记录下来了哦！”\n\n"
    
    real_group_rank = -1
    for i, data in enumerate(leaderboard):
        if data['is_real']:
            real_group_rank = i + 1
            break
            
    # 当前群进入前三时发放奖励。
    reward_text = ""
    if 1 <= real_group_rank <= 3:
        reward_info = await apply_leaderboard_rewards(real_group_id, real_group_rank, bot)
        if reward_info:
            reward_content = reward_info.get('content')
            if reward_info.get('type') == 'fish':
                reward_text = (
                    f"🎉 太棒啦！我们取得了第【{real_group_rank}】名的好成绩！🎉\n"
                    f"“我就知道！你们是最棒的！”（年年开心地跳了起来，使劲地摇着尾巴）\n"
                    f"“作为奖励，时空管理局给我们的世界线发放了特别奖金！我已经把每人【{reward_content}】条小鱼干的奖励，偷偷塞进你们每个人的银行账户里啦！快去看看吧！”"
                )
            # 未来可扩展道具
            # elif reward_info.get('type') == 'item':
            # reward_text = f"..."
    
    if reward_text:
        announcement += f"\n{reward_text}\n"
    else:
        announcement += ("“呜...这周我们差一点点就上榜了...”\n（年年看起来有点失落，但很快又重新振作起来，用力地挥了挥小拳头）\n"
                         "“不过没关系！我知道大家都已经很努力了！下周我们再一起加油，把属于我们的荣耀和奖励都抢回来！”\n")
        
    announcement += "--------------------\n"
    announcement += "【本周最终榜单TOP5】\n"
    
    for i, data in enumerate(leaderboard[:5]):
        rank = i + 1
        codename = data['codename']
        savings = data['savings']
        rank_icon = {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, f"  {rank}.")
        line = f"{rank_icon} {codename}: {savings} 条"
        
        # 年年的吐槽和点评
        if codename == "深渊之眼":
            line += " (……这个世界好奇怪，每次观测都让我背后发凉...)\n"
        elif codename == "潮汐王座":
            line += " (哼，一群骑着鲨鱼的家伙，有什么了不起的！)\n"
        elif data['is_real']:
            line += " (是我们！是我们！)\n"
        else:
            line += "\n"

        if data['is_real']:
            line = f"▶️ {line.strip()} ◀️\n"
        announcement += line
        
    announcement += "--------------------\n"
    announcement += "“新的一周已经开始啦！让我们一起为了更多的小鱼干，向着更高的排名冲刺吧！年年会一直在这里为大家加油的！”"

    # 向所有配置的群组广播结算结果
    try:
        for group_id in GROUPS_FOR_BROADCAST:
            await bot.send_group_msg(group_id=int(group_id), message=announcement)
            await asyncio.sleep(1)
        print("[金库排行系统] 每周结算公告已成功广播。")
    except Exception as e:
        print(f"[金库排行系统] 广播结算公告失败: {e}")


@scheduler.scheduled_job("cron", hour="*", id="evolve_fake_groups_world_line")
async def evolve_fake_groups_world_line():
    """
    【世界线演化系统】
    每小时在后台静默运行，用于模拟虚拟服务器的资产自然增长/减少。
    """
    print("[世界线演化系统] 开始执行每小时的虚拟世界资产演化...")

    leaderboard_data = get_or_set_leaderboard_data()
    fake_groups_data = leaderboard_data.get('fake_groups_data', {})

    # 获取 FAKE_GROUPS_CONFIG 以便访问 archetype 和 base_rate
    from common.config import FAKE_GROUPS_CONFIG
    config_map = {cfg['codename']: cfg for cfg in FAKE_GROUPS_CONFIG}

    for codename, data in fake_groups_data.items():
        old_savings = data.get('savings', 0)
        if old_savings <= 0: # 如果一个服务器已经“死服”，则跳过
            continue

        config = config_map.get(codename)
        if not config:
            continue

        archetype = config.get('archetype', 'stagnant')
        base_rate = config.get('base_rate', 0.0001)

# 根据性格计算变化量
        change = 0
        percentage_change = 0
        base_activity = 0

        if archetype == 'stable_growth':
            # 稳定的宏观增长 + 随财富规模缩放的日常活跃 + 低概率的稳健大户存款
            random_factor = random.uniform(0.8, 1.2)
            percentage_change = int(old_savings * base_rate * random_factor)
            
            # 模拟大众玩家，波动范围为总资产的-1.5%到+2%
            base_activity = random.randint(int(-0.015 * old_savings), int(0.02 * old_savings))
            
            # 10%的概率出现一位“稳健的富豪”，进行一次总资产5%-10%的大额存款
            if random.random() < 0.15:
                whale_amount = int(old_savings * random.uniform(0.05, 0.1))
                if random.random() < 0.66:
                    base_activity += whale_amount # 大户存款
                else:
                    base_activity -= whale_amount # 大户撤资，触发负面大事件
            
            change = percentage_change + base_activity

        elif archetype == 'aggressive_investor':
            # 极不稳定的宏观经济 + 极度活跃的赌徒 + 高概率的疯狂巨鲸
            if random.random() < 0.2:
                random_factor = random.uniform(-20.0, 50.0)
            else:
                random_factor = random.uniform(-0.5, 1.5)
            percentage_change = int(old_savings * base_rate * random_factor)
            
            # 模拟“赌徒”玩家们，波动范围为总资产的-5%到+5%
            base_activity = random.randint(int(-0.05 * old_savings), int(0.05 * old_savings))

            # 40%的超高概率触发“疯狂的巨鲸”事件
            if random.random() < 0.4:
                # 巨鲸的一次操作，可能是总资产15%到30%的巨额存款或提款！
                whale_action_amount = int(old_savings * random.uniform(0.15, 0.30))
                # 随机决定是存款还是提款
                whale_action = random.choice([whale_action_amount, -whale_action_amount])
                base_activity += whale_action
            
            change = percentage_change + base_activity

        elif archetype == 'stagnant':
            # 低活跃模式：长时间保持不变，偶尔小幅波动。
            if random.random() < 0.8:
                change = 0
            else:
                change = random.randint(-1000, 1500)

        elif archetype == 'dark_horse':
            # 强劲的宏观增长 + 随财富规模缩放的、持续正向的新用户流入
            random_factor = random.uniform(1.0, 1.5)
            percentage_change = int(old_savings * base_rate * random_factor)

            # 按配置的增长率更新虚拟金库。
            base_activity = random.randint(int(0.005 * old_savings), int(0.015 * old_savings))
            
            # 每小时有15%的概率，一个“大金主”会撤资，导致资产减少
            if random.random() < 0.15: # 15%的概率触发
                # 撤资金额为总资产的 5% 到 10%，这是一个沉重的打击
                withdrawal_amount = int(old_savings * random.uniform(0.05, 0.10))
                
                # 最终变化 = (正常增长) - (资本退潮)
                # 这可能导致当小时的总资产净减少
                change = percentage_change + base_activity - withdrawal_amount
                print(f"[世界线演化|黑马] {codename} 遭遇资本退潮，资产减少 {withdrawal_amount}！")
            else:
                # 其余 85% 的情况下正常增长
                change = percentage_change + base_activity

        # 计算新存款并更新
        new_savings = old_savings + change
        data['savings'] = max(0, new_savings) # 确保不会变为负数
        data['last_change'] = change # 记录本次演化的变化量

    # 将演化后的新数据一次性写回数据库
    db.table('server_stats').update(
        {'fake_groups_data': fake_groups_data},
        Query().id == 'vault_leaderboard'
    )
    print(f"[世界线演化系统] {len(fake_groups_data)}个虚拟世界的资产已演化完毕。")


# ---
# 后台管理手动调整虚拟服务器资产 - 主人专用
# ---
adjust_fake_savings_matcher = on_command("调整虚拟金库", aliases={"set_fake_savings"}, priority=2, block=True, permission=SUPERUSER)

@adjust_fake_savings_matcher.handle()
async def _(event: PrivateMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    """
    处理主人手动调整虚拟服务器金库的指令。
    私聊使用，格式: /调整虚拟金库 [服务器代号] [数额]
    """
    params = args.extract_plain_text().strip().split()
    if len(params) != 2:
        # 获取所有虚拟服务器的代号以供提示
        from common.config import FAKE_GROUPS_CONFIG
        available_codenames = ", ".join([cfg['codename'] for cfg in FAKE_GROUPS_CONFIG])
        await matcher.finish(
            "遵命，我的主人！指令格式不对哦。\n"
            "请在与我私聊时使用：\n/调整虚拟金库 [服务器代号] [数额]\n"
            f"例如：/调整虚拟金库 深渊之眼 5000000\n\n"
            f"可用的虚拟服务器代号有：{available_codenames}"
        )
        return
        
    target_codename, amount_str = params[0], params[1]

    if not amount_str.isdigit():
        await matcher.finish("主人，您输入的数额必须是纯数字哦！")
        return
        
    new_amount = int(amount_str)

    # 1. 加载排行榜数据
    leaderboard_data = get_or_set_leaderboard_data()
    fake_groups_data = leaderboard_data.get('fake_groups_data', {})

    # 2. 检查代号是否存在
    if target_codename not in fake_groups_data:
        await matcher.finish(f"主人，我没找到代号为「{target_codename}」的虚拟世界线...是不是名字写错啦？")
        return
        
    # 3. 更新存款
    old_amount = fake_groups_data[target_codename].get('savings', 0)
    fake_groups_data[target_codename]['savings'] = new_amount
    # (可选) 重置上次变化量，让其看起来更自然
    fake_groups_data[target_codename]['last_change'] = 0 

    # 4. 将更新后的数据写回数据库
    db.table('server_stats').update(
        {'fake_groups_data': fake_groups_data},
        Query().id == 'vault_leaderboard'
    )

    await matcher.finish(
        f"收到您的指令！\n"
        f"虚拟世界「{target_codename}」的资产已被成功调整。\n"
        f"旧资产: {old_amount} 条小鱼干\n"
        f"新资产: {new_amount} 条小鱼干"
    )
