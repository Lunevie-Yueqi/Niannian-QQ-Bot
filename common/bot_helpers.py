from common.local_settings import get_setting
import os
from pathlib import Path
import httpx
import time
import json
import re
import nonebot 
from datetime import datetime, timedelta
from nonebot_plugin_apscheduler import scheduler
from .config import bot_state, save_bot_state
from .mood_policy import active_mood_lock
from nonebot.adapters.onebot.v11 import Bot
import base64
import asyncio
from .ai_gateway_policy import should_preload_web_search


_vertex_token_cache = {"token": "", "expires_at": 0.0}
_vertex_token_lock = asyncio.Lock()


async def _get_vertex_access_token(proxy_url: str) -> str:
    """在线程中刷新 Google 凭据，并通过锁共享缓存令牌。"""
    now = time.time()
    if _vertex_token_cache["token"] and now < _vertex_token_cache["expires_at"] - 60:
        return str(_vertex_token_cache["token"])

    async with _vertex_token_lock:
        now = time.time()
        if _vertex_token_cache["token"] and now < _vertex_token_cache["expires_at"] - 60:
            return str(_vertex_token_cache["token"])

        def refresh_credentials():
            import requests
            import google.auth
            import google.auth.transport.requests

            credentials, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            session = requests.Session()
            session.proxies = {"http": proxy_url, "https": proxy_url}
            auth_request = google.auth.transport.requests.Request(session=session)
            credentials.refresh(auth_request)
            expiry = getattr(credentials, "expiry", None)
            expires_at = expiry.timestamp() if expiry else time.time() + 3000
            return str(credentials.token), float(expires_at)

        token, expires_at = await asyncio.wait_for(
            asyncio.to_thread(refresh_credentials), timeout=20.0,
        )
        _vertex_token_cache.update(token=token, expires_at=expires_at)
        return token


async def change_mood_temporarily(new_mood: str, duration_minutes: int):
    """
    
    临时改变年年的心情。心情的恢复将由一个全局检查器处理。
    
    :param new_mood: 要改变成的新心情
    :param duration_minutes: 心情持续的分钟数
    """
    lock = active_mood_lock(bot_state)
    if lock and str(new_mood) != lock["mood"]:
        print(
            f"[心情锁] 临时心情【{new_mood}】未生效："
            f"年年因{lock['reason']}正处于不可覆盖的【{lock['mood']}】。"
        )
        return False

    # 同名心情也不能把更长的强制锁缩短。
    end_time = max(
        time.time() + (duration_minutes * 60),
        float(lock["until"]) if lock else 0.0,
    )

    # 直接更新状态
    bot_state["current_mood"] = new_mood
    bot_state["is_in_temp_mood"] = True
    bot_state["temp_mood_end_time"] = end_time # 保存临时心情的结束时间；同名心情锁保留较长的有效期。
    
    save_bot_state()   # 立即持久化

    print(f"[动态情绪] 年年的心情因事件变为：【{new_mood}】，将持续 {duration_minutes} 分钟。状态已更新。")
    # 无需再安排任何定时任务
    return True


async def lock_mood_temporarily(new_mood: str, duration_minutes: int, reason: str):
    """持久化强制心情锁，约束所有机器人心情写入。"""
    lock_until = time.time() + (duration_minutes * 60)
    bot_state["mood_lock_value"] = str(new_mood)
    bot_state["mood_lock_until"] = lock_until
    bot_state["mood_lock_reason"] = str(reason)
    bot_state["current_mood"] = str(new_mood)
    bot_state["is_in_temp_mood"] = True
    bot_state["temp_mood_end_time"] = lock_until
    save_bot_state()
    print(
        f"[心情锁] 年年因{reason}进入【{new_mood}】，"
        f"在 {duration_minutes} 分钟内拒绝任何覆盖。"
    )

