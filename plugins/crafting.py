import random
import time
import asyncio
from collections import Counter
from typing import List 
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Message
from .gardening import MUT_GLOWING_MUSHROOM
from nonebot.adapters.onebot.v11 import ( 
    Bot,
    GroupMessageEvent,
    MessageSegment,
)

from common.data_manager import (
    consume_item,
    db,
    get_group_blessing_effect,
    get_or_create_user,
    log_item_stats,
    produce_item,
    update_user_assets_hybrid,
    User,
)
from plugins.achievements import grant_achievement
# ---
# 合成配方定义
# ---
# "产物名称": {
# "materials": {"材料1": 数量, "材料2": 数量},
# "description": "配方描述，会显示在列表里",
# "success_rate": 成功率 (0.0 到 1.0),
# "type": "item" 或 "currency" (产物类型),
# "value": "产物名称" 或 货币数量,
# "success_text": "成功时的提示语",
# "failure_text": "失败时的提示语"
# }
RECIPES = {
    "普通鱼饵": {
        "materials": {"破靴子": 1, "水草": 2}, # 提高了材料需求
        "description": "将无用的垃圾变成有用的鱼饵。基础中的基础。",
        "cost": 5, # 需要额外花费5个小鱼干作为加工费
        "success_rate": 1.0, # 100% 成功
        "type": "item",
        "value": "普通鱼饵", # 这是一个不存在于商店的新物品，可以用于后续合成
        "success_text": "你支付了5条小鱼干手续费，将水草缠绕在破靴子上，巧妙地伪装成了一条看起来很蠢的鱼，一份【普通鱼饵】做好了！",
        "failure_text": "",
        "category": "基础材料"
    },
    "一小袋鱼干": {
        "materials": {"小杂鱼": 3, "破渔网": 1}, # 提高了需求，并加入了新材料
        "description": "将15条不起眼的小杂鱼晒干，打包成一袋鱼干。",
        "success_rate": 1.0,
        "type": "currency",
        "value": 35, 
        "success_text": "经过一夜的风干，15条小杂鱼变成了一小袋香喷喷的鱼干！你获得了 35 条小鱼干！",
        "failure_text": "",
        "category": "基础材料"
    },
    "生长化肥": {
        "materials": {"小杂鱼": 5, "水草": 5},
        "description": "将富含养分的鱼和水草进行发酵，制成高效的植物化肥。",
        "cost": 15, # 需要少量手续费
        "success_rate": 0.95, # 95% 成功
        "type": "item",
        "value": "生长化肥",
        "success_text": "你支付了15条小鱼干，将小杂鱼和水草混合在一个密封罐里，经过一段时间的发酵，成功制作出了【生长化肥】！这下花盆里的作物要疯长啦！",
        "failure_text": "发酵过程中似乎产生了奇怪的气体，所有材料都变成了一滩毫无用处的烂泥...失败是成功之母！",
        "category": "功能消耗品"
    },
    "附魔的毛线球": {
        "materials": {"年年的“杰作”": 1, "年年的“安慰奖”": 1},
        "description": "将年年的祝福注入毛线球，使其成为一个充满魔力的玩具。",
        "success_rate": 0.8, # 80% 成功率
        "type": "item",
        "value": "附魔的毛线球", # 一个新的、无法购买的礼物
        "success_text": "你将那张写着祝福的纸条小心翼翼地塞进毛线球的核心，它发出了微弱的光芒！你制作了独一无二的【附魔的毛线球】！",
        "failure_text": "在你试图塞入纸条时，毛线球彻底散架了，纸条也飘走了...真是可惜。",
        "category": "赠礼与羁绊"
    },
    "幸运鱼饵": {
        "materials": {"普通鱼饵": 3, "决斗幸运符": 1},
        "description": "用决斗的祝福加持鱼饵，也许能钓上意想不到的东西。",
        "success_rate": 0.9, # 90% 成功率
        "type": "item",
        "value": "幸运鱼饵",
        "success_text": "你将幸运符的能量注入了三份鱼饵中，它们现在看起来闪闪发光！【幸运鱼饵】制作完成！",
        "failure_text": "幸运符的能量似乎和鱼饵产生了排异反应，在一阵微光后，所有材料都化为了粉末。",
        "category": "钓鱼道具"
    },
    "藏宝图碎片": {
        "materials": {"褪色的藏宝图": 5, "一小撮奇怪的沙子": 2},
        "description": "将多张褪色的地图和有特殊触感的沙子结合，似乎能拼凑出指向宝藏的一角。",
        "cost": 20,
        "success_rate": 0.85, 
        "type": "item",
        "value": "藏宝图碎片",
        "success_text": "你用沙子作为粘合剂，成功将几张破损的地图拼在了一起，制作出一张【藏宝图碎片】！现在可以在「/探险」时使用了！",
        "failure_text": "在你试图拼接时，一阵风吹来，地图碎片飞得到处都是，再也找不回来了。",
        "category": "功能消耗品"
    },
    "闪耀的宝石": {
        "materials": {"未加工的宝石": 1, "一小撮奇怪的沙子": 3},
        "description": "用带有特殊磨料的沙子，小心翼翼地打磨原石，使其绽放光芒。",
        "cost": 200, # 打磨需要昂贵的工具，手续费较高
        "success_rate": 0.8, # 80% 成功率，有风险
        "type": "item",
        "value": "闪耀的宝石",
        "success_text": "经过你细致的打磨，原石表面的杂质被去除，露出了里面璀璨夺目的【闪耀的宝石】！这下能卖个好价钱了！",
        "failure_text": "糟糕！打磨时手滑了一下，宝石内部出现了裂痕，变成了一文不值的碎块...你的心也跟着碎了。",
        "category": "高价值物品"
    },
    "启迪香薰": {
        "materials": {MUT_GLOWING_MUSHROOM: 1, "一小撮奇怪的沙子": 3},
        "description": "将蘑菇的微光与沙子的回忆融合，制成能激发潜能的香薰。",
        "cost": 100,
        "success_rate": 0.85,
        "type": "item",
        "value": "启迪香薰", # 这是一个新的、需要实现其效果的道具
        "success_text": "你成功将两种神奇物品融合，获得了一份【启迪香薰】！在打工前使用，或许会有意想不到的效果！",
        "failure_text": "融合失败，蘑菇的光熄灭了，沙子也变回了普通的样子...材料消失了。",
        "category": "功能消耗品"
    },
    "安抚的熏香": {
        "materials": {"一滴凝固的眼泪": 1, "水草": 3},
        "description": "将凝固的悲伤与水草的宁静融合，制成能平复烦躁心绪的熏香。",
        "cost": 25,
        "success_rate": 0.9,
        "type": "item",
        "value": "安抚的熏香",
        "success_text": "你将水草烘干，与那滴眼泪一同研磨成粉，制成了【安抚的熏香】。点燃它，似乎能让烦躁的猫娘平静下来。",
        "failure_text": "研磨时用力过猛，眼泪碎了，蕴含其中的情感也消散了...",
        "category": "功能消耗品"
    },
    "宠物草药包": {
        "materials": {"水草": 3, "普通的野果": 2, "新鲜的蘑菇": 1},
        "description": "把水边草叶与林间果香包进软布里，给生病的小家伙敷在额头上。",
        "cost": 20,
        "success_rate": 1.0,
        "type": "item",
        "value": "宠物草药包",
        "success_text": "年年守着小锅搅了好一会儿，终于把温热的草叶装进软布袋：“好啦。希望它只需要用一次就能重新精神起来喵。”你获得了【宠物草药包】！",
        "failure_text": "",
        "category": "宠物照护"
    },
    "生命药水": {
        "materials": {"神秘的种子": 1, "小杂鱼": 25},
        "description": "用神秘的种子作为核心，辅以大量小鱼的“生命力”，炼制出的神奇药水。",
        "cost": 50,
        "success_rate": 0.8, # 60% 成功
        "type": "item",
        "value": "生命药水", # 礼物
        "success_text": "在大量小鱼干（手续费）和无数小杂鱼的生命能量灌注下，种子发芽又枯萎，最终留下了一滴翠绿色的液体！你获得了【生命药水】！这或许是年年会非常喜欢的礼物。",
        "failure_text": "能量发生了冲突，种子直接枯萎了，小杂鱼也化为了飞灰。看来炼金术不是那么简单。",
        "category": "功能消耗品"
    },
    "转运符": {
        "materials": {"年年的“杰作”": 2, "破损的零件": 3,  "年年的“安慰奖”": 3},
        "description": "将无用的杂物与对出货的执念结合，炼成能逆转运气的符咒。",
        "cost": 50,
        "success_rate": 0.75, # 75% 成功率
        "type": "item",
        "value": "转运符",
        "success_text": "你将对出货的怨念…不对，是信念全部注入了材料中，一道光芒闪过，【转运符】制作成功！下次扭蛋时它会自动生效，祝你好运！",
        "failure_text": "材料中的怨念过重，导致能量失控，所有东西都变成了一缕黑烟消失了...看来心不够诚。",
        "category": "扭蛋与运势"
    },
    "年年的恶作剧彩票": {
        "materials": {"一张画着小鱼干的废纸": 1, "一张写着“笨蛋”的便利贴": 2},
        "description": "将年年的“画作”和“嘲讽”结合，制作出一张看起来毫无价值但又充满槽点的刮刮乐。",
        "cost": 5, # 成本极低，符合其定位
        "success_rate": 1.0,
        "type": "item",
        "value": "年年的恶作剧彩票",
        "success_text": "你把便利贴贴在废纸背面，一张充满年年风格的【年年的恶作剧彩票】诞生了！刮开它需要勇气……",
        "failure_text": "",
        "category": "扭蛋与运势"
    },
    "怀旧的渔网": {
        "materials": {"破渔网": 10, "一缕普通的红色毛线": 5, "一张模糊的照片": 1},
        "description": "将承载着过往回忆的照片织入渔网，再用象征命运的红线缝补，或许能从时光的长河中，打捞起被遗忘的宝藏。",
        "cost": 200,
        "success_rate": 0.95, # 成功率略微下调，增加一丝不确定性
        "type": "item",
        "value": "怀旧的渔网",
        "success_text": "你将那张承载着温暖回忆的旧照片小心地织入渔网的中心，再用那据说象征着‘命运’的红线将每一个破洞细细缝补。在投入了一些小鱼干作为给河神的‘祭品’后，一张充满怀旧气息的【怀旧的渔网】诞生了！\n年年看着它，歪着头说：“用这个的话，说不定能把过去弄丢的宝物都捞回来呢！”",
        "failure_text": "在你缝补时，照片不小心滑落水中，瞬间消失不见，红线也失去了光泽...看来，想要触碰过去的回忆，还需要更多的运气和诚意才行。",
        "category": "钓鱼道具"
    },
    "幸运四叶草饼干": {
        "materials": {"金丝草": 1, "一小撮奇怪的沙子": 5, "新鲜的鱼肉": 10},
        "description": "将传说中能带来好运的金丝草磨成粉，混入用新鲜鱼肉制成的饼干，据说能在扭蛋时带来奇迹。",
        "cost": 100,
        "success_rate": 0.8, # 成功率可以适当提高，因为材料更稀有
        "type": "item",
        "value": "幸运四叶草饼干",
        "success_text": "你将金丝草的粉末、鱼肉的精华与沙子以神秘比例混合，经过烘烤，一块散发着微光的【幸运四叶草饼干】出炉了！使用后，下一次「/十连扭蛋」必定会产出惊喜！",
        "failure_text": "烘烤时温度没控制好，饼干变成了一块焦炭，金丝草的灵气也消散了...",
        "category": "扭蛋与运势"
    },
    "鱼王面包": {
        "materials": {"水晶花": 1, "小杂鱼": 10, "精选鲈鱼肉": 1},
        "description": "用水晶花的能量激发鱼肉的精华，制成的面包对深水的大鱼有致命的吸引力。",
        "cost": 50,
        "success_rate": 0.8,
        "type": "item",
        "value": "鱼王面包", # 道具
        "success_text": "你将水晶花瓣和鱼肉揉进面团，烤制成一个硬邦邦但散发着奇香的【鱼王面包】！它蕴含的丰富鱼味，对大鱼来说简直是无法抗拒的诱惑！",
        "failure_text": "面包在发酵时产生了奇怪的化学反应，变成了一滩无法描述的糊状物，只能丢掉了。",
        "category": "钓鱼道具"
    },
    "完整的星象图": {
        "materials": {
            "星象图碎片壹": 1, "星象图碎片贰": 1, "星象图碎片叁": 1, "星象图碎片肆": 1,
            "星象图碎片伍": 1, "星象图碎片陆": 1, "星象图碎片柒": 1, "星象图碎片捌": 1
        },
        "description": "将八张承载着星辰秘密的碎片拼合在一起。",
        "cost": 100, # 成本也相应提高，图个吉利
        "success_rate": 1.0,
        "type": "item",
        "value": "完整的星象图",
        "success_text": "你将八张碎片小心翼翼地对齐，它们瞬间发出一道璀璨的光芒，自动合为一体！一张【完整的星象图】出现在你手中，宇宙的奥秘仿佛就在其中流转...",
        "failure_text": "",
        "category": "传说级合成"
    },
    "珊瑚梦的约定": {
        "materials": {
            "珊瑚梦境碎片·壹": 1,
            "珊瑚梦境碎片·贰": 1,
            "珊瑚梦境碎片·叁": 1,
            "珊瑚梦境碎片·肆": 1
        },
        "description": "将四块承载着年年失落记忆的碎片拼合在一起，唤醒那个被遗忘的约定。",
        "cost": 0,
        "success_rate": 1.0,
        "type": "item",
        "value": "珊瑚梦的约定",
        "success_text": "你将四块珊瑚梦境碎片轻轻地拼在一起，它们瞬间散发出温暖的光芒，融合成了一枚完整的、心形的珊瑚——【珊瑚梦的约定】。\n“这是……”年年看到它，眼神有些迷茫，但又感到一种莫名的熟悉与温暖。\n（你获得了【珊瑚梦的约定】！使用它，或许能唤醒那段被遗忘的记忆。）",
        "failure_text": "",
        "category": "传说级合成"
    },
    "年年的祝福玩偶": {
        "materials": {"金年年玩偶": 1, "银年年玩偶": 1},
        "description": "将代表着年年不同面相的玩偶合二为一，似乎能唤醒其中沉睡的祝福之力。",
        "cost": 0,
        "success_rate": 1.0,
        "type": "item",
        "value": "年年的祝福玩偶",
        "success_text": "当你将金、银两只年年玩偶放到一起时，它们突然散发出温暖的光芒，融合成了一只更加精致、可爱的【年年的祝福玩偶】！它看起来在对你微笑，仿佛有了自己的生命。",
        "failure_text": "",
        "category": "赠礼与羁绊"
    },
    "一枚勿忘我": {
        "materials": {
            # 探险获得的“现实遗物”
            "损坏的研究员ID卡": 1,
            "一盒没送出去的猫咪饼干": 1,
            "残缺的研究日志": 1,
            # 扭蛋机凝结的“情感回响”
            "摇篮曲的残缺乐谱": 1,
            "破碎的蝴蝶结": 1,
            "冰冷的牛奶碟": 1,
            "一张空白的贺卡": 1,
            "一个褪色的发条玩具": 1
        },
        "description": "将现实的遗物与情感的回响拼合，唤醒那个被遗忘的、关于爱与别离的约定。",
        "cost": 0, 
        "success_rate": 1.0, # 只要集齐，就必定成功
        "type": "item",
        "value": "一枚勿忘我",
        "success_text": "当你将八件承载着记忆的物品放到一起时，它们爆发出前所未有的光芒！现实的遗物与情感的碎片相互交织、融合，最终在你手中凝聚成一朵散发着微光的、永不凋谢的花朵——【一枚勿忘我】。\n年年看着这朵由你们共同的记忆凝聚而成的花，眼神无比温柔，她小声地说：“这朵花...好温暖。它就像一个约定...一个无论我迷失在多深的梦里，你都会找到我、记得我的约定。”\n（你获得了传说级道具【一枚勿忘我】！它的描述似乎暗示着，它能在某个特殊时刻，发挥出唤醒奇迹的力量...）",
        "failure_text": "",
        "category": "传说级合成"
    },
    "命运探测针": {
        "materials": {"一根被辣哭的猫须": 1, "破损的零件": 1, "一缕普通的红色毛线": 1},
        "description": "用承载着猫娘强烈情感的猫须作为核心，辅以象征命运的红线，制成能窥探运气的神奇道具。",
        "cost": 88,
        "success_rate": 0.9,
        "type": "item",
        "value": "命运探测针",
        "success_text": "你将猫须绑在零件上，用红线缠绕，它竟然真的开始微微颤动，指向了未知的命运！这东西...也许能预知下一次扭蛋的结果？",
        "failure_text": "在你制作时，猫须突然断掉了，里面的‘辣味’也消失了...看来承载着猫娘眼泪的道具，是非常脆弱的。",
        "category": "扭蛋与运势"
    },
    "简易猫抓板": {
        "materials": {"破渔网": 3, "水草": 5},
        "description": "用钓鱼时捡来的材料，为年年制作一个充满爱意的猫抓板。",
        "cost": 10,
        "success_rate": 0.9, # 90% 成功率
        "type": "item",
        "value": "简易猫抓板",
        "success_text": "你将渔网和水草紧紧缠绕在一起，做成了一个看起来还不错的【简易猫抓板】！年年看到后，立刻跑过来试了试爪感，满意地对你“喵”了一声！",
        "failure_text": "在你试图把它们绑在一起的时候，水草全碎了，渔网也散架了...看来成为手工大师还有很长的路要走。",
        "category": "基础材料"
    },
    "鱼骨风铃": {
        "materials": {"小杂鱼": 10, "破渔网": 1},
        "description": "将小鱼的骨头风干后串起来，挂在窗边，风吹过时会发出“咔啦咔啦”的清脆响声。",
        "cost": 25,
        "success_rate": 0.85, # 85% 成功率
        "type": "item",
        "value": "鱼骨风铃",
        "success_text": "你支付了25条小鱼干作为加工费，小心地将鱼骨串联起来，制作了一串别致的【鱼骨风铃】。年年似乎很喜欢这个新玩具，不停地用爪子去拨弄它。",
        "failure_text": "一阵风吹过，你还没串好的鱼骨头掉在地上，被路过的野猫叼走了...呜，我们的晚饭（的骨头）！",
        "category": "基础材料"
    },
    "宠物药草暖炉": {
        "materials": {"宠物草药包": 4, "安抚的熏香": 5, "机械齿轮": 2},
        "description": "把照顾病宠时记下的火候，留进一只会自己守夜的小暖炉。",
        "cost": 300,
        "success_rate": 0.95,
        "type": "item",
        "value": "宠物药草暖炉",
        "success_text": "炉芯亮起暖橙色的小火苗，年年立刻把药包整整齐齐排在旁边：“以后谁不舒服，本小姐就守到它重新肯吃饭。你也不许偷偷生病！”",
        "failure_text": "药香刚钻进炉芯，火苗就打了个喷嚏缩了回去。年年抱住空炉壳，认真记下火候：“这次是本小姐少看了一眼……下次一定把它哄亮。”",
        "category": "家园手作"
    },
    "云朵吊篮": {
        "materials": {"生长化肥": 3, "一缕普通的红色毛线": 20, "星尘瓶": 1},
        "description": "把云上温室垂下来的软藤编成吊篮，再用星尘固定住不会散开的云絮。",
        "cost": 320,
        "success_rate": 0.95,
        "type": "item",
        "value": "云朵吊篮",
        "success_text": "吊篮刚离地半寸，年年就“嗖”地钻了进去，只露出一截得意乱晃的尾巴：“本小姐是在替你试承重！才不是想赖在里面睡午觉。”",
        "failure_text": "云絮被红线挠得发痒，噗地散成满屋小雨。年年顶着湿漉漉的猫耳瞪了吊篮半天：“它、它下次最好识相一点！”",
        "category": "家园手作"
    },
    "归航星灯": {
        "materials": {"以太碎片": 4, "一张空白的税单": 1, "星尘瓶": 1},
        "description": "让归航站记住的方向落进灯芯，替每一段远路留一盏回家的光。",
        "cost": 400,
        "success_rate": 0.95,
        "type": "item",
        "value": "归航星灯",
        "success_text": "星灯亮起时，窗外所有岔路都安静了一瞬。年年抱住灯柱，小声命令它：“记好哦，不管这个笨蛋跑多远，都要送回本小姐身边。”",
        "failure_text": "以太在灯罩里绕错了方向，星光又悄悄溜回裂隙。年年牵住你的袖口，嘴硬地哼了一声：“灯可以迷路，我们不可以。下次再把它抓回来。”",
        "category": "家园手作"
    },
    "以太观景窗": {
        "materials": {"以太碎片": 6, "机械齿轮": 2, "闪耀的宝石": 1},
        "description": "把裂隙里游离的以太固定成一扇能看见远方微光的小窗。",
        "cost": 280,
        "success_rate": 0.9,
        "type": "item",
        "value": "以太观景窗",
        "success_text": "以太碎片在窗框间安静下来，映出一条回家的星路。年年立刻霸占窗台：“这边的位置归本小姐，旁边那一点点可以分给你喵。”",
        "failure_text": "以太还没来得及固定便散回空气里。年年捂住被风吹乱的耳朵：“下次把齿轮拧紧一点啦！”",
        "category": "家园手作"
    },
    "织梦留声瓶": {
        "materials": {"织梦者之露": 2, "星尘瓶": 1, "一缕普通的红色毛线": 20},
        "description": "让梦露沿红线流进瓶中，留下睡前没说出口的那句晚安。",
        "cost": 240,
        "success_rate": 0.9,
        "type": "item",
        "value": "织梦留声瓶",
        "success_text": "瓶中响起一声很轻的晚安。年年假装没听见，耳尖却红了：“只准放在床头，不许拿出去给别人听喵。”",
        "failure_text": "梦露化成一阵困倦的雾，留声瓶只打了一个长长的哈欠。",
        "category": "家园手作"
    },
    "审计纸鹤屏风": {
        "materials": {"一张空白的税单": 4, "一缕普通的红色毛线": 12},
        "description": "把虚空审计官留下的空白税单折成纸鹤，让冰冷账目也学会替家挡风。",
        "cost": 120,
        "success_rate": 1.0,
        "type": "item",
        "value": "审计纸鹤屏风",
        "success_text": "四只纸鹤沿红线停在屏风上。年年叉着腰宣布：“从今天起，吹进来的冷风都得先交小鱼干税喵！”",
        "failure_text": "",
        "category": "家园手作"
    },
    "漂流贝壳灯": {
        "materials": {"月光贝": 3, "破损的零件": 4, "普通鱼饵": 2},
        "description": "把钓起的月光贝嵌进旧灯架，留住海面最柔软的一小片月色。",
        "cost": 180,
        "success_rate": 0.95,
        "type": "item",
        "value": "漂流贝壳灯",
        "success_text": "贝壳灯亮起时，屋里像落进了一小片海。年年凑得太近，鼻尖都被照亮了：“是、是它自己这么好看，不关本小姐的事喵。”",
        "failure_text": "潮气钻进灯芯，光只亮了一瞬便熄灭了。材料散落一地，只能下次再试。",
        "category": "家园手作"
    },
    "真·猫神的祝福": {
        "materials": {"幸运鱼饵": 1, "附魔的毛线球": 1, "一卷胶卷": 1},
        "description": "集齐幸运、魔力和回忆，尝试复刻出神明的祝福。有较高的失败风险。",
        "success_rate": 0.35, # 35% 成功率
        "type": "item",
        "value": "真·猫神的祝福",
        "success_text": "奇迹发生了！三种本不相干的物品在你手中产生了共鸣，一道神圣的光芒闪过，一枚【真·猫神的祝福】静静地躺在你手心！",
        "failure_text": "材料在融合的瞬间发生了剧烈的爆炸，你被熏得满脸漆黑，所有材料都消失了。看来神明的力量不是那么好模仿的。",
        "category": "功能消耗品"
    },
    "神恩契约": {
        "materials": {"星光凝露": 10, "空白的创世页码": 1, "闪耀的宝石": 5},
        "description": "将魔法、现实与价值的精华融合，尝试书写一份与神明订立的全新契约，以突破祈愿的极限。",
        "cost": 5000,
        "success_rate": 0.5, # 50% 成功率，高风险高回报
        "type": "item",
        "value": "神恩契约",
        "success_text": "你将宝石的璀璨、星光的魔力汇聚于那张空白的纸页之上，文字如同有了生命般自行浮现，最终形成了一份【神恩契约】！你感觉自己与世界的法则产生了新的链接！",
        "failure_text": "三种强大的能量在你手中发生了剧烈的冲突，所有珍贵的材料都在一阵强光中化为了虚无...看来，与神明对话，还需要更多的诚意和运气。",
        "category": "传说级合成"
    },
    "混沌催化剂": {
        "materials": {"混沌之核": 1, "虚空残渣": 10, "克苏鲁的触须": 1},
        "description": "融合了来自深渊的力量、虚空的本质与不可名状之物的疯狂，这瓶药剂能扭曲现实，诱发万物最原始的变异。‘我、我感觉只是看着它，我的SAN值就在狂掉了...’年年躲得远远的。",
        "cost": 1000,
        "success_rate": 0.9, # 成功率很高，因为材料本身就代表了成功
        "type": "item",
        "value": "混沌催化剂",
        "success_text": "在付出了巨大的代价和SAN值后，你成功将三种恐怖的物质融合在了一起！一瓶装在特殊容器里、不断翻腾着混乱能量的【混沌催化剂】诞生了！现在，去见证奇迹...或者疯狂吧！",
        "failure_text": "融合失败...等等，这种等级的材料怎么可能失败？在你分神的瞬间，成品...长腿跑了？！",
        "category": "功能消耗品"
    },
    "守护之心围巾": {
        "materials": {"虚空残渣": 5, "水草": 10},
        "description": "将从净化中回收的‘残渣’用注入生命力的水草包裹，似乎能抵御那种不详的气息。",
        "cost": 50,
        "success_rate": 0.85,
        "type": "item",
        "value": "守护之心围巾",
        "success_text": "你成功将混乱的虚空物质束缚在了水草纤维中，一份【守护之心围巾】制作完成！它看起来能为年年提供小小的庇护。",
        "failure_text": "在融合时，虚空残渣的能量太过狂暴，烧毁了所有的水草...失败了。",
        "category": "信物与装备"
    },
    "破邪猫铃": {
        "materials": {"暗影晶体": 1, "破损的零件": 5, "闪耀的宝石": 1},
        "description": "用纯净的宝石之力，去中和暗影晶体中狂躁的能量，再将其封存在这个机械造物中...",
        "cost": 150,
        "success_rate": 0.8,
        "type": "item",
        "value": "破邪猫铃",
        "success_text": "你成功地将狂暴的能量封印，制作出了【破邪猫铃】！它发出的清脆铃声，似乎能让‘它们’感到畏惧。",
        "failure_text": "宝石的能量不足以完全压制暗影晶体，三者发生了剧烈冲突，所有材料都化为了粉末。",
        "category": "信物与装备"
    },
    "净化的猫爪刃": {
        "materials": {"混沌之核": 1, "闪耀的宝石": 2, "遗落的星辉": 1},
        "description": "将纯粹的混乱之力、宝石之心与星辰的残光融合，锻造出能斩断虚空的传说级信物。",
        "cost": 500,
        "success_rate": 0.75,
        "type": "item",
        "value": "净化的猫爪刃",
        "success_text": "你将三种蕴含着极致力量的材料小心翼翼地融合，它们在你手中化作一道璀璨的光芒！光芒散去，一把造型优美的【净化的猫爪刃】静静地躺在你手中。现在，年年有自己的专属武器了！",
        "failure_text": "三种力量发生了剧烈的冲突，引发了一场小小的能量爆炸！所有珍贵的材料都化为了乌有...看来锻造武器并不是那么简单的事。",
        "category": "信物与装备"
    },
    "梦境棱镜": {
        "materials": {"破碎的梦境碎片": 1, "闪耀的宝石": 1, "混沌之核": 1},
        "description": "将从梦魇中获得的记忆碎片，用纯净的宝石之力固定形态，再用混沌核心为其注入能量。",
        "cost": 300,
        "success_rate": 0.8,
        "type": "item",
        "value": "梦境棱镜",
        "success_text": "在宝石与核心的作用下，不稳定的梦境碎片凝固成了一枚美丽的【梦境棱镜】。年年好奇地看着它：“哇，这里面好像有星星在闪！戴上它，感觉就不会做噩梦了！”",
        "failure_text": "梦境碎片的力量过于混乱，直接震碎了作为容器的宝石，所有材料都湮灭了。",
        "category": "信物与装备"
    },
    "星辰守护之围巾": {
        "materials": {"守护之心围巾·改": 1, "星尘": 3, "遗落的星辉": 1},
        "description": "【终极配方】将纯粹的星辰之力注入强化的围巾中，使其进化为最终形态。",
        "cost": 5000,
        "success_rate": 0.8, # 80%成功率，高风险高回报
        "type": "item",
        "value": "星辰守护之围巾",
        "success_text": "你将三份【星尘】与【遗落的星辉】一同引导进围巾中，它瞬间爆发出宇宙般璀璨的光芒！光芒散去，一条仿佛由星河织成的【星辰守护之围巾】静静地漂浮在你面前！这正是你们羁绊的最终形态！",
        "failure_text": "星辰的力量过于庞大，与围巾产生了排斥反应！【星尘】与【遗落的星辉】化为了宇宙的尘埃...但幸运的是，强大的【守护之心围巾·改】并未被摧毁，只是回到了你的背包中。",
        "category": "信物与装备"
    },
}

