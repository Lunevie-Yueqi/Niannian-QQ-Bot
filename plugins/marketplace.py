import time
import random
from typing import List
from collections import Counter
from typing import List, Dict 
from .achievements import grant_achievement
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from common.config import MARKET_TAX_RATE, CONSIGNMENT_TAX_RATE, bot_state, save_bot_state, adjust_niannian_vault
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    MessageSegment
)

from common.data_manager import (
    get_or_create_user,
    db,
    User,
    log_item_stats,
    produce_item,
    consume_item,
    add_user_memory,  # 安全写入离线记忆，绝不会触发私聊报错
    update_user_assets_hybrid,
    create_market_listing,
    delist_market_listing,
    purchase_market_listing,
    npc_purchase_market_listing,
)
# 从商店插件导入唯一道具列表，用于购买时检查
from .shop import UNIQUE_ITEMS


async def _send_notification(
    bot: Bot, 
    group_id: int, 
    target_user_id: str, 
    private_message: str, 
    public_fallback_message: str
):
    """
    一个万能的通知函数。优先尝试私聊，如果失败则在群内@用户。
    :param bot: Bot实例
    :param group_id: 当前群聊ID，用于备用方案
    :param target_user_id: 目标用户ID
    :param private_message: 想要发送的私聊内容
    :param public_fallback_message: 私聊失败时，在群里@对方并显示的内容
    """
    try:
        await bot.send_private_msg(user_id=int(target_user_id), message=private_message)
        print(f"成功向 {target_user_id} 发送私聊通知。")
    except Exception as e:
        print(f"私聊用户 {target_user_id} 失败: {e}。切换至群内@通知。")
        try:
            # 构造备用消息，在群里@用户
            fallback_msg = MessageSegment.at(target_user_id) + " " + public_fallback_message
            await bot.send_group_msg(group_id=group_id, message=fallback_msg)
        except Exception as e2:
            print(f"群内@用户 {target_user_id} 也失败了: {e2}")



# 交易所配置
ITEMS_PER_PAGE = 15     # 交易所每页显示15个商品
BARGAIN_EXPIRATION_TIME = 3600 # 砍价有效期1小时(3600秒)，让交易节奏更快！


# 市场后台巡逻系统配置
# 此处通过异步函数静默处理幽灵商品，不进行任何私聊，仅修改数据库状态。
MARKET_GHOST_TIMEOUT = 14 * 86400  # 14天判定为弃坑/退群
MARKET_NPC_BUY_TIMEOUT = 7 * 86400 # 7天滞销触发 NPC 回收

