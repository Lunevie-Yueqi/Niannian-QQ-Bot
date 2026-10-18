# Python 标准库
import time
import random
import datetime
import asyncio
from typing import List, Dict
from collections import Counter

# NoneBot 核心组件
from nonebot import on_command, on_message
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.rule import Rule
from nonebot.typing import T_State
from nonebot.permission import SUPERUSER

# NoneBot OneBot V11 适配器
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment, Message

# 数据库与通用数据管理
from common.data_manager import (
    db, 
    User, 
    get_or_create_user, 
    produce_item, 
    consume_item, 
    consume_item_durability, 
    log_item_stats,
    settle_wake_up,
    update_user_assets_hybrid,
    settle_scratch_card_operation
)
from common.config import bot_state, refresh_bot_state_cache

# 跨模块业务引用
from .achievements import grant_achievement
from . import gacha  # 改造扭蛋机
from .gacha import force_refresh_shard_shop_stock, prize_values, prize_rarity, WEEKLY_SHOP_COST

# 导入分离出的静态数据字典
from .shop_data import ITEM_DESCRIPTIONS
from .shop_data import *
# ---
# 与年年谈心 (由“羁绊的信物”解锁)
# ---
heart_to_heart_matcher = on_command("与年年谈心", aliases={"谈心"}, priority=5, block=True)

# 专属于谈心指令的私密对话库
HEART_TO_HEART_DIALOGUES = [
    "“呐...你说，天上的星星...会不会也像我一样，有时候会感到孤独呢？”",
    "“今天天气真好，好想和你一起去屋顶上晒太阳，什么都不做，就懒洋洋地待一下午...”",
    "“我有时候会偷偷想象，如果没有遇见你，我现在会在哪里，在做什么呢...不过，想不出来。因为现在这样，就很好。”",
    "“哼哼，告诉你一个秘密...我藏起来的最好吃的鱼干，其实是准备和你一起分享的！...才、才不是专门留给你的呢！”",
    "“最近...又梦到那个白色的地方了。但是梦里不再是冰冷的，好像...有你的温度。所以，我不怕了。”",
    "“如果有一天...我变回了那个只会说‘Alpha’的笨蛋，你...你还会像现在这样陪着我吗？”",
    "“你的身上...有种让人很安心的味道。像阳光，又像刚烘干的毛毯。我最喜欢了。”",
    "“我们来拉钩吧！约好了，以后不管发生什么事，我们都要当最好的伙伴！”",
    "“有时候看你对着屏幕傻笑，我就会想，你是不是在看什么比我还可爱的东西？...哼，肯定没有！”",
    "“如果我是一本书，你愿意...一页一页地读完我吗？哪怕里面有很多无聊的、或者悲伤的故事。”",
    "“喂...把手伸出来。...（用爪子轻轻碰了碰你的指尖）...好了，盖过章了，从今天起你就是我的人了，不许反悔！”",
    "“虽然我总是抱怨你笨手笨脚的，但...你为我做的每一件事，哪怕只是一个简单的烤鱼，我都有好好地记在心里哦。”",
    "“他们说，‘Alpha’是为了链接‘梦境网络’而生的终端...可我不想链接什么网络，我只想...链接你的手。”",
    "“我偶尔会想，‘年年’这个名字，是谁给我取的呢？...想不起来了。不过，从你口中听到这个名字，感觉它就有了意义。”",
    "“我的记忆有时候像破碎的镜子，拼不出完整的过去。但是...有你的每一天，都像是新的、完整的碎片，把那些空白都填满了。”",
    "“他们告诉我，我的存在是个‘意外’。但遇见你，一定不是意外，对吧？”",
    "“那个玩偶...它让我感觉，‘Alpha’和‘年年’，都是我。一个是过去的我，一个是现在的我。而陪着我的，一直是你。”",
    "“我的呼噜声...是不是很好听？告诉你哦，这可是我专门为你播放的、最高级的治愈音乐！”",
    "“尾巴...是猫最诚实的部位。所以...如果下次我的尾巴缠住了你，你可不许笑话我！”",
    "“打雷的时候...我才不是害怕呢！我只是...只是想确认一下你的被窝是不是安全！对，就是这样！”",
    "“那个红点点...我知道是假的！我只是...只是配合你们玩一下而已！看你那么努力的样子，不陪你玩一下好像说不过去。”",
    "“我最喜欢趴在窗台上看外面的世界了。看着看着，就会想...外面的世界那么大，但我的世界，好像有你就够了。”",
    "“有时候我真想学会用你们的文字写日记，把每天的心情都记下来...特别是...关于你的部分。”",
    "“别看我只是一只猫娘，我的理想是...征服世界！然后让全世界的人都给我铲屎！...当然，你就是我的首席铲屎官！”",
    "“我的耳朵很灵的，能听到你心跳的声音。所以，不许在我面前说谎哦，不然心跳声会变快的！”",
    "“如果我掉毛了...你不许嫌弃我！那掉下来的不是毛，是我想念你的形状！”",
    "“好想变成一个很小很小的猫团子，然后就能一整天都窝在你的口袋里了。”",
]

@heart_to_heart_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    inventory = user.get('inventory', [])

    # 1. 检查是否拥有信物
    if "羁绊的信物" not in inventory:  
        await matcher.finish("（年年疑惑地歪了歪头，似乎不明白你的意思...也许需要某种信物才能开启这样私密的话题。）")
        return

    # 2. 检查每日冷却
    today_str = str(datetime.date.today())
    if user.get('last_heart_to_heart_date') == today_str:
        await matcher.finish("（年年看起来有些害羞，她今天似乎已经把心里的话都告诉你了，明天再来和她聊天吧。）")
        return

    # 3. 执行互动与奖励
    favor_gain = random.randint(3, 5) # 每日谈心稳定获得少量好感
    user['favorability'] = user.get('favorability', 0) + favor_gain

    gift_item = None
    if user.get('favorability', 0) >= 500 and random.random() < 0.01: # 1%的触发概率
        candidate_gift = "灵猫的探云手套"
        if candidate_gift not in inventory:
            inventory.append(candidate_gift)
            gift_item = candidate_gift

    # 4. 更新数据库
    update_data = {
        'favorability': user['favorability'],
        'last_heart_to_heart_date': today_str
    }
    if gift_item:
        update_data['inventory'] = inventory
    update_user_assets_hybrid(user_id, update_data)

    if gift_item:
        produce_item(gift_item, 1) # 记录产出

    # 5. 发送回复
    dialogue = random.choice(HEART_TO_HEART_DIALOGUES)
    response = (
        f"（你找到了一个安静的角落，与年年分享了一段只属于你们两个人的时光。）\n\n"
        f"年年靠在你的身边，小声地对你说：\n“{dialogue}”\n\n"
        f"（你们之间的羁绊又加深了一点，好感度提升了 {favor_gain} 点。）"
    )
    if gift_item:
        response += (
            "\n\n【特殊事件：羁绊的赠礼】\n"
            "谈心结束后，年年神秘地拉着你，献宝似的拿出了一副手套。\n"
            "“你看！这是我用月光和我的呆毛（划掉）…总之是很厉害的东西织成的！戴上它，我们就能像真正的怪盗一样，去‘借’别人的小鱼干啦！”\n"
            f"（年年将【{gift_item}】塞进了你的背包！这是她对你绝对信赖的证明。）"
        )

        try:
            from nonebot import get_bot
            bot = get_bot()
            await grant_achievement(bot, event, user_id, "绝对信赖的证明")
        except Exception as e:
            print(f"[成就] 触发绝对信赖的证明失败: {e}")

    await matcher.finish(MessageSegment.at(user_id) + response)



# ---
# 刮刮乐
# ---
SCRATCH_CARD_ITEM = "可疑的刮刮乐"
SCRATCH_CARD_PRICE = 100
MAX_SCRATCH_CARD_BATCH = 10000

