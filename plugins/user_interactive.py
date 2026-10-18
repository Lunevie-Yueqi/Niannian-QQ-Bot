from common.local_settings import get_setting, get_json_setting
import random
import time
import datetime
import asyncio
from .daily_tasks import update_task_progress
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.typing import T_State
from typing import List 
from nonebot.adapters.onebot.v11 import (
    Bot,
    Message,
    GroupMessageEvent,
    PrivateMessageEvent,
    MessageEvent,
    MessageSegment,
    ActionFailed,
)

# 相对路径导入
from common.data_manager import db, User, get_or_create_user, record_command_usage, update_last_interaction, increase_daily_popularity, check_and_reveal_secret_chant, get_all_interacted_users_in_group, update_user_assets_hybrid
from common.config import bot_state, MASTER_ID, MASTER_NAMES, RELATIONSHIP_TIERS
from .achievements import grant_achievement 
from common.data_manager import produce_item, consume_item, log_item_stats 
from plugins.housing import FURNITURE_CATALOG
from common.data_manager import add_home_memory, get_group_blessing_effect
from common.service_registry import get_service
from common.time_wheel_rules import signin_reward_multiplier
from common.home_progression import active_furniture as get_active_furniture

# 投喂功能专属设定
# 特殊人物的QQ号和别名
WANMIE_ID = get_setting("NIANNIAN_SPECIAL_USER_ID")
WANMIE_NAMES = get_json_setting("NIANNIAN_SPECIAL_USER_NAMES", [])

# 定义一个包含所有特殊合成道具的集合，方便检查
CRAFTED_CONSUMABLES = {"生命药水", "附魔的毛线球"}

# 物品分类定义
GOOD_FOODS = {
        "小鱼干": (1, 2, "（眼睛发亮）是小鱼干！谢谢你啦~"), "小魚乾": (1, 2, "（眼睛发亮）是小鱼干！谢谢你啦~"),
        "猫条": (20, 4, "是猫条！我超喜欢的！(抱住你的手开始狂舔)"), "貓條": (5, 4, "是猫条！我超喜欢的！(抱住你的手开始狂舔)"),
        "大鱼干": (40, 8, "哇！好大的小鱼干！你真是太大方了！(叼住大鱼干，尾巴摇成了风车)"),
        "猫粮": (15, 3, "是猫粮呀，虽然比不上小鱼干，但也是主食嘛！谢谢你啦！"),
        "一整条金枪鱼": (120, 15, "这、这是...一整条金枪鱼？！天哪！我不是在做梦吧！你就是年年的神！(扑上去开始狂啃)"),
        "三文鱼": (85, 10, "是新鲜的三文鱼！入口即化，太美味了！嘿嘿，下次还要！"),
        "顶级和牛": (250, 25, "（瞳孔地震）这、这个是...传说中的雪花牛肉吗？！我开动了！呜喵~太幸福了！"),
        "烤鸡": (72, 9, "好香的烤鸡！鸡腿是我的，鸡翅也是我的，剩下的...就勉强分你一点点好了！"),
        "芝士": (36, 5, "浓郁的芝士，咸咸的，奶香味十足！我喜欢这个！"),
        "冰淇淋": (14, 3, "甜甜的，冰冰凉凉！夏天吃最棒了！...啊！有点冰到头了..."), 
        "雪糕": (14, 3, "甜甜的，冰冰凉凉！夏天吃最棒了！...啊！有点冰到头了..."),
        "布丁": (25, 4, "是QQ弹弹的布丁！真好~（一口吞下，心满意足地摇尾巴）"),
        "蛋糕": (48, 6, "哇，是甜甜的蛋糕！奶油万岁！...嗯？我脸上沾到奶油了吗？不、不许笑！"),
        "薯片": (12, 2, "嘎吱嘎吱...这个声音真好听。虽然没什么营养，但偶尔吃一次也不错嘛。"),
        "可乐": (8, 2, "（好奇地舔了舔）嘶...好多气泡在嘴里跳舞，好神奇！但是...感觉有点呛..."),
        "棒棒糖": (5, 2, "是甜的！可以含好久...（把棒棒糖塞进嘴里，满足地眯起了眼睛）"),
        "虾": (37, 6, "这个红色的弯弯的家伙，剥开壳里面的肉好Q弹！好吃！"),
        "蟹黄": (88, 12, "金灿灿的蟹黄...味道太鲜美了...感觉灵魂都要升天了..."),
        "鱼子酱": (180, 20, "这个黑乎乎的小豆豆，一咬就在嘴里爆开，味道好特别！这就是有钱人的食物吗？"),
        "蜂蜜": (15, 2, "甜甜的！我喜欢这个味道，可以加在牛奶里...啊不，加在水里！"),
        "猫罐头": (40, 7, "是猫罐头！肉酱和肉冻都超好吃！谢谢你，你真是个好人！(蹭蹭)"), "貓罐頭": (8, 7, "是猫罐头！肉酱和肉冻都超好吃！谢谢你，你真是个好人！(蹭蹭)"),
        "金枪鱼罐头": (50, 8, "我最喜欢的金枪鱼罐头！大块的鱼肉，满足感爆棚！你最好了！"),
        "鸡胸肉": (24, 4, "是水煮鸡胸肉吗？虽然味道有点淡，但很健康！谢谢你的关心呀！"),
        "蛋黄": (12, 2, "是蛋黄呀！香香的，还能让我的毛色变得更亮哦！"), "蛋黃": (2, 2, "是蛋黄呀！香香的，还能让我的毛色变得更亮哦！"),
        "酸奶": (12, 1, "酸奶！舔一舔...嗯...酸酸甜甜的，味道还不错！"), "優格": (2, 1, "酸奶！舔一舔...嗯...酸酸甜甜的，味道还不错！"),
        "牛肉干": (35, 5, "这个牛肉干好有嚼劲！磨牙棒一样，但是比那个好吃多了！"), "牛肉乾": (7, 5, "这个牛肉干好有嚼劲！磨牙棒一样，但是比那个好吃多了！"),
        "鸭肉干": (35, 5, "是鸭肉干！和牛肉干不一样的风味，我也喜欢！"), "鴨肉乾": (7, 5, "是鸭肉干！和牛肉干不一样的风味，我也喜欢！"),
        "羊奶": (13, 3, "是羊奶！比牛奶好消化，而且暖暖的，喝下去好舒服。"),
        "奶油泡芙": (26, 5, "哇！是奶油泡芙！一口咬下去，奶油在嘴里爆开！太幸福了！"),
        "烤鳗鱼": (85, 11, "好奢侈的烤鳗鱼！酱汁甜甜的，鱼肉入口即化...我是在做梦吗？"), "烤鰻魚": (16, 11, "好奢侈的烤鳗鱼！酱汁甜甜的，鱼肉入口即化...我是在做梦吗？"),
        "鹌鹑蛋": (13, 2, "是小小的鹌鹑蛋！一口一个刚刚好，真可爱！"), "鵪鶉蛋": (3, 2, "是小小的鹌鹑蛋！一口一个刚刚好，真可爱！"),
        "鱼油": (10, 3, "是鱼油吗？虽然有点腥...但为了我的毛发和大脑，我吃！"),
        "小饼干": (8, 2, "是人类吃的小饼干吗？脆脆的，还挺香的。"), "小餅乾": (1, 1, "是人类吃的小饼干吗？脆脆的，还挺香的。"),
        "披萨边": (5, 2, "是你吃剩下的披萨边吗？哼，看在你分享的份上，我就勉强尝尝...嗯，还挺有嚼劲的！"),
        "爆米花": (10, 5, "是爆米花！你吃的时候可以分我几颗吗？不过要没加糖的哦！"),
        "猫薄荷": (10, 3, "呜喵？！是这个！闻起来就好幸福...感觉要飘起来了...(倒地蹭来蹭去) "),
        "木天蓼": (10, 3,"呜喵？！是这个！闻起来就好幸福...感觉要飘起来了...(倒地蹭来蹭去) "),
        "西瓜": (10, 5, "夏天吃这个最好了！甜甜的，水分又足，好解暑！"),
        "木瓜": (10, 5, "这个是木瓜吗？听说对肠胃好...那我就不客气啦！"),
        "奶酪球": (13, 2, "是小小的奶酪球！可以吃还可以玩，真不错！"),
}
BAD_FOODS = {
        "青椒": (2, -5, "（后退半步，炸毛）呜哇！拿、拿走这个可怕的东西！"),
        "苦瓜": (2, -5, "你想毒死我吗！太过分了！年年再也不理你了！"),
        "洋葱": (2, -5, "（哈气）快拿走！我讨厌这个味道！"), "巧克力": (2, -5, "（哈气）快拿走！我讨厌这个味道！"),
        "药": (10, -10, "呜...最讨厌吃药了...你是不是想害我！"), 
        "狗粮": (5, -5, "（闻了闻，嫌弃地退后一步）这是什么味道...感觉是给笨笨的狗狗吃的东西！我才不要！"),
        "春药": (50, -20, "（全身炸毛）呜哇啊啊！你、你给年年吃了什么奇怪的东西！感觉身体好热...你这个变态！再也不理你了！"),
        "食人鱼": (30, -20, "（吓得跳起来）呀！这、这个鱼怎么长着牙齿！好可怕！快拿走快拿走！"),
        "牛奶": (3, -2, "是牛奶吗...闻起来很香，但是...喝完感觉肚子有点咕噜咕噜的...（小声）"),
        "榴莲": (15, -8, "（闻了闻，疯狂后退）呕！这、这是什么生化武器！快拿开！"),
        "臭豆腐": (15, -8, "这是...食物？闻起来比榴莲还可怕！你不要过来啊！"),
        "鲱鱼罐头": (40, -15, "（打开的瞬间，年年直接翻着白眼晕了过去）...\n【她受到了毁灭性的精神打击】"),
        "螺蛳粉": (20, -7, "（小心翼翼地凑近闻了闻）...嗯？好像很臭，但又有点香...（再闻）...不行！还是太臭了！"),
        "火药": (30, -25, "（你点燃了火药，一声巨响后，年年全身的毛都炸开了，像一颗蒲公英）\n【你和年年受到了惊吓，她看你的眼神充满了恐惧】"),
        "柠檬": (5, -6, "（被酸味刺激得眯起了眼睛）嘶！好酸！我的牙！"),
        "酒": (20, -10, "（舔了一口，立刻吐了出来）呸呸呸！好辣好难喝！你是不是想灌醉年年做什么坏事！"),
        "辣椒": (10, -9, "（只是闻了一下，就打了十几个喷嚏）哈啾！哈啾！你这家伙！想谋杀吗！"),
        "板砖": (8, -5, "（用爪子敲了敲，发出清脆的声音）...你觉得我牙口好到能啃这个吗？你是笨蛋吗？"),
        "C4炸药": (200, -50, "（你按下了起爆器，年年瞬间消失在了火光中，只留下一顶烧焦的猫耳发箍）\n【你 因 为 涉 嫌 恐 怖 袭 击 被 逮 捕 了】"),
        "一根头发": (1, 0, "（用鼻子嗅了嗅，然后一巴掌拍开）...无聊！"),
        "空气": (0, 0, "（张嘴咬了半天）...你在耍我吗？"),
        "爱": (0, 0, "爱？爱是...什么味道的？（困惑地歪头）...虽然吃不到，但...谢谢你。"), "愛": (0, 0, "爱？爱是...什么味道的？（困惑地歪头）...虽然吃不到，但...谢谢你。"),
        "你的心": (0, 1, "我的心...？（脸红）你、你这家伙，突然说些不知羞的话！...哼，那我就不客气地收下了！"),
        "bug": (10, -5, "（嚼了两下，表情逐渐痛苦）呸呸呸！这是什么东西！又苦又涩！...你是不是想让年年帮你除错？"),
        "刀子": (50, -15, "（毛骨悚然）你、你拿出这个想干嘛！我、我可会报警的哦！"),
        "一吨小鱼干": (0, 0, "一吨？！你...你认真的吗？在哪里？快给我！...哼，你肯定是在骗我..."),
        "女装": (20, 0, "这是...给我的？（拿起裙子比划了一下）...哼，我、我才不会穿这种东西给你看呢！笨蛋！"),
        "真心": (0, 1, "真心...（低头看了看爪子）虽然摸不着，但感觉...很温暖。谢谢你。"),
        "核弹": (1000, -500, "（你掏出了一个大家伙，在蘑菇云升起的那一刻，年年只来得及对你比了个中指）\n【年年变成了灰】"),
        "白饭": (2, -1, "（扒拉了两口）...就这？菜呢？我的小鱼干呢？你好小气！"),
        "芥末": (10, -8, "（一口下去，眼泪直接飙了出来）呛呛呛！好呛！我的鼻子！你这家伙！"),
        "土": (5, -3, "（舔了一下，满嘴泥）呸！你为什么要我吃土？我们家很穷吗？"),
        "石头": (5, -4, "你是不是觉得我看起来像某种能消化矿物的魔物？我只是猫娘！"),
        "沙子": (5, -4, "（一口下去，满嘴沙）...你想让我帮你磨牙吗？"),
        "铁": (10, -5, "（用牙咬了一下，发出‘当’的一声）...我的牙！断了！你要负责！"),
        "铜": (10, -5, "（闻了闻）一股铁锈味...不好吃！"),
        "金子": (15, -2, "（舔了舔）...除了有点重，好像没什么味道。你确定这个能吃吗？"),
        "钻石": (20, -3, "亮晶晶的...但是好硬！这个是用来磨爪子的吗？"),
        "电": (5, 0, "（你让年年摸了一下静电球，她全身的毛都竖了起来）呜喵！好、好麻！再来一次！"),
        "光": (0, 0, "（试图用爪子抓住光斑）抓不到...可恶...它跑到哪里去了！"),
        "声望": (0, 1, "声望？那是什么？能换小鱼干吗？"),
        "草": (2, -1, "（嚼了嚼）...嗯，是青草的味道...我又不是牛！"),
        "肥皂": (8, -7, "（吹出了一串泡泡）...呜哇！嘴巴里好滑！好难受！"),
        "洗发水": (8, -7, "（舔了一下，然后开始疯狂吐泡泡）...救命..."),
        "人民币": (1, 0, "这是...钱？钱不能直接吃啦，笨蛋！快去用它给我买小鱼干！"),
        "咖啡": (10, -4, "（闻了闻，皱起鼻子）这个黑乎乎的水好苦...而且我闻到了危险的味道！"),
        "大蒜": (8, -7, "（连连后退）哇！是大蒜！这个味道太刺激了，我鼻子要坏掉了！"),
        "葡萄": (10, -8, "（警惕）这个东西我好像不能吃...吃了会去喵星的！快拿走！"),
        "生鸡蛋清": (4, -3, "是生鸡蛋吗？我只喜欢吃蛋黄啦，蛋清会让我消化不良的！"),
        "剩饭剩菜": (3, -2, "这是你吃剩下的吗？哼，把我当成垃圾桶了？...好吧，闻起来还挺香的...就吃一口！"),
        "辣条": (8, -6, "（舔了一下，辣得原地起飞）嘶哈！嘶哈！水！快给我水！你想辣死我吗！"),
        "肥肉": (5, -3, "这也太油腻了！吃完这个我就要长胖了，你负责吗！"),
        "骨头": (5, -4, "（用爪子扒拉了一下）这个太硬了，而且会卡住喉咙！我才不像笨狗一样啃骨头呢！"),
        "醋": (5, -5, "（被酸味呛到）咳咳！好酸！你想用这个给我洗澡吗？"),
        "墨水": (15, -10, "（好奇地舔了一下，结果舌头和嘴巴都变黑了）呸呸呸！这什么味道！我中毒了吗？！"),
        "袜子": (10, -7, "（闻了闻，然后露出了被臭晕的表情）呜哇...这是你的袜子吗？生化武器！绝对是生化武器！"),
        "作业本": (5, -3, "（一爪子拍飞）拿走拿走！看到这个我就头大！上面是不是还有老师的怨念！"),
        "硫酸": (300, -80, "（你只是打开了瓶盖，年年就感受到了致命的危险，瞬间躲到了三米之外，并拨通了报警电话）...你，危险！"),
        "敌敌畏": (400, -90, "（你拿出了一个画着骷髅头的小瓶子，年年瞬间消失了，半小时后，一群穿着防护服的人破门而入）"),
        "芥末酱": (10, -8, "这个黄色的酱是什么...（舔）...（沉默了三秒，然后眼泪汪汪地冲向了水龙头）"),

}
TOYS = {
        "纸箱": (10, 0, "是纸箱！新的宝座！(一跃而入，蜷缩起来，发出满足的咕噜声) ...但是这个好像不能吃喵。"), "紙箱": (10, 0, "是纸箱！新的宝座！(一跃而入，蜷缩起来，发出满足的咕噜声) ...但是这个好像不能吃喵。"),
        "毛线球": (15, 1, "是毛线球！(瞳孔放大，开始追着毛线球疯狂玩耍)...谢谢你陪我玩，不过这个不能吃啦！"),
        "激光笔": (20, 2, "是那个小红点！它在哪里！快让我抓住它！(在地上疯狂扑来扑去)...陪我玩，你真好！"),
        "水": (1, 0, "诶？为什么要喂我水...我的碗里有呀...不过还是谢谢你的关心啦。"),
        "逗猫棒": (25, 2, "（看到羽毛的瞬间，眼神都变了）喵！喵喵！（开始疯狂扑咬）...呼...呼...有点累，但真好玩！"),
        "猫抓板": (20, 1, "（立刻开始用爪子在上面狂抓）嘶啦嘶啦——真解压！指甲都变锋利了！"),
        "尾巴": (0, 0, "嗯？（回头追着自己的尾巴开始转圈圈）...可恶，抓不到..."),
        "网线": (5, -3, "（开始疯狂撕咬）我咬！我咬！...嗯？网怎么断了？不是我干的！"),
        "键盘": (5, -4, "（一屁股坐在键盘上）aksjdhflakjsdghf...你在说什么呀，我听不懂。"),
        "鼠标": (8, 1, "这个会动的小东西是什么？（一爪子拍飞）...啊，飞走了。"),
        "年年": (0, 0, "（愣住）...你要把年年喂给年年？我们...会合体进化成什么新物种吗？"),
        "钱": (0, 1, "钱是好东西！可以买好多好多小鱼干！...但是它不能直接吃啦！"),
        "手": (0, 0, "（抱住你的手，又舔又咬）...嗯？你的手不是食物吗？"),
        "激光笔的红点": (20, 2, "红点！是红点！在哪里在哪里？快让我抓住它！...（疯狂追逐）...谢谢你陪我玩！"),
        "你的膝盖": (0, 3, "（跳上你的膝盖，找了个舒服的姿势蜷缩起来）...你的膝盖是年年专属的宝座，不许给别人坐哦。"),
        "快递箱": (12, 2, "新的纸箱！比上一个更大！太棒了，这是我的新城堡！"),
        "温暖的毯子": (18, 2, "（钻进毯子里，只露出一个小脑袋）...好暖和...好舒服...我...要睡着了...zzZ"),
        "塑料袋": (5, 1, "（对塑料袋发出的声音很好奇，开始用爪子疯狂地抓挠）沙沙沙...真好玩！...不过这个不能吃哦！"),
        "窗外的鸟": (0, 0, "（对着窗外的鸟发出‘咔咔咔’的声音）可恶的坏鸟！别让本喵抓到你！...嗯？你刚刚在叫我吗？"),
        "吸尘器": (10, -8, "（毛都吓得竖起来了）呜哇！是那个会吞噬一切的怪物！快关掉它！快关掉！"),
        "吹风机": (10, -7, "这个东西又吵又热，好可怕！我的耳朵要聋了！"),
        "敲代码的声音": (0, 1, "（安静地趴在你旁边，听着键盘的敲击声）...这个声音很有节奏感，像摇篮曲一样，让人安心。"),
        "一个好梦": (0, 3, "（伸了个懒腰）...我刚刚梦到我掉进小鱼干的海洋里了...嘿嘿，谢谢你的好梦！"),
        "安静的下午": (0, 2, "（和你一起懒洋洋地晒着太阳）...什么都不做，就只是这样待着，感觉真好..."),
        "一首歌": (0, 1, "嗯？这是你唱的歌吗？虽然有点跑调，但...心意我收到啦！"),
        "一个故事": (0, 2, "是给我讲故事吗？好耶！我要听有小猫当主角的故事！"),
        "你的夸奖": (0, 4, "（耳朵红了，不好意思地低下头）...哼，我、我才没有因为你的夸奖而开心呢！...只是尾巴有点不听使唤而已..."),
        "你的道歉": (0, 3, "（歪着头看你）...好吧，看在你这么诚恳的份上，这次就原谅你好了！下次不许再犯了哦！"),
        "权限": (5, -2, "权限？那是什么？听起来好麻烦...是不是又要让我帮你debug？我拒绝！"),
        "遥控器": (5, -1, "（一巴掌把遥控器从桌子上拍下去）这个东西为什么会在这里？碍事！...嗯？电视怎么开了？"),
}

