import ast
import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
LOTTERY = ROOT / "plugins" / "lottery.py"
SHOP = ROOT / "plugins" / "shop.py"
SHOP_DATA = ROOT / "plugins" / "shop_data.py"
FISHING = ROOT / "plugins" / "fishing.py"
USER_INTERACTIVE = ROOT / "plugins" / "user_interactive.py"
PROGRESSION_SOURCES = ROOT / "common" / "progression_sources.py"
MARKETPLACE = ROOT / "plugins" / "marketplace.py"


def _assignment(path: pathlib.Path, name: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    values = {}
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        simple_targets = [
            target.id for target in targets if isinstance(target, ast.Name)
        ]
        if not simple_targets:
            continue
        try:
            value = eval(
                compile(ast.Expression(node.value), str(path), "eval"),
                {"__builtins__": {}},
                values,
            )
        except (NameError, TypeError, ValueError):
            continue
        for target_name in simple_targets:
            values[target_name] = value
            if target_name == name:
                return value
    raise AssertionError(f"{name} is missing from {path.name}")


class PrayerSlipExchangeTests(unittest.TestCase):
    def setUp(self):
        self.source = LOTTERY.read_text(encoding="utf-8")

    def test_gate_ticket_names_and_fixed_prayer_stakes(self):
        self.assertEqual("聆星祈愿匣", _assignment(LOTTERY, "PRAYER_UNLOCK_ITEM"))
        self.assertEqual("月白祈愿札", _assignment(LOTTERY, "ORDINARY_PRAYER_SLIP"))
        self.assertEqual("星穹祈愿札", _assignment(LOTTERY, "CELESTIAL_PRAYER_SLIP"))
        self.assertEqual(
            {"月白祈愿札": 100, "星穹祈愿札": 1000},
            _assignment(LOTTERY, "PRAYER_SLIP_COSTS"),
        )

    def test_exchange_rates_match_current_player_instructions(self):
        self.assertEqual(
            {
                "UR": {
                    "cost": 1,
                    "reward_item": "星穹祈愿札",
                    "reward": 2,
                },
                "SSR": {
                    "cost": 5,
                    "reward_item": "星穹祈愿札",
                    "reward": 1,
                },
                "SR": {
                    "cost": 4,
                    "reward_item": "月白祈愿札",
                    "reward": 3,
                },
                "R": {
                    "cost": 10,
                    "reward_item": "月白祈愿札",
                    "reward": 3,
                },
                "JUNK": {
                    "cost": 20,
                    "reward_item": "月白祈愿札",
                    "reward": 1,
                },
            },
            _assignment(LOTTERY, "PRAYER_EXCHANGE_RULES"),
        )
        for rarity, rule in _assignment(LOTTERY, "PRAYER_EXCHANGE_RULES").items():
            self.assertIn(
                f"{rule['cost']}件 {rarity} → {rule['reward']}张【{rule['reward_item']}】",
                self.source,
            )

    def test_exchange_calculation_requires_whole_groups(self):
        tree = ast.parse(self.source)
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "calculate_prayer_exchange"
        )
        rules = _assignment(LOTTERY, "PRAYER_EXCHANGE_RULES")
        namespace = {"PRAYER_EXCHANGE_RULES": rules}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(LOTTERY), "exec"), namespace)
        calculate = namespace["calculate_prayer_exchange"]
        for rarity, rule in rules.items():
            with self.subTest(rarity=rarity):
                self.assertEqual(
                    (rule["reward_item"], rule["reward"] * 2),
                    calculate(rarity, rule["cost"] * 2),
                )
                for quantity in (0, -1, rule["cost"] - 1):
                    self.assertIsNone(calculate(rarity, quantity))
        self.assertIsNone(calculate("unknown", 1))

    def test_exchange_and_ticket_payment_are_atomic(self):
        self.assertIn('reason="prayer_slip_exchange"', self.source)
        self.assertIn('reason="prayer_slip_payment"', self.source)
        self.assertIn("result = commit_prayer_exchange(", self.source)
        self.assertIn("consume_item=item_name", self.source)
        self.assertIn("consume_quantity=quantity", self.source)
        self.assertIn("reward_item=reward_item", self.source)
        self.assertIn("reward_quantity=reward_quantity", self.source)
        self.assertIn("energy_cost=energy_cost", self.source)
        self.assertIn("consume_items={prayer_slip: 1}", self.source)

    def test_original_numeric_prayer_rules_and_prize_pool_are_unchanged(self):
        self.assertEqual(10, _assignment(LOTTERY, "DEFAULT_LOTTERY_COST"))
        self.assertEqual(10, _assignment(LOTTERY, "MIN_LOTTERY_COST"))
        self.assertEqual(100, _assignment(LOTTERY, "MAX_LOTTERY_COST"))
        self.assertEqual(
            [
                (0, 42),
                (0.5, 28),
                (1.0, 15),
                (1.5, 12),
                (5, 5),
                (10, 1.2),
                (20, 0.3),
            ],
            _assignment(LOTTERY, "PRIZE_POOL"),
        )
        self.assertIn("cost_input = int(arg_text)", self.source)
        self.assertIn(
            "if MIN_LOTTERY_COST <= cost_input <= max_pray_amount:",
            self.source,
        )

    def test_ticket_is_the_payment_but_prize_still_enters_fish_balance(self):
        self.assertIn(
            "fish_balance_change = net_change + "
            "(final_cost if prayer_slip_consumed else 0)",
            self.source,
        )

    def test_gate_is_a_unique_complete_star_chart_wish_reward(self):
        source = USER_INTERACTIVE.read_text(encoding="utf-8")
        tree = ast.parse(source)
        base_pool = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "wish_events"
                for target in node.targets
            )
        )
        self.assertEqual(30, len(base_pool.value.elts))
        self.assertIn('if "聆星祈愿匣" not in inventory:', source)
        self.assertIn('"id": "listening_star_prayer_box"', source)
        self.assertIn('"value": "聆星祈愿匣"', source)
        self.assertIn("chosen_event = random.choice(wish_events)", source)
        unowned_pool_size = len(base_pool.value.elts) + 1
        self.assertEqual(31, unowned_pool_size)
        self.assertAlmostEqual(
            1 / unowned_pool_size,
            0.03225806451612903,
        )
        self.assertLess(
            source.index('if "聆星祈愿匣" not in inventory:'),
            source.index('inventory.remove("完整的星象图")'),
        )

    def test_gate_and_slips_do_not_leak_into_generic_random_pools(self):
        source_bound_items = _assignment(
            PROGRESSION_SOURCES,
            "SOURCE_BOUND_ITEMS",
        )
        self.assertTrue({
            "聆星祈愿匣",
            "月白祈愿札",
            "星穹祈愿札",
        } <= source_bound_items)

    def test_gate_and_slips_cannot_be_listed_for_player_trade(self):
        source = MARKETPLACE.read_text(encoding="utf-8")
        start = source.index("UNTRADABLE_ITEMS = [")
        end = source.index("]", start)
        untradable_block = source[start:end]
        for item_name in ("聆星祈愿匣", "月白祈愿札", "星穹祈愿札"):
            self.assertIn(item_name, untradable_block)


