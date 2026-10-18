import random
import asyncio
import time
import datetime
from collections import Counter 

from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageEvent
from nonebot.permission import SUPERUSER

from common.data_manager import db, Query, User, get_all_interacted_users_in_group, get_all_users_data, get_user_by_id
from common.config import MASTER_ID, normalize_item_name

# ---
# 基石全服特殊资产/货币检索注册表 (Explicit Mapping)
# ---
# 独立保存在玩家字段中的特殊货币在此注册。
# 对账、市场总览和迁移共用此映射。
SPECIAL_ASSETS = {
    "小鱼干": lambda user_doc: (
        int(user_doc.get('fish_count', 0)) + 
        int(user_doc.get('bank_savings', {}).get('balance', 0)) + 
        int(user_doc.get('dimensional_safe', {}).get('balance', 0))
    ),
    "扭蛋碎片": lambda user_doc: int(user_doc.get('gacha_shards', 0)),
    "裂隙碎片": lambda user_doc: int(user_doc.get('rift_fragments', 0)),
    # 特殊货币与统计字段的对应关系。
    # "深渊残核": lambda user_doc: int(user_doc.get('abyss_cores', 0)),
}


# 指令：/市场观察 [物品名称]
market_matcher = on_command("市场观察", aliases={"物价"}, priority=5, block=True)

