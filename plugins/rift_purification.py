import random
import time
import asyncio
from pathlib import Path
from nonebot import on_command, on_message, get_bot
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment
from nonebot.rule import Rule
from nonebot_plugin_apscheduler import scheduler
from .achievements import grant_achievement
from collections import Counter

from common.data_manager import get_or_create_user, get_all_users_data, get_rift_discovery_snapshot, log_item_stats, produce_item, consume_item, update_user_assets_hybrid, claim_collector_insight_first_blood, claim_doppelganger_insight_first_blood, settle_rift_purification, settle_rift_timeout, equip_user_item, commit_progression_operation, record_rift_monster_encounter
from common.rift_economy import (
    calculate_controlled_drop_chance,
    calculate_purification_success_chance,
    purification_spawn_candidates,
    rift_equipment_success_bonus,
)
from common.rift_collector import append_collector_record
from common.greenhouse_rules import record_greenhouse_source_progress
from common.config import bot_state, GROUPS_FOR_BROADCAST, refresh_bot_state_cache
from .rift_data import EQUIPMENT_STATS, UPGRADE_RECIPES, ARTISAN_FORGING_RECIPES, ENCHANTMENT_RECIPES, MONSTERS
from .rift_bestiary_data import (
    RIFT_BESTIARY_MILESTONE_REWARDS,
    RIFT_BESTIARY_MILESTONE_TITLES,
    RIFT_BESTIARY_REWARDS,
    format_bestiary_first_reward_notice,
    format_bestiary_milestone_notice,
)
# ---
# 1. 系统核心设定
# ---

# 净化冷却时间 (8小时)
PURIFY_COOLDOWN = 28800 

# ---
# 2. 核心功能函数
# ---

def _handle_collector_steal(
    inventory: list, original_lose_text: str, *, record_stats: bool = True
) -> tuple[list, str, str | None]:
    """公共封装：处理收藏家偷窃逻辑，避免探险与净化代码冗余"""
    lose_text = original_lose_text
    stolen_item = None
    # 收藏家真正危险的地方，就是他不理解玩家写在物品上的“稀有度”。
    # 背包里的每一格都有相同概率被盯上；唯一装备与剧情物也不例外。
    if inventory:
        stolen_item = random.choice(inventory)
        inventory.remove(stolen_item)
        if record_stats:
            consume_item(stolen_item, 1)
        steal_msg = (
            "🎒 年年摸了摸背包，耳朵一下压了下来。\n\n"
            f"【{stolen_item}】不见了。\n\n"
            "“收、收藏家真是个大坏蛋喵！先把剩下的东西护好，别再让它得手了！”"
        )
        if "你们甚至没看清丢了什么！" in lose_text:
            lose_text = lose_text.replace("你们甚至没看清丢了什么！", steal_msg)
        else:
            lose_text += f"\n\n{steal_msg}"
    else:
        empty_msg = "年年把空背包抖了抖：“什么都没有，它这次偷不到喵。”"
        if "你们甚至没看清丢了什么！" in lose_text:
            lose_text = lose_text.replace("你们甚至没看清丢了什么！", empty_msg)
        else:
            lose_text += f"\n\n{empty_msg}"
    return inventory, lose_text, stolen_item

def _generate_standard_loot(monster: dict, inventory: list, *, record_stats: bool = True, quantity_multiplier: int = 1) -> tuple[list, list]:
    """公共封装：处理常规战利品掉落计算"""
    loots = []
    quantity_multiplier = max(1, int(quantity_multiplier))
    for item_name, chance, min_q, max_q in monster["loot_table"]:
        controlled_chance = calculate_controlled_drop_chance(
            chance, 0.0, 0, item_name=item_name
        )
        if random.random() < controlled_chance:
            quantity = random.randint(min_q, max_q) * quantity_multiplier
            if record_stats:
                produce_item(item_name, quantity)
            for _ in range(quantity):
                inventory.append(item_name)
            loots.append(f" - {item_name} x{quantity}")
    return inventory, loots

def _handle_mimic_insight_drop(monster_id: str, insight_triggered: bool, inventory: list, current_override_text: str, *, record_stats: bool = True) -> tuple[list, str, list]:
    """公共封装：处理宝箱怪被看破时的古老金币特殊掉落"""
    loots = []
    override_text = current_override_text

    if insight_triggered and monster_id == "glitched_mimic":
        if random.random() < 0.3:
            if record_stats:
                produce_item("古老的金币", 1)
            inventory.append("古老的金币")
            loots.append(" - 古老的金币 x1（从卡住的箱盖里滚了出来）")
            override_text = (
                "卡住的箱盖忽然咳了一声，一枚旧金币叮当滚到年年脚边。\n"
                "她擦掉上面的灰，先对着光看了看，才塞进你手心："
                "“收好。下次换小鱼干的时候，记得分本小姐一点。”\n\n"
            )

    elif insight_triggered and monster_id == "the_collector":
        override_text = (
            "被钉住的影手猛地一缩，反把收藏袋扯开了。几件藏品滚了一地。\n"
            "年年护着背包蹲下来，只捡掉在你们这边的："
            "“它先伸的手。哼，这些就当赔礼。”\n\n"
        )
        
        possible_rewards = [
            ("虚空残渣", 20, 50),
            ("暗影晶体", 5, 15),
            ("混沌之核", 2, 5),
            ("遗落的星辉", 1, 2)
        ]
        
        chosen_rewards = random.sample(possible_rewards, random.randint(2, 3))
        for item_name, min_q, max_q in chosen_rewards:
            quantity = random.randint(min_q, max_q)
            if record_stats:
                produce_item(item_name, quantity)
            for _ in range(quantity):
                inventory.append(item_name)
            loots.append(f" - {item_name} x{quantity}（从扯开的收藏袋里掉落）")

    elif insight_triggered and monster_id == "doppelganger":
        override_text = (
            "碎掉的镜面没有立刻散去，只留下一片清清亮亮的倒影。\n"
            "年年先从里面看了看你，又扭头看看身边的你，小声嘀咕："
            "“还是会笑的这个顺眼。”\n\n"
        )
        if record_stats:
            produce_item("无瑕的倒影碎片", 1)
        inventory.append("无瑕的倒影碎片")
        loots.append(" - 无瑕的倒影碎片 x1（镜像崩裂后留下）")

    elif insight_triggered and monster_id == "chrono_wasp":
        override_text = (
            "年年一脚踩住乱跑的秒针，弯腰从钟纹里抠出一枚齿轮。\n\n"
            "“藏得还挺深。哼，还不是被本小姐翻出来啦！”\n\n"
        )
        if record_stats:
            produce_item("机械齿轮", 1)
        inventory.append("机械齿轮")
        loots.append(" - 机械齿轮 x1（从停住的钟纹里取下）")

    elif insight_triggered and monster_id == "origami_dragon":
        override_text = (
            "年年抱着小水壶躲开落下来的湿纸片，抬头冲纸龙做了个鬼脸。\n\n"
            "“谁让你把最软的地方折在胸口，笨龙！”\n\n"
        )
        if record_stats:
            produce_item("一张写着“笨蛋”的便利贴", 1)
        inventory.append("一张写着“笨蛋”的便利贴")
        loots.append(" - 一张写着“笨蛋”的便利贴 x1（藏在纸心里面）")

    return inventory, override_text, loots

def resolve_combat_core(
    user: dict,
    monster_difficulty: int,
    bond_power: int,
    base_success_chance: float,
    *,
    authoritative_result: bool | None = None,
    one_round_fumble_cap: bool = False,
) -> tuple[bool, str, bool, bool, bool]:
    """公共封装：快速战斗掷胜负骰；完整回合战斗直接采信战场结果。"""
    base_success_chance += rift_equipment_success_bonus(user)
    # 探险模块的成功率上限对齐与失手保护计算
    if bond_power > monster_difficulty * 1.5:
        final_success_chance = max(0.05, min(1.0, base_success_chance))
    elif bond_power > monster_difficulty:
        final_success_chance = max(0.05, min(0.95, base_success_chance))
    else:
        final_success_chance = max(0.05, min(1.0, base_success_chance))

    fumble_chance = 0.05
    
    is_win = False
    override_text = None
    victory_sword_procced = False
    rahmu_core_procced = False
    insight_triggered = False

    # 拉赫姆的残破核心特效判定
    if (
        authoritative_result is None
        and user.get('nian_equipment', {}).get('charm') == "拉赫姆的残破核心"
    ):
        if random.random() < 0.05:
            is_win = True
            rahmu_core_procced = True
            override_text = "【终焉吞噬】你身上的【拉赫姆的残破核心】突然脉动了一下，散发出一股令万物战栗的绝对死寂。眼前的敌人甚至连惨叫都未发出，便在规则层面上被彻底抹除了！\n“呜哇！刚刚...刚刚发生了什么？”年年吓了一跳，紧紧抱住你的手臂，“那个怪兽...突然就不见了！”\n\n"

    # 誓约胜利之剑的特效判定
    if (
        authoritative_result is None
        and not rahmu_core_procced
        and user.get('nian_equipment', {}).get('weapon') == "誓约胜利之剑"
    ):
        if bond_power < monster_difficulty and random.random() < 0.15:
            is_win = True
            victory_sword_procced = True
            override_text = "【誓约胜利之剑】感受到了你的决心与誓言！金色的光芒汇聚成洪流，将胜利带到了你的面前！\n\n"

    if not victory_sword_procced and not rahmu_core_procced:
        if authoritative_result is not None:
            # 完整回合战斗的生命、部位与阶段已经给出唯一结果，不能在结算时
            # 再掷一次旧系统胜负骰，更不能把已经打赢的战斗判成“失手”。
            is_win = bool(authoritative_result)
        elif one_round_fumble_cap:
            # 快速战斗只掷一次胜负骰。优势区间的 95% 上限本身就是
            # 5% 失手，不能再额外叠一枚 5% 骰变成 90.25%。
            if random.random() < final_success_chance:
                is_win = True
            elif (
                monster_difficulty < bond_power <= monster_difficulty * 1.5
                and final_success_chance >= 1.0 - fumble_chance
            ):
                override_text = "【失手】明明占据着优势，但你们却因一时大意而出现了致命失误，被敌人抓住了机会！\n\n"
        else:
            # “看破”不再由通用胜负骰触发；只有主动观察弱点成功才算看破。
            # 失手仅属于旧式一回合判定（净化/快速战斗），1.5 倍羁绊保护不失手。
            if monster_difficulty < bond_power <= (monster_difficulty * 1.5) and random.random() < fumble_chance:
                is_win = False
                override_text = "【失手】明明占据着优势，但你们却因一时大意而出现了致命失误，被敌人抓住了机会！\n\n"
            # 常规判定
            elif random.random() < final_success_chance:
                is_win = True

