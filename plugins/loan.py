import time
import datetime
import random
import asyncio
from nonebot import on_command, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment
from nonebot_plugin_apscheduler import scheduler

from common.data_manager import get_or_create_user, db, User, update_user_assets_hybrid, update_user_and_vault, get_all_users_data, get_group_blessing_effect, player_locks
from common.config import bot_state, save_bot_state, adjust_niannian_vault, GROUPS_FOR_BROADCAST
from .achievements import grant_achievement 
from common.data_manager import log_item_stats, produce_item, consume_item

# 贷款系统配置

LOAN_OPTIONS = {
    "1": {
        "name": "应急口粮", "principal": 100, "interest_rate": 0.20, "duration_days": 3,
        "requirement_favor": 0, "description": "利息20%, 3天内还清。江湖救急，解你燃眉之急！"
    },
    "2": {
        "name": "伙伴的信赖", "principal": 500, "interest_rate": 0.30, "duration_days": 7,
        "requirement_favor": 100, "description": "利息30%, 7天内还清。只有值得信赖的伙伴才能借到哦！" # 对应：看在食物的份上
    },
    "3": {
        "name": "小小的投资", "principal": 1000, "interest_rate": 0.25, "duration_days": 14,
        "requirement_favor": 300, "description": "利息25%, 14天内还清。一笔稳健的投资，为了我们更好的未来！" # 对应：勉强让你顺毛
    },
    "4": {
        "name": "魔鬼的诱惑", "principal": 2000, "interest_rate": 0.50, "duration_days": 5,
        "requirement_favor": -50, "is_trap": True, "description": "利息50%... 5天内还清，你敢借吗？哼，堕落的家伙有特别优待哦。" # 对应：有点生气
    },
    "5": {
        "name": "天使的馈赠", "principal": 300, "interest_rate": 0.10, "duration_days": 10,
        "requirement_favor": 500, "description": "利息10%, 10天内还清。这是给年年最最最喜欢的人的特别奖励！" # 对应：允许触碰耳朵
    },
    "6": {
        "name": "年年的私房钱", "principal": 3000, "interest_rate": 0.08, "duration_days": 20,
        "requirement_favor": 800, "description": "利息仅8%, 20天内还清。哼...看在你对我这么好的份上，就把我藏起来的私房钱借你一点...利息超低的！你可别告诉别人哦！" # 对应：划入领地
    },
    "7": {
        "name": "家人的证明", "principal": 5000, "interest_rate": 0.01, "duration_days": 30,
        "requirement_favor": 1501, "one_time": True, 
        "description": "【一次性契约】利息1%！30天内还。你、你已经是年年最重要的人了...所以...这些你先拿去用吧！利、利息只是象征性收一点点！但、但是一定要还哦，这可是我们的约定！" # 对应：不再害怕的避风港
    },
    "8": {
        "name": "深渊的呼唤", "principal": 4000, "interest_rate": 0.75, "duration_days": 4,
        "requirement_favor": -300, "is_trap": True, "description": "利息75%, 4天内还清。哟，看来你已经很讨厌我了嘛...正好，我这有笔“好买卖”，想不想尝尝在刀尖上跳舞的滋味喵？" # 对应：超记仇状态
    },
    "9": {
        "name": "灵魂的契约", "principal": 6000, "interest_rate": 1.00, "duration_days": 3,
        "requirement_favor": -800, "is_trap": True, "description": "利息100%, 3天内还清。已经不在乎利息了吗？很好...那就签下这份契约吧，把你的灵魂抵押给我，换取这短暂的财富。嘻嘻..." # 对应：炸毛警告
    },
    "10": {
        "name": "地狱直通车", "principal": 9999, "interest_rate": 2.00, "duration_days": 1,
        "requirement_favor": -3000, "is_trap": True, "description": "利息200%, 1天内还清。恭喜你，已经成为了年年最最最讨厌的人！这是为你准备的单程票，终点是地狱。敢上车吗，无可救药的家伙？" # 对应：绝对拉黑
    },
    "11": {
        "name": "家人的小金库", "principal": 3000, "interest_rate": 0, "duration_days": 30,
        "requirement_favor": 1801, "rebate_rate": 0.20, "one_time": True, 
        "description": "【一次性福利/无需利息】30天内还。哼...这笔钱你先拿去应急，只要还八成就行啦！这可是...我们之间的小秘密哦！" # 对应：命定之选
     },
    "12": {
        "name": "无条件的信任", "principal": 5000, "interest_rate": 0, "duration_days": 45,
        "requirement_favor": 2501, "rebate_rate": 0.50, "one_time": True,
        "description": "【一次性福利/无需利息】45天内还。我们之间还需要谈钱吗？真是的...拿去吧，只要还一半就行了。剩下的...就当年年送你的礼物！" # 对应：无条件偏爱
    },
    "13": {
        "name": "家人的守护", "principal": 8000, "interest_rate": 0, "duration_days": 60,
        "requirement_favor": 3501, "rebate_rate": 0.70, "one_time": True,
        "description": "【一次性福利/无需利息】60天内还。你的事就是年年的事！别担心，这些钱你随便用，只要还三成意思一下就好。有我在这里，不会让你有困难的！" # 对应：绝对占有
    },
    "14": {
        "name": "年年的赠礼", "principal": 10000, "interest_rate": 0, "duration_days": 999,
        "requirement_favor": 5001, "rebate_rate": 1.00, "one_time": True,
        "description": "【终极福利/无需偿还】...还款期限？那种东西不重要啦！这些钱，就是年年送给你的！不许拒绝！因为...我们是家人，对吧？" # 对应：永不分离的约定
    }
}