@market_matcher.handle()
async def _(matcher: Matcher, args: Message = CommandArg()):
    # 1. 第一步：先从命令参数里把玩家输入的内容提取出来
    raw_input = args.extract_plain_text().strip()

    # 2. 第二步：将提取出来的纯文本扔进净化器进行处理
    item_name_to_check = normalize_item_name(raw_input)

    # 3. 第三步：检查净化后是否为空
    if not item_name_to_check:
        await matcher.finish("你想观察哪个物品的市场行情呀？格式：/市场观察 [物品名称]")
        return

    item_stats_table = db.table('item_stats')
    Item = Query()
    stat = item_stats_table.get(Item.name == item_name_to_check)

    if not stat:
        # 尝试给输入套上书名号再去查一次
        book_name_to_check = f"《{item_name_to_check}》"
        stat = item_stats_table.get(Item.name == book_name_to_check)
        if stat:
            # 如果加上书名号找到了，就把当前要查询的物品名修正为带书名号的版本
            item_name_to_check = book_name_to_check

    if not stat:
        await matcher.finish(f"年年的小本本上还没有关于「{item_name_to_check}」的记录哦，也许是还没人获得过它？")
        return

    old_produced = stat.get('produced_count', 0)
    old_consumed = stat.get('consumed_count', 0)
    book_circulating = old_produced - old_consumed  # 账面理论流通量

    # 【对称对账平账数学模型】
    all_users = get_all_users_data()
    
    actual_circulating = 0
    is_special_currency = item_name_to_check in SPECIAL_ASSETS

    # 1. 自动根据是否为注册特殊货币，选择对账检索路径
    if is_special_currency:
        for user_doc in all_users:
            try:
                actual_circulating += SPECIAL_ASSETS[item_name_to_check](user_doc)
            except Exception as e:
                print(f"[数据对账|异常隔离] 用户 {user_doc.get('id')} 的特殊资产 {item_name_to_check} 字段解析出错: {e}")
    else:
        for user_doc in all_users:
            actual_circulating += user_doc.get('inventory', []).count(item_name_to_check)

    produced = old_produced
    consumed = old_consumed

    # 2. 对称平账逻辑，绝不产生负数，绝不起冲突
    if book_circulating != actual_circulating:
        diff = actual_circulating - book_circulating
        if diff > 0:
            # 实际在手上的比账面多：说明产出有未记账的，补全产出
            produced = old_produced + diff
            consumed = old_consumed
        else:
            # 实际在手上的比账面少：说明消耗有未记账的，补全消耗
            produced = old_produced
            consumed = old_consumed + abs(diff)

        # 原子化更新到统计数据库
        item_stats_table.update({
            'produced_count': produced,
            'consumed_count': consumed,
            'last_updated': time.time()
        }, Item.name == item_name_to_check)
        
        print(f"[市场自动平账] 【{item_name_to_check}】对账不平已自动校准 -> 产出:{old_produced}→{produced}, 消耗:{old_consumed}→{consumed}, 实际流通:{actual_circulating}")
        circulating = actual_circulating
    else:
        circulating = actual_circulating

    # 年年的市场分析报告（文案 100% 保留）
    report = f"📈 年年的市场分析报告 📉\n"
    report += "--------------------\n"
    report += f"商品名称：【{item_name_to_check}】\n\n"
    report += f"历史总产出量：{produced} 个\n"
    report += f"历史总消耗量：{consumed} 个\n"
    report += f"当前市场流通量：{circulating} 个\n"
    report += "--------------------\n"

    # ---
    # 年年市场观察
    # ---
    
    # 1. 核心分析
    analysis_core = ""
    if produced == 0:
        analysis_core = "这...这是什么东西？年年的小本本上竟然一片空白！难道是还未现世的传说物品...或是被世界遗忘的旧日支配者？！"
    elif circulating <= 0 and produced > 0:
        analysis_core = "哇！市场上的这个东西竟然被消耗光了，形成了“有价无市”的局面！看来它是个非常抢手的宝贝，一旦出现就会被大家抢购一空！"
    elif circulating <= 5 and produced > 10:
        analysis_core = "天哪，这个东西也太稀有了吧！绝对是奇货可居的典范，谁要是能在这个时候出手，一定能大赚一笔小鱼干！"
    elif circulating > 1000 and produced > 2000:
        analysis_core = "哇，这个东西好像满大街都是了，感觉不是很值钱了喵。它的价值可能需要一次“市场清洗”才能回归了。"
    else:
        analysis_core = "市场行情看起来很稳定，没什么特别的波动，是个成熟而坚挺的商品呢。"

    # 2. 供需洞察
    analysis_demand = ""
    if produced > 20:
        consumption_rate = consumed / produced
        if consumption_rate > 0.9:
            analysis_demand = "它的消耗速度几乎和产出速度持平，甚至更快！这是绝对的硬通货，是所有人都渴望得到的战略物资！"
        elif consumption_rate > 0.7:
            analysis_demand = "超过七成的东西都被用掉了，说明它有非常明确的用途，而且需求量很大。这是个非常健康的消耗品市场！"
        elif consumption_rate < 0.1 and circulating > 100:
            analysis_demand = "喵呜...大家好像都不怎么用这个东西，产出远大于消耗，它可能更多是作为收藏品，或者...大家还没发现它的真正用途？"
        elif consumption_rate < 0.3:
            analysis_demand = "它的消耗速度远远跟不上产出速度，市场上的存量正在快速增加，有通货膨胀的风险哦！要小心价格跳水！"
        else:
            analysis_demand = "产出和消耗维持在一个相对平衡的水平，供需关系良好，是市场的“压舱石”呢。"

    # 3. 潜力预测
    analysis_potential = ""
    if produced > 0 and produced <= 50 and circulating <= 10:
        analysis_potential = "这是一个新兴的稀有市场！它的未来充满了无限可能，既可能成为下一个传说，也可能因为后续产量的增加而迅速贬值。充满了投资的刺激感！"
    elif consumed == 0 and produced > 50:
        analysis_potential = "奇怪...它被生产出来不少，但却从来没有人消耗过。难道它是什么传说物品的合成材料，但对应的配方还没被发现？这潜力就像待爆发的火山！"
    elif circulating / (produced + 1) < 0.1 and produced > 500:
        analysis_potential = "大量的产出都被稳定地消耗掉了，这说明它背后有非常成熟的消耗途径。如果未来产出途径受到限制，它的价值可能会飞速提升！"
    else:
        analysis_potential = "它的市场潜力看起来比较稳定，短期内可能不会有剧烈的价格变动，适合稳健的投资者喵。"

    # 4. 年年的最终点评
    final_comment = ""
    if "呆毛" in item_name_to_check:
        final_comment = "哼哼，我的呆毛当然是无价之宝！市场数据什么的，根本无法衡量它的真正价值！它的价值，由本猫娘说了算！"
    elif "小鱼干" in item_name_to_check:
        final_comment = "小鱼干！小鱼干！小鱼干是世界上最棒的东西！它的价值就是幸福的价值！越多越好！"
    elif "梦境" in item_name_to_check or "记忆" in item_name_to_check or "眼泪" in item_name_to_check:
        final_comment = "看到这个...总感觉心里有点闷闷的。它的价值，或许不在于市场，而在于它承载的故事吧...对我来说，它很珍贵。"
    elif produced == 0:
        final_comment = "快去找到它！第一个发现它的人，一定会被载入史册的！年年我也想第一个摸到它！"
    elif circulating <= 1 and produced > 0:
        final_comment = "快！趁现在没人注意，赶紧去低价收购一个，然后高价卖给我...啊不，卖给别人！这可是千载难逢的好机会！"
    elif produced > 20 and consumed / produced > 0.8:
        final_comment = "这绝对是抢手货！如果你手里有，千万不要轻易卖掉，等一个最好的价格！相信年年的商业头脑！"
    elif circulating > 1000:
        final_comment = "如果你的仓库里还有这个，年年建议你还是趁早清仓吧，不然就要砸在手里，变成一堆占位置的垃圾了喵！"
    else:
        final_comment = "嗯...总的来说，是个很普通的市场呢，年年我的分析雷达都没有哔哔作响。"

    # 组合并发送最终报告
    report += f"📊 核心分析：{analysis_core}\n\n"
    if analysis_demand:
        report += f"📈 供需洞察：{analysis_demand}\n\n"
    if analysis_potential:
        report += f"🚀 潜力预测：{analysis_potential}\n\n"
    report += "--------------------\n"
    report += f"💬 年年点评：“{final_comment}”"

    await matcher.finish(report)


