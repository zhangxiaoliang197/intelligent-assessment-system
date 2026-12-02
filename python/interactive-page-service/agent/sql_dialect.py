"""SQL 方言适配层 —— 全服务唯一的方言能力来源。

定位：把「标识符引用 / 行数限制 / 时间桶表达式 / 方言识别」收敛到一处，
任何拼 SQL 的模块（profiler / researcher / dimension_graph / entity_filter）
只能通过本模块获取能力，禁止各自写反引号、`LIMIT` 或日期函数。

作用：换库时行为可预测 ——
1. 已知方言按能力矩阵生成（mysql / postgresql / h2 / dm / oracle / sqlserver）；
2. 未知方言显式降级：裸标识符、不追加行数限制、时间桶返回 None（调用方降级为普通聚合），
   不再「静默按 MySQL 生成一段看似成功但结果错误的 SQL」；
3. 新数据库类型通过环境变量别名（IPAGE_DIALECT_ALIASES）登记，无需改代码。
"""
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import config

logger = logging.getLogger("ipage-service")

# 引用风格
QUOTE_BACKTICK = "backtick"
QUOTE_DOUBLE = "double"
QUOTE_BRACKET = "bracket"
QUOTE_NONE = "none"

# 行数限制风格
LIMIT_CLAUSE = "limit"      # ... LIMIT n
LIMIT_ROWNUM = "rownum"     # 子查询 + WHERE ROWNUM <= n
LIMIT_TOP = "top"           # TOP(n) 或 OFFSET/FETCH

# 安全标识符（与维度图同口径：字母/数字/下划线/$/中文）
_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_一-龥][A-Za-z0-9_$一-龥]*$")
_HAS_LIMIT_RE = re.compile(r"\blimit\s+\d+", re.IGNORECASE)
_HAS_TOP_RE = re.compile(r"\btop\s*\(?\s*\d+|\bfetch\s+(?:first|next)\b", re.IGNORECASE)
_HAS_ROWNUM_RE = re.compile(r"\brownum\b|\bfetch\s+(?:first|next)\b", re.IGNORECASE)

# 方言名 → 规格（只登记已知方言；新增走别名配置）
_SPECS: Dict[str, "DialectSpec"] = {}

# 类型名/驱动名别名（小写比较）；值必须是 _SPECS 的键
_TYPE_ALIASES: Dict[str, str] = {
    "mysql": "mysql", "mysql5": "mysql", "mysql8": "mysql", "mariadb": "mysql",
    "postgres": "postgresql", "postgresql": "postgresql", "pg": "postgresql",
    "h2": "h2",
    "dm": "dm", "dm8": "dm", "达梦": "dm", "达梦数据库v8": "dm", "dameng": "dm",
    "oracle": "oracle", "oracle11g": "oracle", "oracle12c": "oracle",
    "sql server": "sqlserver", "sqlserver": "sqlserver", "mssql": "sqlserver",
    "microsoft sql server": "sqlserver",
}

# JDBC URL 前缀 → 方言名（admin 的 driver.urlTemplate 为 jdbc:... 形式）
_JDBC_ALIASES: Dict[str, str] = {
    "jdbc:mysql": "mysql", "jdbc:mariadb": "mysql",
    "jdbc:postgresql": "postgresql", "jdbc:kingbase8": "postgresql",
    "jdbc:opengauss": "postgresql", "jdbc:gaussdb": "postgresql",
    "jdbc:h2": "h2",
    "jdbc:dm": "dm",
    "jdbc:oracle": "oracle",
    "jdbc:sqlserver": "sqlserver", "jdbc:microsoft:sqlserver": "sqlserver",
}

# JDBC 数据库产品名（DatabaseMetaData.getDatabaseProductName）→ 方言名
_PRODUCT_MARKERS = (
    ("mariadb", "mysql"), ("mysql", "mysql"),
    ("postgresql", "postgresql"), ("kingbase", "postgresql"), ("opengauss", "postgresql"),
    ("h2", "h2"),
    ("dm dbms", "dm"), ("dameng", "dm"), ("达梦", "dm"),
    ("oracle", "oracle"),
    ("sql server", "sqlserver"), ("microsoft", "sqlserver"),
)


def _norm(value: Any) -> str:
    """归一化类型名：去空白、转小写、下划线转空格。"""
    return str(value or "").strip().lower().replace("_", " ")