# 合并所有可投喂物品到一个字典，方便全局查询
ALL_FEEDABLE_ITEMS = {**GOOD_FOODS, **BAD_FOODS, **TOYS}

# 指令：签到
signin_matcher = on_command("签到", aliases={"每日签到"}, priority=5, block=True)
@signin_matcher.handle()
@log_item_stats # 加上装饰器
async def signin_handle(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):

    record_command_usage(str(event.user_id), '签到')
    user_id = str(event.user_id)

    # 加每日人气。
    increase_daily_popularity(user_id, str(event.group_id))
    # ---

    # 更新最近互动时间。
    user_name = event.sender.card or event.sender.nickname # 获取用户名
    update_last_interaction(user_id, user_name, 'signin', str(event.group_id)) 
    user_data = get_or_create_user(user_id)
    
    today = datetime.date.today()
    today_str = str(today)

    last_signin_str = user_data.get('last_signin', '1970-01-01')
    
    if user_data.get('last_signin') == today_str:
        await matcher.finish(MessageSegment.at(user_id) + "你今天已经签过到啦，明天再来吧，喵~")


# 动态天数计算与多重补签逻辑
    consecutive_days = user_data.get('consecutive_signin_days', 0)
    inventory = user_data.get('inventory', [])
    used_makeup_item = False
    makeup_cards_used = 0

    # 解析上次签到日期并计算天数差
    try:
        last_signin_date = datetime.date.fromisoformat(last_signin_str)
    except ValueError:
        last_signin_date = today - datetime.timedelta(days=1000) # 兜底逻辑

    delta_days = (today - last_signin_date).days

    if delta_days == 1:
        # 正常连续签到
        consecutive_days += 1
    elif delta_days > 1 and consecutive_days > 0: # 必须之前有连续签到记录才判定补签
        missed_days = delta_days - 1 # 缺席的实际天数
        owned_cards = inventory.count("遗失的昨日星轨")
        
        if owned_cards >= missed_days:
            # 理由：拥有足够的补签卡，触发自动补签
            for _ in range(missed_days):
                inventory.remove("遗失的昨日星轨")
            consume_item("遗失的昨日星轨", missed_days) # 一次性记录消耗数量
            
            consecutive_days += delta_days # 补上缺失的天数 + 今天这1天
            used_makeup_item = True
            makeup_cards_used = missed_days
        else:
            # 理由：补签卡数量不足以弥补裂缝，连续签到断掉
            consecutive_days = 1
    else:
        # 第一次签到或已经被重置
        consecutive_days = 1


# 值无法 fallback 的漏洞
    current_total_days = user_data.get('total_signin_days', 0)
    if current_total_days == 0 and user_data.get('consecutive_signin_days', 0) > 0:
        current_total_days = user_data.get('consecutive_signin_days', 0)
    total_days = current_total_days + 1 + makeup_cards_used

    blessing_signin_min = get_group_blessing_effect(str(event.group_id), "signin_min", None)
    blessing_signin_max = get_group_blessing_effect(str(event.group_id), "signin_max", None)
    if blessing_signin_min is not None and blessing_signin_max is not None:
        added_fish = random.randint(int(blessing_signin_min), int(blessing_signin_max))
        signin_prefix = "【丰收的祭典】回应了你！"
    elif "钓鱼竿" in inventory:
        added_fish = random.randint(8, 20)
        signin_prefix = "你的【钓鱼竿】带来了好运！"
    else:
        added_fish = random.randint(3, 10)
        signin_prefix = ""

    income_multiplier = float(get_group_blessing_effect(
        str(event.group_id), "basic_income_multiplier", 1.0
    ))
    added_fish = int(added_fish * income_multiplier)
    time_multiplier = signin_reward_multiplier(inventory)
    if time_multiplier > 1.0:
        # 签到本身是自然日制度，不伪造一个不存在的小时冷却；
        # 【岁月微场】改为让同一次签到多留住一点真实收获。
        added_fish = max(1, int(added_fish * time_multiplier))
        bonus_percent = int(round((time_multiplier - 1.0) * 100))
        signin_prefix = (
            (signin_prefix + " " if signin_prefix else "")
            + f"【岁月微场】替今天多留住了 {bonus_percent}% 的收获！"
        )
    signin_msg = f"{signin_prefix}签到成功！年年送给你 {added_fish} 条小鱼干"
    produce_item("小鱼干", added_fish)


    if used_makeup_item:
        await grant_achievement(bot, event, user_id, "时光裁缝")
        signin_msg = f"（{makeup_cards_used} 枚【遗失的昨日星轨】化作点点星屑，将断裂的时间线重新缝合！）\n呜哇...你居然整整 {makeup_cards_used} 天没来看年年了？！哼，要不是有星界旅商的道具，你可就前功尽弃了！下不为例哦！\n\n{signin_msg}"

    new_fish_count = user_data['fish_count'] + added_fish
    
# 优先更新基础的签到数据
    update_user_assets_hybrid(user_id, {
        'fish_count': new_fish_count, 
        'last_signin': today_str,
        'consecutive_signin_days': consecutive_days,
        'total_signin_days': total_days,
        'inventory': inventory # 必须强制更新背包，确保道具被正确扣除
    })

    # Part 2: 构造最终回复文本
    final_response = f"{signin_msg}，你现在一共有 {new_fish_count} 条啦！\n（已连续签到 {consecutive_days} 天）"
    
    # 检查高好感度额外奖励
    favorability = user_data.get('favorability', 0)
    if favorability >= 80 and random.random() < 0.2:
        bonus_fish = random.randint(1, 5)
        new_fish_count += bonus_fish
        produce_item("小鱼干", bonus_fish) # 记录额外奖励产出
        update_user_assets_hybrid(user_id, {'fish_count': new_fish_count})
        final_response += f"\n\n呜喵！年年今天看你特别顺眼，这是给你的额外奖励！(悄悄获得了 {bonus_fish} 条小鱼干)"

    # 检查签到天数成就
    if consecutive_days >= 30:
        await grant_achievement(bot, event, user_id, "勤劳致富")

   # 连续签到奖励逻辑
    bonus_texts = [] # 使用一个列表来收集所有本次获得的奖励信息
    user_data_for_reward = get_or_create_user(user_id) # 获取最新的用户数据
    inventory = user_data_for_reward.get('inventory', [])
    claimed_milestones = user_data_for_reward.get('claimed_signin_milestones', [])

    # 定义所有奖励里程碑
    reward_milestones = {
        3: {"type": "item", "value": "高级鱼饵", "text": "🎉连续签到3天！年年奖励你一个【高级鱼饵】！"},
        5: {"type": "currency", "value": 200, "text": "🎉连续签到5天！年年奖励你 200 条小鱼干！嘿嘿，拿去买好吃的吧！"},
        7: {"type": "item", "value": "幸运鱼饵", "text": "🎉连续签到7天！年年特别奖励你一个【幸运鱼饵】！祝你钓到大鱼！"},
        15: {"type": "currency", "value": 1000, "text": "🎉连续签到15天！你太有毅力了！奖励 1000 条小鱼干！这是你应得的！"},
        30: {"type": "currency", "value": 3000, "text": "🎉连续签到30天！你一定是年年最忠实的朋友！奖励 3000 条小鱼干！"},
        60: {"type": "item", "value": "真·猫神的祝福", "text": "🎊连续签到60天！天哪，你竟然坚持了这么久...年年决定把这个【真·猫神的祝福】送给你，它很珍贵的，要好好用哦！"},
        90: {"type": "currency", "value": 8888, "text": "🎊连续签到90天！你已经是我生命中不可或缺的存在了！这 8888 条小鱼干是我的心意！"},
        180: {"type": "item", "value": "猫神渔凭", "text": "🎊连续签到180天！半年了...谢谢你一直都在。这个【猫神渔凭】是我能给出的最好谢礼之一，愿你每次抛竿都有神迹发生！"},
        365: {"type": "currency", "value": 52000, "text": "💖连续签到365天！一年...我们一起度过了一年！语言已经无法表达我的感谢...这 52000 条小鱼干，还有我的全部的爱，都给你！从今往后，也要一直在一起哦！"}
    }

    # 使用独立的IF判断，实现奖励追溯和补发
    for day, reward in reward_milestones.items():
        if consecutive_days >= day and day not in claimed_milestones:
            if reward["type"] == "item":
                inventory.append(reward["value"])
                produce_item(reward["value"], 1)
            elif reward["type"] == "currency":
                # 直接在用户数据上操作，避免多变量混淆
                user_data_for_reward['fish_count'] += reward["value"]
                produce_item("小鱼干", reward["value"])
            
            bonus_texts.append(reward["text"]) # 记录奖励文本
            claimed_milestones.append(day)     # 记录已领取

