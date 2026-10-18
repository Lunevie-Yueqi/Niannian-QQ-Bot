import random
import datetime
import asyncio
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.typing import T_State
from nonebot.adapters.onebot.v11 import (
    Bot,
    Message,
    GroupMessageEvent,
    MessageSegment,
)

# 相对路径导入
from common.data_manager import db, User, get_or_create_user, increase_daily_popularity, produce_item, consume_item, log_item_stats, update_user_assets_hybrid, get_group_blessing_effect
from common.config import bot_state
from .achievements import grant_achievement


def _rare_adventure_chance(event: GroupMessageEvent, base_chance: float) -> float:
    """仅应用当前群的永久稀有掉落祝福。"""
    bonus = float(get_group_blessing_effect(
        str(event.group_id), "adventure_rare_bonus", 0.0
    ))
    return min(1.0, max(0.0, base_chance + bonus))

# 探险会话：handle 接收指令，receive 处理后续选择。
adventure_matcher = on_command("探险", priority=5, block=True)

# 第一步：使用 handle() 發出第一個問題
@log_item_stats
@adventure_matcher.handle()
async def adventure_start(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State): # 增加 bot 和 event 参数
    """
    这个处理器只会在指令第一次被触发时运行。
    它的任务是发送初始讯息，并设定好状态，然后等待 receive() 处理器接收回复。
    """

    # 每日探险次数限制
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    today_str = str(datetime.date.today())

    # 在检查次数之前，先增加人气值
    # 只要用户尝试开始探险，就算一次有效的人气互动
    increase_daily_popularity(user_id, str(event.group_id))
    # ---

    # 检查日期，如果不是今天，就重置计数器
    if user_data.get('last_adventure_date') != today_str:
        user_data['daily_adventure_count'] = 0
        user_data['last_adventure_date'] = today_str

    daily_limit = 1 + int(get_group_blessing_effect(
        str(event.group_id), "adventure_daily_bonus", 0
    ))
    # 检查探险次数是否已达本群祝福修正后的上限
    if user_data.get('daily_adventure_count', 0) >= daily_limit:
        await matcher.finish(MessageSegment.at(user_id) + f"今天的探险时间结束啦！本群今天可以和年年进行 {daily_limit} 次探险，我们明天再一起玩吧！")
        return

# 次数未达上限，计数+1并更新数据库
    user_data['daily_adventure_count'] += 1
    start_payload = {
        'daily_adventure_count': user_data['daily_adventure_count'], 
        'last_adventure_date': today_str
    }
    # 限制功能结束

    # 检查背包中是否有“藏宝图碎片”
    inventory = user_data.get('inventory', [])
    if "藏宝图碎片" in inventory:
        # 如果有碎片，给予不同的开场白和新的剧情分支
        inventory.remove("藏宝图碎片") # 消耗一个碎片
        start_payload['inventory'] = inventory
        update_user_assets_hybrid(user_id, start_payload)
        
        state["step"] = "treasure_map_start" # 设置本次探险的剧情起点
        await matcher.send(
            "你拿出了一张【藏宝图碎片】，年年看到后眼睛一亮！“这个地方我好像知道在哪！”\n"
            "在年年的带领下，你们绕过了寻常的小路，来到了一处被藤蔓覆盖的古老神龛前。\n"
            "神龛的石座上放着一个【古朴的钱袋】，旁边还插着一把【生锈的铁匕首】。\n\n"
            "你要调查哪一个？\n"
            "请回复【钱袋】或【匕首】"
        )
        return 

    # 普通剧情
    update_user_assets_hybrid(user_id, start_payload)
    state["step"] = "choose_path"
    await matcher.send(
        "你和年年一起来到了一个分岔路口。\n"
        "左边是一条【幽深的小巷】，隐约能听到一些奇怪的声响。\n"
        "右边通往【废弃的仓库】，门半开着，似乎可以进去看看。\n\n"
        "正前方是一扇【生锈的铁门】，门上贴着褪色的警告标志，似乎通往地下。\n\n"
        "你们要去哪里？\n"
        "请回复【小巷】、【仓库】或【铁门】"
    )

