import random
import asyncio
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment

# 从通用管理器导入数据处理功能
from common.data_manager import get_or_create_user, record_command_usage, update_last_interaction
from common.config import MASTER_ID, bot_state
from .achievements import grant_achievement

# 高好感度专属菜品 (好感度 >= 50)
high_favor_recipes = [
    {"action": "年年看到你来了，脸颊微红，特地为你准备了...", "name": "心意满满·爱心煎蛋吐司", "description": "一片烤得恰到好处的吐司，中间的煎蛋是完美的爱心形状，旁边还用番茄酱画了一只小猫。", "comment": "哼...这、这个只做给你一个人哦！要全部吃完，不许剩！听到了没有！"},
    {"action": "年年哼着不成调的歌，小心翼翼地把她最爱的小鱼干拿了出来...", "name": "私藏珍品·猫咪盖饭", "description": "在热气腾腾的米饭上，铺上了一层炒蛋丝，再放上年年珍藏的、最美味的一条小鱼干。", "comment": "我最喜欢的小鱼干...分你一半...不，全都给你！你、你可要心怀感激地吃掉！"},
    {"action": "年年踮起脚尖，从柜子最高层拿出了一个漂亮的玻璃杯...", "name": "暖心暖胃·蜂蜜牛奶", "description": "温热的牛奶中加入了甜甜的蜂蜜，上面还撒了些许肉桂粉，散发着让人安心的香气。", "comment": "喝、喝完这个就快去睡觉！我、我才不是担心你着凉呢！只是...只是牛奶剩下了而已！"},
    {"action": "厨房里传来了轻快的“哒哒”切菜声，年年似乎心情很好...", "name": "活力四射·水果沙拉", "description": "切成猫爪形状的苹果、草莓和哈密瓜，淋上了酸甜的酸奶，看起来就让人心情愉快。", "comment": "多吃点水果对身体好，你最近看起来都瘦了...我、我可没有在关心你哦！"},
    {"action": "年年拿出擀面杖，非常努力地在制作着什么...", "name": "独家秘制·猫爪曲奇", "description": "一盘烤得金黄酥脆的黄油曲奇，每一块都是可爱的猫爪形状，中间的肉垫还是粉色的草莓味。", "comment": "嘿嘿，这个形状是不是很可爱？尝尝看吧！能得到本猫娘亲手制作的点心，你应该感到荣幸！"},
    {"action": "年年拿出了一个精致的便当盒，一层层地往里摆放着食物...", "name": "郊游限定·豪华便当", "description": "章鱼形状的小香肠、厚蛋烧、西兰花，还有捏成小猫形状的饭团。是倾注了心意的作品。", "comment": "下次...下次天气好的时候，要不要一起去公园？我、我可以准备这个...你...你要是想去的话..."},
    {"action": "年年戴上了护目镜，看起来非常专业地在摇晃着调酒器...", "name": "特调饮品·草莓猫猫拳", "description": "粉红色的草莓苏打水，里面漂浮着Q弹的荔枝味爆爆珠，喝起来清爽又好玩。", "comment": "尝尝我的新发明！喝下去就会充满活力，像被猫猫拳打中一样精神！好喝吧？快夸我！"},
    {"action": "年年正在专注地熬煮着什么，空气中弥漫着甜美的香气...", "name": "治愈魔法·南瓜浓汤", "description": "金黄色的南瓜浓汤，口感绵密顺滑，上面用奶油画了一个笑脸，温暖你的心和胃。", "comment": "看你最近好像很累的样子...这个有补充魔力的效果哦！...哼，才、才不是特意为你做的..."},
    {"action": "年年神秘地一笑，端出了一碗看起来很高级的甜点...", "name": "甜蜜惊喜·焦糖布丁", "description": "Q弹嫩滑的布丁，配上微苦的焦糖酱，顶上还有一颗鲜红的樱桃，是完美的饭后甜点。", "comment": "这可是我练习了好久才成功的...只给你一个人尝！味道...怎么样？好吃吗？"},
    {"action": "年年把一整条鱼放进了烤箱，满怀期待地等待着...", "name": "究极款待·盐烤秋刀鱼", "description": "整条秋刀鱼烤得外皮焦香，鱼肉鲜嫩多汁，挤上一点柠檬，风味绝佳。", "comment": "这可是最高规格的款待了！一般两脚兽我才不给他们吃鱼呢！快，趁热吃！"},
    {"action": "年年哼着歌，熟练地打蛋、炒饭...", "name": "小鱼干究极增鲜炒饭", "description": "米饭粒粒金黄，里面混着香酥小鱼干和蔬菜粒，鲜味十足，是猫咪和人类都无法抗拒的美味。", "comment": "这可是我的私房菜谱，一般人我才不给他做呢！...里面的小鱼干我帮你多加了一条哦。"},
    {"action": "年年叼着一条鱼，一脸严肃地把它放在了烤架上...", "name": "猫的报恩（烤鱼）", "description": "一条烤得恰到好处的鱼，只撒了些许盐花，保留了最纯粹的鲜美。", "comment": "这、这是我珍藏的...看你平时还算顺眼，就分你一条...不许说不好吃！"},
    {"action": "年年小心翼翼地捏着饭团，盖上了一片超大的三文鱼...", "name": "好像能动的三文鱼寿司", "description": "一片极其新鲜、甚至让你怀疑它是不是还在呼吸的三文鱼，覆盖在小小的饭团上。", "comment": "新鲜！懂吗？这才是寿司的精髓！快吃，不然它要自己游走了！"},
    {"action": "年年拿出珍藏的草莓和奶油，认真地装饰着...", "name": "甜蜜草莓奶油蛋糕", "description": "松软的蛋糕胚上覆盖着厚厚的奶油和新鲜的草莓，看起来就非常幸福。", "comment": "嘿嘿，这个是专门为你做的哦，快尝尝看嘛！"},
    {"action": "年年为你泡了一杯蜂蜜柚子茶，还细心地调整了温度...", "name": "暖心蜂蜜柚子茶", "description": "酸甜适中，温度刚好，喝下去感觉整个身体都暖洋洋的。", "comment": "多喝点热的，对身体好。...我、我只是顺手而已啦！"},
    {"action": "年年变戏法一样拿出了一整套便当盒...", "name": "心意满满爱心便当", "description": "便当里有章鱼形状的香肠、小兔子苹果，还有用海苔剪出的小猫脸饭团。", "comment": "当、当心别噎着！我...我可花了不少时间准备呢。"},
    {"action": "年年用小奶锅咕噜咕噜地煮着什么...", "name": "浓情鸡茸蘑菇汤", "description": "奶香浓郁的汤里充满了鸡肉和蘑菇的鲜美，非常开胃。", "comment": "快趁热喝，凉了就不好喝了哦。"},
    {"action": "年年将糯米粉和豆沙揉在一起，脸上都沾了白色的粉末...", "name": "软糯豆沙团子", "description": "Q弹软糯的团子，里面是甜而不腻的豆沙馅。", "comment": "这个...给你。不许笑我脸上的面粉！"},
    {"action": "年年将烤好的鳗鱼刷上秘制酱汁，铺在米饭上...", "name": "元气满满鳗鱼饭", "description": "大块的蒲烧鳗鱼覆盖在米饭上，酱汁渗透下去，每一口都是满足。", "comment": "吃了这个，下午就不会犯困了！...大概吧。"},
    {"action": "年年小心地用模具压出一个个猫爪形状...", "name": "入口即化的猫爪果冻", "description": "粉色的、颤巍巍的猫爪果冻，是水蜜桃味的，冰冰凉凉。", "comment": "这个超可爱的吧！快夸我！"},
]


