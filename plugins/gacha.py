import random
import datetime
import time 
from nonebot.params import ArgPlainText
from nonebot import on_command
from collections import Counter
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment
from nonebot.params import CommandArg, Message
from common.data_manager import get_or_create_user, db, User
from plugins.achievements import grant_achievement
from common.config import bot_state, adjust_niannian_vault
from .gardening import NEW_GACHA_ITEM
from common.sqlite_documents import Query
from common.data_manager import db, User, get_or_create_user, log_item_stats, produce_item, consume_item, update_user_assets_hybrid, get_all_users_data, get_user_by_id, get_group_blessing_effect, commit_gacha_operation, set_gacha_target, exchange_gacha_shards


async def _handle_miracle_core_acquisition(bot: Bot, new_owner_id: str, group_id: int) -> str:
    """
    通知奇迹的核心的旧持有者，并返回新获得者的事件说明。
    私聊失败时尝试在群内通知；核心转换由扭蛋事务完成。
    :param bot: Bot实例，用于发送通知。
    :param new_owner_id: 新获得者的ID。
    :param group_id: 触发事件的群号，用于后备通知。
    :return: 一段用于告知新获得者的特殊事件文本。
    """
    all_users = get_all_users_data()
    current_owner_id = None
    current_owner_data = None

    # 1. 扫描全服，寻找当前的核心持有者
    for user_doc in all_users:
        if user_doc['id'] == new_owner_id:
            continue
        if "奇迹的核心" in user_doc.get('inventory', []):
            current_owner_id = user_doc['id']
            current_owner_data = user_doc
            break

    # 2. 如果找到了旧的持有者，则进行核心转换
    if current_owner_id and current_owner_data:
        print(f"[奇迹的核心] 检测到唯一性冲突！当前持有者: {current_owner_id}, 新持有者: {new_owner_id}")
        
        try:
            print(f"[奇迹的核心] 旧核心将在本次扭蛋事务提交时转换为“废弃的核心”。")

            # 3. 尝试私聊通知旧持有者
            notification_msg = (
                "（你感觉口袋里有什么东西变得冰冷...）\n\n"
                "你背包里的【奇迹的核心】突然失去了光芒，变成了一枚【废弃的核心】！\n"
                "似乎...在这个世界的某个角落，一位新的天选之子已经诞生，继承了这份奇迹。\n"
                "你与扭蛋机的特殊共鸣消失了，但这份独一无二的回忆，将永远留存。"
            )
            try:
                await bot.send_private_msg(user_id=int(current_owner_id), message=notification_msg)
                print(f"[奇迹的核心] 已成功向旧持有者 {current_owner_id} 发送私聊通知。")
            except Exception as e:
                print(f"[奇迹的核心] 私聊通知失败: {e}。将尝试在群内 @ 用户进行后备通知。")
                try:
                    # 检查前持有者是否在当前群
                    await bot.get_group_member_info(group_id=group_id, user_id=int(current_owner_id))
                    
                    # 如果上面的检查没报错，说明人在群里，可以@
                    fallback_msg = (
                        f"{MessageSegment.at(current_owner_id)}\n"
                        "（年年本来想悄悄告诉你一件事，但你好像不让陌生的猫娘给你发消息...）\n\n"
                        "你背包里的【奇迹的核心】好像失去了光芒...似乎，新的奇迹继承者已经诞生了。\n"
                        "不过别担心！这份独一无二的回忆会变成【废弃的核心】永远陪伴着你！"
                    )
                    await bot.send_group_msg(group_id=group_id, message=fallback_msg)
                    print(f"[奇迹的核心] 后备方案成功：已在群 {group_id} @ 用户 {current_owner_id}。")
                except Exception as e2:
                    print(f"[奇迹的核心] 后备方案失败！无法在群 {group_id} 中找到或通知用户 {current_owner_id}。错误: {e2}")

        except ValueError:
            print(f"[奇迹的核心] 错误：尝试从玩家 {current_owner_id} 的背包移除核心时失败。")
            pass

        return "\n\n（宇宙的法则发生了扭曲...你感觉自己成为了某个独一无二的存在。旧的奇迹已然落幕，而你，是新的开始。）"
    return ""


# 扭蛋机升级所需能量
GACHA_UPGRADE_ENERGY_TARGET = 100 
# 升级持续时间（小时）
GACHA_UPGRADE_DURATION_HOURS = 24 
# “玄学咒语”
METAPHYSICS_CHANT = "年年最可爱了，给我出货！"

# 扭蛋机状态持久化读写函数
def get_gacha_state():
    """从数据库获取或创建扭蛋机状态"""
    GachaState = Query()
    gacha_state_doc = db.table('bot_state').get(GachaState.name == 'gacha')
    if not gacha_state_doc:
        # 如果不存在，则创建默认状态并返回
        default_state = {
            'name': 'gacha',
            'energy': 0,
            'upgrade_info': {"active": False, "end_time": None}
        }
        db.table('bot_state').insert(default_state)
        return default_state
    
    # 处理 end_time 的反序列化
    if gacha_state_doc['upgrade_info'] and gacha_state_doc['upgrade_info']['end_time']:
         if isinstance(gacha_state_doc['upgrade_info']['end_time'], str):
            gacha_state_doc['upgrade_info']['end_time'] = datetime.datetime.fromisoformat(gacha_state_doc['upgrade_info']['end_time'])
            
    return gacha_state_doc

def update_gacha_state(new_state_data):
    """更新扭蛋机状态到数据库"""
    GachaState = Query()
    
    if new_state_data.get('upgrade_info') and new_state_data['upgrade_info'].get('end_time'):
        if isinstance(new_state_data['upgrade_info']['end_time'], datetime.datetime):
            new_state_data['upgrade_info']['end_time'] = new_state_data['upgrade_info']['end_time'].isoformat()
            
    db.table('bot_state').upsert({'name': 'gacha', **new_state_data}, GachaState.name == 'gacha')


# 惩罚触发时的对话
gacha_punishment_lines = [
    "喂！你怎么又来扭了！我的存货都要被你掏空了！不行，必须罚你一点小鱼干来弥补我的损失！",
    "（年年气鼓鼓地叉着腰，挡在扭蛋机前）你这家伙，是把这里当自助提款机了吗！我、我要没收你的一些小鱼干作为惩罚！",
    "扭蛋机发出了不堪重负的呻吟...你过于频繁的动作让年年感到很心疼！她决定从你身上拿走一些小鱼干来维护机器！",
    "“住手！你这个强盗！” 年年从扭蛋机后面跳了出来，张开双臂护住它。“你抽走的每一个奖品都是我辛辛苦苦攒下来的！赔钱！”",
    "（你看到年年的眼睛里闪着危险的红光，她幽幽地说：）“你...真的很喜欢这些闪闪发光的小东西呢，那么，用你的小鱼干来交换更多‘惊喜’，如何？”"
]


# 年年的情绪三段式反应常量
PUNISHMENT_WINDOW = 300             # 判定周期：300秒（5分钟）
PUNISHMENT_TIER_1_TRIGGER = 8       # 阶段1 (警告) 触发次数
PUNISHMENT_TIER_2_TRIGGER = 10       # 阶段2 (恶作剧) 触发次数
GACHA_BAN_DURATION = 7200             # 阶段3 (冷静期) 持续时间：7200秒（2小时）

# 每日扭蛋限制与成本递增
GACHA_COST = 100                    # 基础成本
DAILY_GACHA_LIMIT = 100             # 每日扭蛋上限
MAX_GACHA_COST = 300                # 最高成本
# 成本增长公式: 基础成本 + (已抽次数 * 2)，但不会超过最高成本

def _calculate_gacha_cost(pull_count: int) -> int:
    """根据当天已抽次数计算单次扭蛋的动态成本"""
    cost = GACHA_COST + (pull_count * 2)
    return min(cost, MAX_GACHA_COST)


# 【十连抽逻辑】
import asyncio # 确保文件顶部导入了 asyncio

async def perform_single_gacha_pull(bot: Bot, event: GroupMessageEvent, user_id: str, user_data: dict, is_guaranteed_sr: bool = False, is_guaranteed_ssr: bool = False) -> dict:
    """
    执行单次扭蛋的核心逻辑，并返回结果。
    :param bot: Bot 实例
    :param event: GroupMessageEvent 实例
    :param user_id: 用户ID
    :param user_data: 用户的完整数据字典
    :param is_guaranteed_sr: 是否触发保底
    :return: 一个包含扭蛋结果的字典
    """

    
    # 1. 计算动态权重
    # 十连抽不使用单次扭蛋的咒语加成。
    current_weights = calculate_gacha_weights(user_data, bot_state, "", str(event.group_id))

    # 2. Buff消耗与成就检查的预处理
    active_buffs = user_data.get('active_buffs', [])
    inventory = user_data.get('inventory', [])
    update_payload = {'active_buffs': active_buffs, 'inventory': inventory} # 预创建更新载荷

    
    # 3. 抽奖过程 (加入保底判断)
    chosen_index = -1
    if is_guaranteed_ssr:
        ssr_plus_indices = [i for i, r in enumerate(prize_rarity) if r in ["SSR", "UR"]]
        if ssr_plus_indices:
            ssr_plus_weights = [current_weights[i] for i in ssr_plus_indices]
            chosen_index = random.choices(ssr_plus_indices, weights=ssr_plus_weights, k=1)[0]
    elif is_guaranteed_sr: # 优先触发 SSR 保底
        sr_plus_indices = [i for i, r in enumerate(prize_rarity) if r in ["SR", "SSR", "UR"]]
        if sr_plus_indices:
            sr_plus_weights = [current_weights[i] for i in sr_plus_indices]
            chosen_index = random.choices(sr_plus_indices, weights=sr_plus_weights, k=1)[0]
    
    if chosen_index == -1:
        chosen_index = random.choices(range(len(prizes)), weights=current_weights, k=1)[0]


    prize_name = prizes[chosen_index]
    prize_type = prize_types[chosen_index]
    prize_value = prize_values[chosen_index]
    rarity = prize_rarity[chosen_index]
    
    # 4. 成就逻辑判断
    if rarity in ["SR", "SSR", "UR"]:
        update_payload['gacha_miss_streak'] = 0
    else:
        new_miss_streak = user_data.get('gacha_miss_streak', 0) + 1
        update_payload['gacha_miss_streak'] = new_miss_streak
        if new_miss_streak == 30 and await grant_achievement(bot, event, user_id, "非酋之王"):
            inventory.append("转运符")
            update_payload['gacha_miss_streak'] = 0

    # 5. 结果处理
    fish_gain = 0
    item_gain = None
    extra_response_text = ""

    if prize_name == "年年的金色呆毛":
        if prize_value not in inventory: 
            item_gain = prize_value       
            inventory.append(prize_value) 
            produce_item(prize_value, 1)  
        else:
            fish_gain = 5000
            if "奇迹的核心" in inventory:
                fish_gain *= 2
                if extra_response_text:
                    extra_response_text += "\n（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
                else:
                    extra_response_text = "（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
            produce_item("小鱼干", fish_gain) 
    elif prize_type == "special_item":
        if prize_value not in inventory: 
            item_gain = prize_value      
            inventory.append(prize_value) 
            produce_item(prize_value, 1)  
        else:
            #  仅针对遗漏的 UR 道具进行高额补偿，SSR及以下依然保持原状 (200鱼干)，死守经济线！
            extra_response_text = ""
            if rarity == "UR":
                fish_gain = 5000
                extra_response_text = f"（年年心疼地捂住小钱包：“你这家伙是什么运气！又抽到了【{prize_name}】？哼，既然你有了，那我就用 {fish_gain} 条小鱼干跟你换掉好了！”）"
            else:
                fish_gain = 200
            if "奇迹的核心" in inventory:
                fish_gain *= 2
                if extra_response_text:
                    extra_response_text += "\n（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
                else:
                    extra_response_text = "（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
            produce_item("小鱼干", fish_gain) 
    elif prize_type == "wish_list":
        fish_gain = 1
        extra_response_text = "（一张年年的神秘愿望清单！）"
    elif prize_type == "buff_item":
        item_gain = prize_value
        inventory.append(prize_value)
    elif prize_type == "currency":
        fish_gain = prize_value

        if "丰饶之角的回响" in inventory:
            bonus = int(fish_gain * 0.15)
            fish_gain += bonus
            if extra_response_text: # 如果已有额外文本，就换行追加
                 extra_response_text += f"\n（【丰饶之角的回响】使你的小鱼干额外增加了 {bonus} 条！）"
            else:
                 extra_response_text = f"（【丰饶之角的回响】使你的小鱼干额外增加了 {bonus} 条！）"

        if "奇迹的核心" in inventory:
            fish_gain *= 2
            if extra_response_text:
                extra_response_text += "\n（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
            else:
                extra_response_text = "（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"

        produce_item("小鱼干", fish_gain) 
    elif prize_type == "item":
        if prize_value in ["专业钓鱼竿", "寻宝鱼线"] and prize_value in inventory:
            fish_gain = 250
            if "丰饶之角的回响" in inventory:
                bonus = int(fish_gain * 0.15)
                fish_gain += bonus
                if extra_response_text:
                     extra_response_text += f"\n（【丰饶之角的回响】使你的小鱼干额外增加了 {bonus} 条！）"
                else:
                     extra_response_text = f"（【丰饶之角的回响】使你的小鱼干额外增加了 {bonus} 条！）"

            if "奇迹的核心" in inventory:
                fish_gain *= 2
                if extra_response_text:
                    extra_response_text += "\n（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
                else:
                    extra_response_text = "（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"

            produce_item("小鱼干", fish_gain) 
        else:
            item_gain = prize_value
            inventory.append(prize_value) 
            produce_item(prize_value, 1) 
    else: # 其他奖品
        item_gain = prize_value
        inventory.append(prize_value)
        produce_item(prize_value, 1) 
        fish_gain = 1
        produce_item("小鱼干", fish_gain) 

    update_payload['inventory'] = inventory

    return {
        "prize_name": prize_name,
        "rarity": rarity,
        "fish_gain": fish_gain,
        "item_gain": item_gain,
        "extra_text": extra_response_text,
        "update_payload": update_payload 
    }

# 唯一性道具ID列表（玩家背包中只能存在一个）
UNIQUE_ITEMS = [
    "专业钓鱼竿", "寻宝鱼线", "神秘海螺", "年年的金色呆毛", 
    "悠闲午后吊床", "老式相机", "年年的秘密日记本钥匙", "破碎的梦境棱镜",
    "古旧的星盘", "丰饶之角的回响", "奇迹的核心", "万象透镜",
    "战术分析仪", "工匠之识", "梦境温室的钥匙"
]

