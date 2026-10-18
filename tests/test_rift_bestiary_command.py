import re
import unittest
from pathlib import Path

import nonebot

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init()

from plugins.command_scanner import _pack_report_batches
from plugins.rift_bestiary import _directory_pages, visible_bestiary_records
from plugins.rift_data import MONSTERS


class RiftBestiaryCommandTests(unittest.TestCase):
    def test_full_bestiary_is_exactly_three_forward_windows(self):
        records = visible_bestiary_records({
            "rift_bestiary_victories": {monster_id: 1 for monster_id in MONSTERS}
        })
        pages = _directory_pages(records)
        self.assertEqual(73, len(records))
        self.assertEqual([25, 25, 23], [len(page) for page in pages])

    def test_command_scanner_current_catalog_stays_within_three_windows(self):
        root = Path(__file__).resolve().parents[1]
        files = list((root / "plugins").rglob("*.py"))
        files.append(root / "qq_bot_main.py")
        pattern = re.compile(
            r'on_command\s*\(\s*[\'"]([^\'"]+)[\'"](.*?)\)', re.DOTALL
        )
        command_dict: dict[str, list[str]] = {}
        for file_path in files:
            if not file_path.exists():
                continue
            for main_cmd, arguments in pattern.findall(
                file_path.read_text(encoding="utf-8")
            ):
                display = f"/ {main_cmd}"
                alias_match = re.search(
                    r'aliases\s*=\s*\{([^}]+)\}', arguments
                )
                if alias_match:
                    display += " " + alias_match.group(1)
                if "SUPERUSER" in arguments:
                    display = "🔴[管理] " + display
                elif "HIDDEN" in arguments:
                    display = "🟣[彩蛋] " + display
                else:
                    display = "🟢[通用] " + display
                command_dict.setdefault(file_path.name, []).append(display)
        contents = [
            f"📁 【{file_name}】 包含指令：\n" + "\n".join(commands)
            for file_name, commands in command_dict.items()
            if commands
        ]
        batches = _pack_report_batches(contents)
        self.assertGreaterEqual(len(batches), 2)
        self.assertLessEqual(len(batches), 3)


if __name__ == "__main__":
    unittest.main()
