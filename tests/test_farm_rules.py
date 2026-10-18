import datetime
import unittest
from pathlib import Path

from common.farm_rules import (
    CROPS,
    FARM_REPAIR_STAGES,
    advance_plot,
    clear_plot_at,
    crop_ready,
    crop_weather_growth,
    crop_growth_hours,
    current_season,
    daily_weather,
    deterministic_yield,
    expansion_cost,
    crop_mastery_level,
    initial_farm_state,
    mastery_quality_bonus,
    plot_capacity,
    season_day,
    unlock_progress,
)


class FarmRuleTests(unittest.TestCase):
    def test_unlock_is_progressive_and_not_free(self):
        locked = unlock_progress({})
        self.assertFalse(any(done for _current, _target, done in locked.values()))
        ready = unlock_progress({
            "total_forage_count": 10,
            "total_signin_days": 7,
            "favorability": 100,
            "rift_floor": 3,
        })
        self.assertTrue(all(done for _current, _target, done in ready.values()))
        self.assertEqual(3, len(FARM_REPAIR_STAGES))

    def test_initial_farm_has_four_plots_and_expands_to_fifteen(self):
        self.assertEqual(4, len(initial_farm_state()["plots"]))
        self.assertEqual(15, plot_capacity(6))
        self.assertFalse(initial_farm_state()["plots"][0]["fertilized"])
        self.assertEqual(
            0.0, initial_farm_state()["plots"][0]["fertilizer_bonus"]
        )

    def test_missing_water_pauses_but_never_destroys_crop(self):
        plot = {
            "crop": "星露萝卜",
            "growth": 120.0,
            "last_tick": 1000.0,
            "watered_date": "2026-01-01",
        }
        result = advance_plot(
            plot, 4600.0, weather="晴朗", today="2026-01-02"
        )
        self.assertEqual("星露萝卜", result["crop"])
        self.assertEqual(120.0, result["growth"])

    def test_rain_auto_waters_without_destroying_crop(self):
        plot = {
            "crop": "星露萝卜",
            "growth": 0.0,
            "last_tick": 1000.0,
            "watered_date": "",
        }
        result = advance_plot(
            plot, 4600.0, weather="细雨", today="2026-01-02"
        )
        self.assertGreater(result["growth"], 3600.0)

    def test_prepared_soil_bag_clears_general_gale_slowdown(self):
        plot = {
            "crop": "星露萝卜",
            "growth": 0.0,
            "last_tick": 1000.0,
            "watered_date": "2026-01-02",
        }
        exposed = advance_plot(
            plot, 4600.0, weather="狂风", today="2026-01-02"
        )
        protected = advance_plot(
            plot, 4600.0, weather="狂风", today="2026-01-02",
            growth_multiplier=1.0,
        )
        self.assertEqual(3312.0, exposed["growth"])
        self.assertEqual(3600.0, protected["growth"])

    def test_heavy_weather_pauses_only_sensitive_crops(self):
        paused, reason = crop_weather_growth("暖阳番茄", "狂风")
        ordinary, ordinary_reason = crop_weather_growth("星露萝卜", "狂风")
        protected, protected_reason = crop_weather_growth(
            "暖阳番茄", "狂风", protected=True
        )
        self.assertEqual(0.0, paused)
        self.assertTrue(reason)
        self.assertGreater(ordinary, 0.0)
        self.assertFalse(ordinary_reason)
        self.assertEqual((1.0, ""), (protected, protected_reason))

    def test_ready_and_yield_are_deterministic(self):
        crop = "星露萝卜"
        plot = {"crop": crop, "growth": CROPS[crop]["growth_hours"] * 3600}
        self.assertTrue(crop_ready(plot))
        self.assertEqual(
            deterministic_yield(crop, 9, 0.2),
            deterministic_yield(crop, 9, 0.2),
        )

    def test_regrowing_crop_uses_declared_shorter_cycle(self):
        plot = {
            "crop": "暖阳番茄",
            "growth": 20 * 3600,
            "regrowing": True,
        }
        self.assertEqual(20, crop_growth_hours(plot))
        self.assertTrue(crop_ready(plot))
        plot["regrowing"] = False
        self.assertEqual(30, crop_growth_hours(plot))
        self.assertFalse(crop_ready(plot))

    def test_clear_plot_removes_only_the_selected_crop_without_refund(self):
        state = initial_farm_state()
        state["plots"][0] = {
            "crop": "四季豆",
            "growth": 12_000.0,
            "regrowing": True,
            "fertilized": True,
            "fertilizer_bonus": 0.12,
        }
        state["plots"][1] = {"crop": "星露萝卜", "growth": 300.0}

        cleared, removed = clear_plot_at(state, 0)

        self.assertEqual("四季豆", removed["crop"])
        self.assertIsNone(cleared["plots"][0]["crop"])
        self.assertFalse(cleared["plots"][0]["fertilized"])
        self.assertEqual("星露萝卜", cleared["plots"][1]["crop"])
        self.assertEqual("四季豆", state["plots"][0]["crop"])

    def test_clear_empty_plot_is_a_no_op(self):
        state = initial_farm_state()
        cleared, removed = clear_plot_at(state, 0)
        self.assertIsNone(removed)
        self.assertEqual(state, cleared)

    def test_farm_ui_hides_future_entries_but_keeps_current_steps(self):
        source = (
            Path(__file__).resolve().parents[1] / "plugins" / "farm.py"
        ).read_text(encoding="utf-8")
        self.assertIn(
            'clear_crop = on_command("铲除作物", aliases={"清空地块"}',
            source,
        )
        self.assertIn('if int(data.get("unlock_level", 1)) <= level', source)
        self.assertGreaterEqual(
            source.count('if int(state.get("level", 1)) < required_level:'),
            2,
        )
        self.assertIn("for chapter in unlocked:", source)
        self.assertIn("🛠️【当前可以建造】", source)
        self.assertIn("查看用料：/建造农场设施", source)

    def test_harvest_summary_does_not_repeat_separator_lines(self):
        source = (
            Path(__file__).resolve().parents[1] / "plugins" / "farm.py"
        ).read_text(encoding="utf-8")

        self.assertNotIn('"\\n━" * 12', source)
        self.assertIn('"\\n\\n收获的农产已放入背包！', source)

    def test_weather_and_season_are_stable_for_a_date(self):
        day = datetime.date(2026, 7, 25)
        self.assertEqual(daily_weather(day), daily_weather(day))
        self.assertEqual(current_season(day), current_season(day))
        self.assertGreaterEqual(season_day(day), 1)
        self.assertLessEqual(season_day(day), 14)
        self.assertEqual("春", current_season(datetime.date(2026, 1, 5)))
        self.assertEqual("夏", current_season(datetime.date(2026, 1, 19)))

    def test_long_term_depth_uses_reputation_and_mastery_not_only_money(self):
        self.assertEqual(50, expansion_cost(2)["reputation"])
        self.assertEqual(1500, expansion_cost(6)["reputation"])
        self.assertEqual(0, crop_mastery_level(9))
        self.assertEqual(1, crop_mastery_level(10))
        self.assertEqual(5, crop_mastery_level(250))
        self.assertGreater(mastery_quality_bonus(250), mastery_quality_bonus(10))


if __name__ == "__main__":
    unittest.main()