# 菜肴数据 (好感度-19到49之间)
cooking_recipes = [
    # 原有菜品
    {"action": "年年叮叮当当地在厨房忙活了一阵...", "name": "猫爪棉花糖热可可", "description": "一杯热腾腾的香浓可可，上面漂浮着一颗快要融化的猫爪形状的棉花糖。", "comment": "哼，不是什么大不了的菜...只是看你好像很冷的样子才做的，喝、喝完快点去工作！"},
    {"action": "年年系上围裙，一本正经地颠了颠锅...", "name": "忘了放盐的番茄炒蛋", "description": "颜色金黄鲜红，看起来非常有食欲，但尝了一口后发现...好像缺了点什么。", "comment": "我、我才不是忘了放盐！这是为了追求食材本身鲜味的...健康高级料理！你懂不懂啊！"},
    {"action": "年年手忙脚乱地在厨房里跑来跑去...", "name": "心惊胆战土豆丝", "description": "每一根土豆丝都切得粗细不均，充满了野性的感觉。据说年年差点切到自己的爪子。", "comment": "看、看到了吗！这可是本猫娘冒着生命危险才炒好的菜！你要满怀感激地吃完，一根都不许剩！"},
    {"action": "年年拿出了珍藏的木天蓼粉末，露出了神秘的微笑...", "name": "猫薄荷上瘾凉拌黄瓜", "description": "清脆的黄瓜上撒了些奇怪的绿色粉末，闻起来有股奇异的清香，让人欲罢不能。", "comment": "吃了这个，你今天就会变得非常开心哦，会一直傻笑个不停...大概。喵~"},
    {"action": "年年哼着歌，熟练地打蛋、炒饭...", "name": "小鱼干究极增鲜炒饭", "description": "米饭粒粒金黄，里面混着香酥小鱼干和蔬菜粒，鲜味十足，是猫咪和人类都无法抗拒的美味。", "comment": "这可是我的私房菜谱，一般人我才不给他做呢！...里面的小鱼干我帮你多加了一条哦。"},
    {"action": "年年把冰箱里所有能吃的东西都拿了出来...", "name": "勇气可嘉炖一切", "description": "一锅色彩斑斓、内容丰富的大杂烩，里面有蘑菇、番茄、鸡肉，好像还有...橡皮糖？", "comment": "咕噜咕噜...充满了未知的惊喜，敢吃完你就是真正的勇士！"},
    {"action": "厨房里传来一股浓烈的焦味...", "name": "炭烧风味爱心煎蛋", "description": "一个心形的煎蛋，虽然边缘部分已经完全碳化，但中间的蛋黄还是完美的溏心。", "comment": "这、这是最近流行的焦香风味！艺术！你不懂就不要乱说！...中间的蛋黄还是可以吃的啦..."},
    {"action": "年年往锅里倒入了半瓶酱油...", "name": "绝对·咸鱼·意大利面", "description": "面条被浓郁的酱油染成了深褐色，几块咸鱼零星地点缀在其中，咸得令人发指。", "comment": "呜...好像手抖了一下...你、你就当是在补充盐分好了！对身体有好处的！"},
    {"action": "年年拿出了一整袋彩虹糖...", "name": "视觉冲击型彩虹糖炒鸡丁", "description": "融化的彩虹糖浆包裹着每一块鸡丁，呈现出光怪陆离的色彩。味道...一言难尽。", "comment": "哼，这是我新开发的菜式，不好看吗？味道不重要，能发朋友圈就行了！"},
    {"action": "年年捂着眼睛，一边流泪一边切着洋葱...", "name": "催人泪下洋葱圈", "description": "炸得金黄酥脆的洋葱圈，但似乎蕴含着制作者的悲伤，让人吃着吃着也想流泪。", "comment": "都怪这洋葱...我才、才没有哭呢！这个给你吃，不许笑！"},
    {"action": "年年试图在蛋皮上用番茄酱画画，结果手一抖，画成了一团乱麻...", "name": "绝对防御蛋包饭", "description": "金黄色的蛋皮完美地包裹着米饭，但上面的番茄酱图案抽象得仿佛某种上古结界。", "comment": "才、才不是画失败了！这叫...这叫印象派！对，能抵挡一切卡路里的结界！"},
    {"action": "年年精准地将食材分层，但面包片好像忘了烤...", "name": "微妙距离感三明治", "description": "生菜、火腿和芝士被整齐地夹在两片冰冷柔软的白面包之间。", "comment": "我只是想让你尝尝食材最原始的味道而已，别、别误会了！"},
    {"action": "厨房里飘来浓郁的咖喱香气，年年自信地端出了一大盘...", "name": "忘了放肉的咖喱", "description": "浓稠的咖喱酱汁里，漂浮着土豆和胡萝卜，它们看起来有点孤单。", "comment": "哼，今天是健康素食日！对身体好，你就心怀感激地吃吧！"},
    {"action": "年年从烤箱里拿出一盘可爱的猫爪形饼干，但传来了“梆”的一声...", "name": "硬邦邦猫爪饼干", "description": "外形100分，是可爱的粉色肉垫形状，但硬度堪比钻石，或许可以用来防身。", "comment": "这是磨牙饼干！专门给你这种牙痒痒的家伙准备的！"},
    {"action": "年年尝试制作熔岩巧克力蛋糕，但好像没掌握好时间...", "name": "能喝的熔岩巧克力", "description": "与其说是蛋糕，不如说是一杯滚烫、浓郁、随时会喷发的巧克力岩浆。", "comment": "快...快喝掉！不然它就要凝固了！烫、烫嘴可不关我事！"},
    {"action": "年年哼着歌，从冰箱里拿出了一根顶花带刺的黄瓜...然后直接放进了盘子。", "name": "一整根黄瓜沙拉", "description": "盘子中央躺着一根完整的、未经雕琢的黄瓜，旁边挤了一点沙拉酱。", "comment": "这叫...极简主义！让你感受食物最完整的形态！自己动嘴，哼！"},
    {"action": "年年小心翼翼地捏着饭团，盖上了一片超大的三文鱼...", "name": "好像能动的三文鱼寿司", "description": "一片极其新鲜、甚至让你怀疑它是不是还在呼吸的三文鱼，覆盖在小小的饭团上。", "comment": "新鲜！懂吗？这才是寿司的精髓！快吃，不然它要自己游走了！"},
    {"action": "年年叼着一条鱼，一脸严肃地把它放在了烤架上...", "name": "猫的报恩（烤鱼）", "description": "一条烤得恰到好处的鱼，只撒了些许盐花，保留了最纯粹的鲜美。", "comment": "这、这是我珍藏的...看你平时还算顺眼，就分你一条...不许说不好吃！"},
    {"action": "年年突发奇想，觉得拉面和冰淇淋的组合一定很棒...", "name": "海盐冰淇淋拉面", "description": "在热气腾腾的拉面汤上，漂浮着一颗正在融化的蓝色海盐冰淇淋球。", "comment": "冷热交替，甜咸碰撞，这可是最新潮的吃法！你这种两脚兽是不会懂的！"},
    {"action": "年年神秘地笑着，煮了一锅五颜六色的汤圆...", "name": "无法预测的命运汤圆", "description": "看起来是普通的汤圆，但馅料包含花生、芥末、辣椒、巧克力等一切可能。", "comment": "每一口都是一次冒险，喵哈哈~ 吃到什么就看你的运气了！"}
]

