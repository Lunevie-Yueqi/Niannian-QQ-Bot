"""从 SQLite 生成只读的全资产经济报告。"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import sqlite3
import sys
from collections import defaultdict
from typing import Any


ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common.economy_wealth import (  # noqa: E402
    calculate_player_wealth,
    summarize_asset_ledger,
    summarize_group_activity,
)
from common.rift_economy import calculate_acquisition_price  # noqa: E402


def open_readonly_database(path: pathlib.Path) -> sqlite3.Connection:
    resolved = pathlib.Path(path).resolve()
    connection = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _find_assignment(path: pathlib.Path, assignment_name: str) -> ast.AST:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if any(isinstance(target, ast.Name) and target.id == assignment_name for target in targets):
            return node.value
    raise KeyError(f"{assignment_name} not found in {path}")


def extract_catalog_field(path: pathlib.Path, assignment_name: str, field_name: str) -> dict[str, Any]:
    """从包含动态值的字典中提取指定的字面量字段。"""
    root = _find_assignment(path, assignment_name)
    if not isinstance(root, ast.Dict):
        raise TypeError(f"{assignment_name} is not a dictionary")
    result = {}
    for key_node, value_node in zip(root.keys, root.values):
        if not isinstance(value_node, ast.Dict):
            continue
        try:
            item_name = ast.literal_eval(key_node)
        except (ValueError, TypeError):
            continue
        for field_node, field_value_node in zip(value_node.keys, value_node.values):
            try:
                field = ast.literal_eval(field_node)
            except (ValueError, TypeError):
                continue
            if field == field_name:
                try:
                    result[str(item_name)] = ast.literal_eval(field_value_node)
                except (ValueError, TypeError):
                    pass
                break
    return result


def extract_literal_mapping(path: pathlib.Path, assignment_name: str) -> dict:
    return ast.literal_eval(_find_assignment(path, assignment_name))


def _json_object(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _load_supply(connection: sqlite3.Connection) -> dict[str, int]:
    return {
        str(row["item_name"]): int(row["quantity"])
        for row in connection.execute(
            "SELECT item_name, COUNT(*) AS quantity FROM user_inventory GROUP BY item_name"
        )
    }


def _load_valuation_catalogs(connection: sqlite3.Connection) -> tuple[dict, dict, dict]:
    housing_values = extract_catalog_field(ROOT / "plugins" / "housing.py", "HOUSING_CATALOG", "price")
    furniture_values = extract_catalog_field(ROOT / "plugins" / "housing.py", "FURNITURE_CATALOG", "price")
    item_values = extract_catalog_field(ROOT / "plugins" / "shop.py", "SHOP_ITEMS", "price")
    trader_ranges = extract_literal_mapping(ROOT / "plugins" / "npc_trader.py", "TRADER_WANTS_POOL")
    supply = _load_supply(connection)
    for item_name, price_range in trader_ranges.items():
        item_values[item_name] = calculate_acquisition_price(
            tuple(price_range), supply.get(item_name, 0)
        )
    return housing_values, furniture_values, item_values


def _load_users(connection: sqlite3.Connection) -> list[dict]:
    inventories: dict[str, list[str]] = defaultdict(list)
    for row in connection.execute(
        "SELECT user_id, item_name FROM user_inventory ORDER BY user_id, position"
    ):
        inventories[str(row["user_id"])].append(str(row["item_name"]))

    users = []
    for row in connection.execute(
        "SELECT id,fish_count,bank_savings,weekly_fish_gain,weekly_fish_loss,extra_data FROM users"
    ):
        user = _json_object(row["extra_data"])
        user.update({
            "id": str(row["id"]),
            "fish_count": int(row["fish_count"] or 0),
            "bank_savings": _json_object(row["bank_savings"]),
            "weekly_fish_gain": int(row["weekly_fish_gain"] or 0),
            "weekly_fish_loss": int(row["weekly_fish_loss"] or 0),
            "inventory": inventories.get(str(row["id"]), []),
        })
        users.append(user)
    return users


def _load_group_activity(connection: sqlite3.Connection, group_id: str) -> tuple[list[dict], list[str]]:
    records = []
    dates = []
    for row in connection.execute(
        "SELECT data FROM document_records WHERE table_name='group_stats'"
    ):
        data = _json_object(row["data"])
        if str(data.get("group_id")) == str(group_id):
            records.append(data)
            if data.get("date"):
                dates.append(str(data["date"]))
    return records, sorted(set(dates))


def build_report(connection: sqlite3.Connection, group_id: str, top: int = 10) -> str:
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    housing_values, furniture_values, item_values = _load_valuation_catalogs(connection)
    users = _load_users(connection)
    ledger_by_user: dict[str, list[dict]] = defaultdict(list)
    for row in connection.execute(
        "SELECT user_id,asset_type,delta,reason FROM asset_ledger"
    ):
        ledger_by_user[str(row["user_id"])].append(dict(row))

    ranked = []
    total_cash = total_bank = total_property = total_items = total_observable = 0
    total_unpriced = 0
    total_income = total_spending = 0
    for user in users:
        wealth = calculate_player_wealth(
            user,
            housing_values=housing_values,
            item_values=item_values,
            furniture_values=furniture_values,
        )
        flow = summarize_asset_ledger(ledger_by_user.get(user["id"], []))
        ranked.append((user, wealth, flow))
        total_cash += wealth["cash"]
        total_bank += wealth["bank"]
        total_property += wealth["property_wealth"]
        total_items += wealth["inventory_wealth"] + wealth["equipped_wealth"]
        total_observable += wealth["observable_wealth"]
        total_unpriced += sum(item["quantity"] for item in wealth["unpriced_items"])
        total_income += flow["income"]
        total_spending += flow["spending"]
    ranked.sort(key=lambda entry: entry[1]["observable_wealth"], reverse=True)

    activity_records, activity_dates = _load_group_activity(connection, group_id)
    activity = summarize_group_activity(activity_records, group_id)
    supply = _load_supply(connection)
    sprout_supply = supply.get("世界树的嫩芽", 0)
    sprout_price = calculate_acquisition_price((12000, 35000), sprout_supply)

    lines = [
        "# 只读经济财富报告",
        "",
        f"- SQLite 完整性：{integrity}",
        f"- 玩家记录：{len(users)}",
        f"- 统计群：{group_id}",
        "- 估值口径：房产按当前目录价；装修按已记录的小鱼干投入；物品优先按真实供给下的商人报价锚点，否则按商店目录价。",
        "- 本报告不修改数据库，也不使用总资产去压低稀有物品的首件价格。",
        "",
        "## 全服资产分解",
        "",
        f"- 口袋小鱼干：{total_cash:,}",
        f"- 银行存款：{total_bank:,}",
        f"- 房产、装修与已定价家具：{total_property:,}",
        f"- 已定价背包与装备：{total_items:,}",
        f"- 可观测总资产下限：{total_observable:,}",
        f"- 尚无可靠价格锚点的物品数量：{total_unpriced:,}（保留清单，不武断按 0 判断玩家贫穷）",
        "",
        "## 总资产排名（分栏）",
        "",
        "| 玩家 | 口袋 | 银行 | 房产/装修/家具 | 背包/装备 | 可观测总资产 | 未定价件数 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for user, wealth, _flow in ranked[:max(1, top)]:
        unpriced_count = sum(item["quantity"] for item in wealth["unpriced_items"])
        lines.append(
            f"| {user['id']} | {wealth['cash']:,} | {wealth['bank']:,} | "
            f"{wealth['property_wealth']:,} | "
            f"{wealth['inventory_wealth'] + wealth['equipped_wealth']:,} | "
            f"{wealth['observable_wealth']:,} | {unpriced_count:,} |"
        )

    lines.extend([
        "",
        "## 主群真实互动频率",
        "",
    ])
    if activity_dates:
        lines.append(f"记录范围：{activity_dates[0]} 至 {activity_dates[-1]}，共 {len(activity_dates)} 个有记录日期。")
        lines.append("")
        lines.append("| 玩家 | 发生互动的天数 | 记录日参与率 |")
        lines.append("|---|---:|---:|")
        for user_id, active_days in list(activity.items())[:5]:
            lines.append(f"| {user_id} | {active_days} | {active_days / len(activity_dates):.1%} |")
    else:
        lines.append("没有该群的按日互动记录。")

    lines.extend([
        "",
        "## 已记录现金流",
        "",
        f"- SQLite 资产流水收入（排除迁移期 opening_balance）：{total_income:,}",
        f"- SQLite 资产流水支出：{total_spending:,}",
        f"- 净流量：{total_income - total_spending:,}",
        "- 注意：流水表从 SQLite 规范化迁移后才完整记录，不能伪装成机器人运行一整年的累计历史。",
        "",
        "## 世界树的嫩芽供需检查",
        "",
        f"- 当前规范化背包总存量：{sprout_supply}",
        "- 首件/真实稀缺锚定价：35,000",
        f"- 按当前存量计算的收购报价：{sprout_price:,}",
        "- 房产、存款或其他财富不会改变这个单品的供需报价；报价只由该物品真实存量调节。",
        "",
        "## 解释限制",
        "",
        "- 可观测总资产是下限，不是玩家全部价值：没有可靠价格锚点的装备、收藏品和任务道具会列为未定价，不会被悄悄忽略。",
        "- 房产目录价与物品流动性不同，因此报告保留分栏，不把所有资产冒充随时可支付的现金。",
        "- 概率、价格、奖励或消耗的下一次数值调整仍应先用本口径模拟，再由用户确认。",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=pathlib.Path, default=ROOT / "userdata_v5.db")
    parser.add_argument("--group", required=True)
    parser.add_argument("--top", type=int, default=10)
    args = parser.parse_args()
    connection = open_readonly_database(args.db)
    try:
        print(build_report(connection, args.group, args.top))
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
