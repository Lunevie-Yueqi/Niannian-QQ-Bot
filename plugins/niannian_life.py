"""由心情驱动并持久化的年年自主生活。"""
import datetime
import random
import re

from nonebot import get_bot, get_driver, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot_plugin_apscheduler import scheduler

from common.bot_helpers import change_mood_temporarily, get_ai_reply, lock_mood_temporarily
from common.config import (
    GROUPS_FOR_BROADCAST,
    advance_niannian_pets,
    bot_state,
    get_niannian_life_catalog,
    get_niannian_life_summary,
    interact_niannian_pet,
    send_niannian_pet_expedition,
    treat_niannian_pet,
    train_niannian_pet,
    purchase_niannian_life_item,
    record_niannian_save_decision,
    register_niannian_life_item,
)
from common.data_manager import (
    consume_item,
    discover_home_furniture_recipe,
    get_or_create_user,
    log_item_stats,
    produce_item,
)
from common.home_progression import home_set_bonuses
from common.niannian_life import (
    DISCOVERY_RULES,
    eligible_life_choices,
    fallback_life_decision,
    life_decision_prompt,
    parse_open_life_decision,
)
from plugins.achievements import grant_backfillable_achievements


PET_ACHIEVEMENT_NAMES = {
    "小碗旁边多了一只手",
    "做错也不会被丢下",
    "窗边等到熟悉的爪声",
    "它终于记得回家",
    "地图四角都有爪印",
    "守到水碗重新见底",
    "药怎么又吐出来了",
}


async def _grant_pet_achievements(
    event: GroupMessageEvent
) -> None:
    await grant_backfillable_achievements(
        get_bot(), event, str(event.user_id), PET_ACHIEVEMENT_NAMES
    )


PERIOD_NAMES = {"morning": "早晨", "noon": "中午", "bedtime": "睡前"}

PET_TRICKS = {
    "碰爪": 0,
    "守住小碗": 60,
    "寻找年年": 180,
    "记得回家": 450,
}

PET_EXPEDITION_ROUTES = {
    "林间拾香": {
        "training": 0,
        "costs": {"普通的野果": 5, "新鲜的蘑菇": 3},
        "rewards": {"野蜂蜜": 1},
        "bond": 12,
        "story": "小家伙循着蘑菇与落叶的气味找回了蜂群搬家时遗下的一小罐蜜。",
    },
    "潮线巡游": {
        "training": 60,
        "costs": {"带鱼": 2, "普通鱼饵": 3},
        "rewards": {"高级鱼饵": 1},
        "bond": 15,
        "story": "它没有追着浪花跑丢，而是记住了年年教过的潮汐方向，带回一枚被海水反复磨亮的好鱼饵。",
    },
    "废墟寻零": {
        "training": 180,
        "costs": {"破损的零件": 12, "机械齿轮": 1},
        "rewards": {"暗影晶体": 3},
        "bond": 18,
        "story": "它在停摆机械的阴影里找到三颗仍有温度的晶体，还把同行的那枚旧齿轮认真埋回了废墟。",
    },
    "暮色归巢": {
        "training": 450,
        "costs": {"宠物草药包": 3, "野蜂蜜": 1},
        "rewards": {"织梦者之露": 1},
        "bond": 22,
        "story": "暮色里有一团迷路的梦。它循着药草与蜜香，把那团梦一路领回窗下，只留下叶尖一滴亮晶晶的露水。",
    },
}


def _unlocked_pet_tricks(training_xp: int) -> list[str]:
    return [
        trick for trick, requirement in PET_TRICKS.items()
        if int(training_xp) >= requirement
    ]