@dataclass(frozen=True)
class DialectSpec:
    """单种方言的能力描述（引用/限制/时间桶）。"""

    name: str
    quote_style: str = QUOTE_DOUBLE
    limit_style: str = LIMIT_CLAUSE
    supports_limit: bool = True

    @property
    def is_unknown(self) -> bool:
        """是否为「未识别」方言（此时不猜语法）。"""
        return self.name == "unknown"

    # ── 标识符引用 ──────────────────────────────────────────────

    def quote(self, identifier: str) -> str:
        """按方言引用标识符；支持 schema.table / dbo.table 逐段引用。

        未知方言返回裸标识符：宁可让数据库在混合大小写/保留字上报错（进入回退），
        也不猜引用符（MySQL 默认把双引号当字符串，猜错会静默改变语义）。
        """
        text = str(identifier or "").strip()
        if not text:
            return text
        if self.quote_style == QUOTE_NONE:
            return text
        return ".".join(self._quote_one(part.strip()) for part in text.split("."))

    def _quote_one(self, part: str) -> str:
        """引用单个标识符段（仅接受安全标识符，其余原样返回由数据库判错）。"""
        if not part or not _SAFE_IDENT_RE.match(part):
            return part
        if self.quote_style == QUOTE_BACKTICK:
            return "`" + part.replace("`", "``") + "`"
        if self.quote_style == QUOTE_BRACKET:
            return "[" + part.replace("]", "]]") + "]"
        return '"' + part.replace('"', '""') + '"'

    # ── 行数限制 ────────────────────────────────────────────────

    def has_limit(self, sql: str) -> bool:
        """SQL 是否已带行数限制（避免重复追加）。"""
        if self.limit_style == LIMIT_ROWNUM:
            return bool(_HAS_ROWNUM_RE.search(sql))
        if self.limit_style == LIMIT_TOP:
            return bool(_HAS_TOP_RE.search(sql))
        return bool(_HAS_LIMIT_RE.search(sql))

    def wrap_limit(self, sql: str, rows: int) -> Tuple[str, bool]:
        """追加行数限制，返回 (sql, 是否生效)。

        未知方言不追加并返回 False，调用方据此写 SQL 日志与告警。
        """
        statement = str(sql or "").rstrip().rstrip(";")
        if not statement or not self.supports_limit or rows <= 0:
            return statement, False
        if self.has_limit(statement):
            return statement, True
        limit = int(rows)
        if self.limit_style == LIMIT_ROWNUM:
            # 外层 ROWNUM 在内层排序完成后生效，兼容 11g/12c
            return f"SELECT * FROM ({statement}) WHERE ROWNUM <= {limit}", True
        if self.limit_style == LIMIT_TOP:
            if re.search(r"\border\s+by\b", statement, re.IGNORECASE):
                return f"{statement} OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY", True
            return f"SELECT TOP ({limit}) * FROM ({statement}) AS _limited", True
        return f"{statement} LIMIT {limit}", True

    # ── 时间桶 ──────────────────────────────────────────────────

    def bucket_expr(self, column_sql: str, step_seconds: int) -> Optional[str]:
        """时间桶表达式（字符串形式的桶起点 YYYY-MM-DD HH:MM:SS）。

        未知方言返回 None，调用方据此把时序子问题降级为普通聚合。
        """
        col = str(column_sql or "")
        step = int(step_seconds or 0)
        if not col or step <= 0 or self.is_unknown:
            return None
        if self.name == "sqlserver":
            if step >= 86400:
                return f"CONVERT(varchar(10), {col}, 120) + ' 00:00:00'"
            if step >= 3600:
                return f"CONVERT(varchar(13), {col}, 120) + ':00:00'"
            return f"CONVERT(varchar(16), {col}, 120) + ':00'"
        if self.name in ("dm", "oracle"):
            if step >= 86400:
                return f"TO_CHAR(TRUNC({col}), 'YYYY-MM-DD 00:00:00')"
            if step >= 3600:
                return f"TO_CHAR(TRUNC({col}, 'HH24'), 'YYYY-MM-DD HH24:00:00')"
            return f"TO_CHAR(TRUNC({col}, 'MI'), 'YYYY-MM-DD HH24:MI:00')"
        if self.name == "postgresql":
            if step < 3600:
                minutes = step // 60
                base = (f"date_trunc('hour', {col}) + "
                        f"(floor(extract(minute from {col})/{minutes}) * interval '{minutes} minute')")
                return f"to_char({base}, 'YYYY-MM-DD HH24:MI:00')"
            if step == 3600:
                return f"to_char({col}, 'YYYY-MM-DD HH24:00:00')"
            if step >= 86400:
                return f"to_char({col}, 'YYYY-MM-DD 00:00:00')"
            hours = step // 3600
            base = (f"date_trunc('day', {col}) + "
                    f"(floor(extract(hour from {col})/{hours}) * interval '{hours} hour')")
            return f"to_char({base}, 'YYYY-MM-DD HH24:MI:00')"
        if self.name == "h2":
            if step < 3600:
                base = (f"DATEADD(MINUTE, -(EXTRACT(MINUTE FROM {col}) % {step // 60}), {col})")
                return f"FORMATDATETIME({base}, 'yyyy-MM-dd HH:mm:00')"
            if step == 3600:
                return f"FORMATDATETIME({col}, 'yyyy-MM-dd HH:00:00')"
            if step >= 86400:
                return f"FORMATDATETIME({col}, 'yyyy-MM-dd 00:00:00')"
            hours = step // 3600
            base = f"DATEADD(HOUR, -(EXTRACT(HOUR FROM {col}) % {hours}), {col})"
            return f"FORMATDATETIME({base}, 'yyyy-MM-dd HH:mm:00')"
        if self.name == "mysql":
            if step < 3600:
                expr = f"DATE_ADD({col}, INTERVAL -(MINUTE({col}) % {step // 60}) MINUTE)"
                return f"DATE_FORMAT({expr}, '%Y-%m-%d %H:%i:00')"
            if step == 3600:
                return f"DATE_FORMAT({col}, '%Y-%m-%d %H:00:00')"
            if step >= 86400:
                return f"DATE_FORMAT({col}, '%Y-%m-%d 00:00:00')"
            hours = step // 3600
            expr = f"DATE_ADD({col}, INTERVAL -(HOUR({col}) % {hours}) HOUR)"
            return f"DATE_FORMAT({expr}, '%Y-%m-%d %H:%i:00')"
        return None