async def _run_market_cleanup():
    """在玩家打开交易所时清理无效商品，并由 NPC 收购滞销品。更新数据库及离线记忆，不发送私聊或群消息。"""
    market_table = db.table('marketplace')
    active_listings = market_table.search(User.status == 'active')
    current_time = time.time()
    
    for listing in active_listings:
        list_time = listing.get('list_time', current_time)
        age = current_time - list_time
        item_name = listing['item_name']
        quantity = listing.get('quantity', 1)
        original_price = listing['price']
        seller_id = listing['seller_id']
        listing_id = listing.doc_id

  # 1. 幽灵摊位清理（14天）
        if age > MARKET_GHOST_TIMEOUT:
            market_table.update({'status': 'confiscated'}, doc_ids=[listing_id])
            
            ghost_msg = (
                f"年年望着空荡荡的摊位，耳朵微微垂了下来：“什么嘛...走之前连句再见都不说。”\n"
                f"她默默把摊位上落灰的【{item_name}】收进了次元保险箱。“哼，要是哪天你这个笨蛋回来了，想赎回去可是要交十倍保管费的！”"
            )
            add_user_memory(seller_id, "market_confiscated", ghost_msg, duration_days=30)
            continue

      # NPC 随机收购上架超过 7 天的物品。
        elif age > MARKET_NPC_BUY_TIMEOUT:
            # 1. 尝试获取物品的真实稀有度和系统理论价值
            rarity, _ = get_item_rarity_and_icon(item_name)
            base_value = estimate_item_value(item_name)
            
            # 2. 处理“完全未定义”的物品
            if not base_value or base_value <= 0:
                # 没有任何系统价值的未知物品，强制按 1 小鱼干回收，杜绝玩家挂高价骗钱
                buy_price = 1
                total_earnings = buy_price * quantity
                npc_name = "神秘商人"
                action_text = f"神秘商人压低帽檐，端详着【{item_name}】：“这玩意儿暗巷的情报网里都没记录...算你运气好，1条小鱼干，我收去研究研究。”"
            
            # 3. 处理“已定义”的物品
            else:
                buy_price = max(1, int(base_value * 0.1))
                total_earnings = buy_price * quantity
                
                # UR/SSR 或者是寄售的高级宝物
                if rarity in ["UR", "UR_COMPONENT", "SSR"] or listing.get('is_consignment'):
                    npc_name = "胖猫老板"
                    action_text = f"胖猫老板巡视暗巷时瞥了一眼：“这高档货放这都快落灰了，简直是暴殄天物！”他随手扔下一袋硬币，以黑市底价回收了你的【{item_name}】。"
                # 有明确系统低价值的物品，或者稀有度为 R
                elif rarity == "R" or base_value <= 50:
                    npc_name = "流浪橘猫"
                    action_text = f"街角的流浪橘猫趁着夜色窜出，护食般叼起摊位上的【{item_name}】就跑，并在你的钱箱里留下了几枚带着牙印的小鱼干。"
                # 剩下的中层物品（如 SR）
                else:
                    npc_name = "神秘商人"
                    action_text = f"神秘商人压低帽檐，以极低的价格悄悄打包了你的【{item_name}】。“这笔交易...你不亏，总比烂在架子上好。”"

            # 资金结算与离线记忆写入
            if npc_purchase_market_listing(listing_id, npc_name, total_earnings):
                add_user_memory(seller_id, "market_npc_buy", action_text, duration_days=15)

# 从shop模块导入宝物清单和价值评估函数
from .shop import (
    CONSIGNMENT_ONLY_ITEMS, 
    estimate_item_value, 
    get_item_rarity_and_icon,
    SPECIAL_VALUE_OVERRIDES,  
    UR_CRAFTING_PATHS         
)
import asyncio

# 阶梯式上架手续费率
RARITY_LISTING_FEE_RATES = {
    "UR_COMPONENT": 0.40, 
    "UR": 0.35,
    "SSR": 0.30,
    "SR": 0.15,
    "R": 0.02,
}
MIN_LISTING_FEE = 100 # 提升最低手续费门槛

# 辅助函数
def create_node(bot_id: str, content: str, name: str = "年年交易所") -> Dict:
    """创建合并转发消息节点"""
    return {"type": "node", "data": {"name": name, "uin": bot_id, "content": content}}


# 交易所指令

