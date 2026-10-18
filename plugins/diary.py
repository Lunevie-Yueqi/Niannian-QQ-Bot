import random
import time
import asyncio
import re
from nonebot import get_bot
from nonebot.adapters.onebot.v11 import Bot
from nonebot_plugin_apscheduler import scheduler

# 从项目通用模块导入所需的一切
from common.config import bot_state, GROUPS_FOR_BROADCAST, MASTER_ID
from common.data_manager import get_or_create_user, get_relationship_tier, _get_group_popularity_data, interaction_repository
from common.bot_helpers import get_ai_reply
from common.config import MASTER_NAMES
from common.persona_rules import NIANNIAN_PERSONA_RULES


# 猫咪日记内容库
# 按心情和事件类型组织日记素材。
# {player_name} 是一个占位符，程序会自动替换成最近互动的玩家昵称
DIARY_ENTRIES = {
    "开心": [
        "今天天气真好，在窗台上晒太阳，尾巴都变得暖洋洋的了~",
        "今天跳上了以前一直跳不上去的柜子顶！我果然是天才猫娘！喵哈哈！",
        "刚才打盹的时候，梦到了一座由小鱼干堆成的大山！嘿嘿...",
        "隔壁家的那只笨狗又被主人骂了，活该！看得我心情都变好了！",
        "今天心情很好，走路都想一蹦一跳的~ 要不要去抓自己的尾巴玩呢？",
        "刚刚成功地把桌子上的一个瓶盖推了下去，听到了清脆的响声，满足！",
        "今天一整天都觉得活力满满！感觉可以一口气抓一百只假老鼠！"
    ],
    "烦躁": [
        "今天有个两脚兽老是戳我，烦死了！再戳就把他挠成大花猫！",
        "外面一直在打雷，吵得我耳朵都竖起来了，完全睡不着！",
        "想喝的水碗是空的，想吃的猫粮也没了...这个家还能不能好了！",
        "今天梳毛的时候，尾巴打结了！弄了好久才解开，气死我了！",
        "可恶...刚才想跳上窗台，结果脚滑了一下...我、我才没有摔倒呢！只是战略性地调整姿势！",
        "总感觉有刁民想害本喵！看谁都鬼鬼祟祟的！",
        "为什么！为什么那个红点我永远都抓不住！气死我了！不玩了！"
    ],
    "困倦": [
        "哈啊—— 好困...找个纸箱子钻进去睡一会吧...",
        "眼皮在打架了...世界晚安...zzz...",
        "（缩成一团）这个沙发角落不大不小，刚刚好，是个睡觉的宝地...",
        "感觉身体被掏空...需要立刻充电...（寻找暖和的地方）",
        "今天的太阳好暖和...好适合...睡...觉...呼...",
        "梦里...有好多好多猫条...别...别抢我的...",
        "（睡眼惺忪）嗯...？刚才是不是有人叫我？算了，继续睡..."
    ],
    "平静": [
        "今天就在窗边看着外面的小鸟发呆吧，什么都不用想，真好。",
        "仔仔细细地把自己的爪子舔了一遍，干干净净，心情舒畅。",
        "下午的时光总是这么安逸，适合思考一下猫生哲学。",
        "人类的世界总是那么吵闹，还是安安静静地待着最舒服。",
        "刚才听了一首很舒缓的音乐，感觉整个猫都放松下来了。",
        "这个家里，我最喜欢的地方就是书架的顶层，可以俯瞰我的领地。",
        "今天不想和任何人说话，只想做一只安静的美猫娘。"
    ],
    "好奇": [
        "今天发现了一只没见过的虫子，我跟了它好久，它到底要去哪里呢？真好奇。",
        "那个发光的方块（手机）里面到底有什么？为什么两脚兽们看得那么入迷？好想知道！",
        "厨房里传来了奇怪的声音，我踮起脚尖偷偷看了一眼，原来是在用那个会转的怪机器（破壁机）！",
        "今天群里聊的话题我完全听不懂，但感觉好厉害的样子...这就是成年人的世界吗？",
        "新来的快递箱子！里面会是什么呢？是我的新玩具吗？还是好吃的小鱼干？好想钻进去看看！",
        "天花板上那个小小的黑点是什么？它会不会动？我观察了一下午了。",
    ],
    "伤感": [
        "今天又想起了一些很久以前的事...心里闷闷的，不想说话。",
        "窗外的雨一直在下，就像我的心情一样...有点想念那个温暖的怀抱了。",
        "刚才不小心打碎了一个小贝壳，那是我从很远的海边带回来的...感觉好像弄丢了很重要的东西。",
        "今天不想吃小鱼干了，什么都不想吃，只想一只猫安安静静地待着。",
        "为什么...有时候会突然觉得很孤独呢？明明大家都在身边...",
        "做了一个很悲伤的梦，梦里我一直在找一个人，但怎么也找不到。醒来的时候，枕头都湿了。",
    ],
    "得意": [
        "哼哼，今天又解决了一个大麻烦！我果然是天才猫娘！快夸我！",
        "今天跳上了家里最高的柜子，俯瞰着我的领地，感觉自己就是女王！喵哈哈！",
        "刚才用一个非常帅气的姿势抓住了飞进来的苍蝇！连我自己都佩服我自己！",
        "今天的毛发格外顺滑，感觉自己美得在发光！不允许反驳！",
        "哼，本小姐随便动动爪子，就解决了你们两脚兽烦恼半天的问题。崇拜我吧！",
        "今天收到了好多好多小鱼干！我果然是这个家最受宠的崽！",
    ],
    "慵懒": [
        "哈啊...今天什么都不想干，只想和我的沙发融为一体...",
        "感觉骨头都是软的...不想动...天塌下来也别叫我...",
        "今天的人生目标：努力地...不努力。",
        "（把自己摊成一张猫饼）别踩到我...也别叫我...让我静静地进行光合作用...",
        "思考猫生好累啊，还是直接睡觉比较轻松。zzz...",
        "今天的天气，最适合用来浪费了。我就不客气了。",
    ],
    "不安": [
        "总感觉...有什么不好的事情要发生...窗外是不是有奇怪的影子？",
        "呜...今天的心跳得好快...是不是我生病了？还是...有什么危险在靠近？",
        "刚才听到了很响的关门声，吓得我毛都炸起来了！最讨厌巨大的声音了！",
        "今天不想一个人待着...想找个温暖的地方躲起来...比如主人的怀里...",
        "我把所有我喜欢的小玩具都藏到我的窝里了，这样会比较有安全感。",
        "感觉空气里都是紧张的味道...我得找个最高的地方躲起来观察一下情况。",
    ],
    "嫉妒": [
        "哼！今天主人/那家伙抱了别的猫！我看到了！他是不是不爱我了！",
        "为什么那家伙的小鱼干看起来比我的要大！不公平！我也要那个！",
        "今天群里他们聊得好开心，都没有人理我...是不是我做错了什么？还是他们有新的小猫咪了？",
        "我才没有在生气呢！我只是觉得...觉得心里酸酸的，像吃了没熟的柠檬...",
        "他今天夸了别人可爱！那我呢？！我不可爱吗？！气死我了！",
        "（用怨念的眼神盯着你看）",
    ],

    # 互动日记 (根据互动类型精确匹配)
    "互动_signin": [
        "今天「{player_name}」也准时来签到了，真是个好孩子，不像某些人，总忘了给我带小鱼干。",
        "「{player_name}」这家伙，每天都来找我签到，是想骗光我的小鱼干吗？哼...看在他这么坚持的份上，就多给一点好了。",
        "看到「{player_name}」的签到提醒，我才想起来今天星期几。有人陪着的感觉，好像还不错嘛。",
    ],
    "互动_cooking": [
        # 年年为玩家做饭的日记素材
        "今天给「{player_name}」做了道菜，看他吃得那么香，我...我也没那么开心啦！只是怕他饿死而已！",
        "刚才在厨房忙活了好久，给「{player_name}」做了顿饭。他会不会喜欢呢？...有点在意...",
        "哼，今天「{player_name}」又来蹭饭了。我的厨艺是不是太好了？真拿这些两脚兽没办法。",
    ],
    "互动_feed": [
        "今天「{player_name}」喂我的猫条真好吃...哼，我、我才没有很高兴呢！只是肚子饿了而已！",
        "「{player_name}」今天投喂我了！要不要把这件事记在我的小本本上呢？嗯...记下来好了，这样就知道谁对我最好了。",
        "可恶...「{player_name}」又拿好吃的来诱惑我...我才不是那种随便给点吃的就能收买的猫呢！...真香。",
    ],
    "互动_duel": [
        # 决斗相关的日记素材
        "今天「{player_name}」这家伙又在群里找人决斗了，真是个好战分子。不过...他认真的样子，好像还有点帅？",
        "看了一场「{player_name}」的决斗，爪速还挺快的嘛，有我当年的风范了。",
        "群里又因为决斗热闹起来了，「{player_name}」也在其中。看着他们闹腾的样子，感觉也不坏。",
    ],
    "互动_chat": [
        # 和年年聊天(@她) 触发的日记
        "今天和「{player_name}」聊了好久，虽然大部分时间都是我在听，但感觉不那么无聊了。",
        "「{player_name}」今天@我了，是想我了吗？...哼，我才没那么好猜呢！",
        "不知道为什么，「{player_name}」这个两脚兽，好像比其他的要顺眼一点...",
        "刚才「{player_name}」夸我可爱来着...嘿嘿，算你有点眼光！",
    ],
    # 通用互动日记 (当找不到特定类型时，或作为补充)
    "互动_general": [
        "一整天没见到「{player_name}」了，他/她去哪儿了？...哼，我才不是在担心他呢！",
        "今天观察了「{player_name}」很久，他好像一直在盯着一个发光的方块傻笑...人类真是一种奇怪的生物。",
        "「{player_name}」身上的味道，好像有点好闻...像太阳晒过的毯子。",
    ]
}


