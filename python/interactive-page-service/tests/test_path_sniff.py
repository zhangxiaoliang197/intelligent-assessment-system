"""轨迹几何列嗅探测试。

定位：锁定 WKT / GeoJSON / JSON 点数组的结构识别与"歧义即放弃"的保守边界。
作用：换库后轨迹列命名/键名任意变化时，行为可预测、可回归。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import path_sniff

WKT = "LINESTRING(120 30, 121 31, 122 32)"
GEOJSON = '{"type":"Feature","geometry":{"type":"LineString","coordinates":[[120,30],[121,31]]}}'
JSON_ARRAY = '[{"Longitude":120,"Latitude":30},{"Longitude":121,"Latitude":31}]'
JSON_WRAPPED = '{"Waypoints":[{"lng":120,"lat":30},{"lng":121,"lat":31}]}'


class ClassifyTest(unittest.TestCase):

    def test_wkt(self):
        self.assertEqual(("wkt", {}), path_sniff.classify_path_value(WKT))
        self.assertEqual("wkt", path_sniff.classify_path_value(WKT.lower())[0])

    def test_geojson(self):
        self.assertEqual(("geojson", {}), path_sniff.classify_path_value(GEOJSON))

    def test_json_array_keys_case_insensitive(self):
        mode, keys = path_sniff.classify_path_value(JSON_ARRAY)
        self.assertEqual("json_array", mode)
        self.assertEqual({"lng": "longitude", "lat": "latitude"}, keys)

    def test_json_wrapped_array(self):
        mode, keys = path_sniff.classify_path_value(JSON_WRAPPED)
        self.assertEqual("json_array", mode)
        self.assertEqual({"lng": "lng", "lat": "lat"}, keys)

    def test_non_path_json_ignored(self):
        self.assertEqual(("", {}), path_sniff.classify_path_value('{"a": 1, "b": 2}'))
        self.assertEqual(("", {}), path_sniff.classify_path_value("普通文本"))


class DetectTest(unittest.TestCase):

    def test_single_column_detected(self):
        rows = [{"geom": WKT} for _ in range(3)]
        spec = path_sniff.detect_path_spec(rows, ["geom", "note"])
        self.assertEqual("wkt", spec["mode"])
        self.assertEqual("geom", spec["column"])

    def test_low_hit_ratio_ignored(self):
        rows = [{"geom": WKT}, {"geom": "普通文本"}, {"geom": "普通文本"}, {"geom": "普通文本"}]
        self.assertIsNone(path_sniff.detect_path_spec(rows, ["geom"]))

    def test_mixed_modes_ignored(self):
        rows = [{"geom": WKT}, {"geom": JSON_ARRAY}, {"geom": WKT}]
        self.assertIsNone(path_sniff.detect_path_spec(rows, ["geom"]))

    def test_ambiguous_columns_abandoned(self):
        rows = [{"col_a": JSON_ARRAY, "col_b": JSON_WRAPPED} for _ in range(3)]
        self.assertIsNone(path_sniff.detect_path_spec(rows, ["col_a", "col_b"]))

    def test_name_hint_breaks_tie(self):
        rows = [{"col_a": JSON_ARRAY, "track_geom": JSON_ARRAY} for _ in range(3)]
        spec = path_sniff.detect_path_spec(rows, ["col_a", "track_geom"])
        self.assertEqual("track_geom", spec["column"])


if __name__ == "__main__":
    unittest.main()
