import ast
import asyncio
import copy
import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock


ROOT = Path(__file__).resolve().parents[1]


class Finished(Exception):
    pass


class GachaPredictionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse((ROOT / "plugins/gacha.py").read_text(encoding="utf-8"))
        cls.pool = ast.literal_eval(next(
            n.value for n in tree.body if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "GACHA_POOL" for t in n.targets)
        ))
        handler = next(
            n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
            and any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                    and isinstance(d.func.value, ast.Name)
                    and d.func.value.id == "gacha_matcher" for d in n.decorator_list)
        )
        start = next(
            i for i, n in enumerate(handler.body) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "locked_prediction" for t in n.targets)
        )
        handler.name = "settle_test_pull"
        handler.args = ast.arguments(posonlyargs=[], args=[], kwonlyargs=[],
                                     kw_defaults=[], defaults=[])
        handler.decorator_list = []
        handler.returns = None
        handler.body = handler.body[start:]
        cls.code = compile(ast.fix_missing_locations(
            ast.Module(body=[handler], type_ignores=[])
        ), "gacha_settlement", "exec")

    def run_pull(self, prize, inventory=()):
        name, kind, value, description, _, rarity = prize
        prediction = dict(name=name, type=kind, value=value,
                          description=description, rarity=rarity)
        buffs = [{"name": "四叶草护身符", "uses": 2}]
        user = dict(fish_count=10000, inventory=list(inventory),
                    gacha_prediction=prediction, active_buffs=copy.deepcopy(buffs),
                    total_gacha_pulls=20, gacha_shards=3)
        finish = AsyncMock(side_effect=Finished)
        commit = Mock()
        random = Mock()
        random.choices.side_effect = AssertionError("锁定奖励不应重新抽奖")
        ns = dict(
            user=user, user_id="test-player", bot_state={}, chant="",
            current_gacha_cost=100, daily_gacha_count=2, today_str="2026-10-18",
            recent_timestamps=[], is_discounted=False,
            bot=SimpleNamespace(get_group_member_info=AsyncMock(return_value={}),
                                send_group_msg=AsyncMock()),
            event=SimpleNamespace(group_id=10001, user_id=10002),
            matcher=SimpleNamespace(send=AsyncMock(), finish=finish),
            asyncio=SimpleNamespace(sleep=AsyncMock(), create_task=Mock()),
            datetime=datetime, random=random,
            MessageSegment=SimpleNamespace(at=lambda _: ""),
            calculate_gacha_weights=lambda *args: [p[4] for p in self.pool],
            get_gacha_state=lambda: dict(energy=0, upgrade_info={"active": False}),
            grant_achievement=AsyncMock(return_value=False),
            _handle_miracle_core_acquisition=AsyncMock(return_value=""),
            commit_gacha_operation=commit, produce_item=Mock(), consume_item=Mock(),
            GACHA_UPGRADE_ENERGY_TARGET=100, GACHA_UPGRADE_DURATION_HOURS=24,
            METAPHYSICS_CHANT="test-chant", NEW_GACHA_ITEM="猫爪在上符",
            PRIZE_TYPE_ALIASES={}, NIANNIAN_WISH_LIST={},
            prizes=[p[0] for p in self.pool], prize_types=[p[1] for p in self.pool],
            prize_values=[p[2] for p in self.pool],
            prize_descriptions=[p[3] for p in self.pool],
            prize_rarity=[p[5] for p in self.pool],
        )
        exec(self.code, ns)
        with self.assertRaises(Finished):
            asyncio.run(ns["settle_test_pull"]())
        commit.assert_called_once()
        payload = commit.call_args.args[1]
        self.assertIsNone(payload["gacha_prediction"])
        self.assertEqual(prediction, commit.call_args.kwargs["expected_prediction"])
        self.assertEqual(buffs, payload["active_buffs"])
        self.assertEqual(21, payload["total_gacha_pulls"])
        self.assertEqual(3, payload["daily_gacha_count"])
        self.assertEqual(4, payload["gacha_shards"])
        self.assertEqual(5, commit.call_args.args[2])
        self.assertEqual(1, commit.call_args.args[3]["energy"])
        return payload

    def test_every_lockable_prize_reaches_the_shared_settlement(self):
        for prize in self.pool:
            if prize[5] not in {"SR", "SSR", "UR"}:
                continue
            with self.subTest(prize=prize[0]):
                payload = self.run_pull(prize, ["转运符"])
                self.assertIn("转运符", payload["inventory"])
                if prize[1] == "currency":
                    self.assertEqual(9900 + prize[2], payload["fish_count"])
                else:
                    self.assertIn(prize[2], payload["inventory"])

    def test_duplicate_special_reward_is_converted_instead_of_duplicated(self):
        prize = next(p for p in self.pool if p[2] == "老式相机")
        payload = self.run_pull(prize, ["老式相机"])
        self.assertEqual(1, payload["inventory"].count("老式相机"))
        self.assertEqual(10150, payload["fish_count"])
