"""Researcher 纯函数测试：脱敏 / 抽稀 / 地理特征整形 / 摘要。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from agent import field_resolver, researcher
from agent.dimension_graph import TableSpec
from agent.field_resolver import FieldResolver


def _spec(table: str, columns: dict, semantic: dict = None) -> TableSpec:
    """构造带字段语义的表结构（columns: {列名: (类型, 业务含义, 字段语义)}）。"""
    spec = TableSpec(table=table, dataset_id="ds_1")
    spec.semantic = dict(semantic or {})
    for name, triple in columns.items():
        ctype, meaning, col_semantic = (list(triple) + [None, None, None])[:3]
        spec.columns[name] = {
            "type": ctype or "varchar",
            "meaning": meaning or "",
            "pk": False,
            "semantic": col_semantic or {},
        }
    return spec


class AnnotatedGeoTest(unittest.TestCase):
    """注解驱动的取数整形：字段完全不一致（全中文列名）也能出航迹/圈/符号/阵营色。"""

    TRACK_COLUMNS = ["实体编号", "架次", "观测时刻", "经度", "纬度", "高度", "速度",
                     "航向", "归属", "状态"]

    def _track_spec(self) -> TableSpec:
        return _spec("flight_log", {
            "实体编号": ("varchar", "平台编号", {"role": "id"}),
            "架次": ("int", "架次号", {"role": "seq"}),
            "观测时刻": ("datetime", "观测时间", {"role": "time"}),
            "经度": ("decimal", "经度", {"role": "lng"}),
            "纬度": ("decimal", "纬度", {"role": "lat"}),
            "高度": ("int", "高度", {"role": "altitude"}),
            "速度": ("int", "速度", {"role": "speed"}),
            "航向": ("int", "航向", {"role": "heading"}),
            "归属": ("varchar", "阵营", {
                "role": "dimension",
                "values": {"本方": "blue", "对方": "red"},
                "synonyms": {"我军": "blue"},
            }),
            "状态": ("varchar", "毁伤状态", {
                "role": "status", "values": {"重度受损": "critical"}}),
        }, {"entityKind": "air", "trackGroupKey": ["实体编号", "架次"],
            "eventTimeColumn": "观测时刻",
            "geometry": {"lngColumn": "经度", "latColumn": "纬度"}})

    def _track_rows(self):
        return [
            {"实体编号": "F-01", "架次": 1, "观测时刻": "2026-07-15 08:00:00",
             "经度": 120.1, "纬度": 30.1, "高度": 8000, "速度": 900, "航向": 45,
             "归属": "本方", "状态": "正常"},
            {"实体编号": "F-01", "架次": 1, "观测时刻": "2026-07-15 08:30:00",
             "经度": 120.5, "纬度": 30.4, "高度": 8200, "速度": 910, "航向": 50,
             "归属": "本方", "状态": "重度受损"},
            {"实体编号": "F-02", "架次": 2, "观测时刻": "2026-07-15 09:00:00",
             "经度": 121.0, "纬度": 31.0, "高度": 7000, "速度": 880, "航向": 200,
             "归属": "对方", "状态": "正常"},
            {"实体编号": "F-02", "架次": 2, "观测时刻": "2026-07-15 09:20:00",
             "经度": 121.3, "纬度": 31.2, "高度": 6800, "速度": 870, "航向": 205,
             "归属": "对方", "状态": "正常"},
        ]

    def test_tracks_from_annotation_only(self):
        """所有字段都不符合英文命名习惯，仍能给出航迹、时间、排序、坐标与阵营。"""
        resolver = FieldResolver(self._track_spec(), self.TRACK_COLUMNS, "flight_log")
        result = researcher.build_geo_features(
            self._track_rows(), self.TRACK_COLUMNS, "tracks",
            table_name="flight_log", resolver=resolver)
        self.assertEqual(result["kind"], "tracks")
        by_id = {t["id"]: t for t in result["tracks"]}
        self.assertEqual(sorted(by_id), ["F-01", "F-02"])
        first = by_id["F-01"]
        self.assertEqual(first["missionId"], "1")
        self.assertEqual(first["faction"], "blue")
        self.assertEqual(first["factionColor"], "#1d4ed8")
        self.assertEqual(len(first["points"]), 2)
        point = first["points"][0]
        self.assertEqual(point["time"], "2026-07-15 08:00:00")
        self.assertEqual(point["alt"], 8000)
        self.assertEqual(point["speed"], 900)
        self.assertEqual(point["heading"], 45)
        # 状态规范键只在映射命中时出现（首行状态为"正常"，未映射 → 不出现该字段）
        self.assertNotIn("statusKey", first)
        self.assertEqual(by_id["F-02"]["faction"], "red")
        self.assertEqual(by_id["F-02"]["factionColor"], "#dc2626")

    def test_circles_from_annotated_radius_column(self):
        """中文半径列（列名不含 radius）由注解声明后照样成圈。"""
        columns = ["阵地名", "lon", "lat", "覆盖距离", "归属"]
        spec = _spec("air_defense", {
            "阵地名": ("varchar", "名称", {"role": "name"}),
            "lon": ("decimal", "经度", {"role": "lng"}),
            "lat": ("decimal", "纬度", {"role": "lat"}),
            "覆盖距离": ("decimal", "打击半径（公里）", {"role": "radius"}),
            "归属": ("varchar", "阵营", {"role": "dimension",
                                       "values": {"我方": "blue", "敌方": "red"}}),
        }, {"entityKind": "ground_facility",
            "geometry": {"lngColumn": "lon", "latColumn": "lat",
                         "radiusColumn": "覆盖距离"}})
        resolver = FieldResolver(spec, columns, "air_defense")
        rows = [{"阵地名": "雷达站A", "lon": 119.5, "lat": 23.6,
                 "覆盖距离": 150, "归属": "我方"}]
        result = researcher.build_geo_features(rows, columns, "circles",
                                              table_name="air_defense", resolver=resolver)
        self.assertEqual(result["kind"], "circles")
        circle = result["circles"][0]
        self.assertEqual(circle["kind"], "strike")
        self.assertEqual(circle["rangeType"], "打击范围")
        self.assertEqual(circle["radiusKm"], 150)
        self.assertEqual(circle["faction"], "blue")
        self.assertEqual(circle["factionColor"], "#1d4ed8")
        unit = result["units"][0]
        self.assertEqual(unit["unitKind"], "facility")
        self.assertEqual(unit["faction"], "blue")

    def test_units_symbol_and_status_key_from_annotation(self):
        columns = ["目标名", "lon", "lat", "种类", "状态"]
        spec = _spec("facilities", {
            "目标名": ("varchar", "名称", {"role": "name"}),
            "lon": ("decimal", "经度", {"role": "lng"}),
            "lat": ("decimal", "纬度", {"role": "lat"}),
            "种类": ("varchar", "类别", {"role": "dimension", "symbol": "radar"}),
            "状态": ("varchar", "状态", {"role": "status",
                                       "values": {"轻度受损": "light"}}),
        }, {"entityKind": "ground_facility",
            "geometry": {"lngColumn": "lon", "latColumn": "lat"}})
        resolver = FieldResolver(spec, columns, "facilities")
        rows = [{"目标名": "站A", "lon": 120.0, "lat": 30.0, "种类": "雷达",
                 "状态": "轻度受损"}]
        result = researcher.build_geo_features(rows, columns, "points",
                                              table_name="facilities", resolver=resolver)
        unit = result["units"][0]
        self.assertEqual(unit["unitKind"], "facility")
        self.assertEqual(unit["symbol"], "radar")
        self.assertEqual(unit["statusKey"], "light")

    def test_no_annotation_output_identical(self):
        """双跑等价：不传 resolver 与传"无注解 resolver"输出完全相等（零回归）。"""
        for hint, columns, rows in (
            ("tracks", ["id", "aircraft_id", "seq", "record_time", "track_lng", "track_lat", "faction"],
             [{"id": 1, "aircraft_id": "AC-BL-01", "seq": 0, "record_time": "2026-07-15 08:00:00",
               "track_lng": 120.1, "track_lat": 30.1, "faction": "蓝方"},
              {"id": 2, "aircraft_id": "AC-BL-01", "seq": 1, "record_time": "2026-07-15 08:30:00",
               "track_lng": 120.5, "track_lat": 30.4, "faction": "蓝方"}]),
            ("points", ["name", "lng", "lat", "faction", "status"],
             [{"name": "点A", "lng": 120.0, "lat": 30.0, "faction": "红方", "status": "重损"}]),
            ("circles", ["name", "lng", "lat", "strike_radius_km", "detect_radius_km"],
             [{"name": "圈A", "lng": 120.0, "lat": 30.0,
               "strike_radius_km": 150, "detect_radius_km": 80}]),
        ):
            with self.subTest(hint=hint):
                legacy = researcher.build_geo_features(rows, columns, hint)
                explicit = researcher.build_geo_features(
                    rows, columns, hint,
                    resolver=FieldResolver(None, columns, ""))
                self.assertEqual(legacy, explicit)


class SanitizeTest(unittest.TestCase):
    def test_sensitive_columns_removed(self):
        rows = [{"id": 1, "手机号": "13800000000", "value": 12}]
        cleaned = researcher._sanitize_rows(rows, ["id", "手机号", "value"], set())
        self.assertNotIn("手机号", cleaned[0])
        self.assertIn("value", cleaned[0])

    def test_dataset_marked_sensitive(self):
        rows = [{"id": 1, "secret_col": "x", "n": 2}]
        cleaned = researcher._sanitize_rows(rows, ["id", "secret_col", "n"], {"secret_col"})
        self.assertNotIn("secret_col", cleaned[0])

    def test_long_text_truncated(self):
        long_text = "x" * 500
        rows = [{"id": 1, "memo": long_text}]
        cleaned = researcher._sanitize_rows(rows, ["id", "memo"], set())
        self.assertTrue(cleaned[0]["memo"].endswith("…"))
        self.assertLessEqual(len(cleaned[0]["memo"]), 201)

    def test_datetime_serialized(self):
        import datetime as dt
        rows = [{"id": 1, "ts": dt.datetime(2024, 1, 2, 3, 4, 5)}]
        cleaned = researcher._sanitize_rows(rows, ["id", "ts"], set())
        self.assertTrue(cleaned[0]["ts"].startswith("2024-01-02"))


class CoordDetectTest(unittest.TestCase):
    def test_track_prefix_pair(self):
        pairs = researcher._find_coord_pairs(
            ["id", "aircraft_id", "seq", "track_lng", "track_lat"])
        prefixes = {p[0] for p in pairs}
        self.assertIn("track", prefixes)

    def test_bare_pair(self):
        pairs = researcher._find_coord_pairs(["id", "lng", "lat", "name"])
        self.assertEqual(pairs, [("", "lng", "lat")])

    def test_no_pair(self):
        self.assertEqual(researcher._find_coord_pairs(["id", "name"]), [])


class GeoFeaturesTest(unittest.TestCase):
    def _track_rows(self):
        rows = []
        for ac, order in [("蓝鹰01", [3, 1, 2]), ("红隼02", [1, 2])]:
            for seq in order:
                rows.append({
                    "id": f"{ac}-{seq}",
                    "aircraft_id": ac,
                    "seq": seq,
                    "record_time": f"2024-01-01 0{seq}:00:00",
                    "track_lng": 120.0 + seq * 0.1,
                    "track_lat": 30.0 + seq * 0.1,
                    "faction": "蓝方" if ac.startswith("蓝") else "红方",
                })
        return rows

    def test_tracks_grouped_sorted(self):
        cols = ["id", "aircraft_id", "seq", "record_time", "track_lng", "track_lat", "faction"]
        result = researcher.build_geo_features(self._track_rows(), cols, "tracks")
        self.assertEqual(result["kind"], "tracks")
        self.assertEqual(len(result["tracks"]), 2)
        blue = next(t for t in result["tracks"] if t["name"] == "蓝鹰01")
        seqs = [p["seq"] for p in blue["points"]]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(blue["faction"], "蓝方")
        self.assertIn("lng", blue["points"][0])

    def test_points_with_event_prefix(self):
        cols = ["name", "event_lng", "event_lat", "type"]
        rows = [
            {"name": "事件A", "event_lng": 121.1, "event_lat": 31.1, "type": "target"},
            {"name": "事件B", "event_lng": 122.2, "event_lat": 32.2, "type": "threat"},
        ]
        result = researcher.build_geo_features(rows, cols, "points")
        self.assertEqual(result["kind"], "points")
        self.assertEqual(len(result["points"]), 2)
        self.assertEqual(result["points"][0]["kind"], "target")

    def test_circles(self):
        cols = ["name", "lng", "lat", "radius_km"]
        rows = [{"name": "打击圈", "lng": 120.0, "lat": 30.0, "radius_km": 150}]
        result = researcher.build_geo_features(rows, cols, "circles")
        self.assertEqual(result["kind"], "circles")
        self.assertEqual(result["circles"][0]["radiusKm"], 150)

    def test_hint_tracks_without_id_falls_back_to_points(self):
        cols = ["lng", "lat", "name"]
        rows = [{"lng": 120.0, "lat": 30.0, "name": "目标"}]
        result = researcher.build_geo_features(rows, cols, "tracks")
        self.assertEqual(result["kind"], "points")

    def test_no_coords_returns_none(self):
        result = researcher.build_geo_features([{"id": 1, "name": "x"}], ["id", "name"], "points")
        self.assertEqual(result["kind"], "none")

    # ── 批次一新契约：敌机分组、档案 enrich、任务拆轨、单位语义 ──

    ENEMY_COLS = ["id", "enemy_aircraft_id", "enemy_aircraft_name", "mission_id", "seq",
                  "record_time", "track_lng", "track_lat", "altitude_m", "speed_kmh",
                  "heading_deg", "coverage_overlap_count"]

    def _enemy_rows(self, acid="AC-RD-01", mission="M-001", n=3):
        rows = []
        for seq in range(1, n + 1):
            rows.append({
                "id": f"{acid}-{mission}-{seq}",
                "enemy_aircraft_id": acid,
                "enemy_aircraft_name": f"{acid}呼号",
                "mission_id": mission,
                "seq": seq,
                "record_time": f"2026-07-15 0{seq}:00:00",
                "track_lng": 119.0 + seq * 0.2,
                "track_lat": 25.0 + seq * 0.2,
                "altitude_m": 8000, "speed_kmh": 900, "heading_deg": 120,
                "coverage_overlap_count": 1,
            })
        return rows

    def test_enemy_tracks_enriched_from_aircraft_index(self):
        """敌机航迹按 enemy_aircraft_id 分组，阵营/机型/定值半径来自档案索引。"""
        index = {"AC-RD-01": {"faction": "红方", "category": "重型截击机",
                              "typeId": "RT-01", "strikeRadiusKm": 130, "callsign": "敌机01"}}
        result = researcher.build_geo_features(
            self._enemy_rows(), self.ENEMY_COLS, "tracks",
            table_name="mock_enemy_track_point", aircraft_index=index)
        self.assertEqual(result["kind"], "tracks")
        self.assertEqual(len(result["tracks"]), 1)
        tr = result["tracks"][0]
        self.assertEqual(tr["id"], "AC-RD-01")
        self.assertEqual(tr["faction"], "红方")
        self.assertEqual(tr["category"], "重型截击机")
        self.assertEqual(tr["strikeRadiusKm"], 130)
        self.assertEqual(tr["missionId"], "M-001")
        p = tr["points"][0]
        self.assertEqual(p["time"], "2026-07-15 01:00:00")
        self.assertEqual(p["alt"], 8000)
        self.assertEqual(p["speed"], 900)
        self.assertEqual(p["heading"], 120)

    def test_enemy_track_faction_fallback_without_index(self):
        """档案索引缺失时敌机表按表名兜底蓝方（敌方=蓝方），半径为空由前端默认。"""
        result = researcher.build_geo_features(
            self._enemy_rows(), self.ENEMY_COLS, "tracks",
            table_name="mock_enemy_track_point", aircraft_index={})
        tr = result["tracks"][0]
        self.assertEqual(tr["faction"], "蓝方")
        self.assertIsNone(tr["strikeRadiusKm"])

    def test_tracks_split_by_mission(self):
        """同一飞机不同任务必须拆成两条航迹。"""
        rows = self._enemy_rows(mission="M-001") + self._enemy_rows(mission="M-002")
        result = researcher.build_geo_features(
            rows, self.ENEMY_COLS, "tracks", table_name="mock_enemy_track_point")
        missions = {t["missionId"] for t in result["tracks"]}
        self.assertEqual(missions, {"M-001", "M-002"})

    def test_event_units_semantics(self):
        """事件点带 unitKind/阵营/类型/状态/时间。"""
        cols = ["id", "target_name", "event_time", "event_lng", "event_lat",
                "damage_type", "severity", "faction"]
        rows = [{"id": 1, "target_name": "雷达站A", "event_time": "2026-07-16 10:00:00",
                 "event_lng": 120.1, "event_lat": 24.2, "damage_type": "摧毁",
                 "severity": "严重", "faction": "红方"}]
        result = researcher.build_geo_features(
            rows, cols, "points", table_name="mock_battle_damage")
        u = result["units"][0]
        self.assertEqual(u["unitKind"], "event_damage")
        self.assertEqual(u["eventKind"], "damage")
        self.assertEqual(u["faction"], "红方")
        self.assertEqual(u["type"], "摧毁")
        self.assertEqual(u["status"], "严重")
        self.assertEqual(u["time"], "2026-07-16 10:00:00")
        # points 与 units 同构，保持旧消费方兼容
        self.assertEqual(result["points"][0]["name"], "雷达站A")

    def test_event_detection_unit_type_and_no_group_color(self):
        """探测事件按雷达符号解析为探测事件，type 回填中文类型名，单组不写 groupColor。"""
        cols = ["DETECTION_ID", "DETECTED_ID", "DETECTED_LON", "DETECTED_LAT", "TIME"]
        spec = _spec("event_detect", {
            "DETECTION_ID": ("varchar", "探测实体id", {"role": "id"}),
            "DETECTED_ID": ("varchar", "被探测实体id", {"role": "id"}),
            "DETECTED_LON": ("decimal", "被探测实体经度", {"role": "lng"}),
            "DETECTED_LAT": ("decimal", "被探测实体纬度", {"role": "lat"}),
            "TIME": ("datetime", "探测时间", {"role": "time"}),
        }, {"entityKind": "event", "symbolDefault": "radar",
            "eventTimeColumn": "TIME",
            "geometry": {"lngColumn": "DETECTED_LON", "latColumn": "DETECTED_LAT"}})
        resolver = FieldResolver(spec, cols, "event_detect")
        rows = [{"DETECTION_ID": "AM-001", "DETECTED_ID": "TG-150",
                 "DETECTED_LON": 120.2, "DETECTED_LAT": 23.8,
                 "TIME": "2026-12-21 16:00:53"}]
        result = researcher.build_geo_features(
            rows, cols, "points", table_name="event_detect", resolver=resolver)
        unit = result["units"][0]
        self.assertEqual(unit["unitKind"], "event")
        self.assertEqual(unit["eventKind"], "detect")
        self.assertEqual(unit["type"], "探测事件")
        self.assertEqual(unit["symbol"], "radar")
        self.assertNotIn("groupColor", unit)

    def test_legacy_event_strike_without_symbol_keeps_strike(self):
        """旧数据没有任何事件子类线索时仍回落打击事件，保证存量页面零回归。"""
        self.assertEqual(field_resolver.event_visual_of("", "event_strike", ""),
                         ("strike", "打击事件", "boom"))

    def test_base_units_dedup(self):
        """飞机档案表多行同基地聚合成一个基地点。"""
        cols = ["aircraft_id", "callsign", "faction", "aircraft_type_id",
                "base_name", "home_lng", "home_lat", "status"]
        rows = [
            {"aircraft_id": "AC-BL-01", "callsign": "蓝鹰01", "faction": "蓝方",
             "aircraft_type_id": "BT-01", "base_name": "福州基地",
             "home_lng": 119.3, "home_lat": 26.0, "status": "在役"},
            {"aircraft_id": "AC-BL-02", "callsign": "蓝鹰02", "faction": "蓝方",
             "aircraft_type_id": "BT-01", "base_name": "福州基地",
             "home_lng": 119.3, "home_lat": 26.0, "status": "在役"},
        ]
        result = researcher.build_geo_features(
            rows, cols, "points", table_name="mock_aircraft")
        self.assertEqual(len(result["units"]), 1)
        u = result["units"][0]
        self.assertEqual(u["unitKind"], "base")
        self.assertEqual(u["name"], "福州基地")
        self.assertEqual(u["faction"], "蓝方")

    def test_unknown_unit_kind_other_fallback(self):
        """未识别表/类型用 other（前端圆点兜底）。"""
        cols = ["id", "lng", "lat", "name"]
        result = researcher.build_geo_features(
            [{"id": 1, "lng": 120.0, "lat": 30.0, "name": "未知单位"}],
            cols, "points", table_name="some_new_table")
        self.assertEqual(result["units"][0]["unitKind"], "other")

    def test_circles_carry_faction_and_range_type(self):
        cols = ["name", "faction", "range_type", "lng", "lat", "radius_km"]
        rows = [{"name": "蓝方雷达", "faction": "蓝方", "range_type": "侦察范围",
                 "lng": 120.0, "lat": 30.0, "radius_km": 200}]
        result = researcher.build_geo_features(rows, cols, "circles")
        c = result["circles"][0]
        self.assertEqual(c["faction"], "蓝方")
        self.assertEqual(c["rangeType"], "侦察范围")
        self.assertEqual(c["kind"], "recon")

    def test_circles_multi_radius_pairs_radius_with_kind(self):
        """一表多半径：探测/打击各自成圈，半径与类型必须配对（不得错配）。"""
        cols = ["threat_id", "threat_name", "threat_type", "lng", "lat",
                "detect_radius_km", "strike_radius_km", "status"]
        rows = [{"threat_id": "TH-04", "threat_name": "敌岸舰导弹阵地F",
                 "threat_type": "岸舰导弹阵地", "lng": 119.5, "lat": 23.6,
                 "detect_radius_km": 80, "strike_radius_km": 150, "status": "活跃"}]
        result = researcher.build_geo_features(rows, cols, "circles",
                                               table_name="mock_enemy_threat")
        by_kind = {c["kind"]: c for c in result["circles"]}
        self.assertEqual(sorted(by_kind), ["recon", "strike"])
        self.assertEqual(by_kind["strike"]["radiusKm"], 150)     # 打击圈取打击半径
        self.assertEqual(by_kind["recon"]["radiusKm"], 80)       # 探测圈取探测半径
        self.assertEqual(by_kind["strike"]["rangeType"], "打击范围")
        self.assertEqual(by_kind["recon"]["rangeType"], "侦察范围")
        for c in result["circles"]:
            self.assertIn("敌岸舰导弹阵地F", c["name"])            # 多半径时圈名带范围后缀

    def test_circles_emit_center_unit_symbol(self):
        """circles 模式须同时给出圆心单位符号，否则地图上只剩孤圈。"""
        cols = ["threat_id", "threat_name", "threat_type", "lng", "lat",
                "detect_radius_km", "strike_radius_km", "status"]
        rows = [{"threat_id": "TH-04", "threat_name": "敌岸舰导弹阵地F",
                 "threat_type": "岸舰导弹阵地", "lng": 119.5, "lat": 23.6,
                 "detect_radius_km": 80, "strike_radius_km": 150, "status": "活跃"}]
        result = researcher.build_geo_features(rows, cols, "circles",
                                               table_name="mock_enemy_threat")
        self.assertEqual(len(result["units"]), 1)                # 每行一个符号，不随半径列翻倍
        u = result["units"][0]
        self.assertEqual(u["unitKind"], "threat")
        self.assertEqual(u["name"], "敌岸舰导弹阵地F")
        self.assertEqual(u["faction"], "蓝方")                     # enemy 表兜底敌方=蓝方
        self.assertEqual(u["type"], "岸舰导弹阵地")

    def test_circles_zero_radius_skipped(self):
        """半径为 0/空的能力列不成圈（如阵地无打击能力时 strike_radius_km=0）。"""
        cols = ["name", "lng", "lat", "recon_radius_km", "strike_radius_km"]
        rows = [{"name": "阵地", "lng": 120.0, "lat": 30.0,
                 "recon_radius_km": 50, "strike_radius_km": 0}]
        result = researcher.build_geo_features(rows, cols, "circles")
        self.assertEqual(len(result["circles"]), 1)
        self.assertEqual(result["circles"][0]["kind"], "recon")
        self.assertEqual(result["circles"][0]["radiusKm"], 50)

    def test_tracks_carry_both_radius_fields(self):
        """航迹同时输出打击/侦察半径，供运行时画动态能力圈。"""
        index = {"AC-RD-01": {"faction": "红方", "category": "重型截击机",
                              "typeId": "RT-01", "strikeRadiusKm": 130,
                              "reconRadiusKm": 260, "callsign": "敌机01"}}
        result = researcher.build_geo_features(
            self._enemy_rows(), self.ENEMY_COLS, "tracks",
            table_name="mock_enemy_track_point", aircraft_index=index)
        tr = result["tracks"][0]
        self.assertEqual(tr["strikeRadiusKm"], 130)
        self.assertEqual(tr["reconRadiusKm"], 260)

    def test_tracks_radius_none_without_index(self):
        """无档案索引时两个半径字段均为 None（由前端按默认值降级）。"""
        result = researcher.build_geo_features(
            self._enemy_rows(), self.ENEMY_COLS, "tracks",
            table_name="mock_enemy_track_point", aircraft_index={})
        tr = result["tracks"][0]
        self.assertIsNone(tr["strikeRadiusKm"])
        self.assertIsNone(tr["reconRadiusKm"])


class SemanticIndexEntryTest(unittest.TestCase):
    """通用维度 enrich 的半径语义分流。"""

    def _graph(self, table: str, columns: dict):
        from agent.dimension_graph import DimensionGraph, TableSpec
        graph = DimensionGraph("db-test")
        graph.tables[table] = TableSpec(table=table, dataset_id="ds-test",
                                        columns=columns)
        return graph

    def test_strike_and_recon_radius_by_column_name(self):
        graph = self._graph("mock_aircraft_type", {
            "strike_radius_km": {}, "recon_radius_km": {},
        })
        entry = researcher._semantic_index_entry(graph, "mock_aircraft_type", {
            "strike_radius_km": "130", "recon_radius_km": 260,
        })
        self.assertEqual(entry["strikeRadiusKm"], 130.0)
        self.assertEqual(entry["reconRadiusKm"], 260.0)

    def test_detect_radius_maps_to_recon(self):
        """探测半径（detect_radius）视为侦察半径。"""
        graph = self._graph("type_table", {"detect_radius_km": {}})
        entry = researcher._semantic_index_entry(graph, "type_table", {"detect_radius_km": 180})
        self.assertEqual(entry["reconRadiusKm"], 180.0)
        self.assertIsNone(entry["strikeRadiusKm"])

    def test_bare_radius_not_used_for_capability_ring(self):
        """语义不明的裸 radius 列不参与动态能力圈。"""
        graph = self._graph("some_table", {"radius_km": {}})
        entry = researcher._semantic_index_entry(graph, "some_table", {"radius_km": 150})
        self.assertIsNone(entry["strikeRadiusKm"])
        self.assertIsNone(entry["reconRadiusKm"])


class MapTimelineTest(unittest.TestCase):
    def test_timeline_aggregates_tracks_and_units(self):
        entries = [{
            "geoFeatures": {
                "tracks": [
                    {"id": "AC-RD-01", "name": "敌机01", "faction": "红方",
                     "category": "重型截击机", "missionId": "M1",
                     "points": [{"time": "2026-07-15 08:00:00"}, {"time": "2026-07-15 10:30:00"}]},
                    {"id": "AC-RD-02", "name": "敌机02", "faction": "红方",
                     "category": "多用途战机", "missionId": "M2",
                     "points": [{"time": "2026-08-02 09:00:00"}, {"time": "2026-08-02 11:00:00"}]},
                ],
                "units": [{"time": "2026-09-01 12:00:00"}],
            }
        }]
        tl = researcher.build_map_timeline(entries)
        self.assertEqual(tl["startDate"], "2026-07-15")
        self.assertEqual(tl["endDate"], "2026-09-01")
        self.assertEqual(len(tl["missions"]), 2)
        self.assertEqual(tl["missions"][0]["missionId"], "M1")
        self.assertEqual(tl["missions"][0]["startTime"], "08:00")
        self.assertEqual(tl["missions"][0]["endTime"], "10:30")

    def test_timeline_none_without_tracks(self):
        self.assertIsNone(researcher.build_map_timeline(
            [{"geoFeatures": {"tracks": [], "units": [{"time": "2026-07-15 10:00:00"}]}}]))

    def test_find_time_field_excludes_commission_date(self):
        """服役日期等档案日期列不能被识别为态势时间字段。"""
        # 只有 commission_date 时应判定为无态势时间
        self.assertIsNone(researcher._find_time_field(
            ["aircraft_id", "callsign", "commission_date", "home_lng", "home_lat"]))
        # 同时存在事件时间列时优先命中事件时间
        self.assertEqual(researcher._find_time_field(
            ["id", "record_time", "commission_date"]), "record_time")
        self.assertEqual(researcher._find_time_field(
            ["target_id", "destroyed_time"]), "destroyed_time")

    def test_aircraft_base_units_time_not_polluted_by_commission_date(self):
        """飞机档案表（基地点）的 unit.time 不得取 commission_date，避免污染时间轴。"""
        cols = ["aircraft_id", "callsign", "base_name", "faction", "status",
                "commission_date", "home_lng", "home_lat"]
        rows = [{
            "aircraft_id": "AC-BL-12", "callsign": "鲲鹏01", "base_name": "汕头基地",
            "faction": "蓝方", "status": "在役", "commission_date": "2022-10-01",
            "home_lng": 116.723, "home_lat": 23.362,
        }]
        result = researcher.build_geo_features(
            rows, cols, "points", table_name="mock_aircraft")
        self.assertEqual(len(result["units"]), 1)
        self.assertIsNone(result["units"][0]["time"])
        self.assertEqual(result["units"][0]["name"], "汕头基地")
        # 时间轴汇总不被档案日期拉到 2022 年
        tl = researcher.build_map_timeline([{"geoFeatures": result}])
        self.assertIsNone(tl)


class ThinningTest(unittest.TestCase):
    def test_indices_keep_ends_and_ordered(self):
        idx = researcher._thin_indices(10, 10)
        self.assertEqual(idx, list(range(10)))
        idx2 = researcher._thin_indices(1000, 200)
        self.assertEqual(len(idx2), 200)
        self.assertEqual(idx2[0], 0)
        self.assertEqual(idx2[-1], 999)
        self.assertEqual(idx2, sorted(idx2))

    def test_points_thinned_to_limit(self):
        cols = ["name", "lng", "lat"]
        rows = [{"name": f"p{i}", "lng": 120 + i * 0.001, "lat": 30 + i * 0.001}
                for i in range(config.IPAGE_MAP_POINT_LIMIT + 500)]
        result = researcher.build_geo_features(rows, cols, "points")
        self.assertLessEqual(len(result["points"]), config.IPAGE_MAP_POINT_LIMIT)
        self.assertEqual(result["points"][0]["name"], "p0")


class SummaryTest(unittest.TestCase):
    def test_summary_contains_stats(self):
        rows = [{"cat": "红方", "n": 10}, {"cat": "红方", "n": 20}, {"cat": "蓝方", "n": 30}]
        text = researcher.build_summary(["cat", "n"], rows)
        self.assertIn("行数：3", text)
        self.assertIn("n:", text)
        self.assertIn("红方", text)

    def test_summary_empty(self):
        self.assertEqual(researcher.build_summary(["id"], []), "（无数据）")


class PathGeometryTest(unittest.TestCase):
    """第 5 批：轨迹列嗅探、键名大小写、长串不截断、注解优先。"""

    JSON_PATH = ('{"Waypoints":[{"Longitude":120.0,"Latitude":30.0},'
                 '{"Longitude":121.0,"Latitude":31.0}]}')

    def test_case_insensitive_keys_and_wrapper(self):
        rows = [{"route_json": self.JSON_PATH}]
        geo = researcher.build_geo_features(rows, ["route_json"], "tracks", table_name="t")
        self.assertEqual("tracks", geo["kind"])
        points = geo["tracks"][0]["points"]
        self.assertEqual([120.0, 121.0], [p["lng"] for p in points])
        self.assertEqual("sniff", geo["_pathSource"])

    def test_long_wkt_not_truncated(self):
        coords = ",".join(f"{120 + i * 0.001:.3f} {30 + i * 0.001:.3f}" for i in range(200))
        wkt = f"LINESTRING({coords})"
        self.assertGreater(len(wkt), 200)
        rows = [{"geom": wkt}] * 3
        sanitized = researcher._sanitize_rows(rows, ["geom"], set(), {"geom"})
        self.assertEqual(len(wkt), len(sanitized[0]["geom"]))
        geo = researcher.build_geo_features(rows, ["geom"], "tracks", table_name="t")
        self.assertEqual("tracks", geo["kind"])
        self.assertGreater(len(geo["tracks"][0]["points"]), 2)

    def test_annotation_takes_precedence_over_sniff(self):
        spec = _spec("t", {"geom_a": ("text", "", None), "geom_b": ("text", "", None)})
        spec.semantic = {"pathSpec": {"mode": "json_array", "column": "geom_a"}}
        resolver = FieldResolver(spec, ["geom_a", "geom_b"], "t")
        rows = [{
            "geom_a": '[{"lng":120,"lat":30},{"lng":121,"lat":31}]',
            "geom_b": '[{"lng":10,"lat":20},{"lng":11,"lat":21}]',
        }]
        geo = researcher.build_geo_features(rows, ["geom_a", "geom_b"], "tracks",
                                            table_name="t", resolver=resolver)
        self.assertEqual("annotation", geo["_pathSource"])
        self.assertEqual(120.0, geo["tracks"][0]["points"][0]["lng"])


class KeyFieldSelectionTest(unittest.TestCase):
    """P11：含 "id" 的普通列（valid_from/paid_at）不得被当实体编号。"""

    def test_track_groups_by_real_key(self):
        columns = ["valid_from", "paid_at", "order_id", "seq", "track_lng", "track_lat"]
        rows = [
            {"valid_from": "2026-01-01 08:00:00", "paid_at": "2026-01-02 09:00:00",
             "order_id": "O1", "seq": 0, "track_lng": 120.0, "track_lat": 30.0},
            {"valid_from": "2026-01-01 08:00:00", "paid_at": "2026-01-02 10:00:00",
             "order_id": "O1", "seq": 1, "track_lng": 121.0, "track_lat": 31.0},
        ]
        geo = researcher.build_geo_features(rows, columns, "tracks", table_name="orders")
        self.assertEqual("tracks", geo["kind"])
        self.assertEqual(["O1"], [track["id"] for track in geo["tracks"]])


class MultiInstanceAttrTest(unittest.TestCase):
    """同类属性多列：高度按坐标组前缀绑定到攻击方/被攻击方点。"""

    def test_altitude_binds_to_coord_group(self):
        cols = ["KILLER_LNG", "KILLER_LAT", "KILLER_ALT",
                "VICTIM_LNG", "VICTIM_LAT", "VICTIM_ALT"]
        spec = _spec("kill_event", {
            "KILLER_LNG": ("decimal", "攻击方经度", {"role": "lng"}),
            "KILLER_LAT": ("decimal", "攻击方纬度", {"role": "lat"}),
            "VICTIM_LNG": ("decimal", "被攻击方经度", {"role": "lng"}),
            "VICTIM_LAT": ("decimal", "被攻击方纬度", {"role": "lat"}),
            "KILLER_ALT": ("int", "攻击方高度", {"role": "altitude"}),
            "VICTIM_ALT": ("int", "被攻击方高度", {"role": "altitude"}),
        }, {"entityKind": "event"})
        resolver = FieldResolver(spec, cols, "kill_event")
        rows = [{
            "KILLER_LNG": 120.0, "KILLER_LAT": 30.0, "KILLER_ALT": 8000,
            "VICTIM_LNG": 121.0, "VICTIM_LAT": 31.0, "VICTIM_ALT": 5000,
        }]
        result = researcher.build_geo_features(
            rows, cols, "points", table_name="kill_event", resolver=resolver)
        units = {u["groupKey"]: u for u in result["units"]}
        self.assertEqual(units["killer"]["alt"], 8000)
        self.assertEqual(units["victim"]["alt"], 5000)
        self.assertEqual(units["killer"]["groupLabel"], "攻击方")
        self.assertEqual(units["victim"]["groupLabel"], "被攻击方")
        # 原始列都保留在 props（未匹配也丢不了数据）
        self.assertEqual(units["killer"]["props"]["VICTIM_ALT"], 5000)


class AutoTrackFromPointsTest(unittest.TestCase):
    """散点时序自动串轨：注解声明实体键+时间列的移动实体在 points 模式下输出 tracks。"""

    COLUMNS = ["TIME", "ID_INDEX", "NAME", "SIDE", "SHIP_TYPE",
               "LOCATION_LON", "LOCATION_LAT"]

    @staticmethod
    def _ship_spec(entity_kind: str = "sea_surface", with_track_key: bool = True) -> TableSpec:
        semantic = {
            "entityKind": entity_kind,
            "eventTimeColumn": "TIME",
            "symbolDefault": "boat",
            "geometry": {"lngColumn": "LOCATION_LON", "latColumn": "LOCATION_LAT"},
        }
        if with_track_key:
            semantic["trackGroupKey"] = ["ID_INDEX"]
        return _spec("mock_situation_ship", {
            "TIME": ("datetime", "记录时间", {"role": "time"}),
            "ID_INDEX": ("varchar", "实体编号", {"role": "id"}),
            "NAME": ("varchar", "名称", {"role": "name"}),
            "SIDE": ("varchar", "阵营", {"role": "dimension",
                                        "values": {"红方": "red", "蓝方": "blue"}}),
            "SHIP_TYPE": ("varchar", "舰船类型", {}),
            "LOCATION_LON": ("decimal", "经度", {"role": "lng"}),
            "LOCATION_LAT": ("decimal", "纬度", {"role": "lat"}),
        }, semantic)

    @staticmethod
    def _ship_rows():
        return [
            # SH-01 三时刻坐标变化（乱序，验证按时间排序）
            {"TIME": "2026-12-17 10:00:00", "ID_INDEX": "SH-01", "NAME": "红方护卫舰01",
             "SIDE": "红方", "SHIP_TYPE": "护卫舰",
             "LOCATION_LON": 119.3, "LOCATION_LAT": 24.6},
            {"TIME": "2026-12-17 08:00:00", "ID_INDEX": "SH-01", "NAME": "红方护卫舰01",
             "SIDE": "红方", "SHIP_TYPE": "护卫舰",
             "LOCATION_LON": 119.3, "LOCATION_LAT": 24.2},
            {"TIME": "2026-12-17 09:00:00", "ID_INDEX": "SH-01", "NAME": "红方护卫舰01",
             "SIDE": "红方", "SHIP_TYPE": "护卫舰",
             "LOCATION_LON": 119.3, "LOCATION_LAT": 24.4},
            # SH-02 两时刻坐标变化
            {"TIME": "2026-12-18 08:00:00", "ID_INDEX": "SH-02", "NAME": "蓝方驱逐舰01",
             "SIDE": "蓝方", "SHIP_TYPE": "驱逐舰",
             "LOCATION_LON": 120.1, "LOCATION_LAT": 25.0},
            {"TIME": "2026-12-18 09:00:00", "ID_INDEX": "SH-02", "NAME": "蓝方驱逐舰01",
             "SIDE": "蓝方", "SHIP_TYPE": "驱逐舰",
             "LOCATION_LON": 120.1, "LOCATION_LAT": 25.3},
            # TG-01 坐标恒定的静态实体（重复记录，应去重保留最新一条）
            {"TIME": "2026-12-18 08:00:00", "ID_INDEX": "TG-01", "NAME": "红方港口设施01",
             "SIDE": "红方", "SHIP_TYPE": "港口设施",
             "LOCATION_LON": 118.8, "LOCATION_LAT": 24.0},
            {"TIME": "2026-12-19 08:00:00", "ID_INDEX": "TG-01", "NAME": "红方港口设施01",
             "SIDE": "红方", "SHIP_TYPE": "港口设施",
             "LOCATION_LON": 118.8, "LOCATION_LAT": 24.0},
        ]

    def test_moving_entities_become_tracks_in_points_mode(self):
        spec = self._ship_spec()
        resolver = FieldResolver(spec, self.COLUMNS, "mock_situation_ship")
        geo = researcher.build_geo_features(
            self._ship_rows(), self.COLUMNS, "points",
            table_name="mock_situation_ship", resolver=resolver)
        self.assertEqual("tracks", geo["kind"])
        tracks = {t["id"]: t for t in geo["tracks"]}
        self.assertEqual({"SH-01", "SH-02"}, set(tracks))
        sh1 = tracks["SH-01"]
        self.assertEqual("sea_surface", sh1["unitKind"])
        self.assertEqual("boat", sh1["symbol"])
        self.assertEqual("red", sh1["faction"])
        self.assertEqual("红方护卫舰01", sh1["name"])
        # 点按时间升序排列，坐标随时间变化
        self.assertEqual(["2026-12-17 08:00:00", "2026-12-17 09:00:00",
                          "2026-12-17 10:00:00"],
                         [p["time"] for p in sh1["points"]])
        self.assertEqual([24.2, 24.4, 24.6], [p["lat"] for p in sh1["points"]])
        # 静态实体不串轨，去重保留最新一条
        self.assertEqual(1, len(geo["units"]))
        self.assertEqual("TG-01", geo["units"][0]["id"])
        self.assertEqual("2026-12-19 08:00:00", geo["units"][0]["time"])

    def test_event_entities_never_auto_tracked(self):
        spec = self._ship_spec(entity_kind="event")
        resolver = FieldResolver(spec, self.COLUMNS, "mock_event")
        rows = [
            {"TIME": "2026-12-17 08:00:00", "ID_INDEX": "D-01", "NAME": "事件",
             "SIDE": "红方", "SHIP_TYPE": "探测事件",
             "LOCATION_LON": 119.0, "LOCATION_LAT": 24.0},
            {"TIME": "2026-12-17 09:00:00", "ID_INDEX": "D-01", "NAME": "事件",
             "SIDE": "红方", "SHIP_TYPE": "探测事件",
             "LOCATION_LON": 119.5, "LOCATION_LAT": 24.5},
        ]
        geo = researcher.build_geo_features(
            rows, self.COLUMNS, "points", table_name="mock_event", resolver=resolver)
        self.assertEqual("points", geo["kind"])
        self.assertEqual(2, len(geo["units"]))
        self.assertEqual([], geo["tracks"])

    def test_without_track_group_annotation_no_auto_track(self):
        spec = self._ship_spec(with_track_key=False)
        resolver = FieldResolver(spec, self.COLUMNS, "mock_situation_ship")
        geo = researcher.build_geo_features(
            self._ship_rows(), self.COLUMNS, "points",
            table_name="mock_situation_ship", resolver=resolver)
        # 无 trackGroupKey 注解：保持原 points 行为，不串轨也不去重
        self.assertEqual("points", geo["kind"])
        self.assertEqual([], geo["tracks"])
        self.assertEqual(len(self._ship_rows()), len(geo["units"]))


if __name__ == "__main__":
    unittest.main()