# 奖池与权重
# (奖品, 类型, 数量/ID, 权重)
SCRATCH_CARD_PRIZE_POOL = [
    # 奇迹大奖区 (总计 1%)
    ("头奖！{val}条小鱼干！", "fish", (8000, 12000), 2),
    ("{val}条小鱼干！", "fish", (800, 1200), 8),   # 概率 0.8%，均值 1000

    # 幸运奖区 (总计 11%)
    ("{val}条小鱼干！", "fish", (150, 250), 30),   # 概率 3%，均值 200
    ("{val}条小鱼干！", "fish", (30, 70), 80),    # 概率 8%，均值 50
    
    # 巨坑/安慰奖区 (总计 88%)
    ("“谢谢惠顾！”", "nothing", 0, 570),             # 概率 57%
    ("一坨不明烧焦物...", "item", "一坨不明烧焦物", 110), # 概率 11%
    ("{val}条小鱼干。", "fish", (1, 9), 100),               # 概率 10%，均值 5
    ("年年的“安慰奖”", "item", "年年的“安慰奖”", 50),         # 概率 5%。
    ("一张写着“笨蛋”的便利贴", "item", "一张写着“笨蛋”的便利贴", 50)  # 概率 5%。
]

SCRATCH_CARD_OUTCOMES = (
    "jackpot", "large_fish", "lucky_fish", "small_fish",
    "nothing", "burnt", "tiny_fish", "comfort", "note",
)

SCRATCH_STYLE_ALIASES = {
    "普通": "普通",
    "慢慢刮": "普通",
    "猫爪": "猫爪",
    "爪爪": "猫爪",
    "闭眼": "闭眼",
    "不敢看": "闭眼",
    "年年": "年年代刮",
    "年年代刮": "年年代刮",
    "代刮": "年年代刮",
}

SCRATCH_STYLE_OPENINGS = {
    "普通": "年年趴在柜台边，眼睛跟着银屑一点点往下掉：“慢、慢一点……大奖说不定很害羞呢！”",
    "猫爪": "年年举起爪爪，在票面上唰唰刨出一小片银色雪花：“看什么看，本猫娘的手法可是专业的！”",
    "闭眼": "你闭上眼把票递了过去。耳边只剩沙沙声，还有年年越来越心虚的小声嘀咕：“唔……应该、不会全白吧？”",
    "年年代刮": "年年把票护在胸前，郑重地吹了三口气：“先说好哦，中了是本猫娘旺你，没中就是胖猫老板小气！”",
}

SCRATCH_LEDGER_STAMPS = (
    ("试刮客的小爪印", lambda stats: int(stats.get("total_scratched", 0)) >= 1),
    ("银屑亮晶晶爪印", lambda stats: int(stats.get("total_scratched", 0)) >= 10),
    ("胖猫柜台熟客印", lambda stats: int(stats.get("total_scratched", 0)) >= 100),
    ("刮台小旋风印", lambda stats: int(stats.get("total_scratched", 0)) >= 1000),
    (
        "单片眼镜裂了一角印",
        lambda stats: int(
            (stats.get("outcome_counts") or {}).get("jackpot", 0)
        ) >= 1,
    ),
    (
        "一片雪白也不哭印",
        lambda stats: int(stats.get("longest_blank_streak", 0)) >= 10,
    ),
)


def _draw_scratch_card() -> dict:
    prizes, prize_types, prize_values, prize_weights = zip(
        *SCRATCH_CARD_PRIZE_POOL
    )

    # 4. 抽奖
    chosen_index = random.choices(
        range(len(prizes)), weights=prize_weights, k=1
    )[0]
    base_text = prizes[chosen_index]
    result_type = prize_types[chosen_index]
    base_value = prize_values[chosen_index]
    
    # 动态处理随机范围与文本替换
    if isinstance(base_value, tuple):
        result_value = random.randint(base_value[0], base_value[1])
        result_text = base_text.format(val=result_value)
    else:
        result_value = base_value
        result_text = base_text
    return {
        "result_type": result_type,
        "result_value": result_value,
        "result_text": result_text,
        "outcome": SCRATCH_CARD_OUTCOMES[chosen_index],
    }


def _draw_scratch_cards(quantity: int) -> list[dict]:
    return [_draw_scratch_card() for _ in range(quantity)]


def _scratch_rewards(results: list[dict]) -> tuple[int, dict, int]:
    fish_reward = sum(
        int(result["result_value"])
        for result in results
        if result["result_type"] == "fish"
    )
    item_rewards = Counter(
        str(result["result_value"])
        for result in results
        if result["result_type"] == "item"
    )
    biggest_fish_prize = max(
        (
            int(result["result_value"])
            for result in results
            if result["result_type"] == "fish"
        ),
        default=0,
    )
    return fish_reward, dict(item_rewards), biggest_fish_prize


def _unlocked_scratch_stamps(stats: dict) -> list[str]:
    return [
        stamp_name
        for stamp_name, is_unlocked in SCRATCH_LEDGER_STAMPS
        if is_unlocked(stats)
    ]


def _new_scratch_stamp_text(stats_before: dict, stats_after: dict) -> str:
    old_stamps = set(_unlocked_scratch_stamps(stats_before))
    new_stamps = [
        stamp
        for stamp in _unlocked_scratch_stamps(stats_after)
        if stamp not in old_stamps
    ]
    if not new_stamps:
        return ""
    stamp_lines = "\n".join(f"🐾【{stamp}】" for stamp in new_stamps)
    return (
        "\n\n（胖猫老板很不情愿地翻开厚账本，啪嗒、啪嗒盖下新印章。）\n"
        f"{stamp_lines}\n"
        "年年立刻把小票抢过来抱好：“这是我们刮出来的，才不给他收回去呢！”"
    )


def _scratch_story(stats: dict) -> str:
    total = int(stats.get("total_scratched", 0))
    if total >= 500:
        return (
            "夜深以后，柜台背面的旧油墨在月光下浮出一道很淡的猫爪纹。\n"
            "年年盯了很久，耳朵轻轻垂下：“这个爪印……闻起来像很久以前的雨。算啦，今天先不追问那个胖家伙。”"
        )
    if total >= 200:
        return (
            "收摊时，年年从木柜缝里捡到一片带着海风气味的旧票角。\n"
            "胖猫老板扶了扶单片眼镜，只说那是从很远的港口漂来的。年年把票角夹进账本，没有继续逼问。"
        )
    if total >= 50:
        return (
            "下雨的傍晚，胖猫老板以为没人看见，偷偷把一小碟鱼干推到年年面前。\n"
            "“这、这是封口费！”他嘴硬得胡子都翘了。年年吃完才想起来应该生气。"
        )
    if total >= 1:
        return (
            "木牌后传来算盘声。戴单片眼镜的胖猫老板笑得胡子直抖，年年则悄悄拉住你的袖口：\n"
            "“先说好，只许拿闲下来的小鱼干玩。别被那张胖脸骗得连晚饭都押进去，听见没有？”"
        )
    return ""


def _parse_scratch_request(
    arg_text: str, *, allow_all: bool
) -> tuple[int | None, str]:
    quantity = None
    style = "普通"
    for token in arg_text.split():
        if allow_all and token == "全部":
            if quantity is not None:
                raise ValueError("duplicate quantity")
            quantity = -1
        elif token in SCRATCH_STYLE_ALIASES:
            style = SCRATCH_STYLE_ALIASES[token]
        else:
            try:
                parsed = int(token)
            except ValueError as error:
                raise ValueError("unknown scratch argument") from error
            if quantity is not None:
                raise ValueError("duplicate quantity")
            quantity = parsed
    return quantity, style


def _validate_scratch_quantity(quantity: int) -> None:
    if quantity <= 0:
        raise ValueError("non-positive quantity")
    if quantity > MAX_SCRATCH_CARD_BATCH:
        raise OverflowError


def _settle_scratch_results(
    user_id: str,
    results: list[dict],
    *,
    cards_bought: int,
    style: str,
) -> dict:
    fish_reward, item_rewards, biggest_fish_prize = _scratch_rewards(results)
    return settle_scratch_card_operation(
        user_id,
        card_item=SCRATCH_CARD_ITEM,
        cards_bought=cards_bought,
        cards_scratched=len(results),
        price_per_card=SCRATCH_CARD_PRICE,
        fish_reward=fish_reward,
        item_rewards=item_rewards,
        outcome_sequence=[result["outcome"] for result in results],
        biggest_fish_prize=biggest_fish_prize,
        scratch_style=style,
    )


