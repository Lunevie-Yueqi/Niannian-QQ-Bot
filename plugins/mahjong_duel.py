import random
import asyncio
from nonebot import on_command
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message

# ---
# 麻将决斗随机文本库
# ---
MAHJONG_DUEL_TEXTS = {
    # 1. 挑战阶段文本
    "CHALLENGE": {
        "INITIATE": [
            "喵！{challenger} 把 {wager} 小鱼干拍在了牌桌上，眼神灼灼地看着 {opponent}！荣誉与财富的对决，即将开始！",
            "“哼哼，就用这场麻将决斗来决定今天下午茶的小鱼干归属吧！” {challenger} 向 {opponent} 发起了赌上 {wager} 小鱼干的挑战！",
            "风声鹤唳，杀气弥漫！{challenger} 指名挑战 {opponent}，赌注是 {wager} 条肥美的小鱼干！这场对决，你敢应吗！",
            "年年叼着一根小鱼干，宣布道：“世纪对决！挑战者 {challenger}，以 {wager} 小鱼干为赌注，向被挑战者 {opponent} 发起一局胜负！”",
            "“我看到啦！我看到啦！” 年年兴奋地绕着牌桌跑来跑去，“{challenger} 用 {wager} 个小鱼干作为战书，向 {opponent} 发起了麻将决斗！”"
        ],
        "PROMPT": [
            "{opponent}，你听到了吗？有人在呼唤你的名字！接受这场命运的对局吗？（请在60秒内回复‘接受’或‘拒绝’）",
            "喵~！{opponent}，牌桌已经为你备好，对手正在等你。要来玩一把吗？（请在60秒内回复‘接受’或‘拒绝’）",
            "被指名的雀士 {opponent}，你的对手在等待你的回应。是战，是退？（请在60秒内回复‘接受’或‘拒绝’）"
        ],
        "ACCEPT": [
            "“正合我意！” {opponent} 接受了挑战！两位雀士已经就坐，空气中充满了紧张的气息！",
            "喵！棋逢对手！{opponent} 爽快地应战了！大战一触即发！",
            "“放马过来喵！” {opponent} 毫不示弱地接受了挑战！赌上小鱼干的尊严之战，即将上演！"
        ],
        "REJECT": [
            "呜...{opponent} 似乎另有要事，婉拒了这场对决。牌桌边的年年感到一丝寂寞。",
            "“今天不行喵。”{opponent} 摇了摇头，拒绝了挑战。{challenger} 只好把小鱼干又揣回了兜里。",
            "{opponent} 摆了摆手，表示心领了，但今天不是对决的好时机。挑战者 {challenger} 的战意无处安放。"
        ],
        "TIMEOUT": [
            "等待了许久，{opponent} 都没有回应...年年等到都快睡着了...zzz...",
            "看起来 {opponent} 暂时不在呢。这次的决斗只好取消了喵。",
            "也许是风太大，{opponent} 没有听到挑战的呼唤。本次决斗自动取消了。"
        ]
    },

    # 2. 游戏开局文本
    "GAME_START": [
        "东风吹，战鼓擂！东一局，庄家为 {player}！牌局，正式开始！",
        "随着清脆的骰子声落下，牌墙被砌起。命运的对决，就此拉开序幕！",
        "年年亲自洗牌！“哗啦哗啦——” 好了，对局开始！祝两位都有好运气喵！",
        "年年将骰子抛出，点数决定了开门位置。{player} 作为庄家，率先打出了第一张牌！",
        "“对局开始！” 年年一声令下，两位雀士同时伸手，从牌山中取走了自己的起始手牌。战斗的序曲已经奏响！"
    ],

    # 3. 牌局进展文本（核心随机池）
    "MID_GAME": {
        # 权重最高的普通事件
        "GENERIC_PROGRESS": [
            "牌局静静地进行着，桌面上牌来牌往，两位选手都在紧张地构筑手牌。",
            "一巡、又一巡...牌山在逐渐变矮，战局也愈发扑朔迷离。",
            "双方都打出了安全牌，场面一时间陷入了寂静的对峙。",
            "年年舔了舔爪子，认真地观察着牌局的走向。",
            "{player} 摸起一张牌，眉头微微一皱，似乎并不合意。",
            "{player} 果断地切出了一张牌，毫不拖泥带水！",
            "牌桌上，清脆的麻将碰撞声此起彼伏，像是在演奏一曲紧张的乐章。",
            "{player} 思考了片刻，从手牌中选择了一张看起来很危险的牌打了出去！真是大胆！",
            "场上的气氛越来越紧张，连年年都屏住了呼吸，不敢发出一点声音。",
            "{player} 的眼神飞快地扫过牌河与对手的表情，似乎在计算着什么。"
        ],
        # 权重次之的关键事件
        "KEY_EVENT": [
            "喵！是宝牌指示牌！这张牌的下一张会是什么呢？",
            "玩家 {player} 摸到了【赤五筒】！手牌的价值瞬间提升了！",
            "好机会！玩家 {player} 果断地‘碰’了对手打出的牌，手牌向胜利又迈进了一步！",
            "玩家 {player} ‘吃’！他将上家打出的牌收入囊中，流畅地组成了一个顺子！",
            "玩家 {player} ‘杠’！杠上会开花吗？所有人的心都提到了嗓子眼！",
            "“立直！” 玩家 {player} 将立直棒放在桌上，宣言听牌！空气瞬间凝固了！胜负在此一举！",
            "危险！{player} 打出了一张生张！这张牌会点燃战火，还是会安全地躺入牌河？",
            "绝张！牌河里已经出现了三张同样的牌，而 {player} 刚刚打出了最后一张！真是惊险！"
        ],
        # 权重最低的年年特殊解说（包含性格与背景）
        "NIAN_NIAN_COMMENTARY": [
            # 可爱 & 贪吃
            "（年年看到桌上的【一筒】，小声嘀咕：‘这个圆圆的，好像我昨天偷吃的小鱼干饼干...’）",
            "（桌上打出了一张绿油油的【发】，年年忍不住凑过去闻了闻，‘喵~是猫薄荷的味道！好上头~’）",
            "（看到一串【索子】，年年仿佛看到了美味的烤鱼串，不争气地咽了咽口水。）",
            "（{player} 打出了一张【白板】，年年心想：‘真干净的牌呀，像一块还没被小鱼干弄脏的白盘子。’）",
            "（赌注的小鱼干在盘子里闪闪发光，年年偷偷地瞄了一眼，然后迅速把视线移回牌局，假装自己一点也不在意。）",
            # 善良
            "（牌局似乎进入了僵局，年年走到 {player} 的身边，用尾巴轻轻扫了扫他的手背，像是在无声地打气。）",
            "（看到一张被丢弃的【九万】，年年想起了以前在街角喂过的一只同样温顺的老猫，眼神变得温柔起来。）",
            "（{player} 看起来有些苦恼，年年很想跳到他怀里蹭一蹭，但又怕打扰到对局，只好在旁边急得直摇尾巴。）",
            "（“加油呀...两边都加油喵...” 年年用几乎听不见的声音为两位玩家鼓劲，她希望每个人都能玩得开心。）",
            # 背景故事线索
            "（桌上出现了一排规律的数字牌【二三四】，年年眼中闪过一丝不易察觉的迷茫...‘...排序...完成...’ 她小声地、机械地念叨了一句，然后像是惊醒一样甩了甩头。）",
            "（玩家打出了一张【幺鸡】，上面的图案让年年想起了某个冰冷的、印着条形码的东西...她不自觉地抱紧了自己的尾巴，不想再回忆起那些事。）",
            "（玩家碰牌的瞬间，清脆的碰撞声让年年缩了一下脖子。一瞬间，她好像回到了一个只有金属和玻璃的房间，那里总是很响，很冷...）"
        ]
    },

    # 4. 游戏结束文本
    "GAME_END": {
        "RON_WIN": [ # 荣和
            "就是现在！玩家 {winner} 的眼中闪过一道精光，他等的就是这张牌！和了！",
            "“我胡了！” 玩家 {winner} 推倒手牌，截胡了 {loser} 的关键一张！真是完美的伏击！",
            "雷光一闪！{loser} 打出的牌成为了点燃胜利的火种！{winner} 荣和得手！"
        ],
        "TSUMO_WIN": [ # 自摸
            "海底捞月！玩家 {winner} 从牌山底部摸到了最后一张希望！是自摸！完美的一击！",
            "命运的眷顾！玩家 {winner} 摸到了梦寐以求的一张牌，达成了门前清自摸和！",
            "“自摸！” {winner} 的声音不大，但却足以震撼全场！他微笑着展示了自己的手牌，一切尽在掌握！"
        ],
        "RYUUKYOKU": [ # 流局
            "牌山见底，无人和牌！本局流局，双方平手！",
            "可惜！最后一张牌也未能点燃战火，只能等待下一次对决了喵。",
            "两位玩家都展现了铁壁般的防守，最终牌局以荒牌流局告终。也是一种和平呢喵~"
        ]
    },

    # 5. 结果宣布文本
    "RESULTS": {
        "HAND_ANNOUNCEMENT": "摊牌！{winner} 的役种为：【{yaku_list}】，共计 {han} 番 {fu} 符！是一手漂亮的牌呢喵！",
        "PAYOUT": "战斗结束！{wager} 小鱼干已经从 {loser} 的口袋飞入 {winner} 的背包啦！恭喜胜利！",
        "LOSER_CONSOLATION": [
                "没关系喵，{loser}！胜败乃兵家常事，下次努力把小鱼干赢回来就好啦！年年相信你！",
                "别灰心嘛 {loser}，能和这样的对手打成这样已经很厉害了！年年给你一个摸头的安慰！",
                "虽然这次输了，但是过程很精彩呀，{loser}！下次一定能把小鱼干赢回来的！"
        ],
        "TIE_PAYOUT": "是平局呢！{wager} 小鱼干已经原路返回，谁也没有损失，可喜可贺，可喜可贺~"
    }
}

