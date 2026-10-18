"""独立于配置和 NoneBot 的 SQLite 全局状态仓储。"""
from __future__ import annotations

import json
import sqlite3
import threading
import datetime
import time
import random
import re
import hashlib
from pathlib import Path
from typing import Any


class ServerStateRepository:
    def __init__(self, database: str | Path):
        self._lock = threading.RLock()
        self.connection = sqlite3.connect(str(database), check_same_thread=False, timeout=30)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        with self.connection:
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
                "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS server_stats (id TEXT PRIMARY KEY, data TEXT NOT NULL DEFAULT '{}')"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS vault_ledger ("
                "entry_id INTEGER PRIMARY KEY AUTOINCREMENT, delta INTEGER NOT NULL, "
                "balance_after INTEGER NOT NULL, source TEXT NOT NULL, "
                "metadata TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_life_events ("
                "event_id INTEGER PRIMARY KEY AUTOINCREMENT, item_key TEXT NOT NULL, "
                "item_name TEXT NOT NULL, category TEXT NOT NULL, cost INTEGER NOT NULL CHECK(cost >= 0), "
                "decision_reason TEXT NOT NULL, mood TEXT NOT NULL, metadata TEXT NOT NULL DEFAULT '{}', "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            self.connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_niannian_life_events_time "
                "ON niannian_life_events(event_id DESC)"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_possessions ("
                "item_key TEXT PRIMARY KEY, item_name TEXT NOT NULL, category TEXT NOT NULL, "
                "acquired_event_id INTEGER NOT NULL, metadata TEXT NOT NULL DEFAULT '{}', "
                "acquired_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "FOREIGN KEY(acquired_event_id) REFERENCES niannian_life_events(event_id))"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_life_catalog ("
                "item_key TEXT PRIMARY KEY, item_name TEXT NOT NULL, category TEXT NOT NULL, "
                "cost INTEGER NOT NULL CHECK(cost > 0), durable INTEGER NOT NULL DEFAULT 0, "
                "requires_pet INTEGER NOT NULL DEFAULT 0, metadata TEXT NOT NULL DEFAULT '{}', "
                "discovered_by TEXT NOT NULL DEFAULT 'seed', active INTEGER NOT NULL DEFAULT 1, "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_life_decisions ("
                "decision_date TEXT NOT NULL, period TEXT NOT NULL, decision_type TEXT NOT NULL, "
                "reason TEXT NOT NULL, event_id INTEGER, mood TEXT NOT NULL, "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "PRIMARY KEY(decision_date,period), "
                "FOREIGN KEY(event_id) REFERENCES niannian_life_events(event_id))"
            )
            # 迁移 6 每天只允许一次购买；迁移 7 改为早晨、午间和睡前分别决策。
            # 删除旧限制表，避免两套时段规则同时存在。
            
            self.connection.execute("DROP TABLE IF EXISTS niannian_life_purchase_days")
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_pets ("
                "item_key TEXT PRIMARY KEY, pet_name TEXT NOT NULL, species TEXT NOT NULL, "
                "health INTEGER NOT NULL DEFAULT 100, happiness INTEGER NOT NULL DEFAULT 100, "
                "status TEXT NOT NULL DEFAULT 'living', last_care_date TEXT, "
                "adopted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, died_at TEXT, cause TEXT)"
            )
            pet_columns = {
                row[1] for row in self.connection.execute(
                    "PRAGMA table_info(niannian_pets)"
                ).fetchall()
            }
            if "condition" not in pet_columns:
                self.connection.execute(
                    "ALTER TABLE niannian_pets ADD COLUMN condition TEXT NOT NULL DEFAULT 'healthy'"
                )
            if "illness_severity" not in pet_columns:
                self.connection.execute(
                    "ALTER TABLE niannian_pets ADD COLUMN illness_severity INTEGER NOT NULL DEFAULT 0"
                )
            if "condition_since" not in pet_columns:
                self.connection.execute(
                    "ALTER TABLE niannian_pets ADD COLUMN condition_since TEXT"
                )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_pet_lifecycle_days ("
                "process_date TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_pet_interactions ("
                "interaction_id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "interaction_date TEXT NOT NULL, user_id TEXT NOT NULL, "
                "item_key TEXT NOT NULL, action TEXT NOT NULL, "
                "health_before INTEGER NOT NULL, health_after INTEGER NOT NULL, "
                "happiness_before INTEGER NOT NULL, happiness_after INTEGER NOT NULL, "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "UNIQUE(interaction_date,user_id,item_key,action), "
                "FOREIGN KEY(item_key) REFERENCES niannian_pets(item_key))"
            )
            self.connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_niannian_pet_interactions_recent "
                "ON niannian_pet_interactions(interaction_id DESC)"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_pet_progress ("
                "item_key TEXT PRIMARY KEY, bond_xp INTEGER NOT NULL DEFAULT 0, "
                "training_xp INTEGER NOT NULL DEFAULT 0, trait TEXT NOT NULL, "
                "favorite_food TEXT NOT NULL, expedition_count INTEGER NOT NULL DEFAULT 0, "
                "FOREIGN KEY(item_key) REFERENCES niannian_pets(item_key))"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_pet_training_days ("
                "training_date TEXT NOT NULL, user_id TEXT NOT NULL, "
                "item_key TEXT NOT NULL, trick_name TEXT NOT NULL, "
                "xp_gain INTEGER NOT NULL, bond_gain INTEGER NOT NULL, "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "PRIMARY KEY(training_date,user_id,item_key), "
                "FOREIGN KEY(item_key) REFERENCES niannian_pets(item_key))"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_pet_treatments ("
                "treatment_date TEXT NOT NULL, user_id TEXT NOT NULL, "
                "item_key TEXT NOT NULL, medicine TEXT NOT NULL, success INTEGER NOT NULL, "
                "health_before INTEGER NOT NULL, health_after INTEGER NOT NULL, "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "PRIMARY KEY(treatment_date,user_id,item_key), "
                "FOREIGN KEY(item_key) REFERENCES niannian_pets(item_key))"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS niannian_pet_expeditions ("
                "week_key TEXT NOT NULL, item_key TEXT NOT NULL, user_id TEXT NOT NULL, "
                "route_id TEXT NOT NULL, costs TEXT NOT NULL DEFAULT '{}', "
                "rewards TEXT NOT NULL DEFAULT '{}', "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "PRIMARY KEY(week_key,user_id,item_key), "
                "FOREIGN KEY(item_key) REFERENCES niannian_pets(item_key))"
            )
            # 旧表把“年年的全服共享宠物”误做成了全服每周只能远足一次，
            # 导致同周内只有最先操作的一名玩家能参与。保留全部历史记录，
            # 只把周期限制改为“每位玩家、每只宠物、每周一次”。
            expedition_pk = [
                row[1]
                for row in sorted(
                    self.connection.execute(
                        "PRAGMA table_info(niannian_pet_expeditions)"
                    ).fetchall(),
                    key=lambda value: int(value[5]) or 99,
                )
                if int(row[5]) > 0
            ]
            if expedition_pk != ["week_key", "user_id", "item_key"]:
                self.connection.execute(
                    "ALTER TABLE niannian_pet_expeditions "
                    "RENAME TO niannian_pet_expeditions_legacy"
                )
                self.connection.execute(
                    "CREATE TABLE niannian_pet_expeditions ("
                    "week_key TEXT NOT NULL, item_key TEXT NOT NULL, user_id TEXT NOT NULL, "
                    "route_id TEXT NOT NULL, costs TEXT NOT NULL DEFAULT '{}', "
                    "rewards TEXT NOT NULL DEFAULT '{}', "
                    "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                    "PRIMARY KEY(week_key,user_id,item_key), "
                    "FOREIGN KEY(item_key) REFERENCES niannian_pets(item_key))"
                )
                self.connection.execute(
                    "INSERT OR IGNORE INTO niannian_pet_expeditions"
                    "(week_key,item_key,user_id,route_id,costs,rewards,created_at) "
                    "SELECT week_key,item_key,user_id,route_id,costs,rewards,created_at "
                    "FROM niannian_pet_expeditions_legacy"
                )
                self.connection.execute(
                    "DROP TABLE niannian_pet_expeditions_legacy"
                )
            seed_catalog = [
                ("grilled_saury", "一小袋鱼干", "食物", 120, 0, 0, "{}"),
                ("dried_bonito_box", "鲣鱼干礼盒", "食物", 180, 0, 0, "{}"),
                ("strawberry_cake", "草莓奶油小蛋糕", "食物", 220, 0, 0, "{}"),
                ("warm_goat_milk", "一瓶温热羊奶", "食物", 80, 0, 0, "{}"),
                ("star_hairpin", "星星发卡", "衣物", 360, 1, 0, "{}"),
                ("moon_scarf", "月纹小围巾", "衣物", 520, 1, 0, "{}"),
                ("paw_pajamas", "猫爪连帽睡衣", "衣物", 880, 1, 0, "{}"),
                ("navy_cape", "深蓝色短斗篷", "衣物", 1200, 1, 0, "{}"),
                ("adopt_tuanzi", "收养流浪猫“团子”", "宠物", 1500, 1, 0,
                 '{"pet_name":"团子","species":"流浪猫"}'),
                ("adopt_turtle", "收养小乌龟“慢慢”", "宠物", 900, 1, 0,
                 '{"pet_name":"慢慢","species":"小乌龟"}'),
                ("pet_food", "给宠物补充口粮", "宠物日常", 160, 0, 1, "{}"),
                ("pet_toy", "给宠物买新玩具", "宠物日常", 240, 0, 1, "{}"),
                ("pet_checkup", "带宠物做健康检查", "宠物日常", 420, 0, 1, "{}"),
            ]
            self.connection.executemany(
                "INSERT OR IGNORE INTO niannian_life_catalog("
                "item_key,item_name,category,cost,durable,requires_pet,metadata) "
                "VALUES (?,?,?,?,?,?,?)", seed_catalog,
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO schema_migrations(version,name) VALUES "
                "(6,'niannian_autonomous_life_memory')"
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO schema_migrations(version,name) VALUES "
                "(7,'niannian_life_periods_catalog_and_pets')"
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO schema_migrations(version,name) VALUES "
                "(13,'niannian_pet_player_interactions')"
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO schema_migrations(version,name) VALUES "
                "(16,'per_player_pet_expeditions')"
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO schema_migrations(version,name) VALUES "
                "(18,'pet_illness_treatment_and_material_feeding')"
            )

    @staticmethod
    def _json_default(value: Any) -> Any:
        if isinstance(value, datetime.datetime):
            return {"__type__": "datetime", "value": value.isoformat()}
        if isinstance(value, datetime.date):
            return {"__type__": "date", "value": value.isoformat()}
        raise TypeError(f"unsupported state value: {type(value).__name__}")

    @staticmethod
    def _json_hook(value: dict[str, Any]) -> Any:
        if value.get("__type__") == "datetime":
            return datetime.datetime.fromisoformat(value["value"])
        if value.get("__type__") == "date":
            return datetime.date.fromisoformat(value["value"])
        return value

    @classmethod
    def _decode(cls, raw: str) -> dict[str, Any]:
        value = json.loads(raw, object_hook=cls._json_hook)
        legacy_datetime = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$")

        def restore(item: Any) -> Any:
            if isinstance(item, dict):
                return {key: restore(child) for key, child in item.items()}
            if isinstance(item, list):
                return [restore(child) for child in item]
            if isinstance(item, str) and legacy_datetime.match(item):
                try:
                    return datetime.datetime.fromisoformat(item)
                except ValueError:
                    return item
            return item

        value = restore(value)
        return value if isinstance(value, dict) else {}

    @classmethod
    def _encode(cls, value: dict[str, Any]) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=cls._json_default)

    def get(self, state_id: str) -> dict[str, Any]:
        with self._lock:
            row = self.connection.execute("SELECT data FROM server_stats WHERE id = ?", (state_id,)).fetchone()
            if not row:
                return {}
            try:
                return self._decode(row[0])
            except (TypeError, ValueError):
                return {}

    def set_field(self, state_id: str, key: str, value: Any) -> None:
        with self._lock, self.connection:
            state = self.get(state_id)
            state[key] = value
            self.connection.execute(
                "INSERT INTO server_stats(id, data) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET data = excluded.data",
                (state_id, self._encode(state)),
            )

    def delete_field(self, state_id: str, key: str) -> bool:
        """立即持久化顶层字段的删除。"""
        with self._lock, self.connection:
            state = self.get(state_id)
            if key not in state:
                return False
            del state[key]
            self.connection.execute(
                "INSERT INTO server_stats(id,data) VALUES (?,?) "
                "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                (state_id, self._encode(state)),
            )
            return True

    def replace(self, state_id: str, value: dict[str, Any]) -> None:
        with self._lock, self.connection:
            self.connection.execute(
                "INSERT INTO server_stats(id, data) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET data = excluded.data",
                (state_id, self._encode(value)),
            )

    def adjust_vault(self, delta: int, source: str | dict[str, int], metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        """在同一事务中调整小金库、来源明细和流水。"""
        delta = int(delta)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id = 'niannian_vault_core'"
                ).fetchone()
                state = self._decode(row[0]) if row else {}
                balance = int(state.get("niannian_piggy_bank", 0)) + delta
                if balance < 0:
                    raise ValueError("niannian vault balance cannot be negative")
                sources = dict(state.get("niannian_piggy_bank_sources", {}))
                changes = source if isinstance(source, dict) else {source: delta}
                for source_name, source_delta in changes.items():
                    sources[source_name] = int(sources.get(source_name, 0)) + int(source_delta)
                state["niannian_piggy_bank"] = balance
                state["niannian_piggy_bank_sources"] = sources
                self.connection.execute(
                    "INSERT INTO server_stats(id, data) VALUES ('niannian_vault_core', ?) "
                    "ON CONFLICT(id) DO UPDATE SET data = excluded.data", (self._encode(state),)
                )
                self.connection.execute(
                    "INSERT INTO vault_ledger(delta, balance_after, source, metadata) VALUES (?, ?, ?, ?)",
                    (delta, balance, str(source) if isinstance(source, str) else "multiple", self._encode({"source_changes": changes, **(metadata or {})})),
                )
                self.connection.commit()
                return state
            except Exception:
                self.connection.rollback()
                raise

    def get_life_catalog(self) -> list[dict[str, Any]]:
        """读取供自主选择使用的可编辑商品目录。"""
        with self._lock:
            rows = self.connection.execute(
                "SELECT item_key,item_name,category,cost,durable,requires_pet,metadata,"
                "discovered_by,active FROM niannian_life_catalog ORDER BY created_at,item_key"
            ).fetchall()
        return [{
            "item_key": row[0], "name": row[1], "item_name": row[1],
            "category": row[2], "cost": int(row[3]), "durable": bool(row[4]),
            "requires_pet": bool(row[5]), "metadata": self._decode(row[6]),
            "discovered_by": row[7], "active": bool(row[8]),
        } for row in rows]

    def register_life_catalog_item(
        self, *, item_key: str, item_name: str, category: str, cost: int,
        durable: bool = False, requires_pet: bool = False,
        metadata: dict[str, Any] | None = None, discovered_by: str = "ai",
    ) -> dict[str, Any]:
        """保存经过校验的模型发现物品，不接受模型定价。"""
        with self._lock, self.connection:
            self.connection.execute(
                "INSERT OR IGNORE INTO niannian_life_catalog("
                "item_key,item_name,category,cost,durable,requires_pet,metadata,discovered_by) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (str(item_key), str(item_name), str(category), int(cost), int(bool(durable)),
                 int(bool(requires_pet)), self._encode(dict(metadata or {})), str(discovered_by)),
            )
        return next(item for item in self.get_life_catalog() if item["item_key"] == str(item_key))

    def record_life_save_decision(self, *, period: str, reason: str, mood: str) -> None:
        """记录年年在当前生活时段主动选择不消费。"""
        today = datetime.date.today().isoformat()
        with self._lock, self.connection:
            try:
                self.connection.execute(
                    "INSERT INTO niannian_life_decisions("
                    "decision_date,period,decision_type,reason,event_id,mood) VALUES (?,?, 'save', ?,NULL,?)",
                    (today, str(period), str(reason), str(mood)),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("niannian already decided in this life period") from error

    def purchase_life_item(
        self, *, item_key: str, item_name: str, category: str, cost: int,
        decision_reason: str, mood: str, durable: bool = False,
        metadata: dict[str, Any] | None = None, decision_period: str = "any",
    ) -> dict[str, Any]:
        """在同一事务中支付并记录一次自主购买。"""
        cost = int(cost)
        if cost <= 0:
            raise ValueError("life purchase cost must be positive")
        source = f"自主生活支出·{category}"
        event_metadata = dict(metadata or {})
        event_metadata["durable"] = bool(durable)
        decision_date = datetime.date.today().isoformat()
        event_metadata["decision_date"] = decision_date
        event_metadata["decision_period"] = str(decision_period)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM niannian_life_decisions WHERE decision_date=? AND period=?",
                    (decision_date, str(decision_period)),
                ).fetchone():
                    raise ValueError("niannian already decided in this life period")
                if durable and self.connection.execute(
                    "SELECT 1 FROM niannian_possessions WHERE item_key=?", (str(item_key),)
                ).fetchone():
                    raise ValueError("durable life item already owned")
                if str(category) == "宠物":
                    living_count = int(self.connection.execute(
                        "SELECT COUNT(*) FROM niannian_pets WHERE status='living'"
                    ).fetchone()[0])
                    if living_count >= 2:
                        raise ValueError("niannian living pet limit reached")
                row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
                ).fetchone()
                state = self._decode(row[0]) if row else {}
                before = int(state.get("niannian_piggy_bank", 0))
                if before < cost:
                    raise ValueError("insufficient niannian vault balance")
                after = before - cost
                sources = dict(state.get("niannian_piggy_bank_sources", {}))
                sources[source] = int(sources.get(source, 0)) - cost
                state["niannian_piggy_bank"] = after
                state["niannian_piggy_bank_sources"] = sources
                self.connection.execute(
                    "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?) "
                    "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                    (self._encode(state),),
                )
                cursor = self.connection.execute(
                    "INSERT INTO niannian_life_events(item_key,item_name,category,cost,decision_reason,mood,metadata) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (str(item_key), str(item_name), str(category), cost,
                     str(decision_reason), str(mood), self._encode(event_metadata)),
                )
                event_id = int(cursor.lastrowid)
                self.connection.execute(
                    "INSERT INTO niannian_life_decisions("
                    "decision_date,period,decision_type,reason,event_id,mood) "
                    "VALUES (?,?, 'buy', ?,?,?)",
                    (decision_date, str(decision_period), str(decision_reason), event_id, str(mood)),
                )
                if durable:
                    self.connection.execute(
                        "INSERT INTO niannian_possessions(item_key,item_name,category,acquired_event_id,metadata) "
                        "VALUES (?,?,?,?,?)",
                        (str(item_key), str(item_name), str(category), event_id,
                         self._encode(event_metadata)),
                    )
                if str(category) == "宠物":
                    pet_name = str(event_metadata.get("pet_name") or item_name)
                    species = str(event_metadata.get("species") or "小动物")
                    self.connection.execute(
                        "INSERT INTO niannian_pets(item_key,pet_name,species,last_care_date) "
                        "VALUES (?,?,?,?)",
                        (str(item_key), pet_name, species, decision_date),
                    )
                elif str(category) == "宠物日常":
                    health_gain = 35 if "检查" in str(item_name) else 15
                    happiness_gain = 35 if "玩具" in str(item_name) else 20
                    self.connection.execute(
                        "UPDATE niannian_pets SET health=MIN(100,health+?), "
                        "happiness=MIN(100,happiness+?), last_care_date=? WHERE status='living'",
                        (health_gain, happiness_gain, decision_date),
                    )
                ledger_metadata = {
                    "life_event_id": event_id, "item_key": str(item_key),
                    "item_name": str(item_name), "category": str(category),
                    "decision_reason": str(decision_reason), **event_metadata,
                }
                self.connection.execute(
                    "INSERT INTO vault_ledger(delta,balance_after,source,metadata) VALUES (?,?,?,?)",
                    (-cost, after, source, self._encode(ledger_metadata)),
                )
                self.connection.commit()
                return {
                    "event_id": event_id, "item_key": str(item_key),
                    "item_name": str(item_name), "category": str(category),
                    "cost": cost, "decision_reason": str(decision_reason),
                    "mood": str(mood), "balance_after": after,
                }
            except Exception:
                self.connection.rollback()
                raise

    @staticmethod
    def _pet_identity(item_key: str, species: str) -> tuple[str, str]:
        digest = hashlib.sha256(str(item_key).encode("utf-8")).digest()
        if "龟" in str(species):
            traits = (
                "慢吞吞的晒背家",
                "谨慎的水边向导",
                "稳重的小收藏家",
                "倔强的守门员",
            )
        elif "猫" in str(species):
            traits = (
                "贪吃的巡窗员",
                "黏人的小猎手",
                "胆小的守夜猫",
                "爱藏亮片的小收藏家",
            )
        else:
            traits = ("好奇的小侦察员", "胆小的守夜人", "亲人的领路者", "慢热的收藏家")
        trait = traits[digest[0] % len(traits)]
        favorite = (
            "新鲜小鱼"
            if "猫" in str(species)
            else "脆甜农产"
            if any(name in str(species) for name in ("兔", "龟", "鼠"))
            else "年年亲手准备的口粮"
        )
        return trait, favorite

    def _ensure_pet_progress(
        self, item_key: str, species: str
    ) -> dict[str, Any]:
        trait, favorite = self._pet_identity(item_key, species)
        self.connection.execute(
            "INSERT OR IGNORE INTO niannian_pet_progress"
            "(item_key,trait,favorite_food) VALUES (?,?,?)",
            (str(item_key), trait, favorite),
        )
        # 旧版只有一组通用性格，曾让乌龟也出现猫科式描述；仅迁移这些旧值。
        legacy_traits = {
            "贪吃的侦察员", "胆小的守夜人", "亲人的领路者", "慢热的收藏家",
        }
        existing_trait = self.connection.execute(
            "SELECT trait FROM niannian_pet_progress WHERE item_key=?",
            (str(item_key),),
        ).fetchone()
        if existing_trait and str(existing_trait[0]) in legacy_traits:
            self.connection.execute(
                "UPDATE niannian_pet_progress SET trait=?,favorite_food=? WHERE item_key=?",
                (trait, favorite, str(item_key)),
            )
        row = self.connection.execute(
            "SELECT bond_xp,training_xp,trait,favorite_food,expedition_count "
            "FROM niannian_pet_progress WHERE item_key=?",
            (str(item_key),),
        ).fetchone()
        return {
            "bond_xp": int(row[0]),
            "training_xp": int(row[1]),
            "trait": row[2],
            "favorite_food": row[3],
            "expedition_count": int(row[4]),
        }

    def get_life_summary(self, limit: int = 8) -> dict[str, Any]:
        """返回持有的耐用品和近期生活事件。"""
        limit = max(1, min(int(limit), 50))
        with self._lock:
            possessions = []
            for row in self.connection.execute(
                "SELECT item_key,item_name,category,metadata,acquired_at "
                "FROM niannian_possessions ORDER BY acquired_event_id"
            ).fetchall():
                possessions.append({
                    "item_key": row[0], "item_name": row[1], "category": row[2],
                    "metadata": self._decode(row[3]), "acquired_at": row[4],
                })
            events = []
            for row in self.connection.execute(
                "SELECT event_id,item_key,item_name,category,cost,decision_reason,mood,metadata,created_at "
                "FROM niannian_life_events ORDER BY event_id DESC LIMIT ?", (limit,)
            ).fetchall():
                events.append({
                    "event_id": int(row[0]), "item_key": row[1], "item_name": row[2],
                    "category": row[3], "cost": int(row[4]), "decision_reason": row[5],
                    "mood": row[6], "metadata": self._decode(row[7]), "created_at": row[8],
                })
            pets = [{
                "item_key": row[0], "pet_name": row[1], "species": row[2],
                "health": int(row[3]), "happiness": int(row[4]), "status": row[5],
                "last_care_date": row[6], "adopted_at": row[7],
                "died_at": row[8], "cause": row[9], "condition": row[10],
                "illness_severity": int(row[11]), "condition_since": row[12],
            } for row in self.connection.execute(
                "SELECT item_key,pet_name,species,health,happiness,status,last_care_date,"
                "adopted_at,died_at,cause,condition,illness_severity,condition_since "
                "FROM niannian_pets ORDER BY adopted_at"
            ).fetchall()]
            for pet in pets:
                pet.update(self._ensure_pet_progress(
                    pet["item_key"], pet["species"]
                ))
            self.connection.commit()
            decisions = [{
                "decision_date": row[0], "period": row[1], "decision_type": row[2],
                "reason": row[3], "event_id": row[4], "mood": row[5], "created_at": row[6],
            } for row in self.connection.execute(
                "SELECT decision_date,period,decision_type,reason,event_id,mood,created_at "
                "FROM niannian_life_decisions ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()]
            pet_interactions = [{
                "interaction_date": row[0], "user_id": row[1], "item_key": row[2],
                "pet_name": row[3], "action": row[4],
                "health_before": int(row[5]), "health_after": int(row[6]),
                "happiness_before": int(row[7]), "happiness_after": int(row[8]),
                "created_at": row[9],
            } for row in self.connection.execute(
                "SELECT i.interaction_date,i.user_id,i.item_key,p.pet_name,i.action,"
                "i.health_before,i.health_after,i.happiness_before,i.happiness_after,i.created_at "
                "FROM niannian_pet_interactions i JOIN niannian_pets p ON p.item_key=i.item_key "
                "ORDER BY i.interaction_id DESC LIMIT ?", (limit,)
            ).fetchall()]
            return {
                "possessions": possessions, "recent_events": events,
                "living_pets": [pet for pet in pets if pet["status"] == "living"],
                "departed_pets": [pet for pet in pets if pet["status"] != "living"],
                "recent_decisions": decisions,
                "recent_pet_interactions": pet_interactions,
            }

    def interact_with_pet(
        self, *, user_id: str, pet_name: str, action: str, today: str | None = None,
        food_item: str | None = None, require_food: bool = False,
    ) -> dict[str, Any]:
        """按频率限制结算一次玩家与存活宠物的互动。"""
        action_effects = {
            "play": (0, 12),
            "feed": (6, 5),
        }
        action = str(action)
        if action not in action_effects:
            raise ValueError("unsupported pet interaction")
        interaction_date = str(today or datetime.date.today().isoformat())
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT item_key,pet_name,species,health,happiness,adopted_at "
                    "FROM niannian_pets WHERE pet_name=? AND status='living'",
                    (str(pet_name),),
                ).fetchone()
                if row is None:
                    raise ValueError("living pet not found")
                item_key, saved_name, species, health_before, happiness_before, adopted_at = row
                health_gain, happiness_gain = action_effects[action]
                used_food = None
                bond_gain = 0
                progress = self._ensure_pet_progress(item_key, species)
                if action == "feed" and require_food:
                    inventory = [
                        value[0]
                        for value in self.connection.execute(
                            "SELECT item_name FROM user_inventory WHERE user_id=? "
                            "ORDER BY position",
                            (str(user_id),),
                        ).fetchall()
                    ]
                    cat_foods = {
                        "小杂鱼": (6, 7, 2),
                        "鲫鱼": (8, 7, 2),
                        "带鱼": (10, 9, 3),
                        "鳕鱼": (12, 10, 4),
                        "一小袋鱼干": (7, 12, 3),
                        "星露萝卜营养口粮": (9, 9, 3),
                    }
                    herbivore_foods = {
                        "水草": (6, 6, 2),
                        "普通的野果": (8, 8, 2),
                        "星露萝卜营养口粮": (10, 9, 3),
                        "四季豆营养口粮": (11, 8, 3),
                        "霜晶卷心菜营养口粮": (12, 9, 4),
                    }
                    allowed_foods = (
                        cat_foods
                        if "猫" in str(species)
                        else herbivore_foods
                        if any(marker in str(species) for marker in ("龟", "兔", "鼠"))
                        else {**cat_foods, **herbivore_foods}
                    )
                    if food_item:
                        if str(food_item) not in allowed_foods:
                            raise ValueError("pet rejects this food")
                        if str(food_item) not in inventory:
                            raise ValueError("pet food is missing")
                        used_food = str(food_item)
                    else:
                        used_food = next(
                            (name for name in allowed_foods if name in inventory),
                            None,
                        )
                        if used_food is None:
                            raise ValueError("pet food is missing")
                    health_gain, happiness_gain, bond_gain = allowed_foods[used_food]
                    food_position = self.connection.execute(
                        "SELECT position FROM user_inventory "
                        "WHERE user_id=? AND item_name=? ORDER BY position LIMIT 1",
                        (str(user_id), used_food),
                    ).fetchone()
                    if food_position is None:
                        raise ValueError("pet food is missing")
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=? AND position=?",
                        (str(user_id), int(food_position[0])),
                    )
                health_after = min(100, int(health_before) + health_gain)
                happiness_after = min(100, int(happiness_before) + happiness_gain)
                try:
                    self.connection.execute(
                        "INSERT INTO niannian_pet_interactions("
                        "interaction_date,user_id,item_key,action,health_before,health_after,"
                        "happiness_before,happiness_after) VALUES (?,?,?,?,?,?,?,?)",
                        (
                            interaction_date, str(user_id), item_key, action,
                            int(health_before), health_after,
                            int(happiness_before), happiness_after,
                        ),
                    )
                except sqlite3.IntegrityError as error:
                    raise ValueError("pet interaction already used today") from error
                self.connection.execute(
                    "UPDATE niannian_pets SET health=?,happiness=?,last_care_date=? "
                    "WHERE item_key=? AND status='living'",
                    (health_after, happiness_after, interaction_date, item_key),
                )
                if bond_gain:
                    self.connection.execute(
                        "UPDATE niannian_pet_progress SET bond_xp=bond_xp+? WHERE item_key=?",
                        (bond_gain, item_key),
                    )
                    remaining_food = int(self.connection.execute(
                        "SELECT COUNT(*) FROM user_inventory WHERE user_id=? AND item_name=?",
                        (str(user_id), used_food),
                    ).fetchone()[0])
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'pet_feeding',?)",
                        (
                            str(user_id),
                            f"inventory:{used_food}",
                            -1,
                            remaining_food,
                            self._encode({"pet_name": saved_name}),
                        ),
                    )
                self.connection.commit()
                return {
                    "item_key": item_key, "pet_name": saved_name, "species": species,
                    "action": action, "health": health_after,
                    "happiness": happiness_after, "adopted_at": adopted_at,
                    "interaction_date": interaction_date, "food_item": used_food,
                    "bond_gain": bond_gain,
                    "bond_xp": int(progress["bond_xp"]) + bond_gain,
                }
            except Exception:
                self.connection.rollback()
                raise

    def treat_pet(
        self,
        *,
        user_id: str,
        pet_name: str,
        medicine: str | None = None,
        today: str | None = None,
        outcome_roll: float | None = None,
        care_bonus: float = 0.0,
    ) -> dict[str, Any]:
        """在同一事务中消耗药品并结算当天治疗。"""
        treatment_date = str(today or datetime.date.today().isoformat())
        medicine_rules = {
            "宠物草药包": {"success": 0.78, "heal": 14, "failure": (4, 8)},
            "生命药水": {"success": 0.96, "heal": 28, "failure": (2, 4)},
        }
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT item_key,pet_name,species,health,happiness,condition,"
                    "illness_severity FROM niannian_pets "
                    "WHERE pet_name=? AND status='living'",
                    (str(pet_name),),
                ).fetchone()
                if row is None:
                    raise ValueError("living pet not found")
                (
                    item_key, saved_name, species, health_before, happiness,
                    condition, severity,
                ) = row
                if str(condition) == "healthy":
                    raise ValueError("pet is not sick")
                inventory = [
                    value[0]
                    for value in self.connection.execute(
                        "SELECT item_name FROM user_inventory WHERE user_id=? "
                        "ORDER BY position",
                        (str(user_id),),
                    ).fetchall()
                ]
                used_medicine = str(medicine) if medicine else next(
                    (name for name in medicine_rules if name in inventory),
                    "",
                )
                if used_medicine not in medicine_rules:
                    raise ValueError("unsupported pet medicine")
                if used_medicine not in inventory:
                    raise ValueError("pet medicine is missing")
                progress = self._ensure_pet_progress(item_key, species)
                rule = medicine_rules[used_medicine]
                bond_bonus = min(0.10, int(progress["bond_xp"]) / 5000)
                training_bonus = min(0.05, int(progress["training_xp"]) / 9000)
                success_chance = min(
                    0.98,
                    float(rule["success"]) + bond_bonus + training_bonus
                    + max(0.0, min(0.10, float(care_bonus))),
                )
                if outcome_roll is None:
                    digest = hashlib.sha256(
                        f"treat:{treatment_date}:{user_id}:{item_key}:{used_medicine}".encode(
                            "utf-8"
                        )
                    ).digest()
                    roll = int.from_bytes(digest[:8], "big") / float(2**64)
                else:
                    roll = max(0.0, min(1.0, float(outcome_roll)))
                success = roll < success_chance
                if success:
                    health_after = min(
                        100, int(health_before) + int(rule["heal"]) + int(severity)
                    )
                    happiness_after = min(100, int(happiness) + 4)
                else:
                    failure_low, failure_high = rule["failure"]
                    failure_digest = hashlib.sha256(
                        f"harm:{treatment_date}:{user_id}:{item_key}".encode("utf-8")
                    ).digest()
                    harm = int(failure_low) + (
                        failure_digest[0] % (int(failure_high) - int(failure_low) + 1)
                    )
                    harm += max(0, int(severity) - 1)
                    health_after = max(0, int(health_before) - harm)
                    happiness_after = max(0, int(happiness) - 6)
                try:
                    self.connection.execute(
                        "INSERT INTO niannian_pet_treatments"
                        "(treatment_date,user_id,item_key,medicine,success,"
                        "health_before,health_after) VALUES (?,?,?,?,?,?,?)",
                        (
                            treatment_date, str(user_id), item_key, used_medicine,
                            int(success), int(health_before), health_after,
                        ),
                    )
                except sqlite3.IntegrityError as error:
                    raise ValueError("pet treatment already used today") from error
                medicine_position = self.connection.execute(
                    "SELECT position FROM user_inventory WHERE user_id=? AND item_name=? "
                    "ORDER BY position LIMIT 1",
                    (str(user_id), used_medicine),
                ).fetchone()
                if medicine_position is None:
                    raise ValueError("pet medicine is missing")
                self.connection.execute(
                    "DELETE FROM user_inventory WHERE user_id=? AND position=?",
                    (str(user_id), int(medicine_position[0])),
                )
                died = health_after <= 0
                mood_lock = None
                if died:
                    cause = "重病治疗失败"
                    self.connection.execute(
                        "UPDATE niannian_pets SET health=0,happiness=?,status='deceased',"
                        "died_at=CURRENT_TIMESTAMP,cause=? WHERE item_key=?",
                        (happiness_after, cause, item_key),
                    )
                    self.connection.execute(
                        "DELETE FROM niannian_possessions WHERE item_key=?", (item_key,)
                    )
                    metadata = {
                        "event_type": "pet_death", "pet_name": saved_name,
                        "species": species, "cause": cause,
                        "process_date": treatment_date,
                    }
                    self.connection.execute(
                        "INSERT INTO niannian_life_events("
                        "item_key,item_name,category,cost,decision_reason,mood,metadata) "
                        "VALUES (?,?, '宠物离世',0,?, '伤感',?)",
                        (
                            item_key, f"{saved_name}离世",
                            f"{saved_name}没能熬过这次重病。",
                            self._encode(metadata),
                        ),
                    )
                    lock_until = time.time() + 24 * 60 * 60
                    runtime_row = self.connection.execute(
                        "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                    ).fetchone()
                    runtime = self._decode(runtime_row[0]) if runtime_row else {}
                    runtime.update({
                        "mood_lock_value": "伤感",
                        "mood_lock_until": lock_until,
                        "mood_lock_reason": "宠物离世",
                        "current_mood": "伤感",
                        "is_in_temp_mood": True,
                        "temp_mood_end_time": lock_until,
                    })
                    self.connection.execute(
                        "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                        "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                        (self._encode(runtime),),
                    )
                    mood_lock = {key: runtime[key] for key in (
                        "mood_lock_value", "mood_lock_until", "mood_lock_reason",
                        "current_mood", "is_in_temp_mood", "temp_mood_end_time",
                    )}
                elif success:
                    self.connection.execute(
                        "UPDATE niannian_pets SET health=?,happiness=?,condition='healthy',"
                        "illness_severity=0,condition_since=NULL,last_care_date=? "
                        "WHERE item_key=?",
                        (
                            health_after, happiness_after, treatment_date, item_key,
                        ),
                    )
                    self.connection.execute(
                        "UPDATE niannian_pet_progress SET bond_xp=bond_xp+3 "
                        "WHERE item_key=?",
                        (item_key,),
                    )
                else:
                    self.connection.execute(
                        "UPDATE niannian_pets SET health=?,happiness=? WHERE item_key=?",
                        (health_after, happiness_after, item_key),
                    )
                remaining_medicine = int(self.connection.execute(
                    "SELECT COUNT(*) FROM user_inventory WHERE user_id=? AND item_name=?",
                    (str(user_id), used_medicine),
                ).fetchone()[0])
                self.connection.execute(
                    "INSERT INTO asset_ledger"
                    "(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?, 'pet_treatment',?)",
                    (
                        str(user_id), f"inventory:{used_medicine}", -1,
                        remaining_medicine,
                        self._encode({
                            "pet_name": saved_name, "success": success, "died": died,
                        }),
                    ),
                )
                self.connection.commit()
                return {
                    "pet_name": saved_name, "species": species,
                    "medicine": used_medicine, "success": success, "died": died,
                    "health_before": int(health_before), "health": health_after,
                    "happiness": happiness_after, "success_chance": success_chance,
                    "bond_xp": int(progress["bond_xp"]) + (3 if success else 0),
                    "mood_lock": mood_lock,
                }
            except Exception:
                self.connection.rollback()
                raise

    def train_pet(
        self,
        *,
        user_id: str,
        pet_name: str,
        trick_name: str,
        today: str | None = None,
    ) -> dict[str, Any]:
        """每位玩家每天可为每只宠物训练一次技能。"""

        tricks = {
            "碰爪": (0, 6, 3),
            "守住小碗": (60, 7, 4),
            "寻找年年": (180, 9, 5),
            "记得回家": (450, 12, 7),
        }
        if trick_name not in tricks:
            raise ValueError("unknown pet trick")
        training_date = str(today or datetime.date.today().isoformat())
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT item_key,pet_name,species,health,happiness "
                    "FROM niannian_pets WHERE pet_name=? AND status='living'",
                    (str(pet_name),),
                ).fetchone()
                if row is None:
                    raise ValueError("living pet not found")
                item_key, saved_name, species, health, happiness = row
                progress = self._ensure_pet_progress(item_key, species)
                requirement, xp_gain, bond_gain = tricks[trick_name]
                if int(health) < 30 or int(happiness) < 25:
                    raise ValueError("pet needs care before training")
                if int(progress["training_xp"]) < requirement:
                    raise ValueError("pet trick is locked")
                if progress["trait"] in {
                    "亲人的领路者", "黏人的小猎手", "谨慎的水边向导",
                }:
                    xp_gain += 1
                prior_contributors = int(self.connection.execute(
                    "SELECT COUNT(*) FROM niannian_pet_training_days "
                    "WHERE training_date=? AND item_key=?",
                    (training_date, item_key),
                ).fetchone()[0])
                # 训练值属于年年的这只共享宠物。每一位玩家仍能留下至少
                # 1 点成长，但同一天的多人陪练按四人一档递减，避免活跃
                # 群在几天内跳过整条长期训练线。
                contribution_divisor = 1 + prior_contributors // 4
                xp_gain = max(1, xp_gain // contribution_divisor)
                bond_gain = max(1, bond_gain // contribution_divisor)
                try:
                    self.connection.execute(
                        "INSERT INTO niannian_pet_training_days"
                        "(training_date,user_id,item_key,trick_name,xp_gain,bond_gain) "
                        "VALUES (?,?,?,?,?,?)",
                        (
                            training_date,
                            str(user_id),
                            item_key,
                            trick_name,
                            xp_gain,
                            bond_gain,
                        ),
                    )
                except sqlite3.IntegrityError as error:
                    raise ValueError("pet training already used today") from error
                self.connection.execute(
                    "UPDATE niannian_pet_progress SET "
                    "training_xp=training_xp+?,bond_xp=bond_xp+? WHERE item_key=?",
                    (xp_gain, bond_gain, item_key),
                )
                happiness_after = min(100, int(happiness) + 3)
                self.connection.execute(
                    "UPDATE niannian_pets SET happiness=?,last_care_date=? "
                    "WHERE item_key=?",
                    (happiness_after, training_date, item_key),
                )
                self.connection.commit()
                return {
                    "item_key": item_key,
                    "pet_name": saved_name,
                    "species": species,
                    "trait": progress["trait"],
                    "trick_name": trick_name,
                    "training_xp": int(progress["training_xp"]) + xp_gain,
                    "bond_xp": int(progress["bond_xp"]) + bond_gain,
                    "xp_gain": xp_gain,
                    "bond_gain": bond_gain,
                    "health": int(health),
                    "happiness": happiness_after,
                    "daily_contributors": prior_contributors + 1,
                }
            except Exception:
                self.connection.rollback()
                raise

    def send_pet_expedition(
        self,
        *,
        user_id: str,
        pet_name: str,
        route_id: str,
        costs: dict[str, int],
        rewards: dict[str, int],
        bond_gain: int,
        training_required: int = 0,
        week_key: str | None = None,
    ) -> dict[str, Any]:
        """在同一事务中结算每周无损失的宠物远足。"""

        if not costs or not rewards:
            raise ValueError("pet expedition route is incomplete")
        week = str(
            week_key
            or f"{datetime.date.today().isocalendar().year}-W"
            f"{datetime.date.today().isocalendar().week:02d}"
        )
        normalized_costs = {
            str(name): int(quantity)
            for name, quantity in costs.items()
            if int(quantity) > 0
        }
        normalized_rewards = {
            str(name): int(quantity)
            for name, quantity in rewards.items()
            if int(quantity) > 0
        }
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT item_key,pet_name,species,health,happiness "
                    "FROM niannian_pets WHERE pet_name=? AND status='living'",
                    (str(pet_name),),
                ).fetchone()
                if row is None:
                    raise ValueError("living pet not found")
                item_key, saved_name, species, health, happiness = row
                progress = self._ensure_pet_progress(item_key, species)
                if int(health) < 45 or int(happiness) < 40:
                    raise ValueError("pet needs care before expedition")
                if int(progress["training_xp"]) < max(
                    0, int(training_required)
                ):
                    raise ValueError("pet expedition training is locked")
                inventory_before = [
                    value[0]
                    for value in self.connection.execute(
                        "SELECT item_name FROM user_inventory WHERE user_id=? "
                        "ORDER BY position",
                        (str(user_id),),
                    ).fetchall()
                ]
                inventory_after = list(inventory_before)
                for item_name, quantity in normalized_costs.items():
                    if inventory_after.count(item_name) < quantity:
                        raise ValueError(f"insufficient item: {item_name}")
                    for _ in range(quantity):
                        inventory_after.remove(item_name)
                for item_name, quantity in normalized_rewards.items():
                    inventory_after.extend([item_name] * quantity)
                try:
                    self.connection.execute(
                        "INSERT INTO niannian_pet_expeditions"
                        "(week_key,item_key,user_id,route_id,costs,rewards) "
                        "VALUES (?,?,?,?,?,?)",
                        (
                            week,
                            item_key,
                            str(user_id),
                            str(route_id),
                            self._encode(normalized_costs),
                            self._encode(normalized_rewards),
                        ),
                    )
                except sqlite3.IntegrityError as error:
                    raise ValueError("pet expedition already used this week") from error
                self.connection.execute(
                    "DELETE FROM user_inventory WHERE user_id=?",
                    (str(user_id),),
                )
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) "
                    "VALUES (?,?,?)",
                    [
                        (str(user_id), index, item)
                        for index, item in enumerate(inventory_after)
                    ],
                )
                self.connection.execute(
                    "UPDATE niannian_pet_progress SET bond_xp=bond_xp+?,"
                    "expedition_count=expedition_count+1 WHERE item_key=?",
                    (max(0, int(bond_gain)), item_key),
                )
                before_counts = {
                    name: inventory_before.count(name)
                    for name in set(inventory_before)
                }
                after_counts = {
                    name: inventory_after.count(name)
                    for name in set(inventory_after)
                }
                for item_name in set(before_counts) | set(after_counts):
                    delta = after_counts.get(item_name, 0) - before_counts.get(
                        item_name, 0
                    )
                    if delta:
                        self.connection.execute(
                            "INSERT INTO asset_ledger"
                            "(user_id,asset_type,delta,balance_after,reason,metadata) "
                            "VALUES (?,?,?,?, 'pet_expedition',?)",
                            (
                                str(user_id),
                                f"inventory:{item_name}",
                                delta,
                                after_counts.get(item_name, 0),
                                self._encode({
                                    "route_id": route_id,
                                    "pet_name": saved_name,
                                    "week_key": week,
                                }),
                            ),
                        )
                self.connection.commit()
                return {
                    "pet_name": saved_name,
                    "species": species,
                    "trait": progress["trait"],
                    "route_id": str(route_id),
                    "costs": normalized_costs,
                    "rewards": normalized_rewards,
                    "bond_xp": int(progress["bond_xp"]) + max(0, int(bond_gain)),
                    "expedition_count": int(progress["expedition_count"]) + 1,
                    "week_key": week,
                    "health": int(health),
                    "happiness": int(happiness),
                }
            except Exception:
                self.connection.rollback()
                raise

    def rescue_home_stray(self, *, rescued_by: str, mood: str) -> dict[str, Any]:
        """将家园流浪动物接入全局宠物生命周期，不扣小金库。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                living_count = int(self.connection.execute(
                    "SELECT COUNT(*) FROM niannian_pets WHERE status='living'"
                ).fetchone()[0])
                if living_count >= 2:
                    self.connection.rollback()
                    return {"status": "capacity"}

                used_names = {
                    row[0] for row in self.connection.execute(
                        "SELECT pet_name FROM niannian_pets"
                    ).fetchall()
                }
                candidate_names = ["小灰", "小雨", "小橘", "阿白", "点点", "小团"]
                pet_name = next(
                    (name for name in candidate_names if name not in used_names),
                    f"小客{len(used_names) + 1}",
                )
                item_key = f"home_stray_{len(used_names) + 1}"
                item_name = f"救助流浪猫“{pet_name}”"
                reason = f"{pet_name}在家门口挨饿，年年决定给它一个真正的家。"
                metadata = {
                    "event_type": "pet_rescue", "durable": True,
                    "pet_name": pet_name, "species": "流浪猫",
                    "rescued_by": str(rescued_by),
                }
                cursor = self.connection.execute(
                    "INSERT INTO niannian_life_events("
                    "item_key,item_name,category,cost,decision_reason,mood,metadata) "
                    "VALUES (?,?, '宠物救助',0,?,?,?)",
                    (item_key, item_name, reason, str(mood), self._encode(metadata)),
                )
                event_id = int(cursor.lastrowid)
                self.connection.execute(
                    "INSERT INTO niannian_possessions("
                    "item_key,item_name,category,acquired_event_id,metadata) VALUES (?,?, '宠物',?,?)",
                    (item_key, item_name, event_id, self._encode(metadata)),
                )
                self.connection.execute(
                    "INSERT INTO niannian_pets("
                    "item_key,pet_name,species,last_care_date) VALUES (?,?, '流浪猫',?)",
                    (item_key, pet_name, datetime.date.today().isoformat()),
                )
                self.connection.commit()
                return {
                    "status": "adopted", "event_id": event_id,
                    "item_key": item_key, "pet_name": pet_name, "item_name": item_name,
                }
            except Exception:
                self.connection.rollback()
                raise

    def advance_pet_lifecycle(
        self, *, today: str | None = None, health_loss: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """每天推进宠物状态，并将损失和死亡写入长期记忆。"""
        process_date = str(today or datetime.date.today().isoformat())
        forced_loss = dict(health_loss or {})
        deaths: list[dict[str, Any]] = []
        updated: list[dict[str, Any]] = []
        illnesses: list[dict[str, Any]] = []
        moments: list[dict[str, Any]] = []
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM niannian_pet_lifecycle_days WHERE process_date=?", (process_date,)
                ).fetchone():
                    self.connection.rollback()
                    return {"processed": False, "deaths": [], "updated": []}
                rows = self.connection.execute(
                    "SELECT item_key,pet_name,species,health,happiness,condition,"
                    "illness_severity FROM niannian_pets "
                    "WHERE status='living'"
                ).fetchall()
                for (
                    item_key, pet_name, species, health, happiness, condition, severity,
                ) in rows:
                    progress = self._ensure_pet_progress(item_key, species)
                    forced = item_key in forced_loss
                    loss = int(forced_loss.get(item_key, random.randint(1, 4)))
                    # 日常天气和时间流逝可以触发照料提示，不直接造成永久损失。
                    # 迁移、测试和管理恢复仍可显式传入强制状态。
                    
                    is_sick = str(condition) != "healthy"
                    health_floor = 0 if forced else 5 if is_sick else 30
                    happiness_floor = 0 if forced else 5 if is_sick else 25
                    new_health = max(
                        health_floor, int(health) - max(0, loss)
                    )
                    if is_sick and not forced:
                        new_health = max(
                            health_floor,
                            new_health - (max(1, int(severity)) + 1),
                        )
                    new_happiness = max(
                        happiness_floor,
                        int(happiness) - random.randint(2, 6),
                    )
                    if new_health <= 0:
                        cause = "长期健康恶化"
                        self.connection.execute(
                            "UPDATE niannian_pets SET health=0,happiness=?,status='deceased',"
                            "died_at=CURRENT_TIMESTAMP,cause=? WHERE item_key=?",
                            (new_happiness, cause, item_key),
                        )
                        self.connection.execute(
                            "DELETE FROM niannian_possessions WHERE item_key=?", (item_key,)
                        )
                        metadata = {
                            "event_type": "pet_death", "pet_name": pet_name,
                            "species": species, "cause": cause, "process_date": process_date,
                        }
                        self.connection.execute(
                            "INSERT INTO niannian_life_events("
                            "item_key,item_name,category,cost,decision_reason,mood,metadata) "
                            "VALUES (?,?, '宠物离世',0,?, '伤感',?)",
                            (item_key, f"{pet_name}离世", f"{pet_name}离开了年年。", self._encode(metadata)),
                        )
                        deaths.append({"item_key": item_key, "pet_name": pet_name, "cause": cause})
                    else:
                        new_condition = str(condition)
                        new_severity = int(severity)
                        condition_since = None
                        if new_condition == "healthy" and not forced:
                            digest = hashlib.sha256(
                                f"illness:{process_date}:{item_key}".encode("utf-8")
                            ).digest()
                            illness_roll = int.from_bytes(
                                digest[:8], "big"
                            ) / float(2**64)
                            base_chance = 0.04
                            low_health_bonus = (
                                max(0, 55 - new_health) / 500
                            )
                            bond_reduction = min(
                                0.025, int(progress["bond_xp"]) / 20000
                            )
                            training_reduction = min(
                                0.015, int(progress["training_xp"]) / 30000
                            )
                            illness_chance = max(
                                0.01,
                                base_chance + low_health_bonus
                                - bond_reduction - training_reduction,
                            )
                            if illness_roll < illness_chance:
                                new_condition = "sick"
                                new_severity = 1 + digest[8] % 3
                                condition_since = process_date
                                illnesses.append({
                                    "item_key": item_key,
                                    "pet_name": pet_name,
                                    "species": species,
                                    "severity": new_severity,
                                })
                        moment_digest = hashlib.sha256(
                            f"moment:{process_date}:{item_key}".encode("utf-8")
                        ).digest()
                        moment_roll = int.from_bytes(
                            moment_digest[:8], "big"
                        ) / float(2**64)
                        moment_chance = min(
                            0.30, 0.15 + int(progress["bond_xp"]) / 5000
                        )
                        if (
                            new_condition == "healthy"
                            and moment_roll < moment_chance
                        ):
                            new_happiness = min(100, new_happiness + 2)
                            self.connection.execute(
                                "UPDATE niannian_pet_progress SET bond_xp=bond_xp+1 "
                                "WHERE item_key=?",
                                (item_key,),
                            )
                            moments.append({
                                "item_key": item_key, "pet_name": pet_name,
                                "species": species,
                            })
                            self.connection.execute(
                                "INSERT INTO niannian_life_events("
                                "item_key,item_name,category,cost,decision_reason,mood,metadata) "
                                "VALUES (?,?, '宠物日常',0,?, '满足',?)",
                                (
                                    item_key,
                                    f"{pet_name}与年年的小日常",
                                    f"年年和{pet_name}安静地陪了彼此一会儿。",
                                    self._encode({
                                        "event_type": "nian_pet_moment",
                                        "pet_name": pet_name,
                                        "species": species,
                                        "process_date": process_date,
                                    }),
                                ),
                            )
                        self.connection.execute(
                            "UPDATE niannian_pets SET health=?,happiness=?,condition=?,"
                            "illness_severity=?,condition_since=COALESCE(?,condition_since) "
                            "WHERE item_key=?",
                            (
                                new_health, new_happiness, new_condition,
                                new_severity, condition_since, item_key,
                            ),
                        )
                        updated.append({
                            "item_key": item_key, "pet_name": pet_name,
                            "health": new_health, "happiness": new_happiness,
                            "condition": new_condition,
                        })
                self.connection.execute(
                    "INSERT INTO niannian_pet_lifecycle_days(process_date) VALUES (?)", (process_date,)
                )
                mood_lock = None
                if deaths:
                    lock_until = time.time() + 24 * 60 * 60
                    row = self.connection.execute(
                        "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                    ).fetchone()
                    runtime = self._decode(row[0]) if row else {}
                    runtime.update({
                        "mood_lock_value": "伤感",
                        "mood_lock_until": lock_until,
                        "mood_lock_reason": "宠物离世",
                        "current_mood": "伤感",
                        "is_in_temp_mood": True,
                        "temp_mood_end_time": lock_until,
                    })
                    self.connection.execute(
                        "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                        "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                        (self._encode(runtime),),
                    )
                    mood_lock = {key: runtime[key] for key in (
                        "mood_lock_value", "mood_lock_until", "mood_lock_reason",
                        "current_mood", "is_in_temp_mood", "temp_mood_end_time",
                    )}
                self.connection.commit()
                return {
                    "processed": True, "deaths": deaths, "updated": updated,
                    "illnesses": illnesses, "moments": moments,
                    "mood_lock": mood_lock,
                }
            except Exception:
                self.connection.rollback()
                raise

    def close(self) -> None:
        self.connection.close()
