import asyncio
import random
import time
from nonebot import on_command, get_bot
from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageSegment
from nonebot.params import CommandArg, Message
from nonebot.matcher import Matcher
from nonebot_plugin_apscheduler import scheduler
from nonebot.permission import SUPERUSER

# 严格使用你原有的核心配置与数据管理器
from common.config import bot_state, GROUPS_FOR_BROADCAST
from common.data_manager import get_or_create_user, db, User, produce_item, consume_item, update_user_assets_hybrid, settle_black_market_auction
from common.service_registry import register_service
from common.progression_sources import is_open_random_reward
from .achievements import grant_achievement
# ---
# 完全动态提取你原有的真实物品池与价值体系
# ---
try:
    # 从钓鱼和商店读取物品数据。
    try:
        from plugins.fishing import FISH_POOL
    except ImportError:
        from plugins.fishing_2 import FISH_POOL

    from plugins.shop import JUNK_ITEMS_LIST, MANUAL_RARITY_MAP, estimate_item_value
except ImportError:
    # 极端情况下的安全兜底，防止因为加载顺序导致机器人崩溃
    FISH_POOL = []
    JUNK_ITEMS_LIST = ["水草", "破靴子", "破渔网"]
    MANUAL_RARITY_MAP = {}
    def estimate_item_value(name): return 50

# 1. 解析真实鱼池，计算每条鱼的平均价值并记录活鱼名字
FISH_PRICES = {}
LIVE_FISH_NAMES = []
for fish_data in FISH_POOL:
    if isinstance(fish_data, (list, tuple)) and len(fish_data) >= 4:
        name, min_w, max_w, price_kg = fish_data[:4]
        if price_kg > 0:
            FISH_PRICES[name] = int(((min_w + max_w) / 2) * price_kg)
            LIVE_FISH_NAMES.append(name)

# 2. 动态提取装备、信物、高级道具池（全自动遍历，有多少装备就能开出多少装备）
UR_POOL = [
    name for name, rarity in MANUAL_RARITY_MAP.items()
    if rarity == "UR" and is_open_random_reward(name)
]
if not UR_POOL:
    UR_POOL = ["空棘鱼", "黄金锦鲤", "粉钻锦鲤"] # 兜底

SSR_SR_POOL = [
    name for name, rarity in MANUAL_RARITY_MAP.items()
    if rarity in ["SR", "SSR"] and is_open_random_reward(name)
]
if not SSR_SR_POOL:
    SSR_SR_POOL = ["高级鱼饵", "珍珠"] # 兜底

# 3. 提取材料天坑池（严格采用你原本的垃圾列表，绝不瞎编）
MATERIAL_DUMP_POOL = list(JUNK_ITEMS_LIST) if JUNK_ITEMS_LIST else ["水草", "破靴子", "破渔网"]
if "一小撮奇怪的沙子" not in MATERIAL_DUMP_POOL:
    MATERIAL_DUMP_POOL.append("一小撮奇怪的沙子")

# 黑市专属高价值物品字典，防止极品道具触发50兜底价
LOCAL_HIGH_VALUE_MAP = {
    "《家常小炒入门》": 1200,
    "《元气食堂的秘密》": 2500,
    "《山野珍馐集》": 3500,
    "《开拓者的食谱》": 4000,
    "《星与月的耳语》": 4200,
    "《无光之海的食谱》": 5000,
    "《海鲜的终极烹饪法》": 5500,
    "《林间甜点派对》": 5800,
    "《灵魂料理的艺术》": 8500,
    "《深海盛宴图鉴》": 9500,
    "《丰饶之家的秘典》": 12000,
    "《神话时代的食谱残章》": 15000,
    "《星运食典》": 18888,
    "百年灵芝": 5000,
    "混沌催化剂": 8000,
    "龙之鳞": 10000,
    "月神的眼泪": 12000,
    "月光珍珠": 6000,
    "神圣的金色鱼肉": 8000,
    "天使的羽毛": 10000,
    "时间的沙漏": 15000,
    "彩虹海参": 8000,
    "巨型鱿鱼的触手": 4000,
    "黄金海胆酱": 6000,
    "深海之光": 4000,
    "星之凝胶": 3000,
    "彩虹鳞片": 5000
}

