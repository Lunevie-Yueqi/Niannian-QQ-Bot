import ast
import copy
import math
import random
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
EXPLORATION = ROOT / "plugins" / "rift_exploration.py"
RIFT_DATA = ROOT / "plugins" / "rift_data.py"


def load_nodes(*names, namespace=None):
    tree = ast.parse(EXPLORATION.read_text(encoding="utf-8"))
    selected = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in names
            for target in node.targets
        ):
            selected.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in names:
            selected.append(node)
    module = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(module)
    scope = {"T_State": dict, **(namespace or {})}
    exec(compile(module, str(EXPLORATION), "exec"), scope)
    return scope


def load_rift_data(*names):
    tree = ast.parse(RIFT_DATA.read_text(encoding="utf-8"))
    values = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        target_names = {
            target.id for target in node.targets if isinstance(target, ast.Name)
        }
        for name in names:
            if name in target_names:
                values[name] = ast.literal_eval(node.value)
    return values


class RiftCombatMechanicTests(unittest.TestCase):
    def test_omen_pack_initializes_one_group_state_without_enemy_rows(self):
        initialize = load_nodes(
            "OMEN_PACK_TARGET_NAMES", "_initialize_omen_enemy_units",
        )[
            "_initialize_omen_enemy_units"
        ]
        state = {
            "monster_id": "echoing_pixie",
            "omen_encounter": {
                "kind": "pack", "count": 100,
                "pack_behavior": "echo", "pack_cohesion": 4,
            },
            "turn_combat": {"enemy_pressure": 1.4},
        }
        initialize({}, state)
        pack = state["omen_pack_state"]
        self.assertEqual((100, 100, 1.4), (
            pack["total"], pack["alive"], pack["base_pressure"],
        ))
        self.assertEqual(("echo", 4, 4, []), (
            pack["behavior"], pack["cohesion"],
            pack["max_cohesion"], pack["role_history"],
        ))
        self.assertNotIn("omen_enemy_units", state)

        slime_state = {
            "monster_id": "gluttonous_slime",
            "omen_encounter": {"kind": "pack", "count": 8},
            "turn_combat": {
                "enemy_pressure": 1.1,
                "parts": [
                    {"key": "maw", "name": "吞食胶口", "hp": 20},
                    {"key": "core", "name": "流动核心", "hp": 80, "core": True},
                ],
            },
        }
        initialize({}, slime_state)
        self.assertEqual(
            ["前排胶口", "史莱姆群潮"],
            [part["name"] for part in slime_state["turn_combat"]["parts"]],
        )

    def test_omen_pack_is_one_mobile_group_card_not_one_hundred_enemy_rows(self):
        scope = load_nodes(
            "_resolve_omen_pack_exchange",
            namespace={
                "math": math,
                "_tactic_role": lambda tactic, _intent: tactic,
                "_fold_turn_messages": lambda values: "\n".join(
                    value for value in values if value
                ),
            },
        )
        state = {
            "omen_pack_state": {
                "total": 10, "alive": 10, "base_pressure": 1.4,
                "behavior": "echo", "cohesion": 4, "max_cohesion": 4,
                "role_history": ["稳固协防"],
            },
            "turn_combat": {
                "enemy_hp": 80, "max_enemy_hp": 100,
                "enemy_intent": "assault",
            },
        }
        exchange = scope["_resolve_omen_pack_exchange"](
            state,
            {"text": "本回合", "enemy_defeated": False, "outgoing_damage": 20},
            "强袭猛攻",
        )
        self.assertEqual(7, state["omen_pack_state"]["alive"])
        self.assertEqual(2, state["omen_pack_state"]["cohesion"])
        self.assertAlmostEqual(1.00534, state["turn_combat"]["enemy_pressure"])
        self.assertIn("队形松开 2 格", exchange["text"])
        self.assertIn("扫倒 3 只", exchange["text"])

        source = EXPLORATION.read_text(encoding="utf-8")
        overview = source[source.index("def _omen_enemy_overview"):source.index(
            "def _fast_resolution_available"
        )]
        self.assertIn("群潮：{alive}/{total}｜队形 {cohesion}/{cohesion_max}", overview)
        self.assertNotIn("for index, unit in enumerate(units)", overview.split(
            "units = state.get", 1
        )[0])

    def test_omen_alliance_changes_target_in_the_same_reply(self):
        scope = load_nodes("_extract_omen_enemy_choice", namespace={"re": re})
        state = {
            "omen_active_enemy": 0,
            "omen_enemy_units": [
                {"enemy_state": {"enemy_hp": 40}},
                {"enemy_state": {"enemy_hp": 35}},
            ],
        }
        cleaned, index, error = scope["_extract_omen_enemy_choice"]("1 敌2", state)
        self.assertEqual("1", cleaned)
        self.assertEqual(1, index)
        self.assertEqual("", error)

    def test_omen_alliance_background_monster_keeps_its_native_mechanic(self):
        statuses = []

        def add_status(turn, name, **_kwargs):
            statuses.append(name)

        def apply_adaptive(
            _monster_id, _tactic, role, _target, _state, shadow_turn,
            outgoing, shield, poise, **_kwargs,
        ):
            adaptive = shadow_turn["adaptive_rule"]
            if adaptive.get("kind") == "muted_shadow":
                adaptive["blocked"] = role
            return outgoing, shield, poise, []

        resolve = load_nodes(
            "_resolve_background_alliance_mechanic",
            namespace={
                "_add_turn_status": add_status,
                "_apply_adaptive_player_rule": apply_adaptive,
                "copy": copy,
                "random": random,
            },
        )["_resolve_background_alliance_mechanic"]
        state = {}
        turn = {"combo_points": 2}
        siren = {
            "monster_id": "stardust_siren",
            "enemy_state": {
                "enemy_intent": "binding_song", "song_countdown": 1,
                "parts": [{"key": "harp", "hp": 20}],
            },
        }
        incoming, messages = resolve(
            siren, "强袭猛攻", "强袭猛攻", False, 10, turn, state,
        )
        self.assertEqual(38, incoming)
        self.assertEqual(3, siren["enemy_state"]["song_countdown"])
        self.assertIn("束缚", statuses)
        self.assertTrue(any("缚星终章" in value for value in messages))

        shadow = {
            "monster_id": "whispering_shadow",
            "enemy_state": {
                "enemy_intent": "assault", "parts": [],
                "adaptive_rule": {"kind": "muted_shadow"},
            },
        }
        resolve(shadow, "强袭猛攻", "强袭猛攻", False, 5, turn, state)
        self.assertEqual(
            "强袭猛攻", shadow["enemy_state"]["adaptive_rule"]["blocked"]
        )

    def test_alliance_background_block_is_applied_on_the_next_prompt(self):
        blocked = load_nodes("_adaptive_blocked_tactics")[
            "_adaptive_blocked_tactics"
        ]
        state = {
            "omen_active_enemy": 0,
            "turn_combat": {"adaptive_rule": {}},
            "omen_enemy_units": [
                {"enemy_state": {"enemy_hp": 40, "adaptive_rule": {}}},
                {
                    "enemy_state": {
                        "enemy_hp": 35,
                        "adaptive_rule": {
                            "kind": "muted_shadow", "blocked": "强袭猛攻",
                        },
                    }
                },
            ],
        }
        self.assertEqual({"强袭猛攻"}, blocked(state))

    def test_alliance_research_is_recorded_for_both_real_monsters(self):
        committed = {}

        def commit(_user_id, *, updates, reason):
            committed.update(updates)
            self.assertEqual("rift_battle_research", reason)

        record = load_nodes(
            "_commit_battle_research",
            namespace={
                "get_or_create_user": lambda _user_id: {
                    "rift_monster_evidence": {}, "rift_field_notes": {},
                },
                "commit_progression_operation": commit,
            },
        )["_commit_battle_research"]
        state = {
            "monster_id": "aberrant_eye",
            "turn_combat": {"broken_parts": []},
            "tactical_state": {"kind": "intent"},
            "experienced_mechanics_by_monster": {
                "aberrant_eye": ["adaptive:gaze_habit"],
                "whispering_shadow": ["adaptive:muted_shadow"],
            },
            "omen_enemy_units": [
                {
                    "monster_id": "aberrant_eye",
                    "enemy_state": {"broken_parts": []},
                    "tactical_state": {"kind": "intent"},
                },
                {
                    "monster_id": "whispering_shadow",
                    "enemy_state": {"broken_parts": []},
                    "tactical_state": {"kind": "intent"},
                },
            ],
        }
        record("u1", state, "win")
        evidence = committed["rift_monster_evidence"]
        notes = committed["rift_field_notes"]
        self.assertEqual(1, evidence["aberrant_eye"])
        self.assertEqual(1, evidence["whispering_shadow"])
        self.assertEqual(
            ["adaptive:muted_shadow"],
            notes["whispering_shadow"]["mechanics"],
        )
        self.assertEqual(1, notes["whispering_shadow"]["wins"])

    def test_every_alliance_member_keeps_a_native_combat_rule(self):
        from plugins.rift_omen import ALLIANCE_SCENES

        scope = RiftTurnCombatTests()._scope()
        native = (
            set(scope["ADAPTIVE_MONSTER_RULES"])
            | set(scope["MONSTER_INTENT_DECKS"])
            | {"crystalline_scorpion", "stardust_siren"}
        )
        members = {
            monster_id for scene in ALLIANCE_SCENES
            for monster_id in scene["members"]
        }
        self.assertEqual(12, sum(len(scene["members"]) for scene in ALLIANCE_SCENES))
        self.assertEqual(11, len(members))
        self.assertFalse(members - native)

    def test_quantum_squirrel_original_route_and_loot_are_preserved(self):
        quantum = load_nodes(
            "QUANTUM_SQUIRREL_BAIT_RATE", "QUANTUM_SQUIRREL_BAIT_MIN",
            "QUANTUM_SQUIRREL_BAIT_MAX", "_quantum_squirrel_bait_cost",
            "_quantum_squirrel_loot_profile",
            namespace={"math": math},
        )
        bait_cost = quantum["_quantum_squirrel_bait_cost"]
        self.assertEqual(100, bait_cost({"fish_count": 0}))
        self.assertEqual(890, bait_cost({"fish_count": 13663}))
        self.assertEqual(2420, bait_cost({"fish_count": 37102}))

        monster = load_rift_data("MONSTERS")["MONSTERS"]["quantum_squirrel"]
        self.assertIn(("随机的T1装备箱", 0.1, 1, 1), monster["loot_table"])
        direct = quantum["_quantum_squirrel_loot_profile"](monster, "direct")
        bait = quantum["_quantum_squirrel_loot_profile"](monster, "bait")
        self.assertIs(monster, direct)
        self.assertIn(("随机的T1装备箱", 0.1, 1, 1), direct["loot_table"])
        self.assertNotIn("随机的T1装备箱", {entry[0] for entry in bait["loot_table"]})
        self.assertIn(("随机的T1装备箱", 0.1, 1, 1), monster["loot_table"])
        self.assertEqual(
            "你们的观测使它坍缩到了“掉落了大量宝物并消失”的状态！无数材料从它消失的地方掉了出来。真是好运！",
            monster["flavor_text"]["win"],
        )
        source = EXPLORATION.read_text(encoding="utf-8")
        self.assertIn('win_chances = {"direct": 0.50, "guarded": 0.35, "bait": 0.65}', source)
        self.assertIn("random.uniform(0.10, 0.15)", source)

    def test_fifteen_boss_part_groups_change_live_combat_state(self):
        effect = load_nodes("_part_break_battle_effect")[
            "_part_break_battle_effect"
        ]
        part_groups = {
            "ruined_capital_sentinel": ("lens", "spine"),
            "king_of_rust": ("crown", "furnace"),
            "oracle_of_glitches": ("oracle", "eye"),
            "nexus_of_entropy": ("shell", "pulse"),
            "abyssal_dealer": ("wheel", "contract"),
            "the_unfinished_symphony": ("bow", "note"),
            "nyan_03_genesis_alpha": ("compiler", "memory"),
            "finality_observer": ("scale", "membrane"),
            "yin_yang_arbiter": ("yang", "yin"),
            "forbidden_sealer": ("lock", "wax"),
            "oathbreaker_king": ("crown", "bloodiron"),
            "rogue_prospecting_core": ("probe", "ore"),
            "chaos_lullaby": ("string", "dust"),
            "scribe_of_fate": ("quill", "spine"),
            "the_unwritten_god": ("page", "name"),
        }
        for monster_id, parts in part_groups.items():
            with self.subTest(monster=monster_id):
                turn = {
                    "adaptive_rule": {"kind": "test"},
                    "drowsiness": 2,
                    "fate_written_role": "强袭猛攻",
                    "erased_role": "稳固协防",
                }
                state = {
                    "disabled_equipment_slot": "armor",
                    "disabled_equipment_name": "测试护甲",
                }
                before = repr((turn, state))
                messages = []
                for part in parts:
                    messages.extend(effect(monster_id, part, turn, state))
                self.assertTrue(messages)
                self.assertNotEqual(before, repr((turn, state)))

    def test_starry_shelter_preserves_original_fifty_percent_penalty_immunity(self):
        class FixedRandom:
            value = 0.0

            @classmethod
            def random(cls):
                return cls.value

        scope = load_nodes(
            "_combat_effective_user",
            "_starry_shelter_activated",
            namespace={"random": FixedRandom},
        )
        user = {"nian_equipment": {"charm": "星穹之泪"}}
        state = {}
        self.assertTrue(scope["_starry_shelter_activated"](user, state))
        FixedRandom.value = 0.99
        self.assertTrue(scope["_starry_shelter_activated"](user, state))

        disabled_state = {"disabled_equipment_slot": "charm"}
        FixedRandom.value = 0.0
        self.assertFalse(
            scope["_starry_shelter_activated"](user, disabled_state)
        )

    def test_legacy_undying_oath_keeps_its_exact_twenty_percent_threshold(self):
        scope = load_nodes("_legacy_turn_opening_shield")
        opening_shield = scope["_legacy_turn_opening_shield"]
        self.assertEqual(160, opening_shield("终焉守护之誓", 80, 100))
        self.assertEqual(0, opening_shield("终焉守护之誓", 81, 100))
        self.assertEqual(0, opening_shield("不屈壁垒之铠", 50, 100))
        source = EXPLORATION.read_text(encoding="utf-8")
        self.assertEqual(1, source.count("def _legacy_turn_opening_shield("))
        initializer = source[
            source.index("def _initialize_turn_combat("):
            source.index("def _turn_battle_overview(")
        ]
        self.assertEqual(1, initializer.count("legacy_shield = _legacy_turn_opening_shield("))

    def test_boss_rematch_alias_is_dispatched_by_exploration_handler(self):
        source = EXPLORATION.read_text(encoding="utf-8")
        exploration_handler = source[
            source.index("async def handle_first_receive"):
            source.index("async def _flee_from_combat")
        ]
        loadout_handler = source[
            source.index("async def handle_rift_loadout"):
            source.index("combat_supply_matcher =")
        ]
        self.assertIn('command_name == "首领复战"', exploration_handler)
        self.assertIn("await _start_boss_rematch(", exploration_handler)
        self.assertNotIn('command_name == "首领复战"', loadout_handler)
        rematch = source[
            source.index("async def _start_boss_rematch"):
            source.index("exploration_matcher =")
        ]
        self.assertLess(
            rematch.index("commit_progression_operation("),
            rematch.index("user = get_or_create_user(user_id)", rematch.index("commit_progression_operation(")),
        )
        self.assertLess(
            rematch.index("user = get_or_create_user(user_id)", rematch.index("commit_progression_operation(")),
            rematch.index("await _setup_combat("),
        )

    def test_battle_loadout_text_is_built_before_encounter_copy_uses_it(self):
        source = EXPLORATION.read_text(encoding="utf-8")
        setup = source[source.index("async def _setup_combat"):source.index(
            "async def _perform_exploration"
        )]
        assignment = setup.index(
            "loadout_text = _prepare_battle_loadout(user, state)"
        )
        presentation = setup.index(
            "greenhouse_trip_text, loadout_text"
        )
        self.assertLess(assignment, presentation)

    def test_collector_and_doppelganger_use_observation_lookthrough_copy(self):
        scope = load_nodes("TACTICAL_COUNTERS")
        counters = scope["TACTICAL_COUNTERS"]
        for monster_id in ("the_collector", "doppelganger", "obsidian_golem"):
            with self.subTest(monster=monster_id):
                self.assertTrue(
                    counters[monster_id]["observation_text"].startswith("👁️【看破·")
                )
        source = EXPLORATION.read_text(encoding="utf-8")
        self.assertIn(
            'monster_id == "the_collector"\n            and not state.get("insight_from_observation")',
            source,
        )
        self.assertIn(
            'monster_mechanic = TACTICAL_COUNTERS.get(str(monster_id))', source
        )

    def test_black_hole_disables_highest_power_equipment_without_mutating_loadout(self):
        powers = {"短剑": 20, "重甲": 80, "护符": 30}

        def calculate(user):
            return 100 + sum(
                powers.get(item, 0)
                for item in user.get("nian_equipment", {}).values()
            )

        scope = load_nodes(
            "EQUIPMENT_SLOT_LABELS",
            "_combat_effective_user",
            "_choose_disabled_equipment",
            namespace={"calculate_bond_power": calculate, "random": random},
        )
        user = {
            "nian_equipment": {
                "weapon": "短剑", "armor": "重甲", "charm": "护符",
            }
        }
        state = {}
        text = scope["_choose_disabled_equipment"](
            user, "black_hole_sun", state
        )
        self.assertEqual("armor", state["disabled_equipment_slot"])
        self.assertTrue(
            text.startswith(
                "年年刚想替你拉紧胸甲，甲片上的光却突然被黑洞一口吸走。"
                "她抓了两下，只摸到一片冰凉。\n"
                "🌑【黑洞吞噬】本场【防具·重甲】失效！"
            )
        )
        self.assertIn("【防具·重甲】失效", text)
        self.assertEqual("重甲", user["nian_equipment"]["armor"])
        effective = scope["_combat_effective_user"](user, state)
        self.assertNotIn("armor", effective["nian_equipment"])

    def test_rust_king_disables_only_the_selected_equipped_slot(self):
        class FixedRandom:
            @staticmethod
            def choice(values):
                return values[-1]

        scope = load_nodes(
            "EQUIPMENT_SLOT_LABELS",
            "_combat_effective_user",
            "_choose_disabled_equipment",
            namespace={"calculate_bond_power": lambda user: 100, "random": FixedRandom},
        )
        user = {"nian_equipment": {"weapon": "短剑", "charm": "护符"}}
        state = {}
        scope["_choose_disabled_equipment"](user, "king_of_rust", state)
        self.assertEqual("charm", state["disabled_equipment_slot"])
        self.assertEqual({"weapon": "短剑", "charm": "护符"}, user["nian_equipment"])

    def test_blueprint_drop_is_only_floor_23_at_five_percent_until_owned(self):
        class FixedRandom:
            value = 0.0

            @classmethod
            def random(cls):
                return cls.value

        scope = load_nodes(
            "_should_drop_tactical_analyzer_blueprint",
            namespace={
                "random": FixedRandom,
                "TACTICAL_ANALYZER_BLUEPRINT_FLOOR": 23,
                "TACTICAL_ANALYZER_BLUEPRINT_ITEM": "裂隙镜片改造图",
                "TACTICAL_ANALYZER_BLUEPRINT_DROP_RATE": 0.05,
            },
        )
        should_drop = scope["_should_drop_tactical_analyzer_blueprint"]
        self.assertTrue(should_drop({}, [], 23))
        FixedRandom.value = 0.05
        self.assertFalse(should_drop({}, [], 23))
        FixedRandom.value = 0.0
        self.assertFalse(should_drop({}, [], 22))
        self.assertFalse(should_drop({}, ["裂隙镜片改造图"], 23))
        self.assertFalse(
            should_drop({"tactical_analyzer_upgraded": True}, [], 23)
        )

    def test_all_twelve_first_observation_rewards_have_one_shared_copy_path(self):
        expected = {
            "glitched_mimic": {
                "first_insight_special_claimed": 5000,
                "first_mimic_coin_claimed": 2000,
            },
            "the_collector": {"first_collector_insight_claimed": 3000},
            "doppelganger": {"first_doppelganger_insight_claimed": 3000},
            "chrono_wasp": {"first_chrono_insight_claimed": 800},
            "origami_dragon": {"first_origami_insight_claimed": 600},
            "echoing_nightmare": {"first_echoing_nightmare_insight_claimed": 400},
            "grief_harvester": {"first_grief_harvester_insight_claimed": 650},
            "crystalline_cactoid": {"first_crystalline_cactoid_insight_claimed": 800},
            "obsidian_golem": {"first_obsidian_golem_insight_claimed": 1000},
            "voracious_archive": {"first_voracious_archive_insight_claimed": 1250},
            "starforged_guardian": {"first_starforged_guardian_insight_claimed": 1350},
            "paradox_engine": {"first_paradox_engine_insight_claimed": 1400},
        }
        seen = []

        def claim(_user_id, candidates):
            seen.append(dict(candidates))
            return {
                "fish_count": sum(candidates.values()),
                "claimed_first_rewards": list(candidates),
            }

        scope = load_nodes(
            "_first_observation_reward_messages",
            "_claim_first_observation_rewards",
            namespace={"claim_rift_observation_first_rewards": claim},
        )
        for monster_id, candidates in expected.items():
            with self.subTest(monster=monster_id):
                text, _ = scope["_claim_first_observation_rewards"](
                    "u1", monster_id, {}
                )
                self.assertEqual(candidates, seen[-1])
                self.assertIn("✨【首位看破奖励】", text)

    def test_memory_tactic_is_canonical_and_persisted(self):
        updates = []
        scope = load_nodes(
            "_canonical_rift_tactic", "_record_rift_tactic",
            namespace={
                "update_user_assets_hybrid": lambda user_id, payload: updates.append(
                    (user_id, payload)
                )
            },
        )
        user = {}
        scope["_record_rift_tactic"]("u1", user, "2")
        self.assertEqual("稳固协防", user["last_rift_tactic"])
        self.assertEqual(("u1", {"last_rift_tactic": "稳固协防"}), updates[0])

    def test_only_successful_observation_marks_mechanic_insight(self):
        scope = load_nodes(
            "GENERIC_ENEMY_INTENTS",
            "ADVANCED_ENEMY_INTENTS", "_intent_data", "_tactic_role",
            "_record_battle_chain",
            "_resolve_tactical_state",
            namespace={"random": random},
        )
        for monster_id, tactical_state in {
            "glitched_mimic": {"kind": "mimic", "lid": "咬合"},
            "origami_dragon": {"kind": "origami", "folds": ["翼折", "颈折", "心折"]},
            "chrono_wasp": {"kind": "chrono", "queue": []},
            "grief_harvester": {"kind": "grief", "tide": 2},
            "obsidian_golem": {"kind": "golem", "armor": ["肩甲", "胸甲", "核心甲"]},
            "starforged_guardian": {"kind": "star", "corruption": 2, "stars": 3},
            "voracious_archive": {"kind": "archive", "pages": 2, "recorded": []},
            "paradox_engine": {"kind": "paradox", "rule": "assault", "stance": 2},
            "echoing_nightmare": {"kind": "echo", "echo": ""},
            "crystalline_cactoid": {"kind": "cactoid", "spines": 2},
        }.items():
            with self.subTest(monster=monster_id):
                state = {"tactical_state": tactical_state}
                result = scope["_resolve_tactical_state"](
                    monster_id, "观察弱点", state, observation_success=True
                )
                self.assertTrue(result["counter"])
                self.assertTrue(state["insight_from_observation"])
                self.assertTrue(state["mechanic_insight_triggered"])

                state = {"tactical_state": tactical_state}
                scope["_resolve_tactical_state"](
                    monster_id, "强袭猛攻", state, observation_success=False
                )
                self.assertNotIn("insight_from_observation", state)

    def test_unique_states_change_real_battle_progress(self):
        scope = load_nodes(
            "GENERIC_ENEMY_INTENTS",
            "ADVANCED_ENEMY_INTENTS", "_intent_data", "_tactic_role",
            "_record_battle_chain",
            "_resolve_tactical_state",
            namespace={"random": random},
        )
        resolve = scope["_resolve_tactical_state"]

        mimic = {"tactical_state": {"kind": "mimic", "lid": "咬合"}}
        self.assertTrue(resolve(
            "glitched_mimic", "强袭猛攻", mimic, observation_success=False
        )["complete"])
        self.assertEqual("张口", mimic["tactical_state"]["lid"])
        self.assertTrue(mimic["mimic_bite_risk"])

        origami = {
            "tactical_state": {
                "kind": "origami", "folds": ["翼折", "颈折", "心折"],
            }
        }
        for index in range(3):
            result = resolve(
                "origami_dragon", "稳固协防", origami,
                observation_success=False,
            )
            self.assertEqual(2 - index, len(origami["tactical_state"]["folds"]))
        self.assertTrue(result["complete"])

        chrono = {"tactical_state": {"kind": "chrono", "queue": []}}
        self.assertFalse(resolve(
            "chrono_wasp", "强袭猛攻", chrono, observation_success=False
        )["complete"])
        self.assertTrue(resolve(
            "chrono_wasp", "稳固协防", chrono, observation_success=False
        )["complete"])
        self.assertEqual(
            ["强袭猛攻", "稳固协防"], chrono["tactical_state"]["queue"]
        )

        golem = {
            "tactical_state": {
                "kind": "golem", "armor": ["肩甲", "胸甲", "核心甲"],
            }
        }
        resolve("obsidian_golem", "稳固协防", golem, observation_success=False)
        self.assertEqual(["胸甲", "核心甲"], golem["tactical_state"]["armor"])

        star = {
            "tactical_state": {"kind": "star", "corruption": 2, "stars": 3}
        }
        resolve("starforged_guardian", "强袭猛攻", star, observation_success=False)
        self.assertEqual(2, star["tactical_state"]["stars"])
        resolve("starforged_guardian", "稳固协防", star, observation_success=False)
        self.assertEqual(2, star["tactical_state"]["stars"])
        self.assertEqual(0, star["tactical_state"]["corruption"])

        archive = {
            "tactical_state": {"kind": "archive", "pages": 2, "recorded": []}
        }
        resolve("voracious_archive", "强袭猛攻", archive, observation_success=False)
        resolve("voracious_archive", "强袭猛攻", archive, observation_success=False)
        self.assertEqual(1, archive["tactical_state"]["pages"])
        resolve("voracious_archive", "稳固协防", archive, observation_success=False)
        self.assertEqual([], archive["tactical_state"]["recorded"])

        cactus = {"tactical_state": {"kind": "cactoid", "spines": 2}}
        resolve("crystalline_cactoid", "强袭猛攻", cactus, observation_success=False)
        self.assertEqual(2, cactus["tactical_state"]["spines"])
        resolve("crystalline_cactoid", "稳固协防", cactus, observation_success=False)
        self.assertEqual(1, cactus["tactical_state"]["spines"])

        grief = {"tactical_state": {"kind": "grief", "tide": 2}}
        resolve("grief_harvester", "强袭猛攻", grief, observation_success=False)
        self.assertEqual(3, grief["tactical_state"]["tide"])
        resolve("grief_harvester", "稳固协防", grief, observation_success=False)
        self.assertEqual(2, grief["tactical_state"]["tide"])

        paradox = {
            "tactical_state": {"kind": "paradox", "rule": "assault", "stance": 2}
        }
        first = resolve(
            "paradox_engine", "稳固协防", paradox, observation_success=False
        )
        self.assertFalse(first["complete"])
        self.assertEqual(1, paradox["tactical_state"]["stance"])
        paradox["tactical_state"]["rule"] = "guard"
        second = resolve(
            "paradox_engine", "强袭猛攻", paradox, observation_success=False,
        )
        self.assertTrue(second["complete"])
        self.assertEqual(0, paradox["tactical_state"]["stance"])

        echo = {"tactical_state": {"kind": "echo", "echo": ""}}
        resolve("echoing_nightmare", "强袭猛攻", echo, observation_success=False)
        repeated = resolve(
            "echoing_nightmare", "强袭猛攻", echo, observation_success=False
        )
        self.assertFalse(repeated["complete"])
        opposed = resolve(
            "echoing_nightmare", "稳固协防", echo, observation_success=False
        )
        self.assertTrue(opposed["complete"])

    def test_borrowed_momentum_chain_changes_monster_state(self):
        scope = load_nodes(
            "GENERIC_ENEMY_INTENTS",
            "ADVANCED_ENEMY_INTENTS", "_intent_data", "_tactic_role",
            "_record_battle_chain",
            "_resolve_tactical_state",
            namespace={"random": random},
        )
        resolve = scope["_resolve_tactical_state"]

        origami = {
            "turn_combat": {"enemy_intent": "assault"},
            "tactical_state": {
                "kind": "origami", "folds": ["翼折", "颈折", "心折"],
            }
        }
        resolve("origami_dragon", "稳固协防", origami, observation_success=False)
        origami["turn_combat"]["enemy_intent"] = "guard"
        chained = resolve(
            "origami_dragon", "强袭猛攻", origami, observation_success=False
        )
        self.assertTrue(chained["complete"])
        self.assertEqual("借势反扑", origami["battle_chain_name"])

        star = {
            "turn_combat": {"enemy_intent": "assault"},
            "tactical_state": {"kind": "star", "corruption": 2, "stars": 3}
        }
        resolve("starforged_guardian", "稳固协防", star, observation_success=False)
        star["turn_combat"]["enemy_intent"] = "guard"
        resolve("starforged_guardian", "强袭猛攻", star, observation_success=False)
        self.assertEqual(3, star["tactical_state"]["stars"])

        cactus = {
            "turn_combat": {"enemy_intent": "assault"},
            "tactical_state": {"kind": "cactoid", "spines": 2},
        }
        resolve("crystalline_cactoid", "稳固协防", cactus, observation_success=False)
        cactus["turn_combat"]["enemy_intent"] = "guard"
        chained = resolve(
            "crystalline_cactoid", "强袭猛攻", cactus,
            observation_success=False,
        )
        self.assertTrue(chained["complete"])