JOURNEY_FURNITURE_RECIPES = frozenset({
    "宠物药草暖炉",
    "云朵吊篮",
    "归航星灯",
    "以太观景窗",
    "织梦留声瓶",
    "审计纸鹤屏风",
    "漂流贝壳灯",
})


def _known_journey_furniture_recipes(user_data: dict) -> set[str]:
    known = {
        str(name)
        for name in user_data.get("home_furniture_recipes", [])
        if str(name) in JOURNEY_FURNITURE_RECIPES
    }
    owned = set(user_data.get("inventory", []))
    owned.update(dict(user_data.get("housing") or {}).get("furniture", []))
    known.update(owned & JOURNEY_FURNITURE_RECIPES)
    return known



craft_list_matcher = on_command("合成列表", aliases={"配方", "查看配方"}, priority=5, block=True)
@craft_list_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    if not RECIPES:
        await matcher.finish("年年还没有记录任何合成配方哦。")
        return

    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    has_insight = "工匠之识" in user_data.get('inventory', [])
    known_journey_recipes = _known_journey_furniture_recipes(user_data)

    await matcher.send("收到！年年正在翻找配方手册，请稍等...", at_sender=True)
    await asyncio.sleep(random.uniform(0.5, 1.2))

    # 1. 按分类组织所有配方
    categorized_recipes = {}
    for name, details in RECIPES.items():
        if (
            name in JOURNEY_FURNITURE_RECIPES
            and name not in known_journey_recipes
        ):
            continue
        category = details.get("category", "未分类") # 如果某个配方忘了加，就给个默认分类
        if category not in categorized_recipes:
            categorized_recipes[category] = []
        categorized_recipes[category].append((name, details))

    # 2. 定义分类的显示顺序和图标
    category_order = ["基础材料", "钓鱼道具", "扭蛋与运势", "功能消耗品", "赠礼与羁绊", "家园手作", "高价值物品", "信物与装备", "传说级合成", "未分类"]
    category_icons = {
        "基础材料": "🧱", "钓鱼道具": "🎣", "扭蛋与运势": "🎲", "功能消耗品": "✨",
        "赠礼与羁绊": "💝", "家园手作": "🏠", "高价值物品": "💎",
        "信物与装备": "⚔️", "传说级合成": "📜", "未分类": "❓"
    }

    # 3. 构建合并转发消息
    def create_node(content: str) -> dict:
        return {"type": "node", "data": {"name": "年年的配方手册", "uin": bot.self_id, "content": content}}

    forward_nodes: List[dict] = []
    
    title_text = "这是年年为你整理好的合成配方！"
    if has_insight:
        title_text += "\n（【工匠之识】已解析所有成功率！）"
    forward_nodes.append(create_node(title_text))

    # 4. 遍历分类并生成节点
    for category in category_order:
        if category in categorized_recipes:
            items_in_category = categorized_recipes[category]
            
            # 创建分类标题和内容
            category_header = f"--- {category_icons.get(category, '📁')} {category} ---"
            items_text_list = [category_header]
            
            for name, details in items_in_category:
                materials_str = " + ".join([f"【{m}】x{q}" for m, q in details["materials"].items()])
                
                recipe_text = f"▶️ {name}\n"
                recipe_text += f"   - 需求: {materials_str}\n"
                if details.get("cost", 0) > 0:
                    recipe_text += f"   - 手续费: {details['cost']} 小鱼干\n"
                if has_insight:
                    success_rate = details.get('success_rate', 1.0)
                    recipe_text += f"   - 成功率: {success_rate:.0%}\n"
                recipe_text += f"   - 描述: {details['description']}"
                
                items_text_list.append(recipe_text)
            
            # 为这个分类创建一个消息节点
            forward_nodes.append(create_node("\n\n".join(items_text_list)))

    # 5. 创建页脚
    footer_text = "使用 `/合成 [物品名称]` 来尝试制作吧！"
    forward_nodes.append(create_node(footer_text))

    # 6. 发送消息
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        print(f"发送合成列表合并转发消息失败: {e}，将降级为文本消息发送。")
        # 将所有节点内容拼接成长文本作为备用方案
        fallback_text = "\n\n".join([node['data']['content'] for node in forward_nodes])
        await matcher.send("呜...年年想把配方手册打包发给你，但是失败了...只好这样发给你啦！\n" + fallback_text)


