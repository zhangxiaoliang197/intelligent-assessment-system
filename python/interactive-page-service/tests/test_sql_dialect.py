"""SQL 方言适配层单测。

定位：锁定「引用符 / 行数限制 / 时间桶 / 未知降级 / 实体白名单注入」的跨库行为，
防止后续改动重新引入 MySQL 专用写法（反引号、LIMIT、GROUP BY 序号）。
作用：换库止损的回归基线；新增方言时只需在本文件补一行能力断言。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from agent import sql_dialect
from agent.researcher import _inject_scope_where, build_timeseries_sql


class ResolveTest(unittest.TestCase):
    """方言解析：产品名优先、类型别名、JDBC URL、未知不猜。"""

    def test_type_aliases(self):
        cases = {
            "MySQL": "mysql",
            "mariadb": "mysql",
            "postgres": "postgresql",
            "达梦数据库v8": "dm",
            "dm8": "dm",
            "sql server": "sqlserver",
            "H2": "h2",
        }
        for raw, expected in cases.items():
            self.assertEqual(sql_dialect.resolve_name(raw), expected, raw)

    def test_product_name_wins_over_driver_id(self):
        self.assertEqual(
            sql_dialect.resolve_name("custom-driver", "", "PostgreSQL 15.4"),
            "postgresql")

    def test_jdbc_url_inference(self):
        self.assertEqual(
            sql_dialect.resolve_name("", "jdbc:postgresql://h:5432/db"),
            "postgresql")
        self.assertEqual(
            sql_dialect.resolve_name("", "jdbc:dm://h:5236/db"),
            "dm")

    def test_unknown_not_guessed_as_mysql(self):
        self.assertEqual(sql_dialect.resolve_name("kingbase8"), "unknown")
        self.assertTrue(sql_dialect.get("unknown").is_unknown)

    def test_env_alias_registration(self):
        """IPAGE_DIALECT_ALIASES 登记的驱动名可零改码识别为已知方言。"""
        original = dict(config.IPAGE_DIALECT_ALIASES)
        try:
            config.IPAGE_DIALECT_ALIASES["kingbase8"] = "postgresql"
            self.assertEqual(sql_dialect.resolve_name("kingbase8"), "postgresql")
        finally:
            config.IPAGE_DIALECT_ALIASES.clear()
            config.IPAGE_DIALECT_ALIASES.update(original)


class QuoteTest(unittest.TestCase):
    """标识符引用：中文/分段名/未知方言裸标识符。"""

    def test_quote_by_dialect(self):
        self.assertEqual(sql_dialect.get("mysql").quote("记录时间"), "`记录时间`")
        self.assertEqual(sql_dialect.get("postgresql").quote("记录时间"), '"记录时间"')
        self.assertEqual(sql_dialect.get("sqlserver").quote("Orders"), "[Orders]")

    def test_quote_dotted_name(self):
        self.assertEqual(sql_dialect.get("sqlserver").quote("dbo.Orders"),
                         "[dbo].[Orders]")
        self.assertEqual(sql_dialect.get("postgresql").quote("public.orders"),
                         '"public"."orders"')

    def test_unknown_uses_bare_identifier(self):
        """未知方言不猜引用符：MySQL 默认把双引号当字符串，猜错会静默改变语义。"""
        self.assertEqual(sql_dialect.get("unknown").quote("记录时间"), "记录时间")


class LimitTest(unittest.TestCase):
    """行数限制：各方言语法 + 未知方言不追加。"""

    SQL = "SELECT a FROM t"

    def test_limit_clause_dialects(self):
        for name in ("mysql", "postgresql", "h2", "dm"):
            sql, applied = sql_dialect.get(name).wrap_limit(self.SQL, 10)
            self.assertTrue(applied, name)
            self.assertIn("LIMIT 10", sql, name)

    def test_oracle_rownum(self):
        sql, applied = sql_dialect.get("oracle").wrap_limit(self.SQL, 10)
        self.assertTrue(applied)
        self.assertIn("ROWNUM <= 10", sql)

    def test_sqlserver_top_and_offset(self):
        sql, _ = sql_dialect.get("sqlserver").wrap_limit(self.SQL, 10)
        self.assertIn("SELECT TOP (10)", sql)
        ordered, _ = sql_dialect.get("sqlserver").wrap_limit(
            "SELECT a FROM t ORDER BY a", 10)
        self.assertIn("OFFSET 0 ROWS FETCH NEXT 10 ROWS ONLY", ordered)

    def test_unknown_not_appended(self):
        sql, applied = sql_dialect.get("unknown").wrap_limit(self.SQL, 10)
        self.assertFalse(applied)
        self.assertEqual(sql, self.SQL)

    def test_existing_limit_not_duplicated(self):
        sql, applied = sql_dialect.get("mysql").wrap_limit("SELECT a FROM t LIMIT 5", 10)
        self.assertTrue(applied)
        self.assertEqual(sql, "SELECT a FROM t LIMIT 5")


class BucketTest(unittest.TestCase):
    """时间桶：已知方言可生成，未知方言返回 None。"""

    def test_known_dialects(self):
        col = '"记录时间"'
        for name in ("mysql", "postgresql", "h2", "dm", "oracle", "sqlserver"):
            expr = sql_dialect.get(name).bucket_expr(col, 300)
            self.assertTrue(expr, name)

    def test_unknown_returns_none(self):
        self.assertIsNone(sql_dialect.get("unknown").bucket_expr("记录时间", 300))


class ScopeInjectionTest(unittest.TestCase):
    """实体白名单注入：列名按方言引用，未知方言不出现反引号。"""

    SCOPE = {"机型": {"侦察机"}}

    def test_postgresql_no_backtick(self):
        sql = _inject_scope_where("SELECT * FROM t", self.SCOPE, "postgresql")
        self.assertIn('"机型" IN (\'侦察机\')', sql)
        self.assertNotIn("`", sql)

    def test_mysql_uses_backtick(self):
        sql = _inject_scope_where("SELECT * FROM t", self.SCOPE, "mysql")
        self.assertIn("`机型` IN ('侦察机')", sql)


class TimeseriesSqlTest(unittest.TestCase):
    """时序 SQL：表名引用 + 显式分组表达式。"""

    COLUMNS = ["记录时间", "机型", "数量"]

    def test_postgresql_sql_shape(self):
        sql = build_timeseries_sql(
            "postgresql", "public.track_point", self.COLUMNS, "记录时间", 300,
            ["机型"], {"agg": "count"}, {})
        self.assertIn('FROM "public"."track_point"', sql)
        self.assertIn('GROUP BY to_char', sql)
        self.assertIn('"bucketKey"', sql)
        self.assertIn('"value"', sql)


if __name__ == "__main__":
    unittest.main()