# 上架物品
list_item_matcher = on_command("上架", priority=5, block=True)
@list_item_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    params = args.extract_plain_text().strip().split()

    if len(params) == 2:
        item_name, price_str = params[0], params[1]
        quantity_str = "1"
    elif len(params) == 3:
        item_name, quantity_str, price_str = params[0], params[1], params[2]
    else:
        # 更新帮助文本，告知用户新功能
        await matcher.finish(
            "指令格式不对哦！\n"
            "格式：/上架 [物品名称] [数量] [单价]\n"
            "例如：/上架 高级鱼饵 10 200\n"
            "（也可以不输入数量，会默认上架1个）"
        )
        return

    # 统一校验数量和价格
    if not quantity_str.isdigit() or int(quantity_str) <= 0 or \
       not price_str.isdigit() or int(price_str) <= 0:
        await matcher.finish("“数量和价格都必须是正整数哦！”年年帮你指出了错误。")
        return
    
    price = int(price_str)
    quantity = int(quantity_str)

    # 定义一个不可交易的物品列表。
    UNTRADABLE_ITEMS = [
        "奇迹的核心", "年年的金色呆毛",
        "聆星祈愿匣", "月白祈愿札", "星穹祈愿札",
    ]

    if item_name in UNTRADABLE_ITEMS:
        await matcher.finish(f"喵！？【{item_name}】是与灵魂绑定的无价之宝，不能用来交易哦！")
        return

    # 【宝物鉴定与寄售系统】
    is_consignment = False
    final_price = price # 默认为玩家输入的价格

    if item_name in CONSIGNMENT_ONLY_ITEMS:
        is_consignment = True
        estimated_value = estimate_item_value(item_name)
        min_consignment_price = max(500, int(estimated_value * 0.8))

        if price < min_consignment_price:
            final_price = min_consignment_price
            await matcher.send(
                f"“等一下！” 年年突然跳出来按住了你的手！\n"
                f"“【{item_name}】可是非常珍贵的宝物，怎么能用 {price} 这么低的价格就卖掉呢！这简直是对宝物的侮辱喵！”\n"
                f"“哼，为了维护市场的秩序，也为了不让你这个笨蛋吃亏，本猫娘决定了！这件宝物必须由我来寄售！”\n"
                f"“经过我的专业鉴定，它的最低价值是【{final_price}】条小鱼干！就按这个价格上架啦，不许有意见！”"
            )
            await asyncio.sleep(2.5)
        else:
            final_price = price
            await matcher.send(f"“哦哦！是【{item_name}】！” 年年两眼放光，“你很有眼光嘛，知道它值【{final_price}】这么多！放心交给我吧，我会把它卖个好价钱的！”")
            await asyncio.sleep(1.5)

    price = final_price
    
    inventory = user_data.get('inventory', [])
    if inventory.count(item_name) < quantity:
        await matcher.finish(f"你的背包里好像没有那么多【{item_name}】哦，你只有{inventory.count(item_name)}个，怎么上架{quantity}个呢？")
        return
        
    
    # 1. 初始化用于计算费用的基础价格 和 费率类型
    fee_base_price = price
    fee_rate_type = ""

    # 2. 【最高优先级】检查是否为特殊价值覆盖道具
    if item_name in SPECIAL_VALUE_OVERRIDES:
        fee_base_price = SPECIAL_VALUE_OVERRIDES[item_name]
        rarity, _ = get_item_rarity_and_icon(item_name) # 获取其自身评级用于费率
        fee_rate_type = rarity
        print(f"[手续费计算] 触发特殊价值覆盖：【{item_name}】基础价值定为 {fee_base_price}")

    # 3. 【第二优先级】检查是否为UR组件
    else:
        for ur_item, data in UR_CRAFTING_PATHS.items():
            if item_name in data["components"]:
                # 价值继承：组件的基础价值 = 最终UR道具总价值 / 组件数量
                num_components = len(data["components"])
                inherited_value = data["value"] / num_components # 1. 先计算出系统评估的理论价值
                
                # 为了防止手续费高于售价的极端情况发生（例如玩家低价出售碎片），
                # 以系统继承价值和实际售价中的较低值计算手续费。
                # 这既能防止玩家通过标高价出售高价值物品时正常收费，也保证了低价出售时手续费的合理性。
                fee_base_price = min(inherited_value, price) 
                
                fee_rate_type = "UR_COMPONENT" # 费率依然采用高档的UR组件费率
                print(f"[手续费计算] 触发价值继承：【{item_name}】作为【{ur_item}】的组件，系统评估价值为 {inherited_value}，玩家售价为 {price}。最终手续费计算基准价定为 {fee_base_price}")
                break # 找到后即跳出循环

    # 4. 【最低优先级】如果以上都不是，则使用常规稀有度费率
    if not fee_rate_type:
        rarity, _ = get_item_rarity_and_icon(item_name)
        fee_rate_type = rarity
        fee_base_price = price # 常规道具的费用基础就是其售价

    # 5. 根据最终确定的费率类型和基础价格，计算最终手续费
    fee_rate = RARITY_LISTING_FEE_RATES.get(fee_rate_type, RARITY_LISTING_FEE_RATES["R"])
    fee_per_item = max(MIN_LISTING_FEE, int(fee_base_price * fee_rate))
    total_listing_fee = fee_per_item * quantity

    if user_data['fish_count'] < total_listing_fee:
        await matcher.finish(f"“想摆摊要先交摊位费哦！”年年伸出爪爪，“这次上架{quantity}个【{item_name}】，总摊位费是{total_listing_fee}条小鱼干，你的钱不够呢！”")
        return