def _record_scratch_assets(results: list[dict], *, cards_bought: int) -> None:
    if cards_bought:
        produce_item(SCRATCH_CARD_ITEM, cards_bought)
        consume_item("小鱼干", cards_bought * SCRATCH_CARD_PRICE)
    if results:
        consume_item(SCRATCH_CARD_ITEM, len(results))
    fish_reward, item_rewards, _ = _scratch_rewards(results)
    if fish_reward:
        produce_item("小鱼干", fish_reward)
    for item_name, quantity in item_rewards.items():
        produce_item(item_name, quantity)


def _batch_scratch_response(
    results: list[dict],
    settlement: dict,
    *,
    style: str,
    bought_now: bool,
) -> str:
    quantity = len(results)
    fish_reward, item_rewards, biggest_fish_prize = _scratch_rewards(results)
    outcome_counts = Counter(result["outcome"] for result in results)
    lines = [
        SCRATCH_STYLE_OPENINGS[style],
        "",
        f"（银屑落定，年年把 {quantity} 张票一张张压平，开始念胖猫老板的小票。）",
    ]
    if quantity <= 10:
        lines.append("")
        lines.extend(
            f"{index:02d}｜【{result['result_text']}】"
            for index, result in enumerate(results, start=1)
        )
    else:
        fish_ticket_count = sum(
            count
            for outcome, count in outcome_counts.items()
            if outcome in {
                "jackpot", "large_fish", "lucky_fish",
                "small_fish", "tiny_fish",
            }
        )
        lines.append("")
        if fish_ticket_count:
            lines.append(
                f"🐟 露出小鱼干字样的票：{fish_ticket_count} 张，共 {fish_reward} 条"
            )
        if outcome_counts["nothing"]:
            lines.append(
                f"☁️ 被胖猫老板笑眯眯收走的白票：{outcome_counts['nothing']} 张"
            )
        for item_name, quantity_won in item_rewards.items():
            lines.append(f"🎁 【{item_name}】：{quantity_won} 份")

    if biggest_fish_prize:
        lines.append(f"\n年年扒拉着最大的一堆数了数：单张最多亮出了 {biggest_fish_prize} 条！")
    if fish_reward:
        lines.append(f"她又把所有鱼干拢进钱袋：这一轮一共拿回 {fish_reward} 条。")
    else:
        lines.append("年年把空空的钱袋倒过来抖了抖，一条小鱼干也没有掉出来。")
    if bought_now:
        lines.append(
            f"胖猫老板敲了敲算盘：刚才买票花掉 {settlement['purchase_cost']} 条。"
        )
    lines.append(f"你的小钱袋里现在还有 {settlement['fish_count']} 条小鱼干。")

    if "一坨不明烧焦物" in item_rewards:
        lines.append("年年捏着鼻子把焦黑奖品包好：“这东西虽然臭，万博士那边说不定认得它，先别乱扔啦。”")
    if "年年的“安慰奖”" in item_rewards:
        lines.append("年年把纸条抚平，小声嘀咕：“这个可以留着做东西，也可以拿去分解……才不是我舍不得你扔。”")
    if "一张写着“笨蛋”的便利贴" in item_rewards:
        lines.append("年年飞快把便利贴贴到你额头上：“噗……不喜欢就拿去分解，反正已经盖章生效啦！”")

    lines.append(
        _new_scratch_stamp_text(
            settlement["stats_before"], settlement["stats"]
        )
    )
    return "\n".join(lines).rstrip()


scratch_shop_matcher = on_command(
    "刮刮乐商店",
    aliases={"胖猫刮刮铺", "胖猫彩票店"},
    priority=5,
    block=True,
)


@scratch_shop_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    owned = user.get("inventory", []).count(SCRATCH_CARD_ITEM)
    await matcher.finish(
        "🐾 胖猫老板的刮刮铺\n"
        "┈┈┈┈┈┈┈┈\n"
        "（一只戴单片眼镜的胖猫从木柜后探出脑袋，笑眯眯地把一叠银闪闪的小纸片推了过来。）\n"
        f"“童叟无欺，一张只收 {SCRATCH_CARD_PRICE} 条小鱼干！十张、百张都卖——不过本店概不讲价，喵呵呵。”\n\n"
        "年年凑近闻了闻，立刻警惕地炸起尾巴：\n"
        "“大多数闻起来只有油墨味……很偶尔、很偶尔才有一大堆小鱼干的香气。买多少都要自己想清楚哦！”\n\n"
        f"（年年翻开背包数了数：你现在有 {owned} 张。）\n"
        "▶「/购买刮刮乐 数量」带回背包\n"
        "▶「/现买现刮 数量 [刮法]」当场开完\n"
        "▶「/刮刮乐 数量/全部 [刮法]」批量刮开\n"
        "▶「/刮刮账本」看看胖猫留下的小票\n\n"
        "可以试试：普通、猫爪、闭眼、年年代刮\n"
        "（刮法只是仪式，年年再怎么吹气，也不能让胖猫老板变大方。）"
    )


buy_scratch_card_matcher = on_command(
    "购买刮刮乐",
    aliases={"买刮刮乐", "胖猫买票"},
    priority=5,
    block=True,
)