# 指令：/合成 [物品名称]
craft_item_matcher = on_command("合成", aliases={"制作"}, priority=5, block=True)
@craft_item_matcher.handle()
@log_item_stats  
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()): 
    user_id = str(event.user_id)
    item_to_craft = args.extract_plain_text().strip()

    if not item_to_craft:
        await matcher.finish("你想合成什么呀？请输入 `/合成 [物品名称]` 哦。")

    user_data = get_or_create_user(user_id)
    if item_to_craft not in RECIPES or (
        item_to_craft in JOURNEY_FURNITURE_RECIPES
        and item_to_craft not in _known_journey_furniture_recipes(user_data)
    ):
        await matcher.finish(
            "年年摇摇头：“手边的配方里没有这个名字喵。”"
        )

    recipe = RECIPES[item_to_craft]


    fee_multiplier = float(get_group_blessing_effect(
        str(event.group_id), "craft_fee_multiplier", 1.0
    )) * float(get_group_blessing_effect(
        str(event.group_id), "recipe_fee_multiplier", 1.0
    ))
    crafting_cost = int(recipe.get("cost", 0) * fee_multiplier)
    if user_data.get('fish_count', 0) < crafting_cost:
        await matcher.finish(f"本次合成需要 {crafting_cost} 条小鱼干作为手续费，你的钱不够哦！")
        return


    inventory = user_data.get('inventory', [])
    inventory_counts = Counter(inventory) # 使用Counter统计物品数量，非常高效

    # 1. 检查材料 & 【【【百变怪变身逻辑】】】
    required_materials = recipe["materials"]
    missing_materials_map = {} # 改用字典记录缺少的材料和数量
    for material, required_count in required_materials.items():
        if inventory_counts.get(material, 0) < required_count:
            missing_materials_map[material] = required_count - inventory_counts.get(material, 0)
    
    can_use_ditto = False
    material_substituted = None
    ditto_notice = "" # 用于在成功时提示玩家

    # 当只缺少一种材料，并且玩家有百变怪时，触发变身！
    if len(missing_materials_map) == 1 and inventory_counts.get("百变怪", 0) > 0:
        can_use_ditto = True
        # 获取那个唯一缺少的材料的名字
        material_substituted = list(missing_materials_map.keys())[0] 
        # 制作一条可爱的提示消息
        ditto_notice = f"\n（【百变怪】看到你缺少材料，主动跳了出来，‘噗’的一声变成了你需要的【{material_substituted}】，帮助你完成了制作！）"
    
    # 如果缺少材料，并且百变怪也无法帮忙，则合成失败
    if len(missing_materials_map) > 0 and not can_use_ditto:
        missing_text = '、'.join([f"【{name}】x{count}" for name, count in missing_materials_map.items()])
        await matcher.finish(f"材料不足！你还缺少：{missing_text}。")
        return

    # 消耗材料，支持替代材料。
    # 先记录将要消耗的材料
    for material, count in required_materials.items():
        # 如果这个材料被百变怪替代了，就不记录它的消耗
        if material != material_substituted:
            consume_item(material, count)

    # 如果使用了百变怪，则记录百变怪的消耗
    if can_use_ditto:
        consume_item("百变怪", 1)

    # 从背包中移除材料
    temp_inventory = inventory.copy()
    for material, count in required_materials.items():
        if material != material_substituted:
            for _ in range(count):
                temp_inventory.remove(material)
    
    if can_use_ditto:
        temp_inventory.remove("百变怪")
        
    inventory = temp_inventory # 将消耗后的新背包赋值回去

    # 检查并应用“工匠的祝福”等合成类增益
    active_buffs = user_data.get('active_buffs', [])
    success_rate = recipe["success_rate"] # 从配方获取基础成功率
    success_rate += float(get_group_blessing_effect(
        str(event.group_id), "craft_success_bonus", 0.0
    ))
    buff_used_text = ""
    buff_was_consumed = False
    
    # 寻找并标记要消耗的buff
    buff_to_consume = None
    for buff in active_buffs:
        # 寻找一次性的、类型为“crafting”的buff
        if isinstance(buff, dict) and buff.get("type") == "crafting" and buff.get("one_time"):
            buff_to_consume = buff
            break # 找到一个就跳出，每次只消耗一个

    if buff_to_consume:
        bonus = buff_to_consume.get("bonus", 0)
        success_rate += bonus # 将增益加到成功率上
        buff_used_text = f"\n你感觉有如神助，【{buff_to_consume['name']}】的效果发动了！(成功率+{int(bonus*100)}%)"
        buff_was_consumed = True
        
        # 从列表中移除已被消耗的buff
        active_buffs.remove(buff_to_consume)

    # 确保最终成功率不会超过100%
    success_rate = min(1.0, success_rate)


    # 3. 计算成功与否
    is_success = random.random() < success_rate # 使用调整后的成功率进行判定
    
    update_data = {
        "inventory": inventory,
        "fish_count": user_data.get('fish_count', 0) - crafting_cost,
    }
    # 如果消耗了buff，需要将更新后的buff列表也加入待更新数据中
    if buff_was_consumed:
        update_data['active_buffs'] = active_buffs

    final_response = ""

    if is_success:
        # 合成成功
        final_response = recipe["success_text"] + ditto_notice 

        await grant_achievement(bot, event, user_id, "等价交换的奇迹") 
        if can_use_ditto:
            await grant_achievement(bot, event, user_id, "百变怪的报恩") 
        if item_to_craft == "完整的星象图":
            await grant_achievement(bot, event, user_id, "手握星辰之人") 

        if recipe["type"] == "item":
            item_count = recipe.get("count", 1)  
            for _ in range(item_count):
                inventory.append(recipe["value"])
                update_data["inventory"] = inventory 
                produce_item(recipe["value"], item_count) 
        elif recipe["type"] == "currency":
            produce_item("小鱼干", recipe["value"]) 
            update_data["fish_count"] += recipe["value"]
    else:
        # 合成失败
        final_response = recipe["failure_text"]
        await grant_achievement(bot, event, user_id, "炼金炸炉警告")
        # 通过检查配方材料中是否包含一个“看起来像基础装备”的物品来判断
        base_item_to_return = None
        if "·改" in item_to_craft:
            base_item_to_return = item_to_craft.split("·改")[0]
        elif "星辰守护之围巾" in item_to_craft:
            base_item_to_return = "守护之心围巾·改"
        
        if base_item_to_return and base_item_to_return in RECIPES[item_to_craft]['materials']:
            inventory.append(base_item_to_return) # 将基础装备添加回背包
            produce_item(base_item_to_return, 1) # 记录返还的产出
            update_data["inventory"] = inventory # 更新待提交数据

    # 4. 一次性更新数据库
    update_user_assets_hybrid(user_id, update_data)

    final_response = buff_used_text + "\n" + final_response if buff_used_text else final_response
    
    await matcher.finish(MessageSegment.at(user_id) + " " + final_response)

