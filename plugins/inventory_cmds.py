import time
import random
import asyncio
import re
from collections import Counter
import nonebot
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment

# 通用数据与工具导入
from common.data_manager import db, get_or_create_user, log_item_stats, produce_item, consume_item, update_user_assets_hybrid
from .achievements import grant_achievement
from common.config import bot_state

from .shop import (
    UNIQUE_ITEMS, SELLABLE_ITEMS, FISH_PRICE_INFO, RECYCLABLE_JUNK,
    get_item_category, get_item_rarity_and_icon, RARITY_MAP
)
from .cooking import LEARNABLE_RECIPES
from .gacha import SALVAGEABLE_ITEMS
from .shop_data import ITEM_DESCRIPTIONS


backpack_matcher = on_command("我的背包", aliases={"背包", "查看道具"}, priority=5, block=True)
@backpack_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    user_name = event.sender.card or event.sender.nickname

    if not inventory:
        await matcher.send(MessageSegment.at(user_id) + f"「{user_name}」的背包空空如也，快去和年年互动，充实一下它吧！")
        return

    # 1. 模拟年年翻找背包的“模拟钩子”延迟
    # 基础延迟，模拟寻找背包和打开的动作
    base_delay = random.uniform(0.9, 1.5)
    # 整理延迟，背包里的东西越多，整理起来越费劲！
    # 每有10种不同的物品，就增加一点点整理时间
    packaging_delay = len(Counter(inventory)) / 10 * random.uniform(0.1, 0.2)
    total_delay = base_delay + packaging_delay

    await matcher.send(f"让年年找找看你的背包在哪儿...找到了！正在为你整理物品...", at_sender=True)
    print(f"[背包查询] 模拟钩子延迟: {total_delay:.2f}s (基础: {base_delay:.2f}s, 整理: {packaging_delay:.2f}s)")
    await asyncio.sleep(total_delay)

    # 2. 核心逻辑：整理与分类背包
    item_counts = Counter(inventory)
    # 初始化一个字典，用来存放分类后的物品
    # key是分类名，value是该分类下的物品信息列表
    categorized_items = {
        "信物与装备": [], "永久道具": [], "料理与药剂": [], "功能消耗品": [],
        "知识与秘籍": [], "任务与剧情": [], "裂隙材料": [], "通用材料": [],
        "其他道具": [], "收藏品与杂物": []
    }
    
    for item_name, count in item_counts.items():
        category = get_item_category(item_name)
        rarity, icon = get_item_rarity_and_icon(item_name)

