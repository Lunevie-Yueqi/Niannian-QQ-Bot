import unittest
from unittest.mock import patch

import nonebot


try:
    nonebot.get_driver()
except ValueError:
    nonebot.init()

from plugins.cooking import _cooking_decision


class CookingWeatherRuleTests(unittest.TestCase):
    def decision(self, recipe, *, heat="", seasoning="", stars=0, tool="", technique=""):
        return _cooking_decision(
            recipe,
            "u1",
            "2026-08-09",
            heat,
            seasoning,
            100,
            0,
            stars,
            tool,
            False,
            technique,
        )

    def test_heavy_gale_blocks_only_food_god_not_normal_cooking(self):
        with patch("plugins.cooking.daily_weather", return_value="狂风"):
            normal = self.decision("猫的报恩（烤鱼）", stars=3)
            self.assertEqual(-0.25, normal["weather_success_delta"])
            self.assertTrue(normal["masterpiece_blocked"])
            self.assertEqual(0.0, normal["masterpiece_chance"])

            lower_heat = self.decision("猫的报恩（烤鱼）", heat="中火", stars=3)
            self.assertEqual(-0.08, lower_heat["weather_success_delta"])
            self.assertTrue(lower_heat["masterpiece_blocked"])
            self.assertEqual(0.0, lower_heat["masterpiece_chance"])

            rope = self.decision(
                "猫的报恩（烤鱼）", stars=3, tool="油封火绳"
            )
            self.assertTrue(rope["countermeasure_effective"])
            self.assertFalse(rope["masterpiece_blocked"])
            self.assertEqual(-0.10, rope["weather_success_delta"])
            self.assertAlmostEqual(0.055, rope["masterpiece_chance"])

            core = self.decision(
                "猫的报恩（烤鱼）", stars=3, tool="防风炉心"
            )
            self.assertTrue(core["countermeasure_effective"])
            self.assertFalse(core["masterpiece_blocked"])
            self.assertEqual(0.0, core["weather_success_delta"])
            self.assertEqual(0.11, core["masterpiece_chance"])

            quick = self.decision(
                "猫的报恩（烤鱼）", stars=3, technique="快收"
            )
            self.assertTrue(quick["technique_effective"])
            self.assertTrue(quick["masterpiece_blocked"])
            self.assertAlmostEqual(-0.08, quick["weather_success_delta"])
            self.assertEqual(0.0, quick["masterpiece_chance"])

    def test_advance_preparation_only_clears_success_penalty(self):
        with patch("plugins.cooking.daily_weather", return_value="狂风"):
            prepared = _cooking_decision(
                "猫的报恩（烤鱼）", "u1", "2026-08-09", "大火", "",
                100, 0, 0, "", True,
            )
        self.assertTrue(prepared["preparation_effective"])
        self.assertEqual(-0.10, prepared["weather_success_delta"])
        self.assertAlmostEqual(-0.05, prepared["weather_masterpiece_delta"])

    def test_gale_is_an_opportunity_for_no_fire_recipe(self):
        with patch("plugins.cooking.daily_weather", return_value="狂风"):
            decision = self.decision("入口即化的猫爪果冻")
        self.assertEqual("无火", decision["best_heat"])
        self.assertEqual(0.10, decision["weather_success_delta"])
        self.assertEqual(0.10, decision["masterpiece_chance"])

    def test_food_god_chance_is_capped_and_never_guaranteed(self):
        with patch("plugins.cooking.daily_weather", return_value="晴朗"):
            probe = self.decision("猫的报恩（烤鱼）")
            decision = self.decision(
                "猫的报恩（烤鱼）",
                heat=probe["best_heat"],
                seasoning=probe["best_seasoning"],
                stars=5,
            )
        self.assertEqual(0.27, decision["masterpiece_chance"])
        self.assertLessEqual(decision["masterpiece_chance"], 0.30)


if __name__ == "__main__":
    unittest.main()
