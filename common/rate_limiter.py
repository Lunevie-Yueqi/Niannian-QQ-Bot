import time
import asyncio
from collections import deque

# 全局消息频率限制器

# 将记录容量放大，因为现在会有排队错峰的记录
message_timestamps = deque(maxlen=20) 

# 记录当前正在 sleep 排队的消息数量
queued_count = 0 

# 参数配置
TIME_WINDOW = 5  # 5秒内
MAX_MESSAGES = 3 # 最多3条消息。非常安全的风控阈值
MAX_QUEUE_SIZE = 5 # 最多允许 5 条消息排队。超过这个数直接丢弃保护机器

async def is_rate_limited() -> bool:
    """
    【升级版】带错峰排队机制的异步频率控制器
    :return: True 如果极端并发需要丢弃, False 如果可以直接发送或排队完毕可发送。
    """
    global queued_count
    current_time = time.time()
    
    # 1. 移除时间窗口之外的旧时间戳
    while message_timestamps and current_time - message_timestamps[0] > TIME_WINDOW:
        message_timestamps.popleft()
        
    # 当前系统负载 = 已发出的记录数 + 正在闭关排队的数量
    total_active = len(message_timestamps) + queued_count
    
    # 2. 畅通无阻，直接放行
    if total_active < MAX_MESSAGES:
        return False
        
    # 3. 触发错峰排队机制
    if queued_count < MAX_QUEUE_SIZE:
        queued_count += 1
        # 按排队次序增加等待时间：第一个 1.5 秒，第二个 3 秒。
        wait_time = queued_count * 1.5 
        print(f"[频率限制] 触发错峰！消息进入排队 (当前拥堵:{queued_count}/{MAX_QUEUE_SIZE})，延迟 {wait_time} 秒发送...")
        
        await asyncio.sleep(wait_time)
        
        # 睡醒了，离开队列
        queued_count -= 1 
        return False # 最终放行
        
    # 4. 极端保护机制
    print(f"[频率限制|严重] 5秒内并发请求过高！排队已满，触发静默丢弃！")
    return True 

def record_message_sent():
    """记录一次消息发送尝试的时间，供频率限制使用。"""
    message_timestamps.append(time.time())