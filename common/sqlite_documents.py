"""非玩家文档的 SQLite 仓储。接口保留原有查询用法，持久化只使用 SQLite；旧 JSON 数据由单独迁移工具导入。"""
from __future__ import annotations

import copy
import datetime
import json
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any


class Document(dict):
    def __init__(self, value: Mapping[str, Any], doc_id: int):
        super().__init__(copy.deepcopy(dict(value)))
        self.doc_id = doc_id


class Predicate:
    def __init__(self, function: Callable[[Mapping[str, Any]], bool]):
        self.function = function

    def __call__(self, document: Mapping[str, Any]) -> bool:
        try:
            return bool(self.function(document))
        except (KeyError, TypeError, ValueError, AttributeError):
            return False

    def __and__(self, other: "Predicate") -> "Predicate":
        return Predicate(lambda document: self(document) and other(document))

    def __or__(self, other: "Predicate") -> "Predicate":
        return Predicate(lambda document: self(document) or other(document))

    def __invert__(self) -> "Predicate":
        return Predicate(lambda document: not self(document))


class Query:
    def __init__(self, path: tuple[str, ...] = ()):
        self.path = path

    def __getattr__(self, key: str) -> "Query":
        if key.startswith("_"):
            raise AttributeError(key)
        return Query(self.path + (key,))

    def __getitem__(self, key: str) -> "Query":
        return Query(self.path + (str(key),))

    def _value(self, document: Mapping[str, Any]) -> Any:
        value: Any = document
        for key in self.path:
            value = value[key]
        return value

    def _compare(self, operation) -> Predicate:
        return Predicate(lambda document: operation(self._value(document)))

    def __eq__(self, other: Any) -> Predicate:  # type: ignore[override]
        return self._compare(lambda value: value == other)

    def __ne__(self, other: Any) -> Predicate:  # type: ignore[override]
        return self._compare(lambda value: value != other)

    def __lt__(self, other: Any) -> Predicate:
        return self._compare(lambda value: value < other)

    def __le__(self, other: Any) -> Predicate:
        return self._compare(lambda value: value <= other)

    def __gt__(self, other: Any) -> Predicate:
        return self._compare(lambda value: value > other)

    def __ge__(self, other: Any) -> Predicate:
        return self._compare(lambda value: value >= other)

    def exists(self) -> Predicate:
        return Predicate(lambda document: self._exists(document))

    def _exists(self, document: Mapping[str, Any]) -> bool:
        try:
            self._value(document)
            return True
        except (KeyError, TypeError):
            return False

    def one_of(self, values: Iterable[Any]) -> Predicate:
        choices = tuple(values)
        return self._compare(lambda value: value in choices)

    def test(self, function: Callable[..., bool], *args: Any) -> Predicate:
        return self._compare(lambda value: function(value, *args))


class SQLiteTable:
    def __init__(self, store: "SQLiteDocumentStore", name: str):
        self.store = store
        self.name = name

    def _rows(self) -> list[Document]:
        rows = self.store.connection.execute(
            "SELECT doc_id, data FROM document_records WHERE table_name = ? ORDER BY doc_id", (self.name,)
        ).fetchall()
        return [Document(json.loads(row[1]), int(row[0])) for row in rows]

    def all(self) -> list[Document]:
        with self.store.lock:
            return self._rows()

    def search(self, condition: Predicate) -> list[Document]:
        return [document for document in self.all() if condition(document)]

    def get(self, condition: Predicate | None = None, *, doc_id: int | None = None) -> Document | None:
        if doc_id is not None:
            with self.store.lock:
                row = self.store.connection.execute(
                    "SELECT data FROM document_records WHERE table_name = ? AND doc_id = ?",
                    (self.name, int(doc_id)),
                ).fetchone()
                return Document(json.loads(row[0]), int(doc_id)) if row else None
        if condition is None:
            raise TypeError("get() requires a condition or doc_id")
        return next(iter(self.search(condition)), None)

    def contains(self, condition: Predicate | None = None, *, doc_id: int | None = None) -> bool:
        return self.get(condition, doc_id=doc_id) is not None

    def insert(self, document: Mapping[str, Any]) -> int:
        payload = self.store.encode(document)
        with self.store.lock, self.store.connection:
            next_id = int(self.store.connection.execute(
                "SELECT COALESCE(MAX(doc_id), 0) + 1 FROM document_records WHERE table_name = ?",
                (self.name,),
            ).fetchone()[0])
            self.store.connection.execute(
                "INSERT INTO document_records(table_name, doc_id, data) VALUES (?, ?, ?)",
                (self.name, next_id, payload),
            )
            return next_id

    def update(
        self,
        fields: Mapping[str, Any] | Callable[[dict[str, Any]], None],
        condition: Predicate | None = None,
        *,
        doc_ids: Iterable[int] | None = None,
    ) -> list[int]:
        selected = set(int(value) for value in doc_ids) if doc_ids is not None else None
        changed: list[int] = []
        with self.store.lock, self.store.connection:
            for document in self._rows():
                if selected is not None and document.doc_id not in selected:
                    continue
                if selected is None and condition is not None and not condition(document):
                    continue
                if selected is None and condition is None:
                    continue
                value = dict(document)
                if callable(fields):
                    fields(value)
                else:
                    value.update(copy.deepcopy(dict(fields)))
                self.store.connection.execute(
                    "UPDATE document_records SET data = ?, revision = revision + 1, updated_at = CURRENT_TIMESTAMP "
                    "WHERE table_name = ? AND doc_id = ?",
                    (self.store.encode(value), self.name, document.doc_id),
                )
                changed.append(document.doc_id)
        return changed

    def upsert(self, document: Mapping[str, Any], condition: Predicate) -> list[int]:
        with self.store.lock:
            existing = self.search(condition)
            if existing:
                return self.update(document, doc_ids=[value.doc_id for value in existing])
            return [self.insert(document)]

    def remove(
        self, condition: Predicate | None = None, *, doc_ids: Iterable[int] | None = None
    ) -> list[int]:
        selected = set(int(value) for value in doc_ids) if doc_ids is not None else None
        removed: list[int] = []
        with self.store.lock, self.store.connection:
            for document in self._rows():
                if selected is not None:
                    match = document.doc_id in selected
                else:
                    match = condition(document) if condition is not None else False
                if match:
                    self.store.connection.execute(
                        "DELETE FROM document_records WHERE table_name = ? AND doc_id = ?",
                        (self.name, document.doc_id),
                    )
                    removed.append(document.doc_id)
        return removed


