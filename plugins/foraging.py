import random
from datetime import date
import asyncio

from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.typing import T_State
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment
from .achievements import grant_achievement
# 从通用管理器导入数据处理功能
from common.data_manager import (
    db, 
    User, 
    get_or_create_user, 
    log_item_stats, 
    produce_item, 
    increase_daily_popularity,
    consume_item,
    update_user_assets_hybrid,
    get_all_users_data,
    get_user_by_id,
    find_users_by_field,
    insert_new_user
)

# 1. 定义寻宝系统中的各种产出
FORAGE_LOOT_POOL = {
    'common': [
        ("野猪肉", 2), 
        ("新鲜的蘑菇", 3), 
        ("甜甜的山莓", 5),
        ("普通的野果", 4)
    ],
    'uncommon': [
        ("肥美的鹿肉", 1), 
        ("野蜂蜜", 1), 
        ("奇异的鸟蛋", 2)
    ],
    'rare': [
        ("黑松露", 1), 
        ("百年灵芝", 1), 
        ("龙骨草种子", 1) , 
        ("幽灵辣椒", 1)   
    ]
}

# 2. 创建指令匹配器
forage_matcher = on_command("后山寻宝", aliases={"寻宝"}, priority=5, block=True)

# 3. 编写 handle() 处理器，用于开启探险
@forage_matcher.handle()
async def forage_start(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    """
    后山寻宝的入口，发送初始消息并等待用户回复。
    """
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    today_str = str(date.today())

    # 和探险指令一样，先增加人气值
    increase_daily_popularity(user_id, str(event.group_id))

    # 每日寻宝次数限制 (每天一次)
    if user_data.get('last_forage_date') != today_str:
        user_data['daily_forage_count'] = 0
        user_data['last_forage_date'] = today_str
    
    if user_data.get('daily_forage_count', 0) >= 1:
        await matcher.finish(MessageSegment.at(user_id) + "今天我们已经在后山逛了很久啦，年年有点累了，明天再来寻宝吧！")
        return

    user_data['daily_forage_count'] += 1
    user_data['total_forage_count'] = user_data.get('total_forage_count', 0) + 1
    update_user_assets_hybrid(
        user_id, 
        {
            'daily_forage_count': user_data['daily_forage_count'],
            'last_forage_date': today_str,
            'total_forage_count': user_data['total_forage_count'],
        }
    )

    # 设置剧情起点
    state["step"] = "choose_path"
    await matcher.send(
        "你和年年来到了熟悉的后山山脚，阳光暖洋洋的，空气里满是泥土和青草混合的香气。“喵~就是这个味道！”年年深吸一口气，满足地摇起了尾巴，蓝色的眼瞳里闪烁着期待的光芒，“我闻到了宝藏的气息！感觉今天会有大发现哦！我们走哪边好呢？\n"
        "面前有三条岔路：\n"
        "左边通往幽深的【茂密的森林】，阳光透过层层叠叠的树叶，洒下斑驳的光点。\n"
        "中间是一条【潺潺的小溪】，清澈的溪水唱着歌，水底的卵石清晰可见。\n"
        "右边则是一面【陡峭的山壁】，岩石上爬满了古老的藤蔓，高处云雾缭绕。\n\n"
        "那么，要走哪条路呢？\n"
        "请回复【森林】、【小溪】或【山壁】"
    )

# 4. 编写 receive() 处理器，处理后续所有对话
@log_item_stats
@forage_matcher.receive()
async def forage_logic(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    """
    根据 state 中的 "step" 推进寻宝剧情。
    """
    user_id = str(event.user_id)
    user_choice = event.get_plaintext().strip()
    step = state.get("step")
    user_data = get_or_create_user(user_id)

    if step == "choose_path":
        if user_choice == "森林":
            state["step"] = "forest_encounter"
            await matcher.reject(
                "你们走进了茂密的森林，年年好奇地四处张望。\n"
                "你们很快发现了一丛颜色鲜艳的【蘑菇】，和一串通往灌木丛深处的【动物脚印】。\n\n"
                "要调查哪一个？\n"
                "请回复【蘑菇】或【脚印】"
            )
        elif user_choice == "小溪":
            state["step"] = "creek_encounter"
            await matcher.reject(
                "你们沿着小溪漫步，年年开心地玩着水花。\n"
                "你看到溪边有一块闪闪发亮的【彩色石头】，水中央似乎有一个正在冒泡的【神秘漩涡】。\n\n"
                "要调查哪一个？\n"
                "请回复【石头】或【漩涡】"
            )
        elif user_choice == "山壁":
            state["step"] = "cliff_encounter"
            await matcher.reject(
                "你们决定挑战陡峭的山壁。年年施展出猫咪的平衡感，轻松地向上攀爬。\n"
                "在一个小小的平台上，你们发现了一个【古老的鸟巢】和一个长在石缝里的【奇特藤蔓】。\n\n"
                "要调查哪一个？\n"
                "请回复【鸟巢】或【藤蔓】"
            )
        else:
            await matcher.reject("没有这条路哦！请输入【森林】、【小溪】或【山壁】")

    elif step == "forest_encounter":
        inventory = user_data.get('inventory', [])
        if user_choice == "蘑菇":
            roll = random.random()
            if roll < 0.05: # 5% 概率发现稀有蘑菇
                loot, quantity = ("黑松露", 1)
                inventory.append(loot)
                produce_item(loot, quantity)
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                await matcher.finish(f"你们拨开潮湿的落叶，一股奇异的浓香钻入鼻腔！在树根的阴影下，一颗不起眼的、黑色的块状物正静静地躺在那里。\n“是、是黑松露的味道！”年年惊喜地瞪大了眼睛，“指挥官，我们发财了喵！”\n【意外之喜！你获得了稀有食材「{loot}」x{quantity}！】")
            elif roll < 0.75: # 70% 概率是普通好蘑菇
                loot, quantity = ("新鲜的蘑菇", random.randint(3, 5))
                for _ in range(quantity):
                    inventory.append(loot)
                produce_item(loot, quantity)
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                await matcher.finish(f"“这个我认识！是可以吃的蘑菇！”年年开心地哼着歌，熟练地将一丛丛肥厚的蘑菇采到篮子里。\n【你获得了「{loot}」x{quantity}！】")
            else: # 25% 是毒蘑菇
                await grant_achievement(bot, event, user_id, "有毒预警") 
                new_favor = user_data['favorability'] - 5
                update_user_assets_hybrid(user_id, {'favorability': new_favor})
                await matcher.finish("“笨蛋！这个不能吃！”年年一把拍掉你伸向蘑菇的手，漂亮的彩色蘑菇在你面前滚落。她气鼓鼓地对你进行了长达五分钟的安全教育，大大的眼睛里写满了担忧。“真是的...要是你出事了，谁、谁来陪我...给我买小鱼干啊！下次不许再这样吓我了！”\n【虽然什么都没拿到，但看着年年担心的样子，你学到了宝贵的野外生存知识。不过因为让她太担心了，好感度-5】")
        
        elif user_choice == "脚印":
            ENCOUNTER_CHANCE = 0.1
            if random.random() < ENCOUNTER_CHANCE and user_data['dream_greenhouse'].get('unlocked'):
                creature_name = "覆苔石龟"
                state["step"] = "creature_encounter"
                state["creature_name"] = creature_name
                
                await matcher.reject(
                    f"你们顺着脚印走到一颗大树下，发现一只背上长满了青苔和小蘑菇的【{creature_name}】正在打盹。它似乎被你们惊醒了，慢悠悠地睁开了眼睛。\n"
                    "“哇...好温顺的样子...”年年压低了声音，兴奋地小声说，“它好像不害怕我们耶！我们……我们给它点好吃的，邀请它去温室里住好不好？”\n\n"
                    "你要用什么来安抚它呢？\n"
                    "（请直接回复你背包里的食物名称）"
                )
                return

            animal_roll = random.random()
            if animal_roll < 0.25: # 25% 概率追踪到了大家伙！
                loot, quantity = ("肥美的鹿肉", 1)
                text = "你们跟着巨大的脚印，发现了一头刚刚离去的野鹿留下的痕迹。看来今晚可以加餐了！"
            elif animal_roll < 0.6: # 35% 概率找到了某些小动物的储藏
                loot, quantity = ("奇异的鸟蛋", random.randint(1, 2))
                text = "脚印消失在一个低矮的灌木丛里，你们拨开树叶，惊喜地发现了一个藏得很好的鸟窝！"
            elif animal_roll < 0.8: 
                loot, quantity = ("野猪肉", 2)
                text = "顺着一处被拱开的泥地，你们发现了一只落单的小野猪。年年眼睛一亮，仿佛看到了满桌的烤肉，一跃而起帮指挥官拿下了猎物！“哼，今晚要吃大餐！”"
            else: # 40% 概率发现了蜂巢
                loot, quantity = ("野蜂蜜", 1)
                text = "“喵！这个味道……是甜甜的蜜！”年年耸了耸小鼻子，一脸得意地指向一棵大树，“我的鼻子最灵了！快看！”你们顺着她的指引，找到了一个正在滴落蜜汁的蜂巢。"
            
            if random.random() < 0.1: # 10%的概率在追踪途中发现稀有物品！
                loot, quantity = random.choice(FORAGE_LOOT_POOL['rare'])
                for _ in range(quantity):
                    inventory.append(loot)
                produce_item(loot, quantity)
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                # 发现稀有物品时，给予更刺激的文本反馈
                await matcher.finish(f"你们跟着脚印，来到了一处被荆棘封锁的隐秘洞穴前。年年灵巧地钻了进去，很快就叼着一个闪闪发光的东西跑了出来，兴奋地对你喵喵叫！\n“你看你看！我就说有宝藏吧！”\n【大发现！在年年的帮助下，你获得了稀世珍宝「{loot}」x{quantity}！】")
            else: # 90%的概率是普通发现
                for _ in range(quantity):
                    inventory.append(loot)
                produce_item(loot, quantity)
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                await matcher.finish(f"{text}\n【你获得了「{loot}」x{quantity}！】")
        
        else:
            await matcher.reject("请输入【蘑菇】或者【脚印】哦！")

    elif step == "creek_encounter":
        inventory = user_data.get('inventory', [])
        if user_choice == "石头":
            loot, quantity = ("一袋彩色玻璃珠", 1) # 特殊物品
            inventory.append(loot)
            produce_item(loot, quantity)
            update_user_assets_hybrid(user_id, {'inventory': inventory})
            await matcher.finish(f"你捡起了那块漂亮的石头，发现它并不是宝石，而是一颗做工精致的【彩色玻璃珠】。年年看到后很喜欢，把它当成了新玩具。\n【你获得了「{loot}」x{quantity}！】")

        elif user_choice == "漩涡":
            ENCOUNTER_CHANCE = 0.1 # 提升一点基础邂逅率，让玩家更有机会体验
            if random.random() < ENCOUNTER_CHANCE:
                gh_data = user_data['dream_greenhouse']
                inventory = user_data.get('inventory', [])
                
                # 场景1：首次邂逅，需要钥匙来解锁
                if not gh_data.get('unlocked'):
                    if "梦境温室的钥匙" in inventory:
                        # 消耗钥匙，永久解锁温室
                        inventory.remove("梦境温室的钥匙")
                        consume_item("梦境温室的钥匙", 1)
                        gh_data['unlocked'] = True
                        update_user_assets_hybrid(user_id, {'inventory': inventory, 'dream_greenhouse': gh_data})

                        await grant_achievement(bot, event, user_id, "水之门的敲门砖")
                        
                        await matcher.send("在你触摸漩涡的瞬间，口袋里的【梦境温室的钥匙】突然发出了耀眼的光芒并化为光点消散！光芒在水面上勾勒出一扇若隐若现的大门，你感到一个全新的空间与你建立了连接！")
                        await asyncio.sleep(2)
                        # 解锁后直接进入邂逅流程
                    else:
                        # 没有钥匙，给予提示后结束
                        await matcher.finish("你感觉漩涡中似乎有什么东西在呼唤，但一股无形的力量阻止了你深入探索。也许需要某个特殊的物品才能与它建立连接...")
                        return

                # 场景2：温室已解锁，直接进入邂逅流程
                creature_name = "月光蝌蚪"
                state["step"] = "creature_encounter"
                state["creature_name"] = creature_name
                
                await matcher.reject(
                    f"漩涡中突然冒出一个晶莹剔透的小脑袋！那是一只【{creature_name}】，它好奇地看着你，尾巴在水中轻轻摇曳。\n"
                    "“哇！是神奇生物！”年年小声惊呼，“快！用它可能喜欢的食物安抚它，我们就能带它回温室了！”\n\n"
                    "你要用什么来安抚它？\n"
                    "（请直接回复食物的名称，例如：甜甜的山莓）"
                )
                return

            inventory = user_data.get('inventory', []) # 确保inventory被定义
            
            # 水边战利品池
            creek_loot_roll = random.random()
            if creek_loot_roll < 0.1: # 10% 稀有
                loot, quantity = random.choice([("黑松露", 1), ("百年灵芝", 1), ("龙骨草种子", 1)]) # 水边可能冲刷出奇特的植物
            elif creek_loot_roll < 0.5: # 40% 普通食材
                loot, quantity = random.choice([("新鲜的蘑菇", 3), ("普通的野果", 4), ("甜甜的山莓", 3)]) # 水边总是很湿润，适合生长
            else: # 50% 特殊物品
                loot, quantity = ("冰凉的鹅卵石", 1) # 这是新的装饰性物品，也许未来有别的用处
            
            for _ in range(quantity):
                inventory.append(loot)
            produce_item(loot, quantity)
            update_user_assets_hybrid(user_id, {'inventory': inventory})
            await matcher.finish(f"年年用一根树枝试探了一下漩涡，没想到从里面冒出了一些被水流卷来的东西！\n【你获得了「{loot}」x{quantity}！】")

        else:
            await matcher.reject("请输入【石头】或者【漩涡】哦！")

    elif step == "creature_encounter":
        from plugins.dream_greenhouse import CREATURES_DATA # 导入生物数据
        food_choice = event.get_plaintext().strip()
        creature_name = state.get("creature_name")
        creature_info = CREATURES_DATA.get(creature_name)

        if food_choice not in user_data.get('inventory', []):
            await matcher.reject(f"你的背包里没有【{food_choice}】哦，换一个试试吧！")
            return
        
        # 消耗食物
        inventory = user_data.get('inventory', [])
        inventory.remove(food_choice)
        consume_item(food_choice, 1)

        # 判断安抚结果
        if food_choice in creature_info.get("favorite_food", []) or food_choice in creature_info.get("liked_food", []):
            # 安抚成功
            gh_data = user_data['dream_greenhouse']
            gh_data.setdefault('creatures', []).append({
                "name": creature_name,
                "mood": 100,
                "ecosystem": None,
                "birth_date": str(date.today()), # 记录出生日期
                "last_breed_date": "1970-01-01" # 记录上次繁殖日期，用于冷却
            })
            
            update_user_assets_hybrid(user_id, {'inventory': inventory, 'dream_greenhouse': gh_data})
            await matcher.finish(
                f"【{creature_name}】小心翼翼地尝了一口你给的【{food_choice}】，开心地发出了“咕噜”声！它似乎愿意跟你回家了！\n"
                f"【你成功与“{creature_name}”建立了连接！】\n"
                f"快使用「/进入温室」查看，并用「/安置生物」为它找个家吧！"
            )
        else:
            update_user_assets_hybrid(user_id, {'inventory': inventory})
            
            failure_text = ""
            if creature_name == "月光蝌蚪":
                failure_text = f"【{creature_name}】闻了闻你给的【{food_choice}】，嫌弃地摇了摇头，然后“噗”地一声钻回了漩涡里，消失不见了。"
            elif creature_name == "覆苔石龟":
                failure_text = f"【{creature_name}】只是瞅了一眼你手里的【{food_choice}】，就把头缩回了壳里，完全不理你了。"
            else: # 默认的通用文本
                failure_text = f"【{creature_name}】对你给的【{food_choice}】似乎不感兴趣，转身离开了。"

            await matcher.finish(
                f"{failure_text}\n"
                "“唉，它好像不喜欢这个...”年年惋惜地说道，“下次我们再试试别的吧。”" 
            )

    elif step == "cliff_encounter":
        inventory = user_data.get('inventory', [])
        if user_choice == "鸟巢":
            if random.random() < 0.7: # 70%概率安全
                loot, quantity = ("奇异的鸟蛋", random.randint(1,3))
                for _ in range(quantity):
                    inventory.append(loot)
                produce_item(loot, quantity)
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                await matcher.finish(f"鸟巢里空空如也，只有几颗漂亮的鸟蛋静静地躺着。你们小心翼翼地将它们收好。\n【你获得了「{loot}」x{quantity}！】")
            else: # 30%概率遭遇母鸟
                state["step"] = "cliff_falcon_encounter"
                await matcher.reject(
                    "正当你伸手想要拿起鸟蛋时，一声穿云裂石的唳鸣从头顶炸响！一只神骏的巨隼如闪电般俯冲而下，稳稳落在鸟巢边缘，金色的眼瞳冰冷地注视着你们，散发出强大的压迫感。\n"
                    "“喵！”年年瞬间弓起了背，全身的毛都炸了起来，虽然害怕得尾巴直抖，但还是勇敢地挡在了你的身前，“它...它好像很生气...但似乎没有马上攻击我们。你、你快想办法呀！”\n\n"
                    "面对这位愤怒的母亲，你决定：\n"
                    "【安抚】：尝试用食物缓和它的敌意。\n"
                    "【撤退】：尊重生命，悄悄离开。"
                )

        
        elif user_choice == "藤蔓":
            roll = random.random()
            if roll < 0.01: # 1% 的究极概率
                loot, quantity = ("遗落的星辉", 1)
                inventory.append(loot)
                produce_item(loot, quantity)
                await grant_achievement(bot, event, user_id, "星辰的低语") 
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                await matcher.finish(f"在你拉扯藤蔓时，它忽然散发出柔和的微光！光芒汇聚于藤蔓顶端，凝结成一颗璀璨如钻石的结晶，缓缓落入你的手中。\n年年震惊地捂住了嘴：“这、这是星星的眼泪吗？”\n【奇迹降临！你获得了传说素材「{loot}」x{quantity}！】")
            
            elif roll < 0.04: # 现在是 3% 的概率 (0.04 - 0.01)
                loot, quantity = ("《山野珍馐集》", 1)
                inventory.append(loot)
                produce_item(loot, quantity)
                await grant_achievement(bot, event, user_id, "食神之路") 
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                await matcher.finish(f"你用力拉扯藤蔓，没想到竟然拽下了一块松动的岩石！岩石后面是一个小小的树洞，里面静静地躺着一本被油纸包好的旧书！\n年年好奇地凑过来：“这是什么？《山野珍馐集》？好像是了不得的宝贝！”\n【惊天发现！你获得了极其稀有的「{loot}」x{quantity}！】")

            elif roll < 0.15: # 现在是 11% 的概率 (0.15 - 0.04)
                loot, quantity = ("龙骨草种子", 1) # 稀有植物种子
                inventory.append(loot)
                produce_item(loot, quantity)
                update_user_assets_hybrid(user_id, {'inventory': inventory})
                await matcher.finish(f"你拉了拉藤蔓，结果拽下来一整根！在藤蔓的根部，你发现了一颗如同兽骨化石般的奇特种子！\n【大发现！你获得了稀有植物「{loot}」x{quantity}！】")
            else:
                fish_gain = random.randint(50, 150)
                new_fish_count = user_data['fish_count'] + fish_gain
                produce_item("小鱼干", fish_gain)
                update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
                await matcher.finish(f"你抓住藤蔓往上爬，发现上面并没有什么特别的东西。不过，年年发现藤蔓上结着一些像小鱼干的果实！\n【你获得了 {fish_gain} 条小鱼干！】")
        else:
            await matcher.reject("请输入【鸟巢】或者【藤蔓】哦！")

    elif step == "cliff_falcon_encounter":
        user_choice = event.get_plaintext().strip()
        inventory = user_data.get('inventory', [])

        if user_choice == "撤退":
            await matcher.finish("你向年年使了个眼色，两人缓缓后退，远离了鸟巢。巨隼一直警惕地盯着你们，直到你们离开了它的视线。\n“好险...不过，不打扰它和它的宝宝才是正确的选择。”年年小声说道。\n【你们选择悄悄离开，虽然没有收获，但这是对自然的尊重。】")
        
        elif user_choice == "安抚":
            # 检查背包里是否有合适的“肉类”
            appease_food = None
            if "肥美的鹿肉" in inventory:
                appease_food = "肥美的鹿肉"
            elif "野猪肉" in inventory:
                appease_food = "野猪肉"
            
            if appease_food:
                # 消耗食物
                inventory.remove(appease_food)
                consume_item(appease_food, 1)
                
                # 安抚成功，获得鸟蛋和羽毛
                inventory.append("奇异的鸟蛋")
                produce_item("奇异的鸟蛋", 1)
                
                loot, quantity = ("隼的祝福羽毛", 1) # 新的稀有材料
                inventory.append(loot)
                produce_item(loot, quantity)
                
                # 一次性更新数据库
                update_user_assets_hybrid(user_id, {'inventory': inventory})

                await grant_achievement(bot, event, user_id, "拿肉包子打鸟...真管用")

                await matcher.finish(f"你从背包里取出一块【{appease_food}】，远远地抛了过去。巨隼警惕地看了你一眼，最终还是被食物的香气吸引，飞过去啄食起来。它对你们的敌意似乎消除了不少。\n趁这个机会，年年像一道影子般窜了出去，小心翼翼地从鸟巢里捧出了一颗蛋。在你们准备离开时，巨隼发出了一声柔和的鸣叫，一阵风吹过，一根流光溢彩的羽毛缓缓飘落在你脚边，仿佛是它的谢礼。\n【你获得了「奇异的鸟蛋」x1 和稀有材料「{loot}」x{quantity}！】")
            else:
                # 背包里没有合适的食物
                await matcher.finish("你翻了翻背包，发现并没有什么能拿来当做“贡品”的肉食。巨隼似乎等得不耐烦了，发出了一声警告的鸣叫，你们只好悻悻地离开了。\n【看来空手套白狼是行不通的。】")

        else:
            await matcher.reject("请输入【安抚】或【撤退】来决定如何应对。")
