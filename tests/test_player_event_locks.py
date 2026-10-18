import asyncio
import unittest

from common.player_event_locks import PlayerEventLockRegistry


class PlayerEventLockRegistryTests(unittest.IsolatedAsyncioTestCase):
    async def test_event_lock_is_released_from_a_different_asyncio_task(self):
        registry = PlayerEventLockRegistry()
        event = object()
        lock = asyncio.Lock()

        await registry.acquire(event, lock)
        self.assertTrue(lock.locked())

        await asyncio.create_task(registry.release(event))
        self.assertFalse(lock.locked())

    async def test_next_event_can_continue_after_previous_event_postprocessor(self):
        registry = PlayerEventLockRegistry()
        first_event = object()
        second_event = object()
        lock = asyncio.Lock()

        await registry.acquire(first_event, lock)
        waiting = asyncio.create_task(registry.acquire(second_event, lock))
        await asyncio.sleep(0)
        self.assertFalse(waiting.done())

        await asyncio.create_task(registry.release(first_event))
        await asyncio.wait_for(waiting, timeout=0.2)
        self.assertTrue(lock.locked())
        await registry.release(second_event)
        self.assertFalse(lock.locked())


if __name__ == "__main__":
    unittest.main()
