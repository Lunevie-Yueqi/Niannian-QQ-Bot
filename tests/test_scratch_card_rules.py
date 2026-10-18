import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INTERACTIONS = ROOT / "plugins" / "interactions.py"


def _assignment(name: str):
    tree = ast.parse(INTERACTIONS.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} is missing")


class ScratchCardRuleTests(unittest.TestCase):
    def test_legacy_prize_weights_and_ranges_are_unchanged(self):
        self.assertEqual(
            [
                ("头奖！{val}条小鱼干！", "fish", (8000, 12000), 2),
                ("{val}条小鱼干！", "fish", (800, 1200), 8),
                ("{val}条小鱼干！", "fish", (150, 250), 30),
                ("{val}条小鱼干！", "fish", (30, 70), 80),
                ("“谢谢惠顾！”", "nothing", 0, 570),
                ("一坨不明烧焦物...", "item", "一坨不明烧焦物", 110),
                ("{val}条小鱼干。", "fish", (1, 9), 100),
                ("年年的“安慰奖”", "item", "年年的“安慰奖”", 50),
                (
                    "一张写着“笨蛋”的便利贴",
                    "item",
                    "一张写着“笨蛋”的便利贴",
                    50,
                ),
            ],
            _assignment("SCRATCH_CARD_PRIZE_POOL"),
        )

    def test_direct_fish_expectation_stays_below_the_ticket_price(self):
        pool = _assignment("SCRATCH_CARD_PRIZE_POOL")
        total_weight = sum(entry[3] for entry in pool)
        expected_fish = 0.0
        cash_profit_weight = 0
        for _text, prize_type, value, weight in pool:
            if prize_type != "fish":
                continue
            mean_value = (
                (value[0] + value[1]) / 2
                if isinstance(value, tuple)
                else value
            )
            expected_fish += mean_value * weight / total_weight
            if (
                isinstance(value, tuple)
                and value[0] > _assignment("SCRATCH_CARD_PRICE")
            ):
                cash_profit_weight += weight

        self.assertEqual(1000, total_weight)
        self.assertAlmostEqual(38.5, expected_fish)
        self.assertEqual(100, _assignment("SCRATCH_CARD_PRICE"))
        self.assertAlmostEqual(0.04, cash_profit_weight / total_weight)

    def test_scratch_style_never_enters_the_random_draw(self):
        tree = ast.parse(INTERACTIONS.read_text(encoding="utf-8"))
        draw = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_draw_scratch_card"
        )
        self.assertEqual([], draw.args.args)
        draw_source = ast.unparse(draw)
        self.assertNotIn("style", draw_source)


if __name__ == "__main__":
    unittest.main()
