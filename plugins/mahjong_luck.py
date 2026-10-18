

import random
import datetime
from nonebot import get_bot, on_command
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageSegment
from common.data_manager import get_or_create_user, db, User, update_user_assets_hybrid
from plugins.achievements import grant_backfillable_achievements


MAHJONG_ACHIEVEMENT_NAMES = {"十四张晨光", "十二种风落在桌边"}

# 数据池：今日牌理
TILE_FORTUNES = {
    "一萬": "【一萬】入手！万事开头难，但只要踏出第一步，一切皆有可能！宜：做计划，忌：犹豫不决。",
    "五萬": "【五萬】入手！处在中间，不偏不倚，是稳健的一天。宜：安全驾驶，忌：投机取巧。",
    "九萬": "【九萬】入手！九为数之极，潜力无限，今天就去挑战一下极限吧！宜：挑战难题，忌：安于现状。",
    "三筒": "【三筒】入手！三点一线，目标明确！今天就朝着你的目标前进吧！宜：学习，忌：分心。",
    "七筒": "【七筒】入手！形似北斗七星，为你指引方向。今天不会迷路哦。宜：出门远行，忌：熬夜。",
    "二索": "【二索】入手！好事成双，今天可能会有意想不到的好运成对出现！宜：合作，忌：单打独斗。",
    "八索": "【八索】入手！“发”的谐音，恭喜发财！今天财运不错哦！宜：记账，忌：冲动消费。",
    "東風": "【東風】入手！万事俱备，只欠东风。你准备好了吗？宜：主动出击，忌：等待。",
    "南風": "【南風】入手！南风带来温暖与机遇，今天会是顺风顺水的一天。宜：社交，忌：自闭。",
    "西風": "【西風】入手！秋风萧瑟，需要冷静思考，做出正确的判断。宜：复盘，忌：头脑发热。",
    "北風": "【北風】入手！寒风凛冽，正是考验意志的时候，坚持住！宜：锻炼，忌：懒惰。",
    "白板": "【白板】入手！无限的可能性！今天就像一张白纸，等着你描绘色彩。宜：创造，忌：墨守成规。",
    "發財": "【發財】入手！这还用说？财运亨通！快去买彩票！宜：万事皆宜，忌：无。",
    "紅中": "【紅中】入手！红中在手，必定高中！今天考试、面试都会顺利！宜：展现自己，忌：谦虚过头。",
}

# 数据池：今日一番
YAKU_FORTUNES = [
    {"name": "立直", "desc": "表明你的决心吧！今天适合主动出击，让别人看看你的实力！"},
    {"name": "断幺九", "desc": "快速、高效！今天适合处理一些琐碎但要紧的事，不要拖泥带水！"},
    {"name": "平和", "desc": "平平淡淡才是真，今天会是安稳、顺利的一天，享受这份平静吧。"},
    {"name": "一杯口", "desc": "小小的成对，小小的确幸。今天会因为一些小事而感到快乐。"},
    {"name": "七对子", "desc": "缘分妙不可言！今天可能会遇到很多与你“成对”的人或事，社交运UP！"},
    {"name": "混一色", "desc": "目标专一，必有回响。今天专注于一个目标，你会得到巨大的回报。"},
    {"name": "对对和", "desc": "今天充满了“碰”的运气！大胆地去合作，会碰撞出不一样的火花。"},
    {"name": "三色同顺", "desc": "跨界合作，天作之合。今天适合接触不同领域的东西，会产生奇妙的化学反应。"},
    {"name": "一气贯通", "desc": "势如破竹！从头到尾，一气呵成！今天做什么事都会非常顺畅。"},
    {"name": "混老头", "desc": "不走寻常路！今天适合思考一些奇特的、别人没想到的点子。"},
    {"name": "小三元", "desc": "三元集结，威力无穷！今天你的三位朋友会是你最大的助力！"},
    {"name": "清一色", "desc": "纯粹即是强大！坚持你的风格，不要被外界干扰，今天你是最闪亮的！"},
]

# 指令处理器：今日牌理
tile_matcher = on_command("今日牌理", aliases={"每日一抽"}, priority=5, block=True)
@tile_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    today_str = str(datetime.date.today())

    if user.get('last_tile_draw_date') == today_str and user.get('daily_tile_draw'):
        await grant_backfillable_achievements(
            get_bot(), event, user_id, MAHJONG_ACHIEVEMENT_NAMES
        )
        await matcher.send(MessageSegment.at(user_id) + f"你今天已经抽过牌啦！\n{user['daily_tile_draw']}")
        return

    tile, fortune = random.choice(list(TILE_FORTUNES.items()))
    result_message = f"年年为你从牌山里摸了一张牌...是【{tile}】！\n{fortune}"

    tile_history = list(user.get('mahjong_tile_history') or [])
    tile_history.append(tile)
    update_user_assets_hybrid(user_id, {
        'last_tile_draw_date': today_str,
        'daily_tile_draw': result_message,
        'mahjong_tile_history': tile_history,
    })
    await grant_backfillable_achievements(
        get_bot(), event, user_id, MAHJONG_ACHIEVEMENT_NAMES
    )
    
    await matcher.send(MessageSegment.at(user_id) + result_message)

# 指令处理器：今日一番
yaku_matcher = on_command("今日一番", aliases={"幸运役"}, priority=5, block=True)
@yaku_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    today_str = str(datetime.date.today())

    if user.get('last_yaku_date') == today_str and user.get('daily_yaku'):
        await grant_backfillable_achievements(
            get_bot(), event, user_id, MAHJONG_ACHIEVEMENT_NAMES
        )
        await matcher.send(MessageSegment.at(user_id) + f"你今天已经领过幸运役啦！\n{user['daily_yaku']}")
        return

    yaku = random.choice(YAKU_FORTUNES)
    result_message = f"你今天的幸运役是【{yaku['name']}】！\n{yaku['desc']}"

    yaku_history = list(user.get('mahjong_yaku_history') or [])
    yaku_history.append(yaku['name'])
    update_user_assets_hybrid(user_id, {
        'last_yaku_date': today_str,
        'daily_yaku': result_message,
        'mahjong_yaku_history': yaku_history,
    })
    await grant_backfillable_achievements(
        get_bot(), event, user_id, MAHJONG_ACHIEVEMENT_NAMES
    )
    
    await matcher.send(MessageSegment.at(user_id) + result_message)
