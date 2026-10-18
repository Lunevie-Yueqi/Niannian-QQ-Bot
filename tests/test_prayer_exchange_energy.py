import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from common.sqlite_store import SQLiteStore, prayer_exchange_energy_snapshot


class PrayerExchangeEnergyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "prayer-energy.db"
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
            "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
            "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
            "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
            "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')"
        )
        connection.execute(
            "INSERT INTO users(id,inventory,extra_data) VALUES (?,?,?)",
            (
                "u1",
                json.dumps(["测试材料", "测试材料"], ensure_ascii=False),
                "{}",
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
        self.store.close()
        self.temp.cleanup()

    def exchange(self, *, cost, now):
        return self.store.commit_prayer_exchange(
            "u1",
            self.columns,
            consume_item="测试材料",
            consume_quantity=1,
            reward_item="星穹祈愿札",
            reward_quantity=1,
            energy_cost=cost,
            energy_capacity=40,
            recovery_seconds=3 * 60 * 60,
            now=now,
        )

    def test_existing_player_starts_full_and_exchange_is_atomic(self):
        result = self.exchange(cost=10, now=1_000_000)
        self.assertEqual("ok", result["status"])
        self.assertEqual(30, result["energy"])
        self.assertEqual(
            ["测试材料", "星穹祈愿札"],
            self.store.get_inventory("u1"),
        )
        attributes = self.store.get_attributes("u1")
        self.assertEqual(30, attributes["prayer_exchange_energy"])
        self.assertEqual(1_000_000, attributes["prayer_exchange_energy_updated_at"])

    def test_insufficient_energy_keeps_every_item_unchanged(self):
        self.store.update_attributes(
            "u1",
            {
                "prayer_exchange_energy": 9,
                "prayer_exchange_energy_updated_at": 1_000_000,
            },
        )
        before = self.store.get_inventory("u1")
        result = self.exchange(cost=10, now=1_000_000)
        self.assertEqual("insufficient_energy", result["status"])
        self.assertEqual(9, result["energy"])
        self.assertEqual(before, self.store.get_inventory("u1"))

    def test_recovery_is_one_point_per_three_hours_and_keeps_partial_time(self):
        snapshot = prayer_exchange_energy_snapshot(
            20,
            1_000_000,
            now=1_000_000 + 6 * 60 * 60 + 60,
            capacity=40,
            recovery_seconds=3 * 60 * 60,
        )
        self.assertEqual(22, snapshot["energy"])
        self.assertEqual(1_000_000 + 6 * 60 * 60, snapshot["updated_at"])
        self.assertEqual(1_000_000 + 9 * 60 * 60, snapshot["next_recovery_at"])

    def test_full_energy_does_not_bank_overflow_recovery(self):
        self.store.update_attributes(
            "u1",
            {
                "prayer_exchange_energy": 40,
                "prayer_exchange_energy_updated_at": 1,
            },
        )
        result = self.exchange(cost=1, now=1_000_000)
        self.assertEqual(39, result["energy"])
        self.assertEqual(1_000_000, result["updated_at"])
        self.assertEqual(1_000_000 + 3 * 60 * 60, result["next_recovery_at"])

    def test_two_simultaneous_exchanges_cannot_spend_the_same_energy(self):
        self.store.update_attributes(
            "u1",
            {
                "prayer_exchange_energy": 10,
                "prayer_exchange_energy_updated_at": 1_000_000,
            },
        )
        barrier = threading.Barrier(3)
        results = []

        def run_exchange():
            barrier.wait()
            results.append(self.exchange(cost=10, now=1_000_000))

        threads = [threading.Thread(target=run_exchange) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()

        self.assertEqual(
            ["insufficient_energy", "ok"],
            sorted(result["status"] for result in results),
        )
        self.assertEqual(
            ["测试材料", "星穹祈愿札"],
            self.store.get_inventory("u1"),
        )

    def test_lottery_declares_the_approved_scheme_b_values(self):
        source = (Path(__file__).parents[1] / "plugins" / "lottery.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("PRAYER_EXCHANGE_ENERGY_CAPACITY = 40", source)
        self.assertIn("PRAYER_EXCHANGE_ENERGY_RECOVERY_SECONDS = 3 * 60 * 60", source)
        self.assertIn("ORDINARY_PRAYER_SLIP: 1", source)
        self.assertIn("CELESTIAL_PRAYER_SLIP: 10", source)
        self.assertIn("result = commit_prayer_exchange(", source)


if __name__ == "__main__":
    unittest.main()
