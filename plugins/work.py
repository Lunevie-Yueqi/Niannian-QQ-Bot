import random
import time
import asyncio
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment, Message
from nonebot.params import CommandArg
from common.data_manager import log_item_stats, produce_item, consume_item
from common.data_manager import consume_item_durability

from common.data_manager import get_or_create_user, db, User, increase_daily_popularity, update_user_assets_hybrid, get_group_blessing_effect
from common.config import bot_state, save_bot_state
from plugins.achievements import grant_achievement
from common.time_wheel_rules import work_cooldown_multiplier
from common.greenhouse_rules import record_greenhouse_source_progress
# 打工系统核心设定
WORK_COOLDOWN = 26000  # 冷却时间，单位秒 (10小时)
BASE_REWARD_MIN = 15  # 基础最低奖励
BASE_REWARD_MAX = 30  # 基础最高奖励

# 打工任务与台词库
# 结构: "工作ID": {"name": "工作名称", "start": ["开始文本"], "end": ["结束文本"], "event": {"chance": 概率, "text": ["事件文本"], "bonus": 额外奖励}}
WORK_JOBS = {
    "convenience_store": {
        "name": "便利店帮工",
        "start": [
            "“哼，要不是老板给了三倍的小鱼干，我才不来这种地方呢！” 年年有些不情愿地套上了一件便利店的围裙，开始帮你理货。",
            "你和年年被拜托来看管一下午的便利店。她对收银机和扫码枪充满了好奇，在你身边窜来窜去。",
            "“欢迎光临...喵...” 年年有气无力地学着电视里的样子打招呼，但很快就觉得无聊，开始玩起了自己的尾巴。"
        ],
        "end": [
            "“终于结束了！累死我了...” 年年脱下围裙，伸了个大大的懒腰。“这是你的报酬，快收好，我要去休息了！”",
            "老板回来后，对你们的工作非常满意，笑眯眯地递给了你们一个装满小鱼干的信封。",
            "结算工资的时候，年年以“监督费”的名义，理直气壮地从你的报酬里抽走了几条！"
        ],
        "event": {
            "chance": 0.2, # 20%概率触发
            "text": [
                "一位老奶奶颤颤巍巍地走进来，年年立刻跑过去扶住了她，还帮她找到了想要的商品。老奶奶开心地多给了几条小鱼干作为感谢！",
                "店里进了一只小偷！在你还没反应过来时，年年像一道闪电冲了出去，用喵喵拳把他打得落花流水！老板为了感谢你们，给了额外的奖励！",
                "本地的街头混混来收保护费，嚣张地掀翻了货架。你还没出手，年年突然气场全开，眼神凌厉，一套“喵喵无影爪”直接把混混头子挠得抱头鼠窜！混混们当场滑跪，尊称年年为“东区喵大姐”。老板激动地塞给你们一个大大的红包！"
            ],
            "bonus": (10, 20) # 额外奖励10-20条
        },
        "mood_effect": {
            "type": "lazy",
            "potency": 0.35 # 35%概率触发慵懒
        }
    },
    "cat_cafe": {
        "name": "猫咖服务员",
        "start": [
            "“这里...就是天堂吗？” 年年看着咖啡店里各式各样的猫咪，眼睛里冒出了星星，几乎忘了自己是来打工的。",
            "你和年年成为了猫咖的临时服务员。你的任务是服务客人，而年年的任务是...被客人服务？",
            "“不许摸！那里是我的地盘！” 年年很快就和店里的“原住民”们为了一个纸箱子打成了一片（物理）。"
        ],
        "end": [
            "打工结束，年年身上沾满了其他猫的毛，但看起来心满意足。“哼，虽然很累，但跟这些凡猫交流一下也不错。”",
            "因为年年太受欢迎了，店长给你们包了一个大大的红包，还送了店里最好的猫罐头！",
            "你累得筋疲力尽，而年年却被客人们喂得肚子滚圆。她拍了拍肚皮，满意地把你的工钱递给了你。"
        ],
        "event": {
            "chance": 0.15,
            "text": [
                "一位客人不小心把咖啡洒了，年年立刻叼来纸巾，还用爪子拍了拍客人的手以示安慰。客人大受感动，给了非常多的小费！",
                "店里最凶的那只布偶猫今天心情不好，谁都不让碰。年年走过去，和它用猫语交流了一番，竟然成功安抚了它！店长惊呆了！"
            ],
            "bonus": (15, 25)
        },
        "mood_effect": {
            "type": "healing",
            "potency": 0.5 # 50%的较高概率触发心情变好
        }
    },
    "evil_scientist_lab": {
        "name": "邪恶科学家的“志愿者”",
        "start": [
            "“你确定我们要给这个怪人打工吗？他看我的眼神好像在看实验材料...” 年年躲在你身后，只露出一只眼睛警惕地盯着那个穿着白大褂、神经质地笑着的万博士。",
            "你们被万博士以“高额报酬”诱骗进了他的地下实验室。他交给你们的任务是...给一只巨大的、黏糊糊的触手怪物喂食。“别担心，”博士推了推眼镜，“它今天心情不错，应该不会吃掉你们。”",
            "“听好了，你们的任务就是把这些发着绿光的液体分类装好，” 万博士阴沉地笑着，“如果打碎了...哼哼，后果自负。” 年年浑身的毛都快炸起来了。"
        ],
        "end": [
            "“快走快走！再也不要来这个鬼地方了！” 年年拽着你的衣角，头也不回地逃离了实验室，直到确认安全才停下来大口喘气。",
            "万博士似乎对你们的表现很满意，从一个看起来就很可疑的铁箱里丢给你们一个沉甸甸的袋子，然后砰的一声关上了门。",
            "“这是你们的报酬，两脚兽。下次还有‘有趣’的实验，我会再联系你们的...” 听着万博士的怪笑，年年拉着你飞也似地跑了。"
        ],
        "event": {
            "chance": 0.25,
            "text": [
                "一个装有未知药剂的烧瓶意外打碎了！你感觉头晕目眩，但年年反应迅速，立刻把你拖到了通风口！“笨蛋！都说了要小心一点！” 她一边骂你，一边却用尾巴紧紧护着你。万博士因为你们没有毁掉他的“杰作”，给了额外的封口费。",
                "那只触手怪物突然变得狂暴！就在它要砸向你们时，年年不知从哪叼来一个猫薄荷玩具丢了过去，怪物瞬间安静下来，抱着玩具蹭来蹭去。万博士惊讶地看着这一幕，给了你们一笔“研究经费”。"
            ],
            "bonus": (5, 15),
            "item_reward": {
                "name": "神秘的种子",
                "chance": 0.3
            }
        },
        "mood_effect": {
            "type": "stressful", # 这是一个负面效果的工作
            "potency": 0.3 # 30%概率触发心情变差
        }
    },
    "artist_model": {
        "name": "画家的模特",
        "start": [
            "“本、本猫娘才不是因为那盘顶级猫饭才答应来当模特的！” 年年有些脸红地摆出一个自认为很高傲的姿势，但尾巴却诚实地摇来摇去。",
            "一位画家被年年高贵的气质所吸引，重金邀请她来当模特。你则作为经纪人兼铲屎官陪同在她身边。",
            "“保持这个姿势！对，就是这样！” 画家兴奋地指挥着，而年年则努力忍住追逐画笔的冲动，喉咙里发出咕噜咕噜的声音。"
        ],
        "end": [
            "工作结束，年年伸了个懒腰，优雅地跳下画台。“哼，能画下本猫娘的身姿，是那个两脚兽的荣幸。”",
            "画家对今天的作品非常满意，不仅支付了全额的报酬，还额外送了你和年年一人一顶可爱的贝雷帽。",
            "你拿到了工钱，而年年得到了那盘说好的顶级猫饭，吃得心满意足，连嘴角的饭粒都忘了擦。"
        ],
        "event": {
            "chance": 0.2,
            "text": [
                "一只蝴蝶不合时宜地飞进了画室，年年瞬间破功，追着蝴蝶满屋子乱跑！画家灵感迸发，迅速画下这充满动感的一幕，并称之为《生命力》，给了你们额外奖金！",
                "在你打瞌睡的时候，年年偷偷跑到你身边，用她的小肉垫帮你调整了一下睡姿，还把自己的小毯子分了一半给你盖上。这一幕被画家看到了，他被年年的温柔打动，给了你们一份“温情红包”。"
            ],
            "bonus": (15, 25)
        },
        "mood_effect": {
            "type": "healing",
            "potency": 0.4 # 40%概率触发
        }
    },
    "movie_extra": {
        "name": "电影临时演员",
        "start": [
            "“本猫娘可是天生的演员！看着吧，奥斯卡小金鱼都是我的！” 年年站在片场，对着镜头自信地宣布。虽然她的角色只是一只路过的猫。",
            "一个剧组正在拍一部关于城市的电影，需要一只“看起来很有灵性的猫”作为背景板。你立刻推荐了年年。",
            "导演让年年从镜头前走过。她却在走到一半时停了下来，优雅地舔了舔爪子，给了镜头一个完美的特写，导演惊为天猫！"
        ],
        "end": [
            "“呼，演戏真累。不过本猫娘的表现一定是全场最佳！” 年年得意地扬起了下巴，向你索要报酬。",
            "导演对年年的“即兴表演”大加赞赏，不仅多给了片酬，还热情邀请她加入续集的拍摄。",
            "领到工资后，年年立刻拖着你去买了明星同款的墨镜，戴上后在片场到处溜达，享受着工作人员的注目礼。"
        ],
        "event": {
            "chance": 0.15,
            "text": [
                "电影的男主角是个怕猫的人！轮到年年出场时，他吓得台词都忘了。年年叹了口气，走过去用头蹭了蹭他的裤腿，男主角竟然奇迹般地放松了下来！为了感谢年年的“心理治疗”，他自掏腰包给了你们一个大红包！",
                "剧组的道具小鱼干不小心掉了一地，年年立刻发挥巡逻的本能，把每一条都找了回来，并整齐地码放在导演面前，一条都没少！剧组为了感谢她，把那些道具小鱼干（真的）都送给了她！",
                "剧组的当红流量小生嫌弃盒饭不好吃正在大发脾气。年年端着一碗猫饭路过，停下脚步，给了他一个历经沧桑、三分讥笑的“王之蔑视”。这绝妙的破碎感和上位者气场震惊了全场！导演当场拍板给年年加戏，小生羞愧难当，你们的片酬直接翻倍！"
            ],            "bonus": (20, 30)
        },
        "mood_effect": {
            "type": "proud",
            "potency": 0.3 # 30%概率触发
        }
    },
    "shrine_maiden_apprentice": {
        "name": "见习小巫女",
        "start": [
            "“穿上这身衣服感觉...神力涌上来了！” 年年穿着一身迷你的巫女服，拿着一把小小的扫帚，煞有介事地开始打扫神社的庭院。",
            "神社的宫司爷爷看年年很有灵气，便邀请你们来体验一天巫女的工作，帮忙打扫和接待香客。",
            "“喵~欢迎光临...不对不对，” 年年努力模仿着正式巫女的样子，但看到香客的逗猫棒，还是忍不住扑了过去。"
        ],
        "end": [
            "“哼，看来就算是在神明的地盘，本猫娘也是最受欢迎的！” 年年看着香客们供奉给她的（猫条）贡品，满意地了点头。",
            "宫司爷爷笑眯眯地递给你们报酬，还送了你们两个开过光的“交通安全”御守，据说对猫和人都有效。",
            "一天的工作结束了，你感到身心都被净化了。而年年则在神社的房顶上睡着了，嘴角还挂着一丝满足的微笑。"
        ],
        "event": {
            "chance": 0.1,
            "text": [
                "一位为自家走失的猫咪祈福的少女在神社里哭泣，年年走过去，用爪子拍了拍她的手，然后突然跑开，不久后竟然领着一只迷路的猫回来了！原来正是少女走失的爱猫！少女激动地给了你们大笔的谢礼！",
                "你们在清扫仓库时，发现了一个布满灰尘的旧箱子，里面竟然藏着传说中能听懂猫语的“猫眼石”！虽然最后被宫司爷爷收回去了，但他还是给了你们一笔丰厚的“发现奖金”。"
            ],
            "bonus": (25, 35)
        },
        "mood_effect": {
            "type": "healing",
            "potency": 0.6 # 60%的最高概率触发
        }
    },
    "deep_sea_salvager": {
        "name": "深海打捞员",
        "start": [
            "你手持【海王的信物】，感觉能听懂海浪的低语。你和年年乘坐一艘特制的潜水器，向着幽深的马里亚纳海沟进发...“好、好黑...你可要保护好我喵！”年年穿上了一件小小的潜水服，紧张地抓着你的袖子。",
            "信物指引着你们来到一处沉船遗迹。年年发挥猫的本能，在漆黑的船舱里灵活穿梭，帮你寻找着可能存在的宝藏。",
            "“这下面...有好东西的预感！”年年指了指一处被珊瑚覆盖的区域，你们开始小心翼翼地进行挖掘工作。"
        ],
        "end": [
            "潜水器缓缓上浮，看着舱内堆满的古老财宝，年年露出了财迷的微笑。“哼哼，大海的宝藏，终究还是属于本猫娘的！”",
            "回到岸上，你们清点着这次的收获。古老的金币，镶嵌着珍珠的盒子...每一次深海作业都像是一次奇妙的冒险。",
            "“这次干得不错，下次我们去挑战更深的地方吧！”年年拍了拍你的肩膀，俨然一副资深探险家的模样。"
        ],
        "event": {
            "chance": 0.25, # 25%的较高事件概率
            "text": [
                "一只巨大的章鱼突然出现，用触手卷住了潜水器！就在危急时刻，年年对着它“喵”了一声，章鱼竟然停止了攻击，还用触手指向了一个隐藏的宝箱，似乎是在示好！",
                "你们在清理一个船长室时，发现了一张古老的海图，上面标记着传说中的“猫托邦”的位置！虽然地图很快就在海水中溶解了，但这个秘密已经深深印在了你们心里。",
                "信物突然发出强烈的光芒，驱散了周围的黑暗，一只美丽的、全身由水构成的“水元素猫”出现在你们面前，它往你们的打捞袋里塞了一把亮闪闪的东西后便消失了。",
                "一个开着豪华镀金潜艇的财阀少爷嘲笑你们的破旧潜水器：“穷酸佬，深海不是你们该来的地方！”你歪嘴一笑，冷哼一声，将【海王的信物】贴在舷窗上。刹那间，万丈狂澜平息，一只存活了千年的深海巨渊龙龟缓缓上浮，只为托起你们的潜水器！财阀少爷吓得当场尿裤子，连连磕头求饶。年年踩在龙龟背上，用看垃圾的眼神瞥了他一眼：“哼，区区凡人，也敢对我家两脚兽大呼小叫！”"
            ],
            "bonus": (300, 700), # 极高的事件奖励
            "item_reward": { 
                "name": "古老的金币", # 新的、可出售的物品
                "chance": 0.9 # 触发事件后，90%概率获得
            }
        },
        "mood_effect": {
            "type": "anxious",
            "potency": 0.3
        }
    },
    "jewelry_apprentice": {
        "name": "珠宝店学徒",
        "start": [
        "“哼，要不是看在这枚徽章的面子上，那个臭屁老板才不会让我们进来呢！” 年年帮你扶正了鉴定用的目镜，小声嘀咕着。",
        "你向珠宝店老板出示了【失落的鉴定师徽章】，他惊讶地张大了嘴，立刻恭敬地请你们进了里屋，开始了一天的工作。",
        "“闪闪发光的东西...” 年年趴在柜台上，眼睛一眨不眨地盯着那些宝石，尾巴尖兴奋地微微颤抖。"
    ],
    "end": [
        "一天的工作结束了，老板对你的眼光赞不绝口，不仅给了丰厚的报酬，还允许你带走几块“边角料”作为练习材料。",
        "“累死我了，眼睛都快看花了...” 年年打了个哈欠，把一个沉甸甸的钱袋丢给你，“快数数，看看有没有被克扣！”",
        "结算工资时，老板神秘地对你说：“不愧是‘猫眼大师’的继承人，你的眼睛里有光。”"
    ],
    "event": {
        "chance": 0.2, # 20%的事件概率
        "text": [
            "一位贵妇人拿着一枚据说是祖传的宝石来鉴定，你发现那其实是一块不值钱的玻璃！在你和老板不知所措时，年年跳上柜台，对着宝石“喵”了一声，然后一脸嫌弃地走开。贵妇人竟恍然大悟，为自己的愚蠢支付了双倍的鉴定费作为感谢！",
            "一块巨大的原石被运了进来，所有人都看不出所以然。年年绕着石头走了一圈，然后用爪子在某个地方敲了敲。老板顺着那里切开，竟然发现里面是极为罕见的“星光蓝宝石”！",
            "一个暴发户拿着假钻戒对你颐指气使：“懂不懂行啊你这穷打工的？”你歪嘴一笑，三分讥笑四分漫不经心，将【失落的鉴定师徽章】拍在桌上。老板见状大惊失色，当场九十度鞠躬：“恭迎首席鉴定师归位！”暴发户吓得连滚带爬。年年在一旁得意地挺起胸膛：“哼，知道我家两脚兽的厉害了吧！”"
        ],
        "bonus": (150, 280), # 极高的事件额外奖励
        "item_reward": { # 事件有概率获得特殊物品
            "name": "未加工的宝石",
            "chance": 0.8 # 触发事件后，有80%概率获得
            }
        },
        "mood_effect": {
            "type": "satisfied",
            "potency": 0.4
        }
    },
    "library_organizer": {
        "name": "图书馆管理员",
        "start": [
            "“嘘...这里要安静...” 年年学着管理员的样子，把爪子竖在嘴边，但她自己的尾巴却不耐烦地扫来扫去。",
            "你们的任务是把被借阅过的书放回原位。年年对那些高高的书架很感兴趣，一下子就爬到了顶上。",
            "一个小朋友在图书馆里大声喧哗，年年立刻跑过去，用最凶的表情“喵”了一声，成功让他安静了下来。"
        ],
        "end": [
            "整理完最后一本书，年年打了个大大的哈欠。“这种安静的地方，最适合睡觉了...”",
            "图书馆的馆长是一位和蔼的老奶奶，她给了你们报酬，还送了你们一人一根棒棒糖。",
            "你们拿到了工钱，年年做的第一件事就是跑到漫画区，用刚赚来的钱租了一本《猫咪大战争》。"
        ],
        "event": {
            "chance": 0.1,
            "text": [
                "在书架的角落里，你们发现了一本被遗忘的古书，里面竟然夹着几张旧版的、现在已经不流通的小鱼干代金券！",
                "你发现年年没有在整理书，而是在偷偷看一本《如何更好地与两脚兽相处》！被你发现后，她立刻脸红着把书藏到了身后！"
            ],
            "bonus": (20, 30)
        },
        "mood_effect": {
            "type": "sleepy",
            "potency": 0.4 # 40%概率触发
        }
    },
    "memory_mender": {
        "name": "回忆修复师",
        "start": [
            "你手持【破碎的梦境棱镜】，感觉世界在你眼前变得透明。年年紧紧抓住你，小声说：“我们要进到别人的梦里去了吗？听起来好危险...但又有点好奇...你可要保护好我！",
            "“这个人的记忆...像打碎的玻璃一样。”年年悬浮在一段段破碎的回忆片段中，小心翼翼地躲避着那些尖锐的边缘。“我们得把最重要的那块找回来，然后拼好它。”",
            "棱镜发出微光，你们坠入一片迷雾。一个悲伤的声音在耳边回响。年年浑身的毛都竖了起来，但她还是鼓起勇气，用小小的爪子拍了拍你的手：“别怕，有本猫娘在！”"
        ],
        "end": [
            "随着最后一块碎片归位，破碎的梦境恢复了色彩与温暖。你们被一股柔和的力量送了回来，年年看起来有些疲惫，但眼神却很明亮。“我们...好像做了一件很了不起的事。”",
            "“哼，虽然过程很累，但看到那个梦重新变得幸福，感觉...还不错。”年年打了个哈欠，把报酬递给你，“这是委托金，快收好，我要去睡一觉，做了个好梦。”",
            "离开梦境时，那个被修复的灵魂在你们耳边留下了一句真诚的感谢。年年得意地挺起胸膛：“听到了吧？都是本猫娘的功劳！”"
        ],
        "event": {
            "chance": 0.3,
            "text": [
                "在梦境的核心，你们遭遇了由主人“恐惧”化作的梦魇！年年非但没有害怕，反而冲上去用头蹭了蹭那个怪物，怪物竟然渐渐变回了一个哭泣的小孩子的样子。梦境的主人因此给了你们额外的谢礼。",
                "你们发现了一段被主人刻意遗忘的、深藏的“黑历史”！年年好奇地戳了戳，结果你们俩都被那段尴尬的记忆逗得哈哈大笑。因为你们答应为他保密，梦境主人给了你们一笔丰厚的封口费。",
                "国际顶尖的潜意识专家看着你们的装束冷笑：“这里是SSS级梦境危局，连我都束手无策，你们这两个捡破烂的也敢来送死？”你歪嘴一笑，从容不迫地祭出【破碎的梦境棱镜】。刹那间，狂暴的梦魇被净化为祥和的光雨，破碎的世界自动重组！潜意识专家吓得连连后退，扑通一声跪倒在地：“这...这难道是传说中的织梦者之王？！”年年坐在你的肩膀上，高傲地舔了舔爪子：“哼，我家两脚兽一出手，就知道有没有！这种小场面也值得大惊小怪？”"
            ],
            "bonus": (100, 250),
            "item_reward": {
                "name": "纯净的记忆碎片",
                "chance": 0.6
             }
        },
        "mood_effect": {
            "type": "sadness",
            "potency": 0.35
        }
    },
    "stargazer_assistant": {
        "name": "星辰观测者",
        "start": [
            "你们凭借【古旧的星盘】找到了那座传说中的观星塔。一位白发苍苍的老者——星辰的守望者，对你们的到来毫不意外。“来了吗...星盘选择了你们，那么，今晚的工作就开始吧。”年年对塔顶那巨大的望远镜充满了好奇。",
            "“你们的任务，就是记录那颗‘灾星’的轨迹。”守望者指向夜空中一处看似虚无的地方，“它不该在那里，却又真实存在。不要被它的光芒迷惑。”年年似懂非懂地点点头，趴在你的记录本上，用尾巴尖指着天空。",
            "“呜喵...好安静...星星好像在对我说话...”年年趴在冰冷的栏杆上，凝视着深邃的夜空。你和她一起，成为了这永恒孤独的见证者。"
        ],
        "end": [
            "黎明将至，守望者收起了望远镜，递给你们一个沉甸甸的袋子。“这是你们的报酬。记住，有些真相，比黑夜更深沉。”他看了看年年，眼神中流露出一丝复杂的怜悯。",
            "“好困...感觉看了一整晚的星星，脖子都酸了。”年年揉着眼睛抱怨道，但当你问她看到了什么时，她却只是摇摇头，说：“一个很长、很孤独的故事。”",
            "工作结束，你们离开了观星塔。年年回头望了一眼，轻声说：“那个老爷爷，好像已经一个人在那里...待了很久很久了。”"
        ],
        "event": {
            "chance": 0.25,
            "text": [
                "一颗流星划破天际！守望者让你们快许愿，年年立刻闭上眼睛，嘴里念念有词：“我希望...有吃不完的小鱼干...”话音未落，一颗闪亮的石头正好掉落在你们脚边！守望者说这是星辰的回应。",
                "望远镜中，你们意外看到了一只在宇宙中遨游的太空猫！它似乎发现了你们的窥视，还朝你们挥了挥爪子！守望者被这一幕逗笑了，给了你们额外的奖金。",
                "一位眼高于顶的皇家占星师前来视察，指着你的鼻子骂道：“区区临时工懂什么星象？别碰这神圣的仪器！”你三分讥笑四分薄凉，反手掏出【古旧的星盘】凌空一指。整个观测塔的齿轮疯狂运转，漫天星辰竟主动为你排列成阶！占星师倒吸一口凉气，双膝一软跪倒在地：“这难道是失传的星尊引路？！”年年优雅地舔了舔爪子：“真吵，影响本猫娘看星星了，退下吧。”皇家占星师如蒙大赦，连滚带爬地逃走，并留下了大笔赔礼金！"
            ],
            "bonus": (150, 300),
            "item_reward": {
                "name": "星尘瓶",
                "chance": 0.5
            }
        },
        "mood_effect": {
            "type": "wonder",
            "potency": 0.4
        }
    }, 
    "wasteland_archaeologist": {
        "name": "废都考古学家",
        "start": [
            "“这里就是...‘旧时代’的废都吗？”年年看着眼前断壁残垣、被藤蔓覆盖的钢铁城市，眼中充满了震撼与好奇。“感觉...有种很怀念，又很悲伤的味道...我们快开始工作吧，也许能找到一些有用的东西！”",
            "勘探设备发出了微弱的“滴滴”声，指引着你们来到一处坍塌的建筑废墟下。你和年年开始小心翼翼地清理碎石，寻找着被掩埋的过去。",
            "“这里的空气...和别的地方不一样。”年年深吸一口气，“虽然很安静，但总感觉...有好多好多眼睛在看着我们。”"
        ],
        "end": [
            "“呼...今天就到这里吧。”你和年年掸去身上的灰尘，看着背包里满满的“古董”，感觉一天的辛劳都值得了。",
            "夕阳下，废都的剪影被拉得很长。年年坐在最高的建筑上，眺望着远方，轻声说：“你说...以前住在这里的人...他们...也喜欢小鱼干吗？”",
            "你们满载而归，年年把玩着一块发光的碎片，对你说：“这些东西...好像在对我讲故事。一个很长、很孤独的故事。”"
        ],
        "event": {
            "chance": 0.2,
            "text": [
                "你们意外启动了一台还能运作的自律机器人！它把你们当成了入侵者并发起攻击！年年灵活地躲开了攻击，并找到了它的能源核心，成功让它停了下来。你们从机器人身上拆下了一些完好的零件。",
                "在一处被封锁的地下掩体中，你们发现了一段全息影像记录。画面中，一个穿着白大褂、和万博士很像的男人，正温柔地对一个模糊的小女孩说：“...记住，‘心’，才是最强的武器...”影像到这里就中断了。",
                "“喵啊！”年年不小心踩空，掉进了一个隐藏的储藏室里！里面没有财宝，只有堆积如山的罐头...大部分都坏了，但你们还是找到了一些还能用的“旧时代的应急食品”。",
                "废土上最猖狂的拾荒者帮派头目叼着雪茄，用枪指着你们嘲笑：“就凭你们这破铜烂铁也想在这片废都淘金？赶紧滚！”你三分讥笑四分漫不经心，随手将【残破的勘探设备】往地上一杵。大地剧烈震颤，一座深埋地下百年的完好核聚变金库在你们面前缓缓升起！帮派头目雪茄掉在地上，吓得当场滑跪，连磕三个响头：“原来是废都开拓者大人！小人有眼不识泰山！”年年得意地踩着头目的光头：“哼，敢看不起我家两脚兽，现在知道厉害了吧！把你们的小鱼干都交出来！”"
            ],
            "bonus": (200, 400),
            "item_reward": {
                "name": "失落科技的蓝图",
                "chance": 0.15 
            }
        },
        # 基础工作产出 (每次工作都有概率获得)
        "item_reward": { 
             "name": "旧时代的齿轮",
             "chance": 0.6 
        },
        "mood_effect": {
            "type": "anticipation",
            "potency": 0.4
        }
    }
}

