from common.local_settings import get_setting
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.permission import SUPERUSER
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Message, GroupMessageEvent, PrivateMessageEvent, Bot
from nonebot.rule import Rule
from nonebot.exception import FinishedException 
import time

from common.data_manager import get_or_create_user, db, User, produce_item, consume_item, log_item_stats, update_user_assets_hybrid, get_all_users_data
from .shop import ITEM_DESCRIPTIONS
from common.config import bot_state


def _is_private_message(event) -> bool:
    return isinstance(event, PrivateMessageEvent)


reply_frequency_matcher = on_command(
    "回复频率",
    aliases={"年年回复频率", "聊天频率"},
    rule=Rule(_is_private_message),
    permission=SUPERUSER,
    priority=1,
    block=True,
)


@reply_frequency_matcher.handle()
async def _(
    event: PrivateMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    raw = args.extract_plain_text().strip().lower()
    aliases = {
        "低": "low", "低档": "low", "low": "low",
        "中": "medium", "中档": "medium", "medium": "medium",
        "高": "high", "高档": "high", "high": "high",
    }
    labels = {"low": "低", "medium": "中", "high": "高"}
    current = str(bot_state.get("reply_frequency", "low"))
    if not raw:
        await matcher.finish(
            f"主人，年年的小耳朵现在拧在【{labels.get(current, '低')}】档。\n"
            "想换的话告诉我：/回复频率 低、中或高\n"
            "被叫到名字，还有偷偷听大家聊天，都会一起跟着变喵。"
        )
    level = aliases.get(raw)
    if level is None:
        await matcher.finish(
            "年年只看得懂【低】【中】【高】三个刻度哦。\n"
            "/回复频率 中"
        )
    bot_state["reply_frequency"] = level
    await matcher.finish(
        f"好啦，已经拧到【{labels[level]}】档。\n"
        "以后有人叫年年，或者群里飘来有趣的味道，"
        "小耳朵都会照这个刻度竖起来。才、才不是偷听喵！"
    )


# 仅限超级用户可以使用的指令
admin_add_matcher = on_command(
    "增加", 
    aliases={"加"}, # 指令别名：/增加、/加。
    permission=SUPERUSER, 
    priority=1, # 设定高优先级，避免被其他指令干扰
    block=True
)


@admin_add_matcher.handle()
@log_item_stats
async def handle_admin_add(bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()):
    """
    处理管理员增加资源的指令，变得更聪明更可爱！
    """
    message_args = args  # 从 CommandArg() 获取纯粹的参数
    target_id = None
    text_parts = []

    # 1. 优先从参数中解析 @ 信息
    temp_args = message_args.copy() # 创建副本以安全地操作
    for i, seg in enumerate(temp_args):
        if seg.type == "at":
            target_id = str(seg.data.get("qq"))
            # 从参数中移除 @ 段，避免被当作文本处理
            message_args.pop(i)
            break
    
    # 2. 将剩余的参数全部当作文本处理
    remaining_text = message_args.extract_plain_text().strip()
    if remaining_text:
        text_parts = remaining_text.split()

    # 3. 如果没有 @ 信息，则尝试从文本参数中解析ID
    if not target_id:
        if text_parts and text_parts[0].isdigit():
            target_id = text_parts[0]
            text_parts = text_parts[1:]  # 移除已经被识别为ID的部分
        else:
            # 如果到这里还是没有目标ID，说明指令格式有误
            usage_text = (
                "呜...年年看不懂主人想给谁奖励啦！\n"
                "你可以 @一个人，或者告诉我TA的号码哦！\n\n"
                "✨ 正确用法 ✨\n"
                "/增加 @年年 小鱼干 100\n"
                "/增加 12345 好感度 50\n"
                "/增加 @年年 道具 梦境沙漏 1"
            )
            await admin_add_matcher.finish(usage_text)
            return

    
    if not text_parts:
        await admin_add_matcher.finish("喵呜？主人好像什么都没说哦！")
        return

    resource_str = text_parts[0]

    # 支持省略“道具”参数，例如 /增加 @某人 梦境沙漏 1，
    # 系统会自动在内部补齐为 `["道具", "梦境沙漏", "1"]`，复用原有逻辑，做到零风险侵入。
    if resource_str != "道具" and resource_str not in ["小鱼干", "鱼干", "好感度", "好感", "裂隙碎片", "碎片"] and resource_str in ITEM_DESCRIPTIONS:
        text_parts.insert(0, "道具")
        resource_str = "道具"

    # 情况一：发放道具
    if resource_str == "道具":
        if len(text_parts) != 3:
            usage_text = (
                "喵呜？给道具的格式好像不对哦！\n"
                "要告诉年年是【道具】、【道具名字】还有【数量】呀！\n\n"
                "✨ 正确用法 ✨\n"
                "/增加 @年年 道具 梦境沙漏 1"
            )
            await admin_add_matcher.finish(usage_text)
            return

        item_name, amount_str = text_parts[1], text_parts[2]

        if item_name not in ITEM_DESCRIPTIONS:
            await admin_add_matcher.finish(f"“{item_name}”是什么呀？年年不认识这个道具哦...是不是打错字了喵？")
            return
        
        try:
            amount_to_add = int(amount_str)
            if amount_to_add <= 0:
                await admin_add_matcher.finish("呜，给道具的数量必须是正数才行！")
                return
        except ValueError:
            await admin_add_matcher.finish(f"“{amount_str}”...这个数字年年看不懂喵...请给一个整数啦！")
            return

        try:
            user_data = get_or_create_user(target_id)
            target_info = await bot.get_stranger_info(user_id=int(target_id))
            target_nickname = target_info.get("nickname", target_id)

            inventory = user_data.get('inventory', [])
            for _ in range(amount_to_add):
                inventory.append(item_name)
            
            update_user_assets_hybrid(target_id, {'inventory': inventory})
            produce_item(item_name, amount_to_add)

            response = (
                f"喵~！年年挥动了魔法小鱼干棒！✨\n"
                f"成功给【{target_nickname}】({target_id}) 的背包里塞了 {amount_to_add} 个【{item_name}】！\n"
                f"快让他用「/背包」看看吧！\n"
                f"（年年叉腰）哼哼，本猫娘的魔法是不是很厉害！"
            )
            await admin_add_matcher.finish(response)
        except FinishedException:
            raise
        except Exception as e:
            await admin_add_matcher.finish(f"哎呀！魔法失败了...呜呜呜...({e})\n主人快看看后台日志，是不是年年的魔力用光了...")

# 情况二：增加小鱼干、好感度或裂隙碎片
    else:
        if len(text_parts) != 2:
            usage_text = (
                "喵呜？参数的数量好像不对哦！\n"
                "年年只认识【小鱼干】、【好感度】、【裂隙碎片】和【道具】这几种指令格式！\n\n"
                "✨ 正确用法 ✨\n"
                "/增加 @年年 小鱼干 100\n"
                "/增加 12345 裂隙碎片 500\n"
                "/增加 @年年 道具 梦境沙漏 1"
            )
            await admin_add_matcher.finish(usage_text)
            return

        amount_str = text_parts[1]
        
        resource_type, resource_name = None, None
        if resource_str in ["小鱼干", "鱼干"]:
            resource_type, resource_name = "fish", "小鱼干"
        elif resource_str in ["好感度", "好感"]:
            resource_type, resource_name = "favor", "好感度"
        elif resource_str in ["裂隙碎片", "碎片"]:
            resource_type, resource_name = "rift_fragments", "裂隙碎片"
        else:
            usage_text = (
                f"“{resource_str}”是什么呀？年年只认识“小鱼干”、“好感度”、“裂隙碎片”和“道具”哦！\n\n"
                "✨ 正确用法 ✨\n"
                "/增加 @年年 小鱼干 100\n"
                "/增加 12345 裂隙碎片 500\n"
                "/增加 @年年 道具 梦境沙漏 1"
            )
            await admin_add_matcher.finish(usage_text)
            return

        try:
            amount_to_add = int(amount_str)
        except ValueError:
            await admin_add_matcher.finish(f"“{amount_str}”...这个数字年年看不懂喵...请给一个整数啦！")
            return

        try:
            user_data = get_or_create_user(target_id)
            target_info = await bot.get_stranger_info(user_id=int(target_id))
            target_nickname = target_info.get("nickname", target_id)

            if resource_type == "favor":
                current_value = user_data.get('favorability', 0)
                new_value = current_value + amount_to_add
                update_user_assets_hybrid(target_id, {'favorability': new_value})
            elif resource_type == "rift_fragments":
                current_value = user_data.get('rift_fragments', 0)
                new_value = max(0, current_value + amount_to_add) # 防止扣减时出现负数
                update_user_assets_hybrid(target_id, {'rift_fragments': new_value})
            else: # 小鱼干
                current_value = user_data.get('fish_count', 0)
                new_value = max(0, current_value + amount_to_add) # 防止扣减时出现负数
                update_user_assets_hybrid(target_id, {'fish_count': new_value})
                if amount_to_add > 0:
                    produce_item("小鱼干", amount_to_add)
            
            action_text = "奖励" if amount_to_add >= 0 else "拿走"
            response = (
                f"喵~！年年挥动了魔法小鱼干棒！✨\n"
                f"成功给【{target_nickname}】({target_id}) {action_text}了 {abs(amount_to_add)} 点【{resource_name}】！\n"
                f"现在TA的{resource_name}从 {current_value} 变成了 {new_value} 啦！\n"
                f"（年年叉腰）哼哼，本猫娘的魔法是不是很厉害！"
            )
            await admin_add_matcher.finish(response)
        except FinishedException:
            raise
        except Exception as e:
            await admin_add_matcher.finish(f"哎呀！魔法失败了...呜呜呜...({e})\n主人快看看后台日志，是不是年年的魔力用光了...")

# 管理员回收指令
admin_remove_matcher = on_command(
    "回收", 
    aliases={"扣除", "没收"}, 
    permission=SUPERUSER, 
    priority=1, 
    block=True
)

@admin_remove_matcher.handle()
@log_item_stats
async def handle_admin_remove(bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()):
    """
    处理管理员回收玩家资源的指令。
    安全保障：防扣负数逻辑已实装，并严格对接市场销毁逻辑。
    """
    message_args = args.copy()
    target_id = None
    text_parts = []

    # 1. 优先从参数中解析 @ 信息
    for i, seg in enumerate(message_args):
        if seg.type == "at":
            target_id = str(seg.data.get("qq"))
            message_args.pop(i)
            break
    
    # 2. 将剩余的参数全部当作文本处理
    remaining_text = message_args.extract_plain_text().strip()
    if remaining_text:
        text_parts = remaining_text.split()

    # 3. 如果没有 @ 信息，则尝试从文本参数中解析ID
    if not target_id:
        if text_parts and text_parts[0].isdigit():
            target_id = text_parts[0]
            text_parts = text_parts[1:] 
        else:
            usage_text = (
                "呜...你要年年去没收谁的东西呀？\n"
                "你可以 @一个人，或者告诉我TA的号码哦！\n\n"
                "✨ 正确用法 ✨\n"
                "/回收 @年年 小鱼干 100\n"
                "/回收 12345 裂隙碎片 50\n"
                "/回收 @年年 梦境沙漏 1"
            )
            await admin_remove_matcher.finish(usage_text)
            return

    if not text_parts:
        await admin_remove_matcher.finish("喵呜？你要没收什么东西呢？")
        return

    resource_str = text_parts[0]

    # 根据名称识别道具，允许省略“道具”参数。
    if resource_str != "道具" and resource_str not in ["小鱼干", "鱼干", "好感度", "好感", "裂隙碎片", "碎片"] and resource_str in ITEM_DESCRIPTIONS:
        text_parts.insert(0, "道具")
        resource_str = "道具"

    # 情况一：回收道具
    if resource_str == "道具":
        if len(text_parts) != 3:
            usage_text = (
                "喵呜？没收道具的格式好像不对哦！\n"
                "要告诉年年是【道具名字】还有【数量】呀！\n\n"
                "✨ 正确用法 ✨\n"
                "/回收 @年年 梦境沙漏 1"
            )
            await admin_remove_matcher.finish(usage_text)
            return

        item_name, amount_str = text_parts[1], text_parts[2]

        if item_name not in ITEM_DESCRIPTIONS:
            await admin_remove_matcher.finish(f"“{item_name}”是什么呀？年年不认识喵...")
            return
        
        try:
            amount_to_remove = int(amount_str)
            if amount_to_remove <= 0:
                await admin_remove_matcher.finish("呜，没收的数量必须是正数才行！")
                return
        except ValueError:
            await admin_remove_matcher.finish(f"“{amount_str}”...请给一个整数啦！")
            return

        try:
            user_data = get_or_create_user(target_id)
            target_info = await bot.get_stranger_info(user_id=int(target_id))
            target_nickname = target_info.get("nickname", target_id)

            inventory = user_data.get('inventory', [])
            actual_removed = 0
            
            # 遍历移除，确保只扣除背包里实际拥有的数量
            for _ in range(amount_to_remove):
                if item_name in inventory:
                    inventory.remove(item_name)
                    actual_removed += 1
                else:
                    break 

            if actual_removed == 0:
                await admin_remove_matcher.finish(f"喵？【{target_nickname}】的背包里根本没有【{item_name}】哦！没收失败！")
                return

            update_user_assets_hybrid(target_id, {'inventory': inventory})
            
            # 同步到隐形账本，确保全服大盘流通量不出错
            consume_item(item_name, actual_removed)

            response = (
                f"喵~！年年挥动了没收小皮鞭！💥\n"
                f"成功从【{target_nickname}】({target_id}) 的背包里拿走了 {actual_removed} 个【{item_name}】！\n"
            )
            if actual_removed < amount_to_remove:
                response += f"（注：TA原本只有 {actual_removed} 个，所以年年只能拿走这么多了喵）"
                
            await admin_remove_matcher.finish(response)
        except FinishedException:
            raise
        except Exception as e:
            await admin_remove_matcher.finish(f"哎呀！没收魔法失败了...({e})")

    # 情况二：回收货币类
    else:
        if len(text_parts) != 2:
            usage_text = (
                "喵呜？参数的数量好像不对哦！\n"
                "年年只认识没收【小鱼干】、【好感度】、【裂隙碎片】和【道具】！\n\n"
                "✨ 正确用法 ✨\n"
                "/回收 @年年 小鱼干 100\n"
                "/回收 12345 裂隙碎片 50\n"
            )
            await admin_remove_matcher.finish(usage_text)
            return

        amount_str = text_parts[1]
        
        resource_type, resource_name = None, None
        if resource_str in ["小鱼干", "鱼干"]:
            resource_type, resource_name = "fish", "小鱼干"
        elif resource_str in ["好感度", "好感"]:
            resource_type, resource_name = "favor", "好感度"
        elif resource_str in ["裂隙碎片", "碎片"]:
            resource_type, resource_name = "rift_fragments", "裂隙碎片"
        else:
            usage_text = (
                f"“{resource_str}”是什么呀？年年只认识“小鱼干”、“好感度”、“裂隙碎片”和“道具”哦！"
            )
            await admin_remove_matcher.finish(usage_text)
            return

        try:
            amount_to_remove = int(amount_str)
            if amount_to_remove <= 0:
                await admin_remove_matcher.finish("回收的数量必须是正数才行！如果要增加，请用 /增加 指令喵！")
                return
        except ValueError:
            await admin_remove_matcher.finish(f"“{amount_str}”...请给一个整数啦！")
            return

        try:
            user_data = get_or_create_user(target_id)
            target_info = await bot.get_stranger_info(user_id=int(target_id))
            target_nickname = target_info.get("nickname", target_id)

            if resource_type == "favor":
                current_value = user_data.get('favorability', 0)
                new_value = current_value - amount_to_remove
                update_user_assets_hybrid(target_id, {'favorability': new_value})
            elif resource_type == "rift_fragments":
                current_value = user_data.get('rift_fragments', 0)
                # 计算实际能扣除的数量，避免负数
                actual_remove = min(current_value, amount_to_remove)
                new_value = current_value - actual_remove
                update_user_assets_hybrid(target_id, {'rift_fragments': new_value})
            else: # 小鱼干
                current_value = user_data.get('fish_count', 0)
                actual_remove = min(current_value, amount_to_remove)
                new_value = current_value - actual_remove
                update_user_assets_hybrid(target_id, {'fish_count': new_value})
                if actual_remove > 0:
                    # 同步到隐形账本，且只记录实际被抹除的数量
                    consume_item("小鱼干", actual_remove)
            
            response = (
                f"喵~！年年挥动了没收小皮鞭！💥\n"
                f"成功从【{target_nickname}】({target_id}) 那里没收了 {amount_to_remove} 点【{resource_name}】！\n"
                f"现在TA的{resource_name}从 {current_value} 变成了 {new_value} 啦！"
            )
            await admin_remove_matcher.finish(response)
        except FinishedException:
            raise
        except Exception as e:
            await admin_remove_matcher.finish(f"哎呀！没收魔法失败了...({e})")
# ---

# 管理员增加限时Buff指令
admin_add_buff_matcher = on_command(
    "增加buff",
    aliases={"添加buff"},
    permission=SUPERUSER,
    priority=1,
    block=True
)

@admin_add_buff_matcher.handle()
async def handle_admin_add_buff(bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()):
    """
    处理管理员为用户添加限时Buff的指令。
    格式: /增加buff @用户 <Buff名称> <持续时间(分钟)>
    """
    message_args = args.copy()
    target_id = None
    text_parts = []

    # 1. 解析 @ 信息
    for i, seg in enumerate(message_args):
        if seg.type == "at":
            target_id = str(seg.data.get("qq"))
            message_args.pop(i)
            break
    
    # 2. 解析剩余文本参数
    remaining_text = message_args.extract_plain_text().strip()
    if remaining_text:
        text_parts = remaining_text.split()

    # 3. 校验参数数量和格式
    if not target_id or len(text_parts) != 2 or not text_parts[1].isdigit():
        usage_text = (
            "喵呜...给Buff的格式好像不对哦！\n"
            "要告诉年年给谁、给什么Buff、还有持续多久呀！\n\n"
            "✨ 正确用法 ✨\n"
            "/增加buff @年年 月神之眷 60"
        )
        await admin_add_buff_matcher.finish(usage_text)
        return

    buff_name = text_parts[0]
    duration_minutes = int(text_parts[1])

    if duration_minutes <= 0:
        await admin_add_buff_matcher.finish("呜，Buff的持续时间必须是正数才行！")
        return

# 4. 执行添加Buff的逻辑
    try:
        user_data = get_or_create_user(target_id)
        target_info = await bot.get_stranger_info(user_id=int(target_id))
        target_nickname = target_info.get("nickname", target_id)

        active_buffs = user_data.get('active_buffs', [])
        
        # 计算Buff的过期时间戳
        expires_at = time.time() + duration_minutes * 60
        
        # 创建Buff对象
        new_buff = {"name": buff_name, "expires_at": expires_at}
        
        # 检查是否已有同名Buff，如果有则覆盖
        existing_buff_index = -1
        for i, buff in enumerate(active_buffs):
            if isinstance(buff, dict) and buff.get("name") == buff_name:
                existing_buff_index = i
                break
        
        if existing_buff_index != -1:
            active_buffs[existing_buff_index] = new_buff
            action_text = "刷新"
        else:
            active_buffs.append(new_buff)
            action_text = "施加"

        update_user_assets_hybrid(target_id, {'active_buffs': active_buffs})

        response = (
            f"喵~！年年挥动了魔法小鱼干棒！✨\n"
            f"成功为【{target_nickname}】({target_id}) {action_text}了【{buff_name}】的祝福！\n"
            f"效果将持续 {duration_minutes} 分钟哦！"
        )
        await admin_add_buff_matcher.finish(response)

    except Exception as e:
        await admin_add_buff_matcher.finish(f"哎呀！魔法失败了...呜呜呜...({e})\n主人快看看后台日志，是不是年年的魔力用光了...")


import random
import asyncio
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.permission import SUPERUSER
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, GroupMessageEvent, MessageSegment
from common.data_manager import get_or_create_user, db, User, produce_item, consume_item, log_item_stats

# ---
# 管理员通过私聊 /回退补偿 撤回误发补偿
# ---
revert_compensation_matcher = on_command("回退补偿", permission=SUPERUSER, priority=1, block=True)

@revert_compensation_matcher.handle()
@log_item_stats  # 挂载经济审查钩子，确保账目不出错
async def handle_revert(bot: Bot, event: MessageEvent, matcher: Matcher):
    all_users = get_all_users_data()
    revert_count = 0
    total_deducted = 0
    
    for user_data in all_users:
        if user_data.get('has_received_rollback_compensation', False):
            user_id = user_data['id']
            current_fish = user_data.get('fish_count', 0)
            
            # 误发补偿金额随机，回扣上限为 2500，且不能扣成负数。
            deduct_amount = min(current_fish, 2500)
            fish_count = current_fish - deduct_amount
            
            # 剥夺错发的绝版称号
            unlocked_titles = user_data.get('unlocked_titles', [])
            if "旧时代的富豪" in unlocked_titles:
                unlocked_titles.remove("旧时代的富豪")
                
            custom_title = user_data.get('custom_title', '')
            if custom_title == "旧时代的富豪":
                custom_title = ""
                
# 重置发钱标记
            update_user_assets_hybrid(user_id, {
                'fish_count': fish_count,
                'unlocked_titles': unlocked_titles,
                'custom_title': custom_title,
                'has_received_rollback_compensation': False
            })
            
            # 记录经济消耗
            if deduct_amount > 0:
                consume_item("小鱼干", deduct_amount)
                
            revert_count += 1
            total_deducted += deduct_amount

    await matcher.finish(f"✅ 执行完毕：已撤销 {revert_count} 名玩家的错发数据，标记已重置，共追回 {total_deducted} 小鱼干。")


# ---
# 2. 定点单群通知 (管理员私聊 /发送回档通知)
# ---
send_notice_matcher = on_command("发送回档通知", permission=SUPERUSER, priority=1, block=True)

@send_notice_matcher.handle()
async def handle_send_notice(bot: Bot, event: MessageEvent, matcher: Matcher):
    target_group = get_setting("NIANNIAN_NOTICE_GROUP_ID")
    if not target_group:
        await send_notice_matcher.finish("尚未配置通知目标群。")
    
    announcement = (
        "📢 **【年年银行重大事故通报 & 补偿发放】** 📢\n\n"
        "“呜哇...大家听我说！最近时空管理局发现我们的世界线出现了一点小小的波动，导致大家之前存放在时间夹缝里的小鱼干都不见了...”\n"
        "（年年心虚地揉了揉衣角，然后突然抬起头，眼睛亮晶晶的）\n"
        "“但是！年年怎么会让大家吃亏呢！年年连夜和管理局据理力争，终于为大家争取到了补偿！被卷入时空乱流的英雄们，每人将获得【2000~3000】条随机小鱼干作为慰问金，以及绝版的纪念称号【旧时代的富豪】！”\n"
        "--------------------\n"
        "“所有的补偿年年都已经准备好啦！大家快在群里发送指令【/领取补偿】把它们拿走吧！以后也要继续陪年年玩哦！”\n"
    )
    
    try:
        await bot.send_group_msg(group_id=target_group, message=announcement)
    except Exception as e:
        # 发送失败时结束并报告错误。
        await matcher.finish(f"❌ 报告主人，群通知发送失败，请检查机器人是否在目标群，报错：{e}")

    # 发送成功后在 try-except 外调用 finish，避免捕获其控制流异常。
    await matcher.finish(f"✅ 报告主人！通知已成功单独投放至群 {target_group}！")

# ---
# 3. 玩家主动领取交互 (群内发送 /领取补偿)
# ---
claim_compensation_matcher = on_command("领取补偿", priority=5, block=True)

@claim_compensation_matcher.handle()
@log_item_stats # 挂载经济产出钩子
async def handle_claim(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    # 调用现成的读表函数
    user_data = get_or_create_user(user_id)
        
    last_signin = user_data.get('last_signin', '1970-01-01')
    has_received = user_data.get('has_received_rollback_compensation', False)
    
    # 鉴权机制
    if last_signin == '1970-01-01':
        await matcher.finish(MessageSegment.at(user_id) + " 呜哇，你好像是新来的朋友，这次补偿是发给卷入乱流的老玩家的哦~")
        
    if has_received:
        await matcher.finish(MessageSegment.at(user_id) + " 贪心会被年年咬的！你已经领过这次回档补偿啦！")
        
    # 执行发账：现场随机并生成
    fish_bonus = random.randint(2000, 3000)
    title_to_add = "旧时代的富豪"
    

    new_fish_count = user_data.get('fish_count', 0) + fish_bonus
    unlocked_titles = user_data.get('unlocked_titles', [])
    if title_to_add not in unlocked_titles:
        unlocked_titles.append(title_to_add)
        
    update_user_assets_hybrid(user_id, {
        'fish_count': new_fish_count,
        'unlocked_titles': unlocked_titles,
        'has_received_rollback_compensation': True # 标记领过
    })
    
    # 将经济流向推入后台日志
    produce_item("小鱼干", fish_bonus)

    # 精确回复发放数额
    reply_msg = (
        f"🎉 领取成功！\n"
        f"年年往你的口袋里塞了【{fish_bonus}】条小鱼干！\n"
        f"并且为你解锁了绝版称号【{title_to_add}】！\n"
        f"快去使用它吧！"
    )
    
    # 直接提及目标用户进行回复。
    await matcher.finish(MessageSegment.at(user_id) + " " + reply_msg)
