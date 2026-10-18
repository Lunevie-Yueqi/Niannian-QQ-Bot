import random
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message

from common.data_manager import get_or_create_user, db, User, settle_bribe
from common.config import bot_state
from common.bot_helpers import change_mood_temporarily
from common.data_manager import add_user_memory
from .achievements import grant_achievement

# 贿赂回应文本库
BRIBE_RESPONSES = {
    "small": [
        "就这么点？打发叫花子呢？...算了，蚊子再小也是肉。",
        "（用爪子勉强把小鱼干拨到自己这边）哼，下次多带点。",
        "“我的身价可不止这么点哦。” 年年斜了你一眼，但还是把鱼干收下了。",
        "“哼，区区这点小鱼干就想收买我？” 年年不屑地瞥了你一眼，但还是把小鱼干收下了。",
    ],
    "medium_success": [
        "嗯哼~ 算你有点眼力见。这次就原谅你上次踩到我尾巴的事好了。",
        "年年把小鱼干吃掉，满足地舔了舔嘴唇，尾巴不经意地摇了两下。",
    ],
    "medium_secret": [
        "“还不错嘛。告诉你一个小秘密，我最喜欢别人挠我的下巴了...啊，我什么都没说！”",
        "“看在你这么有诚意的份上...告诉你一个秘密吧，我的尾巴摸起来最舒服了...啊，我什么都没说！”"
    ],
    "large_favor": [
        "这么多！看来你这家伙，也不是那么无可救药嘛。好吧，本猫娘记住你了哦！",
        "你这家伙...总是做些出人意料的事情...这些我就收下了，以后有什么事，可以试着来找我哦。",
        "年年看到【{amount}】条小鱼干，眼睛都亮了！\n“你、你这家伙，还挺上道的嘛...哼，年年对你的好感度稍微提升了一点点哦！”",
    ],
    "large_mood": [
        "（看着成堆的小鱼干，年年原本竖起的毛发慢慢顺了下去）“……好吧，这次就饶了你。下次不许再惹我生气了！”",
       "年年看到你送来【{amount}】条小鱼干，心情似乎好了一点。\n“好吧好吧，看在小鱼干的份上，本猫娘不生气了。”",
    ],
    "huge_favor": [
        "哇！这么多！你是不是把整个鱼塘都搬空了？你这家伙...人还怪好的嘞...以后你就是我罩着的人了！",
        "（震惊）你竟然拿出了整整【{amount}】条小鱼干！\n年年被你如此阔绰的出手惊到了，她红着脸收下小鱼干，小声说：“你...你人还怪好的嘞...以后我会多罩着你一点的...”\n（年年对你的好感度大幅提升了！）",
        "年年看着小鱼干堆成的小山，脸颊微红，小声说：‘...谢谢。’ 声音小到几乎听不见，但她的尾巴已经开心得摇成了风车。"
    ],
    "huge_mood_change": [
        "今天本猫娘心情超好！谁都别想破坏我的好心情！你，对，就是你，快跟我一起玩！"
    ]
}

bribe_matcher = on_command("贿赂年年", aliases={"贿赂"}, priority=5, block=True)

