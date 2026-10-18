import time
import asyncio
import random
from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment, Message
from nonebot.params import CommandArg
from nonebot.matcher import Matcher
from common.sqlite_documents import Query
from .achievements import grant_achievement


from common.config import bot_state
from common.data_manager import db, User, get_or_create_user, log_item_stats, produce_item, consume_item, update_user_assets_hybrid, settle_npc_raid, get_runtime_state_field


# ---
# 通缉系统与 NPC 狂热反制配置
# ---
MAX_WANTED_LEVEL = 100 # 通缉值上限
BANK_FREEZE_DURATION = 28800 # 银行冻结时间

# NPC 达到80%警戒时的专属广播文本
NPC_RETALIATION_BROADCASTS = {
    "流浪橘猫": "📢 【暗巷警报】流浪橘猫的纸箱阵地遭到连环洗劫！它已经愤怒地召集了整个街区的野猫黑帮，现在去招惹它，不仅会被群殴，还要付出惨痛的代价！",
    "神秘商人": "📢 【暗巷警报】神秘商人开启了最高级别的黑市防卫协议！激光陷阱已启动，雇佣兵已就位。强行突袭将面临致命风险，但他也拿出了最稀有的宝物作为诱饵！",
    "胖猫老板": "📢 【暗巷警报】胖猫老板的金库警报响彻天际！精英安保防线全面升级，情报费暴涨！“想要我的钱？拿命来换吧！”"
}


# ---
# 深度 PVE 奇袭系统：暗巷法则 (海鲜战术版)
# ---

ALERT_DECAY_PER_HOUR = 0.05 

# NPC 数据字典：弱点、恐惧物品与掉落池已严格遵循材料与道具系统
NPC_TARGETS = {
    "流浪橘猫": {
        "name": "街角的流浪橘猫",
        "desc": "（一只胖乎乎的橘猫，正抱着一个破纸箱打瞌睡。）",
        "cost": 20,              
        "base_success": 0.85,    
        "base_alert_add": 0.10,  
        "reward_range": (30, 60),
        "penalty_range": (10, 20),
        "weaknesses": ["一小撮猫薄荷碎末"], # 恢复了猫薄荷
        "fears": ["刺耳的警告汽笛", "一坨不明烧焦物"], # 恢复了烧焦物
        "loot_pool": {
            "common": ["破靴子", "水草", "小杂鱼", "普通的野果"],
            "rare": ["普通鱼饵", "猫爪饼干"],
            "epic": ["简易猫抓板", "金丝草"] # 恢复了金丝草
        },
        "fail_msg": "橘猫突然惊醒，一爪子挠在了你的手背上！“喵嗷！”它护住纸箱，顺势从你口袋里叼走了一些小鱼干跑了！"
    },
    "神秘商人": {
        "name": "神秘商人",
        "desc": "（那个戴着兜帽的家伙，似乎正在清点他刚收购来的奇珍异宝。）",
        "cost": 80,
        "base_success": 0.45,    
        "base_alert_add": 0.20,  
        "reward_range": (150, 300),
        "penalty_range": (50, 100),
        "weaknesses": ["古老的金币", "破损的零件", "旧时代的齿轮"], # 恢复了旧时代的齿轮
        "fears": ["老鼠夹子"], 
        "loot_pool": {
            "common": ["一小袋鱼干", "打折券"],
            "rare": ["神秘的种子", "命运的硬币", "星旅者的罗盘"], # 恢复了罗盘
            "epic": ["转运符", "命运的交易凭证", "工匠的秘典"] # 恢复了凭证和秘典
        },
        "fail_msg": "你刚碰到他的包裹，一张巨大的捕鼠网就兜头罩下！商人冷笑着没收了你的作案工具，还顺走了你的小鱼干！"
    },
    "胖猫老板": {
        "name": "胖猫老板的地下金库",
        "desc": "（那个卖「可疑的刮刮乐」的胖猫老板的金库！里面绝对藏着惊天财富，但防卫森严！）",
        "cost": 250,
        "base_success": 0.25,    
        "base_alert_add": 0.25,  
        "reward_range": (800, 1800),
        "penalty_range": (200, 400),
        "weaknesses": ["豪华封口小鱼干", "软糯豆沙团子"], 
        "fears": ["刺耳的警告汽笛"], 
        "loot_pool": {
            "common": ["可疑的刮刮乐", "一张画着小鱼干的废纸"],
            "rare": ["高级鱼饵", "一瓶漂流的拉姆尼"],
            "epic": ["幸运四叶草饼干", "真·猫神的祝福"] # 恢复了神级掉落
        },
        "fail_msg": "刺耳的警报响彻地下！精英安保猫猫瞬间将你包围。“想偷我的钱？没门！”你被狠狠揍了一顿，损失惨重！"
    }
}

