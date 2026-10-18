import json
import random
import sqlite3
import tempfile
import threading
import unittest
from collections import Counter
from pathlib import Path

from common.farm_rules import CROPS
from common.rift_ranch import (
    MAX_OFFLINE_CYCLES,
    MOOD_EFFECTS,
    RANCH_OPEN_REQUIREMENT,
    RiftRanchService,
    WORK_CYCLE_SECONDS,
)
from common.sqlite_store import SQLiteStore


def _legacy_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE users ("
        "id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
        "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
        "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
        "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
        "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')"
    )
    inventory = (
        ["虚空残渣"] * 200
        + ["破损的零件"] * 100
        + ["机械齿轮"] * 50
        + ["裂隙收容匣"] * 10
        + ["猫爪饼干"] * 10
        + ["小杂鱼"] * 20
        + ["普通的野果"] * 20
    )
    connection.execute(
        "INSERT INTO users(id,inventory,fish_count,bank_savings,extra_data) "
        "VALUES (?,?,?,?,?)",
        (
            "u1",
            json.dumps(inventory, ensure_ascii=False),
            100_000,
            json.dumps({"balance": 10_000}, ensure_ascii=False),
            json.dumps({
                "rift_floor": 50,
                "rift_fragments": 20_000,
                "gacha_shards": 0,
                "farm_state": {},
            }, ensure_ascii=False),
        ),
    )
    connection.commit()
    connection.close()


class RiftRanchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "ranch.db"
        _legacy_database(self.path)
        self.store = SQLiteStore(self.path)
        self.columns = {
            row[1]
            for row in self.store.connection.execute("PRAGMA table_info(users)")
        }
        self.service = RiftRanchService(self.store, self.columns)
        self.service.open_ranch("u1", now=1_000.0)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def _capture(self, species_id="flickering_glitch_sprite", now=2_000.0):
        self.service.record_capture_opportunity(
            "u1", species_id, 2, now=now
        )
        return self.service.capture(
            "u1", "裂隙收容匣", now=now + 1, rng=random.Random(1)
        )

    def test_opening_is_atomic_and_consumes_declared_cost(self):
        fish = self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0]
        self.assertEqual(100_000 - RANCH_OPEN_REQUIREMENT["fish"], fish)
        inventory = self.store.get_inventory("u1")
        for item_name, quantity in RANCH_OPEN_REQUIREMENT["items"].items():
            original = {
                "虚空残渣": 200,
                "破损的零件": 100,
                "机械齿轮": 50,
            }[item_name]
            self.assertEqual(original - quantity, inventory.count(item_name))
        self.assertEqual(140, inventory.count("虚空残渣"))
        self.assertEqual(88, inventory.count("破损的零件"))
        self.assertEqual(8, inventory.count("小杂鱼"))
        self.assertEqual(8, inventory.count("普通的野果"))
        self.assertEqual(308, len(inventory))
        self.assertTrue(self.service.snapshot("u1")["open"])

    def test_uncatchable_identity_never_creates_a_hidden_window(self):
        result = self.service.record_capture_opportunity(
            "u1", "the_auditor", 14, now=2_000.0
        )
        self.assertFalse(result["catchable"])
        self.assertIsNone(self.service.snapshot("u1", now=2_001.0)["capture_window"])

    def test_capture_consumes_one_container_and_creates_one_creature(self):
        before = self.store.get_inventory("u1").count("裂隙收容匣")
        result = self._capture()
        self.assertTrue(result["success"])
        self.assertEqual(
            before - 1,
            self.store.get_inventory("u1").count("裂隙收容匣"),
        )
        snapshot = self.service.snapshot("u1", now=2_002.0)
        self.assertEqual(1, len(snapshot["creatures"]))
        self.assertIsNone(snapshot["capture_window"])

    def test_failed_capture_builds_pity_but_cannot_be_replayed(self):
        before = self.store.get_inventory("u1").count("裂隙收容匣")
        self.service.record_capture_opportunity(
            "u1", "guardian_drake", 33, now=2_000.0
        )
        result = self.service.capture(
            "u1", "裂隙收容匣", now=2_001.0, rng=random.Random(2)
        )
        self.assertFalse(result["success"])
        self.assertEqual(1, result["pity_after"])
        self.assertEqual(
            before - 1,
            self.store.get_inventory("u1").count("裂隙收容匣"),
        )
        with self.assertRaises(LookupError):
            self.service.capture(
                "u1", "裂隙收容匣", now=2_002.0, rng=random.Random(1)
            )
        self.assertEqual(
            before - 1,
            self.store.get_inventory("u1").count("裂隙收容匣"),
        )

    def test_same_capture_window_settles_once_across_connections(self):
        before = self.store.get_inventory("u1").count("裂隙收容匣")
        self.service.record_capture_opportunity(
            "u1", "flickering_glitch_sprite", 2, now=2_000.0
        )
        second_store = SQLiteStore(self.path)
        second_columns = {
            row[1]
            for row in second_store.connection.execute("PRAGMA table_info(users)")
        }
        second_service = RiftRanchService(second_store, second_columns)
        barrier = threading.Barrier(2)
        results = []
        errors = []

        def capture(service):
            try:
                barrier.wait()
                results.append(
                    service.capture(
                        "u1", "裂隙收容匣", now=2_001.0,
                        rng=random.Random(1),
                    )
                )
            except Exception as error:
                errors.append(error)

        threads = [
            threading.Thread(target=capture, args=(self.service,)),
            threading.Thread(target=capture, args=(second_service,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        second_store.close()

        self.assertEqual(1, len(results))
        self.assertEqual(1, len(errors))
        self.assertIsInstance(errors[0], LookupError)
        self.assertEqual(
            before - 1,
            self.store.get_inventory("u1").count("裂隙收容匣"),
        )
        self.assertEqual(1, len(self.service.snapshot("u1")["creatures"]))

    def test_offline_work_requires_food_and_is_capped_at_one_day(self):
        capture = self._capture()
        creature_id = capture["creature_id"]
        self.service.assign(
            "u1", creature_id, "assembly", "平静", now=3_000.0
        )
        no_food = self.service.settle(
            "u1",
            "平静",
            now=3_000.0 + 2 * WORK_CYCLE_SECONDS,
            rng=random.Random(1),
        )
        self.assertEqual({}, no_food["produced"])

        self.service.feed(
            "u1", creature_id, "猫爪饼干", 6, "平静",
            now=3_000.0 + 2 * WORK_CYCLE_SECONDS + 1,
        )
        start = 3_000.0 + 2 * WORK_CYCLE_SECONDS + 2
        self.service.assign("u1", creature_id, "assembly", "平静", now=start)
        result = self.service.settle(
            "u1",
            "平静",
            now=start + 20 * WORK_CYCLE_SECONDS,
            rng=random.Random(1),
        )
        self.assertEqual(MAX_OFFLINE_CYCLES, result["work_cycles"])
        self.assertGreater(result["produced"].get("扭蛋碎片", 0), 0)

    def test_collect_moves_warehouse_once_without_duplicate_claim(self):
        capture = self._capture()
        creature_id = capture["creature_id"]
        self.service.feed(
            "u1", creature_id, "猫爪饼干", 3, "平静", now=3_000.0
        )
        self.service.assign(
            "u1", creature_id, "assembly", "平静", now=3_001.0
        )
        first = self.service.collect(
            "u1",
            "平静",
            now=3_001.0 + 6 * WORK_CYCLE_SECONDS,
            rng=random.Random(1),
        )
        self.assertGreater(first["rewards"].get("扭蛋碎片", 0), 0)
        shards_after = self.store.get_attributes("u1")["gacha_shards"]
        second = self.service.collect(
            "u1",
            "平静",
            now=3_001.0 + 6 * WORK_CYCLE_SECONDS + 1,
            rng=random.Random(1),
        )
        self.assertEqual({}, second["rewards"])
        self.assertEqual(
            shards_after, self.store.get_attributes("u1")["gacha_shards"]
        )

    def test_three_rioters_combine_and_block_collection(self):
        ids = []
        species_ids = (
            "flickering_glitch_sprite",
            "gluttonous_slime",
            "aberrant_eye",
        )
        for offset, species_id in enumerate(species_ids):
            capture = self._capture(
                species_id=species_id,
                now=2_000.0 + offset * 10,
            )
            ids.append(capture["creature_id"])
        with self.store._lock, self.store.connection:
            self.store.connection.executemany(
                "UPDATE rift_ranch_creatures SET status='riot',resentment=100 "
                "WHERE creature_id=?",
                [(creature_id,) for creature_id in ids],
            )
        with self.assertRaises(PermissionError):
            self.service.collect("u1", "平静", now=4_000.0)
        result = self.service.suppress_riot(
            "u1",
            "平静",
            bond_power=10_000,
            advanced_equipment=True,
            now=4_001.0,
            rng=random.Random(1),
        )
        self.assertTrue(result["collective"])
        self.assertEqual(3, result["rebel_count"])
        self.assertTrue(result["success"])

    def test_blocked_collection_still_commits_new_riot_and_bank_theft(self):
        capture = self._capture("anxious_gear_swarm")
        creature_id = capture["creature_id"]
        self.service.feed(
            "u1", creature_id, "破损的零件", 10, "平静", now=3_000.0
        )
        self.service.assign(
            "u1", creature_id, "assembly", "平静", now=3_001.0
        )
        self.service.set_intensity(
            "u1", creature_id, "squeeze", "平静", now=3_002.0
        )
        with self.assertRaises(PermissionError):
            self.service.collect(
                "u1",
                "愤怒",
                now=3_002.0 + 5 * WORK_CYCLE_SECONDS,
                rng=random.Random(1),
            )

        snapshot = self.service.snapshot(
            "u1", now=3_002.0 + 5 * WORK_CYCLE_SECONDS + 1
        )
        self.assertEqual("riot", snapshot["creatures"][0]["status"])
        bank = json.loads(
            self.store.connection.execute(
                "SELECT bank_savings FROM users WHERE id='u1'"
            ).fetchone()[0]
        )
        self.assertEqual(9_800, bank["balance"])

    def test_squeeze_damage_trace_requires_real_durability_loss(self):
        capture = self._capture("anxious_gear_swarm")
        creature_id = capture["creature_id"]
        self.service.feed(
            "u1", creature_id, "破损的零件", 10, "平静", now=3_000.0
        )
        self.service.assign(
            "u1", creature_id, "assembly", "平静", now=3_001.0
        )
        self.service.set_intensity(
            "u1", creature_id, "squeeze", "平静", now=3_002.0
        )
        with self.store._lock, self.store.connection:
            self.store.connection.execute(
                "UPDATE rift_ranch_profiles SET wear_progress=9.9 "
                "WHERE user_id='u1'"
            )
        before = self.service.snapshot("u1")["profile"]["durability"]
        result = self.service.settle(
            "u1",
            "平静",
            now=3_002.0 + WORK_CYCLE_SECONDS,
            rng=random.Random(1),
        )

        self.assertTrue(result["achievement_trace"]["squeeze_damage"])
        self.assertLess(result["profile"]["durability"], before)
        trace = self.store.connection.execute(
            "SELECT payload FROM rift_ranch_ledger "
            "WHERE user_id='u1' AND event_type='rift_ranch_achievement_trace' "
            "ORDER BY entry_id DESC LIMIT 1"
        ).fetchone()
        self.assertTrue(json.loads(trace[0])["squeeze_damage"])

    def test_non_squeeze_wear_does_not_claim_squeeze_damage(self):
        capture = self._capture("anxious_gear_swarm")
        creature_id = capture["creature_id"]
        self.service.feed(
            "u1", creature_id, "破损的零件", 10, "平静", now=3_000.0
        )
        self.service.assign(
            "u1", creature_id, "assembly", "平静", now=3_001.0
        )
        with self.store._lock, self.store.connection:
            self.store.connection.execute(
                "UPDATE rift_ranch_profiles SET wear_progress=9.9 "
                "WHERE user_id='u1'"
            )
        result = self.service.settle(
            "u1",
            "平静",
            now=3_001.0 + WORK_CYCLE_SECONDS,
            rng=random.Random(1),
        )

        self.assertFalse(result["achievement_trace"]["squeeze_damage"])
        self.assertLess(result["profile"]["durability"], 100)

    def test_farming_job_does_not_bypass_locked_farm(self):
        inventory = self.store.get_inventory("u1")
        inventory.extend(["普通的野果"] * 10)
        self.store.replace_inventory("u1", inventory)
        self.service.record_capture_opportunity(
            "u1", "catnip_elemental", 6, now=2_000.0
        )
        capture = self.service.capture(
            "u1", "裂隙收容匣", now=2_001.0, rng=random.Random(1)
        )
        creature_id = capture["creature_id"]
        self.service.feed(
            "u1", creature_id, "普通的野果", 10, "平静", now=3_000.0
        )
        self.service.assign(
            "u1", creature_id, "farming", "平静", now=3_001.0
        )
        result = self.service.settle(
            "u1",
            "平静",
            now=3_001.0 + 6 * WORK_CYCLE_SECONDS,
            rng=random.Random(1),
        )
        crop_names = set(CROPS)
        self.assertFalse(crop_names & set(result["produced"]))

    def test_capture_pity_is_kept_separate_for_each_species(self):
        self.service.record_capture_opportunity(
            "u1", "guardian_drake", 33, now=2_000.0
        )
        failed = self.service.capture(
            "u1", "裂隙收容匣", now=2_001.0, rng=random.Random(2)
        )
        self.assertFalse(failed["success"])
        self.assertEqual(1, failed["pity_after"])

        self.service.record_capture_opportunity(
            "u1", "flickering_glitch_sprite", 2, now=2_010.0
        )
        other = self.service.capture(
            "u1", "裂隙收容匣", now=2_011.0, rng=random.Random(1)
        )
        self.assertAlmostEqual(0.64, other["chance"])
        profile = self.service.snapshot("u1")["profile"]
        self.assertEqual(
            1,
            profile["capture_pity_by_species"]["guardian_drake"],
        )

    def test_species_limit_refuses_before_consuming_container(self):
        self._capture(now=2_000.0)
        self._capture(now=2_010.0)
        before = self.store.get_inventory("u1").count("裂隙收容匣")
        self.service.record_capture_opportunity(
            "u1", "flickering_glitch_sprite", 2, now=2_020.0
        )
        with self.assertRaises(OverflowError):
            self.service.capture(
                "u1", "裂隙收容匣", now=2_021.0,
                rng=random.Random(1),
            )
        self.assertEqual(
            before,
            self.store.get_inventory("u1").count("裂隙收容匣"),
        )

    def test_work_repeatedly_consumes_parts_and_surplus_materials(self):
        capture = self._capture()
        creature_id = capture["creature_id"]
        self.service.feed(
            "u1", creature_id, "猫爪饼干", 6, "平静", now=3_000.0
        )
        self.service.assign(
            "u1", creature_id, "assembly", "平静", now=3_001.0
        )
        before = Counter(self.store.get_inventory("u1"))
        result = self.service.settle(
            "u1",
            "平静",
            now=3_001.0 + 6 * WORK_CYCLE_SECONDS,
            rng=random.Random(1),
        )
        after = Counter(self.store.get_inventory("u1"))
        self.assertEqual(6, result["work_cycles"])
        self.assertGreaterEqual(result["consumed"].get("破损的零件", 0), 6)
        self.assertLess(after["破损的零件"], before["破损的零件"])
        self.assertEqual(
            sum(result["consumed"].values()),
            sum(before.values()) - sum(after.values()),
        )

    def test_automatic_rare_mining_has_a_daily_hard_cap(self):
        capture = self._capture("anxious_gear_swarm")
        creature_id = capture["creature_id"]
        self.service.feed(
            "u1", creature_id, "机械齿轮", 8, "平静", now=3_000.0
        )
        self.service.assign(
            "u1", creature_id, "mining", "平静", now=3_001.0
        )

        class AlwaysZero:
            @staticmethod
            def random():
                return 0.0

        result = self.service.settle(
            "u1",
            "平静",
            now=3_001.0 + 6 * WORK_CYCLE_SECONDS,
            rng=AlwaysZero(),
        )
        self.assertEqual(2, result["produced"].get("机械齿轮", 0))
        self.assertGreater(result["produced"].get("奇怪的矿石", 0), 0)

    def test_memory_project_consumes_duplicates_but_keeps_last_copy(self):
        inventory = self.store.get_inventory("u1")
        inventory.extend(
            ["一张模糊的照片"] * 7
            + ["一个完好的快递箱"] * 3
            + ["一缕普通的红色毛线"] * 3
        )
        self.store.replace_inventory("u1", inventory)
        result = self.service.upgrade_memory_corner(
            "u1", "伤感", now=2_000.0
        )
        self.assertEqual(1, result["level"])
        self.assertEqual(
            1,
            self.store.get_inventory("u1").count("一张模糊的照片"),
        )

    def test_saved_cooking_box_and_payload_are_consumed_together(self):
        dish_item = "料理·猫的报恩（烤鱼）"
        inventory = self.store.get_inventory("u1")
        inventory.append(dish_item)
        self.store.replace_inventory("u1", inventory)
        with self.store._lock, self.store.connection:
            self.store.connection.execute(
                "INSERT INTO cooking_saved_dishes"
                "(user_id,recipe_name,reward_payload) VALUES (?,?,?)",
                (
                    "u1", "猫的报恩（烤鱼）",
                    json.dumps({"favor": 99}, ensure_ascii=False),
                ),
            )
        self.service.record_capture_opportunity(
            "u1", "void_leviathan_larva", 5, now=2_000.0
        )
        capture = self.service.capture(
            "u1", "裂隙收容匣", now=2_001.0, rng=random.Random(1)
        )
        self.service.feed(
            "u1", capture["creature_id"], dish_item, 1, "平静", now=3_000.0
        )
        self.assertNotIn(dish_item, self.store.get_inventory("u1"))
        remaining = self.store.connection.execute(
            "SELECT COUNT(*) FROM cooking_saved_dishes "
            "WHERE user_id='u1' AND recipe_name='猫的报恩（烤鱼）'"
        ).fetchone()[0]
        self.assertEqual(0, remaining)

    def test_greenhouse_co_care_consumes_and_updates_both_sides_once(self):
        capture = self._capture(now=2_000.0)
        creature_id = capture["creature_id"]
        with self.store._lock, self.store.connection:
            self.store.connection.execute(
                "UPDATE rift_ranch_creatures SET resentment=12, loyalty=20 "
                "WHERE user_id=? AND creature_id=?",
                ("u1", creature_id),
            )
        inventory = self.store.get_inventory("u1")
        inventory.extend(["温顺的裂隙凝露", "星光凝露", "星光凝露", "星光凝露"])
        greenhouse = {
            "unlocked": True,
            "ecosystems": ["星尘花园"],
            "creatures": [{
                "id": 1,
                "name": "噬梦灵蝶",
                "ecosystem": "星尘花园",
                "mood": 70,
            }],
        }
        self.store.update_player(
            "u1",
            {"inventory": inventory, "dream_greenhouse": greenhouse},
            self.columns,
        )

        result = self.service.greenhouse_co_care(
            "u1", creature_id, "星光凝露", "平静", now=2_100.0
        )

        self.assertEqual(7.0, result["resentment"])
        self.assertEqual(21.0, result["loyalty"])
        inventory = self.store.get_inventory("u1")
        self.assertNotIn("温顺的裂隙凝露", inventory)
        self.assertEqual(0, inventory.count("星光凝露"))
        refreshed = self.service._attribute("u1", "dream_greenhouse", {})
        self.assertEqual(75, refreshed["creatures"][0]["mood"])

        with self.assertRaisesRegex(ValueError, "weekly"):
            self.service.greenhouse_co_care(
                "u1", creature_id, "星光凝露", "平静", now=2_101.0
            )
        self.assertEqual(7.0, self.service.snapshot("u1", now=2_102.0)["creatures"][0]["resentment"])

    def test_every_existing_mood_has_a_real_supervision_effect(self):
        self.assertEqual(
            {
                "开心", "平静", "困倦", "烦躁", "好奇", "伤感", "得意",
                "慵懒", "不安", "嫉妒", "愤怒", "撒娇", "满足", "期待",
            },
            set(MOOD_EFFECTS),
        )
        for mood, effect in MOOD_EFFECTS.items():
            with self.subTest(mood=mood):
                self.assertGreater(effect["efficiency"], 0)
                self.assertTrue(effect["line"])

    def test_plugin_handler_annotations_are_runtime_objects(self):
        plugin_source = (
            Path(__file__).resolve().parents[1] / "plugins" / "rift_ranch.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn(
            "from __future__ import annotations",
            plugin_source,
            "log_item_stats wraps NoneBot handlers; postponed annotations "
            "would make Matcher and Message resolve in the wrong module",
        )

    def test_long_ranch_views_use_forward_nodes_with_segmented_fallback(self):
        plugin_source = (
            Path(__file__).resolve().parents[1] / "plugins" / "rift_ranch.py"
        ).read_text(encoding="utf-8")
        self.assertIn("await bot.send_group_forward_msg(", plugin_source)
        self.assertIn("for section in sections:", plugin_source)
        self.assertIn("if len(creatures) < 2", plugin_source)
        self.assertIn("if len(owned_species) < 2", plugin_source)
        self.assertNotIn("年年只写见过之物的收容册", plugin_source)


if __name__ == "__main__":
    unittest.main()
