import re
import datetime
import nonebot
import asyncio
import random  
from pathlib import Path  
from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from common.config import GROUPS_FOR_BROADCAST
from .achievements import grant_achievement
PROJECT_ROOT = Path(__file__).resolve().parent.parent 
BIRTHDAY_IMAGE_PATH = PROJECT_ROOT / "data" / "images" / "birthday.png"

# 导入调度器，用于定时任务
try:
    from nonebot_plugin_apscheduler import scheduler
    APS_AVAILABLE = True
except ImportError:
    APS_AVAILABLE = False


from common.data_manager import get_or_create_user, db, User, update_user_assets_hybrid, get_all_users_data

# 生日设置指令
set_birthday_matcher = on_command("设置生日", priority=5, block=True)
@set_birthday_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    group_id = str(event.group_id) # 獲取群號
    birthday_str = args.extract_plain_text().strip()

    # 校验日期格式 (MM-DD)
    if not re.match(r"^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$", birthday_str):
        await matcher.finish("生日格式不对哦！请使用 MM-DD 的格式，比如：07-01")
        return
        
    user_data = get_or_create_user(user_id)
    
    # 使用新的數據結構來儲存生日資訊
    # 讀取舊的設定，如果不存在則創建一個新的空字典
    birthday_settings = user_data.get('birthday_settings', {'birthday': None, 'groups': []})

    # 更新生日日期
    birthday_settings['birthday'] = birthday_str
    
    # 如果當前群組不在已設定的列表中，則添加進去
    if group_id not in birthday_settings['groups']:
        birthday_settings['groups'].append(group_id)

    # 將新的設定更新回資料庫
    update_user_assets_hybrid(user_id, {'birthday_settings': birthday_settings})
    
    await matcher.send(f"年年记住啦！你的生日是每年的 {birthday_str}！到那天，我会在这个群里为你送上祝福的喵~")


# 基于喜好的互动指令
memory_matcher = on_command("年年看我", aliases={"年年还记得我吗"}, priority=5, block=True)
@memory_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    nickname = user_data.get('custom_nickname') or event.sender.card or event.sender.nickname

    usage = user_data.get('command_usage', {})
    
    # 如果没有使用记录
    if not usage:
        await matcher.send(f"呀，是「{nickname}」！我们好像还不怎么熟呢...多和年年说说话吧！")
        return
        
    # 找到使用最多的指令
    fav_command = max(usage, key=usage.get)
    
    response = f"我当然记得你啦，「{nickname}」！"
    if fav_command == '决斗' and usage[fav_command] > 3:
        response += "\n你是不是又手痒了，天天都想找人决斗，真是个好战的家伙！"
    elif fav_command == '炒菜' and usage[fav_command] > 3:
        response += "\n你好像很喜欢吃我做的菜嘛...哼，看在你这么捧场的份上，下次给你多加一条小鱼干！"
    elif fav_command == '签到' and usage[fav_command] > 5:
        response += "\n你每天都来找年年签到，真是个好孩子！不像某些人，总忘了给我带小鱼干...(小声)"
    else:
        response += "\n虽然年年记性不太好，但你的名字和气味，我都好好记在心里哦！"
        
    await matcher.send(response)

