import random
import datetime
from nonebot import get_bot, on_command
from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageSegment
from nonebot.matcher import Matcher


from common.data_manager import get_or_create_user, update_user_assets_hybrid, db, User
from plugins.achievements import (
    grant_backfillable_achievements,
    record_achievement_event,
)


FORTUNE_ACHIEVEMENT_NAMES = {
    "签筒记住了你的手", "坏天气也没有失约"
}

# 占卜数据
fortunes = {
    "大吉": [
        "你会像找到了猫薄荷的猫咪一样，开心一整天！宜：摸鱼、喝奶茶、买买买。",
        "今天运气爆棚！走路都能捡到小鱼干！宜：尝试新事物、告白。",
        "神明都在祝福你！做什么事都顺风顺水！宜：学习、工作、签到。",
    ],
    "中吉": [
        "是平稳顺利的一天，就像在午后阳光下打盹一样惬意。宜：散步、听音乐。",
        "会有一点意想不到的小惊喜发生哦！也许是晚饭加餐？宜：帮助他人、整理房间。",
        "今天的努力会得到回报，加油干吧，两脚兽！宜：挑战难题、玩游戏。",
    ],
    "小吉": [
        "还算不错的一天，但也要小心别乐极生悲踩到自己的尾巴。宜：保持微笑、联系朋友。",
        "可能会遇到一些小小的选择，但凭你的直觉一定能选对！宜：计划未来、吃顿好的。",
        "今天适合安静地做自己的事，会很有收获。宜：阅读、看电影。",
    ],
    "凶": [
        "呜...今天出门可能会被雨淋湿，记得带伞！忌：熬夜、忘记喂猫。",
        "要小心保管自己的东西，不然可能会像年年藏的玩具一样神秘失踪。忌：粗心大意、玩危险游戏。",
        "感觉有点提不起精神...今天还是早点回家休息吧。忌：外出、争吵。",
    ],
    "大凶": [
        "今天水逆！做什么事都可能出错！最好抱着年年哪都别去！忌：所有事！",
        "走路要小心，不要像年年一样踩到自己的尾巴哦！忌：投资、快跑、爬高。",
        "可能会和别人发生一些小摩擦...冷静，冷静，学学猫咪的优雅！忌：口出恶言、冲动消费。",
    ]
}

# 指令处理器
fortune_matcher = on_command("今日运势", aliases={"占卜"}, priority=5, block=True)

@fortune_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    today_str = str(datetime.date.today())

    # 1. 检查今天是否已经占卜过
    if user_data.get('last_fortune_date') == today_str and user_data.get('daily_fortune'):
        await grant_backfillable_achievements(
            get_bot(), event, user_id, FORTUNE_ACHIEVEMENT_NAMES
        )
        await matcher.send(MessageSegment.at(user_id) + f"你今天已经占卜过啦！\n{user_data['daily_fortune']}")
        return

    # 2. 如果没有，就进行占卜
    luck_level = random.choice(list(fortunes.keys()))
    luck_desc = random.choice(fortunes[luck_level])

    result_message = (
        f"年年闭上眼睛，挥动猫爪为你占卜...喵！\n"
        f"今天的运势是【{luck_level}】！\n"
        f"{luck_desc}"
    )

    # 3. 将结果存入数据库
    fortune_history = list(user_data.get('fortune_history') or [])
    fortune_history.append(luck_level)
    update_user_assets_hybrid(user_id, {
        'last_fortune_date': today_str,
        'daily_fortune': result_message,
        'fortune_history': fortune_history,
    })
    if (
        luck_level == "大凶"
        and len(set((user_data.get('daily_tasks') or {}).get('completed_tasks', []))) >= 5
    ):
        record_achievement_event(
            user_id,
            "daily_bad_fortune_full_clear",
            {"date": today_str},
        )
    await grant_backfillable_achievements(
        get_bot(), event, user_id, FORTUNE_ACHIEVEMENT_NAMES
    )
    
    # 4. 发送结果
    await matcher.send(MessageSegment.at(user_id) + result_message)
