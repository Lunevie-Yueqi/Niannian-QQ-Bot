"""UR 长线目标：三件法则组件与【时光之轮】。

三个组件都是独立 UR。完整轮只因当前稀有度上限仍叫 UR，实际造价、
获取跨度与能力消耗均按超越普通 UR 的长期创世项目设计。
"""
import copy
import datetime
import random
import time

from nonebot import get_bot, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.matcher import Matcher
from nonebot.params import CommandArg

from common.config import bot_state, refresh_bot_state_cache, save_bot_state
from common.data_manager import (
    commit_progression_operation,
    consume_item,
    expire_acheron,
    get_or_create_user,
    log_item_stats,
    produce_item,
    settle_acheron_attack,
    settle_acheron_claim,
    settle_acheron_summon,
    update_user_assets_hybrid,
)
from common.service_registry import get_service, register_service
from common.time_wheel_rules import (
    ACHERON_CALIBRATIONS,
    ACHERON_ATTACK_COOLDOWN,
    ACHERON_ATTACK_FRAGMENT_COST,
    ACHERON_DURATION_SECONDS,
    ACHERON_FUTURE_ACTIONS,
    ACHERON_MAX_HP,
    ACHERON_MIN_PARTICIPANTS,
    ACHERON_OVERCLOCK_COOLDOWN,
    ACHERON_RECOMMENDED_BOND,
    ACHERON_REWARD_DAMAGE,
    ACHERON_REWARD_TIME_SAND,
    ACHERON_SUMMON_COST,
    ACHERON_WATCH_DAMAGE_MULTIPLIER,
    ACHERON_WATCH_DURATION,
    ACHERON_WATCH_SUPPORT_SCORE,
    DISLOCATED_GEAR,
    FATE_REQUIREMENTS,
    HUB_FORGE_COST,
    PARADOX_POINTER,
    POINTER_WEAVE_COST,
    SLEEPING_HUB,
    TIME_WHEEL,
    TIME_WHEEL_ABILITIES,
    TIME_WHEEL_COMPONENTS,
    TIME_WHEEL_CREATION_COST,
    acheron_can_fall,
    acheron_damage_multiplier,
    acheron_phase,
    calculate_acheron_damage,
    fate_progress,
    missing_cost,
)
from plugins.rift_purification import calculate_bond_power
from plugins.achievements import grant_achievement


def _format_cost(cost: dict) -> str:
    parts = [f"{name}×{quantity}" for name, quantity in cost.get("items", {}).items()]
    if cost.get("rift_fragments"):
        parts.append(f"裂隙碎片×{cost['rift_fragments']:,}")
    if cost.get("fish"):
        parts.append(f"小鱼干×{cost['fish']:,}")
    return "、".join(parts)


def _format_missing(missing: dict[str, int]) -> str:
    return "、".join(f"{name}还差{quantity:,}" for name, quantity in missing.items())


def _record_cost(cost: dict, result_item: str | None = None, result_quantity: int = 1) -> None:
    for item_name, quantity in cost.get("items", {}).items():
        consume_item(item_name, quantity)
    if cost.get("rift_fragments"):
        consume_item("裂隙碎片", cost["rift_fragments"])
    if cost.get("fish"):
        consume_item("小鱼干", cost["fish"])
    if result_item:
        produce_item(result_item, result_quantity)


def _settle_recipe(user_id: str, user: dict, cost: dict, result: str, reason: str) -> None:
    commit_progression_operation(
        user_id,
        consume_items=cost["items"],
        grant_items={result: 1},
        fish_delta=-int(cost.get("fish", 0)),
        rift_fragments_delta=-int(cost.get("rift_fragments", 0)),
        reason=reason,
    )
    _record_cost(cost, result)


time_wheel_status = on_command("时光之轮", aliases={"时光之轮状态"}, priority=5, block=True)
forge_hub = on_command("铸造岁月轮毂", aliases={"锻造岁月轮毂"}, priority=5, block=True)
weave_pointer = on_command("编织悖论指针", aliases={"锻造悖论指针"}, priority=5, block=True)
summon_acheron = on_command("召唤零时巨像", priority=5, block=True)
acheron_status = on_command("零时巨像", aliases={"零时巨像状态"}, priority=5, block=True)
attack_acheron = on_command("挑战零时巨像", aliases={"攻击零时巨像"}, priority=5, block=True)
claim_acheron = on_command("领取星轨齿轮", priority=5, block=True)
turn_wheel = on_command("拨动时光之轮", aliases={"使用时光之轮"}, priority=5, block=True)


@time_wheel_status.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    inventory = user.get("inventory", [])
    owned = [item for item in (*TIME_WHEEL_COMPONENTS, TIME_WHEEL) if item in inventory]
    lines = [
        "⌛ 群星工房·未完成的钟面",
        (
            "已经回应你的遗物："
            + "、".join(f"【{item}】" for item in owned)
            if owned
            else "钟面仍被星尘遮住。你尚未带来能让它开口的法则遗物。"
        ),
    ]
    if SLEEPING_HUB in inventory:
        lines.append("【岁月微场】/打工 冷却缩短 10%，/签到 当日基础收获提高 10%。")
    if DISLOCATED_GEAR in inventory:
        lines.append("【星轨折跃】/裂隙探索 基础碎片提高 12%，重复挑战阿刻戎伤害提高 10%。")
    if PARADOX_POINTER in inventory:
        lines.append("【命运偏针】农场高品质判定额外提高；它只把命运轻轻推向较好的那一侧。")
    if owned and TIME_WHEEL not in inventory:
        lines.extend([
            "",
            "年年把耳朵贴近钟面，只听见断断续续的潮声："
            "“它们好像在等什么……嘘，先别吵。等那阵潮声自己靠近一点，我们就能听清了喵。”",
        ])
    if TIME_WHEEL in inventory:
        lines.extend([
            "",
            "可拨动法则：万物催熟、赎罪回溯、岁月流金、命运锚定、命运回溯、时空撕裂·旅商、时空撕裂·黑市。",
            "“先说好喵，轮子不是许愿机！每转一次，都得把别处的时间还回去……小鱼干也得还，尤其是小鱼干！”",
        ])
    await matcher.finish("\n".join(lines))


