import random
import nonebot 
import time
import math
import copy
import re
import asyncio, traceback
from collections import Counter
from common.rift_economy import plan_exploration_event, calculate_controlled_drop_chance, rift_equipment_success_bonus
from common.greenhouse_rules import record_rift_companion_trip
from common.farm_rules import CROPS, current_season
from common.cooking_service import CookingRepository
from common.sqlite_documents import Query
from datetime import date, datetime, timedelta
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.typing import T_State
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Bot, Message, GroupMessageEvent, MessageSegment

from .achievements import grant_achievement
from common.data_manager import (
    get_or_create_user,
    db,
    User,
    log_item_stats,
    produce_item,
    consume_item,
    increase_daily_popularity,
    get_or_set_rift_danger_data,
    get_all_interacted_users_in_group,
    get_or_set_reward_claim_data,
    get_or_set_world_boss_data,
    consume_item_durability,
    update_user_assets_hybrid,
    get_all_users_data,
    attack_world_boss,
    expire_world_boss,
    merge_world_boss_rewards,
    claim_world_boss_reward,
    settle_rift_overflow_damage,
    purchase_rift_shop_item,
    refresh_rift_stamina,
    apply_rift_relaunch_v1,
    begin_rift_exploration,
    settle_rift_exploration_combat,
    settle_rift_exploration_loss,
    claim_rift_observation_first_rewards,
    refund_rift_exploration_stamina,
    commit_progression_operation,
    mutate_user_buffs,
    recover_collector_item,
    claim_daily_rift_prospect,
    refund_daily_rift_prospect,
    record_rift_prospect_success,
    discover_home_furniture_recipe,
    get_rift_discovery_snapshot,
    record_rift_monster_encounter,
    record_rift_item_discoveries,
    record_rift_capture_opportunity,
    record_rift_bestiary_victory,
    consume_omen_mirror_charge,
    rift_ranch_service,
    buff_store,
)
from common.time_wheel_rules import rift_reward_multiplier
from common.rift_collector import append_collector_record, active_collector_records
from common.home_progression import active_stargazing_effect, home_set_bonuses
from common.config import bot_state

from .rift_purification import (
    calculate_bond_power, 
    _handle_collector_steal,
    _generate_standard_loot,
    _handle_mimic_insight_drop,
    resolve_combat_core  
)

from .rift_data import (
    MONSTERS,
    UPGRADE_RECIPES,
    ARTISAN_FORGING_RECIPES,
    EQUIPMENT_STATS,
    EQUIPMENT_TACTICAL_TRAITS,
    RIFT_FLOORS,
    RIFT_FLOOR_POWER_BAND_ANCHORS,
    RIFT_BOSS_DIFFICULTY_BY_FLOOR,
    RIFT_SHOP_STOCK,
    RANDOM_EVENTS,
    RIFT_RANDOM_EVENT_POOLS,
    TACTICAL_ANALYZER_BLUEPRINT_ITEM,
    TACTICAL_ANALYZER_BLUEPRINT_FLOOR,
    TACTICAL_ANALYZER_BLUEPRINT_DROP_RATE,
)
from .rift_omen import (
    OMEN_DIFFICULTY_MULTIPLIER,
    OMEN_OPENING_TEXT,
    OMEN_REWARD_MULTIPLIER,
    build_omen_encounter,
    natural_omen_trigger,
)
from .rift_bestiary_data import (
    RIFT_BESTIARY_MILESTONE_REWARDS,
    RIFT_BESTIARY_MILESTONE_TITLES,
    RIFT_BESTIARY_REWARDS,
    format_bestiary_first_reward_notice,
    format_bestiary_milestone_notice,
)


# ---
# 战斗防装死超时系统 (全局无侵入)
# ---
COMBAT_TIMEOUTS = {}
COMBAT_TURN_TIMEOUT_SECONDS = 120
TIMEOUT_SKIP_TACTIC = "__timeout_skip__"


def _begin_combat_resolution(state: T_State) -> bool:
    """玩家回复与超时任务中只有一个可以结算。"""
    if state.get("combat_settled") or state.get("combat_resolution_started"):
        return False
    state["combat_resolution_started"] = True
    return True


def _reopen_combat_resolution(state: T_State) -> None:
    """观察开启下一轮输入时，释放结算权。"""
    state["combat_resolution_started"] = False


async def _guarded_combat_resolution(
    bot: Bot, event: GroupMessageEvent, user: dict, monster: dict,
    floor_data: dict, success_chance: float, penalty_multiplier: float,
    state: T_State, bond_power: int,
):
    """结算前发生未处理异常时退还入场体力。"""
    try:
        return await _resolve_combat(
            bot, event, user, monster, floor_data, success_chance,
            penalty_multiplier, state, bond_power,
        )
    except Exception as exc:
        traceback.print_exc()
        settlement_key = state.get("stamina_settlement_key")
        refunded = False
        if not state.get("combat_settled") and settlement_key:
            try:
                refund = refund_rift_exploration_stamina(
                    str(event.user_id),
                    settlement_key=settlement_key,
                    amount=STAMINA_COST,
                )
                refunded = bool(refund.get("refunded"))
            except Exception:
                traceback.print_exc()
        if state.get("combat_settled"):
            error_text = (
                "年年追着那道乱闪的光抓了两下，回头认真按住你的背包："
                "“刚才那一战已经算数啦。东西没有多拿，也没有多扣。"
                "只是裂隙把后半句话吞掉了，笨蛋不用再按一次！”"
            )
        else:
            refund_text = (
                f"刚才花掉的 {STAMINA_COST} 点体力，本小姐已经一滴不少地塞回去啦。"
                if refunded else "这次没有留下能再领一次的东西哦。"
            )
            error_text = (
                "年年一把揪住歪掉的裂缝，气得耳朵直抖："
                "“坏掉的路不算数！奖励、耐久和损失都没有落下。”\n"
                f"{refund_text}\n“重新牵好本小姐，再走一次！”"
            )
        print(
            f"[裂隙探索|异常回滚] 玩家 {event.user_id} 的战斗结算异常，"
            f"结算状态={state.get('combat_settled', False)}，"
            f"体力补偿={refunded}；错误: {type(exc).__name__}: {exc}"
        )
        await bot.send(event, error_text)
        return None


async def _settle_failed_observation(
    bot: Bot, event: GroupMessageEvent, user: dict, state: T_State,
) -> None:
    """观察失败仍立即败退，但额外体力与普通战败的基础值一致。"""
    user_id = str(event.user_id)
    _cancel_combat_timer(user_id)
    strategy_penalty = float(state.get("strategy_penalty_multiplier", 1.0))
    starry_shelter_active = _starry_shelter_activated(user, state)
    omen_guard_date = date.today().isoformat()
    omen_guard_active = bool(
        not starry_shelter_active
        and state.get("omen_active")
        and user.get("omen_active_inscription") == "余火刻痕"
        and user.get("omen_shelter_date") != omen_guard_date
    )
    # 入场已经消耗 20；看破失败保留立即撤退与额外代价，但不再凭空征收 35。
    stamina_loss = 0 if starry_shelter_active else max(
        1, int(round((STAMINA_COST / 2) * strategy_penalty))
    )
    new_stamina = max(0, int(user.get("current_stamina", 0)) - stamina_loss)
    favor_loss = 0 if starry_shelter_active else max(
        1,
        int(round(
            random.randint(10, 20)
            * strategy_penalty
            * (0.5 if omen_guard_active else 1.0)
        )),
    )
    new_favor = int(user.get("favorability", 0)) - favor_loss
    injury_gain = 0 if starry_shelter_active else 30
    injury_after = _rift_injury_after(user, injury_gain)
    base_inventory = list(
        state.get("settlement_base_inventory", user.get("inventory", []))
    )
    final_update_payload = {
        "current_stamina": new_stamina,
        "favorability": new_favor,
        "rift_injury": injury_after,
        "rift_health": (
            int((state.get("turn_combat") or {}).get(
                "persistent_hp_start", user.get("rift_health", DAILY_RIFT_HEALTH)
            ))
            if starry_shelter_active else 0
        ),
        "item_durability": user.get("item_durability", {}),
    }
    if omen_guard_active:
        final_update_payload["omen_shelter_date"] = omen_guard_date
    if user.get("inventory", []) != base_inventory:
        final_update_payload["inventory"] = user.get("inventory", [])
    try:
        settle_rift_exploration_loss(
            user_id,
            final_update_payload,
            base_inventory=base_inventory,
            base_item_durability=state.get("settlement_base_item_durability"),
            danger_increase=0,
            combat_summary=_combat_telemetry_summary(state, "loss"),
            settlement_key=state["stamina_settlement_key"],
        )
    except Exception:
        traceback.print_exc()
        refund_rift_exploration_stamina(
            user_id,
            settlement_key=state["stamina_settlement_key"],
            amount=STAMINA_COST,
        )
        await bot.send(
            event,
            "退路忽然被另一阵裂隙风挤歪了。年年赶紧把你拖回入口，又逐一检查了行囊。\n\n"
            "⚠️ 本次没有损失装备耐久与战利品\n\n"
            "⚡ 入场体力已经退回\n\n"
            "年年把最后一个袋扣按紧，尾巴重新勾住你的手腕：“都在，一样没少。再试一次，这回跟紧本小姐喵！”",
        )
        return
    state["combat_settled"] = True
    user["current_stamina"] = new_stamina
    user["favorability"] = new_favor
    user["rift_injury"] = injury_after
    user["rift_health"] = final_update_payload["rift_health"]
    await _notify_committed_analyzer_use(bot, event, state)
    _record_inventory_delta(base_inventory, list(user.get("inventory", [])))
    if omen_guard_active:
        try:
            await grant_achievement(bot, event, user_id, "余火没有熄灭")
        except Exception as error:
            print(f"[探索成就补发警告] 余火没有熄灭: {error}")
    result_lines = [
        "⚠️【观察失败】",
        "你没看清敌人的动作，反击正中破绽。年年抱住你的胳膊，把你一起拖回入口。",
        "",
        f"🩹 伤势 +{injury_gain}｜当前 {injury_after}/{MAX_RIFT_INJURY}",
        f"⚡ 额外体力 -{stamina_loss}",
        f"💗 好感 -{favor_loss}",
    ]
    if starry_shelter_active:
        result_lines.extend([
            "",
            "🌌【星穹守护】星泪在落地前亮了一下，伤势和其他失败惩罚全部免除。",
        ])
    if omen_guard_active:
        result_lines.extend([
            "",
            "护符里的余火替你们护住了一半散乱的心绪。",
        ])
    result_lines.extend([
        "",
        "年年确认你能站稳，才气呼呼地拍了拍你的手背："
        "“没看清就先退，不许拿脸去试第二次。下次本小姐陪你盯住它喵！”",
    ])
    await bot.send(event, message="\n".join(result_lines))


async def _combat_timeout_fallback(bot: Bot, event: GroupMessageEvent, state: T_State):
    """等待过久只失去当前回合；敌方行动后，存活者继续选择下一回合。"""
    if not _begin_combat_resolution(state):
        return
    user_id = str(event.user_id)
    monster_id = state.get("monster_id")
    floor = state.get("floor", 1)
    monster = MONSTERS.get(monster_id)
    floor_data = RIFT_FLOORS.get(floor)

    if not monster or not floor_data:
        _reopen_combat_resolution(state)
        return

    user = _restore_turn_inventory_snapshot(
        _restore_pending_analyzer_use(get_or_create_user(user_id), state), state
    )
    monster_difficulty = state.get('combat_difficulty', monster['difficulty'])
    combat_monster = monster.copy()
    combat_monster['difficulty'] = monster_difficulty

    if not state.get("turn_combat"):
        _initialize_tactical_round(str(monster_id), state)
        _initialize_turn_combat(user, monster, state)
    state["step"] = "awaiting_tactical_round"

    acted_round = int(dict(state.get("turn_combat") or {}).get("round", 1))
    active_monster_id = str(state.get("active_omen_monster_id") or monster_id)
    selected_hp_before = max(
        0, int(dict(state.get("turn_combat") or {}).get("enemy_hp", 0))
    )
    exchange = _resolve_turn_exchange(
        active_monster_id, TIMEOUT_SKIP_TACTIC, "", state,
        bond_power=_turn_bond_power(user, state),
        difficulty=int(monster_difficulty), observation_success=False,
        tactical_outcome={"complete": False},
        combat_user=_combat_effective_user(user, state),
    )
    exchange = _resolve_omen_pack_exchange(state, exchange, TIMEOUT_SKIP_TACTIC)
    exchange = _resolve_omen_multi_exchange(
        state,
        exchange,
        TIMEOUT_SKIP_TACTIC,
        bond_power=_turn_bond_power(user, state),
        difficulty=int(monster_difficulty),
        selected_hp_before=selected_hp_before,
        acted_round=acted_round,
    )
    result_sections = [
        f"📊【第 {acted_round} 回合·敌方抢先】",
        (
            "年年猛地扑过来，把你往身后一推，压低的耳朵差点蹭到你的下巴："
            "“没赶上就先退半步！这一招本小姐陪你挨，可不许闭着眼乱扑喵！”"
        ),
    ]
    if exchange.get("text"):
        result_sections.append(str(exchange["text"]))

    terminal_success: bool | None = None
    if exchange.get("enemy_defeated"):
        terminal_success = True
    elif exchange.get("player_defeated"):
        terminal_success = False
    elif exchange.get("round_limit"):
        terminal_success = False
        state["round_limit_loss"] = True
        result_sections.append(
            "🏁 裂隙在敌人倒下前合拢。年年咬着你的袖口往后拖：“它还站着，这一场就不能算赢！”"
        )

    if terminal_success is not None:
        result_sections = _fold_turn_result_sections(result_sections)
        if result_sections:
            await bot.send(event, "\n\n".join(result_sections))
        await _guarded_combat_resolution(
            bot, event, user, combat_monster, floor_data,
            1.0 if terminal_success else 0.0,
            float(state.get("combat_risk_multiplier", 1.0))
            * float(state.get("strategy_penalty_multiplier", 1.0)),
            state, _turn_bond_power(user, state),
        )
        return

    _reopen_combat_resolution(state)
    _restart_combat_timer(bot, event, state)
    result_sections = _fold_turn_result_sections(result_sections)
    result_sections.append(_tactical_round_prompt(user, monster, state))
    await bot.send(
        event,
        "\n\n".join(text for text in result_sections if text),
    )

async def _combat_timer(bot: Bot, event: GroupMessageEvent, state: T_State):
    await asyncio.sleep(COMBAT_TURN_TIMEOUT_SECONDS)
    user_id = str(event.user_id)
    current_task = asyncio.current_task()
    if COMBAT_TIMEOUTS.get(user_id) is not current_task:
        return
    del COMBAT_TIMEOUTS[user_id]
    await _combat_timeout_fallback(bot, event, state)

def _cancel_combat_timer(user_id: str):
    """清理计时器的辅助函数"""
    if user_id in COMBAT_TIMEOUTS:
        COMBAT_TIMEOUTS[user_id].cancel()
        del COMBAT_TIMEOUTS[user_id]


def _restart_combat_timer(bot: Bot, event: GroupMessageEvent, state: T_State) -> None:
    """每次重新把选择交给玩家时，都从完整的两分钟开始等待。"""
    user_id = str(event.user_id)
    _cancel_combat_timer(user_id)
    COMBAT_TIMEOUTS[user_id] = asyncio.create_task(
        _combat_timer(bot, event, state)
    )


def _consume_pending_analyzer_use(user: dict, state: T_State) -> str:
    """在玩家确认有效战术后消耗一次分析仪耐久，并保留跨轮结算快照。"""
    if (
        not state.get("analyzer_was_used")
        or state.get("analyzer_consumed")
    ):
        return ""

    state.setdefault("settlement_base_inventory", list(user.get("inventory", [])))
    state.setdefault(
        "settlement_base_item_durability", dict(user.get("item_durability", {}))
    )
    break_message = ""
    if "战术分析仪" in user.get("inventory", []):
        user, break_message = consume_item_durability(user, "战术分析仪")
    else:
        print(
            f"[耐久度系统] 玩家 {user.get('id')} 的战术分析仪状态已变化，"
            "跳过本次耐久消耗。"
        )

    # 观察成功后还会进入下一轮输入；该轮会重新读取数据库，因此必须保留
    # 本次尚待最终战斗事务提交的背包与耐久状态。
    state["analyzer_settlement_snapshot"] = {
        "inventory": list(user.get("inventory", [])),
        "item_durability": dict(user.get("item_durability", {})),
    }
    state["analyzer_consumed"] = True
    state["pending_analyzer_break_message"] = break_message
    state["analyzer_was_used"] = False
    return break_message


async def _notify_committed_analyzer_use(
    bot: Bot, event: GroupMessageEvent, state: T_State,
) -> None:
    """战斗事务提交后再报告分析仪损坏。"""
    if not state.get("combat_settled"):
        return
    break_message = state.pop("pending_analyzer_break_message", "")
    if not break_message:
        return
    try:
        await bot.send(event, message=break_message)
    except Exception as exc:
        print(
            f"[耐久度系统] 战术分析仪耐久已提交，但损坏提示发送失败："
            f"{type(exc).__name__}: {exc}"
        )


def _restore_pending_analyzer_use(user: dict, state: T_State) -> dict:
    """恢复多轮战术交互中尚待最终事务提交的分析仪状态。"""
    snapshot = state.get("analyzer_settlement_snapshot")
    if not isinstance(snapshot, dict):
        return user
    user["inventory"] = list(snapshot.get("inventory", user.get("inventory", [])))
    user["item_durability"] = dict(
        snapshot.get("item_durability", user.get("item_durability", {}))
    )
    return user


def _restore_turn_inventory_snapshot(user: dict, state: T_State) -> dict:
    """保留尚未进入最终事务的一次性战斗用品消耗。"""
    snapshot = state.get("turn_inventory_snapshot")
    if isinstance(snapshot, list):
        user["inventory"] = list(snapshot)
    return user


def _record_inventory_delta(base_inventory: list[str], final_inventory: list[str]) -> None:
    """在事务成功后记录背包产销统计，不参与玩家资产结算。"""
    for item_name, count in (Counter(base_inventory) - Counter(final_inventory)).items():
        consume_item(item_name, count)
    for item_name, count in (Counter(final_inventory) - Counter(base_inventory)).items():
        produce_item(item_name, count)


def _strategy_outcome(
    mechanic: dict, choice_index: int, user: dict, state: T_State
) -> dict:
    """处理怪物专属的战前选择，不修改玩家资产。"""
    patterns = mechanic.get("patterns") or []
    if patterns:
        answer = int(state.get("strategy_correct_choice", -1))
        key = "correct_result" if choice_index == answer else "wrong_result"
        return dict(mechanic[key])

    choice_data = mechanic["choices"][choice_index]
    condition = choice_data.get("condition")
    if condition:
        current = int(user.get(condition["field"], 0))
        key = (
            "met_result"
            if current >= int(condition["minimum"])
            else "unmet_result"
        )
        return dict(choice_data[key])
    return dict(choice_data["result"])


def _apply_strategy_outcome(state: T_State, outcome: dict) -> None:
    """在动态难度与能量涌动之上叠加策略修正。"""
    old_difficulty = max(1, int(state.get("combat_difficulty", 1)))
    state["combat_difficulty"] = max(
        1, int(round(old_difficulty * float(outcome.get("difficulty_multiplier", 1.0))))
    )
    state["reward_multiplier"] = (
        float(state.get("reward_multiplier", 1.0))
        * float(outcome.get("reward_multiplier", 1.0))
    )
    state["strategy_success_bonus"] = (
        float(state.get("strategy_success_bonus", 0.0))
        + float(outcome.get("success_bonus", 0.0))
    )
    state["strategy_penalty_multiplier"] = (
        float(state.get("strategy_penalty_multiplier", 1.0))
        * float(outcome.get("penalty_multiplier", 1.0))
    )
    if "collector_theft_chance" in outcome:
        state["collector_theft_chance"] = min(
            1.0, max(0.0, float(outcome["collector_theft_chance"]))
        )


EQUIPMENT_SLOT_LABELS = {
    "weapon": "武器", "armor": "防具", "charm": "饰品",
}


def _combat_effective_user(user: dict, state: T_State) -> dict:
    """返回本场战斗用的装备快照，不改玩家真实穿戴。"""
    disabled_slot = state.get("disabled_equipment_slot")
    if not disabled_slot:
        return user
    effective_user = dict(user)
    equipment = dict(user.get("nian_equipment", {}))
    equipment.pop(disabled_slot, None)
    effective_user["nian_equipment"] = equipment
    return effective_user


def _starry_shelter_activated(user: dict, state: T_State) -> bool:
    """星穹之泪只在一次战败结算中掷一次，且本场失效时不能触发。"""
    if "starry_shelter_activated" in state:
        return bool(state["starry_shelter_activated"])
    combat_user = _combat_effective_user(user, state)
    equipped_charm = str(
        (combat_user.get("nian_equipment") or {}).get("charm", "")
    )
    activated = equipped_charm == "星穹之泪" and random.random() < 0.50
    state["starry_shelter_activated"] = activated
    return activated


def _choose_disabled_equipment(user: dict, monster_id: str, state: T_State) -> str:
    """黑洞吞最高战力装备；铁锈之王随机锈蚀一个已装备槽位。"""
    state.pop("disabled_equipment_slot", None)
    state.pop("disabled_equipment_name", None)
    equipped = [
        (slot, item_name)
        for slot, item_name in user.get("nian_equipment", {}).items()
        if item_name
    ]
    if monster_id not in {"black_hole_sun", "king_of_rust"}:
        return ""
    if not equipped:
        if monster_id == "black_hole_sun":
            return (
                "🌑【黑洞吞噬】它朝你身上的亮光吸了一大口，却只吃到空气。\n"
                "“噗……笨蛋，它饿着肚子呢！趁现在揍它喵！”"
            )
        return (
            "🛠️【锈蚀侵染】锈雾转了一圈，没找到能钻进去的装备。\n"
            "“哼哼，连使坏都扑空啦！”"
        )

    if monster_id == "black_hole_sun":
        full_power = calculate_bond_power(user)

        def equipment_power_loss(entry):
            slot, _ = entry
            trial_state = {"disabled_equipment_slot": slot}
            return full_power - calculate_bond_power(
                _combat_effective_user(user, trial_state)
            )

        slot, item_name = max(equipped, key=equipment_power_loss)
        title = "🌑【黑洞吞噬】"
        line = "最亮的那件被它吞掉了"
        quote = "“呜哇！偏偏挑最厉害的吃……笨蛋，先别慌！”"
    else:
        slot, item_name = random.choice(equipped)
        title = "🛠️【锈蚀侵染】"
        line = "铁锈钻进了装备缝隙"
        quote = "“咿呀，全是锈！笨蛋，这件先别指望啦！”"

    state["disabled_equipment_slot"] = slot
    state["disabled_equipment_name"] = item_name
    slot_label = EQUIPMENT_SLOT_LABELS.get(slot, slot)
    black_hole_lead = ""
    if monster_id == "black_hole_sun":
        black_hole_lead = (
            "年年刚想替你拉紧胸甲，甲片上的光却突然被黑洞一口吸走。"
            "她抓了两下，只摸到一片冰凉。\n"
        )
    return (
        f"{black_hole_lead}{title}本场【{slot_label}·{item_name}】失效！\n"
        f"{line}。{quote}"
    )


def _pending_hellfire_bonus(user: dict) -> int:
    for buff in user.get("active_buffs", []):
        if isinstance(buff, dict) and buff.get("name") == "地狱火附魔":
            return int(buff.get("power_bonus", 0))
    return 0


def _activate_turn_hellfire(user_id: str, user: dict, state: T_State) -> str:
    """首个有效回合消耗一次地狱火，之后用战斗快照维持原有力量。"""
    if state.get("turn_hellfire_applied"):
        return ""
    state["turn_hellfire_applied"] = True
    active_buffs = list(user.get("active_buffs", []))
    selected = next(
        (
            buff for buff in active_buffs
            if isinstance(buff, dict) and buff.get("name") == "地狱火附魔"
        ),
        None,
    )
    if not selected:
        state["turn_hellfire_bonus"] = 0
        return ""
    state["turn_hellfire_bonus"] = int(selected.get("power_bonus", 0))
    active_buffs.remove(selected)
    update_user_assets_hybrid(user_id, {"active_buffs": active_buffs})
    user["active_buffs"] = active_buffs
    return (
        "附魔石“轰”地吐出一圈赤红火焰，顺着你们交握的手缠上年年的爪尖。\n"
        "她明明被烫得耳朵一抖，还是扬起下巴露出小虎牙："
        "“这点温度正好给本小姐热爪！坏家伙，准备变成烤鱼……"
        "不对，是准备挨揍吧！”"
    )


def _canonical_rift_tactic(choice: str) -> str:
    return {
        "1": "强袭猛攻", "强袭猛攻": "强袭猛攻",
        "2": "稳固协防", "稳固协防": "稳固协防",
        "3": "观察弱点", "观察弱点": "观察弱点",
        "8": "破位战技", "攻坚战技": "破位战技", "破位战技": "破位战技", "破部位": "破位战技",
        "9": "反击战技", "反击战技": "反击战技", "反击": "反击战技",
        "10": "净律战技", "净律战技": "净律战技", "净化": "净律战技",
        "11": "羁绊连携", "羁绊连携": "羁绊连携", "连携": "羁绊连携",
        "战场摄影": "战场摄影", "拍摄": "战场摄影", "摄影": "战场摄影",
    }.get(choice, "")


def _record_rift_tactic(user_id: str, user: dict, choice: str) -> None:
    tactic = _canonical_rift_tactic(choice)
    if not tactic:
        return
    update_user_assets_hybrid(user_id, {"last_rift_tactic": tactic})
    user["last_rift_tactic"] = tactic


def _displayed_bond_power(user: dict, state: T_State) -> int:
    effective_user = _combat_effective_user(user, state)
    # 旧结算会在 calculate_bond_power 已计入附魔后再追加一次；显示必须与实战一致。
    hellfire_bonus = (
        int(state.get("turn_hellfire_bonus", 0)) * 2
        if state.get("turn_hellfire_applied")
        else _pending_hellfire_bonus(effective_user)
    )
    return calculate_bond_power(effective_user) + hellfire_bonus


def _rift_power_assessment(bond_power: int, difficulty: int) -> tuple[str, str]:
    ratio = float(bond_power) / max(1, int(difficulty))
    if ratio >= 1.5:
        return "✨ 战力碾压", "“哼哼，就这点本事？笨蛋，跟紧本小姐！”"
    if ratio >= 1.0:
        return "✅ 战力优势", "“能打！笨蛋，别抢本小姐的风头喵！”"
    if ratio >= 0.75:
        return "⚠️ 战力劣势", "“这家伙有点硬……笨蛋，不许逞强！”"
    if ratio >= 0.5:
        return "🚨 战力悬殊", "“呜……这家伙不好惹。笨蛋，抓紧我，别乱冲！”"
    return "☠️ 极度危险", "“不许冲！笨蛋，先跟本小姐一起撤！”"


def _rift_threat_text(bond_power: int, difficulty: int) -> str:
    """无分析仪时只给一句就位提示，不再堆叠动作。"""
    return "🐾 [年年已就位] “笨蛋，看准了再出爪喵！”"


def _health_bar(remaining_ratio: float) -> tuple[str, int, str]:
    ratio = max(0.0, min(1.0, float(remaining_ratio)))
    percent = int(round(ratio * 100))
    filled = max(0, min(10, int(ratio * 10 + 0.5)))
    bar = "█" * filled + "░" * (10 - filled)
    if percent <= 0:
        condition = "败退"
    elif percent <= 35:
        condition = "重伤"
    elif percent <= 55:
        condition = "负伤"
    elif percent <= 75:
        condition = "中伤"
    elif percent < 100:
        condition = "轻伤"
    else:
        condition = "完好"
    return bar, percent, condition


# 多轮战斗只保存本场临时状态；玩家资产仍然只在原有胜负事务里结算。
# 只有确实适合“拆部位”的敌人才拥有部位，不给所有小怪硬套同一张皮。
TURN_PART_PROFILES = {
    "crystalline_scorpion": {
        "parts": [
            {"key": "tail", "name": "尾刺", "hp": 30},
            {"key": "left_claw", "name": "左钳", "hp": 26},
            {"key": "right_claw", "name": "右钳", "hp": 26},
            {"key": "core", "name": "躯壳核心", "hp": 70, "core": True},
        ],
        "part_rewards": {
            "tail": {"item": "晶蝎尾棘", "quantity": 1},
            "left_claw": {"item": "晶钳碎片", "quantity": 1},
            "right_claw": {"item": "晶钳碎片", "quantity": 1},
        },
    },
    "gluttonous_slime": {
        "parts": [
            {"key": "maw", "name": "吞食胶口", "hp": 32},
            {"key": "belly", "name": "饱胀腹核", "hp": 48},
            {"key": "core", "name": "流动核心", "hp": 100, "core": True},
        ],
        "part_rewards": {
            "maw": {"item": "吞食胶齿", "quantity": 1},
            "belly": {"item": "饱胀胶核", "quantity": 1},
        },
    },
    "moonlit_moth": {
        "parts": [
            {"key": "left_wing", "name": "左翼", "hp": 28},
            {"key": "right_wing", "name": "右翼", "hp": 28},
            {"key": "core", "name": "月辉核心", "hp": 68, "core": True},
        ],
        "set_reward": {
            "key": "both_wings", "requires": ["left_wing", "right_wing"],
            "item": "破碎的梦境碎片", "quantity": 1,
        },
        "part_rewards": {
            "left_wing": {"item": "月辉鳞粉", "quantity": 1},
            "right_wing": {"item": "月辉鳞粉", "quantity": 1},
        },
    },
    "moonshadow_moth": {
        "parts": [
            {"key": "left_wing", "name": "左翼", "hp": 30},
            {"key": "right_wing", "name": "右翼", "hp": 30},
            {"key": "core", "name": "月影核心", "hp": 75, "core": True},
        ],
        "set_reward": {
            "key": "both_wings", "requires": ["left_wing", "right_wing"],
            "item": "破碎的梦境碎片", "quantity": 1,
        },
        "part_rewards": {
            "left_wing": {"item": "月影鳞粉", "quantity": 1},
            "right_wing": {"item": "月影鳞粉", "quantity": 1},
        },
    },
    "spirit_of_the_emerald_ancient": {
        "parts": [
            {"key": "roots", "name": "翡翠根须", "hp": 34},
            {"key": "canopy", "name": "古树冠层", "hp": 38},
            {"key": "core", "name": "年轮核心", "hp": 82, "core": True},
        ],
        "part_rewards": {
            "roots": {"item": "翡翠根须纤维", "quantity": 1},
            "canopy": {"item": "翡翠叶晶", "quantity": 1},
        },
        "blueprint_page": {"requires": ["roots", "canopy"], "item": "《黯然手记·残页·古树根须》"},
    },
    "deepdream_jellyfish": {
        "parts": [
            {"key": "left_tentacle", "name": "左侧梦触", "hp": 28},
            {"key": "right_tentacle", "name": "右侧梦触", "hp": 28},
            {"key": "core", "name": "沉梦伞核", "hp": 76, "core": True},
        ],
        "part_rewards": {
            "left_tentacle": {"item": "沉梦触丝", "quantity": 1},
            "right_tentacle": {"item": "沉梦触丝", "quantity": 1},
        },
    },
    "mirror_realm_phantom": {
        "parts": [
            {"key": "left_mirror", "name": "左镜像", "hp": 32},
            {"key": "right_mirror", "name": "右镜像", "hp": 32},
            {"key": "core", "name": "幻影本相", "hp": 80, "core": True},
        ],
        "part_rewards": {
            "left_mirror": {"item": "无瑕镜屑", "quantity": 1},
            "right_mirror": {"item": "镜界的定位针", "quantity": 1},
        },
        "blueprint_page": {"requires": ["left_mirror", "right_mirror"], "item": "《黯然手记·残页·镜界》"},
    },
    "stardust_siren": {
        "parts": [
            {"key": "harp", "name": "星弦", "hp": 32},
            {"key": "veil", "name": "歌雾", "hp": 30},
            {"key": "core", "name": "歌者核心", "hp": 76, "core": True},
        ],
        "part_rewards": {
            "harp": {"item": "缚星断弦", "quantity": 1},
            "veil": {"item": "星雾纱", "quantity": 1},
        },
    },
    "guardian_drake": {
        "parts": [
            {"key": "left_wing", "name": "左翼", "hp": 36},
            {"key": "right_wing", "name": "右翼", "hp": 36},
            {"key": "crown", "name": "星冠", "hp": 32},
            {"key": "core", "name": "幼龙胸核", "hp": 88, "core": True},
        ],
        "part_rewards": {
            "left_wing": {"item": "折断的星翼骨", "quantity": 1},
            "right_wing": {"item": "折断的星翼骨", "quantity": 1},
            "crown": {"item": "黯淡星冠片", "quantity": 1},
        },
    },
    "oblivion_reaper": {
        "parts": [
            {"key": "scythe", "name": "遗忘镰刃", "hp": 40},
            {"key": "cloak", "name": "记忆斗篷", "hp": 34},
            {"key": "core", "name": "收割者核心", "hp": 84, "core": True},
        ],
        "part_rewards": {
            "scythe": {"item": "遗忘镰刃屑", "quantity": 1},
            "cloak": {"item": "遗忘披风残页", "quantity": 1},
        },
    },
    "primordial_chimera": {
        "parts": [
            {"key": "dragon_head", "name": "龙首", "hp": 40},
            {"key": "goat_head", "name": "羊首", "hp": 38},
            {"key": "serpent_head", "name": "蛇首", "hp": 36},
            {"key": "core", "name": "共享心核", "hp": 100, "core": True},
        ],
        "part_rewards": {
            "dragon_head": {"item": "始源灼鳞", "quantity": 1},
            "goat_head": {"item": "封律断角", "quantity": 1},
            "serpent_head": {"item": "蚀梦蛇蜕", "quantity": 1},
        },
        "blueprint_page": {"requires": ["dragon_head", "goat_head", "serpent_head"], "item": "《黯然手记·残页·奇美拉》"},
    },
    "sands_of_time_wyrm": {
        "parts": [
            {"key": "hourglass", "name": "时砂囊", "hp": 38},
            {"key": "jaw", "name": "砂时颚", "hp": 36},
            {"key": "core", "name": "沙虫心环", "hp": 88, "core": True},
        ],
        "part_rewards": {
            "hourglass": {"item": "时砂囊膜", "quantity": 1},
            "jaw": {"item": "砂时颚片", "quantity": 1},
        },
    },

    # 楼层首领：外侧部位只在手动拆解后产出；本体生命仍只有一条。
    "ruined_capital_sentinel": {
        "parts": [
            {"key": "lens", "name": "警戒镜组", "hp": 28},
            {"key": "spine", "name": "传动脊", "hp": 32},
            {"key": "core", "name": "守卫核心", "hp": 100, "core": True},
        ],
        "part_rewards": {"lens": {"item": "废都守卫的红色镜片", "quantity": 1}, "spine": {"item": "守卫的传动脊骨", "quantity": 1}},
        "blueprint_page": {"requires": ["lens", "spine"], "item": "《黯然手记·残页·废都警钟》"},
    },
    "king_of_rust": {
        "parts": [
            {"key": "crown", "name": "王锈冠", "hp": 32},
            {"key": "furnace", "name": "锈蚀炉心", "hp": 36},
            {"key": "core", "name": "铁王核心", "hp": 100, "core": True},
        ],
        "part_rewards": {"crown": {"item": "铁锈王冠碎片", "quantity": 1}, "furnace": {"item": "尚有余温的炉心", "quantity": 1}},
        "blueprint_page": {"requires": ["crown", "furnace"], "item": "《黯然手记·残页·锈王冠》"},
    },
    "oracle_of_glitches": {
        "parts": [
            {"key": "oracle", "name": "预言晶簇", "hp": 34},
            {"key": "eye", "name": "校验瞳", "hp": 34},
            {"key": "core", "name": "故障神谕核", "hp": 100, "core": True},
        ],
        "part_rewards": {"oracle": {"item": "神谕水晶碎片", "quantity": 1}, "eye": {"item": "故障神谕的眼瞳", "quantity": 1}},
        "blueprint_page": {"requires": ["oracle", "eye"], "item": "《黯然手记·残页·错误的预言》"},
    },
    "nexus_of_entropy": {
        "parts": [
            {"key": "shell", "name": "熵增外壳", "hp": 38},
            {"key": "pulse", "name": "零序脉冲器", "hp": 38},
            {"key": "core", "name": "熵增核心", "hp": 100, "core": True},
        ],
        "part_rewards": {"shell": {"item": "熵增核心的外壳", "quantity": 1}, "pulse": {"item": "静止的熵流核心", "quantity": 1}},
        "blueprint_page": {"requires": ["shell", "pulse"], "item": "《黯然手记·残页·逆流》"},
    },
    "abyssal_dealer": {
        "parts": [
            {"key": "wheel", "name": "筹码齿轮", "hp": 38},
            {"key": "contract", "name": "契约皮卷", "hp": 40},
            {"key": "core", "name": "荷官心核", "hp": 100, "core": True},
        ],
        "part_rewards": {"wheel": {"item": "深渊荷官的筹码", "quantity": 1}, "contract": {"item": "未完成的深渊契约", "quantity": 1}},
        "blueprint_page": {"requires": ["wheel", "contract"], "item": "《黯然手记·残页·深渊赌局》"},
    },
    "the_unfinished_symphony": {
        "parts": [
            {"key": "bow", "name": "断裂的指挥棒", "hp": 40},
            {"key": "note", "name": "悬停终音", "hp": 40},
            {"key": "core", "name": "未完乐章核", "hp": 100, "core": True},
        ],
        "part_rewards": {"bow": {"item": "断裂的指挥棒", "quantity": 1}, "note": {"item": "没有落下的终音", "quantity": 1}},
        "blueprint_page": {"requires": ["bow", "note"], "item": "《黯然手记·残页·未完乐章》"},
    },
    "nyan_03_genesis_alpha": {
        "parts": [
            {"key": "compiler", "name": "创世编译翼", "hp": 42},
            {"key": "memory", "name": "原型记忆束", "hp": 42},
            {"key": "core", "name": "创世纪原型核", "hp": 100, "core": True},
        ],
        "part_rewards": {"compiler": {"item": "创世纪的残片", "quantity": 1}, "memory": {"item": "Nyan-03的记忆丝", "quantity": 1}},
        "blueprint_page": {"requires": ["compiler", "memory"], "item": "《黯然手记·残页·创世纪》"},
    },
    "finality_observer": {
        "parts": [
            {"key": "scale", "name": "终点刻度盘", "hp": 42},
            {"key": "membrane", "name": "透明观测翼", "hp": 42},
            {"key": "core", "name": "终焉观测核", "hp": 100, "core": True},
        ],
        "part_rewards": {"scale": {"item": "终焉刻度盘碎片", "quantity": 1}, "membrane": {"item": "观测者的透明薄翼", "quantity": 1}},
        "blueprint_page": {"requires": ["scale", "membrane"], "item": "《黯然手记·残页·终焉之眼》"},
    },
    "yin_yang_arbiter": {
        "parts": [
            {"key": "yang", "name": "阳裁轮", "hp": 43},
            {"key": "yin", "name": "阴裁镜", "hp": 43},
            {"key": "core", "name": "两仪裁定核", "hp": 100, "core": True},
        ],
        "part_rewards": {"yang": {"item": "裁定者的阳轮", "quantity": 1}, "yin": {"item": "裁定者的阴镜", "quantity": 1}},
        "blueprint_page": {"requires": ["yang", "yin"], "item": "《黯然手记·残页·阴阳裁定》"},
    },
    "forbidden_sealer": {
        "parts": [
            {"key": "lock", "name": "禁忌封锁", "hp": 44},
            {"key": "wax", "name": "封印蜡层", "hp": 44},
            {"key": "core", "name": "封印官本核", "hp": 100, "core": True},
        ],
        "part_rewards": {"lock": {"item": "禁忌封印的钥舌", "quantity": 1}, "wax": {"item": "融化的封印蜡", "quantity": 1}},
        "blueprint_page": {"requires": ["lock", "wax"], "item": "《黯然手记·残页·禁忌封锁》"},
    },
    "oathbreaker_king": {
        "parts": [
            {"key": "crown", "name": "断誓王冠", "hp": 45},
            {"key": "bloodiron", "name": "君王的血铁战铠", "hp": 45},
            {"key": "core", "name": "背誓王心", "hp": 100, "core": True},
        ],
        "part_rewards": {"crown": {"item": "破碎的背誓王冠", "quantity": 1}, "bloodiron": {"item": "君王战铠的血铁", "quantity": 1}},
        "blueprint_page": {"requires": ["crown", "bloodiron"], "item": "《黯然手记·残页·背誓王冠》"},
    },
    "rogue_prospecting_core": {
        "parts": [
            {"key": "probe", "name": "失控的勘探针", "hp": 46},
            {"key": "ore", "name": "过载矿舱", "hp": 46},
            {"key": "core", "name": "勘探主核", "hp": 100, "core": True},
        ],
        "part_rewards": {"probe": {"item": "失控的勘探针", "quantity": 1}, "ore": {"item": "过载的矿石核心", "quantity": 1}},
        "blueprint_page": {"requires": ["probe", "ore"], "item": "《黯然手记·残页·失控勘探》"},
    },
    "chaos_lullaby": {
        "parts": [
            {"key": "string", "name": "摇篮曲的断弦", "hp": 50},
            {"key": "dust", "name": "安眠尘囊", "hp": 50},
            {"key": "core", "name": "混沌曲核", "hp": 100, "core": True},
        ],
        "part_rewards": {"string": {"item": "摇篮曲的断弦", "quantity": 1}, "dust": {"item": "沉睡的混沌尘", "quantity": 1}},
        "blueprint_page": {"requires": ["string", "dust"], "item": "《黯然手记·残页·混沌摇篮曲》"},
    },
    "scribe_of_fate": {
        "parts": [
            {"key": "quill", "name": "书记官的命运笔", "hp": 52},
            {"key": "spine", "name": "被撕下的书脊", "hp": 52},
            {"key": "core", "name": "书记官命核", "hp": 100, "core": True},
        ],
        "part_rewards": {"quill": {"item": "书记官的命运笔尖", "quantity": 1}, "spine": {"item": "被撕下的书脊", "quantity": 1}},
        "blueprint_page": {"requires": ["quill", "spine"], "item": "《黯然手记·残页·宿命书页》"},
    },
    "the_unwritten_god": {
        "parts": [
            {"key": "page", "name": "空白的神性书页", "hp": 56},
            {"key": "name", "name": "未被写下的名字", "hp": 56},
            {"key": "core", "name": "无字神核", "hp": 100, "core": True},
        ],
        "part_rewards": {"page": {"item": "空白的神性书页", "quantity": 1}, "name": {"item": "未被写下的名字", "quantity": 1}},
        "blueprint_page": {"requires": ["page", "name"], "item": "《黯然手记·残页·空白神名》"},
    },
}

# 内部仍沿用 parts 字段，保证旧结算、掉落和存档兼容；面对玩家时按真实
# 性质展示。镜像、武装、场域和规则锚点不再冒充生物肢体。
TARGET_INTERACTION_PROFILES = {
    "mirror_realm_phantom": {
        "left_mirror": ("镜像", "击散"), "right_mirror": ("镜像", "击散"),
    },
    "stardust_siren": {
        "harp": ("武装", "折断"), "veil": ("场域", "驱散"),
    },
    "oblivion_reaper": {
        "scythe": ("武装", "缴械"), "cloak": ("披挂", "撕开"),
    },
    "ruined_capital_sentinel": {
        "lens": ("模块", "拆毁"), "spine": ("模块", "拆毁"),
    },
    "king_of_rust": {
        "crown": ("装甲", "击碎"), "furnace": ("模块", "拆毁"),
    },
    "oracle_of_glitches": {
        "oracle": ("模块", "拆毁"), "eye": ("模块", "拆毁"),
    },
    "nexus_of_entropy": {
        "shell": ("模块", "拆毁"), "pulse": ("模块", "拆毁"),
    },
    "abyssal_dealer": {
        "wheel": ("赌具", "砸毁"), "contract": ("契约", "撕毁"),
    },
    "the_unfinished_symphony": {
        "bow": ("指挥器", "折断"), "note": ("悬音", "打断"),
    },
    "nyan_03_genesis_alpha": {
        "compiler": ("模块", "拆毁"), "memory": ("模块", "拆毁"),
    },
    "finality_observer": {
        "scale": ("仪器", "拆毁"), "membrane": ("观测幕", "撕开"),
    },
    "yin_yang_arbiter": {
        "yang": ("法器", "击碎"), "yin": ("法器", "击碎"),
    },
    "forbidden_sealer": {
        "lock": ("封锁", "解除"), "wax": ("封印", "剥离"),
    },
    "oathbreaker_king": {
        "crown": ("王冠", "击碎"), "bloodiron": ("战铠", "卸除"),
    },
    "rogue_prospecting_core": {
        "probe": ("模块", "拆毁"), "ore": ("模块", "拆毁"),
    },
    "chaos_lullaby": {
        "string": ("声源", "断弦"), "dust": ("场域", "驱散"),
    },
    "scribe_of_fate": {
        "quill": ("持有物", "缴械"), "spine": ("命书", "撕开"),
    },
    "the_unwritten_god": {
        "page": ("空白法则", "留痕"), "name": ("未成神名", "写成"),
    },
}


# 只有能被真正砍坏的肢体、武装、装甲和机械模块才走生命值。
# 镜像、歌雾、悬音与法则各自使用不同的解决条件；内部仍保留 hp=1/0
# 作为旧存档和目标筛选的兼容标记，但玩家的行动不再给这些概念“扣血”。
TARGET_RESOLUTION_RULES = {
    "mirror_realm_phantom": {
        "left_mirror": {
            "mode": "disperse", "goal": 2,
            "roles": {"强袭猛攻"},
            "hint": "猛攻击散映出动作的残像",
        },
        "right_mirror": {
            "mode": "reveal", "goal": 2,
            "roles": {"观察弱点", "净律战技"},
            "hint": "观察或净律找出藏在反光后的本相",
        },
    },
    "stardust_siren": {
        "veil": {
            "mode": "disperse", "goal": 2,
            "roles": {"观察弱点", "净律战技"},
            "hint": "观察或净律驱散歌雾",
        },
    },
    "the_unfinished_symphony": {
        "note": {
            "mode": "interrupt", "goal": 2,
            "roles": {"稳固协防", "观察弱点", "净律战技"},
            "hint": "协防、观察或净律截住悬而未落的终音",
        },
    },
    "chaos_lullaby": {
        "dust": {
            "mode": "disperse", "goal": 2,
            "roles": {"观察弱点", "净律战技"},
            "hint": "观察或净律吹散安眠尘",
        },
    },
    "the_unwritten_god": {
        "page": {
            "mode": "inscribe", "goal": 2,
            "roles": {"观察弱点", "净律战技"},
            "hint": "观察或净律在空白上留下证据",
        },
        "name": {
            "mode": "compose", "goal": 3,
            "roles": {"强袭猛攻", "稳固协防", "观察弱点"},
            "distinct_roles": True,
            "hint": "用三种不同的基础战术把名字写完整",
        },
    },
}


def _target_interaction(monster_id: str, part: dict) -> tuple[str, str]:
    if part.get("core"):
        return "本体", "击溃"
    configured = TARGET_INTERACTION_PROFILES.get(str(monster_id), {})
    return tuple(configured.get(str(part.get("key", "")), ("身体部位", "击破")))


def _target_resolution_rule(monster_id: str, part: dict) -> dict:
    return dict(
        TARGET_RESOLUTION_RULES.get(str(monster_id), {}).get(
            str(part.get("key", "")), {}
        )
    )


def _target_action_hint(monster_id: str, part: dict) -> str:
    return str(_target_resolution_rule(monster_id, part).get("hint", ""))


def _target_status_text(monster_id: str, part: dict, *, deep_scan: bool) -> str:
    interaction = globals().get("_target_interaction")
    category, _verb = (
        interaction(monster_id, part)
        if callable(interaction) else ("核心" if part.get("core") else "目标", "处理")
    )
    rule = _target_resolution_rule(monster_id, part)
    mode = str(rule.get("mode", ""))
    if mode:
        progress = max(0, int(part.get("resolution_progress", 0)))
        goal = max(1, int(rule.get("goal", 1)))
        progress_label = {
            "disperse": "消散", "reveal": "显形", "interrupt": "断拍",
            "inscribe": "留痕", "compose": "写成",
        }.get(mode, "处理")
        condition = f"{progress_label} {progress}/{goal}"
    elif deep_scan:
        condition = f"{max(0, int(part['hp']))}/{max(1, int(part['max_hp']))}"
    else:
        condition = "受损" if int(part["hp"]) * 2 <= int(part["max_hp"]) else "完整"
    return f"{part['name']}〔{category}·{condition}〕"

# 这是高投入的一次性战斗工具，不是象征性“1 个材料”配方。
# 定价同时吃裂隙、农场与日常资产；完整审计见本次交付说明。
RIFT_COMBAT_SUPPLY_RECIPES = {
    "热鱼口粮": {
        "required_floor": 1,
        "fish_cost": 0,
        "materials": {"小杂鱼": 10},
        "seasonal_crop_cost": 1,
        "slot": "meal",
        "description": "出战前吃下；血量第一次降至一半时恢复 20 点，并止住一层流血。",
    },
    "裂晶破甲楔": {
        "required_floor": 20,
        "fish_cost": 500,
        "materials": {
            "暗影晶体": 8,
            "破损的零件": 15,
            "机械齿轮": 12,
            "奇怪的矿石": 10,
        },
        "description": "战斗中指定一个外侧目标，造成 60 点破甲伤害；仍会承受该回合反击。",
        "slot": "supply",
    },
    "醒梦熏香": {
        "required_floor": 15,
        "fish_cost": 1000,
        "materials": {
            "破碎的梦境碎片": 10,
            "虚空残渣": 30,
            "安抚的熏香": 5,
            "光之麦粒": 20,
        },
        "description": "战斗中清除持续伤害与控制，恢复 35 点血量并撑起 35 点护盾。",
        "slot": "supply",
    },
    "战技组件·裂口追猎": {
        "required_floor": 12,
        "fish_cost": 0,
        "materials": {"晶蝎尾棘": 2, "月辉鳞粉": 1},
        "description": "装在武器战技旁；处理外侧目标时再压低一截架势。",
        "slot": "component",
        "art": "破位战技",
    },
    "战技组件·回响护片": {
        "required_floor": 24,
        "fish_cost": 0,
        # 首批组件只使用可重复狩猎来源；首通 Boss 的部位材料留给后续高阶锻造，
        # 避免老玩家因已经通关而永远拿不到新配方所需材料。
        "materials": {"晶钳碎片": 2, "沉梦触丝": 1, "守住的残星微光": 1},
        "description": "装在护甲战技旁；反击后多留住一些护盾。",
        "slot": "component",
        "art": "反击战技",
    },
    "战技组件·醒律香匣": {
        "required_floor": 32,
        "fish_cost": 0,
        "materials": {"缚星断弦": 2, "时砂囊膜": 1},
        "description": "装在饰品战技旁；净律后替下一次控制留一道缓冲。",
        "slot": "component",
        "art": "净律战技",
    },
}


BATTLE_ARTS = {
    "破位战技": {"slot": "weapon", "cost": 2, "component": "战技组件·裂口追猎"},
    "反击战技": {"slot": "armor", "cost": 2, "component": "战技组件·回响护片"},
    "净律战技": {"slot": "charm", "cost": 2, "component": "战技组件·醒律香匣"},
}


def _battle_art_display_name(tactic: str) -> str:
    # 旧键名继续用于存档、冷却与玩家旧配置；面对玩家统一写成可用于
    # 身体、护甲、武器、镜像、法阵等一切目标的“攻坚战技”。
    return "攻坚战技" if tactic == "破位战技" else str(tactic)

# 每一种裂隙怪物都有独立的短回合耐久档案：
# （本体生命、架势、回合上限、伤害压力）。原有意图、掉落和特殊机制不改。
MONSTER_COMBAT_BALANCE = {
    "whispering_shadow": (95, 50, 4, 0.90),
    "flickering_glitch_sprite": (105, 55, 4, 0.95),
    "aberrant_eye": (110, 55, 4, 1.00),
    "tear_stained_teddy": (100, 50, 4, 0.95),
    "gluttonous_slime": (125, 70, 5, 1.00),
    "glitched_mimic": (135, 75, 5, 1.05),
    "anxious_gear_swarm": (135, 70, 5, 1.05),
    "echoing_nightmare": (130, 70, 5, 1.05),
    "void_leviathan_larva": (125, 65, 4, 1.00),
    "catnip_elemental": (120, 65, 4, 1.00),
    "origami_dragon": (145, 80, 5, 1.05),
    "ruined_capital_sentinel": (155, 85, 5, 1.08),
    "chrono_wasp": (135, 75, 5, 1.05),
    "quantum_squirrel": (120, 60, 4, 1.00),
    "grief_harvester": (145, 80, 5, 1.08),
    "sentient_mistake": (140, 75, 5, 1.05),
    "crystalline_cactoid": (140, 80, 5, 1.05),
    "the_collector": (150, 85, 5, 1.10),
    "jester_of_chaos": (145, 80, 5, 1.08),
    "data_wraith": (140, 75, 5, 1.05),
    "obsidian_golem": (155, 90, 5, 1.10),
    "ink_stained_leviathan": (155, 85, 5, 1.08),
    "doppelganger": (150, 85, 5, 1.10),
    "starforged_guardian": (160, 90, 5, 1.10),
    "voracious_archive": (160, 90, 5, 1.10),
    "silent_watcher": (155, 90, 5, 1.10),
    "librarian_of_forgotten_lore": (150, 85, 5, 1.08),
    "paradox_engine": (165, 95, 5, 1.12),
    "sandman_of_shattered_dreams": (150, 85, 5, 1.08),
    "memory_devourer": (155, 90, 5, 1.10),
    "king_of_rust": (160, 95, 5, 1.12),
    "the_auditor": (150, 85, 5, 1.10),
    "chained_muse": (155, 90, 5, 1.10),
    "forgotten_hero_echo": (155, 85, 5, 1.08),
    "reality_shredder": (160, 90, 5, 1.12),
    "gatekeeper_of_silence": (160, 95, 5, 1.12),
    "black_hole_sun": (165, 95, 5, 1.15),
    "anomaly_04": (165, 95, 5, 1.15),
    "nyan_02_omega": (165, 95, 5, 1.15),
    "oracle_of_glitches": (165, 100, 5, 1.15),
    "weaver_of_fate": (160, 95, 5, 1.12),
    "nexus_of_entropy": (170, 100, 5, 1.16),
    "god_is_typing": (175, 105, 5, 1.18),
    "abyssal_dealer": (170, 100, 5, 1.16),
    "the_unfinished_symphony": (170, 100, 5, 1.16),
    "nyan_03_genesis_alpha": (175, 105, 5, 1.18),
    "finality_observer": (175, 105, 5, 1.18),
    "forbidden_sealer": (175, 105, 5, 1.18),
    "oathbreaker_king": (175, 105, 5, 1.18),
    "rogue_prospecting_core": (175, 105, 5, 1.18),
    "moonlit_moth": (140, 80, 5, 1.08),
    "echoing_pixie": (145, 85, 5, 1.10),
    "yin_yang_arbiter": (180, 110, 5, 1.20),
    "spirit_of_the_emerald_ancient": (180, 110, 5, 1.18),
    "mist_singer": (145, 85, 5, 1.10),
    "crystalline_scorpion": (150, 90, 5, 1.12),
    "deepdream_jellyfish": (155, 90, 5, 1.12),
    "mirror_realm_phantom": (180, 110, 5, 1.20),
    "stardust_siren": (160, 95, 5, 1.15),
    "guardian_drake": (165, 100, 5, 1.18),
    "primordial_chimera": (185, 115, 5, 1.22),
    "oblivion_reaper": (170, 105, 5, 1.20),
    "chaos_lullaby": (180, 110, 5, 1.22),
    "moonshadow_moth": (165, 100, 5, 1.18),
    "starlight_elemental": (155, 90, 5, 1.12),
    "runic_guardian": (165, 100, 5, 1.18),
    "sands_of_time_wyrm": (170, 105, 5, 1.20),
    "scribe_of_fate": (185, 115, 5, 1.22),
    "celestial_chanter": (165, 100, 5, 1.18),
    "null_sentinel": (170, 105, 5, 1.20),
    "primordial_spirit": (175, 110, 5, 1.22),
    "the_unwritten_god": (190, 120, 5, 1.25),
    "hellfire_beast": (180, 110, 5, 1.22),
}


BOSS_COMBAT_BALANCE = {
    "ruined_capital_sentinel": (185, 110, 6, 1.10),
    "king_of_rust": (180, 120, 7, 1.13),
    "oracle_of_glitches": (170, 120, 7, 1.16),
    "nexus_of_entropy": (205, 135, 7, 1.17),
    "abyssal_dealer": (205, 140, 7, 1.18),
    "the_unfinished_symphony": (210, 140, 7, 1.18),
    "nyan_03_genesis_alpha": (215, 145, 7, 1.19),
    "finality_observer": (215, 145, 7, 1.20),
    "yin_yang_arbiter": (215, 145, 7, 1.20),
    "forbidden_sealer": (220, 150, 7, 1.21),
    "oathbreaker_king": (225, 150, 8, 1.22),
    "rogue_prospecting_core": (260, 160, 8, 1.22),
    "spirit_of_the_emerald_ancient": (330, 205, 7, 1.20),
    "mirror_realm_phantom": (240, 160, 8, 1.23),
    "primordial_chimera": (255, 170, 8, 1.25),
    "chaos_lullaby": (270, 180, 9, 1.28),
    "scribe_of_fate": (285, 190, 9, 1.31),
    "the_unwritten_god": (300, 210, 10, 1.35),
}


BOSS_PHASE_LABELS = {
    "ruined_capital_sentinel": ("红光转向", "炉心超载"),
    "king_of_rust": ("王座起身", "锈冠崩裂"),
    "oracle_of_glitches": ("预言错位", "神谕失控"),
    "nexus_of_entropy": ("熵流倒卷", "核心坍缩"),
    "abyssal_dealer": ("筹码翻面", "赌桌封门"),
    "the_unfinished_symphony": ("第二乐章", "终音追拍"),
    "nyan_03_genesis_alpha": ("复制重启", "创世过载"),
    "finality_observer": ("终点逼近", "最后凝望"),
    "yin_yang_arbiter": ("两仪倒转", "阴阳合裁"),
    "forbidden_sealer": ("封锁换位", "禁门尽闭"),
    "oathbreaker_king": ("旧誓碎裂", "王冠背誓"),
    "rogue_prospecting_core": ("探针齐鸣", "矿核过载"),
    "spirit_of_the_emerald_ancient": ("年轮苏醒", "古根暴长"),
    "mirror_realm_phantom": ("万镜换面", "本相显形"),
    "primordial_chimera": ("多首狂暴", "共享心核"),
    "chaos_lullaby": ("副歌回返", "永眠终章"),
    "scribe_of_fate": ("命页续写", "结局落笔"),
    "the_unwritten_god": ("世界褪白", "神名抹除"),
}


BOSS_PHASE_REQUIREMENTS = {
    "spirit_of_the_emerald_ancient": {"roots", "canopy"},
    "mirror_realm_phantom": {"left_mirror", "right_mirror"},
    "primordial_chimera": {"dragon_head", "goat_head", "serpent_head"},
}


EQUIPMENT_INITIATIVE = {
    "幽影行者风衣": 8,
    "灵猫之敏捷软甲": 12,
    "虚空漫游者大衣": 7,
    "瞬影奇袭之服": 20,
    "净化的猫爪刃": 3,
    "净化的猫爪刃 (地狱火)": 4,
    "神罚之爪·天启": 5,
    "始源之喵刃·创世纪": 6,
    "烬星裁决": 5,
    "绯红警戒": 8,
    "锈心先锋": 14,
}


def _combat_balance_profile(monster_id: str, state: T_State) -> dict:
    is_boss = bool(state.get("is_boss_encounter") or state.get("boss_rematch"))
    raw = (
        BOSS_COMBAT_BALANCE.get(monster_id)
        if is_boss else MONSTER_COMBAT_BALANCE.get(monster_id)
    )
    hp, poise, rounds, pressure = raw or (120, 60, 4, 1.0)
    tier = "首领" if is_boss else ("精英" if hp >= 150 else "普通")
    if tier == "精英":
        # 精英不靠把楼层战力再抬一档来冒充首领，而是拥有更长的有效血条
        # 与架势。这样普通怪的正确应对率和精英率能分层，同时保留原机制。
        hp = int(round(int(hp) * 1.12))
        poise = int(round(int(poise) * 1.08))
    grace_rounds = 2 if tier in {"首领", "精英"} else 1
    return {
        "tier": tier,
        "hp": max(1, int(hp)),
        "poise": max(1, int(poise)),
        "rounds": max(1, int(rounds)),
        "grace_rounds": grace_rounds,
        "max_rounds": max(1, int(rounds)) + grace_rounds,
        "pressure": max(0.5, float(pressure)),
        "is_boss": is_boss,
    }


def _floor_power_band(floor: int, tier: str) -> tuple[int, int]:
    """按固定锚点插值楼层战力带；同一楼层的结果不会随玩家战力漂移。"""
    floor = max(1, int(floor))
    band_key = "elite" if str(tier) == "精英" else "normal"
    anchors = sorted(int(value) for value in RIFT_FLOOR_POWER_BAND_ANCHORS)
    lower_floor = max((value for value in anchors if value <= floor), default=anchors[0])
    upper_floor = min((value for value in anchors if value >= floor), default=anchors[-1])
    lower_band = RIFT_FLOOR_POWER_BAND_ANCHORS[lower_floor][band_key]
    upper_band = RIFT_FLOOR_POWER_BAND_ANCHORS[upper_floor][band_key]
    if lower_floor == upper_floor:
        return int(lower_band[0]), int(lower_band[1])
    progress = (floor - lower_floor) / max(1, upper_floor - lower_floor)
    return tuple(
        int(round(float(lower_band[index]) + (float(upper_band[index]) - float(lower_band[index])) * progress))
        for index in (0, 1)
    )


def _calibrated_encounter_difficulty(
    floor: int, monster_id: str, original_difficulty: int, *, is_boss: bool,
) -> int:
    """首领取楼层定值；普通怪在固定区间内保留原有相对强弱。"""
    floor = max(1, int(floor))
    if is_boss and floor in RIFT_BOSS_DIFFICULTY_BY_FLOOR:
        return max(1, int(RIFT_BOSS_DIFFICULTY_BY_FLOOR[floor]))
    raw_profile = MONSTER_COMBAT_BALANCE.get(str(monster_id), (120, 60, 4, 1.0))
    tier = "精英" if int(raw_profile[0]) >= 150 else "普通"
    low, high = _floor_power_band(floor, tier)
    floor_data = dict(RIFT_FLOORS.get(floor, {}))
    candidate_ids = list(floor_data.get("monsters", [])) or list(floor_data.get("repeat_monsters", []))
    comparable = []
    for candidate_id in candidate_ids:
        profile = MONSTER_COMBAT_BALANCE.get(str(candidate_id), (120, 60, 4, 1.0))
        candidate_tier = "精英" if int(profile[0]) >= 150 else "普通"
        if candidate_tier == tier and candidate_id in MONSTERS:
            comparable.append(int(MONSTERS[candidate_id].get("difficulty", 1)))
    if not comparable or max(comparable) == min(comparable):
        position = 0.5
    else:
        position = (
            int(original_difficulty) - min(comparable)
        ) / max(1, max(comparable) - min(comparable))
    position = max(0.0, min(1.0, float(position)))
    return max(1, int(round(low + (high - low) * position)))


def _apply_player_hp_damage(turn: dict, amount: int) -> int:
    """临时生命优先承伤，避免装备与料理加成被保存成永久治疗。"""
    damage = max(0, int(amount))
    temporary = max(0, int(turn.get("temporary_player_hp", 0)))
    temporary_absorbed = min(temporary, damage)
    turn["temporary_player_hp"] = temporary - temporary_absorbed
    turn["player_hp"] = max(0, int(turn.get("player_hp", 0)) - damage)
    return damage


def _battle_base_hp_remaining(state: T_State) -> int:
    """返回当前战斗的 150 点基础生命值，不含临时生命值。"""
    turn = dict(state.get("turn_combat") or {})
    if not turn:
        return DAILY_RIFT_HEALTH
    return max(
        0,
        min(
            DAILY_RIFT_HEALTH,
            int(turn.get("player_hp", 0))
            - max(0, int(turn.get("temporary_player_hp", 0))),
        ),
    )


def _persistent_rift_health_after(
    user: dict, state: T_State, *, defeated: bool
) -> int:
    """保留旧生命值接口兼容，伤势系统不调用此函数。"""
    if defeated:
        return 0
    turn = dict(state.get("turn_combat") or {})
    persistent = max(
        0,
        int(turn.get("player_hp", user.get("rift_health", 150)))
        - max(0, int(turn.get("temporary_player_hp", 0))),
    )
    start = max(
        0, int(turn.get("persistent_hp_start", user.get("rift_health", 150)))
    )
    return min(max(1, int(user.get("max_rift_health", 150))), start, persistent)


def _victory_injury_gain(state: T_State) -> int:
    remaining = _battle_base_hp_remaining(state)
    return min(
        25,
        max(0, int(math.ceil(35 * (1 - remaining / DAILY_RIFT_HEALTH)))),
    )


def _rift_injury_after(user: dict, gain: int) -> int:
    current = max(0, min(100, int(user.get("rift_injury", 0))))
    return min(100, current + max(0, int(gain)))


def _rift_operational_date(now: datetime | None = None) -> str:
    """裂隙在服务器本地时间 05:00 换日。"""
    current = now or datetime.now()
    return (current - timedelta(hours=5)).date().isoformat()


def _complete_rift_tutorial_action(
    user_id: str, user: dict, state: T_State, tactic: str, target: str
) -> str:
    lesson = int(state.get("tutorial_lesson", 0) or 0)
    completed = (
        lesson == 1
        or (lesson == 2 and tactic == "观察弱点")
        or (
            lesson == 3
            and tactic in {"强袭猛攻", "破位战技", "羁绊连携", "裂晶破甲楔"}
            and bool(target)
        )
    )
    if not completed:
        return ""
    previous = max(0, int(user.get("rift_tutorial_version", 0)))
    if previous < lesson:
        try:
            commit_progression_operation(
                user_id,
                updates={"rift_tutorial_version": lesson},
                expected_attributes={"rift_tutorial_version": previous},
                reason=f"rift_tutorial_lesson:{lesson}",
            )
            user["rift_tutorial_version"] = lesson
        except ValueError:
            pass
    state.pop("tutorial_lesson", None)
    messages = {
        1: (
            "✅ 年年用爪尖点了点战况卡：“红心看我们还能挨几下，"
            "护盾看这一拍能挡多少。先看清，再出爪喵！”"
        ),
        2: (
            "✅ 年年的耳朵一下竖了起来：“看见啦！这次观察留下的提示，"
            "会直接告诉你刚才认出的动作喵。”"
        ),
        3: (
            f"✅【{target}】已经被打中。年年用爪尖圈住目标："
            "“先处理会改变招式的目标，再打本体。名字一起回复就行喵！”"
        ),
    }
    return messages[lesson]


def _apply_boss_phase_gate(monster_id: str, state: T_State, turn: dict) -> list[str]:
    """首领每次攻击最多跨过一个阶段；目标型首领要先处理一处外侧支撑。"""
    if not bool(turn.get("is_boss")):
        return []
    max_hp = max(1, int(turn.get("max_enemy_hp", 1)))
    phase = max(1, min(3, int(turn.get("boss_phase", 1))))
    thresholds = (
        int(math.ceil(max_hp * 0.62)),
        int(math.ceil(max_hp * 0.32)),
    )
    if phase >= 3:
        return []
    boundary = thresholds[phase - 1]
    if int(turn.get("enemy_hp", 0)) > boundary:
        return []
    turn["enemy_hp"] = max(boundary, int(turn.get("enemy_hp", 0)))
    required = (
        set(BOSS_PHASE_REQUIREMENTS.get(monster_id, set()))
        if phase == 1 else set()
    )
    if required and not (required & set(turn.get("broken_parts", []))):
        return [
            f"⚠️ 敌人退到 {boundary} 点血量时护住了本体；先击碎或解除一处仍在生效的外侧目标。"
        ]
    phase += 1
    turn["boss_phase"] = phase
    poise_max = max(1, int(turn.get("max_enemy_poise", 1)))
    turn["enemy_poise"] = max(
        int(turn.get("enemy_poise", 0)),
        int(round(poise_max * (0.75 if phase == 2 else 0.90))),
    )
    label = BOSS_PHASE_LABELS.get(
        monster_id, ("气息骤变", "绝境反扑")
    )[phase - 2]
    return [
        f"🔥【{label}】这一击被截在阶段边缘，敌人的架势重新绷紧；下一拍会更凶。"
    ]


def _battle_art_cost(tactic: str, turn: dict, combat_user: dict | None = None) -> int:
    """战技强度必须有代价；只有明确装备效果能改动本场第一次消耗。"""
    cost = int(BATTLE_ARTS.get(tactic, {}).get("cost", 0))
    weapon = str((combat_user or {}).get("nian_equipment", {}).get("weapon", ""))
    if tactic == "破位战技" and weapon == "禁忌解封之爪" and not turn.get("seal_needle_used"):
        return max(1, cost - 1)
    return cost


def _legacy_turn_opening_shield(armor: str, bond_power: int, difficulty: int) -> int:
    """把旧防具的原始触发条件换算为多回合战斗的开场护盾。"""
    if (
        armor == "终焉守护之誓"
        and max(1, int(bond_power)) * 5 <= max(1, int(difficulty)) * 4
    ):
        return max(1, int(bond_power)) * 2
    return 0


HIDDEN_INTENT_MONSTERS = {
    "silent_watcher", "mist_singer", "memory_devourer",
    "mirror_realm_phantom", "moonshadow_moth", "oblivion_reaper",
    "chaos_lullaby", "the_unwritten_god",
}

def _turn_bond_power(user: dict, state: T_State) -> int:
    """本场羁绊之力；附魔只消耗一次，但其力量持续到这场战斗结束。"""
    return max(
        1,
        calculate_bond_power(_combat_effective_user(user, state))
        # 旧战斗先在 calculate_bond_power 中计入一次，再显式追加一次。
        # 消耗 Buff 后用快照补回这两份，避免多轮化把原效果砍半。
        + int(state.get("turn_hellfire_bonus", 0)) * 2,
    )


def _parse_tactical_choice(choice: str, battle_art: str = "") -> tuple[str, str]:
    """同时接受“1 左翼”“强袭猛攻 尾刺”“攻击核心”等手机输入。"""
    value = str(choice or "").strip()
    compact = value.replace(" ", "")
    tactic = _canonical_rift_tactic(value)
    target_text = ""
    if not tactic:
        prefixes = {
            "1": "强袭猛攻", "强袭猛攻": "强袭猛攻", "攻击": "强袭猛攻",
            "2": "稳固协防", "稳固协防": "稳固协防", "防御": "稳固协防",
            "3": "观察弱点", "观察弱点": "观察弱点", "观察": "观察弱点",
            "8": "破位战技", "攻坚战技": "破位战技", "破位战技": "破位战技", "破部位": "破位战技",
            "9": "反击战技", "反击战技": "反击战技", "反击": "反击战技",
            "10": "净律战技", "净律战技": "净律战技", "净化": "净律战技",
            "11": "羁绊连携", "羁绊连携": "羁绊连携", "连携": "羁绊连携",
            "5": battle_art,
            "战场摄影": "战场摄影", "拍摄": "战场摄影", "摄影": "战场摄影",
        }
        for prefix, candidate in sorted(
            prefixes.items(), key=lambda item: len(item[0]), reverse=True
        ):
            if compact.startswith(prefix):
                tactic = candidate
                target_text = compact[len(prefix):]
                break
    aliases = {
        "左翅": "左翼", "右翅": "右翼", "左翼": "左翼", "右翼": "右翼",
        "尾巴": "尾刺", "蝎尾": "尾刺", "尾刺": "尾刺",
        "左爪": "左钳", "右爪": "右钳", "左钳": "左钳", "右钳": "右钳",
        "身体": "核心", "躯干": "核心", "躯壳": "核心", "核心": "核心",
        "肩甲": "肩甲", "胸甲": "胸甲", "核心甲": "核心甲",
        "翼折": "翼折", "颈折": "颈折", "心折": "心折",
        "根须": "翡翠根须", "翡翠根须": "翡翠根须", "冠层": "古树冠层", "古树冠层": "古树冠层",
        "左触": "左侧梦触", "右触": "右侧梦触", "左侧梦触": "左侧梦触", "右侧梦触": "右侧梦触",
        "左镜": "左镜像", "右镜": "右镜像", "左镜像": "左镜像", "右镜像": "右镜像", "本相": "幻影本相",
        "星弦": "星弦", "歌雾": "歌雾", "星冠": "星冠", "胸核": "幼龙胸核",
        "镰刃": "遗忘镰刃", "遗忘镰刃": "遗忘镰刃", "斗篷": "记忆斗篷",
        "龙首": "龙首", "羊首": "羊首", "蛇首": "蛇首", "心核": "共享心核",
        "时砂囊": "时砂囊", "砂囊": "时砂囊", "砂时颚": "砂时颚", "心环": "沙虫心环",
        "胶口": "吞食胶口", "嘴": "吞食胶口", "腹核": "饱胀腹核", "肚子": "饱胀腹核",
    }
    target = ""
    for alias, canonical in aliases.items():
        if alias in target_text:
            target = canonical
            break
    if not target and target_text:
        # 首领部位显示完整名称，允许按界面原样输入，
        # 不必为每一个新名字再维护一份容易漏项的别名表。
        target = target_text
    return tactic, target


def _apply_auditor_combat_route(state: T_State, turn: dict) -> str:
    """经营凭证只改变战斗入口，不改怪物生命、掉落或奖励倍率。"""
    auditor_route = str(state.get("auditor_combat_route", ""))
    if auditor_route == "家园":
        turn["shield"] = int(turn.get("shield", 0)) + 20
        return "家园房契挡在账页前：开场护盾 +20"
    if auditor_route == "农场":
        turn["enemy_poise"] = max(0, int(turn.get("enemy_poise", 60)) - 12)
        return "农场流水压住算盘：敌方开场破势 -12"
    if auditor_route == "料理":
        turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
        turn["companion_resist"] = int(turn.get("companion_resist", 0)) + 1
        return "灶台流水接住复核：连携 +1，并抵住一次控制"
    return ""


def _initialize_turn_combat(user: dict, monster: dict, state: T_State) -> None:
    """初始化短回合血量、护盾、状态、意图与可选目标。"""
    monster_id = str(state.get("monster_id", ""))
    balance = _combat_balance_profile(monster_id, state)
    omen = state.get("omen_encounter") or {}
    enemy_ratio = 1.0
    if isinstance(omen, dict) and omen.get("kind") == "rivalry":
        enemy_ratio = max(0.20, min(1.0, float(omen.get("injury", 1.0))))
    profile = TURN_PART_PROFILES.get(monster_id, {})
    page_item = str(dict(profile.get("blueprint_page", {})).get("item", ""))
    if page_item:
        page_target = next(
            (
                target_name
                for target_name, recipe in ARTISAN_FORGING_RECIPES.items()
                if str(recipe.get("page_item", "")) == page_item
            ),
            "",
        )
        state["boss_blueprint_page_known"] = bool(
            page_item in user.get("inventory", [])
            or page_target in set(user.get("artisan_discovered_clues", []))
            or page_target in set(user.get("artisan_unlocked_recipes", []))
        )
    parts = [
        {
            "key": str(part["key"]), "name": str(part["name"]),
            "hp": int(part["hp"]), "max_hp": int(part["hp"]),
            "core": bool(part.get("core", False)),
            **(
                {"resolution_progress": 0, "resolution_roles": []}
                if _target_resolution_rule(monster_id, part) else {}
            ),
        }
        for part in profile.get("parts", [])
    ]
    enemy_max_hp = int(balance["hp"])
    # 外侧部位随本体缓慢成长。旧公式在 180～230 本体生命区间会把部位
    # 突然放大到 136%～159%，难度稍增便从一击破位跳成完全打不完。
    part_scale = max(
        0.90,
        min(1.30, 0.80 + 0.30 * math.sqrt(enemy_max_hp / 180.0)),
    )
    for part in parts:
        if not part.get("core"):
            scaled_hp = max(1, int(round(int(part["hp"]) * part_scale)))
            part["max_hp"] = scaled_hp
            part["hp"] = max(1, int(round(scaled_hp * enemy_ratio)))
    initial_choices = _available_enemy_intents(monster_id, parts, {})
    initial_intent = random.choice(initial_choices)
    enemy_hp = max(1, int(round(enemy_max_hp * enemy_ratio)))
    for part in parts:
        if part.get("core"):
            part["hp"] = enemy_hp
            part["max_hp"] = enemy_max_hp
    battle_health = DAILY_RIFT_HEALTH
    health_ratio = enemy_hp / max(1, enemy_max_hp)
    opening_phase = 3 if health_ratio <= 0.32 else 2 if health_ratio <= 0.62 else 1
    state["turn_combat"] = {
        "round": 1,
        "nominal_rounds": int(balance["rounds"]),
        "grace_rounds": int(balance["grace_rounds"]),
        "max_rounds": int(balance["max_rounds"]),
        "player_hp": battle_health,
        "max_player_hp": battle_health,
        "persistent_hp_start": battle_health,
        "temporary_player_hp": 0,
        "shield": 0,
        "enemy_hp": enemy_hp,
        "max_enemy_hp": enemy_max_hp,
        "enemy_poise": int(balance["poise"]),
        "max_enemy_poise": int(balance["poise"]),
        "enemy_pressure": float(balance["pressure"]),
        # 每场只抽一次极小幅度的裂隙脉动，避免固定伤害恰好跨过整击阈值时，
        # 胜率随几点战力从接近 0 突然跳到大半；幅度不足以替代战术选择。
        "damage_cadence": random.uniform(0.94, 1.06),
        "combat_tier": str(balance["tier"]),
        "is_boss": bool(balance["is_boss"]),
        "boss_phase": opening_phase,
        "enemy_intent": initial_intent,
        "player_statuses": {},
        "enemy_statuses": {},
        "combo_points": 0,
        "skill_cooldowns": {"破位战技": 0, "反击战技": 0, "净律战技": 0},
        "supply_used": False,
        "ranch_companion_used": False,
        "greenhouse_companion_used": False,
        "hot_ration_used": False,
        "parts": parts,
        "broken_parts": [],
        "rewarded_parts": [],
        "equipment_trigger_counts": {"weapon": 0, "armor": 0, "charm": 0},
    }
    # 被首领或怪物压制的槽位不能继续提供开场被动。
    equipment = dict(_combat_effective_user(user, state).get("nian_equipment") or {})
    turn = state["turn_combat"]
    state["combat_equipment_names"] = {
        str(value) for value in equipment.values() if value
    }
    state["combat_equipment_slots"] = {
        slot: str(equipment.get(slot, ""))
        for slot in ("weapon", "armor", "charm")
    }
    turn["equipment_names"] = dict(state["combat_equipment_slots"])
    armor = str(equipment.get("armor", ""))
    charm = str(equipment.get("charm", ""))
    opening_shields = {
        "守护之心围巾": 5,
        "守护之心围巾·改": 10,
        "不屈壁垒之铠": 14,
        "星绒守护披肩": 12,
        "星辰守护之围巾": 16,
        "万法归一之袍": 18,
    }
    if armor in opening_shields:
        gained = opening_shields[armor]
        turn["shield"] = int(turn.get("shield", 0)) + gained
        _record_equipment_trigger(
            turn, "armor", effect="开场护盾", amount=gained,
            unit="护盾", reason="进入战斗",
        )
    legacy_shield = _legacy_turn_opening_shield(
        armor,
        _turn_bond_power(user, state),
        max(1, int(state.get("combat_difficulty", monster.get("difficulty", 1)))),
    )
    if legacy_shield:
        turn["shield"] = int(turn.get("shield", 0)) + legacy_shield
        turn["legacy_undying_oath_shield"] = legacy_shield
        _record_equipment_trigger(
            turn, "armor", effect="不灭誓约", amount=legacy_shield,
            unit="护盾", reason="进入战斗",
        )
    hp_bonuses = {
        "不朽龙心战铠": 15,
        "世界树的永生圣铠": 22,
        "终焉守护之誓": 28,
        "续写宿命之页": 20,
    }
    if armor in hp_bonuses:
        turn["max_player_hp"] += hp_bonuses[armor]
        turn["player_hp"] += hp_bonuses[armor]
        turn["temporary_player_hp"] += hp_bonuses[armor]
        _record_equipment_trigger(
            turn, "armor", effect="生命增幅", amount=hp_bonuses[armor],
            unit="生命上限", reason="进入战斗",
        )
    resist_bonuses = {
        "破邪猫铃": 1,
        "破邪猫铃·纯光": 2,
        "永恒盟约之证": 1,
        "无名神之泪": 1,
    }
    if charm in resist_bonuses:
        turn["companion_resist"] = int(turn.get("companion_resist", 0)) + resist_bonuses[charm]
        _record_equipment_trigger(
            turn, "charm", effect="异状抵抗", amount=resist_bonuses[charm],
            unit="次", reason="进入战斗",
        )
    if charm == "永恒盟约之证":
        turn["combo_points"] = 1
        _record_equipment_trigger(
            turn, "charm", effect="开场连携", amount=1,
            unit="连携", reason="进入战斗",
        )
    if charm == "悲悯之心":
        turn["equipment_emergency_heal"] = 15
    meal = str(state.get("battle_meal", ""))
    meal_profile = dict(state.get("battle_meal_profile") or {})
    meal_scale = max(1.0, min(1.35, float(meal_profile.get("scale", 1.0))))
    if meal and meal != "热鱼口粮":
        turn = state["turn_combat"]
        recipe_name = str(meal_profile.get("recipe_name", meal))
        if any(word in recipe_name for word in ("茶", "汤", "羹", "星海之露", "不眠者之灯")):
            turn["companion_resist"] = int(turn.get("companion_resist", 0)) + 1
            if int(meal_profile.get("stars", 0)) >= 4:
                turn["meal_wake_guard"] = True
            state["battle_meal_effect_text"] = "第一项控制会被热气冲散" + ("，昏睡时还能再叫醒你们一次" if turn.get("meal_wake_guard") else "")
        elif any(word in recipe_name for word in ("饼", "糖", "甜", "果冻", "松饼")):
            turn["combo_points"] = 1 + int(int(meal_profile.get("stars", 0)) >= 5)
            turn["meal_initiative"] = 3 + int(round(3 * (meal_scale - 1.0) / 0.35))
            state["battle_meal_effect_text"] = f"开场连携增加 {turn['combo_points']} 点，第一拍更轻快"
        elif any(word in recipe_name for word in ("辣", "冲击")):
            poise = max(8, int(round(10 * meal_scale)))
            turn["enemy_poise"] = max(0, int(turn.get("enemy_poise", 60)) - poise)
            state["battle_meal_effect_text"] = f"辛香味让敌方开场破势减少 {poise}"
        elif any(word in recipe_name for word in ("鱼", "肉", "烤", "饭", "排")):
            hp_bonus = max(12, int(round(15 * meal_scale)))
            turn["max_player_hp"] = int(turn.get("max_player_hp", 100)) + hp_bonus
            turn["player_hp"] = int(turn.get("player_hp", 100)) + hp_bonus
            turn["temporary_player_hp"] = int(turn.get("temporary_player_hp", 0)) + hp_bonus
            state["battle_meal_effect_text"] = f"本场生命上限提高 {hp_bonus}"
        else:
            shield = max(12, int(round(15 * meal_scale)))
            turn["shield"] = int(turn.get("shield", 0)) + shield
            state["battle_meal_effect_text"] = f"开场获得 {shield} 点护盾"
    if monster_id == "gluttonous_slime" and meal:
        recipe_name = str(meal_profile.get("recipe_name", meal))
        if any(word in recipe_name for word in ("饼", "糖", "甜", "果冻")):
            state["turn_combat"]["slime_sated"] = True
            state["battle_meal_effect_text"] = str(
                state.get("battle_meal_effect_text", "甜味留在了空气里")
            ) + "；贪食史莱姆闻着甜味，动作慢了半拍"
        elif any(word in recipe_name for word in ("辣", "冲击")):
            state["turn_combat"]["slime_irritated"] = True
            state["battle_meal_effect_text"] = str(
                state.get("battle_meal_effect_text", "辛香味散开")
            ) + "；它也被辣得躁起来，行动顺序提高 3"
    if monster_id == "oblivion_reaper":
        state["turn_combat"]["execution_mark"] = 3
    if monster_id == "stardust_siren":
        state["turn_combat"]["song_countdown"] = 3
    if monster_id == "sands_of_time_wyrm":
        future_choices = [value for value in initial_choices if value != initial_intent]
        state["turn_combat"]["next_enemy_intent"] = random.choice(
            future_choices or initial_choices
        )
    if monster_id == "the_auditor":
        state["auditor_route_effect_text"] = _apply_auditor_combat_route(state, turn)
    _initialize_adaptive_rule(monster_id, user, state)
    _initialize_omen_enemy_units(user, state)
    state["directed_part_rewards"] = []
    tactical = dict(state.get("tactical_state") or {})
    if tactical.get("kind") == "intent":
        tactical["intent"] = initial_intent
        state["tactical_state"] = tactical


OMEN_ENEMY_TURN_FIELDS = {
    "adaptive_rule", "adaptive_suppress_status", "boss_phase", "broken_parts",
    "combat_tier", "drowsiness", "enemy_hp", "enemy_intent", "enemy_momentum",
    "enemy_momentum_next", "enemy_poise", "enemy_pressure", "enemy_statuses",
    "erased_role", "execution_mark", "fate_written_role", "first_head_broken",
    "frenzied_heads", "genesis_rewrite_phases", "hunt_exposed_target", "is_boss",
    "max_enemy_hp", "max_enemy_poise", "mirror_marked_part", "next_enemy_intent",
    "parts", "poise_breaks", "rewarded_parts", "rust_crown_broken",
    "rust_furnace_broken", "scribe_quill_broken", "scribe_spine_broken",
    "slime_irritated", "slime_mouth_broken", "slime_sated",
    "slime_supply_recovered", "slime_supply_swallowed", "song_countdown",
    "truth_insight_phases", "unwritten_name_broken", "unwritten_page_broken",
    "watch_marks", "shadow_replay_disabled",
}

OMEN_PACK_TARGET_NAMES = {
    "gluttonous_slime": {
        "maw": "前排胶口", "belly": "裹物腹核群", "core": "史莱姆群潮",
    },
    "moonlit_moth": {
        "left_wing": "左侧鳞翼群", "right_wing": "右侧鳞翼群", "core": "月蛾群潮",
    },
    "moonshadow_moth": {
        "left_wing": "左侧影翼群", "right_wing": "右侧影翼群", "core": "魂蝶群潮",
    },
}


def _weighted_integer_split(total: int, weights: list[float]) -> list[int]:
    """把旧单血条总量无损拆给真实参战单位；总和不会变。"""
    count = len(weights)
    if not count:
        return []
    total = max(count, int(total))
    safe_weights = [max(0.001, float(value)) for value in weights]
    weight_sum = sum(safe_weights)
    remaining = total - count
    raw = [remaining * value / weight_sum for value in safe_weights]
    result = [1 + int(math.floor(value)) for value in raw]
    missing = total - sum(result)
    order = sorted(
        range(count), key=lambda index: raw[index] - math.floor(raw[index]), reverse=True,
    )
    for index in order[:missing]:
        result[index] += 1
    return result


def _omen_tactical_seed(monster_id: str) -> dict:
    if monster_id == "glitched_mimic":
        return {"kind": "mimic", "lid": "咬合"}
    if monster_id == "origami_dragon":
        return {"kind": "origami", "folds": ["翼折", "颈折", "心折"]}
    if monster_id == "chrono_wasp":
        return {"kind": "chrono", "queue": []}
    if monster_id == "grief_harvester":
        return {"kind": "grief", "tide": 2}
    if monster_id == "obsidian_golem":
        return {"kind": "golem", "armor": ["肩甲", "胸甲", "核心甲"]}
    if monster_id == "starforged_guardian":
        return {"kind": "star", "corruption": 2, "stars": 3}
    if monster_id == "voracious_archive":
        return {"kind": "archive", "pages": 2, "recorded": []}
    if monster_id == "paradox_engine":
        return {"kind": "paradox", "rule": random.choice(("assault", "guard", "conceal")), "stance": 2}
    if monster_id == "echoing_nightmare":
        return {"kind": "echo", "echo": ""}
    if monster_id == "crystalline_cactoid":
        return {"kind": "cactoid", "spines": 2}
    return {"kind": "intent", "intent": random.choice(tuple(GENERIC_ENEMY_INTENTS))}


def _omen_enemy_seed(
    monster_id: str, hp: int, poise: int, pressure: float,
    user: dict, state: T_State,
) -> dict:
    profile = dict(TURN_PART_PROFILES.get(monster_id, {}))
    raw_balance = _combat_balance_profile(monster_id, state)
    hp_ratio = max(0.05, float(hp) / max(1, int(raw_balance["hp"])))
    parts = []
    for configured in profile.get("parts", []):
        part_hp = max(1, int(round(int(configured["hp"]) * hp_ratio)))
        part = {
            "key": str(configured["key"]), "name": str(configured["name"]),
            "hp": hp if configured.get("core") else part_hp,
            "max_hp": hp if configured.get("core") else part_hp,
            "core": bool(configured.get("core", False)),
        }
        if _target_resolution_rule(monster_id, configured):
            part.update({"resolution_progress": 0, "resolution_roles": []})
        parts.append(part)
    choices = _available_enemy_intents(monster_id, parts, {})
    enemy = {
        "enemy_hp": hp, "max_enemy_hp": hp,
        "enemy_poise": poise, "max_enemy_poise": poise,
        "enemy_pressure": max(0.01, float(pressure)),
        "enemy_intent": random.choice(choices), "enemy_statuses": {},
        "parts": parts, "broken_parts": [], "rewarded_parts": [],
        "is_boss": False, "boss_phase": 1,
        "combat_tier": str(raw_balance["tier"]),
    }
    if monster_id == "oblivion_reaper":
        enemy["execution_mark"] = 3
    if monster_id == "stardust_siren":
        enemy["song_countdown"] = 3
    if monster_id == "sands_of_time_wyrm":
        future = [value for value in choices if value != enemy["enemy_intent"]]
        enemy["next_enemy_intent"] = random.choice(future or choices)

    saved_turn = state.get("turn_combat")
    saved_counter = state.get("target_counter_text")
    had_counter = "target_counter_text" in state
    state["turn_combat"] = enemy
    _initialize_adaptive_rule(monster_id, user, state)
    enemy = dict(state["turn_combat"])
    state["turn_combat"] = saved_turn
    if had_counter:
        state["target_counter_text"] = saved_counter
    else:
        state.pop("target_counter_text", None)
    return enemy


def _capture_omen_enemy_state(turn: dict) -> dict:
    return {
        key: copy.deepcopy(turn[key])
        for key in OMEN_ENEMY_TURN_FIELDS if key in turn
    }


def _initialize_omen_enemy_units(user: dict, state: T_State) -> None:
    omen = state.get("omen_encounter")
    if not isinstance(omen, dict) or omen.get("kind") not in {"pack", "alliance"}:
        state.pop("omen_enemy_units", None)
        state.pop("omen_active_enemy", None)
        state.pop("active_omen_monster_id", None)
        return
    turn = dict(state.get("turn_combat") or {})
    primary_id = str(state.get("monster_id", ""))
    if omen.get("kind") == "pack":
        count = max(2, int(omen.get("count", 2)))
        pack_target_names = dict(OMEN_PACK_TARGET_NAMES.get(primary_id, {}))
        if pack_target_names:
            for part in turn.get("parts", []):
                part["name"] = str(
                    pack_target_names.get(str(part.get("key", "")), part.get("name", ""))
                )
            state["turn_combat"] = turn
        state["omen_pack_state"] = {
            "total": count, "alive": count,
            "base_pressure": max(0.50, float(turn.get("enemy_pressure", 1.0))),
            "behavior": str(omen.get("pack_behavior", "scatter")),
            "cohesion": max(1, int(omen.get("pack_cohesion", 3)))
            - int(bool(omen.get("pack_buff_suppressed"))),
            "max_cohesion": max(1, int(omen.get("pack_cohesion", 3))),
            "role_history": [],
        }
        state.pop("omen_enemy_units", None)
        state.pop("omen_active_enemy", None)
        state["active_omen_monster_id"] = primary_id
        return
    state.pop("omen_pack_state", None)
    configured = [str(value) for value in omen.get("member_ids", []) if str(value) in MONSTERS]
    monster_ids = [primary_id] + [value for value in configured if value != primary_id]
    if len(monster_ids) < 2:
        return
    weights = [max(1.0, float(MONSTERS[value].get("difficulty", 1))) for value in monster_ids]
    turn["max_rounds"] = int(turn.get("max_rounds", 4)) + 1
    turn["grace_rounds"] = int(turn.get("grace_rounds", 1)) + 1
    hp_values = _weighted_integer_split(int(turn.get("max_enemy_hp", 1)), weights)
    poise_values = _weighted_integer_split(int(turn.get("max_enemy_poise", 1)), weights)
    weight_sum = sum(weights)
    base_pressure = max(0.50, float(turn.get("enemy_pressure", 1.0)))
    units = []
    for index, unit_id in enumerate(monster_ids):
        pressure = base_pressure * weights[index] / weight_sum
        if index == 0:
            # 主目标已经走完普通怪物的完整初始化；这里只按联盟占比拆分
            # 生命、破势与反扑压力，不重新抽意图、机制或开场状态。
            primary_enemy = _capture_omen_enemy_state(turn)
            primary_enemy["enemy_hp"] = hp_values[index]
            primary_enemy["max_enemy_hp"] = hp_values[index]
            primary_enemy["enemy_poise"] = min(
                poise_values[index], int(primary_enemy.get("enemy_poise", poise_values[index]))
            )
            primary_enemy["max_enemy_poise"] = poise_values[index]
            primary_enemy["enemy_pressure"] = pressure
            for part in primary_enemy.get("parts", []):
                if part.get("core"):
                    part["hp"] = hp_values[index]
                    part["max_hp"] = hp_values[index]
            enemy = primary_enemy
            tactical = copy.deepcopy(state.get("tactical_state") or _omen_tactical_seed(unit_id))
        else:
            enemy = _omen_enemy_seed(
                unit_id, hp_values[index], poise_values[index], pressure, user, state,
            )
            tactical = _omen_tactical_seed(unit_id)
        units.append({
            "slot": index + 1, "monster_id": unit_id,
            "name": str(MONSTERS.get(unit_id, {}).get("name", unit_id)),
            "threat_share": weights[index] / weight_sum,
            "enemy_state": enemy, "tactical_state": tactical,
        })
    state["turn_combat"] = turn
    state["omen_enemy_units"] = units
    state["omen_active_enemy"] = 0
    _activate_omen_enemy(state, 0, save_current=False)


def _save_active_omen_enemy(state: T_State) -> None:
    units = state.get("omen_enemy_units")
    if not isinstance(units, list) or not units:
        return
    index = max(0, min(len(units) - 1, int(state.get("omen_active_enemy", 0))))
    turn = dict(state.get("turn_combat") or {})
    units[index]["enemy_state"] = _capture_omen_enemy_state(turn)
    units[index]["tactical_state"] = copy.deepcopy(state.get("tactical_state") or {})
    state["omen_enemy_units"] = units


def _activate_omen_enemy(state: T_State, index: int, *, save_current: bool = True) -> bool:
    units = state.get("omen_enemy_units")
    if not isinstance(units, list) or not units or not 0 <= int(index) < len(units):
        return False
    if save_current:
        _save_active_omen_enemy(state)
    unit = units[int(index)]
    if int(dict(unit.get("enemy_state") or {}).get("enemy_hp", 0)) <= 0:
        return False
    turn = dict(state.get("turn_combat") or {})
    for key in OMEN_ENEMY_TURN_FIELDS:
        turn.pop(key, None)
    turn.update(copy.deepcopy(dict(unit.get("enemy_state") or {})))
    state["turn_combat"] = turn
    state["tactical_state"] = copy.deepcopy(dict(unit.get("tactical_state") or {}))
    state["omen_active_enemy"] = int(index)
    state["active_omen_monster_id"] = str(unit.get("monster_id", ""))
    return True


def _bestiary_monsters_for_combat_victory(state: T_State) -> list[str]:
    """群怪按一个物种计数，联盟按实际击败的成员分别计数。"""
    primary_id = str(state.get("monster_id", ""))
    omen = state.get("omen_encounter")
    if isinstance(omen, dict) and omen.get("kind") == "alliance":
        candidates = [
            str(monster_id)
            for monster_id in omen.get("member_ids", [])
        ]
        if primary_id:
            candidates.insert(0, primary_id)
    else:
        candidates = [primary_id]
    return [
        monster_id
        for monster_id in dict.fromkeys(candidates)
        if monster_id in RIFT_BESTIARY_REWARDS
    ]


def _active_combat_monster_id(state: T_State) -> str:
    return str(state.get("active_omen_monster_id") or state.get("monster_id", ""))


def _extract_omen_enemy_choice(choice: str, state: T_State) -> tuple[str, int | None, str]:
    units = state.get("omen_enemy_units")
    if not isinstance(units, list) or not units:
        return choice, None, ""
    match = re.search(r"(?:敌|敵|#)\s*(\d+)", str(choice))
    if not match:
        return choice, int(state.get("omen_active_enemy", 0)), ""
    index = int(match.group(1)) - 1
    if not 0 <= index < len(units):
        return choice, None, f"这里只看得到敌1到敌{len(units)}。"
    if int(dict(units[index].get("enemy_state") or {}).get("enemy_hp", 0)) <= 0:
        return choice, None, f"敌{index + 1}已经倒下了，换一个还在动的。"
    cleaned = (str(choice)[:match.start()] + str(choice)[match.end():]).strip(" ：:，,")
    return cleaned, index, ""


def _roll_next_enemy_intent(state: T_State) -> str:
    turn = dict(state.get("turn_combat") or {})
    previous = str(turn.get("enemy_intent", ""))
    monster_id = str(state.get("active_omen_monster_id") or state.get("monster_id", ""))
    available = _available_enemy_intents(
        monster_id, list(turn.get("parts", [])), turn
    )
    if monster_id == "sands_of_time_wyrm" and turn.get("next_enemy_intent"):
        next_intent = str(turn["next_enemy_intent"])
        future_choices = [key for key in available if key != next_intent]
        turn["next_enemy_intent"] = random.choice(future_choices or available)
    else:
        choices = [key for key in available if key != previous]
        next_intent = random.choice(choices or available)
    turn["enemy_intent"] = next_intent
    state.pop("intent_blocked_tactic", None)
    state["turn_combat"] = turn
    tactical = dict(state.get("tactical_state") or {})
    if tactical.get("kind") == "intent":
        tactical["intent"] = next_intent
        state["tactical_state"] = tactical
    return next_intent


def _active_turn_parts(state: T_State) -> list[dict]:
    return [
        part for part in (state.get("turn_combat") or {}).get("parts", [])
        if int(part.get("hp", 0)) > 0
    ]


def _turn_requires_target(state: T_State) -> bool:
    return len(_active_turn_parts(state)) > 1


def _find_turn_part(state: T_State, target: str) -> dict | None:
    parts = _active_turn_parts(state)
    if not parts:
        return None
    if not target:
        return parts[0] if len(parts) == 1 else None
    for part in parts:
        name = str(part.get("name", ""))
        if target == name or (target == "核心" and part.get("core")):
            return part
    return None


def _turn_status_text(state: T_State) -> str:
    statuses = dict((state.get("turn_combat") or {}).get("player_statuses", {}))
    if not statuses:
        return "无"
    labels = []
    for name, data in statuses.items():
        turns = max(0, int(dict(data).get("turns", 0)))
        labels.append(f"{name}({turns}回合)")
    return "、".join(labels) or "无"


EQUIPMENT_TRIGGER_LABELS = (
    "守护之心", "幽影先步", "恒心守望", "灵猫换步", "虚空漫步",
    "不屈壁垒", "瞬影奇袭", "星绒回暖", "星辰围巾", "不朽龙心",
    "神罚换势", "创世纪", "万法归一", "永恒盟约", "真理照见",
    "生命法则",
    "星辰壁垒", "神谕", "背誓君王战铠", "不眠者", "两仪裁定",
    "凝望终点", "梦境棱镜", "无名神之泪", "深渊筹码", "绯红警戒",
    "奇美拉的视线", "万象镜界", "破晓之痕", "烬星裁决", "誓约胜利",
    "终焉吞噬", "归途", "休止", "逆流", "余音", "梦碎的摇篮曲",
    "续写宿命之页", "悲悯之心",
)


def _record_equipment_trigger(
    turn: dict, slot: str, *, effect: str = "条件效果", amount: int = 0,
    unit: str = "", reason: str = "符合触发动作", equipment_name: str = "",
) -> None:
    """把真实结算的装备效果写进同一账本。"""
    if slot not in {"weapon", "armor", "charm"}:
        return
    counts = dict(turn.get("equipment_trigger_counts") or {})
    counts[slot] = max(0, int(counts.get(slot, 0))) + 1
    turn["equipment_trigger_counts"] = counts
    name = str(
        equipment_name
        or dict(turn.get("equipment_names") or {}).get(slot, "")
        or {"weapon": "武器", "armor": "防具", "charm": "饰品"}[slot]
    )
    if effect == "条件效果":
        trait_kind = str(
            dict(EQUIPMENT_TACTICAL_TRAITS.get(name, {})).get("kind", "")
        )
        effect = {
            "first_correct_guard_shield": "首次协防护盾",
            "first_player_first_poise": "先手破势",
            "empty_guard_shield": "空盾协防",
            "agile_rotation_shield": "换步护盾",
            "late_observation_guard": "后手减伤",
            "full_block_combo": "完整格挡连携",
            "first_strike_assault": "首次先手猛攻",
            "shield_warmth": "护盾回暖",
            "danger_guard_shield": "危险线护盾",
            "danger_guard_heal": "危险线恢复",
            "alternating_assault_poise": "换势破甲",
            "phase_rewrite": "阶段重写",
            "three_tactic_mastery": "三式归一",
            "danger_combo_guard": "连携守护",
            "phase_insight": "阶段照见",
            "phase_correct_guard": "阶段守护",
        }.get(trait_kind, "条件效果")
    ledger = list(turn.get("equipment_trigger_ledger") or [])
    ledger.append({
        "slot": slot, "equipment_name": name, "effect": str(effect),
        "amount": int(amount), "unit": str(unit), "reason": str(reason),
    })
    turn["equipment_trigger_ledger"] = ledger


def _record_named_equipment_trigger(
    turn: dict, equipment_name: str, effect: str, amount: int = 0,
    unit: str = "", reason: str = "符合触发动作",
) -> None:
    slot = next(
        (
            key for key, value in dict(turn.get("equipment_names") or {}).items()
            if str(value) == str(equipment_name)
        ),
        "",
    )
    if slot:
        _record_equipment_trigger(
            turn, slot, effect=effect, amount=amount, unit=unit,
            reason=reason, equipment_name=equipment_name,
        )


def _is_equipment_trigger_message(message: str) -> bool:
    text = str(message)
    return any(f"【{label}】" in text for label in EQUIPMENT_TRIGGER_LABELS)


def _equipment_trigger_hint(equipment_name: str) -> str:
    trait = dict(EQUIPMENT_TACTICAL_TRAITS.get(str(equipment_name)) or {})
    return {
        "first_correct_guard_shield": "第一次正确协防",
        "first_player_first_poise": "第一次抢到先手",
        "empty_guard_shield": "身上没有护盾时协防",
        "agile_rotation_shield": "连续换用不同基础战术",
        "late_observation_guard": "后手观察",
        "full_block_combo": "协防把整次伤害挡完",
        "first_strike_assault": "先手猛攻",
        "shield_warmth": "护盾一次挡住足够伤害",
        "danger_guard_shield": "低生命时协防",
        "danger_guard_heal": "低生命时正确协防",
        "alternating_assault_poise": "换招后再猛攻",
        "phase_rewrite": "每个阶段第一次正确应对",
        "three_tactic_mastery": "三种基础战术各用一次",
        "danger_combo_guard": "低生命时交出连携",
        "phase_insight": "每个阶段第一次观察成功",
        "phase_correct_guard": "每个阶段第一次正确应对",
    }.get(str(trait.get("kind", "")), "符合装备上写着的触发动作")


def _equipment_trigger_summary(state: T_State) -> str:
    """战后逐件汇总同一账本里确实结算过的装备效果。"""
    if state.get("quick_resolution"):
        return ""
    turn = dict(state.get("turn_combat") or {})
    if not turn:
        return ""
    slots = dict(state.get("combat_equipment_slots") or {})
    ledger = [dict(value) for value in turn.get("equipment_trigger_ledger", [])]
    lines = [
        "📊 年年趴在小本本上数了半天，尾巴尖满意地晃了晃：",
        "",
    ]
    if not ledger:
        equipped = [name for name in slots.values() if name]
        if equipped:
            lines.append(
                "• 这场没有装备效果真正亮起\n\n"
                "年年用爪尖挨个敲了敲装备：“没坏，只是这次没碰上它们要等的机会喵。”"
            )
        else:
            lines.append(
                "年年把三处空位指给你看，又把小本本塞回你怀里："
                "“一件都没带，当然不会亮啦。出发前记得检查装备喵！”"
            )
        return "\n".join(lines)
    grouped: dict[tuple[str, str, str], dict] = {}
    for entry in ledger:
        key = (
            str(entry.get("equipment_name", "装备")),
            str(entry.get("effect", "条件效果")),
            str(entry.get("unit", "")),
        )
        aggregate = grouped.setdefault(key, {"count": 0, "amount": 0})
        aggregate["count"] += 1
        aggregate["amount"] += int(entry.get("amount", 0))
    for (equipment_name, effect, unit), aggregate in grouped.items():
        amount_text = (
            f"｜合计 {aggregate['amount']} {unit}" if aggregate["amount"] else ""
        )
        lines.append(
            f"• 【{equipment_name}】{effect}：{aggregate['count']} 次{amount_text}"
        )
    lines.extend(["", "“哼，本小姐可一笔都没漏掉喵！”"])
    return "\n".join(lines)


def _fold_turn_messages(messages: list[str], *, target_lines: int = 5) -> str:
    """关键事件全部保留；信息拥挤时，只折叠不影响下一步判断的触发说明。"""
    cleaned = [str(message).strip() for message in messages if str(message).strip()]
    if len(cleaned) <= target_lines:
        return "\n".join(cleaned)

    critical_markers = (
        "【处理·", "破势", "处决", "打断", "先一步结束战斗",
        "敌人的先手", "行动被删去", "补给被裹住", "注视重合",
        "坠入副歌", "缚星终章", "恢复", "血量", "止住流血",
        "流血", "侵蚀", "困倦", "束缚", "封印", "迟缓", "失衡",
        "灼伤", "灼烧", "首次", "获得", "敌人受到", "吞食回收",
        "反击降低",
    )
    secondary_prefixes = (
        "⏱️【行动顺序】", "🐾【连携", "🧵【", "🎲【", "🗡️【",
        "⚡【绯红警戒", "🐲【", "🪞【", "🔷【", "👑【", "🧭【",
        "☯️【", "💧【", "🎵【余音", "🧩【", "🌅【", "🔨【",
    )

    critical_indexes = {
        index for index, message in enumerate(cleaned)
        if message.startswith(("💢", "🎯", "💥", "🏁"))
        or any(
            f"【{label}】" in message
            for label in (
                "守护之心", "幽影先步", "恒心守望", "灵猫换步", "虚空漫步",
                "不屈壁垒", "瞬影奇袭", "星绒回暖", "星辰围巾", "不朽龙心",
                "神罚换势", "创世纪", "万法归一", "永恒盟约", "真理照见",
                "生命法则",
            )
        )
        or any(marker in message for marker in critical_markers)
    }
    secondary_indexes = {
        index for index, message in enumerate(cleaned)
        if index not in critical_indexes and message.startswith(secondary_prefixes)
    }
    ordinary_indexes = [
        index for index in range(len(cleaned))
        if index not in critical_indexes and index not in secondary_indexes
    ]

    reserve_for_fold = 1 if secondary_indexes or len(ordinary_indexes) > max(0, target_lines - len(critical_indexes)) else 0
    ordinary_room = max(0, target_lines - len(critical_indexes) - reserve_for_fold)
    selected_indexes = set(critical_indexes)
    selected_indexes.update(ordinary_indexes[:ordinary_room])
    omitted = [
        index for index in range(len(cleaned)) if index not in selected_indexes
    ]
    rendered = [
        message for index, message in enumerate(cleaned) if index in selected_indexes
    ]
    if omitted:
        trigger_names = []
        for index in omitted:
            message = cleaned[index]
            if "【" not in message or "】" not in message:
                continue
            trigger_name = message.split("【", 1)[1].split("】", 1)[0]
            if trigger_name and trigger_name not in trigger_names:
                trigger_names.append(trigger_name)
        if trigger_names:
            rendered.append("✨【其余联动】" + "／".join(trigger_names))
    return "\n".join(rendered)


def _fold_turn_result_sections(
    sections: list[str], *, target_lines: int = 5,
) -> list[str]:
    """把一回合结果压成手机短卡；关键事件超过预算时允许自然溢出。"""
    flattened = []
    for section in sections:
        for line in str(section).splitlines():
            cleaned = line.strip()
            if not cleaned or cleaned.startswith((
                "✨【其余联动】",
            )):
                continue
            flattened.append(cleaned)
    if not flattened:
        return []
    header = flattened.pop(0) if flattened[0].startswith("📊【第 ") else ""
    folded = _fold_turn_messages(
        flattened,
        target_lines=max(1, int(target_lines) - (1 if header else 0)),
    )
    return [text for text in (header, folded) if text]


def _combat_telemetry_summary(state: T_State, outcome: str) -> dict:
    data = dict(state.get("combat_telemetry") or {})
    turn = dict(state.get("turn_combat") or {})
    actions = Counter(str(value) for value in data.get("actions", []) if str(value))
    persistent_after = max(
        0,
        int(turn.get("player_hp", 0))
        - max(0, int(turn.get("temporary_player_hp", 0))),
    )
    persistent_start = max(0, int(turn.get("persistent_hp_start", persistent_after)))
    if str(outcome) == "loss":
        persistent_after = 0
    return {
        "monster_id": str(state.get("monster_id", "")),
        "outcome": str(outcome),
        "rounds": max(0, int(data.get("rounds", turn.get("round", 0)))),
        "actions": dict(actions),
        "correct_actions": max(0, int(data.get("correct_actions", 0))),
        "wrong_actions": max(0, int(data.get("wrong_actions", 0))),
        "wrong_assaults": max(0, int(data.get("wrong_assaults", 0))),
        "observation_attempts": max(0, int(data.get("observation_attempts", 0))),
        "observation_failures": max(0, int(data.get("observation_failures", 0))),
        "turn_skips": max(0, int(data.get("turn_skips", 0))),
        "parts_broken": len(set(turn.get("broken_parts", []))),
        "player_first_rounds": max(0, int(data.get("player_first_rounds", 0))),
        "enemy_first_rounds": max(0, int(data.get("enemy_first_rounds", 0))),
        "rift_health_spent": max(0, persistent_start - persistent_after),
        "round_limit_losses": int(bool(state.get("round_limit_loss"))),
        "combat_tier": str(turn.get("combat_tier", "")),
        "combat_risk_multiplier": float(
            state.get("combat_risk_multiplier", 1.0)
        ),
        "battle_art": str(state.get("battle_art", "")),
        "battle_art_component": str(state.get("battle_art_component", "")),
    }


def _commit_battle_research(user_id: str, state: T_State, outcome: str) -> str:
    """战斗结算成功后再落手记；证据只给线索，不直接改伤害。"""
    primary_id = str(state.get("monster_id", ""))
    if not primary_id:
        return ""
    turn = dict(state.get("turn_combat") or {})
    mechanic_clue = str(state.get("last_mechanic_clue", ""))
    manual_battle = not bool(state.get("quick_resolution"))
    latest = get_or_create_user(str(user_id))
    evidence_map = dict(latest.get("rift_monster_evidence") or {})
    notes = dict(latest.get("rift_field_notes") or {})
    contexts = {
        primary_id: {
            "turn": turn,
            "tactical": dict(state.get("tactical_state") or {}),
        }
    }
    units = state.get("omen_enemy_units")
    if isinstance(units, list):
        for unit in units:
            monster_id = str(unit.get("monster_id", ""))
            if not monster_id:
                continue
            contexts[monster_id] = {
                "turn": dict(unit.get("enemy_state") or {}),
                "tactical": dict(unit.get("tactical_state") or {}),
            }
    experienced_by_monster = dict(state.get("experienced_mechanics_by_monster") or {})
    observed_monsters = {
        str(value) for value in state.get("observed_monsters", []) if str(value)
    }
    primary_before = max(0, int(evidence_map.get(primary_id, 0) or 0))
    primary_after = primary_before
    for monster_id, context in contexts.items():
        enemy_turn = dict(context.get("turn") or {})
        local_experience = {
            str(value)
            for value in experienced_by_monster.get(monster_id, [])
            if str(value)
        }
        if monster_id == primary_id and not local_experience:
            local_experience = {
                str(value)
                for value in state.get("experienced_mechanics", [])
                if str(value)
            }
        evidence_gain = 0
        if monster_id == primary_id:
            evidence_gain += max(0, int(state.get("photo_evidence_pending", 0)))
        observed_this_monster = bool(monster_id in observed_monsters or (
            monster_id == primary_id and state.get("insight_from_observation")
        ))
        if observed_this_monster:
            evidence_gain += 1
        if enemy_turn.get("broken_parts"):
            evidence_gain += 1
        if outcome == "loss" and (
            (monster_id == primary_id and mechanic_clue) or local_experience
        ):
            evidence_gain += 1
        if outcome == "win" and manual_battle:
            evidence_gain += 1

        before = max(0, int(evidence_map.get(monster_id, 0) or 0))
        after = min(5, before + evidence_gain)
        evidence_map[monster_id] = after
        note = dict(notes.get(monster_id) or {})
        note["evidence"] = after
        note["observed"] = int(note.get("observed", 0)) + int(observed_this_monster)
        if monster_id == primary_id:
            note["photographed"] = int(note.get("photographed", 0)) + int(
                state.get("photo_evidence_pending", 0)
            )
        note["parts"] = sorted(
            set(note.get("parts", [])) | set(enemy_turn.get("broken_parts", []))
        )
        note["mechanics"] = sorted(set(note.get("mechanics", [])) | local_experience)
        tactical_kind = str(dict(context.get("tactical") or {}).get("kind", ""))
        if tactical_kind and tactical_kind != "intent":
            note["mechanics"] = sorted(
                set(note["mechanics"]) | {f"tactical:{tactical_kind}"}
            )
        note["wins"] = int(note.get("wins", 0)) + int(outcome == "win" and manual_battle)
        note["losses"] = int(note.get("losses", 0)) + int(outcome == "loss" and manual_battle)
        notes[monster_id] = note
        if monster_id == primary_id:
            primary_after = after
    try:
        commit_progression_operation(
            str(user_id),
            updates={
                "rift_monster_evidence": evidence_map,
                "rift_field_notes": notes,
            },
            reason="rift_battle_research",
        )
    except ValueError as error:
        print(f"[裂隙手记] 证据落页失败，不影响战斗结算: {error}")
        return ""
    if outcome == "loss" and mechanic_clue:
        return (
            "📓 年年把刚才那一招画进手记。\n"
            f"🔎 {mechanic_clue}\n"
            "“下次再见它，本小姐会提前提醒你喵。”"
        )
    if primary_after <= primary_before:
        return ""
    return (
        "📓 年年把刚才的动作圈了起来，吹干墨迹后才合上手记："
        "“这一招记下啦。下次可不许又在同一个地方挨打喵。”"
    )


def _turn_battle_overview(state: T_State, *, deep_scan: bool = False) -> str:
    turn = dict(state.get("turn_combat") or {})
    if not turn:
        return ""
    player_hp = max(0, int(turn.get("player_hp", 0)))
    player_max = max(1, int(turn.get("max_player_hp", 100)))
    enemy_hp = max(0, int(turn.get("enemy_hp", 0)))
    enemy_max = max(1, int(turn.get("max_enemy_hp", 100)))
    shield = max(0, int(turn.get("shield", 0)))
    combo = max(0, int(turn.get("combo_points", 0)))
    player_line = f"❤️ 你们 {player_hp}/{player_max}"
    if shield:
        player_line += f"｜🛡️ {shield}"
    if combo:
        player_line += f"｜✨ 连携 {combo}/3"
    exposure = max(0, int(turn.get("exposure", 0)))
    if exposure:
        player_line += f"｜⚠️ 破绽 {exposure}/3"
    active_slot = int(state.get("omen_active_enemy", 0)) + 1
    if state.get("omen_enemy_units"):
        enemy_line = f"💢 当前锁定·敌{active_slot} {enemy_hp}/{enemy_max}"
    elif state.get("omen_pack_state"):
        intent_name = (
            str(_intent_data(str(turn.get("enemy_intent", "assault"))).get("name", "扑击"))
            if deep_scan else "正在起手"
        )
        enemy_line = f"💢 群潮总生命 {enemy_hp}/{enemy_max}｜共同动作·{intent_name}"
    else:
        enemy_line = f"💢 敌人 {enemy_hp}/{enemy_max}"
    if turn.get("is_boss"):
        enemy_line += f"｜🔥 第{max(1, int(turn.get('boss_phase', 1)))}阶段"
    if deep_scan:
        enemy_line += (
            f"｜⚡ 破势 {max(0, int(turn.get('enemy_poise', 0)))}/"
            f"{max(1, int(turn.get('max_enemy_poise', 60)))}"
        )
    lines = [
        f"📊【第 {int(turn.get('round', 1))}/{int(turn.get('max_rounds', 4))} 回合】",
        f"{player_line}｜{enemy_line}",
    ]
    omen_overview_builder = globals().get("_omen_enemy_overview")
    omen_units_text = omen_overview_builder(state) if callable(omen_overview_builder) else ""
    if omen_units_text:
        lines.append(omen_units_text)
    status_text = _turn_status_text(state)
    if status_text != "无":
        lines.append(f"⚠️ {status_text}")
    cooldowns = {
        name: int(value) for name, value in dict(turn.get("skill_cooldowns", {})).items()
        if int(value) > 0
    }
    if cooldowns:
        lines.append("⏳ " + "｜".join(f"{_battle_art_display_name(name)}还需{value}回合" for name, value in cooldowns.items()))
    parts = _active_turn_parts(state)
    if parts:
        monster_id = str(state.get("active_omen_monster_id") or state.get("monster_id", ""))
        target_text = "｜".join(
            _target_status_text(monster_id, part, deep_scan=deep_scan)
            for part in parts
        )
        lines.append(f"🎯 可选目标：{target_text}")
    return "\n".join(lines)


def _omen_enemy_overview(state: T_State) -> str:
    pack = state.get("omen_pack_state")
    if isinstance(pack, dict):
        alive = max(0, int(pack.get("alive", 0)))
        total = max(1, int(pack.get("total", 1)))
        cohesion = max(0, int(pack.get("cohesion", 0)))
        cohesion_max = max(1, int(pack.get("max_cohesion", 1)))
        behavior_hint = {
            "echo": "换个动作，别让它们接着同一道影子扑",
            "relay": "先看清最早闪动的那只，换位就会断",
            "wall": "正面撕开黏墙，守住时也能让它们撞成一团",
            "mesh": "破位招式能卡住彼此咬合的齿轮",
            "chorus": "找出原声，叠唱就接不下去",
            "ring": "撕开环口，或顶住它们一齐收紧的冲势",
            "scent": "先稳住呼吸，香气拧成的绳就会松",
            "rewrite": "别重复刚才的动作，它们来不及一起改写",
            "powder": "看清风向，鳞粉叠成的假月就会散",
            "sync": "连续换拍，别让翅膀重新对齐",
            "shadow": "别追影子；看准共用的那一拍",
        }.get(str(pack.get("behavior", "")), "打散队形，再压住最密的一团")
        return (
            f"👥 群潮：{alive}/{total}｜队形 {cohesion}/{cohesion_max}\n"
            "年年踩上断墙，尾巴朝最密的一团狠狠一扫："
            f"“{behavior_hint}喵！”"
        )
    units = state.get("omen_enemy_units")
    if not isinstance(units, list) or not units:
        return ""
    _save_active_omen_enemy(state)
    active = int(state.get("omen_active_enemy", 0))
    living = [
        unit for unit in units
        if int(dict(unit.get("enemy_state") or {}).get("enemy_hp", 0)) > 0
    ]
    lines = [f"👥 联手：{len(living)}/{len(units)} 只仍在行动"]
    entries = []
    for index, unit in enumerate(units):
        enemy = dict(unit.get("enemy_state") or {})
        hp = max(0, int(enemy.get("enemy_hp", 0)))
        if hp <= 0:
            entry = f"敌{index + 1}·已倒下"
        else:
            intent_name = str(_intent_data(str(enemy.get("enemy_intent", "assault"))).get("name", "正在行动"))
            lock = "▶" if index == active else ""
            name = f"{unit.get('name', '')}·"
            mechanic = _omen_enemy_mechanic_brief(str(unit.get("monster_id", "")), enemy)
            suffix = f"｜{mechanic}" if mechanic else ""
            entry = (
                f"{lock}敌{index + 1}·{name}{hp}/{max(1, int(enemy.get('max_enemy_hp', 1)))}"
                f"·{intent_name}{suffix}"
            )
        entries.append(entry)
    group_size = 1
    for offset in range(0, len(entries), group_size):
        lines.append("｜".join(entries[offset:offset + group_size]))
    if len(living) > 1:
        lines.append("🎯 本回合想打另一只，直接回复【1 敌2】")
    return "\n".join(lines)


def _omen_enemy_mechanic_brief(monster_id: str, enemy: dict) -> str:
    """联盟卡只露出会影响本回合选择的短状态，不展开成第二份说明书。"""
    if monster_id == "stardust_siren":
        return f"长歌 {max(0, int(enemy.get('song_countdown', 3)))}"
    adaptive = dict(enemy.get("adaptive_rule") or {})
    kind = str(adaptive.get("kind", ""))
    if kind == "muted_shadow" and adaptive.get("blocked"):
        return f"封住·{adaptive['blocked']}"
    if kind == "gaze_habit":
        return f"盯住·{adaptive.get('watched', '未知')} {max(0, int(adaptive.get('gaze', 0)))}/2"
    if kind == "mist_hunt":
        marked = max(0, int(adaptive.get("marked", 0)))
        return f"锁定声源 {marked}拍" if marked else f"雾层 {max(0, int(adaptive.get('obscurity', 0)))}"
    if kind == "tempting_refrain":
        return f"引唱·{adaptive.get('wanted', '未知')} {max(0, int(adaptive.get('chorus', 0)))}/3"
    if kind == "constellation":
        return f"暗星·{adaptive.get('eclipsed', '未知')}"
    return ""


def _fast_resolution_available(user: dict, monster: dict, state: T_State) -> bool:
    """速战资格来自亲历手记、胜场、层差和构筑，不直接削弱怪物。"""
    monster_id = str(state.get("monster_id", ""))
    floor = int(state.get("floor", 0))
    current_floor = int(user.get("rift_floor", 0))
    difficulty = max(1, int(state.get("combat_difficulty", monster["difficulty"])))
    monster_victories = dict(user.get("rift_monster_victories", {}))
    try:
        victory_count = max(0, int(monster_victories.get(monster_id, 0)))
    except (TypeError, ValueError):
        victory_count = 0
    note = dict(dict(user.get("rift_field_notes") or {}).get(monster_id) or {})
    victory_count = max(victory_count, max(0, int(note.get("wins", 0) or 0)))
    evidence = max(
        max(0, int(dict(user.get("rift_monster_evidence") or {}).get(monster_id, 0) or 0)),
        max(0, int(note.get("evidence", 0) or 0)),
    )
    experienced = {str(value) for value in note.get("mechanics", []) if str(value)}
    return bool(
        not state.get("omen_active")
        and not state.get("is_boss_encounter")
        and evidence >= 4
        and bool(experienced)
        and victory_count >= 2
        and floor > 0
        and floor <= current_floor - 3
        and _displayed_bond_power(user, state) >= difficulty * 1.5
    )


def _known_combat_supply_recipes(user: dict) -> dict[str, dict]:
    """未达到层数或从未接触过材料时，整张配方保持隐藏。"""
    known_items = set(user.get("inventory", []))
    known_items.update(user.get("rift_discovered_items", []))
    current_floor = int(user.get("rift_floor", 0))
    known = {
        name: recipe
        for name, recipe in RIFT_COMBAT_SUPPLY_RECIPES.items()
        if current_floor >= int(recipe["required_floor"])
        and set(recipe["materials"]).issubset(known_items)
    }
    return known


def _owned_seasonal_crops(user: dict) -> list[str]:
    season = current_season()
    inventory = list(user.get("inventory", []))
    return [
        crop for crop, data in CROPS.items()
        if season in tuple(data.get("season", ())) and crop in inventory
    ]


def _is_rift_meal(item_name: str) -> bool:
    name = str(item_name or "")
    return bool(name == "热鱼口粮" or name.startswith("料理·"))


def _meal_battle_profile(user_id: str, item_name: str) -> dict:
    """读取菜谱自己的星级与熟练，不改动料理仓或成品队列。"""
    if item_name == "热鱼口粮":
        return {"recipe_name": item_name, "stars": 0, "mastery_xp": 0, "scale": 1.0}
    recipe_name = str(item_name).removeprefix("料理·")
    try:
        mastery = CookingRepository(buff_store).get_mastery(str(user_id), recipe_name)
    except Exception as error:
        print(f"[裂隙料理联动] 读取料理熟练失败: {error}")
        mastery = {}
    stars = max(0, min(5, int(mastery.get("stars", 0) or 0)))
    mastery_xp = max(0, int(mastery.get("mastery_xp", 0) or 0))
    scale = 1.0 + stars * 0.05 + min(0.10, mastery_xp / 2000.0)
    return {
        "recipe_name": recipe_name,
        "stars": stars,
        "mastery_xp": mastery_xp,
        "times_cooked": max(0, int(mastery.get("times_cooked", 0) or 0)),
        "scale": min(1.35, scale),
    }


def _selected_ranch_companion(user_id: str, user: dict) -> dict:
    try:
        selected_id = int(user.get("rift_ranch_companion_id", 0) or 0)
    except (TypeError, ValueError):
        return {}
    if selected_id <= 0:
        return {}
    try:
        snapshot = rift_ranch_service.snapshot(str(user_id))
    except Exception as error:
        print(f"[裂隙牧场联动] 读取出战伙伴失败: {error}")
        return {}
    creature = next(
        (value for value in snapshot.get("creatures", []) if int(value.get("creature_id", 0)) == selected_id),
        None,
    )
    if not creature or str(creature.get("status", "")) == "riot":
        return {}
    species = dict(creature.get("species") or {})
    aptitudes = {
        str(name): int(value)
        for name, value in dict(species.get("aptitudes") or {}).items()
    }
    strongest = max(aptitudes, key=lambda key: (aptitudes[key], key)) if aptitudes else "special"
    job = str(creature.get("job") or strongest)
    job_name = {
        "mining": "裂隙矿井", "assembly": "碎片拼装台",
        "farming": "星尘边田", "drying": "鱼干风柜",
        "special": "自由陪伴",
    }.get(job, "自由陪伴")
    kind = {
        "mining": "poise", "assembly": "combo", "farming": "heal",
        "drying": "shield", "special": "resist",
    }.get(job, {
        "mining": "poise", "assembly": "combo", "farming": "heal",
        "drying": "shield", "special": "resist",
    }.get(strongest, "resist"))
    species_id = str(creature.get("species_id", ""))
    trait = {
        "gluttonous_slime": "吞食回收",
        "silent_watcher": "寂静预警",
        "starforged_guardian": "残星守护",
        "moonlit_moth": "月粉醒神",
        "moonshadow_moth": "影翅错拍",
        "deepdream_jellyfish": "梦触缓冲",
        "crystalline_scorpion": "尾棘破势",
        "echoing_pixie": "回声接拍",
    }.get(species_id, "熟悉气味")
    level = max(1, int(creature.get("level", 1) or 1))
    loyalty = max(0, min(100, int(float(creature.get("loyalty", 50) or 50))))
    resentment = max(0, min(100, int(float(creature.get("resentment", 0) or 0))))
    training_rank = 1 + int(level >= 5) + int(loyalty >= 75)
    if resentment >= 70:
        training_rank = max(1, training_rank - 1)
    return {
        "id": selected_id,
        "name": str(creature.get("nickname") or species.get("name") or "牧场伙伴"),
        "kind": kind,
        "aptitude": strongest,
        "species_id": species_id,
        "trait": trait,
        "level": level,
        "loyalty": loyalty,
        "resentment": resentment,
        "job": job,
        "job_name": job_name,
        "training_rank": training_rank,
    }


def _prepare_battle_loadout(user: dict, state: T_State) -> str:
    """读取备战位；料理先放进战斗快照，最终仍随原胜负事务一起结算。"""
    state.pop("battle_meal", None)
    state.pop("battle_meal_profile", None)
    state.pop("battle_supply", None)
    state.pop("ranch_companion", None)
    state.pop("battle_art", None)
    state.pop("battle_art_component", None)
    selected_meal = str(user.get("rift_battle_meal", ""))
    selected_supply = str(user.get("rift_battle_supply", ""))
    inventory = list(user.get("inventory", []))
    lines = []
    if selected_meal and _is_rift_meal(selected_meal) and selected_meal in inventory:
        state.setdefault("settlement_base_inventory", list(inventory))
        state.setdefault("settlement_base_item_durability", dict(user.get("item_durability", {})))
        inventory.remove(selected_meal)
        user["inventory"] = inventory
        state["turn_inventory_snapshot"] = list(inventory)
        state["battle_meal"] = selected_meal
        meal_profile = _meal_battle_profile(str(user.get("id", "")), selected_meal)
        state["battle_meal_profile"] = meal_profile
        star_text = f"｜{int(meal_profile.get('stars', 0))}星" if selected_meal != "热鱼口粮" else ""
        lines.append(f"🍲 料理：{selected_meal}{star_text}")
    if selected_supply in {"裂晶破甲楔", "醒梦熏香"} and selected_supply in inventory:
        state["battle_supply"] = selected_supply
        lines.append(f"🎒 补给：{selected_supply}")
    ranch = _selected_ranch_companion(str(user.get("id", "")), user)
    if ranch:
        state["ranch_companion"] = ranch
        lines.append(f"🐾 牧场：{ranch['name']}｜{ranch['trait']}｜{ranch['job_name']}")
    greenhouse = dict(state.get("greenhouse_companion") or {})
    if greenhouse:
        lines.append(f"🌿 温室：{greenhouse.get('name', '同行伙伴')}")
    # 被首领或怪物压制的槽位不能继续提供开场被动。
    equipment = dict(_combat_effective_user(user, state).get("nian_equipment") or {})
    initiative_bonus = sum(
        EQUIPMENT_INITIATIVE.get(str(item), 0)
        for item in equipment.values() if item
    )
    if initiative_bonus:
        lines.append(f"⏱️ 装备先手：+{initiative_bonus}")
    selected_art = str(user.get("rift_battle_art", ""))
    art_data = dict(BATTLE_ARTS.get(selected_art) or {})
    if art_data and equipment.get(art_data.get("slot")) and state.get("disabled_equipment_slot") != art_data.get("slot"):
        state["battle_art"] = selected_art
        opening_cost = _battle_art_cost(selected_art, {}, user)
        lines.append(f"⚔️ 战技：{_battle_art_display_name(selected_art)}｜消耗 {opening_cost} 点连携")
        selected_component = str(user.get("rift_battle_art_component", ""))
        if selected_component == art_data.get("component") and selected_component in inventory:
            state["battle_art_component"] = selected_component
            lines.append(f"🧩 组件：{selected_component}")
    if not lines:
        return ""
    return "📊【本次备战】\n" + "\n".join(lines)


def _combat_initiative(combat_user: dict, tactic: str, intent: str, state: T_State) -> tuple[int, int, bool]:
    equipment = dict((combat_user or {}).get("nian_equipment") or {})
    turn = dict(state.get("turn_combat") or {})
    equipment_speed = sum(
        EQUIPMENT_INITIATIVE.get(str(item), 0)
        for item in equipment.values()
        if item and not (
            str(item) == "锈心先锋"
            and int(turn.get("round", 1)) > 1
        )
    )
    adaptive = dict(turn.get("adaptive_rule") or {})
    if adaptive.get("kind") == "stored_time" and not adaptive.get("released"):
        equipment_speed = 0
    tactic_speed = {
        "稳固协防": 12, "反击战技": 14, "观察弱点": 5,
        "净律战技": 7, "战场摄影": 3, "破位战技": -2,
        "羁绊连携": 4, "裂晶破甲楔": -3, "醒梦熏香": 8,
    }.get(tactic, 0)
    player_speed = 10 + equipment_speed + tactic_speed + int(turn.get("meal_initiative", 0))
    if "迟缓" in dict(turn.get("player_statuses", {})):
        player_speed -= 8
    enemy_speed = max(1, int(_intent_data(intent).get("speed", 10)))
    overtime_round = max(
        0,
        int(turn.get("round", 1)) - int(turn.get("nominal_rounds", turn.get("max_rounds", 4))),
    )
    enemy_speed += 4 * overtime_round
    if adaptive:
        enemy_speed += max(0, int(adaptive.get("enemy_speed_bonus", 0)))
    if state.get("monster_id") == "gluttonous_slime" and turn.get("slime_sated"):
        enemy_speed -= 4
    if state.get("monster_id") == "gluttonous_slime" and turn.get("slime_irritated"):
        enemy_speed += 3
    return player_speed, enemy_speed, player_speed >= enemy_speed


def _add_turn_status(turn: dict, name: str, *, turns: int, damage: int = 0) -> None:
    statuses = dict(turn.get("player_statuses", {}))
    previous = dict(statuses.get(name, {}))
    statuses[name] = {
        "turns": max(int(previous.get("turns", 0)), int(turns)),
        "damage": max(int(previous.get("damage", 0)), int(damage)),
    }
    turn["player_statuses"] = statuses


def _tick_turn_statuses(turn: dict) -> list[str]:
    statuses = dict(turn.get("player_statuses", {}))
    messages = []
    remaining = {}
    for name, raw in statuses.items():
        data = dict(raw)
        turns = max(0, int(data.get("turns", 0)))
        damage = max(0, int(data.get("damage", 0)))
        if damage and turns:
            _apply_player_hp_damage(turn, damage)
            messages.append(f"⚠️【{name}】咬掉了 {damage} 点血量")
        turns -= 1
        if turns > 0:
            data["turns"] = turns
            remaining[name] = data
    turn["player_statuses"] = remaining
    return messages


def _break_turn_part(
    monster_id: str, part: dict, state: T_State, turn: dict,
) -> list[str]:
    part_key = str(part.get("key", ""))
    broken = list(turn.get("broken_parts", []))
    if part_key in broken:
        return []
    broken.append(part_key)
    turn["broken_parts"] = broken
    interaction = globals().get("_target_interaction")
    category, verb = (
        interaction(monster_id, part)
        if callable(interaction) else ("核心" if part.get("core") else "目标", "处理")
    )
    resolution = _target_resolution_rule(monster_id, part)
    if resolution:
        completed = {
            "disperse": "已经散尽", "reveal": "已经显出本相",
            "interrupt": "已经断拍", "inscribe": "已经留下证据",
            "compose": "已经写成",
        }.get(str(resolution.get("mode", "")), "已经解开")
        messages = [f"🎯【{verb}·{part['name']}】{category}{completed}。"]
    else:
        messages = [f"🎯【{verb}·{part['name']}】{category}已经失效。"]
    profile = TURN_PART_PROFILES.get(monster_id, {})
    reward = dict(profile.get("part_rewards", {}).get(part_key, {}))
    rewarded = list(turn.get("rewarded_parts", []))
    if reward and part_key not in rewarded and not state.get("quick_resolution"):
        item = str(reward["item"])
        quantity = max(1, int(reward.get("quantity", 1)))
        state.setdefault("directed_part_rewards", []).extend([item] * quantity)
        rewarded.append(part_key)
        messages.append(
            f"📦【{item}】x{quantity} 暂存。年年把袋扣按紧："
            "“亲手拿到的。先赢，出去以后才真正算我们的喵！”"
        )
    set_reward = dict(profile.get("set_reward", {}))
    set_key = str(set_reward.get("key", ""))
    required = set(set_reward.get("requires", []))
    if (
        set_key and set_key not in rewarded and required
        and required.issubset(set(broken)) and not state.get("quick_resolution")
    ):
        item = str(set_reward["item"])
        quantity = max(1, int(set_reward.get("quantity", 1)))
        state.setdefault("directed_part_rewards", []).extend([item] * quantity)
        rewarded.append(set_key)
        messages.append(
            f"📦【{item}】x{quantity} 暂存。年年把两份残光一起塞进袋子："
            "“两个目标都处理掉啦。赢下来再带走喵！”"
        )
    page_reward = dict(profile.get("blueprint_page", {}))
    page_item = str(page_reward.get("item", ""))
    page_key = f"page:{page_item}"
    page_requires = set(page_reward.get("requires", []))
    if (
        page_item and page_key not in rewarded and page_requires
        and page_requires.issubset(set(broken))
        and not state.get("quick_resolution")
        and not state.get("boss_blueprint_page_known")
    ):
        state.setdefault("directed_part_rewards", []).append(page_item)
        rewarded.append(page_key)
        state["boss_blueprint_page_known"] = True
        messages.append(
            f"📜 两处断口之间滑出【{page_item}】。年年飞快把它卷好塞进怀里："
            "“辛德肯定认得这个！先别在风口翻，吹跑了本小姐可不替你追喵！”"
        )
    turn["rewarded_parts"] = rewarded
    break_poise = max(
        15, int(round(max(1, int(turn.get("max_enemy_poise", 60))) * 0.15))
    )
    turn["enemy_poise"] = max(
        0, int(turn.get("enemy_poise", 60)) - break_poise
    )
    turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
    if "奇美拉的视线" in set(state.get("combat_equipment_names", set())):
        remaining_external = [
            value for value in list(turn.get("parts", []))
            if not value.get("core") and int(value.get("hp", 0)) > 0
        ]
        if remaining_external:
            exposed = random.choice(remaining_external)
            turn["hunt_exposed_target"] = str(exposed.get("key", ""))
            messages.append(f"🐲【奇美拉的视线】其中一只兽瞳盯住了【{exposed.get('name', '另一处目标')}】。")
            _record_named_equipment_trigger(turn, "奇美拉的视线", "标出下一处目标", 1, "次", "处理目标")
    messages.extend(_part_break_battle_effect(monster_id, part_key, turn, state))
    return messages


def _part_break_battle_effect(
    monster_id: str, part_key: str, turn: dict, state: T_State | None = None,
) -> list[str]:
    """让目标失效改写后续意图或阶段，不额外改动原掉落。"""
    if monster_id == "crystalline_scorpion":
        if part_key == "tail":
            return ["尾刺再也抬不起来，后续扑击不会附着侵蚀。"]
        if part_key == "left_claw":
            return ["左钳断开，之后的扑击不能再先扯散护盾。"]
        if part_key == "right_claw":
            return ["右钳断开，之后的夹击不能再扯走连携。"]
    if monster_id == "gluttonous_slime":
        if part_key == "maw":
            turn["slime_mouth_broken"] = True
            return ["胶口再也合不拢，背包里的东西不会被它吞走。"]
        if part_key == "belly":
            turn["slime_supply_recovered"] = True
            return ["腹核吐出刚才裹住的补给；这一场又能使用了。"]
    if monster_id == "moonlit_moth":
        if part_key == "left_wing":
            return ["撒粉的左翼落下，眠月鳞粉不再出现。"]
        if part_key == "right_wing":
            return ["扫风的右翼折下，月翼横扫不再出现。"]
    if monster_id == "moonshadow_moth":
        if part_key == "left_wing":
            turn["shadow_replay_disabled"] = True
            return ["映出旧招的左影翼散开，魂影不能再复写动作。"]
        if part_key == "right_wing":
            return ["负责合围的右影翼散开，月影夹潮不再出现。"]
    if monster_id == "spirit_of_the_emerald_ancient":
        return ["根须不再回勒。"] if part_key == "roots" else ["冠层的孢雾正在散去。"] if part_key == "canopy" else []
    if monster_id == "deepdream_jellyfish":
        if part_key == "left_tentacle":
            return ["扫地的左梦触断开，梦触横扫不再出现。"]
        if part_key == "right_tentacle":
            return ["传递脉冲的右梦触断开，深梦迟缓不再出现。"]
    if monster_id == "mirror_realm_phantom":
        if part_key == "left_mirror":
            return ["举起武器的残像散了，镜像夹击不再出现。"]
        if part_key == "right_mirror":
            return ["挡住正面的反光散了，反光壁垒不再出现。"]
    if monster_id == "stardust_siren":
        if part_key == "harp":
            turn["song_countdown"] = min(3, int(turn.get("song_countdown", 3)) + 1)
            return ["星弦断开，长歌倒数被往后推了一拍。"]
        if part_key == "veil":
            return ["歌雾破散，封律的余音不再叠加。"]
    if monster_id == "guardian_drake":
        if part_key == "left_wing":
            return ["负责俯冲的左翼折下，星翼俯冲不再出现。"]
        if part_key == "right_wing":
            return ["覆住胸核的右翼折下，覆翼守心不再出现。"]
        if part_key == "crown":
            return ["星冠暗下去，封律意图从牌组中消失。"]
    if monster_id == "oblivion_reaper":
        if part_key == "scythe":
            turn["execution_mark"] = 3
            return ["镰刃断开，处决刻印被重置。"]
        if part_key == "cloak":
            return ["斗篷漏出本相，收割者不能再藏进记忆。"]
    if monster_id == "primordial_chimera" and part_key in {"dragon_head", "goat_head", "serpent_head"}:
        if not turn.get("first_head_broken"):
            turn["first_head_broken"] = part_key
            remaining = {"dragon_head", "goat_head", "serpent_head"} - {part_key}
            turn["frenzied_heads"] = sorted(remaining)
            labels = {"dragon_head": "龙首", "goat_head": "羊首", "serpent_head": "蛇首"}
            return [f"【多首狂暴】{labels[part_key]}最先倒下，剩余两首改变了出招顺序并提高反击。"]
        return ["又一颗头失去响应，对应意图从牌组中消失。"]
    if monster_id == "sands_of_time_wyrm":
        if part_key == "hourglass":
            turn.pop("next_enemy_intent", None)
            return ["时砂囊裂开，下一拍不再提前落队。"]
        if part_key == "jaw":
            return ["砂时颚崩断，吞咬的反击明显变轻。"]
    adaptive = dict(turn.get("adaptive_rule") or {})
    if monster_id == "ruined_capital_sentinel":
        if part_key == "lens":
            alive = [
                str(part.get("key", ""))
                for part in turn.get("parts", [])
                if not part.get("core") and int(part.get("hp", 0)) > 0
            ]
            if str(adaptive.get("exposed", "")) not in alive:
                adaptive["exposed"] = alive[0] if alive else ""
            adaptive["exposed_locked"] = True
            turn["adaptive_rule"] = adaptive
            return ["红光镜片碎了；当前暴露的缺口不会再转走。"]
        if part_key == "spine":
            adaptive["enemy_speed_bonus"] = 0
            turn["adaptive_rule"] = adaptive
            return ["传动脊断开；守卫失去额外先手速度。"]
    if monster_id == "king_of_rust":
        if part_key == "crown":
            turn["rust_crown_broken"] = True
            return ["王锈冠碎了；后续反扑伤害降低 15%。"]
        if part_key == "furnace":
            turn["rust_furnace_broken"] = True
            if state is not None:
                restored = str(state.pop("disabled_equipment_name", ""))
                state.pop("disabled_equipment_slot", None)
            else:
                restored = ""
            return [
                f"锈蚀炉心停了；【{restored}】从下一回合恢复。"
                if restored else "锈蚀炉心停了；被压住的装备从下一回合恢复。"
            ]
    if monster_id == "oracle_of_glitches":
        if part_key == "oracle":
            adaptive["prediction_locked"] = True
            turn["adaptive_rule"] = adaptive
            return ["预言晶簇碎了；它不能再改写当前预测。"]
        if part_key == "eye":
            adaptive["prediction_revealed"] = True
            turn["adaptive_rule"] = adaptive
            return ["校验瞳破裂；它正在预测的战术会直接显示。"]
    if monster_id == "nexus_of_entropy":
        if part_key == "shell":
            adaptive["shield_hunger_disabled"] = True
            turn["adaptive_rule"] = adaptive
            return ["熵增外壳裂开；熵爆不再吞掉护盾。"]
        if part_key == "pulse":
            adaptive["combo_hunger_disabled"] = True
            turn["adaptive_rule"] = adaptive
            return ["零序脉冲器停了；熵爆不再吞掉连携。"]
    if monster_id == "abyssal_dealer":
        if part_key == "wheel":
            adaptive["offer_locked"] = True
            turn["adaptive_rule"] = adaptive
            return ["筹码齿轮卡死；当前赌约不会再更换。"]
        if part_key == "contract":
            adaptive["contract_disabled"] = True
            turn["adaptive_rule"] = adaptive
            return ["契约皮卷撕碎；赌约的代价与收益同时失效。"]
    if monster_id == "the_unfinished_symphony":
        if part_key == "bow":
            adaptive["melody_locked"] = True
            turn["adaptive_rule"] = adaptive
            return ["指挥棒断了；接完旋律后，顺序不再重排。"]
        if part_key == "note":
            adaptive["wrong_note_disabled"] = True
            turn["adaptive_rule"] = adaptive
            return ["悬停终音散了；接错旋律不再追加反扑。"]
    if monster_id == "nyan_03_genesis_alpha":
        if part_key == "compiler":
            adaptive["copied_disabled"] = True
            turn["adaptive_rule"] = adaptive
            return ["创世编译翼碎了；复制装备不再追加反扑。"]
        if part_key == "memory":
            adaptive["restored"] = True
            turn["adaptive_rule"] = adaptive
            return ["原型记忆束断开；残缺装备立即恢复。"]
    if monster_id == "finality_observer":
        if part_key == "scale":
            adaptive["scale_broken"] = True
            turn["adaptive_rule"] = adaptive
            return ["终点刻度盘碎了；正确应对会把倒数推远 1 拍。"]
        if part_key == "membrane":
            adaptive["failed_observation_safe"] = True
            turn["adaptive_rule"] = adaptive
            return ["透明观察翼裂开；观察失败不再缩短倒数。"]
    if monster_id == "yin_yang_arbiter":
        if part_key not in {"yang", "yin"}:
            return []
        adaptive["yang_broken" if part_key == "yang" else "yin_broken"] = True
        turn["adaptive_rule"] = adaptive
        return [
            "阳裁轮碎了；阳极最多升到 +2。"
            if part_key == "yang" else "阴裁镜碎了；阴极最多降到 -2。"
        ]
    if monster_id == "forbidden_sealer":
        if part_key == "lock":
            adaptive["battle_art_unsealed"] = True
            turn["adaptive_rule"] = adaptive
            return ["禁忌封锁碎了；战技不会再被封住。"]
        if part_key == "wax":
            adaptive.update({"permanently_broken": True, "broken": True})
            turn["adaptive_rule"] = adaptive
            return ["封印蜡层剥落；护盾、连携与异状不再轮流受封。"]
    if monster_id == "oathbreaker_king":
        if part_key == "crown":
            adaptive["oath_revealed"] = True
            turn["adaptive_rule"] = adaptive
            return ["断誓王冠碎了；本场王誓已经看清。"]
        if part_key == "bloodiron":
            adaptive["oath_mercy"] = True
            turn["adaptive_rule"] = adaptive
            return ["血铁战铠裂开；第一次违誓不再追加反扑。"]
    if monster_id == "rogue_prospecting_core":
        if part_key == "probe":
            adaptive["target_locked"] = True
            turn["adaptive_rule"] = adaptive
            return ["勘探针折断；红光目标不会再转移。"]
        if part_key == "ore":
            adaptive.update({"heat": 0, "heat_disabled": True})
            turn["adaptive_rule"] = adaptive
            return ["过载矿舱破开；过热清零且不再增长。"]
    if monster_id == "chaos_lullaby":
        if part_key == "string":
            turn["lullaby_repeat_disabled"] = True
            return ["断弦落地；重复战术不再额外增加睡意。"]
        if part_key == "dust":
            turn["lullaby_sleep_disabled"] = True
            turn["drowsiness"] = max(0, int(turn.get("drowsiness", 0)) - 1)
            return ["安眠尘囊散了；睡意不会再触发坠入副歌。"]
    if monster_id == "scribe_of_fate":
        if part_key == "quill":
            turn["scribe_quill_broken"] = True
            return ["命运笔断了；它不能再写下新的战术。"]
        if part_key == "spine":
            turn["scribe_spine_broken"] = True
            turn.pop("fate_written_role", None)
            return ["书脊被撕开；已经写下的战术恢复正常。"]
    if monster_id == "the_unwritten_god":
        if part_key == "page":
            turn["unwritten_page_broken"] = True
            return ["空白上留下了无法抹去的证据；它不能再删掉新的战术。"]
        if part_key == "name":
            turn["unwritten_name_broken"] = True
            turn.pop("erased_role", None)
            return ["三种行动把神名写成；刚才被抹去的战术重新有了落点。"]
    return []


def _sync_core_turn_part(monster_id: str, state: T_State, turn: dict) -> None:
    """核心部位就是敌人本体的血条，不再维护第二份独立生命。"""
    enemy_hp = max(0, int(turn.get("enemy_hp", 0)))
    enemy_max = max(1, int(turn.get("max_enemy_hp", 100)))
    for part in list(turn.get("parts", [])):
        if not part.get("core"):
            continue
        part["max_hp"] = enemy_max
        part["hp"] = enemy_hp


def _damage_turn_target(
    monster_id: str, state: T_State, turn: dict, target: str, damage: int,
    *, ignore_protection: bool = False, action: str = "", role: str = "",
    correct: bool = False,
) -> tuple[int, list[str]]:
    """实体目标承伤；镜像、场域和规则目标按各自条件推进。"""
    part = _find_turn_part(state, target)
    if not part:
        return damage, []
    active_external = [
        value for value in _active_turn_parts(state) if not value.get("core")
    ]
    actual = max(1, int(damage))
    body_damage = max(1, int(round(actual * 0.25)))
    messages = []
    if part.get("core"):
        if active_external and not ignore_protection:
            actual = max(1, int(round(actual * 0.45)))
            body_damage = actual
            messages.append(
                "⚠️ 外侧目标还在保护本体，这次伤害被挡掉大半。"
                "年年用爪尖敲了敲目标名：“先处理旁边那个，会快很多喵！”"
            )
        else:
            body_damage = actual
    resolution = _target_resolution_rule(monster_id, part)
    if resolution and not part.get("core"):
        body_damage = 0
        allowed = set(str(value) for value in resolution.get("roles", set()))
        effective_role = str(action) if str(action) in BATTLE_ARTS else str(role)
        progress = max(0, int(part.get("resolution_progress", 0)))
        goal = max(1, int(resolution.get("goal", 1)))
        seen_roles = list(part.get("resolution_roles", []))
        qualifies = effective_role in allowed
        if resolution.get("distinct_roles"):
            qualifies = qualifies and effective_role not in seen_roles
        if qualifies:
            if resolution.get("distinct_roles"):
                seen_roles.append(effective_role)
                part["resolution_roles"] = seen_roles
            progress = min(goal, progress + 1)
            part["resolution_progress"] = progress
            progress_label = {
                "disperse": "消散", "reveal": "显形", "interrupt": "断拍",
                "inscribe": "留痕", "compose": "写成",
            }.get(str(resolution.get("mode", "")), "处理")
            messages.append(
                f"🧩【{part['name']}】{progress_label} {progress}/{goal}"
            )
        else:
            hint = str(resolution.get("hint", "换一种应对"))
            messages.append(
                f"⚠️【{part['name']}】没有变化。年年盯住刚才泛起的波纹："
                f"“蛮力碰不到它——{hint}喵！”"
            )
        if progress >= goal:
            part["hp"] = 0
            collapse_damage = max(
                12, int(round(max(1, int(turn.get("max_enemy_hp", 100))) * 0.10))
            )
            body_damage += collapse_damage
            messages.extend(_break_turn_part(monster_id, part, state, turn))
            messages.append(f"✨ 法则松动，本体失去 {collapse_damage} 点生命。")
        return body_damage, messages

    messages.append(f"💥【{part['name']}】承受 {actual} 点伤害")
    if not part.get("core"):
        part["hp"] = max(0, int(part.get("hp", 0)) - actual)
    if not part.get("core") and int(part["hp"]) <= 0:
        collapse_damage = max(
            12, int(round(max(1, int(turn.get("max_enemy_hp", 100))) * 0.10))
        )
        body_damage += collapse_damage
        messages.extend(_break_turn_part(monster_id, part, state, turn))
        messages.append(f"💥 断口牵动本体，额外崩解 {collapse_damage} 点生命。")
    return body_damage, messages


def _resolve_turn_exchange_legacy_reference(
    monster_id: str, tactic: str, target: str, state: T_State,
    *, bond_power: int, difficulty: int, observation_success: bool,
    tactical_outcome: dict, combat_user: dict | None = None,
) -> dict:
    """结算一回合的伤害、护盾、持续伤害和控制，不触碰数据库。"""
    turn = dict(state.get("turn_combat") or {})
    if tactic == "醒梦熏香":
        turn["player_statuses"] = {}
        recovered = min(
            35,
            max(0, int(turn.get("max_player_hp", 100)) - int(turn.get("player_hp", 0))),
        )
        turn["player_hp"] = int(turn.get("player_hp", 0)) + recovered
        turn["shield"] = max(0, int(turn.get("shield", 0))) + 35
        messages = [
            f"🌿 熏香把刺痛和睡意一并赶走：恢复 {recovered} 点血量，获得 35 点护盾。",
            "年年被香气熏得打了个小喷嚏，还是把香炉往你怀里推：“先喘匀再打，本小姐替你盯着！”",
        ]
    else:
        messages = _tick_turn_statuses(turn)
    if int(turn.get("player_hp", 0)) <= 0:
        state["turn_combat"] = turn
        return {"player_defeated": True, "enemy_defeated": False, "round_limit": False, "text": "\n".join(messages)}

    intent = str(turn.get("enemy_intent", "assault"))
    expected = GENERIC_ENEMY_INTENTS[intent]["counter"]
    ratio = max(0.35, min(2.25, float(bond_power) / max(1, int(difficulty))))
    strategy_bonus = max(-0.4, min(0.5, float(state.get("strategy_success_bonus", 0.0))))
    # 装备基础战力已经进入羁绊；这里仅保留原本独立存在的探索特效。
    equipment_bonus = max(
        0.0, rift_equipment_success_bonus(combat_user or {})
    )
    outgoing = 0
    generated_shield = 0

    if tactic == "强袭猛攻":
        outgoing = int(round(30 * ratio * (1.0 + strategy_bonus + equipment_bonus)))
        if state.get("battle_chain_name") == "借势反扑":
            outgoing = int(round(outgoing * 1.5))
            messages.append("🐾【连携·借势反扑】刚才守住的力气全压进这一爪，伤害提高 50%！")
        if "困倦" in dict(turn.get("player_statuses", {})):
            outgoing = int(round(outgoing * 0.75))
            messages.append("⚠️ 眼皮还在打架，强袭伤害降低 25%")
    elif tactic == "稳固协防":
        outgoing = max(4, int(round(10 * ratio)))
        generated_shield = max(
            12,
            int(round(22 * ratio * (1.0 + strategy_bonus + equipment_bonus))),
        )
        equipped_armor = (combat_user or {}).get("nian_equipment", {}).get("armor")
        if equipped_armor == "星辰壁垒胸甲 (镜反)":
            generated_shield += 20
            messages.append("✨【星辰壁垒·镜反】倒影替你们多撑起 20 点护盾。")
            _record_named_equipment_trigger(turn, equipped_armor, "镜反护盾", 20, "护盾", "稳固协防")
        elif equipped_armor == "星辰壁垒胸甲":
            generated_shield += 10
            messages.append("✨【星辰壁垒】星光替你们多撑起 10 点护盾。")
            _record_named_equipment_trigger(turn, equipped_armor, "星光护盾", 10, "护盾", "稳固协防")
        if state.get("battle_chain_name") == "扑完就收爪":
            generated_shield = int(round(generated_shield * 1.5))
            messages.append("🐾【连携·扑完就收爪】年年借着退势把你护住，护盾提高 50%！")
        if "震荡" in dict(turn.get("player_statuses", {})):
            generated_shield = int(round(generated_shield * 0.70))
            messages.append("⚠️ 手臂还在发麻，本回合护盾降低 30%")
    elif tactic == "观察弱点" and observation_success:
        outgoing = max(3, int(round(7 * ratio)))
        state["turn_insight_multiplier"] = 2.0
        messages.append("👁️【看破】下一次强袭会吃满 200% 羁绊之力。")
    elif tactic == "裂晶破甲楔":
        outgoing = 60
        messages.append("🔩 破甲楔沿着裂口整个钉了进去，60 点力量没有被外壳弹开。")

    if tactic == "强袭猛攻" and float(state.pop("turn_insight_multiplier", 1.0)) > 1.0:
        outgoing *= 2
        messages.append("✨ 你和年年的呼吸撞在一起，会心一爪把看破的缝隙彻底撕开！")
    if tactic in {"强袭猛攻", "稳固协防", "观察弱点"} and tactic == expected:
        outgoing = int(round(outgoing * 1.35))
        messages.append(f"✅ 你们接住了【{GENERIC_ENEMY_INTENTS[intent]['name']}】，这一招正中空当。")
    tactical_kind = str((state.get("tactical_state") or {}).get("kind", ""))
    mechanic_complete = bool(
        tactical_outcome.get("complete") and tactical_kind != "intent"
    )
    if mechanic_complete:
        state["turn_mechanic_complete"] = True
        outgoing = int(round(outgoing * 1.25))

    target_messages = []
    body_damage = outgoing
    if tactic in {"强袭猛攻", "裂晶破甲楔"} and _active_turn_parts(state):
        body_damage, target_messages = _damage_turn_target(
            monster_id, state, turn, target, outgoing,
            ignore_protection=tactic == "裂晶破甲楔",
        )
    turn["enemy_hp"] = max(0, int(turn.get("enemy_hp", 0)) - max(0, body_damage))
    if body_damage:
        messages.append(f"💢 敌人 -{body_damage}")
    messages.extend(target_messages)
    if generated_shield:
        turn["shield"] = max(0, int(turn.get("shield", 0))) + generated_shield
        messages.append(f"🛡️ 年年把尾巴绕到你腕上，撑起 {generated_shield} 点护盾。")

    base_incoming = {"assault": 28, "guard": 15, "conceal": 21}.get(intent, 21)
    inverse_ratio = max(0.60, min(1.80, float(difficulty) / max(1, int(bond_power))))
    incoming = int(round(base_incoming * inverse_ratio))
    if tactic == expected:
        incoming = int(round(incoming * 0.45))
    if mechanic_complete:
        incoming = int(round(incoming * 0.70))
    incoming = int(round(incoming * max(
        0.50, min(1.50, float(state.get("strategy_penalty_multiplier", 1.0)))
    )))

    active_keys = {part["key"] for part in _active_turn_parts(state)}
    if monster_id == "crystalline_scorpion" and intent == "assault":
        claw_count = len(active_keys & {"left_claw", "right_claw"})
        incoming = int(round(incoming * (0.72 + 0.14 * claw_count)))
        if "left_claw" in active_keys and not correct:
            torn = min(6, max(0, int(turn.get("shield", 0))))
            if torn:
                turn["shield"] = max(0, int(turn.get("shield", 0)) - torn)
                messages.append(f"🦂 左钳先扯散 {torn} 点护盾。")
        if "right_claw" in active_keys and not correct and int(turn.get("combo_points", 0)):
            turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - 1)
            messages.append("🦂 右钳夹断了接拍，连携减少 1。")
        if "tail" in active_keys:
            _add_turn_status(turn, "晶毒", turns=2, damage=7)
            messages.append("⚠️ 尾刺擦过护盾，晶毒会在接下来的回合继续扣血。")
    if monster_id in {"moonlit_moth", "moonshadow_moth"} and intent == "conceal":
        if active_keys & {"left_wing", "right_wing"}:
            _add_turn_status(turn, "困倦", turns=2)
            messages.append("⚠️ 翼粉钻进眼角；下一次强袭会变轻，协防可以稳住脚步。")
    tactical = dict(state.get("tactical_state") or {})
    if monster_id == "crystalline_cactoid" and tactic == "强袭猛攻" and int(tactical.get("spines", 0)) > 0:
        incoming += 8
        _add_turn_status(turn, "裂伤", turns=2, damage=5)
        messages.append("⚠️ 晶刺弹回来了，伤口还会再疼一回合。")
    if monster_id == "obsidian_golem" and tactic == "强袭猛攻" and tactical.get("armor"):
        _add_turn_status(turn, "震荡", turns=2)
        messages.append("⚠️ 石甲的反震留在手臂上，下一次协防会少一些护盾。")

    shield = max(0, int(turn.get("shield", 0)))
    absorbed = min(shield, max(0, incoming))
    turn["shield"] = shield - absorbed
    hp_damage = max(0, incoming - absorbed)
    turn["player_hp"] = max(0, int(turn.get("player_hp", 0)) - hp_damage)
    messages.append(
        f"💥 对方这一击 {incoming}｜护盾挡下 {absorbed}｜生命 -{hp_damage}"
    )

    acted_round = int(turn.get("round", 1))
    enemy_defeated = int(turn.get("enemy_hp", 0)) <= 0
    player_defeated = int(turn.get("player_hp", 0)) <= 0
    round_limit = not enemy_defeated and not player_defeated and acted_round >= int(turn.get("max_rounds", 3))
    if not enemy_defeated and not player_defeated and not round_limit:
        turn["round"] = acted_round + 1
        state["turn_combat"] = turn
        _roll_next_enemy_intent(state)
        turn = dict(state.get("turn_combat") or turn)
    state["turn_combat"] = turn
    return {
        "player_defeated": player_defeated,
        "enemy_defeated": enemy_defeated,
        "round_limit": round_limit,
        "text": "\n".join(text for text in messages if text),
    }


def _resolve_turn_exchange(
    monster_id: str, tactic: str, target: str, state: T_State,
    *, bond_power: int, difficulty: int, observation_success: bool,
    tactical_outcome: dict, combat_user: dict | None = None,
) -> dict:
    """纯回合结算：血量、护盾、破势、异常、连携、冷却与部位共用一份状态。"""
    turn = dict(state.get("turn_combat") or {})
    if combat_user:
        equipped = dict(combat_user.get("nian_equipment") or {})
        equipment_names = {
            slot: str(equipped.get(slot, ""))
            for slot in ("weapon", "armor", "charm")
        }
        if any(equipment_names.values()):
            turn["equipment_names"] = equipment_names
    round_enemy_snapshot = {
        "enemy_hp": int(turn.get("enemy_hp", 0)),
        "enemy_poise": int(turn.get("enemy_poise", 0)),
        "parts": [dict(part) for part in list(turn.get("parts", []))],
        "broken_parts": list(turn.get("broken_parts", [])),
        "rewarded_parts": list(turn.get("rewarded_parts", [])),
        "directed_reward_count": len(list(state.get("directed_part_rewards", []))),
    }
    messages: list[str] = []
    overtime_round = max(
        0,
        int(turn.get("round", 1)) - int(turn.get("nominal_rounds", turn.get("max_rounds", 4))),
    )
    if overtime_round:
        messages.append(
            f"⚠️【裂隙收紧·{overtime_round}】四周的缝隙又窄了一圈，双方都只能把这一拍压得更重。"
        )
    skipped_turn = tactic == "__timeout_skip__"
    actual_tactic = tactic
    intent = str(turn.get("enemy_intent", "assault"))
    intent_data = _intent_data(intent)
    role = "" if skipped_turn else _tactic_role(tactic, intent)
    counter_matched = bool(
        not skipped_turn and role == str(intent_data.get("counter", ""))
    )
    mechanic_clues = {
        "glitched_mimic": "宝箱怪张嘴后会咬向背包；看破第三枚铰链，可以让它合不上箱盖。",
        "the_collector": "猛攻会露出袋口，协防会扣紧背包；袋口暴露越久，战败时越容易被偷。",
        "gluttonous_slime": "吞食胶口没被破坏前，史莱姆会吞掉携带的补给；破坏腹核可以把补给抢回来。",
        "memory_devourer": "记忆噬者会封住上次使用的基础战术；下一拍必须换一种行动。",
        "crystalline_scorpion": "尾刺还在时，没接住正面扑击会留下侵蚀；断掉尾刺后，侵蚀不会再附着。",
        "moonshadow_moth": "魂蝶会沿着上一种行动复写；换一种战术，或先打碎映出旧影的翅面。",
        "echoing_pixie": "连续使用同一种基础战术会被回声追上；改变行动方向可以断开复写。",
        "mirror_realm_phantom": "重复上一回合的战术会加强镜像；换招可以让反射失去落点。",
        "chaos_lullaby": "重复同一种战术会加深睡意；打断断弦后，重复行动不再额外增加睡意。",
        "scribe_of_fate": "书记官会写下刚用过的战术；下一回合换招，或先折断命运笔。",
        "the_unwritten_god": "被删去的战术会暂时失去落点；在空白书页留下证据、用不同战术写成神名，才能解除封锁。",
    }
    if monster_id in mechanic_clues:
        state["last_mechanic_clue"] = mechanic_clues[monster_id]
    else:
        adaptive_hint = _adaptive_rule_text({"turn_combat": turn})
        if adaptive_hint:
            state["last_mechanic_clue"] = adaptive_hint.splitlines()[-1]
        else:
            state["last_mechanic_clue"] = (
                f"敌人的【{intent_data['name']}】可以用【{intent_data['counter']}】接住。"
            )
    if observation_success:
        observed_monsters = {
            str(value) for value in state.get("observed_monsters", []) if str(value)
        }
        observed_monsters.add(monster_id)
        state["observed_monsters"] = sorted(observed_monsters)
    experienced_mechanics = list(state.get("experienced_mechanics", []))
    mechanic_keys = (
        f"intent:{intent}",
        f"adaptive:{str(dict(turn.get('adaptive_rule') or {}).get('kind', ''))}",
    )
    for mechanic_key in mechanic_keys:
        if mechanic_key.endswith(":") or mechanic_key in experienced_mechanics:
            continue
        experienced_mechanics.append(mechanic_key)
    state["experienced_mechanics"] = experienced_mechanics
    experienced_by_monster = dict(state.get("experienced_mechanics_by_monster") or {})
    monster_experience = list(experienced_by_monster.get(monster_id, []))
    for mechanic_key in mechanic_keys:
        if mechanic_key.endswith(":") or mechanic_key in monster_experience:
            continue
        monster_experience.append(mechanic_key)
    experienced_by_monster[monster_id] = monster_experience
    state["experienced_mechanics_by_monster"] = experienced_by_monster

    if tactic == "醒梦熏香":
        turn["player_statuses"] = {}
        recovered = min(35, max(0, int(turn.get("max_player_hp", 100)) - int(turn.get("player_hp", 0))))
        turn["player_hp"] = int(turn.get("player_hp", 0)) + recovered
        turn["shield"] = max(0, int(turn.get("shield", 0))) + 35
        messages.extend([
            f"🌿 熏香把刺痛和睡意一并赶走：恢复 {recovered} 点血量，获得 35 点护盾。",
            "年年被香气熏得打了个小喷嚏，还是把香炉往你怀里推：“先喘匀再打，本小姐替你盯着！”",
        ])
    else:
        messages.extend(_tick_turn_statuses(turn))

    # 每场一次的伙伴协助只补构筑短板，不直接替玩家完成回合。
    ranch = dict(state.get("ranch_companion") or {})
    if ranch and not turn.get("ranch_companion_used"):
        turn["ranch_companion_used"] = True
        kind = str(ranch.get("kind", ""))
        name = str(ranch.get("name", "牧场伙伴"))
        rank = max(1, min(3, int(ranch.get("training_rank", 1))))
        trait = str(ranch.get("trait", "熟悉气味"))
        if kind == "shield":
            shield_gain = 14 + 4 * rank
            turn["shield"] = int(turn.get("shield", 0)) + shield_gain
            messages.append(f"🐾【{name}·{trait}】贴着你们撑住脚步，获得 {shield_gain} 点护盾。")
        elif kind == "heal":
            turn["ranch_emergency_heal"] = 12 + 3 * rank
            messages.append(f"🌱【{name}·{trait}】没有急着把暖意浪费掉；血量跌低时，它会立刻接住一次。")
        elif kind == "poise":
            poise = 8 + 4 * rank
            turn["enemy_poise"] = max(0, int(turn.get("enemy_poise", 60)) - poise)
            messages.append(f"⛏️【{name}·{trait}】撞出一条细裂，敌方破势减少 {poise}。")
        elif kind == "combo":
            combo = 2 if rank >= 3 else 1
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + combo)
            messages.append(f"🧩【{name}·{trait}】替你们接稳开场，连携增加 {combo} 点。")
        else:
            turn["companion_resist"] = 2 if rank >= 3 else 1
            messages.append(f"💧【{name}·{trait}】守在脚边；危险气息贴过来时，它会主动撞散。")
        if trait == "寂静预警":
            state["companion_intent_preview"] = True
        elif trait == "残星守护":
            turn["shield"] = int(turn.get("shield", 0)) + 8
            turn["companion_part_focus_guard"] = True
            messages.append(
            f"🌠【{name}·残星守护】守在你选中的裂口旁；一次目标攻击被敌人偏开时，"
                "它会把落点撞回去。"
            )
        elif trait == "尾棘破势":
            turn["enemy_poise"] = max(0, int(turn.get("enemy_poise", 60)) - 6)
        elif trait == "回声接拍":
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
        elif trait in {"月粉醒神", "梦触缓冲"}:
            turn["companion_resist"] = max(1, int(turn.get("companion_resist", 0)))
        elif trait == "吞食回收":
            turn["companion_supply_guard"] = True
        elif trait == "影翅错拍":
            turn["companion_repeat_guard"] = True

    greenhouse = dict(state.get("greenhouse_companion") or {})
    if greenhouse and not turn.get("greenhouse_companion_used"):
        turn["greenhouse_companion_used"] = True
        effect = str(greenhouse.get("effect", "resist"))
        name = str(greenhouse.get("name", "温室伙伴"))
        if effect == "shield":
            turn["shield"] = int(turn.get("shield", 0)) + 14
            messages.append(f"🌿【{name}】缩在年年身旁顶住裂隙风，获得 14 点护盾。")
        elif effect == "heal":
            turn["greenhouse_emergency_heal"] = 12
            messages.append(f"🌿【{name}】把温软的微光含在叶尖；等你们真的受伤时，它才会递过来。")
        elif effect == "preview":
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            state["companion_intent_preview"] = True
            messages.append(f"🌿【{name}】先一步盯住敌人的换气，连携增加 1 点。")
        else:
            turn["companion_resist"] = int(turn.get("companion_resist", 0)) + 1
            messages.append(f"🌿【{name}】挤进你们中间；第一次控制会被它替你们抖掉。")

    if int(turn.get("player_hp", 0)) <= 0:
        state["turn_combat"] = turn
        return {"player_defeated": True, "enemy_defeated": False, "round_limit": False, "text": "\n".join(messages)}

    ratio = max(0.35, min(2.25, float(bond_power) / max(1, int(difficulty))))
    strategy_bonus = max(-0.4, min(0.5, float(state.get("strategy_success_bonus", 0.0))))
    equipment_bonus = max(0.0, rift_equipment_success_bonus(combat_user or {}))
    multiplier = max(0.5, 1.0 + strategy_bonus + equipment_bonus)
    statuses = dict(turn.get("player_statuses", {}))
    outgoing = 0
    generated_shield = 0
    poise_damage = 0
    counter_ready = False
    target_attack = False
    equipped = dict((combat_user or {}).get("nian_equipment") or {})
    weapon_name = str(equipped.get("weapon", ""))
    armor_name = str(equipped.get("armor", ""))
    charm_name = str(equipped.get("charm", ""))

    if tactic == "强袭猛攻":
        outgoing = int(round(28 * ratio * multiplier))
        poise_damage = 8
        target_attack = True
        if state.get("battle_chain_name") == "借势反扑":
            outgoing = int(round(outgoing * 1.35))
            messages.append("🐾【连携·借势反扑】刚才守住的力气全压进这一爪，伤害提高 35%！")
        if "困倦" in statuses:
            outgoing = int(round(outgoing * 0.75))
            messages.append("⚠️ 眼皮还在打架，强袭伤害降低 25%")
    elif tactic == "稳固协防":
        outgoing = max(3, int(round(4 * ratio)))
        poise_damage = 6
        generated_shield = max(14, int(round(24 * ratio * multiplier)))
        equipped_armor = (combat_user or {}).get("nian_equipment", {}).get("armor")
        if equipped_armor == "星辰壁垒胸甲 (镜反)":
            generated_shield += 20
            messages.append("✨【星辰壁垒·镜反】倒影替你们多撑起 20 点护盾。")
            _record_named_equipment_trigger(turn, equipped_armor, "镜反护盾", 20, "护盾", "稳固协防")
        elif equipped_armor == "星辰壁垒胸甲":
            generated_shield += 10
            messages.append("✨【星辰壁垒】星光替你们多撑起 10 点护盾。")
            _record_named_equipment_trigger(turn, equipped_armor, "星光护盾", 10, "护盾", "稳固协防")
        guard_bonuses = {
            "恒心守望者胸甲": 4,
            "守护之心围巾·改": 5,
            "不屈壁垒之铠": 8,
            "星绒守护披肩": 7,
            "星辰守护之围巾": 9,
        }
        if armor_name in guard_bonuses:
            generated_shield += guard_bonuses[armor_name]
            messages.append(f"🧵【{armor_name}】沿着守势多收住 {guard_bonuses[armor_name]} 点护盾。")
            _record_named_equipment_trigger(
                turn, armor_name, "守势护盾", guard_bonuses[armor_name], "护盾", "稳固协防",
            )
        if armor_name == "深渊筹码":
            generated_shield = int(round(generated_shield * 1.25))
            messages.append("🎲【深渊筹码】黑色筹码翻到正面，护盾提高 25%。")
            _record_named_equipment_trigger(turn, armor_name, "护盾增幅", 25, "%", "稳固协防")
        if state.get("battle_chain_name") == "扑完就收爪":
            generated_shield = int(round(generated_shield * 1.35))
            messages.append("🐾【连携·扑完就收爪】年年借着退势把你护住，护盾提高 35%！")
    elif tactic == "观察弱点":
        outgoing = max(4, int(round(6 * ratio)))
        poise_damage = 18
        if observation_success:
            state["turn_insight_multiplier"] = 1.8
            messages.append("👁️【看破】下一次强袭会沿着弱点发挥 180% 力量。")
            if charm_name == "两仪裁定":
                poise_damage += 8
                messages.append("☯️【两仪裁定】两面镜光夹住换气，额外削去 8 点破势。")
                _record_named_equipment_trigger(turn, charm_name, "观察破势", 8, "破势", "观察成功")
        else:
            if armor_name == "凝望终点":
                generated_shield += 16
                messages.append("🔭【凝望终点】没有看见答案，透明衣摆先替你们撑起 16 点护盾。")
                _record_named_equipment_trigger(turn, armor_name, "落空护盾", 16, "护盾", "观察失败")
            elif charm_name == "梦境棱镜":
                generated_shield += 8
                messages.append("🔷【梦境棱镜】落空的视线折成 8 点护盾，没有白白散掉。")
                _record_named_equipment_trigger(turn, charm_name, "落空护盾", 8, "护盾", "观察失败")
            if charm_name == "两仪裁定":
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
                messages.append("☯️【两仪裁定】错误被另一面镜子接住，保留 1 点连携。")
                _record_named_equipment_trigger(turn, charm_name, "保留连携", 1, "连携", "观察失败")
    elif tactic == "破位战技":
        outgoing = max(18, int(round(40 * ratio * multiplier)))
        poise_damage = 30
        target_attack = True
        turn.setdefault("skill_cooldowns", {})["破位战技"] = 2
        art_cost = _battle_art_cost("破位战技", turn, combat_user)
        turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - art_cost)
        if str((combat_user or {}).get("nian_equipment", {}).get("weapon", "")) == "禁忌解封之爪":
            turn["seal_needle_used"] = True
        weapon = str((combat_user or {}).get("nian_equipment", {}).get("weapon") or "你们的武器")
        if (combat_user or {}).get("nian_equipment", {}).get("weapon"):
            outgoing = int(round(outgoing * 1.15))
            messages.append("🗡️ 武器的锋路与攻坚战技咬合，目标伤害额外提高 15%。")
        messages.append(f"🗡️【攻坚战技·{weapon}】力量全部压向选定目标。")
        if state.get("battle_art_component") == "战技组件·裂口追猎":
            poise_damage += 8
            messages.append("🧩【裂口追猎】组件咬住目标震颤，额外削去 8 点破势。")
    elif tactic == "反击战技":
        outgoing = max(4, int(round(6 * ratio)))
        generated_shield = max(22, int(round(32 * ratio * multiplier)))
        poise_damage = 18
        counter_ready = True
        if (combat_user or {}).get("nian_equipment", {}).get("armor"):
            generated_shield = int(round(generated_shield * 1.15))
            turn["armor_counter_bonus"] = True
            messages.append("🛡️ 护甲稳住反击支点，本回合护盾提高 15%。")
        turn.setdefault("skill_cooldowns", {})["反击战技"] = 2
        turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - _battle_art_cost("反击战技", turn, combat_user))
        messages.append("🛡️【反击战技】护甲先接招，剩下的力气会沿原路还回去。")
    elif tactic == "净律战技":
        player_statuses = dict(turn.get("player_statuses", {}))
        remove_limit = 2 if (combat_user or {}).get("nian_equipment", {}).get("charm") else 1
        removed_statuses = list(player_statuses)[:remove_limit]
        if removed_statuses:
            for removed in removed_statuses:
                player_statuses.pop(removed, None)
            turn["player_statuses"] = player_statuses
            messages.append(f"💠【净律战技】饰品的光把【{'、'.join(removed_statuses)}】从身上剥了下来。")
            if charm_name == "无名神之泪":
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
                turn["companion_resist"] = int(turn.get("companion_resist", 0)) + 1
                messages.append("💧【无名神之泪】异状真正消失后，泪光归还 1 点连携，并留下一层抵抗。")
                _record_named_equipment_trigger(turn, charm_name, "净律回响", 1, "连携", "净律清除异状")
        else:
            generated_shield = 12
            messages.append("💠【净律战技】没有异常可清，余光凝成 12 点护盾。")
        exposure_removed = min(2, max(0, int(turn.get("exposure", 0))))
        if exposure_removed:
            turn["exposure"] = max(0, int(turn.get("exposure", 0)) - exposure_removed)
            messages.append(f"💠 净律的余光抚平了 {exposure_removed} 层破绽。")
        poise_damage = 18 if (combat_user or {}).get("nian_equipment", {}).get("charm") else 14
        turn.setdefault("skill_cooldowns", {})["净律战技"] = 2
        turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - _battle_art_cost("净律战技", turn, combat_user))
        if state.get("battle_art_component") == "战技组件·醒律香匣":
            turn["companion_resist"] = int(turn.get("companion_resist", 0)) + 1
            messages.append("🧩【醒律香匣】余香没有立刻散掉，还能替下一次控制挡一下。")
    elif tactic == "羁绊连携":
        turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - 3)
        outgoing = max(18, int(round(42 * ratio * multiplier)))
        generated_shield = 18 if role == "稳固协防" else 0
        poise_damage = 30
        target_attack = bool(_active_turn_parts(state))
        messages.append("✨【羁绊连携】三拍呼吸终于重叠，年年的金色尾影沿着你选的空当一口气扑到底！")
    elif tactic == "裂晶破甲楔":
        outgoing = 60
        poise_damage = 30
        target_attack = True
        turn["supply_used"] = True
        messages.append("🔩 破甲楔沿着裂口整个钉了进去，60 点力量没有被外壳弹开。")

    if not skipped_turn:
        if "束缚" in statuses and role == "强袭猛攻":
            outgoing = int(round(outgoing * 0.78))
            messages.append("⚠️ 束缚拖住脚步，本回合进攻伤害降低 22%")
        if "迟缓" in statuses:
            outgoing = int(round(outgoing * 0.88))
            generated_shield = int(round(generated_shield * 0.88))
            messages.append("⚠️ 迟缓让动作晚了半拍，本回合战力发挥降低 12%")
        if "失衡" in statuses and generated_shield:
            generated_shield = int(round(generated_shield * 0.70))
            messages.append("⚠️ 脚步失衡，本回合护盾降低 30%")

    previous_role_for_mechanics = str(turn.get("last_player_role", ""))
    if actual_tactic in {"强袭猛攻", "稳固协防", "观察弱点"}:
        rotation = list(turn.get("equipment_rotation", []))
        if not rotation or rotation[-1] != actual_tactic:
            rotation.append(actual_tactic)
        turn["equipment_rotation"] = rotation[-3:]
        completed_rotation = len(set(rotation[-3:])) == 3
        if charm_name == "神谕" and completed_rotation:
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            messages.append("🔷【神谕】三条不同的路都被棱镜记住，连携增加 1 点。")
            _record_named_equipment_trigger(turn, charm_name, "轮转连携", 1, "连携", "三种基础战术各用一次")
        if armor_name == "背誓君王战铠" and completed_rotation:
            for art_name in turn.get("skill_cooldowns", {}):
                turn["skill_cooldowns"][art_name] = max(0, int(turn["skill_cooldowns"][art_name]) - 1)
            messages.append("👑【背誓君王战铠】三种基础战术各走过一次，战技冷却推进 1 回合。")
            _record_named_equipment_trigger(turn, armor_name, "战技回转", 1, "回合", "三种基础战术各用一次")
        if charm_name == "不眠者" and completed_rotation:
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            for art_name in turn.get("skill_cooldowns", {}):
                turn["skill_cooldowns"][art_name] = max(0, int(turn["skill_cooldowns"][art_name]) - 1)
            messages.append("🧭【不眠者】三根探针终于停下：连携增加 1 点，战技冷却推进 1 回合。")
            _record_named_equipment_trigger(turn, charm_name, "连携与回转", 1, "连携", "三种基础战术各用一次")
        unification_trait = dict(EQUIPMENT_TACTICAL_TRAITS.get(armor_name, {}))
        if (
            armor_name == "万法归一之袍"
            and str(unification_trait.get("kind", "")) == "three_tactic_mastery"
            and completed_rotation
        ):
            trait = unification_trait
            turn["combo_points"] = min(
                3,
                int(turn.get("combo_points", 0)) + max(0, int(trait.get("combo", 1))),
            )
            cooldown_step = max(0, int(trait.get("cooldown", 1)))
            for art_name in turn.get("skill_cooldowns", {}):
                turn["skill_cooldowns"][art_name] = max(
                    0, int(turn["skill_cooldowns"][art_name]) - cooldown_step
                )
            _record_equipment_trigger(turn, "armor")
            messages.append("🌌【万法归一】三种应对在衣摆上合成一圈：连携增加 1 点，战技冷却推进 1 回合。")
        if completed_rotation:
            # 多件轮转信物可以在同一轮同时响应，结算完再共同清空记录。
            turn["equipment_rotation"] = []
    # 完整回合必须真正处理怪物机制；已经打熟的低层普通怪另有严格门槛的
    # “熟路速战”，不能再让 1.5 倍羁绊顺便关闭首领与深层怪物的独特规则。
    mastery_bypass = False
    if not skipped_turn and monster_id == "scribe_of_fate" and str(turn.get("fate_written_role", "")) == role and not mastery_bypass:
        outgoing = int(round(outgoing * 0.60))
        generated_shield = int(round(generated_shield * 0.75))
        messages.append("📜【宿命已写】同一种行动再次落下，墨迹提前封住了大半力量。")
    if not skipped_turn and monster_id == "the_unwritten_god" and str(turn.get("erased_role", "")) == role and not mastery_bypass:
        outgoing = 0
        generated_shield = int(round(generated_shield * 0.50))
        turn.pop("erased_role", None)
        messages.append("⬜【行动被删去】这一招找不到落点，只剩一半守势还能贴住你们。")

    player_speed, enemy_speed, player_first = _combat_initiative(
        combat_user or {}, actual_tactic, intent, state
    )
    if skipped_turn:
        player_first = False
    order_telemetry = dict(state.get("combat_telemetry") or {})
    order_key = "player_first_rounds" if player_first else "enemy_first_rounds"
    order_telemetry[order_key] = int(order_telemetry.get(order_key, 0)) + 1
    state["combat_telemetry"] = order_telemetry
    if not skipped_turn:
        messages.append(
            f"⏱️【行动顺序】{'你们先手' if player_first else '敌人先手'}"
            f"（{player_speed} 对 {enemy_speed}）"
        )
    adaptive_now = dict(turn.get("adaptive_rule") or {})
    if (
        str(adaptive_now.get("kind", "")) == "null_horizon"
        and not player_first
        and role != "稳固协防"
        and not mastery_bypass
    ):
        outgoing = int(round(outgoing * 0.55))
        poise_damage = int(round(poise_damage * 0.55))
        messages.append("⬛ 虚无先一步合拢，落在后面的伤害与破势只剩 55%；协防不会被它吞掉。")

    chosen_target = _find_turn_part(state, target) if target else None
    chosen_resolution = (
        _target_resolution_rule(monster_id, chosen_target)
        if chosen_target else {}
    )
    if (
        chosen_resolution
        and actual_tactic in {
            "强袭猛攻", "稳固协防", "观察弱点", "破位战技",
            "反击战技", "净律战技", "羁绊连携",
        }
    ):
        target_attack = True
    target_part = _find_turn_part(state, target) if target_attack else None
    external_target = bool(target_part and not target_part.get("core"))
    if target_attack and external_target:
        if actual_tactic == "破位战技":
            outgoing = int(round(outgoing * 1.35))
            messages.append("🗡️【攻坚专精】战技咬住外侧目标，目标伤害提高 35%。")
        part_multipliers = {
            "净化的猫爪刃": 1.10,
            "净化的猫爪刃 (地狱火)": 1.12,
            "寻根": 1.30,
        }
        if weapon_name in part_multipliers:
            outgoing = int(round(outgoing * part_multipliers[weapon_name]))
            messages.append(f"🗡️【{weapon_name}】沿着外侧目标的薄弱处追深了伤口。")
            _record_named_equipment_trigger(
                turn, weapon_name, "目标伤害增幅",
                int(round((part_multipliers[weapon_name] - 1.0) * 100)), "%", "攻击外侧目标",
            )
        if weapon_name == "绯红警戒" and player_first:
            outgoing = int(round(outgoing * 1.25))
            poise_damage += 6
            messages.append("⚡【绯红警戒】红光先一步落在外侧目标，伤害提高 25%，额外削去 6 点破势。")
            _record_named_equipment_trigger(turn, weapon_name, "先手攻坚", 6, "破势", "先手攻击外侧目标")
        exposed_target = str(turn.get("hunt_exposed_target", ""))
        if charm_name == "奇美拉的视线" and exposed_target == str(target_part.get("key", "")):
            outgoing = int(round(outgoing * 1.20))
            poise_damage += 8
            turn.pop("hunt_exposed_target", None)
            messages.append("🐲【奇美拉的视线】追中兽瞳盯住的目标，伤害提高 20%，额外削去 8 点破势。")
            _record_named_equipment_trigger(turn, charm_name, "追猎标记", 8, "破势", "命中标记目标")
        if armor_name == "万象镜界":
            current_key = str(target_part.get("key", ""))
            if current_key and current_key != str(turn.get("mirror_marked_part", "")):
                generated_shield += 10
                turn["mirror_marked_part"] = current_key
                messages.append("🪞【万象镜界】一面新的镜子映出伤口，撑起 10 点护盾。")
                _record_named_equipment_trigger(turn, armor_name, "映伤成盾", 10, "护盾", "首次攻击新目标")

    if skipped_turn:
        adaptive_now = dict(turn.get("adaptive_rule") or {})
        adaptive_now["incoming_multiplier"] = 1.0
        adaptive_now["incoming_flat"] = 0
        turn["adaptive_rule"] = adaptive_now
    else:
        adaptive_outgoing_before = outgoing
        outgoing, generated_shield, poise_damage, adaptive_messages = _apply_adaptive_player_rule(
            monster_id, actual_tactic, role, target_part, state, turn,
            outgoing, generated_shield, poise_damage,
            observation_success=observation_success,
        )
        messages.extend(adaptive_messages)
        if (
            target_part and not target_part.get("core")
            and outgoing < adaptive_outgoing_before
            and turn.pop("companion_part_focus_guard", False)
        ):
            outgoing = adaptive_outgoing_before
            companion_name = str(dict(state.get("ranch_companion") or {}).get("name", "牧场伙伴"))
            messages.append(
                f"🌠【{companion_name}·护住落点】敌人刚把攻击带偏，小家伙就一头撞回裂口；"
                "这次目标伤害没有被压低。"
            )

    insight_multiplier = 1.0
    if tactic == "强袭猛攻" and not skipped_turn:
        insight_multiplier = float(state.pop("turn_insight_multiplier", 1.0))
    if tactic == "强袭猛攻" and insight_multiplier > 1.0:
        outgoing = int(round(outgoing * insight_multiplier))
        messages.append("✨ 你和年年的呼吸撞在一起，会心一爪把看破的缝隙彻底撕开！")
        if weapon_name == "破晓之痕":
            poise_damage += 10
            if external_target:
                outgoing = int(round(outgoing * 1.15))
            messages.append("🌅【破晓之痕】晨曦照进真正看见的弱点，额外削去 10 点破势。")
            _record_named_equipment_trigger(turn, weapon_name, "看破追击", 10, "破势", "看破后猛攻")

    correct = counter_matched
    if correct:
        if actual_tactic == "羁绊连携":
            outgoing = int(round(outgoing * 1.20))
        elif role == "强袭猛攻":
            outgoing = int(round(outgoing * 1.60))
        # 连携技已经把三点节拍一次用尽，不能因为“方向正确”立刻自返一点；
        # 破势、部位破坏和装备联动仍可在这一拍重新接回节拍。
        correct_combo_gain = 0 if actual_tactic == "羁绊连携" else 1
        turn["combo_points"] = min(
            3, int(turn.get("combo_points", 0)) + correct_combo_gain
        )
        if weapon_name == "烬星裁决" and role == "强袭猛攻":
            outgoing = int(round(outgoing * 1.18))
            messages.append("🔥【烬星裁决】抓准空当的星火贴着伤口烧开，猛攻伤害提高 18%。")
            _record_named_equipment_trigger(turn, weapon_name, "正确猛攻", 18, "%", "猛攻接住敌方动作")
        if weapon_name == "誓约胜利之剑" and bond_power < difficulty:
            outgoing = int(round(outgoing * 1.15))
            messages.append("⚔️【誓约胜利】越是逆风，剑光越贴紧你们；本次伤害提高 15%。")
            _record_named_equipment_trigger(turn, weapon_name, "逆风增伤", 15, "%", "羁绊低于敌方难度")
            if not turn.get("vow_first_correct_used"):
                turn["vow_first_correct_used"] = True
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
                messages.append("✨ 金光接住第一次正确应对，连携再增加 1 点。")
        if role == "稳固协防" and int(turn.get("exposure", 0)) > 0:
            turn["exposure"] = max(0, int(turn.get("exposure", 0)) - 1)
            messages.append("🛡️ 年年借着守势把你拽回身边，抹平了 1 层破绽。")
        messages.append(
            f"✅ 你们接住了【{intent_data['name']}】，这一招正中空当"
            + ("；连携增加 1 点。" if correct_combo_gain else "。")
        )
    elif role in {"强袭猛攻", "稳固协防", "观察弱点"}:
        if role == "强袭猛攻":
            wrong_assault_factor = 0.35 / max(1.0, ratio)
            outgoing = int(round(outgoing * wrong_assault_factor))
            messages.append("⚠️ 猛攻撞错了时机，蛮力全擦着空当滑走，退路也整个露了出来。")
        elif role == "观察弱点":
            outgoing = int(round(outgoing * 0.50))
        turn["exposure"] = min(3, int(turn.get("exposure", 0)) + 1)
        turn["combo_points"] = 0
        if role == "稳固协防":
            turn["enemy_momentum_next"] = min(
                2, int(turn.get("enemy_momentum_next", 0)) + 1
            )
            messages.append("⚠️ 防线立得太早，敌人趁空当把下一招重新蓄紧了。")

    # 力量、先手和护盾类信物的条件效果
    # 联动。旧开场护盾、先手、成功率、失败免罚与专属首领装备效果均保留。
    weapon_trait = dict(EQUIPMENT_TACTICAL_TRAITS.get(weapon_name, {}))
    armor_trait = dict(EQUIPMENT_TACTICAL_TRAITS.get(armor_name, {}))
    charm_trait = dict(EQUIPMENT_TACTICAL_TRAITS.get(charm_name, {}))
    phase_key = str(max(1, int(turn.get("boss_phase", 1))))
    if correct:
        armor_kind = str(armor_trait.get("kind", ""))
        if (
            armor_kind == "first_correct_guard_shield"
            and role == "稳固协防"
            and not turn.get("guardian_scarf_used")
        ):
            turn["guardian_scarf_used"] = True
            gained = max(0, int(armor_trait.get("shield", 4)))
            generated_shield += gained
            _record_equipment_trigger(turn, "armor")
            messages.append(f"🧣【守护之心】第一次正确协防把 {gained} 点散光重新拢成护盾。")
        elif (
            armor_kind == "empty_guard_shield"
            and role == "稳固协防"
            and int(turn.get("shield", 0)) <= 0
        ):
            gained = max(0, int(armor_trait.get("shield", 6)))
            generated_shield += gained
            _record_equipment_trigger(turn, "armor")
            messages.append(f"🛡️【恒心守望】没有余盾也没有后退，额外撑起 {gained} 点护盾。")
        elif (
            armor_kind == "first_player_first_poise"
            and player_first
            and not turn.get("shadow_opening_used")
        ):
            turn["shadow_opening_used"] = True
            gained = max(0, int(armor_trait.get("poise", 6)))
            poise_damage += gained
            _record_equipment_trigger(turn, "armor")
            messages.append(f"🌑【幽影先步】抢先贴进影子，额外削去 {gained} 点破势。")
        elif (
            armor_kind == "agile_rotation_shield"
            and player_first
            and previous_role_for_mechanics
            and previous_role_for_mechanics != role
        ):
            gained = max(0, int(armor_trait.get("shield", 5)))
            generated_shield += gained
            _record_equipment_trigger(turn, "armor")
            messages.append(f"🐾【灵猫换步】换了落脚方向，留下 {gained} 点护盾。")
        elif (
            armor_kind == "late_observation_guard"
            and role == "观察弱点"
            and not player_first
            and not turn.get("void_walk_used")
        ):
            turn["void_walk_used"] = True
            turn["void_walk_reduction"] = max(
                0.0, min(0.80, float(armor_trait.get("reduction", 0.20)))
            )
            _record_equipment_trigger(turn, "armor")
            messages.append("🌌【虚空漫步】虽然慢了一拍，衣摆已经替你们错开一部分冲击。")
        elif (
            armor_kind == "first_strike_assault"
            and role == "强袭猛攻"
            and player_first
            and not turn.get("instant_shadow_used")
        ):
            turn["instant_shadow_used"] = True
            bonus = max(0.0, float(armor_trait.get("damage", 0.15)))
            outgoing = int(round(outgoing * (1.0 + bonus)))
            _record_equipment_trigger(turn, "armor")
            messages.append(f"⚡【瞬影奇袭】第一次先手猛攻的伤害提高 {int(round(bonus * 100))}%。")
        elif (
            armor_kind == "danger_guard_shield"
            and role == "稳固协防"
            and int(turn.get("player_hp", 0)) * 10 <= int(turn.get("max_player_hp", 100)) * 7
            and not turn.get("star_scarf_used")
        ):
            turn["star_scarf_used"] = True
            gained = max(0, int(armor_trait.get("shield", 12)))
            generated_shield += gained
            _record_equipment_trigger(turn, "armor")
            messages.append(f"✨【星辰围巾】低落的星光重新围紧，额外撑起 {gained} 点护盾。")
        elif (
            armor_kind == "danger_guard_heal"
            and role == "稳固协防"
            and int(turn.get("player_hp", 0)) * 2 <= int(turn.get("max_player_hp", 100))
            and not turn.get("dragon_heart_used")
        ):
            turn["dragon_heart_used"] = True
            heal_cap = max(0, int(armor_trait.get("heal", 10)))
            healed = min(
                heal_cap,
                max(0, int(turn.get("max_player_hp", 100)) - int(turn.get("player_hp", 0))),
            )
            turn["player_hp"] = int(turn.get("player_hp", 0)) + healed
            _record_equipment_trigger(turn, "armor")
            messages.append(f"🐉【不朽龙心】正确守住危险的一拍，恢复 {healed} 点生命。")

        weapon_kind = str(weapon_trait.get("kind", ""))
        if (
            weapon_kind == "alternating_assault_poise"
            and role == "强袭猛攻"
            and previous_role_for_mechanics
            and previous_role_for_mechanics != role
        ):
            gained = max(0, int(weapon_trait.get("poise", 10)))
            poise_damage += gained
            _record_equipment_trigger(turn, "weapon")
            messages.append(f"⚡【神罚换势】从另一条路折回猛攻，额外削去 {gained} 点破势。")
        elif weapon_kind == "phase_rewrite" and role == "强袭猛攻":
            seen_phases = set(str(value) for value in turn.get("genesis_rewrite_phases", []))
            if phase_key not in seen_phases:
                seen_phases.add(phase_key)
                turn["genesis_rewrite_phases"] = sorted(seen_phases)
                rewrite_damage = max(
                    max(0, int(weapon_trait.get("minimum", 10))),
                    int(round(int(turn.get("max_enemy_hp", 100)) * max(0.0, float(weapon_trait.get("damage_ratio", 0.05))))),
                )
                outgoing += rewrite_damage
                _record_equipment_trigger(turn, "weapon")
                messages.append(f"🌠【创世纪】这一阶段第一次正确进攻，重写 {rewrite_damage} 点生命。")

        charm_kind = str(charm_trait.get("kind", ""))
        if (
            charm_kind == "phase_insight"
            and actual_tactic == "观察弱点"
            and observation_success
        ):
            seen_phases = set(str(value) for value in turn.get("truth_insight_phases", []))
            if phase_key not in seen_phases:
                seen_phases.add(phase_key)
                turn["truth_insight_phases"] = sorted(seen_phases)
                gained_poise = max(0, int(charm_trait.get("poise", 0)))
                gained_combo = max(0, int(charm_trait.get("combo", 0)))
                poise_damage += gained_poise
                turn["combo_points"] = min(
                    3, int(turn.get("combo_points", 0)) + gained_combo
                )
                _record_equipment_trigger(turn, "charm")
                messages.append(
                    f"👁️【真理照见】额外削去 {gained_poise} 点破势"
                    + (f"，连携增加 {gained_combo} 点。" if gained_combo else "。")
                )
        if charm_kind == "danger_combo_guard":
            if (
                int(turn.get("player_hp", 0)) * 2 <= int(turn.get("max_player_hp", 100))
                and int(turn.get("combo_points", 0)) >= 3
                and not turn.get("eternal_pact_guard_used")
            ):
                turn["eternal_pact_guard_used"] = True
                combo_cost = max(0, int(charm_trait.get("combo_cost", 1)))
                turn["combo_points"] = max(
                    0, int(turn.get("combo_points", 0)) - combo_cost
                )
                gained = max(0, int(charm_trait.get("shield", 18)))
                generated_shield += gained
                _record_equipment_trigger(turn, "charm")
                messages.append(f"🤝【永恒盟约】交出 {combo_cost} 点连携，撑起 {gained} 点护盾。")

        if armor_kind == "phase_correct_guard":
            seen_phases = set(str(value) for value in turn.get("world_tree_guard_phases", []))
            if phase_key not in seen_phases:
                seen_phases.add(phase_key)
                turn["world_tree_guard_phases"] = sorted(seen_phases)
                gained = max(0, int(armor_trait.get("shield", 10)))
                generated_shield += gained
                _record_equipment_trigger(turn, "armor")
                messages.append(f"🌿【生命法则】这一阶段第一次正确应对，枝叶撑起 {gained} 点护盾。")
    telemetry = dict(state.get("combat_telemetry") or {})
    if skipped_turn:
        telemetry["turn_skips"] = int(telemetry.get("turn_skips", 0)) + 1
    else:
        telemetry.setdefault("actions", []).append(actual_tactic)
        if correct:
            telemetry["correct_actions"] = int(telemetry.get("correct_actions", 0)) + 1
        elif role in {"强袭猛攻", "稳固协防", "观察弱点"}:
            telemetry["wrong_actions"] = int(telemetry.get("wrong_actions", 0)) + 1
            if role == "强袭猛攻":
                telemetry["wrong_assaults"] = int(telemetry.get("wrong_assaults", 0)) + 1
    telemetry["rounds"] = max(int(telemetry.get("rounds", 0)), int(turn.get("round", 1)))
    state["combat_telemetry"] = telemetry

    tactical_kind = str((state.get("tactical_state") or {}).get("kind", ""))
    mechanic_complete = bool(tactical_outcome.get("complete") and tactical_kind != "intent")
    if mechanic_complete:
        state["turn_mechanic_complete"] = True
        outgoing = int(round(outgoing * 1.25))
    if outgoing > 0 and actual_tactic not in {"裂晶破甲楔", "醒梦熏香"}:
        outgoing = int(round(
            outgoing * max(0.94, min(1.06, float(turn.get("damage_cadence", 1.0))))
        ))
    if overtime_round and outgoing > 0:
        # 宽限回合不是白送两轮：玩家获得最后一搏的伤害，敌方同时获得
        # 更高速度与更强反击。这样临界战力仍有险胜窗口，而非到点瞬间判负。
        outgoing = int(round(outgoing * (1.0 + 0.10 * overtime_round)))

    rahmu_break_bonus = 0
    if (
        charm_name == "拉赫姆的残破核心"
        and not turn.get("rahmu_break_used")
        and int(turn.get("enemy_poise", 0)) > 0
        and int(turn.get("enemy_poise", 0)) - max(0, poise_damage) <= 0
    ):
        rahmu_break_bonus = max(12, int(round(int(turn.get("max_enemy_hp", 100)) * 0.12)))
        outgoing += rahmu_break_bonus
        turn["rahmu_break_used"] = True

    body_damage = outgoing
    target_messages: list[str] = []
    if target_attack and _active_turn_parts(state):
        body_damage, target_messages = _damage_turn_target(
            monster_id, state, turn, target, outgoing,
            ignore_protection=tactic == "裂晶破甲楔",
            action=actual_tactic, role=role, correct=correct,
        )

    turn["enemy_poise"] = max(0, int(turn.get("enemy_poise", 60)) - max(0, poise_damage))
    poise_broken = int(turn.get("enemy_poise", 0)) <= 0
    if poise_broken:
        turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
        messages.append(
            "⚡【破势】蓄力被整段截断！"
            + ("敌人这一回合来不及反击，" if player_first else "敌人的动作已经先落下，但下一拍会被打乱，")
            + "连携增加 1 点。"
        )
        if monster_id == "oblivion_reaper":
            turn["execution_mark"] = 3
        if rahmu_break_bonus:
            messages.append(f"🌑【终焉吞噬】核心咬住破势的裂口，追加 {rahmu_break_bonus} 点伤害。")
            _record_named_equipment_trigger(turn, charm_name, "破势追伤", rahmu_break_bonus, "伤害", "首次打破架势")

    turn["enemy_hp"] = max(0, int(turn.get("enemy_hp", 0)) - max(0, body_damage))
    phase_messages = _apply_boss_phase_gate(monster_id, state, turn)
    _sync_core_turn_part(monster_id, state, turn)
    if target_messages:
        rendered_target_messages = []
        for target_message in target_messages:
            if target_message.startswith("💥【") and "】承受 " in target_message:
                compact_target = (
                    target_message.replace("💥【", "🎯【", 1)
                    .replace("】承受 ", "】-", 1)
                    .replace(" 点伤害", "", 1)
                )
                if target_part and not target_part.get("core") and body_damage:
                    compact_target += f"｜冲击波及本体 -{body_damage}"
                rendered_target_messages.append(compact_target)
            else:
                rendered_target_messages.append(target_message)
        messages.extend(rendered_target_messages)
    elif body_damage:
        messages.append(f"💢 敌人 -{body_damage}")
    messages.extend(phase_messages)

    if generated_shield:
        turn["shield"] = max(0, int(turn.get("shield", 0))) + generated_shield
        messages.append(f"🛡️ 年年把尾巴绕到你腕上，撑起 {generated_shield} 点护盾。")

    base_incoming = max(0, int(intent_data.get("damage", {"assault": 28, "guard": 15, "conceal": 21}.get(intent, 21))))
    inverse_ratio = max(0.60, min(1.80, float(difficulty) / max(1, int(bond_power))))
    phase_pressure = 1.0 + 0.12 * max(0, int(turn.get("boss_phase", 1)) - 1)
    overtime_pressure = 1.0 + 0.30 * overtime_round
    enemy_pressure = max(0.50, float(turn.get("enemy_pressure", 1.0)))
    stored_momentum = max(0, int(turn.pop("enemy_momentum", 0)))
    incoming = int(round(
        base_incoming * inverse_ratio * enemy_pressure * phase_pressure * overtime_pressure
        * (1.0 + 0.25 * stored_momentum)
    ))
    if correct:
        counter_reduction = {
            "稳固协防": 0.30,
            "观察弱点": 0.60,
            "强袭猛攻": 0.65,
        }.get(role, 0.55)
        incoming = int(round(incoming * counter_reduction))
    elif role == "强袭猛攻":
        incoming = int(round(incoming * 1.50))
    elif role == "观察弱点":
        incoming = int(round(incoming * 1.20))
    elif role == "稳固协防":
        incoming = int(round(incoming * 1.05))
    if not correct and role in {"强袭猛攻", "稳固协防", "观察弱点"}:
        incoming = int(round(
            incoming * (1.0 + 0.15 * max(0, int(turn.get("exposure", 0))))
        ))
        if charm_name == "归途长明灯" and not turn.get("homeward_guard_used"):
            turn["homeward_guard_used"] = True
            incoming = int(round(incoming * 0.60))
            turn["exposure"] = max(0, int(turn.get("exposure", 0)) - 1)
            messages.append("🏮【归途】灯火替第一次走错的脚步照回退路：反击降低 40%，破绽减少 1 层。")
            _record_named_equipment_trigger(turn, charm_name, "归途减伤", 40, "%", "首次错误应对")
    if mechanic_complete:
        incoming = int(round(incoming * 0.70))
    incoming = int(round(incoming * max(0.50, min(1.50, float(state.get("strategy_penalty_multiplier", 1.0))))))
    turn["enemy_momentum"] = max(0, int(turn.pop("enemy_momentum_next", 0)))

    active_keys = {part["key"] for part in _active_turn_parts(state)}
    available_after_break = _available_enemy_intents(monster_id, list(turn.get("parts", [])), turn)
    if player_first and intent not in available_after_break:
        incoming = 0
        poise_broken = True
        messages.append("🎯 支撑这一招的目标已经失效；这一击没能落下来。")
    if monster_id == "crystalline_scorpion" and intent == "assault":
        claw_count = len(active_keys & {"left_claw", "right_claw"})
        incoming = int(round(incoming * (0.72 + 0.14 * claw_count)))
    if monster_id == "sands_of_time_wyrm" and intent == "sand_bite" and "jaw" not in active_keys:
        incoming = int(round(incoming * 0.65))

    enemy_interrupted = bool(
        player_first and (poise_broken or int(turn.get("enemy_hp", 0)) <= 0)
    )
    if poise_broken and charm_name == "命运的休止符" and not turn.get("rest_mark_used"):
        turn["rest_mark_used"] = True
        enemy_interrupted = True
        messages.append("🎼【休止】这一拍突然静了下来，敌人的反击没能落下。")
        _record_named_equipment_trigger(turn, charm_name, "破势休止", 1, "次", "首次打破架势")

    previous_role = str(turn.get("last_player_role", ""))
    repeat_protected = bool(
        previous_role == role and turn.pop("companion_repeat_guard", False)
    )
    if repeat_protected:
        messages.append("🦋【影翅错拍】伙伴故意慢了半拍，敌人第一次追着重复动作扑来时抓了个空。")
    if (
        monster_id == "echoing_pixie"
        and previous_role == role
        and not repeat_protected
        and str(dict(turn.get("adaptive_rule") or {}).get("kind", "")) != "echo_choir"
    ):
        incoming += 10
        turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - 1)
        messages.append("🔊 重复动作被回声叠了回来：反击增加 10，连携散掉 1 点。")
    if monster_id == "mirror_realm_phantom" and previous_role == role and not repeat_protected and active_keys & {"left_mirror", "right_mirror"}:
        incoming += 12
        messages.append("🪞 镜像照抄了上一招，额外反射 12 点伤害。")
    if (
        monster_id == "moonshadow_moth"
        and previous_role == role
        and not repeat_protected
        and active_keys & {"left_wing", "right_wing"}
        and not mastery_bypass
        and str(dict(turn.get("adaptive_rule") or {}).get("kind", "")) != "shadow_replay"
    ):
        incoming += 14
        turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - 1)
        messages.append("🦋【魂影复写】蝶群照着上一种行动夹了回来，反击增加 14，连携散掉 1 点。")

    if monster_id == "gluttonous_slime" and intent == "slime_devour" and not correct and "maw" in active_keys:
        if state.get("battle_supply") and not turn.get("supply_used"):
            if turn.pop("companion_supply_guard", False):
                messages.append("🐾【吞食回收】伙伴一口叼住袋角，把差点被吞掉的补给拖了回来。")
            else:
                turn["slime_supply_swallowed"] = True
                messages.append("🫧【补给被裹住】史莱姆把补给卷进腹核；击破腹核前无法使用。")
    if monster_id == "gluttonous_slime" and intent == "slime_digest" and turn.get("slime_supply_swallowed") and "belly" in active_keys and not enemy_interrupted:
        healed = min(10, max(0, int(turn.get("max_enemy_hp", 100)) - int(turn.get("enemy_hp", 0))))
        turn["enemy_hp"] = int(turn.get("enemy_hp", 0)) + healed
        _sync_core_turn_part(monster_id, state, turn)
        messages.append(f"🫧 腹核继续消化裹住的东西，史莱姆恢复 {healed} 点血量。")

    if monster_id == "chaos_lullaby" and not mastery_bypass:
        drowsiness = max(0, int(turn.get("drowsiness", 0)))
        if correct:
            drowsiness = max(0, drowsiness - 1)
        else:
            drowsiness += 1
        if (
            previous_role == role
            and not repeat_protected
            and not turn.get("lullaby_repeat_disabled")
        ):
            drowsiness += 1
        if drowsiness >= 3:
            if turn.pop("meal_wake_guard", False):
                drowsiness = 1
                messages.append("🍵【料理·醒神】热气一下托住耷拉的眼皮，这次没有坠进永眠。")
            elif not turn.get("lullaby_sleep_disabled"):
                incoming += 24
                drowsiness = 1
                _add_turn_status(turn, "困倦", turns=2)
                messages.append("🌙【坠入副歌】睡意叠满，歌声额外压下 24 点，并留下困倦。")
            else:
                drowsiness = 2
        turn["drowsiness"] = drowsiness

    if (
        monster_id == "scribe_of_fate"
        and not skipped_turn
        and not turn.get("scribe_quill_broken")
    ):
        if correct and role == "观察弱点":
            turn.pop("fate_written_role", None)
            messages.append("📜 墨尖被看穿，刚写到一半的行动从命页上晕开了。")
        else:
            turn["fate_written_role"] = role
    if (
        monster_id == "the_unwritten_god"
        and intent == "unwritten_erase"
        and not correct
        and not mastery_bypass
        and not skipped_turn
        and not turn.get("unwritten_page_broken")
    ):
        turn["erased_role"] = role
        messages.append("⬜ 纯白光标划过，这一种行动被暂时从下一回合删去了。")
    if not skipped_turn:
        turn["last_player_role"] = role
    if monster_id == "primordial_chimera" and turn.get("first_head_broken"):
        incoming = int(round(incoming * 1.18))

    if monster_id == "spirit_of_the_emerald_ancient" and intent == "regrowth" and "roots" in active_keys and not poise_broken:
        healed = min(int(intent_data.get("heal", 12)), max(0, int(turn.get("max_enemy_hp", 100)) - int(turn.get("enemy_hp", 0))))
        turn["enemy_hp"] = int(turn.get("enemy_hp", 0)) + healed
        _sync_core_turn_part(monster_id, state, turn)
        messages.append(f"🌳 翡翠根须把新皮拉回伤口，敌人恢复 {healed} 点血量。")

    if monster_id == "oblivion_reaper" and not poise_broken:
        mark = max(0, int(turn.get("execution_mark", 3)) - 1)
        if correct and role == "观察弱点":
            mark = min(3, mark + 1)
        if mark <= 0:
            incoming += 35
            mark = 3
            messages.append("☠️【处决】遗忘刻印归零，镰光额外追下 35 点；打断破势或净律应对能重置它。")
        turn["execution_mark"] = mark
    if monster_id == "stardust_siren" and not poise_broken:
        countdown = int(turn.get("song_countdown", 3))
        countdown = min(3, countdown + 1) if correct else countdown - 1
        if countdown <= 0:
            incoming += 28
            countdown = 3
            _add_turn_status(turn, "束缚", turns=1)
            messages.append("🎵【缚星终章】长歌唱完，星线额外勒下 28 点伤害并留下束缚。")
        turn["song_countdown"] = countdown

    incoming, adaptive_incoming_messages = _apply_adaptive_enemy_rule(
        state, turn, incoming, enemy_interrupted=enemy_interrupted,
    )
    messages.extend(adaptive_incoming_messages)
    if monster_id == "king_of_rust" and turn.get("rust_crown_broken"):
        reduced = max(0, incoming - int(round(incoming * 0.85)))
        incoming = int(round(incoming * 0.85))
        if reduced:
            messages.append(f"👑 锈冠已碎，反扑减少 {reduced}。")
    void_reduction = max(
        0.0, min(0.80, float(turn.pop("void_walk_reduction", 0.0)))
    )
    if void_reduction and incoming > 0 and not enemy_interrupted:
        incoming = int(round(incoming * (1.0 - void_reduction)))
        messages.append(f"🌌 虚影错开了 {int(round(void_reduction * 100))}% 的来袭冲击。")

    if enemy_interrupted:
        incoming = 0
        if int(turn.get("enemy_hp", 0)) <= 0:
            messages.append("⚡ 先手一击先一步结束战斗，对方的动作没能落下来。")
    if counter_ready and incoming > 0:
        counter_ratio = 0.65 if turn.pop("armor_counter_bonus", False) else 0.50
        counter_damage = max(8, int(round(incoming * counter_ratio)))
        if weapon_name == "逆流":
            stored_pressure = max(0, int(turn.pop("return_pressure", 0)))
            counter_damage += int(round(stored_pressure * 0.50))
            if stored_pressure:
                messages.append(f"🔨【逆流】把上一次挡住的 {stored_pressure} 点冲击也送了回去。")
                _record_named_equipment_trigger(turn, weapon_name, "返还冲击", int(round(stored_pressure * 0.50)), "伤害", "反击战技")
        turn["enemy_hp"] = max(0, int(turn.get("enemy_hp", 0)) - counter_damage)
        messages.extend(_apply_boss_phase_gate(monster_id, state, turn))
        _sync_core_turn_part(monster_id, state, turn)
        messages.append(f"🛡️【守势反击】护甲把冲力还回去，敌人受到 {counter_damage} 点伤害。")
        if charm_name == "余音":
            cooldowns = dict(turn.get("skill_cooldowns", {}))
            cooldowns["反击战技"] = max(0, int(cooldowns.get("反击战技", 0)) - 1)
            turn["skill_cooldowns"] = cooldowns
            messages.append("🎵【余音】缺少的尾音追上下一拍，反击战技冷却推进 1 回合。")
            _record_named_equipment_trigger(turn, charm_name, "反击回转", 1, "回合", "反击战技生效")

    shield = max(0, int(turn.get("shield", 0)))
    piercing_damage = 0
    if str(intent_data.get("counter")) == "观察弱点" and not correct and not poise_broken:
        incoming += 12
        piercing_damage = int(round(incoming * 0.55))
        messages.append("⚠️ 没有看破的杀意从护盾侧面钻了进来，反击增加 12，且大半冲击绕过护盾。")
    if (
        int(turn.get("exposure", 0)) >= 3
        and incoming > 0 and not enemy_interrupted
    ):
        incoming += 30
        turn["shield"] = 0
        turn["combo_points"] = 0
        turn["exposure"] = 1
        piercing_damage = max(piercing_damage, 30)
        messages.append("💢【破绽追击】连续露出的退路被彻底咬住：护盾散开，额外追来 30 点穿透冲击。")
    absorbable_damage = max(0, incoming - piercing_damage)
    absorbed = min(shield, absorbable_damage)
    shield_after_hit = shield - absorbed
    hp_damage = max(0, piercing_damage + absorbable_damage - absorbed)
    _apply_player_hp_damage(turn, hp_damage)
    if (
        str(armor_trait.get("kind", "")) == "full_block_combo"
        and correct
        and role == "稳固协防"
        and incoming > 0
        and hp_damage == 0
        and not turn.get("unyielding_block_used")
    ):
        turn["unyielding_block_used"] = True
        gained = max(0, int(armor_trait.get("combo", 1)))
        turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + gained)
        _record_equipment_trigger(turn, "armor")
        messages.append(f"🧱【不屈壁垒】整次冲击都停在盾外，连携增加 {gained} 点。")
    if (
        str(armor_trait.get("kind", "")) == "shield_warmth"
        and absorbed >= max(1, int(armor_trait.get("threshold", 12)))
        and not turn.get("star_warmth_used")
    ):
        turn["star_warmth_used"] = True
        heal_cap = max(0, int(armor_trait.get("heal", 8)))
        healed = min(
            heal_cap,
            max(0, int(turn.get("max_player_hp", 100)) - int(turn.get("player_hp", 0))),
        )
        turn["player_hp"] = int(turn.get("player_hp", 0)) + healed
        _record_equipment_trigger(turn, "armor")
        messages.append(f"🧶【星绒回暖】护盾挡住的冲击化开，恢复 {healed} 点生命。")
    retention_ratio = 0.50 if armor_name == "锈心先锋" and player_first else 0.25
    retained_shield = int(round(shield_after_hit * retention_ratio))
    turn["shield"] = retained_shield
    if armor_name == "锈心先锋" and player_first and retained_shield:
        extra_retained = max(0, retained_shield - int(round(shield_after_hit * 0.25)))
        if extra_retained:
            _record_named_equipment_trigger(turn, armor_name, "先手留盾", extra_retained, "护盾", "抢到先手")
    if armor_name == "深渊筹码" and absorbed:
        turn["return_pressure"] = min(60, int(turn.get("return_pressure", 0)) + absorbed)
        messages.append(f"🎲【深渊筹码】筹码记下 {absorbed} 点真正挡住的冲击，留给下一次反击。")
        _record_named_equipment_trigger(turn, armor_name, "储存冲击", absorbed, "冲击", "护盾实际挡伤")
    if incoming > 0:
        enemy_result = (
            f"💥 对方这一击 {incoming}｜护盾挡下 {absorbed}｜生命 -{hp_damage}"
        )
        if retained_shield:
            enemy_result += f"｜余盾 {retained_shield}"
        messages.append(enemy_result)

    status_payload = intent_data.get("status")
    adaptive_suppressed_status = bool(turn.pop("adaptive_suppress_status", False))
    if status_payload and not enemy_interrupted and not correct and not adaptive_suppressed_status:
        status_name, status_turns, status_damage = status_payload
        if int(turn.get("companion_resist", 0)) > 0 and status_damage == 0:
            turn["companion_resist"] = int(turn.get("companion_resist", 0)) - 1
            messages.append(f"🌿 伙伴把【{status_name}】撞散了。")
        else:
            _add_turn_status(turn, str(status_name), turns=int(status_turns), damage=int(status_damage))
            messages.append(f"⚠️【{status_name}】留在了你们身上。")

    if monster_id == "crystalline_scorpion" and intent == "assault" and "tail" in active_keys and not enemy_interrupted and not correct:
        _add_turn_status(turn, "侵蚀", turns=2, damage=7)
        messages.append("⚠️ 尾刺擦过护盾，晶毒化作侵蚀，会在接下来的回合继续扣血。")
    if monster_id in {"moonlit_moth", "moonshadow_moth"} and intent == "conceal" and active_keys & {"left_wing", "right_wing"} and not correct:
        _add_turn_status(turn, "困倦", turns=2)
        messages.append("⚠️ 翼粉钻进眼角；下一次强袭会变轻。")
    tactical = dict(state.get("tactical_state") or {})
    if monster_id == "crystalline_cactoid" and role == "强袭猛攻" and int(tactical.get("spines", 0)) > 0:
        _add_turn_status(turn, "流血", turns=2, damage=5)
        messages.append("⚠️ 晶刺弹回来了，流血还会再疼一回合。")
    if monster_id == "obsidian_golem" and role == "强袭猛攻" and tactical.get("armor"):
        _add_turn_status(turn, "失衡", turns=1)
        messages.append("⚠️ 石甲反震让脚步失衡，下一次协防会少一些护盾。")

    if state.get("battle_art_component") == "战技组件·回响护片" and actual_tactic == "反击战技":
        kept = max(0, int(round(int(turn.get("shield", 0)) * 0.35)))
        turn["shield"] = int(turn.get("shield", 0)) + kept
        if kept:
            messages.append(f"🧩【回响护片】散开的盾光又收回来 {kept} 点。")

    if (
        weapon_name == "梦碎的摇篮曲"
        and not turn.get("lullaby_blade_used")
        and actual_tactic == "强袭猛攻"
        and int(turn.get("player_hp", 0)) <= int(turn.get("max_player_hp", 100)) * 0.35
    ):
        turn["lullaby_blade_used"] = True
        healed = min(18, max(0, int(turn.get("max_player_hp", 100)) - int(turn.get("player_hp", 0))))
        turn["player_hp"] = int(turn.get("player_hp", 0)) + healed
        messages.append(f"🎼【梦碎的摇篮曲】危险线上的强袭斩断一小段睡意，恢复 {healed} 点血量。")
        _record_named_equipment_trigger(turn, weapon_name, "危险线恢复", healed, "生命", "低生命强袭")

    if armor_name == "续写宿命之页" and int(turn.get("player_hp", 0)) <= 0 and not turn.get("fate_page_used"):
        turn["fate_page_used"] = True
        turn["player_hp"] = 12
        statuses_now = dict(turn.get("player_statuses", {}))
        removed = next(iter(statuses_now), "")
        if removed:
            statuses_now.pop(removed, None)
            turn["player_statuses"] = statuses_now
        messages.append("📖【续写宿命之页】翠金枝叶托住被撕去的结尾，你们留下 12 点血量" + (f"，并清掉【{removed}】。" if removed else "。"))
        _record_named_equipment_trigger(turn, armor_name, "续写战败", 12, "生命", "生命归零")

    if int(turn.get("player_hp", 0)) <= int(turn.get("max_player_hp", 100)) * 0.6:
        for key, label in (("ranch_emergency_heal", "牧场伙伴"), ("greenhouse_emergency_heal", "温室伙伴"), ("equipment_emergency_heal", "悲悯之心")):
            heal_value = max(0, int(turn.pop(key, 0)))
            if not heal_value:
                continue
            healed = min(heal_value, max(0, int(turn.get("max_player_hp", 100)) - int(turn.get("player_hp", 0))))
            turn["player_hp"] = int(turn.get("player_hp", 0)) + healed
            messages.append(f"🌱【{label}·及时接住】恢复 {healed} 点血量。")
            if key == "equipment_emergency_heal":
                _record_named_equipment_trigger(turn, "悲悯之心", "及时恢复", healed, "生命", "生命降到危险线")

    if state.get("battle_meal") == "热鱼口粮" and not turn.get("hot_ration_used") and int(turn.get("player_hp", 0)) <= int(turn.get("max_player_hp", 100)) // 2:
        turn["hot_ration_used"] = True
        healed = min(20, max(0, int(turn.get("max_player_hp", 100)) - int(turn.get("player_hp", 0))))
        turn["player_hp"] = int(turn.get("player_hp", 0)) + healed
        meal_statuses = dict(turn.get("player_statuses", {}))
        meal_statuses.pop("流血", None)
        turn["player_statuses"] = meal_statuses
        messages.append(f"🐟【热鱼口粮】暖意从胃里顶回来，恢复 {healed} 点血量，并止住流血。")

    messages.extend(_finish_adaptive_round(turn))

    acted_round = int(turn.get("round", 1))
    enemy_defeated = int(turn.get("enemy_hp", 0)) <= 0
    player_defeated = int(turn.get("player_hp", 0)) <= 0
    if not player_first and player_defeated:
        turn["enemy_hp"] = int(round_enemy_snapshot["enemy_hp"])
        turn["enemy_poise"] = int(round_enemy_snapshot["enemy_poise"])
        turn["parts"] = [dict(part) for part in round_enemy_snapshot["parts"]]
        turn["broken_parts"] = list(round_enemy_snapshot["broken_parts"])
        turn["rewarded_parts"] = list(round_enemy_snapshot["rewarded_parts"])
        reward_count = int(round_enemy_snapshot["directed_reward_count"])
        state["directed_part_rewards"] = list(
            state.get("directed_part_rewards", [])
        )[:reward_count]
        enemy_defeated = False
        messages.append("⏱️ 敌人的先手先一步击溃了你们；尚未落下的攻击与定向收获没有被结算。")
    round_limit = not enemy_defeated and not player_defeated and acted_round >= int(turn.get("max_rounds", 4))
    cooldowns = dict(turn.get("skill_cooldowns", {}))
    for skill_name, value in cooldowns.items():
        if skill_name != actual_tactic:
            cooldowns[skill_name] = max(0, int(value) - 1)
    turn["skill_cooldowns"] = cooldowns
    if not enemy_defeated and not player_defeated and not round_limit:
        turn["round"] = acted_round + 1
        if poise_broken:
            poise_breaks = max(0, int(turn.get("poise_breaks", 0))) + 1
            turn["poise_breaks"] = poise_breaks
            reset_ratio = min(1.0, 0.70 + 0.10 * poise_breaks)
            turn["enemy_poise"] = max(
                1,
                int(round(int(turn.get("max_enemy_poise", 60)) * reset_ratio)),
            )
        state["turn_combat"] = turn
        _roll_next_enemy_intent(state)
        turn = dict(state.get("turn_combat") or turn)
    state["turn_combat"] = turn
    return {
        "player_defeated": player_defeated,
        "enemy_defeated": enemy_defeated,
        "round_limit": round_limit,
        "outgoing_damage": max(0, int(body_damage)),
        "text": _fold_turn_messages(messages),
    }


def _resolve_omen_pack_exchange(
    state: T_State, exchange: dict, tactic: str = "",
) -> dict:
    pack = state.get("omen_pack_state")
    if not isinstance(pack, dict):
        return exchange
    turn = dict(state.get("turn_combat") or {})
    total = max(1, int(pack.get("total", 1)))
    previous_alive = max(0, int(pack.get("alive", total)))
    hp = max(0, int(turn.get("enemy_hp", 0)))
    max_hp = max(1, int(turn.get("max_enemy_hp", 1)))
    behavior = str(pack.get("behavior", "scatter"))
    cohesion = max(0, int(pack.get("cohesion", 0)))
    cohesion_max = max(1, int(pack.get("max_cohesion", 1)))
    role = _tactic_role(str(tactic), str(turn.get("enemy_intent", "assault")))
    history = [str(value) for value in pack.get("role_history", []) if str(value)]
    previous_role = history[-1] if history else ""
    cohesion_loss = 0
    if behavior == "echo":
        cohesion_loss = 2 if previous_role and role != previous_role else 0
        if previous_role == role:
            cohesion = min(cohesion_max, cohesion + 1)
    elif behavior == "relay":
        cohesion_loss = 2 if role == "观察弱点" else 1 if role == "强袭猛攻" else 0
    elif behavior == "wall":
        cohesion_loss = 2 if tactic in {"破位战技", "裂晶破甲楔"} else 1 if role == "强袭猛攻" else 0
    elif behavior == "mesh":
        cohesion_loss = 2 if tactic in {"破位战技", "裂晶破甲楔"} else 1 if role == "观察弱点" else 0
    elif behavior == "chorus":
        cohesion_loss = 2 if role == "观察弱点" else 1 if previous_role and role != previous_role else 0
    elif behavior == "ring":
        cohesion_loss = 2 if role == "强袭猛攻" else 1 if role == "稳固协防" else 0
    elif behavior == "scent":
        cohesion_loss = 2 if role == "稳固协防" else 1 if role == "观察弱点" else 0
    elif behavior == "rewrite":
        cohesion_loss = 2 if previous_role and role != previous_role else 0
        if previous_role == role:
            cohesion = min(cohesion_max, cohesion + 1)
    elif behavior == "powder":
        cohesion_loss = 2 if tactic == "净律战技" or role == "观察弱点" else 0
    elif behavior == "sync":
        cohesion_loss = 1 if previous_role and role != previous_role else 0
        if role and role not in history[-2:] and len(set(history[-2:] + [role])) == 3:
            cohesion_loss = 2
    elif behavior == "shadow":
        cohesion_loss = 2 if role == "观察弱点" else 1 if previous_role and role != previous_role else 0
        if previous_role == role:
            cohesion = min(cohesion_max, cohesion + 1)
    elif role == "强袭猛攻":
        cohesion_loss = 1
    cohesion = max(0, cohesion - cohesion_loss)

    impact = max(0, int(exchange.get("outgoing_damage", 0)))
    unit_hp = max(1, int(math.ceil(max_hp / total)))
    fallen = min(previous_alive, impact // unit_hp)
    if (
        role == "强袭猛攻"
        and cohesion <= cohesion_max // 2
        and impact > 0
    ):
        fallen = min(previous_alive, max(1, fallen + 1))
    if (
        behavior in {"wall", "ring"}
        and role == "稳固协防"
        and cohesion == 0
    ):
        fallen = min(previous_alive, fallen + 1)
    alive = 0 if hp <= 0 else max(0, previous_alive - fallen)
    if alive <= 0:
        turn["enemy_hp"] = 0
        exchange["enemy_defeated"] = True
    pack["alive"] = alive
    pack["cohesion"] = cohesion
    if role:
        history.append(role)
    pack["role_history"] = history[-3:]
    base_pressure = max(0.50, float(pack.get("base_pressure", 1.0)))
    number_pressure = 0.45 + 0.55 * (alive / total if alive else 0.0)
    formation_pressure = 0.72 + 0.28 * (cohesion / cohesion_max)
    turn["enemy_pressure"] = (
        base_pressure * number_pressure * formation_pressure if alive else 0.0
    )
    state["omen_pack_state"] = pack
    state["turn_combat"] = turn
    pack_lines = []
    if cohesion_loss:
        pack_lines.append(f"🧩 队形松开 {cohesion_loss} 格｜还剩 {cohesion}/{cohesion_max}")
    if fallen:
        pack_lines.append(f"👥 年年顺着空当扫倒 {fallen} 只｜还剩 {alive}/{total}")
    if pack_lines:
        exchange["text"] = _fold_turn_messages([
            str(exchange.get("text", "")), *pack_lines,
        ])
    return exchange


def _resolve_background_alliance_mechanic(
    unit: dict, tactic: str, role: str, correct: bool, incoming: int,
    turn: dict, state: T_State,
) -> tuple[int, list[str]]:
    """结算未被锁定敌人的原生规则；它仍在参战，不只是额外伤害来源。"""
    monster_id = str(unit.get("monster_id", ""))
    enemy = dict(unit.get("enemy_state") or {})
    intent = str(enemy.get("enemy_intent", "assault"))
    active_keys = {
        str(part.get("key", ""))
        for part in enemy.get("parts", []) if int(part.get("hp", 0)) > 0
    }
    messages: list[str] = []
    outgoing_delta = 0
    poise_delta = 0
    shield_delta = 0

    if monster_id == "crystalline_scorpion" and intent == "assault":
        claw_count = len(active_keys & {"left_claw", "right_claw"})
        incoming = int(round(incoming * (0.72 + 0.14 * claw_count)))
        if "tail" in active_keys and not correct:
            _add_turn_status(turn, "侵蚀", turns=2, damage=7)
            messages.append("敌方晶蝎的尾刺擦过护盾，留下【侵蚀】")
        if "left_claw" in active_keys and not correct:
            torn = min(6, max(0, int(turn.get("shield", 0))))
            if torn:
                turn["shield"] = max(0, int(turn.get("shield", 0)) - torn)
                messages.append(f"敌方晶蝎左钳扯散 {torn} 点护盾")
        if "right_claw" in active_keys and not correct and int(turn.get("combo_points", 0)):
            turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - 1)
            messages.append("敌方晶蝎右钳夹断接拍，连携减少 1")

    if monster_id == "stardust_siren":
        countdown = int(enemy.get("song_countdown", 3))
        countdown = min(3, countdown + 1) if correct else countdown - 1
        if countdown <= 0:
            incoming += 28
            countdown = 3
            _add_turn_status(turn, "束缚", turns=1)
            messages.append("敌方歌者唱完【缚星终章】：伤害 +28，并留下【束缚】")
        enemy["song_countdown"] = countdown

    adaptive = dict(enemy.get("adaptive_rule") or {})
    kind = str(adaptive.get("kind", ""))
    experienced_by_monster = dict(state.get("experienced_mechanics_by_monster") or {})
    monster_experience = list(experienced_by_monster.get(monster_id, []))
    for mechanic_key in (f"intent:{intent}", f"adaptive:{kind}"):
        if mechanic_key.endswith(":") or mechanic_key in monster_experience:
            continue
        monster_experience.append(mechanic_key)
    experienced_by_monster[monster_id] = monster_experience
    state["experienced_mechanics_by_monster"] = experienced_by_monster
    if kind:
        shadow_turn = dict(enemy)
        shadow_turn.update({
            "adaptive_rule": adaptive,
            "combo_points": int(turn.get("combo_points", 0)),
            "shield": int(turn.get("shield", 0)),
            "player_statuses": copy.deepcopy(dict(turn.get("player_statuses", {}))),
            "skill_cooldowns": copy.deepcopy(dict(turn.get("skill_cooldowns", {}))),
            "last_player_role": str(turn.get("last_player_role", "")),
        })
        base_outgoing = max(0, int(state.get("alliance_selected_outgoing", 0)))
        resolved_outgoing, resolved_shield, resolved_poise, native_lines = (
            _apply_adaptive_player_rule(
                monster_id, tactic, role, None, state, shadow_turn,
                base_outgoing, 0, 0,
                observation_success=bool(correct and role == "观察弱点"),
            )
        )
        adaptive = dict(shadow_turn.get("adaptive_rule") or {})
        outgoing_delta = int(resolved_outgoing) - base_outgoing
        shield_delta = max(0, int(resolved_shield))
        poise_delta = max(0, int(resolved_poise))
        turn["combo_points"] = int(shadow_turn.get("combo_points", turn.get("combo_points", 0)))
        turn["player_statuses"] = copy.deepcopy(
            dict(shadow_turn.get("player_statuses", turn.get("player_statuses", {})))
        )
        turn["skill_cooldowns"] = copy.deepcopy(
            dict(shadow_turn.get("skill_cooldowns", turn.get("skill_cooldowns", {})))
        )
        incoming = int(round(
            incoming * max(0.0, float(adaptive.get("incoming_multiplier", 1.0)))
        )) + max(0, int(adaptive.get("incoming_flat", 0)))
        messages.extend(f"敌方{unit.get('name', '')}：{line}" for line in native_lines)
        if kind == "muted_shadow":
            state["background_blocked_tactics"] = [role] if role else []

    enemy["adaptive_rule"] = adaptive
    unit["enemy_state"] = enemy
    unit["background_deltas"] = {
        "outgoing": outgoing_delta, "poise": poise_delta, "shield": shield_delta,
    }
    return max(0, incoming), messages


def _roll_background_omen_intent(unit: dict) -> None:
    enemy = dict(unit.get("enemy_state") or {})
    monster_id = str(unit.get("monster_id", ""))
    previous = str(enemy.get("enemy_intent", "assault"))
    choices = _available_enemy_intents(monster_id, list(enemy.get("parts", [])), enemy)
    if monster_id == "sands_of_time_wyrm" and enemy.get("next_enemy_intent"):
        next_intent = str(enemy["next_enemy_intent"])
        future = [value for value in choices if value != next_intent]
        enemy["next_enemy_intent"] = random.choice(future or choices)
    else:
        next_intent = random.choice([value for value in choices if value != previous] or choices)
    enemy["enemy_intent"] = next_intent
    unit["enemy_state"] = enemy


def _resolve_omen_multi_exchange(
    state: T_State, exchange: dict, tactic: str, *, bond_power: int,
    difficulty: int, selected_hp_before: int, acted_round: int,
) -> dict:
    """在同一回合内结算其余真实敌人的行动，不把多怪压成一条 Buff。"""
    units = state.get("omen_enemy_units")
    if not isinstance(units, list) or not units:
        return exchange
    selected_index = int(state.get("omen_active_enemy", 0))
    selected_outgoing = max(0, int(exchange.get("outgoing_damage", 0)))
    _save_active_omen_enemy(state)
    units = state.get("omen_enemy_units")
    if not isinstance(units, list):
        return exchange
    turn = dict(state.get("turn_combat") or {})
    messages: list[str] = []

    kind = str(dict(state.get("omen_encounter") or {}).get("kind", ""))
    if not exchange.get("player_defeated"):
        inverse_ratio = max(0.60, min(1.80, float(difficulty) / max(1, int(bond_power))))
        total_incoming = 0
        attack_lines = []
        status_lines = []
        state["alliance_selected_outgoing"] = selected_outgoing
        for index, unit in enumerate(units):
            if index == selected_index:
                continue
            enemy = dict(unit.get("enemy_state") or {})
            if int(enemy.get("enemy_hp", 0)) <= 0:
                continue
            intent = str(enemy.get("enemy_intent", "assault"))
            intent_data = _intent_data(intent)
            role = _tactic_role(tactic, intent) if tactic != TIMEOUT_SKIP_TACTIC else ""
            correct = role == str(intent_data.get("counter", ""))
            incoming = int(round(
                max(0, int(intent_data.get("damage", {"assault": 28, "guard": 15, "conceal": 21}.get(intent, 21))))
                * inverse_ratio * max(0.01, float(enemy.get("enemy_pressure", 0.01)))
            ))
            if correct:
                incoming = int(round(incoming * {
                    "稳固协防": 0.30, "观察弱点": 0.60, "强袭猛攻": 0.65,
                }.get(role, 0.55)))
            elif role == "强袭猛攻":
                incoming = int(round(incoming * 1.50))
            elif role == "观察弱点":
                incoming = int(round(incoming * 1.20))
            elif role == "稳固协防":
                incoming = int(round(incoming * 1.05))
            incoming = max(0, incoming)
            incoming, mechanic_lines = _resolve_background_alliance_mechanic(
                unit, tactic, role, correct, incoming, turn, state,
            )
            background_deltas = dict(unit.pop("background_deltas", {}))
            outgoing_delta = int(background_deltas.get("outgoing", 0))
            poise_delta = int(background_deltas.get("poise", 0))
            shield_delta = int(background_deltas.get("shield", 0))
            selected_enemy = dict(units[selected_index].get("enemy_state") or {})
            if outgoing_delta:
                selected_enemy["enemy_hp"] = max(
                    0,
                    min(
                        int(selected_enemy.get("max_enemy_hp", 1)),
                        int(selected_enemy.get("enemy_hp", 0)) - outgoing_delta,
                    ),
                )
            if poise_delta:
                selected_enemy["enemy_poise"] = max(
                    0, int(selected_enemy.get("enemy_poise", 0)) - poise_delta,
                )
            units[selected_index]["enemy_state"] = selected_enemy
            if int(selected_enemy.get("enemy_hp", 0)) <= 0:
                exchange["enemy_defeated"] = True
            if shield_delta:
                turn["shield"] = int(turn.get("shield", 0)) + shield_delta
            total_incoming += incoming
            if kind == "alliance":
                attack_lines.append(
                    f"敌{index + 1}·{unit.get('name', '')}【{intent_data.get('name', '扑击')}】{incoming}"
                )
            status_payload = intent_data.get("status")
            if status_payload and not correct:
                status_name, status_turns, status_damage = status_payload
                if int(turn.get("companion_resist", 0)) > 0 and int(status_damage) == 0:
                    turn["companion_resist"] = int(turn.get("companion_resist", 0)) - 1
                    status_lines.append(f"伙伴替你撞散了敌{index + 1}的【{status_name}】")
                else:
                    _add_turn_status(
                        turn, str(status_name), turns=int(status_turns), damage=int(status_damage),
                    )
                    status_lines.append(f"敌{index + 1}留下【{status_name}】")
            status_lines.extend(mechanic_lines)
            units[index] = unit
            _roll_background_omen_intent(units[index])
        state.pop("alliance_selected_outgoing", None)

        if total_incoming:
            shield = max(0, int(turn.get("shield", 0)))
            absorbed = min(shield, total_incoming)
            turn["shield"] = shield - absorbed
            hp_damage = max(0, total_incoming - absorbed)
            _apply_player_hp_damage(turn, hp_damage)
            if kind == "pack":
                living_attackers = sum(
                    1 for index, unit in enumerate(units)
                    if index != selected_index
                    and int(dict(unit.get("enemy_state") or {}).get("enemy_hp", 0)) > 0
                )
                attack_lines.append(f"其余 {living_attackers} 只一齐扑来【合计 {total_incoming}】")
            messages.append(
                "🤝【同时夹击】" + "｜".join(attack_lines)
                + f"\n🛡️ 护盾挡下 {absorbed}｜生命 -{hp_damage}"
            )
        if status_lines:
            messages.append("⚠️ " + "｜".join(status_lines))

    if kind == "alliance" and units:
        selected_enemy = dict(units[selected_index].get("enemy_state") or {})
        exchange["outgoing_damage"] = max(
            0, selected_hp_before - int(selected_enemy.get("enemy_hp", 0)),
        )
    state["omen_enemy_units"] = units
    state["turn_combat"] = turn
    living_indices = [
        index for index, unit in enumerate(units)
        if int(dict(unit.get("enemy_state") or {}).get("enemy_hp", 0)) > 0
    ]
    all_defeated = not living_indices
    player_defeated = int(turn.get("player_hp", 0)) <= 0
    round_limit = bool(
        living_indices and not player_defeated
        and int(acted_round) >= int(turn.get("max_rounds", 4))
    )
    if living_indices and not player_defeated and not round_limit:
        if int(turn.get("round", acted_round)) <= int(acted_round):
            turn["round"] = int(acted_round) + 1
            state["turn_combat"] = turn
        if selected_index not in living_indices:
            _activate_omen_enemy(state, living_indices[0])
            messages.append(
                f"🎯 敌{selected_index + 1}倒下了，年年已经盯住敌{living_indices[0] + 1}。"
            )
        else:
            _activate_omen_enemy(state, selected_index)
    elif all_defeated:
        messages.append("🏁 最后一只敌影也倒下了。")

    exchange["enemy_defeated"] = all_defeated
    exchange["player_defeated"] = player_defeated
    exchange["round_limit"] = round_limit
    if messages:
        exchange["text"] = _fold_turn_messages([
            str(exchange.get("text", "")), *messages,
        ])
    return exchange


TACTICAL_MECHANIC_MONSTERS = {
    "glitched_mimic",
    "origami_dragon",
    "chrono_wasp",
    "grief_harvester",
    "obsidian_golem",
    "starforged_guardian",
    "voracious_archive",
    "paradox_engine",
    "echoing_nightmare",
    "crystalline_cactoid",
}

# 这些造物不再只共用三张意图牌。每一种规则都会读写真实战斗资源，
# 并在开战时随机一部分参数，避免第二次照抄第一次的行动顺序。
ADAPTIVE_MONSTER_RULES = {
    "whispering_shadow": ("muted_shadow", "被影子吞掉的声音"),
    "flickering_glitch_sprite": ("corrupted_signal", "藏着捷径的错误光点"),
    "aberrant_eye": ("gaze_habit", "盯住习惯的巨眼"),
    "anxious_gear_swarm": ("gear_heat", "发烫的装备齿轮"),
    "void_leviathan_larva": ("resource_hunger", "吞食力量的幼兽"),
    "catnip_elemental": ("catnip_frenzy", "越打越浓的猫薄荷"),
    "ruined_capital_sentinel": ("rotating_fortress", "不断转身的废都守卫"),
    "sentient_mistake": ("wandering_error", "每一拍都不同的错误"),
    "jester_of_chaos": ("chaos_dice", "小丑的两枚骰子"),
    "data_wraith": ("stolen_slot", "被抽走的装备记忆"),
    "ink_stained_leviathan": ("ink_commands", "越写越黑的指令"),
    "librarian_of_forgotten_lore": ("action_debt", "图书管理员的借阅账"),
    "the_collector": ("collector_heist", "盯着背包扣的收藏家"),
    "silent_watcher": ("watcher_decoy", "只盯最亮动作的沉默视线"),
    "doppelganger": ("copied_relic", "二重身照抄的那件信物"),
    "sandman_of_shattered_dreams": ("dream_depth", "忽沉忽醒的碎梦"),
    "chained_muse": ("muse_chains", "缚住缪斯的三条锁链"),
    "forgotten_hero_echo": ("hero_pattern", "旧英雄记住的出招顺序"),
    "reality_shredder": ("reality_integrity", "正在开裂的现实"),
    "gatekeeper_of_silence": ("stored_time", "被门扉扣住的先手"),
    "anomaly_04": ("missing_rule", "第四号异常吞掉的规则"),
    "black_hole_sun": ("null_horizon", "追着脚跟坍缩的黑日边缘"),
    "nyan_02_omega": ("learning_drone", "会学习习惯的追击单元"),
    "oracle_of_glitches": ("player_prediction", "故障神谕的错误预测"),
    "weaver_of_fate": ("fate_threads", "缠在两种动作间的命线"),
    "nexus_of_entropy": ("entropy_hoard", "吞噬囤积力量的熵增核心"),
    "god_is_typing": ("typing_law", "尚未写完的战场法则"),
    "abyssal_dealer": ("abyss_contract", "深渊荷官的新赌约"),
    "the_unfinished_symphony": ("random_melody", "每次重排的未完乐章"),
    "nyan_03_genesis_alpha": ("copy_and_corrupt", "创世纪的复制与残缺"),
    "finality_observer": ("final_countdown", "终点前的倒数"),
    "forbidden_sealer": ("moving_seal", "不断换位的禁忌封锁"),
    "oathbreaker_king": ("random_oath", "背誓君王的新誓言"),
    "rogue_prospecting_core": ("prospect_target", "失控核心的勘探红光"),
    "yin_yang_arbiter": ("yin_yang_balance", "左右摇摆的阴阳裁定"),
    "starlight_elemental": ("constellation", "被暗影遮住的星图"),
    "runic_guardian": ("unknown_runes", "每次重排的三枚符文"),
    "celestial_chanter": ("tempting_refrain", "引人跟唱的天穹副歌"),
    "null_sentinel": ("null_reserve", "轮流熄灭战斗资源的虚无"),
    "primordial_spirit": ("changing_form", "不断蜕变的原初形态"),
    "hellfire_beast": ("hellfire_heat", "压不住的地狱火"),
    "echoing_pixie": ("echo_choir", "抢着接拍的三只回声精灵"),
    "mist_singer": ("mist_hunt", "不断换位的歌声"),
    "moonshadow_moth": ("shadow_replay", "会重演旧招的魂影"),
}


ADAPTIVE_FIELD_NOTE_CLUES = {
    "muted_shadow": "它会封住刚使用的基础战术；下一回合换招，封锁就会跟着移动。",
    "corrupted_signal": "它会把一条行动染成错误光点；先观察解码，再踩进同一光点，反而能沿着裂口追进去。",
    "gaze_habit": "连续走进同一种注视会降低伤害并加强反扑；换招可以让注视重新起算。",
    "gear_heat": "武器、防具和饰品会分别积热；换用另一类行动，可以让没使用的装备降温。",
    "resource_hunger": "回合结束时，它会在护盾与连携之间吞掉更显眼的一项。",
    "catnip_frenzy": "猛攻会推高猫薄荷浓度，让双方伤害一起上升；协防和观察可以降温。",
    "rotating_fortress": "只有当前暴露的目标会承受完整伤害；击碎警戒镜组可以锁住缺口。",
    "wandering_error": "每回合会出现一条临时错误规则，三种基础战术会得到完全不同的附加结果。",
    "chaos_dice": "猛攻偏向大点，协防偏向偶数，观察可以重掷较小的骰子。",
    "stolen_slot": "它会抽走一个装备槽位的记忆；连续使用对应方向的基础行动可以抢回来。",
    "ink_commands": "重复同一种基础战术会积累墨迹；写满后，该战术下一回合不能使用。",
    "action_debt": "连续重复行动会累积借阅欠页；换一种行动可以归还一页。",
    "collector_heist": "猛攻会露出袋口，协防与成功观察会扣紧背包；暴露程度决定战败时的偷窃风险。",
    "watcher_decoy": "它会持续压住一条已经看清的战术；依次走过另外两条路，可以把视线骗到假动作上。",
    "dream_depth": "猛攻会走向深梦，协防会拉回浅层；抵达浅层可以安全喘息，抵达深层则能冒险撕开一次噩梦裂口。",
    "muse_chains": "三种基础战术各牵着一条写明代价的锁链；先取爆发、守势或回声由当下局面决定，三链全断还能夺回一拍。",
    "copied_relic": "二重身会复制战力最高的装备方向；连续从其他方向行动可以撕开复制。",
    "hero_pattern": "旧英雄会记住一种战术并压低它的发挥；连续两次换招可以打乱记忆。",
    "reality_integrity": "猛攻与战技会撕开现实，协防与成功观察会修补现实；两端分别偏向爆发与守势。",
    "stored_time": "装备带来的先手会被门扉扣住；先协防一次，下一回合才能释放速度。",
    "missing_rule": "它每回合会吞掉伤害、护盾、连携或异状中的一项，下一回合还会更换。",
    "learning_drone": "追击单元会锁定使用次数最多的战术；避开自己的最高频行动可以让预测落空。",
    "player_prediction": "神谕会预写一种战术；走进预测会受罚，让预测落空则会留下护盾与破势。",
    "fate_threads": "按命线给出的两步顺序行动会换来爆发与连携，临时改路会重置接线进度。",
    "entropy_hoard": "囤积高额护盾、满连携或重复行动都会喂大熵值；使用战技可以消耗熵值。",
    "typing_law": "连续两笔会写成一条临时战场法则；顺着法则行动更强，逆着行动会招来反扑。",
    "abyss_contract": "猛攻接受赌约，协防拒绝赌约，观察要求换约；每份赌约交换的资源不同。",
    "random_melody": "按残谱顺序完成三种行动会获得爆发并压低反击；接错会追加反扑。",
    "copy_and_corrupt": "一件装备被复制后会招来反扑，另一件装备会残缺；用残缺装备对应的基础行动可以修复。",
    "final_countdown": "猛攻与失败观察会缩短倒数，成功观察会把终点推远；倒数归零会追加重击。",
    "moving_seal": "护盾、连携、战技或异状会轮流受封；找到当回合的钥匙行动可以暂时解开。",
    "random_oath": "每场会宣读一条不同王誓；遵守誓言能强化行动，违誓会招来额外反扑。",
    "prospect_target": "攻击红光标出的目标会提高伤害但积累过热；攻击其他目标可以降温。",
    "yin_yang_balance": "猛攻推向阳面，协防推向阴面，观察会翻转两极；回到中央可获得护盾与连携。",
    "constellation": "被遮住的战术发挥会降低；让三种未被遮住的行动依次亮起，可以完成星图。",
    "unknown_runes": "三种基础战术分别对应锋刃、守护和破甲；第一次试出后，本场映射不会改变。",
    "tempting_refrain": "跟随歌声指定的战术会提高伤害，也会累积合声；连续跟唱三次会被副歌反噬。",
    "null_horizon": "落在黑日之后的攻击与破势会被吞掉近半；协防不受虚无边缘削弱。",
    "null_reserve": "护盾、连携与已亮起的战技会轮流成为熄灭目标；状态卡会提前显示剩余回合。",
    "changing_form": "烈火、深潮与长风各自抵抗一种战术；连续使用同方向行动会逼它换形。",
    "hellfire_heat": "猛攻会升高火温，协防会把热量换成护盾，成功观察能更快散热。",
    "echo_choir": "重复猛攻会换取更高爆发与反扑，重复协防会得到回声护盾，成功重复观察可以压低架势。",
    "mist_hunt": "强袭可以扫薄雾层但会打偏，协防可以停下来听声，成功观察会锁住真正声源两拍。",
    "shadow_replay": "重复基础行动会被魂影复写；成功观察可以识破旧影，对应方向的战技可以反过来斩掉复写。",
}


# 初见只说当场能观察到的动作，不把后台规则、次数门槛或未触发结果先写给玩家。
ADAPTIVE_FIRST_SIGHT_CUES = {
    "muted_shadow": "它正把刚才的声音含进影子里……下一步别照原样扑过去喵。",
    "corrupted_signal": "最早闪动的光点躲在残影后面，先看清它再落脚喵。",
    "gaze_habit": "那只眼睛一直追着熟悉的动作，别让它猜中第二次喵。",
    "gear_heat": "齿轮只往刚亮过的装备上咬，换个方向能让热气散掉喵。",
    "resource_hunger": "它的嘴在护盾和连携之间来回转，亮得太过头的会先被盯上喵。",
    "catnip_frenzy": "香气一浓，它和我们都会扑得更凶……别只顾着上头喵。",
    "rotating_fortress": "它每次转身只漏出一小块暗面，跟着暗面打喵。",
    "wandering_error": "裂缝里的错字每一拍都在变，先看清这次改坏了什么喵。",
    "chaos_dice": "小丑把结果藏进骰子里了，三种动作摇出来的点数不一样喵。",
    "stolen_slot": "有一件装备的轮廓被它抠走了，沿着缺口反复踩回去喵。",
    "ink_commands": "墨迹只追着重复的动作写，换招能让旧字慢慢褪掉喵。",
    "action_debt": "它正在抄我们刚用过的动作，老走同一页会欠得越来越多喵。",
    "collector_heist": "它根本没在看我们——它一直盯着背包扣喵！",
    "watcher_decoy": "它只肯死盯一条路，拿另外两条路骗开视线喵。",
    "dream_depth": "脚下有浅梦和深梦两条裂口，往哪边走，代价也不一样喵。",
    "muse_chains": "三条锁链写着不同的回声，先扯哪条会立刻改变这一拍喵。",
    "copied_relic": "它照着最亮的那件装备摆动作，从别的方向撕开复制喵。",
    "hero_pattern": "旧影记住了我们最熟的动作，连续换路才能甩掉它喵。",
    "reality_integrity": "裂口会被猛攻撕大，也会被守势缝回去，别让它彻底崩开喵。",
    "stored_time": "门把最快的那一步扣住了，先站稳，下一拍再把速度拿回来喵。",
    "missing_rule": "有一块力量刚刚凭空没了，先看清它这次吞掉了哪一块喵。",
    "learning_drone": "它在数我们最常用的动作，故意换路能让预测扑空喵。",
    "player_prediction": "它已经提前写下一种动作，别乖乖踩进预言里喵。",
    "fate_threads": "两根命线正在等先后顺序，接对了才会一起发亮喵。",
    "entropy_hoard": "护盾和连携堆得越满，它吃得越开心，别把力量全囤在手里喵。",
    "typing_law": "它还没把句子写完，等最后一笔落下再决定顺着走还是顶回去喵。",
    "abyss_contract": "筹码已经推过来了，接、拒绝还是换约，三条路都要付不同代价喵。",
    "random_melody": "三段残谱在等顺序，别让下一拍接错音喵。",
    "copy_and_corrupt": "一件装备被它照抄，另一件纹路却缺了一块，先分清是哪两件喵。",
    "final_countdown": "透明刻度一直往终点滑，乱冲会让它走得更快喵。",
    "moving_seal": "封口正在几个地方之间换位，这一拍的钥匙动作也跟着变了喵。",
    "random_oath": "王冠刚念出新的誓言，听清再决定遵守还是硬闯喵。",
    "prospect_target": "红光只照着一处矿层，追着它打会更深，也会越来越烫喵。",
    "yin_yang_balance": "两面法器在抢同一股力，推得太偏会一起压回来喵。",
    "constellation": "有一种动作被暗影遮住了，先把另外几颗星接亮喵。",
    "unknown_runes": "三枚符文还没认出我们的动作，第一次碰见的反应要记牢喵。",
    "tempting_refrain": "歌声正在诱我们跟拍，跟着它会更强，也会越陷越深喵。",
    "null_horizon": "黑日一直追着脚后跟，落在它后面的力量会被咬掉一大块喵。",
    "null_reserve": "护盾、连携和战技里有一样正在变暗，先看它盯上了什么喵。",
    "changing_form": "它换了气息，不同形态害怕的动作也会跟着变喵。",
    "hellfire_heat": "火温一直往上顶，热汤的气味能让它开场安静一点喵。",
    "echo_choir": "三只精灵都在抢着接同一拍，重复动作会被它们改成另一种回声喵。",
    "mist_hunt": "歌声一直在雾里换位置，先停下来听，别追着假影子扑喵。",
    "shadow_replay": "魂影正等着照抄上一招，换路或者先看穿它喵。",
}


TACTICAL_FIELD_NOTE_CLUES = {
    "mimic": "宝箱怪的第三枚铰链会暴露咬合；看破后按住铰链，可以阻止箱盖合拢。",
    "origami": "纸心藏在层层折痕里；拆开外层或浸湿旧折痕，才能让核心真正暴露。",
    "chrono": "它会把行动推迟到下一拍；辨认慢半拍的蜂核，可以踩住被挪走的时序。",
    "grief": "悲潮会随强硬进攻上涨；掀开空心镰匣，可以放掉它积存的黑水。",
    "golem": "正面硬打黑曜重甲收益很低；沿右肩旧伤卸甲，核心才会失去遮挡。",
    "star": "守护者身后的残星会被腐化牵线拖走；斩断黑线可以保住残星。",
    "archive": "书库会抄录刚使用的战术；倒着翻目录，可以让它吐回偷走的记录。",
    "paradox": "它会倒置原本的克制关系；拔掉自咬齿轮后，临时怪规矩会停止。",
    "echo": "回声会复制上一种行动；只有带着心跳的原声不会延迟。",
    "cactoid": "攻击晶刺会受到反弹；诱它扑空后，发光的软根会短暂暴露。",
}


def _initialize_adaptive_rule(monster_id: str, user: dict, state: T_State) -> None:
    configured = ADAPTIVE_MONSTER_RULES.get(monster_id)
    if not configured:
        return
    kind, title = configured
    roles = ["强袭猛攻", "稳固协防", "观察弱点"]
    variant = random.randrange(3)
    data = {
        "kind": kind,
        "title": title,
        "variant": variant,
        # 同一种造物每次现身会有慢、常、快三种节拍；基础镜片不泄露，
        # 深层镜片通过“本拍顺序”读取，先手装备因此拥有真实构筑价值。
        "enemy_speed_bonus": variant * 3,
    }
    turn = state["turn_combat"]
    equipment = dict(user.get("nian_equipment") or {})
    weapon_name = str(equipment.get("weapon", ""))
    armor_name = str(equipment.get("armor", ""))
    charm_name = str(equipment.get("charm", ""))
    active_slots = [slot for slot in ("weapon", "armor", "charm") if equipment.get(slot)]

    if kind == "corrupted_signal":
        data.update({"corrupted": random.choice(roles), "decoded": False})
    elif kind == "gaze_habit":
        data.update({"counts": {role: 0 for role in roles}, "gaze": 0, "watched": random.choice(roles)})
    elif kind == "gear_heat":
        data["heat"] = {"weapon": 0, "armor": 0, "charm": 0}
    elif kind == "catnip_frenzy":
        data["frenzy"] = random.randint(0, 2)
    elif kind == "rotating_fortress":
        externals = [part["key"] for part in turn.get("parts", []) if not part.get("core")]
        data["exposed"] = random.choice(externals) if externals else ""
    elif kind == "wandering_error":
        data["law"] = random.choice(("猛攻也会长出护盾", "协防会震伤双方", "观察会打乱连携"))
    elif kind == "stolen_slot":
        data.update({"slot": random.choice(active_slots or ["weapon", "armor", "charm"]), "progress": 0, "restored": False})
    elif kind == "ink_commands":
        data["ink"] = {role: 0 for role in roles}
        if charm_name == "无名神之泪":
            data["ink_cleanse"] = True
            state["target_counter_text"] = "无名神之泪会擦掉第一次写满的墨迹"
    elif kind == "action_debt":
        data["debt"] = 0
    elif kind == "collector_heist":
        data["exposure"] = 1
    elif kind == "watcher_decoy":
        data.update({"watched": random.choice(roles), "decoys": []})
    elif kind == "dream_depth":
        data["depth"] = random.randint(1, 3)
    elif kind == "muse_chains":
        effects = random.sample(("怒火", "铁壁", "回声"), 3)
        data["chains"] = dict(zip(roles, effects))
    elif kind == "copied_relic":
        strongest = max(
            active_slots or ["weapon"],
            key=lambda slot: int(EQUIPMENT_STATS.get(str(equipment.get(slot, "")), {}).get("power", 0)),
        )
        data.update({"slot": strongest, "break_progress": 0, "broken": False})
    elif kind == "hero_pattern":
        remembered = str(user.get("last_rift_tactic", ""))
        if remembered not in roles:
            remembered = random.choice(roles)
        data.update({"remembered": remembered, "progress": 0, "broken": False})
    elif kind == "reality_integrity":
        data.update({"integrity": random.randint(4, 6), "maximum": 6})
    elif kind == "stored_time":
        data.update({"released": False, "release_next": False})
    elif kind == "missing_rule":
        data["missing"] = random.choice(("伤害", "护盾", "连携", "异状"))
    elif kind in {"learning_drone", "player_prediction"}:
        data.update({"counts": {role: 0 for role in roles}, "role": random.choice(roles)})
    elif kind == "fate_threads":
        data["pair"] = random.sample(roles, 2)
    elif kind == "entropy_hoard":
        data["entropy"] = random.randint(0, 1)
    elif kind == "typing_law":
        data.update({"draft": [], "law": "", "turns": 0})
    elif kind == "abyss_contract":
        data["offer"] = random.choice(("用生命换锋芒", "用护盾换连携", "用连携换恢复"))
    elif kind == "random_melody":
        data.update({"melody": random.sample(roles, 3), "progress": []})
    elif kind == "copy_and_corrupt":
        slots = active_slots or ["weapon", "armor", "charm"]
        copied = random.choice(slots)
        alternatives = [slot for slot in slots if slot != copied]
        data.update({"copied": copied, "corrupted": random.choice(alternatives or slots), "repair": 0, "restored": False})
    elif kind == "final_countdown":
        data["countdown"] = random.randint(3, 5)
    elif kind == "moving_seal":
        data.update({"resource": random.choice(("护盾", "连携", "战技", "异状")), "key_role": random.choice(roles), "broken": False})
    elif kind == "random_oath":
        data.update({"oath": random.choice(("不重复上一招", "带着护盾行动", "走遍三种基础战术")), "seen": []})
    elif kind == "prospect_target":
        externals = [part["key"] for part in turn.get("parts", []) if not part.get("core")]
        data.update({"target": random.choice(externals) if externals else "", "heat": 0})
    elif kind == "yin_yang_balance":
        data["polarity"] = random.randint(-2, 2)
    elif kind == "constellation":
        data.update({"eclipsed": random.choice(roles), "stars": []})
    elif kind == "unknown_runes":
        data.update({"runes": dict(zip(roles, random.sample(("锋刃", "守护", "破甲"), 3))), "discovered": {}})
    elif kind == "tempting_refrain":
        data.update({"wanted": random.choice(roles), "chorus": 0})
    elif kind == "null_reserve":
        data.update({"resource": random.choice(("护盾", "连携", "战技")), "countdown": 2})
    elif kind == "changing_form":
        data.update({"form": random.choice(("烈火", "深潮", "长风")), "same_count": 0})
    elif kind == "hellfire_heat":
        heat = random.randint(1, 3)
        recipe_name = str(dict(state.get("battle_meal_profile") or {}).get("recipe_name", ""))
        if any(word in recipe_name for word in ("茶", "汤", "羹")):
            heat = max(0, heat - 1)
        data["heat"] = heat
    elif kind == "echo_choir":
        data["last_echo"] = ""
    elif kind == "mist_hunt":
        bell_counter = charm_name in {"破邪猫铃", "破邪猫铃·纯光"}
        data.update({
            "obscurity": 1 if bell_counter else 2,
            "marked": 0, "listening": False,
        })
        if bell_counter:
            state["target_counter_text"] = "破邪猫铃震散一层假声，开场雾层减少 1"
            _record_named_equipment_trigger(turn, charm_name, "开场驱散假声", 1, "雾层", "遭遇迷雾歌者")
    elif kind == "shadow_replay" and not turn.get("shadow_replay_disabled"):
        data["stored"] = ""
        if armor_name == "万象镜界":
            data["mirror_guard"] = True
            state["target_counter_text"] = "万象镜界会让第一次魂影复写照回空处"
    turn["adaptive_rule"] = data


def _adaptive_rule_text(state: T_State) -> str:
    turn = dict(state.get("turn_combat") or {})
    data = dict(turn.get("adaptive_rule") or {})
    kind = str(data.get("kind", ""))
    if not kind:
        return ""
    role_names = {"weapon": "武器", "armor": "护甲", "charm": "饰品"}
    if kind == "muted_shadow":
        blocked = str(data.get("blocked", ""))
        detail = f"影子正含着【{blocked}】的声音" if blocked else "影子还没含住任何一种声音"
    elif kind == "corrupted_signal":
        detail = (
            f"错误光点缠着【{data.get('corrupted', '一种行动')}】｜"
            + ("裂口已经看清，可以反踩进去" if data.get("decoded") else "先观察，别盲踩")
        )
    elif kind == "gaze_habit":
        detail = f"巨眼正盯着【{data.get('watched', '未知动作')}】｜注视 {int(data.get('gaze', 0))}/2"
    elif kind == "gear_heat":
        heat = dict(data.get("heat") or {})
        detail = "｜".join(f"{role_names[slot]} {int(heat.get(slot, 0))}/2" for slot in ("weapon", "armor", "charm"))
    elif kind == "resource_hunger":
        detail = "它会在回合末吞掉当前更显眼的护盾或连携"
    elif kind == "catnip_frenzy":
        detail = f"猫薄荷浓度 {int(data.get('frenzy', 0))}/5；双方伤害都会随之升高"
    elif kind == "rotating_fortress":
        target = next((part.get("name") for part in turn.get("parts", []) if part.get("key") == data.get("exposed")), "没有暴露目标")
        detail = f"当前转向留下的缺口：【{target}】"
    elif kind == "wandering_error":
        detail = f"这一拍的错误：【{data.get('law', '尚未出现')}】"
    elif kind == "chaos_dice":
        detail = "猛攻偏大点，协防偏偶数，观察可以重掷较小的一枚"
    elif kind == "stolen_slot":
        detail = f"被抽走：{role_names.get(data.get('slot'), '一件装备')}｜找回 {int(data.get('progress', 0))}/2"
    elif kind == "ink_commands":
        ink = dict(data.get("ink") or {})
        detail = "｜".join(f"{role} 墨迹{int(ink.get(role, 0))}/2" for role in ("强袭猛攻", "稳固协防", "观察弱点"))
    elif kind == "action_debt":
        detail = f"借阅欠页 {int(data.get('debt', 0))}/3；换一种行动会归还一页"
    elif kind == "collector_heist":
        labels = {0: "背包扣紧", 1: "正在试探", 2: "袋口危险", 3: "已经盯死"}
        exposure = max(0, min(3, int(data.get("exposure", 1))))
        detail = f"{labels[exposure]}；协防会压低被盗风险，猛攻会把背包露出来"
    elif kind == "watcher_decoy":
        detail = (
            f"视线压着【{data.get('watched', '一种战术')}】｜"
            f"假动作 {len(set(data.get('decoys', [])))}/2"
        )
    elif kind == "dream_depth":
        depth = int(data.get("depth", 0))
        route = "｜浅层出口已经露出" if depth <= 0 else "｜深层裂口已经露出" if depth >= 5 else ""
        detail = f"梦境深度 {depth}/5{route}"
    elif kind == "muse_chains":
        chains = dict(data.get("chains") or {})
        effect_labels = {
            "怒火": "伤害上升，也会招来重击",
            "铁壁": "立刻得盾，但这一拍打不深",
            "回声": "补回连携与破势",
        }
        detail = (
            "｜".join(
                f"{chain_role}→{effect_labels.get(effect, effect)}"
                for chain_role, effect in chains.items()
            )
            if chains else "三条锁链已经全部断开"
        )
    elif kind == "copied_relic":
        detail = f"英雄之影记住了你的{role_names.get(data.get('slot'), '信物')}｜记忆裂痕 {int(data.get('break_progress', 0))}/2"
    elif kind == "hero_pattern":
        detail = (
            f"它记住了【{data.get('remembered', '一种战术')}】｜"
            f"换招拆解 {int(data.get('progress', 0))}/2"
        )
    elif kind == "reality_integrity":
        detail = f"现实还剩 {int(data.get('integrity', 0))}/{int(data.get('maximum', 6))} 层"
    elif kind == "stored_time":
        detail = "门扉扣住了装备带来的先手；协防一次，下一拍才能把速度放出来"
    elif kind == "missing_rule":
        detail = f"这一拍被异常吞掉的是：【{data.get('missing', '未知')}】"
    elif kind == "learning_drone":
        detail = f"追击单元正在针对：【{data.get('role', '尚未锁定')}】"
    elif kind == "player_prediction":
        detail = (
            f"神谕正在预测：【{data.get('role', '尚未落笔')}】"
            if data.get("prediction_revealed") else
            "神谕已经落笔，但校验瞳还遮着内容"
        )
    elif kind == "fate_threads":
        detail = f"命线连着：{' → '.join(data.get('pair', []))}；硬闯会更强，也会被线勒住"
    elif kind == "entropy_hoard":
        detail = f"熵增 {int(data.get('entropy', 0))}/3；囤积护盾、连携或重复行动会喂大它"
    elif kind == "typing_law":
        draft = list(data.get("draft") or [])
        detail = f"正在写：{'、'.join(draft) if draft else '空白'}" + (f"｜已经写成【{data.get('law')}】" if data.get("law") else "")
    elif kind == "abyss_contract":
        detail = f"荷官推来的赌约：【{data.get('offer', '尚未开价')}】｜猛攻接受、协防拒绝、观察换约"
    elif kind == "random_melody":
        detail = f"残谱：{' → '.join(data.get('melody', []))}｜已经接上 {len(data.get('progress', []))}/3"
    elif kind == "copy_and_corrupt":
        detail = f"被复制：{role_names.get(data.get('copied'), '信物')}｜残缺：{role_names.get(data.get('corrupted'), '信物')} {int(data.get('repair', 0))}/2"
    elif kind == "final_countdown":
        detail = f"终点还剩 {int(data.get('countdown', 0))} 拍；猛攻逼近，观察成功会拉远"
    elif kind == "moving_seal":
        detail = (
            "封印已经彻底剥落"
            if data.get("permanently_broken") else
            f"被封住：【{data.get('resource', '未知')}】｜钥匙藏在【{data.get('key_role', '未知动作')}】里"
        )
    elif kind == "random_oath":
        detail = (
            f"这一战的王誓：【{data.get('oath', '尚未宣读')}】"
            if data.get("oath_revealed") else
            "王誓仍藏在断冠下面"
        )
    elif kind == "prospect_target":
        target = next((part.get("name") for part in turn.get("parts", []) if part.get("key") == data.get("target")), "核心")
        detail = f"勘探红光：【{target}】｜过热 {int(data.get('heat', 0))}/3"
    elif kind == "yin_yang_balance":
        detail = f"阴 ◀ {int(data.get('polarity', 0)):+d} ▶ 阳；回到 0 才会得到裁定余力"
    elif kind == "constellation":
        detail = f"被暗影遮住：【{data.get('eclipsed', '未知星位')}】｜已亮：{'、'.join(data.get('stars', [])) or '无'}"
    elif kind == "unknown_runes":
        discovered = dict(data.get("discovered") or {})
        detail = "已经试出的符文：" + ("｜".join(f"{role}·{effect}" for role, effect in discovered.items()) if discovered else "一枚都没有")
    elif kind == "tempting_refrain":
        detail = f"歌声正在引你跟唱：【{data.get('wanted', '未知旋律')}】｜合声 {int(data.get('chorus', 0))}/3"
    elif kind == "null_horizon":
        detail = "落在它之后的攻击与破势会被虚无吞掉近半；协防不会被这道边缘削弱"
    elif kind == "null_reserve":
        detail = (
            f"【{data.get('resource', '战斗资源')}】会在 "
            f"{int(data.get('countdown', 0))} 回合后被虚无熄灭"
        )
    elif kind == "changing_form":
        detail = f"原初形态：【{data.get('form', '尚未成形')}】；连续用同方向行动会逼它再次蜕变"
    elif kind == "hellfire_heat":
        detail = f"地狱火温度 {int(data.get('heat', 0))}/6；协防借火成盾，观察让火散开"
    elif kind == "echo_choir":
        last_echo = str(data.get("last_echo", "")) or "还没有"
        detail = f"上一段回声：【{last_echo}】；重复不同动作，会得到不同结果"
    elif kind == "mist_hunt":
        marked = max(0, int(data.get("marked", 0)))
        obscurity = max(0, int(data.get("obscurity", 0)))
        detail = (
            f"真正声源还能锁住 {marked} 拍"
            if marked else
            f"雾层 {obscurity}/2；强袭扫雾、协防听声、观察锁定"
        )
    elif kind == "shadow_replay":
        stored = str(data.get("stored", "")) or "还没留下旧影"
        detail = f"魂影记着：【{stored}】；换招避开，或用对应方向战技斩掉旧影"
    else:
        detail = "战场正在变化"
    return f"🧭【{data.get('title', '战场异状')}】\n{detail}"


def _adaptive_slot_for_tactic(tactic: str, role: str) -> str:
    if tactic == "破位战技" or role == "强袭猛攻":
        return "weapon"
    if tactic == "反击战技" or role == "稳固协防":
        return "armor"
    return "charm"


def _adaptive_blocked_tactics(state: T_State) -> set[str]:
    blocked: set[str] = set()
    sources = [dict(state.get("turn_combat") or {})]
    units = state.get("omen_enemy_units")
    if isinstance(units, list):
        active_index = int(state.get("omen_active_enemy", 0))
        sources.extend(
            dict(unit.get("enemy_state") or {})
            for index, unit in enumerate(units)
            if index != active_index
            and int(dict(unit.get("enemy_state") or {}).get("enemy_hp", 0)) > 0
        )
    for source in sources:
        data = dict(source.get("adaptive_rule") or {})
        if data.get("kind") == "muted_shadow" and data.get("blocked"):
            blocked.add(str(data["blocked"]))
        if data.get("kind") == "ink_commands":
            blocked.update(
                role for role, value in dict(data.get("ink") or {}).items()
                if int(value) >= 2
            )
    return blocked


def _adaptive_art_block_reason(tactic: str, state: T_State) -> str:
    turn = dict(state.get("turn_combat") or {})
    data = dict(turn.get("adaptive_rule") or {})
    kind = str(data.get("kind", ""))
    slot = {"破位战技": "weapon", "反击战技": "armor", "净律战技": "charm"}.get(tactic, "")
    if not slot:
        return ""
    if kind == "gear_heat" and int(dict(data.get("heat") or {}).get(slot, 0)) >= 2:
        return "这件装备已经烫得接不住战技了；先换一种基础行动降温"
    if kind == "stolen_slot" and data.get("slot") == slot and not data.get("restored"):
        return "这件装备的记忆还在敌人手里；用对应的基础行动把它抢回来"
    if kind == "copy_and_corrupt" and data.get("corrupted") == slot and not data.get("restored"):
        return "这件装备的纹路还缺着一块；用对应的基础行动把它接回去"
    if (
        kind == "moving_seal"
        and data.get("resource") == "战技"
        and not data.get("broken")
        and not data.get("battle_art_unsealed")
    ):
        return "战技的光被封住了；先用这一拍显示的钥匙行动破开封锁"
    return ""


def _adaptive_numeric_choice(choice: str, state: T_State) -> str:
    turn = dict(state.get("turn_combat") or {})
    data = dict(turn.get("adaptive_rule") or {})
    # 数字始终对应固定的三种基础战术。怪物可以污染战场信息，不能偷偷
    # 改写玩家刚输入的按钮含义。
    return choice


def _apply_adaptive_player_rule(
    monster_id: str, actual_tactic: str, role: str, target_part: dict | None,
    state: T_State, turn: dict, outgoing: int, generated_shield: int,
    poise_damage: int, *, observation_success: bool,
) -> tuple[int, int, int, list[str]]:
    data = dict(turn.get("adaptive_rule") or {})
    kind = str(data.get("kind", ""))
    if not kind:
        return outgoing, generated_shield, poise_damage, []
    roles = ["强袭猛攻", "稳固协防", "观察弱点"]
    base_action = actual_tactic in roles
    previous_role = str(turn.get("last_player_role", ""))
    messages: list[str] = []
    data["incoming_multiplier"] = 1.0
    data["incoming_flat"] = 0

    if kind == "muted_shadow" and base_action:
        data["blocked"] = role
        messages.append(f"🌑 影子含住了【{role}】的声音；下一拍不能再走同一条路。")
    elif kind == "corrupted_signal" and base_action:
        corrupted = str(data.get("corrupted", ""))
        if role == "观察弱点" and observation_success:
            data["decoded"] = True
            messages.append("🔎 年年按住最早闪动的光点，真正的裂口终于从残影后露了出来。")
        elif role == corrupted:
            if data.get("decoded"):
                outgoing = int(round(outgoing * 1.35))
                poise_damage += 8
                messages.append("⚡ 错误光点已经被看穿，你们反踩进裂口：伤害提高 35%，破势增加 8。")
                data.update({
                    "corrupted": random.choice([value for value in roles if value != corrupted]),
                    "decoded": False,
                })
            else:
                outgoing = int(round(outgoing * 0.60))
                generated_shield = int(round(generated_shield * 0.60))
                data["incoming_flat"] = 8
                messages.append("⚠️ 光点把落脚处挪开了：伤害与护盾只剩 60%，反扑增加 8。")
    elif kind == "gaze_habit":
        if data.pop("vulnerable_next", False):
            outgoing = int(round(outgoing * 1.35))
            poise_damage += 10
            messages.append("👁️ 巨眼刚才盯得太狠，这一拍还没合上；伤害提高 35%，额外削去 10 点破势。")
        gaze = int(data.get("gaze", 0)) + 1 if data.get("watched") == role else 0
        if gaze:
            outgoing = int(round(outgoing * 0.82))
            data["incoming_flat"] = 6 * gaze
            messages.append(f"👁️ 巨眼顺着熟悉动作追了上来：伤害降低 18%，反扑将增加 {6 * gaze}。")
        if gaze >= 2:
            turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - 1)
            gaze = 0
            data["vulnerable_next"] = True
            messages.append("👁️ 两道视线重合，连携散掉 1 点；巨眼也撑得无法合拢，下一拍会暴露。")
        data.update({"gaze": gaze, "watched": role})
    elif kind == "gear_heat":
        slot = _adaptive_slot_for_tactic(actual_tactic, role)
        heat = dict(data.get("heat") or {})
        old_heat = int(heat.get(slot, 0))
        for other in heat:
            if other != slot:
                heat[other] = max(0, int(heat.get(other, 0)) - 1)
        heat[slot] = min(2, old_heat + 1)
        if old_heat >= 2:
            outgoing = int(round(outgoing * 0.72))
            generated_shield = int(round(generated_shield * 0.72))
            messages.append("⚙️ 齿轮咬住发烫的装备，这一拍的伤害与护盾都降低 28%。")
        data["heat"] = heat
    elif kind == "catnip_frenzy":
        frenzy = int(data.get("frenzy", 0))
        if role == "强袭猛攻":
            frenzy = min(5, frenzy + 2)
        elif role == "稳固协防":
            frenzy = max(0, frenzy - 2)
        else:
            frenzy = max(0, frenzy - 1)
        outgoing = int(round(outgoing * (1.0 + 0.06 * frenzy)))
        data["incoming_multiplier"] = 1.0 + 0.08 * frenzy
        data["frenzy"] = frenzy
        messages.append(f"🌿 猫薄荷的甜气涨到 {frenzy}/5；你们与它的伤害都跟着变重。")
    elif kind == "rotating_fortress" and target_part and not target_part.get("core"):
        if str(target_part.get("key", "")) == str(data.get("exposed", "")):
            outgoing = int(round(outgoing * 1.40))
            poise_damage += 8
            messages.append("🏰 这一击钻进守卫转身留下的缺口，目标伤害提高 40%。")
        else:
            outgoing = int(round(outgoing * 0.65))
            messages.append("🏰 红光落在另一面厚甲上，目标伤害只剩 65%。")
        externals = [part["key"] for part in turn.get("parts", []) if not part.get("core") and int(part.get("hp", 0)) > 0]
        if not data.get("exposed_locked"):
            data["exposed"] = random.choice(externals) if externals else ""
    elif kind == "wandering_error":
        law = str(data.get("law", ""))
        if law == "猛攻也会长出护盾" and role == "强袭猛攻":
            generated_shield += 12
            messages.append("🧩 错误把猛攻末尾写成了守势，额外留下 12 点护盾。")
        elif law == "协防会震伤双方" and role == "稳固协防":
            outgoing += 14
            data["incoming_flat"] = 8
            messages.append("🧩 盾面同时向两边震开：伤害增加 14，反扑也会增加 8。")
        elif law == "观察会打乱连携" and role == "观察弱点":
            old_combo = int(turn.get("combo_points", 0))
            turn["combo_points"] = 3 - old_combo
            messages.append(f"🧩 连携被倒着写了一遍：{old_combo} 变成 {3 - old_combo}。")
        data["law"] = random.choice(("猛攻也会长出护盾", "协防会震伤双方", "观察会打乱连携"))
    elif kind == "chaos_dice":
        dice = [random.randint(1, 6), random.randint(1, 6)]
        if role == "强袭猛攻":
            dice[0] = max(dice[0], random.randint(3, 6))
        elif role == "稳固协防" and sum(dice) % 2:
            dice[1] = min(6, dice[1] + 1)
        elif role == "观察弱点":
            low = dice.index(min(dice))
            dice[low] = random.randint(1, 6)
        total = sum(dice)
        if dice[0] == dice[1]:
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            messages.append(f"🎲 两枚骰子都停在 {dice[0]}：连携增加 1 点。")
        elif total >= 9:
            outgoing = int(round(outgoing * 1.30))
            messages.append(f"🎲 点数 {total}，这一次伤害提高 30%。")
        elif total <= 4:
            data["incoming_flat"] = 10
            messages.append(f"🎲 点数只有 {total}，小丑的反扑会增加 10。")
    elif kind == "stolen_slot":
        slot = str(data.get("slot", ""))
        if not data.get("restored") and _adaptive_slot_for_tactic(actual_tactic, role) == slot:
            progress = min(2, int(data.get("progress", 0)) + int(base_action))
            data["progress"] = progress
            outgoing = int(round(outgoing * 0.80))
            generated_shield = int(round(generated_shield * 0.80))
            if progress >= 2:
                data["restored"] = True
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
                messages.append("👻 年年从残影里一把拽回装备记忆，连携增加 1 点！")
            else:
                messages.append("👻 装备轮廓还缺着一块；对应行动只发挥 80%，再碰一次就能抢回。")
    elif kind == "ink_commands" and base_action:
        ink = dict(data.get("ink") or {})
        bait = str(data.pop("ink_bait", ""))
        if bait and bait != role:
            outgoing = int(round(outgoing * 1.25))
            poise_damage += 8
            ink[bait] = 0
            messages.append(f"🖋️ 墨迹还在追着【{bait}】，你突然换招；伤害提高 25%，额外削去 8 点破势。")
        for other in roles:
            if other != role:
                ink[other] = max(0, int(ink.get(other, 0)) - 1)
        ink[role] = min(2, int(ink.get(role, 0)) + 1)
        data["ink"] = ink
        if ink[role] >= 2:
            if data.pop("ink_cleanse", False):
                ink[role] = 0
                messages.append("💧【无名神之泪】第一次写满的墨迹被泪光擦掉，这一招没有受封。")
                _record_named_equipment_trigger(turn, "无名神之泪", "擦除封墨", 1, "次", "墨迹首次写满")
            else:
                data["ink_bait"] = role
                messages.append(f"🖋️【{role}】已经被墨迹写满。下一拍换招，可以趁它追错字反打。")
    elif kind == "action_debt":
        debt = int(data.get("debt", 0))
        if actual_tactic in BATTLE_ARTS and debt:
            outgoing = int(round(outgoing * (1.0 + 0.10 * debt)))
            data["incoming_flat"] = 4 * debt
            messages.append(f"📚 战技把 {debt} 页欠账一起撕下来：伤害提高 {10 * debt}%，反扑增加 {4 * debt}。")
            debt = 0
        else:
            debt = min(3, debt + 1) if previous_role == role else max(0, debt - 1)
        if debt >= 3:
            turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - 1)
            data["incoming_flat"] = 12
            debt = 1
            messages.append("📚 欠下的书页一起追来：连携散掉 1 点，这拍反扑增加 12。")
        data["debt"] = debt
    elif kind == "collector_heist" and base_action:
        exposure = int(data.get("exposure", 1))
        if role == "强袭猛攻":
            exposure = min(3, exposure + 1)
        elif role == "稳固协防":
            exposure = max(0, exposure - 1)
        elif observation_success:
            exposure = max(0, exposure - 1)
        data["exposure"] = exposure
        state["collector_theft_chance"] = {
            0: 0.35, 1: 0.60, 2: 0.80, 3: 1.00
        }[exposure]
        messages.append(
            {
                0: "🎒 背包扣已经压紧；战败时被盗风险降到最低。",
                1: "🎒 收藏家还在试探背包扣。",
                2: "⚠️ 猛攻时袋口露了出来，被盗风险升高。",
                3: "⚠️ 收藏家已经盯死背包，战败时一定会出手。",
            }[exposure]
        )
    elif kind == "watcher_decoy" and base_action:
        watched = str(data.get("watched", ""))
        if role == watched:
            outgoing = int(round(outgoing * 0.70))
            generated_shield = int(round(generated_shield * 0.75))
            data["incoming_flat"] = 14
            data["decoys"] = []
            messages.append(
                f"👁️ 它一直等着【{role}】：伤害只剩 70%，护盾只剩 75%，反扑增加 14。"
            )
        else:
            decoys = [
                str(value) for value in data.get("decoys", [])
                if str(value) and str(value) != watched
            ]
            if role not in decoys:
                decoys.append(role)
            if len(set(decoys)) >= 2:
                data["watched"] = role
                data["decoys"] = []
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
                messages.append(
                    "🐾 年年故意把两道假动作留在它眼前，视线终于追错了方向；连携增加 1。"
                )
            else:
                data["decoys"] = decoys
                messages.append("👁️ 视线偏开了一点；再从另一条路递一次假动作，就能把它骗走。")
    elif kind == "dream_depth":
        depth = int(data.get("depth", 0))
        deep_observation = (
            depth >= 4 and role == "观察弱点" and observation_success
        )
        if deep_observation:
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            poise_damage += 10
            depth = 2
            messages.append("👁️ 年年从深梦里揪住一缕真影：连携增加 1，破势增加 10。")
        else:
            if role == "强袭猛攻":
                depth = min(5, depth + 1)
            elif role == "稳固协防":
                depth = max(0, depth - 1)
            elif observation_success:
                depth = max(0, depth - 2)
        if not deep_observation and depth <= 0 and role in {"稳固协防", "观察弱点"}:
            generated_shield += 16
            data["incoming_multiplier"] = 0.72
            depth = 2
            messages.append("🌤️ 年年抓住浅梦裂开的那一瞬，把你往清醒处一拽：护盾增加 16，这拍反扑降低 28%。")
        elif not deep_observation and depth >= 5 and role == "强袭猛攻":
            outgoing = int(round(outgoing * 1.45))
            poise_damage += 12
            data["incoming_flat"] = 18
            depth = 2
            messages.append("🌑 你们主动踩进最深的噩梦，把裂口从里面撕开：伤害提高 45%，破势增加 12，反扑增加 18。")
        elif not deep_observation:
            outgoing = int(round(outgoing * (1.0 + 0.06 * depth)))
            data["incoming_multiplier"] = 1.0 + 0.08 * depth
        data["depth"] = depth
    elif kind == "muse_chains" and base_action:
        chains = dict(data.get("chains") or {})
        effect = str(chains.pop(role, ""))
        if effect == "怒火":
            outgoing = int(round(outgoing * 1.30))
            data["incoming_flat"] = 12
        elif effect == "铁壁":
            outgoing = int(round(outgoing * 0.75))
            generated_shield += 16
        elif effect == "回声":
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            poise_damage += 8
        if effect:
            messages.append(
                {
                    "怒火": "🔥 怒火链断开：伤害提高 30%，反扑增加 12。",
                    "铁壁": "🛡️ 铁壁链断开：护盾增加 16，这拍伤害只剩 75%。",
                    "回声": "🎶 回声链断开：连携增加 1，破势增加 8。",
                }[effect]
            )
            if not chains:
                poise_damage += 12
                data["incoming_multiplier"] = 0.75
                messages.append("⛓️ 三条锁链全落了地，缪斯夺回半拍呼吸：破势增加 12，这拍反扑降低 25%。")
        data["chains"] = chains
    elif kind == "copied_relic" and not data.get("broken"):
        copied_slot = str(data.get("slot", ""))
        copied_role = {"weapon": "强袭猛攻", "armor": "稳固协防", "charm": "观察弱点"}.get(copied_slot, "")
        if role == copied_role:
            outgoing = int(round(outgoing * 0.68))
            generated_shield = int(round(generated_shield * 0.75))
            messages.append("🗡️ 英雄之影照着同一件信物架住动作，这一拍被明显压低。")
        else:
            progress = min(2, int(data.get("break_progress", 0)) + 1)
            data["break_progress"] = progress
            if progress >= 2:
                data["broken"] = True
                messages.append("🗡️ 两次不同方向的试探撕开旧记忆，它再也照抄不了那件信物。")
    elif kind == "hero_pattern" and not data.get("broken"):
        if role == data.get("remembered"):
            outgoing = int(round(outgoing * 0.70))
            generated_shield = int(round(generated_shield * 0.75))
            messages.append("⚔️ 旧英雄认出了这一步，本次伤害与护盾都被压低。")
        elif base_action:
            progress = min(2, int(data.get("progress", 0)) + 1)
            data["progress"] = progress
            if progress >= 2:
                data["broken"] = True
                messages.append("⚔️ 连续两次换招打乱了旧记忆，它已经跟不上你的动作。")
    elif kind == "reality_integrity":
        integrity = int(data.get("integrity", 0))
        breached = integrity <= 0
        if breached and role == "观察弱点" and observation_success:
            outgoing = int(round(outgoing * 1.50))
            poise_damage += 20
            integrity = 3
            messages.append("🪟 年年从彻底裂开的现实里抓住一条近路：伤害提高 50%，额外削去 20 点破势。")
        elif role == "强袭猛攻" or actual_tactic in BATTLE_ARTS:
            integrity = max(0, integrity - 2)
        elif role == "稳固协防":
            integrity = min(int(data.get("maximum", 6)), integrity + 1)
        elif observation_success:
            integrity = min(int(data.get("maximum", 6)), integrity + 2)
        if integrity <= 1:
            outgoing = int(round(outgoing * 1.35))
            data["incoming_multiplier"] = 1.45
        elif integrity >= 5:
            generated_shield = int(round(generated_shield * 1.25))
            outgoing = int(round(outgoing * 0.82))
        data["integrity"] = integrity
    elif kind == "stored_time":
        if role == "稳固协防":
            data["release_next"] = True
            messages.append("🚪 门缝里扣住的光被守势撬开；下一拍装备的速度会全部回来。")
    elif kind == "missing_rule":
        missing = str(data.get("missing", ""))
        if missing == "伤害":
            outgoing = int(round(outgoing * 0.25))
        elif missing == "护盾":
            generated_shield = 0
        elif missing == "连携":
            data["suppress_combo"] = True
        elif missing == "异状":
            data["suppress_status"] = True
        messages.append(f"❔ 第四号异常吞掉了【{missing}】的一大块作用。")
        data["missing"] = random.choice(("伤害", "护盾", "连携", "异状"))
    elif kind == "learning_drone":
        counts = dict(data.get("counts") or {})
        if data.get("role") == role:
            outgoing = int(round(outgoing * 0.72))
            generated_shield = int(round(generated_shield * 0.72))
            data["incoming_flat"] = 8
            messages.append("🐾 追击单元猜中了习惯：这一拍发挥降低 28%，反扑增加 8。")
        counts[role] = int(counts.get(role, 0)) + 1
        data["counts"] = counts
        highest = max(counts.values())
        data["role"] = random.choice([name for name, value in counts.items() if value == highest])
    elif kind == "player_prediction":
        if data.get("role") == role:
            outgoing = int(round(outgoing * 0.70))
            data["incoming_flat"] = 14
            messages.append("🔮 你正好走进神谕写下的那一步；伤害降低 30%，反扑增加 14。")
        else:
            generated_shield += 8
            poise_damage += 5
            messages.append("🔮 预言落空，碎掉的字给你们留下 8 点护盾与 5 点破势。")
        if not data.get("prediction_locked"):
            data["role"] = random.choice(roles)
    elif kind == "fate_threads":
        pair = list(data.get("pair") or [])
        progress = list(data.get("progress") or [])
        expected = pair[len(progress)] if len(progress) < len(pair) else ""
        if role == expected:
            progress.append(role)
            outgoing = int(round(outgoing * 1.20))
            data["incoming_multiplier"] = 1.15
            if len(progress) >= 2:
                outgoing = int(round(outgoing * 1.20))
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
                pair = random.sample(roles, 2)
                progress = []
                messages.append("🧵 两端命线都被硬扯下来：伤害再提高 20%，连携增加 1 点。")
        else:
            progress = [role] if pair and role == pair[0] else []
        data.update({"pair": pair, "progress": progress})
    elif kind == "entropy_hoard":
        entropy = int(data.get("entropy", 0))
        if int(turn.get("shield", 0)) >= 30 or int(turn.get("combo_points", 0)) >= 3 or previous_role == role:
            entropy += 1
        if actual_tactic in BATTLE_ARTS:
            entropy = max(0, entropy - 2)
        if entropy >= 3:
            data["incoming_flat"] = 14
            shield_loss = 0 if data.get("shield_hunger_disabled") else 12
            combo_loss = 0 if data.get("combo_hunger_disabled") else 1
            turn["shield"] = max(0, int(turn.get("shield", 0)) - shield_loss)
            turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - combo_loss)
            entropy = 1
            messages.append(
                f"🌀 熵爆触发：护盾 -{shield_loss}｜连携 -{combo_loss}｜反扑 +14。"
            )
        data["entropy"] = entropy
    elif kind == "typing_law" and base_action:
        draft = list(data.get("draft") or [])
        law = str(data.get("law", ""))
        if law == role:
            outgoing = int(round(outgoing * 1.25))
            generated_shield = int(round(generated_shield * 1.25))
        elif law:
            data["incoming_flat"] = 8
        draft.append(role)
        if len(draft) >= 2:
            data["law"] = draft[0] if draft[0] == draft[1] else random.choice(draft)
            data["turns"] = 2
            draft = []
            messages.append(f"⌨️ 两笔落定，战场暂时偏向【{data['law']}】。")
        elif law:
            turns_left = max(0, int(data.get("turns", 0)) - 1)
            data["turns"] = turns_left
            if not turns_left:
                data["law"] = ""
        data["draft"] = draft
    elif kind == "abyss_contract" and not data.get("contract_disabled"):
        offer = str(data.get("offer", ""))
        if role == "强袭猛攻":
            if offer == "用生命换锋芒":
                contract_cost = min(10, max(0, int(turn.get("player_hp", 0)) - 1))
                _apply_player_hp_damage(turn, contract_cost)
                outgoing = int(round(outgoing * 1.45))
            elif offer == "用护盾换连携":
                turn["shield"] = max(0, int(turn.get("shield", 0)) - 18)
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            else:
                paid = min(1, int(turn.get("combo_points", 0)))
                turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - paid)
                healed = min(
                    18 * paid,
                    max(0, int(turn.get("max_player_hp", 100)) - int(turn.get("player_hp", 0))),
                )
                turn["player_hp"] = int(turn.get("player_hp", 0)) + healed
            messages.append(f"🎰 你接下了“{offer}”，筹码当场兑现。")
        elif role == "稳固协防":
            data["enemy_heal"] = 6
            generated_shield += 8
            messages.append("🎰 你把赌约推了回去；荷官收走一点余息，你们多稳住 8 点护盾。")
        elif not data.get("offer_locked"):
            data["offer"] = random.choice(("用生命换锋芒", "用护盾换连携", "用连携换恢复"))
            messages.append("🎰 年年把筹码翻了个面，荷官不得不换了一份赌约。")
    elif kind == "random_melody":
        melody = list(data.get("melody") or [])
        progress = list(data.get("progress") or [])
        expected = melody[len(progress)] if len(progress) < len(melody) else ""
        if role == expected:
            progress.append(role)
            if len(progress) >= 3:
                outgoing = int(round(outgoing * 1.45))
                data["incoming_multiplier"] = 0.45
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
                melody = random.sample(roles, 3)
                progress = []
                messages.append("🎼 三段旋律被完整接回，伤害提高 45%，这一拍的反击也被压低。")
        else:
            progress = [role] if melody and role == melody[0] else []
            if not data.get("wrong_note_disabled"):
                data["incoming_flat"] = int(data.get("incoming_flat", 0)) + 8
                messages.append("🎼 旋律接错了，终音会追加 8 点反扑。")
        if len(progress) == 0 and data.get("melody_locked"):
            melody = list(data.get("melody") or melody)
        data.update({"melody": melody, "progress": progress})
    elif kind == "copy_and_corrupt":
        slot = _adaptive_slot_for_tactic(actual_tactic, role)
        if slot == data.get("copied") and not data.get("copied_disabled"):
            data["incoming_flat"] = 10
        if slot == data.get("corrupted") and not data.get("restored"):
            repair = min(2, int(data.get("repair", 0)) + int(base_action))
            data["repair"] = repair
            outgoing = int(round(outgoing * 0.78))
            generated_shield = int(round(generated_shield * 0.78))
            if repair >= 2:
                data["restored"] = True
                messages.append("🧬 年年把缺掉的纹路按回原位；这件装备重新亮了起来。")
    elif kind == "final_countdown":
        countdown = int(data.get("countdown", 0))
        if role == "强袭猛攻":
            countdown -= 1
        elif role == "稳固协防":
            pass
        elif observation_success:
            countdown = min(5, countdown + 2)
        elif not data.get("failed_observation_safe"):
            countdown -= 1
        if data.get("scale_broken") and role == str(_intent_data(str(turn.get("enemy_intent", "assault"))).get("counter", "")):
            countdown = min(5, countdown + 1)
        if countdown <= 0:
            data["incoming_flat"] = 25
            countdown = random.randint(3, 5)
            messages.append("⌛ 终点刻度归零，透明视线提前压下 25 点额外反扑。")
        data["countdown"] = countdown
    elif kind == "moving_seal" and not data.get("permanently_broken"):
        if not data.get("broken") and role == data.get("key_role"):
            resource = str(data.get("resource", ""))
            data["broken"] = True
            if resource == "护盾":
                generated_shield += 14
            elif resource == "连携":
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            elif resource == "异状":
                statuses_now = dict(turn.get("player_statuses", {}))
                if statuses_now:
                    statuses_now.pop(next(iter(statuses_now)), None)
                    turn["player_statuses"] = statuses_now
            messages.append(f"🔒 钥匙动作嵌进封口，被扣住的【{resource}】重新流了回来。")
        elif data.get("broken"):
            data.update({"resource": random.choice(("护盾", "连携", "战技", "异状")), "key_role": random.choice(roles), "broken": False})
    elif kind == "random_oath" and base_action:
        oath = str(data.get("oath", ""))
        seen = list(data.get("seen") or [])
        fulfilled = False
        broken = False
        if oath == "不重复上一招":
            broken = bool(previous_role and previous_role == role)
            fulfilled = bool(previous_role and previous_role != role)
        elif oath == "带着护盾行动":
            fulfilled = int(turn.get("shield", 0)) > 0
            broken = not fulfilled
        else:
            if role not in seen:
                seen.append(role)
            fulfilled = len(seen) >= 3
        if fulfilled:
            outgoing = int(round(outgoing * 1.20))
            if len(seen) >= 3:
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
                seen = []
        if broken:
            if data.get("oath_mercy") and not data.get("oath_mercy_used"):
                data["oath_mercy_used"] = True
                messages.append("🩸 血铁裂口接住第一次违誓，没有追加反扑。")
            else:
                data["incoming_flat"] = 10
        data["seen"] = seen
    elif kind == "prospect_target" and target_part and not target_part.get("core"):
        if str(target_part.get("key", "")) == str(data.get("target", "")):
            outgoing = int(round(outgoing * 1.35))
            heat = (
                0 if data.get("heat_disabled")
                else min(3, int(data.get("heat", 0)) + 1)
            )
            data["heat"] = heat
            data["incoming_flat"] = heat * 4
            messages.append(f"⛏️ 勘探红光追进矿层，目标伤害提高 35%；过热升到 {heat}/3。")
            externals = [part["key"] for part in turn.get("parts", []) if not part.get("core") and int(part.get("hp", 0)) > 0]
            if not data.get("target_locked"):
                data["target"] = random.choice(externals) if externals else ""
        else:
            data["heat"] = max(0, int(data.get("heat", 0)) - 1)
    elif kind == "yin_yang_balance":
        polarity = int(data.get("polarity", 0))
        if role == "强袭猛攻":
            polarity = min(2 if data.get("yang_broken") else 3, polarity + 1)
        elif role == "稳固协防":
            polarity = max(-2 if data.get("yin_broken") else -3, polarity - 1)
        elif role == "观察弱点":
            polarity = -polarity
        if polarity == 0:
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            generated_shield += 8
            messages.append("☯️ 两面回到中央，裁定余力留下 1 点连携与 8 点护盾。")
            polarity = random.choice((-2, -1, 1, 2))
        elif abs(polarity) >= 3:
            data["incoming_flat"] = 16
            outgoing = int(round(outgoing * 0.75))
        data["polarity"] = polarity
    elif kind == "constellation":
        stars = list(data.get("stars") or [])
        if actual_tactic in BATTLE_ARTS and len(stars) >= 2:
            generated_shield += 10 * len(stars)
            poise_damage += 6 * len(stars)
            messages.append(
                f"🌟 战技提前收拢 {len(stars)} 处星位：护盾增加 {10 * len(stars)}，"
                f"额外削去 {6 * len(stars)} 点破势。"
            )
            stars = []
        elif base_action and role == data.get("eclipsed"):
            outgoing = int(round(outgoing * 0.75))
            messages.append("🌟 这一处星位正被暗影遮住，行动只发挥 75%。")
        elif base_action and role not in stars:
            stars.append(role)
        if len(stars) >= 3:
            outgoing = int(round(outgoing * 1.35))
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            stars = []
            messages.append("🌟 三处星位同时亮起，伤害提高 35%，连携增加 1 点。")
        data.update({"stars": stars, "eclipsed": random.choice(roles)})
    elif kind == "unknown_runes" and base_action:
        effect = str(dict(data.get("runes") or {}).get(role, ""))
        discovered = dict(data.get("discovered") or {})
        discovered[role] = effect
        if effect == "锋刃":
            outgoing = int(round(outgoing * 1.25))
        elif effect == "守护":
            generated_shield += 14
        elif effect == "破甲":
            poise_damage += 12
        data["discovered"] = discovered
        messages.append(f"🔯【{role}】擦亮的是“{effect}”符文；这次战斗里它不会再换。")
    elif kind == "tempting_refrain":
        chorus = int(data.get("chorus", 0))
        if role == data.get("wanted"):
            outgoing = int(round(outgoing * 1.22))
            chorus += 1
        else:
            chorus = max(0, chorus - 1)
        if chorus >= 3:
            data["incoming_flat"] = 24
            _add_turn_status(turn, "困倦", turns=1)
            chorus = 0
            messages.append("🎶 三次跟唱叠成副歌，歌声反过来压下 24 点，并留下困倦。")
        data.update({"chorus": chorus, "wanted": random.choice(roles)})
    elif kind == "null_horizon":
        # 真实结算要等行动顺序确定；这里仅留下本拍采用的方向。
        data["last_role"] = role
    elif kind == "null_reserve":
        # 资源在回合末结算，玩家能从状态卡提前看到目标与剩余回合。
        pass
    elif kind == "changing_form":
        resisted = {"烈火": "强袭猛攻", "深潮": "稳固协防", "长风": "观察弱点"}
        if role == resisted.get(str(data.get("form", ""))):
            outgoing = int(round(outgoing * 0.68))
            generated_shield = int(round(generated_shield * 0.80))
        same_count = int(data.get("same_count", 0)) + 1 if previous_role == role else 1
        if same_count >= 2:
            forms = [name for name in ("烈火", "深潮", "长风") if name != data.get("form")]
            data["form"] = random.choice(forms)
            same_count = 0
            messages.append("🫧 相同方向的力量把它逼散，原初灵体换了一副形态。")
        data["same_count"] = same_count
    elif kind == "hellfire_heat":
        heat = int(data.get("heat", 0))
        if role == "强袭猛攻":
            heat = min(6, heat + 2)
        elif role == "稳固协防":
            vented = min(2, heat)
            heat -= vented
            generated_shield += vented * 7
        else:
            heat = max(0, heat - (3 if observation_success else 1))
        outgoing = int(round(outgoing * (1.0 + 0.05 * heat)))
        data["incoming_multiplier"] = 1.0 + 0.07 * heat
        if heat >= 6:
            _add_turn_status(turn, "灼伤", turns=2, damage=6)
            messages.append("🔥 火温顶到尽头，热浪留下了灼伤。")
        data["heat"] = heat
    elif kind == "echo_choir":
        last_echo = str(data.get("last_echo", ""))
        if last_echo == role:
            if role == "强袭猛攻":
                outgoing = int(round(outgoing * 1.20))
                data["incoming_flat"] = 10
                turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
                messages.append("🔊 猛攻回声和爪光一起扑下：伤害提高 20%，连携 +1，反扑也会增加 10。")
            elif role == "稳固协防":
                generated_shield += 14
                messages.append("🔊 防线被回声重新唱了一遍，额外获得 14 点护盾。")
            elif observation_success:
                poise_damage += 10
                messages.append("🔊 两次观察叠出真正的原声，额外削去 10 点破势。")
        if base_action:
            data["last_echo"] = role
    elif kind == "mist_hunt":
        marked = max(0, int(data.get("marked", 0)))
        obscurity = max(0, int(data.get("obscurity", 0)))
        if marked:
            outgoing = int(round(outgoing * 1.25))
            poise_damage += 6
            marked -= 1
            messages.append("🎤 真正声源还被圈着：伤害提高 25%，额外削去 6 点破势。")
        elif role == "观察弱点" and observation_success:
            marked = 2
            obscurity = max(0, obscurity - 1)
            messages.append("🎤 年年按住雾里唯一没有回声的位置：“抓到啦！两拍之内，它跑不掉喵！”")
        elif role == "稳固协防":
            data["listening"] = True
            generated_shield += 6
            messages.append("🎤 你们停在原地听完一轮假声，额外获得 6 点护盾；下一拍会锁住声源。")
        elif role == "强袭猛攻" and obscurity:
            obscurity -= 1
            outgoing = int(round(outgoing * 0.80))
            messages.append(f"🎤 爪光扫掉一层雾，伤害只发挥 80%；雾层还剩 {obscurity}/2。")
        data.update({"marked": marked, "obscurity": obscurity})
    elif kind == "shadow_replay":
        stored = str(data.get("stored", ""))
        if stored and stored == role:
            if data.pop("mirror_guard", False):
                generated_shield += 10
                messages.append("🪞【万象镜界】第一次魂影复写照进空镜，反而留下 10 点护盾。")
                _record_named_equipment_trigger(turn, "万象镜界", "空镜护盾", 10, "护盾", "首次魂影复写")
            elif role == "观察弱点" and observation_success:
                poise_damage += 8
                messages.append("🦋 年年从旧影里揪出慢半拍的那只，额外削去 8 点破势。")
            elif actual_tactic in BATTLE_ARTS:
                outgoing = int(round(outgoing * 1.20))
                poise_damage += 8
                messages.append("🦋 对应方向的战技斩穿旧影：伤害提高 20%，额外削去 8 点破势。")
            else:
                data["incoming_flat"] = 14
                turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - 1)
                messages.append("🦋 魂影复写了相同动作：反扑增加 14，连携散掉 1 点。")
        if base_action:
            data["stored"] = role

    turn["adaptive_rule"] = data
    return outgoing, generated_shield, poise_damage, messages


def _apply_adaptive_enemy_rule(
    state: T_State, turn: dict, incoming: int, *, enemy_interrupted: bool,
) -> tuple[int, list[str]]:
    data = dict(turn.get("adaptive_rule") or {})
    if not data:
        return incoming, []
    messages: list[str] = []
    if not enemy_interrupted:
        incoming = int(round(incoming * float(data.get("incoming_multiplier", 1.0))))
        incoming += max(0, int(data.get("incoming_flat", 0)))
    if data.pop("suppress_combo", False):
        turn["combo_points"] = 0
        messages.append("❔ 这一拍本该留下的连携被第四号异常抹掉了。")
    if data.pop("suppress_status", False):
        turn["adaptive_suppress_status"] = True
        messages.append("❔ 这一拍本该附着的异状被第四号异常吞掉了。")
    enemy_heal = max(0, int(data.pop("enemy_heal", 0)))
    if enemy_heal and not enemy_interrupted:
        healed = min(enemy_heal, max(0, int(turn.get("max_enemy_hp", 100)) - int(turn.get("enemy_hp", 0))))
        turn["enemy_hp"] = int(turn.get("enemy_hp", 0)) + healed
        _sync_core_turn_part(
            str(state.get("active_omen_monster_id") or state.get("monster_id", "")),
            state, turn,
        )
        messages.append(f"🎰 荷官从退回的赌约里收走 {healed} 点余息。")
    turn["adaptive_rule"] = data
    return max(0, incoming), messages


def _finish_adaptive_round(turn: dict) -> list[str]:
    data = dict(turn.get("adaptive_rule") or {})
    kind = str(data.get("kind", ""))
    messages: list[str] = []
    if kind == "resource_hunger":
        shield = max(0, int(turn.get("shield", 0)))
        combo = max(0, int(turn.get("combo_points", 0)))
        if shield >= combo * 15 and shield:
            eaten = min(18, shield)
            turn["shield"] = shield - eaten
            messages.append(f"🐋 幼兽一口咬走最显眼的 {eaten} 点护盾。")
        elif combo:
            turn["combo_points"] = combo - 1
            messages.append("🐋 幼兽吞掉 1 点连携。")
    elif kind == "stored_time":
        if data.get("released"):
            data["released"] = False
        elif data.pop("release_next", False):
            data["released"] = True
    elif kind == "null_reserve":
        countdown = max(0, int(data.get("countdown", 2)) - 1)
        if countdown <= 0:
            resource = str(data.get("resource", ""))
            if resource == "护盾":
                removed = min(12, max(0, int(turn.get("shield", 0))))
                turn["shield"] = max(0, int(turn.get("shield", 0)) - removed)
                messages.append(f"⬛ 虚无熄灭了 {removed} 点护盾。")
            elif resource == "连携":
                removed = min(1, max(0, int(turn.get("combo_points", 0))))
                turn["combo_points"] = max(0, int(turn.get("combo_points", 0)) - removed)
                messages.append(f"⬛ 虚无熄灭了 {removed} 点连携。")
            else:
                cooldowns = dict(turn.get("skill_cooldowns", {}))
                ready = [name for name, value in cooldowns.items() if int(value) <= 0]
                if ready:
                    skill_name = random.choice(ready)
                    cooldowns[skill_name] = 1
                    turn["skill_cooldowns"] = cooldowns
                    messages.append(f"⬛【{_battle_art_display_name(skill_name)}】被虚无压暗 1 回合。")
                else:
                    messages.append("⬛ 战技都还没亮起，虚无这次没有熄灭任何东西。")
            choices = [name for name in ("护盾", "连携", "战技") if name != resource]
            data["resource"] = random.choice(choices)
            countdown = 2
        data["countdown"] = countdown
    elif kind == "mist_hunt" and data.pop("listening", False):
        data["marked"] = max(1, int(data.get("marked", 0)))
        messages.append("🎤 假声散开以后，真正的呼吸留在原地；下一拍声源会被锁住。")
    turn["adaptive_rule"] = data
    return messages

TURN_FEATURED_MONSTERS = TACTICAL_MECHANIC_MONSTERS | set(TURN_PART_PROFILES) | set(ADAPTIVE_MONSTER_RULES) | {
    "echoing_pixie", "mist_singer", "silent_watcher", "starforged_guardian",
    "chaos_lullaby", "scribe_of_fate", "the_unwritten_god",
}

TACTICAL_BATTLEFIELDS = {
    "glitched_mimic": "碎币陷坑",
    "origami_dragon": "回卷纸风",
    "chrono_wasp": "失拍钟纹",
    "grief_harvester": "低语悲雨",
    "obsidian_golem": "重甲反震",
    "starforged_guardian": "残星回廊",
    "voracious_archive": "倒页书海",
    "paradox_engine": "逆律机房",
    "echoing_nightmare": "回声暗廊",
    "crystalline_cactoid": "晶砂荒地",
    "echoing_pixie": "重叠音谷",
    "spirit_of_the_emerald_ancient": "翡翠根庭",
    "mist_singer": "失声雾台",
    "deepdream_jellyfish": "沉梦潮池",
    "mirror_realm_phantom": "碎镜长廊",
    "stardust_siren": "缚星歌台",
    "guardian_drake": "坠星巢台",
    "oblivion_reaper": "遗忆荒径",
    "primordial_chimera": "始源兽庭",
    "sands_of_time_wyrm": "双时砂海",
    "gluttonous_slime": "黏液食窟",
    "silent_watcher": "无声视界",
    "moonlit_moth": "眠月花庭",
    "moonshadow_moth": "倒影蝶群",
    "chaos_lullaby": "永眠摇篮",
    "scribe_of_fate": "续写长桌",
    "the_unwritten_god": "空白页界",
}

TACTICAL_BATTLEFIELD_DETAILS = {
    "glitched_mimic": "箱盖张开时会反咬背包",
    "origami_dragon": "拆下的纸甲会化成飞刃",
    "chrono_wasp": "出手会晚一息落下",
    "grief_harvester": "猛攻会喂大悲潮",
    "obsidian_golem": "砸空的重拳会反震重甲",
    "starforged_guardian": "猛攻会波及身后的残星",
    "voracious_archive": "书页会抄录重复招式",
    "paradox_engine": "每拆一层架势，规矩都会翻转",
    "echoing_nightmare": "上一招会从身后返回",
    "crystalline_cactoid": "扑空的晶刺会撞地折断",
    "echoing_pixie": "重复猛攻、协防或观察，会让回声产生三种不同结果",
    "spirit_of_the_emerald_ancient": "根须回生与树冠孢雾分别依赖对应目标",
    "mist_singer": "强袭扫雾、协防听声、观察锁定，三条路线都能找到歌者",
    "deepdream_jellyfish": "梦触、伞壳与迟缓脉冲交替出现",
    "mirror_realm_phantom": "重复招式会被镜像反射",
    "stardust_siren": "长歌倒数归零会触发缚星终章",
    "guardian_drake": "双翼破坏后俯冲会改为地面扫尾",
    "oblivion_reaper": "遗忘标记归零会进入处决",
    "primordial_chimera": "三首共享生命，先断哪一首会改变狂暴",
    "sands_of_time_wyrm": "现在与下一回合的威胁同时排队",
    "gluttonous_slime": "胶口会盯住备战补给，击破腹核可以把它吐回来",
    "silent_watcher": "它会压住已经看清的动作；依次递出另外两种假动作，可以把视线骗走",
    "moonlit_moth": "月粉逐层催眠，断翼会削弱粉尘",
    "moonshadow_moth": "魂蝶会复写旧招；观察可以识破，战技可以反斩旧影",
    "chaos_lullaby": "睡意会随错误节拍积累，醒神料理能留住一次清醒",
    "scribe_of_fate": "写进命页的行动再次使用时会被提前封住",
    "the_unwritten_god": "被删去的行动会暂时失去落点；旧证据只负责提醒，不会免疫删除",
}

GENERIC_ENEMY_INTENTS = {
    "assault": {
        "name": "蓄力扑击",
        "counter": "稳固协防",
        "clue": "年年盯着对方压低的前爪，悄悄把你往身后拽了半步：“它要扑过来了。先别跟它撞脑袋！”",
    },
    "guard": {
        "name": "收拢防线",
        "counter": "强袭猛攻",
        "clue": "年年用爪尖点了点那层越缩越紧的护壳：“它把自己团起来啦。趁还没缩成铁罐头，撞开它！”",
    },
    "conceal": {
        "name": "藏起杀意",
        "counter": "观察弱点",
        "clue": "年年的耳朵忽然转向空无一物的侧边：“嘘……真正想咬人的东西，还没露头呢。”",
    },
}

# 24～35 层优先使用各自的意图牌组；普通小怪仍保留三招短回合模板。
# counter 写的是“应对方向”，战技可以代替同方向基础行动，但不会取消观察失败代价。
ADVANCED_ENEMY_INTENTS = {
    "echo_burst": {"name": "回声爆裂", "counter": "稳固协防", "damage": 25, "clue": "空气里叠着两声同样的尖笑。年年捂住一边耳朵：“它要把上一声一起砸下来，先站稳！”"},
    "false_note": {"name": "错音藏身", "counter": "观察弱点", "damage": 18, "status": ("封印", 1, 0), "clue": "最响的那只精灵反而没有影子。年年眯起眼：“别追声音，找真正会踩出光点的那只。”"},
    "resonant_shell": {"name": "共鸣护壳", "counter": "强袭猛攻", "damage": 14, "clue": "几团回声往中间缩成薄壳。年年亮出爪尖：“趁它们还没贴牢，撞开！”"},
    "root_crush": {"name": "古根绞杀", "counter": "稳固协防", "damage": 29, "status": ("束缚", 1, 0), "clue": "土里的根须一齐绷紧。年年踩住你的鞋尖：“地下要合拢了，先护住脚！”"},
    "spore_veil": {"name": "翡翠孢雾", "counter": "观察弱点", "damage": 18, "status": ("侵蚀", 2, 6), "clue": "树冠抖落的光点没有顺风飘。年年压低耳朵：“别吸气，真正的风口藏在叶背。”"},
    "regrowth": {"name": "年轮回生", "counter": "强袭猛攻", "damage": 12, "heal": 12, "clue": "断开的树皮正往回长。年年急得用爪尖刨地：“它在补伤口，快把那圈新皮撕开！”"},
    "mist_bind": {"name": "雾歌缚步", "counter": "观察弱点", "damage": 18, "status": ("束缚", 1, 0), "clue": "歌声从没有脚印的雾里绕来。年年拽住你：“别追人影，听哪一声没有回音。”"},
    "mist_slash": {"name": "雾刃横切", "counter": "稳固协防", "damage": 25, "clue": "薄雾忽然齐腰断开一线。年年把尾巴挡到你身前：“刃已经来了，低头！”"},
    "mist_shell": {"name": "藏声雾壳", "counter": "强袭猛攻", "damage": 14, "clue": "歌声缩进一团越来越厚的雾。年年龇了龇牙：“趁它还没藏严实，冲进去！”"},
    "dream_pulse": {"name": "深梦脉冲", "counter": "观察弱点", "damage": 19, "status": ("迟缓", 1, 0), "clue": "伞盖亮起的光比心跳慢半拍。年年用额头碰了碰你：“别跟着它睡，数清下一次亮光。”"},
    "tentacle_sweep": {"name": "梦触横扫", "counter": "稳固协防", "damage": 27, "clue": "两侧梦触贴着地面绷直。年年赶紧把你往后推：“它要扫腿啦！”"},
    "phase_shell": {"name": "相位伞壳", "counter": "强袭猛攻", "damage": 14, "clue": "伞核正从透明变成实色。年年一爪拍在你手背：“现在能碰到，快！”"},
    "mirror_assault": {"name": "镜像夹击", "counter": "稳固协防", "damage": 27, "clue": "左右两面倒影同时举起武器。年年退到你背后：“一前一后都要来，靠紧本小姐！”"},
    "mirror_guard": {"name": "反光壁垒", "counter": "强袭猛攻", "damage": 15, "clue": "镜面把你们的动作照得越来越慢。年年用爪尖划出一道白痕：“沿裂纹撞，别打自己的影子！”"},
    "mirror_feint": {"name": "本相换位", "counter": "观察弱点", "damage": 20, "clue": "三张脸里只有一张眨眼慢了一瞬。年年小声数着：“一、二……最慢的那个才是真的。”"},
    "binding_song": {"name": "缚星长歌", "counter": "观察弱点", "damage": 19, "status": ("封印", 1, 0), "clue": "星弦的第三根比歌声先亮。年年按住自己的耳朵：“不是捂耳朵，是先找那根抢拍的弦！”"},
    "star_lance": {"name": "星潮突刺", "counter": "稳固协防", "damage": 28, "clue": "歌雾被挤成一束细亮的长枪。年年尾巴一炸：“要扎过来了，盾举高！”"},
    "breath_pause": {"name": "换气空拍", "counter": "强袭猛攻", "damage": 13, "clue": "歌者肩头微微抬起，星弦却暂时暗了。年年露出小虎牙：“她要换气——轮到我们吵回去！”"},
    "star_dive": {"name": "星翼俯冲", "counter": "稳固协防", "damage": 32, "status": ("灼烧", 2, 6), "clue": "两翼的星光一起往后拖长。年年抱住你的胳膊：“它要从天上砸下来，别迎头撞！”"},
    "wing_guard": {"name": "覆翼守心", "counter": "强袭猛攻", "damage": 15, "clue": "幼龙把双翼交叠在胸口，缝里还漏着光。年年点着那条缝：“没合严，狠狠干开！”"},
    "crown_seal": {"name": "星冠封律", "counter": "观察弱点", "damage": 20, "status": ("封印", 1, 0), "clue": "星冠亮了三次，只有中间那次没有声音。年年竖起耳朵：“安静的那一下才会锁住我们。”"},
    "ground_sweep": {"name": "折翼扫尾", "counter": "稳固协防", "damage": 24, "clue": "失去平衡的幼龙伏低身体，尾尖扫起一圈星尘。年年抓住你的衣摆：“飞不起来了，可尾巴还会咬人！”"},
    "execution_mark": {"name": "遗忘刻印", "counter": "观察弱点", "damage": 18, "clue": "镰刃没有挥下，你的影子上却少了一小块。年年死死踩住影子边缘：“它在数我们还剩几步，先找出刻痕！”"},
    "scythe_arc": {"name": "断忆镰弧", "counter": "稳固协防", "damage": 30, "clue": "镰刃沿着旧脚印倒着划来。年年把你拉到身侧：“别退原路，挡住这一圈！”"},
    "memory_cloak": {"name": "披风藏忆", "counter": "强袭猛攻", "damage": 14, "clue": "斗篷吞掉周围的颜色，收割者的轮廓却因此更硬。年年伸爪一指：“打最黑的地方，它就藏在那里！”"},
    "dragon_breath": {"name": "始源龙息", "counter": "稳固协防", "damage": 30, "status": ("灼烧", 2, 6), "part": "dragon_head", "clue": "龙首的喉间亮起赤光。年年缩了缩胡须：“热得烫脸……先挡住！”"},
    "goat_charge": {"name": "封律角撞", "counter": "强袭猛攻", "damage": 23, "status": ("封印", 1, 0), "part": "goat_head", "clue": "羊首低下角，角尖的符文正在闭合。年年敲了敲你的武器：“它没抬头，抢先撞歪！”"},
    "serpent_gaze": {"name": "蚀梦蛇视", "counter": "观察弱点", "damage": 20, "status": ("侵蚀", 2, 7), "part": "serpent_head", "clue": "蛇首的两只瞳孔转向不同方向。年年挡住一边：“别同时看，找不眨的那只！”"},
    "sand_bite": {"name": "砂时吞咬", "counter": "稳固协防", "damage": 29, "clue": "地面的沙正往同一个凹坑滑。年年踮起脚：“它会从下面咬上来，站稳！”"},
    "time_shell": {"name": "时壳回卷", "counter": "强袭猛攻", "damage": 15, "clue": "沙虫的旧鳞一片片倒着长回去。年年用力扯住你：“趁它还没长完，打断！”"},
    "future_ambush": {"name": "未来伏袭", "counter": "观察弱点", "damage": 21, "status": ("迟缓", 1, 0), "clue": "眼前没有东西，下一步的脚印却先陷了下去。年年把爪尖放到唇边：“看脚印，不看现在。”"},
    "slime_devour": {"name": "胶口夺食", "counter": "强袭猛攻", "damage": 16, "speed": 14, "part": "maw", "clue": "黏液没有盯着你们，整张胶口却贴着背包挪。年年立刻抱紧袋子：“它想吃我们带来的东西，先打嘴！”"},
    "slime_roll": {"name": "饱胀翻滚", "counter": "稳固协防", "damage": 30, "speed": 8, "clue": "史莱姆把吃进去的东西全挤向一侧，身体越滚越圆。年年拖着你后退：“要撞过来啦，别被黏住！”"},
    "slime_digest": {"name": "缩腹消化", "counter": "观察弱点", "damage": 13, "speed": 5, "clue": "半透明的肚子里有一团东西正一明一暗。年年贴近看了一眼：“先找它把东西藏在哪边，乱扑会滑出去！”"},
    "watcher_fixate": {"name": "无声锁视", "counter": "稳固协防", "damage": 27, "speed": 13, "clue": "四周没有风，你的影子却像被什么钉住。年年用尾巴圈紧你的手腕：“别乱动，它正等着我们先露出来。”"},
    "watcher_blank": {"name": "意识留白", "counter": "观察弱点", "damage": 18, "speed": 11, "status": ("封印", 1, 0), "clue": "刚想好的动作忽然少了一角。年年咬住你的袖口：“不是忘了，是它把念头挡住了……慢慢找回来。”"},
    "watcher_shift": {"name": "视界偏移", "counter": "强袭猛攻", "damage": 15, "speed": 9, "clue": "那股注视第一次从你身上挪开。年年耳朵猛地竖起：“现在！它也有看漏的时候。”"},
    "star_corruption_beam": {"name": "腐化光束", "counter": "稳固协防", "damage": 29, "speed": 10, "clue": "黑线沿着守护者手臂亮起，身后的残星都缩了一下。年年挡到光前：“护住它们，别让光扫过去！”"},
    "star_shell": {"name": "守心星壳", "counter": "强袭猛攻", "damage": 14, "speed": 6, "clue": "守护者把腐化压回胸前，外壳正一层层合拢。年年点住黑线最薄处：“趁它还没扣紧，撕开！”"},
    "star_tether": {"name": "牵星黑线", "counter": "观察弱点", "damage": 18, "speed": 9, "clue": "拳头还没动，腕后的细线却先绷直了。年年眯起眼：“不是看拳头，看谁在后面拉它。”"},
    "moon_dust": {"name": "眠月鳞粉", "counter": "观察弱点", "damage": 17, "speed": 12, "status": ("困倦", 2, 0), "clue": "鳞粉里只有一小片逆着月光飘。年年揉着眼睛指过去：“别追最亮的，找那片不肯落下的粉。”"},
    "moon_sweep": {"name": "月翼扫落", "counter": "稳固协防", "damage": 28, "speed": 11, "clue": "两扇月翼同时压低，地上的光被切成一条细线。年年把你往怀里一拽：“趴下，翅膀要扫过来啦！”"},
    "moon_cocoon": {"name": "月茧收光", "counter": "强袭猛攻", "damage": 13, "speed": 5, "clue": "月光正往双翼之间缩成一只茧。年年亮出爪尖：“没合上，戳开它！”"},
    "shadow_copy": {"name": "魂影复写", "counter": "观察弱点", "damage": 21, "speed": 13, "clue": "蝶群排成了你们上一招的轮廓，却有一只慢了半拍。年年悄悄换了重心：“别跟旧影走，找没学会的那只。”"},
    "shadow_pincer": {"name": "月影夹潮", "counter": "稳固协防", "damage": 31, "speed": 14, "clue": "左右蝶影同时向中间收窄，退路只剩脚下一点月光。年年贴住你的背：“靠紧，别让它们从中间拆开我们。”"},
    "shadow_hollow": {"name": "空壳聚月", "counter": "强袭猛攻", "damage": 14, "speed": 7, "clue": "最亮的蝶群没有拍翅声，真正的魂核正在里面聚拢。年年一爪指出去：“那团是空壳，狠狠干穿！”"},
    "lullaby_refrain": {"name": "永眠副歌", "counter": "观察弱点", "damage": 20, "speed": 10, "status": ("困倦", 2, 0), "clue": "歌声每到同一句，地上的影子就少一截。年年掐着自己耳尖：“数重复的地方，别跟着唱……”"},
    "lullaby_wave": {"name": "摇篮潮汐", "counter": "稳固协防", "damage": 34, "speed": 8, "clue": "温柔的歌声忽然压得空气往下沉。年年强撑着挡到你前面：“这一下会把人按进梦里，抱紧我！”"},
    "lullaby_hush": {"name": "静夜合声", "counter": "强袭猛攻", "damage": 16, "speed": 6, "clue": "四周的声音正在被一层薄膜包住。年年张嘴却听不见自己的声音，气得挥爪：“趁它还没封死，撕开！”"},
    "fate_inscribe": {"name": "宿命落笔", "counter": "观察弱点", "damage": 19, "speed": 9, "clue": "羽笔没碰纸，你们脚下却先出现一行淡字。年年蹲下盯住墨尖：“看它准备写哪只爪，不许照着走。”"},
    "fate_margin": {"name": "页边封路", "counter": "稳固协防", "damage": 30, "speed": 12, "clue": "两道墨线从左右合拢，像要把你们夹进书脊。年年把尾巴横过来：“站稳，别被它挤出这一页！”"},
    "fate_revision": {"name": "强制改稿", "counter": "强袭猛攻", "damage": 16, "speed": 7, "clue": "刚写好的句子被划掉，新的墨迹正往旧位置覆盖。年年按住纸页：“趁它重写，连笔一起打歪！”"},
    "unwritten_erase": {"name": "删去一式", "counter": "观察弱点", "damage": 23, "speed": 13, "status": ("封印", 1, 0), "clue": "纯白光标停在你刚抬起的手前，像在等一个字出现。年年屏住呼吸：“它想删掉我们的下一步，先看它停在哪里。”"},
    "unwritten_margin": {"name": "空白压境", "counter": "稳固协防", "damage": 38, "speed": 11, "clue": "世界从四周褪成白色，只剩你和年年的影子还贴在一起。她死死抓住你：“别松手。只要我们还挨着，它就抹不干净。”"},
    "unwritten_redraft": {"name": "现实改写", "counter": "强袭猛攻", "damage": 20, "speed": 8, "clue": "光标开始倒着吞掉已经写好的地面。年年踩住最后一行字：“别让它写完，扑过去！”"},
}

MONSTER_INTENT_DECKS = {
    "echoing_pixie": ("echo_burst", "false_note", "resonant_shell"),
    "spirit_of_the_emerald_ancient": ("root_crush", "spore_veil", "regrowth"),
    "mist_singer": ("mist_bind", "mist_slash", "mist_shell"),
    "deepdream_jellyfish": ("dream_pulse", "tentacle_sweep", "phase_shell"),
    "mirror_realm_phantom": ("mirror_assault", "mirror_guard", "mirror_feint"),
    "stardust_siren": ("binding_song", "star_lance", "breath_pause"),
    "guardian_drake": ("star_dive", "wing_guard", "crown_seal"),
    "oblivion_reaper": ("execution_mark", "scythe_arc", "memory_cloak"),
    "primordial_chimera": ("dragon_breath", "goat_charge", "serpent_gaze"),
    "sands_of_time_wyrm": ("sand_bite", "time_shell", "future_ambush"),
    "gluttonous_slime": ("slime_devour", "slime_roll", "slime_digest"),
    "silent_watcher": ("watcher_fixate", "watcher_blank", "watcher_shift"),
    "starforged_guardian": ("star_corruption_beam", "star_shell", "star_tether"),
    "moonlit_moth": ("moon_dust", "moon_sweep", "moon_cocoon"),
    "moonshadow_moth": ("shadow_copy", "shadow_pincer", "shadow_hollow"),
    "chaos_lullaby": ("lullaby_refrain", "lullaby_wave", "lullaby_hush"),
    "scribe_of_fate": ("fate_inscribe", "fate_margin", "fate_revision"),
    "the_unwritten_god": ("unwritten_erase", "unwritten_margin", "unwritten_redraft"),
}

ADVANCED_MECHANIC_MONSTERS = set(MONSTER_INTENT_DECKS)


def _intent_data(intent: str) -> dict:
    return dict(ADVANCED_ENEMY_INTENTS.get(intent) or GENERIC_ENEMY_INTENTS.get(intent) or GENERIC_ENEMY_INTENTS["assault"])


def _available_enemy_intents(monster_id: str, parts: list[dict], turn: dict) -> list[str]:
    deck = list(MONSTER_INTENT_DECKS.get(monster_id, tuple(GENERIC_ENEMY_INTENTS)))
    active_keys = {str(part.get("key")) for part in parts if int(part.get("hp", 0)) > 0}
    filtered = []
    for intent in deck:
        required_part = str(_intent_data(intent).get("part", ""))
        if required_part and required_part not in active_keys:
            continue
        if monster_id == "guardian_drake" and intent == "star_dive" and "left_wing" not in active_keys:
            continue
        if monster_id == "guardian_drake" and intent == "wing_guard" and "right_wing" not in active_keys:
            continue
        if monster_id == "spirit_of_the_emerald_ancient" and intent == "root_crush" and "roots" not in active_keys:
            continue
        if monster_id == "spirit_of_the_emerald_ancient" and intent == "spore_veil" and "canopy" not in active_keys:
            continue
        if monster_id == "mirror_realm_phantom" and intent == "mirror_assault" and "left_mirror" not in active_keys:
            continue
        if monster_id == "mirror_realm_phantom" and intent == "mirror_guard" and "right_mirror" not in active_keys:
            continue
        if monster_id == "deepdream_jellyfish" and intent == "tentacle_sweep" and "left_tentacle" not in active_keys:
            continue
        if monster_id == "deepdream_jellyfish" and intent == "dream_pulse" and "right_tentacle" not in active_keys:
            continue
        if monster_id == "moonlit_moth" and intent == "moon_dust" and "left_wing" not in active_keys:
            continue
        if monster_id == "moonlit_moth" and intent == "moon_sweep" and "right_wing" not in active_keys:
            continue
        if monster_id == "moonshadow_moth" and intent == "shadow_copy" and "left_wing" not in active_keys:
            continue
        if monster_id == "moonshadow_moth" and intent == "shadow_pincer" and "right_wing" not in active_keys:
            continue
        if monster_id == "stardust_siren" and intent == "binding_song" and "harp" not in active_keys:
            continue
        if monster_id == "guardian_drake" and intent == "crown_seal" and "crown" not in active_keys:
            continue
        if monster_id == "oblivion_reaper" and intent == "scythe_arc" and "scythe" not in active_keys:
            continue
        if monster_id == "oblivion_reaper" and intent == "memory_cloak" and "cloak" not in active_keys:
            continue
        filtered.append(intent)
    if monster_id == "guardian_drake" and not (active_keys & {"left_wing", "right_wing"}):
        filtered.append("ground_sweep")
    return filtered or ["assault", "guard", "conceal"]


def _tactic_role(tactic: str, intent: str = "") -> str:
    if tactic in {"强袭猛攻", "破位战技"}:
        return "强袭猛攻"
    if tactic in {"稳固协防", "反击战技"}:
        return "稳固协防"
    if tactic in {"观察弱点", "战场摄影"}:
        return "观察弱点"
    if tactic == "净律战技":
        return "净律战技"
    if tactic == "羁绊连携":
        return str(_intent_data(intent).get("counter", "强袭猛攻"))
    return tactic


def _combat_action_risk_multiplier(tactic: str, role: str) -> float:
    """多回合失败惩罚取整场最高风险，不能在最后一拍改用协防洗掉猛攻代价。"""
    if tactic in {"强袭猛攻", "破位战技", "羁绊连携", "裂晶破甲楔"}:
        return 2.0
    if role == "强袭猛攻":
        return 2.0
    if role == "稳固协防":
        return 0.5
    return 1.0

TACTICAL_COUNTERS = {
    "glitched_mimic": {
        "observation_text": (
            "👁️【看破·第三枚铰链】\n"
            "“右边第三颗一直在抖！按住它，这张大嘴就合不上啦！”"
        ),
        "counter_tactic_name": "按住第三枚铰链",
        "counter_success_text": (
            "你按死铰链，年年顺着半开的箱盖一头钻进去。"
            "里面叮叮当当乱成一团，她很快抱着战利品滚了出来：\n"
            "“抓到啦！先说好，亮晶晶归你，小鱼干归本小姐！”"
        ),
    },
    "origami_dragon": {
        "observation_text": (
            "👁️【看破·泡过水的旧折痕】\n"
            "“胸口这条皱巴巴的！沾一点水，它怎么折都藏不住纸心啦！”"
        ),
        "counter_tactic_name": "浸湿旧折痕",
        "counter_success_text": (
            "水珠钻进旧折痕，威风凛凛的纸龙一下塌成软趴趴的一团。\n"
            "年年接住飘下来的纸心，忍着笑把它压平：“不许皱啦，已经输得够难看了。”"
        ),
    },
    "chrono_wasp": {
        "observation_text": (
            "👁️【看破·慢半拍的蜂核】\n"
            "“嗡声先到，肚子后到——抓到你啦！笨蛋，踩住这一秒！”"
        ),
        "counter_tactic_name": "踩住一息",
        "counter_success_text": (
            "蜂核刚从钟纹里挤出来，年年已经迎面一爪拍了上去。\n\n"
            "“可算逮到你啦！还敢把本小姐的爪子藏进下一秒？”"
        ),
    },
    "grief_harvester": {
        "observation_text": (
            "👁️【看破·空心镰匣】\n"
            "“里面没有刀刃，全是它偷藏的眼泪！把盖子掀开，别让它继续吃。”"
        ),
        "counter_tactic_name": "掀开镰匣",
        "counter_success_text": (
            "镰匣刚被掀开，里面积着的黑水便“哗啦”一声泼了满地。\n\n"
            "年年被淋得耳朵紧贴脑袋，顾不上甩毛，先抓着你的袖子把你转了一圈。\n\n"
            "“没受伤吧？……本小姐才不是担心你，是怕你倒了没人帮我擦毛！”"
        ),
    },
    "obsidian_golem": {
        "observation_text": (
            "👁️【看破·没有长好的旧伤】\n"
            "“右肩这条裂缝还是软的！顺着拆，别拿爪子硬挠石头啦！”"
        ),
        "counter_tactic_name": "沿旧伤卸甲",
        "counter_success_text": (
            "黑曜重甲沿旧伤整片滑落，藏在里面的火光终于露了出来。\n"
            "年年甩甩震麻的爪尖：“呼……这才像能打的地方嘛！”"
        ),
    },
    "starforged_guardian": {
        "observation_text": (
            "👁️【看破·拽住它的黑线】\n"
            "“是那根线在逼它抬手！剪掉它，它就不用再挡着星星挨打了。”"
        ),
        "counter_tactic_name": "斩断虚空牵线",
        "counter_success_text": (
            "黑线断裂，守护者高举的手臂慢慢垂下。它回头确认残星仍亮着，才让身体散成温柔的星尘。\n"
            "“晚安，大个子。”年年小声说完，又装作只是被星灰呛到了。"
        ),
    },
    "voracious_archive": {
        "observation_text": (
            "👁️【看破·倒着装订的目录】\n"
            "“最后一页才是开头！倒着翻，让它把偷吃的故事全吐出来！”"
        ),
        "counter_tactic_name": "反向索引",
        "counter_success_text": (
            "目录倒转，书库吞下的每一道声音都从书页间跑了出来。\n"
            "年年护住一张沾着鱼香的旧纸，凶巴巴地瞪回去：“故事不能乱吃，会撑坏肚子的！”"
        ),
    },
    "paradox_engine": {
        "observation_text": (
            "👁️【看破·咬住自己的齿轮】\n"
            "“这颗转一圈就撞回自己啦！拔掉它，怪规矩就不算数！”"
        ),
        "counter_tactic_name": "拔掉自咬齿轮",
        "counter_success_text": (
            "自咬齿轮被拔出的瞬间，所有矛盾一齐卡住。\n"
            "年年抱着那颗还在乱转的小齿轮躲到你身后：“它自己吵自己，跟我们可没关系！”"
        ),
    },
    "echoing_nightmare": {
        "observation_text": (
            "👁️【看破·会呼吸的原声】\n"
            "“这一句有心跳。剩下那些只会学舌——顺着真的那句扑过去！”"
        ),
        "counter_tactic_name": "循着心跳出爪",
        "counter_success_text": (
            "你们越过层层回声，抓住了唯一没有延迟的那一道。"
            "梦魇碎成细小光点，年年这才松开捂着你耳朵的手：\n"
            "“哼，本小姐的声音才没那么难认。”"
        ),
    },
    "crystalline_cactoid": {
        "observation_text": (
            "👁️【看破·发光的软根】\n"
            "“土下面刚亮了一下！硬壳是假的，软乎乎那颗才是本体！”"
        ),
        "counter_tactic_name": "声东击西·扑根",
        "counter_success_text": (
            "年年故意在晶刺前晃了晃尾巴。仙人掌刚追着扑空，你便掀开沙土击中了发光的软根。\n"
            "她抱着没再挨扎的尾巴得意哼哼：“这次疼的终于不是本小姐啦！”"
        ),
    },
    "the_collector": {
        "observation_text": (
            "👁️【看破·不属于它的倒影】\n"
            "“那只手根本没连在袖子上！踩住影子，它就摸不到背包啦！”"
        ),
        "counter_tactic_name": "钉住偷窃影手",
        "counter_success_text": (
            "你一脚踩住那道抢先伸向背包的影子，收藏家的手顿时卡在半空。"
            "年年抱紧小鱼干袋，绕到它身后把收藏袋系成死扣：\n"
            "“哼，惦记谁的不好，偏偏惦记本小姐的口粮！”"
        ),
    },
    "doppelganger": {
        "observation_text": (
            "👁️【看破·慢半拍的心跳】\n"
            "“它只会照着我们动，心跳却是空的！我换一下拍子，你跟真的那个走！”"
        ),
        "counter_tactic_name": "错拍连携",
        "counter_success_text": (
            "年年故意抬起左爪，冒牌货果然分毫不差地照做。"
            "她却在半空勾住你的手，与你从另一侧同时扑出。镜面应声裂开。\n"
            "年年落地先抱住你闻了闻，才小声哼道：“嗯，是这个笨蛋。气味没错。”"
        ),
    },
}


def _first_observation_reward_messages(
    claimed: set[str],
) -> tuple[list[str], list[str]]:
    messages = []
    achievements = []

    mimic_special = "first_insight_special_claimed" in claimed
    mimic_coin = "first_mimic_coin_claimed" in claimed
    if mimic_special:
        achievements.append("洞悉真实的先驱")
    if mimic_coin:
        achievements.append("贪婪的克星")
    if mimic_special and mimic_coin:
        messages.append(
            "右边第三枚铰链抖得比别处快了一拍，箱盖深处随即传来两袋鱼干互相磕碰的声音。\n\n"
            "年年趁箱盖卡住，伸长尾巴把袋子勾了出来，转身便把最大的一袋藏到身后。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +5000\n\n"
            "🐟 箱底追回 +2000\n\n"
            "“你怀里都塞满啦，还盯着本小姐这袋做什么！”"
        )
    elif mimic_special:
        messages.append(
            "第三枚铰链露出一线亮光。年年的尾巴尖探进去一勾，一袋小鱼干便骨碌碌滚到你脚边。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +5000\n\n"
            "“快收好！等它回过神，又要张嘴抢啦。”"
        )
    elif mimic_coin:
        messages.append(
            "箱底还藏着一只鼓鼓的小布袋。年年趴下去够了半天，沾着一鼻尖灰才把它推给你。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 箱底追回 +2000\n\n"
            "“不许笑！本小姐只是在替你检查有没有少掉鱼干。”"
        )

    reward_messages = {
        "first_collector_insight_claimed": (
            "收藏家的袖口纹丝不动，地上的影手却已经偷偷摸向背包。"
            "年年抱紧小鱼干袋往后一跳，那只影手吓得一缩，掌心漏下一袋战利品。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +3000\n\n"
            "“想碰本小姐的口粮？先问问这只爪子答不答应！”"
        ),
        "first_doppelganger_insight_claimed": (
            "镜面里的冒牌货跟着你们抬起手，心口却慢了半拍。"
            "年年还攥着你的袖口，凑近闻了闻，又盯着你的眼睛确认了好一会儿，才偷偷松了口气。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +3000\n\n"
            "她把鱼干袋往你怀里一塞，立刻别开脸：“是你就好……笑什么笑！本小姐当然不会认错自己的笨蛋。”"
        ),
        "first_chrono_insight_claimed": (
            "蜂翼和影子错开的那一瞬，一只小鱼干袋从松动的钟纹里掉了出来。\n\n"
            "年年扑过去抱住袋子，耳朵抖了抖，最后还是不情不愿地分给你一半。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +800\n\n"
            "“只分一半！剩下的是本小姐抓住这一秒的辛苦费。”"
        ),
        "first_origami_insight_claimed": (
            "旧折痕里露出纸心的一角，一小包鱼干也从夹层滑了出来。\n\n"
            "年年抢在纸翼合拢前把它按住，得意地冲你晃了晃。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +600\n\n"
            "“藏东西也不会挑地方。纸都被鱼干撑鼓啦，笨龙！”"
        ),
        "first_echoing_nightmare_insight_claimed": (
            "层层回声同时张嘴，只有最深处那一道胸口轻轻起伏。"
            "年年竖起耳朵，尾巴尖一下指了过去。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +400\n\n"
            "“就是它！其他声音连换气都不会，还想骗过本小姐的耳朵？”"
        ),
        "first_grief_harvester_insight_claimed": (
            "镰匣的缝隙鼓了一下，里面没有刀刃，只有黑水在往上爬。"
            "年年的耳朵慢慢压低，伸手拽住你的袖口。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +650\n\n"
            "“找到了……哭声都被它塞在里面。待会儿把盖子掀开，别再让它吃了。”"
        ),
        "first_crystalline_cactoid_insight_claimed": (
            "晶刺下面忽然闪过一点软光。年年趴到地上看了半天，差点又被扎到鼻尖，赶紧捂着脸退回来。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +800\n\n"
            "“根在发光！这可是本小姐差点拿鼻子换来的发现，分两条鱼干不过分吧？”"
        ),
        "first_obsidian_golem_insight_claimed": (
            "魔像抬拳时，右肩旧裂缝里落下一小撮还带着热气的石屑。"
            "年年伸爪接住，烫得立刻换了只手。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +1000\n\n"
            "“烫烫烫！裂口里面还是软的——它自己没长好，可不算我们欺负石头。”"
        ),
        "first_voracious_archive_insight_claimed": (
            "年年追着乱飞的目录看了好几圈，忽然把最后一页倒着按回封面。"
            "整座书库顿时打了个响亮的纸嗝。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +1250\n\n"
            "“最后一页才是开头！哼，连书都想把本小姐绕晕，没门。”"
        ),
        "first_starforged_guardian_insight_claimed": (
            "守护者再次抬起拳头时，一根细得几乎看不见的黑线从腕后绷紧。"
            "年年扑过去抓了个空，耳朵却一下竖了起来。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +1350\n\n"
            "“不是它自己想打！那根线躲在后面拽它——这次可让本小姐看见了。”"
        ),
        "first_paradox_engine_insight_claimed": (
            "齿轮又把规矩翻了一遍，年年却盯住了最里面那颗一直原地打转的小齿轮。"
            "它转满一圈，正好咬回自己的尾端。\n\n"
            "✨【首位看破奖励】\n\n"
            "🐟 小鱼干 +1400\n\n"
            "“原来是它在捣乱！拔掉这颗，看它还拿什么临时改题。”"
        ),
    }
    for flag, message in reward_messages.items():
        if flag in claimed:
            messages.append(message)
    return messages, achievements


def _claim_first_observation_rewards(
    user_id: str, monster_id: str, user: dict
) -> tuple[str, list[str]]:
    candidates = {
        "glitched_mimic": {
            "first_insight_special_claimed": 5000,
            "first_mimic_coin_claimed": 2000,
        },
        "the_collector": {"first_collector_insight_claimed": 3000},
        "doppelganger": {"first_doppelganger_insight_claimed": 3000},
        "chrono_wasp": {"first_chrono_insight_claimed": 800},
        "origami_dragon": {"first_origami_insight_claimed": 600},
        "echoing_nightmare": {"first_echoing_nightmare_insight_claimed": 400},
        "grief_harvester": {"first_grief_harvester_insight_claimed": 650},
        "crystalline_cactoid": {"first_crystalline_cactoid_insight_claimed": 800},
        "obsidian_golem": {"first_obsidian_golem_insight_claimed": 1000},
        "voracious_archive": {"first_voracious_archive_insight_claimed": 1250},
        "starforged_guardian": {"first_starforged_guardian_insight_claimed": 1350},
        "paradox_engine": {"first_paradox_engine_insight_claimed": 1400},
    }.get(monster_id)
    if not candidates:
        return "", []

    settlement = claim_rift_observation_first_rewards(user_id, candidates)
    user["fish_count"] = settlement["fish_count"]
    claimed = set(settlement["claimed_first_rewards"])
    messages, achievements = _first_observation_reward_messages(claimed)
    return "\n\n".join(messages), achievements


def _deep_analyzer_active(user: dict) -> bool:
    return bool(
        "战术分析仪" in user.get("inventory", [])
        and user.get("tactical_analyzer_upgraded", False)
    )


def _should_drop_tactical_analyzer_blueprint(
    user: dict, inventory: list[str], exploring_floor: int,
) -> bool:
    return bool(
        int(exploring_floor or 0) == TACTICAL_ANALYZER_BLUEPRINT_FLOOR
        and TACTICAL_ANALYZER_BLUEPRINT_ITEM not in inventory
        and not user.get("tactical_analyzer_upgraded", False)
        and random.random() < TACTICAL_ANALYZER_BLUEPRINT_DROP_RATE
    )


def _initialize_tactical_round(monster_id: str, state: T_State) -> None:
    """创建本场战斗状态，不修改玩家资产或全局怪物配置。"""
    state["battle_chain"] = []
    state.pop("battle_chain_name", None)
    state.pop("intent_blocked_tactic", None)
    state.pop("insight_from_observation", None)
    state.pop("mechanic_insight_triggered", None)
    state.pop("experienced_mechanics", None)
    state.pop("experienced_mechanics_by_monster", None)
    state.pop("observed_monsters", None)
    state.pop("last_mechanic_clue", None)
    state.pop("photo_evidence_pending", None)

    if monster_id == "glitched_mimic":
        state["tactical_state"] = {"kind": "mimic", "lid": "咬合"}
    elif monster_id == "origami_dragon":
        state["tactical_state"] = {
            "kind": "origami", "folds": ["翼折", "颈折", "心折"],
        }
    elif monster_id == "chrono_wasp":
        state["tactical_state"] = {"kind": "chrono", "queue": []}
    elif monster_id == "grief_harvester":
        state["tactical_state"] = {"kind": "grief", "tide": 2}
    elif monster_id == "obsidian_golem":
        state["tactical_state"] = {
            "kind": "golem", "armor": ["肩甲", "胸甲", "核心甲"],
        }
    elif monster_id == "starforged_guardian":
        state["tactical_state"] = {
            "kind": "star", "corruption": 2, "stars": 3,
        }
    elif monster_id == "voracious_archive":
        state["tactical_state"] = {
            "kind": "archive", "pages": 2, "recorded": [],
        }
    elif monster_id == "paradox_engine":
        state["tactical_state"] = {
            "kind": "paradox",
            "rule": random.choice(("assault", "guard", "conceal")),
            "stance": 2,
        }
    elif monster_id == "echoing_nightmare":
        state["tactical_state"] = {"kind": "echo", "echo": ""}
    elif monster_id == "crystalline_cactoid":
        state["tactical_state"] = {"kind": "cactoid", "spines": 2}
    else:
        state["tactical_state"] = {
            "kind": "intent", "intent": random.choice(tuple(GENERIC_ENEMY_INTENTS)),
        }


def _tactical_visible_state(monster_id: str, state: T_State) -> tuple[str, str, str]:
    data = dict(state.get("tactical_state") or {})
    kind = data.get("kind")
    if kind == "mimic":
        return f"🎁【箱盖：{data.get('lid', '咬合')}】", "咬合箱盖", "箱盖：咬合"
    if kind == "origami":
        folds = list(data.get("folds", []))
        visible = {
            3: "🐉【纸甲】层层折叠，纸心藏得严严实实",
            2: "🐉【纸甲】外层已经松开",
            1: "🐉【纸甲】只剩最后一道折痕",
            0: "🐉【纸甲】纸心已经露了出来",
        }[max(0, min(3, len(folds)))]
        return visible, "纸刃回卷", f"纸甲：{len(folds)}/3｜尚存：{'、'.join(folds) or '无'}"
    if kind == "chrono":
        queue = list(data.get("queue", []))
        past = queue[0] if queue else "空"
        visible = "⏱️【错拍】上一招还困在钟纹里" if queue else "⏱️【错拍】钟纹正在等待下一次出手"
        return visible, "时序挪移", f"延迟动作：{past}"
    if kind == "grief":
        tide = max(0, min(3, int(data.get("tide", 2))))
        visible = {
            3: "🌧️【悲潮】哭声几乎漫过镰刃",
            2: "🌧️【悲潮】黑影正在镰间翻涌",
            1: "🌧️【悲潮】只剩薄薄一层低语",
            0: "🌧️【悲潮】镰匣安静了下来",
        }[tide]
        return visible, "悲潮收割", f"悲潮：{tide}/3"
    if kind == "golem":
        armor = list(data.get("armor", []))
        visible = {
            3: "🪨【黑曜重甲】石甲仍然完整",
            2: "🪨【黑曜重甲】右肩已经崩开",
            1: "🪨【黑曜重甲】只剩核心还被护着",
            0: "🪨【黑曜重甲】核心暴露了出来",
        }[max(0, min(3, len(armor)))]
        return visible, "重拳震地", f"重甲：{len(armor)}/3｜尚存：{'、'.join(armor) or '无'}"
    if kind == "star":
        stars = max(0, min(3, int(data.get("stars", 3))))
        corruption = max(0, min(2, int(data.get("corruption", 2))))
        star_text = ("都还亮着", "少了一颗", "只剩一颗", "全灭了")[3 - stars]
        corruption_text = ("已经褪去", "只剩薄薄一层", "仍紧紧缠着它")[corruption]
        return f"🌠【残星】{star_text}，腐化{corruption_text}", "腐化光束", f"残星：{stars}/3｜腐化：{corruption}/2"
    if kind == "archive":
        pages = max(0, min(2, int(data.get("pages", 2))))
        recorded = "、".join(data.get("recorded", [])) or "无"
        visible = {
            2: "📚【活页目录】书页还在不停增生",
            1: "📚【活页目录】只剩最后一叠活页",
            0: "📚【活页目录】书脊已经空了",
        }[pages]
        if recorded != "无":
            visible += "，它还记得上一招"
        return visible, "抄录战术", f"目录：{pages}/2｜已记录：{recorded}"
    if kind == "paradox":
        rule = data.get("rule", "assault")
        stance = max(0, min(2, int(data.get("stance", 2))))
        rules = {
            "assault": "被守住的地方最先碎",
            "guard": "先动手的一方留在原地",
            "conceal": "没被选择的那一招会发生",
        }
        visible = (
            "⚙️【悖论架势】齿轮仍在飞快改写规矩"
            if stance == 2 else
            "⚙️【悖论架势】一半齿轮已经停下"
            if stance == 1 else
            "⚙️【悖论架势】最后的怪规矩也卡住了"
        )
        exact = (
            f"架势：{stance}/2｜悖论律：{rules.get(rule, rules['assault'])}｜"
            f"解法：{GENERIC_ENEMY_INTENTS[rule]['counter']}"
        )
        return visible, "法则倒置", exact
    if kind == "echo":
        echo = data.get("echo") or "还没有回声"
        visible = "🔊【回声】它正等着学走第一招" if not data.get("echo") else "🔊【回声】刚才的招式正从身后追来"
        return visible, "旧招返响", f"回声：{echo}"
    if kind == "cactoid":
        spines = max(0, min(2, int(data.get("spines", 2))))
        visible = {
            2: "🌵【晶刺】尖刺还密得没有落脚处",
            1: "🌵【晶刺】一侧已经秃了",
            0: "🌵【晶刺】软根失去了遮挡",
        }[spines]
        return visible, "晶刺反弹", f"晶刺：{spines}/2"

    turn = dict(state.get("turn_combat") or {})
    intent = str(turn.get("enemy_intent") or data.get("intent", "assault"))
    intent_data = _intent_data(intent)
    exact = f"敌人意图：{intent_data['name']}｜应对：{intent_data['counter']}"
    if monster_id == "oblivion_reaper":
        exact += f"｜刻印：{max(0, int(turn.get('execution_mark', 3)))}"
    elif monster_id == "stardust_siren":
        exact += f"｜长歌：{max(0, int(turn.get('song_countdown', 3)))}"
    elif monster_id == "sands_of_time_wyrm" and turn.get("next_enemy_intent"):
        exact += f"｜下一拍：{_intent_data(str(turn['next_enemy_intent']))['name']}"
    visible = f"⚔️【当前意图·{intent_data['name']}】"
    if monster_id == "oblivion_reaper":
        visible += f"｜☠️ 刻印 {max(0, int(turn.get('execution_mark', 3)))}"
    elif monster_id == "stardust_siren":
        visible += f"｜🎵 长歌 {max(0, int(turn.get('song_countdown', 3)))}"
    elif monster_id == "sands_of_time_wyrm" and turn.get("next_enemy_intent"):
        visible += f"｜⏳ 下一拍·{_intent_data(str(turn['next_enemy_intent']))['name']}"
    return visible, intent_data["name"], exact


def _tactical_clue(monster_id: str, state: T_State) -> str:
    data = dict(state.get("tactical_state") or {})
    kind = data.get("kind")
    clues = {
        "mimic": "年年猛地按住你的手：“金币会眨眼，你还真敢摸呀？手不想要啦！”",
        "origami": "年年叼住一片乱飞的纸角，连呸了两声：“别让它折回去！这东西比鱼骨头还会卡爪子。”",
        "chrono": "年年追着半空的爪痕扑了个空：“攻击没丢，被它塞到下一秒去了！”",
        "grief": "黑影正往镰刀上爬。年年贴近你一点，小声嘀咕：“越凶，它吃得越饱……”",
        "golem": "年年甩着震麻的小爪子：“疼疼疼！别挠石头，骗它自己砸壳！”",
        "star": "年年仰头看着守护者身后的微光：“先护住星星。它们都快不敢亮了。”",
        "archive": "年年一把按住还在自己翻页的书：“它把刚才那招写进去了！连小鱼干稿费都没给！”",
        "paradox": "年年看看盾牌，又看看拳头：“它把两招偷偷换位置了……坏心眼！”",
        "echo": "年年竖着耳朵听了一会儿：“本小姐只说过一句。剩下那些，全是学舌的！”",
        "cactoid": "年年抱着被扎到的尾巴直蹦：“挠它一下，怎么疼的是本小姐？先骗它扑空！”",
    }
    if kind in clues:
        return clues[kind]
    turn = dict(state.get("turn_combat") or {})
    intent = str(turn.get("enemy_intent") or data.get("intent", "assault"))
    return str(_intent_data(intent)["clue"])


def _masked_intent_clue(monster_id: str, intent: str) -> str:
    # 基础镜片看到的只能是与“本回合会出哪一招”无关的现场噪声。
    # 这里故意不读取 intent：不能让玩家把一句固定描写反查成正确按钮。
    neutral_scenes = (
        "👁️ 敌人的起手还藏在碎光后面。年年拽住你的袖口：“这一拍看不清，别把猜测当答案喵。”",
        "👁️ 回声把先后顺序搅乱了。年年压低耳朵：“现在还分不出来，按你最稳的打法来。”",
        "👁️ 雾里只有假动作。年年碰了碰你的手背：“它还没露底，本小姐继续盯着。”",
        "👁️ 现场的痕迹互相矛盾。年年摇了摇头：“这次没有可靠提示，别被一句动静骗走喵。”",
    )
    scene_index = sum(ord(char) for char in str(monster_id)) % len(neutral_scenes)
    return neutral_scenes[scene_index]


def _tactical_analyzer_panel(user: dict, monster: dict, state: T_State) -> str:
    if "战术分析仪" not in user.get("inventory", []):
        return ""
    difficulty = max(1, int(state.get("combat_difficulty", monster["difficulty"])))
    bond_power = _displayed_bond_power(user, state)
    ratio = max(0.35, min(2.25, bond_power / difficulty))
    strategy_bonus = max(-0.4, min(0.5, float(state.get("strategy_success_bonus", 0.0))))
    equipment_bonus = max(0.0, rift_equipment_success_bonus(_combat_effective_user(user, state)))
    multiplier = max(0.5, 1.0 + strategy_bonus + equipment_bonus)
    observation = 0.4 * (bond_power / difficulty)
    charm = _combat_effective_user(user, state).get("nian_equipment", {}).get("charm")
    observation_bonus = {"真理之眼": 0.15, "真理之眼 (全知)": 0.25, "两仪裁定": 0.12}.get(charm, 0.0)
    observation = max(0.05, min(0.8 + observation_bonus, observation + observation_bonus))
    turn = dict(state.get("turn_combat") or {})
    intent = str(turn.get("enemy_intent", "assault"))
    strong_speed = _combat_initiative(_combat_effective_user(user, state), "强袭猛攻", intent, state)
    guard_speed = _combat_initiative(_combat_effective_user(user, state), "稳固协防", intent, state)
    lines = []
    if _deep_analyzer_active(user):
        _, intent_name, exact_state = _tactical_visible_state(
            str(state.get("active_omen_monster_id") or state.get("monster_id", "")), state
        )
        order_text = (
            f"强袭{'先' if strong_speed[2] else '后'}手｜"
            f"协防{'先' if guard_speed[2] else '后'}手"
        )
        lines.extend([
            (
                "🔍【战术分析仪】年年敲亮镜片，尾巴尖立刻指向敌影："
                f"“看清了——明确意图是【{_intent_data(intent).get('name', intent_name)}】！”"
            ),
            f"👁️ {exact_state}｜{order_text}",
        ])
    else:
        lines.append(
            "🔍【战术分析仪】年年敲了敲雾蒙蒙的镜片：“只量得到强弱，招式还得盯它自己喵！”"
        )
    lines.append(
        f"📊 我方 {bond_power}｜对方 {difficulty}｜"
        f"猛攻约 {max(1, int(round(28 * ratio * multiplier)))}｜"
        f"协防约 {max(14, int(round(24 * ratio * multiplier)))}｜"
        f"观察 {observation:.0%}"
    )
    return "\n".join(lines)


def _monster_knowledge(user: dict, monster_id: str) -> tuple[int, dict, set[str]]:
    notes = dict(user.get("rift_field_notes") or {})
    note = dict(notes.get(monster_id) or {})
    evidence = max(
        max(0, int(dict(user.get("rift_monster_evidence") or {}).get(monster_id, 0) or 0)),
        max(0, int(note.get("evidence", 0) or 0)),
    )
    mechanics = {str(value) for value in note.get("mechanics", []) if str(value)}
    return evidence, note, mechanics


def _knowledge_recall_panel(user: dict, state: T_State) -> str:
    """只回忆亲历过的招式；未见过的招式与规则仍保持隐藏。"""
    monster_id = str(state.get("active_omen_monster_id") or state.get("monster_id", ""))
    evidence, _note, mechanics = _monster_knowledge(user, monster_id)
    turn = dict(state.get("turn_combat") or {})
    intent = str(turn.get("enemy_intent", "assault"))
    if evidence < 2:
        return ""
    if f"intent:{intent}" not in mechanics:
        return ""
    intent_data = _intent_data(intent)
    return (
        "📓 年年用爪尖敲了敲手记里的旧墨圈："
        f"“【{intent_data['name']}】见过。用【{intent_data['counter']}】接，"
        "这次不许又撞上去喵！”"
    )


def _knowledge_adaptive_panel(user: dict, state: T_State) -> str:
    turn = dict(state.get("turn_combat") or {})
    adaptive = dict(turn.get("adaptive_rule") or {})
    if not adaptive:
        return ""
    monster_id = str(state.get("active_omen_monster_id") or state.get("monster_id", ""))
    evidence, _note, mechanics = _monster_knowledge(user, monster_id)
    kind = str(adaptive.get("kind", ""))
    if evidence >= 3 and f"adaptive:{kind}" in mechanics:
        return _adaptive_rule_text(state)
    title = str(adaptive.get("title", "眼前的异样"))
    cue = ADAPTIVE_FIRST_SIGHT_CUES.get(
        kind, "它刚才的动作不对劲……先看清这一拍，别急着扑喵。"
    )
    return (
        f"🧭【{title}】\n"
        "年年盯着它变来变去的动作，耳朵慢慢压低："
        f"“{cue}”"
    )


def _tactical_round_prompt(user: dict, monster: dict, state: T_State) -> str:
    monster_id = str(state.get("active_omen_monster_id") or state.get("monster_id", ""))
    turn = dict(state.get("turn_combat") or {})
    lines = []
    overview_builder = globals().get("_turn_battle_overview")
    overview = overview_builder(
        state, deep_scan=_deep_analyzer_active(user)
    ) if callable(overview_builder) else ""
    if overview:
        lines.extend([overview, ""])
    meal_effect = str(state.get("battle_meal_effect_text", ""))
    if meal_effect and int(turn.get("round", 1)) == 1:
        lines.extend([f"🍲 {meal_effect}", ""])
    auditor_effect = str(state.get("auditor_route_effect_text", ""))
    if auditor_effect and int(turn.get("round", 1)) == 1:
        lines.extend([f"📜 {auditor_effect}", ""])
    counter_text = str(state.get("target_counter_text", ""))
    if counter_text and int(turn.get("round", 1)) == 1:
        lines.extend([f"🧰【针对构筑】{counter_text}", ""])
    deep_scan = _deep_analyzer_active(user)
    if not deep_scan:
        lines.append(f"⚔️ {_tactical_clue(monster_id, state)}")
    recall_text = "" if deep_scan else _knowledge_recall_panel(user, state)
    if recall_text:
        lines.extend(["", recall_text])
    adaptive_text = (
        _adaptive_rule_text(state)
        if deep_scan else _knowledge_adaptive_panel(user, state)
    )
    if adaptive_text:
        lines.extend(["", adaptive_text])
    if (
        state.get("companion_intent_preview")
        and int(turn.get("round", 1)) == 1
        and not _deep_analyzer_active(user)
    ):
        intent_data = _intent_data(str(turn.get("enemy_intent", "assault")))
        lines.extend([
            "",
            "🐾【寂静预警】小家伙忽然挡到你们前面，朝敌人的起手低低叫了一声。"
            f"年年立刻抬爪：“它要用【{intent_data['name']}】。这次走【{intent_data['counter']}】，"
            "别发呆喵！”",
        ])
    chain_name = state.get("battle_chain_name")
    if chain_name:
        lines.extend(["", f"🐾【连携·{chain_name}】已经接上！"])
    lines.extend([
        "",
        _combat_choice_prompt(user, monster, state),
        "⏳ 年年敲了敲地面：“两分钟，选招。”",
    ])
    return "\n".join(lines)


def _record_battle_chain(state: T_State, tactic: str) -> None:
    if tactic not in {"强袭猛攻", "稳固协防", "观察弱点"}:
        state["battle_chain"] = []
        state["battle_chain_name"] = ""
        return
    chain = list(state.get("battle_chain", []))
    chain.append(tactic)
    state["battle_chain"] = chain[-2:]
    names = {
        ("稳固协防", "强袭猛攻"): "借势反扑",
        ("强袭猛攻", "稳固协防"): "扑完就收爪",
    }
    state["battle_chain_name"] = names.get(tuple(state["battle_chain"]), "")


def _resolve_tactical_state(
    monster_id: str, tactic: str, state: T_State, *, observation_success: bool,
    target: str = "",
) -> dict:
    """推进本场战斗；只有观察操作能获得洞察。"""
    data = dict(state.get("tactical_state") or {})
    kind = data.get("kind")
    actual_tactic = tactic
    current_intent = str((state.get("turn_combat") or {}).get("enemy_intent", ""))
    mechanic_tactic = _tactic_role(tactic, current_intent)
    counter_tactic = str(_intent_data(current_intent).get("counter", ""))
    _record_battle_chain(
        state, mechanic_tactic if mechanic_tactic == counter_tactic else ""
    )
    chain_name = state.get("battle_chain_name", "")

    if actual_tactic == "观察弱点" and observation_success:
        state["insight_from_observation"] = True
        state["mechanic_insight_triggered"] = True
        state["tactical_state"] = data
        return {"counter": True, "complete": False, "text": ""}

    tactic = mechanic_tactic
    if actual_tactic == "观察弱点":
        state["intent_blocked_tactic"] = "观察弱点"
        failure_text = (
            "那道气息忽然缩回阴影，年年的耳尖跟着扑了个空。\n"
            "“啧，被它藏过去了。先换一招，本小姐还盯着呢！”"
        )
    else:
        failure_text = ""

    complete = False
    text = ""
    if kind == "mimic":
        if tactic == "强袭猛攻":
            data["lid"] = "张口"
            state["mimic_bite_risk"] = True
            text = "箱盖猛地咬空，又被冲力掀到最开。年年拽着你的衣角往后一坐：“差一点就连手一起打包啦！现在，趁它合嘴前！”"
        elif tactic == "稳固协防":
            data["lid"] = "卡住"
            text = "你抵住箱盖，年年把武器往缝里一塞：“好啦！这次看它拿什么咬人。”"
        else:
            data["lid"] = "张口"
            text = failure_text
        complete = True
    elif kind == "origami":
        folds = list(data.get("folds", []))
        if tactic in {"强袭猛攻", "稳固协防"} and folds:
            remove_count = 2 if chain_name == "借势反扑" else 1
            removed_folds = []
            if target in folds:
                removed_folds.append(folds.pop(folds.index(target)))
            while len(removed_folds) < remove_count and folds:
                removed_folds.append(folds.pop(0))
            removed = "、".join(removed_folds)
            if tactic == "强袭猛攻":
                if chain_name == "借势反扑":
                    text = f"防线把纸风压低，你们顺势撕开【{removed}】。年年叼住乱飞的纸角：“抓住啦，这次不许折回去！”"
                else:
                    text = f"【{removed}】被一爪撕开，碎纸立刻卷成细刃追了回来。年年边躲边嚷：“会飞的纸屑最讨厌啦！”"
            else:
                text = f"你们将【{removed}】死死压平。年年用肉垫踩了两脚：“还想折回去？没门！”"
        else:
            text = failure_text
        data["folds"] = folds
        complete = not folds
    elif kind == "chrono":
        queue = list(data.get("queue", []))
        queue.append(tactic)
        data["queue"] = queue[-2:]
        if len(queue) == 1:
            text = f"【{tactic}】没有落下，只在未来留下一道淡淡的光。年年伸爪捞了个空：“它把我们的招藏起来了！”"
        elif set(queue[-2:]) == {"强袭猛攻", "稳固协防"}:
            first = queue[-2]
            text = f"上一息的【{first}】终于从钟纹里掉了出来。年年一脚踩住现在：“接上啦！不许再让它偷秒针！”"
            complete = True
        else:
            text = "两道同样的动作挤在同一格钟纹里，谁也没能落下。年年追着秒针直跺脚：“别重复啦，换个拍子接住它！”"
    elif kind == "grief":
        tide = int(data.get("tide", 2))
        if tactic == "强袭猛攻":
            if chain_name == "借势反扑":
                tide = max(0, tide - 1)
                text = (
                    "年年用尾巴勾住你的手腕，把你挥出去的力气硬生生拽了回来。\n\n"
                    "镰刀没吃到新的怒气，缝里的黑水立刻退下去一截。"
                )
            else:
                tide = min(3, tide + 1)
                text = "爪光越亮，镰刀里的哭声反而越响。年年咬住嘴唇：“它在吃我们的火气……先别喂它了。”"
        elif tactic == "稳固协防":
            tide = max(0, tide - 1)
            text = "你们护住彼此，没有让新的低语钻进来。镰刀上的黑影薄了一层。"
        else:
            tide = min(3, tide + 1)
            text = failure_text
        data["tide"] = tide
        complete = tide == 0
    elif kind == "golem":
        armor = list(data.get("armor", []))
        if tactic in {"强袭猛攻", "稳固协防"} and armor:
            remove_count = 2 if chain_name == "借势反扑" else 1
            armor_target = "核心甲" if target == "核心" else target
            removed_parts = []
            if armor_target in armor:
                removed_parts.append(armor.pop(armor.index(armor_target)))
            while len(removed_parts) < remove_count and armor:
                removed_parts.append(armor.pop(0))
            removed = "、".join(removed_parts)
            if tactic == "强袭猛攻":
                if chain_name == "借势反扑":
                    text = f"重拳被防线带偏，你们踩着反震一口气卸下【{removed}】。年年甩甩爪尖：“它自己撞开的路，当然归我们用！”"
                else:
                    text = f"【{removed}】轰然崩开，反震也顺着手臂撞了回来。年年龇着小虎牙：“硬是硬，可它真的会碎！”"
            else:
                text = f"重拳砸空，反震从地底咬裂了【{removed}】。年年贴地滑回来：“笨石头，自己拆自己啦！”"
        else:
            text = failure_text
        data["armor"] = armor
        complete = not armor
    elif kind == "star":
        corruption = int(data.get("corruption", 2))
        stars = int(data.get("stars", 3))
        if tactic == "强袭猛攻":
            corruption = max(0, corruption - 1)
            if chain_name == "借势反扑":
                text = "你们从守住的缝隙里贴身反扑，爪光只划开腐化，没有碰到身后的残星。年年回头数了数，尾巴终于松下来：“都在。好啦，继续！”"
            else:
                stars = max(0, stars - 1)
                text = "腐化外壳被撞开，身后的残星也跟着暗了一颗。年年回头看了一眼，声音一下小了：“别再碰到它们了……”"
        elif tactic == "稳固协防":
            corruption = max(0, corruption - 1)
            text = "你们替残星挡下光束。守护者的拳停了半拍，缠在它身上的黑色又淡了一层。"
        else:
            text = failure_text
        data["corruption"] = corruption
        data["stars"] = stars
        complete = corruption == 0
    elif kind == "archive":
        pages = int(data.get("pages", 2))
        recorded = list(data.get("recorded", []))
        if tactic == "强袭猛攻":
            if "强袭猛攻" in recorded:
                text = "书页提前排成了同样的爪痕，把攻击原样夹住。年年气得去掰书脊：“抄一次还不够呀！”"
            else:
                pages = max(0, pages - 1)
                recorded.append("强袭猛攻")
                text = "一叠活页被撕开，剩下的书页却飞快记下了出爪方向。"
        elif tactic == "稳固协防":
            recorded.clear()
            text = "你们将书库压得合上封面。年年坐在书脊上晃了晃腿：“这一页不许抄，下一页也不许！”"
        else:
            text = failure_text
        data["pages"] = pages
        data["recorded"] = recorded
        complete = pages == 0
    elif kind == "paradox":
        rule = str(data.get("rule", "assault"))
        stance = max(0, int(data.get("stance", 2)))
        expected = GENERIC_ENEMY_INTENTS[rule]["counter"]
        if tactic == expected and not (tactic == "观察弱点" and not observation_success):
            stance = max(0, stance - 1)
            data["stance"] = stance
            if stance == 0:
                text = "最后一条怪规矩刚要合拢，就被你们从中间顶开。年年踩住乱滚的齿轮：“哼，这题不许重算！”"
                complete = True
            else:
                choices = [key for key in GENERIC_ENEMY_INTENTS if key != rule]
                data["rule"] = random.choice(choices)
                text = "一层架势咔哒碎开，剩下的齿轮却立刻倒转。年年把你拉近一点：“还有一层，别被它换掉方向！”"
        else:
            old_rule = rule
            choices = [key for key in GENERIC_ENEMY_INTENTS if key != old_rule]
            data["rule"] = random.choice(choices)
            text = failure_text or "机芯吞下这一招，立刻吐出另一条相反的规矩。年年抱住脑袋：“怎么还会临时改题呀！”"
    elif kind == "echo":
        echo = str(data.get("echo", ""))
        if not echo:
            data["echo"] = tactic
            text = f"【{tactic}】被黑雾学走，隔着一拍又从身后响起。年年立刻回头：“它把刚才那招藏进回声里了！”"
        elif {echo, tactic} == {"强袭猛攻", "稳固协防"}:
            text = "一招追上、一招收住，返回的回声正好撞在原声上。年年捂住耳朵：“好啦好啦，都给本小姐安静！”"
            complete = True
        else:
            data["echo"] = tactic
            text = failure_text or "两道相同的回声叠在一起，黑雾又厚了一层。年年摇摇耳朵：“别跟着它重复，换个拍子！”"
    elif kind == "cactoid":
        spines = int(data.get("spines", 2))
        if tactic == "稳固协防":
            spines = max(0, spines - 1)
            text = "结晶仙人掌一头扑空，晶刺撞在地上碎了一圈。年年躲在你身后探出脑袋：“再来一次，它就没地方扎尾巴啦！”"
        elif tactic == "强袭猛攻":
            if chain_name == "借势反扑" and spines:
                spines = max(0, spines - 1)
                text = "它扑空后还没扎稳，你们便从秃掉的一侧撞了进去。又一圈晶刺碎落，年年护着尾巴直乐：“嘿嘿，这次轮到它扎自己啦！”"
            else:
                text = "爪光撞上晶刺，竟原路弹了回来。年年抱着尾巴跳开：“说了会扎手！不许再拿本小姐试硬度！”"
        else:
            text = failure_text
        data["spines"] = spines
        complete = spines == 0
    else:
        intent = current_intent or str(data.get("intent", "assault"))
        intent_data = _intent_data(intent)
        expected = str(intent_data["counter"])
        complete = True
        if tactic == expected and not (
            actual_tactic == "观察弱点" and not observation_success
        ):
            text = "你们踩中了它换气的空当。年年的尾巴在你腕边轻轻一勾：“这一步接住啦，接下来一起扑！”"
        else:
            state["intent_blocked_tactic"] = actual_tactic
            text = failure_text or (
                "年年猛地扣住你的手腕，把你从那道攻势边上拽了回来："
                "“啧，这一步没接住！先看它下一次怎么动，别照着旧影乱扑喵！”"
            )

    state["tactical_state"] = data
    return {"counter": False, "complete": complete, "text": text}


def _tactical_victory_text(monster_id: str, state: T_State, fallback: str) -> str:
    data = dict(state.get("tactical_state") or {})
    if monster_id == "glitched_mimic":
        return (
            "箱盖最后挣扎着咬了两下，还是哗啦一声散成满地零件。"
            "年年从牙缝里抢救出一小袋鱼干，抱进怀里：“这个不算战利品，是本小姐的精神损失！”"
        )
    if monster_id == "origami_dragon":
        return (
            "最后一道折痕松开，纸龙变回一张安静的白纸。"
            "年年接住纸角，偷偷折了条小鱼尾巴：“赢来的，当然可以带回家。”"
        )
    if monster_id == "chrono_wasp":
        return (
            "蜂翼停下，四周乱跑的秒针终于一格格归位。"
            "年年拍掉肩上的钟屑，伸手在你眼前晃了晃：“回来啦？这次可不许慢本小姐一秒。”"
        )
    if monster_id == "grief_harvester":
        return (
            "镰刀里的悲潮落成细雨，那道瘦长的影子也随雨淡去。"
            "年年安静地挨着你站了一会儿，才小声催促：“走啦。衣服湿着会冷。”"
        )
    if monster_id == "obsidian_golem":
        return (
            "失去重甲后，魔像胸口的火慢慢熄成一块温热的石头。"
            "年年把碎甲摆回它脚边：“守了这么久，坐下歇会儿吧。”"
        )
    if monster_id == "starforged_guardian":
        stars = max(0, min(3, int(data.get("stars", 3))))
        if stars == 3:
            ending = "三点残星一颗也没少，绕着它缓缓亮了起来。"
        elif stars:
            ending = f"还剩 {stars} 点残星，在它身后轻轻闪烁。"
        else:
            ending = "它回头望了一眼，身后只剩安静的星灰。"
        return (
            f"腐化褪去，守护者终于放下了拳头。{ending}"
            "年年仰头挥了挥爪子：“晚安，大个子。”"
        )
    if monster_id == "voracious_archive":
        return (
            "书库打了个响亮的纸嗝，把偷记的招式和故事全吐了出来。"
            "年年赶紧护住那页小鱼干品鉴：“这一篇不许没收，本小姐还没写完！”"
        )
    if monster_id == "paradox_engine":
        return (
            "最后一颗齿轮卡住，半空中互相打架的规矩一条条消失。"
            "年年把那颗罪魁祸首踢远一点：“哼，终于不用陪它做怪题了。”"
        )
    if monster_id == "echoing_nightmare":
        return (
            "回声一层层散开，最后只剩你们靠得很近的呼吸。"
            "年年这才松开捂着你耳朵的手，别过脸哼了一声：“本小姐的声音，记清楚就好。”"
        )
    if monster_id == "crystalline_cactoid":
        return (
            "软根失去光芒，满身晶刺叮叮当当落了一地。"
            "年年谨慎地碰了碰最圆的一颗，确认不扎手才塞给你：“这个可以捡。尾巴说的。”"
        )
    return fallback


def _tactical_defeat_text(monster_id: str, fallback: str) -> str:
    texts = {
        "glitched_mimic": "箱盖趁乱咬住背包，把你们一路拖出了战场。年年抱着剩下的东西追得气喘吁吁：“下次先拆它的牙！”",
        "origami_dragon": "刚压平的折痕又被风卷起。纸刃追着你们飞了好远，年年护住脸颊直跺脚：“回家先找把大剪刀！”",
        "chrono_wasp": "攻击全落在迟到的一秒里。年年抓住你的手退回裂口外：“先回来。再追下去，我们连晚饭都会错过。”",
        "grief_harvester": "悲潮漫过脚边，你们连抬手的力气都被冲散。年年一路攥着你的袖口，直到那阵哭声再也听不见。",
        "obsidian_golem": "重甲没有倒下，震波先把你们推出了石门。年年揉着发麻的肉垫，嘴硬地小声说：“只是石头太厚，不是本小姐爪子软。”",
        "starforged_guardian": "引力将每一步都压回原处。年年护着最后看见的星光退开：“先让它们亮着。我们还会回来。”",
        "voracious_archive": "活页把战术一招不漏地抄走，又合起封面把你们弹了出去。年年气得拍门：“抄袭猫爪还赶作者，坏书！”",
        "paradox_engine": "相反的两道力量同时落下，把你们送回裂隙入口。年年晕乎乎地扶住你：“今天不许再提齿轮……听见就头疼。”",
        "echoing_nightmare": "回声越叠越厚，连彼此的声音都被挤远。年年摸索着抓住你的手，带你从黑雾里退了出来。",
        "crystalline_cactoid": "晶刺追着脚步炸开，你们只好护住尾巴撤退。年年走出很远还在回头瞪它：“等刺掉光，看谁还敢扎人！”",
    }
    return texts.get(monster_id, fallback)


def _omen_encounter_text(
    omen_encounter: dict, base_difficulty: int, omen_difficulty: int,
    analyzer_active: bool,
) -> str:
    kind = omen_encounter.get("kind")
    scene_text = str(omen_encounter.get("text", ""))
    if kind == "intruder":
        return f"【黄昏越界·异乡来客】\n{scene_text}"

    if kind == "pack":
        count = max(1, int(omen_encounter.get("count", 1)))
        formation = float(omen_encounter.get("formation_multiplier", 1.0))
        cooperation = float(omen_encounter.get("cooperation_multiplier", 1.0))
        buff_name = str(omen_encounter.get("pack_buff_name", "众影同声"))
        single_power = max(1, int(round(base_difficulty * OMEN_DIFFICULTY_MULTIPLIER)))
        formation_power = max(1, int(round(single_power * formation)))
        buff_percent = int(round((cooperation - 1.0) * 100))
        lines = [
            f"🌒【黄昏群潮·{buff_name}】",
            f"👥 {MONSTERS[omen_encounter['monster_id']]['name']} × {count}",
        ]
        if analyzer_active:
            if omen_encounter.get("pack_buff_suppressed"):
                buff_line = (
                    f"🤝【{buff_name}】已被断群刻痕截断｜额外威胁 +0%"
                )
            else:
                buff_line = (
                    f"🤝【{buff_name}】协作威胁 +{buff_percent}%"
                )
            lines.extend([
                "",
                "🔍【镜片读数】",
                f"📊 单只 {single_power}｜群潮合力 {formation_power}",
                buff_line,
                f"⚠️ 总威胁 {omen_difficulty}",
            ])
        lines.extend(["", scene_text])
        return "\n".join(lines)

    if kind == "rivalry":
        winner_id = str(omen_encounter.get("monster_id", ""))
        loser_id = str(omen_encounter.get("defeated_monster_id", ""))
        winner_name = MONSTERS.get(winner_id, {}).get("name", winner_id)
        loser_name = MONSTERS.get(loser_id, {}).get("name", loser_id)
        attack_name = str(omen_encounter.get("rivalry_attack_name", "裂隙猛击"))
        remaining = max(0.0, min(1.0, float(omen_encounter.get("injury", 1.0))))
        winner_initial = max(
            1, int(round(base_difficulty * OMEN_DIFFICULTY_MULTIPLIER))
        )
        loser_initial = max(
            1, int(round(
                int(MONSTERS.get(loser_id, {}).get("difficulty", 1))
                * OMEN_DIFFICULTY_MULTIPLIER
            ))
        )
        winner_damage = max(0, winner_initial - omen_difficulty)
        loss_percent = int(round((1.0 - remaining) * 100))
        rivalry_result = str(omen_encounter.get("rivalry_result", ""))
        loser_fled = rivalry_result == "flee"
        winner_bar, winner_percent, winner_condition = _health_bar(remaining)
        loser_bar, loser_percent, loser_condition = _health_bar(
            1.0 if loser_fled else 0.0
        )
        if loser_fled:
            loser_condition = "逃离"
        lines = [
            "⚔️【领域死斗】",
            f"{winner_name} VS {loser_name}",
            "",
            scene_text,
        ]
        lines.append("")
        if analyzer_active:
            lines.append("🔍【镜片读数】")
            if loser_fled:
                lines.append(
                    f"📊 {loser_name}｜{loser_percent}%｜{loser_condition}"
                )
            else:
                lines.append(f"📊 {loser_name}｜0%｜{loser_condition}")
            lines.append(
                f"📊 {winner_name}｜{winner_percent}%｜{winner_condition}"
            )
        else:
            lines.extend([
                "📊【死斗结果】",
                f"{loser_name}｜{loser_condition}",
                f"{winner_name}｜{winner_percent}%｜{winner_condition}",
            ])
        return "\n".join(lines)

    return scene_text


def _rift_reward_scent(multiplier: float) -> str:
    if multiplier > 1.0:
        return (
            "年年的鼻尖忽然动了动，眼睛也跟着亮起来："
            "“它身后藏着好浓的宝物味……哼，本小姐才不是为了亮晶晶才认真哦！”"
        )
    return ""


def _strategy_followup_prompt(user: dict, monster: dict, state: T_State) -> str:
    """真实显示机制结算后的战场与战术。"""
    if state.get("turn_combat"):
        return _tactical_round_prompt(user, monster, state)
    return _combat_choice_prompt(user, monster, state)


def _quick_combat_choice_prompt(user: dict, monster: dict, state: T_State) -> str:
    """旧式一回合战斗卡：只保留三种基础战术与羁绊胜负判定。"""
    difficulty = max(1, int(state.get("combat_difficulty", monster["difficulty"])))
    bond_power = _displayed_bond_power(user, state)
    effective_user = _combat_effective_user(user, state)
    ratio = float(bond_power) / difficulty
    base = 0.6 * ratio + float(state.get("strategy_success_bonus", 0.0))
    equipment_bonus = rift_equipment_success_bonus(effective_user)

    strong = base + 0.25 + equipment_bonus
    guard = base - 0.1 + equipment_bonus
    equipped_armor = effective_user.get("nian_equipment", {}).get("armor")
    if equipped_armor == "星辰壁垒胸甲 (镜反)":
        guard += 0.2
    elif equipped_armor == "星辰壁垒胸甲":
        guard += 0.1
    observation = 0.4 * ratio
    equipped_charm = effective_user.get("nian_equipment", {}).get("charm")
    observation += {
        "真理之眼": 0.15,
        "真理之眼 (全知)": 0.25,
        "两仪裁定": 0.12,
    }.get(equipped_charm, 0.0)
    observation = min(0.8 + {
        "真理之眼": 0.15,
        "真理之眼 (全知)": 0.25,
        "两仪裁定": 0.12,
    }.get(equipped_charm, 0.0), observation)

    def actual_one_round_chance(value: float) -> float:
        if bond_power > difficulty * 1.5:
            capped = max(0.05, min(1.0, value))
        elif bond_power > difficulty:
            capped = max(0.05, min(0.95, value))
        else:
            capped = max(0.05, min(1.0, value))
        return capped

    lines = [
        "⚡【熟路速战·一回合】",
        "年年合上厚厚的战地手记，把三张旧纸条拍进你掌心："
        "“只看这一扑。踩空就撤，不会再补第二回合喵！”",
    ]
    if "战术分析仪" in user.get("inventory", []):
        lines.append(
            f"📊 我方 {bond_power}｜对方 {difficulty}｜"
            f"猛攻 {actual_one_round_chance(strong):.0%}｜"
            f"协防 {actual_one_round_chance(guard):.0%}｜"
            f"观察 {actual_one_round_chance(observation):.0%}"
        )
    lines.extend([
        "1. 强袭猛攻（胜算更高；失手时损失更重）",
        "2. 稳固协防（胜算偏低；失手时护住更多）",
        "3. 观察弱点（赌一次看破；仍是一回合定胜负）",
    ])
    if "烟雾弹" in user.get("inventory", []):
        lines.append("4. 撒烟开溜（消耗烟雾弹）")
    lines.append(
        "⏳ 年年勾住你的手指：“两分钟。再发呆，这一扑就只好让给对面啦！”"
    )
    return "\n".join(lines)


def _direct_quick_choice(value: str) -> str:
    compact = str(value or "").replace(" ", "")
    aliases = {
        "速战1": "强袭猛攻", "快速解决1": "强袭猛攻", "快速结算1": "强袭猛攻",
        "速战2": "稳固协防", "快速解决2": "稳固协防", "快速结算2": "稳固协防",
        "速战3": "观察弱点", "快速解决3": "观察弱点", "快速结算3": "观察弱点",
    }
    return aliases.get(compact, "")


async def _resolve_quick_combat_choice(
    bot: Bot,
    event: GroupMessageEvent,
    matcher: Matcher,
    user: dict,
    monster: dict,
    floor: int,
    state: T_State,
    quick_choice: str,
) -> None:
    user_id = str(event.user_id)
    if not _begin_combat_resolution(state):
        await matcher.finish(
            "年年按住你的手：“刚才那一下还没结算，等我数完喵。”"
        )
        return

    _cancel_combat_timer(user_id)
    _record_rift_tactic(user_id, user, quick_choice)
    _consume_pending_analyzer_use(user, state)
    hellfire_text = _activate_turn_hellfire(user_id, user, state)
    combat_user = _combat_effective_user(user, state)
    bond_power = _turn_bond_power(user, state)
    monster_difficulty = max(
        1, int(state.get("combat_difficulty", monster["difficulty"]))
    )
    base_success_chance = (
        0.6 * (bond_power / monster_difficulty)
        + float(state.get("strategy_success_bonus", 0.0))
    )
    strategy_penalty = float(state.get("strategy_penalty_multiplier", 1.0))
    if quick_choice == "强袭猛攻":
        success_chance = base_success_chance + 0.25
        penalty_multiplier = 2.0 * strategy_penalty
    elif quick_choice == "稳固协防":
        success_chance = base_success_chance - 0.1
        armor = combat_user.get("nian_equipment", {}).get("armor")
        if armor == "星辰壁垒胸甲 (镜反)":
            success_chance += 0.2
        elif armor == "星辰壁垒胸甲":
            success_chance += 0.1
        penalty_multiplier = 0.5 * strategy_penalty
    else:
        charm = combat_user.get("nian_equipment", {}).get("charm")
        bonus_chance = {
            "真理之眼": 0.15,
            "真理之眼 (全知)": 0.25,
            "两仪裁定": 0.12,
        }.get(charm, 0.0)
        observation_chance = max(
            0.05,
            min(
                0.8 + bonus_chance,
                0.4 * (bond_power / monster_difficulty) + bonus_chance,
            ),
        )
        success_chance = observation_chance - rift_equipment_success_bonus(
            combat_user
        )
        penalty_multiplier = strategy_penalty

    state["quick_resolution"] = True
    state["directed_part_rewards"] = []
    quick_text = (
        f"⚡ 已选择【{quick_choice}】速战\n"
        "📊 一回合定胜负｜不获得定向战利品\n\n"
        "年年握紧你的手：“就这一下，别眨眼喵！”"
    )
    await bot.send(
        event,
        message=(f"{hellfire_text}\n\n" if hellfire_text else "") + quick_text,
    )
    combat_monster = dict(monster)
    combat_monster["difficulty"] = monster_difficulty
    await _guarded_combat_resolution(
        bot,
        event,
        user,
        combat_monster,
        RIFT_FLOORS[floor],
        success_chance,
        penalty_multiplier,
        state,
        bond_power,
    )
    await matcher.finish()


def _combat_choice_prompt(user: dict, monster: dict, state: T_State) -> str:
    difficulty = max(1, int(state.get("combat_difficulty", monster["difficulty"])))
    bond_power = _displayed_bond_power(user, state)
    effective_user = _combat_effective_user(user, state)
    analyzer_active = "战术分析仪" in user.get("inventory", [])
    blocked_tactics = {
        tactic for tactic in (
            state.get("memory_blocked_tactic"),
            state.get("intent_blocked_tactic"),
        ) if tactic
    }
    strategy_bonus = float(state.get("strategy_success_bonus", 0.0))
    lines = []
    tutorial_lines = {
        1: "🐾 年年指向它抬起的前爪：“它要正面扑过来，先回【2】稳固协防。打完再看红心和护盾怎么变喵。”",
        2: "🐾 年年盯着那团乱晃的影子：“先回 3。看清以后，它下一步想做什么就藏不住啦。”",
        3: "🐾 年年拍了拍你的手背：“进攻时带上目标名，比如【1 吞食胶口】。处理掉它，招式才会真的变喵。”",
    }
    tutorial_text = tutorial_lines.get(int(state.get("tutorial_lesson", 0) or 0))
    if tutorial_text:
        lines.extend([tutorial_text, ""])

    tactic_names = ["强袭猛攻", "稳固协防", "观察弱点"]
    turn = dict(state.get("turn_combat") or {})
    if turn:
        blocked_tactics.update(_adaptive_blocked_tactics(state))
        ratio = max(0.35, min(2.25, bond_power / difficulty))
        observation = 0.4 * (bond_power / difficulty)
        equipped_charm = effective_user.get("nian_equipment", {}).get("charm")
        observation_bonus = {
            "真理之眼": 0.15, "真理之眼 (全知)": 0.25, "两仪裁定": 0.12,
        }.get(equipped_charm, 0.0)
        observation = max(
            0.05,
            min(0.8 + observation_bonus, observation + observation_bonus),
        )
        if analyzer_active:
            lines.extend([_tactical_analyzer_panel(user, monster, state), ""])
        option_details = {
            "强袭猛攻": "打伤敌人；接在协防后会借势反扑",
            "稳固协防": "造成少量伤害并生成护盾",
            "观察弱点": "尝试看破；看漏仍会挨这一击",
        }
        displayed_tactics = [
            (number, tactic_names[int(number) - 1])
            for number in ("1", "2", "3")
        ]
        options = []
        for number, displayed_tactic in displayed_tactics:
            detail = (
                "这一步被它压住了，换一招！"
                if displayed_tactic in blocked_tactics else
                option_details[displayed_tactic]
            )
            options.append(f"{number}. {displayed_tactic} ({detail})")
        lines.extend(options)
        cooldowns = dict(turn.get("skill_cooldowns", {}))
        sealed = "封印" in dict(turn.get("player_statuses", {}))
        selected_art = str(state.get("battle_art", ""))
        combo_points = max(0, int(turn.get("combo_points", 0)))
        if selected_art in BATTLE_ARTS:
            cooldown = max(0, int(cooldowns.get(selected_art, 0)))
            cost = _battle_art_cost(selected_art, turn, effective_user)
            adaptive_art_reason = _adaptive_art_block_reason(selected_art, state)
            if adaptive_art_reason:
                suffix = adaptive_art_reason
            elif sealed:
                suffix = "装备纹路被压暗"
            elif cooldown:
                suffix = f"还需缓 {cooldown} 回合"
            elif combo_points < cost:
                suffix = f"连携 {combo_points}/{cost}"
            else:
                suffix = f"消耗 {cost} 点连携"
            executable = not (
                adaptive_art_reason or sealed or cooldown or combo_points < cost
            )
            displayed_art = _battle_art_display_name(selected_art)
            if executable:
                lines.append(f"5. {displayed_art} ({suffix})")
            else:
                lines.append(f"▫️ {displayed_art} 暂不可用（{suffix}）")
        if combo_points >= 3:
            lines.append("11. 羁绊连携 (消耗 3 点连携)")
        parts = _active_turn_parts(state)
        if parts:
            active_monster_id = _active_combat_monster_id(state)
            target_names = "／".join(str(part["name"]) for part in parts)
            attack_number = next(
                (number for number, displayed_tactic in displayed_tactics if displayed_tactic == "强袭猛攻"),
                "1",
            )
            example_target = str(parts[0]["name"])
            special_hints = [
                f"{part['name']}：{_target_action_hint(active_monster_id, part)}"
                for part in parts
                if _target_action_hint(active_monster_id, part)
            ]
            if special_hints:
                example_rule = _target_resolution_rule(active_monster_id, parts[0])
                allowed_roles = set(example_rule.get("roles", set()))
                example_number = next(
                    (
                        number for number, displayed_tactic in displayed_tactics
                        if displayed_tactic in allowed_roles
                    ),
                    attack_number,
                )
                lines.append(f"🎯 选定目标：{target_names}")
                lines.append("🧩 " + "｜".join(special_hints))
                lines.append(
                    f"年年用尾巴点住名字：“动作后面带上它，像【{example_number} {example_target}】这样喵！”"
                )
            else:
                lines.append(
                    f"🎯 进攻要带目标：{target_names}（如【{attack_number} {example_target}】）"
                )
        if "烟雾弹" in user.get("inventory", []):
            lines.append("4. 撒烟开溜 (消耗烟雾弹)")
        if _fast_resolution_available(user, monster, state):
            lines.append("⚡ 速战1／速战2／速战3（一条消息结算；无定向收获）")
        selected_supply = str(state.get("battle_supply", ""))
        supply_unused = not bool(turn.get("supply_used"))
        if selected_supply == "裂晶破甲楔" and supply_unused and parts:
            lines.append("6. 使用裂晶破甲楔＋目标 (一次性造成 60 点目标破甲)")
        if selected_supply == "醒梦熏香" and supply_unused:
            lines.append("7. 点燃醒梦熏香 (清状态，恢复血量并获得护盾)")
        if "老式相机" in user.get("inventory", []) and "一卷胶卷" in user.get("inventory", []):
            lines.append("📷 战场摄影 (消耗一卷胶卷；本回合只留证据)")
        return "\n".join(lines)

    if analyzer_active:
        status, nian_line = _rift_power_assessment(bond_power, difficulty)
        lines.extend([
            f"🔍【战术分析仪】己方战力: {bond_power} VS 敌方战力: {difficulty} ({status})",
            nian_line,
            "---------------------------------",
        ])
        base = 0.6 * (bond_power / difficulty) + strategy_bonus
        equipment_bonus = rift_equipment_success_bonus(effective_user)

        def capped(chance):
            if difficulty < bond_power < difficulty * 1.5:
                return max(0.05, min(0.95, chance))
            return max(0.05, min(1.0, chance))

        strong = capped(base + 0.25 + equipment_bonus)
        defense = base - 0.1 + equipment_bonus
        equipped_armor = effective_user.get("nian_equipment", {}).get("armor")
        if equipped_armor == "星辰壁垒胸甲 (镜反)":
            defense += 0.2
        elif equipped_armor == "星辰壁垒胸甲":
            defense += 0.1
        defense = capped(defense)
        observation = 0.4 * (bond_power / difficulty)
        equipped_charm = effective_user.get("nian_equipment", {}).get("charm")
        observation_bonus = {
            "真理之眼": 0.15, "真理之眼 (全知)": 0.25,
        }.get(equipped_charm, 0.0)
        observation = max(
            0.05,
            min(0.8 + observation_bonus, observation + observation_bonus),
        )
        rates = [f"胜率: {strong:.0%}", f"胜率: {defense:.0%}", f"观察成功率: {observation:.0%}"]
        for index, (name, rate) in enumerate(zip(tactic_names, rates), start=1):
            suffix = "这一招被压住了，换一招" if name in blocked_tactics else rate
            lines.append(f"{index}. {name} ({suffix})")
    else:
        ordinary_tactics = [
            "1. 强袭猛攻 (跟本小姐一起扑！踩空背包会痛哦)",
            "2. 稳固协防 (躲我尾巴后面，挨打不那么疼~)",
            "3. 观察弱点 (星眸凝视，揪出它的小破绽！)",
        ]
        for blocked_tactic in blocked_tactics:
            if blocked_tactic not in tactic_names:
                continue
            blocked_index = tactic_names.index(blocked_tactic)
            ordinary_tactics[blocked_index] = (
                f"{blocked_index + 1}. {blocked_tactic} (这一步被它盯住了，换一招！)"
            )
        lines.extend([
            "🐾 [年年已就位] “笨蛋，看准了再出爪喵！”",
            "",
            ordinary_tactics[0],
            "",
            ordinary_tactics[1],
            "",
            ordinary_tactics[2],
        ])
    if "烟雾弹" in user.get("inventory", []):
        lines.append("4. 撒烟开溜 (消耗烟雾弹)")
    return "\n".join(lines)



async def _check_and_consume_rift_loot_buff(user_id: str) -> (bool, str):
    """
    检查并消耗裂隙探索寻宝类Buff。
    - 如果Buff存在，则消耗一次使用次数，并返回True和一个通知消息。
    - 如果不存在或已用完，则返回False和空字符串。
    """
    user = get_or_create_user(user_id)
    active_buffs = user.get('active_buffs', [])
    buff_name_to_check = "星旅者的指引"
    buff_found = False
    notification_message = ""

    # 查找Buff
    buff_to_modify = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == buff_name_to_check), None)

    if buff_to_modify:
        buff_found = True
        buff_to_modify['uses'] = buff_to_modify.get('uses', 1) - 1 # 消耗次数
        
        if buff_to_modify['uses'] > 0:
            notification_message = f"【{buff_name_to_check}】罗盘的指针微微发光，指引着你前方的道路...（剩余 {buff_to_modify['uses']} 次）"
        else:
            notification_message = f"【{buff_name_to_check}】罗盘的光芒耗尽了，它的指引效果也随之消失。"
            # 如果次数用尽，则移除该Buff
            active_buffs[:] = [b for b in active_buffs if not (isinstance(b, dict) and b.get("name") == buff_name_to_check and b.get('uses', 0) <= 0)]
        
        # 将变动更新到数据库
        update_user_assets_hybrid(user_id, {'active_buffs': active_buffs})
        
    return buff_found, notification_message


def _prepare_rewards_for_claiming(boss_data: dict, is_victory: bool, final_blow_user_id: str = None):
    """
    增计算所有参与者的奖励，并将其存入待领取数据库，而不是直接发放。
    这个函数是新架构的核心，它确保了奖励只被计算和存储，完全不涉及任何消息发送。
    """
    participants = boss_data.get('participants', {})
    beast_name = boss_data['name']
    
    # 初始化本次待领取奖励
    rewards_to_claim = {
        "id": "world_boss_rewards_to_claim",
        "is_active": True, # 将领取通道设置为“开启”。
        "boss_name": beast_name,
        "rewards": {}
    }

    if is_victory:
        # 分支A：讨伐胜利时的奖励计算
        sorted_damagers = sorted(participants.items(), key=lambda item: item[1]['damage'], reverse=True)

        # 遍历所有伤害者，逐一打包他们的奖励。
        for i, (user_id, data) in enumerate(sorted_damagers):
            # 为每个用户创建一个独立的奖励包裹和对应的描述文本。
            user_reward = {"package": [], "summary_text": ""}
            summary_lines = []
            
            # 计算参与奖励。
            participation_frags = random.randint(2000, 5000)
            user_reward["package"].append(("item", "裂隙碎片", participation_frags))
            user_reward["package"].append(("item", "混沌催化剂", 1))
            summary_lines.append(f"- 参与奖: 裂隙碎片 x{participation_frags}, 混沌催化剂 x1")

            # 计算排名奖励。
            rank = i + 1
            if rank == 1:
                user_reward["package"].append(("item", "拉赫姆的残破核心", 1))
                user_reward["package"].append(("item", "裂隙碎片", 50000))
                user_reward["package"].append(("title", "世界的拯救者"))
                summary_lines.append(f"- 排名第1: 【拉赫姆的残破核心】x1, 额外碎片 x50000, 称号「世界的拯救者」")
            elif 2 <= rank <= 5:
                user_reward["package"].append(("item", "遗落的星辉", 1))
                user_reward["package"].append(("item", "裂隙碎片", 20000))
                user_reward["package"].append(("title", "英勇的挑战者"))
                summary_lines.append(f"- 排名 {rank}: 遗落的星辉 x1, 额外碎片 x20000, 称号「英勇的挑战者」")
            elif 6 <= rank <= 20:
                user_reward["package"].append(("item", "混沌之核", 10))
                user_reward["package"].append(("item", "裂隙碎片", 10000))
                summary_lines.append(f"- 排名Top20: 混沌之核 x10, 额外碎片 x10000")

            # 计算最后一击奖励。
            if user_id == final_blow_user_id:
                user_reward["package"].append(("item", "裂隙碎片", 15000))
                user_reward["package"].append(("title", "终结者"))
                summary_lines.append(f"- 最终一击: 额外碎片 x15000, 称号「终结者」")

            user_reward["summary_text"] = "\n".join(summary_lines)
            # 将这位用户的完整奖励信息存入总清单，并标记为“未领取”。
            rewards_to_claim["rewards"][user_id] = {**user_reward, "claimed": False}
    else:
        # 分支B：讨伐失败时的安慰奖计算
        for user_id, data in participants.items():
            frags = int(data['damage'] * 0.01) # 按伤害的1%返还
            if frags > 0:
                user_reward = {
                    "package": [("item", "裂隙碎片", frags)],
                    "summary_text": f"虽然我们失败了，但你的勇气值得铭记。这是你奋战的证明：\n- 裂隙碎片 x{frags}",
                    "claimed": False
                }
                rewards_to_claim["rewards"][user_id] = user_reward

    # 步骤2：合并写入；旧的未领取包裹不能被新一轮讨伐覆盖。
    prepared = merge_world_boss_rewards(
        rewards_to_claim,
        boss_data.get("spawn_time", 0),
        10 if is_victory else 75,
    )
    if prepared:
        print(f"[世界Boss|奖励系统] 已为 {len(rewards_to_claim['rewards'])} 名玩家准备好待领取的奖励。")
    return prepared


# ---
# 1. 裂隙探索核心设定
# ---

# 每日初始体力
DAILY_STAMINA = 100
# 每场基础战斗生命；临时生命只在当场生效
DAILY_RIFT_HEALTH = 150
# 每日伤势上限；达到上限后等次日 05:00 清零
MAX_RIFT_INJURY = 100
# 每次探索消耗的体力
STAMINA_COST = 20

RIFT_TUTORIAL_ENCOUNTERS = {
    1: ("whispering_shadow", "assault"),
    2: ("aberrant_eye", "conceal"),
    3: ("gluttonous_slime", "slime_devour"),
}


def _stamina_potion_tiered_pricing(max_floor: int) -> list[tuple[int, int]]:
    """按已解锁裂隙收益和购买顺序计算每日三瓶体力药水价格。"""

    floor = min(max(1, int(max_floor)), max(RIFT_FLOORS))
    floor_data = RIFT_FLOORS[floor]
    average_fragments = (
        int(floor_data.get("min_fragments", 5))
        + int(floor_data.get("max_fragments", 10))
    ) / 2
    base_price = max(25, math.ceil((average_fragments * 0.75) / 25) * 25)
    second_price = math.ceil((base_price * 1.50) / 25) * 25
    third_price = math.ceil((base_price * 2.25) / 25) * 25
    return [(1, base_price), (2, second_price), (3, third_price)]


def _auditor_evidence(user: dict) -> dict[str, bool]:
    """审计官第二条审查路线接受的跨系统记录。"""

    housing = dict(user.get("housing") or {})
    farm = dict(user.get("farm_state") or {})
    bank = dict(user.get("bank_savings") or {})
    return {
        "家园已落成": bool(housing.get("type")),
        "农场已复垦": bool(farm.get("unlocked")),
        "料理形成稳定经营": (
            int(user.get("cooking_skill", 0)) >= 30
            or len(user.get("unlocked_recipes", [])) >= 4
        ),
        "银行留有经营准备金": int(bank.get("balance", 0)) >= 5_000,
    }


AUDITOR_CREDENTIAL_ROUTES = {
    "家园已落成": ("家园", "房契护住开场，获得 20 点护盾"),
    "农场已复垦": ("农场", "把耕作记录压上桌，开场削去 12 点破势"),
    "料理形成稳定经营": ("料理", "灶台流水接稳开场，获得 1 点连携并抵住一次控制"),
    "银行留有经营准备金": ("银行", "缴纳复核保证金，直接结束审查；不获得裂隙碎片"),
}


def _auditor_bank_review_fee(floor: int) -> int:
    """保证金只消耗小鱼干；不兑换裂隙碎片，避免形成跨货币套利。"""
    return max(500, min(1_200, int(math.ceil((500 + max(1, floor) * 25) / 50) * 50)))


QUANTUM_SQUIRREL_BAIT_RATE = 0.065
QUANTUM_SQUIRREL_BAIT_MIN = 100
QUANTUM_SQUIRREL_BAIT_MAX = 2_500


def _quantum_squirrel_bait_cost(user: dict) -> int:
    """诱饵成本贴近旧直接观测的期望损失，避免新路线无条件胜过旧路线。"""
    fish = max(0, int(user.get("fish_count", 0)))
    return max(
        QUANTUM_SQUIRREL_BAIT_MIN,
        min(
            QUANTUM_SQUIRREL_BAIT_MAX,
            int(math.ceil((fish * QUANTUM_SQUIRREL_BAIT_RATE) / 10) * 10),
        ),
    )


def _quantum_squirrel_loot_profile(monster: dict, route: str) -> dict:
    """直接观测保留完整掉落；诱饵路线不进入最高阶装备箱掉落池。"""
    if route != "bait":
        return monster
    loot_monster = dict(monster)
    loot_monster["loot_table"] = [
        entry for entry in monster.get("loot_table", [])
        if str(entry[0]) != "随机的T1装备箱"
    ]
    return loot_monster


async def _resolve_quantum_squirrel_choice(
    event: GroupMessageEvent, matcher: Matcher, user: dict, route: str,
    state: T_State,
) -> None:
    """直接观测保留旧概率和完整掉落；诱饵只提高普通材料路线。"""
    user_id = str(event.user_id)
    monster = MONSTERS["quantum_squirrel"]
    win_chances = {"direct": 0.50, "guarded": 0.35, "bait": 0.65}
    if route not in win_chances:
        raise ValueError("unknown quantum squirrel route")

    bait_cost = 0
    if route == "bait":
        bait_cost = _quantum_squirrel_bait_cost(user)
        current_fish = max(0, int(user.get("fish_count", 0)))
        if current_fish < bait_cost:
            await matcher.reject(
                "年年把诱饵袋举起来晃了晃，里面只响了一声。\n\n"
                f"⚠️ 需要：{bait_cost} 条小鱼干｜现有：{current_fish}\n\n"
                "她立刻把袋口抱紧：“不够就不喂！回复【1】直接看，或者【2】先护住钱包喵。”"
            )
            return
        commit_progression_operation(
            user_id, fish_delta=-bait_cost, reason="rift_quantum_squirrel_bait",
        )
        consume_item("小鱼干", bait_cost)
        user["fish_count"] = current_fish - bait_cost

    if random.random() < win_chances[route]:
        # 直接观测完整保留旧 loot_table。诱饵提高普通材料成功率，但不会
        # 同时取得最高阶箱；否则两名活跃玩家都只需多付极少期望成本，
        # 原始直取路线会退化成经济陷阱。
        base_inventory = list(user.get("inventory", []))
        loot_monster = _quantum_squirrel_loot_profile(monster, route)
        inventory, loots = _generate_standard_loot(
            loot_monster, list(base_inventory), record_stats=False,
        )
        grants = Counter(inventory) - Counter(base_inventory)
        if grants:
            commit_progression_operation(
                user_id, grant_items=dict(grants),
                reason=f"rift_quantum_squirrel_win_{route}",
            )
            for item_name, quantity in grants.items():
                produce_item(item_name, quantity)
        bestiary_result = record_rift_bestiary_victory(
            user_id,
            monster_ids=["quantum_squirrel"],
            rewards=RIFT_BESTIARY_REWARDS,
            milestone_rewards=RIFT_BESTIARY_MILESTONE_REWARDS,
            milestone_titles=RIFT_BESTIARY_MILESTONE_TITLES,
            event_key=(
                f"{state.get('stamina_settlement_key') or f'message:{event.message_id}'}"
                f":quantum_squirrel:{route}"
            ),
        )
        bestiary_notice = "\n\n".join(filter(None, [
            format_bestiary_first_reward_notice(
                bestiary_result.get("bestiary_first_rewards", [])
            ),
            format_bestiary_milestone_notice(
                bestiary_result.get("bestiary_claimed_milestones", [])
            ),
        ]))
        if bestiary_result.get("bestiary_bonus_fish"):
            produce_item("小鱼干", bestiary_result["bestiary_bonus_fish"])
        if bestiary_result.get("bestiary_bonus_fragments"):
            produce_item(
                "裂隙碎片", bestiary_result["bestiary_bonus_fragments"]
            )
        if bestiary_notice:
            await matcher.send(bestiary_notice)
        route_text = (
            f"\n\n🐟 诱饵 -{bait_cost}"
            if bait_cost else ""
        )
        await matcher.finish(
            monster["flavor_text"]["win"]
            + route_text
            + "\n\n📊【量子泡沫里掉出来的东西】\n"
            + "\n".join(loots)
        )
        return

    # 直接观测严格保留旧失败文本与10%～15%真实鱼干损失。
    if route == "direct":
        current_fish = max(0, int(user.get("fish_count", 0)))
        fish_loss = int(current_fish * random.uniform(0.10, 0.15))
        if fish_loss > 0:
            commit_progression_operation(
                user_id, fish_delta=-fish_loss,
                reason="rift_quantum_squirrel_loss",
            )
            consume_item("小鱼干", fish_loss)
        await matcher.finish(
            monster["flavor_text"]["lose"]
            + f"\n\n🐟 被量子松鼠顺走：{fish_loss} 条小鱼干"
        )
        return

    if route == "guarded":
        await matcher.finish(
            "量子泡沫突然一瘪，松鼠连同宝物一起消失了。"
            "年年马上摸了摸你的钱包，又把自己的鱼干袋也数了一遍。\n\n"
            "📊 小鱼干损失：0\n\n"
            "“哼，什么都没掉下来……但它也一条都没偷到喵！”"
        )
        return

    await matcher.finish(
        "量子松鼠叼走诱饵，身影却坍缩进空泡里，宝物没有跟着落下。"
        "年年盯着空盘子呆了两秒，心疼得耳朵都垂了下来。\n\n"
        f"🐟 诱饵 -{bait_cost}\n\n"
        "她把空盘子塞回你怀里：“钱包还在，可诱饵一条也没剩……不许笑，本小姐正在心疼喵！”"
    )


@log_item_stats
async def _handle_special_encounter(bot: Bot, event: GroupMessageEvent, user: dict, monster_id: str, state: T_State, matcher: Matcher):
    """
    增处理所有非标准战斗的特殊遭遇事件。
    这是一个调度中心，会根据怪物ID调用不同的处理逻辑。
    """
    user_id = str(event.user_id)
    monster = MONSTERS[monster_id]
    monster_name = monster['name']
    monster_flavor_text = monster['flavor_text']['encounter']

    # 路由到不同的特殊机制处理逻辑

    # 机制1: 量子松鼠保留原始纯随机路线，并允许玩家选择观测方式。
    if monster.get("type") == "pure_random":
        await bot.send(event, message=monster_flavor_text)
        await asyncio.sleep(2)

        if monster_id == "quantum_squirrel":
            bait_cost = _quantum_squirrel_bait_cost(user)
            state["step"] = "awaiting_quantum_squirrel_choice"
            state["quantum_bait_cost"] = bait_cost
            await bot.send(
                event,
                "🐿️【怎么观测它】\n"
                "1 直接观测｜一半掉宝物，一半顺走现有鱼干的10%～15%\n"
                "2 护住钱包｜宝物坍缩机会降为35%，失败不会丢鱼干\n"
                f"3 放下诱饵｜先付{bait_cost}条小鱼干，普通材料机会升为65%；最稀有的一类掉落不会出现\n\n"
                "年年一手按着钱包，一手护着鱼干袋，尾巴急得左右乱摆："
                "“原来的直接看还在。要不要冒险，你自己选喵！”",
            )
        return

    # 机制2: 特殊选择事件 (例如：泪痕斑斑的泰迪熊)
    elif monster.get("type") == "special_choice":
        if monster_id == "tear_stained_teddy":
            # 为泰迪熊事件设置一个专属的状态，以便receive处理器识别。
            state["step"] = "awaiting_teddy_choice"
            state["monster_id"] = monster_id

            # 构建提供给玩家的选项，并使用matcher.reject()发送，等待玩家回复。
            prompt = (
                f"{monster_flavor_text}\n"
                "年年扯了扯你的衣角，声音软软的：“它看起来快碎掉了……我们要怎么办喵？”\n\n"
                "🐾 怎么做？\n"
                "1. 攻击它 (哼，说不定是坏家伙伪装的！)\n"
                "2. 安慰修复 (温柔地抱抱它吧…)"
            )
            await bot.send(event, prompt)
        return

    # 机制3: 玩家数据检测事件 (例如：审计官)
    elif monster.get("type") == "stat_check":
        await bot.send(event, message=monster_flavor_text)
        await asyncio.sleep(2)

        if monster_id == "the_auditor":
            state["step"] = "awaiting_auditor_choice"
            state["monster_id"] = monster_id
            evidence = _auditor_evidence(user)
            route_lines = [
                f"2 {route_name}｜{description}"
                for label, passed in evidence.items() if passed
                for route_name, description in (AUDITOR_CREDENTIAL_ROUTES[label],)
            ]
            if not route_lines:
                route_lines = ["2 经营凭证｜现在没有能放上桌面的凭证"]
            await bot.send(
                event,
                message=(
                    "审计官把几份复核书推到桌边，只留下你们真正拿得出的那几份。\n"
                    "年年抱紧小本本，冲它露出一点小虎牙：“选一份，当场算清楚喵！”\n\n"
                    "📜【这次怎么复核】\n"
                    "1 情感账本｜交出今天真实相处留下的记录\n"
                    + "\n".join(route_lines)
                    + "\n3 战斗复核｜不交凭证，直接进入战斗\n\n"
                    "“回复整行开头就行，比如【2 家园】。本小姐不替它开第二次会喵！”"
                ),
            )
        return

async def _setup_combat(bot: Bot, event: GroupMessageEvent, user: dict, floor: int, state: T_State, matcher: Matcher, force_boss: bool = False, flavor_text: str = "", selected_monster_id: str | None = None, omen_encounter: dict | None = None):
    """
    增设置战斗场景，并向玩家询问战术。
    """
    floor_data = RIFT_FLOORS[floor]
    
    boss_id = floor_data.get("boss")
    if force_boss and boss_id:
        monster_id = boss_id
    elif selected_monster_id:
        monster_id = selected_monster_id
    else:
        monster_id = random.choice(floor_data['monsters'])
        
    monster = MONSTERS[monster_id]
    equipment_mechanic_text = _choose_disabled_equipment(
        user, monster_id, state
    )
    combat_user = _combat_effective_user(user, state)
    bond_power = calculate_bond_power(combat_user)

    is_fixed_boss = bool(force_boss and boss_id == monster_id)
    combat_difficulty = _calibrated_encounter_difficulty(
        floor,
        monster_id,
        int(monster['difficulty']),
        is_boss=is_fixed_boss,
    )
    omen_active = isinstance(omen_encounter, dict)
    state["omen_active"] = omen_active
    state["omen_encounter"] = dict(omen_encounter or {})
    state["omen_standard_loot_multiplier"] = 1
    state["omen_ember_reward"] = 0
    if omen_active:
        flavor_text = OMEN_OPENING_TEXT
        state["omen_standard_loot_multiplier"] = max(
            2,
            int(OMEN_REWARD_MULTIPLIER)
            * max(1, int(omen_encounter.get("loot_pool_multiplier", 1))),
        )
        state["omen_ember_reward"] = max(
            0, int(omen_encounter.get("ember_reward", 0))
        )

    # 【二重身动态难度机制】
    if monster.get("type") == "dynamic_difficulty" and monster_id == "doppelganger":
        monster_difficulty_override = int(bond_power * 1.1)
        # 修改局部变量 combat_difficulty，而不是直接覆写 monster 字典
        combat_difficulty = max(combat_difficulty, monster_difficulty_override)
        flavor_text += "\n\n“那个‘我’...感觉和我们一样强，不...甚至更强！”年年发出了警告。"

# 【有意识的错误动态Bug难度机制】
    if monster.get("type") == "dynamic_difficulty" and monster_id == "sentient_mistake":
        # 仍然保留“每次战力都不稳定”的原机制，但围绕当前固定楼层带浮动；
        # 不再在第 23 层抽出 150 点这种失去战斗意义的结果。
        spread = {10: 0.18, 18: 0.25, 23: 0.30}.get(floor, 0.18)
        dynamic_center = max(1, int(combat_difficulty))
        combat_difficulty = random.randint(
            max(1, int(round(dynamic_center * (1.0 - spread)))),
            max(1, int(round(dynamic_center * (1.0 + spread)))),
        )
            
        flavor_text += "\n\n年年的蓝眸刚要对焦，那团影子就忽大忽小，吓得她“唰”地炸开尾巴：“它、它连自己的气息都管不好！这种耍赖的家伙最讨厌啦。笨蛋，抓紧本小姐，不许被它带乱脚步！”"

    # 逢魔强化先落在怪物真实战力上；集团协作、异种联合或争斗伤势
    # 都由逐怪生态配置给出。后面的旧暴走仍会独立掷骰并继续乘算。
    omen_base_difficulty = combat_difficulty
    if omen_active:
        combat_difficulty = max(
            1,
            int(round(
                combat_difficulty
                * OMEN_DIFFICULTY_MULTIPLIER
                * float(omen_encounter.get("difficulty_multiplier", 1.0))
            )),
        )
        flavor_text = (
            f"{OMEN_OPENING_TEXT}\n\n"
            f"{_omen_encounter_text(omen_encounter, omen_base_difficulty, combat_difficulty, False)}"
        )

    if combat_user.get('nian_equipment', {}).get('charm') == "禁忌的创世之核":
        # 35%的几率触发
        if random.random() < 0.35:
            # 此时 combat_difficulty 已经初始化，不会再报 UnboundLocalError
            original_difficulty = combat_difficulty
            combat_difficulty = int(original_difficulty * 0.7)
            # 增加独特的剧情文本，增强代入感
            flavor_text += "\n\n【禁忌的创世之核】散发出改写现实的波动，你感到前方的敌人在世界的法则下发生了‘错误’...它的存在被削弱了？"
            # 打印日志时使用局部变量，显示正确的修改前后数值
            print(f"[禁忌的创世之核] Buff触发！怪物 {monster['name']} 难度从 {original_difficulty} 降低至 {combat_difficulty}")


    # 【怪物战力激增机制】
    POWER_SURGE_CHANCE = 0.15  # 设置15%的概率触发战力激增事件。
    POWER_SURGE_DIFFICULTY_MULTIPLIER = 1.3 # 触发后，敌人难度提升30%。
    POWER_SURGE_REWARD_MULTIPLIER = 1.5 # 作为补偿，胜利后的基础碎片奖励提升50%。
    
    surge_flavor_text = "" # 初始化激增事件的描述文本为空。
    reward_multiplier = 1.0 # 默认的奖励倍率为1。
    state["power_surge_triggered"] = False

    # 进行随机判定，看是否触发事件。
    if not state.get("boss_rematch") and random.random() < POWER_SURGE_CHANCE:
        state["power_surge_triggered"] = True
        # 基于当前累积的 combat_difficulty 乘算，兼容前面的创世之核降防/二重身增伤效果
        combat_difficulty = int(combat_difficulty * POWER_SURGE_DIFFICULTY_MULTIPLIER)
        reward_multiplier = POWER_SURGE_REWARD_MULTIPLIER
        surge_flavor_text = (
            "\n\n裂隙深处猛地卷来一阵黑风，尽数钻进敌人的身体。\n"
            "年年被吹得耳朵向后贴平，却还死死拽住你的衣角："
            "“它突然吃得好撑……肯定比刚才更难咬！"
            "可它身后的宝物味也变浓了，本小姐才、才不会放它跑掉！”"
        )
    if omen_active:
        reward_multiplier *= OMEN_REWARD_MULTIPLIER

    lens_result = record_rift_monster_encounter(
        str(event.user_id),
        monster_id=monster_id,
        floor=floor,
        consume_lens_charge=True,
    )
    lens_percent = int(lens_result.get("reduction_percent", 0))
    lens_flavor_text = ""
    if lens_percent:
        combat_difficulty = max(
            1, int(round(combat_difficulty * (1.0 - lens_percent / 100.0)))
        )
        lens_flavor_text = (
            "\n\n透视镜里的幽蓝猫瞳忽然睁开，一口咬住怪物脚下的影子。"
            "它鼓起的气势顿时漏了下去。\n"
            "年年抱着镜框叉起腰，尾巴得意得晃个不停："
            "“看见没有？辛德敲的火、本小姐守的镜！"
            f"先把它 {lens_percent}% 的威风咬掉，再轮到你出手啦！”"
        )
    # 1. 在State中保存战斗信息，以便后续处理
    state["step"] = "awaiting_combat_choice"
    state["combat_settled"] = False
    state["combat_resolution_started"] = False
    state.pop("combat_resolved_by_timeout", None)
    state["analyzer_consumed"] = False
    state["analyzer_was_used"] = False
    state.pop("analyzer_settlement_snapshot", None)
    state.pop("pending_analyzer_break_message", None)
    state["monster_id"] = monster_id
    state["floor"] = floor
    state["combat_difficulty"] = combat_difficulty
    state["reward_multiplier"] = reward_multiplier
    state["strategy_success_bonus"] = 0.0
    state["strategy_penalty_multiplier"] = 1.0
    state["is_boss_encounter"] = is_fixed_boss
    state["turn_hellfire_applied"] = False
    state["turn_hellfire_bonus"] = 0
    state["quick_resolution"] = False
    state["combat_telemetry"] = {
        "actions": [], "correct_actions": 0,
        "observation_attempts": 0, "observation_failures": 0,
        "turn_skips": 0, "rounds": 0,
    }
    state.pop("turn_combat", None)
    state.pop("turn_inventory_snapshot", None)
    state.pop("directed_part_rewards", None)
    state.pop("turn_insight_multiplier", None)
    state.pop("turn_mechanic_complete", None)
    state.pop("memory_blocked_tactic", None)
    state.pop("intent_blocked_tactic", None)
    state.pop("tactical_state", None)
    state.pop("insight_from_observation", None)
    state.pop("mechanic_insight_triggered", None)
    state.pop("photo_evidence_pending", None)
    state.pop("battle_meal_effect_text", None)
    state.pop("target_counter_text", None)
    state.pop("settlement_base_inventory", None)
    state.pop("settlement_base_item_durability", None)
    state["monster_evidence"] = max(
        0, int(dict(user.get("rift_monster_evidence") or {}).get(monster_id, 0) or 0)
    )
    state.pop("greenhouse_companion", None)
    greenhouse_trip_text = ""
    try:
        companion_result = record_rift_companion_trip(
            str(event.user_id),
            settlement_key=state["stamina_settlement_key"],
            today=date.today().isoformat(),
        )
        if companion_result.get("used"):
            state["greenhouse_companion"] = dict(
                companion_result.get("companion") or {}
            )
            greenhouse_trip_text = str(companion_result.get("text", ""))
    except Exception as error:
        print(f"[梦境温室联动] 裂隙同行记录失败: {error}")
    loadout_text = _prepare_battle_loadout(user, state)

    memory_mechanic_text = ""
    if monster_id == "memory_devourer":
        remembered_tactic = user.get("last_rift_tactic")
        if remembered_tactic in {"强袭猛攻", "稳固协防", "观察弱点"}:
            state["memory_blocked_tactic"] = remembered_tactic
            memory_mechanic_text = (
                f"🧠【记忆噬咬】它记住了上次的【{remembered_tactic}】！\n"
                "“笨蛋，这招会被它逮住，快换一只爪喵！”"
            )
        else:
            memory_mechanic_text = (
                "🧠【空白记忆】它还没偷到我们的出爪习惯。\n"
                "“第一招要打漂亮点喵！”"
            )

    battle_mechanic_text = "\n\n".join(
        text for text in (
            equipment_mechanic_text, memory_mechanic_text,
            greenhouse_trip_text, loadout_text,
        ) if text
    )

    # 有独特机制的怪物先进行一轮“读招/取舍”，再进入通用战术。
    # 这些选择会真实改变难度、奖励与失败代价，而不是只换一段名字。
    # 审计官已经在遭遇入口完成情感账本、经营凭证和直接战斗三选一；
    # 进入战斗后不能再弹一次旧版策略问卷，形成重复的第二层选择。
    strategy_mechanic = (
        None if monster_id == "the_auditor" else monster.get("strategy_mechanic")
    )
    if strategy_mechanic:
        state["step"] = "awaiting_strategy_mechanic"
        pattern_text = ""
        patterns = strategy_mechanic.get("patterns") or []
        if patterns:
            pattern = random.choice(patterns)
            state["strategy_correct_choice"] = int(pattern["answer"])
            pattern_text = f"\n\n【本次征兆】{pattern['text']}"

        option_lines = [
            f"{index}. 【{choice['name']}】：{choice['description']}"
            for index, choice in enumerate(strategy_mechanic["choices"], start=1)
        ]
        monster_encounter_text = "" if omen_active else monster['flavor_text']['encounter']
        if "战术分析仪" in user.get("inventory", []):
            state["analyzer_was_used"] = True
            displayed_power = _displayed_bond_power(user, state)
            status, _ = _rift_power_assessment(
                displayed_power, combat_difficulty
            )
            battle_header = (
                "🔍 年年敲了敲镜片：\n"
                f"📊 我方 {displayed_power}｜对方 {combat_difficulty}｜{status}"
            )
        else:
            battle_header = _rift_threat_text(bond_power, combat_difficulty)
        encounter_card = "\n\n".join(
            text for text in (
                f"{flavor_text}{surge_flavor_text}{lens_flavor_text}".strip(),
                monster_encounter_text,
                battle_mechanic_text,
                battle_header,
            ) if text
        )
        choice_card = (
            f"🐾【本小姐揪到的小破绽·{strategy_mechanic['title']}】\n"
            f"{strategy_mechanic['intro']}{pattern_text}\n\n"
            + "\n".join(option_lines)
            + "\n\n年年尾巴尖一下一下敲着你的手背："
            "“两分钟。选好就出爪，发呆的话本小姐只能先把你往后拽——挨疼可不会凭空消失喵！”"
        )
        _restart_combat_timer(bot, event, state)
        if encounter_card:
            await bot.send(event, encounter_card)
        await bot.send(event, choice_card)
        return

    # 其余战斗先处理一轮真实战场状态。普通怪只有敌人意图；十只特色怪
    # 使用各自的箱盖、折痕、时序、悲潮、重甲等状态，不共用换皮倍率。
    state["step"] = "awaiting_tactical_round"
    _initialize_tactical_round(monster_id, state)
    _initialize_turn_combat(user, monster, state)
    tutorial_lesson = int(state.get("tutorial_lesson", 0) or 0)
    tutorial_data = RIFT_TUTORIAL_ENCOUNTERS.get(tutorial_lesson)
    if tutorial_data and tutorial_data[0] == monster_id:
        state["turn_combat"]["enemy_intent"] = tutorial_data[1]
    if "战术分析仪" in user.get("inventory", []):
        state["analyzer_was_used"] = True

    monster_encounter_text = "" if omen_active else monster['flavor_text']['encounter']
    opening_text = f"{flavor_text}{surge_flavor_text}{lens_flavor_text}".strip()
    encounter_card = "\n\n".join(
        text for text in (
            opening_text,
            monster_encounter_text,
            battle_mechanic_text,
        ) if text
    )
    _restart_combat_timer(bot, event, state)
    if encounter_card:
        await bot.send(event, encounter_card)
    await bot.send(event, _tactical_round_prompt(user, monster, state))
    return

    # 战术分析仪只在有效战术被确认后消耗耐久；此处仅登记本轮已展示。
    if "战术分析仪" in user.get('inventory', []):
        state['analyzer_was_used'] = True

    # 2. 使用手机端短段落展示遭遇、独特机制和战术选项。
    monster_encounter_text = "" if omen_active else monster['flavor_text']['encounter']
    opening_text = f"{flavor_text}{surge_flavor_text}{lens_flavor_text}".strip()
    prompt = "\n\n".join(
        text for text in (
            opening_text,
            monster_encounter_text,
            battle_mechanic_text,
            _combat_choice_prompt(user, monster, state),
        ) if text
    )


    # 3. 使用 reject 发送提示并等待用户回复
    _restart_combat_timer(bot, event, state)
    
    await bot.send(event, prompt)

async def _perform_exploration(floor_to_explore: int, bot: Bot, event: GroupMessageEvent, user: dict, state: T_State, matcher: Matcher):
    """
    增执行裂隙探索的核心逻辑，作为公共函数被调用。
    """
    max_floor = user.get('rift_floor', 0)

    # 逻辑检查
    if floor_to_explore <= 0:
        await matcher.reject("“没有第0层或更低的地方啦！请输入一个正整数。”")
        return
    if floor_to_explore > max_floor + 1:
        await matcher.finish(f"“呜哇！那层太危险了！”年年拉住了你，“我们还没准备好去第 {floor_to_explore} 层，还是从第 {max_floor + 1} 层开始挑战吧！”")
        return
    if floor_to_explore not in RIFT_FLOORS:
        await matcher.finish("年年歪了歪头：“嗯？裂隙的构造好像还没延伸到那一层哦。”")
        return

    # 在扣除体力前完成事件规划。这样配置错误或空怪物池不会让玩家先付费后报错。
    floor_data = RIFT_FLOORS[floor_to_explore]
    user_id = str(event.user_id)
    today_str = date.today().isoformat()
    event_kind, planned_monster_id = plan_exploration_event(
        floor_to_explore,
        max_floor,
        floor_data,
        roll=random.random(),
        choose=random.choice,
        random_event_allowed=(
            user.get("last_rift_random_event_date") != today_str
        ),
    )
    tutorial_version = max(0, int(user.get("rift_tutorial_version", 0)))
    tutorial_data = RIFT_TUTORIAL_ENCOUNTERS.get(floor_to_explore)
    if tutorial_data and tutorial_version < floor_to_explore:
        event_kind = "monster"
        planned_monster_id = tutorial_data[0]
        state["tutorial_lesson"] = floor_to_explore
    else:
        state.pop("tutorial_lesson", None)

    # 扣除体力并开始探索
    state["stamina_settlement_key"] = (
        f"rift_exploration:{user_id}:{time.time_ns()}"
    )
    try:
        entry = begin_rift_exploration(
            user_id,
            settlement_key=state["stamina_settlement_key"],
            stamina_cost=STAMINA_COST,
            maximum_rift_injury=MAX_RIFT_INJURY,
            random_event_date=(
                today_str if event_kind == "random_event" else None
            ),
        )
    except ValueError as error:
        if "insufficient exploration stamina" in str(error):
            await matcher.finish("“呜……已经走不动啦。”年年抱住你的手臂，“今天先休息，明天我们再一起进去。”")
        if "rift injury limit reached" in str(error):
            await matcher.finish(
                "年年挡住入口，把你的手按回身边。\n\n"
                "⚠️ 伤势已经达到 100，05:00 后才会清零。\n\n"
                "“今天不许再打。本小姐说不许，就是不许喵。”"
            )
        await matcher.finish(
            "年年刚把前爪探进裂缝，那条路就像怕痒似的缩走了。"
            "她回头拍了拍你的口袋："
            "“没让它偷走第二份体力哦。重新看准楼层，再牵本小姐进去！”"
        )
        return

    user['current_stamina'] = entry["current_stamina"]
    user['rift_injury'] = entry["rift_injury"]
    if (
        event_kind == "random_event"
        and not entry.get("random_event_claimed", False)
    ):
        event_kind, planned_monster_id = plan_exploration_event(
            floor_to_explore,
            max_floor,
            floor_data,
            roll=1.0,
            choose=random.choice,
            random_event_allowed=False,
        )
    elif event_kind == "random_event":
        user["last_rift_random_event_date"] = today_str

    await bot.send(event, message=f"消耗 {STAMINA_COST} 体力，你们进入了裂隙第 {floor_to_explore} 层 - 【{floor_data['name']}】...\n{floor_data['description']}")
    
   # 检查并消耗寻宝Buff
    loot_buff_active, buff_message = await _check_and_consume_rift_loot_buff(user_id)
    if loot_buff_active:
        state["loot_buff_active"] = True # 将Buff激活状态存入state
        await asyncio.sleep(1)
        await bot.send(event, message=buff_message) # 发送Buff通知
    else:
        state["loot_buff_active"] = False

    await asyncio.sleep(2)

    # Boss战判定：所有在数据中声明的 Boss 都是对应楼层的首通门槛
    if event_kind == "boss":
        boss_encounter_text = "“等等...前面的气息...好强大！”年年全身的毛都竖起来了，紧张地躲到你的身后，只探出一个小脑袋，“有、有大家伙要来了！你可要保护好我呀！”"   
        # 调用新的战斗准备函数
        await _setup_combat(bot, event, user, floor_to_explore, state, matcher, force_boss=True, flavor_text=boss_encounter_text)
        return

    # 探索事件判定
    if event_kind == "monster": # 70% 遭遇怪物
        monster_id = planned_monster_id
        monster_data = MONSTERS[monster_id]
        monster_type = monster_data.get("type", "combat") 

        state["floor"] = floor_to_explore 

        if monster_type in ["combat", "dynamic_difficulty"]:
                omen_encounter = None
                omen_source = ""
                if not state.get("tutorial_lesson"):
                    if natural_omen_trigger(datetime.now(), random.random()):
                        omen_source = "dusk"
                    else:
                        try:
                            mirror_result = consume_omen_mirror_charge(
                                user_id, now=time.time()
                            )
                        except Exception as error:
                            mirror_result = {"consumed": False}
                            print(
                                "[逢魔之刻] 读取辛德镜面干预失败，"
                                f"不影响普通裂隙: {type(error).__name__}: {error}"
                            )
                        if mirror_result.get("consumed"):
                            omen_source = str(
                                mirror_result.get("source", "artisan")
                            )
                if omen_source:
                    omen_encounter = build_omen_encounter(
                        planned_monster_id,
                        MONSTERS,
                        known_monsters=user.get(
                            "rift_encountered_monsters", []
                        ),
                        active_inscription=str(
                            user.get("omen_active_inscription", "")
                        ),
                        rng=random,
                    )
                    omen_encounter["trigger_source"] = omen_source
                    planned_monster_id = omen_encounter["monster_id"]
                await _setup_combat(
                    bot, event, user, floor_to_explore, state, matcher,
                    selected_monster_id=planned_monster_id,
                    omen_encounter=omen_encounter,
                )
        else:
                record_rift_monster_encounter(
                    user_id,
                    monster_id=monster_id,
                    floor=floor_to_explore,
                    consume_lens_charge=False,
                )
                await _handle_special_encounter(bot, event, user, monster_id, state, matcher)

        return # 等待用户输入

    elif event_kind == "loot":
        await find_loot(bot, event, user, floor_to_explore, state) 
        await matcher.finish()
    else: # 15% 遭遇特殊随机事件
        # 每层使用完全隔离的事件池；触发日立即落库，因此本玩家当天后续
        # 探索会回落为本层怪物/物资，不会再连续弹出叙事选择。
        event_pool = RIFT_RANDOM_EVENT_POOLS.get(floor_to_explore, ())
        if not event_pool:
            await find_loot(bot, event, user, floor_to_explore, state)
            await matcher.finish()
            return
        event_key = random.choice(event_pool)
        event_data = RANDOM_EVENTS[event_key]
        # 构建带编号的选项，更方便玩家选择。移除死板的括号，增加留白。
        choices_list = list(event_data["choices"].keys())
        options_text_lines = [f"{i+1}. {choice}" for i, choice in enumerate(choices_list)]
        options_text = "\n".join(options_text_lines)

        # 设置状态，用于 receive 阶段的识别
        state["step"] = "awaiting_random_event_choice"
        state["current_event"] = event_key      # 将事件key存入state
        state["event_choices"] = choices_list   # 将选项列表也存入state，方便后续处理

        # 生成适合群聊阅读的战斗文本。
        prompt = (
            f"{event_data['text']}\n\n"
            f"“喵呜？” 年年仰起头，尾巴尖轻轻扫过你的手腕，等待你的决定。\n"
            f"{options_text}"
        )

        await bot.send(event, prompt) # 改回 send
        return
        # 使用 reject 后，函数执行会在此暂停，不需要手动 return
# ---
# 2. 指令匹配器与处理器
# ---
collector_recovery_matcher = on_command(
    "追回藏品", aliases={"追踪收藏家"}, priority=5, block=True
)


@collector_recovery_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    now = time.time()
    user = get_or_create_user(user_id)
    records = active_collector_records(
        user.get("collector_stolen_items", []),
        now=now,
    )
    requested = args.extract_plain_text().strip()
    if not records:
        await matcher.finish(
            "年年贴着裂隙边缘嗅了好一会儿，最后失落地垂下耳朵："
            "“已经没有还能追上的收藏室气味了……下次要在它关门以前来找我。"
            "无论它拿走什么，本小姐都会陪你抢回来喵。”"
        )
        return
    if not requested:
        lines = []
        for index, record in enumerate(records, 1):
            remaining = max(0, int(float(record["expires_at"]) - now))
            cost = record["cost"]
            item_costs = "、".join(
                f"{name}×{quantity}"
                for name, quantity in dict(cost.get("items") or {}).items()
            )
            lines.append(
                f"{index}.【{record['item_name']}】｜余 {remaining // 60}分{remaining % 60}秒"
                f"\n   追踪代价：{item_costs}、裂隙碎片×{cost['rift_fragments']}"
            )
        await matcher.finish(
            "🕯️【尚未闭合的收藏室】\n"
            + "\n".join(lines)
            + "\n\n使用：/追回藏品 [序号]\n"
            "年年把爪尖压在发光的脚印上：“代价不是赎金，是撬开它藏品室的耗材。"
            "我们拿回的是原来那一件，不是复制出来的新东西喵。”"
        )
        return
    try:
        index = int(requested) - 1
        if not 0 <= index < len(records):
            raise ValueError
    except ValueError:
        await matcher.finish("“序号要选清楚啦！”年年急得尾巴直拍地面，“用 /追回藏品 查看还来得及追上的痕迹喵。”")
        return
    selected = records[index]
    try:
        result = recover_collector_item(
            user_id,
            str(selected["theft_id"]),
            now=now,
        )
    except ValueError:
        await matcher.finish(
            "收藏室的门没有被推开：可能是追踪材料不足，也可能是那道裂缝刚刚闭合了。"
            "年年死死盯着逐渐变暗的脚印：“用 /追回藏品 再确认一次。"
            "只要还来得及，本小姐就不会让它白拿走我们的东西喵。”"
        )
        return
    for item_name, quantity in result["item_costs"].items():
        if quantity:
            consume_item(item_name, quantity)
    if result["rift_fragments_cost"]:
        consume_item("裂隙碎片", result["rift_fragments_cost"])
    produce_item(result["item_name"], 1)
    await matcher.finish(
        "收藏室的门被裂隙碎片硬生生楔开。无数赝品在黑暗里尖叫，"
        f"只有【{result['item_name']}】记得你伸手时的温度。\n"
        "年年扑上去把它抱回怀里，明明眼眶都急红了，还要凶巴巴地朝门后挥爪："
        "“收藏品才不是被关在柜子里的东西！被谁珍惜、陪谁走过路，"
        "那才是它真正的名字。还给我们啦，大坏蛋喵！”"
    )


BOSS_FLOOR_MAP = {
    int(floor): str(floor_data["boss"])
    for floor, floor_data in RIFT_FLOORS.items()
    if floor_data.get("boss")
}


def _boss_rematch_cost(floor: int) -> dict:
    """重复复战是定向部位材料入口，代价随锻造阶段上升并设每日上限。"""
    if floor <= 10:
        return {"rift_fragments": 250, "items": {"虚空残渣": 12, "破损的零件": 6}}
    if floor <= 20:
        return {"rift_fragments": 500, "items": {"虚空残渣": 20, "混沌之核": 6}}
    if floor <= 30:
        return {"rift_fragments": 900, "items": {"虚空残渣": 30, "机械齿轮": 10, "混沌之核": 10}}
    if floor <= 40:
        return {"rift_fragments": 1500, "items": {"虚空残渣": 45, "破损的零件": 15, "混沌之核": 15}}
    return {"rift_fragments": 2400, "items": {"虚空残渣": 60, "机械齿轮": 20, "混沌之核": 20, "法则碎片": 1}}


async def _start_boss_rematch(
    floor_text: str, bot: Bot, event: GroupMessageEvent, user: dict,
    state: T_State, matcher: Matcher,
) -> None:
    user_id = str(event.user_id)
    cleared_floor = max(0, int(user.get("rift_floor", 0)))
    eligible_floors = [
        floor for floor in sorted(BOSS_FLOOR_MAP) if floor <= cleared_floor
    ]
    free_used = {
        int(value) for value in user.get("rift_boss_legacy_rematches_used", [])
        if str(value).isdigit()
    }
    paid_dates = dict(user.get("rift_boss_paid_rematch_dates") or {})
    today_text = date.today().isoformat()
    artisan_active = bool(dict(bot_state.get("artisan_cinder") or {}).get("is_active"))

    if not str(floor_text).isdigit():
        if not eligible_floors:
            await matcher.finish(
                "🔥【裂隙旧路】\n年年贴着石门听了一会儿：“现在没有能重走的路喵。”"
            )
            return
        lines = ["🔥【裂隙旧路·首领复战】"]
        for floor in eligible_floors:
            monster_name = MONSTERS[BOSS_FLOOR_MAP[floor]]["name"]
            if floor not in free_used:
                status = "旧路仍亮着一次"
            elif paid_dates.get(str(floor)) == today_text:
                status = "今天的炉火已经用过"
            elif artisan_active:
                cost = _boss_rematch_cost(floor)
                status = f"辛德可重开｜碎片×{cost['rift_fragments']}"
            else:
                status = "等辛德的炉火回来"
            lines.append(f"{floor}.【{monster_name}】｜{status}")
        lines.extend([
            "",
            "使用：/首领复战 层数",
            "",
            "年年用爪尖沿着旧脚印一条条划过去：“第一次是以前留下的路，不收开门材料。"
            "再往后就得让辛德烧开裂缝，而且同一扇门一天只能烧一次，别把背包塞得太满喵。”"
        ])
        await matcher.finish("\n".join(lines))
        return

    floor = int(floor_text)
    if floor not in BOSS_FLOOR_MAP or floor > cleared_floor:
        await matcher.finish(
            "年年贴着石门听了一会儿：“现在没有这条旧路喵。”"
        )
        return

    is_free = floor not in free_used
    cost = {"rift_fragments": 0, "items": {}} if is_free else _boss_rematch_cost(floor)
    if not is_free:
        if not artisan_active:
            await matcher.finish(
                "旧路上的光已经熄了。年年蹲在门缝前嗅了嗅，鼻尖沾上一点炉灰："
                "“要把同一条路再烧开，只能等辛德带着炉火回来。本小姐的尾巴可不是火把喵！”"
            )
            return
        if paid_dates.get(str(floor)) == today_text:
            await matcher.finish(
                "石门上的炉痕还烫着。年年飞快缩回爪子，转身挡在你面前："
                "“同一条旧路今天已经烧开过一次啦！再烧下去，先裂开的会是我们的材料袋。明天再来喵。”"
            )
            return

    state["stamina_settlement_key"] = f"rift_boss_rematch:{user_id}:{floor}:{time.time_ns()}"
    try:
        entry = begin_rift_exploration(
            user_id,
            settlement_key=state["stamina_settlement_key"],
            stamina_cost=STAMINA_COST,
            maximum_rift_injury=MAX_RIFT_INJURY,
        )
    except ValueError as error:
        if "rift injury limit reached" in str(error):
            await matcher.finish(
                "年年把刚亮起的旧门按灭，抱住你的胳膊。\n\n"
                "⚠️ 伤势已经达到 100，05:00 后才会清零。\n\n"
                "“今天不准复战。门跑不了，你也不许乱跑喵。”"
            )
        await matcher.finish(
            "年年刚把旧门推开一条缝，腿就软得坐在了地上。她红着脸抱住你的手臂："
            "“今天真的走不动啦……先回去吃点东西，门不会长腿跑掉的喵。”"
        )
        return

    if is_free:
        updated_free = sorted(free_used | {floor})
        updates = {"rift_boss_legacy_rematches_used": updated_free}
        expected = {"rift_boss_legacy_rematches_used": user.get("rift_boss_legacy_rematches_used", [])}
    else:
        updated_dates = dict(paid_dates)
        updated_dates[str(floor)] = today_text
        updates = {"rift_boss_paid_rematch_dates": updated_dates}
        expected = {"rift_boss_paid_rematch_dates": user.get("rift_boss_paid_rematch_dates", {})}
    try:
        commit_progression_operation(
            user_id,
            consume_items=cost["items"],
            rift_fragments_delta=-int(cost["rift_fragments"]),
            updates=updates,
            expected_attributes=expected,
            reason=f"rift_boss_rematch:{floor}",
        )
    except ValueError:
        refund_rift_exploration_stamina(
            user_id,
            settlement_key=state["stamina_settlement_key"],
            amount=STAMINA_COST,
        )
        cost_text = "、".join(f"{name}×{quantity}" for name, quantity in cost["items"].items())
        await matcher.finish(
            "年年刚要把材料推进炉口，忽然一把抱住袋子：“数量对不上，先不烧！”\n\n"
            f"📊 需要：裂隙碎片×{cost['rift_fragments']}"
            + (f"｜{cost_text}" if cost_text else "")
            + "\n\n“体力已经替你拿回来了。重新数好再来，不许把空袋子往炉里倒喵。”"
        )
        return

    user["current_stamina"] = int(entry["current_stamina"])
    user["rift_injury"] = int(entry["rift_injury"])
    for item_name, quantity in cost["items"].items():
        consume_item(item_name, quantity)
    if cost["rift_fragments"]:
        consume_item("裂隙碎片", int(cost["rift_fragments"]))
    # 开门材料已原子扣除；后续战斗快照必须从最新库存开始，
    # 否则胜利结算会把扣掉的材料当作“战前库存”重新写回。
    user = get_or_create_user(user_id)
    state["boss_rematch"] = True
    state["boss_rematch_floor"] = floor
    state["boss_rematch_paid"] = not is_free
    monster_name = MONSTERS[BOSS_FLOOR_MAP[floor]]["name"]
    payment_text = "以前留下的一次旧路没有收取开门材料" if is_free else "辛德的炉火已经收下开门材料"
    await bot.send(
        event,
        message=(
            f"🔥【首领复战·第 {floor} 层】\n"
            f"📊 体力 -{STAMINA_COST}｜{payment_text}\n\n"
            f"石门后重新传来【{monster_name}】的气息。年年把战利品袋单独系在腰后，回头用尾巴勾住你的手腕："
            "“普通战利品和裂隙碎片不会从旧路里再长一遍。想要锻造材料，就亲手处理掉它身上能选的目标，然后赢着回来喵！”"
        ),
    )
    await _setup_combat(
        bot, event, user, floor, state, matcher,
        force_boss=True,
        flavor_text="炉火沿着旧脚印一路烧进裂隙，曾经倒下的首领从灰烬里重新抬起头。",
    )


exploration_matcher = on_command(
    "裂隙探索", aliases={"探索裂隙", "首领复战"}, priority=5, block=True
) 
@exploration_matcher.handle()
async def handle_first_receive(bot: Bot, event: GroupMessageEvent, state: T_State, args: Message = CommandArg()):
    """
    指令入口，负责检查体力、显示状态、并询问玩家要去哪一层。
    """
    user_id = str(event.user_id)
    injury_today = _rift_operational_date()
    apply_rift_relaunch_v1(operational_date=injury_today)
    user = get_or_create_user(user_id)

    # 体力每日重置
    stamina_status = refresh_rift_stamina(
        user_id, today=date.today().isoformat(), daily_stamina=DAILY_STAMINA,
        daily_rift_health=DAILY_RIFT_HEALTH,
        injury_today=injury_today,
    )
    if stamina_status["reset"] or stamina_status.get("injury_reset"):
        await bot.send(
            event,
            message=(
                "年年把小鱼干塞进你手里，确认伤口已经不疼了。\n\n"
                "📊 体力已恢复｜伤势已清零\n\n"
                "“吃完再出门。本小姐可不想半路背你回来喵！”"
            ),
        )
        await asyncio.sleep(1)
    user = get_or_create_user(user_id)

    command_name = event.get_plaintext().lstrip("/").split(maxsplit=1)[0]
    if command_name == "首领复战":
        await _start_boss_rematch(
            args.extract_plain_text().strip(), bot, event, user, state,
            exploration_matcher,
        )
        return

    # 检查体力
    if user['current_stamina'] < STAMINA_COST:
        await exploration_matcher.finish("“呜...好累...，我们今天消耗了太多力量了，先休息一下，明天再来探索吧。”")
        return
    if int(user.get('rift_injury', 0)) >= MAX_RIFT_INJURY:
        await exploration_matcher.finish(
            "年年挡在裂隙门前，抱住你的胳膊不肯松手。\n\n"
            "⚠️ 伤势：100 / 100\n\n"
            "“今天不许再打。05:00 以后伤势清零，本小姐再陪你进去喵。”"
        )
        return

    # 处理指令参数，允许玩家直接输入 `/裂隙探索 3`
    arg_text = args.extract_plain_text().strip()
    if arg_text.isdigit():
        # 如果参数有效，直接调用探索逻辑并结束
        await _perform_exploration(int(arg_text), bot, event, user, state, exploration_matcher)
        return

    # 显示状态，发起询问
    max_floor = user.get('rift_floor', 0)
    fragments = user.get('rift_fragments', 0)
    route_text = (
        f"往前是第 {max_floor + 1} 层；回头翻找，就选 1～{max_floor} 层。"
        if max_floor > 0 else
        "还没走进裂隙，先从第 1 层出发。"
    )

    reply = (
        "年年握住你的袖口，在裂隙入口停下。\n\n"
        "📊【出发前】\n"
        f"⚡ 体力：{user['current_stamina']} / {DAILY_STAMINA}\n"
        f"🩹 伤势：{int(user.get('rift_injury', 0))} / {MAX_RIFT_INJURY}\n"
        f"🌀 最深记录：第 {max_floor} 层\n"
        f"💠 裂隙碎片：{fragments} 颗\n\n"
        f"“{route_text}”"
        f"年年抬眼催你：“一次要花 {STAMINA_COST} 点体力。去第几层？报数字喵。”"
    )
    state["step"] = "awaiting_floor_choice" # 设置状态，表明等待层数输入
    await bot.send(event, message=reply) # 使用 send 代替 pause


@log_item_stats
async def _flee_from_combat(
    bot: Bot, event: GroupMessageEvent, user: dict, matcher: Matcher, state: T_State
):
    """
    处理使用烟雾弹从战斗中逃跑的逻辑。
    """
    user_id = str(event.user_id)
    _cancel_combat_timer(user_id)
    inventory = user.get('inventory', [])

    base_inventory = list(
        state.get("settlement_base_inventory", user.get("inventory", []))
    )

    # 从本次结算快照中消耗一个“烟雾弹”
    inventory.remove("烟雾弹")
    injury_gain = _victory_injury_gain(state)
    injury_after = _rift_injury_after(user, injury_gain)
    try:
        settle_rift_exploration_loss(
            user_id,
            {
                "inventory": inventory,
                "rift_injury": injury_after,
                "item_durability": user.get("item_durability", {}),
            },
            base_inventory=base_inventory,
            base_item_durability=state.get("settlement_base_item_durability"),
            danger_increase=0,
            combat_summary=_combat_telemetry_summary(state, "flee"),
            settlement_key=state["stamina_settlement_key"],
        )
    except Exception:
        traceback.print_exc()
        refund_rift_exploration_stamina(
            user_id,
            settlement_key=state["stamina_settlement_key"],
            amount=STAMINA_COST,
        )
        await matcher.finish(
            "烟雾刚冒出一点，年年就发现背包里的东西对不上。"
            "她一爪按灭引线，把烟雾弹和刚花的体力都塞回你怀里："
            "“停！这条路不算数，也没碰坏耐久。"
            "先抱稳本小姐……咳，先抱稳背包，再重新出发！”"
        )
        return
    state["combat_settled"] = True
    user["rift_injury"] = injury_after
    await _notify_committed_analyzer_use(bot, event, state)
    _record_inventory_delta(base_inventory, inventory)

    flee_messages = [
        "烟雾弹“砰”地炸开。年年抓住你的手，带你冲出了战场。",
        "白烟遮住敌人的视线。年年的尾巴缠住你的腰，把你一起拖回了入口。",
        "敌人追进了烟里。年年拉着你绕过碎墙，安全离开了裂隙。",
    ]

    chosen_message = random.choice(flee_messages)
    final_response = (
        chosen_message
        + f"\n\n📊 烟雾弹 -1｜伤势 +{injury_gain}（{injury_after}/{MAX_RIFT_INJURY}）"
        + "\n\n年年拍掉你肩上的灰：“已经跑出来啦。伤口可不会因为烟大就消失，回去好好处理喵。”"
    )

    await grant_achievement(bot, event, user_id, "三十六计走为上")

    await matcher.finish(final_response)

@exploration_matcher.receive()
async def handle_exploration(bot: Bot, event: GroupMessageEvent, state: T_State):
    """
    处理玩家的所有探索相关输入，包括层数选择和随机事件的回复。
    严格遵循 `探险` 指令的 state-driven 模式。
    """
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    player_input = event.get_plaintext().strip()
    step = state.get("step") # 获取当前步骤

    # 玩家只要重新作答，就从完整的两分钟重新计时。无效输入不会继续沿用
    # 上一张选择卡已经消耗掉的时间，避免出现“刚纠正一句就立刻超时”。
    if step in {
        "awaiting_tactical_round",
        "awaiting_quick_combat_choice",
        "awaiting_strategy_mechanic",
        "awaiting_counter_tactic",
        "awaiting_combat_choice",
    }:
        _restart_combat_timer(bot, event, state)

    if step == "awaiting_quantum_squirrel_choice":
        route = {
            "1": "direct", "直接观测": "direct", "直接看": "direct",
            "2": "guarded", "护住钱包": "guarded", "先护钱包": "guarded",
            "3": "bait", "放下诱饵": "bait", "小鱼干诱饵": "bait",
        }.get(player_input, "")
        if not route:
            await exploration_matcher.reject(
                "年年还在两只袋子之间来回看，尾巴尖急得打了个结："
                "“回复【1】直接看、【2】护住钱包，或者【3】放诱饵喵！”"
            )
            return
        await _resolve_quantum_squirrel_choice(
            event, exploration_matcher, user, route, state,
        )
        return

    if step == "awaiting_auditor_choice":
        credential_aliases = {
            "家园": "家园", "房契": "家园", "2 家园": "家园", "2家园": "家园",
            "农场": "农场", "农场账": "农场", "2 农场": "农场", "2农场": "农场",
            "料理": "料理", "料理账": "料理", "2 料理": "料理", "2料理": "料理",
            "银行": "银行", "准备金": "银行", "2 银行": "银行", "2银行": "银行",
        }
        credential_route = credential_aliases.get(player_input, "")
        normalized = {
            "提交情感账本": "1",
            "提交跨系统经营凭证": "2",
            "提交生活经营凭证": "2",
            "申请战斗复核": "3",
        }.get(player_input, "2" if credential_route else player_input)
        if normalized not in {"1", "2", "3"}:
            await exploration_matcher.reject(
                "审计官用算盘压住了没填完整的申请书。\n"
                "年年把刚才那张选择卡推回你面前：“回复【1】、【3】，"
                "或者直接写【2 家园】这类完整凭证。别只报一半喵！”"
            )
            return
        if normalized == "2":
            evidence = _auditor_evidence(user)
            available_routes = {
                AUDITOR_CREDENTIAL_ROUTES[label][0]
                for label, passed in evidence.items() if passed
            }
            if not available_routes:
                await exploration_matcher.reject(
                    "年年翻遍背包，只摸出几张还没写完的纸。她赶紧把口袋按住："
                    "“现在没有能交的经营凭证。选【1】情感账本，或者【3】战斗复核喵！”"
                )
                return
            if not credential_route:
                if len(available_routes) == 1:
                    credential_route = next(iter(available_routes))
                else:
                    route_text = "、".join(f"2 {name}" for name in sorted(available_routes))
                    await exploration_matcher.reject(
                        "年年把几份凭证分别按在桌上：“它们进场后的作用不一样，不能混成一张！”\n"
                        f"📜 可用：{route_text}\n"
                        "“这次把名字一起回复，本小姐就直接替你拍上桌喵。”"
                    )
                    return
            if credential_route not in available_routes:
                await exploration_matcher.reject(
                    f"年年摸了摸写着【{credential_route}】的口袋，里面还是空的。"
                    "她把现有凭证护在怀里：“没拿到的不能凭空画。换一份已经亮出来的喵！”"
                )
                return
            auditor_floor = int(state.get("floor") or max(1, user.get("rift_floor", 1)))
            if credential_route == "银行":
                fee = _auditor_bank_review_fee(auditor_floor)
                current_fish = max(0, int(user.get("fish_count", 0)))
                if current_fish < fee:
                    await exploration_matcher.reject(
                        "年年把小钱袋倒过来晃了晃，又飞快抱回怀里：\n"
                        f"⚠️ 复核保证金：{fee} 条小鱼干｜现有：{current_fish}\n"
                        "“不够就不交！换别的凭证，或者直接揍它喵。”"
                    )
                    return
                commit_progression_operation(
                    user_id,
                    fish_delta=-fee,
                    grant_items={"一张空白的税单": 1},
                    reason="rift_auditor_bank_guarantee",
                )
                consume_item("小鱼干", fee)
                produce_item("一张空白的税单", 1)
                await exploration_matcher.finish(
                    "审计官数完保证金，把算盘拨回零位，在税单上盖下【复核完毕】。\n\n"
                    f"📊 小鱼干 -{fee}\n"
                    "📜 一张空白的税单 +1\n"
                    "💠 裂隙碎片 +0\n\n"
                    "年年摸了摸瘪下去的小钱袋，心疼得耳朵都垂了下来："
                    "“这次是花钱让它闭嘴，不算打赢。税单收好——下次能揍，就别再交这么多小鱼干喵！”"
                )
                return
            state["auditor_combat_route"] = credential_route
            route_openings = {
                "家园": "年年把房契拍在账本上。屋檐的影子从纸边撑开，先替你们挡住算盘珠。",
                "农场": "带着泥印的耕作记录压住账页，算盘的支架当场歪了一截。",
                "料理": "灶台流水还带着一点热气。年年闻到鱼香，立刻把尾巴重新翘了起来。",
            }
            await _setup_combat(
                bot, event, user, auditor_floor, state, exploration_matcher,
                flavor_text=route_openings[credential_route],
                selected_monster_id="the_auditor",
            )
            await exploration_matcher.reject()
            return
        if normalized == "3":
            state.pop("auditor_combat_route", None)
            state["step"] = "auditor_combat_review"
            await _setup_combat(
                bot,
                event,
                user,
                int(state.get("floor") or max(1, user.get("rift_floor", 1))),
                state,
                exploration_matcher,
                flavor_text=(
                    "审计官合上账本，算盘珠一枚枚脱离木框，在半空拼成冰冷的秩序之刃。"
                    "“战斗复核已受理。请以行动证明账目之外仍有不可折算之物。”\n"
                    "年年站到你身旁，尾巴因为紧张而炸得蓬松："
                    "“那就让它看清楚——我们一路走来的东西，才不是一串能被没收的数字喵！”"
                ),
                selected_monster_id="the_auditor",
            )
            await exploration_matcher.reject()
            return

        passed = False
        reason = ""
        reward_fragments = 0
        auditor_floor = int(state.get("floor") or max(1, user.get("rift_floor", 1)))
        if normalized == "1":
            favor = int(user.get("favorability", 0))
            fed_today = (
                int(user.get("daily_feed_count", 0))
                if user.get("last_feed_date") == date.today().isoformat()
                else 0
            )
            positive_favor = max(0, favor)
            success_chance = min(
                0.80, positive_favor / (positive_favor + 300)
            )
            passed = fed_today < 1 and random.random() < success_chance
            reward_fragments = 360 if auditor_floor >= 21 else 160
            reason = f"好感 {favor}/300｜今日投喂 {fed_today}/1"
        if passed:
            grants = {"一张空白的税单": 1}
            commit_progression_operation(
                user_id,
                grant_items=grants,
                rift_fragments_delta=reward_fragments,
                reason=f"rift_auditor_review_{normalized}_pass",
            )
            produce_item("一张空白的税单", 1)
            produce_item("裂隙碎片", reward_fragments)
            await grant_achievement(bot, event, user_id, "合法避税")
            recipe = discover_home_furniture_recipe(
                user_id, recipe_name="审计纸鹤屏风"
            )
            recipe_text = (
                "\n审计官离开后，一角复核书自己折成了小纸鹤，"
                "轻轻停在年年的耳尖。她屏住呼吸把折痕抄进小本本："
                "\n【发现家园手作：审计纸鹤屏风】"
                "\n“以后冷风想钻进家里，也得先过本小姐这一关！”"
                if recipe["discovered"] else ""
            )
            bestiary_result = record_rift_bestiary_victory(
                user_id,
                monster_ids=["the_auditor"],
                rewards=RIFT_BESTIARY_REWARDS,
                milestone_rewards=RIFT_BESTIARY_MILESTONE_REWARDS,
                milestone_titles=RIFT_BESTIARY_MILESTONE_TITLES,
                event_key=(
                    f"{state.get('stamina_settlement_key') or f'message:{event.message_id}'}"
                    ":auditor_emotional_ledger"
                ),
            )
            if bestiary_result.get("bestiary_bonus_fish"):
                produce_item("小鱼干", bestiary_result["bestiary_bonus_fish"])
            if bestiary_result.get("bestiary_bonus_fragments"):
                produce_item(
                    "裂隙碎片", bestiary_result["bestiary_bonus_fragments"]
                )
            bestiary_notice = "\n\n".join(filter(None, [
                format_bestiary_first_reward_notice(
                    bestiary_result.get("bestiary_first_rewards", [])
                ),
                format_bestiary_milestone_notice(
                    bestiary_result.get("bestiary_claimed_milestones", [])
                ),
            ]))
            if bestiary_notice:
                await bot.send(event, message=bestiary_notice)
            await exploration_matcher.finish(
                "审计官核完最后一行，在复核书上盖下【合格】。\n\n"
                f"📊 {reason}\n"
                f"💠 裂隙碎片 +{reward_fragments}\n"
                "📜 一张空白的税单 +1\n\n"
                "年年先松了口气，马上又把尾巴翘得老高："
                f"“看见没有？我们的日子一笔都没算错喵！”{recipe_text}"
            )
            return

        fish_current = max(0, int(user.get("fish_count", 0)))
        fragment_current = max(0, int(user.get("rift_fragments", 0)))
        fish_loss = min(fish_current, min(2_000, max(100, int(fish_current * 0.03))))
        fragment_loss = min(
            fragment_current,
            min(350, max(50, int(fragment_current * 0.03))),
        )
        commit_progression_operation(
            user_id,
            fish_delta=-fish_loss,
            rift_fragments_delta=-fragment_loss,
            reason=f"rift_auditor_review_{normalized}_fine",
        )
        if fish_loss:
            consume_item("小鱼干", fish_loss)
        if fragment_loss:
            consume_item("裂隙碎片", fragment_loss)
        await exploration_matcher.finish(
            "复核书上的墨迹变红，审计官把整改罚单推了过来。\n\n"
            f"📊 {reason}\n"
            f"🐟 小鱼干 -{fish_loss}\n"
            f"💠 裂隙碎片 -{fragment_loss}\n\n"
            "年年一把抢过罚单，气得耳朵直抖，还是先把你的口袋重新系好："
            "“少掉的都写在上面了。下次换一条能拿得出证据的路，把它的算盘按回去喵！”"
        )
        return

    # 步骤1: 处理随机事件的回复
    if step == "awaiting_random_event_choice":
        event_key = state.get("current_event")
        event_choices = state.get("event_choices", []) # 取出之前存的选项列表
        event_data = RANDOM_EVENTS.get(event_key)

        chosen_action = None
        if player_input.isdigit():
            choice_index = int(player_input) - 1
            if 0 <= choice_index < len(event_choices):
                chosen_action = event_choices[choice_index]
        elif player_input in event_choices:
            chosen_action = player_input
        
        if not chosen_action:
            await exploration_matcher.reject("“诶？好像没有这个选项...要用正确的数字或者选项名字告诉我哦！”")
            return # reject后需要return
            
        choice_data = event_data["choices"][chosen_action]
        response_text = choice_data["text"] # 先把要回复给玩家的文本取出来

        choice_type = choice_data["type"]
        
        if choice_type == "item":
            loot_messages = []
            grants = {}
            for item_name, quantity in choice_data["data"]:
                grants[item_name] = grants.get(item_name, 0) + int(quantity)
                loot_messages.append(f"【{item_name}】x{quantity}")
            commit_progression_operation(
                user_id,
                grant_items=grants,
                reason=f"rift_random_event:{event_key}",
            )
            for item_name, quantity in grants.items():
                produce_item(item_name, quantity)
            if loot_messages:
                response_text += "\n\n【获得了以下物品】:\n- " + "\n- ".join(loot_messages)

        elif choice_type == "reward":
            fragments_gain = int(choice_data["data"].get("fragments", 0))
            if fragments_gain > 0:
                commit_progression_operation(
                    user_id,
                    rift_fragments_delta=fragments_gain,
                    reason=f"rift_random_event:{event_key}",
                )

        elif choice_type == "buff":
            # 复制配置，避免把 expires_at 写回全局事件模板，导致下一位
            # 玩家继承上一位玩家的过期时间。
            buff_data = dict(choice_data["data"])
            buff_data["expires_at"] = time.time() + buff_data["duration"]
            mutate_user_buffs(user_id, lambda buffs: buffs.append(buff_data))

        elif choice_type == "stamina":
            stamina_gain = max(0, int(choice_data["data"].get("stamina", 0)))
            current_stamina = int(user.get("current_stamina", 0))
            new_stamina = min(DAILY_STAMINA, current_stamina + stamina_gain)
            commit_progression_operation(
                user_id,
                updates={"current_stamina": new_stamina},
                reason=f"rift_random_event:{event_key}",
            )

        elif choice_type == "favor":
            favor_gain = max(0, int(
                choice_data["data"].get("favorability", 0)
            ))
            commit_progression_operation(
                user_id,
                updates={
                    "favorability": int(user.get("favorability", 0)) + favor_gain
                },
                reason=f"rift_random_event:{event_key}",
            )
        
        await bot.send(event, message=response_text)
        await exploration_matcher.finish()
        return

    elif step == "awaiting_tactical_round":
        user = _restore_turn_inventory_snapshot(
            _restore_pending_analyzer_use(user, state), state
        )
        monster_id = str(state.get("monster_id", ""))
        floor = int(state.get("floor", 1))
        monster = MONSTERS.get(monster_id)
        if not monster or floor not in RIFT_FLOORS:
            await exploration_matcher.finish(
                "黑雾从地面卷过，刚才那串脚印转眼便消失了。\n\n"
                "年年立即勾住你的手腕，把你拉回原路：“路变了，这趟不算。东西都还在，等入口稳下来再进去。”"
            )
            return

        choice = str(player_input).strip()
        direct_quick_choice = _direct_quick_choice(choice)
        if direct_quick_choice:
            if not _fast_resolution_available(user, monster, state):
                await exploration_matcher.reject(
                    "年年摇了摇头：“这家伙还没摸熟，先用下面能选的招式喵。”\n\n"
                    + _tactical_round_prompt(user, monster, state)
                )
                return
            await _resolve_quick_combat_choice(
                bot,
                event,
                exploration_matcher,
                user,
                monster,
                floor,
                state,
                direct_quick_choice,
            )
            return
        flee_choices = {"4", "跑路", "烟雾弹", "丢出烟雾弹跑路！"}
        if choice in flee_choices:
            if "烟雾弹" not in user.get("inventory", []):
                await exploration_matcher.reject(
                    "年年飞快摸了摸背包，又把空爪子摊给你看："
                    "“烟雾弹没有啦！先从 1、2、3 里挑一招！”"
                )
                return
            _cancel_combat_timer(user_id)
            _consume_pending_analyzer_use(user, state)
            await _flee_from_combat(
                bot, event, user, exploration_matcher, state
            )
            return

        quick_choices = {"快速解决", "快速结算", "速战"}
        if choice in quick_choices:
            if not _fast_resolution_available(user, monster, state):
                await exploration_matcher.reject(
                    "年年绕着敌人的气息嗅了一圈，又拿尾巴比了比距离："
                    "“还没熟到能闭着眼扑啦。老老实实选 1、2、3！”\n\n"
                    + _tactical_round_prompt(user, monster, state)
                )
                return
            state["step"] = "awaiting_quick_combat_choice"
            _restart_combat_timer(bot, event, state)
            await exploration_matcher.reject(
                _quick_combat_choice_prompt(user, monster, state)
            )
            return

        supply_item = ""
        choice, omen_enemy_index, omen_target_error = _extract_omen_enemy_choice(choice, state)
        if omen_target_error:
            await exploration_matcher.reject(
                f"年年飞快数了一遍眼前的敌影：“{omen_target_error}”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        if omen_enemy_index is not None and not _activate_omen_enemy(state, omen_enemy_index):
            await exploration_matcher.reject(
                "年年用尾巴拦住已经倒下的那道影子：“这只不动啦，换一个还站着的！”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        active_monster_id = _active_combat_monster_id(state)
        active_monster = MONSTERS.get(active_monster_id, monster)
        choice = _adaptive_numeric_choice(choice, state)
        compact_choice = choice.replace(" ", "")
        if compact_choice.startswith("6") or compact_choice.startswith("裂晶破甲楔"):
            supply_item = "裂晶破甲楔"
            suffix = compact_choice[1:] if compact_choice.startswith("6") else compact_choice[len("裂晶破甲楔"):]
            _, target = _parse_tactical_choice("攻击" + suffix)
            tactic = supply_item
        elif compact_choice in {"7", "醒梦熏香", "点燃醒梦熏香"}:
            supply_item = "醒梦熏香"
            tactic, target = supply_item, ""
        else:
            tactic, target = _parse_tactical_choice(
                choice, str(state.get("battle_art", ""))
            )
        if not tactic:
            await exploration_matcher.reject(
                "年年用尾巴尖依次点了点三条路：“回复 1、2、3；"
                "要指定目标，就像‘1 左翼’这样告诉我。快一点，它要动啦！”"
            )
            return
        if supply_item and supply_item not in user.get("inventory", []):
            await exploration_matcher.reject(
                "年年把背包翻到底，只抖出两粒灰：“那件东西不在啦！别对着空袋子报名字。”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        turn_now = dict(state.get("turn_combat") or {})
        if supply_item and supply_item != str(state.get("battle_supply", "")):
            await exploration_matcher.reject(
                "年年把你伸进背包的手拍开：“这一趟没把它放进补给位！先用带进来的那一件，回去再换。”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        if supply_item and turn_now.get("supply_used"):
            await exploration_matcher.reject(
                "年年抖了抖已经空掉的小袋子：“每场只带一件，刚才已经用掉啦！”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        if supply_item and turn_now.get("slime_supply_swallowed") and not turn_now.get("slime_supply_recovered"):
            await exploration_matcher.reject(
                "年年把手伸进补给袋，只摸到一层黏糊糊的胶：“被它裹进肚子里啦！先打破腹核，才能把这件东西抢回来。”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        if tactic in {"破位战技", "反击战技", "净律战技"}:
            selected_art = str(state.get("battle_art", ""))
            if tactic != selected_art:
                await exploration_matcher.reject(
                    "年年把另外两条暗着的纹路盖住：“一场只接出战前选好的那一招。三件装备都在出力，可主动战技不能一起乱按。”\n\n"
                    + _tactical_round_prompt(user, monster, state)
                )
                return
            adaptive_art_reason = _adaptive_art_block_reason(tactic, state)
            if adaptive_art_reason:
                await exploration_matcher.reject(
                    f"年年把发暗的纹路按回去，尾巴急得拍了你一下：“{adaptive_art_reason}！”\n\n"
                    + _tactical_round_prompt(user, monster, state)
                )
                return
            cooldown = int(dict(turn_now.get("skill_cooldowns", {})).get(tactic, 0))
            if "封印" in dict(turn_now.get("player_statuses", {})):
                await exploration_matcher.reject(
                    "年年用爪尖按住暗下去的装备纹路：“被封住了！先用基础动作接这一招。”\n\n"
                    + _tactical_round_prompt(user, monster, state)
                )
                return
            if cooldown > 0:
                await exploration_matcher.reject(
                    f"年年摸了摸还在发烫的装备：“【{_battle_art_display_name(tactic)}】还要 {cooldown} 回合才能缓过来，换一招！”\n\n"
                    + _tactical_round_prompt(user, monster, state)
                )
                return
            art_cost = _battle_art_cost(
                tactic, turn_now, _combat_effective_user(user, state)
            )
            if int(turn_now.get("combo_points", 0)) < art_cost:
                await exploration_matcher.reject(
                    f"年年数了数刚接稳的拍子，又把发亮的纹路按回去：“【{_battle_art_display_name(tactic)}】要 {art_cost} 点连携，现在还不够。先用基础动作把节奏接起来！”\n\n"
                    + _tactical_round_prompt(user, monster, state)
                )
                return
        if tactic == "战场摄影" and (
            "老式相机" not in user.get("inventory", [])
            or "一卷胶卷" not in user.get("inventory", [])
        ):
            await exploration_matcher.reject(
                "年年刚摆好观察姿势，相机却只发出一声空响。她红着脸盖住镜头：“相机和胶卷都要在背包里！没有就先用眼睛看啦。”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        if tactic == "羁绊连携" and int(turn_now.get("combo_points", 0)) < 3:
            await exploration_matcher.reject(
                "年年把你和她的呼吸数了三遍，尾巴尖不满地一甩：“还没接满三拍！先正确处理意图，把连携攒起来。”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        if tactic == "裂晶破甲楔" and not _active_turn_parts(state):
            await exploration_matcher.reject(
                "年年拿破甲楔比了半天，又小心收回盒里：“这里没有能钉住的目标，别把这么贵的东西敲进空气里。”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        if tactic in {"强袭猛攻", "破位战技", "羁绊连携", "裂晶破甲楔"} and _turn_requires_target(state) and not target:
            await exploration_matcher.reject(
                "年年抱住你已经抬起的手臂，尾巴尖在几处裂口之间来回点："
                "“要打哪边先说清楚！像【1 左翼】这样回我，别让这一爪落空啦。”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        if tactic in {"强袭猛攻", "破位战技", "羁绊连携", "裂晶破甲楔"} and target and _active_turn_parts(state) and not _find_turn_part(state, target):
            await exploration_matcher.reject(
                "年年眯起眼重新数了一遍：“那里已经够不着啦，换个还亮着的目标。”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return
        blocked_tactics = {
            value for value in (
                state.get("memory_blocked_tactic"),
                state.get("intent_blocked_tactic"),
            ) if value
        }
        blocked_tactics.update(_adaptive_blocked_tactics(state))
        if tactic in blocked_tactics:
            await exploration_matcher.reject(
                "年年一把按住你：“这一步正被它盯着呢！换只爪子——”\n\n"
                + _tactical_round_prompt(user, monster, state)
            )
            return

        if not _begin_combat_resolution(state):
            await exploration_matcher.finish(
                "年年按住你又伸出去的手：“刚才那一爪还没落稳，等我一下。”"
            )
            return
        _cancel_combat_timer(user_id)
        _record_rift_tactic(user_id, user, tactic)
        _consume_pending_analyzer_use(user, state)
        if supply_item:
            state.setdefault("settlement_base_inventory", list(user.get("inventory", [])))
            state.setdefault("settlement_base_item_durability", dict(user.get("item_durability", {})))
            user["inventory"].remove(supply_item)
            turn_state = dict(state.get("turn_combat") or {})
            turn_state["supply_used"] = True
            state["turn_combat"] = turn_state
            state["turn_inventory_snapshot"] = list(user.get("inventory", []))
            analyzer_snapshot = state.get("analyzer_settlement_snapshot")
            if isinstance(analyzer_snapshot, dict):
                analyzer_snapshot["inventory"] = list(user.get("inventory", []))
        if tactic == "战场摄影":
            state.setdefault("settlement_base_inventory", list(user.get("inventory", [])))
            state.setdefault("settlement_base_item_durability", dict(user.get("item_durability", {})))
            user["inventory"].remove("一卷胶卷")
            state["turn_inventory_snapshot"] = list(user.get("inventory", []))
            state["photo_evidence_pending"] = min(
                5, int(state.get("photo_evidence_pending", 0)) + 2
            )
            analyzer_snapshot = state.get("analyzer_settlement_snapshot")
            if isinstance(analyzer_snapshot, dict):
                analyzer_snapshot["inventory"] = list(user.get("inventory", []))
        hellfire_text = _activate_turn_hellfire(user_id, user, state)

        observation_success = False
        combat_user = _combat_effective_user(user, state)
        bond_power = _turn_bond_power(user, state)
        monster_difficulty = max(
            1, int(state.get("combat_difficulty", monster["difficulty"]))
        )
        if tactic == "观察弱点":
            telemetry = dict(state.get("combat_telemetry") or {})
            telemetry["observation_attempts"] = int(telemetry.get("observation_attempts", 0)) + 1
            state["combat_telemetry"] = telemetry
            observation_chance = 0.4 * (bond_power / monster_difficulty)
            equipped_charm = combat_user.get("nian_equipment", {}).get("charm")
            bonus_chance = {
                "真理之眼": 0.15,
                "真理之眼 (全知)": 0.25,
                "两仪裁定": 0.12,
            }.get(equipped_charm, 0.0)
            observation_chance = max(
                0.05,
                min(
                    0.8 + bonus_chance,
                    observation_chance + bonus_chance,
                ),
            )
            observation_success = (
                int(state.get("tutorial_lesson", 0) or 0) == 2
                or random.random() < observation_chance
            )
            if not observation_success:
                telemetry["observation_failures"] = int(telemetry.get("observation_failures", 0)) + 1
                state["combat_telemetry"] = telemetry
                state["observation_stumbled"] = True

        acted_round = int(dict(state.get("turn_combat") or {}).get("round", 1))
        selected_hp_before = max(
            0, int(dict(state.get("turn_combat") or {}).get("enemy_hp", 0))
        )
        outcome = _resolve_tactical_state(
            active_monster_id,
            tactic,
            state,
            observation_success=observation_success,
            target=target,
        )

        first_reward_text = ""
        if outcome.get("counter"):
            mechanic_data = TACTICAL_COUNTERS.get(active_monster_id) or active_monster.get(
                "mechanic"
            )
            first_reward_text, first_achievements = _claim_first_observation_rewards(
                user_id, active_monster_id, user
            )
            for achievement_name in first_achievements:
                await grant_achievement(
                    bot, event, user_id, achievement_name
                )
            if first_achievements:
                user["fish_count"] = get_or_create_user(user_id).get(
                    "fish_count", user.get("fish_count", 0)
                )
            if mechanic_data:
                # 观察本身只留下洞察与下一击窗口，不再额外弹出一个写着
                # “正确答案”的第四按钮。玩家仍要在后续回合自行判断如何利用。
                outcome["text"] = str(mechanic_data.get("observation_text", ""))
                outcome["counter"] = False

        exchange = _resolve_turn_exchange(
            active_monster_id,
            tactic,
            target,
            state,
            bond_power=bond_power,
            difficulty=monster_difficulty,
            observation_success=observation_success,
            tactical_outcome=outcome,
            combat_user=combat_user,
        )
        exchange = _resolve_omen_pack_exchange(state, exchange, tactic)
        exchange = _resolve_omen_multi_exchange(
            state,
            exchange,
            tactic,
            bond_power=bond_power,
            difficulty=monster_difficulty,
            selected_hp_before=selected_hp_before,
            acted_round=acted_round,
        )
        tutorial_result = _complete_rift_tutorial_action(
            user_id, user, state, tactic, target
        )
        result_sections = [f"📊【第 {acted_round} 回合】"] + [
            text for text in (
                hellfire_text,
                first_reward_text,
                outcome.get("text", ""),
                exchange.get("text", ""),
                tutorial_result,
            ) if text
        ]
        if tactic == "观察弱点" and not observation_success:
            result_sections.insert(
                1,
                "👁️ 那道气息从年年耳尖旁滑了过去。她懊恼地抓紧你的袖口：“看漏了……这一回合会更疼，可还没输。先把脚站稳！”",
            )
        if tactic == "战场摄影":
            result_sections.insert(
                1,
                "📷 快门在裂隙风里轻轻一响。年年护住胶卷，把敌人的动作顺序记进小本本：“这张不替我们打人，只替下次少猜一点。”",
            )
        combat_monster = dict(monster)
        combat_monster["difficulty"] = monster_difficulty
        tactic_role = _tactic_role(
            tactic, str((state.get("turn_combat") or {}).get("enemy_intent", ""))
        )
        action_risk = _combat_action_risk_multiplier(tactic, tactic_role)
        state["combat_risk_multiplier"] = max(
            float(state.get("combat_risk_multiplier", action_risk)), action_risk
        )
        penalty_multiplier = float(state["combat_risk_multiplier"]) * float(
            state.get("strategy_penalty_multiplier", 1.0)
        )

        terminal_success = None
        if exchange.get("enemy_defeated"):
            terminal_success = True
            result_sections.append(
                "🏁 年年踩着最后一道裂光落回你身边，先摸了摸你的手臂："
                "“还能动就好。哼，这回合是我们赢啦！”"
            )
        elif exchange.get("player_defeated"):
            terminal_success = False
            result_sections.append(
                "🏁 护盾彻底碎开。年年用肩膀顶住你，一步步往裂口外退："
                "“不许硬撑，回去！输一回合又不是输掉本小姐。”"
            )
        elif exchange.get("round_limit"):
            terminal_success = False
            state["round_limit_loss"] = True
            result_sections.append(
                "🏁 敌人仍守着最后一口气，裂隙却已经开始合拢。年年不甘心地咬住嘴唇，还是先把你拖回安全处：“没打倒就不算赢……先回去，本小姐不拿你的命赌最后一爪。”"
            )

        if terminal_success is not None:
            result_sections = _fold_turn_result_sections(result_sections)
            if result_sections:
                await bot.send(event, message="\n\n".join(result_sections))
            await _guarded_combat_resolution(
                bot, event, user, combat_monster, RIFT_FLOORS[floor],
                1.0 if terminal_success else 0.0,
                penalty_multiplier, state, bond_power,
            )
            await exploration_matcher.finish()
            return

        state["step"] = "awaiting_tactical_round"
        _reopen_combat_resolution(state)
        _restart_combat_timer(bot, event, state)
        result_sections = _fold_turn_result_sections(result_sections)
        prompt_sections = list(result_sections)
        prompt_sections.append(_tactical_round_prompt(user, monster, state))
        await exploration_matcher.reject("\n\n".join(prompt_sections))
        return

    elif step == "awaiting_quick_combat_choice":
        user = _restore_turn_inventory_snapshot(
            _restore_pending_analyzer_use(user, state), state
        )
        monster_id = str(state.get("monster_id", ""))
        floor = int(state.get("floor", 1))
        monster = MONSTERS.get(monster_id)
        if not monster or floor not in RIFT_FLOORS:
            _cancel_combat_timer(user_id)
            await exploration_matcher.finish(
                "年年刚摊开三张旧纸条，脚下的路却先散掉了。她赶紧把你的背包抱紧："
                "“这次不算，东西都没动。等路稳了再扑喵！”"
            )
            return

        quick_choice = {
            "1": "强袭猛攻", "强袭猛攻": "强袭猛攻",
            "2": "稳固协防", "稳固协防": "稳固协防",
            "3": "观察弱点", "观察弱点": "观察弱点",
        }.get(player_input)
        if player_input in {"4", "跑路", "烟雾弹", "丢出烟雾弹跑路！"}:
            if "烟雾弹" not in user.get("inventory", []):
                await exploration_matcher.reject(
                    "年年把小包翻了个底朝天，只抖出两粒灰："
                    "“烟雾弹没有啦！从 1、2、3 里选一张旧纸条。”\n\n"
                    + _quick_combat_choice_prompt(user, monster, state)
                )
                return
            _cancel_combat_timer(user_id)
            await _flee_from_combat(
                bot, event, user, exploration_matcher, state
            )
            return
        if not quick_choice:
            await exploration_matcher.reject(
                "年年把三张纸条重新排齐，爪尖依次敲过去："
                "“回我 1、2、3，或者完整说出战术名字喵！”\n\n"
                + _quick_combat_choice_prompt(user, monster, state)
            )
            return
        if not _begin_combat_resolution(state):
            await exploration_matcher.finish(
                "年年按住你又伸出去的手：“刚才那一扑还没落稳，等我一下。”"
            )
            return

        _cancel_combat_timer(user_id)
        _record_rift_tactic(user_id, user, quick_choice)
        _consume_pending_analyzer_use(user, state)
        hellfire_text = _activate_turn_hellfire(user_id, user, state)
        combat_user = _combat_effective_user(user, state)
        bond_power = _turn_bond_power(user, state)
        monster_difficulty = max(
            1, int(state.get("combat_difficulty", monster["difficulty"]))
        )
        base_success_chance = (
            0.6 * (bond_power / monster_difficulty)
            + float(state.get("strategy_success_bonus", 0.0))
        )
        strategy_penalty = float(
            state.get("strategy_penalty_multiplier", 1.0)
        )
        if quick_choice == "强袭猛攻":
            success_chance = base_success_chance + 0.25
            penalty_multiplier = 2.0 * strategy_penalty
        elif quick_choice == "稳固协防":
            success_chance = base_success_chance - 0.1
            equipped_armor = combat_user.get("nian_equipment", {}).get("armor")
            if equipped_armor == "星辰壁垒胸甲 (镜反)":
                success_chance += 0.2
            elif equipped_armor == "星辰壁垒胸甲":
                success_chance += 0.1
            penalty_multiplier = 0.5 * strategy_penalty
        else:
            equipped_charm = combat_user.get("nian_equipment", {}).get("charm")
            bonus_chance = {
                "真理之眼": 0.15,
                "真理之眼 (全知)": 0.25,
                "两仪裁定": 0.12,
            }.get(equipped_charm, 0.0)
            observation_chance = max(
                0.05,
                min(
                    0.8 + bonus_chance,
                    0.4 * (bond_power / monster_difficulty) + bonus_chance,
                ),
            )
            # 公共结算会统一叠加装备成功率；这里先扣回，保证观察只沿用
            # 旧系统的羁绊与真理之眼公式，不凭空多吃一份通用加成。
            success_chance = observation_chance - rift_equipment_success_bonus(
                combat_user
            )
            penalty_multiplier = strategy_penalty

        state["quick_resolution"] = True
        state["directed_part_rewards"] = []
        quick_text = (
            f"⚡【熟路速战·{quick_choice}】\n"
            "年年把选中的旧纸条往前一拍，金色尾影只亮了一次："
            "“胜负就看这一扑——定向收获可不会跟着快跑哦！”"
        )
        await bot.send(
            event,
            message=(f"{hellfire_text}\n\n" if hellfire_text else "") + quick_text,
        )
        combat_monster = dict(monster)
        combat_monster["difficulty"] = monster_difficulty
        await _guarded_combat_resolution(
            bot, event, user, combat_monster, RIFT_FLOORS[floor],
            success_chance, penalty_multiplier, state, bond_power,
        )
        await exploration_matcher.finish()
        return

    elif step == "awaiting_strategy_mechanic":
        monster_id = state.get("monster_id")
        monster = MONSTERS.get(monster_id, {})
        mechanic = monster.get("strategy_mechanic")
        if not mechanic:
            await exploration_matcher.finish(
                "年年刚要沿着脚印扑出去，黑雾便把整条路卷得干干净净。\n\n"
                "她一头撞回你怀里，气得朝雾里挥爪：“可恶，居然跑掉了！这次东西都没动。等路重新出现，我们当面抓它！”"
            )
            return

        choices = mechanic["choices"]
        choice_index = None
        if player_input.isdigit():
            parsed = int(player_input) - 1
            if 0 <= parsed < len(choices):
                choice_index = parsed
        if choice_index is None:
            for index, choice_data in enumerate(choices):
                if player_input == choice_data["name"]:
                    choice_index = index
                    break
        if choice_index is None:
            await exploration_matcher.reject(
                f"“要从 1～{len(choices)} 里选一个，或者完整说出策略名字喵！"
                "敌人可不会等我们开第二次作战会议！”"
            )
            return

        old_difficulty = int(state.get("combat_difficulty", monster["difficulty"]))
        outcome = _strategy_outcome(mechanic, choice_index, user, state)
        _apply_strategy_outcome(state, outcome)
        new_difficulty = int(state["combat_difficulty"])
        state["step"] = "awaiting_tactical_round"
        _initialize_tactical_round(str(monster_id), state)
        _initialize_turn_combat(user, monster, state)
        if "战术分析仪" in user.get("inventory", []):
            state["analyzer_was_used"] = True

        _restart_combat_timer(bot, event, state)
        if new_difficulty < old_difficulty:
            direction = (
                "年年眼睛一亮，爪尖在地上划出进攻线："
                "“对啦！它的气势漏掉一大截，现在轮到本小姐欺负回去！”"
            )
        elif new_difficulty > old_difficulty:
            direction = (
                "年年“唰”地炸开尾巴，仍嘴硬地挡在你前面："
                "“它被惹毛了而已，本小姐才没慌！"
                "接下来一步都不许乱走，听见没有？”"
            )
        else:
            direction = (
                "年年绕着它嗅了一圈，尾巴尖轻轻敲了敲你的腿："
                "“气味没变。哼，它还挺会装镇定——那就照我们的路继续抓！”"
            )
        prompt = (
            f"🐾【{mechanic['title']}·出爪结果】\n"
            f"{outcome['text']}\n\n"
            f"{direction}\n\n"
            f"{_strategy_followup_prompt(user, monster, state)}"
        )
        await exploration_matcher.reject(prompt)
        return

    elif step == "awaiting_teddy_choice":
        monster_id = state.get("monster_id")
        monster = MONSTERS[monster_id]
        choice = player_input.strip()

        # 选择2：安慰并修复它 (胜利结局)
        if choice in ["2", "安慰并修复它", "安慰它"]:
            win_text = monster["flavor_text"]["win"]
            loot_text = "\n\n【悲伤已消散，它留下了谢礼】:\n"

            await grant_achievement(bot, event, user_id, "缝补悲伤")

            loots = []

            base_inventory = list(user.get("inventory", []))
            comfort_monster = dict(monster)
            comfort_monster["loot_table"] = monster.get(
                "comfort_loot_table", monster.get("loot_table", [])
            )
            inventory, loots = _generate_standard_loot(
                comfort_monster, list(base_inventory),
                record_stats=False,
            )

            if not loots:
                loot_text += "  （它化作了温暖的光芒，但什么实体物品都没留下...）"
            else:
                loot_text += "\n".join(loots)

            grants = Counter(inventory) - Counter(base_inventory)
            if grants:
                commit_progression_operation(
                    user_id,
                    grant_items=dict(grants),
                    reason="rift_teddy_comfort",
                )
                for item_name, quantity in grants.items():
                    produce_item(item_name, quantity)
            await bot.send(event, message=win_text + loot_text)
            bestiary_result = record_rift_bestiary_victory(
                user_id,
                monster_ids=["tear_stained_teddy"],
                rewards=RIFT_BESTIARY_REWARDS,
                milestone_rewards=RIFT_BESTIARY_MILESTONE_REWARDS,
                milestone_titles=RIFT_BESTIARY_MILESTONE_TITLES,
                event_key=(
                    f"{state.get('stamina_settlement_key') or f'message:{event.message_id}'}"
                    ":teddy_comfort"
                ),
            )
            if bestiary_result.get("bestiary_bonus_fish"):
                produce_item("小鱼干", bestiary_result["bestiary_bonus_fish"])
            if bestiary_result.get("bestiary_bonus_fragments"):
                produce_item(
                    "裂隙碎片", bestiary_result["bestiary_bonus_fragments"]
                )
            bestiary_notice = "\n\n".join(filter(None, [
                format_bestiary_first_reward_notice(
                    bestiary_result.get("bestiary_first_rewards", [])
                ),
                format_bestiary_milestone_notice(
                    bestiary_result.get("bestiary_claimed_milestones", [])
                ),
            ]))
            if bestiary_notice:
                await bot.send(event, message=bestiary_notice)

        # 选择1：攻击它 (进入标准战斗)
        elif choice in ["1", "攻击它", "攻击"]:
            await bot.send(event, message="“呜...！”年年突然发出了警告，紧张地弓起了背，“它、它身上的气息突然变得好可怕！两脚兽，小心！”")
            await asyncio.sleep(1.5)
            exploring_floor = state.get("floor") 
            if not exploring_floor: # 保险措施
                exploring_floor = user.get('rift_floor', 1) 

            await _setup_combat(
                bot, event, user, exploring_floor, state, exploration_matcher,
                force_boss=False,
                flavor_text="泰迪熊被你的敌意激怒，发出了悲伤的咆哮！",
                selected_monster_id="tear_stained_teddy",
            )
            await exploration_matcher.reject() # 通知底层引擎保持监听态，等待战术输入

        else:
            await exploration_matcher.reject("“没有这个选项哦！快决定是【攻击它】还是【安慰并修复它】吧！”")

        # 无论选择如何，都需要返回，因为后续流程要么结束，要么进入了新的等待状态。
        return

    elif step == "awaiting_counter_tactic":
        user = _restore_turn_inventory_snapshot(
            _restore_pending_analyzer_use(user, state), state
        )
        # 从 state 中获取战斗所需的所有信息，这些信息是在“观察成功”时存入的。
        monster_id = state.get("monster_id")
        floor = state.get("floor")
        monster = MONSTERS[monster_id]
        floor_data = RIFT_FLOORS[floor]
        # 旧版本可能仍有会话停在“观察后选唯一反制招式”。统一迁移回当前回合制，
        # 观察只留下洞察，不再把正确答案做成第四个按钮。
        if not state.get("turn_combat"):
            _initialize_turn_combat(user, monster, state)
        state["turn_insight_multiplier"] = max(
            2.0, float(state.get("turn_insight_multiplier", 1.0))
        )
        state["step"] = "awaiting_tactical_round"
        state.pop("mechanic_data", None)
        _reopen_combat_resolution(state)
        _restart_combat_timer(bot, event, state)
        await exploration_matcher.reject(
            "👁️【观察留下的洞察】\n"
            "年年把你的手从那道旧标记上拉回来，尾巴尖点向真正的战场："
            "“破绽记住了，可没有哪一招会替我们写好胜负。重新选这一回合，跟紧我喵！”\n\n"
            + _tactical_round_prompt(user, monster, state)
        )
        return
        mechanic_data = state.get("mechanic_data", {}) # 获取怪物的特殊机制数据
        
        # 获取玩家本次的输入内容。
        choice = player_input
        # 读取当前机制对应的反制策略名称。
        counter_tactic_name = mechanic_data.get("counter_tactic_name", "")

        valid_counter_choices = {"1", "强袭猛攻", "2", "稳固协防", "4"}
        if counter_tactic_name:
            valid_counter_choices.add(counter_tactic_name)
        if choice not in valid_counter_choices:
            await exploration_matcher.reject(
                "年年用爪尖点点剩下的路：“笨蛋，选 1、2，或者刚找到的第 4 招！”"
            )
            return
        if not _begin_combat_resolution(state):
            await exploration_matcher.finish(
                "年年按住你又伸出去的手：“刚才那一爪还没落稳，等我一下。”"
            )
            return
        _cancel_combat_timer(user_id)
        _record_rift_tactic(user_id, user, choice)
        combat_user = _combat_effective_user(user, state)

        # 判断玩家的选择。为了方便玩家，允许输入指令序号 "4" 或完整的策略名称。
        if choice in ["4", counter_tactic_name]:
            # 兼容更新前已经停在旧第四选项的会话：碾压战力仍可直接收尾；
            # 其余情况只兑现一次重创与破势，不再按一个按钮就无条件获胜。
            win_text = mechanic_data.get(
                "counter_success_text",
                "你和年年顺着破绽同时扑出，敌人的气势应声溃散。",
            )
            turn = dict(state.get("turn_combat") or {})
            guaranteed_bond = _turn_bond_power(user, state)
            monster_difficulty = max(
                1, int(state.get("combat_difficulty", monster["difficulty"]))
            )
            turn["enemy_hp"] = max(0, int(turn.get("enemy_hp", 0)) - 45)
            turn["enemy_poise"] = 0
            turn["combo_points"] = min(3, int(turn.get("combo_points", 0)) + 1)
            phase_messages = _apply_boss_phase_gate(
                str(monster_id), state, turn
            )
            state["turn_combat"] = turn
            state["turn_mechanic_complete"] = True
            _sync_core_turn_part(str(monster_id), state, turn)
            await bot.send(
                event,
                message=win_text
                + "\n\n💥 破绽被撕开 45 点，敌方架势也彻底散掉；战斗还没有替你写好结局。"
                + (("\n" + "\n".join(phase_messages)) if phase_messages else ""),
            )
            combat_monster = monster.copy()
            combat_monster["difficulty"] = monster_difficulty
            if int(turn.get("enemy_hp", 0)) <= 0:
                await _guarded_combat_resolution(
                    bot, event, user, combat_monster, floor_data,
                    1.0, 1.0, state, guaranteed_bond,
                )
            else:
                state["step"] = "awaiting_tactical_round"
                _reopen_combat_resolution(state)
                _restart_combat_timer(bot, event, state)
                await exploration_matcher.reject(_tactical_round_prompt(user, monster, state))
                return

        # 分支B：玩家观察成功后，依然选择普通的战术
        else:
            # 通过年年的话，给玩家一个风趣的提示，表明他们没有选择最优解。
            await bot.send(
                event,
                "年年愣了一下，又重新贴回你身边：“不用那道破绽吗？好吧，那就换个方向一起扑。”",
            )
            await asyncio.sleep(1) # 短暂的停顿，增加对话的节奏感。
            
            tactic = "强袭猛攻" if choice in {"1", "强袭猛攻"} else "稳固协防"
            active_parts = _active_turn_parts(state)
            counter_target = str(active_parts[0].get("name", "")) if active_parts and tactic == "强袭猛攻" else ""
            outcome = _resolve_tactical_state(
                str(monster_id), tactic, state,
                observation_success=False, target=counter_target,
            )
            bond_power = _turn_bond_power(user, state)
            monster_difficulty = max(1, int(state.get('combat_difficulty', monster['difficulty'])))
            exchange = _resolve_turn_exchange(
                str(monster_id), tactic, counter_target, state,
                bond_power=bond_power, difficulty=monster_difficulty,
                observation_success=False, tactical_outcome=outcome,
                combat_user=combat_user,
            )
            await bot.send(event, message="\n\n".join(
                text for text in (outcome.get("text", ""), exchange.get("text", "")) if text
            ))
            terminal_success = None
            if exchange.get("enemy_defeated"):
                terminal_success = True
            elif exchange.get("player_defeated"):
                terminal_success = False
            elif exchange.get("round_limit"):
                terminal_success = False
                state["round_limit_loss"] = True
                await bot.send(
                    event,
                    "🏁 裂隙已经开始合拢，敌人却还站着。年年咬住你的袖口往外拖："
                    "“没打倒就不算赢。先回去，本小姐不拿你的命赌最后一爪。”",
                )
            if terminal_success is not None:
                combat_monster = dict(monster)
                combat_monster["difficulty"] = monster_difficulty
                await _guarded_combat_resolution(
                    bot, event, user, combat_monster, floor_data,
                    1.0 if terminal_success else 0.0,
                    2.0 if tactic == "强袭猛攻" else 0.5,
                    state, bond_power,
                )
            else:
                state["step"] = "awaiting_tactical_round"
                _reopen_combat_resolution(state)
                _restart_combat_timer(bot, event, state)
                await exploration_matcher.reject(_tactical_round_prompt(user, monster, state))
                return
        await exploration_matcher.finish() # 无论如何，战斗结束后要结束交互。
        return

    # 步骤2: 处理战斗选择
    elif step == "awaiting_combat_choice":
        user = _restore_turn_inventory_snapshot(
            _restore_pending_analyzer_use(user, state), state
        )
        monster_id = state.get("monster_id")
        floor = state.get("floor")
        monster = MONSTERS[monster_id]
        floor_data = RIFT_FLOORS[floor]
        choice = player_input

        # 更新前挂起的单回合会话不再沿用“观察成功直接终结、失败立刻退场”。
        # 保留原战斗与背包快照，迁移到当前短回合流程，让玩家重新确认一个动作。
        if not state.get("turn_combat"):
            _initialize_turn_combat(user, monster, state)
        state["step"] = "awaiting_tactical_round"
        _reopen_combat_resolution(state)
        _restart_combat_timer(bot, event, state)
        await exploration_matcher.reject(
            "⚔️【战斗节奏已经接回】\n"
            "年年用爪尖划掉旧纸条上的一锤定音，贴到你身侧："
            "“刚才那一步不算浪费。现在看行动顺序，再决定这一拍怎么接喵！”\n\n"
            + _tactical_round_prompt(user, monster, state)
        )
        return

        standard_choices = {
            "1", "强袭猛攻", "2", "稳固协防", "3", "观察弱点"
        }
        flee_choices = {"4", "跑路", "烟雾弹", "丢出烟雾弹跑路！"}
        if choice in flee_choices and "烟雾弹" not in user.get("inventory", []):
            await exploration_matcher.reject(
                "年年翻遍小包，耳朵一下耷拉下来：“烟雾弹不在啦……先换一招，我挡着你！”"
            )
            return
        if choice not in standard_choices | flee_choices:
            await exploration_matcher.reject(
                "年年竖起耳朵：“笨蛋，回我 1、2、3；有烟雾弹的话，也可以选 4！”"
            )
            return

        canonical_tactic = _canonical_rift_tactic(choice)
        blocked_tactics = {
            value for value in (
                state.get("memory_blocked_tactic"),
                state.get("intent_blocked_tactic"),
            ) if value
        }
        if canonical_tactic and canonical_tactic in blocked_tactics:
            await exploration_matcher.reject(
                "🐾【这一步被盯住了】\n"
                "年年一爪按住你：“它正等着这招呢，换一个！”\n\n"
                + _combat_choice_prompt(user, monster, state)
            )
            return

        if not _begin_combat_resolution(state):
            await exploration_matcher.finish("刚才的战斗正在结算，请稍等一下喵。")
            return
        _cancel_combat_timer(user_id)
        _record_rift_tactic(user_id, user, choice)

        # 战术分析仪耐久度消耗
        # 只有有效且能够执行的战术才算真正使用过本轮分析结果。
        _consume_pending_analyzer_use(user, state)

        combat_user = _combat_effective_user(user, state)
        bond_power = calculate_bond_power(combat_user)

        # 地狱火附魔石 Buff 检查与应用
        hellfire_bonus = 0
        hellfire_msg = ""
        active_buffs = user.get('active_buffs', [])
        active_buffs_copy = list(active_buffs) # 创建副本以安全遍历
        current_time = time.time() # 在循环外获取一次当前时间，提高效率

        buff_to_remove = None
        for buff in active_buffs_copy:
            if isinstance(buff, dict) and buff.get("name") == "地狱火附魔":
                hellfire_bonus = buff.get("power_bonus", 0)
                hellfire_msg = (
                    "\n附魔石“轰”地吐出一圈赤红火焰，顺着你们交握的手缠上年年的爪尖。\n"
                    "她明明被烫得耳朵一抖，还是扬起下巴露出小虎牙："
                    "“这点温度正好给本小姐热爪！坏家伙，准备变成烤鱼……"
                    "不对，是准备挨揍吧！”\n"
                )
                buff_to_remove = buff
                break # Buff生效一次即可

        if buff_to_remove:
            active_buffs.remove(buff_to_remove)
            update_user_assets_hybrid(user_id, {'active_buffs': active_buffs})
            user['active_buffs'] = active_buffs # 同步内存中的user数据


        if hellfire_msg: # 如果有地狱火消息，说明buff生效了
                await bot.send(event, message=hellfire_msg)
                await asyncio.sleep(1)
                bond_power += hellfire_bonus # 将加成值正确地应用到本次战斗的羁绊之力上

        monster_difficulty = state.get('combat_difficulty', monster['difficulty'])

        combat_monster = monster.copy()
        combat_monster['difficulty'] = monster_difficulty

        base_success_chance = (
            0.6 * (bond_power / monster_difficulty)
            + float(state.get("strategy_success_bonus", 0.0))
        )
        strategy_penalty = float(
            state.get("strategy_penalty_multiplier", 1.0)
        )
        
        if choice in ["1", "强袭猛攻"]:
            final_chance = base_success_chance + 0.25
            penalty_multiplier = 2.0 * strategy_penalty
            await _guarded_combat_resolution(bot, event, user, combat_monster, floor_data, final_chance, penalty_multiplier, state, bond_power)
        elif choice in ["2", "稳固协防"]:
            final_chance = base_success_chance - 0.1
            penalty_multiplier = 0.5 * strategy_penalty # 惩罚减半

            # 检查玩家是否装备了“星辰壁垒胸甲”或其附魔版
            equipped_armor = combat_user.get('nian_equipment', {}).get('armor')
            if equipped_armor == "星辰壁垒胸甲 (镜反)":
                final_chance += 0.2 # 提升20%成功率
                await bot.send(event, message="【星辰壁垒胸甲 (镜反)】表面的无暇倒影折射了敌人的恶意！你们的防御不仅无懈可击，甚至让敌人感到了棘手！")
                await asyncio.sleep(1)
            elif equipped_armor == "星辰壁垒胸甲":
                final_chance += 0.1 # 提升10%成功率，精准抵消掉该战术的-0.1惩罚
                await bot.send(event, message="【星辰壁垒胸甲】散发出守护的光辉，你们的防御阵势变得更加稳固！")
                await asyncio.sleep(1)

            await _guarded_combat_resolution(bot, event, user, combat_monster, floor_data, final_chance, penalty_multiplier, state, bond_power)
        elif choice in ["3", "观察弱点"]:
            await bot.send(event, message="你和年年屏息凝神，仔细地观察着眼前的敌人...")
            await asyncio.sleep(2)

            # 1. 计算与实力差挂钩的观察成功率
            observation_chance = 0.4 * (bond_power / monster_difficulty)
            # 检查玩家是否装备了“真理之眼”或其附魔版，如果装备，则增加成功率
            bonus_chance = 0
            equipped_charm = combat_user.get('nian_equipment', {}).get('charm')
            if equipped_charm == "真理之眼 (全知)":
                bonus_chance = 0.25 # 增加25%基础成功率
                await bot.send(event, message="【真理之眼 (全知)】的无暇镜面映照出了一切虚妄！敌人的所有动作乃至思想，在你们眼中都无所遁形！")
                await asyncio.sleep(1)
            elif equipped_charm == "真理之眼":
                bonus_chance = 0.15 # 增加15%基础成功率
                await bot.send(event, message="【真理之眼】散发出看破虚妄的光芒，敌人的动作在你眼中变得无比清晰！")
                await asyncio.sleep(1)

            # 将加成后的几率限制在 5% 到 80%（无加成）或 95%（有加成）之间
            observation_chance = max(0.05, min(0.8 + bonus_chance, observation_chance + bonus_chance))

            # 2. 检查怪物是否拥有特殊机制
            monster_mechanic = TACTICAL_COUNTERS.get(str(monster_id)) or monster.get(
                "mechanic"
            )

            # 3. 根据“观察”结果和“有无机制”进入不同分支
            if random.random() < observation_chance:
                # 观察成功
                state["insight_from_observation"] = True
                state["mechanic_insight_triggered"] = True
                first_reward_text, first_achievements = _claim_first_observation_rewards(
                    user_id, str(monster_id), user
                )
                for achievement_name in first_achievements:
                    await grant_achievement(
                        bot, event, user_id, achievement_name
                    )
                if first_achievements:
                    user["fish_count"] = get_or_create_user(user_id).get(
                        "fish_count", user.get("fish_count", 0)
                    )
                if monster_mechanic:
                    state["step"] = "awaiting_counter_tactic"
                    state["mechanic_data"] = monster_mechanic

                    observation_text = monster_mechanic["observation_text"]
                    counter_tactic_name = monster_mechanic["counter_tactic_name"]
                    
                    prompt = (
                        f"{observation_text}\n\n"
                        f"{first_reward_text + chr(10) + chr(10) if first_reward_text else ''}"
                        "1. 强袭猛攻\n"
                        "2. 稳固协防\n"
                        f"4. 【{counter_tactic_name}】\n\n"
                        "年年扣住你的手腕，眼睛亮晶晶的："
                        "“抓到啦。笨蛋，这次跟着我扑！”"
                    )

                    # 使用 reject 发送新选项，并等待玩家做出新的选择
                    _reopen_combat_resolution(state)
                    _restart_combat_timer(bot, event, state)
                    await exploration_matcher.reject(prompt)

                else:
                    # 分支B: 怪物没有特殊机制，则沿用旧版的“观察成功后威力大增”逻辑
                    await bot.send(event, message="“就是现在！我找到它的破绽啦！”年年耳朵一竖，眼中闪过一丝狡黠的光芒！")
                
                # 将羁绊之力临时提升100%进行最终一击
                boosted_bond_power = int(bond_power * 2.0)
                
                final_chance = 0.6 * (boosted_bond_power / monster_difficulty)
                
                await bot.send(
                    event,
                    message=(
                        "你的心跳与年年的呼吸在这一刻撞到了一起。"
                        "金色尾影骤然铺满整片裂隙，她借着你的手臂高高跃起："
                        "“就是现在！这可是本小姐只和你一起用的——会心一爪！”"
                    ),
                )
                await asyncio.sleep(1.5)
                await _guarded_combat_resolution(bot, event, user, combat_monster, floor_data, final_chance, 1.0, state, boosted_bond_power)
            else:
                # 3. 观察失败：触发严厉的惩罚事件，战斗结束
                _cancel_combat_timer(user_id)
                
                # 惩罚1：损失体力
                strategy_penalty = float(
                    state.get("strategy_penalty_multiplier", 1.0)
                )
                starry_shelter_active = _starry_shelter_activated(user, state)
                omen_guard_date = date.today().isoformat()
                omen_guard_active = bool(
                    not starry_shelter_active
                    and state.get("omen_active")
                    and user.get("omen_active_inscription") == "余火刻痕"
                    and user.get("omen_shelter_date") != omen_guard_date
                )
                stamina_loss = 0 if starry_shelter_active else max(
                    1, int(round((STAMINA_COST / 2) * strategy_penalty))
                )
                new_stamina = max(0, user.get('current_stamina', 0) - stamina_loss)
                
                # 惩罚2：损失好感度
                favor_loss = 0 if starry_shelter_active else max(
                    1,
                    int(round(
                        random.randint(10, 20)
                        * strategy_penalty
                        * (0.5 if omen_guard_active else 1.0)
                    )),
                )
                new_favor = user.get('favorability', 0) - favor_loss
                
                base_inventory = list(
                    state.get(
                        "settlement_base_inventory", user.get("inventory", [])
                    )
                )
                final_update_payload = {
                    'current_stamina': new_stamina,
                    'favorability': new_favor,
                    'rift_health': (
                        int((state.get("turn_combat") or {}).get(
                            "persistent_hp_start", user.get("rift_health", DAILY_RIFT_HEALTH)
                        ))
                        if starry_shelter_active else 0
                    ),
                    'item_durability': user.get('item_durability', {}),
                }
                if omen_guard_active:
                    final_update_payload["omen_shelter_date"] = omen_guard_date
                if user.get("inventory", []) != base_inventory:
                    final_update_payload["inventory"] = user.get("inventory", [])

                try:
                    settle_rift_exploration_loss(
                        user_id,
                        final_update_payload,
                        base_inventory=base_inventory,
                        base_item_durability=state.get(
                            "settlement_base_item_durability"
                        ),
                        danger_increase=0,
                        settlement_key=state["stamina_settlement_key"],
                    )
                except Exception:
                    traceback.print_exc()
                    refund_rift_exploration_stamina(
                        user_id,
                        settlement_key=state["stamina_settlement_key"],
                        amount=STAMINA_COST,
                    )
                    await exploration_matcher.finish(
                        "退路忽然被另一阵裂隙风挤歪了。年年赶紧把你拖回入口，又逐一检查了行囊。\n\n"
                        "⚠️ 本次没有损失装备耐久与战利品\n\n"
                        "⚡ 入场体力已经退回\n\n"
                        "年年把最后一个袋扣按紧，尾巴重新勾住你的手腕：“都在，一样没少。再试一次，这回跟紧本小姐喵！”"
                    )
                    return
                state["combat_settled"] = True
                await _notify_committed_analyzer_use(bot, event, state)
                _record_inventory_delta(
                    base_inventory, list(user.get("inventory", []))
                )
                if omen_guard_active:
                    try:
                        await grant_achievement(
                            bot, event, user_id, "余火没有熄灭"
                        )
                    except Exception as error:
                        print(f"[探索成就补发警告] 余火没有熄灭: {error}")

                user['current_stamina'] = new_stamina
                user['favorability'] = new_favor
                user['rift_health'] = final_update_payload['rift_health']

                await bot.send(event, message=(
                      "“可恶...这家伙完全没有破绽...”年年懊恼地咂了下嘴。你们因为过于专注而露出了巨大的空隙，被敌人抓住了机会，发动了猛烈的反击！年年为了保护你，被结结实实地打中了一下！\n\n"
                      f"【观察失败】你们被迫撤退！\n"
                      + (
                          "\n🌌【星穹守护】星泪亮了一下，本次战败惩罚全部免除。"
                          if starry_shelter_active else
                          f" - 因承受反击，额外损失了 {stamina_loss} 点体力。\n"
                          f" - 年年因为战术失败有些委屈，好感度降低了 {favor_loss} 点。"
                      )
                      + (
                          "\n护符里的余火替你们拦住了一半散乱的心绪。"
                          "年年把暗下去的刻痕握进掌心："
                          "“今天只护这一次。下一步要更认真地跟着我。”"
                          if omen_guard_active else ""
                      )
                ))
                await exploration_matcher.finish()

        elif choice in ["4", "跑路", "烟雾弹", "丢出烟雾弹跑路！"]:
            await _flee_from_combat(bot, event, user, exploration_matcher, state)
            return

        else:
            await exploration_matcher.reject("“没有这个战术选项啦！快点决定，不然敌人要攻过来了！”\n（请输入 1, 2, 3或 4）")
            return
            
        await exploration_matcher.finish() # 战斗结束后，结束交互
        return

    # 步骤2: 处理层数选择 (后续输入)
    elif step == "awaiting_floor_choice":
        if not player_input.isdigit():
            await exploration_matcher.reject("“要用数字告诉我层数哦！”年年歪了歪头。")
            return
        
        # 调用公共函数执行探索
        await _perform_exploration(int(player_input), bot, event, user, state, exploration_matcher)
        await exploration_matcher.reject() # 如果是走到了战斗/事件分支，必须挂起等待后续选择
        return


@log_item_stats
async def _resolve_combat(bot: Bot, event: GroupMessageEvent, user: dict, monster: dict, floor_data: dict, success_chance: float, penalty_multiplier: float, state: T_State, bond_power: int): 
    """
    增根据最终成功率结算战斗，并处理胜负逻辑。
    """
    user_id = user['id']
    _cancel_combat_timer(user_id)

    exploring_floor = state.get("floor")
    floor = floor_data.get('name') 
    monster_difficulty = monster['difficulty']
    combat_user = _combat_effective_user(user, state)
    boss_rematch = bool(state.get("boss_rematch"))
    if boss_rematch:
        # 旧路已经支付体力与开门材料；失败不再叠加普通探索的资产惩罚。
        penalty_multiplier = 0.0

    # 预先计算出文本中需要的纯概率数字，并与实际装备加成保持一致。
    # 没有本场失效装备时，等价于 rift_equipment_success_bonus(user)。
    displayed_success_chance = success_chance + rift_equipment_success_bonus(combat_user)
    if bond_power > monster_difficulty * 1.5:
        final_chance_percent = int(max(0.05, min(1.0, displayed_success_chance)) * 100)
    elif bond_power > monster_difficulty:
        final_chance_percent = int(max(0.05, min(0.95, displayed_success_chance)) * 100)
    else:
        final_chance_percent = int(max(0.05, min(1.0, displayed_success_chance)) * 100)

    # 完整回合战斗已经由生命、部位与阶段给出唯一胜负；只有快速战斗
    # 继续沿用旧系统的一回合概率判定与 5% 失手。
    authoritative_result = (
        bool(success_chance >= 1.0)
        if state.get("turn_combat") and not state.get("quick_resolution")
        else None
    )
    is_win, override_text, victory_sword_procced, rahmu_core_procced, insight_triggered = resolve_combat_core(
        combat_user,
        monster_difficulty,
        bond_power,
        success_chance,
        authoritative_result=authoritative_result,
        one_round_fumble_cap=bool(state.get("quick_resolution")),
    )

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
        base_inventory = list(
            state.get('settlement_base_inventory', user.get('inventory', []))
        )
        inventory = list(user.get('inventory', []))
        monster_id = state.get("monster_id")

        # 使用提取出的公共函数处理宝箱怪看破
        # 唯一合法来源：玩家主动选择“观察弱点”且观察成功。
        mechanic_insight = bool(state.get("insight_from_observation"))
        special_drop_insight = mechanic_insight
        inventory, override_text, mimic_loots = _handle_mimic_insight_drop(
            monster_id, special_drop_insight, inventory, override_text, record_stats=False
        )

        first_reward_candidates = {}
        if monster_id == "glitched_mimic" and mechanic_insight:
            first_reward_candidates["first_insight_special_claimed"] = 5000
            first_reward_candidates["first_mimic_coin_claimed"] = 2000
        if monster_id == "the_collector" and mechanic_insight:
            post_achievements.append("反将一军")
            first_reward_candidates["first_collector_insight_claimed"] = 3000

        if monster_id == "doppelganger" and mechanic_insight:
            post_achievements.append("直视真我")
            first_reward_candidates["first_doppelganger_insight_claimed"] = 3000
        if monster_id == "chrono_wasp" and mechanic_insight:
            post_achievements.append("踩住一息")
            first_reward_candidates["first_chrono_insight_claimed"] = 800
        if monster_id == "origami_dragon" and mechanic_insight:
            post_achievements.append("折痕里的真心")
            first_reward_candidates["first_origami_insight_claimed"] = 600
        if monster_id == "echoing_nightmare" and mechanic_insight:
            first_reward_candidates["first_echoing_nightmare_insight_claimed"] = 400
        if monster_id == "grief_harvester" and mechanic_insight:
            first_reward_candidates["first_grief_harvester_insight_claimed"] = 650
        if monster_id == "crystalline_cactoid" and mechanic_insight:
            first_reward_candidates["first_crystalline_cactoid_insight_claimed"] = 800
        if monster_id == "obsidian_golem" and mechanic_insight:
            first_reward_candidates["first_obsidian_golem_insight_claimed"] = 1000
        if monster_id == "voracious_archive" and mechanic_insight:
            first_reward_candidates["first_voracious_archive_insight_claimed"] = 1250
        if monster_id == "starforged_guardian" and mechanic_insight:
            first_reward_candidates["first_starforged_guardian_insight_claimed"] = 1350
        if monster_id == "paradox_engine" and mechanic_insight:
            first_reward_candidates["first_paradox_engine_insight_claimed"] = 1400

        win_text = (override_text or "") + _tactical_victory_text(
            str(monster_id), state, monster["flavor_text"]["win"]
        )
        
        reward_multiplier = state.get('reward_multiplier', 1.0)
        
        # 如果誓约胜利之剑触发，则奖励倍率翻倍
        if victory_sword_procced:
            reward_multiplier *= 2
# 如果拉赫姆核心触发，奖励提升至3倍
        if rahmu_core_procced:
            reward_multiplier *= 3

        fragments_gain = (
            0 if boss_rematch
            else random.randint(floor_data['min_fragments'], floor_data['max_fragments'])
        )
        time_law_multiplier = rift_reward_multiplier(base_inventory)
        home_multiplier = float(
            home_set_bonuses(user.get("housing", {}))["rift_fragment_multiplier"]
        )
        if active_stargazing_effect(
            user.get("housing", {}), "rift_fragments"
        ):
            home_multiplier *= 1.05
        fragments_gain = int(
            fragments_gain
            * reward_multiplier
            * time_law_multiplier
            * home_multiplier
        )

        loot_text = (
            "\n\n年年蹲到熄灭的旧路旁，拨开落灰的战利品："
            "“首领倒下啦，一件都不许漏数喵！”\n\n"
            "📊【带回来的东西】\n"
            if boss_rematch else
            "\n\n年年蹲到战利品旁，尾巴尖挨个点过去："
            "“都在这儿啦，本小姐才不会少数一枚！”\n\n"
            "📊【带回来的东西】\n"
        )
        loots = [] if boss_rematch else [f" - 裂隙碎片 x{fragments_gain}"]

        loots.extend(mimic_loots)

        omen_loot_multiplier = max(
            1, int(state.get("omen_standard_loot_multiplier", 1))
        )
        if not boss_rematch:
            inventory, generated_loots = _generate_standard_loot(
                monster,
                inventory,
                record_stats=False,
                quantity_multiplier=omen_loot_multiplier,
            )
            loots.extend(generated_loots)

        if str(monster_id) == "starforged_guardian" and not state.get("quick_resolution"):
            stars = max(0, int(dict(state.get("tactical_state") or {}).get("stars", 0)))
            if stars >= 2:
                star_quantity = 2 if stars >= 3 else 1
                state.setdefault("directed_part_rewards", []).extend(
                    ["守住的残星微光"] * star_quantity
                )

        # 定向目标收获只来自手动处理；快速解决会在进入原结算前清空它。
        directed_rewards = Counter(
            str(item) for item in state.get("directed_part_rewards", [])
            if str(item)
        )
        if not state.get("quick_resolution"):
            for item_name, quantity in directed_rewards.items():
                inventory.extend([item_name] * quantity)
                loots.append(f" - {item_name} x{quantity}（定向目标收获）")

        blueprint_dropped = False
        if not boss_rematch and _should_drop_tactical_analyzer_blueprint(
            user, inventory, int(exploring_floor or 0)
        ):
            inventory.append(TACTICAL_ANALYZER_BLUEPRINT_ITEM)
            loots.append(f" - {TACTICAL_ANALYZER_BLUEPRINT_ITEM} x1")
            blueprint_dropped = True

        omen_encounter = state.get("omen_encounter", {})
        if state.get("omen_active") and isinstance(omen_encounter, dict):
            defeated_monster_id = omen_encounter.get(
                "defeated_monster_id"
            )
            if (
                omen_encounter.get("carry_defeated_loot")
                and defeated_monster_id in MONSTERS
            ):
                inventory, defeated_loots = _generate_standard_loot(
                    MONSTERS[defeated_monster_id],
                    inventory,
                    record_stats=False,
                    quantity_multiplier=int(OMEN_REWARD_MULTIPLIER),
                )
                loots.extend(
                    f"{line}（从争斗残骸中夺回）"
                    for line in defeated_loots
                )
            for item_name, quantity in dict(
                omen_encounter.get("side_loot", {})
            ).items():
                final_quantity = max(0, int(quantity)) * int(
                    OMEN_REWARD_MULTIPLIER
                )
                if final_quantity <= 0:
                    continue
                inventory.extend([str(item_name)] * final_quantity)
                loots.append(
                    f" - {item_name} x{final_quantity}（从混乱中捡回）"
                )
            omen_ember_gain = max(
                0, int(state.get("omen_ember_reward", 0))
            )
            if omen_ember_gain:
                loots.append(f" - 逢魔之烬 x{omen_ember_gain}")
            rivalry_result = str(
                omen_encounter.get("rivalry_result", "")
            )
            original_omen_difficulty = int(
                MONSTERS.get(monster_id, {}).get("difficulty", 0)
            )
            if (
                rivalry_result in {"heavy", "pyrrhic"}
                and original_omen_difficulty >= 400
            ):
                post_achievements.append("坐收渔翁之利")
            if (
                rivalry_result == "full_kill"
                and original_omen_difficulty >= 400
            ):
                post_achievements.append("虎口夺食")
            omen_kind = str(omen_encounter.get("kind", ""))
            trigger_source = str(
                omen_encounter.get("trigger_source", "")
            )
            active_inscription = str(
                user.get("omen_active_inscription", "")
            )
            post_achievements.append("黄昏也要回家")
            if omen_kind == "pack":
                post_achievements.append("一群也拦不住")
            if omen_kind == "alliance":
                post_achievements.append("临时结盟也没用")
            if state.get("power_surge_triggered"):
                post_achievements.append("黑风之上")
            if trigger_source in {
                "artisan_forge_heat",
                "artisan_high_tier_upgrade",
                "artisan_high_tier_forge",
            }:
                post_achievements.append("炉火照见的路")
            if omen_kind == "pack" and active_inscription == "断群刻痕":
                post_achievements.append("从中间拆开")
            if omen_kind == "rivalry" and active_inscription == "观伤刻痕":
                post_achievements.append("伤口不会撒谎")
        else:
            omen_ember_gain = 0
        
        if boss_rematch and not loots:
            loots.append(" - 本次没有成功处理首领的外侧目标")
        loot_text += "\n".join(loots)
        if blueprint_dropped:
            loot_text += (
                "\n\n年年从碎光里抽出一卷旧图纸。纸上的红线追着她的爪尖挪动，"
                "镜片旁还留着被火燎过的记号。\n\n"
                f"📜【{TACTICAL_ANALYZER_BLUEPRINT_ITEM}】\n\n"
                "她立刻卷好塞进你怀里："
                "“这个给辛德看！别折，折坏了……我就拿你的小鱼干当压纸费。”"
            )

        if reward_multiplier > 1.0 and not boss_rematch:
# 根据不同情况显示不同的奖励提升文本
            if rahmu_core_procced:
                loot_text += "\n\n(终焉之力将周围的混沌一并吞噬，你获得了海量的裂隙碎片！)"
            elif victory_sword_procced:
                loot_text += "\n\n(誓约带来了胜利，你的基础碎片奖励翻倍了！)"
            else: # 原有的能量激增文本
                loot_text += "\n\n(由于你战胜了被混沌能量强化的敌人，奖励大幅提升！)"
        if state.get("omen_active"):
            loot_text += (
                "\n\n年年蹲在战利品旁，把每一份能量和材料都认真分成两摞，"
                "又偷偷把更亮的那摞往你这边推了推："
                "“逢魔之刻答应的双份，一点都没少。哼，本小姐数东西可准了！”"
            )
        if time_law_multiplier > 1.0 and not boss_rematch:
            bonus_percent = int(round((time_law_multiplier - 1.0) * 100))
            loot_text += (
                f"\n\n【星轨折跃】把散落在相邻空间的裂隙碎片也牵引了回来，"
                f"本次基础碎片额外提高 {bonus_percent}%。"
            )

        danger_reduction = (
            0 if boss_rematch
            else (1 + (exploring_floor / 4) if exploring_floor else 0)
        )
        current_danger = get_or_set_rift_danger_data().get('danger_level', 0)
        if exploring_floor and not boss_rematch:
            loot_text += "\n\n(你的胜利净化了这片区域的混沌，世界的危险度略微降低了！)"

        current_max_floor = user.get('rift_floor', 0)
        exploring_floor = state.get("floor") 
        injury_gain = (
            0
            if boss_rematch or state.get("quick_resolution")
            else _victory_injury_gain(state)
        )
        injury_after = _rift_injury_after(user, injury_gain)
        try:
            settlement = settle_rift_exploration_combat(
                user_id,
                base_inventory=base_inventory,
                final_inventory=inventory,
                fragment_gain=fragments_gain,
                item_durability=user.get('item_durability', {}),
                base_item_durability=state.get(
                    "settlement_base_item_durability"
                ),
                exploring_floor=(0 if boss_rematch else (exploring_floor or 0)),
                first_reward_candidates=first_reward_candidates,
                danger_reduction=danger_reduction,
                bestiary_monster_ids=_bestiary_monsters_for_combat_victory(
                    state
                ),
                bestiary_rewards=RIFT_BESTIARY_REWARDS,
                bestiary_milestone_rewards=RIFT_BESTIARY_MILESTONE_REWARDS,
                bestiary_milestone_titles=RIFT_BESTIARY_MILESTONE_TITLES,
                omen_ember_gain=omen_ember_gain,
                monster_id=(
                    None if state.get("quick_resolution")
                    else str(state.get("monster_id", "")) or None
                ),
                combat_summary=(
                    None if state.get("quick_resolution")
                    else _combat_telemetry_summary(state, "win")
                ),
                rift_injury_after=injury_after,
                settlement_key=state["stamina_settlement_key"],
            )
        except ValueError:
            refund_rift_exploration_stamina(
                user_id,
                settlement_key=state["stamina_settlement_key"],
                amount=STAMINA_COST,
            )
            await bot.send(
                event,
                message=(
                    "年年扑到战利品旁时，那团光已经“啵”地缩回裂缝里。"
                    "她立刻把你的背包翻开检查，又把刚花的体力推回你怀里："
                    "“哼，一样都没多拿，这趟也不算数！"
                    "重新牵好本小姐，再去把它抓回来。”"
                ),
            )
            return

        state["combat_settled"] = True
        user["rift_injury"] = int(settlement.get("rift_injury", injury_after))
        loot_text += (
            f"\n\n🩹 伤势 +{injury_gain}｜"
            f"当前 {user['rift_injury']} / {MAX_RIFT_INJURY}"
        )
        await _notify_committed_analyzer_use(bot, event, state)
        research_text = _commit_battle_research(user_id, state, "win")
        if research_text:
            loot_text += "\n\n" + research_text
        equipment_summary = _equipment_trigger_summary(state)
        if equipment_summary:
            loot_text += "\n\n" + equipment_summary
        print(f"[裂隙溢出系统] 玩家 {user_id} 在第 {exploring_floor} 层战斗胜利，世界危险等级降低了 {danger_reduction:.2f} 点，从 {current_danger:.2f} -> {settlement['danger_level']:.2f}。")
        _record_inventory_delta(base_inventory, inventory)
        if omen_ember_gain:
            produce_item("逢魔之烬", omen_ember_gain)
            loot_text += (
                "\n\n年年把刚落下的暗红余火一枚枚拢进小布袋，"
                f"又贴着袋口数了一遍：“这次收好 {omen_ember_gain} 枚，"
                f"现在一共有 {settlement['omen_embers']} 枚。哼，才不会少给你！”"
            )
        if settlement['bonus_fish']:
            produce_item("小鱼干", settlement['bonus_fish'])
        if settlement.get("bestiary_bonus_fragments"):
            produce_item(
                "裂隙碎片", settlement["bestiary_bonus_fragments"]
            )
        bestiary_notice = "\n\n".join(filter(None, [
            format_bestiary_first_reward_notice(
                settlement.get("bestiary_first_rewards", [])
            ),
            format_bestiary_milestone_notice(
                settlement.get("bestiary_claimed_milestones", [])
            ),
        ]))
        if bestiary_notice:
            loot_text += "\n\n" + bestiary_notice

        # 牧场只接住已经完成的战斗结果；原掉落、体力、首通与危险度
        # 结算全部成功后，才留下一个不会反向影响战斗的短时收容窗口。
        capture_trace = {"catchable": False}
        if not boss_rematch:
            try:
                capture_trace = record_rift_capture_opportunity(
                    user_id, str(monster_id), int(exploring_floor or 0)
                )
            except Exception as error:
                print(
                    "[裂隙牧场] 记录收容气息失败，不影响原战斗结算: "
                    f"{type(error).__name__}: {error}"
                )
        if capture_trace.get("catchable"):
            if capture_trace.get("ranch_open"):
                loot_text += (
                    "\n\n年年的耳朵忽然朝倒下的造物转了半圈。"
                    "她从碎光里拎起一缕还没散掉的气息，飞快塞进小玻璃瓶：\n"
                    "“先别走！这家伙的形状还稳得住。"
                    "收容匣带在身上的话，快把【裂隙收容】那块木牌翻过来。"
                    "本小姐的小怀表只替你留半个小时，过时可不等人！”"
                )
            else:
                loot_text += (
                    "\n\n年年蹲在那团没有立刻消散的轮廓旁，"
                    "用爪尖小心戳了一下，又若无其事地收回手：\n"
                    "“它和别的影子不太一样……也许后山那间废棚能关得住。"
                    "那间废棚的门要是肯开，也许真能把这种气息留下来。"
                    "才、才不是我想把奇怪东西捡回家！”"
                )

        claimed = set(settlement['claimed_first_rewards'])
        first_blood_msg, first_reward_achievements = (
            _first_observation_reward_messages(claimed)
        )
        post_achievements.extend(first_reward_achievements)
        if first_blood_msg:
            win_text = "\n\n".join(first_blood_msg) + "\n\n" + win_text

        if not boss_rematch and exploring_floor > current_max_floor:
            loot_text += f"\n\n【极限突破】你们成功征服了第 {exploring_floor} 层！现在可以挑战更深处了！"

            floor_achievements = {
                10: "初入深渊", 18: "溯源的羁绊", 20: "法则洞悉者",
                30: "斩断虚妄", 40: "终末的抗争者", 50: "故事的执笔人",
            }
            if exploring_floor in floor_achievements:
                post_achievements.append(floor_achievements[exploring_floor])

        for achievement_name in dict.fromkeys(post_achievements):
            try:
                await grant_achievement(bot, event, user_id, achievement_name)
            except Exception as error:
                print(f"[探索成就补发警告] {achievement_name}: {error}")

        await bot.send(event, message=win_text + loot_text)
    else:
        # 失败
        lose_text = (override_text or "") + _tactical_defeat_text(
            str(state.get("monster_id", "")), monster["flavor_text"]["lose"]
        )
        starry_shelter_active = _starry_shelter_activated(user, state)
        if starry_shelter_active:
            penalty_multiplier = 0.0

        monster_id = state.get("monster_id")
        base_inventory = list(
            state.get('settlement_base_inventory', user.get('inventory', []))
        )
        omen_guard_date = date.today().isoformat()
        omen_guard_active = bool(
            not starry_shelter_active
            and state.get("omen_active")
            and user.get("omen_active_inscription") == "余火刻痕"
            and user.get("omen_shelter_date") != omen_guard_date
        )
        omen_secondary_loss_multiplier = 0.5 if omen_guard_active else 1.0
        collector_theft = None
        if (
            not starry_shelter_active
            and monster_id == "glitched_mimic"
            and state.get("mimic_bite_risk")
            and base_inventory
        ):
            inventory = list(base_inventory)
            swallowed_item = random.choice(inventory)
            inventory.remove(swallowed_item)
            user["inventory"] = inventory
            lose_text += (
                f"\n\n箱盖在退路上猛地一合，把【{swallowed_item}】咽了下去。"
                "年年扑过去只捞到一缕黑烟，抱着你的背包气得耳朵直抖："
                "“都怪那张破嘴！下次先盯住第三枚铰链，别再把东西送到它嘴边喵！”"
            )
        if (
            not starry_shelter_active
            and monster_id == "the_collector"
            and not state.get("insight_from_observation")
            and random.random() < float(state.get("collector_theft_chance", 1.0))
        ):
            inventory, lose_text, stolen_item = _handle_collector_steal(
                list(base_inventory), lose_text, record_stats=False
            )
            user['inventory'] = inventory
            if stolen_item:
                records, collector_theft = append_collector_record(
                    user.get("collector_stolen_items", []),
                    stolen_item,
                    floor=exploring_floor or 7,
                )
                user["collector_stolen_items"] = records
                cost = collector_theft["cost"]
                lose_text += (
                    "\n\n📍 收藏室会在 30 分钟后消失"
                    f"\n📊 /追回藏品｜暗影晶体×{cost['items']['暗影晶体']}"
                    f"｜裂隙碎片×{cost['rift_fragments']}"
                    "\n\n年年抓紧你的袖口：“现在追，还能把它抢回来喵！”"
                )
        elif monster_id == "the_collector" and not starry_shelter_active:
            if state.get("insight_from_observation"):
                lose_text += (
                    "\n\n那只偷窃影手刚碰到背包，就被年年踩在爪下。"
                    "她护着小鱼干袋退到你身边：“看破了还想偷？做梦。”"
                )
            else:
                lose_text += (
                    "\n\n收藏家的手刚碰到背包扣，就被年年一尾巴抽开。"
                    "她摸了摸袋口：“这次没少东西。哼，算它跑得快喵！”"
                )

    # 结合人设给出直观的战术交互反馈
        if starry_shelter_active:
            lose_text += "\n\n🌌【星穹守护】星泪亮了一下，本次战败惩罚全部免除。"
        elif boss_rematch:
            lose_text += (
                "\n\n旧路在身后迅速合拢。年年落地后先把你从头到脚摸了一遍，"
                "确认没有新的伤口，才气呼呼地甩了甩尾巴："
            "“炉火和体力追不回来啦，但背包里的东西一件都没再丢。下次把选中的目标处理掉再走喵！”"
            )
        elif penalty_multiplier > 1.0:
            lose_text += (
                "\n\n年年落地时踉跄了一下，立刻又把你挡到身后。"
                "她忍着眼眶里的水光凶你：“扑得太深啦！先退，伤口回去再算。”"
            )
        elif penalty_multiplier < 1.0:
            lose_text += (
                "\n\n年年的尾巴早早绕住你的腰，把最重的一下卸到旁边。"
                "她确认你还能站稳，才小声哼道：“没赢而已，要紧的地方都护住了。”"
            )

        injury_before = max(0, min(100, int(user.get("rift_injury", 0))))
        if starry_shelter_active or boss_rematch:
            injury_gain = 0
        elif state.get("quick_resolution"):
            injury_gain = 20
        else:
            injury_gain = 30
        injury_after = _rift_injury_after(user, injury_gain)
        user["rift_injury"] = injury_after
        if starry_shelter_active:
            punishment_text = ["星穹守护免除了本次战败的全部惩罚"]
        elif boss_rematch:
            punishment_text = ["本次复战没有增加伤势"]
        else:
            punishment_text = [
                f"伤势 +{injury_gain}（{injury_before} → {injury_after}）"
            ]

        # 失败惩罚应用倍率
        stamina_loss = int(STAMINA_COST / 2 * penalty_multiplier)
        user['current_stamina'] = max(0, user.get('current_stamina', 0) - stamina_loss)
        if stamina_loss:
            punishment_text.append(f"额外损失了 {stamina_loss} 点体力")

        fragment_loss = int(
            random.randint(
                int(floor_data['min_fragments'] * 0.25),
                int(floor_data['min_fragments'] * 0.5),
            )
            * penalty_multiplier
            * omen_secondary_loss_multiplier
        )
        user['rift_fragments'] = max(0, user.get('rift_fragments', 0) - fragment_loss)
        if fragment_loss:
            punishment_text.append(f"遗落了 {fragment_loss} 颗裂隙碎片")

        favor_loss = int(
            random.randint(17, 35)
            * penalty_multiplier
            * omen_secondary_loss_multiplier
        )
        user['favorability'] = user.get('favorability', 0) - favor_loss
        if favor_loss:
            punishment_text.append(f"好感度减少 {favor_loss} 点")

        if (
            authoritative_result is None
            and "战术分析仪" in user.get("inventory", [])
        ):
            lose_text += (
                f"\n\n📊 年年低头核对了一遍刚才的路线："
                f"“这一扑有 {final_chance_percent}% 的把握，可还是踩空了……”"
            )

        fish_loss = 0
        if starry_shelter_active:
            pass
        elif boss_rematch:
            lose_text += "\n年年把沾灰的战利品袋重新系好，没有因为这次撤退扣掉好感。"
        elif override_text:
            lose_text += (
                "\n年年拍掉你身上的灰，气呼呼地护住尾巴："
                f"“差点踩到本小姐啦……算了，先看看伤口喵。”（好感度 -{favor_loss}）"
            )
        else:
            if penalty_multiplier == 0.5:
                lose_text += (
                    f"\n年年拍掉你身上的灰：“没赢就没赢，先回去处理伤口喵。”"
                    f"（好感度 -{favor_loss}）"
                )
            else:
                lose_text += (
                    f"\n年年抓紧你的手，耳朵一直压着：“先回去。伤口比输赢重要喵。”"
                    f"（好感度 -{favor_loss}）"
                )

            current_fish = user.get('fish_count', 0)
            fish_loss = int(
                current_fish
                * random.uniform(0.1, 0.2)
                * penalty_multiplier
                * omen_secondary_loss_multiplier
            )
            if fish_loss > 0:
                new_fish = max(0, current_fish - fish_loss)
                user['fish_count'] = new_fish 
                punishment_text.append(f"掉了一大袋装着 {fish_loss} 条小鱼干的袋子")


            
    # 选择了稳固协防(0.5倍)，则免除极端的战斗Debuff
            if penalty_multiplier >= 1.0:
                active_buffs = user.get('active_buffs', [])
                debuff = {
                    "name": "心神不宁", "power_bonus": -20, "duration": 900, "expires_at": time.time() + 900
                }
                active_buffs.append(debuff)
                user['active_buffs'] = active_buffs 
                punishment_text.append("心神不宁：15 分钟内羁绊之力 -20")
                lose_text += (
                    "\n年年的耳朵一直压着，直到牵住你的手才慢慢松开："
                    "“先缓一会儿。本小姐没松手，你也不许乱想。”"
                )

        # 战斗失败，大幅增加世界危险等级
        danger_increase = (
            0 if boss_rematch or starry_shelter_active
            else (5 + exploring_floor if exploring_floor else 0)
        )
        current_danger = get_or_set_rift_danger_data().get('danger_level', 0)
        if exploring_floor and not boss_rematch and not starry_shelter_active:
            lose_text += "\n你们的败退让裂隙的混沌气息进一步扩散，世界的危险度因此增加了！"

        final_update_payload = {
            'current_stamina': user['current_stamina'],
            'rift_fragments': user['rift_fragments'],
            'favorability': user['favorability'],
            'fish_count': user.get('fish_count', 0),
            'rift_injury': user['rift_injury'],
            'active_buffs': user.get('active_buffs', []),
            'item_durability': user.get('item_durability', {})
        }
        if omen_guard_active:
            final_update_payload["omen_shelter_date"] = omen_guard_date
            lose_text += (
                "\n\n护符里最后一点余火沿着散落的钱袋绕了一圈，"
                "替你护住了半数碎片、零食和没来得及说出口的安慰。"
                "年年把暗下去的护符按回你掌心："
                "“今天它只能护这一次。剩下的路，本小姐陪你自己走。”"
            )

        monster_id = state.get("monster_id")
        if user.get('inventory', []) != base_inventory:
            final_update_payload['inventory'] = user.get('inventory', [])
        if collector_theft:
            final_update_payload["collector_stolen_items"] = user[
                "collector_stolen_items"
            ]

        try:
            settlement = settle_rift_exploration_loss(
                user_id,
                final_update_payload,
                base_inventory=base_inventory,
                base_item_durability=state.get(
                    "settlement_base_item_durability"
                ),
                danger_increase=danger_increase,
                combat_summary=_combat_telemetry_summary(state, "loss"),
                settlement_key=state["stamina_settlement_key"],
            )
        except ValueError:
            refund_rift_exploration_stamina(
                user_id,
                settlement_key=state["stamina_settlement_key"],
                amount=STAMINA_COST,
            )
            await bot.send(
                event,
                message=(
                    "年年刚要清点撤退时，那道裂缝先一步把影子吞了回去。"
                    "她抱紧你的背包，认真得连尾巴都不晃了："
                    "“这次谁也不许偷偷扣你的东西，刚花的体力也还给你。"
                    "等路站稳了，本小姐再陪你算账！”"
                ),
            )
            return
        state["combat_settled"] = True
        await _notify_committed_analyzer_use(bot, event, state)
        research_text = _commit_battle_research(user_id, state, "loss")
        if research_text:
            lose_text += "\n\n" + research_text
        equipment_summary = _equipment_trigger_summary(state)
        if equipment_summary:
            lose_text += "\n\n" + equipment_summary
        if exploring_floor:
            print(f"[裂隙溢出系统] 玩家 {user_id} 在第 {exploring_floor} 层战斗失败，世界危险等级增加了 {danger_increase} 点，从 {current_danger:.2f} -> {settlement['danger_level']:.2f}。")
        if fish_loss > 0:
            consume_item("小鱼干", fish_loss)
        _record_inventory_delta(
            base_inventory, list(user.get('inventory', base_inventory))
        )
        if omen_guard_active:
            post_achievements.append("余火没有熄灭")
        for achievement_name in dict.fromkeys(post_achievements):
            try:
                await grant_achievement(bot, event, user_id, achievement_name)
            except Exception as error:
                print(f"[探索成就补发警告] {achievement_name}: {error}")
        if boss_rematch:
            punishment_text.append("没有追加损失；复战使用的体力与开门材料不会返还")
        loss_lines = "\n".join(f"⚠️ {text}" for text in punishment_text)
        ledger_text = (
            "\n\n年年翻遍你的口袋，尾巴尖得意地翘起来："
            "“这次一笔都没扣。是星泪接住的，才不是你可以乱来喵。”\n\n"
            if starry_shelter_active else
            "\n\n年年检查完伤口，又把背包扣紧："
            "“伤势没有增加，东西也没少。开门用掉的体力和材料拿不回来喵。”\n\n"
            if boss_rematch else
            "\n\n年年扶你坐稳，又把散开的背包重新系好："
            "“先喘口气。少掉多少，本小姐都记在下面了……下次别再把退路露出来喵。”\n\n"
        )
        await bot.send(
            event,
            message=(
                lose_text
                + ledger_text
                + "⚠️【撤退损失】\n"
                + loss_lines
            ),
        )


@log_item_stats
async def find_loot(bot: Bot, event: GroupMessageEvent, user: dict, floor: int, state: T_State):
    """处理发现物资的逻辑，确保文本与掉落物精确对应。"""
    user_id = user['id']
    floor_data = RIFT_FLOORS[floor]
    loot_event_data = floor_data.get('loot_events', {})

    # 1. 初始化，准备变量
    discovery_texts = []          # 储存所有触发的事件文本
    final_loot_list = []          # 储存所有最终获得的物品及其数量的文本
    discovered_item_names = []
    inventory = user.get('inventory', [])

    compass_bonus = 0.10 if state.get("loot_buff_active") else 0.0
    loot_chance_bonus = 0.0
    current_time = time.time()
    active_buffs = user.get('active_buffs', [])
    
    for buff in active_buffs:
        if not isinstance(buff, dict):
            continue
            
        is_buff_active = False
        if "expires_at" in buff:
            is_buff_active = buff.get("expires_at", 0) > current_time
        elif "timestamp" in buff and "duration" in buff:
            is_buff_active = (buff.get("timestamp", 0) + buff.get("duration", 0)) > current_time

        if is_buff_active:
            effect_id = buff.get("effect_id", "")
            if effect_id in ["rift_loot_bonus_small", "rift_loot_bonus_large"]:
                loot_chance_bonus += buff.get("value", 0.0)
            elif effect_id == "dragon_power_buff":
                loot_chance_bonus += buff.get("rift_loot_bonus", 0.0)

    # 限制最大加成不能超过 80%
    loot_chance_bonus = min(0.80, loot_chance_bonus)
    
    # 2. 优先处理特殊物品的判定
    special_loot_config = loot_event_data.get('special_loot', {})
    if special_loot_config:
        for item_name, config in special_loot_config.items():
            loot_item_name, loot_quantity, loot_chance = config['loot'][0]
            configured_chance = (
                min(1.0, loot_chance + compass_bonus)
                if compass_bonus and loot_chance < 0.5
                else loot_chance
            )
            final_chance = calculate_controlled_drop_chance(
                configured_chance, loot_chance_bonus, 0,
                item_name=loot_item_name,
            )

            if random.random() < final_chance: # 使用计算后的 final_chance
                discovery_texts.append(config['text'])
                produce_item(loot_item_name, loot_quantity)
                for _ in range(loot_quantity):
                    inventory.append(loot_item_name)
                final_loot_list.append(f" - {loot_item_name} x{loot_quantity}")
                discovered_item_names.append(loot_item_name)

    # 3. 处理通用/保底物品 (兼容旧版或简化版的楼层设定)
    generic_loot_config = loot_event_data.get('loot', [])
    if generic_loot_config:
        for item_name, quantity, chance in generic_loot_config:
            if item_name not in special_loot_config:
                configured_chance = (
                    min(1.0, chance + compass_bonus)
                    if compass_bonus and chance < 0.5
                    else chance
                )
                final_chance = calculate_controlled_drop_chance(
                    configured_chance, loot_chance_bonus, 0,
                    item_name=item_name,
                )
                
                if random.random() < final_chance: 
                    produce_item(item_name, quantity)
                    for _ in range(quantity):
                        inventory.append(item_name)
                    final_loot_list.append(f" - {item_name} x{quantity}")
                    discovered_item_names.append(item_name)

    # 4. 如果没有任何特殊事件触发，则使用通用文本
    if not discovery_texts:
        # 检查是否有通用文本，没有则提供一个默认文本
        generic_text = loot_event_data.get('generic_text', '你们在附近搜寻了一番，发现了一些有用的东西。')
        discovery_texts.append(generic_text)

    # 5. 计算并添加基础奖励（裂隙碎片）
    fragments_gain = random.randint(int(floor_data['min_fragments'] / 2), int(floor_data['max_fragments'] / 2))
    home_multiplier = float(
        home_set_bonuses(user.get("housing", {}))["rift_fragment_multiplier"]
    )
    if active_stargazing_effect(user.get("housing", {}), "rift_fragments"):
        home_multiplier *= 1.05
    fragments_gain = int(fragments_gain * home_multiplier)
    if fragments_gain > 0:
        final_loot_list.insert(0, f" - 裂隙碎片 x{fragments_gain}") # 始终放在最前面

    # 6. 整合并发送最终消息
    final_discovery_text = "\n".join(discovery_texts)
    
    final_loot_text = "\n\n【意外发现！】:"
    if not final_loot_list:
        final_loot_text += "\n  （可惜，这次好像什么有价值的东西都没找到...）"
    else:
        final_loot_text += "\n" + "\n".join(final_loot_list)
        
    # 7. 更新数据库
    new_fragments = user.get('rift_fragments', 0) + fragments_gain
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'rift_fragments': new_fragments,
        'item_durability': user.get('item_durability', {})
    })
    if discovered_item_names:
        record_rift_item_discoveries(
            user_id, floor=floor, item_names=discovered_item_names
        )

    # 同步内存数据
    user['inventory'] = inventory
    user['rift_fragments'] = new_fragments

    # 发送最终拼接好的消息
    await bot.send(event, message=final_discovery_text + final_loot_text)

shop_matcher = on_command("裂隙商店", aliases={"裂隙的商店"}, priority=5, block=True)

@shop_matcher.handle()
async def handle_shop_entry(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    fragments = user.get('rift_fragments', 0)

    # 构建合并转发消息
    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {"name": "年年", "uin": bot.self_id, "content": content},
        }

    forward_nodes = []

    # 开场白
    title_text = (
        "欢迎来到时空夹缝中的神秘商店！\n"
        "“你看！这些亮晶晶的碎片好像能在这里换成好东西诶！”年年兴奋地拉着你的衣角。"
    )
    forward_nodes.append(create_node(title_text))

    # 每件商品使用独立消息节点
    max_floor = max(1, int(user.get("rift_floor", 1)))
    for item_id, item_info in RIFT_SHOP_STOCK.items():
        if item_id == "stamina_potion_s":
            stamina_prices = [
                price for _, price in _stamina_potion_tiered_pricing(max_floor)
            ]
            price_text = (
                f"今日第1/2/3份：{stamina_prices[0]} / "
                f"{stamina_prices[1]} / {stamina_prices[2]} 裂隙碎片"
            )
        else:
            price_text = f"{item_info['price']} 裂隙碎片"
        item_text = (
            f"▶ {item_info['name']}\n"
            f"▷ 价格: {price_text}\n"
            f"▷ 介绍: {item_info['description']}"
        )
        forward_nodes.append(create_node(item_text))
    
    # 提示购买指令
    footer_text = (
        f"你当前拥有：{fragments} 颗裂隙碎片\n"
        "--------------------\n"
        "看到想要的了吗？\n"
        "请使用全新的指令「/兑换裂隙物品 [物品名称]」来把它带回家吧！"
    )
    forward_nodes.append(create_node(footer_text))

    # 发送合并转发消息，失败时改发普通消息
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        print(f"发送裂隙商店合并转发消息失败: {e}，将降级为普通消息发送。")
        fallback_text = "\n\n".join([node['data']['content'] for node in forward_nodes])
        await bot.send(event, fallback_text)


FIELD_NOTE_CLUES = {
    "gluttonous_slime": (
        "它会盯上战前携带的料理与补给。",
        "破坏吞食胶口可以阻止继续吞食；破坏腹核可以把被裹住的补给抢回来。",
    ),
    "silent_watcher": (
        "它不会追着每个动作跑，只会死死压住已经看清的那一条路。",
        "依次递出另外两种假动作，可以把视线骗到错误方向，再拿回真正想用的战术。",
    ),
    "starforged_guardian": (
        "守护者的攻击与身后的残星并不站在同一边。",
        "保住至少两颗残星再取胜，会留下不同于普通击倒的微光。",
    ),
    "chaos_lullaby": (
        "重复同一种战术会让睡意加深。",
        "带着热气或醒神香味的料理，可以抵住控制；高星料理还能在坠入副歌时叫醒一次。",
    ),
    "scribe_of_fate": (
        "命运笔会封住刚刚写过的动作。",
        "下一回合换一种战术，或折断命运笔，可以让预写落空。",
    ),
    "moonlit_moth": (
        "眠月鳞粉会逐步加深睡意，翅面决定粉尘强度。",
        "拆掉一侧翅面可以削弱困倦；它不会复制玩家上一回合的战术。",
    ),
    "moonshadow_moth": (
        "魂蝶会沿着上一种行动复写旧影。",
        "改变行动方向，或先拆掉映出旧影的翅面，可以让复写失去落点。",
    ),
    "the_unwritten_god": (
        "纯白光标会让一种战术暂时失去落点。",
        "观察或净律可以在空白上留下证据；三种不同的基础战术能把未成的名字写完整。亲历记录只负责提醒，不会免疫删除。",
    ),
}


field_notes_matcher = on_command(
    "裂隙手记", aliases={"战地手记", "怪物研究"}, priority=5, block=True
)


@field_notes_matcher.handle()
async def handle_rift_field_notes(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg(),
):
    user = get_or_create_user(str(event.user_id))
    notes = dict(user.get("rift_field_notes") or {})
    requested = args.extract_plain_text().strip()
    visible = []
    for monster_id, note_raw in notes.items():
        if monster_id not in MONSTERS:
            continue
        note = dict(note_raw or {})
        if int(note.get("evidence", 0)) <= 0:
            continue
        monster_name = str(MONSTERS[monster_id]["name"])
        if requested and requested not in {monster_id, monster_name} and requested not in monster_name:
            continue
        visible.append((monster_id, monster_name, note))
    if not visible:
        await matcher.finish(
            "📓【裂隙手记】\n年年抖了抖沾灰的纸页：“现在没有记录喵。”"
        )
        return
    if not requested:
        lines = [
            "📓【裂隙手记】",
            "年年把写过的纸页摊开，只露出真正见过的名字。",
            "",
        ]
        for _monster_id, monster_name, note in visible:
            lines.append(
                f"• {monster_name}｜留痕 {max(1, int(note.get('evidence', 1)))}/5｜"
                f"胜 {max(0, int(note.get('wins', 0)))}｜败 {max(0, int(note.get('losses', 0)))}"
            )
        lines.extend([
            "",
            "年年用尾巴把纸页拢成一叠：“想看哪只，就说【裂隙手记 怪物名】。"
            "没见过的，本小姐才不会提前写给你看喵！”",
        ])
        await matcher.finish("\n".join(lines))
        return

    lines = ["📓【裂隙手记】"]
    for monster_id, monster_name, note in visible:
        evidence = max(1, int(note.get("evidence", 1)))
        clues = FIELD_NOTE_CLUES.get(monster_id, ())
        mechanics = {str(value) for value in note.get("mechanics", []) if str(value)}
        intent_ids = [
            value.split(":", 1)[1]
            for value in mechanics if value.startswith("intent:")
        ]
        adaptive_kinds = [
            value.split(":", 1)[1]
            for value in mechanics if value.startswith("adaptive:")
        ]
        tactical_kinds = [
            value.split(":", 1)[1]
            for value in mechanics if value.startswith("tactical:")
        ]
        lines.extend([
            "",
            f"📓【{monster_name}】",
            f"📊 留痕 {evidence}/5｜胜 {max(0, int(note.get('wins', 0)))}｜败 {max(0, int(note.get('losses', 0)))}",
        ])
        if clues:
            lines.append(f"🔎 {clues[0]}")
            if evidence >= 3 and len(clues) > 1:
                lines.append(f"🔎 {clues[1]}")
        if intent_ids:
            remembered = []
            for intent_id in sorted(set(intent_ids)):
                intent_data = _intent_data(intent_id)
                remembered.append(
                    f"{intent_data['name']}→{intent_data['counter']}"
                    if evidence >= 3 else str(intent_data["name"])
                )
            lines.append("⚔️ 亲历招式：" + "｜".join(remembered))
        if evidence >= 3:
            for kind in sorted(set(adaptive_kinds)):
                clue = ADAPTIVE_FIELD_NOTE_CLUES.get(kind)
                if clue:
                    lines.append(f"🧭 {clue}")
            for kind in sorted(set(tactical_kinds)):
                clue = TACTICAL_FIELD_NOTE_CLUES.get(kind)
                if clue:
                    lines.append(f"🧭 {clue}")
        broken_keys = set(str(value) for value in note.get("parts", []) if str(value))
        if broken_keys:
            known_part_names = [
                str(part.get("name", ""))
                for part in TURN_PART_PROFILES.get(monster_id, {}).get("parts", [])
                if str(part.get("key", "")) in broken_keys and not part.get("core")
            ]
            if known_part_names:
                lines.append("🎯 亲手处理过：" + "、".join(known_part_names))
        if evidence >= 4 and max(0, int(note.get("wins", 0))) >= 2 and mechanics:
            lines.append("⚡ 熟路已记牢；层差与战力也足够时，可以使用速战。")
        elif evidence >= 3:
            lines.append("🐾 年年还没把这条路画完；再亲手打几次，速战纸条才不会带错路。")
    lines.extend([
        "",
        "年年合上手记，拍掉纸边的灰：“只写亲眼见过的。"
        "剩下的，要我们自己去裂隙里抓喵。”",
    ])
    await matcher.finish("\n".join(lines))


rift_loadout_matcher = on_command(
    "裂隙编队", aliases={"裂隙出战", "裂隙配置"}, priority=5, block=True
)


@rift_loadout_matcher.handle()
async def handle_rift_loadout(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    requested = args.extract_plain_text().strip()
    inventory = list(user.get("inventory", []))
    if not requested:
        meal = str(user.get("rift_battle_meal", ""))
        supply = str(user.get("rift_battle_supply", ""))
        battle_art = str(user.get("rift_battle_art", ""))
        component = str(user.get("rift_battle_art_component", ""))
        ranch = _selected_ranch_companion(user_id, user)
        owned_meals = list(dict.fromkeys(item for item in inventory if _is_rift_meal(item)))
        owned_supplies = list(dict.fromkeys(
            item for item in inventory if item in {"裂晶破甲楔", "醒梦熏香"}
        ))
        equipment = dict(user.get("nian_equipment") or {})
        initiative_bonus = sum(
            EQUIPMENT_INITIATIVE.get(str(item), 0)
            for item in equipment.values() if item
        )
        available_arts = [
            name for name, data in BATTLE_ARTS.items()
            if equipment.get(str(data["slot"]))
        ]
        owned_components = [
            name for name, recipe in RIFT_COMBAT_SUPPLY_RECIPES.items()
            if recipe.get("slot") == "component" and name in inventory
        ]
        lines = [
            "年年把出战的小布袋和三件信物排在膝盖上，挨个拍平：“装备都照常出力，可亮起来的主动纹路一次只接一条。选太多会把自己绊倒喵！”",
            "",
            f"🍲 料理：{meal or '未选择'}",
            f"🎒 补给：{supply or '未选择'}",
            f"🐾 牧场伙伴：{ranch.get('name', '未选择')}",
            "🌿 温室同行：用 /裂隙同行 [温室编号] 单独选择",
            f"⚔️ 主动战技：{_battle_art_display_name(battle_art) if battle_art else '未选择'}",
            f"🧩 侧向组件：{component or '未选择'}",
            f"⏱️ 装备先手：+{initiative_bonus}",
        ]
        if owned_meals:
            lines.extend(["", "📊 背包里的可选料理：" + "、".join(owned_meals)])
        if owned_supplies:
            lines.append("📊 背包里的可选补给：" + "、".join(owned_supplies))
        if available_arts:
            lines.append("📊 当前装备可接战技：" + "、".join(_battle_art_display_name(name) for name in available_arts))
        if owned_components:
            lines.append("📊 背包里的战技组件：" + "、".join(owned_components))
        lines.extend([
            "",
            "/裂隙编队 料理 [名字]",
            "/裂隙编队 补给 [名字]",
            "/裂隙编队 牧场 #[编号]",
            "/裂隙编队 战技 [名字]",
            "/裂隙编队 组件 [名字]",
            "/裂隙编队 卸下 [料理/补给/牧场/战技/组件]",
            "",
            "年年把袋口系成小鱼尾巴：“选好只是装进出战位。料理进战斗就吃一份，补给只有真的用掉才会扣。”",
        ])
        await matcher.finish("\n".join(lines))
        return

    parts = requested.split(maxsplit=1)
    category = parts[0]
    value = parts[1].strip() if len(parts) > 1 else ""
    updates: dict[str, object] = {}
    result_text = ""
    if category in {"卸下", "取消"}:
        mapping = {
            "料理": "rift_battle_meal", "补给": "rift_battle_supply",
            "牧场": "rift_ranch_companion_id", "伙伴": "rift_ranch_companion_id",
            "战技": "rift_battle_art", "组件": "rift_battle_art_component",
        }
        key = mapping.get(value)
        if not key:
            await matcher.finish("年年把几只袋口举给你看：“要卸下料理、补给、牧场伙伴、战技，还是组件？名字说清楚啦。”")
            return
        updates[key] = 0 if key == "rift_ranch_companion_id" else ""
        result_text = f"年年把【{value}】那只袋子解下来收好：“空着也可以，别拿不存在的东西硬塞。”"
    elif category == "料理":
        if not value or not _is_rift_meal(value) or value not in inventory:
            await matcher.finish("年年翻完背包，只把真正装在里面的饭盒摆出来：“要选背包里已有的料理。没有的名字，本小姐可不会画一盘给你吃。”")
            return
        updates["rift_battle_meal"] = value
        result_text = f"年年把【{value}】塞进贴着小鱼贴纸的袋子：“进下一场战斗就吃一份。敢放凉，本小姐先咬你。”"
    elif category == "补给":
        if value not in {"裂晶破甲楔", "醒梦熏香"} or value not in inventory:
            await matcher.finish("年年抖了抖补给袋：“背包里没有这件补给喵。”")
            return
        updates["rift_battle_supply"] = value
        result_text = f"年年把【{value}】扣进腰侧卡槽，又用力拽了两下：“每场只许这一件。真用掉时才从背包扣。”"
    elif category in {"牧场", "伙伴"}:
        raw_id = value.lstrip("#")
        if not raw_id.isdigit():
            await matcher.finish("年年拿铅笔敲了敲牧场名册：“写编号啦，像【/裂隙编队 牧场 #1】这样。”")
            return
        try:
            snapshot = rift_ranch_service.snapshot(user_id)
        except Exception:
            await matcher.finish("年年把牧场名册护进怀里：“棚屋那边还没点亮，先别把不存在的伙伴写进队伍。”")
            return
        creature = next((item for item in snapshot.get("creatures", []) if int(item.get("creature_id", 0)) == int(raw_id)), None)
        if not creature:
            await matcher.finish("年年沿着名册一行行找过，又把铅笔递回来：“这个编号不在我们的牧场里。只写已经住进棚屋的伙伴。”")
            return
        if str(creature.get("status", "")) == "riot":
            await matcher.finish("年年把那一栏轻轻盖住：“它现在正难受，不许拉去打架。先把怨气安抚下来。”")
            return
        name = str(creature.get("nickname") or dict(creature.get("species") or {}).get("name") or f"#{raw_id}")
        updates["rift_ranch_companion_id"] = int(raw_id)
        result_text = f"年年替【{name}】量好一条短披巾：“每场只帮一次，补我们最缺的那一下。你跟在中间，不许逞强。”"
    elif category == "战技":
        selected_art = "破位战技" if value == "攻坚战技" else value
        art_data = dict(BATTLE_ARTS.get(selected_art) or {})
        equipment = dict(user.get("nian_equipment") or {})
        slot_labels = {"weapon": "武器", "armor": "护甲", "charm": "饰品"}
        if not art_data or not equipment.get(str(art_data.get("slot", ""))):
            await matcher.finish(
                "年年把三件信物翻到背面，一条条找过发光纹路：“这招要由对应的装备接出来。先把那一槽真的装备好，再来选。”"
            )
            return
        updates["rift_battle_art"] = selected_art
        current_component = str(user.get("rift_battle_art_component", ""))
        if current_component and current_component != art_data.get("component"):
            updates["rift_battle_art_component"] = ""
        slot_label = slot_labels.get(str(art_data["slot"]), "信物")
        result_text = (
            f"年年把【{_battle_art_display_name(selected_art)}】的纹路扣到{slot_label}上，又压住你的手背：“基础三招谁都能用；这条强招要花 {int(art_data['cost'])} 点连携。攒不够就不许硬按，听见没有！”"
        )
    elif category == "组件":
        recipe = dict(RIFT_COMBAT_SUPPLY_RECIPES.get(value) or {})
        selected_art = str(user.get("rift_battle_art", ""))
        if recipe.get("slot") != "component" or value not in inventory:
            await matcher.finish("年年把组件盒翻了个底朝天：“这里只认背包里真正做好的战技组件。空名字不会自己长出齿轮啦。”")
            return
        if str(recipe.get("art", "")) != selected_art:
            await matcher.finish("年年拿组件在当前纹路旁比了两次，摇着尾巴塞回盒里：“接口对不上。先选它对应的战技，再来扣这一片。”")
            return
        updates["rift_battle_art_component"] = value
        result_text = f"年年把【{value}】卡进侧槽，听见一声清脆的“咔哒”才松手：“它只改招式的用法，不会偷偷再塞一份蛮力。这样才不容易失控喵。”"
    else:
        await matcher.finish("年年用尾巴尖圈住几行字：“写【料理】、【补给】、【牧场】、【战技】或【组件】。想看现在带了什么，就只发 /裂隙编队。”")
        return
    try:
        commit_progression_operation(
            user_id, updates=updates, reason="rift_battle_loadout",
        )
    except ValueError:
        await matcher.finish("年年刚系好袋口，名册上的内容却变了。她立刻把东西原样放回：“这次没改上，重新看一眼背包再选。”")
        return
    await matcher.finish(result_text)


combat_supply_matcher = on_command(
    "裂隙备战", aliases={"制作战斗用品", "战斗备战"}, priority=5, block=True
)


@combat_supply_matcher.handle()
async def handle_rift_combat_supply(
    bot: Bot, event: GroupMessageEvent, matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    known_recipes = _known_combat_supply_recipes(user)
    requested = args.extract_plain_text().strip()

    if not requested:
        if not known_recipes:
            await matcher.finish(
                "⚒️【裂隙备战】\n年年摊开爪子：“现在没有能做的东西喵。”"
            )
            return
        lines = [
            "⚒️【裂隙备战】",
        ]
        for item_name, recipe in known_recipes.items():
            lines.extend(["", f"📊【{item_name}】", str(recipe["description"])])
            for material, quantity in recipe["materials"].items():
                current = user.get("inventory", []).count(material)
                lines.append(f"・{material}：{current}/{quantity}")
            if int(recipe.get("seasonal_crop_cost", 0)):
                owned_crops = _owned_seasonal_crops(user)
                lines.append(
                    f"・任意当季作物：{len(owned_crops)}/{int(recipe['seasonal_crop_cost'])}"
                    + (f"（可用：{'、'.join(owned_crops)}）" if owned_crops else "")
                )
            if int(recipe["fish_cost"]) > 0:
                lines.append(
                    f"・小鱼干：{int(user.get('fish_count', 0))}/{int(recipe['fish_cost'])}"
                )
        lines.extend([
            "",
            "把名字完整告诉我：/裂隙备战 物品名",
            "“做完可就真的从袋子里扣掉啦。别到时候抱着本小姐的尾巴反悔！”",
        ])
        await matcher.finish("\n".join(lines))
        return

    recipe_name = next(
        (
            name for name in known_recipes
            if requested == name or requested in name or name in requested
        ),
        "",
    )
    if not recipe_name:
        await matcher.finish(
            "年年摇摇头：“备战清单里没有这个名字喵。”"
        )
        return

    recipe = known_recipes[recipe_name]
    inventory = list(user.get("inventory", []))
    if recipe.get("slot") == "component" and recipe_name in inventory:
        await matcher.finish(
            "年年从背包里摸出已经做好的那枚组件，在你眼前晃了晃：“同名侧槽只认一枚。再做也不会叠起来，材料留给别的路啦。”"
        )
        return
    missing = []
    for material, required in recipe["materials"].items():
        current = inventory.count(material)
        if current < int(required):
            missing.append(f"・{material}：{current}/{int(required)}")
    seasonal_crops = _owned_seasonal_crops(user)
    seasonal_crop_cost = int(recipe.get("seasonal_crop_cost", 0))
    if seasonal_crop_cost and len(seasonal_crops) < seasonal_crop_cost:
        missing.append(f"・任意当季作物：{len(seasonal_crops)}/{seasonal_crop_cost}")
    fish_cost = int(recipe["fish_cost"])
    current_fish = int(user.get("fish_count", 0))
    if current_fish < fish_cost:
        missing.append(f"・小鱼干：{current_fish}/{fish_cost}")
    if missing:
        await matcher.finish(
            "年年把材料一份份推到秤盘上，尾巴很快垂了下来。\n\n"
            "⚠️【这次还做不出来】\n"
            + "\n".join(missing)
            + "\n\n“少一颗都钉不牢。先收回去，等凑齐再叫本小姐。”"
        )
        return

    try:
        consumed_materials = dict(recipe["materials"])
        if seasonal_crop_cost:
            consumed_materials[seasonal_crops[0]] = (
                consumed_materials.get(seasonal_crops[0], 0) + seasonal_crop_cost
            )
        settlement = commit_progression_operation(
            user_id,
            consume_items=consumed_materials,
            grant_items={recipe_name: 1},
            fish_delta=-fish_cost,
            reason=f"rift_combat_supply:{recipe_name}",
        )
    except ValueError:
        await matcher.finish(
            "年年刚把锤子举起来，秤盘上的数却对不上。"
            "她赶紧把所有东西推回你怀里：“刚才有东西被挪走啦。这次一件都没扣，重新数好再来。”"
        )
        return
    for material, quantity in consumed_materials.items():
        consume_item(material, int(quantity))
    produce_item(recipe_name, 1)
    closing = (
        "年年把温热的小包塞进你怀里，又偷偷按了按自己的肚子：“十条小杂鱼，一份当季作物，一点也没多扣。进裂隙前记得趁热吃，凉了可不许赖本小姐！”"
        if recipe_name == "热鱼口粮" else
        "年年把东西塞给你，又立刻抓住你的手：“这么多家底才做出一件。要用就用在真能救命的地方，听见没有！”"
    )
    await matcher.finish(
        f"工作台响了好一阵，年年终于抱着【{recipe_name}】跳下来，"
        "累得耳朵都软了一边，却还不肯松手。\n\n"
        f"📊【已经装进背包】\n・{recipe_name} x1"
        + (f"\n・剩余小鱼干 {int(settlement['fish_count'])}" if fish_cost else "")
        + "\n\n"
        + closing
    )

upgrade_matcher = on_command("装备升级", aliases={"信物升级"}, priority=5, block=True) 

@upgrade_matcher.handle()
async def handle_upgrade_entry(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State, args: Message = CommandArg()): # 补全 bot 和 event 传参
    """处理装备升级入口，按参数进入对应流程；需要补充输入时调用 matcher.reject() 等待回复。"""
    # 从指令参数中获取玩家想要升级的物品名称。
    item_to_upgrade = args.extract_plain_text().strip()

    if not item_to_upgrade:
        state["step"] = "awaiting_item_name"
        prompt_text = (
            "“你想升级哪个信物呀？”\n"
            "（请输入你背包中拥有的、可以被升级的信物名称）\n\n"
            "PS：对于某些特定的信物，我们或许还能用「/装备附魔」来赋予它们更特殊的力量哦！"
        )
        await bot.send(event, prompt_text) # 用 send 发送并顺滑过渡到 receive 块
        return # 交出控制权
    else:
        recipe, preview_text = _build_upgrade_preview(item_to_upgrade)
        if not recipe:
            await matcher.finish(preview_text) 
            return

        state["step"] = "awaiting_upgrade_confirmation"
        state["item_to_upgrade_confirmed"] = item_to_upgrade
        await bot.send(event, preview_text) 
        return 

@upgrade_matcher.receive()
@log_item_stats # 记录该指令产生的物品增减。
async def handle_upgrade_flow(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    """接收装备升级入口触发的后续输入，按 state["step"] 分发处理。"""
    # 获取用户信息和玩家的回复。
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    player_input = event.get_plaintext().strip()

    # 流程1：处理玩家提供的物品名称
    if state.get("step") == "awaiting_item_name":
        item_to_upgrade = player_input
        # 逻辑同上，构建升级预览。
        recipe, preview_text = _build_upgrade_preview(item_to_upgrade)
        if not recipe:
            await matcher.finish(preview_text)
            return
            
        # 更新状态，并再次 reject，等待最终确认。
        state["step"] = "awaiting_upgrade_confirmation"
        state["item_to_upgrade_confirmed"] = item_to_upgrade
        await matcher.reject(preview_text)
        return

    # 流程2：处理玩家的最终确认
    elif state.get("step") == "awaiting_upgrade_confirmation":
        # 如果玩家没有回复“确认”，则取消升级。
        if player_input != "确认":
            await matcher.finish("“好吧，那我们下次准备好了再来升级吧！”")
            return

        # 从 state 中获取已经确认要升级的物品。
        item_to_upgrade = state.get("item_to_upgrade_confirmed")
        
        # 执行装备升级
        recipe, _ = _build_upgrade_preview(item_to_upgrade)
        if not recipe:
            # 这是一个保险检查，防止在等待期间配方发生变化。
            await matcher.finish("“诶？奇怪，我刚刚还记得配方的...它好像消失了...”")
            return

        # 检查材料、金钱等条件是否满足。
        inventory = user.get('inventory', [])
        fragments = user.get('rift_fragments', 0)
        equipment = user.get('nian_equipment', {})

        base_item_location = None
        if recipe['base_item'] in inventory:
            base_item_location = 'inventory'
        elif recipe['base_item'] in equipment.values():
            base_item_location = 'equipment'

        if not base_item_location:
            await matcher.finish(f"“诶？在我们准备升级的时候，【{recipe['base_item']}】好像不见了...”")
            return # 在 await matcher.finish() 后，虽然函数会结束，但显式 return 是个好习惯。

        missing_materials = []
        for material, required_qty in recipe['materials'].items():
            if inventory.count(material) < required_qty:
                missing_materials.append(f"{material} (还差 {required_qty - inventory.count(material)} 个)")

        if missing_materials:
            await matcher.finish(f"“呜哇，确认过了才发现，材料好像不太够...”年年指着图纸上的清单，“我们还缺少：{', '.join(missing_materials)}。”")
            return

        if fragments < recipe['cost']:
            await matcher.finish(f"“能量好像不够...”年年指着仪器的读数，“还需要 {recipe['cost'] - fragments} 颗裂隙碎片才能启动升级。”")
            return

        # 结算材料消耗与产出
        consume_item(recipe['base_item'], 1)
        if base_item_location == 'inventory':
            inventory.remove(recipe['base_item'])
        else:
            for slot, item_name in equipment.items():
                if item_name == recipe['base_item']:
                    equipment[slot] = None
                    break

        for material, required_qty in recipe['materials'].items():
            consume_item(material, required_qty)
            for _ in range(required_qty):
                inventory.remove(material)

        new_fragments = fragments - recipe['cost']
        
        # 需要从 recipe 中找到目标物品名。
        target_item_name = ""
        for t_item, r in UPGRADE_RECIPES.items():
            if r['base_item'] == recipe['base_item']:
                target_item_name = t_item
                break

        produce_item(target_item_name, 1)
        equipment_levels = user.get('equipment_levels', {})
        equipment_levels.pop(recipe['base_item'], None)

        if base_item_location == 'inventory':
            inventory.append(target_item_name)
        else:
            from .rift_data import EQUIPMENT_STATS
            new_item_type = EQUIPMENT_STATS[target_item_name]['type']
            equipment[new_item_type] = target_item_name

        update_user_assets_hybrid(user_id, {
            'rift_fragments': new_fragments, 'inventory': inventory,
            'nian_equipment': equipment, 'equipment_levels': equipment_levels
        })

        success_text = (
            f"在你的引导下，年年将纯净的羁绊之力与从碎片中提取的能量一同注入了【{recipe['base_item']}】...\n"
            f"光芒闪耀，一件崭新的信物诞生了！\n"
            f"“哇！感觉...感觉充满了力量！” 年年开心地晃着尾巴，新的【{target_item_name}】正散发着柔和的光芒。"
        )
        if base_item_location == 'equipment':
            success_text += f"\n（新的【{target_item_name}】已自动装备！）"

        # 升级成功，结束整个会话。
        await matcher.finish(success_text)

def _build_upgrade_preview(item_to_upgrade: str) -> tuple:
    """
    增辅助函数构建装备升级的预览文本。
    - 为了代码复用而提取的内部函数。
    - 返回一个元组 (recipe, preview_text)。
    """
    # 查找配方。
    recipe = None
    target_item_name = None
    for target_item, r in UPGRADE_RECIPES.items():
        if r['base_item'] == item_to_upgrade:
            recipe = r
            target_item_name = target_item
            break

    # 如果找不到配方，返回特定的提示文本。
    if not recipe:
        return None, f"“嗯...”年年歪着头想了想，“【{item_to_upgrade}】好像已经很厉害了，或者...它还没有能变得更强的办法。”"

    # 构建预览文本，这部分文本与原始代码完全一致。
    materials_str_list = [f"  - {m} x{q}" for m, q in recipe["materials"].items()]
    materials_str = "\n".join(materials_str_list)

    preview_text = (
        f"“找到升级方法啦！” 年年指着一张发光的图纸开心地说。\n"
        f"---✨ 信物升级预览 ✨---\n"
        f"▶️ 升级目标: 【{target_item_name}】\n"
        f"--------------------\n"
        f"需要消耗以下物品:\n"
        f"  - 基础信物: 【{recipe['base_item']}】x1\n"
        f"{materials_str}\n"
        f"  - 能量注入: {recipe['cost']} 颗裂隙碎片\n"
        f"--------------------\n"
        f"“看起来会变得很厉害！要现在就升级吗？”\n（请输入「确认」继续升级，输入其他任意内容则取消。）"
    )
    return recipe, preview_text
        



redeem_matcher = on_command("兑换裂隙物品", aliases={"裂隙兑换"}, priority=5, block=True)

@redeem_matcher.handle()
@log_item_stats # 统计本次物品产出
async def handle_rift_redeem(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    """
    支持数量购买
    处理裂隙商店的物品兑换，这是一个独立的、无冲突的指令。
    允许用户通过 "物品名 数量" 的格式一次购买多个物品。
    """
    # 1. 参数解析与预处理
    # 获取用户输入的完整指令文本，并去除首尾空格。
    input_text = args.extract_plain_text().strip()

    # 如果用户没有输入任何参数，则发送更详细的帮助信息，并结束交互。
    # 帮助信息已更新，明确告知用户可以输入数量。
    if not input_text:
        await matcher.finish("你想兑换什么好东西呀？\n要用「/兑换裂隙物品 [物品名称] [数量]」来告诉我哦~（数量是可选的）")
        return

    # 将用户输入按空格分割成列表，方便后续处理物品名和数量。
    parts = input_text.split()
    item_to_buy_input = ""
    quantity = 1 # 默认购买数量为1

    # 尝试从参数末尾解析数量。
    # 如果最后一个部分是数字，则认为是数量，前面的所有部分拼接成物品名。
    # 这种设计可以兼容名称中带空格的物品。
    if len(parts) > 1 and parts[-1].isdigit():
        # 进行严格的合法性检查，确保数量是大于0的整数。
        try:
            parsed_quantity = int(parts[-1])
            if parsed_quantity > 0:
                quantity = parsed_quantity
                item_to_buy_input = " ".join(parts[:-1]) # 数量前面的部分是物品名
            else:
                # 如果用户输入了0或负数，给予友好的错误提示。
                await matcher.finish(f"“诶？要兑换的数量必须是大于0的整数哦！”")
                return
        except ValueError:
            # 处理无效输入。
            item_to_buy_input = input_text
    else:
        # 如果最后一部分不是数字，则认为整个输入都是物品名，数量保持默认值1。
        item_to_buy_input = input_text

    # 2. 核心兑换逻辑
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    target_item_info = None
    item_official_name = ""

    # 保留原有的模糊匹配逻辑，以方便用户。
    # 例如，输入“体力”也能匹配到“体力补充剂（小）”。
    for item_id, item_info in RIFT_SHOP_STOCK.items():
        if item_to_buy_input in item_info['name']:
            target_item_info = item_info
            item_official_name = item_info['name']
            break
            
    # 如果根据用户输入找不到任何商品，则结束交互。
    if not target_item_info:
        await matcher.finish("“嗯？”（年年歪着头，在货架上找了半天）“好像没有叫这个名字的商品哦...你是不是看错啦？”")
        return
        
    fragments = user.get('rift_fragments', 0)
    
    # 3. 执行兑换与数据更新 (提取提前以支持阶梯计价)
    # 处理每日限购逻辑。即使一次购买多个，也只算作一次购买行为，消耗掉当天的限购次数。
    limit_id = target_item_info.get("limit_id")
    limit_amount = target_item_info.get("limit_amount")
    tiered_pricing = target_item_info.get("tiered_pricing") # 获取阶梯价格表
    if item_official_name == "体力补充剂（小）":
        tiered_pricing = _stamina_potion_tiered_pricing(
            max(1, int(user.get("rift_floor", 1)))
        )
    
    today_str = str(date.today())
    user = get_or_create_user(user_id) # 确保获取到最新的用户数据
    daily_purchases = user.get('daily_shop_purchases', {})
    purchased_today = 0
    
    if limit_id and limit_amount:
        purchase_record = daily_purchases.get(limit_id, {})
        
        # 如果记录中的日期不是今天，就重置今天的购买量。
        if purchase_record.get('date') != today_str:
            purchased_today = 0
        else:
            purchased_today = purchase_record.get('amount', 0)
        
        # 检查本次想购买的数量是否会超出今日剩余限额。
        if purchased_today + quantity > limit_amount:
            remaining_amount = limit_amount - purchased_today
            if remaining_amount > 0:
                await matcher.finish(f"“这个东西每天只能买 {limit_amount} 个哦！”年年指着货架上的小牌子，“你今天已经买了 {purchased_today} 个，最多还能再买 {remaining_amount} 个啦！”")
            else:
                await matcher.finish(f"“不行不行！”年年摇着小爪子拦住了你，“【{item_official_name}】今天已经买满({limit_amount}个)啦，再多我怕你用不完！明天再来吧！”")
            return

    # 按数量计算总价，支持阶梯价格。
    total_cost = 0
    if tiered_pricing:
        current_qty = purchased_today
        remaining_to_buy = quantity
        for tier_limit, tier_price in tiered_pricing:
            if current_qty < tier_limit:
                available_in_tier = tier_limit - current_qty
                buy_in_tier = min(available_in_tier, remaining_to_buy)
                total_cost += buy_in_tier * tier_price
                remaining_to_buy -= buy_in_tier
                current_qty += buy_in_tier
            if remaining_to_buy == 0:
                break
    else:
        # 如果没有配置阶梯价，则沿用原有的单一价格计算
        total_cost = target_item_info['price'] * quantity
    
    # 检查用户的裂隙碎片是否足够支付总价。
    if fragments < total_cost:
        await matcher.finish(f"“呜...我们的碎片好像不太够...”年年沮丧地垂下了耳朵，“兑换 {quantity} 个【{item_official_name}】需要 {total_cost} 碎片，我们还差 {total_cost - fragments} 个...都怪我平时小鱼干吃太多了...”")
        return

    result_type = (
        "stamina"
        if target_item_info["type"] == "consumable" and item_official_name == "体力补充剂（小）"
        else "item"
    )
    try:
        settlement = purchase_rift_shop_item(
            user_id,
            item_official_name,
            quantity,
            today_str,
            limit_id=limit_id,
            limit_amount=limit_amount,
            unit_price=target_item_info["price"],
            tiered_pricing=tiered_pricing,
            result_type=result_type,
            stamina_per_item=20,
            stamina_cap=DAILY_STAMINA,
        )
    except ValueError:
        await matcher.finish(
            "年年刚把碎片推上柜台，货架上的小牌子就翻了个面。"
            "她飞快把你的小钱袋抱回来："
            "“没花掉哦！再数数碎片和今天已经换过的份数，"
            "本小姐陪你重新跟它讲价。”"
        )
        return
    total_cost = settlement["total_cost"]
    
    # 根据物品类型进行发放，并正确处理数量。
    if target_item_info["type"] == "consumable" and item_official_name == "体力补充剂（小）":
        stamina_to_restore = settlement["stamina_restored"]
        # 回复文本现在会明确显示购买数量和总消耗。
        await grant_achievement(bot, event, user_id, "废土淘金热")
        await matcher.finish(f"兑换成功！消耗 {total_cost} 碎片。\n你喝下了 {quantity} 份【体力补充剂（小）】，感觉精力恢复了一些！（体力+{stamina_to_restore}）")
    
    elif target_item_info["type"] == "item":
        # 调用经济统计函数时，传入正确的产出数量。
        produce_item(item_official_name, quantity)
        
        # 回复文本现在会明确显示购买数量和总消耗。
        await grant_achievement(bot, event, user_id, "废土淘金热")
        await matcher.finish(f"兑换成功！消耗 {total_cost} 碎片。\n【{item_official_name}】x{quantity} 已放入你的背包，年年好奇地看着它：“不知道这个有什么用呢？”")


# ---
# 3. 裂隙溢出系统 - 指令与定时任务
# ---
from common.data_manager import get_or_set_rift_danger_data # 在文件顶部需要导入这个新函数
from nonebot_plugin_apscheduler import scheduler # 在文件顶部需要导入apscheduler
from common.data_manager import get_all_interacted_users_in_group # 导入获取所有用户的函数

# 指令: /裂隙危险
rift_danger_matcher = on_command("裂隙危险", aliases={"世界状态", "危险等级"}, priority=5, block=True)

@rift_danger_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    """
    增查询当前世界的裂隙危险等级。
    """
    # 从数据库获取当前的全服危险数据。
    danger_data = get_or_set_rift_danger_data()
    danger_level = danger_data.get('danger_level', 0)

    # 将可能为小数的 danger_level 转换为整数 display_danger，专门用于向玩家发送的信息，这样看起来更清爽！
    display_danger = int(danger_level)

    # 根据危险等级，年年会有不同的反应，这是为了让世界状态更生动！
    response_text = ""
    if danger_level <= 20:
        response_text = (
            f"当前危险等级: {display_danger} / 100\n" 
            "“裂隙现在很稳定哦，年年感觉很安心！”\n"
            "“多亏了像你这样勇敢的英雄在保护世界，那些坏家伙都不敢露头了！嘿嘿~”"
        )
    elif danger_level <= 50:
        response_text = (
            f"当前危险等级: {display_danger} / 100\n" 
            "“嗯...年年感觉裂隙好像有点不稳定了...”\n"
            "“我好像听到了一些奇怪的声音，不过不用担心，有你陪着我，我们肯定能搞定！要不要一起去「/裂隙探索」看看情况？”"
        )
    elif danger_level <= 80:
        response_text = (
            f"当前危险等级: {display_danger} / 100\n" 
            "“呜哇！裂隙里的坏家伙们好像越来越多了！它们在撞击现实的墙壁，发出‘咚咚’的声音...”\n"
            "“两脚兽，我们快去「裂隙探索」教训它们吧，不然它们可能真的要跑出来捣乱了！我有点害怕...”"
        )
    elif danger_level < 100:
        response_text = (
            f"当前危险等级: {display_danger} / 100\n" 
            "“非常不妙！年年的猫毛都竖起来了！现实和裂隙的屏障已经薄得像纸一样，我都能闻到虚空怪物的臭味了！”\n"
            "“再不行动，它们就要冲进我们的家园了！求求你了，快想想办法吧！”"
        )
    else: # 危险值达到 100。
        response_text = (
            f"当前危险等级: {display_danger} / 100\n" 
            "🚨【最高警报】🚨\n“晚、晚了...裂隙已经破裂！怪物们溢出来了！年年好害怕...两脚兽，快、快去「/我的家园」看看我们的家有没有事！”"
        )
    
    await matcher.finish(response_text)

# 定时任务: 每日更新裂隙危险等级
@scheduler.scheduled_job("cron", hour=4, minute=0, id="daily_rift_danger_update")
async def update_rift_danger_daily():
    """
    增每日凌晨4点运行，根据前一天是否有人探索来增加危险度。
    """
    today_str = str(date.today())
    danger_data = get_or_set_rift_danger_data()
    
    # 如果今天的日期和上次增长的日期相同，说明今天已经运行过一次了，直接返回，防止重复执行。
    if danger_data.get('last_increase_date') == today_str:
        return

    current_danger = danger_data.get('danger_level', 0)
    
    increase = 25
    new_danger_level = current_danger + increase
    
    new_danger_level = min(150, new_danger_level)
    
    server_stats_table = db.table('server_stats')
    ServerQuery = Query()
    server_stats_table.update({
        'danger_level': new_danger_level,
        'last_increase_date': today_str
    }, ServerQuery.id == 'rift_overflow_status')
    
    # 更新日志信息，使其反映新的、更简洁的逻辑。
    print(f"[裂隙溢出系统|每日任务] 世界受到基础腐化，危险等级增加 {increase} 点，当前等级: {new_danger_level}。")


async def _spawn_doomsday_beast():
    """
    增执行终焉巨兽的召唤逻辑，包括设定属性、更新数据库和全服广播。
    """
    # 1. 设定巨兽的威名与属性
    beast_name = "终焉巨兽·拉赫姆"
    # 生命值设定为一个天文数字，需要全服玩家合力才能削减。
    max_hp = 500_000_000 
    duration_hours = 48 # 巨兽存在48小时
    spawn_time = time.time()
    despawn_time = spawn_time + duration_hours * 3600

    # 2. 更新数据库中的巨兽状态，标记它已“苏醒”
    new_boss_data = {
        "id": "doomsday_beast_status",
        "is_active": True,
        "name": beast_name,
        "max_hp": max_hp,
        "current_hp": max_hp,
        "spawn_time": spawn_time,
        "despawn_time": despawn_time,
        "participants": {},
        "last_announcement_hp_milestone": 1.0,
    }
    server_stats_table = db.table('server_stats')
    server_stats_table.update(new_boss_data, Query().id == 'doomsday_beast_status')
    print(f"[终焉巨兽] {beast_name} 已降临！ HP: {max_hp:,}, 持续时间: {duration_hours}小时。")

    # 3. 准备并广播史诗级的全服警报
    bot = nonebot.get_bot()
    from common.config import GROUPS_FOR_BROADCAST
    
    announcement_message = (
        f"🚨【【【世界级灾难警报】】】🚨\n\n"
        f"裂隙的哀嚎响彻云霄，现实的法则在无尽的熵增下彻底崩坏！在世界的尽头，一只不可名状的恐怖存在睁开了双眼...【{beast_name}】降临了！\n\n"
        f"“不...不是虚空造物...是‘终结’本身...！”年年感受着那股令人绝望的气息，浑身都在颤抖，但她还是强忍着恐惧，紧紧抓住了你的手，“两脚兽...我们...我们还有希望的，对吧？只要大家一起...只要大家的力量合在一起...一定可以的！”\n\n"
        f"这已不是一人一猫的战斗，而是属于所有人的史诗！\n"
        f"勇敢的英雄们，请使用「/讨伐终焉巨兽」指令，为守护我们的世界献出自己的力量！\n"
        f"（巨兽将在 {duration_hours} 小时后毁灭一切，请抓紧时间！使用「/巨兽状态」可查看它的剩余生命值。）"
    )

    for group_id in GROUPS_FOR_BROADCAST:
        try:
            await bot.send_group_msg(group_id=int(group_id), message=announcement_message)
            await asyncio.sleep(1)
        except Exception as e:
            print(f"向群 {group_id} 发送巨兽降临警报失败: {e}")

@scheduler.scheduled_job("cron", hour=5, minute=0, id="daily_rift_overflow_check")
async def check_rift_overflow():
    """
    增每日凌晨5点运行，检查危险等级是否达标，如果达标，则触发怪物入侵事件！
    """

    from .housing import HOUSING_CATALOG

    danger_data = get_or_set_rift_danger_data()
    danger_level = danger_data.get('danger_level', 0)
    OVERFLOW_THRESHOLD = 100 # 设定100点为溢出阈值。

    if danger_level < OVERFLOW_THRESHOLD:
        print(f"[裂隙溢出系统|入侵检测] 当前危险等级 {danger_level}，低于阈值 {OVERFLOW_THRESHOLD}，世界和平。")
        return

    # 步骤A：检查是否已有巨兽存在，防止重复召唤
    boss_data = get_or_set_world_boss_data()
    if boss_data.get('is_active', False):
        print(f"[裂隙溢出系统|入侵检测] 终焉巨兽已在肆虐，本次不重复召唤。")
    else:
        # 步骤B：如果危险达标且没有巨兽，则执行召唤
        print(f"[裂隙溢出系统|入侵检测] 危险等级 {danger_level} 已达到阈值，开始召唤终焉巨兽！")
        await _spawn_doomsday_beast() # 调用首领召唤函数。

    # 步骤C：巨兽降临的余波，依然会引发原有的怪物入侵和房屋损坏
    print(f"[裂隙溢出系统|入侵检测] 巨兽降临的余波震碎了时空屏障，开始执行次级怪物入侵事件！")

    
    # 1. 随机选择一只怪物作为入侵头目
    # 从第 3 至第 10 层随机选择首领。
    possible_invaders = []
    for floor_data in RIFT_FLOORS.values():
        possible_invaders.extend(floor_data['monsters'])
    invading_monster_id = random.choice(possible_invaders)
    invading_monster_name = MONSTERS[invading_monster_id]['name']
    
    # 2. 广播入侵新闻
    bot = nonebot.get_bot()
    from common.config import GROUPS_FOR_BROADCAST
    breach_message = (
        f"🚨世界警报：裂隙失控！🚨\n"
        f"由于长期无人深入探索，裂隙的混沌能量达到顶峰，屏障被撕裂！一只可怕的「{invading_monster_name}」率领着虚空造物冲入了现实世界！\n"
        f"部分居民的家园遭到了破坏！请尽快检查「/我的家园」状况，并使用「/修理房屋」进行修复！"
    )
    for group_id in GROUPS_FOR_BROADCAST:
        try:
            await bot.send_group_msg(group_id=int(group_id), message=breach_message)
            await asyncio.sleep(1)
        except Exception as e:
            print(f"向群 {group_id} 发送裂隙溢出警报失败: {e}")

    # 3. 筛选出所有拥有房产的玩家作为受害者候选人
    all_users = get_all_users_data()
    homeowners = [u for u in all_users if u.get('housing', {}).get('type')]
    
    if not homeowners:
        print("[裂隙溢出系统|入侵检测] 没有找到任何拥有房产的玩家，本次入侵无人受害。")
        return

    # 4. 随机挑选一部分受害者
    victim_count = max(1, int(len(homeowners) * 0.2)) # 挑选20%的房主，但至少1人受害
    victims = random.sample(homeowners, min(victim_count, len(homeowners)))
    print(f"[裂隙溢出系统|入侵检测] 将有 {len(victims)} 位玩家的房屋被「{invading_monster_name}」破坏。")

    # 5. 对每个受害者进行处理
    repair_costs = {}
    for victim in victims:
        user_id = victim['id']
        housing_info = victim.get('housing', {})
        house_type = housing_info.get('type')
        if not house_type: continue

        # 根据房产的价值，计算一个合理的维修费用。越好的房子修起来越贵！
        base_price = HOUSING_CATALOG.get(house_type, {}).get('price', 0)
        repair_cost = 500 + int(base_price * random.uniform(0.1, 0.15)) # 基础费+10%~15%的房产价值

        repair_costs[str(user_id)] = repair_cost
        print(f"    - 玩家 {user_id} 的「{house_type}」已损坏，维修费用: {repair_cost}")

    # 6. 所有房屋损坏和危险等级重置必须一起成功，并且当天只能结算一次。
    settle_rift_overflow_damage(
        date.today().isoformat(), repair_costs, 50
    )
    print("[裂隙溢出系统|入侵检测] 入侵事件处理完毕，世界危险等级重置为 50。")



beast_status_matcher = on_command("巨兽状态", aliases={"讨伐状态"}, priority=5, block=True)

@beast_status_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    boss_data = get_or_set_world_boss_data()
    if not boss_data.get('is_active', False):
        await matcher.finish("世界现在很和平，没有需要我们共同面对的威胁。好好享受和小鱼干的时光吧！")
        return

    # 从数据库获取最新数据
    name = boss_data['name']
    max_hp = boss_data['max_hp']
    current_hp = boss_data['current_hp']
    despawn_time = boss_data['despawn_time']
    hp_percent = (current_hp / max_hp) * 100
    time_left_seconds = despawn_time - time.time()
    
    if time_left_seconds <= 0:
        await matcher.finish("巨兽的气息...消失了。但我们并未迎来胜利的喜悦...")
        return
        
    hours, rem = divmod(time_left_seconds, 3600)
    minutes, _ = divmod(rem, 60)
    
    # 获取并排序伤害贡献者
    participants = boss_data.get('participants', {})
    sorted_damagers = sorted(participants.items(), key=lambda item: item[1]['damage'], reverse=True)
    
    top_5_list = []
    for i, (user_id, data) in enumerate(sorted_damagers[:5]):
        user_name = data.get('name', '匿名英雄')
        damage = data['damage']
        top_5_list.append(f"  {i+1}. {user_name} - 贡献伤害: {damage:,}")
    
    top_damagers_text = "\n".join(top_5_list) if top_5_list else "（暂无英雄发起挑战...）"

    status_message = (
        f"--- 终焉巨兽讨伐战况 ---\n"
        f"名号: 【{name}】\n"
        f"剩余生命: {current_hp:,.0f} / {max_hp:,.0f} ({hp_percent:.2f}%)\n"
        f"剩余时间: {int(hours)} 小时 {int(minutes)} 分钟\n"
        f"--------------------\n"
        f"“只要不放弃，就还有希望！加油！”年年为你鼓劲。\n\n"
        f"⚔️【伤害贡献榜】⚔️\n{top_damagers_text}"
    )
    await matcher.finish(status_message)


WORLD_BOSS_ATTACK_COOLDOWN = 14400  # 冷却时间: 4小时

attack_beast_matcher = on_command("讨伐终焉巨兽", aliases={"攻击巨兽", "讨伐"}, priority=4, block=True)

@attack_beast_matcher.handle()
@log_item_stats # 为未来的奖励发放做准备
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    boss_data = get_or_set_world_boss_data()
    if not boss_data.get('is_active', False):
        await matcher.finish("巨兽尚未降临，世界暂时是和平的。和年年一起享受这片刻的宁静吧。")
        return
        
    # 冷却检查
    last_attack_time = user.get('last_world_boss_attack_time', 0)
    current_time = time.time()
    if current_time - last_attack_time < WORLD_BOSS_ATTACK_COOLDOWN:
        remaining = int(WORLD_BOSS_ATTACK_COOLDOWN - (current_time - last_attack_time))
        hours, rem = divmod(remaining, 3600)
        minutes, _ = divmod(rem, 60)
        await matcher.finish(
            "年年一屁股坐上你的靴尖，张开双臂不许你往前："
            f"“刚才那一爪把本小姐的尾巴都震麻啦。再歇 {int(hours)}小时"
            f"{int(minutes)}分钟！”\n"
            "她悄悄把脑袋靠上你的膝盖：“这不是偷懒，是决战前的猫咪充电。”"
        )
        return
        
    # 计算伤害 (基于羁绊之力，并加入了随机性和保底值)
    bond_power = calculate_bond_power(user)
    damage_dealt = int(bond_power * 5 * random.uniform(0.9, 1.1) + random.randint(1000, 5000))


# 信标触发判定
    inventory = user.get('inventory', [])
    consumed_boss_items = []
    super_weapon_used = False
    aris_tuner_used = False
    actual_percent = 0.0
    
    # 机制1：检测是否拥有“被揉皱的‘世界毁灭’原稿” (100倍伤害)
    if "被揉皱的“世界毁灭”原稿" in inventory:
        consumed_boss_items.append("被揉皱的“世界毁灭”原稿")
        damage_dealt *= 100
        super_weapon_used = True
    
    # 机制2：检测是否有 Dr. Aris 留下的调律器 (1%~5%最大生命值真实伤害)
    if "阿丽斯的“星音”调律器" in inventory:
        consumed_boss_items.append("阿丽斯的“星音”调律器")
        actual_percent = random.uniform(0.01, 0.05)
        true_damage = int(boss_data['max_hp'] * actual_percent)
        damage_dealt += true_damage  # 真实伤害与基础(或100倍)伤害叠加
        aris_tuner_used = True

    user_name = event.sender.card or event.sender.nickname
    try:
        attack_result = attack_world_boss(
            user_id, user_name, damage_dealt, current_time,
            WORLD_BOSS_ATTACK_COOLDOWN, boss_data.get('spawn_time', 0),
            consumed_boss_items,
        )
    except ValueError as exc:
        if "cooldown" in str(exc):
            await matcher.finish(
                "年年抱住你抬起的手臂，累得尾巴尖都垂下来了："
                "“刚才那一击已经打中啦，不许假装没看见又来一次。"
                "陪本小姐喘口气，再去揍它！”"
            )
        else:
            await matcher.finish(
                "年年冲到半路，巨兽的影子却先被别处的光撞歪了。"
                "她立刻把你要用的东西抱回怀里："
                "“这次没消耗道具，也没记休息时间。"
                "等它站稳，本小姐再陪你狠狠干一爪！”"
            )
        return
    boss_data = attack_result['boss']
    for item_name in consumed_boss_items:
        consume_item(item_name, 1)
    
# 根据触发的道具动态组合战斗文本
    if aris_tuner_used and super_weapon_used:
        attack_text = (
            f"你拿出了【阿丽斯的“星音”调律器】。那股像糖果般熟悉的甜香，让年年颤抖的身体稍微平复了一些。\n"
            f"“呜……才、才不要这种坏结局！”她死死抓着你的衣角，眼角挂着泪花，却闭着眼睛胡乱地将那团【被揉皱的“世界毁灭”原稿】砸向巨兽，“两脚兽你说过，我是你最喜欢的礼物对吧？本小姐才不会让这个丑八怪把你抢走呢！”\n"
            f"你默契地调动起全部羁绊之力化为火焰，将写满绝望的剧本瞬间烧毁！跨越法则的火焰与调律器的‘星音’频率产生了极致共鸣！\n"
            f"（奇迹发生！原稿的100倍羁绊伤害与遗物的 {actual_percent * 100:.2f}% 最大生命值削减同时触发，降下了不可名状的恐怖打击！）"
        )
    elif aris_tuner_used:
        attack_text = (
            f"你拿出了【阿丽斯的“星音”调律器】。那股像糖果般熟悉的甜香，让年年颤抖的身体稍微平复了一些。\n"
            f"“呜……这个味道……”她死死抓着你的衣角，眼眶红红的，却努力不让自己哭出来，“两脚兽，你说过我是你最喜欢的礼物……所以，就算再害怕，我也要和你一起打败它！”\n"
            f"调律器发出了温柔却坚定的‘星音’频率，与终焉巨兽体内狂暴的混沌能量产生了逆向共鸣！\n"
            f"（奇迹发生！阿丽斯的遗物让巨兽赖以维系形体的法则轰然松脱，直接瓦解了它 {actual_percent * 100:.2f}% 的最大生命值！）"
        )
    elif super_weapon_used:
        attack_text = (
            f"“才、才不要这种坏结局！”年年吓得尾巴都炸毛了，但还是咬着牙，将那团【被揉皱的“世界毁灭”原稿】狠狠砸向巨兽，“我们的故事，还要一起吃好多好多小鱼干呢！”\n"
            f"你默契地调动起全部羁绊之力化为火焰，将这写满绝望的剧本瞬间烧成灰烬！\n"
            f"失去‘命运’庇护的巨兽发出了恐惧的哀鸣，你们的攻击跨越了法则的限制，对它造成了突破次元的恐怖打击！"
        )
    else:
        attack_text = "虽然面对这恐怖的巨兽，年年害怕得躲在你身后，死死抓紧了你的衣角，但只要感受到你的温度，她便鼓起勇气释放出全部的羁绊之力，化作一道光柱轰向巨兽！"
    
    # 向玩家发送最终攻击反馈
    await matcher.send(
        f"“为了我们的小鱼干……不对，为了我们的家园，喵啊——！”\n"
        f"{attack_text}\n\n"
        f"💥 你对【{boss_data['name']}】造成了 {damage_dealt:,} 点伤害！💥\n\n"
        f"（巨兽发出痛苦的咆哮，但它的身躯依然耸立。剩余HP: {boss_data['current_hp']:,}）"
    )
    milestone = attack_result.get('milestone')
    if milestone is not None:
        milestone_msg = (
            f"【讨伐战报】\n"
            f"在所有英雄的奋力攻击下，【{boss_data['name']}】的生命值已跌破 {int(milestone*100)}%！\n"
            f"“有效果了！大家加把劲，胜利就在眼前！”年年为大家呐喊助威！"
        )
        from common.config import GROUPS_FOR_BROADCAST
        for group_id in GROUPS_FOR_BROADCAST:
            try:
                await bot.send_group_msg(group_id=int(group_id), message=milestone_msg)
            except Exception:
                pass
    # 检查是否完成最后一击
    if attack_result['defeated']:
        await _resolve_beast_defeat(bot, event, boss_data)


async def _resolve_beast_defeat(bot: Bot, event: GroupMessageEvent, boss_data: dict):
    """
    终焉巨兽被击败后，生成待领取奖励。
    """
    final_blow_user_id = str(event.user_id)
    final_blow_user_name = event.sender.card or event.sender.nickname
    beast_name = boss_data['name']

    print(f"[终焉巨兽] {beast_name} 已被击败！开始准备奖励...")

    await grant_achievement(bot, event, final_blow_user_id, "世界拯救者")
    
    # 生成奖励结算结果。
    # 将奖励写入待领取记录。
    _prepare_rewards_for_claiming(boss_data, is_victory=True, final_blow_user_id=final_blow_user_id)

    # 广播胜利结果和奖励领取方式。
    from common.config import GROUPS_FOR_BROADCAST
    victory_message = (
        f"🎉🎉🎉【【【史诗级胜利】】】🎉🎉🎉\n\n"
        
        f"在英雄【{final_blow_user_name}】的最后一击下，【{beast_name}】那庞大的身躯终于轰然倒塌！\n\n"
        f"“我们...做到了...？”年年瘫坐在地上，大口喘着气，随即露出了一个灿烂的笑容，“我们做到了！两脚兽！我们和大家一起，守护了我们的世界！”\n"
        f"她跳起来紧紧地抱住了你，激动地喊道：“这是我们所有人的胜利！”\n\n"
        # 提示领取奖励的指令
        f"‼️【奖励领取通知】‼️\n所有参与讨伐的英雄，请使用指令「/领取讨伐奖励」来获取属于你的战功嘉奖！"
    )
    # 广播循环逻辑保持不变。
    for group_id in GROUPS_FOR_BROADCAST:
        try:
            await bot.send_group_msg(group_id=int(group_id), message=victory_message)
            await asyncio.sleep(1)
        except Exception as e:
            print(f"向群 {group_id} 发送巨兽胜利喜报失败: {e}")

    print(f"[终焉巨兽] 结算完毕，世界危险等级已重置为10。")


# 定时检查任务
@scheduler.scheduled_job("interval", minutes=30, id="world_boss_check_job")
async def check_world_boss_status():
    boss_data = get_or_set_world_boss_data()
    if not boss_data.get('is_active', False):
        if (boss_data.get("rewards_prepared") is False and
                (boss_data.get("current_hp", 1) <= 0 or boss_data.get("expired", False))):
            _prepare_rewards_for_claiming(
                boss_data,
                is_victory=not boss_data.get("expired", False),
                final_blow_user_id=boss_data.get("final_blow_user_id"),
            )
        return

    current_time = time.time()
    server_stats_table = db.table('server_stats')
    
    # 检查是否超时（讨伐失败）
    if current_time >= boss_data.get('despawn_time', float('inf')):
        claimed_boss = expire_world_boss(boss_data.get('spawn_time', 0))
        if claimed_boss is None:
            return
        boss_data = claimed_boss
        beast_name = boss_data['name']
        print(f"[终焉巨兽] {beast_name} 已消失，讨伐失败。")
        bot = nonebot.get_bot()
        from common.config import GROUPS_FOR_BROADCAST
        
        failure_message = (
            f"【世界灾难速报】\n\n"
            f"【{beast_name}】在肆虐之后，它的气息...消失了。它并没有被击败，只是返回了虚无的维度。\n\n"
            f"“我们...失败了...”年年低着头，声音里充满了失落与不甘，“对不起...是我们还不够强...让家园遭受了重创...”\n\n"
            f"虽然我们未能阻止它，但每一位英雄的奋战都为这个世界争取了喘息之机。\n"
            # 将旧的文本替换为新的指令引导。
            f"‼️【慰问物资通知】‼️\n所有参与者，请使用指令「/领取讨伐奖励」来获取你的慰问物资。请重整旗鼓，为了不再经历这样的悲剧而变强吧！"
        )
        # 广播循环逻辑保持不变。
        for group_id in GROUPS_FOR_BROADCAST:
            try:
                await bot.send_group_msg(group_id=int(group_id), message=failure_message)
            except Exception as e:
                print(f"向群 {group_id} 发送巨兽讨伐失败消息失败: {e}")
        
        # 步骤b：调用“奖励打包”函数，将安慰奖存入数据库。
        # 将奖励写入待领取记录。
        _prepare_rewards_for_claiming(boss_data, is_victory=False)

        return
        


claim_reward_matcher = on_command("领取讨伐奖励", aliases={"领取boss奖励"}, priority=5, block=True)

@claim_reward_matcher.handle()
@log_item_stats # 使用经济统计装饰器，确保发放的物品被正确记录到日志。
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    """
    增处理玩家主动领取世界Boss奖励的逻辑。
    """
    user_id = str(event.user_id)
    
    try:
        claim_result = claim_world_boss_reward(user_id)
    except LookupError:
        await matcher.finish("你好像没有参与上次的讨伐战，这次没有你的奖励哦。下次要加油呀！")
        return
    except ValueError as exc:
        if "already claimed" in str(exc):
            await matcher.finish("你已经领取过这次的奖励啦，不要太贪心哦！")
        else:
            await matcher.finish("当前没有可以领取的讨伐奖励哦。")
        return
    user_reward_info = claim_result['reward']
    reward_package = user_reward_info.get("package", [])
    for reward_type, name, quantity in reward_package:
        if reward_type == "item" and name != "裂隙碎片":
            produce_item(name, quantity)
    
    # 步骤6：回复玩家，告诉他领取成功和详细的奖励内容。
    boss_name = claim_result.get("boss_name", "巨兽")
    summary_text = user_reward_info.get("summary_text", "一堆好东西！")
    
    response = (
        f"【{boss_name} 讨伐奖励发放】\n"
        f"辛苦了，英雄！你的贡献已被铭记，这是属于你的荣耀：\n\n"
        f"{summary_text}\n\n"
        f"（所有奖励已发放到你的账户和背包，快去看看吧！）"
    )
    await matcher.finish(response)


# 指令裂隙勘探 (由“裂隙透视镜”解锁)
prospect_matcher = on_command("勘探裂隙", aliases={"裂隙勘探"}, priority=5, block=True)


def _rift_prospect_date() -> str:
    """透镜在本地时间 05:00 恢复下一次充能。"""
    return (datetime.now() - timedelta(hours=5)).date().isoformat()


def _prospect_quantity(minimum: int, maximum: int) -> str:
    minimum, maximum = int(minimum), int(maximum)
    return f"×{minimum}" if minimum == maximum else f"×{minimum}~{maximum}"


def _prospect_probability(chance: float) -> str:
    percent = max(0.0, min(100.0, float(chance) * 100.0))
    decimals = 2 if 0 < percent < 1 else 1
    return f"{percent:.{decimals}f}".rstrip("0").rstrip(".") + "%"


def _prospect_danger_label(monster_id: str, monster: dict, floor: int) -> str:
    if monster_id == "sentient_mistake":
        maximum = {10: 500, 18: 1000, 23: 1500}.get(int(floor), 500)
        return f"危险等级 150~{maximum}，气息会乱跳"
    if monster_id == "doppelganger":
        return (
            f"危险等级 至少{int(monster['difficulty'])}，"
            "还会学着你的气势长大"
        )
    return f"危险等级 {int(monster['difficulty'])}"


def _append_known_floor_loot(
    lines: list[str], known_items: set[str], floor_data: dict,
) -> bool:
    """追加玩家已知的楼层掉落，返回是否仍有隐藏内容。"""
    hidden = False
    loot_event = floor_data.get("loot_events", {})
    special_loot = loot_event.get("special_loot", {})
    for item_name, quantity, chance in loot_event.get("loot", []):
        if item_name in special_loot:
            continue
        if item_name in known_items:
            lines.append(
                f"  {item_name} ×{int(quantity)}｜"
                f"{_prospect_probability(chance)}"
            )
        else:
            hidden = True
    for config in special_loot.values():
        for item_name, quantity, chance in config.get("loot", []):
            if item_name in known_items:
                lines.append(
                    f"  {item_name} ×{int(quantity)}｜"
                    f"{_prospect_probability(chance)}"
                )
            else:
                hidden = True
    return hidden


@prospect_matcher.handle()
async def handle_prospect_rift(
    bot: Bot, event: GroupMessageEvent, matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if "裂隙透视镜" not in user.get('inventory', []):
        await matcher.finish(
            "年年把两只小手圈成望远镜，努力看了半天，最后红着脸放下："
            "“什、什么都没有！才不是本小姐眼神不好，是你还没把那面特殊镜子带回来啦。”"
        )
        return

    requested = args.extract_plain_text().strip()
    max_floor_explored = int(user.get("rift_floor", 0))
    if not requested:
        if str(user.get("last_rift_prospect_date", "")) == _rift_prospect_date():
            await matcher.finish(
                "透视镜里的星光已经抱着尾巴睡着啦。\n"
                "年年小心把镜子盖进怀里，压低声音凶你："
                "“今天那一眼已经用过了。明早五点再来，不许吵醒它——"
                "也不许说本小姐是在陪它睡！”"
            )
            return
        await matcher.finish(
            "年年把透视镜举到左眼前，又故意用尾巴遮住另一只眼："
            "“本小姐每天只能替镜子叫醒一次星光，一次也只看一层。"
            f"你已经走到第 {max_floor_explored} 层啦——"
            "用「/勘探裂隙 层数」悄悄告诉我要看哪里。”"
        )
        return
    try:
        floor_num = int(requested)
    except ValueError:
        await matcher.finish(
            "年年用爪尖在镜面上写了个歪歪的小数字，又把镜子推到你鼻尖前："
            "“要写楼层数字啦，比如「/勘探裂隙 7」。"
            "本小姐可不会替笨蛋猜谜语！”"
        )
        return
    if (
        floor_num <= 0
        or floor_num not in RIFT_FLOORS
        or floor_num > max_floor_explored
    ):
        await matcher.finish(
            "镜面没有亮。年年收回爪子：“这一层现在看不了喵。”"
        )
        return

    prospect_date = _rift_prospect_date()
    try:
        claim_daily_rift_prospect(
            user_id, prospect_date=prospect_date, floor=floor_num
        )
    except ValueError as error:
        if "already used today" in str(error):
            await matcher.finish(
                "透视镜里的星光已经睡成了一小团。\n"
                "年年把它抱回怀里，耳朵软软地垂下来："
                "“今天那一眼已经给你啦。明早五点再来叫醒它——"
                "才、才不是本小姐也想陪你继续看！”"
            )
        await matcher.finish(
            "年年刚把镜子举起来，镜中那条路就悄悄挪开了。"
            "她不服气地用尾巴拍了拍镜框："
            "“这次不算！重新看看你已经走过哪一层，再叫本小姐。”"
        )
        return

    snapshot = get_rift_discovery_snapshot(user_id)
    known_items = set(snapshot.get("items", []))
    known_monsters = set(snapshot.get("monsters", []))
    floor_data = RIFT_FLOORS[floor_num]
    lines = [
        f"🔭【第 {floor_num} 层·{floor_data['name']}】",
        "年年把透视镜贴到蓝眸前，尾巴悄悄圈住你的手腕：",
        "“只给你看本小姐亲眼认得的东西。没见过的名字，谁也别想从镜子嘴里撬出来！”",
        "",
        "🐾【镜中的脚步声】",
    ]
    monster_ids = list(floor_data.get("monsters", []))
    boss_id = floor_data.get("boss")
    if boss_id:
        monster_ids.append(boss_id)
    for monster_id in dict.fromkeys(monster_ids):
        monster = MONSTERS.get(monster_id)
        if not monster:
            continue
        monster_name = (
            monster["name"]
            if monster_id in known_monsters
            else "还没正面撞见过的影子"
        )
        lines.append(
            f"\n{monster_name}｜"
            f"{_prospect_danger_label(monster_id, monster, floor_num)}"
        )
        hidden_loot = False
        visible_loot = False
        for item_name, chance, min_q, max_q in monster.get("loot_table", []):
            if item_name in known_items:
                visible_loot = True
                lines.append(
                    f"  {item_name} {_prospect_quantity(min_q, max_q)}"
                    f"｜{_prospect_probability(chance)}"
                )
            else:
                hidden_loot = True
        if hidden_loot:
            lines.append("  还有没被你带回过家的气味，名字藏住啦")
        elif not visible_loot:
            lines.append("  镜面没有闻到会留下来的东西")

    floor_loot_lines = []
    hidden_floor_loot = _append_known_floor_loot(
        floor_loot_lines, known_items, floor_data
    )
    if floor_loot_lines or hidden_floor_loot:
        lines.extend(["", "✨【角落里的亮光】"])
        lines.extend(floor_loot_lines)
        if hidden_floor_loot:
            lines.append("  还有一小团陌生的亮光，等你亲手把它捡起来")
    lines.extend([
        "",
        "年年放下镜子，偷偷揉了揉发酸的眼睛，却还要神气地扬起下巴：",
        "“今天就看到这里！概率和数量只认你真正见过的东西，"
        "剩下的秘密要陪本小姐亲自去抓。"
        "镜上的机会按平常运气算，临时祝福还会偷偷加码哦。”",
    ])
    try:
        await bot.send(event, "\n".join(lines))
    except Exception as error:
        refund_daily_rift_prospect(
            user_id, prospect_date=prospect_date, floor=floor_num
        )
        print(f"发送裂隙勘探报告失败: {type(error).__name__}: {error}")
        await matcher.finish(
            "镜面刚亮就被裂隙挠花了。年年急忙把今天那点星光塞回镜框："
            "“刚才不算！本小姐没有吞你的次数，等镜面安静了再照一次。”"
        )
        return
    prospect_progress = record_rift_prospect_success(
        user_id, floor=floor_num
    )
    if int(prospect_progress["distinct_count"]) >= 3:
        recipe = discover_home_furniture_recipe(
            user_id, recipe_name="以太观景窗"
        )
        if recipe["discovered"]:
            try:
                await bot.send(
                    event,
                    "镜面暗下去以后，三段不同的星路却没有消失，"
                    "反而在年年的小本本上拼成了一扇窗。\n"
                    "【发现家园手作：以太观景窗】\n"
                    "她赶紧用尾巴压住纸页，得意地露出小虎牙："
                    "“哼哼，路看得够多，连远方都会自己来敲本小姐的窗啦！”",
                )
            except Exception as error:
                print(
                    "发送以太观景窗配方发现消息失败: "
                    f"{type(error).__name__}: {error}"
                )
    await grant_achievement(bot, event, user_id, "深渊窥探者")


# ---
# 黑市置换系统 (冗余材料回收)
# ---

exchange_matcher = on_command("黑市置换", aliases={"材料置换"}, priority=5, block=True)

@exchange_matcher.handle()
@log_item_stats
async def handle_black_market_exchange(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    """
    处理黑市置换逻辑。允许使用低级材料+碎片换取高级材料。
    """
    from .rift_data import EXCHANGE_RECIPES
    
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    input_text = args.extract_plain_text().strip()

    # 1. 如果没有参数，显示置换列表
    if not input_text:
        response = "--- 🎩 裂隙黑市置换 🎩 ---\n“嘘...别嫌手续费黑，你手里那些没用的低级垃圾，除了我这儿，谁还会要呢？嘿嘿...”\n--------------------\n"
        for target_name, recipe in EXCHANGE_RECIPES.items():
            materials_str = " + ".join([f"【{m}】x{q}" for m, q in recipe["materials"].items()])
            response += f"▶️ 【{target_name}】 (产出: {recipe['yield_item']} x{recipe['yield_qty']})\n"
            response += f"   - 需求: {materials_str}\n"
            response += f"   - 手续费: {recipe['cost']} 裂隙碎片\n\n"
        
        response += "--------------------\n使用「/黑市置换 [名称] [数量]」来进行交易吧！(数量可选)"
        await matcher.finish(response)
        return

    # 2. 解析输入（物品名 + 数量）防呆处理
    parts = input_text.split()
    target_package_name = ""
    quantity = 1

    if len(parts) > 1 and parts[-1].isdigit():
        try:
            parsed_quantity = int(parts[-1])
            if parsed_quantity > 0:
                quantity = parsed_quantity
                target_package_name = " ".join(parts[:-1])
            else:
                await matcher.finish("“诶？置换的数量必须是大于0的整数哦！”")
                return
        except ValueError:
            target_package_name = input_text
    else:
        target_package_name = input_text

    # 3. 查找配方 (支持模糊匹配)
    recipe = EXCHANGE_RECIPES.get(target_package_name)
    if not recipe:
        for name, r in EXCHANGE_RECIPES.items():
            if target_package_name in name or target_package_name in r['yield_item']:
                recipe = r
                target_package_name = name
                break

    if not recipe:
        await matcher.finish("“黑市商人摇了摇头，表示没有你要换的这种东西。”")
        return

    # 4. 检查碎片和材料是否足够
    total_cost = recipe['cost'] * quantity
    fragments = user.get('rift_fragments', 0)
    
    if fragments < total_cost:
        await matcher.finish(f"“手续费不够哦！置换 {quantity} 份【{target_package_name}】需要 {total_cost} 碎片，你还差 {total_cost - fragments} 碎片。”")
        return

    inventory = user.get('inventory', [])
    missing_materials = []
    for material, required_qty in recipe['materials'].items():
        total_required = required_qty * quantity
        current_count = inventory.count(material)
        if current_count < total_required:
            missing_materials.append(f"【{material}】(需要 {total_required}，还差 {total_required - current_count})")

    if missing_materials:
        await matcher.finish(f"“材料不够呢...”年年清点了你的背包，“我们还缺少：{', '.join(missing_materials)}。”")
        return

    # 5. 扣除材料和碎片，执行置换
    for material, required_qty in recipe['materials'].items():
        total_required = required_qty * quantity
        consume_item(material, total_required)
        for _ in range(total_required):
            inventory.remove(material)

    yield_item = recipe['yield_item']
    total_yield = recipe['yield_qty'] * quantity
    produce_item(yield_item, total_yield)
    for _ in range(total_yield):
        inventory.append(yield_item)

    new_fragments = fragments - total_cost
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'rift_fragments': new_fragments
    })

    await matcher.finish(f"✨置换成功！✨\n消耗了 {total_cost} 碎片作为手续费。\n黑市商人递给你了 {total_yield} 个【{yield_item}】，并掂了掂手里的碎片嗤笑道：“真是个大客户，随时欢迎再拿垃圾来换哦！”")
