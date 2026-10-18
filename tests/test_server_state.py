import tempfile
import threading
import unittest
import datetime
from pathlib import Path

from common.server_state import ServerStateRepository
from common.sqlite_store import SQLiteStore


class ServerStateRepositoryTests(unittest.TestCase):
    def test_top_level_deletion_is_persistent(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            repo.replace("runtime", {"active_rift": {"floor": 2}, "keep": True})
            self.assertTrue(repo.delete_field("runtime", "active_rift"))
            self.assertEqual({"keep": True}, repo.get("runtime"))
            self.assertFalse(repo.delete_field("runtime", "missing"))
            repo.close()

    def test_field_updates_do_not_erase_other_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            repo.set_field("vault", "amount", 12)
            repo.set_field("vault", "sources", {"fishing": 5})
            self.assertEqual({"amount": 12, "sources": {"fishing": 5}}, repo.get("vault"))
            repo.close()

    def test_atomic_vault_adjust_keeps_amount_sources_and_ledger_together(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            repo.replace("niannian_vault_core", {"niannian_piggy_bank": 10, "niannian_piggy_bank_sources": {}})
            result = repo.adjust_vault(7, "unit_test")
            self.assertEqual(17, result["niannian_piggy_bank"])
            self.assertEqual(7, result["niannian_piggy_bank_sources"]["unit_test"])
            ledger = repo.connection.execute(
                "SELECT delta, balance_after, source FROM vault_ledger ORDER BY entry_id"
            ).fetchall()
            self.assertEqual([(7, 17, "unit_test")], ledger)
            repo.close()

    def test_atomic_vault_adjust_does_not_lose_concurrent_increments(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            repos = [ServerStateRepository(path) for _ in range(4)]
            threads = [threading.Thread(target=lambda r=repo: [r.adjust_vault(1, "parallel") for _ in range(25)]) for repo in repos]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(100, repos[0].get("niannian_vault_core")["niannian_piggy_bank"])
            for repo in repos:
                repo.close()

    def test_datetime_round_trip_is_recursive(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            expected = datetime.datetime(2026, 7, 18, 12, 30, 15)
            repo.replace("runtime", {"event": {"end_time": expected}})
            self.assertEqual(expected, repo.get("runtime")["event"]["end_time"])
            repo.close()

    def test_life_purchase_commits_vault_event_possession_and_ledger_together(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            repo.replace(
                "niannian_vault_core",
                {"niannian_piggy_bank": 1000, "niannian_piggy_bank_sources": {}},
            )
            result = repo.purchase_life_item(
                item_key="moon_scarf", item_name="月纹小围巾", category="衣物",
                cost=240, decision_reason="夜里有点冷，想给自己添一条围巾。",
                mood="期待", durable=True,
            )
            self.assertEqual(760, result["balance_after"])
            self.assertEqual(-240, repo.get("niannian_vault_core")[
                "niannian_piggy_bank_sources"
            ]["自主生活支出·衣物"])
            summary = repo.get_life_summary()
            self.assertEqual("月纹小围巾", summary["possessions"][0]["item_name"])
            self.assertEqual("月纹小围巾", summary["recent_events"][0]["item_name"])
            ledger = repo.connection.execute(
                "SELECT delta,balance_after,source FROM vault_ledger ORDER BY entry_id DESC LIMIT 1"
            ).fetchone()
            self.assertEqual((-240, 760, "自主生活支出·衣物"), ledger)
            repo.close()

    def test_life_purchase_refuses_overdraft_and_duplicate_durable_item(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            repo.replace(
                "niannian_vault_core",
                {"niannian_piggy_bank": 300, "niannian_piggy_bank_sources": {}},
            )
            repo.purchase_life_item(
                item_key="hairpin", item_name="星星发卡", category="衣物",
                cost=100, decision_reason="喜欢", mood="开心", durable=True,
            )
            # 绕过时段限制，单独验证耐用品的重复持有限制。
            
            with repo.connection:
                repo.connection.execute("DELETE FROM niannian_life_decisions")
            with self.assertRaises(ValueError):
                repo.purchase_life_item(
                    item_key="hairpin", item_name="星星发卡", category="衣物",
                    cost=100, decision_reason="再买一个", mood="开心", durable=True,
                )
            with self.assertRaises(ValueError):
                repo.purchase_life_item(
                    item_key="coat", item_name="小斗篷", category="衣物",
                    cost=250, decision_reason="余额不足", mood="平静", durable=True,
                )
            self.assertEqual(200, repo.get("niannian_vault_core")["niannian_piggy_bank"])
            self.assertEqual(1, len(repo.get_life_summary()["recent_events"]))
            with self.assertRaises(ValueError):
                repo.adjust_vault(-201, "非法透支")
            self.assertEqual(200, repo.get("niannian_vault_core")["niannian_piggy_bank"])
            repo.close()

    def test_life_purchase_allows_one_decision_per_life_period(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            repo.replace(
                "niannian_vault_core",
                {"niannian_piggy_bank": 1000, "niannian_piggy_bank_sources": {}},
            )
            repo.purchase_life_item(
                item_key="warm_goat_milk", item_name="一瓶温热羊奶", category="食物",
                cost=80, decision_reason="想喝热的", mood="平静", decision_period="morning",
            )
            with self.assertRaises(ValueError):
                repo.purchase_life_item(
                    item_key="grilled_saury", item_name="一小袋鱼干", category="食物",
                    cost=120, decision_reason="又饿了", mood="平静", decision_period="morning",
                )
            repo.purchase_life_item(
                item_key="grilled_saury", item_name="一小袋鱼干", category="食物",
                cost=120, decision_reason="午饭想吃鱼", mood="开心", decision_period="noon",
            )
            self.assertEqual(
                800, repo.get("niannian_vault_core")["niannian_piggy_bank"]
            )
            self.assertEqual(2, len(repo.get_life_summary()["recent_events"]))
            repo.close()

    def test_dynamic_catalog_and_pet_lifecycle_are_persistent(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            item = repo.register_life_catalog_item(
                item_key="ai_raincoat", item_name="杏黄色小雨衣", category="衣物",
                cost=640, durable=True, discovered_by="ai",
            )
            self.assertEqual("杏黄色小雨衣", item["item_name"])
            self.assertTrue(any(
                entry["item_key"] == "ai_raincoat" for entry in repo.get_life_catalog()
            ))

            repo.replace(
                "niannian_vault_core",
                {"niannian_piggy_bank": 3000, "niannian_piggy_bank_sources": {}},
            )
            repo.purchase_life_item(
                item_key="adopt_test_cat", item_name="收养流浪猫“小灰”", category="宠物",
                cost=900, decision_reason="不想让它继续淋雨", mood="伤感",
                durable=True, decision_period="bedtime",
                metadata={"pet_name": "小灰", "species": "流浪猫"},
            )
            summary = repo.get_life_summary()
            self.assertEqual("小灰", summary["living_pets"][0]["pet_name"])

            lifecycle = repo.advance_pet_lifecycle(
                today="2026-07-19", health_loss={"adopt_test_cat": 100},
            )
            self.assertEqual("小灰", lifecycle["deaths"][0]["pet_name"])
            self.assertEqual("伤感", lifecycle["mood_lock"]["mood_lock_value"])
            runtime = repo.get("bot_runtime_state")
            self.assertEqual("宠物离世", runtime["mood_lock_reason"])
            self.assertGreater(runtime["mood_lock_until"], 0)
            summary = repo.get_life_summary()
            self.assertEqual([], summary["living_pets"])
            self.assertEqual("deceased", summary["departed_pets"][0]["status"])
            self.assertEqual("宠物离世", summary["recent_events"][0]["category"])
            repo.close()

    def test_life_purchase_enforces_living_pet_limit_inside_transaction(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            repo.replace(
                "niannian_vault_core",
                {"niannian_piggy_bank": 5000, "niannian_piggy_bank_sources": {}},
            )
            for index in range(2):
                repo.purchase_life_item(
                    item_key=f"pet-{index}",
                    item_name=f"收养小猫“{index}”",
                    category="宠物",
                    cost=900,
                    decision_reason="带它回家",
                    mood="开心",
                    durable=True,
                    decision_period=f"period-{index}",
                    metadata={"pet_name": f"小猫{index}", "species": "流浪猫"},
                )
            before = repo.get("niannian_vault_core")["niannian_piggy_bank"]
            with self.assertRaisesRegex(ValueError, "living pet limit"):
                repo.purchase_life_item(
                    item_key="pet-2",
                    item_name="收养小猫“三号”",
                    category="宠物",
                    cost=900,
                    decision_reason="也带它回家",
                    mood="期待",
                    durable=True,
                    decision_period="period-2",
                    metadata={"pet_name": "三号", "species": "流浪猫"},
                )
            self.assertEqual(
                before, repo.get("niannian_vault_core")["niannian_piggy_bank"]
            )
            self.assertEqual(
                2,
                repo.connection.execute(
                    "SELECT COUNT(*) FROM niannian_pets WHERE status='living'"
                ).fetchone()[0],
            )
            self.assertEqual(
                2,
                repo.connection.execute(
                    "SELECT COUNT(*) FROM niannian_life_events"
                ).fetchone()[0],
            )
            repo.close()

    def test_concurrent_life_purchases_cannot_exceed_living_pet_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            seed = ServerStateRepository(path)
            seed.replace(
                "niannian_vault_core",
                {"niannian_piggy_bank": 5000, "niannian_piggy_bank_sources": {}},
            )
            seed.purchase_life_item(
                item_key="pet-seed",
                item_name="收养小猫“先住客”",
                category="宠物",
                cost=900,
                decision_reason="带它回家",
                mood="开心",
                durable=True,
                decision_period="seed",
                metadata={"pet_name": "先住客", "species": "流浪猫"},
            )
            seed.close()

            repos = [ServerStateRepository(path) for _ in range(2)]
            barrier = threading.Barrier(2)
            outcomes = []
            outcome_lock = threading.Lock()

            def purchase(index):
                barrier.wait()
                try:
                    repos[index].purchase_life_item(
                        item_key=f"pet-race-{index}",
                        item_name=f"收养小猫“候选{index}”",
                        category="宠物",
                        cost=900,
                        decision_reason="带它回家",
                        mood="期待",
                        durable=True,
                        decision_period=f"race-{index}",
                        metadata={
                            "pet_name": f"候选{index}",
                            "species": "流浪猫",
                        },
                    )
                    result = "bought"
                except ValueError as error:
                    result = str(error)
                with outcome_lock:
                    outcomes.append(result)

            threads = [
                threading.Thread(target=purchase, args=(index,))
                for index in range(2)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            self.assertEqual(1, outcomes.count("bought"))
            self.assertEqual(
                1,
                sum("living pet limit" in outcome for outcome in outcomes),
            )
            self.assertEqual(
                2,
                repos[0].connection.execute(
                    "SELECT COUNT(*) FROM niannian_pets WHERE status='living'"
                ).fetchone()[0],
            )
            self.assertEqual(
                3200,
                repos[0].get("niannian_vault_core")["niannian_piggy_bank"],
            )
            for repo in repos:
                repo.close()

    def test_home_stray_rescue_uses_the_same_pet_lifecycle(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            repo.replace(
                "niannian_vault_core",
                {"niannian_piggy_bank": 777, "niannian_piggy_bank_sources": {}},
            )
            first = repo.rescue_home_stray(rescued_by="player-a", mood="开心")
            second = repo.rescue_home_stray(rescued_by="player-b", mood="平静")
            third = repo.rescue_home_stray(rescued_by="player-c", mood="期待")
            self.assertEqual("adopted", first["status"])
            self.assertEqual("adopted", second["status"])
            self.assertEqual("capacity", third["status"])
            summary = repo.get_life_summary(limit=5)
            self.assertEqual(2, len(summary["living_pets"]))
            self.assertEqual("宠物救助", summary["recent_events"][0]["category"])
            self.assertEqual(
                777, repo.get("niannian_vault_core")["niannian_piggy_bank"]
            )
            repo.close()

    def test_players_can_interact_with_a_living_pet_once_per_action_each_day(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            repo.replace(
                "niannian_vault_core",
                {"niannian_piggy_bank": 3000, "niannian_piggy_bank_sources": {}},
            )
            repo.purchase_life_item(
                item_key="adopt_test_cat", item_name="收养流浪猫“小灰”", category="宠物",
                cost=900, decision_reason="不想让它继续淋雨", mood="伤感",
                durable=True, decision_period="bedtime",
                metadata={"pet_name": "小灰", "species": "流浪猫"},
            )
            repo.connection.execute(
                "UPDATE niannian_pets SET health=70,happiness=60 WHERE item_key='adopt_test_cat'"
            )
            repo.connection.commit()

            result = repo.interact_with_pet(
                user_id="player-a", pet_name="小灰", action="play", today="2026-07-25"
            )
            self.assertEqual(72, result["happiness"])
            self.assertEqual(70, result["health"])
            with self.assertRaises(ValueError):
                repo.interact_with_pet(
                    user_id="player-a", pet_name="小灰", action="play", today="2026-07-25"
                )
            fed = repo.interact_with_pet(
                user_id="player-a", pet_name="小灰", action="feed", today="2026-07-25"
            )
            self.assertEqual(76, fed["health"])
            self.assertEqual(77, fed["happiness"])
            other_player = repo.interact_with_pet(
                user_id="player-b", pet_name="小灰", action="play", today="2026-07-25"
            )
            self.assertEqual(89, other_player["happiness"])
            repo.close()

    def test_pet_interaction_rejects_unknown_or_departed_pet(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = ServerStateRepository(Path(folder) / "state.db")
            with self.assertRaises(ValueError):
                repo.interact_with_pet(
                    user_id="player-a", pet_name="不存在", action="play"
                )
            repo.close()

    def test_player_pet_feeding_consumes_species_appropriate_food_atomically(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            SQLiteStore(path).close()
            repo = ServerStateRepository(path)
            with repo.connection:
                repo.connection.execute(
                    "INSERT INTO niannian_pets(item_key,pet_name,species,health,happiness) "
                    "VALUES ('cat-food-test','团子','流浪猫',70,60)"
                )
                repo.connection.execute(
                    "INSERT INTO user_inventory(user_id,position,item_name) "
                    "VALUES ('player-a',0,'小杂鱼')"
                )
            result = repo.interact_with_pet(
                user_id="player-a",
                pet_name="团子",
                action="feed",
                food_item="小杂鱼",
                require_food=True,
                today="2026-07-26",
            )
            self.assertEqual("小杂鱼", result["food_item"])
            self.assertEqual(76, result["health"])
            self.assertEqual(67, result["happiness"])
            self.assertEqual(
                0,
                repo.connection.execute(
                    "SELECT COUNT(*) FROM user_inventory WHERE user_id='player-a'"
                ).fetchone()[0],
            )
            self.assertEqual(
                (-1, 0),
                repo.connection.execute(
                    "SELECT delta,balance_after FROM asset_ledger "
                    "WHERE reason='pet_feeding'"
                ).fetchone(),
            )
            repo.close()

    def test_turtle_rejects_fish_without_consuming_it_and_uses_turtle_traits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            SQLiteStore(path).close()
            repo = ServerStateRepository(path)
            with repo.connection:
                repo.connection.execute(
                    "INSERT INTO niannian_pets(item_key,pet_name,species) "
                    "VALUES ('turtle-food-test','慢慢','小乌龟')"
                )
                repo.connection.execute(
                    "INSERT INTO niannian_pet_progress(item_key,trait,favorite_food) "
                    "VALUES ('turtle-food-test','贪吃的侦察员','脆甜农产')"
                )
                repo.connection.execute(
                    "INSERT INTO user_inventory(user_id,position,item_name) "
                    "VALUES ('player-a',0,'小杂鱼')"
                )
            with self.assertRaisesRegex(ValueError, "rejects"):
                repo.interact_with_pet(
                    user_id="player-a",
                    pet_name="慢慢",
                    action="feed",
                    food_item="小杂鱼",
                    require_food=True,
                    today="2026-07-26",
                )
            self.assertEqual(
                ["小杂鱼"],
                [
                    row[0] for row in repo.connection.execute(
                        "SELECT item_name FROM user_inventory WHERE user_id='player-a'"
                    )
                ],
            )
            pet = repo.get_life_summary()["living_pets"][0]
            self.assertIn(
                pet["trait"],
                {
                    "慢吞吞的晒背家",
                    "谨慎的水边向导",
                    "稳重的小收藏家",
                    "倔强的守门员",
                },
            )
            repo.close()

    def test_pet_treatment_consumes_medicine_and_can_heal_or_kill(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            SQLiteStore(path).close()
            repo = ServerStateRepository(path)
            with repo.connection:
                repo.connection.execute(
                    "INSERT INTO niannian_pets"
                    "(item_key,pet_name,species,health,happiness,condition,illness_severity) "
                    "VALUES ('sick-cat','小灰','流浪猫',20,50,'sick',3)"
                )
                repo.connection.execute(
                    "INSERT INTO user_inventory(user_id,position,item_name) "
                    "VALUES ('healer',0,'宠物草药包')"
                )
            healed = repo.treat_pet(
                user_id="healer",
                pet_name="小灰",
                medicine="宠物草药包",
                today="2026-07-27",
                outcome_roll=0.0,
            )
            self.assertTrue(healed["success"])
            self.assertEqual(37, healed["health"])
            self.assertEqual(
                "healthy",
                repo.connection.execute(
                    "SELECT condition FROM niannian_pets WHERE item_key='sick-cat'"
                ).fetchone()[0],
            )

            with repo.connection:
                repo.connection.execute(
                    "UPDATE niannian_pets SET health=3,happiness=20,"
                    "condition='sick',illness_severity=3 WHERE item_key='sick-cat'"
                )
                repo.connection.execute(
                    "INSERT INTO user_inventory(user_id,position,item_name) "
                    "VALUES ('healer',0,'宠物草药包')"
                )
            failed = repo.treat_pet(
                user_id="healer",
                pet_name="小灰",
                medicine="宠物草药包",
                today="2026-07-28",
                outcome_roll=1.0,
            )
            self.assertFalse(failed["success"])
            self.assertTrue(failed["died"])
            self.assertEqual(
                "deceased",
                repo.connection.execute(
                    "SELECT status FROM niannian_pets WHERE item_key='sick-cat'"
                ).fetchone()[0],
            )
            self.assertEqual(
                "宠物离世", repo.get_life_summary()["recent_events"][0]["category"]
            )
            repo.close()
