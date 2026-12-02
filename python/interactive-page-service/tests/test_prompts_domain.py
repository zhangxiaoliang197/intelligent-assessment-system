"""第 6 批（P16）：提示词去军事化与领域简报注入测试。

定位：保证换库后页面叙事跟随数据领域，军事库仍保留运行时能力说明。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import prompts

CATALOG = "1. 数据集ID: ds1｜名称: 订单明细"
BRIEF = prompts.domain_profile.format_for_prompt({
    "line": "本数据源共 1 个可用数据集：订单明细",
    "capabilities": ["坐标", "时间"],
    "datasets": ["订单明细（坐标、时间）"],
})


class PromptNeutralityTest(unittest.TestCase):
    """提示词不得强制军事叙事（P16）。"""

    def test_planner_prompt_has_no_mandatory_military_narrative(self):
        for word in ("军用", "敌我", "态势研判", "目标/威胁"):
            self.assertNotIn(word, prompts.PLANNER_SYSTEM_SUFFIX)

    def test_page_prompt_has_no_military_cockpit(self):
        self.assertNotIn("军用态势大屏", prompts.PAGE_SYSTEM_HEADER)
        self.assertNotIn("敌我", prompts.PAGE_SYSTEM_HEADER)

    def test_runtime_capability_note_is_kept(self):
        # 军事库零回归：红蓝自动配色属于运行时能力说明，必须保留
        self.assertIn("归属/阵营颜色自动映射", prompts.PAGE_SYSTEM_HEADER)


class DomainBriefInjectionTest(unittest.TestCase):
    """领域简报注入：有简报才追加，无简报时消息与改造前一致。"""

    def test_plan_messages_include_brief(self):
        messages = prompts.build_plan_messages("订单趋势", CATALOG, domain_brief=BRIEF)
        self.assertIn("【数据领域简报】", messages[0]["content"])
        self.assertIn("订单明细", messages[0]["content"])

    def test_plan_messages_unchanged_without_brief(self):
        messages = prompts.build_plan_messages("订单趋势", CATALOG)
        self.assertEqual(prompts.PLANNER_SYSTEM_SUFFIX + CATALOG, messages[0]["content"])

    def test_page_messages_read_brief_from_bundle(self):
        plan = {"title": "订单页", "sections": []}
        bundle = {"question": "订单趋势", "datasets": [], "domainProfile": {
            "line": "本数据源共 1 个可用数据集：订单明细",
            "capabilities": ["时间"],
            "datasets": ["订单明细（时间）"],
        }}
        messages = prompts.build_page_messages("订单趋势", plan, bundle, 5)
        self.assertIn("【数据领域简报】", messages[0]["content"])

    def test_page_messages_unchanged_without_domain_profile(self):
        plan = {"title": "订单页", "sections": []}
        messages = prompts.build_page_messages("订单趋势", plan, {"datasets": []}, 5)
        self.assertEqual(prompts.PAGE_SYSTEM_HEADER, messages[0]["content"])


if __name__ == "__main__":
    unittest.main()