# 将菜谱书也纳入“重复”的判定范围
        is_unique_item = item_name in UNIQUE_ITEMS
        is_recipe_book = item_name in LEARNABLE_RECIPES
        # 如果是唯一道具或菜谱书，且数量大于1，则标记为重复！
        is_duplicate = (item_name in UNIQUE_ITEMS or item_name in LEARNABLE_RECIPES) and count > 1
        # ---
        categorized_items.get(category, categorized_items["其他道具"]).append(
            (item_name, count, rarity, icon, is_duplicate)
        )
        
    # 3. 构建漂亮的合并转发消息
    def create_node(content: str) -> dict:
        return {"type": "node", "data": {"name": "年年", "uin": bot.self_id, "content": content}}

    forward_nodes = []
    
    # a. 创建可爱的标题
    title_text = f"喵~！年年费了好大的劲，才把「{user_name}」的背包整理好！你看——"
    forward_nodes.append(create_node(title_text))

    # b. 遍历所有分类，生成内容节点
    # 定义分类的展示顺序，让重要的在前
    category_order = [
        "信物与装备", "永久道具", "料理与药剂", "功能消耗品", "知识与秘籍",
        "任务与剧情", "裂隙材料", "通用材料", "其他道具", "收藏品与杂物"
    ]
    category_icons = {
        "信物与装备": "⚔️", "永久道具": "👑", "料理与药剂": "🍲", "功能消耗品": "✨",
        "知识与秘籍": "📚", "任务与剧情": "📜", "裂隙材料": "💎", "通用材料": "⚙️",
        "其他道具": "💧", "收藏品与杂物": "📦"
    }
    rarity_order_map = {rarity: i for i, rarity in enumerate(RARITY_MAP.keys())}

    has_duplicates, has_salvageable, has_sellable = False, False, False
    
    for category in category_order:
        items_in_category = categorized_items.get(category)
        if items_in_category:
            # 按稀有度排序（UR > SSR > SR > R > JUNK）
            items_in_category.sort(key=lambda x: rarity_order_map.get(x[2], 99))
            
            # 创建分类标题
            category_header = f"--- {category_icons.get(category, '📁')} {category} ---"
            items_text_list = [category_header]
            
            # 生成该分类下所有物品的文本
            for item_name, count, rarity, icon, is_duplicate in items_in_category:
                line = f"{icon}【{item_name}】x {count}"
                if is_duplicate:
                    line += "  (🔴重复！)"
                    has_duplicates = True
                items_text_list.append(line)

                if item_name in SALVAGEABLE_ITEMS: has_salvageable = True
                if item_name in SELLABLE_ITEMS: has_sellable = True
            
            # 为这个分类创建一个消息节点
            forward_nodes.append(create_node("\n".join(items_text_list)))

    # c. 创建提示和结尾
    hints = ["使用「/这是什么 [物品]」可以查看道具的详细用途！"]
    if has_salvageable:
        hints.append("部分物品可「/一键分解」成碎片或「/出售垃圾」！")
    if has_sellable:
        hints.append("部分物品可「/出售 [物品]」或使用「/一键出售」批量出售给年年换小鱼干！")
    if has_duplicates:
        hints.append("🔴检测到重复的唯一道具，请用「/出售重复道具 [道具]」来处理！")

    hints_content = "💡 年年小提示：\n- " + "\n- ".join(hints)
    forward_nodes.append(create_node(hints_content))

    # 4. 发送消息，并提供降级方案
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        print(f"发送背包合并转发消息失败: {e}，将降级为普通消息发送。")
        await matcher.send("呜...年年想把你的背包打包发给你，但是失败了...只好这样发给你啦！")
        # 将所有节点内容拼接成长文本
        fallback_text = "\n\n".join([node['data']['content'] for node in forward_nodes])
        await bot.send(event, fallback_text)


# /这是什么 查询指令
item_info_matcher = on_command("这是什么", aliases={"道具说明"}, priority=5, block=True)
@item_info_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    item_name = args.extract_plain_text().strip()

    if not item_name:
        await matcher.finish("你要查询哪个道具呀？格式：/这是什么 [道具名称]")
        return

    # ---
    from . import gacha # 提前局部引入，用于获取完整的物品对照表
    
    def clean_name(text: str) -> str:
        # 使用正则，移除非字母、非数字、非汉字的所有特殊字符
        return re.sub(r'[^\w\u4e00-\u9fff]+', '', text)
    
    clean_input = clean_name(item_name)
    # 获取所有的标准物品名称库
    all_known_items = list(ITEM_DESCRIPTIONS.keys()) + list(gacha.prizes)
    
    # 如果玩家输入的名字不是精确的标准名字，则尝试模糊查找真实标准名
    if item_name not in all_known_items:
        for known_item in all_known_items:
            if clean_name(known_item) == clean_input:
                item_name = known_item # 自动纠正为带符号的标准名称
                break

    from common.data_manager import get_or_create_user
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    inventory = user.get('inventory', [])
    equipment = list(user.get('nian_equipment', {}).values())
    
    # 统计玩家拥有该道具的数量和装备状态
    item_count = inventory.count(item_name)
    is_equipped = (item_name in equipment)
    
    # 引入 gacha，判断是否是扭蛋池专有的“马甲”道具（因为它们落地变小鱼干，不进背包）
    from . import gacha
    is_gacha_item = (item_name in gacha.prizes)

    # 核心拦截：没在背包里、没穿在身上，且不是扭蛋特殊马甲，直接拒绝查询！
    if item_count == 0 and not is_equipped and not is_gacha_item:
        await matcher.finish(f"“呜...”年年翻了翻你的口袋，“你现在根本没有【{item_name}】呀！等你真正拿到手了再来问我吧！”")
        return

    
    # 从道具说明表中读取描述。
    description = ITEM_DESCRIPTIONS.get(item_name)

