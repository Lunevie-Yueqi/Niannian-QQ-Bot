import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]


class FishingTrashKingDeathTests(unittest.TestCase):
    def setUp(self):
        self.source = (ROOT / "plugins" / "fishing.py").read_text(
            encoding="utf-8"
        )
        self.handler = self.source[self.source.index("@fishing_matcher.handle()"):]

    def test_assassination_is_one_percent_and_only_after_legal_cast(self):
        self.assertIn("TRASH_KING_ASSASSINATION_CHANCE = 0.01", self.source)

        stamina_commit = self.handler.index(
            "update_user_assets_hybrid(user_id, {'daily_stamina': daily_stamina})"
        )
        assassination_roll = self.handler.index(
            "random.random() < TRASH_KING_ASSASSINATION_CHANCE"
        )
        self.assertLess(stamina_commit, assassination_roll)

    def test_assassination_randomly_uses_all_five_events(self):
        event_start = self.source.index("TRASH_KING_ASSASSINATION_EVENTS = (")
        event_end = self.source.index("\n)\n", event_start) + 3
        events = self.source[event_start:event_end]
        self.assertEqual(5, events.count("（【小杂鱼之王】") + events.count("（你的【小杂鱼之王】"))
        self.assertIn(
            "random.choice(TRASH_KING_ASSASSINATION_EVENTS)", self.handler
        )

    def test_both_death_paths_remove_and_record_the_king(self):
        assassination_start = self.handler.index(
            "    # 【小杂鱼王庭事件】"
        )
        assassination_end = self.handler.index(
            "    # 【鲤鱼王跃龙门事件】",
            assassination_start,
        )
        assassination = self.handler[assassination_start:assassination_end]

        fatal_start = self.handler.index(
            "    if (\n"
            "        fish_name in TRASH_KING_FATAL_CATCHES"
        )
        fatal_end = self.handler.index(
            "    # 处理特殊物品",
            fatal_start,
        )
        fatal_catch = self.handler[fatal_start:fatal_end]

        for death_path in (assassination, fatal_catch):
            self.assertIn('inventory.remove("小杂鱼之王")', death_path)
            self.assertIn('consume_item("小杂鱼之王", 1)', death_path)

    def test_fatal_catches_are_explicit_and_early_return_keeps_epilogue(self):
        for item_name in (
            "断线水鬼",
            "克苏鲁的触须",
            "深渊凝视者之眼",
        ):
            self.assertIn(f'"{item_name}"', self.source)

        broken_line_start = self.handler.index(
            '    elif fish_name == "断线水鬼":'
        )
        broken_line_end = self.handler.index(
            '    elif fish_name == "派大星":',
            broken_line_start,
        )
        self.assertIn(
            "await matcher.finish(response + bonus_text)",
            self.handler[broken_line_start:broken_line_end],
        )


if __name__ == "__main__":
    unittest.main()