# ---
# 【真正有效】历史数据迁移与平账指令 (仅供Master使用)
# ---
migrate_stats_matcher = on_command("迁移历史数据", aliases={"修复市场统计"}, permission=SUPERUSER, priority=2, block=True)

@migrate_stats_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    if str(event.user_id) != MASTER_ID:
        await matcher.finish("喵？这个指令好像只有我的主人才能用哦！")
        return

    await matcher.send("🔄 正在进行全服数据修正与平账审计... 请稍候喵~")

    from common.config import GROUPS_FOR_BROADCAST
    from common.data_manager import get_all_interacted_users_in_group

    item_stats_table = db.table('item_stats')
    Item = Query()
    
    # 第一步：利用注册表盘点全服真实流通资产
    total_circulating_counts = {}
    
    # 获取所有活跃群组并合并用户集合
    all_active_user_ids = set()
    for group_id in GROUPS_FOR_BROADCAST:
        all_active_user_ids.update(get_all_interacted_users_in_group(str(group_id)))
    
    if not all_active_user_ids:
        await matcher.finish("没有找到任何活跃用户数据喵~")
        return

    # 初始化注册表中的特殊资产计数器
    for asset_name in SPECIAL_ASSETS:
        total_circulating_counts[asset_name] = 0

    for user_id in all_active_user_ids:
        user_data = get_user_by_id(str(user_id))
        if not user_data:
            continue
        
        # 1. 统计注册的特殊资产（自动处理小鱼干的所有存储路径、扭蛋碎片、裂隙碎片等）
        for asset_name, getter_fn in SPECIAL_ASSETS.items():
            try:
                total_circulating_counts[asset_name] += getter_fn(user_data)
            except Exception as e:
                print(f"[迁移审计|警告] 用户 {user_id} 的特殊资产 {asset_name} 解析失败: {e}")
        
        # 2. 统计常规背包里的道具
        inventory = user_data.get('inventory', [])
        for item in inventory:
            if item:
                # 过滤掉已经用专门字段独立存储的特殊货币，防止幽灵数据二次重复统计
                if item in SPECIAL_ASSETS:
                    continue
                total_circulating_counts[item] = total_circulating_counts.get(item, 0) + 1

    # 第二步：利用对称数学模型修正所有 item_stats 记录
    all_stats = item_stats_table.all()
    fixed_count = 0
    
    for stat in all_stats:
        item_name = stat.get('name')
        if not item_name:
            continue
        
        old_produced = stat.get('produced_count', 0)
        old_consumed = stat.get('consumed_count', 0)
        book_circulating = old_produced - old_consumed
        actual_circulating = total_circulating_counts.get(item_name, 0)
        
        # 精准对账，补漏不造假
        if book_circulating != actual_circulating:
            diff = actual_circulating - book_circulating
            if diff > 0:
                new_produced = old_produced + diff
                new_consumed = old_consumed
            else:
                new_produced = old_produced
                new_consumed = old_consumed + abs(diff)
            
            item_stats_table.update({
                'produced_count': new_produced,
                'consumed_count': new_consumed,
                'last_updated': time.time()
            }, Item.name == item_name)
            
            fixed_count += 1
            print(f"[迁移修复|对账平账] 【{item_name}】账面流通 {book_circulating} -> 实际流通 {actual_circulating}. 已自动校准 产出:{old_produced}→{new_produced}, 消耗:{old_consumed}→{new_consumed}")
    
    # 为有流通量但没有流水记录的物品建档
    for item_name, circulating in total_circulating_counts.items():
        stat = item_stats_table.get(Item.name == item_name)
        if not stat and circulating > 0:
            item_stats_table.insert({
                'name': item_name,
                'produced_count': circulating,
                'consumed_count': 0,
                'last_updated': time.time()
            })
            fixed_count += 1
            print(f"[迁移修复|新物注册] 发现全新流通物品【{item_name}】，已成功建档 -> 产出 {circulating}")

    report = (
        f"✅ 全服数据修正与平账审计完成！\n"
        f"--------------------\n"
        f"共处理 {len(all_stats)} 个历史物品记录。\n"
        f"全自动修正/补全了 {fixed_count} 个不平账的市场数据。\n"
        f"现在所有物品的 产出 - 消耗 = 实际流通 数学公式已绝对成立！\n"
        f"--------------------\n"
        f"💡 建议：重新执行 `/市场观察 小鱼干` 验证数据。"
    )
    await matcher.finish(report)