# 2. 如果没找到，智能去扭蛋池里查它的“马甲”
    if not description:
        from . import gacha
        if item_name in gacha.prizes:
            index = gacha.prizes.index(item_name)
            base_desc = gacha.prize_descriptions[index]
            real_item_value = gacha.prize_values[index]
            prize_type = gacha.prize_types[index]

            # 智能向玩家解释这个“马甲”到底去哪了
            if prize_type == "currency":
                description = f"{base_desc}\n\n（💡 年年小提示：这是一个【小鱼干礼包】，抽到时已经自动换成了 {real_item_value} 条小鱼干放入你的小金库啦，所以背包里找不到哦！）"
            elif prize_type != "junk" and str(real_item_value) != item_name:
                description = f"{base_desc}\n\n（💡 年年小提示：这件物品在你的背包里的真实名字叫【{real_item_value}】哦，快去用真实名字看看吧！）"
            else:
                description = base_desc


    if description:
        # 在回复中显示玩家当前持有数量。
        status_text = ""
        if item_count > 0:
            status_text = f" (当前背包拥有: {item_count}个)"
        elif is_equipped:
            status_text = " (当前已装备)"
    
# 如果找到了，就发送格式化的回复
        response = (
            f"年年的道具小课堂开课啦！\n"
            f"--------------------\n"
            f"【{item_name}】{status_text}\n"
            f"用途说明：{description}\n"
            f"--------------------"
        )
        await matcher.finish(response)
    else:
        # 如果没找到，就给一个友好的提示
        await matcher.finish(f"呜...年年的小本本上好像没有记载「{item_name}」这个东西哦？是不是打错字了喵？")


# 出售物品指令
sell_matcher = on_command("出售", aliases={"sell"}, priority=5, block=True)
@sell_matcher.handle()
@log_item_stats # 1. 添加装饰器
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    # 提取输入文本并尝试分离“物品名称”和“数量”
    raw_args = args.extract_plain_text().strip()
    match = re.search(r'^(.*?)(?:\s+(\d+))?$', raw_args)
    item_to_sell = match.group(1).strip() if match else ""
    sell_count = int(match.group(2)) if match and match.group(2) else 1

    if not item_to_sell:
        # 如果用户没有指定物品，可以提示他们哪些东西可以卖
        sellable_list = "、".join(SELLABLE_ITEMS.keys())
        await matcher.finish(f"你想出售什么呀？\n目前年年收购的物品有：{sellable_list}\n请使用「/出售 [物品名称] [数量]」")
        return
        
    if sell_count <= 0:
        await matcher.finish("“诶？数量不对劲喵！”年年歪着脑袋，“不能卖零个或者负数个啦！”")
        return

# 检查神秘商人是否正在高价收购此物
    trader_info = bot_state.get("mysterious_trader")
    if trader_info and trader_info.get("is_active") and item_to_sell in trader_info.get("wants", {}):
        trader_price = trader_info["wants"][item_to_sell]["price"]
        await matcher.finish(
            f"“等一下！”年年拉住了你，“这个【{item_to_sell}】...我好像看到那个神秘的商人正在用 {trader_price} 的高价收购它！\n"
            f"直接卖给我的话只能拿到 {SELLABLE_ITEMS.get(item_to_sell, {}).get('price', '一些')} 小鱼干哦...你最好还是用「/卖给商人 {item_to_sell}」去找他吧！”"
        )
        return

    price = 0
    # 1. 优先检查物品是否在 SELLABLE_ITEMS (如宝石、金币等) 清单中
    if item_to_sell in SELLABLE_ITEMS:
        price = SELLABLE_ITEMS[item_to_sell]['price']
    
    # 2. 如果不是常规可售物品，则检查它是否为一种鱼
    elif item_to_sell in FISH_PRICE_INFO:
        # 背包只记录鱼名，不记录钓获时的重量，
        # 按鱼种的平均重量估价，避免重复出售利用随机重量套利。
        fish_info = FISH_PRICE_INFO[item_to_sell]
        # 计算平均重量
        avg_weight = (fish_info["min_w"] + fish_info["max_w"]) / 2
        # 计算最终价格，并四舍五入为整数
        price = int(avg_weight * fish_info["price_kg"])
        
        # 为价值过低的鱼设置一个最低收购价，体现年年的“仁慈”
        if price < 1 and fish_info["price_kg"] > 0:
            price = 1
    
    # 3. 如果两种都不是，说明该物品确实无法出售
    if price <= 0:
        await matcher.finish(f"“这个东西...看起来不值钱喵。” 年年摇了摇头，表示她对「{item_to_sell}」不感兴趣。")
        return

    # 4. 检查玩家背包里是否有这个物品 (这部分逻辑保持不变)
    inventory = user.get('inventory', [])
    if inventory.count(item_to_sell) < sell_count:
        await matcher.finish(f"“呜……”年年翻了翻你的口袋，“你现在根本没有 {sell_count} 个「{item_to_sell}」呀！等你真的有了再来找我吧喵！”")
        return

    # 5. 执行交易 (这部分逻辑也保持不变, price 变量现在是动态计算得出的)
    total_price = price * sell_count
    
    # 从背包中移除指定数量的该物品
    for _ in range(sell_count):
        inventory.remove(item_to_sell)
    consume_item(item_to_sell, sell_count) # 经济系统记录消耗
    # 增加小鱼干数量
    new_fish_count = user['fish_count'] + total_price
    produce_item("小鱼干", total_price) # 经济系统记录产出

    # 6. 更新数据库
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,  # 或 new_inventory
        'fish_count': new_fish_count
    })

    # 7. 发送成功消息
    await matcher.finish(
        MessageSegment.at(user_id) +
        f"“哇！是 {sell_count} 个「{item_to_sell}」！” 年年看到后眼睛一亮，开心地收下了它们，并给了你 {total_price} 条小鱼干作为报酬！\n" # price现在是动态的了
        f"你现在共有 {new_fish_count} 条小鱼干。"
    )