# 多样化文本库
TEXT_VARIANTS = {
    "loan_menu_header": [
        "哼，想借钱？年年这里的利滚利服务，要不要试试？",
        "哟，手头紧了？看看年年我为你准备的这些“爱心”贷款吧！",
        "急用钱？没问题！只要你还得起，年年什么都敢借给你！"
    ],
    "defaulted_user_refusal": [
        "年年已经不信任你了，你这个老赖！我是不会再借给你一分钱的！",
        "黑名单上的人还想借钱？快从年年我的眼前消失！",
        "哼，你的信用已经破产了！别想再从我这里拿走任何东西！"
    ],
    "existing_loan_reminder": [
        "你还有一笔【{total_due}】小鱼干的贷款没还呢！请在【{due_date}】前使用 `/还款` 命令还清！",
        "贪心可不行哦！先把欠我的【{total_due}】条小鱼干在【{due_date}】前还了再说！",
        "想借新的？先把旧账结清！你那【{total_due}】条小鱼干的账单还挂着呢，到期日【{due_date}】！"
    ],
    "loan_success": [
        "哼，借给你【{principal}】条小鱼干也不是不行...契约成立！\n你必须在【{due_date_str}】之前连本带利还清【{total_due}】条！不然...后果自负！",
        "拿去吧，【{principal}】条小鱼干！记住，天下没有免费的午餐，【{due_date_str}】前把【{total_due}】条还回来，不然就等着被年年挂在墙上吧！",
        "交易愉快！这是你的【{principal}】条小鱼干。别忘了【{due_date_str}】是你的还款日，总共【{total_due}】条，少一条都不行！"
    ],
    "no_debt_repay": [
        "你没有欠我钱呀，真是个好孩子！",
        "查过啦，你账目清白，没有欠年年一分钱哦！",
        "想还钱？可你根本没借过呀！真是个奇怪的家伙。"
    ],
    "repay_insufficient_funds": [
        "你的小鱼干不够还债哦！你还差 {diff} 条呢。",
        "哼，就这点钱也想还债？还差了整整 {diff} 条呢！快去多赚点再来！",
        "不够，不够，完全不够！还清债务需要的小鱼干还差 {diff} 条呢！"
    ],
    "repay_success": [
        "不错嘛，还挺讲信用的。年年对你稍微改观了一点哦！\n（你成功偿还了 {total_due} 条小鱼干）",
        "哼，算你识相！这次就放过你啦。\n（你成功偿还了 {total_due} 条小鱼干）",
        "还清了就好。记住，和年年做生意，信用是最重要的！\n（你成功偿还了 {total_due} 条小鱼干）"
    ],
    "default_broadcast": [
        "【📢 年年催债公告 📢】\n那个叫「{nickname}」的家伙，欠本猫娘的【{total_due}】条小鱼干到现在还没还！\n从今天起，他被列入年年的永久黑名单了！哼！大家可别学他！",
        "【🚨 年年全境通缉令 🚨】\n注意注意！「{nickname}」欠债不还，金额高达【{total_due}】条小鱼干！现已成为失信人员！谁看到他，记得提醒他还钱！",
        "【😿 年年的伤心广播 😿】\n我那么信任「{nickname}」，他却欠了【{total_due}】条小鱼干跑路了...年年好伤心，以后再也不相信他了！"
    ],
    "default_broadcast_collection": {
        "success": [
            "【🚨紧急催收通告🚨】\n「{nickname}」欠钱不还，已被年年当场抓获！催债猫队已上门强制没收了【{penalty_fee}】条小鱼干作为滞纳金！看你下次还敢不敢！",
            "【😼催收战报😼】\n面对「{nickname}」这个老赖，年年派出的催债猫队展现了惊人的战斗力，成功从他口袋里搜刮出【{penalty_fee}】条小鱼干！哼，别想赖掉我的钱！"
    ],
        "failure": [
            "【🚨催收失败通告🚨】\n年年的催债猫队气冲冲地把「{nickname}」翻了个底朝天，结果发现他兜比脸还干净，一分钱都没收到！真是个彻头彻尾的穷光蛋！虽然没收到钱，但他依然是黑名单！",
            "【😿猫队空手而归😿】\n气死我了！那个叫「{nickname}」的家伙，不仅欠钱不还，还是个穷鬼！催债猫队上门后发现他一贫如洗，最终只收获了一口袋的空气！哼，就算这样，也别想再从我这借走一分钱！"
    ]
}
}