# 低好感度专属菜品 (好感度 <= -20)
low_favor_recipes = [
    {"action": "年年瞥了你一眼，不情愿地从角落里拿出...", "name": "敷衍了事·一根胡萝卜", "description": "一根没有清洗、甚至还带着泥土的胡萝卜，被随意地丢在盘子里。", "comment": "喏，给你。爱吃不吃。"},
    {"action": "年年从水龙头接了点水，倒进碗里...", "name": "清心寡欲·白开水汤", "description": "一碗平平无奇的白开水，或许，你可以称之为“零卡路里健康汤”。", "comment": "别吵了，快喝吧。"},
    {"action": "年年翻了翻垃圾桶，好像找到了什么...", "name": "昨日遗物·啃过的苹果核", "description": "一个已经氧化发黄的苹果核，上面还有细小的牙印，不知道是谁的。", "comment": "还有能吃的部分，别浪费。"},
    {"action": "年年把吐司机按了下去，然后忘记了这件事...", "name": "地狱之火·全炭吐司", "description": "一片通体漆黑，散发着浓烈焦味的吐司，硬度堪比石头。", "comment": "能吃。大概。"},
    {"action": "年年从地上捡起一片菜叶，用水随便冲了冲...", "name": "自然馈赠·单叶沙拉", "description": "就是一片菜叶，没有任何沙拉酱，充满了大自然最纯粹的味道。", "comment": "快吃，别烦我。"},
    {"action": "厨房里传来一声巨响，年年端着盘子出来了...", "name": "精神攻击·碎掉的盘子", "description": "盘子中间裂开了一条巨大的缝，上面什么菜都没有。", "comment": "盘子都比你努力，它裂开了。"},
    {"action": "年年犹豫了一下，从冰箱里拿出了过期的牛奶...", "name": "勇者试炼·变味酸奶", "description": "一杯散发着奇异酸味的粘稠液体，颜色有点奇怪，似乎还在微微冒泡。", "comment": "喝了能变强，你试试？"},
    {"action": "年年把盐罐子倒了过来...", "name": "生命之源·盐块", "description": "一大块粗盐，晶莹剔透，或许可以用来补充你一天所需的矿物质。", "comment": "...给你。"},
    {"action": "年年从鱼缸里捞出了一颗小石子...", "name": "磨牙棒·观赏石", "description": "一颗光滑的雨花石，洗干净后放在了碗里，看起来非常干净。", "comment": "我看你牙痒痒，给你磨牙。"},
    {"action": "年年思考了三秒钟，然后指了指空气...", "name": "皇帝的新菜", "description": "你看，它就在那里。多么美妙的菜肴，只有聪明的人才能看见。", "comment": "你看不到吗？啧..."},
    {"action": "年年冷漠地看了你一眼，从冰箱里拿出昨天的剩饭...", "name": "能吃就行的白米饭", "description": "就是一碗白米饭，甚至有点凉了。", "comment": "...给。"},
    {"action": "年年烦躁地把一些蔬菜切碎，扔进锅里...", "name": "不明所以的蔬菜沙拉", "description": "几种不知名的蔬菜被粗暴地混合在一起，没有沙拉酱。", "comment": "哼，给你这个就不错了，别挑三拣四的。"},
    {"action": "年年直接从水龙头接了一杯水...", "name": "凉白开", "description": "一杯平平无奇，甚至可能没烧开的水。", "comment": "喝吧，解渴。"},
    {"action": "年年拿出了一整颗柠檬，用力地挤出汁...", "name": "复仇柠檬水", "description": "一杯酸到面部扭曲的柠檬水，没有放糖。", "comment": "看你最近火气很大，给你降降火。"},
    {"action": "年年把吐司面包从袋子里拿出来，直接放到了盘子上...", "name": "未烘烤的吐司", "description": "就是一片普普通通的生吐司。", "comment": "自己想办法加热。"},
    {"action": "年年把锅烧得滚烫，然后打了个鸡蛋进去...", "name": "愤怒的全熟煎蛋", "description": "一个被煎得如同橡胶，边缘焦黑的鸡蛋。", "comment": "喏，你的蛋白质。"},
    {"action": "厨房里传来“啪”的一声，年年好像把盐罐子打翻了...", "name": "致死量的盐水", "description": "一杯清澈但喝一口就能让你怀疑人生的盐水。", "comment": "...手滑了。"},
    {"action": "年年拿出了一根蔫掉的黄瓜...", "name": "无灵魂的拍黄瓜", "description": "黄瓜被拍扁了，但仅此而已，没有蒜蓉，没有酱油，什么都没有。", "comment": "给你。"},
    {"action": "年年似乎在思考怎么才能让你不舒服...", "name": "温热的可乐", "description": "一罐被放在太阳下晒了半天的可乐，充满了气，但一点也不冰。", "comment": "给。"},
    {"action": "年年把一袋方便面捏碎，然后递给你...", "name": "干吃方便面", "description": "连调料包都没给你的干脆面。", "comment": "懒得开火。"},
]

