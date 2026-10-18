import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PlayerTextInteractionTests(unittest.TestCase):
    def test_hidden_content_explanations_are_removed(self):
        paths = (
            "plugins/achievements.py",
            "plugins/housing.py",
            "plugins/rift_exploration.py",
            "plugins/cooking.py",
            "plugins/weather.py",
            "plugins/crafting.py",
        )
        source = "\n".join(
            (ROOT / path).read_text(encoding="utf-8") for path in paths
        )
        forbidden = (
            "别急着偷看答案",
            "现在不许偷看答案",
            "还没辨清的名字与缺口",
            "今日尚未留下判定记录",
            "若存在合格访客",
            "○尚未符合",
            "只把已经带回家的摆设写进这一页",
        )
        for text in forbidden:
            with self.subTest(text=text):
                self.assertNotIn(text, source)

    def test_vault_has_compact_summary_and_categorized_forward_details(self):
        source = (ROOT / "plugins/daily_tasks.py").read_text(encoding="utf-8")
        self.assertIn('"小金库明细"', source)
        self.assertIn('args.extract_plain_text().strip() in {"明细", "账本"}', source)
        self.assertIn("send_group_forward_msg", source)
        self.assertIn('return "生活支出"', source)
        self.assertIn('"食物", "衣物", "宠物", "宠物日常", "农场种子"', source)
        self.assertIn("📊 余额：", source)

    def test_routine_life_purchases_do_not_broadcast(self):
        source = (ROOT / "plugins/niannian_life.py").read_text(encoding="utf-8")
        self.assertIn('if purchase["category"] in {"衣物", "宠物"}:', source)
        self.assertNotIn("【年年的自主生活·", source)
        self.assertNotIn("purchase['decision_reason']", source)

    def test_unowned_apron_and_home_visitor_rules_are_not_rendered(self):
        cooking = (ROOT / "plugins/cooking.py").read_text(encoding="utf-8")
        housing = (ROOT / "plugins/housing.py").read_text(encoding="utf-8")
        self.assertNotIn("金色围裙：{'已系好", cooking)
        self.assertNotIn('f"来访条件：{visitor', housing)
        self.assertNotIn("当前生效舒适度", housing)

    def test_cooking_only_matches_owned_recipes_tools_and_techniques(self):
        source = (ROOT / "plugins/cooking.py").read_text(encoding="utf-8")
        self.assertIn("if name not in unlocked_recipes:", source)
        self.assertIn("available_techniques=available_techniques", source)
        self.assertIn("available_weather_tools=available_weather_tools", source)
        self.assertNotIn("你还没有学会「{recipe_name}」", source)

    def test_rift_prospect_preserves_information_earned_by_the_tool(self):
        source = (ROOT / "plugins/rift_exploration.py").read_text(encoding="utf-8")
        self.assertIn("还没正面撞见过的影子", source)
        self.assertIn("还有没被你带回过家的气味，名字藏住啦", source)
        self.assertIn("还有一小团陌生的亮光，等你亲手把它捡起来", source)
        self.assertIn("if monster_id in known_monsters", source)


if __name__ == "__main__":
    unittest.main()