def get_and_decay_npc_alerts():
    """只读获取动态衰减后的 NPC 警戒值；结算时再原子写回。"""
    server_stats_table = db.table('server_stats') 
    ServerQuery = Query() 
    alert_data = server_stats_table.get(ServerQuery.id == 'npc_alert_levels')
    
    current_time = time.time()
    if not alert_data:
        alert_data = {"id": "npc_alert_levels", "last_update": current_time, "alerts": {"流浪橘猫": 0.0, "神秘商人": 0.0, "胖猫老板": 0.0}}
        return alert_data

    hours_passed = (current_time - alert_data.get('last_update', current_time)) / 3600.0
    decay_amount = hours_passed * ALERT_DECAY_PER_HOUR
    for npc_key in alert_data['alerts']:
        if alert_data['alerts'][npc_key] > 0:
            alert_data['alerts'][npc_key] = max(0.0, alert_data['alerts'][npc_key] - decay_amount)
    alert_data['last_update'] = current_time
    return alert_data

# ---
# 暗巷奇袭，包含通缉与反制。
# ---

npc_rob_matcher = on_command("暗巷奇袭", aliases={"抢NPC", "抢npc", "抢劫NPC"}, priority=4, block=True)

@npc_rob_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    attacker_id = str(event.user_id) 
    attacker_data = get_or_create_user(attacker_id) 
    
    # 1. 解析参数
    args_text = args.extract_plain_text().strip().split()
    if not args_text:
        await matcher.finish("“你想对谁下手？” 格式：「/暗巷奇袭 [目标] [可选:战术道具/材料]」。\n目前目标：流浪橘猫、神秘商人、胖猫老板！")
        return

    target_name = args_text[0]
    used_item_name = args_text[1] if len(args_text) > 1 else None
    is_confirmed = "确认" in args_text 

    # 2. 匹配 NPC 目标
    npc_key = next((key for key in NPC_TARGETS.keys() if key in target_name), None)
    if not npc_key:
        await matcher.finish("“这里没有叫这个名字的家伙！看准了再下手喵！”")
        return