# ---
    # 永恒盟约之证 特效判定
    # 在所有判定结束后，如果结果为失败，且装备了该信物，有 25% 概率强制逆转败局
    # ---
    if (
        authoritative_result is None
        and not is_win
        and user.get('nian_equipment', {}).get('charm') == "永恒盟约之证"
    ):
        if random.random() < 0.25:
            is_win = True
            override_text = "【永恒盟约】就在致命的攻击即将落下之时，你们之间无形的羁绊化作了耀眼的绝对防御！法则的侵蚀被瞬间弹开，年年借着这股力量发起了绝地反击，逆转了死局！\n“只要和你在一起...我什么都不怕喵！”\n\n"

    return is_win, override_text, victory_sword_procced, rahmu_core_procced, insight_triggered


# 动态获取信物品阶对应的强化加成系数
def _get_enhance_bonus(item_name: str) -> int:
    tier_str = EQUIPMENT_STATS.get(item_name, {}).get("tier", "T1")
    tier_key = tier_str.split(" ")[0]
    # 根据品阶动态分配强化收益，品阶越高收益越恐怖
    bonus_map = {"T1": 2, "T2": 4, "T3": 6, "T4": 10, "T5": 15, "T6": 20, "T7": 30}
    return bonus_map.get(tier_key, 2)