loan_matcher = on_command("借钱", aliases={"贷款"}, priority=5, block=True)

@loan_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)

    # 放款前检查主动违约状态。
    if await check_and_process_default(user_id, bot):
        await matcher.finish("（年年刚处理完你的违约事件，你现在暂时无法借钱。）")
        return

    user = get_or_create_user(user_id)
    debt_info = user.get('debt_info', {})
    arg = args.extract_plain_text().strip()

    # 检查用户是否已有未还清的贷款
    # 【第一步，优先】检查是否已违约（在黑名单上）
    if debt_info.get('is_defaulted', False):
         await matcher.finish(random.choice(TEXT_VARIANTS["defaulted_user_refusal"]))
         return

    # 【第二步】如果没有违约，再检查是否已有未还清的贷款
    if debt_info.get('principal', 0) > 0:
        # 如果用户想看菜单 (没有输入参数)，就提醒他还款
        if not arg:
            due_date = datetime.datetime.fromtimestamp(debt_info['due_date']).strftime("%Y-%m-%d")
            total_due = debt_info['principal'] + debt_info['interest']
            msg = random.choice(TEXT_VARIANTS["existing_loan_reminder"]).format(total_due=total_due, due_date=due_date)
            await matcher.finish(msg)
            return
        # 如果用户想借新的，也要提醒他还款
        else:
            await matcher.finish("贪心可不行哦！请先使用 `/还款` 命令还清当前的债务！")
            return

    if not arg:
        # 显示可借贷列表
        favor = user.get('favorability', 0)
        one_time_loans_taken = user.get('one_time_loans_taken', []) 
        
        forward_nodes = []
        def create_node(content: str) -> dict:
            return {
                "type": "node",
                "data": {"name": "年年钱庄", "uin": bot.self_id, "content": content}
            }

        header = random.choice(TEXT_VARIANTS["loan_menu_header"])
        forward_nodes.append(create_node(header))

        available_loans = False
        menu_content = "💰 【年年钱庄 - 专属贷款项目】 💰\n--------------------\n"
        
        for key, opt in LOAN_OPTIONS.items():
            # 检查一次性贷款是否已被申请
            if opt.get("one_time", False) and key in one_time_loans_taken:
                continue # 如果是，则跳过此选项，不显示

            is_trap = opt.get('is_trap', False)
            if (is_trap and favor <= opt['requirement_favor']) or (not is_trap and favor >= opt['requirement_favor']):
                 menu_content += f"【选项 {key}】: {opt['name']}\n"
                 menu_content += f"   - 额度: {opt['principal']} 条小鱼干\n"
                 menu_content += f"   - 说明: {opt['description']}\n\n"
                 available_loans = True
                 
        if not available_loans:
             menu_content += "哼，看来年年这里没有适合你的贷款选项哦，回去多种点小鱼干再来吧！\n"
             
        menu_content += "--------------------\n看中了就使用 `/借钱 [选项]` 来找我签约！想好了哦，欠本猫娘的钱不还，后果可是很严重的！"
        
        forward_nodes.append(create_node(menu_content))
        
        try:
            await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
        except Exception as e:
            print(f"[贷款系统] 发送合并转发失败: {e}")
            await matcher.finish("呜... 年年钱庄的账本太厚了发不出来，请联系主人检查一下网络状况喵！")
            
        await matcher.finish()    
    # 处理借贷请求
    if arg in LOAN_OPTIONS:
        option = LOAN_OPTIONS[arg]
        favor = user.get('favorability', 0)
        
        # 再次校验资格
        is_trap = option.get('is_trap', False)
        if not ((is_trap and favor <= option['requirement_favor']) or (not is_trap and favor >= option['requirement_favor'])):
            await matcher.finish("哼，你的条件还不满足借这笔钱的要求哦！别痴心妄想了！")
            return

        # 检查一次性贷款申请资格
        one_time_loans_taken = user.get('one_time_loans_taken', [])
        if option.get("one_time", False) and arg in one_time_loans_taken:
            await matcher.finish("哼，这个特殊的福利机会只有一次哦，你已经享受过啦！不能太贪心喵！")
            return
            
        principal = option['principal']
        interest_multiplier = float(get_group_blessing_effect(
            str(event.group_id), "loan_interest_multiplier", 1.0
        ))
        interest = int(principal * option['interest_rate'] * interest_multiplier)

        # 处理本金减免
        rebate_rate = option.get('rebate_rate', 0)
        actual_principal_due = int(principal * (1 - rebate_rate))

        # 总计应还款额 = 实际应还本金 + 利息
        total_due = actual_principal_due + interest
        due_date_ts = time.time() + (option['duration_days'] * 86400)

        # 【补上】如果是一次性贷款，记录下来
        if option.get("one_time", False):
            one_time_loans_taken.append(arg)


    # 联动核心：检查年年存钱罐是否有足够的钱放贷
        current_piggy_bank = bot_state.get("niannian_piggy_bank", 0)
        if current_piggy_bank < principal:
            await matcher.finish(
                "“呜...”\n"
                "（年年红着脸，抱着倒空了的小猪存钱罐用力晃了晃，里面只传来几声可怜的脆响）\n"
                f"“对、对不起啦！年年现在没钱了...小金库里实在凑不出【{principal}】条小鱼干借给你。你、你先去赚点钱给年年存进来好不好？”"
            )
            return

