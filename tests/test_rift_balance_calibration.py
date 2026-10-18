import copy
import math
import random
import unittest

from tests.test_rift_combat_presentation import (
    RiftTurnCombatTests,
    load_rift_data,
)


RIFT_DATA_VALUES = load_rift_data(
    "EQUIPMENT_STATS",
    "RIFT_FLOOR_POWER_BAND_ANCHORS",
    "RIFT_BOSS_DIFFICULTY_BY_FLOOR",
)


def equipment_power(favorability, equipment):
    stats = RIFT_DATA_VALUES["EQUIPMENT_STATS"]
    return 15 + int(favorability) // 5 + sum(
        int(stats[item]["power"]) for item in equipment.values() if item
    )


def _new_battle_state(scope, monster_id, *, is_boss, equipment):
    balance = scope["_combat_balance_profile"](
        monster_id, {"is_boss_encounter": bool(is_boss)}
    )
    profile = copy.deepcopy(scope["TURN_PART_PROFILES"].get(monster_id, {}))
    enemy_hp = int(balance["hp"])
    part_scale = max(
        0.90,
        min(1.30, 0.80 + 0.30 * math.sqrt(enemy_hp / 180.0)),
    )
    parts = []
    for raw in profile.get("parts", []):
        hp = enemy_hp if raw.get("core") else max(
            1, int(round(int(raw["hp"]) * part_scale))
        )
        parts.append({
            "key": str(raw["key"]),
            "name": str(raw["name"]),
            "hp": hp,
            "max_hp": hp,
            "core": bool(raw.get("core", False)),
        })
    available = scope["_available_enemy_intents"](monster_id, parts, {})
    intent = random.choice(available)
    turn = {
        "round": 1,
        "nominal_rounds": int(balance["rounds"]),
        "grace_rounds": int(balance["grace_rounds"]),
        "max_rounds": int(balance["max_rounds"]),
        "player_hp": 150,
        "max_player_hp": 150,
        "persistent_hp_start": 150,
        "temporary_player_hp": 0,
        "shield": 0,
        "enemy_hp": enemy_hp,
        "max_enemy_hp": enemy_hp,
        "enemy_poise": int(balance["poise"]),
        "max_enemy_poise": int(balance["poise"]),
        "enemy_pressure": float(balance["pressure"]),
        "damage_cadence": random.uniform(0.94, 1.06),
        "combat_tier": str(balance["tier"]),
        "is_boss": bool(is_boss),
        "boss_phase": 1,
        "enemy_intent": intent,
        "player_statuses": {},
        "enemy_statuses": {},
        "combo_points": 0,
        "skill_cooldowns": {"破位战技": 0, "反击战技": 0, "净律战技": 0},
        "parts": parts,
        "broken_parts": [],
        "rewarded_parts": [],
    }
    armor = str(equipment.get("armor", ""))
    charm = str(equipment.get("charm", ""))
    opening_shields = {
        "守护之心围巾": 5,
        "守护之心围巾·改": 10,
        "不屈壁垒之铠": 14,
        "星绒守护披肩": 12,
        "星辰守护之围巾": 16,
        "万法归一之袍": 18,
    }
    turn["shield"] += opening_shields.get(armor, 0)
    hp_bonuses = {
        "不朽龙心战铠": 15,
        "世界树的永生圣铠": 22,
        "终焉守护之誓": 28,
        "续写宿命之页": 20,
    }
    hp_bonus = hp_bonuses.get(armor, 0)
    turn["player_hp"] += hp_bonus
    turn["max_player_hp"] += hp_bonus
    turn["temporary_player_hp"] += hp_bonus
    resist_bonuses = {
        "破邪猫铃": 1,
        "破邪猫铃·纯光": 2,
        "永恒盟约之证": 1,
        "无名神之泪": 1,
    }
    turn["companion_resist"] = resist_bonuses.get(charm, 0)
    if charm == "永恒盟约之证":
        turn["combo_points"] = 1
    state = {
        "monster_id": monster_id,
        "is_boss_encounter": bool(is_boss),
        "tactical_state": {"kind": "intent", "intent": intent},
        "turn_combat": turn,
        "strategy_success_bonus": 0.0,
        "strategy_penalty_multiplier": 1.0,
        "directed_part_rewards": [],
        "combat_equipment_names": {value for value in equipment.values() if value},
        "combat_telemetry": {"actions": []},
    }
    user = {"nian_equipment": dict(equipment)}
    scope["_initialize_adaptive_rule"](monster_id, user, state)
    return state