def calculate_bond_power(user_data: dict) -> int:
    """计算总羁绊之力"""
    favor = user_data.get('favorability', 0)
    equipment = user_data.get('nian_equipment', {})
    equipment_levels = user_data.get('equipment_levels', {})
    artisan_upgrades = user_data.get('artisan_upgrades', {})
    refinements = user_data.get('equipment_refinements', {})
    unification_armor = equipment.get('armor') == "万法归一之袍"


    
    # 每5点好感度转化1点力量，好感度越高，转化率越关键
    power = 15 + max(0, favor // 5)
    
    # 计算装备加成
    for slot, item_name in equipment.items():
        if item_name and item_name in EQUIPMENT_STATS:
            base_power = EQUIPMENT_STATS[item_name].get('power', 0)
            if unification_armor and slot in {"weapon", "charm"}:
                base_power = int(round(base_power * 1.10))
            enhancement_level = equipment_levels.get(item_name, 0)
            artisan_level = artisan_upgrades.get(item_name, 0)
            refinement_level = refinements.get(item_name, 0)
            
            # 将固定的 2 替换为动态获取的加成数值
            enhance_bonus = _get_enhance_bonus(item_name)
            item_total_power = (base_power + (enhancement_level * enhance_bonus) + (artisan_level * 10))
            item_total_power = int(item_total_power * (1 + (refinement_level * 0.15)))
            power += item_total_power

    active_buffs = user_data.get('active_buffs', [])
    current_time = time.time()
    # 过滤掉已过期的Buff
    valid_buffs = [b for b in active_buffs if isinstance(b, dict) and b.get("expires_at", 0) > current_time]
    for buff in valid_buffs:
        power += buff.get("power_bonus", 0)


# 百分比乘算增幅 (支持虚空共生体等强力百分比技能)
    multiplier = 1.0
    for buff in valid_buffs:
        multiplier += buff.get("power_multiplier", 0.0)
    power = int(power * multiplier)
    # ---
            
    return power


def _purification_threat_text(bond_power: int, difficulty: int) -> str:
    ratio = float(bond_power) / max(1, int(difficulty))
    if ratio >= 1.5:
        return (
            "年年抬起下巴，尾巴尖愉快地打了个小卷："
            "“它的腿都在抖啦。放心交给本小姐，笨蛋只要负责喊得帅一点！”"
        )
    if ratio >= 1.0:
        return (
            "年年绕着裂口轻轻踩了半圈，蓝眸亮得像两粒小星星："
            "“能打，而且能打赢。哼哼，这可是本小姐亲自闻出来的！”"
        )
    if ratio >= 0.75:
        return (
            "年年的尾巴悄悄缠住你，嘴上仍旧不肯服软："
            "“有点难咬而已。你不许离开本小姐三步，听见没有？”"
        )
    if ratio >= 0.5:
        return (
            "年年炸起半圈猫毛，张开手臂挡在你前面："
            "“这家伙很凶……本小姐才没怕！只是你这只笨蛋必须听指挥。”"
        )
    return (
        "年年死死按住你的手，爪尖都紧张得冒了出来："
        "“不许冲。它现在会把我们咬疼的……先变强，再陪本小姐回来报仇。”"
    )


# ---
# 3. 裂隙出现与净化指令
# ---

async def handle_rift_taunt(monster_id: str, spawn_time: float):
    """处理裂隙怪物长时间未被净化时的嘲讽事件"""
    # 设定等待时间：15分钟 (900秒)
    await asyncio.sleep(900)
    
    # 睡醒后检查裂隙是否还在，且是否还是原来那个怪物（防止在这15分钟内被打了又刷了新的）
    active_rift = bot_state.get("active_rift")
    if not active_rift or active_rift.get("spawn_time") != spawn_time:
        return
        
    bot = get_bot()
    monster = MONSTERS.get(monster_id)
    if not monster:
        return
        
    # 获取特定的嘲讽文本，如果没有则使用带有怪物名字的随机通用嘲讽
    taunt_text = monster.get("flavor_text", {}).get("taunt")
    if not taunt_text:
        default_taunts = [
            f"【{monster['name']}】在裂隙中肆无忌惮地散发着威压：“还以为这个世界有多强的守护者，原来只是一群连门都不敢出的懦夫。”",
            f"暗影裂隙的裂口变得更大了，【{monster['name']}】发出轻蔑的哼声：“十五分钟了。既然你们放弃了抵抗，那可就别怪我对这个世界做什么了。”",
            f"【{monster['name']}】在裂隙边缘探出头来，周围的空气凝结成冰霜：“这就是你们所谓的羁绊？在真正的恐惧面前，连挺身而出的勇气都没有吗？”"
        ]
        taunt_text = random.choice(default_taunts)
        
    # 包装最终的消息，加上年年被气到的互动
    taunt_message = (
        f"💢 裂隙异常活跃 💢\n"
        f"--------------------\n"
        f"距离裂隙出现已经过去了15分钟，净化者们迟迟没有现身...\n\n"
        f"{taunt_text}\n\n"
        f"（年年气得尾巴上的毛都炸开了，她用力跺着脚：“可恶！气死本猫娘了！两脚兽，你听见它说什么了吗？！快用「/净化裂隙」去教训它！我要把它揍成猫抓板！”）"
    )
    
    for group_id in GROUPS_FOR_BROADCAST:
        try:
            await bot.send_group_msg(group_id=int(group_id), message=taunt_message)
            await asyncio.sleep(1)
        except Exception as e:
            print(f"向群 {group_id} 发送裂隙嘲讽通知失败: {e}")


# ---
    # 阶段5分钟倒计时：裂隙生物开始破坏现实世界
    # ---
    await asyncio.sleep(300)
    
    # 再次检查裂隙是否还在（这5分钟内有没有被玩家净化掉）
    current_rift = bot_state.get("active_rift")
    if not current_rift or current_rift.get("spawn_time") != spawn_time:
        return # 已经被打败或者刷了新的，终止破坏

    print(f"[暗影裂隙] 警告：裂隙未被净化，生物彻底失控，开始破坏现实世界！")
    
    # 1. 破坏年年的存钱罐，夺取小鱼干
    current_bank = bot_state.get("niannian_piggy_bank", 0)
    stolen_amount = 0
    
    if current_bank > 0:
        # 随机夺取 10% 至 30%，范围限制在 10 至 2000 条。
        steal_ratio = random.uniform(0.1, 0.3)
        stolen_amount = min(int(current_bank * steal_ratio), 2000)
        stolen_amount = max(stolen_amount, 10) 
        stolen_amount = min(stolen_amount, current_bank) # 扣除数量不超过余额。
        
    active_event = {
        "name": "深渊污染", 
        "type": "debuff",
        "multiplier": 1.5,
        "end_time": time.time() + 3600,
        "start_message": "裂隙生物引发了深渊污染！",
        "end_message": "深渊气息终于消散了。"
    }
    settlement = settle_rift_timeout(
        expected_spawn_time=spawn_time,
        now=time.time(),
        vault_loss_cap=stolen_amount,
        runtime_updates={"active_event": active_event, "current_mood": "伤感"},
    )
    if settlement is None:
        return
    refresh_bot_state_cache()
    stolen_amount = settlement["actual_vault_loss"]

    # 4. 根据是否抢到钱，组合不同的剧情播报文本
    if stolen_amount > 0:
        money_text = f"它无情地打碎了年年画着猫爪的存钱罐，抢走了 {stolen_amount} 条小鱼干！\n\n"
        cry_text = f"年年瘫坐在满地碎片里，眼眶通红。她一边拼命把剩下的硬币护在怀里，一边委屈地抽泣：“大笨蛋两脚兽...为什么不来帮忙...明明说好了会一直保护我的...这可是我辛辛苦苦才攒下来的...”\n\n"
    else:
        money_text = f"它试图打碎年年的存钱罐，发现里面空空如也后气急败坏地在屋子里一通乱砸！\n\n"
        cry_text = f"年年瘫坐在地上，眼眶通红。虽然小鱼干没被抢走，但她依然委屈得直掉眼泪，脑海里似乎闪过了某些可怕的往事：“大笨蛋两脚兽...为什么不来帮忙...明明说好了会保护我的...那个怪物好可怕...”\n\n"

    destruction_message = (
        f"🚨 裂隙彻底失控！界限已被突破！ 🚨\n"
        f"--------------------\n"
        f"“呜哇啊啊啊！我的小鱼干！我的小猪存钱罐！！”\n"
        f"伴随着年年撕心裂肺的哭喊，裂隙中的【{monster['name']}】冲入了现实！\n"
        f"{money_text}"
        f"不仅如此，它留下的深渊气息还严重污染了我们的鱼塘...（鱼塘受到强力诅咒，水质急剧恶化，持续 1 小时！）\n\n"
        f"{cry_text}"
        f"（裂隙怪物作恶后已逃回深渊，裂隙关闭。请务必去好好安慰一下受伤的年年，你可以使用/年年存钱罐查看年年仅剩的财产...）"
    )

    # 5. 广播惨剧
    for group_id in GROUPS_FOR_BROADCAST:
        try:
            final_msg = destruction_message
            if stolen_amount > 0:
                final_msg += MessageSegment.image((Path(__file__).resolve().parents[1] / "data/images/11111.png").as_uri())
            await bot.send_group_msg(group_id=int(group_id), message=final_msg)
            await asyncio.sleep(1)
        except Exception as e:
            print(f"向群 {group_id} 发送裂隙破坏通知失败: {e}")

# ---
# 3. 裂隙出现与净化指令
# ---

# 定时任务：随机出现暗影裂隙
@scheduler.scheduled_job("interval", hours=4, id="rift_spawn_job")
async def spawn_rift_randomly():
# 防御睡眠检查，如果年年正在睡觉，则立刻阻断裂隙生成
    if bot_state.get("is_sleeping", False):
        print("[暗影裂隙] 任务跳过，因为年年正在睡眠中。")
        return

    # 仅在当前没有裂隙时才尝试生成
    if bot_state.get("active_rift"):
        return
        
# 设定一个生成概率，例如 25%
    if random.random() < 0.25:
        bot = get_bot()
        
        # 核心机制动态世界等级过滤
        # 1. 遍历数据库，获取全服玩家的最高羁绊之力作为“世界探索进度”
        all_users = get_all_users_data()
        max_server_power = 0
        if all_users:
            # 复用你写好的 calculate_bond_power 函数，计算全服战力天花板
            max_server_power = max(calculate_bond_power(u) for u in all_users)
        
        # 2. 设定“挑战跨度” (允许出现的怪物难度 = 全服最高战力 + 400)
        # 3. 同时应用上下界，并让接近世界战力的怪物更容易出现。
        available_monsters, spawn_weights = purification_spawn_candidates(MONSTERS, max_server_power)
        
        # 4. 兜底机制：如果全服没人或出现异常，强制保留初始小怪
        if not available_monsters:
            available_monsters = ["whispering_shadow"]
            spawn_weights = [1.0]

        # 5. 从符合进度的池子中随机抽取
        monster_id = random.choices(available_monsters, weights=spawn_weights, k=1)[0]
        monster_name = MONSTERS[monster_id]["name"]
        
# 保存裂隙状态及生成时间 spawn_time。
        spawn_time = time.time()
        bot_state["active_rift"] = {
            "monster_id": monster_id,
            "spawn_time": spawn_time
        }
        print(f"[暗影裂隙] 已生成新的裂隙，内部是：{monster_name}")
        
        # 启动后台倒计时任务，用于15分钟后的嘲讽
        asyncio.create_task(handle_rift_taunt(monster_id, spawn_time))
        
        # 广播裂隙出现的消息
        rift_message = (
            f"🚨 警告！空间出现异常撕裂！ 🚨\n"
            f"--------------------\n"
            f"“呜哇！两脚兽你快看那里！”年年紧紧抓着你的衣角，尾巴上的毛全炸了起来，“有、有奇怪的裂隙打开了！”\n"
            f"裂隙深处传来了「{monster_name}」的混乱气息...似乎有非常危险的家伙正在试图挤进我们的世界。\n"
            f"“喂！你还在发什么呆呀！如果本猫娘的零食仓库被它毁了，我绝对饶不了你！”她虽然嘴上超凶，但身体却诚实地躲在了你身后。\n"
            f"👉 快发送「/净化裂隙」或「净化」，和年年一起守护这个世界（以及她的小鱼干）吧！"
        )
        for group_id in GROUPS_FOR_BROADCAST:
            try:
                await bot.send_group_msg(group_id=int(group_id), message=rift_message)
                await asyncio.sleep(1)
            except Exception as e:
                print(f"向群 {group_id} 发送裂隙出现通知失败: {e}")

# 净化指令
purify_matcher = on_command("净化裂隙", aliases={"净化"}, priority=4, block=True)

@log_item_stats
@purify_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    base_inventory = list(user.get('inventory', []))
    
    # 检查当前是否有裂隙
    active_rift = bot_state.get("active_rift")
    if not active_rift:
        await matcher.finish(
            "年年趴在裂隙边听了半天，只听见自己的肚子“咕噜”一声。\n"
            "她飞快捂住小肚皮，红着脸瞪你："
            "“看、看什么！坏家伙今天没来，正好陪本小姐去吃小鱼干。”"
        )
        return
        
    # 冷却检查
    last_purify_time = user.get('last_purify_time', 0)
    if time.time() - last_purify_time < PURIFY_COOLDOWN:
        remaining = int(PURIFY_COOLDOWN - (time.time() - last_purify_time))
        hours, rem = divmod(remaining, 3600)
        minutes, _ = divmod(rem, 60)
        await matcher.finish(
            "年年把额头贴上你的手背，耳朵累得软趴趴的，"
            "嘴上却还要小声逞强："
            f"“本小姐只是爪子有一点酸……再陪我歇 {hours}小时{minutes}分钟。"
            "这不是撒娇，是很重要的作战午睡！”"
        )
        return

    # 开始净化
    monster_id = active_rift["monster_id"]
    monster = MONSTERS[monster_id]
    lens_result = record_rift_monster_encounter(
        user_id,
        monster_id=monster_id,
        floor=None,
        consume_lens_charge=True,
    )
    lens_percent = int(lens_result.get("reduction_percent", 0))
    monster_difficulty = int(monster["difficulty"])
    lens_text = ""
    if lens_percent:
        monster_difficulty = max(
            1, int(round(monster_difficulty * (1.0 - lens_percent / 100.0)))
        )
        lens_text = (
            "\n\n透视镜里的幽蓝猫瞳忽然睁开，一口咬住怪物的影子。"
            "那股压得人喘不过气的气势顿时瘪了下去。\n"
            "年年抱着镜框，尾巴得意得左摇右晃："
            f"“辛德的火加上本小姐的眼光，先咬掉它 {lens_percent}% 的威风！"
            "现在轮到你夸我啦。”"
        )
    
    await matcher.send(
        "你刚向裂隙迈出一步，年年便主动把小手塞进你的掌心。"
        "她仰着脸哼了一声：“牵紧哦。是怕你走丢，不是本小姐害怕。”"
    )
    await asyncio.sleep(2)
    
    bond_power = calculate_bond_power(user)
    
    await matcher.send(
        monster["flavor_text"]["encounter"]
        + lens_text
        + "\n\n"
        + _purification_threat_text(bond_power, monster_difficulty)
    )
    await asyncio.sleep(2)
    
    # 战斗结算
    success_chance = calculate_purification_success_chance(
        bond_power, monster_difficulty
    )
    
    # ---
    # 【失手与看破机制】
    # ---
    is_win, override_text, victory_sword_procced, rahmu_core_procced, insight_triggered = resolve_combat_core(
        user, monster_difficulty, bond_power, success_chance
    )
    
    # 结算成功后再发放成就，避免数据库状态变化时出现部分奖励。
    post_achievements = []
    if rahmu_core_procced:
        post_achievements.append("终焉的注视")
    if victory_sword_procced:
        post_achievements.append("誓约之光")
    if insight_triggered:
        post_achievements.append("绝境看破")
    if not is_win and override_text and "失手" in override_text:
        post_achievements.append("阴沟翻船")
    if is_win:
        # 胜利
        inventory = list(base_inventory)

        # 净化没有“观察弱点”输入，因此不能触发看破掉落或首破奖励。
        mimic_loots = []
        first_reward_candidates = {}

        win_text = (override_text or "") + monster["flavor_text"]["win"]
        loot_text = "\n\n【净化成功！获得了被驱散的虚空物质】:\n"
        loots = mimic_loots
        
        inventory, generated_loots = _generate_standard_loot(
            monster, inventory, record_stats=False
        )
        loots.extend(generated_loots)
        
        if not loots:
            loot_text += "  （可惜，虚空造物彻底湮灭了，什么都没留下...）"
        else:
            loot_text += "\n".join(loots)

       # 【月神之眷 Buff 检查与应用】
        active_buffs_copy = list(user.get('active_buffs', [])) 
        current_time = time.time()
        for buff in active_buffs_copy:
            if isinstance(buff, dict) and buff.get("name") == "月神之眷" and buff.get("expires_at", 0) > current_time:
                bonus_loot_text = "\n\n🌙【月神之眷】的祝福生效了！你的战利品在月光下增多了！"
                bonus_items = []
                for item_name, chance, min_q, max_q in monster["loot_table"]:
                     if any(item_name in loot_str for loot_str in loots):
                        inventory.append(item_name)
                        bonus_items.append(f" - {item_name} x1 (额外)")

                if bonus_items:
                     loot_text += bonus_loot_text + "\n" + "\n".join(bonus_items)
                     post_achievements.append("月下拾遗")
                break 

        try:
            settlement = settle_rift_purification(
                user_id,
                expected_monster_id=monster_id,
                expected_spawn_time=active_rift["spawn_time"],
                now=time.time(),
                cooldown_seconds=PURIFY_COOLDOWN,
                outcome="win",
                base_inventory=base_inventory,
                final_inventory=inventory,
                first_reward_candidates=first_reward_candidates,
                bestiary_monster_ids=[monster_id],
                bestiary_rewards=RIFT_BESTIARY_REWARDS,
                bestiary_milestone_rewards=RIFT_BESTIARY_MILESTONE_REWARDS,
                bestiary_milestone_titles=RIFT_BESTIARY_MILESTONE_TITLES,
            )
        except ValueError:
            await matcher.finish(
                "年年扑下去时，那只影子竟先一步“啵”地缩没了。"
                "她落地后立刻抱住你的背包，仔细嗅了两圈："
                "“哼，被别人抢先啦！这次没有记休息时间，也没有往你包里乱塞东西。"
                "等下一道裂口，本小姐一定先抓到。”"
            )
            return
        refresh_bot_state_cache()

        try:
            source_result = record_greenhouse_source_progress(
                user_id,
                "rift_purification",
                event_key=f"purification:{monster_id}:{active_rift['spawn_time']}",
            )
            if source_result.get("status") == "encounter":
                win_text += "\n\n" + str(source_result.get("notice", ""))
        except Exception as error:
            print(f"[梦境温室联动] 裂隙净化来客记录失败: {error}")

        inventory_delta = Counter(inventory) - Counter(base_inventory)
        inventory_loss = Counter(base_inventory) - Counter(inventory)
        for item_name, count in inventory_delta.items():
            produce_item(item_name, count)
        for item_name, count in inventory_loss.items():
            consume_item(item_name, count)
        if settlement["bonus_fish"]:
            produce_item("小鱼干", settlement["bonus_fish"])
        if settlement.get("bestiary_bonus_fragments"):
            produce_item(
                "裂隙碎片", settlement["bestiary_bonus_fragments"]
            )

        post_achievements.append("暗影猎手")
        for achievement_name in dict.fromkeys(post_achievements):
            try:
                await grant_achievement(bot, event, user_id, achievement_name)
            except Exception as error:
                print(f"[净化成就补发警告] {achievement_name}: {error}")
        await matcher.send(win_text + loot_text)
        bestiary_notice = "\n\n".join(filter(None, [
            format_bestiary_first_reward_notice(
                settlement.get("bestiary_first_rewards", [])
            ),
            format_bestiary_milestone_notice(
                settlement.get("bestiary_claimed_milestones", [])
            ),
        ]))
        if bestiary_notice:
            await matcher.send(bestiary_notice)
        await asyncio.sleep(1)
        user_name = event.sender.card or event.sender.nickname
        await bot.send_group_msg(group_id=event.group_id, message=f"🎉净化完成🎉\n在净化者【{user_name}】与年年的努力下，暗影裂隙已被成功关闭，世界的和平被守护了！")
        
    else:
        # 失败
        # 将特殊提示文本加在前面，并为“失手”定制失败描述
        if override_text:
            lose_text = override_text + "这次意外的失手让你们的努力付诸东流，只能狼狈撤退。"
        else:
            lose_text = monster["flavor_text"]["lose"]

        inventory = list(base_inventory)
        collector_updates = {}
        if monster_id == "the_collector":
            inventory, lose_text, stolen_item = _handle_collector_steal(
                inventory, lose_text, record_stats=False
            )
            if stolen_item:
                records, recovery = append_collector_record(
                    user.get("collector_stolen_items", []),
                    stolen_item,
                    floor=7,
                )
                collector_updates["collector_stolen_items"] = records
                cost = recovery["cost"]
                lose_text += (
                    f"\n【藏品追踪】它的影子还没有彻底闭合。"
                    f"在 30 分钟内使用 /追回藏品，可用暗影晶体×"
                    f"{cost['items']['暗影晶体']}、裂隙碎片×{cost['rift_fragments']}"
                    "闯进收藏室，把原物抢回来。"
                )
        
# 挑战失败，裂隙生物直接突破界限进行破坏！
        current_bank = bot_state.get("niannian_piggy_bank", 0)
        stolen_amount = 0
        
        if current_bank > 0:
            # 夺取小猪存钱罐的钱 (10%~30%)
            steal_ratio = random.uniform(0.1, 0.3)
            stolen_amount = min(int(current_bank * steal_ratio), 2000)
            stolen_amount = max(stolen_amount, 10) 
            stolen_amount = min(stolen_amount, current_bank) # 保底不扣成负数

        active_event = {
            "name": "深渊污染", 
            "type": "debuff",
            "multiplier": 1.5,
            "end_time": time.time() + 3600,
            "start_message": "裂隙生物击败了守护者，引发了深渊污染！",
            "end_message": "深渊气息终于消散了。"
        }
        
        # 玩家自身的惩罚（混乱中掉落一点自己的鱼干，并额外掉好感）
        fish_loss = random.randint(20, 500)
        favor_loss = random.randint(10, 30)
        try:
            settlement = settle_rift_purification(
                user_id,
                expected_monster_id=monster_id,
                expected_spawn_time=active_rift["spawn_time"],
                now=time.time(),
                cooldown_seconds=PURIFY_COOLDOWN,
                outcome="loss",
                base_inventory=base_inventory,
                final_inventory=inventory,
                fish_loss=fish_loss,
                favor_loss=favor_loss,
                vault_loss_cap=stolen_amount,
                loss_runtime_updates={"active_event": active_event, "current_mood": "伤感"},
                loss_player_updates=collector_updates,
            )
        except ValueError:
            await matcher.finish(
                "年年刚要护着你撤退，那道影子却突然被别处的光拽走了。"
                "她把你的口袋一个个按紧，认真得鼻尖都皱起来："
                "“这场没算数。没有记休息时间，也没有扣惩罚。"
                "本小姐才不许一只逃跑的怪物占你便宜！”"
            )
            return
        refresh_bot_state_cache()
        stolen_amount = settlement["actual_vault_loss"]
        fish_loss = settlement["actual_fish_loss"]
        if fish_loss:
            consume_item("小鱼干", fish_loss)
        for item_name, count in (Counter(base_inventory) - Counter(inventory)).items():
            consume_item(item_name, count)
        for achievement_name in dict.fromkeys(post_achievements):
            try:
                await grant_achievement(bot, event, user_id, achievement_name)
            except Exception as error:
                print(f"[净化成就补发警告] {achievement_name}: {error}")
        
        # 构建惨剧文本，确保人设绝不OOC (贴合年年哭泣和傲娇的软弱感)
        if stolen_amount > 0:
            tragedy_text = f"由于你们的防线崩溃，【{monster['name']}】冲入了现实！它无情地打碎了年年画着猫爪的存钱罐，抢走了 {stolen_amount} 条小鱼干！\n并且它留下的深渊气息严重污染了鱼塘（持续 1 小时）！"
        else:
            tragedy_text = f"由于你们的防线崩溃，【{monster['name']}】冲入了现实！它在屋子里一通乱砸，虽然没抢到钱，但它留下的深渊气息严重污染了鱼塘（持续 1 小时）！"
            
        final_reply = (
            f"{lose_text}\n\n"
            f"🚨 警告！防线彻底崩溃！ 🚨\n"
            f"{tragedy_text}\n\n"
            f"（你们被迫撤退，你自己在混乱中也丢失了 {fish_loss} 条小鱼干...\n"
            f"年年瘫坐在满地碎片里，眼眶通红地抽泣着：“大笨蛋两脚兽...明明说好了会保护我的...我的小猪存钱罐...呜呜呜...” 好感度-{favor_loss}）"
        )

        final_msg = final_reply
        if stolen_amount > 0:
                final_msg += MessageSegment.image((Path(__file__).resolve().parents[1] / "data/images/11111.png").as_uri())

        await matcher.finish(final_msg)

# ---
# 4. 装备管理指令
# ---

# 装备指令
equip_matcher = on_command("装备", aliases={"穿戴"}, priority=5, block=True)
@equip_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_equip = args.extract_plain_text().strip()

    if not item_to_equip:
        await matcher.finish("你要为年年装备什么信物呀？\n（使用「/我的装备」可以查看当前穿戴和羁绊之力哦！）")
        return
        
    if item_to_equip not in EQUIPMENT_STATS:
        await matcher.finish(f"“这个...好像不是能给予我力量的信物喵。”年年歪了歪头，表示【{item_to_equip}】不能装备。")
        return
        
    item_stats = EQUIPMENT_STATS[item_to_equip]
    item_type = item_stats["type"]
    try:
        equip_result = equip_user_item(user_id, item_to_equip, item_type)
    except ValueError as error:
        if "missing" in str(error):
            await matcher.finish(f"你的背包里没有【{item_to_equip}】哦。")
            return
        raise

    unequipped_item = equip_result.get("previous_item")
    
    power_gain = item_stats.get('power', 0)

    updated_user_data = get_or_create_user(user_id)
    final_equipment = updated_user_data.get('nian_equipment', {})
    if final_equipment.get('weapon') and final_equipment.get('armor') and final_equipment.get('charm'):
        await grant_achievement(bot, event, user_id, "全副武装")

      # 虚空共生体的专属穿戴文本与指令引导
    if "凝视深渊的活体眼球" in item_to_equip:
        response = (
            f"你没有理会年年的警告，强行将【{item_to_equip}】佩戴在身上！(基础力量 +{power_gain})\n"
            f"暗红色的触须瞬间刺入你的皮肤，你的脑海中响起了一阵令人战栗的黏稠低语...\n"
            f"（⚠️ 低语：使用「/喂食眼球」来满足它...它渴求着你所有的财富...它将赐予你力量...）\n"
            f"年年吓得躲到了沙发后面，带着哭腔喊道：“喵啊！你、你疯了吗！快把它摘下来！”"
        )
    else:
        # 原有的常规装备文本
        response = f"你为年年戴上了【{item_to_equip}】！她感觉充满了力量！(羁绊之力 +{power_gain})"

    if unequipped_item:
        response += f"\n（替换下的【{unequipped_item}】已放回你的背包。）"  
    await matcher.finish(response)

# 查看装备指令
my_equipment_matcher = on_command("我的装备", aliases={"查看装备", "羁绊之力"}, priority=5, block=True)
@my_equipment_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    equipment = user.get('nian_equipment', {})
    equipment_levels = user.get('equipment_levels', {})
    bond_power = calculate_bond_power(user)
    
    response = f"ฅ•ω•ฅ --- 年年的力量来源 ---\n"
    response += f"✨ 我们现在的羁绊之力: {bond_power}！\n"
    response += "  （这是我们的友谊和信物一起产生的力量哦！）\n"
    response += "--------------------\n"
    
    weapon = equipment.get('weapon')
    if weapon:
        weapon_stats = EQUIPMENT_STATS.get(weapon, {})
        level = equipment_levels.get(weapon, 0)
        bonus_per_level = _get_enhance_bonus(weapon)
        power_str = f"+{weapon_stats.get('power', 0)}"
        if level > 0:
            power_str += f" (+{level * bonus_per_level})"
        response += f"【武器信物】: [{weapon_stats.get('tier', '未知')}] {weapon} (力量: {power_str})\n"
    else:
        response += "【武器信物】: 空\n"
        
    armor = equipment.get('armor')
    if armor:
        armor_stats = EQUIPMENT_STATS.get(armor, {})
        level = equipment_levels.get(armor, 0)
        bonus_per_level = _get_enhance_bonus(armor)
        power_str = f"+{armor_stats.get('power', 0)}"
        if level > 0:
            power_str += f" (+{level * bonus_per_level})"
        response += f"【防具信物】: [{armor_stats.get('tier', '未知')}] {armor} (力量: {power_str})\n"
    else:
        response += "【防具信物】: 空\n"

    charm = equipment.get('charm')
    if charm:
        charm_stats = EQUIPMENT_STATS.get(charm, {})
        level = equipment_levels.get(charm, 0)
        bonus_per_level = _get_enhance_bonus(charm)
        power_str = f"+{charm_stats.get('power', 0)}"
        if level > 0:
            power_str += f" (+{level * bonus_per_level})"
        response += f"【守护信物】: [{charm_stats.get('tier', '未知')}] {charm} (力量: {power_str})\n"
    else:
        response += "【守护信物】: 空\n"
        
    response += "--------------------\n"
    response += "羁绊之力越高，我们就越不怕那些坏家伙！"
    
    await matcher.finish(response)



# 5. 装备附魔指令
# ---

enchant_matcher = on_command("装备附魔", aliases={"信物附魔"}, priority=5, block=True)

@enchant_matcher.handle()
@log_item_stats # 使用经济统计装饰器，精确追踪材料消耗与产出
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_enchant_input = args.extract_plain_text().strip()

    # 附魔列表展示
    if not item_to_enchant_input:
        # 如果没有输入参数，则显示所有可用的附魔配方列表
        response = "--- 年年的秘密工坊 ---\n“哼哼，想让你的信物变得更强吗？这是我研究出的附魔方法哦！”\n--------------------\n"
        has_recipe = False
        for target_item, recipe in ENCHANTMENT_RECIPES.items():
            has_recipe = True
            materials_str = " + ".join([f"【{m}】x{q}" for m, q in recipe["materials"].items()])
            response += f"▶️ 升级目标: 【{target_item}】\n"
            response += f"   - 需要基础: 【{recipe['base_item']}】\n"
            response += f"   - 需要材料: {materials_str}\n"
            response += f"   - 能量消耗: {recipe['cost']} 裂隙碎片\n"
            response += f"   - 成功概率: {int(recipe['success_rate'] * 100)}%\n"
            response += f"   - 描述: {recipe['description']}\n\n"
        
        if not has_recipe:
            response = "“呜...年年暂时还没有研究出任何附魔的方法呢...”"
        else:
            response += "--------------------\n使用「/装备附魔 [你的武器名]」来尝试吧！"
        
        await matcher.finish(response)
        return

    # 执行附魔逻辑
    recipe = None
    target_item_name = None
    # 根据玩家输入的基础武器名，查找对应的附魔配方
    for target, r in ENCHANTMENT_RECIPES.items():
        if r['base_item'] == item_to_enchant_input:
            recipe = r
            target_item_name = target
            break

    if not recipe:
        await matcher.finish(f"“嗯...”年年歪着头想了想，“【{item_to_enchant_input}】好像还没有可以附魔的配方哦。”")
        return

    inventory = user.get('inventory', [])
    equipment = user.get('nian_equipment', {})
    base_item_name = recipe['base_item']

    # 1. 检查基础武器是否存在（背包或已装备）
    if base_item_name not in inventory and equipment.get('weapon') != base_item_name:
        await matcher.finish(f"“诶？我们好像没有【{base_item_name}】哦，无论是在背包还是身上...”")
        return
        
    # 2. 检查材料和碎片是否足够
    inventory_counts = Counter(inventory)
    missing_materials = []
    for material, required_qty in recipe['materials'].items():
        if inventory_counts.get(material, 0) < required_qty:
            missing_materials.append(f"【{material}】(还差 {required_qty - inventory_counts.get(material, 0)} 个)")
    
    if missing_materials:
        await matcher.finish(f"“材料好像不够...”年年指着一张模糊的图纸，“我们还缺少：{', '.join(missing_materials)}。”")
        return

    if user.get('rift_fragments', 0) < recipe['cost']:
        await matcher.finish(f"“能量好像不够...”年年指着仪器的读数，“还需要 {recipe['cost'] - user.get('rift_fragments', 0)} 颗裂隙碎片才能启动附魔仪式。”")
        return

    # 3. 附魔开始，消耗所有材料
    await matcher.send(f"“要开始咯！集中精神！”\n你将所有材料放入了附魔台中，仪式开始了！耀眼的光芒吞噬了【{base_item_name}】...")
    await asyncio.sleep(3) # 营造紧张气氛

    # 从背包消耗材料
    for material, required_qty in recipe['materials'].items():
        consume_item(material, required_qty) # 记录经济消耗
        for _ in range(required_qty):
            inventory.remove(material)

    # 消耗裂隙碎片
    new_fragments = user.get('rift_fragments', 0) - recipe['cost']

    # 4. 计算成功与否
    is_success = random.random() < recipe['success_rate']

    if is_success:
        # 附魔成功
        # 消耗基础武器
        consume_item(base_item_name, 1) # 记录消耗
        if equipment.get('weapon') == base_item_name:
            equipment['weapon'] = None # 从装备栏移除
        else:
            inventory.remove(base_item_name) # 从背包移除

        # 产出附魔后的新武器，并自动装备
        produce_item(target_item_name, 1) # 记录产出
        equipment['weapon'] = target_item_name # 附魔成功后直接装备
        
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'nian_equipment': equipment,
            'rift_fragments': new_fragments
        })
        await grant_achievement(bot, event, user_id, "附魔学徒")

        await matcher.finish(recipe['success_text'] + f"\n\n你获得了全新的【{target_item_name}】！它已被自动装备！")
    else:
# 附魔失败，只消耗材料，武器返还
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'rift_fragments': new_fragments
        })        
        await matcher.finish(recipe['failure_text'])


equipment_codex_matcher = on_command("装备图鉴", aliases={"信物图鉴", "查看装备图鉴"}, priority=5, block=True)

@equipment_codex_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    """生成并以合并转发的形式，发送一个包含所有装备信息的图鉴。"""

    # 获取当前玩家的ID和数据
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)

    # 创建一个集合，存放玩家当前拥有的所有物品，方便快速查找
    user_inventory = set(user_data.get('inventory', []))
    user_equipment = {
        item for item in user_data.get('nian_equipment', {}).values() if item
    }
    discovered_items = set(user_data.get('rift_discovered_items', []))
    obtained_items = user_inventory.union(user_equipment).union(discovered_items)
    obtained_items.update(get_rift_discovery_snapshot(user_id).get("items", []))

    # 1. 创建来源反向查找字典，方便快速找到装备来源 (此部分无改动)
    source_map = {}

    # 从升级配方中找
    for target, recipe in UPGRADE_RECIPES.items():
        source_map[target] = f"由【{recipe['base_item']}】升级"
    # 从附魔配方中找
    for target, recipe in ENCHANTMENT_RECIPES.items():
        source_map[target] = f"由【{recipe['base_item']}】附魔"
    # 从怪物掉落中找
    for monster_id, monster_data in MONSTERS.items():
        for loot_item, chance, _, _ in monster_data['loot_table']:
            if loot_item in EQUIPMENT_STATS:
                source_map[loot_item] = f"净化【{monster_data['name']}】时掉落"

    categorized_items = {"T1 - 优品": [], "T2 - 极品": [], "T3 - 传说": [], "T4 - 神话": [], "T5 - 天启": [], "T6 - 禁忌": []}
    for name, stats in EQUIPMENT_STATS.items():
        tier = stats.get("tier", "T1 - 优品")

        if name not in obtained_items:
            continue

        if tier in categorized_items:
            categorized_items[tier].append((name, stats))
        else:
            # 处理未列出的装备品阶。
            categorized_items[tier] = [(name, stats)]

    # 3. 构建合并转发消息
    def create_node(content: str) -> dict:
        return {"type": "node", "data": {"name": "年年的武器库", "uin": bot.self_id, "content": content}}

    forward_nodes = []
    visible_count = sum(len(items) for items in categorized_items.values())
    if visible_count == 0:
        await matcher.finish(
            "年年把小本本抱回怀里，耳朵轻轻抖了抖：“现在还没有能写进去的信物。等我们亲手拿到，我再画给你看。”"
        )
        return
    await matcher.send(
        "年年把信物拓印一张张理好，拿尾巴压住差点被风吹跑的那页：“等一下，墨还没干呢。”"
    )
    title_text = (
        "年年把装着信物拓印的小本本摊到你面前，爪尖小心压住书角："
        "“都是我们亲手拿到过的。慢慢翻，不许把墨蹭到尾巴上。”"
    )
    forward_nodes.append(create_node(title_text))

    # 4. 遍历所有品阶并生成图鉴内容
    tier_icons = {"T1": " E ", "T2": " D ", "T3": " C ", "T4": " B ", "T5": " A ", "T6": " SSS "}
    for tier, items in categorized_items.items():
        if not items:
            continue
            
        # 按力量从小到大排序
        items.sort(key=lambda x: x[1].get("power", 0))

        # 为每个品阶创建一个消息节点
        tier_key = tier.split(" ")[0]
        category_header = f"---{tier_icons.get(tier_key, '???')} {tier} ---"
        items_text_list = [category_header]

        for name, stats in items:
            power = stats.get('power', 0)
            description = stats.get('description', '暂无描述...')
            # 获取来源，如果没有则显示“未知来源”
            source = source_map.get(name, "未知来源")
            
            items_text_list.append(
                f"▶️ 【{name}】\n"
                f"   - 力量: +{power}\n"
                f"   - 描述: {description}\n"
                f"   - 来源: {source}"
            )
        
        forward_nodes.append(create_node("\n".join(items_text_list)))

    # 5. 发送消息
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as error:
        print(f"发送装备图鉴合并转发消息失败: {error}，降级为分段消息。")
        for node in forward_nodes:
            await bot.send(event, node["data"]["content"])

