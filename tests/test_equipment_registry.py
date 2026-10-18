import ast
import pathlib
import re
import unittest

from plugins.rift_data import (
    ARTISAN_FORGING_RECIPES,
    BOSS_PART_FORGING_RECIPES,
    ENCHANTMENT_RECIPES,
    EQUIPMENT_STATS,
    EQUIPMENT_TACTICAL_TRAITS,
    UPGRADE_RECIPES,
)


ROOT = pathlib.Path(__file__).parents[1]


def _living_eye_finder():
    path = ROOT / "plugins" / "rift_purification.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    stages_node = next(
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name)
            and target.id == "LIVING_EYE_STAGES"
            for target in node.targets
        )
    )
    function_node = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_find_living_eye"
    )
    module = ast.Module(body=[function_node], type_ignores=[])
    ast.fix_missing_locations(module)
    namespace = {
        "LIVING_EYE_STAGES": ast.literal_eval(stages_node.value),
    }
    exec(compile(module, str(path), "exec"), namespace)
    return namespace["_find_living_eye"]


class EquipmentRegistryTests(unittest.TestCase):
    @staticmethod
    def _tier(item_name):
        match = re.search(r"T(\d+)", EQUIPMENT_STATS[item_name]["tier"])
        return int(match.group(1))

    def test_every_upgrade_target_and_base_is_equippable(self):
        for target, recipe in UPGRADE_RECIPES.items():
            self.assertIn(target, EQUIPMENT_STATS, target)
            self.assertIn(recipe["base_item"], EQUIPMENT_STATS, target)

    def test_every_artisan_and_enchantment_equipment_is_registered(self):
        for recipes in (ARTISAN_FORGING_RECIPES, ENCHANTMENT_RECIPES):
            for target, recipe in recipes.items():
                self.assertIn(target, EQUIPMENT_STATS, target)
                for base_item in recipe.get("base_items", []):
                    self.assertIn(base_item, EQUIPMENT_STATS, target)
                if recipe.get("base_item"):
                    self.assertIn(recipe["base_item"], EQUIPMENT_STATS, target)

    def test_every_equipment_input_is_lower_tier_than_its_target(self):
        for recipe_kind, recipes in (
            ("upgrade", UPGRADE_RECIPES),
            ("artisan", ARTISAN_FORGING_RECIPES),
            ("enchantment", ENCHANTMENT_RECIPES),
        ):
            for target, recipe in recipes.items():
                inputs = []
                if recipe.get("base_item"):
                    inputs.append(recipe["base_item"])
                inputs.extend(recipe.get("base_items", []))
                inputs.extend(
                    material
                    for material in recipe.get("materials", {})
                    if material in EQUIPMENT_STATS
                )
                for item_name in inputs:
                    with self.subTest(
                        recipe_kind=recipe_kind,
                        target=target,
                        input=item_name,
                    ):
                        self.assertLess(
                            self._tier(item_name),
                            self._tier(target),
                            f"{item_name} 不能作为同级或更低级目标 {target} 的材料",
                        )

    def test_boss_forge_names_are_the_only_names_used_by_rift_combat(self):
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(
            encoding="utf-8"
        )
        for item_name in BOSS_PART_FORGING_RECIPES:
            self.assertIn(item_name, source, item_name)
        legacy_ai_names = {
            "警戒者的猫爪刃", "铁锈王的先锋胸甲", "梦境棱镜·神谕",
            "逆流的神罚之锤", "与深渊对赌的星辰壁垒", "命运的未完回响",
            "始源之喵刃·破晓", "凝望终点的瞬影之服", "真理之眼·阴阳裁定",
            "解开禁忌的神罚之爪", "背誓君王的星辰战铠", "不眠的勘探核心",
            "世界树的寻根战斧", "万法归一之袍·镜界万象", "奇美拉的追猎之眼",
            "斩断摇篮曲的创世之刃", "世界树的永生圣铠·续写宿命",
            "未被书写的星穹之泪",
        }
        self.assertFalse(legacy_ai_names & set(source.split('"')))

    def test_every_boss_forge_name_has_matching_manual_rarity(self):
        shop_tree = ast.parse(
            (ROOT / "plugins" / "shop.py").read_text(encoding="utf-8")
        )
        rarity_node = next(
            node
            for node in shop_tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "MANUAL_RARITY_MAP"
                for target in node.targets
            )
        )
        manual_rarity = ast.literal_eval(rarity_node.value)
        tier_rarity = {3: "SR", 4: "SSR", 5: "UR", 6: "UR"}
        for item_name in BOSS_PART_FORGING_RECIPES:
            with self.subTest(item=item_name):
                self.assertEqual(
                    tier_rarity[self._tier(item_name)],
                    manual_rarity[item_name],
                )

    def test_known_equipment_regressions_are_registered_in_expected_slots(self):
        expected = {
            "星辰守护之围巾": "armor",
            "悲悯之心": "charm",
        }
        for item_name, equipment_type in expected.items():
            self.assertEqual(equipment_type, EQUIPMENT_STATS[item_name]["type"])

    def test_previously_scalar_equipment_has_executable_conditional_traits(self):
        expected = {
            "守护之心围巾", "幽影行者风衣", "恒心守望者胸甲",
            "灵猫之敏捷软甲", "虚空漫游者大衣", "不屈壁垒之铠",
            "瞬影奇袭之服", "星绒守护披肩", "星辰守护之围巾",
            "不朽龙心战铠", "神罚之爪·天启", "始源之喵刃·创世纪",
            "万法归一之袍", "永恒盟约之证", "真理之眼",
            "真理之眼 (全知)", "世界树的永生圣铠",
        }
        self.assertEqual(expected, set(EQUIPMENT_TACTICAL_TRAITS))
        source = (ROOT / "plugins" / "rift_exploration.py").read_text(
            encoding="utf-8"
        )
        for item_name, trait in EQUIPMENT_TACTICAL_TRAITS.items():
            with self.subTest(item=item_name):
                self.assertIn(item_name, EQUIPMENT_STATS)
                self.assertIn(str(trait["kind"]), source)

    def test_same_tier_power_value_is_not_the_main_differentiator(self):
        allowed_spans = {
            1: 5, 2: 5, 3: 8, 4: 13, 5: 10, 6: 25, 7: 0,
        }
        for tier, allowed in allowed_spans.items():
            powers = [
                int(data["power"])
                for data in EQUIPMENT_STATS.values()
                if str(data["tier"]).startswith(f"T{tier}")
            ]
            with self.subTest(tier=tier):
                self.assertLessEqual(max(powers) - min(powers), allowed)

    def test_living_eye_stages_are_not_registered_as_regular_equipment(self):
        for item_name in (
            "凝视深渊的活体眼球(幼生)",
            "凝视深渊的活体眼球(觉醒)",
            "凝视深渊的活体眼球(完全体)",
        ):
            self.assertNotIn(item_name, EQUIPMENT_STATS)

    def test_living_eye_exclusive_command_uses_the_strongest_carried_stage(self):
        find_living_eye = _living_eye_finder()
        self.assertEqual(
            "凝视深渊的活体眼球(完全体)",
            find_living_eye([
                "凝视深渊的活体眼球(幼生)",
                "凝视深渊的活体眼球(完全体)",
            ]),
        )
        self.assertEqual(
            "凝视深渊的活体眼球(觉醒)",
            find_living_eye(["凝视深渊的活体眼球(觉醒)"]),
        )
        self.assertIsNone(find_living_eye(["梦境棱镜"]))


if __name__ == "__main__":
    unittest.main()