# 极低好感度专属菜品 (好感度 <= -200)
very_low_favor_recipes = [
    {"action": "年年看都不看你，随手从地上捡起一块石头...", "name": "顽石一块", "description": "一块未经雕琢的普通石头，毫无疑问是不可食用的。", "comment": "想吃？做梦。"},
    {"action": "年年把昨天的抹布拧了拧...", "name": "抹布拧出的水", "description": "一小杯浑浊的液体，散发着难以言喻的复杂气味。", "comment": "口渴？"},
    {"action": "年年打了个哈欠，然后把一团猫毛吐了出来...", "name": "猫毛团子", "description": "一团毛茸茸的猫毛，看起来有点恶心，但年年似乎觉得这是恩赐。", "comment": "本猫娘的毛，珍贵着呢。"},
    {"action": "年年不知道从哪里摸出一只死蟑螂...", "name": "蛋白质补充剂·蟑螂干", "description": "一只被风干的蟑螂，腿部已经断裂，但依然保持着原有的形态。", "comment": "高蛋白，嘎嘣脆。"},
    {"action": "年年哼了一声，拿出了一个空碗...", "name": "空气料理", "description": "一个干净的空碗，里面什么都没有，只有无尽的虚无。", "comment": "自己想象。"},
    {"action": "年年把她的猫砂盆端了过来...", "name": "猫砂盆特饮", "description": "一些散发着异味的颗粒状物体，混合着不明液体。", "comment": "尝尝鲜。"},
    {"action": "年年把电视机打开，指了指屏幕...", "name": "电视节目", "description": "正在播放烹饪节目的电视屏幕，画面上是各种美味佳肴。", "comment": "看得到吃不着，哼。"},
    {"action": "年年拿出一根用过的牙签...", "name": "陈年老牙签", "description": "一根干枯的牙签，上面似乎还残留着一些不明物体。", "comment": "废物利用。"},
    {"action": "年年把她的尾巴摇了摇...", "name": "猫尾巴风味", "description": "只有一阵微风，和年年不耐烦的眼神。", "comment": "尝到了吗？"},
    {"action": "年年用力揉了揉眼睛，然后指了指你的鼻子...", "name": "鼻涕泡泡", "description": "一个透明的泡泡，正在你鼻尖摇摇欲坠。", "comment": "这个给你。"},
    {"action": "年年拿出一张废弃的报纸...", "name": "报纸沙拉", "description": "几页被撕碎的报纸，上面似乎还有一些油墨的痕迹。", "comment": "字多，可以慢慢看。"},
    {"action": "年年从她的指甲缝里抠出一点东西...", "name": "指甲缝里的宝藏", "description": "一些黑乎乎的、难以辨认的碎屑。", "comment": "都是精华。"},
    {"action": "年年把一颗废弃的纽扣丢到你面前...", "name": "纽扣饼干", "description": "一颗普通的塑料纽扣，毫无食用价值。", "comment": "饿了就啃吧。"},
    {"action": "年年从鞋底刮下一些脏东西...", "name": "鞋底泥", "description": "一小团混合着泥土和灰尘的黑色物质。", "comment": "天然无污染。"},
    {"action": "年年把一个空塑料袋递给你...", "name": "新鲜空气包", "description": "一个鼓鼓囊囊的塑料袋，里面只有空气。", "comment": "不谢。"},
    {"action": "年年拿起桌上的一支笔，在纸上乱涂乱画...", "name": "涂鸦特供餐", "description": "一张画满了抽象线条和不明图案的纸。", "comment": "自己看。"},
    {"action": "年年把她玩过的球拿过来，上面沾满了口水...", "name": "口水球", "description": "一个湿漉漉的、有猫咪口水味的球。", "comment": "我吃过的。"},
    {"action": "年年拿出她的猫抓板，指了指...", "name": "猫抓板碎屑", "description": "一些从猫抓板上掉下来的纸屑和木屑。", "comment": "自己捡。"},
    {"action": "年年把她的旧指甲刀递给你...", "name": "指甲刀", "description": "一个生锈的指甲刀。", "comment": "磨牙用。"},
    {"action": "年年把一块掉在地上的面包屑踩了几脚...", "name": "脚踩面包屑", "description": "一块被踩扁的、沾着灰尘的面包屑。", "comment": "别浪费。"},
    {"action": "年年拿出了她换下来的脏袜子...", "name": "袜子汤", "description": "一只散发着浓烈异味的脏袜子，被随意地丢在碗里。", "comment": "暖和。"},
    {"action": "年年从垃圾桶里翻出一截枯萎的菜叶...", "name": "垃圾桶沙拉", "description": "一截干瘪的、边缘发黄的菜叶，上面还带着些许不明污渍。", "comment": "新鲜出炉。"},
    {"action": "年年从不知道什么地方拿出了一个破旧的鼠标...", "name": "电子废料", "description": "一个布满灰尘、已经坏掉的旧鼠标。", "comment": "吃掉它。"},
    {"action": "年年把一小撮灰尘吹到你面前...", "name": "灰尘特调", "description": "一小撮在阳光下清晰可见的空气中的灰尘。", "comment": "免费的。"},
]