# 神秘商人状态强制校验
    if npc_key == "神秘商人":
        try:
            # 1. 尝试安全读取全局 bot_state，兼容未定义或为 None 的极端情况
            # 2. 从 SQLite 获取最新 trader_info
            _trader_info = get_runtime_state_field("mysterious_trader", {})
            if _trader_info is None:
                _trader_info = {}
                
            # 3. 获取活跃状态，默认为 False (未出现)
            _is_active = bool(_trader_info.get("is_active", False))
            
            # 4. 如果不在活跃期，强制安全阻断，不执行后续任何扣费逻辑
            if not _is_active:
                await matcher.finish("“目标不在范围内！神秘商人目前并没有出现在暗巷里哦。”\n（年年小声提醒：想要奇袭神秘商人，必须等他出现并正在营业的时候才行喵！）")
                return
                
        except Exception as e:
            # 读取状态失败时拒绝请求，避免在未知状态下结算。
            print(f"[防御性拦截] 验证神秘商人状态时发生异常，为保证稳定已阻断奇袭: {e}")
            await matcher.finish("“暗巷的情报网出现了一点波动，现在暂时无法确认神秘商人的位置，请稍后再试喵...”")
            return
    # ---

    npc_info = NPC_TARGETS[npc_key]
    base_cost = npc_info["cost"]
    
    # 3. 检查玩家是否拥有战术道具
    attacker_inventory = attacker_data.get('inventory', []) 
    consumed_items = []
    granted_items = []
    reset_alert = False
    pending_achievements = []
    if used_item_name and used_item_name not in attacker_inventory:
         await matcher.finish(f"“你翻遍了口袋，却发现自己根本没有【{used_item_name}】。别做白日梦啦！”")
         return

    # 4. 特殊互动：战术分析仪
    if used_item_name == "战术分析仪":
         alert_data = get_and_decay_npc_alerts()
         current_alert = alert_data['alerts'][npc_key]
         all_secrets = npc_info["weaknesses"] + npc_info["fears"]
         leaked_hint = random.choice(all_secrets) if all_secrets else "目标似乎毫无破绽..."
         
         await matcher.finish(
             f"【战术分析仪启动】\n"
             f"目标：{npc_info['name']}\n"
             f"当前防卫警戒值：{int(current_alert*100)}%\n"
             f"基准胜率推演：{int((npc_info['base_success'] - current_alert)*100)}%\n"
             f"💡 [截获绝密情报]：系统监测到目标对【{leaked_hint}】有异常的反应特征...\n"
             f"（注：战术分析仪为永久道具，不受损耗的喵。）"
         )
         return

    # 5. 高价值道具：时之砂
    if used_item_name == "时之砂":
        if not is_confirmed:
            await matcher.finish(f"⚠️ **高能警告** ⚠️\n【时之砂】极其珍贵！使用它将彻底清空【{npc_info['name']}】的警戒值。\n如果你确定要这么做，请发送：「/暗巷奇袭 {target_name} 时之砂 确认」")
            return
            
        attacker_inventory.remove("时之砂")
        consumed_items.append("时之砂")
        reset_alert = True
        alert_data = get_and_decay_npc_alerts()
        alert_data['alerts'][npc_key] = 0.0
        
        await bot.send(event, f"⏳ 时之砂在你的指尖流逝...【{npc_info['name']}】经历过奇袭的记忆被完全回溯，防卫警戒值已降至 0%！奇袭行动无缝继续！")
        await asyncio.sleep(1.5) 
        used_item_name = None

    # 提前获取警戒值，判定是否进入狂热反制状态
    alert_data = get_and_decay_npc_alerts()
    current_alert = alert_data['alerts'][npc_key]
    
    is_retaliation_mode = (current_alert >= 0.80)
    retaliation_multiplier = 1.0
    actual_cost = base_cost
    
    if is_retaliation_mode:
        retaliation_multiplier = 1.5 # 狂热状态：收益倍率1.5倍
        actual_cost = int(base_cost * 1.5) # 狂热状态：情报费直接1.5倍
        # 顺便广播一下警戒（防止玩家不知道为什么涨价，且只在刚好到达80%时广播一次）
        if current_alert < 0.81: # 因为警戒值可能有微小浮动
            try:
                from common.config import GROUPS_FOR_BROADCAST
                for group_id in GROUPS_FOR_BROADCAST:
                    await bot.send_group_msg(group_id=int(group_id), message=NPC_RETALIATION_BROADCASTS.get(npc_key, f"📢 【暗巷警报】{npc_info['name']} 的警戒已达巅峰！"))
            except Exception:
                pass

    # 6. 检查并扣除(动态)情报费
    if attacker_data['fish_count'] < actual_cost:
        msg = f"“情报费都不够！想打探【{npc_info['name']}】的虚实，至少需要 {actual_cost} 条小鱼干！”"
        if is_retaliation_mode:
            msg += "\n（目标当前处于极度警惕状态，情报费已大幅溢价！）"
        await matcher.finish(msg)
        return

    # 7. 验证输入道具的有效性
    valid_tactical_items = ["猫咪的隐身斗篷", "烟雾弹", "新鲜的鱼肉", "滑溜溜的泥鳅段", "巨型鱿鱼的触手", "发光的蘑菇", "深海之光", "超频核心", "时间的沙漏", "重置时钟"] + npc_info["weaknesses"] + npc_info["fears"]
    
    if used_item_name and used_item_name not in valid_tactical_items:
         await matcher.finish(f"你仔细权衡了一下，觉得带着【{used_item_name}】去对付【{npc_info['name']}】纯粹是白费力气。行动中止。")
         return

    # 8. --- 战术推演：计算增益与减益
    success_chance = npc_info["base_success"]
    if is_retaliation_mode:
        success_chance -= 0.05 # 狂热状态下基础胜率暴跌
        
    used_item_text = ""
    is_guaranteed_escape = False
    force_epic_loot = False
    reward_modifier = 1.0 
    extra_alert_penalty = 0.0
    is_stealthy = False # 记录本次行动是否为潜行（影响通缉值）
    
    # [被动生效]
    if "怪盗的黑手套" in attacker_inventory:
        success_chance += 0.10
        used_item_text += "\n（你的【怪盗的黑手套】让动作如同幽灵般轻盈...）"
        
    if "特工侦察镜" in attacker_inventory:
        success_chance += 0.05
        used_item_text += "\n（【特工侦察镜】帮你敏锐地避开了暗处的陷阱...）"

    # [主动消耗生效]
    if used_item_name:
        attacker_inventory.remove(used_item_name)
        consumed_items.append(used_item_name)

        if is_retaliation_mode:
            is_guaranteed_escape = False # 强制取消保底撤退
            force_epic_loot = False      # 强制取消必掉极品
            
            if used_item_name == "猫咪的隐身斗篷":
                used_item_text += f"\n你披上了【{used_item_name}】，但{npc_info['name']}的双眼正冒着嗜血的红光，红外视觉直接锁定了你的热源！隐身完全无效！"
            elif used_item_name == "烟雾弹":
                used_item_text += f"\n你扔出【{used_item_name}】，但对方早有准备，排气系统瞬间将烟雾抽干！撤退路线被死死封锁！"
            elif used_item_name == "超频核心":
                used_item_text += f"\n你试图强行接入【{used_item_name}】，却发现金库终端已经物理切断了外部网络！核心短路冒出一阵黑烟，彻底白给了！"
            elif used_item_name in ["深海之光", "发光的蘑菇"]:
                used_item_text += f"\n你拿出了【{used_item_name}】，但处于极度亢奋状态的商人戴上了防强光护目镜！不仅没被迷惑，反而嘲笑你的小把戏！"
            elif used_item_name in npc_info["weaknesses"]:
                used_item_text += f"\n你精准抛出弱点道具【{used_item_name}】，但{npc_info['name']}正处于狂怒之中，直接一爪子把它拍得粉碎！“少拿这种东西糊弄我！”"
            elif used_item_name in npc_info["fears"]:
                used_item_text += f"\n你丧心病狂地使用了【{used_item_name}】！然而在狂热状态的加持下，对方克服了恐惧，安保人员反而被激怒，朝你步步紧逼！"
            else:
                used_item_text += f"\n你拿出了【{used_item_name}】，但对方正在气头上，完全无视了你的小动作！"

        # 常规状态下的道具生效逻辑
        # ---
        else:
            if used_item_name == "猫咪的隐身斗篷":
                success_chance += 0.25
                current_alert = max(0.0, current_alert - 0.20)
                is_stealthy = True
                used_item_text += f"\n你披上了【{used_item_name}】，隐匿身形，对方的防备形同虚设！"
                
            elif used_item_name == "烟雾弹":
                is_guaranteed_escape = True
                is_stealthy = True
                used_item_text += f"\n你果断把手扣在了【{used_item_name}】的拉环上，只要情况不对，你和年年随时准备“尼给陆大油”！"
                
            elif used_item_name == "超频核心":
                success_chance += 0.60
                force_epic_loot = True
                is_stealthy = True
                used_item_text += f"\n你将极度珍贵的【超频核心】强行接入了金库的安保终端！伴随着一阵狂暴的电流声，最顶级的防御系统被彻底烧毁瘫痪！"

            elif used_item_name == "新鲜的鱼肉" and npc_key == "流浪橘猫":
                success_chance += 0.40
                used_item_text += f"\n你抛出了一块鲜嫩的【新鲜的鱼肉】！那只笨蛋橘猫瞬间流着口水扑了过去，纸箱彻底无人看管了！"
                
            elif used_item_name == "滑溜溜的泥鳅段":
                is_guaranteed_escape = True
                used_item_text += f"\n你极其缺德地把【滑溜溜的泥鳅段】全抹在了撤退路线上。就算被发现，追兵也会滑个人仰马翻，绝对安全！"
                
            elif used_item_name == "巨型鱿鱼的触手" and npc_key == "胖猫老板":
                success_chance += 0.35
                reward_modifier = 0.8  
                extra_alert_penalty = 0.20 
                used_item_text += f"\n你抡起粗壮的【巨型鱿鱼的触手】一记神龙摆尾，直接把金库的安保猫猫全抽飞了！虽然简单粗暴，但也砸坏了部分财物！"
                
            elif used_item_name == "发光的蘑菇" and npc_key == "神秘商人":
                success_chance += 0.25
                is_stealthy = True
                used_item_text += f"\n你悄悄捏碎了【发光的蘑菇】，荧光孢子散入空气中，让神秘商人陷入了短暂的幻觉，他开始在原地抓起了并不存在的蝴蝶..."
                
            elif used_item_name == "深海之光" and npc_key == "神秘商人":
                success_chance = 1.0  
                force_epic_loot = True
                is_stealthy = True
                used_item_text += f"\n你点亮了【深海之光】。那纯净深邃的深渊光辉让商人彻底看呆了，他甚至主动打开了最珍贵的包裹让你随意挑选！"
                
            elif used_item_name in npc_info["weaknesses"]:
                success_chance += 0.40
                used_item_text += f"\n你精准地抛出【{used_item_name}】！目标果然上钩，被彻底转移了注意力！"
                
            elif used_item_name in npc_info["fears"]:
                success_chance = 1.0
                reward_modifier = 0.5 
                used_item_text += f"\n你丧心病狂地使用了【{used_item_name}】！场面瞬间失控，目标落荒而逃，你趁乱抓起一把小鱼干就跑！"

    final_chance = max(0.15, success_chance - (current_alert * 0.3))
    alert_percent = int(current_alert * 100)
    
    status_text = f"（当前防卫警戒值: {alert_percent}%）"
    if is_retaliation_mode:
        status_text += "\n🔥 **[狂热状态]** 目标极度警觉！基础胜率大幅下降，但击破后将获得 1.5倍 丰厚奖励！"

    await bot.send(event, f"夜色降临，你盯上了【{npc_info['name']}】...\n{npc_info['desc']}\n{status_text}{used_item_text}")
    await asyncio.sleep(2)

    wanted_increase = 0
    final_message = ""
    loot_text = ""
    actual_reward = 0
    penalty_amount = 0
    alert_increase = 0.0

    if random.random() < final_chance:
        # 突袭成功
        base_reward = random.randint(*npc_info["reward_range"])
        actual_reward = int(base_reward * reward_modifier * retaliation_multiplier)
        alert_increase = npc_info["base_alert_add"] + extra_alert_penalty
        
        if is_stealthy:
            wanted_increase = 0 
        else:
            wanted_increase = random.randint(5, 12) 
            loot_text += f"\n👀 糟糕，你好像留下了一些蛛丝马迹...(通缉值上升了 {wanted_increase} 点)"
        
        roll_val = random.random()
        drop_pool = None
        drop_bonus = 0.10 if "灵猫的探云手套" in attacker_inventory else 0.0

     # 刀尖起舞成就触发
        if is_retaliation_mode:
            pending_achievements.append("刀尖起舞")
        
        # 狂热状态且奇袭成功，极小概率掉落极品核心
        if is_retaliation_mode and roll_val < 0.02:
           # 火中取栗成就触发
            pending_achievements.append("火中取栗")

            if npc_key == "胖猫老板":
                # 只有胖猫金库产出这三种核心道具。
                frenzy_rare_item = random.choice(["混沌之核", "拉赫姆的残破核心", "奇迹的核心"])
                attacker_inventory.append(frenzy_rare_item)
                granted_items.append(frenzy_rare_item)
                loot_text += f"\n✨ 【绝世奇珍】 难以置信！你在金库的最深处摸到了一个散发着恐怖威压的【{frenzy_rare_item}】！"
                
            elif npc_key == "神秘商人":
                # 中坚挑战：掉落高阶功能性道具
                frenzy_rare_item = random.choice(["命运的交易凭证", "扭蛋机改造扳手", "时间的沙漏"])
                attacker_inventory.append(frenzy_rare_item)
                granted_items.append(frenzy_rare_item)
                loot_text += f"\n✨ 【狂热珍藏】 运气爆棚！你从商人的高级暗格里翻出了一个极其稀有的【{frenzy_rare_item}】！"
                
            elif npc_key == "流浪橘猫":
                # 新手挑战掉落消耗品，不产出核心道具。
                frenzy_rare_item = random.choice(["生长化肥", "幸运四叶草饼干", "未加工的宝石", "阳光猫薄荷饼干"])
                attacker_inventory.append(frenzy_rare_item)
                granted_items.append(frenzy_rare_item)
                loot_text += f"\n✨ 【意外惊喜】 橘猫的破纸箱底下居然藏着一个【{frenzy_rare_item}】！"
        else:
            # 正常掉落逻辑
            if force_epic_loot:
                drop_pool = "epic"
            elif roll_val < (0.05 + drop_bonus) * reward_modifier * retaliation_multiplier: 
                drop_pool = "epic"
            elif roll_val < (0.25 + drop_bonus) * reward_modifier * retaliation_multiplier: 
                drop_pool = "rare"
            elif roll_val < 0.60: 
                drop_pool = "common"
            
            if drop_pool:
                item_won = random.choice(npc_info["loot_pool"][drop_pool])
                attacker_inventory.append(item_won)
                granted_items.append(item_won)
                loot_text += f"\n🎁 特别搜刮！ 你摸到了一个【{item_won}】！"
            
        final_message = (
            f"以迅雷不及掩耳之势！你得手了！\n"
            f"--------------------\n"
            f"【大获全胜】你获得了【{actual_reward}】条小鱼干！{loot_text}\n"
            f"年年在一旁欢呼：“干得漂亮！这就是我们的暗巷法则喵！”"
        )
        
    else:
        # 突袭失败
        if is_guaranteed_escape:
            settle_npc_raid(
                attacker_id, npc_key, cost=actual_cost,
                consume_items=consumed_items, reset_alert=reset_alert,
            )
            consume_item("小鱼干", actual_cost)
            for item in consumed_items:
                consume_item(item, 1)
            await matcher.finish("你暴露了！但凭借极其缺德的道具和完美的撤退路线，你全身而退，没留下任何把柄！")
            return
            
        # 主动时间回溯
        if used_item_name in ["时间的沙漏", "重置时钟"]:
            # 情报费与回溯处于同一结算中，因此失败时不产生扣费流水。
            settle_npc_raid(
                attacker_id, npc_key, cost=0,
                consume_items=consumed_items, reset_alert=reset_alert,
            )
            for item in consumed_items:
                consume_item(item, 1)

          # 触发时间刺客成就
            await grant_achievement(bot, event, attacker_id, "时间刺客")

            await matcher.finish(
                f"安保人员的警棍即将砸下的瞬间...你手中的【{used_item_name}】发出了耀眼的光芒！\n"
                f"“咔哒”一声，周围的一切开始倒流。你回到了动手前的暗巷角落。\n"
                f"--------------------\n"
                f"【时空回溯】本次行动被强行抹除！不仅免除了所有惩罚，连你支付的情报费都回到了口袋里！"
            )
            return

        # 【被动替身挡灾】
        if "替身玩偶" in attacker_inventory:
            attacker_inventory.remove("替身玩偶")
            consumed_items.append("替身玩偶")
            settle_npc_raid(
                attacker_id, npc_key, cost=actual_cost,
                consume_items=consumed_items, reset_alert=reset_alert,
            )
            consume_item("小鱼干", actual_cost)
            for item in consumed_items:
                consume_item(item, 1)
            await matcher.finish(
                f"你暴露了！安保人员恶狠狠地将你按在地上...\n"
                f"“砰！”的一阵白烟闪过，他们惊讶地发现手里只抓着一个残破的布娃娃！\n"
                f"（你的【替身玩偶】被触发并销毁了！）\n"
                f"--------------------\n"
                f"【替身挡灾】玩偶替你承受了所有的怒火，你虽然亏了情报费，但毫发无损地逃脱了，没有增加任何通缉值！"
            )
            return

        # 常规失败被抓，大笔罚款+高额通缉
        wanted_increase = random.randint(25, 40)
        penalty_amount = random.randint(*npc_info["penalty_range"])
        actual_loss = min(penalty_amount, max(0, attacker_data['fish_count'] - actual_cost))

        final_message = (
            f"事情不对劲...对方早有防备！\n\n"
            f"{npc_info['fail_msg']}\n"
            f"🚨 你的脸被拍了个正着！(通缉值飙升了 {wanted_increase} 点)\n"
            f"--------------------\n"
            f"【行动失败】你不仅亏了情报费，还额外损失了【{actual_loss}】条小鱼干！"
        )

