import ast
import json
import pathlib
import sqlite3
import tempfile
import unittest

from common.sqlite_store import SQLiteStore


ROOT = pathlib.Path(__file__).parents[1]


def _literal_assignment(path: pathlib.Path, name: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)
    )
    return ast.literal_eval(node.value)


class EquipmentRegressionTests(unittest.TestCase):
    def test_codex_only_lists_obtained_equipment_and_hides_errors(self):
        source = (ROOT / "plugins" / "rift_purification.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("if name not in obtained_items:", source)
        self.assertNotIn(
            'if tier in ["T5 - 天启", "T6 - 禁忌"] and name not in possessed_items:',
            source,
        )
        self.assertIn(
            "recipe['cost'] - user.get('rift_fragments', 0)",
            source,
        )
        self.assertNotIn("图鉴太厚重了，打包失败了喵", source)
        self.assertIn("for node in forward_nodes:", source)

    def test_star_guardian_scarf_and_mercy_heart_match_their_progression(self):
        equipment = _literal_assignment(
            ROOT / "plugins" / "rift_data.py", "EQUIPMENT_STATS"
        )
        recipes = _literal_assignment(
            ROOT / "plugins" / "rift_data.py", "UPGRADE_RECIPES"
        )
        rarities = _literal_assignment(
            ROOT / "plugins" / "shop.py", "MANUAL_RARITY_MAP"
        )
        scarf = equipment["星辰守护之围巾"]
        self.assertEqual("armor", scarf["type"])
        self.assertEqual(55, scarf["power"])
        self.assertEqual("T4 - 神话", scarf["tier"])
        self.assertEqual("UR", rarities["星辰守护之围巾"])
        self.assertEqual(
            equipment["不朽龙心战铠"]["power"], scarf["power"]
        )
        self.assertGreater(
            scarf["power"],
            max(
                item["power"]
                for item in equipment.values()
                if item["type"] == "armor"
                and item["tier"] == "T3 - 传说"
            ),
        )

        mercy = equipment["悲悯之心"]
        self.assertEqual("charm", mercy["type"])
        self.assertEqual(38, mercy["power"])
        self.assertEqual("T3 - 传说", mercy["tier"])
        self.assertEqual("SR", rarities["悲悯之心"])
        self.assertGreater(mercy["power"], equipment["破邪猫铃·纯光"]["power"])
        self.assertLess(mercy["power"], equipment["真理之眼"]["power"])
        self.assertEqual(
            {
                "一滴凝固的眼泪": 15,
                "梦境稳定剂": 5,
                "遗落的星辉": 10,
            },
            recipes["悲悯之心"]["materials"],
        )

    def test_both_regression_items_can_reach_their_real_equipment_slots(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "equipment.db"
            connection = sqlite3.connect(path)
            connection.execute(
                "CREATE TABLE users ("
                "id TEXT PRIMARY KEY, inventory TEXT DEFAULT '[]', "
                "fish_count INTEGER DEFAULT 0, favorability INTEGER DEFAULT 0, "
                "bank_savings TEXT DEFAULT '{}', flower_pot TEXT DEFAULT '{}', "
                "unlocked_titles TEXT DEFAULT '[]', weekly_fish_gain INTEGER DEFAULT 0, "
                "weekly_fish_loss INTEGER DEFAULT 0, extra_data TEXT DEFAULT '{}')"
            )
            connection.execute(
                "INSERT INTO users(id,inventory) VALUES (?,?)",
                (
                    "u1",
                    json.dumps(
                        ["星辰守护之围巾", "悲悯之心"],
                        ensure_ascii=False,
                    ),
                ),
            )
            connection.commit()
            connection.close()
            store = SQLiteStore(path)
            try:
                store.equip_item("u1", "星辰守护之围巾", "armor")
                store.equip_item("u1", "悲悯之心", "charm")
                equipment = store.get_attributes("u1")["nian_equipment"]
                self.assertEqual("星辰守护之围巾", equipment["armor"])
                self.assertEqual("悲悯之心", equipment["charm"])
                self.assertEqual([], store.get_inventory("u1"))
            finally:
                store.close()
