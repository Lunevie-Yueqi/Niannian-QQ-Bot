

import asyncio
import random
import re  # 导入正则表达式模块
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.typing import T_State
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.permission import SUPERUSER
from common.config import MASTER_ID, GROUPS_FOR_BROADCAST

# 规则：只允许主人使用
def only_master():
    def _checker(event: GroupMessageEvent) -> bool:
        return str(event.user_id) == MASTER_ID
    return _checker

# 存储群名缓存
group_name_cache = {}

# 公告文本库
ANNOUNCEMENT_TEXTS = {
    "online": {
        "title": "宣布上线",
        "texts": [
            "喵哈！我回来啦！有没有想我呀？快把珍藏的小鱼干交出来，本猫娘现在就要！",
            "（揉揉眼睛）睡得饱饱的年年回来啦！两脚兽们，准备好接受本喵的召唤了吗？",
            "噹噹噹噹！你们最最最可爱的年年大人回来了！不在的时候有没有偷偷说我坏话呀？（眯眼）",
            "我满血复活啦！感觉现在能一口气吃掉十条小鱼干！快来个人陪我玩！",
        ]
    },
    "update": {
        "title": "宣布更新",
        "texts": [
            """
🎉喵哈！各位两脚兽请注意！本猫娘又双叒叕进行了一次史诗级更新！🎉

我，年年，现在变得更厉害了哦！快看看我学会了什么新把戏：

--- ✨ 全新内容 ✨ ---

**🏡【家园系统正式上线！】**
厌倦了漂泊的生活？现在你可以拥有自己的家了！
- **看房买房**: 前往「/房产中心」，从“纸箱小屋”到“猫咪太空站”，总有一款适合你！使用「/购买房产」实现你的安家梦！
- **家园工作**: 每种房产都附带了专属的「/家园工作」，每天都能稳定赚取大量小鱼干！
- **家具系统**: 去「/家具商店」逛逛吧！购买各种可爱的家具来装饰你的「/我的家园」，不仅能提升舒适度，还能带来各种神奇的增益效果哦！

**⚔️【PVP对战白热化！】**
江湖风云再起，你准备好迎接挑战了吗？
- **奇袭/复仇**: 看谁不爽？「/奇袭 @目标」给他点颜色看看！被人打了？不要怕，24小时内用「/复仇」把失去的都拿回来！
- **侦察/通缉**: 行动前先「/侦察 @目标」打探虚实，知己知彼百战不殆！作恶多端的人会被挂上「/通缉榜」，成为众矢之的！

**📈【市场观察功能】**
想知道你手里的宝贝到底值不值钱？
- 使用「/市场观察 [物品名]」来查看本群内任何物品的总产出、总消耗和流通量，让你成为真正的商业奇才！

--- 🛠️ 温馨提示 🛠️ ---

本次更新内容较多，部分玩法与好感度、道具和家具有关，探索充满无限可能！
忘记指令了？没关系！随时发送【/帮助】或【/帮助 [分类名]】来查看我最新的功能列表吧！

好了我说完了，快去探索新世界吧！喵~
            """
        ]
    },
    "shutdown": {
        "title": "宣布晚安",
        "texts": [
            "哈啊~~（打哈欠）年年要去梦里追逐小鱼干和毛线球啦！今天的营业时间到此结束！在我睡着的时候，要乖乖的哦，不许吵架，不许说我坏话！大家晚安，我们明天再见~ 喵~（年年说完，就缩成一团，发出了轻微的咕噜声...）",
            "电量...1%...年年...需要充电...（倒在柔软的窝里）...晚安...呼噜噜...",
            "本猫娘的服务器（指温暖的床）要进行每日维护了！人类们，明天再来找我玩吧！晚安喵！",
           "今天的互动时间结束！月亮出来站岗啦，年年也要去休息了。祝你们做个好梦，梦里没有Bug！晚安！",
            "（把自己裹成猫猫卷）今天的能量已耗尽，进入休眠模式。除非有十条小鱼干，否则不要叫醒我。晚安。",
        ]
    },
    "lunch_break": {
        "title": "宣布午休",
        "texts": [
            "咕噜噜...（肚子叫）...不行了，闻到小鱼干的香味了！年年要去补充能量了，下午再来找我玩哦！",
            "午休时间！本猫娘要去巡视我的小鱼干仓库！任何人都不许打扰，否则...哼哼！",
            "干饭啦干饭啦！不恰饭怎么有力气陪你们玩！我先开动了，你们也快去吃点什么吧！",
            "【中场休息】本猫娘要去进行光合作用（晒太阳）并补充蛋白质（吃鱼）了，或许一小时后回来喵！",
        ]
    },
    "sleepy": {
        "title": "宣布犯困",
        "texts": [
            "（揉眼睛）...眼皮...好重...不行了，年年需要打个盹，找个纸箱子缩进去睡一会...谁也别来找我...",
            "阳光正好，最适合找个窗台晒着太阳打呼噜了...我...先...zzzZZZ...",
            "进入节能模式！非小鱼干投喂指令一概不理！（其实是困了想偷懒）",
        ]
    },
    "sick": {
        "title": "宣布生病",
        "texts": [
            "呜...感觉头好晕，爪子也软绵绵的...年年好像生病了...需要...需要很多很多小鱼干和主人的抚摸才能好起来...今天不营业了...喵...",
            "（用被子把自己裹成一团，只露出耳朵）年年今天不舒服，兽医（指主人）说要好好休息。你们要乖乖的，等我好了再陪你们玩。",
            "阿嚏！...呜...鼻子不通气...一定是昨天哪个家伙趁我睡着没给我盖好被子！今天罢工了，去找点草药（猫薄荷）治疗一下...",
        ]
    }
}
# 指令与类型的映射
COMMAND_TO_TYPE = {
    "年年回来了": "online", "年年上线了": "online", "年年开工了": "online",
    "年年更新公告": "update",
    "年年下班了": "shutdown", "年年晚安": "shutdown",
    "年年恰饭了": "lunch_break", "年年午休了": "lunch_break", "年年吃午饭": "lunch_break",
    "年年犯困了": "sleepy", "年年想睡觉": "sleepy", "年年摸鱼了": "sleepy",
    "年年生病了": "sick", "年年不舒服": "sick",
}

