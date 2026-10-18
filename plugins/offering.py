import random
import asyncio
from collections import Counter
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment

# 从其他模块导入数据和函数，确保功能无缝衔接
from common.data_manager import db, User, get_or_create_user, log_item_stats, consume_item, produce_item, update_user_assets_hybrid
# 从 shop.py 导入核心数据，用于动态生成商店
from .shop import (
    get_item_rarity_and_icon,
    UNIQUE_ITEMS,
    ITEM_DESCRIPTIONS # 全物品描述字典
)
from .achievements import grant_achievement

# 核心配置
UNLOCK_ITEM_NAME = "猫神的零食罐"

# 1. 羁绊星尘价值体系：根据稀有度定义物品转化成的星尘数量
STARDUST_VALUE_MAP = {
    "UR": 1000,
    "SSR": 150,
    "SR": 25,
    "R": 5,
    "JUNK": 1
}

# 禁止献上的任务道具和专属奖励。
NON_OFFERABLE_ITEMS = [
    "羁绊的信物", "汐流之龙",  "《情感共鸣理论》"
]

# 3. 【【动态生成兑换商店】】
def _generate_offering_shop():
    """
    动态生成一个包含几乎所有可获得道具的兑换商店。
    """
    shop = {}
    # a. 添加固定的资源兑换
    shop["小鱼干x1000"] = {"cost": 100, "type": "resource", "value": 1000}

    # b. 遍历全物品描述字典，这是最全的物品来源
    for item_name in ITEM_DESCRIPTIONS.keys():
        # 跳过不可献祭的物品，这些物品自然也不可兑换
        if item_name in NON_OFFERABLE_ITEMS:
            continue
        
        # c. 计算兑换成本
        # 规则：兑换成本 = 物品献祭价值 * 20 (使其成为一个长期目标)
        rarity, _ = get_item_rarity_and_icon(item_name)
        sacrifice_value = STARDUST_VALUE_MAP.get(rarity, 1)
        # 确保最低成本，防止物品过于廉价
        redemption_cost = max(10, sacrifice_value * 20) 
        
        shop[item_name] = {"cost": redemption_cost, "type": "item"}

    return shop

# 程序启动时执行一次，生成完整的商店
OFFERING_SHOP_ITEMS = _generate_offering_shop()

# 指令定义
offering_system = on_command("猫神的零食罐", aliases={"我的零食罐", "羁绊星尘"}, priority=5, block=True)
offer_item = on_command("献上", aliases={"投喂零食罐"}, priority=5, block=True)
redeem_item = on_command("星尘兑换", aliases={"罐子兑换"}, priority=5, block=True)


