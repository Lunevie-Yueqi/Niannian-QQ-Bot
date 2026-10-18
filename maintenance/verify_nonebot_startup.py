"""加载 NoneBot 入口，检查插件注册与处理器注解，不启动网络监听。须在隔离数据目录中使用运行机器人的同一 Python 环境执行；导入入口仍会初始化数据库和运行状态。"""
from __future__ import annotations

import importlib
import pathlib
import sys

import nonebot


def main() -> None:
    project_root = pathlib.Path(__file__).resolve().parents[1]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))
    importlib.import_module("bot")
    loaded = sorted(plugin.name for plugin in nonebot.get_loaded_plugins())
    required = {
        "rift_exploration", "rift_ranch", "time_wheel", "farm", "qq_bot_main"
    }
    missing = sorted(required - set(loaded))
    if missing:
        raise RuntimeError(f"required NoneBot plugins were not loaded: {missing}")

    from common.time_wheel_rules import TIME_WHEEL, TIME_WHEEL_COMPONENTS
    from plugins.rift_data import (
        MONSTERS,
        RANDOM_EVENTS,
        RIFT_FLOORS,
        RIFT_RANDOM_EVENT_POOLS,
    )
    from plugins.rift_exploration import (
        _apply_strategy_outcome,
        _strategy_outcome,
    )
    from plugins.rift_purification import _handle_collector_steal

    if set(RIFT_RANDOM_EVENT_POOLS) != set(RIFT_FLOORS):
        raise RuntimeError("some rift floors have no random-event pool")
    flattened = [
        event_key
        for pool in RIFT_RANDOM_EVENT_POOLS.values()
        for event_key in pool
    ]
    if len(flattened) != len(set(flattened)):
        raise RuntimeError("rift random-event pools overlap across floors")
    if not set(flattened) <= set(RANDOM_EVENTS):
        raise RuntimeError("a rift event pool references an unknown event")

    mechanic_monsters = [
        monster_id for monster_id, monster in MONSTERS.items()
        if monster.get("strategy_mechanic")
    ]
    if len(mechanic_monsters) < 9:
        raise RuntimeError("rift strategy mechanics were not fully loaded")
    mimic_mechanic = MONSTERS["glitched_mimic"]["strategy_mechanic"]
    strategy_state = {"combat_difficulty": 55, "reward_multiplier": 1.0}
    outcome = _strategy_outcome(
        mimic_mechanic, 1, {"favorability": 0}, strategy_state
    )
    _apply_strategy_outcome(strategy_state, outcome)
    if (
        strategy_state["combat_difficulty"] != 40
        or strategy_state["reward_multiplier"] != 1.10
        or strategy_state["strategy_penalty_multiplier"] != 0.80
        or strategy_state["strategy_success_bonus"] != 0.05
    ):
        raise RuntimeError("mimic preparation strategy did not apply")

    protected_inventory = [
        TIME_WHEEL, *TIME_WHEEL_COMPONENTS, "誓约胜利之剑",
        "机械齿轮", "机械齿轮",
    ]
    after, _, stolen_item = _handle_collector_steal(
        list(protected_inventory), "你们甚至没看清丢了什么！",
        record_stats=False,
    )
    if (
        stolen_item is None
        or len(after) != len(protected_inventory) - 1
        or after.count(stolen_item)
        != protected_inventory.count(stolen_item) - 1
    ):
        raise RuntimeError("collector did not steal exactly one random item")
    print(f"NONEBOT_STARTUP_OK plugins={len(loaded)}")


if __name__ == "__main__":
    main()