def _pet_condition(pet: dict, *, health: bool = False) -> str:
    value = int(pet["health"] if health else pet["happiness"])
    species = str(pet.get("species", ""))
    if health and pet.get("condition") == "sick":
        if value < 20:
            return "呼吸很轻，年年一步也不敢离开"
        return "病恹恹的，额头需要敷一只温热药包"
    if "龟" in species:
        if value >= 85:
            return "壳面温润，四只小爪落得很稳" if health else "正把脖子探得长长的等年年挠"
        if value >= 60:
            return "慢吞吞地晒着背甲" if health else "愿意从壳里探头看大家"
        if value >= 35:
            return "爪步比平时更慢了" if health else "把下巴悄悄藏进壳沿"
        return "缩在壳里，连年年喊它也不动" if health else "只肯露出一点鼻尖"
    if "猫" in species:
        if value >= 85:
            return "耳尖灵得连鱼鳞落地都听得到" if health else "尾巴尖正偷偷卷成年年的方向"
        if value >= 60:
            return "胡须舒展，脚步很轻" if health else "会主动蹭过来闻闻手心"
        if value >= 35:
            return "耳朵有些耷拉，需要多留意" if health else "躲在软垫边等人先靠近"
        return "呼吸很轻，年年正守着它" if health else "缩成小小一团，不肯抬头"
    if value >= 85:
        return "眼睛清亮，脚步也很稳" if health else "正绕着年年的裙角打转"
    if value >= 60:
        return "状态安稳" if health else "愿意靠近大家"
    if value >= 35:
        return "有些没精神，年年在留意" if health else "正悄悄盼着有人陪"
    return "身体很虚弱，年年正守着它" if health else "安静地躲在小窝深处"


def _bond_feeling(value: int) -> str:
    if value >= 450:
        return "害怕时会先回头找年年"
    if value >= 180:
        return "已经肯把最柔软的肚皮交给这个家"
    if value >= 60:
        return "听见年年的脚步就会靠近"
    return "还在偷偷确认这里会不会一直是家"


def _pet_play_story(pet_name: str, species: str) -> str:
    if "龟" in species:
        return (
            f"你把指尖停在软垫边，【{pet_name}】慢吞吞地爬来，"
            "用额头轻轻顶了一下。\n"
            "年年趴在旁边等了半天，终于小声欢呼：“看见没？它刚才是主动的喵！”"
        )
    if "猫" in species:
        return (
            f"你刚蹲下，【{pet_name}】便伏低前爪，扑向你晃动的影子。\n"
            "年年嘴上说着“幼稚”，尾巴却悄悄加入了这场追逐。"
        )
    return (
        f"【{pet_name}】试探着碰了碰你的手，又绕着年年走了一小圈。\n"
        "年年装作不在意，猫耳却一直朝着它转。"
    )


pet_status_matcher = on_command(
    "年年的宠物", aliases={"宠物状态", "看看宠物", "年年宠物"}, priority=5, block=True
)


@pet_status_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    summary = get_niannian_life_summary(limit=8)
    living = summary.get("living_pets", [])
    departed = summary.get("departed_pets", [])
    if not living:
        response = (
            "（年年把空空的小窝又铺平了一遍，猫耳轻轻抖了抖。）\n"
            "“现在还没有小家伙住在这里哦。收养可不是一时心软，是要把它往后的每一个雨天都接住……"
            "所以，本小姐会很认真地等那个真正合适的相遇。”"
        )
    else:
        response = "🐾【年年的小小家族】\n年年蹲在软垫旁，煞有介事地翻开一本画满爪印的照顾手册："
        for pet in living:
            adopted = str(pet.get("adopted_at") or "很久以前")[:10]
            response += (
                f"\n\n🐾 {pet['pet_name']} ｜ {pet['species']}"
                f"\n相遇：{adopted}｜上次照顾：{pet.get('last_care_date') or '很久以前'}"
                f"\n年年翻小本本：健康 {pet['health']}｜心情 {pet['happiness']}"
                f"\n“{_pet_condition(pet, health=True)}；{_pet_condition(pet)}。”"
                f"\n天性：{pet.get('trait', '仍在观察这个新世界')}"
                f"\n相处：{_bond_feeling(int(pet.get('bond_xp', 0)))}"
                f"\n爪印：练习 {int(pet.get('training_xp', 0))}｜远行 {int(pet.get('expedition_count', 0))} 次"
                f"\n小本领：{'、'.join(_unlocked_pet_tricks(int(pet.get('training_xp', 0))))}"
            )
        response += (
            "\n\n“要搭把手就快点嘛。”\n"
            "/陪宠物 名字\n/喂宠物 名字 [食物]\n"
            "/训练宠物｜/宠物远足｜/治疗宠物"
        )
    if departed:
        response += "\n\n🌙 年年一直记得：" + "、".join(
            f"{pet['pet_name']}（{str(pet.get('adopted_at') or '')[:10]}来到家里）"
            for pet in departed
        )
    await matcher.finish(response)