# 7. 装备分解指令
# ---

# 装备分解指令
# 指令名为“分解装备”，别名为“分解信物”，与其他指令互不干扰。
disassemble_matcher = on_command("分解装备", aliases={"分解信物"}, priority=5, block=True)

@disassemble_matcher.handle()
@log_item_stats # 使用经济统计装饰器，以自动、精确地追踪材料的消耗与返还。
async def handle_disassemble(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    """
    处理装备分解的核心逻辑。
    """
    # 步骤1：获取用户信息和玩家输入的指令参数。
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_disassemble = args.extract_plain_text().strip()

    # 如果玩家没有输入装备名称，则发送帮助信息并结束交互。
    if not item_to_disassemble:
        await matcher.finish("“要把哪个信物还原成材料呀？请告诉我它的名字。”\n（指令格式：/分解装备 [装备名称]）")
        return

    # 步骤2：确定物品是否可被分解。
    # 创建一个包含所有升级与附魔配方的“总配方表”。只有作为产出目标出现在此表中的装备，才是可分解的。
    # 这一设计可以防止玩家分解怪物直接掉落的基础装备，保证了经济系统的平衡。
    all_recipes = {**UPGRADE_RECIPES, **ENCHANTMENT_RECIPES}
    
    if item_to_disassemble not in all_recipes:
        await matcher.finish(f"“这个...【{item_to_disassemble}】好像是它最原始的样子了，或者不是我们能分解的类型，再分解就要变成虚无啦！我们还是别这么做了吧？”")
        return
        
    # 从总配方表中获取该装备的配方，用于后续计算。
    recipe = all_recipes[item_to_disassemble]

    # 步骤3：检查玩家是否拥有该装备。
    # 需要同时检查玩家的“背包”和年年身上的“装备栏”。
    inventory = user.get('inventory', [])
    equipment = user.get('nian_equipment', {})
    
    is_equipped = False
    item_found = False

    # 遍历装备栏，检查是否已穿戴。
    for slot, equipped_item in equipment.items():
        if equipped_item == item_to_disassemble:
            is_equipped = True
            item_found = True
            break
            
    # 如果装备栏没有，则检查背包。
    if not item_found:
        if item_to_disassemble in inventory:
            item_found = True
        else:
            # 如果都找不到，则发送提示并结束。
            await matcher.finish(f"“诶？两脚兽，我们好像没有【{item_to_disassemble}】哦，无论是在背包还是在我身上...”")
            return

    # 获取装备的强化等级，为后续返还强化材料做准备。
    equipment_levels = user.get('equipment_levels', {})
    current_level = equipment_levels.get(item_to_disassemble, 0)

    # 为保证系统平衡性，设定分解的成本与材料返还率。
    DISASSEMBLE_COST_FRAGMENTS = 50  # 设定一个固定的手续费，作为资源回收成本。
    MATERIAL_RETURN_RATE = 0.7       # 设定核心材料返还率为70%，制造一个稳定的资源消耗口。
    FRAGMENT_RETURN_RATE = 0.5       # 设定升级时消耗的碎片返还率为50%。

    # 检查玩家是否有足够支付手续费。
    user_fragments = user.get('rift_fragments', 0)
    if user_fragments < DISASSEMBLE_COST_FRAGMENTS:
        await matcher.finish(f"“能量好像不够...”年年指着仪式台，“分解信物需要 {DISASSEMBLE_COST_FRAGMENTS} 颗裂隙碎片来启动，我们还差 {DISASSEMBLE_COST_FRAGMENTS - user_fragments} 颗。”")
        return

    # 开始执行分解流程
    # 通过发送具有角色扮演风格的文本，并设置延迟，来增强玩家的沉浸感。
    await matcher.send(f"“呜...真的要这么做吗？把【{item_to_disassemble}】里好不容易聚集起来的力量还给世界...虽然有点可惜，但如果两脚兽决定了的话...”\n\n（分解仪式正在启动...）")
    await asyncio.sleep(2.5)

    # 步骤5：执行核心的消耗与返还逻辑。
    
    # a. 消耗被分解的装备。
    consume_item(item_to_disassemble, 1) # 调用经济日志函数，记录“消耗”。
    if is_equipped:
        # 如果装备是穿戴的，则从装备栏移除。
        for slot, equipped_item in equipment.items():
            if equipped_item == item_to_disassemble:
                equipment[slot] = None
                break
    else:
        # 否则，从背包中移除。
        inventory.remove(item_to_disassemble)

    # b. 计算并返还材料。
    returned_materials_text_list = []
    synthesis_materials_text = []
    for material, required_qty in recipe['materials'].items():
        # 根据返还率计算实际返还数量，并向下取整。
        returned_qty = int(required_qty * MATERIAL_RETURN_RATE)
        if returned_qty > 0:
            produce_item(material, returned_qty) # 调用经济日志函数，记录“产出”。
            for _ in range(returned_qty):
                inventory.append(material)
            # 加入到合成材料的返还列表
            synthesis_materials_text.append(f"   - 【{material}】 x{returned_qty}")

    # 合成/升级消耗的裂隙碎片返还
    fragments_from_recipe = int(recipe.get('cost', 0) * FRAGMENT_RETURN_RATE)
    if fragments_from_recipe > 0:
        synthesis_materials_text.append(f"   - 【裂隙碎片】 x{fragments_from_recipe}")

    # d. 计算并返还强化该装备所消耗的所有材料。
    enhancement_materials_text = []
    fragments_from_enhancement = 0
    crystals_from_enhancement = 0
    cores_from_enhancement = 0

    # 只有当装备强化等级大于0时，才进行此计算。
    if current_level > 0:
        # 循环计算从+1到+current_level每一次强化所消耗的材料。
        for level in range(1, current_level + 1):
            cost_fragments_for_level = int(50 * (level ** 1.5))
            cost_crystals_for_level = 5 * level
            cost_cores_for_level = level // 2
            
            # 将每次消耗的材料，乘以返还率，累加到总返还中。使用与合成材料相同的返还率。
            fragments_from_enhancement += int(cost_fragments_for_level * FRAGMENT_RETURN_RATE)
            crystals_from_enhancement += int(cost_crystals_for_level * MATERIAL_RETURN_RATE)
            cores_from_enhancement += int(cost_cores_for_level * MATERIAL_RETURN_RATE)

        # 将计算出的返还材料，加入到背包和产出日志中。
        if crystals_from_enhancement > 0:
            produce_item("暗影晶体", crystals_from_enhancement)
            for _ in range(crystals_from_enhancement): inventory.append("暗影晶体")
            enhancement_materials_text.append(f"   - 【暗影晶体】 x{crystals_from_enhancement}")
        if cores_from_enhancement > 0:
            produce_item("混沌之核", cores_from_enhancement)
            for _ in range(cores_from_enhancement): inventory.append("混沌之核")
            enhancement_materials_text.append(f"   - 【混沌之核】 x{cores_from_enhancement}")
        if fragments_from_enhancement > 0:
            enhancement_materials_text.append(f"   - 【裂隙碎片】 x{fragments_from_enhancement}")

        # 删除该装备的强化等级记录。
        equipment_levels.pop(item_to_disassemble, None)


    # f. 计算最终的裂隙碎片总变化。
    total_fragments_returned = fragments_from_recipe + fragments_from_enhancement
    net_fragment_change = total_fragments_returned - DISASSEMBLE_COST_FRAGMENTS
    new_fragments = user_fragments + net_fragment_change

    # g. 整合所有返还信息，用于最终播报。
    if synthesis_materials_text:
        returned_materials_text_list.append("返还了部分【合成/升级】材料：")
        returned_materials_text_list.extend(synthesis_materials_text)
    if enhancement_materials_text:
        returned_materials_text_list.append(f"返还了部分【强化至+{current_level}】的材料：")
        returned_materials_text_list.extend(enhancement_materials_text)

# 步骤6：将所有数据变动（包括强化等级的变动）一次性更新到数据库。
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'nian_equipment': equipment,
        'rift_fragments': new_fragments,
        'equipment_levels': equipment_levels # 将更新后的强化等级数据写入数据库
    })
    # 步骤7：发送详细、清晰的成功反馈信息。
    final_message = (
        f"“好吧...集中精神...”\n年年小心翼翼地引导着能量，【{item_to_disassemble}】在你手中缓缓分解，化作纯粹的材料和闪亮的光点，回到了你的背包里。\n"
        f"“...完成了。希望它们能在新的地方发挥作用。”\n\n"
        f"✨【分解成功】✨\n"
        f"消耗了：【{item_to_disassemble}" + (f" +{current_level}" if current_level > 0 else "") + "】x1\n"
        f"支付手续费： {DISASSEMBLE_COST_FRAGMENTS} 裂隙碎片\n\n"
        f"获得了以下返还：\n" +
        # 使用新的、分类更清晰的列表来生成文本。
        "\n".join(returned_materials_text_list)
    )

    await grant_achievement(bot, event, user_id, "破釜沉舟")

    await matcher.finish(final_message)