class RiftCombatPresentationTests(unittest.TestCase):
    def test_base_view_uses_surface_clues_without_exact_stance_numbers(self):
        scope = load_nodes(
            "_active_turn_parts", "_turn_status_text", "_turn_battle_overview",
            namespace={"_health_bar": lambda ratio: ("■■□□", "", 0)},
        )
        state = {
            "turn_combat": {
                "round": 1, "max_rounds": 5,
                "player_hp": 100, "max_player_hp": 100, "shield": 0,
                "enemy_hp": 80, "max_enemy_hp": 100,
                "enemy_poise": 12, "max_enemy_poise": 60,
                "combo_points": 1, "player_statuses": {}, "skill_cooldowns": {},
                "parts": [],
            }
        }
        ordinary = scope["_turn_battle_overview"](state, deep_scan=False)
        self.assertNotIn("破势 12/60", ordinary)
        self.assertLessEqual(len(ordinary.splitlines()), 3)
        upgraded = scope["_turn_battle_overview"](state, deep_scan=True)
        self.assertIn("破势 12/60", upgraded)

        source = EXPLORATION.read_text(encoding="utf-8")
        prompt = source[
            source.index("def _tactical_round_prompt("):
            source.index("def _record_battle_chain(")
        ]
        self.assertIn("_tactical_clue(monster_id, state)", prompt)
        self.assertNotIn("_masked_intent_clue", prompt)

    def test_analyzer_shows_both_powers_assessment_and_all_three_rates(self):
        scope = load_nodes(
            "_rift_power_assessment", "_combat_choice_prompt",
            namespace={
                "_displayed_bond_power": lambda user, state: 450,
                "_combat_effective_user": lambda user, state: user,
                "_rift_reward_scent": lambda multiplier: "",
                "rift_equipment_success_bonus": lambda user: 0.0,
            },
        )
        user = {"inventory": ["战术分析仪"], "nian_equipment": {}}
        state = {"combat_difficulty": 600, "strategy_success_bonus": 0.0}
        text = scope["_combat_choice_prompt"](
            user, {"difficulty": 600}, state
        )
        self.assertIn("己方战力: 450 VS 敌方战力: 600 (⚠️ 战力劣势)", text)
        self.assertIn("“这家伙有点硬……笨蛋，不许逞强！”", text)
        self.assertIn("1. 强袭猛攻 (胜率:", text)
        self.assertIn("1. 强袭猛攻 (胜率: 70%)", text)
        self.assertIn("2. 稳固协防 (胜率:", text)
        self.assertIn("3. 观察弱点 (观察成功率:", text)

    def test_deep_battle_state_requires_artisan_analyzer_upgrade(self):
        scope = load_nodes(
            "EQUIPMENT_INITIATIVE",
            "GENERIC_ENEMY_INTENTS",
            "ADVANCED_ENEMY_INTENTS", "_intent_data",
            "TACTICAL_BATTLEFIELDS",
            "TACTICAL_BATTLEFIELD_DETAILS",
            "_deep_analyzer_active",
            "_tactical_visible_state",
            "_combat_initiative",
            "_rift_power_assessment",
            "_tactical_analyzer_panel",
            namespace={
                "_displayed_bond_power": lambda user, state: 200,
                "_combat_effective_user": lambda user, state: user,
                "rift_equipment_success_bonus": lambda user: 0.0,
            },
        )
        state = {
            "monster_id": "obsidian_golem",
            "combat_difficulty": 200,
            "tactical_state": {
                "kind": "golem", "armor": ["胸甲", "核心甲"],
            },
            "turn_combat": {
                "enemy_intent": "assault", "player_statuses": {},
            },
        }
        ordinary = scope["_tactical_analyzer_panel"](
            {"inventory": ["战术分析仪"]}, {"difficulty": 200}, state
        )
        self.assertEqual(1, ordinary.count("🔍【战术分析仪】"))
        self.assertNotIn("明确意图", ordinary)
        self.assertNotIn("重甲：2/3", ordinary)
        self.assertNotIn("砸空的重拳会反震重甲", ordinary)

        upgraded = scope["_tactical_analyzer_panel"](
            {
                "inventory": ["战术分析仪"],
                "tactical_analyzer_upgraded": True,
            },
            {"difficulty": 200},
            state,
        )
        self.assertIn("明确意图是【蓄力扑击】", upgraded)
        self.assertIn("重甲：2/3", upgraded)
        self.assertNotIn("砸空的重拳会反震重甲", upgraded)

    def test_plain_prompt_uses_the_approved_short_mobile_copy(self):
        scope = load_nodes(
            "_rift_power_assessment", "_combat_choice_prompt",
            namespace={
                "_displayed_bond_power": lambda user, state: 450,
                "_combat_effective_user": lambda user, state: user,
                "_rift_reward_scent": lambda multiplier: "",
                "rift_equipment_success_bonus": lambda user: 0.0,
            },
        )
        text = scope["_combat_choice_prompt"](
            {"inventory": [], "nian_equipment": {}},
            {"difficulty": 600},
            {"combat_difficulty": 600},
        )
        self.assertIn('🐾 [年年已就位] “笨蛋，看准了再出爪喵！”', text)
        self.assertIn("跟本小姐一起扑！踩空背包会痛哦", text)
        self.assertIn("躲我尾巴后面，挨打不那么疼~", text)
        self.assertIn("星眸凝视，揪出它的小破绽！", text)
        self.assertNotIn("撒烟开溜", text)
        self.assertNotIn("舔了舔小虎牙", text)
        self.assertNotIn("小拳头抵在你的掌心", text)

    def test_omen_rivalry_has_deadly_duel_damage_and_health_bars(self):
        monsters = {
            "winner": {"name": "裂隙噬碑者", "difficulty": 250},
            "loser": {"name": "逢魔熔岩犬", "difficulty": 250},
        }
        scope = load_nodes(
            "_health_bar", "_omen_encounter_text",
            namespace={
                "MONSTERS": monsters,
                "OMEN_DIFFICULTY_MULTIPLIER": 2.0,
            },
        )
        encounter = {
            "kind": "rivalry", "monster_id": "winner",
            "defeated_monster_id": "loser", "injury": 0.30,
            "rivalry_attack_name": "巨岩撞击", "text": "专属争斗文本",
        }
        text = scope["_omen_encounter_text"](encounter, 250, 150, True)
        self.assertIn("⚔️【领域死斗】", text)
        self.assertIn("裂隙噬碑者 VS 逢魔熔岩犬", text)
        self.assertIn("逢魔熔岩犬｜0%｜败退", text)
        self.assertIn("裂隙噬碑者｜30%｜重伤", text)
        self.assertNotIn("原本战力", text)

    def test_omen_pack_has_named_buff_and_exact_final_power(self):
        monsters = {"mob": {"name": "小裂隙魔", "difficulty": 15}}
        scope = load_nodes(
            "_health_bar", "_omen_encounter_text",
            namespace={
                "MONSTERS": monsters,
                "OMEN_DIFFICULTY_MULTIPLIER": 2.0,
            },
        )
        encounter = {
            "kind": "pack", "monster_id": "mob", "count": 25,
            "formation_multiplier": 25.0, "cooperation_multiplier": 1.4,
            "pack_buff_name": "猫薄荷风暴狂热", "text": "专属集群文本",
        }
        text = scope["_omen_encounter_text"](encounter, 15, 1050, True)
        self.assertIn("🌒【黄昏群潮·猫薄荷风暴狂热】", text)
        self.assertIn("小裂隙魔 × 25", text)
        self.assertIn("单只 30｜群潮合力 750", text)
        self.assertIn("【猫薄荷风暴狂热】协作威胁 +40%", text)
        self.assertIn("总威胁 1050", text)
        self.assertNotIn("Buff", text)