@forge_hub.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if SLEEPING_HUB in user.get("inventory", []):
        await matcher.finish("那枚沉重的轮毂已经躺在背包里啦。年年费劲地推了它一下，轮毂纹丝不动：“不、不许笑！是它把岁月压得太沉，又不是本小姐力气小喵！”")
    if int(user.get("rift_floor", 0)) < 20:
        await matcher.finish(
            "群星熔炉里只有尚未熄灭的余烬。年年伸爪试了试温度，"
            "又很快缩回来：“它现在还不认识我们。走吧，裂隙更深处也许会留下答案喵。”"
        )
    missing = missing_cost(
        user.get("inventory", []), user.get("fish_count", 0),
        user.get("rift_fragments", 0), HUB_FORGE_COST,
    )
    if missing:
        await matcher.finish(
            "年年把清单摊在熔炉旁，用铅笔圈住还没凑齐的几项。\n\n"
            "🔧【岁月轮毂】\n\n"
            f"完整材料：{_format_cost(HUB_FORGE_COST)}\n\n"
            f"还缺：{_format_missing(missing)}\n\n"
            "“先找圈起来的这些。东西齐了再点火，不然炉子只会把我们的胡子烤卷——你没有胡子？那就烤你的头发！”"
        )
    _settle_recipe(user_id, user, HUB_FORGE_COST, SLEEPING_HUB, "time_wheel_hub_forge")
    await grant_achievement(
        get_bot(), event, user_id, "岁月有了第一道轮廓"
    )
    await matcher.finish(
        "【群星锻造完成：沉睡的岁月轮毂】\n"
        "九十九枚机械齿轮并没有同时转动。它们先是沉默，随后像九十九段被遗忘的人生那样，一枚接一枚地咬合。\n"
        "年年把爪子贴在冰冷的外壳上，忽然安静了很久：“它在走……可它没有指针。真奇怪，明明还没有开始，为什么我会觉得，它已经等了我们很久很久呢？”\n\n"
        "【岁月微场】：持有时，/打工 基础冷却缩短 10%；/签到 的当日基础收获提高 10%。"
    )


@weave_pointer.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if PARADOX_POINTER in user.get("inventory", []):
        await matcher.finish("【悖论的游丝指针】已经在你手中。它偶尔会指向年年藏小鱼干的地方——然后被她心虚地一爪按住。")
    progress = fate_progress(user)
    if not all(done for _current, _target, done in progress.values()):
        await matcher.finish(
            "几缕细得几乎看不见的光从指间滑走，怎么也织不成形。"
            "年年追着那点微光看了很久：“它记得的不是某一场胜负，"
            "而是我们一起过完的许多个普通日子。还早呢，慢慢走吧喵。”"
        )
    missing = missing_cost(
        user.get("inventory", []), user.get("fish_count", 0),
        user.get("rift_fragments", 0), POINTER_WEAVE_COST,
    )
    if missing:
        await matcher.finish(
            "年年把细线绕上指尖，刚拉到一半，缺口处便“啪”地散开了。\n\n"
            "🧵【悖论指针】\n\n"
            f"完整材料：{_format_cost(POINTER_WEAVE_COST)}\n\n"
            f"还缺：{_format_missing(missing)}\n\n"
            "“线不够就先停手。再硬拽下去，指针没织出来，本小姐倒要先被缠成毛线球了。”"
        )
    _settle_recipe(user_id, user, POINTER_WEAVE_COST, PARADOX_POINTER, "time_wheel_pointer_weave")
    await grant_achievement(
        get_bot(), event, user_id, "针尖朝向有你的明天"
    )
    await matcher.finish(
        "【命运编织完成：悖论的游丝指针】\n"
        "钓线、炊烟、裂隙的伤口、一次次签到留下的日期……那些看似毫无关系的生活，被三十根命运丝线穿在了一起。\n"
        "年年别过脸，小声嘟囔：“所谓命运，也不过是你这个笨蛋每天都回来一点点。才、才没有很感动喵。”\n\n"
        "【命运偏针】：农场收获的高品质判定获得额外加成。"
    )


def _acheron() -> dict:
    return copy.deepcopy(dict(bot_state.get("time_wheel_acheron") or {}))