@bribe_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    arg_text = args.extract_plain_text().strip()
    
    try:
        amount = int(arg_text)
        if amount <= 0:
            await matcher.finish("贿赂的金额必须是正数哦！")
            return
    except ValueError:
        await matcher.finish("请输入一个有效的数字金额！格式：/贿赂 [金额]")
        return
        
    user_data = get_or_create_user(user_id)
    
    if user_data['fish_count'] < amount:
        await matcher.finish(f"你想贿赂 {amount} 条小鱼干，但你的口袋里只有 {user_data['fish_count']} 条，不够哦！")
        return
        
    # 彩蛋金额判断
    # 已拥有的成就不重复发放。
    if amount == 520:
        if "直球的爱" not in user_data.get('achievements', []):
            new_favor = user_data.get('favorability', 0) + 15
            settle_bribe(user_id, amount, favor_delta=15)
            # 发放成就
            await grant_achievement(bot, event, user_id, "直球的爱")
            # 记录记忆
            add_user_memory(user_id, 'gift', "一份520小鱼干的特殊心意")
            await matcher.finish("（震惊地看着【520】这个数字）你...你这个两脚兽，知不知道这个数字是什么意思啊？！哼...哼...看在你这么有诚意的份上，我就勉为其难地收下了...心意我领了啦...笨蛋！(好感度+15)")
        else:
            # 如果已经有成就了，给予小幅奖励
            new_favor = user_data.get('favorability', 0) + 5
            settle_bribe(user_id, amount, favor_delta=5)
            await matcher.finish("唔...虽然这个数字很特别，但年年已经明白你的心意啦。这次也谢谢你的小鱼干啦！(好感度+5)")
        return # 处理完毕，必须终止函数

    

    # 常规金额层级判断
    response = ""
    
    if amount < 20:
        settle_bribe(user_id, amount)
        response = random.choice(BRIBE_RESPONSES["small"])
    
    elif amount < 100:
        settle_bribe(user_id, amount)
        if random.random() < 0.7:
            response = random.choice(BRIBE_RESPONSES["medium_success"])
        else:
            response = random.choice(BRIBE_RESPONSES["medium_secret"])
            
    elif amount < 500:
        # 如果年年心情烦躁，有几率被安抚
        if bot_state["current_mood"] == "烦躁" and random.random() < 0.5:
            settle_bribe(user_id, amount)
            await grant_achievement(bot, event, user_id, "情绪操控师") 
            bot_state["current_mood"] = "平静"
            response = random.choice(BRIBE_RESPONSES["large_mood"]) + "\n（年年的心情从【烦躁】变成了【平静】！）"
        else:
            new_favor = user_data.get('favorability', 0) + 1
            settle_bribe(user_id, amount, favor_delta=1)
            response = random.choice(BRIBE_RESPONSES["large_favor"]) + " (好感度+1)"
            
    elif amount < 1000:
        new_favor = user_data.get('favorability', 0) + 5
        settle_bribe(user_id, amount, favor_delta=5)
        # 组合回应文本
        base_response = random.choice(BRIBE_RESPONSES["huge_favor"]) + " (好感度+5)"
        mood_response = random.choice(BRIBE_RESPONSES["huge_mood_change"]) + "（年年进入了持续20分钟的【开心】状态！）"
        response = f"{base_response}\n{mood_response}"
        # 触发临时好心情
        mood_changed = await change_mood_temporarily("开心", 20)
        if not mood_changed:
            response = base_response + "\n年年收下了心意，但这一次，小鱼干没能让她忘掉正在经历的难过。"
        add_user_memory(user_id, 'gift', f"一大笔({amount}条)小鱼干")
    
    else: # 1000及以上金额的巨额贿赂
        final_response_parts = []
        
        # 1. 大幅增加好感度
        new_favor = user_data.get('favorability', 0) + 10
        reward_item = "猫神渔凭" if random.random() < 0.8 else None
        settle_bribe(user_id, amount, favor_delta=10, grant_item=reward_item)
        final_response_parts.append(f"天哪！【{amount}】条小鱼干？！你...你是洗劫了银行为我准备的吗？！(好感度+10)")
        
        # 2. 长时间好心情
        mood_changed = await change_mood_temporarily("开心", 60) # 持续1小时
        if mood_changed:
            final_response_parts.append("年年感到非常开心，这种好心情会持续整整一个小时哦！")
        else:
            final_response_parts.append("年年认真收下了你的心意，但她现在的伤感不是小鱼干可以立刻抹去的。")
        
        # 3. 发放“一掷千金”成就
        await grant_achievement(bot, event, user_id, "一掷千金")
        
        # 4. 有较高几率获得稀有道具“猫神渔凭”
        if reward_item: # 80%的概率获得
            item_name = reward_item
            final_response_parts.append(f"看在你这么大方的份上，这个【{item_name}】就送给你了！使用它可以让你下次钓鱼时获得意想不到的收获哦！(已放入背包)")

        # 5. 记录更深刻的记忆
        add_user_memory(user_id, 'gift', f"一笔高达{amount}条小鱼干的巨款")

        response = "\n".join(final_response_parts)

    await matcher.finish(response)