async def _handle_pet_interaction(
    event: GroupMessageEvent, matcher: Matcher, args: Message, action: str,
) -> None:
    summary = get_niannian_life_summary(limit=8)
    living = summary.get("living_pets", [])
    raw = args.extract_plain_text().strip()
    requested_name = raw
    requested_food = None
    if not living:
        await matcher.finish("年年望了望空空的小窝，轻轻摇头：“现在还没有可以陪伴的小家伙哦……”")
        return
    if action == "feed":
        parts = raw.split(maxsplit=1)
        known_names = {pet["pet_name"] for pet in living}
        if parts and parts[0] in known_names:
            requested_name = parts[0]
            requested_food = parts[1] if len(parts) > 1 else None
        elif len(living) == 1:
            requested_name = living[0]["pet_name"]
            requested_food = raw or None
    if not requested_name and len(living) == 1:
        requested_name = living[0]["pet_name"]
    if not requested_name:
        names = "、".join(pet["pet_name"] for pet in living)
        await matcher.finish(f"“要陪谁呀？家里有【{names}】。把名字也告诉年年，才不会让小家伙们争风吃醋嘛！”")
        return
    try:
        result = interact_niannian_pet(
            user_id=str(event.user_id),
            pet_name=requested_name,
            action=action,
            food_item=requested_food,
            require_food=(action == "feed"),
        )
    except ValueError as error:
        if "already used" in str(error):
            await matcher.finish(
                f"年年护住【{requested_name}】，鼓起脸颊：“今天已经这样陪过它啦！"
                "关心不是把小家伙揉来揉去，明天再来，它也会记得你的。”"
            )
        elif "food is missing" in str(error):
            await matcher.finish(
                "年年扒拉了两遍背包，耳朵慢慢垂下来："
                "“没有它肯吃的东西啦……去水边碰碰运气，"
                "说不定能带回一口新鲜的喵。”"
            )
        elif "rejects" in str(error):
            await matcher.finish(
                f"【{requested_name}】闻了闻便把脸转开。"
                "年年赶紧收走小碗：“不许硬塞，它和本小姐一样有自己的口味喵。”"
            )
        else:
            names = "、".join(pet["pet_name"] for pet in living)
            await matcher.finish(f"年年歪了歪头：“家里没有叫这个名字的小家伙哦。现在住着的是【{names}】。”")
        return
    if action == "play":
        text = _pet_play_story(result["pet_name"], result["species"])
    else:
        text = (
            f"【{result['pet_name']}】闻见【{result['food_item']}】便凑到小碗前，"
            "吃两口还要抬头看看年年。\n"
            "年年把最后一小块推过去：“慢慢吃。进了这个家，就不用再和雨水抢晚饭了。”"
        )
        consume_item(result["food_item"], 1)
        await _grant_pet_achievements(event)
    await matcher.finish(
        text
        + f"\n年年记下：健康 {result['health']}｜心情 {result['happiness']}"
        + (
            f"｜亲近 +{result['bond_gain']}"
            if result.get("bond_gain")
            else ""
        )
    )


pet_play_matcher = on_command("陪宠物", aliases={"和宠物玩"}, priority=5, block=True)


@pet_play_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    await _handle_pet_interaction(event, matcher, args, "play")


pet_feed_matcher = on_command("喂宠物", aliases={"给宠物喂食"}, priority=5, block=True)


@pet_feed_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    await _handle_pet_interaction(event, matcher, args, "feed")


pet_train_matcher = on_command(
    "训练宠物", aliases={"教宠物动作"}, priority=5, block=True
)