# ---
# 装备强化
# ---

# 定义强化系统的核心参数，便于未来统一调整和维护。
MAX_ENHANCEMENT_LEVEL = 10 # 定义信物的最高强化等级

# 强化装备指令，与升阶和附魔分别处理。
enhance_matcher = on_command("强化装备", aliases={"强化信物"}, priority=5, block=True)

@enhance_matcher.handle()
@log_item_stats
async def handle_enhance(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    """处理信物强化（+1, +2...）的核心逻辑"""
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_enhance = args.extract_plain_text().strip()

    if not item_to_enhance:
        await matcher.finish("“想要强化哪个信物呀？”\n（请使用 /强化装备 [装备名称] 来进行强化。每次强化成功，羁绊之力+2！）")
        return

    if item_to_enhance not in EQUIPMENT_STATS:
        await matcher.finish(f"“诶？【{item_to_enhance}】好像不是能给予我力量的信物哦。”")
        return

    inventory = user.get('inventory', [])
    equipment = user.get('nian_equipment', {})
    if item_to_enhance not in inventory and all(val != item_to_enhance for val in equipment.values()):
         await matcher.finish(f"“我们的背包和身上都没有【{item_to_enhance}】哦。”")
         return

    # 步骤3：获取当前强化等级，并检查是否已达满级
    equipment_levels = user.get('equipment_levels', {})
    current_level = equipment_levels.get(item_to_enhance, 0)

    if current_level >= MAX_ENHANCEMENT_LEVEL:
        await matcher.finish(f"“哇！【{item_to_enhance}】已经强化到+{current_level}，它蕴含的力量已经到极限啦！再强化下去可能会爆炸的！”")
        return

    # 步骤4：根据当前等级，动态计算强化到下一级的“成本”和“成功率”
    next_level = current_level + 1
    
    # 设计随等级提升的、非线性的消耗公式，以平衡游戏后期资源。
    cost_fragments = int(50 * (next_level ** 1.5))
    cost_crystals = 5 * next_level # 暗影晶体
    cost_cores = next_level // 2    # 混沌之核，从+2开始需要

    # 设计随等级提升而递减的成功率公式，增加高等级强化的挑战性。
    success_rate = max(0.1, 1.0 - (next_level * 0.08)) # 成功率从92%开始，每级降8%，最低10%
    
    # 步骤5：检查玩家材料是否足够
    user_fragments = user.get('rift_fragments', 0)
    inventory_counts = Counter(inventory)
    
    missing_text = []
    if user_fragments < cost_fragments:
        missing_text.append(f"裂隙碎片 (还差 {cost_fragments - user_fragments})")
    if inventory_counts.get("暗影晶体", 0) < cost_crystals:
        missing_text.append(f"暗影晶体 (还差 {cost_crystals - inventory_counts.get('暗影晶体', 0)})")
    if cost_cores > 0 and inventory_counts.get("混沌之核", 0) < cost_cores:
        missing_text.append(f"混沌之核 (还差 {cost_cores - inventory_counts.get('混沌之核', 0)})")

    if missing_text:
        await matcher.finish(f"“呜...材料不够，强化装置启动失败了...”\n强化【{item_to_enhance}】到 +{next_level} 需要：\n - 裂隙碎片 x{cost_fragments}\n - 暗影晶体 x{cost_crystals}" + (f"\n - 混沌之核 x{cost_cores}" if cost_cores > 0 else "") + f"\n\n我们还缺少：{', '.join(missing_text)}")
        return

    # 步骤6：执行强化，并配以丰富的互动文本
    await matcher.send(f"【强化仪式】\n你将【{item_to_enhance} (+{current_level})】放置在仪式台上，并投入了所有材料。\n成功率：{success_rate:.0%}\n“会、会不会爆炸啊...，两脚兽，快抓紧我！” 年年紧张地抱住了你的手臂，仪式开始了！")
    await asyncio.sleep(3)

    # 先在本地变量中扣除材料。
    consume_item("暗影晶体", cost_crystals)
    if cost_cores > 0:
        consume_item("混沌之核", cost_cores)
    
    for _ in range(cost_crystals): inventory.remove("暗影晶体")
    for _ in range(cost_cores): inventory.remove("混沌之核")
    
    # 计算消耗后的碎片数量，但不立刻写入数据库
    new_fragments = user_fragments - cost_fragments
    
    # 随机判定成功与否
    if random.random() < success_rate:
        # 强化成功
        equipment_levels[item_to_enhance] = next_level
        bonus_value = _get_enhance_bonus(item_to_enhance)
# 将所有数据变动（碎片、背包、强化等级）合并在一次更新中
        update_user_assets_hybrid(user_id, {
            'rift_fragments': new_fragments,
            'inventory': inventory,
            'equipment_levels': equipment_levels
        })

        if next_level == MAX_ENHANCEMENT_LEVEL:
            await grant_achievement(bot, event, user_id, "强化的尽头")

        await matcher.send(f"“成功了！！”\n仪式台光芒大作，【{item_to_enhance}】的力量得到了提升！\n年年兴奋地跳了起来：“哇！你看它在发光！感觉更强了！”\n\n【{item_to_enhance}】强化至 +{next_level}！(每次强化羁绊之力+{bonus_value})")
    else:
        # 强化失败
        failure_text = f"光芒瞬间暗淡了下去，所有材料都化为了灰烬...\n“呀！失败了...呜...” 年年沮丧地垂下了耳朵。"
        
        # 惩罚在强化+5及以上时开始生效
        is_degraded = False # 增加一个标志位，判断是否发生了降级
        if current_level >= 5 and random.random() < 0.3: # 30%的几率降级
            equipment_levels[item_to_enhance] = current_level - 1
            is_degraded = True # 标记已降级
            failure_text += f"\n\n【厄运】更糟糕的是，信物在能量冲击下受损，强化等级倒退回了 +{current_level - 1}！\n“呜哇！不但失败了，它的力量好像还倒退了一点点...对不起，都怪我...”"

 # 将所有数据变动（碎片、背包，以及可能发生的等级降级）合并在一次更新中
        update_payload = {
            'rift_fragments': new_fragments,
            'inventory': inventory
        }
        if is_degraded: # 仅当发生降级时，才将等级变动加入更新载荷
            update_payload['equipment_levels'] = equipment_levels
        
        update_user_assets_hybrid(user_id, update_payload)

        await matcher.finish(failure_text)




# ---
# 装备精炼：消耗冗余装备。
# ---

refine_matcher = on_command("精炼装备", aliases={"精炼信物"}, priority=5, block=True)

@refine_matcher.handle()
@log_item_stats
async def handle_refine(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_refine = args.extract_plain_text().strip()

    if not item_to_refine:
        await matcher.finish("“要把哪件信物进行共鸣精炼呀？”\n（请使用 /精炼装备 [装备名称]。需要消耗同名装备，每精炼1阶，该装备总属性提升15%！）")
        return

    if item_to_refine not in EQUIPMENT_STATS:
        await matcher.finish(f"“诶？【{item_to_refine}】好像不是能给予我力量的信物哦。”")
        return

    inventory = user.get('inventory', [])
    refinements = user.get('equipment_refinements', {})
    
    current_refinement = refinements.get(item_to_refine, 0)
    MAX_REFINEMENT = 5
    
    if current_refinement >= MAX_REFINEMENT:
         await matcher.finish(f"“哇！【{item_to_refine}】的共鸣已经达到完美境界了，无法再提升啦！”")
         return
         
    cost_count = current_refinement + 1 
    available_count = inventory.count(item_to_refine)
    
    if available_count < cost_count:
        await matcher.finish(f"“共鸣材料不够哦...”年年数了数你的背包，\n“把【{item_to_refine}】精炼到 {current_refinement+1} 阶，需要消耗 {cost_count} 件相同的信物。你现在包里只有 {available_count} 件。”")
        return

    await matcher.send(f"“准备好了吗？要开始共鸣咯！”\n你将 {cost_count} 件多余的【{item_to_refine}】放置在主信物周围，纯净的羁绊之力开始连接它们...")
    await asyncio.sleep(3)

    for _ in range(cost_count):
        inventory.remove(item_to_refine)
        consume_item(item_to_refine, 1)
        
    refinements[item_to_refine] = current_refinement + 1
    
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'equipment_refinements': refinements
    })
 
    if current_refinement + 1 == MAX_REFINEMENT:
        await grant_achievement(bot, event, user_id, "极致共鸣")
   
    await matcher.finish(
        f"✨【精炼成功】✨\n"
        f"在耀眼的光芒中，{cost_count} 件多余的【{item_to_refine}】化作纯粹的本源，完美融入了主体之中！\n\n"
        f"【{item_to_refine}】精炼等级提升至 阶级 {current_refinement+1}！\n"
        f"它的总羁绊之力获得了 {15 * (current_refinement+1)}% 的强效增幅！"
    )



