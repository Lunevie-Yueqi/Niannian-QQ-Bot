import ast
import math
import pathlib
import unittest
from unittest.mock import Mock


ROOT = pathlib.Path(__file__).parents[1]


def _load_function_for_test(path, function_name, namespace):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == function_name
    )
    module = ast.Module(body=[function], type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(path), "exec"), namespace)
    return namespace[function_name]


def literal_assignment(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"missing assignment: {name}")


class RiftExplorationPlanningTests(unittest.TestCase):
    def test_every_declared_boss_is_forced_on_first_clear(self):
        from common.rift_economy import plan_exploration_event

        floor_data = {"boss": "story_boss", "monsters": ["minor_enemy"]}
        for floor in (8, 16, 17, 18, 19, 21, 22, 23):
            with self.subTest(floor=floor):
                plan = plan_exploration_event(
                    floor, floor - 1, floor_data, roll=0.10,
                    choose=lambda values: values[0],
                )
                self.assertEqual(("boss", "story_boss"), plan)

    def test_repeat_final_floor_uses_configured_repeat_monsters(self):
        from common.rift_economy import plan_exploration_event

        floor_data = {
            "boss": "final_boss",
            "monsters": [],
            "repeat_monsters": ["returning_enemy"],
        }
        plan = plan_exploration_event(
            50, 50, floor_data, roll=0.10,
            choose=lambda values: values[0],
        )
        self.assertEqual(("monster", "returning_enemy"), plan)

    def test_empty_repeat_pool_falls_back_without_random_choice(self):
        from common.rift_economy import plan_exploration_event

        def forbidden_choice(_values):
            raise AssertionError("empty monster pool must not reach random.choice")

        plan = plan_exploration_event(
            40, 40, {"boss": "boss", "monsters": []},
            roll=0.10, choose=forbidden_choice,
        )
        self.assertEqual(("loot", None), plan)

    def test_used_daily_story_roll_falls_back_to_floor_monster(self):
        from common.rift_economy import plan_exploration_event

        floor_data = {"monsters": ["floor_enemy"]}
        plan = plan_exploration_event(
            7, 7, floor_data, roll=0.99,
            choose=lambda values: values[0],
            random_event_allowed=False,
        )
        self.assertEqual(("monster", "floor_enemy"), plan)

    def test_every_floor_has_an_isolated_random_event_pool(self):
        from plugins.rift_data import (
            RANDOM_EVENTS,
            RIFT_FLOORS,
            RIFT_RANDOM_EVENT_POOLS,
        )

        self.assertEqual(set(RIFT_FLOORS), set(RIFT_RANDOM_EVENT_POOLS))
        seen = set()
        for floor, pool in RIFT_RANDOM_EVENT_POOLS.items():
            with self.subTest(floor=floor):
                self.assertGreaterEqual(len(pool), 2)
                self.assertTrue(set(pool) <= set(RANDOM_EVENTS))
                self.assertFalse(seen & set(pool))
                seen.update(pool)
        self.assertGreaterEqual(len(RANDOM_EVENTS), 100)

    def test_random_event_rewards_cover_one_exploration_opportunity_cost(self):
        from plugins.rift_data import RANDOM_EVENTS

        floor17_echo = RANDOM_EVENTS["floor_17_law_echo"]["choices"]
        echo_rewards = [choice for choice in floor17_echo.values() if choice["type"] == "reward"]
        echo_buffs = [choice for choice in floor17_echo.values() if choice["type"] == "buff"]
        self.assertEqual(270, echo_rewards[0]["data"]["fragments"])
        self.assertEqual(0.10, echo_buffs[0]["data"]["power_multiplier"])

        floor12_discovery = RANDOM_EVENTS["floor_12_nian_discovery"]["choices"]["相信年年的耳朵"]
        floor23_discovery = RANDOM_EVENTS["floor_23_nian_discovery"]["choices"]["相信年年的耳朵"]
        floor41_discovery = RANDOM_EVENTS["floor_41_nian_discovery"]["choices"]["相信年年的耳朵"]
        self.assertEqual([("破损的零件", 4)], floor12_discovery["data"])
        self.assertEqual(20, floor23_discovery["data"]["favorability"])
        self.assertEqual(30, floor41_discovery["data"]["favorability"])

    def test_stamina_potion_prices_scale_with_floor_and_daily_purchase_order(self):
        from plugins.rift_data import RIFT_FLOORS

        pricing = _load_function_for_test(
            ROOT / "plugins" / "rift_exploration.py",
            "_stamina_potion_tiered_pricing",
            {"RIFT_FLOORS": RIFT_FLOORS, "math": math},
        )
        self.assertEqual([(1, 25), (2, 50), (3, 75)], pricing(1))
        self.assertEqual([(1, 450), (2, 675), (3, 1025)], pricing(17))
        self.assertEqual([(1, 825), (2, 1250), (3, 1875)], pricing(30))
        self.assertEqual([(1, 3000), (2, 4500), (3, 6750)], pricing(50))

    def test_auditor_credentials_change_routes_instead_of_success_probability(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        self.assertIn("AUDITOR_CREDENTIAL_ROUTES", source)
        self.assertIn('auditor_route == "家园"', source)
        self.assertIn('auditor_route == "农场"', source)
        self.assertIn('auditor_route == "料理"', source)
        self.assertIn("fish_delta=-fee", source)
        self.assertIn('"💠 裂隙碎片 +0', source)
        self.assertNotIn("passed = random.random() < passed_count / 5", source)
        self.assertNotIn("passed_count / len(evidence)", source)

    def test_auditor_combat_review_keeps_listening_for_tactics(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        branch = source.split('if normalized == "3":', 1)[1].split(
            "passed = False", 1
        )[0]
        self.assertIn('selected_monster_id="the_auditor"', branch)
        self.assertIn("await exploration_matcher.reject()", branch)

    def test_teddy_comfort_and_world_tree_outliers_use_approved_rates(self):
        monsters = literal_assignment(ROOT / "plugins" / "rift_data.py", "MONSTERS")
        self.assertEqual(
            [("破碎的梦境碎片", 1.0, 1, 1), ("一滴凝固的眼泪", 0.2, 1, 1)],
            monsters["tear_stained_teddy"]["comfort_loot_table"],
        )
        self.assertIn(
            ("世界树的嫩芽", 0.03, 1, 1),
            monsters["chaos_lullaby"]["loot_table"],
        )
        self.assertIn(
            ("世界树的嫩芽", 0.01, 1, 1),
            monsters["primordial_spirit"]["loot_table"],
        )

    def test_approved_rift_drop_reductions_are_exact(self):
        monsters = literal_assignment(ROOT / "plugins" / "rift_data.py", "MONSTERS")
        expected_monster_drops = {
            "paradox_engine": {"混沌之核": (0.7, 2, 4)},
            "reality_shredder": {"混沌之核": (0.7, 2, 4)},
            "forgotten_hero_echo": {"混沌之核": (0.5, 3, 5)},
            "gatekeeper_of_silence": {"混沌之核": (0.7, 3, 5)},
            "nyan_02_omega": {"混沌之核": (0.7, 4, 6)},
            "anomaly_04": {"混沌之核": (0.7, 4, 6)},
            "nexus_of_entropy": {"混沌之核": (0.7, 4, 6)},
            "the_auditor": {"混沌之核": (0.5, 3, 5)},
            "starforged_guardian": {"混沌之核": (0.6, 2, 4)},
            "echoing_pixie": {"混沌之核": (0.6, 3, 5)},
            "guardian_drake": {
                "混沌之核": (0.7, 6, 10),
                "混沌催化剂": (0.3, 1, 2),
            },
            "crystalline_scorpion": {"暗影晶体": (0.7, 6, 10)},
            "sandman_of_shattered_dreams": {"破碎的梦境碎片": (0.6, 3, 5)},
            "deepdream_jellyfish": {"破碎的梦境碎片": (0.7, 3, 5)},
            "stardust_siren": {"遗落的星辉": (0.6, 3, 6)},
            "starlight_elemental": {"遗落的星辉": (0.6, 2, 4)},
            "celestial_chanter": {"遗落的星辉": (0.6, 3, 5)},
            "chaos_lullaby": {"世界树的嫩芽": (0.03, 1, 1)},
            "primordial_spirit": {
                "世界树的嫩芽": (0.01, 1, 1),
                "星辰之泪": (0.15, 1, 2),
            },
        }
        for monster_id, expected in expected_monster_drops.items():
            actual = {
                item_name: (chance, minimum, maximum)
                for item_name, chance, minimum, maximum
                in monsters[monster_id]["loot_table"]
            }
            with self.subTest(monster=monster_id):
                for item_name, drop in expected.items():
                    self.assertEqual(drop, actual[item_name])

        floors = literal_assignment(ROOT / "plugins" / "rift_data.py", "RIFT_FLOORS")
        expected_floor_loot = {
            12: ("破碎的梦境碎片", 3, 0.50),
            13: ("混沌之核", 2, 0.35),
            42: ("遗落的星辉", 3, 0.60),
            43: ("混沌催化剂", 2, 0.60),
            44: ("命运的丝线", 2, 0.60),
            47: ("命运的丝线", 3, 0.60),
            48: ("混沌催化剂", 3, 0.60),
        }
        for floor, expected in expected_floor_loot.items():
            with self.subTest(floor=floor):
                self.assertIn(expected, floors[floor]["loot_events"]["loot"])
        self.assertIn(("星辰之泪", 1, 0.10), floors[48]["loot_events"]["loot"])
        for floor in (19, 25, 39, 46):
            world_bud = floors[floor]["loot_events"]
            if "special_loot" in world_bud:
                actual = world_bud["special_loot"]["世界树的嫩芽"]["loot"][0]
            else:
                actual = next(
                    drop for drop in world_bud["loot"]
                    if drop[0] == "世界树的嫩芽"
                )
            with self.subTest(world_bud_floor=floor):
                self.assertEqual(("世界树的嫩芽", 1, 0.03), actual)

    def test_original_mimic_insight_probability_and_special_loot_are_preserved(self):
        random_stub = Mock()
        handler = _load_function_for_test(
            ROOT / "plugins" / "rift_purification.py",
            "_handle_mimic_insight_drop",
            {"random": random_stub, "produce_item": Mock()},
        )
        random_stub.random.return_value = 0.299999
        inventory, _text, loots = handler(
            "glitched_mimic", True, [], "", record_stats=False
        )
        self.assertEqual(["古老的金币"], inventory)
        self.assertTrue(any("古老的金币 x1" in loot for loot in loots))

        random_stub.random.return_value = 0.3
        inventory, _text, loots = handler(
            "glitched_mimic", True, [], "", record_stats=False
        )
        self.assertEqual([], inventory)
        self.assertEqual([], loots)

    def test_core_combat_never_creates_insight_without_observation(self):
        random_stub = Mock()
        random_stub.random.return_value = 0.0
        resolver = _load_function_for_test(
            ROOT / "plugins" / "rift_purification.py",
            "resolve_combat_core",
            {
                "random": random_stub,
                "rift_equipment_success_bonus": lambda user: 0.0,
            },
        )
        result = resolver({}, 200, 100, 0.0)
        self.assertFalse(result[4])
        self.assertNotIn("看破", result[1] or "")

    def test_first_insight_rewards_only_exist_in_interactive_exploration(self):
        required = {
            'first_reward_candidates["first_insight_special_claimed"] = 5000',
            'first_reward_candidates["first_mimic_coin_claimed"] = 2000',
            'first_reward_candidates["first_collector_insight_claimed"] = 3000',
            'first_reward_candidates["first_doppelganger_insight_claimed"] = 3000',
        }
        exploration = (ROOT / "plugins" / "rift_exploration.py").read_text(
            encoding="utf-8"
        )
        purification = (ROOT / "plugins" / "rift_purification.py").read_text(
            encoding="utf-8"
        )
        for statement in required:
            self.assertIn(statement, exploration)
            self.assertNotIn(statement, purification)

    def test_rift_has_multiple_real_precombat_strategy_mechanics(self):
        from plugins.rift_data import MONSTERS

        mechanics = {
            monster_id: data["strategy_mechanic"]
            for monster_id, data in MONSTERS.items()
            if data.get("strategy_mechanic")
        }
        self.assertGreaterEqual(len(mechanics), 9)
        expected = {
            "glitched_mimic", "chrono_wasp", "grief_harvester",
            "the_collector", "obsidian_golem", "doppelganger",
            "starforged_guardian", "voracious_archive", "paradox_engine",
        }
        self.assertTrue(expected <= set(mechanics))
        for monster_id, mechanic in mechanics.items():
            with self.subTest(monster=monster_id):
                self.assertGreaterEqual(len(mechanic["choices"]), 3)
                for pattern in mechanic.get("patterns", []):
                    self.assertIn(pattern["answer"], range(len(mechanic["choices"])))

    def test_counter_victory_uses_the_transactional_combat_resolver(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        start = source.index('elif step == "awaiting_counter_tactic":')
        end = source.index('# 步骤2: 处理战斗选择', start)
        counter_branch = source[start:end]
        self.assertIn("await _guarded_combat_resolution(", counter_branch)
        self.assertNotIn(
            "update_user_assets_hybrid(user_id, {'inventory': inventory",
            counter_branch,
        )

    def test_event_is_planned_before_stamina_is_committed(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        start = source.index("async def _perform_exploration")
        end = source.index("# ---", start)
        body = source[start:end]
        self.assertLess(
            body.index("plan_exploration_event("),
            body.index("begin_rift_exploration("),
        )

    def test_unexpected_combat_error_refunds_entry_stamina_and_replies(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        guard_start = source.index("async def _guarded_combat_resolution")
        guard_end = source.index("async def _resolve_combat(", guard_start)
        guard = source[guard_start:guard_end]
        self.assertIn("except Exception as exc:", guard)
        self.assertIn("refund_rift_exploration_stamina(", guard)
        self.assertIn("STAMINA_COST", guard)
        self.assertIn("await bot.send(", guard)
        self.assertIn('if not state.get("combat_settled")', guard)
        handler_start = source.index("async def handle_exploration")
        handler_end = source.index("async def _resolve_combat(", handler_start)
        handler = source[handler_start:handler_end]
        self.assertIn("await _guarded_combat_resolution(", handler)
        self.assertNotIn("await _resolve_combat(", handler)

        resolver = source[handler_end:source.index("@log_item_stats", handler_end + 1)]
        self.assertGreaterEqual(resolver.count('state["combat_settled"] = True'), 2)

    def test_analyzer_is_consumed_only_after_combat_choice_validation(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        handler_start = source.index("async def handle_exploration")
        handler_end = source.index("async def _resolve_combat(", handler_start)
        handler = source[handler_start:handler_end]
        combat_start = handler.index('elif step == "awaiting_combat_choice":')
        combat = handler[combat_start:]
        self.assertLess(
            combat.index("if choice not in standard_choices | flee_choices:"),
            combat.index("_consume_pending_analyzer_use(user, state)"),
        )
        self.assertLess(
            combat.index('if choice in flee_choices and "烟雾弹" not in'),
            combat.index("_consume_pending_analyzer_use(user, state)"),
        )

    def test_analyzer_pending_state_survives_counter_tactic_round(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        handler_start = source.index("async def handle_exploration")
        handler_end = source.index("async def _resolve_combat(", handler_start)
        handler = source[handler_start:handler_end]
        counter_start = handler.index('elif step == "awaiting_counter_tactic":')
        counter_end = handler.index('elif step == "awaiting_combat_choice":')
        counter = handler[counter_start:counter_end]
        self.assertIn("_restore_pending_analyzer_use(user, state)", counter)
        self.assertIn("settle_rift_exploration_loss(", handler)

    def test_analyzer_helper_consumes_once_and_restores_pending_snapshot(self):
        path = ROOT / "plugins" / "rift_exploration.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        selected = [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name in {
                "_consume_pending_analyzer_use",
                "_restore_pending_analyzer_use",
            }
        ]
        module = ast.Module(body=selected, type_ignores=[])
        ast.fix_missing_locations(module)
        calls = []

        def consume_once(user, item_name):
            calls.append(item_name)
            user["inventory"].remove(item_name)
            user["inventory"].append(f"[损坏的]{item_name}")
            user["item_durability"].pop(item_name, None)
            return user, "损坏"

        namespace = {
            "T_State": dict,
            "consume_item_durability": consume_once,
        }
        exec(compile(module, str(path), "exec"), namespace)
        consume_pending = namespace["_consume_pending_analyzer_use"]
        restore_pending = namespace["_restore_pending_analyzer_use"]

        user = {
            "id": "u1",
            "inventory": ["战术分析仪"],
            "item_durability": {"战术分析仪": 1},
        }
        state = {"analyzer_was_used": True}
        self.assertEqual("损坏", consume_pending(user, state))
        self.assertEqual("", consume_pending(user, state))
        self.assertEqual(["战术分析仪"], calls)
        self.assertTrue(state["analyzer_consumed"])
        self.assertEqual("损坏", state["pending_analyzer_break_message"])

        fresh = {
            "id": "u1",
            "inventory": ["战术分析仪"],
            "item_durability": {"战术分析仪": 1},
        }
        restored = restore_pending(fresh, state)
        self.assertEqual(["[损坏的]战术分析仪"], restored["inventory"])
        self.assertEqual({}, restored["item_durability"])

    def test_reply_and_timeout_can_claim_combat_settlement_only_once(self):
        path = ROOT / "plugins" / "rift_exploration.py"
        begin = _load_function_for_test(
            path, "_begin_combat_resolution", {"T_State": dict}
        )
        reopen = _load_function_for_test(
            path, "_reopen_combat_resolution", {"T_State": dict}
        )
        state = {"combat_settled": False}
        self.assertTrue(begin(state))
        self.assertFalse(begin(state))
        reopen(state)
        self.assertTrue(begin(state))
        state["combat_settled"] = True
        reopen(state)
        self.assertFalse(begin(state))

    def test_analyzer_damage_notice_is_deferred_until_commit(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(
            encoding="utf-8"
        )
        handler_start = source.index("async def handle_exploration")
        handler_end = source.index("async def _resolve_combat(", handler_start)
        handler = source[handler_start:handler_end]
        consume_at = handler.index("_consume_pending_analyzer_use(user, state)")
        remaining = handler[consume_at:handler_end]
        self.assertNotIn("message=break_message", remaining)

        helper_start = source.index(
            "async def _notify_committed_analyzer_use"
        )
        helper_end = source.index(
            "def _restore_pending_analyzer_use", helper_start
        )
        helper = source[helper_start:helper_end]
        self.assertLess(
            helper.index('if not state.get("combat_settled")'),
            helper.index('state.pop("pending_analyzer_break_message"'),
        )

    def test_final_floors_define_safe_repeat_monsters(self):
        tree = ast.parse((ROOT / "plugins" / "rift_data.py").read_text(encoding="utf-8"))
        floors = None
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            if any(isinstance(target, ast.Name) and target.id == "RIFT_FLOORS" for target in node.targets):
                floors = ast.literal_eval(node.value)
                break
        self.assertIsNotNone(floors)
        self.assertTrue(floors[40]["repeat_monsters"])
        self.assertTrue(floors[50]["repeat_monsters"])

    def test_planned_repeat_monster_is_passed_to_combat_setup(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        setup_start = source.index("async def _setup_combat")
        setup_end = source.index("async def _perform_exploration", setup_start)
        setup_body = source[setup_start:setup_end]
        self.assertIn("selected_monster_id: str | None = None", setup_body)
        self.assertIn("monster_id = selected_monster_id", setup_body)
        self.assertIn("selected_monster_id=planned_monster_id", source)

    def test_loot_bonus_is_multiplicative_and_supply_does_not_rewrite_rarity(self):
        from common.rift_economy import calculate_controlled_drop_chance

        self.assertAlmostEqual(0.0875, calculate_controlled_drop_chance(0.05, 0.75, 1))
        self.assertAlmostEqual(0.36, calculate_controlled_drop_chance(0.20, 0.80, 1))
        supplies = (1, 10, 30, 75, 200, 500)
        chances = [calculate_controlled_drop_chance(0.20, 0.0, value) for value in supplies]
        self.assertEqual([0.20] * len(supplies), chances)

    def test_stock_never_changes_common_or_rare_configured_drop_chance(self):
        from common.rift_economy import calculate_controlled_drop_chance

        rare = calculate_controlled_drop_chance(
            0.20, 0.0, 500, item_name="世界树的嫩芽"
        )
        common = calculate_controlled_drop_chance(
            0.20, 0.0, 500, item_name="暗影晶体"
        )
        self.assertAlmostEqual(0.20, rare)
        self.assertAlmostEqual(0.20, common)

    def test_trader_restock_targets_do_not_change_rift_drop_rates(self):
        from common.rift_economy import (
            RIFT_STOCK_TARGETS,
            calculate_controlled_drop_chance,
            should_trader_restock,
        )

        expected = {"虚空残渣", "混沌之核", "破碎的梦境碎片"}
        self.assertTrue(expected <= set(RIFT_STOCK_TARGETS))
        self.assertNotIn("机械齿轮", RIFT_STOCK_TARGETS)
        self.assertEqual(
            calculate_controlled_drop_chance(
                0.70, 0.0, 102, item_name="机械齿轮"
            ),
            0.70,
        )
        self.assertAlmostEqual(
            1.0,
            calculate_controlled_drop_chance(
                1.0, 0.0, 715, item_name="虚空残渣"
            ),
        )
        self.assertFalse(should_trader_restock("虚空残渣", 715))
        self.assertTrue(should_trader_restock("虚空残渣", 100))
        self.assertTrue(should_trader_restock("没有单独目标的道具", 9999))

    def test_drop_call_sites_do_not_read_supply_snapshots(self):
        exploration = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        purification = (ROOT / "plugins" / "rift_purification.py").read_text(encoding="utf-8")
        self.assertNotIn("get_item_supply_snapshot", exploration)
        self.assertNotIn("get_item_supply_snapshot", purification)

    def test_every_rift_drop_keeps_a_declared_probability(self):
        def literal_assignment(path, name):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == name for target in node.targets
                ):
                    return ast.literal_eval(node.value)
            self.fail(f"missing assignment: {name}")

        monsters = literal_assignment(ROOT / "plugins" / "rift_data.py", "MONSTERS")
        rarity = literal_assignment(ROOT / "plugins" / "shop.py", "MANUAL_RARITY_MAP")
        rare_drops = {
            (item_name, chance)
            for monster in monsters.values()
            for item_name, _chance, _minimum, _maximum in monster.get("loot_table", [])
            if rarity.get(item_name) in {"UR", "SSR"}
            for chance in [_chance]
        }
        self.assertTrue(rare_drops)
        self.assertTrue(all(0.0 < chance <= 1.0 for _item_name, chance in rare_drops))

    def test_world_tree_repeat_sources_are_bounded(self):
        tree = ast.parse((ROOT / "plugins" / "rift_data.py").read_text(encoding="utf-8"))
        values = {}
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"MONSTERS", "RIFT_FLOORS"}:
                    values[target.id] = ast.literal_eval(node.value)
        monsters = values["MONSTERS"]
        floors = values["RIFT_FLOORS"]
        for monster_id in ("chaos_lullaby", "primordial_spirit"):
            drops = [drop for drop in monsters[monster_id]["loot_table"] if drop[0] == "世界树的嫩芽"]
            self.assertEqual(1, len(drops))
            self.assertLessEqual(drops[0][1], 0.10)
            self.assertEqual((1, 1), drops[0][2:])
        self.assertLessEqual(floors[19]["loot_events"]["special_loot"]["世界树的嫩芽"]["loot"][0][2], 0.08)
        floor39 = floors[39]["loot_events"]["special_loot"]["世界树的嫩芽"]["loot"][0]
        self.assertEqual(1, floor39[1])
        self.assertLessEqual(floor39[2], 0.10)
        for floor_number, floor_data in floors.items():
            loot_events = floor_data.get("loot_events", {})
            special = loot_events.get("special_loot", {})
            if "世界树的嫩芽" in special:
                repeat_drop = special["世界树的嫩芽"]["loot"][0]
                self.assertEqual(1, repeat_drop[1], floor_number)
                self.assertLessEqual(repeat_drop[2], 0.08, floor_number)
            for repeat_drop in loot_events.get("loot", []):
                if repeat_drop[0] == "世界树的嫩芽":
                    self.assertEqual(1, repeat_drop[1], floor_number)
                    self.assertLessEqual(repeat_drop[2], 0.08, floor_number)

    def test_world_tree_has_a_strong_t5_equipment_sink(self):
        tree = ast.parse((ROOT / "plugins" / "rift_data.py").read_text(encoding="utf-8"))
        values = {}
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"EQUIPMENT_STATS", "UPGRADE_RECIPES"}:
                    values[target.id] = ast.literal_eval(node.value)
        name = "世界树的永生圣铠"
        self.assertGreaterEqual(values["EQUIPMENT_STATS"][name]["power"], 110)
        self.assertIn("T5", values["EQUIPMENT_STATS"][name]["tier"])
        self.assertGreaterEqual(values["UPGRADE_RECIPES"][name]["materials"]["世界树的嫩芽"], 3)
        economy = (ROOT / "common" / "rift_economy.py").read_text(encoding="utf-8")
        self.assertIn('"世界树的永生圣铠"', economy)

    def test_t5_success_bonus_is_shared_by_resolution_and_display(self):
        from common.rift_economy import rift_equipment_success_bonus

        user = {"nian_equipment": {"armor": "世界树的永生圣铠"}}
        self.assertEqual(0.10, rift_equipment_success_bonus(user))
        exploration = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        purification = (ROOT / "plugins" / "rift_purification.py").read_text(encoding="utf-8")
        self.assertIn("rift_equipment_success_bonus(user)", exploration)
        self.assertIn("rift_equipment_success_bonus(user)", purification)

    def test_first_clear_and_repeat_loot_both_use_configured_drop_rates(self):
        exploration = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        purification = (ROOT / "plugins" / "rift_purification.py").read_text(encoding="utf-8")
        self.assertNotIn("control_loot_supply", exploration)
        self.assertNotIn("control_supply", purification)
        self.assertNotIn("get_item_supply_snapshot", exploration)
        self.assertNotIn("get_item_supply_snapshot", purification)

    def test_compass_keeps_original_ten_point_rare_loot_bonus(self):
        exploration = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        self.assertIn(
            "compass_bonus = 0.10 if state.get(\"loot_buff_active\") else 0.0",
            exploration,
        )
        self.assertGreaterEqual(exploration.count("loot_chance < 0.5"), 1)
        self.assertGreaterEqual(exploration.count("chance < 0.5"), 1)


class PurificationBalanceTests(unittest.TestCase):
    def test_existing_power_threshold_formula_is_preserved_explicitly(self):
        from common.rift_economy import calculate_purification_success_chance

        self.assertEqual(0.05, calculate_purification_success_chance(500, 1000))
        self.assertEqual(0.50, calculate_purification_success_chance(1000, 1000))
        self.assertEqual(1.0, calculate_purification_success_chance(2000, 1000))

    def test_purification_pool_applies_both_world_level_bounds(self):
        from common.rift_economy import purification_spawn_candidates

        monsters = {
            "too_low": {"difficulty": 200},
            "lower_edge": {"difficulty": 300},
            "near": {"difficulty": 1000},
            "upper_edge": {"difficulty": 1400},
            "too_high": {"difficulty": 1401},
        }
        candidates, weights = purification_spawn_candidates(monsters, 1000)
        self.assertEqual(["lower_edge", "near", "upper_edge"], candidates)
        self.assertEqual(len(candidates), len(weights))
        self.assertGreater(weights[1], weights[0])
        self.assertGreater(weights[1], weights[2])

    def test_purification_plugin_uses_bounded_weighted_pool(self):
        source = (ROOT / "plugins" / "rift_purification.py").read_text(encoding="utf-8")
        self.assertIn("purification_spawn_candidates(MONSTERS, max_server_power)", source)
        self.assertIn("random.choices(available_monsters, weights=spawn_weights, k=1)[0]", source)
        self.assertIn(
            "calculate_purification_success_chance(\n"
            "        bond_power, monster_difficulty\n"
            "    )",
            source,
        )
        self.assertIn("record_rift_monster_encounter(", source)


class MerchantEconomyTests(unittest.TestCase):
    def test_ur_anchor_is_preserved_for_first_item_and_devalues_with_supply(self):
        from common.rift_economy import calculate_acquisition_price

        prices = [
            calculate_acquisition_price((12000, 35000), supply)
            for supply in (1, 3, 10, 30, 100, 300, 600)
        ]
        self.assertEqual(35000, prices[0])
        self.assertEqual(sorted(prices, reverse=True), prices)
        self.assertLessEqual(prices[-1], 5000)

    def test_recent_net_output_adds_only_forward_supply_pressure(self):
        from common.rift_economy import acquisition_effective_supply

        self.assertEqual(
            170,
            acquisition_effective_supply(
                100,
                {"coverage_days": 7, "net_per_day": 10},
            ),
        )
        self.assertEqual(
            100,
            acquisition_effective_supply(
                100,
                {"coverage_days": 7, "net_per_day": -10},
            ),
        )
        self.assertEqual(100, acquisition_effective_supply(100, {}))

    def test_trader_acquisitions_create_saturation_instead_of_scarcity(self):
        from common.rift_economy import (
            acquisition_effective_supply,
            calculate_acquisition_price,
        )

        previous_effective = acquisition_effective_supply(271, {})
        after_sales_effective = acquisition_effective_supply(
            236,
            {"coverage_days": 1, "net_per_day": -35},
            recent_acquisitions={
                "acquired": 35,
                "acquired_per_day": 35,
            },
        )
        self.assertEqual(271, previous_effective)
        self.assertEqual(306, after_sales_effective)
        self.assertLess(
            calculate_acquisition_price((800, 2500), after_sales_effective),
            calculate_acquisition_price((800, 2500), previous_effective),
        )

    def test_each_isolated_player_sale_can_only_lower_the_next_quote(self):
        from common.rift_economy import acquisition_effective_supply

        before = acquisition_effective_supply(
            100,
            {"coverage_days": 1, "net_per_day": 5},
        )
        after = acquisition_effective_supply(
            99,
            {"coverage_days": 1, "net_per_day": 4},
            recent_acquisitions={
                "acquired": 1,
                "acquired_per_day": 1,
            },
        )
        self.assertEqual(before + 1, after)

    def test_weekly_buy_order_expands_only_for_cheap_measured_overstock(self):
        from common.rift_economy import acquisition_stock_bounds

        self.assertEqual((1, 1), acquisition_stock_bounds(20_000, 50, {}))
        cheap_bounds = acquisition_stock_bounds(
            24, 600, {"coverage_days": 7, "net_per_day": 5},
        )
        self.assertEqual((30, 60), cheap_bounds)
        self.assertEqual(
            (35, 70),
            acquisition_stock_bounds(
                312, 267, {"coverage_days": 7, "net_per_day": 10},
            ),
        )
        self.assertEqual((1, 1), acquisition_stock_bounds(24, 1, {}))

    def test_all_recipe_material_field_names_are_supported(self):
        from common.rift_economy import recipe_materials

        self.assertEqual({"鱼": 2}, recipe_materials({"ingredients": {"鱼": 2}}))
        self.assertEqual({"矿": 3}, recipe_materials({"materials": {"矿": 3}}))

    def test_sellout_comment_and_multiplier_are_both_forty_percent(self):
        source = (ROOT / "plugins" / "npc_trader.py").read_text(encoding="utf-8")
        self.assertIn("min(sellout_streak, 5) * 0.4", source)
        self.assertNotIn("min(sellout_streak, 5) * 0.8", source)

    def test_treasury_refills_gradually_to_a_healthy_target(self):
        from common.rift_economy import replenish_trader_treasury

        balance, stamp = replenish_trader_treasury(None, 0, 1_000_000)
        self.assertEqual(200000, balance)
        self.assertEqual(1_000_000, stamp)
        balance, stamp = replenish_trader_treasury(0, 1_000_000, 1_000_000 + 3 * 86400)
        self.assertEqual(75000, balance)
        balance, _ = replenish_trader_treasury(0, 1_000_000, 1_000_000)
        self.assertEqual(50000, balance)
        balance, _ = replenish_trader_treasury(190000, 1_000_000, 1_000_000 + 86400)
        self.assertEqual(200000, balance)
        balance, _ = replenish_trader_treasury(250000, 1_000_000, 1_000_000 + 86400)
        self.assertEqual(250000, balance)

    def test_trader_uses_real_supply_and_funded_quotes(self):
        source = (ROOT / "plugins" / "npc_trader.py").read_text(encoding="utf-8")
        self.assertIn("get_item_supply_snapshot", source)
        self.assertIn("calculate_acquisition_price", source)
        self.assertIn("replenish_trader_treasury", source)
        self.assertNotIn("price_multiplier = 1 + ((50 - circulating) / 50) * 0.5", source)
        self.assertGreaterEqual(source.count('treasury_field="treasury_balance"'), 2)
        self.assertIn("TRADER_TREASURY_RESERVE = 30_000", source)
        self.assertIn("spendable_treasury = max(0, treasury_balance - TRADER_TREASURY_RESERVE)", source)
        self.assertIn("get_recent_item_flow_snapshot(window_days=7)", source)
        self.assertIn("get_recent_trader_acquisition_snapshot(window_days=7)", source)
        self.assertIn("acquisition_effective_supply", source)
        self.assertEqual(3, source.count("recent_acquisitions="))
        self.assertIn("acquisition_stock_bounds", source)
        self.assertIn("recycling_candidates[:2]", source)

    def test_trader_sell_prices_use_real_inventory_supply(self):
        source = (ROOT / "plugins" / "npc_trader.py").read_text(encoding="utf-8")
        start = source.index("def get_dynamic_price")
        end = source.index("# ---", start)
        body = source[start:end]
        self.assertIn("market_supply: int", body)
        self.assertNotIn("produced_count", body)
        self.assertNotIn("consumed_count", body)
        self.assertGreaterEqual(source.count("get_dynamic_price("), 4)
        self.assertGreaterEqual(source.count("market_supply="), 3)

    def test_trader_drains_overstock_and_does_not_restock_it(self):
        tree = ast.parse((ROOT / "plugins" / "npc_trader.py").read_text(encoding="utf-8"))
        wants = None
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "TRADER_WANTS_POOL"
                for target in node.targets
            ):
                wants = ast.literal_eval(node.value)
                break
        self.assertIsNotNone(wants)
        for item_name in ("虚空残渣", "混沌之核", "破碎的梦境碎片", "机械齿轮"):
            self.assertIn(item_name, wants)

        source = (ROOT / "plugins" / "npc_trader.py").read_text(encoding="utf-8")
        start = source.index("def process_sell_pool")
        end = source.index("# 依次处理各个商品池", start)
        body = source[start:end]
        self.assertIn("should_trader_restock", body)
        self.assertIn("supply_snapshot", body)

    def test_demand_analysis_reads_normal_and_rift_recipe_materials(self):
        source = (ROOT / "plugins" / "npc_trader.py").read_text(encoding="utf-8")
        demand_start = source.index("def _analyze_crafting_demand")
        demand_end = source.index("async def spawn_and_broadcast_trader", demand_start)
        body = source[demand_start:demand_end]
        self.assertIn("UPGRADE_RECIPES", body)
        self.assertIn("EXCHANGE_RECIPES", body)
        self.assertIn("recipe_materials(recipe_data)", body)
        self.assertNotIn("recipe_data.get('ingredients', {})", body)

    def test_shop_estimator_uses_the_imported_gacha_module(self):
        source = (ROOT / "plugins" / "shop.py").read_text(encoding="utf-8")
        start = source.index("def estimate_item_value")
        end = source.index("# 可出售物品清单", start)
        body = source[start:end]
        self.assertIn("gacha.GACHA_POOL", body)
        self.assertIn("gacha.GACHA_COST", body)
        self.assertNotIn(" in GACHA_POOL", body)


class MerchantTreasuryRepositoryTests(unittest.TestCase):
    def setUp(self):
        import json
        import sqlite3
        import tempfile
        from common.sqlite_store import SQLiteStore

        self.json = json
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = pathlib.Path(self.temp.name) / "merchant.db"
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
            "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
            "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
            "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
            "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')"
        )
        connection.execute("INSERT INTO users(id, fish_count) VALUES ('u1', 100)")
        connection.commit()
        connection.close()
        self.store = SQLiteStore(self.db_path)
        self.store.connection.execute(
            "CREATE TABLE IF NOT EXISTS document_records ("
            "table_name TEXT NOT NULL, doc_id INTEGER NOT NULL, "
            "data TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0, "
            "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "PRIMARY KEY(table_name,doc_id))"
        )
        self.store.connection.execute(
            "CREATE TABLE IF NOT EXISTS rift_ranch_profiles ("
            "user_id TEXT PRIMARY KEY, warehouse TEXT NOT NULL DEFAULT '{}', "
            "opened_at REAL NOT NULL)"
        )
        self.store.connection.commit()
        self.store.replace_inventory("u1", ["世界树的嫩芽"])
        runtime = {
            "mysterious_trader": {
                "is_active": True,
                "treasury_balance": 35000,
                "wants": {"世界树的嫩芽": {"stock": 1, "price": 35000}},
                "sells": {"材料": {"stock": 1, "price": 100}},
            }
        }
        self.store.connection.execute(
            "INSERT INTO server_stats(id,data) VALUES ('bot_runtime_state',?)",
            (json.dumps(runtime, ensure_ascii=False),),
        )
        self.store.connection.commit()

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def _treasury(self):
        row = self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()
        return self.json.loads(row[0])["mysterious_trader"]["treasury_balance"]

    def test_player_sale_is_paid_from_treasury_atomically(self):
        result = self.store.settle_runtime_stock_trade(
            "u1", "mysterious_trader", "wants", "世界树的嫩芽",
            stock_quantity=1, fish_delta=35000,
            consume_items=["世界树的嫩芽"], treasury_field="treasury_balance",
        )
        self.assertEqual(35100, result["balance_after"])
        self.assertEqual(0, result["treasury_after"])
        self.assertEqual(0, self._treasury())
        self.assertEqual([], self.store.get_inventory("u1"))

    def test_insufficient_treasury_rolls_back_stock_inventory_and_fish(self):
        runtime = self.json.loads(self.store.connection.execute(
            "SELECT data FROM server_stats WHERE id='bot_runtime_state'"
        ).fetchone()[0])
        runtime["mysterious_trader"]["treasury_balance"] = 34999
        self.store.connection.execute(
            "UPDATE server_stats SET data=? WHERE id='bot_runtime_state'",
            (self.json.dumps(runtime, ensure_ascii=False),),
        )
        self.store.connection.commit()
        with self.assertRaises(ValueError):
            self.store.settle_runtime_stock_trade(
                "u1", "mysterious_trader", "wants", "世界树的嫩芽",
                stock_quantity=1, fish_delta=35000,
                consume_items=["世界树的嫩芽"], treasury_field="treasury_balance",
            )
        self.assertEqual(100, self.store.connection.execute(
            "SELECT fish_count FROM users WHERE id='u1'"
        ).fetchone()[0])
        self.assertEqual(["世界树的嫩芽"], self.store.get_inventory("u1"))
        self.assertEqual(34999, self._treasury())

    def test_player_purchase_replenishes_treasury(self):
        result = self.store.settle_runtime_stock_trade(
            "u1", "mysterious_trader", "sells", "材料",
            stock_quantity=1, fish_delta=-100, grant_items=["材料"],
            treasury_field="treasury_balance",
        )
        self.assertEqual(0, result["balance_after"])
        self.assertEqual(35100, result["treasury_after"])
        self.assertEqual(["世界树的嫩芽", "材料"], self.store.get_inventory("u1"))

    def test_real_inventory_supply_snapshot_counts_quantity_and_holders(self):
        self.store.connection.execute("INSERT INTO users(id, fish_count) VALUES ('u2', 0)")
        self.store.connection.commit()
        self.store.replace_inventory("u2", ["世界树的嫩芽", "世界树的嫩芽"])
        snapshot = self.store.get_item_supply_snapshot(["世界树的嫩芽", "材料"])
        self.assertEqual({"quantity": 3, "holders": 2}, snapshot["世界树的嫩芽"])
        self.assertEqual({"quantity": 0, "holders": 0}, snapshot["材料"])

    def test_supply_snapshot_counts_every_withdrawable_storage_once_per_owner(self):
        self.store.connection.execute("INSERT INTO users(id, fish_count) VALUES ('u2', 0)")
        self.store.replace_inventory("u2", ["材料", "材料"])
        self.store.connection.execute(
            "INSERT INTO cooking_pantry(user_id,item_name,quantity) VALUES ('u1','材料',3)"
        )
        self.store.connection.execute(
            "INSERT INTO user_attributes(user_id,attribute_key,value) VALUES "
            "('u1','dimensional_safe',?) ON CONFLICT(user_id,attribute_key) "
            "DO UPDATE SET value=excluded.value",
            (self.json.dumps({"items": ["材料", "材料"]}, ensure_ascii=False),),
        )
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) "
            "VALUES ('marketplace',1,?)",
            (self.json.dumps({
                "seller_id": "u2", "item_name": "材料",
                "quantity": 4, "status": "active",
            }, ensure_ascii=False),),
        )
        self.store.connection.execute(
            "INSERT INTO rift_ranch_profiles(user_id,warehouse,opened_at) "
            "VALUES ('u1',?,1)",
            (self.json.dumps({"材料": 5}, ensure_ascii=False),),
        )
        self.store.connection.commit()

        snapshot = self.store.get_item_supply_snapshot(["材料"])
        self.assertEqual({"quantity": 16, "holders": 2}, snapshot["材料"])

    def test_recent_flow_snapshot_reports_net_daily_velocity(self):
        import datetime

        as_of = 1_000_000.0
        day = datetime.datetime.fromtimestamp(as_of).date().isoformat()
        stat = {
            "name": "材料",
            "produced_count": 100,
            "consumed_count": 50,
            "daily_flow": {
                day: {
                    "produced": 14,
                    "consumed": 7,
                    "first_ts": as_of - 86400,
                    "last_ts": as_of,
                }
            },
        }
        self.store.connection.execute(
            "INSERT INTO document_records(table_name,doc_id,data) "
            "VALUES ('item_stats',1,?)",
            (self.json.dumps(stat, ensure_ascii=False),),
        )
        self.store.connection.commit()

        flow = self.store.get_recent_item_flow_snapshot(
            ["材料"], window_days=7, as_of=as_of,
        )["材料"]
        self.assertEqual(14, flow["produced"])
        self.assertEqual(7, flow["consumed"])
        self.assertEqual(7, flow["net"])
        self.assertAlmostEqual(7.0, flow["net_per_day"])

    def test_recent_trader_acquisition_snapshot_counts_only_player_sales(self):
        import datetime

        as_of = 1_000_000.0
        created_at = datetime.datetime.fromtimestamp(
            as_of - 86400, datetime.timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S")
        self.store.connection.executemany(
            "INSERT INTO asset_ledger(user_id,asset_type,delta,balance_after,reason,created_at) "
            "VALUES (?,?,?,?,?,?)",
            [
                ("u1", "inventory:材料", -3, 0, "runtime_stock_trade", created_at),
                ("u1", "inventory:材料", 2, 2, "runtime_stock_trade", created_at),
                ("u1", "inventory:材料", -5, 0, "crafting", created_at),
            ],
        )
        self.store.connection.commit()

        snapshot = self.store.get_recent_trader_acquisition_snapshot(
            ["材料", "不存在"], window_days=7, as_of=as_of,
        )
        self.assertEqual(3, snapshot["材料"]["acquired"])
        self.assertAlmostEqual(3.0, snapshot["材料"]["acquired_per_day"])
        self.assertEqual(0, snapshot["不存在"]["acquired"])


class ArtisanRecipeDiscoveryTests(unittest.TestCase):
    def test_one_time_commissions_cover_each_blueprint_reputation_sink_exactly(self):
        commissions = literal_assignment(
            ROOT / "plugins" / "npc_artisan.py", "ARTISAN_COMMISSIONS"
        )
        from plugins.rift_data import ARTISAN_FORGING_RECIPES

        reputation_output = sum(
            int(task["reputation_reward"]) for task in commissions.values()
        )
        reputation_sink = sum(
            int(recipe["reputation_required"])
            for recipe in ARTISAN_FORGING_RECIPES.values()
        )
        self.assertEqual(2904, reputation_output)
        self.assertEqual(reputation_sink, reputation_output)
        early_floors = sorted(
            int(task["min_floor"])
            for task in commissions.values()
            if str(task["task_id"]).startswith("boss_parts_")
        )
        self.assertEqual([5, 15, 18, 21, 25, 40], early_floors)

    def test_artisan_keeps_five_legacy_and_adds_eighteen_boss_part_recipes(self):
        from plugins.rift_data import (
            ARTISAN_FORGING_RECIPES,
            BOSS_PART_FORGING_RECIPES,
            EQUIPMENT_STATS,
        )

        self.assertEqual(18, len(BOSS_PART_FORGING_RECIPES))
        self.assertEqual(23, len(ARTISAN_FORGING_RECIPES))
        for name, recipe in ARTISAN_FORGING_RECIPES.items():
            self.assertIn(name, EQUIPMENT_STATS)
            self.assertIn("reputation_required", recipe)
            self.assertIn("page_item", recipe)
            self.assertIn("blueprint_item", recipe)
            self.assertTrue(recipe["base_items"])
            self.assertTrue(recipe["materials"])

    def test_artisan_plugin_uses_repository_services_and_locked_panel(self):
        source = (ROOT / "plugins" / "npc_artisan.py").read_text(encoding="utf-8")
        self.assertIn('on_command("黯然锻造"', source)
        self.assertIn("complete_artisan_commission(", source)
        self.assertIn("discover_artisan_clue(", source)
        self.assertIn("purchase_artisan_blueprint(", source)
        self.assertIn("learn_artisan_blueprint(", source)
        forge_start = source.index("async def handle_forge")
        forge_body = source[forge_start:]
        self.assertIn("forge_artisan_recipe(", forge_body)
        self.assertNotIn("update_user_assets_hybrid(", forge_body)


if __name__ == "__main__":
    unittest.main()
