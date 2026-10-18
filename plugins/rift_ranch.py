"""裂隙收容与自动化牧场的沉浸式指令层。"""

import math
from collections import Counter

from nonebot import get_bot, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.matcher import Matcher
from nonebot.params import CommandArg

from common.config import bot_state
from common.data_manager import (
    consume_item,
    get_or_create_user,
    log_item_stats,
    produce_item,
    rift_ranch_service,
)
from common.rift_ranch import (
    CONTAINER_RECIPES,
    DIETS,
    INTENSITIES,
    JOBS,
    MOOD_EFFECTS,
    RANCH_LEVELS,
    RANCH_OPEN_REQUIREMENT,
    RANCH_SPECIES,
    FACILITY_UPGRADE_COSTS,
    resolve_intensity,
    resolve_job,
)
from .rift_data import EQUIPMENT_STATS
from .rift_purification import calculate_bond_power
from plugins.achievements import (
    ACHIEVEMENT_CATEGORIES,
    grant_backfillable_achievements,
    grant_recorded_achievement,
)


RANCH_ACHIEVEMENT_NAMES = set(ACHIEVEMENT_CATEGORIES["星纹围栏"])


async def _grant_ranch_snapshot(
    event: GroupMessageEvent, user_id: str
) -> None:
    await grant_backfillable_achievements(
        get_bot(), event, user_id, RANCH_ACHIEVEMENT_NAMES
    )


async def _grant_ranch_event(
    event: GroupMessageEvent,
    user_id: str,
    event_key: str,
    achievement_name: str,
    payload: dict | None = None,
) -> None:
    await grant_recorded_achievement(
        get_bot(), event, user_id, event_key, achievement_name, payload
    )


ranch_status_matcher = on_command(
    "裂隙牧场", aliases={"牧场名册", "我的裂隙牧场"}, priority=5, block=True
)
open_ranch_matcher = on_command(
    "建立裂隙牧场", aliases={"修建裂隙牧场"}, priority=5, block=True
)
ranch_workshop_matcher = on_command(
    "牧场工坊", aliases={"收容工坊"}, priority=5, block=True
)
craft_container_matcher = on_command(
    "制作收容匣", aliases={"缝制收容匣"}, priority=5, block=True
)
capture_matcher = on_command(
    "裂隙收容", aliases={"收容造物", "抓捕造物"}, priority=5, block=True
)
assign_matcher = on_command(
    "安排造物", aliases={"牧场安排"}, priority=5, block=True
)
intensity_matcher = on_command(
    "调整工作节奏", aliases={"调整压榨", "压榨程度", "调亮工灯"}, priority=5, block=True
)
feed_matcher = on_command(
    "喂养造物", aliases={"投喂造物"}, priority=5, block=True
)
collect_matcher = on_command(
    "牧场收获", aliases={"领取牧场产物"}, priority=5, block=True
)
soothe_matcher = on_command(
    "安抚牧场", aliases={"牧场熏香"}, priority=5, block=True
)
repair_matcher = on_command(
    "修理裂隙牧场", aliases={"修复裂隙牧场"}, priority=5, block=True
)
upgrade_ranch_matcher = on_command(
    "扩建裂隙牧场", aliases={"升级裂隙牧场"}, priority=5, block=True
)
upgrade_facility_matcher = on_command(
    "强化牧场设施", aliases={"升级牧场设施"}, priority=5, block=True
)
memory_corner_matcher = on_command(
    "修补回忆角", aliases={"修复旧相框", "铺设记忆走廊"}, priority=5, block=True
)
suppress_riot_matcher = on_command(
    "镇压暴动", aliases={"牧场镇压"}, priority=4, block=True
)
ranch_codex_matcher = on_command(
    "收容图鉴", aliases={"造物图鉴"}, priority=5, block=True
)
rename_creature_matcher = on_command(
    "给造物起名", aliases={"造物改名"}, priority=5, block=True
)
release_creature_matcher = on_command(
    "送回裂隙", aliases={"放归造物"}, priority=5, block=True
)
ranch_help_matcher = on_command(
    "裂隙牧场帮助", aliases={"收容帮助", "牧场帮助"}, priority=5, block=True
)


def _mood() -> str:
    value = str(bot_state.get("current_mood", "平静"))
    return value if value in MOOD_EFFECTS else "平静"


def _display_name(creature: dict) -> str:
    return str(
        creature.get("nickname")
        or creature.get("species", {}).get("name")
        or "没取好名字的小家伙"
    )


def _ranch_node(bot: Bot, content: str) -> dict:
    return {
        "type": "node",
        "data": {"name": "年年", "uin": bot.self_id, "content": content},
    }


async def _send_ranch_sections(
    bot: Bot,
    event: GroupMessageEvent,
    sections: list[str],
) -> None:
    nodes = [_ranch_node(bot, section) for section in sections if section]
    try:
        await bot.send_group_forward_msg(
            group_id=event.group_id,
            messages=nodes,
        )
    except Exception as error:
        print(f"发送裂隙牧场合并转发消息失败: {error}，降级为分段消息。")
        for section in sections:
            if section:
                await bot.send(event, section)


def _format_cost(items: dict[str, int], *, fish: int = 0, fragments: int = 0) -> str:
    pieces = [f"{name}×{int(quantity)}" for name, quantity in items.items()]
    if fish:
        pieces.append(f"小鱼干×{int(fish):,}")
    if fragments:
        pieces.append(f"裂隙碎片×{int(fragments):,}")
    return "、".join(pieces)


def _record_items(items: dict[str, int], *, consume: bool) -> None:
    recorder = consume_item if consume else produce_item
    for item_name, quantity in items.items():
        if int(quantity) > 0:
            recorder(item_name, int(quantity))


def _pressure_scent(value: float) -> str:
    value = float(value)
    if value < 20:
        return "气息软乎乎的，暂时没有坏念头"
    if value < 45:
        return "偶尔会偷瞄围栏，还愿意听劝"
    if value < 70:
        return "尾音里已经有一点不高兴"
    if value < 90:
        return "爪印很重，最好别再把灯催亮"
    return "围栏正在发抖；它只差最后一点火星"


def _loyalty_scent(value: float) -> str:
    value = float(value)
    if value >= 80:
        return "会主动把背后交给你"
    if value >= 55:
        return "认得饭盆，也认得你的脚步"
    if value >= 30:
        return "愿意留下，但还没完全放心"
    return "一听见你靠近就把身体绷紧"


def _aptitude_text(species: dict) -> str:
    order = ("drying", "assembly", "mining", "farming", "special")
    parts = []
    for job in order:
        if job in species.get("aptitudes", {}):
            paws = "爪" * int(species["aptitudes"][job])
            parts.append(f"{JOBS[job]['name']}·{paws}")
    return "｜".join(parts)