@pet_train_matcher.handle()
async def _(
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    summary = get_niannian_life_summary(limit=8)
    living = summary.get("living_pets", [])
    raw = args.extract_plain_text().strip()
    if not living:
        await matcher.finish("小窝里还没有能一起练习的伙伴。年年抱着训练册坐了一会儿，又把它轻轻合上：“等哪只小爪子愿意牵住我们，再从碰爪开始教它吧。”")
        return
    parts = raw.split(maxsplit=1)
    pet_name = parts[0] if parts else ""
    trick = parts[1] if len(parts) > 1 else ""
    if len(living) == 1 and pet_name in PET_TRICKS and not trick:
        trick, pet_name = pet_name, living[0]["pet_name"]
    if not pet_name or not trick:
        pet_lines = "\n".join(
            f"·{pet['pet_name']}：爪印 {int(pet.get('training_xp', 0))}｜"
            f"已会 {'、'.join(_unlocked_pet_tricks(int(pet.get('training_xp', 0))))}"
            for pet in living
        )
        await matcher.finish(
            f"🐾【年年的小课堂】\n{pet_lines}\n"
            "/训练宠物 [宠物名] [已经会的动作]\n"
            "“先把会的动作练稳。等它自己愿意把下一只爪子递出来，"
            "本小姐自然会悄悄添上新的一页喵。”"
        )
        return
    try:
        result = train_niannian_pet(
            user_id=str(event.user_id),
            pet_name=pet_name,
            trick_name=trick,
        )
    except ValueError as error:
        message = str(error)
        if "already used" in message:
            text = "今天已经陪它认真练习过了哦！动作会在睡梦里慢慢记住的，我们明天再来吧。"
        elif "locked" in message:
            text = "这个动作对它来说还太难啦，它歪着脑袋完全听不懂呢。我们要不要先从简单的开始练起？"
        elif "needs care" in message:
            text = "它今天心情不太好，或者身体不舒服。先放下训练，好好陪陪它再说吧！"
        elif "unknown" in message:
            pet = next(
                (value for value in living if value["pet_name"] == pet_name),
                living[0],
            )
            text = (
                "训练册没有翻到那一页哦。它现在愿意练的只有："
                f"{'、'.join(_unlocked_pet_tricks(int(pet.get('training_xp', 0))))}。"
            )
        else:
            text = "年年找遍了软垫也没找到这只小家伙，你是不是记错名字啦？用 /年年的宠物 确认一下吧。"
        await matcher.finish(f"年年用爪尖按住训练册：“{text}”")
        return
    species = str(result["species"])
    motion = (
        "小脑袋从壳沿探出来，认真碰了碰年年的指尖"
        if "龟" in species
        else "先退了半步，最后还是主动把小爪子递给年年"
    )
    await _grant_pet_achievements(event)
    await matcher.finish(
        f"【{result['pet_name']}】{motion}。\n"
        f"年年记下：练习 +{result['xp_gain']}｜亲近 +{result['bond_gain']}\n"
        "“做错也不会被丢下。记住这个，比动作漂亮重要多了喵。”"
    )


pet_expedition_matcher = on_command(
    "宠物远足", aliases={"宠物探险"}, priority=5, block=True
)


@pet_expedition_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    summary = get_niannian_life_summary(limit=8)
    living = summary.get("living_pets", [])
    raw = args.extract_plain_text().strip()
    if not living:
        await matcher.finish("门边的小行囊还空着。年年把系带重新叠好：“等家里真的有小伙伴了，再陪它挑一条想走的路吧。”")
        return
    parts = raw.split(maxsplit=1)
    pet_name = parts[0] if parts else ""
    route_name = parts[1] if len(parts) > 1 else ""
    if len(living) == 1 and pet_name in PET_EXPEDITION_ROUTES and not route_name:
        route_name, pet_name = pet_name, living[0]["pet_name"]
    if not pet_name or not route_name:
        user = get_or_create_user(str(event.user_id))
        inventory = list(user.get("inventory", []))
        route_lines = []
        for name, route in PET_EXPEDITION_ROUTES.items():
            eligible_pets = [
                pet for pet in living
                if int(pet.get("training_xp", 0)) >= int(route["training"])
            ]
            if not eligible_pets:
                continue
            ready = all(
                inventory.count(item) >= quantity
                for item, quantity in route["costs"].items()
            )
            if ready:
                costs = "、".join(
                    f"{item}×{quantity}"
                    for item, quantity in route["costs"].items()
                )
                route_lines.append(f"·【{name}】行囊：{costs}")
            else:
                route_lines.append(
                    f"·【{name}】年年闻了闻背包：“还差一点合适的气味喵。”"
                )
        if not route_lines:
            route_lines.append("地图边缘还有墨迹没干。先陪它把脚下这段路走稳吧。")
        await matcher.finish(
            "🗺️【年年的手绘远足地图】\n"
            + "\n".join(route_lines)
            + "\n\n/宠物远足 [宠物名] [路线]\n"
            "“一周走一趟就够啦。路会慢慢认得它，"
            "不需要把小家伙赶进还没闻熟的风里喵。”"
        )
        return
    route = PET_EXPEDITION_ROUTES.get(route_name)
    pet = next(
        (value for value in living if value["pet_name"] == pet_name),
        None,
    )
    if not route or not pet:
        await matcher.finish("宠物名或路线没有对上。用 /宠物远足 查看当前家族与完整路线名。")
        return
    rewards = dict(route["rewards"])
    bond_gain = int(route["bond"])
    trait = str(pet.get("trait", ""))
    if trait == "胆小的守夜人" and route_name == "废墟寻零":
        rewards["暗影晶体"] = rewards.get("暗影晶体", 0) + 1
    if trait == "贪吃的侦察员" and route_name in {"林间拾香", "潮线巡游"}:
        bond_gain += 2
    try:
        result = send_niannian_pet_expedition(
            user_id=str(event.user_id),
            pet_name=pet_name,
            route_id=route_name,
            costs=route["costs"],
            rewards=rewards,
            bond_gain=bond_gain,
            training_required=int(route["training"]),
        )
    except ValueError as error:
        message = str(error)
        if "already used" in message:
            text = "它这周已经走过一条很长的路啦，爪子都走酸了。让小家伙多睡几晚好不好？"
        elif "training is locked" in message:
            text = "这阵风它还没认熟。先沿着会走的路多留几枚爪印，地图自然会慢慢亮起来喵。"
        elif "needs care" in message:
            text = "它现在看起来没什么精神呢。先陪它玩玩、喂点好吃的，养足了精神再整理行囊吧。"
        else:
            text = "大笨蛋，出门的小行囊还没装满呢！是不是少带了什么干粮或者道具？（年年掂了掂干瘪的背包，叹了口气）"
        await matcher.finish(f"年年把小背包重新解下来：“{text}”")
        return
    for item_name, quantity in route["costs"].items():
        consume_item(item_name, quantity)
    for item_name, quantity in rewards.items():
        produce_item(item_name, quantity)
    reward_text = "、".join(
        f"【{name}】×{quantity}" for name, quantity in rewards.items()
    )
    recipe = discover_home_furniture_recipe(
        str(event.user_id), recipe_name="织梦留声瓶"
    )
    recipe_text = (
        "\n年年整理行囊时，从夹层里抖出一小团没有散去的梦话。"
        "她红着耳尖把声音绕进小本本："
        "\n【发现家园手作：织梦留声瓶】"
        "\n“这句晚安只准带回我们家。等材料齐了，本小姐亲自把它装好。”"
        if recipe["discovered"] else ""
    )
    await _grant_pet_achievements(event)
    await matcher.finish(
        f"🌤️【{pet_name}回家啦】\n"
        f"{route['story']}\n年年从行囊里扒拉出：{reward_text}\n"
        f"又添了 {bond_gain} 枚亲近爪印。\n"
        "门被轻轻挠响时，年年几乎是扑过去开的。她先把小家伙从头到尾检查三遍，"
        "才装作若无其事地哼了一声：“准时回家，合格。"
        f"本小姐才没有从你出门开始就一直守在窗边喵。”{recipe_text}"
    )


pet_treatment_matcher = on_command(
    "治疗宠物", aliases={"给宠物治病", "照顾病宠"}, priority=5, block=True
)


@pet_treatment_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    summary = get_niannian_life_summary(limit=8)
    sick_pets = [
        pet for pet in summary.get("living_pets", [])
        if pet.get("condition") == "sick"
    ]
    raw = args.extract_plain_text().strip()
    if not sick_pets:
        await matcher.finish(
            "年年挨个摸了摸小家伙们的额头，悄悄松了口气："
            "“都好好的。药先收起来，不许拿健康开玩笑喵。”"
        )
        return
    parts = raw.split(maxsplit=1)
    pet_name = parts[0] if parts else ""
    medicine = parts[1] if len(parts) > 1 else None
    if len(sick_pets) == 1 and pet_name in {"宠物草药包", "生命药水"}:
        medicine, pet_name = pet_name, sick_pets[0]["pet_name"]
    if not pet_name and len(sick_pets) == 1:
        pet_name = sick_pets[0]["pet_name"]
    if not pet_name:
        names = "、".join(pet["pet_name"] for pet in sick_pets)
        await matcher.finish(
            f"年年抱紧药箱：“先告诉我要照顾谁呀？现在难受的是【{names}】。”\n"
            "/治疗宠物 [名字] [药品]"
        )
        return
    try:
        user = get_or_create_user(str(event.user_id))
        housing_info = dict(user.get("housing") or {})
        care_bonus = float(
            home_set_bonuses(housing_info).get("pet_treatment_bonus", 0.0)
        )
        if "pet_infirmary" in housing_info.get("unlocked_functions", []):
            care_bonus += 0.05
        result = treat_niannian_pet(
            user_id=str(event.user_id),
            pet_name=pet_name,
            medicine=medicine,
            care_bonus=care_bonus,
        )
    except ValueError as error:
        message = str(error)
        if "already used" in message:
            text = "今天已经喂过一次药了。再着急也不能乱加药量，今晚本小姐会守着它。"
        elif "not sick" in message:
            text = "它没有生病哦。药要留给真正难受的时候，不能拿来当零食。"
        elif "missing" in message or "unsupported" in message:
            user = get_or_create_user(str(event.user_id))
            owned = [
                name for name in ("宠物草药包", "生命药水")
                if name in user.get("inventory", [])
            ]
            text = (
                f"药箱里现在只有【{'、'.join(owned)}】。把药名也告诉年年吧。"
                if owned
                else "药箱空了。水边的草叶和林间果香，也许能熬成一只温热的小药包。"
            )
        else:
            text = "年年翻遍小窝也没找到这只小家伙。先用 /年年的宠物 看一眼名字吧。"
        await matcher.finish(f"年年按住你伸向药箱的手：“{text}”")
        return
    consume_item(result["medicine"], 1)
    await _grant_pet_achievements(event)
    if result["died"]:
        for key, value in (result.get("mood_lock") or {}).items():
            bot_state[key] = value
        await matcher.finish(
            f"【{result['medicine']}】已经用完了。\n"
            f"【{result['pet_name']}】还是没能睁开眼睛。\n"
            "年年没有哭出声，只把它最常睡的软垫一点点铺平："
            "“……我会记得。谁都不许催我忘掉。”"
        )
    if result["success"]:
        await change_mood_temporarily("满足", 120)
        recipe = discover_home_furniture_recipe(
            str(event.user_id), recipe_name="宠物药草暖炉"
        )
        recipe_text = (
            "\n守到水碗重新见底时，年年才发现自己一直用尾巴圈着药包保温。"
            "她眨了眨酸涩的眼睛，把这点暖意认真画进小本本："
            "\n【发现家园手作：宠物药草暖炉】"
            "\n“以后要让炉火替本小姐守一会儿……只是一会儿！我还是会陪着它。”"
            if recipe["discovered"] else ""
        )
        await matcher.finish(
            f"年年把【{result['medicine']}】敷好，守到【{result['pet_name']}】"
            "终于肯抬头喝水。\n"
            f"小本本：健康 {result['health_before']} → {result['health']}｜亲近 +3\n"
            f"“好啦，不许再吓本小姐第二次……听见没有喵。”{recipe_text}"
        )
    await change_mood_temporarily("不安", 120)
    await matcher.finish(
        f"【{result['medicine']}】已经用完，可【{result['pet_name']}】还是把药吐了出来。\n"
        f"小本本：健康 {result['health_before']} → {result['health']}\n"
        "年年把它抱得更稳了些：“今晚先熬过去。明天……明天我们再想办法喵。”"
    )


def _already_decided(period: str, summary: dict) -> bool:
    today = datetime.date.today().isoformat()
    return any(
        decision.get("decision_date") == today and decision.get("period") == period
        for decision in summary.get("recent_decisions", [])
    )


def _pet_metadata(item_name: str) -> dict[str, str]:
    quoted = re.search(r"[“‘\"]([^”’\"]{1,12})[”’\"]", item_name)
    pet_name = quoted.group(1) if quoted else item_name[-12:]
    species = next(
        (species for marker, species in (
            ("乌龟", "小乌龟"), ("龟", "小乌龟"), ("猫", "猫"),
            ("狗", "狗"), ("兔", "兔子"), ("鸟", "小鸟"),
        ) if marker in item_name),
        "小动物",
    )
    return {"pet_name": pet_name, "species": species}


def _purchase_announcement(purchase: dict, period: str) -> str:
    category = purchase["category"]
    name = purchase["item_name"]
    if category == "衣物":
        action = (
            f"年年抱着【{name}】从门边探出头，尾巴悄悄卷住衣角："
            "“只、只是刚好合身。你不许一直盯着看喵！”"
        )
        heading = "👗【添了新衣服】"
    elif category == "宠物":
        action = (
            f"年年把【{name}】护在怀里，耳朵轻轻压低："
            "“它今晚不用再淋雨了。家里挤一挤，总有一只小碗的位置喵。”"
        )
        heading = "🐾【家里多了一位小伙伴】"
    else:
        action = f"年年把【{name}】收好，满意地甩了甩尾巴。"
        heading = "🐾【带回了新东西】"
    return (
        f"{heading}\n{action}\n\n"
        f"📊 小鱼干 -{purchase['cost']}｜小金库 {purchase['balance_after']}"
    )

async def _broadcast(message: str, bot: Bot | None = None) -> None:
    try:
        active_bot = bot or get_bot()
    except Exception as error:
        print(f"[年年自主生活] 事件已入账，但当前无法取得 Bot 播报: {error}")
        return
    for group_id in GROUPS_FOR_BROADCAST:
        try:
            await active_bot.send_group_msg(group_id=int(group_id), message=message)
        except Exception as error:
            print(f"[年年自主生活] 向群 {group_id} 播报失败: {error}")


async def run_life_decision(period: str, bot: Bot | None = None) -> dict | None:
    """在每个生活时段进行一次购买、发现或存钱决策。"""
    if period not in PERIOD_NAMES:
        raise ValueError("unknown autonomous-life period")
    summary = get_niannian_life_summary(limit=30)
    if _already_decided(period, summary):
        return None
    balance = int(bot_state.get("niannian_piggy_bank", 0))
    mood = str(bot_state.get("current_mood", "平静"))
    catalog = get_niannian_life_catalog()
    choices = eligible_life_choices(balance, summary, catalog)

    try:
        raw = await get_ai_reply(
            life_decision_prompt(balance, mood, summary, choices, period), fast_mode=True
        )
        decision = parse_open_life_decision(raw, choices)
    except Exception as error:
        print(f"[年年自主生活] AI 决策失败，改用心情规则兜底: {error}")
        decision = None

    if decision is None:
        item_key, reason = fallback_life_decision(choices, mood, summary)
        decision = (
            {"action": "buy", "item_key": item_key, "reason": reason}
            if item_key else {"action": "save", "reason": reason}
        )

    if decision["action"] == "save":
        try:
            record_niannian_save_decision(period=period, reason=decision["reason"], mood=mood)
        except ValueError:
            return None
        print(f"[年年自主生活] {PERIOD_NAMES[period]}决定存钱：{decision['reason']}")
        return decision

    if decision["action"] == "discover":
        living_pets = summary.get("living_pets", [])
        owned_keys = {item.get("item_key") for item in summary.get("possessions", [])}
        if decision.get("durable") and decision["item_key"] in owned_keys:
            decision = {"action": "save", "reason": "这件东西已经拥有了，不需要重复购买。"}
        elif decision.get("requires_pet") and not living_pets:
            decision = {"action": "save", "reason": "现在还没有需要购买这些用品的宠物。"}
        elif decision["category"] == "宠物" and len(living_pets) >= 2:
            decision = {"action": "save", "reason": "已经有需要认真照顾的小家伙，不能冲动收养。"}
        else:
            reserve = max(300, int(balance * 0.30))
            if decision["cost"] > min(2000, max(0, balance - reserve)):
                decision = {"action": "save", "reason": "很喜欢，但今天买它会动到应急储蓄。"}
            else:
                metadata = _pet_metadata(decision["item_name"]) if decision["category"] == "宠物" else {}
                item = register_niannian_life_item(
                    item_key=decision["item_key"], item_name=decision["item_name"],
                    category=decision["category"], cost=decision["cost"],
                    durable=decision["durable"], requires_pet=decision["requires_pet"],
                    metadata=metadata, discovered_by="ai",
                )
                choices[item["item_key"]] = item
                decision["item_key"] = item["item_key"]

    if decision["action"] == "save":
        try:
            record_niannian_save_decision(period=period, reason=decision["reason"], mood=mood)
        except ValueError:
            return None
        return decision

    item = choices.get(decision["item_key"])
    if not item:
        record_niannian_save_decision(
            period=period, reason="这次没有找到可靠的购买对象，还是先存钱。", mood=mood
        )
        return None
    try:
        purchase = purchase_niannian_life_item(
            item_key=decision["item_key"], item_name=item.get("item_name") or item["name"],
            category=item["category"], cost=item["cost"],
            decision_reason=decision["reason"], mood=mood,
            durable=bool(item.get("durable")), decision_period=period,
            metadata=dict(item.get("metadata") or {}),
        )
    except ValueError as error:
        print(f"[年年自主生活] 决定未执行，资产状态已经变化: {error}")
        return None

    mood_after = {"食物": "满足", "衣物": "得意", "宠物": "开心", "宠物日常": "满足"}.get(
        purchase["category"], "期待"
    )
    await change_mood_temporarily(mood_after, 90)
    if purchase["category"] in {"衣物", "宠物"}:
        await _broadcast(_purchase_announcement(purchase, period), bot)
    return purchase


def _current_period(now: datetime.datetime) -> str | None:
    if 7 <= now.hour <= 10:
        return "morning"
    if 11 <= now.hour <= 14:
        return "noon"
    if 20 <= now.hour <= 22:
        return "bedtime"
    return None


@scheduler.scheduled_job(
    "cron", hour="7-14,20-22", minute="*/20", id="niannian_life_period_tick"
)
async def niannian_life_period_tick() -> None:
    """在生活时段内随机选择行动时间。"""
    now = datetime.datetime.now()
    period = _current_period(now)
    if not period or bot_state.get("is_sleeping", False):
        return
    last_hour = {"morning": 10, "noon": 14, "bedtime": 22}[period]
    if random.random() < 0.28 or (now.hour == last_hour and now.minute >= 40):
        await run_life_decision(period)


async def run_pet_lifecycle(bot: Bot | None = None) -> dict:
    result = advance_niannian_pets()
    for illness in result.get("illnesses", []):
        species = str(illness.get("species", ""))
        sign = (
            "它缩进壳里，比平时安静得多"
            if "龟" in species
            else "它的耳朵垂着，连最熟悉的脚步也没抬头"
        )
        await _broadcast(
            "🐾【小窝里的轻响】\n"
            f"【{illness['pet_name']}】病了。{sign}。\n"
            "年年把水碗和软垫都挪到它身边："
            "“谁有合适的药，就用 /治疗宠物 来帮帮它。"
            "我、我会先守在这里喵。”",
            bot,
        )
    for moment in result.get("moments", []):
        species = str(moment.get("species", ""))
        story = (
            f"年年趴在【{moment['pet_name']}】旁边晒太阳，"
            "一猫一龟谁也不催谁。后来她睡着了，尾巴尖刚好搭在温暖的背甲上。"
            if "龟" in species
            else
            f"【{moment['pet_name']}】把刚找到的亮片叼到年年脚边。"
            "年年嘴上嫌弃“又不能吃”，转身却把它压进了自己的小本本。"
        )
        await _broadcast(
            f"🐾【窗边的小事】\n{story}\n"
            "“只、只是替它收着而已。才不是舍不得丢喵。”",
            bot,
        )
    if result.get("moments") and not result.get("illnesses") and not result.get("deaths"):
        await change_mood_temporarily("满足", 120)
    if result.get("illnesses") and not result.get("deaths"):
        await change_mood_temporarily("不安", 120)
    if not result.get("deaths"):
        return result
    # 宠物死亡与24小时心情锁已在同一 SQLite 事务中提交；这里只同步内存视图。
    for key, value in (result.get("mood_lock") or {}).items():
        bot_state[key] = value
    for death in result["deaths"]:
        await _broadcast(
            "🌧️【年年的生活记忆】\n"
            f"{death['pet_name']}去了很远的地方……年年的猫耳无力地垂着，把那天发生的事认真记在了心里。\n"
            "她很久都没有说话，只是安静地守在它曾经睡过的地方，身边放着一条她平时最舍不得吃的小鱼干。\n"
            "“这段记忆，绝对、绝对不会因为重启而忘记的……”",
            bot,
        )
    return result


@scheduler.scheduled_job(
    "cron", hour=10, minute=15, id="niannian_pet_lifecycle"
)
async def niannian_pet_lifecycle() -> None:
    await run_pet_lifecycle()


@get_driver().on_bot_connect
async def _catch_up_life_after_restart(bot: Bot) -> None:
    now = datetime.datetime.now()
    period = _current_period(now)
    if period and not bot_state.get("is_sleeping", False):
        await run_life_decision(period, bot)
    if now.time() >= datetime.time(hour=10, minute=15):
        await run_pet_lifecycle(bot)