@summon_acheron.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    now = time.time()
    boss = _acheron()
    if boss.get("active") and now < float(boss.get("expires_at", 0)):
        await matcher.finish("裂隙深处已经有一座巨像睁开了眼。先去 /挑战零时巨像，别再撕第二道口子啦——年年的尾巴已经炸成蒲公英了喵！")
    if SLEEPING_HUB not in user.get("inventory", []):
        await matcher.finish(
            "裂隙深处没有回应，只有一阵很慢、很远的回声。"
            "年年侧耳听了片刻，把你往回拉了拉：“现在还没有路。"
            "等那只看不见的钟愿意开口，我们自然会听见喵。”"
        )
    if int(user.get("rift_floor", 0)) < 20:
        await matcher.finish("十二张地图在你手里彼此排斥。眼前的裂隙还没有留下足以让它们彼此咬合的坐标伤痕。")
    missing = missing_cost(
        user.get("inventory", []), user.get("fish_count", 0),
        user.get("rift_fragments", 0), ACHERON_SUMMON_COST,
    )
    if missing:
        await matcher.finish(
            f"【零时坐标阵】需要：{_format_cost(ACHERON_SUMMON_COST)}\n"
            f"目前缺口：{_format_missing(missing)}\n\n"
            "这十二张藏宝图不是门票，而是十二块互相矛盾的深层坐标。只有把它们全部烧进阵里，那个不属于任何时刻的怪物才会现身。"
        )
    boss = {
        "active": True,
        "name": "零时巨像·阿刻戎",
        "max_hp": ACHERON_MAX_HP,
        "hp": ACHERON_MAX_HP,
        "spawned_at": now,
        "expires_at": now + ACHERON_DURATION_SECONDS,
        "summoner_id": user_id,
        "group_id": int(event.group_id),
        "damages": {},
        "names": {},
        "last_attacks": {},
        "attack_cooldowns": {},
        "calibrations": {},
        "future_actions": {},
        "watch_guard": None,
        "scores": {},
        "claimed": [],
        "victory": False,
    }
    try:
        settlement = settle_acheron_summon(
            user_id,
            now=now,
            boss=boss,
            cost=ACHERON_SUMMON_COST,
            required_floor=20,
            required_item=SLEEPING_HUB,
        )
    except ValueError as error:
        refresh_bot_state_cache()
        if "already active" in str(error):
            await matcher.finish(
                "两组坐标在裂隙里撞到了一起。已经有人先一步唤醒了那座巨像，"
                "你的地图和材料都没有消耗。"
            )
        await matcher.finish(
            "坐标阵在最后一刻熄灭了。年年把没有烧掉的材料一件件收回背包："
            "“有东西刚刚变了，先重新检查一下吧。还好这次什么都没丢喵。”"
        )
    _record_cost(ACHERON_SUMMON_COST)
    boss = settlement["boss"]
    refresh_bot_state_cache()
    await matcher.finish(
        "巨大的钟面从裂隙尽头缓缓升起。上面没有数字，只有一条条被划掉的未来。\n"
        "年年忽然捂住耳朵。不是因为钟声——那座钟还没有响。她只是听见那些被抹去的未来里，有无数个自己在问同一句话：这一次，也会被丢下吗？\n"
        "你握住她发凉的手。十二张地图依次燃尽，十二个错误的终点在同一处重合；遮住星光的青铜巨像终于从零点之后、黎明之前那段不存在的时间里缓缓站起。\n\n"
        "年年被轰鸣震得耳朵一抖，却还是抓住你的袖口站到了最前面。\n\n"
        "“这家伙大得太犯规了吧……喂，大家都靠近点！谁要是摔下去，就抓住旁边那只手，听见没有！”\n\n"
        "📊【零时巨像·阿刻戎】\n\n"
        f"生命：{ACHERON_MAX_HP:,}\n\n"
        "停留时间：36小时\n\n"
        f"每次挑战：裂隙碎片×{ACHERON_ATTACK_FRAGMENT_COST:,}\n\n"
        "再次挑战：90分钟\n\n"
        f"建议队伍：至少{ACHERON_MIN_PARTICIPANTS}人\n\n"
        f"建议总羁绊：约{ACHERON_RECOMMENDED_BOND:,}\n\n"
        "⚙️【可选战术】\n\n"
        "校准：稳定伤害\n\n"
        "超频：伤害提高，等待时间延长至3小时\n\n"
        "守望：为下一位不同的同伴加强攻击\n\n"
        "过去相位：投入机械齿轮、暗影晶体或破碎的梦境碎片\n\n"
        "未来相位：三名不同玩家分别完成记录过去、守住现在、选择未来\n\n"
        "年年用力拽了拽你的袖口：“规则都记住啦？那就别站在最前面挡住大家，本小姐还要找机会挠它呢！”"
    )


@acheron_status.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    boss = _acheron()
    now = time.time()
    if not boss.get("active") and not boss.get("victory"):
        if (
            SLEEPING_HUB not in user.get("inventory", [])
            and not boss.get("spawned_at")
        ):
            await matcher.finish(
                "裂隙深处只有一阵很慢、很远的回声。年年侧耳听了片刻，"
                "把你往回拉了拉：“现在还没有路。等那只看不见的钟愿意开口，我们自然会听见喵。”"
            )
        await matcher.finish(
            "零时坐标仍然沉睡。十二张深层藏宝图在钟面旁留下了浅浅的烧痕，"
            "却还没有重合成同一个终点。"
        )
    if boss.get("active") and now >= float(boss.get("expires_at", 0)):
        try:
            boss = expire_acheron(
                expected_spawned_at=float(boss.get("spawned_at", 0)),
                now=now,
            )
            refresh_bot_state_cache()
        except ValueError:
            refresh_bot_state_cache()
            boss = _acheron()
    damages = boss.get("damages", {})
    scores = boss.get("scores", {})
    ranking = sorted(damages.items(), key=lambda pair: pair[1], reverse=True)
    phase = acheron_phase(
        int(boss.get("hp", 0)), int(boss.get("max_hp", ACHERON_MAX_HP))
    )
    calibrations = dict(boss.get("calibrations") or {})
    actions = dict(boss.get("future_actions") or {})
    lines = [
        f"【{boss.get('name', '零时巨像·阿刻戎')}】",
        f"状态：{'讨伐完成' if boss.get('victory') else '坐标崩溃，讨伐失败' if boss.get('expired') else '战斗中'}",
        f"相位：{phase}",
        f"生命：{max(0, int(boss.get('hp', 0))):,}/{int(boss.get('max_hp', ACHERON_MAX_HP)):,}",
        f"参战者：{len(damages)}（终局最低需要 {ACHERON_MIN_PARTICIPANTS} 人）",
        "过去校准：" + "、".join(
            f"{name}{min(3, int(calibrations.get(name, 0)))}/3"
            for name in ACHERON_CALIBRATIONS
        ),
        "未来刻度：" + "、".join(
            f"{action}{'✓' if action in actions else '○'}"
            for action in ACHERON_FUTURE_ACTIONS
        ),
    ]
    for index, (user_id, damage) in enumerate(ranking[:6], 1):
        lines.append(
            f"{index}. {boss.get('names', {}).get(user_id, '无名旅人')}："
            f"伤害{int(damage):,}｜贡献{int(scores.get(user_id, damage)):,}"
        )
    watch_guard = dict(boss.get("watch_guard") or {})
    if watch_guard and now < float(watch_guard.get("expires_at", 0) or 0):
        holder = boss.get("names", {}).get(
            str(watch_guard.get("owner_id", "")), "一位旅人"
        )
        lines.append(f"{holder}正替下一位同伴守着一道尚未闭合的裂口。")
    if boss.get("victory"):
        lines.append(f"贡献达到 {ACHERON_REWARD_DAMAGE:,} 的参战者可使用 /领取星轨齿轮。")
    elif phase == "过去":
        lines.append("材料校准：/挑战零时巨像 机械齿轮（或暗影晶体 / 破碎的梦境碎片）")
    elif phase == "未来" and len(actions) < 3:
        lines.append("终局校准：/挑战零时巨像 记录过去（或守住现在 / 选择未来）")
    await matcher.finish("\n".join(lines))


