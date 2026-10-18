import random
import time
from common.group_blessings import keep_group_buff
import datetime
import asyncio
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message, MessageSegment, Bot
from common.sqlite_documents import Query
from plugins.investment import get_or_create_group 

from common.data_manager import get_or_create_user, db, User, update_user_assets_hybrid, settle_lottery_punishment, commit_progression_operation, get_prayer_exchange_energy, commit_prayer_exchange
from common.config import bot_state 
from common.bot_helpers import change_mood_temporarily
from .daily_tasks import update_task_progress
from common.data_manager import log_item_stats, produce_item, consume_item
from .achievements import grant_achievement

SHRINE_EVENTS = [
    # 通用逸事 (任何结果都可能触发)
    {
        "condition": lambda m: True, # 条件：总是满足
        "weight": 10,
        "description": "\n\n🎐 神社逸事：风的声音\n一阵风吹过，摇响了神社檐下的风铃。你感觉心灵被净化了，虽然小鱼干没有变多，但心情好了不少。",
        "effect": {"type": "flavor_text"} # 纯文本，无实际效果
    },
    {
        "condition": lambda m: True,
        "weight": 5,
        "description": "\n\n🎐 神社逸事：年年的视线\n你感觉好像有一道视线从神龛的缝隙中看来。是年年在偷偷观察你吗？她似乎对你的祈愿很感兴趣。",
        "effect": {"type": "flavor_text"}
    },

    # 盈利时可能触发的逸事 (multiplier > 1)
    {
        "condition": lambda m: m > 1,
        "weight": 8,
        "description": "\n\n✨ 神社逸事：双喜临门\n“运气好的时候，好事总会接二连三！” 你脚边不知何时滚来了一枚闪亮的小鱼干，像是天降的添头！",
        "effect": {"type": "add_fish", "value": 10} # 追加效果：额外获得10个小鱼干
    },
    {
        "condition": lambda m: m > 1,
        "weight": 4,
        "description": "\n\n✨ 神社逸事：慷慨的猫神\n“哼...看在你这么高兴的份上，这个就赏给你吧。” 年年的声音响起，一枚被她祝福过的鱼饵凭空出现在你手中。",
        "effect": {"type": "give_item", "name": "普通鱼饵", "quantity": 1} # 追加效果：获得物品
    },
    {
        "condition": lambda m: m > 1 and m < 5, # 在小赚时触发
        "weight": 5,
        "description": "\n\n✨ 神社逸事：好运的预兆\n一只蝴蝶轻盈地落在你的指尖，停留片刻后才翩翩飞走。你感觉今天接下来会有更多好事发生。",
        "effect": {"type": "flavor_text"}
    },

    # 巨额盈利时可能触发的逸事 (multiplier >= 10)
    {
        "condition": lambda m: m >= 10,
        "weight": 10,
        "description": "\n\n🌠 神社逸事：星辰的回响\n你的好运似乎引动了星辰！一张残破的星象图碎片被神力吸引，飘落到你的面前。",
        "effect": {"type": "give_item", "name": "星象图碎片壹", "quantity": 1} # 追加效果：获得稀有物品
    },
    {
        "condition": lambda m: m >= 10,
        "weight": 5,
        "description": "\n\n🌠 神社逸事：年年的认可\n“你这家伙，真有意思！”年年的笑声在你的脑海中响起，你感到与她的羁绊加深了。",
        "effect": {"type": "add_favorability", "value": 1} # 效果追加好感度
    },

    # 亏损时可能触发的逸事 (multiplier < 1)
    {
        "condition": lambda m: m < 1,
        "weight": 8,
        "description": "\n\n🍂 神社逸事：来自猫的安慰\n一只小猫走到你身边，用它毛茸茸的脑袋蹭了蹭你的裤腿，仿佛在说“别灰心”。它留下几条私藏的小鱼干作为安慰。",
        "effect": {"type": "add_fish", "value": 5} # 追加效果：获得少量小鱼干，弥补损失
    },
    {
        "condition": lambda m: m < 1,
        "weight": 5,
        "description": "\n\n🍂 神社逸事：塞翁失马\n虽然祈愿结果不佳，但你在离开神社的路上，意外捡到了一张别人遗失的豁免券。真是奇妙的运气！",
        "effect": {"type": "give_item", "name": "神罚豁免券", "quantity": 1} # 追加效果：获得强力物品
    },
    {
        "condition": lambda m: m < 1,
        "weight": 6,
        "description": "\n\n🍂 神社逸事：温柔的注视\n“没、没办法，就帮你一下好了...”年年的声音小如蚊蚋，你发现口袋里被塞进了一颗糖。虽然不值钱，但心里暖暖的。",
        "effect": {"type": "give_item", "name": "一颗糖", "quantity": 1}
    },

    # 打水漂时可能触发的逸事 (multiplier == 0)
    {
        "condition": lambda m: m == 0,
        "weight": 10,
        "description": "\n\n🗿 神社逸事：无用的石头\n你的小鱼干沉入箱底，但你并非一无所获——你得到了一个从赛钱箱缝隙里抠出来的、毫无用处的漂亮石头。",
        "effect": {"type": "give_item", "name": "漂亮的石头", "quantity": 1} # 追加效果：获得无用但有趣的物品
    },
    {
        "condition": lambda m: m == 0,
        "weight": 5,
        "description": "\n\n🗿 神社逸事：安静的午后\n虽然一无所获，但你在这座安静的神社里站了一会儿，感觉内心的焦躁平复了许多。有时候，平静本身就是一种收获。",
        "effect": {"type": "flavor_text"}
    },
]

# 参数设定
DEFAULT_LOTTERY_COST = 10  # 默认祈愿成本
MIN_LOTTERY_COST = 10      # 最小祈愿成本
MAX_LOTTERY_COST = 100     # 最大祈愿成本，防止数值爆炸

# 奖池改为“乘数”制，决定收益的是倍率而非固定值
# 结构: (成本乘数, 权重)
PRIZE_POOL = [
    (0, 42),      # 打水漂 (成本 * 0)
    (0.5, 28),    # 亏一半 (成本 * 0.5)
    (1.0, 15),    # 回本 (成本 * 1.0)
    (1.5, 12),    # 小赚 (成本 * 1.5)
    (5, 5),       # 大赚 (成本 * 5)
    (10, 1.2),    # 欧皇 (成本 * 10)
    (20, 0.3),    # 惊天好运 (成本 * 20)
]
prizes_multi, weights = zip(*PRIZE_POOL)

# 神罚机制参数
LOTTERY_DAILY_LIMIT = 10         # 每日祈愿达到10次后，会开始进行频率检测
SPAM_LOTTERY_LIMIT = 5           # 在时间窗口内最多允许祈愿的次数 (触发神罚的频率条件)
SPAM_LOTTERY_TIMEFRAME = 600     # 时间窗口为 600 秒 (10分钟)
PUNISHMENT_PENALTY_RATE = 0.3    # 惩罚扣除总资产的30%
PUNISHMENT_MIN_PENALTY = 50      # 最小惩罚数量为50条小鱼干
CRITICAL_FAILURE_CHANCE = 0.015 # 1.5%的概率触发致命失误