# 初始化全局拍卖状态
if "black_market_auction" not in bot_state:
    bot_state["black_market_auction"] = {
        "is_active": False,
        "group_id": None,
        "base_price": 500,
        "highest_bid": 0,
        "highest_bidder_id": None,
        "highest_bidder_name": None,
        "contents": {},
        "tier": "NORMAL",
        "actual_value": 0 
    }

def generate_dynamic_box():
    """动态生成集装箱；线索与实物不固定对应，可能包含误导信息。"""
    # 严格落实：1% 血赚(极品)，9% 普通(回本/小赚)，90% 破防(血亏/天坑)
    tier_weights = [1, 9, 90] 
    tier = random.choices(["JACKPOT", "NORMAL", "TROLL"], weights=tier_weights, k=1)[0]
    
    contents = {}
    actual_value = 0

# 第一步：真实塞入物品
    if tier == "JACKPOT": 
        # 极品局：必出 UR 装备/信物
        for _ in range(random.randint(1, 2)):
            item = random.choice(UR_POOL)
            contents[item] = contents.get(item, 0) + 1
        # 额外塞入高价值活物
        fish = random.choice(["空棘鱼", "金枪鱼", "黄金锦鲤"])
        contents[fish] = contents.get(fish, 0) + 1
        
    elif tier == "NORMAL": 
        # 普通局：SR/SSR 装备、道具或稀有鱼
        for _ in range(random.randint(1, 3)):
            item = random.choice(SSR_SR_POOL)
            contents[item] = contents.get(item, 0) + random.randint(1, 2)
            
    else: 
        # 天坑破防局：海量基础垃圾材料 + 恶搞纸条
        for _ in range(random.randint(2, 4)):
            item = random.choice(MATERIAL_DUMP_POOL)
            contents[item] = contents.get(item, 0) + random.randint(5, 30) # 动辄上百个材料
        contents["一张写着“笨蛋”的便利贴"] = contents.get("一张写着“笨蛋”的便利贴", 0) + 1
        contents["水草"] = contents.get("水草", 0) + random.randint(5, 20) # 确保有湿气和海腥味

    # 第二步：根据塞入的真实物品，生成具有高度歧义的语言线索
    clues = []
    
    # 1. 气味与湿气线索（活鱼 vs 水草垃圾）
    has_sea_stuff = any(item in LIVE_FISH_NAMES or item in ["水草", "破渔网"] for item in contents.keys())
    has_live_fish = any(item in LIVE_FISH_NAMES for item in contents.keys())
    
    if has_live_fish:
        clues.append(random.choice([
            "箱子偶尔会猛地晃动一下，里面绝对有活着的大家伙！",
            "能听到里面传来明显的扑腾水花声！",
            "散发着极其浓烈的深海腥味，感觉像是刚从海里捞出来的。"
        ]))
    elif has_sea_stuff:
        # 使用海鲜特征描述垃圾材料。
        clues.append(random.choice([
            "箱子底部湿漉漉的，还在往下滴水...",
            "散发着极其浓烈的深海腥味，甚至有点发霉发臭。",
            "闻起来有一股潮湿的海潮味，里面应该装了水产物。"
        ]))
    else:
        clues.append("箱子密封得很严实，闻不出什么特别的气味。")

# 视觉线索可能与箱内物品不一致。
    has_ur = any(item in UR_POOL for item in contents.keys())
    has_troll_paper = "一张写着“笨蛋”的便利贴" in contents.keys()
    
    # 引入 30% 的概率发生“线索欺骗”
    is_visual_deception = random.random() < 0.30 

    if has_ur and not is_visual_deception:
        clues.append("缝隙里隐约透出一种让人心悸的奇异光芒，仿佛有灵气在流转！")
    elif has_ur and is_visual_deception:
        clues.append("外表平平无奇，甚至结满了肮脏的蜘蛛网，像是个被遗弃的垃圾箱。")
    elif (has_troll_paper or tier == "TROLL") and is_visual_deception:
        clues.append("不得了！缝隙里透出了刺眼的紫色与金色交织的强光！绝对是绝世珍宝！")
    else:
        clues.append("外壳生锈了，黑乎乎的，看不出里面有什么名堂。")