work_matcher = on_command("打工", aliases={"work"}, priority=5, block=True)

@work_matcher.handle()
@log_item_stats
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    current_time = time.time()
    cooldown = WORK_COOLDOWN * float(get_group_blessing_effect(
        str(event.group_id), "work_cooldown_multiplier", 1.0
    ))
    cooldown *= work_cooldown_multiplier(user.get("inventory", []))

    # 1. 冷却时间检查
    last_work_time = user.get('last_work_time', 0)
    if current_time - last_work_time < cooldown:
        inventory = user.get('inventory', [])
        if "摸鱼许可证" in inventory:
            inventory.remove("摸鱼许可证")
            consume_item("摸鱼许可证", 1) # 记录消耗
            # 直接更新数据库，并重置冷却时间
            update_user_assets_hybrid(user_id, {'inventory': inventory, 'last_work_time': 0})

            await grant_achievement(bot, event, user_id, "奉旨摸鱼")

            await matcher.send("“哼，好吧好吧，看在你这么想工作的份上…”年年看到你掏出的【摸鱼许可证】，勉为其难地同意了。“这张许可证我就收下了，下不为例哦！”\n（你的打工冷却被重置了！）")
            # 注意：这里不使用 return，让代码继续往下执行打工流程
        else:
            remaining_time = int(cooldown - (current_time - last_work_time))
            remaining_hours = remaining_time // 3600
            remaining_minutes = (remaining_time % 3600) // 60
            await matcher.finish(f"“昨天不是才刚工作过吗？本猫娘也是需要充足睡眠来保持美丽的！” 年年打了个哈欠，揉着惺忪的睡眼拦住了你，“至少再过 {remaining_hours}小时{remaining_minutes}分钟，我们再去考虑工作的事情喵！”")
            return



    # 2. 增加人气值与更新互动时间
    increase_daily_popularity(user_id, str(event.group_id))
    update_user_assets_hybrid(user_id, {'last_work_time': current_time})

    # 3. 工作选择与高优职业调度逻辑
    inventory = user.get('inventory', [])
    job_id = None

