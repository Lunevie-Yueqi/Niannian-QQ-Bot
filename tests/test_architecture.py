import ast
import pathlib
import unittest


ROOT = pathlib.Path(__file__).parents[1]


class ArchitectureTests(unittest.TestCase):
    def test_gameplay_cannot_write_vault_fields_directly(self):
        offenders = []
        for path in [*(ROOT / "plugins").glob("*.py"), ROOT / "qq_bot_main.py"]:
            text = path.read_text(encoding="utf-8")
            if 'bot_state["niannian_piggy_bank"]' in text or 'bot_state["niannian_piggy_bank_sources"]' in text:
                offenders.append(path.name)
        self.assertEqual([], offenders, "piggy-bank writes must use adjust_niannian_vault")
    def python_sources(self):
        yield from (ROOT / "common").glob("*.py")
        yield from (ROOT / "plugins").glob("*.py")
        yield ROOT / "qq_bot_main.py"

    def test_tinydb_runtime_dependency_is_gone(self):
        offenders = []
        for path in self.python_sources():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import) and any(alias.name == "tinydb" for alias in node.names):
                    offenders.append(f"{path.name}:{node.lineno}")
                if isinstance(node, ast.ImportFrom) and node.module == "tinydb":
                    offenders.append(f"{path.name}:{node.lineno}")
        self.assertEqual([], offenders)
        self.assertNotIn("tinydb", (ROOT / "requirements.txt").read_text(encoding="utf-8").lower())

    def test_known_feature_cycles_are_removed(self):
        forbidden = {
            ("common.config", "common.data_manager"),
            ("plugins.housing", "plugins.rift_exploration"),
            ("plugins.fishing", "plugins.shop"),
            ("plugins.shop", "plugins.npc_trader"),
        }
        found = set()
        for path in self.python_sources():
            module = ("common." if path.parent.name == "common" else "plugins." if path.parent.name == "plugins" else "") + path.stem
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom):
                    continue
                if node.level and path.parent.name == "plugins":
                    target = "plugins." + (node.module or "")
                elif node.module:
                    target = node.module
                else:
                    continue
                if (module, target) in forbidden:
                    found.add((module, target))
        self.assertEqual(set(), found)

    def test_runtime_does_not_reference_legacy_state_files(self):
        runtime_files = [ROOT / "common" / "config.py", ROOT / "common" / "data_manager.py"]
        combined = "\n".join(path.read_text(encoding="utf-8") for path in runtime_files)
        self.assertNotIn("bot_state.json", combined)
        self.assertNotIn("TinyDB(", combined)

    def test_critical_economy_plugins_use_transaction_services(self):
        marketplace = (ROOT / "plugins" / "marketplace.py").read_text(encoding="utf-8")
        shop = (ROOT / "plugins" / "shop.py").read_text(encoding="utf-8")
        gacha = (ROOT / "plugins" / "gacha.py").read_text(encoding="utf-8")
        boss = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        auction = (ROOT / "plugins" / "black_market_auction.py").read_text(encoding="utf-8")
        housing = (ROOT / "plugins" / "housing.py").read_text(encoding="utf-8")
        self.assertIn("create_market_listing(", marketplace)
        self.assertIn("purchase_market_listing(", shop)
        self.assertIn("purchase_shop_item(", shop)
        self.assertNotIn("piggy_profit_shop", shop)
        self.assertNotIn('market_table.update({"status": "sold"', shop)
        self.assertIn("commit_gacha_operation(", gacha)
        self.assertNotIn("create_task(grant_achievement", gacha)
        shard_start = gacha.index("shard_shop_matcher =")
        shard_end = gacha.index("# 强制刷新碎片商店库存", shard_start)
        shard_body = gacha[shard_start:shard_end]
        self.assertIn("exchange_gacha_shards(", shard_body)
        self.assertIn("set_gacha_target(", shard_body)
        self.assertNotIn("update_user_assets_hybrid(", shard_body)
        self.assertIn("claim_world_boss_reward(user_id)", boss)
        self.assertNotIn("import_tinydb_json", (ROOT / "common" / "sqlite_documents.py").read_text(encoding="utf-8"))
        self.assertIn("settle_black_market_auction(", auction)
        self.assertIn('settlement["status"] == "already_settled"', auction)
        self.assertIn("update_player_and_rescue_home_stray(", housing)
        self.assertNotIn("rescue_niannian_home_stray(", housing)
        games = (ROOT / "plugins" / "games.py").read_text(encoding="utf-8")
        self.assertIn("settle_duel(", games)
        self.assertNotIn("winner_data['fish_count'] + wager", games)
        self.assertNotIn("loser_data['fish_count'] - wager", games)
        pvp = (ROOT / "plugins" / "pvp_system.py").read_text(encoding="utf-8")
        revenge_start = pvp.index("revenge_matcher =")
        revenge_end = pvp.index("# 突袭金库", revenge_start)
        revenge_body = pvp[revenge_start:revenge_end]
        self.assertIn("settle_revenge(", revenge_body)
        self.assertNotIn("new_attacker_fish_count", revenge_body)
        bank_rob_start = pvp.index("bank_rob_matcher =")
        bank_rob_body = pvp[bank_rob_start:]
        self.assertIn("settle_bank_rob(", bank_rob_body)
        self.assertIn("if force_success or random.random() < success_chance:", bank_rob_body)
        self.assertNotIn("victim_data['bank_savings']['balance'] -=", bank_rob_body)
        self.assertNotIn("attacker_buffs.pop(buff_index_to_remove)", bank_rob_body)
        raid_start = pvp.index("attack_matcher =")
        raid_end = pvp.index("# 通缉榜查询指令", raid_start)
        raid_body = pvp[raid_start:raid_end]
        self.assertIn("settle_pocket_raid(", raid_body)
        self.assertNotIn("victim_data['fish_count'] -= stolen_amount", raid_body)
        self.assertNotIn("bot_state[\"wanted_list\"].pop(victim_id)", raid_body)
        scouting = (ROOT / "plugins" / "scouting_system.py").read_text(encoding="utf-8")
        self.assertIn("commit_scout(", scouting)
        self.assertNotIn("update_user_assets_hybrid", scouting)
        photography = (ROOT / "plugins" / "photography.py").read_text(encoding="utf-8")
        self.assertIn("commit_photograph(", photography)
        self.assertIn("async def _(bot: Bot, event:", photography)
        self.assertNotIn("update_user_assets_hybrid", photography)
        bank = (ROOT / "plugins" / "bank_system.py").read_text(encoding="utf-8")
        self.assertIn("contribute_guardian_rune(", bank)
        rune_start = bank.index("activate_rune_matcher =")
        rune_end = bank.index("# ---", rune_start + 10)
        self.assertNotIn("db.table('server_stats').update(rune_data", bank[rune_start:rune_end])
        self.assertIn("start_vault_defense(", bank)
        withdrawal_start = bank.index('elif cmd == "取款":')
        withdrawal_end = bank.index("@vault_view_matcher.handle()", withdrawal_start)
        withdrawal_body = bank[withdrawal_start:withdrawal_end]
        self.assertIn("settle_bank_withdrawal(", withdrawal_body)
        self.assertNotIn("update_user_assets_hybrid(", withdrawal_body)
        self.assertNotIn("update_user_and_vault(", withdrawal_body)
        self.assertIn("consume_item_and_update_runtime(", shop)
        ring_start = shop.index('elif item_to_use == "破碎誓约之戒"')
        ring_end = shop.index('elif item_to_use == "星旅者的罗盘"', ring_start)
        self.assertIn("_start_vault_defense_event(user_id, item_to_use)", shop[ring_start:ring_end])
        self.assertNotIn("update_user_assets_hybrid", shop[ring_start:ring_end])
        gardening = (ROOT / "plugins" / "gardening.py").read_text(encoding="utf-8")
        plant_start = gardening.index("plant_matcher =")
        plant_end = gardening.index("# 2. /我的花盆", plant_start)
        self.assertIn("plant_item(", gardening[plant_start:plant_end])
        self.assertNotIn("firsts_table.insert", gardening[plant_start:plant_end])
        self.assertIn("commit_gardening_operation(", gardening)
        self.assertNotIn("firsts_table.insert", gardening)
        yami = (ROOT / "plugins" / "npc_yami.py").read_text(encoding="utf-8")
        self.assertIn("settle_inventory_interaction(", yami)
        self.assertIn("settle_yami_cleanup(", yami)
        self.assertNotIn("update_user_assets_hybrid(target_id", yami)
        npc_pvp = (ROOT / "plugins" / "pvp_npc.py").read_text(encoding="utf-8")
        self.assertIn("settle_npc_raid(", npc_pvp)
        self.assertNotIn("update_npc_alert(", npc_pvp)
        self.assertNotIn('["grudges"].add(', npc_pvp)
        trader = (ROOT / "plugins" / "npc_trader.py").read_text(encoding="utf-8")
        self.assertIn("settle_runtime_stock_trade(", trader)
        self.assertNotIn('["stock"] -=', trader)
        lottery = (ROOT / "plugins" / "lottery.py").read_text(encoding="utf-8")
        self.assertIn("settle_lottery_punishment(", lottery)
        self.assertNotIn("update_user_assets_hybrid(linked_uid", lottery)
        housing = (ROOT / "plugins" / "housing.py").read_text(encoding="utf-8")
        villa_start = housing.index("async def _action_for_luxury_villa")
        villa_end = housing.index("async def _action_for_space_station", villa_start)
        self.assertIn("actual_loss = min(loss", housing[villa_start:villa_end])
        redeem_start = boss.index("async def handle_rift_redeem")
        redeem_end = boss.index("# ---", redeem_start)
        redeem_body = boss[redeem_start:redeem_end]
        self.assertIn("purchase_rift_shop_item(", redeem_body)
        self.assertNotIn("update_user_assets_hybrid(", redeem_body)
        purification = (ROOT / "plugins" / "rift_purification.py").read_text(encoding="utf-8")
        purify_start = purification.index("purify_matcher =")
        purify_end = purification.index("# 4. 装备管理指令", purify_start)
        purify_body = purification[purify_start:purify_end]
        self.assertIn("settle_rift_purification(", purify_body)
        self.assertNotIn("update_user_assets_hybrid(", purify_body)
        self.assertNotIn("adjust_niannian_vault(", purify_body)
        self.assertNotIn("claim_insight_special_first_blood(", purify_body)
        timeout_start = purification.index("async def handle_rift_taunt")
        timeout_end = purification.index("async def spawn_rift_randomly", timeout_start)
        timeout_body = purification[timeout_start:timeout_end]
        self.assertIn("settle_rift_timeout(", timeout_body)
        self.assertNotIn("adjust_niannian_vault(", timeout_body)
        self.assertNotIn('bot_state.pop("active_rift"', timeout_body)
        bribe = (ROOT / "plugins" / "bribe.py").read_text(encoding="utf-8")
        self.assertIn("settle_bribe(", bribe)
        self.assertNotIn("update_user_assets_hybrid(", bribe)
        fishing = (ROOT / "plugins" / "fishing.py").read_text(encoding="utf-8")
        gamble_start = fishing.index("double_down_matcher =")
        gamble_end = fishing.index("# 绝密鱼饵工坊指令系统", gamble_start)
        gamble_body = fishing[gamble_start:gamble_end]
        self.assertIn("settle_gambler_hook(", gamble_body)
        self.assertNotIn("update_user_assets_hybrid(", gamble_body)
        restock_start = fishing.index("bribe_restock_matcher =")
        restock_end = fishing.index("bribe_discount_matcher =", restock_start)
        restock_body = fishing[restock_start:restock_end]
        self.assertIn("settle_secret_shop_restock_bribe(", restock_body)
        self.assertNotIn("update_user_assets_hybrid(", restock_body)
        self.assertNotIn("update_user_and_vault(", restock_body)
        self.assertNotIn("adjust_niannian_vault(", restock_body)
        self.assertNotIn("server_stats_table.update", restock_body)
        combat_start = boss.index("async def _resolve_combat")
        combat_end = boss.index("@log_item_stats\nasync def find_loot", combat_start)
        combat_body = boss[combat_start:combat_end]
        self.assertIn("settle_rift_exploration_combat(", combat_body)
        self.assertIn("settle_rift_exploration_loss(", combat_body)
        self.assertNotIn("update_user_assets_hybrid(", combat_body)
        self.assertNotIn("claim_insight_special_first_blood(", combat_body)
        self.assertNotIn("server_stats_table.update", combat_body)
        daily_tasks = (ROOT / "plugins" / "daily_tasks.py").read_text(encoding="utf-8")
        ai_action_start = daily_tasks.index("async def _settle_proactive_actions")
        ai_action_end = daily_tasks.index("# 无感监听拦截器", ai_action_start)
        ai_action_body = daily_tasks[ai_action_start:ai_action_end]
        self.assertIn("settle_ai_action_batch(", ai_action_body)
        self.assertNotIn("adjust_niannian_vault(", ai_action_body)
        self.assertNotIn("update_user_and_vault(", ai_action_body)
        self.assertNotIn("update_user_assets_hybrid(", ai_action_body)

    def test_retry_sensitive_scheduled_jobs_have_idempotent_services(self):
        leaderboard = (ROOT / "plugins" / "leaderboard.py").read_text(encoding="utf-8")
        rift = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        greenhouse = (ROOT / "plugins" / "dream_greenhouse.py").read_text(encoding="utf-8")
        self.assertIn("prepare_weekly_stats(period_key)", leaderboard)
        self.assertIn("finalize_weekly_stats(period_key)", leaderboard)
        self.assertIn("settle_rift_overflow_damage(", rift)
        self.assertIn("last_daily_update_date", greenhouse)
        self.assertIn("daily_greenhouse_settlement(", greenhouse)
        feed_start = greenhouse.index("async def _(", greenhouse.index("feed_creature_matcher"))
        feed_end = greenhouse.index("# 5. 每日自动更新任务", feed_start)
        feed_body = greenhouse[feed_start:feed_end]
        self.assertLess(
            feed_body.index("_commit_greenhouse("),
            feed_body.index('grant_achievement(bot, event, user_id, "恃宠而骄的小家伙")'),
        )

    def test_gacha_and_rift_keep_immutable_inventory_settlement_baselines(self):
        gacha = (ROOT / "plugins" / "gacha.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(
            gacha.count("base_inventory = list(user.get('inventory', []))"), 2
        )
        self.assertGreaterEqual(
            gacha.count("user['fish_count'], base_inventory"), 2
        )

        rift = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        analyzer_start = rift.index("def _consume_pending_analyzer_use")
        analyzer_end = rift.index(
            "async def _notify_committed_analyzer_use", analyzer_start
        )
        analyzer_body = rift[analyzer_start:analyzer_end]
        self.assertIn("settlement_base_inventory", analyzer_body)
        self.assertLess(
            analyzer_body.index("settlement_base_inventory"),
            analyzer_body.index("consume_item_durability"),
        )
        self.assertIn("analyzer_consumed", analyzer_body)
        resolve_start = rift.index("async def _resolve_combat")
        resolve_end = rift.index("@log_item_stats\nasync def find_loot", resolve_start)
        resolve_body = rift[resolve_start:resolve_end]
        self.assertGreaterEqual(resolve_body.count("settlement_base_inventory"), 2)
        self.assertGreaterEqual(
            resolve_body.count("refund_rift_exploration_stamina("), 2
        )

    def test_scheduled_jobs_do_not_pass_duplicate_replace_existing_argument(self):
        offenders = []
        for path in (ROOT / "plugins").glob("*.py"):
            if "replace_existing=" in path.read_text(encoding="utf-8"):
                offenders.append(path.name)
        self.assertEqual([], offenders)

    def test_known_gameplay_success_paths_do_not_reference_undefined_names(self):
        foraging = (ROOT / "plugins" / "foraging.py").read_text(encoding="utf-8")
        purification = (ROOT / "plugins" / "rift_purification.py").read_text(encoding="utf-8")
        self.assertNotIn("datetime.date.today()", foraging)
        self.assertIn("bonus_value = _get_enhance_bonus(item_to_enhance)", purification)
        bank = (ROOT / "plugins" / "bank_system.py").read_text(encoding="utf-8")
        yami = (ROOT / "plugins" / "npc_yami.py").read_text(encoding="utf-8")
        offering = (ROOT / "plugins" / "offering.py").read_text(encoding="utf-8")
        rift = (ROOT / "plugins" / "rift_exploration.py").read_text(encoding="utf-8")
        scouting = (ROOT / "plugins" / "scouting_system.py").read_text(encoding="utf-8")
        shop = (ROOT / "plugins" / "shop.py").read_text(encoding="utf-8")
        self.assertIn("ActionFailed", "\n".join(bank.splitlines()[:15]))
        self.assertIn("async def _(bot: Bot, event: GroupMessageEvent, matcher: Matcher):", yami)
        self.assertIn("async def handle_offer_item(bot: Bot, event:", offering)
        self.assertIn("async def handle_redeem_item(bot: Bot, event:", offering)
        self.assertIn("consumed_boss_items = []", rift)
        self.assertIn("fish_loss = 0", rift)
        self.assertIn(
            'first_reward_candidates["first_collector_insight_claimed"] = 3000',
            rift,
        )
        self.assertIn(
            "first_reward_candidates=first_reward_candidates",
            rift,
        )
        self.assertIn("from .achievements import grant_achievement", scouting)
        safe_upgrade = shop[shop.index("upgrade_safe_matcher ="):]
        self.assertIn("async def _(bot: Bot, event:", safe_upgrade)

    def test_home_set_guide_reads_all_theme_progress_not_only_active_focus(self):
        housing = (ROOT / "plugins" / "housing.py").read_text(encoding="utf-8")
        start = housing.index("def _set_guide_text")
        end = housing.index("\nHOME_VISITORS =", start)
        body = housing[start:end]
        self.assertIn('.get("set_progress", {})', body)
        self.assertNotIn('["active_sets"][theme]', body)

    def test_adventure_multi_asset_rewards_are_single_player_writes(self):
        adventure = (ROOT / "plugins" / "adventure.py").read_text(encoding="utf-8")
        dagger_start = adventure.index('elif user_choice in ["匕首"]')
        dagger_end = adventure.index("# 失败分支", dagger_start)
        self.assertEqual(1, adventure[dagger_start:dagger_end].count("update_user_assets_hybrid("))
        alley_start = adventure.index('if user_choice in ["拿出小鱼干", "1", "1."]')
        alley_end = adventure.index('elif user_choice in ["让年年和它交涉"', alley_start)
        self.assertEqual(1, adventure[alley_start:alley_end].count("update_user_assets_hybrid("))

    def test_heart_to_heart_reward_and_daily_state_are_single_player_write(self):
        interactions = (ROOT / "plugins" / "interactions.py").read_text(encoding="utf-8")
        start = interactions.index("@heart_to_heart_matcher.handle()")
        end = interactions.index("# ---", start)
        body = interactions[start:end]
        self.assertEqual(1, body.count("update_user_assets_hybrid("))
        self.assertLess(body.index("update_user_assets_hybrid("), body.index("produce_item(gift_item, 1)"))

    def test_greenhouse_unlock_and_harvest_use_one_player_write(self):
        greenhouse = (ROOT / "plugins" / "dream_greenhouse.py").read_text(encoding="utf-8")
        start = greenhouse.index("@greenhouse_matcher.handle()")
        end = greenhouse.index("# 指令：建造生态区", start)
        body = greenhouse[start:end]
        self.assertEqual(1, body.count("_commit_greenhouse("))
        self.assertNotIn("update_user_assets_hybrid(", body)
        self.assertLess(body.index("_commit_greenhouse("), body.index("consume_item(key_item, 1)"))
        self.assertLess(body.index("_commit_greenhouse("), body.index("produce_item(item, quantity)"))

    def test_random_event_settlement_uses_one_changed_fields_write(self):
        events = (ROOT / "plugins" / "random_events.py").read_text(encoding="utf-8")
        start = events.index("async def handle_event_response")
        end = events.index("# §3. 事件触发器", start)
        body = events[start:end]
        self.assertEqual(1, body.count("update_user_assets_hybrid("))
        self.assertNotIn("update_user_assets_hybrid(user_id, user)", body)
        self.assertIn("changed_assets", body)
        self.assertIn("pending_achievements", body)

    def test_fishing_stamina_bribes_commit_payment_and_vault_together(self):
        fishing = (ROOT / "plugins" / "fishing.py").read_text(encoding="utf-8")
        start = fishing.index("bribe_for_stamina_matcher =")
        end = fishing.index("# 自动吃鱼干", start)
        body = fishing[start:end]
        self.assertGreaterEqual(body.count("update_user_and_vault("), 4)
        self.assertNotIn("adjust_niannian_vault(", body)
        self.assertNotIn("update_user_assets_hybrid(", body)
        main_start = fishing.index("@fishing_matcher.handle()")
        main_end = fishing.index("pond_checker =", main_start)
        main_body = fishing[main_start:main_end]
        self.assertNotIn("adjust_niannian_vault(", main_body)
        self.assertIn("vault_profit", main_body)
        self.assertIn("update_user_and_vault(", main_body)

    def test_secret_shop_discount_bribe_uses_cross_domain_service(self):
        fishing = (ROOT / "plugins" / "fishing.py").read_text(encoding="utf-8")
        start = fishing.index("bribe_discount_matcher =")
        end = fishing.index("# ---", start)
        body = fishing[start:end]
        self.assertIn("settle_secret_shop_discount_bribe(", body)
        self.assertNotIn("update_user_assets_hybrid(", body)
        self.assertNotIn("adjust_niannian_vault(", body)
        self.assertNotIn("server_stats_table.update", body)
        refresh_start = fishing.index("def get_or_refresh_top_secret_shop")
        refresh_end = fishing.index("# 鱼类图鉴数据", refresh_start)
        refresh_body = fishing[refresh_start:refresh_end]
        self.assertIn("refresh_secret_shop(", refresh_body)
        self.assertNotIn("adjust_niannian_vault(", refresh_body)
        self.assertNotIn("server_stats_table.update", refresh_body)
        purchase_start = fishing.index("buy_secret_bait_matcher =")
        purchase_end = fishing.index("bribe_restock_matcher =", purchase_start)
        purchase_body = fishing[purchase_start:purchase_end]
        self.assertIn("purchase_secret_bait(", purchase_body)
        self.assertNotIn("server_stats_table.update", purchase_body)
        self.assertNotIn("update_user_assets_hybrid(", purchase_body)

    def test_runtime_modules_do_not_split_player_and_vault_writes(self):
        runtime_sources = [
            (ROOT / "qq_bot_main.py").read_text(encoding="utf-8"),
            *((path.read_text(encoding="utf-8")) for path in (ROOT / "plugins").glob("*.py")),
        ]
        for source in runtime_sources:
            self.assertNotIn("adjust_niannian_vault(", source)
        main = runtime_sources[0]
        action_start = main.index('if action_type == "GIVE_FISH" and value > 0:')
        action_end = main.index('elif action_type == "ADD_FAVOR"', action_start)
        self.assertIn("settle_ai_fish_action(", main[action_start:action_end])

    def test_player_event_lock_is_owned_by_event_not_hook_task(self):
        source = (ROOT / "common" / "player_concurrency.py").read_text(encoding="utf-8")
        self.assertIn("PlayerEventLockRegistry", source)
        self.assertIn("release_player_event_lock(event)", source)
        self.assertNotIn("asyncio.current_task()", source)

    def test_scheduled_job_decorators_do_not_pass_replace_existing(self):
        offenders = []
        for path in [ROOT / "qq_bot_main.py", *(ROOT / "plugins").glob("*.py")]:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for decorator in node.decorator_list:
                    if not (
                        isinstance(decorator, ast.Call)
                        and isinstance(decorator.func, ast.Attribute)
                        and decorator.func.attr == "scheduled_job"
                    ):
                        continue
                    if any(keyword.arg == "replace_existing" for keyword in decorator.keywords):
                        offenders.append(f"{path.name}:{decorator.lineno}")
        self.assertEqual([], offenders)
