
import datetime
import time
from nonebot import get_bot, on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment

from common.data_manager import get_or_create_user, db, User, transfer_user_fish, get_group_blessing_effect
from plugins.achievements import grant_recorded_achievement

# 定义交易税率
TAX_RATE = 0.05 # 5%的交易税

transfer_matcher = on_command("转账", aliases={"transfer"}, priority=5, block=True)

@transfer_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    sender_id = str(event.user_id)
    
    # 1. 解析@的目标用户
    mentions = [msg.data['qq'] for msg in event.message if msg.type == 'at']
    if not mentions:
        await matcher.finish("你要转账给谁呀？请@一位你想转账的群友。")
        return
    recipient_id = mentions[0]

    if sender_id == recipient_id:
        await matcher.finish("不能给自己转账哦！")
        return

    # 2. 解析转账金额
    arg_text = args.extract_plain_text().strip()
    try:
        amount = int(arg_text)
        if amount <= 0:
            await matcher.finish("转账金额必须是正数哦！")
            return
    except ValueError:
        await matcher.finish("请输入一个有效的数字金额！格式：/转账 @用户 [金额]")
        return
        
    sender_data = get_or_create_user(sender_id)

# 防小号限制（设置好感度信任门槛）
    if sender_data.get('favorability', 0) < 100:
        await matcher.finish("年年警惕地挡在前面：“喵！你这个家伙，年年对你还不太熟呢，不能让你随便使用跨时空转账网络！先多陪年年聊聊天吧！”")
        return
    
# 3. 检查余额
    if sender_data['fish_count'] < amount:
        await matcher.finish(f"你的小鱼干不够哦，还差 {amount - sender_data['fish_count']} 条呢。")
        return
    
# 适配真实GDP的动态税率 (频次与金额双重判定)
    today_str = str(datetime.date.today())
    daily_transfers = sender_data.get('daily_transfers', {'date': '1970-01-01', 'targets': {}})

    if daily_transfers.get('date') != today_str:
        daily_transfers = {'date': today_str, 'targets': {}}

    # 现在不仅记录金额，还记录频次
    history_data = daily_transfers['targets'].get(recipient_id, {'amount': 0, 'count': 0})
    
    new_total_amount = history_data['amount'] + amount
    new_count = history_data['count'] + 1
    
    daily_transfers['targets'][recipient_id] = {'amount': new_total_amount, 'count': new_count}

    # 默认正常税率
    current_tax_rate = float(get_group_blessing_effect(
        str(event.group_id), "transfer_tax_rate", TAX_RATE
    ))
    niannian_dialogue = f"年年从里面悄悄拿走了 {int(amount * current_tax_rate)} 条作为手续费...嘿嘿~"

    # 判定 1：极度频繁的“蚂蚁搬家” (防小号每天清日常转账)
    if new_count >= 5:
        current_tax_rate = 0.30 # 30% 惩罚
        niannian_dialogue = f"（年年狐疑地盯着你们）今天这是第 {new_count} 次了吧？连买菜都没你们这么频繁的！年年怀疑你们在转移资产，这笔我要收重税哦！"
        
    # 判定 2：单日大额转移 (逼近或超过一件极品UR的价值)
    elif new_total_amount >= 5000:
        current_tax_rate = 0.20 # 20% 警戒
        niannian_dialogue = "喵？这么多小鱼干？！你把全部家当都给人啦？为了防止你被骗（其实是年年馋了），这笔巨款我要多抽一点保管费！"
        
    # 判定 3：中等额度频繁
    elif new_total_amount >= 1000 and new_count >= 3:
        current_tax_rate = 0.15 # 15% 怀疑
        niannian_dialogue = "盯——你们今天不仅转得多，次数也多。作为年年保密的封口费，手续费临时提高啦！"

    tax_amount = int(amount * current_tax_rate)
    received_amount = amount - tax_amount

# 缔结灵魂锁链
    soul_link_payload = {}
    if current_tax_rate >= 0.20:
        # 如果触发了惩罚税率，将发送方(小号)的灵魂绑定到接收方(大号)
        # 锁链持续 3 天 (3 * 86400秒)，只要继续异常转账，时间就会刷新
        soul_link_payload = {
            'soul_linked_to': recipient_id,
            'soul_link_expire_time': time.time() + 259200
        }

# 5. 执行转账 (同步更新 daily_transfers 字段和灵魂锁链)
    recipient_data = get_or_create_user(recipient_id)
    
    sender_update_payload = {
        'fish_count': sender_data['fish_count'] - amount,
        'daily_transfers': daily_transfers
    }
    # 将锁链信息合并进数据库更新载荷中
    sender_update_payload.update(soul_link_payload)

# 计算年年的实际“净利润”（假设年年只拿50%，剩下的50%是维持跨时空转账的“成本”被销毁了）
    piggy_profit = int(tax_amount * 0.5)
    transfer_user_fish(
        sender_id, recipient_id, amount, received_amount,
        {key: value for key, value in sender_update_payload.items() if key != 'fish_count'},
        piggy_profit, "转账手续费"
    )
    if amount >= 100 and current_tax_rate <= TAX_RATE:
        await grant_recorded_achievement(
            get_bot(),
            event,
            sender_id,
            "trade_first_normal_transfer",
            "分你一小袋",
            {
                "amount": amount,
                "recipient_id": recipient_id,
                "tax_rate": current_tax_rate,
            },
        )
    
    sender_name = event.sender.card or event.sender.nickname
    
# 根据手续费生成台词
    await matcher.send(
        f"“年年银行提醒您：”\n"
        f"「{sender_name}」向 {MessageSegment.at(recipient_id)} 转账了【{amount}】条小鱼干！\n"
        f"{niannian_dialogue}\n"
        f"对方实际收到【{received_amount}】条小鱼干。"
    ) 
