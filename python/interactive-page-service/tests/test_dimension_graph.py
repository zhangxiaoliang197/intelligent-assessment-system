"""维度图（表引用 + 外键发现）通用化测试。

定位：锁定第 2 批改造的行为边界 —— schema 限定表名可进图、驼峰/单号/编码命名可建边、
多候选必须放弃（宁缺勿错），并确认 mock 库的既有边不被改变。
作用：换库后实体过滤/档案补全的回归基线；新增命名约定时在此补一行夹具。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import identifiers
from agent.dimension_graph import DimensionGraph, TableSpec


def _meta(tables, database_type="postgresql"):
    """构造最小 /export/for-llm 元数据；columns 形如 {列名: 是否主键}。"""
    schemas = []
    for item in tables:
        table = item["table"]
        columns = item["columns"]
        schemas.append({
            "datasetId": "ds_" + identifiers.normalize_ident(table.replace(".", "_")),
            "datasetName": table,
            "tableName": table,
            "databaseId": "db_" + identifiers.normalize_ident(table.replace(".", "_")),
            "databaseType": database_type,
            "fields": [{
                "column": name,
                "type": "varchar",
                "isPrimaryKey": bool(is_pk),
                "semanticJson": "",
            } for name, is_pk in columns.items()],
        })
    return {"success": True, "data": {"schemas": schemas, "databaseId": "db_all"}}


class TableRefTest(unittest.TestCase):
    """表引用解析与安全校验。"""

    def test_parse_qualified_name(self):
        ref = identifiers.parse_table_ref("public.orders")
        self.assertEqual(ref.qualifier, ("public",))
        self.assertEqual(ref.bare, "orders")

    def test_safe_table_ref(self):
        self.assertTrue(identifiers.is_safe_table_ref("db.dbo.订单"))
        self.assertFalse(identifiers.is_safe_table_ref("public.bad-name"))
        self.assertFalse(identifiers.is_safe_table_ref("a.b.c.d"))

    def test_normalize_and_plural(self):
        self.assertEqual(identifiers.normalize_ident("customerId"), "customer_id")
        self.assertIn("order", identifiers.singular_plural_forms("orders"))
        self.assertIn("category", identifiers.singular_plural_forms("categories"))
        # 中文不做单复数推断
        self.assertEqual(identifiers.singular_plural_forms("订单"), {"订单"})


class QualifiedTableTest(unittest.TestCase):
    """schema 限定表名不能在被整体丢弃。"""

    def test_qualified_table_enters_graph(self):
        graph = DimensionGraph.build(_meta([
            {"table": "public.orders", "columns": {"order_id": True, "customer_id": False}},
            {"table": "public.customers", "columns": {"customer_id": True, "name": False}},
        ]))
        self.assertIn("public.orders", graph.tables)
        self.assertTrue(graph.local_column("public.orders", "customer_id"))

    def test_unsafe_table_rejected(self):
        graph = DimensionGraph.build(_meta([
            {"table": "public.bad-name", "columns": {"id": True}},
            {"table": "public.orders", "columns": {"order_id": True}},
        ]))
        self.assertNotIn("public.bad-name", graph.tables)


class ForeignKeyTest(unittest.TestCase):
    """外键候选流水线：强信号优先，歧义放弃。"""

    def test_same_name_pk_in_same_schema(self):
        graph = DimensionGraph.build(_meta([
            {"table": "public.orders", "columns": {"order_id": True, "customer_id": False}},
            {"table": "public.customers", "columns": {"customer_id": True}},
        ]))
        self.assertEqual(graph.edges["public.orders"]["customer_id"],
                         ("public.customers", "customer_id"))

    def test_schema_affinity_preferred(self):
        """两个 schema 都有同名主键时，优先同 schema，不视为歧义。"""
        graph = DimensionGraph.build(_meta([
            {"table": "public.orders", "columns": {"order_id": True, "customer_id": False}},
            {"table": "public.customers", "columns": {"customer_id": True}},
            {"table": "sales.customers", "columns": {"customer_id": True}},
        ]))
        self.assertEqual(graph.edges["public.orders"]["customer_id"],
                         ("public.customers", "customer_id"))

    def test_ambiguous_without_affinity_abandoned(self):
        """跨 schema 多候选且无亲和 → 放弃，不猜。"""
        graph = DimensionGraph.build(_meta([
            {"table": "public.orders", "columns": {"order_id": True, "customer_id": False}},
            {"table": "sales.customers", "columns": {"customer_id": True}},
            {"table": "hr.customers", "columns": {"customer_id": True}},
        ]))
        self.assertNotIn("customer_id", graph.edges.get("public.orders", {}))

    def test_camel_case_key(self):
        graph = DimensionGraph.build(_meta([
            {"table": "app.orders", "columns": {"orderId": True, "customerId": False}},
            {"table": "app.customers", "columns": {"customerId": True}},
        ]))
        self.assertEqual(graph.edges["app.orders"]["customerId"],
                         ("app.customers", "customerId"))

    def test_number_key_matches_table_name(self):
        """order_no 通过 token=order 与 orders 表名匹配，并选同名列作为目标。"""
        graph = DimensionGraph.build(_meta([
            {"table": "shop.shipments", "columns": {"shipment_id": True, "order_no": False}},
            {"table": "shop.orders", "columns": {"order_id": True, "order_no": False}},
        ]))
        self.assertEqual(graph.edges["shop.shipments"]["order_no"],
                         ("shop.orders", "order_no"))

    def test_unique_same_name_fallback(self):
        """S5：目标表只存在同名列（非主键）且全库唯一时才建立弱关联。"""
        graph = DimensionGraph.build(_meta([
            {"table": "app.orders", "columns": {"order_id": True, "status_code": False}},
            {"table": "app.status_dict", "columns": {"dict_id": True, "status_code": False}},
        ]))
        self.assertEqual(graph.edges["app.orders"]["status_code"],
                         ("app.status_dict", "status_code"))

    def test_same_name_not_unique_abandoned(self):
        graph = DimensionGraph.build(_meta([
            {"table": "app.orders", "columns": {"order_id": True, "status_code": False}},
            {"table": "app.status_dict", "columns": {"dict_id": True, "status_code": False}},
            {"table": "app.audit_log", "columns": {"log_id": True, "status_code": False}},
        ]))
        self.assertNotIn("status_code", graph.edges.get("app.orders", {}))

    def test_mock_tables_keep_strong_edges(self):
        """mock 军事库：强信号（同名主键/表名匹配）仍应建边。"""
        graph = DimensionGraph.build(_meta([
            {"table": "mock_mission", "columns": {"mission_id": True}},
            {"table": "mock_aircraft", "columns": {"aircraft_id": True}},
            {"table": "mock_enemy_track_point",
             "columns": {"enemy_aircraft_id": False, "mission_id": False,
                         "record_time": False}},
        ], database_type="mysql"))
        edges = graph.edges.get("mock_enemy_track_point", {})
        self.assertEqual(edges.get("mission_id"), ("mock_mission", "mission_id"))
        # enemy_aircraft_id 没有可确定的目标（aircraft_id 命名不同），保守放弃
        self.assertNotIn("enemy_aircraft_id", edges)


class FactionRoleTest(unittest.TestCase):
    """role=faction 的列即使没有 values/列名线索也要参与维度采样。"""

    def test_faction_role_is_dimension_column(self):
        graph = DimensionGraph("db")
        spec = TableSpec(table="app.orders", dataset_id="ds_1",
                         bare_table="orders", qualifier=("app",))
        spec.columns["party"] = {"type": "varchar", "meaning": "", "pk": False,
                                 "semantic": {"role": "faction"}}
        graph.tables["app.orders"] = spec
        self.assertIn("party", [dc.column for dc in graph.dimension_columns()])


class EntityKeyByTableTest(unittest.TestCase):
    """profiler 实体键推断：限定名与驼峰同样适用。"""

    def test_qualified_and_camel(self):
        from agent.profiler import _entity_key_by_table
        self.assertEqual(_entity_key_by_table(["orderId"], "public.orders"), "orderId")
        self.assertEqual(_entity_key_by_table(["mission_id"], "mock_mission"), "mission_id")


if __name__ == "__main__":
    unittest.main()
