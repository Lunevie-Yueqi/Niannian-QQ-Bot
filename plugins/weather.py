import datetime
from collections import Counter

from nonebot import on_command
from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message
from nonebot.matcher import Matcher
from nonebot.params import CommandArg

from common.data_manager import (
    cancel_weather_preparation,
    commit_progression_operation,
    consume_item,
    get_or_create_user,
    get_user_by_id,
    get_weather_forecast,
    get_weather_preparation,
    log_item_stats,
    observe_weather,
    prepare_weather_preparation,
    produce_item,
    settle_expired_weather_preparation,
)
from common.world_weather import (
    WEATHER_STATION_MAINTENANCE,
    WEATHER_STATION_RULES,
    daily_weather,
    daily_weather_state,
    forecast_weather,
    free_tomorrow_omen,
    weather_icon,
    weather_sensory_hint,
    weather_station_level,
)


WEATHER_GEAR_RECIPES = {
    "压浪锚": {"断掉的鱼线": 2, "冰凉的鹅卵石": 2, "机械齿轮": 1, "破损的零件": 2},
    "压土袋": {"一个空的猫粮袋": 1, "一小撮奇怪的沙子": 3},
    "挡风帘片": {"一个空的猫粮袋": 2, "一缕普通的红色毛线": 1},
    "油布锅罩": {"一个空的猫粮袋": 2, "粗炼鱼脂": 1, "一缕普通的红色毛线": 1},
    "蓄热炉砖": {"活化岩石": 1, "一小撮奇怪的沙子": 3, "破损的零件": 2},
    "疏水沟板": {"破损的零件": 3, "一个空的猫粮袋": 1, "粗炼鱼脂": 1},
    "保温毡片": {"一个空的猫粮袋": 2, "一缕普通的红色毛线": 3},
}

WEATHER_GEAR_CLUES = {
    "压浪锚": "断线拧成短索，冷石负责下沉，齿轮和旧零件把重量锁住；浪再推，钩也不容易被抬起来。",
    "压土袋": "旧猫粮袋灌进细沙，压住的是田边湿土，不会凭空挡住整片天空。",
    "挡风帘片": "洗净的旧袋裁成帘面，再用红线缝牢，正好补住温室漏风的一角。",
    "油布锅罩": "鱼脂把旧袋纤维封出一层拒水油膜，红线只负责把罩口收紧。",
    "蓄热炉砖": "会发暖的岩石藏在砂层里，旧零件箍住外壳，热才不会一下散光。",
    "疏水沟板": "旧金属片拼成沟槽，油脂和袋片封住缝隙，雨水才能沿着田边排走。",
    "保温毡片": "旧袋夹住几层红毛线，留在里面的空气能替幼苗和玻璃挡一阵冷。",
}

PREPARATION_OPTIONS = {
    ("厨房", "防风"): ("油封火绳", 3),
    ("厨房", "防潮"): ("油布锅罩", 3),
    ("厨房", "保温"): ("蓄热炉砖", 3),
    ("钓鱼", "压浪"): ("压浪锚", 10),
    ("农场", "防风"): ("压土袋", 1),
    ("农场", "防潮"): ("疏水沟板", 1),
    ("农场", "保温"): ("保温毡片", 1),
    ("温室", "防风"): ("挡风帘片", 1),
    ("温室", "防潮"): ("油布锅罩", 1),
    ("温室", "保温"): ("保温毡片", 1),
}

def _today() -> datetime.date:
    return datetime.date.today()


def _settle_expired(user_id: str, today: datetime.date) -> None:
    expired = settle_expired_weather_preparation(user_id, today.isoformat())
    if expired and expired.get("refunded"):
        produce_item(str(expired["reserved_item"]), 1)


def _known_gear(user: dict) -> list[str]:
    inventory = Counter(user.get("inventory", []))
    remembered = {
        str(name) for name in user.get("weather_gear_recipes", [])
        if str(name) in WEATHER_GEAR_RECIPES
    }
    remembered.update(
        name for name, materials in WEATHER_GEAR_RECIPES.items()
        if inventory[name] or all(inventory[item] >= amount for item, amount in materials.items())
    )
    return [name for name in WEATHER_GEAR_RECIPES if name in remembered]