# 如果有任何奖励被触发，则进行数据库更新和消息拼接
    if bonus_texts:
        update_user_assets_hybrid(user_id, {
            'fish_count': user_data_for_reward['fish_count'],
            'inventory': inventory,
            'claimed_signin_milestones': claimed_milestones
        })
        
        # 将所有补发的奖励信息合并，并追加到最终回复中
        final_response += "\n\n" + "\n".join(bonus_texts)
        # 更新回复中的小鱼干总数显示
        final_response = final_response.replace(f"你现在一共有 {new_fish_count} 条啦！", f"你现在一共有 {user_data_for_reward['fish_count']} 条啦！")

    # 签到小贴士系统
    tips = [
        "你知道吗？可以试试「/钓鱼」来赚点外快哦！",
        "每天都可以来「/今日运势」看看今天的运气！",
        "感觉和小伙伴关系不错？用「/速配 @A @B」看看你们的缘分吧！",
        "想知道谁是小鱼干大富翁吗？快看看「/富豪榜」！",
        "在「/商店」里有卖神奇的【决斗幸运符】哦！",
        "有什么想对年年说的话，可以直接「@年年」开聊哦！",
        "赚到的小鱼干可以存进「/银行」，不仅安全，每天还有利息呢！",
        "如果急用钱，可以找年年「/借钱」，不过一定要记得按时还款！",
        "背包里的一些特殊道具，比如【神秘的种子】，可以尝试「/种植」哦！",
        "花盆空着也是浪费，不如「/种植」点什么吧？",
        "钓到的垃圾先别扔！可以试试「/分解」或者「/清理鱼塘」哦！",
        "钓到的垃圾先别扔！5个垃圾就能「/清理鱼塘」一次，不仅环保还能加好感度！",
        "无聊的话，可以和年年一起去「/探险」，可能会有意外收获！",
        "有些稀有道具，比如【生命药水】，是可以通过「/合成」制作出来的！",
        "努力打工也是致富的好方法，试试「/打工」指令吧！",
        "想知道年年喜欢吃什么吗？试试用「/年年食谱」来查看你解锁的菜单吧！",
        "投喂年年不同的东西会有不同的反应哦，快试试「/投喂 [物品]」吧！",
        "忘记指令了？没关系，随时可以发送「/帮助」查看年年的全部功能哦！",
        "「/扭蛋」上头了？用「/碎片兑换」也能换到好东西！",
        "听说【神秘商人】会高价收购一些稀有品，用「/神秘商人」看看他在不在吧！",
        "为本群「/投资」神社不仅每周有分红，累计贡献高了还有专属头衔和奖励哦！",
        "被人奇袭了？别灰心，在24小时内用「/复仇」指令夺回你的荣誉和财富吧！",
        "想在动手前了解对手吗？「/侦察 @目标」是个好主意，购买【特工侦察镜】还能看到更多秘密哦！",
        "害怕自己的小金库被别人盯上？快去商店购买【匿踪符】来保护自己吧！",
        "看到「/通缉榜」上的坏蛋了吗？成功奇袭他们有额外的赏金！",
        "获得了新称号？用「/我的信息」看看你现在的威风模样吧！",
        "听说把某些东西同时放在背包里钓鱼，会发生神奇的事情...",
        "解锁了【珠宝店】或【深海打捞】的特殊工作资格吗？快去「/打工」试试吧！",
        "想拥有一个自己的小窝吗？快去「/房产中心」看看吧！",
        "购买房产后，别忘了每天「/家园工作」，可以赚取大量小鱼干！",
        "买些「/家具」装饰你的「/我的家园」吧，不仅更漂亮，还能提供各种加成哦！",
        "想知道某个道具值不值钱？用「/市场观察 [物品名]」看看它的行情吧！",
        "偷偷告诉你，年年可是有「/年年小金库」的！要是经常惹她生气，你的小鱼干可能就被没收进去了哦！",
        "每天都要记得查看「/每日任务」哦！完成指定数量后，别忘了「/领取任务奖励」拿走丰厚的小鱼干！",
        "在群里聊天时提到小鱼干、钓鱼，或者遇到什么开心、难过的事，敏锐的年年也许会主动跑出来搭话哦！",
        "听说【星界旅商】带来了神奇的【次元保险箱】！购买后可以用「/存入保险箱」安全保护你的财产！",
        "保险箱空间不够用？准备好材料和小鱼干，使用「/升级保险箱」就能扩充容量啦！",
        "遇到【星界旅商】时，可以尝试「/与星界旅商交易」。没准是天降横财，但也可能被虚空吞噬所有积蓄哦！",
        "捡到了【年年的私房钱盒子】？你可以稳妥地「拿走保底」，或者「搏一搏」挑战财运，但惹怒年年后果自负哦！",
        "有了【灵猫的探云手套】，就可以尝试对群友「/顺手牵羊」。不过要是对方有【年年的守护符】，你绝对会被发现的！",
        "如果不小心弄坏了贵重物品，带上【时之砂】试试「/修复道具 [损坏的道具]」，时间倒流就能修好啦！",
        "背包里屯了太多相同的“唯一道具”？小心【怪盗亚米】晚上来光顾你的背包，把多余的都顺走！",
        "从怪盗亚米那里得到了特殊的信物？快去「/练习妙手」，熟练度高了还能解锁各种炫酷的被动特长！",
        "「/妙手空空」等级提升后，不仅能缩短冷却时间，还能解锁“直觉闪避”、“双重惊喜”等强大效果！",
        "遇到强大的敌人，尝试「观察弱点」！如果看破了特殊怪物的机制并选择正确的反制战术，就能轻松取胜。",
        "【黯然工匠·辛德】出现时，可以用「/请求强化 [装备名]」来提升你的专业钓鱼竿或高阶信物！",
        "如果你拥有罕见的基础装备和大量传说材料，不妨找辛德「/请求锻造」，打造无视法则的奇迹神兵！",
        "年年睡得太香叫不醒？如果拥有【羁绊共鸣器】或【一枚勿忘我】，试着在群里对她说出特定的密语来唤醒她吧！",
        "想要了解年年以前的故事吗？使用【梦境稳定剂】后，别忘了用「/查看记忆碎片」来拼凑过去的真相！",
        "扭蛋机商店里没有想要的东西？消耗一张【星轨刷新券】执行「/刷新碎片商店」换一批新货吧！",
        "（小声）获得了菜谱书？快用「/学习菜谱」把它变成自己的知识吧！",
        "（探头探脑）想试试亲手做菜吗？学会了菜谱就用「/烹饪 [菜名]」大显身手吧！",
        "（摇尾巴）今天我们去「/后山寻宝」怎么样？可能会找到好吃的哦！",
        "「/装备升级」能让你的基础信物变身为更高阶的强大装备。多留意怪物掉落的图纸材料吧！",
        "想拥有带特效的神兵吗？「/装备附魔」可以为特定信物附加如“地狱火”等强力属性。附魔虽然可能失败，但只会损失材料，武器本身是安全的！",
        "「/强化装备」可以提升信物的基础力量，最高可以强化到+10。但高风险伴随高收益，强化达到+5以上时，如果失败可能会导致信物降级哦！",
        "获得了重复的稀有信物？快试试「/精炼装备」！消耗同名信物能产生共鸣，每一阶都能让该装备的总属性提升15%！",
        "不再需要的过渡装备可以用「/分解装备」进行回收。系统会返还部分合成材料，连你之前强化它所消耗的材料也能回收绝大部分！",
        "传闻中有些T5、T6级别的禁忌神兵，是普通的升级无法获取的。也许那个神出鬼没的【黯然工匠】掌握着这些隐藏的锻造配方...",
        "（指了指远方）听说那个【暗影裂隙】里有很厉害的怪物，但净化它也能得到宝贵的材料呢！",
        "（亮出爪子）有好东西别忘了给年年「/装备」上哦，这样我们才能一起变强！",
        "（眼神变得严肃）想和年年一起变强，守护这个世界吗？试试「/裂隙探索」，深入虚空的中心地带吧！",
        "（悄悄说）在「/交易所」可以买到别人上架的好东西，也可以「/上架」自己的宝贝赚钱哦！"
    ]
    # 20% 的概率附加一个小贴士
    if random.random() < 0.2:
        final_response += f"\n\n年年悄悄说：{random.choice(tips)}"

    # Part 3: “清晨的追忆”彩蛋触发判断
    unlocked_memories = user_data.get('unlocked_memories', [])
    
    # 条件：好感度>=30，15%的随机概率 (稍微提高了一点概率)
    if favorability >= 30 and random.random() < 0.15:
        memory_to_trigger = None
        if "memory_1" not in unlocked_memories:
            memory_to_trigger = "memory_1"
        elif "memory_2" not in unlocked_memories:
            memory_to_trigger = "memory_2"
        elif "memory_3" not in unlocked_memories:
            memory_to_trigger = "memory_3"
        elif "memory_4" not in unlocked_memories and user_data.get('favorability', 0) >= 150: # 设定一个更高的好感度门槛
            memory_to_trigger = "memory_4" # 新的回忆ID

        if memory_to_trigger:
            await bot.send(event, message=MessageSegment.at(user_id) + final_response) # 先发送完整的签到成功消息
            await asyncio.sleep(1.5)
            
            state["step"] = f"{memory_to_trigger}_choice"
            
            # 根据要触发的回忆，发送不同的开场白，并暂停对话等待用户回复
            if memory_to_trigger == "memory_1":
                await matcher.pause(
                    "签到完成后，年年忽然安静了下来，她望着窗外，小声说：“今天...好像要下雨了...不知道为什么，总觉得下雨天会有点安心。”\n\n"
                    "你要怎么回复她？\n"
                    "1. 【因为下雨天很适合躲在家里呀。】\n"
                    "2. 【你是不是想起了什么？】\n"
                    "3. 【只是天气而已，别想太多。】"
                )
            elif memory_to_trigger == "memory_2":
                 await matcher.pause(
                    "在你签到的时候，年年凑过来，把脸贴在你的电脑主机箱上。“呜...这里好暖和...这种嗡嗡的声音，也好熟悉...”\n\n"
                    "你要怎么回复她？\n"
                    "1. 【这是电脑在散热啦，笨蛋。】\n"
                    "2. 【你喜欢的话，可以一直待在这里哦。】\n"
                    "3. 【小心别被电到了。】"
                )
            elif memory_to_trigger == "memory_3":
                 await matcher.pause(
                    "年年看着群里热闹的聊天记录，忽然轻声问：“大家...好像一直都这么开心呢。以前，我都是一个人的...”\n\n"
                    "你要怎么回复她？\n"
                    "1. 【你现在有我们了。】\n"
                    "2. 【一个人不也挺好的吗？】\n"
                    "3. 【那你以前都在做什么？】"
                )
            elif memory_to_trigger == "memory_4": 
                await matcher.pause(
                    "年年看起来精神不太好，眼下有淡淡的黑眼圈。“我...我昨晚做了个噩梦...”她小声说，尾巴不安地缠住了你的手腕，“梦到天上裂开了一道黑色的缝，好多...好多没有脸的影子从里面掉了出来...”\n\n"
                    "你要怎么回复她？\n"
                    "1. 【只是个梦而已，别怕。】\n"
                    "2. 【我会保护你的。】\n"
                    "3. 【那些影子长什么样？】"
                )
            return # 结束handle()，等待receive()处理



# 如果没有触发彩蛋，就发送最终的签到消息并结束
    await matcher.finish(MessageSegment.at(user_id) + final_response)


# 这个 receive 处理器是专门用来接收上面 pause() 之后的回复的
@signin_matcher.receive()
async def signin_receive(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    choice = event.get_plaintext().strip()
    step = state.get("step")

    unlocked = user_data.get('unlocked_memories', [])
    
# 回忆#1 的选项
    if step == "memory_1_choice":
        if "1" in choice: # 选项1
            new_favor = user_data.get('favorability', 0) + 5
            if "memory_1" not in unlocked: unlocked.append("memory_1")
            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'unlocked_memories': unlocked})
            await matcher.finish("年年：“嗯...躲在温暖的‘窝’里，听着外面的雨声...确实很安心。”\n【她似乎很认同你的说法，并解锁了一段关于“安心”的回忆。】(好感度+5)")
        elif "2" in choice: # 选项2
            new_favor = user_data.get('favorability', 0) + 10
            if "memory_1" not in unlocked: unlocked.append("memory_1")
            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'unlocked_memories': unlocked})
            await matcher.finish("年年愣了一下，尾巴尖轻轻晃动：“我...不知道...只是一种感觉...不过，谢谢你愿意听我说。”\n【你似乎触碰到了年年内心的柔软之处，她对你更加信赖了。】(好感度+10)")
        elif "3" in choice: # 选项3
            new_favor = user_data.get('favorability', 0) - 5
            update_user_assets_hybrid(user_id, {'favorability': new_favor})
            await matcher.finish("年年：“...哦。” (她低下头，不再说话了)\n【你简单的话语似乎让她有些失落。】(好感度-5)")
        else:
            await matcher.reject("请输入 1, 2, 或 3 来选择你的回复哦。")

    # 回忆#2 的选项
    if step == "memory_2_choice":
        if "1" in choice: # 选项1
            new_favor = user_data.get('favorability', 0) - 5
            update_user_assets_hybrid(user_id, {'favorability': new_favor})
            await matcher.finish("年年：“我、我当然知道！不用你提醒！哼！” (她好像有点恼羞成怒，从主机上跳了下来)\n【她觉得你把她当成了什么都不知道的笨蛋。】(好感度-5)")
        elif "2" in choice: # 选项2
            new_favor = user_data.get('favorability', 0) + 10
            if "memory_2" not in unlocked: unlocked.append("memory_2")
            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'unlocked_memories': unlocked})
            await matcher.finish("年年闻言，身体放松了下来，发出满足的咕噜声：“嗯...最喜欢这种...又暖和、又能听到大家声音的地方了。”\n【你的温柔让她感到了前所未有的归属感，并解锁了关于“温暖”的回忆。】(好感度+10)")
        elif "3" in choice: # 选项3
            new_favor = user_data.get('favorability', 0) + 2
            update_user_assets_hybrid(user_id, {'favorability': new_favor})
            await matcher.finish("年年：“才、才不会！我的身体和你们不一样！...不过，谢谢提醒啦。”\n【她觉得你的关心有点笨拙，但还是心领了。】(好感度+2)")
        else:
            await matcher.reject("请输入 1, 2, 或 3 来选择你的回复哦。")
            
# 回忆#3 的选项
    if step == "memory_3_choice":
        if "1" in choice: # 选项1
            new_favor = user_data.get('favorability', 0) + 15
            if "memory_3" not in unlocked: unlocked.append("memory_3")
            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'unlocked_memories': unlocked})
            await matcher.finish("年年抬起头，眼睛亮晶晶地看着你：“嗯！” 她用力地点了点头，尾巴在身后开心地摇来摇去。\n【你的话语给了她巨大的肯定，她明白了这里就是她的归宿，并解锁了关于“陪伴”的最终回忆。】(好感度+15)")
        elif "2" in choice: # 选项2
            new_favor = user_data.get('favorability', 0) - 10
            update_user_assets_hybrid(user_id, {'favorability': new_favor})
            await matcher.finish("年年：“...是吗？可我还是觉得，现在这样更好。” 她的声音听起来有些勉强和失落。\n【她向你敞开心扉，你却否定了她的感受。】(好感度-10)")
        elif "3" in choice: # 选项3
            new_favor = user_data.get('favorability', 0) + 5
            if "memory_3" not in unlocked: unlocked.append("memory_3")
            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'unlocked_memories': unlocked})
            await matcher.finish("年年：“以前...就只是‘听着’，听着很多遥远的声音，但他们都不知道我...不像现在，我能和你们说话。”\n【你引导她说出了过去的感觉，让她对你更加敞开心扉。】(好感度+5)")
        else:
            await matcher.reject("请输入 1, 2, 或 3 来选择你的回复哦。")

# 回忆#4 的选项
    if step == "memory_4_choice":
        unlocked = user_data.get('unlocked_memories', [])
        if "1" in choice:
            new_favor = user_data.get('favorability', 0) + 3
            update_user_assets_hybrid(user_id, {'favorability': new_favor})
            await matcher.finish("年年：“...嗯。” 她虽然点了点头，但看起来还是有些不安。\n【你的安慰似乎效果有限，但她至少知道你在这里。】(好感度+3)")
        elif "2" in choice:
            new_favor = user_data.get('favorability', 0) + 15
            if "memory_4" not in unlocked: unlocked.append("memory_4")
            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'unlocked_memories': unlocked})
            await matcher.finish("年年听到你的话，身体一震，然后用力回握住你的手，仿佛抓住了救命稻草。“嗯...我相信你！”\n【你的承诺给了她巨大的安全感，她不再那么恐惧了，并解锁了关于“裂隙”的噩梦回忆。】(好感度+15)")
        elif "3" in choice:
            new_favor = user_data.get('favorability', 0) + 8
            if "memory_4" not in unlocked: unlocked.append("memory_4")
            update_user_assets_hybrid(user_id, {'favorability': new_favor, 'unlocked_memories': unlocked})
            await matcher.finish("年年：“我...我记不清了...它们没有固定的形状，就像...流动的墨水，或者电视没信号时的雪花...”她努力回忆着，看起来更加困惑了。\n【你对细节的探寻让她意识到你很重视她的梦境，这让她感到一丝安心。】(好感度+8)")
        else:
            await matcher.reject("请输入 1, 2, 或 3 来选择你的回复哦。")

