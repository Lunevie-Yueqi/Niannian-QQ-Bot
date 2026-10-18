import unittest

from plugins.rift_bestiary_data import (
    RIFT_BESTIARY_BOSS_IDS,
    RIFT_BESTIARY_ENTRIES,
    RIFT_BESTIARY_MILESTONE_REWARDS,
    RIFT_BESTIARY_MILESTONE_TITLES,
    RIFT_BESTIARY_NORMAL_IDS,
    RIFT_BESTIARY_REWARDS,
    bestiary_story_stage,
    format_bestiary_milestone_notice,
)
from plugins.rift_data import MONSTERS


class RiftBestiaryDataTests(unittest.TestCase):
    def test_all_73_monsters_have_one_reward_and_story(self):
        self.assertEqual(73, len(MONSTERS))
        self.assertEqual(set(MONSTERS), set(RIFT_BESTIARY_REWARDS))
        self.assertEqual(set(MONSTERS), set(RIFT_BESTIARY_ENTRIES))
        self.assertEqual(87_475, sum(RIFT_BESTIARY_REWARDS.values()))
        for entry in RIFT_BESTIARY_ENTRIES.values():
            self.assertTrue(entry["habit"].strip())
            self.assertTrue(entry["story"].strip())
            self.assertTrue(entry["nian_note"].strip())

    def test_reward_tiers_cover_every_monster_once(self):
        elite_ids = set(MONSTERS) - RIFT_BESTIARY_NORMAL_IDS - RIFT_BESTIARY_BOSS_IDS
        self.assertFalse(RIFT_BESTIARY_NORMAL_IDS & RIFT_BESTIARY_BOSS_IDS)
        self.assertEqual(21, len(RIFT_BESTIARY_NORMAL_IDS))
        self.assertEqual(34, len(elite_ids))
        self.assertEqual(18, len(RIFT_BESTIARY_BOSS_IDS))
        self.assertTrue(all(
            200 <= RIFT_BESTIARY_REWARDS[monster_id] <= 500
            for monster_id in RIFT_BESTIARY_NORMAL_IDS
        ))
        self.assertTrue(all(
            500 <= RIFT_BESTIARY_REWARDS[monster_id] <= 1_000
            for monster_id in elite_ids
        ))
        self.assertTrue(all(
            1_000 <= RIFT_BESTIARY_REWARDS[monster_id] <= 5_000
            for monster_id in RIFT_BESTIARY_BOSS_IDS
        ))

    def test_story_stages_are_1_3_10(self):
        self.assertEqual([0, 1, 1, 2, 2, 3], [
            bestiary_story_stage(value) for value in (0, 1, 2, 3, 9, 10)
        ])

    def test_approved_milestones_total_one_hundred_thousand_fragments(self):
        self.assertEqual(
            {
                5: 1_000, 10: 1_500, 15: 2_000, 20: 2_500,
                25: 3_000, 30: 3_500, 35: 4_000, 40: 4_500,
                45: 5_000, 50: 6_000, 55: 7_000, 60: 8_000,
                65: 10_000, 70: 15_000, 73: 27_000,
            },
            RIFT_BESTIARY_MILESTONE_REWARDS,
        )
        self.assertEqual(100_000, sum(RIFT_BESTIARY_MILESTONE_REWARDS.values()))

    def test_approved_title_copy_is_verbatim(self):
        self.assertEqual({
            25: {
                "title": "窥见深渊轮廓之人",
                "description": "你已看清黑暗的雏形，不再是凡俗之眼。",
            },
            50: {
                "title": "万象的抄写员",
                "description": "笔尖划过法则，将无数虚空造物的形态封存于纸页。",
            },
            70: {
                "title": "执掌黄昏图鉴的契约者",
                "description": "你与裂隙的法则立下契约，成为它的编史官。",
            },
            73: {
                "title": "与猫踏遍终焉的叙事诗人",
                "description": "所有的尽头都已走过，故事由你和那只猫共同谱写。",
            },
        }, RIFT_BESTIARY_MILESTONE_TITLES)
        notice = format_bestiary_milestone_notice([25, 50, 70, 73])
        for title_data in RIFT_BESTIARY_MILESTONE_TITLES.values():
            self.assertIn(title_data["title"], notice)
            self.assertIn(title_data["description"], notice)


if __name__ == "__main__":
    unittest.main()
