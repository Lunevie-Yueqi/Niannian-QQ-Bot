import unittest
from pathlib import Path

from common.player_data_policy import preserve_and_extend_titles


ROOT = Path(__file__).resolve().parents[1]


class PlayerReadPolicyTests(unittest.TestCase):
    def test_reconstruction_never_revokes_event_titles(self):
        result = preserve_and_extend_titles(
            ["世界Boss终结者", "活动限定", "当前佩戴"],
            ["见习投喂官", "当前佩戴"],
        )
        self.assertEqual(
            ["世界Boss终结者", "活动限定", "当前佩戴", "见习投喂官"],
            result,
        )

    def test_player_read_path_contains_no_historical_asset_cleaner(self):
        source = (ROOT / "common" / "data_manager.py").read_text(encoding="utf-8")
        reader = source[source.index("def get_or_create_user"):source.index("def record_command_usage")]
        forbidden = (
            "ITEM_RENAMING_MAP[item]",
            "shard_count_in_inventory",
            "fish_count_in_inventory",
            "OBSOLETE_FAVOR_ACHIEVEMENTS",
            "deleted_keys",
        )
        for marker in forbidden:
            with self.subTest(marker=marker):
                self.assertNotIn(marker, reader)

    def test_legacy_asset_audit_cannot_mutate_players(self):
        source = (ROOT / "plugins" / "bank_system.py").read_text(encoding="utf-8")
        self.assertNotIn("periodic_asset_audit", source)
        self.assertNotIn("SANCTION_THRESHOLD", source)


if __name__ == "__main__":
    unittest.main()
