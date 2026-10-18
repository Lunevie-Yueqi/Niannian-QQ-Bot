import json
import tempfile
import unittest
import threading
from pathlib import Path

from common.sqlite_documents import Query, SQLiteDocumentStore


class SQLiteDocumentStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteDocumentStore(Path(self.temp.name) / "test.db")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_query_update_and_doc_id(self):
        table = self.store.table("marketplace")
        first = table.insert({"seller": "u1", "status": "active", "price": 10})
        table.insert({"seller": "u2", "status": "sold", "price": 20})
        found = table.search((Query().status == "active") & (Query().price < 15))
        self.assertEqual(first, found[0].doc_id)
        table.update({"status": "sold"}, doc_ids=[first])
        self.assertFalse(table.contains(Query().status == "active"))

    def test_legacy_json_import_is_not_exposed_at_runtime(self):
        self.assertFalse(hasattr(self.store, "import_tinydb_json"))

    def test_exists_and_remove(self):
        table = self.store.table("logs")
        table.insert({"message": "hello", "timestamp": 1})
        table.insert({"timestamp": 2})
        self.assertEqual(1, len(table.search(Query().message.exists())))
        removed = table.remove(Query().timestamp < 2)
        self.assertEqual(1, len(removed))

    def test_item_stat_increments_are_named_and_not_lost(self):
        threads = [threading.Thread(
            target=lambda: self.store.increment_item_stats({"星尘": {"produced": 1, "consumed": 2}})
        ) for _ in range(10)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        rows = self.store.table("item_stats").all()
        self.assertEqual(1, len(rows))
        self.assertEqual("星尘", rows[0]["name"])
        self.assertEqual(10, rows[0]["produced_count"])
        self.assertEqual(20, rows[0]["consumed_count"])

    def test_item_stat_increments_keep_a_bounded_daily_flow_history(self):
        self.store.increment_item_stats({
            "星尘": {"produced": 7, "consumed": 2},
        })
        row = self.store.table("item_stats").all()[0]
        self.assertEqual(1, len(row["daily_flow"]))
        flow = next(iter(row["daily_flow"].values()))
        self.assertEqual(7, flow["produced"])
        self.assertEqual(2, flow["consumed"])
        self.assertLessEqual(flow["first_ts"], flow["last_ts"])

    def test_player_transfer_totals_do_not_masquerade_as_new_output(self):
        self.store.increment_item_stats({
            "礼物": {
                "produced": 1,
                "consumed": 1,
                "recent_produced": 0,
                "recent_consumed": 0,
            },
        })
        row = self.store.table("item_stats").all()[0]
        self.assertEqual(1, row["produced_count"])
        self.assertEqual(1, row["consumed_count"])
        flow = next(iter(row["daily_flow"].values()))
        self.assertEqual(0, flow["produced"])
        self.assertEqual(0, flow["consumed"])
