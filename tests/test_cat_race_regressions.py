import ast
import pathlib
import random
import time
import unittest


ROOT = pathlib.Path(__file__).parents[1]


def _load_function(path: pathlib.Path, function_name: str, namespace: dict):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == function_name
    )
    module = ast.Module(body=[function], type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(path), "exec"), namespace)
    return namespace[function_name]


class CatRaceStateRegressionTests(unittest.TestCase):
    def test_manual_and_scheduled_starts_share_complete_state_factory(self):
        path = ROOT / "plugins" / "cat_race.py"
        source = path.read_text(encoding="utf-8")
        self.assertGreaterEqual(
            source.count("active_races[group_id] = _create_race_state(group_id)"),
            2,
        )

        factory = _load_function(
            path,
            "_create_race_state",
            {
                "time": time,
                "random": random,
                "CAT_PROFILES": [
                    {"id": 1, "type": "favorite"},
                    {"id": 2, "type": "stable"},
                ],
            },
        )
        state = factory("12345", 100.25)
        self.assertEqual("12345:100.250000", state["race_id"])
        self.assertEqual("betting", state["state"])
        self.assertEqual(100.25, state["start_time"])
        self.assertEqual({}, state["bets"])
        self.assertEqual(0, state["message_id"])
        self.assertEqual(2, len(state["cats"]))

    def test_legacy_active_race_gets_a_stable_race_id(self):
        path = ROOT / "plugins" / "cat_race.py"
        ensure_race_id = _load_function(
            path,
            "_ensure_race_id",
            {"time": time},
        )
        legacy = {"start_time": 12.5, "cats": [], "bets": {}}
        self.assertEqual("88:12.500000", ensure_race_id("88", legacy))
        self.assertEqual("88:12.500000", legacy["race_id"])
        self.assertEqual("88:12.500000", ensure_race_id("88", legacy))

    def test_payouts_are_calculated_from_persisted_bet_shape(self):
        path = ROOT / "plugins" / "cat_race.py"
        calculate = _load_function(
            path,
            "_calculate_race_payouts",
            {},
        )
        payouts = calculate(
            {
                "u1": {"cat_id": 1, "amount": 10},
                "u2": {"cat_id": 2, "amount": 9},
            },
            {"id": 1, "payout": 2.5},
            0.25,
        )
        self.assertEqual({"u1": 25, "u2": 2}, payouts)

    def test_bet_stats_and_messages_cannot_precede_database_commit(self):
        source = (ROOT / "plugins" / "cat_race.py").read_text(encoding="utf-8")
        bet_start = source.index("@bet_matcher.handle()")
        bet_end = source.index("# 核心比赛逻辑", bet_start)
        bet_body = source[bet_start:bet_end]
        self.assertLess(
            bet_body.index("place_cat_race_bet("),
            bet_body.index('consume_item("小鱼干", amount)'),
        )

        race_start = source.index("async def run_race")
        race_body = source[race_start:]
        self.assertLess(
            race_body.index('race["bets"] = get_open_cat_race_bets(race_id)'),
            race_body.index("# 编辑消息，宣布比赛正式开始"),
        )
        self.assertLess(
            race_body.index("if not settle_cat_race(race_id, payouts):"),
            race_body.index("# 编辑消息，宣布比赛正式开始"),
        )
