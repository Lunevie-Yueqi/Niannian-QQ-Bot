import unittest

import nonebot


try:
    nonebot.get_driver()
except ValueError:
    nonebot.init()

from plugins.fishing import (
    FISH_RARITY_LABELS,
    _apply_fishing_preparation,
    _apply_fishing_weather,
    fishing_line_break_chance,
    fishes,
    prices,
)


class FishingWeatherRuleTests(unittest.TestCase):
    def weights(self, weather):
        return _apply_fishing_weather([1.0] * len(fishes), fishes, prices, weather)

    def value(self, values, name):
        return values[fishes.index(name)]

    def test_weather_moves_fishing_windows_without_overriding_bait_rules(self):
        drizzle = self.weights("细雨")
        self.assertEqual(1.12, self.value(drizzle, "鲫鱼"))
        self.assertEqual(1.0, self.value(drizzle, "鳕鱼"))

        storm = self.weights("暴雨")
        self.assertEqual(1.20, self.value(storm, "鲫鱼"))
        self.assertEqual(0.90, self.value(storm, "破靴子"))

        gale = self.weights("狂风")
        self.assertEqual(1.15, self.value(gale, "鳗鱼"))
        self.assertEqual(0.85, self.value(gale, "鲫鱼"))

        fog = self.weights("薄雾")
        self.assertEqual(1.10, self.value(fog, "瓶中信"))

        cold = self.weights("寒潮")
        self.assertEqual(1.18, self.value(cold, "深海灯笼鱼"))
        self.assertEqual(0.88, self.value(cold, "鲫鱼"))

    def test_only_heavy_hazard_weather_breaks_lines(self):
        self.assertEqual(0.0, fishing_line_break_chance("和风"))
        self.assertEqual(0.0, fishing_line_break_chance("远雷"))
        self.assertEqual(0.10, fishing_line_break_chance("狂风"))
        self.assertEqual(0.12, fishing_line_break_chance("雷暴"))
        self.assertEqual(0.15, fishing_line_break_chance("风暴潮"))
        self.assertAlmostEqual(0.03, fishing_line_break_chance("风暴潮", True))

    def test_sink_weight_moves_only_normal_pool_and_creates_no_extra_probability(self):
        before = [1.0] * len(fishes)
        after = _apply_fishing_preparation(before, fishes, "深水")
        special_indices = [
            index for index, name in enumerate(fishes)
            if FISH_RARITY_LABELS.get(name) in {"特殊", "传说"}
        ]
        deep_indices = [
            index for index, name in enumerate(fishes)
            if FISH_RARITY_LABELS.get(name) in {"稀有", "非常稀有"}
        ]
        self.assertAlmostEqual(sum(before), sum(after))
        self.assertEqual(
            [before[index] for index in special_indices],
            [after[index] for index in special_indices],
        )
        self.assertAlmostEqual(
            sum(before[index] for index in deep_indices) * 1.10,
            sum(after[index] for index in deep_indices),
        )


if __name__ == "__main__":
    unittest.main()
