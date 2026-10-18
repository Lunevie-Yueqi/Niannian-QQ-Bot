import copy
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from common.sqlite_store import ConcurrentBuffUpdate, SQLiteStore
from common.server_state import ServerStateRepository


class UserBuffRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "test.db"
        connection = sqlite3.connect(self.db_path)
        connection.execute("CREATE TABLE users (id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')")
        connection.execute(
            "INSERT INTO users(id, extra_data) VALUES (?, ?)",
            ("u1", json.dumps({"active_buffs": [{"name": "legacy", "uses": 2}], "stamina": 7})),
        )
        connection.execute("UPDATE users SET inventory = ?, fish_count = 12 WHERE id = 'u1'", (json.dumps(["a", "b", "a"]),))
        connection.commit()
        connection.close()
        self.store = SQLiteStore(self.db_path)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def _create_document_table(self):
        self.store.connection.execute(
            "CREATE TABLE document_records ("
            "table_name TEXT NOT NULL, doc_id INTEGER NOT NULL, data TEXT NOT NULL, "
            "revision INTEGER NOT NULL DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP, "
            "updated_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(table_name,doc_id))"
        )
        self.store.connection.commit()

    def test_migration_backfills_legacy_buffs(self):
        self.assertEqual([{"name": "legacy", "uses": 2}], self.store.get_buffs("u1"))

    def test_weather_station_visit_charges_once_and_locks_daily_forecast(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('u2',100)"
        )
        self.store.connection.commit()
        self.store.update_attributes(
            "u1", {"housing": {"type": "树顶木屋", "renovation_level": 1}}
        )
        forecast = {
            "target_date": "2026-08-10",
            "predicted_family": "风势",
            "predicted_intensity": "重",
            "predicted_name": "狂风",
            "family_correct": False,
            "intensity_correct": True,
        }
        first = self.store.observe_weather(
            "u2",
            group_id="g1",
            station_owner_id="u1",
            observed_date="2026-08-09",
            forecast=forecast,
            station_level=1,
            durability_max=12,
            guest_limit=2,
            visitor_cost=5,
            owner_share=3,
        )
        second = self.store.observe_weather(
            "u2",
            group_id="g1",
            station_owner_id="u1",
            observed_date="2026-08-09",
            forecast={**forecast, "predicted_family": "降雨"},
            station_level=1,
            durability_max=12,
            guest_limit=2,
            visitor_cost=5,
            owner_share=3,
        )
        balances = {
            row[0]: int(row[1]) for row in self.store.connection.execute(
                "SELECT id,fish_count FROM users WHERE id IN ('u1','u2')"
            )
        }
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual("风势", second["predicted_family"])
        self.assertEqual({"u1": 15, "u2": 95}, balances)
        housing = self.store.get_attributes("u1")["housing"]
        self.assertEqual(11, housing["weather_station_durability"])

    def test_stale_snapshot_cannot_delete_new_buff(self):
        stale = self.store.get_buffs("u1")
        fresh = self.store.get_buffs("u1")
        fresh.append({"name": "深海赌徒", "uses": 3})
        self.store.replace_buffs("u1", fresh, fresh.revision)

        stale.clear()
        with self.assertRaises(ConcurrentBuffUpdate):
            self.store.replace_buffs("u1", stale, stale.revision)

        self.assertEqual(
            [{"name": "legacy", "uses": 2}, {"name": "深海赌徒", "uses": 3}],
            self.store.get_buffs("u1"),
        )

    def test_atomic_mutation_preserves_unrelated_buff(self):
        def add_gambler(buffs):
            buffs.append({"name": "深海赌徒", "uses": 3})

        self.store.mutate_buffs("u1", add_gambler)

        def consume_legacy(buffs):
            buffs[0]["uses"] -= 1

        result = self.store.mutate_buffs("u1", consume_legacy)
        self.assertEqual(1, result[0]["uses"])
        self.assertEqual("深海赌徒", result[1]["name"])

    def test_inventory_backfill_preserves_duplicates_and_order(self):
        self.assertEqual(["a", "b", "a"], self.store.get_inventory("u1"))
        self.store.replace_inventory("u1", ["b", "a", "b"])
        self.assertEqual(["b", "a", "b"], self.store.get_inventory("u1"))

    def test_durability_update_keeps_legacy_shadow_in_sync(self):
        self.store.connection.execute(
            "ALTER TABLE users ADD COLUMN item_durability TEXT DEFAULT '{}'"
        )
        self.store.connection.execute(
            "UPDATE users SET item_durability=? WHERE id='u1'",
            (json.dumps({"专业钓鱼竿": 40}, ensure_ascii=False),),
        )
        self.store.update_attributes(
            "u1", {"item_durability": {"专业钓鱼竿": 40}}
        )
        known_columns = {
            row[1]
            for row in self.store.connection.execute("PRAGMA table_info(users)")
        }

        self.store.update_player(
            "u1", {"item_durability": {"专业钓鱼竿": 39}}, known_columns
        )

        stored = self.store.connection.execute(
            "SELECT item_durability FROM users WHERE id='u1'"
        ).fetchone()[0]
        self.assertEqual({"专业钓鱼竿": 39}, json.loads(stored))
        self.assertEqual(
            {"专业钓鱼竿": 39},
            self.store.get_attributes("u1")["item_durability"],
        )

    def test_equip_item_replaces_slot_atomically(self):
        self.store.replace_inventory("u1", ["新护符", "材料"])
        self.store.update_attributes(
            "u1", {"nian_equipment": {"charm": "旧护符"}}
        )

        result = self.store.equip_item("u1", "新护符", "charm")

        self.assertEqual("旧护符", result["previous_item"])
        self.assertEqual(["材料", "旧护符"], self.store.get_inventory("u1"))
        self.assertEqual(
            "新护符", self.store.get_attributes("u1")["nian_equipment"]["charm"]
        )

    def test_equip_item_missing_material_rolls_back(self):
        self.store.replace_inventory("u1", ["材料"])
        self.store.update_attributes(
            "u1", {"nian_equipment": {"charm": "旧护符"}}
        )

        with self.assertRaisesRegex(ValueError, "missing"):
            self.store.equip_item("u1", "不存在的护符", "charm")

        self.assertEqual(["材料"], self.store.get_inventory("u1"))
        self.assertEqual(
            "旧护符", self.store.get_attributes("u1")["nian_equipment"]["charm"]
        )

    def test_concurrent_equips_do_not_duplicate_or_lose_items(self):
        self.store.replace_inventory("u1", ["护符甲", "护符乙"])
        self.store.update_attributes(
            "u1", {"nian_equipment": {"charm": "旧护符"}}
        )
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        errors = []

        def equip(store, item_name):
            try:
                barrier.wait()
                store.equip_item("u1", item_name, "charm")
            except Exception as error:
                errors.append(error)

        threads = [
            threading.Thread(target=equip, args=(self.store, "护符甲")),
            threading.Thread(target=equip, args=(second_store, "护符乙")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertEqual([], errors)
        equipped = self.store.get_attributes("u1")["nian_equipment"]["charm"]
        inventory = self.store.get_inventory("u1")
        self.assertIn(equipped, {"护符甲", "护符乙"})
        self.assertCountEqual(
            inventory + [equipped], ["旧护符", "护符甲", "护符乙"]
        )

    def test_progression_expected_state_blocks_duplicate_claim(self):
        state = {"claimed": False}
        self.store.update_attributes("u1", {"feature_state": state})
        self.store.commit_progression_operation(
            "u1",
            {"id", "fish_count", "bank_savings", "inventory", "extra_data"},
            grant_items={"奖励": 1},
            updates={"feature_state": {"claimed": True}},
            expected_attributes={"feature_state": state},
            reason="first_claim",
        )
        with self.assertRaisesRegex(ValueError, "concurrent progression state"):
            self.store.commit_progression_operation(
                "u1",
                {"id", "fish_count", "bank_savings", "inventory", "extra_data"},
                grant_items={"奖励": 1},
                updates={"feature_state": {"claimed": True}},
                expected_attributes={"feature_state": state},
                reason="duplicate_claim",
            )
        self.assertEqual(1, self.store.get_inventory("u1").count("奖励"))

    def test_progression_expected_state_is_atomic_across_connections(self):
        state = {"claimed": False}
        self.store.update_attributes("u1", {"feature_state": state})
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        outcomes = []

        def claim(store):
            try:
                barrier.wait()
                store.commit_progression_operation(
                    "u1",
                    {"id", "fish_count", "bank_savings", "inventory", "extra_data"},
                    grant_items={"并发奖励": 1},
                    updates={"feature_state": {"claimed": True}},
                    expected_attributes={"feature_state": state},
                    reason="concurrent_claim",
                )
                outcomes.append("ok")
            except ValueError as error:
                outcomes.append(str(error))

        threads = [
            threading.Thread(target=claim, args=(self.store,)),
            threading.Thread(target=claim, args=(second_store,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertEqual(1, outcomes.count("ok"))
        self.assertEqual(1, sum(
            "concurrent progression state" in outcome for outcome in outcomes
        ))
        self.assertEqual(1, self.store.get_inventory("u1").count("并发奖励"))

    def _prepare_pet_tables(self):
        repository = ServerStateRepository(self.db_path)
        repository.close()
        self.store.connection.execute(
            "INSERT INTO niannian_pets("
            "item_key,pet_name,species,health,happiness,status"
            ") VALUES ('pet-1','团子','流浪猫',80,70,'living')"
        )
        self.store.connection.commit()

    def test_farm_pet_feed_consumes_food_with_daily_interaction(self):
        self._prepare_pet_tables()
        farm_state = {"pet_feed_reserve": 0}
        self.store.update_attributes("u1", {"farm_state": farm_state})
        self.store.replace_inventory("u1", ["星露萝卜营养口粮"])

        result = self.store.settle_farm_pet_feed(
            "u1",
            pet_name="团子",
            expected_farm_state=farm_state,
            food_item="星露萝卜营养口粮",
            today="2026-07-26",
        )

        self.assertEqual(86, result["health"])
        self.assertEqual(75, result["happiness"])
        self.assertEqual([], self.store.get_inventory("u1"))

    def test_duplicate_farm_pet_feed_rolls_back_food(self):
        self._prepare_pet_tables()
        farm_state = {"pet_feed_reserve": 0}
        self.store.update_attributes("u1", {"farm_state": farm_state})
        self.store.replace_inventory(
            "u1", ["星露萝卜营养口粮", "星露萝卜营养口粮"]
        )
        self.store.settle_farm_pet_feed(
            "u1",
            pet_name="团子",
            expected_farm_state=farm_state,
            food_item="星露萝卜营养口粮",
            today="2026-07-26",
        )

        with self.assertRaisesRegex(ValueError, "already used"):
            self.store.settle_farm_pet_feed(
                "u1",
                pet_name="团子",
                expected_farm_state=farm_state,
                food_item="星露萝卜营养口粮",
                today="2026-07-26",
            )

        self.assertEqual(
            ["星露萝卜营养口粮"], self.store.get_inventory("u1")
        )
        row = self.store.connection.execute(
            "SELECT health,happiness FROM niannian_pets WHERE item_key='pet-1'"
        ).fetchone()
        self.assertEqual((86, 75), tuple(row))

    def test_missing_farm_pet_food_rolls_back_interaction(self):
        self._prepare_pet_tables()
        farm_state = {"pet_feed_reserve": 0}
        self.store.update_attributes("u1", {"farm_state": farm_state})

        with self.assertRaisesRegex(ValueError, "food is missing"):
            self.store.settle_farm_pet_feed(
                "u1",
                pet_name="团子",
                expected_farm_state=farm_state,
                food_item="星露萝卜营养口粮",
                today="2026-07-26",
            )

        count = self.store.connection.execute(
            "SELECT COUNT(*) FROM niannian_pet_interactions"
        ).fetchone()[0]
        self.assertEqual(0, count)

    def test_asset_opening_balance_and_change_are_auditable(self):
        self.store.record_asset_change("u1", "fish_count", 12, 20, "unit_test")
        rows = self.store.connection.execute(
            "SELECT delta, balance_after, reason FROM asset_ledger WHERE user_id = 'u1' ORDER BY entry_id"
        ).fetchall()
        self.assertEqual((12, 12, "opening_balance"), tuple(rows[0]))
        self.assertEqual((8, 20, "unit_test"), tuple(rows[1]))

    def test_extra_data_is_split_and_updated_per_attribute(self):
        attributes = self.store.get_attributes("u1")
        self.assertEqual(7, attributes["stamina"])
        self.assertEqual(
            {"以太观景窗", "织梦留声瓶", "审计纸鹤屏风", "漂流贝壳灯"},
            set(attributes["home_furniture_recipes"]),
        )
        self.store.update_attributes("u1", {"stamina": 6, "new_flag": True})
        attributes = self.store.get_attributes("u1")
        self.assertEqual(6, attributes["stamina"])
        self.assertTrue(attributes["new_flag"])
        self.assertEqual(
            {"以太观景窗", "织梦留声瓶", "审计纸鹤屏风", "漂流贝壳灯"},
            set(attributes["home_furniture_recipes"]),
        )

    def test_player_update_commits_all_facets_in_one_transaction(self):
        buffs = self.store.get_buffs("u1")
        buffs.append({"name": "new"})
        self.store.update_player(
            "u1",
            {"fish_count": 20, "inventory": ["x", "x"], "active_buffs": buffs, "stamina": 3},
            {"id", "fish_count", "bank_savings", "inventory", "extra_data"},
        )
        self.assertEqual(20, self.store.connection.execute("SELECT fish_count FROM users WHERE id='u1'").fetchone()[0])
        self.assertEqual(["x", "x"], self.store.get_inventory("u1"))
        self.assertEqual(3, self.store.get_attributes("u1")["stamina"])

    def test_stale_buff_rolls_back_other_assets(self):
        stale = self.store.get_buffs("u1")
        fresh = self.store.get_buffs("u1")
        fresh.append({"name": "new"})
        self.store.replace_buffs("u1", fresh, fresh.revision)
        with self.assertRaises(ConcurrentBuffUpdate):
            self.store.update_player(
                "u1", {"fish_count": 999, "active_buffs": stale},
                {"id", "fish_count", "bank_savings", "inventory", "extra_data"},
            )
        self.assertEqual(12, self.store.connection.execute("SELECT fish_count FROM users WHERE id='u1'").fetchone()[0])

    def test_transfer_commits_players_vault_and_ledgers_together(self):
        self.store.connection.execute("INSERT INTO users(id, fish_count) VALUES ('u2', 5)")
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core', ?) ",
            (json.dumps({"niannian_piggy_bank": 10, "niannian_piggy_bank_sources": {}}),),
        )
        self.store.connection.commit()
        self.store.transfer_fish("u1", "u2", 10, 8, {"daily_transfers": {"count": 1}}, 1)
        balances = self.store.connection.execute(
            "SELECT id,fish_count FROM users WHERE id IN ('u1','u2') ORDER BY id"
        ).fetchall()
        self.assertEqual([("u1", 2), ("u2", 13)], [tuple(row) for row in balances])
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(11, vault["niannian_piggy_bank"])
        self.assertEqual(1, vault["niannian_piggy_bank_sources"]["转账手续费"])

    def test_failed_transfer_changes_nothing(self):
        before = self.store.connection.execute("SELECT fish_count FROM users WHERE id='u1'").fetchone()[0]
        with self.assertRaises(ValueError):
            self.store.transfer_fish("u1", "u2", 999, 999, {}, 5)
        self.assertEqual(before, self.store.connection.execute("SELECT fish_count FROM users WHERE id='u1'").fetchone()[0])
        self.assertIsNone(self.store.connection.execute("SELECT 1 FROM users WHERE id='u2'").fetchone())

    def test_inventory_interaction_moves_items_and_penalty_atomically(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('target',5)"
        )
        self.store.replace_inventory('u1', ['tool'])
        self.store.replace_inventory('target', ['guard', 'loot'])
        result = self.store.settle_inventory_interaction(
            'u1', 'target', attacker_consume=['tool'], target_consume=['guard'],
            stolen_item='loot', attacker_grants=['bonus'], fish_penalty=4,
            attacker_attributes={'last_skill_time': 123.0}, reason='unit_theft',
        )
        self.assertEqual(['loot', 'bonus'], self.store.get_inventory('u1'))
        self.assertEqual([], self.store.get_inventory('target'))
        self.assertEqual(8, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(4, result['actual_penalty'])
        self.assertEqual(123.0, self.store.get_attributes('u1')['last_skill_time'])

    def test_inventory_interaction_rolls_back_both_players_on_failure(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('target',5)"
        )
        self.store.replace_inventory('u1', ['tool'])
        self.store.replace_inventory('target', ['loot'])
        self.store.connection.execute(
            "CREATE TRIGGER fail_target_inventory BEFORE DELETE ON user_inventory "
            "WHEN OLD.user_id='target' BEGIN SELECT RAISE(ABORT,'target failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_inventory_interaction(
                'u1', 'target', attacker_consume=['tool'], stolen_item='loot',
                fish_penalty=4, attacker_attributes={'last_skill_time': 123.0},
            )
        self.assertEqual(['tool'], self.store.get_inventory('u1'))
        self.assertEqual(['loot'], self.store.get_inventory('target'))
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertNotIn('last_skill_time', self.store.get_attributes('u1'))

    def test_npc_raid_commits_player_alert_and_vault_together(self):
        self._create_document_table()
        self.store.replace_inventory('u1', ['tool'])
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                'id': 'npc_alert_levels', 'last_update': 1000.0,
                'alerts': {'npc': 0.2},
            }),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({'niannian_piggy_bank': 20,
                         'niannian_piggy_bank_sources': {}}),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({'mysterious_trader': {
                'is_active': True, 'grudges': [],
                'sells': {'rare': {'stock': 1}},
            }}),),
        )
        self.store.connection.commit()
        result = self.store.settle_npc_raid(
            'u1', 'npc', cost=5, consume_items=['tool'], grant_items=['loot'],
            reward=10, penalty=4, wanted_level=35, bank_frozen_until=1234.0,
            favorability_delta=-50, alert_delta=0.1, vault_bailout_cap=5,
            now=1000.0, record_trader_grudge=True,
        )
        self.assertEqual(13, result['balance_after'])
        self.assertEqual(4, result['actual_penalty'])
        self.assertEqual(5, result['actual_vault_loss'])
        self.assertEqual(['loot'], self.store.get_inventory('u1'))
        attrs = self.store.get_attributes('u1')
        self.assertEqual(35, attrs['wanted_level'])
        self.assertEqual(1234.0, attrs['bank_frozen_until'])
        alert = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='server_stats'"
        ).fetchone()[0])
        self.assertAlmostEqual(0.3, alert['alerts']['npc'])
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(15, vault['niannian_piggy_bank'])
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertEqual(['u1'], runtime['mysterious_trader']['grudges'])
        self.assertEqual(1, runtime['mysterious_trader']['sells']['rare']['stock'])

    def test_npc_raid_rolls_back_every_domain_on_failure(self):
        self._create_document_table()
        self.store.replace_inventory('u1', ['tool'])
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                'id': 'npc_alert_levels', 'last_update': 1000.0,
                'alerts': {'npc': 0.2},
            }),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({'niannian_piggy_bank': 20,
                         'niannian_piggy_bank_sources': {}}),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER fail_vault_ledger BEFORE INSERT ON vault_ledger "
            "BEGIN SELECT RAISE(ABORT,'vault failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_npc_raid(
                'u1', 'npc', cost=5, consume_items=['tool'], reward=10,
                wanted_level=35, alert_delta=0.1, vault_bailout_cap=5,
                now=1000.0,
            )
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(['tool'], self.store.get_inventory('u1'))
        self.assertNotIn('wanted_level', self.store.get_attributes('u1'))
        alert = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='server_stats'"
        ).fetchone()[0])
        self.assertEqual(0.2, alert['alerts']['npc'])
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(20, vault['niannian_piggy_bank'])

    def test_runtime_stock_trade_prevents_overselling(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('u2',12)"
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({
                'mysterious_trader': {
                    'is_active': True,
                    'sells': {'rare': {'stock': 1, 'sales_count': 0}}
                }
            }),),
        )
        self.store.connection.commit()
        self.store.settle_runtime_stock_trade(
            'u1', 'mysterious_trader', 'sells', 'rare', stock_quantity=1,
            fish_delta=-5, grant_items=['rare'], sales_count_delta=1,
        )
        with self.assertRaises(ValueError):
            self.store.settle_runtime_stock_trade(
                'u2', 'mysterious_trader', 'sells', 'rare', stock_quantity=1,
                fish_delta=-5, grant_items=['rare'], sales_count_delta=1,
            )
        self.assertEqual(['a', 'b', 'a', 'rare'], self.store.get_inventory('u1'))
        self.assertEqual([], self.store.get_inventory('u2'))
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertEqual(0, runtime['mysterious_trader']['sells']['rare']['stock'])
        self.assertEqual(1, runtime['mysterious_trader']['sells']['rare']['sales_count'])

    def test_runtime_stock_trade_rolls_back_stock_when_player_write_fails(self):
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({
                'mysterious_trader': {
                    'is_active': True, 'sells': {'rare': {'stock': 1}}
                }
            }),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER fail_trade_inventory BEFORE DELETE ON user_inventory "
            "WHEN OLD.user_id='u1' BEGIN SELECT RAISE(ABORT,'trade failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_runtime_stock_trade(
                'u1', 'mysterious_trader', 'sells', 'rare', stock_quantity=1,
                fish_delta=-5, grant_items=['rare'],
            )
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertEqual(1, runtime['mysterious_trader']['sells']['rare']['stock'])

    def test_gardening_operation_claims_first_reward_once(self):
        self._create_document_table()
        self.store.replace_inventory('u1', ['catalyst'])
        result = self.store.commit_gardening_operation(
            'u1', {'item_name': 'fish', 'mutation_mod': 100.0},
            consume_items=['catalyst'], fish_delta=0, shard_delta=2,
            first_event='catalyst_first', first_reward_fish=888,
        )
        self.assertTrue(result['first_claimed'])
        self.assertEqual(900, result['fish_count'])
        self.assertEqual(2, result['gacha_shards'])
        self.store.replace_inventory('u1', ['catalyst'])
        second = self.store.commit_gardening_operation(
            'u1', {'item_name': 'fish', 'mutation_mod': 100.0},
            consume_items=['catalyst'], first_event='catalyst_first',
            first_reward_fish=888,
        )
        self.assertFalse(second['first_claimed'])
        self.assertEqual(900, second['fish_count'])

    def test_gardening_operation_rolls_back_first_reward_on_failure(self):
        self._create_document_table()
        self.store.replace_inventory('u1', ['catalyst'])
        self.store.connection.execute(
            "CREATE TRIGGER fail_gardening BEFORE UPDATE OF flower_pot ON users "
            "BEGIN SELECT RAISE(ABORT,'gardening failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.commit_gardening_operation(
                'u1', {'item_name': 'fish'}, consume_items=['catalyst'],
                first_event='catalyst_first', first_reward_fish=888,
            )
        self.assertEqual(['catalyst'], self.store.get_inventory('u1'))
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(0, self.store.connection.execute(
            "SELECT COUNT(*) FROM document_records WHERE table_name='gardening_firsts'"
        ).fetchone()[0])

    def test_lottery_punishment_settles_soul_linked_players_together(self):
        self.store.connection.execute(
            "UPDATE users SET fish_count=10,bank_savings=? WHERE id='u1'",
            (json.dumps({'balance': 20, 'interest': 3}),),
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,bank_savings) VALUES ('linked',30,?)",
            (json.dumps({'balance': 40}),),
        )
        self.store.update_attributes('u1', {
            'soul_linked_to': 'linked', 'soul_link_expire_time': 2000.0,
            'lottery_timestamps': [1.0, 2.0],
        })
        result = self.store.settle_lottery_punishment(
            'u1', now=1000.0, penalty_rate=1.0, minimum_penalty=150,
            ban_seconds=1800,
        )
        self.assertEqual(100, result['actual_total'])
        self.assertEqual(10, result['user_pocket'])
        self.assertEqual(20, result['user_bank'])
        self.assertEqual(30, result['linked_pocket'])
        self.assertEqual(40, result['linked_bank'])
        self.assertEqual(0, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        linked_bank = json.loads(self.store.connection.execute(
            "SELECT bank_savings FROM users WHERE id='linked'"
        ).fetchone()[0])
        self.assertEqual(0, linked_bank['balance'])
        self.assertEqual([], self.store.get_attributes('u1')['lottery_timestamps'])

    def test_lottery_punishment_rolls_back_first_player_on_linked_failure(self):
        self.store.connection.execute(
            "UPDATE users SET fish_count=10,bank_savings=? WHERE id='u1'",
            (json.dumps({'balance': 20}),),
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,bank_savings) VALUES ('linked',30,?)",
            (json.dumps({'balance': 40}),),
        )
        self.store.update_attributes('u1', {
            'soul_linked_to': 'linked', 'soul_link_expire_time': 2000.0,
        })
        self.store.connection.execute(
            "CREATE TRIGGER fail_linked_lottery BEFORE UPDATE ON users "
            "WHEN OLD.id='linked' BEGIN SELECT RAISE(ABORT,'linked failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_lottery_punishment(
                'u1', now=1000.0, penalty_rate=1.0, minimum_penalty=150,
                ban_seconds=1800,
            )
        row = self.store.connection.execute(
            "SELECT fish_count,bank_savings FROM users WHERE id='u1'"
        ).fetchone()
        self.assertEqual(10, row[0])
        self.assertEqual(20, json.loads(row[1])['balance'])
        self.assertNotIn('lottery_ban_until', self.store.get_attributes('u1'))

    def test_yami_cleanup_removes_duplicates_and_grants_compensation_atomically(self):
        self.store.connection.execute("INSERT INTO users(id) VALUES ('u2')")
        self.store.replace_inventory('u1', ['unique', 'unique', 'normal'])
        self.store.replace_inventory('u2', ['unique', 'normal'])
        result = self.store.settle_yami_cleanup(
            ['u1', 'u2'], unique_items={'unique'}, compensation_item='cookie',
            compensation_counts={'u1': 3, 'u2': 4}, key_item='key',
            lucky_user_id='u1',
        )
        self.assertEqual({'unique': 1}, result['removed']['u1'])
        self.assertEqual(['unique', 'normal', 'cookie', 'cookie', 'cookie', 'key'],
                         self.store.get_inventory('u1'))
        self.assertEqual(['unique', 'normal'], self.store.get_inventory('u2'))
        self.assertTrue(result['key_granted'])

    def test_yami_cleanup_rolls_back_every_player_on_failure(self):
        self.store.connection.execute("INSERT INTO users(id) VALUES ('u2')")
        self.store.replace_inventory('u1', ['unique', 'unique'])
        self.store.replace_inventory('u2', ['unique', 'unique'])
        self.store.connection.execute(
            "CREATE TRIGGER fail_yami_second BEFORE DELETE ON user_inventory "
            "WHEN OLD.user_id='u2' BEGIN SELECT RAISE(ABORT,'second player failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_yami_cleanup(
                ['u1', 'u2'], unique_items={'unique'}, compensation_item='cookie',
                compensation_counts={'u1': 3, 'u2': 3}, key_item='key',
                lucky_user_id='u1',
            )
        self.assertEqual(['unique', 'unique'], self.store.get_inventory('u1'))
        self.assertEqual(['unique', 'unique'], self.store.get_inventory('u2'))

    def test_duel_settlement_commits_both_players_and_charm_together(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('winner',10,3)"
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('loser',20)"
        )
        self.store.connection.execute(
            "INSERT INTO user_inventory(user_id,position,item_name) VALUES ('loser',0,'决斗幸运符')"
        )
        self.store.connection.commit()
        result = self.store.settle_duel(
            'winner', 'loser', 7, count_win=True,
            consume_lucky_charm=True, charm_protected=False,
        )
        self.assertEqual(17, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='winner'"
        ).fetchone()[0])
        self.assertEqual(13, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='loser'"
        ).fetchone()[0])
        self.assertEqual([], self.store.get_inventory('loser'))
        self.assertEqual(5, self.store.connection.execute(
            "SELECT favorability FROM users WHERE id='winner'"
        ).fetchone()[0])
        self.assertEqual(1, result['duel_wins'])
        self.assertEqual(1, result['weekly_duel_wins'])

    def test_duel_settlement_rolls_back_everything_on_failure(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('winner',10,3)"
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('loser',20)"
        )
        self.store.connection.execute(
            "INSERT INTO user_inventory(user_id,position,item_name) VALUES ('loser',0,'决斗幸运符')"
        )
        self.store.connection.execute(
            "CREATE TRIGGER fail_duel_attribute BEFORE INSERT ON user_attributes "
            "WHEN NEW.user_id='winner' BEGIN SELECT RAISE(ABORT,'duel failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_duel(
                'winner', 'loser', 7, count_win=True,
                consume_lucky_charm=True, charm_protected=False,
            )
        self.assertEqual(10, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='winner'"
        ).fetchone()[0])
        self.assertEqual(20, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='loser'"
        ).fetchone()[0])
        self.assertEqual(['决斗幸运符'], self.store.get_inventory('loser'))

    def test_revenge_settlement_pays_attacker_and_consumes_opportunity_once(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('avenger',10,4)"
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('target',200)"
        )
        self.store.connection.commit()
        self.store.update_attributes('avenger', {
            'revenge_target': {'id': 'target', 'expires_at': 1000.0}
        })
        result = self.store.settle_revenge(
            'avenger', 'target', 100.0, stolen_amount=60,
            kept_amount=54, minimum_reserve=50,
        )
        self.assertEqual('settled', result['status'])
        self.assertEqual(64, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='avenger'"
        ).fetchone()[0])
        self.assertEqual(140, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='target'"
        ).fetchone()[0])
        self.assertEqual(5, self.store.connection.execute(
            "SELECT favorability FROM users WHERE id='avenger'"
        ).fetchone()[0])
        self.assertIsNone(self.store.get_attributes('avenger')['revenge_target'])
        with self.assertRaises(ValueError):
            self.store.settle_revenge(
                'avenger', 'target', 100.0, stolen_amount=1,
                kept_amount=1, minimum_reserve=50,
            )

    def test_revenge_failure_only_consumes_current_matching_opportunity(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('avenger',10)"
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('target',200)"
        )
        self.store.connection.commit()
        self.store.update_attributes('avenger', {
            'revenge_target': {'id': 'target', 'expires_at': 1000.0}
        })
        result = self.store.settle_revenge(
            'avenger', 'target', 100.0, stolen_amount=0,
            kept_amount=0, minimum_reserve=50,
        )
        self.assertEqual('failed', result['status'])
        self.assertEqual(10, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='avenger'"
        ).fetchone()[0])
        self.assertEqual(200, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='target'"
        ).fetchone()[0])

    def test_bank_rob_success_commits_cost_transfer_and_protection_together(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,bank_savings) VALUES ('robber',1000,?)",
            (json.dumps({'balance': 100}),),
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,bank_savings) VALUES ('banker',5,?)",
            (json.dumps({'balance': 30000}),),
        )
        self.store.connection.commit()
        result = self.store.settle_bank_rob(
            'robber', 'banker', 1000.0, success=True, forced=False,
            action_cost=450, stolen_amount=3000, kept_amount=2100,
            attacker_cooldown=100, victim_min_bank=20000,
            success_protection=500, failure_protection=100,
            failure_freeze_seconds=200,
        )
        self.assertEqual('success', result['status'])
        self.assertEqual(2650, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='robber'"
        ).fetchone()[0])
        banker = json.loads(self.store.connection.execute(
            "SELECT bank_savings FROM users WHERE id='banker'"
        ).fetchone()[0])
        self.assertEqual(27000, banker['balance'])
        attrs = self.store.get_attributes('banker')
        self.assertEqual(1500.0, attrs['under_protection_until'])

    def test_forced_bank_rob_consumes_matching_contract_and_cannot_fail(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,bank_savings) VALUES ('robber',10,?)",
            (json.dumps({'balance': 0}),),
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,bank_savings) VALUES ('banker',5,?)",
            (json.dumps({'balance': 30000}),),
        )
        self.store.connection.commit()
        buffs = self.store.get_buffs('robber')
        buffs.append({'effect_id': 'guaranteed_bank_rob', 'target_id': 'banker', 'expires_at': 2000.0})
        self.store.replace_buffs('robber', buffs, buffs.revision)
        result = self.store.settle_bank_rob(
            'robber', 'banker', 1000.0, success=True, forced=True,
            action_cost=0, stolen_amount=3000, kept_amount=3000,
            attacker_cooldown=100, victim_min_bank=20000,
            success_protection=500, failure_protection=100,
            failure_freeze_seconds=200,
        )
        self.assertEqual('success', result['status'])
        self.assertEqual([], self.store.get_buffs('robber'))
        self.assertEqual(3010, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='robber'"
        ).fetchone()[0])
        with self.assertRaises(ValueError):
            self.store.settle_bank_rob(
                'robber', 'banker', 1001.0, success=False, forced=True,
                action_cost=0, stolen_amount=0, kept_amount=0,
                attacker_cooldown=100, victim_min_bank=20000,
                success_protection=500, failure_protection=100,
                failure_freeze_seconds=200,
            )

    def test_bank_rob_failure_commits_penalty_and_both_states_together(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,bank_savings) VALUES ('robber',1000,?)",
            (json.dumps({'balance': 1000}),),
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,bank_savings) VALUES ('banker',5,?)",
            (json.dumps({'balance': 30000}),),
        )
        self.store.connection.commit()
        result = self.store.settle_bank_rob(
            'robber', 'banker', 1000.0, success=False, forced=False,
            action_cost=450, stolen_amount=0, kept_amount=0,
            attacker_cooldown=100, victim_min_bank=20000,
            success_protection=500, failure_protection=100,
            failure_freeze_seconds=200,
        )
        # 扣费后剩 550；惩罚为口袋的 20% 加银行的 10%，共 210。
        self.assertEqual(340, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='robber'"
        ).fetchone()[0])
        attrs = self.store.get_attributes('robber')
        self.assertEqual(1200.0, attrs['bank_frozen_until'])
        self.assertEqual(1100.0, self.store.get_attributes('banker')['under_protection_until'])
        self.assertEqual(210, result['penalty_total'])

    def test_pocket_raid_success_commits_both_players_buffs_and_bounty(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('raider',100,10)"
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('victim',1000,20)"
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({'wanted_list': {'victim': {'bounty': 30, 'reason': 'test'}}}),),
        )
        self.store.connection.commit()
        buffs = self.store.get_buffs('raider')
        buffs.append({'name': '猫咪的隐身斗篷'})
        self.store.replace_buffs('raider', buffs, buffs.revision)
        self.store.update_attributes('raider', {
            'scout_buff': {'target_id': 'victim', 'expires_at': 2000.0, 'bonus': .1}
        })
        result = self.store.settle_pocket_raid(
            'raider', 'victim', 1000.0, outcome='success', info_fee=50,
            stolen_amount=100, kept_amount=70, minimum_reserve=50,
            attacker_cooldown=100, victim_cooldown=200,
            cloak_used=True, scout_used=True,
        )
        self.assertEqual(30, result['bounty_reward'])
        self.assertEqual(150, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='raider'"
        ).fetchone()[0])
        self.assertEqual(900, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='victim'"
        ).fetchone()[0])
        self.assertEqual([], self.store.get_buffs('raider'))
        self.assertIsNone(self.store.get_attributes('raider')['scout_buff'])
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertNotIn('victim', runtime['wanted_list'])

    def test_pocket_raid_failure_commits_items_penalty_and_compensation(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('raider',100,10)"
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('victim',1000,20)"
        )
        self.store.connection.executemany(
            "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
            [('raider', 0, '替身玩偶'), ('victim', 0, '老鼠夹子')],
        )
        self.store.connection.commit()
        result = self.store.settle_pocket_raid(
            'raider', 'victim', 1000.0, outcome='standard_failure', info_fee=50,
            stolen_amount=0, kept_amount=0, minimum_reserve=50,
            attacker_cooldown=100, victim_cooldown=200,
            trap_triggered=True, scapegoat_triggered=True,
        )
        self.assertEqual(0, result['penalty_loss'])
        self.assertEqual(50, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='raider'"
        ).fetchone()[0])
        self.assertEqual(1025, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='victim'"
        ).fetchone()[0])
        self.assertEqual([], self.store.get_inventory('raider'))
        self.assertEqual([], self.store.get_inventory('victim'))

    def test_pocket_raid_failure_rolls_back_all_participants(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('raider',100,10)"
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('victim',1000,20)"
        )
        self.store.connection.execute(
            "CREATE TRIGGER fail_raid_attr BEFORE INSERT ON user_attributes "
            "WHEN NEW.user_id='victim' BEGIN SELECT RAISE(ABORT,'raid failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_pocket_raid(
                'raider', 'victim', 1000.0, outcome='success', info_fee=50,
                stolen_amount=100, kept_amount=70, minimum_reserve=50,
                attacker_cooldown=100, victim_cooldown=200,
            )
        self.assertEqual(100, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='raider'"
        ).fetchone()[0])
        self.assertEqual(1000, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='victim'"
        ).fetchone()[0])

    def test_scout_payment_and_buff_commit_together(self):
        result = self.store.commit_scout(
            'u1', 10, {'target_id': 'u2', 'expires_at': 10.0, 'bonus': .1}
        )
        self.assertEqual(2, result['balance_after'])
        self.assertEqual('u2', self.store.get_attributes('u1')['scout_buff']['target_id'])
        self.store.connection.execute(
            "CREATE TRIGGER fail_scout BEFORE INSERT ON user_attributes "
            "WHEN NEW.attribute_key='scout_buff' BEGIN SELECT RAISE(ABORT,'scout failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.commit_scout(
                'u1', 1, {'target_id': 'u3', 'expires_at': 20.0, 'bonus': .1}
            )
        self.assertEqual(2, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_photograph_consumes_film_collects_photo_and_rewards_once(self):
        self.store.replace_inventory('u1', ['老式相机', '一卷胶卷', '一卷胶卷'])
        self.store.update_attributes('u1', {'collected_photos': ['a.jpg']})
        result = self.store.commit_photograph(
            'u1', 'b.jpg', total_photo_count=2, completion_reward=10000
        )
        self.assertTrue(result['is_new_photo'])
        self.assertEqual(10000, result['reward'])
        self.assertEqual(['老式相机', '一卷胶卷'], self.store.get_inventory('u1'))
        self.assertEqual(10012, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        duplicate = self.store.commit_photograph(
            'u1', 'b.jpg', total_photo_count=2, completion_reward=10000
        )
        self.assertFalse(duplicate['is_new_photo'])
        self.assertEqual(0, duplicate['reward'])
        self.assertEqual(10012, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_photograph_failure_still_consumes_exactly_one_film(self):
        self.store.replace_inventory('u1', ['老式相机', '一卷胶卷'])
        result = self.store.commit_photograph(
            'u1', None, total_photo_count=2, completion_reward=10000
        )
        self.assertEqual('failed', result['status'])
        self.assertEqual(['老式相机'], self.store.get_inventory('u1'))

    def test_guardian_rune_contributions_do_not_lose_cross_player_charge(self):
        self._create_document_table()
        rune_state = {
            'id': 'guardian_runes',
            'runes': {'警示': {'level': 0, 'charge': 0}},
        }
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps(rune_state, ensure_ascii=False),),
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('u2',5)"
        )
        self.store.connection.commit()
        outcomes = []
        def contribute(user_id, amount):
            outcomes.append(self.store.contribute_guardian_rune(
                user_id, '警示', amount, [10, 20]
            ))
        threads = [
            threading.Thread(target=contribute, args=('u1', 5)),
            threading.Thread(target=contribute, args=('u2', 5)),
        ]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        saved = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='server_stats' AND doc_id=1"
        ).fetchone()[0])
        self.assertEqual(1, saved['runes']['警示']['level'])
        self.assertEqual(0, saved['runes']['警示']['charge'])
        self.assertEqual([False, True], sorted(x['level_up'] for x in outcomes))
        self.assertEqual(7, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(0, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u2'"
        ).fetchone()[0])

    def test_runtime_item_effect_consumes_item_and_changes_state_together(self):
        self.store.replace_inventory('u1', ['豪华封口小鱼干'])
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({'is_muted': False}),),
        )
        self.store.connection.commit()
        self.store.consume_item_and_update_runtime(
            'u1', '豪华封口小鱼干', {'is_muted': True, 'mute_end_time': 10.0},
            expected={'is_muted': False},
        )
        self.assertEqual([], self.store.get_inventory('u1'))
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertTrue(runtime['is_muted'])

    def test_wake_up_breaks_forget_me_not_only_when_break_roll_hits(self):
        self.store.replace_inventory('u1', ['一枚勿忘我', '普通物品'])
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({'is_sleeping': True, 'sleep_end_time': 123.0}),),
        )
        self.store.connection.commit()

        kept = self.store.settle_wake_up('u1', '一枚勿忘我', break_item=False)
        self.assertFalse(kept['item_broken'])
        self.assertEqual(['一枚勿忘我', '普通物品'], self.store.get_inventory('u1'))
        self.assertFalse(kept['runtime']['is_sleeping'])
        self.assertIsNone(kept['runtime']['sleep_end_time'])

        self.store.connection.execute(
            "UPDATE server_stats SET data=? WHERE id='bot_runtime_state'",
            (json.dumps({'is_sleeping': True, 'sleep_end_time': 456.0}),),
        )
        self.store.connection.commit()
        broken = self.store.settle_wake_up('u1', '一枚勿忘我', break_item=True)
        self.assertTrue(broken['item_broken'])
        self.assertEqual(['普通物品'], self.store.get_inventory('u1'))
        ledger = self.store.connection.execute(
            "SELECT delta,reason FROM asset_ledger "
            "WHERE user_id='u1' AND asset_type='inventory:一枚勿忘我' "
            "ORDER BY entry_id DESC LIMIT 1"
        ).fetchone()
        self.assertEqual((-1, 'wake_up_item_broken'), tuple(ledger))

    def test_stale_second_wake_cannot_break_an_item_after_first_wake(self):
        self.store.replace_inventory('u1', ['一枚勿忘我', '一枚勿忘我'])
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({'is_sleeping': True, 'sleep_end_time': 123.0}),),
        )
        self.store.connection.commit()

        self.store.settle_wake_up('u1', '一枚勿忘我', break_item=False)
        with self.assertRaisesRegex(ValueError, 'already awake'):
            self.store.settle_wake_up('u1', '一枚勿忘我', break_item=True)

        self.assertEqual(['一枚勿忘我', '一枚勿忘我'], self.store.get_inventory('u1'))

    def test_vault_defense_start_and_trigger_item_are_atomic(self):
        self.store.replace_inventory('u1', ['破碎誓约之戒'])
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({'vault_defense_active': False}),),
        )
        self.store.connection.commit()
        self.assertTrue(self.store.start_vault_defense(
            {'vault_defense_active': True, 'vault_target_defense': 123},
            user_id='u1', trigger_item='破碎誓约之戒',
        ))
        self.assertEqual([], self.store.get_inventory('u1'))
        self.store.replace_inventory('u1', ['破碎誓约之戒'])
        self.assertFalse(self.store.start_vault_defense(
            {'vault_defense_active': True, 'vault_target_defense': 456},
            user_id='u1', trigger_item='破碎誓约之戒',
        ))
        self.assertEqual(['破碎誓约之戒'], self.store.get_inventory('u1'))

    def test_planting_claims_first_discovery_and_plants_in_one_transaction(self):
        self._create_document_table()
        self.store.replace_inventory('u1', ['破靴子'])
        result = self.store.plant_item(
            'u1', '破靴子', {'item_name': '破靴子', 'plant_time': 1.0},
            {'reward_fish': 1000},
        )
        self.assertTrue(result['first_discovery'])
        self.assertEqual([], self.store.get_inventory('u1'))
        self.assertEqual(1012, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        pot = json.loads(self.store.connection.execute(
            "SELECT flower_pot FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual('破靴子', pot['item_name'])
        first = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='gardening_firsts'"
        ).fetchone()[0])
        self.assertEqual('u1', first['user_id'])

    def test_planting_rolls_back_first_claim_when_player_write_fails(self):
        self._create_document_table()
        self.store.replace_inventory('u1', ['破靴子'])
        self.store.connection.execute(
            "CREATE TRIGGER fail_plant BEFORE UPDATE OF flower_pot ON users "
            "BEGIN SELECT RAISE(ABORT,'plant failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.plant_item(
                'u1', '破靴子', {'item_name': '破靴子', 'plant_time': 1.0},
                {'reward_fish': 1000},
            )
        self.assertEqual(['破靴子'], self.store.get_inventory('u1'))
        self.assertEqual(0, self.store.connection.execute(
            "SELECT COUNT(*) FROM document_records WHERE table_name='gardening_firsts'"
        ).fetchone()[0])

    def test_market_listing_escrows_assets_and_cannot_sell_twice(self):
        self._create_document_table()
        self.store.connection.execute("INSERT INTO users(id,fish_count) VALUES ('seller',100)")
        self.store.connection.execute("INSERT INTO users(id,fish_count) VALUES ('buyer1',100)")
        self.store.connection.execute("INSERT INTO users(id,fish_count) VALUES ('buyer2',100)")
        self.store.connection.executemany(
            "INSERT INTO user_inventory(user_id,position,item_name) VALUES ('seller',?,?)",
            [(0, "星尘"), (1, "星尘")],
        )
        self.store.connection.commit()
        listing = {
            "seller_id": "seller", "item_name": "星尘", "quantity": 2,
            "price": 20, "status": "active", "bargain_info": None,
        }
        listing_id = self.store.create_market_listing("seller", "星尘", 2, 10, 6, listing)
        self.assertEqual([], self.store.get_inventory("seller"))
        self.assertEqual(90, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='seller'"
        ).fetchone()[0])
        result = self.store.purchase_market_listing("buyer1", listing_id, 0.1)
        self.assertEqual(40, result["total_price"])
        with self.assertRaises(ValueError):
            self.store.purchase_market_listing("buyer2", listing_id, 0.1)
        self.assertEqual(["星尘", "星尘"], self.store.get_inventory("buyer1"))
        self.assertEqual([], self.store.get_inventory("buyer2"))

    def test_failed_market_listing_rolls_back_escrow_and_fee(self):
        self._create_document_table()
        self.store.connection.execute("UPDATE users SET fish_count=5 WHERE id='u1'")
        self.store.connection.commit()
        before_inventory = self.store.get_inventory("u1")
        with self.assertRaises(ValueError):
            self.store.create_market_listing(
                "u1", "a", 1, 10, 6,
                {"seller_id": "u1", "item_name": "a", "status": "active"},
            )
        self.assertEqual(before_inventory, self.store.get_inventory("u1"))
        self.assertEqual(5, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(0, self.store.connection.execute(
            "SELECT COUNT(*) FROM document_records WHERE table_name='marketplace'"
        ).fetchone()[0])

    def test_weekly_rewards_are_atomic_and_idempotent(self):
        self.store.connection.execute(
            "UPDATE users SET bank_savings=? WHERE id='u1'", (json.dumps({"balance": 2}),)
        )
        self.store.connection.execute(
            "INSERT INTO users(id,bank_savings) VALUES ('u2',?)", (json.dumps({"balance": 3}),)
        )
        self.store.connection.commit()
        self.assertTrue(self.store.settle_weekly_rewards("group:week", {"u1": 10, "u2": 20}))
        self.assertFalse(self.store.settle_weekly_rewards("group:week", {"u1": 10, "u2": 20}))
        balances = [json.loads(row[0])["balance"] for row in self.store.connection.execute(
            "SELECT bank_savings FROM users WHERE id IN ('u1','u2') ORDER BY id"
        )]
        self.assertEqual([12, 23], balances)

    def test_weekly_stat_rollover_does_not_zero_snapshot_when_retried(self):
        self.store.update_attributes("u1", {
            "last_week_fish_count": 2, "weekly_duel_wins": 3,
            "weekly_race_wins": 4, "weekly_lottery_gain": 9,
        })
        self.assertTrue(self.store.prepare_weekly_stats("2026-W29"))
        self.assertFalse(self.store.prepare_weekly_stats("2026-W29"))
        row = self.store.connection.execute(
            "SELECT weekly_fish_gain,weekly_fish_loss FROM users WHERE id='u1'"
        ).fetchone()
        self.assertEqual((10, 0), tuple(row))
        self.assertTrue(self.store.finalize_weekly_stats("2026-W29"))
        self.assertFalse(self.store.finalize_weekly_stats("2026-W29"))
        attrs = self.store.get_attributes("u1")
        self.assertEqual(12, attrs["last_week_fish_count"])
        self.assertEqual(0, attrs["weekly_duel_wins"])
        self.assertEqual(0, attrs["weekly_race_wins"])

    def test_rift_overflow_damage_and_danger_reset_are_one_transaction(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('u2',0)"
        )
        self.store.update_attributes("u1", {"housing": {"type": "小屋", "cleanliness": 80}})
        self.store.update_attributes("u2", {"housing": {"type": "公寓", "cleanliness": 90}})
        danger = {"id": "rift_overflow_status", "danger_level": 120}
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps(danger, ensure_ascii=False),),
        )
        self.store.connection.commit()
        self.assertTrue(self.store.settle_rift_overflow_damage(
            "2026-07-18", {"u1": 700, "u2": 900}, 50
        ))
        self.assertFalse(self.store.settle_rift_overflow_damage(
            "2026-07-18", {"u1": 1, "u2": 1}, 50
        ))
        self.assertEqual(700, self.store.get_attributes("u1")["housing"]["repair_cost"])
        self.assertEqual(80, self.store.get_attributes("u1")["housing"]["cleanliness"])
        saved_danger = self.store._document_by_logical_id(
            "server_stats", "rift_overflow_status"
        )[1]
        self.assertEqual(50, saved_danger["danger_level"])

    def test_rift_overflow_rolls_back_every_house_on_one_write_failure(self):
        self._create_document_table()
        self.store.connection.execute("INSERT INTO users(id,fish_count) VALUES ('u2',0)")
        self.store.update_attributes("u1", {"housing": {"type": "小屋"}})
        self.store.update_attributes("u2", {"housing": {"type": "公寓"}})
        danger = {"id": "rift_overflow_status", "danger_level": 120}
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps(danger, ensure_ascii=False),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER fail_second_house BEFORE UPDATE ON user_attributes "
            "WHEN OLD.user_id='u2' AND OLD.attribute_key='housing' "
            "BEGIN SELECT RAISE(ABORT, 'house failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_rift_overflow_damage(
                "2026-07-18", {"u1": 700, "u2": 900}, 50
            )
        self.assertNotIn("is_damaged", self.store.get_attributes("u1")["housing"])
        self.assertEqual(120, self.store._document_by_logical_id(
            "server_stats", "rift_overflow_status"
        )[1]["danger_level"])

    def test_shop_purchase_cannot_overspend_or_deliver_twice_concurrently(self):
        self._create_document_table()
        outcomes = []

        def purchase():
            try:
                outcomes.append(self.store.purchase_shop_item(
                    "u1", "测试商品", 1, 10, 0.0, False
                )["status"])
            except ValueError:
                outcomes.append("rejected")

        threads = [threading.Thread(target=purchase) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(["purchased", "rejected"], sorted(outcomes))
        self.assertEqual(2, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        inventory = self.store.get_inventory("u1")
        self.assertEqual(["a", "b", "a"], inventory[:3])
        self.assertEqual(1, inventory.count("测试商品"))
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(3, vault["niannian_piggy_bank"])
        stat = self.store._document_by_field("item_stats", "name", "测试商品")[1]
        self.assertEqual(1, stat["shop_sales_count"])

    def test_shop_purchase_rolls_back_balance_vault_and_stats_on_delivery_failure(self):
        self._create_document_table()
        self.store.connection.execute(
            "CREATE TRIGGER fail_shop_delivery BEFORE INSERT ON user_inventory "
            "BEGIN SELECT RAISE(ABORT, 'delivery failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.purchase_shop_item("u1", "测试商品", 1, 10, 0.0, False)
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertIsNone(self.store.connection.execute(
            "SELECT 1 FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone())
        self.assertIsNone(self.store._document_by_field(
            "item_stats", "name", "测试商品"
        ))

    def test_shop_service_preserves_existing_dynamic_price_and_discount_formula(self):
        self._create_document_table()
        stat = {
            "name": "测试商品", "shop_sales_count": 2,
            "produced_count": 0, "consumed_count": 0,
        }
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('item_stats',1,?)",
            (json.dumps(stat, ensure_ascii=False),),
        )
        self.store.connection.execute("UPDATE users SET fish_count=500 WHERE id='u1'")
        self.store.connection.commit()
        result = self.store.purchase_shop_item("u1", "测试商品", 2, 100, 0.2, False)
        self.assertEqual(168, result["total_price"])
        self.assertEqual(4, result["shop_sales_count"])

    def test_first_shop_batch_keeps_legacy_base_price_behavior(self):
        self._create_document_table()
        self.store.connection.execute("UPDATE users SET fish_count=500 WHERE id='u1'")
        self.store.connection.commit()
        result = self.store.purchase_shop_item("u1", "首次商品", 4, 100, 0.0, False)
        self.assertEqual(400, result["total_price"])

    def test_gift_updates_both_players_and_consumes_item_atomically(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('u2',0,4)"
        )
        inventory = self.store.get_inventory("u1") + ["羁绊的红绳"]
        self.store.connection.execute("DELETE FROM user_inventory WHERE user_id='u1'")
        self.store.connection.executemany(
            "INSERT INTO user_inventory(user_id,position,item_name) VALUES ('u1',?,?)",
            list(enumerate(inventory)),
        )
        self.store.connection.commit()
        result = self.store.gift_item("u1", "u2", "羁绊的红绳", 20)
        self.assertEqual(1, result["gifts_sent"])
        self.assertNotIn("羁绊的红绳", self.store.get_inventory("u1"))
        favors = self.store.connection.execute(
            "SELECT id,favorability FROM users WHERE id IN ('u1','u2') ORDER BY id"
        ).fetchall()
        self.assertEqual([("u1", 20), ("u2", 24)], [tuple(row) for row in favors])

    def test_gift_rolls_back_sender_when_recipient_update_fails(self):
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count,favorability) VALUES ('u2',0,4)"
        )
        inventory = self.store.get_inventory("u1") + ["羁绊的红绳"]
        self.store.connection.execute("DELETE FROM user_inventory WHERE user_id='u1'")
        self.store.connection.executemany(
            "INSERT INTO user_inventory(user_id,position,item_name) VALUES ('u1',?,?)",
            list(enumerate(inventory)),
        )
        self.store.connection.execute(
            "CREATE TRIGGER fail_gift_recipient BEFORE UPDATE OF favorability ON users "
            "WHEN OLD.id='u2' BEGIN SELECT RAISE(ABORT, 'recipient failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.gift_item("u1", "u2", "羁绊的红绳", 20)
        self.assertIn("羁绊的红绳", self.store.get_inventory("u1"))
        self.assertEqual(0, self.store.connection.execute(
            "SELECT favorability FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertNotIn("gifts_sent", self.store.get_attributes("u1"))

    def test_world_boss_final_blow_and_reward_claim_are_once_only(self):
        self._create_document_table()
        boss = {
            "id": "doomsday_beast_status", "is_active": True, "spawn_time": 7.0,
            "name": "测试巨兽", "max_hp": 10, "current_hp": 10, "participants": {},
        }
        rewards = {
            "id": "world_boss_rewards_to_claim", "is_active": True,
            "boss_name": "测试巨兽", "rewards": {
                "u1": {"package": [["item", "裂隙碎片", 5], ["item", "核心", 1],
                                    ["title", "终结者", 1]],
                       "summary_text": "奖励", "claimed": False}
            },
        }
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps(boss, ensure_ascii=False),),
        )
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',2,?)",
            (json.dumps(rewards, ensure_ascii=False),),
        )
        self.store.connection.commit()
        attack = self.store.attack_world_boss("u1", "甲", 10, 100.0, 10.0, 7.0)
        self.assertTrue(attack["defeated"])
        with self.assertRaises(ValueError):
            self.store.attack_world_boss("u1", "甲", 10, 101.0, 10.0, 7.0)
        claim = self.store.claim_world_boss_reward("u1")
        self.assertEqual("测试巨兽", claim["boss_name"])
        with self.assertRaises(ValueError):
            self.store.claim_world_boss_reward("u1")
        self.assertIn("核心", self.store.get_inventory("u1"))
        self.assertEqual(5, self.store.get_attributes("u1")["rift_fragments"])

    def test_rift_shop_purchase_commits_cost_limit_and_delivery_together(self):
        self.store.update_attributes("u1", {"rift_fragments": 10})

        result = self.store.purchase_rift_shop_item(
            "u1", "测试裂隙道具", 2, "2026-07-18",
            limit_id="test_item", limit_amount=3,
            unit_price=3, tiered_pricing=None,
            result_type="item",
        )

        self.assertEqual(6, result["total_cost"])
        self.assertEqual(4, self.store.get_attributes("u1")["rift_fragments"])
        self.assertEqual(2, self.store.get_inventory("u1").count("测试裂隙道具"))
        self.assertEqual(
            {"date": "2026-07-18", "amount": 2},
            self.store.get_attributes("u1")["daily_shop_purchases"]["test_item"],
        )

        with self.assertRaises(ValueError):
            self.store.purchase_rift_shop_item(
                "u1", "测试裂隙道具", 2, "2026-07-18",
                limit_id="test_item", limit_amount=3,
                unit_price=3, tiered_pricing=None,
                result_type="item",
            )
        self.assertEqual(4, self.store.get_attributes("u1")["rift_fragments"])
        self.assertEqual(2, self.store.get_inventory("u1").count("测试裂隙道具"))

    def test_rift_shop_purchase_rolls_back_limit_and_cost_on_delivery_failure(self):
        self.store.update_attributes("u1", {"rift_fragments": 10})
        self.store.connection.execute(
            "CREATE TRIGGER reject_rift_item BEFORE INSERT ON user_inventory "
            "WHEN NEW.item_name='损坏道具' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.purchase_rift_shop_item(
                "u1", "损坏道具", 1, "2026-07-18",
                limit_id="broken", limit_amount=1,
                unit_price=4, tiered_pricing=None,
                result_type="item",
            )

        attributes = self.store.get_attributes("u1")
        self.assertEqual(10, attributes["rift_fragments"])
        self.assertNotIn("daily_shop_purchases", attributes)
        self.assertNotIn("损坏道具", self.store.get_inventory("u1"))

    def test_rift_purification_commits_first_rewards_player_and_runtime_together(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({"active_rift": {"monster_id": "mimic", "spawn_time": 123.0}}),),
        )
        self.store.connection.execute(
            "UPDATE users SET fish_count=100,favorability=10 WHERE id='u1'"
        )
        self.store.connection.commit()

        result = self.store.settle_rift_purification(
            "u1", expected_monster_id="mimic", expected_spawn_time=123.0,
            now=1000.0, cooldown_seconds=60,
            outcome="win", base_inventory=["a", "b", "a"],
            final_inventory=["a", "b", "a", "裂隙战利品"],
            first_reward_candidates={"first_insight_special_claimed": 5000},
        )

        self.assertEqual(5000, result["bonus_fish"])
        self.assertEqual(
            ["first_insight_special_claimed"], result["claimed_first_rewards"]
        )
        self.assertEqual(5100, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(1000.0, self.store.get_attributes("u1")["last_purify_time"])
        self.assertIn("裂隙战利品", self.store.get_inventory("u1"))
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertNotIn("active_rift", runtime)

    def test_rift_purification_rolls_back_first_flag_when_player_delivery_fails(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({"active_rift": {"monster_id": "mimic", "spawn_time": 123.0}}),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_purify_loot BEFORE INSERT ON user_inventory "
            "WHEN NEW.item_name='损坏战利品' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_rift_purification(
                "u1", expected_monster_id="mimic", expected_spawn_time=123.0,
                now=1000.0, cooldown_seconds=60,
                outcome="win", base_inventory=["a", "b", "a"],
                final_inventory=["a", "b", "a", "损坏战利品"],
                first_reward_candidates={"first_insight_special_claimed": 5000},
                bestiary_monster_ids=["glitched_mimic"],
                bestiary_rewards={"glitched_mimic": 300},
            )

        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertNotIn("last_purify_time", self.store.get_attributes("u1"))
        self.assertNotIn(
            "rift_bestiary_victories", self.store.get_attributes("u1")
        )
        self.assertIsNone(self.store._document_by_logical_id("server_stats", "global_flags"))
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertEqual("mimic", runtime["active_rift"]["monster_id"])

    def test_rift_purification_loss_commits_real_losses_and_world_state(self):
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({"active_rift": {"monster_id": "collector", "spawn_time": 123.0}}),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 25}),),
        )
        self.store.connection.execute(
            "UPDATE users SET fish_count=15,favorability=10 WHERE id='u1'"
        )
        self.store.connection.commit()

        result = self.store.settle_rift_purification(
            "u1", expected_monster_id="collector", expected_spawn_time=123.0,
            now=1000.0, cooldown_seconds=60,
            outcome="loss", base_inventory=["a", "b", "a"],
            final_inventory=["b", "a"], fish_loss=20, favor_loss=3,
            vault_loss_cap=30,
            loss_runtime_updates={
                "active_event": {"name": "深渊污染"}, "current_mood": "伤感",
            },
        )

        self.assertEqual(15, result["actual_fish_loss"])
        self.assertEqual(25, result["actual_vault_loss"])
        self.assertEqual(0, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(7, self.store.connection.execute(
            "SELECT favorability FROM users WHERE id='u1'"
        ).fetchone()[0])
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertNotIn("active_rift", runtime)
        self.assertEqual("深渊污染", runtime["active_event"]["name"])
        self.assertNotIn(
            "rift_bestiary_victories", self.store.get_attributes("u1")
        )

    def test_rift_purification_records_new_bestiary_without_old_history_backfill(self):
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({"active_rift": {"monster_id": "mimic", "spawn_time": 123.0}}),),
        )
        self.store.update_attributes(
            "u1", {"rift_monster_victories": {"mimic": 99}}
        )
        self.store.connection.commit()

        result = self.store.settle_rift_purification(
            "u1", expected_monster_id="mimic", expected_spawn_time=123.0,
            now=1000.0, cooldown_seconds=60,
            outcome="win", base_inventory=["a", "b", "a"],
            final_inventory=["a", "b", "a"],
            bestiary_monster_ids=["mimic"],
            bestiary_rewards={"mimic": 300},
        )

        self.assertEqual(300, result["bestiary_bonus_fish"])
        self.assertEqual(["mimic"], result["bestiary_first_rewards"])
        self.assertEqual(
            {"mimic": 1},
            self.store.get_attributes("u1")["rift_bestiary_victories"],
        )
        self.assertEqual(
            {"mimic": 99},
            self.store.get_attributes("u1")["rift_monster_victories"],
        )

    def test_rift_purification_rejects_stale_request_for_same_monster(self):
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({"active_rift": {"monster_id": "mimic", "spawn_time": 456.0}}),),
        )
        self.store.connection.commit()

        with self.assertRaisesRegex(ValueError, "active rift changed"):
            self.store.settle_rift_purification(
                "u1", expected_monster_id="mimic", expected_spawn_time=123.0,
                now=1000.0, cooldown_seconds=60, outcome="win",
                base_inventory=["a", "b", "a"],
                final_inventory=["a", "b", "a", "不应发放的奖励"],
            )

        self.assertNotIn("不应发放的奖励", self.store.get_inventory("u1"))
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertEqual(456.0, runtime["active_rift"]["spawn_time"])

    def test_rift_timeout_settlement_closes_once_and_respects_mood_lock(self):
        runtime = {
            "active_rift": {"monster_id": "m", "spawn_time": 7.0},
            "current_mood": "悲痛", "mood_lock_value": "悲痛", "mood_lock_until": 2000.0,
        }
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps(runtime, ensure_ascii=False),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 25}),),
        )
        self.store.connection.commit()

        first = self.store.settle_rift_timeout(
            expected_spawn_time=7.0, now=1000.0, vault_loss_cap=30,
            runtime_updates={"active_event": {"name": "深渊污染"}, "current_mood": "伤感"},
        )
        second = self.store.settle_rift_timeout(
            expected_spawn_time=7.0, now=1001.0, vault_loss_cap=30,
            runtime_updates={"active_event": {"name": "深渊污染"}, "current_mood": "伤感"},
        )

        self.assertEqual(25, first["actual_vault_loss"])
        self.assertIsNone(second)
        saved = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertNotIn("active_rift", saved)
        self.assertEqual("悲痛", saved["current_mood"])

    def test_rift_timeout_rolls_back_vault_when_runtime_write_fails(self):
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({"active_rift": {"spawn_time": 7.0}}),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 25}),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_rift_timeout BEFORE UPDATE ON server_stats "
            "WHEN NEW.id='bot_runtime_state' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_rift_timeout(
                expected_spawn_time=7.0, now=1000.0, vault_loss_cap=20,
                runtime_updates={"active_event": {"name": "深渊污染"}},
            )

        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(25, vault["niannian_piggy_bank"])

    def test_rift_exploration_combat_commits_firsts_loot_progress_and_danger(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({"id": "rift_overflow_status", "danger_level": 10}),),
        )
        self.store.update_attributes("u1", {"rift_fragments": 2, "rift_floor": 1})
        self.store.connection.commit()

        result = self.store.settle_rift_exploration_combat(
            "u1", base_inventory=["a", "b", "a"],
            final_inventory=["a", "b", "a", "探索战利品"],
            fragment_gain=5, item_durability={"武器": 9}, exploring_floor=3,
            first_reward_candidates={"first_collector_insight_claimed": 3000},
            danger_reduction=2.5, monster_id="crystalline_scorpion",
            combat_summary={
                "monster_id": "crystalline_scorpion", "outcome": "win",
                "rounds": 4, "actions": {"强袭猛攻": 2, "稳固协防": 1},
                "correct_actions": 2, "observation_attempts": 1,
                "observation_failures": 0, "parts_broken": 1,
                "wrong_actions": 1, "wrong_assaults": 1,
                "rift_health_spent": 67, "round_limit_losses": 0,
            },
            rift_health_after=83,
            rift_injury_after=25,
        )

        self.assertEqual(3000, result["bonus_fish"])
        self.assertEqual(7, result["rift_fragments"])
        self.assertEqual(3, result["rift_floor"])
        self.assertEqual(7.5, result["danger_level"])
        self.assertEqual(1, result["monster_victory_count"])
        self.assertEqual(83, result["rift_health"])
        self.assertEqual(25, result["rift_injury"])
        self.assertEqual(83, self.store.get_attributes("u1")["rift_health"])
        self.assertEqual(25, self.store.get_attributes("u1")["rift_injury"])
        self.assertEqual(
            {"crystalline_scorpion": 1},
            self.store.get_attributes("u1")["rift_monster_victories"],
        )
        telemetry = self.store.get_attributes("u1")["rift_combat_telemetry"]
        self.assertEqual(1, telemetry["battles"])
        self.assertEqual(4, telemetry["monsters"]["crystalline_scorpion"]["rounds"])
        self.assertEqual(
            {"强袭猛攻": 2, "稳固协防": 1},
            telemetry["monsters"]["crystalline_scorpion"]["actions"],
        )
        scorpion_telemetry = telemetry["monsters"]["crystalline_scorpion"]
        self.assertEqual(1, scorpion_telemetry["wrong_actions"])
        self.assertEqual(1, scorpion_telemetry["wrong_assaults"])
        self.assertEqual(67, scorpion_telemetry["rift_health_spent"])
        self.assertIn("探索战利品", self.store.get_inventory("u1"))

    def test_rift_exploration_bestiary_alliance_rewards_each_species_once(self):
        self._create_document_table()
        rewards = {"aberrant_eye": 250, "whispering_shadow": 200}

        first = self.store.settle_rift_exploration_combat(
            "u1", base_inventory=["a", "b", "a"],
            final_inventory=["a", "b", "a"], fragment_gain=0,
            item_durability={}, exploring_floor=1,
            first_reward_candidates={}, danger_reduction=0,
            bestiary_monster_ids=[
                "aberrant_eye", "whispering_shadow", "aberrant_eye"
            ],
            bestiary_rewards=rewards,
        )
        second = self.store.settle_rift_exploration_combat(
            "u1", base_inventory=["a", "b", "a"],
            final_inventory=["a", "b", "a"], fragment_gain=0,
            item_durability={}, exploring_floor=1,
            first_reward_candidates={}, danger_reduction=0,
            bestiary_monster_ids=["aberrant_eye", "whispering_shadow"],
            bestiary_rewards=rewards,
        )

        self.assertEqual(450, first["bestiary_bonus_fish"])
        self.assertEqual(0, second["bestiary_bonus_fish"])
        self.assertEqual(
            {"aberrant_eye": 2, "whispering_shadow": 2},
            self.store.get_attributes("u1")["rift_bestiary_victories"],
        )

    def test_standalone_rift_bestiary_victory_is_idempotent_and_never_backfills(self):
        self.store.update_attributes(
            "u1", {"rift_monster_victories": {"quantum_squirrel": 17}}
        )
        first = self.store.record_rift_bestiary_victory(
            "u1", monster_ids=["quantum_squirrel", "not_a_rift_monster"],
            rewards={"quantum_squirrel": 450}, event_key="event-1",
        )
        second = self.store.record_rift_bestiary_victory(
            "u1", monster_ids=["quantum_squirrel"],
            rewards={"quantum_squirrel": 450}, event_key="event-2",
        )
        duplicate = self.store.record_rift_bestiary_victory(
            "u1", monster_ids=["quantum_squirrel"],
            rewards={"quantum_squirrel": 450}, event_key="event-2",
        )

        self.assertEqual(450, first["bestiary_bonus_fish"])
        self.assertEqual(0, second["bestiary_bonus_fish"])
        self.assertTrue(duplicate["already_recorded"])
        attributes = self.store.get_attributes("u1")
        self.assertEqual(
            {"quantum_squirrel": 1}, first["bestiary_victory_counts"]
        )
        self.assertEqual(2, attributes["rift_bestiary_victories"]["quantum_squirrel"])
        self.assertNotIn("not_a_rift_monster", attributes["rift_bestiary_victories"])
        self.assertEqual(17, attributes["rift_monster_victories"]["quantum_squirrel"])
        self.assertEqual(12 + 450, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_rift_bestiary_milestone_grants_fragments_and_real_title_once(self):
        existing_ids = [f"monster_{index}" for index in range(24)]
        reward_map = {
            monster_id: 0 for monster_id in [*existing_ids, "monster_24"]
        }
        self.store.update_attributes("u1", {
            "rift_fragments": 7,
            "rift_bestiary_victories": {
                monster_id: 1 for monster_id in existing_ids
            },
            "rift_bestiary_rewarded_monsters": existing_ids,
        })
        titles = {
            25: {
                "title": "窥见深渊轮廓之人",
                "description": "你已看清黑暗的雏形，不再是凡俗之眼。",
            }
        }

        first = self.store.record_rift_bestiary_victory(
            "u1",
            monster_ids=["monster_24"],
            rewards=reward_map,
            event_key="milestone-25",
            milestone_rewards={25: 3_000},
            milestone_titles=titles,
        )
        repeat = self.store.record_rift_bestiary_victory(
            "u1",
            monster_ids=["monster_24"],
            rewards=reward_map,
            event_key="milestone-25-repeat",
            milestone_rewards={25: 3_000},
            milestone_titles=titles,
        )

        self.assertEqual([25], first["bestiary_claimed_milestones"])
        self.assertEqual(3_000, first["bestiary_bonus_fragments"])
        self.assertEqual(
            ["窥见深渊轮廓之人"], first["bestiary_unlocked_titles"]
        )
        self.assertEqual(0, repeat["bestiary_bonus_fragments"])
        self.assertEqual(
            3_007, self.store.get_attributes("u1")["rift_fragments"]
        )
        self.assertEqual(
            [25],
            self.store.get_attributes("u1")[
                "rift_bestiary_claimed_milestones"
            ],
        )
        unlocked_titles = json.loads(self.store.connection.execute(
            "SELECT unlocked_titles FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertIn("窥见深渊轮廓之人", unlocked_titles)
        title_ledgers = self.store.connection.execute(
            "SELECT COUNT(*) FROM asset_ledger "
            "WHERE user_id='u1' AND asset_type=?",
            ("title:窥见深渊轮廓之人",),
        ).fetchone()[0]
        self.assertEqual(1, title_ledgers)

    def test_exploration_alliance_can_cross_one_species_milestone_atomically(self):
        self._create_document_table()
        known = [f"known_{index}" for index in range(4)]
        reward_map = {
            monster_id: 0 for monster_id in [*known, "alliance_a", "alliance_b"]
        }
        self.store.update_attributes("u1", {
            "rift_fragments": 11,
            "rift_bestiary_victories": {
                monster_id: 1 for monster_id in known
            },
            "rift_bestiary_rewarded_monsters": known,
        })

        result = self.store.settle_rift_exploration_combat(
            "u1", base_inventory=["a", "b", "a"],
            final_inventory=["a", "b", "a"], fragment_gain=9,
            item_durability={}, exploring_floor=1,
            first_reward_candidates={}, danger_reduction=0,
            bestiary_monster_ids=["alliance_a", "alliance_b"],
            bestiary_rewards=reward_map,
            bestiary_milestone_rewards={5: 1_000},
        )

        self.assertEqual([5], result["bestiary_claimed_milestones"])
        self.assertEqual(1_000, result["bestiary_bonus_fragments"])
        self.assertEqual(6, result["bestiary_unique_species"])
        self.assertEqual(1_020, result["rift_fragments"])

    def test_rift_health_resets_once_daily_and_blocks_entry_at_zero(self):
        self.store.update_attributes(
            "u1",
            {
                "current_stamina": 80,
                "last_stamina_reset_date": "2026-07-25",
                "rift_health": 0,
                "max_rift_health": 150,
                "last_rift_health_reset_date": "2026-07-25",
            },
        )
        first = self.store.refresh_rift_stamina(
            "u1", today="2026-07-26", daily_stamina=100,
            daily_rift_health=150,
        )
        self.assertTrue(first["health_reset"])
        self.assertEqual(150, first["rift_health"])
        self.store.update_attributes("u1", {"rift_health": 47})
        second = self.store.refresh_rift_stamina(
            "u1", today="2026-07-26", daily_stamina=100,
            daily_rift_health=150,
        )
        self.assertFalse(second["health_reset"])
        self.assertEqual(47, second["rift_health"])
        self.store.update_attributes("u1", {"rift_health": 0})
        stamina_before = self.store.get_attributes("u1")["current_stamina"]
        with self.assertRaisesRegex(ValueError, "insufficient rift health"):
            self.store.begin_rift_exploration(
                "u1", settlement_key="rift-health-empty", stamina_cost=20,
                minimum_rift_health=1,
            )
        self.assertEqual(
            stamina_before, self.store.get_attributes("u1")["current_stamina"]
        )

    def test_rift_injury_resets_by_game_date_and_blocks_entry_at_one_hundred(self):
        self.store.update_attributes(
            "u1",
            {
                "rift_injury": 100,
                "last_rift_injury_reset_date": "2026-08-12",
                "current_stamina": 100,
                "last_stamina_reset_date": "2026-08-13",
            },
        )
        reset = self.store.refresh_rift_stamina(
            "u1", today="2026-08-13", daily_stamina=100
        )
        self.assertTrue(reset["injury_reset"])
        self.assertEqual(0, reset["rift_injury"])

        self.store.update_attributes("u1", {"rift_injury": 100})
        stamina_before = self.store.get_attributes("u1")["current_stamina"]
        with self.assertRaisesRegex(ValueError, "injury limit"):
            self.store.begin_rift_exploration(
                "u1",
                settlement_key="rift-injury-full",
                stamina_cost=20,
                maximum_rift_injury=100,
            )
        self.assertEqual(
            stamina_before, self.store.get_attributes("u1")["current_stamina"]
        )

    def test_rift_relaunch_resets_floor_once_and_preserves_assets_and_research(self):
        self.store.replace_inventory("u1", ["a", "珍贵装备"])
        self.store.update_attributes(
            "u1",
            {
                "rift_floor": 27,
                "rift_floor_discoveries": {
                    "27": {
                        "items": ["旧物", "仅在旧楼层记录的物品"],
                        "monsters": ["old", "old_floor_only"],
                    }
                },
                "rift_injury": 80,
                "rift_monster_victories": {"old": 9},
                "rift_monster_evidence": {"old": 5},
                "rift_discovered_items": ["旧物"],
                "rift_fragments": 321,
            },
        )
        first = self.store.apply_rift_relaunch_v1(
            operational_date="2026-08-13"
        )
        attrs = self.store.get_attributes("u1")
        self.assertTrue(first["applied"])
        self.assertEqual(0, attrs["rift_floor"])
        self.assertEqual({}, attrs["rift_floor_discoveries"])
        self.assertEqual(0, attrs["rift_injury"])
        self.assertEqual(0, attrs["rift_tutorial_version"])
        self.assertEqual({"old": 9}, attrs["rift_monster_victories"])
        self.assertEqual({"old": 5}, attrs["rift_monster_evidence"])
        self.assertEqual(
            ["旧物", "仅在旧楼层记录的物品"],
            attrs["rift_discovered_items"],
        )
        self.assertEqual(
            ["old", "old_floor_only"], attrs["rift_encountered_monsters"]
        )
        self.assertEqual(321, attrs["rift_fragments"])
        self.assertCountEqual(["a", "珍贵装备"], self.store.get_inventory("u1"))
        self.assertEqual(27, attrs["rift_legacy_progress_v1"]["rift_floor"])

        self.store.update_attributes("u1", {"rift_floor": 2})
        second = self.store.apply_rift_relaunch_v1(
            operational_date="2026-08-13"
        )
        self.assertFalse(second["applied"])
        self.assertEqual(2, self.store.get_attributes("u1")["rift_floor"])

    def test_rift_entry_is_atomic_across_connections_and_cross_day_reset_is_once(self):
        self.store.update_attributes(
            "u1",
            {
                "current_stamina": 5,
                "last_stamina_reset_date": "2026-07-25",
            },
        )
        reset = self.store.refresh_rift_stamina(
            "u1", today="2026-07-26", daily_stamina=20
        )
        self.assertTrue(reset["reset"])
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        outcomes = []

        def enter(store, key):
            try:
                barrier.wait()
                store.begin_rift_exploration(
                    "u1", settlement_key=key, stamina_cost=20
                )
                outcomes.append("ok")
            except ValueError as error:
                outcomes.append(str(error))

        threads = [
            threading.Thread(target=enter, args=(self.store, "rift-entry-a")),
            threading.Thread(target=enter, args=(second_store, "rift-entry-b")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertEqual(1, outcomes.count("ok"))
        self.assertEqual(1, sum(
            "insufficient exploration stamina" in outcome for outcome in outcomes
        ))
        refreshed = self.store.refresh_rift_stamina(
            "u1", today="2026-07-26", daily_stamina=20
        )
        self.assertFalse(refreshed["reset"])
        self.assertEqual(0, refreshed["current_stamina"])

    def test_rift_daily_random_event_is_reserved_once_and_resets_cross_day(self):
        self.store.update_attributes(
            "u1",
            {
                "current_stamina": 80,
                "last_rift_random_event_date": "2026-07-25",
            },
        )
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        results = []
        errors = []

        def enter(store, key):
            try:
                barrier.wait()
                results.append(
                    store.begin_rift_exploration(
                        "u1",
                        settlement_key=key,
                        stamina_cost=20,
                        random_event_date="2026-07-26",
                    )
                )
            except Exception as error:
                errors.append(error)

        threads = [
            threading.Thread(
                target=enter, args=(self.store, "rift-event-u1-a")
            ),
            threading.Thread(
                target=enter, args=(second_store, "rift-event-u1-b")
            ),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertEqual([], errors)
        self.assertEqual(
            1,
            sum(result["random_event_claimed"] for result in results),
        )
        self.assertEqual(
            "2026-07-26",
            self.store.get_attributes("u1")["last_rift_random_event_date"],
        )
        next_day = self.store.begin_rift_exploration(
            "u1",
            settlement_key="rift-event-u1-next-day",
            stamina_cost=20,
            random_event_date="2026-07-27",
        )
        self.assertTrue(next_day["random_event_claimed"])
        self.assertEqual(
            "2026-07-27",
            self.store.get_attributes("u1")["last_rift_random_event_date"],
        )

    def test_rift_prospect_is_one_floor_per_day_and_can_refund_failed_delivery(self):
        self.store.replace_inventory("u1", ["裂隙透视镜"])
        self.store.update_attributes("u1", {"rift_floor": 5})

        first = self.store.claim_daily_rift_prospect(
            "u1", prospect_date="2026-07-29", floor=3
        )
        self.assertEqual(3, first["floor"])
        with self.assertRaisesRegex(ValueError, "already used today"):
            self.store.claim_daily_rift_prospect(
                "u1", prospect_date="2026-07-29", floor=4
            )

        self.assertTrue(self.store.refund_daily_rift_prospect(
            "u1", prospect_date="2026-07-29", floor=3
        ))
        retry = self.store.claim_daily_rift_prospect(
            "u1", prospect_date="2026-07-29", floor=4
        )
        self.assertEqual(4, retry["floor"])

    def test_rift_discovery_snapshot_remembers_seen_monsters_and_found_items(self):
        self.store.record_rift_monster_encounter(
            "u1", monster_id="glitched_mimic", floor=7
        )
        self.store.record_rift_item_discoveries(
            "u1", floor=7, item_names=["古老的金币"]
        )

        snapshot = self.store.get_rift_discovery_snapshot("u1")
        self.assertIn("glitched_mimic", snapshot["monsters"])
        self.assertIn("古老的金币", snapshot["items"])
        self.assertEqual(
            ["glitched_mimic"], snapshot["floors"]["7"]["monsters"]
        )
        self.assertEqual(["古老的金币"], snapshot["floors"]["7"]["items"])

    def test_rift_combat_result_key_blocks_duplicate_loot_and_refund(self):
        self._create_document_table()
        self.store.update_attributes(
            "u1", {"current_stamina": 20, "rift_fragments": 0}
        )
        self.store.begin_rift_exploration(
            "u1", settlement_key="rift-result-once", stamina_cost=20
        )
        kwargs = {
            "base_inventory": ["a", "b", "a"],
            "final_inventory": ["a", "b", "a", "唯一战利品"],
            "fragment_gain": 5,
            "item_durability": {},
            "exploring_floor": 1,
            "first_reward_candidates": {},
            "danger_reduction": 0,
            "settlement_key": "rift-result-once",
        }
        self.store.settle_rift_exploration_combat("u1", **kwargs)
        with self.assertRaisesRegex(ValueError, "already settled"):
            self.store.settle_rift_exploration_combat("u1", **kwargs)

        refund = self.store.refund_rift_exploration_stamina(
            "u1", settlement_key="rift-result-once", amount=20
        )
        self.assertFalse(refund["refunded"])
        self.assertEqual(0, refund["current_stamina"])
        self.assertEqual(1, self.store.get_inventory("u1").count("唯一战利品"))
        self.assertEqual(5, self.store.get_attributes("u1")["rift_fragments"])

    def test_rift_first_reward_is_claimed_once_across_connections(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO users(id,inventory,fish_count,extra_data) "
            "VALUES ('u2','[]',12,'{}')"
        )
        self.store.connection.commit()
        self.store.replace_inventory("u2", ["材料"])
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        results = []
        errors = []
        base_inventories = {
            "u1": self.store.get_inventory("u1"),
            "u2": self.store.get_inventory("u2"),
        }

        def settle(store, user_id, key):
            try:
                barrier.wait()
                base = base_inventories[user_id]
                result = store.settle_rift_exploration_combat(
                    user_id,
                    base_inventory=base,
                    final_inventory=base + ["看破战利品"],
                    fragment_gain=0,
                    item_durability={},
                    exploring_floor=1,
                    first_reward_candidates={
                        "first_collector_insight_claimed": 3000
                    },
                    danger_reduction=0,
                    settlement_key=key,
                )
                results.append(result)
            except Exception as error:
                errors.append(error)

        threads = [
            threading.Thread(
                target=settle, args=(self.store, "u1", "rift-first-u1")
            ),
            threading.Thread(
                target=settle, args=(second_store, "u2", "rift-first-u2")
            ),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertEqual([], errors)
        self.assertEqual(3000, sum(result["bonus_fish"] for result in results))
        self.assertEqual(
            1,
            sum(
                "first_collector_insight_claimed"
                in result["claimed_first_rewards"]
                for result in results
            ),
        )
        balances = [
            self.store.connection.execute(
                "SELECT fish_count FROM users WHERE id=?", (user_id,)
            ).fetchone()[0]
            for user_id in ("u1", "u2")
        ]
        self.assertEqual(3024, sum(balances))

    def test_rift_exploration_combat_merges_analyzer_break_and_concurrent_reward(self):
        self._create_document_table()
        base_inventory = ["a", "战术分析仪"]
        self.store.replace_inventory("u1", base_inventory)
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({"id": "rift_overflow_status", "danger_level": 10}),),
        )
        self.store.replace_inventory("u1", base_inventory + ["并发到账奖励"])
        self.store.connection.commit()

        self.store.settle_rift_exploration_combat(
            "u1",
            base_inventory=base_inventory,
            final_inventory=["a", "[损坏的]战术分析仪", "探索战利品"],
            fragment_gain=1,
            item_durability={},
            exploring_floor=2,
            first_reward_candidates={},
            danger_reduction=1,
        )

        self.assertCountEqual(
            ["a", "[损坏的]战术分析仪", "探索战利品", "并发到账奖励"],
            self.store.get_inventory("u1"),
        )

    def test_rift_analyzer_break_preserves_unrelated_concurrent_durability(self):
        self._create_document_table()
        base_inventory = ["a", "战术分析仪"]
        base_durability = {"战术分析仪": 1, "专业钓鱼竿": 8}
        self.store.replace_inventory("u1", base_inventory)
        self.store.update_attributes("u1", {"item_durability": base_durability})
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({"id": "rift_overflow_status", "danger_level": 10}),),
        )
        self.store.update_attributes(
            "u1", {"item_durability": {"战术分析仪": 1, "专业钓鱼竿": 7}}
        )
        self.store.connection.commit()

        self.store.settle_rift_exploration_combat(
            "u1",
            base_inventory=base_inventory,
            final_inventory=["a", "[损坏的]战术分析仪"],
            fragment_gain=0,
            item_durability={"专业钓鱼竿": 8},
            base_item_durability=base_durability,
            exploring_floor=1,
            first_reward_candidates={},
            danger_reduction=0,
        )

        self.assertEqual(
            {"专业钓鱼竿": 7},
            self.store.get_attributes("u1")["item_durability"],
        )

    def test_rift_analyzer_settlement_rejects_same_item_concurrent_change(self):
        self._create_document_table()
        base_inventory = ["a", "战术分析仪"]
        base_durability = {"战术分析仪": 2}
        self.store.replace_inventory("u1", base_inventory)
        self.store.update_attributes("u1", {"item_durability": base_durability})
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({"id": "rift_overflow_status", "danger_level": 10}),),
        )
        self.store.update_attributes("u1", {"item_durability": {"战术分析仪": 1}})
        self.store.connection.commit()

        with self.assertRaisesRegex(ValueError, "durability changed"):
            self.store.settle_rift_exploration_combat(
                "u1",
                base_inventory=base_inventory,
                final_inventory=base_inventory,
                fragment_gain=1,
                item_durability={"战术分析仪": 1},
                base_item_durability=base_durability,
                exploring_floor=2,
                first_reward_candidates={},
                danger_reduction=1,
            )

        self.assertEqual(base_inventory, self.store.get_inventory("u1"))
        self.assertEqual(
            {"战术分析仪": 1},
            self.store.get_attributes("u1")["item_durability"],
        )

    def test_rift_exploration_combat_rolls_back_first_and_danger_on_loot_failure(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({"id": "rift_overflow_status", "danger_level": 10}),),
        )
        self.store.update_attributes("u1", {"rift_fragments": 2, "rift_floor": 1})
        self.store.connection.execute(
            "CREATE TRIGGER reject_exploration_loot BEFORE INSERT ON user_inventory "
            "WHEN NEW.item_name='损坏探索战利品' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_rift_exploration_combat(
                "u1", base_inventory=["a", "b", "a"],
                final_inventory=["a", "b", "a", "损坏探索战利品"],
                fragment_gain=5, item_durability={}, exploring_floor=3,
                first_reward_candidates={"first_collector_insight_claimed": 3000},
                danger_reduction=2.5, monster_id="crystalline_scorpion",
                rift_health_after=20,
            )

        self.assertEqual(2, self.store.get_attributes("u1")["rift_fragments"])
        self.assertNotIn(
            "rift_monster_victories", self.store.get_attributes("u1")
        )
        self.assertNotEqual(20, self.store.get_attributes("u1").get("rift_health"))
        self.assertIsNone(self.store._document_by_logical_id("server_stats", "global_flags"))
        danger = self.store._document_by_logical_id("server_stats", "rift_overflow_status")[1]
        self.assertEqual(10, danger["danger_level"])

    def test_rift_exploration_loss_commits_player_penalty_and_danger_together(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({"id": "rift_overflow_status", "danger_level": 10}),),
        )
        self.store.update_attributes("u1", {"current_stamina": 100, "rift_fragments": 10})
        self.store.connection.commit()
        self.store.settle_rift_exploration_loss(
            "u1",
            {
                "fish_count": 2, "favorability": -3,
                "current_stamina": 90, "rift_fragments": 5,
                "rift_health": 0,
                "inventory": ["b", "a"], "item_durability": {},
            },
            {"id", "fish_count", "favorability", "bank_savings", "inventory", "extra_data"},
            base_inventory=["a", "b", "a"], danger_increase=8,
        )
        self.assertEqual(2, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(["b", "a"], self.store.get_inventory("u1"))
        self.assertEqual(0, self.store.get_attributes("u1")["rift_health"])
        danger = self.store._document_by_logical_id("server_stats", "rift_overflow_status")[1]
        self.assertEqual(18, danger["danger_level"])

    def test_rift_exploration_loss_merges_analyzer_break_and_concurrent_reward(self):
        self._create_document_table()
        base_inventory = ["a", "战术分析仪"]
        self.store.replace_inventory("u1", base_inventory)
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({"id": "rift_overflow_status", "danger_level": 10}),),
        )
        self.store.replace_inventory("u1", base_inventory + ["并发到账奖励"])
        self.store.connection.commit()

        self.store.settle_rift_exploration_loss(
            "u1",
            {
                "inventory": ["a", "[损坏的]战术分析仪"],
                "fish_count": 11,
                "item_durability": {},
            },
            {"id", "fish_count", "bank_savings", "inventory", "extra_data"},
            base_inventory=base_inventory,
            danger_increase=2,
        )

        self.assertCountEqual(
            ["a", "[损坏的]战术分析仪", "并发到账奖励"],
            self.store.get_inventory("u1"),
        )

    def test_rift_exploration_loss_rolls_back_danger_on_player_failure(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({"id": "rift_overflow_status", "danger_level": 10}),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_exploration_loss BEFORE INSERT ON user_inventory "
            "WHEN NEW.item_name='损坏惩罚物' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_rift_exploration_loss(
                "u1", {"inventory": ["损坏惩罚物"], "fish_count": 1},
                {"id", "fish_count", "bank_savings", "inventory", "extra_data"},
                base_inventory=["a", "b", "a"], danger_increase=8,
            )
        danger = self.store._document_by_logical_id("server_stats", "rift_overflow_status")[1]
        self.assertEqual(10, danger["danger_level"])
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_rift_failed_settlement_refunds_entry_stamina_only_once(self):
        self.store.update_attributes("u1", {"current_stamina": 80, "max_stamina": 100})
        self.store.connection.commit()

        first = self.store.refund_rift_exploration_stamina(
            "u1", settlement_key="rift-refund:test", amount=20
        )
        second = self.store.refund_rift_exploration_stamina(
            "u1", settlement_key="rift-refund:test", amount=20
        )

        self.assertTrue(first["refunded"])
        self.assertFalse(second["refunded"])
        self.assertEqual(100, self.store.get_attributes("u1")["current_stamina"])

    def test_world_boss_hp_milestone_is_claimed_once_with_damage(self):
        self._create_document_table()
        self.store.connection.execute("INSERT INTO users(id) VALUES ('u2')")
        boss = {
            "id": "doomsday_beast_status", "is_active": True, "spawn_time": 7.0,
            "name": "测试巨兽", "max_hp": 100, "current_hp": 80,
            "participants": {}, "last_announcement_hp_milestone": 1.0,
        }
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps(boss, ensure_ascii=False),),
        )
        self.store.connection.commit()
        first = self.store.attack_world_boss('u1', '甲', 10, 100.0, 10.0, 7.0)
        second = self.store.attack_world_boss('u2', '乙', 1, 100.0, 10.0, 7.0)
        self.assertEqual(0.75, first['milestone'])
        self.assertIsNone(second['milestone'])
        saved = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='server_stats'"
        ).fetchone()[0])
        self.assertEqual(0.75, saved['last_announcement_hp_milestone'])

    def test_new_world_boss_rewards_preserve_unclaimed_old_package(self):
        self._create_document_table()
        old = {
            "id": "world_boss_rewards_to_claim", "is_active": True, "boss_name": "旧Boss",
            "rewards": {"u1": {"package": [["item", "旧奖励", 1]],
                                   "summary_text": "旧", "claimed": False}},
        }
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps(old, ensure_ascii=False),),
        )
        self.store.connection.commit()
        self.store.merge_world_boss_rewards({
            "boss_name": "新Boss", "rewards": {
                "u1": {"package": [["item", "新奖励", 1]], "summary_text": "新"},
                "u2": {"package": [["item", "参与奖", 1]], "summary_text": "参与"},
            },
        })
        row = self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='server_stats' AND doc_id=1"
        ).fetchone()
        merged = json.loads(row[0])["rewards"]
        self.assertEqual(["旧奖励", "新奖励"], [item[1] for item in merged["u1"]["package"]])
        self.assertIn("u2", merged)

    def test_world_boss_reward_preparation_is_once_only_and_marks_boss(self):
        self._create_document_table()
        boss = {
            "id": "doomsday_beast_status", "is_active": False,
            "spawn_time": 88.0, "name": "测试巨兽", "current_hp": 0,
            "rewards_prepared": False,
        }
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps(boss, ensure_ascii=False),),
        )
        self.store.connection.commit()
        rewards = {
            "boss_name": "测试巨兽",
            "rewards": {"u1": {"package": [["item", "奖励", 1]], "summary_text": "奖励"}},
        }
        self.assertTrue(self.store.merge_world_boss_rewards(rewards, 88.0))
        self.assertFalse(self.store.merge_world_boss_rewards(rewards, 88.0))
        saved_boss = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='server_stats' AND doc_id=1"
        ).fetchone()[0])
        self.assertTrue(saved_boss["rewards_prepared"])
        reward_record = self.store._document_by_logical_id(
            "server_stats", "world_boss_rewards_to_claim"
        )[1]
        self.assertEqual(1, len(reward_record["rewards"]["u1"]["package"]))

    def test_vault_defense_contribution_and_settlement_are_atomic_and_once_only(self):
        runtime = {
            "vault_defense_active": True, "vault_end_time": 123.0,
            "vault_current_defense": 0, "vault_target_defense": 10,
            "vault_cat_soldiers": 0, "vault_max_cat_soldiers": 10,
            "vault_active_buffs": {}, "vault_contributors": {},
        }
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps(runtime),),
        )
        self.store.connection.execute("UPDATE users SET fish_count=20 WHERE id='u1'")
        self.store.connection.execute(
            "UPDATE users SET bank_savings=? WHERE id='u1'", (json.dumps({"balance": 2}),)
        )
        self.store.connection.commit()
        contributed = self.store.contribute_vault_defense("u1", fish_amount=10)
        self.assertEqual(10, contributed["effective_defense"])
        self.assertEqual(10, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        settled = self.store.settle_vault_defense(True, 123.0, 1.1, 0.1)
        self.assertEqual(11, settled["awards"]["u1"])
        self.assertIsNone(self.store.settle_vault_defense(True, 123.0, 1.1, 0.1))
        savings = json.loads(self.store.connection.execute(
            "SELECT bank_savings FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(13, savings["balance"])
        self.assertIn("金库守护者", self.store.get_attributes("u1")["achievements"])

    def test_existing_achievement_still_repairs_unclaimed_milestone(self):
        self.store.update_attributes("u1", {
            "achievements": ["a", "b", "c", "d", "e"],
            "claimed_achievement_rewards": [],
        })
        result = self.store.grant_achievement_with_rewards("u1", "e", {
            5: {"type": "currency", "value": 10, "text": "五项"},
        })
        self.assertFalse(result["granted"])
        self.assertEqual(10, result["fish"])
        self.assertEqual(22, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_home_stray_rescue_commits_player_and_pet_together(self):
        result = self.store.update_player_and_rescue_home_stray(
            "u1", {"fish_count": 7}, {"fish_count"}, "开心"
        )
        self.assertEqual("adopted", result["status"])
        self.assertEqual(7, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(1, self.store.connection.execute(
            "SELECT COUNT(*) FROM niannian_pets WHERE status='living'"
        ).fetchone()[0])

    def test_home_stray_rescue_rolls_back_player_when_pet_write_fails(self):
        self.store.connection.execute(
            "CREATE TRIGGER fail_pet_insert BEFORE INSERT ON niannian_pets "
            "BEGIN SELECT RAISE(ABORT, 'pet failure'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.update_player_and_rescue_home_stray(
                "u1", {"fish_count": 1}, {"fish_count"}, "开心"
            )
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(0, self.store.connection.execute(
            "SELECT COUNT(*) FROM niannian_life_events"
        ).fetchone()[0])

    def test_cat_race_wagers_settle_all_players_once(self):
        self.store.connection.execute("INSERT INTO users(id,fish_count) VALUES ('u2',20)")
        self.store.connection.commit()
        self.store.place_cat_race_bet("race-1", "group", "u1", 1, 10, 1.0)
        self.store.place_cat_race_bet("race-1", "group", "u2", 2, 10, 1.0)
        self.assertTrue(self.store.settle_cat_race("race-1", {"u1": 25, "u2": 2}))
        self.assertFalse(self.store.settle_cat_race("race-1", {"u1": 25, "u2": 2}))
        balances = self.store.connection.execute(
            "SELECT id,fish_count FROM users WHERE id IN ('u1','u2') ORDER BY id"
        ).fetchall()
        self.assertEqual([("u1", 27), ("u2", 12)], [tuple(row) for row in balances])

    def test_cat_race_reads_persisted_open_bets_for_authoritative_settlement(self):
        self.store.connection.execute("INSERT INTO users(id,fish_count) VALUES ('u2',20)")
        self.store.connection.commit()
        self.store.place_cat_race_bet("race-db", "group", "u1", 1, 5, 1.0)
        self.store.place_cat_race_bet("race-db", "group", "u2", 2, 7, 1.0)
        self.assertEqual(
            {
                "u1": {"cat_id": 1, "amount": 5},
                "u2": {"cat_id": 2, "amount": 7},
            },
            self.store.get_open_cat_race_bets("race-db"),
        )
        self.store.settle_cat_race("race-db", {"u1": 10})
        self.assertEqual({}, self.store.get_open_cat_race_bets("race-db"))

    def test_cat_race_concurrent_duplicate_bet_is_charged_once(self):
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        results = []
        errors = []

        def place(store):
            try:
                barrier.wait()
                store.place_cat_race_bet(
                    "race-concurrent", "group", "u1", 1, 5, 1.0
                )
                results.append("placed")
            except Exception as error:
                errors.append(error)

        threads = [
            threading.Thread(target=place, args=(self.store,)),
            threading.Thread(target=place, args=(second_store,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertEqual(["placed"], results)
        self.assertEqual(1, len(errors))
        self.assertIsInstance(errors[0], ValueError)
        self.assertEqual(7, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(
            {"u1": {"cat_id": 1, "amount": 5}},
            self.store.get_open_cat_race_bets("race-concurrent"),
        )

    def test_black_auction_settlement_cannot_charge_or_deliver_twice(self):
        first = self.store.settle_black_market_auction(
            "u1", 5, {"神秘材料": 2}, 1, "auction-1"
        )
        second = self.store.settle_black_market_auction(
            "u1", 5, {"神秘材料": 2}, 1, "auction-1"
        )
        self.assertEqual("won", first["status"])
        self.assertEqual("already_settled", second["status"])
        self.assertEqual(8, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(2, self.store.get_inventory("u1").count("神秘材料"))

    def test_abandoned_cat_race_wager_is_refunded_once(self):
        self.store.place_cat_race_bet("race-old", "group", "u1", 1, 5, 1.0)
        self.assertEqual({"u1": 5}, self.store.refund_abandoned_cat_races(2.0))
        self.assertEqual({}, self.store.refund_abandoned_cat_races(2.0))
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_daily_reward_rejects_stale_day_and_claims_once(self):
        self.store.update_attributes("u1", {"daily_tasks": {
            "last_reset_date": "2026-07-17", "completed_tasks": [1, 2, 3],
            "reward_claimed": False,
        }})
        with self.assertRaises(ValueError):
            self.store.claim_daily_task_reward("u1", "2026-07-18", 3, 10)
        self.store.update_attributes("u1", {"daily_tasks": {
            "last_reset_date": "2026-07-18", "completed_tasks": [1, 2, 3],
            "reward_claimed": False,
        }})
        self.assertEqual(22, self.store.claim_daily_task_reward("u1", "2026-07-18", 3, 10))
        with self.assertRaises(ValueError):
            self.store.claim_daily_task_reward("u1", "2026-07-18", 3, 10)

    def test_achievement_and_milestone_assets_commit_once(self):
        self.store.update_attributes("u1", {
            "achievements": ["a", "b", "c", "d"],
            "claimed_achievement_rewards": [],
        })
        result = self.store.grant_achievement_with_rewards("u1", "e", {
            5: {"type": "currency", "value": 10, "text": "五项"},
        })
        self.assertTrue(result["granted"])
        self.assertFalse(self.store.grant_achievement_with_rewards("u1", "e", {} )["granted"])
        self.assertEqual(22, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_global_first_blood_flag_is_atomic(self):
        self._create_document_table()
        outcomes = []
        threads = [threading.Thread(
            target=lambda: outcomes.append(self.store.claim_global_flag("first_test"))
        ) for _ in range(4)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual([False, False, False, True], sorted(outcomes))

    def test_observation_first_reward_is_credited_when_claimed(self):
        self._create_document_table()
        first = self.store.claim_rift_observation_first_rewards(
            "u1",
            {
                "first_insight_special_claimed": 5000,
                "first_mimic_coin_claimed": 2000,
            },
        )
        second = self.store.claim_rift_observation_first_rewards(
            "u1",
            {
                "first_insight_special_claimed": 5000,
                "first_mimic_coin_claimed": 2000,
            },
        )

        self.assertEqual(7000, first["bonus_fish"])
        self.assertEqual(7012, first["fish_count"])
        self.assertEqual(0, second["bonus_fish"])
        self.assertEqual(7012, second["fish_count"])
        ledger = self.store.connection.execute(
            "SELECT delta,balance_after,reason FROM asset_ledger "
            "WHERE user_id='u1' AND reason='rift_observation_first_reward'"
        ).fetchall()
        self.assertEqual(
            [(7000, 7012, "rift_observation_first_reward")],
            [tuple(row) for row in ledger],
        )

    def test_gacha_commit_transfers_unique_core_and_machine_state(self):
        self._create_document_table()
        self.store.connection.execute("INSERT INTO users(id,fish_count) VALUES ('old',5)")
        self.store.connection.execute(
            "INSERT INTO user_inventory(user_id,position,item_name) VALUES ('old',0,'奇迹的核心')"
        )
        self.store.connection.commit()
        previous = self.store.commit_gacha_operation(
            "u1", {"fish_count": 2, "inventory": ["a", "b", "a", "奇迹的核心"]},
            {"id", "fish_count", "bank_savings", "inventory", "unlocked_titles", "extra_data"},
            1, {"energy": 1, "upgrade_info": {"active": False, "end_time": None}},
            12, ["a", "b", "a"],
        )
        self.assertEqual("old", previous)
        self.assertIn("奇迹的核心", self.store.get_inventory("u1"))
        self.assertEqual(["废弃的核心"], self.store.get_inventory("old"))
        machine = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='bot_state'"
        ).fetchone()[0])
        self.assertEqual(1, machine["energy"])

    def test_locked_gacha_cannot_settle_the_same_prediction_twice(self):
        self._create_document_table()
        prediction = {"name": "测试奖品", "value": "测试奖品", "type": "special_item"}
        self.store.update_attributes("u1", {"gacha_prediction": prediction})
        args = (
            "u1", {"fish_count": 2, "inventory": ["a", "b", "a", "测试奖品"],
                   "gacha_prediction": None},
            {"id", "fish_count", "inventory", "bank_savings", "extra_data"},
            1, {"energy": 1}, 12, ["a", "b", "a"],
        )
        self.store.commit_gacha_operation(*args, expected_prediction=prediction)
        with self.assertRaisesRegex(ValueError, "prediction changed"):
            self.store.commit_gacha_operation(*args, expected_prediction=prediction)
        self.assertIsNone(self.store.get_attributes("u1")["gacha_prediction"])
        self.assertEqual(1, self.store.get_inventory("u1").count("测试奖品"))
        self.assertEqual(2, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_locked_gacha_failure_keeps_prediction_assets_and_machine_unchanged(self):
        self._create_document_table()
        prediction = {"name": "测试奖品", "value": "测试奖品", "type": "special_item"}
        self.store.update_attributes("u1", {"gacha_prediction": prediction})
        from unittest.mock import patch
        with patch.object(self.store, "_adjust_vault_in_transaction", side_effect=RuntimeError("test failure")):
            with self.assertRaisesRegex(RuntimeError, "test failure"):
                self.store.commit_gacha_operation(
                    "u1", {"fish_count": 2, "inventory": ["a", "b", "a", "测试奖品"],
                           "gacha_prediction": None},
                    {"id", "fish_count", "inventory", "bank_savings", "extra_data"},
                    1, {"energy": 1}, 12, ["a", "b", "a"],
                    expected_prediction=prediction,
                )
        self.assertEqual(prediction, self.store.get_attributes("u1")["gacha_prediction"])
        self.assertEqual(["a", "b", "a"], self.store.get_inventory("u1"))
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(0, self.store.connection.execute(
            "SELECT COUNT(*) FROM document_records WHERE table_name='bot_state'"
        ).fetchone()[0])

    def test_gacha_commit_records_committed_inventory_reward(self):
        self._create_document_table()
        self.store.commit_gacha_operation(
            "u1",
            {"fish_count": 2, "inventory": ["a", "b", "a", "珊瑚梦境碎片·贰"]},
            {"id", "fish_count", "bank_savings", "inventory", "unlocked_titles", "extra_data"},
            0,
            {"energy": 1, "upgrade_info": {"active": False, "end_time": None}},
            12,
            ["a", "b", "a"],
        )

        self.assertIn("珊瑚梦境碎片·贰", self.store.get_inventory("u1"))
        ledger = self.store.connection.execute(
            "SELECT delta,balance_after,reason FROM asset_ledger "
            "WHERE user_id='u1' AND asset_type=? ORDER BY entry_id DESC LIMIT 1",
            ("inventory:珊瑚梦境碎片·贰",),
        ).fetchone()
        self.assertEqual((1, 1, "gacha_operation"), tuple(ledger))

    def test_artisan_discovery_reputation_blueprint_and_forging_are_persistent(self):
        self.store.connection.execute("UPDATE users SET fish_count=50000 WHERE id='u1'")
        self.store.update_attributes(
            "u1", {"rift_floor": 50, "rift_fragments": 20, "anran_reputation": 0}
        )
        self.store.replace_inventory(
            "u1",
            [
                "《黯然手记·残页·炉火》", "法则碎片", "法则碎片",
                "空白的创世页码", "恒心守望者胸甲",
                "混沌催化剂", "混沌催化剂", "遗落的星辉",
            ],
        )
        self.store.connection.commit()

        clue = self.store.discover_artisan_clue(
            "u1", target_item="万法归一之袍", page_item="《黯然手记·残页·炉火》"
        )
        self.assertIn("万法归一之袍", clue["discovered_clues"])
        commission = self.store.complete_artisan_commission(
            "u1", task_id="law_trial", min_floor=45,
            item_costs={"法则碎片": 2, "空白的创世页码": 1},
            fragment_cost=20, reputation_reward=120,
        )
        self.assertEqual(120, commission["reputation"])
        blueprint = self.store.purchase_artisan_blueprint(
            "u1", target_item="万法归一之袍",
            blueprint_item="黯然工匠专属锻造图纸·万法归一之袍",
            reputation_cost=100,
        )
        self.assertEqual(20, blueprint["reputation"])
        learned = self.store.learn_artisan_blueprint(
            "u1", target_item="万法归一之袍",
            blueprint_item="黯然工匠专属锻造图纸·万法归一之袍",
        )
        self.assertIn("万法归一之袍", learned["unlocked_recipes"])

        forged = self.store.forge_artisan_recipe(
            "u1", target_item="万法归一之袍",
            base_item="恒心守望者胸甲",
            allowed_base_items=["恒心守望者胸甲"],
            materials={"混沌催化剂": 2, "遗落的星辉": 1},
            fish_cost=20000, equipment_type="armor",
        )
        self.assertEqual("万法归一之袍", forged["equipment"]["armor"])
        self.assertEqual(30000, forged["fish_count"])
        self.assertNotIn("恒心守望者胸甲", self.store.get_inventory("u1"))

    def test_rift_lens_commission_advances_once_daily_and_upgrades_on_last_stage(self):
        stages = [
            {
                "fragment_cost": 5,
                "item_costs": {"虚空残渣": 2},
            },
            {
                "fragment_cost": 7,
                "item_costs": {"破损的零件": 3},
            },
        ]
        self.store.replace_inventory(
            "u1",
            ["裂隙透视镜", "虚空残渣", "虚空残渣"]
            + ["破损的零件"] * 3,
        )
        self.store.update_attributes(
            "u1", {"rift_floor": 15, "rift_fragments": 20}
        )

        first = self.store.advance_rift_lens_commission(
            "u1", contribution_date="2026-07-29",
            min_floor=15, stages=stages,
        )
        self.assertEqual(1, first["progress"])
        self.assertFalse(first["completed"])
        with self.assertRaisesRegex(ValueError, "already advanced today"):
            self.store.advance_rift_lens_commission(
                "u1", contribution_date="2026-07-29",
                min_floor=15, stages=stages,
            )

        second = self.store.advance_rift_lens_commission(
            "u1", contribution_date="2026-07-30",
            min_floor=15, stages=stages,
        )
        self.assertTrue(second["completed"])
        attributes = self.store.get_attributes("u1")
        self.assertTrue(attributes["rift_lens_upgraded"])
        self.assertEqual(8, attributes["rift_fragments"])
        self.assertEqual(["裂隙透视镜"], self.store.get_inventory("u1"))

    def test_rift_lens_charge_is_paid_once_and_consumed_by_next_monster(self):
        self.store.replace_inventory(
            "u1", ["裂隙透视镜"] + ["虚空残渣"] * 4
        )
        self.store.update_attributes(
            "u1", {
                "rift_lens_upgraded": True,
                "rift_fragments": 20,
            },
        )
        charged = self.store.charge_rift_lens(
            "u1", reduction_percent=30,
            item_costs={"虚空残渣": 4},
            fragment_cost=10, charged_at=123.0,
        )
        self.assertEqual(30, charged["reduction_percent"])
        with self.assertRaisesRegex(ValueError, "already armed"):
            self.store.charge_rift_lens(
                "u1", reduction_percent=30,
                item_costs={}, fragment_cost=0, charged_at=124.0,
            )

        encounter = self.store.record_rift_monster_encounter(
            "u1", monster_id="mimic", floor=7, consume_lens_charge=True
        )
        self.assertEqual(30, encounter["reduction_percent"])
        next_encounter = self.store.record_rift_monster_encounter(
            "u1", monster_id="shadow", floor=8, consume_lens_charge=True
        )
        self.assertEqual(0, next_encounter["reduction_percent"])
        self.assertIsNone(
            self.store.get_attributes("u1")["rift_lens_charge"]
        )
        self.assertEqual(10, self.store.get_attributes("u1")["rift_fragments"])
        self.assertEqual(["裂隙透视镜"], self.store.get_inventory("u1"))

    def test_journey_recipe_discovery_is_idempotent_and_keeps_legacy_recipes(self):
        attributes = self.store.get_attributes("u1")
        self.assertEqual(
            {
                "以太观景窗", "织梦留声瓶",
                "审计纸鹤屏风", "漂流贝壳灯",
            },
            set(attributes["home_furniture_recipes"]),
        )
        first = self.store.discover_home_furniture_recipe(
            "u1", recipe_name="云朵吊篮"
        )
        second = self.store.discover_home_furniture_recipe(
            "u1", recipe_name="云朵吊篮"
        )
        self.assertTrue(first["discovered"])
        self.assertFalse(second["discovered"])
        self.assertEqual(1, second["recipes"].count("云朵吊篮"))

    def test_rift_prospect_milestone_counts_distinct_floors_only(self):
        first = self.store.record_rift_prospect_success("u1", floor=3)
        repeated = self.store.record_rift_prospect_success("u1", floor=3)
        third = self.store.record_rift_prospect_success("u1", floor=7)
        self.assertEqual(1, first["distinct_count"])
        self.assertEqual(1, repeated["distinct_count"])
        self.assertEqual(2, third["distinct_count"])
        self.assertEqual(
            [3, 7],
            self.store.get_attributes("u1")["rift_prospect_observed_floors"],
        )

    def test_artisan_forging_rolls_back_when_any_material_is_missing(self):
        self.store.connection.execute("UPDATE users SET fish_count=50000 WHERE id='u1'")
        self.store.update_attributes(
            "u1", {"artisan_unlocked_recipes": ["万法归一之袍"]}
        )
        self.store.replace_inventory("u1", ["恒心守望者胸甲", "混沌催化剂"])
        self.store.connection.commit()

        with self.assertRaises(ValueError):
            self.store.forge_artisan_recipe(
                "u1", target_item="万法归一之袍",
                base_item="恒心守望者胸甲",
                allowed_base_items=["恒心守望者胸甲"],
                materials={"混沌催化剂": 2},
                fish_cost=20000, equipment_type="armor",
            )
        self.assertEqual(50000, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertIn("恒心守望者胸甲", self.store.get_inventory("u1"))

    def test_gacha_shard_exchange_cannot_overspend_concurrently(self):
        self.store.update_attributes("u1", {"gacha_shards": 10})
        outcomes = []

        def exchange(item_name):
            try:
                outcomes.append(self.store.exchange_gacha_shards(
                    "u1", 8, item_name,
                    unique_items=set(), duplicate_compensation=0,
                ))
            except ValueError:
                outcomes.append(None)

        threads = [
            threading.Thread(target=exchange, args=("兑换道具甲",)),
            threading.Thread(target=exchange, args=("兑换道具乙",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(1, sum(result is not None for result in outcomes))
        self.assertEqual(2, self.store.get_attributes("u1")["gacha_shards"])
        inventory = self.store.get_inventory("u1")
        self.assertEqual(1, sum(item in inventory for item in ("兑换道具甲", "兑换道具乙")))

    def test_gacha_shard_exchange_rolls_back_target_and_cost_on_delivery_failure(self):
        target = {"item_name": "目标道具", "pity_counter": 0}
        self.store.update_attributes("u1", {"gacha_shards": 100, "gacha_target": target})
        self.store.connection.execute(
            "CREATE TRIGGER reject_gacha_exchange BEFORE INSERT ON user_inventory "
            "WHEN NEW.item_name='目标道具' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.exchange_gacha_shards(
                "u1", 100, "目标道具",
                unique_items=set(), duplicate_compensation=0,
                expected_target=target, next_target=None, enforce_target=True,
            )

        attributes = self.store.get_attributes("u1")
        self.assertEqual(100, attributes["gacha_shards"])
        self.assertEqual(target, attributes["gacha_target"])

    def test_setting_gacha_target_charges_shards_atomically(self):
        self.store.update_attributes("u1", {"gacha_shards": 9})
        with self.assertRaises(ValueError):
            self.store.set_gacha_target("u1", 10, {"item_name": "目标", "pity_counter": 2})
        self.assertEqual(9, self.store.get_attributes("u1")["gacha_shards"])
        self.assertNotIn("gacha_target", self.store.get_attributes("u1"))

    def test_bribe_commits_payment_favor_and_item_together(self):
        self.store.connection.execute(
            "UPDATE users SET fish_count=1000,favorability=5 WHERE id='u1'"
        )
        self.store.connection.commit()
        result = self.store.settle_bribe("u1", 500, favor_delta=10, grant_item="猫神渔凭")
        self.assertEqual(500, result["fish_count"])
        self.assertEqual(15, result["favorability"])
        self.assertIn("猫神渔凭", self.store.get_inventory("u1"))

    def test_bribe_rolls_back_payment_and_favor_when_item_delivery_fails(self):
        self.store.connection.execute(
            "UPDATE users SET fish_count=1000,favorability=5 WHERE id='u1'"
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_bribe_item BEFORE INSERT ON user_inventory "
            "WHEN NEW.item_name='猫神渔凭' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_bribe("u1", 500, favor_delta=10, grant_item="猫神渔凭")
        row = self.store.connection.execute(
            "SELECT fish_count,favorability FROM users WHERE id='u1'"
        ).fetchone()
        self.assertEqual((1000, 5), tuple(row))

    def test_gambler_hook_commits_bet_pending_state_and_reward_together(self):
        pending = {"name": "测试鱼", "weight": 1.5}
        self.store.connection.execute("UPDATE users SET fish_count=300 WHERE id='u1'")
        self.store.update_attributes("u1", {"gambler_hook_pending_fish": pending})
        self.store.connection.commit()
        result = self.store.settle_gambler_hook(
            "u1", 200, pending, ["测试鱼", "测试鱼", "测试鱼"],
            fish_dex={"测试鱼": {"count": 3}},
        )
        self.assertEqual(100, result["fish_count"])
        self.assertIsNone(self.store.get_attributes("u1")["gambler_hook_pending_fish"])
        self.assertEqual(3, self.store.get_inventory("u1").count("测试鱼"))

    def test_gambler_hook_rolls_back_bet_and_pending_state_on_reward_failure(self):
        pending = {"name": "测试鱼", "weight": 1.5}
        self.store.connection.execute("UPDATE users SET fish_count=300 WHERE id='u1'")
        self.store.update_attributes("u1", {"gambler_hook_pending_fish": pending})
        self.store.connection.execute(
            "CREATE TRIGGER reject_gambler_reward BEFORE INSERT ON user_inventory "
            "WHEN NEW.item_name='坏鱼线' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_gambler_hook(
                "u1", 200, pending, ["坏鱼线"], fish_dex=None,
            )
        self.assertEqual(300, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(pending, self.store.get_attributes("u1")["gambler_hook_pending_fish"])

    def test_bank_withdrawal_commits_event_vault_cash_and_daily_count_together(self):
        self.store.connection.execute(
            "UPDATE users SET bank_savings=?,fish_count=12 WHERE id='u1'",
            (json.dumps({"balance": 20}),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 5}),),
        )
        self.store.connection.commit()

        result = self.store.settle_bank_withdrawal(
            "u1", 10, "2026-07-18", daily_limit=8,
            event_kind="bonus", event_amount=10,
        )

        self.assertEqual(5, result["actual_event_amount"])
        self.assertEqual(10, result["actual_withdraw_amount"])
        row = self.store.connection.execute(
            "SELECT fish_count,bank_savings FROM users WHERE id='u1'"
        ).fetchone()
        self.assertEqual(22, row[0])
        self.assertEqual(15, json.loads(row[1])["balance"])
        attrs = self.store.get_attributes("u1")
        self.assertEqual(1, attrs["daily_bank_transactions"])
        self.assertEqual("2026-07-18", attrs["last_bank_event_date"])

    def test_bank_withdrawal_rolls_back_vault_and_event_when_player_write_fails(self):
        self.store.connection.execute(
            "UPDATE users SET bank_savings=?,fish_count=12 WHERE id='u1'",
            (json.dumps({"balance": 20}),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 5}),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_bank_withdraw BEFORE UPDATE ON users "
            "WHEN NEW.id='u1' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_bank_withdrawal(
                "u1", 10, "2026-07-18", daily_limit=8,
                event_kind="bonus", event_amount=10,
            )

        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(5, vault["niannian_piggy_bank"])
        self.assertNotIn("last_bank_event_date", self.store.get_attributes("u1"))

    def test_ai_fish_action_caps_amount_and_commits_player_and_vault_together(self):
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 100}),),
        )
        self.store.connection.commit()

        payout = self.store.settle_ai_fish_action("u1", "GIVE_FISH", 200)
        self.assertEqual(100, payout["actual_amount"])
        self.assertEqual(112, payout["fish_count"])
        collection = self.store.settle_ai_fish_action("u1", "TAKE_FISH", 200)
        self.assertEqual(112, collection["actual_amount"])
        self.assertEqual(0, collection["fish_count"])
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(112, vault["niannian_piggy_bank"])

    def test_ai_fish_action_rolls_back_vault_when_player_write_fails(self):
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 100}),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_ai_payout BEFORE UPDATE ON users "
            "WHEN NEW.id='u1' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_ai_fish_action("u1", "GIVE_FISH", 50)
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(100, vault["niannian_piggy_bank"])
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_secret_shop_discount_bribe_commits_player_vault_and_shop_together(self):
        self._create_document_table()
        self.store.connection.execute("UPDATE users SET fish_count=2000 WHERE id='u1'")
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                "id": "top_secret_shop", "stock": {"普通鱼饵": 3},
                "is_closed": False, "discounted_bait": None,
            }),),
        )
        self.store.connection.commit()

        result = self.store.settle_secret_shop_discount_bribe("u1", 1000, "普通鱼饵")
        self.assertEqual(1000, result["fish_count"])
        self.assertEqual("普通鱼饵", result["discounted_bait"])
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(1000, vault["niannian_piggy_bank"])

    def test_secret_shop_discount_bribe_rolls_back_on_shop_write_failure(self):
        self._create_document_table()
        self.store.connection.execute("UPDATE users SET fish_count=2000 WHERE id='u1'")
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                "id": "top_secret_shop", "stock": {"普通鱼饵": 3},
                "is_closed": False, "discounted_bait": None,
            }),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_secret_discount BEFORE UPDATE ON document_records "
            "WHEN OLD.table_name='server_stats' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_secret_shop_discount_bribe("u1", 1000, "普通鱼饵")
        self.assertEqual(2000, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        vault_row = self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()
        self.assertIsNone(vault_row)

    def test_secret_shop_refresh_commits_stock_and_vault_charge_together(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                "id": "top_secret_shop", "date": "2026-07-17", "stock": {},
                "is_closed": False, "bribe_count": 2,
            }),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 2000}),),
        )
        self.store.connection.commit()

        result = self.store.refresh_secret_shop(
            "2026-07-18", {"普通鱼饵": 3, "高级鱼饵": 3}, stock_cost=1000,
        )
        self.assertEqual({"普通鱼饵": 3, "高级鱼饵": 3}, result["stock"])
        self.assertEqual(0, result["bribe_count"])
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(1000, vault["niannian_piggy_bank"])

    def test_secret_shop_refresh_rolls_back_vault_when_stock_write_fails(self):
        self._create_document_table()
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                "id": "top_secret_shop", "date": "2026-07-17", "stock": {},
                "is_closed": False, "bribe_count": 0,
            }),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 2000}),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_secret_refresh BEFORE UPDATE ON document_records "
            "WHEN OLD.table_name='server_stats' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.refresh_secret_shop(
                "2026-07-18", {"普通鱼饵": 3}, stock_cost=1000,
            )
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(2000, vault["niannian_piggy_bank"])

    def test_secret_shop_restock_bribe_commits_all_domains_together(self):
        self._create_document_table()
        self.store.connection.execute("UPDATE users SET fish_count=5000 WHERE id='u1'")
        self.store.replace_inventory("u1", ["剧情道具", "保留物品"])
        self.store.update_attributes("u1", {"rift_fragments": 2000})
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                "id": "top_secret_shop", "date": "2026-07-18", "stock": {"旧鱼饵": 1},
                "is_closed": False, "bribe_count": 1,
            }),),
        )
        self.store.connection.commit()

        result = self.store.settle_secret_shop_restock_bribe(
            "u1", 2500, 850, ["剧情道具"], "2026-07-18", {"普通鱼饵": 3},
        )
        self.assertEqual(2500, result["fish_count"])
        self.assertEqual(1150, result["rift_fragments"])
        self.assertEqual(["保留物品"], self.store.get_inventory("u1"))
        self.assertEqual(2, result["shop"]["bribe_count"])
        self.assertEqual({"普通鱼饵": 3}, result["shop"]["stock"])
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(2500, vault["niannian_piggy_bank"])

    def test_secret_shop_restock_bribe_rolls_back_player_and_vault_on_shop_failure(self):
        self._create_document_table()
        self.store.connection.execute("UPDATE users SET fish_count=5000 WHERE id='u1'")
        self.store.replace_inventory("u1", ["剧情道具"])
        self.store.update_attributes("u1", {"rift_fragments": 2000})
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                "id": "top_secret_shop", "date": "2026-07-18", "stock": {},
                "is_closed": False, "bribe_count": 1,
            }),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_restock BEFORE UPDATE ON document_records "
            "WHEN OLD.table_name='server_stats' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.settle_secret_shop_restock_bribe(
                "u1", 2500, 850, ["剧情道具"], "2026-07-18", {"普通鱼饵": 3},
            )
        self.assertEqual(5000, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(2000, self.store.get_attributes("u1")["rift_fragments"])
        self.assertEqual(["剧情道具"], self.store.get_inventory("u1"))

    def test_secret_bait_purchase_commits_materials_delivery_and_stock_together(self):
        self._create_document_table()
        self.store.replace_inventory("u1", ["材料", "材料", "保留物品"])
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                "id": "top_secret_shop", "stock": {"绝密鱼饵": 1},
                "is_closed": False, "discounted_bait": "绝密鱼饵",
            }),),
        )
        self.store.connection.commit()

        result = self.store.purchase_secret_bait("u1", "绝密鱼饵", {"材料": 4})
        self.assertEqual(["保留物品", "绝密鱼饵"], result["inventory"])
        self.assertEqual({"材料": 2}, result["actual_costs"])
        self.assertEqual(0, result["stock_after"])

    def test_secret_bait_purchase_rolls_back_stock_when_delivery_fails(self):
        self._create_document_table()
        self.store.replace_inventory("u1", ["材料", "材料"])
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',1,?)",
            (json.dumps({
                "id": "top_secret_shop", "stock": {"绝密鱼饵": 1},
                "is_closed": False, "discounted_bait": "绝密鱼饵",
            }),),
        )
        self.store.connection.execute(
            "CREATE TRIGGER reject_secret_bait BEFORE INSERT ON user_inventory "
            "WHEN NEW.item_name='绝密鱼饵' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        self.store.connection.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.purchase_secret_bait("u1", "绝密鱼饵", {"材料": 4})
        shop = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='server_stats' AND doc_id=1"
        ).fetchone()[0])
        self.assertEqual(1, shop["stock"]["绝密鱼饵"])
        self.assertEqual(["材料", "材料"], self.store.get_inventory("u1"))

    def test_player_update_rejects_negative_balances_atomically(self):
        with self.assertRaises(ValueError):
            self.store.update_player(
                "u1", {"fish_count": -1, "stamina": 999},
                {"id", "fish_count", "bank_savings", "inventory", "extra_data"},
            )
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(7, self.store.get_attributes("u1")["stamina"])

    def test_atomic_fish_adjustment_cannot_overspend_under_concurrency(self):
        outcomes = []

        def spend():
            try:
                self.store.adjust_fish("u1", -8, "parallel_test")
                outcomes.append("ok")
            except ValueError:
                outcomes.append("insufficient")

        threads = [threading.Thread(target=spend) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(["insufficient", "ok"], sorted(outcomes))
        self.assertEqual(4, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_investment_commits_balance_progress_and_lifetime_together(self):
        group = {
            "id": "group-a", "investment_stage": 1,
            "investments": {"神社扩建": {"total": 5, "contributors": {}}},
            "active_buffs": [], "shrine_buff_votes": {},
        }
        self.store.connection.execute(
            "CREATE TABLE document_records ("
            "table_name TEXT NOT NULL, doc_id INTEGER NOT NULL, data TEXT NOT NULL, "
            "revision INTEGER NOT NULL DEFAULT 0, updated_at TEXT DEFAULT CURRENT_TIMESTAMP, "
            "PRIMARY KEY(table_name, doc_id))"
        )
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('groups',1,?)",
            (json.dumps(group, ensure_ascii=False),),
        )
        other_group = {
            "id": "group-b", "investment_stage": 1,
            "investments": {"神社扩建": {"total": 0, "contributors": {}}},
            "active_buffs": [], "shrine_buff_votes": {},
        }
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('groups',2,?)",
            (json.dumps(other_group, ensure_ascii=False),),
        )
        self.store.connection.execute(
            "INSERT INTO users(id,fish_count) VALUES ('u2',12)"
        )
        self.store.connection.commit()

        result = self.store.invest_in_group("u1", "group-a", 10, 1, "神社扩建", 15)
        self.assertEqual(
            {"current_total": 15, "personal_total": 10, "lifetime_total": 10},
            {key: result[key] for key in ("current_total", "personal_total", "lifetime_total")},
        )
        self.assertEqual(2, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        saved = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='groups' AND doc_id=1"
        ).fetchone()[0])
        self.assertEqual(15, saved["investments"]["神社扩建"]["total"])

        self.store.invest_in_group("u2", "group-b", 4, 1, "神社扩建", 20)
        groups = {
            json.loads(row[0])["id"]: json.loads(row[0])
            for row in self.store.connection.execute(
                "SELECT data FROM document_records WHERE table_name='groups'"
            )
        }
        self.assertEqual(15, groups["group-a"]["investments"]["神社扩建"]["total"])
        self.assertEqual(4, groups["group-b"]["investments"]["神社扩建"]["total"])

        settlement = self.store.settle_group_investment_dividends(
            "group-a", 1, "神社扩建", "2026-W29", 1.0,
            {10: {"title": "常驻香客", "bonus": 0.0}},
        )
        self.assertEqual(10, settlement["awards"][0]["dividend"])
        self.assertIsNone(self.store.settle_group_investment_dividends(
            "group-a", 1, "神社扩建", "2026-W29", 1.0,
            {10: {"title": "常驻香客", "bonus": 0.0}},
        ))
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

        with self.assertRaises(ValueError):
            self.store.invest_in_group("u1", "group-a", 3, 1, "神社扩建", 15)
        saved_after = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='groups' AND doc_id=1"
        ).fetchone()[0])
        self.assertEqual(15, saved_after["investments"]["神社扩建"]["total"])

        blessing = {
            "name": "丰收的祭典", "type": "permanent_shrine_buff",
            "permanent": True, "stage": 1,
        }
        self.assertTrue(self.store.complete_group_investment(
            "group-a", 1, "神社扩建", 15, blessing
        ))
        # 两个同时到达目标的请求中，只能有一个推进阶段和广播完成消息。
        self.assertFalse(self.store.complete_group_investment(
            "group-a", 1, "神社扩建", 15, blessing
        ))
        completed = json.loads(self.store.connection.execute(
            "SELECT data FROM document_records WHERE table_name='groups' AND doc_id=1"
        ).fetchone()[0])
        self.assertEqual(2, completed["investment_stage"])
        self.assertTrue(completed["investments"]["神社扩建"]["completed"])
        self.assertEqual(["丰收的祭典"], [buff["name"] for buff in completed["active_buffs"]])

    def test_acheron_summon_attack_and_claim_are_atomic_and_once_only(self):
        self.store.connection.execute(
            "UPDATE users SET fish_count=100 WHERE id='u1'"
        )
        self.store.replace_inventory(
            "u1", ["轮毂", "地图", "校准石", "备用物"]
        )
        self.store.update_attributes(
            "u1", {"rift_floor": 20, "rift_fragments": 100}
        )
        boss = {
            "active": True,
            "victory": False,
            "spawned_at": 1000.0,
            "expires_at": 5000.0,
            "hp": 1000,
            "max_hp": 1000,
            "damages": {},
            "scores": {},
            "last_attacks": {},
            "claimed": [],
        }
        summon = self.store.settle_acheron_summon(
            "u1",
            now=1000.0,
            boss=boss,
            cost={
                "items": {"地图": 1},
                "fish": 10,
                "rift_fragments": 20,
            },
            required_floor=20,
            required_item="轮毂",
        )
        self.assertEqual(90, summon["fish_count"])
        self.assertEqual(80, summon["rift_fragments"])
        self.assertEqual(["轮毂", "校准石", "备用物"], summon["inventory"])
        with self.assertRaises(ValueError):
            self.store.settle_acheron_summon(
                "u1",
                now=1001.0,
                boss=boss,
                cost={"items": {}, "fish": 1, "rift_fragments": 1},
                required_floor=20,
                required_item="轮毂",
            )
        self.assertEqual(
            90,
            self.store.connection.execute(
                "SELECT fish_count FROM users WHERE id='u1'"
            ).fetchone()[0],
        )

        proposed = copy.deepcopy(summon["boss"])
        proposed["damages"] = {"u1": 1000}
        proposed["scores"] = {"u1": 1000}
        proposed["hp"] = 0
        proposed["active"] = False
        proposed["victory"] = True
        attack = self.store.settle_acheron_attack(
            "u1",
            now=1100.0,
            expected_spawned_at=1000.0,
            expected_revision=0,
            proposed_boss=proposed,
            consume_items={"校准石": 1},
            fragment_cost=5,
            base_cooldown=90,
            next_cooldown=180,
        )
        self.assertEqual(75, attack["rift_fragments"])
        self.assertEqual(["轮毂", "备用物"], attack["inventory"])
        with self.assertRaises(ValueError):
            self.store.settle_acheron_attack(
                "u1",
                now=1100.0,
                expected_spawned_at=1000.0,
                expected_revision=0,
                proposed_boss=proposed,
                consume_items={"备用物": 1},
                fragment_cost=5,
                base_cooldown=90,
                next_cooldown=90,
            )
        self.assertEqual(["轮毂", "备用物"], self.store.get_inventory("u1"))
        self.assertEqual(75, self.store.get_attributes("u1")["rift_fragments"])

        reward = self.store.settle_acheron_claim(
            "u1",
            expected_spawned_at=1000.0,
            required_score=500,
            time_sand_item="时之砂",
            time_sand_quantity=5,
            component_item="星轨齿轮",
        )
        self.assertTrue(reward["first_component"])
        with self.assertRaises(ValueError):
            self.store.settle_acheron_claim(
                "u1",
                expected_spawned_at=1000.0,
                required_score=500,
                time_sand_item="时之砂",
                time_sand_quantity=5,
                component_item="星轨齿轮",
            )
        inventory = self.store.get_inventory("u1")
        self.assertEqual(1, inventory.count("星轨齿轮"))
        self.assertEqual(5, inventory.count("时之砂"))

    def test_concurrent_acheron_claim_grants_one_reward(self):
        boss = {
            "active": False,
            "victory": True,
            "spawned_at": 2000.0,
            "damages": {"u1": 800},
            "scores": {"u1": 800},
            "claimed": [],
            "revision": 3,
        }
        self.store.replace_inventory("u1", [])
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (json.dumps({"time_wheel_acheron": boss}, ensure_ascii=False),),
        )
        self.store.connection.commit()
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        outcomes = []
        outcome_lock = threading.Lock()

        def claim(store):
            barrier.wait()
            try:
                store.settle_acheron_claim(
                    "u1",
                    expected_spawned_at=2000.0,
                    required_score=500,
                    time_sand_item="时之砂",
                    time_sand_quantity=5,
                    component_item="星轨齿轮",
                )
                outcome = "settled"
            except ValueError as error:
                outcome = str(error)
            with outcome_lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=claim, args=(store,))
            for store in (self.store, second_store)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(1, outcomes.count("settled"))
        self.assertEqual(
            1, sum("already claimed" in outcome for outcome in outcomes)
        )
        inventory = self.store.get_inventory("u1")
        self.assertEqual(1, inventory.count("星轨齿轮"))
        self.assertEqual(5, inventory.count("时之砂"))
        second_store.close()

    def test_acheron_missing_material_rolls_back_player_and_runtime(self):
        self.store.connection.execute(
            "UPDATE users SET fish_count=100 WHERE id='u1'"
        )
        self.store.replace_inventory("u1", ["轮毂"])
        self.store.update_attributes(
            "u1", {"rift_floor": 20, "rift_fragments": 100}
        )
        with self.assertRaises(ValueError):
            self.store.settle_acheron_summon(
                "u1",
                now=1000.0,
                boss={
                    "active": True,
                    "spawned_at": 1000.0,
                    "expires_at": 5000.0,
                },
                cost={
                    "items": {"地图": 1},
                    "fish": 10,
                    "rift_fragments": 20,
                },
                required_floor=20,
                required_item="轮毂",
            )
        self.assertEqual(["轮毂"], self.store.get_inventory("u1"))
        self.assertEqual(100, self.store.get_attributes("u1")["rift_fragments"])
        runtime = self.store._runtime_state_in_transaction()
        self.assertNotIn("time_wheel_acheron", runtime)

    def test_scratch_card_purchase_and_batch_open_settle_all_assets(self):
        self.store.connection.execute(
            "UPDATE users SET fish_count=1000 WHERE id='u1'"
        )
        self.store.replace_inventory("u1", [])
        self.store.connection.commit()

        purchase = self.store.settle_scratch_card_operation(
            "u1",
            card_item="可疑的刮刮乐",
            cards_bought=10,
            price_per_card=100,
            outcome_sequence=[],
        )
        self.assertEqual(0, purchase["fish_count"])
        self.assertEqual(
            10, purchase["inventory"].count("可疑的刮刮乐")
        )

        opened = self.store.settle_scratch_card_operation(
            "u1",
            card_item="可疑的刮刮乐",
            cards_scratched=10,
            fish_reward=205,
            item_rewards={"年年的“安慰奖”": 2},
            outcome_sequence=[
                "nothing", "nothing", "tiny_fish", "comfort", "nothing",
                "comfort", "lucky_fish", "nothing", "nothing", "nothing",
            ],
            biggest_fish_prize=200,
            scratch_style="猫爪",
        )

        self.assertEqual(205, opened["fish_count"])
        self.assertNotIn("可疑的刮刮乐", opened["inventory"])
        self.assertEqual(
            2, opened["inventory"].count("年年的“安慰奖”")
        )
        stats = opened["stats"]
        self.assertEqual(10, stats["total_bought"])
        self.assertEqual(10, stats["total_scratched"])
        self.assertEqual(1000, stats["total_spent"])
        self.assertEqual(205, stats["total_fish_won"])
        self.assertEqual(200, stats["biggest_fish_prize"])
        self.assertEqual(10, stats["style_counts"]["猫爪"])

    def test_scratch_card_purchase_rolls_back_when_fish_are_insufficient(self):
        self.store.replace_inventory("u1", [])
        with self.assertRaisesRegex(ValueError, "insufficient fish balance"):
            self.store.settle_scratch_card_operation(
                "u1",
                card_item="可疑的刮刮乐",
                cards_bought=1,
                price_per_card=100,
                outcome_sequence=[],
            )
        self.assertEqual(12, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual([], self.store.get_inventory("u1"))
        self.assertNotIn(
            "scratch_card_stats", self.store.get_attributes("u1")
        )

    def test_one_scratch_card_cannot_be_opened_twice_concurrently(self):
        self.store.replace_inventory("u1", ["可疑的刮刮乐"])
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        outcomes = []
        outcome_lock = threading.Lock()

        def open_card(store):
            barrier.wait()
            try:
                store.settle_scratch_card_operation(
                    "u1",
                    card_item="可疑的刮刮乐",
                    cards_scratched=1,
                    fish_reward=5,
                    outcome_sequence=["tiny_fish"],
                    biggest_fish_prize=5,
                )
                outcome = "opened"
            except ValueError as error:
                outcome = str(error)
            with outcome_lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=open_card, args=(store,))
            for store in (self.store, second_store)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertEqual(1, outcomes.count("opened"))
        self.assertEqual(
            1, sum("insufficient scratch cards" in item for item in outcomes)
        )
        self.assertEqual(17, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual([], self.store.get_inventory("u1"))
        self.assertEqual(
            1,
            self.store.get_attributes("u1")["scratch_card_stats"][
                "total_scratched"
            ],
        )

    def test_bond_deposit_allows_only_one_active_record_concurrently(self):
        self.store.connection.execute(
            "UPDATE users SET fish_count=1000 WHERE id='u1'"
        )
        self.store.connection.commit()
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        outcomes = []
        outcome_lock = threading.Lock()

        def deposit(store):
            barrier.wait()
            try:
                store.create_bond_deposit(
                    "u1",
                    amount=100,
                    start_time=1000.0,
                    due_time=2000.0,
                    interest_rate=0.05,
                )
                outcome = "deposited"
            except ValueError as error:
                outcome = str(error)
            with outcome_lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=deposit, args=(store,))
            for store in (self.store, second_store)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertEqual(1, outcomes.count("deposited"))
        self.assertEqual(
            1, sum("already active" in item for item in outcomes)
        )
        self.assertEqual(900, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(
            1, len(self.store.get_attributes("u1")["bond_deposits"])
        )

    def test_matured_bond_deposit_is_paid_once_then_allows_a_new_one(self):
        self.store.connection.execute(
            "UPDATE users SET fish_count=1000,bank_savings=? WHERE id='u1'",
            (json.dumps({"balance": 50, "last_interest_date": "2026-07-29"}),),
        )
        self.store.connection.commit()
        self.store.create_bond_deposit(
            "u1",
            amount=100,
            start_time=1000.0,
            due_time=2000.0,
            interest_rate=0.05,
        )
        second_store = SQLiteStore(self.db_path)
        barrier = threading.Barrier(2)
        refunds = []
        refund_lock = threading.Lock()

        def settle(store):
            barrier.wait()
            result = store.settle_matured_bond_deposits(
                "u1", current_time=3000.0
            )
            with refund_lock:
                refunds.append(result["total_refund"])

        threads = [
            threading.Thread(target=settle, args=(store,))
            for store in (self.store, second_store)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertCountEqual([0, 105], refunds)
        bank = json.loads(self.store.connection.execute(
            "SELECT bank_savings FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(155, bank["balance"])
        self.assertEqual(
            [], self.store.get_attributes("u1")["bond_deposits"]
        )

        new_deposit = self.store.create_bond_deposit(
            "u1",
            amount=200,
            start_time=4000.0,
            due_time=5000.0,
            interest_rate=0.05,
        )
        self.assertEqual(700, new_deposit["fish_count"])


if __name__ == "__main__":
    unittest.main()