# 祈愿札匣：不改变原有小鱼干祈愿，只额外开放道具支付
PRAYER_UNLOCK_ITEM = "聆星祈愿匣"
ORDINARY_PRAYER_SLIP = "月白祈愿札"
CELESTIAL_PRAYER_SLIP = "星穹祈愿札"

PRAYER_SLIP_COSTS = {
    ORDINARY_PRAYER_SLIP: 100,
    CELESTIAL_PRAYER_SLIP: 1000,
}

PRAYER_SLIP_ALIASES = {
    ORDINARY_PRAYER_SLIP: ORDINARY_PRAYER_SLIP,
    "月白札": ORDINARY_PRAYER_SLIP,
    CELESTIAL_PRAYER_SLIP: CELESTIAL_PRAYER_SLIP,
    "星穹札": CELESTIAL_PRAYER_SLIP,
}

PRAYER_EXCHANGE_RULES = {
    "UR": {"cost": 1, "reward_item": CELESTIAL_PRAYER_SLIP, "reward": 2},
    "SSR": {"cost": 5, "reward_item": CELESTIAL_PRAYER_SLIP, "reward": 1},
    "SR": {"cost": 4, "reward_item": ORDINARY_PRAYER_SLIP, "reward": 3},
    "R": {"cost": 10, "reward_item": ORDINARY_PRAYER_SLIP, "reward": 3},
    "JUNK": {"cost": 20, "reward_item": ORDINARY_PRAYER_SLIP, "reward": 1},
}

PRAYER_EXCHANGE_ENERGY_CAPACITY = 40
PRAYER_EXCHANGE_ENERGY_RECOVERY_SECONDS = 3 * 60 * 60
PRAYER_EXCHANGE_ENERGY_COSTS = {
    ORDINARY_PRAYER_SLIP: 1,
    CELESTIAL_PRAYER_SLIP: 10,
}


def resolve_prayer_slip(arg_text: str):
    """解析祈愿札名称；数字输入按小鱼干金额处理。"""
    return PRAYER_SLIP_ALIASES.get(str(arg_text or "").strip())


def calculate_prayer_exchange(rarity: str, quantity: int):
    """返回兑换结果；数量不足一整组时拒绝，避免吞掉零头。"""
    rule = PRAYER_EXCHANGE_RULES.get(str(rarity))
    if not rule:
        return None
    quantity = int(quantity)
    if quantity <= 0 or quantity % rule["cost"] != 0:
        return None
    groups = quantity // rule["cost"]
    return rule["reward_item"], groups * rule["reward"]

# 更多样化的对话库
# 祈愿开始时的对话
start_lines = [
    "你虔诚地向神社投入了{cost}条小鱼干，闭上眼睛开始祈求好运...",
    "你将{cost}条小鱼干投进赛钱箱，神社的铃铛似乎轻轻响了一下...",
    "抱着一丝希望，你用{cost}条小鱼干作为交换，向猫神许下了小小的愿望。",
    "“拜托了，至少来点什么吧！” 你一边念叨着，一边将{cost}条小鱼干丢了进去。",
    "你将{cost}条小鱼干认真地摆在赛钱箱前，双手合十。“年年，今天也请多指教啦！”",
    "你偷偷看了一眼旁边的年年，她正假装看风景，但尾巴尖却出卖了她的好奇心。你将{cost}条小鱼干投了进去。",
    "“嘿！年年！看我看我！”你一边吸引着年年的注意，一边将{cost}条小鱼干帅气地抛向赛钱箱。",
    "你将{cost}条小鱼干塞了进去，然后小声对神龛说：“要是中了，分你一半...啊不，三成！不能再多了！”",
    "感受着口袋里仅剩的{cost}条小鱼干，你决定放手一搏，将其全部献上，期待着奇迹的发生。",
    "“嘿咻。”你把{cost}条小鱼干丢了进去。清脆的声响过后，四周又恢复了宁静，只剩下风声和你的心跳。",
]

# 神罚触发时的对话
punishment_lines = [
    "“贪婪的祈求者，你已经惹怒了神明！” 天空中传来一声怒喝，一道小小的闪电劈中了你！",
    "你过于频繁的投币行为似乎让神社的猫神感到厌烦，它从神龛里探出头，不满地“喵！”了一声，卷走了你的一些祭品。",
    "赛钱箱发出了不堪重负的呻吟，你似乎听到了一个声音在说：“凡事要懂得知足...”",
    "你脚下一滑，不小心把装小鱼干的袋子掉在了地上，一群野猫冲出来叼走了大部分！真是神罚啊！",
    "“喂！适可而止啊！” 年年抱着双臂，从神龛的阴影里现身。“真把这里当许愿池了？猫神大人的力量可不是给你这么浪费的！没收你的小鱼干！”",
    "你感到背后一凉，一只柔软的猫爪搭在了你的肩膀上。年年不知何时出现在你身后，用甜美又冰冷的声音说：“神明大人托我给你带句话...你太贪心了哦？”",
    "神社上方的风铃狂响，你投进去的小鱼干变成了一阵黑烟飘散。“哼，这是猫神对不知足之人的警告。”年年的声音在空气中回荡。"
]

# 抽到 0 的对话
win_zero_lines = [
    "你的祈愿似乎没有上达天听...香油钱石沉大海了。",
    "一阵微风吹过，什么都没有发生。也许是心不够诚？",
    "“谢谢惠顾。” 一个幻听在你耳边响起，让你感觉自己像是在商店抽奖。",
   "你听到了细微的咀嚼声，然后一切归于平静。嗯...你的祭品似乎被直接享用了，并没有什么回报。",
    "年年打了个哈欠：“刚刚好像有什么东西飞过去了...是什么来着？算了，不重要。”",
    "神明似乎在忙，你的祈愿被转接到了语音信箱...嘟...请在“哔”声后留言...",
    "（你看到一只小小的猫爪从赛钱箱里伸出来，飞快地拿走了你的小鱼干，然后就没动静了。）",
    "“祭品质量太差，不予回应。”——来自一位非常挑剔的神明。",
    "风中传来年年的声音：“嗯...这个味道...不够香脆。下次换一种试试。”"
    "你的小鱼干掉进了赛钱箱的缝隙里，神明大概是没看到吧..."
]

# 抽到比成本少的对话 (1-9)
win_little_lines = [
    "神明似乎打了个盹，但还是回应了你，赐予了 {amount} 条小鱼干。",
    "一只路过的小猫叼着 {amount} 条小鱼干丢到了你面前，算是给你的安慰奖吧。",
    "赛钱箱里掉出来 {amount} 条小-小鱼干，聊胜于无嘛。",
    "神明好像很忙，随手丢给了你 {amount} 条小鱼干就再也没有回应了。"
]