def simulate_win_rate(
    scope,
    monster_id,
    *,
    difficulty,
    bond_power,
    equipment,
    policy,
    trials=600,
    seed=20260811,
    is_boss=False,
):
    random.seed(seed)
    wins = 0
    for _ in range(int(trials)):
        state = _new_battle_state(
            scope, monster_id, is_boss=is_boss, equipment=equipment
        )
        while True:
            turn = state["turn_combat"]
            intent = str(turn["enemy_intent"])
            counter = str(scope["_intent_data"](intent)["counter"])
            tactic = "强袭猛攻" if policy == "assault" else counter
            if policy in {"correct", "build"}:
                combo = int(turn.get("combo_points", 0))
                cooldowns = dict(turn.get("skill_cooldowns", {}))
                if (
                    policy == "build"
                    and
                    counter == "强袭猛攻"
                    and combo >= 2
                    and int(cooldowns.get("破位战技", 0)) <= 0
                ):
                    tactic = "破位战技"
                elif combo >= 3:
                    tactic = "羁绊连携"

            active_parts = [
                part for part in turn.get("parts", []) if int(part.get("hp", 0)) > 0
            ]
            target = ""
            if active_parts and tactic in {
                "强袭猛攻", "破位战技", "羁绊连携"
            }:
                if policy == "assault":
                    chosen = next(
                        (part for part in active_parts if part.get("core")),
                        active_parts[0],
                    )
                else:
                    externals = [part for part in active_parts if not part.get("core")]
                    adaptive_target = str(
                        dict(turn.get("adaptive_rule") or {}).get("target", "")
                    )
                    chosen = next(
                        (part for part in externals if str(part.get("key")) == adaptive_target),
                        externals[0] if externals else active_parts[0],
                    )
                target = str(chosen["name"])

            observation_success = False
            if tactic == "观察弱点":
                bonus = {
                    "真理之眼": 0.15,
                    "真理之眼 (全知)": 0.25,
                    "两仪裁定": 0.12,
                }.get(str(equipment.get("charm", "")), 0.0)
                chance = max(
                    0.05,
                    min(0.8 + bonus, 0.4 * bond_power / max(1, difficulty) + bonus),
                )
                observation_success = random.random() < chance

            result = scope["_resolve_turn_exchange"](
                monster_id,
                tactic,
                target,
                state,
                bond_power=int(bond_power),
                difficulty=int(difficulty),
                observation_success=observation_success,
                tactical_outcome={"complete": False},
                combat_user={"nian_equipment": dict(equipment)},
            )
            if result["enemy_defeated"]:
                wins += 1
                break
            if result["player_defeated"] or result["round_limit"]:
                break
    return wins / max(1, int(trials))


class RiftBalanceCalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scope = RiftTurnCombatTests()._scope()

    def test_requested_boss_floor_anchors_are_exact(self):
        calibrate = self.scope["_calibrated_encounter_difficulty"]
        monsters = self.scope["MONSTERS"]
        cases = {
            (10, "oracle_of_glitches"): 850,
            (23, "rogue_prospecting_core"): 1500,
            (25, "spirit_of_the_emerald_ancient"): 1580,
        }
        for (floor, monster_id), expected in cases.items():
            with self.subTest(floor=floor, monster=monster_id):
                self.assertEqual(
                    expected,
                    calibrate(
                        floor,
                        monster_id,
                        monsters[monster_id]["difficulty"],
                        is_boss=True,
                    ),
                )

    def test_same_tier_base_power_is_compressed(self):
        equipment = RIFT_DATA_VALUES["EQUIPMENT_STATS"]
        allowed_spans = {"T1": 5, "T2": 5, "T3": 8, "T4": 13, "T5": 10, "T6": 25, "T7": 0}
        for tier, allowed in allowed_spans.items():
            powers = [
                int(data["power"])
                for data in equipment.values()
                if str(data["tier"]).startswith(tier)
            ]
            with self.subTest(tier=tier):
                self.assertLessEqual(max(powers) - min(powers), allowed)

    def test_grace_rounds_are_bounded_and_do_not_remove_the_deadline(self):
        for monster_id, values in self.scope["MONSTER_COMBAT_BALANCE"].items():
            profile = self.scope["_combat_balance_profile"](monster_id, {})
            expected = 2 if profile["tier"] == "精英" else 1
            self.assertEqual(expected, profile["grace_rounds"])
            self.assertEqual(values[2] + expected, profile["max_rounds"])
        for monster_id, values in self.scope["BOSS_COMBAT_BALANCE"].items():
            profile = self.scope["_combat_balance_profile"](
                monster_id, {"is_boss_encounter": True}
            )
            self.assertEqual(2, profile["grace_rounds"])
            self.assertEqual(values[2] + 2, profile["max_rounds"])

    def test_active_player_frontier_rates_match_the_requested_layers(self):
        current = {
            "weapon": "净化的猫爪刃",
            "armor": "守护之心围巾·改",
            "charm": "永恒盟约之证",
        }
        offensive = {
            "weapon": "烬星裁决",
            "armor": "瞬影奇袭之服",
            "charm": "永恒盟约之证",
        }
        normal_correct = simulate_win_rate(
            self.scope,
            "data_wraith",
            difficulty=1340,
            bond_power=1381,
            equipment=current,
            policy="correct",
            trials=1000,
        )
        normal_assault = simulate_win_rate(
            self.scope,
            "data_wraith",
            difficulty=1340,
            bond_power=equipment_power(6258, offensive),
            equipment=offensive,
            policy="assault",
            trials=1000,
        )
        elite_correct = simulate_win_rate(
            self.scope,
            "nyan_02_omega",
            difficulty=1460,
            bond_power=1381,
            equipment=current,
            policy="correct",
            trials=1000,
        )
        self.assertGreaterEqual(normal_correct, 0.65)
        self.assertLessEqual(normal_correct, 0.82)
        self.assertGreaterEqual(normal_assault, 0.25)
        self.assertLessEqual(normal_assault, 0.42)
        self.assertGreaterEqual(elite_correct, 0.45)
        self.assertLessEqual(elite_correct, 0.67)

    def test_strong_bosses_reward_builds_without_becoming_certain_wins(self):
        cases = (
            (
                "oracle_of_glitches",
                850,
                763,
                {"weapon": "净化的猫爪刃", "armor": "星辰壁垒胸甲", "charm": "破邪猫铃"},
                755,
                {"weapon": "绯红警戒", "armor": "锈心先锋", "charm": "梦境棱镜"},
            ),
            (
                "rogue_prospecting_core",
                1500,
                1381,
                {"weapon": "净化的猫爪刃", "armor": "守护之心围巾·改", "charm": "永恒盟约之证"},
                1464,
                {"weapon": "破晓之痕", "armor": "凝望终点", "charm": "两仪裁定"},
            ),
            (
                "spirit_of_the_emerald_ancient",
                1580,
                1381,
                {"weapon": "净化的猫爪刃", "armor": "守护之心围巾·改", "charm": "永恒盟约之证"},
                1464,
                {"weapon": "破晓之痕", "armor": "凝望终点", "charm": "两仪裁定"},
            ),
        )
        for monster_id, difficulty, first_power, first_gear, build_power, build_gear in cases:
            with self.subTest(monster=monster_id):
                first_rate = simulate_win_rate(
                    self.scope,
                    monster_id,
                    difficulty=difficulty,
                    bond_power=first_power,
                    equipment=first_gear,
                    policy="correct",
                    trials=1000,
                    is_boss=True,
                )
                build_rate = simulate_win_rate(
                    self.scope,
                    monster_id,
                    difficulty=difficulty,
                    bond_power=build_power,
                    equipment=build_gear,
                    policy="build",
                    trials=1000,
                    is_boss=True,
                )
                self.assertGreaterEqual(first_rate, 0.18)
                self.assertLessEqual(first_rate, 0.35)
                self.assertGreaterEqual(build_rate, 0.34)
                self.assertLessEqual(build_rate, 0.52)
                self.assertGreater(build_rate - first_rate, 0.12)


if __name__ == "__main__":
    unittest.main()
