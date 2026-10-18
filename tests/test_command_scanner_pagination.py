import ast
import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).parents[1]
SOURCE_PATH = ROOT / "plugins" / "command_scanner.py"


def _load_scanner_helpers():
    tree = ast.parse(SOURCE_PATH.read_text(encoding="utf-8"))
    wanted_assignments = {
        "FORWARD_PAYLOAD_NODE_LIMIT",
        "FORWARD_PAYLOAD_CHAR_LIMIT",
        "FORWARD_NODE_CHAR_LIMIT",
        "FALLBACK_MESSAGE_CHAR_LIMIT",
    }
    body = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in wanted_assignments
            for target in node.targets
        ):
            body.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in {
            "_split_report_text",
            "_pack_report_batches",
        }:
            body.append(node)
    module = ast.Module(body=body, type_ignores=[])
    ast.fix_missing_locations(module)
    namespace = {}
    exec(compile(module, str(SOURCE_PATH), "exec"), namespace)
    return namespace


class CommandScannerPaginationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helpers = _load_scanner_helpers()

    def test_oversized_report_is_split_into_bounded_forward_batches(self):
        pack = self.helpers["_pack_report_batches"]
        batches = pack([f"模块{i}\n" + "指令\n" * 700 for i in range(9)])

        self.assertGreater(len(batches), 1)
        for batch in batches:
            self.assertLessEqual(
                len(batch), self.helpers["FORWARD_PAYLOAD_NODE_LIMIT"]
            )
            self.assertLessEqual(
                sum(map(len, batch)),
                self.helpers["FORWARD_PAYLOAD_CHAR_LIMIT"],
            )
            self.assertTrue(all(
                len(node) <= self.helpers["FORWARD_NODE_CHAR_LIMIT"]
                for node in batch
            ))

    def test_plain_message_fallback_is_also_bounded(self):
        split = self.helpers["_split_report_text"]
        limit = self.helpers["FALLBACK_MESSAGE_CHAR_LIMIT"]
        chunks = split("一条很长的指令说明" * 1000, limit)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= limit for chunk in chunks))

    def test_current_catalog_is_packed_into_two_or_three_forward_pages(self):
        pattern = re.compile(
            r'on_command\s*\(\s*[\'"]([^\'"]+)[\'"](.*?)\)', re.DOTALL
        )
        reports = []
        for file_path in (ROOT / "plugins").rglob("*.py"):
            matches = pattern.findall(file_path.read_text(encoding="utf-8"))
            commands = []
            for main_command, arguments in matches:
                if "SUPERUSER" in arguments or "HIDDEN" in arguments:
                    continue
                commands.append(f"/{main_command}")
            if commands:
                reports.append(
                    f"📁 【{file_path.name}】 包含指令：\n"
                    + "\n".join(f"  {command}" for command in commands)
                )
        pages = self.helpers["_pack_report_batches"](reports)
        self.assertIn(len(pages), {2, 3})


if __name__ == "__main__":
    unittest.main()
