"""农场经营与年年、宠物互动。

农场不是登录即送。玩家需要先在后山、签到、羁绊与裂隙中留下足够
生活痕迹，找到旧地契后分三期修复。重天气只会暂停部分不适应的
作物；作物绝不枯死、逃跑或吞掉玩家资产。
"""
import copy
import datetime
import hashlib
import time
from collections import Counter

from nonebot import get_bot, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.matcher import Matcher
from nonebot.params import CommandArg

from common.config import (
    bot_state,
    get_niannian_life_summary,
)
from common.data_manager import (
    activate_weather_preparation,
    commit_niannian_farm_action,
    commit_progression_operation,
    consume_item,
    get_weather_preparation,
    get_or_create_user,
    log_item_stats,
    produce_item,
    settle_farm_pet_feed,
)
from common.farm_rules import (
    CROPS,
    FACILITIES,
    FARM_DEED,
    FARM_REPAIR_STAGES,
    advance_plot,
    crop_weather_growth,
    clear_plot_at,
    crop_growth_hours,
    crop_ready,
    current_season,
    daily_weather,
    deterministic_yield,
    empty_plot,
    expansion_cost,
    farm_recipes_for_level,
    farm_rank,
    initial_farm_state,
    mastery_quality_bonus,
    crop_mastery_level,
    plot_capacity,
    season_day,
    unlock_progress,
)
from common.time_wheel_rules import PARADOX_POINTER, TIME_WHEEL
from common.home_progression import active_stargazing_effect
from common.greenhouse_rules import record_greenhouse_source_progress
from common.world_weather import weather_family
from plugins.achievements import (
    ACHIEVEMENT_CATEGORIES,
    grant_backfillable_achievements,
    grant_recorded_achievement,
)


FARM_ACHIEVEMENT_NAMES = set(ACHIEVEMENT_CATEGORIES["四季田垄"])


async def _grant_farm_snapshot(
    event: GroupMessageEvent, user_id: str
) -> None:
    await grant_backfillable_achievements(
        get_bot(), event, user_id, FARM_ACHIEVEMENT_NAMES
    )


async def _grant_farm_event(
    event: GroupMessageEvent,
    user_id: str,
    event_key: str,
    achievement_name: str,
    payload: dict | None = None,
) -> None:
    await grant_recorded_achievement(
        get_bot(), event, user_id, event_key, achievement_name, payload
    )


farm_status = on_command("农场", aliases={"我的农场"}, priority=5, block=True)
inspect_deed = on_command("调查旧地契", aliases={"寻找旧农场"}, priority=5, block=True)
repair_farm = on_command("修复农场", priority=5, block=True)
open_farm = on_command("开垦农场", priority=5, block=True)
farm_shop = on_command("农场商店", priority=5, block=True)
buy_seed = on_command("购买农场种子", priority=5, block=True)
plant_crop = on_command("播种", priority=5, block=True)
clear_crop = on_command("铲除作物", aliases={"清空地块"}, priority=5, block=True)
water_crop = on_command("农场浇水", aliases={"浇灌农场"}, priority=5, block=True)
fertilize_crop = on_command("农场施肥", aliases={"给农场施肥"}, priority=5, block=True)
harvest_crop = on_command("农场收获", priority=5, block=True)
sell_crop = on_command("出售农产", priority=5, block=True)
farm_orders = on_command("农场订单", priority=5, block=True)
submit_order = on_command("提交农场订单", priority=5, block=True)
farm_weekly = on_command("农场周常委托", aliases={"农场周常"}, priority=5, block=True)
submit_weekly = on_command("提交农场周常", priority=5, block=True)
farm_journal = on_command("农场手记", aliases={"年年的农场手记"}, priority=5, block=True)
farm_mastery = on_command("作物专精", aliases={"农场专精"}, priority=5, block=True)
expand_farm = on_command("扩建农场", priority=5, block=True)
build_facility = on_command("建造农场设施", priority=5, block=True)
process_crop = on_command("加工农产", priority=5, block=True)
nian_farm = on_command("年年托管", priority=5, block=True)
farm_feed_pet = on_command("农场喂宠物", aliases={"用农产喂宠物"}, priority=5, block=True)
claim_farm_goods = on_command("领取农场产物", aliases={"领取农场礼物"}, priority=5, block=True)


FARM_STORY_CHAPTERS = (
    {
        "reputation": 0,
        "title": "风铃重新响起",
        "text": "晚风吹响了旧屋的风铃。年年捂着耳朵嫌弃它太吵，半夜却悄悄把睡垫拖到了窗边。",
    },
    {
        "reputation": 100,
        "title": "不必挨饿的冬天",
        "text": "储藏架终于满啦。年年盯着那一排果酱，小声嘟囔：“以前最怕冬天了，总怕睡着后就没有下一顿……”现在，她给每个罐子贴上日期，又偷偷在最里面那罐写上“要和笨蛋一起吃”。",
    },
    {
        "reputation": 300,
        "title": "会写回信的客人",
        "text": "订单箱里多了一封沾着面粉的信：“谢谢，这顿饭让我想起了家”。年年读到一半就急忙折起来，凶巴巴地说风大迷了眼睛，尾巴却轻轻扫过了你的手背。",
    },
    {
        "reputation": 700,
        "title": "小小家族的餐桌",
        "text": "食坊门口围满了小家伙。年年把最大的一碗推过去。她曾经也隔着玻璃看别人家的灯火，如今终于能对另一个挨过饿的小不点说：“慢点吃哦，这里还有呢。”",
    },
    {
        "reputation": 1200,
        "title": "把明天种进土里",
        "text": "夜风吹过田埂，年年打了个哈欠，把你往屋里推：“种子都埋好了，盯着也不会马上长大。睡觉啦——明早还得收菜呢！”",
    },
)

def _seed_name(crop: str) -> str:
    return f"{crop}种子"


def _state(user: dict) -> dict:
    state = copy.deepcopy(user.get("farm_state") or {})
    return state if state.get("unlocked") else {}


def _require_farm(user: dict) -> dict:
    state = _state(user)
    if not state:
        raise LookupError("farm locked")
    return state


def _merge_farm_recipes(user: dict, level: int) -> tuple[list[str], list[str]]:
    """把农场等级对应菜谱并入玩家菜谱，兼容已经存在的农场数据。"""
    current = list(user.get("unlocked_recipes", []))
    merged = list(current)
    newly_learned = []
    for recipe_name in farm_recipes_for_level(level):
        if recipe_name not in merged:
            merged.append(recipe_name)
            newly_learned.append(recipe_name)
    return merged, newly_learned


def _record_items(items: dict[str, int], *, consume: bool) -> None:
    for item, quantity in items.items():
        (consume_item if consume else produce_item)(item, quantity)


def _format_materials(items: dict[str, int], fish: int = 0) -> str:
    parts = [f"{item}×{quantity}" for item, quantity in items.items()]
    if fish:
        parts.append(f"小鱼干×{fish:,}")
    return "、".join(parts)


def _farm_node(bot: Bot, content: str) -> dict:
    return {
        "type": "node",
        "data": {"name": "年年", "uin": bot.self_id, "content": content},
    }


async def _send_farm_sections(
    bot: Bot,
    event: GroupMessageEvent,
    matcher: Matcher,
    sections: list[str],
) -> None:
    nodes = [_farm_node(bot, section) for section in sections if section]
    try:
        await bot.send_group_forward_msg(
            group_id=event.group_id,
            messages=nodes,
        )
    except Exception as error:
        print(f"发送农场合并转发消息失败: {error}，降级为分段消息。")
        for section in sections:
            if section:
                await bot.send(event, section)


