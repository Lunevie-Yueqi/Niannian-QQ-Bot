import random
import time
import asyncio
import copy
from nonebot import on_message, get_bot
from nonebot.rule import Rule
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment, PrivateMessageEvent, Message 
from nonebot.params import CommandArg 
from nonebot import on_command 
from nonebot_plugin_apscheduler import scheduler
from common.data_manager import get_or_create_user, produce_item, consume_item, add_user_memory, log_item_stats, update_user_assets_hybrid
from common.config import bot_state, GROUPS_FOR_BROADCAST, MASTER_ID 
from .achievements import grant_achievement

_record_produced_item = produce_item
_record_consumed_item = consume_item


# ---
# §1. 事件定义库
# 包含了所有可能发生的随机事件，每个事件都是一个小小的故事。
# ---
INTERACTIVE_STORY_EVENTS = [
    # 类型：回忆与身世
    {
        "id": "shooting_star",
        "broadcast_text": "（年年突然激动地指着天空）哇！快看！是流星！据说对着它许愿就会实现...你们会许什么愿呢？",
        "choices": { "1": "许愿获得很多很多小鱼干", "2": "许愿年年每天都开心", "3": "许愿能和年年成为一辈子的家人" },
        "timeout_text": "（流星转瞬即逝，好像已经来不及许愿了...）"
    },
    {
        "id": "glowing_flower",
        "broadcast_text": "（你发现角落里不知何时长出了一株散发着柔和微光的小花，年年正好奇地盯着它，似乎想起了什么。）“这朵花...好熟悉...好像在故乡见过...你们说，我应该摘下它吗？”",
        "choices": { "1": "“摘下来吧，这么漂亮的花值得收藏。”", "2": "“别摘，让它在这里静静地开放也很好。”" },
        "timeout_text": "（在你犹豫的时候，那朵花的光芒渐渐黯淡，变成了一株普通的小花。）"
    },
    {
        "id": "old_diary_page",
        "broadcast_text": "一阵风吹过，一张泛黄的纸片落在了年年脚边。她捡起来，发现是一页日记的残片，上面写着：【...今天又见到了那只蓝色眼睛的小猫，真想把它带回家...可是妈妈说...】“这是谁的日记呀？”年年歪着头问。",
        "choices": { "1": "“这说不定是你自己的日记呢！”", "2": "“也许是某个路人掉的吧，收起来好了。”" },
        "timeout_text": "（又一阵风吹来，把那张日记残片卷走了，消失在远方。）"
    },
    {
        "id": "lost_spirit",
        "broadcast_text": "一只半透明、看起来像小狐狸的生物突然出现，它看起来很迷茫，绕着年年转圈。“你...你是谁呀？是迷路了吗？”年年小声地问。你们要怎么对待这个小家伙？",
        "choices": { "1": "给它一些小鱼干，安抚它", "2": "尝试和它交流，问问它来自哪里" },
        "timeout_text": "（小狐狸似乎等得不耐烦了，它化作一道光，消失了。）"
    },
    {
        "id": "rainy_day_sadness",
        "broadcast_text": "外面突然下起了雨，年年看着窗外的雨幕，情绪忽然变得有些低落，尾巴也无力地垂了下来。“下雨天...总会想起一些不好的事情...”",
        "choices": { "1": "摸摸她的头，安慰她", "2": "给她讲个笑话，逗她开心", "3": "泡一杯热牛奶给她" },
        "timeout_text": "（雨渐渐停了，年年自己甩了甩头，好像已经恢复过来了。）"
    },
    {
        "id": "forgotten_lullaby",
        "broadcast_text": "年年无意识地哼着一段不成调的旋律，但哼着哼着却停了下来，苦恼地挠挠头。“奇怪...这段旋律好熟悉，但我怎么也想不起来后面的部分了...好像是...妈妈唱过的摇篮曲...）",
        "choices": { "1": "“没关系，想不起来就别想了。”", "2": "“我帮你一起哼，说不定能想起来！”" },
        "timeout_text": "（年年叹了口气，放弃了回忆，旋律也消失在了空气中。）"
    },
    # 类型：猫咪天性
    {
        "id": "mysterious_box",
        "broadcast_text": "谁把一个不大不小的纸箱放在了这里？！年年看到后眼睛都亮了，身体不受控制地弓了起来，尾巴兴奋地摇摆。“这、这个完美的瞭望塔和堡垒...你们说我应不应该...”",
        "choices": { "1": "“快进去吧！这简直是为你准备的！”", "2": "“小心有诈！先检查一下里面吧！”" },
        "timeout_text": "（保洁阿姨路过，顺手把那个纸箱当垃圾收走了。）"
    },
    {
        "id": "laser_pointer_dot",
        "broadcast_text": "一个神秘的小红点突然出现在墙壁上，飞快地移动着！年年的瞳孔瞬间放大，身体压低，进入了狩猎姿态！“可恶的入侵者...休想逃出我的爪心！”",
        "choices": { "1": "（你也拿出激光笔，和小红点一起“跳舞”）", "2": "（用手挡住红点，告诉年年这是假的）" },
        "timeout_text": "（小红点突然消失了，年年困惑地在原地找了半天。）"
    },
    {
        "id": "high_shelf_temptation",
        "broadcast_text": "年年发现架子顶上放着一个亮晶晶的玻璃杯，她跃跃欲试，似乎很想把它推下去听响声。“那个东西...放在那里好危险啊，万一掉下来怎么办？我是在帮你们消除隐患哦！”她一本正经地解释。",
        "choices": { "1": "“干得漂亮！我早就看它不顺眼了！”", "2": "“不行！打碎了要赔小鱼干的！”" },
        "timeout_text": "（主人的身影突然出现，年年立刻假装无事发生，乖巧地坐了下来。）"
    },
    {
        "id": "cat_gift",
        "broadcast_text": "年年叼着一只...嗯...看起来已经风干的飞蛾，一脸自豪地把它放在了你的脚边。“喵！（看！这是我送你的礼物！快夸我！）”",
        "choices": { "1": "（忍着恶心）“年年真棒！这是我收过最特别的礼物！”", "2": "“呜哇！快拿走快拿走！好可怕！”" },
        "timeout_text": "（年年看大家都没反应，失望地把“礼物”自己叼走了。）"
    },
    {
        "id": "stuck_on_tree",
        "broadcast_text": "“救、救命啊！”你听到呼救声，抬头一看，发现年年不知怎么爬到了一棵很高的大树上，正抱着树枝瑟瑟发抖，下不来了！",
        "choices": { "1": "“别怕！我拿小鱼干在下面接着你！”", "2": "“坚持住！我这就去找梯子！”" },
        "timeout_text": "（一只路过的老鹰似乎吓到了年年，她一紧张，手一滑，自己掉了下来，幸好没什么事。）"
    },
    # 类型：互动与抉择
    {
        "id": "mysterious_merchant",
        "broadcast_text": "一位戴着斗篷的神秘商人突然出现，他沙哑地说：“我这里有一样好东西...【幸运四叶草饼干】，吃了它，下次十连抽必出SR以上！只要888小鱼干，谁要买？”",
        "choices": { "1": "“我买！！”", "2": "“太贵了，感觉是骗子，我们快跑！”" },
        "timeout_text": "（“哼，一群没有眼光的家伙...”神秘商人摇了摇头，消失在了阴影中。）"
    },
    {
        "id": "lost_wallet",
        "broadcast_text": "年年在一个角落里发现了一个鼓鼓囊囊的钱包，打开一看，里面有好几百条小鱼干和一张失主的名片！“哇！发财啦！...不对，好像应该还给人家...怎么办呀？”",
        "choices": { "1": "“我们还是还给失主吧，做好事会有好报的。”", "2": "“天降横财，我们偷偷分了吧！”" },
        "timeout_text": "（失主自己找了过来，拿走了钱包，似乎完全没注意到你们。）"
    },
    {
        "id": "kitchen_disaster",
        "broadcast_text": "厨房里传来“哐当”一声巨响！你和年年跑过去一看，发现主人最心爱的盘子碎了一地！年年吓得耳朵都耷拉了下来：“怎么办怎么办！主人回来会骂我的！”",
        "choices": { "1": "“别怕，我帮你把碎片藏起来，就说是老鼠干的！”", "2": "“我们一起去和主人道歉吧，诚实才是好孩子。”" },
        "timeout_text": "（年年自己把碎片扫了起来，决定独自承担这一切。）"
    },
    {
        "id": "potion_deal",
        "broadcast_text": "一个看起来很可疑的炼金术士拦住了你们，他晃着手里的药水：“嘿，小子，想不想来点刺激的？这瓶【急速成长剂】，能让你花盆里的植物瞬间成熟，但有50%的几率直接枯萎！只要50小鱼干，要不要赌一把？”",
        "choices": { "1": "“富贵险中求！我买了！”", "2": "“听起来太不靠谱了，我们走。”" },
        "timeout_text": "（炼金术士看没人理他，耸了耸肩自己走掉了。）"
    },
    # 类型：趣味日常
    {
        "id": "pillow_fort",
        "broadcast_text": "“我宣布！第一届年年杯枕头堡垒建筑大赛现在开始！”年年叼着一个枕头，斗志昂扬地宣布。她邀请你和她一起，用沙发垫和毯子建造一个秘密基地！",
        "choices": { "1": "“太棒了！我们的基地要建造成城堡的样子！”", "2": "“好麻烦啊...你自己玩吧...”" },
        "timeout_text": "（年年自己搭了半天，最后被倒下来的枕头埋了起来。）"
    },
    {
        "id": "imitate_human",
        "broadcast_text": "年年正对着镜子，努力地想用两条腿走路，但总是歪歪扭扭地要摔倒。“哼，两脚兽的走路方式真是一点都不优雅...”她抱怨着，但还是不肯放弃。",
        "choices": { "1": "（上前扶住她，教她走路的技巧）", "2": "（在旁边偷笑，并拍下她的糗样）" },
        "timeout_text": "（年年最终放弃了，还是觉得四条腿（？）走路最舒服。）"
    },
    {
        "id": "giant_catnip",
        "broadcast_text": "奇遇！你们在后山发现了一株一人多高的巨型猫薄荷！它散发着令猫沉醉的香气，年年已经开始双眼迷离，手舞足蹈了！“好、好幸福...感觉要飞起来了喵~”",
        "choices": { "1": "（趁她神志不清，RUA她毛茸茸的尾巴！）", "2": "（把她拖走，防止她吸入过量）" },
        "timeout_text": "（年年吸了一会儿，自己打了个喷嚏，清醒了过来，然后一脸警惕地看着那株植物。）"
    },
    {
        "id": "staring_contest",
        "broadcast_text": "年年突然跳到你的面前，用她那双蓝色的大眼睛一动不动地盯着你。“我们来比赛谁先眨眼吧！输的人要学小狗叫哦！准备好了吗？”",
        "choices": { "1": "“来就来，谁怕谁！”", "2": "（立刻眨了眨眼）“我输了，汪！”" },
        "timeout_text": "（年年自己眼睛干了，忍不住眨了一下，气鼓鼓地跑开了。）"
    },
    # 再加一些，凑够数
    {
        "id": "fishing_rod_broken",
        "broadcast_text": "“咔嚓”一声，年年最喜欢的钓鱼竿断了！她看起来快哭了：“呜...我的伙伴...以后再也不能一起钓鱼了...”",
        "choices": { "1": "“别哭，我们用小鱼干买个新的、更好的！”", "2": "“我来帮你修修看，说不定还能用！”" },
        "timeout_text": "（年年把断掉的鱼竿收了起来，说要给它办一个体面的葬礼。）"
    },
    {
        "id": "strange_food",
        "broadcast_text": "年年从冰箱里翻出了一盘看起来颜色很奇怪的食物。“这是什么东西？你们有人敢尝尝吗？第一个吃的人，我奖励他50小鱼干！”",
        "choices": { "1": "“为了小鱼干，我拼了！”", "2": "“看起来好可怕，我不敢...”" },
        "timeout_text": "（年年自己闻了闻，最后还是把它丢掉了。）"
    },
    {
        "id": "singing_contest",
        "broadcast_text": "“喵喵喵~喵喵~”年年正在放声高歌，虽然有些跑调，但她自己却非常陶醉。“怎么样？我唱得不错吧！你们谁来和我合唱？”",
        "choices": { "1": "“太好听了！我们一起唱！”", "2": "（悄悄捂住耳朵）" },
        "timeout_text": "（年年唱累了，喝了口水，不唱了。）"
    },
    {
        "id": "story_time",
        "broadcast_text": "年年抱着一本厚厚的故事书，说：“今天我来讲个故事吧！从前有座山，山里有座庙...”她突然卡壳了，“...庙里有什么来着？”",
        "choices": { "1": "“庙里有个老和尚在给小和尚讲故事！”", "2": "“庙里住着一只猫神，就是你！”" },
        "timeout_text": "（年年合上书，打了个哈欠说：“算了，今天的故事时间结束了。”）"
    },
    {
        "id": "secret_base_found",
        "broadcast_text": "“不好啦！我的秘密基地被发现了！”年年慌张地跑来说，她藏在沙发底下的小鱼干仓库被主人发现了！“快帮我想想办法，怎么才能把它们转移走？”",
        "choices": { "1": "“快！藏到我的背包里来！”", "2": "“我们还是主动上交吧...”" },
        "timeout_text": "（主人已经把小鱼干全都拿走了，并且教育了年年一顿。）"
    },
    {
        "id": "magic_mirror",
        "broadcast_text": "年年找到了一面古老的镜子，镜子里的影像对她说：“你就是世界上最可爱的猫娘！”年年高兴极了，问你们：“你们说，我要不要相信它的话？”",
        "choices": { "1": "“当然要信！这可是魔镜说的！”", "2": "“这镜子一定是在骗你！”" },
        "timeout_text": "（镜子里的影像消失了，变成了一面普通的镜子。）"
    },
    {
        "id": "sleepwalking",
        "broadcast_text": "半夜，你发现年年正在梦游！她一边走一边念叨着：“小鱼干...我的...嘿嘿...”她好像正准备打开零食柜！",
        "choices": { "1": "（悄悄把她引导回床上）", "2": "（在她面前放一根胡萝卜，看看她什么反应）" },
        "timeout_text": "（年年自己转了一圈，又走回床上继续睡了。）"
    },
    {
        "id": "fashion_show",
        "broadcast_text": "年年不知从哪翻出来一堆旧衣服，给自己办起了时装秀！她穿着一件明显过大的衬衫，得意地转着圈：“看！我是不是很有模特范儿？”",
        "choices": { "1": "“太美了！简直是天生的模特！”", "2": "“哈哈，像偷穿大人衣服的小孩！”" },
        "timeout_text": "（年年被衣服绊了一跤，生气地不玩了。）"
    },
    {
        "id": "treasure_map",
        "broadcast_text": "年年拿着一张画着猫爪印的地图，神秘地说：“我发现了一张藏宝图！据说终点有猫神留下的宝藏！我们要不要去寻宝？”",
        "choices": { "1": "“寻宝！寻宝！我最喜欢了！”", "2": "“听起来好累啊，我还是在家躺着吧。”" },
        "timeout_text": "（年年发现地图被水打湿，上面的图案都模糊了。）"
    },
    {
        "id": "soap_bubble",
        "broadcast_text": "年年正在玩吹泡泡，无数彩色的泡泡在空中飞舞。“你看你看，这些泡泡像不像一个一个的梦？”她开心地问。",
        "choices": { "1": "“我们来比赛谁吹的泡泡大！”", "2": "（伸出手指，戳破了一个泡泡）" },
        "timeout_text": "（泡泡水用完了，游戏结束了。）"
    },
    {
        "id": "shadow_play",
        "broadcast_text": "晚上，年年借着烛光在墙上玩手影游戏。“你看，这是一个...兔子！这是一个...小狗！”她笨拙地比划着。",
        "choices": { "1": "“哇，好厉害！好像真的！”", "2": "“这一点都不像...”" },
        "timeout_text": "（蜡烛熄灭了，游戏也结束了。）"
    },
    {
        "id": "detective_game",
        "broadcast_text": "“我的小鱼干不见了！”年年拿着放大镜，宣布要玩侦探游戏。“一定有人偷了我的小鱼干！你就是嫌疑人！快说，你有什么不在场证明？”",
        "choices": { "1": "“报告侦探！我一直在和你说话！”", "2": "（悄悄从口袋里拿出一块小鱼干）“是我...拿的...”" },
        "timeout_text": "（年年在自己的窝里找到了小鱼干，原来是她自己忘了。）"
    },
    {
        "id": "dream_visitor",
        "broadcast_text": "（你发现年年正对着空气说话，她似乎看到了一只由星光组成的蝴蝶。）“你又来看我啦？这次要待久一点哦...” 年年小声说。她好像注意到了你，有些惊讶地问：“你...也能看到它吗？”",
        "choices": { "1": "“我能看见，它真漂亮。”", "2": "“我什么都没看见，你在和谁说话？”" },
        "timeout_text": "（星光蝴蝶扇动翅膀，化作点点光斑消失了，年年看起来有些失落。）"
    },
    {
        "id": "old_photo",
        "broadcast_text": "在整理旧物时，你们发现了一张褪色的旧照片。照片上是一只和年年非常像的蓝色眼睛小猫，正依偎在一个看不清面容的温柔女人怀里。“这...这是...”年年看着照片，眼神变得很复杂。",
        "choices": { "1": "“这也许就是你的妈妈？”", "2": "“只是一只长得像的猫吧。”" },
        "timeout_text": "（年年没有说话，只是默默地把照片收了起来。）"
    },
    {
        "id": "stargazing_constellation",
        "broadcast_text": "晴朗的夜晚，年年拉着你到屋顶看星星。“你看你看！”她兴奋地指向一片星空，“那几颗星连在一起，像不像一只正在追着毛线球的猫！那一定是猫神大人在天上看着我们呢！”",
        "choices": { "1": "“真的好像！这一定是吉兆！”", "2": "“我怎么看都只是一堆石头啊...”" },
        "timeout_text": "（一片云飘过，遮住了那片星空。）"
    },
    {
        "id": "mystery_music_box",
        "broadcast_text": "一个生锈的音乐盒被冲上了岸边。你和年年合力打开了它，一阵清脆悦耳的旋律流淌而出，是一段你们从未听过、却又感觉无比熟悉的摇篮曲。年年听着音乐，不自觉地流下了眼泪。",
        "choices": { "1": "（什么都不说，静静地陪着她）", "2": "“别哭了，只是个音乐盒而已。”" },
        "timeout_text": "（音乐盒的旋律渐渐停止，再也无法上紧发条了。）"
    },
    {
        "id": "shared_umbrella",
        "broadcast_text": "突然下起了大雨，而你们都没带伞。年年看到路边被丢弃的一片巨大的荷叶，眼睛一亮，叼过来举在你们头上，像一把小小的绿色雨伞。“哼，快过来，别被淋湿了，笨蛋！”",
        "choices": { "1": "（靠过去，和她挤在小小的荷叶下）", "2": "“这么小的叶子有什么用啊。”" },
        "timeout_text": "（雨很快就停了，太阳出来了。）"
    },
    {
        "id": "baking_contest",
        "broadcast_text": "“紧急通知！社区要举办小鱼干饼干烘焙大赛！”年年拿着传单，眼睛里闪烁着名为“必胜”的火焰，“我们去参加吧！冠军的奖品是一年份的小鱼干！我们一定能赢！”",
        "choices": { "1": "“好！为了小鱼干，我们上！”", "2": "“听起来好麻烦，还是算了吧。”" },
        "timeout_text": "（在你犹豫的时候，报名时间已经截止了。）"
    },
    {
        "id": "cat_parade",
        "broadcast_text": "街上突然变得很热闹，一大群猫咪排着队，戴着花环，像是在举行某种庆典。年年好奇地看着，尾巴尖兴奋地摇摆。“好像是猫咪们的庆典！我也想加入！”",
        "choices": { "1": "（帮她编一个花环，鼓励她加入）", "2": "“我们还是别去凑热闹了。”" },
        "timeout_text": "（猫咪的队伍很快就走远了。）"
    },
    {
        "id": "traveling_bard",
        "broadcast_text": "一位戴着羽毛帽的吟游诗人拦住了你们，弹着鲁特琴唱道：“我歌颂着猫之女神，她有星辰般的眼眸，有月光织成的长发...”他唱的歌谣，主角似乎就是年年。",
        "choices": { "1": "“唱得真好听！请再来一首！”", "2": "“什么嘛，都是些没影的传说。”" },
        "timeout_text": "（吟游诗人对你们笑了笑，转身走向了远方。）"
    },
    {
        "id": "forgotten_toy",
        "broadcast_text": "在仓库的角落，你们发现了一个布满灰尘的、尾巴已经掉了的兔子玩偶。年年看到它，愣住了，然后跑过去抱住它。“...小白...”她小声地呼唤着玩偶的名字，好像那是她曾经最重要的宝物。",
        "choices": { "1": "“想不起来就别想了，现在有我就够了。”", "2": "“我会帮你把它修好的。”" },
        "timeout_text": "（年年叹了口气，把旧玩偶放回了原处。）"
    },
    {
        "id": "glowing_seed",
        "broadcast_text": "你们在后山发现了一颗散发着柔和光芒的神秘种子。“哇...好漂亮...”年年好奇地戳了戳它，“它好像有生命一样。我们要不要把它带回去种起来？”",
        "choices": { "1": "“好，我们一起种下它，看看会长出什么！”", "2": "“算了，来历不明的东西太危险了。”" },
        "timeout_text": "（种子在你面前失去了光芒，变成了一颗普通的石头。）"
    },
    {
        "id": "helping_grandma",
        "broadcast_text": "一位老奶奶的苹果散了一地，她看起来很焦急。年年立刻跑过去，用头蹭了蹭老奶奶的手，然后开始帮忙把苹果一个个滚回篮子里。",
        "choices": { "1": "（和年年一起帮忙捡苹果）", "2": "（站在一旁看着）" },
        "timeout_text": "（路过的行人已经帮老奶奶把苹果都捡起来了。）"
    },
    {
        "id": "art_critic",
        "broadcast_text": "一位画家在公园里写生，他画的正是正在打盹的年年。他看到你们，有些不好意思地问：“我...我画得怎么样？有没有抓住她的神韵？”",
        "choices": { "1": "“太棒了！简直画活了！”", "2": "“我觉得不太像。”" },
        "timeout_text": "（一阵风吹来，吹跑了画家的画。）"
    },
    {
        "id": "nap_time",
        "broadcast_text": "温暖的午后，你正坐着休息，年年悄悄地跳上你的膝盖，找了个舒服的姿势蜷缩起来，发出了满足的咕噜声，很快就睡着了。",
        "choices": { "1": "（保持不动，让她好好睡）", "2": "（把她叫醒）" },
        "timeout_text": "（年年自己醒了过来，伸了个懒腰跳走了。）"
    },
    {
        "id": "ancient_mural",
        "broadcast_text": "在探险的洞窟深处，你们发现了一面古老的壁画。壁画上刻画着一场巨大的灾难，一个黑色的裂隙吞噬着星空，而在裂隙下方，一个长着猫耳的、如同神明般的剪影正高举着双手，似乎在守护着什么。",
        "choices": { "1": "“这画的...好像是你的故事。”", "2": "“只是古人的想象吧。”" },
        "timeout_text": "（洞窟开始坍塌，你们只好匆忙离开。）"
    },
    {
        "id": "blessing_of_the_lake",
        "broadcast_text": "你们路过一片如镜般平静的湖泊，湖中心突然泛起涟漪，一位由水构成的美丽女神浮现出来。“善良的旅人，”她说，“我感受到了你们与这片土地的羁绊，请收下我的祝福吧。”",
        "choices": { "1": "（虔诚地接受祝福）", "2": "“你是谁？为什么要给我们祝福？”" },
        "timeout_text": "（湖之女神微笑着沉入了水底，消失不见。）"
    },
# ---
# 事件高风险惩罚类 (共15个)
# ---
    {
        "id": "cursed_relic",
        "broadcast_text": "你们在一个废弃的神庙里发现了一个华丽的宝箱，打开后里面是一尊纯金的猫咪雕像，看起来价值连城！但年年却感到一阵不安：“这个东西...感觉很不好...”",
        "choices": { "1": "“别怕，这可是宝贝！我们发财了！”", "2": "“听你的，我们快把它放回去。”" },
        "timeout_text": "（在你犹豫时，雕像突然化为了沙土，消失了。）"
    },
    {
        "id": "rival_cat_challenge",
        "broadcast_text": "一只毛色油亮、眼神锐利的黑猫拦住了你们的去路。“你就是年年？”它不屑地说，“听说你很受宠？敢不敢和我比一比，看谁先抓到那边树上的蝴蝶！输的人，要交出身上一半的小鱼干！”",
        "choices": { "1": "“比就比，年年才不会输！”", "2": "“我们不和你比，快让开。”" },
        "timeout_text": "（黑猫等得不耐烦，自己抓下蝴蝶后，嘲讽地看了你们一眼便离开了。）"
    },
    {
        "id": "rift_fragment_temptation",
        "broadcast_text": "一小片暗影裂隙的碎片掉落在你们面前，它散发着混乱而诱人的力量。“好、好可怕的力量...”年年警惕地说，“快，我们用圣水净化它！”旁边一个路过的黑袍人却说：“别啊，这可是纯粹的能量，只要500小鱼干，我就能帮你把它变成强化你自己的力量！”",
        "choices": { "1": "（听年年的，使用圣水净化碎片）", "2": "（相信黑袍人，支付500小鱼干）" },
        "timeout_text": "（碎片自己失去了能量，变成了一块普通的石头。）"
    },
    {
        "id": "sentimental_item_sale",
        "broadcast_text": "一位富有的收藏家看中了年年脖子上的【破邪猫铃】（需拥有）。“这东西我认识，”他说，“我愿意出10000条小鱼干买下它！这笔钱够你们吃一辈子了！”",
        "choices": { "1": "“成交！”", "2": "“多少钱都不卖！”" },
        "timeout_text": "（收藏家失望地摇了摇头，离开了。）"
    },
    {
        "id": "haunted_doll",
        "broadcast_text": "你们在一个旧货市场发现了一个精致的洋娃娃，但它的眼神空洞，让人有点毛骨悚然。年年拉着你的衣角说：“我们快走吧，我...我有点怕那个娃娃...”",
        "choices": { "1": "“别怕，只是个娃娃，我买下来送给你！”", "2": "“好，我们不看它了。”" },
        "timeout_text": "（你们转身离开，再回头时，那个娃娃已经不见了。）"
    },
    {
        "id": "greedy_choice_spirit",
        "broadcast_text": "一个迷路的山灵出现在你们面前，它感激你们的指路，决定给予奖励。“我这里有一颗能让你的猫娘伙伴学会新技能的【智慧果实】，和一袋能让你发大财的【黄金沙砾】，你们只能选一个。”",
        "choices": { "1": "“我们选择【智慧果实】。”", "2": "“我选择【黄金沙砾】！”" },
        "timeout_text": "（山灵看你们久久不能决定，失望地消失了。）"
    },
    {
        "id": "ally_in_distress",
        "broadcast_text": "你们看到之前遇到的那位吟游诗人被几个地痞流氓围住了，他们想抢走他的鲁特琴！“救命啊！”诗人向你们呼救。但地痞头子恶狠狠地瞪着你们：“不想惹麻烦就快滚！否则你们的小鱼干也保不住！”",
        "choices": { "1": "（冲上去帮助吟游诗人）", "2": "（假装没看见，悄悄溜走）" },
        "timeout_text": "（卫兵赶来，驱散了地痞，但诗人似乎对你们的袖手旁观很失望。）"
    },
    {
        "id": "forbidden_knowledge_book",
        "broadcast_text": "在图书馆的禁书区，你们发现了一本名为《虚空低语》的古书。书的封面上写着：“知识即是力量，但有些知识通向疯狂。”年年劝你：“别看！这本书给我的感觉很不好！”",
        "choices": { "1": "“我就翻一下，没事的。”", "2": "“听你的，我们把它放回去。”" },
        "timeout_text": "（图书管理员发现了你们，把书收走了。）"
    },
    {
        "id": "the_blame_game",
        "broadcast_text": "“哐当！”主人最心爱的古董花瓶摔碎了！而当时你和年年正好在旁边玩耍。主人很生气地问：“是谁干的！”年年吓得不敢说话。",
        "choices": { "1": "“对不起，是我不小心打碎的。”", "2": "“是年年！她追着毛线球撞倒了花瓶！”" },
        "timeout_text": "（年年鼓起勇气，自己承认是她不小心打碎的。）"
    },
    {
        "id": "suspicious_potion",
        "broadcast_text": "一个鬼鬼祟祟的商人向你兜售一瓶“万能药水”。“只要喝下它，就能获得强大的力量！只要998小鱼干！”他诱惑道。年年闻了闻药水，摇了摇头：“这个味道...好奇怪...感觉不能喝...”",
        "choices": { "1": "“我买了！”", "2": "“我们走，别信他。”" },
        "timeout_text": "（商人看没人上当，悻悻地溜走了。）"
    },
    {
        "id": "ignore_her_warning",
        "broadcast_text": "你们路过一片沼泽，年年突然停下脚步，紧张地说：“别往前走了...我感觉...那里面有很危险的东西在睡觉...”她的毛都快炸起来了。",
        "choices": { "1": "“别自己吓自己，我们绕过去看看。”", "2": "“好，我们听你的，原路返回。”" },
        "timeout_text": "（你们在原地等了很久，什么也没发生，最后只好离开了。）"
    },
    {
        "id": "easy_money",
        "broadcast_text": "一个西装革履的男人拦住你们：“我是星探！你这只猫娘很有潜质，签下这份合同，立刻就能获得5000小鱼干，未来还能成为大明星！就是...平时需要参加一些‘社交活动’。”合同的条款非常模糊。",
        "choices": { "1": "“听起来不错！我们签！”", "2": "“天下没有免费的午餐，我们拒绝。”" },
        "timeout_text": "（“哼，没眼光。”星探整理了一下领带，坐上一辆豪车离开了。）"
    },
    {
        "id": "the_wrong_tribute",
        "broadcast_text": "你们来到了猫神的神龛前，准备供奉祭品。按照传统，应该供奉最肥美的鱼。但你看到旁边有个选项，可以供奉【金钱】，据说这样能获得财运。",
        "choices": { "1": "（供奉一条【金枪鱼】）（需拥有）", "2": "（供奉1000小鱼干）" },
        "timeout_text": "（祭拜的时间过了，神龛的光芒黯淡了下去。）"
    },
    {
        "id": "a_test_of_loyalty",
        "broadcast_text": "神秘商人再次出现，他指着年年说：“把你这只猫娘卖给我，我给你【猫神的祝福】x10，外加50000小鱼干。这笔交易，你无法拒绝。”他的语气不容置疑。",
        "choices": { "1": "“...我卖。”", "2": "“就算你把全世界给我，我也不卖！”" },
        "timeout_text": "（“无趣的选择。”神秘商人摇了摇头，消失在阴影中。）"
    },
    {
        "id": "echo_of_the_past",
        "broadcast_text": "你们误入一处被遗忘的遗迹，墙壁上残留的能量让年年非常痛苦，她抱着头跪倒在地。“头...好痛...好多声音...”她似乎正在被过去的噩梦侵蚀。",
        "choices": { "1": "（紧紧抱住她，用自己的体温安抚她）", "2": "（用力摇晃她，试图让她清醒）" },
        "timeout_text": "（遗迹的能量似乎耗尽了，年年自己慢慢恢复了平静。）"
    }
] 
# ---
# §2. 事件响应逻辑
# 唯一响应机制的核心，确保只有第一个做出正确选择的人才能触发。
# ---