def _food_text(species: dict) -> str:
    diet = DIETS[species["diet"]]
    entries = []
    for item_name, (cycles, _, _) in diet.items():
        if item_name == species["craving"]:
            entries.append(f"最惦记【{item_name}】")
        else:
            entries.append(f"{item_name}≈{cycles:g}轮口粮")
    return "、".join(entries)


def _parse_id_and_tail(raw: str) -> tuple[int, str]:
    parts = str(raw).strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[0].isdigit():
        raise ValueError("usage")
    return int(parts[0]), parts[1].strip()


def _parse_id_item_quantity(raw: str) -> tuple[int, str, int]:
    parts = str(raw).strip().split()
    if len(parts) < 3 or not parts[0].isdigit() or not parts[-1].isdigit():
        raise ValueError("usage")
    quantity = int(parts[-1])
    item_name = " ".join(parts[1:-1]).strip()
    if not item_name:
        raise ValueError("usage")
    return int(parts[0]), item_name, quantity


def _shortage_text(user: dict, items: dict[str, int], fish: int = 0, fragments: int = 0) -> str:
    inventory = Counter(user.get("inventory", []))
    missing = []
    for item_name, quantity in items.items():
        lack = int(quantity) - int(inventory[item_name])
        if lack > 0:
            missing.append(f"{item_name}还差{lack}")
    fish_lack = int(fish) - int(user.get("fish_count", 0))
    if fish_lack > 0:
        missing.append(f"小鱼干还差{fish_lack:,}")
    fragment_lack = int(fragments) - int(user.get("rift_fragments", 0))
    if fragment_lack > 0:
        missing.append(f"裂隙碎片还差{fragment_lack:,}")
    return "、".join(missing) or "刚才有人动过小钱袋，再清点一次"


def _advanced_equipment(user: dict) -> bool:
    equipment = user.get("nian_equipment", {}) or {}
    equipped = [name for name in equipment.values() if name]
    if len(equipped) < 3:
        return False
    base_power = sum(int(EQUIPMENT_STATS.get(name, {}).get("power", 0)) for name in equipped)
    has_high_tier = any(
        str(EQUIPMENT_STATS.get(name, {}).get("tier", "")).startswith(
            ("T4", "T5", "T6", "T7")
        )
        for name in equipped
    )
    return has_high_tier or base_power >= 100


def _closed_ranch_text(user: dict) -> str:
    floor = int(user.get("rift_floor", 0))
    if floor < int(RANCH_OPEN_REQUIREMENT["floor"]):
        return (
            "年年把你领到后山，拨开草丛后却只露出一截生锈门牌。\n"
            "她贴着门缝嗅了嗅，很快用尾巴把你的眼睛遮住：\n"
            "“现在里面只有太深的黑味。先陪本小姐多走几段裂隙，"
            "等门自己认得我们的脚步，再回来。”"
        )
    preview = rift_ranch_service.preview_open_ranch(str(user["id"]))
    selected = _format_cost(
        preview["consume_items"],
        fish=preview["fish_required"],
    )
    missing_lines = []
    for entry in preview["missing"]:
        if entry["type"] == "fixed":
            missing_lines.append(
                f"{entry['name']}还差 {int(entry['quantity'])} 格"
            )
        else:
            missing_lines.append(
                f"料筐里还差 {int(entry['quantity'])} 份旧料"
            )
    fish_lack = max(0, preview["fish_required"] - preview["fish"])
    if fish_lack:
        missing_lines.append(f"小鱼干钱袋瘪瘪的，还差 {fish_lack:,}")
    shortage = (
        "\n年年用指尖轻轻戳了戳图纸："
        + "、".join(missing_lines)
        + "。"
        if missing_lines else
        "\n年年悄悄把小锤子塞进你掌心：『材料攒齐啦。只要你点头，我就去点亮第一盏灯。』"
    )
    return (
        "年年从草堆里翻出一卷旧图纸，小心翼翼地拍掉上面的灰尘。\n"
        "『旧棚子还能救的！我会从你包里挑出最多的材料，才不会浪费呢。』\n\n"
        f"她选好的第一车建材：\n✦ {selected}\n"
        f"{shortage}\n\n"
        "💡 准备好后可以对我说：【建立裂隙牧场】"
    )


def _settlement_alert(settlement: dict) -> str:
    if not settlement:
        return ""
    lines = []
    if settlement.get("new_rioters"):
        count = len(settlement["new_rioters"])
        lines.extend([
            "",
            "⚠️ 【围栏外传来异响】",
            f"年年的耳朵紧张地折了起来，小本子上有 {count} 个名字变得通红。",
        ])
        if settlement.get("bank_theft"):
            lines.append(
                f"她心疼地抱住破了个洞的钱袋，眼巴巴地看着你：『少了 {int(settlement['bank_theft']):,} 条小鱼干……呜。』"
            )
        if settlement.get("destroyed"):
            lost = "、".join(
                f"{name}×{quantity}"
                for name, quantity in settlement["destroyed"].items()
            )
            lines.append(f"收获箱也遭殃了，散落了这些：{lost}。")
        lines.append("『穿好装备再进去好不好？我陪你一起，千万别受伤了。』")
    return "\n".join(lines)