def _available_preparations(user: dict) -> list[str]:
    inventory = Counter(user.get("inventory", []))
    available: dict[str, list[str]] = {}
    for (system_name, defense), (item, _) in PREPARATION_OPTIONS.items():
        if inventory[item] > 0:
            available.setdefault(system_name, []).append(defense)
    return [f"{system}｜{'、'.join(options)}" for system, options in available.items()]


weather_matcher = on_command("天气", aliases={"明日天气", "风雨小本"}, priority=5, block=True)


@weather_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    today = _today()
    _settle_expired(user_id, today)
    user = get_or_create_user(user_id)
    current = daily_weather_state(today)
    plan = get_weather_preparation(user_id)
    forecast = get_weather_forecast(user_id, today.isoformat())
    station_level = weather_station_level(user.get("housing", {}))
    lines = [
        "🌦️【年年的风雨小本】",
        "",
        f"今天：{weather_icon(current.name)} {current.name}·{current.intensity}",
        weather_sensory_hint(current.name),
        "",
        free_tomorrow_omen(today),
    ]
    if forecast:
        lines.extend([
            "",
            f"🔭 观风台留下的明日笔迹：{forecast['predicted_family']}·{forecast['predicted_intensity']}",
            "年年把纸角折好：“这是观出来的可能，不是天空签过字的保证喵。”",
        ])
    elif station_level:
        rules = WEATHER_STATION_RULES[station_level]
        housing = user.get("housing", {})
        durability = int(housing.get("weather_station_durability", rules["durability"]))
        lines.extend([
            "",
            f"🔭 家里的观风台还能稳稳转动 {durability}/{rules['durability']} 次",
            "输入：/观测天气",
        ])
    if plan and str(plan.get("target_date")) == (today + datetime.timedelta(days=1)).isoformat():
        lines.extend([
            "",
            f"🧰 明日只护一处：{plan['system_name']}｜{plan['option_name']}",
            f"年年按住【{plan['reserved_item']}】：“猜错也不拆，天亮再看它用不用得上喵。”",
        ])
    else:
        available = _available_preparations(user)
        lines.extend([
            "",
            "📦 明日只能预留一处",
            *(available or ["年年合上针线盒，没有把你还没摸索出的东西写出来。"]),
        ])
        if available:
            lines.append("输入：/天气准备 系统 应对")
    await matcher.finish("\n".join(lines))


observe_matcher = on_command("观测天气", aliases={"观风台", "观测明日"}, priority=5, block=True)