# 奖池定义：(名称, 类型, 价值/ID, 权重, 稀有度描述)
GACHA_POOL = [
    # R 级 (可爱又常见的捣乱)
    ("年年私藏的鱼干", "currency", 50, "一条看起来普普通通的小鱼干，但被年年精心藏在了扭蛋里。上面仿佛还能看到她做贼心虚时留下的爪印。", 25, "R"),
    ("年年“赏赐”的鱼干", "currency", 150, "“哼，看你这几天表现还算过得去，这个赏你了！”年年把一小袋鱼干丢到你怀里，然后迅速扭过头去，耳朵尖却有点红。", 10, "R"),
    ("一撮被揉秃的猫毛", "junk", "一撮被揉秃的猫毛", "一小撮纠缠在一起的金色猫毛，似乎是从某个毛绒玩具上被暴力揉搓下来的。作案者大概就是年年自己吧...", 15, "JUNK"),
    ("用过的逗猫棒替换头", "junk", "用过的逗猫棒替换头", "只剩下几根残存羽毛的替换头，似乎经历了一场大战。上面仿佛还能感受到年年玩耍时的快乐气息。", 15, "JUNK"),
    ("年久失修的零件堆", "currency", 100, "你晃了晃扭蛋机，掉出来一些生锈的零件和一枚混在其中的硬币，叮当作响。它们似乎自动被兑换成了小鱼干。", 10, "R"),
    ("一个失落的扭蛋", "currency", 200, "这个扭蛋看起来比其他的更旧一些，打开后发现前一个主人忘记取走里面的小鱼干了。真是幸运！", 10, "R"),
    ("一张画着小鱼干的废纸", "junk", "一张画着小鱼干的废纸", "年年练习画画的产物，与其说是小鱼干，不如说是一条扭曲的虫子。她却坚持说这是‘精神食粮’，并把它塞进了扭蛋机。", 12, "JUNK"),
    ("被年年祝福过的鱼饵", "item", "普通鱼饵", "年年打着哈欠，用爪子懒洋洋地在这包鱼饵上拍了一下。‘好啦，本小姐亲自开过光了，能不能钓到大鱼就看你的本事了，可别浪费了本小姐的祝福！", 30, "R"),
    ("年年的购物清单", "wish_list", "年年的购物清单", "", 15, "R"),
    ("意外收获", "item", "机械齿轮", "你听到扭蛋机内部传来‘咔哒’一声，一个闪着金属光泽的齿轮掉了出来，上面好像还刻着一些看不懂的符号。", 22, "R"),
    ("决斗幸运符", "item", "决斗幸运符", "用红色丝线系着的一小块木牌，正面画着一只正在炸毛、气势汹汹的简笔画小猫。据说这是年年为了在和其他猫咪抢夺地盘的‘决斗’中获胜而亲手制作的护身符。", 10, "R"),
    ("破损的零件", "junk", "破损的零件", "一个不知从什么机器上掉下来的零件，也许可以卖给收破烂的？年年说这是她拆解某个‘愚蠢的自动喂食器’时剩下的战利品。", 35, "R"),
    ("褪色的藏宝图", "junk", "褪色的藏宝图", "一张羊皮纸，上面的墨迹已经模糊不清，画着一些奇怪的符号和猫爪印记。", 12, "R"),
    ("一小撮奇怪的沙子", "junk", "一小撮奇怪的沙子", "摸起来很光滑，但好像没什么用。年年说这是她从某个沙盒里带回来的纪念品。你怀疑这其实只是她不小心带出猫砂盆的猫砂，但你不敢说。", 20, "JUNK"),
    ("年年的“杰作”", "junk", "年年的“杰作”", "一团被玩得乱七八糟的毛线球，上面还沾着一根金色猫毛。年年跳出来说：‘这可是我花了三秒钟才完成的艺术品，便宜你了！’", 15, "R"),
    ("年年的“安慰奖”", "junk", "年年的“安慰奖”", "一张小纸条，上面用歪歪扭扭的字写着：‘哼，看你可怜，这个就当是本小姐给你的安慰奖啦！不...不许哭哦！’", 10, "R"),
    ("一个空的猫粮袋", "junk", "一个空的猫粮袋", "一个被舔得干干净净的猫粮袋。年年坚持说这里面还有‘灵魂的香气’，并把它塞进了扭蛋机。", 15, "JUNK"),
    ("被咬过的充电线", "junk", "被咬过的充电线", "一根数据线上布满了细小的牙印，作案者似乎对这种有弹性的东西情有独钟。年年心虚地把头扭到了一边。", 15, "JUNK"),
    ("一张写着“笨蛋”的便利贴", "junk", "一张写着“笨蛋”的便利贴", "一张贴在你脑门上的便利贴，上面的字迹幼稚又嚣张。当你发现时，年年早已躲在沙发后面偷笑了。", 15, "JUNK"),
    ("一小撮猫薄荷碎末", "junk", "一小撮猫薄荷碎末", "年年玩耍猫薄荷玩具后，从爪子缝里掉下来的一些碎末，混杂着灰尘，好像已经没什么用了。", 18, "R"),
    ("冰凉的鹅卵石", "junk", "冰凉的鹅卵石", "年年从鱼缸里叼出来的一块普通石头，她觉得这东西亮晶晶的很好看，就把它塞进了扭蛋机。除了有点滑，好像没什么特别的。", 20, "R"),
    ("一缕普通的红色毛线", "junk", "一缕普通的红色毛线", "一小段红色的毛线，似乎是制作某个东西剩下的。年年说，红色的线，象征着‘命运’哦！", 18, "R"),
    ("年年打瞌睡时流的口水", "junk", "年年打瞌睡时流的口水", "（一张被浸湿的纸巾）年年趴在桌子上睡觉时留下的‘证据’，她似乎在打扫时，迷迷糊糊地把这个也当成‘惊喜’一起塞进了扭蛋机。", 8, "JUNK"),
    ("一张模糊的照片", "story_snippet", "一张模糊的照片", "一张失焦的老旧照片，隐约能看到一个穿着白色研究服的人影，正在对镜头温柔地笑着。年年说她不记得这是什么，但看到它会觉得很温暖。", 5, "R"),
    ("一串数字ID卡", "story_snippet", "一串数字ID卡", "一张冰冷的金属卡片，上面刻着一串序列号：‘Nyan-03-Alpha’。年年说这是她以前的‘名字’，但她更喜欢‘年年’这个称呼。", 5, "R"),
    ("“今天也要开心”小饼干", "buff_item", "“今天也要开心”小饼干", "一块心形的小饼干，上面用巧克力酱画着笑脸。使用它并不能带来任何实际增益，但看到它，心情似乎真的会变好一点点。", 10, "R"),
    ("临时的“免打扰”挂牌", "buff_item", "临时的“免打扰”挂牌", "一个用纸板做的简易挂牌，上面画着一只正在睡觉的猫，旁边写着‘本喵休息中，闲人勿扰！’。年年说只要挂在门上，就能获得‘精神上’的安宁。", 7, "R"),
    ("一个完好的快递箱", "item", "一个完好的快递箱", "一个大小刚好的快递箱！这对于猫咪来说，是堪比城堡的存在！拥有它，你可以选择「/布置家具」来装饰自己的家，据说能带来微不足道的舒适度提升。", 15, "R"),

    # SR 级 (偶尔慷慨的惊喜)
    ("年年慷慨的鱼干箱", "currency", 500, "“今天本小姐心情特别好，决定在扭蛋机里放个大奖！”年年将一整个箱子的小鱼干塞进了扭蛋里，箱子上还贴着一张纸条：‘抽到算你运气好，要好好感谢本小姐哦！’", 3, "SR"),
    ("丰收之舞符咒", "buff_item", "丰收之舞符咒", "“哼哼，这是本猫娘跳着祈福之舞画出来的符咒，效果可厉害了！”年年得意地挺起胸膛，“只要把它贴在门上，接下来几次在家干活都会更有劲，赚得也更多哦！”", 3.0, "SR"),
    ("年年的午后茶歇券", "buff_item", "年年的午后茶歇券", "“工作辛苦啦！来和我一起喝杯茶，休息一下吧！”年年递给你一张她亲手制作的茶歇券，上面还画着可爱的猫爪印。使用它，感觉劳累都飞走了，可以更快地开始下一次家园工作！", 1.0, "SSR"),
    ("猫神的祝福", "item", "猫神的祝福", "一缕柔和的光芒，触碰时能感受到温暖的能量。‘看你平时表现还算……凑合，本猫娘就稍微赐予你一点祝福吧！’年年红着脸，有些别扭地说道。持有它的时候，似乎连走路都会不小心捡到钱。", 6, "SR"),
    ("神秘的种子", "craft_material", "神秘的种子", "一颗散发着淡淡清香的种子，表面有天然的猫咪斑纹。‘这可是能长出顶级猫薄荷的种子哦！不……不对，是能实现任何愿望的神奇植物！’", 4, "SR"),
    ("打折券", "buff_item", "打折券", "“哼，本猫娘看你最近还算顺眼，特别准许你……在下次向我购买商品的时候，享受一次特别折扣！”这似乎是年年亲手制作的代金券，上面画着猫爪印，能让她在交易中“忍痛”少收你一些小鱼干。", 3.5, "SR"),
    ("星轨刷新券", "buff_item", "星轨刷新券", "“这可是我用了一整晚的星星能量，才从扭蛋机里‘抽’出来的特权券！”年年神秘地眨眨眼，“只要用它，碎片商店的货架就会像被流星砸中一样，‘啪’地全换成新宝贝！不过嘛…用一次就没了，你可别到处说哦～”", 3, "SR"),
    ("闪闪发光的猫薄荷鱼饵", "item", "高级鱼饵", "将顶级猫薄荷粉末和最新鲜的鱼肉混合，再用年年“不小心”滴落的一滴猫娘精华进行调和，制成了这款高级鱼饵。连年年自己闻到都忍不住想凑过来咬一口，‘喂！这个是用来钓鱼的，不是给你的零食！’", 5, "SR"),
    ("年年“吃剩下”的钱袋", "currency", 1000, "一个做工精致的钱袋，里面装满了闪闪发光的小鱼干（货币形式）。“我、我才不是吃不完呢！只是本猫娘今天胃口不好，这些……就便宜你了！”年年一边说着，一边揉了揉自己圆滚滚的肚子。", 1.5, "SR"),
    ("四叶草护身符", "buff_item", "四叶草护身符", "一片被精心塑封起来的四叶草。‘这是本猫娘在后院巡视领地时，于万千三叶草中找到的唯一一片！’年年得意地挺起胸膛，‘带着它，你的幸运值会像我吃到小鱼干时翘起的尾巴一样高！’", 3, "SR"),
    ("专业钓鱼竿", "item", "专业钓鱼竿", "一根轻巧而坚韧的碳素鱼竿，握柄处被细心地缠上了防滑的猫爪软垫。‘一个专业的仆人，就要有专业的工具才配得上本猫娘！这是我从某个钓鱼佬那里‘借’来的，现在归你了！’", 4, "SR"),
    ("数据洪流中的幸运币", "currency", 450, "扭蛋机屏幕闪过一串意义不明的代码，伴随着一阵悦耳的提示音，一小袋沉甸甸的小鱼干掉了出来。似乎是扭蛋机奖励给幸运儿的！", 1.5, "SR"),
    ("摸鱼许可证", "item", "摸鱼许可证", "一张画着小猫打哈欠的可爱卡片，上面用歪歪扭扭的字写着“许可”。当你因为太累而无法工作时，它似乎能派上用场。", 2.0, "SR"),
    ("《灵魂料理的艺术》", "item", "《灵魂料理的艺术》", "“哼，这可不是普通的菜谱！”年年叉着腰说，“这里面记载的，可是能触动灵魂的料理秘诀！抽到算你运气好，快去做点好吃的给我尝尝！”", 0.5, "SR"),
    ("刺耳的警告汽笛", "buff_item", "刺耳的警告汽笛", "一个看起来就很吵的金属哨子。上面刻着一行小字：‘紧急情况专用’。年年看到它会立刻皱起眉头，捂住耳朵，似乎这个声音会让她回想起一些非常、非常不好的事情，让她变得极度愤怒。", 2.0, "SR"),
    ("可疑的刮刮乐", "item", "可疑的刮刮乐", "一张印刷粗糙的刮刮乐，看起来像是某个无良商家制作的骗钱玩意儿。年年说这是她从一个戴着单片眼镜的胖猫老板那里赢来的，但她觉得很可疑，就把它塞进了扭蛋机。", 1.5, "SR"),
    ("虹色心情糖豆", "buff_item", "虹色心情糖豆", "一颗像彩虹一样漂亮的糖豆，据说蕴含着能让猫娘心情瞬间放晴的魔力。‘喂！这、这可是我珍藏的点心...你要是敢让我不开心，就用这个来哄我，听到了没！’", 3.0, "SR"),
    ("启迪香薰", "buff_item", "启迪香薰", "点燃后能散发出令人头脑清醒的香气。年年说这是她为了在午后打盹时保持思考（主要是思考晚饭吃什么）而特制的。或许能让你在打工时更专注一点？", 3.0, "SR"),
    ("安抚的熏香", "buff_item", "安抚的熏香", "一种能让猫咪瞬间放松下来的神秘熏香。‘哼，看你最近总是很紧张的样子，本猫娘就大发慈悲地给你用一点点好了！不、不是在关心你哦！’", 3.0, "SR"),
    ("怀旧的渔网", "buff_item", "怀旧的渔网", "一个破了很多洞的老渔网，上面还挂着几根干掉的水草。‘哼，这是我小时候用过的第一个渔网！虽然它只能捞上来一些小东西，但...也算是充满了回忆的宝物吧！’年年有些怀念地看着它。抽到它后，在接下来的20次钓鱼中，你将更容易钓到那些不起眼的‘回忆’（垃圾）哦！", 4, "SR"),
    ("琉璃星光糖", "buff_item", "琉璃星光糖", "“这、这是我上次不小心打翻了星星罐子，用掉出来的星光碎片混合最高级的猫薄荷糖浆熬制成的…我才不是想给你呢！只是…看你最近运气不太好的样子，就勉强分你一颗好了！吃完之后，至少不会再抽到那些奇奇怪怪的破烂啦！…大概。”年年把一颗晶莹剔透、闪烁着微光的糖果塞到你手里，然后迅速扭过头，耳朵尖却有点红。", 3.0, "SR"),
    ("寻宝鱼线", "item", "寻宝鱼线", "用不知名的发光材料编织而成的鱼线，在水中会发出微弱的光芒。‘光钓鱼多没意思，’年年打了个哈欠，‘用这个，说不定能从河里钓上沉没的宝箱……或者别人不小心掉下去的钱包哦！’", 4, "SR"),
    ("残破的星象图碎片(壹)", "item", "星象图碎片壹", "一张古老羊皮纸的边角，触感冰凉。上面描绘着一颗孤寂的恒星。传说在世界之初，第一代猫神从永恒的夜幕中摘下这颗星，作为寻找失落同伴的最初道标。", 2.5, "SR"),
    ("残破的星象图碎片(贰)", "item", "星象图碎片贰", "这块碎片上画着两条被银色丝线连接的星辰。据说，猫神厌倦了孤独，于是编织了这条横跨天际的星光之路，期盼着路的尽头能传来另一个心跳的回响。", 2.5, "SR"),
    ("残破的星象图碎片(叁)", "item", "星象图碎片叁", "碎片中央是一个旋涡状的星云，宛如一只半梦半醒的猫眼。古老的文字在旁边注解：此处是宇宙的梦境温床，猫神曾在此守护着万物的睡前祈愿。", 2.5, "SR"),
    ("残破的星象图碎片(肆)", "item", "星象图碎片肆", "这部分图纸的边缘有被灼烧的痕迹，上面勾勒出一个形似巨兽的星座。传说为了封印一头吞噬星光的远古巨兽，猫神撕裂了星图，用其作为禁锢它的牢笼的一部分。", 2.5, "SR"),
    ("残破的星象图碎片(伍)", "item", "星象图碎片伍", "一滴泪痕般的污渍浸染了这块碎片，让图上的某个星座变得模糊。它似乎在诉说一段关于牺牲的往事——为了保护某个重要的约定，猫神不得不放弃了一部分记忆与神力。", 2.5, "SR"),
    ("残破的星象图碎片(陆)", "item", "星象图碎片陆", "碎片上的某颗星星以一种柔和而规律的频率闪烁着微光，如同宇宙的心跳。它被称为“聆听之星”，据说猫神能通过它听见凡人心中最真诚、最细微的愿望。", 2.5, "SR"),
    ("残破的星象图碎片(柒)", "item", "星象图碎片柒", "这张碎片上的符号几乎已完全磨损，只剩下一个闪烁着神圣光辉的古老符文，意为“归宿”或“本源”。它似乎是整张星图的钥匙，指向一切的终点与起点。", 2.5, "SR"),
    ("残破的星象图碎片(捌)", "item", "星象图碎片捌", "最后一块碎片，描绘了无数星之轨迹汇于一点的壮丽景象。那里是所有道路的交汇处，所有愿望的聆听之地，也是猫神遗忘了的、最初的自己所在的神域。", 2.5, "SR"),

    # SSR 级 (本猫娘大发慈悲！)
    ("神秘金罐头", "currency", 2000, "一个纯金打造的罐头，似乎是猫咪之间流通的硬通货。年年看到它时眼睛都亮了：“咳！这、这个罐头是我用来垫桌脚的，看它一直占地方，就赏给你换点小鱼干吧！”", 1, "SSR"),
    ("猫神的“胡作非为”许可证", "item", "神罚豁免券", "一张由年年亲爪签发的许可证，上面盖着一个金色的猫爪印。‘诺，拿着这个！以后就算你打碎了盘子，本猫娘也可以假装没看见！但、但是偷吃我的小鱼干还是绝对不行！’", 2, "SSR"),
    ("悠闲午后吊床", "special_item", "悠闲午后吊床",  "一个看起来就超舒服的吊床，上面还挂着柔软的靠枕。“偶尔也要学会忙里偷闲嘛~”年年说。在上面小憩片刻，能让你迅速恢复精力，大大缩短家园工作的冷却时间！", 1.0, "SSR"),
    ("遗落的星辉", "craft_material", "遗落的星辉", "一小片星辰的碎片，散发着柔和而温暖的光芒。传说是世界诞生之初，从星空中遗落的眼泪，蕴含着最纯粹的净化之力。年年看到它时会变得很安静，好像在回忆什么遥远的事情。", 1.5, "SSR"),
    ("一部老式相机", "special_item", "老式相机", "一台看起来很珍贵的相机。年年把它塞到你手里，清了清嗓子说：‘哼，看你平时那么笨手笨脚的，这个就特别准许你用了！它可是专门用来捕捉本猫娘每一个可爱瞬间的特制相机哦！快，给我拍一张，记得要用最好的角度！’", 1.5, "SSR"),
    ("珊瑚梦境碎片·壹", "special_item", "珊瑚梦境碎片·壹", "一片温润的珊瑚碎片，上面仿佛刻着一个模糊的笑脸。触摸它时，能听到遥远的海浪声与嬉笑声，似乎是年年被遗忘的、珍贵的童年回忆。", 1.0, "SSR"),
    ("命运的交易凭证", "buff_item", "命运的交易凭证", "一张散发着微弱时空波动的老旧凭证。据说撕开它，就能让那位行踪不定的神秘商人感知到你的渴望，立刻出现在你面前！‘喂！这东西的气息...好熟悉，又好讨厌...’年年看到它时皱起了眉头。", 1.2, "SSR"),
    ("珊瑚梦境碎片·贰", "special_item", "珊瑚梦境碎片·贰", "这块碎片上附着着闪亮的星沙。你似乎看到两个小小的身影，在星空下的海滩上手拉手，约定要一起去看世界上最大的那条、像钻石一样闪闪发光的鱼。", 2.0, "SSR"),
    ("珊瑚梦境碎片·叁", "special_item", "珊瑚梦境碎片·叁", "碎片中央有一道细小的裂痕，像是泪水划过的痕迹。一阵微弱的声音传来：‘……约好了哦……无论发生什么，都不要忘记……’", 2.0, "SSR"),
    ("梦境稳定剂", "buff_item", "梦境稳定剂", "一管散发着柔和蓝光的药剂。标签上写着‘情绪稳定诱导剂’。年年看到它会歪着头，说它闻起来像‘下雨后青草的味道’，感觉很安心。", 3.0, "SSR"),
    ("珊瑚梦境碎片·肆", "special_item", "珊瑚梦境碎片·肆", "这块碎片散发着孤独的气息。你看到一个身影独自远去，另一个身影在原地等待了很久很久，直到星光熄灭，朝阳升起，将那份记忆封存了起来。", 2.0, "SSR"),
    ("破碎的梦境棱镜", "special_item", "破碎的梦境棱镜", "“这里面好像...有别人的眼泪...”一块不完整的棱镜，似乎能映照出破碎的梦境。拥有它，或许就能去帮助那些迷失在回忆里的人。（解锁特殊工作）", 1.0, "SSR"),
    ("古旧的星盘", "special_item", "古旧的星盘", "“上面的星星...和我晚上看到的不太一样...”一个古老的星象观测工具，指针永远指向一颗不应存在的暗星。拥有它，你就能协助那位神秘的观星者。（解锁特殊工作）", 1.0, "SSR"),
    ("年年的秘密日记本钥匙", "special_item", "年年的秘密日记本钥匙", "一把小小的、散发着淡淡猫薄荷香味的钥匙。上面刻着一只打盹的猫咪。拥有它，似乎可以打开某个小气猫娘尘封的心事...", 1.0, "SSR"),
    ("战术分析仪", "special_item", "战术分析仪", "一个由废都科技与未知晶体构成的精密仪器。拥有它，你就能在裂隙探索中预知战局的走向！", 1.0, "SSR"),
    ("年年的私房钱盒子", "special_item", "年年的私房钱盒子", "一个被年年藏在扭蛋机最深处的、贴着‘绝对不许碰！’字条的小盒子。里面似乎传来了叮叮当当的响声...这难道是...她攒了好久的私房钱？！", 1.2, "SSR"),
    ("工匠的灵感绘图", "buff_item", "工匠的灵感绘图", "一张闪耀着智慧光芒的复杂图纸，上面绘制着无数种物品的解构与重组方式。年年看到它时，眼睛都变成了星星：‘哇！有了这个，你是不是就能做出所有我想要的东西了？！’", 1.2, "SSR"),
    ("破晓的祈愿", "buff_item", "破晓的祈愿", "一块温润的、仿佛会呼吸的宝石，内部封印着第一缕阳光的力量。‘这是很久以前…一个很重要的人送给我的…’年年看着它，眼神有些怀念，‘他说，只要我还相信光，它就能驱散一切阴霾。如果你遇到了无法解决的坏运气，就用它吧。’", 1.2, "SSR"),
    ("丰饶之角的回响", "special_item", "丰饶之角的回响", "一枚古老无比、散发着暖意的金色小号角。年年说，她在最遥远的梦里见过它的原型，那曾是掌管万物丰收的古神所持有的圣物。不知为何，这枚小小的回响会出现在扭蛋机里。“也许…是它感受到了我对小鱼干的渴望吧？”年年歪着头，一脸认真地看着你，“既然你抽到了它，那以后我们的小鱼干仓库，一定会变得满满当当的吧！”", 1.0, "SSR"),
    ("褪色的祈愿绘马", "buff_item", "褪色的祈愿绘马", "一块不知在神社挂了多久的木制绘马，上面的图案已经模糊，但隐约能看到一只小猫向流星许愿的图案。年年看到它时，眼神会变得很安静。“很久以前…我好像也这样祈求过…希望能找到回家的路……”她回过神来，轻轻将绘马递给你，“它承载的愿望太沉重了…也许，用足够多的诚意（小鱼干），就能让它回应你一次小小的、必定实现的奇迹。”", 1.2, "SSR"),
    ("命运的丝线", "buff_item", "命运的丝线", "一根由命运女神亲手剪下的丝线，闪耀着七彩的光芒。‘呜喵！这、这怎么来的？！’年年看到它时，尾巴上的毛都炸起来了。‘这东西能改变一次既定的命运！在你抽到最不想要的东西时，它会强行把它弹回去，换一个新的给你！...但只有一次机会哦！’", 1.0, "SSR"),
    ("鱼王面包", "buff_item", "鱼王面包", "一块用七种传说鱼类的鱼糜混合圣水和面粉烤制的面包（年年亲手制作的特殊版本），散发着诱人的香气。‘哼，这是本猫娘为了征服所有鱼塘而开发的最终兵器！’年年把它塞给你，‘使用后，绝对不会再钓到那些可恶的垃圾了！’", 1.0, "SSR"),
    ("深海赌徒的鱼钩", "buff_item", "深海赌徒的鱼钩", "一枚由沉船木和未知生物的骨骼制成的鱼钩，散发着诱人堕落的微光。‘哼，这是给那些不满足于平凡渔获的贪心鬼准备的...’年年警告道，‘但记住，当你凝视深渊时，深渊里的鱼也在凝视着你的钱包！’", 1.2, "SSR"),
    ("工匠之识", "special_item", "工匠之识", "一个由精密齿轮和水晶构成的单片眼镜，戴上它，仿佛能看穿万物的构造与可能性。‘哼，这是某个退休的老工匠留下的东西...戴上它，你那笨手笨脚的毛病也许能好一点吧！’年年有些不情愿地把它交给你。", 1.2, "SSR"),
    ("扭蛋机改造扳手", "buff_item", "扭蛋机改造扳手", "一把闪烁着技术与魔法光辉的神秘扳手。使用后可对扭蛋机进行一次精密调校，在接下来10次扭蛋中，精准地屏蔽掉某一种稀有度和类型的组合！这是属于策略家的终极工具！", 0.8, "SSR"),
    ("园艺师的直觉", "buff_item", "园艺师的直觉", "“这可不是普通的泥土！年年用爪子在上面轻轻一按，你仿佛就能听到大地深处传来植物们的悄悄话，瞬间就能知道哪些种子渴望着被种下！”", 1.0, "SSR"),
    ("万象透镜", "special_item", "万象透镜", "“这、这是...我为什么会把它塞进扭蛋机里？！”年年看到你抽出了这个由无数水晶镜片构成的神秘道具，似乎陷入了混乱的回忆。“它好像...能看穿事物的本质...你、你可不要用它来偷看我的秘密哦！”", 3.0, "SSR"),
    ("摇篮曲的残缺乐谱", "special_item", "摇篮曲的残缺乐谱", "一张泛黄的乐谱，上面的音符像是哭泣的星星，排列成一段温柔的旋律。年年说，她好像在哪里听过这个调子，每次听到都会想睡觉，但又有点想哭。", 1.0, "SSR"),
    ("一个褪色的发条玩具", "special_item", "一个褪色的发条玩具", "一个上了发条却早已不会动的小猫音乐盒。年年抱着它，歪着头说：‘它不是坏了，只是…在等一首能唤醒它的歌。’", 1.0, "SSR"),
    ("破碎的蝴蝶结", "special_item", "破碎的蝴蝶结", "一个蓝色的蝴蝶结，从中间断开了。年年看到它时会下意识地摸摸自己的耳朵，‘我好像…曾经戴着它，在一个很温暖的怀抱里…’", 1.0, "SSR"),
    ("冰冷的牛奶碟", "special_item", "冰冷的牛奶碟", "一个永远也温不热的牛奶碟。年年说，它在提醒她，曾经有一份不会再回来的早餐。", 1.0, "SSR"),
    ("一张空白的贺卡", "special_item", "一张空白的贺卡", "一张本该写满祝福的贺卡，却一片空白。年年说，她能感觉到，上面曾经有过‘生日快乐’的字样，但被眼泪弄花了。", 1.0, "SSR"),


    # UR 级 (独一无二的奇迹)
    ("年年的鱼干货船大派送", "currency", 5000, "“凡人，见证神迹的时刻到了！”年年不知从哪里召唤来了一艘满载小鱼干的货船，并将其影像封印在了这个扭蛋中。抽中它的幸运儿，将获得本猫娘最为慷慨的赏赐喵！", 0.4, "UR"),
    ("年年的金色呆毛", "special_item", "年年的金色呆毛", "一根从年年头上偷偷掉下来的、闪着神圣光芒的呆毛。这绝对是无价之宝，拥有它的人，仿佛拥有了整个猫咪宇宙的宠爱！", 0.2, "UR"),
    ("寰宇之卵", "special_item", "寰宇之卵", "“呜喵？！这是什么？一个不会发光的扭蛋？好奇怪...能...能换多少小鱼干？”（她凑近闻了闻，突然一脸严肃地把你推开）“等等！离远点，笨蛋！这个东西...不对劲！它...它不是奖池里的东西。我感觉...这台机器最近‘吃’了太多人的梦想和可能性，有点‘消化不良’...这个蛋，就是它不小心‘打嗝’，把一个关于‘星空’和‘生命’的梦给吐出来了！”你仔细看去，蛋壳上没有光，却仿佛倒映着一整片寂静的星空，深邃得能将人的灵魂吸进去。“哼，本猫娘可警告过你了！这里面装着的东西，可能是一个奇迹，也可能是一个大麻烦！你要是敢孵化它...后果自负哦！我、我才不是在担心你呢！“", 0.04, "UR"),
    ("龙神的垂钓之契", "buff_item", "龙神的垂钓之契", "一张由龙鳞和星光编织成的古老契约，上面画着一只威风凛凛的猫咪正将一头巨龙踩在脚下。年年看到它时，眼睛瞬间就亮了：‘哇！你竟然抽到了这个？！哼哼，看来是时候让你见识一下本小姐真正的厉害之处了！’", 0.07, "UR"),
    ("奇迹的核心", "special_item", "奇迹的核心", "这台扭蛋机的心脏部位似乎产生了一枚独一无二的核心。它不是由冰冷的机械构成，而是由无数个愿望和奇迹凝聚而成。拥有它，扭蛋机将视你为唯一的主人，并为你展现其真正的慷慨！", 0.05, "UR"),
    ("年年的绝对领域", "buff_item", "年年的绝对领域", "“喵喵喵？！你、你抽到了我的‘绝对领域’？！”年年看到这张卡片时，脸颊瞬间就红透了，紧张地在你身边转来转去，“这、这可是我最厉害的防御手段！只要展开它，就会在你的小金库周围形成一个无敌的、神圣的、不可侵犯的空间！哼，总之...在我保护你的时候，你可不许想什么奇怪的事情哦！”", 0.06, "UR"),
    ("梦境沙漏", "special_item", "梦境沙漏", "一个能让时间都为之颤抖的沙漏，年年说她只在最古老的梦里见过它。沙漏里流淌的不是沙子，而是无数闪烁的星辰。使用它，仿佛就能拥有一次‘重来’的机会。", 0.4, "UR"),
    ("命运的后悔药", "buff_item", "命运的后悔药", "“呜喵！这、这是传说中连时间之神都感到棘手的禁忌道具！使用它...好像能获得一次‘再来一次’的机会...但是、但是乱用的话，可能会被命运惩罚哦！”", 0.3, "UR"),
    ("羁绊共鸣器", "special_item", "羁绊共鸣器", "一枚由‘情感数据’与‘未知核心’融合而成的奇特造物。它无法被单独使用，但当你与年年的羁绊足够深厚时，它能将你的思念转化为一种特殊的频率，穿透现实与数据的壁垒，直接触及她沉睡的意识核心。", 0.09, "UR"),
    ("梦境温室的钥匙", "special_item", "梦境温室的钥匙", "一把由月光石和梦境藤蔓缠绕而成的古老钥匙，它似乎能打开一扇通往你内心深处的、不为人知的魔法花园的门。年年看到它时，眼神充满了惊讶与怀念：“这个钥匙…我好像在很久很久以前的梦里见过它…”", 0.08, "UR"),
]
# 解包以方便使用
prizes, prize_types, prize_values, prize_descriptions, prize_weights, prize_rarity = zip(*GACHA_POOL)