@ranch_status_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(user))
        return
    snapshot = rift_ranch_service.settle_and_snapshot(user_id, _mood())
    _record_items(snapshot["settlement"].get("consumed", {}), consume=True)
    await _grant_ranch_snapshot(event, user_id)
    profile = snapshot["profile"]
    limits = snapshot["limits"]
    creatures = snapshot["creatures"]
    overview = [
        f"🏚️年年的裂隙牧场 (Lv.{profile['level']})",
        "年年坐在高高的木箱上翻开账本，尾巴卷着铅笔，一副谁也别想糊弄她的样子。",
        "",
        f"▸ 居民：{len(creatures)}/{limits['capacity']} ｜ 开工：{sum(bool(c.get('job')) and c.get('status') != 'riot' for c in creatures)}/{limits['work_slots']}",
        f"▸ 坚固度：{profile['durability']}/100 ｜ 年年心情：{_mood()}",
    ]
    sections = ["\n".join(overview)]
    if profile.get("warehouse"):
        sections.append("\n".join([
            "📦【还没搬回家的收获】",
            "、".join(
                f"{name}×{quantity}"
                for name, quantity in profile["warehouse"].items()
            ),
        ]))
    if not creatures:
        sections.append("\n".join([
            "围栏里空荡荡的。",
            "年年拽了拽你的衣角：『先做个收容匣，去裂隙里带些新朋友回来吧？』",
        ]))
    for creature in creatures:
        species = creature["species"]
        job = JOBS.get(creature.get("job"), {}).get("name", "休息中")
        intensity = INTENSITIES.get(
            creature.get("intensity"), INTENSITIES["normal"]
        )["name"]
        status = "💢暴动中" if creature["status"] == "riot" else job
        sections.append("\n".join([
            f"#{creature['creature_id']}【{_display_name(creature)}】Lv.{creature['level']} ｜ {species['temperament']}",
            f"[{status}] 效率:{intensity} ｜ 余粮:约{float(creature['feed_cycles']):.1f}轮",
            f"压力 {float(creature['resentment']):.0f}/100 ｜ 亲近 {float(creature['loyalty']):.0f}/100",
            f"状态：{_pressure_scent(creature['resentment'])}。{_loyalty_scent(creature['loyalty'])}",
        ]))
    closing = [snapshot["settlement"]["mood_line"]]
    if snapshot["settlement"].get("consumed"):
        used = "、".join(
            f"{name}×{quantity}"
            for name, quantity in snapshot["settlement"]["consumed"].items()
        )
        closing.append(f"※ 本轮消耗了：{used}。")
    closing.extend([
        "",
        "『有什么不懂的，随时看【裂隙牧场帮助】哦。我会一直在这里等你的。』",
    ])
    alert = _settlement_alert(snapshot.get("settlement", {}))
    if alert:
        closing.append(alert)
    sections.append("\n".join(closing))
    full_text = "\n\n".join(sections)
    if len(creatures) < 2 and len(full_text) <= 700:
        await matcher.finish(full_text)
    await _send_ranch_sections(bot, event, sections)


@open_ranch_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if rift_ranch_service.is_open(user_id):
        await matcher.finish(
            "年年从棚顶探出一张沾灰的小脸：“早就建好啦！你是来帮忙，还是来看本小姐一个人忙得团团转？”"
        )
        return
    try:
        result = rift_ranch_service.open_ranch(user_id)
    except PermissionError:
        await matcher.finish(_closed_ranch_text(user))
        return
    except ValueError:
        preview = rift_ranch_service.preview_open_ranch(user_id)
        planned = _format_cost(
            preview["consume_items"],
            fish=preview["fish_required"],
        )
        await matcher.finish(
            "锤子举到一半，年年又蹲回料堆里数了一遍，耳朵一点点垂下来。\n"
            f"“现在能挑出来的是【{planned}】，可三只料筐还没全压实。"
            "先把裂隙旧料、棚屋骨料和能久放的吃食带回来；哪样堆得最多，"
            "本小姐就先拿哪样，不让它们继续躺在背包里睡大觉。”"
        )
        return
    _record_items(result["opening_cost"]["items"], consume=True)
    consume_item("小鱼干", int(result["opening_cost"]["fish"]))
    await _grant_ranch_snapshot(event, user_id)
    await matcher.finish(
        "最后一枚机械齿轮“咔哒”咬住，旧棚子的灯竟一盏接一盏亮了起来。\n\n"
        "年年站在门口，鼻尖和衣袖全是灰，还要叉着腰装得很神气：\n"
        "“从今天起，这里归本小姐管！你负责抓、负责喂、负责修，"
        "我负责……监督你有没有偷懒。”\n\n"
        "她转过身时，尾巴已经偷偷把写着你名字的另一块门牌挂到了自己旁边。\n"
        "“先去【牧场工坊】缝一只收容匣。以后从裂隙里带回来的，"
        "不只是冷冰冰的战利品啦。”"
    )


@ranch_workshop_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    snapshot = rift_ranch_service.snapshot(user_id)
    known_species = len(set(snapshot["profile"].get("known_species", [])))
    basic = CONTAINER_RECIPES["裂隙收容匣"]
    lines = [
        "🧰【年年的收容匣小工坊】",
        "年年叼着护目镜腿，把一团乱线推到你面前：",
        "“匣子不是笼子。它只把快散掉的形状缝稳，能不能留下，还得看对方肯不肯。”",
        "",
        "【裂隙收容匣】",
        f"她掰着爪尖清点：{_format_cost(basic['items'], fish=basic['fish'])}",
        "工作台木牌：制作收容匣 普通 数量",
    ]
    if known_species >= int(CONTAINER_RECIPES["星辉收容匣"]["unlock_species"]):
        star = CONTAINER_RECIPES["星辉收容匣"]
        lines.extend([
            "",
            "【星辉收容匣】",
            "年年把一颗旧球嵌进匣心，星光沿着划痕慢慢亮起来。",
            f"她压低声音报账：{_format_cost(star['items'], fish=star['fish'])}",
            "工作台木牌：制作收容匣 星辉 数量",
        ])
    else:
        lines.extend([
            "",
            "工作台最里面还压着一张会发光的缝法。",
            "年年立刻用手肘挡住：“等我们真正照顾过几种不同脾气的家伙，再给你看。现在看了也只会把线缝到自己袖子上。”",
        ])
    await matcher.finish("\n".join(lines))


