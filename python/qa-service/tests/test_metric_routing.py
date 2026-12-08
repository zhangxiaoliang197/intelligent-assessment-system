"""指标匹配与确认口径校验测试。

文件定位：qa-service 的单元测试，覆盖指标快速通道的入口判定。

作用：
    锁住两个关键行为：
    1. 问题未命中任何指标同义词时，匹配结果必须为空，不能再伪造“制空权指数”；
    2. 前端传入的“已确认指标”必须能在问题文本中找到同义词依据，否则不得按该口径计算。
    这两条共同防止“随便问什么都被算成制空权指数”的问题回归。
"""
import os
import sys
import unittest

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from evaluation_metric_query import _confirmed_metrics_present  # noqa: E402
from ontology_semantic import _match_metrics  # noqa: E402


def _catalog():
    """构造最小指标目录，只保留测试需要的两个指标。"""
    return [
        {
            "key": "index",
            "name": "制空权指数",
            "synonyms": ["制空权", "制空能力", "空中优势", "制空优势"],
        },
        {
            "key": "ready_rate",
            "name": "战备完好率",
            "synonyms": ["战备完好率", "完好率", "可用率"],
        },
    ]


class MatchMetricsTest(unittest.TestCase):
    """指标同义词匹配测试。"""

    def test_unrelated_question_returns_empty(self):
        """无关问题不能再返回默认指标。"""
        self.assertEqual([], _match_metrics("红蓝对抗案例库中有哪些数据", _catalog()))

    def test_empty_question_returns_empty(self):
        self.assertEqual([], _match_metrics("", _catalog()))

    def test_metric_question_matches(self):
        """命中制空权时应返回对应指标与命中词。"""
        result = _match_metrics("分析红蓝双方制空权优势对比", _catalog())
        self.assertTrue(result)
        self.assertEqual("index", result[0]["key"])
        self.assertEqual("制空权", result[0]["matchedTerm"])

    def test_multiple_metrics(self):
        """一个问题命中多个指标时都应返回。"""
        keys = [item["key"] for item in _match_metrics("比较制空权和战备完好率", _catalog())]
        self.assertIn("index", keys)
        self.assertIn("ready_rate", keys)


class ConfirmedMetricsTest(unittest.TestCase):
    """已确认口径的文本依据校验测试。"""

    def setUp(self):
        self.catalog_by_key = {item["key"]: item for item in _catalog()}

    def test_unrelated_confirmed_key_is_dropped(self):
        """问题完全无关时，即使前端传了 index 也不能按该口径计算。"""
        result = _confirmed_metrics_present(
            "红蓝对抗案例库中有哪些数据", ["index"], self.catalog_by_key)
        self.assertEqual([], result)

    def test_related_confirmed_key_is_kept(self):
        """问题确有同义词时保留已确认指标。"""
        result = _confirmed_metrics_present(
            "红蓝双方制空权优势对比", ["index"], self.catalog_by_key)
        self.assertEqual(["index"], [item["key"] for item in result])

    def test_unknown_key_is_ignored(self):
        """未登记的指标 key 直接忽略。"""
        result = _confirmed_metrics_present(
            "红方制空权如何", ["not_exists"], self.catalog_by_key)
        self.assertEqual([], result)

    def test_whitespace_is_ignored(self):
        """问题中夹杂空格时仍应命中。"""
        result = _confirmed_metrics_present(
            "制 空 权 对 比", ["index"], self.catalog_by_key)
        self.assertEqual(["index"], [item["key"] for item in result])

    def test_empty_metric_keys(self):
        """没有确认指标时不产生任何结果。"""
        self.assertEqual([], _confirmed_metrics_present("制空权如何", [], self.catalog_by_key))


if __name__ == "__main__":
    unittest.main()
