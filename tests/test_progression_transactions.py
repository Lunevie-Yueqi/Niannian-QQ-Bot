import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from common.sqlite_store import SQLiteStore


class ProgressionTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "progression.db"
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
            "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
            "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
            "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
            "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')"
        )
        connection.execute(
            "INSERT INTO users(id,inventory,fish_count,extra_data) VALUES (?,?,?,?)",
            (
                "u1",
                json.dumps(["机械齿轮", "机械齿轮"], ensure_ascii=False),
                1000,
                json.dumps({"rift_fragments": 500}, ensure_ascii=False),
            ),
        )
        connection.commit()
        connection.close()
        self.store = SQLiteStore(self.db_path)
        self.columns = {
            row[1]
            for row in self.store.connection.execute("PRAGMA table_info(users)")
        }

    def tearDown(self):
        self.store.connection.close()
        self.temp_dir.cleanup()

    def test_multi_asset_recipe_commits_as_one_operation(self):
        result = self.store.commit_progression_operation(
            "u1",
            self.columns,
            consume_items={"机械齿轮": 2},
            grant_items={"沉睡的岁月轮毂": 1},
            fish_delta=-600,
            rift_fragments_delta=-300,
            updates={"farm_unlock_state": {"repair_stage": 1}},
        )
        self.assertEqual(400, result["fish_count"])
        self.assertEqual(200, result["rift_fragments"])
        self.assertEqual(["沉睡的岁月轮毂"], self.store.get_inventory("u1"))
        self.assertEqual(
            {"repair_stage": 1},
            self.store.get_attributes("u1")["farm_unlock_state"],
        )

    def test_missing_material_rolls_back_every_field(self):
        with self.assertRaises(ValueError):
            self.store.commit_progression_operation(
                "u1",
                self.columns,
                consume_items={"机械齿轮": 3},
                fish_delta=-600,
                rift_fragments_delta=-300,
                updates={"farm_unlock_state": {"repair_stage": 1}},
            )
        self.assertEqual(1000, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(["机械齿轮", "机械齿轮"], self.store.get_inventory("u1"))
        self.assertNotIn("farm_unlock_state", self.store.get_attributes("u1"))

    def test_tactical_analyzer_upgrade_is_atomic_and_keeps_blueprint(self):
        materials = {
            "虚空残渣": 40,
            "破损的零件": 30,
            "机械齿轮": 15,
            "混沌之核": 20,
        }
        inventory = ["战术分析仪", "裂隙镜片改造图"]
        for item_name, quantity in materials.items():
            inventory.extend([item_name] * quantity)
        self.store.update_player(
            "u1",
            {"inventory": inventory, "fish_count": 60000, "rift_floor": 23},
            self.columns,
        )

        result = self.store.upgrade_tactical_analyzer(
            "u1",
            self.columns,
            analyzer_item="战术分析仪",
            blueprint_item="裂隙镜片改造图",
            required_floor=15,
            fish_cost=50000,
            material_costs=materials,
        )
        self.assertEqual(10000, result["fish_count"])
        self.assertIn("战术分析仪", result["inventory"])
        self.assertIn("裂隙镜片改造图", result["inventory"])
        for item_name in materials:
            self.assertNotIn(item_name, result["inventory"])
        self.assertTrue(
            self.store.get_attributes("u1")["tactical_analyzer_upgraded"]
        )

        with self.assertRaises(ValueError):
            self.store.upgrade_tactical_analyzer(
                "u1",
                self.columns,
                analyzer_item="战术分析仪",
                blueprint_item="裂隙镜片改造图",
                required_floor=15,
                fish_cost=50000,
                material_costs=materials,
            )
        self.assertEqual(10000, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_niannian_seed_purchase_and_plot_are_atomic(self):
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (json.dumps({"niannian_piggy_bank": 500}),),
        )
        self.store.connection.commit()
        balance = self.store.commit_niannian_farm_action(
            "u1",
            {"unlocked": True, "nian_plot": {"crop": "星露萝卜"}},
            self.columns,
            seed_cost=300,
            crop="星露萝卜",
        )
        self.assertEqual(200, balance)
        self.assertEqual(
            "星露萝卜",
            self.store.get_attributes("u1")["farm_state"]["nian_plot"]["crop"],
        )
        with self.assertRaises(ValueError):
            self.store.commit_niannian_farm_action(
                "u1",
                {"unlocked": True, "nian_plot": {"crop": "星界辣椒"}},
                self.columns,
                seed_cost=999,
                crop="星界辣椒",
            )
        self.assertEqual(
            "星露萝卜",
            self.store.get_attributes("u1")["farm_state"]["nian_plot"]["crop"],
        )

    def test_home_visitor_exchange_can_only_be_claimed_once(self):
        self.store.update_player(
            "u1",
            {
                "inventory": ["暗影晶体"] * 12,
                "housing": {
                    "type": "豪华别墅",
                    "home_visitor": {
                        "date": "2026-07-26",
                        "visitor_id": "time_goblin",
                        "interacted": False,
                    },
                },
            },
            self.columns,
        )
        first = self.store.settle_home_visitor(
            "u1",
            expected_date="2026-07-26",
            expected_visitor_id="time_goblin",
            consume_items={"暗影晶体": 12},
            grant_items={"命运的交易凭证": 1},
            fish_cost=500,
        )
        second = self.store.settle_home_visitor(
            "u1",
            expected_date="2026-07-26",
            expected_visitor_id="time_goblin",
            consume_items={"暗影晶体": 12},
            grant_items={"命运的交易凭证": 1},
            fish_cost=500,
        )
        self.assertEqual("settled", first["status"])
        self.assertEqual("already_interacted", second["status"])
        self.assertEqual(500, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(
            ["命运的交易凭证"], self.store.get_inventory("u1")
        )

    def test_home_visitor_missing_material_rolls_back_claim_flag(self):
        housing = {
            "type": "温暖公寓",
            "home_visitor": {
                "date": "2026-07-26",
                "visitor_id": "wandering_chef",
                "interacted": False,
            },
        }
        self.store.update_player(
            "u1",
            {"inventory": ["新鲜的蘑菇"] * 3, "housing": housing},
            self.columns,
        )
        with self.assertRaisesRegex(ValueError, "新鲜的蘑菇"):
            self.store.settle_home_visitor(
                "u1",
                expected_date="2026-07-26",
                expected_visitor_id="wandering_chef",
                consume_items={"新鲜的蘑菇": 4, "野蜂蜜": 1},
                grant_items={"菜谱残页": 2},
            )
        self.assertEqual(
            housing, self.store.get_attributes("u1")["housing"]
        )
        self.assertEqual(
            ["新鲜的蘑菇"] * 3, self.store.get_inventory("u1")
        )

    def test_wandering_chef_pages_enter_cooking_profile_not_inventory(self):
        self.store.update_player(
            "u1",
            {
                "inventory": ["新鲜的蘑菇"] * 4 + ["野蜂蜜"],
                "housing": {
                    "type": "温暖公寓",
                    "home_visitor": {
                        "date": "2026-07-26",
                        "visitor_id": "wandering_chef",
                        "interacted": False,
                    },
                },
            },
            self.columns,
        )
        result = self.store.settle_home_visitor(
            "u1",
            expected_date="2026-07-26",
            expected_visitor_id="wandering_chef",
            consume_items={"新鲜的蘑菇": 4, "野蜂蜜": 1},
            recipe_pages=2,
        )
        self.assertEqual("settled", result["status"])
        self.assertEqual([], self.store.get_inventory("u1"))
        self.assertEqual(
            2,
            self.store.connection.execute(
                "SELECT recipe_pages FROM cooking_profiles WHERE user_id='u1'"
            ).fetchone()[0],
        )

    def test_stale_home_visitor_cannot_be_claimed_after_date_changes(self):
        housing = {
            "type": "温暖公寓",
            "home_visitor": {
                "date": "2026-07-25",
                "visitor_id": "anran",
                "interacted": False,
            },
        }
        self.store.update_player(
            "u1",
            {"inventory": ["破损的零件"] * 20, "housing": housing},
            self.columns,
        )
        with self.assertRaisesRegex(ValueError, "state changed"):
            self.store.settle_home_visitor(
                "u1",
                expected_date="2026-07-26",
                expected_visitor_id="anran",
                consume_items={"破损的零件": 20},
                grant_items={"机械齿轮": 3},
            )
        self.assertEqual(housing, self.store.get_attributes("u1")["housing"])
        self.assertEqual(
            ["破损的零件"] * 20, self.store.get_inventory("u1")
        )

    def test_concurrent_home_visitor_claims_settle_one_gift(self):
        self.store.update_player(
            "u1",
            {
                "inventory": ["破损的零件"] * 20,
                "housing": {
                    "type": "温暖公寓",
                    "home_visitor": {
                        "date": "2026-07-26",
                        "visitor_id": "anran",
                        "interacted": False,
                    },
                },
            },
            self.columns,
        )
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        outcomes = []
        outcome_lock = threading.Lock()

        def claim(store):
            barrier.wait()
            result = store.settle_home_visitor(
                "u1",
                expected_date="2026-07-26",
                expected_visitor_id="anran",
                consume_items={"破损的零件": 20},
                grant_items={"机械齿轮": 3},
            )
            with outcome_lock:
                outcomes.append(result["status"])

        threads = [
            threading.Thread(target=claim, args=(store,))
            for store in (self.store, second_store)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertCountEqual(
            ["settled", "already_interacted"], outcomes
        )
        self.assertEqual(
            ["机械齿轮"] * 3, self.store.get_inventory("u1")
        )
        second_store.connection.close()


if __name__ == "__main__":
    unittest.main()