# 10. --- 通缉值结算与制裁系统
    settlement_wanted = attacker_data.get('wanted_level', 0)
    freeze_time = None
    freeze_days = 0
    favorability_loss = 0
    vault_bailout_cap = 0
    hit_wanted_limit = False
    if wanted_increase > 0:
        current_wanted = attacker_data.get('wanted_level', 0)
        new_wanted = current_wanted + wanted_increase
        
        if new_wanted >= MAX_WANTED_LEVEL:
            hit_wanted_limit = True
            # 随机冻结 1 到 2 天
            freeze_days = random.randint(1, 2)
            freeze_time = time.time() + (freeze_days * 86400)
            favorability_loss = 50
            vault_bailout_cap = 5000
            settlement_wanted = 0
            pending_achievements.append("银铛入狱")
        else:
            settlement_wanted = new_wanted
            final_message += f"\n⚠️ 当前通缉值：{new_wanted}/{MAX_WANTED_LEVEL} (满100将查封银行)"

    settlement = settle_npc_raid(
        attacker_id, npc_key, cost=actual_cost,
        consume_items=consumed_items, grant_items=granted_items,
        reward=actual_reward, penalty=penalty_amount,
        wanted_level=settlement_wanted, bank_frozen_until=freeze_time,
        favorability_delta=-favorability_loss,
        alert_delta=alert_increase, reset_alert=reset_alert,
        vault_bailout_cap=vault_bailout_cap,
        record_trader_grudge=(npc_key == "神秘商人"),
    )
    consume_item("小鱼干", actual_cost + settlement['actual_penalty'])
    for item in consumed_items:
        consume_item(item, 1)
    if actual_reward:
        produce_item("小鱼干", actual_reward)
    for item in granted_items:
        produce_item(item, 1)
    if penalty_amount and settlement['actual_penalty'] != actual_loss:
        final_message = final_message.replace(
            f"【{actual_loss}】条小鱼干", f"【{settlement['actual_penalty']}】条小鱼干"
        )
    for achievement_name in pending_achievements:
        await grant_achievement(bot, event, attacker_id, achievement_name)

    if hit_wanted_limit:
        final_message += (
            f"\n\n🚨 【高能警报：治安大队上门】\n"
            f"（门外传来极其粗暴的砸门声，治安官怒吼着要将你强行带走查办！）\n"
            f"（你惊慌失措地躲在屋里，却听到门外传来了年年发着抖的声音）\n"
            f"“不、不许抓他！他欠的债和罚款，年年替他交！”\n\n"
            f"（伴随着一声清脆的陶罐碎裂声，那是她最宝贝的画着猫爪的小猪存钱罐...治安官冷哼一声，拿走了一大把小鱼干离开了。）\n"
            f"（门被轻轻推开，年年红着眼睛，平时梳理得顺滑的毛发有些凌乱。她没有像往常那样傲娇地吐槽你，只是静静地看着你）\n"
            f"“笨蛋……大笨蛋！明明说好了要一起安稳地建造家园的，为什么要去做那种坏事……”\n"
            f"“我的小鱼干没有了没关系，可是……可是如果你被抓走了，年年又要变成一个人了……”\n"
            f"“我今天不想理你了……真的不想了。”\n"
            f"--------------------\n"
            f"💔 【心碎的守护】\n"
            f"时空管理局依然查封了你的银行账户【{freeze_days}天】！\n"
            f"年年为了保护你，垫付了巨额保释金，【年年小金库】损失了 {settlement['actual_vault_loss']} 条小鱼干！\n"
            f"📉 年年对你的好感度暴跌了 {favorability_loss} 点！(当前好感: {settlement['favorability_after']})"
        )

    await matcher.finish(final_message)


