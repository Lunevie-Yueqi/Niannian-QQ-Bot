"""同一玩家的指令串行执行，不阻塞其他玩家。"""
from __future__ import annotations

from nonebot.message import event_postprocessor, event_preprocessor

from .data_manager import player_locks
from .player_event_locks import PlayerEventLockRegistry


_event_locks = PlayerEventLockRegistry()


@event_preprocessor
async def acquire_player_event_lock(event) -> None:
    """在选择消息处理器前加锁，使所有指令都经过串行控制。"""
    user_id = getattr(event, "user_id", None)
    if user_id is None:
        return
    lock = player_locks[str(user_id)]
    await _event_locks.acquire(event, lock)


@event_postprocessor
async def release_player_event_lock(event) -> None:
    """按事件身份释放锁，兼容不同任务执行前后钩子的情况。"""
    await _event_locks.release(event)