def _advance_farm(
    state: dict, user_id: str, now: float | None = None
) -> tuple[dict, list[str]]:
    now = float(now or time.time())
    today = datetime.date.today().isoformat()
    weather = daily_weather()
    result = copy.deepcopy(state)
    messages: list[str] = []
    prepared_farm = None
    pending_plan = get_weather_preparation(str(user_id))
    defense = {
        "风势": "防风",
        "降雨": "防潮",
        "潮汐": "防潮",
        "寒冷": "保温",
    }.get(weather_family(weather), "")
    if (
        pending_plan
        and str(pending_plan.get("target_date")) == today
        and str(pending_plan.get("system_name")) == "农场"
    ):
        prepared_farm = activate_weather_preparation(
            str(user_id),
            target_date=today,
            system_name="农场",
            consume_use=False,
        )
    protection_effective = bool(
        prepared_farm
        and defense
        and str(prepared_farm.get("option_name", "")).startswith(defense)
    )
    
    # 单个地块异常时记录错误，继续更新其他地块。
    new_plots = []
    paused_crops: list[str] = []
    for plot in result.get("plots", []):
        try:
            multiplier, pause_reason = crop_weather_growth(
                str(plot.get("crop", "")), weather,
                protected=protection_effective,
            )
            if pause_reason and plot.get("crop"):
                paused_crops.append(str(plot["crop"]))
            new_plots.append(
                advance_plot(
                    plot, now, weather=weather, today=today,
                    growth_multiplier=multiplier,
                )
            )
        except Exception:
            # 发生异常时原样保留该地块，避免污染其他作物的生长进度
            new_plots.append(plot)
    result["plots"] = new_plots

    try:
        nian_plot = result.get("nian_plot") or empty_plot()
        nian_multiplier, nian_pause_reason = crop_weather_growth(
            str(nian_plot.get("crop", "")), weather,
            protected=protection_effective,
        )
        if nian_pause_reason and nian_plot.get("crop"):
            paused_crops.append(str(nian_plot["crop"]))
        result["nian_plot"] = advance_plot(
            nian_plot,
            now, weather=weather, today=today,
            growth_multiplier=nian_multiplier,
        )
    except Exception:
        pass
    if protection_effective:
        messages.append(
            f"🧰 年年检查了一圈提前铺好的{defense}用具：“受影响的地块守住了，只按平日长势走，不会凭空多长一截喵。”"
        )
    elif prepared_farm:
        messages.append(
            "🧰 年年蹲在提前铺好的用具旁，尾巴尖轻轻扫过空处：“今天的麻烦没从这里来。东西确实铺过了，这次没挡到，明晚可要想清楚再押喵。”"
        )
    elif paused_crops:
        crop_text = "、".join(dict.fromkeys(paused_crops))
        messages.append(
            f"⚠️ 【{crop_text}】今天暂时没往前长。年年把倒伏的叶片轻轻扶回架上："
            "“只是停一天，没有枯，也没有少。别把整片田都怪到它们头上喵。”"
        )

    completed = []
    pending = []
    for job in result.get("processing", []):
        if now >= float(job.get("ready_at", 0)):
            completed.append(job)
        else:
            pending.append(job)
    result["processing"] = pending
    if completed:
        result.setdefault("finished_products", {})
        for job in completed:
            product = job["product"]
            result["finished_products"][product] = (
                int(result["finished_products"].get(product, 0)) + int(job["quantity"])
            )
            messages.append(f"【{job['facility']}】完成了 {product}×{job['quantity']}")
    return result, messages


def _mood_quality_bonus() -> float:
    return {
        "开心": 0.08, "满足": 0.08, "得意": 0.05, "期待": 0.05,
        "好奇": 0.03,
    }.get(str(bot_state.get("current_mood", "平静")), 0.0)


def _order_seed(user_id: str, today: str, index: int) -> int:
    raw = f"{user_id}:{today}:{index}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(raw).digest()[:4], "big")