# 3. 重量与声音线索（神装 vs 几百个沙子水草）
    total_items = sum(contents.values())
    # 同时检查大型鱼，覆盖数量少但重量大的情况。
    has_big_fish = any(item in ["空棘鱼", "金枪鱼", "黄金锦鲤", "巨型鱿鱼", "皇带鱼", "翻车鱼"] for item in contents.keys())
    
    if total_items > 50 or has_big_fish:
        # 材料较多或包含大型鱼时，使用较重的重量线索。
        clues.append("死沉死沉的！起码有几十上百公斤！感觉里面被塞得满满当当！")
    elif total_items < 5:
        clues.append("重量出乎意料的轻，摇晃起来能听到清脆的碰撞声。")
    else:
        clues.append("大概十几公斤重，中规中矩的重量。")

# 计算箱内物品的理论估值。
    for name, count in contents.items():
        # 1. 优先查阅你辛辛苦苦写的手动高价值字典
        if name in LOCAL_HIGH_VALUE_MAP:
            base_val = LOCAL_HIGH_VALUE_MAP[name]
        # 2. 查阅真实鱼池价格
        elif name in FISH_PRICES:
            base_val = FISH_PRICES[name]
        else:
            # 3. 查阅全局商店估值系统
            base_val = estimate_item_value(name)
            
            # 4. 机制如果连商店都查不到（即返回了默认兜底价 50），直接给它一个巨大的随机保底价值！
            if base_val <= 50:
                base_val = random.randint(2000, 15000) # 未知物品的巨大随机价值区间
                
        actual_value += base_val * count

    # 强制将总价值转为整数，防止小数破坏沉浸感
    actual_value = int(actual_value)
    # 随机排列线索。
    random.shuffle(clues)
    return tier, contents, actual_value, clues
async def resolve_auction(group_id: int):
    """处理拍卖落锤结算"""
    bot = get_bot()
    auction = bot_state["black_market_auction"]
    if not auction["is_active"]: return
    
    winner_id = auction["highest_bidder_id"]
    winning_bid = auction["highest_bid"]
    winner_name = auction["highest_bidder_name"]
    contents = auction["contents"]
    tier = auction["tier"]
    auction_id = auction.get("auction_id") or (
        f"{auction.get('group_id')}:{float(auction.get('ends_at', 0)):.6f}"
    )

    if winner_id is None:
        auction["is_active"] = False
        await bot.send_group_msg(group_id=group_id, message="“时间到！竟然流拍了？！”\n年年气呼呼地踢了一脚集装箱，“一帮没眼光的穷光蛋！星界旅商已经拖着箱子溜走了！”")
        return