# ---
# 指令: /我的信息
# ---
myinfo_matcher = on_command("我的信息", aliases={"我的状态", "查看信息"}, priority=5, block=True)
@myinfo_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    # 查看信息时检查小鱼干大亨成就。
    if user['fish_count'] > 5000:
        await grant_achievement(bot, event, user_id, "小鱼干大亨")

    # 1. 获取所有称号和基础昵称
    custom_title = user.get('custom_title') # 活动称号，如“爆钓王”
    investment_title = user.get('investment_title', '无') # 投资称号
    nickname = event.sender.card or event.sender.nickname

    # 2. 智能组合显示名称
    title_parts = []
    if investment_title and investment_title != "无":
        title_parts.append(f"【{investment_title}】")
    if custom_title:
        title_parts.append(f"【{custom_title}】")
    
    # 将所有头衔部分和昵称组合起来
    display_name = "".join(title_parts) + nickname

    achievements_count = len(user.get('achievements', []))
# 羁绊等级与升级计算
    favorability = user.get('favorability', 0)
    current_tier_title = "普通的二脚兽"
    next_tier_req = None
    
    # 按好感度门槛升序排列，确定下一关系阶段。
    sorted_tiers = sorted(RELATIONSHIP_TIERS.values(), key=lambda x: x['min'])
    for i, tier in enumerate(sorted_tiers):
        if tier['min'] <= favorability <= tier['max']:
            current_tier_title = tier['title']
            # 检查是否还有下一个好感度阶段
            if i + 1 < len(sorted_tiers):
                next_tier_req = sorted_tiers[i+1]['min'] - favorability
            break
            
    next_tier_info = f"距离下一阶段【{sorted_tiers[i+1]['title']}】还需 {next_tier_req} 点" if next_tier_req is not None else "羁绊已达满级，说好了永远不分离！"

# 面板 0 值无法 fallback 的漏洞
    total_days = user.get('total_signin_days', 0)
    consecutive_days = user.get('consecutive_signin_days', 0)
    # 强制继承逻辑：只要连续签到天数大于记录的总天数，面板展示直接继承连续签到天数
    if consecutive_days > total_days:
        total_days = consecutive_days

    response_text = (
        f"「{display_name}」的专属档案：\n"
        f"--------------------\n"
        f"🐟 小鱼干资产: {user['fish_count']} 条\n"
        f"❤️ 对年年的好感度: {favorability}\n"
        f"🏷️ 当前羁绊头衔: 【{current_tier_title}】\n"
        f"📈 关系升温进度: {next_tier_info}\n"
        f"🏆 已解锁成就: {achievements_count} 个\n"
        f"🕰️ 陪伴年年的时光: {total_days} 天\n"
        f"--------------------\n"
        f"（年年撇过头，甩了甩尾巴：“哼，才、才不是特意给你整理这些的！不过……你陪我的这 {total_days} 天，本小姐都有好好记在角落的日历上，一天都没有漏掉哦……”）"
    )

    # 调用每日任务更新
    update_task_progress(user_id, 'myinfo')

    # 智能小贴士
    smart_tip = ""
    # 根据用户状态，给出最合适的建议
    if user['fish_count'] < 50:
        smart_tip = "（小鱼干有点少呢，试试「/打工」或者「/钓鱼」吧！）"
    elif user['favorability'] < 20:
        smart_tip = "（年年对你的好感度不高呀，多「/投喂」点好吃的吧！）"
    elif user['fish_count'] > 1000:
        smart_tip = "（你的小鱼干好多！存到「/银行」里可以收利息哦！）"
    elif user['favorability'] > 100:
        smart_tip = "（年年好像很喜欢你，试试对她「/贴贴」？）"
    
    if smart_tip:
        response_text += f"\n\n{smart_tip}"

    if (user.get('favorability', 0) >= 1500 and
            not user.get('contract_hint_given', False) and
            random.random() < 0.25):
            
            user_name = event.sender.card or event.sender.nickname
            # 构造符合当前场景的提示文本
            hint_message = (
                f"\n\n（在你查看信息时，年年忽然凑到你耳边，用只有你们两人能听到的声音悄悄说：）\n"
                f"“呐，{user_name}...看到我们之间这么高的信赖，我就在想...也许...我们可以用它来做一件更了不起的事情哦...如果你想知道，就来找我「订立契约」吧...”"
            )
            # 将提示附加到即将发送的消息末尾
            response_text += hint_message
            
            # 持久化提示标记，避免重复提示
            update_user_assets_hybrid(user_id, {'contract_hint_given': True})


    await matcher.send(MessageSegment.at(user_id) + response_text)

# ---
# ---
# 投喂指令
# ---
MAX_FEED_COUNT = 1 # 每日投喂上限
feed_matcher = on_command("投喂", aliases={"喂"}, priority=5, block=True)