PRIZE_TYPE_ALIASES = {
    "currency": "小鱼干",
    "junk": "杂物",
    "item": "普通道具",
    "buff_item": "增益道具",
    "special_item": "特殊道具",
    "wish_list": "愿望清单",
    "craft_material": "合成材料",
    "story_snippet": "故事片段",
    # 奖品类型的显示名称
}

GACHA_CRAFTING_MATERIALS = [
    # R级材料
    "破损的零件",
    "年年的“杰作”",
    "年年的“安慰奖”",
    "褪色的藏宝图",
    "一小撮奇怪的沙子",
    "一缕普通的红色毛线",
    "一张模糊的照片",
    "机械齿轮",
    # SR级材料
    "决斗幸运符", 
]

# 年年的购物清单文本
NIANNIAN_WISH_LIST = {
    # 键为「/投喂」的指令参数，值为年年的“小纸条”内容
    "雪糕": "哼，我才不是自己想吃呢！只是看你好像很热，你要是买雪糕的话...就、就顺便也给我带一个好了！我可没求你哦！",
    "布丁": "（用爪子画了个晃来晃去的布丁轮廓）...这个看起来QQ弹弹的东西，好像很好玩...要是能戳一戳、再一口吃掉...啊，我什么都没说！",
    "蛋糕": "本猫娘今天心情不错，准许你进贡一件甜品来庆祝一下！比如那种有很多奶油的蛋糕就...勉强合格吧！快去！",
    "薯片": "喂！你！对，就是你！我命令你立刻去买一包嘎吱嘎吱的薯片！...不、不是我想吃，是我觉得这个声音能提升群里的活跃度！懂了吗！",
    "可乐": "那个黑色的、会冒泡泡的神奇药水...我、我需要一点来做个小实验！你快去给我搞一瓶过来，这是命令！",
    "棒棒糖": "我看人类幼崽都很喜欢含着一个叫棒棒糖的东西。为了研究敌情（？），我需要一个作为样本，你还不快去！",
    "虾": "我昨晚梦到一只红色的、弯着腰的大虫子，听说剥开壳特别好吃...你要是见到了，记得抓一只回来给我看看！",
    "蛋黄": "（对着镜子左看右看）为了维持本猫娘天下第一的美貌，我需要补充能让毛色更亮的营养！听说蛋黄不错...你看着办吧！",
    "酸奶": "（小声）那种可以舔盖子、酸酸甜甜的酸奶...要是现在能有一个就好了...（被你发现后立刻扭头）哼，我只是在练习发声而已！",
    "小饼干": "你是不是又在偷吃小饼干？我都闻到味道了！作为封口费，你必须分我一半！不，一大半！",
    "披萨边": "你吃披萨又不吃边！简直是暴殄天物！那种烤得脆脆的边边才是精髓好吗！下次不许扔，打包回来给我！",
    "爆米花": "看你们聊天好无聊啊...嘴巴闲着总想咬点什么...比如说，又香又脆的爆米花就挺合适的，你觉得呢？（疯狂暗示）",
    "猫抓板": "（伸出爪子在你面前晃了晃）我的爪子最近有点寂寞...它说它想认识一个新朋友，比如一个崭新的猫抓板。",
    "水": "（用爪子推了推空水碗）...我渴了。这三个字，我说得够清楚了吧？",
    "快递箱": "我的王国（指沙发）需要一座新的瞭望塔（指快递箱）！合格的骑士，应该懂得主动为他的女王献上城堡！",
    "温暖的毯子": "天气凉了，你要是感冒了谁来伺候我！快去弄一条温暖的毯子把自己盖好！...当、当然，你也可以顺便分我一个角落...",
    "鼠标": "你桌上那个跑来跑去的小东西，总是在吸引我的注意力，妨碍我思考！你最好再买一个给我当玩具，让我解决了它！"
}

# 【动态概率计算函数】
# ---
def calculate_gacha_weights(user_data: dict, bot_state: dict, chant: str = "", group_id: str | None = None) -> list:
    """根据用户、全局状态和玄学因素，动态计算并返回当前的扭蛋权重列表。"""
    current_weights = list(prize_weights)
    mood = bot_state.get("current_mood")
    active_buffs = user_data.get('active_buffs', [])
    inventory = user_data.get('inventory', [])
    now = datetime.datetime.now()

    # 神启的宝运：只对已激活该永久祝福的当前群生效
    rarity_multiplier = get_group_blessing_effect(
        str(group_id), "gacha_high_rarity_weight_multiplier", 1.0
    ) if group_id is not None else 1.0
    if rarity_multiplier != 1.0:
        for i in range(len(prizes)):
            if prize_rarity[i] in ["SR", "SSR", "UR"]:
                current_weights[i] *= rarity_multiplier

    # Buff 1: 年年心情影响
    if mood == "开心":
        for i in range(len(prizes)):
            if prize_rarity[i] in ["SR", "SSR"]:
                current_weights[i] *= 1.1 # SR/SSR概率提升10%
    elif mood == "烦躁":
        for i in range(len(prizes)):
            if prize_rarity[i] in ["R", "JUNK"]:
                current_weights[i] *= 1.2 # R级物品概率提升20%
    elif mood == "好奇":
        for i, p_type in enumerate(prize_types):
            # 当我好奇时，就更容易抽出那些能讲故事的、或者有特殊功能的东西！
            if p_type in ["special_item", "story_snippet", "wish_list"]:
                 current_weights[i] *= 1.25 # 概率提升25%
    elif mood == "伤感":
        for i, r in enumerate(prize_rarity):
             # 当我伤感时，可能会无意识地把一些更珍贵的回忆塞进去...
            if r == "UR":
                current_weights[i] *= 1.15 # UR概率提升15%
    elif mood == "得意":
        for i, r in enumerate(prize_rarity):
            if r == "SR":
                current_weights[i] *= 1.1 # SR权重提升10%
    elif mood == "慵懒":
        for i, r in enumerate(prize_rarity):
            if r in ["R", "JUNK"]:
                current_weights[i] *= 1.15 # R权重提升15%
    elif mood == "不安":
        for i, p_type in enumerate(prize_types):
             # 不安的情绪会与记忆和故事产生共鸣
            if p_type in ["story_snippet", "special_item"]:
                current_weights[i] *= 1.35 # 概率提升35%
    elif mood == "嫉妒":
        for i, p_name in enumerate(prizes):
            # 嫉妒时，更容易抽出一些“嘲讽”或“无用”的东西
            if p_name in ["一张写着“笨蛋”的便利贴", "一小撮奇怪的沙子", "年年的“安慰奖”"]:
                current_weights[i] *= 2.0 # 权重翻倍
    elif mood == "愤怒":
        for i, r in enumerate(prize_rarity):
            # 愤怒时，所有好东西的概率都会下降！
            if r in ["SR", "SSR", "UR"]:
                current_weights[i] *= 0.5 # 高稀有度物品权重直接减半！
            # 同时，垃圾（Junk）和嘲讽类物品的概率大幅提升！
            if prize_types[i] == "junk" or prizes[i] in ["一张写着“笨蛋”的便利贴", "一张画着小鱼干的废纸"]:
                current_weights[i] *= 3.0 # 权重变为三倍！
    elif mood == "撒娇":
        for i, r in enumerate(prize_rarity):
            # 撒娇时，更容易抽出一些可爱或者装饰性的东西
            if prize_types[i] in ["decoration", "special"]:
                current_weights[i] *= 1.5 # 权重提升50%
    elif mood == "满足":
        for i, r in enumerate(prize_rarity):
            # 满足时，运气平平，但不容易出垃圾
            if prize_types[i] == "junk":
                current_weights[i] *= 0.5 # 垃圾权重减半
    elif mood == "期待":
        for i, r in enumerate(prize_rarity):
            # 期待时，更容易抽到高稀有度的物品！
            if r in ["SR", "SSR", "UR"]:
                current_weights[i] *= 1.2 # 高稀有度物品权重提升20%
    elif mood == "困倦":
        for i, p_type in enumerate(prize_types):
            # 困倦的时候...脑子昏昏沉沉的...可能会不小心把一些奇怪的东西塞进去...
            if p_type == "junk":
                current_weights[i] *= 1.2 # 垃圾权重提升20%

    # Buff 2: 好感度加成 (被动)
    favorability_val = user_data.get('favorability', 0)
    if favorability_val > 5000:
        for i in range(len(prizes)):
            if prize_rarity[i] == "SSR":
                current_weights[i] *= 1.15 # 永不分离：SSR提升15%
            elif prize_rarity[i] == "UR":
                current_weights[i] *= 1.30 # UR提升30%
    elif favorability_val > 2000:
        for i in range(len(prizes)):
            if prize_rarity[i] == "SSR":
                current_weights[i] *= 1.10 # 贴贴依赖：SSR提升10%
            elif prize_rarity[i] == "UR":
                current_weights[i] *= 1.20 # UR提升20%
    elif favorability_val > 100:
        for i in range(len(prizes)):
            if prize_rarity[i] == "SSR":
                current_weights[i] *= 1.05 # 好感度过100，SSR概率微量提升5%
            elif prize_rarity[i] == "UR":
                current_weights[i] *= 1.1 # UR概率提升10%

    # Buff 3: 神秘海螺 (被动装备)
    if "神秘海螺" in inventory:
        for i in range(len(prizes)):
            if prize_rarity[i] in ["SR", "SSR", "UR"]:
                current_weights[i] *= 1.1 # 概率提升10%

    # Buff 4: 四叶草护身符 (消耗性)
    clover_buff_index = -1
    for i, buff in enumerate(active_buffs):
        if isinstance(buff, dict) and buff.get("name") == "四叶草护身符":
            clover_buff_index = i
            break
    
    if clover_buff_index != -1:
        for i in range(len(prizes)):
            if prize_rarity[i] in ["R", "JUNK"] and prize_types[i] == "junk":
                current_weights[i] *= 0.1 # 垃圾权重降低90%
            elif prize_rarity[i] in ["SR", "SSR", "UR"]:
                current_weights[i] *= 2 # SR及以上概率翻倍

   # Buff 5: 猫爪在上符 (消耗性)
    talisman_buff_index = -1
    for i, buff in enumerate(active_buffs):
        if isinstance(buff, dict) and buff.get("name") == NEW_GACHA_ITEM:
            talisman_buff_index = i
            break
    
    if talisman_buff_index != -1:
        for i in range(len(prizes)):
            if prize_rarity[i] in ["SR", "SSR", "UR"]:
                current_weights[i] *= 1.3 # SR及以上概率提升30%