@observe_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    observer_id = str(event.user_id)
    today = _today()
    cached = get_weather_forecast(observer_id, today.isoformat())
    if cached:
        await matcher.finish(
            f"🔭 明日笔迹：{cached['predicted_family']}·{cached['predicted_intensity']}\n\n"
            "年年把同一张纸重新推给你：“今天只记这一回。反复转镜子，也不会把天空转成你想要的样子喵。”"
        )
        return

    owner_id = observer_id
    for segment in args:
        if segment.type == "at" and str(segment.data.get("qq", "")).isdigit():
            owner_id = str(segment.data["qq"])
            break
    if owner_id == observer_id:
        plain = args.extract_plain_text().strip()
        if plain.isdigit():
            owner_id = plain

    owner = get_user_by_id(owner_id)
    if not owner:
        await matcher.finish("年年踮脚望了半天，只看见一块空屋顶：“那里没有能转动的风标，别乱指路喵。”")
        return
    level = weather_station_level(owner.get("housing", {}))
    if not level:
        if owner_id == observer_id:
            await matcher.finish(
                free_tomorrow_omen(today)
                + "\n\n年年把耳朵往后一压：“家里还没有观风台，只能先从晚霞和风味里猜到这里喵。”"
            )
        else:
            await matcher.finish("年年从那户人家的屋顶收回视线：“那里还没有观风台，拿小鱼干过去也没地方观喵。”")
        return

    rules = WEATHER_STATION_RULES[level]
    visitor_cost = int(rules["visitor_cost"]) if owner_id != observer_id else 0
    owner_share = int(visitor_cost * 0.7)
    forecast = forecast_weather(observer_id, owner_id, today, level)
    try:
        result = observe_weather(
            observer_id,
            group_id=str(event.group_id),
            station_owner_id=owner_id,
            observed_date=today.isoformat(),
            forecast=forecast,
            station_level=level,
            durability_max=int(rules["durability"]),
            guest_limit=int(rules["guest_limit"]),
            visitor_cost=visitor_cost,
            owner_share=owner_share,
        )
    except ValueError as error:
        message = str(error)
        if "insufficient fish" in message:
            await matcher.finish(
                f"年年捂住钱袋没让你往外倒：“借用这座观风台要 {visitor_cost} 条小鱼干。差着数呢，今天先看晚霞喵。”"
            )
        elif "guest limit" in message:
            await matcher.finish("观风镜转得发热，年年把排在后面的纸条收好：“今天借给外人的次数满啦，让它歇一晚喵。”")
        elif "owner reserve" in message:
            await matcher.finish("年年把最后一次能稳稳转动的刻度压住：“这一格要替房主留着。等主人看过，或者镜架维护好，再来借喵。”")
        elif "maintenance" in message:
            await matcher.finish("镜架发出干涩的轻响。年年立刻按住你的手：“再硬转就要散架了，先让房主维护一下喵。”")
        else:
            await matcher.finish("年年刚扶住镜架，风标的位置却变了：“房屋刚刚动过，等它站稳再观一次喵。”")
        return

    payment = ""
    if visitor_cost:
        payment = f"\n🐟 借台付出 {visitor_cost} 条｜房主收到 {owner_share} 条"
    remaining = result.get("durability_remaining")
    durability_text = f"\n🔧 镜架耐久 {remaining}/{rules['durability']}" if remaining is not None else ""
    await matcher.finish(
        f"🔭【明日观风笔迹】\n"
        f"{result['predicted_family']}·{result['predicted_intensity']}\n"
        f"{weather_sensory_hint(result['predicted_name'])}"
        f"{payment}{durability_text}\n\n"
        "年年眯着一只眼记下刻度，又把纸压进你手里：“能提前准备，但别把‘大概’听成‘一定’喵。”"
    )


maintain_station_matcher = on_command("维护观风台", aliases={"修理观风台"}, priority=5, block=True)


@maintain_station_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    housing = dict(user.get("housing", {}) or {})
    level = weather_station_level(housing)
    if not level:
        await matcher.finish("年年翻了翻空工具箱：“家里还没有观风台，先别对着空气磨镜片喵。”")
        return
    rules = WEATHER_STATION_RULES[level]
    cap = int(rules["durability"])
    old_cap = max(0, int(housing.get("weather_station_durability_cap", 0) or 0))
    current = int(housing.get("weather_station_durability", cap if not old_cap else 0) or 0)
    if cap > old_cap and old_cap:
        current += cap - old_cap
    current = min(cap, current)
    if current >= cap:
        await matcher.finish("年年拨了拨转得顺滑的风标：“好好的，别为了显得勤快把镜片磨薄了喵。”")
        return
    maintenance = WEATHER_STATION_MAINTENANCE[level]
    repair_gain = int(maintenance["durability_gain"])
    fish_cost = int(maintenance["fish_cost"])
    material_cost = dict(maintenance["materials"])
    if current > cap - repair_gain:
        await matcher.finish(
            f"年年用指尖试了试镜圈，又把工具箱扣回去：\n"
            f"🔧 当前耐久 {current}/{cap}\n"
            f"⚠️ 降到 {cap - repair_gain}/{cap} 或更低再维护\n\n"
            "“只磨掉这一点就拆镜架，材料可不是让你拿来摆阔的喵！”"
        )
        return
    inventory = Counter(user.get("inventory", []))
    missing = [
        f"{name}×{amount - inventory[name]}"
        for name, amount in material_cost.items()
        if inventory[name] < amount
    ]
    fish_missing = max(0, fish_cost - int(user.get("fish_count", 0)))
    if missing:
        if fish_missing:
            missing.append(f"小鱼干×{fish_missing}")
        await matcher.finish(
            "年年把松动的镜圈托在掌心：\n"
            f"⚠️ 还差：{'、'.join(missing)}\n\n"
            "“镜片、磨料和支架都得重新收拾。少一样，也不能拿口水糊弄喵！”"
        )
        return
    if fish_missing:
        await matcher.finish(
            "年年按住瘪下去的钱袋，没有让你继续往外倒：\n"
            f"⚠️ 还差：小鱼干×{fish_missing}\n\n"
            "“修镜架不是给玻璃珠擦擦脸，工匠的钱也不能赖掉喵！”"
        )
        return
    repaired = min(cap, current + repair_gain)
    new_housing = dict(housing)
    new_housing["weather_station_durability"] = repaired
    new_housing["weather_station_durability_cap"] = cap
    try:
        commit_progression_operation(
            user_id,
            consume_items=material_cost,
            fish_delta=-fish_cost,
            updates={"housing": new_housing},
            expected_attributes={"housing": housing},
            reason="maintain_weather_station",
        )
    except ValueError as error:
        if "insufficient fish" in str(error):
            await matcher.finish("年年按住钱袋重新数了一遍：“小鱼干刚刚少了些，这回没有拆镜架。攒够再来喵。”")
            return
        await matcher.finish("年年刚拧紧一颗螺丝，又把它慢慢退了出来：“背包或屋顶刚刚变过。这回没扣材料，重新来喵。”")
        return
    for name, amount in material_cost.items():
        consume_item(name, amount)
    consume_item("小鱼干", fish_cost)
    await matcher.finish(
        f"🔧 观风台耐久 {current} → {repaired}/{cap}\n"
        f"📦 用去：{'、'.join(f'{name}×{amount}' for name, amount in material_cost.items())}\n"
        f"🐟 工匠收下 {fish_cost} 条小鱼干\n\n"
        "年年擦掉鼻尖上的细沙，故作镇定地别过脸：“转得这么顺，当然是镜片合适。才不是我手巧得过分喵。”"
    )


