import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class CookingArchitectureTests(unittest.TestCase):
    def test_cooking_command_delegates_settlement_to_service(self):
        source = (ROOT / "plugins" / "cooking.py").read_text(encoding="utf-8")
        command = source.split(
            'craft_cook_matcher = on_command("烹饪"', 1
        )[1].split("# 【厨房经营】", 1)[0]
        self.assertIn("cooking_service.settle_attempt(", command)
        self.assertIn("cooking_service.classify_roll(", command)
        self.assertNotIn("record_and_get_recipe_global_count(", command)
        self.assertNotIn("update_user_assets_hybrid(", command)
        self.assertNotIn("inventory.remove(", command)

    def test_cooking_decision_receives_skill_and_recipe_requirement(self):
        source = (ROOT / "plugins" / "cooking.py").read_text(encoding="utf-8")
        command = source.split(
            'craft_cook_matcher = on_command("烹饪"', 1
        )[1].split("# 【厨房经营】", 1)[0]
        decision_call = command.split("decision = _cooking_decision(", 1)[1].split(
            ")", 1
        )[0]
        self.assertIn("skill,", decision_call)
        self.assertIn("recipe['skill_req'],", decision_call)

    def test_cooking_attempt_uses_compact_start_and_merged_result_notes(self):
        source = (ROOT / "plugins" / "cooking.py").read_text(encoding="utf-8")
        command = source.split(
            'craft_cook_matcher = on_command("烹饪"', 1
        )[1].split("# 【厨房经营】", 1)[0]

        self.assertIn('"📊 这一锅"', command)
        self.assertIn('f"⚡ 厨房精力：需 {energy_cost} 点"', command)
        self.assertIn('cooking_notes_text = (', command)
        self.assertEqual(4, command.count("+ cooking_notes_text"))
        self.assertNotIn("准备好了吗？嗯……随你怎么弄啦", command)
        self.assertNotIn("await asyncio.sleep(", command)

    def test_repository_owns_cooking_sql_and_plugin_keeps_player_text(self):
        plugin = (ROOT / "plugins" / "cooking.py").read_text(encoding="utf-8")
        service = (ROOT / "common" / "cooking_service.py").read_text(encoding="utf-8")
        self.assertNotIn("SELECT * FROM cooking_", plugin)
        self.assertNotIn("INSERT INTO cooking_", plugin)
        self.assertIn("BEGIN IMMEDIATE", service)
        self.assertIn("class CookingRepository", service)
        self.assertIn("class CookingService", service)

    def test_cooking_schema_is_a_versioned_migration(self):
        source = (ROOT / "common" / "sqlite_store.py").read_text(encoding="utf-8")
        self.assertIn("if 14 not in applied", source)
        self.assertIn("(14,'normalized_cooking_domain')", source)


if __name__ == "__main__":
    unittest.main()