# 全局 Buff 6: 扭蛋机升级 (并自动处理过期)
    gacha_state = get_gacha_state()
    gacha_upgrade_info = gacha_state.get('upgrade_info', {"active": False, "end_time": None})
    # 自动检查并更新过期的升级状态
    if gacha_upgrade_info.get("active") and now >= gacha_upgrade_info.get("end_time"):
        gacha_upgrade_info["active"] = False
        update_gacha_state({"upgrade_info": gacha_upgrade_info}) # 将过期状态同步回数据库
    
    # 根据当前（可能已被更新的）状态来应用Buff
    if gacha_upgrade_info.get("active"):
        for i in range(len(prizes)):
            if prize_rarity[i] in ["SR", "SSR", "UR"]:
                current_weights[i] *= 1.1 # SR及以上概率提升10%

    # 全局事件：幸运星时刻
    active_event = bot_state.get('active_event')
    if active_event and time.time() < active_event.get('end_time', float('inf')):
        if active_event.get('name') == "幸运星时刻":
            for i in range(len(prizes)):
                if prize_rarity[i] in ["SR", "SSR", "UR"]:
                    current_weights[i] *= 1.25 # SR及以上概率提升25%

        elif active_event.get('name') == "乌云盖顶":
            for i in range(len(prizes)):
                if prize_rarity[i] in ["SR", "SSR", "UR"]:
                    current_weights[i] *= 0.75 # SR及以上稀有度物品权重降低25%！哼哼！

    # 玄学机制 1: 时间玄学
    if now.hour == 0 or now.hour == 12: # 凌晨0点或中午12点
        for i in range(len(prizes)):
            if prize_rarity[i] == "UR":
                current_weights[i] *= 1.05 # UR权重微量提升5% (0.01%太小, 5%体感更佳)

    # 玄学机制 2: 话语玄学
    if chant == METAPHYSICS_CHANT:
        for i in range(len(prizes)):
            if prize_rarity[i] in ["SR", "SSR", "UR"]:
                current_weights[i] *= 1.02 # 非R物品权重微量提升2%

    wrench_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == "扭蛋机改造"), None)
    if wrench_buff:
        shield_rarity = wrench_buff.get("shield_rarity")
        shield_type = wrench_buff.get("shield_type")
        if shield_rarity and shield_type:
            # 遍历奖池，屏蔽符合条件的奖品
            for i in range(len(prizes)):
                if prize_rarity[i] == shield_rarity and prize_types[i] == shield_type:
                    current_weights[i] = 0 # 将权重设为0，相当于从本次抽奖中移除

    stardust_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == "幸运星屑"), None)
    if stardust_buff:
        for i in range(len(prizes)):
            if prize_rarity[i] == "SR":
                current_weights[i] *= 1.50  # SR 权重增加 50%。
            elif prize_rarity[i] == "SSR":
                current_weights[i] *= 1.30  # SSR 权重增加 30%。
            elif prize_rarity[i] == "UR":
                current_weights[i] *= 1.10

    return current_weights




# ---
# 扭蛋指令
# ---
gacha_matcher = on_command("扭蛋", aliases={"gacha", "抽卡"}, priority=5, block=True)

@gacha_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()): # 1. 增加参数 args
    user_id = str(event.user_id)
    get_or_create_user(user_id) 
    # 从数据库读取最新玩家状态。
    user = get_user_by_id(user_id)

    # 每日限制检查与计数器重置
    today_str = str(datetime.date.today())
    daily_gacha_count = user.get('daily_gacha_count', 0)
    
    # 如果不是今天，就重置每日计数器
    if user.get('last_gacha_date') != today_str:
        daily_gacha_count = 0
        update_user_assets_hybrid(user_id, {'daily_gacha_count': 0})
        
    if daily_gacha_count >= DAILY_GACHA_LIMIT:
        await matcher.finish(MessageSegment.at(user_id) + " 喵~！这台扭蛋机今天已经很累啦，被你抽了这么多次，里面的小礼物都快被掏空了！让它休息一下，明天再来陪你玩吧~！")
        return

    # 检查玩家的总扭蛋次数，如果是第一次，则发送特殊消息
    if user.get('total_gacha_pulls', 0) == 0:
        await matcher.send("你好奇地触摸着这台看起来有些年头的扭蛋机，当你转动把手时，感觉它并不完全是机械驱动的，似乎对你的触摸产生了微弱的、温暖的回应...")
        await asyncio.sleep(1.5) # 稍作停顿，营造氛围

    if user.get('gacha_debuff', {}).get('active'):
        # 1. 获取解决卡壳问题所需的核心变量
        # 提前定义此部分所需的变量，确保逻辑独立
        current_time = time.time()
        timestamps = user.get('gacha_timestamps', [])
        recent_timestamps = [t for t in timestamps if current_time - t < PUNISHMENT_WINDOW]
        recent_timestamps.append(current_time) # 将本次惩罚性扭蛋计入频率

        # 2. 计算本次“教训”的成本
        debuff_cost = _calculate_gacha_cost(daily_gacha_count)
        consume_item("小鱼干", debuff_cost)

        # 3. 检查小鱼干是否足够支付“教训费”
        if user['fish_count'] < debuff_cost:
            await matcher.finish(f"哼哼，你本来应该得到我的“特别关照”了，但你连支付“教训费”（{debuff_cost}条小鱼干）的钱都不够！这次就先放过你好了...")
            return

        # 4. 构造一个“垃圾”结果 (这部分保留)
        junk_item = "一团被年年气鼓鼓塞进去的废纸"
        rarity_map = {"R": "R ⚪️", "SR": "SR 🟣", "SSR": "SSR 🟡", "UR": "UR 🌈"}
        display_rarity = rarity_map.get("R")
        response = (f"你转动了扭蛋机...“咔”的一声，掉出来一个奇怪的扭蛋。\n"
                    f"你打开了扭蛋，发现里面是...\n【{junk_item}】({display_rarity})！\n"
                    f"“哼！让你摇那么快，这就是给你的小教训！”")
        
        # 5. 准备统一的数据库更新
        update_data_for_debuff = {
            # 扣除“教训费”
            'fish_count': user['fish_count'] - debuff_cost,
            # 清除恶作剧状态
            'gacha_debuff': {"active": False},
            # 增加每日和总扭蛋计数
            'daily_gacha_count': daily_gacha_count + 1,
            'total_gacha_pulls': user.get('total_gacha_pulls', 0) + 1,
            'last_gacha_date': today_str, # 同样更新日期
            # 同步更新惩罚时间戳
            'gacha_timestamps': recent_timestamps 
        }

        # 6. 执行数据库更新
        update_user_assets_hybrid(user_id, update_data_for_debuff)
        
        # 7. 发送最终信息，显示正确的余额
        final_fish = update_data_for_debuff['fish_count']
        shards_count = user.get('gacha_shards', 0) # 碎片数量不变
        await matcher.finish(response + f"\n你现在还有 {final_fish} 条小鱼干和 {shards_count} 个扭蛋碎片。")
        return


# 年年的情绪三段式反应系统
    current_time = time.time()
    
    # 阶段3检查：我是不是正在生气，要求你冷静？
    if user.get('gacha_ban_until', 0) > current_time:
        time_left = int(user['gacha_ban_until'] - current_time)
        await matcher.finish(MessageSegment.at(user_id) + f" 不行！我还在生气呢！说了让你冷静一下，扭蛋机还要再休息 {time_left} 秒才能给你玩！哼！")
        return

    timestamps = user.get('gacha_timestamps', [])
    recent_timestamps = [t for t in timestamps if current_time - t < PUNISHMENT_WINDOW]
    recent_pulls = len(recent_timestamps)
    
    tier_update_payload = {}

    # 阶段2检查：是不是捣蛋得太过火，该受点教训了？
    if recent_pulls >= PUNISHMENT_TIER_2_TRIGGER:
        inventory = user.get('inventory', [])
        if '神罚豁免券' in inventory:
            inventory.remove('神罚豁免券')
            tier_update_payload = {'gacha_timestamps': [], 'inventory': inventory, 'gacha_punishment_tier': 0}
            update_user_assets_hybrid(user_id, tier_update_payload)
            await matcher.finish(MessageSegment.at(user_id) + " " + "就在年年即将发火时，你背包里的【神罚豁免券】突然化作一道金光，安抚了她的情绪！\n（她哼了一声，但你的小鱼干保住了，豁免券也消失了）")
            return

        if '一枚勿忘我' in inventory and random.random() < 0.5:
            tier_update_payload = {'gacha_timestamps': [], 'gacha_punishment_tier': 0}
            update_user_assets_hybrid(user_id, tier_update_payload)
            await matcher.finish(MessageSegment.at(user_id) + " " + "年年正准备发火没收你的小鱼干，目光却忽然落在了你带着的【一枚勿忘我】上。\n那微弱的光芒让她瞬间愣住了。“……笨蛋，以后不许再这样乱来了……”她垂下眼帘，声音变得很轻，惩罚的念头也随之消散。")
            return

        # 在触发惩罚的同时，设置冷静期
        ban_until_time = current_time + GACHA_BAN_DURATION
        
        # 随机决定我的恶作剧！
        roll = random.randint(1, 100)
        # 清空时间戳，设置冷静期结束时间，并标记惩罚等级
        tier_update_payload = {
            'gacha_timestamps': [], 
            'gacha_punishment_tier': 2,
            'gacha_ban_until': ban_until_time 
        }

        if roll <= 30: # A. 标准惩罚 (30%概率)
            # 1. 计算总资产和惩罚值 (惩罚率为15%)
            pocket_money = user.get('fish_count', 0)
            bank_savings = user.get('bank_savings', {}).get('balance', 0)
            total_assets = pocket_money + bank_savings
            penalty = max(1, int(total_assets * 0.15))

            # 2. 优先从口袋扣除
            confiscated_from_pocket = min(penalty, pocket_money)
            remaining_penalty = penalty - confiscated_from_pocket
            
            # 3. 再从银行扣除
            confiscated_from_bank = min(remaining_penalty, bank_savings)

            # 4. 计算最终剩余金额并更新到待提交载荷
            tier_update_payload['fish_count'] = pocket_money - confiscated_from_pocket
            # 确保 bank_savings 结构存在
            if 'bank_savings' not in tier_update_payload:
                tier_update_payload['bank_savings'] = user.get('bank_savings', {"balance": 0, "last_interest_date": '1970-01-01'})
            tier_update_payload['bank_savings']['balance'] = bank_savings - confiscated_from_bank
            
            # 5. 执行数据库更新
            update_user_assets_hybrid(user_id, tier_update_payload)
            
            # 6. 发送详细消息
            punishment_message = random.choice(gacha_punishment_lines)
            details = (
                f"\n\n【年年的惩戒】\n"
                f"总计被没收: {penalty} 条小鱼干\n"
                f" - 从口袋: {confiscated_from_pocket}\n"
                f" - 从银行: {confiscated_from_bank}\n"
                f"年年命令你和扭蛋机都冷静 {GACHA_BAN_DURATION // 3600} 小时！"
            )
            await matcher.finish(MessageSegment.at(user_id) + " " + punishment_message + details)
            return
        elif roll <= 80: # B. 机器卡壳 (50%概率)
            tier_update_payload['gacha_debuff'] = {"active": True, "type": "guaranteed_junk"}
            update_user_assets_hybrid(user_id, tier_update_payload)
            await matcher.finish(MessageSegment.at(user_id) + " 呜哇！你看你！机器被你摇卡壳了啦！我、我来帮你拍一拍...（年年手忙脚乱地一通乱拍，你听到扭蛋机里“哐当”一声，好像有什么奇怪的东西掉了进去...下次扭蛋似乎会出问题？）")
            return
        else: # C. 意外的惊喜 (20%概率)
            inventory.append("打折券") # 举例：奖励一张打折券
            tier_update_payload['inventory'] = inventory
            update_user_assets_hybrid(user_id, tier_update_payload)
            await matcher.finish(MessageSegment.at(user_id) + " 住手！不许再摇了！...呀！" + "（年年冲过来想抱住扭蛋机，结果脚下一滑，爪子里的一张【打折券】“啪”地掉进了投币口，变成了你的奖励！）" + "\n呜...我、我才不是想送给你呢！你、你捡到了就是你的了！不许还给我！")
            return

    # 阶段1检查：是不是有点烦了，该提醒一下了？
    elif recent_pulls >= PUNISHMENT_TIER_1_TRIGGER and user.get('gacha_punishment_tier', 0) < 1:
        await matcher.send(MessageSegment.at(user_id) + " 喂~！你摇得太快啦！扭蛋机被你晃得头都晕了，再这样...再这样我就要生气了哦！")
        tier_update_payload['gacha_punishment_tier'] = 1
    
    # 如果风平浪静，就重置我的情绪
    elif recent_pulls < PUNISHMENT_TIER_1_TRIGGER and user.get('gacha_punishment_tier', 0) != 0:
        tier_update_payload['gacha_punishment_tier'] = 0

    # 更新情绪状态，并记录本次操作的时间戳
    recent_timestamps.append(current_time)
    tier_update_payload['gacha_timestamps'] = recent_timestamps

    update_user_assets_hybrid(user_id, tier_update_payload)


    chant = args.extract_plain_text().strip() # 2. 从 args 中提取纯文本作为 chant

    
    # 1. 初始化本次扭蛋的实际花费
    # current_gacha_cost = GACHA_COST
    is_discounted = False
    # 使用新的动态成本计算
    current_gacha_cost = _calculate_gacha_cost(daily_gacha_count)

    # 奇迹的核心效果：扭蛋消耗 -10%
    if "奇迹的核心" in user.get('inventory', []):
        discount_amount = int(current_gacha_cost * 0.1)
        current_gacha_cost -= discount_amount
        # 为了让玩家感知到，发送一条提示
        await matcher.send("（【奇迹的核心】正在闪闪发光，扭蛋机似乎把你当成了唯一的主人，悄悄为你打了个折！）")

    favorability = user.get('favorability', 0)
    
    # 2. 根据好感度决定折扣触发概率
    discount_chance = 0
    if favorability >= 5000: # 永不分离的约定
        discount_chance = 0.4   # 最高享受40%概率触发半价
    elif favorability >= 1500: # 贴贴依赖/不再害怕的避风港
        discount_chance = 0.3
    elif favorability >= 800: # 划入领地
        discount_chance = 0.2
    elif favorability >= 300: # 勉强让你顺毛
        discount_chance = 0.1
    elif favorability >= 100: # 看在食物的份上
        discount_chance = 0.05
        
    # 3. 随机判断是否触发折扣
    if random.random() < discount_chance:
        is_discounted = True
        current_gacha_cost = current_gacha_cost // 2 # 半价

        # 4. 设计可爱的折扣文案
        discount_lines = [
            f"（年年看到是你，偷偷按下了扭蛋机侧面的一个隐藏按钮，屏幕上显示出了【半价】的字样！）哼...看在你对我这么好的份上，这次就给你打个折好了！",
            f"呜喵！是你呀！年年刚刚对扭蛋机说了你的好话，它决定这次只收你一半的钱哦！这、这是我们之间的秘密！",
            f"（年年红着脸，悄悄往投币口塞了一半的小鱼干）...不、不许告诉别人哦！这是...本小姐对你的特别优待！"
        ]
        # 发送折扣提示
        await matcher.send(random.choice(discount_lines))

   # 检查小鱼干并加入新的提示文本
    if user['fish_count'] < current_gacha_cost:
        # 如果是因为成本增加导致小鱼干不足，给出特殊提示
        if current_gacha_cost > GACHA_COST and not is_discounted:
            await matcher.finish(f"呜喵！你今天抽了好多次，扭蛋机都开始发烫了，需要更多的小鱼干（{current_gacha_cost}条）来润滑一下才能继续转动哦！你的小鱼干不够啦！")
        else:
            await matcher.finish(f"你的小鱼干不够哦，扭一次需要 {current_gacha_cost} 条呢！")

    # 【命运锁定检查】
    locked_prediction = user.get('gacha_prediction')
    if locked_prediction:
        await matcher.send("你将小鱼干投进扭蛋机，感觉它发出了与平时不同的、沉稳的嗡鸣声...似乎早已为你准备好了什么。")
        await asyncio.sleep(2)