# ---
# 暗巷善后：劳改、贿赂和保释。
# ---

bribe_matcher = on_command("暗巷打点", aliases={"贿赂治安官", "消除通缉"}, priority=4, block=True)

@bribe_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    arg_text = args.extract_plain_text().strip()
    
    current_wanted = user_data.get('wanted_level', 0)
    is_frozen = time.time() < user_data.get('bank_frozen_until', 0)
    
    if current_wanted <= 0 and not is_frozen:
        await matcher.finish("“你现在是个遵纪守法的良民喵，不需要打点任何人哦！”")
        return
        
    if not arg_text:
        await matcher.finish(
            "“嘘...你想找治安官‘通融’一下吗？”\n"
            "（年年压低声音，递给你一张小纸条）\n"
            "▶ 使用「/暗巷打点 [物品名]」来疏通关系。\n"
            "可用物资：豪华封口小鱼干、送给朋友的猫爪糖、老式相机、一卷胶卷、神罚豁免券。\n"
            "▶ 【新增】如果没有物资，你可以尝试花重金捞人：发送「/暗巷打点 保释金」"
        )
        return

    used_item = arg_text
    inventory = user_data.get('inventory', [])
    result_text = ""
    
    # 钞能力保释系统 (专为高阶玩家设计)
    if used_item == "保释金":
        if not is_frozen:
            await matcher.finish("“你又没被查封账户，交什么天价保释金？钱多烧的喵？”")
            return
            
        bail_cost = 3000 # 高额保释金的判定门槛。
        if user_data['fish_count'] < bail_cost:
            await matcher.finish(f"“时空管理局的特批保释金可是明码标价的：{bail_cost}条小鱼干！你这穷光蛋还是老老实实去捡垃圾劳改吧！”")
            return
            
        # 支付费用并解除限制。
        user_data['fish_count'] -= bail_cost
        consume_item("小鱼干", bail_cost)
        user_data['wanted_level'] = 0
        user_data['bank_frozen_until'] = 0.0
        
        update_user_assets_hybrid(user_id, {
            'fish_count': user_data['fish_count'],
            'wanted_level': 0,
            'bank_frozen_until': 0.0
        })

        await grant_achievement(bot, event, user_id, "钞能力")
        
        await matcher.finish(
            f"你咬了咬牙，向治安官的私人匿名账户里打入了【{bail_cost}】条小鱼干...\n"
            f"“咳咳，鉴于你‘认错态度良好’，之前的误会就解除了，档案已销毁。”\n"
            f"--------------------\n"
            f"💰 【金钱开道】你的账户已强行解封，所有通缉记录清零！"
        )
        return

    # 以下为实体道具判定
    if used_item not in inventory:
        await matcher.finish(f"“你口袋里根本没有【{used_item}】！难道你想空手套白狼？”")
        return

    valid_bribe_items = ["豪华封口小鱼干", "送给朋友的猫爪糖", "老式相机", "一卷胶卷", "神罚豁免券"]
    if used_item not in valid_bribe_items:
        await matcher.finish("“治安官可不稀罕这种破铜烂铁...换点有价值的或者‘能要挟他’的东西来吧！”")
        return

