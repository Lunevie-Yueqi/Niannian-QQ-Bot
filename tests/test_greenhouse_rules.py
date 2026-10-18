import ast
import datetime
import unittest
from pathlib import Path

from common.greenhouse_rules import (
    COMMISSION_POOL,
    CREATURES_DATA,
    EVENTS,
    INVITATION_RECIPES,
    SOURCE_RULES,
    add_creature,
    advance_source,
    apply_shiny_light,
    care_mood_gain,
    daily_greenhouse_settlement,
    eligible_shiny_light_creatures,
    habitat_capacity,
    normalize_greenhouse,
    pending_shiny_lights,
    resolve_creature,
    store_shiny_light,
    weekly_commission_choices,
)


INITIAL_COSTS = {
    "林地": {"materials": {"水草": 50, "普通的野果": 20}},
    "溪流": {"materials": {"冰凉的鹅卵石": 30, "一小撮奇怪的沙子": 50}},
    "星尘花园": {"materials": {"星光凝露": 5, "活化岩石": 5}},
}


class FixedRandom:
    def __init__(self, values):
        self.values = iter(values)

    def random(self):
        return next(self.values)

    @staticmethod
    def choice(values):
        return values[0]


class GreenhouseRuleTests(unittest.TestCase):
    def test_initial_build_costs_and_legacy_outputs_are_unchanged(self):
        source = (
            Path(__file__).resolve().parents[1] / "plugins" / "dream_greenhouse.py"
        ).read_text(encoding="utf-8")
        module = ast.parse(source)
        assignment = next(
            node for node in module.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "ECOSYSTEMS_DATA"
                for target in node.targets
            )
        )
        ecosystems = ast.literal_eval(assignment.value)
        self.assertEqual({
            "林地": {
                "fish": 2_000,
                "materials": {"水草": 50, "普通的野果": 20},
            },
            "溪流": {
                "fish": 2_500,
                "materials": {"冰凉的鹅卵石": 30, "一小撮奇怪的沙子": 50},
            },
            "星尘花园": {
                "fish": 10_000,
                "materials": {
                    "星光凝露": 5,
                    "活化岩石": 5,
                    "遗落的星辉": 25,
                    "月光珍珠": 10,
                    "星之凝胶": 20,
                    "一缕月光": 1,
                    "奇怪的矿石": 10,
                },
            },
        }, {name: data["cost"] for name, data in ecosystems.items()})
        self.assertEqual(
            {"rare": ("星光凝露", 0.30), "common": ("奇怪的矿石", 0.70)},
            CREATURES_DATA["月光蝌蚪"]["outputs"],
        )
        self.assertEqual(
            {"rare": ("活化岩石", 0.20), "common": ("一小撮奇怪的沙子", 0.80)},
            CREATURES_DATA["覆苔石龟"]["outputs"],
        )
        self.assertEqual(
            {"rare": ("幻梦之丝", 0.80), "common": ("星光凝露", 0.20)},
            CREATURES_DATA["噬梦灵蝶"]["outputs"],
        )

    def test_six_invitation_costs_and_cross_system_sources_are_exact(self):
        self.assertEqual({
            "提灯孢鹿": {"光之麦粒": 10, "新鲜的蘑菇": 10, "生长化肥": 3},
            "纸箱穴獾": {
                "一个完好的快递箱": 6,
                "一缕普通的红色毛线": 6,
                "破损的零件": 15,
                "机械齿轮": 8,
            },
            "星壳水獭": {"新鲜的鱼肉": 20, "鲜美的蟹腿肉": 10, "水草": 20},
            "雾鳃幼龙": {"星之凝胶": 5, "奇怪的矿石": 10, "暗影晶体": 15},
            "拾梦狐": {"纯净的记忆碎片": 4, "安抚的熏香": 2, "破碎的梦境碎片": 12},
            "钟摆星鸟": {"机械齿轮": 15, "奇怪的矿石": 12, "遗落的星辉": 5},
        }, INVITATION_RECIPES)
        self.assertEqual({
            "farm_weekly": ("提灯孢鹿", 0.35, 3),
            "home_daily": ("纸箱穴獾", 0.12, 8),
            "stream_donation": ("星壳水獭", 0.30, 4),
            "rift_purification": ("雾鳃幼龙", 0.08, 12),
            "memory_work": ("拾梦狐", 0.25, 4),
            "home_astrology": ("钟摆星鸟", 0.25, 4),
        }, {
            source: (rule["species"], rule["chance"], rule["pity"])
            for source, rule in SOURCE_RULES.items()
        })

    def test_legacy_creatures_receive_stable_unique_ids(self):
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["溪流"],
            "creatures": [
                {"name": "月光蝌蚪", "mood": 80, "ecosystem": "溪流"},
                {"name": "月光蝌蚪", "mood": 90, "ecosystem": "溪流"},
            ],
        })
        self.assertEqual([1, 2], [c["id"] for c in greenhouse["creatures"]])
        self.assertEqual(2, habitat_capacity(greenhouse, "溪流"))
        creature, matches = resolve_creature(greenhouse, "月光蝌蚪")
        self.assertIsNone(creature)
        self.assertEqual(2, len(matches))
        creature, _ = resolve_creature(greenhouse, "#02")
        self.assertEqual(2, creature["id"])

    def test_unplaced_creature_produces_nothing_and_level_one_caps_two(self):
        today = datetime.date(2026, 8, 1)
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["溪流"],
            "creatures": [
                {"name": "月光蝌蚪", "mood": 80, "ecosystem": "溪流", "birth_date": str(today)},
                {"name": "月光蝌蚪", "mood": 80, "ecosystem": "溪流", "birth_date": str(today)},
                {"name": "月光蝌蚪", "mood": 80, "ecosystem": None, "birth_date": str(today)},
            ],
        })
        settled, summary = daily_greenhouse_settlement(
            greenhouse,
            weather="微风",
            today=today,
            rng=FixedRandom([0.99, 0.99]),
        )
        self.assertEqual(2, sum(summary["outputs"].values()))
        self.assertEqual(2, len(settled["harvest_bin"]))
        self.assertEqual(80, settled["creatures"][2]["mood"])

    def test_sunny_dawn_effect_and_special_star_care_bonus(self):
        today = datetime.date(2026, 8, 1)
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["星尘花园"],
            "creatures": [{
                "name": "噬梦灵蝶",
                "mood": 60,
                "ecosystem": "星尘花园",
                "birth_date": str(today),
                "variation": {"name": "暮环星翼", "appearance": "x"},
            }],
        })
        settled, _ = daily_greenhouse_settlement(
            greenhouse,
            weather="晴朗",
            today=today,
            rng=FixedRandom([0.99]),
        )
        self.assertEqual(66, settled["creatures"][0]["mood"])
        self.assertEqual(27, care_mood_gain(settled["creatures"][0], 25, favorite=True))

    def test_curtain_clears_only_negative_weather_in_selected_habitat(self):
        today = datetime.date(2026, 8, 2)
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["星尘花园"],
            "creatures": [{
                "name": "噬梦灵蝶",
                "mood": 60,
                "ecosystem": "星尘花园",
                "birth_date": str(today),
            }],
        })
        exposed, _ = daily_greenhouse_settlement(
            greenhouse, weather="暴雨", today=today, rng=FixedRandom([0.99])
        )
        protected, _ = daily_greenhouse_settlement(
            greenhouse, weather="暴雨", today=today, rng=FixedRandom([0.99]),
            protected_habitat="星尘花园",
        )
        # 原有每日 -10 心情仍照常结算；防潮整备只抵消重雨与灵蝶
        # 叠加后的负面，不替生物免除原有日常消耗。
        self.assertEqual(42, exposed["creatures"][0]["mood"])
        self.assertEqual(50, protected["creatures"][0]["mood"])

    def test_shiny_ball_light_is_saved_and_applies_existing_variation_once(self):
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["林地"],
            "creatures": [{
                "name": "纸箱穴獾", "mood": 80, "ecosystem": "林地",
            }],
        })
        creature = greenhouse["creatures"][0]
        self.assertEqual(1, store_shiny_light(greenhouse))
        self.assertEqual(1, pending_shiny_lights(greenhouse))
        self.assertEqual([creature], eligible_shiny_light_creatures(greenhouse))

        variation = apply_shiny_light(
            greenhouse, creature, consume_pending=True
        )
        self.assertEqual("月纸花纹", variation["name"])
        self.assertEqual(0, pending_shiny_lights(greenhouse))
        self.assertEqual([], eligible_shiny_light_creatures(greenhouse))
        self.assertEqual(27, care_mood_gain(creature, 25, favorite=True))

    def test_existing_variation_does_not_consume_saved_shiny_light(self):
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["林地"],
            "pending_shiny_lights": 1,
            "creatures": [{
                "name": "纸箱穴獾",
                "mood": 80,
                "ecosystem": "林地",
                "variation": {"name": "月纸花纹", "appearance": "x"},
            }],
        })
        with self.assertRaisesRegex(ValueError, "already has"):
            apply_shiny_light(
                greenhouse, greenhouse["creatures"][0], consume_pending=True
            )
        self.assertEqual(1, pending_shiny_lights(greenhouse))

    def test_direct_shiny_ball_application_leaves_saved_light_unchanged(self):
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["溪流"],
            "pending_shiny_lights": 2,
            "creatures": [{
                "name": "月光蝌蚪", "mood": 80, "ecosystem": "溪流",
            }],
        })
        apply_shiny_light(
            greenhouse, greenhouse["creatures"][0], consume_pending=False
        )
        self.assertEqual(2, pending_shiny_lights(greenhouse))
        self.assertEqual("银潮尾", greenhouse["creatures"][0]["variation"]["name"])

    def test_successful_breeding_has_independent_five_percent_star_change(self):
        today = datetime.date(2026, 8, 1)
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["溪流"],
            "ecosystem_levels": {"溪流": 2},
            "creatures": [
                {"name": "月光蝌蚪", "mood": 100, "ecosystem": "溪流", "birth_date": "2026-07-01"},
                {"name": "月光蝌蚪", "mood": 100, "ecosystem": "溪流", "birth_date": "2026-07-01"},
            ],
        })
        settled, summary = daily_greenhouse_settlement(
            greenhouse,
            weather="微风",
            today=today,
            rng=FixedRandom([0.99, 0.99, 0.05, 0.04]),
        )
        self.assertEqual(1, len(summary["births"]))
        baby = summary["births"][0]
        self.assertEqual("银潮尾", baby["variation"]["name"])
        self.assertIsNone(baby["ecosystem"])
        self.assertEqual(str(today), settled["creatures"][0]["last_breed_date"])

    def test_full_habitat_preserves_source_pity(self):
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["林地"],
            "source_progress": {"farm_weekly": {"count": 2}},
            "creatures": [
                {"name": "覆苔石龟", "mood": 80, "ecosystem": "林地"},
                {"name": "覆苔石龟", "mood": 80, "ecosystem": "林地"},
            ],
        })
        result = advance_source(
            greenhouse,
            "farm_weekly",
            event_key="week-1",
            rng=FixedRandom([0.0]),
        )
        self.assertEqual("no_room", result["status"])
        self.assertEqual(2, greenhouse["source_progress"]["farm_weekly"]["count"])
        greenhouse["creatures"][1]["ecosystem"] = None
        result = advance_source(
            greenhouse,
            "farm_weekly",
            event_key="week-2",
            rng=FixedRandom([0.99]),
        )
        self.assertEqual("encounter", result["status"])
        self.assertIn("提灯孢鹿", greenhouse["pending_invitations"])

    def test_commission_registry_and_bundles_are_exact(self):
        self.assertEqual(100, len(COMMISSION_POOL))
        self.assertEqual(100, len({name for name, _ in COMMISSION_POOL}))
        self.assertEqual(12, len(EVENTS))
        greenhouse = normalize_greenhouse({
            "unlocked": True,
            "ecosystems": ["林地", "溪流", "星尘花园"],
            "ecosystem_levels": {"林地": 3, "溪流": 3, "星尘花园": 3},
        })
        weekly = weekly_commission_choices(
            "u1", greenhouse, initial_costs=INITIAL_COSTS, day="2026-08-01"
        )
        self.assertEqual(3, len(weekly["choices"]))
        for choice in weekly["choices"]:
            self.assertEqual(3, len(choice["requirements"]))
            self.assertEqual(20, choice["points"])
            quantities = sorted(choice["requirements"].values())
            self.assertEqual([1, 1, 9], quantities)

    def test_personalities_are_distributed_before_repeating(self):
        greenhouse = normalize_greenhouse({"unlocked": True, "ecosystems": ["林地"]})
        creatures = [
            add_creature(greenhouse, "提灯孢鹿", source="test")
            for _ in range(3)
        ]
        self.assertEqual(3, len({c["personality"] for c in creatures}))

    def test_greenhouse_forward_fallback_sends_each_node_separately(self):
        source = (
            Path(__file__).resolve().parents[1] / "plugins" / "dream_greenhouse.py"
        ).read_text(encoding="utf-8")
        self.assertIn("for item in nodes:", source)
        self.assertIn('await bot.send(event, item["data"]["content"])', source)
        self.assertNotIn(
            '"\\n\\n".join(item["data"]["content"] for item in nodes)',
            source,
        )


if __name__ == "__main__":
    unittest.main()