# 抽到回本的对话 (10)
win_cost_lines = [
    "你的心意神明收到啦！不多不少，正好返还了 {amount} 条小鱼干！",
    "这是一次等价交换，神明收下了你的心意，并原封不动地还给了你。",
    "“好吧，看你这么有诚意，这次就算你免费。” 神明的声音说。",
    "你和神明达成了收支平衡，谁也不亏，谁也不赚。"
]

# 抽到普通奖励的对话 (>10 且 <50)
win_standard_lines = [
    "运气不错！神明回应了你的祈祷！你获得了 {amount} 条小鱼干！",
    "小有收获！你的投资得到了回报，获得了 {amount} 条小鱼干！",
    "“这些，是给你的奖励。” 年年略带骄傲的声音响起，{amount} 条小鱼干出现在你面前。",
]

# 抽到大奖的对话 (>=50)
win_big_lines = [
    "🎉 金光一闪！神明对你的慷慨龙颜大悦，赐予了你【一发入魂】的好运！",
    "“很有前途的年轻人！” 神明似乎很看好你，随手一挥，天降横财！",
    "哇！赛钱箱里吐出了源源不断的小鱼干！是神迹啊！",
    "“哼哼，一定是我刚刚在后面帮你说了好话！”年年叉着腰，一脸得意地向你邀功。",
    "不可思议！你感觉自己被一股温暖的能量包围，仿佛被猫神亲自抚摸了头顶！",
    "你听到了年年的惊呼：“哇！这么多！快...快分我一点！我帮你数数！”",
    "神社的铃铛发出了清脆悦耳的响声，仿佛在为你庆祝这次巨大的成功！"
    "你的虔诚感动了上天，这是你应得的回报！"
]

# 更多对话
critical_failure_lines = [
    "一阵妖风刮过，你不仅把祭品丢了进去，口袋里的几条小鱼干也不慎掉了进去！真是倒霉！",
    "你脚下一滑，重重地摔在了赛钱箱前，为了防止脸着地，你下意识地用钱包挡了一下，结果里面的小鱼干撒了一地...",
    "“不虔诚的家伙！” 神明似乎误解了你的意图，从赛钱箱里伸出一只猫爪，飞快地又抢走了你几条小鱼干！"
]
jackpot_lines = [
    "✨✨✨ 天降祥瑞！一道彩虹光柱笼罩了你！你似乎听到了猫神的低语：“你，就是被选中的孩子！”",
    "不可思议！赛钱箱剧烈地晃动起来，随后像老虎机一样吐出了堆积如山的小鱼干！你中大奖了！！",
    "不可思议！赛钱箱剧烈地晃动起来，吐出了堆积如山的小鱼干！年年欢呼一声，直接扑进了小鱼干堆里打滚：“发财啦发财啦！我就知道跟着你这只两脚兽有肉吃！”",
    "金色的光芒汇聚成河，流淌出【{amount}】条小鱼干！年年眼睛瞪得像铜铃，觉得遇上你真是她这辈子最幸福的事情。”",
   "（你感到整个世界都在为你欢呼，背后似乎张开了一双由星光组成的猫耳翅膀！）年年震惊地看着你：“你、你这家伙...难道是...被星辰选中的人？”",
    "赛钱箱的投币口突然变成了一个小小的漩涡，无数的小鱼干从里面喷涌而出！年年抱着你的腿大喊：“快！快许个愿！现在神明什么都会答应你！”",
    "“呜喵！”年年激动地扑了过来，用脸颊蹭着你的手臂，“你太厉害了！从今天起你就是我的专属幸运符！以后你去哪我都要跟着！”",
    "你的眼前仿佛看到了幻象：在无尽的星海中，一只巨大而温柔的猫咪对你眨了眨眼，它的眼中包含了整个宇宙的善意。"
]


prayer_exchange_matcher = on_command(
    "祈愿兑换", aliases={"星愿兑换", "札匣兑换"}, priority=5, block=True
)