# 每日每种道具仅限一次校验
    today_str = time.strftime("%Y-%m-%d", time.localtime())
    daily_bribe_usage = user_data.get('daily_bribe_usage', {'date': '1970-01-01', 'items': {}})
    
    # 跨天重置
    if daily_bribe_usage.get('date') != today_str:
        daily_bribe_usage = {'date': today_str, 'items': {}}

    # 校验今天是否已经用过该道具
    if daily_bribe_usage['items'].get(used_item, 0) >= 1:
        await matcher.finish(f"“治安官今天已经收过你的【{used_item}】了！风声紧，相同的打点套路一天只能用一次喵，换个别的东西试试吧！”")
        return
        
    # 记录该道具今日已使用
    daily_bribe_usage['items'][used_item] = 1
    # ---


    # 顶级免罪符
    if used_item == "神罚豁免券":
        user_data['wanted_level'] = 0
        user_data['bank_frozen_until'] = 0.0 # 强制解封
        result_text = (
            f"你将闪闪发光的【神罚豁免券】拍在治安官的桌子上。\n"
            f"对方瞬间吓得冷汗直流，立刻在系统里抹除了你的名字！\n"
            f"--------------------\n"
            f"👑 【权限碾压】通缉记录已清零！银行冻结已强行解除！"
        )
        
    # 敲诈勒索
    elif used_item in ["老式相机", "一卷胶卷"]:
        user_data['wanted_level'] = 0
        user_data['bank_frozen_until'] = 0.0 

        result_text = (
            f"你悄悄把治安官拉到角落，拿出了【{used_item}】...\n"
            f"“看看这个，你上班时间偷吃年年高级小鱼干的画面，拍得可清楚了。”\n"
            f"治安官脸色惨白，夺过你的道具直接销毁，并在终端上疯狂操作。\n"
            f"--------------------\n"
            f"📸 【黑吃黑】要挟成功！你的通缉值已彻底清零，银行账户已全面解封！"
        )
        
    # 常规贿赂
    elif used_item in ["豪华封口小鱼干", "送给朋友的猫爪糖"]:
        if is_frozen:
            await matcher.finish("“你的账户都已经被查封了，这点小恩小惠治安官根本不敢收！试试去交「保释金」或者用「/申请劳改」吧！”")
            return

