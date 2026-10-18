import random
import os
import json
from pathlib import Path
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment

from common.data_manager import get_or_create_user, db, User, commit_photograph
from common.config import bot_state
from .achievements import grant_achievement

# 核心设定
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PHOTO_DIR = PROJECT_ROOT / "data" / "images" / "nian"
METADATA_PATH = PROJECT_ROOT / "data" / "photo_metadata.json"

# 全局照片数据
PHOTO_METADATA = []
try:
    with open(METADATA_PATH, 'r', encoding='utf-8') as f:
        PHOTO_METADATA = json.load(f).get("photo_list", [])
except (FileNotFoundError, json.JSONDecodeError) as e:
    print(f"[警告] 写真元数据文件加载失败: {e}。拍照功能将无法正常使用。")
    PHOTO_METADATA = []

# 拍照指令
photography_matcher = on_command("拍照", aliases={"拍年年"}, priority=5, block=True)

@photography_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    inventory = user.get('inventory', [])

    if not PHOTO_METADATA:
        await matcher.finish("年年今天不想被拍照呢...（或是管理员忘记配置写真数据了）")
        return

    # 1. 检查核心道具
    if "老式相机" not in inventory:
        await matcher.finish("你还没有相机，怎么拍照呢？（提示：相机似乎可以从扭蛋机里获得...）")
        return

    # 2. 检查消耗品
    if "一卷胶卷" not in inventory:
        await matcher.finish("“咔嚓...咔嚓？”你按了半天快门，但相机没有反应...原来是没胶卷了！快去商店买一个吧。")
        return

    # 3. 核心逻辑：根据年年的心情和好感度决定结果
    mood = bot_state.get("current_mood", "平静")
    favor = user.get('favorability', 0)
    
    mood_success_rate = {"开心": 0.7, "平静": 0.4, "困倦": 0.2, "烦躁": 0.05}
    base_rate = mood_success_rate.get(mood, 0.4)
    favor_bonus = min(favor / 1000, 0.1)
    final_rate = base_rate + favor_bonus

    await matcher.send("你悄悄地举起了老式相机，对准了年年，按下了快门...")

    if random.random() < final_rate:
        # 拍照成功
        photo_mood_map = {"开心": "happy", "平静": "calm", "困倦": "sleepy", "烦躁": "annoyed"}
        photo_type = photo_mood_map.get(mood, "calm")
        
        # 按当前心情筛选照片元数据。
        available_photos_meta = [p for p in PHOTO_METADATA if p.get("mood") == photo_type]
        
        if not available_photos_meta:
            await matcher.finish("年年似乎摆好了一个姿势，但你的相机好像出问题了...（提示：管理员还没为「{photo_type}」心情配置照片哦！）")
            return

        # 随机选择一张照片的元数据
        chosen_photo_meta = random.choice(available_photos_meta)
        chosen_filename = chosen_photo_meta.get("filename")
        photo_path = PHOTO_DIR / chosen_filename
        
        if not photo_path.exists():
            await matcher.finish(f"年年似乎摆好了一个姿势，但你的相机好像出问题了...（错误：找不到文件 {chosen_filename}）")
            return

        settlement = commit_photograph(
            user_id, chosen_filename, total_photo_count=len(PHOTO_METADATA),
            completion_reward=10000,
        )
        collected_photos = user.get('collected_photos', [])
        response_text = f"【抓拍成功！获得写真：「{chosen_photo_meta.get('title', chosen_filename)}」！】\n\n{chosen_photo_meta.get('description')}"
        final_message = MessageSegment.image(photo_path.as_uri()) + "\n" + response_text
        
        # 2. 判断是否是新照片
        is_new_photo = settlement['is_new_photo']
        
        if is_new_photo:
            # 2.1 如果是新照片，将其加入本地列表
            collected_count = settlement['collected_count']
            if collected_count == 1:
                await grant_achievement(bot, event, user_id, "摄影爱好者")
            if collected_count == 10:
                await grant_achievement(bot, event, user_id, "回忆收藏家")
            
            # 2.2 检查是否因为这张新照片而达成了全收集
            # 根据照片元数据的数量判断相册总数。
            total_photo_count = len(PHOTO_METADATA)
            
            if settlement['reward'] > 0:
                # [达成全收集的时刻]
                await grant_achievement(bot, event, user_id, "摄影大师") 
                
                # c. 准备里程碑祝贺文本
                reward_message = (
                    "\n\n🎉 [里程碑达成：摄影大师] 🎉\n"
                    f"你已集齐全部 {total_photo_count} 张年年写真！相册中的每一页都充满了珍贵的回忆。\n"
                    "作为你坚持不懈的奖励，年年赠予你 10000 小鱼干！"
                )
                
                # d. 将祝贺文本追加到最终消息中
                final_message += reward_message

        # 3. 统一发送最终消息
        # 如果是重复照片，直接发送照片和描述。
        # 如果是普通新照片，发送照片、描述，并已在上面更新了数据库。
        # 如果是最后一张照片，发送照片、描述和奖励信息，并已在上面更新了数据库。
        await matcher.finish(final_message)
            
    else:
        # 拍照失败
        commit_photograph(
            user_id, None, total_photo_count=len(PHOTO_METADATA),
            completion_reward=10000,
        )
        failure_lines = {
            "开心": "年年太活泼了，你根本抓拍不到清晰的瞬间，照片糊了！",
            "平静": "就在你按下快门的瞬间，年年突然动了一下，照片糊了！",
            "困倦": "你刚要拍照，年年翻了个身，把脸埋进了毯子里，什么都没拍到！",
            "烦躁": "“你拍什么拍啊！” 年年发现了你的企图，愤怒地冲过来把镜头盖上了！"
        }
        default_failure_line = "年年似乎察觉到了什么，躲开了你的镜头！"
        await matcher.finish(f"【抓拍失败！】{failure_lines.get(mood, default_failure_line)}")

# 查看相册指令
album_matcher = on_command("我的相册", aliases={"查看写真"}, priority=5, block=True)

@album_matcher.handle()
async def _(event: GroupMessageEvent, matcher: Matcher):
    user_id = str(event.user_id)
    user = get_or_create_user(user_id)
    collected_filenames = user.get('collected_photos', [])

    if not collected_filenames:
        await matcher.finish("你的相册还是空的呢，快想办法去拍点年年的照片吧！")
        return

    # 创建一个从filename到title的映射，方便查找
    metadata_map = {p["filename"]: p.get("title", p["filename"]) for p in PHOTO_METADATA}
    total_photos_in_db = len(metadata_map)
    
    collected_titles = [metadata_map.get(fname, fname) for fname in collected_filenames]

    response = (
        f"你的写真收藏册 ({len(collected_titles)}/{total_photos_in_db}):\n"
        "--------------------\n"
        f"已收集: {', '.join(collected_titles)}\n"
        "--------------------\n"
        "真是珍贵的回忆呢！"
    )
    await matcher.finish(response)