# 动态概率计算 (传入玄学咒语)
    current_weights = calculate_gacha_weights(user, bot_state, chant, str(event.group_id))
    if chant == METAPHYSICS_CHANT:
        try:
            await matcher.send("（你虔诚地念出了咒语，感觉扭蛋机似乎发出了微弱的回应...）")
        except Exception as e:
            # 发送咒语提示超时时记录异常，继续扭蛋流程。
            print(f"[扭蛋提示] 玄学咒语前置消息发送超时或失败，已忽略，保证后续流程执行: {e}")

    
    # Buff消耗处理：四叶草护身符
    active_buffs = user.get('active_buffs', [])
    # 锁定结果不消耗只影响抽奖概率的增益。
    if not locked_prediction:
        clover_buff_index = -1
        for i, buff in enumerate(active_buffs):
            if isinstance(buff, dict) and buff.get("name") == "四叶草护身符":
                clover_buff_index = i
                break

        if clover_buff_index != -1:
            active_buffs[clover_buff_index]['uses'] -= 1
            if active_buffs[clover_buff_index]['uses'] <= 0:
                active_buffs.pop(clover_buff_index)
                await matcher.send("（你感到【四叶草护身符】的力量耗尽，消失了。）")
            else:
                await matcher.send(f"（【四叶草护身符】正在生效！剩余次数：{active_buffs[clover_buff_index]['uses']}）")

        # Buff: 琉璃星光糖 (消耗性)
        starlight_candy_buff_index = -1
        for i, buff in enumerate(active_buffs):
            if isinstance(buff, dict) and buff.get("name") == "琉璃星光糖":
                starlight_candy_buff_index = i
                break

        if starlight_candy_buff_index != -1:
            # 1. 应用Buff效果：移除垃圾
            for i in range(len(prizes)):
                if prize_types[i] == "junk":
                    current_weights[i] = 0
        
            # 2. 消耗Buff并发送提示
            active_buffs[starlight_candy_buff_index]['uses'] -= 1
            if active_buffs[starlight_candy_buff_index]['uses'] <= 0:
                active_buffs.pop(starlight_candy_buff_index)
                await matcher.send("（【琉璃星光糖】甜甜的效力消失了，感觉运气又恢复了原样。）")
            else:
                await matcher.send(f"（【琉璃星光糖】正在生效，垃圾退散！剩余次数：{active_buffs[starlight_candy_buff_index]['uses']}）")

        # Buff消耗处理：猫爪在上符
        talisman_buff_index = -1
        for i, buff in enumerate(active_buffs):
            if isinstance(buff, dict) and buff.get("name") == NEW_GACHA_ITEM:
                talisman_buff_index = i
                break

        if talisman_buff_index != -1:
            active_buffs[talisman_buff_index]['uses'] -= 1
            if active_buffs[talisman_buff_index]['uses'] <= 0:
                active_buffs.pop(talisman_buff_index)
                await matcher.send(f"（【{NEW_GACHA_ITEM}】的魔力消散了。）")
            else:
                await matcher.send(f"（【{NEW_GACHA_ITEM}】正在生效！剩余次数：{active_buffs[talisman_buff_index]['uses']}）")

        wrench_buff_index = -1
        for i, buff in enumerate(active_buffs):
            if isinstance(buff, dict) and buff.get("name") == "扭蛋机改造":
                wrench_buff_index = i
                break

        if wrench_buff_index != -1:
            wrench_buff = active_buffs[wrench_buff_index]
            wrench_buff['uses'] -= 1
            shield_rarity = wrench_buff.get("shield_rarity")
            shield_type = wrench_buff.get("shield_type")

            shield_type_alias = PRIZE_TYPE_ALIASES.get(shield_type, shield_type) # 安全获取，如果找不到别名则显示原文

            if wrench_buff['uses'] <= 0:
                active_buffs.pop(wrench_buff_index)
                await matcher.send("（【扭蛋机改造】的效果已结束，扳手的魔力消散了。）")
            else:
                await matcher.send(f"（【扭蛋机改造】正在生效！[屏蔽: {shield_rarity}级-{shield_type_alias}] 剩余次数：{wrench_buff['uses']}）")

        # Buff消耗处理：幸运星屑
        stardust_buff_index = -1
        for i, buff in enumerate(active_buffs):
            if isinstance(buff, dict) and buff.get("name") == "幸运星屑":
                stardust_buff_index = i
                break
            
        if stardust_buff_index != -1:
            # 这是一个一次性Buff，直接移除
            active_buffs.pop(stardust_buff_index)
            await matcher.send("（你感觉身上的星光消失了，【幸运星屑】的力量已经耗尽。）")

    # 统一更新载荷
    # 预扣费，增加碎片，更新可能已消耗的Buff
    consume_item("小鱼干", current_gacha_cost) 

# 扭蛋机抽成
    commission = max(1, int(current_gacha_cost * 0.05))
    # 结束

    update_data = {
        'fish_count': user['fish_count'] - current_gacha_cost,
        'gacha_shards': user.get('gacha_shards', 0) + 1,
        'active_buffs': active_buffs
    }
    if locked_prediction:
        update_data['gacha_prediction'] = None


    # 扭蛋机充能与升级逻辑
    gacha_state = get_gacha_state()
    gacha_state['energy'] += 1

    # 检查是否达成升级目标
    if gacha_state['energy'] >= GACHA_UPGRADE_ENERGY_TARGET:
        gacha_state['energy'] = 0 # 重置能量
        end_time = datetime.datetime.now() + datetime.timedelta(hours=GACHA_UPGRADE_DURATION_HOURS)
        gacha_state['upgrade_info'] = {"active": True, "end_time": end_time}
        
        upgrade_broadcast = (
            f"🎉🎉🎉全群广播：扭蛋机能量爆满！🎉🎉🎉\n"
            f"感谢各位的努力，扭蛋机已进入【强化模式】！\n"
            f"在接下来的 {GACHA_UPGRADE_DURATION_HOURS} 小时内，所有成员扭蛋时：\n"
            f"✨ SR及以上稀有度物品的出现概率提升10%！✨\n"
            f"快抓住机会，一发入魂吧！"
        )
        # 异步发送广播，避免阻塞
        asyncio.create_task(bot.send_group_msg(group_id=event.group_id, message=upgrade_broadcast))
    
    # 机器能量与本次玩家结算在末尾统一提交。

    # 转运符逻辑
    base_inventory = list(user.get('inventory', []))
    inventory = list(base_inventory) 
    if locked_prediction:
        prize_name = locked_prediction["name"]
        prize_type = locked_prediction["type"]
        prize_value = locked_prediction["value"]
        rarity = locked_prediction["rarity"]
        description = locked_prediction["description"]
    else:
        use_talisman = False
        if '转运符' in inventory:
            use_talisman = True
            inventory.remove('转运符') # 从背包中消耗
            consume_item("转运符", 1) # 记录消耗。
            update_data['inventory'] = inventory # 将消耗后的背包更新到待写入数据中
            await matcher.send("（你背包里的【转运符】突然化作一道暖流，注入了扭蛋机中，你感觉命运的齿轮开始转动！）")
    
        # 根据是否使用转运符，决定抽奖方式
        if use_talisman:
            # 如果使用了转运符，则在必定非R的奖池中抽取
            non_r_pool_indices = [i for i, r in enumerate(prize_rarity) if r in ["SR", "SSR", "UR"]]
            non_r_weights = [current_weights[i] for i in non_r_pool_indices]
        
            # 从“非R奖池”的索引中抽一个
            chosen_index = random.choices(non_r_pool_indices, weights=non_r_weights, k=1)[0]
        else:
            # 否则，正常抽奖
            chosen_index = random.choices(range(len(prizes)), weights=current_weights, k=1)[0]

        # 使用动态权重进行抽奖
        prize_name = prizes[chosen_index]
        prize_type = prize_types[chosen_index]
        prize_value = prize_values[chosen_index]
        rarity = prize_rarity[chosen_index]
        description = prize_descriptions[chosen_index] # 获取描述

        # 【“命运的丝线”效果应用】
    if rarity in ["R", "JUNK"]:
        # 检查是否有命运的丝线Buff
        fate_thread_buff_index = -1
        for i, buff in enumerate(active_buffs):
            if isinstance(buff, dict) and buff.get("name") == "命运的丝线":
                fate_thread_buff_index = i
                break
        
        if fate_thread_buff_index != -1:
            await matcher.send("（你指尖的【命运的丝线】突然绷紧，将那颗灰暗的扭蛋弹回了机器中！命运的齿轮开始逆转！）")
            await asyncio.sleep(1.5)

            # 消耗Buff
            active_buffs.pop(fate_thread_buff_index)
            consume_item("命运的丝线", 1) # 道具消耗已在使用时记录，此处只应用效果。
            update_data['active_buffs'] = active_buffs

            await grant_achievement(bot, event, user_id, "退货！这垃圾本猫不要！")

            # 重新抽奖，但这次要排除所有R级物品
            non_r_indices = [i for i, r in enumerate(prize_rarity) if r in ["SR", "SSR", "UR"]]
            if non_r_indices:
                non_r_weights = [current_weights[i] for i in non_r_indices]
                # 执行重抽
                chosen_index = random.choices(non_r_indices, weights=non_r_weights, k=1)[0]
                
                # 更新所有奖品信息
                prize_name = prizes[chosen_index]
                prize_type = prize_types[chosen_index]
                prize_value = prize_values[chosen_index]
                rarity = prize_rarity[chosen_index]
                description = prize_descriptions[chosen_index]

    discovery_text = ""
    promise_fragments = ["珊瑚梦境碎片·壹", "珊瑚梦境碎片·贰", "珊瑚梦境碎片·叁", "珊瑚梦境碎片·肆"]
    lullaby_fragments = ["摇篮曲的残缺乐谱", "一个褪色的发条玩具", "一滴凝固的星泪", "一段无声的旋律"]
    # 检查抽中的奖品是否是碎片之一
    if prize_value in promise_fragments:
        # 检查玩家是否是第一次发现这个任务
        if not user.get('discovered_promise_quest', False):
            update_data['discovered_promise_quest'] = True # 在待更新数据中设置标志位
            discovery_text = (
                "\n\n“咦？这是……” 当你拿出【" + str(prize_value) + "】时，年年的动作瞬间凝固了。\n"
                "她的小心脏没来由地一抽，一丝迷茫和悲伤浮上心头，连她自己都未曾察觉。\n"
                "“……好奇怪，看到这个，我怎么…有点想哭……”她揉了揉眼睛，困惑地看着扭蛋机，"
                "“这台机器，有时候就是会‘变’出一些让我感觉很奇怪的东西……就好像，它把我的梦给装进去了……”\n\n"
                "她回过神，小声对你说：“我感觉，它似乎想告诉我什么。也许…当你集齐所有看起来相似的碎片时，就会发生些什么……”"
            )

    elif prize_value in lullaby_fragments:
        if not user.get('discovered_lullaby_quest', False):
            update_data['discovered_lullaby_quest'] = True
            discovery_text = (
                "\n\n“这个东西…好奇怪…” 当你拿出【" + str(prize_value) + "】时，年年没有像往常一样扑上来，只是歪着头，侧耳倾听着什么。\n"
                "她蓝色的眼眸里流露出一丝迷茫，小声地、像在梦呓般对你说：\n"
                "“……我好像…听到了歌声…一个很温柔、很温柔的声音…在哄我睡觉…”\n"
                "她回过神，用力摇了摇头，眼中带着一丝请求：“这台扭蛋机…它是不是把我的梦偷出来给你了？拜托你…如果再看到这样的东西，一定要帮我找回来！我想…我想把那首歌听完…”"
            )

    # 检查成就。
    total_pulls = user.get('total_gacha_pulls', 0) + 1
    update_data['total_gacha_pulls'] = total_pulls

    if rarity in ["SR", "SSR", "UR"]:
        update_data['gacha_miss_streak'] = 0 # 中奖，重置非酋计数
        if rarity == "SSR" and total_pulls <= 10:
            await grant_achievement(bot, event, user_id, "一发入魂")
    else: # R级
        new_miss_streak = user.get('gacha_miss_streak', 0) + 1
        update_data['gacha_miss_streak'] = new_miss_streak
        if new_miss_streak == 30:
            if await grant_achievement(bot, event, user_id, "非酋之王"):
                inventory.append("转运符") # 获得成就，发放奖励
                await matcher.send("（一张【转运符】悄悄塞进了你的背包，祝你好运！）")
                update_data['gacha_miss_streak'] = 0 # 重置计数

    rarity_effect = ""
    if rarity == "SR": rarity_effect = "紫光一闪！"
    elif rarity == "SSR": rarity_effect = "金光四射！"
    elif rarity == "UR": rarity_effect = "🌈彩虹光芒！！！"
    
    rarity_map = {"JUNK": "JUNK 🗑️", "R": "R ⚪️", "SR": "SR 🟣", "SSR": "SSR 🟡", "UR": "UR 🌈"}
    display_rarity = rarity_map.get(rarity, rarity) 

    base_response = f"{rarity_effect} 你打开了扭蛋，发现里面是...\n【{prize_name}】({display_rarity})！"
    base_response += f"\n“{description}”" 
    if locked_prediction:
        base_response = f"命运的判决已下！你打开了扭蛋，发现里面正是...\n【{prize_name}】({rarity})！\n“{description}”"
    extra_response = ""
    
    # 在计算收益前，先把预扣费应用到 update_data 中，以防重复扣减
    current_fish_count = update_data['fish_count']

    # 优先处理具有专属规则的奖品。
    if prize_value == "年年的金色呆毛":
        if prize_value not in inventory:
            inventory.append(prize_value)
            produce_item(prize_value, 1) # 记录产出。
            update_data['inventory'] = inventory
            extra_response = (
                f"\n\n奇迹发生了！！！\n"
                f"一道无法直视的圣光从扭蛋的缝隙中爆发，整个扭蛋机都在剧烈地震动！\n"
                f"这绝对是无价之宝，拥有它的人，仿佛拥有了整个猫咪宇宙的宠爱！"
            )
            try:
                 member_info = await bot.get_group_member_info(group_id=event.group_id, user_id=event.user_id)
                 user_nickname = member_info.get('card') or member_info.get('nickname') or str(event.user_id)
                 broadcast_msg = (
                     f"🎉🎉🎉全群注意！发生奇迹了喵！\n"
                     f"本猫娘的呆毛...竟然被【{user_nickname}】这个家伙抽中了？！！\n"
                     f"这可是承载了本猫娘的神力、在极渺茫概率下才会出现的无上至宝！\n"
                     f"哼...算你运气好！你们这些凡人，还不快来瞻仰一下这位...嗯...运气好到爆的铲屎官！"
                 )
                 await bot.send_group_msg(group_id=event.group_id, message=broadcast_msg)
            except Exception as e:
                 print(f"广播失败，错误: {e}")
        else:
            # 重复获得UR，转换为5000小鱼干
            conversion_amount = 5000
            update_data['fish_count'] += conversion_amount
            produce_item("小鱼干", conversion_amount) # 记录产出。
            extra_response = f"\n你已经有【{prize_name}】了，它自动转换成了 {conversion_amount} 条小鱼干！"

    elif prize_value == "奇迹的核心":
        # 检查玩家是否已拥有（防止一次十连抽获得两个等极端情况）
        if prize_value not in inventory:
            # 调用扭蛋结果处理函数。
            uniqueness_text = await _handle_miracle_core_acquisition(bot, user_id, event.group_id)
    
            # 将核心加入背包
            inventory.append(prize_value)
            produce_item(prize_value, 1)
            update_data['inventory'] = inventory

            await grant_achievement(bot, event, user_id, "连铁疙瘩都偏心你")
    
            extra_response = (
                f"\n\n一个扭蛋从机体深处缓缓滚出，它没有耀眼的光芒，却让你感受到了整个扭蛋机的心跳。\n"
                f"你打开了它，里面是——【奇迹的核心】！它将视你为唯一的主人，为你展现其真正的慷慨！"
                f"{uniqueness_text}" # 拼接特殊事件文本
            )
            # 同样为其添加全服广播
            try:
                 member_info = await bot.get_group_member_info(group_id=event.group_id, user_id=event.user_id)
                 user_nickname = member_info.get('card') or member_info.get('nickname') or str(event.user_id)
                 broadcast_msg = (
                     f"🎉🎉🎉全群见证！一个全新的奇迹诞生了！\n"
                     f"扭蛋机的心脏——【奇迹的核心】选择了它的新主人：【{user_nickname}】！\n"
                     f"旧的时代已经落幕，新的天选之人已然加冕！让我们恭喜他/她！"
                 )
                 await bot.send_group_msg(group_id=event.group_id, message=broadcast_msg)
            except Exception as e:
                 print(f"广播“奇迹的核心”获得者失败，错误: {e}")
        else:
            # 如果背包里已经有了，说明是本次抽奖中重复获得，将其转换为大量小鱼干
            conversion_amount = 7500 # UR的重复转换奖励应该更高
            update_data['fish_count'] += conversion_amount
            produce_item("小鱼干", conversion_amount)
            extra_response = f"\n你已经拥有【奇迹的核心】了，它自动转换成了 {conversion_amount} 条小鱼干！"
    
    elif prize_type == "special_item": # 其次处理其他特殊物品 (如相机, 海螺)
        if prize_value not in inventory:
            inventory.append(prize_value)
            produce_item(prize_value, 1) 
            update_data['inventory'] = inventory
            extra_response = f"\n这是一个非常特别的奖励！【{prize_name}】已放入你的背包！"
        else:
            if rarity == "UR":
                conversion_amount = 5000
                extra_response = f"\n（年年心疼地捂住小钱包：“你这家伙是什么运气！又抽到了【{prize_name}】？哼，既然你有了，那我就用 {conversion_amount} 条小鱼干跟你换掉好了！不许嫌少！”）"
            else:
                # 默认重复获得SSR等特殊物品，保持250小鱼干
                conversion_amount = 250
                extra_response = f"\n你已经有【{prize_name}】了，它自动转换成了 {conversion_amount} 条小鱼干！"
                
            update_data['fish_count'] += conversion_amount
            produce_item("小鱼干", conversion_amount)

    elif prize_type == "wish_list": 
        wish_item, wish_text = random.choice(list(NIANNIAN_WISH_LIST.items()))
        extra_response = (
            f"\n\n你捡起扭蛋，发现里面不是奖品，而是一张被小心翼翼叠起来的纸条，上面用猫爪印着歪歪扭扭的字：\n"
            f"“{wish_text}”\n\n"
            f"（看来这是年年的愿望清单...或许是她故意扔到扭蛋机里的？）"
        )
        update_data['fish_count'] = current_fish_count + 1
        produce_item("小鱼干", 1) # 记录产出。
        extra_response += "\n（纸条下面还压着1条小鱼干，就当是跑腿费吧...）"


    elif prize_type == "buff_item": # 发放增益道具。
        inventory.append(prize_value)
        produce_item(prize_value, 1) # 记录产出。
        update_data['inventory'] = inventory
        extra_response = f"\n你获得了一个神奇的道具【{prize_name}】！快去背包里看看怎么使用吧！"

    elif prize_type == "currency":
        fish_gain = prize_value
        if "丰饶之角的回响" in inventory:
            bonus = int(fish_gain * 0.15)
            fish_gain += bonus
            extra_response = f"\n（【丰饶之角的回响】使你的小鱼干额外增加了 {bonus} 条！）"
        if "奇迹的核心" in inventory:
            fish_gain *= 2
            if extra_response:
                extra_response += "\n（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
            else:
                extra_response = "\n（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
                
        update_data['fish_count'] += fish_gain
        produce_item("小鱼干", fish_gain) # 记录产出。
        extra_response = f"\n你获得了 {fish_gain} 条小鱼干！" + extra_response
        
    elif prize_type == "item":
        # 优先判断是否为可重复获得的永久道具
        if prize_value in ["专业钓鱼竿", "寻宝鱼线"] and prize_value in inventory:
            conversion_amount = 250
            if "丰饶之角的回响" in inventory:
                bonus = int(conversion_amount * 0.15)
                conversion_amount += bonus
                extra_response = f"\n（【丰饶之角的回响】使你的小鱼干额外增加了 {bonus} 条！）"
            if "奇迹的核心" in inventory:
                conversion_amount *= 2
                if extra_response:
                    extra_response += "\n（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
                else:
                    extra_response = "\n（【奇迹的核心】呼应着你的心跳，将这份收获奇迹般地增幅了！）"
            
            update_data['fish_count'] += conversion_amount
            produce_item("小鱼干", conversion_amount) # 记录产出。
            extra_response = f"\n你已经拥有【{prize_value}】了，它自动转换成了 {conversion_amount} 条小鱼干！" + extra_response
        else:
            # 其他普通物品照常处理
            inventory.append(prize_value)
            produce_item(prize_value, 1) # 记录产出。
            update_data['inventory'] = inventory
            extra_response = f"\n【{prize_value}】已放入你的背包！"
        
    else: # 其他奖品
        inventory.append(prize_value) 
        produce_item(prize_value, 1) 
        update_data['inventory'] = inventory 
        update_data['fish_count'] += 1
        produce_item("小鱼干", 1) 
        extra_response = f"\n{prize_value}\n（你发现奖品下面还压着1条小鱼干，就当是安慰奖吧...）"

    # 1. 检查玩家背包中是否有“命运的硬币”
    if "命运的硬币" in inventory:
        # 2. 在用户数据中设置一个有时效的临时标记
        update_data['gacha_reroll_token'] = {
            "junk_item": prize_value, # 记录是哪个垃圾触发的
            "timestamp": time.time()
        }
        # 3. 在回复中追加提示
        extra_response += "\n\n✨你手中的【命运的硬币】突然开始发烫，似乎在渴望着这件“垃圾”！\n在【60秒】内使用「/逆转命运」，进行一场豪赌吧！✨"

        # "垃圾王" 成就检查
        new_junk_count = user.get('gacha_junk_count', 0) + 1
        update_data['gacha_junk_count'] = new_junk_count
        if new_junk_count == 100:
            await grant_achievement(bot, event, user_id, "垃圾王")

    # 扭蛋次数成就检查与奖励
    pull_reward_text = ""
    if total_pulls == 10:
        if await grant_achievement(bot, event, user_id, "扭蛋新人"):
            pull_reward_text = "\n\n（年年注意到你好像对扭蛋很感兴趣，悄悄往你口袋里塞了2个【扭蛋碎片】。）"
            update_data['gacha_shards'] = update_data.get('gacha_shards', 0) + 2
    elif total_pulls == 50:
        if await grant_achievement(bot, event, user_id, "扭蛋常客"):
            pull_reward_text = "\n\n（“你这家伙，已经有点上头了嘛！”年年拍了拍你的肩膀，笑着送了你一张【打折券】。）"
            inventory.append("打折券")
    elif total_pulls == 200:
        if await grant_achievement(bot, event, user_id, "扭蛋收藏家"):
            pull_reward_text = "\n\n（“你...你居然抽了这么多次！”年年被你的毅力震惊了，决定奖励你一张【神罚豁免券】，以备不时之需。）"
            inventory.append("神罚豁免券")
    elif total_pulls == 500:
        if await grant_achievement(bot, event, user_id, "扭蛋赌徒"):
            pull_reward_text = "\n\n（年年看你的眼神变得复杂起来，“你对扭蛋的执念...我感受到了。”她觉得你是个可敬的对手，决定奖励你一枚【四叶草护身符】。）"
            inventory.append("四叶草护身符")
    elif total_pulls == 1000:
        if await grant_achievement(bot, event, user_id, "扭蛋机之主"):
            pull_reward_text = "\n\n（“这台机器...干脆送给你好了！”年年郑重地将一枚刻有你名字的【扭蛋机所有权证书】(纪念品)交给你，并额外赠送了你1000小鱼干作为启动资金！）"
            inventory.append("扭蛋机所有权证书")
            # fish_count 已预扣费用，直接加上奖励数量
            update_data['fish_count'] += 1000

    # 将可能被成就奖励更新过的 inventory 同步到 update_data
    update_data['inventory'] = inventory
    
    # 5. 统一写入数据库
    update_data['inventory'] = inventory 
    update_data['gacha_timestamps'] = recent_timestamps 
    # 更新每日扭蛋计数和日期
    update_data['daily_gacha_count'] = daily_gacha_count + 1
    update_data['last_gacha_date'] = today_str

    commit_gacha_operation(
        user_id, update_data, commission, gacha_state,
        user['fish_count'], base_inventory,
        expected_prediction=locked_prediction,
    )
    
    # 6. 组合并发送最终回复
    final_response = base_response + extra_response+ discovery_text
    summary_text = f"\n你现在还有 {update_data['fish_count']} 条小鱼干和 {update_data['gacha_shards']} 个扭蛋碎片。"
    if is_discounted:
        summary_text += f"（年年很爱你，本次享受了半价优惠！)"

    # 从 update_data 中读取最终数据，确保信息一致
    await matcher.finish(MessageSegment.at(user_id) + "\n" + final_response + summary_text)