# 注册指令
mahjong_duel_matcher = on_command("麻将决斗", aliases={"一局胜负"}, priority=5, block=True)

# 存储正在进行的决斗信息
active_duels = {}

@mahjong_duel_matcher.handle()
async def handle_mahjong_duel(bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()):
    # 步骤 1: 解析参数并发起挑战
    # 读取挑战双方和赌注，等待对方接受。
    # ...
    # 挑战接受后的结算。
    challenger_id = event.user_id
    opponent_id = ... # 从@消息中获取
    wager = ... # 从参数中获取
    
    # 步骤 2: 模拟对局过程
    # 2.1. 宣布开局
    start_text = random.choice(MAHJONG_DUEL_TEXTS["GAME_START"])
    # 随机决定庄家
    players = [challenger_id, opponent_id]
    random.shuffle(players)
    dealer_name = ... # 获取庄家昵称
    await mahjong_duel_matcher.send(start_text.format(player=dealer_name))
    await asyncio.sleep(random.uniform(2, 4))

    # 2.2. 循环生成牌局进展事件
    # 模拟 5-8 个事件来构建对局的紧张感
    for _ in range(random.randint(5, 8)):
        # 设计一个带权重的随机选择，让普通事件更常见，特殊解说更稀有
        event_type = random.choices(
            population=["GENERIC_PROGRESS", "KEY_EVENT", "NIAN_NIAN_COMMENTARY"],
            weights=[0.65, 0.3, 0.05], # 65%普通, 30%关键, 5%特殊
            k=1
        )[0]
        
        # 随机选择一个玩家作为事件主语
        active_player_name = ... # 获取随机一位玩家的昵称
        
        event_text = random.choice(MAHJONG_DUEL_TEXTS["MID_GAME"][event_type])
        await mahjong_duel_matcher.send(event_text.format(player=active_player_name))
        await asyncio.sleep(random.uniform(2.5, 5))

    # 步骤 3: 决定并宣布胜负
    # 随机决定一个胜者和一个败者 (或平局)
    # 95% 概率有胜负, 5% 概率流局
    if random.random() < 0.95:
        winner_id, loser_id = random.choice([(challenger_id, opponent_id), (opponent_id, challenger_id)])
        winner_name = ... # 获取胜者昵称
        loser_name = ... # 获取败者昵称

        if random.random() < 0.7: # 70% 概率是荣和（更有戏剧性）
            win_type_text = random.choice(MAHJONG_DUEL_TEXTS["GAME_END"]["RON_WIN"])
            await mahjong_duel_matcher.send(win_type_text.format(winner=winner_name, loser=loser_name))
        else: # 30% 概率是自摸
            win_type_text = random.choice(MAHJONG_DUEL_TEXTS["GAME_END"]["TSUMO_WIN"])
            await mahjong_duel_matcher.send(win_type_text.format(winner=winner_name)) # 只替换 winner 占位符

        await asyncio.sleep(2)
        
        # 随机生成一个看起来合理的役种列表和番数
        # (这是一个辅助函数，需要另外实现，例如 random_yaku_generator() )
        yaku_list, han, fu = random_yaku_generator() 
        
        # 宣布结果
        hand_text = MAHJONG_DUEL_TEXTS["RESULTS"]["HAND_ANNOUNCEMENT"].format(winner=winner_name, yaku_list=", ".join(yaku_list), han=han, fu=fu)
        await mahjong_duel_matcher.send(hand_text)
        await asyncio.sleep(1)
        
        payout_text = MAHJONG_DUEL_TEXTS["RESULTS"]["PAYOUT"].format(winner=winner_name, loser=loser_name, wager=wager)
        await mahjong_duel_matcher.send(payout_text)

        # 数据库操作：更新小鱼干数量
        # ...

        consolation_text = random.choice(MAHJONG_DUEL_TEXTS["RESULTS"]["LOSER_CONSOLATION"])
        await mahjong_duel_matcher.send(consolation_text.format(loser=loser_name))

    else: # 流局情况
        tie_text = random.choice(MAHJONG_DUEL_TEXTS["GAME_END"]["RYUUKYOKU"])
        await mahjong_duel_matcher.send(tie_text)
        await asyncio.sleep(2)
        tie_payout_text = MAHJONG_DUEL_TEXTS["RESULTS"]["TIE_PAYOUT"].format(wager=wager)
        await mahjong_duel_matcher.send(tie_payout_text)