# ── 规格注册 ────────────────────────────────────────────────────

def _register(spec: DialectSpec) -> None:
    _SPECS[spec.name] = spec


_register(DialectSpec("mysql", QUOTE_BACKTICK, LIMIT_CLAUSE))
_register(DialectSpec("postgresql", QUOTE_DOUBLE, LIMIT_CLAUSE))
_register(DialectSpec("h2", QUOTE_DOUBLE, LIMIT_CLAUSE))
_register(DialectSpec("dm", QUOTE_DOUBLE, LIMIT_CLAUSE))
_register(DialectSpec("oracle", QUOTE_DOUBLE, LIMIT_ROWNUM))
_register(DialectSpec("sqlserver", QUOTE_BRACKET, LIMIT_TOP))
_register(DialectSpec("unknown", QUOTE_NONE, LIMIT_CLAUSE, supports_limit=False))


# ── 解析 ────────────────────────────────────────────────────────

def normalize_name(value: Any) -> str:
    """类型名/方言名 → 注册键；未命中返回空串（由调用方决定 unknown）。"""
    key = _norm(value)
    if not key:
        return ""
    if key in _SPECS:
        return key
    # 环境变量别名优先于内置映射（内网特殊驱动可零改码适配）
    alias = config.IPAGE_DIALECT_ALIASES.get(key) or _TYPE_ALIASES.get(key)
    if not alias:
        return ""
    if alias in _SPECS:
        return alias
    # 允许一级间接（如 kingbase8 → postgres → postgresql）
    indirect = _TYPE_ALIASES.get(alias)
    return indirect if indirect in _SPECS else ""


def _from_product_name(product_name: Any) -> str:
    """JDBC 数据库产品名 → 方言名（productName 比驱动 id 更接近真实库）。"""
    text = _norm(product_name)
    if not text:
        return ""
    for marker, name in _PRODUCT_MARKERS:
        if marker in text:
            return name
    return ""


def _from_url_template(url_template: Any) -> str:
    """JDBC URL 模板 → 方言名（最长前缀优先）。"""
    text = _norm(url_template)
    if not text:
        return ""
    for prefix in sorted(_JDBC_ALIASES, key=len, reverse=True):
        if text.startswith(prefix):
            return _JDBC_ALIASES[prefix]
    return ""


def resolve(db_type: Any = "", url_template: Any = "", product_name: Any = "") -> DialectSpec:
    """按「产品名 → 类型名 → JDBC URL」优先级解析方言。

    Args:
        db_type: admin 配置的数据源类型/驱动 id（可能是自定义名称）
        url_template: JDBC URL 模板（不含账号密码），用于反推方言
        product_name: JDBC 数据库产品名（来自结构接口的 databaseProductName）

    Returns:
        已知方言返回对应规格；全部未命中返回 unknown（显式降级，不猜 MySQL）。
    """
    for name in (_from_product_name(product_name),
                 normalize_name(db_type),
                 _from_url_template(url_template)):
        if name and name in _SPECS:
            return _SPECS[name]
    return _SPECS["unknown"]


def get(name: Any) -> DialectSpec:
    """按方言名取规格（未知/空一律返回 unknown）。"""
    key = str(name or "").strip().lower()
    return _SPECS.get(key) or _SPECS["unknown"]


def resolve_name(db_type: Any = "", url_template: Any = "",
                 product_name: Any = "") -> str:
    """解析并返回方言名（供写入画像/缓存）。"""
    return resolve(db_type, url_template, product_name).name
