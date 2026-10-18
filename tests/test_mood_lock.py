import unittest

from common.mood_policy import active_mood_lock, mood_change_allowed


class MoodLockPolicyTests(unittest.TestCase):
    def test_major_mood_lock_rejects_ai_items_and_random_mood_changes(self):
        state = {
            "current_mood": "伤感", "mood_lock_value": "伤感",
            "mood_lock_until": 2000.0, "mood_lock_reason": "宠物离世",
        }
        self.assertEqual("宠物离世", active_mood_lock(state, now=1000)["reason"])
        self.assertTrue(mood_change_allowed(state, "伤感", now=1000))
        for attempted in ("开心", "平静", "愤怒", "满足"):
            self.assertFalse(mood_change_allowed(state, attempted, now=1000))

    def test_expired_lock_allows_normal_mood_system_again(self):
        state = {"mood_lock_value": "伤感", "mood_lock_until": 2000.0}
        self.assertIsNone(active_mood_lock(state, now=2000.0))
        self.assertTrue(mood_change_allowed(state, "开心", now=2000.0))


if __name__ == "__main__":
    unittest.main()