# ---
# 虚空共生体献祭系统
# ---
symbiote_sacrifice_matcher = on_command("献祭共生体", aliases={"喂食眼球"}, priority=5, block=True, state={"HIDDEN": True})

LIVING_EYE_STAGES = (
    "凝视深渊的活体眼球(完全体)",
    "凝视深渊的活体眼球(觉醒)",
    "凝视深渊的活体眼球(幼生)",
)


def _find_living_eye(inventory: list[str]) -> str | None:
    """返回背包中最强的共生体，不占装备槽。"""
    carried = set(inventory)
    return next((item for item in LIVING_EYE_STAGES if item in carried), None)


@symbiote_sacrifice_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    living_eye = _find_living_eye(list(user.get("inventory") or []))

    # 共生体有自己的献祭指令，不占用年年的普通装备槽。
    if not living_eye:
        await matcher.finish("背包里没有回应献祭的虚空共生体。")
        return
        
    # 检查是否已经处于激活状态
    current_time = time.time()
    stored_active_buffs = user.get('active_buffs', [])
    active_buffs = [
        dict(buff) if isinstance(buff, dict) else buff
        for buff in stored_active_buffs
    ]
    for buff in active_buffs:
        if isinstance(buff, dict) and buff.get("name") == "深渊凝视" and buff.get("expires_at", 0) > current_time:
            hours, rem = divmod(buff["expires_at"] - current_time, 3600)
            await matcher.finish(f"这颗眼球还在餍足地缓慢蠕动着，无需再次喂食。共生状态剩余时间：{int(hours)}小时{int(rem//60)}分钟。")
            return

    # 1. 根据眼球的变异品阶动态设定两条路线的代价与收益
    if living_eye == "凝视深渊的活体眼球(完全体)":
        fixed_cost = 1000
        fixed_power_multiplier = 0.50
        percent_rate = 0.05
        percent_power_multiplier = 1.00 # 战力翻倍
    elif living_eye == "凝视深渊的活体眼球(觉醒)":
        fixed_cost = 3000
        fixed_power_multiplier = 0.35
        percent_rate = 0.08
        percent_power_multiplier = 0.70
    else: # 幼生
        fixed_cost = 5000
        fixed_power_multiplier = 0.20
        percent_rate = 0.10
        percent_power_multiplier = 0.40
        
    # 2. 计算玩家当前总资产与贪婪模式预期消耗
    current_fish = user.get('fish_count', 0)
    bank_balance = user.get('bank_savings', {}).get('balance', 0)
    total_assets = current_fish + bank_balance
    percent_cost = max(1, int(total_assets * percent_rate)) # 贪婪模式实际扣除量

    # 3. 拦截参数，提供交互菜单
    feed_type = args.extract_plain_text().strip()
    if feed_type not in ["固定", "贪婪"]:
        menu_text = (
            f"暗红色的触须在你的手臂上不安地蠕动，它向你的脑海传达了两种进食的渴望...\n"
            f"--------------------\n"
            f"▶️ 发送「/喂食眼球 固定」\n"
            f"  - 献祭代价：{fixed_cost} 条小鱼干\n"
            f"  - 获得赐福：总羁绊之力强行提升 {int(fixed_power_multiplier*100)}%\n"
            f"▶️ 发送「/喂食眼球 贪婪」\n"
            f"  - 献祭代价：总资产的 {int(percent_rate*100)}% (约 {percent_cost} 条小鱼干)\n"
            f"  - 获得赐福：总羁绊之力强行提升 {int(percent_power_multiplier*100)}%\n"
            f"--------------------\n"
            f"⚠️ 警告：如果背包小鱼干不足，它将强行击碎你的银行金库掠夺存款！请谨慎选择！"
        )
        await matcher.finish(menu_text)
        return

    # 4. 根据玩家的选择确定最终的扣费与Buff倍率
    if feed_type == "固定":
        actual_cost = fixed_cost
        power_multiplier = fixed_power_multiplier
    else: # 贪婪
        actual_cost = percent_cost
        power_multiplier = percent_power_multiplier
        
    if total_assets < actual_cost:
        await matcher.finish(f"眼球死死地盯着你，发出了不满的滋滋声。它能感知到你的灵魂穷得叮当响，你所有的资产（包含银行里的 {bank_balance} 存款）也不够支付本次献祭的需求 ({actual_cost} 鱼干)。")
        return
        
    # 执行穿透扣费
    fish_spend = min(current_fish, actual_cost)
    bank_spend = actual_cost - fish_spend
    bank_savings = dict(user.get("bank_savings") or {})
    bank_savings["balance"] = bank_balance - bank_spend
    
    # 注入时效为一天的深渊凝视Buff
    new_buff = {
        "name": "深渊凝视",
        "power_multiplier": power_multiplier,
        "duration": 86400,
        "expires_at": current_time + 86400
    }
