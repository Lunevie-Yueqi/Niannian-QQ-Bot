import datetime
import unittest

from common.farm_rules import daily_weather as farm_daily_weather
from common.world_weather import (
    FAMILY_ADJACENCY,
    WEATHER_FAMILIES,
    WEATHER_STATION_MAINTENANCE,
    WEATHER_STATION_RULES,
    WORLD_WEATHER_WEIGHTS,
    daily_weather,
    daily_weather_state,
    forecast_weather,
    tomorrow_weather,
)


class WorldWeatherTests(unittest.TestCase):
    def test_station_maintenance_is_a_real_sink_even_at_full_guest_usage(self):
        expected = {
            1: (6, 1_200, {"一袋彩色玻璃珠": 1, "一小撮奇怪的沙子": 8, "破损的零件": 12}),
            2: (9, 3_500, {"一袋彩色玻璃珠": 2, "一小撮奇怪的沙子": 14, "破损的零件": 20}),
            3: (13, 8_500, {"一袋彩色玻璃珠": 3, "一小撮奇怪的沙子": 22, "破损的零件": 32}),
        }
        for level, (gain, fish_cost, materials) in expected.items():
            maintenance = WEATHER_STATION_MAINTENANCE[level]
            station = WEATHER_STATION_RULES[level]
            self.assertEqual(gain, maintenance["durability_gain"])
            self.assertEqual(fish_cost, maintenance["fish_cost"])
            self.assertEqual(materials, maintenance["materials"])
            self.assertEqual(station["durability"], gain * 2)

            owner_share = int(station["visitor_cost"] * 0.7)
            maximum_share_during_one_repair = (
                gain * station["guest_limit"] * owner_share
                / (station["guest_limit"] + 1)
            )
            self.assertGreater(fish_cost, maximum_share_during_one_repair)

    def test_eight_weather_families_cover_exactly_one_hundred_percent(self):
        self.assertEqual(100, sum(weight for _, weight in WORLD_WEATHER_WEIGHTS))
        self.assertEqual(
            {"晴空", "降雨", "风势", "雾气", "寒冷", "炎热", "雷云", "潮汐"},
            {weather for weather, _ in WORLD_WEATHER_WEIGHTS},
        )
        self.assertEqual(16, len({name for pair in WEATHER_FAMILIES.values() for name in pair}))

    def test_every_system_receives_the_same_stable_daily_weather(self):
        for offset in range(366):
            day = datetime.date(2026, 1, 1) + datetime.timedelta(days=offset)
            self.assertEqual(daily_weather(day), daily_weather(day))
            self.assertEqual(daily_weather(day), farm_daily_weather(day))

    def test_tomorrow_forecast_is_the_next_global_weather(self):
        for offset in range(60):
            day = datetime.date(2026, 8, 1) + datetime.timedelta(days=offset)
            self.assertEqual(
                daily_weather(day + datetime.timedelta(days=1)),
                tomorrow_weather(day),
            )

    def test_fronts_last_two_or_three_days(self):
        for offset in range(366):
            state = daily_weather_state(
                datetime.date(2026, 1, 1) + datetime.timedelta(days=offset)
            )
            self.assertIn(state.front_duration, {2, 3})
            self.assertGreaterEqual(state.front_day, 1)
            self.assertLessEqual(state.front_day, state.front_duration)

    def test_wrong_forecast_only_moves_to_adjacent_family(self):
        day = datetime.date(2026, 1, 1)
        wrong_count = 0
        for index in range(120):
            observed = day + datetime.timedelta(days=index)
            result = forecast_weather(f"u{index}", "owner", observed, 1)
            actual = daily_weather_state(observed + datetime.timedelta(days=1))
            if not result["family_correct"]:
                wrong_count += 1
                self.assertIn(result["predicted_family"], FAMILY_ADJACENCY[actual.family])
        self.assertGreater(wrong_count, 0)


if __name__ == "__main__":
    unittest.main()
