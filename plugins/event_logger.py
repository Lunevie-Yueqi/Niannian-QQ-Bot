

import time
from nonebot.message import event_preprocessor
from nonebot.adapters.onebot.v11 import GroupMessageEvent
from common.data_manager import interaction_repository
from common.interaction_repository import should_log_chat_message

# 通过全局事件预处理器记录消息，在 Matcher 处理前运行。
@event_preprocessor
async def global_message_logger(event: GroupMessageEvent):
    """在 Matcher 处理前记录群聊消息，使静音和睡眠拦截不影响日志记录。"""
    # 排除机器人自己发的消息
    if getattr(event.sender, 'role', '') == 'admin' and event.user_id == event.self_id:
         return
         
    # 转为字符串时保留 CQ 码，包括 @ 信息
    message_text = str(event.get_message()).strip()

    # 过滤掉空消息或纯指令的消息
    if not should_log_chat_message(message_text):
        return

    segments = []
    reply_to_message_id = ""
    mentioned_user_ids = []
    for segment in event.get_message():
        segment_data = {str(key): str(value) for key, value in segment.data.items()}
        segments.append({"type": str(segment.type), "data": segment_data})
        if segment.type == "reply" and not reply_to_message_id:
            reply_to_message_id = str(segment.data.get("id", ""))
        if segment.type == "at":
            mentioned = str(segment.data.get("qq", ""))
            if mentioned and mentioned != "all" and mentioned not in mentioned_user_ids:
                mentioned_user_ids.append(mentioned)

    try:
        interaction_repository.record_chat_event({
            "event_key": f"qq:{event.group_id}:{event.message_id}",
            "platform_message_id": str(event.message_id),
            "group_id": str(event.group_id),
            "user_id": str(event.user_id),
            "display_name": event.sender.card or event.sender.nickname,
            "message_text": message_text,
            "segments": segments,
            "reply_to_message_id": reply_to_message_id,
            "mentioned_user_ids": mentioned_user_ids,
            "created_ts": time.time(),
        })
    except Exception as exc:
        # 日志是旁路能力；数据库日志故障不能阻断玩家的正常指令与聊天。
        print(f"[聊天日志|警告] 结构化聊天记录写入失败，已放行当前消息: {exc}")