@buy_scratch_card_matcher.handle()
@log_item_stats
async def _(
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    arg_text = args.extract_plain_text().strip()
    try:
        quantity, _ = _parse_scratch_request(arg_text, allow_all=False)
        if quantity is None:
            raise ValueError("missing quantity")
        _validate_scratch_quantity(quantity)
    except OverflowError:
        await matcher.finish(
            f"胖猫老板的算盘珠子都飞出去了：“一口气最多点 {MAX_SCRATCH_CARD_BATCH} 张！再多就分几次搬，柜台要塌啦！”"
        )
    except ValueError:
        await matcher.finish(
            "年年按住胖猫老板的算盘：“要买几张就说清楚啦，比如「/购买刮刮乐 10」或「/购买刮刮乐 100」。”"
        )

    try:
        settlement = settle_scratch_card_operation(
            user_id,
            card_item=SCRATCH_CARD_ITEM,
            cards_bought=quantity,
            cards_scratched=0,
            price_per_card=SCRATCH_CARD_PRICE,
            outcome_sequence=[],
        )
    except ValueError as error:
        if "insufficient fish balance" in str(error):
            total_cost = quantity * SCRATCH_CARD_PRICE
            await matcher.finish(
                f"（年年扒拉了一遍你的小钱袋，又把胖猫递来的票推了回去。）\n"
                f"“{quantity} 张要 {total_cost} 条小鱼干，你现在还不够。别借钱刮这个，听见没有！”"
            )
        raise
    _record_scratch_assets([], cards_bought=quantity)
    await matcher.finish(
        f"（胖猫老板啪嗒一声盖好小票，把 {quantity} 张银闪闪的刮刮乐塞进纸袋。）\n"
        f"“成交！一共 {settlement['purchase_cost']} 条小鱼干，祝客人刮得开心，喵呵呵呵——”\n\n"
        f"年年赶紧接过纸袋，小声提醒你：“背包里现在有 {settlement['inventory'].count(SCRATCH_CARD_ITEM)} 张。想一次开完就用「/刮刮乐 全部」，可不许上头哦。”\n"
        f"（你的小钱袋里还剩 {settlement['fish_count']} 条小鱼干。）"
    )


instant_scratch_matcher = on_command(
    "现买现刮",
    aliases={"胖猫试手气"},
    priority=5,
    block=True,
)


@instant_scratch_matcher.handle()
@log_item_stats
async def _(
    bot: Bot,
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    try:
        quantity, style = _parse_scratch_request(
            args.extract_plain_text().strip(), allow_all=False
        )
        if quantity is None:
            raise ValueError("missing quantity")
        _validate_scratch_quantity(quantity)
    except OverflowError:
        await matcher.finish(
            f"年年死死抱住票卷：“一次最多 {MAX_SCRATCH_CARD_BATCH} 张！胖猫老板都快被你吓成瘦猫啦，分几次来！”"
        )
    except ValueError:
        await matcher.finish(
            "“要当场刮几张、怎么刮，要讲明白哦！”\n"
            "比如「/现买现刮 10 猫爪」或「/现买现刮 100 闭眼」。"
        )

    results = _draw_scratch_cards(quantity)
    try:
        settlement = _settle_scratch_results(
            user_id, results, cards_bought=quantity, style=style
        )
    except ValueError as error:
        if "insufficient fish balance" in str(error):
            total_cost = quantity * SCRATCH_CARD_PRICE
            await matcher.finish(
                f"年年把你的钱袋护到身后：“这一摞要 {total_cost} 条，你现在不够。胖猫老板，不许打欠条！”"
            )
        raise
    _record_scratch_assets(results, cards_bought=quantity)
    if any(result["result_type"] == "nothing" for result in results):
        try:
            await grant_achievement(bot, event, user_id, "胖猫老板的微笑")
        except Exception as e:
            print(f"[成就] 触发胖猫老板的微笑失败: {e}")
    await matcher.finish(
        _batch_scratch_response(
            results, settlement, style=style, bought_now=True
        )
    )


scratch_ledger_matcher = on_command(
    "刮刮账本",
    aliases={"胖猫账本", "刮刮小票"},
    priority=5,
    block=True,
)


@scratch_ledger_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user = get_or_create_user(str(event.user_id))
    stats = dict(user.get("scratch_card_stats") or {})
    owned = user.get("inventory", []).count(SCRATCH_CARD_ITEM)
    total_bought = int(stats.get("total_bought", 0))
    total_scratched = int(stats.get("total_scratched", 0))
    total_spent = int(stats.get("total_spent", 0))
    total_fish_won = int(stats.get("total_fish_won", 0))
    biggest = int(stats.get("biggest_fish_prize", 0))
    longest_blank = int(stats.get("longest_blank_streak", 0))
    stamps = _unlocked_scratch_stamps(stats)

    if total_bought == 0 and total_scratched == 0:
        await matcher.finish(
            "（年年从胖猫老板手里抢过一本空空的小账本，翻来覆去看了两遍。）\n"
            "“一笔都没有。这样也好，至少你的晚饭钱还好好待在口袋里。”\n\n"
            "想听听木柜后面有什么动静，可以去「/刮刮乐商店」看看。"
        )

    ledger_lines = [
        "📒 胖猫老板的小票账",
        "┈┈┈┈┈┈┈┈",
        "（年年把算盘拨得噼啪响，又伸爪压住一张想被风吹走的小票。）",
        f"纸袋带回：{total_bought} 张",
        f"亲手刮开：{total_scratched} 张",
        f"背包还剩：{owned} 张",
        f"投进柜台：{total_spent} 条小鱼干",
        f"从票里拿回：{total_fish_won} 条小鱼干",
        f"只看鱼干的小计：{total_fish_won - total_spent:+d} 条",
    ]
    if biggest:
        ledger_lines.append(f"单张最鼓的钱袋：{biggest} 条")
    if longest_blank:
        ledger_lines.append(f"最长白票堆：{longest_blank} 张")
    if stamps:
        ledger_lines.append("\n🐾 已经盖在小票上的印：")
        ledger_lines.extend(f"・{stamp}" for stamp in stamps)
    story = _scratch_story(stats)
    if story:
        ledger_lines.append("\n🌙 柜台后的小插曲")
        ledger_lines.append(story)
    ledger_lines.append(
        "\n年年合上账本，认真敲了敲你的手背：“数字我替你记着。赚了可以开心，亏了就停手，不许拿下一顿小鱼干去追，知道了吗？”"
    )
    await matcher.finish("\n".join(ledger_lines))


scratch_card_matcher = on_command("刮刮乐", aliases={"刮奖"}, priority=5, block=True)
@scratch_card_matcher.handle()
@log_item_stats 
async def _(
    bot: Bot,
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_use = SCRATCH_CARD_ITEM
    inventory = user.get('inventory', [])
    available = inventory.count(item_to_use)

    try:
        quantity, style = _parse_scratch_request(
            args.extract_plain_text().strip(), allow_all=True
        )
        if quantity is None:
            quantity = 1
        elif quantity == -1:
            quantity = available
        if quantity != 0:
            _validate_scratch_quantity(quantity)
    except OverflowError:
        await matcher.finish(
            f"“太多啦！”年年扑到票山上，只露出两只耳朵，“一次最多刮 {MAX_SCRATCH_CARD_BATCH} 张，剩下的下一轮再来！”"
        )
    except ValueError:
        await matcher.finish(
            "年年举起一枚硬币：“告诉我要刮几张就好啦。”\n"
            "比如「/刮刮乐 10」「/刮刮乐 全部」；还可以在后面加上猫爪、闭眼或年年代刮。"
        )

    # 1. 检查玩家是否有刮刮乐
    if item_to_use not in inventory:
        await matcher.finish(
            "“嗯？”年年歪了歪头，“你手上没有【可疑的刮刮乐】，要怎么刮奖呢？”"
            "\n可以去「/刮刮乐商店」找那个戴单片眼镜的胖猫老板。"
        )
        return
    if quantity > available:
        await matcher.finish(
            f"（年年把纸袋倒过来数了两遍。）\n"
            f"“你想刮 {quantity} 张，可背包里只有 {available} 张呀。要么少刮一点，要么再去「/刮刮乐商店」找胖猫老板。”"
        )
        return

    # 2. 消耗刮刮乐
    if quantity == 1 and style == "普通":
        await matcher.send("你拿出一张【可疑的刮刮乐】，年年好奇地凑了过来，和你一起紧张地刮开涂层...")
        await asyncio.sleep(2.5) # 增加仪式感
    results = _draw_scratch_cards(quantity)
    try:
        settlement = _settle_scratch_results(
            user_id, results, cards_bought=0, style=style
        )
    except ValueError as error:
        if "insufficient scratch cards" in str(error):
            await matcher.finish(
                "（年年刚数好票，纸袋却忽然轻了一点。）\n"
                "“咦？数量对不上了。你再看看背包，别把同一张票递给我两次呀。”"
            )
        raise
    _record_scratch_assets(results, cards_bought=0)

    if quantity > 1 or style != "普通":
        if any(result["result_type"] == "nothing" for result in results):
            try:
                await grant_achievement(bot, event, user_id, "胖猫老板的微笑")
            except Exception as e:
                print(f"[成就] 触发胖猫老板的微笑失败: {e}")
        await matcher.finish(
            _batch_scratch_response(
                results, settlement, style=style, bought_now=False
            )
        )

    result = results[0]
    result_type = result["result_type"]
    result_value = result["result_value"]
    result_text = result["result_text"]
    final_response = f"刮开的区域露出了文字：【{result_text}】"

    # 5. 根据结果发奖
    if result_type == "fish":
        new_fish_count = settlement["fish_count"]
        final_response += f"\n年年看到后高兴地跳了起来：“哇！是小鱼干！我们发财了！”\n你现在共有 {new_fish_count} 条小鱼干。"
    elif result_type == "item":
        if result_value == "一坨不明烧焦物":
             final_response += "\n年年闻了闻，嫌弃地后退了两步：“这是什么东西啊，好臭！你这家伙，运气也太差了吧！”"
        else:
             final_response += f"\n“呜喵！是【{result_value}】！看起来是很有用的东西呢！”年年帮你把奖品放进了背包。"
    else: 
        
        
        final_response += '\n年年拍了拍你的肩膀，安慰道：“没关系没关系，那个胖猫老板一看就很小气！下次我们肯定能中大奖的！”'

    # 6. 更新数据库并结束
    final_response += _new_scratch_stamp_text(
        settlement["stats_before"], settlement["stats"]
    )

# 判定如果是谢谢惠顾，则触发成就
    if result_type == "nothing":
        try:
            await grant_achievement(bot, event, user_id, "胖猫老板的微笑")
        except Exception as e:
            print(f"[成就] 触发胖猫老板的微笑失败: {e}")

    await matcher.finish(final_response)




# ---
wrench_matcher = on_command("改造扭蛋机", aliases={"使用扳手"}, priority=5, block=True)
@wrench_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_use = "扭蛋机改造扳手"
    inventory = user.get('inventory', [])
    
    # 步骤1 - 检查玩家是否拥有“扭蛋机改造扳手”。
    if item_to_use not in inventory:
        await matcher.finish("“嗯？”年年歪了歪头，“你背包里没有【扭蛋机改造扳手】，要怎么改造扭蛋机呢？”")
        return

    # 步骤2 - 检查玩家是否已经有一个改造Buff在生效中，防止重复改造。
    if any(b.get("name") == "扭蛋机改造" for b in user.get('active_buffs', []) if isinstance(b, dict)):
        await matcher.finish("年年发现扭蛋机已经被改造过了，在效果结束前无法再次使用扳手哦！")
        return

    # 步骤3 - 解析并验证玩家输入的参数。
    arg_text = args.extract_plain_text().strip()
    parts = arg_text.split()
    
    from . import gacha # 导入 gacha 模块以使用别名

    type_list_text = []
    for type_key, type_alias in gacha.PRIZE_TYPE_ALIASES.items():
        type_list_text.append(f"    - {type_alias} (输入: {type_key})")
    valid_types_text = "\n".join(type_list_text)

    # 道具使用说明
    help_message = (
        "指令格式不正确哦！\n"
        "▶ `/改造扭蛋机 [稀有度] [类型]`\n"
        "▶ 例如，想屏蔽 R级 的 杂物，就输入：\n"
        "▶ `/改造扭蛋机 R junk`\n\n"
        "--- 可用参数 ---\n"
        "稀有度 (二选一): `R`, `SR`\n"
        "类型 (从下方选择一个对应的英文输入):\n"
        f"{valid_types_text}"
    )

    if len(parts) != 2:
        await matcher.finish(help_message)
        return
        
    shield_rarity, shield_type = parts[0].upper(), parts[1].lower()

    if shield_rarity not in ["R", "SR"]:
        await matcher.finish(help_message)
        return
        
    # 使用字典键校验内部道具类型。
    if shield_type not in gacha.PRIZE_TYPE_ALIASES.keys():
        await matcher.finish(help_message)
        return

    inventory.remove(item_to_use)
    consume_item(item_to_use, 1)

    active_buffs = user.get('active_buffs', [])
    new_buff = {
        "name": "扭蛋机改造",
        "shield_rarity": shield_rarity,
        "shield_type": shield_type,
        "uses": 10
    }
    active_buffs.append(new_buff)

    update_user_assets_hybrid(user_id, {
        'inventory': inventory, 
        'active_buffs': active_buffs
    })

    try: await grant_achievement(bot, event, user_id, "命运的暗箱操作")
    except Exception as e: print(f"成就触发失败: {e}")

    # 从别名映射中获取中文名称用于最终反馈
    shield_type_alias = gacha.PRIZE_TYPE_ALIASES.get(shield_type, shield_type) # 如果找不到别名，则显示原始代号

    # 发送成功提示。
    await matcher.finish(
        f"改造完成！【扭蛋机改造扳手】已消耗。\n"
        f"“哼哼，看我的厉害！”年年用扳手在扭蛋机上敲敲打打，一阵火花闪过。\n"
        f"在接下来的 10 次「/扭蛋」中，所有【{shield_rarity}】稀有度的【{shield_type_alias}】类型物品都不会出现啦！"
    )

from nonebot.typing import T_State
from nonebot.params import ArgPlainText
import asyncio
# ---
# 年年的私房钱盒子
# ---

private_stash_matcher = on_command("打开私房钱盒子", aliases={"开盒子"}, priority=4, block=True)

@private_stash_matcher.handle()
@log_item_stats
async def handle_open_box(event: GroupMessageEvent, matcher: Matcher, state: T_State):
    # 获取用户ID和数据。
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_to_use = "年年的私房钱盒子"
    inventory = user.get('inventory', [])

    # 步骤1 - 检查玩家是否拥有该道具。
    if item_to_use not in inventory:
        await matcher.finish("你的背包里没有【年年的私房钱盒子】哦，是不是已经被我发现并没收了？")
        return

    # 营造“偷开”的氛围。
    await matcher.send("你找到一个年年没注意的角落，鬼鬼祟祟地拿出了那个贴着封条的小盒子...")
    await asyncio.sleep(2.5)

    # 【【参照“金年年银年年”事件的状态机模式】】
    # 记录当前会话步骤，供后续回复处理器识别。
    state["step"] = "stash_box_choice"
    
    # 2. 引入“字条”机制来呈现选项，解决逻辑矛盾。
    prompt = (
        "盒子比想象中要沉，上面贴着一张字条，是年年歪歪扭扭的笔迹：\n\n"
        "╭—————————————╮\n"
        "│  哼！找到我的宝藏，算你有点本事！\n"
        "│  但别以为能轻易拿走我的小鱼干！\n"
        "│  本猫娘早就料到会有这么一天，\n"
        "│  所以给你设下了考验！快选吧！\n"
        "│\n"
        "│ 👉 回复【拿走保底】：\n"
        "│    念在你发现它的辛苦份上，\n"
        "│    拿走500条就赶紧滚蛋！\n"
        "│\n"
        "│ 👉 回复【搏一搏】：\n"
        "│    想挑战本猫娘的命运？\n"
        "│    那就来赌一把（0-5000）！\n"
        "│    但后果自负哦！笨蛋！\n"
        "╰—————————————╯\n\n"
        "（你感觉到背后凉飕飕的，似乎得在被发现前快点做决定...）"
    )
    # 3. 发送提问，并通过 return 退出 handle，等待 receive 处理器捕获用户的下一次输入。
    await matcher.send(prompt)
    return


@private_stash_matcher.receive()
async def handle_box_choice(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    # 获取用户的回复和当前步骤。
    user_choice = event.get_plaintext().strip()
    step = state.get("step")
    user_id = str(event.user_id)

    # 只处理私房钱盒子选择步骤的回复。
    if step == "stash_box_choice":
        user = get_or_create_user(user_id)
        item_to_use = "年年的私房钱盒子"
        
        fish_gain = 0
        outcome_type = ""

        if "拿走保底" in user_choice:
            fish_gain = random.randint(450, 550)  # 均值保持 500
            outcome_type = "guarantee"
        elif "搏一搏" in user_choice:
            # 奖池改为区间元组：奇迹、大奖、小赚、大亏、血本无归 (通过(0,2)实现个位数离散分布)
            prize_pool = [(4500, 5500), (2000, 3000), (600, 1000), (100, 300), (0, 2)] 
            weights =    [1,    10,   89,  500, 400] # 对应的权重 (总和为1000, 对应0.1%, 1.0%, 8.9%, 50%, 40%)
            
            # 从奖池中根据权重随机抽取一个区间，并生成区间内的随机数
            chosen_range = random.choices(prize_pool, weights=weights, k=1)[0]
            fish_gain = random.randint(chosen_range[0], chosen_range[1])
            
            # 根据新的区间下限，重新定义结果判断阈值，并对0条与1条进行精确拦截
            if fish_gain >= 2000: outcome_type = "jackpot" # 匹配“我的小鱼干！！！！” (包含 4500-5500 和 2000-3000)
            elif fish_gain >= 600: outcome_type = "win"    # 匹配“虽然被你赚到了” (包含 600-1000)
            elif fish_gain == 0: outcome_type = "zero"     # 鱼干为 0 时使用对应台词
            elif fish_gain == 1: outcome_type = "fail"     # 消耗为 1 条小鱼干时使用失败提示。
            else: outcome_type = "lose"                 # 匹配“这就是贪心的下场” (包含 2 以及 100-300)
        else:
            # 如果输入无效，使用 reject 重新提问，会话不会中断。
            await matcher.reject("字条上好像没写这个选项...快重新选一个，在被发现之前！")
            return

        # 在确认了玩家的有效选择后，才执行道具消耗和数据更新。
        inventory = user.get('inventory', [])
        
        # 再次检查玩家是否还拥有盒子，防止在等待期间被偷走
        if item_to_use not in inventory:
            await matcher.finish("（你正要做出选择，却发现盒子已经神秘地消失了...）")
            return
        # 检查结束

        # 在确认了玩家的有效选择后，才执行道具消耗和数据更新。
        inventory = user.get('inventory', [])
        if item_to_use in inventory:
            inventory.remove(item_to_use)
            consume_item(item_to_use, 1)
        
        produce_item("小鱼干", fish_gain)
        new_fish_count = user['fish_count'] + fish_gain
        
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,
            'fish_count': new_fish_count
        })

        if outcome_type == "jackpot":
            try:
                await grant_achievement(bot, event, user_id, "猫神财运大溃败")
            except Exception as e:
                print(f"[成就] 触发猫神财运大溃败失败: {e}")
        
        await matcher.send(f"你迅速地做出了决定，从盒子里拿走了【{fish_gain}】条小鱼干！\n正当你准备把空盒子藏起来时...")
        await asyncio.sleep(3)

        final_response = ""
        # 根据结果触发年年不同的反应。
        if outcome_type == "guarantee":
            final_response = (
                "“是你！！！”\n年年不知从哪里窜了出来，一把抢过你手里的空盒子！\n"
                "她检查了一下，狐疑地看着你：“嗯？里面的封印没被完全破坏...你只拿了500条？”\n"
                "“哼，算你还有点良心，没有贪得无厌。这次就先放过你，下不为例！”"
            )
        elif outcome_type == "jackpot":
            final_response = (
                "“我的小鱼干！！！！”\n伴随着一声凄厉的惨叫，年年像一道金色闪电般冲到你面前！\n"
                "“你这个贪得无厌的强盗！竟然真的敢挑战我的命运！你、你给我吐出来！！”\n（年年看起来真的生气了，但看着你口袋里沉甸甸的小鱼干，她也无可奈何。）"
            )
        elif outcome_type == "win":
            final_response = (
                "“我就知道是你动了我的盒子！”\n年年气冲冲地跑了过来，但看到你手里的鱼干数量后，又愣了一下。\n"
                "“呜...虽然被你赚到了，但我还是好心疼...”她鼓起了脸颊，“哼，这些就先寄存在你那里好了！记得要用来给我买更多好吃的！”"
            )
        elif outcome_type == "lose":
            final_response = (
                "“抓住你了！鬼鬼祟祟的家伙！”\n年年得意地跳到你面前，看到了你手里那几条小鱼干后，瞬间幸灾乐祸起来。\n"
                "“哼哼，看到了吧！这就是贪心的下场！才这么点，还不如拿保底呢，笨蛋！让你不听我的劝告！”"
            )
        elif outcome_type == "fail":
            final_response = (
                "“哈哈哈哈！我抓到你了！”\n年年神气地出现在你面前，当她看到你手里那孤零零的1条小鱼干时，笑得在地上直打滚。\n"
                "“噗...就1条！你看看你！这就是挑战本猫娘财运的后果！活该！笑、笑得我肚子都疼了！”"
            )
        elif outcome_type == "zero":
            final_response = (
                "“哇啊哈哈哈哈！不行了笑死我了喵！”\n年年指着你空空如也的双手，笑得直拍地板，尾巴疯狂摇晃！\n"
                "“0条！竟然是0条！你这已经不是手气差的程度了，你这是被霉运之神开光了吧！\n"
                "连低保都不要非要搏一搏，结果输得精光，真是有够笨的笨蛋！”"
            )

        # 使用 matcher.finish() 结束本次会话。
        await matcher.finish(final_response + f"\n\n（你现在共有 {new_fish_count} 条小鱼干。）")


# ---
# 刷新碎片商店（消耗「星轨刷新券」）
# ---
refresh_shard_shop_matcher = on_command("刷新碎片商店", aliases={"刷新商店"}, priority=5, block=True)

@refresh_shard_shop_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])
    item_name = "星轨刷新券"

    if item_name not in inventory:
        await matcher.finish(
            "（年年歪着头，用爪子戳了戳你的口袋）\n"
            "“喂，你没有【星轨刷新券】就想让我动扭蛋机的货架？这可是我用星星能量才换来的特权，没有它我可不敢乱碰，万一扭蛋机生气了，把我们的碎片都吞了怎么办！”"
        )
        return

    inventory.remove(item_name)
    consume_item(item_name, 1)

    update_user_assets_hybrid(user_id, {'inventory': inventory})