def _ensure_orders(state: dict, user_id: str) -> dict:
    today = datetime.date.today().isoformat()
    if state.get("order_date") == today and state.get("orders"):
        return state
    level = max(1, int(state.get("level", 1)))
    season = current_season()
    crop_names = [
        crop for crop, data in CROPS.items()
        if int(data.get("unlock_level", 1)) <= level and season in data["season"]
    ]
    if not crop_names:
        crop_names = [
            crop for crop, data in CROPS.items()
            if int(data.get("unlock_level", 1)) <= level
        ]
    orders = []
    customers = ("山脚餐馆", "年年的储藏柜", "裂隙补给队")
    for index in range(3):
        seed = _order_seed(user_id, today, index)
        crop = crop_names[seed % len(crop_names)]
        quantity = 3 + (seed // 11) % 4 + max(0, level - 1)
        reward = int(CROPS[crop]["sell_price"] * quantity * (1.55 + index * 0.15))
        orders.append({
            "id": index + 1,
            "customer": customers[index],
            "crop": crop,
            "quantity": quantity,
            "reward": reward,
            "reputation": 4 + index * 2,
            "claimed": False,
        })
    state["orders"] = orders
    state["order_date"] = today
    return state


def _ensure_weekly_contract(state: dict, user_id: str) -> dict:
    today = datetime.date.today()
    iso_year, iso_week, _ = today.isocalendar()
    week_key = f"{iso_year}-W{iso_week:02d}"
    current = dict(state.get("weekly_contract") or {})
    if current.get("week_key") == week_key:
        return state
    level = max(1, int(state.get("level", 1)))
    season = current_season()
    eligible = [
        crop for crop, data in CROPS.items()
        if int(data.get("unlock_level", 1)) <= level
        and season in data["season"]
    ]
    requirements: dict[str, int] = {}
    for index in range(min(3, max(2, level // 2 + 1))):
        seed = _order_seed(user_id, week_key, index + 20)
        crop = eligible[seed % len(eligible)]
        requirements[crop] = requirements.get(crop, 0) + 5 + level + index

    # 中期以后，周常会真正使用加工链；只从已经建好的设施中选，
    # 不会生成玩家本周无法制作的订单。
    facilities = [
        name for name in state.get("facilities", [])
        if name in FACILITIES and name != "宠物食坊"
    ]
    if level >= 3 and facilities:
        facility = facilities[_order_seed(user_id, week_key, 99) % len(facilities)]
        data = FACILITIES[facility]
        compatible = [
            crop for crop in eligible
            if CROPS[crop].get("category") in data.get("categories", ())
        ]
        if compatible:
            crop = compatible[_order_seed(user_id, week_key, 100) % len(compatible)]
            product = f"{crop}{data['suffix']}"
            requirements[product] = 3 + level
    base_value = 0
    for item, quantity in requirements.items():
        crop = item
        multiplier = 1.0
        if crop not in CROPS:
            for data in FACILITIES.values():
                suffix = data["suffix"]
                if item.endswith(suffix) and item[:-len(suffix)] in CROPS:
                    crop = item[:-len(suffix)]
                    multiplier = float(data["multiplier"])
                    break
        base_value += int(CROPS[crop]["sell_price"] * multiplier * quantity)
    state["weekly_contract"] = {
        "week_key": week_key,
        "requirements": requirements,
        "reward": int(base_value * 1.35) + 2_000 * level,
        "reputation": 18 + 4 * level,
        "claimed": False,
    }
    return state


def _nian_daily_action(user_id: str, state: dict) -> tuple[dict, str, bool]:
    today = datetime.date.today().isoformat()
    if not state.get("nian_auto") or state.get("nian_last_action_date") == today:
        return state, "", False
    state["nian_last_action_date"] = today
    weather = daily_weather()
    # 她每天最多照料两个玩家地块；没有任何负面分支。
    watered = 0
    for plot in state.get("plots", []):
        if plot.get("crop") and plot.get("watered_date") != today and watered < 2:
            plot["watered_date"] = today
            watered += 1

    nian_plot = state.get("nian_plot") or empty_plot()
    text_parts = []
    state_committed = False
    # 强化年年的傲娇、护短和贪吃人设
    if crop_ready(nian_plot):
        crop = nian_plot["crop"]
        quantity, _ = deterministic_yield(crop, int(state.get("harvest_count", 0)) + 17, 0.1)
        # 留一份给宠物，其余放进待领取产品，不直接覆盖玩家背包。
        reserve = 1 if quantity > 1 else 0
        state["pet_feed_reserve"] = int(state.get("pet_feed_reserve", 0)) + reserve
        gift = quantity - reserve
        if gift:
            state.setdefault("nian_gifts", {})
            state["nian_gifts"][crop] = int(state["nian_gifts"].get(crop, 0)) + gift
        state["nian_plot"] = empty_plot()
        text_parts.append(f"年年哼着小曲收割了【{crop}】×{quantity}。她往宠物碗里倒了 {reserve} 份，剩下的偷偷塞进礼物篮：“看什么看，这是给这个家交的房租喵！”")
    elif not nian_plot.get("crop"):
        available = [
            crop for crop, data in CROPS.items()
            if current_season() in data["season"]
            and int(data.get("unlock_level", 1)) <= int(state.get("level", 1))
        ]
        crop = available[_order_seed("nian", today, 0) % len(available)]
        cost = max(100, int(CROPS[crop]["seed_price"] * 0.6))
        state["nian_plot"] = {
            "crop": crop, "growth": 0.0, "last_tick": time.time(),
            "watered_date": today, "quality_bonus": 0.10,
        }
        try:
            balance = commit_niannian_farm_action(
                user_id, state, seed_cost=cost, crop=crop
            )
        except ValueError:
            state["nian_plot"] = empty_plot()
            text_parts.append("年年倒了倒空空的小猪存钱罐，垂下耳朵决定今天只帮你浇水。“我、我才没穷到要拿你的种子！本猫娘很有骨气的喵！”")
        else:
            state_committed = True
            text_parts.append(f"年年敲碎存钱罐买了【{crop}种子】种下，心疼地数着剩下的 {balance:,} 条小鱼干：“一定要长出大大的果实啊……”")
    if watered:
        text_parts.append(f"她顺手替你浇了 {watered} 块地，爪垫上还沾着湿漉漉的泥巴。")
    if weather_family(weather) == "降雨":
        text_parts.append("雨水已经把地浇透，不用再提着水壶跑来跑去啦。")
    return state, " ".join(text_parts), state_committed


@inspect_deed.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if _state(user):
        await matcher.finish("你们早就把那片荒地变成农场啦。旧地契被年年压在抽屉最下面，据说上面还有她偷吃果酱留下的爪印。")
    unlock = dict(user.get("farm_unlock_state") or {})
    if unlock.get("repair_stage", 0) > 0 or FARM_DEED in user.get("inventory", []):
        await matcher.finish("旧地契已经找到了。使用 /修复农场 查看下一期工程，别再把后山翻个底朝天啦，松鼠都要来投诉了喵！")
    progress = unlock_progress(user)
    if not all(done for _current, _target, done in progress.values()):
        await matcher.finish(
            "年年拽了两下挡路的藤蔓，藤条纹丝不动。她拍掉爪垫上的叶屑：\n\n"
            "“今天还不让进嘛。走啦，先去熟悉的地方转一圈，再把平常该做的事做完。"
            "哪天门缝里吹出饭香，本小姐肯定第一个闻到！”"
        )
    unlock = {"repair_stage": 0, "discovered_at": time.time()}
    commit_progression_operation(
        user_id,
        grant_items={FARM_DEED: 1},
        updates={"farm_unlock_state": unlock},
        reason="farm_deed_discovery",
    )
    produce_item(FARM_DEED, 1)
    await _grant_farm_snapshot(event, user_id)
    await matcher.finish(
        "拨开湿漉漉的藤蔓，你和年年发现了一间塌了一半的木屋，门上还挂着生锈的风铃。\n"
        "抽屉里没有宝藏，只有一张【长满青苔的旧地契】。上面的字迹歪歪扭扭：愿后来者，不必再饿着肚子过冬。\n\n"
        "年年紧紧抱住地契，毛茸茸的耳朵轻轻垂了下来：“以前，我也在这样的屋檐下躲过雨……我们把这里修好吧？先、先说好，我才不是为了种小鱼干树喵！”\n"
        "【获得：长满青苔的旧地契】\n提示：使用 /修复农场，分三期重建荒地。"
    )


@repair_farm.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if _state(user):
        await matcher.finish("农场已经修好了。再修下去就要把田埂镶金边了，年年倒是举双爪赞成，但钱包不同意喵。")
    unlock = dict(user.get("farm_unlock_state") or {})
    if FARM_DEED not in user.get("inventory", []):
        await matcher.finish("你还没有找到那间被藤蔓藏住的旧屋。使用 /调查旧地契，看看后山是否愿意让路。")
    stage = int(unlock.get("repair_stage", 0))
    if stage >= len(FARM_REPAIR_STAGES):
        await matcher.finish("三期修复已经全部完成。荒地正在等你为它取回名字，使用 /开垦农场。")
    task = FARM_REPAIR_STAGES[stage]
    counts = Counter(user.get("inventory", []))
    missing = {
        item: quantity - counts[item]
        for item, quantity in task["items"].items()
        if counts[item] < quantity
    }
    if int(user.get("fish_count", 0)) < int(task["fish"]):
        missing["小鱼干"] = int(task["fish"]) - int(user.get("fish_count", 0))
    if missing:
        await matcher.finish(
            f"【农场修复 {stage + 1}/3：{task['name']}】\n"
            f"需要：{_format_materials(task['items'], task['fish'])}\n"
            f"还缺：{'、'.join(f'{k}×{v}' for k, v in missing.items())}\n\n"
            "年年蹲在缺口旁逐样清点：蘑菇和野果要从后山带回来，零件与齿轮还留着废都和裂隙的锈痕。少了哪一样，这间旧屋都经不起下一个冬天。"
        )
    expected_unlock = copy.deepcopy(unlock)
    unlock["repair_stage"] = stage + 1
    try:
        commit_progression_operation(
            user_id,
            consume_items=task["items"],
            fish_delta=-int(task["fish"]),
            updates={"farm_unlock_state": unlock},
            expected_attributes={"farm_unlock_state": expected_unlock},
            reason=f"farm_repair_stage_{stage + 1}",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
                await matcher.finish(
                    "年年抱着钉子盒跑回来，发现那块木板已经被钉好了。\n\n"
                    "“有人比我们快一步。东西都还在，先看看屋子现在修到哪儿啦。”"
                )
        raise
    _record_items(task["items"], consume=True)
    consume_item("小鱼干", int(task["fish"]))
    stage_texts = [
        "荒草被拔得干干净净，废都的旧木板重新撑起了屋檐。年年从灰尘里翻出一把生锈的饭勺，擦了又擦，宝贝似的悄悄挂在了灶台边。",
        "沉睡的水泵重新运转。第一股清水喷出来时把年年浇了个透心凉，她气得呲着小虎牙追着你绕田埂跑了三圈——却笑得比谁都大声。",
        "养分缓缓渗入干涸的土地。夜里，田垄间第一次亮起微弱的萤光。年年靠着你的肩膀，小声说：‘感觉这片土地……在对我们说欢迎回家呢。’",
    ]
    await matcher.finish(
        f"【{task['name']}完成｜修复进度 {stage + 1}/3】\n{stage_texts[stage]}\n\n" +
        ("继续使用 /修复农场 进行下一期工程。" if stage + 1 < 3 else "三期工程全部完成。使用 /开垦农场，正式接过这片土地。")
    )


@open_farm.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if _state(user):
        await matcher.finish("农场已经开垦完成啦。使用 /农场 看看今天的田地，不许装作第一次来骗开荒奖励喵！")
    unlock = dict(user.get("farm_unlock_state") or {})
    if int(unlock.get("repair_stage", 0)) < 3 or FARM_DEED not in user.get("inventory", []):
        await matcher.finish("旧农场还没有完成三期修复。先使用 /修复农场，把荒地真正变成可以生活的地方。")
    state = initial_farm_state()
    original_recipes = list(user.get("unlocked_recipes", []))
    unlocked_recipes, newly_learned = _merge_farm_recipes(user, 1)
    try:
        commit_progression_operation(
            user_id,
            consume_items={FARM_DEED: 1},
            updates={
                "farm_state": state,
                "farm_unlock_state": {"repair_stage": 3, "opened": True},
                "unlocked_recipes": unlocked_recipes,
            },
            expected_attributes={
                "farm_unlock_state": unlock,
                "unlocked_recipes": original_recipes,
            },
            reason="farm_open",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error) or "insufficient item" in str(error):
            await matcher.finish("这片土地刚刚已经被接过了，旧地契没有重复消耗。请打开农场看看。")
        raise
    consume_item(FARM_DEED, 1)
    await _grant_farm_snapshot(event, user_id)
    await matcher.finish(
        "旧地契在壁炉的火光中化作点点微光，随之而来的是四块整洁的田地、一口清澈的水井，还有窗台上暖洋洋的光晕。\n"
        "年年在门口钉上了一块歪歪扭扭的新木牌，还趁你不注意，在右下角画了一条超大的小鱼干。\n\n"
        "【个人农场正式解锁】\n"
        f"初始地块：4｜等级：1｜解锁菜谱：{'、'.join(newly_learned) if newly_learned else '无'}\n"
        "常用指令：/农场、/农场商店、/购买农场种子、/播种、/农场浇水、/农场收获、/农场订单\n\n"
        "“从今天起，这里就不是荒地啦。”她背对着你，尾巴却悄悄缠上了你的手腕，“是我们的……咳，是我们家的一小部分！真的只是一小部分喵！”"
    )


@farm_status.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("后山深处仍是一片被藤蔓遮住的荒地。使用 /调查旧地契 查看农场解锁条件。")
    expected_state = copy.deepcopy(state)
    original_recipes = list(user.get("unlocked_recipes", []))
    unlocked_recipes, newly_learned = _merge_farm_recipes(
        user, int(state.get("level", 1))
    )
    state, completed = _advance_farm(state, user_id)
    state, nian_text, state_committed = _nian_daily_action(user_id, state)
    if not state_committed:
        updates = {"farm_state": state}
        expected_attributes = {"farm_state": expected_state}
        if newly_learned:
            updates["unlocked_recipes"] = unlocked_recipes
            expected_attributes["unlocked_recipes"] = original_recipes
        try:
            commit_progression_operation(
                user_id,
                updates=updates,
                expected_attributes=expected_attributes,
                reason="farm_status_refresh",
            )
        except ValueError as error:
            if "concurrent progression state" in str(error):
                await matcher.finish("田地刚刚有了新的变化，请重新打开农场。")
            raise
    elif newly_learned:
        try:
            commit_progression_operation(
                user_id,
                updates={"unlocked_recipes": unlocked_recipes},
                expected_attributes={"unlocked_recipes": original_recipes},
                reason="farm_recipe_backfill",
            )
        except ValueError as error:
            if "concurrent progression state" in str(error):
                await matcher.finish("菜谱手记刚刚有了新的变化，请重新打开农场确认。")
            raise
    weather = daily_weather()
    season = current_season()
    lines = [
        f"🌾【我们家的农场】Lv.{state.get('level', 1)}",
        f"📅 {season}季 第 {season_day()}/14 天 ｜ 🌤️ {weather}",
        f"🏅 评级: {farm_rank(state.get('reputation', 0))} ｜ 🌟 声望: {state.get('reputation', 0)}",
        "━" * 14
    ]
    plot_lines: list[str] = []
    
    for index, plot in enumerate(state.get("plots", []), 1):
        if not plot.get("crop"):
            plot_lines.append(f"[{index}] 🈳 闲置土地")
            continue
        crop = plot["crop"]
        need = crop_growth_hours(plot) * 3600
        percent = min(100, int(float(plot.get("growth", 0)) / need * 100))
        
        status_icon = "✨可收获" if crop_ready(plot) else f"🌱{percent}%"
        is_watered = (
            plot.get("watered_date") == datetime.date.today().isoformat()
            or weather_family(weather) == "降雨"
        )
        water_txt = "💧已浇" if is_watered else "🏜️缺水暂停"
        
        plot_lines.append(f"[{index}] {crop} ｜ {status_icon} ｜ {water_txt}")

    lines.extend(plot_lines)
    lines.append("━" * 14)
    
    if state.get("facilities"):
        lines.append(f"⚙️ 设施: {'、'.join(state['facilities'])}")
    if state.get("processing"):
        lines.append(f"⏳ 加工队列: {len(state['processing'])} 项")
    if state.get("finished_products"):
        lines.append(f"🎁 待领加工品: {_format_materials(state['finished_products'])}")
    if state.get("nian_gifts"):
        lines.append(f"🧺 年年留的礼物: {_format_materials(state['nian_gifts'])}")
        
    if completed:
        lines.extend(completed)
    if nian_text:
        lines.append(f"\n🐾 农场日常：\n{nian_text}")
    if newly_learned:
        lines.append(f"\n📖 手记新领悟菜谱：{'、'.join(newly_learned)}")
# 将统计数据作为底部补充信息加回来，不占用核心视觉区
    lines.append("\n" + "━" * 14)
    lines.append(
        f"📊 农场档案 ｜ 经验: {state.get('farm_xp', 0)} "
        f"｜ 累计收获: {state.get('harvest_count', 0)}次 "
        f"｜ 完成订单: {state.get('orders_completed', 0)}单"
    )
        
    command_line = "\n💡 常用指令: /播种 /农场浇水 /农场收获 /农场订单"
    if any(plot.get("crop") for plot in state.get("plots", [])):
        command_line += " /铲除作物"
    lines.append(command_line)

    full_text = "\n".join(lines)
    if len(plot_lines) <= 6 and len(full_text) <= 700:
        await matcher.finish(full_text)
    detail_start = 4 + len(plot_lines)
    sections = ["\n".join(lines[:4])]
    for start in range(0, len(plot_lines), 5):
        sections.append(
            "🌱【田垄】\n" + "\n".join(plot_lines[start:start + 5])
        )
    sections.append("\n".join(lines[detail_start:]))
    await _send_farm_sections(bot, event, matcher, sections)


@claim_farm_goods.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    state, completed = _advance_farm(state, user_id)
    had_finished_products = bool(state.get("finished_products"))
    had_nian_gifts = bool(state.get("nian_gifts"))
    grants: dict[str, int] = {}
    for source in ("finished_products", "nian_gifts"):
        for item, quantity in dict(state.get(source) or {}).items():
            grants[item] = grants.get(item, 0) + int(quantity)
        state[source] = {}
    if not grants:
        try:
            commit_progression_operation(
                user_id,
                updates={"farm_state": state},
                expected_attributes={"farm_state": expected_state},
                reason="farm_goods_refresh",
            )
        except ValueError as error:
            if "concurrent progression state" in str(error):
                await matcher.finish("加工架刚刚有了新的变化，请重新打开农场查看。")
            raise
        await matcher.finish("加工架和年年的礼物篮现在都是空的。年年立刻把嘴里的果酱勺藏到身后：“不、不是我偷吃完了，本来就没有喵！”")
    try:
        commit_progression_operation(
            user_id, grant_items=grants, updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_goods_claim",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
            await matcher.finish(
                "年年掀开篮布，发现里面已经被收拾干净了，赶紧把你的手拉回来。\n\n"
                "“刚才有人先来过啦。这次什么都没动，再打开农场看看嘛。”"
            )
        raise
    _record_items(grants, consume=False)
    if had_finished_products:
        await _grant_farm_event(
            event,
            user_id,
            "farm_processed_claim",
            "果酱锅第一次咕嘟",
        )
    if had_nian_gifts:
        await _grant_farm_event(
            event,
            user_id,
            "farm_nian_gift_claim",
            "藏在篮底的那一份",
        )
    await matcher.finish(
        "已领取：" + _format_materials(grants) +
        ("\n加工完成记录：" + "、".join(completed) if completed else "") +
        "\n成品已进入背包，可出售，也可能出现在周常委托或料理中。"
    )


@farm_shop.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    state = _state(user)
    if not state:
        await matcher.finish(
            "种子铺的木窗还关着。年年踮脚往里看了一眼，尾巴轻轻拍了拍你的腿："
            "“先把那片旧地收拾出来，不然买回去也没地方种呀。”"
        )
    level = max(1, int(state.get("level", 1)))
    season = current_season()
    lines = [f"🌱 农场种子铺｜{season}季第 {season_day()}/14 天｜农场 Lv.{level}"]
    eligible = [
        (crop, data) for crop, data in CROPS.items()
        if int(data.get("unlock_level", 1)) <= level
    ]
    current_lines: list[str] = []
    off_season_lines: list[str] = []
    for crop, data in eligible:
        marker = "当季" if season in data["season"] else "非当季·可买不可播"
        crop_line = (
            f"{crop}种子：{data['seed_price']:,}｜{data['growth_hours']}小时｜"
            f"{marker}"
        )
        (current_lines if season in data["season"] else off_season_lines).append(crop_line)
        lines.append(crop_line)
    lines.append("\n购买：/购买农场种子 作物 数量\n种子没有每日限购，但播种受地块与季节约束。")
    if len(eligible) <= 6:
        await matcher.finish("\n".join(lines))
    sections = [lines[0]]
    if current_lines:
        sections.append("🌱【现在可以播种】\n" + "\n".join(current_lines))
    if off_season_lines:
        sections.append("🧺【可以买回去留到换季】\n" + "\n".join(off_season_lines))
    sections.append(lines[-1].lstrip())
    await _send_farm_sections(bot, event, matcher, sections)


@buy_seed.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁，种子买回去只能给年年当瓜子嗑。先使用 /调查旧地契。")
    parts = args.extract_plain_text().strip().split()
    if len(parts) != 2 or parts[0] not in CROPS:
        await matcher.finish("格式：/购买农场种子 <作物名> <数量>，例如：/购买农场种子 星露萝卜 5")
    try:
        quantity = int(parts[1])
    except ValueError:
        quantity = 0
    if quantity <= 0 or quantity > 99:
        await matcher.finish("一次可以买 1～99 包种子。买负数种子这种省钱妙招，已经被年年银行永久拉黑了喵。")
    crop = parts[0]
    required_level = int(CROPS[crop].get("unlock_level", 1))
    if int(state.get("level", 1)) < required_level:
        await matcher.finish(
            "年年把你伸向货架深处的手拍回来："
            "“那边的纸袋还没挂出来。先挑眼前这些，别把柜子翻倒啦！”"
        )
    cost = int(CROPS[crop]["seed_price"]) * quantity
    if int(user.get("fish_count", 0)) < cost:
        await matcher.finish(f"购买需要 {cost:,} 条小鱼干，你还差 {cost - int(user.get('fish_count', 0)):,} 条。")
    seed = _seed_name(crop)
    commit_progression_operation(
        user_id, grant_items={seed: quantity}, fish_delta=-cost,
        reason="farm_seed_purchase",
    )
    consume_item("小鱼干", cost)
    produce_item(seed, quantity)
    await matcher.finish(f"你买下了【{seed}】×{quantity}，花费 {cost:,} 条小鱼干。\n年年抱紧纸袋警惕地看着你：“先说好，这是种地的，不是椒盐味零食喵！”")


@plant_crop.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    parts = args.extract_plain_text().strip().split()
    if len(parts) != 2 or parts[0] not in CROPS:
        await matcher.finish("格式：/播种 <作物名> <地块号>，例如：/播种 星露萝卜 1")
    crop = parts[0]
    required_level = int(CROPS[crop].get("unlock_level", 1))
    if int(state.get("level", 1)) < required_level:
        await matcher.finish(
            "年年按住你手里的种子袋，耳朵警觉地竖了起来："
            "“这袋还不能种。先收好，等田里真的认得它了，本小姐会告诉你的。”"
        )
    try:
        plot_index = int(parts[1]) - 1
    except ValueError:
        plot_index = -1
    if plot_index < 0 or plot_index >= len(state.get("plots", [])):
        await matcher.finish(f"地块号应在 1～{len(state.get('plots', []))} 之间。")
    if state["plots"][plot_index].get("crop"):
        await matcher.finish("那块地已经有作物啦。年年张开双臂拦在田埂上：“禁止把两种种子叠在一起赌变异，花盆那边已经够乱了喵！”")
    season = current_season()
    if season not in CROPS[crop]["season"]:
        await matcher.finish(f"【{crop}】适合在 {'/'.join(CROPS[crop]['season'])} 季播种。非当季种子不会消失，等换季再来。")
    seed = _seed_name(crop)
    if seed not in user.get("inventory", []):
        await matcher.finish(f"背包里没有【{seed}】。可在 /农场商店 查看并购买。")
    expected_state = copy.deepcopy(state)
    today = datetime.date.today().isoformat()
    state["plots"][plot_index] = {
        "crop": crop, "growth": 0.0, "last_tick": time.time(),
        "watered_date": today, "quality_bonus": _mood_quality_bonus(),
        "fertilizer_bonus": 0.0, "fertilized": False,
    }
    try:
        commit_progression_operation(
            user_id,
            consume_items={seed: 1},
            updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_plant",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
                await matcher.finish(
                    "年年刚要拆开种子袋，就发现田里的泥土已经被翻动过了。\n\n"
                    "“先停一下，这块地和刚才不一样了。种子还在，重新看清楚再种。”"
                )
        raise
    consume_item(seed, 1)
    await matcher.finish(f"【{crop}】已经种进 {plot_index + 1} 号地块，并完成第一次浇水。\n年年蹲在旁边郑重宣布：“从现在起它就是本农场的重要员工！不许半夜把它拔出来看长高没有喵。”")


@clear_crop.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        original_state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    parts = args.extract_plain_text().strip().split()
    if not parts or not parts[0].isdigit():
        await matcher.finish(
            "年年把小铲子横放在田埂边：“先告诉我是几号地。写成 /铲除作物 地块号。”"
        )
    plot_index = int(parts[0]) - 1
    if plot_index < 0 or plot_index >= len(original_state.get("plots", [])):
        await matcher.finish(
            f"年年用铲尖在土上写下 1～{len(original_state.get('plots', []))}："
            "“地块号要从这里面挑，别对着田埂外面乱挖呀。”"
        )
    expected_state = copy.deepcopy(original_state)
    plot = advance_plot(
        original_state["plots"][plot_index],
        time.time(),
        weather=daily_weather(),
        today=datetime.date.today().isoformat(),
    )
    if not plot.get("crop"):
        await matcher.finish(
            f"年年蹲在 {plot_index + 1} 号地旁拨了拨松软的土：“这里已经空出来啦，再铲就要挖到蚯蚓的家了。”"
        )
    crop = str(plot["crop"])
    need = crop_growth_hours(plot) * 3600
    percent = min(100, int(float(plot.get("growth", 0)) / need * 100))
    stage = "可以收获" if crop_ready(plot) else f"{'再生中' if plot.get('regrowing') else '生长中'} {percent}%"
    if len(parts) != 2 or parts[1] != "确认":
        await matcher.finish(
            "年年一把按住你的小铲子，看看田里的作物，又看看你："
            "“这块地清掉以后，种子和还没收下的果实都带不回来。真的不要啦？”\n\n"
            f"⚠️ {plot_index + 1}号地\n\n"
            f"{crop}｜{stage}\n\n"
            f"确认：/铲除作物 {plot_index + 1} 确认\n\n"
            "“想好了再确认喵！”"
        )
    cleared_state, removed = clear_plot_at(original_state, plot_index)
    if removed is None:
        await matcher.finish(
            f"年年用爪垫拍了拍 {plot_index + 1} 号地：“这里已经是空地啦。”"
        )
    try:
        commit_progression_operation(
            user_id,
            updates={"farm_state": cleared_state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_clear_plot",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
            await matcher.finish(
                "田垄刚刚被动过，年年立刻把铲子收了回来：“先重新看一眼，别把刚长出来的东西误铲掉。”"
            )
        raise
    await matcher.finish(
        "年年卷起袖口，和你一起把旧藤从土里理出来，最后用爪垫把地面拍平。\n\n"
        f"📊 {plot_index + 1}号地：已经空出来啦\n\n"
        "“好啦，想换什么就慢慢挑。铲子给我——你刚才差点把泥甩进小鱼干袋！”"
    )


@water_crop.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    state, _ = _advance_farm(state, user_id)
    text = args.extract_plain_text().strip()
    targets = []
    if text:
        try:
            index = int(text) - 1
        except ValueError:
            index = -1
        if index < 0 or index >= len(state["plots"]):
            await matcher.finish(f"地块号应在 1～{len(state['plots'])} 之间。")
        targets = [index]
    else:
        targets = list(range(len(state["plots"])))
    today = datetime.date.today().isoformat()
    watered = 0
    for index in targets:
        plot = state["plots"][index]
        if plot.get("crop") and plot.get("watered_date") != today:
            plot["watered_date"] = today
            watered += 1
    try:
        commit_progression_operation(
            user_id,
            updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_water",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
            await matcher.finish(
                "年年伸爪碰了碰叶片，又对照了一遍小本本。\n\n"
                "“它刚刚长了一截，不能照旧记录啦。先看看现在的田地。”"
            )
        raise
    # 浇水文本：去说教感，增加互动性
    if daily_weather() == "细雨":
        weather_text = "绵绵细雨已经把土地润透啦。年年还是撑着荷叶边小伞陪你走完一圈：“就算是下雨，巡视领地的仪式感也不能少喵！”"
    else:
        weather_text = "水珠沿着叶尖滑落。年年甩了甩沾上泥土的爪垫，傲娇地扬起下巴：“本猫娘只是顺路视察，才不是特意来陪你浇水的喵。”"
        
    await matcher.finish(f"💧 完成浇水：{watered} 块地。\n{weather_text}")
    


@fertilize_crop.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish(
            "那团焦黑东西被年年举得离鼻子老远：“先有田，才能证明它是肥料，"
            "不是厨房在向我们求救喵。”"
        )
    try:
        plot_index = int(args.extract_plain_text().strip()) - 1
    except ValueError:
        plot_index = -1
    if plot_index < 0 or plot_index >= len(state.get("plots", [])):
        await matcher.finish(
            f"年年用树枝在土上画了 1～{len(state.get('plots', []))}："
            "“告诉我是哪块地。写成 /农场施肥 地块号，别想整片田一起熏喵！”"
        )
    plot = state["plots"][plot_index]
    if not plot.get("crop"):
        await matcher.finish(
            "年年盯着空地，又盯着你：“这里连一棵苗都没有。先播种，"
            "不然你是在认真培育泥巴喵？”"
        )
    if plot.get("fertilized"):
        await matcher.finish(
            "这茬作物已经吃过一次啦。年年抱住你的手腕："
            "“再塞就不是施肥，是向根系发动焦炭袭击喵！”"
        )
    fertilizer = "一坨不明烧焦物"
    if fertilizer not in user.get("inventory", []):
        await matcher.finish(
            "年年把小铲子递给你，自己却悄悄后退半步："
            "“背包里没有那团……咳，厨房的黑历史。大失败时才可能留下，"
            "但你可不许为了肥料故意炸锅。”"
        )
    expected_state = copy.deepcopy(state)
    fertilizer_bonus = 0.12
    plot["fertilizer_bonus"] = fertilizer_bonus
    plot["fertilized"] = True
    plot["quality_bonus"] = min(
        0.35, float(plot.get("quality_bonus", 0) or 0) + fertilizer_bonus
    )
    try:
        commit_progression_operation(
            user_id,
            consume_items={fertilizer: 1},
            updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_burnt_fertilizer",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
            await matcher.finish(
                "田垄刚刚被动过，这团焦黑物没有重复消耗。重新看看农场再来。"
            )
        raise
    consume_item(fertilizer, 1)
    await _grant_farm_event(
        event,
        user_id,
        "farm_burnt_fertilizer",
        "焦香也会长出新芽",
        {"plot": plot_index + 1},
    )
    await matcher.finish(
        f"年年屏住呼吸，捏着鼻子把【一坨不明烧焦物】埋进 {plot_index + 1} 号地边缘，飞快地踩了三层土。\n"
        "过了一会儿，作物的叶片竟然真的精神了不少。\n\n"
        "“看、看吧！就算做失败了，也不全是垃圾嘛。只要带回来，总能派上用场的。”\n"
        "她顿了顿，假装凶巴巴地补充：\n"
        "“但你不许为了做肥料故意在厨房炸锅！听见没有喵！”"
    )


@harvest_crop.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    state, _ = _advance_farm(state, user_id)
    text = args.extract_plain_text().strip()
    if text:
        try:
            targets = [int(text) - 1]
        except ValueError:
            targets = [-1]
    else:
        targets = list(range(len(state["plots"])))
    if any(index < 0 or index >= len(state["plots"]) for index in targets):
        await matcher.finish(f"地块号应在 1～{len(state['plots'])} 之间。")
    grants: dict[str, int] = {}
    lines = []
    regrow_reached = False
    for index in targets:
        plot = state["plots"][index]
        if not crop_ready(plot):
            continue
        crop = plot["crop"]
        quality_bonus = float(plot.get("quality_bonus", 0))
        mastery = dict(state.get("crop_mastery") or {})
        mastery_points = int(mastery.get(crop, 0))
        quality_bonus += mastery_quality_bonus(mastery_points)
        if PARADOX_POINTER in user.get("inventory", []):
            quality_bonus += 0.10
        if TIME_WHEEL in user.get("inventory", []):
            quality_bonus += 0.15
        if active_stargazing_effect(
            user.get("housing", {}), "farm_quality"
        ):
            quality_bonus += 0.05
        count = int(state.get("harvest_count", 0))
        quantity, quality = deterministic_yield(crop, count, quality_bonus)
        item_name = crop if quality == "普通" else f"{quality}{crop}"
        grants[item_name] = grants.get(item_name, 0) + quantity
        state["harvest_count"] = count + 1
        mastery[crop] = mastery_points + quantity
        state["crop_mastery"] = mastery
        quality_weight = 3 if quality == "金星" else 2 if quality == "银星" else 1
        state["farm_xp"] = int(state.get("farm_xp", 0)) + quantity * quality_weight
        state["reputation"] = int(state.get("reputation", 0)) + (2 if quality == "金星" else 1)
        if CROPS[crop].get("regrow_hours"):
            used_fertilizer_bonus = float(plot.get("fertilizer_bonus", 0) or 0)
            plot["regrow_harvests"] = int(
                plot.get("regrow_harvests", 0)
            ) + 1
            if int(plot["regrow_harvests"]) >= 3:
                regrow_reached = True
            plot["growth"] = 0.0
            plot["last_tick"] = time.time()
            plot["watered_date"] = datetime.date.today().isoformat()
            plot["regrowing"] = True
            plot["quality_bonus"] = max(
                0.0,
                float(plot.get("quality_bonus", 0) or 0)
                - used_fertilizer_bonus,
            )
            plot["fertilizer_bonus"] = 0.0
            plot["fertilized"] = False
        else:
            state["plots"][index] = empty_plot()
        lines.append(
            f"{index + 1}号地：{item_name}×{quantity}｜"
            f"{crop}专精 Lv.{crop_mastery_level(mastery[crop])}"
        )
    if not grants:
        try:
            commit_progression_operation(
                user_id,
                updates={"farm_state": state},
                expected_attributes={"farm_state": expected_state},
                reason="farm_harvest_refresh",
            )
        except ValueError as error:
            if "concurrent progression state" in str(error):
                await matcher.finish(
                    "年年正要挥镰刀，忽然发现叶片上的星光换了颜色。\n\n"
                    "“先等等，它和刚才不一样了。重新看一眼，别把还没熟的也割下来。”"
                )
            raise
        await matcher.finish("当前没有成熟的作物哦。年年戳了戳毫无动静的土壤：“没浇水的日子它们都在睡懒觉，记得多来看看它们喵。”\n（提示：使用 /农场 查看进度）")
    try:
        commit_progression_operation(
            user_id, grant_items=grants, updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_harvest",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
            await matcher.finish(
                "年年提着空篮子在田边转了一圈，最后冲你晃了晃篮底。\n\n"
                "“这批刚刚已经收走啦。这次没有多拿，看看别的地块吧。”"
            )
        raise
    _record_items(grants, consume=False)
    if len(lines) >= 4:
        await _grant_farm_event(
            event,
            user_id,
            "farm_multi_harvest_4",
            "四块地一起醒来",
            {"plots": len(lines)},
        )
    if any(item.startswith("银星") for item in grants):
        await _grant_farm_event(
            event, user_id, "farm_silver_harvest", "月光落在叶尖"
        )
    if any(item.startswith("金星") for item in grants):
        await _grant_farm_event(
            event, user_id, "farm_gold_harvest", "握住一颗小太阳"
        )
    if regrow_reached:
        await _grant_farm_event(
            event,
            user_id,
            "farm_regrow_harvest_3",
            "这根藤还记得春天",
        )
    await _grant_farm_snapshot(event, user_id)
    await matcher.finish(
        "🌾 【收获完成】\n" + "\n".join(lines) +
        "\n\n收获的农产已放入背包！年年开心地绕着篮子转圈：“大丰收大丰收！今天可以加餐了对不对喵！”"
    )


@sell_crop.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    parts = args.extract_plain_text().strip().split()
    if len(parts) != 2:
        await matcher.finish("格式：/出售农产 <农产名> <数量>，品质前缀也要写，例如：/出售农产 金星星露萝卜 3")
    item = parts[0]
    try:
        quantity = int(parts[1])
    except ValueError:
        quantity = 0
    base_crop = item
    quality_multiplier = 1.0
    for prefix, multiplier in (("金星", 1.8), ("银星", 1.35)):
        if item.startswith(prefix):
            base_crop = item[len(prefix):]
            quality_multiplier = multiplier
            break
    processed_multiplier = None
    if base_crop not in CROPS:
        for facility in FACILITIES.values():
            suffix = facility["suffix"]
            if item.endswith(suffix) and item[:-len(suffix)] in CROPS:
                base_crop = item[:-len(suffix)]
                processed_multiplier = float(facility["multiplier"])
                break
    if base_crop not in CROPS or quantity <= 0:
        await matcher.finish("没有找到这种可出售农产，或数量不正确。")
    if user.get("inventory", []).count(item) < quantity:
        await matcher.finish(f"背包里的【{item}】不足 {quantity} 份。")
    income = int(
        CROPS[base_crop]["sell_price"]
        * (processed_multiplier or quality_multiplier)
        * quantity
    )
    commit_progression_operation(
        user_id, consume_items={item: quantity}, fish_delta=income,
        reason="farm_produce_sale",
    )
    consume_item(item, quantity)
    produce_item("小鱼干", income)
    await _grant_farm_event(
        event,
        user_id,
        "farm_first_sale",
        "舍不得也要出发",
        {"item": item, "quantity": quantity},
    )
    await matcher.finish(f"清晨的收购车带走了【{item}】×{quantity}，你获得 {income:,} 条小鱼干。\n年年趴在车窗上依依不舍：“卖、卖掉是为了扩大经营！才不是我想把它们都留下来吃喵……”")


@farm_orders.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    state = _ensure_orders(state, user_id)
    if state != expected_state:
        try:
            commit_progression_operation(
                user_id,
                updates={"farm_state": state},
                expected_attributes={"farm_state": expected_state},
                reason="farm_daily_orders_refresh",
            )
        except ValueError as error:
            if "concurrent progression state" in str(error):
                await matcher.finish("订单箱刚刚有了新的变化，请重新打开一次。")
            raise
    lines = ["📋 【今日农场订单】"]
    for order in state["orders"]:
        status = "✅已完成" if order["claimed"] else "⏳待交付"
        lines.append(
            f"[{order['id']}] {order.get('customer', '山脚客人')} ｜ {status}\n"
            f" └ 需: {order['crop']}×{order['quantity']} → 赏: {order['reward']}小鱼干, {order['reputation']}声望"
        )
    lines.append("\n💡 提交：/提交农场订单 编号")
    await matcher.finish("\n".join(lines))


@submit_order.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    state = _ensure_orders(state, user_id)
    try:
        order_id = int(args.extract_plain_text().strip())
    except ValueError:
        order_id = 0
    order = next((entry for entry in state["orders"] if entry["id"] == order_id), None)
    if not order:
        await matcher.finish("订单编号应为 1、2 或 3。")
    if order["claimed"]:
        await matcher.finish("这份订单已经交过啦。年年把空箱子举给你看：“同一个客人不会一天收两次货，除非他是三只浣熊叠起来的喵。”")
    crop = order["crop"]
    quantity = int(order["quantity"])
    # 普通、银星、金星都可交；先消耗普通品质，避免强迫玩家浪费高品质。
    inventory = list(user.get("inventory", []))
    consume: dict[str, int] = {}
    remaining = quantity
    for item in (crop, f"银星{crop}", f"金星{crop}"):
        used = min(remaining, inventory.count(item))
        if used:
            consume[item] = used
            remaining -= used
    if remaining:
        await matcher.finish(f"订单需要【{crop}】共 {quantity} 份；普通、银星、金星品质可以混交，目前还差 {remaining} 份。")
    order["claimed"] = True
    state["reputation"] = int(state.get("reputation", 0)) + int(order["reputation"])
    state["orders_completed"] = int(state.get("orders_completed", 0)) + 1
    state["farm_xp"] = int(state.get("farm_xp", 0)) + quantity * 2
    try:
        commit_progression_operation(
            user_id,
            consume_items=consume,
            fish_delta=int(order["reward"]),
            updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_order",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
                await matcher.finish(
                    "订单箱上的封蜡已经换过了。年年立刻按住你的货篮："
                    "“先别交，这封不是刚才那一封。东西没扣，重新看看今天的订单。”"
                )
        raise
    _record_items(consume, consume=True)
    produce_item("小鱼干", int(order["reward"]))
    if all(entry.get("claimed") for entry in state.get("orders", [])):
        await _grant_farm_event(
            event,
            user_id,
            "farm_daily_orders_3",
            "三封沾着泥香的回信",
            {"date": state.get("orders_date", "")},
        )
    await matcher.finish(f"订单交付成功！获得 {order['reward']:,} 条小鱼干，农场声望 +{order['reputation']}。\n客人的回信只有一句“很好吃”。年年看了三遍，得意得尾巴快翘到天上：“哼，那当然，也不看看是谁监工的喵！”")


@farm_weekly.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    state = _ensure_weekly_contract(state, user_id)
    contract = state["weekly_contract"]
    if state != expected_state:
        try:
            commit_progression_operation(
                user_id,
                updates={"farm_state": state},
                expected_attributes={"farm_state": expected_state},
                reason="farm_weekly_refresh",
            )
        except ValueError as error:
            if "concurrent progression state" in str(error):
                await matcher.finish("周常货箱刚刚有了新的变化，请重新打开一次。")
            raise
    status = "已完成" if contract.get("claimed") else "待交付"
    await matcher.finish(
        f"📦【农场周常委托｜{contract['week_key']}｜{status}】\n"
        f"需求：{_format_materials(contract['requirements'])}\n"
        f"报酬：小鱼干×{contract['reward']:,}、声望+{contract['reputation']}、生长化肥×2\n\n"
        "这是跨越种植、收获与加工的一周经营目标；已建加工设施后，委托会逐步要求成品。"
        "\n提交：/提交农场周常"
    )


@submit_weekly.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    state = _ensure_weekly_contract(state, user_id)
    contract = state["weekly_contract"]
    if contract.get("claimed"):
        await matcher.finish("本周委托已经完成。年年把封好的账本压在爪子下面：“一周只能盖一次章，不许偷偷把 W 改成两个 V 喵！”")
    counts = Counter(user.get("inventory", []))
    missing = {
        item: int(quantity) - counts[item]
        for item, quantity in contract["requirements"].items()
        if counts[item] < int(quantity)
    }
    if missing:
        await matcher.finish(
            "周常委托还没有备齐："
            + "、".join(f"{item}还差{quantity}" for item, quantity in missing.items())
        )
    contract["claimed"] = True
    state["weekly_contract"] = contract
    state["reputation"] = int(state.get("reputation", 0)) + int(contract["reputation"])
    state["orders_completed"] = int(state.get("orders_completed", 0)) + 1
    state["farm_xp"] = int(state.get("farm_xp", 0)) + 50
    grants = {"生长化肥": 2}
    try:
        commit_progression_operation(
            user_id,
            consume_items=contract["requirements"],
            grant_items=grants,
            fish_delta=int(contract["reward"]),
            updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_weekly_contract",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
                await matcher.finish(
                    "年年刚要盖章，发现货箱上的绳结已经被人重新系过。\n\n"
                    "“先不盖。这次没有收走东西，也没有多算报酬，重新检查一下货箱。”"
                )
        raise
    _record_items(contract["requirements"], consume=True)
    _record_items(grants, consume=False)
    produce_item("小鱼干", int(contract["reward"]))
    await _grant_farm_event(
        event,
        user_id,
        "farm_weekly_contract",
        "山路尽头的空货箱",
        {"week": contract.get("week_key", "")},
    )
    greenhouse_note = ""
    try:
        source_result = record_greenhouse_source_progress(
            user_id,
            "farm_weekly",
            event_key=f"farm-weekly:{contract.get('week_key', '')}",
        )
        if source_result.get("status") == "encounter":
            greenhouse_note = "\n\n" + str(source_result.get("notice", ""))
    except Exception as error:
        print(f"[梦境温室联动] 农场周常来客记录失败: {error}")
    await matcher.finish(
        f"本周货箱全部交付！获得 {contract['reward']:,} 条小鱼干、声望 +{contract['reputation']}、【生长化肥】×2。\n"
        "最后一辆车消失在山路尽头，年年靠着你的肩打了个小小的哈欠：“经营好累……可是仓库变空，是因为有人等着我们的东西。这个感觉，还不坏喵。”"
        + greenhouse_note
    )


@farm_mastery.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    mastery = dict(state.get("crop_mastery") or {})
    if not mastery:
        await matcher.finish("作物专精还是空白。第一次成熟不会让你成为大师，但每一篮收成都算数；先去 /农场收获 吧。")
    lines = ["🌱【作物专精】收得越多，年年挑果实时越有把握；最高 Lv.5。"]
    for crop, points in sorted(mastery.items(), key=lambda pair: (-int(pair[1]), pair[0])):
        level = crop_mastery_level(points)
        lines.append(
            f"{crop}：Lv.{level}｜经验 {int(points)}｜品质加成 +{level * 2.5:g}%"
        )
    await matcher.finish("\n".join(lines))


@farm_journal.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("旧屋的手记还没有第一页。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    reputation = int(state.get("reputation", 0))
    unlocked = [
        chapter for chapter in FARM_STORY_CHAPTERS
        if reputation >= int(chapter["reputation"])
    ]
    recorded = int(state.get("story_chapter", 0))
    new_count = max(0, len(unlocked) - recorded)
    if new_count:
        state["story_chapter"] = len(unlocked)
        grants = {"生长化肥": new_count} if recorded else {}
        if grants:
            try:
                commit_progression_operation(
                    user_id, grant_items=grants, updates={"farm_state": state},
                    expected_attributes={"farm_state": expected_state},
                    reason="farm_story_chapter",
                )
            except ValueError as error:
                if "concurrent progression state" in str(error):
                    await matcher.finish(
                        "年年翻到夹着书签的位置，发现新页已经写好了。\n\n"
                        "“这页刚刚有人看过啦，纪念物也已经收好。重新翻开手记，我从头指给你看。”"
                    )
                raise
            _record_items(grants, consume=False)
        else:
            try:
                commit_progression_operation(
                    user_id,
                    updates={"farm_state": state},
                    expected_attributes={"farm_state": expected_state},
                    reason="farm_story_opening",
                )
            except ValueError as error:
                if "concurrent progression state" in str(error):
                    await matcher.finish("手记刚刚已经被翻过了，请重新打开一次。")
                raise
    await _grant_farm_snapshot(event, user_id)
    lines = [
        "📖【年年的农场手记】",
        f"最新一页·{unlocked[-1]['title']}\n{unlocked[-1]['text']}",
        "",
        "已经写下的章节：",
    ]
    for chapter in unlocked:
        lines.append(f"✓ {chapter['title']}")
    if len(unlocked) < len(FARM_STORY_CHAPTERS):
        lines.extend([
            "",
            "后面的纸页还粘着。年年护住页角：“不许硬抠，等田里真有新故事，我会自己翻给你看。”",
        ])
    lines.extend(["", "已经学会的农场菜谱："])
    farm_level = int(state.get("level", 1))
    learned_farm_recipes = farm_recipes_for_level(farm_level)
    lines.extend(f"✓ {recipe}" for recipe in learned_farm_recipes)
    lines.append("具体食材和做法：/厨艺手册")
    if new_count and recorded:
        lines.append(
            f"\n年年把新写好的纸页夹进手记，顺手将【生长化肥】×{new_count}推到你面前："
            "“收好，明早跟我一起埋进土里。别又放到忘记喵！”"
        )
    await matcher.finish("\n".join(lines))


@expand_farm.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    level = int(state.get("level", 1))
    next_level = level + 1
    cost = expansion_cost(next_level)
    if not cost:
        await matcher.finish("农场已经达到当前最高等级 6，十五块地和完整加工链都已开放。年年趴在田埂上装死了三秒，又闻着果酱味自己爬了起来。")
    reputation = int(state.get("reputation", 0))
    counts = Counter(user.get("inventory", []))
    missing = {
        item: quantity - counts[item]
        for item, quantity in cost["items"].items() if counts[item] < quantity
    }
    if int(user.get("fish_count", 0)) < cost["fish"]:
        missing["小鱼干"] = cost["fish"] - int(user.get("fish_count", 0))
    reputation_missing = max(0, int(cost.get("reputation", 0)) - reputation)
    if reputation_missing or missing:
        shortage_lines = []
        if reputation_missing:
            shortage_lines.append(f"经营声望还差 {reputation_missing}")
        shortage_lines.extend(f"{name}还差 {quantity}" for name, quantity in missing.items())
        await matcher.finish(
            f"年年把扩建图纸摊在田埂上，用石头压住四角：“下一圈怎么修，都写清楚啦。”\n\n"
            f"📊 农场 Lv.{level} → Lv.{next_level}\n\n"
            f"🏅 经营声望：{reputation}/{cost['reputation']}\n\n"
            f"📦 {_format_materials(cost['items'])}\n\n"
            f"🐟 小鱼干×{cost['fish']:,}\n\n"
            f"⚠️ {'｜'.join(shortage_lines)}\n\n"
            "年年收好尺子，顺手把你的钱袋也按住：“凑齐再动工，少一块木板都不行。”"
        )
    state["level"] = next_level
    target = plot_capacity(next_level)
    while len(state["plots"]) < target:
        state["plots"].append(empty_plot())
    original_recipes = list(user.get("unlocked_recipes", []))
    unlocked_recipes, newly_learned = _merge_farm_recipes(user, next_level)
    try:
        commit_progression_operation(
            user_id, consume_items=cost["items"], fish_delta=-cost["fish"],
            updates={
                "farm_state": state,
                "unlocked_recipes": unlocked_recipes,
            },
            expected_attributes={
                "farm_state": expected_state,
                "unlocked_recipes": original_recipes,
            },
            reason="farm_expand",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
                await matcher.finish(
                    "年年扛着木桩赶到田边，发现新的田埂已经围好了。\n\n"
                    "“材料都还在呢。先数数现在有几块地，别把木桩钉到水井里。”"
                )
        raise
    _record_items(cost["items"], consume=True)
    consume_item("小鱼干", cost["fish"])
    await _grant_farm_snapshot(event, user_id)
    recipe_text = (
        "\n农场手记解锁菜谱：" + "、".join(newly_learned)
        if newly_learned else ""
    )
    newly_available_facilities = [
        name for name, data in FACILITIES.items()
        if int(data["unlock_level"]) == next_level
        and name not in state.get("facilities", [])
    ]
    facility_text = (
        "\n新摊开的设施图纸：" + "、".join(newly_available_facilities)
        + "\n查看用料：/建造农场设施"
        if newly_available_facilities else ""
    )
    await matcher.finish(
        f"农场扩建至 Lv.{next_level}，可用地块增加为 {target}！{recipe_text}{facility_text}\n"
        "新田埂一直延伸到小溪边。年年站在最高处巡视领地，郑重宣布："
        "“以后这里要种一半粮食，一半小鱼干——反对无效喵！”"
    )


@build_facility.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    facility = args.extract_plain_text().strip()
    if facility not in FACILITIES:
        available = [
            (name, data) for name, data in FACILITIES.items()
            if int(data["unlock_level"]) <= int(state.get("level", 1))
            and name not in state.get("facilities", [])
        ]
        if not available:
            await matcher.finish(
                "年年翻遍工作台，只找出已经盖过爪印的图纸：“眼前能造的都造好啦。想往外添东西，就先看看 /扩建农场。”"
            )
        lines = [
            "年年把已经摊开的图纸压在工作台上，尾巴尖点了点材料栏："
            "“这些现在就能动工。缺什么自己看清楚，别又拿我的小鱼干垫账！”",
            "",
            "🛠️【当前可以建造】",
        ]
        for name, data in available:
            lines.extend([
                "",
                name,
                f"📦 {_format_materials(data['build'])}",
                f"🐟 小鱼干×{data['fish']:,}",
                f"建造：/建造农场设施 {name}",
            ])
        await matcher.finish("\n".join(lines))
    data = FACILITIES[facility]
    if facility in state.get("facilities", []):
        await matcher.finish(f"【{facility}】已经建好啦。再造一个只会让年年两边同时偷吃，效率没有任何提升喵。")
    if int(state.get("level", 1)) < int(data["unlock_level"]):
        await matcher.finish(
            "工具棚里没有这张图纸。年年把散落的木片重新叠好：“先看看 /扩建农场，眼前这圈田还没收拾完呢。”"
        )
    counts = Counter(user.get("inventory", []))
    missing = {
        item: quantity - counts[item]
        for item, quantity in data["build"].items() if counts[item] < quantity
    }
    if int(user.get("fish_count", 0)) < data["fish"]:
        missing["小鱼干"] = data["fish"] - int(user.get("fish_count", 0))
    if missing:
        await matcher.finish(f"建造需要：{_format_materials(data['build'], data['fish'])}\n还缺：{'、'.join(f'{k}×{v}' for k, v in missing.items())}")
    state.setdefault("facilities", []).append(facility)
    try:
        commit_progression_operation(
            user_id, consume_items=data["build"], fish_delta=-data["fish"],
            updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_facility",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
                await matcher.finish(
                    "年年推着材料车赶来时，那台设施已经立在原地了。\n\n"
                    "“咦，已经有人装好啦？材料没有少，先看看农场再决定下一步。”"
                )
        raise
    _record_items(data["build"], consume=True)
    consume_item("小鱼干", data["fish"])
    await _grant_farm_snapshot(event, user_id)
    await matcher.finish(f"【{facility}】建造完成！\n机械齿轮开始咔哒作响，年年立刻把“试吃监督员”的木牌挂在自己脖子上：“质量管理是经营的灵魂，所以第一罐必须归我喵！”")


@process_crop.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    state, completed = _advance_farm(state, user_id)
    parts = args.extract_plain_text().strip().split()
    if len(parts) != 3 or parts[0] not in FACILITIES or parts[1] not in CROPS:
        await matcher.finish("格式：/加工农产 <设施> <普通品质作物> <数量>，例如：/加工农产 果酱锅 雪绒莓 5")
    facility, crop = parts[0], parts[1]
    try:
        quantity = int(parts[2])
    except ValueError:
        quantity = 0
    if facility not in state.get("facilities", []):
        if int(FACILITIES[facility]["unlock_level"]) > int(state.get("level", 1)):
            await matcher.finish(
                "年年把你的手从机器旁拉回来：“工具棚里还没有这张图纸。先看看 /扩建农场，别对着空地塞原料呀。”"
            )
        await matcher.finish(f"农场还没有【{facility}】。使用 /建造农场设施 {facility} 查看条件。")
    if any(
        job.get("facility") == facility
        for job in state.get("processing", [])
    ):
        await matcher.finish(f"【{facility}】还在处理上一批原料。等它停下来后，再放入新的农产吧。")
    if quantity <= 0 or quantity > 99 or user.get("inventory", []).count(crop) < quantity:
        await matcher.finish(f"背包中的普通品质【{crop}】不足，或数量不在 1～99。")
    data = FACILITIES[facility]
    category = str(CROPS[crop].get("category", "蔬菜"))
    if category not in data.get("categories", ()):
        accepted = "、".join(data.get("categories", ()))
        await matcher.finish(
            f"【{facility}】只能处理：{accepted}；【{crop}】属于{category}。"
            "\n年年把原料从机器口抢救出来：“加工链也要讲配方！不是所有东西塞进去都会变好吃喵！”"
        )
    hours = float(data["hours"])
    if TIME_WHEEL in user.get("inventory", []):
        hours *= 0.80
    product = f"{crop}{data['suffix']}"
    state.setdefault("processing", []).append({
        "facility": facility,
        "crop": crop,
        "quantity": quantity,
        "product": product,
        "ready_at": time.time() + hours * 3600,
        "unit_value": int(CROPS[crop]["sell_price"] * data["multiplier"]),
    })
    try:
        commit_progression_operation(
            user_id, consume_items={crop: quantity},
            updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_processing",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
                await matcher.finish(
                    "机器忽然先“咔哒”转了起来。年年赶紧抱住你的原料篮："
                    "“里面已经有东西啦。这批没放进去，先看看正在加工什么。”"
                )
        raise
    consume_item(crop, quantity)
    await matcher.finish(
        f"【{facility}】开始加工【{crop}】×{quantity}，预计 {hours:g} 小时完成。\n"
        + ("时光之轮的微场让加工时间缩短了 20%。\n" if TIME_WHEEL in user.get("inventory", []) else "")
        + ("刚才还有完成品：" + "、".join(completed) if completed else "完成后打开 /农场 即可进入待领取加工品栏。")
    )


@nian_farm.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁。先使用 /调查旧地契。")
    expected_state = copy.deepcopy(state)
    action = args.extract_plain_text().strip()
    if action not in {"开启", "关闭"}:
        await matcher.finish("格式：/年年托管 开启 或 /年年托管 关闭\n年年每天最多替你照料两块地；她的小畦和种子都由自己的存钱罐负责。")
    state["nian_auto"] = action == "开启"
    try:
        commit_progression_operation(
            user_id,
            updates={"farm_state": state},
            expected_attributes={"farm_state": expected_state},
            reason="farm_nian_auto",
        )
    except ValueError as error:
        if "concurrent progression state" in str(error):
            await matcher.finish("农场状态刚刚发生了变化，请重新确认一次托管设置。")
        raise
    if action == "开启":
        await matcher.finish("年年接过备用水壶，努力摆出农场主的威严：“每天最多帮你看两块地！我的小畦用我自己的钱，收成还要先留宠物口粮。哼，本猫娘可是独立经营者喵！”")
    await matcher.finish("年年托管已关闭。她把水壶放回门边，小声嘟囔：“自己照顾也好……那我就负责在旁边监督，还有试吃喵。”")


@farm_feed_pet.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    try:
        state = _require_farm(user)
    except LookupError:
        await matcher.finish("农场还没解锁，暂时没有能拿去小窝的农产口粮。")
    living = list(get_niannian_life_summary(limit=8).get("living_pets", []))
    if not living:
        await matcher.finish("小窝现在还没有宠物。年年把做好的口粮认真封起来：“先留着。总有一天，会有一个淋过雨的小家伙找到这里喵。”")
    pet_name = args.extract_plain_text().strip()
    if not pet_name and len(living) == 1:
        pet_name = living[0]["pet_name"]
    if not pet_name:
        await matcher.finish(
            "格式：/农场喂宠物 <名字>\n现在住着："
            + "、".join(pet["pet_name"] for pet in living)
        )

    inventory = list(user.get("inventory", []))
    food_item = next(
        (item for item in inventory if item.endswith("营养口粮")),
        None,
    )
    reserve = int(state.get("pet_feed_reserve", 0))
    if not food_item and reserve <= 0:
        await matcher.finish(
            "农场暂时没有宠物口粮。可建造【宠物食坊】加工普通品质农产，"
            "或者开启 /年年托管，让年年的小畦在收获时留下一份。"
        )
    try:
        result = settle_farm_pet_feed(
            user_id,
            pet_name=pet_name,
            expected_farm_state=state,
            food_item=food_item,
        )
    except ValueError as error:
        if "already used" in str(error):
            await matcher.finish("你今天已经认真喂过它啦。多出来的口粮没有消耗，留到明天吧。")
        if "concurrent progression state" in str(error):
                await matcher.finish(
                    "年年数了数食盆旁的口粮，又把你手里的那份塞回去。\n\n"
                    "“数量和刚才不一样啦。这次没有喂，先重新数清楚。”"
                )
        if "food is missing" in str(error) or "reserve is empty" in str(error):
            await matcher.finish("那份口粮刚刚已经用掉了，本次没有重复喂食。")
        await matcher.finish("年年歪了歪头：“小窝里没有这个名字哦，再去 /年年的宠物 看一眼嘛。”")

    if food_item:
        consume_item(food_item, 1)
        source_text = f"【{food_item}】"
    else:
        source_text = "年年小畦留下的农产"
    await _grant_farm_event(
        event,
        user_id,
        "farm_pet_feed",
        "小碗从此不会空",
        {"pet_name": result["pet_name"]},
    )
    await matcher.finish(
        f"你用{source_text}装满小碗，【{result['pet_name']}】凑过来闻了闻，开心地大口吃起来。\n"
        f"健康：{result['health']}/100｜心情：{result['happiness']}/100\n"
        "年年把最后一点食物推到它面前，声音渐渐柔和下来：“慢慢吃哦。以前总是等不到晚饭……以后，再也不会让你挨饿了。”"
    )