# 获取玩家的职业黑名单
    disabled_jobs = user.get('disabled_jobs', [])
    
    # a. 定义所有高级职业及其解锁道具
    high_tier_jobs = {
        "jewelry_apprentice": "失落的鉴定师徽章",
        "deep_sea_salvager": "海王的信物",
        "memory_mender": "破碎的梦境棱镜",
        "stargazer_assistant": "古旧的星盘",
        "wasteland_archaeologist": "残破的勘探设备"
    }

    # b. 检查玩家已解锁了哪些高级职业
    unlocked_high_tier = [job for job, item in high_tier_jobs.items() if item in inventory and job not in disabled_jobs]

    # c. 获取所有普通职业
    standard_jobs = [job for job in WORK_JOBS.keys() if job not in high_tier_jobs and job not in disabled_jobs]

# 防御机制如果玩家丧心病狂把所有职业都拉黑了，强制分配便利店
    if not standard_jobs and not unlocked_high_tier:
        standard_jobs = ["convenience_store"]

# 拦截器：获取玩家身上的特招 Buff
    active_buffs = user.get('active_buffs', [])
    force_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("effect_id") == "force_high_tier_job"), None)

    # d. 核心调度逻辑：如果玩家有已解锁的高级职业
    if unlocked_high_tier:
        if force_buff:
            # 【机制生效】强制选择高级职业并消耗Buff
            job_id = random.choice(unlocked_high_tier)
            active_buffs.remove(force_buff)
            update_user_assets_hybrid(user_id, {'active_buffs': active_buffs})
            await matcher.send("（神秘的【黑市特招凭证】发挥了作用，一封加急推荐信让你们顺利获得了高薪职位的入场券！）")
            await asyncio.sleep(1.2)
        else:
            # 有 50% 概率进入高级职业池。
            if random.random() < 0.5:
                job_id = random.choice(unlocked_high_tier)
                await matcher.send("（你感到背包里的特殊道具微微发热，指引了你今天的方向...）")
                await asyncio.sleep(1.2) # 增加特殊提示的氛围感
            else:
                # 另外50%的概率进入普通职业池
                job_id = random.choice(standard_jobs)
    # e. 如果玩家没有任何高级职业，则直接在普通职业中选择
    else:
        if force_buff:
            # 【防御机制】玩家没有高级职业但使用了凭证：退还道具并中断
            active_buffs.remove(force_buff)
            inventory.append("黑市特招凭证")
            produce_item("黑市特招凭证", 1) # 恢复经济日志记录
            update_user_assets_hybrid(user_id, {'active_buffs': active_buffs, 'inventory': inventory, 'last_work_time': 0})
            await matcher.finish("（注意：你使用了【黑市特招凭证】，但你尚未拥有任何高阶职业解锁信物。凭证已退回背包，年年觉得你是个大笨蛋！）")
            return
            
        job_id = random.choice(standard_jobs)

