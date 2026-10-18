"""按玩家事件记录锁的归属，不依赖任务身份。"""
from __future__ import annotations

import asyncio


class PlayerEventLockRegistry:
    """将锁绑定到获取它的事件，而不是执行钩子的任务。"""

    def __init__(self) -> None:
        self._held: dict[int, tuple[object, asyncio.Lock]] = {}

    async def acquire(self, event: object, lock: asyncio.Lock) -> None:
        await lock.acquire()
        self._held[id(event)] = (event, lock)

    async def release(self, event: object) -> None:
        held = self._held.pop(id(event), None)
        if held is None or held[0] is not event:
            return
        lock = held[1]
        if lock.locked():
            lock.release()
