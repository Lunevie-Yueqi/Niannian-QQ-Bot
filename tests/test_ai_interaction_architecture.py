import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class AiInteractionArchitectureTests(unittest.TestCase):
    def test_event_logger_uses_structured_repository_not_legacy_documents(self):
        source = (ROOT / "plugins" / "event_logger.py").read_text(encoding="utf-8")
        self.assertIn("interaction_repository.record_chat_event", source)
        self.assertNotIn("db.table('chat_logs')", source)
        self.assertIn("except Exception as exc", source)

    def test_active_memory_compression_uses_per_user_cursors_and_cas(self):
        source = (ROOT / "plugins" / "daily_tasks.py").read_text(encoding="utf-8")
        active = source.split("# 触发器 1", 1)[0]
        self.assertIn("get_memory_cursor(uid)", active)
        self.assertIn("update_profile_if_matches", active)
        self.assertIn("set_memory_cursor(uid, last_event_id)", active)

    def test_vertex_token_refresh_does_not_block_event_loop(self):
        source = (ROOT / "common" / "bot_helpers.py").read_text(encoding="utf-8")
        self.assertIn("asyncio.to_thread(refresh_credentials)", source)
        self.assertIn("await asyncio.wait_for(", source)
        self.assertNotIn("credentials.refresh(auth_req)", source)

    def test_direct_group_profiles_are_keyed_by_uid(self):
        source = (ROOT / "qq_bot_main.py").read_text(encoding="utf-8")
        self.assertIn("if msg_uid not in related_profiles", source)
        self.assertIn("related_profiles[msg_uid]", source)

    def test_current_message_anchor_is_appended_after_closed_group_background(self):
        source = (ROOT / "qq_bot_main.py").read_text(encoding="utf-8")
        background = source.index("prompt += group_context_str")
        anchor = source.index("prompt += render_current_turn_anchor", background)
        model_call = source.index("ai_raw_reply = await get_ai_reply", anchor)
        self.assertLess(background, anchor)
        self.assertLess(anchor, model_call)

    def test_old_short_chat_and_group_chat_use_ai_relevance_selection(self):
        source = (ROOT / "qq_bot_main.py").read_text(encoding="utf-8")
        self.assertIn("context_selector_prompt = build_context_selector_prompt", source)
        self.assertIn(
            "await get_ai_reply(context_selector_prompt, fast_mode=True)", source
        )
        self.assertIn("selected_context_ids = parse_context_selection", source)

    def test_stable_profile_home_and_story_facts_are_not_keyword_gated(self):
        source = (ROOT / "qq_bot_main.py").read_text(encoding="utf-8")
        self.assertIn("user_profile=current_user_profile", source)
        self.assertIn("house_type=house_type", source)
        self.assertIn("if story_facts:", source)
        self.assertNotIn("message_needs_prior_context", source)

    def test_direct_action_settlement_receives_the_current_message(self):
        source = (ROOT / "qq_bot_main.py").read_text(encoding="utf-8")
        self.assertIn(
            "filter_direct_action_directives(directives, current_message)", source
        )
        self.assertRegex(
            source,
            r"_parse_and_execute_ai_action\(\s*event,\s*ai_raw_reply,\s*clean_text\s*\)",
        )

    def test_commands_and_direct_mentions_do_not_pollute_sniff_history(self):
        source = (ROOT / "plugins" / "daily_tasks.py").read_text(encoding="utf-8")
        command_guard = source.index("if is_command:")
        direct_guard = source.index("if event.is_tome():", command_guard)
        append = source.index("group_sniff_windows[group_id].append", direct_guard)
        self.assertLess(command_guard, append)
        self.assertLess(direct_guard, append)


if __name__ == "__main__":
    unittest.main()
