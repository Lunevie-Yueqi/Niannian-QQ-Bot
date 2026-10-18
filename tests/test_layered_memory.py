import unittest

from common.memory_service import memory_policy, render_memory_context, select_relevant_memories


class LayeredMemoryPolicyTests(unittest.TestCase):
    def test_all_existing_event_types_have_a_recall_policy(self):
        existing_types = {
            "gift", "achievement", "rare_fish", "victory", "roulette_loss",
            "special_event", "market_confiscated", "market_npc_buy", "wish",
            "past", "good_deed", "dream", "corruption",
        }
        for memory_type in existing_types:
            with self.subTest(memory_type=memory_type):
                policy = memory_policy(memory_type)
                self.assertIn(policy["kind"], {"fact", "event", "impression"})
                self.assertGreater(policy["importance"], 0)

    def test_renderer_does_not_drop_unknown_or_previously_unhandled_types(self):
        records = [
            {"memory_kind": "wish", "content": "和年年成为家人", "created_ts": 1},
            {"memory_kind": "market_npc_buy", "content": "卖出一件宝物", "created_ts": 2},
            {"memory_kind": "future_new_type", "content": "新的真实事件", "created_ts": 3},
        ]
        context = render_memory_context(records)
        self.assertIn("和年年成为家人", context)
        self.assertIn("卖出一件宝物", context)
        self.assertIn("新的真实事件", context)

    def test_chinese_topic_overlap_outweighs_unrelated_newer_memory(self):
        records = [
            {"content": "他做了一顿很难吃的料理", "importance": 60, "created_ts": 20},
            {"content": "他钓到了一条稀有的星空鱼", "importance": 60, "created_ts": 10},
        ]
        selected = select_relevant_memories(records, "昨天钓到的鱼好吃吗", limit=1)
        self.assertEqual("他钓到了一条稀有的星空鱼", selected[0]["content"])

    def test_unrelated_current_message_does_not_force_old_memory_into_reply(self):
        records = [
            {
                "content": "他之前在树屋说过让别人住进来",
                "importance": 99,
                "permanent": True,
                "created_ts": 20,
            },
            {
                "content": "他上周扭蛋时选择了ALL IN",
                "importance": 90,
                "created_ts": 10,
            },
        ]
        self.assertEqual(
            [],
            select_relevant_memories(
                records, "我给你买了草莓奶油小蛋糕尝尝", limit=6
            ),
        )


if __name__ == "__main__":
    unittest.main()