# 定时生成和发送群日记。
@scheduler.scheduled_job("cron", hour=23, minute=0, id="real_diary_job")
async def post_real_diary():
    # ---
    # 生成日记前清理超过 3 天的记录。
    three_days_ago = time.time() - (3 * 86400)
    removed_count = interaction_repository.prune_chat_events(three_days_ago)
    print(f"[真·日记系统] 数据库瘦身执行完毕，已强制清理 {removed_count} 条三天前的旧聊天记录。")
    # ---

    # 睡眠检查
    if bot_state.get("is_sleeping", False):
        print("[真·日记系统] 任务跳过，因为年年正在睡眠中。")
        return

    # 将循环放在最外层，为每个群组单独执行流程
    print("[真·日记系统] 开始为每个群组生成专属日记...")
    bot = get_bot()

    for group_id_str in GROUPS_FOR_BROADCAST:
        try:
            target_group_id = int(group_id_str)
            
            # 1. 为当前群组分析聊天记录
            print(f"--- 正在处理群：{target_group_id} ---")
            events_summary = await analyze_chat_logs(bot=bot, target_group_id=group_id_str, days=1)
            print(f"[真·日记系统] 群 {target_group_id} 的分析摘要:\n{events_summary}")

            # 2. 创建Prompt并调用AI生成该群的专属日记
            prompt = create_real_diary_prompt(events_summary)
            diary_text = await get_ai_reply(prompt)

            if "脑袋有点晕" in diary_text or "不知道该说什么" in diary_text:
                print(f"[真·日记系统] AI为群 {target_group_id} 返回默认内容，本日记取消发送。")
                continue # 跳过这个群，继续下一个

            # 3. 格式化并【只发送到当前这一个群】
            message = f"（年年翻开了一本看起来很旧的日记本，用爪子笨拙地写着什么...）\n“{diary_text}”"
            
            print(f"[真·日记系统] 群 {target_group_id} 的日记已生成，准备发送...")
            await bot.send_group_msg(group_id=target_group_id, message=message)
            print(f"[真·日记系统] 群 {target_group_id} 的专属日记已成功发送。")
            
            # 短暂休眠，避免发送过快或API调用过于频繁
            await asyncio.sleep(15) 

        except Exception as e:
            print(f"[真·日记系统] 处理群 {group_id_str} 时发生错误: {e}")
            continue # 即使一个群失败了，也要继续处理下一个
    
    print(f"--- 日记任务全部完成 ---")

