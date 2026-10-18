import unittest

from common.niannian_life import (
    eligible_life_choices, parse_life_decision, parse_open_life_decision,
    price_discovered_item,
)


class NiannianLifeDecisionTests(unittest.TestCase):
    def test_choices_respect_budget_ownership_and_pet_requirements(self):
        summary = {
            "possessions": [
                {"item_key": "star_hairpin", "item_name": "星星发卡", "category": "衣物", "metadata": {}},
                {"item_key": "adopt_tuanzi", "item_name": "收养流浪猫“团子”", "category": "宠物",
                 "metadata": {"pet_name": "团子"}},
            ],
            "recent_events": [],
        }
        choices = eligible_life_choices(1500, summary)
        self.assertNotIn("star_hairpin", choices)
        self.assertNotIn("pet_food", choices)
        self.assertNotIn("navy_cape", choices)  # 保留 30% 储备后，余额不足以购买。

    def test_only_living_pets_occupy_pet_slots(self):
        catalog = [
            {
                "item_key": "adopt_new_cat",
                "name": "收养流浪猫“小雨”",
                "category": "宠物",
                "cost": 900,
                "durable": True,
                "active": True,
            },
            {
                "item_key": "pet_food",
                "name": "给宠物补充口粮",
                "category": "宠物日常",
                "cost": 160,
                "requires_pet": True,
                "active": True,
            },
        ]
        departed_summary = {
            "possessions": [
                {"item_key": "old_pet_1", "category": "宠物"},
                {"item_key": "old_pet_2", "category": "宠物"},
            ],
            "living_pets": [],
            "departed_pets": [{"item_key": "old_pet_1"}, {"item_key": "old_pet_2"}],
        }
        choices = eligible_life_choices(3000, departed_summary, catalog)
        self.assertIn("adopt_new_cat", choices)
        self.assertNotIn("pet_food", choices)

        living_summary = dict(departed_summary)
        living_summary["living_pets"] = [
            {"item_key": "living_1"},
            {"item_key": "living_2"},
        ]
        choices = eligible_life_choices(3000, living_summary, catalog)
        self.assertNotIn("adopt_new_cat", choices)
        self.assertIn("pet_food", choices)

    def test_model_decision_can_only_select_valid_catalog_key(self):
        choices = {"warm_goat_milk": {"name": "一瓶温热羊奶", "category": "食物", "cost": 80}}
        self.assertEqual(
            ("warm_goat_milk", "今天想喝点热的。"),
            parse_life_decision("BUY|warm_goat_milk|今天想喝点热的。", choices),
        )
        key, reason = parse_life_decision("BUY|invented_dragon|我要买龙", choices)
        self.assertIsNone(key)
        self.assertIn("可靠", reason)
        self.assertEqual((None, "今天想继续攒钱。"), parse_life_decision("SAVE|今天想继续攒钱。", choices))

    def test_ai_can_propose_a_new_item_but_cannot_choose_its_price(self):
        decision = parse_open_life_decision(
            "DISCOVER|衣物|杏黄色小雨衣|下雨时尾巴不想被淋湿", {}
        )
        self.assertEqual("discover", decision["action"])
        self.assertEqual("杏黄色小雨衣", decision["item_name"])
        self.assertEqual(
            price_discovered_item("衣物", "杏黄色小雨衣"), decision["cost"]
        )
        self.assertIsNone(
            parse_open_life_decision("DISCOVER|飞船|宇宙战舰|想买|1", {})
        )


if __name__ == "__main__":
    unittest.main()
