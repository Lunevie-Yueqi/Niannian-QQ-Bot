import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from common.interaction_repository import (
    InteractionRepository,
    should_log_chat_message,
)
from common.sqlite_store import SQLiteStore


class InteractionRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "test.db"
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
            "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
            "user_profile TEXT DEFAULT '', bank_savings TEXT DEFAULT '{}', "
            "flower_pot TEXT DEFAULT '{}', unlocked_titles TEXT DEFAULT '[]', "
            "weekly_fish_gain INTEGER DEFAULT 0, weekly_fish_loss INTEGER DEFAULT 0, "
            "extra_data TEXT DEFAULT '{}')"
        )
        connection.executemany(
            "INSERT INTO users(id,user_profile) VALUES (?,?)",
            [("u1", "一号档案"), ("u2", "二号档案")],
        )
        connection.commit()
        connection.close()
        self.store = SQLiteStore(self.db_path)
        self.repo = InteractionRepository(self.store)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_slash_commands_remain_excluded_by_design(self):
        self.assertFalse(should_log_chat_message("/钓鱼"))
        self.assertFalse(should_log_chat_message("   /签到"))
        self.assertTrue(should_log_chat_message("今天去钓鱼吗"))
        event_id = self.repo.record_chat_event({
            "event_key": "slash", "group_id": "g1", "user_id": "u1",
            "display_name": "一号", "message_text": "/钓鱼", "created_ts": 1,
        })
        self.assertEqual(0, event_id)
        self.assertEqual([], self.repo.list_chat_events(group_id="g1"))

    def test_structured_chat_event_is_idempotent_and_keeps_attribution(self):
        event = {
            "event_key": "qq:g1:100", "platform_message_id": "100",
            "group_id": "g1", "user_id": "u1", "display_name": "同名",
            "message_text": "回复你了", "segments": [{"type": "text"}],
            "reply_to_message_id": "99", "mentioned_user_ids": ["u2"],
            "created_ts": 1000.0,
        }
        first = self.repo.record_chat_event(event)
        second = self.repo.record_chat_event(event)
        self.assertEqual(first, second)
        rows = self.repo.list_chat_events(group_id="g1", since_ts=0)
        self.assertEqual(1, len(rows))
        self.assertEqual("u1", rows[0]["user_id"])
        self.assertEqual("99", rows[0]["reply_to_message_id"])
        self.assertEqual(["u2"], rows[0]["mentioned_user_ids"])

    def test_profiles_are_returned_by_uid_even_when_names_match(self):
        profiles = self.repo.get_profiles(["u1", "u2"])
        self.assertEqual("一号档案", profiles["u1"])
        self.assertEqual("二号档案", profiles["u2"])

    def test_latest_interaction_is_group_scoped(self):
        self.repo.record_interaction("g1", "u1", "甲", "chat", created_ts=10)
        self.repo.record_interaction("g2", "u2", "乙", "feed", created_ts=20)
        self.assertEqual("u1", self.repo.latest_interaction("g1")["user_id"])
        self.assertEqual("u2", self.repo.latest_interaction("g2")["user_id"])

    def test_memory_recall_filters_expired_and_keeps_layers(self):
        self.repo.add_memory(
            "u1", "g1", "fact", "永久事实", source="achievement",
            importance=100, confidence=1.0, permanent=True, created_ts=10,
        )
        self.repo.add_memory(
            "u1", "g1", "impression", "过期印象", source="chat",
            importance=20, confidence=.5, expires_ts=50, created_ts=20,
        )
        memories = self.repo.recall_memories("u1", "g1", now=100, limit=10)
        self.assertEqual(["永久事实"], [row["content"] for row in memories])

    def test_memory_cursor_advances_per_user(self):
        self.repo.set_memory_cursor("u1", 12)
        self.repo.set_memory_cursor("u2", 7)
        self.assertEqual(12, self.repo.get_memory_cursor("u1"))
        self.assertEqual(7, self.repo.get_memory_cursor("u2"))

    def test_pending_memory_users_are_selected_by_their_own_cursor(self):
        for key, uid in (("e1", "u1"), ("e2", "u2")):
            self.repo.record_chat_event({
                "event_key": key, "group_id": "g1", "user_id": uid,
                "display_name": uid, "message_text": "消息", "created_ts": 10,
            })
        first_event = self.repo.list_chat_events(user_id="u1")[0]["event_id"]
        self.repo.set_memory_cursor("u1", first_event)
        self.assertEqual(["u2"], self.repo.pending_memory_users())

    def test_profile_compare_and_swap_does_not_overwrite_newer_profile(self):
        self.assertTrue(self.repo.update_profile_if_matches("u1", "一号档案", "压缩档案"))
        self.assertFalse(self.repo.update_profile_if_matches("u1", "一号档案", "旧任务覆盖"))
        self.assertEqual("压缩档案", self.repo.get_profiles(["u1"])["u1"])

    def test_legacy_memory_backfill_keeps_original_type_as_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            connection = sqlite3.connect(path)
            connection.execute(
                "CREATE TABLE users (id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
                "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
                "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
                "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
                "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}', "
                "memories TEXT DEFAULT '[]')"
            )
            connection.execute(
                "INSERT INTO users(id,memories) VALUES (?,?)",
                ("legacy", json.dumps([{
                    "type": "achievement", "content": "旧成就",
                    "timestamp": 10, "expires_at": 20,
                }], ensure_ascii=False)),
            )
            connection.commit()
            connection.close()
            store = SQLiteStore(path)
            try:
                row = store.connection.execute(
                    "SELECT memory_kind,source,permanent FROM memory_records "
                    "WHERE user_id='legacy'"
                ).fetchone()
                self.assertEqual(("fact", "legacy_memory:achievement", 1), tuple(row))
            finally:
                store.close()

    def test_new_profile_impression_expires_the_previous_profile_snapshot(self):
        self.repo.add_memory(
            "u1", "", "impression", "旧档案", source="profile_compression",
            expires_ts=1000, created_ts=10,
        )
        self.repo.add_memory(
            "u1", "", "impression", "新档案", source="profile_compression",
            expires_ts=1000, created_ts=20,
        )
        recalled = self.repo.recall_memories("u1", now=30, limit=10)
        self.assertEqual(["新档案"], [row["content"] for row in recalled])


if __name__ == "__main__":
    unittest.main()