@offering_system.handle()
async def handle_view_system(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    """
    处理查看“猫神的零食罐”状态的指令。
    支持按稀有度分页浏览商店。
    """
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    if UNLOCK_ITEM_NAME not in user.get('inventory', []):
        await matcher.finish("（你感觉背包里似乎缺少了某个能与年年分享宝物的关键羁绊之物...）")
        return

    # 剧情引入
    if not user.get('offering_system_unlocked', False):
        update_user_assets_hybrid(user_id, {'offering_system_unlocked': True})
        intro_text = (
            "你将【猫神的零食罐】拿了出来，年年看到后，开心地扑了上来！\n"
            "“喵~！就是这个！我们独一无二的宝藏仓库！”\n"
            "她把小脸贴在罐子上蹭了蹭，然后一脸期待地看着你：“快！我们快试试看！你可以用「/献上 [物品]」把不用的东西都‘喂’给它，它会把那些东西变成亮晶晶的【羁绊星尘】哦！”\n"
            "“等攒够了星尘，我就可以帮你从里面‘变’出你想要的东西啦！快用「/星尘兑换」试试吧！”\n\n"
            "【“猫神的零食罐”系统已激活！】"
        )
        await matcher.send(intro_text, at_sender=True)
        await asyncio.sleep(2)

    stardust_balance = user.get('bond_stardust', 0)
    rarity_filter = args.extract_plain_text().strip().upper()

    # 如果没有提供稀有度参数，显示主菜单
    if not rarity_filter:
        user_name = event.sender.card or event.sender.nickname

        # 构建节点
        def create_node(content: str) -> dict:
            return {"type": "node", "data": {"name": "年年", "uin": bot.self_id, "content": content}}

        # 节点1: 标题和星尘余额
        title_content = (
            f"“哼哼，想看看我的大宝贝零食罐里有什么吗？”\n"
            f"这是「{user_name}」为年年攒下的零食基金：\n\n"
            f"✨ 羁绊星尘: {stardust_balance}"
        )

        # 节点2: 如何增加星尘
        offer_guide_content = (
            "--- ✨ 增加星尘 ✨ ---\n"
            "▶ `/献上 [物品名] (数量)`\n"
            "   (数量可省略，默认为1；也可用 `全部`)\n"
            "   示例: `/献上 破靴子 全部`\n\n"
            "▶ `/献上 [稀有度]` (一键献上同级物品)\n"
            "   示例: `/献上 R` 或 `/献上 JUNK`"
        )

        # 节点3: 如何兑换和查看
        redeem_guide_content = (
            "--- 💎 兑换宝贝 & 查看列表 📚 ---\n"
            "▶ `/星尘兑换 [物品名] (数量)`\n"
            "   (数量可省略，默认为1)\n\n"
            "▶ `/猫神的零食罐 [稀有度]`\n"
            "   (查看可兑换列表，支持 UR/SSR/SR/R/JUNK)"
        )

        forward_nodes = [
            create_node(title_content),
            create_node(offer_guide_content),
            create_node(redeem_guide_content)
        ]
        
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
        return

    # 如果提供了稀有度参数，则显示对应列表
    if rarity_filter not in STARDUST_VALUE_MAP:
        await matcher.finish("稀有度不对哦！请输入 UR, SSR, SR, R, 或 JUNK 中的一个。")
        return

    # 筛选并格式化商品列表
    shop_list_content = [f"--- ⭐ {rarity_filter}级 兑换列表 ⭐ ---"]
    items_found = False
    for name, details in OFFERING_SHOP_ITEMS.items():
        item_rarity, _ = get_item_rarity_and_icon(name)
        if item_rarity == rarity_filter:
            shop_list_content.append(f"【{name}】: {details['cost']} 星尘")
            items_found = True
    
    if not items_found:
        shop_list_content.append("（这个稀有度的宝贝暂时还没有被发现哦！）")

    # 使用合并转发消息发送列表，防止刷屏
    messages = [
        {"type": "node", "data": {"name": "年年", "uin": bot.self_id, "content": "\n".join(shop_list_content)}}
    ]
    await bot.send_group_forward_msg(group_id=event.group_id, messages=messages)


@offer_item.handle()
@log_item_stats
async def handle_offer_item(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    """处理献上物品的指令"""
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    if UNLOCK_ITEM_NAME not in user.get('inventory', []):
        await matcher.finish("（你还没有可以献上物品的容器...似乎需要一个特殊的羁绊之物。）")
        return

    arg_text = args.extract_plain_text().strip()
    # 按稀有度一键献上
    rarity_to_offer = arg_text.upper()
    if rarity_to_offer in STARDUST_VALUE_MAP:
        inventory = user.get('inventory', [])
        items_to_offer = Counter()
        remaining_inventory = []
        
        for item in inventory:
            # 必须是非独特、非黑名单的物品
            if item not in UNIQUE_ITEMS and item not in NON_OFFERABLE_ITEMS:
                rarity, _ = get_item_rarity_and_icon(item)
                if rarity == rarity_to_offer:
                    items_to_offer[item] += 1
                    continue # 该物品已被归类，跳过
            remaining_inventory.append(item) # 保留不符合条件的物品

        if not items_to_offer:
            await matcher.finish(f"你的背包里没有可以献上的【{rarity_to_offer}】级物品哦。")
            return

        total_stardust_gain = 0
        offer_summary = []
        for item_name, count in items_to_offer.items():
            stardust_per_item = STARDUST_VALUE_MAP.get(rarity_to_offer, 1)
            gain = stardust_per_item * count
            total_stardust_gain += gain
            consume_item(item_name, count)
            offer_summary.append(f"【{item_name}】x{count}")

        new_stardust = user.get('bond_stardust', 0) + total_stardust_gain
        produce_item("羁绊星尘", total_stardust_gain)
        update_user_assets_hybrid(user_id, {'inventory': remaining_inventory, 'bond_stardust': new_stardust})

        await grant_achievement(bot, event, user_id, "神秘的等价交换")
        
        summary_text = "\n".join(offer_summary)
        await matcher.finish(
            f"“哇！一次性投喂这么多好吃的吗？”\n年年帮你将背包里所有【{rarity_to_offer}】级的宝贝都放进了零食罐！\n"
            f"--------------------\n{summary_text}\n--------------------\n"
            f"罐子发出了满足的光芒，共转化成了【✨羁绊星尘】x{total_stardust_gain}！\n"
            f"你现在共有 {new_stardust} 点羁绊星尘。"
        )
        return
    if not arg_text:
        await matcher.finish("你要献上什么好东西呀？格式：/献上 [物品名称] [数量]")
        return
        
    parts = arg_text.split()
    quantity = 1
    item_name = ""
    last_space_index = arg_text.rfind(' ')
    if last_space_index != -1:
        potential_quantity = arg_text[last_space_index + 1:]
        if potential_quantity.isdigit() or potential_quantity.lower() in ['all', '全部']:
            item_name = arg_text[:last_space_index].strip() 
            if potential_quantity.isdigit():
                quantity = int(potential_quantity)
            else:
                quantity = -1 # 代表“全部”
    
    # 去除物品名可能带有的引号
    if item_name.startswith('“') and item_name.endswith('”'):
        item_name = item_name[1:-1]
        
    if quantity == 0:
        await matcher.finish("数量不能是0啦，笨蛋！")
        return
        
    inventory = user.get('inventory', [])
    current_amount = inventory.count(item_name)
    
    if current_amount == 0:
        await matcher.finish(f"你的背包里没有【{item_name}】哦，是不是记错名字了？")
        return
        
    if quantity == -1:
        quantity = current_amount
        
    if current_amount < quantity:
        await matcher.finish(f"你的【{item_name}】数量不够哦，你只有{current_amount}个。")
        return
        
    if item_name in NON_OFFERABLE_ITEMS:
        await matcher.finish(f"“不行不行！”年年赶紧护住那个【{item_name}】，“这是我们之间最重要的回忆/宝物，怎么可以丢进罐子里！绝对不行！”")
        return
        
    rarity, _ = get_item_rarity_and_icon(item_name)
    stardust_per_item = STARDUST_VALUE_MAP.get(rarity, 1)
    total_stardust_gain = stardust_per_item * quantity
    
    for _ in range(quantity):
        inventory.remove(item_name)
    consume_item(item_name, quantity)
    
    current_stardust = user.get('bond_stardust', 0)
    new_stardust = current_stardust + total_stardust_gain
    produce_item("羁绊星尘", total_stardust_gain)
    
    update_user_assets_hybrid(user_id, {'inventory': inventory, 'bond_stardust': new_stardust})
    await grant_achievement(bot, event, user_id, "神秘的等价交换") 
    
    await matcher.finish(
        f"“谢谢你的礼物！”年年开心地接过你的【{item_name}】x{quantity}，小心翼翼地放进了零食罐里。\n"
        f"罐子发出了柔和的光芒，你的礼物转化成了【✨羁绊星尘】x{total_stardust_gain}！\n"
        f"你现在共有 {new_stardust} 点羁绊星尘。"
    )

@redeem_item.handle()
@log_item_stats
async def handle_redeem_item(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    """处理兑换物品的指令"""
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    if UNLOCK_ITEM_NAME not in user.get('inventory', []):
        await matcher.finish("（你还没有可以进行兑换的容器...似乎需要一个特殊的羁绊之物。）")
        return

    arg_text = args.extract_plain_text().strip()
    if not arg_text:
        await matcher.finish("你要兑换什么宝贝呀？格式：/星尘兑换 [物品名称] [数量]")
        return
        
    quantity = 1
    item_name_input = arg_text # 默认为全部参数都是物品名

    last_space_index = arg_text.rfind(' ')
    # 检查最后一个空格后是否为数字，如果是，则进行分割
    if last_space_index != -1:
        potential_quantity = arg_text[last_space_index + 1:]
        if potential_quantity.isdigit():
            item_name_input = arg_text[:last_space_index].strip()
            quantity = int(potential_quantity)
    
    # 去除物品名可能带有的引号
    if item_name_input.startswith('“') and item_name_input.endswith('”'):
        item_name_input = item_name_input[1:-1]
        
    if quantity <= 0:
        await matcher.finish("兑换数量必须大于0！")
        return
        
    target_item_key = None
    possible_matches = []
    # 先精确匹配，再模糊搜索
    for key in OFFERING_SHOP_ITEMS.keys():
        if item_name_input.lower() == key.lower():
            target_item_key = key
            break # 精确匹配成功，无需继续
        if item_name_input.lower() in key.lower():
            possible_matches.append(key)
            
    # 如果精确匹配失败，检查模糊匹配的结果
    if not target_item_key:
        if len(possible_matches) == 1:
            target_item_key = possible_matches[0]
            await matcher.send(f"（年年猜你想找的是不是【{target_item_key}】？已自动为你选择。）")
            await asyncio.sleep(1)
        elif len(possible_matches) > 1:
            matches_text = "\n".join([f"- {match}" for match in possible_matches[:5]]) # 最多显示5个
            await matcher.finish(f"呜...年年找到了好几个名字里带「{item_name_input}」的宝贝，你到底想要哪个呀？\n{matches_text}")
            return
            
    if not target_item_key:
        await matcher.finish(f"“呜...”年年翻了翻零食罐的兑换清单，“好像没有叫「{item_name_input}」的宝贝哦？你可以用「/猫神的零食罐 [稀有度]」查查看。”")
        return
        
    item_info = OFFERING_SHOP_ITEMS[target_item_key]
    total_cost = item_info['cost'] * quantity
    current_stardust = user.get('bond_stardust', 0)

    if current_stardust < total_cost:
        await matcher.finish(f"你的羁绊星尘不够哦！兑换需要{total_cost}点，还差{total_cost - current_stardust}点呢。")
        return

    new_stardust = current_stardust - total_cost
    consume_item("羁绊星尘", total_cost)
    
    update_payload = {'bond_stardust': new_stardust}
    response_item_name = ""
    inventory = user.get('inventory', [])

    if item_info['type'] == 'resource':
        if '鱼干' in target_item_key:
            fish_gain = item_info['value'] * quantity
            user['fish_count'] = user.get('fish_count', 0) + fish_gain
            update_payload['fish_count'] = user['fish_count']
            produce_item("小鱼干", fish_gain)
            response_item_name = f"{fish_gain}条小鱼干"
    else:
        response_item_name = target_item_key
        
        if response_item_name in UNIQUE_ITEMS and response_item_name in inventory:
             await matcher.finish(f"你的背包里已经有一个【{response_item_name}】啦，这是独一无二的宝贝，不能再兑换了哦！")
             return
             
        for _ in range(quantity):
            inventory.append(response_item_name)
        
        update_payload['inventory'] = inventory
        produce_item(response_item_name, quantity)

    update_user_assets_hybrid(user_id, update_payload)
    await grant_achievement(bot, event, user_id, "星尘淘宝客") # 触发兑换成就
    
    await matcher.finish(
        f"“哼哼，既然你这么有诚意，这个就赏给你好了！”\n年年把小手伸进零食罐里掏了掏，帮你拿出了【{response_item_name}】！\n"
        f"本次消耗了 {total_cost} 点羁绊星尘，剩余 {new_stardust} 点。"
    )