async def check_and_restore_mood():
    """
    增全局心情状态检查器。
    检查年年是否处于一个已过期的临时心情中，如果是，则恢复为“平静”。
    此函数应该在处理任何依赖心情的互动前被调用。
    """
    lock_until = float(bot_state.get("mood_lock_until", 0.0) or 0.0)
    if lock_until and time.time() >= lock_until:
        reason = bot_state.get("mood_lock_reason", "重大生活事件")
        bot_state["mood_lock_value"] = ""
        bot_state["mood_lock_until"] = 0.0
        bot_state["mood_lock_reason"] = ""
        print(f"[心情锁] {reason}的强制心情期已结束，恢复普通心情机制。")

    # 检查两个条件：1. 是否在临时心情中 2. 是否已经到期
    if bot_state.get("is_in_temp_mood", False) and time.time() > bot_state.get("temp_mood_end_time", 0):
        
        # 记录一下是哪个心情过期了，方便调试
        expired_mood = bot_state.get("current_mood")
        
        # 恢复为默认状态
        bot_state["current_mood"] = "平静"
        bot_state["is_in_temp_mood"] = False
        bot_state["temp_mood_end_time"] = 0.0 # 重置时间戳
        save_bot_state()   # 持久化恢复后的状态
        
        print(f"[动态情绪|自动恢复] 临时心情【{expired_mood}】已结束，自动恢复为【平静】。心情锁已解除。")

# AI 请求路由、联网检索与雷达模式
async def get_ai_reply(prompt: str, fast_mode: bool = False, image_urls: list = None) -> str:
    """生成 AI 回复。快速模式仅进行意图分析；普通模式按当前模型列表尝试，失败后使用备用模型。"""
    driver = nonebot.get_driver()
    
    ds_api_key = getattr(driver.config, "deepseek_api_key", None)
    gemini_api_key = getattr(driver.config, "gemini_api_key", None)
    google_api_key = getattr(driver.config, "serper_api_key", None)
    google_cx = getattr(driver.config, "google_cse_id", None)
    proxy_url = get_setting("NIANNIAN_PROXY_URL") or None
    
    search_executed = False
    search_requested = False
    web_context = ""

    # ---
    # 工具箱 (仅在非 fast_mode 时启用)
    # ---
    tools = [
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "真实的联网检索工具。查阅客观事实、新闻、网络梗等外部信息时调用。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "提取出的精准搜索关键词"}
                    },
                    "required": ["query"]
                }
            }
        },
        {
            "type": "function",
            "function": {
                "name": "search_source_code",
                "description": "检索本地 Python 源代码。想要查概率、机制时调用。如果连续两次未查到准确数值，请立即放弃搜索并根据常识作答，严禁死循环！",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "精准的中文专有名词或极简关键词，例如 '鲤鱼王 跃龙门'"}
                    },
                    "required": ["query"]
                }
            }
        }
    ]

 # ---
    # 优先级 1：Gemini 免费阶梯 & 付费特权
    # ---
    if gemini_api_key:
        if fast_mode:
            search_executed = True # 快速模式跳过检索。
            gemini_system_instruction = "你现在是一个前置的意图与情绪识别雷达。请严格且仅按照要求输出结果，绝不要包含任何语气词、解释、标点符号或其他废话。"
            gemini_models = ["gemini-3-flash-preview"]
        else:
            match = re.search(r'- \*\*他刚刚对你说了\*\*: “([^”]+)”', prompt)
            if match:
                raw_user_msg = match.group(1).strip()
                if should_preload_web_search(raw_user_msg):
                    search_requested = True
                    print(f"[年年前置记忆检索] 正在为年年查阅关于这几句话的事实背景: {raw_user_msg}")
                    web_context = await get_web_knowledge(raw_user_msg, google_api_key, google_cx, proxy_url)
                    search_executed = True

            gemini_system_instruction = "【系统绝对指令】：如果玩家询问关于游戏具体机制、概率、Buff叠加、怎么玩、数值计算等底层逻辑，你绝对不能自己瞎编！你必须且只能回复这六个字：`[移交底层检索]`。如果是普通聊天或角色扮演，请正常回复。"

            gemini_models = ["gemini-3.1-pro-preview", "gemini-3-flash-preview"]
        
        gemini_prompt = f"{gemini_system_instruction}\n\n以下是你的任务提示词：\n{prompt}"