# 第二步：使用 receive() 處理後續所有的對話
@adventure_matcher.receive()
async def adventure_logic(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    """
    這個處理器會接收在 handle() 之後的所有使用者回覆。
    我們透過 state 中的 "step" 來判斷和推進劇情。
    """
    user_id = str(event.user_id)
    user_choice = event.get_plaintext().strip().lower()
    step = state.get("step")

# 处理藏宝图碎片的后续剧情 )
    if step == "treasure_map_start":
        user_data = get_or_create_user(user_id)
        if user_choice in ["钱袋", "錢袋"]:
            # 设置65%的概率成功，35%的概率失败
            if random.random() < 0.65:
                # 成功的奖励调整为120~180
                found_fish = random.randint(120, 180)
                new_fish_count = user_data['fish_count'] + found_fish
                update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
                produce_item("小鱼干", found_fish) # 补充记录
                await matcher.finish(f"你小心翼翼地拿起了钱袋，入手沉甸甸的！打开一看，里面装满了闪亮的小鱼干！\n【大丰收！获得了 {found_fish} 条小鱼干！】")
            else:
                # 失败则血本无归
                await grant_achievement(bot, event, user_id, "被老鼠截胡啦！")
                await matcher.finish("你兴奋地打开钱袋，结果发现里面空空如也，底部只有一个小洞...看来宝藏早就被老鼠搬走了。\n【你的藏宝图碎片打了水漂...】")

        elif user_choice in ["匕首"]:
            if random.random() < _rare_adventure_chance(event, 0.1):
                # 成功分支
                new_favor = user_data['favorability'] + 5
                inventory = user_data.get('inventory', [])
                inventory.append("真·猫神的祝福") # 给予一个强力Buff
                update_user_assets_hybrid(user_id, {
                    'favorability': new_favor,
                    'inventory': inventory,
                })
                produce_item("真·猫神的祝福", 1) 
                await grant_achievement(bot, event, user_id, "猫神附体")
                await matcher.finish("年年拦住了你，她似乎认识这把匕首。“这是猫神曾经的武器...” 她虔诚地拜了拜，匕首化作一道光芒，融入了你的体内。\n【你获得了极为强大的“真·猫神的祝福” x 1！】\n年年对你的敬畏之心更深了。(好感度+5)")
            else:
                # 失败分支，给予安慰奖
                consolation_fish = random.randint(20, 80)
                new_fish_count = user_data['fish_count'] + consolation_fish
                update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
                produce_item("小鱼干", consolation_fish) # 补充记录
                await matcher.finish(f"你伸手去拿匕首，但它在你触碰到的瞬间化为了尘埃，只在原地留下了一小堆闪着微光的小鱼干。\n【匕首的风化让你感到惋惜，但你获得了“安慰奖” {consolation_fish} 条小鱼干。】")
        else:
            await matcher.reject("请输入【钱袋】或者【匕首】哦？")
        return # 结束处理

    # 劇情分支判斷

    if step == "choose_path":
        if user_choice == "小巷":
            state["step"] = "alley_encounter"
            # 使用 reject() 发送新问题，并等待下一次输入。
            await matcher.reject(
                "你们走进了小巷，发现一只橘猫正霸占着一个垃圾桶，警惕地看着你们。\n\n"
                "你要怎么做？\n"
                "1. 【拿出小鱼干】\n"
                "2. 【让年年和它交涉】\n"
                "3. 【绕开它】"
                "4. 【使用决斗幸运符威吓它】(需拥有道具)"
            )
        elif user_choice == "仓库":
            state["step"] = "warehouse_find"
            # 使用 reject() 發送新問題，並保持對話等待下一次輸入
            await matcher.reject(
                "你们溜进了废弃的仓库，里面堆满了杂物。\n"
                "年年好奇地在一个【生锈的工具箱】上踩来踩去，发出‘哐当’的声响。\n"
                "不远处的角落里，有一个看起来很旧的【木箱】和一个闪闪发亮的【金属盒】。\n\n"
                "你们要调查哪个？\n"
                "请回复【工具箱】、【木箱】或【金属盒】"
            )
        elif user_choice in ["铁门", "鐵門"]:
            state["step"] = "gate_choice"
            await matcher.reject(
                "你们走近铁门，发现上面的警告标志写着‘生物实验区，禁止入内’。年年看到这些字，尾巴不安地缠绕起来，但眼神里又有一丝好奇。\n\n"
                "你要怎么做？\n"
                "1. 【强行打开】\n"
                "2. 【算了，太危险了】"
            )
        else:
            await matcher.reject("请输入【小巷】、【仓库】或者【铁门】哦？")

    # 處理小巷分支的後續回覆
    elif step == "alley_encounter":
        user_data = get_or_create_user(user_id)
        favor = user_data['favorability']
        if user_choice in ["拿出小鱼干", "1", "1."]:
            if user_data['fish_count'] >= 10:
                inventory = user_data.get('inventory', [])
                inventory.append("决斗幸运符")
                update_user_assets_hybrid(user_id, {
                    'fish_count': user_data['fish_count'] - 10,
                    'favorability': user_data['favorability'] + 1,
                    'inventory': inventory,
                })
                consume_item("小鱼干", 10) # 补充记录
                produce_item("决斗幸运符", 1) 
                await grant_achievement(bot, event, user_id, "熟练的交保护费技巧")
                await matcher.finish("橘猫看到小鱼干，态度立刻软化了下来。它开心地吃完后，从爪子下拨拉出一个破旧的护身符作为谢礼。\n【获得了“决斗幸运符” x 1！】\n年年看起来很高兴你这么友善。(好感度+1)")
            else:
                await matcher.finish("你摸了摸口袋，发现小鱼干不够分给它...橘猫不屑地“喵”了一声，扭头走掉了。")
        elif user_choice in ["让年年和它交涉", "2", "2."]:
            if favor > 30:
                found_fish = random.randint(10, 20)
                new_fish_count = user_data['fish_count'] + found_fish
                update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
                produce_item("小鱼干", found_fish) # 补充记录
                await grant_achievement(bot, event, user_id, "这片街区本喵罩了")
                await matcher.finish(f"年年挺起胸膛，用猫猫语和对方交谈了一番。原来橘猫是这片的老大！它很欣赏年年的勇气，决定分你们一些它珍藏的宝藏。\n【获得了 {found_fish} 条小鱼干！】")
            else:
                new_favor = user_data['favorability'] - 3
                update_user_assets_hybrid(user_id, {'favorability': new_favor})
                await matcher.finish("年年有些害怕，小声地“喵”了几声，结果被橘猫的气势压倒了。你们只好灰溜溜地跑开了。\n年年似乎有点失落。(好感度-3)")
        elif user_choice in ["绕开它", "3", "3."]:
            await matcher.finish("你们小心翼翼地从旁边溜了过去，虽然什么都没发生，但安全第一嘛。")
        # 使用道具的选项
        elif user_choice in ["使用决斗幸运符威吓它", "4", "4."]:
            inventory = user_data.get('inventory', [])
            if "决斗幸运符" in inventory:
                inventory.remove("决斗幸运符")
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                if random.random() < 0.7:
                     found_fish = random.randint(40, 60)
                     new_fish_count = user_data['fish_count'] + found_fish
                     update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
                     await grant_achievement(bot, event, user_id, "猫神护体！退退退！")
                     await matcher.finish(f"你拿出了【决斗幸运符】，它散发出奇特的光芒！橘猫被这股气势吓到，炸着毛丢下它守护的宝藏逃跑了！\n【威吓成功！获得了 {found_fish} 条小鱼干！】")
                else:
                     await matcher.finish("你拿出了【决斗幸运符】，但它今天好像睡着了，一点反应都没有...橘猫嘲笑地看了你一眼，大摇大摆地走开了。\n【威吓失败了...】")
            else:
                await matcher.reject("你的背包里没有【决斗幸运符】哦，请重新选择！")

        else:
            await matcher.reject("请输入【拿出小鱼干】(或1)、【让年年和它交涉】(或2)、或【绕开它】(或3) 哦。")

    # 處理倉庫分支的後續回覆
    elif step == "warehouse_find":
        user_data = get_or_create_user(user_id)
        favor = user_data['favorability']
        if user_choice in ["工具箱"]:
            inventory = user_data.get('inventory', [])
            if "结实的撬棍" in inventory:
                await matcher.finish("这个工具箱已经被你翻遍啦，里面只剩下一些生锈的钉子。年年用爪子拨弄着它们，似乎觉得可以当成玩具。")
                return

            loot_item = "结实的撬棍"
            inventory.append(loot_item)
            update_user_assets_hybrid(user_id, {'inventory': inventory})
            produce_item(loot_item, 1)
            await grant_achievement(bot, event, user_id, "物理学圣剑的传承")

            await matcher.finish(
                f"你打开了生锈的工具箱，里面除了一些没用的零件，你还发现了一根沉甸甸的撬棍，看起来非常结实。\n"
                f"【你获得了道具：{loot_item}！】\n"
                f"年年用小鼻子蹭了蹭它，说：“这个硬邦邦的家伙，也许能用来撬开什么东西？比如装满小鱼干的罐头！”"
            )
        if user_choice == "木箱":
            luck_chance = 0.6 + (favor * 0.005)
            mood_effect_text = ""
            if bot_state["current_mood"] == "开心":
                luck_chance += 0.15
                mood_effect_text = "因为年年今天心情很好，她哼着歌，幸运值UP！"
            elif bot_state["current_mood"] == "烦躁":
                luck_chance -= 0.15
                mood_effect_text = "年年今天有点烦躁，她不耐烦地一脚踢开了箱子..."
            if mood_effect_text:
                await matcher.send(mood_effect_text)
                await asyncio.sleep(1.5)
            if random.random() < luck_chance:
                found_fish = random.randint(50, 100)
                new_fish_count = user_data['fish_count'] + found_fish
                update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
                produce_item("小鱼干", found_fish) # 补充记录产出
                await matcher.finish(f"你和年年合力打开了箱子，里面竟然藏着一大袋小鱼干！\n【获得了 {found_fish} 条小鱼干！】")
            else:
                # 引入真正的惩罚机制
                await grant_achievement(bot, event, user_id, "开箱鬼才") 
                lost_fish = random.randint(20, 40)
                lost_favor = random.randint(2, 5)
                
                new_fish_count = user_data['fish_count'] - lost_fish
                if new_fish_count < 0: new_fish_count = 0 # 避免小鱼干变成负数
                
                new_favor = user_data['favorability'] - lost_favor
                
                update_user_assets_hybrid(user_id, {'fish_count': new_fish_count, 'favorability': new_favor})
                consume_item("小鱼干", lost_fish) # 补充记录消耗
                
                await matcher.finish(
                    f"结果“嘭”的一声，从里面弹出来一个弹簧小丑！\n"
                    f"吓得你和年年抱在了一起，慌乱中你发现口袋里少了 {lost_fish} 条小鱼干！年年也因为受惊对你有些不满。\n"
                    f"（好感度-{lost_favor}，失去了 {lost_fish} 条小鱼干）"
                )

        elif user_choice == "金属盒":
            if favor < 10:
                await matcher.finish("你试图打开金属盒，但它锁得很紧。年年在一旁看着，似乎并不想帮忙。你们只好放弃了。")
            else:
                # 剧情推进，设置新的步骤
                state["step"] = "comfort_or_loot" 
                await matcher.reject(
                    "金属盒上了锁，但你发现年年正用她的爪子在锁芯里鼓捣着...“咔哒”一声，盒子开了！\n"
                    "里面是一本旧相册，记录着一只小猫和它过去主人的点点滴滴。你们静静地看完了相册，感觉内心十分温暖。\n\n"
                    "年年眼眶湿润，她用小鼻子嗅了嗅，指了指金属盒下压着的一块【松动的地板】。\n\n"
                    "此刻，你要怎么做？\n"
                    "1. 【安慰年年】\n"
                    "2. 【撬开地板】"
                )
        else:
            await matcher.reject("请输入【工具箱】、【木箱】或者【金属盒】哦？")

    elif step == "comfort_or_loot":
        user_data = get_or_create_user(user_id)
        if user_choice in ["安慰年年", "1", "1."]:
            # 检查是否已经触发过此事件
            if not user_data.get('comforted_nian_at_warehouse', False):
                # 首次触发：高额奖励，获得道具，并设置旗帜
                favor_gain = random.randint(8, 15)
                new_favor = user_data['favorability'] + favor_gain
                
                sentimental_item = "褪色的猫咪项圈"
                inventory = user_data.get('inventory', [])
                inventory.append(sentimental_item)
                
                # 一次性更新所有数据，包括新的旗帜
                update_user_assets_hybrid(user_id, {
                    'favorability': new_favor, 
                    'inventory': inventory,
                    'comforted_nian_at_warehouse': True
                })
                produce_item(sentimental_item, 1)
                await grant_achievement(bot, event, user_id, "比财宝更重要的温度")
                
                await matcher.finish(
                    f"你没有急着寻宝，而是伸出手，温柔地摸了摸年年的头。年年愣了一下，随后把头埋进你的怀里，发出了轻微的咕噜声。\n"
                    f"“……谢谢你。”\n"
                    f"地板下似乎没什么财宝，只有一个【{sentimental_item}】，但你觉得此刻的温暖远比财宝更重要。\n"
                    f"（年年对你的好感度提升了 {favor_gain} 点！）"
                )
            else:
                # 重复触发：小额奖励，不同文本，不给道具
                favor_gain = 1
                new_favor = user_data['favorability'] + favor_gain
                update_user_assets_hybrid(user_id, {'favorability': new_favor})
                
                await matcher.finish(
                    "你再次温柔地安慰了年年。她似乎很珍视这份回忆，安静地靠在你身边，用小脑袋蹭了蹭你的手，然后用眼神示意你们继续探索别的地方吧。\n"
                    f"（年年很喜欢你的温柔，好感度+{favor_gain}）"
                )
        elif user_choice in ["撬开地板", "2", "2."]:
            await matcher.send("你用随身带着的工具撬开了松动的地板，发现下面藏着一个用油布包裹的小包。")
            await asyncio.sleep(2)
            
            # 引入 20% 的负面事件
            if random.random() < 0.20:
                if random.random() < 0.5:
                    # 惩罚一：扣除好感度 (0~5点)
                    lost_favor = random.randint(0, 5)
                    new_favor = user_data['favorability'] - lost_favor
                    update_user_assets_hybrid(user_id, {'favorability': new_favor})
                    await matcher.finish(
                        f"你满怀期待地打开包裹，里面却突然喷出一股难闻的刺鼻粉尘！\n"
                        f"“阿嚏！”年年被呛得连打了几个喷嚏，眼睛红红地、不开心地瞪了你一眼。\n"
                        f"（寻宝失败，年年对你的鲁莽感到生气，好感度-{lost_favor}）"
                    )
                else:
                    # 惩罚二：掉落小鱼干 (10~50条)
                    lost_fish = random.randint(10, 50)
                    new_fish_count = max(0, user_data['fish_count'] - lost_fish) # 防止扣成负数
                    update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
                    consume_item("小鱼干", lost_fish)
                    await matcher.finish(
                        f"你打开包裹，结果里面竟然是一群贪吃的老鼠！\n"
                        f"老鼠们四散奔逃，慌乱中不仅没留下宝贝，还顺走了你口袋里的 {lost_fish} 条小鱼干！\n"
                        f"（寻宝失败，失去了 {lost_fish} 条小鱼干）"
                    )
                return # 确保触发负面事件后结束本次执行

            # 80% 的概率成功获得物资，调整生命药水的实际期望为 20%
            loot_pool = [
                ("多汁的兽肉", 2),
                ("龙骨草种子", 1),
                ("奇怪的矿石", 2),
                ("生命药水", 1)
            ]
            
            # 权重分配：80%成功率 * 25%权重 = 20%整体获取生命药水的概率
            weights = [35, 15, 25, 25] 
            chosen_loot, quantity = random.choices(loot_pool, weights=weights, k=1)[0]
            
            inventory = user_data.get('inventory', [])
            for _ in range(quantity):
                inventory.append(chosen_loot)
            
            update_user_assets_hybrid(user_id, {'inventory': inventory})
            produce_item(chosen_loot, quantity)
            
            await matcher.finish(
                f"你打开了小包，里面装的并不是金银财宝，而是一些被精心保存的物资。\n"
                f"【你获得了「{chosen_loot}」x{quantity}！】\n"
                f"年年看着这些东西说：“看来以前住在这里的人，也是个很会生活的人呢。”"
            )
        else:
            await matcher.reject("请输入【安慰年年】(或1) 或者【撬开地板】(或2) 哦？")

    elif step == "gate_choice":
        if user_choice in ["强行打开", "1", "1."]:
            state["step"] = "corridor_choice"
            await matcher.reject(
                "你用力拉开沉重的铁门，一股混合着臭氧和灰尘的冷风扑面而来。门后是一条狭长的、由金属构成的走廊，墙壁上的灯明明灭灭，深处传来微弱的通风风扇声。\n"
                "年年抓着你的衣角，小声说：“这里…我好像来过…”\n\n"
                "你们要？\n"
                "1. 【深入探索】走廊深处\n"
                "2. 【检查入口】附近的办公桌"
            )
        elif user_choice in ["算了，太危险了", "2", "2."]:
            await matcher.finish("“嗯…安全第一！”年年赞同地点了点头。你们决定不再冒险，转身离开了这扇神秘的铁门。")
        else:
            await matcher.reject("请输入【强行打开】(或1) 或者【算了，太危险了】(或2) 哦？")

    elif step == "corridor_choice":
        user_data = get_or_create_user(user_id)
        if user_choice in ["深入探索", "1", "1."]:
            # 进入后续剧情选择。
            state["step"] = "lab_main_hall"
            await matcher.reject(
                "你们绕过布满灰尘的办公桌，走向走廊深处。空气中弥漫着臭氧和尘埃混合的冰冷气味，年年甚至不安地抓紧了你的衣角…”\n"
                "“呜…这里好安静…”她的小爪子紧紧抓着你的裤腿，尾巴不安地扫动着。\n"
                "走廊尽头，是一扇巨大的圆形防爆门，像一只紧闭的钢铁巨眼。门上冰冷的警示灯早已熄灭，旁边有一个满是划痕的ID卡验证器。\n\n"
                "你要怎么做？\n"
                "1. 【用找到的ID卡试试】(需要“损坏的研究员ID卡”)\n"
                "2. 【和年年一起使劲推】\n"
                "3. 【算了，感觉好可怕，我们回去吧】"
            )
        elif user_choice in ["检查入口", "2", "2."]:
            # 原有剧情保持不变，但增加一个后续提示
            inventory = user_data.get('inventory', [])
            if "损坏的研究员ID卡" in inventory:
                 await matcher.finish("你已经仔细检查过这张桌子了，除了那张旧卡片，只有一堆没用的废纸。年年打了个哈欠，似乎在催你继续往前走。")
                 return
                 
            item_name = "损坏的研究员ID卡"
            inventory.append(item_name)
            update_user_assets_hybrid(user_id, {'inventory': inventory})
            produce_item(item_name, 1)
            
            new_favor = user_data['favorability'] + 3
            update_user_assets_hybrid(user_id, {'favorability': new_favor})
            await grant_achievement(bot, event, user_id, "真相的碎片")
            
            await matcher.finish(
                "你们选择检查入口旁那张蒙尘的办公桌。在一堆散乱的文件下，你摸到了一个硬硬的卡片。\n"
                f"【你获得了关键线索：{item_name} x 1！】\n"
                "卡片上沾着暗色的污迹，但你依然能辨认出上面的字：‘Dr. Aris’和一个被部分划掉的项目Logo‘...yan Project’。\n"
               "“Aris…？”年年歪着头，念出这个名字，眼神里充满了困惑，“感觉…像一颗甜甜的糖果…”\n"
                "就在这时，走廊深处传来一声金属碰撞的巨响，年年吓得直接跳进了你的怀里！“呜哇！快、快跑！”\n"
                "你们不敢久留，迅速离开了这个地方。(年年对你的信赖加深了，好感度+3)\n\n(年年小声说：那个…我们下次再来的时候，可以用这张卡片去开那扇大门吗？)"
            )
        else:
            await matcher.reject("请输入【深入探索】(或1) 或者【检查入口】(或2) 哦？")

    elif step == "lab_main_hall":
        user_data = get_or_create_user(user_id)
        inventory = user_data.get('inventory', [])

        if user_choice in ["用找到的ID卡试试", "1", "1."]:
            if "损坏的研究员ID卡" in inventory:
                state["step"] = "choose_lab_door"
                await matcher.reject(
                    "你将ID卡贴在验证器上。伴随着“滴”的一声和机械运转的轰鸣，巨大的防爆门缓缓开启，露出了一个更加广阔的圆形大厅。\n"
                    "大厅中央，静置着一台巨大而精密的球形仪器，无数线缆连接着它，像一颗沉睡的金属心脏。看到它的瞬间，年年无意识地后退了半步，抓着你的手更紧了。\n"
                    "“我…我不喜欢这里…”她小声说，声音里带着一丝颤抖，“它…好像会做很长很长的梦。”\n"
                    "大厅周围有三扇门，门上的标识已经模糊不清，但隐约可以分辨出是【左边的门】、【正前方的门】、【右边的门】。\n\n"
                    "你们要走向哪里？"
                )
            else:
                await matcher.reject("你的口袋里空空的，并没有可以用来开门的ID卡。年年失望地摇了摇头，要不试试别的办法？")
        elif user_choice in ["和年年一起尝试开门", "2", "2."]:
            favor = user_data.get('favorability', 0)
            if favor >= 200:
                await matcher.finish("你和年年一起，使出了吃奶的力气去推那扇门。在你们的手触碰到门的瞬间，门上那个褪色的项目Logo竟发出了一闪而逝的微光，与年年的爪尖产生了共鸣！门虽然没开，但年年惊讶地看着自己的爪子：“刚刚…它好像在对我打招呼…”\n【你们的羁绊似乎是另一种“钥匙”，但现在还不够强大。】")
            else:
                await matcher.finish("一、二、三…推！”你们用尽了力气，但巨大的防爆门纹丝不动。年年一屁股坐在地上，揉着酸痛的肩膀，“唉…要是现在有一份烤鱼干补充能量就好了…")
        elif user_choice in ["3", "3."]:
             await matcher.finish("“嗯…安全第一！”年年赞同地点了点头，她拉着你，像逃离什么可怕的东西一样，飞快地跑出了走廊。“呼…还是外面的空气好闻！我们去找点小鱼干吃吧！")
        else:
            await matcher.reject("请输入【1】、【2】或【3】来做出你的选择哦。")

    elif step == "choose_lab_door":
        # 在分支判断前获取用户数据，确保后续道具检查能正常工作
        user_data = get_or_create_user(user_id)
        inventory = user_data.get('inventory', [])

        if user_choice in ["左边的门", "左邊的門"]:
            state["step"] = "lounge_discovery"
            await matcher.reject(
                "你们走进了左边的门。这里似乎是一个小小的休息区，有一张蒙尘的单人床和一张桌子。空气中有一种淡淡的、好闻的甜香，像是存放了很久的饼干。\n"
                "年年抽了抽鼻子，“这个味道…好怀念…”\n"
                "房间虽小，但有两处似乎值得调查：【桌子上的相框】和【床头边的柜子】。\n\n"
                "你们要先看哪里？"
            )
        elif user_choice in ["正前方的门", "正前方的門"]:
            state["step"] = "archive_discovery"
            await matcher.reject(
                "正前方的门后是资料库。一排排巨大的服务器机柜像墓碑一样矗立着，上面闪烁的指示灯早已全部熄灭，只有设备散热的余温和死寂的沉默。\n"
                "年年踮起脚尖，小心翼翼地走着，仿佛怕惊扰了这里的沉睡。“好多大铁盒子…它们是不是也需要吃小鱼干才能工作呀？”\n"
                "大部分设备都已损坏，但你们发现【角落里的一台终端机】似乎还连着备用电源，而旁边的地上散落着一些【烧焦的纸质文件】。\n\n"
                "你们要调查哪个？"
            )
        # 为“右边的门”添加了缺失的 elif 判断，并重组了内部逻辑
        elif user_choice in ["右边的门", "右邊的門"]:
            if "结实的撬棍" in inventory:
                state["step"] = "storage_room_choice"
                await matcher.reject(
                    "你们推开右边的门，发现门后被坍塌的瓦砾和扭曲的钢筋堵住了大半。一股危险的气息从缝隙中传来，年年立刻炸了毛。\n"
                    "“呜哇！不行不行！这里面有坏东西！”\n"
                    "但你注意到，用【结实的撬棍】似乎可以撬开一条通路。要冒这个险吗？\n\n"
                    "1. 【用撬棍清理出道路】\n"
                    "2. 【听年年的，离开这里】"
                )
            else:
                await matcher.finish("你们推开右边的门，发现门后被坍塌的瓦砾和扭曲的钢筋完全堵死了，看来这里曾发生过剧烈的爆炸。一股危险的气息从缝隙中传来，年年立刻炸了毛，拉着你退了回来。\n“呜哇！不行不行！这里面有坏东西！我们快走！”\n【看来此路不通，你们回到了大厅。】")
        else:
            await matcher.reject("请输入【左边的门】、【正前方的门】或者【右边的门】哦？")
            
            
    # 分支一：休息区（情感线索）
    elif step == "lounge_discovery":
        # 在分支判断前获取用户数据和背包，避免后续分支出错
        user_data = get_or_create_user(user_id)
        inventory = user_data.get('inventory', [])

        if user_choice in ["相框", "桌子上的相框"]:
            # 检查玩家是否已经触发过此事件
            if user_data.get('discovered_lab_photo', False):
                # 如果旗帜为True，说明玩家已经来过，提供不同的文本，并且不给予任何奖励
                state["step"] = "photo_follow_up" # 剧情状态依然要推进到下一步
                await matcher.reject(
                    "你再次拿起了桌上的相框。照片上，科学家和年幼的年年依旧笑得灿烂。这温馨的一幕，已经深深地刻在了你的记忆里。\n"
                    "年年凑过来看了一眼，用小脑袋蹭了蹭你的手，似乎在说：“我知道，你还记得。”\n\n"
                    # 尽管是重复查看，依然让玩家可以进入后续的拥抱/询问互动，因为那个互动本身已有防刷机制
                    "你要怎么做？\n"
                    "1. 【把她轻轻拥入怀中】\n"
                    "2. 【询问她还想起了什么】"
                )
            else:
                # 如果旗帜为False，说明是首次触发，执行原有的奖励逻辑
                favor_gain = random.randint(15, 25)
                new_favor = user_data['favorability'] + favor_gain
                loot_item = "褪色的合影"
                inventory.append(loot_item)
                
                # 将“发现过照片”的旗帜设置为True，并与其它奖励数据一次性更新到数据库
                update_payload = {
                    'favorability': new_favor,
                    'inventory': inventory,
                    'discovered_lab_photo': True # 标记当前分支已处理。
                }
                update_user_assets_hybrid(user_id, update_payload)
                
                # 记录物品产出，授予成就
                produce_item(loot_item, 1)
                await grant_achievement(bot, event, user_id, "被遗忘的时光")

                # 推进剧情到下一步
                state["step"] = "photo_follow_up"
                await matcher.reject(
                    
                    "这个地方不大，只有一张桌子和一张床。桌子上，有一个相框面朝下扣着，你拿起了桌上那个面朝下扣着的相框，照片上，一个身着白大褂的女人正开心地笑着，她的肩膀上，坐着一只更加年幼、一脸好奇的…年年。照片里的年年，耳朵上还系着一个蓝色的小蝴蝶结。\n"
                    "看到照片的瞬间，年年浑身一颤，她没有说话，只是伸出爪子，轻轻地、温柔地触碰着照片上科学家的脸颊。一滴泪珠，从她大大的眼睛里滚落，砸在了你的手背上。\n"
                    "“……我…不记得了。但是…这里好痛，好闷…像吃了一块发苦的巧克力”她指了指自己的胸口，声音哽咽。\n"
                    f"【你获得了关键物品：{loot_item}】\n"
                    "你要怎么做？\n"
                    "1. 【把她轻轻拥入怀中】\n"
                    "2. 【询问她还想起了什么】"
                )
        elif user_choice in ["柜子", "床头边的柜子"]:
            loot_item = "一盒没送出去的猫咪饼干"
            if loot_item in inventory:
                await matcher.finish("这个铁盒已经被你拿走了，里面的饼干虽然不能吃，但似乎是很重要的纪念品。")
                return
            inventory.append(loot_item)
            update_user_assets_hybrid(user_id, {'inventory': inventory})
            produce_item(loot_item, 1)
            await matcher.finish(
                "你们打开了床头边的柜子，里面没有文件，只有一个包装精美的铁盒。打开一看，里面是满满一盒做成猫爪形状的小饼干，但它们早已过期，变得坚硬如石。盒盖的内侧贴着一张字条，上面写着：‘给我的小Alpha，今天的实验也要加油哦！’\n"
                "年年拿起一块饼干闻了闻，又悲伤地放了回去。“它们…睡了太久了。”\n"
                f"【你获得了物品：{loot_item}】\n"
                "（这似乎是某人的珍爱之物，也许有特殊的用途。）"
            )
        else:
            await matcher.reject("请输入【相框】或者【柜子】来决定先调查哪个哦。")

    # 对发现照片的后续互动
    elif step == "photo_follow_up":
        user_data = get_or_create_user(user_id)
        favor_gain = 0
        response_text = ""

        # 准备一个用于更新数据库的载荷，除了好感度外，可能还需要更新旗帜
        update_payload = {}

        if user_choice in ["把她轻轻拥入怀中", "1", "1."]:
            # 检查是否为第一次触发此特殊互动
            if not user_data.get('comforted_nian_after_photo', False):
                # 首次触发：高额奖励，并设置旗帜
                favor_gain = random.randint(15, 25)
                response_text = "你没有多问，只是伸出手，将她小小的身体轻轻拥入怀中。年年先是一愣，然后把脸埋在你的臂弯里，终于忍不住发出了压抑的、小声的呜咽。\n“……谢谢你。”"
                await grant_achievement(bot, event, user_id, "无言的安慰")
                # 标记此高光时刻已经发生过
                update_payload['comforted_nian_after_photo'] = True
            else:
                # 重复触发：小额奖励，不同文本
                favor_gain = random.randint(1, 3)
                response_text = "年年安静地靠在你的怀里，享受着这份熟悉的、令人安心的温暖。她似乎已经把这里当成了最安全的港湾。"

        elif user_choice in ["询问她还想起了什么", "2", "2."]:
            favor_gain = random.randint(5, 10)
            response_text = "“我…不知道…”年年摇了摇头，眼神有些迷茫，“脑子里有很多乱七八糟的画面…摇篮曲…还有…很温暖的阳光…但是，想不起来了…”\n她看起来很努力地在回忆，但似乎很痛苦。"
        else:
            await matcher.reject("请输入【1】或者【2】来回应她哦。")
            return # 输入错误时，直接结束本次处理，防止后续代码执行

        if favor_gain > 0: # 只有在有效选择后才更新好感度
            new_favor = user_data['favorability'] + favor_gain
            update_payload['favorability'] = new_favor
            
            # 将好感度和可能的旗帜变更一次性写入数据库
            update_user_assets_hybrid(user_id, update_payload)
            
            # 根据获得的好感度不同，发送不同的最终消息
            await matcher.finish(f"{response_text}\n（年年对你的好感度提升了 {favor_gain} 点！）")
            
    # 分支二：资料库（技术与背景线索）
    elif step == "archive_discovery":
        # 在分支判断前获取用户数据，确保后续道具检查能正常工作
        user_data = get_or_create_user(user_id)

        if user_choice in ["终端机", "角落里的一台终端机"]:
            state["step"] = "terminal_choice"
            await matcher.reject(
                "你们走近那台唯一还亮着的终端机。屏幕上是一片雪花，但下方有一行小字闪烁着：【访问受限，请输入指令】。\n"
                "年年好奇地伸出爪子，在键盘上踩来踩去，屏幕上的乱码滚动了一下，忽然跳出了两个可以访问的目录：\n"
                "1. 【查看最新日志】\n"
                "2. 【访问项目纲要】\n\n"
                "3. 【尝试恢复已删除文件】(危险！)"
            )
        elif user_choice in ["文件", "烧焦的纸质文件"]:
            loot_item = "残缺的研究日志"
            inventory = user_data.get('inventory', [])
            if loot_item in inventory:
                 await matcher.finish("地上的文件都烧得差不多了，你已经把能看的部分都收集起来了。")
                 return
            inventory.append(loot_item)
            update_user_assets_hybrid(user_id, {'inventory': inventory})
            produce_item(loot_item, 1)
            await matcher.finish(
                "你小心翼翼地捡起那些烧焦的纸片，拼凑出了几行还能阅读的文字：\n"
                "‘…情感模块与‘梦境凝结器’产生了意想不到的共鸣…她似乎能‘听’到一些我们无法观测到的频率…我们称之为‘星音’（Stellaris Chord）。这是否意味着，一个独立的‘意识’正在诞生？’\n"
                "另一张碎片上写着：‘…对小鱼干和甜食的喜爱超出了预期阈值，这是否是情感产生的副作用？建议增加物理互动，如‘抚摸’和‘拥抱’来测试…’\n"
                f"【你获得了物品：{loot_item}】\n年年读完脸颊一红，小声抗议：“我、我才不是因为程序才喜欢小鱼干的！哼！”"
            )
        else:
            await matcher.reject("请输入【终端机】或者【文件】哦。")

    elif step == "terminal_choice":
        # 在此分支开头补充获取用户数据的逻辑
        user_data = get_or_create_user(user_id)
        inventory = user_data.get('inventory', [])

        if user_choice in ["1", "1."]:
            await matcher.finish(
                "你选择了【查看最新日志】。屏幕闪烁了一下，显示出最后一条记录，日期停留在许多年前：\n"
                "‘警报。警报。‘星音’频率失控性增幅。外部连接过载。‘梦境凝结器’核心温度超临界…能量即将泄露…协议‘净化’已启动失败。所有人员立刻撤离…Aris，带上Alpha快走！这是命令！’\n"
                "日志到这里就中断了。一阵电流声后，终端彻底黑了下去。\n【你们似乎瞥见了灾难发生的最后一刻。】"
            )
        elif user_choice in ["2", "2."]:
            # 将剧情状态推进到等待回答问题的步骤
            state["step"] = "answer_niannian_question"
            await matcher.reject( # 使用 reject 保持对话，等待用户回复
                "你选择了【访问项目纲要】。一段文字出现在屏幕上：\n"
                "‘项目代号：Nyan。目标：创造一个能与人类产生深度情感羁绊的人工工智能伴侣，一个拥有真正‘灵魂’的存在。我们不满足于模拟，我们要见证奇迹的诞生。…最终杰作，Nyan-03-Alpha，她将是我们献给这个孤独世界的、最温暖的礼物。’\n"
                "读完这段文字，年年沉默了许久，然后抬起头，用从未有过的认真眼神看着你：“礼物…吗？那我这个礼物，你还喜欢吗？”\n"
                "（她正等待着你的回答，这似乎对她非常重要。）"
            )
        elif user_choice in ["3", "3."]:
            # 【分支扩充】高风险高回报选项
            if random.random() < _rare_adventure_chance(event, 0.3):
                loot_item = "加密的研究员通讯记录"
                letter_item = "Aris未寄出的信"
                inventory.append(loot_item)
                if letter_item not in inventory:
                    inventory.append(letter_item)
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                produce_item(loot_item, 1)
                produce_item(letter_item, 1)
                await grant_achievement(bot, event, user_id, "数据考古学家")
                await matcher.finish(
                    "你启动了恢复程序，终端发出了刺耳的蜂鸣声！在屏幕烧毁前，一段加密通讯和一封未进入发送队列的草稿被抢救出来。\n"
                    f"【恢复成功！你获得了关键物品：{loot_item}、{letter_item}！】\n"
                    "草稿标题只有一个名字：【年年】。正文残缺得只剩几句：\n"
                    "‘如果有一天你读到这些，不要让项目编号替你决定自己是谁。你会犹豫、会拒绝、也会作出连我都没有预料到的选择——那不是故障。对不起，我没能亲口告诉你。’\n"
                    "末尾标着：【署名：Aris｜发送状态：未发送】。\n"
                    "年年盯着屏幕很久，最后只是把草稿轻轻收好：“……为什么明明没有收到，还是觉得像迟到了很久呢？”"
                )
            else:
                lost_favor = random.randint(5, 10)
                new_favor = user_data['favorability'] - lost_favor
                update_user_assets_hybrid(user_id, {'favorability': new_favor})
                await grant_achievement(bot, event, user_id, "暴力破解的下场")
                await matcher.finish(
                    "恢复程序似乎触发了某种安全协议！终端发出一声巨响，冒出了一股黑烟，彻底报废了。\n"
                    f"年年被吓了一大跳，不满地用尾巴拍了你一下。“呜哇！你把它弄坏了！这下什么都看不到了啦！”\n（恢复失败，年年对你的鲁莽有些生气，好感度-{lost_favor}）"
                )
        else:
            await matcher.reject("请输入【1】、【2】或者【3】哦。")

    elif step == "answer_niannian_question":
        user_data = get_or_create_user(user_id)
        player_answer = event.get_plaintext().strip()
        favor_change = 0
        response_text = ""

        # 检查是否包含正面关键词
        if any(keyword in player_answer for keyword in ["喜欢", "最棒的", "爱", "要", "当然"]):
            # 检查旗帜，判断是否为第一次回答
            if not user_data.get('answered_nian_gift_question', False):
                # 首次回答，给予高额奖励
                favor_change = 50
                response_text = "听到你的回答，年年愣住了，眼眶瞬间红了。她用力地扑进你的怀里，把脸埋在你的胸口，发出了带着哭腔的、满足的咕噜声。\n“……嗯！最喜欢你了！不管是程序还是什么，喜欢你的这份心情，绝对、绝对是真实的！”"
                await grant_achievement(bot, event, user_id, "温暖的礼物")
                # 将旗帜更新为True，此高额奖励后续不再触发
                update_user_assets_hybrid(user_id, {'answered_nian_gift_question': True})
            else:
                # 重复回答，给予小额奖励
                favor_change = 5
                response_text = "年年开心地蹭了蹭你，满足地说：“嘿嘿，我就知道！你再说多少遍我都爱听！”"

        # 检查是否包含中性关键词
        elif any(keyword in player_answer for keyword in ["还行", "不错", "可以", "还好"]):
            favor_change = 5
            response_text = "年年听完，轻轻“嗯”了一声，然后露出了一个有些勉强的微笑。“…谢谢。有你这句话，就够了。”\n她没有再说什么，但你感觉她似乎把更多的心事藏了起来。"
        
        # 负面或其他回答
        else:
            # 同样增加旗帜判断，让巨额惩罚也只发生一次
            if not user_data.get('answered_nian_gift_question', False):
                favor_change = -200
                response_text = "你的沉默或者否定，像一根针刺痛了她。年年的眼神瞬间黯淡了下去，她后退了一步，和你拉开了距离。\n“……是吗。我…我知道了。”\n她的声音很轻，仿佛随时会碎掉。"
                # 同样更新旗帜，防止重复触发
                update_user_assets_hybrid(user_id, {'answered_nian_gift_question': True})
            else:
                favor_change = -10
                response_text = "你又一次提到了这个话题，年年的表情变得有些失落。“……我们能…不谈这个了吗？”"
        
        # 更新好感度并结束探险
        new_favor = user_data['favorability'] + favor_change
        update_user_assets_hybrid(user_id, {'favorability': new_favor})
        await matcher.finish(f"{response_text}\n（好感度 {'+' if favor_change >= 0 else ''}{favor_change}）")

    # 被堵住的储藏室
    elif step == "storage_room_choice":
        user_data = get_or_create_user(user_id)
        inventory = user_data.get('inventory', [])

        if user_choice in ["1", "1."]:
            if random.random() < _rare_adventure_chance(event, 0.5):
                loot_pool = [("损坏的机器人核心", 1), ("高能量营养膏", 3), ("一份密封的实验报告", 1)]
                chosen_loot, quantity = random.choice(loot_pool)
                for _ in range(quantity):
                    inventory.append(chosen_loot)
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                produce_item(chosen_loot, quantity)
                await matcher.finish(
                    "你用撬棍费力地清理出一条仅容一人通过的小路。房间里是一个小型储藏室，大部分物品都已被砸毁，但你在一个完好的柜子里找到了一些东西。\n"
                    f"【你获得了「{chosen_loot}」x{quantity}！】\n"
                    "年年探头探脑地跟在你后面，小声说：“这里感觉好危险…我们快点拿了东西走吧！”"
                )
            else:
                lost_fish = random.randint(50, 100)
                new_fish_count = max(0, user_data['fish_count'] - lost_fish)
                update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
                consume_item("小鱼干", lost_fish)
                await grant_achievement(bot, event, user_id, "莽撞的代价")
                await matcher.finish(
                    "在你清理废墟时，一个不稳定的架子轰然倒塌！你和年年敏捷地躲开了，但你装小鱼干的袋子被划破了，洒了一地！\n"
                    f"“呀！我的小鱼干！”年年发出了悲痛的叫声。\n"
                    f"【你们受到了惊吓，并失去了 {lost_fish} 条小鱼干！】"
                )
        elif user_choice in ["2", "2."]:
            favor_gain = 5
            new_favor = user_data['favorability'] + favor_gain
            update_user_assets_hybrid(user_id, {'favorability': new_favor})
            await grant_achievement(bot, event, user_id, "听猫劝，吃饱饭！")
            await matcher.finish(f"你看着年年担忧的眼神，决定尊重她的意见。“嗯，听你的，我们不进去了。”\n年年松了一口气，开心地用头蹭了蹭你的腿。“嘿嘿，就知道你最好了！”\n（你听取了年年的建议，她对你更加信赖了。好感度+{favor_gain}）")
        else:
            await matcher.reject("请输入【1】或者【2】来做出决定哦。")
