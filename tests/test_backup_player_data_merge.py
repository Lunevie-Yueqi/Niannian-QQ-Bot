import json
import sqlite3
import tempfile
import unittest
from pathlib import Path


class BackupPlayerDataMergeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.target = self.root / "target.db"
        self.backups = self.root / "backups"
        self._create_source()
        self._create_target()

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def _encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    def _create_source(self):
        connection = sqlite3.connect(self.source / "userdata_v5.db")
        connection.execute(
            "CREATE TABLE users ("
            "id TEXT PRIMARY KEY, fish_count INTEGER, favorability INTEGER, inventory TEXT, "
            "bank_savings TEXT, weekly_fish_gain INTEGER, weekly_fish_loss INTEGER, "
            "flower_pot TEXT, item_durability TEXT, poke_count INTEGER, unlocked_titles TEXT, "
            "custom_title TEXT, last_ai_action_time REAL, user_profile TEXT, memories TEXT, "
            "extra_data TEXT)"
        )
        connection.execute(
            "INSERT INTO users VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "u1", 25, 8, self._encode(["新道具"]),
                self._encode({"balance": 12, "last_interest_date": "2026-07-22"}),
                7, 3, self._encode({"item_name": None}), self._encode({}), 2,
                self._encode(["现有称号"]), "现有称号", 123.0, "新档案", self._encode([]),
                self._encode({
                    "active_buffs": [{"name": "新 Buff", "uses": 2}],
                    "progress": 9,
                    "source_only": True,
                }),
            ),
        )
        connection.commit()
        connection.close()

        payload = {
            "users": {"1": {"id": "u1", "fish_count": -999}},
            "groups": {"1": {"id": "test-group", "investments": {"神殿": 20}, "shrine_buff_votes": {"u1": "A"}}},
            "chat_logs": {"100": {"user_id": "u1", "group_id": "test-group", "message": "新消息", "timestamp": 10}},
            "marketplace": {"2": {"seller_id": "u1", "item_name": "新道具", "quantity": 1, "status": "active"}},
            "server_stats": {
                "8": {"id": "niannian_vault_core", "niannian_piggy_bank": 17, "niannian_piggy_bank_sources": {"玩家消费": 12}},
                "9": {"id": "top_secret_shop", "date": "2026-07-22", "stock": {"鱼饵": 2}},
            },
        }
        (self.source / "userdata.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )

    def _create_target(self):
        connection = sqlite3.connect(self.target)
        connection.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY, fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0,
                inventory TEXT DEFAULT '[]', bank_savings TEXT DEFAULT '{}',
                weekly_fish_gain INTEGER DEFAULT 0, weekly_fish_loss INTEGER DEFAULT 0,
                flower_pot TEXT DEFAULT '{}', item_durability TEXT DEFAULT '{}', poke_count INTEGER DEFAULT 0,
                unlocked_titles TEXT DEFAULT '[]', custom_title TEXT DEFAULT '', last_ai_action_time REAL DEFAULT 0,
                user_profile TEXT DEFAULT '', memories TEXT DEFAULT '[]', extra_data TEXT DEFAULT '{}'
            );
            CREATE TABLE user_inventory (user_id TEXT, position INTEGER, item_name TEXT, PRIMARY KEY(user_id,position));
            CREATE TABLE user_buff_state (user_id TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE user_buffs (user_id TEXT, position INTEGER, payload TEXT, PRIMARY KEY(user_id,position));
            CREATE TABLE user_attributes (
                user_id TEXT, attribute_key TEXT, value TEXT, revision INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(user_id,attribute_key)
            );
            CREATE TABLE asset_ledger (
                entry_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, asset_type TEXT, delta INTEGER,
                balance_after INTEGER, reason TEXT, metadata TEXT DEFAULT '{}', created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE document_records (
                table_name TEXT, doc_id INTEGER, data TEXT, revision INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(table_name,doc_id)
            );
            CREATE TABLE data_imports (
                source TEXT PRIMARY KEY, source_size INTEGER, imported_at TEXT DEFAULT CURRENT_TIMESTAMP, details TEXT
            );
            CREATE TABLE server_stats (id TEXT PRIMARY KEY, data TEXT NOT NULL DEFAULT '{}');
            CREATE TABLE vault_ledger (
                entry_id INTEGER PRIMARY KEY AUTOINCREMENT, delta INTEGER, balance_after INTEGER,
                source TEXT, metadata TEXT DEFAULT '{}', created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE niannian_pets (item_key TEXT PRIMARY KEY, pet_name TEXT);
            """
        )
        connection.execute(
            "INSERT INTO users(id,fish_count,favorability,bank_savings) VALUES ('u1',10,5,?)",
            (self._encode({"balance": 5}),),
        )
        connection.execute("INSERT INTO user_inventory VALUES ('u1',0,'旧道具')")
        connection.execute("INSERT INTO user_buff_state VALUES ('u1',4)")
        connection.execute("INSERT INTO user_buffs VALUES ('u1',0,?)", (self._encode({"name": "旧 Buff"}),))
        connection.executemany(
            "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES ('u1',?,?)",
            [("progress", self._encode(1)), ("target_only", self._encode("保留"))],
        )
        connection.execute(
            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) VALUES ('u1','fish_count',10,10,'opening_balance')"
        )
        connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('groups',1,?)",
            (self._encode({"id": "test-group", "investments": {"神殿": 10}, "investment_stage": 2, "active_buffs": [{"name": "永久祝福"}]}),),
        )
        connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',9,?)",
            (self._encode({"id": "top_secret_shop", "date": "2026-07-18", "stock": {}, "target_only": True}),),
        )
        connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (self._encode({"id": "niannian_vault_core", "niannian_piggy_bank": 5, "target_only": True}),),
        )
        connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (self._encode({"mood_lock_until": 999, "current_mood": "锁定"}),),
        )
        connection.execute("INSERT INTO niannian_pets VALUES ('pet-1','保留宠物')")
        connection.commit()
        connection.close()

    def test_merge_uses_source_sqlite_users_and_preserves_new_target_state(self):
        from maintenance.merge_backup_player_data import merge_backup_player_data

        source_hashes = {
            path.name: path.read_bytes()
            for path in (self.source / "userdata_v5.db", self.source / "userdata.json")
        }
        report = merge_backup_player_data(self.source, self.target, self.backups, apply=True)

        connection = sqlite3.connect(self.target)
        connection.row_factory = sqlite3.Row
        user = connection.execute("SELECT * FROM users WHERE id='u1'").fetchone()
        self.assertEqual(25, user["fish_count"])
        self.assertEqual(12, json.loads(user["bank_savings"])["balance"])
        self.assertEqual(["新道具"], [r[0] for r in connection.execute(
            "SELECT item_name FROM user_inventory WHERE user_id='u1' ORDER BY position"
        )])
        attributes = {
            row[0]: json.loads(row[1]) for row in connection.execute(
                "SELECT attribute_key,value FROM user_attributes WHERE user_id='u1'"
            )
        }
        self.assertEqual(9, attributes["progress"])
        self.assertTrue(attributes["source_only"])
        self.assertEqual("保留", attributes["target_only"])
        buffs = [json.loads(r[0]) for r in connection.execute(
            "SELECT payload FROM user_buffs WHERE user_id='u1' ORDER BY position"
        )]
        self.assertEqual([{"name": "新 Buff", "uses": 2}], buffs)
        self.assertEqual(5, connection.execute(
            "SELECT revision FROM user_buff_state WHERE user_id='u1'"
        ).fetchone()[0])

        ledgers = connection.execute(
            "SELECT asset_type,delta,balance_after,reason FROM asset_ledger WHERE reason='backup_player_data_merge' ORDER BY entry_id"
        ).fetchall()
        self.assertEqual(
            [("fish_count", 15, 25, "backup_player_data_merge"), ("bank_balance", 7, 12, "backup_player_data_merge")],
            [tuple(row) for row in ledgers],
        )
        group = json.loads(connection.execute(
            "SELECT data FROM document_records WHERE table_name='groups' AND doc_id=1"
        ).fetchone()[0])
        self.assertEqual({"神殿": 20}, group["investments"])
        self.assertEqual(2, group["investment_stage"])
        self.assertEqual([{"name": "永久祝福"}], group["active_buffs"])
        secret_shop = json.loads(connection.execute(
            "SELECT data FROM document_records WHERE table_name='server_stats' AND doc_id=9"
        ).fetchone()[0])
        self.assertEqual("2026-07-22", secret_shop["date"])
        self.assertTrue(secret_shop["target_only"])
        self.assertEqual(1, connection.execute(
            "SELECT COUNT(*) FROM document_records WHERE table_name='chat_logs' AND doc_id=100"
        ).fetchone()[0])
        self.assertEqual(1, connection.execute(
            "SELECT COUNT(*) FROM document_records WHERE table_name='marketplace' AND doc_id=2"
        ).fetchone()[0])

        vault = json.loads(connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(17, vault["niannian_piggy_bank"])
        self.assertTrue(vault["target_only"])
        self.assertEqual((12, 17, "backup_player_data_merge"), tuple(connection.execute(
            "SELECT delta,balance_after,source FROM vault_ledger ORDER BY entry_id DESC LIMIT 1"
        ).fetchone()))
        runtime = json.loads(connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertEqual(999, runtime["mood_lock_until"])
        self.assertEqual(1, connection.execute("SELECT COUNT(*) FROM niannian_pets").fetchone()[0])
        self.assertEqual("ok", connection.execute("PRAGMA integrity_check").fetchone()[0])
        connection.close()

        self.assertEqual(1, report.players_changed)
        self.assertTrue(report.backup_path.exists())
        for name, content in source_hashes.items():
            self.assertEqual(content, (self.source / name).read_bytes())

    def test_repeating_merge_does_not_duplicate_documents_or_ledgers(self):
        from maintenance.merge_backup_player_data import merge_backup_player_data

        merge_backup_player_data(self.source, self.target, self.backups, apply=True)
        merge_backup_player_data(self.source, self.target, self.backups, apply=True)
        connection = sqlite3.connect(self.target)
        self.assertEqual(1, connection.execute(
            "SELECT COUNT(*) FROM document_records WHERE table_name='chat_logs' AND doc_id=100"
        ).fetchone()[0])
        self.assertEqual(2, connection.execute(
            "SELECT COUNT(*) FROM asset_ledger WHERE reason='backup_player_data_merge'"
        ).fetchone()[0])
        self.assertEqual(1, connection.execute(
            "SELECT COUNT(*) FROM vault_ledger WHERE source='backup_player_data_merge'"
        ).fetchone()[0])
        connection.close()

    def test_dry_run_and_invalid_source_never_modify_target(self):
        from maintenance.merge_backup_player_data import MergeValidationError, merge_backup_player_data

        before = self.target.read_bytes()
        report = merge_backup_player_data(self.source, self.target, self.backups, apply=False)
        self.assertEqual(before, self.target.read_bytes())
        self.assertIsNone(report.backup_path)

        source_db = sqlite3.connect(self.source / "userdata_v5.db")
        source_db.execute("UPDATE users SET fish_count=-1 WHERE id='u1'")
        source_db.commit()
        source_db.close()
        with self.assertRaises(MergeValidationError):
            merge_backup_player_data(self.source, self.target, self.backups, apply=True)
        self.assertEqual(before, self.target.read_bytes())


if __name__ == "__main__":
    unittest.main()