@prayer_exchange_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get("inventory", [])

    if PRAYER_UNLOCK_ITEM not in inventory:
        await matcher.finish(
            "年年踮起脚，拍了拍神龛旁那只紧闭的小匣子。\n"
            "“它还没认出你呢。等哪天你真的带回一只会听星星说话的匣子，再来找本小姐吧。”"
        )
        return

    arg_text = args.extract_plain_text().strip()
    if not arg_text:
        energy = get_prayer_exchange_energy(
            user_id,
            capacity=PRAYER_EXCHANGE_ENERGY_CAPACITY,
            recovery_seconds=PRAYER_EXCHANGE_ENERGY_RECOVERY_SECONDS,
        )
        await matcher.finish(
            "年年抱着【聆星祈愿匣】，把里面的札片一张张铺开，又用爪尖敲了敲匣盖：\n\n"
            "🌈 1件 UR → 2张【星穹祈愿札】\n"
            "🟡 5件 SSR → 1张【星穹祈愿札】\n\n"
            "🟣 4件 SR → 3张【月白祈愿札】\n"
            "⚪ 10件 R → 3张【月白祈愿札】\n"
            "🗑️ 20件 JUNK → 1张【月白祈愿札】\n\n"
            f"📊 匣中星辉：{energy['energy']}/{PRAYER_EXCHANGE_ENERGY_CAPACITY}\n"
            "🌙 月白札：每张消耗1点\n"
            "🌌 星穹札：每张消耗10点\n"
            "✨ 每3小时恢复1点\n\n"
            "“想换的话，就输入：\n"
            "/祈愿兑换 道具名 数量\n"
            "必须凑满一整份。星光也得慢慢攒，本小姐可不替你吃零头，哼。”"
        )
        return

    item_name = arg_text
    requested_quantity = None
    name_and_quantity = arg_text.rsplit(maxsplit=1)
    if len(name_and_quantity) == 2:
        try:
            requested_quantity = int(name_and_quantity[1])
            item_name = name_and_quantity[0].strip()
        except ValueError:
            requested_quantity = None

    if item_name in {
        PRAYER_UNLOCK_ITEM,
        ORDINARY_PRAYER_SLIP,
        CELESTIAL_PRAYER_SLIP,
    }:
        await matcher.finish(
            "年年一把护住札匣，尾巴都炸开了：\n"
            "“不许拿札匣和祈愿札自己换自己！会把星星绕晕的，笨蛋！”"
        )
        return

    # 延迟导入，避免商店在插件加载阶段与祈愿模块互相等待。
    from .shop import get_item_rarity_and_icon

    rarity, rarity_icon = get_item_rarity_and_icon(item_name)
    rule = PRAYER_EXCHANGE_RULES.get(rarity)
    if not rule:
        await matcher.finish(
            "年年对着那件东西闻了又闻，最后困惑地歪了歪头。\n"
            "“札匣听不懂它的声音……先收好，别乱塞进去。”"
        )
        return

    quantity = requested_quantity if requested_quantity is not None else rule["cost"]
    exchange_result = calculate_prayer_exchange(rarity, quantity)
    if exchange_result is None:
        await matcher.finish(
            f"年年用爪尖在小本本上敲了敲：\n"
            f"“{rarity_icon} {rarity} 要每 {rule['cost']} 件凑成一份。"
            f"你拿来的数量是 {quantity}，还没对齐呢。”"
        )
        return

    owned_quantity = inventory.count(item_name)
    if owned_quantity < quantity:
        await matcher.finish(
            f"年年把你的背包倒过来抖了抖，只掉出 {owned_quantity} 件【{item_name}】。\n"
            f"“你想换 {quantity} 件，可数量根本不够呀。别、别用那种期待的眼神看本小姐！”"
        )
        return

    reward_item, reward_quantity = exchange_result
    energy_cost = PRAYER_EXCHANGE_ENERGY_COSTS[reward_item] * reward_quantity
    try:
        result = commit_prayer_exchange(
            user_id,
            consume_item=item_name,
            consume_quantity=quantity,
            reward_item=reward_item,
            reward_quantity=reward_quantity,
            energy_cost=energy_cost,
            energy_capacity=PRAYER_EXCHANGE_ENERGY_CAPACITY,
            recovery_seconds=PRAYER_EXCHANGE_ENERGY_RECOVERY_SECONDS,
            reason="prayer_slip_exchange",
        )
    except ValueError:
        await matcher.finish(
            "年年刚合上札匣，里面的星光忽然轻轻一颤。\n"
            "“背包里的东西刚才好像动过……你重新数好，再交给本小姐一次。”"
        )
        return

    if result["status"] == "insufficient_energy":
        missing_energy = energy_cost - int(result["energy"])
        await matcher.finish(
            "【聆星祈愿匣】刚亮了一下，匣盖上的猫眼便困倦地合了起来。\n\n"
            f"⚠️ 本次需要：{energy_cost}点星辉\n"
            f"📊 匣中现有：{result['energy']}/{PRAYER_EXCHANGE_ENERGY_CAPACITY}\n"
            f"✨ 还差：{missing_energy}点（每3小时恢复1点）\n\n"
            "年年把你的道具原封不动地推了回来，尾巴轻轻压住匣盖："
            "“一件都没少。等它睡醒一点再来，别硬塞啦，笨蛋。”"
        )
        return

    consume_item(item_name, quantity)
    produce_item(reward_item, reward_quantity)
    remaining = result["inventory"].count(item_name)
    await matcher.finish(
        f"【聆星祈愿匣】轻轻响了一声，{quantity} 件【{item_name}】化作细碎的光，"
        f"在年年爪下叠成了 {reward_quantity} 张【{reward_item}】。\n\n"
        f"📊 本次消耗：{energy_cost}点星辉\n"
        f"✨ 匣中星辉：{result['energy']}/{PRAYER_EXCHANGE_ENERGY_CAPACITY}\n\n"
        f"“交换完成！才不是本小姐手艺好，是星星很听话啦。”\n"
        f"你还剩 {remaining} 件【{item_name}】。"
    )


# 指令名称和别名不变
lottery_matcher = on_command("祈愿", aliases={"神社投币", "抽奖"}, priority=5, block=True)
@lottery_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    group_id = str(event.group_id) 
    user = get_or_create_user(user_id)