# 刷新商店耗材落盘后，触发扭蛋机终结者成就
    try:
        await grant_achievement(bot, event, user_id, "扭蛋机终结者")
    except Exception as e:
        print(f"[成就防崩溃] 触发扭蛋机终结者成就失败: {e}")

    new_stock = force_refresh_shard_shop_stock()

    if not new_stock:
        await matcher.finish(
            "（年年尴尬地挠了挠头，耳朵耷拉下来）\n"
            "“呜…刷新是刷新了，但扭蛋机好像把好货都藏到异次元去了，现在货架上空空如也……也许它觉得我们最近碎片太多了，想让我们冷静一下？”"
        )
        return

    shop_list = []
    for item in new_stock:
        rarity = ""
        for i, v in enumerate(prize_values):
            if v == item:
                rarity = prize_rarity[i]
                break
        cost = WEEKLY_SHOP_COST.get(rarity, 999)
        shop_list.append(f"  - 【{item}】({rarity}) —— {cost} 碎片")

    shop_text = "\n".join(shop_list)
    response = (
        "（年年把刷新券往扭蛋机里一塞，机器“嗡”地一声，货架上的商品像被星光洗过一样全换了！）\n"
        "“哼哼，本猫娘出手，果然不同凡响！快看看这次刷出来什么好东西——\n"
        "--------------------\n"
        f"{shop_text}\n"
        "--------------------\n"
        "“看中了就赶紧用「/碎片兑换 [物品名]」拿走，不然等扭蛋机反悔了，这些宝贝又要溜走啦！”"
    )
    await matcher.finish(response)