@feed_matcher.handle()
@log_item_stats # 加上装饰器
async def _(bot: Bot, event: MessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    item_text = args.extract_plain_text().strip()

    # 基础检查
    if not item_text:
        await matcher.finish("你要投喂年年什么东西呀？喵？ 指令格式： /投喂 [物品名称]")

    item = "".join(item_text.split())
    inventory = user.get('inventory', []) 


    # 每日投喂限制检查
    today_str = str(datetime.date.today())
    if user.get('last_feed_date') != today_str:
        user['daily_feed_count'] = 0
        user['last_feed_date'] = today_str
# 立即将重置后的计数和日期同步到数据库
        update_user_assets_hybrid(user_id, {
            'daily_feed_count': 0,
            'last_feed_date': today_str
        })
        # 更新内存中的数据，以便后续逻辑正确运行
        user = get_or_create_user(user_id) 

    # 变量初始化
    favor_change = 0
    cost = 0
    final_response = ""
    is_food = False # 用于判断是否是食物，以决定是否计入投喂次数
    transaction_successful = False 
    consume_daily_count = True # 默认情况下，成功的食物投喂会消耗次数

    
    # 步骤一：优先处理需要检查背包的特殊合成道具
    if item in CRAFTED_CONSUMABLES:
        if item in inventory:
            # 玩家拥有此道具，执行特殊逻辑
            inventory.remove(item) 
            consume_item(item, 1) 
            update_data = {'inventory': inventory}
            
            # 根据不同的特殊道具，定义不同的效果
            if item == "生命药水":
                favor_change = 20
                final_response = "（年年好奇地闻了闻，舔了一口后眼睛瞬间亮了起来，背后仿佛出现了开满鲜花的宇宙）呜喵？！这个...好好喝！感觉身体里充满了力量！你真是太好了！(开心地扑上来蹭了又蹭)"
            elif item == "附魔的毛线球":
                favor_change = 10
                final_response = "（年年看到了你送的特殊毛线球，开心地追逐玩耍起来，似乎能感受到里面蕴含的心意）这个玩具...我很喜欢！谢谢你！"
            
            # 统一更新好感度
            new_favor = user['favorability'] + favor_change
            update_data['favorability'] = new_favor
            final_response += f" (好感度 {'+' if favor_change > 0 else ''}{favor_change}，当前: {new_favor})"
            
            update_user_assets_hybrid(user_id, update_data)
            await matcher.finish(MessageSegment.at(user_id) + final_response)
            return # 确保处理完后直接结束，不进入后续逻辑
        else:
            # 玩家没有此道具，直接结束
            await matcher.finish(f"（年年歪着头看着你）...「{item}」？那是什么？听起来很厉害，但你好像没有这个东西哦。")
            return

    # 步骤二：如果不是特殊道具，再执行原有的常规投喂逻辑


    # 检查是否投喂主人或特殊人物
    if item in MASTER_NAMES:
        if user_id == MASTER_ID:
             await matcher.finish("主人不可以把自己喂给年年哦！年年会...会很困扰的！")
        else:
            await matcher.finish(MessageSegment.at(user_id) + "（立刻警惕起来，挡在你的面前）不许对我的主人动手动脚！他才不是食物！哼！")
        return
    if item in WANMIE_NAMES:
        wanmie_data = get_or_create_user(WANMIE_ID)
        wanmie_favor = wanmie_data.get('favorability', 0)
        if wanmie_favor > 50:
            await matcher.finish(MessageSegment.at(user_id) + f"呀，是「{item}」！年年很喜欢他哦！...但是...他这么大，年年也吃不下呀...（歪头）")
        elif wanmie_favor < 0:
            await matcher.finish(MessageSegment.at(user_id) + f"（警惕地护在你和「{item}」之间）你想对他做什么！他...他虽然有时候也挺讨厌的，但也不能吃掉！")
        else:
            await matcher.finish(MessageSegment.at(user_id) + f"诶？为什么要投喂「{item}」？年年不是很懂你的意思喵...")
        return

    # 每日食物投喂限制与自动喂食机
    is_food = item in GOOD_FOODS or item in BAD_FOODS
    if is_food and user.get('daily_feed_count', 0) >= MAX_FEED_COUNT:
        housing_info = user.get('housing', {})
        owned_furniture = get_active_furniture(housing_info)
        
        # 检查是否拥有自动喂食机
        if "自动喂食机" in owned_furniture:
            from plugins.housing import FURNITURE_CATALOG # 在需要时才导入，避免循环依赖
            # 检查是否触发效果
            if random.random() < FURNITURE_CATALOG["自动喂食机"]["effect"]["value"]:
                consume_daily_count = False # 本次不消耗次数
                await bot.send(event, message=MessageSegment.at(user_id) + "家里的【自动喂食机】突然“咔嗒”一声启动，掉出了一份零食，年年开心地吃掉了，因此没有占用今天的投喂次数！")
            else:
                # 如果没有触发效果，就还是吃饱了
                await matcher.finish(MessageSegment.at(user_id) + f"年年今天已经吃得很饱啦，但是家里的自动喂食机今天好像没动静...明天再来喂我吧！(每日上限: {MAX_FEED_COUNT}次)")
        else:
            # 如果根本没有喂食机，直接拒绝
            await matcher.finish(MessageSegment.at(user_id) + f"年年今天已经吃得很饱啦，明天再来喂我吧！(每日上限: {MAX_FEED_COUNT}次)")


    # Buff检查
    favor_multiplier = 1

    original_buffs = user.get('active_buffs', [])
    current_time = time.time()

    # 1. 清理掉所有已经过期的Buff
    valid_buffs = [b for b in original_buffs if isinstance(b, dict) and b.get('expires_at', 0) > current_time]

    # 2. 如果清理掉了任何Buff（列表变短了），就将干净的列表更新回数据库
    if len(valid_buffs) < len(original_buffs):
       original_buffs[:] = valid_buffs
       valid_buffs = original_buffs
       user['active_buffs'] = original_buffs
       update_user_assets_hybrid(user_id, {'active_buffs': original_buffs})
       print(f"[Buff清理] 已为用户 {user_id} 清理掉过期的Buff。")

    # 3. 使用清理后的、干净的 valid_buffs 列表来判断效果
    if any(b.get('name') == "双倍好感度猫条" for b in valid_buffs):
        favor_multiplier = 2

    recent_fed_items = user.get('recent_fed_items', [])
    fatigue_multiplier = 1.0
    fatigue_text = ""
    
    if item in GOOD_FOODS or item in BAD_FOODS:
        # 1. 查连续次数：从后往前查，看连续投喂了多少次当前物品
        consecutive_count = 0
        for past_item in reversed(recent_fed_items):
            if past_item == item:
                consecutive_count += 1
            else:
                break # 一旦中间穿插了别的食物，连续中断，立刻停止计数
                
        # 2. 查总频次：计算该物品在最近记录记忆窗口中总共出现了几次
        total_count = recent_fed_items.count(item)

        # 3. 综合判定惩罚 (优先级：连续3次 > 高频3次 > 连续2次)
        # 注意：此时当前物品还没加入列表，所以历史2次 + 本次 = 总体3次
        if consecutive_count >= 2:
            fatigue_multiplier = 0.1 # 加上本次是连续第 3 次及以上：衰减 90%
            fatigue_text = f"\n（年年看了看「{item}」，叹了口气：“呜...怎么连续老是吃这个啦，你想让本小姐变成挑食的胖猫吗？” 好感度收益降低90%）"
        elif total_count >= 2:
            fatigue_multiplier = 0.5 # 加上本次，5天内累计出现了 3 次及以上 (规避了连续判定，但依然高频)：衰减 50%
            fatigue_text = f"\n（年年拨弄了一下「{item}」，小声嘟囔：“又是这个呀...虽然好吃，但最近吃得也太频繁了吧...” 好感度收益降低50%）"
        elif consecutive_count == 1:
            fatigue_multiplier = 0.5 # 加上本次是连续第 2 次：衰减 50%
            fatigue_text = f"\n（年年嚼了嚼，小声嘟囔：“连续两顿都是「{item}」呀...稍微有点腻了呢...” 好感度收益降低50%）"

    if item in GOOD_FOODS:
        is_food = True
        cost, favor_gain, reply = GOOD_FOODS[item]
        if user['fish_count'] >= cost:
            consume_item("小鱼干", cost) # 记录小鱼干消耗

# 【应用疲劳衰减】（只对正向好感度衰减）
            favor_change = favor_gain * favor_multiplier
            if favor_change > 0:
                favor_change = max(1, int(favor_change * fatigue_multiplier))

            final_response = reply + fatigue_text
            transaction_successful = True # 交易成功
            # 加每日人气。
            # 只有在成功消耗小鱼干投喂时，才增加人气
            if isinstance(event, GroupMessageEvent):
                increase_daily_popularity(user_id, str(event.group_id))
            # ---

        else:
            final_response = f"诶？一个「{item_text}」要{cost}条小鱼干哦，你的小鱼干好像不够了！还差{cost - user['fish_count']}条。"
            is_food = False # 钱不够，不算一次成功的投喂
    
    elif item in BAD_FOODS:
        is_food = True
        cost, favor_loss, reply = BAD_FOODS[item] # 解包出 cost
        if user['fish_count'] >= cost: # 检查成本
            consume_item("小鱼干", cost) # 记录小鱼干消耗
            favor_change = favor_loss
            final_response = reply
            transaction_successful = True # 交易成功
            if isinstance(event, GroupMessageEvent):
                increase_daily_popularity(user_id, str(event.group_id))
        else: # 余额不足的逻辑
            final_response = f"诶？「{item}」居然也要{cost}条小鱼干...你的小鱼干好像不够了！还差{cost - user['fish_count']}条。"
            is_food = False


    elif item in TOYS:
        cost, favor_gain, reply = TOYS[item] # 解包出 cost
        if user['fish_count'] >= cost: # 检查成本
            favor_change = favor_gain * favor_multiplier
            final_response = reply
            transaction_successful = True # 交易成功
        else: # 余额不足的逻辑
            final_response = f"嗯？「{item}」需要花费{cost}条小鱼干才能买到哦，你的小鱼干好像不够了！还差{cost - user['fish_count']}条。"
        
    elif item == "自己":
        favor_change = 1 * favor_multiplier
        final_response = "诶？！要把你自己喂给年年嗎？年年、年年可不吃两脚兽的...不过，你的心意我收到啦！"

    
    elif item == "年年":
        await grant_achievement(bot, event, user_id, "我吃我自己")
        final_response = "（愣住）...你要把年年喂给年年？我们...会合体进化成什么新物种吗？"
    # ---
    
    else:
        final_response = f"这是什么东西呀？「{item_text}」...看起来怪怪的。年年先闻闻看...（小心翼翼）"

    # 数据更新与收尾
    update_data = {}  # 初始化本次更新数据。

    # 交易成功后才扣除小鱼干。
    if transaction_successful and cost > 0:
        update_data['fish_count'] = user['fish_count'] - cost
    
    if favor_change != 0:
        new_favor = user['favorability'] + favor_change
        update_data['favorability'] = new_favor
        final_response += f" (好感度 {'+' if favor_change > 0 else ''}{favor_change}，当前: {new_favor})"
    
    # 如果是一次有效的食物投喂，则增加计数
    if is_food and consume_daily_count:
        update_data['daily_feed_count'] = user.get('daily_feed_count', 0) + 1

    # 如果交易成功，则更新投喂次数统计
    if transaction_successful:
        fed_counts = user.get('fed_item_counts', {})
        fed_counts[item] = fed_counts.get(item, 0) + 1
        update_data['fed_item_counts'] = fed_counts

# 更新口味疲劳记忆列表
        if is_food:
            recent_fed_items.append(item)
            # 保持记忆队列长度为 5
            if len(recent_fed_items) > 5:
                recent_fed_items.pop(0)
            update_data['recent_fed_items'] = recent_fed_items

    
    # 只要有互动，就更新互动时间和数据库
    if final_response:
        # 如果是一次有效的食物投喂，则更新每日任务
        if is_food and cost <= user['fish_count']:
             update_task_progress(user_id, 'feed')

        # 读取昵称，兼容私聊缺少 card 的情况。
        sender_name = getattr(event.sender, 'card', None) or getattr(event.sender, 'nickname', '未知用户')
        update_last_interaction(
            user_id, sender_name, 'feed',
            str(event.group_id) if isinstance(event, GroupMessageEvent) else None,
        )
        
        # 统一更新数据库
        if update_data:
            # 确保日期也被更新
            update_data['last_feed_date'] = today_str
            update_user_assets_hybrid(user_id, update_data)
        
# 隔离需要群聊环境的触发事件
        # 由于玄学咒语揭示和成就广播底层强依赖群聊 (event.group_id)，
        # 必须确保只在群聊环境下触发它们，防止私聊投喂引发连带崩溃。
        if isinstance(event, GroupMessageEvent):
            
            # 1. 检查玄学咒语私聊
            if favor_change > 0:
                await check_and_reveal_secret_chant(bot, event, user_id)

            # 2. 检查所有关系与财富成就
            updated_user = get_or_create_user(user_id)
            new_favor = updated_user.get('favorability', 0)
            new_fish_count = updated_user.get('fish_count', 0)

            # 检查关系成就 (基于最新体系)
            if new_favor >= 0: await grant_achievement(bot, event, user_id, "暗中观察")
            if new_favor >= 100: await grant_achievement(bot, event, user_id, "看在食物的份上")
            if new_favor >= 300: await grant_achievement(bot, event, user_id, "勉强让你顺毛")
            if new_favor >= 500: await grant_achievement(bot, event, user_id, "允许触碰耳朵")
            if new_favor >= 800: await grant_achievement(bot, event, user_id, "划入领地")
            if new_favor >= 1001: await grant_achievement(bot, event, user_id, "放下防备")
            if new_favor >= 1226: await grant_achievement(bot, event, user_id, "贴贴依赖")
            if new_favor >= 1501: await grant_achievement(bot, event, user_id, "最后的底牌")
            if new_favor >= 1801: await grant_achievement(bot, event, user_id, "梦里的衣角")
            if new_favor >= 2501: await grant_achievement(bot, event, user_id, "专属例外")
            if new_favor >= 3501: await grant_achievement(bot, event, user_id, "绝对私有物")
            if new_favor >= 5001: await grant_achievement(bot, event, user_id, "永不丢下")

            if new_favor < 0: await grant_achievement(bot, event, user_id, "笨蛋讨厌鬼")
            if new_favor <= -50: await grant_achievement(bot, event, user_id, "莫挨老娘")
            if new_favor <= -300: await grant_achievement(bot, event, user_id, "超记仇")
            if new_favor <= -800: await grant_achievement(bot, event, user_id, "炸毛警告")
            if new_favor <= -3000: await grant_achievement(bot, event, user_id, "咬碎小饼干")
            
            # 检查财富成就 (梯度)
            if new_fish_count >= 1000:
                await grant_achievement(bot, event, user_id, "第一桶金")
            if new_fish_count >= 5000:
                await grant_achievement(bot, event, user_id, "小鱼干大亨")
            if new_fish_count >= 10000:
                await grant_achievement(bot, event, user_id, "万贯家财")
            if new_fish_count >= 20000:
                await grant_achievement(bot, event, user_id, "富可敌国")
            if new_fish_count >= 50000:
                await grant_achievement(bot, event, user_id, "富甲一方")
            if new_fish_count >= 100000:
                await grant_achievement(bot, event, user_id, "金库之主")
            if new_fish_count >= 500000:
                await grant_achievement(bot, event, user_id, "行走的天灾鱼")
            if new_fish_count >= 1000000:
                await grant_achievement(bot, event, user_id, "鱼干之神")
            if new_fish_count == 0:
                await grant_achievement(bot, event, user_id, "破产")

            # 检查投喂专属成就
            item_info = {} # 临时创建一个字典，方便下面检查
            if item in GOOD_FOODS:
                item_info['quality'] = "传说" if GOOD_FOODS[item][1] >= 15 else "普通" # 简单定义品质
            if item in BAD_FOODS:
                item_info['type'] = "dark_cuisine"

            if item_info.get('quality') == "传说":
                await grant_achievement(bot, event, user_id, "慷慨的投喂者")
            if item_info.get('type') == "dark_cuisine":
                await grant_achievement(bot, event, user_id, "好奇心害死猫")
            if item in ["火药", "C4炸药", "刀子", "硫酸", "敌敌畏", "核弹"]:
                await grant_achievement(bot, event, user_id, "危险分子")

            # 美食家成就 (fed_item_history': [])
            fed_items = updated_user.get('fed_item_history', [])
            # 使用 transaction_successful 作为判断依据
            if transaction_successful and item not in fed_items:
                fed_items.append(item)
                update_user_assets_hybrid(user_id, {'fed_item_history': fed_items})
                # 美食家成就的判断逻辑保持不变，但现在也计入黑暗料理了
                if len(fed_items) >= 10:
                    await grant_achievement(bot, event, user_id, "美食家")

# 重新获取可能在上面流程中更新的用户数据（用于契约提示判定）
        updated_user = get_or_create_user(user_id)

    # 定义契约提示的门槛
    CONTRACT_HINT_THRESHOLD = 1000
    old_favor = user['favorability'] # 投喂前的好感度
    new_favor = updated_user.get('favorability', 0) # 投喂后的好感度


    # 条件1: 当前好感度达到门槛
    # 玩家尚未收到契约提示
    # 条件3: 增加一个随机概率，让提示的出现更自然、更像彩蛋
    if (new_favor >= CONTRACT_HINT_THRESHOLD and
            not updated_user.get('contract_hint_given', False) and 
            random.random() < 0.25): # 25%的触发概率

            # 先发送投喂结果，再发送记忆线索。
            await bot.send(event, message=MessageSegment.at(user_id) + final_response)
            await asyncio.sleep(2) # 稍作停顿，营造氛围

            # 构造充满神秘感的线索
            hint_message = (
                "（在你准备离开时，年年忽然拉住了你的衣角，她没有看你，而是仰望着想象中的星空，用一种近乎呢喃的声音轻声说：）\n\n"
                "“我们的‘信赖’...好像已经快要满溢出来了...”\n"
                "“我感觉...我们之间的联系，已经强大到可以触及命运本身了...”\n"
                "“如果...我是说如果...我们愿意用一份神圣的‘契约’，将我们最宝贵的这份‘信赖’作为祭品...或许，就能向星空许下一个真正的、能够引发奇迹的愿望...”\n\n"
                "（她说完，脸颊微红地松开了手，假装什么都没发生过。但你似乎明白了什么。）"
            )
            
            # 发送后立即保存标记，避免重复提示
            update_user_assets_hybrid(user_id, {'contract_hint_given': True})
            print(f"[契约线索系统] 已向玩家 {user_id} 发送了初次契约提示。")

            # 使用 matcher.finish 来发送最后一条消息并结束交互
            await matcher.finish(MessageSegment.at(user_id) + hint_message)
            return 


    # 添加情景提示
    if favor_change > 0 and random.random() < 0.3:
        hints = [
            "「/年年看我」可以发现她对你的新印象哦！",
            "好感度高了之后，试试「/贴贴」会不会有惊喜？",
            "和年年关系好了，在「/探险」时她会更愿意帮你哦！",
            "（你解锁的投喂品已经记录在「/年年食谱」里了哦！去看看吧！）",
            "好感度达到一定程度，可以从年年那里「/借钱」哦，利息超低的！"
        ]
        final_response += f"\n（年年提示：{random.choice(hints)}）"

    await matcher.send(MessageSegment.at(user_id) + final_response)



# ---
# 指令: /贴贴 (高好感度专属)
# ---
tietie_matcher = on_command("贴贴", priority=5, block=True)
@tietie_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    if user['favorability'] >= 100:
        # 好感度足够，触发亲密互动
        responses = [
            "（顺从地靠过来，把头埋在你的怀里，发出了满足的咕噜声）...嗯...最喜欢你了...",
            "（脸颊微红，主动蹭了蹭你的脸颊）...只、只可以一下下哦...",
            "（尾巴缠上了你的手臂，身体也紧紧地贴了过来）嘿嘿，就知道你最好了~",
            "呜哇...（被你的动作吓了一跳，但很快就放松下来，任由你抱着）...你的身上...有好闻的味道...",
        ]
        # 如果是主人，有专属回复
        if user_id == MASTER_ID:
            responses.append("主人~（跳进主人怀里，用脸颊蹭来蹭去）最喜欢和主人贴贴了！")
        
        await matcher.send(MessageSegment.at(user_id) + random.choice(responses))
    else:
        # 好感度不足，触发傲娇拒绝
        responses = [
            "谁、谁要和你贴贴啊！不许随便碰我！笨蛋！",
            "（立刻后退一步，警惕地看着你）你、你想干嘛！我可要叫了哦！",
            "哼，别以为这样就能讨好我，我才不会上当呢！",
            "只有小鱼干才能让我考虑一下...哼！",
        ]
        await matcher.send(MessageSegment.at(user_id) + random.choice(responses))


# ---
# 安抚年年，消耗好感度。
# ---
soothe_matcher = on_command("安抚年年", aliases={"哄哄年年"}, priority=5, block=True)
@soothe_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    # 从通用模块导入心情变更函数
    from common.bot_helpers import change_mood_temporarily
    
    # 定义需要被安抚的负面心情
    SOOTHABLE_MOODS = ["烦躁", "愤怒", "不安", "嫉妒", "伤感"]
    
    current_mood = bot_state.get("current_mood", "平静")
    from common.mood_policy import active_mood_lock
    lock = active_mood_lock(bot_state)
    if lock and lock["mood"] != "平静":
        await matcher.finish(
            f"（年年知道你在安慰她，但【{lock['reason']}】不是一句话就能抹去的。"
            "她轻轻靠近了一点；好感度没有消耗，伤感锁也不会被解除。）"
        )
        return
    
    if current_mood not in SOOTHABLE_MOODS:
        await matcher.finish("（年年看起来心情还不错，她歪着头看着你，不明白你为什么要安抚她。）")
        return

    FAVOR_COST = 25 # 每次安抚消耗25点好感度
    
    if user['favorability'] < FAVOR_COST:
        await matcher.finish(f"（你试图安慰年年，但她似乎感觉不到你的心意...也许是你们的羁绊还不够深厚吧。需要{FAVOR_COST}点好感度才能安抚她哦。）")
        return
        
    # 执行安抚
    new_favor = user['favorability'] - FAVOR_COST
    update_user_assets_hybrid(user_id, {'favorability': new_favor})
    
    # 异步执行心情变更，让她恢复平静30分钟
    # 这会让她在接下来30分钟内不再随机变成坏心情
    asyncio.create_task(change_mood_temporarily("平静", 30))

    await grant_achievement(bot, event, user_id, "情绪操控师")
    
    soothe_lines = [
        "“哼...看在你这么有诚意的份上，本猫娘就...就暂时不生气了。下、下次不许再惹我了！”",
        "（年年感受到你的关心，身上的怒气渐渐消散，她低下头，小声说：）“...谢谢你。有你在，感觉...好多了。”",
        "“好吧好吧，知道啦，你最好了...”（年年蹭了蹭你的手，把脸埋进你的掌心，坏心情似乎都被你的温柔融化了。）"
    ]
    
    response = (
        f"{random.choice(soothe_lines)}\n\n"
        f"（你消耗了【{FAVOR_COST}】点好感度，成功安抚了年年，她的心情恢复了【平静】。）"
    )
    await matcher.finish(MessageSegment.at(user_id) + response)

# 年年食谱
# ---

cookbook_matcher = on_command("年年食谱", aliases={"投喂菜单", "解锁菜单"}, priority=5, block=True)
@cookbook_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    
    fed_items = user.get('fed_item_history', [])
    
    sender_name = event.sender.card or event.sender.nickname
    
    if not fed_items:
        await matcher.finish(MessageSegment.at(user_id) + f"「{sender_name}」，你的食谱还是空白的哦！快用「/投喂 [物品名]」来探索年年喜欢的（或讨厌的）东西吧！")
        return

    # 按类别整理已解锁的物品
    unlocked_good = []
    unlocked_bad = []
    unlocked_toys = []

    # 从用户数据中读取投喂次数的统计字典
    fed_counts = user.get('fed_item_counts', {})

    for item_name in fed_items:
        # 获取当前物品的投喂次数
        count = fed_counts.get(item_name, 0)
        
        if item_name in GOOD_FOODS:
            cost = GOOD_FOODS[item_name][0]
            # 在显示文本中加入次数
            unlocked_good.append(f"  - {item_name} (需 {cost}🐟) [已投喂: {count}次]")
        elif item_name in BAD_FOODS:
            cost = BAD_FOODS[item_name][0]
            # 在显示文本中加入次数
            unlocked_bad.append(f"  - {item_name} (需 {cost}🐟) [已投喂: {count}次]")
        elif item_name in TOYS:
            cost = TOYS[item_name][0]
            # 在显示文本中加入次数
            unlocked_toys.append(f"  - {item_name} (需 {cost}🐟) [已投喂: {count}次]")
    
    # 构建最终回复消息
    response_text = f"「{sender_name}」的年年投喂秘籍：\n--------------------\n"
    
    if unlocked_good:
        response_text += "--- 😋 美味佳肴 ---\n"
        response_text += "\n".join(unlocked_good) + "\n\n"
        
    if unlocked_toys:
        response_text += "--- 🧸 有趣玩具 ---\n"
        response_text += "\n".join(unlocked_toys) + "\n\n"
        
    if unlocked_bad:
        response_text += "--- 🤢 黑暗料理 ---\n"
        response_text += "\n".join(unlocked_bad) + "\n\n"
        
    response_text += "--------------------\n继续探索，解锁更多互动吧！"
    
    await matcher.send(MessageSegment.at(user_id) + response_text)

wish_to_stars = on_command("向星空许愿", aliases={"许愿"}, priority=5, block=True)

@wish_to_stars.handle()
@log_item_stats # 添加装饰器以追踪道具流通
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user_data = get_or_create_user(user_id)
    inventory = user_data.get('inventory', [])

    # 三件法则组件同在时，隐藏创世事件拥有绝对优先级。
    # 即使其他献礼尚未齐全，也先显示创世缺口，不让普通星象图检查
    # 或随机奖池把这条长期目标覆盖掉。
    time_wheel_components = {
        "沉睡的岁月轮毂", "错位的星轨齿轮", "悖论的游丝指针"
    }
    if time_wheel_components <= set(inventory) and "时光之轮" not in inventory:
        hidden_hour = datetime.datetime.now().hour
        if not (20 <= hidden_hour or hidden_hour <= 4):
            await matcher.finish("现在不是夜晚，星辰之力尚弱，无法回应你的许愿。请在晚上8点之后再来吧！")
            return
        try:
            time_wheel_text = get_service("handle_time_wheel_wish")(user_id)
        except RuntimeError:
            time_wheel_text = None
        if time_wheel_text:
            await matcher.finish(time_wheel_text)
            return

    # 前置检查 (完全保留)
    if "完整的星象图" not in inventory:
        await matcher.finish("你还没有【完整的星象图】，无法向星空许愿哦。")
        return

    current_hour = datetime.datetime.now().hour
    if not (20 <= current_hour or current_hour <= 4):
        await matcher.finish("现在不是夜晚，星辰之力尚弱，无法回应你的许愿。请在晚上8点之后再来吧！")
        return

    # 许愿事件池
    wish_events = [
        {
            "id": "starfall_shower",
            "text": "你展开星象图，它化作无数光点飞向夜空！突然，一场壮丽的流星雨划破天际，其中一颗燃烧着金色火焰的流星直直坠落在你面前！",
            "reward_type": "currency",
            "value": random.randint(7777, 25000),
            "reward_text": "流星熄灭后，留下一个装满了小鱼干的陨铁箱！【你获得了 {value} 条小鱼干！】"
        },
        {
            "id": "stardust_gift",
            "text": "你对星空许下了关于“好运”的愿望。作为回应，夜空中最亮的那颗星闪烁了一下，一捧闪闪发光的星屑如雪花般飘落，被你小心翼翼地收了起来。",
            "reward_type": "item_bundle",
            "value": [("幸运星屑", 10)],
            "reward_text": "这些星屑似乎蕴含着纯粹的幸运，或许能在关键时刻派上用场。【你获得了「幸运星屑」x10！】"
        },
        {
            "id": "niannian_memory",
            "text": "星图的光芒笼罩了年年，她的眼神变得迷离。她轻声说：“我好像……想起来了……在很久很久以前，我用这个铃铛，为迷路的孩子指引回家的路……”",
            "reward_type": "item_bundle",
            "value": [("破邪猫铃", 5)],
            "reward_text": "一束星光在年年手中凝聚，化作五枚古朴的铃铛。【你获得了全新的守护信物：「破邪猫铃」x5！】"
        },
        {
            "id": "void_rift",
            "text": "星图的力量过于强大，撕开了一道小小的虚空裂隙！一只传说级别的【畸变之眼】从中窥探，但它似乎被星光灼伤，发出一声尖啸后便退回了裂隙，只留下最纯粹的能量结晶。",
            "reward_type": "item_bundle",
            "value": [("暗影晶体", 1500), ("混沌之核", 100)],
            "reward_text": "裂隙缓缓闭合，原地留下了大量危险又珍贵的材料！【你获得了「暗影晶体」x1500 和「混沌之核」x100！】"
        },
        {
            "id": "cosmic_whale",
            "text": "夜空中，一头由星尘组成的巨大鲸鱼缓缓游过，它注意到了你的祈愿，并对你眨了眨眼睛。一大片闪耀着宇宙光辉的鳞片从它身上飘落，悄然落入你的手中。",
            "reward_type": "item_bundle",  
            "value": [("遗落的星辉", 20)],  
            "reward_text": "这些鳞片充满了纯净的能量，似乎是强化神器的关键材料库。【你获得了传说材料：「遗落的星辉」x20！】"
        },
        {
            "id": "divine_immunity_ticket",
            "text": "天空中忽然传来一阵沉闷的雷鸣，年年吓得连手里的小鱼干都掉在了地上。她耳朵瞬间平贴，瑟瑟发抖地钻进你的怀里死死揪住你的衣服：“呜……不要打雷……以前流浪的时候，每次打雷都找不到躲雨的地方……” 星图散发出温柔的微光，像屏障一样隔绝了雷声。渐渐地，10张散发着温暖金光的纸券飘落下来。年年悄悄睁开一只眼睛，小声嘟囔着：“这是……能挡下所有责罚的护身符？你这家伙，干嘛对星星许这么沉重的愿望啊……我、我才不需要你这样保护呢！不过……谢谢你。”",
            "reward_type": "item_bundle",
            "value": [("神罚豁免券", 10)],
            "reward_text": "你获得了对抗天意的特权。【你获得了传说道具：「神罚豁免券」x10！】"
        },
        {
            "id": "fallen_starlight_shower",
            "text": "你虔诚的愿望引来了星辰的共鸣，夜空中降下一场璀璨的光雨。你伸出手，接住了其中最明亮的十颗星辰。",
            "reward_type": "item_bundle",
            "value": [("遗落的星辉", 10)],
            "reward_text": "光芒散去，十颗【遗落的星辉】正在你的掌心静静闪耀！【你获得了「遗落的星辉」x10！】"
        },
        {
            "id": "dimensional_safe",
            "text": "前方的空间如同碎玻璃般剥落，显露出一个连接着异次元空间的金属箱子。年年惊讶地瞪大了眼睛：“这、这是星界旅商才有的东西！它能把东西藏进谁也找不到的虚空里！”",
            "reward_type": "item",
            "value": "次元保险箱",
            "reward_text": "空间的法则被你撕裂了一角。【你获得了特殊储物道具：「次元保险箱」！】"
        },
        {
            "id": "hellfire_enchant_stone",
            "text": "星空被暗红色的魔焰点燃，十颗燃烧着硫磺与毁灭气息的石头砸落。年年吓得退后了好几步：“呜……好烫！这是地狱里的火！感觉碰到一下连灵魂都会被烧成灰烬！”",
            "reward_type": "item_bundle",
            "value": [("地狱火附魔石", 10)],
            "reward_text": "地狱的魔焰为你所用。【你获得了传说附魔材料：「地狱火附魔石」x10！】"
        },
        {
            "id": "hourglass_of_time",
            "text": "周围的风突然停滞了，星辰的轨迹也倒退了一瞬。3个由失落时光碎片构成的古老沙漏静静悬浮在你面前。年年好奇地用爪子碰了碰：“里面的沙子，流动的方向好像和普通沙漏是反的？感觉……能让人回到过去，弥补遗憾呢。”",
            "reward_type": "item_bundle",
            "value": [("时间的沙漏", 3)],
            "reward_text": "时间法则的结晶响应了你的呼唤。【你获得了传说材料：「时间的沙漏」x3！】"
        },
        {
            "id": "cosmic_bank_error",
            "text": "一颗银色的流星划过，但它的轨迹看起来有点歪歪扭扭。它在你面前急刹车，掉下一个沉重的钱袋和一张纸条，然后匆匆飞走了。纸条上写着：星际银行支付错误，超光速配送费不予退还。",
            "reward_type": "item_and_currency_bundle",
            "value": {"item": "一张来自星际银行的错账单", "currency": 20000},
            "reward_text": "这似乎是一笔本不属于你的横财！【你获得了 20000 条小鱼干和纪念品「一张来自星际银行的错账单」！】"
        },
        {
            "id": "moon_blessing",
            "text": "月亮的光辉突然变得格外明亮，温柔的月光洒在你和年年身上，洗去了你们的疲惫，也为你们的武器和工具带来了祝福。",
            "reward_type": "buff",
            "value": {"name": "月神之眷", "duration": 21600, "description": "在接下来的6小时内，钓鱼和净化裂隙的收益大幅提升。"},
            "reward_text": "【你获得了持续6小时的祝福Buff：「月神之眷」！】"
        },
        {
           "id": "god_trial",
            "text": "“凡人，你渴望力量吗？”一个威严的声音从星海深处传来。夜空中浮现出一只巨大的金色猫瞳，凝视着你。在它的注视下，你感觉自己的潜能被激发了！",
            "reward_type": "item_bundle",
            "value": [("真·猫神的祝福", 10)], # 【数量增加】
            "reward_text": "十道金光注入你的体内，你感觉自己能挑战一切！【你获得了终极许愿道具：「真·猫神的祝福」x10！】"
        },
        {
            "id": "constellation_gift",
            "text": "天上的星星开始重新排列，组成了一只正在追逐毛线球的猫咪星座！它似乎很喜欢你，从天上丢下来一个由星光编织的包裹。",
            "reward_type": "item_bundle",
            "value": [("幸运四叶草饼干", 5), ("鱼王面包", 5)], # 【数量增加】
            "reward_text": "包裹里是两件能带来好运的珍品！【你获得了「幸运四叶草饼干」x5 和「鱼王面包」x5！】"
        },
        {
            "id": "dream_seed",
            "text": "流星在你面前停下，它们并非实体，而是由梦境构成的种子。它们似乎在邀请你，去培育属于你和年年的美梦。",
            "reward_type": "item_bundle",
            "value": [("破碎的梦境碎片", 10)],
            "reward_text": "【你获得了稀有强化材料：「破碎的梦境碎片」x10！】（年年说：用它可以让我们的信物变得更强哦！）"
        },
        {
            "id": "black_cat_express",
            "text": "一只骑着扫帚的黑猫快递员突然从夜空中飞下，急匆匆地将一个巨大的箱子丢给你，并说：“您的许愿订单已送达，五星好评哦亲！”然后瞬间消失不见。",
            "reward_type": "item",
            "value": "豪华猫爬架",
            "reward_text": "你打开箱子，发现里面竟然是一套全新的豪华家具！【你获得了家具：「豪华猫爬架」！】"
        },
        {
            "id": "aegis_fragment",
            "text": "在你前方的夜空中，一个由群星组成的盾牌星座闪耀了一下，其中三颗星辰悄然黯淡，化作三道银光坠落。它们落在你手中，依然带着星辰的余温和守护的意志。",
            "reward_type": "item_bundle",
            "value": [("守护之心围巾·改", 3)],
            "reward_text": "年年认出了它：“这是‘天猫座神盾’的碎片...它会像星辰一样，默默守护着你。”【你获得了强化防具信物：「守护之心围巾·改」x3！】"
        },
        {
            "id": "dragon_alchemy",
            "text": "星图的光芒惊动了沉睡于云层之上的巨龙。它睁开黄金般的瞳孔，对你的勇气表示赞许，并从口中吐出数颗蕴含着强大力量的宝珠，它们分别是龙鳞、生命与混沌的凝结体。",
            "reward_type": "item_bundle",
            "value": [("龙之鳞", 3), ("生命药水", 3), ("混沌催化剂", 10)],
            "reward_text": "这三样东西似乎可以融合在一起，锻造出传说中的秘药！【你获得了顶级炼金材料：「龙之鳞」x3、「生命药水」x3、「混沌催化剂」x10！】"
        },
        {
            "id": "fate_thread",
            "text": "星空仿佛变成了一块巨大的织布，一位看不清面容的女神正在其上编织着命运。她注意到了你，微笑着从织机上剪下几段丝线。丝线飘落，缠绕在你的指尖。",
            "reward_type": "item_bundle", 
            "value": [("命运的丝线", 5)],   
            "reward_text": "这些丝线闪耀着七彩的光芒，能让你在关键时刻多次抓住好运。【你获得了特殊道具：「命运的丝线」x5！】（年年说：用它或许能改变扭蛋机里的结果...）"
        },
        {
            "id": "astral_invitation",
            "text": "星图在你手中化为三张闪耀的邀请函，上面的文字不断变化，最终指向了一个遥远而神秘的时空坐标。",
            "reward_type": "item_bundle",
            "value": [("星界旅商的邀请函", 3)],
            "reward_text": "邀请函上散发着星辰的气息，似乎能将你的意愿传递给那位神秘的旅者。【你获得了特殊道具：「星界旅商的邀请函」x3！】"
        },
        {
            "id": "dream_sandglass",
            "text": "在你虔诚的祈祷下，星空仿佛静止了。一粒尘埃从遥远的星云中飘落，它在你面前汇聚、旋转、凝固，最终化作一个晶莹剔透、流淌着梦幻光沙的沙漏。",
            "reward_type": "item",
            "value": "梦境沙漏",
            "reward_text": "年年震惊地捂住了嘴：“这、这是…传说中的【梦境沙漏】！我只在最古老的梦里见过它…”\n【你获得了足以扭曲时间的传说级道具：「梦境沙漏」！】"
        },
        {
            "id": "wrong_number",
            "text": "你的愿望似乎被发送到了一个错误的地址。群星之间，一个由无数扭曲几何构成的巨大阴影回应了你，它的低语直接在你脑中响起，让你头痛欲裂。",
            "reward_type": "favorability_change", # 事件类型
            "value": -10,
            "reward_text": "年年惊恐地炸着毛躲到了你的身后，似乎也感受到了那股寒意。【你窥见了不应目睹之物，年年对你的好感度降低了10点，作为你让她也感到害怕的代价！】"
        },
        {
            "id": "celestial_omen",
            "text": "你向星空许下的愿望似乎过于宏大，整个天空都为之共鸣！一颗巨大的彗星拖着金色的尾迹，缓慢地划过天际，所有目睹此景的人都感受到了一股暖流。",
            "reward_type": "world_event", # 世界事件奖励
            "value": {"name": "黄金彗星之夜", "duration": 3600},
            "reward_text": "你的祈愿引发了天之征兆！【世界事件：黄金彗星之夜已触发，将持续一小时！】（效果：在此期间，本群所有成员通过「/打工」获得的小鱼干收益提升50%！）"
        },
        {
            "id": "starlight_forge",
            "text": "群星汇聚成一条银河，在你面前奔流。两把由纯粹星光构成的锤子在河中反复敲打，最终锻造出两柄闪耀着净化光辉的利刃，并自动飞入了你的背包。",
            "reward_type": "item_bundle",
            "value": [("净化的猫爪刃", 2)],
            "reward_text": "这是能斩断邪恶与混沌的武器，是星辰对你的馈赠。【你获得了武器信物：「净化的猫爪刃」x2！】"
        },
        {
            "id": "cthulhu_protected_gift",
            "text": "星图在你手中化为灰烬，一股不祥的预感攫住了你的心脏。夜空中，一道裂隙被撕开，并非星辰，而是某种不可名状的混沌。两根蠕动的、散发着疯狂气息的触须从裂隙中伸出，径直朝你而来！",
            "reward_type": "item_bundle",
            "value": [("克苏鲁的触须", 2)],
            "reward_text": "就在你以为理智即将崩溃的瞬间，你与年年之间深厚的羁绊与你许愿时纯粹的善意化作了一道温暖的光芒，形成了一道圣洁的屏障！光芒净除了触须上的混沌气息，只留下了纯粹的、来自异界的物质。触须掉落在你面前，不再扭动。\n【你与年年间的羁绊保护了你免受疯狂的侵蚀，你获得了「克苏鲁的触须」x2！】"
        },
        {
            "id": "gardening_miracle",
            "text": "银色的月光汇聚成流，如同天河之水般倾泻而下，最终全部注入了你的背包。你的背包散发着泥土的芬芳和生命的气息。",
            "reward_type": "item_bundle",
            "value": [("月神的眼泪", 5), ("混沌催化剂", 5)],
            "reward_text": "这是来自月亮女神的馈赠，能让你的花园发生奇迹。【你获得了园艺道具：「月神的眼泪」x5 和「混沌催化剂」x5！】"
        },
        {
            "id": "eldritch_glowing_seed",
            "text": "星空的裂缝中渗出暗红色的微光，仿佛有某种不可名状的血肉在蠕动。一颗散发着诡异微光、带有微弱脉搏跳动的种子掉了下来。年年吓得尾巴上的毛全炸开了，瑟瑟发抖地躲在你身后：“呜……这东西感觉好恶心，它、它好像有生命一样在看着我们……”",
            "reward_type": "item",
            "value": "发光的神秘种子",
            "reward_text": "理智在疯狂边缘试探，但你获得了不可名状的奇物。【你获得了特殊道具：「发光的神秘种子」！】"
        },
        {
            "id": "world_destruction_manuscript",
            "text": "满天繁星似乎都在嘲笑世界的脆弱，一张张被揉得皱巴巴的纸团随着诡异的冷风飘落，上面用癫狂的字迹写满了毁灭的预言。年年看到它，眼泪吧嗒吧嗒地掉了下来，紧紧抓住你的衣角：“不要……明明还要一起吃好多好多小鱼干的，我不要这个结局……”",
            "reward_type": "item_bundle",
            "value": [("被揉皱的“世界毁灭”原稿", 10)],
            "reward_text": "拒绝悲剧的强烈愿望将化作终极的奇迹。【你获得了奇迹级消耗品：「被揉皱的“世界毁灭”原稿」x10！】"
        },
        {
            "id": "starlight_cache",
            "text": "星图的光芒在空中汇聚，形成了一颗纯净的星辰。它缓缓降落，在你面前碎裂开来，散发出耀眼的光芒和纯粹的能量。",
            "reward_type": "item_bundle",
            "value": [("遗落的星辉", 25), ("混沌催化剂", 10)],
            "reward_text": "光芒散去后，原地留下了数种珍贵的裂隙材料！【你获得了「遗落的星辉」x25 和「混沌催化剂」x10！】"
        },
        {
            "id": "aegis_of_stars",
            "text": "夜空中的群星似乎听到了你对‘守护’的渴望，它们汇聚成一面巨大的盾牌星座。星座的核心化作一道流光坠入你的手中，带着星辰的重量与温度。",
            "reward_type": "item",
            "value": "星辰壁垒胸甲",
            "reward_text": "流光散去，一件闪耀着星辉的胸甲静静地躺在你手中。【你获得了神话防具：「星辰壁垒胸甲」！】"
        }
    ]

    # 【聆星祈愿匣】是星空许愿的一次性门槛奖励。
    # 已经拥有后不再进入个人奖池，避免抽到无法继续使用的重复匣子。
    if "聆星祈愿匣" not in inventory:
        wish_events.append({
            "id": "listening_star_prayer_box",
            "text": "完整的星象图忽然从你掌心升起，八道星轨逐一亮起。最后，那颗一直沉默的“聆听之星”轻轻眨了眨眼，把所有微光收进了一只深蓝色木匣。",
            "reward_type": "item",
            "value": "聆星祈愿匣",
            "reward_text": "年年慌忙抱住从星光里落下的木匣，耳朵贴在匣盖上听了好一会儿，才红着脸递给你：“它说……以后愿意替你收好那些没说出口的愿望。才、才不是本小姐帮你求来的喵！”\n【你获得了「聆星祈愿匣」！】\n（现在可以使用「/祈愿兑换 道具名 数量」将道具换成祈愿札。）"
        })

    # 2. 消耗星象图并选择一个随机事件
    inventory.remove("完整的星象图")
    consume_item("完整的星象图", 1) # 记录消耗
    chosen_event = random.choice(wish_events)

    # 3. 初始化回复和数据载荷
    response_text = chosen_event["text"] + "\n\n"
    reward_type = chosen_event["reward_type"]
    reward_value = chosen_event["value"]
    update_data = {'inventory': inventory}
    
    # 根据事件类型发放奖励
    if reward_type == "currency":
        user_data['fish_count'] += reward_value
        produce_item("小鱼干", reward_value)
        update_data['fish_count'] = user_data['fish_count']
    
    elif reward_type == "item":
        # 特殊处理家具
        if reward_value == "豪华猫爬架" and 'FURNITURE_CATALOG' in globals(): # 检查家具数据是否存在
            housing_info = user_data.get('housing', {})
            if housing_info and housing_info.get('type'):
                owned_furniture = housing_info.get('furniture', [])
                if reward_value not in owned_furniture:
                    owned_furniture.append(reward_value)
                    housing_info['furniture'] = owned_furniture
                    comfort_gain = FURNITURE_CATALOG[reward_value]['comfort']
                    housing_info['comfort_level'] = housing_info.get('comfort_level', 0) + comfort_gain
                    update_data['housing'] = housing_info
                    chosen_event["reward_text"] += f" (家园舒适度 +{comfort_gain}!)"
                else:
                    user_data['fish_count'] += 3000
                    produce_item("小鱼干", 3000)
                    update_data['fish_count'] = user_data['fish_count']
                    chosen_event["reward_text"] = "你已经有【豪华猫爬架】了，星光自动为你转换成了 3000 条小鱼干！"
            else:
                user_data['fish_count'] += 4000
                produce_item("小鱼干", 4000)
                update_data['fish_count'] = user_data['fish_count']
                chosen_event["reward_text"] = "你还没有家，星光只好把【豪华猫爬架】换成了 4000 条小鱼干给你！"
        else: # 普通道具
            inventory.append(reward_value)
            produce_item(reward_value, 1)

    elif reward_type == "item_bundle":
        for item_name, quantity in reward_value:
            produce_item(item_name, quantity)
            for _ in range(quantity):
                inventory.append(item_name)
    
    elif reward_type == "item_and_currency_bundle":
        # 处理物品
        inventory.append(reward_value["item"])
        produce_item(reward_value["item"], 1)
        # 处理货币
        user_data['fish_count'] += reward_value["currency"]
        produce_item("小鱼干", reward_value["currency"])
        update_data['fish_count'] = user_data['fish_count']
            
    elif reward_type == "buff":
        active_buffs = user_data.get('active_buffs', [])
        expires_at = time.time() + reward_value['duration']
        active_buffs.append({"name": reward_value['name'], "expires_at": expires_at})
        update_data['active_buffs'] = active_buffs

    elif reward_type == "world_event":
        # 在机器人状态中记录世界事件及其有效期。
        # 这个状态将被其他模块（如 work.py）读取，以应用全局增益效果。
        bot_state['active_work_buff_event'] = {
            'name': reward_value['name'],
            'end_time': time.time() + reward_value['duration'],
            'multiplier': 1.0  # 黄金彗星之夜的收益提升100%
        }
        print(f"[世界事件] 玩家 {user_id} 触发了【{reward_value['name']}】，将持续 {reward_value['duration']/3600} 小时。")

    # 处理“好感度变化”类型的奖励
    elif reward_type == "favorability_change":
        # 当抽到负面好感度事件时，直接计算新的好感度值。
        new_favorability = user_data.get('favorability', 0) + reward_value
        # 将新的好感度值加入待更新的数据字典中。
        update_data['favorability'] = new_favorability
        print(f"[许愿负面事件] 玩家 {user_id} 的好感度变化 {reward_value}，新好感度: {new_favorability}。")

    # 5. 统一更新数据库
    update_user_assets_hybrid(user_id, update_data)

# ---
    # 数据落盘后，根据触发的事件ID赋予对应成就
    try:
        event_id = chosen_event.get("id")
        if event_id == "cosmic_bank_error":
            await grant_achievement(bot, event, user_id, "星际洗钱专员")
        elif event_id == "wrong_number":
            await grant_achievement(bot, event, user_id, "跨星系的作死")
        elif event_id == "celestial_omen":
            await grant_achievement(bot, event, user_id, "黄金时代的开创者")
        elif event_id == "cthulhu_protected_gift":
            await grant_achievement(bot, event, user_id, "纯爱战神在此")
        elif event_id == "dream_sandglass":
            await grant_achievement(bot, event, user_id, "梦境的时间领主")
    except Exception as e:
        print(f"[成就防崩溃] 触发星空许愿成就失败: {e}")
    # ---

    # 6. 发送最终消息
    # 使用 .format(value=reward_value) 是为了兼容那些需要在文本中显示数字的奖励
    final_response = response_text + chosen_event["reward_text"].format(value=reward_value)
    await matcher.finish(MessageSegment.at(user_id) + final_response)

# ---
# 我的称号
# ---
my_titles_matcher = on_command("我的称号", aliases={"称号列表"}, priority=5, block=True)
@my_titles_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    unlocked_titles = user.get('unlocked_titles', [])
    sender_name = event.sender.card or event.sender.nickname

    if not unlocked_titles:
        response_text = f"「{sender_name}」的称号手册还是空的哦！快去和年年互动，完成挑战，收集更多荣誉吧！"
        await matcher.send(MessageSegment.at(user_id) + response_text)
        return

    # 模拟钩子与处理延迟
    # 模拟1到3秒的“思考和打包”时间，防止指令刷屏
    processing_delay = random.uniform(1.0, 3.0)
    await asyncio.sleep(processing_delay)

    # 创建消息节点，用于合并转发
    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年",  # 消息中显示的名字
                "uin": bot.self_id,    # 机器人的QQ号
                "content": content,
            },
        }

    forward_nodes: List[dict] = []

    # 节点1: 标题
    title_text = f"哼哼，让年年康康「{sender_name}」都收集了哪些厉害的称号！"
    forward_nodes.append(create_node(title_text))

    # 节点2: 当前装备的称号
    equipped_title = user.get('custom_title')
    equipped_text = ""
    if equipped_title and equipped_title in unlocked_titles:
        equipped_text = f"当前佩戴的荣耀：\n✨【{equipped_title}】✨"
    else:
        equipped_text = "当前未装备任何称号"
    forward_nodes.append(create_node(equipped_text))

    # 节点3: 拥有的所有称号列表
    list_header = "--- 你的荣誉手册 ---\n"
    title_lines = [f" - 【{title}】" for title in unlocked_titles]
    list_content = list_header + "\n".join(title_lines)
    forward_nodes.append(create_node(list_content.strip()))

    # 节点4: 页脚和提示
    footer_text = "“这些都是你努力的证明呢！真了不起！”\n\n（使用「/装备称号 [称号名]」来更换你的称号吧！）"
    forward_nodes.append(create_node(footer_text))

    # 发送合并转发消息
    try:
        await bot.send_group_forward_msg(group_id=event.group_id, messages=forward_nodes)
    except Exception as e:
        # 发送失败时的降级处理
        print(f"发送称号列表合并转发消息失败: {e}，将降级为普通消息发送。")
        await matcher.send("呜...年年想把称号手册打包发给你，但是失败了...只好这样发给你啦！")
        for node in forward_nodes:
            # 为了避免刷屏，分条发送并稍作等待
            await bot.send(event, node["data"]["content"])
            await asyncio.sleep(1)
