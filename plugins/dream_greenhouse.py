import copy
import datetime
import random
import time
from collections import Counter

from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot_plugin_apscheduler import scheduler

from common.config import bot_state
from common.cooking_service import (
    CookingError,
    CookingRepository,
    CookingService,
    DuplicateCookingSettlement,
    InsufficientCookingIngredients,
)
from common.data_manager import (
    activate_weather_preparation,
    buff_store,
    commit_progression_operation,
    consume_item,
    db,
    get_all_users_data,
    get_or_create_user,
    get_or_set_greenhouse_weather_data,
    get_weather_preparation,
    greenhouse_ranch_co_care,
    log_item_stats,
    produce_item,
)
from common.farm_rules import CROPS
from common.world_weather import daily_weather, weather_family, weather_icon
from common.greenhouse_rules import (
    CREATURES_DATA,
    EVENTS_BY_ID,
    HABITAT_CAPACITY,
    HABITAT_UPGRADES,
    INVITATION_RECIPES,
    SOURCE_RULES,
    apply_shiny_light,
    add_creature,
    advance_source,
    ambiguity_text,
    care_mood_gain,
    clean_expired_invitations,
    daily_greenhouse_settlement,
    discovered_output_items,
    display_id,
    display_name,
    eligible_shiny_light_creatures,
    habitat_capacity,
    habitat_has_room,
    habitat_level,
    maybe_open_daily_event,
    normalize_greenhouse,
    notebook_unlocks,
    pending_shiny_lights,
    personality_line,
    placed_in_habitat,
    resolve_creature,
    store_shiny_light,
    visible_story_segments,
    week_key,
    weekly_commission_choices,
)
from common.sqlite_documents import Query
from plugins.achievements import grant_achievement


WEATHER_EFFECTS = {
    "晴朗": {"mood_change": 0, "description": "阳光穿过玻璃，叶尖和水面都亮得很安静。"},
    "烈日": {"mood_change": -2, "description": "玻璃顶晒得发烫，年年把怕热的小窝挪进了阴影。"},
    "细雨": {"mood_change": 3, "description": "细雨敲着穹顶，溪水和嫩叶偷偷精神了起来。"},
    "暴雨": {"mood_change": 2, "description": "雨点砸得很响，年年把怕响的小家伙都拢到了身边。"},
    "和风": {"mood_change": 1, "description": "新鲜的风从换气窗钻进来，叶片轻轻拍着玻璃。"},
    "狂风": {"mood_change": -4, "description": "藤架被风吹得直响，小家伙们都缩进了暖和的窝里。"},
    "薄雾": {"mood_change": 1, "description": "薄雾贴着玻璃游走，叶片上挂满细小的水珠。"},
    "浓雾": {"mood_change": -1, "description": "湿雾堵在换气窗边，几只小家伙不安地换了窝。"},
    "霜风": {"mood_change": 0, "description": "玻璃边结着薄霜，暖灯还稳稳照着每只小窝。"},
    "寒潮": {"mood_change": -4, "description": "厚霜爬上穹顶，小家伙们紧紧挤在暖灯下面。"},
    "暖热": {"mood_change": 1, "description": "暖风让嫩叶舒展开来，水汽慢慢滚过玻璃。"},
    "酷暑": {"mood_change": -3, "description": "温室里闷得发烫，年年忙着把水碗挪到阴凉处。"},
    "远雷": {"mood_change": -1, "description": "远雷滚过几声，胆小的小家伙把脑袋藏进叶子。"},
    "雷暴": {"mood_change": -5, "description": "雷光照亮整片穹顶，年年抱住了最怕响的那几只。"},
    "涨潮": {"mood_change": 2, "description": "湿润海风绕过玻璃，溪流栖息地泛起细细波纹。"},
    "风暴潮": {"mood_change": -2, "description": "咸湿水汽拍着玻璃，靠门的小窝都被挪高了一层。"},
}


# 初建入口与价格保持原值；扩建价格单独放在 greenhouse_rules 中。
ECOSYSTEMS_DATA = {
    "林地": {
        "cost": {"fish": 2000, "materials": {"水草": 50, "普通的野果": 20}},
        "description": "柔软草地绕着低矮灌木，雨后总有蘑菇探出圆脑袋。",
    },
    "溪流": {
        "cost": {"fish": 2500, "materials": {"冰凉的鹅卵石": 30, "一小撮奇怪的沙子": 50}},
        "description": "活水从月色里流来，光滑的鹅卵石在水底一闪一闪。",
    },
    "星尘花园": {
        "cost": {
            "fish": 10000,
            "materials": {
                "星光凝露": 5,
                "活化岩石": 5,
                "遗落的星辉": 25,
                "月光珍珠": 10,
                "星之凝胶": 20,
                "一缕月光": 1,
                "奇怪的矿石": 10,
            },
        },
        "description": "星辉铺成的小径绕过花丛，安静时能听见很远的梦。",
    },
}


DAILY_FEED_LIMIT = 5
MOOD_DECAY_RATE = 5
STREAM_DONATION_COST = {"新鲜的鱼肉": 12, "鲜美的蟹腿肉": 6, "水草": 8}
SHINY_POKEBALL = "闪光的宝可梦球"
ROMAN_LEVEL = {1: "Ⅰ", 2: "Ⅱ", 3: "Ⅲ"}
HABITAT_RUMORS = {
    "林地": "年年说，最近田埂和家门口都留下了不属于这里的小脚印。",
    "溪流": "溪岸偶尔会多出被摆整齐的贝壳，雾里也像藏着很轻的呼吸。",
    "星尘花园": "花间有时会响起倒走的钟声，也有陌生的梦香从远处飘来。",
}


RESONANCE_ITEMS = {
    "一个空的猫粮袋": 1,
    "被咬过的充电线": 1,
    "一撮被揉秃的猫毛": 2,
    "褪色的藏宝图": 3,
    "一张模糊的照片": 5,
    "一串数字ID卡": 3,
    "瓶中信": 4,
    "一坨不明烧焦物": 1,
    "星光凝露": 8,
    "纯净的记忆碎片": 10,
    "一滴凝固的眼泪": 12,
    "破碎的梦境碎片": 15,
    "装在瓶子里的星光": 18,
    "褪色的合影": 20,
    "残缺的研究日志": 10,
    "空白的乐谱": 15,
    "珊瑚梦境碎片·壹": 30,
    "遗落的星辉": 25,
    "梦境稳定剂": 50,
    "命运的丝线": 50,
    "时间的沙漏": 50,
    "梦境沙漏": 50,
    "月光珍珠": 55,
    "琉璃之心": 60,
    "天使的羽毛": 65,
    "世界树的嫩芽": 70,
    "神圣的金色鱼肉": 75,
    "空白的创世页码": 100,
    "完整的星象图": 120,
}
MEMORY_RESONANCE_ITEMS = {
    "一张模糊的照片", "一串数字ID卡", "瓶中信", "褪色的藏宝图",
    "褪色的合影", "残缺的研究日志", "珊瑚梦境碎片·壹", "梦境稳定剂",
}


cooking_repository = CookingRepository(buff_store)
cooking_service = CookingService(cooking_repository)


def _format_materials(materials: dict[str, int]) -> str:
    return "、".join(f"【{name}】×{quantity}" for name, quantity in materials.items())


def _missing_materials(inventory: list[str], materials: dict[str, int]) -> dict[str, int]:
    counts = Counter(inventory)
    return {
        name: int(quantity) - counts[name]
        for name, quantity in materials.items()
        if counts[name] < int(quantity)
    }


def _mood_icon(mood: int) -> str:
    if mood >= 80:
        return "✨"
    if mood >= 50:
        return "🌿"
    if mood >= 20:
        return "🌧️"
    return "💤"


def _creature_line(creature: dict) -> str:
    variation = " ✦" if creature.get("variation") else ""
    return (
        f"{display_id(creature)} {display_name(creature)}{variation}\n"
        f"{_mood_icon(int(creature.get('mood', 0)))} {int(creature.get('mood', 0))}/100"
    )


