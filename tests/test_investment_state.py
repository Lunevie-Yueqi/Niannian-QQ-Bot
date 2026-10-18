import time
import unittest

from common.group_blessings import effect_value, keep_group_buff
from common.investment_state import MAIN_GROUP_ID, current_project, normalize_group_investment


class InvestmentStateTests(unittest.TestCase):
    def test_main_group_starts_phase_two_and_keeps_old_progress(self):
        group, changed = normalize_group_investment(
            {"investments": {"Éñµî°Îßª": {"total": 1010, "contributors": {"u": 10}}}}, MAIN_GROUP_ID
        )
        self.assertTrue(changed)
        self.assertEqual(2, group["investment_stage"])
        self.assertEqual(1010, group["investments"]["神殿拔擢"]["total"])
        self.assertEqual("神殿拔擢", current_project(group))
        self.assertEqual(1.5, effect_value(group, "gacha_high_rarity_weight_multiplier"))

    def test_other_group_remains_phase_one(self):
        group, _ = normalize_group_investment(
            {"investments": {"ÉñÉçÀ©½¨": {"total": 9610, "contributors": {}}}}, "other"
        )
        self.assertEqual(1, group["investment_stage"])
        self.assertEqual(9610, group["investments"]["神社扩建"]["total"])

    def test_permanent_blessing_is_not_expired(self):
        buff = {"name": "丰收的祭典", "type": "permanent_shrine_buff"}
        self.assertTrue(keep_group_buff(buff, 9999999999))

    def test_timed_banquet_effect_is_read_until_expiry(self):
        group = {
            "active_buffs": [{
                "name": "一桌灯火",
                "type": "weekly_banquet",
                "expires_at": time.time() + 60,
                "effects": {
                    "cooking_success_bonus": 0.05,
                    "home_income_multiplier": 1.05,
                },
            }]
        }
        self.assertEqual(
            0.05, effect_value(group, "cooking_success_bonus", 0.0)
        )
        self.assertEqual(
            1.05, effect_value(group, "home_income_multiplier", 1.0)
        )


if __name__ == "__main__":
    unittest.main()