# ---
# 装备称号
# ---
equip_title_matcher = on_command("装备称号", aliases={"更换称号"}, priority=5, block=True)
@equip_title_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher, args: Message = CommandArg()):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    title_to_equip = args.extract_plain_text().strip()

    if not title_to_equip:
        await matcher.finish("请告诉年年你要装备哪个称号呀？\n指令格式：/装备称号 [称号名]")
        return
        
    unlocked_titles = user.get('unlocked_titles', [])

    # 为了更好的用户体验，去除用户输入时可能带上的括号
    title_to_equip_cleaned = title_to_equip.replace("【", "").replace("】", "")

    if title_to_equip_cleaned not in unlocked_titles:
        response = (f"诶？「{title_to_equip_cleaned}」...这是什么称号呀？\n"
                    f"（年年翻了翻你的称号手册，发现你还没有获得这个称号哦，不能装备啦！）")
        await matcher.finish(MessageSegment.at(user_id) + response)
        return
        
    # 更新数据库
    update_user_assets_hybrid(user_id, {'custom_title': title_to_equip_cleaned})
    
    response = (f"“收到啦！锵锵——”\n"
                f"（年年帮你把称号擦得亮晶晶的，然后郑重地佩戴在了你的名字前面。）\n"
                f"称号已更换为【{title_to_equip_cleaned}】！哼哼，这个称号看起来就很威风嘛，很适合你哦！")
    await matcher.finish(MessageSegment.at(user_id) + response)