@attack_acheron.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    boss = _acheron()
    if not boss.get("active") and not boss.get("victory"):
        await matcher.finish(
            "裂隙深处没有传来可以追寻的钟声。年年按住你的手："
            "“别追着一条还没出现的路往前跑，会掉进黑漆漆的缝里喵。”"
        )
    expected_spawned_at = float(boss.get("spawned_at", 0) or 0)
    expected_revision = int(boss.get("revision", 0))
    now = time.time()
    if not boss.get("active") or boss.get("victory"):
        await matcher.finish("零时巨像当前并不在可挑战状态。使用 /零时巨像 查看坐标记录。")
    if now >= float(boss.get("expires_at", 0)):
        try:
            expire_acheron(
                expected_spawned_at=expected_spawned_at,
                now=now,
            )
        except ValueError:
            pass
        refresh_bot_state_cache()
        await matcher.finish("你赶到时，只看见最后一枚齿轮沉入裂隙。阿刻戎的坐标已经崩溃，这次没能追上它。")
    last_attack = float(boss.get("last_attacks", {}).get(user_id, 0))
    cooldown_until = float(
        boss.get("attack_cooldowns", {}).get(
            user_id, last_attack + ACHERON_ATTACK_COOLDOWN
        )
        or 0
    )
    if now < cooldown_until:
        remaining = int(cooldown_until - now)
        await matcher.finish(f"你与年年的共鸣还在发烫，至少再休息 {remaining // 3600}小时{remaining % 3600 // 60}分钟。强行挥刀，只会先把自己的手震碎。")
    if int(user.get("rift_fragments", 0)) < ACHERON_ATTACK_FRAGMENT_COST:
        await matcher.finish(f"每次固定阿刻戎的坐标需要裂隙碎片×{ACHERON_ATTACK_FRAGMENT_COST:,}。不是拿几块亮晶晶的小石头晃一晃就能骗过时间喵！")
    raw_action = args.extract_plain_text().strip() or "校准"
    calibration_item = None
    future_action = None
    if raw_action in ACHERON_CALIBRATIONS:
        calibration_item = raw_action
        tactic = "校准"
    elif raw_action.startswith("校准 "):
        calibration_item = raw_action[3:].strip()
        tactic = "校准"
    elif raw_action in ACHERON_FUTURE_ACTIONS:
        future_action = raw_action
        tactic = "校准"
    else:
        tactic = raw_action
    if tactic not in {"校准", "超频", "守望"}:
        await matcher.finish(
            "普通战术为【校准 / 超频 / 守望】。\n"
            "过去相位还可直接输入【机械齿轮 / 暗影晶体 / 破碎的梦境碎片】；"
            "未来相位输入【记录过去 / 守住现在 / 选择未来】。"
        )

    phase = acheron_phase(
        int(boss.get("hp", ACHERON_MAX_HP)),
        int(boss.get("max_hp", ACHERON_MAX_HP)),
    )
    calibrations = dict(boss.get("calibrations") or {})
    future_actions = dict(boss.get("future_actions") or {})
    if calibration_item:
        if calibration_item not in ACHERON_CALIBRATIONS:
            await matcher.finish("可投入的校准材料只有【机械齿轮 / 暗影晶体 / 破碎的梦境碎片】。")
        if phase != "过去":
            await matcher.finish("材料校准只在【过去相位】开放；刻度已经走过，阿刻戎不会让同一段历史被重复改写。")
        rule = ACHERON_CALIBRATIONS[calibration_item]
        current_count = int(calibrations.get(calibration_item, 0))
        if current_count >= int(rule["cap"]):
            await matcher.finish(f"【{calibration_item}】校准已达到 3/3。把材料留给别的时间线吧，年年可不准你往钟缝里硬塞喵。")
        quantity = int(rule["quantity"])
        if user.get("inventory", []).count(calibration_item) < quantity:
            await matcher.finish(f"本次【{rule['label']}】需要 {calibration_item}×{quantity}，背包数量不足。")
        calibrations[calibration_item] = current_count + 1

    actions_complete_before = (
        set(future_actions) == set(ACHERON_FUTURE_ACTIONS)
        and len(set(future_actions.values())) >= ACHERON_MIN_PARTICIPANTS
    )
    if future_action:
        if phase != "未来":
            await matcher.finish("三道终局刻度只会在【未来相位】显现。现在先把眼前这一秒守住。")
        if future_action in future_actions:
            holder = boss.get("names", {}).get(future_actions[future_action], "另一位旅人")
            await matcher.finish(f"【{future_action}】已经由{holder}完成。请选择尚未被点亮的刻度。")
        if user_id in future_actions.values():
            await matcher.finish(
                "表盘上的三道刻度同时亮了一瞬，又把你的名字弹了回来。\n\n"
                "年年用爪尖数了数空位：“你已经守住一格啦。剩下两格得让另外两个人来，不然这只破钟根本不肯走！”"
            )
        future_actions[future_action] = user_id
    elif phase == "未来" and not actions_complete_before:
        missing_actions = "、".join(
            action for action in ACHERON_FUTURE_ACTIONS if action not in future_actions
        )
        await matcher.finish(
            "阿刻戎把最后 35% 的生命藏进三条互斥的未来，普通攻击无法取得坐标。\n"
            f"尚需由不同玩家完成：【{missing_actions}】。"
        )

    watch_guard = dict(boss.get("watch_guard") or {})
    if watch_guard and now >= float(watch_guard.get("expires_at", 0) or 0):
        watch_guard = {}
        boss["watch_guard"] = None
    watch_boost_owner = None
    if tactic == "守望":
        if watch_guard:
            holder = boss.get("names", {}).get(
                str(watch_guard.get("owner_id", "")), "另一位旅人"
            )
            await matcher.finish(
                f"{holder}留下的守望仍护着下一次共鸣。"
                "先让另一位同伴接住它，再重新布下防线吧。"
            )
    elif watch_guard and str(watch_guard.get("owner_id", "")) != user_id:
        watch_boost_owner = str(watch_guard["owner_id"])

    bond_power = calculate_bond_power(user)
    participants = set(boss.get("damages", {}))
    participants.add(user_id)
    variance = 1.0 if calibration_item == "机械齿轮" else random.uniform(0.95, 1.05)
    damage = calculate_acheron_damage(
        bond_power, len(participants), tactic, variance
    )
    phase_multiplier = acheron_damage_multiplier(phase, calibrations)
    if future_action:
        # 校准行动本身仍会撼动巨像，但主要贡献是替全队固定终局坐标。
        phase_multiplier *= 0.35
    elif phase == "未来" and actions_complete_before:
        phase_multiplier *= 1.10
    damage = max(1, int(damage * phase_multiplier))
    if DISLOCATED_GEAR in user.get("inventory", []):
        damage = int(damage * 1.10)
    if watch_boost_owner:
        damage = int(damage * ACHERON_WATCH_DAMAGE_MULTIPLIER)
    consumed_items = {}
    support_score = 0
    if calibration_item:
        consumed_items[calibration_item] = int(
            ACHERON_CALIBRATIONS[calibration_item]["quantity"]
        )
        support_score = {
            "机械齿轮": 250_000,
            "暗影晶体": 350_000,
            "破碎的梦境碎片": 300_000,
        }[calibration_item]
    if future_action:
        support_score += 500_000
    if tactic == "守望":
        boss["watch_guard"] = {
            "owner_id": user_id,
            "created_at": now,
            "expires_at": now + ACHERON_WATCH_DURATION,
        }
    elif watch_boost_owner:
        boss["watch_guard"] = None
    boss.setdefault("damages", {})[user_id] = int(
        boss.get("damages", {}).get(user_id, 0)
    ) + damage
    boss.setdefault("scores", {})[user_id] = int(
        boss.get("scores", {}).get(user_id, 0)
    ) + damage + support_score
    if watch_boost_owner:
        boss.setdefault("scores", {})[watch_boost_owner] = int(
            boss.get("scores", {}).get(watch_boost_owner, 0)
        ) + ACHERON_WATCH_SUPPORT_SCORE
    boss.setdefault("names", {})[user_id] = event.sender.card or event.sender.nickname
    boss.setdefault("last_attacks", {})[user_id] = now
    boss["calibrations"] = calibrations
    boss["future_actions"] = future_actions
    boss["hp"] = int(boss.get("hp", ACHERON_MAX_HP)) - damage
    final_lock = boss["hp"] <= 0 and not acheron_can_fall(
        boss["hp"], len(participants), future_actions
    )
    if final_lock:
        boss["hp"] = 1
    elif acheron_can_fall(boss["hp"], len(participants), future_actions):
        boss["hp"] = 0
        boss["active"] = False
        boss["victory"] = True
        boss["defeated_at"] = now
    try:
        settlement = settle_acheron_attack(
            user_id,
            now=now,
            expected_spawned_at=expected_spawned_at,
            expected_revision=expected_revision,
            proposed_boss=boss,
            consume_items=consumed_items,
            fragment_cost=ACHERON_ATTACK_FRAGMENT_COST,
            base_cooldown=ACHERON_ATTACK_COOLDOWN,
            next_cooldown=(
                ACHERON_OVERCLOCK_COOLDOWN
                if tactic == "超频"
                else ACHERON_ATTACK_COOLDOWN
            ),
        )
    except ValueError as error:
        refresh_bot_state_cache()
        message = str(error)
        if "state changed" in message:
            await matcher.finish(
                "就在出手的一瞬间，另一道攻击先一步改写了刻度。"
                "本次碎片和材料都没有消耗，请重新观察巨像现在的状态。"
            )
        if "cooldown" in message:
            await matcher.finish(
                "你与年年的共鸣还没有冷却，刚才的尝试没有消耗任何材料。"
            )
        if "insufficient" in message:
            await matcher.finish(
                "年年按住了即将闭合的阵纹：“材料数目对不上喵。”"
                "本次攻击没有提交，请重新检查背包。"
            )
        await matcher.finish(
            "这次共鸣没有落进正确的刻度，碎片与材料均未消耗。"
            "请重新查看巨像状态后再试。"
        )
    boss = settlement["boss"]
    for item_name, quantity in consumed_items.items():
        consume_item(item_name, quantity)
    consume_item("裂隙碎片", ACHERON_ATTACK_FRAGMENT_COST)
    refresh_bot_state_cache()
    if boss.get("victory"):
        await matcher.finish(
            "第三道心跳落在同一拍上。没有谁喊出夸张的必杀技，也没有神明替你们收尾——只是所有人都没有松手。\n"
            "阿刻戎胸前那枚倒转了无数年的齿轮，终于发出一声很轻的“咔哒”。巨像跪进裂隙，像一段太久无人阅读的历史，安静地合上了最后一页。\n\n"
            "轰然倒塌的气浪掀起，年年猛地扑到了你身上。她顾不上整理乱掉的头发，刚站稳便回头朝大家拼命挥手：“倒啦！真的倒啦——先别抢，等本小姐把战利品数清楚！”\n\n"
            "📊【讨伐完成】\n\n"
            f"羁绊之力：{bond_power:,}\n\n"
            f"本次伤害：{damage:,}\n\n"
            f"领取要求：贡献达到{ACHERON_REWARD_DAMAGE:,}\n\n"
            "指令：/领取星轨齿轮"
        )
    if final_lock:
        incomplete = [
            action for action in ACHERON_FUTURE_ACTIONS
            if action not in future_actions
        ]
        await matcher.finish(
            "巨像的生命只剩最后一秒，却怎么也无法归零。表盘上仍有空着的刻度在等待回应。\n"
            "年年顶着裂缝往外涌的狂风，抬爪指向仍然暗着的刻度：“还差这些！快喊人来——本小姐的爪垫快撑不住啦！”\n\n"
            "⚠️【终局尚未完成】\n\n"
            f"羁绊之力：{bond_power:,}\n\n"
            f"本次伤害：{damage:,}\n\n"
            f"还缺：{'、'.join(incomplete) if incomplete else f'至少 {ACHERON_MIN_PARTICIPANTS} 个不同的名字'}"
        )
    mechanic_lines = []
    if calibration_item:
        mechanic_lines.append(
            f"材料校准【{calibration_item}】："
            f"{calibrations[calibration_item]}/3（{ACHERON_CALIBRATIONS[calibration_item]['label']}）"
        )
    if future_action:
        mechanic_lines.append(
            f"终局刻度【{future_action}】已由你点亮；"
            f"当前 {len(future_actions)}/{len(ACHERON_FUTURE_ACTIONS)}"
        )
    if tactic == "超频":
        mechanic_lines.append(
            "你把这一击压进了更短的一秒；下一次共鸣需要等待 3 小时。"
        )
    elif tactic == "守望":
        mechanic_lines.append(
            "你替下一位同伴守住了裂口；三小时内由另一人接续时，那一击会更强。"
        )
    if watch_boost_owner:
        holder = boss.get("names", {}).get(watch_boost_owner, "先前守望的旅人")
        mechanic_lines.append(
            f"你接住了{holder}留下的防线，本次共鸣被推得更深。"
        )
    next_phase = acheron_phase(
        int(boss.get("hp", 0)), int(boss.get("max_hp", ACHERON_MAX_HP))
    )
    if next_phase != phase:
        mechanic_lines.append(f"阿刻戎的表盘碎裂一层，战斗进入【{next_phase}相位】。")
    await matcher.finish(
        f"【{phase}相位｜战术：{tactic}｜羁绊之力：{bond_power:,}｜伤害：{damage:,}】\n"
        + (("\n".join(mechanic_lines) + "\n") if mechanic_lines else "")
        +
        f"阿刻戎剩余生命：{max(0, boss['hp']):,}/{ACHERON_MAX_HP:,}\n"
        f"当前参战者：{len(participants)}/{ACHERON_MIN_PARTICIPANTS}+\n\n"
        "年年抹掉脸上的灰，明明腿还在发抖，尾巴却倔强地竖着：“怕、怕又不等于要逃。你在看哪里？下一次共鸣，本猫娘还会跟上喵。”"
    )