# 极度厌恶菜品 (好感度 <= -500)
extremely_low_favor_recipes = [
    {"action": "年年露出一个嫌弃的表情，把一个沾着泥土的瓦片扔了过来...", "name": "大地馈赠·瓦片", "description": "一片沾着泥土和青苔的破旧瓦片，上面依稀可见岁月的痕迹。", "comment": "滚。"},
    {"action": "年年直接拿起扫帚，把地上的灰尘扫进盘子里...", "name": "灰尘大餐", "description": "一盘混合着头发、纸屑和各种不明颗粒的灰尘。", "comment": "吃吧。"},
    {"action": "年年从马桶里捞出一些东西...", "name": "马桶特产", "description": "一些湿漉漉的、难以形容的漂浮物。", "comment": "新鲜的。"},
    {"action": "年年把她的猫爪伸出来，指了指你的脸...", "name": "猫爪印记", "description": "年年的爪子在你脸上留下的印记，没有任何实物。", "comment": "这是我的赐福。"},
    {"action": "年年拿出了一面破裂的镜子...", "name": "破碎的自我", "description": "一片尖锐的碎玻璃，反射出你扭曲的倒影。", "comment": "你配。"},
    {"action": "年年从花盆里挖出一些泥土...", "name": "花盆里的泥土", "description": "一小撮湿润的泥土，带着植物根部的气味。", "comment": "原生态。"},
    {"action": "年年把她玩过的沾满灰尘的毛线球丢给你...", "name": "灰尘毛线球", "description": "一个脏兮兮的毛线球，上面缠绕着无数灰尘和毛发。", "comment": "玩吧。"},
    {"action": "年年用指甲刮了刮墙壁...", "name": "墙皮碎屑", "description": "一些从墙壁上脱落的白色碎屑，带着一股石灰味。", "comment": "自己啃。"},
    {"action": "年年把她用过的猫砂铲递给你...", "name": "猫砂铲", "description": "一个沾着猫砂和不明污渍的猫砂铲。", "comment": "用这个吃。"},
    {"action": "年年拿出一个生锈的螺丝钉...", "name": "生锈的螺丝钉", "description": "一个被腐蚀的金属螺丝钉，上面布满了铁锈。", "comment": "补铁。"},
    {"action": "年年从抽屉里翻出一张过期的购物小票...", "name": "小票大餐", "description": "一张皱巴巴的购物小票，上面印着褪色的商品信息。", "comment": "看看你都买了什么。"},
    {"action": "年年把她的猫砂倒了一点点出来...", "name": "猫砂小吃", "description": "几颗散发着异味的猫砂颗粒。", "comment": "尝尝味道。"},
    {"action": "年年拿起一个空罐头盒，丢给你...", "name": "空罐头盒", "description": "一个没有任何食物残留的空罐头盒，边缘有些锋利。", "comment": "吃风。"},
    {"action": "年年把她的指甲剪了下来，丢到你面前...", "name": "猫爪甲片", "description": "几片锋利的猫指甲，带着猫咪特有的气味。", "comment": "收藏吧。"},
    {"action": "年年拿出一条已经干枯的虫子尸体...", "name": "虫子干", "description": "一条被压扁的、已经僵硬的虫子尸体。", "comment": "天然蛋白质。"},
    {"action": "年年把手机屏幕朝下，不情愿地递给你...", "name": "黑屏料理", "description": "一个黑屏的手机，反射着你的无奈。", "comment": "自己玩。"},
    {"action": "年年拿起一把枯萎的树叶...", "name": "枯叶沙拉", "description": "几片已经枯黄、卷曲的树叶，毫无生机。", "comment": "有机的。"},
    {"action": "年年从不知道什么地方找到了一根牙线...", "name": "用过的牙线", "description": "一根被使用过的牙线，上面沾着不明残渣。", "comment": "清理口腔。"},
    {"action": "年年把她的旧玩具球掰碎了，丢给你...", "name": "破碎的玩具", "description": "一些由塑料和橡胶组成的破碎玩具碎片。", "comment": "慢慢啃。"},
    {"action": "年年把她舔过的盘子递给你...", "name": "舔过的盘子", "description": "一个被舔得干干净净的盘子，上面残留着猫咪的口水痕迹。", "comment": "不用洗了。"},
    {"action": "年年拿起一个空水杯，把水槽里的水垢刮了一点下来...", "name": "水垢结晶", "description": "一些灰白色、粗糙的结晶体，散发着微弱的霉味。", "comment": "纯天然矿物质。"},
    {"action": "年年从角落里踢出一个破旧的瓶盖...", "name": "瓶盖饼干", "description": "一个生锈的金属瓶盖，边缘有些锋利。", "comment": "别划到手。"},
    {"action": "年年不耐烦地把她的猫薄荷垫子塞到你手里...", "name": "猫薄荷垫子", "description": "一个被猫咪啃得破旧不堪的猫薄荷垫子，上面沾满了猫咪的口水。", "comment": "拿去闻闻。"},
    {"action": "年年拿起一把剪刀，剪下了一小截自己的毛...", "name": "猫毛面条", "description": "几根粗细不均的猫毛，漂浮在碗里。", "comment": "纯天然纤维。"},
]