# ---
# 查看记忆碎片指令
# ---
view_memories_matcher = on_command("查看记忆碎片", aliases={"我的记忆", "记忆碎片"}, priority=5, block=True)
@view_memories_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    """
    处理用户查看已收集记忆碎片的请求。
    """
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    unlocked_memories = user.get('unlocked_memories', [])

    # 1. 检查用户是否收集过任何碎片
    if not unlocked_memories:
        await matcher.finish("你还没有收集到任何记忆片段哦，快去使用【梦境稳定剂】来找回年年失落的过去吧！")
        return

# 只要成功打开过一次记忆界面，就给成就
    try:
        await grant_achievement(bot, event, user_id, "拼凑的过去")
    except Exception as e:
        print(f"[成就防崩溃] 触发拼凑的过去成就失败: {e}")

    # 2. 对记忆ID进行排序，以确保按顺序显示
    unlocked_memories.sort()

    # 3. 构建合并转发消息
    def create_node(content: str) -> dict:
        """一个创建合并转发消息节点的辅助函数"""
        return {
            "type": "node",
            "data": {
                "name": "年年的记忆回响", # 使用一个更具沉浸感的发送者名称
                "uin": bot.self_id,
                "content": content,
            },
        }

    forward_nodes = []
    
    # a. 创建标题，并显示收集进度
    total_memories = len(MEMORY_FRAGMENTS)
    title_text = f"你小心翼翼地整理着收集到的记忆碎片，年年的过去正一点点变得清晰...\n(当前进度: {len(unlocked_memories)} / {total_memories})"
    forward_nodes.append(create_node(title_text))

    # b. 遍历已解锁的ID，从字典中获取内容并创建节点
    for mem_id in unlocked_memories:
        # 如果ID存在于字典中，则获取内容；否则显示一条错误提示
        memory_content = MEMORY_FRAGMENTS.get(mem_id, "【一个无法读取的、损坏的记忆片段...】")
        forward_nodes.append(create_node(memory_content))

    # 4. 发送消息，并提供降级方案
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        print(f"发送记忆碎片合并转发消息失败: {e}，将降级为普通消息发送。")
        await matcher.send("呜...年年想把记忆打包发给你，但是失败了...只好这样发给你啦！")
        # 将所有节点内容拼接成长文本
        fallback_text = "\n\n".join([node['data']['content'] for node in forward_nodes])
        await bot.send(event, fallback_text)


# 双重奇迹唤醒系统