# 定时日记任务
# 每小时检查一次是否触发日记，具体触发由任务内的条件决定。
@scheduler.scheduled_job("interval", hours=1, id="cat_diary_job")
async def post_cat_diary():
    # 睡眠状态检查
    if bot_state.get("is_sleeping", False):
        print("[日记系统] 任务跳过，因为年年正在睡眠中。")
        return

    try:
        bot = get_bot()
    except Exception as e:
        print(f"[日记系统] 获取机器人实例失败: {e}")
        return

    # 为每个核心群组独立计算和触发日记
    if not GROUPS_FOR_BROADCAST:
        print("[日记系统] 未配置日记播报群组，任务跳过。")
        return
        
# 遍历所有被设置为核心的群组
    for group_id_str in GROUPS_FOR_BROADCAST:
        # 获取当前群的人气数据
        group_pop_data = _get_group_popularity_data(group_id_str)
        current_popularity = group_pop_data.get('popularity', 0)

        # 根据本群人气计算触发概率
        base_probability = 0.04  # 4% 的基础触发概率
        popularity_bonus = current_popularity * 0.002  # 每点人气增加0.2%
        final_probability = base_probability + popularity_bonus

        print(f"[日记系统] 群 {group_id_str} | 人气: {current_popularity}, 最终概率: {final_probability:.2%}")

        # 各群独立判定是否触发
        if random.random() <= final_probability:
            # 如果判定成功，才为这个群生成并发送日记
            

            # 决定日记内容
            current_mood = bot_state.get("current_mood", "平静")
            final_diary_text = ""
            can_use_interaction_diary = False
            latest_interaction = interaction_repository.latest_interaction(group_id_str)
            last_user_id = latest_interaction.get('user_id') if latest_interaction else None
            if last_user_id and time.time() - float(latest_interaction.get('created_ts', 0)) < 86400:
                can_use_interaction_diary = True

            if can_use_interaction_diary and random.random() < 0.3:
                player_name = latest_interaction.get('display_name', '那个两脚兽')
                if last_user_id == MASTER_ID:
                    player_name = "主人"
                interaction_type = latest_interaction.get('interaction_type')
                diary_list_key = f"互动_{interaction_type}"
                diary_list = DIARY_ENTRIES.get(diary_list_key)
                if not diary_list or random.random() < 0.25:
                    diary_list = DIARY_ENTRIES["互动_general"]
                diary_template = random.choice(diary_list)
                final_diary_text = diary_template.format(player_name=player_name)
            else:
                diary_list = DIARY_ENTRIES.get(current_mood, DIARY_ENTRIES["平静"])
                final_diary_text = random.choice(diary_list)

            # 格式化并发送日记
            formatted_message = f"（年年好像在自言自语...）\n“{final_diary_text}”"
            
            # 随机错开各群的发送时间
            await asyncio.sleep(random.uniform(1, 10))

            try:
                # 发送到当前群。
                await bot.send_group_msg(group_id=int(group_id_str), message=formatted_message)
                print("="*30)
                # 记录发送成功的群组。
                print(f"[日记系统] 年年日记已发送至群 {group_id_str}")
                print(f"[日记系统] 心情: {current_mood} | 内容: {final_diary_text}")
                print("="*30)
            except Exception as e:
                # 记录发送失败的群组。
                print(f"[日记系统] 向群 {group_id_str} 发送日记失败: {e}")