# 3.5 增心情罢工与拒绝检查 (在工作开始前)
    mood = bot_state.get("current_mood", "平静")
    if mood == "愤怒" and random.random() < 0.5:
        update_user_assets_hybrid(user_id, {'last_work_time': current_time})
        await grant_achievement(bot, event, user_id, "打工人的悲惨一天") 
        await matcher.finish("“我现在很生气，不想工作！别来烦我！”年年气鼓鼓地把你赶了出来，今天的计划泡汤了。\n（年年罢工了！本次打工失败，且已进入冷却时间）")
        return
    elif mood == "慵懒" and random.random() < 0.3:
        update_user_assets_hybrid(user_id, {'last_work_time': current_time})
        await grant_achievement(bot, event, user_id, "打工人的悲惨一天") 
        await matcher.finish("“哈啊……好麻烦……今天不想动……”年年翻了个身，把你当成了抱枕死死抱住，说什么也不肯起床。\n（年年睡过了头！本次打工失败，且已进入冷却时间）")
        return
    elif mood == "困倦" and random.random() < 0.4:
        update_user_assets_hybrid(user_id, {'last_work_time': current_time})
        await grant_achievement(bot, event, user_id, "打工人的悲惨一天") 
        await matcher.finish("“呼...眼睛睁不开了...改天吧...”年年连眼睛都没睁开，敷衍地挥了挥爪子继续呼呼大睡。\n（打工因年年睡着而泡汤，已进入冷却时间）")
        return
    elif mood == "嫉妒" and random.random() < 0.2:
        update_user_assets_hybrid(user_id, {'last_work_time': current_time})
        await grant_achievement(bot, event, user_id, "打工人的悲惨一天") 
        await matcher.finish("“你是不是想去赚小鱼干养外面的野猫？我才不去给你打工呢！哼！”年年竖起耳朵，满脸不高兴地转过身去。\n（打工因年年吃醋而泡汤，已进入冷却时间）")
        return
    elif mood == "不安" and job_id == "evil_scientist_lab":
        update_user_assets_hybrid(user_id, {'last_work_time': current_time})
        await grant_achievement(bot, event, user_id, "打工人的悲惨一天") 
        await matcher.finish("“呜哇！那个地方太可怕了，我不要去！”年年紧紧抱住你，浑身发抖，说什么也不同意去实验室。\n（本次打工因年年极度抗拒而泡汤，已进入冷却时间）")
        return

# 根据抽到的 job_id 获取具体的工作数据字典
    job = WORK_JOBS[job_id]

    # 发送工作名称，提升代入感
    await matcher.send(f"你和年年开始了今天的工作：【{job['name']}】")
    await asyncio.sleep(1) # 短暂等待，让玩家看清工作名称

    await matcher.send(MessageSegment.at(user_id) + " " + random.choice(job["start"]))

    # 4. 模拟打工过程的等待
    working_duration = random.randint(3, 5) # 模拟3-5秒的打工时间
    await asyncio.sleep(working_duration)

    # 5. 计算最终奖励
    base_reward = int(random.randint(BASE_REWARD_MIN, BASE_REWARD_MAX) * float(
        get_group_blessing_effect(str(event.group_id), "basic_income_multiplier", 1.0)
    ))
    final_reward = base_reward
    event_text = ""
    favor_bonus_text = ""
    mood_effect_text = "" # 心情影响的提示文本。
    item_bonus_text = "" # 道具影响的提示文本。
    proficiency_text = "" # 熟练度系统文本

    # 世界事件增益检查
    # 在所有加成计算开始前，首先检查是否存在由许愿等方式触发的全局打工增益事件。
    work_buff_event = bot_state.get('active_work_buff_event')
    if work_buff_event and time.time() < work_buff_event.get('end_time', 0):
        # 如果事件存在且未过期，则计算事件带来的额外奖励。
        event_multiplier = work_buff_event.get('multiplier', 1.0) # 从事件状态中获取乘数
        event_bonus = int(base_reward * event_multiplier) # 基于基础奖励计算加成
        final_reward += event_bonus # 将加成添加到最终奖励
        # 准备一段描述性文本，用于在结算时告知玩家奖励来源。
        mood_effect_text += f"\n\n🌠 {work_buff_event['name']}：在星辰的照耀下，你的劳动获得了额外【{event_bonus}】条小鱼干的祝福！"
        print(f"[世界事件加成] 玩家 {user_id} 受到事件 {work_buff_event['name']} 影响，打工收益增加 {event_bonus}")

# 检查并使用“超频核心”
    active_buffs = user.get('active_buffs', [])
    core_buff = next((b for b in active_buffs if isinstance(b, dict) and b.get("name") == "超频核心"), None)
    if core_buff:
        overclock_bonus = random.randint(250, 400) # 提供250-400的巨额固定奖励！
        final_reward += overclock_bonus
        item_bonus_text += f"\n\n⚡ 超频运转：【超频核心】为你提供了庞大的能量，让你额外获得了 {overclock_bonus} 条小鱼干！"
        # 从列表中移除已消耗的Buff
        active_buffs.remove(core_buff)
        # 立刻更新数据库，确保Buff被消耗
        update_user_assets_hybrid(user_id, {'active_buffs': active_buffs})

    # 5.0 熟练度系统
    work_prof = user.get('work_proficiency', {})
    current_prof = work_prof.get(job_id, 0)
    
    # 定义熟练度带来的加成
    PROF_REWARD_BONUS_PER_LEVEL = 0.5  # 每点熟练度增加0.5小鱼干
    PROF_EVENT_CHANCE_BONUS_PER_LEVEL = 0.002 # 每点熟练度增加0.2%事件触发率

    proficiency_reward_bonus = 0 # 给熟练度加成一个默认值，防止未触发时报错

    # 计算熟练度奖励
    if current_prof > 0:
        proficiency_reward_bonus = int(current_prof * PROF_REWARD_BONUS_PER_LEVEL)
        final_reward += proficiency_reward_bonus
        proficiency_text = f"\n\n📜 熟练度加成：你对【{job['name']}】的工作日益精进（熟练度 {current_prof}），额外获得了 {proficiency_reward_bonus} 条小鱼干！"

    # 计算熟练度对事件概率的影响
    modified_event_chance = job["event"]["chance"] + (current_prof * PROF_EVENT_CHANCE_BONUS_PER_LEVEL)
    