# 出售重复唯一道具指令
sell_duplicate_matcher = on_command("出售重复道具", aliases={"卖掉重复的"}, priority=5, block=True)
@sell_duplicate_matcher.handle()
@log_item_stats 
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    item_to_sell = args.extract_plain_text().strip()

    if not item_to_sell:
        await matcher.finish("你要出售哪个重复的道具呀？格式：/出售重复道具 [道具名称]")
        return

    if item_to_sell not in UNIQUE_ITEMS and f"《{item_to_sell}》" in LEARNABLE_RECIPES:
        item_to_sell = f"《{item_to_sell}》"

# 1. 检查该物品是否被定义为“唯一道具”或“菜谱书”
    is_unique_item = item_to_sell in UNIQUE_ITEMS
    is_recipe_book = item_to_sell in LEARNABLE_RECIPES
    
    # 如果既不是唯一道具，也不是菜谱书，直接拦截
    if not is_unique_item and not is_recipe_book:
        await matcher.finish(f"【{item_to_sell}】不是一个可以出售的唯一道具或菜谱书哦。这个指令只能用来处理多余的永久道具。")
        return

    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])
    item_counts = Counter(inventory)

    # 2. 检查玩家是否真的拥有多于一个的该道具
    if item_counts.get(item_to_sell, 0) <= 1:
        await matcher.finish(f"你的背包里只有一个【{item_to_sell}】，没有多余的可以出售啦。")
        return

    if item_to_sell == "年年的金色呆毛":
        price = 5000
        
        # 从背包中移除一个
        inventory.remove(item_to_sell)
        consume_item(item_to_sell, 1) # 记录呆毛被消耗
        # 增加小鱼干
        new_fish_count = user['fish_count'] + price
        produce_item("小鱼干", price) # 记录鱼干产出
        
        # 更新数据库
        update_user_assets_hybrid(user_id, {
            'inventory': inventory,  
            'fish_count': new_fish_count
        })
        
