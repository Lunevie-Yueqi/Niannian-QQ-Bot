import ast
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from common.cooking_service import (
    CookingRepository,
    CookingService,
    DuplicateCookingSettlement,
)
from common.farm_rules import FARM_RECIPE_UNLOCKS, farm_recipes_for_level
from common.home_progression import (
    FURNITURE_SETS,
    RIFT_DISPLAY_CATALOG,
    furniture_set_progress,
    home_set_bonuses,
)
from common.progression_sources import (
    SOURCE_BOUND_ITEMS,
    is_open_random_reward,
    is_open_random_trade_target,
)
from common.rift_collector import append_collector_record
from common.server_state import ServerStateRepository
from common.sqlite_store import SQLiteStore


def _legacy_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE users ("
        "id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
        "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
        "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
        "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
        "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')"
    )
    connection.execute("INSERT INTO users(id) VALUES ('u1')")
    connection.commit()
    connection.close()


def _literal_assignment(path: Path, name: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        )
    )
    return ast.literal_eval(node.value)


class ExpandedProgressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "expanded.db"
        _legacy_database(self.path)
        self.store = SQLiteStore(self.path)
        self.columns = {
            row[1]
            for row in self.store.connection.execute("PRAGMA table_info(users)")
        }

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_source_bound_rewards_never_enter_generic_rarity_pools(self):
        for item_name in (
            "《神话时代的食谱残章》",
            "《深海盛宴图鉴》",
            "时光之轮",
            "沉睡的岁月轮毂",
            "年年的金色围裙",
        ):
            self.assertFalse(is_open_random_reward(item_name))
        self.assertTrue(is_open_random_reward("机械齿轮"))
        self.assertTrue(is_open_random_reward("《普通植物百科》"))
        self.assertFalse(is_open_random_reward("菜谱残页"))
        self.assertFalse(is_open_random_trade_target("料理·星露萝卜鱼汤"))
        self.assertFalse(is_open_random_trade_target("年年的金色围裙"))
        self.assertTrue(is_open_random_trade_target("机械齿轮"))

    def test_farm_recipes_form_a_complete_level_unlock_chain(self):
        self.assertEqual(("星露萝卜鱼汤",), farm_recipes_for_level(1))
        self.assertEqual(7, len(farm_recipes_for_level(6)))
        self.assertEqual(
            set().union(*map(set, FARM_RECIPE_UNLOCKS.values())),
            set(farm_recipes_for_level(6)),
        )
        self.assertTrue(is_open_random_reward("黯然纪念册"))

    def test_player_facing_regressions_stay_closed(self):
        root = Path(__file__).resolve().parents[1]
        artisan = (root / "plugins" / "npc_artisan.py").read_text("utf-8")
        auction = (root / "plugins" / "black_market_auction.py").read_text("utf-8")
        wheel = (root / "plugins" / "time_wheel.py").read_text("utf-8")
        rift = (root / "plugins" / "rift_exploration.py").read_text("utf-8")
        cooking = (root / "plugins" / "cooking.py").read_text("utf-8")
        help_text = (root / "plugins" / "help_menu.py").read_text("utf-8")
        housing = (root / "plugins" / "housing.py").read_text("utf-8")
        pet_life = (root / "plugins" / "niannian_life.py").read_text("utf-8")
        self.assertNotIn("灰色剪影·未解锁", artisan)
        self.assertNotIn("线索：{recipe['unlock_hint']}", artisan)
        self.assertEqual(
            1,
            auction.count(
                "await bot.send_group_msg(group_id=group_id, message=result_msg)"
            ),
        )
        for leaked_text in (
            "三件 UR 组件",
            "隐藏 UR 创世事件",
            "UR 组件获得",
            "它可是 UR",
        ):
            self.assertNotIn(leaked_text, wheel)
        self.assertIn(
            'first_reward_candidates["first_mimic_coin_claimed"] = 2000',
            rift,
        )
        self.assertIn(
            '"《神话时代的食谱残章》"', cooking
        )
        for leaked_text in (
            "不可用普通残页复原",
            "必须循原有传说寻找",
            "严格遵循原有钓鱼、成就、旅商或剧情来源",
        ):
            self.assertNotIn(leaked_text, cooking)
        for leaked_text in (
            "固定回报",
            "所有回报固定可预期",
            "不会因失败扣除健康或物资",
            "派遣空栏位",
            "对着空气刷经验",
        ):
            self.assertNotIn(leaked_text, help_text + pet_life)
        for leaked_text in (
            "访客不是签到奖励",
            "不能重复领取回礼",
            "并不存在的东西",
        ):
            self.assertNotIn(leaked_text, housing)
        self.assertNotIn("- `/时光之轮`:", help_text)
        self.assertNotIn("需要裂隙最高层数达到 20", wheel)
        self.assertNotIn("累计钓鱼", wheel)
        generated_rift_events = (
            root / "plugins" / "rift_data.py"
        ).read_text("utf-8").split("_RIFT_EVENT_REGIONS =", 1)[1]
        for leaked_text in (
            "世界后台",
            "仍在运行的旧代码",
            "守护的变量",
            "删除温柔的错误",
        ):
            self.assertNotIn(leaked_text, generated_rift_events)

    def test_new_feature_item_references_use_canonical_names(self):
        root = Path(__file__).resolve().parents[1]
        descriptions = _literal_assignment(
            root / "plugins" / "shop_data.py", "ITEM_DESCRIPTIONS"
        )
        rarity_registry = _literal_assignment(
            root / "plugins" / "shop.py", "MANUAL_RARITY_MAP"
        )
        visitors = _literal_assignment(
            root / "plugins" / "housing.py", "HOME_VISITORS"
        )
        routes = _literal_assignment(
            root / "plugins" / "niannian_life.py", "PET_EXPEDITION_ROUTES"
        )
        floors = _literal_assignment(
            root / "plugins" / "rift_data.py", "RIFT_FLOORS"
        )
        source_bound = _literal_assignment(
            root / "common" / "progression_sources.py", "SOURCE_BOUND_ITEMS"
        )
        known = set(descriptions) | set(rarity_registry) | {"菜谱残页"}
        for visitor in visitors.values():
            self.assertLessEqual(
                set(visitor.get("cost_items", {}))
                | set(visitor.get("grant_items", {})),
                known,
            )
        for route in routes.values():
            self.assertLessEqual(
                set(route.get("costs", {})) | set(route.get("rewards", {})),
                known,
            )
        for floor in floors.values():
            special = floor.get("loot_events", {}).get("special_loot", {})
            for canonical_name, event in special.items():
                self.assertIn(canonical_name, known)
                self.assertTrue(event.get("loot"))
                for item_name, _quantity, _probability in event["loot"]:
                    self.assertEqual(canonical_name, item_name)
        self.assertIn("长满青苔的旧地契", source_bound)
        self.assertNotIn("旧农场地契", source_bound)
        combined = "\n".join(
            (root / path).read_text("utf-8")
            for path in (
                "plugins/housing.py",
                "plugins/niannian_life.py",
                "common/farm_rules.py",
            )
        )
        self.assertNotIn('"新鲜蘑菇"', combined)

    def test_pet_routes_cannot_mint_star_dust_or_source_bound_rewards(self):
        root = Path(__file__).resolve().parents[1]
        routes = _literal_assignment(
            root / "plugins" / "niannian_life.py", "PET_EXPEDITION_ROUTES"
        )
        for route in routes.values():
            rewards = set(route.get("rewards", {}))
            self.assertNotIn("星尘", rewards)
            self.assertTrue(rewards.isdisjoint(SOURCE_BOUND_ITEMS))
        self.assertEqual(
            {"宠物草药包": 3, "野蜂蜜": 1},
            routes["暮色归巢"]["costs"],
        )
        self.assertEqual(
            {"织梦者之露": 1},
            routes["暮色归巢"]["rewards"],
        )

        furniture = _literal_assignment(
            root / "plugins" / "housing.py", "FURNITURE_CATALOG"
        )
        self.assertEqual(
            {"type": "daily_item", "item_name": "星尘", "quantity": 1},
            furniture["星之泪喷泉"]["effect"],
        )
        contract_pool = _literal_assignment(
            root / "plugins" / "user_interactive.py",
            "CONTRACT_REWARD_POOL",
        )
        fountain_rewards = [
            reward
            for reward in contract_pool
            if reward.get("type") == "furniture"
            and reward.get("value") == "星之泪喷泉"
        ]
        self.assertEqual(16, len(contract_pool))
        self.assertEqual(1, len(fountain_rewards))

    def test_seven_active_rift_displays_unlock_both_set_effects(self):
        furniture = list(RIFT_DISPLAY_CATALOG)[:7]
        bonuses = home_set_bonuses({
            "furniture": furniture,
            "max_furniture_slots": 7,
            "furniture_set_focus": "裂隙星海",
        })
        self.assertEqual(12, bonuses["comfort_bonus"])
        self.assertEqual(1.05, bonuses["rift_fragment_multiplier"])
        self.assertEqual(3600, bonuses["home_work_cooldown_reduction"])
        inactive = home_set_bonuses({
            "furniture": furniture,
            "max_furniture_slots": 4,
            "furniture_set_focus": "裂隙星海",
        })
        self.assertEqual(1.0, inactive["rift_fragment_multiplier"])
        self.assertEqual(0, inactive["home_work_cooldown_reduction"])

    def test_furniture_sets_count_distinct_active_items_and_only_one_focus(self):
        repeated_boxes = {
            "furniture": ["一个完好的快递箱"] * 7,
            "max_furniture_slots": 7,
            "furniture_set_focus": "猫猫日常",
        }
        bonuses = home_set_bonuses(repeated_boxes)
        self.assertEqual(1, bonuses["active_sets"]["猫猫日常"]["count"])
        self.assertEqual(0, bonuses["comfort_bonus"])

        mixed = {
            "furniture": list(FURNITURE_SETS["猫猫日常"]["members"]),
            "max_furniture_slots": 7,
            "furniture_set_focus": "手作余温",
        }
        bonuses = home_set_bonuses(mixed)
        self.assertEqual({"手作余温"}, set(bonuses["active_sets"]))
        self.assertEqual(4, bonuses["active_sets"]["手作余温"]["count"])
        self.assertEqual(0, bonuses["home_work_cooldown_reduction"])
        self.assertEqual(
            7, furniture_set_progress(mixed)["猫猫日常"]["count"]
        )

    def test_each_home_style_has_three_distinct_tiers_and_seven_members(self):
        self.assertEqual(6, len(FURNITURE_SETS))
        for data in FURNITURE_SETS.values():
            self.assertGreaterEqual(len(set(data["members"])), 7)
            self.assertEqual({3, 5, 7}, set(data["tiers"]))
            self.assertTrue(data["identity"])
            self.assertTrue(data["slot_strategy"])

    def test_journey_home_style_links_pet_care_and_rift_returns(self):
        members = list(FURNITURE_SETS["旅途归巢"]["members"])
        five = home_set_bonuses({
            "furniture": members[:5],
            "max_furniture_slots": 5,
            "furniture_set_focus": "旅途归巢",
        })
        self.assertEqual(0.04, five["pet_treatment_bonus"])
        self.assertEqual(1.0, five["rift_fragment_multiplier"])
        seven = home_set_bonuses({
            "furniture": members,
            "max_furniture_slots": 7,
            "furniture_set_focus": "旅途归巢",
            "unlocked_functions": ["rift_waystation_buff"],
        })
        self.assertEqual(0.07, seven["pet_treatment_bonus"])
        self.assertAlmostEqual(1.0609, seven["rift_fragment_multiplier"])

    def test_reply_frequency_low_preserves_old_values_and_both_paths_use_profile(self):
        root = Path(__file__).resolve().parents[1]
        default_state = _literal_assignment(
            root / "common" / "config.py", "DEFAULT_BOT_STATE"
        )
        profiles = _literal_assignment(
            root / "common" / "config.py", "REPLY_FREQUENCY_PROFILES"
        )
        self.assertEqual("low", default_state["reply_frequency"])
        self.assertEqual(
            {
                "at_reply_bonus": 0.0,
                "engaged_message_count": 10,
                "engaged_chance": 0.20,
                "idle_message_count": 18,
                "idle_chance": 0.10,
                "sniff_cooldown": 600,
                "engagement_seconds": 180,
            },
            profiles["low"],
        )
        self.assertLess(
            profiles["high"]["engaged_message_count"],
            profiles["medium"]["engaged_message_count"],
        )
        self.assertGreater(
            profiles["high"]["at_reply_bonus"],
            profiles["medium"]["at_reply_bonus"],
        )
        self.assertIn(
            'get_reply_frequency_profile()["at_reply_bonus"]',
            (root / "qq_bot_main.py").read_text("utf-8"),
        )
        self.assertIn(
            'reply_profile = get_reply_frequency_profile()',
            (root / "plugins" / "daily_tasks.py").read_text("utf-8"),
        )

    def test_new_rift_insights_have_explicit_choices_firsts_and_no_floor_event_labels(self):
        root = Path(__file__).resolve().parents[1]
        monsters = _literal_assignment(
            root / "plugins" / "rift_data.py", "MONSTERS"
        )
        for monster in monsters.values():
            mechanic = monster.get("strategy_mechanic", {})
            self.assertNotIn("mark_insight", mechanic.get("correct_result", {}))
            self.assertNotIn("insight_chance", mechanic.get("correct_result", {}))
            for choice in mechanic.get("choices", []):
                for result_key in ("result", "met_result", "unmet_result"):
                    result = choice.get(result_key, {})
                    self.assertNotIn("mark_insight", result)
                    self.assertNotIn("insight_chance", result)
        exploration = (root / "plugins" / "rift_exploration.py").read_text("utf-8")
        self.assertIn('state["insight_from_observation"] = True', exploration)
        self.assertIn(
            'first_reward_candidates["first_chrono_insight_claimed"] = 800',
            exploration,
        )
        self.assertIn(
            'first_reward_candidates["first_origami_insight_claimed"] = 600',
            exploration,
        )
        generated = (root / "plugins" / "rift_data.py").read_text("utf-8").split(
            "_RIFT_EVENT_REGIONS =", 1
        )[1]
        self.assertNotIn("限定事件", generated)
        self.assertNotIn("随机/独立事件", generated)

    def test_collector_recovery_returns_exact_item_and_consumes_cost(self):
        records, record = append_collector_record(
            [], "时光之轮", floor=7, now=1000, theft_id="theft-1"
        )
        self.store.update_player(
            "u1",
            {
                "inventory": ["暗影晶体", "破损的零件"],
                "rift_fragments": 1000,
                "collector_stolen_items": records,
            },
            self.columns,
        )
        result = self.store.recover_collector_item(
            "u1", "theft-1", self.columns, now=1001
        )
        self.assertEqual("时光之轮", result["item_name"])
        self.assertEqual(
            ["破损的零件", "时光之轮"], self.store.get_inventory("u1")
        )
        attrs = self.store.get_attributes("u1")
        self.assertEqual(
            1000 - record["cost"]["rift_fragments"],
            attrs["rift_fragments"],
        )
        self.assertEqual([], attrs["collector_stolen_items"])

    def test_weekly_banquet_consumes_three_saved_dishes_once(self):
        dishes = ["清炒水草", "猫的报恩（烤鱼）", "软糯豆沙团子"]
        self.store.update_player(
            "u1",
            {"inventory": [f"料理·{name}" for name in dishes]},
            self.columns,
        )
        repo = CookingRepository(self.store)
        service = CookingService(repo)
        result = service.complete_weekly_banquet(
            user_id="u1", week_key="2026-W30", recipe_names=dishes
        )
        self.assertEqual(2, result["recipe_pages"])
        self.assertEqual([], self.store.get_inventory("u1"))
        with self.assertRaises(DuplicateCookingSettlement):
            service.complete_weekly_banquet(
                user_id="u1", week_key="2026-W30", recipe_names=dishes
            )

    def test_pet_training_expedition_and_passive_safety_floor(self):
        state = ServerStateRepository(self.path)
        try:
            with state.connection:
                state.connection.execute(
                    "INSERT INTO niannian_pets"
                    "(item_key,pet_name,species,health,happiness,last_care_date) "
                    "VALUES ('pet-1','团子','流浪猫',31,26,'2026-07-24')"
                )
            trained = state.train_pet(
                user_id="u1",
                pet_name="团子",
                trick_name="碰爪",
                today="2026-07-25",
            )
            self.assertGreater(trained["training_xp"], 0)
            self.store.update_player(
                "u1",
                {"inventory": ["破损的零件"] * 2 + ["机械齿轮"]},
                self.columns,
            )
            with self.assertRaisesRegex(ValueError, "needs care"):
                state.send_pet_expedition(
                    user_id="u1",
                    pet_name="团子",
                    route_id="test-route",
                    costs={"破损的零件": 2, "机械齿轮": 1},
                    rewards={"暗影晶体": 3},
                    bond_gain=18,
                    week_key="2026-W30",
                )
            with state.connection:
                state.connection.execute(
                    "UPDATE niannian_pets SET health=80,happiness=80 "
                    "WHERE item_key='pet-1'"
                )
            expedition = state.send_pet_expedition(
                user_id="u1",
                pet_name="团子",
                route_id="test-route",
                costs={"破损的零件": 2, "机械齿轮": 1},
                rewards={"暗影晶体": 3},
                bond_gain=18,
                week_key="2026-W30",
            )
            self.assertEqual({"暗影晶体": 3}, expedition["rewards"])
            self.assertEqual(
                ["暗影晶体", "暗影晶体", "暗影晶体"],
                self.store.get_inventory("u1"),
            )
            with state.connection:
                state.connection.execute(
                    "UPDATE niannian_pets SET health=31,happiness=26 "
                    "WHERE item_key='pet-1'"
                )
            with patch("common.server_state.random.randint", return_value=99):
                lifecycle = state.advance_pet_lifecycle(today="2026-07-26")
            self.assertEqual([], lifecycle["deaths"])
            pet = state.get_life_summary()["living_pets"][0]
            self.assertEqual(30, pet["health"])
            self.assertEqual(25, pet["happiness"])
        finally:
            state.connection.close()

    def test_sick_pet_daily_decay_never_heals_it_up_to_the_healthy_floor(self):
        state = ServerStateRepository(self.path)
        try:
            with state.connection:
                state.connection.execute(
                    "INSERT INTO niannian_pets"
                    "(item_key,pet_name,species,health,happiness,condition,illness_severity) "
                    "VALUES ('pet-sick','小雨','流浪猫',10,10,'sick',3)"
                )
            with patch("common.server_state.random.randint", return_value=1):
                lifecycle = state.advance_pet_lifecycle(today="2026-07-26")
            self.assertEqual([], lifecycle["deaths"])
            pet = state.get_life_summary()["living_pets"][0]
            self.assertEqual(5, pet["health"])
            self.assertEqual(9, pet["happiness"])
            self.assertEqual("sick", pet["condition"])
        finally:
            state.close()

    def test_pet_expedition_is_weekly_per_player_not_server_wide(self):
        state = ServerStateRepository(self.path)
        try:
            with state.connection:
                state.connection.execute(
                    "INSERT INTO niannian_pets"
                    "(item_key,pet_name,species,health,happiness,last_care_date) "
                    "VALUES ('pet-shared','小云','流浪猫',80,80,'2026-07-24')"
                )
            for user_id in ("u1", "u2"):
                self.store.update_player(
                    user_id,
                    {"inventory": ["破损的零件"]},
                    self.columns,
                )
                result = state.send_pet_expedition(
                    user_id=user_id,
                    pet_name="小云",
                    route_id="测试路线",
                    costs={"破损的零件": 1},
                    rewards={"暗影晶体": 1},
                    bond_gain=3,
                    week_key="2026-W30",
                )
                self.assertEqual("2026-W30", result["week_key"])
            self.assertEqual(
                2,
                state.connection.execute(
                    "SELECT COUNT(*) FROM niannian_pet_expeditions"
                ).fetchone()[0],
            )
        finally:
            state.close()

    def test_pet_training_and_expedition_reset_only_on_new_period(self):
        state = ServerStateRepository(self.path)
        try:
            with state.connection:
                state.connection.execute(
                    "INSERT INTO niannian_pets"
                    "(item_key,pet_name,species,health,happiness,last_care_date) "
                    "VALUES ('pet-period','小满','流浪猫',80,80,'2026-07-24')"
                )
            first_training = state.train_pet(
                user_id="u1",
                pet_name="小满",
                trick_name="碰爪",
                today="2026-07-25",
            )
            with self.assertRaisesRegex(ValueError, "already used"):
                state.train_pet(
                    user_id="u1",
                    pet_name="小满",
                    trick_name="碰爪",
                    today="2026-07-25",
                )
            next_training = state.train_pet(
                user_id="u1",
                pet_name="小满",
                trick_name="碰爪",
                today="2026-07-26",
            )
            self.assertGreater(
                next_training["training_xp"], first_training["training_xp"]
            )

            self.store.update_player(
                "u1", {"inventory": ["破损的零件"]}, self.columns
            )
            with self.assertRaisesRegex(ValueError, "insufficient item"):
                state.send_pet_expedition(
                    user_id="u1",
                    pet_name="小满",
                    route_id="测试路线",
                    costs={"破损的零件": 2},
                    rewards={"暗影晶体": 1},
                    bond_gain=3,
                    week_key="2026-W30",
                )
            self.assertEqual(
                ["破损的零件"], self.store.get_inventory("u1")
            )
            self.assertEqual(
                0,
                state.connection.execute(
                    "SELECT COUNT(*) FROM niannian_pet_expeditions"
                ).fetchone()[0],
            )

            self.store.update_player(
                "u1", {"inventory": ["破损的零件"] * 4}, self.columns
            )
            state.send_pet_expedition(
                user_id="u1",
                pet_name="小满",
                route_id="测试路线",
                costs={"破损的零件": 1},
                rewards={"暗影晶体": 1},
                bond_gain=3,
                week_key="2026-W30",
            )
            with self.assertRaisesRegex(ValueError, "already used"):
                state.send_pet_expedition(
                    user_id="u1",
                    pet_name="小满",
                    route_id="测试路线",
                    costs={"破损的零件": 1},
                    rewards={"暗影晶体": 1},
                    bond_gain=3,
                    week_key="2026-W30",
                )
            state.send_pet_expedition(
                user_id="u1",
                pet_name="小满",
                route_id="测试路线",
                costs={"破损的零件": 1},
                rewards={"暗影晶体": 1},
                bond_gain=3,
                week_key="2026-W31",
            )
            self.assertEqual(
                ["破损的零件", "破损的零件", "暗影晶体", "暗影晶体"],
                self.store.get_inventory("u1"),
            )
        finally:
            state.close()

    def test_concurrent_pet_expedition_settles_once(self):
        first = ServerStateRepository(self.path)
        second = ServerStateRepository(self.path)
        try:
            with first.connection:
                first.connection.execute(
                    "INSERT INTO niannian_pets"
                    "(item_key,pet_name,species,health,happiness,last_care_date) "
                    "VALUES ('pet-race','青团','流浪猫',80,80,'2026-07-24')"
                )
            self.store.update_player(
                "u1", {"inventory": ["破损的零件"] * 2}, self.columns
            )
            barrier = threading.Barrier(2)
            outcomes = []
            outcome_lock = threading.Lock()

            def settle(repository):
                barrier.wait()
                try:
                    repository.send_pet_expedition(
                        user_id="u1",
                        pet_name="青团",
                        route_id="测试路线",
                        costs={"破损的零件": 1},
                        rewards={"暗影晶体": 1},
                        bond_gain=3,
                        week_key="2026-W30",
                    )
                    outcome = "settled"
                except ValueError as error:
                    outcome = str(error)
                with outcome_lock:
                    outcomes.append(outcome)

            threads = [
                threading.Thread(target=settle, args=(repository,))
                for repository in (first, second)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(1, outcomes.count("settled"))
            self.assertEqual(
                1,
                sum("already used" in outcome for outcome in outcomes),
            )
            self.assertEqual(
                ["破损的零件", "暗影晶体"],
                self.store.get_inventory("u1"),
            )
        finally:
            first.close()
            second.close()


if __name__ == "__main__":
    unittest.main()