# 心情效果判断
    # 改动：建立混合基数。现在心情不仅影响基础收益，还会放大熟练度收益，并附加保底数值！
    effective_base = base_reward + proficiency_reward_bonus
    mood = bot_state.get("current_mood", "平静")

    if mood == "开心":
        mood_bonus = int(effective_base * 0.25) + random.randint(8, 15) # 开心时，收益增加25%并附加8-15保底
        final_reward += mood_bonus
        mood_effect_text = f"\n\n😺 心情加成：因为年年今天心情极好，她工作起来格外卖力！(额外获得 {mood_bonus} 条小鱼干)"
        # “情感共鸣”技能效果 - 开心暴击
        if user.get('has_emotional_resonance'):
            if random.random() < 0.2: # 设定一个20%的暴击触发概率。
                # 暴击奖励为基础奖励的50%到100%之间的一个随机值。
                crit_bonus = int(effective_base * random.uniform(0.5, 1.0))
                # 将暴击奖励累加到最终收益中。
                final_reward += crit_bonus
                # 在心情影响文本后，追加暴击的提示，让玩家清晰地看到收益来源。
                mood_effect_text += f"\n💖 情感共鸣: 开心的年年为你带来了意想不到的好运，打工收益产生了暴击！(额外获得 {crit_bonus} 条小鱼干)"

    elif mood == "烦躁":
        mood_penalty = int(effective_base * 0.15) + 5 # 烦躁时扣除15%并额外扣除5条
        final_reward -= mood_penalty
        mood_effect_text = f"\n\n💢 心情影响：年年今天很烦躁，工作时一直在抱怨，导致效率低下了... (损失了 {mood_penalty} 条小鱼干)"
    
    elif mood == "好奇":
        # 好奇心让年年更容易发现工作中的小窍门或意外之喜
        modified_event_chance += 0.15 # 突发事件概率增加15%
        mood_effect_text = f"\n\n🔎 心情影响：年年今天对工作内容充满了好奇，东摸摸西看看，大幅增加了触发突发事件的概率！"
    
    elif mood == "伤感":
        mood_penalty = int(effective_base * 0.10) 
        final_reward -= mood_penalty
        mood_effect_text = f"\n\n💧 心情影响：年年有些心不在焉，工作时频频走神，不小心犯了点小错... (损失了 {mood_penalty} 条小鱼干)"
    
    elif mood == "得意":
        mood_bonus = int(effective_base * 0.20) + 5
        final_reward += mood_bonus
        mood_effect_text = f"\n\n👑 心情影响：哼，让你见识一下本猫娘认真起来的实力！ (额外获得 {mood_bonus} 条小鱼干)"
        if user.get('has_emotional_resonance'):
                resonance_bonus = int(effective_base * 0.30)
                final_reward += resonance_bonus
                mood_effect_text += f"\n💖 情感共鸣: 得意的年年向你疯狂展示她的能力，打工收益大幅提升了 {resonance_bonus} 条小鱼干！"
    
    elif mood == "慵懒":
        mood_penalty = int(effective_base * 0.15)
        final_reward -= mood_penalty
        mood_effect_text = f"\n\n💤 心情影响：哈啊……好麻烦……随便做做好了…… (因摸鱼损失了 {mood_penalty} 条小鱼干)"
    
    elif mood == "不安":
        # （注：不安拒绝危险工作的逻辑已前置到 3.5 阶段，此处仅结算未拒绝时的减益）
        mood_penalty = int(effective_base * 0.25)
        final_reward -= mood_penalty
        mood_effect_text = f"\n\n😨 心情影响：年年因为害怕而无法集中精神，工作时总是走神... (损失了 {mood_penalty} 条小鱼干)"
    
    elif mood == "嫉妒":
        mood_penalty = int(effective_base * 0.30)
        final_reward -= mood_penalty
        mood_effect_text = f"\n\n😒 心情影响：年年一直在闹别扭，工作效率大幅度下降！ (因吃醋损失了 {mood_penalty} 条小鱼干)"
    
    elif mood == "愤怒":
        # （注：愤怒直接罢工的逻辑已前置到 3.5 阶段，此处处理的是没罢工但效率大减的情况）
        mood_penalty = int(effective_base * 0.50) + 10 # 基础奖励直接腰斩，外加保底惩罚
        final_reward -= mood_penalty
        mood_effect_text = f"\n\n🔥 心情影响：虽然勉强干完了活，但年年把怒气发泄在了工作上，造成了破坏！ (因搞破坏损失了 {mood_penalty} 条小鱼干)"
    
    elif mood == "撒娇":
        mood_bonus = int(effective_base * 0.35) + random.randint(10, 20) 
        final_reward += mood_bonus
        mood_effect_text = f"\n\n🥰 心情影响：年年想得到你的夸奖，工作时格外卖力！ (因撒娇额外赚取了 {mood_bonus} 条小鱼干)"
        if user.get('has_emotional_resonance'):
                resonance_bonus = int(effective_base * 0.45)
                final_reward += resonance_bonus
                mood_effect_text += f"\n💖 情感共鸣: 撒娇的年年极其需要你的肯定，激发了潜能！收益提升了 {resonance_bonus} 条小鱼干！"
    
    elif mood == "满足":
        mood_penalty = int(effective_base * 0.10) 
        final_reward -= mood_penalty
        mood_effect_text = f"\n\n🤤 心情影响：年年吃饱喝足后只想晒太阳，工作效率稍微降低了。 (因偷懒损失了 {mood_penalty} 条小鱼干)"
    
    elif mood == "期待":
        mood_bonus = int(effective_base * 0.25) + 10
        final_reward += mood_bonus
        mood_effect_text = f"\n\n🤩 心情影响：年年期待着完成工作后的奖励，干劲十足！ (因充满期待额外赚取了 {mood_bonus} 条小鱼干)"
        if user.get('has_emotional_resonance'):
                resonance_bonus = int(effective_base * 0.35)
                final_reward += resonance_bonus
                mood_effect_text += f"\n💖 情感共鸣: 充满期待的年年与你心意相通，打工收益提升了 {resonance_bonus} 条小鱼干！"

    # 永久道具加成
    inventory = user.get('inventory', [])

# 读取当前职业的材料消耗策略，默认允许消耗。
    work_strategies = user.get('work_strategies', {})
    allow_consume = work_strategies.get(job_id, True)

    # 检查【钓鱼竿】是否在“猫咖”工作时触发特殊效果
    if "钓鱼竿" in inventory and job_id == "cat_cafe":
        item_bonus = random.randint(10, 15)
        final_reward += item_bonus
        item_bonus_text = f"\n\n🎣 道具联动：你灵机一动，把【钓鱼竿】当做逗猫棒来用，猫咖里的猫咪们全都玩疯了！客人们非常开心，你因此获得了额外的小费！ (额外获得 {item_bonus} 条小鱼干)"
    
    # 检查【老式相机】是否在“画家模特”工作时触发特殊效果
    if "老式相机" in inventory and job_id == "artist_model":
        item_bonus = random.randint(10, 20)
        final_reward += item_bonus
        item_bonus_text = f"\n\n📷 道具联动：你用【老式相机】抓拍下了年年当模特时的可爱瞬间，画家看到后非常喜欢，并买下了这张照片的使用权！ (额外获得 {item_bonus} 条小鱼干)"


    if "怪盗的黑手套" in inventory and job_id == "movie_extra":
        item_bonus = random.randint(30, 50)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🧤 被动联动：戴上【怪盗的黑手套】，年年瞬间散发出迷人的反派气质！导演对这种反差萌赞不绝口，直接加了戏份！ (额外获得 {item_bonus} 条小鱼干)"

