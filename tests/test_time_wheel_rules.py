import unittest

from common.time_wheel_rules import (
    ACHERON_FUTURE_ACTIONS,
    ACHERON_MAX_HP,
    ACHERON_OVERCLOCK_COOLDOWN,
    ACHERON_ATTACK_COOLDOWN,
    ACHERON_WATCH_DAMAGE_MULTIPLIER,
    DISLOCATED_GEAR,
    HUB_FORGE_COST,
    SLEEPING_HUB,
    TIME_WHEEL,
    acheron_can_fall,
    acheron_damage_multiplier,
    acheron_phase,
    calculate_acheron_damage,
    fate_progress,
    missing_cost,
    rift_reward_multiplier,
    signin_reward_multiplier,
    work_cooldown_multiplier,
)


class TimeWheelRuleTests(unittest.TestCase):
    def test_hub_is_a_real_long_term_ur_sink(self):
        self.assertEqual(99, HUB_FORGE_COST["items"]["机械齿轮"])
        self.assertGreaterEqual(HUB_FORGE_COST["items"]["破损的零件"], 180)
        self.assertGreaterEqual(HUB_FORGE_COST["rift_fragments"], 50_000)
        self.assertLessEqual(HUB_FORGE_COST["fish"], 30_000)

    def test_missing_cost_counts_duplicate_inventory_items(self):
        cost = {"items": {"机械齿轮": 3}, "fish": 100, "rift_fragments": 50}
        missing = missing_cost(["机械齿轮", "机械齿轮"], 40, 10, cost)
        self.assertEqual({"机械齿轮": 1, "小鱼干": 60, "裂隙碎片": 40}, missing)

    def test_fate_progress_requires_long_cumulative_play(self):
        progress = fate_progress({
            "rift_floor": 20,
            "total_fishing_count": 400,
            "total_signin_days": 30,
            "work_proficiency": {"a": 25, "b": 35},
            "cooking_skill": 100,
            "favorability": 800,
        })
        self.assertTrue(all(done for _current, _target, done in progress.values()))
        self.assertFalse(fate_progress({"rift_floor": 20})["total_fishing_count"][2])

    def test_bond_power_is_the_primary_acheron_damage_source(self):
        weak = calculate_acheron_damage(200, 3, "校准", 1.0)
        strong = calculate_acheron_damage(900, 3, "校准", 1.0)
        self.assertEqual(4.5, strong / weak)
        self.assertGreater(
            calculate_acheron_damage(500, 4, "校准", 1.0),
            calculate_acheron_damage(500, 1, "校准", 1.0),
        )
        self.assertGreater(ACHERON_MAX_HP, strong)

    def test_overclock_and_watch_both_have_real_tradeoffs(self):
        baseline = calculate_acheron_damage(700, 3, "校准", 1.0)
        overclock = calculate_acheron_damage(700, 3, "超频", 1.0)
        watch = calculate_acheron_damage(700, 3, "守望", 1.0)
        self.assertGreater(overclock, baseline)
        self.assertGreater(
            ACHERON_OVERCLOCK_COOLDOWN, ACHERON_ATTACK_COOLDOWN
        )
        coordinated_pair = watch + int(
            baseline * ACHERON_WATCH_DAMAGE_MULTIPLIER
        )
        self.assertGreater(coordinated_pair, baseline * 2)
        self.assertLess(coordinated_pair, baseline * 2.25)

    def test_current_roster_is_the_boss_balance_baseline(self):
        top_solo = calculate_acheron_damage(933, 1, "校准", 1.0) * 24
        low_team = sum(
            calculate_acheron_damage(power, 3, "校准", 1.0)
            for power in (244, 220, 165)
        ) * 24
        target_team = sum(
            calculate_acheron_damage(power, 3, "校准", 1.0)
            for power in (933, 454, 244)
        ) * 24
        self.assertLess(top_solo, ACHERON_MAX_HP)
        self.assertLess(low_team, ACHERON_MAX_HP)
        self.assertGreater(target_team, ACHERON_MAX_HP)

    def test_three_phases_and_material_shields_are_real_rules(self):
        self.assertEqual("过去", acheron_phase(ACHERON_MAX_HP))
        self.assertEqual("现在", acheron_phase(int(ACHERON_MAX_HP * 0.6)))
        self.assertEqual("未来", acheron_phase(int(ACHERON_MAX_HP * 0.3)))
        self.assertEqual(
            0.4, acheron_damage_multiplier("过去", {})
        )
        self.assertEqual(
            1.0, acheron_damage_multiplier("过去", {"暗影晶体": 3})
        )
        self.assertEqual(
            1.0, acheron_damage_multiplier("现在", {"破碎的梦境碎片": 3})
        )

    def test_final_second_requires_three_distinct_participants(self):
        self.assertFalse(acheron_can_fall(0, 2))
        self.assertTrue(acheron_can_fall(0, 3))
        actions = {
            action: str(index)
            for index, action in enumerate(ACHERON_FUTURE_ACTIONS, 1)
        }
        self.assertTrue(acheron_can_fall(0, 3, actions))
        self.assertFalse(acheron_can_fall(
            0, 3, {action: "same" for action in ACHERON_FUTURE_ACTIONS}
        ))

    def test_component_and_complete_wheel_have_different_passives(self):
        self.assertEqual(0.90, work_cooldown_multiplier([SLEEPING_HUB]))
        self.assertEqual(0.80, work_cooldown_multiplier([TIME_WHEEL]))
        self.assertEqual(1.0, work_cooldown_multiplier([]))
        self.assertEqual(1.10, signin_reward_multiplier([SLEEPING_HUB]))
        self.assertEqual(1.12, rift_reward_multiplier([DISLOCATED_GEAR]))
        self.assertEqual(1.20, rift_reward_multiplier([TIME_WHEEL]))


if __name__ == "__main__":
    unittest.main()
