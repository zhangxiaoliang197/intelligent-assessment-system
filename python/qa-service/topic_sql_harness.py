"""文件定位：qa-service 专题定制模块的 SQL 生成与刷新 Harness。

作用：
    1. 事实接地：汇总候选表的真实枚举取值集合，供 SQL 生成提示词注入（FactSheet）；
    2. 校验反馈：把 topic_sql_validator 的结构化问题格式化为带事实证据的修复提示；
    3. 执行诊断：0 行结果时回查 WHERE 条件列在数据库中的真实取值，生成修复证据；
    4. 为生成链路（topic_api）、刷新/筛选重查链路（topic_refresh）、自定义 SQL（topic_block_detail）提供共用工具，
       避免各链路重复实现重试与诊断逻辑。
"""
from __future__ import annotations

import logging
import re
from typing import Any

import topic_config
import topic_datasource as ds

logger = logging.getLogger("topic.sql_harness")


def harness_enabled() -> bool:
    """Harness 总开关（可通过 TOPIC_SQL_HARNESS_ENABLED 关闭回退旧链路）。"""
    return bool(getattr(topic_config, "TOPIC_SQL_HARNESS_ENABLED", True))


def build_fact_header() -> str:
    """生成表结构事实声明抬头，明确告知模型字段与取值均来自数据库实时读取。"""
    return (
        "【数据库事实】以下表、字段、类型与取值集合均由系统从数据库实时读取；"
        "SQL 只能使用下列表中列出的字段，WHERE/GROUP BY 中的取值必须使用标注的真实取值，"
        "禁止使用未列出的字段名或臆测取值。"
    )


def _schema_version(index: Any) -> str:
    """安全获取语义索引版本（用于枚举取值缓存键）。"""
    try:
        version_fn = getattr(index, "version", None)
        return str(version_fn()) if callable(version_fn) else ""
    except Exception:  # noqa: BLE001
        return ""


def collect_table_enum_values(
    ctx: Any,
    index: Any,
    tables: list[Any],
) -> dict[str, dict[str, list[str]]]:
    """为候选表的低基数列采样真实取值集合。

    Args:
        ctx: 数据源上下文（需可执行查询；缺少 execute 时返回空字典）。
        index: 语义索引（用于版本号缓存键）。
        tables: 待采样的候选表（按重要度排序，预算先到先得）。

    Returns:
        {表名: {字段名: [真实取值...]}}；采样失败或高基数列不包含在内。
    """
    if not harness_enabled() or not callable(getattr(ctx, "execute", None)):
        return {}
    if not tables:
        return {}
    max_columns = max(1, int(topic_config.TOPIC_SCHEMA_ENUM_MAX_COLUMNS))
    version = _schema_version(index)
    sampled = 0
    result: dict[str, dict[str, list[str]]] = {}
    for table in tables:
        table_name = str(getattr(table, "table_name", "") or "")
        if not table_name:
            continue
        for field in getattr(table, "fields", None) or []:
            if sampled >= max_columns:
                break
            if not ds.is_enum_candidate(field):
                continue
            column = str(getattr(field, "name", "") or "").strip()
            if not column:
                continue
            sampled += 1
            values = ds.enum_values_for(ctx, table_name, column, schema_version=version)
            if values:
                result.setdefault(table_name, {})[column] = values
        if sampled >= max_columns:
            break
    return result


def format_schema_issues(issues: list[dict[str, Any]]) -> str:
    """把结构校验问题格式化为给大模型的修复反馈文本。"""
    lines: list[str] = []
    for idx, issue in enumerate(issues or [], start=1):
        message = str(issue.get("message") or "").strip()
        if not message:
            code = str(issue.get("code") or "INVALID")
            message = f"{code}: 表={issue.get('table', '')} 列={issue.get('column', '')}"
        lines.append(f"{idx}. {message}")
    return "\n".join(lines)


def _sql_main_table(sql: str) -> str:
    """从 SQL 中提取主表名（FROM 后首个标识符，兼容反引号/方括号/schema 前缀）。"""
    m = re.search(r"\bFROM\s+([`\"\[\]\w.]+)", str(sql or ""), re.I)
    if not m:
        return ""
    return m.group(1).strip("`\"[] ").strip()


def _extract_where_columns(sql: str, limit: int) -> list[str]:
    """从 SQL 的字符串/数值比较条件中提取被比较的列名（最多 limit 个）。"""
    columns: list[str] = []
    text = str(sql or "")
    patterns = (
        re.compile(r"([A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*)\s*(?:=\s*|IN\s*\(\s*)'[^']*'", re.I),
        re.compile(r"([A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*)\s*(?:=\s*|IN\s*\(\s*)\d+(?:\.\d+)?", re.I),
    )
    reserved = {"WHERE", "AND", "OR", "NOT", "LIKE", "BETWEEN", "HAVING", "ON"}
    for pattern in patterns:
        for match in pattern.finditer(text):
            col = match.group(1).strip().strip("`\"[]")
            if not col or col.upper() in reserved:
                continue
            if col not in columns:
                columns.append(col)
            if len(columns) >= limit:
                return columns
    return columns


def zero_row_diagnosis(ctx: Any, sql: str) -> str:
    """0 行结果诊断：检查 WHERE 比较列在数据库中的真实取值，生成带证据的修复反馈。

    典型场景：模型把描述性中文（如红方/蓝方）写进 WHERE，而列实际存的是 red/blue；
    或臆测了编号常量。诊断把每列的真实取值回传给模型重写条件。
    """
    table = _sql_main_table(sql)
    if not table:
        return ""
    limit = max(1, int(topic_config.TOPIC_ZERO_ROW_DIAG_MAX_COLUMNS))
    columns = _extract_where_columns(sql, limit)
    if not columns:
        return ""
    lines: list[str] = []
    for col in columns:
        values = ds.sample_column_values(ctx, table, col, limit=10)
        if values:
            lines.append(f"列 {col} 实际取值：{'、'.join(values)}")
        else:
            lines.append(f"列 {col} 无数据或查询失败")
    return "；".join(lines)