# 绝望菜品 (好感度 <= -999)
despair_favor_recipes = [
    {"action": "年年眼神空洞地看着你，然后把她的猫屎盆子推了过来...", "name": "地狱料理·猫屎", "description": "一盆散发着浓烈恶臭的猫屎，上面还冒着热气。", "comment": "祝你用餐愉快。"},
    {"action": "年年把她的排泄物挖出来，放在你面前...", "name": "终极奉献·猫尿", "description": "一滩散发着刺鼻氨味的猫尿，颜色浑浊。", "comment": "我的精华。"},
    {"action": "年年拿起一个沾满灰尘的破旧鞋垫，用力拧了拧...", "name": "鞋垫拧出的汁", "description": "几滴浑浊的液体，颜色发黄，散发着难以名状的恶臭。", "comment": "尝尝我的心意。"},
    {"action": "年年把她的呕吐物吐到盘子里...", "name": "呕吐物大餐", "description": "一盘带着消化液和不明残渣的呕吐物，散发着酸腐味。", "comment": "都是为你准备的。"},
    {"action": "年年拿出了一根已经发霉的香蕉皮...", "name": "霉变香蕉皮", "description": "一根长满绿色霉斑的香蕉皮，边缘已经发黑。", "comment": "健康绿色食品。"},
    {"action": "年年拿起一个用过的创可贴...", "name": "创可贴沙拉", "description": "一个沾着血迹和不明液体的用过的创可贴。", "comment": "高蛋白。"},
    {"action": "年年从垃圾桶深处掏出一块已经腐烂的食物残渣...", "name": "腐烂的残羹", "description": "一块散发着腐臭味的黑色不明物体，上面爬着小虫。", "comment": "别客气。"},
    {"action": "年年把她的旧指甲刀拿出来，然后把指甲剪下来的碎屑丢进碗里...", "name": "指甲碎屑粥", "description": "一些细小的指甲碎屑，漂浮在浑浊的液体中。", "comment": "补充钙质。"},
    {"action": "年年把她的猫砂盆里的垫子撕下一块，丢给你...", "name": "猫砂垫子", "description": "一块被猫尿浸湿、沾满猫屎的猫砂垫子。", "comment": "你的专属。"},
    {"action": "年年把她的旧牙刷咬烂了，吐到你面前...", "name": "牙刷碎末", "description": "一些塑料和毛刷的混合物，上面还带着猫咪的口水。", "comment": "清洁你的嘴。"},
    {"action": "年年拿出一条已经干枯的死鱼，上面爬满了蛆虫...", "name": "蛆虫烤鱼", "description": "一条被蛆虫啃食得面目全非的死鱼，散发着令人作呕的臭味。", "comment": "新鲜的蛋白质来源。"},
    {"action": "年年把她玩过的老鼠玩具的内脏掏了出来...", "name": "老鼠内脏", "description": "一些棉花和塑料组成的“内脏”，上面沾满了猫咪的口水。", "comment": "美味。"},
    {"action": "年年把她呕吐出来的毛球丢到你面前...", "name": "呕吐毛球", "description": "一个湿漉漉的、散发着胃酸味道的毛球。", "comment": "我的礼物。"},
    {"action": "年年把她的猫粮碗摔到地上，然后把碎渣扫进你碗里...", "name": "猫粮碎渣", "description": "一些被踩碎的猫粮颗粒，混合着地上的灰尘。", "comment": "给你。"},
    {"action": "年年从她耳朵里抠出一些耳屎，丢给你...", "name": "耳屎馅饼", "description": "一些干燥的、散发着异味的耳屎。", "comment": "小零食。"},
    {"action": "年年把她的旧绷带撕下来，丢给你...", "name": "染血的绷带", "description": "一条沾着血迹和不明液体的旧绷带。", "comment": "止血。"},
    {"action": "年年从她屁股底下拽出一撮毛...", "name": "屁股毛", "description": "一撮短小的、带有特殊气味的毛发。", "comment": "我的杰作。"},
    {"action": "年年拿起一个已经腐烂的水果核，丢给你...", "name": "腐烂的水果核", "description": "一个发黑、散发着腐败气味的水果核。", "comment": "别浪费。"},
    {"action": "年年把她舔过的脏碗盆端过来...", "name": "脏碗特供水", "description": "一些浑浊的、带有猫咪口水和食物残渣的液体。", "comment": "解渴。"},
    {"action": "年年把她的胡须拔下来几根，丢到你碗里...", "name": "猫胡须面条", "description": "几根细长的、带有猫咪气息的胡须。", "comment": "长寿面。"},
    {"action": "年年把她的猫砂盆里的木屑扒拉了一点出来...", "name": "猫砂木屑沙拉", "description": "一些沾着猫尿和猫屎气味的木屑。", "comment": "天然纤维。"},
    {"action": "年年把她吃剩下的鱼骨头丢到你面前...", "name": "鱼骨头", "description": "一条光秃秃的鱼骨头，上面没有一丝肉。", "comment": "自己啃。"},
    {"action": "年年从水龙头接了一点点水，然后吐了一口痰进去...", "name": "痰水特饮", "description": "一小杯清澈的液体，上面漂浮着一团浑浊的痰。", "comment": "滋润。"},
    {"action": "年年把她掉落的牙齿递给你...", "name": "猫牙项链", "description": "一颗小小的、尖锐的猫牙。", "comment": "纪念品。"},
]