# 设计多样化的特殊回应，体现猫娘想要回收珍贵呆毛，又想“占便宜”的可爱小心思
        special_responses = [
            "喵？！你、你怎么会有两根我的呆毛？！这、这太危险了！拿着两份本小姐的贴身信物，会、会引来大麻烦的！(小声)……比如会把我的零食都吸走之类的……为了你好，我必须回收一根！嗯……看在你保管得这么好的份上，就给你 {price} 条小鱼干作为奖励吧！这可是我攒了好久的私房钱，不许说少哦！",
            "（年年看到第二根呆毛，眼睛瞪得圆圆的，尾巴紧张地甩来甩去）等、等一下！这东西……其实是消耗品啦！对，没错！放久了上面的气息会消失的！你看它都开始暗淡了（并没有）。趁它还值点钱，我赶紧用 {price} 条小鱼干跟你换回来！快快快，交易完成！你真是个好人，帮我处理了‘次品’！",
            "诶诶诶？！多、多了一根？！（年年脸红到耳朵尖）这、这怎么能随便给别人看到！我的形象……我的威严……！咳咳！我决定了，必须立刻回收！这个……（从口袋里掏出一个沉甸甸的钱袋）……这里是 {price} 条小鱼干！你、你就当没见过这第二根，我、我也没有见过！听到了没有！",
            "（年年脸红到耳朵尖）多、多了一根？！这、这怎么能随便给别人看到！我的形象……我的威严……！咳咳！我决定了，必须立刻回收！这个……（从口袋里掏出一个看起来很心疼的钱袋）……这里是 {price} 条小鱼干！你、你就当没见过这第二根，我、我也没有见过！听到了没有！不许告诉别人！",
            "呜喵！你竟然拥有两份我的特别信物，真是个贪心的家伙！不过……本小姐今天心情好，决定给你一个‘回馈老客户’的机会！用 {price} 条小鱼干换回这份多余的呆毛，这样你就能去买更多好吃的投喂我了，对不对？这波啊，这波是双赢！"
        ]        
        # 随机选择一个回应并发送
        response_text = random.choice(special_responses).format(price=price)
        final_message = response_text + f"\n（你获得了 {price} 条小鱼干，现在共有 {new_fish_count} 条。）"
        await matcher.finish(MessageSegment.at(user_id) + " " + final_message)
        return


    # 3. 执行交易，返还一个标准价格（例如，与扭蛋重复时相同的价格）
    conversion_price = 750  

# 如果出售的是菜谱书，根据等级给不同的价格
    if is_recipe_book:
        rarity, _ = get_item_rarity_and_icon(item_to_sell)
        
        if rarity == "UR":
            conversion_price = 1500
        elif rarity == "SSR":
            conversion_price = 1000
        elif rarity == "SR":
            conversion_price = 750
        elif rarity == "R":
            conversion_price = 200
        else:
            conversion_price = 500   # 兜底价格，防止异常情况

    
    # 从背包中移除一个该物品
    inventory.remove(item_to_sell)
    consume_item(item_to_sell, 1) # 记录道具被消耗
    # 增加小鱼干数量
    new_fish_count = user['fish_count'] + conversion_price
    produce_item("小鱼干", conversion_price) # 记录鱼干产出

    # 4. 更新数据库
    update_user_assets_hybrid(user_id, {
        'inventory': inventory,  
        'fish_count': new_fish_count
    })

    # 5. 发送成功消息
    await matcher.finish(
        MessageSegment.at(user_id) +
        f"操作成功！你将一个多余的【{item_to_sell}】卖给了年年，换回了 {conversion_price} 条小鱼干！\n"
        f"你现在共有 {new_fish_count} 条小鱼干。"
    )



# 一键出售垃圾指令
sell_all_junk_matcher = on_command("一键出售垃圾", aliases={"卖垃圾", "出售垃圾"}, priority=5, block=True)


@sell_all_junk_matcher.handle()
@log_item_stats 
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])

    junk_to_sell = {}
    new_inventory = []
    total_earnings = 0

    # 1. 遍历玩家背包，筛选出垃圾和非垃圾
    for item in inventory:
        if item in RECYCLABLE_JUNK:
            junk_to_sell[item] = junk_to_sell.get(item, 0) + 1
        else:
            new_inventory.append(item)

    # 2. 如果没有垃圾，提前结束
    if not junk_to_sell:
        await matcher.finish("你的背包里干干净净，没有可以卖给年年的垃圾哦！")
        return

    # 3. 计算总收益并记录经济数据
    summary_lines = []
    for item_name, count in junk_to_sell.items():
        price = RECYCLABLE_JUNK[item_name]
        earnings = price * count
        total_earnings += earnings
        consume_item(item_name, count) # 记录消耗
        summary_lines.append(f"【{item_name}】x{count}")
    
    produce_item("小鱼干", total_earnings) # 记录产出

    # 4. 更新数据库
    new_fish_count = user['fish_count'] + total_earnings
    update_user_assets_hybrid(user_id, {
        'inventory': new_inventory,
        'fish_count': new_fish_count
    })

    await grant_achievement(bot, event, user_id, "炼金术士") 

    # 5. 构建并发送可爱的总结消息
    sold_summary = "\n".join(summary_lines)
    response = (
        f"哼，你又把一堆破烂带给我了！真是拿你没办法...\n"
        f"（年年一边抱怨，一边麻利地从你背包里清走了：）\n"
        f"--------------------\n"
        f"{sold_summary}\n"
        f"--------------------\n"
        f"“好啦好啦，这些就当我回收了！” 年年丢给你一个钱袋，“这些是你的辛苦费，一共 {total_earnings} 条小鱼干，不许嫌少哦！”\n"
        f"你现在共有 {new_fish_count} 条小鱼干。"
    )
    await matcher.finish(response)