# 根据道具类型动态决定降低的数值
        if used_item == "送给朋友的猫爪糖":
            reduce_amount = 5
        else:
            reduce_amount = 30 # 豪华封口小鱼干保持原有的 30 点
        # ---
        
        user_data['wanted_level'] = max(0, current_wanted - reduce_amount)
        result_text = (
            f"你趁着夜色将美味的【{used_item}】塞进了治安官的口袋。\n"
            f"对方满意地舔了舔嘴唇，在案卷上随手划掉了几笔。\n"
            f"--------------------\n"
            f"🐟 【疏通成功】你的通缉值降低了 {reduce_amount} 点！当前通缉值: {user_data['wanted_level']}/100"
        )

    # 所有拒绝分支结束后才真正消费，避免冻结状态下产生虚假消耗记录。
    inventory.remove(used_item)
    # 最终保存
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'wanted_level': user_data['wanted_level'],
        'bank_frozen_until': user_data.get('bank_frozen_until', 0),
        'daily_bribe_usage': daily_bribe_usage # 保存每日打点记录，交由 data_manager 兜底写入 extra_data
    })
    consume_item(used_item, 1)
    if used_item in ["老式相机", "一卷胶卷"]:
        await grant_achievement(bot, event, user_id, "黑吃黑")
    await matcher.finish(result_text)