# ---
# 手动干预市场数据 (仅供Master使用)
# ---
modify_market_matcher = on_command("修改市场", aliases={"干预市场", "调整物价"}, permission=SUPERUSER, priority=2, block=True)

@modify_market_matcher.handle()
async def _(event: MessageEvent, matcher: Matcher, args: Message = CommandArg()):
    # 1. 权限检查
    if str(event.user_id) != MASTER_ID:
        await matcher.finish("喵？这个指令是主人专用的，用来维护世界平衡的！你不能用哦！")
        return

    # 2. 解析参数
    arg_text = args.extract_plain_text().strip()
    parts = arg_text.split()

    if len(parts) < 3:
        await matcher.finish(
            "指令格式不正确哦，主人！\n"
            "正确用法：/修改市场 [物品名称] [产出/消耗] [+/-数值]\n"
            "例如：/修改市场 小鱼干 产出 +10000\n"
            "或者：/修改市场 破靴子 消耗 -50"
        )
        return

    # 3. 提取参数
    try:
        # 支持带空格的物品名称
        item_name = " ".join(parts[:-2])
        action = parts[-2]
        value_str = parts[-1]
        
        if action not in ["产出", "消耗"]:
            raise ValueError("操作类型必须是 '产出' 或 '消耗'")

        if value_str.startswith('+'):
            value = int(value_str[1:])
        elif value_str.startswith('-'):
            value = -int(value_str[1:])
        else:
            value = int(value_str)
            
    except (ValueError, IndexError):
        await matcher.finish(
            "指令格式解析失败！请检查参数是否正确，主人。\n"
            "正确用法：/修改市场 [物品名称] [产出/消耗] [+/-数值]\n"
            "例如：/修改市场 小鱼干 产出 +10000"
        )
        return

    # 4. 操作数据库
    item_stats_table = db.table('item_stats')
    Item = Query()
    stat = item_stats_table.get(Item.name == item_name)

    if not stat:
        stat = {'name': item_name, 'produced_count': 0, 'consumed_count': 0}

    old_produced = stat.get('produced_count', 0)
    old_consumed = stat.get('consumed_count', 0)
    
    new_produced = old_produced
    new_consumed = old_consumed

    # 计算新值，并确保结果不会小于0
    if action == "产出":
        new_produced = max(0, old_produced + value)
    elif action == "消耗":
        new_consumed = max(0, old_consumed + value)

    # 准备写入数据库
    update_payload = {
        'name': item_name,
        'produced_count': new_produced,
        'consumed_count': new_consumed,
        'last_updated': time.time()
    }
    item_stats_table.upsert(update_payload, Item.name == item_name)

    # 5. 生成并发送详细的报告
    report = (
        f"遵命，我的主人！年年已对市场数据进行了干预。\n"
        f"--------------------\n"
        f"操作对象：【{item_name}】\n"
        f"操作类型：{action}\n"
        f"调整数值：{value:+}\n" 
        f"--------------------\n"
        f"📊 数据变更详情：\n"
        f"历史总产出: {old_produced} → {new_produced}\n"
        f"历史总消耗: {old_consumed} → {new_consumed}\n"
        f"市场流通量: {(old_produced - old_consumed)} → {(new_produced - new_consumed)}\n"
        f"--------------------\n"
        f"本次操作已成功记录！\n"
        f"💡 提示：/市场观察 指令在查询时会自动平账，请确保玩家的实际资产也同步进行增减调整。"
    )

    await matcher.finish(report)