salvage_all_matcher = on_command("一键分解", aliases={"全部分解"}, priority=5, block=True)
@salvage_all_matcher.handle()
@log_item_stats 
async def _(event: GroupMessageEvent, matcher: Matcher):
    # 将导入操作移动到函数内部
    from .gacha import SALVAGEABLE_ITEMS

    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])
    inventory_counts = Counter(inventory)

    items_to_salvage = {}
    total_shards_gained = 0

    # 1. 遍历玩家背包，找出所有可分解的物品及其数量
    for item_name, item_count in inventory_counts.items():
        if item_name in SALVAGEABLE_ITEMS:
            shards_per_item = SALVAGEABLE_ITEMS[item_name]
            total_shards_gained += shards_per_item * item_count
            items_to_salvage[item_name] = item_count
            consume_item(item_name, item_count) # 记录材料消耗。

    # 2. 如果没有可分解的物品，则提前结束
    if not items_to_salvage:
        await matcher.finish("你的背包里没有可以分解的物品哦。")
        return

    # 3. 构建新的背包列表（移除所有被分解的物品）
    new_inventory = [item for item in inventory if item not in SALVAGEABLE_ITEMS]
    new_shards_total = user_data.get('gacha_shards', 0) + total_shards_gained

    # 在更新数据库前，记录扭蛋碎片的产出
    if total_shards_gained > 0:
        produce_item("扭蛋碎片", total_shards_gained)

    # 4. 更新数据库
    update_user_assets_hybrid(user_id, {
        'inventory': new_inventory,
        'gacha_shards': new_shards_total
    })

    # 5. 构建并发送清晰的总结消息
    salvage_summary = "\n".join([f"【{name}】x {count}" for name, count in items_to_salvage.items()])
    response = (
        f"年年帮你进行了一次背包大扫除！\n"
        f"--------------------\n"
        f"成功分解了以下物品：\n"
        f"{salvage_summary}\n"
        f"--------------------\n"
        f"✨ 你总共获得了 {total_shards_gained} 个扭蛋碎片！\n"
        f"你现在共有 {new_shards_total} 个扭蛋碎片。"
    )
    await matcher.finish(response)