ten_gacha_matcher = on_command("十连扭蛋", aliases={"十连抽"}, priority=5, block=True)

@ten_gacha_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    get_or_create_user(user_id)
    user = get_user_by_id(user_id)

    # 工匠的灵感绘图 Buff 检查与处理
    active_buffs = user.get('active_buffs', [])
    artisan_buff_to_consume = {"name": "工匠的灵感绘图", "type": "one-time-crafting-material-guarantee"}
    if artisan_buff_to_consume in active_buffs:
        today_str = str(datetime.date.today())
        daily_gacha_count = user.get('daily_gacha_count', 0)
        if user.get('last_gacha_date') != today_str:
            daily_gacha_count = 0
            
        cost_for_ten = sum(_calculate_gacha_cost(daily_gacha_count + i) for i in range(10))
        if user['fish_count'] < cost_for_ten:
            await matcher.finish(f"你感受到了澎湃的创造力，但发现启动这次特殊的扭蛋需要 {cost_for_ten} 条小鱼干，你的数量还不够啦！【绘图】没有被消耗。")
            return
            
        active_buffs.remove(artisan_buff_to_consume)
        consume_item("工匠的灵感绘图", 1)

        await matcher.send(f"你使用了【工匠的灵感绘图】！扭蛋机发出了不同的轰鸣声，无数材料的幻影在你眼前闪过...（消耗{cost_for_ten}条小鱼干）")
        await asyncio.sleep(2)
        
        # 从扭蛋合成材料列表中抽取奖励。
        results_list = random.choices(GACHA_CRAFTING_MATERIALS, k=10)
        results_counter = Counter(results_list)

        inventory = user.get('inventory', [])
        inventory.extend(results_list)
        for item_name, count in results_counter.items():
            produce_item(item_name, count)
        
        timestamps = user.get('gacha_timestamps', [])
        current_time = time.time()
        recent_timestamps = [t for t in timestamps if current_time - t < PUNISHMENT_WINDOW]
        for _ in range(4):
            recent_timestamps.append(current_time)
            
        update_user_assets_hybrid(user_id, {
            'fish_count': user['fish_count'] - cost_for_ten,
            'inventory': inventory,
            'active_buffs': active_buffs,
            'gacha_shards': user.get('gacha_shards', 0) + 10,
            'total_gacha_pulls': user.get('total_gacha_pulls', 0) + 10,
            'gacha_timestamps': recent_timestamps,
            'daily_gacha_count': daily_gacha_count + 10,
            'last_gacha_date': today_str
        })

        response_text = "✨叮叮当当！工匠之魂回应了你，你获得了以下材料：✨\n--------------------\n"
        # 为了美观，按稀有度顺序展示
        rarity_order = {"SSR": 0, "SR": 1, "R": 2}
        # 临时的稀有度映射，仅用于排序
        temp_rarity_map = {
             "决斗幸运符": "SR"
        }
        sorted_results = sorted(results_counter.items(), key=lambda item: rarity_order.get(temp_rarity_map.get(item[0], "R"), 99))
        for item_name, count in sorted_results:
            response_text += f"【{item_name}】x {count}\n"
        response_text += "--------------------\n（所有材料已全部放入背包！）"

        final_user_data = get_user_by_id(user_id)
        summary_text = f"\n你现在还有 {final_user_data.get('fish_count', 0)} 条小鱼干和 {final_user_data.get('gacha_shards', 0)} 个扭蛋碎片。"
        
        await matcher.finish(MessageSegment.at(user_id) + "\n" + response_text + summary_text)
        return


    # 每日限制检查与计数器重置
    today_str = str(datetime.date.today())
    daily_gacha_count = user.get('daily_gacha_count', 0)

    if user.get('last_gacha_date') != today_str:
        daily_gacha_count = 0
        update_user_assets_hybrid(user_id, {
            'daily_gacha_count': 0, 'last_gacha_date': today_str,
            'ten_pull_ssr_miss_count': 0, 'ten_pull_pity_date': today_str,
        })

    pity_limit = get_group_blessing_effect(
        str(event.group_id), "gacha_ten_pull_pity_limit", None
    )
    pity_miss_count = int(user.get('ten_pull_ssr_miss_count', 0))
    if user.get('ten_pull_pity_date') != today_str:
        pity_miss_count = 0
    blessing_ssr_index = (
        random.randrange(10)
        if pity_limit is not None and pity_miss_count >= int(pity_limit)
        else -1
    )

    if daily_gacha_count + 10 > DAILY_GACHA_LIMIT:
        remaining_pulls = DAILY_GACHA_LIMIT - daily_gacha_count
        await matcher.finish(MessageSegment.at(user_id) + f" 呜哇！你今天已经扭了好多好多次了，再来十次的话，扭蛋机就要过热抗议啦！今天还剩下 {remaining_pulls} 次机会，不够十连了哦，要不……试试单抽？")
        return

    current_time = time.time()
    
    # 阶段3检查：是不是正在生气，要求冷静？
    if user.get('gacha_ban_until', 0) > current_time:
        time_left = int(user['gacha_ban_until'] - current_time)
        await matcher.finish(MessageSegment.at(user_id) + f" 不行！我还在生气呢！说了让你冷静一下，扭蛋机还要再休息 {time_left} 秒才能给你玩！哼！")
        return

    # 阶段2特殊情况检查：机器是不是被动过手脚了？
    if user.get('gacha_debuff', {}).get('active'):
        await matcher.finish(MessageSegment.at(user_id) + " 扭蛋机好像被年年动过手脚，正卡着呢...现在进行十连抽可能会出大问题！还是先用「/扭蛋」指令把它弄好吧！")
        return

    timestamps = user.get('gacha_timestamps', [])
    recent_timestamps = [t for t in timestamps if current_time - t < PUNISHMENT_WINDOW]
    recent_pulls = len(recent_timestamps)
    

    tier_update_payload = {}

    # 阶段2检查：是不是捣蛋得太过火，该受点教训了？
    if recent_pulls >= PUNISHMENT_TIER_2_TRIGGER:
        inventory = user.get('inventory', [])
        if '神罚豁免券' in inventory:
            inventory.remove('神罚豁免券')
            # 这里清空时间戳，让用户可以继续十连
            tier_update_payload = {'gacha_timestamps': [], 'inventory': inventory, 'gacha_punishment_tier': 0}
            update_user_assets_hybrid(user_id, tier_update_payload)
            await matcher.send(MessageSegment.at(user_id) + " " + "就在年年即将发火时，你背包里的【神罚豁免券】突然化作一道金光，安抚了她的情绪！\n（她哼了一声，但你的小鱼干保住了，豁免券也消失了。危机解除，可以继续抽啦！）")
            recent_timestamps = []
        elif '一枚勿忘我' in inventory and random.random() < 0.5:
            tier_update_payload = {'gacha_timestamps': [], 'gacha_punishment_tier': 0}
            update_user_assets_hybrid(user_id, tier_update_payload)
            await matcher.send(MessageSegment.at(user_id) + " " + "年年正准备发火，目光却忽然落在了你带着的【一枚勿忘我】上。\n那微弱的光芒让她瞬间愣住了。“……笨蛋，这可是最后一次原谅你了哦……”危机解除，你可以继续抽啦！")
            recent_timestamps = []

        else:
            ban_until_time = current_time + GACHA_BAN_DURATION
            
            roll = random.randint(1, 100)
            # 清空时间戳，设置冷静期结束时间，并标记惩罚等级
            tier_update_payload = {
                'gacha_timestamps': [], 
                'gacha_punishment_tier': 2,
                'gacha_ban_until': ban_until_time
            }

            if roll <= 30: # A. 标准惩罚 (30%概率)
                # 1. 计算总资产和惩罚值 (惩罚率为15%)
                pocket_money = user.get('fish_count', 0)
                bank_savings = user.get('bank_savings', {}).get('balance', 0)
                total_assets = pocket_money + bank_savings
                penalty = max(1, int(total_assets * 0.15))

                # 2. 优先从口袋扣除
                confiscated_from_pocket = min(penalty, pocket_money)
                remaining_penalty = penalty - confiscated_from_pocket
                
                # 3. 再从银行扣除
                confiscated_from_bank = min(remaining_penalty, bank_savings)

                # 4. 计算最终剩余金额并更新到待提交载荷
                tier_update_payload['fish_count'] = pocket_money - confiscated_from_pocket
                if 'bank_savings' not in tier_update_payload:
                    tier_update_payload['bank_savings'] = user.get('bank_savings', {"balance": 0, "last_interest_date": '1970-01-01'})
                tier_update_payload['bank_savings']['balance'] = bank_savings - confiscated_from_bank
                
                # 5. 执行数据库更新
                update_user_assets_hybrid(user_id, tier_update_payload)
                
                # 6. 发送详细消息
                punishment_message = random.choice(gacha_punishment_lines)
                details = (
                    f"\n\n【年年的惩戒】\n"
                    f"总计被没收: {penalty} 条小鱼干\n"
                    f" - 从口袋: {confiscated_from_pocket}\n"
                    f" - 从银行: {confiscated_from_bank}\n"
                    f"年年命令你和扭蛋机都冷静 {GACHA_BAN_DURATION // 3600} 小时！"
                )
                await matcher.finish(MessageSegment.at(user_id) + " " + punishment_message + details)
                return # 直接结束，不进行十连
            elif roll <= 80: # B. 机器卡壳 (50%概率)
                tier_update_payload['gacha_debuff'] = {"active": True, "type": "guaranteed_junk"}
                update_user_assets_hybrid(user_id, tier_update_payload)
                await matcher.finish(MessageSegment.at(user_id) + " 呜哇！你看你！机器被你摇卡壳了啦！我、我来帮你拍一拍...（年年手忙脚乱地一通乱拍，你听到扭蛋机里“哐当”一声，好像有什么奇怪的东西掉了进去...下次扭蛋似乎会出问题？）")
                return # 直接结束
            else: # C. 意外的惊喜 (20%概率)
                inventory.append("打折券")
                tier_update_payload['inventory'] = inventory
                update_user_assets_hybrid(user_id, tier_update_payload)
                await matcher.finish(MessageSegment.at(user_id) + " 住手！不许再摇了！...呀！" + "（年年冲过来想抱住扭蛋机，结果脚下一滑，爪子里的一张【打折券】“啪”地掉进了投币口，变成了你的奖励！）" + "\n呜...我、我才不是想送给你呢！你、你捡到了就是你的了！不许还给我！")
                return # 直接结束


    # 阶段1检查：是不是有点烦了，该提醒一下了？
    elif recent_pulls >= PUNISHMENT_TIER_1_TRIGGER and user.get('gacha_punishment_tier', 0) < 1:
        await matcher.send(MessageSegment.at(user_id) + " 呜喵！一次性投这么多小鱼干，你慢一点啦！机器都开始发热了！")
        tier_update_payload['gacha_punishment_tier'] = 1
        update_user_assets_hybrid(user_id, tier_update_payload)
    # 如果风平浪静，就重置我的情绪
    elif recent_pulls < PUNISHMENT_TIER_1_TRIGGER and user.get('gacha_punishment_tier', 0) != 0:
        tier_update_payload['gacha_punishment_tier'] = 0
        update_user_assets_hybrid(user_id, tier_update_payload)


    # 使用新的动态成本计算
    cost_for_ten = sum(_calculate_gacha_cost(daily_gacha_count + i) for i in range(10))

    if "奇迹的核心" in user.get('inventory', []):
        discount_amount = int(cost_for_ten * 0.1)
        cost_for_ten -= discount_amount
        # 为了让玩家感知到，发送一条提示
        await matcher.send("（【奇迹的核心】正在闪闪发光，扭蛋机似乎把你当成了唯一的主人，悄悄为你打了个折！）")


    if user['fish_count'] < cost_for_ten:
        await matcher.finish(f"年年帮你仔细算了一下，这“嘎查嘎查”的十连响，总共需要 {cost_for_ten} 条小鱼干才能启动哦！你的数量还不够啦！")

    # 在检查完费用后，立刻记录消耗
    consume_item("小鱼干", cost_for_ten) 

