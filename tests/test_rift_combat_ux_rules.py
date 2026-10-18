import ast
import math
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).parents[1]
EXPLORATION = ROOT / "plugins" / "rift_exploration.py"
PURIFICATION = ROOT / "plugins" / "rift_purification.py"


def load_function(path: Path, name: str, namespace=None):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    selected = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    ]
    module = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(module)
    scope = dict(namespace or {})
    exec(compile(module, str(path), "exec"), scope)
    return scope[name]


class FixedRandom:
    def __init__(self, *values):
        self.values = iter(values)

    def random(self):
        return next(self.values)


class RiftCombatUxRuleTests(unittest.TestCase):
    def test_injury_formula_uses_base_hp_and_caps_each_victory_at_twenty_five(self):
        tree = ast.parse(EXPLORATION.read_text(encoding="utf-8"))
        selected = []
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "DAILY_RIFT_HEALTH"
                for target in node.targets
            ):
                selected.append(node)
            elif isinstance(node, ast.FunctionDef) and node.name in {
                "_battle_base_hp_remaining", "_victory_injury_gain",
            }:
                selected.append(node)
        module = ast.fix_missing_locations(ast.Module(selected, []))
        scope = {"T_State": dict, "math": math}
        exec(compile(module, str(EXPLORATION), "exec"), scope)
        gain = scope["_victory_injury_gain"]
        self.assertEqual(0, gain({"turn_combat": {"player_hp": 150, "temporary_player_hp": 0}}))
        self.assertEqual(7, gain({"turn_combat": {"player_hp": 135, "temporary_player_hp": 15}}))
        self.assertEqual(25, gain({"turn_combat": {"player_hp": 1, "temporary_player_hp": 0}}))

    def test_quick_resolution_is_offered_as_one_message_input(self):
        source = EXPLORATION.read_text(encoding="utf-8")
        self.assertIn("速战1／速战2／速战3", source)
        self.assertIn("direct_quick_choice = _direct_quick_choice(choice)", source)
        prompt = source[
            source.index("def _combat_choice_prompt"):
            source.index("def _rift_power_assessment")
        ]
        self.assertNotIn('lines.append("快速解决 ', prompt)

    def test_rift_injury_day_changes_at_five_in_the_morning(self):
        operational_date = load_function(
            EXPLORATION,
            "_rift_operational_date",
            namespace={"datetime": datetime, "timedelta": timedelta},
        )
        self.assertEqual(
            "2026-08-12", operational_date(datetime(2026, 8, 13, 4, 59))
        )
        self.assertEqual(
            "2026-08-13", operational_date(datetime(2026, 8, 13, 5, 0))
        )

    def test_unification_armor_really_increases_other_base_power_by_ten_percent(self):
        tree = ast.parse(PURIFICATION.read_text(encoding="utf-8"))
        selected = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name in {"_get_enhance_bonus", "calculate_bond_power"}
        ]
        module = ast.Module(body=selected, type_ignores=[])
        ast.fix_missing_locations(module)
        equipment_stats = {
            "测试武器": {"power": 100, "tier": "T5 - 天启"},
            "万法归一之袍": {"power": 90, "tier": "T5 - 天启"},
            "测试饰品": {"power": 50, "tier": "T5 - 天启"},
        }
        scope = {"EQUIPMENT_STATS": equipment_stats, "time": time}
        exec(compile(module, str(PURIFICATION), "exec"), scope)
        user = {
            "favorability": 0,
            "nian_equipment": {
                "weapon": "测试武器",
                "armor": "万法归一之袍",
                "charm": "测试饰品",
            },
        }
        self.assertEqual(270, scope["calculate_bond_power"](user))

    def _resolver(self, *random_values):
        return load_function(
            PURIFICATION,
            "resolve_combat_core",
            namespace={
                "rift_equipment_success_bonus": lambda user: 0.0,
                "random": FixedRandom(*random_values),
            },
        )

    def test_full_turn_result_is_authoritative_and_never_fumbles_again(self):
        user = {"nian_equipment": {}}
        won = self._resolver()(user, 100, 120, 1.0, authoritative_result=True)
        lost = self._resolver()(user, 100, 120, 0.0, authoritative_result=False)
        self.assertTrue(won[0])
        self.assertFalse(lost[0])
        self.assertNotIn("失手", won[1] or "")

    def test_instant_win_equipment_cannot_override_a_full_turn_loss(self):
        users = (
            {"nian_equipment": {"charm": "拉赫姆的残破核心"}},
            {"nian_equipment": {"weapon": "誓约胜利之剑"}},
            {"nian_equipment": {"charm": "永恒盟约之证"}},
        )
        for user in users:
            with self.subTest(equipment=user["nian_equipment"]):
                result = self._resolver()(
                    user, 100, 50, 0.0, authoritative_result=False
                )
                self.assertFalse(result[0])
                self.assertIsNone(result[1])

    def test_five_percent_fumble_stays_in_one_round_resolution(self):
        user = {"nian_equipment": {}}
        fumbled = self._resolver(0.96)(
            user, 100, 150, 0.95, one_round_fumble_cap=True
        )
        guaranteed = self._resolver(0.999)(
            user, 100, 151, 1.0, one_round_fumble_cap=True
        )
        self.assertFalse(fumbled[0])
        self.assertIn("失手", fumbled[1])
        self.assertTrue(guaranteed[0])

    def test_timeout_is_two_minutes_and_skips_only_one_player_turn(self):
        source = EXPLORATION.read_text(encoding="utf-8")
        self.assertIn("COMBAT_TURN_TIMEOUT_SECONDS = 120", source)
        fallback = source[
            source.index("async def _combat_timeout_fallback"):
            source.index("async def _combat_timer")
        ]
        self.assertEqual(1, fallback.count("_resolve_turn_exchange("))
        self.assertIn("TIMEOUT_SKIP_TACTIC", fallback)
        self.assertNotIn('"强袭猛攻"', fallback)
        handler_start = source.index("async def handle_exploration")
        handler = source[
            handler_start:
            source.index("async def _resolve_combat", handler_start)
        ]
        self.assertIn("_restart_combat_timer(bot, event, state)", handler)

    def test_active_exchange_has_no_duplicate_body_damage_or_old_counter_sentence(self):
        source = EXPLORATION.read_text(encoding="utf-8")
        active = source[
            source.index("def _resolve_turn_exchange("):
            source.index("TACTICAL_MECHANIC_MONSTERS =")
        ]
        self.assertNotIn("敌人本体受到", active)
        self.assertNotIn("对方反击", active)
        self.assertIn("冲击波及本体", active)
        self.assertIn("对方这一击", active)
        self.assertIn("mastery_bypass = False", active)
        self.assertNotIn("mastery_bypass = bond_power >= difficulty * 1.5", active)

    def test_result_folding_keeps_critical_events(self):
        fold_messages = load_function(
            EXPLORATION, "_fold_turn_messages", namespace={}
        )
        folded = fold_messages([
            "🛡️ 护甲稳住反击支点，本回合护盾提高 15%。",
            "🗡️【破位战技】力量压向部位。",
            "🎯【部位破坏·遗忘镰刃】碎开了！",
            "💢 敌人 -28",
            "💥 对方这一击 33｜护盾挡下 1｜生命 -32",
            "🐟【热鱼口粮】恢复 20 点血量，并止住流血。",
        ])
        self.assertIn("部位破坏", folded)
        self.assertIn("生命 -32", folded)
        self.assertIn("恢复 20", folded)
        self.assertLessEqual(len(folded.splitlines()), 6)

        fold_result = load_function(
            EXPLORATION,
            "_fold_turn_result_sections",
            namespace={"_fold_turn_messages": fold_messages},
        )
        result_card = fold_result([
            "📊【第 1 回合】",
            "🎯【遗忘镰刃】-32｜冲击波及本体 -20\n"
            "🎯【部位破坏·遗忘镰刃】碎开了！\n"
            "镰刃断开，处决刻印被重置。\n"
            "🎯 部位一碎，那道蓄势也跟着散了；这一击没能落下来。\n"
            "✨【其余联动】护甲稳住／镜光折返",
        ])
        self.assertEqual(5, len("\n".join(result_card).splitlines()))

    def test_failed_observation_applies_normal_injury_and_has_mobile_ledger(self):
        source = EXPLORATION.read_text(encoding="utf-8")
        start = source.index("async def _settle_failed_observation")
        end = source.index("async def _combat_timeout_fallback", start)
        branch = source[start:end]

        self.assertIn("injury_gain = 0 if starry_shelter_active else 30", branch)
        self.assertIn('\"rift_injury\": injury_after', branch)
        self.assertIn("🩹 伤势", branch)
        self.assertNotIn("年年因为战术失败有些委屈", branch)

    def test_auditor_does_not_open_the_retired_second_strategy_questionnaire(self):
        source = EXPLORATION.read_text(encoding="utf-8")
        setup = source[
            source.index("async def _setup_combat"):
            source.index("async def handle_exploration")
        ]
        self.assertIn(
            'None if monster_id == "the_auditor" else monster.get("strategy_mechanic")',
            setup,
        )

    def test_collector_loss_copy_does_not_promise_an_unexecuted_recovery(self):
        source = PURIFICATION.read_text(encoding="utf-8")
        branch = source[
            source.index("def _handle_collector_steal"):
            source.index("def resolve_combat_core")
        ]
        self.assertIn("先把剩下的东西护好", branch)
        self.assertNotIn("本小姐去把它抢回来", branch)


if __name__ == "__main__":
    unittest.main()