# 摊位费分红（假设年年留60%，40%是请保安和保洁的成本）
    piggy_profit = int(total_listing_fee * 0.6)

    listing_data = {
        "seller_id": user_id,
        "seller_name": event.sender.card or event.sender.nickname,
        "item_name": item_name,
        "price": price,       
        "quantity": quantity,  
        "list_time": time.time(),
        "status": "active",
        "bargain_info": None,
       "is_consignment": is_consignment # 为商品打上寄售标签
    }
    try:
        listing_id = create_market_listing(
            user_id, item_name, quantity, total_listing_fee, piggy_profit, listing_data
        )
    except ValueError:
        await matcher.finish("上架时资产状态发生了变化，请重新确认背包和小鱼干后再试一次哦！")
        return
    consume_item(item_name, quantity, track_recent_flow=False)
    consume_item("小鱼干", total_listing_fee)

    await grant_achievement(bot, event, user_id, "商业新星")

    if price > 10000 and not is_consignment: # 寄售品不再触发此吐槽
        await matcher.send(f"喵哇！你对你的宝贝【{item_name}】这么有信心吗？标价这么高，能不能卖出去就看缘分咯！")
    elif item_name in ["破靴子", "水草", "破渔网"]:
         await matcher.send(f"噗...你连【{item_name}】都拿来卖吗？好吧好吧，万一有哪个品味独特的收藏家呢...")
    
# 说明交易费用。
    await matcher.finish(
        f"好嘞！年年帮你把 {quantity} 个【{item_name}】擦得亮晶晶地摆上了货架，\n"
        f"并收走了【{total_listing_fee}】条小鱼干的摊位费。\n"
        f"（年年拍了拍胸脯：“别嫌贵哦！在暗巷租地盘、雇佣猫咪保安不要钱的吗？去掉成本，本猫娘最后也就赚个 {piggy_profit} 条的辛苦钱啦！”）\n"
        f"你的商品清单ID是【{listing_id}】，祝你生意兴隆！"
    )