# ---
# 定时生日祝福
# ---
if APS_AVAILABLE:
    # 私聊专用祝福
    PRIVATE_BIRTHDAY_WISHES = [
        "（悄悄话）喂...今天是你生日对吧？年年只私下跟你说哦，生日快乐！这我偷偷藏起来的小鱼干，分你一半！",
        "喵~ 生日快乐！今天你就是最特别的两脚兽！有什么愿望吗？告诉年年，说不定...我也实现不了，但听听还是可以的！",
        "嘘...我是偷偷来给你祝福的！生日快乐！不要告诉别人我私下找你哦，不然大家都会来讨要祝福的，那样好麻烦的！",
        "（探头探脑）...那个...两脚兽，听说你今天过生日？好吧，就让你今天摸一下我的尾巴好了...就一下哦！祝你...生日快乐喵！",
        "哈啊——（打哈欠），一大早就被提醒说有个重要的日子...原来是你的生日啊！那...祝你快乐，我继续去睡回笼觉了...（小声）才不是不重视你呢...",
        "这个…是我在后巷探险时顺手捡的，看它亮闪闪的就给你了！才、才不是特意准备的生日礼物！哼，生日快乐啦！",
        "快快快，把你的生日愿望说出来！不说的话…我就用爪子挠你痒痒，直到你说出来为止！生日快乐，快许愿吧！"
    ]

    # 群聊公告祝福
    GROUP_BIRTHDAY_WISHES = [
        "🎉 大家快看！今天可是我们群「{nickname}」的生日！快把你们的祝福都砸向他/她，不够的年年用小鱼干补上！生日快乐喵！",
        "🎂 叮咚！您有一份来自年年的生日速报！今天的主角是「{nickname}」！让我们一起祝他/她生日快乐，天天都有猫撸！",
        "🎊 号外号外！据可靠猫线回报，今天「{nickname}」过生日啦！所有人，暂停水群，一起为寿星献上祝福！",
        "喵！今天是什么特别的日子吗？噢...想起来了，是「{nickname}」的生日！哼，本猫娘才不是特意记住的呢...看在是你生日的份上，大家一起祝他快乐！",
        "今天太阳这么好，和「{nickname}」的生日很配嘛！年年我呀，就大发慈悲地带领大家一起祝你生日快乐！要心怀感激地收下哦！",
        "喂！今天「{nickname}」破壳日对吧？喏，这个是我珍藏的小鱼干（的图片），就当是给大家看的礼物了！「{nickname}」生日快乐，不许说我小气！",
        "听好了！今天是「{nickname}」的生日，所以今天他/她最大！年年宣布，他/她可以吃双份的蛋糕！...我也要一份！大家一起祝「{nickname}」生日快乐喵~"
    ]

    @scheduler.scheduled_job("cron", hour=9, minute=0, id="birthday_check_v2")
    async def birthday_check_v2():
        bot = nonebot.get_bot()
        today_md = datetime.date.today().strftime("%m-%d")

        if not BIRTHDAY_IMAGE_PATH.is_file():
            print(f"[错误] 生日图片未找到，路径: {BIRTHDAY_IMAGE_PATH}")
            return

        image_segment = MessageSegment.image(BIRTHDAY_IMAGE_PATH.as_uri())
        all_users = get_all_users_data()

        for user_data in all_users:
            settings = user_data.get('birthday_settings')
            # 检查用户是否使用了新的生日设定功能
            if not settings or settings.get('birthday') != today_md:
                continue

            user_id = int(user_data['id'])
            
            # 1. 发送私聊祝福
            try:
                private_wish = random.choice(PRIVATE_BIRTHDAY_WISHES)
                private_message = Message(private_wish + image_segment)
                await bot.send_private_msg(user_id=user_id, message=private_message)
                await asyncio.sleep(1) # 增加延迟，防止发送过快
                await grant_achievement(bot, None, str(user_id), "多了一岁的笨蛋")
            except Exception as e:
                print(f"[生日祝福] 向用户 {user_id} 发送私聊祝福失败: {e}")

            # 2. 遍历用户设定的群组，发送群聊祝福
            groups_to_announce = settings.get('groups', [])
            for group_id_str in groups_to_announce:
                try:
                    group_id = int(group_id_str)
                    member_info = await bot.get_group_member_info(group_id=group_id, user_id=user_id, no_cache=True)
                    nickname = member_info.get('card') or member_info.get('nickname')
                    
                    group_wish = random.choice(GROUP_BIRTHDAY_WISHES).format(nickname=nickname)
                    at_user = MessageSegment.at(user_id)
                    group_message = Message(at_user + " " + group_wish + image_segment)
                    
                    await bot.send_group_msg(group_id=group_id, message=group_message)
                except Exception as e:
                    print(f"[生日祝福] 向群 {group_id} 发送给 {user_id} 的祝福失败: {e}")
                # 补偿机制
                try:
                    failure_notice = f"（小声）年年本来想在群（{group_id}）里给你一个惊喜的，但是我好像找不到那个群了...不过！生日快乐！这个祝福只属于你哦！"
                    await bot.send_private_msg(user_id=user_id, message=failure_notice)
                except Exception as e2:
                    print(f"[生日祝福] 发送失败通知给 {user_id} 也失败了: {e2}")
                continue