sell_all_valuables_matcher = on_command("一键出售", aliases={"全部出售", "一键清仓"}, priority=5, block=True)

@sell_all_valuables_matcher.handle()
@log_item_stats 
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])

    # 创建一个字典，用于统计所有可直接出售给年年的贵重品及其数量。
    valuables_to_sell = {}
    # 创建一个列表，用于存放本次不出售的物品（即所有非 SELLABLE_ITEMS 的物品）。
    new_inventory = []
    # 初始化总收益为0。
    total_earnings = 0

    # 开始遍历玩家背包中的每一件物品。
    for item in inventory:
        # 现在只判断物品是否在 SELLABLE_ITEMS 字典中。
        if item in SELLABLE_ITEMS:
            valuables_to_sell[item] = valuables_to_sell.get(item, 0) + 1
        elif item in FISH_PRICE_INFO:
            valuables_to_sell[item] = valuables_to_sell.get(item, 0) + 1
        else:
            # 如果物品不是可出售的贵重品，则直接放入新背包列表，予以保留。
            new_inventory.append(item)

    if not valuables_to_sell:
        # 如果没有任何可出售的物品，则发送提醒消息并结束交互。
        await matcher.finish("主人，您的背包里没有可以出售给年年的贵重品哦。")
        return

    # 创建一个列表，用于生成出售小结。
    summary_lines = []
    # 遍历统计好的待售贵重品字典。
    for item_name, count in valuables_to_sell.items():
        price = 0 # 初始化价格为0

        # 检查物品是常规可售品还是鱼，并使用对应的方法计算价格
        if item_name in SELLABLE_ITEMS:
            price = SELLABLE_ITEMS[item_name]['price']
        elif item_name in FISH_PRICE_INFO:
            # 物品是鱼，通过平均重量计算标准收购价
            fish_info = FISH_PRICE_INFO[item_name]
            avg_weight = (fish_info["min_w"] + fish_info["max_w"]) / 2
            price = int(avg_weight * fish_info["price_kg"])
            # 设置最低收购价，体现年年的“仁慈”
            if price < 1 and fish_info["price_kg"] > 0:
                price = 1

        # 如果价格有效（大于0），则进行交易计算
        if price > 0:
            # 计算该物品的总收益。
            earnings = price * count
            # 累加到总收益中。
            total_earnings += earnings
            # 遵从经济系统，记录【消耗】了对应数量的贵重品。
            consume_item(item_name, count)
            # 将出售信息（如：【闪耀的宝石】x3，共 4500 小鱼干）添加到小结列表中。
            summary_lines.append(f"【{item_name}】x{count}，共 {earnings} 小鱼干")
    
    produce_item("小鱼干", total_earnings)

    new_fish_count = user['fish_count'] + total_earnings
    update_user_assets_hybrid(user_id, {
        'inventory': new_inventory,
        'fish_count': new_fish_count
    })

    sold_summary = "\n".join(summary_lines)
    response = (
        f"“哼哼，要把这些都换成小鱼干吗？真拿你没办法！”\n"
        f"年年帮你清点了背包里所有可以卖掉的东西，本次共出售了：\n"
        f"--------------------\n"
        f"{sold_summary}\n"
        f"--------------------\n"
        f"总计为你换回了 {total_earnings} 条小鱼干！\n"
        f"“好啦，都给你！快看看你的小金库吧！”\n"
        f"你现在共有 {new_fish_count} 条小鱼干。"
    )
    
    # 发送最终构建好的、纯粹的总结消息，并结束本次交互。
    await matcher.finish(response)


