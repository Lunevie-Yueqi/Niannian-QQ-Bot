import time
import random
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import (
    Bot,
    Message,
    GroupMessageEvent,
)

# 相对路径导入
from common.data_manager import db, User, get_or_create_user, log_item_stats, produce_item, consume_item, commit_scout
from common.config import MASTER_ID
from .achievements import grant_achievement

# 侦察系统配置
SCOUT_COST = 10  # 每次侦察的花费

# 侦察Buff配置
SCOUT_BUFF_DURATION = 300  # Buff持续时间 (秒)，即5分钟
SCOUT_BONUS_NORMAL = 0.10  # 普通侦察成功率加成 (10%)
SCOUT_BONUS_SCOPE = 0.20   # 侦察镜加成 (20%)

scout_matcher = on_command("侦察", aliases={"观察"}, priority=5, block=True)

@scout_matcher.handle()
@log_item_stats # 1. 添加装饰器
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    scouter_id = str(event.user_id)
    scouter_data = get_or_create_user(scouter_id)

    # 1. 解析目标
    mentions = [msg.data['qq'] for msg in args if msg.type == 'at']
    if not mentions:
        await matcher.finish("你要侦察谁呀？需要 @ 一个目标，年年才能帮你悄悄观察哦。")
        return

    target_id = mentions[0]

    # 2. 基础检查
    if target_id == scouter_id:
        await grant_achievement(bot, event, scouter_id, "自我反省") 
        await matcher.finish("（年年歪着头看你）“为什么要侦察自己呀？是想看看自己有没有偷偷藏小鱼干吗？”")
        return
    if target_id == str(bot.self_id):
        await grant_achievement(bot, event, scouter_id, "以下犯上") 
        await matcher.finish("（年年红着脸，双手捂住裙子）“不、不许侦察我！太失礼了！”")
        return
    if target_id == MASTER_ID:
        await grant_achievement(bot, event, scouter_id, "自寻死路") 
        await matcher.finish("“那可是主人诶！我才不会帮你做这么无礼的事情呢，哼！”")
        return

    # 3. 费用检查
    if scouter_data['fish_count'] < SCOUT_COST:
        await matcher.finish(f"“呜...” 年年摊开小手，“要悄悄打探消息，需要给街角的情报猫一些小鱼干才行...你连{SCOUT_COST}条都没有，我们去不了啦。”")
        return
    

    # 4. 获取情报并生成报告
    target_data = get_or_create_user(target_id)

   # 目标匿踪状态检查
    current_time = time.time()
    target_buffs = target_data.get('active_buffs', [])
    is_stealthed = False
    for buff in target_buffs:
        if isinstance(buff, dict) and buff.get("effect_id") == "stealth_buff" and buff.get("expires_at", 0) > current_time:
            is_stealthed = True
            break
    
    if is_stealthed:
        # 即使侦察失败，也要扣除费用
        commit_scout(scouter_id, SCOUT_COST, None)
        consume_item("小鱼干", SCOUT_COST) # 记录消耗。
        await grant_achievement(bot, event, target_id, "谍影重重")

        await matcher.finish(f"“呜哇！”年年捂住了眼睛，一脸惊恐地跑了回来，“目标周围好像有一层奇怪的屏障，我什么都看不到！甚至差点被发现了！我们快溜！”\n（年年拍着胸口，心有余悸地从你口袋里拿走了 {SCOUT_COST} 条小鱼干作为“精神损失费”。）")
        return

    # 根据是否持有“特工侦察镜”来生成不同版本的报告
    scouter_inventory = scouter_data.get('inventory', [])
    has_scope = "特工侦察镜" in scouter_inventory

    # 无论侦察版本，都在此生成并存储Buff
    bonus_value = SCOUT_BONUS_SCOPE if has_scope else SCOUT_BONUS_NORMAL
    
    # 创建一个包含目标ID、过期时间戳和加成值的Buff字典
    scout_buff = {
        "target_id": target_id,
        "expires_at": time.time() + SCOUT_BUFF_DURATION,
        "bonus": bonus_value
    }
    
    commit_scout(scouter_id, SCOUT_COST, scout_buff)
    consume_item("小鱼干", SCOUT_COST) # 记录消耗。

