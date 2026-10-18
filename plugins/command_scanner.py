import os
import re
from pathlib import Path
from nonebot import on_command
from nonebot.matcher import Matcher
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent


# 当前公开/管理指令清单约 55～56 个模块、7.4k～8.0k 字。
# 每册容纳 24 个模块后稳定为 3 册；总字数限制仍单独兜底，避免退回单条超长消息。
FORWARD_PAYLOAD_NODE_LIMIT = 24
FORWARD_PAYLOAD_CHAR_LIMIT = 5200
FORWARD_NODE_CHAR_LIMIT = 1600
FALLBACK_MESSAGE_CHAR_LIMIT = 1500


def _split_report_text(text: str, limit: int) -> list[str]:
    """按行拆分长报告，确保单个节点不会再次触发平台长度限制。"""
    limit = max(1, int(limit))
    chunks: list[str] = []
    current = ""
    for line in str(text).splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current.rstrip("\n"))
                current = ""
            chunks.append(line[:limit].rstrip("\n"))
            line = line[limit:]
        if current and len(current) + len(line) > limit:
            chunks.append(current.rstrip("\n"))
            current = ""
        current += line
    if current or not chunks:
        chunks.append(current.rstrip("\n"))
    return chunks


def _pack_report_batches(contents: list[str]) -> list[list[str]]:
    """同时限制节点数和总字数，生成可稳定发送的多册报告。"""
    batches: list[list[str]] = []
    current: list[str] = []
    current_chars = 0
    fragments = [
        fragment
        for content in contents
        for fragment in _split_report_text(content, FORWARD_NODE_CHAR_LIMIT)
    ]
    for fragment in fragments:
        if current and (
            len(current) >= FORWARD_PAYLOAD_NODE_LIMIT
            or current_chars + len(fragment) > FORWARD_PAYLOAD_CHAR_LIMIT
        ):
            batches.append(current)
            current = []
            current_chars = 0
        current.append(fragment)
        current_chars += len(fragment)
    if current or not batches:
        batches.append(current)
    return batches

# 导入主人的ID配置，用于身份鉴定
from common.config import MASTER_ID

# 普通玩家可查询公开指令，管理员可查看完整列表。
scanner_matcher = on_command("扫描全服指令", aliases={"汇总指令", "查指令", "指令大全"}, priority=5, block=True)

@scanner_matcher.handle()
async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):
    # 1. 【动态身份识别】判断触发者是不是最高管理员（主人）
    is_admin = (str(event.user_id) == str(MASTER_ID)) or (str(event.user_id) in bot.config.superusers)
    
    if is_admin:
        await matcher.send("（年年滴滴滴地调出最高权限面板...主人请稍等，正在为您全量扫描喵~）")
    else:
        await matcher.send("（年年正在翻找为大家准备的指令小本本...请稍等喵~）")
        
    project_root = Path(os.getcwd())
    files_to_scan = list((project_root / "plugins").rglob("*.py"))
    main_file = project_root / "qq_bot_main.py"
    if main_file.exists():
        files_to_scan.append(main_file)
        
    command_dict = {}
    total_commands = 0
    admin_commands_count = 0
    
    # 捕捉整个 on_command(...) 块
    pattern = re.compile(r'on_command\s*\(\s*[\'"]([^\'"]+)[\'"](.*?)\)', re.DOTALL)

    for file_path in files_to_scan:
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
                matches = pattern.findall(content)
                
                if matches:
                    file_name = file_path.name
                    
                    for match in matches:
                        main_cmd = match[0]
                        args_str = match[1]
                        
                        # 判定该指令是否为管理员指令或隐藏彩蛋指令
                        is_superuser_cmd = "SUPERUSER" in args_str
                        is_hidden_cmd = "HIDDEN" in args_str  # 检测隐藏标记
                        
                        # ---
                        # 分流：如果是普通玩家，并且这是管理指令或隐藏指令，直接隐藏跳过！
                        # ---
                        if not is_admin and (is_superuser_cmd or is_hidden_cmd):
                            continue
                            
                        if file_name not in command_dict:
                            command_dict[file_name] = []
                        
                        # 提取别名
                        alias_match = re.search(r'aliases\s*=\s*\{([^}]+)\}', args_str)
                        cmd_display = f"/{main_cmd}"
                        if alias_match:
                            aliases_raw = alias_match.group(1)
                            aliases = [a.strip(' \'"') for a in aliases_raw.split(',')]
                            aliases = [a for a in aliases if a and a != '']
                            cmd_display += f" (别名: {', '.join(aliases)})"
                            
                        # 在管理员报告中标记各指令的权限。
                        if is_admin:
                            if is_superuser_cmd:
                                cmd_display = f"🔴[管理] " + cmd_display
                                admin_commands_count += 1
                            elif is_hidden_cmd:
                                # 主人的专属视角，能看到哪些指令是给玩家的彩蛋
                                cmd_display = f"🟣[彩蛋] " + cmd_display
                                admin_commands_count += 1
                            else:
                                cmd_display = f"🟢[通用] " + cmd_display
                        else:
                            # 普通玩家的指令列表
                            cmd_display = f"🔹 " + cmd_display
                            
                        command_dict[file_name].append(cmd_display)
                        total_commands += 1
        except Exception:
            continue

    command_dict = {k: v for k, v in command_dict.items() if v}

    def create_node(content: str) -> dict:
        return {
            "type": "node",
            "data": {
                "name": "年年后台终端",
                "uin": bot.self_id,
                "content": content,
            },
        }

    # 2. 根据身份生成不同的头部播报内容
    if is_admin:
        header_text = (f"👑 报告主人！最高权限扫描完毕！\n"
                       f"共发现 {total_commands} 个指令。\n"
                       f"（包含 {admin_commands_count} 个您的专属管理指令，已用🔴标出）\n"
                       f"以下是全库指令清单：")
    else:
        header_text = (f"✅ 报告！公开指令扫描完毕！\n"
                       f"共发现 {total_commands} 个大家可以玩的指令喵！\n"
                       f"以下是按功能模块分类的详细清单：")

    report_contents = []
    for fname, cmds in command_dict.items():
        file_report = f"📁 【{fname}】 包含指令：\n" + "\n".join([f"  {cmd}" for cmd in cmds])
        report_contents.append(file_report)

    report_batches = _pack_report_batches(report_contents)
    total_parts = len(report_batches)
    for part_number, batch in enumerate(report_batches, start=1):
        part_header = (
            f"{header_text}\n\n"
            f"📚 年年把小本本分成了第 {part_number}/{total_parts} 册，翻起来不会压到爪爪啦。"
        )
        forward_nodes = [create_node(part_header)]
        forward_nodes.extend(create_node(content) for content in batch)
        try:
            await bot.send_group_forward_msg(
                group_id=event.group_id,
                messages=forward_nodes,
            )
        except Exception as e:
            print(
                f"[指令汇总] 第 {part_number}/{total_parts} 册合并转发失败，"
                f"已降级为短消息分页发送: {e}"
            )
            fallback_text = "\n\n".join([part_header, *batch])
            for fallback_chunk in _split_report_text(
                fallback_text,
                FALLBACK_MESSAGE_CHAR_LIMIT,
            ):
                await matcher.send(fallback_chunk)