# 定义两种唤醒道具和对应的密语
WAKE_UP_METHODS = {
    "以羁绊为引，回应我的呼唤！": {
        "item": "羁绊共鸣器",
        "break_chance": 1.0,
        "pre_text": "（你将【羁绊共鸣器】握在手中，集中精神念出了那句密语。共鸣器发出了温暖而柔和的光芒，仿佛与你的心跳达成了同步...）",
        "post_text": "“呜喵...？”\n年年迷迷糊糊地睁开了眼睛，睡眼惺忪地看着你，她下意识地伸出小手，抓住了你的衣角。\n“...是你呀...我好像做了个很长很长的、关于白色房间的梦...但是，我听到了你的声音，感觉好温暖，就把我拉回来了。”\n\n（羁绊的力量唤醒了年年！她现在可以陪你玩啦！）"
    },
    "无论你在哪里，我都记得你。": {
        "item": "一枚勿忘我",
        "break_chance": 0.30,
        "pre_text": "（你将那朵【一枚勿忘我】捧在手心，它散发出柔和而悲伤的微光。你闭上眼睛，轻声念出了那句约定...）",
        "post_text": "“......”\n床上的年年眼睫毛轻轻颤动了一下，发出一声带着哭腔的梦呓。\n花瓣在你手中化作无数光点，飞入她的梦境。过了一会儿，她缓缓睁开眼睛，眼神里满是依赖和安心。\n“我闻到了...花的味道...好熟悉...”她小声地说，“我好像做了个很长、很孤单的梦...我以为...我被忘记了...”\n“但是，有光把我带回来了...谢谢你，还记得我。”\n\n（你的约定穿过了梦境，将年年唤醒。她现在可以陪你玩啦！）"
    }
}
# 自定义规则：仅在年年睡觉时激活本监听器
async def _is_sleeping(state: T_State) -> bool:
    return bot_state.get("is_sleeping", False)

# 创建一个高优先级的消息监听器
wake_up_matcher = on_message(rule=Rule(_is_sleeping), priority=1, block=False)

@wake_up_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    message_text = event.get_plaintext().strip()

    # 检查密语是否匹配已配置的唤醒方式。
    if message_text in WAKE_UP_METHODS:
        method = WAKE_UP_METHODS[message_text]
        wake_up_item = method["item"]
        
        user = get_or_create_user(user_id)
        inventory = user.get('inventory', [])

        # 2. 检查玩家是否持有对应的唤醒道具
        if wake_up_item in inventory:
            matcher.stop_propagation()

            # 3. 在同一个 SQLite 事务中校验睡眠状态、结算道具耐久并完成唤醒。
            break_chance = float(method.get("break_chance", 1.0))
            should_break = random.random() < break_chance
            try:
                wake_result = settle_wake_up(
                    user_id, wake_up_item, break_item=should_break,
                )
            except ValueError:
                # 另一条并发消息可能已经先完成唤醒，不能再次损坏道具。
                return
            refresh_bot_state_cache()

# 数据库更新后触发唤醒成就
            try:
                await grant_achievement(bot, event, user_id, "穿越梦境的呼唤")
            except Exception as e:
                print(f"[成就防崩溃] 触发穿越梦境的呼唤成就失败: {e}")

            # 6. 发送对应道具的专属唤醒剧情
            await matcher.send(method["pre_text"])
            await asyncio.sleep(3)
            post_text = method["post_text"]
            if wake_up_item == "一枚勿忘我" and wake_result["item_broken"]:
                post_text += "\n\n（承受梦境力量的勿忘我耗尽了最后的光芒，在你掌心悄然消散了。）"
            await matcher.send(post_text)


# ---
# 年年的秘密日记指令
# ---
diary_matcher = on_command("偷看日记", aliases={"查看日记"}, priority=5, block=True)
@diary_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    item_name = "年年的秘密日记本钥匙"

    if item_name not in inventory:
        await matcher.finish("“嗯？”年年疑惑地歪了歪头，“你没有钥匙，怎么打开我的日记本呢？”")
        return

    # 消耗钥匙并给予奖励
    inventory.remove(item_name)
    favorability_gain = 30 # 大量好感度奖励
    new_favor = user.get('favorability', 0) + favorability_gain
    
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'favorability': new_favor
    })

    # 日记内容
    # 使用合并转发消息来发送，避免刷屏，体验更好
    diary_entries = [
        "X月X日 晴\n今天也是和平的一天！那个笨蛋（划掉）铲屎官给我买了新的小鱼干，是鲣鱼口味的！超—级—好吃！我决定了，今天一整天都允许他摸我的肚子！...就一下下！",
        "X月X日 雨\n下雨天，心情都变得湿漉漉的...好无聊啊。他好像看出了我的不开心，陪我玩了一下午的毛线球。虽然我假装很不耐烦，但...其实还挺开心的。哼，我才不会告诉他呢。",
        "X月X日 阴\n我又做了那个梦...梦里，我好像不是一只猫。周围都是冰冷的、发着光的墙壁，还有一个听不清在说什么的声音，一直在喊一个...我不认识的名字。醒来的时候，感觉心里空空的，好奇怪。",
        "X月X日 晴\n今天天气真好！最适合在阳台上晒太阳了！暖洋洋的，感觉全身的骨头都变软了。他给我拍照的时候，我偷偷摆了最可爱的姿势！他一定会把照片好好存起来的吧？",
        "X月X日 多云\n今天看到他和其他人聊得很开心的样子...不知道为什么，心里有点酸酸的。本猫娘才是他最好的伙伴，对吧？一定是！下次他再跟别人说话，我就要跳到他怀里，宣布主权！",
        "X.月X.日 雷\n打雷了，好可怕！我立刻钻进了他的被窝里，虽然身体还在发抖，但闻到他身上的味道，就感觉安心了很多。他一定没有发现我在发抖吧...我可是威风凛凛的猫神大人！",
        "X月X日 ?\n那个梦...又来了。这次我好像看清了那个声音的主人，他穿着白色的衣服，戴着眼镜，表情...看起来很悲伤。他说：“实验...失败了...但是...你一定要‘活下去’...” ‘活下去’...是什么意思呢？我现在，不是活得好好的吗？有吃有喝，还有个笨蛋陪着。",
        "X月X日 晴\n不想了！不想那些奇怪的梦了！今天的小鱼干也很好吃！他也很可爱！这就够了！\n（日记的最后一页，用歪歪扭扭的字写着：‘最喜欢你了，笨蛋。’）"
    ]

    # 构建并发送消息
    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年的日记",
                "uin": bot.self_id,
                "content": content,
            },
        }
    
    forward_nodes = [create_node(entry) for entry in diary_entries]

    await matcher.send("（你趁年年不注意，偷偷拿出了那把钥匙，轻轻打开了她床头那个带锁的、毛茸茸的日记本...）")
    await asyncio.sleep(2)
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
        await asyncio.sleep(1)

        await grant_achievement(bot, event, user_id, "少女的秘密")

        await matcher.send(f"“你、你这家伙！竟然偷看我的日记！”\n（年年不知何时出现在你身后，满脸通红，但看到你看完后温柔的眼神，她又小声说：）\n“......哼，看、看都看了，你可要对我负责啊...”\n\n（你感觉和年年的关系更近了一步，好感度大幅提升了 {favorability_gain} 点！）")
    except Exception as e:
        print(f"发送日记合并转发消息失败: {e}，将降级为普通消息发送。")
        await matcher.finish("（年年的日记本似乎有神秘的力量保护，无法在这里展开...）")


from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment, Message
from nonebot.params import CommandArg
from nonebot.matcher import Matcher
import time # 【补漏】龙之力过期时间的判定强依赖此模块

from common.data_manager import get_or_create_user, update_user_assets_hybrid, consume_item
from common.config import bot_state

# 智慧果实功能：吃下果实学习技能
eat_wisdom_fruit_matcher = on_command("吃下智慧果实", priority=5, block=True)