weather_gear_matcher = on_command("天气用具", aliases={"风雨用具"}, priority=5, block=True)


@weather_gear_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    known = _known_gear(user)
    if not known:
        await matcher.finish(
            "🧰【风雨工具盒】\n年年摊开爪子：“现在还是空的喵。”"
        )
        return
    remembered = list(user.get("weather_gear_recipes", []))
    if set(known) - set(remembered):
        commit_progression_operation(
            user_id,
            updates={"weather_gear_recipes": known},
            reason="discover_weather_gear_recipe",
        )
    lines = ["🧰【年年的风雨工具盒】"]
    for name in known:
        materials = WEATHER_GEAR_RECIPES[name]
        lines.extend([
            "", f"【{name}】",
            "、".join(f"{item}×{amount}" for item, amount in materials.items()),
            WEATHER_GEAR_CLUES[name],
        ])
    lines.extend(["", "制作：/制作天气用具 名称 数量"])
    await matcher.finish("\n".join(lines))


make_weather_gear_matcher = on_command("制作天气用具", aliases={"制作风雨用具"}, priority=5, block=True)


@make_weather_gear_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    raw = args.extract_plain_text().strip()
    parts = raw.rsplit(maxsplit=1)
    quantity = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 1
    item_name = parts[0].strip() if len(parts) == 2 and parts[1].isdigit() else raw
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    known = set(_known_gear(user))
    if item_name not in known or quantity < 1 or quantity > 20:
        await matcher.finish(
            "年年摇摇头：“工具盒里没有这项。一次最多做 20 件喵。”"
        )
        return
    inventory = Counter(user.get("inventory", []))
    materials = {name: amount * quantity for name, amount in WEATHER_GEAR_RECIPES[item_name].items()}
    if item_name not in user.get("weather_gear_recipes", []):
        remembered = list(user.get("weather_gear_recipes", []))
        remembered.append(item_name)
        commit_progression_operation(
            user_id,
            updates={"weather_gear_recipes": list(dict.fromkeys(remembered))},
            reason="discover_weather_gear_recipe",
        )
    missing = [f"{name}×{amount - inventory[name]}" for name, amount in materials.items() if inventory[name] < amount]
    if missing:
        await matcher.finish(
            f"⚠️ 还差：{'、'.join(missing)}\n\n"
            "年年把材料重新拢回你面前：“这次一件都没扣。凑齐再缝，不然做到一半散架更丢脸喵。”"
        )
        return
    try:
        commit_progression_operation(
            user_id,
            consume_items=materials,
            grant_items={item_name: quantity},
            reason=f"craft_weather_gear:{item_name}",
        )
    except ValueError:
        await matcher.finish("年年刚打好结，又立刻把手松开：“背包刚刚变了。这次没做成，也没多扣喵。”")
        return
    for name, amount in materials.items():
        consume_item(name, amount)
    produce_item(item_name, quantity)
    await matcher.finish(
        f"🧰 【{item_name}】×{quantity}\n"
        f"📦 用去：{'、'.join(f'{name}×{amount}' for name, amount in materials.items())}\n\n"
        "年年咬断最后一截线头，把成品塞进你手心：“旧东西也有旧东西的用处。收好，别等风来了才乱翻喵。”"
    )