class RiftTurnCombatTests(unittest.TestCase):
    def _scope(self):
        return load_nodes(
            "MONSTER_COMBAT_BALANCE", "BOSS_COMBAT_BALANCE",
            "BOSS_PHASE_LABELS", "BOSS_PHASE_REQUIREMENTS",
            "_combat_balance_profile", "_floor_power_band",
            "_calibrated_encounter_difficulty",
            "_persistent_rift_health_after",
            "TURN_PART_PROFILES",
            "ADAPTIVE_MONSTER_RULES",
            "BATTLE_ARTS", "EQUIPMENT_INITIATIVE",
            "GENERIC_ENEMY_INTENTS",
            "ADVANCED_ENEMY_INTENTS", "MONSTER_INTENT_DECKS",
            "_intent_data", "_available_enemy_intents", "_tactic_role",
            "_combat_action_risk_multiplier",
            "_canonical_rift_tactic",
            "_parse_tactical_choice",
            "_roll_next_enemy_intent",
            "_active_turn_parts",
            "_find_turn_part",
            "TARGET_INTERACTION_PROFILES", "TARGET_RESOLUTION_RULES",
            "_target_interaction", "_target_resolution_rule",
            "_target_action_hint", "_target_status_text",
            "_add_turn_status",
            "_tick_turn_statuses",
            "_break_turn_part",
            "_part_break_battle_effect",
            "_sync_core_turn_part",
            "_damage_turn_target",
            "_combat_initiative",
            "_battle_art_cost",
            "_initialize_adaptive_rule",
            "_adaptive_rule_text",
            "_adaptive_blocked_tactics",
            "_adaptive_art_block_reason",
            "_adaptive_numeric_choice",
            "_adaptive_slot_for_tactic",
            "_apply_adaptive_player_rule",
            "_apply_adaptive_enemy_rule",
            "_finish_adaptive_round",
            "_record_battle_chain", "_resolve_tactical_state",
            "EQUIPMENT_TRIGGER_LABELS",
            "_record_equipment_trigger", "_record_named_equipment_trigger",
            "_is_equipment_trigger_message",
            "_fold_turn_messages",
            "_apply_player_hp_damage",
            "_apply_boss_phase_gate",
            "_resolve_turn_exchange",
            namespace={
                "Counter": __import__("collections").Counter,
                "math": __import__("math"),
                "random": random,
                **load_rift_data(
                    "MONSTERS", "RIFT_FLOORS",
                    "EQUIPMENT_TACTICAL_TRAITS",
                    "RIFT_FLOOR_POWER_BAND_ANCHORS",
                    "RIFT_BOSS_DIFFICULTY_BY_FLOOR",
                ),
                "EQUIPMENT_STATS": {
                    "测试短剑": {"power": 30},
                    "测试胸甲": {"power": 20},
                    "测试护符": {"power": 10},
                },
                "_combat_effective_user": lambda user, state: user,
                "rift_equipment_success_bonus": lambda user: 0.0,
            },
        )

    @staticmethod
    def _basic_turn_state(intent, *, enemy_hp=200, max_rounds=4):
        return {
            "monster_id": "whispering_shadow",
            "tactical_state": {"kind": "intent", "intent": intent},
            "turn_combat": {
                "round": 1, "max_rounds": max_rounds,
                "player_hp": 150, "max_player_hp": 150,
                "persistent_hp_start": 150, "temporary_player_hp": 0,
                "shield": 0,
                "enemy_hp": enemy_hp, "max_enemy_hp": enemy_hp,
                "enemy_poise": 100, "max_enemy_poise": 100,
                "enemy_pressure": 1.0, "boss_phase": 1, "is_boss": False,
                "enemy_intent": intent, "player_statuses": {},
                "combo_points": 0,
                "skill_cooldowns": {
                    "破位战技": 0, "反击战技": 0, "净律战技": 0,
                },
                "parts": [], "broken_parts": [], "rewarded_parts": [],
            },
            "strategy_success_bonus": 0.0,
            "strategy_penalty_multiplier": 1.0,
            "directed_part_rewards": [],
        }

    def test_every_monster_and_boss_has_an_explicit_balance_profile(self):
        data_tree = ast.parse(RIFT_DATA.read_text(encoding="utf-8"))
        monsters = ast.literal_eval(next(
            node.value for node in data_tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "MONSTERS"
        ))
        scope = self._scope()
        normal_balance = scope["MONSTER_COMBAT_BALANCE"]
        boss_balance = scope["BOSS_COMBAT_BALANCE"]
        self.assertEqual(set(monsters) | {"hellfire_beast"}, set(normal_balance))
        self.assertEqual(set(boss_balance), set(scope["BOSS_PHASE_LABELS"]))
        self.assertEqual(18, len(boss_balance))
        self.assertGreater(len(set(normal_balance.values())), 20)
        for monster_id, (hp, poise, rounds, pressure) in normal_balance.items():
            with self.subTest(monster=monster_id):
                self.assertGreaterEqual(hp, 95)
                self.assertGreaterEqual(poise, 50)
                self.assertIn(rounds, {4, 5})
                self.assertGreaterEqual(pressure, 0.9)
        for monster_id, (hp, poise, rounds, pressure) in boss_balance.items():
            with self.subTest(boss=monster_id):
                self.assertGreaterEqual(hp, 160)
                self.assertGreaterEqual(poise, 105)
                self.assertIn(rounds, {6, 7, 8, 9, 10})
                self.assertGreaterEqual(pressure, 1.1)
        normal = scope["_combat_balance_profile"](
            "ruined_capital_sentinel", {}
        )
        boss = scope["_combat_balance_profile"](
            "ruined_capital_sentinel", {"is_boss_encounter": True}
        )
        self.assertEqual("精英", normal["tier"])
        self.assertEqual("首领", boss["tier"])
        self.assertGreater(boss["hp"], normal["hp"])

    def test_target_system_is_not_applied_to_every_monster_or_every_concept(self):
        from plugins.rift_data import MONSTERS

        scope = self._scope()
        profiles = scope["TURN_PART_PROFILES"]
        interactions = scope["TARGET_INTERACTION_PROFILES"]
        semantic = scope["TARGET_RESOLUTION_RULES"]
        self.assertEqual(73, len(MONSTERS))
        self.assertEqual(27, len(profiles))
        self.assertEqual(46, len(set(MONSTERS) - set(profiles)))
        self.assertNotIn("whispering_shadow", profiles)
        self.assertNotIn("data_wraith", profiles)
        self.assertNotIn("silent_watcher", profiles)
        self.assertEqual(9, len(set(profiles) - set(interactions)))
        self.assertEqual(5, len(semantic))
        self.assertEqual(7, sum(len(targets) for targets in semantic.values()))

    def test_all_seventy_three_monsters_have_at_least_one_executable_decision_layer(self):
        from plugins.rift_data import MONSTERS

        scope = self._scope()
        tactical = {
            "glitched_mimic", "origami_dragon", "chrono_wasp",
            "grief_harvester", "obsidian_golem", "starforged_guardian",
            "voracious_archive", "paradox_engine", "echoing_nightmare",
            "crystalline_cactoid",
        }
        special = {
            monster_id for monster_id, monster in MONSTERS.items()
            if monster.get("type") in {
                "pure_random", "special_choice", "stat_check", "dynamic_difficulty",
            } or monster.get("strategy_mechanic")
        }
        covered = (
            set(scope["TURN_PART_PROFILES"])
            | set(scope["ADAPTIVE_MONSTER_RULES"])
            | set(scope["MONSTER_INTENT_DECKS"])
            | tactical | special | {"memory_devourer"}
        )
        self.assertEqual(set(MONSTERS), covered & set(MONSTERS))

    def test_wrong_assault_has_real_damage_and_survival_cost(self):
        scope = self._scope()
        correct = self._basic_turn_state("guard")
        wrong = self._basic_turn_state("assault")
        correct_result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", correct,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": True}, combat_user={"nian_equipment": {}},
        )
        wrong_result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", wrong,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False}, combat_user={"nian_equipment": {}},
        )
        correct_turn = correct["turn_combat"]
        wrong_turn = wrong["turn_combat"]
        self.assertGreater(200 - correct_turn["enemy_hp"], 200 - wrong_turn["enemy_hp"])
        self.assertGreater(correct_turn["player_hp"], wrong_turn["player_hp"])
        self.assertEqual(1, wrong_turn["exposure"])
        self.assertIn("蛮力全擦着空当滑走", wrong_result["text"])
        self.assertNotIn("蛮力全擦着空当滑走", correct_result["text"])

    def test_new_high_tier_effects_change_turn_outcomes_instead_of_only_text(self):
        scope = self._scope()

        plain_attack = self._basic_turn_state("guard", enemy_hp=500)
        ember_attack = self._basic_turn_state("guard", enemy_hp=500)
        scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", plain_attack,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False},
            combat_user={"nian_equipment": {}},
        )
        ember_result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", ember_attack,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False},
            combat_user={"nian_equipment": {"weapon": "烬星裁决"}},
        )
        self.assertLess(
            ember_attack["turn_combat"]["enemy_hp"],
            plain_attack["turn_combat"]["enemy_hp"],
        )
        self.assertIn("猛攻伤害提高 18%", ember_result["text"])

        plain_miss = self._basic_turn_state("assault", enemy_hp=500)
        lamp_miss = self._basic_turn_state("assault", enemy_hp=500)
        scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", plain_miss,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False},
            combat_user={"nian_equipment": {}},
        )
        lamp_result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", lamp_miss,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False},
            combat_user={"nian_equipment": {"charm": "归途长明灯"}},
        )
        self.assertGreater(
            lamp_miss["turn_combat"]["player_hp"],
            plain_miss["turn_combat"]["player_hp"],
        )
        self.assertEqual(0, lamp_miss["turn_combat"]["exposure"])
        self.assertIn("反击降低 40%", lamp_result["text"])

        rest_state = self._basic_turn_state("guard", enemy_hp=500)
        rest_state["turn_combat"]["enemy_poise"] = 1
        rest_state["turn_combat"]["player_statuses"] = {
            "迟缓": {"turns": 2, "damage": 0}
        }
        rest_result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", rest_state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False},
            combat_user={"nian_equipment": {"charm": "命运的休止符"}},
        )
        self.assertEqual(150, rest_state["turn_combat"]["player_hp"])
        self.assertTrue(rest_state["turn_combat"]["rest_mark_used"])
        self.assertIn("休止", rest_result["text"])

        rahmu_state = self._basic_turn_state("guard", enemy_hp=500)
        rahmu_state["turn_combat"]["enemy_poise"] = 1
        rahmu_result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", rahmu_state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False},
            combat_user={"nian_equipment": {"charm": "拉赫姆的残破核心"}},
        )
        self.assertTrue(rahmu_state["turn_combat"]["rahmu_break_used"])
        self.assertIn("追加 60 点伤害", rahmu_result["text"])

        vow_state = self._basic_turn_state("guard", enemy_hp=500)
        vow_result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", vow_state,
            bond_power=50, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False},
            combat_user={"nian_equipment": {"weapon": "誓约胜利之剑"}},
        )
        self.assertEqual(2, vow_state["turn_combat"]["combo_points"])
        self.assertIn("本次伤害提高 15%", vow_result["text"])

    def test_extra_bond_power_does_not_turn_a_wrong_assault_into_a_right_one(self):
        scope = self._scope()
        matched_power = self._basic_turn_state("assault", enemy_hp=500)
        overwhelming_power = self._basic_turn_state("assault", enemy_hp=500)
        for power, state in ((100, matched_power), (225, overwhelming_power)):
            scope["_resolve_turn_exchange"](
                "whispering_shadow", "强袭猛攻", "", state,
                bond_power=power, difficulty=100, observation_success=False,
                tactical_outcome={"complete": False},
                combat_user={"nian_equipment": {}},
            )
        matched_damage = 500 - matched_power["turn_combat"]["enemy_hp"]
        overwhelming_damage = 500 - overwhelming_power["turn_combat"]["enemy_hp"]
        self.assertEqual(matched_damage, overwhelming_damage)
        self.assertLessEqual(overwhelming_damage, 10)

    def test_one_assault_keeps_the_high_loss_risk_for_the_whole_battle(self):
        risk = self._scope()["_combat_action_risk_multiplier"]
        recorded = risk("稳固协防", "稳固协防")
        recorded = max(recorded, risk("强袭猛攻", "强袭猛攻"))
        recorded = max(recorded, risk("稳固协防", "稳固协防"))
        self.assertEqual(2.0, recorded)
        self.assertEqual(2.0, risk("羁绊连携", "观察弱点"))
        self.assertEqual(0.5, risk("反击战技", "稳固协防"))

    def test_observation_insight_is_saved_for_the_next_assault(self):
        scope = self._scope()
        state = self._basic_turn_state("conceal", enemy_hp=250)
        scope["_resolve_turn_exchange"](
            "whispering_shadow", "观察弱点", "", state,
            bond_power=100, difficulty=100, observation_success=True,
            tactical_outcome={"complete": False}, combat_user={"nian_equipment": {}},
        )
        self.assertEqual(1.8, state["turn_insight_multiplier"])
        state["turn_combat"]["enemy_intent"] = "guard"
        state["tactical_state"] = {"kind": "intent", "intent": "guard"}
        result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "强袭猛攻", "", state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": True}, combat_user={"nian_equipment": {}},
        )
        self.assertNotIn("turn_insight_multiplier", state)
        self.assertIn("会心一爪", result["text"])

    def test_boss_phase_gate_requires_parts_and_never_skips_a_phase(self):
        scope = self._scope()
        turn = {
            "enemy_hp": 0, "max_enemy_hp": 200,
            "enemy_poise": 0, "max_enemy_poise": 100,
            "is_boss": True, "boss_phase": 1, "broken_parts": [],
        }
        blocked = scope["_apply_boss_phase_gate"](
            "spirit_of_the_emerald_ancient", {}, turn
        )
        self.assertEqual(124, turn["enemy_hp"])
        self.assertEqual(1, turn["boss_phase"])
        self.assertIn("先击碎", blocked[0])
        turn["broken_parts"] = ["roots"]
        phase_two = scope["_apply_boss_phase_gate"](
            "spirit_of_the_emerald_ancient", {}, turn
        )
        self.assertEqual(2, turn["boss_phase"])
        self.assertIn("年轮苏醒", phase_two[0])
        turn["enemy_hp"] = 0
        phase_three = scope["_apply_boss_phase_gate"](
            "spirit_of_the_emerald_ancient", {}, turn
        )
        self.assertEqual(64, turn["enemy_hp"])
        self.assertEqual(3, turn["boss_phase"])
        self.assertIn("古根暴长", phase_three[0])

    def test_round_limit_is_a_loss_until_enemy_hp_reaches_zero(self):
        scope = self._scope()
        state = self._basic_turn_state("assault", enemy_hp=300, max_rounds=1)
        result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "稳固协防", "", state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": True}, combat_user={"nian_equipment": {}},
        )
        self.assertTrue(result["round_limit"])
        self.assertFalse(result["enemy_defeated"])
        source = EXPLORATION.read_text(encoding="utf-8")
        self.assertNotIn(
            'int(turn.get("enemy_hp", 0))\n                    <= int(turn.get("player_hp", 0))',
            source,
        )

    def test_temporary_hp_never_becomes_persistent_rift_health(self):
        persistent = self._scope()["_persistent_rift_health_after"]
        user = {"rift_health": 120, "max_rift_health": 150}
        state = {"turn_combat": {"player_hp": 135, "temporary_player_hp": 15}}
        self.assertEqual(120, persistent(user, state, defeated=False))
        self.assertEqual(0, persistent(user, state, defeated=True))

    def test_repeatable_battle_healing_cannot_raise_daily_rift_health(self):
        persistent = self._scope()["_persistent_rift_health_after"]
        user = {"rift_health": 80, "max_rift_health": 150}
        healed_above_entry = {
            "turn_combat": {
                "persistent_hp_start": 80,
                "player_hp": 105,
                "temporary_player_hp": 0,
            }
        }
        healed_after_damage = {
            "turn_combat": {
                "persistent_hp_start": 80,
                "player_hp": 67,
                "temporary_player_hp": 0,
            }
        }
        self.assertEqual(
            80, persistent(user, healed_above_entry, defeated=False)
        )
        self.assertEqual(
            67, persistent(user, healed_after_damage, defeated=False)
        )

    def test_remaining_monsters_have_executable_rules(self):
        scope = self._scope()
        rules = scope["ADAPTIVE_MONSTER_RULES"]
        self.assertEqual(44, len(rules))
        self.assertEqual(44, len({kind for kind, _title in rules.values()}))
        self.assertEqual(44, len({title for _kind, title in rules.values()}))
        self.assertNotIn("quantum_squirrel", rules)
        self.assertNotIn("memory_devourer", rules)
        self.assertEqual("collector_heist", rules["the_collector"][0])
        self.assertEqual("hero_pattern", rules["forgotten_hero_echo"][0])
        self.assertEqual("null_reserve", rules["null_sentinel"][0])

        source = EXPLORATION.read_text(encoding="utf-8")
        executable_start = source.index("def _apply_adaptive_player_rule")
        executable = source[
            executable_start:
            source.index("TURN_FEATURED_MONSTERS", executable_start)
        ]
        for monster_id, (kind, title) in rules.items():
            with self.subTest(monster=monster_id):
                self.assertIn(f'kind == "{kind}"', executable)
                state = {
                    "turn_combat": {
                        "shield": 20,
                        "combo_points": 1,
                        "parts": [
                            {"key": "shell", "name": "外壳", "hp": 30, "max_hp": 30, "core": False},
                            {"key": "core", "name": "核心", "hp": 100, "max_hp": 100, "core": True},
                        ],
                    },
                    "battle_meal_profile": {},
                }
                user = {
                    "nian_equipment": {
                        "weapon": "测试短剑",
                        "armor": "测试胸甲",
                        "charm": "测试护符",
                    }
                }
                scope["_initialize_adaptive_rule"](monster_id, user, state)
                self.assertEqual(kind, state["turn_combat"]["adaptive_rule"]["kind"])
                self.assertIn(title, scope["_adaptive_rule_text"](state))

    def test_adaptive_rules_change_inputs_equipment_parts_and_resources(self):
        scope = self._scope()

        corrupted = {
            "turn_combat": {"adaptive_rule": {
                "kind": "corrupted_signal", "corrupted_role": "强袭猛攻",
            }}
        }
        self.assertEqual(
            "1 左翼", scope["_adaptive_numeric_choice"]("1 左翼", corrupted)
        )

        muted_turn = {
            "combo_points": 1, "last_player_role": "", "player_statuses": {},
            "adaptive_rule": {"kind": "muted_shadow", "title": "影子"},
        }
        muted_state = {"turn_combat": muted_turn}
        scope["_apply_adaptive_player_rule"](
            "whispering_shadow", "强袭猛攻", "强袭猛攻", None,
            muted_state, muted_turn, 30, 0, 8, observation_success=False,
        )
        self.assertEqual({"强袭猛攻"}, scope["_adaptive_blocked_tactics"](muted_state))

        hot_gear = {"turn_combat": {"adaptive_rule": {
            "kind": "gear_heat", "heat": {"weapon": 2, "armor": 0, "charm": 0},
        }}}
        self.assertIn("降温", scope["_adaptive_art_block_reason"]("破位战技", hot_gear))

        hunger_turn = {
            "shield": 40, "combo_points": 1,
            "adaptive_rule": {"kind": "resource_hunger"},
        }
        hunger_text = scope["_finish_adaptive_round"](hunger_turn)
        self.assertEqual(22, hunger_turn["shield"])
        self.assertTrue(any("咬走" in line for line in hunger_text))

        part = {"key": "shell", "name": "外壳", "hp": 30, "max_hp": 30, "core": False}
        fortress_turn = {
            "parts": [part], "combo_points": 0, "last_player_role": "",
            "player_statuses": {},
            "adaptive_rule": {"kind": "rotating_fortress", "exposed": "shell"},
        }
        damage, _shield, poise, text = scope["_apply_adaptive_player_rule"](
            "ruined_capital_sentinel", "强袭猛攻", "强袭猛攻", part,
            {"turn_combat": fortress_turn}, fortress_turn,
            20, 0, 8, observation_success=False,
        )
        self.assertEqual(28, damage)
        self.assertEqual(16, poise)
        self.assertTrue(any("缺口" in line for line in text))

    def test_p0_rules_change_real_outcomes_instead_of_renaming_buttons(self):
        scope = self._scope()
        apply_rule = scope["_apply_adaptive_player_rule"]

        glitch_turn = {
            "combo_points": 0, "last_player_role": "", "player_statuses": {},
            "adaptive_rule": {
                "kind": "corrupted_signal", "corrupted": "强袭猛攻",
                "decoded": False,
            },
        }
        damage, shield, poise, _ = apply_rule(
            "flickering_glitch_sprite", "强袭猛攻", "强袭猛攻", None,
            {"turn_combat": glitch_turn}, glitch_turn,
            100, 10, 5, observation_success=False,
        )
        self.assertEqual((60, 6, 5, 8), (
            damage, shield, poise,
            glitch_turn["adaptive_rule"]["incoming_flat"],
        ))
        glitch_turn["adaptive_rule"].update({
            "corrupted": "强袭猛攻", "decoded": True,
        })
        damage, _shield, poise, _ = apply_rule(
            "flickering_glitch_sprite", "强袭猛攻", "强袭猛攻", None,
            {"turn_combat": glitch_turn}, glitch_turn,
            100, 0, 5, observation_success=False,
        )
        self.assertEqual((135, 13), (damage, poise))

        watcher_turn = {
            "combo_points": 0, "last_player_role": "", "player_statuses": {},
            "adaptive_rule": {
                "kind": "watcher_decoy", "watched": "强袭猛攻", "decoys": [],
            },
        }
        for role in ("稳固协防", "观察弱点"):
            apply_rule(
                "silent_watcher", role, role, None,
                {"turn_combat": watcher_turn}, watcher_turn,
                20, 10, 5, observation_success=role == "观察弱点",
            )
        self.assertEqual(1, watcher_turn["combo_points"])
        self.assertEqual("观察弱点", watcher_turn["adaptive_rule"]["watched"])

        dream_turn = {
            "combo_points": 0, "last_player_role": "", "player_statuses": {},
            "adaptive_rule": {"kind": "dream_depth", "depth": 4},
        }
        damage, shield, poise, _ = apply_rule(
            "sandman_of_shattered_dreams", "观察弱点", "观察弱点", None,
            {"turn_combat": dream_turn}, dream_turn,
            20, 0, 5, observation_success=True,
        )
        self.assertEqual((20, 0, 15, 1, 2), (
            damage, shield, poise, dream_turn["combo_points"],
            dream_turn["adaptive_rule"]["depth"],
        ))

        muse_turn = {
            "combo_points": 0, "last_player_role": "", "player_statuses": {},
            "adaptive_rule": {
                "kind": "muse_chains",
                "chains": {"强袭猛攻": "怒火", "稳固协防": "铁壁"},
            },
        }
        damage, _shield, _poise, _ = apply_rule(
            "chained_muse", "强袭猛攻", "强袭猛攻", None,
            {"turn_combat": muse_turn}, muse_turn,
            100, 0, 5, observation_success=False,
        )
        self.assertEqual(130, damage)
        self.assertEqual(12, muse_turn["adaptive_rule"]["incoming_flat"])
        self.assertNotIn("强袭猛攻", muse_turn["adaptive_rule"]["chains"])

    def test_nonphysical_targets_require_semantic_actions_and_never_take_hp_damage(self):
        scope = self._scope()
        damage_target = scope["_damage_turn_target"]
        profile = scope["TURN_PART_PROFILES"]["mirror_realm_phantom"]
        parts = [{
            "key": raw["key"], "name": raw["name"],
            "hp": raw["hp"], "max_hp": raw["hp"],
            "core": raw.get("core", False),
            **({"resolution_progress": 0, "resolution_roles": []}
               if raw["key"] in {"left_mirror", "right_mirror"} else {}),
        } for raw in profile["parts"]]
        turn = {
            "parts": parts, "broken_parts": [], "rewarded_parts": [],
            "max_enemy_hp": 100, "combo_points": 0,
        }
        state = {"turn_combat": turn, "directed_part_rewards": []}
        left = next(part for part in parts if part["key"] == "left_mirror")

        body, messages = damage_target(
            "mirror_realm_phantom", state, turn, left["name"], 999,
            action="稳固协防", role="稳固协防",
        )
        self.assertEqual((0, 0, left["max_hp"]), (
            body, left["resolution_progress"], left["hp"],
        ))
        self.assertTrue(any("没有变化" in line for line in messages))

        first, first_messages = damage_target(
            "mirror_realm_phantom", state, turn, left["name"], 999,
            action="强袭猛攻", role="强袭猛攻",
        )
        second, second_messages = damage_target(
            "mirror_realm_phantom", state, turn, left["name"], 999,
            action="强袭猛攻", role="强袭猛攻",
        )
        self.assertEqual(0, first)
        self.assertGreater(second, 0)
        self.assertEqual((2, 0), (left["resolution_progress"], left["hp"]))
        self.assertFalse(any("承受 999" in line for line in first_messages + second_messages))

    def test_unwritten_name_requires_three_distinct_base_tactics(self):
        scope = self._scope()
        raw = next(
            value for value in scope["TURN_PART_PROFILES"]["the_unwritten_god"]["parts"]
            if value["key"] == "name"
        )
        name = {
            "key": raw["key"], "name": raw["name"],
            "hp": raw["hp"], "max_hp": raw["hp"], "core": False,
            "resolution_progress": 0, "resolution_roles": [],
        }
        turn = {
            "parts": [name], "broken_parts": [], "rewarded_parts": [],
            "max_enemy_hp": 100, "combo_points": 0,
        }
        state = {"turn_combat": turn, "directed_part_rewards": []}
        for role in ("强袭猛攻", "强袭猛攻", "稳固协防", "观察弱点"):
            scope["_damage_turn_target"](
                "the_unwritten_god", state, turn, name["name"], 100,
                action=role, role=role,
            )
        self.assertEqual(["强袭猛攻", "稳固协防", "观察弱点"], name["resolution_roles"])
        self.assertEqual((3, 0), (name["resolution_progress"], name["hp"]))

    def test_left_and_right_targets_disable_different_enemy_actions(self):
        scope = self._scope()
        cases = {
            "deepdream_jellyfish": ("left_tentacle", "tentacle_sweep", "right_tentacle", "dream_pulse"),
            "mirror_realm_phantom": ("left_mirror", "mirror_assault", "right_mirror", "mirror_guard"),
            "moonlit_moth": ("left_wing", "moon_dust", "right_wing", "moon_sweep"),
            "moonshadow_moth": ("left_wing", "shadow_copy", "right_wing", "shadow_pincer"),
            "guardian_drake": ("left_wing", "star_dive", "right_wing", "wing_guard"),
        }
        for monster_id, (left_key, left_intent, right_key, right_intent) in cases.items():
            with self.subTest(monster=monster_id):
                parts = [{
                    "key": raw["key"], "hp": raw["hp"],
                    "core": raw.get("core", False),
                } for raw in scope["TURN_PART_PROFILES"][monster_id]["parts"]]
                initial = scope["_available_enemy_intents"](monster_id, parts, {})
                self.assertIn(left_intent, initial)
                self.assertIn(right_intent, initial)
                next(part for part in parts if part["key"] == left_key)["hp"] = 0
                after_left = scope["_available_enemy_intents"](monster_id, parts, {})
                self.assertNotIn(left_intent, after_left)
                self.assertIn(right_intent, after_left)

        background = load_nodes(
            "_resolve_background_alliance_mechanic",
            namespace={
                "copy": copy,
                "_add_turn_status": lambda *_args, **_kwargs: None,
                "_apply_adaptive_player_rule": lambda *args, **_kwargs: (
                    args[6], args[7], args[8], [],
                ),
            },
        )["_resolve_background_alliance_mechanic"]
        left_turn = {"shield": 10, "combo_points": 1}
        left = {
            "monster_id": "crystalline_scorpion",
            "enemy_state": {
                "enemy_intent": "assault", "adaptive_rule": {},
                "parts": [
                    {"key": "left_claw", "hp": 1},
                    {"key": "right_claw", "hp": 0},
                    {"key": "tail", "hp": 0},
                ],
            },
        }
        background(left, "强袭猛攻", "强袭猛攻", False, 10, left_turn, {})
        self.assertEqual((4, 1), (left_turn["shield"], left_turn["combo_points"]))

        right_turn = {"shield": 10, "combo_points": 1}
        right = copy.deepcopy(left)
        right["enemy_state"]["parts"][0]["hp"] = 0
        right["enemy_state"]["parts"][1]["hp"] = 1
        background(right, "强袭猛攻", "强袭猛攻", False, 10, right_turn, {})
        self.assertEqual((10, 0), (right_turn["shield"], right_turn["combo_points"]))

    def test_tactical_input_can_choose_a_real_body_part(self):
        parse = self._scope()["_parse_tactical_choice"]
        self.assertEqual(("强袭猛攻", "左翼"), parse("1 左翼"))
        self.assertEqual(("强袭猛攻", "尾刺"), parse("攻击蝎尾"))
        self.assertEqual(("强袭猛攻", "核心"), parse("强袭猛攻 躯干"))
        self.assertEqual(("稳固协防", ""), parse("2"))

    def test_scorpion_tail_break_changes_state_and_grants_manual_reward(self):
        scope = self._scope()
        parts = [
            {
                "key": part["key"], "name": part["name"],
                "hp": part["hp"], "max_hp": part["hp"],
                "core": part.get("core", False),
            }
            for part in scope["TURN_PART_PROFILES"]["crystalline_scorpion"]["parts"]
        ]
        state = {
            "tactical_state": {"kind": "intent", "intent": "guard"},
            "turn_combat": {
                "round": 1, "max_rounds": 5,
                "player_hp": 100, "max_player_hp": 100, "shield": 0,
                "enemy_hp": 100, "max_enemy_hp": 100,
                "enemy_intent": "guard", "player_statuses": {},
                "parts": parts, "broken_parts": [], "rewarded_parts": [],
            },
            "strategy_success_bonus": 0.0,
            "strategy_penalty_multiplier": 1.0,
            "directed_part_rewards": [],
        }
        result = scope["_resolve_turn_exchange"](
            "crystalline_scorpion", "强袭猛攻", "尾刺", state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": True},
        )
        self.assertIn("tail", state["turn_combat"]["broken_parts"])
        self.assertEqual(["晶蝎尾棘"], state["directed_part_rewards"])
        self.assertIn("击破·尾刺", result["text"])
        self.assertNotIn("晶毒", state["turn_combat"]["player_statuses"])

    def test_guard_creates_shield_and_damage_is_applied_each_round(self):
        scope = self._scope()
        state = {
            "tactical_state": {"kind": "intent", "intent": "assault"},
            "turn_combat": {
                "round": 1, "max_rounds": 3,
                "player_hp": 100, "max_player_hp": 100, "shield": 0,
                "enemy_hp": 100, "max_enemy_hp": 100,
                "enemy_intent": "assault", "player_statuses": {},
                "parts": [], "broken_parts": [], "rewarded_parts": [],
            },
            "strategy_success_bonus": 0.0,
            "strategy_penalty_multiplier": 1.0,
        }
        result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "稳固协防", "", state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": True},
        )
        turn = state["turn_combat"]
        self.assertLess(turn["enemy_hp"], 100)
        self.assertGreaterEqual(turn["shield"], 0)
        self.assertIn("护盾挡下", result["text"])

    def test_combat_supplies_follow_approved_costs(self):
        recipes = load_nodes("RIFT_COMBAT_SUPPLY_RECIPES")[
            "RIFT_COMBAT_SUPPLY_RECIPES"
        ]
        wedge = recipes["裂晶破甲楔"]
        self.assertEqual(500, wedge["fish_cost"])
        self.assertEqual(
            {
                "暗影晶体": 8, "破损的零件": 15,
                "机械齿轮": 12, "奇怪的矿石": 10,
            },
            wedge["materials"],
        )
        incense = recipes["醒梦熏香"]
        self.assertEqual(1000, incense["fish_cost"])
        self.assertEqual(10, incense["materials"]["破碎的梦境碎片"])
        self.assertEqual(30, incense["materials"]["虚空残渣"])
        self.assertEqual(5, incense["materials"]["安抚的熏香"])
        self.assertEqual(20, incense["materials"]["光之麦粒"])

    def test_hot_fish_ration_uses_exact_requested_recipe(self):
        recipes = load_nodes("RIFT_COMBAT_SUPPLY_RECIPES")[
            "RIFT_COMBAT_SUPPLY_RECIPES"
        ]
        ration = recipes["热鱼口粮"]
        self.assertEqual({"小杂鱼": 10}, ration["materials"])
        self.assertEqual(1, ration["seasonal_crop_cost"])
        self.assertEqual(0, ration["fish_cost"])
        self.assertEqual("meal", ration["slot"])

    def test_guardian_wings_and_chimera_heads_rewrite_mechanics(self):
        scope = self._scope()
        guardian_parts = [dict(value, max_hp=value["hp"]) for value in scope["TURN_PART_PROFILES"]["guardian_drake"]["parts"]]
        self.assertIn("star_dive", scope["_available_enemy_intents"]("guardian_drake", guardian_parts, {}))
        for part in guardian_parts:
            if part["key"] in {"left_wing", "right_wing"}:
                part["hp"] = 0
        deck = scope["_available_enemy_intents"]("guardian_drake", guardian_parts, {})
        self.assertNotIn("star_dive", deck)
        self.assertIn("ground_sweep", deck)

        turn = {"enemy_poise": 60, "combo_points": 0}
        text = scope["_part_break_battle_effect"](
            "primordial_chimera", "dragon_head", turn
        )
        self.assertEqual("dragon_head", turn["first_head_broken"])
        self.assertEqual(["goat_head", "serpent_head"], turn["frenzied_heads"])
        self.assertIn("多首狂暴", text[0])

    def test_time_wyrm_shifts_future_intent_into_current_queue(self):
        scope = self._scope()
        parts = [dict(value, max_hp=value["hp"]) for value in scope["TURN_PART_PROFILES"]["sands_of_time_wyrm"]["parts"]]
        state = {
            "monster_id": "sands_of_time_wyrm",
            "tactical_state": {"kind": "intent", "intent": "sand_bite"},
            "turn_combat": {
                "enemy_intent": "sand_bite",
                "next_enemy_intent": "future_ambush",
                "parts": parts,
            },
        }
        scope["_roll_next_enemy_intent"](state)
        self.assertEqual("future_ambush", state["turn_combat"]["enemy_intent"])
        self.assertIn(
            state["turn_combat"]["next_enemy_intent"],
            scope["MONSTER_INTENT_DECKS"]["sands_of_time_wyrm"],
        )

    def test_skill_cooldown_combo_and_hot_ration_are_real_state(self):
        scope = self._scope()
        base_turn = {
            "round": 1, "max_rounds": 5,
            "player_hp": 55, "max_player_hp": 100, "shield": 0,
            "enemy_hp": 100, "max_enemy_hp": 100,
            "enemy_poise": 60, "max_enemy_poise": 60,
            "enemy_intent": "assault", "player_statuses": {},
            "combo_points": 0,
            "skill_cooldowns": {"破位战技": 0, "反击战技": 0, "净律战技": 0},
            "parts": [], "broken_parts": [], "rewarded_parts": [],
        }
        state = {
            "monster_id": "whispering_shadow",
            "tactical_state": {"kind": "intent", "intent": "assault"},
            "turn_combat": base_turn,
            "strategy_success_bonus": 0.0,
            "strategy_penalty_multiplier": 1.0,
            "battle_meal": "热鱼口粮",
        }
        result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "破位战技", "", state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": True},
        )
        turn = state["turn_combat"]
        self.assertEqual(2, turn["skill_cooldowns"]["破位战技"])
        self.assertTrue(turn["hot_ration_used"])
        self.assertIn("热鱼口粮", result["text"])

    def test_one_equipment_art_uses_slot_five_and_costs_two_combo(self):
        scope = self._scope()
        self.assertEqual(
            ("破位战技", "核心"),
            scope["_parse_tactical_choice"]("5 核心", "破位战技"),
        )
        turn = {
            "round": 1, "max_rounds": 5,
            "player_hp": 100, "max_player_hp": 100, "shield": 0,
            "enemy_hp": 100, "max_enemy_hp": 100,
            "enemy_poise": 60, "max_enemy_poise": 60,
            "enemy_intent": "assault", "player_statuses": {},
            "combo_points": 2,
            "skill_cooldowns": {"破位战技": 0, "反击战技": 0, "净律战技": 0},
            "parts": [], "broken_parts": [], "rewarded_parts": [],
        }
        state = {
            "monster_id": "whispering_shadow",
            "tactical_state": {"kind": "intent", "intent": "assault"},
            "turn_combat": turn,
            "strategy_success_bonus": 0.0,
            "strategy_penalty_multiplier": 1.0,
        }
        scope["_resolve_turn_exchange"](
            "whispering_shadow", "破位战技", "", state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": True},
        )
        self.assertEqual(0, state["turn_combat"]["combo_points"])

    def test_core_part_shares_enemy_health_and_fast_gear_can_take_first_action(self):
        scope = self._scope()
        state = {
            "monster_id": "moonlit_moth",
            "turn_combat": {
                "enemy_hp": 80, "max_enemy_hp": 100,
                "player_statuses": {}, "meal_initiative": 0,
                "parts": [{"key": "core", "name": "月辉核心", "hp": 68, "max_hp": 68, "core": True}],
            },
        }
        scope["_sync_core_turn_part"]("moonlit_moth", state, state["turn_combat"])
        self.assertEqual(80, state["turn_combat"]["parts"][0]["hp"])
        player_speed, enemy_speed, player_first = scope["_combat_initiative"](
            {"nian_equipment": {"armor": "瞬影奇袭之服"}},
            "强袭猛攻", "assault", state,
        )
        self.assertTrue(player_first)
        self.assertGreater(player_speed, enemy_speed)

    def test_requested_monsters_have_distinct_intent_decks(self):
        decks = self._scope()["MONSTER_INTENT_DECKS"]
        requested = (
            "gluttonous_slime", "silent_watcher", "starforged_guardian",
            "chaos_lullaby", "scribe_of_fate", "moonlit_moth",
            "moonshadow_moth", "the_unwritten_god",
        )
        signatures = [decks[monster_id] for monster_id in requested]
        self.assertEqual(len(signatures), len(set(signatures)))

    def test_enemy_first_lethal_hit_rolls_back_queued_player_attack(self):
        scope = self._scope()
        state = {
            "monster_id": "moonshadow_moth",
            "tactical_state": {"kind": "intent", "intent": "shadow_pincer"},
            "turn_combat": {
                "round": 1, "max_rounds": 5,
                "player_hp": 1, "max_player_hp": 100, "shield": 0,
                "enemy_hp": 20, "max_enemy_hp": 100,
                "enemy_poise": 60, "max_enemy_poise": 60,
                "enemy_intent": "shadow_pincer", "player_statuses": {},
                "combo_points": 0, "skill_cooldowns": {},
                "parts": [
                    {"key": "core", "name": "魂蝶核心", "hp": 20, "max_hp": 100, "core": True},
                ],
                "broken_parts": [], "rewarded_parts": [],
            },
            "strategy_success_bonus": 0.0,
            "strategy_penalty_multiplier": 1.0,
            "directed_part_rewards": [],
        }
        result = scope["_resolve_turn_exchange"](
            "moonshadow_moth", "强袭猛攻", "魂蝶核心", state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False}, combat_user={"nian_equipment": {}},
        )
        self.assertTrue(result["player_defeated"])
        self.assertFalse(result["enemy_defeated"])
        self.assertEqual(20, state["turn_combat"]["enemy_hp"])
        self.assertEqual(20, state["turn_combat"]["parts"][0]["hp"])
        self.assertEqual([], state["directed_part_rewards"])
        self.assertIn("尚未落下的攻击", result["text"])

    def test_captured_traits_change_swallow_and_repeat_rules(self):
        scope = self._scope()
        common_turn = {
            "round": 1, "max_rounds": 5,
            "player_hp": 100, "max_player_hp": 100, "shield": 0,
            "enemy_hp": 100, "max_enemy_hp": 100,
            "enemy_poise": 60, "max_enemy_poise": 60,
            "player_statuses": {}, "combo_points": 0, "skill_cooldowns": {},
            "parts": [], "broken_parts": [], "rewarded_parts": [],
        }
        slime_turn = dict(common_turn)
        slime_turn.update({
            "enemy_intent": "slime_devour",
            "parts": [
                {"key": "maw", "name": "胶口", "hp": 32, "max_hp": 32},
                {"key": "belly", "name": "腹核", "hp": 48, "max_hp": 48},
            ],
        })
        slime = {
            "monster_id": "gluttonous_slime",
            "tactical_state": {"kind": "intent", "intent": "slime_devour"},
            "turn_combat": slime_turn,
            "ranch_companion": {
                "name": "团团", "kind": "resist", "training_rank": 1,
                "trait": "吞食回收",
            },
            "battle_supply": "醒梦熏香",
            "strategy_success_bonus": 0.0, "strategy_penalty_multiplier": 1.0,
        }
        slime_result = scope["_resolve_turn_exchange"](
            "gluttonous_slime", "稳固协防", "", slime,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False}, combat_user={"nian_equipment": {}},
        )
        self.assertNotIn("slime_supply_swallowed", slime["turn_combat"])
        self.assertIn("吞食回收", slime_result["text"])

        moth_turn = dict(common_turn)
        moth_turn.update({
            "enemy_intent": "shadow_copy", "last_player_role": "强袭猛攻",
            "parts": [{"key": "left_wing", "name": "左翼", "hp": 40, "max_hp": 40}],
        })
        moth = {
            "monster_id": "moonshadow_moth",
            "tactical_state": {"kind": "intent", "intent": "shadow_copy"},
            "turn_combat": moth_turn,
            "ranch_companion": {
                "name": "小影", "kind": "resist", "training_rank": 1,
                "trait": "影翅错拍",
            },
            "strategy_success_bonus": 0.0, "strategy_penalty_multiplier": 1.0,
        }
        moth_result = scope["_resolve_turn_exchange"](
            "moonshadow_moth", "强袭猛攻", "", moth,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"complete": False}, combat_user={"nian_equipment": {}},
        )
        self.assertIn("影翅错拍", moth_result["text"])
        self.assertNotIn("魂影复写", moth_result["text"])

    def test_component_loop_uses_parts_without_new_currency_inflation(self):
        recipes = load_nodes("RIFT_COMBAT_SUPPLY_RECIPES")[
            "RIFT_COMBAT_SUPPLY_RECIPES"
        ]
        components = [
            recipe for recipe in recipes.values() if recipe.get("slot") == "component"
        ]
        self.assertEqual(3, len(components))
        self.assertTrue(all(recipe["fish_cost"] == 0 for recipe in components))
        self.assertEqual(
            {"晶钳碎片": 2, "沉梦触丝": 1, "守住的残星微光": 1},
            recipes["战技组件·回响护片"]["materials"],
        )

    def test_legacy_one_turn_sessions_are_migrated_before_old_answer_paths(self):
        source = EXPLORATION.read_text(encoding="utf-8")
        counter_branch = source[source.index('elif step == "awaiting_counter_tactic"'):]
        self.assertLess(
            counter_branch.index('state["step"] = "awaiting_tactical_round"'),
            counter_branch.index("valid_counter_choices"),
        )
        old_combat = source[source.index('elif step == "awaiting_combat_choice"'):]
        self.assertLess(
            old_combat.index('state["step"] = "awaiting_tactical_round"'),
            old_combat.index("standard_choices"),
        )

    def test_fast_resolution_requires_research_two_wins_and_rejects_bosses(self):
        fast = load_nodes(
            "_fast_resolution_available",
            namespace={
                "_displayed_bond_power": lambda user, state: 150,
            },
        )["_fast_resolution_available"]
        monster = {"difficulty": 100}
        state = {
            "monster_id": "crystalline_scorpion", "floor": 20,
            "combat_difficulty": 100, "is_boss_encounter": False,
            "omen_active": False,
        }
        user = {
            "rift_floor": 24,
            "rift_monster_victories": {"crystalline_scorpion": 2},
            "rift_monster_evidence": {"crystalline_scorpion": 3},
            "rift_field_notes": {
                "crystalline_scorpion": {
                    "evidence": 3, "wins": 2,
                    "mechanics": ["intent:scorpion_sting"],
                },
            },
        }
        self.assertFalse(fast(user, monster, state))
        user["rift_monster_evidence"]["crystalline_scorpion"] = 4
        user["rift_field_notes"]["crystalline_scorpion"]["evidence"] = 4
        self.assertTrue(fast(user, monster, state))
        state["is_boss_encounter"] = True
        self.assertFalse(fast(user, monster, state))
        source = EXPLORATION.read_text(encoding="utf-8")
        self.assertIn('state["step"] = "awaiting_quick_combat_choice"', source)
        quick_prompt = source[
            source.index("def _quick_combat_choice_prompt("):
            source.index("def _combat_choice_prompt(")
        ]
        self.assertIn("1. 强袭猛攻", quick_prompt)
        self.assertIn("2. 稳固协防", quick_prompt)
        self.assertIn("3. 观察弱点", quick_prompt)
        self.assertIn("bond_power > difficulty * 1.5", quick_prompt)

    def test_equipment_trait_trigger_is_counted_and_reported(self):
        scope = self._scope()
        state = self._basic_turn_state("assault")
        user = {
            "nian_equipment": {
                "weapon": "", "armor": "守护之心围巾", "charm": "",
            },
        }
        result = scope["_resolve_turn_exchange"](
            "whispering_shadow", "稳固协防", "", state,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"counter": True, "complete": False, "text": ""},
            combat_user=user,
        )
        self.assertIn("【守护之心】", result["text"])
        self.assertEqual(
            1, state["turn_combat"]["equipment_trigger_counts"]["armor"]
        )

        summary = load_nodes("_equipment_trigger_summary")["_equipment_trigger_summary"]
        state["combat_equipment_slots"] = {
            "weapon": "", "armor": "守护之心围巾", "charm": "",
        }
        rendered = summary(state)
        self.assertIn("【守护之心围巾】", rendered)
        self.assertIn("首次协防护盾：1 次", rendered)
        self.assertIn("本小姐可一笔都没漏掉", rendered)
        self.assertNotIn("武器触发：0次", rendered)

    def test_equipment_trigger_messages_never_enter_misc_fold(self):
        fold = load_nodes("_fold_turn_messages")["_fold_turn_messages"]
        rendered = fold([
            "普通结果一", "普通结果二", "普通结果三", "普通结果四",
            "🧣【守护之心】额外撑起 4 点护盾。",
            "👁️【真理照见】额外削去 6 点破势。",
        ], target_lines=3)
        self.assertIn("【守护之心】", rendered)
        self.assertIn("【真理照见】", rendered)
        self.assertNotIn("其余联动】守护之心", rendered)

    def test_monster_knowledge_only_recalls_experienced_intents(self):
        scope = load_nodes(
            "GENERIC_ENEMY_INTENTS", "ADVANCED_ENEMY_INTENTS",
            "_intent_data", "_monster_knowledge", "_knowledge_recall_panel",
        )
        state = {
            "monster_id": "whispering_shadow",
            "turn_combat": {"enemy_intent": "assault"},
        }
        unknown_user = {
            "rift_monster_evidence": {"whispering_shadow": 2},
            "rift_field_notes": {
                "whispering_shadow": {"evidence": 2, "mechanics": []},
            },
        }
        self.assertEqual("", scope["_knowledge_recall_panel"](unknown_user, state))
        known_user = {
            "rift_monster_evidence": {"whispering_shadow": 2},
            "rift_field_notes": {
                "whispering_shadow": {
                    "evidence": 2, "mechanics": ["intent:assault"],
                },
            },
        }
        recalled = scope["_knowledge_recall_panel"](known_user, state)
        self.assertIn("见过", recalled)
        self.assertIn("稳固协防", recalled)

    def test_monster_evidence_does_not_cancel_unwritten_god_mechanics(self):
        scope = self._scope()
        low = self._basic_turn_state("guard", enemy_hp=220)
        low["monster_id"] = "the_unwritten_god"
        low["monster_evidence"] = 0
        low["turn_combat"]["erased_role"] = "强袭猛攻"
        high = __import__("copy").deepcopy(low)
        high["monster_evidence"] = 5
        user = {"nian_equipment": {}}
        random.seed(1234)
        low_result = scope["_resolve_turn_exchange"](
            "the_unwritten_god", "强袭猛攻", "", low,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"counter": True, "complete": False, "text": ""},
            combat_user=user,
        )
        random.seed(1234)
        high_result = scope["_resolve_turn_exchange"](
            "the_unwritten_god", "强袭猛攻", "", high,
            bond_power=100, difficulty=100, observation_success=False,
            tactical_outcome={"counter": True, "complete": False, "text": ""},
            combat_user=user,
        )
        self.assertIn("行动被删去", low_result["text"])
        self.assertIn("行动被删去", high_result["text"])
        self.assertEqual(
            low["turn_combat"]["enemy_hp"], high["turn_combat"]["enemy_hp"]
        )

    def test_auditor_credentials_change_different_combat_resources(self):
        apply_route = load_nodes("_apply_auditor_combat_route")[
            "_apply_auditor_combat_route"
        ]
        home_turn = {"shield": 0, "enemy_poise": 60, "combo_points": 0}
        farm_turn = {"shield": 0, "enemy_poise": 60, "combo_points": 0}
        meal_turn = {"shield": 0, "enemy_poise": 60, "combo_points": 0}
        apply_route({"auditor_combat_route": "家园"}, home_turn)
        apply_route({"auditor_combat_route": "农场"}, farm_turn)
        apply_route({"auditor_combat_route": "料理"}, meal_turn)
        self.assertEqual(20, home_turn["shield"])
        self.assertEqual(48, farm_turn["enemy_poise"])
        self.assertEqual(1, meal_turn["combo_points"])
        self.assertEqual(1, meal_turn["companion_resist"])

    def test_starlight_companion_reverses_one_part_damage_deflection(self):
        scope = self._scope()
        state = self._basic_turn_state("guard", enemy_hp=240)
        state["monster_id"] = "ruined_capital_sentinel"
        state["ranch_companion"] = {
            "name": "小星", "kind": "shield", "trait": "残星守护",
            "training_rank": 1,
        }
        state["turn_combat"]["parts"] = [
            {"key": "lens", "name": "警戒镜组", "hp": 40, "max_hp": 40},
            {"key": "spine", "name": "传动脊", "hp": 60, "max_hp": 60},
            {"key": "core", "name": "守卫核心", "hp": 240, "max_hp": 240, "core": True},
        ]
        state["turn_combat"]["adaptive_rule"] = {
            "kind": "rotating_fortress", "title": "转向",
            "exposed": "lens", "enemy_speed_bonus": 0,
        }
        result = scope["_resolve_turn_exchange"](
            "ruined_capital_sentinel", "强袭猛攻", "传动脊", state,
            bond_power=120, difficulty=120, observation_success=False,
            tactical_outcome={"counter": True, "complete": False, "text": ""},
            combat_user={"nian_equipment": {}},
        )
        self.assertIn("护住落点", result["text"])
        self.assertFalse(state["turn_combat"].get("companion_part_focus_guard"))

    def test_auditor_bank_fee_is_bounded_and_bank_route_has_no_fragment_grant(self):
        fee = load_nodes(
            "_auditor_bank_review_fee", namespace={"math": __import__("math")}
        )["_auditor_bank_review_fee"]
        self.assertEqual(850, fee(14))
        self.assertEqual(1050, fee(22))
        self.assertLessEqual(fee(999), 1200)
        source = EXPLORATION.read_text(encoding="utf-8")
        bank_branch = source[
            source.index('if credential_route == "银行"'):
            source.index('state["auditor_combat_route"] = credential_route')
        ]
        self.assertIn('grant_items={"一张空白的税单": 1}', bank_branch)
        self.assertNotIn("rift_fragments_delta", bank_branch)

    def test_unknown_supply_recipe_and_material_requirements_stay_hidden(self):
        scope = load_nodes(
            "RIFT_COMBAT_SUPPLY_RECIPES", "_known_combat_supply_recipes"
        )
        hidden = scope["_known_combat_supply_recipes"]({
            "rift_floor": 50, "inventory": [], "rift_discovered_items": [],
        })
        self.assertEqual({}, hidden)
        known = scope["_known_combat_supply_recipes"]({
            "rift_floor": 31,
            "inventory": ["暗影晶体", "破损的零件", "机械齿轮", "奇怪的矿石"],
            "rift_discovered_items": [],
        })
        self.assertEqual(["裂晶破甲楔"], list(known))

    def test_observation_failure_no_longer_charges_thirty_five_stamina(self):
        source = EXPLORATION.read_text(encoding="utf-8")
        self.assertNotIn("35 * strategy_penalty", source)
        self.assertGreaterEqual(source.count("STAMINA_COST / 2"), 3)


if __name__ == "__main__":
    unittest.main()