# 分页查看交易所
view_market_matcher = on_command("交易所", aliases={"市场"}, priority=5, block=True)
@view_market_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    # 市场安全巡逻触发器
    # 每 1800 秒触发一次，确保不频繁读取数据库
    if not hasattr(view_market_matcher, '_last_cleanup') or (time.time() - view_market_matcher._last_cleanup > 1800):
        asyncio.create_task(_run_market_cleanup())
        view_market_matcher._last_cleanup = time.time()

    market_table = db.table('marketplace')
    active_listings = market_table.search(User.status == 'active')

    if not active_listings:
        await matcher.finish("现在的交易所空空如也，快去成为第一个摆摊的小老板吧！")
        return

    # 分页逻辑
    arg_text = args.extract_plain_text().strip()
    page = 1
    if arg_text.isdigit():
        page = int(arg_text)

    active_listings.sort(key=lambda x: x['list_time'], reverse=True)
    total_pages = (len(active_listings) + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE

    if page < 1 or page > total_pages:
        await matcher.finish(f"页码输入错误！现在只有 1-{total_pages} 页哦。")
        return

    start_index = (page - 1) * ITEMS_PER_PAGE
    end_index = start_index + ITEMS_PER_PAGE
    paginated_listings = active_listings[start_index:end_index]

    def create_node(content: str) -> dict:
        return {"type": "node", "data": {"name": "年年交易所", "uin": bot.self_id, "content": content}}

    forward_nodes: List[dict] = []
    
    title_text = f"走过路过不要错过！年年交易所今日特选商品！(第 {page}/{total_pages} 页)"
    forward_nodes.append(create_node(title_text))

    for listing in paginated_listings:
        listing_id = listing.doc_id
        quantity = listing.get('quantity', 1)

        item_name_display = listing['item_name']
        if listing.get('is_consignment'):
            item_name_display = f"【年年寄售】{item_name_display} 💎"


        item_text = (
            f"【清单ID: {listing_id}】\n"
            f"▶ 物品: {listing['item_name']}\n"
            f"▶ 数量: {quantity}\n"
            f"▶ 单价: {listing['price']} 小鱼干\n"
            f"▶ 卖家: {listing['seller_name']}"
        )
        bargain_info = listing.get("bargain_info")
        if bargain_info and time.time() < bargain_info.get("expires_at", 0):
             item_text += "\n▶ 状态: 商谈中..."
        forward_nodes.append(create_node(item_text))

    footer_text = f"使用「/购买 [清单ID]」来把它带回家吧！\n（年年要收取{MARKET_TAX_RATE*100:.0f}%的交易税作为中介费哦~）"
    if total_pages > 1:
        footer_text += "\n使用「/交易所 [页码]」可以翻页查看更多商品！"
        
    forward_nodes.append(create_node(footer_text))
    
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        await matcher.finish(f"呜...交易所的清单太长，年年打包失败了...错误: {e}")



# 下架物品
delist_matcher = on_command("下架", priority=5, block=True)
@delist_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    
    listing_id_str = args.extract_plain_text().strip()
    if not listing_id_str.isdigit():
        await matcher.finish("请输入正确的清单ID哦！格式：/下架 [清单ID]")
        return
        
    listing_id = int(listing_id_str)
    market_table = db.table('marketplace')
    listing = market_table.get(doc_id=listing_id)

    if not listing or listing.get('status') != 'active':
        await matcher.finish("这个商品不存在或已交易，无法下架哦。")
        return
        
    if listing['seller_id'] != user_id:
        await matcher.finish("“喂！不许动别人的摊位！”年年生气地护住了货架。")
        return

    item_name = listing['item_name']
    quantity = listing.get('quantity', 1) 
    try:
        delist_market_listing(user_id, listing_id)
    except (ValueError, PermissionError):
        await matcher.finish("商品状态刚刚发生了变化，请刷新交易所后再试哦。")
        return
    produce_item(item_name, quantity, track_recent_flow=False)

    #  步骤3: 最后再发送消息并结束函数，并移除重复的finish调用
    await matcher.finish(f"“改变主意啦？”年年帮你把 {quantity} 个【{item_name}】从货架上拿了下来，重新放回了你的背包。“摊位费我可不退哦，哼~”")

my_listings_matcher = on_command("我的摊位", aliases={"我的上架"}, priority=5, block=True)
@my_listings_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    market_table = db.table('marketplace')
    
    my_active_listings = market_table.search((User.seller_id == user_id) & (User.status == 'active'))

    if not my_active_listings:
        await matcher.finish("你当前没有在交易所上架任何物品哦，快用「/上架」指令成为小商人吧！")
        return

    def create_node(content: str) -> dict:
        return {"type": "node", "data": {"name": "我的摊位", "uin": bot.self_id, "content": content}}

    forward_nodes: List[dict] = []
    
    user_name = event.sender.card or event.sender.nickname
    title_text = f"这是「{user_name}」的个人摊位，年年帮你把正在出售的宝贝都整理好啦！"
    forward_nodes.append(create_node(title_text))

    for listing in my_active_listings:
        listing_id = listing.doc_id
        quantity = listing.get('quantity', 1)
        item_text = (
            f"【清单ID: {listing_id}】\n"
            f"▶ 物品: {listing['item_name']}\n"
            f"▶ 数量: {quantity}\n"
            f"▶ 单价: {listing['price']} 小鱼干"
        )
        bargain_info = listing.get("bargain_info")
        if bargain_info and time.time() < bargain_info.get("expires_at", 0):
             item_text += "\n▶ 状态: 商谈中..."

        forward_nodes.append(create_node(item_text))
    
    footer_text = "如果想取消某个商品的售卖，请使用「/下架 [清单ID]」哦！"
    forward_nodes.append(create_node(footer_text))
    
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        await matcher.finish(f"呜...你的摊位好大，年年打包失败了...错误: {e}")


# 6. 增发起砍价
bargain_matcher = on_command("砍价", priority=5, block=True)
@bargain_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    buyer_data = get_or_create_user(user_id)
    params = args.extract_plain_text().strip().split()

    if len(params) < 2:
        await matcher.finish("指令格式不对哦！\n格式：/砍价 [清单ID] [你的出价]")
        return
        
    listing_id_str, offer_price_str = params[0], params[1]

    if not listing_id_str.isdigit() or not offer_price_str.isdigit() or int(offer_price_str) <= 0:
        await matcher.finish("“清单ID和出价都必须是正整数哦！”年年提醒道。")
        return

    listing_id = int(listing_id_str)
    offer_price = int(offer_price_str)
    
    market_table = db.table('marketplace')
    listing = market_table.get(doc_id=listing_id)

    if not listing or listing.get('status') != 'active':
        await matcher.finish("这个商品不存在或者已经被买走啦！")
        return

    if listing.get('is_consignment'):
        await matcher.finish(f"“不行不行！”年年张开双臂护住商品，“【{listing['item_name']}】可是我亲自鉴定的宝物，价格是固定的，不许砍价！”")
        return

    if listing['seller_id'] == user_id:
        await matcher.finish("“自己跟自己砍价？你是在演戏给谁看呀！”")
        return

    if offer_price >= listing['price']:
        await matcher.finish("“喂喂，你这叫砍价吗？出价要比原价低才行哦！想这个价买的话，直接用「/购买」指令就好啦！”")
        return
        
    bargain_info = listing.get("bargain_info")
    if bargain_info and time.time() < bargain_info.get("expires_at", 0):
        await matcher.finish("这件商品正在被别人砍价呢，一次只能有一个人商谈哦，请稍等一下吧！")
        return

    quantity = listing.get('quantity', 1)
    total_price = offer_price * quantity
    
    if buyer_data['fish_count'] < total_price:
        await matcher.finish(f"“你的小鱼干不够呀！”年年戳了戳你的钱包，“你对{quantity}个商品出价{offer_price}/个，总价是{total_price}，但你身上只有{buyer_data['fish_count']}条哦。”")
        return

    # 设置砍价信息和1小时的过期时间
    new_bargain_info = {
        "buyer_id": user_id,
        "buyer_name": event.sender.card or event.sender.nickname,
        "offer_price": offer_price,
        "expires_at": time.time() + BARGAIN_EXPIRATION_TIME
    }
    market_table.update({"bargain_info": new_bargain_info}, doc_ids=[listing_id])
    
    await matcher.send("你的砍价请求已发送！年年已经帮你飞鸽传书给卖家啦！请在1小时内等待对方的回应哦~")
    
    # 使用万能通知器，确保卖家能收到消息
    seller_id = listing['seller_id']

    # 尝试私聊通知卖家
    try:
        seller_id = listing['seller_id']
        seller_msg = (
            f"喵~！有人对你上架的【{listing['item_name']}】(清单ID: {listing_id}) 发起了砍价请求！\n"
            f"--------------------\n"
            f"▶ 原价: {listing['price']} 小鱼干\n"
            f"▶ 对方出价: {offer_price} 小鱼干\n"
            f"--------------------\n"
            f"你可以在1小时内，在任意群聊中通过指令回应：\n"
            f"  - 「/接受砍价 {listing_id}」\n"
            f"  - 「/拒绝砍价 {listing_id}」\n"
            f"（超时不回应，砍价请求会自动失效哦！）"
        )
        await bot.send_private_msg(user_id=int(seller_id), message=seller_msg)
    except Exception as e:
        print(f"向卖家 {listing['seller_id']} 发送砍价私聊通知失败: {e}")


# 7. 增接受砍价
accept_bargain_matcher = on_command("接受砍价", priority=4, block=True)
@accept_bargain_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    seller_id = str(event.user_id)
    listing_id_str = args.extract_plain_text().strip()

    if not listing_id_str.isdigit():
        await matcher.finish("请输入正确的清单ID哦！格式：/接受砍价 [清单ID]")
        return
        
    listing_id = int(listing_id_str)
    market_table = db.table('marketplace')
    listing = market_table.get(doc_id=listing_id)

    if not listing:
        await matcher.finish("没找到这个商品呀，是不是ID输错了？")
        return
        
    if listing['seller_id'] != seller_id:
        await matcher.finish("“喂！这不是你的商品，不能替别人做决定哦！”")
        return
        
    bargain_info = listing.get("bargain_info")
    if not bargain_info or time.time() > bargain_info.get("expires_at", 0):
        await matcher.finish("这个砍价请求已经过期或者不存在啦。")
        return

    # 执行交易
    buyer_id = bargain_info['buyer_id']
    offer_price = bargain_info['offer_price']
    item_name = listing['item_name']
    
    try:
        result = purchase_market_listing(
            buyer_id, listing_id, MARKET_TAX_RATE, seller_id=seller_id,
            bargain=True, unique_items=UNIQUE_ITEMS,
        )
    except ValueError:
        await matcher.finish(f"哎呀，真不巧！在你确认时买家「{bargain_info['buyer_name']}」的余额或商品状态发生了变化，交易没有执行。")
        return
    item_name = result['item_name']
    quantity = result['quantity']
    total_price = result['total_price']
    tax = result['tax']
    earnings = result['earnings']
    consume_item("小鱼干", total_price)
    produce_item(item_name, quantity, track_recent_flow=False)
    
    # 为卖家授予成就
    await grant_achievement(bot, event, seller_id, "开张大吉")
    await grant_achievement(bot, event, seller_id, "暗巷里的心软神")
    # 为买家也授予一个成就
    await grant_achievement(bot, event, buyer_id, "砍价高手")

    # 更新成功提示，显示完整交易信息
    await matcher.finish(f"交易达成！你接受了报价，以 {offer_price} 小鱼干的单价售出了 {quantity} 个【{item_name}】(总价: {total_price} 小鱼干)！\n扣除了{tax}条交易税后，你获得了{earnings}条小鱼干！")
    
    seller_name = event.sender.card or event.sender.nickname
    pm_msg = f"好消息！卖家「{seller_name}」接受了你对【{item_name}】的砍价请求！交易已完成，快去背包看看你的新宝贝吧！"
    fallback_msg = f"交易成功啦！你对【{item_name}】的砍价被卖家「{seller_name}」同意咯，快去背包看看你的新宝贝吧！"

    await _send_notification(bot, event.group_id, buyer_id, pm_msg, fallback_msg)

# 8. 增拒绝砍价
reject_bargain_matcher = on_command("拒绝砍价", priority=4, block=True)
@reject_bargain_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    seller_id = str(event.user_id)
    listing_id_str = args.extract_plain_text().strip()

    if not listing_id_str.isdigit():
        await matcher.finish("请输入正确的清单ID哦！格式：/拒绝砍价 [清单ID]")
        return
        
    listing_id = int(listing_id_str)
    market_table = db.table('marketplace')
    listing = market_table.get(doc_id=listing_id)
    
    if not listing or listing['seller_id'] != seller_id:
        await matcher.finish("这不是你的商品，无法操作哦。")
        return
        
    bargain_info = listing.get("bargain_info")
    if not bargain_info:
        await matcher.finish("这件商品当前没有待处理的砍价请求。")
        return
        
    buyer_id = bargain_info['buyer_id']
    item_name = listing['item_name']
    
    # 清除砍价信息，让商品重新变得可购买
    market_table.update({"bargain_info": None}, doc_ids=[listing_id])
    
    await matcher.finish(f"“哼，就知道那个价格不行！”你已经拒绝了对方的砍价请求，你的商品【{item_name}】现在又可以被大家正常购买和砍价啦！")
    
    seller_name = event.sender.card or event.sender.nickname
    pm_msg = f"呜...坏消息...\n你对【{item_name}】的砍价请求被卖家「{seller_name}」残忍地拒绝了。\n再看看别的宝贝吧！"
    fallback_msg = f"哎呀，真遗憾...你对【{item_name}】的砍价请求被卖家「{seller_name}」拒绝了呢，再看看别的吧！"

    await _send_notification(bot, event.group_id, buyer_id, pm_msg, fallback_msg)