@claim_acheron.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    boss = _acheron()
    if not boss.get("victory") and SLEEPING_HUB not in user.get("inventory", []):
        await matcher.finish(
            "掌心里没有任何齿轮回应。年年把你的手指一根根合回去："
            "“还没走到的地方，当然也没有东西可以带回来呀。”"
        )
    if not boss.get("victory"):
        await matcher.finish("阿刻戎尚未被击破，现在还没有能从它胸口取下的星轨齿轮。")
    if user_id in boss.get("claimed", []):
        await matcher.finish("你已经领取过本轮战利品。停下的星轨可不会因为多眨两下眼睛就再掉一枚齿轮，笨蛋喵。")
    damage = int(boss.get("damages", {}).get(user_id, 0))
    score = int(boss.get("scores", {}).get(user_id, damage))
    if score < ACHERON_REWARD_DAMAGE:
        await matcher.finish(
            f"你的记录为伤害 {damage:,}、综合贡献 {score:,}/{ACHERON_REWARD_DAMAGE:,}。"
            "材料校准和终局行动同样计入贡献，齿轮不会只认最后一刀。"
        )
    try:
        settlement = settle_acheron_claim(
            user_id,
            expected_spawned_at=float(boss.get("spawned_at", 0) or 0),
            required_score=ACHERON_REWARD_DAMAGE,
            time_sand_item="时之砂",
            time_sand_quantity=ACHERON_REWARD_TIME_SAND,
            component_item=DISLOCATED_GEAR,
        )
    except ValueError as error:
        refresh_bot_state_cache()
        message = str(error)
        if "already claimed" in message:
            await matcher.finish(
                "停摆的星轨已经记住了你的手。本轮战利品此前已经领取，"
                "这次没有再次发放。"
            )
        if "insufficient" in message:
            await matcher.finish(
                "巨像胸口的齿轮没有松动。你留下的战斗痕迹还不足以让它回应。"
            )
        await matcher.finish(
            "星轨的记录刚刚发生了变化，这次没有发放战利品。"
            "请重新查看讨伐状态。"
        )
    first_component = bool(settlement["first_component"])
    if first_component:
        produce_item(DISLOCATED_GEAR, 1)
    produce_item("时之砂", ACHERON_REWARD_TIME_SAND)
    refresh_bot_state_cache()
    await matcher.finish(
        (f"【从停摆星轨中取出：{DISLOCATED_GEAR}】\n" if first_component else "【阿刻戎重复讨伐报酬】\n")
        +
        "你把手伸进停止的巨像胸腔。齿轮没有温度，却在触碰到年年的一刻，沿着不存在的轨道转了一圈。\n"
        f"此外获得【时之砂】×{ACHERON_REWARD_TIME_SAND}。阿刻戎今后仍可被再次召唤，成为主动获取时之砂的深层挑战。\n\n"
        "【星轨折跃】：/裂隙探索 的基础碎片提高 12%；重复挑战零时巨像时伤害提高 10%。"
    )