def is_valid_event_response() -> Rule:
    """一个规则，用于判断消息是否是对当前全局事件的有效回应。"""
    async def _rule(event: GroupMessageEvent) -> bool:
        active_event_state = bot_state.get("active_global_event", {})
        
        # 1. 检查是否存在一个有效的、正在进行的事件
        event_id = active_event_state.get("event_id")
        if not event_id:
            return False
        
        # 2. 检查是否该事件已经被人回应（这是“第一响应者”机制的关键）
        if active_event_state.get("responder_id"):
            return False

        # 3. 找到当前事件的定义
        current_event_data = next((e for e in INTERACTIVE_STORY_EVENTS if e["id"] == event_id), None)
        if not current_event_data:
            bot_state["active_global_event"] = {"event_id": None, "trigger_time": 0.0, "responder_id": None} # 清理无效状态
            return False
            
        # 4. 检查玩家的回复是否是事件的有效选项之一
        choice = event.get_plaintext().strip()
        if choice in current_event_data.get("choices", {}):
            return True
            
        return False
    return Rule(_rule)

event_response_matcher = on_message(rule=is_valid_event_response(), priority=4, block=True)

@event_response_matcher.handle()
@log_item_stats
async def handle_event_response(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    """处理玩家对全局事件的回应。"""
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    original_assets = {
        key: copy.deepcopy(user.get(key))
        for key in ("fish_count", "favorability", "inventory", "active_buffs")
    }
    pending_achievements = []
    pending_item_stats = []

    def produce_item(item_name, count):
        pending_item_stats.append(("produce", item_name, count))

    def consume_item(item_name, count):
        pending_item_stats.append(("consume", item_name, count))
    choice = event.get_plaintext().strip()
    
    # 加锁：立刻标记此人为响应者，防止并发问题
    active_event_state = bot_state["active_global_event"]
    active_event_state["responder_id"] = user_id
    
    event_id = active_event_state["event_id"]
    is_rigged = active_event_state.get("is_rigged", False) # 读取暗箱标记
    response_text = ""

# ---
    # 【安全暗箱方案】：定义一个局部伪随机函数，替代 _rand()
    # 如果是暗箱模式，永远返回 0.0 (必中大奖)；否则正常返回随机小数
    # ---
    _rand = lambda: 0.0 if is_rigged else random.random()

    if is_rigged:
        print(f"[暗箱操作] 已锁定事件 {event_id} 的 RNG，准备为用户 {user_id} 发放大奖！")

    if event_id == "shooting_star":
        if choice == "1":
            if _rand() < 0.35:
                fish_gain = random.randint(150, 300)
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                response_text = f"你的愿望非常朴素，流星竟然真的丢下了一个沉甸甸的包裹，里面装着【{fish_gain}】条小鱼干！年年眼睛都变成了星星的形状：“哇！你是什么许愿神仙！今天我要吃十条！”"
            else:
                fish_loss = random.randint(30, 80)
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                response_text = f"你大喊着要小鱼干，结果流星“吧唧”一声砸穿了屋顶，正中你的小鱼干储藏罐！损失了【{fish_loss}】条小鱼干...年年气鼓鼓地揪着你的衣角：“笨蛋笨蛋！都怪你许愿太大声了啦！我的小鱼干呜呜呜...”"
        elif choice == "2":
            if _rand() < 0.6:
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = "年年似乎听到了你的心声，她惊讶地看了你一眼，然后脸颊微红地别过头去，小声说：“哼...我...我才不需要你许愿呢...不过...本小姐今天确实挺开心的。”（好感度+10）"
            else:
                favor_loss = 5
                user['favorability'] -= favor_loss
                response_text = "你闭上眼睛虔诚许愿，结果年年在一旁打了个大大的喷嚏，把浪漫的气氛全破坏了。“呜...好冷...大半夜看什么流星嘛，我要回去睡觉了！”（好感度-5）"
        elif choice == "3":
            if _rand() < 0.7:
                favor_gain = 20
                user['favorability'] += favor_gain
                add_user_memory(user_id, 'wish', '和年年成为家人', 30)

                pending_achievements.append("星空下的约定")

                response_text = "“一家人...”年年小声地念着这个词，眼角似乎有些湿润，她轻轻拉住你的袖口：“嗯...我也是...这么想的...不许反悔哦。”（好感度大幅提升了20点！并记住了这个温暖的约定。）"
            else:
                favor_loss = 10
                user['favorability'] -= favor_loss
                response_text = "“哈？一辈子？你是在打什么坏主意吗！”年年像被踩了尾巴一样跳开，警惕地看着你，脸却红到了耳朵根，“休想用这种甜言蜜语骗走我的小鱼干！”（她害羞地逃跑了，好感度-10）"

    elif event_id == "glowing_flower":
        if choice == "1":
            if _rand() < 0.3:
                favor_gain = 5
                item_gain = "回忆的种子"
                user['inventory'].append(item_gain)
                user['favorability'] += favor_gain
                produce_item(item_gain, 1)
                response_text = f"你小心翼翼地摘下花，它化作了一粒发光的【{item_gain}】落在你手心。“哇...好温暖的感觉，谢谢你把它送给我。”年年开心地收下了。（获得了【{item_gain}】x1，好感度+5）"
            else:
                favor_loss = 8
                user['favorability'] -= favor_loss
                response_text = "你粗鲁地扯下了那朵花，光芒瞬间熄灭，变成了一株枯草。年年失落地垂下耳朵：“...它死掉了...你这个人怎么毛手毛脚的...”（好感度-8）"
        elif choice == "2":
            if _rand() < 0.5:
                favor_gain = 12
                user['favorability'] += favor_gain
                response_text = "你决定不去打扰它。花朵似乎感受到了善意，光芒轻柔地拂过年年的脸颊。“嗯...让它留在这里，也是一种温柔呢。”年年看着你的眼神变得更加柔和了。（好感度+12）"
            else:
                fish_loss = 20
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                response_text = f"你们正静静欣赏着，一头野猪突然窜出来把花连根吃掉，顺便还撞飞了你口袋里的【{fish_loss}】条小鱼干！“呜哇！我的花！你的钱！”年年吓得拉着你落荒而逃。"

    elif event_id == "old_diary_page":
        if choice == "1":
            if _rand() < 0.4:
                favor_gain = 15
                user['favorability'] += favor_gain
                add_user_memory(user_id, 'past', '讨论了年年可能的过去', 14)
                response_text = "“我自己的...吗？”年年看着日记，陷入了沉思...“也许吧...谢谢你，愿意听我这些乱七八糟的事情。感觉好像离真相又近了一步。”（好感度+15）"
            else:
                favor_loss = 5
                user['favorability'] -= favor_loss
                response_text = "“怎么可能啦！本小姐的字才没有这么难看！”年年傲娇地把纸片一丢，“不要随便把别人的黑历史安在我头上！”（好感度-5）"
        elif choice == "2":
            if _rand() < 0.3:
                fish_gain = 50
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                response_text = f"“说的也是，管它呢。”年年把纸片翻过来，惊呼：“哇！背面竟然画着藏宝图！”你们顺着线索找到了【{fish_gain}】条小鱼干！"
            else:
                fish_loss = 30
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                response_text = f"你刚把纸片收起来，一张罚单贴在了你脸上：乱捡垃圾罚款【{fish_loss}】小鱼干！年年一脸嫌弃：“咦惹，你什么都往口袋里塞，脏死了啦！”"

    elif event_id == "lost_spirit":
        if choice == "1":
            cost = 20
            if user['fish_count'] >= cost:
                if _rand() < 0.4:
                    user['fish_count'] -= cost
                    consume_item("小鱼干", cost)
                    item_gain = "星之凝胶"
                    user['inventory'].append(item_gain)
                    produce_item(item_gain, 1)
                    response_text = f"你慷慨地拿出{cost}条小鱼干，小狐狸开心地吃完后，在你脚边留下了一团亮晶晶的【{item_gain}】。年年在一旁羡慕地舔了舔嘴唇：“好像很好吃的样子...”"
                else:
                    user['fish_count'] -= cost
                    consume_item("小鱼干", cost)
                    favor_loss = 10
                    user['favorability'] -= favor_loss
                    response_text = f"小狐狸一口吞下{cost}条小鱼干，非但没给东西，还打了个饱嗝跑了！年年心疼得直掉眼泪：“你这个败家子！那可是我的口粮！呜呜呜便宜那个白眼狼了！”（好感度-10）"
            else:
                response_text = "你想给它吃，却发现口袋空空。小狐狸鄙视地看了你一眼，消失了。年年也叹了口气。"
        elif choice == "2":
            if _rand() < 0.6:
                favor_gain = 12
                user['favorability'] += favor_gain
                response_text = "你温柔地安抚它。它似乎听懂了，亲昵地蹭了蹭年年，化作点点星光消失了。“你这个人...其实还挺温柔的嘛。”年年小声嘀咕。（好感度+12）"
            else:
                favor_loss = 8
                user['favorability'] -= favor_loss
                response_text = "你试图和它交流，结果发音不准，小狐狸以为你在骂它，狠狠地咬了你一口跑了！年年在一旁笑得打滚：“噗哈哈哈！笨蛋两脚兽，连狐狸语都不会说！”（好感度-8）"
            
    elif event_id == "rainy_day_sadness":
        if choice == "1":
            if _rand() < 0.7:
                favor_gain = 15
                user['favorability'] += favor_gain
                response_text = "你轻轻地摸了摸年年的头，她没有躲开，反而顺从地蹭了蹭你的手心。“...有你在身边，下雨天好像也没那么讨厌了。”（好感度+15）"
            else:
                favor_loss = 5
                user['favorability'] -= favor_loss
                response_text = "你刚伸手，手上残留的静电电了她一下！“喵呜！你干嘛电我！讨厌！”她炸着毛跑开了。（弄巧成拙，好感度-5）"
        elif choice == "2":
            if _rand() < 0.5:
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = "你手舞足蹈地讲了个冷笑话，年年先是愣住，然后“噗嗤”一声笑了出来：“好、好冷...但是你笨笨的样子好好笑。谢谢你啦。”（好感度+10）"
            else:
                favor_loss = 5
                user['favorability'] -= favor_loss
                response_text = "你讲了个自认为好笑的笑话。空气突然安静，只能听到外面的雨声。年年用看傻子的眼神看着你：“...你觉得好笑吗？”（好感度-5）"
        elif choice == "3":
            if _rand() < 0.8:
                favor_gain = 12
                user['favorability'] += favor_gain
                response_text = "温热的牛奶驱散了寒意。她小口地喝着，尾巴开心地摇摆起来。“呼...真好喝，算你有良心。”（好感度+12）"
            else:
                fish_loss = 20
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                response_text = f"你手一抖，热牛奶全洒在了年年最喜欢的毯子上！赔偿干洗费【{fish_loss}】小鱼干！“呜哇！我的毯子！笨手笨脚的两脚兽！”"

    elif event_id == "forgotten_lullaby":
        if choice == "1":
            favor_loss = 2
            user['favorability'] -= favor_loss
            response_text = "“...也是呢。”年年看起来有点失望，似乎觉得你不太在意她的烦恼。（好感度-2）"
        elif choice == "2":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你试着和她一起哼唱，虽然你们的调都跑到天边去了，但年年却笑得很开心。“虽然还是没想起来，但是...谢谢你陪我。”（好感度+5）"
            
    elif event_id == "mysterious_box":
        if choice == "1":
            favor_gain = 3
            user['favorability'] += favor_gain
            response_text = "得到你的鼓励，年年“嗖”地一下就钻进了箱子！她在里面幸福地打滚，并宣布这是她的新王座！（好感度+3）"
        elif choice == "2":
            if _rand() < 0.1:
                fish_gain = 1500
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 5
                user['favorability'] += favor_gain
                response_text = f"你小心翼翼地打开箱子，发现里面竟然是别人遗失的私房钱！足足有【{fish_gain}】条小鱼干！年年眼睛都直了：“哇！你是什么寻宝雷达！”（发横财，好感度+{favor_gain}）"
            else:
                fish_loss = 600
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 25
                user['favorability'] += favor_gain
                response_text = f"你觉得箱子不对劲，刚打开一条缝，里面竟然弹出一个生锈的捕兽夹！你下意识把年年推开，自己的手腕却被划伤，去医院处理花掉了【{fish_loss}】条小鱼干！年年吓得眼泪汪汪，一边给你吹伤口一边哭：“呜呜...大笨蛋！谁要你多管闲事挡在我前面了...”虽然破财，但她彻底被你的保护感动。（破财挡灾，好感度+{favor_gain}）"
            
    elif event_id == "laser_pointer_dot":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你加入了这场狂欢！你和年年在墙壁和天花板上展开了一场激烈又欢乐的追逐战！年年玩得不亦乐乎！（好感度+5）"
        elif choice == "2":
            favor_loss = 3
            user['favorability'] -= favor_loss
            response_text = "你无情地戳穿了真相，年年愣了一下，随即感到索然无味，兴致缺缺地走开了。（年年觉得你很无趣，好感度-3）"

    elif event_id == "high_shelf_temptation":
        if choice == "1":
            favor_gain = 3
            user['favorability'] += favor_gain
            response_text = "“嘿嘿，我就知道你也这么想！”年年得到支持，一爪子把杯子推了下去！“啪”的一声，你们相视一笑，充满了恶作剧成功的快乐！（好感度+3）"
        elif choice == "2":
            fish_loss = 20
            user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
            consume_item("小鱼干", fish_loss)
            response_text = f"“知道了知道了...”年年不情愿地收回了爪子，结果尾巴一甩，还是把杯子扫了下去！“呜哇！不、不关我事！”\n（结果，你因为没能阻止，被主人罚了【{fish_loss}】条小鱼干赔偿。）"
            
    elif event_id == "cat_gift":
        if choice == "1":
            if _rand() < 0.15:
                fish_gain = 2500
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 15
                user['favorability'] += favor_gain
                response_text = f"你强忍着恶心接过礼物，结果仔细一看，这居然是极其罕见的【月光幻蝶】标本！一位路过的昆虫学家激动地用【{fish_gain}】条小鱼干高价买下了它！年年得意地扬起下巴：“哼哼，本小姐送的礼物怎么可能是凡品！”（获得巨款，好感度+{favor_gain}）"
            else:
                fish_loss = 1000
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 25
                user['favorability'] += favor_gain
                response_text = f"你为了不让年年伤心，闭着眼睛猛夸礼物。结果你不小心碰到了飞蛾的毒粉，浑身起满红疹，去医院挂急诊花掉了【{fish_loss}】条小鱼干！年年内疚极了，守在你的病床前整整一夜没有合眼：“对不起...我只是想把最好的给你...你个大笨蛋，有毒都不会躲的吗...”她深深感受到了你的包容。（住院破财，但赢得了猫娘的心，好感度+{favor_gain}）"
        elif choice == "2":
            favor_loss = 20
            user['favorability'] -= favor_loss
            response_text = f"年年被你的反应吓了一跳，叼着她的宝贝礼物，委屈地跑掉了。你糟蹋了她的一番心意，她好几天都不想理你。（好感度-{favor_loss}）"
    
    elif event_id == "stuck_on_tree":
        if choice == "1":
            if _rand() < 0.2:
                fish_gain = 500
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = f"“小鱼干？！”年年眼睛一亮，竟然激发了猫科动物的潜能，在空中一个完美的三百六十度转体平稳落地！顺便还砸中了一个藏在树上的松鼠金库，掉出了【{fish_gain}】条小鱼干！“哼哼，本小姐出马，一个顶俩！”（惊喜收获，好感度+{favor_gain}）"
            else:
                fish_loss = 800
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 20
                user['favorability'] += favor_gain
                response_text = f"“小鱼干？！”年年激动地一跳，结果直接踩空摔了下来！你眼疾手快冲上去稳稳接住了她，但巨大的冲击力让你摔了个四脚朝天，口袋里的【{fish_loss}】条小鱼干也掉进下水道冲走了。“呜...对不起，害你破财了...”年年趴在你胸口，内疚又感动地蹭了蹭你。（虽然破财，但英雄救美成功，好感度+{favor_gain}）"
        elif choice == "2":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你很快找来了梯子，小心翼翼地把年年救了下来。她心有余悸地抱着你，小声说：“...谢谢...”（好感度+5）"
            
    elif event_id == "mysterious_merchant":
        if choice == "1":
            cost = 888
            if user['fish_count'] >= cost:
                user['fish_count'] -= cost
                consume_item("小鱼干", cost)
                # 引入随机概率：20%大成功，80%被骗（资源回收点）
                if _rand() < 0.2:
                    item_gain = "幸运四叶草饼干"
                    user['inventory'].append(item_gain)
                    produce_item(item_gain, 1)
                    favor_gain = 15
                    user['favorability'] += favor_gain

                    pending_achievements.append("星际捡漏王")

                    response_text = f"你爽快地支付了{cost}小鱼干。商人将【{item_gain}】交给了你，居然是真的神级道具！年年眼睛亮晶晶地看着你，崇拜地说：“哇！你眼光真好！跟着你有肉吃！”（好感度+{favor_gain}）"
                else:
                    favor_loss = 15
                    user['favorability'] -= favor_loss
                    response_text = f"你支付了{cost}小鱼干，商人丢给你一个破纸包后瞬间化作黑烟消失！打开一看，里面是一块发霉的石头！年年气得直跺脚，眼泪都在打转：“笨蛋笨蛋！那可是我们攒了好久的小鱼干！你这个败家子！”（你被骗了，好感度-{favor_loss}）"
            else:
                response_text = f"你摸了摸口袋，发现小鱼干不够支付{cost}的天价！商人嫌弃地看了你们一眼：“穷光蛋别耽误我做生意。”然后消失了。"
        elif choice == "2":
            # 拒绝购买也不再是固定收益，有概率触发商人掉落物品
            if _rand() < 0.4:
                fish_gain = 150
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 8
                user['favorability'] += favor_gain
                response_text = f"“哼，说不定真是骗子！”年年拉着你转身就跑。商人急忙来拦，结果腰包拉链开了，掉出了【{fish_gain}】条小鱼干！年年眼睛手快地捡起来：“嘿嘿，算是精神损失费啦！”（好感度+{favor_gain}）"
            else:
                favor_gain = 2
                user['favorability'] += favor_gain
                response_text = "“哼，说不定真是骗子！”年年赞同地点点头，拉着你一起跑开了。（你们躲过了一次可能的骗局，年年觉得你很机智，好感度+2）"


    elif event_id == "lost_wallet":
        if choice == "1":
            # 归还钱包：70%好人好报，30%被反咬一口（剧情反转）
            if _rand() < 0.7:
                favor_gain = 15
                fish_gain = 100
                user['favorability'] += favor_gain
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                add_user_memory(user_id, 'good_deed', '归还了丢失的钱包', 7)
                response_text = f"你们按照名片找到了失主，他非常感谢你们，并给了你们【{fish_gain}】条小鱼干作为谢礼！年年骄傲地挺起胸膛：“哼，我们可是拾金不昧的好孩子！”（好感度+{favor_gain}）"
            else:
                favor_gain = 5
                fish_loss = 50
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                user['favorability'] += favor_gain
                response_text = f"你们把钱包还给失主，对方却一口咬定里面少了钱，强行扣了你们【{fish_loss}】条小鱼干！你正要发作，年年却挡在你前面，弓起背发出愤怒的低吼：“不许你欺负他！明明是我们好心送回来的！”（好心没好报，但年年坚定地站在你这边，好感度+{favor_gain}）"
        elif choice == "2":
            # 私吞钱包：高风险博弈，重度资源回收点
            if _rand() < 0.4:
                favor_loss = 15
                fish_gain = 300
                user['favorability'] -= favor_loss
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                response_text = f"四下无人，你们决定将钱包私吞，从中获得了【{fish_gain}】条小鱼干！年年心虚地把小鱼干藏进尾巴里，一整个下午都紧张兮兮的，生怕警察找上门。（这种行为似乎不太好，年年对你的好感度-{favor_loss}）"
            else:
                favor_loss = 40
                fish_loss = 500
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                user['favorability'] -= favor_loss

                pending_achievements.append("贪小便宜吃大亏")

                response_text = f"你们刚把小鱼干揣进兜里，治安官就从草丛里跳了出来！“好啊，抓到小偷了！”作为惩罚，你不仅交出了钱包，还被倒扣了【{fish_loss}】条小鱼干的罚款！年年被吓得躲在你背后哭了出来：“呜呜呜...以后再也不贪小便宜了...”（你做出了糟糕的表率，好感度-{favor_loss}）"    

    elif event_id == "kitchen_disaster":
        if choice == "1":
            if _rand() < 0.3:
                favor_gain = 5
                user['favorability'] += favor_gain
                response_text = "你们合力把碎片藏好，并用番茄酱伪造了老鼠的脚印。居然真的蒙混过关了！你们相视一笑，感觉拥有了一个共同的小秘密。（好感度+5）"
            else:
                favor_loss = 15
                fish_loss = 500
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                user['favorability'] -= favor_loss
                response_text = f"你们拙劣的伪装被主人一眼识破！主人大发雷霆，不仅罚了你【{fish_loss}】条小鱼干，还连带着把年年也训了一顿。年年气鼓鼓地揪着你的头发：“都怪你出的馊主意！早知道还不如坦白呢！”（弄巧成拙，好感度-{favor_loss}）"
        elif choice == "2":
            if _rand() < 0.2:
                favor_gain = 15
                user['favorability'] += favor_gain
                response_text = "你们向主人坦白了一切。主人虽然心疼盘子，但被你们诚实的态度打动，不仅没惩罚还给了奖励。年年崇拜地看着你：“哇，原来实话实说真的有用！”（好感度+{favor_gain}）"
            else:
                favor_gain = 20
                fish_loss = 1000
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                user['favorability'] += favor_gain
                pending_achievements.append("可靠的避风港")

                response_text = f"你们坦白后，主人大发雷霆！关键时刻你挺身而出，主动承担了全额赔偿金【{fish_loss}】条小鱼干！免受惩罚的年年在一旁看呆了，眼眶红红地拉着你的衣角：“你...你为什么要替我赔那么多钱...大笨蛋...”虽然破了财，但你在她心里的形象无比高大！（破财挡灾，好感度+{favor_gain}）"

    elif event_id == "potion_deal":
        cost = 50
        if choice == "1":
            if user['fish_count'] >= cost:
                user['fish_count'] -= cost
                consume_item("小鱼干", cost)
                # 检查花盆是否已有作物。
                if _rand() < 0.5:
                    response_text = "你把药水浇了下去，花盆里的植物瞬间枯萎了！“啊！我的宝贝！”年年伤心地大叫。看来赌博失败了..."
                else:
                    response_text = "你把药水浇了下去，只见一道绿光闪过，植物瞬间成熟结果了！“哇！好厉害！”年年惊讶地说。你获得了额外的收成！"
            else:
                response_text = "你想买，但发现小鱼干不够支付药水钱，炼金术士不耐烦地走掉了。"
        elif choice == "2":
            response_text = "你拒绝了炼金术士，年年也觉得这东西不靠谱，你们一起离开了。"
    
    elif event_id == "pillow_fort":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你和年年齐心协力，用枕头、毯子和沙发垫，建造起了一座宏伟又温暖的城堡！你们在里面玩得不亦乐乎。（好感度+5）"
        elif choice == "2":
            favor_loss = 3
            user['favorability'] -= favor_loss
            response_text = "年年失望地“喵”了一声，自己一个人开始搭建。你在一旁看着，感觉好像错过了什么。（好感度-3）"

    elif event_id == "imitate_human":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "在你的帮助下，年年终于能摇摇晃晃地走上几步了！她开心地抱住你：“谢谢你！你真是个好老师！”（好感度+5）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "年年发现了你在偷笑，脸一下子就红了，她气鼓鼓地变回猫的样子跑掉了，一天都没再理你。（好感度-5）"

    elif event_id == "giant_catnip":
        if choice == "1":
            if _rand() < 0.15:
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = "你大着胆子撸了她的尾巴。没想到陷入幻觉的年年不仅没发火，反而把你当成了一条巨型小鱼干，一把抱住你的胳膊猛蹭，发出巨大的呼噜声：“嘿嘿...好大好软的鱼干...”你度过了天堂般的十分钟！（吸猫大成功，好感度+{favor_gain}）"
            else:
                favor_loss = 10
                user['favorability'] -= favor_loss
                response_text = "你刚碰到她的尾巴，年年就像触电一样瞬间清醒，一爪子拍在你的手背上！“你、你你你这个变态两脚兽！竟敢趁猫之危占我便宜！”（作案失败被抓现行，好感度-{favor_loss}）"
        elif choice == "2":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你废了九牛二虎之力把年年从猫薄荷旁边拖走。她清醒后脸红着向你道谢：“谢谢你...刚才感觉灵魂都要飘到外太空了...”（好感度+5）"
    
    elif event_id == "staring_contest":
        if choice == "1":
            if _rand() < 0.5:
                favor_gain = 3
                user['favorability'] += favor_gain
                response_text = "经过一番激烈的对视，你最终以微弱的优势获胜！年年不情愿地“汪”了一声，脸都红了。（好感度+3）"
            else:
                favor_loss = 3
                user['favorability'] -= favor_loss
                response_text = "年年的眼睛像无底的深潭，你最终还是忍不住眨了眼！“你输啦！快学小狗叫！”年年得意地叉着腰。（你只好“汪”了一声，好感度-3）"
        elif choice == "2":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你爽快地认输，并惟妙惟肖地“汪”了一声。年年被你逗得哈哈大笑：“你这家伙，还挺能屈能伸的嘛！”（好感度+5）"
    
    # ... 其余事件的逻辑 ...
    elif event_id == "fishing_rod_broken":
        if choice == "1":
            cost = 300
            if user['fish_count'] >= cost:
                user['fish_count'] -= cost
                consume_item("小鱼干", cost)
                if _rand() < 0.2:
                    fish_gain = 2000
                    user['fish_count'] += fish_gain
                    produce_item("小鱼干", fish_gain)
                    favor_gain = 15
                    user['favorability'] += favor_gain
                    response_text = f"你花了{cost}小鱼干，竟然从路过的神秘商人那买到了一根【传说中的黄金钓竿】！刚一下水就钓上了装满【{fish_gain}】小鱼干的宝箱！年年眼睛变成了星星眼：“哇！你简直是钓鱼之神！”（大丰收，好感度+{favor_gain}）"
                else:
                    fish_loss = 800
                    user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                    consume_item("小鱼干", fish_loss)
                    favor_gain = 30
                    user['favorability'] += favor_gain
                    response_text = f"你花了{cost}小鱼干买了一根新鱼竿，结果是劣质假货！刚甩竿就断了，你为了抓住断掉的线，扑通一声掉进河里，口袋里的【{fish_loss}】条小鱼干也被水冲走了！你像个落汤鸡一样爬上岸，年年心疼得直掉眼泪，一边用自己的毛巾给你擦水一边哭：“呜呜...笨蛋！为了哄我开心连命都不要了吗...”虽然破了大财，但你深深触动了她。（破财落水，但展现了真心，好感度+{favor_gain}）"
            else:
                response_text = "你想买，但发现小鱼干不够...年年看起来更伤心了。"
        elif choice == "2":
            favor_gain = 10
            user['favorability'] += favor_gain
            response_text = "你用不知名的材料和胶带，奇迹般地把鱼竿修好了！年年崇拜地看着你：“哇！你好厉害！这根鱼竿是我们友谊的见证！”（好感度+10）"

    elif event_id == "strange_food":
        if choice == "1":
            fish_gain = 50
            favor_gain = 5
            user['fish_count'] += fish_gain
            user['favorability'] += favor_gain
            produce_item("小鱼干", fish_gain)
            pending_achievements.append("闭眼狂吃")
            response_text = f"你鼓起勇气尝了一口，发现味道意外地还不错！酸酸甜甜的！你获得了年年奖励的【{fish_gain}】小鱼干！（年年觉得你很有勇气，好感度+5）"
        elif choice == "2":
            response_text = "你摇了摇头，年年也觉得这东西不安全，最后你们一起把它处理掉了。"
    
    elif event_id == "singing_contest":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你们进行了一场灵魂合唱，虽然歌声有点“惊天动地”，但你们都非常开心。（好感度+5）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "年年发现了你捂耳朵的小动作，生气地停止了歌唱。“我的歌声有那么难听吗！你这个没有艺术细胞的家伙！”（好感度-5）"
    
    elif event_id == "story_time":
        if choice == "1":
            response_text = "“对对对！就是这个！”年年一拍爪子，继续讲了下去，虽然故事还是很老套，但她很开心。"
        elif choice == "2":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "“是我？”年年愣了一下，然后得意地叉起腰：“没错！从前有座山，山里住着全宇宙最可爱的小猫娘年年！哼哼，这个故事本小姐很满意！”（好感度+5）"
            
    elif event_id == "secret_base_found":
        if choice == "1":
            if _rand() < 0.2:
                fish_gain = 500
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = f"你眼疾手快，把小鱼干全塞进了自己的背包！主人巡视了一圈没发现异常。年年激动地抱住你：“太棒了！为了奖励你，分你【{fish_gain}】条小鱼干作封口费！”（瞒天过海，好感度+{favor_gain}）"
            else:
                fish_loss = 1500
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 40
                user['favorability'] += favor_gain
                response_text = f"你刚把小鱼干塞进背包，就被主人当场抓获！为了不让年年挨骂，你一口咬定是自己偷拿的。主人大发雷霆，不仅没收了赃物，还重罚了你【{fish_loss}】条小鱼干！年年躲在角落里，看着你替她背下所有黑锅，眼眶通红：“你...你为什么要替我顶罪...大笨蛋...”她对你的保护欲感动得一塌糊涂。（替猫娘顶罪破财，好感度猛涨+{favor_gain}）"
        elif choice == "2":
            favor_loss = 15
            user['favorability'] -= favor_loss
            response_text = "年年主动上交了小鱼干，被主人表扬了。但她觉得是你出的馊主意，害她失去了自己的小金库，一整天都在生闷气。（你的提议让她很失落，好感度-{favor_loss}）"
            
    elif event_id == "magic_mirror":
        if choice == "1":
            favor_gain = 3
            user['favorability'] += favor_gain
            response_text = "“嘿嘿，我就知道！”年年对着镜子做了个鬼脸，镜子里的影像也做了个鬼脸，你们都笑了。（好感度+3）"
        elif choice == "2":
            response_text = "“骗我？不可能！”年年不信，结果镜子突然裂开了一条缝，影像也消失了。年年吓了一跳。"
    
    elif event_id == "sleepwalking":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你像照顾小孩子一样把年年引导回床上，帮她盖好被子。第二天她知道后，脸红着向你道谢。（好感度+5）"
        elif choice == "2":
            response_text = "年年迷迷糊糊地拿起胡萝卜啃了一口，“吧唧吧唧...今天的鱼干怎么是脆的...”第二天她发现自己啃了半根胡萝卜，羞愤地追了你一整天。"
            
    elif event_id == "fashion_show":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "得到你的夸奖，年年更加自信了，她甚至走出了一段猫步！“哼哼，本猫娘的魅力无人能挡！”（好感度+5）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "年年听到你的笑声，羞愤地脱下衣服，一整天都没理你。（好感度-5）"
            
    elif event_id == "treasure_map":
        if choice == "1":
            if _rand() < 0.15:
                fish_gain = 2000
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = f"你们跟着地图，最终在一个树洞里找到了一个宝箱！里面装了足足【{fish_gain}】条小鱼干！年年欢呼雀跃：“好耶！我就知道本猫娘的直觉最准了！”（寻宝成功，好感度+{favor_gain}）"
            else:
                fish_loss = 800
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 30
                user['favorability'] += favor_gain
                pending_achievements.append("护妻狂魔")
                response_text = f"你们跟着地图走进了死胡同，突然跳出几个蒙面强盗！“这是个圈套！”你大吼一声，将年年用力推出包围圈，自己被揍了一顿并被抢走了【{fish_loss}】条小鱼干。脱险后，年年一边用衣袖给你擦鼻血一边哽咽：“呜...破宝藏我不要了，只要你好好的就行...”你的勇敢让她倾心。（护妻破财，好感度+{favor_gain}）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = f"“真没劲...”年年失望地把地图收了起来，觉得你缺乏冒险精神。（好感度-{favor_loss}）"
            
    elif event_id == "soap_bubble":
        if choice == "1":
            favor_gain = 3
            user['favorability'] += favor_gain
            response_text = "你们的比赛让整个场地都充满了五彩斑斓的泡泡，像仙境一样，你们玩得很开心。（好感度+3）"
        elif choice == "2":
            favor_loss = 3
            user['favorability'] -= favor_loss
            response_text = "你戳破了年年吹出的最大的一个泡泡，她生气地鼓起了腮帮子。“你破坏了我的梦！”（好感度-3）"
            
    elif event_id == "shadow_play":
        if choice == "1":
            favor_gain = 3
            user['favorability'] += favor_gain
            response_text = "“真的吗！”年年受到鼓励，越玩越起劲，甚至做出了一只惟妙惟肖的蝴蝶！（好感度+3）"
        elif choice == "2":
            favor_loss = 3
            user['favorability'] -= favor_loss
            response_text = "“哪里不像了！明明就很像！”年年不服气地争辩，最后生气地不玩了。（好感度-3）"
            
    elif event_id == "detective_game":
        if choice == "1":
            response_text = "“嗯...你的证词很有力。”年年摸着下巴，点了点头，排除了你的嫌疑。"
        elif choice == "2":
            fish_loss = 10
            user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
            consume_item("小鱼干", fish_loss)
            response_text = f"“果然是你！”年年人赃并获，罚你上交了【{fish_loss}】条小鱼干作为补偿！"

# 事件效果处理
# 剧情互动类
    elif event_id == "dream_visitor":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            add_user_memory(user_id, 'dream', '看到了年年的星光蝴蝶', 14)
            response_text = "“你也看得到？”年年很开心，“它叫小光，是我在梦里认识的朋友！”星光蝴蝶在你指尖停留片刻，你感到一阵暖意。（好感度+5，并记住了这个秘密。）"
        elif choice == "2":
            favor_loss = 3
            user['favorability'] -= favor_loss
            response_text = "“...是吗。”年年脸上的光彩黯淡了下去，“也许...是我看错了。”（她觉得你无法理解她的世界，好感度-3）"
            
    elif event_id == "old_photo":
        if choice == "1":
            favor_gain = 10
            user['favorability'] += favor_gain
            add_user_memory(user_id, 'past', '和年年一起看到了疑似她家人的照片', 30)
            response_text = "“妈妈...”年年喃喃自语，眼眶湿润了。她小心翼翼地把照片收好，对你露出了一个感激的微笑。“谢谢你...让我又想起来了一点点。”（你触碰到了她内心最柔软的地方，好感度+10）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "“...说的也是。”年年看起来很失落，她默默地把照片放回了原处。（你否定了她的过去，让她感到难过，好感度-5）"

    elif event_id == "stargazing_constellation":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            item_gain = "一小撮星尘"
            user['inventory'].append(item_gain)
            produce_item(item_gain, 1)
            response_text = f"“嘿嘿，我就知道你也这么觉得！”年年很开心。一束星光仿佛回应你们一般落下，在你手中留下了一份小礼物。（好感度+5，获得【{item_gain}】x1）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "“什么嘛！一点想象力都没有！”年年生气地鼓起了腮帮子，“你这个没有梦想的两脚兽！”（你打击了她的兴致，好感度-5）"

    elif event_id == "mystery_music_box":
        if choice == "1":
            favor_gain = 15
            user['favorability'] += favor_gain
            add_user_memory(user_id, 'past', '陪年年听完了神秘的摇篮曲', 30)
            response_text = "你静静地陪着她，直到旋律结束。年年擦了擦眼泪，对你小声说：“...谢谢你陪着我。这个旋律...让我想起了一个很温暖的怀抱...”（你的陪伴给了她巨大的安慰，好感度+15）"
        elif choice == "2":
            favor_loss = 10
            user['favorability'] -= favor_loss
            response_text = "“我...我才没有哭！”年年被你一说，立刻擦干眼泪，嘴硬地反驳。但她把音乐盒合上，一整天都没再和你说话。（你破坏了气氛，让她很伤心，好感度-10）"

    elif event_id == "shared_umbrella":
        if choice == "1":
            favor_gain = 8
            user['favorability'] += favor_gain
            response_text = "你们紧紧地挤在一起，雨水打在荷叶上发出“滴答”的声响，像一首宁静的歌。虽然肩膀还是湿了，但你们的心感觉很近。（好感度+8）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "“哼，那你自己淋雨好了！”年年生气地把荷叶丢给你，自己躲到了屋檐下。（你真是个不懂浪漫的笨蛋，好感度-5）"

    elif event_id == "baking_contest":
        if choice == "1":
            if _rand() < 0.2:
                fish_gain = 3000
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 15
                user['favorability'] += favor_gain
                response_text = f"你们默契配合，烤出的【星空猫爪饼干】震惊了评委，勇夺冠军！获得了【{fish_gain}】条小鱼干的大奖！年年兴奋地跳进你怀里：“好耶！我们是天下第一！”（名利双收，好感度+{favor_gain}）"
            else:
                fish_loss = 2000
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 35
                user['favorability'] += favor_gain
                response_text = f"你们干劲满满，结果烤箱温度过高突然爆炸！千钧一发之际你猛地把年年护在身下，自己却被炸得满脸黑灰。你赔偿了社区【{fish_loss}】条小鱼干的设备损失费。年年看着你狼狈的样子，心疼地用爪子帮你擦脸：“呜...明明是个笨蛋，干嘛要挡在我前面...”她完全不在乎比赛了，满眼都是你。（舍身护妻，虽然破财但好感度飙升+{favor_gain}）"
        elif choice == "2":
            favor_loss = 15
            user['favorability'] -= favor_loss
            response_text = f"“...真没劲。”年年失望地把传单揉成一团丢掉了。她觉得你缺乏陪她一起胡闹的热情。（好感度-{favor_loss}）"
    
    elif event_id == "cat_parade":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你用路边的野花为年年编织了一个漂亮的花环，她戴上后开心地加入了猫咪的队伍，和它们一起跳起了神秘的舞蹈！（好感度+5）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "“哦...”年年看着远去的猫咪队伍，眼神里充满了向往和失落。（好感度-5）"
            
    elif event_id == "traveling_bard":
        if choice == "1":
            favor_gain = 5
            fish_gain = 50
            user['favorability'] += favor_gain
            user['fish_count'] += fish_gain
            produce_item("小鱼干", fish_gain)
            response_text = f"吟游诗人很高兴遇到知音，他又唱了一首关于猫神赐福的歌，并送给你【{fish_gain}】条小鱼干作为谢礼。（好感度+5）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "“哼，无趣的凡人。”吟游诗人不再理你，年年也觉得你很扫兴。（好感度-5）"

    elif event_id == "forgotten_toy":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "年年愣了一下，然后用力点头：“嗯！现在有你就够了！”她把兔子玩偶放回原处，但脸上露出了释然的微笑。（好感度+5）"
        elif choice == "2":
            favor_gain = 10
            user['favorability'] += favor_gain
            response_text = "你用针线和棉花，花了一下午的时间把兔子玩偶修补得焕然一新。年年看着修复好的玩偶，开心地抱住了你的手臂。（好感度+10）"

    elif event_id == "glowing_seed":
        if choice == "1":
            item_gain = "发光的神秘种子"
            user['inventory'].append(item_gain)
            produce_item(item_gain, 1)
            response_text = f"你们把种子带回了家，它现在静静地躺在你的背包里，等待着被种下。这是一个充满希望的决定。（获得【{item_gain}】x1）"
        elif choice == "2":
            response_text = "你们决定不碰那颗种子，小心翼翼地离开了。安全第一，这也许是正确的选择。"

    elif event_id == "helping_grandma":
        if choice == "1":
            favor_gain = 5
            user['favorability'] += favor_gain
            fish_gain = 30
            user['fish_count'] += fish_gain
            produce_item("小鱼干", fish_gain)
            response_text = f"在你们的帮助下，苹果很快就都回到了篮子里。老奶奶为了感谢你们，送了你们【{fish_gain}】条小鱼干。（年年觉得你是个好人，好感度+5）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "年年自己帮完了忙，回到你身边时，不满地瞪了你一眼。（年年觉得你很冷漠，好感度-5）"

    elif event_id == "art_critic":
        if choice == "1":
            favor_gain = 3
            user['favorability'] += favor_gain
            response_text = "画家受到你的鼓励，信心大增，并把这幅画送给了你们。（好感度+3）"
        elif choice == "2":
            favor_loss = 3
            user['favorability'] -= favor_loss
            response_text = "画家听了你的话，看起来很沮丧，撕掉了自己的画。（你伤害了一位艺术家的心，好感度-3）"

    elif event_id == "nap_time":
        if choice == "1":
            favor_gain = 10
            user['favorability'] += favor_gain
            response_text = "你像一座雕塑一样一动不动，直到手臂发麻。年年醒来后，舒服地伸了个懒腰，用脸颊蹭了蹭你表示感谢。（你的温柔让她感到了安心，好感度+10）"
        elif choice == "2":
            favor_loss = 5
            user['favorability'] -= favor_loss
            response_text = "你把年年叫醒，她迷迷糊糊地看了你一眼，然后气鼓鼓地跳走了。（你打扰了猫娘的睡眠，这是重罪！好感度-5）"

    elif event_id == "ancient_mural":
        if choice == "1":
            favor_gain = 10
            user['favorability'] += favor_gain
            add_user_memory(user_id, 'past', '发现了描绘年年宿命的古代壁画', 30)
            response_text = "“我的...故事吗...”年年抚摸着壁画上的猫耳剪影，眼神变得悠远。“也许...我想起来了...我的使命...”她转过头，对你露出了一个复杂的微笑。（你触及了世界的核心秘密，好感度+10）"
        elif choice == "2":
            response_text = "“也许吧。”年年没有反驳，但你感觉她似乎对你的回答有些失望。"

    elif event_id == "blessing_of_the_lake":
        if choice == "1":
            buff_gain = "湖之女神的祝福"
            user['active_buffs'].append({"name": buff_gain, "uses": 3}) # 祝福可生效 3 次。
            produce_item(buff_gain, 1)
            response_text = f"女神微笑着对你们点头，一道柔和的光芒融入了你们体内。“愿你们的旅途一帆风顺。”（你获得了【{buff_gain}】(持续3次)，在下次探险或净化时，会获得额外的好运！）"
        elif choice == "2":
            response_text = "“我是这片湖泊的意志，”女神的声音依旧温柔，“我感受到了你们对这个世界的善意，仅此而已。”说完，她便消失了。"

# 高风险惩罚类
    elif event_id == "cursed_relic":
        if choice == "1":
            # 15%超低概率暴富，85%极高概率大出血（疯狂的资源回收点）
            if _rand() < 0.15:
                fish_gain = 5000
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 20
                user['favorability'] += favor_gain
                response_text = f"你无视了年年的警告，一把抓起了纯金雕像。奇迹发生了！雕像表面的黑气散去，变成了一件稀世珍宝！你们把它卖了，换到了足足【{fish_gain}】条小鱼干！年年激动得直接扑进你怀里：“哇！！你简直是天才！今晚要吃豪华猫罐头！”（好感度+{favor_gain}）"
            else:
                favor_loss = 50
                user['favorability'] -= favor_loss
                # 扣除当前小鱼干的 40%，不足部分不额外扣除。
                fish_loss = int(user.get('fish_count', 0) * 0.4) 
                actual_loss = min(user.get('fish_count', 0), fish_loss)
                user['fish_count'] -= actual_loss
                consume_item("小鱼干", actual_loss)
                response_text = f"你拿起雕像的瞬间，它散发出刺耳的尖啸声！浓烈的黑气像活物一样钻进你的钱包，吞噬了你【{actual_loss}】条小鱼干！年年拼死把你撞开，自己却被黑气缠绕，痛苦地倒在地上。“呜...好痛...都说了感觉不好了...”她虚弱地流下了眼泪。\n（你因为贪婪而害了年年，她对你的好感度大幅降低{favor_loss}点！）"
        elif choice == "2":
            # 听从劝告后仍可能触发意外。
            if _rand() < 0.8:
                favor_gain = 12
                user['favorability'] += favor_gain
                response_text = "你听从了年年的建议，小心翼翼地把宝箱关上。在你们转身离开时，整个神庙轰然坍塌！你们侥幸逃过一劫。年年紧紧抓着你的手：“呼...还好你听了我的，我们差点就被活埋了。”（你的谨慎赢得了年年的信赖，好感度+{favor_gain}）"
            else:
                favor_gain = 5
                fish_loss = 30
                actual_loss = min(user.get('fish_count', 0), fish_loss)
                user['fish_count'] -= actual_loss
                consume_item("小鱼干", actual_loss)
                user['favorability'] += favor_gain
                response_text = f"你刚准备离开，宝箱里突然喷出一股酸液，溶解了你口袋里的【{actual_loss}】条小鱼干！虽然破了点财，但你护着年年没有让她受伤。年年心疼地看着你：“呜...你的小鱼干...没关系，只要你没事就好。”（好感度+{favor_gain}）"

    elif event_id == "rival_cat_challenge":
        if choice == "1":
            if user['fish_count'] >= 100:
                if _rand() < 0.3:
                    fish_gain = 300
                    user['fish_count'] += fish_gain
                    produce_item("小鱼干", fish_gain)
                    favor_gain = 25
                    user['favorability'] += favor_gain
                    response_text = f"你们接受了挑战！年年虽然平时懒散，但为了护食爆发出惊人的速度，一把将蝴蝶扑下！“哼，知道本猫娘的厉害了吧！”黑猫灰溜溜地留下【{fish_gain}】条小鱼干跑了。（年年为你赢得了荣誉和小鱼干，好感度+{favor_gain}）"
                else:
                    fish_loss = int(user.get('fish_count', 0) * 0.2)
                    user['fish_count'] -= fish_loss
                    consume_item("小鱼干", fish_loss)
                    favor_loss = 30
                    user['favorability'] -= favor_loss
                    response_text = f"你们接受了挑战！但不幸的是，黑猫的动作更敏捷。“哼，不过如此。”黑猫嘲笑着拿走了你【{fish_loss}】条小鱼干。年年气鼓鼓地坐在地上，委屈地揪着你的衣角：“呜...我的小鱼干...都怪你非要比啦！”（好感度-{favor_loss}）"
            else:
                response_text = "“哼，连100条小鱼干都拿不出来，穷鬼！”黑猫不屑地看了你们一眼，大摇大摆地走了。"
        elif choice == "2":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "“哼，胆小鬼。”虽然被嘲讽了，但你们避免了一场没有必要的争斗。年年松了一口气：“就是嘛，为了那种无聊的挑衅浪费体力才不值得呢，有这时间不如去吃罐头。”（好感度+5）"

    elif event_id == "rift_fragment_temptation":
        if choice == "1":
            item_gain = "纯净碎片"
            user['inventory'].append(item_gain)
            produce_item(item_gain, 1)
            response_text = f"你用圣水浇在碎片上，它发出了刺耳的尖啸，最终化为一枚纯净的水晶。（你获得了【{item_gain}】x1）"
        elif choice == "2":
            cost = 500
            if user['fish_count'] >= cost:
                user['fish_count'] -= cost
                consume_item("小鱼干", cost)
                if _rand() < 0.2:
                    item_gain = "深渊精华"
                    user['inventory'].append(item_gain)
                    produce_item(item_gain, 1)
                    favor_gain = 30
                    user['favorability'] += favor_gain
                    response_text = f"你支付了{cost}小鱼干。黑袍人双手结印，碎片竟然真的化作了一块散发着强大魔力的【{item_gain}】！年年惊讶地瞪大了眼睛：“哇！你居然赌对了！看不出来你眼光这么好！”（高风险高回报，好感度+{favor_gain}）"
                else:
                    favor_loss = 40
                    user['favorability'] -= favor_loss
                    response_text = f"你支付了{cost}小鱼干。黑袍人接过碎片，一阵操作后，碎片突然爆炸！黑袍人趁乱开溜，你和年年被炸得满脸黑灰。“咳咳...笨蛋两脚兽！都说了不能信他！我的小鱼干打水漂了呜呜呜...”年年气得咬了你一口。（你被骗了，好感度-{favor_loss}）"
            else:
                response_text = "你发现你的小鱼干不够，黑袍人嫌弃地撇撇嘴：“穷光蛋别碰危险品。”然后消失了。"

    elif event_id == "sentimental_item_sale":
        if "破邪猫铃" in user['inventory']:
            if choice == "1":
                user['inventory'].remove("破邪猫铃")
                consume_item("破邪猫铃", 1)
                user['fish_count'] += 10000
                produce_item("小鱼干", 10000)
                favor_loss = 150
                user['favorability'] -= favor_loss
                response_text = "年年不敢相信地看着你完成了交易，她的眼神从震惊、失望，最终变为冰冷。“...原来...在你心里，我们的回忆...只值这个价钱吗？”\n（你获得了10000小鱼干，但永远地失去了年年的信任。好感度-150）"
            elif choice == "2":
                favor_gain = 20
                user['favorability'] += favor_gain
                pending_achievements.append("绝不放手")
                response_text = "“不卖！”你坚定地拒绝了收藏家。年年听到你的回答，愣了一下，随即紧紧地抱住了你的手臂，小声说：“...谢谢你。”（你守护了你们的回忆，好感度+20）"
        else:
            response_text = "收藏家看了看年年，发现她身上没有【破邪猫铃】，失望地离开了。"

    elif event_id == "haunted_doll":
        if choice == "1":
            rand = _rand()
            if rand < 0.15:
                fish_gain = 2000
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 15
                user['favorability'] += favor_gain
                response_text = f"你顶着诡异的目光买下了娃娃。拿回家一擦，发现里面居然藏着一张旧时代的无记名存单！你兑换了【{fish_gain}】条小鱼干！年年眼睛亮晶晶地看着你：“哇！原来你是看出了它值钱！我还以为你有奇怪的癖好呢！”（慧眼识珠，好感度+{favor_gain}）"
            elif rand < 0.60:
                fish_loss = 1500
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 20
                user['favorability'] += favor_gain
                response_text = f"你刚买下娃娃，它竟然开始发出凄厉的哭声！你为了保护年年，毫不犹豫地把它扔进火盆，还倒贴了【{fish_loss}】条小鱼干找道士净宅。年年心有余悸地抓着你的衣角：“呜...你个笨蛋，下次别买这种吓人的东西了...不过，谢谢你保护我。”（破财免灾，但展现了担当，好感度+{favor_gain}）"
            else:
                favor_loss = 80
                user['favorability'] -= favor_loss
                response_text = f"你无视她的恐惧，硬把娃娃塞给她当礼物。当天晚上，年年做了整晚的噩梦，哭着说梦里那个娃娃一直在追她！第二天你发现娃娃不见了，而年年看你的眼神充满了恐惧与抗拒。（你不顾她的感受强加礼物，好感度-{favor_loss}）"
        elif choice == "2":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你牵着年年的手，带她离开了那个摊位。她看起来松了一口气。（你在乎她的感受，好感度+5）"

    elif event_id == "greedy_choice_spirit":
        if choice == "1":
            item_gain = "智慧果实"
            user['inventory'].append(item_gain)
            produce_item(item_gain, 1)
            if _rand() < 0.8:
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = f"你为年年选择了【智慧果实】。山灵满意地点点头，将果实交给了你们。“明智的选择。”（年年因为你的无私而感动，好感度+{favor_gain}，获得【{item_gain}】x1）"
            else:
                fish_gain = 2000
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 20
                user['favorability'] += favor_gain
                response_text = f"你为年年选择了【智慧果实】。山灵哈哈大笑：“善良的人啊，这是对你的考验！”它不仅给了果实，还额外赠送了你【{fish_gain}】小鱼干！年年开心地抱住你：“好耶！好心有好报！”（意外之喜，好感度+{favor_gain}，获得果实与小鱼干）"
        elif choice == "2":
            if _rand() < 0.2:
                fish_gain = 5000
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_loss = 10
                user['favorability'] -= favor_loss
                response_text = f"你选择了【黄金沙砾】！你居然真的从沙砾里提炼出了【{fish_gain}】小鱼干！年年虽然觉得你有点贪财，但在你分了她一大包豪华零食后，她只是傲娇地哼了一声：“下不为例哦！”（获得了巨款，好感度轻微下降-{favor_loss}）"
            else:
                favor_loss = 60
                user['favorability'] -= favor_loss
                fish_loss = 3000
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                response_text = f"你选择了【黄金沙砾】，山灵冷笑一声化作黑烟！沙砾其实是诅咒，它们变成食人虫，不仅吃光了沙砾，还咬坏了你钱包里的【{fish_loss}】小鱼干！年年在一旁拼命帮你拍打虫子，气得直哭：“叫你贪财！我的小鱼干全被你害没了！”（贪婪招致灾祸，好感度-{favor_loss}）"

    elif event_id == "ally_in_distress":
        if choice == "1":
            if _rand() < 0.4:
                favor_gain = 15
                user['favorability'] += favor_gain
                response_text = "你和年年气势汹汹地冲上去，三拳两脚就赶走了地痞！吟游诗人得救后，为你们弹奏了一曲《英雄赞歌》。“你们的义举，将被我传唱！”（行侠仗义，好感度+{favor_gain}）"
            else:
                fish_loss = 2000
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 30
                user['favorability'] += favor_gain
                response_text = f"你勇敢地冲上去，结果被地痞胖揍了一顿，还被抢走了【{fish_loss}】条小鱼干！眼看你要吃大亏，年年直接炸毛，露出尖牙利爪把地痞吓跑了。她一边用软软的肉垫给你擦药，一边掉眼泪：“你明明打不过还要逞强...笨蛋！以后这种事让我来保护你啦！”（你虽然挨了揍破了财，但你的勇敢深深打动了她，好感度+{favor_gain}）"
        elif choice == "2":
            favor_loss = 120
            user['favorability'] -= favor_loss
            response_text = "你们选择了明哲保身。年年不敢相信地看着你，眼神里充满了失望和不解。“我...我以为你是个大英雄...”她说完，自己跑掉了，留你一人在原地。（你的懦弱让她彻底失去了对你的尊重，好感度-{favor_loss}）"     
    
    elif event_id == "forbidden_knowledge_book":
        if choice == "1":
            rand = _rand()
            if rand < 0.15:
                item_gain = "虚空真理残页"
                user['inventory'].append(item_gain)
                produce_item(item_gain, 1)
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = f"你强忍着头痛翻开书，在疯狂的呓语中硬是记住了一段上古炼金配方！书本瞬间化为灰烬，而你获得了一枚【{item_gain}】！年年惊讶地看着你：“你...你居然扛住了？脑子没坏掉吧？”（高风险高回报，好感度+{favor_gain}）"
            elif rand < 0.60:
                fish_loss = 2500
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 25
                user['favorability'] += favor_gain
                pending_achievements.append("作死小能手")
                response_text = f"你一翻开书就遭到了精神反噬，惨叫一声晕倒在地！年年吓坏了，拼命把你拖出图书馆，花掉了你【{fish_loss}】条小鱼干的抢救费才把你救回来。她趴在床边哭得稀里哗啦：“你这个大笨蛋！叫你别看你非要看！你要是死了谁给我买罐头啊呜呜呜...”（你作了死，但患难见真情，好感度+{favor_gain}）"
            else:
                favor_loss = 100
                user['favorability'] -= favor_loss
                add_user_memory(user_id, 'corruption', '偷看了虚空禁书', 999)
                response_text = "你翻开了书，无数混乱的知识涌入大脑！你感到一阵眩晕，身上散发出一丝不祥的深渊气息。“你...你身上...有和那些怪物一样的味道...”年年恐惧地后退了几步。（你接触了禁忌，好感度-{favor_loss}，并获得永久负面记忆）"
        elif choice == "2":
            favor_gain = 10
            user['favorability'] += favor_gain
            response_text = "你听从了年年的劝告，把书放了回去。她拍拍胸口松了一口气：“呼...谢谢你相信我，那东西感觉超邪门的。”（好感度+10）"

    elif event_id == "the_blame_game":
        if choice == "1":
            if _rand() < 0.2:
                favor_gain = 15
                user['favorability'] += favor_gain
                response_text = "你主动承担了责任，主人看在你平时表现不错的份上，叹了口气原谅了你。年年用崇拜的眼神看着你：“呼...吓死我了，谢谢你帮我解围！”（好感度+{favor_gain}）"
            else:
                fish_loss = 3000
                user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                consume_item("小鱼干", fish_loss)
                favor_gain = 40
                user['favorability'] += favor_gain
                response_text = f"你硬着头皮承认是自己打碎的古董。主人勃然大怒，直接从你的账户里扣除了【{fish_loss}】条小鱼干作为赔偿！走出房间后，年年哭着扑进你怀里：“对不起对不起...明明是我打碎的...你为了保护我连钱都不要了...”她死死抱住你，对你彻底敞开了心扉。（倾尽所有保护她，好感度大涨+{favor_gain}）"
        elif choice == "2":
            favor_loss = 90
            user['favorability'] -= favor_loss
            response_text = "年年听到你的指控，震惊地睁大了眼睛，泪水在眼眶里打转。她没有辩解，默默地接受了主人的惩罚。从此以后，她再也不敢靠近你了。（你的背叛对她造成了无法弥补的伤害，好感度-{favor_loss}）"

    elif event_id == "suspicious_potion":
        cost = 998
        if choice == "1":
            if user['fish_count'] >= cost:
                user['fish_count'] -= cost
                consume_item("小鱼干", cost)
                rand = _rand()
                if rand < 0.15:
                    item_gain = "万能药水"
                    user['inventory'].append(item_gain)
                    produce_item(item_gain, 1)
                    favor_gain = 20
                    user['favorability'] += favor_gain
                    response_text = f"你花{cost}小鱼干买下并喝了药水。一阵金光闪过，你感觉浑身充满了力量！居然是真的神药！年年惊讶地围着你转圈：“哇！你这什么运气，居然没被毒死！”（获得【{item_gain}】x1，高风险高回报，好感度+{favor_gain}）"
                elif rand < 0.55:
                    favor_gain = 10
                    user['favorability'] += favor_gain
                    response_text = f"你花{cost}小鱼干买下药水，为了安全起见决定自己先试毒。结果肚子剧痛，头上长出了一对驴耳朵！年年又气又心疼，一边帮你揉肚子一边憋笑：“笨蛋！叫你乱买！...不过，谢谢你没让我喝。”（破财伤身，但你保护了她，好感度+{favor_gain}）"
                else:
                    favor_loss = 50
                    user['favorability'] -= favor_loss
                    response_text = f"你花{cost}小鱼干买下药水，竟然怂恿年年喝下去！年年喝完立刻晕倒，送去宠物医院洗胃又花了你一大笔钱！她醒来后虚弱地瞪着你：“你居然拿我试毒...我再也不理你了！”（你伤害了年年，损失【{cost}】小鱼干，好感度-{favor_loss}）"
            else:
                response_text = "你想买，但发现小鱼干不够。商人不屑地走了。"
        elif choice == "2":
            favor_gain = 5
            user['favorability'] += favor_gain
            response_text = "你们明智地拒绝了商人。（年年觉得你很聪明，好感度+5）"
            
    elif event_id == "ignore_her_warning":
        if choice == "1":
            rand = _rand()
            if rand < 0.15:
                fish_gain = 3000
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = f"你不顾劝阻踏入沼泽，结果竟然踩到了一个古老的宝箱！里面装了足足【{fish_gain}】条小鱼干！年年惊呆了，一边帮你数钱一边嘟囔：“这...这也行？算你运气好，但下次不许这么莽撞了！”（高风险高回报，好感度+{favor_gain}）"
            elif rand < 0.6:
                fish_loss = int(user.get('fish_count', 0) * 0.3)
                user['fish_count'] -= fish_loss
                consume_item("小鱼干", fish_loss)
                favor_gain = 15
                user['favorability'] += favor_gain
                response_text = f"你踏入沼泽，一只巨大的触手突然袭来！千钧一发之际，你一把将年年推开，自己却被卷进泥潭，身上的【{fish_loss}】条小鱼干全掉进了沼泽！年年把你拉上来时，你满身是泥。她一边掉眼泪一边帮你擦脸：“呜呜...笨蛋！为了保护我钱都没了...下次必须听我的！”（破财免灾，但你的保护欲让她深深感动，好感度+{favor_gain}）"
            else:
                fish_loss = int(user.get('fish_count', 0) * 0.3)
                user['fish_count'] -= fish_loss
                consume_item("小鱼干", fish_loss)
                favor_loss = 50
                user['favorability'] -= favor_loss
                response_text = f"你踏入沼泽，巨大触手袭来！你吓得慌不择路，不仅丢了【{fish_loss}】条小鱼干，还逃跑时把年年绊倒在泥潭里！年年浑身脏兮兮地爬出来，眼神冰冷地看着你：“你不仅不听劝，还丢下我自己跑...我看错你了。”（鲁莽且懦弱，好感度-{favor_loss}）"
        elif choice == "2":
            favor_gain = 10
            user['favorability'] += favor_gain
            response_text = "你选择了相信年年的直觉，你们安全地离开了。她看起来松了一口气：“谢谢你相信我。”（好感度+10）"

    elif event_id == "easy_money":
        if choice == "1":
            rand = _rand()
            if rand < 0.1:
                # 分支1：真的拿到了钱，而且工作很正经 (20%概率)
                fish_gain = 5000
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_gain = 15
                user['favorability'] += favor_gain
                response_text = f"你果断签下合同，星探当场转交了【{fish_gain}】条小鱼干！出乎意料的是，这居然是个正经的猫粮广告！年年戴着羞耻的项圈拍了一下午，一边吃着豪华慰问餐一边傲娇地抱怨：“事先声明，下次再接这种活，本小姐要拿九成！”（高风险高回报，好感度+{favor_gain}）"
            elif rand < 0.7:
                # 分支2：遭遇骗局，但玩家破财消灾死死护住年年 (40%概率)
                penalty = 2000 # 倒贴的违约金
                user['fish_count'] = max(0, user.get('fish_count', 0) - penalty)
                consume_item("小鱼干", penalty)
                favor_gain = 10
                user['favorability'] += favor_gain
                response_text = f"你签下合同拿到了5000定金。但第二天黑衣人带着“霸王条款”来强拉年年去黑煤窑！你为了保护她，果断把5000全退了，还倒贴了【{penalty}】条小鱼干违约金当场撕毁合同！年年看着你倾家荡产也要护着她，红着脸别过头：“算、算你还有点良心...钱没了我们再赚就是了！”（破财消灾，但赢得了感动，好感度+{favor_gain}）"
            else:
                # 分支3：遭遇骗局，玩家贪钱犹豫了，年年心死 (40%概率)
                fish_gain = 5000
                user['fish_count'] += fish_gain
                produce_item("小鱼干", fish_gain)
                favor_loss = 100
                user['favorability'] -= favor_loss
                response_text = f"你签下合同拿到了5000定金。但第二天黑衣人来强行带走年年时，看着手里沉甸甸的巨款，你竟然犹豫了一瞬！年年心灰意冷，靠自己拼死反抗才挣脱。她冷冷地看着你：“原来5000条小鱼干，就能让你出卖我。”（你保住了这笔巨款，却失去了她的信任，好感度-{favor_loss}）"
                
        elif choice == "2":
            favor_gain = 10
            user['favorability'] += favor_gain
            response_text = "你拒绝了星探。年年赞同地搂住你的胳膊：“哼，想骗本猫娘去打黑工？门都没有！天下哪有免费的小鱼干，还是你最靠谱啦~”（你保护了年年，好感度+10）"

    elif event_id == "the_wrong_tribute":
        if choice == "1":
            if "神圣的金色鱼肉" in user['inventory']:
                user['inventory'].remove("神圣的金色鱼肉")
                consume_item("神圣的金色鱼肉", 1)
                favor_gain = 35
                user['favorability'] += favor_gain
                response_text = "你供奉了最顶级的祭品，神龛散发出柔和的光芒，似乎非常满意。年年也开心地说：“猫神大人一定会保佑我们的！”（好感度+35）"
            else:
                response_text = "你发现你的背包里没有【神圣的金色鱼肉】..."
        elif choice == "2":
            cost = 1000
            if user['fish_count'] >= cost:
                user['fish_count'] -= cost
                consume_item("小鱼干", cost)
                if _rand() < 0.15:
                    fish_gain = 5000
                    user['fish_count'] += fish_gain
                    produce_item("小鱼干", fish_gain)
                    favor_gain = 10
                    user['favorability'] += favor_gain
                    response_text = f"你供奉了金钱，本以为会惹怒神明，没想到神龛里传来一阵欢快的笑声，直接吐出了【{fish_gain}】条小鱼干！年年下巴都惊掉了：“原来...神明也这么现实的吗？！不管了，发财啦！”（歪打正着，好感度+{favor_gain}）"
                else:
                    favor_gain = 25
                    fish_loss = 1500
                    user['fish_count'] = max(0, user.get('fish_count', 0) - fish_loss)
                    consume_item("小鱼干", fish_loss)
                    response_text = f"你向神龛供奉金钱，天空突然降下黑色的惩戒闪电！“危险！”你猛地扑倒年年将她护在身下，闪电劈中了你的背包，烧毁了你额外的【{fish_loss}】条小鱼干！年年从你怀里探出头，心疼地摸着你烧焦的头发：“笨蛋！叫你拿钱砸神明！...不过，谢谢你护着我。”（渎神破财，但护住了猫娘，好感度+{favor_gain}）"
            else:
                response_text = f"你发现你的小鱼干不够{cost}条..."
                
    elif event_id == "a_test_of_loyalty":
        if choice == "1":
            favor_loss = 999
            user['favorability'] -= favor_loss
            response_text = "“...好。”年年听到你的回答，身体僵住了，眼神中的光芒彻底熄灭。她没有反抗，只是静静地看着你，仿佛在看一个陌生人。神秘商人带走了她，只留下了一地的财富和一张纸条：【你得到了世界，却失去了你的世界】。（好感度-999）"
        elif choice == "2":
            favor_gain = 50
            user['favorability'] += favor_gain
            item_gain = "破碎的梦境碎片"
            user['inventory'].append(item_gain)
            produce_item(item_gain, 1)
            response_text = f"“...我不卖！”你挡在年年身前，对商人怒吼。年年震惊地看着你的背影，随即露出了从未有过的灿烂笑容。“哼，算你有点良心。”神秘商人消失了，但他留下了一份礼物：“有趣的羁绊。”（你通过了考验，好感度+50，获得【{item_gain}】x1）"

    elif event_id == "echo_of_the_past":
        if choice == "1":
            favor_gain = 25
            user['favorability'] += favor_gain
            response_text = "你紧紧地抱着她，将自己的温度和安心感传递给她。年年的颤抖慢慢停止了，她把头埋在你的怀里，小声地抽泣。“...谢谢你...有你在...好像就没那么怕了...”（你的守护让她从噩梦中挣脱，好感度+25）"
        elif choice == "2":
            favor_loss = 60
            user['favorability'] -= favor_loss
            response_text = "你用力的摇晃让年年发出痛苦的尖叫，她猛地推开你，眼神中充满了恐惧和陌生。“别碰我！”她身上的能量失控，将你震飞出去。（你的粗暴加重了她的痛苦，好感度-60）"

# 统一更新数据库，只提交本次事件实际改变的资产字段
    changed_assets = {
        key: user.get(key)
        for key, old_value in original_assets.items()
        if user.get(key) != old_value
    }
    if changed_assets:
        update_user_assets_hybrid(user_id, changed_assets)

    # 在 finish 之前清理状态，避免结束消息处理时跳过清理
    bot_state["active_global_event"] = {"event_id": None, "trigger_time": 0.0, "responder_id": None, "is_rigged": False}

    for stat_kind, item_name, count in pending_item_stats:
        try:
            if stat_kind == "produce":
                _record_produced_item(item_name, count)
            else:
                _record_consumed_item(item_name, count)
        except Exception as e:
            print(f"[物品统计] 随机事件统计写入失败: {e}")

    for achievement_name in pending_achievements:
        try:
            await grant_achievement(bot, event, user_id, achievement_name)
        except Exception as e:
            print(f"[成就] 随机事件触发 {achievement_name} 失败: {e}")
    
    # 最后发送消息并结束当前处理流程
    if response_text:
        await matcher.finish(MessageSegment.at(user_id) + " " + response_text)


# ---
# §3. 事件触发器
# 决定何时、以及是否要开启一个新事件。
# ---

@scheduler.scheduled_job("cron", hour='*', minute='0', id="random_event_trigger")
async def trigger_random_event_job():
    """在指定时间点（大致每3-4小时）检查，若在5点至凌晨1点间，则有概率触发事件。"""

    if bot_state.get("is_sleeping", False):
        print("[全局事件] 年年正在睡觉，跳过事件触发。")
        return
    
# 每周 168 次检查 * 1.5% 成功率 = 期望值 2.52 次/周 (符合一周2~3次的目标)。
    # random.random() 生成 0~1 的随机数。如果大于 0.015 (即 98.5% 的概率)，则跳过不触发。
    if random.random() > 0.015:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [全局事件] 周期性检查：未达到 1.5% 触发概率，跳过。")
        return
        
    
    # 随机等待 60 至 3300 秒后触发。
    delay_seconds = random.randint(60, 3300)
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [全局事件] 成功触发！将在 {delay_seconds // 60} 分钟后执行事件广播。")
    await asyncio.sleep(delay_seconds)


# 防御二次睡眠检查。防止在 5-15 分钟的倒计时期间，年年刚好触发了晚安指令睡着了
    if bot_state.get("is_sleeping", False):
        print("[全局事件] 延迟结束后发现年年已经睡着，取消本次事件广播。")
        return

    # 再次检查，防止在延迟期间有其他事件被触发（例如手动触发的事件）
    if bot_state.get("active_global_event") and bot_state["active_global_event"].get("event_id"):
        print("[全局事件] 延迟后发现已有事件，取消本次执行。")
        return

    bot = get_bot()
    chosen_event = random.choice(INTERACTIVE_STORY_EVENTS)

# 设置全局状态，宣告事件开始
    bot_state["active_global_event"] = {
        "event_id": chosen_event["id"],
        "trigger_time": time.time(),
        "responder_id": None,
        "is_rigged": False
    }
    
    print(f"[全局事件] 正式触发事件：【{chosen_event['id']}】")

    # 构建并广播事件消息
    choices_text = "\n".join([f"【{key}】{value}" for key, value in chosen_event["choices"].items()])
    full_message = chosen_event["broadcast_text"] + "\n\n" + choices_text + "\n\n（年年正在等待回应...请直接回复数字选择，只有第一个人的选择有效哦！）"
    
    for group_id in GROUPS_FOR_BROADCAST:
        try:
            await bot.send_group_msg(group_id=int(group_id), message=full_message)
            await asyncio.sleep(random.uniform(1, 3)) # 错开广播时间，防止风控
        except Exception as e:
            print(f"[全局事件] 向群 {group_id} 广播事件失败: {e}")
            # 如果广播失败，最好重置状态
            bot_state["active_global_event"] = {"event_id": None, "trigger_time": 0.0, "responder_id": None}
            return

    asyncio.create_task(handle_event_timeout(
        chosen_event["id"],
        bot_state["active_global_event"]["trigger_time"]
    ))
# ---
# §4. 增事件超时处理模块
# 将超时逻辑封装成独立的后台任务，防止主程序阻塞
# ---
async def handle_event_timeout(event_id: str, trigger_time: float):
    """
    一个独立的、用于在后台检查事件是否超时的函数。
    :param event_id: 要检查的事件的ID。
    :param trigger_time: 事件最初被触发时的时间戳。
    """
    # 1. 等待5分钟
    await asyncio.sleep(300)

    # 2. 5分钟后，重新获取最新的全局事件状态
    current_event_state = bot_state.get("active_global_event", {})

    # 确认事件仍是本次触发的事件，且尚无人响应。
    # 通过比较 event_id 和 trigger_time，可以精确判断，防止新事件被错误地取消。
    if (current_event_state.get("event_id") == event_id and
            current_event_state.get("trigger_time") == trigger_time and
            not current_event_state.get("responder_id")):

        # 4. 获取事件定义，用于广播超时消息
        event_data = next((e for e in INTERACTIVE_STORY_EVENTS if e["id"] == event_id), None)
        timeout_message = event_data.get("timeout_text", "（大家好像都在忙，事件悄悄地结束了...）") if event_data else "（事件悄悄地结束了...）"

  # 5. 清理全局状态，并广播超时消息
        bot = get_bot()
        bot_state["active_global_event"] = {"event_id": None, "trigger_time": 0.0, "responder_id": None, "is_rigged": False}
        print(f"[全局事件|超时系统] 事件【{event_id}】因无人响应而超时结束。")

        for group_id in GROUPS_FOR_BROADCAST:
            try:
                await bot.send_group_msg(group_id=int(group_id), message=timeout_message)
                await asyncio.sleep(random.uniform(1, 2))
            except Exception as e:
                print(f"[全局事件|超时系统] 向群 {group_id} 广播超时消息失败: {e}")