# ---
# 重置全服市场统计
# ---
reset_market_matcher = on_command("重置市场数据", aliases={"清空市场"}, permission=SUPERUSER, priority=1, block=True)

@reset_market_matcher.handle()
async def _(event: MessageEvent, matcher: Matcher):
    if str(event.user_id) != MASTER_ID:
        await matcher.finish("喵？这个指令是年年和主人用来重启宇宙经济的！你不能用哦！")
        return

    try:
        db.drop_table('item_stats')
        success_message = (
            "✅ 操作成功！\n"
            "遵命，主人。市场统计数据已重置。"
        )
        await matcher.finish(success_message)
    except Exception as e:
        error_message = f"❌ 操作失败！\n在重置市场数据时发生未知错误：{e}"
        await matcher.finish(error_message)


# ---
# 大盘分析与经济总览
# ---
overview_matcher = on_command("大盘分析", aliases={"经济总览", "全群数据", "宏观市场"}, priority=5, block=True)

@overview_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    group_id = str(event.group_id)
    
    active_user_ids = get_all_interacted_users_in_group(group_id)
    
    if not active_user_ids:
        await matcher.finish("呜...本群好像还没有两脚兽开始赚小鱼干呢，大家都在偷懒喵？快去打工钓鱼啦！")
        return

    # 基础延迟，模拟年年找账本的动作
    base_delay = random.uniform(1.2, 2.0)
    packaging_delay = len(active_user_ids) * random.uniform(0.1, 0.2)
    total_delay = base_delay + packaging_delay
    
    await matcher.send(f"“要查这么多人的账本，还要生成全息投影报告...给本猫娘一点时间啦！”\n（年年正在后台疯狂调取数据...）")
    print(f"[大盘分析] 模拟延迟: {total_delay:.2f}s (基础: {base_delay:.2f}s, 计算: {packaging_delay:.2f}s)")
    await asyncio.sleep(total_delay)

    # 数据初始化
    total_pocket_fish = 0
    total_bank_fish = 0
    total_safe_fish = 0  # 统计次元保险箱中的小鱼干。
    active_player_count = len(active_user_ids)
    
    total_fishing = 0
    total_gacha = 0
    total_trash_cleaned = 0
    total_robberies = 0
    
    realtime_item_counter = Counter()
    
    # 搜集本群活跃玩家数据
    for uid in active_user_ids:
        user_doc = get_user_by_id(uid)
        if user_doc:
            total_pocket_fish += user_doc.get('fish_count', 0)
            total_bank_fish += user_doc.get('bank_savings', {}).get('balance', 0)
            total_safe_fish += user_doc.get('dimensional_safe', {}).get('balance', 0)
            
            total_fishing += user_doc.get('total_fishing_count', 0)
            total_gacha += user_doc.get('total_gacha_pulls', 0)
            total_trash_cleaned += user_doc.get('trash_cleaned_count', 0)
            total_robberies += user_doc.get('rob_success_count', 0)
            
            inv = user_doc.get('inventory', [])
            # 动态排除注册表内所有的特殊货币，只留下纯背包道具进行排行榜计算
            filtered_inv = [item for item in inv if item and item not in SPECIAL_ASSETS]
            realtime_item_counter.update(filtered_inv)
            
    # 全盘总小鱼干合并（包含：口袋 + 银行 + 保险箱）
    total_circulating_fish = total_pocket_fish + total_bank_fish + total_safe_fish
    top_stored_items = realtime_item_counter.most_common(10)

    # 搜集全服市场流水
    item_stats_table = db.table('item_stats')
    all_items = item_stats_table.all()
    # 过滤出非特殊货币的纯物资列表
    valid_items = [
        item for item in all_items 
        if item.get('name') and item.get('name') not in SPECIAL_ASSETS
    ]
    top_produced = sorted(valid_items, key=lambda x: x.get('produced_count', 0), reverse=True)[:5]
    top_consumed = sorted(valid_items, key=lambda x: x.get('consumed_count', 0), reverse=True)[:5]

    # ---
    # 构建合并转发节点
    # ---
    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年行长",
                "uin": bot.self_id,
                "content": content,
            },
        }

    forward_nodes = []

    intro_text = (
        "咳咳！既然你们这么好奇，本行长就勉为其难地给你们拉取一份《本群大盘观测报告》吧！\n"
        "（年年不知道从哪里掏出一副金丝眼镜戴上，小爪子在全息投影的键盘上飞快地敲击着...）\n"
        "仔细看好了，这可是本群绝密的内部数据！"
    )
    forward_nodes.append(create_node(intro_text))

    economy_text = (
        f"📊【第一章：财富大底盘】📊\n"
        f"看看你们这些两脚兽一共攒了多少家底...\n\n"
        f"👥 活跃打工仔：{active_player_count} 只\n"
        f"💰 市场总资产：{total_circulating_fish:,} 条小鱼干\n"
        f"   ├ 流通在外的零钱：{total_pocket_fish:,} 条\n"
        f"   ├ 乖乖存在年年银行：{total_bank_fish:,} 条\n"
        f"   └ 锁在次元保险箱里：{total_safe_fish:,} 条\n\n"
    )
    if (total_bank_fish + total_safe_fish) > total_pocket_fish:
        economy_text += "“哼哼，看来大部分钱都乖乖存在本猫娘的银行和保险箱里了，大家很有理财意识嘛！本行长非常满意！”"
    else:
        economy_text += "“喵哇！你们居然把这么多钱放在口袋里不存银行！是要在打工路上被别的猫抢走吗？！快存进年年银行！”"
    forward_nodes.append(create_node(economy_text))

    behavior_text = (
        f"🛠️【第二章：肝帝风云录】🛠️\n"
        f"这可是你们辛苦打工（和不务正业）的证明！虽然你们很笨，但还算勤快喵~\n\n"
        f"🎣 累计甩出鱼竿：{total_fishing:,} 次\n"
        f"🎰 累计拉动扭蛋机：{total_gacha:,} 次\n"
        f"♻️ 累计清理水域垃圾：{total_trash_cleaned:,} 个 (全群环保卫士们辛苦啦！)\n"
        f"🥷 成功夜袭金库：{total_robberies:,} 次 (年年：喂！这可不是什么好事情啊喵！)\n"
    )
    forward_nodes.append(create_node(behavior_text))

    items_text = (
        f"💎【第三章：本群实时宝物持有榜 Top 10】💎\n"
        f"（看看你们现在口袋里都揣着什么好东西）\n\n"
    )
    if top_stored_items:
        for i, (item_name, count) in enumerate(top_stored_items, 1):
            items_text += f"{i}. 【{item_name}】 - 现存 {count:,} 个\n"
    else:
        items_text += "大家的背包空空如也，连个值钱的宝贝都没有喵...\n"
    forward_nodes.append(create_node(items_text))

    market_text = f"🔥【第四章：市场流水排行榜】🔥\n（近期整个市场的物资流动情况）\n\n"
    market_text += "📦 产出最多的物资 Top 5：\n"
    if top_produced:
        for i, item in enumerate(top_produced, 1):
            market_text += f" {i}. 【{item['name']}】 - {item.get('produced_count', 0):,} 个\n"
    else:
        market_text += " 暂无记录\n"
        
    market_text += "\n🔥 消耗最快的物资 Top 5：\n"
    if top_consumed:
        for i, item in enumerate(top_consumed, 1):
            market_text += f" {i}. 【{item['name']}】 - {item.get('consumed_count', 0):,} 个\n"
    else:
        market_text += " 暂无记录\n"
    forward_nodes.append(create_node(market_text))

    outro_text = (
        "看完啦！报告合上！\n"
        "不管数据怎么样，只要多给年年买小鱼干，多摸摸年年的头，年年就会一直保佑你们出金的！\n"
        "去吧去吧，继续给本猫娘打工去吧！略略略~"
    )
    forward_nodes.append(create_node(outro_text))

    try:
        await bot.send_group_forward_msg(group_id=int(group_id), messages=forward_nodes)
    except Exception as e:
        print(f"[大盘分析] 发送合并转发消息失败: {e}")
        fallback_msg = "呜哇...年年想把报告打包发给你们，但是被神秘的风控力量拦截了！主人快看看后台日志！"
        await matcher.finish(fallback_msg)