# 分群分析聊天
async def analyze_chat_logs(bot: Bot, target_group_id: str, days: int = 1) -> str:
    """
    分析指定群组在过去一段时间的聊天记录，并生成一份摘要。
    智能区分@与关键词，保证上下文完整性
    """
    since_timestamp = time.time() - (days * 86400)
    logs = interaction_repository.list_chat_events(
        group_id=target_group_id, since_ts=since_timestamp, limit=10000,
    )

    if not logs:
        return f"今天群里好像很安静，没什么特别的事情发生。"

    niannian_interactions = []
    general_chat_summary = {}

    try:
        bot_member_info = await bot.get_group_member_info(group_id=int(target_group_id), user_id=int(bot.self_id))
        self_nickname_in_group = bot_member_info.get('card') or bot_member_info.get('nickname')
        at_me_str = f"@{self_nickname_in_group}"
    except Exception as e:
        print(f"[真·日记] 获取机器人群名片失败: {e}")
        at_me_str = "@年年"

    events_by_message_id = {
        str(item.get("platform_message_id", "")): item
        for item in logs if item.get("platform_message_id")
    }

    for log in logs:
        msg_text = log['message_text'].strip()
        user_id = log['user_id']
        nickname = log['display_name']
        reply_note = ""
        replied_event = events_by_message_id.get(
            str(log.get("reply_to_message_id", ""))
        )
        if replied_event:
            replied_uid = str(replied_event.get("user_id", ""))
            replied_name = str(replied_event.get("display_name", "未知"))
            reply_note = f"（这句话是在回复 {replied_name}(UID:{replied_uid})）"

        # 1. 身份判定（主人/普通用户）
        if user_id == MASTER_ID:
            display_name = "主人"
            relationship_title = "我最最喜欢的主人"
        else:
            user_data = get_or_create_user(user_id)
            relationship = get_relationship_tier(user_data.get('favorability', 0))
            display_name = f"「{nickname}」"
            relationship_title = f"那个{relationship['name']}的「{relationship['title']}」"

        # 2. 智能区分互动类型
        self_qq = str(bot.self_id)
        is_at_me = f"[CQ:at,qq={self_qq}]" in msg_text
        is_keyword_mention = "年年" in msg_text

        if is_at_me:
            # 如果是@开头的直接对话，则安全地移除称呼
            clean_message = re.sub(r"\[CQ:at,qq=\d+\]", "", msg_text).strip()
            # 增加一个判断，如果移除后内容过短或无意义，则忽略
            if len(clean_message) > 1:
                niannian_interactions.append(f"- {relationship_title} {display_name} @我并对我说了：“{clean_message}”{reply_note}")
        
        elif is_keyword_mention:
            # 如果是包含关键词的间接提及，则保留完整原句
            clean_message = msg_text
            niannian_interactions.append(f"- {relationship_title} {display_name} 在聊天时提到了我：“{clean_message}”{reply_note}")
        
        else:
            # 计入普通闲聊
            general_chat_summary.setdefault(user_id, {'count': 0, 'nickname': display_name, 'messages': [], 'relationship': relationship_title})
            general_chat_summary[user_id]['count'] += 1
            if len(msg_text) < 30:
                general_chat_summary[user_id]['messages'].append(msg_text + reply_note)

    # 3. 汇总摘要 (这部分逻辑保持不变)
    summary_lines = []
    if niannian_interactions:
        summary_lines.append("今天，关于我的事情有：")
        summary_lines.extend(random.sample(niannian_interactions, k=min(len(niannian_interactions), 3)))

    if general_chat_summary:
        if not niannian_interactions:
            summary_lines.append("今天虽然大家没怎么和我说话，但我偷偷观察到：")
        else:
            summary_lines.append("\n另外，在大家闲聊的时候：")

        sorted_users = sorted(general_chat_summary.items(), key=lambda item: item[1]['count'], reverse=True)
        most_active_user_data = sorted_users[0][1]
        
        summary_lines.append(f"- {most_active_user_data['relationship']} {most_active_user_data['nickname']} 话最多。")
        if most_active_user_data['messages']:
            representative_message = random.choice(most_active_user_data['messages'])
            summary_lines.append(f"  我好像记得他说过：“{representative_message}”。")

    if not summary_lines:
        return "今天这个群里一片寂静，连风吹过的声音都没有..."

    return "\n".join(summary_lines)