# ---
# 劳改：每个垃圾减少 2 小时。
# ---

labor_matcher = on_command("申请劳改", aliases={"减刑", "缴纳罚款"}, priority=4, block=True)

@labor_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    
    current_time = time.time()
    frozen_until = user_data.get('bank_frozen_until', 0)
    is_frozen = current_time < frozen_until
    
    if not is_frozen:
        await matcher.finish("“咦？你的银行账户好好的呀，来申请什么劳改？难道你想免费给城市打扫卫生喵？”")
        return

    arg_text = args.extract_plain_text().strip().split()
    inventory = user_data.get('inventory', [])
    boot_count = inventory.count("破靴子")
    weed_count = inventory.count("水草")

    # 1. 玩家未输入参数，进行引导
    if not arg_text or len(arg_text) != 2:
        remaining_hours = int((frozen_until - current_time) / 3600) + 1
        await matcher.finish(
            "“时空管理局环境卫生处有规定哦！”\n"
            "（年年拿出一个小本本，煞有介事地对你宣读）\n"
            "“被查封账户的人员，可以通过参与义务社区劳动来减刑。上交极其珍贵的环境废料【破靴子】或【水草】，每一个可以减免 2 小时的冻结时间！”\n"
            f"（你当前拥有: 破靴子 x{boot_count}, 水草 x{weed_count}。剩余冻结时间约 {remaining_hours} 小时）\n"
            "▶ 请使用「/申请劳改 [破靴子/水草] [数量]」来为自己减刑吧！"
        )
        return

    # 2. 解析玩家要上交的物品和数量
    target_item = arg_text[0]
    try:
        quantity = int(arg_text[1])
        if quantity <= 0:
            raise ValueError
    except ValueError:
        await matcher.finish("“申请劳改的数量必须是正数呀！难不成你还想倒欠卫生处的垃圾吗？”")
        return

    if target_item not in ["破靴子", "水草"]:
        await matcher.finish("“环境卫生处只收【破靴子】和【水草】这种水底垃圾，别拿奇怪的东西来糊弄人呀！”")
        return

    owned_count = inventory.count(target_item)
    if owned_count < quantity:
        await matcher.finish(f"“你口袋里只有 {owned_count} 个【{target_item}】，数量不够呀，再去河边捞点吧！”")
        return

    # 3. 扣除道具
    for _ in range(quantity):
        inventory.remove(target_item)
    consume_item(target_item, quantity)
    
    # 4. 【数值平衡】减刑逻辑: 1个垃圾减 2 小时
    reduced_seconds = quantity * 7200
    new_frozen_until = frozen_until - reduced_seconds
    
    # 判断是否完全解封
    if new_frozen_until <= current_time:
        new_frozen_until = 0.0
        status_text = "🎉 【解封成功】你的刑期已满！银行账户已解除冻结，可以正常进行存取操作了！下次作案记得隐蔽点喵！"
    else:
        remaining_hours = int((new_frozen_until - current_time) / 3600) + 1
        reduced_hours = quantity * 2
        status_text = f"⏳ 【减刑成功】你上交了稀有废料，冻结时间大幅减少了 {reduced_hours} 小时！当前还剩约 {remaining_hours} 小时解封。"

    # 5. 更新数据库
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'bank_frozen_until': new_frozen_until
    })

    await grant_achievement(bot, event, user_id, "劳动标兵")
    
    # 6. 发送结果文案
    await matcher.finish(
        f"你忍着异味，将辛苦打捞上来的【{quantity}个{target_item}】堆在了环境卫生处的门口。\n"
        f"管理员看到这些极其稀缺的合成材料，眼睛都亮了，立刻在你的案卷上盖了一个‘重大立功’的印章。\n"
        f"“干得漂亮！这可是上头急需的物资！”\n"
        f"--------------------\n"
        f"{status_text}"
    )