# 扣除存钱罐金额并持久化保存
        # 区分需要回收的本金和福利补贴。
        subsidy_amount = principal - actual_principal_due
        source_changes = {"外借本金": -actual_principal_due}
        if subsidy_amount > 0:
            source_changes["福利补贴支出"] = -subsidy_amount
        # ---
        # 更新用户数据
        # 将贷款直接存入银行
        user['bank_savings'] = user.get('bank_savings', {'balance': 0, 'last_interest_date': '1970-01-01'})
        new_bank_balance = user['bank_savings']['balance'] + principal
        user['bank_savings']['balance'] = new_bank_balance


        new_debt_info = {
            "principal": actual_principal_due, 
            "interest": interest, 
            "due_date": due_date_ts, 
            "borrow_date_ts": time.time(), 
            "is_defaulted": False,
            "original_principal": principal # 记录原始借款额，用于显示
        }
        update_user_and_vault(user_id, {
            'bank_savings': user['bank_savings'], # 更新银行存款
            'debt_info': new_debt_info,
            'one_time_loans_taken': one_time_loans_taken # 把更新后的列表存回去
        }, -principal, source_changes)
        produce_item("小鱼干", principal) # 记录的是实际到手的本金

        # 授予“紧急援助”成就
        await grant_achievement(bot, event, user_id, "紧急援助")

        due_date_str = datetime.datetime.fromtimestamp(due_date_ts).strftime("%Y-%m-%d")
        msg = (
            f"哼，借给你【{principal}】条小鱼干也不是不行...契约成立！\n"
            f"资金已直接存入你的「年年银行」账户，请注意查收！\n"
            f"你必须在【{due_date_str}】之前连本带利还清【{total_due}】条！不然...后果自负！"
        )
        await matcher.finish(msg)

    else:
        await matcher.finish("没有这个选项哦，看清楚再选！你这家伙，眼神不好吗？")


