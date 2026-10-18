import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from common.cooking_service import (
    DAILY_KITCHEN_ENERGY,
    CookingError,
    CookingLimitReached,
    CookingRepository,
    CookingService,
    DuplicateCookingSettlement,
    InsufficientCookingIngredients,
    kitchen_energy_cost,
)
from common.sqlite_store import SQLiteStore


class CookingServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "cooking.db"
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "CREATE TABLE users ("
            "id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
            "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
            "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
            "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
            "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')"
        )
        connection.execute(
            "INSERT INTO users(id,inventory,fish_count,favorability,extra_data) "
            "VALUES (?,?,?,?,?)",
            (
                "u1",
                json.dumps(["新鲜的鱼肉", "水草", "水草"], ensure_ascii=False),
                100,
                10,
                json.dumps({
                    "unlocked_recipes": ["猫的报恩（烤鱼）"],
                    "cooking_skill": 30,
                }, ensure_ascii=False),
            ),
        )
        connection.commit()
        connection.close()
        self.store = SQLiteStore(self.db_path)
        self.repo = CookingRepository(self.store)
        self.service = CookingService(self.repo)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_schema_is_versioned_and_normalized(self):
        migration = self.store.connection.execute(
            "SELECT name FROM schema_migrations WHERE version=14"
        ).fetchone()
        self.assertEqual("normalized_cooking_domain", migration[0])
        self.assertEqual(
            "cooking_energy_restoration_and_group_banquets",
            self.store.connection.execute(
                "SELECT name FROM schema_migrations WHERE version=17"
            ).fetchone()[0],
        )
        self.assertEqual(
            "weather_preparations_and_cooking_notes",
            self.store.connection.execute(
                "SELECT name FROM schema_migrations WHERE version=18"
            ).fetchone()[0],
        )
        for table in (
            "cooking_profiles",
            "cooking_pantry",
            "cooking_recipe_mastery",
            "cooking_recipe_stats",
            "cooking_order_claims",
            "cooking_settlements",
            "cooking_saved_dishes",
            "cooking_recipe_restorations",
            "cooking_group_banquet_contributions",
            "cooking_blind_discoveries",
            "weather_preparations",
            "cooking_weather_notes",
        ):
            self.assertIsNotNone(self.store.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone())

    def test_greenhouse_tasting_discards_meal_rewards_and_is_idempotent(self):
        columns = {
            row[1]
            for row in self.store.connection.execute("PRAGMA table_info(users)")
        }
        inventory = self.store.get_inventory("u1")
        inventory.append("料理·猫的报恩（烤鱼）")
        greenhouse = {
            "unlocked": True,
            "ecosystems": ["溪流"],
            "creatures": [{
                "id": 1,
                "name": "月光蝌蚪",
                "mood": 70,
                "ecosystem": "溪流",
            }],
            "last_feed_date": "1970-01-01",
            "daily_feed_count": 0,
        }
        self.store.update_player(
            "u1",
            {"inventory": inventory, "dream_greenhouse": greenhouse},
            columns,
        )
        self.store.connection.execute(
            "INSERT INTO cooking_saved_dishes(user_id,recipe_name,reward_payload) "
            "VALUES (?,?,?)",
            (
                "u1",
                "猫的报恩（烤鱼）",
                json.dumps({
                    "fish": 999,
                    "favor": 99,
                    "items": {"机械齿轮": 9},
                    "buff": {"name": "不该发放"},
                }, ensure_ascii=False),
            ),
        )
        self.store.connection.commit()

        result = self.service.serve_saved_dish_to_greenhouse(
            user_id="u1",
            event_key="greenhouse-taste:u1:2026-08-01",
            creature_reference="#01",
            recipe_name="猫的报恩（烤鱼）",
            today="2026-08-01",
            daily_feed_limit=5,
        )
        self.assertEqual(70, result["old_mood"])
        self.assertEqual(80, result["new_mood"])
        self.assertNotIn("料理·猫的报恩（烤鱼）", self.store.get_inventory("u1"))
        self.assertNotIn("机械齿轮", self.store.get_inventory("u1"))
        row = self.store.connection.execute(
            "SELECT fish_count,favorability FROM users WHERE id='u1'"
        ).fetchone()
        self.assertEqual((100, 10), tuple(row))
        updated = self.store.get_attributes("u1")["dream_greenhouse"]
        self.assertEqual(1, updated["daily_feed_count"])
        self.assertEqual(80, updated["creatures"][0]["mood"])
        with self.assertRaises(DuplicateCookingSettlement):
            self.service.serve_saved_dish_to_greenhouse(
                user_id="u1",
                event_key="greenhouse-taste:u1:2026-08-01",
                creature_reference="#01",
                recipe_name="猫的报恩（烤鱼）",
                today="2026-08-01",
                daily_feed_limit=5,
            )

    def test_cooking_migration_does_not_collide_with_pet_migration_13(self):
        other_path = Path(self.temp.name) / "migration-collision.db"
        connection = sqlite3.connect(other_path)
        connection.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY,inventory TEXT DEFAULT '[]',"
            "fish_count INTEGER DEFAULT 0,favorability INTEGER DEFAULT 0,"
            "bank_savings TEXT DEFAULT '{}',extra_data TEXT DEFAULT '{}')"
        )
        connection.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY,name TEXT NOT NULL,"
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        connection.execute(
            "INSERT INTO schema_migrations(version,name) VALUES "
            "(13,'niannian_pet_player_interactions')"
        )
        connection.commit()
        connection.close()
        migrated = SQLiteStore(other_path)
        try:
            self.assertEqual(
                "normalized_cooking_domain",
                migrated.connection.execute(
                    "SELECT name FROM schema_migrations WHERE version=14"
                ).fetchone()[0],
            )
            self.assertIsNotNone(migrated.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='cooking_pantry'"
            ).fetchone())
        finally:
            migrated.close()

    def test_migration_preserves_legacy_first_cook_counts(self):
        other_path = Path(self.temp.name) / "legacy-cooking.db"
        connection = sqlite3.connect(other_path)
        connection.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY,inventory TEXT DEFAULT '[]',"
            "fish_count INTEGER DEFAULT 0,favorability INTEGER DEFAULT 0,"
            "bank_savings TEXT DEFAULT '{}',extra_data TEXT DEFAULT '{}')"
        )
        connection.execute(
            "CREATE TABLE document_records ("
            "table_name TEXT,doc_id INTEGER,data TEXT,revision INTEGER DEFAULT 0,"
            "updated_at TEXT,PRIMARY KEY(table_name,doc_id))"
        )
        connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES (?,?,?)",
            (
                "server_stats", 1,
                json.dumps({
                    "id": "global_recipe_stats",
                    "counts": {"猫的报恩（烤鱼）": 17},
                    "first_cooks": {
                        "猫的报恩（烤鱼）": {
                            "user_id": "old", "user_name": "老玩家", "timestamp": 12.0,
                        }
                    },
                }, ensure_ascii=False),
            ),
        )
        connection.commit()
        connection.close()
        migrated = SQLiteStore(other_path)
        try:
            row = migrated.connection.execute(
                "SELECT total_success,first_user_id FROM cooking_recipe_stats "
                "WHERE recipe_name='猫的报恩（烤鱼）'"
            ).fetchone()
            self.assertEqual((17, "old"), tuple(row))
        finally:
            migrated.close()

    def test_success_is_atomic_caps_daily_favor_and_converts_overflow_to_reputation(self):
        self.repo.deposit_ingredient("u1", "水草", 2, {"水草"})
        result = self.service.settle_attempt(
            user_id="u1",
            event_key="cook-1",
            user_name="测试玩家",
            recipe_name="猫的报恩（烤鱼）",
            ingredients={"新鲜的鱼肉": 1, "水草": 2},
            skill_required=0,
            outcome="success",
            destination="eat",
            skill_gain=3,
            requested_favor=120,
            fish_reward=50,
            item_rewards={"高级鱼饵": 1},
            mastery_xp=2,
            today="2026-07-25",
        )
        self.assertEqual(120, result["favor_gained"])
        self.assertEqual(0, result["reputation_gained"])
        self.assertEqual(130, result["favorability"])
        self.assertEqual(150, result["fish_count"])
        self.assertEqual([], self.repo.get_pantry("u1"))
        self.assertNotIn("新鲜的鱼肉", self.store.get_inventory("u1"))
        self.assertIn("高级鱼饵", self.store.get_inventory("u1"))
        self.assertEqual(2, result["mastery_xp"])
        self.assertTrue(result["first_discoverer"])

    def test_pantry_items_remain_visible_to_world_supply_controls(self):
        before = self.store.get_item_supply_snapshot(["水草"])["水草"]
        self.repo.deposit_ingredient("u1", "水草", 2, {"水草"})
        after = self.store.get_item_supply_snapshot(["水草"])["水草"]
        self.assertEqual(before, after)

    def test_supply_snapshot_falls_back_safely_before_cooking_migration_exists(self):
        self.store.connection.execute("DROP TABLE cooking_pantry")
        self.store.connection.commit()
        snapshot = self.store.get_item_supply_snapshot(["水草"])
        self.assertEqual({"quantity": 2, "holders": 1}, snapshot["水草"])

    def test_missing_ingredient_rolls_back_everything(self):
        before = self.store.get_inventory("u1")
        with self.assertRaises(InsufficientCookingIngredients):
            self.service.settle_attempt(
                user_id="u1",
                event_key="cook-missing",
                user_name="测试玩家",
                recipe_name="猫的报恩（烤鱼）",
                ingredients={"不存在的材料": 1},
                skill_required=0,
                outcome="success",
                destination="eat",
                skill_gain=3,
                requested_favor=10,
                fish_reward=999,
                today="2026-07-25",
            )
        self.assertEqual(before, self.store.get_inventory("u1"))
        self.assertEqual(100, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertIsNone(self.store.connection.execute(
            "SELECT 1 FROM cooking_settlements WHERE event_key='cook-missing'"
        ).fetchone())

    def test_duplicate_event_and_daily_energy_cannot_double_settle(self):
        kwargs = dict(
            user_id="u1",
            event_key="cook-once",
            user_name="测试玩家",
            recipe_name="猫的报恩（烤鱼）",
            ingredients={"新鲜的鱼肉": 1},
            skill_required=0,
            outcome="success",
            destination="eat",
            skill_gain=1,
            requested_favor=2,
            today="2026-07-25",
        )
        self.service.settle_attempt(**kwargs)
        with self.assertRaises(DuplicateCookingSettlement):
            self.service.settle_attempt(**kwargs)
        self.store.connection.execute(
            "UPDATE cooking_profiles SET daily_energy_date='2026-07-25',"
            "daily_energy_spent=100 WHERE user_id='u1'"
        )
        self.store.connection.commit()
        with self.assertRaises(CookingLimitReached):
            self.service.settle_attempt(
                **{**kwargs, "event_key": "cook-limit", "ingredients": {}}
            )

    def test_save_destination_defers_complete_reward_payload_until_enjoyed(self):
        result = self.service.settle_attempt(
            user_id="u1",
            event_key="cook-save",
            user_name="测试玩家",
            recipe_name="猫的报恩（烤鱼）",
            ingredients={"新鲜的鱼肉": 1},
            skill_required=0,
            outcome="success",
            destination="save",
            skill_gain=1,
            requested_favor=60,
            fish_reward=500,
            item_rewards={"高级鱼饵": 1},
            favorite_flavor=True,
            today="2026-07-25",
        )
        self.assertEqual(0, result["favor_gained"])
        self.assertEqual(0, result["fish_gained"])
        self.assertIn("料理·猫的报恩（烤鱼）", self.store.get_inventory("u1"))
        enjoyed = self.service.consume_saved_dish(
            user_id="u1",
            event_key="eat-saved-1",
            recipe_name="猫的报恩（烤鱼）",
            base_favor=2,
            today="2026-07-26",
        )
        self.assertEqual(60, enjoyed["favor_gained"])
        self.assertEqual(500, enjoyed["fish_gained"])
        self.assertEqual({"高级鱼饵": 2}, enjoyed["items_produced"])
        self.assertTrue(enjoyed["favorite_flavor"])
        self.assertNotIn("料理·猫的报恩（烤鱼）", self.store.get_inventory("u1"))
        self.assertEqual(
            0,
            self.store.connection.execute(
                "SELECT COUNT(*) FROM cooking_saved_dishes WHERE user_id='u1'"
            ).fetchone()[0],
        )

    def test_modifier_is_additive_and_failure_severity_uses_failure_band(self):
        self.assertEqual(
            3.5,
            self.service.reward_multiplier(
                first_discoverer=True, masterpiece=True, favorite_flavor=True
            ),
        )
        self.assertEqual("failure", self.service.classify_roll(0.97, 0.95))
        self.assertEqual("disaster", self.service.classify_roll(0.999, 0.95))

    def test_recipe_energy_curve_and_full_day_page_are_exact(self):
        self.assertEqual(
            [10, 15, 25, 35, 45, 55, 65, 75, 80],
            [
                kitchen_energy_cost(value)
                for value in (0, 16, 40, 70, 100, 140, 180, 220, 250)
            ],
        )
        for index in range(10):
            result = self.service.settle_attempt(
                user_id="u1",
                event_key=f"energy-{index}",
                user_name="测试玩家",
                recipe_name="猫的报恩（烤鱼）",
                ingredients={},
                skill_required=0,
                energy_cost=10,
                outcome="success",
                destination="eat",
                skill_gain=0,
                today="2026-07-25",
            )
        self.assertEqual(DAILY_KITCHEN_ENERGY, result["energy_spent"])
        self.assertEqual(0, result["energy_remaining"])
        self.assertEqual(1, result["daily_completion_page"])
        self.assertEqual(1, self.repo.get_profile("u1")["recipe_pages"])
        with self.assertRaises(CookingLimitReached):
            self.service.settle_attempt(
                user_id="u1",
                event_key="energy-over",
                user_name="测试玩家",
                recipe_name="猫的报恩（烤鱼）",
                ingredients={},
                skill_required=0,
                energy_cost=10,
                outcome="success",
                destination="eat",
                skill_gain=0,
                today="2026-07-25",
            )

    def test_recipe_restoration_uses_lifetime_gate_and_is_account_bound(self):
        self.store.connection.execute(
            "INSERT OR IGNORE INTO cooking_profiles(user_id) VALUES ('u1')"
        )
        self.store.connection.execute(
            "UPDATE cooking_profiles SET recipe_pages=50,"
            "lifetime_reputation=39 WHERE user_id='u1'"
        )
        self.store.connection.commit()
        with self.assertRaises(CookingError):
            self.service.exchange_recipe_book(
                "u1",
                "《家常小炒入门》",
                page_cost=12,
                reputation_required=40,
                recipes=["山珍野菌汤"],
            )
        self.store.connection.execute(
            "UPDATE cooking_profiles SET lifetime_reputation=40 WHERE user_id='u1'"
        )
        self.store.connection.commit()
        result = self.service.exchange_recipe_book(
            "u1",
            "《家常小炒入门》",
            page_cost=12,
            reputation_required=40,
            recipes=["山珍野菌汤"],
        )
        self.assertEqual(38, result["recipe_pages"])
        self.assertNotIn("《家常小炒入门》", self.store.get_inventory("u1"))
        with self.assertRaises(CookingError):
            self.service.exchange_recipe_book(
                "u1",
                "《家常小炒入门》",
                page_cost=12,
                reputation_required=40,
                recipes=["山珍野菌汤"],
            )
        self.assertEqual(38, self.repo.get_profile("u1")["recipe_pages"])

    def test_blind_cooking_unlocks_once_and_spends_energy_atomically(self):
        self.store.replace_inventory("u1", ["新鲜的鱼肉", "鬼火辣椒"])
        result = self.service.settle_blind_cooking(
            user_id="u1",
            event_key="blind-1",
            ingredients={"新鲜的鱼肉": 1, "鬼火辣椒": 1},
            today="2026-07-25",
            energy_cost=15,
            discovered_recipe="炽尾鱼火烧",
        )
        self.assertTrue(result["new_discovery"])
        self.assertEqual(15, result["energy_spent"])
        self.assertIn(
            "炽尾鱼火烧",
            self.store.get_attributes("u1")["unlocked_recipes"],
        )
        self.assertEqual([], self.store.get_inventory("u1"))
        self.store.replace_inventory("u1", ["新鲜的鱼肉", "鬼火辣椒"])
        with self.assertRaises(CookingError):
            self.service.settle_blind_cooking(
                user_id="u1",
                event_key="blind-2",
                ingredients={"新鲜的鱼肉": 1, "鬼火辣椒": 1},
                today="2026-07-25",
                energy_cost=15,
                discovered_recipe="炽尾鱼火烧",
            )
        self.assertEqual(
            ["新鲜的鱼肉", "鬼火辣椒"], self.store.get_inventory("u1")
        )
        self.assertEqual(15, self.repo.get_profile("u1")["daily_energy_spent"])

    def test_group_banquet_requires_three_players_and_grants_24h_buff(self):
        self.store.connection.execute(
            "CREATE TABLE document_records ("
            "table_name TEXT NOT NULL,doc_id INTEGER NOT NULL,data TEXT NOT NULL,"
            "revision INTEGER NOT NULL DEFAULT 0,"
            "updated_at TEXT DEFAULT CURRENT_TIMESTAMP,"
            "PRIMARY KEY(table_name,doc_id))"
        )
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) "
            "VALUES ('groups',1,?)",
            (json.dumps({
                "id": "g1", "active_buffs": [], "investments": {},
            }, ensure_ascii=False),),
        )
        for user_id in ("u2", "u3"):
            self.store.connection.execute(
                "INSERT INTO users(id,inventory,fish_count,favorability,extra_data) "
                "VALUES (?, '[]', 0, 0, '{}')",
                (user_id,),
            )
        dishes = {
            "u1": ("前菜", "清炒水草"),
            "u2": ("主菜", "蜜汁烤肉"),
            "u3": ("甜点", "蜂蜜松饼"),
        }
        for user_id, (_role, recipe_name) in dishes.items():
            self.store.replace_inventory(user_id, [f"料理·{recipe_name}"])
        self.store.connection.commit()

        first = self.service.contribute_group_banquet(
            group_id="g1", week_key="2026-W31", role="前菜",
            user_id="u1", user_name="一号", recipe_name="清炒水草",
        )
        self.assertFalse(first["completed"])
        with self.assertRaises(CookingError):
            self.service.contribute_group_banquet(
                group_id="g1", week_key="2026-W31", role="主菜",
                user_id="u1", user_name="一号", recipe_name="蜜汁烤肉",
            )
        second = self.service.contribute_group_banquet(
            group_id="g1", week_key="2026-W31", role="主菜",
            user_id="u2", user_name="二号", recipe_name="蜜汁烤肉",
        )
        self.assertFalse(second["completed"])
        third = self.service.contribute_group_banquet(
            group_id="g1", week_key="2026-W31", role="甜点",
            user_id="u3", user_name="三号", recipe_name="蜂蜜松饼",
        )
        self.assertTrue(third["completed"])
        self.assertEqual(3, len(third["contributions"]))
        for user_id in dishes:
            profile = self.repo.get_profile(user_id)
            self.assertEqual(55, profile["reputation"])
            self.assertEqual(55, profile["lifetime_reputation"])
            self.assertEqual(5, profile["recipe_pages"])
            self.assertEqual(3, profile["tableware_fragments"])
        group = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records "
            "WHERE table_name='groups' AND doc_id=1"
        ).fetchone()[0])
        feast = next(
            value for value in group["active_buffs"]
            if value["name"] == "一桌灯火"
        )
        self.assertGreater(feast["expires_at"], 0)
        self.assertEqual(0.05, feast["effects"]["cooking_success_bonus"])

    def test_daily_order_can_only_be_completed_once(self):
        order = self.service.daily_orders("2026-07-25")[0]
        first = self.repo.complete_order(
            "u1", order["order_key"], order["reputation"], order["pages"], "2026-07-25"
        )
        self.assertEqual(order["reputation"], first["reputation_gained"])
        with self.assertRaises(DuplicateCookingSettlement):
            self.repo.complete_order(
                "u1", order["order_key"], order["reputation"], order["pages"], "2026-07-25"
            )

    def test_daily_order_and_daily_energy_reset_on_the_next_date(self):
        self.store.replace_inventory(
            "u1", ["新鲜的鱼肉", "新鲜的鱼肉"]
        )
        for index, today in enumerate(("2026-07-25", "2026-07-26"), 1):
            result = self.service.settle_attempt(
                user_id="u1",
                event_key=f"order-cross-day-{index}",
                user_name="测试玩家",
                recipe_name="猫的报恩（烤鱼）",
                ingredients={"新鲜的鱼肉": 1},
                skill_required=0,
                outcome="success",
                destination="order",
                skill_gain=1,
                today=today,
            )
            self.assertGreater(result["pages_gained"], 0)
            self.assertEqual(1, result["daily_cook_count"])
            self.assertEqual(10, result["energy_spent"])
        self.assertEqual([], self.store.get_inventory("u1"))
        profile = self.repo.get_profile("u1")
        self.assertEqual("2026-07-26", profile["daily_cook_date"])
        self.assertEqual(1, profile["daily_cook_count"])
        self.assertEqual(
            2,
            self.store.connection.execute(
                "SELECT COUNT(*) FROM cooking_order_claims WHERE user_id='u1'"
            ).fetchone()[0],
        )

    def test_concurrent_duplicate_order_settles_only_once(self):
        self.store.replace_inventory(
            "u1", ["新鲜的鱼肉", "新鲜的鱼肉"]
        )
        second_store = SQLiteStore(self.db_path)
        second_service = CookingService(CookingRepository(second_store))
        barrier = threading.Barrier(2)
        outcomes = []
        outcome_lock = threading.Lock()
        plan = {
            "user_id": "u1",
            "event_key": "concurrent-order",
            "user_name": "测试玩家",
            "recipe_name": "猫的报恩（烤鱼）",
            "ingredients": {"新鲜的鱼肉": 1},
            "skill_required": 0,
            "outcome": "success",
            "destination": "order",
            "skill_gain": 1,
            "today": "2026-07-25",
        }

        def settle(service):
            barrier.wait()
            try:
                service.settle_attempt(**plan)
                outcome = "settled"
            except DuplicateCookingSettlement:
                outcome = "duplicate"
            with outcome_lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=settle, args=(service,))
            for service in (self.service, second_service)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertCountEqual(["settled", "duplicate"], outcomes)
        self.assertEqual(
            ["新鲜的鱼肉"], self.store.get_inventory("u1")
        )
        self.assertEqual(
            1,
            self.store.connection.execute(
                "SELECT COUNT(*) FROM cooking_order_claims "
                "WHERE user_id='u1' AND completed_date='2026-07-25'"
            ).fetchone()[0],
        )
        second_store.close()

    def test_kitchen_upgrade_and_recipe_page_exchange_are_transactional(self):
        self.store.connection.execute(
            "INSERT OR IGNORE INTO cooking_profiles(user_id) VALUES ('u1')"
        )
        self.store.connection.execute(
            "UPDATE cooking_profiles SET reputation=100,lifetime_reputation=100,"
            "recipe_pages=20,"
            "tableware_fragments=8 WHERE user_id='u1'"
        )
        self.store.connection.commit()
        furniture = self.service.upgrade_furniture("u1")
        self.assertEqual(1, furniture["furniture_tier"])
        self.assertEqual(80, self.repo.pantry_capacity("u1"))
        tableware = self.service.upgrade_tableware("u1")
        self.assertEqual(1, tableware["tableware_tier"])
        exchange = self.service.exchange_recipe_book(
            "u1",
            "《家常小炒入门》",
            page_cost=8,
            reputation_required=40,
            recipes=["山珍野菌汤", "蜜汁烤肉"],
        )
        self.assertEqual(12, exchange["recipe_pages"])
        self.assertNotIn("《家常小炒入门》", self.store.get_inventory("u1"))
        self.assertIn(
            "山珍野菌汤",
            self.store.get_attributes("u1")["unlocked_recipes"],
        )

    def test_milestones_and_recipe_learning_settle_exactly_once(self):
        claimed = self.service.claim_milestones(
            "u1",
            {
                20: {"type": "currency", "value": 1000, "text": "奖励"},
                50: {"type": "item", "value": "不会领取", "text": "未达到"},
            },
        )
        self.assertEqual([20], [item["required_skill"] for item in claimed])
        self.assertEqual(1100, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual([], self.service.claim_milestones(
            "u1", {20: {"type": "currency", "value": 1000, "text": "奖励"}}
        ))

        self.store.replace_inventory(
            "u1", self.store.get_inventory("u1") + ["《家常小炒入门》"]
        )
        learned = self.service.learn_recipe_book(
            "u1", "《家常小炒入门》", ["山珍野菌汤", "蜜汁烤肉"]
        )
        self.assertEqual(["山珍野菌汤", "蜜汁烤肉"], learned["newly_learned"])
        self.assertNotIn("《家常小炒入门》", self.store.get_inventory("u1"))

    def test_weather_tool_is_not_consumed_when_settlement_rolls_back(self):
        self.store.replace_inventory(
            "u1", self.store.get_inventory("u1") + ["油封火绳"]
        )
        with self.assertRaises(InsufficientCookingIngredients):
            self.service.settle_attempt(
                user_id="u1",
                event_key="weather-tool-rollback",
                recipe_name="猫的报恩（烤鱼）",
                ingredients={"新鲜的鱼肉": 2},
                skill_required=0,
                outcome="failure",
                destination="eat",
                today="2026-08-09",
                weather_tool="油封火绳",
            )
        self.assertIn("油封火绳", self.store.get_inventory("u1"))

    def test_windproof_core_breaks_after_four_atomic_attempts(self):
        self.store.replace_inventory(
            "u1", self.store.get_inventory("u1") + ["防风炉心"]
        )
        last_result = None
        for index in range(4):
            last_result = self.service.settle_attempt(
                user_id="u1",
                event_key=f"windproof-core-{index}",
                recipe_name="猫的报恩（烤鱼）",
                ingredients={},
                skill_required=0,
                outcome="failure",
                destination="eat",
                today="2026-08-09",
                weather_tool="防风炉心",
                allow_angel_protection=False,
            )
        self.assertTrue(last_result["weather_tool_broken"])
        self.assertNotIn("防风炉心", self.store.get_inventory("u1"))
        self.assertIn("[损坏的]防风炉心", self.store.get_inventory("u1"))
        self.assertNotIn(
            "防风炉心",
            self.store.get_attributes("u1").get("item_durability", {}),
        )

    def test_oil_rope_has_two_uses_and_leaves_no_fake_broken_item(self):
        self.store.replace_inventory(
            "u1", self.store.get_inventory("u1") + ["油封火绳"]
        )
        first = self.service.settle_attempt(
            user_id="u1", event_key="oil-rope-1",
            recipe_name="猫的报恩（烤鱼）", ingredients={},
            skill_required=0, outcome="failure", destination="eat",
            today="2026-08-09", weather_tool="油封火绳",
            allow_angel_protection=False,
        )
        self.assertEqual(1, first["weather_tool_remaining"])
        self.assertIn("油封火绳", self.store.get_inventory("u1"))
        second = self.service.settle_attempt(
            user_id="u1", event_key="oil-rope-2",
            recipe_name="猫的报恩（烤鱼）", ingredients={},
            skill_required=0, outcome="failure", destination="eat",
            today="2026-08-09", weather_tool="油封火绳",
            allow_angel_protection=False,
        )
        self.assertTrue(second["weather_tool_broken"])
        self.assertNotIn("油封火绳", self.store.get_inventory("u1"))
        self.assertNotIn("[损坏的]油封火绳", self.store.get_inventory("u1"))

    def test_prepared_kitchen_use_is_consumed_in_same_settlement(self):
        self.store.replace_inventory(
            "u1", self.store.get_inventory("u1") + ["油封火绳"]
        )
        self.store.prepare_weather_preparation(
            "u1", target_date="2026-08-09", system_name="厨房",
            option_name="", reserved_item="油封火绳", uses_total=3,
        )
        result = self.service.settle_attempt(
            user_id="u1", event_key="prepared-kitchen-1",
            recipe_name="猫的报恩（烤鱼）", ingredients={},
            skill_required=0, outcome="failure", destination="eat",
            today="2026-08-09", use_weather_preparation=True,
            allow_angel_protection=False,
        )
        self.assertTrue(result["weather_preparation_used"])
        self.assertEqual(2, result["weather_preparation_remaining"])
        plan = self.store.get_weather_preparation("u1")
        self.assertEqual(2, plan["uses_remaining"])
        self.assertEqual(1, plan["activated"])

    def test_weather_preparation_reserve_replace_cancel_and_expiry_are_atomic(self):
        self.store.replace_inventory(
            "u1", self.store.get_inventory("u1") + ["沉线坠"]
        )
        first = self.store.prepare_weather_preparation(
            "u1", target_date="2026-08-10", system_name="钓鱼",
            option_name="近岸", reserved_item="沉线坠", uses_total=10,
        )
        self.assertEqual("近岸", first["option_name"])
        self.assertNotIn("沉线坠", self.store.get_inventory("u1"))

        replaced = self.store.prepare_weather_preparation(
            "u1", target_date="2026-08-10", system_name="钓鱼",
            option_name="深水", reserved_item="沉线坠", uses_total=10,
        )
        self.assertEqual("深水", replaced["option_name"])
        self.assertNotIn("沉线坠", self.store.get_inventory("u1"))

        cancelled = self.store.cancel_weather_preparation("u1")
        self.assertTrue(cancelled["refunded"])
        self.assertEqual(1, self.store.get_inventory("u1").count("沉线坠"))
        self.assertIsNone(self.store.get_weather_preparation("u1"))

        self.store.prepare_weather_preparation(
            "u1", target_date="2026-08-10", system_name="钓鱼",
            option_name="漂流物", reserved_item="沉线坠", uses_total=10,
        )
        expired = self.store.settle_expired_weather_preparation(
            "u1", "2026-08-11"
        )
        self.assertTrue(expired["refunded"])
        self.assertEqual(1, self.store.get_inventory("u1").count("沉线坠"))

    def test_activated_weather_preparation_is_not_refunded(self):
        self.store.replace_inventory(
            "u1", self.store.get_inventory("u1") + ["压土袋"]
        )
        self.store.prepare_weather_preparation(
            "u1", target_date="2026-08-10", system_name="农场",
            option_name="", reserved_item="压土袋", uses_total=1,
        )
        activated = self.store.activate_weather_preparation(
            "u1", target_date="2026-08-10", system_name="农场"
        )
        self.assertEqual(1, activated["activated"])
        expired = self.store.settle_expired_weather_preparation(
            "u1", "2026-08-11"
        )
        self.assertFalse(expired["refunded"])
        self.assertNotIn("压土袋", self.store.get_inventory("u1"))

    def test_weather_order_replaces_one_slot_without_more_orders_or_rewards(self):
        unlocked = list(self.service.ORDER_RECIPES)
        baseline = self.service.daily_orders(
            "2026-08-09", unlocked_recipes=unlocked, user_id="u1"
        )
        outside = next(
            recipe for recipe in unlocked
            if recipe not in {order["recipe_name"] for order in baseline}
        )
        weather_orders = self.service.daily_orders(
            "2026-08-09", unlocked_recipes=unlocked, user_id="u1",
            weather_favored_recipes={outside},
        )
        self.assertEqual(len(baseline), len(weather_orders))
        self.assertEqual(3, len(weather_orders))
        marked = [order for order in weather_orders if order["weather_order"]]
        self.assertEqual([outside], [order["recipe_name"] for order in marked])
        expected = self.service.daily_orders(
            "2026-08-09", unlocked_recipes=[outside], user_id="u1"
        )[0]
        self.assertEqual(expected["reputation"], marked[0]["reputation"])
        self.assertEqual(expected["pages"], marked[0]["pages"])


if __name__ == "__main__":
    unittest.main()