# 单独定义主人特供菜
master_recipe = {"action": "年年小心翼翼地打开了一罐贴着“主人专用”的罐头...", "name": "主人特供·顶级猫粮盖饭", "description": "精选上等金枪鱼和鸡肉制成的顶级猫湿粮，浇在热气腾腾的米饭上，营养又美味。", "comment": "这可是我最宝贵的口粮了...只有主人才可以吃！...好吃吗？好吃的话，我的那份也可以给你...喵..."}

cook_matcher = on_command("炒菜", aliases={"年年炒菜"}, priority=5, block=True)

# 检查好感度是否满足烹饪条件。
@cook_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    # 记录指令使用
    record_command_usage(user_id, '炒菜')

    # 更新最近互动时间。
    user_name = event.sender.card or event.sender.nickname # 获取用户名
    update_last_interaction(user_id, user_name, 'cooking', str(event.group_id)) # 调用更新函数
    
    # 获取用户数据和好感度
    user_data = get_or_create_user(user_id)
    favorability = user_data.get('favorability', 0)
    
    # 从共享状态读取当前心情
    current_mood = bot_state["current_mood"]

    # 根据心情给出不同反应 (这部分保留)
    if current_mood == "开心":
        await matcher.send("好耶！要做饭了吗？年年今天心情超棒，感觉能做出发光的料理！✨")
    elif current_mood == "平静":
        await matcher.send("嗯，收到烹饪请求。年年现在就去准备。")
    elif current_mood == "困倦":
        await matcher.send("哈啊...要炒菜吗...好吧，年年努力睁开眼睛，可别把盐当成糖了...")
    elif current_mood == "烦躁":
        await matcher.send("知道了知道了，别催啦！烦死了！这就去！做糊了可别怪我！")
    elif current_mood == "好奇":
        await matcher.send("哦？炒菜吗？不知道把这个亮晶晶的石头放进去会怎么样呢？（被你及时制止）好吧好吧，我这就去~")
    elif current_mood == "伤感":
        await matcher.send("（叹气）...要做饭了吗...好吧，也许食物的香气能让心情好一点点...")
    elif current_mood == "得意":
        await matcher.send("哼哼，就让你见识一下本天才猫娘的厨艺吧！准备好被惊艳了吗？")
    elif current_mood == "慵懒":
        await matcher.send("欸~要做饭啊...好麻烦...可以点外卖吗？不行？...好吧，我慢~慢~地过去...")
    elif current_mood == "不安":
        await matcher.send("要、要我做饭吗？万一...万一着火了怎么办？或者味道很奇怪？我、我有点害怕...")
    elif current_mood == "嫉妒":
        await matcher.send("哼，做饭？这顿饭是给谁吃的？说清楚！不说清楚我就随便乱做了！")
    elif current_mood == "愤怒":
        await matcher.send("（年年恶狠狠地瞪了你一眼）“没空！我现在只想把厨房里的盘子都摔了！”")
        await asyncio.sleep(2)
        # 愤怒时，直接制作一道专属的黑暗料理
        recipe = random.choice(low_favor_recipes) # 从低好感度池里选一个作为愤怒的产物
        result_message = (
            f"厨房里传来一阵锅碗瓢盆的撞击声！\n\n"
            f"锵锵！「复仇之作·{recipe['name']}」完成！\n"
            f"「菜品描述」：{recipe['description']}\n\n"
            f"「年年点评」：{recipe['comment']}"
        )
        await matcher.finish(MessageSegment.at(event.user_id) + result_message)
        return 
    elif current_mood == "撒娇":
        await matcher.send("要我做饭饭吗~？可以呀~不过做好了指挥官要第一个品尝，还要夸我哦~💕")
    elif current_mood == "满足":
        await matcher.send("（满足地打了个嗝）嗝~ 现在做饭吗？好吧，正好活动一下，不然要胖成球了。")
    elif current_mood == "期待":
        await matcher.send("要做一顿大餐吗？好期待成品的样子！我们快开始吧！说不定能发明出新的菜式呢！")
    else:
        await matcher.send("收到啦！年年现在就去厨房...哼，可别太期待了哦！")
    
    await asyncio.sleep(3)
    
    recipe = {} # 先创建一个空的菜谱字典
    