# 【极稀有被动】废弃的核心 - 绝不消耗！
    if "废弃的核心" in inventory and job_id == "wasteland_archaeologist":
        item_bonus = random.randint(50, 100)
        final_reward += item_bonus
        item_bonus_text += f"\n\n⚙️ 奇迹共鸣：背包里的【废弃的核心】发出了微光，竟然直接唤醒了一台沉睡的古代提款机！发大财了！ (额外获得 {item_bonus} 条小鱼干)"

    # 【装备耐久】战术分析仪
    if "战术分析仪" in inventory and job_id == "evil_scientist_lab":
        user, break_msg = consume_item_durability(user, "战术分析仪")
        inventory = user.get('inventory', []) 
        update_user_assets_hybrid(user_id, {'item_durability': user.get('item_durability', {}), 'inventory': inventory})
        
        item_bonus = random.randint(15, 30)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🥽 装备耐久：【战术分析仪】帮你完美避开了危险化学试剂，博士大加赞赏！ (额外获得 {item_bonus} 条小鱼干)"
        if break_msg: item_bonus_text += f"\n💔 {break_msg}"

    # 【装备耐久】万象透镜
    if "万象透镜" in inventory and job_id == "jewelry_apprentice":
        user, break_msg = consume_item_durability(user, "万象透镜")
        inventory = user.get('inventory', []) 
        update_user_assets_hybrid(user_id, {'item_durability': user.get('item_durability', {}), 'inventory': inventory})
        
        item_bonus = random.randint(25, 45)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🔍 装备耐久：【万象透镜】让你一眼看穿了宝石的微小瑕疵，老板对你的专业能力叹为观止！ (额外获得 {item_bonus} 条小鱼干)"
        if break_msg: item_bonus_text += f"\n💔 {break_msg}"


    # 检查【附魔的毛线球】是否在“猫咖”工作时触发特殊效果
    if "附魔的毛线球" in inventory and job_id == "cat_cafe" and allow_consume:
        consume_item("附魔的毛线球", 1) # 记录联动道具消耗
        inventory.remove("附魔的毛线球")
        update_user_assets_hybrid(user_id, {'inventory': inventory})

        item_bonus = random.randint(15, 25)
        final_reward += item_bonus
        item_bonus_text = f"\n\n🧶 道具联动：猫咖里最难搞的那只猫王今天又在发脾气，你灵机一动，将背包里的【附魔的毛线球】滚了过去。猫王瞬间被吸引，抱着毛线球玩得不亦乐乎！店长为了感谢你解决了大麻烦，给了你一份特别奖励！ (额外获得 {item_bonus} 条小鱼干)"

    elif "一卷胶卷" in inventory and job_id == "movie_extra" and allow_consume:
        consume_item("一卷胶卷", 1)
        inventory.remove("一卷胶卷")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(25, 40)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🎞️ 消耗联动：你消耗【一卷胶卷】录下了年年的即兴表演花絮，导演看后惊为天人，大笔一挥加了片酬！ (额外获得 {item_bonus} 条小鱼干)"

    elif inventory.count("四叶草护身符") >= 2 and job_id == "wasteland_archaeologist" and allow_consume:
        consume_item("四叶草护身符", 1)
        inventory.remove("四叶草护身符")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(150, 250)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🍀 消耗联动：多余的【四叶草护身符】化作点点微光消散，指引你在废墟中挖出了一个旧时代的完好存钱罐！ (额外获得 {item_bonus} 条小鱼干)"

    elif inventory.count("烟雾弹") >= 2 and job_id == "movie_extra" and allow_consume:
        consume_item("烟雾弹", 1)
        inventory.remove("烟雾弹")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(150, 250)
        final_reward += item_bonus
        item_bonus_text += f"\n\n💨 消耗联动：在动作戏高潮时你丢出了多余的【烟雾弹】，营造出了极其逼真的忍者退场特效！导演激动地立刻给你加了戏！ (额外获得 {item_bonus} 条小鱼干)"

    elif inventory.count("星轨刷新券") >= 2 and job_id == "stargazer_assistant" and allow_consume:
        consume_item("星轨刷新券", 1)
        inventory.remove("星轨刷新券")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(200, 500)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🌌 消耗联动：你撕碎了一张多余的【星轨刷新券】，夜空瞬间变得无比澄澈，老者因你观测到了稀有星象而重赏你！ (额外获得 {item_bonus} 条小鱼干)"

    # 补上末尾缺失的双引号，并增加数据库保存
    elif inventory.count("特工侦察镜") >= 2 and job_id == "wasteland_archaeologist" and allow_consume:
        consume_item("特工侦察镜", 1)
        inventory.remove("特工侦察镜")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(35, 60)
        final_reward += item_bonus
        item_bonus_text += f"\n\n👓 消耗联动：你开启了【特工侦察镜】的超频深度扫描！虽然镜片因过载而彻底碎裂，但成功帮你找到了一处极难发现的旧时代金库！ (额外获得 {item_bonus} 条小鱼干)"

    elif "开发者假发" in inventory and job_id == "evil_scientist_lab":
        consume_item("开发者假发", 1)
        inventory.remove("开发者假发")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(20, 40)
        final_reward += item_bonus
        item_bonus_text += f"\n\n💇 废物利用：万博士看到你掏出的【开发者假发】，激动地戴在了自己光秃秃的头上，为了感谢你拯救了他的形象，给了你一笔巨款！ (额外获得 {item_bonus} 条小鱼干)"

    elif "破靴子" in inventory and job_id == "deep_sea_salvager":
        consume_item("破靴子", 1)
        inventory.remove("破靴子")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(10, 20)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🥾 废物利用：年年在深海打捞时，竟然从你丢掉的【破靴子】里抠出了一枚旧硬币！ (额外获得 {item_bonus} 条小鱼干)"

    elif inventory.count("一撮被揉秃的猫毛") >= 10 and job_id == "artist_model":
        consume_item("一撮被揉秃的猫毛", 10)
        for _ in range(10): inventory.remove("一撮被揉秃的猫毛")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(15, 25)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🐈 变废为宝：你把攒下的 10 份【一撮被揉秃的猫毛】做成了一个小毛毡送给画家，他感动得热泪盈眶，给你包了个红包！ (额外获得 {item_bonus} 条小鱼干)"

    elif inventory.count("普通的野果") >= 5 and job_id == "convenience_store" and allow_consume:
        consume_item("普通的野果", 5)
        for _ in range(5): inventory.remove("普通的野果")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(15, 25)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🍎 变废为宝：年年灵机一动，把 5 个【普通的野果】包装成“猫神严选天然有机水果”放在柜台，瞬间被抢夺一空！ (额外获得 {item_bonus} 条小鱼干)"

    elif inventory.count("一坨不明烧焦物") >= 4 and job_id == "evil_scientist_lab":
        consume_item("一坨不明烧焦物", 4)
        for _ in range(4): inventory.remove("一坨不明烧焦物")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(25, 40)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🔥 变废为宝：你把 4 份【一坨不明烧焦物】交给了万博士。他惊呼这是绝佳的生化武器材料，立刻付了高昂的收购费！ (额外获得 {item_bonus} 条小鱼干)"

    elif inventory.count("临时的“免打扰”挂牌") >= 5 and job_id == "library_organizer":
        consume_item("临时的“免打扰”挂牌", 5)
        for _ in range(5): inventory.remove("临时的“免打扰”挂牌")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        item_bonus = random.randint(25, 45)
        final_reward += item_bonus
        item_bonus_text += f"\n\n🪧 消耗联动：你偷偷在门上挂满了5个【临时的“免打扰”挂牌】，整个阅览室鸦雀无声，年年睡了个好觉，馆长也对这绝对的安静非常满意！ (额外获得 {item_bonus} 条小鱼干)"

    elif "命运的硬币" in inventory and job_id == "convenience_store" and allow_consume:
        consume_item("命运的硬币", 1)
        inventory.remove("命运的硬币")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        if random.random() < 0.5:
            item_bonus = random.randint(40, 60)
            final_reward += item_bonus
            item_bonus_text += f"\n\n🪙 消耗联动：你抛出【命运的硬币】（正面）！今天便利店爆满，提成直接翻倍！ (额外获得 {item_bonus} 条小鱼干)"
        else:
            item_penalty = random.randint(10, 20)
            final_reward -= item_penalty
            item_bonus_text += f"\n\n🪙 消耗联动：你抛出【命运的硬币】（反面）...算错账赔了钱，老板扣了你的工资！ (损失了 {item_penalty} 条小鱼干)"    

# ---
 # 自动消耗的安全库存下限
    # 保证玩家用于合成的重要基础材料绝不被误扣
    SAFE_LIMIT = 20 

    # ---
    # 1. 基础垃圾溢出清理 (适用于：便利店)
    # 目标道具：破渔网、水草、小杂鱼、破鞋子
    if any(inventory.count(item) > SAFE_LIMIT for item in ["破渔网", "水草", "小杂鱼", "破鞋子"]) and job_id == "convenience_store":
        trash_list = ["破渔网", "水草", "小杂鱼", "破鞋子"]
        total_consumed = 0
        consumed_details = []
        
        for trash in trash_list:
            count = inventory.count(trash)
            if count > SAFE_LIMIT:
                # 核心机制：只扣除溢出安全线的部分，且单次最多清理 2 个
                consume_amount = min(count - SAFE_LIMIT, 2)
                
                consume_item(trash, consume_amount) 
                for _ in range(consume_amount):
                    inventory.remove(trash)
                total_consumed += consume_amount
                consumed_details.append(f"{trash}x{consume_amount}")
        
        # 【防白嫖】立刻存入数据库
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        
        if total_consumed > 0:
            item_bonus = total_consumed * 20
            final_reward += item_bonus
            details_str = "、".join(consumed_details)
            item_bonus_text += f"\n\n♻️ 废品回收：你顺手把背包里溢出的【{details_str}】清理掉了，老板看你这么勤快，额外奖励了 {item_bonus} 条小鱼干！"

# 2. 溢出素材安全消耗 (适用于：虚空残渣、暗影晶体等泛滥物资)
    # 库存至少 30 个时，随机消耗 2 至 5 个；排除星尘。
    if any(inventory.count(item) >= 30 for item in ["虚空残渣", "暗影晶体", "奇怪的矿石"]) and job_id in ["jewelry_apprentice", "evil_scientist_lab"] and allow_consume:
        # 星尘不参与自动材料消耗。
        material_list = ["虚空残渣", "暗影晶体", "奇怪的矿石"] 
        total_consumed = 0
        consumed_details = []
        
        for mat in material_list:
            if inventory.count(mat) >= 30:
                # 既然玩家手里有四五十个，每次吃掉 3 到 10 个，加快回收效率
                consume_amount = random.randint(3, 10)
                
                consume_item(mat, consume_amount) # 记录日志
                for _ in range(consume_amount):
                    inventory.remove(mat)
                
                total_consumed += consume_amount
                consumed_details.append(f"{mat}x{consume_amount}")
                
        # 【防白嫖】立刻存入数据库，铁律不变
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        
        if total_consumed > 0:
            # 稍微下调单价，既然消耗量上去了，单价定 4 防止小鱼干通货膨胀
            item_bonus = total_consumed * 4 
            final_reward += item_bonus
            details_str = "、".join(consumed_details)
            item_bonus_text += f"\n\n💎 素材提炼：你把背包里积压的素材提炼成了高纯度能源！(安全消耗了 {details_str}，额外获得 {item_bonus} 条小鱼干)"


    if any(item in inventory for item in ["猫爪饼干", "一颗糖"]) and job_id == "cat_cafe" and allow_consume:
        snack_list = ["猫爪饼干", "一颗糖"]
        total_consumed = 0
        consumed_details = []
        
        for snack in snack_list:
            if snack in inventory:
                available = inventory.count(snack)
                consume_amount = min(available, 3) # 每次最多消耗3个
                consume_item(snack, consume_amount)
                for _ in range(consume_amount): inventory.remove(snack)
                total_consumed += consume_amount
                consumed_details.append(f"{snack}x{consume_amount}")
                
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        
        if total_consumed > 0:
            item_bonus = total_consumed * 5
            final_reward += item_bonus
            details_str = "、".join(consumed_details)
            item_bonus_text += f"\n\n🍬 零食分享：年年把你背包里的【{details_str}】分给了店里的其他猫咪和客人，大家非常开心！店长额外奖励了 {item_bonus} 条小鱼干！"



    if any(item in inventory for item in ["冰凉的鹅卵石", "漂亮的石头"]) and job_id == "jewelry_apprentice":
        shiny_list = ["冰凉的鹅卵石", "漂亮的石头"]
        total_consumed = 0
        consumed_details = []
        
        for shiny in shiny_list:
            if shiny in inventory:
                available = inventory.count(shiny)
                consume_amount = min(available, 1) # 限量消耗
                consume_item(shiny, consume_amount)
                for _ in range(consume_amount): inventory.remove(shiny)
                total_consumed += consume_amount
                consumed_details.append(f"{shiny}x{consume_amount}")
                
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        
        if total_consumed > 0:
            item_bonus = total_consumed * 8 # 珠宝店出手阔绰，单价给高点
            final_reward += item_bonus
            details_str = "、".join(consumed_details)
            item_bonus_text += f"\n\n💎 变废为宝：你拿出【{details_str}】，老板稍微加工抛光了一下，竟然当做工艺品卖出了不错的价钱！分了你 {item_bonus} 条小鱼干！"


    if "破损的零件" in inventory and job_id == "evil_scientist_lab":
        available = inventory.count("破损的零件")
        consume_amount = min(available, 10)
        consume_item("破损的零件", consume_amount)
        for _ in range(consume_amount): inventory.remove("破损的零件")
        update_user_assets_hybrid(user_id, {'inventory': inventory})
        
        item_bonus = consume_amount * 6
        final_reward += item_bonus
        item_bonus_text += f"\n\n⚙️ 零件回收：万博士两眼放光地盯上了你带来的【破损的零件x{consume_amount}】，说这正是他那台“末日喵喵机”缺少的部件！他爽快地支付了收购费！ (额外获得 {item_bonus} 条小鱼干)"
            
    # ---
    # ---