async def check_and_process_default(user_id: str, bot: Bot) -> bool:
    """
    检查并处理单个用户的违约情况。
    如果用户违约，则执行资产清算和广播。
    返回 True 如果处理了违约，否则返回 False。
    """
    user = get_or_create_user(user_id)
    debt_info = user.get('debt_info', {})
    current_time = time.time()

    # 条件：有欠款 & 尚未被标记为违约 & 已到期
    if not (debt_info.get('principal', 0) > 0 and not debt_info.get('is_defaulted') and current_time > debt_info.get('due_date', 0)):
        return False

    # 开始处理违约
    print(f"[贷款系统] 检测到用户 {user_id} 已违约，开始处理...")
    total_due = debt_info['principal'] + debt_info['interest']
    
    # 从银行和口袋中强制划扣
    pocket_money = user.get('fish_count', 0)
    bank_balance = user.get('bank_savings', {}).get('balance', 0)
    total_assets = pocket_money + bank_balance

    collected_from_bank = min(total_due, bank_balance)
    remaining_due = total_due - collected_from_bank
    collected_from_pocket = min(remaining_due, pocket_money)
    
    total_collected = collected_from_bank + collected_from_pocket
    
    # 更新用户数据
    user['fish_count'] -= collected_from_pocket
    user['bank_savings']['balance'] -= collected_from_bank
    user['favorability'] -= 100 # 大幅降低好感度

# 记录消耗
    if total_collected > 0:
        sources = bot_state.get("niannian_piggy_bank_sources", {})
        
        # 收回款项先填补本金，超出部分计入催收收益。
        recovered_principal = min(total_collected, debt_info['principal'])
        recovered_penalty = total_collected - recovered_principal
        
        # 先抵消旧数据中为负数的放贷支出。
        if sources.get("放贷支出", 0) < 0:
            source_changes = {"放贷支出": recovered_principal}
        else:
            source_changes = {"外借本金": recovered_principal}
            
        if recovered_penalty > 0:
            source_changes["强制催收收益"] = recovered_penalty
        # ---
        consume_item("小鱼干", total_collected)
    
    # 构造通告
    try:
        user_info = await bot.get_stranger_info(user_id=int(user_id))
        nickname = user_info.get('nickname', user_id)
    except Exception:
        nickname = user_id

    # 判断是否还清
    if total_collected >= total_due:
        # 强制还清了，但仍要惩罚
        user['debt_info'] = {"principal": 0, "interest": 0, "due_date": 0.0, "is_defaulted": False}
        broadcast_msg = (
            f"【📢 年年强制催收公告 📢】\n"
            f"那个叫「{nickname}」的家伙，欠本猫娘的【{total_due}】条小鱼干到期未还！\n"
            f"催债猫队已从其银行和口袋中强制划扣了全部欠款！哼，虽然钱拿回来了，但信用已经没了！"
        )
    else:
        # 破产了，没还清
        user['debt_info']['is_defaulted'] = True
        broadcast_msg = (
            f"【🚨 年年全境通缉令 🚨】\n"
            f"注意！「{nickname}」欠债【{total_due}】条小鱼干，现已宣告破产！\n"
            f"催债猫队已将其所有资产（共{total_collected}条）全部查封，但仍未还清！\n"
            f"此人已被列入永久黑名单，大家以后要离这种老赖远一点！"
        )

    update_user_and_vault(user_id, {
        'fish_count': user['fish_count'],
        'bank_savings': user['bank_savings'],
        'debt_info': user['debt_info'],
        'favorability': user['favorability']
    }, total_collected, source_changes if total_collected > 0 else "强制催收收益")

    # 授予“老赖”成就
    try:
        from nonebot.adapters.onebot.v11.event import GroupMessageEvent
        from nonebot.adapters.onebot.v11.message import Message
        fake_event = GroupMessageEvent(
            time=int(time.time()), self_id=int(bot.self_id), post_type="message",
            message_type="group", sub_type="normal", user_id=int(user_id),
            group_id=int(GROUPS_FOR_BROADCAST[0]) if GROUPS_FOR_BROADCAST else 0,
            message=Message(), sender={'user_id': int(user_id), 'nickname': '违约用户'}, raw_message=""
        )
        await grant_achievement(bot, fake_event, user_id, "老赖")
    except Exception as e:
        print(f"为用户 {user_id} 授予'老赖'成就时失败: {e}")

    # 全群广播
    try:
        for group_id in GROUPS_FOR_BROADCAST:
            await bot.send_group_msg(group_id=int(group_id), message=broadcast_msg)
            await asyncio.sleep(1)
    except Exception as e:
        print(f"广播违约用户 {user_id} 失败: {e}")
        
    print(f"[贷款系统] 用户 {user_id} 违约处理完毕。")
    return True