# 刮刮乐指令
redeem_lottery_matcher = on_command("刮开彩票", aliases={"使用彩票", "刮彩票"}, priority=5, block=True)
@redeem_lottery_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])

    item_name = "年年的恶作剧彩票" 
    if item_name not in inventory:
        await matcher.finish("你背包里没有【年年的恶作剧彩票】哦。")
        return

    # 核心逻辑
    inventory.remove(item_name)
    consume_item(item_name, 1)

    # 随机roll点决定结果
    roll = random.random()
    response_text = "你抱着将信将疑的心情，刮开了这张【可疑的刮刮乐】的涂层……\n" 
    fish_gain = 0
    update_data = {"inventory": inventory}

    if roll < 0.01: # 1% 概率中头奖
        fish_gain = random.randint(500, 800)
        response_text += "\n✨这不可能！✨\n涂层下竟然是纯金的！那个胖猫老板居然是真的！你中了大奖！" 
    elif roll < 0.05: # 4% 概率中二等奖
        fish_gain = random.randint(80, 150)
        response_text += "\n🌟竟然真的中了！🌟\n你刮出了一笔不小的奖金！看来不能小瞧这张奇怪的票！" 
    else: # 95% 概率不中奖
        fish_gain = 1
        response_text += "\n“谢谢参与”…涂层下面还有一行小字：“哼，我就说这是假的吧！——年年留”" 

    # 只有在中奖时(fish_gain > 0)才更新鱼干数量和产出记录
    if fish_gain > 0:
        update_data['fish_count'] = user_data.get('fish_count', 0) + fish_gain
        produce_item("小鱼干", fish_gain)
        # 为所有中奖情况追加获得提示，使反馈更清晰
        response_text += f"\n（你获得了 {fish_gain} 条小鱼干！）"
        
    # 统一更新数据库
    update_user_assets_hybrid(user_id, update_data)
    
    # 统一发送最终消息
    await matcher.finish(MessageSegment.at(user_id) + " " + response_text)