async def _resolve_for_player(
    matcher: Matcher,
    gh: dict,
    reference: str,
    *,
    species: str | None = None,
    placed_only: bool = False,
) -> dict:
    creature, matches = resolve_creature(
        gh, reference, species=species, placed_only=placed_only
    )
    if creature:
        return creature
    if matches:
        await matcher.finish(
            "年年被这些同名的小脑袋绕晕了。请用编号告诉她：\n"
            + ambiguity_text(matches)
        )
    await matcher.finish(f"年年翻遍小本本，也没找到【{reference}】。先去温室看看编号吧。")
    raise LookupError(reference)


def _commit_greenhouse(
    user_id: str,
    *,
    raw: dict,
    gh: dict,
    consume: dict[str, int] | None = None,
    grant: dict[str, int] | None = None,
    fish_delta: int = 0,
    updates: dict | None = None,
    expected: dict | None = None,
    reason: str,
) -> dict:
    payload = dict(updates or {})
    payload["dream_greenhouse"] = gh
    expected_payload = dict(expected or {})
    expected_payload["dream_greenhouse"] = raw
    return commit_progression_operation(
        str(user_id),
        consume_items=consume,
        grant_items=grant,
        fish_delta=int(fish_delta),
        updates=payload,
        expected_attributes=expected_payload,
        reason=reason,
    )


async def _finish_changed(matcher: Matcher) -> None:
    await matcher.finish(
        "年年刚合上小本本，里面的字就自己挪了位置。"
        "她赶紧护住你的钱袋：“这次什么也没扣，再看一眼后告诉我吧。”"
    )


def _add_habitat_mood(gh: dict, habitat: str, amount: int) -> int:
    changed = 0
    for creature in placed_in_habitat(gh, habitat):
        old = int(creature.get("mood", 0))
        creature["mood"] = min(100, old + int(amount))
        changed += int(creature["mood"] != old)
    return changed


def _add_bond(gh: dict, habitat: str, amount: int) -> tuple[int, int]:
    bonds = gh.setdefault("habitat_bond", {})
    before = int(bonds.get(habitat, 0))
    after = max(0, before + int(amount))
    bonds[habitat] = after
    return before, after


def _event_panel(gh: dict) -> str:
    pending = gh.get("pending_event")
    if not pending:
        return ""
    helpers = [
        c for c in placed_in_habitat(gh, pending["habitat"])
        if c.get("name") in pending.get("helpers", ()) and int(c.get("mood", 0)) >= 70
    ]
    helper_hint = (
        "、".join(f"{display_id(c)} {display_name(c)}" for c in helpers)
        if helpers else "这里还没有谁听懂那阵动静"
    )
    return (
        f"🌙【{pending['title']}】\n{pending['text']}\n\n"
        "1｜/温室奇遇 随手帮忙\n一位伙伴心情 +3\n\n"
        "2｜/温室奇遇 带些材料\n"
        f"{_format_materials(pending['materials'])}\n全区心情 +5，手记添一笔\n\n"
        "3｜/温室奇遇 请伙伴帮忙 [编号]\n"
        f"{helper_hint}\n选中的伙伴心情 +5，不收材料"
    )


# 指令：开启闪光球
shiny_ball_matcher = on_command("开启闪光球", priority=5, block=True)