# 5.2.5 启迪香薰Buff加成
    active_buffs = user.get('active_buffs', [])
    current_time = time.time()
    # 查找并移除过期的Buff，避免逻辑混淆
    valid_buffs = [b for b in active_buffs if not (isinstance(b, dict) and 'expires_at' in b and b['expires_at'] <= current_time)]
    
    # 汇总增益效果。
    total_buff_percentage = 0.0
    buff_details_text = "" # 用于存放每个buff的独立触发说明

    for buff in valid_buffs:
        if not isinstance(buff, dict):
            continue

        # 分支1: 处理影响“打工收益”的Buff
        effect_id = buff.get("effect_id")
        if effect_id == "inspiration_buff":
            total_buff_percentage += buff.get("value", 0.2)
            buff_details_text += f"\n✨ 灵感启发：【启迪香薰】的效果让你事半功倍！"
        elif effect_id == "work_buff":
            total_buff_percentage += buff.get("value", 0.2)
            buff_details_text += f"\n🍱 美食之力：【元气满满鳗鱼饭】让你浑身充满了干劲！"
        elif effect_id == "dragon_power_buff":
            total_buff_percentage += buff.get("work_bonus", 0.25)
            buff_details_text += f"\n🐉 龙之力：【灵草鹿肉排】的力量让你充满了干劲！"
        
        # 分支2: 处理影响“事件概率”的Buff
        elif effect_id == "work_event_buff":
            event_chance_bonus = buff.get("value", 0.1)
            modified_event_chance += event_chance_bonus # 直接增加到事件概率上
            buff_details_text += f"\n🧠 灵光一闪：【灵感蘑菇汤】让你更容易发现意外惊喜！"

    # 在循环结束后，统一计算总的“收益”加成
    if total_buff_percentage > 0:
        percentage_bonus_reward = int(base_reward * total_buff_percentage)
        final_reward += percentage_bonus_reward
        # 将所有触发的Buff效果文本组合起来
        item_bonus_text += f"{buff_details_text}\n💖 年年的祝福：在各种神奇力量的帮助下(总计收益加成: {total_buff_percentage:.0%})，你额外获得了 {percentage_bonus_reward} 条小鱼干！"
    else:
        # 如果只有事件概率等非收益类Buff，也确保其提示文本被显示
        item_bonus_text += buff_details_text

    # 如果有Buff被消耗或过期，则更新用户数据
    if len(valid_buffs) != len(active_buffs):
        active_buffs[:] = valid_buffs
        update_user_assets_hybrid(user_id, {'active_buffs': active_buffs})

    # 5.3 随机事件奖励
    if random.random() < modified_event_chance: # 使用熟练度修正后的概率
        event_bonus = random.randint(job["event"]["bonus"][0], job["event"]["bonus"][1])
        final_reward += event_bonus
        event_text = "\n\n✨ 突发事件！ " + random.choice(job["event"]["text"]) + f" (额外获得 {event_bonus} 条小鱼干！)"

        # 事件触发后判断是否获得道具。
        if "item_reward" in job["event"] and random.random() < job["event"]["item_reward"]["chance"]:
            item_name = job["event"]["item_reward"]["name"]
            # 再次获取背包，确保数据最新
            current_inventory = get_or_create_user(user_id).get('inventory', [])
            if item_name not in current_inventory: # 避免重复获得某些独特道具（如果需要）
                produce_item(item_name, 1) # 记录事件道具产出
                current_inventory.append(item_name)
                update_user_assets_hybrid(user_id, {'inventory': current_inventory})
                event_text += f"\n意外收获：在混乱中，你似乎捡到了一个【{item_name}】！"

    # 检查工作本身是否定义了基础的道具奖励（区别于事件奖励）
    if "item_reward" in job and "event" not in job["item_reward"]: # 读取奖励结果中的顶层 item_reward。
        base_item_reward_info = job["item_reward"]
        if random.random() < base_item_reward_info.get("chance", 0):
            item_name = base_item_reward_info["name"]
            
            # 再次获取最新的背包数据进行操作
            current_inventory = get_or_create_user(user_id).get('inventory', [])
            produce_item(item_name, 1) # 记录基础道具产出
            current_inventory.append(item_name)
            update_user_assets_hybrid(user_id, {'inventory': current_inventory})
            # 将这个奖励信息添加到 item_bonus_text 中，与其他道具信息一起显示
            item_bonus_text += f"\n\n🛠️ 工作产出：辛勤的劳动没有白费，你发现了一些有用的材料【{item_name}】！"

    # 5.4 好感度加成
    favorability = user.get('favorability', 0)
    # 好感度越高，触发概率越大
    if favorability > 50 and random.random() < (favorability / 500): # 好感度250时，有50%概率触发
        favor_bonus = int(final_reward * (random.randint(10, 30) / 100)) # 额外奖励总收入的10-30%
        final_reward += favor_bonus
        favor_bonus_text = f"\n\n❤️ 年年的关心：“哼，看你这么努力，这些就当是本猫娘赏你的啦！” (年年偷偷塞给你 {favor_bonus} 条小鱼干)"

    # 6. 更新用户数据
    # 提升对应工作的熟练度
    work_prof[job_id] = current_prof + 1

    if work_prof[job_id] >= 50:
        await grant_achievement(bot, event, user_id, "职场达人")

# 在更新数据库之前，记录最终的小鱼干总产出或消耗
    if final_reward > 0:
        produce_item("小鱼干", final_reward)
# 单次高收益触发“打工皇帝”
        if final_reward >= 500:
            await grant_achievement(bot, event, user_id, "打工皇帝")
    elif final_reward < 0:
        # 如果扣成了负数，记录为消耗，保持大盘账目平齐！
        consume_item("小鱼干", abs(final_reward))
        await grant_achievement(bot, event, user_id, "倒贴上班")

    # 【风险防御】防止玩家因为年年搞破坏或坏运气而破产欠债
    new_fish_count = max(0, user['fish_count'] + final_reward)
    
    # 将小鱼干和熟练度数据整合，一次性更新数据库，效率更高
    update_data = {
        'fish_count': new_fish_count,
        'work_proficiency': work_prof
    }
    update_user_assets_hybrid(user_id, update_data)
    if all(
        int(work_prof.get(work_id, 0)) >= 10
        for work_id in WORK_JOBS
    ):
        await grant_achievement(
            bot, event, user_id, "十张工牌都磨亮了"
        )