fate_coin_matcher = on_command("逆转命运", aliases={"逆转"}, priority=4, block=True)
@fate_coin_matcher.handle()
@log_item_stats
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])

    # 1. 检查前置条件
    reroll_token = user_data.get('gacha_reroll_token')
    if not reroll_token:
        await matcher.finish("你现在没有可以逆转的命运哦。（此指令只能在扭蛋获得垃圾后的60秒内使用）")
        return

    if time.time() - reroll_token.get("timestamp", 0) > 60:
        # 为了干净，超时后清除标记
        update_user_assets_hybrid(user_id, {'gacha_reroll_token': None})
        await matcher.finish("硬币已经冷却下来了，逆转命运的机会稍纵即逝...")
        return

    coin_name = "命运的硬币"
    junk_item_name = reroll_token.get("junk_item")

    if coin_name not in inventory:
        await matcher.finish(f"你的背包里没有【{coin_name}】！") # 理论上不会发生，但作为保险
        return
    
    if junk_item_name not in inventory:
        await matcher.finish(f"你的背包里好像没有用来献祭的【{junk_item_name}】了。") # 理论上也不会
        return

    await matcher.send("你下定决心，将【命运的硬币】和【" + junk_item_name + "】一同抛向空中...硬币旋转着，散发出耀眼的光芒，命运的轮盘开始转动！")
    await asyncio.sleep(3) # 营造紧张气氛

    # 2. 消耗道具
    inventory.remove(coin_name)
    inventory.remove(junk_item_name)
    consume_item(coin_name, 1)
    consume_item(junk_item_name, 1)

    # 命运轮盘奖池
    # (奖品描述, 类型, 价值/ID, 权重)
    fate_pool = [
        # 奇迹区 (0.5%)
        ("奇迹降临！是【年年的金色呆毛】！", "item", "年年的金色呆毛", 5),
        # 血赚区 (9.5%)
        ("大成功！获得了【2500小鱼干】！", "fish", 2500, 20),
        ("是【命运的交易凭证】！", "item", "命运的交易凭证", 15),
        ("竟然是【1000小鱼干】！", "fish", 1000, 60),
        # 幻觉/小亏区 (20%)
        ("获得了强力Buff【鱼王面包】！", "item", "鱼王面包", 100), # 效用价值高，但经济价值为0
        ("获得了【300小鱼干】...", "fish", 300, 100),            # 明显亏损
        # 血本无归区 (70%)
        ("命运的嘲弄...是【一张写着“笨蛋”的便利贴】", "item", "一张写着“笨蛋”的便利贴", 300),
        ("什么都没发生...硬币和垃圾都消失了。", "nothing", None, 400),
    ]
    prizes, prize_types, prize_values, prize_weights = zip(*fate_pool)

    # 4. 抽奖并分发奖励
    chosen_index = random.choices(range(len(prizes)), weights=prize_weights, k=1)[0]
    result_text = prizes[chosen_index]
    result_type = prize_types[chosen_index]
    result_value = prize_values[chosen_index]

    update_data = {
        "inventory": inventory,
        "gacha_reroll_token": None  # 清除标记
    }
    
    if result_type == "fish":
        update_data['fish_count'] = user_data.get('fish_count', 0) + result_value
        produce_item("小鱼干", result_value)
    elif result_type == "item":
        inventory.append(result_value)
        produce_item(result_value, 1)

    # 5. 更新数据库并发送最终结果
    update_user_assets_hybrid(user_id, update_data)
    await matcher.finish(f"光芒散去，结果是——\n\n**{result_text}**")
