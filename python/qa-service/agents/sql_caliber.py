"""
文件定位：qa-service agents 层的 SQL 统计口径工具模块。
作用：
    1. 从数据集描述文本中提取「口径:」声明，供评估分析与专题定制的表结构上下文统一渲染；
    2. 解析口径声明中的「必须过滤 列=值」「禁止过滤 列」规则，提供通用的 SQL 口径校验；
    3. 规则完全由数据集描述文本驱动，不对具体表名、字段名或数据集做硬编码。
"""
from __future__ import annotations

import re
from typing import Iterable

# 口径句：位于描述开头或句号／分号之后，形如「统计口径：……」或「口径：……」，到句号或换行结束
_CALIBER_SENTENCE_RE = re.compile(r"(?:^|[。；;\n])\s*((?:统计)?口径[:：]\s*[^。\n]+)")
_CALIBER_PREFIX_RE = re.compile(r"^\s*(?:统计)?口径[:：]\s*")
_REQUIRED_RE = re.compile(
    r"必须过滤\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|＝)\s*([^\s，,；;。）)]+)"
)
_FORBIDDEN_RE = re.compile(r"禁止过滤\s*([A-Za-z_][A-Za-z0-9_]*)")
_AGG_RE = re.compile(r"\b(SUM|AVG|COUNT|MIN|MAX)\s*\(", re.IGNORECASE)


def split_description(description: object) -> tuple[str, str]:
    """把数据集描述拆成「不含口径句的描述」与「口径正文」。

    Args:
        description: 数据集描述原文。

    Returns:
        (clean_desc, caliber_body)：无口径声明时第二项为空串。
    """
    text = str(description or "")
    match = _CALIBER_SENTENCE_RE.search(text)
    if not match:
        return text, ""
    body = _CALIBER_PREFIX_RE.sub("", match.group(1)).strip()
    clean = (text[: match.start(1)] + text[match.end(1):])
    clean = re.sub(r"[。；;]\s*(?=[。；;]|$)", "", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean, body


def extract_caliber_text(description: object, max_chars: int = 400) -> str:
    """提取口径正文并按预算截断，空描述或无声明的数据集返回空串。"""
    _, body = split_description(description)
    if not body:
        return ""
    limit = max(20, int(max_chars))
    return body if len(body) <= limit else body[:limit].rstrip() + "…"


def render_caliber_block(description: object, max_chars: int = 400) -> str:
    """渲染供表结构上下文展示的口径行；无口径声明时返回空串。"""
    body = extract_caliber_text(description, max_chars=max_chars)
    if not body:
        return ""
    return f"\n口径: {body}"


def parse_caliber_rules(description: object) -> dict[str, list]:
    """解析口径声明中的机器可校验规则。

    Returns:
        {"required_filters": [(列名, 取值)], "forbidden_filters": [列名]}；
        数据集未声明口径时返回空规则。
    """
    body = extract_caliber_text(description, max_chars=2000)
    if not body:
        return {"required_filters": [], "forbidden_filters": []}
    required: list[tuple[str, str]] = []
    for match in _REQUIRED_RE.finditer(body):
        value = match.group(2).strip().strip("'\"`")
        pair = (match.group(1), value)
        if pair not in required:
            required.append(pair)
    forbidden: list[str] = []
    for match in _FORBIDDEN_RE.finditer(body):
        name = match.group(1)
        if name not in forbidden:
            forbidden.append(name)
    return {"required_filters": required, "forbidden_filters": forbidden}


def _column_ref(column: str) -> str:
    """构造可匹配别名前缀与引号包裹的列引用片段。"""
    return r"[`\"']?" + re.escape(column) + r"[`\"']?"


def _required_filter_pattern(column: str, value: str) -> re.Pattern[str]:
    """匹配「列 = 值」或「列 IN (值)」两种等价的过滤写法。"""
    col = _column_ref(column)
    val = re.escape(str(value))
    quoted_val = r"[\"']?" + val + r"[\"']?(?![0-9A-Za-z_])"
    return re.compile(
        rf"{col}\s*(?:(?:=|＝)\s*{quoted_val}|IN\s*\(\s*{quoted_val}\s*\))",
        re.IGNORECASE,
    )


def _forbidden_filter_pattern(column: str) -> re.Pattern[str]:
    """匹配把禁止列当作过滤条件的写法（= / IN），不匹配 SELECT 列表中的普通引用。"""
    col = _column_ref(column)
    return re.compile(rf"{col}\s*(?:=|＝|IN\s*\()", re.IGNORECASE)


def _table_referenced(sql: str, table_name: str) -> bool:
    """判断 SQL 是否引用了指定物理表。"""
    if not table_name:
        return False
    return re.search(
        rf"(?<![A-Za-z0-9_]){re.escape(table_name)}(?![A-Za-z0-9_])",
        sql,
        re.IGNORECASE,
    ) is not None


def validate_sql_caliber(sql: str, tables: Iterable[tuple[str, str]]) -> tuple[bool, str]:
    """按数据集口径声明校验 SQL 是否满足必选过滤与禁用过滤。

    Args:
        sql: 待校验的只读 SQL。
        tables: (物理表名, 数据集描述) 列表，来自当前表结构上下文。

    Returns:
        (是否通过, 中文错误信息)。无口径声明或未引用该表时放行（fail-open）。
    """
    text = str(sql or "")
    if not text:
        return True, ""
    has_agg = bool(_AGG_RE.search(text))
    problems: list[str] = []
    for table_name, description in tables or []:
        rules = parse_caliber_rules(description)
        if not rules["required_filters"] and not rules["forbidden_filters"]:
            continue
        if not _table_referenced(text, str(table_name or "")):
            continue
        if rules["required_filters"] and has_agg:
            for column, value in rules["required_filters"]:
                if not _required_filter_pattern(column, value).search(text):
                    problems.append(f"口径要求必须过滤 {column} = {value}，但 SQL 中未出现该过滤条件")
        for column in rules["forbidden_filters"]:
            if _forbidden_filter_pattern(column).search(text):
                problems.append(f"口径声明 {column} 不得作为过滤条件，但 SQL 中出现了该列过滤")
    if problems:
        unique = list(dict.fromkeys(problems))
        return False, "统计口径校验未通过：" + "；".join(unique)
    return True, ""
