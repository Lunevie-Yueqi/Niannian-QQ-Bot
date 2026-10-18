import nonebot
from nonebot.adapters.onebot.v11 import Adapter as ONEBOT_V11Adapter
import random
import asyncio
import time 
from nonebot.adapters.onebot.v11 import Bot, Message
from common.rate_limiter import is_rate_limited, record_message_sent
from common.local_settings import get_setting

# 消息发送锁与最近发送时间
send_lock = asyncio.Lock()
last_send_time = 0

# 初始化 NoneBot
nonebot.init()

if not get_setting("NIANNIAN_MASTER_ID").isdigit():
    raise RuntimeError("请在本机 .env 中填写 NIANNIAN_MASTER_ID")

# 注册协议端
driver = nonebot.get_driver()
driver.register_adapter(ONEBOT_V11Adapter)

# 同一玩家的整条指令流水串行执行；不同玩家仍可并发。
# 导入即向 NoneBot 注册事件前后处理器，必须早于插件加载。
import common.player_concurrency

# 【全局发送钩子】自动化应用防封策略
@driver.on_bot_connect
async def _(bot: Bot):
    """
    在机器人连接成功后，替换其原始的 send 方法

    """
    print(f"Bot {bot.self_id} 已连接，正在应用全局发送钩子...")
    
    # 保留原始发送方法，供限流包装器调用。
    original_send = bot.send
    
# 串行发送消息，并应用频率限制和发送间隔。
    async def new_send(*args, **kwargs):
        # 使用锁来确保同一时间只有一个发送任务在计算延迟和发送
        async with send_lock:
            global last_send_time

            # 策略一：检查全局频率限制
            if await is_rate_limited():
                print("[全局钩子] 触发频率限制，消息已静默。")
                return None

# 动态延迟计算 (拟人化)
            message = kwargs.get('message', None)
            text_content = ""
            try:
                text_content = Message(message).extract_plain_text().strip()
            except Exception:
                pass
                
            text_len = len(text_content)
            
            # 1. 基础思考时间：极短的随机延迟 (0.5 到 1.5秒)
            base_thinking = random.uniform(0.5, 1.5) 
            
            # 2. 核心打字时间：字数除以打字速度。
            # 速度在 12 到 25 字/秒之间随机波动，保证相同字数每次时间不一样
            typing_time = text_len / random.uniform(12.0, 25.0) if text_len > 0 else 0
            
            # 3. 长消息犹豫：只有字数超过 15 个字时，才有概率停顿 (0 到 2秒)
            hesitation = random.uniform(0, 2.0) if text_len > 15 else 0
            
            # 总延迟不超过 15 秒。
            ideal_delay = min(base_thinking + typing_time + hesitation, 15.0)
            # 强制防风控间隔
            current_time = time.monotonic()
            min_interval = random.uniform(2.0, 5.5)
            time_since_last_send = current_time - last_send_time
            
            # 精简了等待计算逻辑，直接使用 max(0, 差值)
            required_wait = max(0, min_interval - time_since_last_send)
                
            # 最终决策：取“拟人化打字时间”和“强制防风控间隔”的最大值
            final_delay = max(ideal_delay, required_wait)
            print(f"[全局钩子] 消息长度: {len(text_content)} | "
                  f"思考延迟: {ideal_delay:.2f}s | "
                  f"强制间隔: {required_wait:.2f}s | "
                  f"最终等待: {final_delay:.2f}s")

            # 执行最终等待
            if final_delay > 0:
                await asyncio.sleep(final_delay)
            
            # 记录本次发送行为
            record_message_sent()
            
            # 调用原始的发送方法，将消息真正发出去
            result = await original_send(*args, **kwargs)

            # 在消息发送后，立刻更新最后发送时间
            last_send_time = time.monotonic()
            
            return result

    # 为机器人安装发送包装器。
    bot.send = new_send
    print(f"Bot {bot.self_id} 的全局发送钩子已成功应用！")
# ---
# 【全局钩子】结束

# 加载 plugins 目录下的插件。
# NoneBot 会自动寻找 "plugins" 文件夹并加载其中的所有插件
nonebot.load_plugins("plugins")

# 将聊天主逻辑作为 NoneBot 插件加载。

nonebot.load_plugin("qq_bot_main") 

# 调试时可输出已加载的插件。
# for p in nonebot.get_loaded_plugins():
# print(p)

if __name__ == "__main__":
    nonebot.run(host="127.0.0.1", port=8080)