class SQLiteDocumentStore:
    def __init__(self, database: str | Path):
        self.lock = threading.RLock()
        self.connection = sqlite3.connect(str(database), check_same_thread=False)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        with self.connection:
            self.connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS document_records (
                    table_name TEXT NOT NULL,
                    doc_id INTEGER NOT NULL,
                    data TEXT NOT NULL CHECK(json_valid(data)),
                    revision INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (table_name, doc_id)
                );
                CREATE INDEX IF NOT EXISTS idx_document_records_table
                    ON document_records(table_name, doc_id);
                CREATE TABLE IF NOT EXISTS data_imports (
                    source TEXT PRIMARY KEY,
                    source_size INTEGER NOT NULL,
                    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    details TEXT NOT NULL DEFAULT '{}'
                );
                """
            )

    @staticmethod
    def encode(value: Mapping[str, Any]) -> str:
        return json.dumps(dict(value), ensure_ascii=False, separators=(",", ":"), default=str)

    def table(self, name: str) -> SQLiteTable:
        return SQLiteTable(self, name)

    def increment_item_stats(self, changes: Mapping[str, Mapping[str, int]]) -> None:
        """在同一串行事务中应用全部物品统计变动。"""
        with self.lock, self.connection:
            now = time.time()
            today = datetime.datetime.fromtimestamp(now).date().isoformat()
            rows = self.connection.execute(
                "SELECT doc_id,data FROM document_records WHERE table_name='item_stats'"
            ).fetchall()
            by_name = {}
            for doc_id, raw in rows:
                value = json.loads(raw)
                if value.get("name"):
                    by_name[str(value["name"])] = (int(doc_id), value)
            next_id = max((int(row[0]) for row in rows), default=0) + 1
            for item_name, delta in changes.items():
                produced = int(delta.get("produced", 0))
                consumed = int(delta.get("consumed", 0))
                recent_produced = int(delta.get("recent_produced", produced))
                recent_consumed = int(delta.get("recent_consumed", consumed))
                if item_name in by_name:
                    doc_id, value = by_name[item_name]
                    value["produced_count"] = int(value.get("produced_count", 0)) + produced
                    value["consumed_count"] = int(value.get("consumed_count", 0)) + consumed
                    value["last_updated"] = now
                    daily_flow = dict(value.get("daily_flow") or {})
                    day_flow = dict(daily_flow.get(today) or {})
                    day_flow["produced"] = int(day_flow.get("produced", 0)) + recent_produced
                    day_flow["consumed"] = int(day_flow.get("consumed", 0)) + recent_consumed
                    day_flow["first_ts"] = min(float(day_flow.get("first_ts", now)), now)
                    day_flow["last_ts"] = max(float(day_flow.get("last_ts", now)), now)
                    daily_flow[today] = day_flow
                    value["daily_flow"] = {
                        day: daily_flow[day]
                        for day in sorted(daily_flow)[-14:]
                    }
                    self.connection.execute(
                        "UPDATE document_records SET data=?,revision=revision+1,updated_at=CURRENT_TIMESTAMP "
                        "WHERE table_name='item_stats' AND doc_id=?",
                        (self.encode(value), doc_id),
                    )
                else:
                    value = {
                        "name": item_name, "produced_count": produced,
                        "consumed_count": consumed, "last_updated": now,
                        "daily_flow": {
                            today: {
                                "produced": recent_produced,
                                "consumed": recent_consumed,
                                "first_ts": now,
                                "last_ts": now,
                            }
                        },
                    }
                    self.connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES ('item_stats',?,?)",
                        (next_id, self.encode(value)),
                    )
                    by_name[item_name] = (next_id, value)
                    next_id += 1

    def close(self) -> None:
        self.connection.close()
