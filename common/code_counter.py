import os
import traceback
from pathlib import Path

def count_codebase(directory):
    total_files = 0
    total_lines = 0
    total_code_lines = 0
    total_comment_lines = 0
    total_blank_lines = 0
    total_chars = 0

    # 需要跳过的系统文件夹、缓存或无关图片文件夹
    exclude_dirs = {'__pycache__', '.git', '.idea', 'venv', 'env', 'node_modules', 'data', 'images'}

    print(f"🚀 正在扫描项目根目录: {directory}")
    print(f"🔍 放心，系统会自动深入扫描 plugins, common 等所有子文件夹...\n")

    for root, dirs, files in os.walk(directory):
        # 过滤掉不需要扫描的文件夹（比如图片数据文件夹，加快速度）
        dirs[:] = [d for d in dirs if d not in exclude_dirs]

        for file in files:
            # 只统计 Python 代码文件
            if file.endswith('.py'):
                filepath = os.path.join(root, file)
                total_files += 1
                
                try:
                    # 使用 utf-8 编码只读打开文件，如果遇到奇怪字符忽略错误，防止中断
                    with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                        in_multiline_comment = False
                        docstring_quote = ""
                        
                        for line in f:
                            total_lines += 1
                            total_chars += len(line)
                            stripped = line.strip()

                            # 1. 统计空行
                            if not stripped:
                                total_blank_lines += 1
                                continue

                            # 2. 统计多行注释/文档字符串 (''' 或 """)
                            if stripped.startswith('"""') or stripped.startswith("'''"):
                                if not in_multiline_comment:
                                    in_multiline_comment = True
                                    docstring_quote = stripped[:3]
                                    total_comment_lines += 1
                                    # 如果单行闭合了多行注释 (如 """ xxx """)
                                    if stripped.endswith(docstring_quote) and len(stripped) > 3:
                                        in_multiline_comment = False
                                else:
                                    if stripped.endswith(docstring_quote):
                                        in_multiline_comment = False
                                    total_comment_lines += 1
                                continue

                            if in_multiline_comment:
                                total_comment_lines += 1
                                continue

                            # 3. 统计单行注释
                            if stripped.startswith('#'):
                                total_comment_lines += 1
                            # 4. 统计纯逻辑代码行
                            else:
                                total_code_lines += 1

                except Exception as e:
                    print(f"⚠️ 无法读取文件 {filepath}: {e}")

    # 打印极具视觉冲击力的报告
    print("=" * 45)
    print(" 👑 年年Bot 项目代码量硬核统计报告 👑 ")
    print("=" * 45)
    print(f"📁 扫描核心模块数: {total_files} 个 Python 文件")
    print("-" * 45)
    print(f"📝 键盘敲击总字符: {total_chars:,} 个字符")
    print(f"📏 工程总行数:     {total_lines:,} 行")
    print(f"💻 纯逻辑代码行:   {total_code_lines:,} 行")
    print(f"💡 构思与注释行:   {total_comment_lines:,} 行")
    print(f"🔲 结构空行:       {total_blank_lines:,} 行")
    print("=" * 45)
    print("📢 开发者寄语：")
    print("每一个复杂的判定、每一次防风控的毫秒级计算、")
    print("每一条猫娘的傲娇回复，都是无数个日夜敲出来的。")
    print("免费开源不易，你可以反馈Bug，但请带着尊重！")
    print("=" * 45)

if __name__ == "__main__":
    try:
        # 机器人项目根目录
        BOT_DIRECTORY = Path(__file__).resolve().parents[1]
        count_codebase(BOT_DIRECTORY)
    except Exception as e:
        print("\n❌ 哎呀，运行过程中发生了意料之外的错误：")
        traceback.print_exc()
    finally:
        # 等待回车后退出，便于查看统计结果。
        input("\n✨ 统计完成！请截图保存后，按回车键 (Enter) 退出程序...")