# 动态构建多模态 Payload
        content_parts = [{"text": gemini_prompt}]
        
        # 下载并加载图片。
        if image_urls and not fast_mode:
            for img_url in image_urls:
                try:
                    # 必须设置 timeout，防止鹅厂图床卡死导致机器人无响应
                    async with httpx.AsyncClient(proxy=proxy_url) as img_client:
                        img_resp = await img_client.get(img_url, timeout=10.0)
                        img_resp.raise_for_status()
                        img_b64 = base64.b64encode(img_resp.content).decode('utf-8')
                        content_parts.append({
                            "inlineData": {
                                "mimeType": "image/jpeg", # 默认按 jpeg 喂给模型即可
                                "data": img_b64
                            }
                        })
                except Exception as e:
                    print(f"【多模态警告】图片下载或编码失败，已回退为纯文本: {e}")
                    content_parts[0]["text"] += "\n\n[系统提示：玩家发来了一张图片，但系统网络波动未能加载，请回复“呜...图片加载失败了，年年看不到...”。]"
        
        # ---
        # AI 服务入口
        # Vertex AI 使用服务账号凭据；普通入口使用 API Key。
        
        
        USE_VERTEX_AI = get_setting("NIANNIAN_USE_VERTEX_AI", "false").lower() == "true" 
        # ---

        for g_model in gemini_models:
            
            # 按服务类型选择请求地址和鉴权头
            if USE_VERTEX_AI:
                import os
                project_id = get_setting("NIANNIAN_VERTEX_PROJECT") 
                location = get_setting("NIANNIAN_VERTEX_LOCATION", "global")
                
                # 使用 __file__ 获取当前 bot_helpers.py 所在的真实物理路径
                current_dir = os.path.dirname(__file__)
                key_path = get_setting("GOOGLE_APPLICATION_CREDENTIALS") or os.path.join(current_dir, "gcp-key.json")
                
                os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = key_path

                # 动态获取谷歌云 Token
                try:
                    access_token = await _get_vertex_access_token(proxy_url)
                except Exception as auth_e:
                    print(f"[Vertex AI 授权失败] 请确认代理或网络正常: {auth_e}")
                    access_token = "invalid_token"

                if location == "global":
                    base_endpoint = "aiplatform.googleapis.com"
                else:
                    base_endpoint = f"{location}-aiplatform.googleapis.com"

                api_url = f"https://{base_endpoint}/v1beta1/projects/{project_id}/locations/{location}/publishers/google/models/{g_model}:generateContent"
                
                headers = {
                    'Content-Type': 'application/json',
                    'Authorization': f'Bearer {access_token}'
                }
            else:
                # 原汁原味的旧代码逻辑
                api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{g_model}:generateContent?key={gemini_api_key}"
                headers = {'Content-Type': 'application/json'}
            # ---

            
            data = {
                "contents": [{
                    "role": "user",  # 指定内容角色，满足请求格式要求。
                    "parts": content_parts
                }],
                "generationConfig": {"temperature": 0.2 if fast_mode else 0.8, "maxOutputTokens": 4000}
            }