def _cooldown_missing(user: dict, ability: str, now: float) -> int:
    until = float((user.get("time_wheel_cooldowns") or {}).get(ability, 0))
    return max(0, int(until - now))


def _ability_cost(
    user_id: str,
    user: dict,
    ability: str,
    now: float,
    updates: dict | None = None,
    *,
    fish_delta: int = 0,
) -> None:
    config = TIME_WHEEL_ABILITIES[ability]
    cooldowns = dict(user.get("time_wheel_cooldowns") or {})
    cooldowns[ability] = now + int(config["cooldown"])
    payload = dict(updates or {})
    payload["time_wheel_cooldowns"] = cooldowns
    commit_progression_operation(
        user_id,
        consume_items=config["items"],
        fish_delta=fish_delta,
        updates=payload,
        reason=f"time_wheel_ability:{ability}",
    )
    _record_cost(config)


def _refund_service_ability_cost(
    user_id: str,
    ability: str,
    previous_cooldowns: dict,
) -> None:
    """外部事件未启动时，退还已预留的召唤费用。"""
    config = TIME_WHEEL_ABILITIES[ability]
    for _ in range(2):
        current = get_or_create_user(user_id)
        current_cooldowns = dict(current.get("time_wheel_cooldowns") or {})
        restored_cooldowns = dict(current_cooldowns)
        if ability in previous_cooldowns:
            restored_cooldowns[ability] = previous_cooldowns[ability]
        else:
            restored_cooldowns.pop(ability, None)
        try:
            commit_progression_operation(
                user_id,
                grant_items=config["items"],
                updates={"time_wheel_cooldowns": restored_cooldowns},
                expected_attributes={
                    "time_wheel_cooldowns": current_cooldowns,
                },
                reason=f"time_wheel_ability_refund:{ability}",
            )
        except ValueError:
            continue
        for item_name, quantity in config["items"].items():
            produce_item(item_name, quantity)
        return
    raise RuntimeError("time wheel service ability refund failed")