# 还款指令
repay_matcher = on_command("还款", priority=5, block=True)
@repay_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)

    # 主动违约检查
    if await check_and_process_default(user_id, bot):
        await matcher.finish("（你的欠款已逾期，年年银行已自动为你处理了债务...现在无需手动还款。）")
        return

    user = get_or_create_user(user_id)
    debt_info = user.get('debt_info', {})

    # 如果原始本金为0，说明是赠礼，直接免除
    if debt_info.get('principal', 0) == 0 and debt_info.get('original_principal', 0) > 0:
        await matcher.finish("这笔钱是年年送给你的礼物，不需要还哦！快去好好使用吧！")
        return

    if debt_info.get('principal', 0) == 0:
        await matcher.finish(random.choice(TEXT_VARIANTS["no_debt_repay"]))
        return

    total_due = debt_info['principal'] + debt_info['interest']

    # 检查银行+口袋的总资产
    pocket_money = user.get('fish_count', 0)
    bank_balance = user.get('bank_savings', {}).get('balance', 0)
    total_assets = pocket_money + bank_balance

    if total_assets < total_due:
        diff = total_due - total_assets
        await matcher.finish(random.choice(TEXT_VARIANTS["repay_insufficient_funds"]).format(diff=diff))
        return
        
    # 还款奖励机制
    # 定义最短借款时间门槛为24小时（86400秒）
    MIN_LOAN_DURATION = 86400 
    
    # 获取借款时间戳，如果不存在则默认为0，以兼容旧数据
    borrow_time = debt_info.get('borrow_date_ts', 0)
    time_held = time.time() - borrow_time
    
    days_left = (debt_info['due_date'] - time.time()) / 86400
    original_interest = debt_info['interest']
    
    favor_bonus = 0
    interest_rebate = 0 # 利息返还金额
    repay_msg = ""

    # 检查借款时长是否满足门槛
    if time_held < MIN_LOAN_DURATION and borrow_time != 0:
        # 如果借款时间太短，则进入特殊处理逻辑
        favor_bonus = 1 # 仅给予1点基础信用分
        interest_rebate = 0 # 不返还任何利息
        repay_msg = (
            f"欸？你不是刚把这【{total_due}】条小鱼干借走吗？这么快就还回来了？\n"
            "（年年歪了歪头，有些困惑地看着你）\n"
            "“哼...虽然马上还钱是好事啦，但真正的‘信用’是需要时间来证明的哦！这次就先给你记上最基础的信用点吧！”\n"
            f"（成功偿还 {total_due} 条小鱼干，好感度+1）"
        )
      # 授予秒还款的专属成就
        await grant_achievement(bot, event, user_id, "拿小鱼干逗猫？！")
    else:
        # 【保留】如果借款时间足够长（或为旧的无记录数据），则沿用原有的奖励逻辑
        # 逻辑判断：根据剩余天数决定奖励等级
        if days_left >= 7: # 【超级模范】提前一周以上还款
            favor_bonus = 8
            interest_rebate = int(original_interest * 0.25) # 返还25%的利息
            repay_msg = (
                f"哇！这么快就还清了！你可真是个超级讲信用的好孩子！年年太开心了，决定给你打个折！\n"
                f"（成功偿还 {total_due} 条小鱼干，利息返还【{interest_rebate}】条，好感度+8）"
            )
        elif days_left >= 3: # 【优秀公民】提前3-7天还款
            favor_bonus = 5
            interest_rebate = int(original_interest * 0.10) # 返还10%的利息
            repay_msg = (
                f"哼，还款速度还挺快的嘛，值得表扬！诺，这是给你的奖励，利息就少收你一点啦！\n"
                f"（成功偿还 {total_due} 条小鱼干，利息返还【{interest_rebate}】条，好感度+5）"
            )
        else: # 【标准还款】按时还款
            favor_bonus = 2
            interest_rebate = 0
            base_msg = random.choice(TEXT_VARIANTS["repay_success"]).format(total_due=total_due)
            repay_msg = f"{base_msg}（好感度+{favor_bonus}）"


    # 执行还款，优先从银行扣除
    amount_to_pay = total_due

    from_bank = min(amount_to_pay, bank_balance)
    user['bank_savings']['balance'] -= from_bank
    amount_to_pay -= from_bank
    
    from_pocket = min(amount_to_pay, pocket_money)
    user['fish_count'] -= from_pocket

    # 加上利息返还
    user['fish_count'] += interest_rebate
    
