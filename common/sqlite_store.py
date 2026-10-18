"""不依赖 NoneBot 的 SQLite 持久化实现。数据库结构变更记录在 schema_migrations 中。"""
from __future__ import annotations

import copy
import datetime
import json
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Mapping
from .investment_state import normalize_group_investment
from .mood_policy import mood_change_allowed
from .memory_service import memory_policy
from .rift_collector import active_collector_records
from .server_state import ServerStateRepository


def _merge_rift_combat_telemetry(current: Any, summary: Mapping[str, Any] | None) -> dict[str, Any]:
    """按怪物汇总有限数量的战斗统计，用于检查动作选择和回合长度。"""
    result = copy.deepcopy(dict(current or {}))
    if not summary:
        return result
    monster_id = str(summary.get("monster_id", "")).strip()
    if not monster_id:
        return result
    monsters = copy.deepcopy(dict(result.get("monsters", {})))
    record = copy.deepcopy(dict(monsters.get(monster_id, {})))
    record["battles"] = int(record.get("battles", 0)) + 1
    if str(summary.get("outcome", "")) == "win":
        record["wins"] = int(record.get("wins", 0)) + 1
    record["rounds"] = int(record.get("rounds", 0)) + max(0, int(summary.get("rounds", 0)))
    record["correct_actions"] = int(record.get("correct_actions", 0)) + max(0, int(summary.get("correct_actions", 0)))
    record["observation_attempts"] = int(record.get("observation_attempts", 0)) + max(0, int(summary.get("observation_attempts", 0)))
    record["observation_failures"] = int(record.get("observation_failures", 0)) + max(0, int(summary.get("observation_failures", 0)))
    record["turn_skips"] = int(record.get("turn_skips", 0)) + max(0, int(summary.get("turn_skips", 0)))
    record["parts_broken"] = int(record.get("parts_broken", 0)) + max(0, int(summary.get("parts_broken", 0)))
    record["wrong_actions"] = int(record.get("wrong_actions", 0)) + max(0, int(summary.get("wrong_actions", 0)))
    record["wrong_assaults"] = int(record.get("wrong_assaults", 0)) + max(0, int(summary.get("wrong_assaults", 0)))
    record["rift_health_spent"] = int(record.get("rift_health_spent", 0)) + max(0, int(summary.get("rift_health_spent", 0)))
    record["round_limit_losses"] = int(record.get("round_limit_losses", 0)) + max(0, int(summary.get("round_limit_losses", 0)))
    action_totals = Counter({str(key): int(value) for key, value in dict(record.get("actions", {})).items()})
    action_totals.update({str(key): max(0, int(value)) for key, value in dict(summary.get("actions", {})).items()})
    record["actions"] = dict(action_totals)
    monsters[monster_id] = record
    result["monsters"] = monsters
    result["battles"] = int(result.get("battles", 0)) + 1
    return result


class ConcurrentBuffUpdate(RuntimeError):
    """过期增益快照尝试覆盖新数据时抛出。"""


class VersionedBuffList(list):
    """携带乐观锁版本号的兼容列表。"""

    def __init__(self, values: Iterable[Any] = (), *, revision: int = 0):
        super().__init__(copy.deepcopy(list(values)))
        self.revision = revision

    def __deepcopy__(self, memo):
        return type(self)(copy.deepcopy(list(self), memo), revision=self.revision)


def prayer_exchange_energy_snapshot(
    stored_energy: Any,
    stored_updated_at: Any,
    *,
    now: float,
    capacity: int,
    recovery_seconds: int,
) -> dict[str, Any]:
    """按离散周期恢复祈愿盒能量，不累计超过上限的时间。"""
    capacity = max(1, int(capacity))
    recovery_seconds = max(1, int(recovery_seconds))
    now = float(now)
    try:
        energy = int(stored_energy)
    except (TypeError, ValueError):
        energy = capacity
    energy = max(0, min(capacity, energy))
    try:
        updated_at = float(stored_updated_at)
    except (TypeError, ValueError):
        updated_at = now
    updated_at = min(now, max(0.0, updated_at))

    if energy >= capacity:
        return {
            "energy": capacity,
            "updated_at": now,
            "next_recovery_at": None,
        }

    recovered = max(0, int((now - updated_at) // recovery_seconds))
    current = min(capacity, energy + recovered)
    if current >= capacity:
        normalized_updated_at = now
        next_recovery_at = None
    else:
        normalized_updated_at = updated_at + recovered * recovery_seconds
        next_recovery_at = normalized_updated_at + recovery_seconds
    return {
        "energy": current,
        "updated_at": normalized_updated_at,
        "next_recovery_at": next_recovery_at,
    }


class SQLiteStore:
    def __init__(self, database: str | Path):
        self.database = str(database)
        self._lock = threading.RLock()
        self.connection = sqlite3.connect(self.database, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.migrate()

    def migrate(self) -> None:
        with self._lock, self.connection:
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            applied = {
                row[0] for row in self.connection.execute("SELECT version FROM schema_migrations")
            }
            if 1 not in applied:
                self.connection.executescript(
                    """
                    CREATE TABLE user_buff_state (
                        user_id TEXT PRIMARY KEY,
                        revision INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE user_buffs (
                        user_id TEXT NOT NULL,
                        position INTEGER NOT NULL,
                        payload TEXT NOT NULL,
                        PRIMARY KEY (user_id, position)
                    );
                    CREATE INDEX idx_user_buffs_user ON user_buffs(user_id);
                    """
                )
                self._backfill_legacy_buffs()
                self.connection.execute(
                    "INSERT INTO schema_migrations(version, name) VALUES (1, 'normalize_user_buffs')"
                )
            if 2 not in applied:
                self.connection.executescript(
                    """
                    CREATE TABLE user_inventory (
                        user_id TEXT NOT NULL,
                        position INTEGER NOT NULL,
                        item_name TEXT NOT NULL,
                        PRIMARY KEY (user_id, position)
                    );
                    CREATE INDEX idx_user_inventory_item ON user_inventory(item_name, user_id);
                    CREATE TABLE asset_ledger (
                        entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id TEXT NOT NULL,
                        asset_type TEXT NOT NULL,
                        delta INTEGER NOT NULL,
                        balance_after INTEGER NOT NULL,
                        reason TEXT NOT NULL,
                        metadata TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX idx_asset_ledger_user_time ON asset_ledger(user_id, entry_id);
                    """
                )
                self._backfill_inventory_and_assets()
                self.connection.execute(
                    "INSERT INTO schema_migrations(version, name) VALUES (2, 'normalize_inventory_and_asset_ledger')"
                )
            if 3 not in applied:
                self.connection.executescript(
                    """
                    CREATE TABLE user_attributes (
                        user_id TEXT NOT NULL,
                        attribute_key TEXT NOT NULL,
                        value TEXT NOT NULL CHECK(json_valid(value)),
                        revision INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (user_id, attribute_key)
                    );
                    CREATE INDEX idx_user_attributes_key ON user_attributes(attribute_key, user_id);
                    """
                )
                self._backfill_user_attributes()
                self.connection.execute(
                    "INSERT INTO schema_migrations(version, name) VALUES (3, 'split_user_extra_data')"
                )
            if 4 not in applied:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS server_stats (
                        id TEXT PRIMARY KEY, data TEXT NOT NULL DEFAULT '{}'
                    );
                    CREATE TABLE IF NOT EXISTS vault_ledger (
                        entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        delta INTEGER NOT NULL,
                        balance_after INTEGER NOT NULL,
                        source TEXT NOT NULL,
                        metadata TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    """
                )
                self.connection.execute(
                    "INSERT INTO schema_migrations(version, name) VALUES (4, 'transactional_vault_ledger')"
                )
            if 5 not in applied:
                self._normalize_group_investments()
                self.connection.execute(
                    "INSERT INTO schema_migrations(version, name) VALUES (5, 'per_group_investment_state')"
                )
            if 8 not in applied:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS economy_settlements (
                        settlement_key TEXT PRIMARY KEY,
                        settlement_type TEXT NOT NULL,
                        details TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    """
                )
                self.connection.execute(
                    "INSERT INTO schema_migrations(version, name) VALUES "
                    "(8, 'idempotent_economy_settlements')"
                )
            if 9 not in applied:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS cat_race_bets (
                        race_id TEXT NOT NULL,
                        group_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        cat_id INTEGER NOT NULL,
                        amount INTEGER NOT NULL CHECK(amount > 0),
                        status TEXT NOT NULL DEFAULT 'open',
                        created_ts REAL NOT NULL,
                        PRIMARY KEY(race_id,user_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_cat_race_bets_status
                    ON cat_race_bets(status,created_ts);
                    """
                )
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(9,'persistent_cat_race_wagers')"
                )
            if 10 not in applied:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS niannian_life_events (
                        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        item_key TEXT NOT NULL, item_name TEXT NOT NULL,
                        category TEXT NOT NULL, cost INTEGER NOT NULL CHECK(cost >= 0),
                        decision_reason TEXT NOT NULL, mood TEXT NOT NULL,
                        metadata TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE IF NOT EXISTS niannian_possessions (
                        item_key TEXT PRIMARY KEY, item_name TEXT NOT NULL,
                        category TEXT NOT NULL, acquired_event_id INTEGER NOT NULL,
                        metadata TEXT NOT NULL DEFAULT '{}',
                        acquired_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        FOREIGN KEY(acquired_event_id) REFERENCES niannian_life_events(event_id)
                    );
                    CREATE TABLE IF NOT EXISTS niannian_pets (
                        item_key TEXT PRIMARY KEY, pet_name TEXT NOT NULL,
                        species TEXT NOT NULL, health INTEGER NOT NULL DEFAULT 100,
                        happiness INTEGER NOT NULL DEFAULT 100,
                        status TEXT NOT NULL DEFAULT 'living', last_care_date TEXT,
                        adopted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        died_at TEXT, cause TEXT
                    );
                    """
                )
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(10,'unified_home_pet_transaction_schema')"
                )
            if 11 not in applied:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS ai_action_events (
                        event_key TEXT PRIMARY KEY,
                        group_id TEXT NOT NULL,
                        source TEXT NOT NULL,
                        payload TEXT NOT NULL DEFAULT '{}',
                        created_ts REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_ai_action_events_group_time
                    ON ai_action_events(group_id,created_ts);
                    """
                )
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(11,'idempotent_ai_action_batches')"
                )
            if 12 not in applied:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS chat_events (
                        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_key TEXT NOT NULL UNIQUE,
                        platform_message_id TEXT NOT NULL DEFAULT '',
                        group_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        display_name TEXT NOT NULL DEFAULT '',
                        message_text TEXT NOT NULL,
                        segments TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(segments)),
                        reply_to_message_id TEXT NOT NULL DEFAULT '',
                        mentioned_user_ids TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(mentioned_user_ids)),
                        created_ts REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_chat_events_group_time
                    ON chat_events(group_id,created_ts,event_id);
                    CREATE INDEX IF NOT EXISTS idx_chat_events_user_id
                    ON chat_events(user_id,event_id);
                    CREATE TABLE IF NOT EXISTS interaction_events (
                        interaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        group_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        display_name TEXT NOT NULL DEFAULT '',
                        interaction_type TEXT NOT NULL,
                        created_ts REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_interaction_events_group_time
                    ON interaction_events(group_id,created_ts,interaction_id);
                    CREATE TABLE IF NOT EXISTS memory_records (
                        memory_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id TEXT NOT NULL,
                        group_id TEXT NOT NULL DEFAULT '',
                        memory_kind TEXT NOT NULL,
                        content TEXT NOT NULL,
                        source TEXT NOT NULL,
                        source_event_id TEXT NOT NULL DEFAULT '',
                        importance INTEGER NOT NULL DEFAULT 50,
                        confidence REAL NOT NULL DEFAULT 1.0,
                        expires_ts REAL,
                        permanent INTEGER NOT NULL DEFAULT 0,
                        created_ts REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_memory_records_user_recall
                    ON memory_records(user_id,permanent,expires_ts,importance,created_ts);
                    CREATE TABLE IF NOT EXISTS memory_cursors (
                        user_id TEXT PRIMARY KEY,
                        last_chat_event_id INTEGER NOT NULL DEFAULT 0,
                        updated_ts REAL NOT NULL
                    );
                    """
                )
                self._backfill_legacy_chat_events()
                self._backfill_legacy_memories()
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(12,'structured_chat_and_layered_memory')"
                )
            cooking_schema_exists = self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='cooking_pantry'"
            ).fetchone() is not None
            if 14 not in applied or not cooking_schema_exists:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS cooking_profiles (
                        user_id TEXT PRIMARY KEY,
                        reputation INTEGER NOT NULL DEFAULT 0 CHECK(reputation >= 0),
                        recipe_pages INTEGER NOT NULL DEFAULT 0 CHECK(recipe_pages >= 0),
                        tableware_fragments INTEGER NOT NULL DEFAULT 0 CHECK(tableware_fragments >= 0),
                        tableware_tier INTEGER NOT NULL DEFAULT 0 CHECK(tableware_tier BETWEEN 0 AND 5),
                        furniture_tier INTEGER NOT NULL DEFAULT 0 CHECK(furniture_tier BETWEEN 0 AND 5),
                        daily_favor_date TEXT NOT NULL DEFAULT '',
                        daily_favor_gained INTEGER NOT NULL DEFAULT 0 CHECK(daily_favor_gained >= 0),
                        daily_cook_date TEXT NOT NULL DEFAULT '',
                        daily_cook_count INTEGER NOT NULL DEFAULT 0 CHECK(daily_cook_count >= 0),
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE IF NOT EXISTS cooking_pantry (
                        user_id TEXT NOT NULL,
                        item_name TEXT NOT NULL,
                        quantity INTEGER NOT NULL CHECK(quantity > 0),
                        PRIMARY KEY(user_id,item_name)
                    );
                    CREATE INDEX IF NOT EXISTS idx_cooking_pantry_item
                    ON cooking_pantry(item_name,user_id);
                    CREATE TABLE IF NOT EXISTS cooking_recipe_mastery (
                        user_id TEXT NOT NULL,
                        recipe_name TEXT NOT NULL,
                        times_cooked INTEGER NOT NULL DEFAULT 0 CHECK(times_cooked >= 0),
                        mastery_xp INTEGER NOT NULL DEFAULT 0 CHECK(mastery_xp >= 0),
                        stars INTEGER NOT NULL DEFAULT 0 CHECK(stars BETWEEN 0 AND 5),
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(user_id,recipe_name)
                    );
                    CREATE TABLE IF NOT EXISTS cooking_recipe_stats (
                        recipe_name TEXT PRIMARY KEY,
                        total_success INTEGER NOT NULL DEFAULT 0 CHECK(total_success >= 0),
                        first_user_id TEXT NOT NULL DEFAULT '',
                        first_user_name TEXT NOT NULL DEFAULT '',
                        first_ts REAL
                    );
                    CREATE TABLE IF NOT EXISTS cooking_order_claims (
                        user_id TEXT NOT NULL,
                        order_key TEXT NOT NULL,
                        completed_date TEXT NOT NULL,
                        reputation_reward INTEGER NOT NULL DEFAULT 0,
                        page_reward INTEGER NOT NULL DEFAULT 0,
                        completed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(user_id,order_key)
                    );
                    CREATE TABLE IF NOT EXISTS cooking_settlements (
                        event_key TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        recipe_name TEXT NOT NULL,
                        outcome TEXT NOT NULL,
                        destination TEXT NOT NULL,
                        details TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(details)),
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_cooking_settlements_user
                    ON cooking_settlements(user_id,created_at);
                    """
                )
                self._backfill_cooking_domain()
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(14,'normalized_cooking_domain') "
                    "ON CONFLICT(version) DO UPDATE SET name=excluded.name"
                )
            saved_dish_schema_exists = self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='cooking_saved_dishes'"
            ).fetchone() is not None
            if 15 not in applied or not saved_dish_schema_exists:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS cooking_saved_dishes (
                        dish_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id TEXT NOT NULL,
                        recipe_name TEXT NOT NULL,
                        reward_payload TEXT NOT NULL DEFAULT '{}'
                            CHECK(json_valid(reward_payload)),
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_cooking_saved_dishes_owner
                    ON cooking_saved_dishes(user_id,recipe_name,dish_id);
                    """
                )
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(15,'saved_dish_reward_payloads') "
                    "ON CONFLICT(version) DO UPDATE SET name=excluded.name"
                )
            if 16 not in applied:
                self._backfill_legacy_journey_furniture_recipes()
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(16,'journey_furniture_recipe_discovery')"
                )
            if 17 not in applied:
                profile_columns = {
                    str(row[1])
                    for row in self.connection.execute(
                        "PRAGMA table_info(cooking_profiles)"
                    ).fetchall()
                }
                additive_columns = {
                    "lifetime_reputation": (
                        "INTEGER NOT NULL DEFAULT 0 "
                        "CHECK(lifetime_reputation >= 0)"
                    ),
                    "daily_energy_date": "TEXT NOT NULL DEFAULT ''",
                    "daily_energy_spent": (
                        "INTEGER NOT NULL DEFAULT 0 "
                        "CHECK(daily_energy_spent BETWEEN 0 AND 100)"
                    ),
                    "daily_completion_page_date": "TEXT NOT NULL DEFAULT ''",
                }
                for column_name, declaration in additive_columns.items():
                    if column_name not in profile_columns:
                        self.connection.execute(
                            f"ALTER TABLE cooking_profiles "
                            f"ADD COLUMN {column_name} {declaration}"
                        )
                # 部署当天不能让已经用过旧三次额度的玩家再拿一整管精力。
                # 一、二次按中档料理折算；三次视为旧额度已经完整用尽。
                self.connection.execute(
                    "UPDATE cooking_profiles SET "
                    "daily_energy_date=daily_cook_date,"
                    "daily_energy_spent=CASE "
                    "WHEN daily_cook_count>=3 THEN 100 "
                    "WHEN daily_cook_count=2 THEN 70 "
                    "WHEN daily_cook_count=1 THEN 35 ELSE 0 END,"
                    "daily_completion_page_date=CASE "
                    "WHEN daily_cook_count>=3 THEN daily_cook_date "
                    "ELSE daily_completion_page_date END "
                    "WHERE daily_energy_date=''"
                )
                # 厨房家具消耗的是“可用声望”，不该抹掉玩家曾经赢得的口碑。
                # 老账号按当前余额与已经购买的家具费用恢复终身声望。
                furniture_spend = (
                    "CASE furniture_tier "
                    "WHEN 1 THEN 30 WHEN 2 THEN 110 WHEN 3 THEN 290 "
                    "WHEN 4 THEN 650 WHEN 5 THEN 1350 ELSE 0 END"
                )
                self.connection.execute(
                    "UPDATE cooking_profiles SET lifetime_reputation="
                    f"MAX(lifetime_reputation,reputation+{furniture_spend})"
                )
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS cooking_recipe_restorations (
                        user_id TEXT NOT NULL,
                        book_name TEXT NOT NULL,
                        restored_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(user_id,book_name)
                    );
                    CREATE TABLE IF NOT EXISTS cooking_group_banquet_contributions (
                        group_id TEXT NOT NULL,
                        week_key TEXT NOT NULL,
                        role TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        user_name TEXT NOT NULL DEFAULT '',
                        recipe_name TEXT NOT NULL,
                        stars INTEGER NOT NULL DEFAULT 0 CHECK(stars BETWEEN 0 AND 5),
                        contributed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(group_id,week_key,role),
                        UNIQUE(group_id,week_key,user_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_cooking_group_banquet_week
                    ON cooking_group_banquet_contributions(group_id,week_key);
                    CREATE TABLE IF NOT EXISTS cooking_blind_discoveries (
                        user_id TEXT NOT NULL,
                        recipe_name TEXT NOT NULL,
                        discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(user_id,recipe_name)
                    );
                    """
                )
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(17,'cooking_energy_restoration_and_group_banquets')"
                )
            weather_preparation_schema_exists = self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='weather_preparations'"
            ).fetchone() is not None
            if 18 not in applied or not weather_preparation_schema_exists:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS weather_preparations (
                        user_id TEXT PRIMARY KEY,
                        target_date TEXT NOT NULL,
                        system_name TEXT NOT NULL,
                        option_name TEXT NOT NULL DEFAULT '',
                        reserved_item TEXT NOT NULL,
                        uses_total INTEGER NOT NULL CHECK(uses_total > 0),
                        uses_remaining INTEGER NOT NULL CHECK(uses_remaining >= 0),
                        activated INTEGER NOT NULL DEFAULT 0 CHECK(activated IN (0,1)),
                        prepared_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_weather_preparations_date
                    ON weather_preparations(target_date,system_name);
                    CREATE TABLE IF NOT EXISTS cooking_weather_notes (
                        user_id TEXT NOT NULL,
                        weather TEXT NOT NULL,
                        recipe_name TEXT NOT NULL,
                        heat_choice TEXT NOT NULL,
                        success_delta REAL NOT NULL DEFAULT 0,
                        masterpiece_delta REAL NOT NULL DEFAULT 0,
                        first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(user_id,weather,recipe_name,heat_choice)
                    );
                    """
                )
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(18,'weather_preparations_and_cooking_notes') "
                    "ON CONFLICT(version) DO UPDATE SET name=excluded.name"
                )
            weather_forecast_schema_exists = self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='weather_forecasts'"
            ).fetchone() is not None
            if 19 not in applied or not weather_forecast_schema_exists:
                self.connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS weather_forecasts (
                        observer_id TEXT NOT NULL,
                        observed_date TEXT NOT NULL,
                        target_date TEXT NOT NULL,
                        group_id TEXT NOT NULL DEFAULT '',
                        station_owner_id TEXT NOT NULL,
                        station_level INTEGER NOT NULL CHECK(station_level BETWEEN 1 AND 3),
                        predicted_family TEXT NOT NULL,
                        predicted_intensity TEXT NOT NULL,
                        predicted_name TEXT NOT NULL,
                        family_correct INTEGER NOT NULL CHECK(family_correct IN (0,1)),
                        intensity_correct INTEGER NOT NULL CHECK(intensity_correct IN (0,1)),
                        fish_cost INTEGER NOT NULL DEFAULT 0 CHECK(fish_cost >= 0),
                        owner_share INTEGER NOT NULL DEFAULT 0 CHECK(owner_share >= 0),
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(observer_id,observed_date)
                    );
                    CREATE INDEX IF NOT EXISTS idx_weather_forecasts_owner_date
                    ON weather_forecasts(station_owner_id,observed_date);
                    """
                )
                self.connection.execute(
                    "INSERT INTO schema_migrations(version,name) VALUES "
                    "(19,'weather_station_forecasts') "
                    "ON CONFLICT(version) DO UPDATE SET name=excluded.name"
                )

    def _backfill_legacy_journey_furniture_recipes(self) -> None:
        """保留解锁条件引入前已获得的菜谱和旅途家具。"""
        users_table = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        if not users_table:
            return

        legacy_public_recipes = {
            "以太观景窗", "织梦留声瓶", "审计纸鹤屏风", "漂流贝壳灯",
        }
        journey_furniture = legacy_public_recipes | {
            "宠物药草暖炉", "云朵吊篮", "归航星灯",
        }
        for row in self.connection.execute("SELECT id FROM users").fetchall():
            user_id = str(row[0])
            attributes = self.get_attributes(user_id)
            known = {
                str(name)
                for name in attributes.get("home_furniture_recipes", [])
                if str(name) in journey_furniture
            }
            known.update(legacy_public_recipes)
            known.update(
                str(item)
                for item in self.get_inventory(user_id)
                if str(item) in journey_furniture
            )
            housing = dict(attributes.get("housing") or {})
            known.update(
                str(item)
                for item in housing.get("furniture", [])
                if str(item) in journey_furniture
            )
            self._set_attribute_in_transaction(
                user_id, "home_furniture_recipes", sorted(known)
            )

    def _backfill_cooking_domain(self) -> None:
        """保留旧首次烹饪计数及今天已经使用的次数。"""
        documents = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_records'"
        ).fetchone()
        if documents:
            for row in self.connection.execute(
                "SELECT data FROM document_records WHERE table_name='server_stats'"
            ):
                try:
                    value = json.loads(row[0] or "{}")
                except (TypeError, ValueError):
                    continue
                if value.get("id") != "global_recipe_stats":
                    continue
                counts = dict(value.get("counts") or {})
                first_cooks = dict(value.get("first_cooks") or {})
                for recipe_name, total_success in counts.items():
                    first = dict(first_cooks.get(recipe_name) or {})
                    self.connection.execute(
                        "INSERT OR IGNORE INTO cooking_recipe_stats"
                        "(recipe_name,total_success,first_user_id,first_user_name,first_ts) "
                        "VALUES (?,?,?,?,?)",
                        (
                            str(recipe_name), max(0, int(total_success)),
                            str(first.get("user_id", "")),
                            str(first.get("user_name", "")),
                            first.get("timestamp"),
                        ),
                    )
                break

        attributes = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_attributes'"
        ).fetchone()
        if not attributes:
            return
        rows = self.connection.execute(
            "SELECT user_id,attribute_key,value FROM user_attributes "
            "WHERE attribute_key IN ('last_cooking_date','daily_cooking_count')"
        ).fetchall()
        state: dict[str, dict[str, Any]] = {}
        for user_id, key, raw in rows:
            try:
                state.setdefault(str(user_id), {})[str(key)] = json.loads(raw)
            except (TypeError, ValueError):
                continue
        for user_id, values in state.items():
            cook_date = str(values.get("last_cooking_date", ""))
            cook_count = max(0, int(values.get("daily_cooking_count", 0) or 0))
            self.connection.execute(
                "INSERT OR IGNORE INTO cooking_profiles"
                "(user_id,daily_cook_date,daily_cook_count) VALUES (?,?,?)",
                (user_id, cook_date, cook_count),
            )

    def _normalize_group_investments(self) -> None:
        """规范化旧共享投资状态，保留已有进度。"""
        table = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_records'"
        ).fetchone()
        if not table:
            return
        rows = self.connection.execute(
            "SELECT doc_id, data FROM document_records WHERE table_name='groups'"
        ).fetchall()
        for row in rows:
            try:
                group = json.loads(row["data"] or "{}")
            except (TypeError, ValueError):
                continue
            group_id = str(group.get("id", ""))
            if not group_id:
                continue
            normalized, changed = normalize_group_investment(group, group_id)
            if changed:
                self.connection.execute(
                    "UPDATE document_records SET data=?, revision=revision+1, "
                    "updated_at=CURRENT_TIMESTAMP WHERE table_name='groups' AND doc_id=?",
                    (self._encode(normalized), int(row["doc_id"])),
                )

    def _backfill_legacy_chat_events(self) -> None:
        table = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_records'"
        ).fetchone()
        if not table:
            return
        rows = self.connection.execute(
            "SELECT doc_id,data FROM document_records WHERE table_name='chat_logs' "
            "ORDER BY doc_id"
        ).fetchall()
        for row in rows:
            try:
                value = json.loads(row["data"] or "{}")
            except (TypeError, ValueError):
                continue
            group_id = str(value.get("group_id", ""))
            user_id = str(value.get("user_id", ""))
            message = str(value.get("message", ""))
            if not group_id or not user_id or not message:
                continue
            self.connection.execute(
                "INSERT OR IGNORE INTO chat_events"
                "(event_key,group_id,user_id,display_name,message_text,created_ts) "
                "VALUES (?,?,?,?,?,?)",
                (f"legacy:{int(row['doc_id'])}", group_id, user_id,
                 str(value.get("nickname", "")), message,
                 float(value.get("timestamp", 0.0) or 0.0)),
            )

    def _backfill_legacy_memories(self) -> None:
        columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(users)")
        }
        if "memories" not in columns:
            return
        for row in self.connection.execute("SELECT id,memories FROM users"):
            try:
                memories = json.loads(row["memories"] or "[]")
            except (TypeError, ValueError):
                continue
            for index, memory in enumerate(memories):
                if not isinstance(memory, dict) or not memory.get("content"):
                    continue
                memory_type = str(memory.get("type", "event"))
                policy = memory_policy(memory_type)
                created_ts = float(memory.get("timestamp", 0.0) or 0.0)
                self.connection.execute(
                    "INSERT INTO memory_records"
                    "(user_id,group_id,memory_kind,content,source,source_event_id,"
                    "importance,confidence,expires_ts,permanent,created_ts) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (str(row["id"]), "", str(policy["kind"]), str(memory["content"]),
                     f"legacy_memory:{memory_type}", f"legacy:{row['id']}:{index}",
                     int(policy["importance"]), 1.0, memory.get("expires_at"),
                     int(bool(policy["permanent"])), created_ts),
                )

    def _backfill_legacy_buffs(self) -> None:
        table = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        if not table:
            return
        for row in self.connection.execute("SELECT id, extra_data FROM users"):
            try:
                extra = json.loads(row["extra_data"] or "{}")
                buffs = extra.get("active_buffs", [])
            except (TypeError, ValueError, AttributeError):
                buffs = []
            self._replace_rows(str(row["id"]), buffs)
            self.connection.execute(
                "INSERT OR IGNORE INTO user_buff_state(user_id, revision) VALUES (?, 0)",
                (str(row["id"]),),
            )

    def _backfill_inventory_and_assets(self) -> None:
        columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(users)").fetchall()
        }
        if not {"id", "inventory"}.issubset(columns):
            return
        select_columns = "id, inventory" + (", fish_count" if "fish_count" in columns else "")
        for row in self.connection.execute(f"SELECT {select_columns} FROM users"):
            user_id = str(row[0])
            try:
                inventory = json.loads(row[1] or "[]")
            except (TypeError, ValueError):
                inventory = []
            self.connection.executemany(
                "INSERT INTO user_inventory(user_id, position, item_name) VALUES (?, ?, ?)",
                [(user_id, position, item) for position, item in enumerate(inventory) if isinstance(item, str)],
            )
            if "fish_count" in columns:
                balance = int(row[2] or 0)
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id, asset_type, delta, balance_after, reason, metadata) "
                    "VALUES (?, 'fish_count', ?, ?, 'opening_balance', '{}')",
                    (user_id, balance, balance),
                )

    def _backfill_user_attributes(self) -> None:
        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(users)")}
        if not {"id", "extra_data"}.issubset(columns):
            return
        for user_id, raw in self.connection.execute("SELECT id, extra_data FROM users"):
            try:
                attributes = json.loads(raw or "{}")
            except (TypeError, ValueError):
                attributes = {}
            if not isinstance(attributes, dict):
                continue
            attributes.pop("active_buffs", None)
            self.connection.executemany(
                "INSERT INTO user_attributes(user_id, attribute_key, value) VALUES (?, ?, ?)",
                [(str(user_id), key, self._encode(value)) for key, value in attributes.items()],
            )

    def get_attributes(self, user_id: str) -> dict[str, Any]:
        rows = self.connection.execute(
            "SELECT attribute_key, value FROM user_attributes WHERE user_id = ?", (str(user_id),)
        ).fetchall()
        return {row[0]: json.loads(row[1]) for row in rows}

    def update_attributes(self, user_id: str, values: Mapping[str, Any]) -> None:
        if not values:
            return
        with self._lock, self.connection:
            self.connection.executemany(
                "INSERT INTO user_attributes(user_id, attribute_key, value) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id, attribute_key) DO UPDATE SET value = excluded.value, "
                "revision = user_attributes.revision + 1, updated_at = CURRENT_TIMESTAMP",
                [(str(user_id), key, self._encode(value)) for key, value in values.items()],
            )

    def _set_attribute_in_transaction(self, user_id: str, key: str, value: Any) -> None:
        self.connection.execute(
            "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
            "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value,"
            "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
            (str(user_id), str(key), self._encode(value)),
        )

    def get_inventory(self, user_id: str) -> list[str]:
        rows = self.connection.execute(
            "SELECT item_name FROM user_inventory WHERE user_id = ? ORDER BY position",
            (str(user_id),),
        ).fetchall()
        return [row[0] for row in rows]

    def replace_inventory(self, user_id: str, inventory: Iterable[str]) -> None:
        values = list(inventory)
        if not all(isinstance(item, str) for item in values):
            raise TypeError("inventory only supports string item names")
        with self._lock, self.connection:
            self.connection.execute("DELETE FROM user_inventory WHERE user_id = ?", (str(user_id),))
            self.connection.executemany(
                "INSERT INTO user_inventory(user_id, position, item_name) VALUES (?, ?, ?)",
                [(str(user_id), position, item) for position, item in enumerate(values)],
            )

    def _weather_preparation_row(self, user_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM weather_preparations WHERE user_id=?",
            (str(user_id),),
        ).fetchone()
        return dict(row) if row else None

    def get_weather_preparation(self, user_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._weather_preparation_row(str(user_id))

    def get_weather_forecast(
        self, observer_id: str, observed_date: str
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT * FROM weather_forecasts WHERE observer_id=? AND observed_date=?",
                (str(observer_id), str(observed_date)),
            ).fetchone()
            return dict(row) if row else None

    def observe_weather(
        self,
        observer_id: str,
        *,
        group_id: str,
        station_owner_id: str,
        observed_date: str,
        forecast: Mapping[str, Any],
        station_level: int,
        durability_max: int,
        guest_limit: int,
        visitor_cost: int,
        owner_share: int,
    ) -> dict[str, Any]:
        """原子结算一次观风台使用，防止重复扣款、透支耐久或重复刷新。"""

        observer_id = str(observer_id)
        station_owner_id = str(station_owner_id)
        observed_date = str(observed_date)
        station_level = max(1, min(3, int(station_level)))
        visitor_cost = max(0, int(visitor_cost)) if observer_id != station_owner_id else 0
        owner_share = min(visitor_cost, max(0, int(owner_share)))
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                existing = self.connection.execute(
                    "SELECT * FROM weather_forecasts WHERE observer_id=? AND observed_date=?",
                    (observer_id, observed_date),
                ).fetchone()
                if existing:
                    self.connection.commit()
                    return {**dict(existing), "cached": True}

                from .world_weather import weather_station_level

                owner_attributes = self.get_attributes(station_owner_id)
                housing = copy.deepcopy(dict(owner_attributes.get("housing") or {}))
                if weather_station_level(housing) != station_level:
                    raise ValueError("weather station changed")

                previous_cap = max(0, int(housing.get("weather_station_durability_cap", 0) or 0))
                if previous_cap:
                    durability = max(0, int(housing.get("weather_station_durability", 0) or 0))
                    if durability_max > previous_cap:
                        durability += durability_max - previous_cap
                else:
                    durability = durability_max
                durability = min(durability_max, durability)
                if durability <= 0:
                    raise ValueError("weather station needs maintenance")

                if str(housing.get("weather_station_use_date", "")) != observed_date:
                    housing["weather_station_use_date"] = observed_date
                    housing["weather_station_guest_uses"] = 0
                guest_uses = max(0, int(housing.get("weather_station_guest_uses", 0) or 0))
                if observer_id != station_owner_id:
                    if guest_uses >= max(1, int(guest_limit)):
                        raise ValueError("weather station guest limit")
                    owner_observed = self.connection.execute(
                        "SELECT 1 FROM weather_forecasts "
                        "WHERE observer_id=? AND observed_date=?",
                        (station_owner_id, observed_date),
                    ).fetchone()
                    if durability <= 1 and not owner_observed:
                        raise ValueError("weather station owner reserve")
                    guest_uses += 1

                observer_row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (observer_id,)
                ).fetchone()
                owner_row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (station_owner_id,)
                ).fetchone()
                if observer_row is None or owner_row is None:
                    raise ValueError("weather station user missing")
                observer_before = int(observer_row[0] or 0)
                owner_before = int(owner_row[0] or 0)
                if observer_before < visitor_cost:
                    raise ValueError("insufficient fish balance")

                if visitor_cost:
                    observer_after = observer_before - visitor_cost
                    owner_after = owner_before + owner_share
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?",
                        (observer_after, observer_id),
                    )
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?",
                        (owner_after, station_owner_id),
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (
                            observer_id, -visitor_cost, observer_after,
                            "weather_station_visit",
                            self._encode({"station_owner_id": station_owner_id}),
                        ),
                    )
                    if owner_share:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                            "VALUES (?,'fish_count',?,?,?,?)",
                            (
                                station_owner_id, owner_share, owner_after,
                                "weather_station_guest_income",
                                self._encode({"visitor_id": observer_id}),
                            ),
                        )

                housing["weather_station_durability"] = durability - 1
                housing["weather_station_durability_cap"] = int(durability_max)
                housing["weather_station_guest_uses"] = guest_uses
                self._set_attribute_in_transaction(station_owner_id, "housing", housing)
                values = (
                    observer_id, observed_date, str(forecast["target_date"]), str(group_id),
                    station_owner_id, station_level, str(forecast["predicted_family"]),
                    str(forecast["predicted_intensity"]), str(forecast["predicted_name"]),
                    int(bool(forecast["family_correct"])),
                    int(bool(forecast["intensity_correct"])), visitor_cost, owner_share,
                )
                self.connection.execute(
                    "INSERT INTO weather_forecasts(observer_id,observed_date,target_date,group_id,"
                    "station_owner_id,station_level,predicted_family,predicted_intensity,predicted_name,"
                    "family_correct,intensity_correct,fish_cost,owner_share) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    values,
                )
                row = self.connection.execute(
                    "SELECT * FROM weather_forecasts WHERE observer_id=? AND observed_date=?",
                    (observer_id, observed_date),
                ).fetchone()
                self.connection.commit()
                return {
                    **dict(row), "cached": False,
                    "durability_remaining": durability - 1,
                    "durability_max": int(durability_max),
                }
            except Exception:
                self.connection.rollback()
                raise

    def _refund_weather_preparation_in_transaction(
        self, row: Mapping[str, Any], *, reason: str
    ) -> None:
        user_id = str(row["user_id"])
        before = self.get_inventory(user_id)
        after = list(before)
        after.append(str(row["reserved_item"]))
        self._replace_inventory_in_transaction(user_id, after)
        self._record_inventory_delta_in_transaction(
            user_id, before, after, reason
        )

    def settle_expired_weather_preparation(
        self, user_id: str, today: str
    ) -> dict[str, Any] | None:
        """清理过期整备；从未触发的预留用具原样退回。"""

        user_id, today = str(user_id), str(today)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._weather_preparation_row(user_id)
                if not row or str(row["target_date"]) >= today:
                    self.connection.commit()
                    return None
                refunded = not bool(row["activated"])
                if refunded:
                    self._refund_weather_preparation_in_transaction(
                        row, reason="weather_preparation_unused_refund"
                    )
                self.connection.execute(
                    "DELETE FROM weather_preparations WHERE user_id=?", (user_id,)
                )
                self.connection.commit()
                return {**row, "refunded": refunded}
            except Exception:
                self.connection.rollback()
                raise

    def prepare_weather_preparation(
        self,
        user_id: str,
        *,
        target_date: str,
        system_name: str,
        option_name: str,
        reserved_item: str,
        uses_total: int,
    ) -> dict[str, Any]:
        """原子替换明日整备，并把用具从背包转入预留状态。"""

        user_id = str(user_id)
        uses_total = max(1, int(uses_total))
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                existing = self._weather_preparation_row(user_id)
                if existing:
                    if bool(existing["activated"]):
                        raise ValueError("weather preparation already activated")
                    self._refund_weather_preparation_in_transaction(
                        existing, reason="weather_preparation_changed_refund"
                    )
                    self.connection.execute(
                        "DELETE FROM weather_preparations WHERE user_id=?", (user_id,)
                    )

                before = self.get_inventory(user_id)
                after = list(before)
                if reserved_item not in after:
                    raise ValueError("weather preparation item missing")
                if reserved_item == "油封火绳":
                    durability = self.get_attributes(user_id).get(
                        "item_durability", {}
                    )
                    if not isinstance(durability, dict):
                        durability = {}
                    active_uses = int(durability.get(reserved_item, 2))
                    if active_uses < 2 and after.count(reserved_item) < 2:
                        raise ValueError("partial weather preparation item")
                after.remove(reserved_item)
                self._replace_inventory_in_transaction(user_id, after)
                self._record_inventory_delta_in_transaction(
                    user_id, before, after, "weather_preparation_reserved"
                )
                self.connection.execute(
                    "INSERT INTO weather_preparations"
                    "(user_id,target_date,system_name,option_name,reserved_item,"
                    "uses_total,uses_remaining,activated) VALUES (?,?,?,?,?,?,?,0)",
                    (
                        user_id, str(target_date), str(system_name), str(option_name),
                        str(reserved_item), uses_total, uses_total,
                    ),
                )
                self.connection.commit()
                return self._weather_preparation_row(user_id) or {}
            except Exception:
                self.connection.rollback()
                raise

    def cancel_weather_preparation(self, user_id: str) -> dict[str, Any] | None:
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._weather_preparation_row(user_id)
                if not row:
                    self.connection.commit()
                    return None
                if bool(row["activated"]):
                    raise ValueError("weather preparation already activated")
                self._refund_weather_preparation_in_transaction(
                    row, reason="weather_preparation_cancelled"
                )
                self.connection.execute(
                    "DELETE FROM weather_preparations WHERE user_id=?", (user_id,)
                )
                self.connection.commit()
                return {**row, "refunded": True}
            except Exception:
                self.connection.rollback()
                raise

    def activate_weather_preparation(
        self,
        user_id: str,
        *,
        target_date: str,
        system_name: str,
        consume_use: bool = False,
    ) -> dict[str, Any] | None:
        """激活当日整备；计次整备每次原子扣减一次。"""

        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._weather_preparation_row(user_id)
                if (
                    not row
                    or str(row["target_date"]) != str(target_date)
                    or str(row["system_name"]) != str(system_name)
                ):
                    self.connection.commit()
                    return None
                remaining = int(row["uses_remaining"])
                if consume_use and remaining <= 0:
                    self.connection.commit()
                    return None
                next_remaining = remaining - 1 if consume_use else remaining
                self.connection.execute(
                    "UPDATE weather_preparations SET activated=1,uses_remaining=? "
                    "WHERE user_id=?",
                    (next_remaining, user_id),
                )
                self.connection.commit()
                return {
                    **row,
                    "activated": 1,
                    "uses_remaining": next_remaining,
                }
            except Exception:
                self.connection.rollback()
                raise

    def record_asset_change(
        self, user_id: str, asset_type: str, before: int, after: int, reason: str = "legacy_service_update"
    ) -> None:
        if before == after:
            return
        with self._lock, self.connection:
            self.connection.execute(
                "INSERT INTO asset_ledger(user_id, asset_type, delta, balance_after, reason) VALUES (?, ?, ?, ?, ?)",
                (str(user_id), asset_type, int(after) - int(before), int(after), reason),
            )

    def update_player(self, user_id: str, payload: Mapping[str, Any], known_columns: set[str]) -> None:
        """在同一事务中更新玩家各项存储和资产流水。"""
        if not payload:
            return
        user_id = str(user_id)
        with self._lock:
            owns_transaction = not self.connection.in_transaction
            if owns_transaction:
                self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count, bank_savings FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                if row is None:
                    self.connection.execute("INSERT INTO users(id) VALUES (?)", (user_id,))
                    old_fish, old_bank = 0, 0
                else:
                    old_fish = int(row[0] or 0)
                    try:
                        old_bank = int(json.loads(row[1] or "{}").get("balance", 0))
                    except (TypeError, ValueError, AttributeError):
                        old_bank = 0

                if "fish_count" in payload and int(payload["fish_count"]) < 0:
                    raise ValueError("fish_count cannot be negative")
                if isinstance(payload.get("bank_savings"), dict):
                    if int(payload["bank_savings"].get("balance", 0)) < 0:
                        raise ValueError("bank balance cannot be negative")

                if "active_buffs" in payload:
                    incoming = payload["active_buffs"]
                    self.connection.execute(
                        "INSERT OR IGNORE INTO user_buff_state(user_id, revision) VALUES (?, 0)", (user_id,)
                    )
                    current = self.get_buffs(user_id)
                    if isinstance(incoming, VersionedBuffList):
                        expected = incoming.revision
                    elif list(incoming) == list(current):
                        expected = None
                    elif not current:
                        expected = current.revision
                    else:
                        raise ConcurrentBuffUpdate(
                            f"unversioned active_buffs replacement refused for user {user_id}"
                        )
                    if expected is not None:
                        state = self.connection.execute(
                            "UPDATE user_buff_state SET revision = revision + 1 "
                            "WHERE user_id = ? AND revision = ?", (user_id, expected)
                        )
                        if state.rowcount != 1:
                            raise ConcurrentBuffUpdate(f"stale active_buffs write for user {user_id}")
                        self._replace_rows(user_id, incoming)

                if "inventory" in payload:
                    values = list(payload["inventory"])
                    if not all(isinstance(item, str) for item in values):
                        raise TypeError("inventory only supports string item names")
                    self.connection.execute("DELETE FROM user_inventory WHERE user_id = ?", (user_id,))
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id, position, item_name) VALUES (?, ?, ?)",
                        [(user_id, position, item) for position, item in enumerate(values)],
                    )

                attributes = {
                    key: value for key, value in payload.items()
                    if key not in known_columns and key not in {"id", "active_buffs", "inventory"}
                }
                if attributes:
                    self.connection.executemany(
                        "INSERT INTO user_attributes(user_id, attribute_key, value) VALUES (?, ?, ?) "
                        "ON CONFLICT(user_id, attribute_key) DO UPDATE SET value = excluded.value, "
                        "revision = user_attributes.revision + 1, updated_at = CURRENT_TIMESTAMP",
                        [(user_id, key, self._encode(value)) for key, value in attributes.items()],
                    )

                fixed = {
                    key: value for key, value in payload.items()
                    if key in known_columns and key not in {"id", "extra_data", "inventory"}
                }
                if fixed:
                    clauses, values = [], []
                    for key, value in fixed.items():
                        clauses.append(f'"{key}" = ?')
                        values.append(self._encode(value) if isinstance(value, (dict, list)) else value)
                    self.connection.execute(
                        f"UPDATE users SET {', '.join(clauses)} WHERE id = ?", (*values, user_id)
                    )

                # item_durability 曾经同时保存在 users JSON 字段和
                # user_attributes 兼容表中。读取旧玩家时，兼容表会覆盖前者；
                # 因此这里只更新 users 会让下一次使用重新读到旧耐久。
                # 在同一事务里同步两份数据，既保留旧存档兼容，也避免钓鱼
                # 装备的耐久消耗被后续读取悄悄回滚。
                if (
                    "item_durability" in payload
                    and "item_durability" in known_columns
                ):
                    durability = payload["item_durability"]
                    if not isinstance(durability, Mapping):
                        raise TypeError("item_durability must be a mapping")
                    self._set_attribute_in_transaction(
                        user_id, "item_durability", copy.deepcopy(dict(durability))
                    )

                if "fish_count" in payload:
                    after = int(payload["fish_count"])
                    if after != old_fish:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id, asset_type, delta, balance_after, reason) "
                            "VALUES (?, 'fish_count', ?, ?, 'player_service_update')",
                            (user_id, after - old_fish, after),
                        )
                if isinstance(payload.get("bank_savings"), dict):
                    after = int(payload["bank_savings"].get("balance", 0))
                    if after != old_bank:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id, asset_type, delta, balance_after, reason) "
                            "VALUES (?, 'bank_balance', ?, ?, 'player_service_update')",
                            (user_id, after - old_bank, after),
                        )
                if owns_transaction:
                    self.connection.commit()
            except Exception:
                if owns_transaction:
                    self.connection.rollback()
                raise

    def _adjust_vault_in_transaction(
        self, delta: int, source: str | Mapping[str, int], metadata: Mapping[str, Any] | None = None
    ) -> int:
        delta = int(delta)
        row = self.connection.execute(
            "SELECT data FROM server_stats WHERE id = 'niannian_vault_core'"
        ).fetchone()
        try:
            state = json.loads(row[0] or "{}") if row else {}
        except (TypeError, ValueError):
            state = {}
        balance = int(state.get("niannian_piggy_bank", 0)) + delta
        if balance < 0:
            raise ValueError("niannian vault balance cannot be negative")
        sources = dict(state.get("niannian_piggy_bank_sources", {}))
        changes = dict(source) if isinstance(source, Mapping) else {source: delta}
        for source_name, source_delta in changes.items():
            sources[str(source_name)] = int(sources.get(str(source_name), 0)) + int(source_delta)
        state["niannian_piggy_bank"] = balance
        state["niannian_piggy_bank_sources"] = sources
        self.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (self._encode(state),),
        )
        self.connection.execute(
            "INSERT INTO vault_ledger(delta,balance_after,source,metadata) VALUES (?,?,?,?)",
            (delta, balance, str(source) if isinstance(source, str) else "multiple",
             self._encode({"source_changes": changes, **dict(metadata or {})})),
        )
        return balance

    def update_player_and_vault(
        self, user_id: str, payload: Mapping[str, Any], known_columns: set[str],
        vault_delta: int, vault_source: str | Mapping[str, int],
    ) -> None:
        """将玩家操作与对应小金库变动一起提交。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                self.update_player(str(user_id), payload, known_columns)
                if vault_delta:
                    self._adjust_vault_in_transaction(vault_delta, vault_source, {"user_id": str(user_id)})
                self.connection.commit()
            except Exception:
                self.connection.rollback()
                raise

    def commit_niannian_farm_action(
        self,
        user_id: str,
        farm_state: Mapping[str, Any],
        known_columns: set[str],
        *,
        seed_cost: int,
        crop: str,
    ) -> int:
        """将年年的种子购买和播种状态一起提交。"""
        seed_cost = int(seed_cost)
        if seed_cost <= 0:
            raise ValueError("invalid farm seed cost")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                self.update_player(
                    str(user_id), {"farm_state": dict(farm_state)}, known_columns
                )
                balance = self._adjust_vault_in_transaction(
                    -seed_cost,
                    "自主生活支出·农场种子",
                    {"crop": str(crop), "user_id": str(user_id)},
                )
                self.connection.commit()
                return balance
            except Exception:
                self.connection.rollback()
                raise

    def settle_ai_action_batch(
        self, group_id: str, event_key: str, source: str,
        actions: Iterable[Mapping[str, Any]], *, now: float | None = None,
        today: str | None = None,
    ) -> dict[str, Any]:
        """校验并在同一事务中结算最多两名玩家的 AI 动作。"""
        group_id, event_key, source = str(group_id), str(event_key), str(source)
        if not event_key:
            raise ValueError("AI action event key is required")
        current_time = time.time() if now is None else float(now)
        today = str(today or datetime.date.today().isoformat())
        normalized: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        target_ids: list[str] = []
        for raw in actions:
            target = str(raw.get("target_user_id", ""))
            action_type = str(raw.get("action_type", "")).upper()
            if not target or action_type not in {
                "GIVE_FISH", "TAKE_FISH", "ACCEPT_FISH",
                "ADD_FAVOR", "SUB_FAVOR", "CHANGE_MOOD",
            }:
                continue
            if target not in target_ids:
                if len(target_ids) >= 2:
                    continue
                target_ids.append(target)
            dedupe_key = ("*" if action_type == "CHANGE_MOOD" else target, action_type)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            entry = {"target_user_id": target, "action_type": action_type}
            if action_type == "CHANGE_MOOD":
                entry["value"] = str(raw.get("value", ""))
            else:
                try:
                    amount = int(raw.get("amount", 0))
                except (TypeError, ValueError):
                    continue
                caps = {
                    "GIVE_FISH": 2000, "TAKE_FISH": 10000,
                    "ACCEPT_FISH": 10000, "ADD_FAVOR": 35,
                    "SUB_FAVOR": 50,
                }
                amount = min(amount, caps[action_type])
                if amount <= 0:
                    continue
                entry["amount"] = amount
            normalized.append(entry)

        def read_attribute(user_id: str, key: str, default: Any) -> Any:
            row = self.connection.execute(
                "SELECT value FROM user_attributes WHERE user_id=? AND attribute_key=?",
                (user_id, key),
            ).fetchone()
            if row is None:
                return default
            try:
                return json.loads(row[0])
            except (TypeError, ValueError):
                return default

        def write_attribute(user_id: str, key: str, value: Any) -> None:
            self.connection.execute(
                "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                "ON CONFLICT(user_id,attribute_key) DO UPDATE SET "
                "value=excluded.value,revision=user_attributes.revision+1,"
                "updated_at=CURRENT_TIMESTAMP",
                (user_id, key, self._encode(value)),
            )

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                existing = self.connection.execute(
                    "SELECT 1 FROM ai_action_events WHERE event_key=?", (event_key,)
                ).fetchone()
                if existing:
                    self.connection.commit()
                    return {"duplicate": True, "actions": [], "mood_changed": False}
                self.connection.execute(
                    "INSERT INTO ai_action_events(event_key,group_id,source,payload,created_ts) "
                    "VALUES (?,?,?,?,?)",
                    (event_key, group_id, source, "{}", current_time),
                )

                results: list[dict[str, Any]] = []
                rewarded_users: set[str] = set()
                mood_changed = False
                runtime_row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                try:
                    runtime = json.loads(runtime_row[0] or "{}") if runtime_row else {}
                except (TypeError, ValueError):
                    runtime = {}

                for action in normalized:
                    user_id = action["target_user_id"]
                    action_type = action["action_type"]
                    user = self.connection.execute(
                        "SELECT fish_count,favorability FROM users WHERE id=?", (user_id,)
                    ).fetchone()
                    if user is None:
                        continue

                    if action_type == "CHANGE_MOOD":
                        requested = action["value"]
                        valid_moods = {
                            "开心", "平静", "困倦", "烦躁", "好奇", "伤感", "得意",
                            "慵懒", "不安", "嫉妒", "愤怒", "撒娇", "满足", "期待",
                        }
                        last_change = float(runtime.get("last_ai_mood_change_time", 0) or 0)
                        if (
                            requested in valid_moods
                            and mood_change_allowed(runtime, requested, current_time)
                            and current_time - last_change > 10800
                        ):
                            runtime["current_mood"] = requested
                            runtime["last_ai_mood_change_time"] = current_time
                            runtime["is_in_temp_mood"] = False
                            runtime["temp_mood_end_time"] = 0.0
                            mood_changed = True
                            results.append({**action, "actual_value": requested})
                        continue

                    positive = action_type in {"GIVE_FISH", "ADD_FAVOR"}
                    reward_date = str(read_attribute(user_id, "last_ai_reward_date", "1970-01-01"))
                    reward_count = int(read_attribute(user_id, "daily_ai_reward_count", 0) or 0)
                    if reward_date != today:
                        reward_count = 0
                    if positive and reward_count >= 3:
                        continue

                    amount = int(action["amount"])
                    if action_type in {"GIVE_FISH", "TAKE_FISH", "ACCEPT_FISH"}:
                        fish_before = max(0, int(user[0] or 0))
                        if action_type == "GIVE_FISH":
                            vault_row = self.connection.execute(
                                "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
                            ).fetchone()
                            try:
                                vault = json.loads(vault_row[0] or "{}") if vault_row else {}
                            except (TypeError, ValueError):
                                vault = {}
                            actual = min(amount, max(0, int(vault.get("niannian_piggy_bank", 0))))
                            fish_after = fish_before + actual
                            vault_delta, vault_source = -actual, "打赏支出"
                        else:
                            actual = min(amount, fish_before)
                            fish_after = fish_before - actual
                            vault_delta = actual
                            vault_source = "没收罚款" if action_type == "TAKE_FISH" else "群友上供"
                        if actual:
                            self.connection.execute(
                                "UPDATE users SET fish_count=? WHERE id=?", (fish_after, user_id)
                            )
                            self._adjust_vault_in_transaction(
                                vault_delta, vault_source,
                                {"user_id": user_id, "action_type": action_type,
                                 "event_key": event_key, "group_id": group_id},
                            )
                            self.connection.execute(
                                "INSERT INTO asset_ledger"
                                "(user_id,asset_type,delta,balance_after,reason,metadata) "
                                "VALUES (?,'fish_count',?,?,?,?)",
                                (user_id, fish_after - fish_before, fish_after,
                                 "ai_action_batch", self._encode({
                                     "event_key": event_key, "source": source,
                                     "action_type": action_type, "group_id": group_id,
                                 })),
                            )
                        results.append({**action, "actual_amount": actual})
                        if positive and actual:
                            rewarded_users.add(user_id)
                    elif action_type in {"ADD_FAVOR", "SUB_FAVOR"}:
                        favor_before = int(user[1] or 0)
                        delta = amount if action_type == "ADD_FAVOR" else -amount
                        favor_after = favor_before + delta
                        self.connection.execute(
                            "UPDATE users SET favorability=? WHERE id=?",
                            (favor_after, user_id),
                        )
                        results.append({**action, "actual_amount": amount})
                        if positive:
                            rewarded_users.add(user_id)

                for user_id in rewarded_users:
                    reward_date = str(read_attribute(user_id, "last_ai_reward_date", "1970-01-01"))
                    reward_count = int(read_attribute(user_id, "daily_ai_reward_count", 0) or 0)
                    if reward_date != today:
                        reward_count = 0
                    write_attribute(user_id, "last_ai_reward_date", today)
                    write_attribute(user_id, "daily_ai_reward_count", reward_count + 1)

                if mood_changed:
                    self.connection.execute(
                        "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                        "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                        (self._encode(runtime),),
                    )
                payload = {"actions": results, "mood_changed": mood_changed}
                self.connection.execute(
                    "UPDATE ai_action_events SET payload=? WHERE event_key=?",
                    (self._encode(payload), event_key),
                )
                self.connection.commit()
                return {"duplicate": False, **payload}
            except Exception:
                self.connection.rollback()
                raise

    def settle_ai_fish_action(
        self, user_id: str, action_type: str, requested_amount: int,
    ) -> dict[str, int]:
        """将 AI 发放或收取小鱼干的操作与小金库一起结算。"""
        user_id, action_type = str(user_id), str(action_type)
        requested_amount = int(requested_amount)
        if action_type not in {"GIVE_FISH", "TAKE_FISH", "ACCEPT_FISH"}:
            raise ValueError("invalid AI fish action")
        if requested_amount <= 0:
            raise ValueError("invalid AI fish amount")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("user does not exist")
                fish_before = max(0, int(row[0] or 0))
                if action_type == "GIVE_FISH":
                    vault_row = self.connection.execute(
                        "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
                    ).fetchone()
                    try:
                        vault = json.loads(vault_row[0] or "{}") if vault_row else {}
                    except (TypeError, ValueError):
                        vault = {}
                    actual_amount = min(
                        requested_amount,
                        max(0, int(vault.get("niannian_piggy_bank", 0))),
                    )
                    fish_after = fish_before + actual_amount
                    vault_delta = -actual_amount
                    vault_source = "打赏支出"
                else:
                    actual_amount = min(requested_amount, fish_before)
                    fish_after = fish_before - actual_amount
                    vault_delta = actual_amount
                    vault_source = "没收罚款" if action_type == "TAKE_FISH" else "群友上供"

                if actual_amount:
                    self._adjust_vault_in_transaction(
                        vault_delta, vault_source,
                        {"user_id": user_id, "action_type": action_type},
                    )
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?", (fish_after, user_id)
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?, 'ai_fish_action')",
                        (user_id, fish_after - fish_before, fish_after),
                    )
                self.connection.commit()
                return {"actual_amount": actual_amount, "fish_count": fish_after}
            except Exception:
                self.connection.rollback()
                raise

    def settle_secret_shop_discount_bribe(
        self, user_id: str, cost: int, chosen_bait: str,
    ) -> dict[str, Any]:
        """在同一事务中扣除折扣贿赂费用、增加小金库并标记商店状态。"""
        user_id, cost, chosen_bait = str(user_id), int(cost), str(chosen_bait)
        if cost <= 0 or not chosen_bait:
            raise ValueError("invalid secret shop discount bribe")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                player = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if player is None or int(player[0] or 0) < cost:
                    raise ValueError("insufficient fish balance")
                shop_record = self._document_by_field(
                    "server_stats", "id", "top_secret_shop"
                )
                if shop_record is None:
                    raise ValueError("secret shop state is missing")
                shop_doc_id, shop = shop_record
                stock = shop.get("stock", {})
                if shop.get("is_closed") or shop.get("discounted_bait"):
                    raise ValueError("secret shop cannot be discounted")
                if not isinstance(stock, dict) or int(stock.get(chosen_bait, 0)) <= 0:
                    raise ValueError("chosen bait is unavailable")

                fish_after = int(player[0] or 0) - cost
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (fish_after, user_id)
                )
                self._adjust_vault_in_transaction(
                    cost, "黑市打折贿赂", {"user_id": user_id, "bait": chosen_bait}
                )
                shop["discounted_bait"] = chosen_bait
                self._write_document("server_stats", shop_doc_id, shop)
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,'fish_count',?,?, 'secret_shop_discount_bribe')",
                    (user_id, -cost, fish_after),
                )
                self.connection.commit()
                return {"fish_count": fish_after, "discounted_bait": chosen_bait}
            except Exception:
                self.connection.rollback()
                raise

    def refresh_secret_shop(
        self, today: str, new_stock: Mapping[str, int], *, stock_cost: int,
        force_refresh: bool = False, bypass_cost: bool = False,
    ) -> dict[str, Any]:
        """在同一事务中刷新黑市库存并结算小金库费用。"""
        today, stock_cost = str(today), int(stock_cost)
        normalized_stock = {str(name): int(count) for name, count in new_stock.items()}
        if not today or stock_cost < 0 or any(not name or count < 0 for name, count in normalized_stock.items()):
            raise ValueError("invalid secret shop refresh")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                record = self._document_by_field("server_stats", "id", "top_secret_shop")
                if record is None:
                    shop_doc_id = self._next_document_id("server_stats")
                    shop = {
                        "id": "top_secret_shop", "date": "1970-01-01", "stock": {},
                        "is_closed": False, "closed_reason": "", "bribe_count": 0,
                    }
                else:
                    shop_doc_id, shop = record

                vault_row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
                ).fetchone()
                try:
                    vault = json.loads(vault_row[0] or "{}") if vault_row else {}
                except (TypeError, ValueError):
                    vault = {}
                vault_balance = max(0, int(vault.get("niannian_piggy_bank", 0)))
                should_refresh = (
                    shop.get("date") != today or bool(force_refresh)
                    or (shop.get("is_closed") and vault_balance >= stock_cost)
                )
                if not should_refresh:
                    self.connection.commit()
                    return copy.deepcopy(shop)

                if shop.get("date") != today:
                    shop["bribe_count"] = 0
                if not bypass_cost and vault_balance < stock_cost:
                    shop.update({
                        "date": today, "stock": {}, "is_closed": True,
                        "closed_reason": "年年的小金库空了，付不起黑市的进货费啦！",
                    })
                else:
                    if not bypass_cost and stock_cost:
                        self._adjust_vault_in_transaction(
                            -stock_cost, "黑市进货支出", {"date": today}
                        )
                    shop.update({
                        "date": today, "stock": normalized_stock,
                        "is_closed": False, "closed_reason": "",
                        "discounted_bait": None,
                    })

                if record is None:
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',?,?)",
                        (shop_doc_id, self._encode(shop)),
                    )
                else:
                    self._write_document("server_stats", shop_doc_id, shop)
                self.connection.commit()
                return copy.deepcopy(shop)
            except Exception:
                self.connection.rollback()
                raise

    def settle_secret_shop_restock_bribe(
        self, user_id: str, fish_cost: int, rift_cost: int,
        used_items: Iterable[str], today: str, new_stock: Mapping[str, int],
    ) -> dict[str, Any]:
        """同时提交进货费用、道具消耗、小金库收入和库存。"""
        user_id, fish_cost, rift_cost, today = (
            str(user_id), int(fish_cost), int(rift_cost), str(today)
        )
        used_items = [str(item) for item in used_items]
        normalized_stock = {str(name): int(count) for name, count in new_stock.items()}
        if fish_cost <= 0 or rift_cost <= 0 or len(used_items) > 3:
            raise ValueError("invalid secret shop restock bribe")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                shop_record = self._document_by_field(
                    "server_stats", "id", "top_secret_shop"
                )
                if shop_record is None:
                    raise ValueError("secret shop state is missing")
                shop_doc_id, shop = shop_record
                if shop.get("date") != today:
                    raise ValueError("secret shop day changed")
                bribe_count = int(shop.get("bribe_count", 0))
                if bribe_count >= 3:
                    raise ValueError("secret shop bribe limit reached")
                expected_fish = max(500, 2000 + bribe_count * 1000 - len(used_items) * 500)
                expected_rift = max(5, 1000 + bribe_count * 50 - len(used_items) * 200)
                if fish_cost != expected_fish or rift_cost != expected_rift:
                    raise ValueError("secret shop bribe price changed")

                player = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if player is None or int(player[0] or 0) < fish_cost:
                    raise ValueError("insufficient fish balance")
                attributes = self.get_attributes(user_id)
                fragments_before = int(attributes.get("rift_fragments", 0))
                if fragments_before < rift_cost:
                    raise ValueError("insufficient rift fragments")
                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                for item in used_items:
                    if item not in inventory_after:
                        raise ValueError("restock discount item is missing")
                    inventory_after.remove(item)

                fish_before = int(player[0] or 0)
                fish_after = fish_before - fish_cost
                fragments_after = fragments_before - rift_cost
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (fish_after, user_id)
                )
                self._set_attribute_in_transaction(user_id, "rift_fragments", fragments_after)
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory_after)],
                )
                self._adjust_vault_in_transaction(
                    fish_cost, "黑市代购费", {"user_id": user_id, "date": today}
                )
                shop.update({
                    "date": today, "stock": normalized_stock, "is_closed": False,
                    "closed_reason": "", "discounted_bait": None,
                    "bribe_count": bribe_count + 1,
                })
                self._write_document("server_stats", shop_doc_id, shop)
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,'fish_count',?,?, 'secret_shop_restock_bribe')",
                    (user_id, -fish_cost, fish_after),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,'rift_fragments',?,?, 'secret_shop_restock_bribe')",
                    (user_id, -rift_cost, fragments_after),
                )
                before_counts, after_counts = Counter(inventory_before), Counter(inventory_after)
                for item in before_counts.keys() | after_counts.keys():
                    delta = after_counts[item] - before_counts[item]
                    if delta:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                            "VALUES (?,?,?,?, 'secret_shop_restock_bribe')",
                            (user_id, f"inventory:{item}", delta, after_counts[item]),
                        )
                self.connection.commit()
                return {
                    "fish_count": fish_after, "rift_fragments": fragments_after,
                    "inventory": inventory_after, "shop": copy.deepcopy(shop),
                }
            except Exception:
                self.connection.rollback()
                raise

    def purchase_secret_bait(
        self, user_id: str, bait_name: str, base_costs: Mapping[str, int],
    ) -> dict[str, Any]:
        """在同一事务中消耗材料、发放鱼饵并扣减共享库存。"""
        user_id, bait_name = str(user_id), str(bait_name)
        base_costs = {str(item): int(count) for item, count in base_costs.items()}
        if not bait_name or any(not item or count <= 0 for item, count in base_costs.items()):
            raise ValueError("invalid secret bait purchase")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                shop_record = self._document_by_field(
                    "server_stats", "id", "top_secret_shop"
                )
                if shop_record is None:
                    raise ValueError("secret shop state is missing")
                shop_doc_id, shop = shop_record
                stock = shop.get("stock", {})
                if shop.get("is_closed") or not isinstance(stock, dict):
                    raise ValueError("secret shop is closed")
                stock_before = int(stock.get(bait_name, 0))
                if stock_before <= 0:
                    raise ValueError("secret bait is sold out")
                discounted = shop.get("discounted_bait") == bait_name
                actual_costs = {
                    item: max(1, count // 2) if discounted else count
                    for item, count in base_costs.items()
                }
                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                for item, count in actual_costs.items():
                    if inventory_after.count(item) < count:
                        raise ValueError("insufficient secret bait materials")
                    for _ in range(count):
                        inventory_after.remove(item)
                inventory_after.append(bait_name)
                stock[bait_name] = stock_before - 1
                shop["stock"] = stock
                self._write_document("server_stats", shop_doc_id, shop)
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory_after)],
                )
                before_counts, after_counts = Counter(inventory_before), Counter(inventory_after)
                for item in before_counts.keys() | after_counts.keys():
                    delta = after_counts[item] - before_counts[item]
                    if delta:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                            "VALUES (?,?,?,?, 'secret_bait_purchase')",
                            (user_id, f"inventory:{item}", delta, after_counts[item]),
                        )
                self.connection.commit()
                return {
                    "inventory": inventory_after, "actual_costs": actual_costs,
                    "stock_after": stock_before - 1,
                }
            except Exception:
                self.connection.rollback()
                raise

    def _next_document_id(self, table_name: str) -> int:
        return int(self.connection.execute(
            "SELECT COALESCE(MAX(doc_id),0)+1 FROM document_records WHERE table_name=?",
            (table_name,),
        ).fetchone()[0])

    def _document_for_update(self, table_name: str, doc_id: int) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT data FROM document_records WHERE table_name=? AND doc_id=?",
            (table_name, int(doc_id)),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def _write_document(self, table_name: str, doc_id: int, value: Mapping[str, Any]) -> None:
        self.connection.execute(
            "UPDATE document_records SET data=?,revision=revision+1,updated_at=CURRENT_TIMESTAMP "
            "WHERE table_name=? AND doc_id=?",
            (self._encode(value), table_name, int(doc_id)),
        )

    def _document_by_logical_id(self, table_name: str, logical_id: str) -> tuple[int, dict[str, Any]] | None:
        rows = self.connection.execute(
            "SELECT doc_id,data FROM document_records WHERE table_name=?", (table_name,)
        ).fetchall()
        for row in rows:
            value = json.loads(row[1])
            if value.get("id") == logical_id:
                return int(row[0]), value
        return None

    def _document_by_field(
        self, table_name: str, field_name: str, expected_value: Any,
    ) -> tuple[int, dict[str, Any]] | None:
        rows = self.connection.execute(
            "SELECT doc_id,data FROM document_records WHERE table_name=?", (table_name,)
        ).fetchall()
        for row in rows:
            value = json.loads(row[1])
            if value.get(field_name) == expected_value:
                return int(row[0]), value
        return None

    def purchase_shop_item(
        self, user_id: str, item_name: str, quantity: int,
        base_price: int, discount_rate: float, unique_item: bool,
    ) -> dict[str, Any]:
        """在同一事务中计价、扣款、发货并更新小金库和销量。"""
        user_id, item_name = str(user_id), str(item_name)
        quantity, base_price = int(quantity), int(base_price)
        discount_rate = float(discount_rate)
        if quantity <= 0 or base_price < 0:
            raise ValueError("invalid shop purchase")
        if not 0 <= discount_rate <= 1:
            raise ValueError("invalid shop discount")
        if unique_item and quantity != 1:
            raise ValueError("unique item quantity must be one")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                stat_record = self._document_by_field("item_stats", "name", item_name)
                if stat_record:
                    stat_doc_id, stat = stat_record
                    sales_count = int(stat.get("shop_sales_count", 0))
                    consumed_count = int(stat.get("consumed_count", 0))
                else:
                    stat_doc_id, stat = self._next_document_id("item_stats"), None
                    sales_count = consumed_count = 0

                total_price = 0
                for offset in range(quantity):
                    # 首次出售该商品时，整批使用基础价格。
                    
                    if stat is None:
                        simulated_price = base_price
                    else:
                        simulated_sales = sales_count + offset
                        increase = min((simulated_sales // 3) * 0.10, 1.5)
                        dynamic_price = base_price * (1 + increase)
                        if simulated_sales == 0 and consumed_count > 0:
                            dynamic_price *= 0.9
                        simulated_price = int(dynamic_price)
                    total_price += int(simulated_price * (1 - discount_rate))

                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None or int(row[0] or 0) < total_price:
                    raise ValueError("insufficient fish balance")
                before = int(row[0] or 0)
                inventory = self.get_inventory(user_id)
                if unique_item and item_name in inventory:
                    raise ValueError("unique item already owned")
                after = before - total_price
                inventory.extend([item_name] * quantity)
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (after, user_id)
                )
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory)],
                )
                if total_price:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (user_id, -total_price, after, "shop_purchase",
                         self._encode({"item_name": item_name, "quantity": quantity})),
                    )
                vault_profit = int(total_price * 0.3)
                if vault_profit:
                    self._adjust_vault_in_transaction(
                        vault_profit, "商店营业额",
                        {"user_id": user_id, "item_name": item_name, "quantity": quantity},
                    )
                if stat is None:
                    stat = {
                        "name": item_name,
                        "shop_sales_count": quantity,
                        "last_updated": time.time(),
                    }
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) "
                        "VALUES ('item_stats',?,?)", (stat_doc_id, self._encode(stat)),
                    )
                else:
                    stat["shop_sales_count"] = sales_count + quantity
                    stat["last_updated"] = time.time()
                    self._write_document("item_stats", stat_doc_id, stat)
                self.connection.commit()
                return {
                    "status": "purchased", "item_name": item_name,
                    "quantity": quantity, "total_price": total_price,
                    "balance_after": after, "vault_profit": vault_profit,
                    "shop_sales_count": sales_count + quantity,
                }
            except Exception:
                self.connection.rollback()
                raise

    def gift_item(
        self, sender_id: str, recipient_id: str, item_name: str, favor_gain: int,
    ) -> dict[str, Any]:
        """在同一事务中消耗礼物并更新双方数据。"""
        sender_id, recipient_id = str(sender_id), str(recipient_id)
        item_name, favor_gain = str(item_name), int(favor_gain)
        if sender_id == recipient_id:
            raise ValueError("cannot gift to self")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                sender = self.connection.execute(
                    "SELECT favorability FROM users WHERE id=?", (sender_id,)
                ).fetchone()
                if sender is None:
                    raise ValueError("sender does not exist")
                recipient = self.connection.execute(
                    "SELECT favorability FROM users WHERE id=?", (recipient_id,)
                ).fetchone()
                if recipient is None:
                    self.connection.execute("INSERT INTO users(id) VALUES (?)", (recipient_id,))
                    recipient_favor = 0
                else:
                    recipient_favor = int(recipient[0] or 0)
                inventory = self.get_inventory(sender_id)
                if item_name not in inventory:
                    raise ValueError("gift item is missing")
                inventory.remove(item_name)
                sender_favor = int(sender[0] or 0) + favor_gain
                recipient_favor += favor_gain
                attrs = self.get_attributes(sender_id)
                gifts_sent = int(attrs.get("gifts_sent", 0)) + 1
                self.connection.execute(
                    "UPDATE users SET favorability=? WHERE id=?", (sender_favor, sender_id)
                )
                self.connection.execute(
                    "UPDATE users SET favorability=? WHERE id=?", (recipient_favor, recipient_id)
                )
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (sender_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(sender_id, index, item) for index, item in enumerate(inventory)],
                )
                self.connection.execute(
                    "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                    "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value,"
                    "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                    (sender_id, "gifts_sent", self._encode(gifts_sent)),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?,?,?)",
                    (sender_id, f"inventory:{item_name}", -1, inventory.count(item_name),
                     "gift_item", self._encode({"recipient_id": recipient_id})),
                )
                self.connection.commit()
                return {
                    "gifts_sent": gifts_sent,
                    "sender_favorability": sender_favor,
                    "recipient_favorability": recipient_favor,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_inventory_interaction(
        self, attacker_id: str, target_id: str, *,
        attacker_consume: Iterable[str] = (), target_consume: Iterable[str] = (),
        stolen_item: str | None = None, attacker_grants: Iterable[str] = (),
        fish_penalty: int = 0, attacker_attributes: Mapping[str, Any] | None = None,
        reason: str = "inventory_interaction",
    ) -> dict[str, Any]:
        """在同一事务中结算涉及两名玩家的道具互动。"""
        attacker_id, target_id = str(attacker_id), str(target_id)
        attacker_consume = list(attacker_consume)
        target_consume = list(target_consume)
        attacker_grants = list(attacker_grants)
        fish_penalty = int(fish_penalty)
        if attacker_id == target_id or fish_penalty < 0:
            raise ValueError("invalid inventory interaction")
        all_items = attacker_consume + target_consume + attacker_grants
        if stolen_item is not None:
            all_items.append(stolen_item)
        if not all(isinstance(item, str) and item for item in all_items):
            raise ValueError("item names must be non-empty strings")

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attacker = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (attacker_id,)
                ).fetchone()
                target = self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (target_id,)
                ).fetchone()
                if attacker is None or target is None:
                    raise ValueError("interaction participant does not exist")

                attacker_before = self.get_inventory(attacker_id)
                target_before = self.get_inventory(target_id)
                attacker_inventory = list(attacker_before)
                target_inventory = list(target_before)
                for item in attacker_consume:
                    if item not in attacker_inventory:
                        raise ValueError("attacker item is missing")
                    attacker_inventory.remove(item)
                for item in target_consume:
                    if item not in target_inventory:
                        raise ValueError("target item is missing")
                    target_inventory.remove(item)
                if stolen_item is not None:
                    if stolen_item not in target_inventory:
                        raise ValueError("stolen item is missing")
                    target_inventory.remove(stolen_item)
                    attacker_inventory.append(stolen_item)
                attacker_inventory.extend(attacker_grants)

                if attacker_inventory != attacker_before:
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (attacker_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(attacker_id, index, item)
                         for index, item in enumerate(attacker_inventory)],
                    )
                if target_inventory != target_before:
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (target_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(target_id, index, item)
                         for index, item in enumerate(target_inventory)],
                    )

                for user_id, before, after in (
                    (attacker_id, attacker_before, attacker_inventory),
                    (target_id, target_before, target_inventory),
                ):
                    before_counts, after_counts = Counter(before), Counter(after)
                    for item in before_counts.keys() | after_counts.keys():
                        delta = after_counts[item] - before_counts[item]
                        if delta:
                            self.connection.execute(
                                "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                                "VALUES (?,?,?,?,?)",
                                (user_id, f"inventory:{item}", delta, after_counts[item], reason),
                            )

                balance_before = int(attacker[0] or 0)
                actual_penalty = min(balance_before, fish_penalty)
                if actual_penalty:
                    balance_after = balance_before - actual_penalty
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?",
                        (balance_after, attacker_id),
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?,?)",
                        (attacker_id, -actual_penalty, balance_after, reason),
                    )
                if attacker_attributes:
                    for key, value in attacker_attributes.items():
                        self._set_attribute_in_transaction(attacker_id, str(key), value)
                self.connection.commit()
                return {
                    "attacker_inventory": attacker_inventory,
                    "target_inventory": target_inventory,
                    "actual_penalty": actual_penalty,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_yami_cleanup(
        self, user_ids: Iterable[str], *, unique_items: Iterable[str],
        compensation_item: str, compensation_counts: Mapping[str, int],
        key_item: str, lucky_user_id: str | None,
    ) -> dict[str, Any]:
        """批量清理重复唯一道具，并一次性发放补偿。"""
        ordered_ids = list(dict.fromkeys(str(user_id) for user_id in user_ids))
        unique_items = {str(item) for item in unique_items}
        compensation_item, key_item = str(compensation_item), str(key_item)
        lucky_user_id = str(lucky_user_id) if lucky_user_id is not None else None
        if not compensation_item or not key_item or any(
            int(value) < 0 for value in compensation_counts.values()
        ):
            raise ValueError("invalid Yami cleanup")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                before_by_user: dict[str, list[str]] = {}
                after_by_user: dict[str, list[str]] = {}
                removed: dict[str, dict[str, int]] = {}
                compensation: dict[str, int] = {}
                for user_id in ordered_ids:
                    if self.connection.execute(
                        "SELECT 1 FROM users WHERE id=?", (user_id,)
                    ).fetchone() is None:
                        continue
                    before = self.get_inventory(user_id)
                    seen: Counter[str] = Counter()
                    after: list[str] = []
                    removed_items: Counter[str] = Counter()
                    for item in before:
                        seen[item] += 1
                        if item in unique_items and seen[item] > 1:
                            removed_items[item] += 1
                        else:
                            after.append(item)
                    if removed_items:
                        count = int(compensation_counts.get(user_id, 0))
                        after.extend([compensation_item] * count)
                        before_by_user[user_id] = before
                        after_by_user[user_id] = after
                        removed[user_id] = dict(removed_items)
                        compensation[user_id] = count
                actual_lucky = lucky_user_id if lucky_user_id in after_by_user else None
                if actual_lucky is None and after_by_user:
                    actual_lucky = next(iter(after_by_user))
                key_granted = False
                if actual_lucky is not None and key_item not in after_by_user[actual_lucky]:
                    after_by_user[actual_lucky].append(key_item)
                    key_granted = True
                for user_id, after in after_by_user.items():
                    before = before_by_user[user_id]
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, item) for index, item in enumerate(after)],
                    )
                    before_counts, after_counts = Counter(before), Counter(after)
                    for item in before_counts.keys() | after_counts.keys():
                        delta = after_counts[item] - before_counts[item]
                        if delta:
                            self.connection.execute(
                                "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                                "VALUES (?,?,?,?,?)",
                                (user_id, f"inventory:{item}", delta, after_counts[item],
                                 "yami_unique_cleanup"),
                            )
                self.connection.commit()
                return {
                    "removed": removed, "compensation": compensation,
                    "lucky_user_id": actual_lucky,
                    "key_granted": key_granted,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_npc_raid(
        self, user_id: str, npc_key: str, *, cost: int,
        consume_items: Iterable[str] = (), grant_items: Iterable[str] = (),
        reward: int = 0, penalty: int = 0, wanted_level: int | None = None,
        bank_frozen_until: float | None = None, favorability_delta: int = 0,
        alert_delta: float = 0.0, reset_alert: bool = False,
        vault_bailout_cap: int = 0, now: float | None = None,
        alert_decay_per_hour: float = 0.05,
        record_trader_grudge: bool = False,
    ) -> dict[str, Any]:
        """在同一事务中结算 NPC 奇袭涉及的玩家、警戒和小金库状态。"""
        user_id, npc_key = str(user_id), str(npc_key)
        consume_items, grant_items = list(consume_items), list(grant_items)
        cost, reward, penalty = int(cost), int(reward), int(penalty)
        favorability_delta = int(favorability_delta)
        vault_bailout_cap = int(vault_bailout_cap)
        now = float(time.time() if now is None else now)
        if min(cost, reward, penalty, vault_bailout_cap) < 0:
            raise ValueError("negative NPC raid settlement value")
        if not npc_key or not all(
            isinstance(item, str) and item for item in consume_items + grant_items
        ):
            raise ValueError("invalid NPC raid items")

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count,favorability FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("NPC raid player does not exist")
                balance_before, favor_before = int(row[0] or 0), int(row[1] or 0)
                if balance_before < cost:
                    raise ValueError("insufficient NPC raid balance")

                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                for item in consume_items:
                    if item not in inventory_after:
                        raise ValueError("NPC raid item is missing")
                    inventory_after.remove(item)
                inventory_after.extend(grant_items)
                if inventory_after != inventory_before:
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, item)
                         for index, item in enumerate(inventory_after)],
                    )
                    before_counts, after_counts = Counter(inventory_before), Counter(inventory_after)
                    for item in before_counts.keys() | after_counts.keys():
                        delta = after_counts[item] - before_counts[item]
                        if delta:
                            self.connection.execute(
                                "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                                "VALUES (?,?,?,?,?)",
                                (user_id, f"inventory:{item}", delta, after_counts[item],
                                 "npc_raid"),
                            )

                balance_after_cost = balance_before - cost
                actual_penalty = min(balance_after_cost, penalty)
                balance_after_penalty = balance_after_cost - actual_penalty
                balance_after = balance_after_penalty + reward
                if balance_after != balance_before:
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?", (balance_after, user_id)
                    )
                ledger_rows = []
                if cost:
                    ledger_rows.append((user_id, -cost, balance_after_cost, "npc_raid_cost"))
                if actual_penalty:
                    ledger_rows.append(
                        (user_id, -actual_penalty, balance_after_penalty, "npc_raid_penalty")
                    )
                if reward:
                    ledger_rows.append((user_id, reward, balance_after, "npc_raid_reward"))
                if ledger_rows:
                    self.connection.executemany(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?,?)", ledger_rows,
                    )

                favor_after = max(0, favor_before + favorability_delta)
                if favor_after != favor_before:
                    self.connection.execute(
                        "UPDATE users SET favorability=? WHERE id=?", (favor_after, user_id)
                    )
                if wanted_level is not None:
                    self._set_attribute_in_transaction(
                        user_id, "wanted_level", max(0, int(wanted_level))
                    )
                if bank_frozen_until is not None:
                    self._set_attribute_in_transaction(
                        user_id, "bank_frozen_until", float(bank_frozen_until)
                    )

                alert_doc_id = None
                alert_data = None
                for doc in self.connection.execute(
                    "SELECT doc_id,data FROM document_records WHERE table_name='server_stats'"
                ).fetchall():
                    candidate = json.loads(doc[1])
                    if candidate.get("id") == "npc_alert_levels":
                        alert_doc_id, alert_data = int(doc[0]), candidate
                        break
                if alert_data is None:
                    alert_data = {"id": "npc_alert_levels", "last_update": now, "alerts": {}}
                alerts = dict(alert_data.get("alerts") or {})
                elapsed_hours = max(0.0, now - float(alert_data.get("last_update", now))) / 3600.0
                decay = elapsed_hours * float(alert_decay_per_hour)
                if decay:
                    alerts = {key: max(0.0, float(value) - decay)
                              for key, value in alerts.items()}
                alert_before = float(alerts.get(npc_key, 0.0))
                if reset_alert:
                    alert_before = 0.0
                alert_after = min(0.80, max(0.0, alert_before + float(alert_delta)))
                alerts[npc_key] = alert_after
                alert_data.update(last_update=now, alerts=alerts)
                if alert_doc_id is None:
                    alert_doc_id = self._next_document_id("server_stats")
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',?,?)",
                        (alert_doc_id, self._encode(alert_data)),
                    )
                else:
                    self._write_document("server_stats", alert_doc_id, alert_data)

                if record_trader_grudge:
                    runtime_row = self.connection.execute(
                        "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                    ).fetchone()
                    runtime = json.loads(runtime_row[0] or "{}") if runtime_row else {}
                    trader = runtime.get("mysterious_trader")
                    if not isinstance(trader, dict) or not trader.get("is_active", False):
                        raise ValueError("mysterious trader is inactive")
                    grudges = [str(value) for value in trader.get("grudges", [])]
                    if user_id not in grudges:
                        grudges.append(user_id)
                    trader["grudges"] = grudges
                    self.connection.execute(
                        "UPDATE server_stats SET data=? WHERE id='bot_runtime_state'",
                        (self._encode(runtime),),
                    )

                actual_vault_loss = 0
                if vault_bailout_cap:
                    vault_row = self.connection.execute(
                        "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
                    ).fetchone()
                    vault_state = json.loads(vault_row[0] or "{}") if vault_row else {}
                    actual_vault_loss = min(
                        max(0, int(vault_state.get("niannian_piggy_bank", 0))),
                        vault_bailout_cap,
                    )
                    if actual_vault_loss:
                        self._adjust_vault_in_transaction(
                            -actual_vault_loss, "替玩家垫付巨额保释金",
                            {"user_id": user_id, "npc_key": npc_key},
                        )
                self.connection.commit()
                return {
                    "balance_after": balance_after,
                    "actual_penalty": actual_penalty,
                    "favorability_after": favor_after,
                    "alert_after": alert_after,
                    "actual_vault_loss": actual_vault_loss,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_lottery_punishment(
        self, user_id: str, *, now: float, penalty_rate: float,
        minimum_penalty: int, ban_seconds: int,
    ) -> dict[str, Any]:
        """在同一事务中处理灵魂链接双方的资产罚没。"""
        user_id = str(user_id)
        now, penalty_rate = float(now), float(penalty_rate)
        minimum_penalty, ban_seconds = int(minimum_penalty), int(ban_seconds)
        if penalty_rate < 0 or minimum_penalty < 0 or ban_seconds < 0:
            raise ValueError("invalid lottery punishment")

        def decode_bank(raw: Any) -> dict[str, Any]:
            try:
                value = json.loads(raw or "{}") if isinstance(raw, str) else dict(raw or {})
            except (TypeError, ValueError):
                value = {}
            value["balance"] = max(0, int(value.get("balance", 0)))
            return value

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                user = self.connection.execute(
                    "SELECT fish_count,bank_savings FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if user is None:
                    raise ValueError("lottery player does not exist")
                attrs = self.get_attributes(user_id)
                linked_id = attrs.get("soul_linked_to")
                if (not linked_id or str(linked_id) == user_id
                        or now >= float(attrs.get("soul_link_expire_time", 0.0))):
                    linked_id = None
                linked = None
                if linked_id is not None:
                    linked_id = str(linked_id)
                    linked = self.connection.execute(
                        "SELECT fish_count,bank_savings FROM users WHERE id=?", (linked_id,)
                    ).fetchone()
                    if linked is None:
                        linked_id = None

                user_pocket_before = max(0, int(user[0] or 0))
                user_bank = decode_bank(user[1])
                user_bank_before = user_bank["balance"]
                linked_pocket_before = max(0, int(linked[0] or 0)) if linked else 0
                linked_bank = decode_bank(linked[1]) if linked else {"balance": 0}
                linked_bank_before = linked_bank["balance"]
                total_assets = (
                    user_pocket_before + user_bank_before
                    + linked_pocket_before + linked_bank_before
                )
                theoretical_penalty = max(
                    minimum_penalty, int(total_assets * penalty_rate)
                )
                remaining = theoretical_penalty
                user_pocket_loss = min(remaining, user_pocket_before)
                remaining -= user_pocket_loss
                user_bank_loss = min(remaining, user_bank_before)
                remaining -= user_bank_loss
                linked_pocket_loss = min(remaining, linked_pocket_before)
                remaining -= linked_pocket_loss
                linked_bank_loss = min(remaining, linked_bank_before)
                remaining -= linked_bank_loss

                user_pocket_after = user_pocket_before - user_pocket_loss
                user_bank["balance"] = user_bank_before - user_bank_loss
                self.connection.execute(
                    "UPDATE users SET fish_count=?,bank_savings=? WHERE id=?",
                    (user_pocket_after, self._encode(user_bank), user_id),
                )
                if linked_id is not None:
                    linked_pocket_after = linked_pocket_before - linked_pocket_loss
                    linked_bank["balance"] = linked_bank_before - linked_bank_loss
                    self.connection.execute(
                        "UPDATE users SET fish_count=?,bank_savings=? WHERE id=?",
                        (linked_pocket_after, self._encode(linked_bank), linked_id),
                    )
                self._set_attribute_in_transaction(user_id, "lottery_timestamps", [])
                self._set_attribute_in_transaction(
                    user_id, "lottery_ban_until", now + ban_seconds
                )
                for target_id, asset_type, loss, balance_after in (
                    (user_id, "fish_count", user_pocket_loss, user_pocket_after),
                    (user_id, "bank_savings", user_bank_loss, user_bank["balance"]),
                    (linked_id, "fish_count", linked_pocket_loss,
                     linked_pocket_before - linked_pocket_loss),
                    (linked_id, "bank_savings", linked_bank_loss, linked_bank["balance"]),
                ):
                    if target_id is not None and loss:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                            "VALUES (?,?,?,?,?)",
                            (str(target_id), asset_type, -loss, balance_after,
                             "lottery_divine_punishment"),
                        )
                actual_total = (
                    user_pocket_loss + user_bank_loss
                    + linked_pocket_loss + linked_bank_loss
                )
                self.connection.commit()
                return {
                    "theoretical_penalty": theoretical_penalty,
                    "actual_total": actual_total,
                    "user_pocket": user_pocket_loss, "user_bank": user_bank_loss,
                    "linked_user_id": linked_id,
                    "linked_pocket": linked_pocket_loss,
                    "linked_bank": linked_bank_loss,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_duel(
        self, winner_id: str, loser_id: str, wager: int, *, count_win: bool,
        consume_lucky_charm: bool, charm_protected: bool,
    ) -> dict[str, Any]:
        """同时提交决斗的护符消耗、计数、好感度和赌注转移。"""
        winner_id, loser_id, wager = str(winner_id), str(loser_id), int(wager)
        if winner_id == loser_id or wager < 0:
            raise ValueError("invalid duel settlement")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                winner = self.connection.execute(
                    "SELECT fish_count,favorability FROM users WHERE id=?", (winner_id,)
                ).fetchone()
                loser = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (loser_id,)
                ).fetchone()
                if winner is None or loser is None:
                    raise ValueError("duel participant does not exist")

                loser_inventory = self.get_inventory(loser_id)
                if consume_lucky_charm:
                    if "决斗幸运符" not in loser_inventory:
                        raise ValueError("duel lucky charm is missing")
                    loser_inventory.remove("决斗幸运符")
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (loser_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(loser_id, index, item) for index, item in enumerate(loser_inventory)],
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?,?)",
                        (loser_id, "inventory:决斗幸运符", -1,
                         loser_inventory.count("决斗幸运符"), "duel_lucky_charm"),
                    )

                duel_wins = weekly_duel_wins = None
                if not charm_protected:
                    loser_before = int(loser[0] or 0)
                    if loser_before < wager:
                        raise ValueError("insufficient duel wager balance")
                    winner_before = int(winner[0] or 0)
                    winner_after, loser_after = winner_before + wager, loser_before - wager
                    if wager:
                        self.connection.execute(
                            "UPDATE users SET fish_count=? WHERE id=?", (winner_after, winner_id)
                        )
                        self.connection.execute(
                            "UPDATE users SET fish_count=? WHERE id=?", (loser_after, loser_id)
                        )
                        self.connection.executemany(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                            "VALUES (?,'fish_count',?,?,?,?)",
                            [
                                (winner_id, wager, winner_after, "duel_wager",
                                 self._encode({"opponent_id": loser_id})),
                                (loser_id, -wager, loser_after, "duel_wager",
                                 self._encode({"opponent_id": winner_id})),
                            ],
                        )
                    if count_win:
                        attrs = self.get_attributes(winner_id)
                        duel_wins = int(attrs.get("duel_wins", 0)) + 1
                        weekly_duel_wins = int(attrs.get("weekly_duel_wins", 0)) + 1
                        self._set_attribute_in_transaction(winner_id, "duel_wins", duel_wins)
                        self._set_attribute_in_transaction(
                            winner_id, "weekly_duel_wins", weekly_duel_wins
                        )
                        self.connection.execute(
                            "UPDATE users SET favorability=? WHERE id=?",
                            (int(winner[1] or 0) + 2, winner_id),
                        )
                self.connection.commit()
                return {
                    "status": "protected" if charm_protected else "settled",
                    "duel_wins": duel_wins,
                    "weekly_duel_wins": weekly_duel_wins,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_revenge(
        self, attacker_id: str, victim_id: str, now: float, *,
        stolen_amount: int, kept_amount: int, minimum_reserve: int,
    ) -> dict[str, Any]:
        """消耗一次匹配的复仇机会，并在同一事务中转移资产。"""
        attacker_id, victim_id = str(attacker_id), str(victim_id)
        stolen_amount, kept_amount = int(stolen_amount), int(kept_amount)
        minimum_reserve = int(minimum_reserve)
        if attacker_id == victim_id or min(stolen_amount, kept_amount, minimum_reserve) < 0:
            raise ValueError("invalid revenge settlement")
        if kept_amount > stolen_amount:
            raise ValueError("revenge payout exceeds amount taken")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attacker = self.connection.execute(
                    "SELECT fish_count,favorability FROM users WHERE id=?", (attacker_id,)
                ).fetchone()
                victim = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (victim_id,)
                ).fetchone()
                if attacker is None or victim is None:
                    raise ValueError("revenge participant does not exist")
                revenge = self.get_attributes(attacker_id).get("revenge_target")
                if (not isinstance(revenge, dict)
                        or str(revenge.get("id")) != victim_id
                        or float(revenge.get("expires_at", 0)) < float(now)):
                    raise ValueError("revenge opportunity is missing or expired")
                self._set_attribute_in_transaction(attacker_id, "revenge_target", None)
                if stolen_amount == 0:
                    self.connection.commit()
                    return {"status": "failed", "stolen_amount": 0, "kept_amount": 0}

                victim_before = int(victim[0] or 0)
                if victim_before - stolen_amount < minimum_reserve:
                    raise ValueError("revenge target balance changed")
                attacker_before = int(attacker[0] or 0)
                victim_after = victim_before - stolen_amount
                attacker_after = attacker_before + kept_amount
                self.connection.execute(
                    "UPDATE users SET fish_count=?,favorability=? WHERE id=?",
                    (attacker_after, int(attacker[1] or 0) + 1, attacker_id),
                )
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (victim_after, victim_id)
                )
                self.connection.executemany(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'fish_count',?,?,?,?)",
                    [
                        (attacker_id, kept_amount, attacker_after, "revenge_settlement",
                         self._encode({"opponent_id": victim_id, "taken": stolen_amount})),
                        (victim_id, -stolen_amount, victim_after, "revenge_settlement",
                         self._encode({"opponent_id": attacker_id, "kept": kept_amount})),
                    ],
                )
                self.connection.commit()
                return {
                    "status": "settled", "stolen_amount": stolen_amount,
                    "kept_amount": kept_amount, "attacker_balance": attacker_after,
                    "victim_balance": victim_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_bank_rob(
        self, attacker_id: str, victim_id: str, now: float, *, success: bool,
        forced: bool, action_cost: int, stolen_amount: int, kept_amount: int,
        attacker_cooldown: float, victim_min_bank: int, success_protection: float,
        failure_protection: float, failure_freeze_seconds: float,
    ) -> dict[str, Any]:
        """统一结算突袭金库的资产、增益、冷却和保护状态。"""
        attacker_id, victim_id = str(attacker_id), str(victim_id)
        action_cost, stolen_amount, kept_amount = map(
            int, (action_cost, stolen_amount, kept_amount)
        )
        if attacker_id == victim_id or min(action_cost, stolen_amount, kept_amount) < 0:
            raise ValueError("invalid bank raid settlement")
        if kept_amount > stolen_amount or (forced and not success):
            raise ValueError("invalid forced bank raid outcome")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attacker = self.connection.execute(
                    "SELECT fish_count,bank_savings FROM users WHERE id=?", (attacker_id,)
                ).fetchone()
                victim = self.connection.execute(
                    "SELECT bank_savings FROM users WHERE id=?", (victim_id,)
                ).fetchone()
                if attacker is None or victim is None:
                    raise ValueError("bank raid participant does not exist")
                try:
                    attacker_bank = dict(json.loads(attacker[1] or "{}"))
                    victim_bank = dict(json.loads(victim[0] or "{}"))
                except (TypeError, ValueError):
                    raise ValueError("invalid bank account data")
                attacker_attrs = self.get_attributes(attacker_id)
                victim_attrs = self.get_attributes(victim_id)

                if forced:
                    buffs = self.get_buffs(attacker_id)
                    contract_index = next((
                        index for index, buff in enumerate(buffs)
                        if isinstance(buff, dict)
                        and buff.get("effect_id") == "guaranteed_bank_rob"
                        and str(buff.get("target_id")) == victim_id
                        and float(buff.get("expires_at", 0)) > float(now)
                    ), None)
                    if contract_index is None:
                        raise ValueError("matching bank raid contract is missing")
                    buffs.pop(contract_index)
                    self.connection.execute(
                        "UPDATE user_buff_state SET revision=revision+1 WHERE user_id=?",
                        (attacker_id,),
                    )
                    self._replace_rows(attacker_id, buffs)
                else:
                    if float(now) - float(attacker_attrs.get("last_bank_rob_time", 0)) < float(attacker_cooldown):
                        raise ValueError("bank raid attacker is cooling down")
                    if float(now) < float(victim_attrs.get("under_protection_until", 0)):
                        raise ValueError("bank raid victim is protected")
                    if int(victim_bank.get("balance", 0)) < int(victim_min_bank):
                        raise ValueError("bank raid target balance is too low")

                attacker_before = int(attacker[0] or 0)
                if attacker_before < action_cost:
                    raise ValueError("insufficient bank raid action funds")
                pocket_after_cost = attacker_before - action_cost
                attacker_bank_before = int(attacker_bank.get("balance", 0))
                victim_bank_before = int(victim_bank.get("balance", 0))
                self._set_attribute_in_transaction(
                    attacker_id, "last_bank_rob_time",
                    float(now) if not forced else attacker_attrs.get("last_bank_rob_time", 0.0),
                )

                if success:
                    if victim_bank_before < stolen_amount:
                        raise ValueError("bank raid target balance changed")
                    attacker_after = pocket_after_cost + kept_amount
                    victim_bank_after = victim_bank_before - stolen_amount
                    victim_bank["balance"] = victim_bank_after
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?", (attacker_after, attacker_id)
                    )
                    self.connection.execute(
                        "UPDATE users SET bank_savings=? WHERE id=?",
                        (self._encode(victim_bank), victim_id),
                    )
                    self._set_attribute_in_transaction(
                        victim_id, "under_protection_until", float(now) + float(success_protection)
                    )
                    penalty_pocket = penalty_bank = 0
                    status = "success"
                else:
                    penalty_total = min(
                        int(pocket_after_cost * 0.20 + attacker_bank_before * 0.10),
                        action_cost * 2,
                    )
                    penalty_pocket = min(penalty_total, pocket_after_cost)
                    penalty_bank = min(penalty_total - penalty_pocket, attacker_bank_before)
                    attacker_after = pocket_after_cost - penalty_pocket
                    attacker_bank_after = attacker_bank_before - penalty_bank
                    attacker_bank["balance"] = attacker_bank_after
                    self.connection.execute(
                        "UPDATE users SET fish_count=?,bank_savings=? WHERE id=?",
                        (attacker_after, self._encode(attacker_bank), attacker_id),
                    )
                    self._set_attribute_in_transaction(
                        attacker_id, "bank_frozen_until",
                        float(now) + float(failure_freeze_seconds),
                    )
                    self._set_attribute_in_transaction(
                        victim_id, "under_protection_until", float(now) + float(failure_protection)
                    )
                    victim_bank_after = victim_bank_before
                    status = "failed"

                fish_delta = attacker_after - attacker_before
                if fish_delta:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (attacker_id, fish_delta, attacker_after, "bank_rob_settlement",
                         self._encode({"victim_id": victim_id, "action_cost": action_cost})),
                    )
                if success and stolen_amount:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'bank_balance',?,?,?,?)",
                        (victim_id, -stolen_amount, victim_bank_after, "bank_rob_settlement",
                         self._encode({"attacker_id": attacker_id, "kept": kept_amount})),
                    )
                if not success and penalty_bank:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'bank_balance',?,?,?)",
                        (attacker_id, -penalty_bank, attacker_bank_before - penalty_bank,
                         "bank_rob_penalty"),
                    )
                self.connection.commit()
                return {
                    "status": status, "action_cost": action_cost,
                    "stolen_amount": stolen_amount if success else 0,
                    "kept_amount": kept_amount if success else 0,
                    "penalty_pocket": penalty_pocket,
                    "penalty_bank": penalty_bank,
                    "penalty_total": penalty_pocket + penalty_bank,
                    "attacker_balance": attacker_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_pocket_raid(
        self, attacker_id: str, victim_id: str, now: float, *, outcome: str,
        info_fee: int, stolen_amount: int, kept_amount: int, minimum_reserve: int,
        attacker_cooldown: float, victim_cooldown: float, cloak_used: bool = False,
        scout_used: bool = False, trap_triggered: bool = False,
        scapegoat_triggered: bool = False,
    ) -> dict[str, Any]:
        """在同一事务中结算口袋奇袭的玩家及运行状态。"""
        allowed = {
            "guard_charm", "empty_success", "success", "shelter_3",
            "shelter_2", "shelter_1", "standard_failure",
        }
        attacker_id, victim_id = str(attacker_id), str(victim_id)
        info_fee, stolen_amount, kept_amount, minimum_reserve = map(
            int, (info_fee, stolen_amount, kept_amount, minimum_reserve)
        )
        if (outcome not in allowed or attacker_id == victim_id
                or min(info_fee, stolen_amount, kept_amount, minimum_reserve) < 0
                or kept_amount > stolen_amount):
            raise ValueError("invalid pocket raid settlement")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attacker = self.connection.execute(
                    "SELECT fish_count,favorability FROM users WHERE id=?", (attacker_id,)
                ).fetchone()
                victim = self.connection.execute(
                    "SELECT fish_count,favorability FROM users WHERE id=?", (victim_id,)
                ).fetchone()
                if attacker is None or victim is None:
                    raise ValueError("pocket raid participant does not exist")
                attacker_attrs = self.get_attributes(attacker_id)
                victim_attrs = self.get_attributes(victim_id)
                if float(now) - float(attacker_attrs.get("last_attack_time", 0)) < float(attacker_cooldown):
                    raise ValueError("pocket raid attacker is cooling down")
                if float(now) < float(victim_attrs.get("under_protection_until", 0)):
                    raise ValueError("pocket raid victim is protected")
                attacker_before = int(attacker[0] or 0)
                victim_before = int(victim[0] or 0)
                if attacker_before < info_fee:
                    raise ValueError("insufficient pocket raid fee")
                attacker_after = attacker_before - info_fee
                victim_after = victim_before

                if cloak_used:
                    buffs = self.get_buffs(attacker_id)
                    index = next((
                        i for i, buff in enumerate(buffs)
                        if isinstance(buff, dict) and buff.get("name") == "猫咪的隐身斗篷"
                    ), None)
                    if index is None:
                        raise ValueError("pocket raid cloak is missing")
                    buffs.pop(index)
                    self.connection.execute(
                        "UPDATE user_buff_state SET revision=revision+1 WHERE user_id=?",
                        (attacker_id,),
                    )
                    self._replace_rows(attacker_id, buffs)

                attacker_inventory = self.get_inventory(attacker_id)
                victim_inventory = self.get_inventory(victim_id)
                if outcome == "guard_charm":
                    if "年年的守护符" not in victim_inventory:
                        raise ValueError("raid guard charm is missing")
                    victim_inventory.remove("年年的守护符")
                if trap_triggered:
                    if outcome != "standard_failure" or "老鼠夹子" not in victim_inventory:
                        raise ValueError("raid trap is missing")
                    victim_inventory.remove("老鼠夹子")
                if scapegoat_triggered:
                    if outcome != "standard_failure" or "替身玩偶" not in attacker_inventory:
                        raise ValueError("raid scapegoat is missing")
                    attacker_inventory.remove("替身玩偶")
                if outcome == "shelter_3":
                    victim_inventory.append("年年的守护符")

                bounty_reward = 0
                rob_success_count = weekly_success_count = times_robbed_count = None
                penalty_loss = 0
                compensation = 0
                runtime_row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                runtime = json.loads(runtime_row[0] or "{}") if runtime_row else {}
                if outcome == "success":
                    if victim_before - stolen_amount < minimum_reserve:
                        raise ValueError("pocket raid target balance changed")
                    wanted = dict(runtime.get("wanted_list", {}))
                    bounty = wanted.pop(victim_id, None)
                    if isinstance(bounty, dict):
                        bounty_reward = int(bounty.get("bounty", 0))
                        runtime["wanted_list"] = wanted
                        self.connection.execute(
                            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                            (self._encode(runtime),),
                        )
                    victim_after -= stolen_amount
                    attacker_after += kept_amount + bounty_reward
                    times_robbed_count = int(victim_attrs.get("times_robbed_count", 0)) + 1
                    rob_success_count = int(attacker_attrs.get("rob_success_count", 0)) + 1
                    weekly_success_count = int(attacker_attrs.get("weekly_attack_success_count", 0)) + 1
                    self._set_attribute_in_transaction(victim_id, "times_robbed_count", times_robbed_count)
                    self._set_attribute_in_transaction(
                        victim_id, "revenge_target",
                        {"id": attacker_id, "expires_at": float(now) + 86400},
                    )
                    self._set_attribute_in_transaction(attacker_id, "rob_success_count", rob_success_count)
                    self._set_attribute_in_transaction(
                        attacker_id, "weekly_attack_success_count", weekly_success_count
                    )
                    self.connection.execute(
                        "UPDATE users SET favorability=? WHERE id=?",
                        (int(victim[1] or 0) + 1, victim_id),
                    )
                    self.connection.execute(
                        "UPDATE users SET favorability=? WHERE id=?",
                        (int(attacker[1] or 0) - 2, attacker_id),
                    )
                    if scout_used:
                        scout = attacker_attrs.get("scout_buff")
                        if not isinstance(scout, dict) or str(scout.get("target_id")) != victim_id:
                            raise ValueError("matching scout buff is missing")
                        self._set_attribute_in_transaction(attacker_id, "scout_buff", None)
                elif outcome == "shelter_2":
                    penalty_loss = min(int(attacker_after * 0.10), 150)
                    attacker_after -= penalty_loss
                elif outcome == "standard_failure":
                    computed_penalty = min(
                        int(attacker_after * (0.15 if trap_triggered else 0.05)),
                        info_fee * (10 if trap_triggered else 5),
                    )
                    penalty_loss = 0 if scapegoat_triggered else computed_penalty
                    attacker_after -= penalty_loss
                    compensation = int(info_fee * 0.5)
                    victim_after += compensation
                    rob_fail_count = int(attacker_attrs.get("rob_fail_count", 0)) + 1
                    self._set_attribute_in_transaction(attacker_id, "rob_fail_count", rob_fail_count)
                    self.connection.execute(
                        "UPDATE users SET favorability=? WHERE id=?",
                        (int(attacker[1] or 0) - 3, attacker_id),
                    )
                    if scout_used:
                        self._set_attribute_in_transaction(attacker_id, "scout_buff", None)

                self._set_attribute_in_transaction(attacker_id, "last_attack_time", float(now))
                if outcome != "guard_charm":
                    multiplier = 2 if outcome == "shelter_3" else 1.5 if outcome == "shelter_2" else 1
                    self._set_attribute_in_transaction(
                        victim_id, "under_protection_until",
                        float(now) + float(victim_cooldown) * multiplier,
                    )
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (attacker_after, attacker_id)
                )
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (victim_after, victim_id)
                )
                for user_id, inventory in ((attacker_id, attacker_inventory), (victim_id, victim_inventory)):
                    self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, i, item) for i, item in enumerate(inventory)],
                    )
                for user_id, before, after in (
                    (attacker_id, attacker_before, attacker_after),
                    (victim_id, victim_before, victim_after),
                ):
                    if before != after:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                            "VALUES (?,'fish_count',?,?,?,?)",
                            (user_id, after - before, after, "pocket_raid_settlement",
                             self._encode({"opponent_id": victim_id if user_id == attacker_id else attacker_id,
                                           "outcome": outcome})),
                        )
                self.connection.commit()
                return {
                    "status": outcome, "bounty_reward": bounty_reward,
                    "penalty_loss": penalty_loss, "compensation": compensation,
                    "rob_success_count": rob_success_count,
                    "weekly_attack_success_count": weekly_success_count,
                    "times_robbed_count": times_robbed_count,
                }
            except Exception:
                self.connection.rollback()
                raise

    def commit_scout(
        self, user_id: str, cost: int, scout_buff: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """在同一事务中支付侦察费用并保存结果。"""
        user_id, cost = str(user_id), int(cost)
        if cost < 0:
            raise ValueError("invalid scout cost")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None or int(row[0] or 0) < cost:
                    raise ValueError("insufficient scout funds")
                before = int(row[0] or 0)
                after = before - cost
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (after, user_id)
                )
                if scout_buff is not None:
                    self._set_attribute_in_transaction(
                        user_id, "scout_buff", dict(scout_buff)
                    )
                if cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?,?)",
                        (user_id, -cost, after, "scouting_fee"),
                    )
                self.connection.commit()
                return {"status": "scouted", "balance_after": after}
            except Exception:
                self.connection.rollback()
                raise

    def commit_photograph(
        self, user_id: str, filename: str | None, *, total_photo_count: int,
        completion_reward: int,
    ) -> dict[str, Any]:
        """消耗胶卷并提交照片及一次性收集奖励。"""
        user_id = str(user_id)
        total_photo_count, completion_reward = int(total_photo_count), int(completion_reward)
        if total_photo_count < 0 or completion_reward < 0:
            raise ValueError("invalid photograph settlement")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("photographer does not exist")
                inventory = self.get_inventory(user_id)
                if "一卷胶卷" not in inventory:
                    raise ValueError("camera film is missing")
                inventory.remove("一卷胶卷")
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, i, item) for i, item in enumerate(inventory)],
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,?,?,?,?)",
                    (user_id, "inventory:一卷胶卷", -1, inventory.count("一卷胶卷"),
                     "photograph_film"),
                )
                if filename is None:
                    self.connection.commit()
                    return {"status": "failed", "is_new_photo": False, "reward": 0}

                attrs = self.get_attributes(user_id)
                collected = list(attrs.get("collected_photos", []))
                is_new = str(filename) not in collected
                if is_new:
                    collected.append(str(filename))
                    self._set_attribute_in_transaction(user_id, "collected_photos", collected)
                reward_claimed = bool(attrs.get("photography_completion_reward_claimed", False))
                reward = 0
                if (is_new and total_photo_count > 0
                        and len(set(collected)) >= total_photo_count and not reward_claimed):
                    reward = completion_reward
                    self._set_attribute_in_transaction(
                        user_id, "photography_completion_reward_claimed", True
                    )
                    before = int(row[0] or 0)
                    after = before + reward
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?", (after, user_id)
                    )
                    if reward:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                            "VALUES (?,'fish_count',?,?,?)",
                            (user_id, reward, after, "photography_completion"),
                        )
                self.connection.commit()
                return {
                    "status": "captured", "is_new_photo": is_new,
                    "collected_count": len(collected), "reward": reward,
                }
            except Exception:
                self.connection.rollback()
                raise

    def contribute_guardian_rune(
        self, user_id: str, rune_key: str, amount: int,
        upgrade_costs: Iterable[int],
    ) -> dict[str, Any]:
        """在同一事务中扣除费用并推进共享守护符文进度。"""
        user_id, rune_key, amount = str(user_id), str(rune_key), int(amount)
        costs = [int(value) for value in upgrade_costs]
        if amount <= 0 or any(value <= 0 for value in costs):
            raise ValueError("invalid guardian rune contribution")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                user = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if user is None or int(user[0] or 0) < amount:
                    raise ValueError("insufficient guardian rune funds")
                record = self._document_by_logical_id("server_stats", "guardian_runes")
                if record is None:
                    raise ValueError("guardian rune state is missing")
                doc_id, state = record
                rune = state.get("runes", {}).get(rune_key)
                if not isinstance(rune, dict):
                    raise ValueError("guardian rune does not exist")
                old_level = int(rune.get("level", 0))
                if old_level >= len(costs):
                    raise ValueError("guardian rune is already max level")
                rune["charge"] = int(rune.get("charge", 0)) + amount
                level_up = False
                if rune["charge"] >= costs[old_level]:
                    rune["charge"] -= costs[old_level]
                    rune["level"] = old_level + 1
                    level_up = True
                before = int(user[0] or 0)
                after = before - amount
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (after, user_id)
                )
                self._write_document("server_stats", doc_id, state)
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'fish_count',?,?,?,?)",
                    (user_id, -amount, after, "guardian_rune_contribution",
                     self._encode({"rune_key": rune_key})),
                )
                self.connection.commit()
                return {
                    "status": "contributed", "level_up": level_up,
                    "level": int(rune.get("level", 0)),
                    "charge": int(rune.get("charge", 0)),
                    "balance_after": after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def consume_item_and_update_runtime(
        self, user_id: str, item_name: str, updates: Mapping[str, Any], *,
        expected: Mapping[str, Any] | None = None, favorability_delta: int = 0,
    ) -> dict[str, Any]:
        """在同一事务中消耗道具并更新运行状态。"""
        user_id, item_name = str(user_id), str(item_name)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                runtime = json.loads(row[0] or "{}") if row else {}
                for key, value in dict(expected or {}).items():
                    if runtime.get(key) != value:
                        raise ValueError("runtime state precondition changed")
                inventory = self.get_inventory(user_id)
                if item_name not in inventory:
                    raise ValueError("runtime effect item is missing")
                inventory.remove(item_name)
                runtime.update(copy.deepcopy(dict(updates)))
                if favorability_delta:
                    changed = self.connection.execute(
                        "UPDATE users SET favorability=COALESCE(favorability,0)+? WHERE id=?",
                        (int(favorability_delta), user_id),
                    )
                    if changed.rowcount != 1:
                        raise ValueError("runtime effect player is missing")
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, i, item) for i, item in enumerate(inventory)],
                )
                self.connection.execute(
                    "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                    "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                    (self._encode(runtime),),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,?,?,?,?)",
                    (user_id, f"inventory:{item_name}", -1, inventory.count(item_name),
                     "runtime_item_effect"),
                )
                self.connection.commit()
                return runtime
            except Exception:
                self.connection.rollback()
                raise

    def settle_wake_up(
        self, user_id: str, item_name: str, *, break_item: bool,
    ) -> dict[str, Any]:
        """在同一事务中唤醒机器人，按条件损坏触发道具，避免重复结算。"""
        user_id, item_name = str(user_id), str(item_name)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                runtime = json.loads(row[0] or "{}") if row else {}
                if not runtime.get("is_sleeping", False):
                    raise ValueError("bot is already awake")

                inventory = self.get_inventory(user_id)
                if item_name not in inventory:
                    raise ValueError("wake-up item is missing")

                if break_item:
                    inventory.remove(item_name)
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) "
                        "VALUES (?,?,?)",
                        [(user_id, i, item) for i, item in enumerate(inventory)],
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?,?)",
                        (user_id, f"inventory:{item_name}", -1,
                         inventory.count(item_name), "wake_up_item_broken"),
                    )

                runtime["is_sleeping"] = False
                runtime["sleep_end_time"] = None
                self.connection.execute(
                    "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                    "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                    (self._encode(runtime),),
                )
                self.connection.commit()
                return {
                    "item_broken": bool(break_item),
                    "runtime": copy.deepcopy(runtime),
                }
            except Exception:
                self.connection.rollback()
                raise

    def get_runtime_state_field(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self.connection.execute(
                "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
            ).fetchone()
            runtime = json.loads(row[0] or "{}") if row else {}
            return copy.deepcopy(runtime.get(str(key), default))

    def get_item_supply_snapshot(
        self, item_names: Iterable[str] | None = None,
    ) -> dict[str, dict[str, int]]:
        """返回玩家控制的全部流通数量与持有人数。厨房、保险箱、交易所和牧场仓库中仍可取出的物品也计入流通，避免临时报价前藏库存。"""
        requested = None if item_names is None else [str(name) for name in item_names]
        requested_set = None if requested is None else set(requested)
        with self._lock:
            holdings: Counter[tuple[str, str]] = Counter()

            def add(item_name: Any, user_id: Any, quantity: Any) -> None:
                name = str(item_name or "").strip()
                owner = str(user_id or "").strip()
                try:
                    amount = int(quantity)
                except (TypeError, ValueError):
                    return
                if not name or not owner or amount <= 0:
                    return
                if requested_set is not None and name not in requested_set:
                    return
                holdings[(name, owner)] += amount

            for row in self.connection.execute(
                "SELECT item_name,user_id,COUNT(*) quantity FROM user_inventory "
                "GROUP BY item_name,user_id"
            ).fetchall():
                add(row[0], row[1], row[2])

            if self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='cooking_pantry'"
            ).fetchone() is not None:
                for row in self.connection.execute(
                    "SELECT item_name,user_id,quantity FROM cooking_pantry"
                ).fetchall():
                    add(row[0], row[1], row[2])

            if self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='user_attributes'"
            ).fetchone() is not None:
                for row in self.connection.execute(
                    "SELECT user_id,value FROM user_attributes "
                    "WHERE attribute_key='dimensional_safe'"
                ).fetchall():
                    try:
                        safe = json.loads(row[1] or "{}")
                    except (TypeError, ValueError, json.JSONDecodeError):
                        continue
                    for item_name, quantity in Counter(safe.get("items") or []).items():
                        add(item_name, row[0], quantity)

            if self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='document_records'"
            ).fetchone() is not None:
                for row in self.connection.execute(
                    "SELECT data FROM document_records WHERE table_name='marketplace'"
                ).fetchall():
                    try:
                        listing = json.loads(row[0] or "{}")
                    except (TypeError, ValueError, json.JSONDecodeError):
                        continue
                    if listing.get("status") == "active":
                        add(
                            listing.get("item_name"),
                            listing.get("seller_id"),
                            listing.get("quantity", 1),
                        )

            if self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='rift_ranch_profiles'"
            ).fetchone() is not None:
                for row in self.connection.execute(
                    "SELECT user_id,warehouse FROM rift_ranch_profiles"
                ).fetchall():
                    try:
                        warehouse = json.loads(row[1] or "{}")
                    except (TypeError, ValueError, json.JSONDecodeError):
                        continue
                    for item_name, quantity in dict(warehouse).items():
                        add(item_name, row[0], quantity)

            result = {
                name: {"quantity": 0, "holders": 0}
                for name in (requested or [])
            }
            holders: dict[str, set[str]] = {}
            for (item_name, user_id), quantity in holdings.items():
                details = result.setdefault(item_name, {"quantity": 0, "holders": 0})
                details["quantity"] += int(quantity)
                holders.setdefault(item_name, set()).add(user_id)
            for item_name, owners in holders.items():
                result[item_name]["holders"] = len(owners)
            return result

    def get_recent_item_flow_snapshot(
        self,
        item_names: Iterable[str] | None = None,
        *,
        window_days: int = 7,
        as_of: float | None = None,
    ) -> dict[str, dict[str, float | int]]:
        """统计有限时间窗口内的真实产出和消耗速度。没有每日记录的旧数据按零覆盖处理，不用历史总量推断当前速度。"""
        window_days = max(1, min(14, int(window_days)))
        current_ts = time.time() if as_of is None else float(as_of)
        current_day = datetime.datetime.fromtimestamp(current_ts).date()
        included_days = {
            (current_day - datetime.timedelta(days=offset)).isoformat()
            for offset in range(window_days)
        }
        requested = None if item_names is None else [str(name) for name in item_names]
        requested_set = None if requested is None else set(requested)
        result: dict[str, dict[str, float | int]] = {
            name: {
                "produced": 0,
                "consumed": 0,
                "net": 0,
                "produced_per_day": 0.0,
                "consumed_per_day": 0.0,
                "net_per_day": 0.0,
                "coverage_days": 0.0,
            }
            for name in (requested or [])
        }
        with self._lock:
            if self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='document_records'"
            ).fetchone() is None:
                return result
            rows = self.connection.execute(
                "SELECT data FROM document_records WHERE table_name='item_stats'"
            ).fetchall()

        for row in rows:
            try:
                stat = json.loads(row[0] or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            item_name = str(stat.get("name") or "").strip()
            if not item_name or (
                requested_set is not None and item_name not in requested_set
            ):
                continue
            produced = consumed = 0
            first_ts: float | None = None
            for day, raw_flow in dict(stat.get("daily_flow") or {}).items():
                if day not in included_days:
                    continue
                flow = dict(raw_flow or {})
                produced += max(0, int(flow.get("produced", 0)))
                consumed += max(0, int(flow.get("consumed", 0)))
                try:
                    observed_ts = float(flow.get("first_ts", current_ts))
                except (TypeError, ValueError):
                    observed_ts = current_ts
                first_ts = observed_ts if first_ts is None else min(first_ts, observed_ts)
            if first_ts is None:
                continue
            coverage_days = max(
                1.0,
                min(float(window_days), (current_ts - first_ts) / 86400.0),
            )
            result[item_name] = {
                "produced": produced,
                "consumed": consumed,
                "net": produced - consumed,
                "produced_per_day": produced / coverage_days,
                "consumed_per_day": consumed / coverage_days,
                "net_per_day": (produced - consumed) / coverage_days,
                "coverage_days": coverage_days,
            }
        return result

    def get_recent_trader_acquisition_snapshot(
        self,
        item_names: Iterable[str] | None = None,
        *,
        window_days: int = 7,
        as_of: float | None = None,
    ) -> dict[str, dict[str, float | int]]:
        """统计近期玩家售给运行时商人的数量。runtime_stock_trade 的负背包流水代表出售，与合成或使用消耗区分。"""
        window_days = max(1, min(14, int(window_days)))
        current_ts = time.time() if as_of is None else float(as_of)
        cutoff_ts = current_ts - window_days * 86400
        requested = None if item_names is None else [str(name) for name in item_names]
        requested_set = None if requested is None else set(requested)
        result: dict[str, dict[str, float | int]] = {
            name: {
                "acquired": 0,
                "acquired_per_day": 0.0,
                "coverage_days": 0.0,
            }
            for name in (requested or [])
        }

        with self._lock:
            if self.connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='asset_ledger'"
            ).fetchone() is None:
                return result
            rows = self.connection.execute(
                "SELECT substr(asset_type, 11) item_name, "
                "SUM(-delta) acquired, "
                "MIN(CAST(strftime('%s', created_at) AS REAL)) first_ts "
                "FROM asset_ledger "
                "WHERE reason='runtime_stock_trade' AND delta<0 "
                "AND asset_type LIKE 'inventory:%' "
                "AND created_at>=datetime(?, 'unixepoch') "
                "AND created_at<=datetime(?, 'unixepoch') "
                "GROUP BY asset_type",
                (cutoff_ts, current_ts),
            ).fetchall()

        for row in rows:
            item_name = str(row[0] or "").strip()
            if not item_name or (
                requested_set is not None and item_name not in requested_set
            ):
                continue
            acquired = max(0, int(row[1] or 0))
            first_ts = float(row[2] or current_ts)
            coverage_days = max(
                1.0,
                min(float(window_days), (current_ts - first_ts) / 86400.0),
            )
            result[item_name] = {
                "acquired": acquired,
                "acquired_per_day": acquired / coverage_days,
                "coverage_days": coverage_days,
            }
        return result

    def settle_runtime_stock_trade(
        self, user_id: str, state_key: str, stock_side: str, stock_item_key: str, *,
        stock_quantity: int, fish_delta: int,
        consume_items: Iterable[str] = (), grant_items: Iterable[str] = (),
        sales_count_delta: int = 0,
        player_attributes: Mapping[str, Any] | None = None,
        treasury_field: str | None = None,
    ) -> dict[str, Any]:
        """在同一事务中结算玩家与共享商人库存的交易。"""
        user_id, state_key = str(user_id), str(state_key)
        stock_side, stock_item_key = str(stock_side), str(stock_item_key)
        stock_quantity, fish_delta = int(stock_quantity), int(fish_delta)
        sales_count_delta = int(sales_count_delta)
        consume_items, grant_items = list(consume_items), list(grant_items)
        if stock_quantity <= 0 or not all(
            isinstance(item, str) and item for item in consume_items + grant_items
        ):
            raise ValueError("invalid runtime stock trade")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                player = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if player is None:
                    raise ValueError("runtime stock trader does not exist")
                balance_before = int(player[0] or 0)
                balance_after = balance_before + fish_delta
                if balance_after < 0:
                    raise ValueError("insufficient runtime trade balance")

                runtime_row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                runtime = json.loads(runtime_row[0] or "{}") if runtime_row else {}
                state = runtime.get(state_key)
                if not isinstance(state, dict):
                    raise ValueError("runtime trade state is missing")
                if not state.get("is_active", False):
                    raise ValueError("runtime trader is inactive")
                stock_group = state.get(stock_side)
                if not isinstance(stock_group, dict):
                    raise ValueError("runtime stock group is missing")
                stock_item = stock_group.get(stock_item_key)
                if not isinstance(stock_item, dict):
                    raise ValueError("runtime stock item is missing")
                current_stock = int(stock_item.get("stock", 0))
                if current_stock < stock_quantity:
                    raise ValueError("runtime stock is insufficient")
                stock_item["stock"] = current_stock - stock_quantity
                treasury_after = None
                if treasury_field:
                    treasury_before = int(state.get(str(treasury_field), 0))
                    # 玩家与商人的现金变动互为相反数。
                    treasury_after = treasury_before - fish_delta
                    if treasury_after < 0:
                        raise ValueError("runtime trader treasury is insufficient")
                    state[str(treasury_field)] = treasury_after
                if sales_count_delta:
                    stock_item["sales_count"] = (
                        int(stock_item.get("sales_count", 0)) + sales_count_delta
                    )
                self.connection.execute(
                    "UPDATE server_stats SET data=? WHERE id='bot_runtime_state'",
                    (self._encode(runtime),),
                )

                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                for item in consume_items:
                    if item not in inventory_after:
                        raise ValueError("runtime trade item is missing")
                    inventory_after.remove(item)
                inventory_after.extend(grant_items)
                if inventory_after != inventory_before:
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, item)
                         for index, item in enumerate(inventory_after)],
                    )
                    before_counts, after_counts = Counter(inventory_before), Counter(inventory_after)
                    for item in before_counts.keys() | after_counts.keys():
                        delta = after_counts[item] - before_counts[item]
                        if delta:
                            self.connection.execute(
                                "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                                "VALUES (?,?,?,?,?)",
                                (user_id, f"inventory:{item}", delta, after_counts[item],
                                 "runtime_stock_trade"),
                            )
                if fish_delta:
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?", (balance_after, user_id)
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?,?)",
                        (user_id, fish_delta, balance_after, "runtime_stock_trade"),
                    )
                if player_attributes:
                    for key, value in player_attributes.items():
                        self._set_attribute_in_transaction(user_id, str(key), value)
                self.connection.commit()
                return {
                    "balance_after": balance_after,
                    "stock_after": current_stock - stock_quantity,
                    "inventory": inventory_after,
                    "treasury_after": treasury_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def start_vault_defense(
        self, runtime_updates: Mapping[str, Any], *, user_id: str | None = None,
        trigger_item: str | None = None,
    ) -> bool:
        """在同一事务中开启保卫战，并按需消耗触发道具。"""
        if (user_id is None) != (trigger_item is None):
            raise ValueError("vault trigger user and item must be provided together")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                runtime = json.loads(row[0] or "{}") if row else {}
                if runtime.get("vault_defense_active", False):
                    self.connection.rollback()
                    return False
                if user_id is not None:
                    user_id, trigger_item = str(user_id), str(trigger_item)
                    inventory = self.get_inventory(user_id)
                    if trigger_item not in inventory:
                        raise ValueError("vault defense trigger item is missing")
                    inventory.remove(trigger_item)
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, i, item) for i, item in enumerate(inventory)],
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?,?)",
                        (user_id, f"inventory:{trigger_item}", -1,
                         inventory.count(trigger_item), "vault_defense_trigger"),
                    )
                runtime.update(copy.deepcopy(dict(runtime_updates)))
                runtime["vault_defense_active"] = True
                self.connection.execute(
                    "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                    "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                    (self._encode(runtime),),
                )
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def plant_item(
        self, user_id: str, item_name: str, flower_pot: Mapping[str, Any],
        discovery: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """在同一事务中消耗种子、登记全服首次发现并播种。"""
        user_id, item_name = str(user_id), str(item_name)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count,flower_pot FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("gardener does not exist")
                try:
                    current_pot = json.loads(row[1] or "{}")
                except (TypeError, ValueError):
                    current_pot = {}
                if current_pot.get("item_name"):
                    raise ValueError("flower pot is occupied")
                inventory = self.get_inventory(user_id)
                if item_name not in inventory:
                    raise ValueError("planting item is missing")
                inventory.remove(item_name)
                first_discovery = False
                reward_fish = 0
                reward_item = None
                if discovery is not None and self._document_by_field(
                    "gardening_firsts", "item_name", item_name
                ) is None:
                    first_discovery = True
                    reward_fish = int(discovery.get("reward_fish", 0))
                    reward_item = discovery.get("reward_item")
                    doc = {
                        "item_name": item_name, "user_id": user_id,
                        "timestamp": time.time(),
                    }
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES (?,?,?)",
                        ("gardening_firsts", self._next_document_id("gardening_firsts"),
                         self._encode(doc)),
                    )
                    if reward_item:
                        reward_name, reward_quantity = reward_item
                        inventory.extend([str(reward_name)] * int(reward_quantity))
                before = int(row[0] or 0)
                after = before + reward_fish
                self.connection.execute(
                    "UPDATE users SET fish_count=?,flower_pot=? WHERE id=?",
                    (after, self._encode(dict(flower_pot)), user_id),
                )
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, i, item) for i, item in enumerate(inventory)],
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,?,?,?,?)",
                    (user_id, f"inventory:{item_name}", -1, inventory.count(item_name),
                     "plant_item"),
                )
                if reward_fish:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?,?)",
                        (user_id, reward_fish, after, "gardening_first_discovery"),
                    )
                self.connection.commit()
                return {
                    "status": "planted", "first_discovery": first_discovery,
                    "reward_fish": reward_fish, "reward_item": reward_item,
                    "fish_balance": after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def commit_gardening_operation(
        self, user_id: str, flower_pot: Mapping[str, Any], *,
        consume_items: Iterable[str] = (), grant_items: Iterable[str] = (),
        fish_delta: int = 0, shard_delta: int = 0,
        first_event: str | None = None, first_reward_fish: int = 0,
        player_attributes: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """同时提交种植资产、花盆状态和首次发现记录。"""
        user_id = str(user_id)
        consume_items, grant_items = list(consume_items), list(grant_items)
        fish_delta, shard_delta = int(fish_delta), int(shard_delta)
        first_reward_fish = int(first_reward_fish)
        if first_reward_fish < 0 or not all(
            isinstance(item, str) and item for item in consume_items + grant_items
        ):
            raise ValueError("invalid gardening operation")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                user = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if user is None:
                    raise ValueError("gardener does not exist")
                attrs = self.get_attributes(user_id)
                shards_before = int(attrs.get("gacha_shards", 0))
                shards_after = shards_before + shard_delta
                if shards_after < 0:
                    raise ValueError("insufficient gardening shards")

                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                for item in consume_items:
                    if item not in inventory_after:
                        raise ValueError("gardening item is missing")
                    inventory_after.remove(item)
                inventory_after.extend(grant_items)

                first_claimed = False
                if first_event and self._document_by_field(
                    "gardening_firsts", "event_name", str(first_event)
                ) is None:
                    first_claimed = True
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES (?,?,?)",
                        ("gardening_firsts", self._next_document_id("gardening_firsts"),
                         self._encode({
                             "event_name": str(first_event), "user_id": user_id,
                             "timestamp": time.time(),
                         })),
                    )
                applied_fish_delta = fish_delta + (first_reward_fish if first_claimed else 0)
                fish_before = int(user[0] or 0)
                fish_after = fish_before + applied_fish_delta
                if fish_after < 0:
                    raise ValueError("insufficient gardening fish balance")
                self.connection.execute(
                    "UPDATE users SET fish_count=?,flower_pot=? WHERE id=?",
                    (fish_after, self._encode(dict(flower_pot)), user_id),
                )
                if inventory_after != inventory_before:
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, item)
                         for index, item in enumerate(inventory_after)],
                    )
                    before_counts, after_counts = Counter(inventory_before), Counter(inventory_after)
                    for item in before_counts.keys() | after_counts.keys():
                        delta = after_counts[item] - before_counts[item]
                        if delta:
                            self.connection.execute(
                                "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                                "VALUES (?,?,?,?,?)",
                                (user_id, f"inventory:{item}", delta, after_counts[item],
                                 "gardening_operation"),
                            )
                if shard_delta:
                    self._set_attribute_in_transaction(
                        user_id, "gacha_shards", shards_after
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?,?)",
                        (user_id, "gacha_shards", shard_delta, shards_after,
                         "gardening_operation"),
                    )
                if player_attributes:
                    for key, value in player_attributes.items():
                        self._set_attribute_in_transaction(user_id, str(key), value)
                if applied_fish_delta:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?,?)",
                        (user_id, applied_fish_delta, fish_after, "gardening_operation"),
                    )
                self.connection.commit()
                return {
                    "first_claimed": first_claimed, "fish_count": fish_after,
                    "gacha_shards": shards_after, "inventory": inventory_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def attack_world_boss(
        self, user_id: str, user_name: str, damage: int, attack_time: float,
        cooldown: float, expected_spawn_time: float, consumed_items: Iterable[str] = (),
    ) -> dict[str, Any]:
        """一次性结算攻击消耗、冷却、伤害和最后一击标记。"""
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                boss_record = self._document_by_logical_id("server_stats", "doomsday_beast_status")
                if not boss_record:
                    raise ValueError("world boss is unavailable")
                boss_doc_id, boss = boss_record
                if not boss.get("is_active") or float(boss.get("spawn_time", 0)) != float(expected_spawn_time):
                    raise ValueError("world boss is unavailable")
                row = self.connection.execute(
                    "SELECT value FROM user_attributes WHERE user_id=? AND attribute_key='last_world_boss_attack_time'",
                    (user_id,),
                ).fetchone()
                last_attack = float(json.loads(row[0])) if row else 0.0
                if float(attack_time) - last_attack < float(cooldown):
                    raise ValueError("world boss attack cooldown")
                inventory = self.get_inventory(user_id)
                for item_name in consumed_items:
                    if item_name not in inventory:
                        raise ValueError("required boss item is missing")
                    inventory.remove(item_name)
                if list(consumed_items):
                    self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, item) for index, item in enumerate(inventory)],
                    )
                self.connection.execute(
                    "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                    "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value," 
                    "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                    (user_id, "last_world_boss_attack_time", self._encode(float(attack_time))),
                )
                before_hp = int(boss.get("current_hp", 0))
                boss["current_hp"] = max(0, before_hp - int(damage))
                participants = dict(boss.get("participants", {}))
                participant = dict(participants.get(user_id, {"damage": 0}))
                participant["name"] = user_name
                participant["damage"] = int(participant.get("damage", 0)) + int(damage)
                participants[user_id] = participant
                boss["participants"] = participants
                defeated = before_hp > 0 and boss["current_hp"] == 0
                if defeated:
                    boss["is_active"] = False
                    boss["final_blow_user_id"] = user_id
                    boss["rewards_prepared"] = False
                milestone = None
                max_hp = max(1, int(boss.get("max_hp", 1)))
                hp_percent = boss["current_hp"] / max_hp
                last_milestone = float(boss.get("last_announcement_hp_milestone", 1.0))
                for candidate in (0.75, 0.5, 0.25, 0.1):
                    if hp_percent <= candidate < last_milestone:
                        milestone = candidate
                        boss["last_announcement_hp_milestone"] = candidate
                        break
                self._write_document("server_stats", boss_doc_id, boss)
                self.connection.commit()
                return {"boss": boss, "defeated": defeated, "milestone": milestone}
            except Exception:
                self.connection.rollback()
                raise

    def expire_world_boss(self, expected_spawn_time: float) -> dict[str, Any] | None:
        """领取超时处理权，确保只有一个任务准备安慰奖励。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                record = self._document_by_logical_id("server_stats", "doomsday_beast_status")
                if not record:
                    self.connection.rollback()
                    return None
                doc_id, boss = record
                if (not boss.get("is_active") or
                        float(boss.get("spawn_time", 0)) != float(expected_spawn_time)):
                    self.connection.rollback()
                    return None
                boss["is_active"] = False
                boss["expired"] = True
                boss["rewards_prepared"] = False
                self._write_document("server_stats", doc_id, boss)
                self.connection.commit()
                return boss
            except Exception:
                self.connection.rollback()
                raise

    def merge_world_boss_rewards(
        self, rewards: Mapping[str, Any], expected_spawn_time: float | None = None,
        danger_level: int | None = None,
    ) -> bool:
        """在同一事务中追加奖励并标记首领结算结果。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                boss_record = None
                if expected_spawn_time is not None:
                    boss_record = self._document_by_logical_id(
                        "server_stats", "doomsday_beast_status"
                    )
                    if not boss_record:
                        self.connection.rollback()
                        return False
                    boss_doc_id, boss = boss_record
                    if (float(boss.get("spawn_time", 0)) != float(expected_spawn_time)
                            or boss.get("rewards_prepared", False)):
                        self.connection.rollback()
                        return False
                record = self._document_by_logical_id("server_stats", "world_boss_rewards_to_claim")
                if record:
                    doc_id, current = record
                else:
                    doc_id, current = self._next_document_id("server_stats"), {
                        "id": "world_boss_rewards_to_claim", "rewards": {}
                    }
                merged = dict(current.get("rewards", {}))
                for user_id, new_reward_value in dict(rewards.get("rewards", {})).items():
                    new_reward = copy.deepcopy(dict(new_reward_value))
                    old_reward = merged.get(str(user_id))
                    if old_reward and not old_reward.get("claimed", False):
                        new_reward["package"] = list(old_reward.get("package", [])) + list(new_reward.get("package", []))
                        summaries = [old_reward.get("summary_text", ""), new_reward.get("summary_text", "")]
                        new_reward["summary_text"] = "\n".join(value for value in summaries if value)
                    new_reward["claimed"] = False
                    merged[str(user_id)] = new_reward
                current.update({
                    "is_active": bool(merged),
                    "boss_name": rewards.get("boss_name", current.get("boss_name", "巨兽")),
                    "rewards": merged,
                })
                if record:
                    self._write_document("server_stats", doc_id, current)
                else:
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',?,?)",
                        (doc_id, self._encode(current)),
                    )
                if boss_record:
                    boss["rewards_prepared"] = True
                    self._write_document("server_stats", boss_doc_id, boss)
                if danger_level is not None:
                    danger_record = self._document_by_logical_id(
                        "server_stats", "rift_overflow_status"
                    )
                    if danger_record:
                        danger_doc_id, danger = danger_record
                        danger["danger_level"] = int(danger_level)
                        self._write_document("server_stats", danger_doc_id, danger)
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def claim_world_boss_reward(self, user_id: str) -> dict[str, Any]:
        """在同一事务中发放待领取的首领奖励并标记完成。"""
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                record = self._document_by_logical_id("server_stats", "world_boss_rewards_to_claim")
                if not record:
                    raise ValueError("no active boss rewards")
                doc_id, claim_data = record
                reward = dict(claim_data.get("rewards", {}).get(user_id) or {})
                if not reward:
                    raise LookupError("user has no boss reward")
                if reward.get("claimed"):
                    raise ValueError("boss reward already claimed")
                inventory = self.get_inventory(user_id)
                attrs = self.get_attributes(user_id)
                fragments = int(attrs.get("rift_fragments", 0))
                row = self.connection.execute(
                    "SELECT unlocked_titles FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    self.connection.execute("INSERT INTO users(id) VALUES (?)", (user_id,))
                    titles = []
                else:
                    try:
                        titles = json.loads(row[0] or "[]")
                    except (TypeError, ValueError):
                        titles = []
                for reward_type, name, quantity in reward.get("package", []):
                    quantity = int(quantity)
                    if reward_type == "item" and name == "裂隙碎片":
                        fragments += quantity
                    elif reward_type == "item":
                        inventory.extend([str(name)] * quantity)
                    elif reward_type == "title" and name not in titles:
                        titles.append(name)
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory)],
                )
                self.connection.execute(
                    "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                    "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value," 
                    "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                    (user_id, "rift_fragments", self._encode(fragments)),
                )
                self.connection.execute(
                    "UPDATE users SET unlocked_titles=? WHERE id=?", (self._encode(titles), user_id)
                )
                claim_data["rewards"][user_id]["claimed"] = True
                claim_data["is_active"] = any(
                    not value.get("claimed", False)
                    for value in claim_data.get("rewards", {}).values()
                )
                self._write_document("server_stats", doc_id, claim_data)
                self.connection.commit()
                return {"reward": reward, "boss_name": claim_data.get("boss_name", "巨兽")}
            except Exception:
                self.connection.rollback()
                raise

    def create_market_listing(
        self, user_id: str, item_name: str, quantity: int, listing_fee: int,
        vault_profit: int, listing: Mapping[str, Any],
    ) -> int:
        """在同一事务中托管物品、收取费用并创建上架记录。"""
        user_id, quantity, listing_fee = str(user_id), int(quantity), int(listing_fee)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None or int(row[0] or 0) < listing_fee:
                    raise ValueError("insufficient fish balance")
                inventory = self.get_inventory(user_id)
                if quantity <= 0 or inventory.count(item_name) < quantity:
                    raise ValueError("insufficient inventory")
                for _ in range(quantity):
                    inventory.remove(item_name)
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory)],
                )
                before, after = int(row[0] or 0), int(row[0] or 0) - listing_fee
                self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, user_id))
                if listing_fee:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (user_id, -listing_fee, after, "market_listing_fee", self._encode({"item": item_name, "quantity": quantity})),
                    )
                listing_id = self._next_document_id("marketplace")
                self.connection.execute(
                    "INSERT INTO document_records(table_name,doc_id,data) VALUES ('marketplace',?,?)",
                    (listing_id, self._encode(listing)),
                )
                if vault_profit:
                    self._adjust_vault_in_transaction(vault_profit, "市场摊位费", {"listing_id": listing_id})
                self.connection.commit()
                return listing_id
            except Exception:
                self.connection.rollback()
                raise

    def delist_market_listing(self, user_id: str, listing_id: int) -> dict[str, Any]:
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                listing = self._document_for_update("marketplace", listing_id)
                if not listing or listing.get("status") != "active":
                    raise ValueError("listing is not active")
                if str(listing.get("seller_id")) != str(user_id):
                    raise PermissionError("listing belongs to another seller")
                inventory = self.get_inventory(str(user_id))
                inventory.extend([listing["item_name"]] * int(listing.get("quantity", 1)))
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (str(user_id),))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(str(user_id), index, item) for index, item in enumerate(inventory)],
                )
                listing["status"] = "delisted"
                listing["bargain_info"] = None
                self._write_document("marketplace", listing_id, listing)
                self.connection.commit()
                return listing
            except Exception:
                self.connection.rollback()
                raise

    def purchase_market_listing(
        self, buyer_id: str, listing_id: int, tax_rate: float,
        *, seller_id: str | None = None, bargain: bool = False,
        unique_items: Iterable[str] = (),
    ) -> dict[str, Any]:
        """只结算一次有效上架，同时更新买卖双方和小金库。"""
        buyer_id = str(buyer_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                listing = self._document_for_update("marketplace", listing_id)
                if not listing or listing.get("status") != "active":
                    raise ValueError("listing is not active")
                actual_seller = str(listing.get("seller_id"))
                if seller_id is not None and actual_seller != str(seller_id):
                    raise PermissionError("listing belongs to another seller")
                if actual_seller == buyer_id:
                    raise ValueError("cannot buy own listing")
                bargain_info = listing.get("bargain_info")
                if bargain:
                    if not bargain_info or float(bargain_info.get("expires_at", 0)) <= time.time():
                        raise ValueError("bargain expired")
                    if str(bargain_info.get("buyer_id")) != buyer_id:
                        raise ValueError("bargain buyer mismatch")
                    unit_price = int(bargain_info["offer_price"])
                else:
                    if bargain_info and float(bargain_info.get("expires_at", 0)) > time.time():
                        raise ValueError("listing is bargaining")
                    unit_price = int(listing["price"])
                quantity = int(listing.get("quantity", 1))
                total_price = unit_price * quantity
                buyer = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (buyer_id,)
                ).fetchone()
                if buyer is None or int(buyer[0] or 0) < total_price:
                    raise ValueError("insufficient fish balance")
                buyer_inventory = self.get_inventory(buyer_id)
                item_name = str(listing["item_name"])
                if item_name in set(unique_items) and item_name in buyer_inventory:
                    raise ValueError("unique item already owned")
                seller = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (actual_seller,)
                ).fetchone()
                if seller is None:
                    self.connection.execute("INSERT INTO users(id) VALUES (?)", (actual_seller,))
                    seller_before = 0
                else:
                    seller_before = int(seller[0] or 0)
                tax = int(total_price * float(tax_rate))
                earnings = total_price - tax
                buyer_after = int(buyer[0] or 0) - total_price
                seller_after = seller_before + earnings
                self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (buyer_after, buyer_id))
                self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (seller_after, actual_seller))
                buyer_inventory.extend([item_name] * quantity)
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (buyer_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(buyer_id, index, item) for index, item in enumerate(buyer_inventory)],
                )
                metadata = self._encode({"listing_id": int(listing_id), "item": item_name, "quantity": quantity})
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'fish_count',?,?,?,?)",
                    (buyer_id, -total_price, buyer_after, "market_purchase", metadata),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'fish_count',?,?,?,?)",
                    (actual_seller, earnings, seller_after, "market_sale", metadata),
                )
                listing.update({"status": "sold", "buyer_id": buyer_id, "bargain_info": None})
                self._write_document("marketplace", listing_id, listing)
                piggy_profit = int(tax * 0.5)
                if piggy_profit:
                    self._adjust_vault_in_transaction(piggy_profit, "市场交易税", {"listing_id": int(listing_id)})
                self.connection.commit()
                return {
                    "item_name": item_name, "quantity": quantity, "total_price": total_price,
                    "tax": tax, "earnings": earnings, "seller_id": actual_seller,
                    "is_consignment": bool(listing.get("is_consignment")),
                }
            except Exception:
                self.connection.rollback()
                raise

    def npc_purchase_market_listing(
        self, listing_id: int, buyer_name: str, earnings: int
    ) -> bool:
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                listing = self._document_for_update("marketplace", listing_id)
                if not listing or listing.get("status") != "active":
                    self.connection.rollback()
                    return False
                seller_id = str(listing["seller_id"])
                row = self.connection.execute("SELECT fish_count FROM users WHERE id=?", (seller_id,)).fetchone()
                before = int(row[0] or 0) if row else 0
                if row is None:
                    self.connection.execute("INSERT INTO users(id) VALUES (?)", (seller_id,))
                after = before + int(earnings)
                self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, seller_id))
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'fish_count',?,?,?,?)",
                    (seller_id, int(earnings), after, "market_npc_purchase", self._encode({"listing_id": int(listing_id)})),
                )
                listing.update({"status": "npc_bought", "buyer_id": buyer_name, "bargain_info": None})
                self._write_document("marketplace", listing_id, listing)
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def settle_weekly_rewards(
        self, settlement_key: str, awards: Mapping[str, int]
    ) -> bool:
        """在同一事务中发放整批每周奖励，避免部分发放。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?", (settlement_key,)
                ).fetchone():
                    self.connection.rollback()
                    return False
                for user_id, amount in awards.items():
                    row = self.connection.execute(
                        "SELECT bank_savings FROM users WHERE id=?", (str(user_id),)
                    ).fetchone()
                    if row is None:
                        continue
                    try:
                        savings = json.loads(row[0] or "{}")
                    except (TypeError, ValueError):
                        savings = {}
                    before = int(savings.get("balance", 0))
                    after = before + int(amount)
                    savings["balance"] = after
                    self.connection.execute(
                        "UPDATE users SET bank_savings=? WHERE id=?", (self._encode(savings), str(user_id))
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'bank_balance',?,?,?,?)",
                        (str(user_id), int(amount), after, "weekly_leaderboard_reward", self._encode({"settlement_key": settlement_key})),
                    )
                self.connection.execute(
                    "INSERT INTO economy_settlements(settlement_key,settlement_type,details) VALUES (?,?,?)",
                    (settlement_key, "weekly_leaderboard", self._encode({"awards": dict(awards)})),
                )
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def prepare_weekly_stats(self, period_key: str) -> bool:
        """只生成一次每周收益快照，重试不覆盖已有数据。"""
        settlement_key = f"weekly_stats_prepare:{period_key}"
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (settlement_key,),
                ).fetchone():
                    self.connection.rollback()
                    return False
                user_count = 0
                for user_id, current_fish in self.connection.execute(
                    "SELECT id,fish_count FROM users"
                ).fetchall():
                    user_id = str(user_id)
                    attrs = self.get_attributes(user_id)
                    last_week = int(attrs.get("last_week_fish_count", 0))
                    current_fish = int(current_fish or 0)
                    net_change = current_fish - last_week
                    gain = net_change if net_change > 0 else 0
                    loss = abs(net_change) if net_change <= 0 else 0
                    self.connection.execute(
                        "UPDATE users SET weekly_fish_gain=?,weekly_fish_loss=? WHERE id=?",
                        (gain, loss, user_id),
                    )
                    self._set_attribute_in_transaction(
                        user_id, "last_week_fish_count", current_fish
                    )
                    user_count += 1
                self.connection.execute(
                    "INSERT INTO economy_settlements(settlement_key,settlement_type,details) "
                    "VALUES (?,?,?)",
                    (settlement_key, "weekly_stats_prepare",
                     self._encode({"period": period_key, "users": user_count})),
                )
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def finalize_weekly_stats(self, period_key: str) -> bool:
        """周报生成后只重置一次每周计数。"""
        settlement_key = f"weekly_stats_finalize:{period_key}"
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (settlement_key,),
                ).fetchone():
                    self.connection.rollback()
                    return False
                reset_values = {
                    "weekly_lottery_gain": 0, "weekly_lottery_loss": 0,
                    "weekly_duel_wins": 0, "weekly_race_wins": 0,
                }
                user_ids = [
                    str(row[0]) for row in self.connection.execute("SELECT id FROM users")
                ]
                for user_id in user_ids:
                    for key, value in reset_values.items():
                        self._set_attribute_in_transaction(user_id, key, value)
                self.connection.execute(
                    "INSERT INTO economy_settlements(settlement_key,settlement_type,details) "
                    "VALUES (?,?,?)",
                    (settlement_key, "weekly_stats_finalize",
                     self._encode({"period": period_key, "users": len(user_ids)})),
                )
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def purchase_rift_shop_item(
        self, user_id: str, item_name: str, quantity: int, today: str, *,
        limit_id: str | None, limit_amount: int | None,
        unit_price: int, tiered_pricing: Iterable[Iterable[int]] | None,
        result_type: str, stamina_per_item: int = 0, stamina_cap: int = 0,
    ) -> dict[str, Any]:
        """在同一事务中检查裂隙商店限额、扣除碎片并发放商品。"""
        user_id, item_name = str(user_id), str(item_name)
        quantity, unit_price = int(quantity), int(unit_price)
        if quantity <= 0 or unit_price < 0 or result_type not in {"item", "stamina"}:
            raise ValueError("invalid rift shop purchase")

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")

                attributes = self.get_attributes(user_id)
                fragments = int(attributes.get("rift_fragments", 0))
                daily_purchases = copy.deepcopy(attributes.get("daily_shop_purchases", {}))
                purchased_today = 0
                if limit_id and limit_amount is not None:
                    record = daily_purchases.get(str(limit_id), {})
                    if record.get("date") == str(today):
                        purchased_today = int(record.get("amount", 0))
                    if purchased_today + quantity > int(limit_amount):
                        raise ValueError("daily purchase limit exceeded")

                total_cost = 0
                remaining = quantity
                current_quantity = purchased_today
                tiers = list(tiered_pricing or ())
                for raw_tier in tiers:
                    tier_limit, tier_price = int(raw_tier[0]), int(raw_tier[1])
                    if tier_limit < 0 or tier_price < 0:
                        raise ValueError("invalid tiered price")
                    if current_quantity < tier_limit:
                        count = min(tier_limit - current_quantity, remaining)
                        total_cost += count * tier_price
                        current_quantity += count
                        remaining -= count
                    if remaining == 0:
                        break
                if remaining:
                    total_cost += remaining * unit_price

                if fragments < total_cost:
                    raise ValueError("insufficient rift fragments")
                fragments_after = fragments - total_cost
                self._set_attribute_in_transaction(user_id, "rift_fragments", fragments_after)

                if limit_id and limit_amount is not None:
                    daily_purchases[str(limit_id)] = {
                        "date": str(today), "amount": purchased_today + quantity,
                    }
                    self._set_attribute_in_transaction(
                        user_id, "daily_shop_purchases", daily_purchases
                    )

                restored = 0
                if result_type == "item":
                    inventory = self.get_inventory(user_id)
                    inventory.extend([item_name] * quantity)
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, value) for index, value in enumerate(inventory)],
                    )
                else:
                    before_stamina = int(attributes.get("current_stamina", 0))
                    stamina_after = min(
                        int(stamina_cap), before_stamina + int(stamina_per_item) * quantity
                    )
                    restored = max(0, stamina_after - before_stamina)
                    self._set_attribute_in_transaction(
                        user_id, "current_stamina", stamina_after
                    )

                if total_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'rift_fragments',?,?,?,?)",
                        (user_id, -total_cost, fragments_after, "rift_shop_purchase",
                         self._encode({"item_name": item_name, "quantity": quantity})),
                    )
                self.connection.commit()
                return {
                    "item_name": item_name, "quantity": quantity,
                    "total_cost": total_cost, "fragments_after": fragments_after,
                    "purchased_today": purchased_today + quantity,
                    "stamina_restored": restored,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_rift_purification(
        self, user_id: str, *, expected_monster_id: str, expected_spawn_time: float,
        now: float,
        cooldown_seconds: int, outcome: str,
        base_inventory: Iterable[str], final_inventory: Iterable[str],
        first_reward_candidates: Mapping[str, int] | None = None,
        bestiary_monster_ids: Iterable[str] | None = None,
        bestiary_rewards: Mapping[str, int] | None = None,
        bestiary_milestone_rewards: Mapping[int, int] | None = None,
        bestiary_milestone_titles: Mapping[int, Any] | None = None,
        fish_loss: int = 0, favor_loss: int = 0, vault_loss_cap: int = 0,
        loss_runtime_updates: Mapping[str, Any] | None = None,
        loss_player_updates: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """统一结算净化的玩家状态、首次奖励、运行状态和小金库。"""
        user_id, expected_monster_id = str(user_id), str(expected_monster_id)
        expected_spawn_time = float(expected_spawn_time)
        now, cooldown_seconds = float(now), int(cooldown_seconds)
        fish_loss, favor_loss = int(fish_loss), int(favor_loss)
        vault_loss_cap = int(vault_loss_cap)
        if outcome not in {"win", "loss"}:
            raise ValueError("invalid purification outcome")
        if min(cooldown_seconds, fish_loss, favor_loss, vault_loss_cap) < 0:
            raise ValueError("purification values cannot be negative")
        base_inventory, final_inventory = list(base_inventory), list(final_inventory)

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                player = self.connection.execute(
                    "SELECT fish_count,favorability FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if player is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                last_purify = float(attributes.get("last_purify_time", 0) or 0)
                if now - last_purify < cooldown_seconds:
                    raise ValueError("purification cooldown is active")
                current_inventory = self.get_inventory(user_id)
                if current_inventory != base_inventory:
                    raise ValueError("purification inventory changed")

                runtime_row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                runtime = json.loads(runtime_row[0] or "{}") if runtime_row else {}
                active_rift = runtime.get("active_rift")
                if (
                    not isinstance(active_rift, dict)
                    or str(active_rift.get("monster_id")) != expected_monster_id
                    or float(active_rift.get("spawn_time", -1)) != expected_spawn_time
                ):
                    raise ValueError("active rift changed")

                claimed: list[str] = []
                bonus_fish = 0
                candidates = {
                    str(flag): int(reward)
                    for flag, reward in dict(first_reward_candidates or {}).items()
                    if int(reward) >= 0
                }
                if candidates:
                    record = self._document_by_logical_id("server_stats", "global_flags")
                    if record:
                        flags_doc_id, flags = record
                    else:
                        flags_doc_id = self._next_document_id("server_stats")
                        flags = {"id": "global_flags"}
                        self.connection.execute(
                            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',?,?)",
                            (flags_doc_id, self._encode(flags)),
                        )
                    for flag, reward in candidates.items():
                        if flags.get(flag, False):
                            continue
                        flags[flag] = True
                        claimed.append(flag)
                        bonus_fish += reward
                    self._write_document("server_stats", flags_doc_id, flags)

                global_bonus_fish = bonus_fish
                bestiary_first_rewards: list[str] = []
                bestiary_bonus_fish = 0
                bestiary_victory_counts: dict[str, int] = {}
                bestiary_claimed_milestones: list[int] = []
                bestiary_bonus_fragments = 0
                bestiary_unlocked_titles: list[str] = []
                bestiary_unique_species = 0
                if outcome == "win":
                    (
                        bestiary_first_rewards,
                        bestiary_bonus_fish,
                        bestiary_victory_counts,
                        bestiary_claimed_milestones,
                        bestiary_bonus_fragments,
                        bestiary_unlocked_titles,
                        bestiary_unique_species,
                    ) = self._record_rift_bestiary_victories_in_transaction(
                        user_id,
                        attributes,
                        bestiary_monster_ids,
                        bestiary_rewards,
                        bestiary_milestone_rewards,
                        bestiary_milestone_titles,
                    )
                bonus_fish += bestiary_bonus_fish

                fish_before = int(player[0] or 0)
                favor_before = int(player[1] or 0)
                actual_fish_loss = min(fish_before, fish_loss) if outcome == "loss" else 0
                fish_after = fish_before + bonus_fish - actual_fish_loss
                favor_after = favor_before - (favor_loss if outcome == "loss" else 0)
                self.connection.execute(
                    "UPDATE users SET fish_count=?,favorability=? WHERE id=?",
                    (fish_after, favor_after, user_id),
                )
                fragments_before = int(attributes.get("rift_fragments", 0))
                fragments_after = fragments_before + bestiary_bonus_fragments
                if bestiary_bonus_fragments:
                    self._set_attribute_in_transaction(
                        user_id, "rift_fragments", fragments_after
                    )
                self._set_attribute_in_transaction(user_id, "last_purify_time", now)
                if outcome == "loss":
                    for key, value in dict(loss_player_updates or {}).items():
                        self._set_attribute_in_transaction(
                            user_id, str(key), copy.deepcopy(value)
                        )
                discovered_items = list(dict.fromkeys(
                    str(value)
                    for value in attributes.get("rift_discovered_items", [])
                    if str(value)
                ))
                for item_name in (Counter(final_inventory) - Counter(base_inventory)):
                    if str(item_name) not in discovered_items:
                        discovered_items.append(str(item_name))
                self._set_attribute_in_transaction(
                    user_id, "rift_discovered_items", discovered_items
                )

                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(final_inventory)],
                )

                before_counts, after_counts = Counter(base_inventory), Counter(final_inventory)
                for item_name, delta in (after_counts - before_counts).items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?, 'rift_purification')",
                        (user_id, f"inventory:{item_name}", delta, after_counts[item_name]),
                    )
                for item_name, delta in (before_counts - after_counts).items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?, 'rift_purification')",
                        (user_id, f"inventory:{item_name}", -delta, after_counts[item_name]),
                    )
                if fish_after != fish_before:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (user_id, fish_after - fish_before, fish_after, "rift_purification",
                         self._encode({
                             "claimed_first_rewards": claimed,
                             "global_bonus_fish": global_bonus_fish,
                             "bestiary_first_rewards": bestiary_first_rewards,
                             "bestiary_bonus_fish": bestiary_bonus_fish,
                             "outcome": outcome,
                         })),
                    )
                if bestiary_bonus_fragments:
                    self.connection.execute(
                        "INSERT INTO asset_ledger("
                        "user_id,asset_type,delta,balance_after,reason,metadata"
                        ") VALUES (?,'rift_fragments',?,?,?,?)",
                        (
                            user_id,
                            bestiary_bonus_fragments,
                            fragments_after,
                            "rift_bestiary_milestone",
                            self._encode({
                                "milestones": bestiary_claimed_milestones,
                                "unique_species": bestiary_unique_species,
                            }),
                        ),
                    )

                actual_vault_loss = 0
                if outcome == "loss" and vault_loss_cap:
                    vault_row = self.connection.execute(
                        "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
                    ).fetchone()
                    vault = json.loads(vault_row[0] or "{}") if vault_row else {}
                    actual_vault_loss = min(
                        max(0, int(vault.get("niannian_piggy_bank", 0))), vault_loss_cap
                    )
                    if actual_vault_loss:
                        self._adjust_vault_in_transaction(
                            -actual_vault_loss, "裂隙怪物掠夺", {"user_id": user_id}
                        )

                runtime.pop("active_rift", None)
                if outcome == "loss":
                    updates = copy.deepcopy(dict(loss_runtime_updates or {}))
                    if "current_mood" in updates:
                        lock_until = float(runtime.get("mood_lock_until", 0) or 0)
                        lock_value = str(runtime.get("mood_lock_value", "") or "")
                        if lock_until > now and lock_value and updates["current_mood"] != lock_value:
                            updates.pop("current_mood", None)
                    runtime.update(updates)
                self.connection.execute(
                    "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                    "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                    (self._encode(runtime),),
                )
                self.connection.commit()
                return {
                    "claimed_first_rewards": claimed, "bonus_fish": bonus_fish,
                    "bestiary_first_rewards": bestiary_first_rewards,
                    "bestiary_bonus_fish": bestiary_bonus_fish,
                    "bestiary_victory_counts": bestiary_victory_counts,
                    "bestiary_claimed_milestones": bestiary_claimed_milestones,
                    "bestiary_bonus_fragments": bestiary_bonus_fragments,
                    "bestiary_unlocked_titles": bestiary_unlocked_titles,
                    "bestiary_unique_species": bestiary_unique_species,
                    "rift_fragments": fragments_after,
                    "actual_fish_loss": actual_fish_loss,
                    "actual_vault_loss": actual_vault_loss,
                    "fish_count": fish_after, "favorability": favor_after,
                    "runtime": runtime,
                }
            except Exception:
                self.connection.rollback()
                raise

    def _record_rift_bestiary_victories_in_transaction(
        self,
        user_id: str,
        attributes: Mapping[str, Any],
        monster_ids: Iterable[str] | None,
        rewards: Mapping[str, int] | None,
        milestone_rewards: Mapping[int, int] | None = None,
        milestone_titles: Mapping[int, Any] | None = None,
    ) -> tuple[
        list[str], int, dict[str, int], list[int], int, list[str], int
    ]:
        """在调用方事务中记录当前版本的胜利和首次奖励。"""
        reward_map = {
            str(monster_id): max(0, int(reward))
            for monster_id, reward in dict(rewards or {}).items()
        }
        def safe_nonnegative_int(value: Any) -> int:
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                return 0

        milestone_reward_map = {
            int(milestone): max(0, int(reward))
            for milestone, reward in dict(milestone_rewards or {}).items()
            if int(milestone) > 0
        }
        milestone_title_map = {
            int(milestone): copy.deepcopy(title_data)
            for milestone, title_data in dict(milestone_titles or {}).items()
            if int(milestone) > 0
        }
        victories = copy.deepcopy(dict(
            attributes.get("rift_bestiary_victories", {})
        ))
        unique_before = sum(
            1
            for monster_id, count in victories.items()
            if monster_id in reward_map
            and safe_nonnegative_int(count) > 0
        )
        ordered_ids = list(dict.fromkeys(
            str(monster_id).strip()
            for monster_id in (monster_ids or [])
            if str(monster_id).strip() in reward_map
        ))
        if not ordered_ids:
            return [], 0, {}, [], 0, [], unique_before
        rewarded = list(dict.fromkeys(
            str(monster_id)
            for monster_id in attributes.get(
                "rift_bestiary_rewarded_monsters", []
            ) or []
            if str(monster_id)
        ))
        rewarded_set = set(rewarded)
        claimed: list[str] = []
        bonus_fish = 0
        updated_counts: dict[str, int] = {}

        for monster_id in ordered_ids:
            try:
                previous = max(0, int(victories.get(monster_id, 0)))
            except (TypeError, ValueError):
                previous = 0
            current = previous + 1
            victories[monster_id] = current
            updated_counts[monster_id] = current
            if monster_id not in rewarded_set and monster_id in reward_map:
                rewarded.append(monster_id)
                rewarded_set.add(monster_id)
                claimed.append(monster_id)
                bonus_fish += reward_map[monster_id]

        unique_after = sum(
            1
            for monster_id, count in victories.items()
            if monster_id in reward_map
            and safe_nonnegative_int(count) > 0
        )
        claimed_milestones = list(dict.fromkeys(
            safe_nonnegative_int(value)
            for value in attributes.get(
                "rift_bestiary_claimed_milestones", []
            ) or []
            if safe_nonnegative_int(value) > 0
        ))
        claimed_milestone_set = set(claimed_milestones)
        new_milestones = [
            milestone
            for milestone in sorted(milestone_reward_map)
            if unique_before < milestone <= unique_after
            and milestone not in claimed_milestone_set
        ]
        bonus_fragments = sum(
            milestone_reward_map[milestone] for milestone in new_milestones
        )
        claimed_milestones.extend(new_milestones)

        unlocked_title_names: list[str] = []
        if new_milestones:
            title_row = self.connection.execute(
                "SELECT unlocked_titles FROM users WHERE id=?", (user_id,)
            ).fetchone()
            try:
                unlocked_titles = json.loads(title_row[0] or "[]") if title_row else []
            except (TypeError, ValueError, json.JSONDecodeError):
                unlocked_titles = []
            if not isinstance(unlocked_titles, list):
                unlocked_titles = []
            unlocked_titles = list(dict.fromkeys(
                str(title) for title in unlocked_titles if str(title)
            ))
            for milestone in new_milestones:
                title_data = milestone_title_map.get(milestone)
                title_name = (
                    str(title_data.get("title", "")).strip()
                    if isinstance(title_data, Mapping)
                    else str(title_data or "").strip()
                )
                if not title_name or title_name in unlocked_titles:
                    continue
                unlocked_titles.append(title_name)
                unlocked_title_names.append(title_name)
                self.connection.execute(
                    "INSERT INTO asset_ledger("
                    "user_id,asset_type,delta,balance_after,reason,metadata"
                    ") VALUES (?,?,?,?,?,?)",
                    (
                        user_id,
                        f"title:{title_name}",
                        1,
                        1,
                        "rift_bestiary_milestone",
                        self._encode({"milestone": milestone}),
                    ),
                )
            if unlocked_title_names:
                self.connection.execute(
                    "UPDATE users SET unlocked_titles=? WHERE id=?",
                    (self._encode(unlocked_titles), user_id),
                )

        self._set_attribute_in_transaction(
            user_id, "rift_bestiary_victories", victories
        )
        self._set_attribute_in_transaction(
            user_id, "rift_bestiary_rewarded_monsters", rewarded
        )
        self._set_attribute_in_transaction(
            user_id, "rift_bestiary_claimed_milestones", claimed_milestones
        )
        return (
            claimed,
            bonus_fish,
            updated_counts,
            new_milestones,
            bonus_fragments,
            unlocked_title_names,
            unique_after,
        )

    def record_rift_bestiary_victory(
        self,
        user_id: str,
        *,
        monster_ids: Iterable[str],
        rewards: Mapping[str, int],
        event_key: str,
        milestone_rewards: Mapping[int, int] | None = None,
        milestone_titles: Mapping[int, Any] | None = None,
    ) -> dict[str, Any]:
        """在同一事务中结算非战斗胜利的图鉴进度。"""
        user_id = str(user_id)
        event_key = str(event_key).strip()
        if not event_key:
            raise ValueError("bestiary event key is required")
        settlement_key = f"rift_bestiary:{user_id}:{event_key}"

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (settlement_key,),
                ).fetchone():
                    self.connection.rollback()
                    return {
                        "already_recorded": True,
                        "bestiary_first_rewards": [],
                        "bestiary_bonus_fish": 0,
                        "bestiary_victory_counts": {},
                        "bestiary_claimed_milestones": [],
                        "bestiary_bonus_fragments": 0,
                        "bestiary_unlocked_titles": [],
                    }
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                (
                    claimed,
                    bonus_fish,
                    victory_counts,
                    claimed_milestones,
                    bonus_fragments,
                    unlocked_titles,
                    unique_species,
                ) = (
                    self._record_rift_bestiary_victories_in_transaction(
                        user_id,
                        attributes,
                        monster_ids,
                        rewards,
                        milestone_rewards,
                        milestone_titles,
                    )
                )
                fish_before = int(row[0] or 0)
                fish_after = fish_before + bonus_fish
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?",
                    (fish_after, user_id),
                )
                fragments_before = int(attributes.get("rift_fragments", 0))
                fragments_after = fragments_before + bonus_fragments
                if bonus_fragments:
                    self._set_attribute_in_transaction(
                        user_id, "rift_fragments", fragments_after
                    )
                if bonus_fish:
                    self.connection.execute(
                        "INSERT INTO asset_ledger("
                        "user_id,asset_type,delta,balance_after,reason,metadata"
                        ") VALUES (?,'fish_count',?,?,?,?)",
                        (
                            user_id,
                            bonus_fish,
                            fish_after,
                            "rift_bestiary_first_reward",
                            self._encode({"monster_ids": claimed}),
                        ),
                    )
                if bonus_fragments:
                    self.connection.execute(
                        "INSERT INTO asset_ledger("
                        "user_id,asset_type,delta,balance_after,reason,metadata"
                        ") VALUES (?,'rift_fragments',?,?,?,?)",
                        (
                            user_id,
                            bonus_fragments,
                            fragments_after,
                            "rift_bestiary_milestone",
                            self._encode({
                                "milestones": claimed_milestones,
                                "unique_species": unique_species,
                            }),
                        ),
                    )
                details = {
                    "user_id": user_id,
                    "monster_ids": list(victory_counts),
                    "bestiary_first_rewards": claimed,
                    "bestiary_bonus_fish": bonus_fish,
                    "bestiary_victory_counts": victory_counts,
                    "bestiary_claimed_milestones": claimed_milestones,
                    "bestiary_bonus_fragments": bonus_fragments,
                    "bestiary_unlocked_titles": unlocked_titles,
                    "bestiary_unique_species": unique_species,
                    "fish_count": fish_after,
                    "rift_fragments": fragments_after,
                }
                self.connection.execute(
                    "INSERT INTO economy_settlements("
                    "settlement_key,settlement_type,details"
                    ") VALUES (?, 'rift_bestiary_victory', ?)",
                    (settlement_key, self._encode(details)),
                )
                self.connection.commit()
                return {"already_recorded": False, **details}
            except Exception:
                self.connection.rollback()
                raise

    def settle_rift_timeout(
        self, *, expected_spawn_time: float, now: float, vault_loss_cap: int,
        runtime_updates: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """关闭过期裂隙，只结算一次世界和小金库损失。"""
        expected_spawn_time, now = float(expected_spawn_time), float(now)
        vault_loss_cap = int(vault_loss_cap)
        if vault_loss_cap < 0:
            raise ValueError("vault loss cannot be negative")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                runtime = json.loads(row[0] or "{}") if row else {}
                active_rift = runtime.get("active_rift")
                if (not isinstance(active_rift, dict) or
                        float(active_rift.get("spawn_time", -1)) != expected_spawn_time):
                    self.connection.rollback()
                    return None

                actual_vault_loss = 0
                if vault_loss_cap:
                    vault_row = self.connection.execute(
                        "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
                    ).fetchone()
                    vault = json.loads(vault_row[0] or "{}") if vault_row else {}
                    actual_vault_loss = min(
                        max(0, int(vault.get("niannian_piggy_bank", 0))), vault_loss_cap
                    )
                    if actual_vault_loss:
                        self._adjust_vault_in_transaction(
                            -actual_vault_loss, "裂隙怪物掠夺",
                            {"spawn_time": expected_spawn_time},
                        )

                runtime.pop("active_rift", None)
                updates = copy.deepcopy(dict(runtime_updates))
                if "current_mood" in updates:
                    lock_until = float(runtime.get("mood_lock_until", 0) or 0)
                    lock_value = str(runtime.get("mood_lock_value", "") or "")
                    if lock_until > now and lock_value and updates["current_mood"] != lock_value:
                        updates.pop("current_mood", None)
                runtime.update(updates)
                self.connection.execute(
                    "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                    "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                    (self._encode(runtime),),
                )
                self.connection.commit()
                return {"actual_vault_loss": actual_vault_loss, "runtime": runtime}
            except Exception:
                self.connection.rollback()
                raise

    def refresh_rift_stamina(
        self, user_id: str, *, today: str, daily_stamina: int,
        daily_rift_health: int = 150, injury_today: str | None = None,
    ) -> dict[str, Any]:
        """按传入的游戏日期重置每日体力、旧生命值和伤势。"""
        user_id, today = str(user_id), str(today)
        injury_today = str(injury_today or today)
        daily_stamina = max(0, int(daily_stamina))
        daily_rift_health = max(1, int(daily_rift_health))
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                reset = str(attributes.get("last_stamina_reset_date", "")) != today
                if reset:
                    self._set_attribute_in_transaction(
                        user_id, "current_stamina", daily_stamina
                    )
                    self._set_attribute_in_transaction(
                        user_id, "last_stamina_reset_date", today
                    )
                    current = daily_stamina
                else:
                    current = int(attributes.get("current_stamina", daily_stamina))
                health_reset = (
                    str(attributes.get("last_rift_health_reset_date", "")) != today
                )
                if health_reset:
                    self._set_attribute_in_transaction(
                        user_id, "rift_health", daily_rift_health
                    )
                    self._set_attribute_in_transaction(
                        user_id, "max_rift_health", daily_rift_health
                    )
                    self._set_attribute_in_transaction(
                        user_id, "last_rift_health_reset_date", today
                    )
                    rift_health = daily_rift_health
                else:
                    rift_health = max(
                        0,
                        min(
                            daily_rift_health,
                            int(attributes.get("rift_health", daily_rift_health)),
                        ),
                    )
                injury_reset = (
                    str(attributes.get("last_rift_injury_reset_date", ""))
                    != injury_today
                )
                if injury_reset:
                    self._set_attribute_in_transaction(user_id, "rift_injury", 0)
                    self._set_attribute_in_transaction(
                        user_id, "last_rift_injury_reset_date", injury_today
                    )
                    rift_injury = 0
                else:
                    rift_injury = max(
                        0, min(100, int(attributes.get("rift_injury", 0)))
                    )
                self.connection.commit()
                return {
                    "current_stamina": current,
                    "rift_health": rift_health,
                    "rift_injury": rift_injury,
                    "reset": reset,
                    "health_reset": health_reset,
                    "injury_reset": injury_reset,
                }
            except Exception:
                self.connection.rollback()
                raise

    def apply_rift_relaunch_v1(self, *, operational_date: str) -> dict[str, Any]:
        """重置重新开放的裂隙进度，保留资产和研究记录；同一迁移只执行一次。"""
        operational_date = str(operational_date)
        if not operational_date:
            raise ValueError("invalid rift relaunch date")
        migration_id = "rift_relaunch_v1"
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                existing = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id=?", (migration_id,)
                ).fetchone()
                if existing is not None:
                    self.connection.commit()
                    return {"applied": False, "players_reset": 0}

                user_rows = self.connection.execute(
                    "SELECT id FROM users ORDER BY id"
                ).fetchall()
                reset_count = 0
                for (user_id,) in user_rows:
                    user_id = str(user_id)
                    attributes = self.get_attributes(user_id)
                    old_floor_discoveries = copy.deepcopy(
                        dict(attributes.get("rift_floor_discoveries", {}))
                    )
                    if "rift_legacy_progress_v1" not in attributes:
                        self._set_attribute_in_transaction(
                            user_id,
                            "rift_legacy_progress_v1",
                            {
                                "rift_floor": int(attributes.get("rift_floor", 0)),
                                "rift_floor_discoveries": old_floor_discoveries,
                                "rift_health": int(attributes.get("rift_health", 150)),
                            },
                        )
                    known_items = list(dict.fromkeys(
                        str(value)
                        for value in attributes.get("rift_discovered_items", [])
                        if str(value)
                    ))
                    known_monsters = list(dict.fromkeys(
                        str(value)
                        for value in attributes.get("rift_encountered_monsters", [])
                        if str(value)
                    ))
                    for record in old_floor_discoveries.values():
                        if not isinstance(record, dict):
                            continue
                        for item_name in record.get("items", []):
                            if str(item_name) and str(item_name) not in known_items:
                                known_items.append(str(item_name))
                        for monster_id in record.get("monsters", []):
                            if str(monster_id) and str(monster_id) not in known_monsters:
                                known_monsters.append(str(monster_id))
                    self._set_attribute_in_transaction(
                        user_id, "rift_discovered_items", known_items
                    )
                    self._set_attribute_in_transaction(
                        user_id, "rift_encountered_monsters", known_monsters
                    )
                    self._set_attribute_in_transaction(user_id, "rift_floor", 0)
                    self._set_attribute_in_transaction(
                        user_id, "rift_floor_discoveries", {}
                    )
                    self._set_attribute_in_transaction(
                        user_id, "rift_tutorial_version", 0
                    )
                    self._set_attribute_in_transaction(user_id, "rift_injury", 0)
                    self._set_attribute_in_transaction(
                        user_id, "last_rift_injury_reset_date", operational_date
                    )
                    self._set_attribute_in_transaction(user_id, "rift_health", 150)
                    self._set_attribute_in_transaction(
                        user_id, "max_rift_health", 150
                    )
                    reset_count += 1

                self.connection.execute(
                    "INSERT INTO server_stats(id,data) VALUES (?,?)",
                    (
                        migration_id,
                        self._encode({
                            "id": migration_id,
                            "operational_date": operational_date,
                            "players_reset": reset_count,
                        }),
                    ),
                )
                self.connection.commit()
                return {"applied": True, "players_reset": reset_count}
            except Exception:
                self.connection.rollback()
                raise

    def claim_daily_rift_prospect(
        self, user_id: str, *, prospect_date: str, floor: int,
    ) -> dict[str, Any]:
        """为当天已到达的一个楼层预留一次透镜观测。"""
        user_id, prospect_date, floor = str(user_id), str(prospect_date), int(floor)
        if not prospect_date or floor <= 0:
            raise ValueError("invalid rift prospect request")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                inventory = self.get_inventory(user_id)
                if "裂隙透视镜" not in inventory:
                    raise ValueError("rift lens is missing")
                attributes = self.get_attributes(user_id)
                if floor > int(attributes.get("rift_floor", 0)):
                    raise ValueError("rift prospect floor is not reached")
                if (
                    str(attributes.get("last_rift_prospect_date", ""))
                    == prospect_date
                ):
                    raise ValueError("rift prospect already used today")
                self._set_attribute_in_transaction(
                    user_id, "last_rift_prospect_date", prospect_date
                )
                self._set_attribute_in_transaction(
                    user_id, "last_rift_prospect_floor", floor
                )
                self.connection.commit()
                return {"prospect_date": prospect_date, "floor": floor}
            except Exception:
                self.connection.rollback()
                raise

    def refund_daily_rift_prospect(
        self, user_id: str, *, prospect_date: str, floor: int,
    ) -> bool:
        """只有报告发送失败时才退还预留观测次数。"""
        user_id, prospect_date, floor = str(user_id), str(prospect_date), int(floor)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                if (
                    str(attributes.get("last_rift_prospect_date", ""))
                    != prospect_date
                    or int(attributes.get("last_rift_prospect_floor", 0)) != floor
                ):
                    self.connection.rollback()
                    return False
                self._set_attribute_in_transaction(
                    user_id, "last_rift_prospect_date", ""
                )
                self._set_attribute_in_transaction(
                    user_id, "last_rift_prospect_floor", 0
                )
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def record_rift_prospect_success(
        self, user_id: str, *, floor: int,
    ) -> dict[str, Any]:
        """记录实际送达透镜报告的不同楼层。"""
        user_id, floor = str(user_id), int(floor)
        if floor <= 0:
            raise ValueError("invalid rift prospect floor")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                floors = sorted({
                    int(value)
                    for value in attributes.get(
                        "rift_prospect_observed_floors", []
                    )
                    if int(value) > 0
                } | {floor})
                self._set_attribute_in_transaction(
                    user_id, "rift_prospect_observed_floors", floors
                )
                self.connection.commit()
                return {"floors": floors, "distinct_count": len(floors)}
            except Exception:
                self.connection.rollback()
                raise

    def discover_home_furniture_recipe(
        self, user_id: str, *, recipe_name: str,
    ) -> dict[str, Any]:
        """保存跨系统家具配方，不重复添加。"""
        user_id, recipe_name = str(user_id), str(recipe_name).strip()
        if not recipe_name:
            raise ValueError("invalid home furniture recipe")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                recipes = list(dict.fromkeys(
                    str(value)
                    for value in attributes.get(
                        "home_furniture_recipes", []
                    )
                    if str(value)
                ))
                discovered = recipe_name not in recipes
                if discovered:
                    recipes.append(recipe_name)
                    self._set_attribute_in_transaction(
                        user_id, "home_furniture_recipes", recipes
                    )
                self.connection.commit()
                return {
                    "recipe_name": recipe_name,
                    "discovered": discovered,
                    "recipes": recipes,
                }
            except Exception:
                self.connection.rollback()
                raise

    def get_rift_discovery_snapshot(self, user_id: str) -> dict[str, Any]:
        """读取玩家实际遇到过或曾经持有的内容。"""
        user_id = str(user_id)
        with self._lock:
            attributes = self.get_attributes(user_id)
            known_items = set(self.get_inventory(user_id))
            known_items.update(
                str(item)
                for item in attributes.get("rift_discovered_items", [])
                if str(item)
            )
            rows = self.connection.execute(
                "SELECT DISTINCT substr(asset_type, 11) FROM asset_ledger "
                "WHERE user_id=? AND delta>0 AND asset_type LIKE 'inventory:%'",
                (user_id,),
            ).fetchall()
            known_items.update(
                str(row[0]) for row in rows if row and str(row[0] or "")
            )
            floor_discoveries = copy.deepcopy(dict(
                attributes.get("rift_floor_discoveries", {})
            ))
            for record in floor_discoveries.values():
                if isinstance(record, dict):
                    known_items.update(
                        str(item) for item in record.get("items", []) if str(item)
                    )
            return {
                "items": sorted(known_items),
                "monsters": list(dict.fromkeys(
                    str(monster)
                    for monster in attributes.get(
                        "rift_encountered_monsters", []
                    )
                    if str(monster)
                )),
                "floors": floor_discoveries,
            }

    def record_rift_monster_encounter(
        self, user_id: str, *, monster_id: str, floor: int | None = None,
        consume_lens_charge: bool = False,
    ) -> dict[str, Any]:
        """记录遇到的怪物，并按需消耗下一场战斗的透镜充能。"""
        user_id, monster_id = str(user_id), str(monster_id)
        if not monster_id:
            raise ValueError("invalid rift monster encounter")
        floor_value = int(floor) if floor is not None else None
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                monsters = list(dict.fromkeys(
                    str(value)
                    for value in attributes.get(
                        "rift_encountered_monsters", []
                    )
                    if str(value)
                ))
                if monster_id not in monsters:
                    monsters.append(monster_id)
                self._set_attribute_in_transaction(
                    user_id, "rift_encountered_monsters", monsters
                )

                floor_discoveries = copy.deepcopy(dict(
                    attributes.get("rift_floor_discoveries", {})
                ))
                if floor_value is not None and floor_value > 0:
                    floor_record = copy.deepcopy(dict(
                        floor_discoveries.get(str(floor_value), {})
                    ))
                    floor_monsters = list(dict.fromkeys(
                        str(value)
                        for value in floor_record.get("monsters", [])
                        if str(value)
                    ))
                    if monster_id not in floor_monsters:
                        floor_monsters.append(monster_id)
                    floor_record["monsters"] = floor_monsters
                    floor_record["items"] = list(dict.fromkeys(
                        str(value)
                        for value in floor_record.get("items", [])
                        if str(value)
                    ))
                    floor_discoveries[str(floor_value)] = floor_record
                    self._set_attribute_in_transaction(
                        user_id, "rift_floor_discoveries", floor_discoveries
                    )

                reduction_percent = 0
                charge = attributes.get("rift_lens_charge")
                if (
                    consume_lens_charge
                    and bool(attributes.get("rift_lens_upgraded", False))
                    and isinstance(charge, dict)
                ):
                    candidate = int(charge.get("reduction_percent", 0))
                    if candidate in {10, 20, 30, 40, 50}:
                        reduction_percent = candidate
                    self._set_attribute_in_transaction(
                        user_id, "rift_lens_charge", None
                    )
                self.connection.commit()
                return {
                    "monster_id": monster_id,
                    "reduction_percent": reduction_percent,
                    "charge_consumed": reduction_percent > 0,
                }
            except Exception:
                self.connection.rollback()
                raise

    def record_rift_item_discoveries(
        self, user_id: str, *, floor: int | None, item_names: Iterable[str],
    ) -> dict[str, Any]:
        """记录实际发现的道具，不暴露尚未遇到的配置掉落。"""
        user_id = str(user_id)
        floor_value = int(floor) if floor is not None else None
        items = list(dict.fromkeys(
            str(item_name) for item_name in item_names if str(item_name)
        ))
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                known = list(dict.fromkeys(
                    str(value)
                    for value in attributes.get("rift_discovered_items", [])
                    if str(value)
                ))
                for item_name in items:
                    if item_name not in known:
                        known.append(item_name)
                self._set_attribute_in_transaction(
                    user_id, "rift_discovered_items", known
                )
                if floor_value is not None and floor_value > 0:
                    floor_discoveries = copy.deepcopy(dict(
                        attributes.get("rift_floor_discoveries", {})
                    ))
                    floor_record = copy.deepcopy(dict(
                        floor_discoveries.get(str(floor_value), {})
                    ))
                    floor_items = list(dict.fromkeys(
                        str(value)
                        for value in floor_record.get("items", [])
                        if str(value)
                    ))
                    for item_name in items:
                        if item_name not in floor_items:
                            floor_items.append(item_name)
                    floor_record["items"] = floor_items
                    floor_record["monsters"] = list(dict.fromkeys(
                        str(value)
                        for value in floor_record.get("monsters", [])
                        if str(value)
                    ))
                    floor_discoveries[str(floor_value)] = floor_record
                    self._set_attribute_in_transaction(
                        user_id, "rift_floor_discoveries", floor_discoveries
                    )
                self.connection.commit()
                return {"items": known}
            except Exception:
                self.connection.rollback()
                raise

    def begin_rift_exploration(
        self, user_id: str, *, settlement_key: str, stamina_cost: int,
        random_event_date: str | None = None, minimum_rift_health: int = 0,
        maximum_rift_injury: int | None = None,
    ) -> dict[str, Any]:
        """在同一事务中扣除探索入场消耗并预留每日事件。"""
        user_id, settlement_key = str(user_id), str(settlement_key)
        stamina_cost = int(stamina_cost)
        minimum_rift_health = max(0, int(minimum_rift_health))
        random_event_date = (
            str(random_event_date) if random_event_date is not None else None
        )
        if not settlement_key or stamina_cost <= 0:
            raise ValueError("invalid exploration entry")
        entry_key = f"{settlement_key}:entry"
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (entry_key,),
                ).fetchone():
                    raise ValueError("exploration entry already consumed")
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                before = int(attributes.get("current_stamina", 0))
                if before < stamina_cost:
                    raise ValueError("insufficient exploration stamina")
                rift_health = max(0, int(attributes.get("rift_health", 150)))
                if rift_health < minimum_rift_health:
                    raise ValueError("insufficient rift health")
                rift_injury = max(
                    0, min(100, int(attributes.get("rift_injury", 0)))
                )
                if (
                    maximum_rift_injury is not None
                    and rift_injury >= int(maximum_rift_injury)
                ):
                    raise ValueError("rift injury limit reached")
                after = before - stamina_cost
                self._set_attribute_in_transaction(user_id, "current_stamina", after)
                random_event_claimed = False
                if random_event_date is not None:
                    if (
                        str(attributes.get("last_rift_random_event_date") or "")
                        != random_event_date
                    ):
                        self._set_attribute_in_transaction(
                            user_id,
                            "last_rift_random_event_date",
                            random_event_date,
                        )
                        random_event_claimed = True
                self.connection.execute(
                    "INSERT INTO economy_settlements("
                    "settlement_key,settlement_type,details"
                    ") VALUES (?, 'rift_exploration_entry', ?)",
                    (
                        entry_key,
                        self._encode({
                            "user_id": user_id,
                            "stamina_cost": stamina_cost,
                            "before": before,
                            "after": after,
                        }),
                    ),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger("
                    "user_id,asset_type,delta,balance_after,reason,metadata"
                    ") VALUES (?,'current_stamina',?,?, 'rift_exploration_entry',?)",
                    (
                        user_id, -stamina_cost, after,
                        self._encode({"settlement_key": settlement_key}),
                    ),
                )
                self.connection.commit()
                return {
                    "current_stamina": after,
                    "rift_health": rift_health,
                    "rift_injury": rift_injury,
                    "random_event_claimed": random_event_claimed,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_rift_exploration_combat(
        self, user_id: str, *, base_inventory: Iterable[str],
        final_inventory: Iterable[str], fragment_gain: int,
        item_durability: Mapping[str, Any], exploring_floor: int,
        first_reward_candidates: Mapping[str, int] | None,
        danger_reduction: float,
        bestiary_monster_ids: Iterable[str] | None = None,
        bestiary_rewards: Mapping[str, int] | None = None,
        bestiary_milestone_rewards: Mapping[int, int] | None = None,
        bestiary_milestone_titles: Mapping[int, Any] | None = None,
        omen_ember_gain: int = 0,
        monster_id: str | None = None,
        combat_summary: Mapping[str, Any] | None = None,
        rift_health_after: int | None = None,
        rift_injury_after: int | None = None,
        base_item_durability: Mapping[str, Any] | None = None,
        settlement_key: str | None = None,
    ) -> dict[str, Any]:
        """同时提交战利品、全服首次发现、楼层进度和危险值。"""
        user_id = str(user_id)
        base_inventory, final_inventory = list(base_inventory), list(final_inventory)
        fragment_gain, exploring_floor = int(fragment_gain), int(exploring_floor)
        omen_ember_gain = int(omen_ember_gain)
        monster_id = str(monster_id or "").strip()
        if rift_health_after is not None:
            rift_health_after = max(0, int(rift_health_after))
        if rift_injury_after is not None:
            rift_injury_after = max(0, min(100, int(rift_injury_after)))
        danger_reduction = float(danger_reduction)
        if (
            fragment_gain < 0 or exploring_floor < 0
            or danger_reduction < 0 or omen_ember_gain < 0
        ):
            raise ValueError("invalid exploration settlement")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                result_key = (
                    f"{str(settlement_key)}:result" if settlement_key else None
                )
                if result_key and self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (result_key,),
                ).fetchone():
                    raise ValueError("exploration already settled")
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("user does not exist")
                current_inventory = self.get_inventory(user_id)
                removals = Counter(base_inventory) - Counter(final_inventory)
                additions = Counter(final_inventory) - Counter(base_inventory)
                for item_name, count in removals.items():
                    if current_inventory.count(item_name) < count:
                        raise ValueError("exploration inventory changed")
                    for _ in range(count):
                        current_inventory.remove(item_name)
                for item_name, count in additions.items():
                    current_inventory.extend([item_name] * count)
                committed_inventory = current_inventory
                attributes = self.get_attributes(user_id)
                committed_durability = copy.deepcopy(dict(item_durability))
                if base_item_durability is not None:
                    base_durability = copy.deepcopy(dict(base_item_durability))
                    current_durability = copy.deepcopy(
                        dict(attributes.get("item_durability", {}))
                    )
                    missing = object()
                    changed_keys = {
                        key
                        for key in set(base_durability) | set(committed_durability)
                        if base_durability.get(key, missing)
                        != committed_durability.get(key, missing)
                    }
                    for key in changed_keys:
                        if (
                            current_durability.get(key, missing)
                            != base_durability.get(key, missing)
                        ):
                            raise ValueError("exploration durability changed")
                        if key in committed_durability:
                            current_durability[key] = committed_durability[key]
                        else:
                            current_durability.pop(key, None)
                    committed_durability = current_durability

                claimed: list[str] = []
                bonus_fish = 0
                candidates = {
                    str(flag): int(reward)
                    for flag, reward in dict(first_reward_candidates or {}).items()
                    if int(reward) >= 0
                }
                if candidates:
                    record = self._document_by_logical_id("server_stats", "global_flags")
                    if record:
                        flags_doc_id, flags = record
                    else:
                        flags_doc_id = self._next_document_id("server_stats")
                        flags = {"id": "global_flags"}
                        self.connection.execute(
                            "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',?,?)",
                            (flags_doc_id, self._encode(flags)),
                        )
                    for flag, reward in candidates.items():
                        if flags.get(flag, False):
                            continue
                        flags[flag] = True
                        claimed.append(flag)
                        bonus_fish += reward
                    self._write_document("server_stats", flags_doc_id, flags)

                global_bonus_fish = bonus_fish
                (
                    bestiary_first_rewards,
                    bestiary_bonus_fish,
                    bestiary_victory_counts,
                    bestiary_claimed_milestones,
                    bestiary_bonus_fragments,
                    bestiary_unlocked_titles,
                    bestiary_unique_species,
                ) = self._record_rift_bestiary_victories_in_transaction(
                    user_id,
                    attributes,
                    bestiary_monster_ids,
                    bestiary_rewards,
                    bestiary_milestone_rewards,
                    bestiary_milestone_titles,
                )
                bonus_fish += bestiary_bonus_fish

                fish_before = int(row[0] or 0)
                fish_after = fish_before + bonus_fish
                fragments_before = int(attributes.get("rift_fragments", 0))
                fragments_after = (
                    fragments_before + fragment_gain + bestiary_bonus_fragments
                )
                omen_embers_before = int(attributes.get("omen_embers", 0))
                omen_embers_after = omen_embers_before + omen_ember_gain
                floor_after = max(int(attributes.get("rift_floor", 0)), exploring_floor)
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (fish_after, user_id)
                )
                self._set_attribute_in_transaction(
                    user_id, "rift_fragments", fragments_after
                )
                self._set_attribute_in_transaction(
                    user_id, "omen_embers", omen_embers_after
                )
                self._set_attribute_in_transaction(
                    user_id, "item_durability", committed_durability
                )
                self._set_attribute_in_transaction(user_id, "rift_floor", floor_after)
                if rift_health_after is not None:
                    health_max = max(1, int(attributes.get("max_rift_health", 150)))
                    rift_health_after = min(health_max, rift_health_after)
                    self._set_attribute_in_transaction(
                        user_id, "rift_health", rift_health_after
                    )
                if rift_injury_after is not None:
                    self._set_attribute_in_transaction(
                        user_id, "rift_injury", rift_injury_after
                    )
                monster_victories = copy.deepcopy(dict(
                    attributes.get("rift_monster_victories", {})
                ))
                monster_victory_count = 0
                if monster_id:
                    try:
                        previous_victories = max(
                            0, int(monster_victories.get(monster_id, 0))
                        )
                    except (TypeError, ValueError):
                        previous_victories = 0
                    monster_victory_count = previous_victories + 1
                    monster_victories[monster_id] = monster_victory_count
                    self._set_attribute_in_transaction(
                        user_id, "rift_monster_victories", monster_victories
                    )
                if combat_summary:
                    self._set_attribute_in_transaction(
                        user_id,
                        "rift_combat_telemetry",
                        _merge_rift_combat_telemetry(
                            attributes.get("rift_combat_telemetry", {}), combat_summary
                        ),
                    )
                discovered_items = list(dict.fromkeys(
                    str(value)
                    for value in attributes.get("rift_discovered_items", [])
                    if str(value)
                ))
                for item_name in additions:
                    if str(item_name) not in discovered_items:
                        discovered_items.append(str(item_name))
                self._set_attribute_in_transaction(
                    user_id, "rift_discovered_items", discovered_items
                )
                if exploring_floor > 0:
                    floor_discoveries = copy.deepcopy(dict(
                        attributes.get("rift_floor_discoveries", {})
                    ))
                    floor_record = copy.deepcopy(dict(
                        floor_discoveries.get(str(exploring_floor), {})
                    ))
                    floor_items = list(dict.fromkeys(
                        str(value)
                        for value in floor_record.get("items", [])
                        if str(value)
                    ))
                    for item_name in additions:
                        if str(item_name) not in floor_items:
                            floor_items.append(str(item_name))
                    floor_record["items"] = floor_items
                    floor_record["monsters"] = list(dict.fromkeys(
                        str(value)
                        for value in floor_record.get("monsters", [])
                        if str(value)
                    ))
                    floor_discoveries[str(exploring_floor)] = floor_record
                    self._set_attribute_in_transaction(
                        user_id, "rift_floor_discoveries", floor_discoveries
                    )
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(committed_inventory)],
                )

                danger_record = self._document_by_logical_id(
                    "server_stats", "rift_overflow_status"
                )
                if danger_record:
                    danger_doc_id, danger = danger_record
                else:
                    danger_doc_id = self._next_document_id("server_stats")
                    danger = {"id": "rift_overflow_status", "danger_level": 0}
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',?,?)",
                        (danger_doc_id, self._encode(danger)),
                    )
                danger_after = max(0.0, float(danger.get("danger_level", 0)) - danger_reduction)
                danger["danger_level"] = danger_after
                danger["last_explorer_id"] = user_id
                self._write_document("server_stats", danger_doc_id, danger)

                committed_counts = Counter(committed_inventory)
                for item_name, count in additions.items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?, 'rift_exploration')",
                        (user_id, f"inventory:{item_name}", count,
                         committed_counts[item_name]),
                    )
                for item_name, count in removals.items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?, 'rift_exploration')",
                        (user_id, f"inventory:{item_name}", -count,
                         committed_counts[item_name]),
                    )
                if fragment_gain:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'rift_fragments',?,?, 'rift_exploration')",
                        (user_id, fragment_gain, fragments_before + fragment_gain),
                    )
                if bestiary_bonus_fragments:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'rift_fragments',?,?,?,?)",
                        (
                            user_id,
                            bestiary_bonus_fragments,
                            fragments_after,
                            "rift_bestiary_milestone",
                            self._encode({
                                "milestones": bestiary_claimed_milestones,
                                "unique_species": bestiary_unique_species,
                            }),
                        ),
                    )
                if omen_ember_gain:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'omen_embers',?,?, 'rift_omen_victory')",
                        (user_id, omen_ember_gain, omen_embers_after),
                    )
                if global_bonus_fish:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (user_id, global_bonus_fish, fish_before + global_bonus_fish,
                         "rift_exploration_first_reward",
                         self._encode({"claimed": claimed})),
                    )
                if bestiary_bonus_fish:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (
                            user_id,
                            bestiary_bonus_fish,
                            fish_after,
                            "rift_bestiary_first_reward",
                            self._encode({"monster_ids": bestiary_first_rewards}),
                        ),
                    )
                if result_key:
                    self.connection.execute(
                        "INSERT INTO economy_settlements("
                        "settlement_key,settlement_type,details"
                        ") VALUES (?, 'rift_exploration_result', ?)",
                        (
                            result_key,
                            self._encode({
                                "user_id": user_id,
                                "outcome": "win",
                                "fragment_gain": fragment_gain,
                                "omen_ember_gain": omen_ember_gain,
                                "monster_id": monster_id or None,
                                "monster_victory_count": monster_victory_count,
                                "rift_health_after": rift_health_after,
                                "rift_injury_after": rift_injury_after,
                                "claimed_first_rewards": claimed,
                                "bestiary_first_rewards": bestiary_first_rewards,
                                "bestiary_bonus_fish": bestiary_bonus_fish,
                                "bestiary_victory_counts": bestiary_victory_counts,
                                "bestiary_claimed_milestones": bestiary_claimed_milestones,
                                "bestiary_bonus_fragments": bestiary_bonus_fragments,
                                "bestiary_unlocked_titles": bestiary_unlocked_titles,
                                "bestiary_unique_species": bestiary_unique_species,
                            }),
                        ),
                    )
                self.connection.commit()
                return {
                    "claimed_first_rewards": claimed, "bonus_fish": bonus_fish,
                    "bestiary_first_rewards": bestiary_first_rewards,
                    "bestiary_bonus_fish": bestiary_bonus_fish,
                    "bestiary_victory_counts": bestiary_victory_counts,
                    "bestiary_claimed_milestones": bestiary_claimed_milestones,
                    "bestiary_bonus_fragments": bestiary_bonus_fragments,
                    "bestiary_unlocked_titles": bestiary_unlocked_titles,
                    "bestiary_unique_species": bestiary_unique_species,
                    "rift_fragments": fragments_after, "rift_floor": floor_after,
                    "danger_level": danger_after,
                    "omen_embers": omen_embers_after,
                    "monster_victory_count": monster_victory_count,
                    "rift_health": (
                        int(attributes.get("rift_health", 150))
                        if rift_health_after is None else rift_health_after
                    ),
                    "rift_injury": (
                        int(attributes.get("rift_injury", 0))
                        if rift_injury_after is None else rift_injury_after
                    ),
                }
            except Exception:
                self.connection.rollback()
                raise

    def refund_rift_exploration_stamina(
        self, user_id: str, *, settlement_key: str, amount: int,
    ) -> dict[str, Any]:
        """结算失败时退还多轮探索的入场消耗，重复调用不重复退还。"""
        user_id, amount = str(user_id), int(amount)
        if not settlement_key or amount <= 0:
            raise ValueError("invalid rift stamina refund")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                current = int(attributes.get("current_stamina", 0))
                result_key = f"{str(settlement_key)}:result"
                refund_key = f"{str(settlement_key)}:refund"
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (result_key,),
                ).fetchone() or self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (refund_key,),
                ).fetchone():
                    self.connection.rollback()
                    return {"refunded": False, "current_stamina": current}
                maximum = max(current, int(attributes.get("max_stamina", 100)))
                stamina_after = min(maximum, current + amount)
                actual_refund = stamina_after - current
                self._set_attribute_in_transaction(user_id, "current_stamina", stamina_after)
                self.connection.execute(
                    "INSERT INTO economy_settlements(settlement_key,settlement_type,details) "
                    "VALUES (?, 'rift_exploration_stamina_refund', ?)",
                    (
                        refund_key,
                        self._encode({"user_id": user_id, "requested": amount, "actual": actual_refund}),
                    ),
                )
                if actual_refund:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'current_stamina',?,?, 'rift_exploration_refund',?)",
                        (
                            user_id, actual_refund, stamina_after,
                            self._encode({"settlement_key": str(settlement_key)}),
                        ),
                    )
                self.connection.commit()
                return {"refunded": True, "current_stamina": stamina_after}
            except Exception:
                self.connection.rollback()
                raise

    def settle_rift_exploration_loss(
        self, user_id: str, payload: Mapping[str, Any], known_columns: set[str], *,
        base_inventory: Iterable[str], danger_increase: float,
        base_item_durability: Mapping[str, Any] | None = None,
        combat_summary: Mapping[str, Any] | None = None,
        settlement_key: str | None = None,
    ) -> dict[str, Any]:
        """同时提交探索惩罚和世界危险值增加。"""
        user_id = str(user_id)
        base_inventory = list(base_inventory)
        danger_increase = float(danger_increase)
        if danger_increase < 0:
            raise ValueError("danger increase cannot be negative")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                result_key = (
                    f"{str(settlement_key)}:result" if settlement_key else None
                )
                if result_key and self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (result_key,),
                ).fetchone():
                    raise ValueError("exploration already settled")
                payload = copy.deepcopy(dict(payload))
                attributes = self.get_attributes(user_id)
                additions: Counter[str] = Counter()
                removals: Counter[str] = Counter()
                if "inventory" in payload:
                    desired_inventory = list(payload["inventory"])
                    current_inventory = self.get_inventory(user_id)
                    removals = Counter(base_inventory) - Counter(desired_inventory)
                    additions = Counter(desired_inventory) - Counter(base_inventory)
                    for item_name, count in removals.items():
                        if current_inventory.count(item_name) < count:
                            raise ValueError("exploration inventory changed")
                        for _ in range(count):
                            current_inventory.remove(item_name)
                    for item_name, count in additions.items():
                        current_inventory.extend([item_name] * count)
                    payload["inventory"] = current_inventory
                if (
                    base_item_durability is not None
                    and "item_durability" in payload
                ):
                    base_durability = copy.deepcopy(dict(base_item_durability))
                    desired_durability = copy.deepcopy(
                        dict(payload["item_durability"])
                    )
                    current_durability = copy.deepcopy(
                        dict(attributes.get("item_durability", {}))
                    )
                    missing = object()
                    changed_keys = {
                        key
                        for key in set(base_durability) | set(desired_durability)
                        if base_durability.get(key, missing)
                        != desired_durability.get(key, missing)
                    }
                    for key in changed_keys:
                        if (
                            current_durability.get(key, missing)
                            != base_durability.get(key, missing)
                        ):
                            raise ValueError("exploration durability changed")
                        if key in desired_durability:
                            current_durability[key] = desired_durability[key]
                        else:
                            current_durability.pop(key, None)
                    payload["item_durability"] = current_durability
                self.update_player(user_id, payload, known_columns)
                if combat_summary:
                    self._set_attribute_in_transaction(
                        user_id,
                        "rift_combat_telemetry",
                        _merge_rift_combat_telemetry(
                            attributes.get("rift_combat_telemetry", {}), combat_summary
                        ),
                    )
                if "inventory" in payload:
                    committed_counts = Counter(payload["inventory"])
                    for item_name, count in additions.items():
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                            "VALUES (?,?,?,?, 'rift_exploration_loss')",
                            (user_id, f"inventory:{item_name}", count, committed_counts[item_name]),
                        )
                    for item_name, count in removals.items():
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                            "VALUES (?,?,?,?, 'rift_exploration_loss')",
                            (user_id, f"inventory:{item_name}", -count, committed_counts[item_name]),
                        )
                danger_record = self._document_by_logical_id(
                    "server_stats", "rift_overflow_status"
                )
                if danger_record:
                    danger_doc_id, danger = danger_record
                else:
                    danger_doc_id = self._next_document_id("server_stats")
                    danger = {"id": "rift_overflow_status", "danger_level": 0}
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',?,?)",
                        (danger_doc_id, self._encode(danger)),
                    )
                danger_after = min(
                    150.0, float(danger.get("danger_level", 0)) + danger_increase
                )
                danger["danger_level"] = danger_after
                self._write_document("server_stats", danger_doc_id, danger)
                if result_key:
                    self.connection.execute(
                        "INSERT INTO economy_settlements("
                        "settlement_key,settlement_type,details"
                        ") VALUES (?, 'rift_exploration_result', ?)",
                        (
                            result_key,
                            self._encode({
                                "user_id": user_id,
                                "outcome": "loss",
                                "danger_increase": danger_increase,
                            }),
                        ),
                    )
                self.connection.commit()
                return {"danger_level": danger_after}
            except Exception:
                self.connection.rollback()
                raise

    def recover_collector_item(
        self,
        user_id: str,
        theft_id: str,
        known_columns: set[str],
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        """支付记录中的追逐费用，返还一件被盗物品。"""

        user_id, theft_id = str(user_id), str(theft_id)
        current_time = time.time() if now is None else float(now)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                records = active_collector_records(
                    attributes.get("collector_stolen_items", []),
                    now=current_time,
                )
                record = next(
                    (
                        value for value in records
                        if str(value.get("theft_id", "")) == theft_id
                    ),
                    None,
                )
                if record is None:
                    raise ValueError("collector recovery is missing or expired")

                cost = dict(record.get("cost") or {})
                item_costs = {
                    str(name): max(0, int(quantity))
                    for name, quantity in dict(cost.get("items") or {}).items()
                }
                fragment_cost = max(0, int(cost.get("rift_fragments", 0)))
                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                for item_name, quantity in item_costs.items():
                    if inventory_after.count(item_name) < quantity:
                        raise ValueError(f"insufficient item: {item_name}")
                    for _ in range(quantity):
                        inventory_after.remove(item_name)

                fragment_before = int(attributes.get("rift_fragments", 0) or 0)
                if fragment_before < fragment_cost:
                    raise ValueError("insufficient rift fragments")
                fragment_after = fragment_before - fragment_cost
                returned_item = str(record["item_name"])
                inventory_after.append(returned_item)
                remaining_records = [
                    value
                    for value in records
                    if str(value.get("theft_id", "")) != theft_id
                ]
                self.update_player(
                    user_id,
                    {
                        "inventory": inventory_after,
                        "rift_fragments": fragment_after,
                        "collector_stolen_items": remaining_records,
                    },
                    known_columns,
                )

                before_counts = Counter(inventory_before)
                after_counts = Counter(inventory_after)
                for item_name, quantity in (before_counts - after_counts).items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?, 'collector_recovery')",
                        (
                            user_id,
                            f"inventory:{item_name}",
                            -quantity,
                            after_counts[item_name],
                        ),
                    )
                for item_name, quantity in (after_counts - before_counts).items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?, 'collector_recovery')",
                        (
                            user_id,
                            f"inventory:{item_name}",
                            quantity,
                            after_counts[item_name],
                        ),
                    )
                if fragment_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?, 'collector_recovery')",
                        (
                            user_id,
                            "rift_fragments",
                            -fragment_cost,
                            fragment_after,
                        ),
                    )
                self.connection.commit()
                return {
                    "item_name": returned_item,
                    "item_costs": item_costs,
                    "rift_fragments_cost": fragment_cost,
                    "rift_fragments": fragment_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_rift_overflow_damage(
        self, event_key: str, repair_costs: Mapping[str, int], danger_level: int,
    ) -> bool:
        """在同一事件中结算房屋损坏并重置危险值，重试不重复扣除。"""
        settlement_key = f"rift_overflow:{event_key}"
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (settlement_key,),
                ).fetchone():
                    self.connection.rollback()
                    return False
                applied: dict[str, int] = {}
                for user_id, repair_cost in repair_costs.items():
                    user_id = str(user_id)
                    housing = copy.deepcopy(dict(
                        self.get_attributes(user_id).get("housing", {})
                    ))
                    if not housing.get("type"):
                        continue
                    housing["is_damaged"] = True
                    housing["repair_cost"] = int(repair_cost)
                    self._set_attribute_in_transaction(user_id, "housing", housing)
                    applied[user_id] = int(repair_cost)
                danger_record = self._document_by_logical_id(
                    "server_stats", "rift_overflow_status"
                )
                if not danger_record:
                    raise ValueError("rift danger state is missing")
                danger_doc_id, danger = danger_record
                danger["danger_level"] = int(danger_level)
                self._write_document("server_stats", danger_doc_id, danger)
                self.connection.execute(
                    "INSERT INTO economy_settlements(settlement_key,settlement_type,details) "
                    "VALUES (?,?,?)",
                    (settlement_key, "rift_overflow",
                     self._encode({"repair_costs": applied, "danger_level": danger_level})),
                )
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def contribute_vault_defense(
        self, user_id: str, *, fish_amount: int = 0,
        item_name: str | None = None, item_quantity: int = 0,
        item_defense: int = 0, soldiers_per_item: int = 0,
    ) -> dict[str, Any]:
        """同时提交保卫战贡献和玩家消耗。"""
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                state = json.loads(row[0] or "{}") if row else {}
                if not state.get("vault_defense_active", False):
                    raise ValueError("vault defense is inactive")
                contribution = 0
                actual_healed = 0
                if fish_amount:
                    balance_row = self.connection.execute(
                        "SELECT fish_count FROM users WHERE id=?", (user_id,)
                    ).fetchone()
                    before = int(balance_row[0] or 0) if balance_row else 0
                    if int(fish_amount) <= 0 or before < int(fish_amount):
                        raise ValueError("insufficient fish balance")
                    after = before - int(fish_amount)
                    self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, user_id))
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (user_id, -int(fish_amount), after, "vault_defense_contribution", "{}"),
                    )
                    multiplier = 1.0
                    for buff in dict(state.get("vault_active_buffs", {})).values():
                        if buff.get("type") in ("buff_contribution", "debuff_contribution"):
                            multiplier *= float(buff.get("value", 1.0))
                    current_soldiers = int(state.get("vault_cat_soldiers", 0))
                    max_soldiers = max(1, int(state.get("vault_max_cat_soldiers", 1)))
                    multiplier *= 1 + (current_soldiers / max_soldiers) * 0.25
                    contribution = int(int(fish_amount) * multiplier)
                    credited = int(fish_amount)
                else:
                    inventory = self.get_inventory(user_id)
                    if not item_name or int(item_quantity) <= 0 or inventory.count(item_name) < int(item_quantity):
                        raise ValueError("insufficient donated item")
                    for _ in range(int(item_quantity)):
                        inventory.remove(item_name)
                    self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, item) for index, item in enumerate(inventory)],
                    )
                    before_soldiers = int(state.get("vault_cat_soldiers", 0))
                    max_soldiers = max(1, int(state.get("vault_max_cat_soldiers", 1)))
                    after_soldiers = min(max_soldiers, before_soldiers + int(soldiers_per_item) * int(item_quantity))
                    actual_healed = after_soldiers - before_soldiers
                    state["vault_cat_soldiers"] = after_soldiers
                    contribution = int(item_defense) * int(item_quantity)
                    credited = contribution
                state["vault_current_defense"] = int(state.get("vault_current_defense", 0)) + contribution
                contributors = dict(state.get("vault_contributors", {}))
                contributors[user_id] = int(contributors.get(user_id, 0)) + credited
                state["vault_contributors"] = contributors
                self.connection.execute(
                    "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
                    "ON CONFLICT(id) DO UPDATE SET data=excluded.data", (self._encode(state),)
                )
                self.connection.commit()
                return {"state": state, "effective_defense": contribution, "actual_healed": actual_healed}
            except Exception:
                self.connection.rollback()
                raise

    def settle_vault_defense(
        self, success: bool, expected_end_time: float,
        reward_rate: float, loss_rate: float,
    ) -> dict[str, Any] | None:
        """在同一事务中结算所有参与者并关闭保卫战。"""
        settlement_key = f"vault_defense:{float(expected_end_time):.6f}"
        cleanup_keys = {
            "vault_initial_hp", "vault_target_defense", "vault_current_defense",
            "vault_end_time", "vault_contributors", "vault_enemy",
            "vault_event_timeline", "vault_active_buffs", "vault_cat_soldiers",
            "vault_max_cat_soldiers",
        }
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?", (settlement_key,)
                ).fetchone():
                    self.connection.rollback()
                    return None
                row = self.connection.execute(
                    "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
                ).fetchone()
                state = json.loads(row[0] or "{}") if row else {}
                if (not state.get("vault_defense_active", False) or
                        float(state.get("vault_end_time", 0)) != float(expected_end_time)):
                    self.connection.rollback()
                    return None
                contributors = dict(state.get("vault_contributors", {}))
                awards: dict[str, int] = {}
                losses: dict[str, int] = {}
                if success:
                    for user_id, amount in contributors.items():
                        awards[str(user_id)] = int(int(amount) * float(reward_rate))
                    achievement_users = set(awards)
                    settlement_achievement = "金库守护者"
                else:
                    for user_id, raw_savings in self.connection.execute(
                        "SELECT id,bank_savings FROM users"
                    ).fetchall():
                        try:
                            savings = json.loads(raw_savings or "{}")
                        except (TypeError, ValueError):
                            savings = {}
                        losses[str(user_id)] = int(int(savings.get("balance", 0)) * float(loss_rate))
                    achievement_users = set(losses)
                    settlement_achievement = "破财的教训"
                for user_id, delta in awards.items():
                    row = self.connection.execute("SELECT bank_savings FROM users WHERE id=?", (user_id,)).fetchone()
                    if not row:
                        continue
                    savings = json.loads(row[0] or "{}")
                    before = int(savings.get("balance", 0)); after = before + delta
                    savings["balance"] = after
                    self.connection.execute("UPDATE users SET bank_savings=? WHERE id=?", (self._encode(savings), user_id))
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'bank_balance',?,?,?,?)",
                        (user_id, delta, after, "vault_defense_reward", self._encode({"settlement_key": settlement_key})),
                    )
                for user_id, loss in losses.items():
                    if loss <= 0:
                        continue
                    row = self.connection.execute("SELECT bank_savings FROM users WHERE id=?", (user_id,)).fetchone()
                    savings = json.loads(row[0] or "{}")
                    before = int(savings.get("balance", 0)); after = before - loss
                    savings["balance"] = after
                    self.connection.execute("UPDATE users SET bank_savings=? WHERE id=?", (self._encode(savings), user_id))
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'bank_balance',?,?,?,?)",
                        (user_id, -loss, after, "vault_defense_loss", self._encode({"settlement_key": settlement_key})),
                    )
                for user_id in achievement_users:
                    attrs = self.get_attributes(user_id)
                    achievements = list(attrs.get("achievements", []))
                    if settlement_achievement in achievements:
                        continue
                    achievements.append(settlement_achievement)
                    self.connection.execute(
                        "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                        "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value,"
                        "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                        (user_id, "achievements", self._encode(achievements)),
                    )
                state["vault_defense_active"] = False
                if success:
                    state["bank_interest_buff_until"] = time.time() + 86400
                for key in cleanup_keys:
                    state.pop(key, None)
                self.connection.execute(
                    "UPDATE server_stats SET data=? WHERE id='bot_runtime_state'", (self._encode(state),)
                )
                details = {"success": bool(success), "awards": awards, "losses": losses, "contributors": contributors}
                self.connection.execute(
                    "INSERT INTO economy_settlements(settlement_key,settlement_type,details) VALUES (?,?,?)",
                    (settlement_key, "vault_defense", self._encode(details)),
                )
                self.connection.commit()
                return {**details, "state": state}
            except Exception:
                self.connection.rollback()
                raise

    def settle_black_market_auction(
        self, user_id: str, winning_bid: int,
        inventory_items: Mapping[str, int], earned_fish: int, auction_id: str,
    ) -> dict[str, Any]:
        """在同一事务中向拍卖获胜者扣款并交付全部物品。"""
        user_id, winning_bid, earned_fish = str(user_id), int(winning_bid), int(earned_fish)
        settlement_key = f"black_auction:{auction_id}"
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?",
                    (settlement_key,),
                ).fetchone():
                    self.connection.rollback()
                    return {"status": "already_settled"}
                row = self.connection.execute("SELECT fish_count FROM users WHERE id=?", (user_id,)).fetchone()
                before = int(row[0] or 0) if row else 0
                if before < winning_bid:
                    penalty = min(before, max(200, int(before * 0.1)))
                    after = before - penalty
                    if row is not None:
                        self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, user_id))
                    if penalty:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                            "VALUES (?,'fish_count',?,?,?,?)",
                            (user_id, -penalty, after, "black_auction_default_penalty", "{}"),
                        )
                    details = {"status": "defaulted", "user_id": user_id, "penalty": penalty}
                    self.connection.execute(
                        "INSERT INTO economy_settlements(settlement_key,settlement_type,details) "
                        "VALUES (?,?,?)",
                        (settlement_key, "black_auction", self._encode(details)),
                    )
                    self.connection.commit()
                    return details
                after = before - winning_bid + earned_fish
                inventory = self.get_inventory(user_id)
                for item_name, count in inventory_items.items():
                    inventory.extend([str(item_name)] * int(count))
                self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, user_id))
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory)],
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'fish_count',?,?,?,?)",
                    (user_id, after - before, after, "black_auction_settlement",
                     self._encode({"bid": winning_bid, "fish_liquidation": earned_fish})),
                )
                details = {"status": "won", "user_id": user_id, "balance_after": after}
                self.connection.execute(
                    "INSERT INTO economy_settlements(settlement_key,settlement_type,details) "
                    "VALUES (?,?,?)",
                    (settlement_key, "black_auction", self._encode(details)),
                )
                self.connection.commit()
                return details
            except Exception:
                self.connection.rollback()
                raise

    def place_cat_race_bet(
        self, race_id: str, group_id: str, user_id: str,
        cat_id: int, amount: int, created_ts: float,
    ) -> None:
        """每笔赌注只托管一次。"""
        user_id, amount = str(user_id), int(amount)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM cat_race_bets WHERE race_id=? AND user_id=?",
                    (race_id, user_id),
                ).fetchone():
                    raise ValueError("cat race bet already exists")
                row = self.connection.execute("SELECT fish_count FROM users WHERE id=?", (user_id,)).fetchone()
                before = int(row[0] or 0) if row else 0
                if amount <= 0 or before < amount:
                    raise ValueError("insufficient fish balance")
                after = before - amount
                self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, user_id))
                self.connection.execute(
                    "INSERT INTO cat_race_bets(race_id,group_id,user_id,cat_id,amount,created_ts) "
                    "VALUES (?,?,?,?,?,?)", (race_id, str(group_id), user_id, int(cat_id), amount, float(created_ts))
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'fish_count',?,?,?,?)",
                    (user_id, -amount, after, "cat_race_bet", self._encode({"race_id": race_id, "cat_id": int(cat_id)})),
                )
                self.connection.commit()
            except Exception:
                self.connection.rollback()
                raise

    def get_open_cat_race_bets(self, race_id: str) -> dict[str, dict[str, int]]:
        """读取持久化的未结算赌注，作为结算依据。"""
        with self._lock:
            rows = self.connection.execute(
                "SELECT user_id,cat_id,amount FROM cat_race_bets "
                "WHERE race_id=? AND status='open' ORDER BY user_id",
                (str(race_id),),
            ).fetchall()
        return {
            str(user_id): {"cat_id": int(cat_id), "amount": int(amount)}
            for user_id, cat_id, amount in rows
        }

    def settle_cat_race(self, race_id: str, payouts: Mapping[str, int]) -> bool:
        """统一发放奖励或退款，并关闭所有赌注。"""
        key = f"cat_race:{race_id}"
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM economy_settlements WHERE settlement_key=?", (key,)
                ).fetchone():
                    self.connection.rollback()
                    return False
                open_bets = self.connection.execute(
                    "SELECT user_id FROM cat_race_bets WHERE race_id=? AND status='open'", (race_id,)
                ).fetchall()
                for (user_id,) in open_bets:
                    amount = int(payouts.get(str(user_id), 0))
                    if amount <= 0:
                        continue
                    row = self.connection.execute("SELECT fish_count FROM users WHERE id=?", (str(user_id),)).fetchone()
                    before = int(row[0] or 0); after = before + amount
                    self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, str(user_id)))
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (str(user_id), amount, after, "cat_race_settlement", self._encode({"race_id": race_id})),
                    )
                self.connection.execute(
                    "UPDATE cat_race_bets SET status='settled' WHERE race_id=? AND status='open'", (race_id,)
                )
                self.connection.execute(
                    "INSERT INTO economy_settlements(settlement_key,settlement_type,details) VALUES (?,?,?)",
                    (key, "cat_race", self._encode({"payouts": dict(payouts)})),
                )
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def refund_abandoned_cat_races(self, older_than_ts: float) -> dict[str, int]:
        """退还进程重启后无法继续的赛猫赌注。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                rows = self.connection.execute(
                    "SELECT race_id,user_id,amount FROM cat_race_bets "
                    "WHERE status='open' AND created_ts<?", (float(older_than_ts),)
                ).fetchall()
                refunds: dict[str, int] = {}
                for race_id, user_id, amount in rows:
                    row = self.connection.execute("SELECT fish_count FROM users WHERE id=?", (str(user_id),)).fetchone()
                    before = int(row[0] or 0); after = before + int(amount)
                    self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, str(user_id)))
                    self.connection.execute(
                        "UPDATE cat_race_bets SET status='refunded' WHERE race_id=? AND user_id=?",
                        (race_id, str(user_id)),
                    )
                    refunds[str(user_id)] = refunds.get(str(user_id), 0) + int(amount)
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (str(user_id), int(amount), after, "cat_race_restart_refund", self._encode({"race_id": race_id})),
                    )
                self.connection.commit()
                return refunds
            except Exception:
                self.connection.rollback()
                raise

    def set_gacha_target(
        self, user_id: str, cost: int, target: Mapping[str, Any],
    ) -> dict[str, Any]:
        """在同一事务中扣除碎片并替换扭蛋定轨目标。"""
        user_id, cost = str(user_id), int(cost)
        if cost < 0:
            raise ValueError("gacha target cost cannot be negative")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                before = int(attributes.get("gacha_shards", 0))
                if before < cost:
                    raise ValueError("insufficient gacha shards")
                after = before - cost
                self._set_attribute_in_transaction(user_id, "gacha_shards", after)
                self._set_attribute_in_transaction(
                    user_id, "gacha_target", copy.deepcopy(dict(target))
                )
                if cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'gacha_shards',?,?, 'gacha_target')",
                        (user_id, -cost, after),
                    )
                self.connection.commit()
                return {"gacha_shards": after, "gacha_target": copy.deepcopy(dict(target))}
            except Exception:
                self.connection.rollback()
                raise

    def settle_bribe(
        self, user_id: str, amount: int, *, favor_delta: int = 0,
        grant_item: str | None = None,
    ) -> dict[str, Any]:
        """在同一事务中扣除贿赂费用并应用玩家侧效果。"""
        user_id, amount, favor_delta = str(user_id), int(amount), int(favor_delta)
        if amount <= 0 or (grant_item is not None and not str(grant_item)):
            raise ValueError("invalid bribe")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count,favorability FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None or int(row[0] or 0) < amount:
                    raise ValueError("insufficient fish balance")
                fish_before, favor_before = int(row[0] or 0), int(row[1] or 0)
                fish_after, favor_after = fish_before - amount, favor_before + favor_delta
                self.connection.execute(
                    "UPDATE users SET fish_count=?,favorability=? WHERE id=?",
                    (fish_after, favor_after, user_id),
                )
                inventory = self.get_inventory(user_id)
                if grant_item is not None:
                    inventory.append(str(grant_item))
                    self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, item) for index, item in enumerate(inventory)],
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?, 'bribe_reward')",
                        (user_id, f"inventory:{grant_item}", 1, inventory.count(str(grant_item))),
                    )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,'fish_count',?,?, 'bribe')",
                    (user_id, -amount, fish_after),
                )
                self.connection.commit()
                return {
                    "fish_count": fish_after, "favorability": favor_after,
                    "grant_item": grant_item,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_gambler_hook(
        self, user_id: str, cost: int, expected_pending: Mapping[str, Any],
        grant_items: Iterable[str], *, fish_dex: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """在同一事务中提交赌徒鱼钩的赌注、待领取记录和结果。"""
        user_id, cost = str(user_id), int(cost)
        grant_items = list(grant_items)
        if cost < 0 or not all(isinstance(item, str) and item for item in grant_items):
            raise ValueError("invalid gambler hook settlement")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None or int(row[0] or 0) < cost:
                    raise ValueError("insufficient fish balance")
                attributes = self.get_attributes(user_id)
                if attributes.get("gambler_hook_pending_fish") != dict(expected_pending):
                    raise ValueError("pending gambler fish changed")
                fish_before, fish_after = int(row[0] or 0), int(row[0] or 0) - cost
                inventory = self.get_inventory(user_id)
                inventory.extend(grant_items)
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (fish_after, user_id)
                )
                self._set_attribute_in_transaction(user_id, "gambler_hook_pending_fish", None)
                if fish_dex is not None:
                    self._set_attribute_in_transaction(
                        user_id, "fish_dex", copy.deepcopy(dict(fish_dex))
                    )
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory)],
                )
                if cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?, 'gambler_hook_bet')",
                        (user_id, -cost, fish_after),
                    )
                for item_name, count in Counter(grant_items).items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,?,?,?, 'gambler_hook_reward')",
                        (user_id, f"inventory:{item_name}", count, inventory.count(item_name)),
                    )
                self.connection.commit()
                return {"fish_count": fish_after, "inventory": inventory}
            except Exception:
                self.connection.rollback()
                raise

    def settle_bank_withdrawal(
        self, user_id: str, requested_amount: int, today: str, *,
        daily_limit: int, event_kind: str | None = None, event_amount: int = 0,
    ) -> dict[str, Any]:
        """将取款与可选随机事件作为同一事务结算。"""
        user_id, requested_amount = str(user_id), int(requested_amount)
        daily_limit, event_amount = int(daily_limit), int(event_amount)
        if requested_amount <= 0 or daily_limit <= 0 or event_amount < 0:
            raise ValueError("invalid bank withdrawal")
        if event_kind not in {None, "bonus", "loss"}:
            raise ValueError("invalid withdrawal event")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count,bank_savings FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("user does not exist")
                try:
                    savings = json.loads(row[1] or "{}")
                except (TypeError, ValueError):
                    savings = {}
                bank_before = max(0, int(savings.get("balance", 0)))
                if bank_before < requested_amount:
                    raise ValueError("insufficient bank balance")
                attributes = self.get_attributes(user_id)
                daily_count = (
                    int(attributes.get("daily_bank_transactions", 0))
                    if attributes.get("last_bank_transaction_date") == str(today)
                    else 0
                )
                if daily_count >= daily_limit:
                    raise ValueError("daily bank transaction limit reached")

                bank_after_event = bank_before
                actual_event_amount = 0
                if event_kind == "bonus":
                    vault_row = self.connection.execute(
                        "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
                    ).fetchone()
                    vault = json.loads(vault_row[0] or "{}") if vault_row else {}
                    actual_event_amount = min(
                        event_amount, max(0, int(vault.get("niannian_piggy_bank", 0)))
                    )
                    if actual_event_amount:
                        self._adjust_vault_in_transaction(
                            -actual_event_amount, "银行惊喜支出", {"user_id": user_id}
                        )
                    bank_after_event += actual_event_amount
                elif event_kind == "loss":
                    actual_event_amount = min(event_amount, bank_after_event)
                    bank_after_event -= actual_event_amount
                    if actual_event_amount:
                        self._adjust_vault_in_transaction(
                            actual_event_amount, "银行事件没收", {"user_id": user_id}
                        )

                actual_withdraw_amount = min(requested_amount, bank_after_event)
                bank_after = bank_after_event - actual_withdraw_amount
                fish_before = int(row[0] or 0)
                fish_after = fish_before + actual_withdraw_amount
                savings["balance"] = bank_after
                self.connection.execute(
                    "UPDATE users SET fish_count=?,bank_savings=? WHERE id=?",
                    (fish_after, self._encode(savings), user_id),
                )
                transaction_count_after = daily_count
                if actual_withdraw_amount:
                    transaction_count_after += 1
                    self._set_attribute_in_transaction(
                        user_id, "daily_bank_transactions", transaction_count_after
                    )
                    self._set_attribute_in_transaction(
                        user_id, "last_bank_transaction_date", str(today)
                    )
                if event_kind is not None:
                    self._set_attribute_in_transaction(
                        user_id, "last_bank_event_date", str(today)
                    )

                if actual_event_amount:
                    event_delta = actual_event_amount if event_kind == "bonus" else -actual_event_amount
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'bank_balance',?,?,?)",
                        (user_id, event_delta, bank_after_event,
                         "bank_withdrawal_bonus" if event_kind == "bonus" else "bank_withdrawal_loss"),
                    )
                if actual_withdraw_amount:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'bank_balance',?,?, 'bank_withdrawal')",
                        (user_id, -actual_withdraw_amount, bank_after),
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?, 'bank_withdrawal')",
                        (user_id, actual_withdraw_amount, fish_after),
                    )
                self.connection.commit()
                return {
                    "actual_event_amount": actual_event_amount,
                    "actual_withdraw_amount": actual_withdraw_amount,
                    "fish_count": fish_after, "bank_balance": bank_after,
                    "daily_bank_transactions": transaction_count_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def exchange_gacha_shards(
        self, user_id: str, cost: int, item_name: str, *,
        unique_items: Iterable[str], duplicate_compensation: int,
        expected_target: Mapping[str, Any] | None = None,
        next_target: Mapping[str, Any] | None = None,
        enforce_target: bool = False,
        reject_duplicate: bool = False,
    ) -> dict[str, Any]:
        """在同一事务中扣除碎片、推进定轨并发放兑换奖励。"""
        user_id, item_name = str(user_id), str(item_name)
        cost, duplicate_compensation = int(cost), int(duplicate_compensation)
        if cost < 0 or duplicate_compensation < 0 or not item_name:
            raise ValueError("invalid gacha exchange")
        unique_items = set(unique_items)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                shards_before = int(attributes.get("gacha_shards", 0))
                if shards_before < cost:
                    raise ValueError("insufficient gacha shards")
                if enforce_target and attributes.get("gacha_target") != expected_target:
                    raise ValueError("gacha target changed during exchange")

                inventory = self.get_inventory(user_id)
                duplicate = item_name in unique_items and item_name in inventory
                if duplicate and reject_duplicate:
                    raise ValueError("unique gacha item already owned")

                shards_after = shards_before - cost
                self._set_attribute_in_transaction(user_id, "gacha_shards", shards_after)
                if enforce_target:
                    self._set_attribute_in_transaction(
                        user_id, "gacha_target",
                        copy.deepcopy(dict(next_target)) if next_target is not None else None,
                    )

                fish_after = int(row[0] or 0)
                if duplicate:
                    fish_after += duplicate_compensation
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?", (fish_after, user_id)
                    )
                    if duplicate_compensation:
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                            "VALUES (?,'fish_count',?,?,?,?)",
                            (user_id, duplicate_compensation, fish_after,
                             "gacha_duplicate_conversion", self._encode({"item_name": item_name})),
                        )
                else:
                    inventory.append(item_name)
                    self.connection.execute(
                        "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                    )
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, value) for index, value in enumerate(inventory)],
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?,?,?)",
                        (user_id, f"inventory:{item_name}", 1, inventory.count(item_name),
                         "gacha_shard_exchange", self._encode({"cost": cost})),
                    )
                if cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'gacha_shards',?,?,?,?)",
                        (user_id, -cost, shards_after, "gacha_shard_exchange",
                         self._encode({"item_name": item_name})),
                    )
                self.connection.commit()
                return {
                    "item_name": item_name, "duplicate": duplicate,
                    "gacha_shards": shards_after, "fish_count": fish_after,
                    "duplicate_compensation": duplicate_compensation if duplicate else 0,
                }
            except Exception:
                self.connection.rollback()
                raise

    def commit_gacha_operation(
        self, user_id: str, payload: Mapping[str, Any], known_columns: set[str],
        commission: int, gacha_state: Mapping[str, Any],
        base_fish: int, base_inventory: Iterable[str],
        *, expected_prediction: Mapping[str, Any] | None = None,
    ) -> str | None:
        """同时提交扭蛋费用、奖励、增益、机器状态和抽成。"""
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                payload = copy.deepcopy(dict(payload))
                if expected_prediction is not None:
                    current_prediction = self.get_attributes(user_id).get("gacha_prediction")
                    if current_prediction != dict(expected_prediction):
                        raise ValueError("gacha prediction changed during operation")
                    if payload.get("gacha_prediction", False) is not None:
                        raise ValueError("gacha prediction must be cleared on settlement")
                additions: Counter[str] = Counter()
                removals: Counter[str] = Counter()
                current_row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                current_fish = int(current_row[0] or 0) if current_row else 0
                if "fish_count" in payload:
                    payload["fish_count"] = current_fish + int(payload["fish_count"]) - int(base_fish)
                if "inventory" in payload:
                    before_inventory = list(base_inventory)
                    desired_inventory = list(payload["inventory"])
                    current_inventory = self.get_inventory(user_id)
                    removals = Counter(before_inventory) - Counter(desired_inventory)
                    additions = Counter(desired_inventory) - Counter(before_inventory)
                    for item_name, count in removals.items():
                        if current_inventory.count(item_name) < count:
                            raise ValueError("gacha inventory changed during operation")
                        for _ in range(count):
                            current_inventory.remove(item_name)
                    for item_name, count in additions.items():
                        current_inventory.extend([item_name] * count)
                    payload["inventory"] = current_inventory
                previous_core_owner = None
                incoming_inventory = list(payload.get("inventory", self.get_inventory(user_id)))
                if "奇迹的核心" in incoming_inventory:
                    rows = self.connection.execute(
                        "SELECT DISTINCT user_id FROM user_inventory "
                        "WHERE item_name='奇迹的核心' AND user_id<>?", (user_id,)
                    ).fetchall()
                    for (owner_id,) in rows:
                        owner_inventory = self.get_inventory(str(owner_id))
                        while "奇迹的核心" in owner_inventory:
                            owner_inventory.remove("奇迹的核心")
                            owner_inventory.append("废弃的核心")
                        self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (str(owner_id),))
                        self.connection.executemany(
                            "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                            [(str(owner_id), index, item) for index, item in enumerate(owner_inventory)],
                        )
                        previous_core_owner = str(owner_id)
                self.update_player(user_id, payload, known_columns)
                if "inventory" in payload:
                    committed_counts = Counter(payload["inventory"])
                    for item_name, count in additions.items():
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                            "VALUES (?,?,?,?, 'gacha_operation')",
                            (user_id, f"inventory:{item_name}", count, committed_counts[item_name]),
                        )
                    for item_name, count in removals.items():
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                            "VALUES (?,?,?,?, 'gacha_operation')",
                            (user_id, f"inventory:{item_name}", -count, committed_counts[item_name]),
                        )
                if commission:
                    self._adjust_vault_in_transaction(
                        int(commission), "扭蛋机维护费", {"user_id": user_id}
                    )
                record = None
                for doc_id, raw in self.connection.execute(
                    "SELECT doc_id,data FROM document_records WHERE table_name='bot_state'"
                ).fetchall():
                    candidate = json.loads(raw)
                    if candidate.get("name") == "gacha":
                        record = (int(doc_id), candidate)
                        break
                state = {"name": "gacha", **copy.deepcopy(dict(gacha_state))}
                if record:
                    self._write_document("bot_state", record[0], state)
                else:
                    doc_id = self._next_document_id("bot_state")
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES ('bot_state',?,?)",
                        (doc_id, self._encode(state)),
                    )
                self.connection.commit()
                return previous_core_owner
            except Exception:
                self.connection.rollback()
                raise

    def discover_artisan_clue(
        self, user_id: str, *, target_item: str, page_item: str,
    ) -> dict[str, Any]:
        """消耗一页故事残页，永久揭示配方材料线索。"""
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                inventory = self.get_inventory(user_id)
                if page_item not in inventory:
                    raise ValueError("artisan page not found")
                inventory.remove(page_item)
                attributes = self.get_attributes(user_id)
                clues = list(dict.fromkeys(attributes.get("artisan_discovered_clues", [])))
                if target_item not in clues:
                    clues.append(str(target_item))
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory)],
                )
                self._set_attribute_in_transaction(user_id, "artisan_discovered_clues", clues)
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?, 'artisan_clue',?)",
                    (
                        user_id, f"inventory:{page_item}", -1, inventory.count(page_item),
                        self._encode({"target_item": str(target_item)}),
                    ),
                )
                self.connection.commit()
                return {"target_item": str(target_item), "discovered_clues": clues}
            except Exception:
                self.connection.rollback()
                raise

    def _record_omen_artisan_spend_in_transaction(
        self, user_id: str, *, fragment_cost: int, spent_at: float,
        threshold: int, charge_duration: int,
    ) -> dict[str, Any]:
        """累计已支付的黯然碎片并刷新贡献者充能。调用方已开启 IMMEDIATE 事务，热量、贡献者和个人镜面充能一起提交，避免同一笔支付重复触发阈值。"""
        user_id = str(user_id)
        fragment_cost, threshold = int(fragment_cost), int(threshold)
        charge_duration = int(charge_duration)
        if fragment_cost <= 0 or threshold <= 0 or charge_duration <= 0:
            return {
                "progress": 0, "threshold": max(0, threshold),
                "threshold_reached": False, "granted_users": [],
            }

        record = self._document_by_logical_id(
            "server_stats", "omen_artisan_forge_heat"
        )
        if record:
            doc_id, heat = record
            heat = copy.deepcopy(dict(heat))
        else:
            doc_id = self._next_document_id("server_stats")
            heat = {
                "id": "omen_artisan_forge_heat", "progress": 0,
                "contributors": {}, "completed_cycles": 0,
            }
            self.connection.execute(
                "INSERT INTO document_records(table_name,doc_id,data) "
                "VALUES ('server_stats',?,?)",
                (doc_id, self._encode(heat)),
            )

        progress_before = max(0, int(heat.get("progress", 0)))
        contributors = {
            str(contributor): max(0, int(amount))
            for contributor, amount in dict(
                heat.get("contributors", {})
            ).items()
            if str(contributor) and int(amount) > 0
        }
        contributors[user_id] = contributors.get(user_id, 0) + fragment_cost
        total = progress_before + fragment_cost
        completed_cycles = total // threshold
        progress_after = total % threshold
        granted_users: list[str] = []

        if completed_cycles:
            charge = {
                "granted_at": float(spent_at),
                "expires_at": float(spent_at) + charge_duration,
                "source": "artisan_forge_heat",
            }
            for contributor in sorted(contributors):
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (contributor,)
                ).fetchone() is None:
                    continue
                self._set_attribute_in_transaction(
                    contributor, "omen_mirror_charge", charge
                )
                granted_users.append(contributor)
            contributors = {user_id: progress_after} if progress_after else {}

        heat.update({
            "progress": progress_after,
            "contributors": contributors,
            "completed_cycles": max(0, int(heat.get("completed_cycles", 0)))
            + completed_cycles,
            "last_spent_at": float(spent_at),
        })
        self._write_document("server_stats", doc_id, heat)
        return {
            "progress": progress_after, "threshold": threshold,
            "threshold_reached": bool(completed_cycles),
            "granted_users": granted_users,
        }

    def grant_omen_mirror_charge(
        self, user_id: str, *, granted_at: float, duration: int,
        source: str,
    ) -> dict[str, Any]:
        """刷新一次不可叠加的黯然镜面干预。"""
        user_id, duration = str(user_id), int(duration)
        if duration <= 0 or not str(source):
            raise ValueError("invalid omen mirror charge")
        charge = {
            "granted_at": float(granted_at),
            "expires_at": float(granted_at) + duration,
            "source": str(source),
        }
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                self._set_attribute_in_transaction(
                    user_id, "omen_mirror_charge", charge
                )
                self.connection.commit()
                return copy.deepcopy(charge)
            except Exception:
                self.connection.rollback()
                raise

    def consume_omen_mirror_charge(
        self, user_id: str, *, now: float,
    ) -> dict[str, Any]:
        """为符合条件的战斗消耗一次有效个人充能。"""
        user_id, current = str(user_id), float(now)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                charge = attributes.get("omen_mirror_charge")
                valid = (
                    isinstance(charge, dict)
                    and float(charge.get("expires_at", 0)) > current
                )
                if isinstance(charge, dict):
                    self._set_attribute_in_transaction(
                        user_id, "omen_mirror_charge", None
                    )
                self.connection.commit()
                return {
                    "consumed": bool(valid),
                    "source": str(charge.get("source", "")) if valid else "",
                }
            except Exception:
                self.connection.rollback()
                raise

    def complete_artisan_commission(
        self, user_id: str, *, task_id: str, min_floor: int,
        item_costs: Mapping[str, int], fragment_cost: int, reputation_reward: int,
        omen_threshold: int = 0, omen_spent_at: float = 0.0,
        omen_charge_duration: int = 0,
    ) -> dict[str, Any]:
        """在同一事务中完成高难度委托并结算全部费用。"""
        user_id = str(user_id)
        fragment_cost, reputation_reward = int(fragment_cost), int(reputation_reward)
        if fragment_cost < 0 or reputation_reward <= 0:
            raise ValueError("invalid artisan commission")
        costs = {str(name): int(count) for name, count in item_costs.items() if int(count) > 0}
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                completed = list(dict.fromkeys(attributes.get("artisan_completed_tasks", [])))
                if str(task_id) in completed:
                    raise ValueError("artisan commission already completed")
                if int(attributes.get("rift_floor", 0)) < int(min_floor):
                    raise ValueError("artisan commission floor requirement not met")
                fragments_before = int(attributes.get("rift_fragments", 0))
                if fragments_before < fragment_cost:
                    raise ValueError("artisan commission fragments are insufficient")
                inventory = self.get_inventory(user_id)
                for item_name, count in costs.items():
                    if inventory.count(item_name) < count:
                        raise ValueError("artisan commission materials are insufficient")
                for item_name, count in costs.items():
                    for _ in range(count):
                        inventory.remove(item_name)
                completed.append(str(task_id))
                reputation_before = int(attributes.get("anran_reputation", 0))
                reputation_after = reputation_before + reputation_reward
                fragments_after = fragments_before - fragment_cost
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory)],
                )
                self._set_attribute_in_transaction(user_id, "artisan_completed_tasks", completed)
                self._set_attribute_in_transaction(user_id, "anran_reputation", reputation_after)
                self._set_attribute_in_transaction(user_id, "rift_fragments", fragments_after)
                for item_name, count in costs.items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'artisan_commission',?)",
                        (
                            user_id, f"inventory:{item_name}", -count,
                            inventory.count(item_name), self._encode({"task_id": str(task_id)}),
                        ),
                    )
                if fragment_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'rift_fragments',?,?, 'artisan_commission',?)",
                        (
                            user_id, -fragment_cost, fragments_after,
                            self._encode({"task_id": str(task_id)}),
                        ),
                    )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'anran_reputation',?,?, 'artisan_commission',?)",
                    (
                        user_id, reputation_reward, reputation_after,
                        self._encode({"task_id": str(task_id)}),
                    ),
                )
                omen_heat = self._record_omen_artisan_spend_in_transaction(
                    user_id,
                    fragment_cost=fragment_cost,
                    spent_at=float(omen_spent_at),
                    threshold=int(omen_threshold),
                    charge_duration=int(omen_charge_duration),
                )
                self.connection.commit()
                return {
                    "task_id": str(task_id), "reputation": reputation_after,
                    "rift_fragments": fragments_after, "completed_tasks": completed,
                    "omen_heat": omen_heat,
                }
            except Exception:
                self.connection.rollback()
                raise

    def advance_rift_lens_commission(
        self, user_id: str, *, contribution_date: str, min_floor: int,
        stages: Iterable[Mapping[str, Any]],
        omen_threshold: int = 0, omen_spent_at: float = 0.0,
        omen_charge_duration: int = 0,
    ) -> dict[str, Any]:
        """支付一次当天透镜修复阶段的费用并保存进度。"""
        user_id, contribution_date = str(user_id), str(contribution_date)
        normalized_stages = []
        for stage in stages:
            normalized_stages.append({
                "fragment_cost": int(stage.get("fragment_cost", 0)),
                "item_costs": {
                    str(name): int(count)
                    for name, count in dict(stage.get("item_costs", {})).items()
                    if int(count) > 0
                },
            })
        if (
            not contribution_date
            or int(min_floor) <= 0
            or not normalized_stages
            or any(stage["fragment_cost"] < 0 for stage in normalized_stages)
        ):
            raise ValueError("invalid rift lens commission")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                inventory_before = self.get_inventory(user_id)
                if "裂隙透视镜" not in inventory_before:
                    raise ValueError("rift lens is missing")
                if bool(attributes.get("rift_lens_upgraded", False)):
                    raise ValueError("rift lens is already upgraded")
                if int(attributes.get("rift_floor", 0)) < int(min_floor):
                    raise ValueError("rift lens commission floor requirement not met")
                progress_record = copy.deepcopy(dict(
                    attributes.get("rift_lens_commission", {})
                ))
                progress = int(progress_record.get("progress", 0))
                if progress >= len(normalized_stages):
                    raise ValueError("rift lens commission is already complete")
                if str(progress_record.get("last_date", "")) == contribution_date:
                    raise ValueError("rift lens commission already advanced today")

                stage = normalized_stages[progress]
                fragments_before = int(attributes.get("rift_fragments", 0))
                if fragments_before < stage["fragment_cost"]:
                    raise ValueError("rift lens commission fragments are insufficient")
                inventory_after = list(inventory_before)
                for item_name, count in stage["item_costs"].items():
                    if inventory_after.count(item_name) < count:
                        raise ValueError("rift lens commission materials are insufficient")
                    for _ in range(count):
                        inventory_after.remove(item_name)
                fragments_after = fragments_before - stage["fragment_cost"]
                progress_after = progress + 1
                completed = progress_after == len(normalized_stages)
                progress_after_record = {
                    "progress": progress_after,
                    "last_date": contribution_date,
                }

                self.connection.execute(
                    "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                )
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [
                        (user_id, index, item)
                        for index, item in enumerate(inventory_after)
                    ],
                )
                self._set_attribute_in_transaction(
                    user_id, "rift_fragments", fragments_after
                )
                self._set_attribute_in_transaction(
                    user_id, "rift_lens_commission", progress_after_record
                )
                if completed:
                    self._set_attribute_in_transaction(
                        user_id, "rift_lens_upgraded", True
                    )
                for item_name, count in stage["item_costs"].items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'rift_lens_commission',?)",
                        (
                            user_id,
                            f"inventory:{item_name}",
                            -count,
                            inventory_after.count(item_name),
                            self._encode({
                                "stage": progress_after,
                                "total_stages": len(normalized_stages),
                            }),
                        ),
                    )
                if stage["fragment_cost"]:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'rift_fragments',?,?, 'rift_lens_commission',?)",
                        (
                            user_id,
                            -stage["fragment_cost"],
                            fragments_after,
                            self._encode({
                                "stage": progress_after,
                                "total_stages": len(normalized_stages),
                            }),
                        ),
                    )
                omen_heat = self._record_omen_artisan_spend_in_transaction(
                    user_id,
                    fragment_cost=stage["fragment_cost"],
                    spent_at=float(omen_spent_at),
                    threshold=int(omen_threshold),
                    charge_duration=int(omen_charge_duration),
                )
                self.connection.commit()
                return {
                    "progress": progress_after,
                    "total_stages": len(normalized_stages),
                    "completed": completed,
                    "fragment_cost": stage["fragment_cost"],
                    "item_costs": stage["item_costs"],
                    "rift_fragments": fragments_after,
                    "omen_heat": omen_heat,
                }
            except Exception:
                self.connection.rollback()
                raise

    def charge_rift_lens(
        self, user_id: str, *, reduction_percent: int,
        item_costs: Mapping[str, int], fragment_cost: int, charged_at: float,
        omen_threshold: int = 0, omen_charge_duration: int = 0,
    ) -> dict[str, Any]:
        """消耗所选材料组合，为后续一次遭遇准备效果。"""
        user_id = str(user_id)
        reduction_percent, fragment_cost = (
            int(reduction_percent), int(fragment_cost)
        )
        costs = {
            str(name): int(count)
            for name, count in item_costs.items()
            if int(count) > 0
        }
        if reduction_percent not in {10, 20, 30, 40, 50} or fragment_cost < 0:
            raise ValueError("invalid rift lens charge")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                inventory_before = self.get_inventory(user_id)
                if "裂隙透视镜" not in inventory_before:
                    raise ValueError("rift lens is missing")
                if not bool(attributes.get("rift_lens_upgraded", False)):
                    raise ValueError("rift lens is not upgraded")
                if isinstance(attributes.get("rift_lens_charge"), dict):
                    raise ValueError("rift lens charge is already armed")
                fragments_before = int(attributes.get("rift_fragments", 0))
                if fragments_before < fragment_cost:
                    raise ValueError("rift lens charge fragments are insufficient")
                inventory_after = list(inventory_before)
                for item_name, count in costs.items():
                    if inventory_after.count(item_name) < count:
                        raise ValueError("rift lens charge materials are insufficient")
                    for _ in range(count):
                        inventory_after.remove(item_name)
                fragments_after = fragments_before - fragment_cost
                charge = {
                    "reduction_percent": reduction_percent,
                    "charged_at": float(charged_at),
                }
                self.connection.execute(
                    "DELETE FROM user_inventory WHERE user_id=?", (user_id,)
                )
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [
                        (user_id, index, item)
                        for index, item in enumerate(inventory_after)
                    ],
                )
                self._set_attribute_in_transaction(
                    user_id, "rift_fragments", fragments_after
                )
                self._set_attribute_in_transaction(
                    user_id, "rift_lens_charge", charge
                )
                for item_name, count in costs.items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'rift_lens_charge',?)",
                        (
                            user_id,
                            f"inventory:{item_name}",
                            -count,
                            inventory_after.count(item_name),
                            self._encode({
                                "reduction_percent": reduction_percent
                            }),
                        ),
                    )
                if fragment_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'rift_fragments',?,?, 'rift_lens_charge',?)",
                        (
                            user_id,
                            -fragment_cost,
                            fragments_after,
                            self._encode({
                                "reduction_percent": reduction_percent
                            }),
                        ),
                    )
                omen_heat = self._record_omen_artisan_spend_in_transaction(
                    user_id,
                    fragment_cost=fragment_cost,
                    spent_at=float(charged_at),
                    threshold=int(omen_threshold),
                    charge_duration=int(omen_charge_duration),
                )
                self.connection.commit()
                return {
                    "reduction_percent": reduction_percent,
                    "item_costs": costs,
                    "fragment_cost": fragment_cost,
                    "rift_fragments": fragments_after,
                    "charge": charge,
                    "omen_heat": omen_heat,
                }
            except Exception:
                self.connection.rollback()
                raise

    def purchase_artisan_blueprint(
        self, user_id: str, *, target_item: str, blueprint_item: str,
        reputation_cost: int,
    ) -> dict[str, Any]:
        """消耗持久化声望，发放配方道具。"""
        user_id, reputation_cost = str(user_id), int(reputation_cost)
        if reputation_cost <= 0:
            raise ValueError("invalid blueprint reputation cost")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                if str(target_item) in attributes.get("artisan_unlocked_recipes", []):
                    raise ValueError("artisan recipe already unlocked")
                reputation_before = int(attributes.get("anran_reputation", 0))
                if reputation_before < reputation_cost:
                    raise ValueError("artisan reputation is insufficient")
                inventory = self.get_inventory(user_id)
                if blueprint_item in inventory:
                    raise ValueError("artisan blueprint already owned")
                inventory.append(str(blueprint_item))
                reputation_after = reputation_before - reputation_cost
                self.connection.execute(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    (user_id, len(inventory) - 1, str(blueprint_item)),
                )
                self._set_attribute_in_transaction(user_id, "anran_reputation", reputation_after)
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'anran_reputation',?,?, 'artisan_blueprint_exchange',?)",
                    (
                        user_id, -reputation_cost, reputation_after,
                        self._encode({"target_item": str(target_item)}),
                    ),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,?,?,?, 'artisan_blueprint_exchange')",
                    (user_id, f"inventory:{blueprint_item}", 1, 1),
                )
                self.connection.commit()
                return {
                    "target_item": str(target_item), "blueprint_item": str(blueprint_item),
                    "reputation": reputation_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def learn_artisan_blueprint(
        self, user_id: str, *, target_item: str, blueprint_item: str,
    ) -> dict[str, Any]:
        """消耗配方道具并永久解锁锻造目标。"""
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                inventory = self.get_inventory(user_id)
                if blueprint_item not in inventory:
                    raise ValueError("artisan blueprint not found")
                attributes = self.get_attributes(user_id)
                unlocked = list(dict.fromkeys(attributes.get("artisan_unlocked_recipes", [])))
                if str(target_item) in unlocked:
                    raise ValueError("artisan recipe already unlocked")
                inventory.remove(blueprint_item)
                unlocked.append(str(target_item))
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory)],
                )
                self._set_attribute_in_transaction(user_id, "artisan_unlocked_recipes", unlocked)
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?, 'artisan_blueprint_learn',?)",
                    (
                        user_id, f"inventory:{blueprint_item}", -1,
                        inventory.count(blueprint_item),
                        self._encode({"target_item": str(target_item)}),
                    ),
                )
                self.connection.commit()
                return {"target_item": str(target_item), "unlocked_recipes": unlocked}
            except Exception:
                self.connection.rollback()
                raise

    def forge_artisan_recipe(
        self, user_id: str, *, target_item: str, base_item: str,
        allowed_base_items: Iterable[str], materials: Mapping[str, int],
        fish_cost: int, equipment_type: str,
        omen_charge_granted_at: float | None = None,
        omen_charge_duration: int = 0,
    ) -> dict[str, Any]:
        """在同一 SQLite 事务中消耗全部锻造材料并装备成品。"""
        user_id, fish_cost = str(user_id), int(fish_cost)
        allowed = {str(item) for item in allowed_base_items}
        costs = {str(name): int(count) for name, count in materials.items() if int(count) > 0}
        if base_item not in allowed or fish_cost < 0 or equipment_type not in {"weapon", "armor", "charm"}:
            raise ValueError("invalid artisan recipe")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("user does not exist")
                fish_before = int(row[0] or 0)
                if fish_before < fish_cost:
                    raise ValueError("artisan forge fish are insufficient")
                attributes = self.get_attributes(user_id)
                if str(target_item) not in set(attributes.get("artisan_unlocked_recipes", [])):
                    raise ValueError("artisan recipe is locked")
                inventory = self.get_inventory(user_id)
                equipment = copy.deepcopy(dict(attributes.get("nian_equipment", {})))
                if base_item in inventory:
                    inventory.remove(base_item)
                else:
                    base_slot = next(
                        (slot for slot, item in equipment.items() if item == base_item), None
                    )
                    if base_slot is None:
                        raise ValueError("artisan forge base item not found")
                    equipment[base_slot] = None
                for item_name, count in costs.items():
                    if inventory.count(item_name) < count:
                        raise ValueError("artisan forge materials are insufficient")
                for item_name, count in costs.items():
                    for _ in range(count):
                        inventory.remove(item_name)
                previous_equipped = equipment.get(equipment_type)
                if previous_equipped:
                    inventory.append(previous_equipped)
                equipment[equipment_type] = str(target_item)
                fish_after = fish_before - fish_cost
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (fish_after, user_id)
                )
                self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                self.connection.executemany(
                    "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                    [(user_id, index, item) for index, item in enumerate(inventory)],
                )
                self._set_attribute_in_transaction(user_id, "nian_equipment", equipment)
                omen_charge = None
                if omen_charge_granted_at is not None:
                    if int(omen_charge_duration) <= 0:
                        raise ValueError("invalid omen forge charge duration")
                    omen_charge = {
                        "granted_at": float(omen_charge_granted_at),
                        "expires_at": (
                            float(omen_charge_granted_at)
                            + int(omen_charge_duration)
                        ),
                        "source": "artisan_high_tier_forge",
                    }
                    self._set_attribute_in_transaction(
                        user_id, "omen_mirror_charge", omen_charge
                    )
                consumed = Counter(costs)
                consumed[base_item] += 1
                for item_name, count in consumed.items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'artisan_forge',?)",
                        (
                            user_id, f"inventory:{item_name}", -count,
                            inventory.count(item_name),
                            self._encode({"target_item": str(target_item)}),
                        ),
                    )
                if fish_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?, 'artisan_forge',?)",
                        (
                            user_id, -fish_cost, fish_after,
                            self._encode({"target_item": str(target_item)}),
                        ),
                    )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?, 'artisan_forge',?)",
                    (
                        user_id, f"equipment:{equipment_type}", 1, 1,
                        self._encode({"target_item": str(target_item)}),
                    ),
                )
                self.connection.commit()
                return {
                    "target_item": str(target_item), "fish_count": fish_after,
                    "inventory": inventory, "equipment": equipment,
                    "omen_mirror_charge": omen_charge,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_omen_talisman(
        self, user_id: str, *, action: str, inscription: str = "",
        talisman_ember_cost: int = 12, talisman_fragment_cost: int = 3000,
        inscription_ember_cost: int = 6,
        omen_threshold: int = 0, omen_spent_at: float = 0.0,
        omen_charge_duration: int = 0,
    ) -> dict[str, Any]:
        """在同一事务中制作、解锁或装备黯然刻痕。"""
        user_id, action, inscription = (
            str(user_id), str(action), str(inscription)
        )
        allowed = {"断群刻痕", "观伤刻痕", "余火刻痕"}
        if action not in {"craft", "unlock", "equip"}:
            raise ValueError("invalid omen talisman action")
        if action != "craft" and inscription not in allowed:
            raise ValueError("invalid omen inscription")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("user does not exist")
                attributes = self.get_attributes(user_id)
                owned = bool(attributes.get("omen_talisman_owned", False))
                unlocked = list(dict.fromkeys(
                    str(value)
                    for value in attributes.get("omen_inscriptions_unlocked", [])
                    if str(value) in allowed
                ))
                embers_before = int(attributes.get("omen_embers", 0))
                fragments_before = int(attributes.get("rift_fragments", 0))
                ember_cost = 0
                fragment_cost = 0

                if action == "craft":
                    if owned:
                        raise ValueError("omen talisman already owned")
                    ember_cost = int(talisman_ember_cost)
                    fragment_cost = int(talisman_fragment_cost)
                    owned = True
                elif action == "unlock":
                    if not owned:
                        raise ValueError("omen talisman is missing")
                    if inscription in unlocked:
                        raise ValueError("omen inscription already unlocked")
                    ember_cost = int(inscription_ember_cost)
                    unlocked.append(inscription)
                else:
                    if not owned or inscription not in unlocked:
                        raise ValueError("omen inscription is locked")

                embers_after = embers_before - ember_cost
                fragments_after = fragments_before - fragment_cost
                if embers_after < 0:
                    raise ValueError("omen embers are insufficient")
                if fragments_after < 0:
                    raise ValueError("rift fragments are insufficient")

                self._set_attribute_in_transaction(
                    user_id, "omen_talisman_owned", owned
                )
                self._set_attribute_in_transaction(
                    user_id, "omen_inscriptions_unlocked", unlocked
                )
                if action == "equip":
                    self._set_attribute_in_transaction(
                        user_id, "omen_active_inscription", inscription
                    )
                self._set_attribute_in_transaction(
                    user_id, "omen_embers", embers_after
                )
                self._set_attribute_in_transaction(
                    user_id, "rift_fragments", fragments_after
                )
                if ember_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'omen_embers',?,?, 'omen_talisman',?)",
                        (
                            user_id, -ember_cost, embers_after,
                            self._encode({"action": action, "inscription": inscription}),
                        ),
                    )
                if fragment_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'rift_fragments',?,?, 'omen_talisman',?)",
                        (
                            user_id, -fragment_cost, fragments_after,
                            self._encode({"action": action}),
                        ),
                    )
                omen_heat = self._record_omen_artisan_spend_in_transaction(
                    user_id,
                    fragment_cost=fragment_cost,
                    spent_at=float(omen_spent_at),
                    threshold=int(omen_threshold),
                    charge_duration=int(omen_charge_duration),
                )
                self.connection.commit()
                return {
                    "owned": owned, "unlocked": unlocked,
                    "active": (
                        inscription if action == "equip"
                        else str(attributes.get("omen_active_inscription", ""))
                    ),
                    "omen_embers": embers_after,
                    "rift_fragments": fragments_after,
                    "omen_heat": omen_heat,
                }
            except Exception:
                self.connection.rollback()
                raise

    def grant_achievement_with_rewards(
        self, user_id: str, achievement_name: str,
        reward_tiers: Mapping[int, Mapping[str, Any]],
    ) -> dict[str, Any]:
        """在同一事务中发放成就及新达到的全部里程碑奖励。"""
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attrs = self.get_attributes(user_id)
                achievements = list(attrs.get("achievements", []))
                newly_granted = achievement_name not in achievements
                if newly_granted:
                    achievements.append(achievement_name)
                claimed = list(attrs.get("claimed_achievement_rewards", []))
                total_fish = 0
                new_items: list[str] = []
                messages: list[str] = []
                for required_count, info in sorted(reward_tiers.items()):
                    if len(achievements) < int(required_count) or int(required_count) in claimed:
                        continue
                    if info.get("type") == "currency":
                        amount = int(info.get("value", 0))
                        total_fish += amount
                        messages.append(f"「{info.get('text', '')}」: {amount} 条小鱼干")
                    elif info.get("type") == "item":
                        count = int(info.get("count", 1))
                        new_items.extend([str(info.get("value"))] * count)
                        messages.append(f"「{info.get('text', '')}」: 【{info.get('value')}】x{count}")
                    claimed.append(int(required_count))
                if self.connection.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is None:
                    self.connection.execute("INSERT INTO users(id) VALUES (?)", (user_id,))
                if total_fish:
                    row = self.connection.execute("SELECT fish_count FROM users WHERE id=?", (user_id,)).fetchone()
                    before = int(row[0] or 0); after = before + total_fish
                    self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, user_id))
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (user_id, total_fish, after, "achievement_milestone", self._encode({"achievement": achievement_name})),
                    )
                if new_items:
                    inventory = self.get_inventory(user_id)
                    inventory.extend(new_items)
                    self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, item) for index, item in enumerate(inventory)],
                    )
                self.connection.executemany(
                    "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                    "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value," 
                    "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                    [
                        (user_id, "achievements", self._encode(achievements)),
                        (user_id, "claimed_achievement_rewards", self._encode(claimed)),
                    ],
                )
                self.connection.commit()
                return {
                    "granted": newly_granted, "messages": messages,
                    "fish": total_fish, "items": new_items,
                }
            except Exception:
                self.connection.rollback()
                raise

    def claim_daily_task_reward(
        self, user_id: str, today: str, required_count: int, reward: int
    ) -> int:
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attrs = self.get_attributes(user_id)
                tasks = copy.deepcopy(dict(attrs.get("daily_tasks", {})))
                if tasks.get("last_reset_date") != today:
                    raise ValueError("daily tasks are stale")
                if tasks.get("reward_claimed", False):
                    raise ValueError("daily reward already claimed")
                if len(tasks.get("completed_tasks", [])) < int(required_count):
                    raise ValueError("daily tasks incomplete")
                row = self.connection.execute("SELECT fish_count FROM users WHERE id=?", (user_id,)).fetchone()
                before = int(row[0] or 0) if row else 0
                after = before + int(reward)
                tasks["reward_claimed"] = True
                self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (after, user_id))
                self.connection.execute(
                    "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                    "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value," 
                    "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                    (user_id, "daily_tasks", self._encode(tasks)),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'fish_count',?,?,?,?)",
                    (user_id, int(reward), after, "daily_task_reward", self._encode({"date": today})),
                )
                self.connection.commit()
                return after
            except Exception:
                self.connection.rollback()
                raise

    def claim_global_flag(self, flag_name: str) -> bool:
        """将全服首次击杀标记从 false 改为 true，避免重复领取。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                record = self._document_by_logical_id("server_stats", "global_flags")
                if record:
                    doc_id, flags = record
                else:
                    doc_id = self._next_document_id("server_stats")
                    flags = {"id": "global_flags"}
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES ('server_stats',?,?)",
                        (doc_id, self._encode(flags)),
                    )
                if flags.get(flag_name, False):
                    self.connection.rollback()
                    return False
                flags[flag_name] = True
                self._write_document("server_stats", doc_id, flags)
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def claim_rift_observation_first_rewards(
        self, user_id: str, reward_candidates: Mapping[str, int]
    ) -> dict[str, Any]:
        """在同一事务中领取观测触发的全服首次奖励并增加小鱼干。"""
        user_id = str(user_id)
        candidates = {
            str(flag): int(reward)
            for flag, reward in dict(reward_candidates).items()
            if int(reward) >= 0
        }
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("user does not exist")

                record = self._document_by_logical_id(
                    "server_stats", "global_flags"
                )
                if record:
                    doc_id, flags = record
                else:
                    doc_id = self._next_document_id("server_stats")
                    flags = {"id": "global_flags"}
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) "
                        "VALUES ('server_stats',?,?)",
                        (doc_id, self._encode(flags)),
                    )

                claimed: list[str] = []
                bonus_fish = 0
                for flag, reward in candidates.items():
                    if flags.get(flag, False):
                        continue
                    flags[flag] = True
                    claimed.append(flag)
                    bonus_fish += reward

                fish_before = int(row[0] or 0)
                fish_after = fish_before + bonus_fish
                if claimed:
                    self._write_document("server_stats", doc_id, flags)
                if bonus_fish:
                    self.connection.execute(
                        "UPDATE users SET fish_count=? WHERE id=?",
                        (fish_after, user_id),
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger("
                        "user_id,asset_type,delta,balance_after,reason,metadata"
                        ") VALUES (?,'fish_count',?,?,?,?)",
                        (
                            user_id,
                            bonus_fish,
                            fish_after,
                            "rift_observation_first_reward",
                            self._encode({"claimed": claimed}),
                        ),
                    )
                self.connection.commit()
                return {
                    "claimed_first_rewards": claimed,
                    "bonus_fish": bonus_fish,
                    "fish_count": fish_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def update_player_and_rescue_home_stray(
        self, user_id: str, payload: Mapping[str, Any], known_columns: set[str], mood: str
    ) -> dict[str, Any]:
        """同时提交家园事件和宠物生命周期变动。"""
        user_id = str(user_id)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                self.update_player(user_id, payload, known_columns)
                living_count = int(self.connection.execute(
                    "SELECT COUNT(*) FROM niannian_pets WHERE status='living'"
                ).fetchone()[0])
                if living_count >= 2:
                    self.connection.commit()
                    return {"status": "capacity"}
                used_names = {row[0] for row in self.connection.execute(
                    "SELECT pet_name FROM niannian_pets"
                ).fetchall()}
                candidate_names = ["小灰", "小雨", "小橘", "阿白", "点点", "小团"]
                pet_name = next((name for name in candidate_names if name not in used_names),
                                f"小客{len(used_names) + 1}")
                item_key = f"home_stray_{len(used_names) + 1}"
                item_name = f"救助流浪猫“{pet_name}”"
                reason = f"{pet_name}在家门口挨饿，年年决定给它一个真正的家。"
                metadata = self._encode({
                    "event_type": "pet_rescue", "durable": True,
                    "pet_name": pet_name, "species": "流浪猫", "rescued_by": user_id,
                })
                cursor = self.connection.execute(
                    "INSERT INTO niannian_life_events(item_key,item_name,category,cost,decision_reason,mood,metadata) "
                    "VALUES (?,?,'宠物救助',0,?,?,?)",
                    (item_key, item_name, reason, str(mood), metadata),
                )
                event_id = int(cursor.lastrowid)
                self.connection.execute(
                    "INSERT INTO niannian_possessions(item_key,item_name,category,acquired_event_id,metadata) "
                    "VALUES (?,?,'宠物',?,?)", (item_key, item_name, event_id, metadata)
                )
                self.connection.execute(
                    "INSERT INTO niannian_pets(item_key,pet_name,species,last_care_date) "
                    "VALUES (?,?,'流浪猫',?)",
                    (item_key, pet_name, datetime.date.today().isoformat()),
                )
                self.connection.commit()
                return {"status": "adopted", "event_id": event_id,
                        "item_key": item_key, "pet_name": pet_name, "item_name": item_name}
            except Exception:
                self.connection.rollback()
                raise

    def adjust_fish(
        self, user_id: str, delta: int, reason: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> int:
        """以差额调整余额，不允许透支。消费与奖励不从旧快照计算绝对余额；BEGIN IMMEDIATE 将校验、更新和流水放在同一串行事务中。"""
        user_id, delta = str(user_id), int(delta)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                if row is None:
                    self.connection.execute("INSERT INTO users(id) VALUES (?)", (user_id,))
                    before = 0
                else:
                    before = int(row[0] or 0)
                after = before + delta
                if after < 0:
                    raise ValueError("insufficient fish balance")
                self.connection.execute(
                    "UPDATE users SET fish_count = ? WHERE id = ?", (after, user_id)
                )
                if delta:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (user_id, delta, after, str(reason), self._encode(metadata or {})),
                    )
                self.connection.commit()
                return after
            except Exception:
                self.connection.rollback()
                raise

    def commit_progression_operation(
        self,
        user_id: str,
        known_columns: set[str],
        *,
        consume_items: Mapping[str, int] | None = None,
        grant_items: Mapping[str, int] | None = None,
        fish_delta: int = 0,
        rift_fragments_delta: int = 0,
        updates: Mapping[str, Any] | None = None,
        expected_attributes: Mapping[str, Any] | None = None,
        reason: str = "progression_operation",
    ) -> dict[str, Any]:
        """统一结算跨系统成长操作。农场修复、时光之轮等长配方同时涉及背包、小鱼干、裂隙碎片和功能状态；在同一事务中校验与写入，避免重复提交造成部分扣款。"""
        user_id = str(user_id)
        consume = {
            str(name): int(quantity)
            for name, quantity in dict(consume_items or {}).items()
            if int(quantity) > 0
        }
        grants = {
            str(name): int(quantity)
            for name, quantity in dict(grant_items or {}).items()
            if int(quantity) > 0
        }
        fish_delta = int(fish_delta)
        rift_fragments_delta = int(rift_fragments_delta)
        payload = dict(updates or {})
        expected = copy.deepcopy(dict(expected_attributes or {}))

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if expected:
                    current_attributes = self.get_attributes(user_id)
                    for key, expected_value in expected.items():
                        if (
                            key not in current_attributes
                            or current_attributes[key] != expected_value
                        ):
                            raise ValueError(
                                f"concurrent progression state: {key}"
                            )
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    self.connection.execute("INSERT INTO users(id) VALUES (?)", (user_id,))
                    fish_before = 0
                else:
                    fish_before = int(row[0] or 0)
                fish_after = fish_before + fish_delta
                if fish_after < 0:
                    raise ValueError("insufficient fish balance")

                inventory = self.get_inventory(user_id)
                inventory_after = list(inventory)
                for item_name, quantity in consume.items():
                    if inventory_after.count(item_name) < quantity:
                        raise ValueError(f"insufficient item: {item_name}")
                    for _ in range(quantity):
                        inventory_after.remove(item_name)
                for item_name, quantity in grants.items():
                    inventory_after.extend([item_name] * quantity)

                fragment_row = self.connection.execute(
                    "SELECT value FROM user_attributes "
                    "WHERE user_id=? AND attribute_key='rift_fragments'",
                    (user_id,),
                ).fetchone()
                try:
                    fragments_before = int(json.loads(fragment_row[0])) if fragment_row else 0
                except (TypeError, ValueError):
                    fragments_before = 0
                fragments_after = fragments_before + rift_fragments_delta
                if fragments_after < 0:
                    raise ValueError("insufficient rift fragments")

                payload.update({
                    "inventory": inventory_after,
                    "fish_count": fish_after,
                    "rift_fragments": fragments_after,
                })
                self.update_player(user_id, payload, known_columns)
                self.connection.commit()
                return {
                    "inventory": inventory_after,
                    "fish_count": fish_after,
                    "rift_fragments": fragments_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def get_prayer_exchange_energy(
        self,
        user_id: str,
        *,
        capacity: int,
        recovery_seconds: int,
        now: float | None = None,
    ) -> dict[str, Any]:
        """读取玩家当前可用的祈愿盒能量。"""
        attributes = self.get_attributes(str(user_id))
        return prayer_exchange_energy_snapshot(
            attributes.get("prayer_exchange_energy"),
            attributes.get("prayer_exchange_energy_updated_at"),
            now=time.time() if now is None else float(now),
            capacity=capacity,
            recovery_seconds=recovery_seconds,
        )

    def commit_prayer_exchange(
        self,
        user_id: str,
        known_columns: set[str],
        *,
        consume_item: str,
        consume_quantity: int,
        reward_item: str,
        reward_quantity: int,
        energy_cost: int,
        energy_capacity: int,
        recovery_seconds: int,
        now: float | None = None,
        reason: str = "prayer_slip_exchange",
    ) -> dict[str, Any]:
        """在同一事务中恢复能量、消耗材料并发放祈愿札。"""
        user_id = str(user_id)
        consume_item = str(consume_item)
        reward_item = str(reward_item)
        consume_quantity = max(1, int(consume_quantity))
        reward_quantity = max(1, int(reward_quantity))
        energy_cost = max(1, int(energy_cost))
        energy_capacity = max(1, int(energy_capacity))
        recovery_seconds = max(1, int(recovery_seconds))
        now = time.time() if now is None else float(now)
        reason = str(reason)

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                energy = prayer_exchange_energy_snapshot(
                    attributes.get("prayer_exchange_energy"),
                    attributes.get("prayer_exchange_energy_updated_at"),
                    now=now,
                    capacity=energy_capacity,
                    recovery_seconds=recovery_seconds,
                )
                if int(energy["energy"]) < energy_cost:
                    self.connection.rollback()
                    return {
                        "status": "insufficient_energy",
                        **energy,
                        "energy_cost": energy_cost,
                    }

                inventory = self.get_inventory(user_id)
                if inventory.count(consume_item) < consume_quantity:
                    raise ValueError(f"insufficient item: {consume_item}")
                inventory_after = list(inventory)
                for _ in range(consume_quantity):
                    inventory_after.remove(consume_item)
                inventory_after.extend([reward_item] * reward_quantity)

                energy_after = int(energy["energy"]) - energy_cost
                energy_updated_at = float(energy["updated_at"])
                if int(energy["energy"]) >= energy_capacity:
                    energy_updated_at = now
                self.update_player(
                    user_id,
                    {
                        "inventory": inventory_after,
                        "prayer_exchange_energy": energy_after,
                        "prayer_exchange_energy_updated_at": energy_updated_at,
                    },
                    known_columns,
                )
                self.connection.commit()
                next_recovery_at = (
                    None
                    if energy_after >= energy_capacity
                    else energy_updated_at + recovery_seconds
                )
                return {
                    "status": "ok",
                    "inventory": inventory_after,
                    "energy": energy_after,
                    "updated_at": energy_updated_at,
                    "next_recovery_at": next_recovery_at,
                    "energy_cost": energy_cost,
                    "reason": reason,
                }
            except Exception:
                self.connection.rollback()
                raise

    def upgrade_tactical_analyzer(
        self,
        user_id: str,
        known_columns: set[str],
        *,
        analyzer_item: str,
        blueprint_item: str,
        required_floor: int,
        fish_cost: int,
        material_costs: Mapping[str, int],
    ) -> dict[str, Any]:
        """在同一事务中保留蓝图并完成一次性分析仪升级。"""
        user_id = str(user_id)
        fish_cost = max(0, int(fish_cost))
        materials = {
            str(name): int(quantity)
            for name, quantity in dict(material_costs).items()
            if int(quantity) > 0
        }
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("tactical analyzer owner does not exist")

                attributes = self.get_attributes(user_id)
                if bool(attributes.get("tactical_analyzer_upgraded", False)):
                    raise ValueError("tactical analyzer is already upgraded")
                if int(attributes.get("rift_floor", 0)) < int(required_floor):
                    raise ValueError("tactical analyzer floor requirement is not met")

                inventory_before = self.get_inventory(user_id)
                if str(analyzer_item) not in inventory_before:
                    raise ValueError("tactical analyzer is missing")
                if str(blueprint_item) not in inventory_before:
                    raise ValueError("tactical analyzer blueprint is missing")

                inventory_after = list(inventory_before)
                for item_name, quantity in materials.items():
                    if inventory_after.count(item_name) < quantity:
                        raise ValueError(f"insufficient item: {item_name}")
                    for _ in range(quantity):
                        inventory_after.remove(item_name)

                fish_before = int(row[0] or 0)
                if fish_before < fish_cost:
                    raise ValueError("insufficient fish balance")
                fish_after = fish_before - fish_cost
                self.update_player(
                    user_id,
                    {
                        "inventory": inventory_after,
                        "fish_count": fish_after,
                        "tactical_analyzer_upgraded": True,
                    },
                    known_columns,
                )
                self.connection.commit()
                return {
                    "inventory": inventory_after,
                    "fish_count": fish_after,
                    "tactical_analyzer_upgraded": True,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_scratch_card_operation(
        self,
        user_id: str,
        *,
        card_item: str,
        cards_bought: int = 0,
        cards_scratched: int = 0,
        price_per_card: int = 0,
        fish_reward: int = 0,
        item_rewards: Mapping[str, int] | None = None,
        outcome_sequence: Iterable[str] | None = None,
        biggest_fish_prize: int = 0,
        scratch_style: str = "普通",
    ) -> dict[str, Any]:
        """在同一事务中结算刮刮乐购买、开奖和账本记录。"""
        user_id = str(user_id)
        card_item = str(card_item)
        cards_bought = int(cards_bought)
        cards_scratched = int(cards_scratched)
        price_per_card = int(price_per_card)
        fish_reward = int(fish_reward)
        biggest_fish_prize = int(biggest_fish_prize)
        rewards = {
            str(name): int(quantity)
            for name, quantity in dict(item_rewards or {}).items()
            if int(quantity) > 0
        }
        outcomes = [str(outcome) for outcome in (outcome_sequence or [])]
        if (
            not card_item
            or cards_bought < 0
            or cards_scratched < 0
            or price_per_card < 0
            or fish_reward < 0
            or biggest_fish_prize < 0
            or cards_bought + cards_scratched <= 0
            or len(outcomes) != cards_scratched
        ):
            raise ValueError("invalid scratch card operation")

        purchase_cost = cards_bought * price_per_card
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("scratch card player does not exist")
                fish_before = int(row[0] or 0)
                if fish_before < purchase_cost:
                    raise ValueError("insufficient fish balance")

                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                inventory_after.extend([card_item] * cards_bought)
                if inventory_after.count(card_item) < cards_scratched:
                    raise ValueError("insufficient scratch cards")
                for _ in range(cards_scratched):
                    inventory_after.remove(card_item)
                for item_name, quantity in rewards.items():
                    inventory_after.extend([item_name] * quantity)

                attributes = self.get_attributes(user_id)
                stats_before = copy.deepcopy(
                    dict(attributes.get("scratch_card_stats") or {})
                )
                stats_after = copy.deepcopy(stats_before)
                stats_after["total_bought"] = (
                    int(stats_after.get("total_bought", 0)) + cards_bought
                )
                stats_after["total_scratched"] = (
                    int(stats_after.get("total_scratched", 0)) + cards_scratched
                )
                stats_after["total_spent"] = (
                    int(stats_after.get("total_spent", 0)) + purchase_cost
                )
                stats_after["total_fish_won"] = (
                    int(stats_after.get("total_fish_won", 0)) + fish_reward
                )
                stats_after["biggest_fish_prize"] = max(
                    int(stats_after.get("biggest_fish_prize", 0)),
                    biggest_fish_prize,
                )
                if cards_scratched:
                    stats_after["total_batches"] = (
                        int(stats_after.get("total_batches", 0)) + 1
                    )
                    style_counts = dict(stats_after.get("style_counts") or {})
                    style_counts[str(scratch_style)] = (
                        int(style_counts.get(str(scratch_style), 0))
                        + cards_scratched
                    )
                    stats_after["style_counts"] = style_counts

                outcome_counts = dict(stats_after.get("outcome_counts") or {})
                blank_streak = int(stats_after.get("blank_streak", 0))
                longest_blank_streak = int(
                    stats_after.get("longest_blank_streak", 0)
                )
                for outcome in outcomes:
                    outcome_counts[outcome] = int(
                        outcome_counts.get(outcome, 0)
                    ) + 1
                    if outcome == "nothing":
                        blank_streak += 1
                        longest_blank_streak = max(
                            longest_blank_streak, blank_streak
                        )
                    else:
                        blank_streak = 0
                stats_after["outcome_counts"] = outcome_counts
                stats_after["blank_streak"] = blank_streak
                stats_after["longest_blank_streak"] = longest_blank_streak

                fish_after_purchase = fish_before - purchase_cost
                fish_after = fish_after_purchase + fish_reward
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?",
                    (fish_after, user_id),
                )
                self._replace_inventory_in_transaction(
                    user_id, inventory_after
                )
                self._record_inventory_delta_in_transaction(
                    user_id,
                    inventory_before,
                    inventory_after,
                    "scratch_card_operation",
                )
                self._set_attribute_in_transaction(
                    user_id, "scratch_card_stats", stats_after
                )
                if purchase_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger("
                        "user_id,asset_type,delta,balance_after,reason,metadata"
                        ") VALUES (?,'fish_count',?,?,?,?)",
                        (
                            user_id,
                            -purchase_cost,
                            fish_after_purchase,
                            "scratch_card_purchase",
                            self._encode({
                                "cards": cards_bought,
                                "price_per_card": price_per_card,
                            }),
                        ),
                    )
                if fish_reward:
                    self.connection.execute(
                        "INSERT INTO asset_ledger("
                        "user_id,asset_type,delta,balance_after,reason,metadata"
                        ") VALUES (?,'fish_count',?,?,?,?)",
                        (
                            user_id,
                            fish_reward,
                            fish_after,
                            "scratch_card_prize",
                            self._encode({"cards": cards_scratched}),
                        ),
                    )
                self.connection.commit()
                return {
                    "fish_count": fish_after,
                    "inventory": inventory_after,
                    "purchase_cost": purchase_cost,
                    "stats_before": stats_before,
                    "stats": stats_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def create_bond_deposit(
        self,
        user_id: str,
        *,
        amount: int,
        start_time: float,
        due_time: float,
        interest_rate: float,
    ) -> dict[str, Any]:
        """在同一事务中创建玩家唯一的有效羁绊存款。"""
        user_id = str(user_id)
        amount = int(amount)
        start_time = float(start_time)
        due_time = float(due_time)
        interest_rate = float(interest_rate)
        if (
            amount <= 0
            or due_time <= start_time
            or interest_rate < 0
        ):
            raise ValueError("invalid bond deposit")

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("bond deposit player does not exist")
                fish_before = int(row[0] or 0)
                attributes = self.get_attributes(user_id)
                if list(attributes.get("bond_deposits") or []):
                    raise ValueError("bond deposit already active")
                if fish_before < amount:
                    raise ValueError("insufficient fish balance")

                deposit_record = {
                    "amount": amount,
                    "start_time": start_time,
                    "due_time": due_time,
                    "interest_rate": interest_rate,
                }
                fish_after = fish_before - amount
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?",
                    (fish_after, user_id),
                )
                self._set_attribute_in_transaction(
                    user_id, "bond_deposits", [deposit_record]
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger("
                    "user_id,asset_type,delta,balance_after,reason,metadata"
                    ") VALUES (?,'fish_count',?,?,?,?)",
                    (
                        user_id,
                        -amount,
                        fish_after,
                        "bond_deposit_start",
                        self._encode({"due_time": due_time}),
                    ),
                )
                self.connection.commit()
                return {
                    "fish_count": fish_after,
                    "deposit": deposit_record,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_matured_bond_deposits(
        self, user_id: str, *, current_time: float
    ) -> dict[str, Any]:
        """将到期的新旧羁绊存款转入银行，同一笔只处理一次。"""
        user_id = str(user_id)
        current_time = float(current_time)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT bank_savings FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("bond deposit player does not exist")
                try:
                    bank_savings = json.loads(row[0] or "{}")
                except (TypeError, ValueError):
                    bank_savings = {}
                if not isinstance(bank_savings, dict):
                    bank_savings = {}
                bank_before = int(bank_savings.get("balance", 0))

                attributes = self.get_attributes(user_id)
                active_deposits = list(
                    attributes.get("bond_deposits") or []
                )
                matured = []
                remaining = []
                for deposit in active_deposits:
                    if current_time >= float(
                        deposit.get("due_time", float("inf"))
                    ):
                        principal = int(deposit.get("amount", 0))
                        interest = int(
                            principal * float(deposit.get("interest_rate", 0))
                        )
                        settled = copy.deepcopy(deposit)
                        settled["principal"] = principal
                        settled["interest"] = interest
                        settled["refund_amount"] = principal + interest
                        matured.append(settled)
                    else:
                        remaining.append(deposit)

                total_refund = sum(
                    int(deposit["refund_amount"]) for deposit in matured
                )
                if matured:
                    bank_after = bank_before + total_refund
                    bank_savings["balance"] = bank_after
                    self.connection.execute(
                        "UPDATE users SET bank_savings=? WHERE id=?",
                        (self._encode(bank_savings), user_id),
                    )
                    self._set_attribute_in_transaction(
                        user_id, "bond_deposits", remaining
                    )
                    self.connection.execute(
                        "INSERT INTO asset_ledger("
                        "user_id,asset_type,delta,balance_after,reason,metadata"
                        ") VALUES (?,'bank_balance',?,?,?,?)",
                        (
                            user_id,
                            total_refund,
                            bank_after,
                            "bond_deposit_maturity",
                            self._encode({"deposit_count": len(matured)}),
                        ),
                    )
                else:
                    bank_after = bank_before
                self.connection.commit()
                return {
                    "matured": matured,
                    "remaining": remaining,
                    "total_refund": total_refund,
                    "bank_balance": bank_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def equip_item(
        self, user_id: str, item_name: str, equipment_type: str
    ) -> dict[str, Any]:
        """将背包道具放入装备槽，不使用过期快照覆盖数据。"""
        user_id = str(user_id)
        item_name = str(item_name)
        equipment_type = str(equipment_type)
        if not item_name or equipment_type not in {"weapon", "armor", "charm"}:
            raise ValueError("invalid equipment request")

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM users WHERE id=?", (user_id,)
                ).fetchone() is None:
                    raise ValueError("equipment player does not exist")

                inventory_before = self.get_inventory(user_id)
                if item_name not in inventory_before:
                    raise ValueError("equipment item is missing")

                attributes = self.get_attributes(user_id)
                equipment = copy.deepcopy(
                    dict(attributes.get("nian_equipment") or {})
                )
                previous_item = equipment.get(equipment_type)

                inventory_after = list(inventory_before)
                inventory_after.remove(item_name)
                if previous_item:
                    inventory_after.append(str(previous_item))
                equipment[equipment_type] = item_name

                self._replace_inventory_in_transaction(user_id, inventory_after)
                self._set_attribute_in_transaction(
                    user_id, "nian_equipment", equipment
                )
                self._record_inventory_delta_in_transaction(
                    user_id,
                    inventory_before,
                    inventory_after,
                    "equip_item",
                )
                self.connection.commit()
                return {
                    "equipped_item": item_name,
                    "equipment_type": equipment_type,
                    "previous_item": previous_item,
                    "inventory": inventory_after,
                    "equipment": equipment,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_farm_pet_feed(
        self,
        user_id: str,
        *,
        pet_name: str,
        expected_farm_state: Mapping[str, Any],
        food_item: str | None = None,
        today: str | None = None,
    ) -> dict[str, Any]:
        """在同一事务中消耗农场饲料并完成宠物每日照料。"""
        user_id = str(user_id)
        pet_name = str(pet_name)
        food_item = str(food_item) if food_item else None
        interaction_date = str(
            today or datetime.date.today().isoformat()
        )
        if not pet_name:
            raise ValueError("living pet not found")

        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                attributes = self.get_attributes(user_id)
                farm_state = copy.deepcopy(
                    dict(attributes.get("farm_state") or {})
                )
                if farm_state != dict(expected_farm_state):
                    raise ValueError("concurrent progression state: farm_state")

                pet_row = self.connection.execute(
                    "SELECT item_key,pet_name,species,health,happiness,adopted_at "
                    "FROM niannian_pets WHERE pet_name=? AND status='living'",
                    (pet_name,),
                ).fetchone()
                if pet_row is None:
                    raise ValueError("living pet not found")
                (
                    item_key,
                    saved_name,
                    species,
                    health_before,
                    happiness_before,
                    adopted_at,
                ) = pet_row
                health_after = min(100, int(health_before) + 6)
                happiness_after = min(100, int(happiness_before) + 5)

                try:
                    self.connection.execute(
                        "INSERT INTO niannian_pet_interactions("
                        "interaction_date,user_id,item_key,action,"
                        "health_before,health_after,happiness_before,happiness_after"
                        ") VALUES (?,?,?,?,?,?,?,?)",
                        (
                            interaction_date,
                            user_id,
                            item_key,
                            "feed",
                            int(health_before),
                            health_after,
                            int(happiness_before),
                            happiness_after,
                        ),
                    )
                except sqlite3.IntegrityError as error:
                    raise ValueError(
                        "pet interaction already used today"
                    ) from error

                inventory_before = self.get_inventory(user_id)
                if food_item:
                    if food_item not in inventory_before:
                        raise ValueError("farm pet food is missing")
                    inventory_after = list(inventory_before)
                    inventory_after.remove(food_item)
                    self._replace_inventory_in_transaction(
                        user_id, inventory_after
                    )
                    self._record_inventory_delta_in_transaction(
                        user_id,
                        inventory_before,
                        inventory_after,
                        "farm_pet_feed",
                    )
                    source = food_item
                else:
                    reserve = int(farm_state.get("pet_feed_reserve", 0))
                    if reserve <= 0:
                        raise ValueError("farm pet feed reserve is empty")
                    farm_state["pet_feed_reserve"] = reserve - 1
                    self._set_attribute_in_transaction(
                        user_id, "farm_state", farm_state
                    )
                    source = "farm_reserve"

                self.connection.execute(
                    "UPDATE niannian_pets SET health=?,happiness=?,"
                    "last_care_date=? WHERE item_key=? AND status='living'",
                    (
                        health_after,
                        happiness_after,
                        interaction_date,
                        item_key,
                    ),
                )
                self.connection.commit()
                return {
                    "item_key": item_key,
                    "pet_name": saved_name,
                    "species": species,
                    "action": "feed",
                    "health": health_after,
                    "happiness": happiness_after,
                    "adopted_at": adopted_at,
                    "interaction_date": interaction_date,
                    "source": source,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_home_visitor(
        self,
        user_id: str,
        *,
        expected_date: str,
        expected_visitor_id: str,
        consume_items: Mapping[str, int] | None = None,
        grant_items: Mapping[str, int] | None = None,
        fish_cost: int = 0,
        recipe_pages: int = 0,
    ) -> dict[str, Any]:
        """每天只结算一次家园访客礼物交换。"""
        user_id = str(user_id)
        expected_date = str(expected_date)
        expected_visitor_id = str(expected_visitor_id)
        fish_cost = max(0, int(fish_cost))
        recipe_pages = max(0, int(recipe_pages))
        consume = {
            str(name): int(quantity)
            for name, quantity in dict(consume_items or {}).items()
            if int(quantity) > 0
        }
        grants = {
            str(name): int(quantity)
            for name, quantity in dict(grant_items or {}).items()
            if int(quantity) > 0
        }
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("home visitor player does not exist")
                fish_before = int(row[0] or 0)

                housing_row = self.connection.execute(
                    "SELECT value FROM user_attributes "
                    "WHERE user_id=? AND attribute_key='housing'",
                    (user_id,),
                ).fetchone()
                try:
                    housing = json.loads(housing_row[0]) if housing_row else {}
                except (TypeError, ValueError):
                    housing = {}
                visitor_state = dict(housing.get("home_visitor") or {})
                if (
                    str(visitor_state.get("date", "")) != expected_date
                    or str(visitor_state.get("visitor_id", ""))
                    != expected_visitor_id
                ):
                    raise ValueError("home visitor state changed")
                if visitor_state.get("interacted"):
                    self.connection.rollback()
                    return {"status": "already_interacted"}

                fish_after = fish_before - fish_cost
                if fish_after < 0:
                    raise ValueError("insufficient fish balance")
                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                for item_name, quantity in consume.items():
                    if inventory_after.count(item_name) < quantity:
                        raise ValueError(f"insufficient item: {item_name}")
                    for _ in range(quantity):
                        inventory_after.remove(item_name)
                for item_name, quantity in grants.items():
                    inventory_after.extend([item_name] * quantity)

                visitor_state["interacted"] = True
                housing["home_visitor"] = visitor_state
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?",
                    (fish_after, user_id),
                )
                self._replace_inventory_in_transaction(user_id, inventory_after)
                self._set_attribute_in_transaction(user_id, "housing", housing)
                if recipe_pages:
                    self.connection.execute(
                        "INSERT OR IGNORE INTO cooking_profiles(user_id) VALUES (?)",
                        (user_id,),
                    )
                    self.connection.execute(
                        "UPDATE cooking_profiles SET recipe_pages=recipe_pages+?,"
                        "updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                        (recipe_pages, user_id),
                    )
                    page_balance = int(self.connection.execute(
                        "SELECT recipe_pages FROM cooking_profiles WHERE user_id=?",
                        (user_id,),
                    ).fetchone()[0])
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'cooking:recipe_pages',?,?,'home_visitor',?)",
                        (
                            user_id, recipe_pages, page_balance,
                            self._encode({
                                "date": expected_date,
                                "visitor_id": expected_visitor_id,
                            }),
                        ),
                    )
                self._record_inventory_delta_in_transaction(
                    user_id,
                    inventory_before,
                    inventory_after,
                    "home_visitor",
                )
                if fish_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?, 'home_visitor',?)",
                        (
                            user_id,
                            -fish_cost,
                            fish_after,
                            self._encode({
                                "date": expected_date,
                                "visitor_id": expected_visitor_id,
                            }),
                        ),
                    )
                self.connection.commit()
                return {
                    "status": "settled",
                    "fish_count": fish_after,
                    "inventory": inventory_after,
                    "housing": housing,
                    "recipe_pages": recipe_pages,
                }
            except Exception:
                self.connection.rollback()
                raise

    def _runtime_state_in_transaction(self) -> dict[str, Any]:
        row = self.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()
        try:
            state = json.loads(row[0] or "{}") if row else {}
        except (TypeError, ValueError):
            state = {}
        return state if isinstance(state, dict) else {}

    def _write_runtime_state_in_transaction(
        self, runtime: Mapping[str, Any]
    ) -> None:
        self.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (self._encode(dict(runtime)),),
        )

    def _replace_inventory_in_transaction(
        self, user_id: str, inventory: Iterable[str]
    ) -> None:
        values = list(inventory)
        self.connection.execute(
            "DELETE FROM user_inventory WHERE user_id=?", (str(user_id),)
        )
        self.connection.executemany(
            "INSERT INTO user_inventory(user_id,position,item_name) "
            "VALUES (?,?,?)",
            [
                (str(user_id), position, item_name)
                for position, item_name in enumerate(values)
            ],
        )

    def _record_inventory_delta_in_transaction(
        self,
        user_id: str,
        before: Iterable[str],
        after: Iterable[str],
        reason: str,
    ) -> None:
        before_counts, after_counts = Counter(before), Counter(after)
        for item_name in sorted(set(before_counts) | set(after_counts)):
            delta = after_counts[item_name] - before_counts[item_name]
            if delta:
                self.connection.execute(
                    "INSERT INTO asset_ledger"
                    "(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,?,?,?,?)",
                    (
                        str(user_id),
                        f"inventory:{item_name}",
                        delta,
                        after_counts[item_name],
                        str(reason),
                    ),
                )

    def settle_acheron_summon(
        self,
        user_id: str,
        *,
        now: float,
        boss: Mapping[str, Any],
        cost: Mapping[str, Any],
        required_floor: int,
        required_item: str,
    ) -> dict[str, Any]:
        """在同一事务中支付召唤费用并生成首领。"""
        user_id, now = str(user_id), float(now)
        consume = {
            str(name): int(quantity)
            for name, quantity in dict(cost.get("items", {})).items()
            if int(quantity) > 0
        }
        fish_cost = max(0, int(cost.get("fish", 0)))
        fragment_cost = max(0, int(cost.get("rift_fragments", 0)))
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("acheron summoner does not exist")
                runtime = self._runtime_state_in_transaction()
                live = dict(runtime.get("time_wheel_acheron") or {})
                if (
                    live.get("active")
                    and now < float(live.get("expires_at", 0) or 0)
                ):
                    raise ValueError("acheron is already active")

                attributes = self.get_attributes(user_id)
                if int(attributes.get("rift_floor", 0)) < int(required_floor):
                    raise ValueError("acheron floor requirement is not met")
                inventory_before = self.get_inventory(user_id)
                if str(required_item) not in inventory_before:
                    raise ValueError("acheron discovery requirement is not met")
                inventory_after = list(inventory_before)
                for item_name, quantity in consume.items():
                    if inventory_after.count(item_name) < quantity:
                        raise ValueError(f"insufficient item: {item_name}")
                    for _ in range(quantity):
                        inventory_after.remove(item_name)

                fish_before = int(row[0] or 0)
                fragments_before = int(attributes.get("rift_fragments", 0))
                if fish_before < fish_cost:
                    raise ValueError("insufficient fish balance")
                if fragments_before < fragment_cost:
                    raise ValueError("insufficient rift fragments")
                fish_after = fish_before - fish_cost
                fragments_after = fragments_before - fragment_cost

                committed_boss = copy.deepcopy(dict(boss))
                committed_boss["revision"] = 0
                runtime["time_wheel_acheron"] = committed_boss
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?",
                    (fish_after, user_id),
                )
                self._set_attribute_in_transaction(
                    user_id, "rift_fragments", fragments_after
                )
                self._replace_inventory_in_transaction(
                    user_id, inventory_after
                )
                self._write_runtime_state_in_transaction(runtime)
                self._record_inventory_delta_in_transaction(
                    user_id,
                    inventory_before,
                    inventory_after,
                    "acheron_summon",
                )
                if fish_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'fish_count',?,?, 'acheron_summon')",
                        (user_id, -fish_cost, fish_after),
                    )
                if fragment_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'rift_fragments',?,?, 'acheron_summon')",
                        (user_id, -fragment_cost, fragments_after),
                    )
                self.connection.commit()
                return {
                    "boss": committed_boss,
                    "inventory": inventory_after,
                    "fish_count": fish_after,
                    "rift_fragments": fragments_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_acheron_attack(
        self,
        user_id: str,
        *,
        now: float,
        expected_spawned_at: float,
        expected_revision: int,
        proposed_boss: Mapping[str, Any],
        consume_items: Mapping[str, int] | None,
        fragment_cost: int,
        base_cooldown: float,
        next_cooldown: float,
    ) -> dict[str, Any]:
        """校验首领版本和当前资产后提交攻击。"""
        user_id, now = str(user_id), float(now)
        expected_spawned_at = float(expected_spawned_at)
        expected_revision = int(expected_revision)
        fragment_cost = max(0, int(fragment_cost))
        base_cooldown = max(0.0, float(base_cooldown))
        next_cooldown = max(0.0, float(next_cooldown))
        consume = {
            str(name): int(quantity)
            for name, quantity in dict(consume_items or {}).items()
            if int(quantity) > 0
        }
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                runtime = self._runtime_state_in_transaction()
                live = dict(runtime.get("time_wheel_acheron") or {})
                if (
                    float(live.get("spawned_at", -1) or -1)
                    != expected_spawned_at
                    or int(live.get("revision", 0)) != expected_revision
                ):
                    raise ValueError("acheron state changed")
                if not live.get("active") or live.get("victory"):
                    raise ValueError("acheron is not active")
                if now >= float(live.get("expires_at", 0) or 0):
                    raise ValueError("acheron has expired")
                last_attack = float(
                    dict(live.get("last_attacks") or {}).get(user_id, 0) or 0
                )
                cooldown_until = float(
                    dict(live.get("attack_cooldowns") or {}).get(
                        user_id, last_attack + base_cooldown
                    )
                    or 0
                )
                if now < cooldown_until:
                    raise ValueError("acheron attack cooldown is active")

                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                for item_name, quantity in consume.items():
                    if inventory_after.count(item_name) < quantity:
                        raise ValueError(f"insufficient item: {item_name}")
                    for _ in range(quantity):
                        inventory_after.remove(item_name)
                attributes = self.get_attributes(user_id)
                fragments_before = int(attributes.get("rift_fragments", 0))
                if fragments_before < fragment_cost:
                    raise ValueError("insufficient rift fragments")
                fragments_after = fragments_before - fragment_cost

                committed_boss = copy.deepcopy(dict(proposed_boss))
                if (
                    float(committed_boss.get("spawned_at", -1) or -1)
                    != expected_spawned_at
                ):
                    raise ValueError("acheron proposal does not match encounter")
                damage_before = int(
                    dict(live.get("damages") or {}).get(user_id, 0)
                )
                damage_after = int(
                    dict(committed_boss.get("damages") or {}).get(user_id, 0)
                )
                if damage_after <= damage_before:
                    raise ValueError("acheron attack has no damage")
                committed_boss.setdefault("last_attacks", {})[user_id] = now
                committed_boss.setdefault("attack_cooldowns", {})[user_id] = (
                    now + next_cooldown
                )
                committed_boss["revision"] = expected_revision + 1
                runtime["time_wheel_acheron"] = committed_boss

                self._set_attribute_in_transaction(
                    user_id, "rift_fragments", fragments_after
                )
                self._replace_inventory_in_transaction(
                    user_id, inventory_after
                )
                self._write_runtime_state_in_transaction(runtime)
                self._record_inventory_delta_in_transaction(
                    user_id,
                    inventory_before,
                    inventory_after,
                    "acheron_attack",
                )
                if fragment_cost:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason) "
                        "VALUES (?,'rift_fragments',?,?, 'acheron_attack')",
                        (user_id, -fragment_cost, fragments_after),
                    )
                self.connection.commit()
                return {
                    "boss": committed_boss,
                    "inventory": inventory_after,
                    "rift_fragments": fragments_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_acheron_claim(
        self,
        user_id: str,
        *,
        expected_spawned_at: float,
        required_score: int,
        time_sand_item: str,
        time_sand_quantity: int,
        component_item: str,
    ) -> dict[str, Any]:
        """校验并发放单次零时巨像遭遇奖励。"""
        user_id = str(user_id)
        expected_spawned_at = float(expected_spawned_at)
        required_score = max(0, int(required_score))
        time_sand_quantity = max(0, int(time_sand_quantity))
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                runtime = self._runtime_state_in_transaction()
                boss = dict(runtime.get("time_wheel_acheron") or {})
                if (
                    float(boss.get("spawned_at", -1) or -1)
                    != expected_spawned_at
                    or not boss.get("victory")
                ):
                    raise ValueError("acheron reward is unavailable")
                claimed = list(boss.get("claimed") or [])
                if user_id in claimed:
                    raise ValueError("acheron reward already claimed")
                damages = dict(boss.get("damages") or {})
                scores = dict(boss.get("scores") or {})
                damage = int(damages.get(user_id, 0))
                score = int(scores.get(user_id, damage))
                if score < required_score:
                    raise ValueError("acheron contribution is insufficient")

                inventory_before = self.get_inventory(user_id)
                inventory_after = list(inventory_before)
                first_component = str(component_item) not in inventory_after
                if first_component:
                    inventory_after.append(str(component_item))
                inventory_after.extend(
                    [str(time_sand_item)] * time_sand_quantity
                )
                claimed.append(user_id)
                boss["claimed"] = claimed
                boss["revision"] = int(boss.get("revision", 0)) + 1
                runtime["time_wheel_acheron"] = boss
                self._replace_inventory_in_transaction(
                    user_id, inventory_after
                )
                self._write_runtime_state_in_transaction(runtime)
                self._record_inventory_delta_in_transaction(
                    user_id,
                    inventory_before,
                    inventory_after,
                    "acheron_reward",
                )
                self.connection.commit()
                return {
                    "boss": boss,
                    "inventory": inventory_after,
                    "first_component": first_component,
                    "score": score,
                    "damage": damage,
                }
            except Exception:
                self.connection.rollback()
                raise

    def expire_acheron(
        self, *, expected_spawned_at: float, now: float
    ) -> dict[str, Any]:
        """关闭过期遭遇，不覆盖更新的召唤记录。"""
        expected_spawned_at, now = float(expected_spawned_at), float(now)
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                runtime = self._runtime_state_in_transaction()
                boss = dict(runtime.get("time_wheel_acheron") or {})
                if (
                    float(boss.get("spawned_at", -1) or -1)
                    != expected_spawned_at
                ):
                    raise ValueError("acheron state changed")
                if (
                    boss.get("active")
                    and now >= float(boss.get("expires_at", 0) or 0)
                ):
                    boss["active"] = False
                    boss["expired"] = True
                    boss["revision"] = int(boss.get("revision", 0)) + 1
                    runtime["time_wheel_acheron"] = boss
                    self._write_runtime_state_in_transaction(runtime)
                self.connection.commit()
                return copy.deepcopy(boss)
            except Exception:
                self.connection.rollback()
                raise

    def _group_document_in_transaction(self, group_id: str) -> tuple[int, dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT doc_id, data FROM document_records WHERE table_name = 'groups'"
        ).fetchall()
        for row in rows:
            value = json.loads(row[1])
            if str(value.get("id")) == str(group_id):
                return int(row[0]), value
        raise ValueError(f"group investment state not found: {group_id}")

    def invest_in_group(
        self, user_id: str, group_id: str, amount: int,
        expected_phase: int, project_name: str, target: int,
        tier_rules: Mapping[int, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """同时提交投资扣款、群进度和累计投资额。"""
        user_id, group_id, amount = str(user_id), str(group_id), int(amount)
        if amount <= 0:
            raise ValueError("investment amount must be positive")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT fish_count FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                if row is None or int(row[0] or 0) < amount:
                    raise ValueError("insufficient fish balance")
                before = int(row[0] or 0)
                doc_id, group = self._group_document_in_transaction(group_id)
                if int(group.get("investment_stage", 1)) != int(expected_phase):
                    raise ValueError("investment phase changed")

                investments = dict(group.get("investments") or {})
                raw_progress = investments.get(project_name)
                if isinstance(raw_progress, int):
                    progress = {"total": raw_progress, "contributors": {}}
                elif isinstance(raw_progress, dict):
                    progress = copy.deepcopy(raw_progress)
                else:
                    progress = {"total": 0, "contributors": {}}
                contributors = dict(progress.get("contributors") or {})
                before_total = int(progress.get("total", 0))
                if before_total >= int(target):
                    raise ValueError("investment target reached")
                if amount > int(target) - before_total:
                    raise ValueError("investment exceeds remaining target")
                current_total = before_total + amount
                personal_total = int(contributors.get(user_id, 0)) + amount
                contributors[user_id] = personal_total
                progress.update(total=current_total, contributors=contributors)
                investments[project_name] = progress
                group["investments"] = investments

                lifetime_row = self.connection.execute(
                    "SELECT value FROM user_attributes WHERE user_id=? AND attribute_key='lifetime_investment'",
                    (user_id,),
                ).fetchone()
                lifetime_total = (int(json.loads(lifetime_row[0])) if lifetime_row else 0) + amount

                attrs = self.get_attributes(user_id)
                claimed_rewards = copy.deepcopy(dict(attrs.get("claimed_investment_rewards", {})))
                lifetime_claimed = set(claimed_rewards.get("_lifetime", []))
                for old_tiers in claimed_rewards.values():
                    if isinstance(old_tiers, list):
                        lifetime_claimed.update(old_tiers)
                reward_fish = 0
                reward_items: list[str] = []
                reward_buffs: list[dict[str, Any]] = []
                milestone_bonuses: list[str] = []
                for threshold, tier_info in sorted((tier_rules or {}).items()):
                    if lifetime_total < int(threshold) or int(threshold) in lifetime_claimed:
                        continue
                    reward = dict(tier_info["reward"])
                    if reward["type"] == "currency":
                        reward_fish += int(reward["value"])
                    elif reward["type"] == "item":
                        item_name, quantity = reward["value"]
                        reward_items.extend([item_name] * int(quantity))
                    elif reward["type"] == "item_bundle":
                        for item_name, quantity in reward["value"]:
                            reward_items.extend([item_name] * int(quantity))
                    elif reward["type"] == "buff":
                        reward_buffs.append({
                            "name": reward["value"]["name"],
                            "expires_at": time.time() + int(reward["value"]["duration"]),
                        })
                    lifetime_claimed.add(int(threshold))
                    milestone_bonuses.append(
                        f"🎉 贡献达到 {threshold}！获得里程碑奖励:【{reward['desc']}】"
                    )
                if milestone_bonuses:
                    claimed_rewards["_lifetime"] = sorted(lifetime_claimed)
                    self.connection.execute(
                        "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                        "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value," 
                        "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                        (user_id, "claimed_investment_rewards", self._encode(claimed_rewards)),
                    )
                if reward_items:
                    inventory = self.get_inventory(user_id)
                    inventory.extend(reward_items)
                    self.connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
                    self.connection.executemany(
                        "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
                        [(user_id, index, item) for index, item in enumerate(inventory)],
                    )
                if reward_buffs:
                    self.connection.execute(
                        "INSERT OR IGNORE INTO user_buff_state(user_id,revision) VALUES (?,0)", (user_id,)
                    )
                    buffs = list(self.get_buffs(user_id)) + reward_buffs
                    self._replace_rows(user_id, buffs)
                    self.connection.execute(
                        "UPDATE user_buff_state SET revision=revision+1 WHERE user_id=?", (user_id,)
                    )

                after_invest = before - amount
                after = after_invest + reward_fish
                self.connection.execute(
                    "UPDATE users SET fish_count=? WHERE id=?", (after, user_id)
                )
                self.connection.execute(
                    "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                    "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value, "
                    "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                    (user_id, "lifetime_investment", self._encode(lifetime_total)),
                )
                self.connection.execute(
                    "UPDATE document_records SET data=?, revision=revision+1, updated_at=CURRENT_TIMESTAMP "
                    "WHERE table_name='groups' AND doc_id=?",
                    (self._encode(group), doc_id),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,'fish_count',?,?,?,?)",
                    (user_id, -amount, after_invest, "group_investment",
                     self._encode({"group_id": group_id, "phase": expected_phase, "project": project_name})),
                )
                if reward_fish:
                    self.connection.execute(
                        "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?,?,?)",
                        (user_id, reward_fish, after, "investment_milestone_reward",
                         self._encode({"lifetime_total": lifetime_total})),
                    )
                self.connection.commit()
                return {
                    "current_total": current_total,
                    "personal_total": personal_total,
                    "lifetime_total": lifetime_total,
                    "milestone_bonuses": milestone_bonuses,
                    "reward_fish": reward_fish,
                    "reward_items": reward_items,
                }
            except Exception:
                self.connection.rollback()
                raise

    def complete_group_investment(
        self, group_id: str, expected_phase: int, project_name: str,
        target: int, blessing: Mapping[str, Any],
    ) -> bool:
        """群投资阶段只推进一次，重复完成请求不重复执行。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                doc_id, group = self._group_document_in_transaction(str(group_id))
                if int(group.get("investment_stage", 1)) != int(expected_phase):
                    self.connection.rollback()
                    return False
                investments = dict(group.get("investments") or {})
                progress = investments.get(project_name) or {}
                total = int(progress if isinstance(progress, int) else progress.get("total", 0))
                if total < int(target):
                    self.connection.rollback()
                    return False
                buffs = list(group.get("active_buffs") or [])
                if not any(isinstance(value, dict) and value.get("name") == blessing.get("name") for value in buffs):
                    buffs.append(copy.deepcopy(dict(blessing)))
                if isinstance(progress, dict):
                    progress = copy.deepcopy(progress)
                    progress["completed"] = True
                    investments[project_name] = progress
                group.update(
                    investment_stage=int(expected_phase) + 1,
                    investments=investments,
                    active_buffs=buffs,
                    shrine_buff_votes={},
                    shrine_vote_stage=min(int(expected_phase) + 1, 2),
                )
                self.connection.execute(
                    "UPDATE document_records SET data=?, revision=revision+1, updated_at=CURRENT_TIMESTAMP "
                    "WHERE table_name='groups' AND doc_id=?",
                    (self._encode(group), doc_id),
                )
                self.connection.commit()
                return True
            except Exception:
                self.connection.rollback()
                raise

    def settle_group_investment_dividends(
        self, group_id: str, expected_phase: int, project_name: str,
        settlement_key: str, dividend_rate: float,
        tier_rules: Mapping[int, Mapping[str, Any]],
    ) -> dict[str, Any] | None:
        """在同一事务中发放群每周分红，避免重复领取。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                doc_id, group = self._group_document_in_transaction(str(group_id))
                if int(group.get("investment_stage", 1)) != int(expected_phase):
                    self.connection.rollback()
                    return None
                settlements = dict(group.get("investment_dividend_settlements") or {})
                if settlements.get(project_name) == str(settlement_key):
                    self.connection.rollback()
                    return None
                progress = (group.get("investments") or {}).get(project_name) or {}
                if not isinstance(progress, dict):
                    self.connection.rollback()
                    return None
                total = int(progress.get("total", 0))
                contributors = dict(progress.get("contributors") or {})
                pool = int(total * float(dividend_rate))
                if total <= 0 or pool <= 0 or not contributors:
                    self.connection.rollback()
                    return None

                awards: list[dict[str, Any]] = []
                for user_id, raw_personal in contributors.items():
                    user_id, personal = str(user_id), int(raw_personal)
                    title, bonus_multiplier = "无", 1.0
                    for threshold, rule in sorted(tier_rules.items(), reverse=True):
                        if personal >= int(threshold):
                            title = str(rule["title"])
                            bonus_multiplier = 1.0 + float(rule["bonus"])
                            break
                    dividend = int(pool * (personal / total) * bonus_multiplier)
                    row = self.connection.execute(
                        "SELECT fish_count FROM users WHERE id=?", (user_id,)
                    ).fetchone()
                    if row is None:
                        self.connection.execute("INSERT INTO users(id) VALUES (?)", (user_id,))
                        before = 0
                    else:
                        before = int(row[0] or 0)
                    after = before + dividend
                    if dividend:
                        self.connection.execute(
                            "UPDATE users SET fish_count=? WHERE id=?", (after, user_id)
                        )
                        self.connection.execute(
                            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
                            "VALUES (?,'fish_count',?,?,?,?)",
                            (user_id, dividend, after, "weekly_investment_dividend",
                             self._encode({"group_id": str(group_id), "project": project_name,
                                           "settlement": str(settlement_key)})),
                        )
                    self.connection.execute(
                        "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                        "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value, "
                        "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                        (user_id, "investment_title", self._encode(title)),
                    )
                    awards.append({
                        "user_id": user_id, "personal_amount": personal,
                        "title": title, "bonus_multiplier": bonus_multiplier,
                        "dividend": dividend, "balance_after": after,
                    })

                settlements[project_name] = str(settlement_key)
                group["investment_dividend_settlements"] = settlements
                self.connection.execute(
                    "UPDATE document_records SET data=?, revision=revision+1, updated_at=CURRENT_TIMESTAMP "
                    "WHERE table_name='groups' AND doc_id=?",
                    (self._encode(group), doc_id),
                )
                self.connection.commit()
                return {"total_investment": total, "dividend_pool": pool, "awards": awards}
            except Exception:
                self.connection.rollback()
                raise

    def cast_group_investment_vote(
        self, group_id: str, user_id: str, expected_phase: int, vote_id: str,
    ) -> tuple[bool, str | None]:
        """记录每位玩家的一票，并保留其他玩家的并发投票。"""
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                doc_id, group = self._group_document_in_transaction(str(group_id))
                if int(group.get("investment_stage", 1)) != int(expected_phase):
                    raise ValueError("investment phase changed")
                votes = copy.deepcopy(dict(group.get("shrine_buff_votes") or {}))
                for existing_id, data in votes.items():
                    if str(user_id) in data.get("voters", []):
                        self.connection.rollback()
                        return False, str(existing_id)
                entry = votes.setdefault(str(vote_id), {"votes": 0, "voters": []})
                entry["votes"] = int(entry.get("votes", 0)) + 1
                entry.setdefault("voters", []).append(str(user_id))
                group["shrine_buff_votes"] = votes
                group["shrine_vote_stage"] = int(expected_phase)
                self.connection.execute(
                    "UPDATE document_records SET data=?, revision=revision+1, updated_at=CURRENT_TIMESTAMP "
                    "WHERE table_name='groups' AND doc_id=?",
                    (self._encode(group), doc_id),
                )
                self.connection.commit()
                return True, None
            except Exception:
                self.connection.rollback()
                raise

    def transfer_fish(self, sender_id: str, recipient_id: str, amount: int, received: int,
                      sender_attributes: Mapping[str, Any], vault_profit: int = 0,
                      vault_source: str = "转账手续费") -> None:
        """同时提交双方余额、交易信息、小金库税收和流水。"""
        sender_id, recipient_id = str(sender_id), str(recipient_id)
        amount, received, vault_profit = int(amount), int(received), int(vault_profit)
        if amount <= 0 or received < 0 or vault_profit < 0 or received + vault_profit > amount:
            raise ValueError("invalid transfer amounts")
        if sender_id == recipient_id:
            raise ValueError("cannot transfer to the same user")
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                sender = self.connection.execute("SELECT fish_count FROM users WHERE id=?", (sender_id,)).fetchone()
                recipient = self.connection.execute("SELECT fish_count FROM users WHERE id=?", (recipient_id,)).fetchone()
                if sender is None or int(sender[0] or 0) < amount:
                    raise ValueError("insufficient sender balance")
                if recipient is None:
                    self.connection.execute("INSERT INTO users(id) VALUES (?)", (recipient_id,))
                sender_before = int(sender[0] or 0)
                recipient_before = int(recipient[0] or 0) if recipient else 0
                sender_after, recipient_after = sender_before - amount, recipient_before + received
                self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (sender_after, sender_id))
                self.connection.execute("UPDATE users SET fish_count=? WHERE id=?", (recipient_after, recipient_id))
                if sender_attributes:
                    self.connection.executemany(
                        "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
                        "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value, "
                        "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
                        [(sender_id, key, self._encode(value)) for key, value in sender_attributes.items()],
                    )
                self.connection.executemany(
                    "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason) "
                    "VALUES (?,'fish_count',?,?,?)",
                    [(sender_id, -amount, sender_after, "player_transfer_out"),
                     (recipient_id, received, recipient_after, "player_transfer_in")],
                )
                if vault_profit:
                    row = self.connection.execute("SELECT data FROM server_stats WHERE id='niannian_vault_core'").fetchone()
                    state = ServerStateRepository._decode(row[0]) if row else {}
                    balance = int(state.get("niannian_piggy_bank", 0)) + vault_profit
                    sources = dict(state.get("niannian_piggy_bank_sources", {}))
                    sources[vault_source] = int(sources.get(vault_source, 0)) + vault_profit
                    state.update(niannian_piggy_bank=balance, niannian_piggy_bank_sources=sources)
                    self.connection.execute(
                        "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?) "
                        "ON CONFLICT(id) DO UPDATE SET data=excluded.data", (ServerStateRepository._encode(state),)
                    )
                    self.connection.execute("INSERT INTO vault_ledger(delta,balance_after,source) VALUES (?,?,?)",
                                            (vault_profit, balance, vault_source))
                self.connection.commit()
            except Exception:
                self.connection.rollback()
                raise

    @staticmethod
    def _encode(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

    def _replace_rows(self, user_id: str, buffs: Iterable[Any]) -> None:
        self.connection.execute("DELETE FROM user_buffs WHERE user_id = ?", (user_id,))
        self.connection.executemany(
            "INSERT INTO user_buffs(user_id, position, payload) VALUES (?, ?, ?)",
            [(user_id, index, self._encode(buff)) for index, buff in enumerate(buffs)],
        )

    def get_buffs(self, user_id: str) -> VersionedBuffList:
        user_id = str(user_id)
        with self._lock:
            state = self.connection.execute(
                "SELECT revision FROM user_buff_state WHERE user_id = ?", (user_id,)
            ).fetchone()
            revision = int(state[0]) if state else 0
            rows = self.connection.execute(
                "SELECT payload FROM user_buffs WHERE user_id = ? ORDER BY position", (user_id,)
            ).fetchall()
            return VersionedBuffList((json.loads(row[0]) for row in rows), revision=revision)

    def replace_buffs(self, user_id: str, buffs: Iterable[Any], expected_revision: int) -> int:
        """只有快照版本仍是当前版本时才允许替换。"""
        user_id = str(user_id)
        with self._lock, self.connection:
            self.connection.execute(
                "INSERT OR IGNORE INTO user_buff_state(user_id, revision) VALUES (?, 0)", (user_id,)
            )
            cursor = self.connection.execute(
                "UPDATE user_buff_state SET revision = revision + 1 "
                "WHERE user_id = ? AND revision = ?",
                (user_id, expected_revision),
            )
            if cursor.rowcount != 1:
                current = self.connection.execute(
                    "SELECT revision FROM user_buff_state WHERE user_id = ?", (user_id,)
                ).fetchone()[0]
                raise ConcurrentBuffUpdate(
                    f"stale active_buffs write for user {user_id}: expected {expected_revision}, current {current}"
                )
            self._replace_rows(user_id, buffs)
            return expected_revision + 1

    def mutate_buffs(self, user_id: str, mutation) -> VersionedBuffList:
        """在同一 SQLite 事务中读取、修改并写回。"""
        user_id = str(user_id)
        with self._lock, self.connection:
            current = self.get_buffs(user_id)
            mutation(current)
            new_revision = self.replace_buffs(user_id, current, current.revision)
            return VersionedBuffList(current, revision=new_revision)

    def close(self) -> None:
        self.connection.close()
