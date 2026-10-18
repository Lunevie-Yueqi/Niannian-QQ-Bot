import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TRADER_PATH = ROOT / "plugins" / "npc_trader.py"
SOURCE = TRADER_PATH.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def _assignment_value(name: str):
    for node in TREE.body:
        if not isinstance(node, ast.Assign):
            continue
        if any(isinstance(target, ast.Name) and target.id == name for target in node.targets):
            return eval(compile(ast.Expression(node.value), str(TRADER_PATH), "eval"), {}, {})
    raise AssertionError(f"assignment not found: {name}")


def _function_source(name: str) -> str:
    for node in TREE.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(SOURCE, node) or ""
    raise AssertionError(f"function not found: {name}")


class TraderWeeklyScheduleTests(unittest.TestCase):
    def test_natural_spawn_interval_is_exactly_seven_days(self):
        self.assertEqual(
            7 * 24 * 60 * 60,
            _assignment_value("TRADER_NATURAL_SPAWN_INTERVAL_SECONDS"),
        )

    def test_mysterious_trader_job_has_no_probability_or_pity_path(self):
        source = _function_source("check_and_spawn_trader_job")
        self.assertIn("_weekly_natural_spawn_is_due(", source)
        self.assertNotIn("random.random()", source)
        self.assertNotIn("PITY_THRESHOLD", source)

    def test_astral_traveler_job_has_no_probability_or_pity_path(self):
        source = _function_source("check_and_spawn_astral_traveler_job")
        self.assertIn("_weekly_natural_spawn_is_due(", source)
        self.assertNotIn("random.random()", source)
        self.assertNotIn("PITY_THRESHOLD", source)

    def test_every_real_spawn_resets_the_natural_week(self):
        mysterious = _function_source("spawn_and_broadcast_trader")
        astral = _function_source("spawn_and_broadcast_astral_traveler")
        self.assertIn("TRADER_NATURAL_SPAWN_STATE", mysterious)
        self.assertIn("ASTRAL_TRAVELER_NATURAL_SPAWN_STATE", astral)
        self.assertIn("_reset_weekly_natural_spawn(", mysterious)
        self.assertIn("_reset_weekly_natural_spawn(", astral)


if __name__ == "__main__":
    unittest.main()