# 神罚冷静期检查
    ban_until = user.get('lottery_ban_until', 0.0)
    if time.time() < ban_until:
        remaining_time = int((ban_until - time.time()) / 60)
        await matcher.finish(f"年年把你拦在神社门外：“猫神大人还在生气呢！让你在外面好好反省，大约还有 {remaining_time} 分钟才能再进去！”")
        return


    arg_text = args.extract_plain_text().strip()

    today = datetime.date.today().isoformat()
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    
    last_lottery_date = user.get('last_lottery_date', '1970-01-01')
    daily_lottery_count = user.get('daily_lottery_count', 0)
    consecutive_days = user.get('consecutive_lottery_days', 0)

    # 检查是否是新的一天，如果是，则重置每日计数，并更新连续天数
    if last_lottery_date != today:
        daily_lottery_count = 0  # 新的一天，重置每日计数
        if last_lottery_date == yesterday:
            consecutive_days += 1 # 如果昨天祈愿了，则连续天数+1
        else:
            consecutive_days = 1 # 如果中断了，则重置为1
    
    # 无论如何，本次执行后计数都+1 (此为临时变量，用于本次检查)
    current_daily_count_for_check = daily_lottery_count + 1

    # 计算连续祈愿的奖励文本
    consecutive_bonus = min(consecutive_days // 3, 5) 
    consecutive_info = ""
    if consecutive_days > 1:
        consecutive_info = f"\n你已经连续祈愿{consecutive_days}天了，年年都看在眼里哦！"
        if consecutive_bonus > 0:
            consecutive_info += f"本次祈愿将获得额外 {consecutive_bonus}% 的小鱼干收益！"

    # 处理并验证用户输入的祈愿成本
    arg_text = args.extract_plain_text().strip()
    lottery_cost = DEFAULT_LOTTERY_COST
    prayer_slip = resolve_prayer_slip(arg_text)
    prayer_slip_consumed = False
    inventory = user.get('inventory', [])

    max_pray_amount = 1000 if "神恩契约" in user.get('inventory', []) else MAX_LOTTERY_COST

    if prayer_slip:
        if PRAYER_UNLOCK_ITEM not in inventory:
            await matcher.finish(
                "年年把那张祈愿札轻轻按回你手心。\n"
                "“神龛旁的小匣子还没有回应你。现在把它投进去，只会被风吹跑的。”"
            )
            return
        if prayer_slip not in inventory:
            await matcher.finish(
                f"年年打开【聆星祈愿匣】看了看，里面空空荡荡。\n"
                f"“你一张【{prayer_slip}】都没有呀。先去把不用的东西换成札，再来许愿。”"
            )
            return
        lottery_cost = PRAYER_SLIP_COSTS[prayer_slip]
    elif arg_text:
        try:
            cost_input = int(arg_text)
            if MIN_LOTTERY_COST <= cost_input <= max_pray_amount: 
                lottery_cost = cost_input
            else:
                await matcher.finish(f"祈愿的成本只能在 {MIN_LOTTERY_COST} 到 {max_pray_amount} 条小鱼干之间哦！") 
                return
        except ValueError:
            await matcher.finish("请输入有效的数字作为祈愿成本！")
            return

    # 神罚系统
    # 1. 获取频率神罚所需的时间戳数据
    timestamps = user.get('lottery_timestamps', [])
    now = time.time()
    # 过滤掉所有不在时间窗口内的时间戳，只保留最近的记录
    valid_timestamps = [t for t in timestamps if now - t < SPAM_LOTTERY_TIMEFRAME]

    # 2. 核心神罚判断：每日次数超限 AND 短时频率超限
    # 使用 `current_daily_count_for_check` 进行判断
    if current_daily_count_for_check > LOTTERY_DAILY_LIMIT and len(valid_timestamps) >= SPAM_LOTTERY_LIMIT:
        inventory = user.get('inventory', [])
        # 2.1 检查神罚豁免券
        if '神罚豁免券' in inventory:
            inventory.remove('神罚豁免券')
            consume_item("神罚豁免券", 1) # 使用经济系统记录消耗

            # 将每日祈愿次数重置为 0。
            daily_lottery_count = 0 
            valid_timestamps = [] # 同时清空频率计数器

            # 必须同步更新用于最终保存的本地计数变量
            current_daily_count_for_check = 1 # 重置后，本次算第1次

            # 立即将豁免后的状态更新到数据库
            update_user_assets_hybrid(user_id, {
                'inventory': inventory, 
                'daily_lottery_count': daily_lottery_count,
                'lottery_timestamps': valid_timestamps
            })
            
            # 发送豁免消息，注意：不中断指令，让本次祈愿继续
            await matcher.send(MessageSegment.at(user_id) + " " + "就在神罚即将降临时，你背包里的【神罚豁免券】突然化作一道金光，为你挡下了这次惩罚！\n（金光似乎也影响了你的记忆，你感觉精力充沛，仿佛今天才刚刚开始。你的每日祈愿次数已被重置！）")

        elif '一枚勿忘我' in inventory and random.random() < 0.5:
            daily_lottery_count = 0 
            valid_timestamps = [] 
            current_daily_count_for_check = 1 

            # 立即将豁免后的状态更新到数据库，绝不消耗道具
            update_user_assets_hybrid(user_id, {
                'daily_lottery_count': daily_lottery_count,
                'lottery_timestamps': valid_timestamps
            })
            
            response_text = (
                "就在神罚雷云翻滚即将降临时，【一枚勿忘我】散发出的柔和光芒让神社瞬间安静了下来。\n"
                "“……笨蛋，以后不许再这么贪心了哦。” 一声温柔又熟悉的低语在耳边轻轻回荡。\n"
                "（那份深刻的羁绊平息了神怒，你的每日祈愿次数已被重置！）"
            )
            await matcher.send(MessageSegment.at(user_id) + " " + response_text)
        
        else:
            # 2.2 如果没有豁免券，则执行神罚
            punishment_message = random.choice(punishment_lines)
            now = time.time()
            punishment = settle_lottery_punishment(
                user_id, now=now, penalty_rate=PUNISHMENT_PENALTY_RATE,
                minimum_penalty=PUNISHMENT_MIN_PENALTY, ban_seconds=1800,
            )
            
            details = (
                f"\n\n【神罚详情】\n"
                f"你因祈愿过于频繁，被实际没收了总计 {punishment['actual_total']} 条小鱼干！\n"
                f"- 从你的口袋没收: {punishment['user_pocket']}\n"
                f"- 从你的银行划拨: {punishment['user_bank']}\n"
            )

            linked_uid = punishment['linked_user_id']
            if linked_uid and (punishment['linked_pocket'] or punishment['linked_bank']):
                details += (
                    f"⚠️【灵魂锁链触发】⚠️\n"
                    f"神明顺着你们转移资产的轨迹，降怒于与你绑定的 {MessageSegment.at(linked_uid)}！\n"
                    f"- 连坐没收其口袋: {punishment['linked_pocket']}\n"
                    f"- 连坐没收其金库: {punishment['linked_bank']}\n"
                )

            details += "--------------------\n贪婪必将付出代价。"
            consume_item("小鱼干", punishment['actual_total']) # 记录真实消耗

            # 发送惩罚消息并终止指令
            await matcher.finish(MessageSegment.at(user_id) + " " + punishment_message + details)
            return

 
    # 深渊之敌的神罚时刻
    ENEMY_FAVORABILITY_THRESHOLD = -200
    if user.get('favorability', 0) <= ENEMY_FAVORABILITY_THRESHOLD:
        # 对敌人，祈愿行为本身就是一种罪过，祭品钱照样扣，并追加罚款
        cost = lottery_cost
        penalty = int(cost * random.uniform(1.5, 3.0)) # 额外罚款，罚投入成本的1.5到3倍
        total_loss = penalty if prayer_slip else cost + penalty

        # 确保不会把用户的钱扣成负数
        total_loss = min(total_loss, user['fish_count'])

    # 为了保持逻辑一致，也应记录本次行为的时间戳
        valid_timestamps.append(now)

        # 更新数据库。祈愿札只替代本次愿资，敌对神罚的追加罚金仍按原规则执行。
        if prayer_slip:
            try:
                result = commit_progression_operation(
                    user_id,
                    consume_items={prayer_slip: 1},
                    fish_delta=-total_loss,
                    updates={'lottery_timestamps': valid_timestamps},
                    reason="hostile_prayer_slip_punishment",
                )
            except ValueError:
                await matcher.finish(
                    "札片刚碰到赛钱箱便熄灭了。年年皱着眉把它捡回来："
                    "“你的背包刚才动过，别在这种时候乱来。”"
                )
                return
            inventory[:] = result['inventory']
            consume_item(prayer_slip, 1)
        else:
            update_user_assets_hybrid(user_id, {
                'fish_count': user['fish_count'] - total_loss,
                'lottery_timestamps': valid_timestamps # 使用正确的变量名
            })
        
        # 记录消耗
        consume_item("小鱼干", total_loss)

        enemy_punishment_lines = [
            "你的祈愿？神听到了，并觉得很恶心。你的祭品被直接焚烧，并且神明还从你的口袋里拿走了一些作为净化空气的费用。",
            "（你投入的小鱼干瞬间化为黑烟，一股不祥的气息笼罩了你，你感到口袋一轻，似乎失去了更多的东西。）",
            "“像你这样的家伙，也配得到祝福？”年年冰冷的声音在你脑海中响起，“收起你那可笑的欲望！”",
            "你卑劣的灵魂玷污了此地的神圣。作为代价，你将失去更多。",
            "（赛钱箱剧烈地摇晃，但吐出来的不是奖励，而是一道小小的黑色闪电，直接劈中了你的钱包。）"
        ]

        slip_loss_text = f"【{prayer_slip}】也在黑火中化为了灰烬，" if prayer_slip else ""
        await matcher.finish(MessageSegment.at(user_id) + " " + random.choice(enemy_punishment_lines) + f"\n（{slip_loss_text}你不仅没有得到回应，还触怒了神明，总计损失了【{total_loss}】条小鱼干。）")
        return # 直接结束，不进入后续的抽奖流程
    # 神罚时刻逻辑结束

    # 区域开始

    # 1. 增获取本群组的数据，并检查有效的Buff
    group_data = get_or_create_group(group_id)
    active_group_buffs = group_data.get('active_buffs', [])
    
    # 顺便清理一下可能已过期的Buff，保持数据健康
    valid_buffs = [
        buff for buff in active_group_buffs
        if isinstance(buff, dict) and keep_group_buff(buff, time.time())
    ]
    if len(valid_buffs) != len(active_group_buffs):
        db.table('groups').update({'active_buffs': valid_buffs}, Query().id == group_id)

    # 2. 计算Buff带来的折扣
    cost_discount = 0
    buff_name_for_msg = "" # 用于在消息中告诉用户是哪个Buff生效了
    for buff in valid_buffs:
        # 读取祈愿费用折扣效果。
        if buff.get('effect_id') == 'lottery_cost_discount':
            cost_discount = buff.get('value', 0)
            buff_name_for_msg = buff.get('name', '神秘力量')
            break # 同类增益不叠加，命中一个后结束查找。

    # 3. 根据折扣计算最终的祈愿成本
    final_cost = lottery_cost if prayer_slip else int(lottery_cost * (1 - cost_discount))

    # 4. 使用最终成本（final_cost）来判断余额是否足够
    if not prayer_slip and user['fish_count'] < final_cost:
        # 构造提示消息，如果享受了折扣，就告诉用户
        buff_notice = f"在【{buff_name_for_msg}】的加持下，" if cost_discount > 0 else ""
        await matcher.finish(f"哎呀，你的小鱼干不够啦！{buff_notice}本次祈愿需要{final_cost}条小鱼干作为香油钱哦。")
        return # 确保此处中断执行

    # 心情影响祈愿结果的核心逻辑
    current_weights = list(weights) # 复制一份基础权重用于修改
    mood = bot_state.get("current_mood", "平静")
    mood_influence_text = "" # 用于存放心情影响的提示文本

    if mood == "开心":
        # 提升高收益的权重，降低亏损权重
        current_weights[0] *= 0.5 # 打水漂概率减半
        current_weights[1] *= 0.7 # 亏一半概率降低
        current_weights[3] *= 1.2 # 小赚概率提升
        current_weights[4] *= 1.3 # 大赚概率提升
        mood_influence_text = "（年年今天心情很好，她悄悄在神龛后面为你念了祈福咒语，好运的概率似乎提升了！）"
    elif mood == "期待":
        # 大幅提升超高收益的权重
        current_weights[4] *= 1.2 # 大赚概率提升
        current_weights[5] *= 1.5 # 欧皇概率提升
        current_weights[6] *= 2.0 # 惊天好运概率翻倍！
        mood_influence_text = "（年年正期待着有好事发生，她把这份期待也注入了你的祈愿中，奇迹似乎更容易降临了！）"
    elif mood == "撒娇":
        # 小幅提升正面收益的权重
        current_weights[3] *= 1.1
        current_weights[4] *= 1.1
        mood_influence_text = "（年年正对你撒娇，她希望你能有好运气，这样就会更开心陪她玩啦！）"
    elif mood == "烦躁" or mood == "嫉妒" or mood == "愤怒":
        # 提升负面收益的权重
        current_weights[0] *= 1.5 # 打水漂概率提升
        current_weights[1] *= 1.3 # 亏一半概率提升
        current_weights[4] *= 0.7 # 大赚概率降低
        current_weights[5] *= 0.5 # 欧皇概率降低
        mood_influence_text = "（年年现在心情很糟，神社周围的气氛都变得很压抑，你的祈愿似乎受到了干扰...）"
    elif mood == "伤感":
        # 提升“无”和“亏”的权重，降低高收益
        current_weights[0] *= 1.3
        current_weights[1] *= 1.2
        current_weights[4] *= 0.8
        mood_influence_text = "（年年正看着远方发呆，有些失落，连神明都好像被她的情绪感染，不怎么想回应祈愿了...）"
    elif mood == "满足" or mood == "慵懒":
        # 结果更趋于平均，降低极端情况
        current_weights[0] *= 0.8 # 打水漂概率降低
        current_weights[5] *= 0.5 # 欧皇概率降低
        current_weights[6] *= 0.3 # 惊天好运概率大降
        mood_influence_text = "（年年正懒洋洋地打盹，她对你的祈愿只是随便“喵”了一声，一切就看天意了...）"

    if mood_influence_text:
        await matcher.send(mood_influence_text) # 发送心情提示
        await asyncio.sleep(1.2) # 稍作停顿

    # 烹饪Buff影响祈愿结果的核心逻辑
    active_buffs = user.get('active_buffs', [])
    now_time = time.time() # 获取当前时间

    cooking_buff_info = ""
    guaranteed_win_pool = None # 用于存放必定大/小赚的奖池
    pity_buff_active = False   # 用于标记保底Buff是否生效

    # 寻找并处理祈愿类烹饪Buff
    for buff in active_buffs:
        if isinstance(buff, dict) and buff.get("effect_id"):
            effect_id = buff.get("effect_id")
            
            # 【财运亨通】Buff: 修改权重
            if effect_id == "lottery_weight_buff":
                win_increase = buff.get("win_rate_increase", 1.0)
                lose_decrease = buff.get("lose_rate_decrease", 1.0)
                # 提升小赚及以上奖项的权重
                current_weights[3] *= win_increase 
                current_weights[4] *= win_increase
                current_weights[5] *= win_increase
                current_weights[6] *= win_increase
                # 降低打水漂的权重
                current_weights[0] *= lose_decrease
                cooking_buff_info += f"\n✨在【{buff['name']}】的加持下，你感觉财运亨通，好运的概率提升了！"
                break # 同类权重增益不叠加。

            # 【小胜一筹】Buff: 必定小赚或更好
            elif effect_id == "lottery_guaranteed_small_win":
                guaranteed_win_pool = [(m, w) for m, w in zip(prizes_multi, weights) if m >= 1.5]
                cooking_buff_info += f"\n✨你感到一股必胜的信念涌上心头！在【{buff['name']}】的加持下，本次祈愿至少会小赚一笔！"
                active_buffs.remove(buff) # 消耗Buff
                consume_item(buff['name'], 1)
                break 

            # 【星辰的垂青】Buff: 必定大赚或更好
            elif effect_id == "lottery_guaranteed_big_win":
                guaranteed_win_pool = [(m, w) for m, w in zip(prizes_multi, weights) if m >= 5]
                cooking_buff_info += f"\n🌠星光照耀着你！在【{buff['name']}】的祝福下，奇迹即将发生！"
                active_buffs.remove(buff) # 消耗Buff
                consume_item(buff['name'], 1)
                break

            # 【祈福者的慰藉】Buff: 标记保底效果
            elif effect_id == "lottery_pity_buff":
                pity_buff_active = True
                # 此效果在实际触发时消耗。
                cooking_buff_info += f"\n🍵你喝下的【{buff['name']}】正温暖着你的心灵，它会守护你免于失落..."
                break 

    if cooking_buff_info:
        await matcher.send(cooking_buff_info)
        await asyncio.sleep(1.5)
    

    # 统一的抽奖与计算流程
    net_change = 0
    final_message = ""
    event_info = ""
    won_multiplier = 0 
    won_amount = 0     # 初始化为 0，供后续成就判断读取。

    # 【保留并适配】检查“猫神的祝福”Buff
    active_buffs = user.get('active_buffs', [])
    use_buff = '猫神的祝福' in active_buffs
    use_true_blessing = '真·猫神的祝福' in active_buffs

# 发送开场白
    if prayer_slip:
        start_message = (
            f"你从【聆星祈愿匣】中取出一张【{prayer_slip}】。\n"
            f"札上的星光沿着指尖流进赛钱箱，化作了足足 {lottery_cost} 份沉甸甸的愿资。"
        )
    else:
        start_message = random.choice(start_lines).format(cost=final_cost) 
    if use_true_blessing:
        start_message = f"你身上的【真·猫神的祝福】迸发出璀璨的金光！" + start_message
    elif use_buff and not guaranteed_win_pool: # 增加 and not guaranteed_win_pool，避免虚假播报
        start_message = f"你身上的【猫神的祝福】正在发光！" + start_message

    critical_failure_triggered = random.random() < CRITICAL_FAILURE_CHANCE
    if prayer_slip and (critical_failure_triggered or not use_true_blessing):
        try:
            result = commit_progression_operation(
                user_id,
                consume_items={prayer_slip: 1},
                reason="prayer_slip_payment",
            )
        except ValueError:
            await matcher.finish(
                "年年刚要替你把祈愿札放进赛钱箱，纸上的星光却忽然散了。\n"
                "“背包里的札刚才动过。重新数好以后再来，别让愿望走丢了。”"
            )
            return
        inventory[:] = result['inventory']
        consume_item(prayer_slip, 1)
        prayer_slip_consumed = True

    await matcher.send(start_message)

# 检查是否触发“致命失误”（Buff也无法免疫的意外）
    if critical_failure_triggered:
        # 额外损失也与投入成本挂钩
        extra_loss = int(lottery_cost * random.uniform(0.1, 0.5))
        if prayer_slip:
            extra_loss = min(extra_loss, user['fish_count'])
        consume_item("小鱼干", extra_loss) 
        net_change = -final_cost - extra_loss
        if prayer_slip:
            final_message = (
                f"祈愿札刚沉进星光里，一只慌慌张张的猫爪便勾翻了你的小钱袋！"
                f"年年僵在原地，耳朵一点点垂了下来："
                f"“本、本小姐只是想帮忙……会赔你的。以后有很多小鱼干的时候。”"
                f"\n你额外损失了 {extra_loss} 条小鱼干……"
            )
        else:
            final_message = random.choice(critical_failure_lines) + f" 你额外损失了 {extra_loss} 条小鱼干..."
    else:

        if use_true_blessing:
            # 消耗 “真·猫神的祝福” Buff
            consume_item("真·猫神的祝福", 1) 
            active_buffs.remove('真·猫神的祝福')

            # 1. 从必定大赚的奖池中抽取
            high_tier_pool = [(m, w) for m, w in zip(prizes_multi, weights) if m >= 5]
            high_prizes, high_weights = zip(*high_tier_pool)
            won_multiplier = random.choices(high_prizes, weights=high_weights, k=1)[0]
            
            # 2. 计算收益
            won_amount = int(lottery_cost * won_multiplier)
            produce_item("小鱼干", won_amount) 
            # 3. 本次祈愿不消耗成本，净收益即为中奖金额
            net_change = won_amount
            # 4. 更新最终花费用于显示
            final_cost = 0

        elif guaranteed_win_pool:
            temp_prizes, temp_weights = zip(*guaranteed_win_pool)
            won_multiplier = random.choices(temp_prizes, weights=temp_weights, k=1)[0]

            # 在此分支内完成计算
            won_amount = int(lottery_cost * won_multiplier)
            produce_item("小鱼干", won_amount) 
            net_change = won_amount - final_cost

        elif use_buff:
            consume_item("猫神的祝福", 1) 
            active_buffs.remove('猫神的祝福')
            
            # 从必定有奖的乘数池里抽
            blessed_pool = [(m, w) for m, w in zip(prizes_multi, weights) if m > 0]
            blessed_prizes, blessed_weights = zip(*blessed_pool)
            won_multiplier = random.choices(blessed_prizes, weights=blessed_weights, k=1)[0]

            # 在此分支内完成计算
            won_amount = int(lottery_cost * won_multiplier)
            produce_item("小鱼干", won_amount) 
            net_change = won_amount - final_cost

        else:
            # 没有任何保底的标准抽奖
            won_multiplier = random.choices(prizes_multi, weights=current_weights, k=1)[0]
            
            # 在此分支内完成计算
            won_amount = int(lottery_cost * won_multiplier)
            produce_item("小鱼干", won_amount) 
            net_change = won_amount - final_cost

        if won_multiplier >= 10:
            chosen_line = random.choice(jackpot_lines)        
            if "{amount}" in chosen_line:
                final_message = chosen_line.format(amount=won_amount)
            else:
                final_message = chosen_line + f" 你获得了【{won_amount}】条小鱼干！"

            final_message += "\n\n（你注意到年年的尾巴雀跃地翘得老高，周围似乎都飘起了开心的小花花，接下来的10分钟里，她应该会特别好说话！）"
                
            await change_mood_temporarily("开心", 10) # 因为中了大奖，开心10分钟
        elif won_multiplier >= 5:
            final_message = random.choice(win_big_lines) + f" 你获得了【{won_amount}】条小鱼干！"
        elif won_multiplier > 1:
            final_message = random.choice(win_standard_lines).format(amount=won_amount)
        elif won_multiplier == 1:
            final_message = random.choice(win_cost_lines).format(amount=won_amount)
        elif won_multiplier > 0:
            final_message = random.choice(win_little_lines).format(amount=won_amount)
        else:
            final_message = random.choice(win_zero_lines)

    # 应用烹饪“保底”类Buff
    if pity_buff_active and won_multiplier < 1:
        pity_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("effect_id") == "lottery_pity_buff"), None)
        if pity_buff:
            original_multiplier = won_multiplier
            won_multiplier = 1.0 # 强制变为回本
            
            # 重新计算收益
            original_won_amount = int(lottery_cost * original_multiplier)
            won_amount = int(lottery_cost * won_multiplier)
            produce_item("小鱼干", won_amount - original_won_amount) # 记录补上的差额
            net_change = won_amount - final_cost

            # 更新消息并消耗Buff
            final_message = (f"就在你以为运气不佳时，一股暖流涌上心头，【祈福者的慰藉】发动了！\n"
                           f"神明似乎不忍心看你失落，最终将你的投入原封不动地还给了你！")
            active_buffs.remove(pity_buff)
            consume_item(pity_buff['name'], 1)
            await matcher.send(f"（你身上的【{pity_buff['name']}】化作一道柔光消失了。）")
            await asyncio.sleep(1)

    # 神社逸事触发模块
    shrine_event_info = ""
    # 设置一个触发逸事的总概率，例如 30%
    if random.random() < 0.30:
        # 1. 筛选出符合当前抽奖结果 (won_multiplier) 的所有逸事
        eligible_events = [event for event in SHRINE_EVENTS if event["condition"](won_multiplier)]
        
        if eligible_events:
            # 2. 根据权重抽取一个逸事
            event_weights = [event['weight'] for event in eligible_events]
            chosen_event = random.choices(eligible_events, weights=event_weights, k=1)[0]
            
            # 3. 处理逸事带来的追加效果
            effect = chosen_event.get("effect", {})
            effect_type = effect.get("type")

            if effect_type == "add_fish":
                bonus_fish = effect.get("value", 0)
                net_change += bonus_fish # 在原有净收益上追加
                produce_item("小鱼干", bonus_fish) # 记录产出
            elif effect_type == "give_item":
                item_name = effect.get("name", "神秘物品")
                quantity = effect.get("quantity", 1)
                inventory = user.get('inventory', [])
                for _ in range(quantity):
                    inventory.append(item_name)
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                produce_item(item_name, quantity) # 记录产出
            elif effect_type == "add_favorability":
                bonus_favor = effect.get("value", 0)
                if bonus_favor > 0:
                    current_favor = user.get('favorability', 0)
                    update_user_assets_hybrid(user_id, {'favorability': current_favor + bonus_favor})
            
            # 4. 准备逸事的描述文本，用于拼接到最终消息中
            shrine_event_info = chosen_event.get("description", "")

    # 应用全局事件效果
    active_event = bot_state.get('active_event')
    if active_event:
        if active_event['type'] == 'buff' and net_change > 0:
            original_gain = net_change
            net_change = int(net_change * active_event['multiplier'])
            event_info = f"\n✨在【{active_event['name']}】的加持下，你的收益翻倍了！(额外+{net_change - original_gain})"
        elif active_event['type'] == 'debuff' and net_change < 0:
            original_loss = net_change
            net_change = int(net_change * active_event['multiplier'])
            event_info = f"\n🌧️在【{active_event['name']}】的影响下，你的损失加剧了！(额外{net_change - original_loss})"

    # 应用连续祈愿奖励。
    if net_change > 0 and consecutive_bonus > 0:
        bonus_amount = int(net_change * (consecutive_bonus / 100.0))
        net_change += bonus_amount
        # 将额外奖励加入结果摘要。
        summary_bonus_info = f" (含连续奖励{bonus_amount})"
    else:
        summary_bonus_info = ""

    valid_timestamps.append(now)

    # 安全的 Buff 过滤：只删除明确过期的计时型，其余全部保留
    final_active_buffs = []
    now = time.time()
    for b in active_buffs:
        # 1. 保留字符串类型的旧式 Buff（兼容）
        if isinstance(b, str):
            final_active_buffs.append(b)
            continue
        # 2. 如果是字典
        if isinstance(b, dict):
            # 如果有 expires_at 字段，检查是否过期
            if 'expires_at' in b:
                if b['expires_at'] > now:
                    final_active_buffs.append(b)
                # 过期则丢弃
                continue
            # 如果没有 expires_at，说明是计次型或其它类型，一律保留
            final_active_buffs.append(b)
        else:
            # 保留其他类型的增益。
            final_active_buffs.append(b)

    # ---
    active_buffs[:] = final_active_buffs
    # 统一更新数据库
    fish_balance_change = net_change + (final_cost if prayer_slip_consumed else 0)
    update_data = {
        'fish_count': user['fish_count'] + fish_balance_change,
        'active_buffs': active_buffs, 
        'last_lottery_date': today,           
        'daily_lottery_count': current_daily_count_for_check, 
        'consecutive_lottery_days': consecutive_days,   
        'lottery_timestamps': valid_timestamps,     
    }
    
    # 更新周度数据
    weekly_gain = user.get('weekly_lottery_gain', 0)
    weekly_loss = user.get('weekly_lottery_loss', 0)
    if net_change > 0:
        update_data['weekly_lottery_gain'] = weekly_gain + net_change
    elif net_change < 0:
        update_data['weekly_lottery_loss'] = weekly_loss - net_change


    # 检查祈愿成就。
    # 1. 累计祈愿次数（虔诚的信徒）
    total_lottery = user.get('total_lottery_count', 0) + 1
    update_data['total_lottery_count'] = total_lottery
    if total_lottery >= 50:
        await grant_achievement(bot, event, user_id, "虔诚的信徒")

    # 检查单次高收益成就。
    if won_amount > 100:
        await grant_achievement(bot, event, user_id, "神抽手")
    if won_amount >= 500:
        await grant_achievement(bot, event, user_id, "欧皇降世")

    # 3. 连续零收益（非酋之光）
    if won_amount == 0:
        consecutive_zero = user.get('consecutive_zero_lottery', 0) + 1
        update_data['consecutive_zero_lottery'] = consecutive_zero
        if consecutive_zero >= 5:
            await grant_achievement(bot, event, user_id, "非酋之光")
    else:
        update_data['consecutive_zero_lottery'] = 0
    # 检查结束
    
    # 指定查询表名
    update_user_assets_hybrid(user_id, update_data)

    # 发送最终结果时，显示正确的投入成本
    final_fish_count = update_data['fish_count']
    # 使用最终费用结算。
    if prayer_slip:
        if prayer_slip_consumed:
            summary = (
                f"（本次投入【{prayer_slip}】1张，按{lottery_cost}份愿资祈愿，"
                f"折算净收益{net_change:+}）"
            ) + summary_bonus_info
        else:
            summary = (
                f"（【真·猫神的祝福】替你护住了【{prayer_slip}】，"
                f"本次净收益{net_change:+}）"
            ) + summary_bonus_info
    else:
        summary = f"（本次投入{final_cost}，净收益{net_change:+}）" + summary_bonus_info # 看，它现在和上一行对齐了！
    full_message = MessageSegment.at(user_id) + " " + final_message + shrine_event_info + event_info + consecutive_info + f"\n{summary}\n你现在共有 {final_fish_count} 条小鱼干。"

    # 调用每日任务更新
    update_task_progress(user_id, 'lottery')

    await matcher.finish(full_message)