# 普通模式需要搜索时，为 Gemini 启用搜索工具。
            if not fast_mode and search_requested:
                data["tools"] = [{
                    "googleSearch": {}  
                }]

            try:
                print(f"[年年思维流] 年年正在脑海中思索 (尝试灵感线路: {g_model}) ...")
                async with httpx.AsyncClient(proxy=proxy_url) as client:
                    response = await client.post(api_url, json=data, headers=headers, timeout=25.0)
                    response.raise_for_status() 
                    result = response.json()
                    
                    candidate = result.get('candidates', [{}])[0]
                    if 'content' in candidate and 'parts' in candidate.get('content', {}):
                        gemini_reply = candidate['content']['parts'][0].get('text', '').strip()
                        
                        if not fast_mode and "[移交底层检索]" in gemini_reply:
                            print(f"[年年思维流] {g_model} 线路觉得太复杂，正在翻看DS的底层小本本！")
                            break
                        else:
                            print(f"[年年思维流] {g_model} 线路灵光一闪，想好怎么回答啦！")
                            return gemini_reply
            except httpx.HTTPStatusError as e:
                print(f"\n[致命报错揭秘] 别猜了，谷歌给的真实死因是: {e.response.text}\n")
                print(f"[年年思维流|警告] {g_model} 线路短路了: {e}。换个思路继续想...")
            except Exception as e:
                print(f"[年年思维流|警告] {g_model} 线路短路了: {e}。换个思路继续想...")

    # ---
    # 优先级 2 & 3：DeepSeek V4 阶梯兜底
    # ---
    if ds_api_key:
        # 确保 Flash 永远优先，Pro 最贵留在最后兜底
        ds_models = ["deepseek-v4-flash", "deepseek-v4-pro"]
        
        for model_name in ds_models:
            print(f"[年年思维流] 正在启用深度思考模式 (尝试线路: {model_name}) ...")
            try:
                async with httpx.AsyncClient() as client:
                    if fast_mode:
                        messages = [
                            {"role": "system", "content": "你是一个无情感的文本分析器。仅按要求提取人名或输出NO，严禁添加任何解释或格式。"},
                            {"role": "user", "content": prompt}
                        ]
                        request_payload = {
                            "model": model_name,
                            "messages": messages,
                            "temperature": 0.1 # 降低随机性，确保稳定输出人名
                        }
                    else:
                        messages = [
                            {"role": "system", "content": "【最高系统指令】：你拥有真实的工具箱。当询问客观事实或本群游戏机制时，【严禁】依靠幻觉作答！必须真实调用工具获取数据。如果搜不到，直接承认不知道。"},
                            {"role": "user", "content": prompt}
                        ]
                        if search_executed and web_context:
                            messages[1]["content"] = f"【已知网络资料】\n{web_context}\n\n" + messages[1]["content"]
                        
                        request_payload = {
                            "model": model_name,
                            "messages": messages,
                            "temperature": 0.8,
                            "tools": tools,
                            "tool_choice": "auto"
                        }
                    
                    # 普通对话最多循环 3 次（切断死循环），极速模式仅允许 1 次
                    max_loops = 3 if not fast_mode else 1
                    current_loop = 0
                    final_content = ""

                    while current_loop < max_loops:
                        response = await client.post(
                            "https://api.deepseek.com/chat/completions",
                            json=request_payload,
                            headers={"Content-Type": "application/json", "Authorization": f"Bearer {ds_api_key}"},
                            timeout=20.0
                        )
                        response.raise_for_status()
                        response_data = response.json()
                        message_obj = response_data['choices'][0]['message']
                        
                        # 如果没有 tool_calls 或者是在 fast_mode 下，直接返回文本
                        if not message_obj.get("tool_calls") or fast_mode:
                            final_content = message_obj.get('content', '').strip()
                            break

                        # 处理工具调用
                        if message_obj.get("content") is None:
                            message_obj["content"] = ""
                            
                        messages.append(message_obj) 
                        
                        for tool_call in message_obj["tool_calls"]:
                            tool_name = tool_call["function"]["name"]
                            
                            if tool_name == "web_search":
                                args = json.loads(tool_call["function"]["arguments"])
                                search_query = args.get("query", "")
                                tool_result = await get_web_knowledge(search_query, google_api_key, google_cx, proxy_url)
                                
                            elif tool_name == "search_source_code":
                                args = json.loads(tool_call["function"]["arguments"])
                                search_query = args.get("query", "")

                                global _code_collection
                                if '_code_collection' not in globals() or _code_collection is None:
                                    try:
                                        import chromadb
                                        from chromadb.utils import embedding_functions
                                        from pathlib import Path
                                        import os
                                        os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
                                        os.environ["HF_HUB_OFFLINE"] = "1"
                                        _db_path = Path(os.getcwd()) / "code_db"
                                        _chroma_client = chromadb.PersistentClient(path=str(_db_path))
                                        _ef = embedding_functions.SentenceTransformerEmbeddingFunction(model_name="paraphrase-multilingual-MiniLM-L12-v2")
                                        _code_collection = _chroma_client.get_collection(name="niannian_plugins", embedding_function=_ef)
                                    except Exception as e:
                                        _code_collection = None
                                
                                if _code_collection:
                                    # 将检索结果从 30 骤降至 10，大幅降低 Token
                                    results = _code_collection.query(
                                        query_texts=[search_query],
                                        n_results=10
                                    )
                                    
                                    formatted_chunks = []
                                    for doc, meta in zip(results["documents"][0], results["metadatas"][0]):
                                        formatted_chunks.append(f"【来源: {meta['source']}】\n{doc}")
                                        
                                    retrieved_code = "\n\n---代码片段---\n".join(formatted_chunks)
                                    tool_result = f"【底层运行代码碎片】：\n{retrieved_code}"
                                else:
                                    tool_result = "本地代码库未初始化。"
                            else:
                                tool_result = ""
                                
                            messages.append({
                                "role": "tool",
                                "tool_call_id": tool_call["id"],
                                "name": tool_name,
                                "content": tool_result if tool_result else "未搜到精确内容，请停止搜索直接回答。"
                            })
                            
                        current_loop += 1
                        print(f"[年年思维流] {model_name} 线路完成了第 {current_loop} 次回忆翻找...")

                    # 循环次数用尽，强制收网
                    if not final_content and not fast_mode:
                        print(f"[年年思维流] {model_name} 线路翻本本太久了，直接凭借本能回答！")
                        messages.append({"role": "system", "content": "你的搜索次数已用尽！请立即根据已有信息回答，严禁再尝试调用工具。"})
                        
                        request_payload["tools"] = None # 拔除工具
                        
                        final_response = await client.post(
                            "https://api.deepseek.com/chat/completions",
                            json=request_payload,
                            headers={"Content-Type": "application/json", "Authorization": f"Bearer {ds_api_key}"},
                            timeout=20.0
                        )
                        final_response.raise_for_status()
                        final_content = final_response.json()['choices'][0]['message'].get('content', '').strip()

                    # 清洗特殊标签
                    final_content = re.sub(r'</?[｜|]+.*?[｜|]+>', '', final_content, flags=re.DOTALL)
                    final_content = re.sub(r'<[｜|]*DSML[｜|]*.*?>.*?</[｜|]*DSML[｜|]*.*?>', '', final_content, flags=re.DOTALL)
                    final_content = re.sub(r'<[｜|]*DSML[｜|]*.*?>', '', final_content, flags=re.DOTALL)
                    
                    if final_content.strip():
                        print(f"[年年思维流] {model_name} 线路终于想好要说什么啦！")
                        return final_content.strip()
                    
            except Exception as ds_error:
                print(f"[年年思维流|警告] {model_name} 线路深度思考失败: {ds_error}")

    return "呜...年年听不懂你在说什么...服务器好像冒烟了喵..."