@craft_container_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()
):
    user_id = str(event.user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    raw = args.extract_plain_text().strip()
    parts = raw.split()
    kind = parts[0] if parts else "普通"
    quantity = 1
    if len(parts) >= 2:
        if not parts[-1].isdigit():
            await matcher.finish(
                "年年把一根线绕到你指尖：“照着工作台刻呀——【制作收容匣 普通 2】。数量要写小小的整数。”"
            )
            return
        quantity = int(parts[-1])
    if quantity <= 0 or quantity > 20:
        await matcher.finish(
            "年年用针尖把数字圈住：“一次写 1 到 20 只。再多的话，本小姐的爪垫会先宣布罢工。”"
        )
        return
    container = "星辉收容匣" if "星" in kind else "裂隙收容匣"
    try:
        result = rift_ranch_service.craft_container(user_id, container, quantity)
    except PermissionError:
        if not rift_ranch_service.is_open(user_id):
            await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        else:
            await matcher.finish(
                "年年“啪”地合上那张发光图纸：“还没学会照顾三种脾气，就想碰这道缝法？先把围栏里的名字记熟啦。”"
            )
        return
    except (ValueError, LookupError):
        recipe = CONTAINER_RECIPES.get(container, {})
        user = get_or_create_user(user_id)
        scaled_items = {
            name: amount * max(1, quantity)
            for name, amount in recipe.get("items", {}).items()
        }
        await matcher.finish(
            "缝到一半，年年的针尖碰到了空盒底。\n"
            f"她把小本本翻给你看：“{_shortage_text(user, scaled_items, int(recipe.get('fish', 0)) * max(1, quantity))}。"
            "缺口补齐再来，本小姐会替你把线头藏好。”"
        )
        return
    _record_items(
        {
            name: amount * result["quantity"]
            for name, amount in CONTAINER_RECIPES[container]["items"].items()
        },
        consume=True,
    )
    consume_item(
        "小鱼干",
        int(CONTAINER_RECIPES[container]["fish"]) * result["quantity"],
    )
    produce_item(container, result["quantity"])
    await _grant_ranch_snapshot(event, user_id)
    await matcher.finish(
        f"针脚收紧，一只【{container}】在年年掌心“嗡”地亮了一下。\n"
        f"她把做好的 {result['quantity']} 只匣子塞进你怀里，又认真按了按最上面的搭扣：\n"
        "“裂隙里打赢以后，闻到能留下的气息，就翻开【裂隙收容】那块木牌。"
        "会挣脱也很正常，不许因为一次失败就冲它发脾气——那是本小姐才有的特权。”"
    )


@capture_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()
):
    user_id = str(event.user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    raw = args.extract_plain_text().strip()
    container = "星辉收容匣" if "星" in raw else "裂隙收容匣"
    try:
        result = rift_ranch_service.capture(user_id, container)
    except PermissionError:
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    except OverflowError as error:
        if "species limit" in str(error):
            await matcher.finish(
                "匣子刚靠近，那道熟悉的气息就轻轻绕着年年的指尖打了个转，然后推回了她的手。\n"
                "年年看了看围栏里已经住下的同伴，把匣子塞回你怀里：\n"
                "『这种脾气的小家伙，我们已经照顾得很熟练啦，再强留的话会让大家觉得拥挤的。"
                "匣子没坏哦，把它留给下一次真正未知的相遇吧！』"
            )
        else:
            await matcher.finish(
                "年年抱着匣子在围栏前数了好几遍，最后无奈地摇摇头：\n"
                "『家里实在住不下啦！我们先把围栏扩建一下，或者好好跟某位朋友道别再接新的朋友吧。"
                "不可以把小家伙可怜巴巴地留在门外哦。』"
            )
        return
    except LookupError:
        await matcher.finish(
            "年年打开玻璃瓶，里面只跑出来一点凉凉的微风。\n"
            "她有些懊恼地把空瓶子藏到身后，小声嘟囔："
            "『气息散掉啦……要在裂隙里重新打赢一只愿意留下影子的家伙，而且半小时内就要带回来给我才行哦。』"
        )
        return
    except ValueError:
        await matcher.finish(
            f"年年翻遍了你的口袋，只找出一团乱糟糟的毛线："
            f"『哎呀，没有【{container}】啦！我们先回【牧场工坊】缝一只吧，空着手可抱不住裂隙里的影子。』"
        )
        return
    consume_item(container, 1)
    await _grant_ranch_snapshot(event, user_id)
    if result["success"]:
        await matcher.finish(
            "匣子连续震动了三下，然后乖乖安静了下来。\n"
            f"一道柔和的星光落在围栏里，慢慢变成了【{result['species_name']}】的轮廓。\n\n"
            "年年一开始紧张地躲在你背后，见它没有扑过来，又迈着轻快的猫步绕到前面：\n"
            f"『咳咳，欢迎来到新家！以后你就是 #{result['creature_id']} 啦，要按时干饭，认真干活，"
            "还有哦——绝对不可以和本小姐抢这个笨蛋！』\n\n"
            "💡 快去查阅【收容图鉴】了解它的喜好吧。添好饭、挂好木牌，它就能在新家点亮第一盏灯啦。"
        )
    else:
        await matcher.finish(
            f"匣子刚合上，【{result['species_name']}】就『砰』地一下撞开星光，头也不回地跑进了裂隙深处。\n\n"
            "年年愣了一下，把坏掉的搭扣攥在手心里，转身看到你失落的样子，赶忙安慰道：\n"
            "『没关系的，它只是有点怕生，还不认识我们呢。"
            "我已经把它的气味悄悄记在下一个匣子里啦，下次遇见，一定能用小鱼干把它骗回来！』"
        )


@assign_matcher.handle()
async def _(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()
):
    user_id = str(event.user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    raw = args.extract_plain_text().strip()
    try:
        creature_id, job_text = _parse_id_and_tail(raw)
    except ValueError:
        await matcher.finish(
            "年年咬着铅笔头，有些苦恼地看着你：\n"
            "“木牌要按【安排造物 编号 岗位】刻哦。岗位可以说：鱼干、碎片、挖矿、种地、凝露，或者休息。”"
        )
        return
    resolved = resolve_job(job_text)
    if resolved is None:
        await matcher.finish(
            "“好像没有这个岗位呢……”年年凑近看了一眼你写的字，\n"
            "“只能写鱼干、碎片、挖矿、种地、凝露，或者休息，不要写错啦。”"
        )
        return
    try:
        creature = rift_ranch_service.assign(
            user_id, creature_id, resolved, _mood()
        )
    except LookupError:
        await matcher.finish("年年沿着编号找了一圈：“围栏里没有这个名字。先翻开牧场账本，看清门前的小号码呀。”")
        return
    except OverflowError:
        await matcher.finish(
            "年年张开双臂挡在传送带前：“开工位已经挤满啦！让其他小家伙先休息一下，或者等我们扩建了围栏再说吧。”"
        )
        return
    except PermissionError:
        await matcher.finish(
            "围栏深处传来不安的低吼声。年年一把攥住你的手腕：\n"
            "“它们现在听不进排班的！先穿好信物，陪我一起把大家的怒火安抚下来！”"
        )
        return
    except ValueError:
        snapshot = rift_ranch_service.snapshot(user_id)
        creature = next(
            (c for c in snapshot.get("creatures", []) if c["creature_id"] == creature_id),
            None,
        )
        suitable = _aptitude_text(creature["species"]) if creature else "看看图鉴里的记录呀"
        await matcher.finish(
            "『哎呀，它对着机器完全不知道该干嘛呢。』年年温柔地摸了摸它的头，转头对你说：\n"
            f"『不要勉强它做不喜欢的事情啦，它真正擅长的是：{suitable}。』"
        )
        return
    await _grant_ranch_snapshot(event, user_id)
    if resolved:
        material_lines = {
            "drying": "不仅会磨损一点零件，它还会悄悄从你最多的旧料和鱼获筐里各顺走一份当零食",
            "assembly": "干活很费零件的，而且它总会顺手从旧料和棚屋骨料里各拿走一份",
            "mining": "这可是苦力活，很费零件哦。它还会从裂隙旧料和矿具筐里各抓一份垫肚子",
            "farming": "除了磨坏零件和吃掉一份旧料，它还需要消耗田里积攒的两份肥料或农产",
            "special": "这种精细活最辛苦啦，除了磨零件，还要吃掉一份旧料和两份闪着微光的稀有材料",
        }
        await matcher.finish(
            f"年年踮起脚尖，把 #{creature_id}【{_display_name(creature)}】的名牌挂到【{JOBS[resolved]['name']}】旁边。\n\n"
            "📊【这块木牌上写着】\n\n"
            "每 4 小时走完一班\n\n"
            "进度攒满一件，收获才会落进箱子\n\n"
            f"⚠️ {material_lines[resolved]}。\n\n"
            "年年拍掉爪垫上的灰，顺手检查了一遍饭盆：“料槽和饭盆都别空。"
            "多出来的口粮……我只是替大家看着，才没有偷吃。”"
        )
    else:
        await matcher.finish(
            f"年年帮 #{creature_id}【{_display_name(creature)}】摘下工牌，仔细掸掉它肩上的灰尘：\n"
            "『去好好睡一觉吧~ 休息能慢慢散掉积累的压力哦。我、我才不是突然心软，是怕大家累坏了没法干活！』"
        )


@intensity_matcher.handle()
async def _(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()
):
    user_id = str(event.user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    try:
        creature_id, pressure_text = _parse_id_and_tail(
            args.extract_plain_text().strip()
        )
    except ValueError:
        await matcher.finish(
            "年年翻到四枚不同颜色的爪印：“照【调整工作节奏 编号 轻手/常规/赶工/榨尽】拨灯，别把名字和档位写反啦。”"
        )
        return
    resolved = resolve_intensity(pressure_text)
    if resolved is None:
        await matcher.finish(
            "『只有轻手、常规、赶工、榨尽四个选项啦。』年年指了指最红的那个刻度，有些担忧地说，『选最后一档的话，大家会很快积攒压力的，你一定要想清楚呀。』"
        )
        return
    try:
        creature = rift_ranch_service.set_intensity(
            user_id, creature_id, resolved, _mood()
        )
    except LookupError:
        await matcher.finish("『名字或者编号写错啦。』年年把小本子往你那边推了推，『要不要再确认一下？』")
        return
    except PermissionError:
        await matcher.finish("年年死死按住红色的拉杆，急得快要哭出来：『大家已经在撞围栏了，不能再加重负担啦！先穿好装备把它们哄回来好不好？』")
        return
    config = INTENSITIES[resolved]
    await _grant_ranch_snapshot(event, user_id)
    warnings = {
        "care": "虽然它干五轮活才吃四份料，产出也慢，但你看，它终于愿意把紧绷的小耳朵放松下来了。",
        "normal": "一班换一份料，只要你按时添饭，牧场就能安安稳稳地一直运转下去。",
        "rush": "灯拨得这么亮，它为了赶工会多吃掉至少三成半的口粮。你听……围栏里的抱怨声已经顺着风飘出来了。",
        "squeeze": "这会逼着它一口气吃掉双倍的料，爪子也会因为太累在墙上挠出火星。要是我心情再差一点，这里随时会炸掉的，你不心疼吗？",
    }
    await matcher.finish(
        f"年年小心翼翼地把 #{creature_id}【{_display_name(creature)}】的拉杆拨到了【{config['name']}】。\n"
        f"她没有立刻松手，而是侧过脸，蓝色的眸子认真地看着你：『{warnings[resolved]} "
        "万一大家真的闹起脾气来，坏掉的可不只是木板。你一定要记得随时回来看看。』"
    )


@feed_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()
):
    user_id = str(event.user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    try:
        creature_id, item_name, quantity = _parse_id_item_quantity(
            args.extract_plain_text().strip()
        )
    except ValueError:
        await matcher.finish(
            "年年把小饭勺塞进你手里：“格式是【喂养造物 编号 道具 数量】哦，如果不知道它爱吃什么，可以翻翻收容图鉴看看。”"
        )
        return
    if quantity <= 0 or quantity > 100:
        await matcher.finish(
            "年年敲了敲空饭盆：“一次只能喂 1 到 100 份。喂 0 份它会哭的，喂太多可是会被饭盆埋起来的哦。”"
        )
        return
    try:
        result = rift_ranch_service.feed(
            user_id, creature_id, item_name, quantity, _mood()
        )
    except LookupError:
        await matcher.finish("年年端着饭盆找了一圈，疑惑地歪着脑袋：“找不到这个小家伙呢，你是不是记错编号啦？”")
        return
    except PermissionError:
        await matcher.finish(
            "饭盆刚靠近就被撞翻了。年年赶紧拉着你往后退：\n"
            "“它现在正在气头上！先穿好信物，我陪你进去让它冷静下来。”"
        )
        return
    except OverflowError:
        await matcher.finish(
            "年年捏了捏小家伙圆滚滚的肚子：“吃不下啦！这些够它连着干好几天的活了，让它慢慢消化吧。”"
        )
        return
    except ValueError as error:
        if "food refused" in str(error):
            snapshot = rift_ranch_service.snapshot(user_id)
            creature = next(
                (c for c in snapshot.get("creatures", []) if c["creature_id"] == creature_id),
                None,
            )
            if creature:
                await matcher.finish(
                    f"#{creature_id}【{_display_name(creature)}】嗅了嗅，把脸扭到了另一边。\n"
                    f"年年咽了咽口水，小声提醒你：『它不爱吃这个啦。它喜欢的是：{_food_text(creature['species'])}……那个，你要是不吃的话，本小姐可以帮你解决掉哦？』"
                )
                return
        await matcher.finish(
            f"年年翻了翻你的背包，歪着头看你：『背包里没有足够的【{item_name}】呀，是不是忘带了？』"
        )
        return
    consume_item(item_name, quantity)
    await _grant_ranch_snapshot(event, user_id)
    creature = result["creature"]
    favorite_text = (
        "它闻到最喜欢的味道，开心地连尾巴尖都在晃。"
        if result["favorite"]
        else "它认真地吃光了，连边缘的碎屑都舔得很干净。"
    )
    await matcher.finish(
        f"你把【{item_name}】×{quantity}放进 #{creature_id}【{_display_name(creature)}】的饭盆。\n"
        f"{favorite_text}\n"
        f"【余粮 +{result['cycle_gain']:.1f} 轮 ｜ 压力 -{result['relief']:.0f}】\n\n"
        f"年年蹲在旁边，目光一直盯着饭盆，然后红着脸急忙移开视线："
        "『咳，喂饱了就好！我、我才没有看馋呢，小鱼干才是世界上最美味的！』"
    )


@collect_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    try:
        result = rift_ranch_service.collect(user_id, _mood())
    except PermissionError as error:
        if "ranch closed" in str(error):
            await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        else:
            await matcher.finish(
                "收获箱后面传来木板断裂声。年年张开手臂堵住你：\n"
                "“不能空手进去！它们正闹成一团。先把高级信物全部穿好，再陪本小姐把箱子夺回来。”"
            )
        return
    rewards = result["rewards"]
    _record_items(result["settlement"].get("consumed", {}), consume=True)
    await _grant_ranch_snapshot(event, user_id)
    if not rewards:
        await matcher.finish(
            "年年跑过去把收获箱倒过来抖了抖，结果只飘出来一点灰尘。\n"
            "她悄悄用脚尖把灰尘踩住，假装无事发生：“产出是慢慢攒出来的嘛，等满 4 个小时再来看看？先检查一下大家的饭盆满不满，有没有好好干活！”"
        )
        return
    _record_items(rewards, consume=False)
    lines = [f"▸ {name}×{quantity}" for name, quantity in rewards.items()]
    await matcher.finish(
        "收获箱『咔哒』一声弹开，满满的物资差点把年年埋起来。\n"
        "她开心地举起一个发光的零件，然后把账本骄傲地拍到你怀里：\n\n"
        + "\n".join(lines)
        + "\n\n『全都搬回家啦！这些可不是大风刮来的，是大家吃饱肚子、磨坏零件，"
        "还有你辛苦跑腿带回来的材料一点点换出来的哦！当然……也少不了本小姐英明的监督！』"
    )


@soothe_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    try:
        result = rift_ranch_service.soothe(user_id, _mood())
    except PermissionError:
        await matcher.finish(
            "熏香刚点着就被一阵怒吼吹灭。年年拉着你躲到门后：“已经暴动就哄不住啦。穿好信物，再跟我进去！”"
        )
        return
    except (ValueError, LookupError):
        await matcher.finish(
            "年年翻了翻干瘪的小钱袋，又晃了晃空空的香盒：『需要一枚【安抚的熏香】和 200 条小鱼干哦。熏香负责让它们乖乖消气，小鱼干负责……负责犒劳一直陪着它们的我！』"
        )
        return
    consume_item("安抚的熏香", 1)
    consume_item("小鱼干", 200)
    if int(result["changed"]) >= 3:
        await _grant_ranch_event(
            event,
            user_id,
            "ranch_soothe_three",
            "低吼慢慢变轻了",
            {"changed": int(result["changed"])},
        )
    await _grant_ranch_snapshot(event, user_id)
    await matcher.finish(
        "淡淡的木质香气在围栏里散开，机器的轰鸣声也变得轻柔起来。\n"
        f"年年托着下巴坐在门槛上，看着 {result['changed']} 个小家伙慢慢放松了紧绷的身体：\n"
        "『真好……每个没闹脾气的家伙都散掉了 15 点压力呢。"
        "吃饱穿暖，不用在裂隙里害怕地流浪，它们其实很容易满足的，对吧？』"
    )


@repair_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    try:
        result = rift_ranch_service.repair(user_id, _mood())
    except PermissionError:
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    except ValueError as error:
        if "nothing" in str(error):
            await matcher.finish(
                "年年拿着小锤子沿着围栏认真敲了一圈，最后得意地叉起腰：『一块木板都没坏哦！你非要花钱的话，不如把小鱼干都交给我保管吧？』"
            )
            return
        snapshot = rift_ranch_service.snapshot(user_id)
        missing = 100 - int(snapshot.get("profile", {}).get("durability", 100))
        items = {
            "破损的零件": max(1, math.ceil(missing / 4)),
            "虚空残渣": max(1, math.ceil(missing / 2)),
        }
        user = get_or_create_user(user_id)
        await matcher.finish(
            "年年拿小锤子轻轻敲了敲裂缝，心疼地看着掉落的木屑。\n"
            f"『想一次修好的话，需要【{_format_cost(items, fish=missing * 80)}】哦。"
            f"现在口袋里{_shortage_text(user, items, missing * 80)}。』"
        )
        return
    _record_items(result["items"], consume=True)
    consume_item("小鱼干", result["fish"])
    if int(result["repaired"]) >= 75:
        await _grant_ranch_event(
            event,
            user_id,
            "ranch_repair_from_25",
            "先补屋顶，再数收成",
            {"repaired": int(result["repaired"])},
        )
    await _grant_ranch_snapshot(event, user_id)
    await matcher.finish(
        f"叮、当、咚——年年坚持要自己敲下最后一锤，结果被反作用力震得连耳朵都抖了抖。\n"
        f"她把磨掉的 {result['repaired']} 道破损从账本上划掉，骄傲地扬起下巴："
        f"『花掉【{_format_cost(result['items'], fish=result['fish'])}】，我们的棚屋又变结实啦！"
        "修好啦！这下谁也别想把我们的家拆掉！』"
    )


@upgrade_ranch_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    snapshot = rift_ranch_service.snapshot(user_id)
    if not snapshot.get("open"):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    next_level = int(snapshot["profile"]["level"]) + 1
    if next_level not in RANCH_LEVELS:
        await matcher.finish(
            "年年爬上最高的围栏往外望了望，又飞快抱紧柱子：“已经扩到最后一圈啦！再往外就是裂隙风口，本小姐才不拿家去赌。”"
        )
        return
    config = RANCH_LEVELS[next_level]
    try:
        result = rift_ranch_service.upgrade_ranch(user_id, _mood())
    except ValueError:
        user = get_or_create_user(user_id)
        await matcher.finish(
            f"年年摊开第 {next_level} 圈围栏的长长账单：\n"
            f"【{_format_cost(config['items'], fish=config['fish'], fragments=config['fragments'])}】\n\n"
            f"她用铅笔圈出缺口：“{_shortage_text(user, config['items'], config['fish'], config['fragments'])}。"
            "别急着拆旧墙，东西齐了我们一次把新家围好。”"
        )
        return
    _record_items(config["items"], consume=True)
    consume_item("小鱼干", config["fish"])
    consume_item("裂隙碎片", config["fragments"])
    await _grant_ranch_snapshot(event, user_id)
    await matcher.finish(
        f"新围栏沿着山坡亮起第 {result['level']} 圈星纹，原本挤在门口的风终于有了宽敞去处。\n"
        f"年年一口气跑完整圈，回来时扶着你的肩膀喘气，还要宣布：\n"
        f"“现在能住 {result['limits']['capacity']} 只、同时安排 {result['limits']['work_slots']} 份活！"
        "本小姐的领地变大了……你在门牌上的位置也、也勉强保留。”"
    )


@upgrade_facility_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()
):
    user_id = str(event.user_id)
    job_text = args.extract_plain_text().strip()
    resolved = resolve_job(job_text)
    if not resolved:
        await matcher.finish(
            "年年展开设施图：“告诉我要强化鱼干、碎片、挖矿、种地还是凝露。像【强化牧场设施 挖矿】这样圈给我看。”"
        )
        return
    snapshot = rift_ranch_service.snapshot(user_id)
    if not snapshot.get("open"):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    current = int(snapshot["profile"]["facilities"].get(resolved, 1))
    next_level = current + 1
    if next_level not in FACILITY_UPGRADE_COSTS[resolved]:
        await matcher.finish(
            f"年年摸了摸【{JOBS[resolved]['name']}】最亮的那枚轴承：“它已经长到这座牧场能承受的尽头啦。”"
        )
        return
    config = FACILITY_UPGRADE_COSTS[resolved][next_level]
    try:
        result = rift_ranch_service.upgrade_facility(
            user_id, resolved, _mood()
        )
    except PermissionError:
        await matcher.finish(
            f"年年拿尺子比了比屋顶：“先把牧场扩到第 {next_level} 圈，才塞得下这组更大的齿轮。”"
        )
        return
    except ValueError:
        user = get_or_create_user(user_id)
        await matcher.finish(
            f"年年把【{JOBS[resolved]['name']}】第 {next_level} 阶的零件排成一列：\n"
            f"【{_format_cost(config['items'], fish=config['fish'], fragments=config['fragments'])}】\n"
            f"“{_shortage_text(user, config['items'], config['fish'], config['fragments'])}。凑齐再开机，不许拿胶带糊弄本小姐。”"
        )
        return
    _record_items(config["items"], consume=True)
    consume_item("小鱼干", config["fish"])
    consume_item("裂隙碎片", config["fragments"])
    await _grant_ranch_snapshot(event, user_id)
    await matcher.finish(
        f"【{JOBS[resolved]['name']}】换上第 {result['level']} 组星纹轴承，转起来的声音明显稳了。\n"
        "年年把耳朵贴近听了半天，满意地眯起眼睛，尾巴轻轻晃着："
        "“咔哒——齿轮咬得真紧。换了新零件，以后干活就能带回更多好东西啦！"
        "不过别光盯着仓库傻笑呀，好机器也得按时喂口粮和工料的，听见没？”"
    )


@memory_corner_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    preview = rift_ranch_service.preview_memory_project(user_id)
    if preview.get("complete"):
        await matcher.finish(
            "旧相框、长廊与暖灯都已经安安稳稳留在这里。\n"
            "年年背对着你擦了半天玻璃，确认你没走，才用尾巴把旁边的软垫推过来：\n"
            "“这块不许乱动。要看就坐下看……本小姐只陪你一会儿。”"
        )
        return
    if not preview["ready"]:
        selected = _format_cost(
            preview["consume_items"],
            fish=preview["fish_required"],
        )
        memory_count = sum(
            int(quantity)
            for name, quantity in preview["consume_items"].items()
            if name in {
                "一张模糊的照片", "褪色的猫咪项圈", "一串数字ID卡",
                "褪色的合影", "年年的“杰作”",
            }
        )
        await matcher.finish(
            f"年年蹲在【{preview['name']}】前，把你带回来的旧东西一件件摊平。\n"
            f"她愿意动用的这一批是：\n【{selected}】\n\n"
            f"其中有 {memory_count} 片重复的旧回声。每一种最后留下的那一件，"
            "她都用爪垫死死压着，谁也不许拿去烧成材料。\n"
            "“还不够就先放着。相片不是砖，不能为了赶工把仅剩的那张也撕掉。”"
        )
        return
    try:
        result = rift_ranch_service.upgrade_memory_corner(
            user_id, _mood()
        )
    except (ValueError, OverflowError):
        await matcher.finish(
            "年年刚把旧物排好，工棚那边便传来料箱挪动的声音。\n"
            "她立刻把最后一件旧东西抱回怀里：“刚才的数不算啦。"
            "等料架安静下来，本小姐再陪你重新挑。”"
        )
        return
    _record_items(result["consume_items"], consume=True)
    consume_item("小鱼干", result["fish"])
    await _grant_ranch_snapshot(event, user_id)
    ending = {
        1: (
            "旧相框终于在暖灯下立稳。年年盯着玻璃里模糊的影子看了很久，"
            "最后把自己的倒影也悄悄挪进你旁边。\n"
            "“只准放在这里。不是舍不得，是本小姐怕你又把重要的东西弄丢。”"
        ),
        2: (
            "一盏盏小灯沿着记忆走廊亮起，照过那些曾被塞在箱底的旧痕。\n"
            "年年走到一半忽然折回来，紧紧攥住你的袖口："
            "“后面的路你走慢一点。以前没人等我……现在你得等。”"
        ),
        3: (
            "暖灯角最后一块木板扣紧，光落下来时，连裂隙风都像被哄轻了。\n"
            "年年蜷进靠垫，只给你留出刚好能坐下的位置："
            "“以后本小姐心里乱的时候，会来这里待一会儿。"
            "你也可以来——但不许说是特意陪我。”"
        ),
    }
    await matcher.finish(ending[result["level"]])


@suppress_riot_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(user))
        return
    bond_power = calculate_bond_power(user)
    try:
        result = rift_ranch_service.suppress_riot(
            user_id,
            _mood(),
            bond_power=bond_power,
            advanced_equipment=_advanced_equipment(user),
        )
    except LookupError:
        await matcher.finish(
            "年年贴着围栏听了半天，只听见一声很长的呼噜。\n"
            "她红着脸把举起的爪子藏到背后：“根本没有暴动！本小姐是在……检查你反应够不够快。”"
        )
        return
    except PermissionError:
        await matcher.finish(
            "年年刚碰到门栓，就被里面的重响震得后退半步。\n"
            "她抓紧你的袖口，把你往后拽了一步：“现在进去会被掀回来的。"
            "先把身上的信物一件件穿稳，再带真正压得住这阵响动的力量回来。”"
        )
        return
    await _grant_ranch_snapshot(event, user_id)
    if result["success"]:
        names = "、".join(result["names"])
        collective = (
            "几股狂躁的怒意拧在一起，仿佛要撕裂围栏"
            if result["collective"]
            else "浓烈的怒意迎面扑来"
        )
        await matcher.finish(
            f"{collective}。\n"
            "年年贴着你的背冲进围栏，蓝眸一直盯着扑来的爪影。\n\n"
            "📊【围栏里的碰撞】\n\n"
            f"暴动的力量：{result['rebel_power']:,}\n\n"
            f"我们的羁绊：{result['bond_power']:,}\n\n"
            f"最后一道红光缩回角落，【{names}】终于安静下来。年年这才松开你的衣角，"
            "低头替你拍掉肩上的灰：“站好，让我看看有没有伤到……敢说没事就先转一圈给我看。”"
        )
    else:
        if result["pocket_loss"]:
            consume_item("小鱼干", result["pocket_loss"])
        await matcher.finish(
            f"{result['rebel_count']} 道怒吼同时撞上围栏，你和年年被气流推回门外。\n\n"
            "📊【刚才的碰撞】\n\n"
            f"暴动的力量：{result['rebel_power']:,}\n\n"
            f"我们的羁绊：{result['bond_power']:,}\n\n"
            + (
                f"⚠️ 钱袋散落：{result['pocket_loss']:,} 条小鱼干\n\n棚屋也被刮出了裂痕。\n"
                if result["pocket_loss"]
                else "口袋里本来就空空的，棚屋却又多了新的裂痕。\n"
            )
            + "年年顾不上揉摔疼的尾巴，先伸手把你拉起来。她检查完你的手臂，才压着发抖的声音开口：\n"
            "“先回去。等信物更稳了，我们再来——这次听我的。”"
        )


@ranch_codex_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    snapshot = rift_ranch_service.snapshot(user_id)
    if not snapshot.get("open"):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    creatures = snapshot["creatures"]
    if not creatures:
        await matcher.finish(
            "年年翻了两下，小本本还没肯打开。她立刻抱回怀里："
            "“现在没什么好看的。等谁真住进来，我再记。”"
        )
        return
    owned_species = {}
    for creature in creatures:
        owned_species.setdefault(creature["species_id"], creature["species"])
    sections = [
        "📖【年年的收容册】\n"
        "年年抱着小册子坐到你身边：“这些都是我们认真照顾过的。翻慢一点，别蹭花墨迹。”"
    ]
    for species in owned_species.values():
        sections.append("\n".join([
            f"【{species['name']}】｜{species['temperament']}",
            species["story"],
            f"会做：{_aptitude_text(species)}",
            f"饭盆：{_food_text(species)}",
        ]))
    sections.append("\n".join([
        f"年年合上写满 {len(owned_species)} 种气味的小册子，得意地晃了晃尾巴：",
        "“看完就还我。边角不许折，饭盆也别忘了添。”",
    ]))
    if len(owned_species) < 2:
        await matcher.finish("\n\n".join(sections))
    await _send_ranch_sections(bot, event, sections)


@rename_creature_matcher.handle()
async def _(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()
):
    try:
        creature_id, nickname = _parse_id_and_tail(
            args.extract_plain_text().strip()
        )
    except ValueError:
        await matcher.finish(
            "年年把名牌递给你：『要按照【给造物起名 编号 名字】来写哦。名字不要超过十个字，一定要起个好听的名字，不然它每次听到都会委屈得想咬人的！』"
        )
        return
    try:
        creature = rift_ranch_service.rename(
            str(event.user_id), creature_id, nickname
        )
    except LookupError:
        await matcher.finish("年年拿着名牌转来转去，找不到对应的小家伙：『编号好像不对呀，去牧场账本上确认一下吧？』")
        return
    except ValueError:
        await matcher.finish("年年把太长的木牌横过来比划了一下：『十个字以内才挂得下哦，要精简一点才可爱！』")
        return
    await _grant_ranch_snapshot(event, str(event.user_id))
    await matcher.finish(
        f"年年一笔一画地写下【{creature['nickname']}】，仔细吹干墨水后，挂到了 #{creature_id} 的门前。\n"
        "她退后两步看了看，又偷偷把歪掉的名牌扶正：“它叫你时记得回头。"
        "要是你没听见……本小姐会替它踩你一脚。”"
    )

@release_creature_matcher.handle()
async def _(
    event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()
):
    raw = args.extract_plain_text().strip().split()
    user_id = str(event.user_id)
    if not rift_ranch_service.is_open(user_id):
        await matcher.finish(_closed_ranch_text(get_or_create_user(user_id)))
        return
    if len(raw) != 2 or not raw[0].isdigit() or raw[1] != "确认":
        await matcher.finish(
            "年年把回程匣紧紧抱在怀里，不让你随便碰到开关：\n"
            "『送走以后，它就不会再回来敲饭盆了，真的想好了吗？"
            "如果决定了，就在匣子上刻【送回裂隙 编号 确认】。少一个字，我都不会让你按下去的。』"
        )
        return
    creature_id = int(raw[0])
    try:
        creature = rift_ranch_service.release(
            user_id, creature_id, _mood()
        )
    except LookupError:
        await matcher.finish("年年对着空荡荡的房间眨了眨眼：『这里没有住客呀，不要拿回程匣对着空气开玩笑啦。』")
        return
    except PermissionError:
        await matcher.finish(
            "狂暴的爪子差点把回程匣拍飞。年年护住开关：『这可不叫送它回家，这叫把麻烦丢给别人！我们得先安抚好它的怒火！』"
        )
        return
    name = _display_name(creature)
    await matcher.finish(
        f"回程匣张开一道温柔的蓝光，#{creature_id}【{name}】在门前停下脚步，回头看了你们一眼，最终走进了风里。\n\n"
        "📊 没有留下材料，也没有谢礼。\n\n"
        "年年把空下来的名牌擦干净，收进抽屉最里面。听见匣门合上，她才很轻地说了一声：“……再见啦。”"
    )


@ranch_help_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent):
    sections = [
        "🐾【年年的牧场指南】\n"
        "年年把折好的指南塞进你手里：“一次看一张。全摊开会压到饭盆。”",
        "🧰【带新住客回来】\n"
        "牧场工坊｜缝制收容匣\n"
        "裂隙收容｜带回新住客\n"
        "裂隙牧场｜查看当前状态\n"
        "收容图鉴｜查看住客喜好",
        "🪵【安排日常】\n"
        "喂养造物 [编号] [道具] [数量]\n"
        "安排造物 [编号] [岗位]\n"
        "调整工作节奏 [编号] [程度]\n"
        "牧场收获｜领取产出",
        "🔧【照看围栏】\n"
        "安抚牧场｜让大家缓一缓\n"
        "镇压暴动｜处理撞门的住客\n"
        "扩建／修理／强化｜整理牧场\n\n"
        "年年的尾巴挡住最红的拉杆：“先看饭盆，再开灯。弄反了我就把你的工牌也摘掉。”",
    ]
    await _send_ranch_sections(bot, event, sections)