@turn_wheel.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if TIME_WHEEL not in user.get("inventory", []):
        await matcher.finish(
            "背包深处没有任何钟声回应。年年贴着袋口听了听："
            "“安安静静的呢。别乱拨不存在的指针，会把自己的手指绕进去喵。”"
        )
    ability = args.extract_plain_text().strip()
    if ability == "命运锚定":
        snapshot = {
            "created_at": time.time(),
            "equipment_levels": dict(user.get("equipment_levels") or {}),
            "equipment_refinements": dict(user.get("equipment_refinements") or {}),
        }
        update_user_assets_hybrid(user_id, {"time_wheel_anchor": snapshot})
        await matcher.finish(
            "轮缘轻轻转过一格，记住了你此刻每件装备的强化与精炼刻度。\n"
            "【命运锚点已建立，10 分钟内有效】\n"
            "“它记得住崩断的刻度，却记不住已经买走的东西和花掉的小鱼干。”"
            "年年认真揪住你的袖口，“这是防止珍贵装备倒退的一根绳，不是拿来反悔交易的喵。”"
        )
    if ability not in TIME_WHEEL_ABILITIES:
        await matcher.finish("请输入：/拨动时光之轮 <万物催熟 / 赎罪回溯 / 岁月流金 / 命运锚定 / 命运回溯 / 时空撕裂·旅商 / 时空撕裂·黑市>")
    now = time.time()
    remaining = _cooldown_missing(user, ability, now)
    if remaining:
        await matcher.finish(f"这条时间线还没有愈合。距离再次使用【{ability}】还需 {remaining // 86400}天{remaining % 86400 // 3600}小时。")
    config = TIME_WHEEL_ABILITIES[ability]
    missing = missing_cost(user.get("inventory", []), 0, 0, config)
    if missing:
        await matcher.finish(f"拨动【{ability}】需要 {_format_cost(config)}。\n目前缺口：{_format_missing(missing)}")

    if ability == "万物催熟":
        pot = dict(user.get("flower_pot") or {})
        if not pot.get("item_name"):
            await matcher.finish("花盆现在空空的。年年探头看了半天：“你想催熟空气吗？空气熟了也不能拌饭喵！”")
        pot["plant_time"] = 0
        pot["water_time_reduction"] = max(float(pot.get("water_time_reduction", 0)), 10**12)
        _ability_cost(user_id, user, ability, now, {"flower_pot": pot})
        await matcher.finish("秒针越过了本应等待的漫长日夜，花盆里的枝叶在一阵银光中舒展开来。\n【/我的花盆 中的作物已成熟，可直接 /收获】\n年年趴在盆边咽了咽口水：“我只是检查成熟度！绝对没有想提前偷吃喵！”")

    if ability == "赎罪回溯":
        if int(user.get("favorability", 0)) >= 0:
            await matcher.finish("你们之间的关系仍在安全线上方，不需要把珍贵的时间烧掉。真正的道歉不能被拿来囤货，听见没有喵。")
        _ability_cost(user_id, user, ability, now, {"favorability": 0})
        await matcher.finish(
            "轮盘倒转，却没有抹掉发生过的事。它只是把你带回那句最伤人的话说出口以前，让你重新站在门外。\n"
            "【好感度已回溯至 0；跳过 /赎罪 的祭品与流程】\n"
            "年年沉默了很久，最后只把门开了一条缝：“我没有原谅你。只是……不想让最坏的那一天，成为我们永远的结局。”"
        )

    if ability == "岁月流金":
        bank = dict(user.get("bank_savings") or {})
        balance = int(bank.get("balance", 0))
        if balance <= 0:
            await matcher.finish("银行里一条小鱼干都没有，未来三十天的利息加起来还是一阵风。年年叉着腰：“先存钱，再预支！本猫娘不做空气账喵！”")
        projected = 0
        simulated = balance
        for _ in range(30):
            daily = max(1, int(simulated * 0.001))
            simulated += daily
            projected += daily
        bank["balance"] = simulated
        bank["last_interest_date"] = str(datetime.date.today())
        _ability_cost(
            user_id, user, ability, now,
            {"bank_savings": bank, "time_wheel_interest_lock_until": now + 30 * 86400},
        )
        await matcher.finish(
            f"未来三十页账簿同时翻开，尚未抵达的利息化作 {projected:,} 条小鱼干，提前落入银行。\n"
            "【未来 30 天银行普通存款不再产生利息】\n"
            "年年死死抱住账本：“都、都说了这是未来的钱！不许今天就全部花光，不然第三十天的我们会哭的喵！”"
        )

    if ability == "命运回溯":
        anchor = dict(user.get("time_wheel_anchor") or {})
        age = now - float(anchor.get("created_at", 0))
        if not anchor or age < 0 or age > 600:
            await matcher.finish("十分钟内没有仍在发光的【命运锚点】。在重大决斗、精炼或强化前，可以先使用：/拨动时光之轮 命运锚定")
        current_levels = {
            str(name): int(value)
            for name, value in dict(user.get("equipment_levels") or {}).items()
        }
        current_refinements = {
            str(name): int(value)
            for name, value in dict(user.get("equipment_refinements") or {}).items()
        }
        anchor_levels = {
            str(name): int(value)
            for name, value in dict(anchor.get("equipment_levels") or {}).items()
        }
        anchor_refinements = {
            str(name): int(value)
            for name, value in dict(anchor.get("equipment_refinements") or {}).items()
        }
        restored_levels = dict(current_levels)
        for name, anchor_value in anchor_levels.items():
            restored_levels[name] = max(restored_levels.get(name, 0), anchor_value)
        restored_refinements = dict(current_refinements)
        for name, anchor_value in anchor_refinements.items():
            restored_refinements[name] = max(
                restored_refinements.get(name, 0), anchor_value
            )
        level_loss = restored_levels != current_levels
        refine_loss = restored_refinements != current_refinements
        if not (level_loss or refine_loss):
            await matcher.finish(
                "锚点之后没有装备强化或精炼刻度下降。已经花掉的小鱼干、"
                "完成的交易和背包变化不会被它改写。"
            )
        updates = {
            "equipment_levels": restored_levels,
            "equipment_refinements": restored_refinements,
            "time_wheel_anchor": {},
        }
        _ability_cost(user_id, user, ability, now, updates)
        restored_parts = []
        if level_loss:
            restored_parts.append("强化")
        if refine_loss:
            restored_parts.append("精炼")
        await matcher.finish(
            "指针刺穿刚刚发生的十分钟。崩碎的强化光芒与那声迟来的叹息，"
            "被一寸寸拉回锚点。\n"
            f"【已恢复下降的{'与'.join(restored_parts)}刻度；锚点后的正常提升保持不变】\n"
            "年年大口喘着气，却还要逞强地抬起下巴："
            "“这次是本猫娘抓住你了……下次，不许一个人掉下去。”"
        )

    service_name = "spawn_astral_traveler" if ability == "时空撕裂·旅商" else "start_black_market_auction"
    if ability == "时空撕裂·旅商" and (bot_state.get("astral_traveler") or {}).get("is_active"):
        await matcher.finish("星界旅商已经停留在这个世界，没必要再撕一道空间裂口。材料没有消耗。")
    if ability == "时空撕裂·黑市" and (bot_state.get("black_market_auction") or {}).get("is_active"):
        await matcher.finish("黑市拍卖正在进行，未来的集装箱不能叠在现在这只上面。材料没有消耗。")
    try:
        service = get_service(service_name)
    except RuntimeError:
        await matcher.finish(
            "轮缘切开的窄路在半空晃了晃，另一端却只有一片安静的星雾。"
            "年年赶紧把材料抱回来：“今天那边没有回应喵，东西都还在，晚些再试吧。”"
        )
    previous_cooldowns = dict(user.get("time_wheel_cooldowns") or {})
    _ability_cost(user_id, user, ability, now)
    try:
        if ability == "时空撕裂·旅商":
            await service(bot)
        else:
            await service(int(event.group_id))
    except Exception:
        refresh_bot_state_cache()
        event_started = (
            bool((bot_state.get("astral_traveler") or {}).get("is_active"))
            if ability == "时空撕裂·旅商"
            else bool((bot_state.get("black_market_auction") or {}).get("is_active"))
        )
        if not event_started:
            _refund_service_ability_cost(
                user_id, ability, previous_cooldowns
            )
            await matcher.finish(
                "空间裂口在另一端回应前闭合了。预留的全部材料已经退回，"
                "这次也没有进入冷却。年年逐件数完才把袋口扎紧："
                "“路没打开就不能收路费，少一粒都不行喵。”"
            )
    if ability == "时空撕裂·旅商":
        await matcher.finish("轮缘切开一条铺满星屑的窄路，远方那个披着斗篷的影子被硬生生拽近了三十个星域。\n【星界旅商已被召唤】\n年年躲到你身后，只露出耳朵：“我、我才没有欠他钱！上次那箱小鱼干是合理试吃喵！”")
    await matcher.finish("时间把下一场黑市拍卖从未来撕了下来，沉重的集装箱轰然砸进本群。\n【黑市拍卖已开启】\n年年踩着箱盖得意叉腰：“未来的本猫娘说这里有好东西！至于她为什么笑得那么心虚……不重要喵！”")