# 全局用户昵称缓存
_user_nickname_cache = {}
_NICKNAME_CACHE_DURATION = 600 # 缓存10分钟

async def get_user_nickname(bot: Bot, group_id: int, user_id: int) -> str:
    """
    一个带缓存的、安全的用户昵称获取函数。
    优先返回群名片，其次是QQ昵称。
    """
    cache_key = f"{group_id}_{user_id}"
    current_time = time.time()

    # 1. 检查缓存是否有效
    if cache_key in _user_nickname_cache and current_time - _user_nickname_cache[cache_key]['timestamp'] < _NICKNAME_CACHE_DURATION:
        return _user_nickname_cache[cache_key]['name']

    # 2. 缓存未命中或过期，调用API
    try:
        member_info = await bot.get_group_member_info(group_id=group_id, user_id=user_id, no_cache=True)
        nickname = member_info.get('card') or member_info.get('nickname')
        
        # 存入缓存
        _user_nickname_cache[cache_key] = {'name': nickname, 'timestamp': current_time}
        return nickname
    except Exception:
        # 如果API失败，尝试从已有缓存中获取（即使已过期），或者返回QQ号
        if cache_key in _user_nickname_cache:
            return _user_nickname_cache[cache_key]['name']
        return str(user_id)


async def get_web_knowledge(query: str, api_key: str, cx_id: str = None, proxy: str = "http://127.0.0.1:21882") -> str:
    """
    使用 Serper.dev API 进行全网搜索。
    (cx_id 参数仅为占位符，保持与原有接口结构一致，实际无需使用)
    """
    if not api_key:
        print("[搜索助手|警告] 未配置 Serper API Key，放弃检索。")
        return ""

    try:
        # 清洗冗余词汇，提取核心搜索词
        search_term = query.replace("是什么梗", "").replace("是谁", "").replace("年年", "").strip()
        if not search_term:
            return ""

        url = "https://google.serper.dev/search"
        payload = {
            "q": search_term,
            "hl": "zh-cn"  # 强制返回中文结果
        }
        headers = {
            'X-API-KEY': api_key,
            'Content-Type': 'application/json'
        }

        # 套用现成的本地代理
        async with httpx.AsyncClient(proxy=proxy) as client:
            response = await client.post(url, json=payload, headers=headers, timeout=12.0)
            response.raise_for_status()
            data = response.json()
            
            results_str = ""
            # 取前 3 条有机搜索结果（organic results）
            for item in data.get("organic", [])[:3]:
                title = item.get('title', '')
                snippet = item.get('snippet', '')
                results_str += f"[{title}]: {snippet}\n"
                
        return results_str.strip()
    except Exception as e:
        print(f"[搜索助手|错误] 搜索请求失败，已静默跳过: {e}")
        return ""
