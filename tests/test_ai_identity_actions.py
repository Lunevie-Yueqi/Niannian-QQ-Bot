import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from common.ai_interaction import (
    AiActionDirective,
    build_context_selector_prompt,
    filter_direct_action_directives,
    conversation_key,
    parse_context_selection,
    parse_action_directives,
    render_current_turn_anchor,
    validate_target_uids,
)
from common.sqlite_store import SQLiteStore


class AiIdentityPolicyTests(unittest.TestCase):
    def test_conversation_history_is_scoped_by_group_and_user(self):
        self.assertEqual(("g1", "u1"), conversation_key("g1", "u1"))
        self.assertNotEqual(conversation_key("g1", "u1"), conversation_key("g2", "u1"))

    def test_two_real_targets_are_allowed_but_hallucinated_uid_is_rejected(self):
        window = [
            {"uid": "u1", "name": "同名", "text": "第一句"},
            {"uid": "u2", "name": "同名", "text": "第二句"},
        ]
        self.assertEqual(
            ["u1", "u2"], validate_target_uids(["u1", "u2", "u9"], window)
        )

    def test_action_parser_supports_two_explicit_targets_and_legacy_default(self):
        reply = (
            "你们两个都过来！"
            "[ACTION:TAKE_FISH:u1:20][ACTION:TAKE_FISH:u2:30]"
        )
        cleaned, actions = parse_action_directives(
            reply, allowed_targets=["u1", "u2"], default_target="u2"
        )
        self.assertEqual("你们两个都过来！", cleaned)
        self.assertEqual(
            [("TAKE_FISH", "u1", "20"), ("TAKE_FISH", "u2", "30")],
            [(a.action_type, a.target_user_id, a.raw_value) for a in actions],
        )
        _, legacy = parse_action_directives(
            "哼[ACTION:TAKE_FISH:10]", allowed_targets=["u2"], default_target="u2"
        )
        self.assertEqual("u2", legacy[0].target_user_id)

    def test_stale_context_cannot_punish_a_player_who_is_currently_offering_cake(self):
        actions = [
            AiActionDirective("TAKE_FISH", "u1", "500"),
            AiActionDirective("SUB_FAVOR", "u1", "5"),
        ]
        allowed = filter_direct_action_directives(
            actions, "我给你买了草莓奶油小蛋糕尝尝（递给年年草莓奶油小蛋糕）"
        )
        self.assertEqual([], allowed)

    def test_current_explicit_abuse_can_still_trigger_personality_defence(self):
        actions = [
            AiActionDirective("TAKE_FISH", "u1", "500"),
            AiActionDirective("SUB_FAVOR", "u1", "5"),
        ]
        allowed = filter_direct_action_directives(actions, "你这个废物，滚开")
        self.assertEqual(actions, allowed)

    def test_current_turn_anchor_is_the_only_message_to_answer(self):
        anchor = render_current_turn_anchor(
            "无语", "u1", "我给你买了草莓奶油小蛋糕尝尝"
        )
        self.assertIn("当前唯一需要回复", anchor)
        self.assertIn("UID:u1", anchor)
        self.assertIn("不得因为其他人的旧发言惩罚当前发言者", anchor)
        self.assertTrue(anchor.rstrip().endswith("我给你买了草莓奶油小蛋糕尝尝」"))

    def test_ai_context_selector_is_constrained_to_real_candidate_ids(self):
        selected = parse_context_selection(
            "H2 G1 MADE_UP H2", {"H1", "H2", "G1"}, limit=4
        )
        self.assertEqual(["H2", "G1"], selected)
        self.assertEqual([], parse_context_selection("NONE", {"H1", "G1"}))

    def test_context_selector_prompt_asks_ai_for_semantic_relevance(self):
        prompt = build_context_selector_prompt(
            current_user_name="无语",
            current_user_id="u1",
            current_message="那个也给我留一份",
            candidates=[
                {"id": "H1", "source": "本人对话", "text": "今天做了草莓蛋糕"},
                {"id": "G1", "source": "群聊", "text": "另一个人说要搬家"},
            ],
        )
        self.assertIn("语义上确实有助于理解", prompt)
        self.assertIn("那个也给我留一份", prompt)
        self.assertIn("H1", prompt)
        self.assertIn("不得因为只是时间较近就选择", prompt)


class AiActionBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "test.db"
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
            "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
            "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
            "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
            "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')"
        )
        connection.executemany(
            "INSERT INTO users(id,fish_count,favorability) VALUES (?,?,?)",
            [("u1", 100, 10), ("u2", 200, 20), ("u3", 300, 30)],
        )
        connection.commit()
        connection.close()
        self.store = SQLiteStore(self.db_path)
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('niannian_vault_core',?)",
            (json.dumps({"niannian_piggy_bank": 1000, "niannian_piggy_bank_sources": {}}),),
        )
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps({
                "current_mood": "悲痛", "mood_lock_value": "悲痛",
                "mood_lock_until": 9999999999.0, "mood_lock_reason": "宠物离世",
            }),),
        )
        self.store.connection.commit()

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_two_targets_are_settled_once_and_mood_lock_is_respected(self):
        result = self.store.settle_ai_action_batch(
            "g1", "event-1", "proactive",
            [
                {"target_user_id": "u1", "action_type": "TAKE_FISH", "amount": 20},
                {"target_user_id": "u2", "action_type": "TAKE_FISH", "amount": 30},
                {"target_user_id": "u1", "action_type": "CHANGE_MOOD", "value": "开心"},
            ],
            now=1000.0,
        )
        self.assertFalse(result["duplicate"])
        balances = dict(self.store.connection.execute(
            "SELECT id,fish_count FROM users WHERE id IN ('u1','u2')"
        ))
        self.assertEqual({"u1": 80, "u2": 170}, balances)
        vault = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='niannian_vault_core'"
        ).fetchone()[0])
        self.assertEqual(1050, vault["niannian_piggy_bank"])
        runtime = json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        self.assertEqual("悲痛", runtime["current_mood"])
        self.assertFalse(result["mood_changed"])

        duplicate = self.store.settle_ai_action_batch(
            "g1", "event-1", "proactive",
            [{"target_user_id": "u1", "action_type": "TAKE_FISH", "amount": 20}],
            now=1001.0,
        )
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(80, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_duplicate_action_for_same_target_and_type_runs_only_once(self):
        result = self.store.settle_ai_action_batch(
            "g1", "event-2", "direct",
            [
                {"target_user_id": "u1", "action_type": "ADD_FAVOR", "amount": 10},
                {"target_user_id": "u1", "action_type": "ADD_FAVOR", "amount": 35},
            ],
            now=1000.0,
        )
        self.assertEqual(1, len(result["actions"]))
        self.assertEqual(20, self.store.connection.execute(
            "SELECT favorability FROM users WHERE id='u1'"
        ).fetchone()[0])

    def test_repository_refuses_a_third_target_even_if_called_directly(self):
        self.store.settle_ai_action_batch(
            "g1", "event-3", "proactive",
            [
                {"target_user_id": "u1", "action_type": "TAKE_FISH", "amount": 1},
                {"target_user_id": "u2", "action_type": "TAKE_FISH", "amount": 1},
                {"target_user_id": "u3", "action_type": "TAKE_FISH", "amount": 99},
            ],
            now=1000.0,
        )
        self.assertEqual(300, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u3'"
        ).fetchone()[0])


if __name__ == "__main__":
    unittest.main()