class ItemSupplementTests(unittest.TestCase):
    def test_confirmed_rarities_are_explicit(self):
        rarities = _assignment(SHOP, "MANUAL_RARITY_MAP")
        fish_rarities = _assignment(SHOP, "FISH_RARITY_MAP")
        self.assertEqual("SR", rarities["Aris未寄出的信"])
        self.assertEqual("UR", rarities["幻彩琉璃鱼"])
        self.assertEqual("UR", fish_rarities["幻彩琉璃鱼"])
        self.assertEqual("UR", rarities["聆星祈愿匣"])
        self.assertEqual("SSR", rarities["星穹祈愿札"])
        self.assertEqual("SR", rarities["月白祈愿札"])

    def test_turtle_is_an_existing_material_category_item(self):
        materials = _assignment(SHOP, "CRAFTING_COOKING_MATERIALS_LIST")
        self.assertIn("甲鱼", materials)
        source = SHOP.read_text(encoding="utf-8")
        self.assertLess(
            source.index("if item_name in CRAFTING_COOKING_MATERIALS_LIST"),
            source.index("equipment_keywords ="),
        )

    def test_new_items_have_explanations(self):
        descriptions = _assignment(SHOP_DATA, "ITEM_DESCRIPTIONS")
        for item_name in ("聆星祈愿匣", "星穹祈愿札", "月白祈愿札"):
            self.assertIn(item_name, descriptions)
            self.assertTrue(descriptions[item_name].strip())

    def test_backpack_category_scope_was_not_expanded(self):
        source = SHOP.read_text(encoding="utf-8")
        self.assertNotIn("鱼获与水产", source)
        self.assertIn(
            'if "菜谱" in item_name or "《" in item_name: '
            'return "知识与秘籍"',
            source,
        )


class TrashKingEventOrderTests(unittest.TestCase):
    def test_fatal_catch_check_precedes_each_actual_item_handler(self):
        source = FISHING.read_text(encoding="utf-8")
        fatal_check = source.index(
            "    if (\n"
            "        fish_name in TRASH_KING_FATAL_CATCHES"
        )
        for item_branch in (
            '    elif fish_name == "断线水鬼":',
            '    elif fish_name == "克苏鲁的触须":',
            '    elif fish_name == "深渊凝视者之眼":',
        ):
            self.assertLess(fatal_check, source.index(item_branch))


if __name__ == "__main__":
    unittest.main()