@shiny_ball_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    inventory = user.get("inventory", [])
    pending = pending_shiny_lights(gh)
    reference = args.extract_plain_text().strip()

    if pending <= 0 and SHINY_POKEBALL not in inventory:
        await matcher.finish(
            "年年把你的小口袋都翻了一遍，最后摊开空空的爪心："
            "“那颗亮晶晶的球不在这里呀。再找找？”"
        )

    eligible = eligible_shiny_light_creatures(gh)
    creature = None
    if reference:
        if not gh.get("creatures"):
            await matcher.finish(
                "年年把那个编号在小本本上找了两遍，还是轻轻摇头："
                "“现在还没有谁能接住这团光。别急，它们会自己留下脚印的。”"
            )
        creature = await _resolve_for_player(matcher, gh, reference)
        if creature.get("variation"):
            await matcher.finish(
                f"年年护住{display_name(creature)}身上的微光，小声说："
                "“它已经有一颗不肯熄的小星星啦。再塞进去会吵到它的，换一个，好不好？”"
            )
        if creature not in eligible:
            await matcher.finish(
                f"星光绕着{display_name(creature)}转了一圈，又安静地回到年年掌心。"
                "“它还没点头呢。我们不勉强它。”"
            )
    elif len(eligible) == 1:
        creature = eligible[0]
    elif len(eligible) > 1:
        choices = "\n".join(
            f"{display_id(candidate)} {display_name(candidate)}"
            for candidate in eligible
        )
        await matcher.finish(
            "年年用尾巴护住那团晃来晃去的光："
            "“这么多小脑袋都在看呢。你来挑，不许让我偏心。”\n\n"
            f"{choices}\n\n告诉年年：/开启闪光球 [编号]"
        )

    if creature is None:
        if pending > 0:
            await matcher.finish(
                "小玻璃瓶里的星光贴着瓶壁转了一圈，又乖乖伏下来。"
                "年年把它护进怀里：“它还没选好要陪谁。别急，光不会跑掉的。”"
            )
        store_shiny_light(gh)
        try:
            _commit_greenhouse(
                user_id,
                raw=raw,
                gh=gh,
                consume={SHINY_POKEBALL: 1},
                reason="greenhouse_store_shiny_light",
            )
        except ValueError:
            await _finish_changed(matcher)
            return
        consume_item(SHINY_POKEBALL, 1)
        await matcher.finish(
            "球壳轻轻弹开，没有掉出宝物，只有一小团光钻进年年准备的玻璃瓶。\n"
            "她把瓶子抱稳，尾巴悄悄绕了一圈：“它还没决定要陪谁。先放我这里……"
            "我会看好它，才不会拿去换小鱼干。”"
        )

    use_pending = pending > 0
    try:
        variation = apply_shiny_light(
            gh, creature, consume_pending=use_pending
        )
        _commit_greenhouse(
            user_id,
            raw=raw,
            gh=gh,
            consume=None if use_pending else {SHINY_POKEBALL: 1},
            reason="greenhouse_apply_shiny_light",
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    if not use_pending:
        consume_item(SHINY_POKEBALL, 1)

    remaining = pending_shiny_lights(gh)
    remaining_text = (
        f"\n年年又在页角圈住 {remaining} 团还没落下的星光。"
        if remaining > 0 else ""
    )
    await matcher.finish(
        f"球壳在你掌心轻轻一响，星光绕着{display_name(creature)}慢慢落下。\n"
        f"年年屏着呼吸，看见{variation['appearance']}，才悄悄松开攥紧的手。\n\n"
        f"她在小本本上画下一颗星：【{variation['name']}】。\n"
        "“只是多了一点星光而已……才不是我偷偷许愿，让它以后少难过一点。”"
        f"{remaining_text}"
    )


# 指令：进入温室 (已更新别名和收获逻辑)
greenhouse_matcher = on_command("进入温室", aliases={"温室", "我的温室"}, priority=5, block=True)


@greenhouse_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    key_item = "梦境温室的钥匙"
    newly_unlocked = False
    if not gh.get("unlocked"):
        if key_item not in user.get("inventory", []):
            await matcher.finish(
                "那扇长满银藤的门还在沉睡。年年贴上去听了一会儿，"
                "只听见很远的水声：“等它愿意认出我们，就会自己亮起来的。”"
            )
        gh["unlocked"] = True
        newly_unlocked = True

    now = time.time()
    clean_expired_invitations(gh, now=now)
    maybe_open_daily_event(
        gh, now=now, today=datetime.date.today().isoformat(), rng=random
    )
    harvest = Counter(gh.get("harvest_bin", []))
    notices = list(gh.get("notices", []))
    gh["harvest_bin"] = []
    gh["notices"] = []
    try:
        _commit_greenhouse(
            user_id,
            raw=raw,
            gh=gh,
            consume={key_item: 1} if newly_unlocked else None,
            grant=dict(harvest),
            reason="greenhouse_enter_and_collect",
        )
    except ValueError:
        await _finish_changed(matcher)
        return

    if newly_unlocked:
        consume_item(key_item, 1)
        try:
            await grant_achievement(bot, event, user_id, "梦境的引路人")
        except Exception as error:
            print(f"[成就] 触发梦境的引路人失败: {error}")
    for item, quantity in harvest.items():
        produce_item(item, quantity)

    def node(content: str) -> dict:
        return {"type": "node", "data": {"name": "年年", "uin": bot.self_id, "content": content}}

    weather = daily_weather()
    icon = weather_icon(weather)
    nodes = [node(
        f"{icon}【梦境温室｜{weather}】\n"
        f"{WEATHER_EFFECTS.get(weather, WEATHER_EFFECTS['晴朗'])['description']}"
    )]
    prepared_today = get_weather_preparation(user_id)
    if (
        prepared_today
        and str(prepared_today.get("target_date")) == datetime.date.today().isoformat()
        and str(prepared_today.get("system_name")) == "温室"
        and bool(prepared_today.get("activated"))
    ):
        prepared_option = str(prepared_today.get("option_name", ""))
        prepared_habitat = prepared_option.split("｜", 1)[-1]
        expected_defense = {
            "风势": "防风", "降雨": "防潮", "雾气": "防潮",
            "潮汐": "防潮", "寒冷": "保温",
        }.get(weather_family(weather), "")
        if expected_defense and prepared_option.startswith(expected_defense + "｜"):
            nodes.append(node(
                f"🧰【{prepared_habitat}】提前留下的防护已经用上。\n"
                "年年挨个摸过接缝，满意地甩了甩尾巴："
                "“它只护这一角，也只把坏处挡回平日。没有偷偷给收获加倍喵。”"
            ))
        else:
            nodes.append(node(
                f"🧰【{prepared_habitat}】昨晚已经铺过用具，可今天的麻烦没从那一边来。\n"
                "年年把用过的边角收进篮子，耳朵轻轻一抖：“这次押空了。明晚看清线索再选喵。”"
            ))
    if newly_unlocked:
        nodes.append(node(
            "银藤从钥匙孔边一寸寸醒来，门后吹出带着草木和月光的风。\n"
            "年年攥着你的衣角，明明眼睛亮得不得了，还要小声哼：“我只是陪你看看，可没紧张。”"
        ))
    if harvest:
        nodes.append(node(
            "🎁 年年把收获篮推到你面前：\n"
            + "\n".join(f"【{item}】×{quantity}" for item, quantity in harvest.items())
            + "\n\n“都收进背包了。先说好，亮晶晶的那份要分我看一会儿。”"
        ))
    if notices:
        nodes.append(node("📮【压在花盆下的便笺】\n" + "\n\n".join(notices[-5:])))

    if not gh.get("ecosystems"):
        nodes.append(node(
            "温室里还是一片柔软的空白。\n"
            "年年摊开三卷蓝图：“先给未来的小家伙造个家吧。挑一个，不许把小鱼干全压在图纸下面。”\n\n"
            "查看：/建造生态区"
        ))
    else:
        for habitat in gh.get("ecosystems", []):
            level = habitat_level(gh, habitat)
            residents = placed_in_habitat(gh, habitat)
            lines = [
                f"🌿【{habitat}·{ROMAN_LEVEL[level]}】 {len(residents)}/{HABITAT_CAPACITY[level]}",
                f"年年的小本本：{int(gh.get('habitat_bond', {}).get(habitat, 0))}/120",
            ]
            if residents:
                for creature in residents:
                    lines.append(_creature_line(creature))
            else:
                lines.append("软垫还没人碰过。年年拍掉上面一点灰，又把食盆摆正了。")
            discovered_here = {
                name for name in gh.get("discovered_species", [])
                if CREATURES_DATA.get(name, {}).get("ecosystem") == habitat
            }
            all_here = {
                name for name, data in CREATURES_DATA.items()
                if data["ecosystem"] == habitat
            }
            if discovered_here != all_here:
                lines.append("\n🍂 " + HABITAT_RUMORS[habitat])
            nodes.append(node("\n".join(lines)))
        waiting = [c for c in gh.get("creatures", []) if not c.get("ecosystem")]
        if waiting:
            nodes.append(node(
                "🧺【还在软垫上等家的伙伴】\n"
                + "\n".join(_creature_line(c) for c in waiting)
                + "\n\n安置：/安置生物 [编号] [居所]"
            ))

    if gh.get("pending_invitations"):
        invite_lines = []
        for species, invitation in gh["pending_invitations"].items():
            hours = max(0, int((float(invitation.get("expires_at", 0)) - now + 3599) // 3600))
            invite_lines.append(f"【{species}】还会等约 {hours} 小时｜/温室来客")
        nodes.append(node("🐾【门边有新的脚印】\n" + "\n".join(invite_lines)))
    event_text = _event_panel(gh)
    if event_text:
        nodes.append(node(event_text))
    nodes.append(node(
        "照料：/喂养 [编号] [食物]\n"
        "取名：/给伙伴取名 [编号] [名字]\n"
        "手记：/温室手记\n"
        "更多：/温室帮助"
    ))
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=nodes)
    except Exception as error:
        print(f"发送温室合并转发消息失败: {error}，降级为普通消息。")
        for item in nodes:
            await bot.send(event, item["data"]["content"])


# 指令：建造生态区
build_ecosystem_matcher = on_command("建造生态区", priority=5, block=True)


@build_ecosystem_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    if not gh.get("unlocked"):
        await matcher.finish("银藤门还没有醒来。先去 /进入温室 看看吧。")
    habitat = args.extract_plain_text().strip()
    if not habitat:
        nodes = []
        for name, data in ECOSYSTEMS_DATA.items():
            status = "已经建好" if name in gh.get("ecosystems", []) else "还在等你"
            nodes.append(
                f"🏡【{name}｜{status}】\n{data['description']}\n"
                f"年年扒拉着钱袋：小鱼干×{data['cost']['fish']}\n"
                + _format_materials(data["cost"]["materials"])
            )
        await matcher.finish(
            "年年把三卷蓝图铺在地上，尾巴认真压住会卷边的角：\n\n"
            + "\n\n".join(nodes)
            + "\n\n决定后：/建造生态区 [名字]"
        )
    if habitat not in ECOSYSTEMS_DATA:
        await matcher.finish("年年把蓝图来回翻了三遍：“没有这一卷。名字是不是写错啦？”")
    if habitat in gh.get("ecosystems", []):
        await matcher.finish(f"【{habitat}】已经在温室里啦。想让它更宽敞，可以用 /扩建生态区 {habitat}。")
    cost = ECOSYSTEMS_DATA[habitat]["cost"]
    missing = _missing_materials(user.get("inventory", []), cost["materials"])
    if int(user.get("fish_count", 0)) < int(cost["fish"]) or missing:
        pieces = []
        if int(user.get("fish_count", 0)) < int(cost["fish"]):
            pieces.append(f"小鱼干还差 {int(cost['fish']) - int(user.get('fish_count', 0))}")
        pieces.extend(f"【{name}】还差 {quantity}" for name, quantity in missing.items())
        await matcher.finish(
            "年年把材料一件件摆好，又悄悄把空出来的位置挡住：“还差一点点。才、才不是催你。”\n"
            + "\n".join(pieces)
        )
    gh.setdefault("ecosystems", []).append(habitat)
    gh.setdefault("ecosystem_levels", {})[habitat] = 1
    try:
        _commit_greenhouse(
            user_id, raw=raw, gh=gh, consume=cost["materials"],
            fish_delta=-int(cost["fish"]), reason=f"greenhouse_build:{habitat}",
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    consume_item("小鱼干", int(cost["fish"]))
    for name, quantity in cost["materials"].items():
        consume_item(name, quantity)
    await grant_achievement(bot, event, user_id, "创世神的一块砖")
    await matcher.finish(
        f"【{habitat}·Ⅰ】建好了。\n{ECOSYSTEMS_DATA[habitat]['description']}\n\n"
        "年年踩了踩新铺的路，满意地点头：“能住两位小家伙。这里以后会很热闹的……你要常来。”"
    )


upgrade_ecosystem_matcher = on_command("扩建生态区", aliases={"扩建温室"}, priority=5, block=True)


@upgrade_ecosystem_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    habitat = args.extract_plain_text().strip()
    if habitat not in gh.get("ecosystems", []):
        await matcher.finish("年年敲了敲空地：“得先把这个家建起来，才有地方扩呀。”")
    level = habitat_level(gh, habitat)
    if level >= 3:
        await matcher.finish(f"【{habitat}】已经宽敞得能住下六位伙伴。年年暂时想不出该往哪里再加一扇门了。")
    next_level = level + 1
    cost = HABITAT_UPGRADES[habitat][next_level]
    missing = _missing_materials(user.get("inventory", []), cost["materials"])
    if int(user.get("fish_count", 0)) < int(cost["fish"]) or missing:
        lines = [
            f"🌿【{habitat}·{ROMAN_LEVEL[level]} → {ROMAN_LEVEL[next_level]}】",
            f"住客位置：{HABITAT_CAPACITY[level]} → {HABITAT_CAPACITY[next_level]}",
            f"小鱼干：{cost['fish']}",
            _format_materials(cost["materials"]),
        ]
        if missing:
            lines.append("\n年年的爪尖点着空位：" + "、".join(f"{name}还差{quantity}" for name, quantity in missing.items()))
        await matcher.finish("\n".join(lines))
    gh["ecosystem_levels"][habitat] = next_level
    try:
        _commit_greenhouse(
            user_id, raw=raw, gh=gh, consume=cost["materials"],
            fish_delta=-int(cost["fish"]), reason=f"greenhouse_upgrade:{habitat}:{next_level}",
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    consume_item("小鱼干", int(cost["fish"]))
    for name, quantity in cost["materials"].items():
        consume_item(name, quantity)
    await matcher.finish(
        f"藤架向外舒展开，新的水路和小径也慢慢亮了起来。\n"
        f"【{habitat}】来到 {ROMAN_LEVEL[next_level]} 阶，可安住 {HABITAT_CAPACITY[next_level]} 位伙伴。\n\n"
        "年年拍掉爪上的灰，故意不看你：“累是累了点……但它们会喜欢的。”"
    )


# 安置生物
place_creature_matcher = on_command("安置生物", priority=5, block=True)


@place_creature_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    parts = args.extract_plain_text().strip().split()
    if len(parts) != 2:
        await matcher.finish("年年指着编号牌：“这样告诉我：/安置生物 #01 林地”")
    reference, habitat = parts
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    if habitat not in gh.get("ecosystems", []):
        await matcher.finish(f"【{habitat}】还只是一卷蓝图，暂时住不了小家伙。")
    creature = await _resolve_for_player(matcher, gh, reference)
    if creature.get("ecosystem"):
        await matcher.finish(f"{display_name(creature)}已经住在【{creature['ecosystem']}】里了。")
    proper = CREATURES_DATA.get(creature.get("name"), {}).get("ecosystem")
    if proper != habitat:
        await matcher.finish(
            f"年年试着牵了牵{display_name(creature)}，它却一直回头望向另一边。\n"
            "“这里的风和水不合适。别急，我们给它找真正能睡安心的地方。”"
        )
    if not habitat_has_room(gh, habitat):
        level = habitat_level(gh, habitat)
        await matcher.finish(
            f"【{habitat}·{ROMAN_LEVEL[level]}】的 {habitat_capacity(gh, habitat)} 个小窝都住满了。\n"
            f"年年抱起软垫：“先 /扩建生态区 {habitat}，不许让谁挤着睡。”"
        )
    creature["ecosystem"] = habitat
    try:
        _commit_greenhouse(user_id, raw=raw, gh=gh, reason="greenhouse_place")
    except ValueError:
        await _finish_changed(matcher)
        return
    await matcher.finish(
        f"{display_id(creature)} {display_name(creature)}住进了【{habitat}】。\n"
        f"{personality_line(creature)}"
    )


nickname_matcher = on_command("给伙伴取名", aliases={"温室取名"}, priority=5, block=True)


@nickname_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    parts = args.extract_plain_text().strip().split(maxsplit=1)
    if len(parts) != 2:
        await matcher.finish("把编号和名字一起告诉年年：/给伙伴取名 #01 月牙")
    reference, nickname = parts[0], parts[1].strip()
    if (
        not 1 <= len(nickname) <= 12
        or any(ch.isspace() or ord(ch) < 32 for ch in nickname)
        or any(mark in nickname for mark in ("/", "\\", "[CQ:", "【", "】"))
    ):
        await matcher.finish("年年咬着笔杆摇头：“名字要一到十二个字，别夹空格、指令符号或奇怪的小纸条。”")
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    creature = await _resolve_for_player(matcher, gh, reference)
    old_name = display_name(creature)
    creature["nickname"] = nickname
    try:
        _commit_greenhouse(user_id, raw=raw, gh=gh, reason="greenhouse_nickname")
    except ValueError:
        await _finish_changed(matcher)
        return
    await matcher.finish(
        f"年年在 {display_id(creature)} 的木牌上认真写下【{nickname}】。\n"
        f"“好啦，以前叫{old_name}，从现在起也会记得这个只属于它的名字。”"
    )


# 喂养生物
feed_creature_matcher = on_command("喂养生物", aliases={"喂养"}, priority=5, block=True)


@feed_creature_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    parts = args.extract_plain_text().strip().split(maxsplit=1)
    if len(parts) != 2:
        await matcher.finish("年年举起食盆：“/喂养 #01 食物名——编号别忘啦。”")
    reference, food = parts
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    creature = await _resolve_for_player(matcher, gh, reference)
    if creature.get("name") == "噬梦灵蝶":
        await matcher.finish(
            "灵蝶从食物上方安静掠过，没有停下。\n"
            "年年望着它翅上的旧光：“它想听的不是肚子，是故事。试试 /星光共鸣 [编号] [物品]。”"
        )
    today = datetime.date.today().isoformat()
    if gh.get("last_feed_date") != today:
        gh["daily_feed_count"] = 0
    if int(gh.get("daily_feed_count", 0)) >= DAILY_FEED_LIMIT:
        await matcher.finish("五只小碗都洗干净啦。年年把食篮藏到身后：“今天先让肚子歇一歇，明天再宠。”")
    if food not in user.get("inventory", []):
        await matcher.finish(f"年年抖了抖背包，里面没有【{food}】。她连夹层都替你看过了。")
    info = CREATURES_DATA[creature["name"]]
    favorite = food in info["favorite_food"]
    if favorite:
        base_gain = 25
        response = f"{display_name(creature)}一口咬住，眼睛亮得像刚捡到一整轮月亮。"
    elif food in info["liked_food"]:
        base_gain = 10
        response = personality_line(creature)
    elif food in info["hated_food"]:
        base_gain = -20
        response = f"{display_name(creature)}闻了闻，把食物轻轻推远。年年也没强迫它，只把碗收了回来。"
    else:
        base_gain = 2
        response = f"{display_name(creature)}谨慎尝了一点，没有特别喜欢，却还是认真吃完了。"
    mood_gain = care_mood_gain(creature, base_gain, favorite=favorite)
    old_mood = int(creature.get("mood", 100))
    creature["mood"] = max(0, min(100, old_mood + mood_gain))
    creature["care_count"] = int(creature.get("care_count", 0)) + 1
    gh["daily_feed_count"] = int(gh.get("daily_feed_count", 0)) + 1
    gh["last_feed_date"] = today
    surprise = ""
    grant_surprise_achievement = False
    if old_mood == 100 and favorite and random.random() < 0.20:
        reward = info["outputs"]["common"][0]
        gh.setdefault("harvest_bin", []).append(reward)
        surprise = f"\n\n它悄悄往收获篮里藏了【{reward}】。年年看见了，装作没看见。"
        grant_surprise_achievement = True
    try:
        _commit_greenhouse(
            user_id, raw=raw, gh=gh, consume={food: 1}, reason="greenhouse_feed"
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    consume_item(food, 1)
    if grant_surprise_achievement:
        await grant_achievement(bot, event, user_id, "恃宠而骄的小家伙")
    remaining = DAILY_FEED_LIMIT - int(gh["daily_feed_count"])
    trait_note = "\n那道特别的星辉让它比平时更雀跃了一点。" if favorite and creature.get("variation") else ""
    await matcher.finish(
        f"{response}\n\n年年翻开小本本：{old_mood} → {creature['mood']}\n"
        f"今天还能端来 {remaining} 只小碗。{trait_note}{surprise}"
    )


# 5. 每日自动更新任务
@scheduler.scheduled_job("cron", hour=5, minute=0, id="daily_greenhouse_update")
async def daily_greenhouse_update():
    """每日结算已安置伙伴的心情、有限产出与原有繁育机会。"""
    print("[梦境温室] 开始执行每日更新任务...")
    weather = daily_weather()
    today = datetime.date.today().isoformat()
    for row in get_all_users_data():
        user_id = str(row.get("id"))
        user = get_or_create_user(user_id)
        raw = copy.deepcopy(user.get("dream_greenhouse", {}))
        gh = normalize_greenhouse(raw)
        if not gh.get("unlocked") or gh.get("last_daily_update_date") == today:
            continue
        prepared_greenhouse = None
        pending_plan = get_weather_preparation(user_id)
        defense = {
            "风势": "防风",
            "降雨": "防潮",
            "雾气": "防潮",
            "潮汐": "防潮",
            "寒冷": "保温",
        }.get(weather_family(weather), "")
        if (
            pending_plan
            and str(pending_plan.get("target_date")) == today
            and str(pending_plan.get("system_name")) == "温室"
        ):
            prepared_greenhouse = activate_weather_preparation(
                user_id,
                target_date=today,
                system_name="温室",
                consume_use=False,
            )
        protected_habitat = ""
        if (
            prepared_greenhouse
            and defense
            and str(prepared_greenhouse.get("option_name", "")).startswith(defense + "｜")
        ):
            protected_habitat = str(
                prepared_greenhouse.get("option_name", "")
            ).split("｜", 1)[-1]
        settled, summary = daily_greenhouse_settlement(
            gh,
            weather=weather,
            today=today,
            rng=random,
            protected_habitat=protected_habitat,
        )
        if not summary.get("changed"):
            continue
        try:
            _commit_greenhouse(
                user_id, raw=raw, gh=settled, reason=f"greenhouse_daily:{today}"
            )
        except ValueError as error:
            print(f"[梦境温室] 玩家 {user_id} 日结状态刚刚变化，已安全跳过: {error}")
    print("[梦境温室] 每日更新任务完成。")


@scheduler.scheduled_job("cron", hour=4, minute=50, id="update_greenhouse_weather")
async def update_greenhouse_weather():
    print("[梦境温室天气系统] 开始更新每日天气...")
    weather_data = get_or_set_greenhouse_weather_data()
    today = datetime.date.today().isoformat()
    if weather_data.get("last_update_date") == today:
        print("[梦境温室天气系统] 今日天气已经更新过，跳过重复任务。")
        return
    new_weather = daily_weather()
    weather_data["current_weather"] = new_weather
    weather_data["last_update_date"] = today
    db.table("server_stats").update(weather_data, Query().id == "greenhouse_weather")
    print(f"[梦境温室天气系统] 今日天气已更新为: {new_weather}")


hatch_egg_matcher = on_command("孵化寰宇之卵", aliases={"孵化", "hatch"}, priority=4, block=True)


@hatch_egg_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    egg = "寰宇之卵"
    if egg not in user.get("inventory", []):
        await matcher.finish("年年把孵化软垫拍得蓬蓬的，可上面没有【寰宇之卵】。先把它带回来吧。")
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    if not gh.get("unlocked"):
        await matcher.finish("这枚卵需要银藤门后的星光。年年抱紧它：“先让温室认出我们。”")
    creature = add_creature(gh, "噬梦灵蝶", source="cosmic_egg")
    try:
        _commit_greenhouse(
            user_id, raw=raw, gh=gh, consume={egg: 1}, reason="greenhouse_hatch"
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    consume_item(egg, 1)
    produce_item("噬梦灵蝶", 1)
    await grant_achievement(bot, event, user_id, "宇宙的孵化者")
    await matcher.finish(
        "蛋壳上的星河向内坍缩，又在你指尖悄悄展开。\n"
        f"{display_id(creature)}【噬梦灵蝶】停在那里，翅上盛着一片没有声音的宇宙。\n\n"
        "年年看得忘了眨眼，过了很久才靠近一点：“原来扭蛋机做的梦……是这样的。”\n"
        "它还在软垫上等家。建好星尘花园后，用编号安置它吧。"
    )


resonance_matcher = on_command("星光共鸣", aliases={"共鸣"}, priority=4, block=True)


@resonance_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    text = args.extract_plain_text().strip()
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    butterflies = [c for c in gh.get("creatures", []) if c.get("name") == "噬梦灵蝶"]
    if not butterflies:
        await matcher.finish("星尘花园里还没有那片会听故事的蝶翼。")
    parts = text.split(maxsplit=1)
    reference = ""
    item = text
    if parts and parts[0].startswith("#"):
        reference = parts[0]
        item = parts[1] if len(parts) == 2 else ""
    if not item:
        await matcher.finish(
            "年年把声音压得很轻：“挑一件装着回忆、旧愿望或星光的东西。”\n"
            "只有一只时：/星光共鸣 物品名\n"
            "有同伴时：/星光共鸣 #编号 物品名"
        )
    if reference:
        creature = await _resolve_for_player(matcher, gh, reference, species="噬梦灵蝶")
    elif len(butterflies) == 1:
        creature = butterflies[0]
    else:
        await matcher.finish("不止一片蝶翼同时回过头来。请加上编号：\n" + ambiguity_text(butterflies))
    if item not in user.get("inventory", []):
        await matcher.finish(f"背包里没有【{item}】。年年把每个小口袋都替你摸过了。")
    if item not in RESONANCE_ITEMS:
        await matcher.finish(
            f"{display_name(creature)}从【{item}】旁轻轻掠过，翅上的星云没有停留。"
            "年年把它收好：“这件不合它的梦，别浪费。”"
        )
    old_mood = int(creature.get("mood", 100))
    creature["mood"] = min(100, old_mood + int(RESONANCE_ITEMS[item]))
    creature["care_count"] = int(creature.get("care_count", 0)) + 1
    surprise = ""
    if item in MEMORY_RESONANCE_ITEMS and random.random() < 0.05:
        reward = "纯净的记忆碎片"
        gh.setdefault("harvest_bin", []).append(reward)
        surprise = f"\n一枚【{reward}】从翼尖落进收获篮，声音轻得像一句终于说出口的谢谢。"
    try:
        _commit_greenhouse(
            user_id, raw=raw, gh=gh, consume={item: 1}, reason="greenhouse_resonance"
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    consume_item(item, 1)
    await matcher.finish(
        f"【{item}】化成细小的光，被{display_name(creature)}拢进翅间。\n"
        f"年年在小本本上写下：{old_mood} → {creature['mood']}。"
        f"{surprise}"
    )


visitor_matcher = on_command("温室来客", aliases={"邀请温室伙伴"}, priority=5, block=True)


@visitor_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    requested = args.extract_plain_text().strip()
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    changed = clean_expired_invitations(gh, now=time.time())
    pending = gh.get("pending_invitations", {})
    if not requested:
        if changed:
            try:
                _commit_greenhouse(user_id, raw=raw, gh=gh, reason="greenhouse_invite_expiry")
            except ValueError:
                await _finish_changed(matcher)
                return
        if not pending:
            await matcher.finish(
                "门边的泥还是干的，一枚新脚印也没有。\n\n"
                "年年蹲下戳了戳土，耳朵很快又竖起来：“今天没有客人嘛。走啦，胡萝卜还没浇，溪边那条笨鱼也不知道上钩没有。”\n\n"
                "她走出两步，又回头瞪你：“我才没在等谁。快点跟上！”"
            )
        lines = []
        now = time.time()
        for species, invitation in pending.items():
            hours = max(0, int((float(invitation["expires_at"]) - now + 3599) // 3600))
            lines.append(
                f"🐾【{species}】｜还会等约 {hours} 小时\n"
                f"想带给它：{_format_materials(INVITATION_RECIPES[species])}\n"
                f"邀请：/邀请温室伙伴 {species}"
            )
        await matcher.finish("\n\n".join(lines))
    if requested not in pending:
        if changed:
            try:
                _commit_greenhouse(
                    user_id, raw=raw, gh=gh, reason="greenhouse_invite_expiry"
                )
            except ValueError:
                await _finish_changed(matcher)
                return
        await matcher.finish("年年看了看空荡荡的门边：“它现在不在这里。等真的遇见时，我们再准备礼物。”")
    invitation = pending[requested]
    habitat = invitation["habitat"]
    if not habitat_has_room(gh, habitat):
        await matcher.finish(
            f"【{habitat}】的小窝已经住满。年年把礼物原样推回你怀里：“一件都没收。先扩建，不能把新朋友骗来挤着睡。”"
        )
    cost = INVITATION_RECIPES[requested]
    missing = _missing_materials(user.get("inventory", []), cost)
    if missing:
        await matcher.finish(
            f"【{requested}】还在门外闻着风。\n"
            + "\n".join(f"【{name}】还差 {quantity}" for name, quantity in missing.items())
            + "\n\n年年把现有的东西重新包好：“没凑齐就不乱花，它会再等一会儿。”"
        )
    creature = add_creature(gh, requested, source=invitation["source"], ecosystem=habitat)
    gh.setdefault("external_invites", {})[requested] = int(gh["external_invites"].get(requested, 0)) + 1
    gh["pending_invitations"].pop(requested, None)
    try:
        _commit_greenhouse(
            user_id, raw=raw, gh=gh, consume=cost, reason=f"greenhouse_invite:{requested}"
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    for name, quantity in cost.items():
        consume_item(name, quantity)
    await matcher.finish(
        f"礼物刚摆好，【{requested}】便从门边慢慢走了进来。\n"
        f"年年给它系上 {display_id(creature)} 的小木牌，又很快松开一点：“这样不会勒。欢迎回家。”\n\n"
        f"它已经住进【{habitat}】。{personality_line(creature)}"
    )


event_matcher = on_command("温室奇遇", priority=5, block=True)


@event_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    text = args.extract_plain_text().strip()
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    pending = gh.get("pending_event")
    if not pending:
        await matcher.finish("今天的叶子、水声和星花都很安静。年年伸了个懒腰：“平安也是好事。”")
    event_data = EVENTS_BY_ID.get(str(pending.get("id")))
    if not event_data:
        gh["pending_event"] = None
        try:
            _commit_greenhouse(user_id, raw=raw, gh=gh, reason="greenhouse_event_repair")
        except ValueError:
            pass
        await matcher.finish("那阵异样已经散进风里了，没有拿走任何东西。")
    habitat = event_data["habitat"]
    consume: dict[str, int] | None = None
    result_line = ""
    if text == "随手帮忙":
        residents = sorted(placed_in_habitat(gh, habitat), key=lambda c: int(c["id"]))
        if not residents:
            await matcher.finish("这里还没有伙伴能接住这件小事。")
        creature = residents[0]
        creature["mood"] = min(100, int(creature.get("mood", 0)) + 3)
        creature["care_count"] = int(creature.get("care_count", 0)) + 1
        result_line = f"你和年年一点点收拾妥当。{display_name(creature)}一直跟在旁边，心情 +3。"
    elif text == "带些材料":
        consume = dict(event_data["materials"])
        missing = _missing_materials(user.get("inventory", []), consume)
        if missing:
            await matcher.finish(
                "年年把篮子重新盖好：“还没带齐，不急着往里倒。”\n"
                + "、".join(f"{name}还差{quantity}" for name, quantity in missing.items())
            )
        _add_habitat_mood(gh, habitat, 5)
        _add_bond(gh, habitat, 1)
        result_line = f"材料在【{habitat}】里安静发挥了作用。住客心情 +5，手记添了一笔。"
    elif text.startswith("请伙伴帮忙"):
        reference = text[len("请伙伴帮忙"):].strip()
        if not reference:
            await matcher.finish("要请谁来呢？在后面加上温室编号，例如：/温室奇遇 请伙伴帮忙 #01")
        creature = await _resolve_for_player(matcher, gh, reference, placed_only=True)
        if creature.get("ecosystem") != habitat or creature.get("name") not in event_data["helpers"]:
            await matcher.finish(f"{display_name(creature)}听了一会儿，还是没认出这阵动静。换一位熟悉它的伙伴吧。")
        if int(creature.get("mood", 0)) < 70:
            await matcher.finish(f"{display_name(creature)}今天有些没精神。年年摸摸它的头：“先照顾好自己，这次我们来。”")
        creature["mood"] = min(100, int(creature.get("mood", 0)) + 5)
        creature["care_count"] = int(creature.get("care_count", 0)) + 1
        result_line = personality_line(creature) + "\n它心情 +5，年年把这段反应记进了只属于它的那一页。"
    else:
        await matcher.finish(_event_panel(gh))
    gh["pending_event"] = None
    try:
        _commit_greenhouse(
            user_id, raw=raw, gh=gh, consume=consume, reason=f"greenhouse_event:{event_data['id']}"
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    for name, quantity in (consume or {}).items():
        consume_item(name, quantity)
    await matcher.finish(
        f"🌙【{event_data['title']}】\n{result_line}\n\n"
        "动静终于停了。年年绕着居所检查一圈，又数了数篮子：“没有捡到东西，不过大家都好好的。这样就够啦。”"
    )


commission_matcher = on_command("温室托付", priority=5, block=True)


@commission_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    if not gh.get("ecosystems"):
        await matcher.finish("还没有建好的居所，年年的小本本也不知道该把托付送去哪里。")
    weekly = weekly_commission_choices(
        user_id, gh, initial_costs={name: data["cost"] for name, data in ECOSYSTEMS_DATA.items()}
    )
    if gh.get("weekly_commission") != weekly:
        gh["weekly_commission"] = weekly
        try:
            _commit_greenhouse(user_id, raw=raw, gh=gh, reason="greenhouse_commission_refresh")
        except ValueError:
            await _finish_changed(matcher)
            return
    status = "这周已经盖过爪印" if weekly.get("completed") else "这周可以选一份"
    lines = [
        f"📖【{weekly['week']}｜{weekly['choices'][0]['habitat']}】",
        f"年年翻开夹着三张纸条的那一页：“{status}。挑一份，别把篮子翻乱啦。”",
    ]
    for choice in weekly["choices"]:
        lines.append(
            f"📦 第 {choice['id']} 份\n"
            f"{_format_materials(choice['requirements'])}\n"
            "📊 小本本会添上 20 点"
        )
    lines.extend([
        "年年给三只篮子都系上红绳：“选中的那份会全部用掉，不会再塞回背包。想好再盖爪印。”",
        "完成：/完成温室托付 [1-3]",
    ])
    await matcher.finish("\n\n".join(lines))


complete_commission_matcher = on_command("完成温室托付", priority=5, block=True)


@complete_commission_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    try:
        choice_id = int(args.extract_plain_text().strip())
    except ValueError:
        choice_id = 0
    if choice_id not in (1, 2, 3):
        await matcher.finish("年年按住三张便笺：“选 1、2 或 3。一次只接一份，别把自己累坏。”")
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    weekly = weekly_commission_choices(
        user_id, gh, initial_costs={name: data["cost"] for name, data in ECOSYSTEMS_DATA.items()}
    )
    if weekly.get("completed"):
        await matcher.finish("这周的爪印已经盖好啦。年年把印泥抱走：“说好一份就是一份。”")
    choice = weekly["choices"][choice_id - 1]
    missing = _missing_materials(user.get("inventory", []), choice["requirements"])
    if missing:
        await matcher.finish(
            "托付还装不满：" + "、".join(f"【{name}】还差{quantity}" for name, quantity in missing.items())
        )
    habitat = choice["habitat"]
    before = int(gh.get("habitat_bond", {}).get(habitat, 0))
    after = min(before + int(choice["points"]), before + 20)
    gh.setdefault("habitat_bond", {})[habitat] = after
    weekly["completed"] = True
    weekly["chosen"] = choice_id
    gh["weekly_commission"] = weekly
    try:
        _commit_greenhouse(
            user_id, raw=raw, gh=gh, consume=choice["requirements"],
            reason=f"greenhouse_commission:{weekly['week']}",
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    for name, quantity in choice["requirements"].items():
        consume_item(name, quantity)
    before_unlocks = set(notebook_unlocks(before))
    new_unlocks = [entry for entry in notebook_unlocks(after) if entry not in before_unlocks]
    unlock_text = ""
    if new_unlocks:
        unlock_text = "\n\n墨迹间浮出新的一页：" + "、".join(new_unlocks)
    await matcher.finish(
        f"年年把三份材料一件件安放进【{habitat}】，最后郑重盖下一枚猫爪印。\n"
        f"📊 小本本：{before} → {after}/120{unlock_text}\n\n"
        "🐟 小鱼干：没有增加\n\n"
        "她刚把本子合上，住客们便挤到篮子旁闻了又闻。年年抬起尾巴挡住你：“先让它们挑，本小姐最后一个……大概。”"
    )


journal_matcher = on_command("温室手记", aliases={"温室图鉴"}, priority=5, block=True)


@journal_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    requested = args.extract_plain_text().strip()
    user = get_or_create_user(str(event.user_id))
    gh = normalize_greenhouse(user.get("dream_greenhouse", {}))
    if not requested:
        lines = ["📖 年年只摊开已经写过字的页面。"]
        for habitat in gh.get("ecosystems", []):
            points = int(gh.get("habitat_bond", {}).get(habitat, 0))
            lines.append(f"【{habitat}】{points}/120｜住客 {len(placed_in_habitat(gh, habitat))}/{habitat_capacity(gh, habitat)}")
        owned = gh.get("creatures", [])
        if owned:
            lines.append("\n已经认识的伙伴：\n" + "\n".join(
                f"{display_id(c)} {display_name(c)}" for c in owned
            ))
        for habitat in gh.get("ecosystems", []):
            lines.append("\n" + HABITAT_RUMORS[habitat])
        lines.append("\n翻某一页：/温室手记 [居所或编号]")
        await matcher.finish("\n".join(lines))
    if requested in gh.get("ecosystems", []):
        points = int(gh.get("habitat_bond", {}).get(requested, 0))
        unlocks = notebook_unlocks(points)
        text = f"📖【{requested}】\n年年的小本本：{points}/120"
        if unlocks:
            text += "\n\n已经显字：\n" + "\n".join(f"· {entry}" for entry in unlocks)
        else:
            text += (
                "\n\n书页后面紧紧粘在一起，什么也看不清。\n\n"
                "年年凑过来，一爪拍掉你乱抠纸角的手："
                "“别抠啦，会撕坏的！先去陪它吃饭、晒太阳。等它愿意讲，本小姐自然会记下来。”"
            )
        await matcher.finish(text)
    creature = await _resolve_for_player(matcher, gh, requested)
    lines = [
        f"📖【{display_id(creature)} {display_name(creature)}】",
        f"性情：{creature.get('personality', '还在观察你')}",
        f"年年记下的照料：{int(creature.get('care_count', 0))} 次",
    ]
    if creature.get("variation"):
        lines.append(
            f"特别的星辉：{creature['variation']['name']}\n{creature['variation']['appearance']}\n"
            "它每天少掉一点心情，吃到最喜欢的东西时也会更开心一点。"
        )
    stories = visible_story_segments(creature)
    if stories:
        lines.append("\n" + "\n\n".join(stories))
    if len(stories) < 3:
        lines.append(
            "\n书页后面紧紧粘在一起，什么也看不清。\n"
            "年年凑过来，一爪拍掉你乱抠纸角的手："
            "“别抠啦，会撕坏的！先去陪它吃饭、晒太阳。等它愿意讲，本小姐自然会记下来。”"
        )
    await matcher.finish("\n".join(lines))


tasting_matcher = on_command("温室试吃", aliases={"给温室伙伴尝菜"}, priority=5, block=True)


@tasting_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    parts = args.extract_plain_text().strip().split(maxsplit=1)
    if len(parts) != 2:
        await matcher.finish("把编号和餐盒名字告诉年年：/温室试吃 #01 料理名")
    reference, recipe_name = parts
    if recipe_name.startswith("料理·"):
        recipe_name = recipe_name[3:]
    user_id = str(event.user_id)
    event_key = f"greenhouse_tasting:{user_id}:{datetime.date.today().isoformat()}"
    try:
        result = cooking_service.serve_saved_dish_to_greenhouse(
            user_id=user_id,
            event_key=event_key,
            creature_reference=reference,
            recipe_name=recipe_name,
            today=datetime.date.today().isoformat(),
            daily_feed_limit=DAILY_FEED_LIMIT,
        )
    except DuplicateCookingSettlement:
        await matcher.finish("今天已经有一只餐盒在温室打开过啦。年年舔掉爪尖的酱汁：“一天一份，香味才记得住。”")
    except InsufficientCookingIngredients:
        await matcher.finish(f"餐柜里没有【料理·{recipe_name}】。年年把空格子也检查过了。")
    except LookupError:
        await matcher.finish("年年没找到这个编号，或者同名伙伴太多。先用 /进入温室 看清小木牌吧。")
    except ValueError as error:
        if "feed limit" in str(error):
            await matcher.finish("今天五只小碗都用过啦。餐盒先留好，明天再一起尝。")
        await matcher.finish("这份餐盒刚刚被动过，年年没有重复打开它。请重新看一眼餐柜。")
    except CookingError:
        await matcher.finish("餐盒的封口没有好好回应。年年把它原样放回去：“没扣掉，我们再检查一次。”")
    consume_item(f"料理·{recipe_name}", 1)
    await matcher.finish(
        f"年年只盛了一小碟，把【料理·{recipe_name}】递给{result['display_name']}。\n"
        f"📊 心情：{result['old_mood']} → {result['new_mood']}\n\n"
        f"🥣 今天还可以照料 {result['remaining_feeds']} 次。\n\n"
        "它舔干净小碟，鼻尖还追着年年的勺子转。年年立刻把空餐盒藏到身后：“没有第二份啦，看我也没用！”"
    )


compost_matcher = on_command("林地堆肥", priority=5, block=True)


@compost_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    crop_item = args.extract_plain_text().strip()
    base_crop = crop_item
    for prefix in ("金星", "银星"):
        if base_crop.startswith(prefix):
            base_crop = base_crop[len(prefix):]
            break
    if base_crop not in CROPS:
        await matcher.finish("年年拨了拨篮子：“要放真正从农场收下来的作物。名字和星级也要写完整。”")
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    if "林地" not in gh.get("ecosystems", []):
        await matcher.finish("温室里还没有林地，堆好的肥土暂时无处安放。")
    current_week = week_key()
    if gh.setdefault("weekly_links", {}).get("forest_compost") == current_week:
        await matcher.finish("这周的林地已经盖过一层暖土。年年把铲子收好：“太厚也会闷到根，等下周。”")
    cost = {crop_item: 10, "生长化肥": 1}
    missing = _missing_materials(user.get("inventory", []), cost)
    if missing:
        await matcher.finish("堆肥篮还缺：" + "、".join(f"{name}×{quantity}" for name, quantity in missing.items()))
    _add_habitat_mood(gh, "林地", 5)
    _add_bond(gh, "林地", 1)
    gh["weekly_links"]["forest_compost"] = current_week
    try:
        _commit_greenhouse(user_id, raw=raw, gh=gh, consume=cost, reason=f"greenhouse_compost:{current_week}")
    except ValueError:
        await _finish_changed(matcher)
        return
    for name, quantity in cost.items():
        consume_item(name, quantity)
    await matcher.finish(
        f"【{crop_item}】×10 和【生长化肥】×1 在土里慢慢发热。\n"
        "林地住客心情 +5，手记添一笔。年年闻了闻铲子，立刻嫌弃地推远：“这个不许靠近小鱼干。”"
    )


stream_donation_matcher = on_command("溪流投喂", aliases={"溪流捐赠"}, priority=5, block=True)


@stream_donation_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    if "溪流" not in gh.get("ecosystems", []):
        await matcher.finish("温室里还没有溪流，装好的食篮先别往空地上倒。")
    current_week = week_key()
    if gh.setdefault("weekly_links", {}).get("stream_donation") == current_week:
        await matcher.finish("溪流这周已经吃得很满足啦。年年按住第二只篮子：“留到下周，别把它们喂成小圆球。”")
    missing = _missing_materials(user.get("inventory", []), STREAM_DONATION_COST)
    if missing:
        await matcher.finish("食篮还缺：" + "、".join(f"{name}×{quantity}" for name, quantity in missing.items()))
    _add_habitat_mood(gh, "溪流", 5)
    _add_bond(gh, "溪流", 1)
    gh["weekly_links"]["stream_donation"] = current_week
    source_result = advance_source(
        gh, "stream_donation", event_key=f"stream:{current_week}", rng=random
    )
    try:
        _commit_greenhouse(
            user_id, raw=raw, gh=gh, consume=STREAM_DONATION_COST,
            reason=f"greenhouse_stream_donation:{current_week}",
        )
    except ValueError:
        await _finish_changed(matcher)
        return
    for name, quantity in STREAM_DONATION_COST.items():
        consume_item(name, quantity)
    encounter = "\n\n" + source_result["notice"] if source_result.get("status") == "encounter" else ""
    await matcher.finish(
        "年年把鱼肉和水草分成许多小份，顺着溪流一处处放好。\n"
        "溪流住客心情 +5，手记添一笔。没有材料从水里返还。"
        + encounter
    )


co_care_matcher = on_command("温室牧场共照", priority=5, block=True)


@co_care_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    parts = args.extract_plain_text().strip().split(maxsplit=1)
    if len(parts) != 2 or not parts[0].lstrip("#").isdigit():
        await matcher.finish("这样告诉年年：/温室牧场共照 [牧场编号] [一种已发现的温室产物]")
    ranch_id = int(parts[0].lstrip("#"))
    item_name = parts[1]
    user_id = str(event.user_id)
    try:
        result = greenhouse_ranch_co_care(
            user_id,
            ranch_creature_id=ranch_id,
            greenhouse_output=item_name,
            mood=str(bot_state.get("current_mood", "平静")),
        )
    except LookupError:
        await matcher.finish("牧场里没有这个编号，或者温室还没认识会留下这种产物的伙伴。")
    except PermissionError:
        await matcher.finish("那位牧场伙伴还在生气。年年没有硬拉它过来：“先让它安心，今天不勉强。”")
    except ValueError as error:
        if "weekly" in str(error):
            await matcher.finish("这周已经一起照料过啦。年年把两边的刷子都洗好：“下周再约，不许累着它们。”")
        await matcher.finish("材料没有凑齐：需要【温顺的裂隙凝露】×1，以及这份温室产物×3。")
    consume_item("温顺的裂隙凝露", 1)
    consume_item(item_name, 3)
    await matcher.finish(
        f"【温顺的裂隙凝露】×1 和【{item_name}】×3 化成柔和的气息。\n"
        f"牧场 #{ranch_id} 的怨气 -5、忠诚 +1；星尘花园住客心情 +5。\n\n"
        "年年在两本手记之间夹了一片星花：“它们不住在同一个地方，也可以慢慢认识。”"
    )


display_matcher = on_command("摆放温室陈设", aliases={"收起温室陈设"}, priority=5, block=True)


@display_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    habitat = args.extract_plain_text().strip()
    command = event.get_plaintext().strip()
    removing = "收起温室陈设" in command
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    if habitat not in gh.get("ecosystems", []):
        await matcher.finish("这处居所还没建好，家里自然也没有它留下的小景。")
    displays = gh.setdefault("home_displays", [])
    if removing:
        if habitat not in displays:
            await matcher.finish("家里没有摆这处小景。年年绕了一圈，确认没记错。")
        displays.remove(habitat)
        action = "收进了防尘布"
    else:
        if int(gh.get("habitat_bond", {}).get(habitat, 0)) < 20:
            await matcher.finish("这页手记还没显出能带回家的小景。年年说，再多陪这里生活一阵就好。")
        if habitat in displays:
            await matcher.finish("这处小景已经摆在家里啦。")
        if len(displays) >= 3:
            await matcher.finish("家里只留了三处不会绊到尾巴的位置。先 /收起温室陈设 [居所] 再换吧。")
        displays.append(habitat)
        action = "摆在了家里最合适的角落"
    try:
        _commit_greenhouse(user_id, raw=raw, gh=gh, reason="greenhouse_home_display")
    except ValueError:
        await _finish_changed(matcher)
        return
    await matcher.finish(
        f"年年把【{habitat}】的小景{action}。\n"
        f"📊 家中陈设：{len(displays)}/3\n\n"
        "她摸了摸钱袋，又抬头看了看摆好的小景：“只是摆着好看，不会多出小鱼干，也不会替你招来好运。可客人愿意多看一会儿，也很好嘛。”"
    )


rift_companion_matcher = on_command("裂隙同行", aliases={"温室伙伴同行"}, priority=5, block=True)


@rift_companion_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    reference = args.extract_plain_text().strip()
    if not reference:
        await matcher.finish("想牵谁一起去裂隙边看看？请写温室编号：/裂隙同行 #01")
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    raw = copy.deepcopy(user.get("dream_greenhouse", {}))
    gh = normalize_greenhouse(raw)
    creature = await _resolve_for_player(matcher, gh, reference, placed_only=True)
    gh["rift_companion"] = {"creature_id": int(creature["id"]), "selected_at": time.time()}
    try:
        _commit_greenhouse(user_id, raw=raw, gh=gh, reason="greenhouse_select_rift_companion")
    except ValueError:
        await _finish_changed(matcher)
        return
    await matcher.finish(
        f"年年替{display_name(creature)}系好小披巾，它会陪你走下一次真正踏入的裂隙。\n\n"
        "📊 每场只帮一次：预警、挡伤、恢复或抖掉控制\n\n"
        "🥾 不会多花体力｜这周只同行一次\n\n"
        "年年扯了扯披巾确认不会松开：“只许补我们的空当，不许自己冲上去。回来时一个都不许少，听见没有！”"
    )


greenhouse_help_matcher = on_command("温室帮助", priority=5, block=True)


@greenhouse_help_matcher.handle()
async def _(matcher: Matcher):
    await matcher.finish(
        "🌿【温室里常用的事】\n"
        "/进入温室\n/建造生态区 [名字]\n/扩建生态区 [名字]\n"
        "/安置生物 [编号] [居所]\n/喂养 [编号] [食物]\n/给伙伴取名 [编号] [名字]\n"
        "/温室手记 [编号或居所]\n/温室托付\n/温室来客\n\n"
        "🍲【和别处一起生活】\n"
        "/温室试吃 [编号] [料理]\n/林地堆肥 [农产]\n/溪流投喂\n"
        "/温室牧场共照 [牧场编号] [温室产物]\n/摆放温室陈设 [居所]\n/裂隙同行 [编号]\n\n"
        "年年把纸折成能塞进口袋的大小：“先记眼前要做的，剩下的路会自己亮起来。”"
    )
