"""结构化聊天、互动与分层记忆的 SQLite 仓储。"""
from __future__ import annotations

import json
import time
from collections.abc import Iterable, Mapping
from typing import Any

from .sqlite_store import SQLiteStore


def should_log_chat_message(message: str) -> bool:
    text = str(message or "").strip()
    return bool(text) and not text.startswith("/")


class InteractionRepository:
    def __init__(self, store: SQLiteStore):
        self.store = store

    def record_chat_event(self, event: Mapping[str, Any]) -> int:
        event_key = str(event.get("event_key", ""))
        if not event_key:
            raise ValueError("chat event key is required")
        if not should_log_chat_message(str(event.get("message_text", ""))):
            return 0
        with self.store._lock, self.store.connection:
            self.store.connection.execute(
                "INSERT OR IGNORE INTO chat_events"
                "(event_key,platform_message_id,group_id,user_id,display_name,"
                "message_text,segments,reply_to_message_id,mentioned_user_ids,created_ts) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    event_key, str(event.get("platform_message_id", "")),
                    str(event.get("group_id", "")), str(event.get("user_id", "")),
                    str(event.get("display_name", "")), str(event.get("message_text", "")),
                    self.store._encode(list(event.get("segments") or [])),
                    str(event.get("reply_to_message_id", "")),
                    self.store._encode([str(uid) for uid in event.get("mentioned_user_ids") or []]),
                    float(event.get("created_ts", time.time())),
                ),
            )
            row = self.store.connection.execute(
                "SELECT event_id FROM chat_events WHERE event_key=?", (event_key,)
            ).fetchone()
            return int(row[0])

    def list_chat_events(
        self, *, group_id: str | None = None, user_id: str | None = None,
        since_ts: float = 0.0, after_event_id: int = 0, limit: int = 5000,
    ) -> list[dict[str, Any]]:
        clauses = ["created_ts>=?", "event_id>?"]
        values: list[Any] = [float(since_ts), int(after_event_id)]
        if group_id is not None:
            clauses.append("group_id=?")
            values.append(str(group_id))
        if user_id is not None:
            clauses.append("user_id=?")
            values.append(str(user_id))
        values.append(max(1, min(int(limit), 10000)))
        with self.store._lock:
            rows = self.store.connection.execute(
                "SELECT * FROM chat_events WHERE " + " AND ".join(clauses)
                + " ORDER BY event_id LIMIT ?", values,
            ).fetchall()
        result = []
        for row in rows:
            value = dict(row)
            value["segments"] = json.loads(value.get("segments") or "[]")
            value["mentioned_user_ids"] = json.loads(value.get("mentioned_user_ids") or "[]")
            result.append(value)
        return result

    def prune_chat_events(self, older_than_ts: float) -> int:
        with self.store._lock, self.store.connection:
            result = self.store.connection.execute(
                "DELETE FROM chat_events WHERE created_ts<?", (float(older_than_ts),)
            )
            return int(result.rowcount)

    def get_profiles(self, user_ids: Iterable[str | int]) -> dict[str, str]:
        requested = list(dict.fromkeys(str(uid) for uid in user_ids))
        if not requested:
            return {}
        placeholders = ",".join("?" for _ in requested)
        columns = {
            row[1] for row in self.store.connection.execute("PRAGMA table_info(users)")
        }
        if "user_profile" not in columns:
            return {uid: "" for uid in requested}
        with self.store._lock:
            rows = self.store.connection.execute(
                f"SELECT id,user_profile FROM users WHERE id IN ({placeholders})", requested,
            ).fetchall()
        result = {uid: "" for uid in requested}
        for row in rows:
            result[str(row[0])] = str(row[1] or "")
        return result

    def record_interaction(
        self, group_id: str | int, user_id: str | int, display_name: str,
        interaction_type: str, *, created_ts: float | None = None,
    ) -> int:
        interaction_time = time.time() if created_ts is None else float(created_ts)
        with self.store._lock, self.store.connection:
            cursor = self.store.connection.execute(
                "INSERT INTO interaction_events"
                "(group_id,user_id,display_name,interaction_type,created_ts) "
                "VALUES (?,?,?,?,?)",
                (str(group_id), str(user_id), str(display_name),
                 str(interaction_type), interaction_time),
            )
            return int(cursor.lastrowid)

    def latest_interaction(self, group_id: str | int) -> dict[str, Any] | None:
        with self.store._lock:
            row = self.store.connection.execute(
                "SELECT * FROM interaction_events WHERE group_id=? "
                "ORDER BY created_ts DESC,interaction_id DESC LIMIT 1",
                (str(group_id),),
            ).fetchone()
        return dict(row) if row else None

    def add_memory(
        self, user_id: str | int, group_id: str | int, memory_kind: str,
        content: str, *, source: str, source_event_id: str = "",
        importance: int = 50, confidence: float = 1.0,
        expires_ts: float | None = None, permanent: bool = False,
        created_ts: float | None = None,
    ) -> int:
        memory_time = time.time() if created_ts is None else float(created_ts)
        with self.store._lock, self.store.connection:
            if str(source) == "profile_compression":
                self.store.connection.execute(
                    "UPDATE memory_records SET expires_ts=? WHERE user_id=? "
                    "AND source='profile_compression' AND permanent=0 "
                    "AND (expires_ts IS NULL OR expires_ts>?)",
                    (memory_time, str(user_id), memory_time),
                )
            cursor = self.store.connection.execute(
                "INSERT INTO memory_records"
                "(user_id,group_id,memory_kind,content,source,source_event_id,"
                "importance,confidence,expires_ts,permanent,created_ts) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (str(user_id), str(group_id), str(memory_kind), str(content),
                 str(source), str(source_event_id), max(0, min(100, int(importance))),
                 max(0.0, min(1.0, float(confidence))), expires_ts,
                 int(bool(permanent)), memory_time),
            )
            return int(cursor.lastrowid)

    def recall_memories(
        self, user_id: str | int, group_id: str | int | None = None, *,
        now: float | None = None, limit: int = 12,
    ) -> list[dict[str, Any]]:
        current_time = time.time() if now is None else float(now)
        clauses = ["user_id=?", "(permanent=1 OR expires_ts IS NULL OR expires_ts>?)"]
        values: list[Any] = [str(user_id), current_time]
        if group_id is not None:
            clauses.append("(group_id='' OR group_id=?)")
            values.append(str(group_id))
        values.append(max(1, min(int(limit), 100)))
        with self.store._lock:
            rows = self.store.connection.execute(
                "SELECT * FROM memory_records WHERE " + " AND ".join(clauses)
                + " ORDER BY permanent DESC,importance DESC,created_ts DESC LIMIT ?",
                values,
            ).fetchall()
        return [dict(row) for row in rows]

    def get_memory_cursor(self, user_id: str | int) -> int:
        with self.store._lock:
            row = self.store.connection.execute(
                "SELECT last_chat_event_id FROM memory_cursors WHERE user_id=?",
                (str(user_id),),
            ).fetchone()
        return int(row[0]) if row else 0

    def set_memory_cursor(self, user_id: str | int, event_id: int) -> None:
        with self.store._lock, self.store.connection:
            self.store.connection.execute(
                "INSERT INTO memory_cursors(user_id,last_chat_event_id,updated_ts) "
                "VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "last_chat_event_id=MAX(memory_cursors.last_chat_event_id,excluded.last_chat_event_id),"
                "updated_ts=excluded.updated_ts",
                (str(user_id), int(event_id), time.time()),
            )

    def pending_memory_users(self) -> list[str]:
        with self.store._lock:
            rows = self.store.connection.execute(
                "SELECT DISTINCT events.user_id FROM chat_events events "
                "LEFT JOIN memory_cursors cursors ON cursors.user_id=events.user_id "
                "WHERE events.event_id>COALESCE(cursors.last_chat_event_id,0) "
                "ORDER BY events.user_id"
            ).fetchall()
        return [str(row[0]) for row in rows]

    def update_profile_if_matches(
        self, user_id: str | int, expected_profile: str, new_profile: str,
    ) -> bool:
        columns = {
            row[1] for row in self.store.connection.execute("PRAGMA table_info(users)")
        }
        if "user_profile" not in columns:
            return False
        with self.store._lock, self.store.connection:
            result = self.store.connection.execute(
                "UPDATE users SET user_profile=? WHERE id=? AND COALESCE(user_profile,'')=?",
                (str(new_profile), str(user_id), str(expected_profile)),
            )
            return result.rowcount == 1