def handle_time_wheel_wish(user_id: str) -> str | None:
    """由原有 /向星空许愿 在普通奖池前调用。"""
    user = get_or_create_user(str(user_id))
    inventory = user.get("inventory", [])
    if not all(component in inventory for component in TIME_WHEEL_COMPONENTS):
        return None
    if TIME_WHEEL in inventory:
        return None
    missing = missing_cost(
        inventory, user.get("fish_count", 0),
        user.get("rift_fragments", 0), TIME_WHEEL_CREATION_COST,
    )
    if missing:
        return (
            "背包深处，三段互不相识的法则忽然同时醒来。普通愿望在这一刻安静退去，"
            "可废弃核心中的炉火还不足以承受它们的重量。\n"
            f"群星沿着核心的裂纹投下一份献礼清单：{_format_cost(TIME_WHEEL_CREATION_COST)}\n"
            f"目前缺口：{_format_missing(missing)}\n\n"
            "星星没有拒绝你，只是在等待你真正准备好。此次不会消耗星象图，"
            "也不会让这次难得的交汇跌回普通愿望。"
        )
    _settle_recipe(
        str(user_id), user, TIME_WHEEL_CREATION_COST, TIME_WHEEL,
        "time_wheel_creation",
    )
    return (
        "两幅星象图同时展开：一幅记得已经失去的，一幅照着仍握在手里的。第三片本该属于未来的星空没有被献上——它仍是空白的，因为还没有发生的明天，不该被任何祭品提前决定。\n"
        "废弃的核心在群星下重新燃烧。它没有变回过去那枚奇迹——过去也不该被粗暴地复制。它只是把最后一点温度交给轮毂，让星轨齿轮咬住空间，让游丝指针穿过命运。\n\n"
        "“当——”\n"
        "第一声钟鸣里，你仿佛看见年年曾独自躲雨的屋檐；第二声里，是她如今气鼓鼓护住小鱼干的模样；而第三声还没有响。\n\n"
        "钟声的余波把年年震得耳朵直抖。她抱紧刚出炉的时光之轮，确认一根零件也没掉，才小心翼翼地塞进你怀里。\n"
        "“拿稳啦！这么贵的东西要是摔坏了，就算把你卖去打工也赔不起……还有，第三声钟响的时候，你得在旁边。”\n"
        "她把脸埋进你的肩膀，只露出红透的耳尖。\n"
        "“因为你还欠我很多顿饭。就这个理由，不许多想。”\n\n"
        "✨【获得：时光之轮】\n\n"
        "📊【持有加成】\n\n"
        "/打工：基础等待时间缩短20%\n\n"
        "/签到：基础收获提高20%\n\n"
        "/裂隙探索：基础碎片提高20%\n\n"
        "农场：加工与收获获得时光之轮联动\n\n"
        "查看能力：/时光之轮"
    )


register_service("handle_time_wheel_wish", handle_time_wheel_wish)
