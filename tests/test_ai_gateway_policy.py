import unittest

from common.ai_gateway_policy import needs_verified_lookup, should_preload_web_search


class AiGatewayPolicyTests(unittest.TestCase):
    def test_casual_roleplay_does_not_trigger_web_search(self):
        self.assertFalse(should_preload_web_search("年年今天有没有想我"))
        self.assertFalse(should_preload_web_search("摸摸头，给你小鱼干"))

    def test_external_facts_and_current_information_can_trigger_search(self):
        self.assertTrue(should_preload_web_search("今天有什么新闻"))
        self.assertTrue(should_preload_web_search("这个网络梗是什么意思"))

    def test_game_mechanics_stay_eligible_for_verified_lookup(self):
        self.assertFalse(should_preload_web_search("世界树的嫩芽爆率是多少"))
        self.assertFalse(should_preload_web_search("这个Buff可以叠加吗"))
        self.assertTrue(needs_verified_lookup("世界树的嫩芽爆率是多少"))
        self.assertTrue(needs_verified_lookup("这个Buff可以叠加吗"))


if __name__ == "__main__":
    unittest.main()
