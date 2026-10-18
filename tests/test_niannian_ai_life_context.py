import unittest

from common.niannian_life import format_life_memory_context


class NiannianAiLifeContextTests(unittest.TestCase):
    def test_pet_ownership_is_explicitly_niannians_not_the_current_players(self):
        context = format_life_memory_context(
            1200,
            {
                "possessions": [],
                "living_pets": [
                    {
                        "pet_name": "慢慢",
                        "species": "小乌龟",
                        "health": 100,
                        "happiness": 90,
                    },
                    {
                        "pet_name": "团子",
                        "species": "流浪猫",
                        "health": 95,
                        "happiness": 88,
                    },
                ],
                "departed_pets": [],
                "recent_events": [],
                "recent_decisions": [],
            },
        )
        self.assertIn("主语是年年本人", context)
        self.assertIn("不是当前玩家", context)
        self.assertIn("慢慢", context)
        self.assertIn("小乌龟", context)
        self.assertIn("团子", context)
        self.assertIn("流浪猫", context)


if __name__ == "__main__":
    unittest.main()
