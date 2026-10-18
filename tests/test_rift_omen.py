import datetime
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from common.rift_economy import plan_exploration_event
from common.sqlite_store import SQLiteStore
from plugins.rift_data import EQUIPMENT_STATS, MONSTERS
from plugins.rift_omen import (
    COLLECTOR_FLEE_TEXT,
    GLITCH_SPRITE_DEVOUR_TEXT,
    HELLFIRE_CHRONO_HEAVY_TEXT,
    OMEN_ARTISAN_FRAGMENT_THRESHOLD,
    OMEN_DIFFICULTY_MULTIPLIER,
    OMEN_REWARD_MULTIPLIER,
    ALLIANCE_SCENES,
    PACK_BEHAVIOR_PROFILES,
    PACK_PROFILES,
    RIVALRY_SCENES,
    WHISPERING_SHADOW_SWARM_TEXT,
    build_omen_encounter,
    is_omen_period,
    is_t4_or_higher,
    natural_omen_trigger,
)


class FixedRng:
    def __init__(self, roll=0.30, choose_index=0, use_maximum=True):
        self.roll = roll
        self.choose_index = choose_index
        self.use_maximum = use_maximum

    def random(self):
        return self.roll

    def randint(self, minimum, maximum):
        return maximum if self.use_maximum else minimum

    def choice(self, values):
        return list(values)[self.choose_index % len(values)]


class RiftOmenRuleTests(unittest.TestCase):
    def test_omen_period_is_the_whole_seventeen_to_nineteen_window(self):
        self.assertFalse(is_omen_period(datetime.datetime(2026, 8, 1, 16, 59, 59)))
        self.assertTrue(is_omen_period(datetime.datetime(2026, 8, 1, 17, 0, 0)))
        self.assertTrue(is_omen_period(datetime.datetime(2026, 8, 1, 18, 59, 59)))
        self.assertFalse(is_omen_period(datetime.datetime(2026, 8, 1, 19, 0, 0)))
        self.assertTrue(natural_omen_trigger(
            datetime.datetime(2026, 8, 1, 18, 0, 0), 0.499999
        ))
        self.assertFalse(natural_omen_trigger(
            datetime.datetime(2026, 8, 1, 18, 0, 0), 0.50
        ))
        self.assertFalse(natural_omen_trigger(
            datetime.datetime(2026, 8, 1, 2, 0, 0), 0.0
        ))

    def test_original_surge_stacks_after_omen_empowerment(self):
        self.assertEqual(2.0, OMEN_DIFFICULTY_MULTIPLIER)
        self.assertEqual(2.6, OMEN_DIFFICULTY_MULTIPLIER * 1.3)
        self.assertEqual(2.0, OMEN_REWARD_MULTIPLIER)

    def test_whispering_shadow_uses_its_own_twenty_to_thirty_pack(self):
        scene = build_omen_encounter(
            "whispering_shadow", MONSTERS, rng=FixedRng(roll=0.30)
        )
        self.assertEqual("pack", scene["kind"])
        self.assertEqual(30, scene["count"])
        self.assertEqual(WHISPERING_SHADOW_SWARM_TEXT, scene["text"])
        self.assertEqual(4, scene["loot_pool_multiplier"])
        self.assertGreater(scene["difficulty_multiplier"], 1.0)

    def test_group_counts_are_explicit_per_monster_not_difficulty_bands(self):
        self.assertEqual((20, 30), PACK_PROFILES["whispering_shadow"]["count"])
        self.assertEqual((2, 4), PACK_PROFILES["anxious_gear_swarm"]["count"])
        self.assertEqual((5, 9), PACK_PROFILES["moonlit_moth"]["count"])
        for profile in PACK_PROFILES.values():
            self.assertNotIn("difficulty_min", profile)
            self.assertNotIn("difficulty_max", profile)

    def test_each_pack_has_its_own_executable_formation_behavior(self):
        self.assertEqual(set(PACK_PROFILES), set(PACK_BEHAVIOR_PROFILES))
        self.assertEqual(
            len(PACK_PROFILES),
            len({behavior for behavior, _cohesion in PACK_BEHAVIOR_PROFILES.values()}),
        )
        for monster_id, (behavior, cohesion) in PACK_BEHAVIOR_PROFILES.items():
            scene = build_omen_encounter(
                monster_id, MONSTERS, rng=FixedRng(roll=0.30)
            )
            self.assertEqual(behavior, scene["pack_behavior"])
            self.assertEqual(cohesion, scene["pack_cohesion"])

    def test_locked_user_texts_remain_verbatim_assets(self):
        expected_hashes = (
            "f09363d8aa67cfd76708ae45f5e010c9631c50811503525d8f1556a7026f0dc6",
            "8087951e4cff8ec03eaafe2c7684207a37c66fa033b4eaa1eb1beaa337e58aaf",
            "f2a493eb6a3c22fe6770ca33846ded990d3bfc23520bea1f7f862893aa666fb6",
            "785f0ac735218ed70f5c1f7489497098101036be2c36897fca32798adc912de5",
        )
        actual_hashes = tuple(
            hashlib.sha256(text.encode("utf-8")).hexdigest()
            for text in (
                WHISPERING_SHADOW_SWARM_TEXT,
                GLITCH_SPRITE_DEVOUR_TEXT,
                HELLFIRE_CHRONO_HEAVY_TEXT,
                COLLECTOR_FLEE_TEXT,
            )
        )
        self.assertEqual(expected_hashes, actual_hashes)

    def test_every_authored_ecology_scene_references_real_monsters(self):
        referenced = set(PACK_PROFILES)
        referenced.update(
            monster_id
            for scene in (*ALLIANCE_SCENES, *RIVALRY_SCENES)
            for monster_id in scene["members"]
        )
        self.assertFalse(referenced - set(MONSTERS))

    def test_every_lens_restoration_stage_costs_five_thousand(self):
        source = (Path(__file__).parents[1] / "plugins" / "npc_artisan.py").read_text(
            encoding="utf-8"
        )
        stage_block = source.split("RIFT_LENS_COMMISSION_STAGES =", 1)[1].split(
            "RIFT_LENS_CHARGE_COSTS =", 1
        )[0]
        self.assertEqual(3, stage_block.count('"fragment_cost": 5000'))
        self.assertNotIn('"fragment_cost": 2000', stage_block)

    def test_t4_and_higher_forges_are_recognized(self):
        self.assertTrue(is_t4_or_higher("神罚之爪·天启", EQUIPMENT_STATS))
        self.assertTrue(is_t4_or_higher("誓约胜利之剑", EQUIPMENT_STATS))
        self.assertFalse(is_t4_or_higher("虚空漫游者大衣", EQUIPMENT_STATS))

    def test_normal_event_distribution_is_untouched(self):
        floor = {"monsters": ["m"]}
        self.assertEqual(("monster", "m"), plan_exploration_event(
            1, 1, floor, roll=0.69, choose=lambda values: values[0]
        ))
        self.assertEqual(("loot", None), plan_exploration_event(
            1, 1, floor, roll=0.70, choose=lambda values: values[0]
        ))
        self.assertEqual(("random_event", None), plan_exploration_event(
            1, 1, floor, roll=0.85, choose=lambda values: values[0]
        ))


class RiftOmenStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "omen.db"
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
            "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
            "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
            "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
            "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')"
        )
        connection.execute(
            "INSERT INTO users(id, inventory, extra_data) VALUES ('u1', '[]', '{}')"
        )
        connection.commit()
        connection.close()
        self.store = SQLiteStore(self.db_path)
        self.store.connection.execute(
            "CREATE TABLE IF NOT EXISTS document_records ("
            "table_name TEXT NOT NULL, doc_id INTEGER NOT NULL, data TEXT NOT NULL, "
            "revision INTEGER NOT NULL DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP, "
            "updated_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(table_name,doc_id))"
        )
        self.store.connection.commit()

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_fifty_thousand_paid_at_sinder_grants_one_consumable_charge(self):
        stages = [
            {"fragment_cost": 5000, "item_costs": {}}
            for _ in range(10)
        ]
        self.store.replace_inventory("u1", ["裂隙透视镜"])
        self.store.update_attributes(
            "u1", {"rift_floor": 15, "rift_fragments": 60000}
        )
        result = None
        for index in range(10):
            result = self.store.advance_rift_lens_commission(
                "u1",
                contribution_date=f"2026-08-{index + 1:02d}",
                min_floor=15,
                stages=stages,
                omen_threshold=OMEN_ARTISAN_FRAGMENT_THRESHOLD,
                omen_spent_at=1000.0 + index,
                omen_charge_duration=86400,
            )
        self.assertTrue(result["omen_heat"]["threshold_reached"])
        self.assertEqual(10000, self.store.get_attributes("u1")["rift_fragments"])
        charge = self.store.get_attributes("u1")["omen_mirror_charge"]
        self.assertEqual("artisan_forge_heat", charge["source"])

        first = self.store.consume_omen_mirror_charge("u1", now=1010.0)
        second = self.store.consume_omen_mirror_charge("u1", now=1011.0)
        self.assertTrue(first["consumed"])
        self.assertFalse(second["consumed"])

    def test_talisman_costs_are_atomic_and_cannot_be_paid_twice(self):
        self.store.update_attributes(
            "u1", {"rift_fragments": 3000, "omen_embers": 12}
        )
        crafted = self.store.settle_omen_talisman("u1", action="craft")
        self.assertTrue(crafted["owned"])
        self.assertEqual(0, crafted["omen_embers"])
        self.assertEqual(0, crafted["rift_fragments"])
        with self.assertRaisesRegex(ValueError, "already owned"):
            self.store.settle_omen_talisman("u1", action="craft")

    def test_omen_victory_commits_embers_and_ledger_together(self):
        result = self.store.settle_rift_exploration_combat(
            "u1",
            base_inventory=[],
            final_inventory=[],
            fragment_gain=0,
            item_durability={},
            exploring_floor=1,
            first_reward_candidates={},
            danger_reduction=0,
            omen_ember_gain=2,
            settlement_key="rift_omen_test",
        )
        self.assertEqual(2, result["omen_embers"])
        self.assertEqual(2, self.store.get_attributes("u1")["omen_embers"])
        ledger = self.store.connection.execute(
            "SELECT delta, balance_after, reason FROM asset_ledger "
            "WHERE user_id='u1' AND asset_type='omen_embers'"
        ).fetchone()
        self.assertEqual((2, 2, "rift_omen_victory"), tuple(ledger))

    def test_ember_balance_has_a_direct_query_and_post_commit_receipt(self):
        root = Path(__file__).resolve().parents[1]
        artisan = (root / "plugins" / "npc_artisan.py").read_text(encoding="utf-8")
        exploration = (root / "plugins" / "rift_exploration.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"逢魔之烬", "查看逢魔之烬"', artisan)
        self.assertIn("settlement['omen_embers']", exploration)


if __name__ == "__main__":
    unittest.main()