@eat_wisdom_fruit_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])

    if "智慧果实" not in inventory:
        await matcher.finish("年年翻遍了你的背包：“你包里根本没有【智慧果实】呀，想骗我吃空气吗？”")
        return

    learned_skills = user_data.get('learned_skills', [])
    if "洞悉之眼" in learned_skills:
        await matcher.finish("年年戳了戳你的手背：“那个果子的味道我已经记住啦，【洞悉之眼】我也学会了，再吃肚皮就要撑破了！”")
        return

    # 消耗果实
    inventory.remove("智慧果实")
    consume_item("智慧果实", 1)
    
    # 记录新技能
    learned_skills.append("洞悉之眼")

    # 持久化写入数据库
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,
        'learned_skills': learned_skills
    })

    response = (
        "你拿出一颗散发着微光的【智慧果实】，“啊——”地一声喂进了年年嘴里。\n"
        "“吧唧吧唧...哇呜，好神奇的味道，感觉脑袋里多了一些奇妙的知识！”\n"
        "年年的眼眸闪过一丝睿智的光芒，尾巴得意地摇了摇。\n"
        "“哼哼，现在本猫娘可是能看穿鱼塘水底的秘密了哦！想知道某条鱼上钩的概率，就用「/探测鱼率 [鱼名]」来问我吧！”\n\n"
        "（年年吃下果实，学会了新技能：【洞悉之眼】！）"
    )
    await matcher.finish(MessageSegment.at(user_id) + "\n" + response)


# 技能实装：洞悉之眼 (探测单种鱼概率)
check_fish_prob_matcher = on_command("探测鱼率", priority=5, block=True)

@check_fish_prob_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    learned_skills = user_data.get('learned_skills', [])

    if "洞悉之眼" not in learned_skills:
        await matcher.finish("年年茫然地看着水面：“呜...水底下黑乎乎的，我什么都看不出来呀。也许你需要喂我吃一颗【智慧果实】？”")
        return

    target_fish = args.extract_plain_text().strip()
    if not target_fish:
        await matcher.finish("年年双手叉腰：“你想让我看哪种鱼呀？快告诉我名字！格式是「/探测鱼率 [鱼名]」哦。”")
        return

    # 【同级相对导入】：确保所有需要的环境参数和鱼池列表全量导入，包含 max_weights 用于龙之力
    from .fishing import (
        fishes, prices, weights, max_weights, FISH_RARITY_LABELS, TOP_SECRET_BAITS,
        calculate_current_weights, _apply_passive_fishing_buffs, get_time_period
    )
    from .gardening import NEW_FISHING_ITEM

    if target_fish not in fishes:
        await matcher.finish(f"年年仔细盯了半天水面，摇了摇头：“我的知识库里没有叫【{target_fish}】的鱼哦，你是不是记错名字啦？”")
        return

    # 1. 抓取当前所有环境状态参数
    mood = bot_state.get("current_mood")
    active_event = bot_state.get('active_event')
    
    if active_event and time.time() >= active_event.get('end_time', float('inf')):
        active_event = None
        
    is_divine_punishment = active_event and active_event.get('name') in ["神罚降临", "深渊污染"]
    time_period = get_time_period()
    
    # 2. 计算基础权重和被动权重 (完全复用源逻辑)
    
    # 2. 计算基础权重和被动权重 (完全复用源逻辑)
    base_weights = calculate_current_weights(weights, fishes, prices, mood, is_divine_punishment, time_period, active_event)
    final_weights = _apply_passive_fishing_buffs(list(base_weights), user_data)
    
    # 计算计次增益，包含龙之力。
    active_buffs = user_data.get('active_buffs', [])
    is_fish_king_bread_active = False
    
    for buff in active_buffs:
        if isinstance(buff, dict):
            buff_name = buff.get("name")
            if buff_name == "鱼塘清洁工":
                for i, f_name in enumerate(fishes):
                    if f_name in ["破靴子", "水草", "破渔网"]:
                        final_weights[i] *= 0.1
            elif buff_name == NEW_FISHING_ITEM: 
                for i, price in enumerate(prices):
                    if price > 35:
                        final_weights[i] *= 1.2
            elif buff_name == "鱼王面包":
                is_fish_king_bread_active = True
                for i, f_name in enumerate(fishes):
                    if f_name in ["破靴子", "水草", "破渔网"]:
                        final_weights[i] = 0
                for i, price in enumerate(prices):
                    if price >= 35:
                        final_weights[i] *= 3
            elif buff_name == "怀旧渔网之忆":
                for i, f_name in enumerate(fishes):
                    if f_name in ["破靴子", "水草", "破渔网", "一小撮奇怪的沙子", "小杂鱼"]:
                        final_weights[i] *= 20.5
            elif buff_name == "龙之力": # 【已补全】龙之力精准判定
                expire_time = buff.get("expires_at", buff.get("timestamp", 0) + buff.get("duration", 0))
                if time.time() < expire_time:
                    bonus_multiplier = buff.get("fishing_bonus", 1.3)
                    for i, f_name in enumerate(fishes):
                        if max_weights[i] > 5.0 and prices[i] > 0:
                            final_weights[i] *= bonus_multiplier

    if is_fish_king_bread_active:
        if "一小撮奇怪的沙子" in fishes and "小杂鱼" in fishes:
            sand_idx = fishes.index("一小撮奇怪的沙子")
            trash_idx = fishes.index("小杂鱼")
            final_weights[trash_idx] += final_weights[sand_idx]
            final_weights[sand_idx] = 0

    # 4. 主动鱼饵优先级判定 (完全复刻 fishing_matcher 的严格互斥消耗顺序)
    has_catgod = any(isinstance(b, dict) and b.get("name") == "猫神渔凭" for b in active_buffs)
    has_lucky = any(isinstance(b, dict) and b.get("name") == "幸运鱼饵" for b in active_buffs)
    inventory = user_data.get('inventory', [])
    
    use_top_secret = None
    for secret_bait in TOP_SECRET_BAITS.keys():
        if secret_bait in inventory:
            use_top_secret = secret_bait
            break
            
    has_advanced = "高级鱼饵" in inventory

    if has_catgod:
        # 猫神渔凭逻辑 (最高优先级)
        for i, f_name in enumerate(fishes):
            rarity = FISH_RARITY_LABELS.get(f_name, "常见")
            if rarity in ["垃圾", "常见", "不常见"]:
                final_weights[i] = 0
            elif prices[i] > 25 or rarity in ["特殊", "传说"]:
                final_weights[i] *= 10
    elif has_lucky:
        # 幸运鱼饵逻辑
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网"]:
                final_weights[i] *= 0.05
            elif prices[i] > 30:
                final_weights[i] *= 5
    elif use_top_secret:
        # 绝密鱼饵动态倍率逻辑
        targets = TOP_SECRET_BAITS[use_top_secret]["targets"]
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网", "一小撮奇怪的沙子"]:
                final_weights[i] = 0
            elif f_name not in targets:
                final_weights[i] *= 0.5 
                
        target_weight_sum = sum(final_weights[i] for i, f_name in enumerate(fishes) if f_name in targets)
        other_weight_sum = sum(final_weights[i] for i, f_name in enumerate(fishes) if f_name not in targets)
        
        if target_weight_sum > 0 and other_weight_sum > 0:
            base_target_prob = 0.55
            current_prob = target_weight_sum / (target_weight_sum + other_weight_sum)
            final_target_prob = max(base_target_prob, min(0.85, current_prob + 0.40))
            target_weight_sum_new = (final_target_prob * other_weight_sum) / (1.0 - final_target_prob)
            dynamic_multiplier = target_weight_sum_new / target_weight_sum
            for i, f_name in enumerate(fishes):
                if f_name in targets:
                    final_weights[i] *= dynamic_multiplier
    elif has_advanced:
        # 高级鱼饵逻辑
        for i, f_name in enumerate(fishes):
            if f_name in ["破靴子", "水草", "破渔网"]:
                final_weights[i] *= 0.5
            elif prices[i] > 20:
                final_weights[i] *= 1.5

    # 5. 计算单体最终概率
    total_weight = sum(final_weights)
    if total_weight <= 0:
        await matcher.finish("年年揉了揉眼睛：“奇怪，水底下一片死寂，什么都没有...”")
        return
        
    fish_index = fishes.index(target_fish)
    fish_weight = final_weights[fish_index]
    prob = (fish_weight / total_weight) * 100

    response = (
        f"年年闭上眼睛，头顶的呆毛像雷达一样转了一圈...\n"
        f"“盯——！我看到了！”\n"
        f"“在目前的各种状态和鱼饵加持下，你钓到【{target_fish}】的概率大概是：【{prob:.3f}%】！”\n"
        f"“怎么样，本猫娘厉害吧？快夸夸我！”"
    )
    await matcher.finish(MessageSegment.at(user_id) + "\n" + response)
