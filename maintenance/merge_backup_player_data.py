"""将已停止运行的旧备份合并到当前 SQLite。源 SQLite 和 JSON 只读打开，目标先备份，再在同一事务中合并玩家及非玩家数据。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping


JSON_USER_COLUMNS = {
    "inventory",
    "bank_savings",
    "flower_pot",
    "item_durability",
    "unlocked_titles",
    "memories",
    "extra_data",
}
DOCUMENT_TABLES = {
    "groups",
    "chat_logs",
    "group_stats",
    "bot_state",
    "marketplace",
    "server_stats",
    "gardening_firsts",
    "item_stats",
    "global_state",
    "feedbacks",
}
VAULT_ID = "niannian_vault_core"
MERGE_REASON = "backup_player_data_merge"


class MergeValidationError(RuntimeError):
    """源数据或目标数据不满足条件时，在修改前抛出。"""


@dataclass
class MergeReport:
    players_total: int
    players_changed: int
    player_fields_changed: int
    documents_inserted: int
    documents_updated: int
    vault_changed: bool
    backup_path: Path | None
    source_hashes: dict[str, str]
    source_unchanged: bool

    def json_ready(self) -> dict[str, Any]:
        value = asdict(self)
        value["backup_path"] = str(self.backup_path) if self.backup_path else None
        return value


def _encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _decode(value: Any, fallback: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _connect_read_only(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect("file:" + path.resolve().as_posix() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _source_files(source_dir: Path) -> list[Path]:
    files = [source_dir / "userdata_v5.db", source_dir / "userdata.json"]
    wal = source_dir / "userdata_v5.db-wal"
    if wal.exists():
        files.append(wal)
    missing = [str(path) for path in files[:2] if not path.is_file()]
    if missing:
        raise MergeValidationError("missing source files: " + ", ".join(missing))
    return files


def _source_hashes(source_dir: Path) -> dict[str, str]:
    return {path.name: _hash_file(path) for path in _source_files(source_dir)}


def _read_source_players(source_db: Path) -> dict[str, dict[str, Any]]:
    connection = _connect_read_only(source_db)
    try:
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise MergeValidationError("source SQLite integrity_check failed")
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise MergeValidationError("source SQLite foreign_key_check failed")
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        if table is None:
            raise MergeValidationError("source SQLite has no users table")
        players: dict[str, dict[str, Any]] = {}
        for row in connection.execute("SELECT * FROM users"):
            player = dict(row)
            for column in JSON_USER_COLUMNS:
                if column in player:
                    fallback = [] if column in {"inventory", "unlocked_titles", "memories"} else {}
                    player[column] = _decode(player[column], fallback)
            extra = player.pop("extra_data", {})
            if isinstance(extra, dict):
                player.update(extra)
            user_id = str(player.get("id", ""))
            if not user_id or user_id in players:
                raise MergeValidationError(f"invalid or duplicate source player id: {user_id!r}")
            _validate_player(player)
            players[user_id] = player
        return players
    finally:
        connection.close()


def _validate_player(player: Mapping[str, Any]) -> None:
    try:
        fish = int(player.get("fish_count", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise MergeValidationError(f"invalid fish_count for player {player.get('id')}") from exc
    if fish < 0:
        raise MergeValidationError(f"negative fish_count for player {player.get('id')}")
    bank = player.get("bank_savings", {})
    if bank is not None and not isinstance(bank, dict):
        raise MergeValidationError(f"invalid bank_savings for player {player.get('id')}")
    try:
        bank_balance = int((bank or {}).get("balance", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise MergeValidationError(f"invalid bank balance for player {player.get('id')}") from exc
    if bank_balance < 0:
        raise MergeValidationError(f"negative bank balance for player {player.get('id')}")
    inventory = player.get("inventory", [])
    if not isinstance(inventory, list) or not all(isinstance(item, str) for item in inventory):
        raise MergeValidationError(f"invalid inventory for player {player.get('id')}")
    buffs = player.get("active_buffs", [])
    if not isinstance(buffs, list):
        raise MergeValidationError(f"invalid active_buffs for player {player.get('id')}")


def _read_source_documents(source_json: Path) -> dict[str, dict[int, dict[str, Any]]]:
    try:
        raw = json.loads(source_json.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MergeValidationError(f"cannot read source JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise MergeValidationError("source JSON root must be an object")
    documents: dict[str, dict[int, dict[str, Any]]] = {}
    for table in DOCUMENT_TABLES:
        table_data = raw.get(table, {})
        if not isinstance(table_data, dict):
            raise MergeValidationError(f"source JSON table {table!r} is not an object")
        converted: dict[int, dict[str, Any]] = {}
        for raw_id, value in table_data.items():
            try:
                doc_id = int(raw_id)
            except (TypeError, ValueError) as exc:
                raise MergeValidationError(f"invalid {table} document id: {raw_id!r}") from exc
            if doc_id <= 0 or not isinstance(value, dict):
                raise MergeValidationError(f"invalid {table} document {raw_id!r}")
            converted[doc_id] = value
        documents[table] = converted
    return documents


def _target_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    escaped = table.replace('"', '""')
    return {row[1] for row in connection.execute(f'PRAGMA table_info("{escaped}")')}


def _required_target_schema(connection: sqlite3.Connection) -> None:
    required = {
        "users", "user_inventory", "user_buff_state", "user_buffs", "user_attributes",
        "asset_ledger", "document_records", "data_imports", "server_stats", "vault_ledger",
    }
    present = {
        row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    missing = sorted(required - present)
    if missing:
        raise MergeValidationError("target database is missing tables: " + ", ".join(missing))
    if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise MergeValidationError("target SQLite integrity_check failed before merge")
    if connection.execute("PRAGMA foreign_key_check").fetchall():
        raise MergeValidationError("target SQLite foreign_key_check failed before merge")


def _target_player(connection: sqlite3.Connection, user_id: str) -> dict[str, Any]:
    row = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        return {}
    player = dict(row)
    for column in JSON_USER_COLUMNS:
        if column in player:
            fallback = [] if column in {"inventory", "unlocked_titles", "memories"} else {}
            player[column] = _decode(player[column], fallback)
    player.pop("extra_data", None)
    player["inventory"] = [
        value[0] for value in connection.execute(
            "SELECT item_name FROM user_inventory WHERE user_id=? ORDER BY position", (user_id,)
        )
    ]
    player["active_buffs"] = [
        json.loads(value[0]) for value in connection.execute(
            "SELECT payload FROM user_buffs WHERE user_id=? ORDER BY position", (user_id,)
        )
    ]
    for key, value in connection.execute(
        "SELECT attribute_key,value FROM user_attributes WHERE user_id=?", (user_id,)
    ):
        player[key] = json.loads(value)
    return player


def _bank_balance(player: Mapping[str, Any]) -> int:
    bank = player.get("bank_savings", {})
    return int((bank if isinstance(bank, dict) else {}).get("balance", 0) or 0)


def _merge_top_level(target: Mapping[str, Any] | None, source: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(target or {})
    merged.update(source)
    return merged


def _document_plan(
    connection: sqlite3.Connection, documents: Mapping[str, Mapping[int, Mapping[str, Any]]]
) -> tuple[list[tuple[str, int, dict[str, Any], bool]], dict[str, Any] | None]:
    plan: list[tuple[str, int, dict[str, Any], bool]] = []
    vault: dict[str, Any] | None = None
    for table in sorted(documents):
        for doc_id, source in sorted(documents[table].items()):
            if table == "server_stats" and source.get("id") == VAULT_ID:
                vault = dict(source)
                continue
            row = connection.execute(
                "SELECT data FROM document_records WHERE table_name=? AND doc_id=?",
                (table, doc_id),
            ).fetchone()
            target = json.loads(row[0]) if row else None
            merged = _merge_top_level(target, source)
            if target != merged:
                plan.append((table, doc_id, merged, row is None))
    return plan, vault


def _make_backup(connection: sqlite3.Connection, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    path = backup_dir / f"pre_player_data_merge_{stamp}.db"
    destination = sqlite3.connect(path)
    try:
        connection.backup(destination)
        if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise MergeValidationError("recovery backup integrity_check failed")
    finally:
        destination.close()
    return path


def _apply_player(
    connection: sqlite3.Connection,
    user_id: str,
    source: Mapping[str, Any],
    user_columns: set[str],
    source_hashes: Mapping[str, str],
) -> tuple[bool, int]:
    target = _target_player(connection, user_id)
    if not target:
        connection.execute("INSERT INTO users(id) VALUES (?)", (user_id,))
        target = _target_player(connection, user_id)
    changed_keys = [key for key, value in source.items() if target.get(key) != value]
    if not changed_keys:
        return False, 0

    fixed = {
        key: value for key, value in source.items()
        if key in user_columns and key not in {"id", "inventory", "extra_data"}
        and target.get(key) != value
    }
    if fixed:
        clauses: list[str] = []
        values: list[Any] = []
        for key, value in fixed.items():
            clauses.append('"' + key.replace('"', '""') + '"=?')
            values.append(_encode(value) if isinstance(value, (dict, list)) else value)
        connection.execute(
            "UPDATE users SET " + ",".join(clauses) + " WHERE id=?", (*values, user_id)
        )

    inventory = list(source.get("inventory", []))
    if target.get("inventory", []) != inventory:
        connection.execute("DELETE FROM user_inventory WHERE user_id=?", (user_id,))
        connection.executemany(
            "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
            [(user_id, position, item) for position, item in enumerate(inventory)],
        )

    buffs = list(source.get("active_buffs", []))
    if target.get("active_buffs", []) != buffs:
        connection.execute(
            "INSERT INTO user_buff_state(user_id,revision) VALUES (?,0) "
            "ON CONFLICT(user_id) DO UPDATE SET revision=revision+1", (user_id,)
        )
        connection.execute("DELETE FROM user_buffs WHERE user_id=?", (user_id,))
        connection.executemany(
            "INSERT INTO user_buffs(user_id,position,payload) VALUES (?,?,?)",
            [(user_id, position, _encode(buff)) for position, buff in enumerate(buffs)],
        )

    attributes = {
        key: value for key, value in source.items()
        if key not in user_columns and key not in {"id", "inventory", "active_buffs"}
        and target.get(key) != value
    }
    if attributes:
        connection.executemany(
            "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES (?,?,?) "
            "ON CONFLICT(user_id,attribute_key) DO UPDATE SET value=excluded.value,"
            "revision=user_attributes.revision+1,updated_at=CURRENT_TIMESTAMP",
            [(user_id, key, _encode(value)) for key, value in attributes.items()],
        )

    metadata = _encode({"source_sha256": dict(source_hashes)})
    old_fish = int(target.get("fish_count", 0) or 0)
    new_fish = int(source.get("fish_count", old_fish) or 0)
    if old_fish != new_fish:
        connection.execute(
            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
            "VALUES (?,'fish_count',?,?,?,?)",
            (user_id, new_fish - old_fish, new_fish, MERGE_REASON, metadata),
        )
    old_bank = _bank_balance(target)
    new_bank = _bank_balance(source)
    if old_bank != new_bank:
        connection.execute(
            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,metadata) "
            "VALUES (?,'bank_balance',?,?,?,?)",
            (user_id, new_bank - old_bank, new_bank, MERGE_REASON, metadata),
        )
    return True, len(changed_keys)


def _apply_vault(
    connection: sqlite3.Connection,
    source: Mapping[str, Any] | None,
    source_hashes: Mapping[str, str],
) -> bool:
    if source is None:
        return False
    row = connection.execute("SELECT data FROM server_stats WHERE id=?", (VAULT_ID,)).fetchone()
    target = json.loads(row[0]) if row else {}
    merged = _merge_top_level(target, source)
    try:
        old_balance = int(target.get("niannian_piggy_bank", 0) or 0)
        new_balance = int(merged.get("niannian_piggy_bank", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise MergeValidationError("invalid source vault balance") from exc
    if new_balance < 0:
        raise MergeValidationError("negative source vault balance")
    if merged == target:
        return False
    connection.execute(
        "INSERT INTO server_stats(id,data) VALUES (?,?) "
        "ON CONFLICT(id) DO UPDATE SET data=excluded.data", (VAULT_ID, _encode(merged))
    )
    if old_balance != new_balance:
        connection.execute(
            "INSERT INTO vault_ledger(delta,balance_after,source,metadata) VALUES (?,?,?,?)",
            (new_balance - old_balance, new_balance, MERGE_REASON,
             _encode({"source_sha256": dict(source_hashes)})),
        )
    return True


def merge_backup_player_data(
    source_dir: str | Path,
    target_db: str | Path,
    backup_dir: str | Path,
    *,
    apply: bool = False,
) -> MergeReport:
    source_dir = Path(source_dir).resolve()
    target_db = Path(target_db).resolve()
    backup_dir = Path(backup_dir).resolve()
    if not target_db.is_file():
        raise MergeValidationError(f"target database does not exist: {target_db}")

    hashes_before = _source_hashes(source_dir)
    players = _read_source_players(source_dir / "userdata_v5.db")
    documents = _read_source_documents(source_dir / "userdata.json")
    if _source_hashes(source_dir) != hashes_before:
        raise MergeValidationError("source changed while it was being read; stop the backup bot and retry")

    connection = _connect_read_only(target_db) if not apply else sqlite3.connect(target_db)
    connection.row_factory = sqlite3.Row
    backup_path: Path | None = None
    try:
        connection.execute("PRAGMA busy_timeout=10000")
        _required_target_schema(connection)
        user_columns = _target_columns(connection, "users")
        changed_players = 0
        changed_fields = 0
        for user_id, source in players.items():
            target = _target_player(connection, user_id)
            differences = sum(1 for key, value in source.items() if target.get(key) != value)
            if differences:
                changed_players += 1
                changed_fields += differences
        document_plan, vault = _document_plan(connection, documents)
        vault_row = connection.execute("SELECT data FROM server_stats WHERE id=?", (VAULT_ID,)).fetchone()
        vault_target = json.loads(vault_row[0]) if vault_row else {}
        vault_changed = vault is not None and _merge_top_level(vault_target, vault) != vault_target
        inserted = sum(1 for *_, is_insert in document_plan if is_insert)
        updated = len(document_plan) - inserted

        if not apply:
            return MergeReport(
                len(players), changed_players, changed_fields, inserted, updated,
                vault_changed, None, hashes_before, True,
            )

        backup_path = _make_backup(connection, backup_dir)
        if _source_hashes(source_dir) != hashes_before:
            raise MergeValidationError("source changed before target transaction; no target data was changed")

        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN IMMEDIATE")
        try:
            actual_players = 0
            actual_fields = 0
            for user_id, source in players.items():
                player_changed, field_count = _apply_player(
                    connection, user_id, source, user_columns, hashes_before
                )
                actual_players += int(player_changed)
                actual_fields += field_count
            for table, doc_id, value, is_insert in document_plan:
                if is_insert:
                    connection.execute(
                        "INSERT INTO document_records(table_name,doc_id,data) VALUES (?,?,?)",
                        (table, doc_id, _encode(value)),
                    )
                else:
                    connection.execute(
                        "UPDATE document_records SET data=?,revision=revision+1,"
                        "updated_at=CURRENT_TIMESTAMP WHERE table_name=? AND doc_id=?",
                        (_encode(value), table, doc_id),
                    )
            actual_vault_changed = _apply_vault(connection, vault, hashes_before)
            audit_source = "backup_player_data_merge:" + str(source_dir)
            details = _encode({
                "players_changed": actual_players,
                "player_fields_changed": actual_fields,
                "documents_inserted": inserted,
                "documents_updated": updated,
                "vault_changed": actual_vault_changed,
                "source_sha256": hashes_before,
            })
            source_size = sum(path.stat().st_size for path in _source_files(source_dir))
            connection.execute(
                "INSERT INTO data_imports(source,source_size,details) VALUES (?,?,?) "
                "ON CONFLICT(source) DO UPDATE SET source_size=excluded.source_size,details=excluded.details",
                (audit_source, source_size, details),
            )
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise MergeValidationError("target integrity_check failed inside merge transaction")
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise MergeValidationError("target foreign_key_check failed inside merge transaction")
            connection.commit()
            changed_players, changed_fields = actual_players, actual_fields
            vault_changed = actual_vault_changed
        except Exception:
            connection.rollback()
            raise
    finally:
        connection.close()

    hashes_after = _source_hashes(source_dir)
    return MergeReport(
        len(players), changed_players, changed_fields, inserted, updated,
        vault_changed, backup_path, hashes_before, hashes_after == hashes_before,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--backup-dir", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    arguments = parser.parse_args()
    report = merge_backup_player_data(
        arguments.source, arguments.target, arguments.backup_dir, apply=arguments.apply
    )
    print(json.dumps(report.json_ready(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