# 根据好感度，决定从哪个菜谱池里抽取菜品
    # 从最低的好感度开始判断
    if favorability <= -999: 
        # 1. 好感度极度绝望，触发绝望菜品
        recipe = random.choice(despair_favor_recipes) 
        # 成就触发
        try: await grant_achievement(bot, event, user_id, "绝望的味蕾")
        except: pass
    elif favorability <= -500: 
        # 2. 好感度极度厌恶，触发厌恶菜品
        recipe = random.choice(extremely_low_favor_recipes) 
        # 成就触发
        try: await grant_achievement(bot, event, user_id, "黑暗料理界新星")
        except: pass
    elif favorability <= -200: 
        # 3. 好感度极低，触发专属极低好感度菜品
        recipe = random.choice(very_low_favor_recipes) 
        try: await grant_achievement(bot, event, user_id, "黑暗料理界新星")
        except: pass
    elif favorability <= -20: 
        # 4. 好感度很低，触发专属嫌弃菜品
        recipe = random.choice(low_favor_recipes) 
        try: await grant_achievement(bot, event, user_id, "黑暗料理界新星")
        except: pass
    elif favorability >= 50: 
        # 5. 好感度很高，触发专属甜蜜菜品
        recipe = random.choice(high_favor_recipes) 
        # 成就触发
        try: await grant_achievement(bot, event, user_id, "爱心满满的投喂")
        except: pass
        
    else:
        # 6. 好感度处于普通范围，使用你原来的逻辑
        # 检查是否是主人，并有三分之一的概率触发特殊菜品
        if str(event.user_id) == MASTER_ID and random.randint(1, 3) == 1:
            recipe = master_recipe
            # 成就触发
            try: await grant_achievement(bot, event, user_id, "主人的特权")
            except: pass
        else:
            # 从原来的菜品池里随机选择
            recipe = random.choice(cooking_recipes)
    
    # 按心情补充回复。
    mood_effect = ""
    # 只有在非低好感度的情况下，心情才会有正面或负面影响
    if favorability > -20:
        if current_mood == "开心":
            mood_effect = "\n因为心情很好，年年哼着歌，不小心多放了一条小鱼干进去！"
        elif current_mood == "困倦" and random.random() < 0.4:
            # cooking_recipes[6] 是 “炭烧风味爱心煎蛋”
            recipe = cooking_recipes[6] 
            mood_effect = "\n结果年年因为太困，差点睡着，一份完美的【炭烧风味爱心煎蛋】诞生了..."

    # 统一发送最终结果 (这部分保留)
    result_message = (
        f"{recipe['action']}{mood_effect}\n\n"
        f"锵锵！「{recipe['name']}」完成！\n"
        f"「菜品描述」：{recipe['description']}\n\n"
        f"「年年点评」：{recipe['comment']}"
    )
    await matcher.finish(MessageSegment.at(event.user_id) + result_message)