# 十连扭蛋抽成
    commission = max(1, int(cost_for_ten * 0.05))


    # 幸运四叶草饼干 Buff 检查与消耗
    clover_biscuit_active = False
    guaranteed_indices = []
    active_buffs = user.get('active_buffs', [])
    clover_buff_to_consume = {"name": "幸运四叶草饼干", "type": "one-time", "target": "gacha"}

    if clover_buff_to_consume in active_buffs:
        clover_biscuit_active = True
        active_buffs.remove(clover_buff_to_consume) # 从列表中消耗Buff
        consume_item("幸运四叶草饼干", 1) 
        user['active_buffs'] = active_buffs # 直接更新主 user 字典中的 buffs
        guaranteed_indices = random.sample(range(10), 2) # 随机选择2个位置作为保底SR
        await matcher.send("你背包里的【幸运四叶草饼干】散发出幸运的光芒，这次十连抽必有惊喜！")

    await matcher.send(f"你豪迈地将{cost_for_ten}条小鱼干投进了扭蛋机！机器开始剧烈摇晃，准备给你一个大惊喜！")

    star_pact_active = False
    guaranteed_ssr_indices = []
    active_buffs = user.get('active_buffs', [])
    star_pact_buff_to_consume = {"name": "星辉的约定", "type": "ten-pull-guarantee-2-ssr"}

    if star_pact_buff_to_consume in active_buffs:
        star_pact_active = True
        active_buffs.remove(star_pact_buff_to_consume)
        consume_item("许愿星的碎片", 1)  
        user['active_buffs'] = active_buffs 
        guaranteed_ssr_indices = random.sample(range(10), 2)
        await matcher.send("（你与星辰的约定开始生效，扭蛋机中爆发出两股璀璨的金色光芒！）")

    # 褪色的祈愿绘马 Buff 检查与消耗
    ema_buff_active = False
    prayer_fee = 500
    active_buffs = user.get('active_buffs', [])
    ema_buff_index = -1
    for i, buff in enumerate(active_buffs):
        if isinstance(buff, dict) and buff.get("name") == "褪色的祈愿绘马":
            ema_buff_index = i
            break
            
    if ema_buff_index != -1:
        if user['fish_count'] >= cost_for_ten + prayer_fee:
            ema_buff_active = True
            user['fish_count'] -= prayer_fee
            consume_item("小鱼干", prayer_fee)
            
            active_buffs.pop(ema_buff_index) 
            user['active_buffs'] = active_buffs 
            await matcher.send(f"（你背包里的【褪色的祈愿绘马】感受到了你的诚意（{prayer_fee}条小鱼干），它化作一道暖流，为你锁定了更耀眼的奇迹！）")
        else:
            await matcher.send(f"（你的【褪色的祈愿绘马】似乎想回应你，但你的小鱼干不足以支付额外的祈愿费（{prayer_fee}条），本次效果未能发动…）")
    guaranteed_ssr_index = -1
    if ema_buff_active:
        guaranteed_ssr_index = random.randint(0, 9)
        print(f"[褪色的祈愿绘马] 效果激活！SSR保底幸运位已锁定在第 {guaranteed_ssr_index + 1} 抽。")
    # 十连抽增加能量槽逻辑
    gacha_state = get_gacha_state()

    energy_before_pull = gacha_state['energy']
    gacha_state['energy'] += 10 # 十连抽增加10点能量

    # 检查是否达成升级目标
    if energy_before_pull < GACHA_UPGRADE_ENERGY_TARGET and gacha_state['energy'] >= GACHA_UPGRADE_ENERGY_TARGET:
        gacha_state['energy'] -= GACHA_UPGRADE_ENERGY_TARGET # 减去目标值，保留溢出能量
        end_time = datetime.datetime.now() + datetime.timedelta(hours=GACHA_UPGRADE_DURATION_HOURS)
        gacha_state['upgrade_info'] = {"active": True, "end_time": end_time}
        
        upgrade_broadcast = (
            f"🎉🎉🎉全群广播：扭蛋机能量爆满！🎉🎉🎉\n"
            f"感谢各位的努力，扭蛋机已进入【强化模式】！\n"
            f"在接下来的 {GACHA_UPGRADE_DURATION_HOURS} 小时内，所有成员扭蛋时：\n"
            f"✨ SR及以上稀有度物品的出现概率提升10%！✨\n"
            f"快抓住机会，一发入魂吧！"
        )
        # 异步发送广播，避免阻塞
        asyncio.create_task(bot.send_group_msg(group_id=event.group_id, message=upgrade_broadcast))

    # 机器能量与本次玩家结算在末尾统一提交。

    await asyncio.sleep(2)

    # 初始化变量
    results_list = []
    has_sr_or_above = False
    
    # 初始化待更新的数据
    final_fish_change = -cost_for_ten
    final_shards_gain = 10

    # 获取一次用户数据副本，用于在循环中传递和更新状态
    base_inventory = list(user.get('inventory', []))
    current_user_data_for_pulls = user.copy()
    # 确保副本中的背包也是一个独立的副本，以防意外修改原始user变量
    current_user_data_for_pulls['inventory'] = list(user.get('inventory', []))
    
    # 模拟10次抽取
    for i in range(10):
        # 在每次单抽前，检查并消耗计次Buff
        # 直接操作 current_user_data_for_pulls 中的 active_buffs 列表
        active_buffs_in_pull = current_user_data_for_pulls.get('active_buffs', [])

        # 消耗“四叶草护身符”
        clover_buff = next((b for b in active_buffs_in_pull if isinstance(b, dict) and b.get("name") == "四叶草护身符"), None)
        if clover_buff:
            clover_buff['uses'] -= 1
            if clover_buff['uses'] <= 0:
                active_buffs_in_pull.remove(clover_buff)

        # 消耗“琉璃星光糖”
        starlight_candy_buff = next((b for b in active_buffs_in_pull if isinstance(b, dict) and b.get("name") == "琉璃星光糖"), None)
        if starlight_candy_buff:
            starlight_candy_buff['uses'] -= 1
            if starlight_candy_buff['uses'] <= 0:
                active_buffs_in_pull.remove(starlight_candy_buff)

        # 消耗“猫爪在上符”
        talisman_buff = next((b for b in active_buffs_in_pull if isinstance(b, dict) and b.get("name") == NEW_GACHA_ITEM), None)
        if talisman_buff:
            talisman_buff['uses'] -= 1
            if talisman_buff['uses'] <= 0:
                active_buffs_in_pull.remove(talisman_buff)

        wrench_buff = next((b for b in active_buffs_in_pull if isinstance(b, dict) and b.get("name") == "扭蛋机改造"), None)
        if wrench_buff:
                wrench_buff['uses'] -= 1
                if wrench_buff['uses'] <= 0:
                    active_buffs_in_pull.remove(wrench_buff)

        # 检查是否需要触发保底
        # SSR 保底在预先选定的循环位置触发。
        is_guaranteed_ssr_by_ema = (i == guaranteed_ssr_index)
        is_guaranteed_ssr_by_blessing = (i == blessing_ssr_index)
        is_guaranteed_ssr_by_star_pact = (i in guaranteed_ssr_indices)

        # 判定2 - 饼干SR保底：检查“幸运四叶草饼干”是否生效，并且当前位置是其指定的两个SR保底位之一。
        is_guaranteed_sr_by_biscuit = (clover_biscuit_active and i in guaranteed_indices)

        # 判定3 - 常规十连SR保底：这是最后的防线。只有在第10抽(i==9)、且前面9抽都没有SR或以上、且本次不触发绘马SSR保底、且本次不触发饼干SR保底时，才会触发。
        is_guaranteed_sr_by_pity = (i == 9 and not has_sr_or_above and not is_guaranteed_ssr_by_ema and not is_guaranteed_sr_by_biscuit)

        single_pull_result = await perform_single_gacha_pull(
            bot, event, user_id, current_user_data_for_pulls, 
            is_guaranteed_sr=(is_guaranteed_sr_by_biscuit or is_guaranteed_sr_by_pity), 
            is_guaranteed_ssr=(is_guaranteed_ssr_by_ema or is_guaranteed_ssr_by_blessing or is_guaranteed_ssr_by_star_pact)
        )
        
        # 将单次抽卡的结果（如buff消耗）更新回数据副本，以供下一次循环使用
        update_payload = single_pull_result.get('update_payload', {})
        # 合并单抽中可能变化的 inventory (例如获得“非酋之王”成就奖励)
        if 'inventory' in update_payload:
            current_user_data_for_pulls['inventory'] = update_payload['inventory']
        if 'active_buffs' in update_payload:
            current_user_data_for_pulls['active_buffs'] = update_payload['active_buffs']
        if 'gacha_miss_streak' in update_payload:
            current_user_data_for_pulls['gacha_miss_streak'] = update_payload['gacha_miss_streak']
        
        results_list.append(single_pull_result)
        
        # 累积结果
        final_fish_change += single_pull_result['fish_gain']

        if single_pull_result['rarity'] in ["SR", "SSR", "UR"]:
            has_sr_or_above = True

    # 奇迹的核心”唯一性处理
    uniqueness_text_for_ten_pull = ""
    if "奇迹的核心" in [r['prize_name'] for r in results_list]:
        # 统计本次十连抽出了几个核心
        core_count = current_user_data_for_pulls.get('inventory', []).count("奇迹的核心")
        # 如果只出了1个，才触发唯一性检查；如果出了多个，则第一个触发，后续的已在perform_single_gacha_pull中被转换为鱼干
        if core_count == 1:
            uniqueness_text_for_ten_pull = await _handle_miracle_core_acquisition(bot, user_id, event.group_id)
            await grant_achievement(bot, event, user_id, "连铁疙瘩都偏心你")
            # 同样为其添加全服广播
            try:
                 member_info = await bot.get_group_member_info(group_id=event.group_id, user_id=event.user_id)
                 user_nickname = member_info.get('card') or member_info.get('nickname') or str(event.user_id)
                 broadcast_msg = (
                     f"🎉🎉🎉全群见证！一个全新的奇迹诞生了！\n"
                     f"扭蛋机的心脏——【奇迹的核心】选择了它的新主人：【{user_nickname}】！\n"
                     f"旧的时代已经落幕，新的天选之人已然加冕！让我们恭喜他/她！"
                 )
                 await bot.send_group_msg(group_id=event.group_id, message=broadcast_msg)
            except Exception as e:
                 print(f"广播“奇迹的核心”获得者失败，错误: {e}")

    for _ in range(4):
        recent_timestamps.append(current_time)

    final_punishment_tier = 0
    if len(recent_timestamps) >= PUNISHMENT_TIER_2_TRIGGER:
        final_punishment_tier = 2
    elif len(recent_timestamps) >= PUNISHMENT_TIER_1_TRIGGER:
        final_punishment_tier = 1

    has_ssr_or_above = any(result['rarity'] in ["SSR", "UR"] for result in results_list)
    next_pity_miss_count = 0 if has_ssr_or_above else pity_miss_count + 1
    ten_pull_payload = {
        'fish_count': user['fish_count'] + final_fish_change,
        'inventory': current_user_data_for_pulls.get('inventory', []),
        'gacha_shards': user.get('gacha_shards', 0) + final_shards_gain,
        'total_gacha_pulls': user.get('total_gacha_pulls', 0) + 10,
        'gacha_timestamps': recent_timestamps, 
        'gacha_punishment_tier': final_punishment_tier, 
        'daily_gacha_count': daily_gacha_count + 10,
        'last_gacha_date': today_str,
        'gacha_miss_streak': current_user_data_for_pulls.get('gacha_miss_streak', 0),
        'active_buffs': current_user_data_for_pulls.get('active_buffs', []),
        'ten_pull_ssr_miss_count': next_pity_miss_count,
        'ten_pull_pity_date': today_str,
    }
    commit_gacha_operation(
        user_id, ten_pull_payload, commission, gacha_state,
        user['fish_count'], base_inventory,
    )

    # 格式化并发送结果
    rarity_map = {"JUNK": "🗑️", "R": "⚪️", "SR": "🟣", "SSR": "🟡", "UR": "🌈"}
    response_text = "✨叮叮当当！你获得了以下物品：✨\n--------------------\n"
    
    # 对结果进行排序，稀有度高的在前
    results_list.sort(key=lambda x: list(rarity_map.keys()).index(x['rarity']), reverse=True)

    for item in results_list:
        rarity_icon = rarity_map.get(item['rarity'], '')
        response_text += f"【{item['prize_name']}】({rarity_icon}{item['rarity']})\n"
        
    response_text += "--------------------\n（物品已全部放入背包！）"

    response_text += uniqueness_text_for_ten_pull

    # 从数据库重新获取最新数据，以提供准确的总结信息
    final_user_data = get_user_by_id(user_id)
    summary_text = f"\n你现在还有 {final_user_data.get('fish_count', 0)} 条小鱼干和 {final_user_data.get('gacha_shards', 0)} 个扭蛋碎片。"

    if "命运的后悔药" in final_user_data.get('inventory', []):
        # 将本次十连抽的完整结果暂存到数据库
        reroll_data = {
            "timestamp": time.time(),
            "results_list": results_list, # 包含所有奖励信息的列表
            "fish_change": final_fish_change,
            "shards_gain": final_shards_gain,
            "final_inventory": current_user_data_for_pulls.get('inventory', []),
            "final_active_buffs": current_user_data_for_pulls.get('active_buffs', []),
            "final_miss_streak": current_user_data_for_pulls.get('gacha_miss_streak', 0)
        }
        update_user_assets_hybrid(user_id, {'gacha_reroll_data': reroll_data})

        # 发送带有提示的结果
        prompt_text = (
            "\n\n✨你背包里的【命运的后悔药】似乎在微微发光...✨\n"
            "你对这次的结果满意吗？如果不满意，可以在【60秒】内使用「/重置十连」再试一次！"
            "（注意：重置后的结果将是最终结果，无法再次更改！）"
        )
        await matcher.finish(response_text + prompt_text)
    else:
        # 如果没有后悔药，正常结束
        await matcher.finish(MessageSegment.at(user_id) + "\n" + response_text + summary_text)


reroll_gacha_matcher = on_command("重置十连", aliases={"再来一次"}, priority=4, block=True)

@reroll_gacha_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    # 1. 检查是否存在可重置的数据
    reroll_data = user.get('gacha_reroll_data')
    if not reroll_data:
        await matcher.finish("你当前没有可以重置的十连抽结果哦。")
        return

    # 2. 检查是否超时
    if time.time() - reroll_data.get("timestamp", 0) > 60:
        # 超时后清除数据
        update_user_assets_hybrid(user_id, {'gacha_reroll_data': None})
        await matcher.finish("“时间已经溜走啦！”年年摇了摇手指，“反悔的机会只有一瞬间，下次要抓紧哦！”")
        return

    # 3. 检查并消耗后悔药
    inventory = user.get('inventory', [])
    if "命运的后悔药" not in inventory:
        # 理论上不应该发生，但作为保险
        await matcher.finish("诶？你的【命运的后悔药】不见了，无法重置结果了。")
        return

    await matcher.send("你下定决心，吞下了【命运的后悔药】...感觉时间发生了小小的错位，刚才的一切都化为泡影！")
    await asyncio.sleep(2)

    inventory.remove("命运的后悔药")
    consume_item("命运的后悔药", 1) # 记录消耗


    # 4. 重新执行一遍十连抽的核心逻辑
    results_list = []
    has_sr_or_above = False
    final_fish_change = 0 
    final_shards_gain = 10
    
    current_user_data_for_pulls = user.copy()
    current_user_data_for_pulls['inventory'] = list(user.get('inventory', []))
    
    # 重新模拟10次抽取
    for i in range(10):
        is_guaranteed = (i == 9 and not has_sr_or_above) # 重新计算保底
        single_pull_result = await perform_single_gacha_pull(bot, event, user_id, current_user_data_for_pulls, is_guaranteed_sr=is_guaranteed)
        
        update_payload = single_pull_result.get('update_payload', {})
        if 'inventory' in update_payload:
            current_user_data_for_pulls['inventory'] = update_payload['inventory']
        if 'active_buffs' in update_payload:
            current_user_data_for_pulls['active_buffs'] = update_payload['active_buffs']
        if 'gacha_miss_streak' in update_payload:
            current_user_data_for_pulls['gacha_miss_streak'] = update_payload['gacha_miss_streak']
        
        results_list.append(single_pull_result)
        final_fish_change += single_pull_result['fish_gain']
        if single_pull_result['rarity'] in ["SR", "SSR", "UR"]:
            has_sr_or_above = True

    # 5. 统一更新数据库
    update_user_assets_hybrid(user_id, {
        'fish_count': user['fish_count'] + final_fish_change, 
        'inventory': current_user_data_for_pulls.get('inventory', []),
        'gacha_shards': user.get('gacha_shards', 0) + final_shards_gain, 
        'gacha_miss_streak': current_user_data_for_pulls.get('gacha_miss_streak', 0),
        'active_buffs': current_user_data_for_pulls.get('active_buffs', []),
        'gacha_reroll_data': None 
    })

    # 6. 格式化并发送最终结果
    rarity_map = {"JUNK": "🗑️", "R": "⚪️", "SR": "🟣", "SSR": "🟡", "UR": "🌈"}
    response_text = "✨命运重置！这是你全新的结果：✨\n--------------------\n"
    results_list.sort(key=lambda x: list(rarity_map.keys()).index(x['rarity']), reverse=True)

    for item in results_list:
        rarity_icon = rarity_map.get(item['rarity'], '')
        response_text += f"【{item['prize_name']}】({rarity_icon}{item['rarity']})\n"
        
    response_text += "--------------------\n（这回可不能再反悔了哦！）"
    
    final_user_data = get_user_by_id(user_id)
    summary_text = f"\n你现在还有 {final_user_data.get('fish_count', 0)} 条小鱼干和 {final_user_data.get('gacha_shards', 0)} 个扭蛋碎片。"

    await matcher.finish(response_text + summary_text)

# ---
# 指令：/看看奖池
# ---
gacha_info_matcher = on_command("看看奖池", aliases={"扭蛋奖池", "gacha info"}, priority=5, block=True)
@gacha_info_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)

    # 计算动态权重和总权重，此调用会顺便更新全局状态
    current_weights = calculate_gacha_weights(user_data, bot_state, group_id=str(event.group_id))
    total_weight = sum(current_weights)

    # 按稀有度分类统计权重
    rarity_weights = {"JUNK": 0, "R": 0, "SR": 0, "SSR": 0, "UR": 0}
    for i, rarity in enumerate(prize_rarity):
        rarity_weights[rarity] += current_weights[i]

    response = "年年帮你侦查了一下现在的扭蛋机：\n--------------------\n【当前综合概率】\n"
    response += f"🗑️ JUNK：约 {(rarity_weights['JUNK']/total_weight)*100:.2f}%\n"
    response += f"⚪️ R  级：约 {(rarity_weights['R']/total_weight)*100:.2f}%\n"
    response += f"🟣 SR 级：约 {(rarity_weights['SR']/total_weight)*100:.2f}%\n"
    response += f"🟡 SSR级：约 {(rarity_weights['SSR']/total_weight)*100:.2f}%\n"
    response += f"🌈 UR 级：约 {(rarity_weights['UR']/total_weight)*100:.2f}%\n"

    # 显示扭蛋机能量槽
    response += "--------------------\n【扭蛋机升级计划】\n"
    gacha_state = get_gacha_state()
    gacha_upgrade_info = gacha_state.get('upgrade_info')
    now = datetime.datetime.now()

    # 此处不再需要手動检查过期，因为 calculate_gacha_weights 已处理
    if gacha_upgrade_info.get("active") and gacha_upgrade_info.get("end_time") and now < gacha_upgrade_info.get("end_time"):
        time_left = gacha_upgrade_info['end_time'] - now
        hours, remainder = divmod(int(time_left.total_seconds()), 3600)
        minutes, _ = divmod(remainder, 60)
        response += f"🔥强化模式生效中！(剩 {hours}小时{minutes}分钟)\n"
    else:
        current_energy = gacha_state.get('energy', 0)
        progress = int((current_energy / GACHA_UPGRADE_ENERGY_TARGET) * 10) # 10格进度条
        progress_bar = '▓' * progress + '░' * (10 - progress)
        response += f"能量槽：[{progress_bar}] {current_energy}/{GACHA_UPGRADE_ENERGY_TARGET}\n"
        response += "能量槽满后，全群将享受24小时扭蛋福利！\n"

    
    # 检查并播报生效中的Buff
    active_buff_descriptions = []

    # 检查全局事件。
    active_event = bot_state.get('active_event')
    if active_event and time.time() < active_event.get('end_time', float('inf')):
        if active_event.get('name') == "幸运星时刻":
            active_buff_descriptions.append("🌠幸运星时刻")

    if gacha_upgrade_info.get("active"): active_buff_descriptions.append("🔥扭蛋机强化")
    current_mood = bot_state.get("current_mood")
    if current_mood == "开心": active_buff_descriptions.append("✨年年心情很好")
    elif current_mood == "烦躁": active_buff_descriptions.append("💢年年有点烦躁")
    elif current_mood == "好奇": active_buff_descriptions.append("🔎年年充满好奇")
    elif current_mood == "伤感": active_buff_descriptions.append("💧年年有些失落")
    elif current_mood == "困倦": active_buff_descriptions.append("💤年年昏昏欲睡")
    elif current_mood == "得意": active_buff_descriptions.append("👑年年非常得意")
    elif current_mood == "慵懒": active_buff_descriptions.append("🐾年年只想躺平")
    elif current_mood == "不安": active_buff_descriptions.append("😨年年感到不安")
    elif current_mood == "嫉妒": active_buff_descriptions.append("😒年年在吃醋")
    elif current_mood == "愤怒": active_buff_descriptions.append("🔥年年非常生气")
    elif current_mood == "撒娇": active_buff_descriptions.append("🥰年年在撒娇")
    elif current_mood == "满足": active_buff_descriptions.append("😊年年心满意足")
    elif current_mood == "期待": active_buff_descriptions.append("🤩年年充满期待")
    if user_data.get('favorability', 0) > 100: active_buff_descriptions.append("💖年年的信赖")
    if "神秘海螺" in user_data.get('inventory', []): active_buff_descriptions.append("🐚神秘海螺的低语")
    for buff in user_data.get('active_buffs', []):
        if isinstance(buff, dict) and buff.get("name") == "四叶草护身符":
            active_buff_descriptions.append(f"🍀四叶草护身符(剩{buff.get('uses',0)}次)")


    if get_group_blessing_effect(str(event.group_id), "gacha_high_rarity_weight_multiplier", 1.0) != 1.0:
        active_buff_descriptions.append("🔮神启的宝运")

    if active_buff_descriptions:
        response += "--------------------\n【当前运势加成】\n"
        response += "、".join(active_buff_descriptions) + "\n"

    response += "--------------------\n"
    response += "PS：听说在某些特殊条件下扭蛋...会有惊喜？\n" # 玄学暗示
    whisper = ""
    # 检查玩家是否已开始任务
    if current_mood == "伤感":
        whisper = "（年年把脸贴在冰凉的扭蛋机上，用只有你能听到的声音说：‘有时候，我感觉它不是一台机器...更像一个装着别人眼泪的瓶子。不知道…我的眼泪在不在里面…’）"
    else:
        # 如果心情不伤感，则使用原有的逻辑
        if user_data.get('discovered_promise_quest', False):
             whisper = "（年年看着扭蛋机，眼神复杂：自从你拿回那些奇怪的碎片后，我感觉...这台机器里的东西，好像都染上了我的气息...它是不是在偷我的梦啊？）"
        elif user_data.get('discovered_lullaby_quest', False):
             whisper = "（年年指着扭蛋机，小声对你说：‘你听…它好像在唱歌…一首很老很老的歌，我明明不记得，但听完就好想哭…’）"
        else:
             whisper = "（年年小声说：这台扭蛋机很神奇的哦，有时候我做梦梦到的东西，第二天它就会变出来...好奇怪喵...）"

    if whisper:
        response += "\n【年年的悄悄话】\n"
        response += whisper + "\n"

    response += "祝你好运，喵！"
    await matcher.finish(response)

