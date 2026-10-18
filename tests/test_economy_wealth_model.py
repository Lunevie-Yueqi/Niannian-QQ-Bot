import unittest


class PlayerWealthModelTests(unittest.TestCase):
    def test_cash_bank_property_inventory_and_equipment_are_all_counted(self):
        from common.economy_wealth import calculate_player_wealth

        user = {
            "fish_count": 100,
            "bank_savings": {"balance": 900},
            "housing": {
                "type": "豪华别墅",
                "invested_in_renovation": {"fish": 50000},
                "furniture": ["软绵绵的猫窝"],
            },
            "inventory": ["世界树的嫩芽", "世界树的嫩芽", "普通材料"],
            "nian_equipment": {"weapon": "始源之喵刃", "armor": None},
        }
        result = calculate_player_wealth(
            user,
            housing_values={"豪华别墅": 80000},
            item_values={"世界树的嫩芽": 35000, "普通材料": 10, "始源之喵刃": 50000},
            furniture_values={"软绵绵的猫窝": 800},
        )

        self.assertEqual(1000, result["liquid_wealth"])
        self.assertEqual(130800, result["property_wealth"])
        self.assertEqual(70010, result["inventory_wealth"])
        self.assertEqual(50000, result["equipped_wealth"])
        self.assertEqual(251810, result["observable_wealth"])
        self.assertEqual([], result["unpriced_items"])

    def test_unknown_collectibles_are_reported_not_silently_valued_at_zero(self):
        from common.economy_wealth import calculate_player_wealth

        result = calculate_player_wealth(
            {"inventory": ["未定价收藏", "未定价收藏"], "nian_equipment": {"charm": "未知信物"}},
            housing_values={}, item_values={}, furniture_values={},
        )
        self.assertEqual(
            [{"name": "未定价收藏", "quantity": 2}, {"name": "未知信物", "quantity": 1}],
            result["unpriced_items"],
        )
        self.assertEqual(0, result["observable_wealth"])

    def test_ledger_income_spending_and_net_flow_are_separate(self):
        from common.economy_wealth import summarize_asset_ledger

        summary = summarize_asset_ledger([
            {"asset_type": "fish_count", "delta": 9999, "reason": "opening_balance"},
            {"asset_type": "fish_count", "delta": 500},
            {"asset_type": "fish_count", "delta": -200},
            {"asset_type": "bank_savings", "delta": 100},
            {"asset_type": "bank_savings", "delta": -50},
            {"asset_type": "inventory", "delta": 99},
        ])
        self.assertEqual(600, summary["income"])
        self.assertEqual(250, summary["spending"])
        self.assertEqual(350, summary["net_flow"])


class GroupActivityModelTests(unittest.TestCase):
    def test_activity_frequency_is_group_isolated(self):
        from common.economy_wealth import summarize_group_activity

        records = [
            {"group_id": "test-group", "date": "2026-07-01", "interacted_users": ["u1", "u2"]},
            {"group_id": "test-group", "date": "2026-07-02", "interacted_users": ["u1"]},
            {"group_id": "other", "date": "2026-07-02", "interacted_users": ["u3"]},
        ]
        result = summarize_group_activity(records, "test-group")
        self.assertEqual(2, result["u1"])
        self.assertEqual(1, result["u2"])
        self.assertNotIn("u3", result)


if __name__ == "__main__":
    unittest.main()
