import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class StoryConsistencyTests(unittest.TestCase):
    def test_genesis_claim_is_exposed_as_tampered_not_objective_truth(self):
        text = (ROOT / "plugins" / "rift_data.py").read_text(encoding="utf-8")
        self.assertIn("自称", text)
        self.assertIn("source_order", text)
        self.assertIn("在创世纪被登记以前，观测对象已经", text)
        self.assertIn("这证明创世纪绝非最初个体", text)
        self.assertIn("Nyan-03-Alpha", text)
        self.assertIn("源文件 Alpha 已被覆写为 创世纪", text)
        self.assertIn("如果不是第一，就会被遗忘", text)
        self.assertIn("Nyan-01", text)
        self.assertNotIn("她是所有“Nyan系列”的原型机", text)
        self.assertNotIn("符合其“原型机”的设定", text)
        self.assertNotIn("原型机的攻击", text)
        self.assertNotIn("写着“Nyan-01”的核心掉了出来", text)
        self.assertIn("Nyan-01 索引指向的储存位是空的", text)

    def test_genesis_reveal_is_consistent_in_achievement_and_ai_memory(self):
        achievements = (ROOT / "plugins" / "achievements.py").read_text(encoding="utf-8")
        main = (ROOT / "qq_bot_main.py").read_text(encoding="utf-8")

        self.assertIn("创世纪倒下后，满地伪造的档案", achievements)
        self.assertIn("谁先醒来、谁写过什么", achievements)
        self.assertNotIn("Alpha原型机", achievements)
        self.assertIn("盗用了年年的 Nyan-03 编号", main)
        self.assertIn("害怕自己不是第一位就无人记得", main)
        self.assertIn("Nyan-01 的档案只剩空索引", main)
        self.assertIn('or "溯源的羁绊" in unlocked_achievements', main)

    def test_unsent_aris_letter_is_a_persistent_adventure_clue(self):
        text = (ROOT / "plugins" / "adventure.py").read_text(encoding="utf-8")
        self.assertIn("Aris未寄出的信", text)
        self.assertIn("发送状态：未发送", text)
        self.assertIn("inventory.append(letter_item)", text)


if __name__ == "__main__":
    unittest.main()