# ---
# 与年年订立契约 (好感度回收系统)
# ---
from nonebot.typing import T_State # 确保文件顶部有此行导入
from common.data_manager import claim_first_contract_bonus_status

contract_matcher = on_command("订立契约", aliases={"与年年订立契约"}, priority=5, block=True)

# 契约的神级奖池
CONTRACT_REWARD_POOL = [
    {"type": "item_bundle", "items": [("梦境沙漏", 1), ("遗落的星辉", 15), ("时之砂", 3)], "text": "时间的流动在你指尖汇聚，最终化为一枚【梦境沙漏】！与此同时，破碎的星辰与时光的残渣也一同被吸引而来，你获得了【遗落的星辉】x15 与【时之砂】x3！"},
    {"type": "item_bundle", "items": [("命运的后悔药", 1), ("命运的丝线", 5), ("真·猫神的祝福", 5)], "text": "命运的丝线被重新编织，一颗【命运的后悔药】悄然出现在你的掌心！同时，散落的命运之力还为你带来了【命运的丝线】x5 与【真·猫神的祝福】x5！"},
    {"type": "title_token", "value": "永恒契约者", "text": "你们的契约被星空所见证，一枚象征着永恒的【永恒契约之证】烙印在了你的灵魂之中！"},
    {"type": "item", "value": "真理之眼", "text": "星空回应了你对‘真实’的渴求，一枚能看穿万物本质的【真理之眼】在你的掌心凝聚成形！"},
    {"type": "currency", "value": (10000, 30000), "text": "星空降下了恩泽，一个沉甸甸的钱袋里装满了闪闪发光的小鱼干！"},
    {"type": "item", "value": "猫神的零食罐", "text": "星海深处，一个无形而温柔的目光似乎因你与年年之间纯粹的‘分享’与‘羁绊’而感到欣慰。作为对这份情感的嘉奖与见证，一个画着可爱涂鸦的【猫神的零食罐】从光芒中浮现！它似乎能将万物转化为纯粹的情感能量..."},
    {"type": "item_bundle", "items": [("真·猫神的祝福", 10), ("幸运四叶草饼干", 10), ("鱼王面包", 10)], "text": "你似乎听到了猫神大人的笑声，一个塞满了顶级道具的【猫神大人的私房钱】包裹掉到了你的怀里！"},
    {"type": "furniture", "value": "星之泪喷泉", "text": "一滴来自星辰的眼泪落在你的家园，化作了一座【星之泪喷泉】，它每天都会为你凝聚出珍贵的星尘..."},
    {"type": "resource", "resource_type": "裂隙碎片", "value": (6000, 25500), "text": "虚空感受到了你的决心，纯净的能量汇聚而来，化作了海量的【裂隙碎片】！"},
    {"type": "special", "value": "favor_refund", "text": "年年被你的决心深深打动，她紧紧抱住你，将消耗的好感度全部还给了你，还额外赠送了你一点！"},
    {"type": "item", "value": "神罚之爪·天启", "text": "星空回应了你的渴望，一把流动着神罚电光的究极武器【神罚之爪·天启】从天而降，落入你的手中！"},
    {"type": "item", "value": "永恒盟约之证", "text": "你们的羁绊超越了时空，星空将这永恒的证明【永恒盟约之证】赐予了你！"},
    {"type": "item", "value": "始源之喵刃·创世纪", "text": "奇迹发生了！一把足以定义现实的究极武器【始源之喵刃·创世纪】响应了你的契约，降临于此！"},
    {"type": "item", "value": "始源的回响", "text": "你听到了来自世界之初的回响，它在你手中凝聚成形，化作了一份锻造创世纪武器的关键素材【始源的回响】！"},
    {"type": "item", "value": "誓约胜利之剑", "text": "你与年年间的神圣誓约化作了实体，一把闪耀着金色光辉的【誓约胜利之剑】响应了你的呼唤，降临于此！"},
    {"type": "item", "value": "禁忌的契约之证", "text": "你们的契约触碰到了世界的底层法则，一枚足以撕裂规则的【禁忌的契约之证】回应了你的决心！"},
]

FAVOR_THRESHOLD = 1000  # 好感度门槛
FAVOR_COST = 521       # 每次消耗的好感度
CONTRACT_COOLDOWN_DAYS = 7 # 冷却时间（天）

