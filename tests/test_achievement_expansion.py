import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ACHIEVEMENTS_PATH = ROOT / "plugins" / "achievements.py"


def _literal_assignment(name: str):
    tree = ast.parse(ACHIEVEMENTS_PATH.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"missing assignment: {name}")


class AchievementExpansionTests(unittest.TestCase):
    def test_all_366_achievements_are_categorized_once(self):
        achievements = _literal_assignment("ACHIEVEMENTS_LIST")
        categories = _literal_assignment("ACHIEVEMENT_CATEGORIES")
        references = [
            achievement
            for values in categories.values()
            for achievement in values
        ]

        self.assertEqual(366, len(achievements))
        self.assertEqual(366, len(references))
        self.assertEqual(366, len(set(references)))
        self.assertEqual(set(achievements), set(references))
        self.assertEqual(21, len(categories["四季田垄"]))
        self.assertEqual(24, len(categories["星纹围栏"]))

    def test_four_failure_or_pressure_achievements_are_present(self):
        achievements = _literal_assignment("ACHIEVEMENTS_LIST")
        expected = {
            "把红灯拧到最亮",
            "今晚谁也别想睡",
            "这块木板记你的账",
            "药怎么又吐出来了",
        }
        self.assertTrue(expected.issubset(achievements))

    def test_all_66_new_achievements_show_the_real_unlock_reason(self):
        achievements = _literal_assignment("ACHIEVEMENTS_LIST")
        reasons = _literal_assignment("NEW_ACHIEVEMENT_UNLOCK_REASONS")
        self.assertEqual(66, len(reasons))
        self.assertTrue(set(reasons).issubset(achievements))
        self.assertTrue(all(str(reason).strip() for reason in reasons.values()))

        source = ACHIEVEMENTS_PATH.read_text(encoding="utf-8")
        self.assertIn("🎉【成就解锁】", source)
        self.assertIn('f"🎯 获得条件：{_unlock_reason}', source)
        self.assertNotIn("年年从小本本里抽出一枚刚擦亮的牌子", source)
        self.assertNotIn("收好啦。走过的路才不是一阵风", source)

    def test_unearned_placeholders_and_global_denominators_are_hidden(self):
        source = ACHIEVEMENTS_PATH.read_text(encoding="utf-8")
        self.assertNotIn("🔒【？？？】", source)
        self.assertNotIn("总收集进度", source)
        self.assertNotIn("总体完成度", source)
        self.assertIn('on_command(\n    "领取补发成就"', source)
        self.assertIn("共 366 个", source)

    def test_all_new_achievement_modules_have_live_trigger_wiring(self):
        expected_fragments = {
            "plugins/farm.py": "_grant_farm_snapshot",
            "plugins/rift_ranch.py": "_grant_ranch_snapshot",
            "plugins/daily_tasks.py": "daily_full_clear_dates",
            "plugins/fortune.py": "fortune_history",
            "plugins/mahjong_luck.py": "mahjong_tile_history",
            "plugins/niannian_life.py": "_grant_pet_achievements",
            "plugins/time_wheel.py": "岁月有了第一道轮廓",
            "plugins/trade.py": "trade_first_normal_transfer",
            "plugins/investment.py": "investment_first_vote",
            "plugins/cat_race.py": "十次押中尾巴尖",
            "plugins/work.py": "十张工牌都磨亮了",
        }
        for relative_path, fragment in expected_fragments.items():
            with self.subTest(relative_path=relative_path):
                source = (ROOT / relative_path).read_text(encoding="utf-8")
                self.assertIn(fragment, source)


if __name__ == "__main__":
    unittest.main()