def random_yaku_generator():
    
    yakus = {
        "立直": (1, 30), "断幺九": (1, 30), "门前清自摸和": (1, 30), "平和": (1, 20),
        "一杯口": (1, 30), "役牌：中": (1, 20), "役牌：发": (1, 20), "役牌：白": (1, 20),
        "三色同顺": (2, 30), "一气通贯": (2, 30), "混全带幺九": (2, 30),
        "七对子": (2, 25), "对对和": (2, 40), "三暗刻": (2, 50),
        "混一色": (3, 30), "纯全带幺九": (3, 40), "二杯口": (3, 50)
    }
    # 稀有大牌，出现概率较低
    rare_yakus = {
        "清一色": (6, 40), "国士无双": (13, 0), "四暗刻": (13, 60), "大三元": (13, 0)
    }

    chosen_yakus = []
    total_han = 0
    total_fu = 20 # 基础符

    # 极小概率出现超级大牌（役满）
    if random.random() < 0.03: # 3% 的概率出现役满
        yaku_name = random.choice(list(rare_yakus.keys()))
        chosen_yakus.append(yaku_name)
        total_han = rare_yakus[yaku_name][0]
        total_fu = rare_yakus[yaku_name][1]
    else:
        # 正常情况，组合1-4个普通役种
        num_yakus = random.randint(1, 4)
        # 使用 sample 避免重复选择
        chosen_yaku_names = random.sample(list(yakus.keys()), min(num_yakus, len(yakus)))
        
        # 确保逻辑自洽，比如有平和一般没有对对和
        if "平和" in chosen_yaku_names and "对对和" in chosen_yaku_names:
            chosen_yaku_names.remove("对对和")

        chosen_yakus.extend(chosen_yaku_names)
        
        for yaku in chosen_yakus:
            han, fu = yakus[yaku]
            total_han += han
            total_fu += fu
    
    # 符数向上取整到10
    total_fu = -(-total_fu // 10) * 10 
    
    # 防止番数过低
    if total_han == 0 and not chosen_yakus:
        return ["断幺九"], 1, 30

    return chosen_yakus, total_han, total_fu