@contract_matcher.handle()
async def handle_first_receive(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)

    # 1. 检查好感度门槛
    if user.get('favorability', 0) < FAVOR_THRESHOLD:
        await matcher.finish(MessageSegment.at(user_id) + f"（年年困惑地歪了歪头）“契约...？那是什么呀？”\n（她的眼神清澈又茫然，似乎只有和你的羁绊达到某个顶点时，她才能理解这深刻的含义。好感度需要达到{FAVOR_THRESHOLD}点哦。）")
        return

    # 2. 检查冷却时间
    last_contract_str = user.get('last_contract_date', '1970-01-01')
    last_contract_date = datetime.date.fromisoformat(last_contract_str)
    if (datetime.date.today() - last_contract_date).days < CONTRACT_COOLDOWN_DAYS:
        await matcher.finish(MessageSegment.at(user_id) + "（年年看起来有些疲惫，她摇了摇头）“我们前不久才刚刚向星星许过那么重要的愿望...我的力量...还没完全恢复呢...等过几天再说吧...”")
        return

    # 3. 询问玩家确认
    confirmation_text = (
        "（年年听到你的话，神情变得无比庄重。她拉住你的手，抬头仰望着天空，轻声说：）\n"
        f"“这不仅仅是许愿哦...这是...以我们之间最珍贵的‘信赖’为代价，向命运发起的请求...”\n"
        f"“这样做的话，我会消耗掉相当于【{FAVOR_COST}点好感度】的心力...你...真的确定要这么做吗？”\n\n"
        "▶ 请回复【确定】进行契约，或回复其他任意内容取消。"
    )
    await matcher.pause(MessageSegment.at(user_id) + confirmation_text)

@contract_matcher.receive()
async def handle_confirmation(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user_input = event.get_plaintext().strip()

    if user_input != "确定":
        await matcher.finish("（年年松了口气，露出了温柔的微笑）“嗯，我知道了。谢谢你...为我着想。”")
        return

    # 再次获取最新的用户数据，防止中途数据变动
    user = get_or_create_user(user_id)
    
    # 最终检查，防止在等待期间好感度变化
    if user.get('favorability', 0) < FAVOR_THRESHOLD:
        await matcher.finish("（在你下定决心的瞬间，年年似乎感应到了什么，但又摇了摇头）“...感觉...我们之间的联系好像变弱了一点点...现在还不是时候呢。”")
        return

    is_first_ever = claim_first_contract_bonus_status()

    # 1. 统一扣除好感度并记录日期
    new_favor = user['favorability'] - FAVOR_COST
    today_str = str(datetime.date.today())
    update_user_assets_hybrid(user_id, {'favorability': new_favor, 'last_contract_date': today_str})

    await grant_achievement(bot, event, user_id, "星空的见证")

    await matcher.send("“我明白了你的决心...”\n（年年闭上眼睛，握紧你的手。你感觉到你们之间仿佛有一道温暖的光芒冲天而起，连接了遥远的星海！）")
    await asyncio.sleep(3)

    # 2. 根据是否为首位，准备奖励池
    rewards_to_process = []
    if is_first_ever:
        await matcher.send(MessageSegment.at(user_id) + "\n（你似乎听到整个星空都在为你欢呼...你，是古往今来第一个与年年订立神圣契约的人！作为嘉奖，星空将为你降下【双倍】的恩泽！）")
        await asyncio.sleep(2)
        reward1 = random.choice(CONTRACT_REWARD_POOL)
        # 确保第二个奖励和第一个不重复
        temp_pool = [r for r in CONTRACT_REWARD_POOL if r['text'] != reward1['text']]
        reward2 = random.choice(temp_pool)
        rewards_to_process = [reward1, reward2]
    else:
        rewards_to_process.append(random.choice(CONTRACT_REWARD_POOL))

    # 3. 循环处理所有奖励，统一更新数据
    user_data_to_update = get_or_create_user(user_id)
    final_reward_texts = []

    for reward in rewards_to_process:
        reward_text = reward["text"]

        # 在待更新数据副本中汇总本次变更。
        inventory = user_data_to_update.get('inventory', [])
        current_fish = user_data_to_update.get('fish_count', 0)
        housing_info = user_data_to_update.get('housing', {})

        if reward["type"] == "item":
            item_name = reward["value"]
            if item_name == "始源的回响":
                genesis_materials = ["命运的丝线", "废弃的核心", "年年的金色呆毛"]
                chosen_material = random.choice(genesis_materials)
                inventory.append(chosen_material)
                produce_item(chosen_material, 1)
                reward_text = f"你听到了来自世界之初的回响，它在你手中凝聚成形，化作了锻造创世纪武器的关键素材【{chosen_material}】！"
            else:
                inventory.append(item_name)
                produce_item(item_name, 1)

        elif reward["type"] == "currency":
            amount = random.randint(reward["value"][0], reward["value"][1])
            user_data_to_update['fish_count'] = current_fish + amount
            produce_item("小鱼干", amount)
            reward_text = reward_text.replace("小鱼干", f"{amount}条小鱼干")

        elif reward["type"] == "item_bundle":
            for item, qty in reward["items"]:
                inventory.extend([item] * qty)
                produce_item(item, qty)

        elif reward["type"] == "resource":
            res_type, amount = reward["resource_type"], random.randint(reward["value"][0], reward["value"][1])
            current_res = user_data_to_update.get('rift_fragments', 0)
            user_data_to_update['rift_fragments'] = current_res + amount
            produce_item(res_type, amount)
            reward_text = f"虚空感受到了你的决心，纯净的能量汇聚而来，化作了【{amount}】颗【{res_type}】！"

        elif reward["type"] == "special" and reward["value"] == "favor_refund":
            favor_refund = FAVOR_COST + 50
            user_data_to_update['favorability'] += favor_refund

        elif reward["type"] == "furniture":
            item_name = reward["value"]
            if not housing_info or not housing_info.get('type'):
                fallback_fish = 25000
                user_data_to_update['fish_count'] += fallback_fish
                produce_item("小鱼干", fallback_fish)
                reward_text = f"星辰的回应本想赠予你一件传说家具，但它发现你还没有家，于是这份祝福化作了【{fallback_fish}条小鱼干】的启动资金！"
            else:
                item_details = FURNITURE_CATALOG.get(item_name, {})
                owned_furniture = housing_info.get('furniture', [])
                if owned_furniture.count(item_name) >= item_details.get('max_own', 1):
                    fallback_fish = 15000
                    user_data_to_update['fish_count'] += fallback_fish
                    produce_item("小鱼干", fallback_fish)
                    reward_text = f"你的家园中已经有了【{item_name}】的祝福，星辰之力自动为你转换成了【{fallback_fish}条小鱼干】！"
                else:
                    owned_furniture.append(item_name)
                    comfort_gain = item_details.get('comfort', 0)
                    housing_info['furniture'] = owned_furniture
                    housing_info['comfort_level'] = housing_info.get('comfort_level', 0) + comfort_gain
                    reward_text += f"（家园舒适度 +{comfort_gain}！）"
                    user_name = event.sender.card or event.sender.nickname
                    memory = f"今天，{user_name} 和我一起向星星许下了非常、非常重要的约定...作为回应，一颗星星的眼泪落在了我们的家里，变成了一座发光的喷泉。我感觉...我们的家被星空祝福了。"
                    add_home_memory(user_id, memory)

        elif reward["type"] == "title_token":
            title = reward["value"]
            item_name = f"【永恒契约之证】"
            inventory.append(item_name)
            produce_item(item_name, 1)
            unlocked_titles = user_data_to_update.get('unlocked_titles', [])
            if title not in unlocked_titles:
                unlocked_titles.append(title)
            user_data_to_update['unlocked_titles'] = unlocked_titles
            user_data_to_update['custom_title'] = title

        final_reward_texts.append(f"▶ {reward_text}")

    # 4. 一次性将所有改动写入数据库
        # id 是主键，不进入普通字段更新。
    user_data_to_update.pop('id', None) 
    update_user_assets_hybrid(user_id, user_data_to_update)

    # 5. 组装并发送最终消息
    final_message_body = (
        f"（光芒散去，年年看起来有些虚弱，但脸上却带着满足的微笑。）\n"
        f"“我们的愿望...传达到了...”\n\n"
        f"【契约成立】："
    )
    final_message = f"{final_message_body}\n" + "\n".join(final_reward_texts)
    await matcher.finish(MessageSegment.at(user_id) + final_message)

from nonebot_plugin_apscheduler import scheduler
import nonebot

# 契约每日回响任务
@scheduler.scheduled_job("cron", hour=10, minute=30, id="daily_contract_reminder")
async def daily_contract_reminder():
    """
    一个每日运行的任务，用于检查并提醒符合条件但尚未使用契约功能的玩家。
    将通过在玩家活跃的群聊中 @ 对方的方式进行提醒。
    """
    try:
        bot = nonebot.get_bot()
        # 1. 获取所有有过互动的群组ID，以确定提醒应该发在哪个群
        group_stats_table = db.table('group_stats')
        all_records = group_stats_table.all()
        all_group_ids = {record['group_id'] for record in all_records}

        print(f"[契约回响任务] 于10:30准时启动，开始对 {len(all_group_ids)} 个群组进行玩家资格检查...")

        triggered_count = 0
        # 2. 遍历所有群组
        for group_id in all_group_ids:
            # 3. 获取该群所有历史互动过的用户
            all_users_in_group = get_all_interacted_users_in_group(group_id)

            # 4. 遍历群内所有用户，检查资格
            for user_id in all_users_in_group:
                user_data = get_or_create_user(user_id) # 获取完整的用户数据

                # 5. 核心条件判断：好感度、从未契约、从未提示，三者必须同时满足
                if (user_data.get('favorability', 0) >= 1500 and
                    user_data.get('last_contract_date', '1970-01-01') == '1970-01-01' and
                    not user_data.get('contract_hint_given', False)):

                    # 6. 构造符合群聊场景和年年性格的提示信息
                    # 在群中发送契约回响。
                    reminder_message_text = (
                        "\n（年年小跑到你面前，有些紧张地玩着自己的尾巴尖，似乎有很重要的话想对你说：）\n\n"
                        "“那个...我之前是不是说过，我们之间的‘信赖’已经强大到可以触及命运了？”\n"
                        "“我...我最近总是在梦里看到星空的回应...它好像在告诉我，我们可以通过「订立契约」来献上我们的信赖，换取一个真正的奇迹...”\n"
                        "“我不知道会发生什么，但我知道，这需要我们共同的决心。如果你也准备好了，就来找我「/订立契约」吧...我等你。”"
                    )

                    # 组合 @ 和消息文本
                    final_message = MessageSegment.at(user_id) + reminder_message_text

                    try:
                        # 7. 尝试在群内发送 @ 消息
                        await bot.send_group_msg(group_id=int(group_id), message=final_message)

                        # 8. 发送成功后，立刻更新数据库标记，确保此玩家不会再被提醒
                        update_user_assets_hybrid(user_id, {'contract_hint_given': True})
                        triggered_count += 1 # 成功提醒计数+1
                        print(f"[契约回响任务] 已成功在群 {group_id} 中向玩家 {user_id} 发送了明确的契约提示。")
                        await asyncio.sleep(2) # 礼貌性暂停，避免瞬间发送大量消息

                    except Exception as e:
                        print(f"[契约回响任务] 致命错误！尝试向群 {group_id} 为用户 {user_id} 发送消息失败: {e}")

        print(f"[契约回响任务] 每日检查完成。本次共向 {triggered_count} 位玩家发送了提醒。")
    except Exception as e:
        print(f"[契约回响任务] 任务执行时发生严重错误: {e}")


# ---
# 赎罪系统 (关系重置)
# ---

ATONEMENT_FAVOR_THRESHOLD = -50  # 当好感度低于-50时，才可进行赎罪
COST_PER_NEGATIVE_POINT = 50     # 每1点负好感度，需要消耗50条小鱼干

atonement_matcher = on_command("赎罪", aliases={"请求原谅"}, priority=5, block=True)

@atonement_matcher.handle()
@log_item_stats # 确保小鱼干的消耗被正确统计
async def handle_atonement_start(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    favorability = user.get('favorability', 0)

    # 1. 检查好感度是否达到赎罪门槛
    if favorability >= ATONEMENT_FAVOR_THRESHOLD:
        await matcher.finish(MessageSegment.at(user_id) + "（你似乎想做些什么来弥补，但年年只是歪着头看着你，她觉得你们之间的关系还没到需要用这么沉重方式来解决的地步。）")
        return

    # 2. 计算赎罪所需的代价
    cost = abs(favorability) * COST_PER_NEGATIVE_POINT

    # 3. 检查小鱼干是否足够
    if user.get('fish_count', 0) < cost:
        await matcher.finish(MessageSegment.at(user_id) + f"（在古老的记忆神社前，一个空荡荡的奉纳箱摆在那里，旁边的石碑上写着：【弥补裂痕，需诚心供奉 {cost} 鱼干】...你的小鱼干似乎还不够。）")
        return

    # 4. 存储代价并向玩家确认
    state["atonement_cost"] = cost
    confirmation_text = (
        "（你独自一人来到一处被遗忘的记忆神社，这里似乎是专门用来洗刷深刻悔恨的地方。）\n"
        f"（一个空灵的声音在你脑海中响起：『若要洗刷过往的罪孽，需献上等价的珍宝。你与那孩子之间破裂的羁绊，需要【{cost}】条小鱼干方可弥补。』）\n"
        "『献上祭品后，所有不愉快的记忆都将被忘却，你们的羁绊将回归原点【好感度清零】。你...真的下定决心了吗？』\n\n"
        "▶ 请回复【我真心悔过】以完成赎罪，或回复其他任意内容放弃。"
    )
    await matcher.pause(MessageSegment.at(user_id) + confirmation_text)


@atonement_matcher.receive()
async def handle_atonement_confirmation(bot: Bot, event: GroupMessageEvent, matcher: Matcher, state: T_State):
    user_id = str(event.user_id)
    user_input = event.get_plaintext().strip()

    if user_input != "我真心悔过":
        await matcher.finish(MessageSegment.at(user_id) + "（你犹豫了。神社前的微风仿佛在叹息，你转身离开了这个地方，一切都没有改变。）")
        return
    
    # 从状态中获取之前计算好的代价
    cost = state.get("atonement_cost", 0)
    if cost == 0:
        await matcher.finish("（发生了一个小错误，请重新尝试赎罪。）") # 安全校验
        return

    # 再次获取最新的用户数据
    user = get_or_create_user(user_id)

    # 最终检查，确保小鱼干仍然足够
    if user.get('fish_count', 0) < cost:
        await matcher.finish(MessageSegment.at(user_id) + f"（就在你下定决心的瞬间，你摸了摸口袋，发现小鱼干好像不太够了...）")
        return
    
    # 执行赎罪
    new_fish_count = user.get('fish_count', 0) - cost
    consume_item("小鱼干", cost) # 记录消耗

# 更新数据库：重置好感度为0，并扣除小鱼干
    update_user_assets_hybrid(user_id, {
        'favorability': 0,
        'fish_count': new_fish_count
    })

    await grant_achievement(bot, event, user_id, "散尽家财换原谅")
    
    # 赎罪完成后的叙事
    final_message = (
        f"（你将【{cost}】条小鱼干投入了奉纳箱。它们没有发出声响，而是化作温暖的光粒，飘向了远方，似乎填补了世界某处的裂痕。）\n"
        "（你感到一阵释然，仿佛压在心头的巨石被搬开了。当你再次见到年年时，她正好奇地打量着你。）\n\n"
        "“咦...？”\n"
        "（她歪着小脑袋，湛蓝色的眼睛里没有了之前的厌恶与警惕，只剩下纯粹的困惑。）\n"
        "“我们...以前认识吗？总感觉...你的味道有点熟悉...但是想不起来了。”\n"
        "（她犹豫了一下，然后露出了一个像太阳一样温暖的、崭新的笑容。）\n"
        "“嘛，算了！我叫年年，你呢？从今天起，我们就是朋友啦！”\n\n"
        "【你与年年的关系已重置，新的故事，现在开始。】"
    )
    await matcher.finish(MessageSegment.at(user_id) + final_message)