# 记录消耗和产出
    consume_item("小鱼干", total_due)
    if interest_rebate > 0:
        produce_item("小鱼干", interest_rebate)

# 联动核心：将收回的借款放回存钱罐
    # 年年实际收到的金额是：应还总额减去她给予的利息减免
    actual_received = total_due - interest_rebate
    sources = bot_state.get("niannian_piggy_bank_sources", {})
    
    # 将回款分为本金回填和利息收益。
    recovered_principal = min(actual_received, debt_info['principal'])
    recovered_interest = actual_received - recovered_principal
    
    # 先处理旧版本的放贷支出记录。
    if sources.get("放贷支出", 0) < 0:
         source_changes = {"放贷支出": recovered_principal}
    else:
         source_changes = {"外借本金": recovered_principal}
         
    if recovered_interest > 0:
         source_changes["贷款利息收益"] = recovered_interest
    # ---
    # 清空债务信息
    cleared_debt_info = {"principal": 0, "interest": 0, "due_date": 0.0, "is_defaulted": False}
    new_favor = user['favorability'] + favor_bonus

    update_user_and_vault(user_id, {
        'fish_count': user['fish_count'],
        'bank_savings': user['bank_savings'],
        'debt_info': cleared_debt_info,
        'favorability': new_favor
    }, actual_received, source_changes)

    await grant_achievement(bot, event, user_id, "信用模范")
    await matcher.finish(repay_msg)


# 定时任务：每日检查违约用户
@scheduler.scheduled_job("cron", hour=4, minute=0, id="check_loan_defaults")
async def check_loan_defaults():
    print("[贷款系统] 开始每日例行违约检查...")
    try:
        bot = get_bot()
    except Exception as e:
        print(f"[贷款系统] [定时任务] 获取机器人实例失败: {e}")
        return
        
    all_users = get_all_users_data()

    for user_data in all_users:
        # 直接调用新的通用违约处理函数
        user_id = str(user_data['id'])
        # 定时任务不经过 NoneBot 事件前处理器，需要显式加入同一把玩家锁。
        async with player_locks[user_id]:
            await check_and_process_default(user_id, bot)
        await asyncio.sleep(2) # 防止短时间大量广播
    
    print("[贷款系统] 每日例行违约检查完成。")