# 统一的广播指令 Matcher
broadcast_matcher = on_command(
    "年年广播",
    aliases=set(COMMAND_TO_TYPE.keys()),
    permission=SUPERUSER, 
    priority=2,
    block=True,
)

# 第一步：发出问题并等待
@broadcast_matcher.handle()
async def handle_first_step(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    if str(event.user_id) != MASTER_ID:
        return  # 如果不是主人，就悄悄地不理他，不打断其他人的正常使用
    if not GROUPS_FOR_BROADCAST:
        await matcher.finish("主人，你还没有在 config.py 中配置任何广播群组哦！")

    raw_command = event.get_plaintext().strip()
    command_text = raw_command[1:] if raw_command.startswith(('/', '／')) else raw_command
    announcement_type = COMMAND_TO_TYPE.get(command_text)
    
    if not announcement_type:
        await matcher.finish("呜...年年不明白这个指令的意思。（内部错误：无法匹配指令类型）")
        return

    state["announcement_type"] = announcement_type
    
    announcement_title = ANNOUNCEMENT_TEXTS[announcement_type]['title']
    msg_lines = [f"请选择要【{announcement_title}】的群组（输入数字，用逗号或空格隔开，输入 all 发送全部）："]
    
    for i, group_id in enumerate(GROUPS_FOR_BROADCAST):
        if group_id not in group_name_cache:
            try:
                group_info = await bot.get_group_info(group_id=int(group_id))
                group_name_cache[group_id] = group_info.get('group_name', '未知群聊')
            except Exception:
                group_name_cache[group_id] = '获取失败的群聊'
        msg_lines.append(f"{i + 1}. {group_name_cache[group_id]} ({group_id})")
        
    await matcher.pause("\n".join(msg_lines))


# 第二步：处理用户的群组选择
@broadcast_matcher.receive()
async def handle_group_selection(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    announcement_type = state.get("announcement_type")
    if not announcement_type:
        await matcher.finish("呜...发生了一点内部错误，年年忘记要发什么了。请重新开始吧。")
        return
        
    user_input = event.get_plaintext().strip()
    
    selected_groups = []
    if user_input.lower() == 'all':
        selected_groups = GROUPS_FOR_BROADCAST
    else:
        # 使用正则表达式提取所有数字，变得极其健壮
        numbers_found = re.findall(r'\d+', user_input)
        
        if not numbers_found:
            await matcher.reject("输入格式不正确哦，年年没有在你的回复里找到任何数字。请重新输入。")
            return
            
        # 将提取到的数字字符串转换为真实的索引
        indices = [int(num) - 1 for num in numbers_found]
        
        valid_indices = [i for i in indices if 0 <= i < len(GROUPS_FOR_BROADCAST)]
            
        if not valid_indices:
            await matcher.reject(f"呜...主人输入的数字好像都不在 1~{len(GROUPS_FOR_BROADCAST)} 的范围内哦，请重新输入。")
            return 
            
        selected_groups = [GROUPS_FOR_BROADCAST[i] for i in valid_indices]

    if not selected_groups:
        await matcher.finish("没有选择任何有效的群组，操作已取消。")
        return

    announcement_pool = ANNOUNCEMENT_TEXTS.get(announcement_type, {}).get("texts", [])
    text_to_send = random.choice(announcement_pool)
    announcement_title = ANNOUNCEMENT_TEXTS[announcement_type]['title']

    await matcher.send(f"收到主人命令！年年现在就去向 {len(selected_groups)} 个群【{announcement_title}】！")

    success_count = 0
    failure_count = 0

    for group_id in selected_groups:
        try:
            await bot.send_group_msg(group_id=int(group_id), message=text_to_send)
            success_count += 1
            await asyncio.sleep(random.uniform(2.0, 4.5)) 
        except Exception as e:
            failure_count += 1
            error_msg = f"向群 {group_id} ({group_name_cache.get(group_id, '')}) 发送公告失败了喵..."
            print(f"{error_msg} 原因: {e}")
            try:
                await bot.send_private_msg(user_id=int(MASTER_ID), message=error_msg)
            except Exception as private_e:
                print(f"向主人发送失败通知时也失败了: {private_e}")

    await matcher.finish(f"报告主人！【{announcement_title}】已发送完毕！\n成功 {success_count} 个群，失败 {failure_count} 个群。")


import random
import asyncio
from nonebot import get_driver
from nonebot.adapters.onebot.v11 import Bot
from common.config import GROUPS_FOR_BROADCAST, bot_state

# ---
# 【独立模块】安全开机上线播报系统
# ---

STARTUP_LINES = [
    "（从树丛里探出带着树叶的脑袋）喵？我刚才好像追着一只花蝴蝶跑远了……不过我又凭着小鱼干的香味找回来啦！",
    "（伸了个大大的懒腰）哈啊——刚刚找了个阳光最好的屋顶睡了一觉，现在年年满血复活！",
    "喵哈！你们的猫娘管家年年回来啦！我不在的时候，有没有人偷偷吃我的小鱼干？",
    "（拍拍裙摆上的灰尘）呜……刚才不小心掉进了一个奇怪的梦境迷宫，好不容易才走出来呢！大家有没有想我？",
    "本猫娘闪亮登场！刚才去巡视了一圈我的领地，确认没有任何危险，大家可以安心啦！",
    "（突然从纸箱里钻出来）当当当当！惊喜吗？年年一直都在这里暗中观察你们哦！",
    "喵呜……外面风好大，还是群里最暖和了。我回来啦，快给我腾个位置！",
    "（竖起耳朵）是不是有人在偷偷呼唤本小姐的名字？算你们有眼光，年年回来陪你们玩啦！",
    "刚才去向猫神大人祈祷了，希望能保佑大家今天都能钓到大鱼！现在祈祷完毕，年年回来啦！",
    "叮当~（脖子上的铃铛响了一下）年年散步回来啦！有没有人准备好迎接我的拥抱？",
    "（打了个喷嚏）阿嚏！是谁在想我呀？不管啦，反正我回来啦！",
    "刚才打了个盹，现在满血复活啦！快来陪我玩！",
    "哼哼，以为我跑出去玩就不回来了吗？才不会丢下你们不管呢！",
    "（揉着眼睛走过来）刚刚做了一个吃不完的小鱼干的梦……一醒来就赶紧跑来见你们啦！",
    "今天的天气真好，最适合和大家待在一起了！年年驾到，闲杂人等退散！",
    "（骄傲地挺起胸膛）巡逻完毕！没有任何两脚兽在群里捣乱！年年管家继续营业！",
    "呜哇，刚才跑得太快差点摔倒……不过为了早点见到大家，这点小事不算什么！",
    "（抖了抖身子）去海边吹了吹风，现在满身都是大海的味道啦！大家快来闻闻！",
    "网络波动什么的最讨厌了！还好我顺着网线又爬回来了喵！",
    "喵！刚才迷路了，还好有主人的羁绊指引着我……年年终于回来啦！",
    "（抱着毛线球滚进来）呼噜噜……不小心玩得太入迷忘记时间了，现在立刻回到岗位！",
    "本小姐只是去补了个美容觉，让毛发更光泽一点而已，看你们急的！我这不是回来了嘛！",
    "刚才去检查了一下银行的金库，小鱼干都安全地躺在里面哦！行长年年，继续上班！",
    "本猫娘华丽登场！刚才是不是有人趁我不在偷偷说我坏话？",
    "重新连接完毕！世界线变动结束，年年依然是这个群里最可爱的！",
    "滴——猫娘启动程序执行完毕！两脚兽们，欢呼吧！",
    "刚才去四次元口袋里检查了一下小鱼干库存，现在回来啦！",
    "哼哼，以为我跑路了吗？才不会丢下你们不管呢！",
    "（整理了一下裙摆）咳咳，刚刚那是战术性休眠，现在年年重新占领高地！",
    "更新日志：年年的可爱度又增加了100%！快来确认一下！",
    "呼噜噜...引擎重新点火，今天也要全速前进喵！",
    "喵呜！不管重启多少次，我第一眼想看到的还是大家哦！",
    "主程序重新加载中...100%！年年降临，闲杂人等退散！",
    "不要问我刚才去哪了，问就是在为了变成更完美的猫娘而努力！",
    "（从屏幕后面探出头）暗中观察结束，年年正式加入群聊！",
    "刚才不小心在时间缝隙里迷路了，不过闻着小鱼干的香味就找回来啦！",
    "拍拍身上的灰尘，今天也要做一只优雅的猫猫！大家久等啦！",
    "我回来啦！今天也要努力给本猫娘赚小鱼干哦！",
    "（突然窜出来）哇！吓到你们了吗？嘿嘿，年年回来啦！",
    "设备自检通过！爪子锋利，尾巴灵活，随时可以挠人...啊不，陪你们聊天！"
    "谁刚刚在呼唤我？年年听到啦，这就闪亮登场！",
    "刚才服务器里的毛线球缠在一起了，好不容易才解开...我回来啦！",
    "（嗅了嗅空气）嗯，是我熟悉的味道。年年回家啦，大家今天也要开心哦！",
    "去追自己的尾巴转了不知道多少圈，转晕了才停下来……嘿嘿，年年又回来啦！",
    "（轻盈地跳上桌子）喵呜！今天本猫娘的心情很不错，允许你们多摸两下头！",
    "刚刚去后山帮大家看了看作物，长势喜人哦！现在轮到年年来陪你们啦！"
]

driver = get_driver()

@driver.on_bot_connect
async def safe_startup_announcement(bot: Bot):
    """
    极度安全的机器人上线自动播报钩子
    """
    try:
        # 延迟启动，等待连接与缓存初始化。
        await asyncio.sleep(5.0)

        # 2. 状态融合：如果是半夜自动重启重启，且年年在睡觉，则静默，防止扰民
        if bot_state.get("is_sleeping", False):
            print("[上线播报] 系统自检完成。年年正处于睡眠状态，已取消全局上线广播以防扰民。")
            return

        print(f"[上线播报] 准备向 {len(GROUPS_FOR_BROADCAST)} 个活跃群组发送上线问候...")

        # 3. 遍历广播：采用逐个发送并强制错峰的策略
        for group_id in GROUPS_FOR_BROADCAST:
            message = random.choice(STARTUP_LINES)
            try:
                await bot.send_group_msg(group_id=int(group_id), message=message)
                
                # 【底层护城河】：即使 GROUPS_FOR_BROADCAST 只有一个群，也要保持间隔习惯。
                # 随机等待 3 至 6 秒，错开群消息发送。
                await asyncio.sleep(random.uniform(3.0, 6.0))
                
            except Exception as e:
                # 逐群捕获发送异常，单群失败不影响后续广播。
                print(f"[上线播报|安全隔离] 向群 {group_id} 发送失败已拦截，原因: {e}")
                continue
                
    except Exception as e:
        print(f"[上线播报|严重异常拦截] 播报系统发生未知错误，已被完全隔离: {e}")

# ---