# 追加增益前移除已过期的记录。
    active_buffs[:] = [b for b in active_buffs if isinstance(b, dict) and b.get("expires_at", 0) > current_time]
    active_buffs.append(new_buff)
    
    # 将 Buff 与可能变动的资产放在同一个 SQLite 条件事务中。
    update_payload = {
        'active_buffs': active_buffs
    }
    if bank_spend:
        update_payload['bank_savings'] = bank_savings
    try:
        commit_progression_operation(
            user_id,
            fish_delta=-fish_spend,
            updates=update_payload,
            expected_attributes={
                "fish_count": current_fish,
                "bank_savings": user.get("bank_savings", {}),
                "active_buffs": stored_active_buffs,
            },
            reason=f"living_eye_sacrifice:{feed_type}",
        )
    except ValueError:
        await matcher.finish("眼球忽然收紧了触须——祭品的数目刚刚发生了变化，请重新确认。")
        return
    if fish_spend:
        consume_item("小鱼干", fish_spend)
    
    # 根据喂食模式提供极具压迫感的不同反馈文本
    feed_flavor = "贪婪地将所有祭品吞噬殆尽，甚至舔舐了你的指尖" if feed_type == "贪婪" else "勉强咽下了这些祭品，发出了低沉的嗡鸣"
    
    response = (
        f"你将 {actual_cost} 条小鱼干尽数倾倒在它面前。眼球后方突然裂开了一张布满利齿的深渊巨口，{feed_flavor}！\n\n"
        f"【献祭完成 ({feed_type}模式)】\n"
        f"暗红色的血管顺着信物蔓延到了你的手臂上。你感到一阵战栗，随后是澎湃到几乎要撑破身体的力量！\n"
        f"“呜喵...两脚兽，你的气息变得好可怕...” 年年害怕地躲在墙角瑟瑟发抖。\n\n"
        f"✨ 你获得了24小时的【深渊凝视】共生状态，总羁绊之力强行提升 {int(power_multiplier*100)}%！✨"
    )
    
    await matcher.finish(response)
