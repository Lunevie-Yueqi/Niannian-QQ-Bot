import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INTERACTIONS = ROOT / "plugins" / "interactions.py"


class WakeUpDurabilityArchitectureTests(unittest.TestCase):
    def _wake_methods(self):
        tree = ast.parse(INTERACTIONS.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign):
                if any(isinstance(target, ast.Name) and target.id == "WAKE_UP_METHODS"
                       for target in node.targets):
                    return ast.literal_eval(node.value)
        self.fail("WAKE_UP_METHODS is missing")

    def test_forget_me_not_has_thirty_percent_break_chance(self):
        method = self._wake_methods()["无论你在哪里，我都记得你。"]
        self.assertEqual("一枚勿忘我", method["item"])
        self.assertEqual(0.30, method["break_chance"])

    def test_wake_handler_uses_atomic_service_instead_of_inventory_snapshot_write(self):
        source = INTERACTIONS.read_text(encoding="utf-8")
        wake_block = source.split("# 双重奇迹唤醒系统", 1)[1]
        wake_block = wake_block.split("# 年年的秘密日记指令", 1)[0]
        self.assertIn("settle_wake_up(", wake_block)
        self.assertIn("refresh_bot_state_cache()", wake_block)
        self.assertNotIn("update_user_assets_hybrid", wake_block)
        self.assertNotIn("inventory.remove", wake_block)


if __name__ == "__main__":
    unittest.main()