weather_prepare_matcher = on_command("天气准备", aliases={"明日准备", "风雨准备"}, priority=5, block=True)


@weather_prepare_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    today = _today()
    target_date = today + datetime.timedelta(days=1)
    _settle_expired(user_id, today)
    raw = args.extract_plain_text().strip()
    if raw in {"取消", "取消准备", "不准备"}:
        try:
            cancelled = cancel_weather_preparation(user_id)
        except ValueError:
            await matcher.finish("年年按住已经用过的小包：“今天已经动过它了，不能再当成没准备过喵。”")
            return
        if not cancelled:
            await matcher.finish("年年翻开空白页：“本来就没有预留东西呀。”")
            return
        produce_item(str(cancelled["reserved_item"]), 1)
        await matcher.finish(f"年年把【{cancelled['reserved_item']}】原样塞回背包：“好啦，明天临场再决定喵。”")
        return

    tokens = raw.split()
    system_name = tokens[0] if tokens else ""
    defense = tokens[1] if len(tokens) > 1 else ""
    option_tail = " ".join(tokens[2:]).strip()
    choice = PREPARATION_OPTIONS.get((system_name, defense))
    user = get_or_create_user(user_id)
    if not choice:
        available = _available_preparations(user)
        await matcher.finish(
            "年年竖起一根手指：“明天只能押一处，也得写清想防什么喵。”\n\n"
            + ("\n".join(available) if available else "手边还没有能提前预留的熟悉用具。")
            + "\n\n例：/天气准备 厨房 防风"
        )
        return
    if system_name == "温室":
        ecosystems = list(user.get("dream_greenhouse", {}).get("ecosystems", []))
        if not option_tail or option_tail not in ecosystems:
            await matcher.finish("年年抱着用具站在门边：“告诉我要护住哪一处已经建好的栖息地喵。”")
            return
    reserved_item, uses_total = choice
    inventory = Counter(user.get("inventory", []))
    previous = get_weather_preparation(user_id)
    reusable = int(bool(previous and not previous.get("activated") and previous.get("reserved_item") == reserved_item))
    if inventory[reserved_item] + reusable < 1:
        await matcher.finish(
            "年年把空着的位置挡在身后，耳朵轻轻往下一压：“手边还没有能守住这一处的东西。这次什么都没扣喵。”"
        )
        return
    option_name = defense + (f"｜{option_tail}" if option_tail else "")
    try:
        prepare_weather_preparation(
            user_id,
            target_date=target_date.isoformat(),
            system_name=system_name,
            option_name=option_name,
            reserved_item=reserved_item,
            uses_total=uses_total,
        )
    except ValueError as error:
        if "partial weather preparation item" in str(error):
            await matcher.finish("年年捏了捏烧短的火绳：“只剩半截，不能提前守一整夜。先用完，或者再做一束完整的喵。”")
        else:
            await matcher.finish("年年刚把小包压进盒子，又立刻拿了出来：“背包刚刚变了，这次没有预留成功喵。”")
        return
    if previous:
        produce_item(str(previous["reserved_item"]), 1)
    consume_item(reserved_item, 1)
    await matcher.finish(
        f"🧰 明日准备：{system_name}｜{option_name}\n"
        f"📦 已预留：【{reserved_item}】×1\n\n"
        "年年把小包压在风雨本下面，尾巴尖轻轻一翘：“天亮才知道押没押中。猜错也不许赖天空提前告诉得太少喵。”"
    )