# ---
# NPC 截胡与故障鉴定系统（赌石真谛：全员都是瞎子）
    # ---
    actual_value = auction.get("actual_value", 0)
    
    # 1. 产生一个“故障的黑市鉴定仪估值”。误差极大！
    # 有 40% 的概率，鉴定仪会把垃圾识别成极品，或者把极品识别成垃圾
    if random.random() < 0.40:
        if tier == "TROLL":
            perceived_value = actual_value + random.randint(3000, 15000) # 垃圾爆表
        else:
            perceived_value = max(50, actual_value // random.randint(2, 10)) # 极品被看扁
    else:
        # 即使正常，也有 50% 的上下浮动误差
        perceived_value = int(actual_value * random.uniform(0.5, 1.5))

    # 2. 决定年年（或其他盲目买家）的预算。预算受当前玩家出价和故障估值的双重影响！
    instinct_roll = random.random()
    nian_budget = 0

    if instinct_roll < 0.20:
        # 20% 上头狂热：年年觉得这是改变猫生的机会！不管玩家出多少，她都要试着压一头（最高不超过她平时攒的极限小金库）
        nian_budget = winning_bid + random.randint(500, 3000)
        # 如果故障估值特别高，她甚至敢下血本
        if perceived_value > winning_bid:
            nian_budget = max(nian_budget, int(perceived_value * 0.8))
        # 设定猫娘的理智极限
        nian_budget = min(nian_budget, 18000) 
    elif instinct_roll < 0.50:
        # 30% 贪小便宜：年年觉得玩家出价低了，这东西能倒卖
        nian_budget = int(winning_bid * random.uniform(1.1, 1.5)) + 100
        # 如果预算超过 3000，她就会怂
        if nian_budget > 3000: nian_budget = 0
    else:
        # 50% 胆小/没兴趣：让玩家赢
        nian_budget = random.randint(100, max(500, winning_bid - 100))

    # 只有当年年的盲猜预算 大于 玩家的当前出价，且 大于 底价时，她才会头脑发热去截胡
    if nian_budget > 500 and winning_bid < nian_budget:
        # 年年截胡了！此时强制开箱结算她的盈亏。
        profit = actual_value - nian_budget

        if profit < 0:
            # 经典看走眼：花大价钱买了一堆毫无价值的垃圾（例如水草、破靴子等）
            intercept_msg = (
                f"“喂喂喂！这箱子闻起来全是大海的宝藏味！”年年猛地推开 {MessageSegment.at(winner_id)}，\n"
                f"“区区 {winning_bid} 小鱼干就想拿走？本姑娘出价 {nian_budget}！没收了！”\n"
                f"【系统提示：年年盲目自信强行截胡，拍卖流拍！】\n\n"
                f"“砰！”年年满怀期待地砸开箱子，结果里面竟然是...\n"
                f"一堆散发着海腥味的破烂玩意（黑市账面估值仅 {actual_value}）。\n"
                f"“骗、骗人的吧...”年年瘫坐在地上，看着瘪下去的钱包，眼角泛起泪花，“呜哇哇哇！我以前流浪时好不容易攒下的私房钱啊！星界旅商你这个大骗子！我不活了！”"
            )
        else:
            # 瞎猫碰上死耗子：赚了
            intercept_msg = (
                f"“等等！我的直觉告诉我，这箱子绝对不简单！”年年一把护住集装箱，\n"
                f"“本姑娘出价 {nian_budget}！不卖给你们了！”\n"
                f"【系统提示：年年强行截胡，拍卖流拍！】\n\n"
                f"“砰！”箱子砸开，里面竟然爆发出惊人的光芒（黑市账面估值高达 {actual_value}）！\n"
                f"“喵哈哈哈哈！”年年激动得尾巴都竖了起来，双手叉腰得意地看着周围，“看到没！这就是本猫娘敏锐的嗅觉！发财啦发财啦！今晚吃全鱼宴！”"
            )
        auction["is_active"] = False
        await bot.send_group_msg(group_id=group_id, message=intercept_msg)
        await grant_achievement(bot, None, winner_id, "猫娘的截胡")
        return# ---

    # ---
    # 结算逻辑：活鱼当场黑市折现，材料装备正常塞进背包
    # ---
    inventory_items = {}
    earned_fish = 0
    items_display = []

    for item_name, count in contents.items():
        if item_name in FISH_PRICES:
            # 活鱼绝不进背包，直接变现
            total_val = FISH_PRICES[item_name] * count
            earned_fish += total_val
            items_display.append(f"【{item_name}】x{count} (活物无法进仓库，已在黑市当场折现为 {total_val} 小鱼干)")
        else:
            # 装备、道具、垃圾材料进背包
            inventory_items[item_name] = inventory_items.get(item_name, 0) + count
            items_display.append(f"【{item_name}】x{count}")

    settlement = settle_black_market_auction(
        winner_id, winning_bid, inventory_items, earned_fish, auction_id
    )
    auction["is_active"] = False
    if settlement["status"] == "already_settled":
        return
    if settlement["status"] == "defaulted":
        penalty = settlement["penalty"]
        if penalty > 0:
            consume_item("小鱼干", penalty)
            punish_msg = (
                f"“当当当！最高出价者是...等等？！”\n年年愤怒地揪住 {MessageSegment.at(winner_id)} 的耳朵，\n"
                f"“穷鬼还敢乱喊价？！你包里根本没 {winning_bid} 小鱼干！导致流拍，旅商气得把箱子拖走了！”\n"
                f"“作为黑市违约金，没收你 {penalty} 小鱼干！大笨蛋！”"
            )
        else:
            punish_msg = (
                f"“当当当！最高出价者是...等等？！”\n年年鄙视地看着 {MessageSegment.at(winner_id)}，\n"
                f"“没钱还敢乱喊价？！可惜你是个穷光蛋，连违约金都扣不出来！快滚快滚！”"
            )
        await bot.send_group_msg(group_id=group_id, message=punish_msg)
        await grant_achievement(bot, None, winner_id, "口嗨的代价")
        return
    consume_item("小鱼干", winning_bid)
    if earned_fish > 0:
        produce_item("小鱼干", earned_fish)
    for item_name, count in inventory_items.items():
        produce_item(item_name, count)

    # 符合年年猫娘人设的揭晓文本
    items_str = "\n".join(items_display)

# 生成大幅波动的表面估值，与实际价值区分。
    fake_display_value = int(auction.get("actual_value", 500) * random.uniform(0.1, 4.0))

    if tier == "TROLL": 
        result_msg = (
            f"“砰！”沉重的集装箱被砸开，一股浓烈的发霉海潮味扑面而来！\n"
            f"全场死寂，里面竟然是堆积如山的：\n{items_str}\n\n"
            f"旁边的黑市破烂鉴定仪疯狂闪烁，竟然给出了【估值 {fake_display_value} 小鱼干】的离谱判定！\n"
            f"“哈哈哈哈哈哈！”年年笑得在地上打滚，疯狂拍地板，“{MessageSegment.at(winner_id)} 真是个绝世大笨蛋！花 {winning_bid} 现金买了一堆破烂！鉴定仪都坏掉了还在那滴滴叫呢！”\n"
            f"年年擦了擦眼角笑出的眼泪，傲娇地扬起下巴：“活该活该！这就是贪心的下场！大——笨——蛋！”"
        )
        await grant_achievement(bot, None, winner_id, "一锤定音的冤大头")
    elif tier == "JACKPOT": 
        result_msg = (
            f"“砰！”集装箱被砸开！刺眼的宝物光芒瞬间照亮了整个市场！\n里面竟然是：\n{items_str}\n\n"
            f"黑市鉴定仪屏幕疯狂跳动，发出刺耳的警报声，最终因为算力过载直接“砰”地冒烟黑屏了！\n"
            f"“呜哇哇哇！怎么可能！里面居然真有这种好东西！”年年咬着手帕，耳朵都耷拉了下来，满眼都是嫉妒的泪水，\n"
            f"“算你走狗屎运！花 {winning_bid} 小鱼干居然开出了这些...可恶可恶可恶！快收起来，本小姐看着就来气！今晚你要是不请我吃全鱼宴，我绝对不原谅你！”"
        )
        await grant_achievement(bot, None, winner_id, "星界盲盒欧皇")
    else: 
        result_msg = (
            f"“砰！”集装箱打开了。里面装的是：\n{items_str}\n\n"
            f"黑市鉴定仪象征性地闪了两下，给出了一个【估值 {fake_display_value} 小鱼干】的敷衍结果。\n"
            f"“切...我还以为是什么惊天大宝贝呢，就这？”年年甩了甩尾巴，有些扫兴。\n"
            f"“不管怎样，恭喜 {MessageSegment.at(winner_id)} 拿下。赶紧把你的东西搬走吧，别挡着本猫娘做生意喵。”"
        )

    await bot.send_group_msg(group_id=group_id, message=result_msg)

async def start_auction_event(group_id: int):
    """触发集装箱拍卖广播"""
    auction = bot_state["black_market_auction"]
    if auction["is_active"]: return
         
    tier, contents, actual_value, clues = generate_dynamic_box()
    
    auction["is_active"] = True
    auction["group_id"] = group_id
    auction["base_price"] = 500
    auction["highest_bid"] = 499
    auction["highest_bidder_id"] = None
    auction["contents"] = contents
    auction["tier"] = tier
    auction["actual_value"] = actual_value
    auction["ends_at"] = time.time() + 180
    auction["auction_id"] = f"{group_id}:{auction['ends_at']:.6f}"
    
    clues_str = "\n".join([f"    - {c}" for c in clues])
    announce_msg = (
        "🚨【神秘集装箱拍卖】突发！🚨\n"
        "星界旅商拖着一个【极其沉重的虚空盲盒集装箱】来到了市场！里面可能是无价的神器，也可能是成吨的废品！\n"
        "年年围着箱子转了一圈，给出线索：\n"
        f"{clues_str}\n"
        f"💰 底价：500 小鱼干！\n"
        f"⏳ 倒计时 3 分钟！发送「/出价 [金额]」 开始竞拍！\n"
        f"【注意】箱内若开出活鱼，将自动按黑市价折算为小鱼干！装备、材料与信物会直接塞进你的仓库！"
    )

    bot = get_bot()
    try:
        await bot.send_group_msg(group_id=group_id, message=announce_msg)
        asyncio.create_task(countdown_and_resolve(group_id))
    except Exception:
        auction["is_active"] = False

async def countdown_and_resolve(group_id: int):
    """后台倒计时3分钟"""
    await asyncio.sleep(180)
    await resolve_auction(group_id)


register_service("start_black_market_auction", start_auction_event)


@scheduler.scheduled_job("interval", minutes=1, id="recover_black_market_auction")
async def recover_black_market_auction():
    """进程异常退出后恢复已持久化的拍卖。"""
    auction = bot_state.get("black_market_auction", {})
    if not auction.get("is_active"):
        return
    ends_at = float(auction.get("ends_at", 0))
    if not ends_at:
        # 旧活动记录没有可恢复的截止时间和托管数据。
        auction["is_active"] = False
        return
    if time.time() >= ends_at:
        await resolve_auction(int(auction["group_id"]))

# NoneBot 指令响应器

bid_matcher = on_command("出价", aliases={"竞拍"}, priority=4, block=True)
@bid_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    auction = bot_state.get("black_market_auction", {})
    if not auction.get("is_active") or auction.get("group_id") != event.group_id:
        return

    arg_text = args.extract_plain_text().strip()
    if not arg_text.isdigit():
        await matcher.finish("出价必须是数字喵！")
        return
        
    bid_amount = int(arg_text)
    user_id = str(event.user_id)
    user_name = event.sender.card or event.sender.nickname

# 区分是否为全场第一刀
    if auction["highest_bidder_id"] is None:
        # 首刀只需满足底价
        if bid_amount < auction["base_price"]:
            await matcher.finish(f"“穷鬼！底价可是 {auction['base_price']} ！”")
            return
    else:
        # 后续竞拍，必须满足最小加价
        MIN_INCREMENT = 50
        if bid_amount <= auction["highest_bid"]:
            await matcher.finish(f"“现在的最高价已经是 {auction['highest_bid']} 了！再加点！”")
            return
        if bid_amount < auction["highest_bid"] + MIN_INCREMENT:
            await matcher.finish(f"“加价太抠门啦！每次加价至少要多出 {MIN_INCREMENT} 小鱼干哦！”")
            return

    user_data = get_or_create_user(user_id)
    
    if user_data.get('fish_count', 0) < bid_amount:
        await matcher.finish(f"“装什么大款！你的口袋里只有 {user_data.get('fish_count', 0)} 条现金小鱼干！”")
        return

    auction["highest_bid"] = bid_amount
    auction["highest_bidder_id"] = user_id
    auction["highest_bidder_name"] = user_name

    await matcher.finish(f"🔨 「{user_name}」狠心甩出 {bid_amount} 小鱼干！\n年年大喊：“目前最高价 {bid_amount}！还有没有更高的？！”")

force_auction_matcher = on_command("强制开启拍卖", permission=SUPERUSER, priority=2, block=True)
@force_auction_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    await matcher.send("遵命主人！正在空投神秘集装箱...")
    await start_auction_event(event.group_id)

# 定时器：每天 10:00 到 23:00 期间，每小时进行一次低概率判定
# 14小时 * 7天 = 每周判定 98 次。每次 2.5% 概率，数学期望为每周触发 ~2.45 次。
@scheduler.scheduled_job("cron", hour="10-23", minute=0, id="random_black_market_auction")
async def scheduled_auction():
    # 2.5% 的极低概率触发
    if random.random() < 0.025 and GROUPS_FOR_BROADCAST:
        # 打破整点死板感
        # 判定成功后，不立即执行，而是随机潜伏 1 到 45 分钟
        delay_seconds = random.randint(60, 2700)
        print(f"[黑市拍卖] 星界旅商已锁定今天，将在 {delay_seconds // 60} 分钟后悄悄降临...")
        await asyncio.sleep(delay_seconds)
        
        # 潜伏结束后，再次检查当前是否已经有正在进行的拍卖（防止极小概率下的并发冲突）
        if bot_state.get("black_market_auction", {}).get("is_active"):
            return
            
        target_group = random.choice(GROUPS_FOR_BROADCAST)
        await start_auction_event(int(target_group))