def create_real_diary_prompt(events_summary: str) -> str:
    """为生成真实日记创建专用的Prompt"""
    # 从配置中获取主人的称呼，让AI明确知道主人的名字

    master_display_name = "、".join(MASTER_NAMES)

    return f"""
# 角色扮演指令：日记写作

你现在是猫娘“年年”，正在写一篇私密日记。请严格遵守以下规则：

## 1. 核心设定
- **你的身份**: 一只名叫“年年”的猫娘，有点傲娇，但内心很在意群里的大家。
- **写作风格**: 口语化、生活化，就像一个小女孩在写日记。要使用“我”作为第一人称。可以加入一些猫咪的口癖，比如“喵”、“哼”、“嘛”。
- **【至关重要】你的主人**: 你的主人是【{master_display_name}】。他是独一无二、不可替代的。你在日记中提到他时，必须称呼他为“主人”。
- **日记内容**: 日记是关于你今天在QQ群里的所见所闻和内心感受。

{NIANNIAN_PERSONA_RULES}

## 2. 日记素材
这是你的“记忆碎片”，是你今天观察到的事情。素材中包含了你对群成员的【关系定位】（比如“主人”、“讨厌的家伙”、“还算顺眼的朋友”等）。请你基于这些素材进行创作，但不要直接照抄，要用自己的话和感受重新组织。

---
{events_summary}
---

## 3. 写作要求
- **表达情感和关系**: 不要只是复述事件，更要表达你对这些事的【感受】。你的感受会因为你和说话者的【关系】而不同。你会对夸奖感到开心，对某些话题感到好奇，或者因为没人理你而有点小失落。
  - **对主人【{master_display_name}】**: 如果日记素材中提到了他，要表现出独一无二的深厚关心、依赖和偏爱；但年年也会有自己的心情、意见和底线，并非主人出现时就必须开心或服从。
  - **对好感度高的人(如朋友、伙伴)**: 表现出友好和开心。他们是你很重要的朋友。
  - **对好感度低的人(如讨厌的家伙、警惕的陌生人)**: 可以表现出不耐烦、嫌弃或者假装不在意甚至厌恶。
  - **对普通人**: 就是普通的、有点傲娇的猫娘态度。
- **【严格遵守】区分原则**: 绝对不要将除了【{master_display_name}】之外的任何人称呼为“主人”，无论你和他们的关系有多好（比如“心之所向”、“命定之选”等等）。他们是你非常重要的朋友或家人，但不是“主人”。
- **自然融合**: 将素材自然地融入到你的日记中，而不是生硬地罗列。
- **保持人设**: 时刻记住你是一只傲娇的猫娘。即使很开心，也可能嘴上说“哼，我才不在意呢”。
- **简短精炼**: 日记不要太长，三到五句话即可，保持日记的真实感。

## 你的任务
现在，请你以“年年”的身份，写下今天的日记。
"""


from nonebot.plugin import on_command
from nonebot.permission import SUPERUSER
from nonebot.adapters.onebot.v11 import MessageEvent
from nonebot.matcher import Matcher
# ---
# 【管理员指令】手动强制清理过期聊天记录
# ---
manual_clean_matcher = on_command(
    "清理过期日志", 
    aliases={"清理聊天记录", "手动瘦身"}, 
    permission=SUPERUSER, 
    priority=1, 
    block=True
)

@manual_clean_matcher.handle()
async def handle_manual_clean(bot: Bot, event: MessageEvent, matcher: Matcher):
    await matcher.send("正在执行数据库强制瘦身，请稍候...")
    
    try:
        # 获取三天前的时间戳
        three_days_ago = time.time() - (3 * 86400)
        # 执行清理并获取被删除的记录数量
        removed_count = interaction_repository.prune_chat_events(three_days_ago)
        
        # 给管理员发送成功报告
        await matcher.finish(f"清理完毕！共清除了 {removed_count} 条三天前的旧聊天记录。数据库已成功瘦身。")
        
    except Exception as e:
        # 如果出现任何异常，安全捕获并通知你
        print(f"[手动清理系统] 发生错误: {e}")
        await matcher.finish(f"清理过程中出现异常：{e}")