# 增加全局打工疲劳度并落盘
    bot_state["daily_fatigue"] = bot_state.get("daily_fatigue", 0) + 1
    save_bot_state()

    # 6.5 结算工作对心情的影响
    mood_change_text = "" # 用于存放心情变化的描述文本
    if "mood_effect" in job:
        effect = job["mood_effect"]
        
        # 按情感共鸣调整触发参数。
        has_resonance = user.get('has_emotional_resonance', False)
        duration_mult = 2 if has_resonance else 1
        actual_potency = effect["potency"]
        force_trigger = False
        guarantee_used_now = False
        
        import datetime
        today_str = str(datetime.date.today())
        
        if has_resonance:
            # 削减负面情绪触发概率（原概率的一半，并非完全消除以保持平衡）
            if effect["type"] in ["stressful", "sleepy", "sadness", "anxious", "lazy"]:
                actual_potency = effect["potency"] * 0.5
            # 每日必定触发一次正面工作情绪
            elif effect["type"] in ["healing", "proud", "wonder", "satisfied", "anticipation"]:
                if user.get('daily_resonance_used_date') != today_str:
                    force_trigger = True
                    
        # 统一判断本次是否触发
        is_triggered = force_trigger or (random.random() < actual_potency)

        # 仅在心情不是“开心”的时候，治愈类工作才可能生效
        if effect["type"] == "healing" and mood != "开心" and is_triggered:
            # 复用 bot_helpers.py 中的现有函数
            from common.bot_helpers import change_mood_temporarily
            # 异步执行心情改变任务，持续60分钟
            asyncio.create_task(change_mood_temporarily("开心", 60 * duration_mult))
            mood_change_text = f"\n\n💖 心灵治愈：这份轻松的工作让年年的心情舒畅了起来，她的心情在接下来{'两' if duration_mult == 2 else '一'}小时内都会是【开心】哦！"
            if force_trigger: guarantee_used_now = True
        # 仅在心情不是“烦躁”的时候，压力类工作才可能生效
        elif effect["type"] == "stressful" and mood != "烦躁" and is_triggered:
            from common.bot_helpers import change_mood_temporarily
            # 异步执行心情改变任务，持续30分钟
            asyncio.create_task(change_mood_temporarily("烦躁", 30 * duration_mult))
            mood_change_text = f"\n\n🌧️ 压力累积：这份奇怪的工作让年年感到很不舒服，她的心情在接下来{'一小时' if duration_mult == 2 else '半小时'}内都会变得【烦躁】！"
        # 处理“得意”心情
        elif effect["type"] == "proud" and mood != "得意" and is_triggered:
            from common.bot_helpers import change_mood_temporarily
            asyncio.create_task(change_mood_temporarily("得意", 30 * duration_mult))
            mood_change_text = f"\n\n👑 万众瞩目：在聚光灯下，年年感觉自己就是世界的中心！这种感觉让她在接下来{'一小时' if duration_mult == 2 else '半小时'}内心情都会是【得意】的！"
            if force_trigger: guarantee_used_now = True
        # 处理“困倦”心情
        elif effect["type"] == "sleepy" and mood != "困倦" and is_triggered:
            from common.bot_helpers import change_mood_temporarily
            asyncio.create_task(change_mood_temporarily("困倦", 60 * duration_mult))
            mood_change_text = f"\n\n💤 眼皮打架：安静的氛围和书本的香气是最好的催眠剂...工作结束后，年年已经困得睁不开眼了，她的心情在接下来{'两' if duration_mult == 2 else '一'}小时内都会是【困倦】。"
        # 处理“伤感”心情
        elif effect["type"] == "sadness" and mood != "伤感" and is_triggered:
            from common.bot_helpers import change_mood_temporarily
            asyncio.create_task(change_mood_temporarily("伤感", 60 * duration_mult))
            mood_change_text = f"\n\n💧 轻声叹息：窥探他人失落的梦境是一件消耗心神的事。那些残留的悲伤情绪影响了年年，她的心情在接下来{'两' if duration_mult == 2 else '一'}小时内会变得有些【伤感】。"
        # 处理“好奇”心情
        elif effect["type"] == "wonder" and mood != "好奇" and is_triggered:
            from common.bot_helpers import change_mood_temporarily
            asyncio.create_task(change_mood_temporarily("好奇", 60 * duration_mult))
            mood_change_text = f"\n\n✨ 星海遐思：浩瀚的星海勾起了年年无穷的求知欲。宇宙里还藏着多少秘密呢？她的心情在接下来{'两' if duration_mult == 2 else '一'}小时内都会是【好奇】的！"
            if force_trigger: guarantee_used_now = True
        # 处理“不安”心情
        elif effect["type"] == "anxious" and mood != "不安" and is_triggered:
            from common.bot_helpers import change_mood_temporarily
            asyncio.create_task(change_mood_temporarily("不安", 30 * duration_mult))
            mood_change_text = f"\n\n😨 深海恐惧：深海的黑暗与孤寂让年年感到一丝恐惧，总感觉有什么东西在凝视着你们...她的心情在接下来{'一小时' if duration_mult == 2 else '半小时'}内会变得有些【不安】。"
        # 处理“满足”心情
        elif effect["type"] == "satisfied" and mood != "满足" and is_triggered:
            from common.bot_helpers import change_mood_temporarily
            asyncio.create_task(change_mood_temporarily("满足", 60 * duration_mult))
            mood_change_text = f"\n\n😊 心满意足：闪闪发光的宝石让猫咪无法抗拒！能和这么多亮晶晶的宝贝待在一起，年年感到无比幸福。她的心情在接下来{'两' if duration_mult == 2 else '一'}小时内都会是【满足】的！"
            if force_trigger: guarantee_used_now = True

     # 处理“慵懒”心情
        elif effect["type"] == "lazy" and mood != "慵懒" and is_triggered:
            from common.bot_helpers import change_mood_temporarily
            asyncio.create_task(change_mood_temporarily("慵懒", 60 * duration_mult))
            mood_change_text = f"\n\n🥱 毫无干劲：便利店的工作实在太无聊啦，年年打了个大大的哈欠，只想赶紧下班躺平。她的心情在接下来{'两' if duration_mult == 2 else '一'}小时内会变成【慵懒】。"

        # 处理“期待”心情
        elif effect["type"] == "anticipation" and mood != "期待" and is_triggered:
            from common.bot_helpers import change_mood_temporarily
            asyncio.create_task(change_mood_temporarily("期待", 60 * duration_mult))
            mood_change_text = f"\n\n🤩 满怀期待：废都里藏着无数旧时代的宝藏！每一次挖掘都像在拆盲盒，年年对下一次的发现充满了向往！她的心情在接下来{'两' if duration_mult == 2 else '一'}小时内都会是【期待】的！"
            if force_trigger: guarantee_used_now = True
            
        # 如果情感共鸣保底触发成功，记录今天已经使用并增加特殊文本提示
        if guarantee_used_now:
            update_user_assets_hybrid(user_id, {'daily_resonance_used_date': today_str})
            mood_change_text += " (✨情感共鸣：今日情绪指引已生效！)"

    greenhouse_note = ""
    if job_id == "memory_mender":
        try:
            source_result = record_greenhouse_source_progress(
                user_id,
                "memory_work",
                event_key=f"memory-work:{user_id}:{int(current_time * 1000)}",
            )
            if source_result.get("status") == "encounter":
                greenhouse_note = "\n\n" + str(source_result.get("notice", ""))
        except Exception as error:
            print(f"[梦境温室联动] 回忆修复来客记录失败: {error}")

    # 7. 发送最终结果
    end_message = random.choice(job["end"])
    summary_message = f"\n\n打工结束！你获得了 {base_reward} 条小鱼干。{proficiency_text}{mood_effect_text}{item_bonus_text}{event_text}{favor_bonus_text}{mood_change_text}\n你现在共有 {new_fish_count} 条小鱼干。{greenhouse_note}"

    await matcher.finish(MessageSegment.at(user_id) + " " + end_message + summary_message)


# 打工策略与黑名单指令
work_strategy_matcher = on_command("打工策略", aliases={"打工拉黑"}, priority=5, block=True)

@work_strategy_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    msg = args.extract_plain_text().strip().split()
    command_name = event.get_plaintext().split()[0] # 获取玩家是用哪个前缀触发的

    if len(msg) != 2 or msg[1] not in ["开启", "关闭"]:
        await work_strategy_matcher.finish(f"“笨蛋两脚兽，格式都不对喵！”\n请输入：{command_name} <工作名称> <开启/关闭>\n例如：{command_name} 便利店帮工 关闭")
        return
        
    job_name = msg[0]
    action = msg[1]
    
    # 根据中文名称反查 job_id
    target_job_id = None
    for j_id, j_info in WORK_JOBS.items():
        if j_info["name"] == job_name:
            target_job_id = j_id
            break
            
    if not target_job_id:
        await work_strategy_matcher.finish(f"“【{job_name}】是什么鬼地方？本猫娘完全没听说过喵！”")
        return

    work_prof = user.get('work_proficiency', {})
    current_prof = work_prof.get(target_job_id, 0)

   # 处理【打工策略】(消耗道具开关)
    if "策略" in command_name:
        UNLOCK_PROF_STRATEGY = 3  # 低门槛：3点熟练度
        if current_prof < UNLOCK_PROF_STRATEGY:
            await work_strategy_matcher.finish(f"“哼，你对【{job_name}】还不熟呢（当前熟练度：{current_prof}/{UNLOCK_PROF_STRATEGY}），瞎指挥什么？再多干点活再说喵！”")
            return
            
        work_strategies = user.get('work_strategies', {})
        work_strategies[target_job_id] = (action == "开启")
        update_user_assets_hybrid(user_id, {'work_strategies': work_strategies})
        
        if action == "开启":
            await work_strategy_matcher.finish(f"“好啦好啦，我知道了！以后去【{job_name}】打工时，我会看情况帮你用掉背包里的道具的！”")
        else:
            await work_strategy_matcher.finish(f"“哼，这么抠门...行吧！以后去【{job_name}】会少用你的贵重道具的，满意了吧喵？”")

    # 处理【打工拉黑】(职业黑名单开关)
    elif "拉黑" in command_name:
        UNLOCK_PROF_BLACKLIST = 10 # 高门槛：10点熟练度
        if current_prof < UNLOCK_PROF_BLACKLIST:
            await work_strategy_matcher.finish(f"“抗议无效！你在这行还没资格挑三拣四喵（当前熟练度：{current_prof}/{UNLOCK_PROF_BLACKLIST}），只有老资历才可以喵！”")
            return
            
        disabled_jobs = user.get('disabled_jobs', [])
        if action == "开启": # 开启拉黑
            if target_job_id not in disabled_jobs:
                disabled_jobs.append(target_job_id)
            update_user_assets_hybrid(user_id, {'disabled_jobs': disabled_jobs})
            await work_strategy_matcher.finish(f"“其实...我也觉得【{job_name}】太累人了。既然你不喜欢，那我们以后绝对不去了！我就知道，你也是心疼我的对吧喵？”")
        else: # 关闭拉黑 (恢复工作)
            if target_job_id in disabled_jobs:
                disabled_jobs.remove(target_job_id)
            update_user_assets_hybrid(user_id, {'disabled_jobs': disabled_jobs})
            await work_strategy_matcher.finish(f"“勉为其难把【{job_name}】加回来好了...要是干得不开心，没有十条小鱼干哄我，我随时会罢工的！”")