# ---
    estimated_chance = 0.55 + bonus_value
    
    # 攻击方好感度加成
    scouter_favor = scouter_data.get('favorability', 0)
    if scouter_favor > 50:
        estimated_chance += min(0.10, (scouter_favor - 50) * 0.0001)
    elif scouter_favor < 0:
        estimated_chance -= min(0.10, abs(scouter_favor) * 0.0002)

    # 受害方庇护加成
    target_favor = target_data.get('favorability', 0)
    if target_favor > 1500:
        estimated_chance -= 0.40
    elif target_favor > 800:
        estimated_chance -= 0.25
    elif target_favor > 300:
        estimated_chance -= 0.15
        
    if estimated_chance >= 0.80:
        intuition_text = "【行动直觉】：你观察着目标的破绽，直觉告诉你，这票简直十拿九稳，优势在我！"
    elif estimated_chance >= 0.50:
        intuition_text = "【行动直觉】：目标虽然有防备，但你觉得只要动作够快，有很大机会得手。"
    elif estimated_chance >= 0.30:
        intuition_text = "【行动直觉】：年年拉了拉你的衣角，小声嘟囔：“他看起来不太好对付，你确定要冒这个险吗？”"
    else:
        intuition_text = "【行动直觉】：直觉疯狂向你发出警告，对方的防备如同铁壁，现在动手无异于自寻死路！"
    # ---

    if has_scope:
        await grant_achievement(bot, event, scouter_id, "知己知彼")
        # 精准情报版本
        pocket_fish = target_data['fish_count']
        bank_savings = target_data.get('bank_savings', {}).get('balance', 0)
        target_inventory = target_data.get('inventory', [])
        target_inventory_summary = "空空如也"

        if target_inventory:
            # 优先展示稀有/唯一道具，让情报更有价值
            all_unique_items = [
                "钓鱼竿", "专业钓鱼竿", "寻宝鱼线", "神秘海螺", "老式相机", 
                "年年的金色呆毛", "完整的星象图", "失落的鉴定师徽章", "海王的信物",
                "特工侦察镜", "替身玩偶"
            ]
            unique_items_in_inv = [item for item in target_inventory if item in all_unique_items]
            other_items = [item for item in target_inventory if item not in all_unique_items]
            
            # 从他的稀有道具和普通道具中各抽取一些进行展示
            display_sample = []
            sample_size = min(3, len(target_inventory)) # 最多展示3个
            
            if unique_items_in_inv:
                display_sample.extend(random.sample(unique_items_in_inv, min(len(unique_items_in_inv), 2))) # 最多展示2个稀有
            
            remaining_sample_size = sample_size - len(display_sample)
            if remaining_sample_size > 0 and other_items:
                display_sample.extend(random.sample(other_items, min(len(other_items), remaining_sample_size)))
            
            if display_sample:
                target_inventory_summary = "、".join([f"【{item}】" for item in display_sample]) + "等..."

        status_report = "警惕性很高，似乎刚经历过一场风波" if time.time() < target_data.get('under_protection_until', 0.0) else "看起来很放松，完全没有防备！"

        final_report = (
            f"“哔哔哔...”你戴上了特工侦察镜，年年帮你同步读取数据：\n"
            f"--------------------\n"
            f"【精准财富分析】:\n"
            f"  - 口袋鱼干: {pocket_fish} 条\n"
            f"  - 银行存款: {bank_savings} 条\n"
            f"【背包物品扫描】:\n"
            f"  - 部分物品: {target_inventory_summary}\n"
            f"【当前状态评估】:\n"
            f"  - 综合评估: 目标当前处于「{status_report}」状态。\n"
            f"--------------------\n"
            f"{intuition_text}\n"  # 插入直觉文本
            f"💡 情报已锁定！在接下来5分钟内对他发起「/奇袭」，成功率将提升{int(bonus_value*100)}%！\n"
            f"（你支付了 {SCOUT_COST} 条小鱼干作为费用。）"
        )

    else:

        # 财富情报
        pocket_fish = target_data['fish_count']
        if pocket_fish > 5000:
            wealth_report = "他的口袋鼓得像个皮球，走路都叮当作响，绝对是个大财主！"
        elif pocket_fish > 1000:
            wealth_report = "我看到他刚刚数钱了，看起来收获颇丰的样子，值得我们关注！"
        elif pocket_fish > 200:
            wealth_report = "他的钱包不算很厚，但足够买好几根我最爱的猫条了！"
        else:
            wealth_report = "他好像刚把钱都存进银行了，口袋里叮叮当当没几下，可能没什么油水..."

        # 关系情报
        favor = target_data.get('favorability', 0)
        if favor > 200:
            relation_report = "他可是年年我非常非常好的朋友！你要是敢对他做什么坏事，我第一个不放过你哦！"
        elif favor > 50:
            relation_report = "嗯...我挺喜欢和他玩的，他人不错，你最好别惹他。"
        elif favor < 0:
            relation_report = "哼，我本来就看那家伙不顺眼了，他上次还惹我生气！"
        else:
            relation_report = "我跟他不熟，只是点头之交啦。"
            
        # 状态情报
        if time.time() < target_data.get('under_protection_until', 0.0):
            status_report = "他现在警惕性很高，像一只受惊的兔子，身边好像还有我的气息在保护他，现在可不是好时机。"
        else:
            status_report = "他现在看起来很放松，正哼着小曲呢，完全没有防备！"

        # 组合最终报告
        final_report = (
            f"年年悄悄地帮你打探到了情报！\n"
            f"--------------------\n"
            f"【财富观察】：{wealth_report}\n"
            f"【关系揭秘】：{relation_report}\n"
            f"【当前状态】：{status_report}\n"
            f"--------------------\n"
            f"{intuition_text}\n"  # 插入直觉文本
            f"💡 年年的情报让你对目标的行动了如指掌！在接下来5分钟内对他发起「/奇袭」，成功率将提升{int(bonus_value*100)}%！\n"
            f"（你支付了 {SCOUT_COST} 条小鱼干作为情报费，年年满意地收下了。）"
        )
    
    await matcher.finish(final_report)
