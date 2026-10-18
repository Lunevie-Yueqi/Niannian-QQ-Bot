import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]


class FishingRareEventOrderTests(unittest.TestCase):
    def test_companion_rolls_only_after_legal_cast_is_committed(self):
        source = (ROOT / "plugins" / "fishing.py").read_text(encoding="utf-8")
        handler = source[source.index("@fishing_matcher.handle()"):]

        stamina_commit = handler.index(
            "update_user_assets_hybrid(user_id, {'daily_stamina': daily_stamina})"
        )
        dragon_roll = handler.index(
            '"蓄势待发的鲤鱼王" in inventory\n'
            "        and random.random() < 0.005",
        )
        sea_token_roll = handler.index(
            '"海王的信物" not in inventory\n'
            "        and random.random() < 0.005",
        )

        self.assertLess(stamina_commit, dragon_roll)
        self.assertLess(stamina_commit, sea_token_roll)
        self.assertIn("settle_companion_event()", handler)

    def test_companion_settlement_keeps_all_cast_costs_and_counters(self):
        source = (ROOT / "plugins" / "fishing.py").read_text(encoding="utf-8")
        start = source.index("    def settle_companion_event(")
        end = source.index("    # 【鲤鱼王跃龙门事件】", start)
        settlement = source[start:end]

        for field in (
            "'fish_count'",
            "'inventory'",
            "'daily_stamina'",
            "'last_fishing_date'",
            "'daily_fishing_count'",
            "'total_fishing_count'",
            "'fishing_timestamps'",
            "'item_durability'",
        ):
            self.assertIn(field, settlement)
        self.assertIn("'active_buffs'", settlement)
        self.assertIn("update_user_and_vault(", settlement)


if __name__ == "__main__":
    unittest.main()
