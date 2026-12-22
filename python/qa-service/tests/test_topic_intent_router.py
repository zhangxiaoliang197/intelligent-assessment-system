"""专题定制意图路由单元测试。

文件定位：qa-service 测试文件，覆盖 topic_intent_router 的路由规划解析与校验。
作用：验证候选能力、合法计划解析、没有上一板块时禁止修订、非法输出抛出规划错误。
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_intent_router as router_mod  # noqa: E402
from agents.router_core import RouterPlanningError  # noqa: E402


class TopicIntentRouterTest(unittest.TestCase):
    def test_candidates_depend_on_context(self):
        names = {c.name for c in router_mod.build_topic_candidates(True, False)}
        self.assertIn("topic_sql_query", names)
        self.assertNotIn("topic_metric_query", names)
        self.assertNotIn("topic_block_revise", names)
        with_prev = {c.name for c in router_mod.build_topic_candidates(True, True)}
        self.assertIn("topic_block_revise", with_prev)
        no_db = {c.name for c in router_mod.build_topic_candidates(False, False)}
        self.assertNotIn("topic_sql_query", no_db)
        self.assertNotIn("topic_metric_query", no_db)
        self.assertIn("topic_clarify", no_db)

    def test_route_returns_followup_intent(self):
        payload = {
            "intent": "followup_block", "tool": "topic_block_revise",
            "side": "blue", "dimension": "base", "templateHint": None,
            "topN": None, "order": None, "blockId": "blk_1",
            "normalizedQuestion": "蓝方各基地战备完好率",
            "displayTitle": "蓝方各基地战备完好率",
            "reason": "沿用上一板块", "confidence": 0.9,
        }
        fake_llm = lambda system, user: json.dumps(payload, ensure_ascii=False)
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
            intent = router_mod.route_topic_intent(
                "那蓝方呢", database_id="db_1", database_name="库",
                previous_block={"id": "blk_1", "title": "红方各基地战备完好率"},
                previous_question="红方各基地战备完好率",
            )
        self.assertEqual(intent.intent_type, "followup_block")
        self.assertEqual(intent.tool, "topic_block_revise")
        self.assertEqual(intent.side, "blue")
        self.assertEqual(intent.normalized_question, "蓝方各基地战备完好率")
        self.assertEqual(intent.display_title, "蓝方各基地战备完好率")
        self.assertEqual(intent.block_id, "blk_1")
        self.assertEqual(intent.to_dict()["displayTitle"], "蓝方各基地战备完好率")

    def test_route_accepts_radar_template_hint(self):
        """路由 templateHint=radar 被接受并透传，供雷达图板块生成使用。"""
        payload = {
            "intent": "new_block", "tool": "topic_sql_query",
            "templateHint": "radar",
            "normalizedQuestion": "用雷达图对比红蓝双方能力",
            "displayTitle": "红蓝双方能力雷达对比",
            "reason": "用户点名雷达图", "confidence": 0.9,
        }
        fake_llm = lambda system, user: json.dumps(payload, ensure_ascii=False)
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
            intent = router_mod.route_topic_intent(
                "用雷达图对比红蓝双方能力", database_id="db_1", database_name="库",
            )
        self.assertEqual("radar", intent.template_hint)

    def test_route_accepts_summary_template_hint(self):
        """路由 templateHint=summary 被接受并透传，供文字总结板块生成使用。"""
        payload = {
            "intent": "new_block", "tool": "topic_sql_query",
            "templateHint": "summary",
            "normalizedQuestion": "用文字总结红蓝双方制空权对比",
            "displayTitle": "红蓝双方制空权对比文字总结",
            "reason": "用户要求用文字方式展示指标结果", "confidence": 0.9,
        }
        fake_llm = lambda system, user: json.dumps(payload, ensure_ascii=False)
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
            intent = router_mod.route_topic_intent(
                "用文字总结红蓝双方制空权对比", database_id="db_1", database_name="库",
            )
        self.assertEqual("summary", intent.template_hint)
        # 路由给出的标题同样剔除可视化形式词
        self.assertEqual("红蓝双方制空权对比", intent.display_title)

    def test_route_parses_expandable_and_hint(self):
        """用户明确要求展开时透传 expandable 与 expandHint，未要求时默认 false。"""
        payload = {
            "intent": "new_block", "tool": "topic_sql_query",
            "expandable": True, "expandHint": "体系子类",
            "normalizedQuestion": "两类体系毁伤任务完成度横向柱形图，支持展开子类",
            "displayTitle": "两类体系毁伤任务完成度",
            "reason": "用户要求展开子类", "confidence": 0.9,
        }
        fake_llm = lambda system, user: json.dumps(payload, ensure_ascii=False)
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
            intent = router_mod.route_topic_intent(
                "两类体系毁伤任务完成度横向柱形图，支持展开子类", database_id="db_1", database_name="库",
            )
        self.assertTrue(intent.expandable)
        self.assertEqual(intent.expand_hint, "体系子类")
        self.assertTrue(intent.to_dict()["expandable"])
        self.assertEqual(intent.to_dict()["expandHint"], "体系子类")
        default_payload = {
            "intent": "new_block", "tool": "topic_sql_query",
            "normalizedQuestion": "两类体系毁伤任务完成度",
            "displayTitle": "两类体系毁伤任务完成度",
            "reason": "普通查询", "confidence": 0.9,
        }
        fake_llm2 = lambda system, user: json.dumps(default_payload, ensure_ascii=False)
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm2):
            intent2 = router_mod.route_topic_intent(
                "两类体系毁伤任务完成度", database_id="db_1", database_name="库",
            )
        self.assertFalse(intent2.expandable)

    def test_route_accepts_bar_h_template_hint(self):
        """路由 templateHint=bar_h 被接受并透传，供横向柱状图板块生成使用。"""
        payload = {
            "intent": "new_block", "tool": "topic_sql_query",
            "templateHint": "bar_h",
            "normalizedQuestion": "用横向柱状图展示红方各基地战备完好率",
            "displayTitle": "红方各基地战备完好率横向柱状图",
            "reason": "用户要求横向柱状图", "confidence": 0.9,
        }
        fake_llm = lambda system, user: json.dumps(payload, ensure_ascii=False)
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
            intent = router_mod.route_topic_intent(
                "用横向柱状图展示红方各基地战备完好率", database_id="db_1", database_name="库",
            )
        self.assertEqual("bar_h", intent.template_hint)
        self.assertEqual("红方各基地战备完好率", intent.display_title)

    def test_revise_block_id_normalized_to_previous_block(self):
        payload = {
            "intent": "followup_block", "tool": "topic_block_revise",
            "blockId": "blk_fake",
            "normalizedQuestion": "红方各基地任务完成率",
            "displayTitle": "红方各基地任务完成率",
            "reason": "修改指标", "confidence": 0.9,
        }
        fake_llm = lambda system, user: json.dumps(payload, ensure_ascii=False)
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
            intent = router_mod.route_topic_intent(
                "改成任务完成率", database_id="db_1", database_name="库",
                previous_block={"id": "blk_real", "title": "红方各基地战备完好率"},
                previous_question="红方各基地战备完好率",
            )
        self.assertEqual(intent.intent_type, "followup_block")
        self.assertEqual(intent.tool, "topic_block_revise")
        self.assertEqual(intent.block_id, "blk_real")

    def test_revise_without_previous_block_repaired_or_raises(self):
        bad = json.dumps({"tool": "topic_block_revise", "intent": "followup_block"})
        calls = {"n": 0}

        def fake_llm(system, user):
            calls["n"] += 1
            return bad

        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
            with self.assertRaises(RouterPlanningError):
                router_mod.route_topic_intent(
                    "换成饼图", database_id="db_1", previous_block=None,
                )
        self.assertEqual(calls["n"], 2)

    def test_invalid_json_raises_after_repair(self):
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=lambda s, u: "不是JSON"):
            with self.assertRaises(RouterPlanningError):
                router_mod.route_topic_intent("随便问", database_id="db_1")

    def test_direct_answer_reply_parsed(self):
        payload = {
            "intent": "direct_answer", "tool": "topic_direct_answer",
            "reason": "寒暄问候", "reply": "你好！我是专题定制助手，请告诉我你想展示什么数据。",
            "confidence": 0.95,
        }
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=lambda s, u: json.dumps(payload, ensure_ascii=False)):
            intent = router_mod.route_topic_intent("你好")
        self.assertEqual(intent.intent_type, "direct_answer")
        self.assertEqual(intent.reply, "你好！我是专题定制助手，请告诉我你想展示什么数据。")
        self.assertEqual(intent.to_dict()["reply"], intent.reply)

    def test_long_reply_not_truncated_at_200_chars(self):
        long_reply = "可直接查的指标包括：" + "、".join(f"指标{i}" for i in range(1, 80)) + "等。"
        self.assertGreater(len(long_reply), 200)
        payload = {
            "intent": "direct_answer", "tool": "topic_direct_answer",
            "reason": "能力说明", "reply": long_reply, "confidence": 0.9,
        }
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=lambda s, u: json.dumps(payload, ensure_ascii=False)):
            intent = router_mod.route_topic_intent("你能做什么")
        self.assertEqual(intent.reply, long_reply)

    def test_rule_evidence_injected_into_user_message(self):
        captured = {}
        payload = {"tool": "topic_sql_query", "intent": "new_block", "confidence": 0.8}

        def fake_llm(system, user):
            captured["system"] = system
            captured["user"] = user
            return json.dumps(payload, ensure_ascii=False)

        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
            router_mod.route_topic_intent(
                "前 5 名按基地分组",
                database_id="db_1",
                rule_evidence={"topN": 5, "order": "desc"},
            )
        self.assertIn("【规则辅助线索（仅供参考，非最终决策）】", captured["user"])
        self.assertIn("topN", captured["user"])
        self.assertIn("规则辅助线索只是参考", captured["system"])
        self.assertNotIn("topic_metric_query", captured["system"])

    # ── 会话卡片目录与按编号选卡 ──

    def _cards(self):
        return [
            {
                "no": 1, "blockId": "blk_1", "title": "各体系毁伤任务完成度",
                "type": "bar", "template": "bar", "dimension": "base",
                "metric": "", "question": "各体系毁伤任务完成度",
            },
            {
                "no": 2, "blockId": "blk_2", "title": "各区域毁伤任务完成度",
                "type": "bar", "template": "bar", "dimension": "base",
                "metric": "", "question": "各区域毁伤任务完成度",
            },
            {
                "no": 3, "blockId": "blk_3", "title": "各部队毁伤任务完成度",
                "type": "bar", "template": "bar", "dimension": "base",
                "metric": "", "question": "各部队毁伤任务完成度",
            },
        ]

    def test_cards_catalog_injected_and_block_no_selects_card(self):
        cards = self._cards()
        captured = {}
        payload = {
            "intent": "followup_block", "tool": "topic_block_revise",
            "blockNo": 1, "blockId": "blk_3",
            "normalizedQuestion": "各体系毁伤任务完成度，横坐标使用中文",
            "displayTitle": "各体系毁伤任务完成度",
            "reason": "用户指认第一个图", "confidence": 0.9,
        }

        def fake_llm(system, user):
            captured["system"] = system
            captured["user"] = user
            return json.dumps(payload, ensure_ascii=False)

        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
            intent = router_mod.route_topic_intent(
                "第一个图横坐标使用中文", database_id="db_1", database_name="库",
                previous_block={"id": "blk_3", "title": "各部队毁伤任务完成度"},
                cards=cards,
            )
        self.assertIn("【本会话已有卡片（按编号）】", captured["user"])
        self.assertIn("blk_1", captured["user"])
        self.assertIn("blockNo", captured["system"])
        # blockNo=1 优先于模型给出的其它 blockId
        self.assertEqual(intent.tool, "topic_block_revise")
        self.assertEqual(intent.block_id, "blk_1")
        self.assertEqual(intent.block_no, 1)
        self.assertEqual(intent.to_dict()["blockNo"], 1)

    def test_router_block_id_matched_in_catalog(self):
        cards = self._cards()
        payload = {
            "intent": "followup_block", "tool": "topic_block_revise",
            "blockId": "blk_2", "normalizedQuestion": "各区域毁伤任务完成度饼图",
            "displayTitle": "各区域毁伤任务完成度", "reason": "按标题匹配", "confidence": 0.85,
        }
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call",
                             return_value=lambda s, u: json.dumps(payload, ensure_ascii=False)):
            intent = router_mod.route_topic_intent(
                "把各区域那张图换成饼图", database_id="db_1", database_name="库",
                previous_block={"id": "blk_3", "title": "各部队毁伤任务完成度"},
                cards=cards,
            )
        self.assertEqual(intent.block_id, "blk_2")
        self.assertEqual(intent.block_no, 2)

    def test_router_invalid_block_id_or_no_falls_back_to_previous(self):
        cards = self._cards()
        previous = {"id": "blk_3", "title": "各部队毁伤任务完成度"}
        bad_id = {
            "intent": "followup_block", "tool": "topic_block_revise",
            "blockId": "blk_fake", "normalizedQuestion": "各部队毁伤任务完成度饼图",
            "displayTitle": "各部队毁伤任务完成度", "reason": "修改", "confidence": 0.8,
        }
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call",
                             return_value=lambda s, u: json.dumps(bad_id, ensure_ascii=False)):
            intent = router_mod.route_topic_intent(
                "换成饼图", database_id="db_1", previous_block=previous, cards=cards,
            )
        self.assertEqual(intent.block_id, "blk_3")
        self.assertEqual(intent.block_no, 3)

        bad_no = {
            "intent": "followup_block", "tool": "topic_block_revise",
            "blockNo": 9, "blockId": "blk_fake", "normalizedQuestion": "各部队毁伤任务完成度饼图",
            "displayTitle": "各部队毁伤任务完成度", "reason": "修改", "confidence": 0.8,
        }
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call",
                             return_value=lambda s, u: json.dumps(bad_no, ensure_ascii=False)):
            intent = router_mod.route_topic_intent(
                "第9个图换成饼图", database_id="db_1", previous_block=previous, cards=cards,
            )
        self.assertEqual(intent.block_id, "blk_3")
        self.assertEqual(intent.block_no, 3)

    def test_candidates_support_cards_without_previous_block(self):
        cards = self._cards()
        names = {c.name for c in router_mod.build_topic_candidates(True, False, True)}
        self.assertIn("topic_block_revise", names)
        payload = {
            "intent": "followup_block", "tool": "topic_block_revise",
            "blockNo": 1, "normalizedQuestion": "各体系毁伤任务完成度横坐标使用中文",
            "displayTitle": "各体系毁伤任务完成度", "reason": "按编号选择", "confidence": 0.9,
        }
        with patch.object(router_mod, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(router_mod, "_make_llm_call",
                             return_value=lambda s, u: json.dumps(payload, ensure_ascii=False)):
            intent = router_mod.route_topic_intent(
                "第一个图横坐标使用中文", database_id="db_1", cards=cards,
            )
        self.assertEqual(intent.block_id, "blk_1")
        self.assertEqual(intent.block_no, 1)


if __name__ == "__main__":
    unittest.main()