# ---
# 指令：/分解 & /碎片兑换
# ---
# 定义可分解的物品和产出
SALVAGEABLE_ITEMS = {
    "年年的“杰作”": 2,
    "年年的“安慰奖”": 2,
    "破损的零件": 1,
    "一小撮奇怪的沙子": 1,
    "一撮被揉秃的猫毛": 1, 
    "用过的逗猫棒替换头": 1, 
    "一张画着小鱼干的废纸": 1, 
    "一个空的猫粮袋": 1,
    "被咬过的充电线": 1,
    "一张写着“笨蛋”的便利贴": 1,
    "年年打瞌睡时流的口水": 1, # 连这个都能分解，真是物尽其用！
    "一小撮猫薄荷碎末": 1,
    "冰凉的鹅卵石": 1,
    "一缕普通的红色毛线": 1
}

salvage_matcher = on_command("分解", aliases={"献祭"}, priority=5, block=True)
@salvage_matcher.handle()
@log_item_stats  
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    args_text = args.extract_plain_text().strip()
    
    if not args_text:
        await matcher.finish(f"你要分解什么呀？\n目前可分解：{', '.join(SALVAGEABLE_ITEMS.keys())}")
        return

    # 简单的分割，允许 "分解 物品 数量"
    parts = args_text.split()
    item_to_salvage = parts[0]
    quantity = 1
    if len(parts) > 1 and parts[1].isdigit():
        quantity = int(parts[1])

    if item_to_salvage not in SALVAGEABLE_ITEMS:
        await matcher.finish(f"【{item_to_salvage}】好像不能被分解哦。")

# 破损的零件特判
    if item_to_salvage == "破损的零件":
        if quantity < 5:
            await matcher.finish(f"【破损的零件】产出太大啦，现在需要凑齐 5 个才能分解换取 1 个扭蛋碎片哦！你输入的数量是 {quantity}。")
            return
        
        # 自动将数量向下取整到 5 的倍数，防止玩家损失不足 5 个的余数部分
        original_quantity = quantity
        quantity = (quantity // 5) * 5
    # ---

    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])
    inventory_counts = Counter(inventory)

    if inventory_counts.get(item_to_salvage, 0) < quantity:
        await matcher.finish(f"你的【{item_to_salvage}】数量不足！你只有 {inventory_counts.get(item_to_salvage, 0)} 个。")

# 记录消耗，供全局市场统计使用。
    consume_item(item_to_salvage, quantity)

    # 分解物品
    for _ in range(quantity):
        inventory.remove(item_to_salvage)
    
    if item_to_salvage == "破损的零件":
        shards_gained = quantity // 5
    else:
        shards_gained = SALVAGEABLE_ITEMS[item_to_salvage] * quantity

    new_shards = user_data.get('gacha_shards', 0) + shards_gained

    # 检查 R 之炼金术士成就。
    new_salvage_count = user_data.get('salvage_count', 0) + quantity
    if user_data.get('salvage_count', 0) < 50 and new_salvage_count >= 50:
         await grant_achievement(bot, event, user_id, "R之炼金术士")

    update_user_assets_hybrid(user_id, {
        'inventory': inventory, 
        'gacha_shards': new_shards,
        'salvage_count': new_salvage_count # 更新分解次数
    })

    await matcher.finish(f"你将 {quantity} 个【{item_to_salvage}】分解了，获得了 {shards_gained} 个扭蛋碎片！\n你现在共有 {new_shards} 个扭蛋碎片。")


# 轮换商店和定轨系统的配置
WEEKLY_SHOP_COST = {"SR": 35, "SSR": 120}
TARGET_WISH_COST = 50 # 定轨本身需要消耗的碎片

def get_or_refresh_shard_shop_stock():
    """
    从数据库获取或刷新每周轮换商店的库存。
    这应该在每次玩家打开商店时调用。
    """
    today = datetime.date.today()
    # 年、周数、星期
    current_week_num = today.isocalendar()[1]

    # 从 bot_state 表获取商店状态
    BotState = Query()
    shop_state = db.table('bot_state').get(BotState.name == 'shard_shop')

    if shop_state and shop_state.get('week_num') == current_week_num:
        return shop_state.get('stock', []) # 如果是同一周，直接返回库存

    # 如果是新的一周或没有库存，则刷新
    # 筛选出所有非货币、非特殊任务道具的SR和SSR
    sr_pool = [v for i, v in enumerate(prize_values) if prize_rarity[i] == 'SR' and prize_types[i] not in ['currency', 'wish_list', 'special_item']]
    ssr_pool = [v for i, v in enumerate(prize_values) if prize_rarity[i] == 'SSR' and prize_types[i] not in ['currency', 'special_item']]
    
    new_stock = []
    # 随机选 2 个 SR 和 1 个 SSR
    if len(sr_pool) >= 2:
        new_stock.extend(random.sample(sr_pool, 2))
    if len(ssr_pool) >= 1:
        new_stock.extend(random.sample(ssr_pool, 1))

    # 更新到数据库
    new_state = {
        'name': 'shard_shop',
        'week_num': current_week_num,
        'stock': new_stock
    }
    db.table('bot_state').upsert(new_state, BotState.name == 'shard_shop')
    return new_stock


shard_shop_matcher = on_command("碎片兑换", aliases={"扭蛋兑换", "碎片商店"}, priority=5, block=True)
@shard_shop_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    item_to_buy = args.extract_plain_text().strip()
    
    stock = get_or_refresh_shard_shop_stock()

    if not item_to_buy:
        shop_list = []
        if not stock:
             shop_list.append("（年年正在努力补货中，请稍后再来...）")
        else:
            for item_name in stock:
                # 找到物品的稀有度
                rarity = ""
                for i, v in enumerate(prize_values):
                    if v == item_name:
                        rarity = prize_rarity[i]
                        break
                cost = WEEKLY_SHOP_COST.get(rarity, 999)
                shop_list.append(f"- 【{item_name}】({rarity}) - {cost} 碎片")

        shop_text = "\n".join(shop_list)
        await matcher.finish(
            "喵~欢迎光临年年的碎片商店！\n"
            "在这里，你可以使用扭蛋碎片兑换心仪的奖励！\n"
            "--------------------\n"
            "【每周轮换商店】(商品每周刷新)\n"
            f"{shop_text}\n"
            "▶ 使用 `/碎片兑换 [物品名称]` 来兑换上述物品。\n"
            "--------------------\n"
            "【随机兑换】\n"
            "想用碎片来一场惊喜抽奖吗？\n"
            "▶ `/中级兑换`: 30碎片 → 随机SR\n"
            "▶ `/高级兑换`: 100碎片 → 随机SSR\n"
            "▶ 想要指定目标？先使用 `/定轨 [SSR道具名]` 再来兑换！\n"
            "--------------------"
        )
        return

    if item_to_buy not in stock:
        await matcher.finish(f"诶？本周的商店里好像没有【{item_to_buy}】这个商品哦。")
        return

    # 执行购买逻辑
    user_data = get_or_create_user(user_id)
    # 找到物品稀有度和价格
    rarity = ""
    for i, v in enumerate(prize_values):
        if v == item_to_buy:
            rarity = prize_rarity[i]
            break
    cost = WEEKLY_SHOP_COST.get(rarity, 999)

    if user_data.get('gacha_shards', 0) < cost:
        await matcher.finish(f"你的扭蛋碎片不足！兑换【{item_to_buy}】需要 {cost} 个碎片，你还差 {cost - user_data.get('gacha_shards', 0)} 个。")
        return

    # 检查唯一道具
    if item_to_buy in UNIQUE_ITEMS and item_to_buy in user_data.get('inventory', []):
        await matcher.finish(f"你已经拥有【{item_to_buy}】这个独特的宝贝啦，把它留给更需要的人吧！")
        return

    try:
        settlement = exchange_gacha_shards(
            user_id, cost, item_to_buy,
            unique_items=UNIQUE_ITEMS,
            duplicate_compensation=0,
            reject_duplicate=True,
        )
    except ValueError:
        await matcher.finish("兑换状态刚刚发生了变化，请重新确认碎片数量和背包后再试一次。")
        return
    new_shards = settlement["gacha_shards"]
    
    # 检查成就是否达成
    if rarity == "SSR":
        await grant_achievement(bot, event, user_id, "保底的温暖")

    await matcher.finish(f"兑换成功！你消耗了 {cost} 个扭蛋碎片，获得了【{item_to_buy}】({rarity})！\n你现在还有 {new_shards} 个碎片。")

# ---
# 指令：/中级兑换
# ---
medium_exchange_matcher = on_command("中级兑换", aliases={"sr兑换", "随机SR"}, priority=5, block=True)
@medium_exchange_matcher.handle()
@log_item_stats  
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    cost = 30  # 中级兑换设定为30碎片

    if user_data.get('gacha_shards', 0) < cost:
        await matcher.finish(f"你的扭蛋碎片不足！进行一次中级兑换需要 {cost} 个碎片。")
        return

    # 核心兑换逻辑
    sr_pool = [
        v for i, v in enumerate(prize_values) 
        if prize_rarity[i] == 'SR' and prize_types[i] not in ['currency', 'wish_list', 'special_item']
    ]
    if not sr_pool:
        await matcher.finish("糟糕，奖池里好像没有可以兑换的SR...快联系我的主人修一下！")
        return

    # 随机抽取一个SR
    chosen_item = random.choice(sr_pool)
    response_text = f"你消耗了{cost}碎片，紫光一闪，获得了【{chosen_item}】！\n"
    conversion_amount = 250  # 重复的SR唯一道具转换为250小鱼干
    try:
        settlement = exchange_gacha_shards(
            user_id, cost, chosen_item,
            unique_items=UNIQUE_ITEMS,
            duplicate_compensation=conversion_amount,
        )
    except ValueError:
        await matcher.finish("兑换状态刚刚发生了变化，请重新确认碎片数量后再试一次。")
        return
    consume_item("扭蛋碎片", cost)

    if settlement["duplicate"]:
        produce_item("小鱼干", conversion_amount)
        final_response_text = (response_text +
                               f"但你已经拥有【{chosen_item}】了，它自动转换成了 {conversion_amount} 条小鱼干！")
    else:
        # 正常获得
        produce_item(chosen_item, 1)
        final_response_text = response_text + "它已经悄悄地进入你的背包啦！"
    
    await matcher.finish(MessageSegment.at(user_id) + "\n" + final_response_text)


target_wish_matcher = on_command("定轨", aliases={"gacha定轨"}, priority=5, block=True)
@target_wish_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    target_item = args.extract_plain_text().strip()

    if not target_item:
        await matcher.finish("你要为哪个SSR道具定轨呢？\n使用 `/定轨 [SSR道具名]` 来开启命运的航向吧！")
        return

    # 检查是否是有效的SSR
    ssr_pool = [v for i, v in enumerate(prize_values) if prize_rarity[i] == 'SSR' and prize_types[i] not in ['currency', 'special_item']]
    if target_item not in ssr_pool:
        await matcher.finish(f"“这个...好像不是我能做到的范围诶。”年年摇了摇头，“定轨只能选择奖池里的，非任务、非货币的SSR道具哦。”")
        return
        
    user_data = get_or_create_user(user_id)

    if user_data.get('gacha_shards', 0) < TARGET_WISH_COST:
        await matcher.finish(f"开启定轨需要消耗 {TARGET_WISH_COST} 个扭蛋碎片，你的碎片还不够哦！")
        return

    # Pity计数器为2，意味着2次没中，第3次必中
    gacha_target = {"item_name": target_item, "pity_counter": 2}
    try:
        set_gacha_target(user_id, TARGET_WISH_COST, gacha_target)
    except ValueError:
        await matcher.finish("定轨状态刚刚发生了变化，请重新确认碎片数量后再试一次。")
        return

    await matcher.finish(
        f"定轨成功！你消耗了 {TARGET_WISH_COST} 个碎片，将命运的指针锁定了【{target_item}】！\n"
        f"接下来使用「/高级兑换」，如果连续2次没有获得它，第3次将必定是它！"
    )


advanced_exchange_matcher = on_command("高级兑换", aliases={"ssr兑换"}, priority=5, block=True)
@advanced_exchange_matcher.handle()
@log_item_stats  # 添加日志装饰器
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    cost = 100 # 高级兑换固定100碎片

    if user_data.get('gacha_shards', 0) < cost:
        await matcher.finish(f"你的扭蛋碎片不足！进行一次高级兑换需要 {cost} 个碎片。")
        return

    # 核心兑换与定轨逻辑
    gacha_target = user_data.get('gacha_target')
    expected_target = dict(gacha_target) if gacha_target else None
    next_target = expected_target
    chosen_item = None
    response_text = ""

    # 筛选SSR奖池
    ssr_pool = [v for i, v in enumerate(prize_values) if prize_rarity[i] == 'SSR' and prize_types[i] not in ['currency', 'special_item']]
    if not ssr_pool:
        await matcher.finish("糟糕，奖池里好像没有可以兑换的SSR...快联系我的主人修一下！")
        return

    # 检查是否有定轨，并且Pity已经攒满
    if gacha_target and gacha_target.get('pity_counter', 2) <= 0:
        chosen_item = gacha_target['item_name']
        response_text = f"命运的齿轮开始转动...在你的强烈愿望下，【{chosen_item}】回应了你的呼唤！\n"
        # 清除定轨状态
        next_target = None
    else:
        # 正常随机
        chosen_item = random.choice(ssr_pool)
        # 如果有定轨，处理Pity计数
        if gacha_target and chosen_item != gacha_target['item_name']:
            next_target = dict(gacha_target)
            next_target['pity_counter'] -= 1
            response_text = f"唉，是【{chosen_item}】...离你的目标又近了一步！(剩余{next_target['pity_counter']}次保底)\n"
        elif gacha_target and chosen_item == gacha_target['item_name']:
             # 提前抽到了，清除定轨
            next_target = None
            response_text = f"哇！竟然直接就获得了你定轨的【{chosen_item}】！运气真好！\n"
        else:
            response_text = f"你消耗了{cost}碎片，获得了【{chosen_item}】！\n"

    conversion_amount = 250
    try:
        settlement = exchange_gacha_shards(
            user_id, cost, chosen_item,
            unique_items=UNIQUE_ITEMS,
            duplicate_compensation=conversion_amount,
            expected_target=expected_target,
            next_target=next_target,
            enforce_target=True,
        )
    except ValueError:
        await matcher.finish("兑换状态刚刚发生了变化，请重新确认碎片数量和定轨状态后再试一次。")
        return
    consume_item("扭蛋碎片", cost)

    # 处理重复唯一道具
    if settlement["duplicate"]:
        produce_item("小鱼干", conversion_amount) # 记录转换后的小鱼干产出
        final_response_text = (response_text +
                               f"但你已经拥有【{chosen_item}】了，它自动转换成了 {conversion_amount} 条小鱼干！")
    else:
        produce_item(chosen_item, 1) 
        final_response_text = response_text + "它已经悄悄地进入你的背包啦！"
    
    # 检查成就
    await grant_achievement(bot, event, user_id, "保底的温暖")
    await matcher.finish(final_response_text)


# ---
# 强制刷新碎片商店库存（无视周数）
# ---
def force_refresh_shard_shop_stock() -> list:
    """
    强制重新生成碎片商店的每周轮换商品，并立即更新数据库。
    无论当前是哪一周，都会覆盖原有库存。
    返回新的商品列表（物品名称列表）。
    """
    today = datetime.date.today()
    current_week_num = today.isocalendar()[1]

    # 按原规则筛选可进入商店的 SR 和 SSR 道具（排除货币、愿望清单、特殊任务道具）
    sr_pool = [
        v for i, v in enumerate(prize_values)
        if prize_rarity[i] == 'SR' and prize_types[i] not in ['currency', 'wish_list', 'special_item']
    ]
    ssr_pool = [
        v for i, v in enumerate(prize_values)
        if prize_rarity[i] == 'SSR' and prize_types[i] not in ['currency', 'special_item']
    ]

    new_stock = []
    if len(sr_pool) >= 2:
        new_stock.extend(random.sample(sr_pool, 2))
    if len(ssr_pool) >= 1:
        new_stock.extend(random.sample(ssr_pool, 1))

    # 更新数据库（使用 upsert 确保存在）
    BotState = Query()
    shop_state = db.table('bot_state').get(BotState.name == 'shard_shop')
    if shop_state:
        db.table('bot_state').update(
            {'stock': new_stock, 'week_num': current_week_num},
            BotState.name == 'shard_shop'
        )
    else:
        db.table('bot_state').insert({
            'name': 'shard_shop',
            'week_num': current_week_num,
            'stock': new_stock
        })

    print(f"[碎片商店强制刷新] 新库存：{new_stock}")
    return new_stock
