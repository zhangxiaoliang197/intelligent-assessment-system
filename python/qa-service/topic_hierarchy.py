"""文件定位：qa-service 专题定制的层级展开结果契约解析与归一化模块。

作用：
    1. 解析并校验层级 SQL 返回的父子两层结果（父级维度列、子级维度列、隐藏层级列 __expand_level）；
    2. 生成前端展开按钮所需的 querySpec.expandable 配置，并隐藏辅助列，避免污染图表列；
    3. 为生成、刷新、自定义 SQL 保存等链路提供统一的层级结果处理入口，代码不硬编码具体业务表名/字段名。
"""
from __future__ import annotations

from typing import Any

# 层级 SQL 必须输出的固定保留列：0=父级汇总行，1=子级明细行
EXPAND_LEVEL_COLUMN = "__expand_level"
# 支持层级展开的图表模板：柱状图、横向柱状图、饼图、表格
SUPPORTED_EXPAND_TEMPLATES = {"bar", "bar_h", "pie", "table"}
# 层级 SQL 结构约定提示词（由生成/刷新链路注入，不包含任何具体表名或字段名）
EXPAND_SQL_CONTRACT = (
    "用户明确要求卡片支持展开查看子级，SQL 需同时返回父级汇总行与子级明细行，且保持简洁（避免冗余 CTE、重复子查询和注释）："
    "第 1 个维度列为父级维度，第 2 个维度列为子级维度，并额外输出固定列 "
    f"`{EXPAND_LEVEL_COLUMN}`：父级行取 0 且子级列为 NULL，子级行取 1 且父子列均非空；"
    "父子两层指标列名、顺序一致；比值类指标分别按父子各自分子分母计算，禁止子级比率相加；"
    "父级行必须覆盖所有有子级的父级；"
    "多表连接或子查询中同名列必须用表别名限定，避免列歧义；优先用简洁的 UNION ALL 组合两段聚合。"
)


def _is_number(value: Any) -> bool:
    """判断值是否为可比较的数值（排除布尔与空值）。"""
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    try:
        float(str(value).strip())
        return True
    except (TypeError, ValueError):
        return False


def _is_blank(value: Any) -> bool:
    """判断值是否为空（None 或空字符串）。"""
    return value is None or (isinstance(value, str) and not value.strip())


def _row_level(row: dict[str, Any], level_field: str) -> int | None:
    """读取行层级：合法取值仅 0/1，其余返回 None。"""
    if level_field not in row:
        return None
    raw = row.get(level_field)
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return None
    return value if value in (0, 1) else None


def _display_value(value: Any) -> str:
    """把维度值转为用于分组/展示的字符串。"""
    return "" if value is None else str(value).strip()


def parse_hierarchy_rows(
    raw_rows: list[dict[str, Any]] | None,
    columns: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """校验并解析层级 SQL 的原始结果。

    Args:
        raw_rows: SQL 查询返回的原始行列表。
        columns: 结果列顺序，缺省时取首行键顺序。

    Returns:
        (hierarchy, error):
        - hierarchy 合法时返回包含 config、displayColumns、parentRows、allRows 等信息的字典；
        - 不合法时返回 (None, 中文错误原因)，供生成重试反馈与降级使用。
    """
    rows = [dict(row) for row in (raw_rows or []) if isinstance(row, dict)]
    if not rows:
        return None, "查询结果为空，无法识别层级"
    cols = [str(c) for c in (columns or list(rows[0].keys()))]
    if EXPAND_LEVEL_COLUMN not in cols:
        return None, f"缺少层级标记列 {EXPAND_LEVEL_COLUMN}"
    # 数值列（指标列）不参与父子维度列识别；层级列本身排除
    candidate_cols = [c for c in cols if c != EXPAND_LEVEL_COLUMN]
    numeric_cols: list[str] = []
    sample = rows[: min(len(rows), 500)]
    for col in candidate_cols:
        vals = [r.get(col) for r in sample if not _is_blank(r.get(col))]
        if vals and all(_is_number(v) for v in vals):
            numeric_cols.append(col)
    text_cols = [c for c in candidate_cols if c not in numeric_cols]
    if len(text_cols) < 2:
        return None, "需要至少两个文本维度列分别表示父级维度与子级维度"
    parent_field, child_field = text_cols[0], text_cols[1]

    parent_rows: list[dict[str, Any]] = []
    child_rows: list[dict[str, Any]] = []
    parent_keys: set[str] = set()
    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    for idx, row in enumerate(rows, start=1):
        level = _row_level(row, EXPAND_LEVEL_COLUMN)
        if level is None:
            return None, f"第 {idx} 行的 {EXPAND_LEVEL_COLUMN} 不是 0 或 1"
        parent_value = _display_value(row.get(parent_field))
        child_value = _display_value(row.get(child_field))
        if not parent_value:
            return None, f"第 {idx} 行缺少父级维度 {parent_field} 的取值"
        if level == 0:
            if not _is_blank(row.get(child_field)):
                return None, f"第 {idx} 行是父级行，但子级维度 {child_field} 必须为 NULL"
            if parent_value in parent_keys:
                return None, f"父级维度取值重复：{parent_value}"
            parent_keys.add(parent_value)
            parent_rows.append(row)
        else:
            if not child_value:
                return None, f"第 {idx} 行是子级行，但缺少子级维度 {child_field} 的取值"
            child_rows.append(row)
            children_by_parent.setdefault(parent_value, []).append(row)
    if not parent_rows:
        return None, "缺少父级汇总行（__expand_level=0）"
    if not child_rows:
        return None, "缺少子级明细行（__expand_level=1）"
    orphan = sorted(set(children_by_parent.keys()) - parent_keys)
    if orphan:
        return None, f"子级行缺少对应的父级汇总行：{'、'.join(orphan[:5])}"
    no_child_parents = [k for k in parent_keys if not children_by_parent.get(k)]
    if len(no_child_parents) == len(parent_keys):
        return None, "所有父级都没有子级行，无法形成可展开层级"

    level_field = EXPAND_LEVEL_COLUMN
    display_columns = [c for c in candidate_cols if c != child_field]
    config = {
        "enabled": True,
        "parentField": parent_field,
        "childField": child_field,
        "levelField": level_field,
        "defaultExpanded": False,
    }
    return {
        "config": config,
        "columns": cols,
        "displayColumns": display_columns,
        "parentField": parent_field,
        "childField": child_field,
        "levelField": level_field,
        "parentRows": parent_rows,
        "allRows": rows,
        "childrenByParent": children_by_parent,
        "parentKeys": list(parent_keys),
        "hasHierarchy": bool(children_by_parent),
    }, ""


def prepare_inference_rows(hierarchy: dict[str, Any] | None, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """构造结果推断用的父级行：去掉子级列与层级列，避免干扰数值/横轴列识别。"""
    if not hierarchy:
        return raw_rows
    parent_field = hierarchy.get("parentField", "")
    child_field = hierarchy.get("childField", "")
    level_field = hierarchy.get("levelField", EXPAND_LEVEL_COLUMN)
    out: list[dict[str, Any]] = []
    for row in hierarchy.get("parentRows") or []:
        out.append({
            str(k): v for k, v in row.items()
            if k not in (child_field, level_field)
        })
    if out:
        return out
    # 兜底：无父级行时返回空
    return []


def apply_hierarchy_to_result(
    result: dict[str, Any],
    hierarchy: dict[str, Any] | None,
    raw_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """把完整父子行与展示列写回推断后的结果结构，并附带 expandable 配置。"""
    out = dict(result)
    if not hierarchy:
        out.pop("expandable", None)
        return out
    config = dict(hierarchy.get("config") or {})
    out["rows"] = [dict(row) for row in raw_rows if isinstance(row, dict)]
    out["columns"] = list(hierarchy.get("displayColumns") or [])
    out["x_field"] = hierarchy.get("parentField") or out.get("x_field") or ""
    out["row_count"] = len(out["rows"])
    out["expandable"] = config
    return out


def strip_expand_helpers(raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """降级为普通卡片时移除层级标记列，避免辅助列进入图表指标。"""
    out: list[dict[str, Any]] = []
    for row in raw_rows or []:
        if not isinstance(row, dict):
            continue
        out.append({k: v for k, v in row.items() if k != EXPAND_LEVEL_COLUMN})
    return out


CHART_TEMPLATE_LABELS = {
    "bar": "柱状图",
    "bar_h": "横向柱状图",
    "bar_multi": "多柱柱状图",
    "bar_stack": "堆叠柱状图",
    "combo": "柱线组合图",
    "line": "折线图",
    "pie": "饼图",
    "radar": "雷达图",
    "scatter": "散点图",
    "metric": "指标卡",
    "map": "地图",
    "summary": "文字总结",
}


def coerce_supported_template(template: str) -> tuple[str, str]:
    """把不支持展开的图表模板降级为支持展开的模板。

    Returns:
        (final_template, hint)；模板本身已支持时 hint 为空。
    """
    if template in SUPPORTED_EXPAND_TEMPLATES:
        return template, ""
    target = "bar_h" if template in (
        "bar", "line", "pie", "radar", "metric", "summary",
        "bar_multi", "bar_stack", "combo", "scatter",
    ) else "table"
    if template == "map":
        target = "table"
    label = CHART_TEMPLATE_LABELS.get(template, template or "未知")
    return target, f"当前图表类型（{label}）不支持层级展开，已改用{('横向柱状图' if target == 'bar_h' else '表格')}展示"


def expand_row_limit(base_limit: int) -> int:
    """展开场景的有效行数上限：至少覆盖配置的展开行数预算。"""
    try:
        import topic_config
        budget = int(topic_config.TOPIC_EXPAND_MAX_ROWS)
    except Exception:  # noqa: BLE001
        budget = 1000
    return max(int(base_limit or 0), max(1, budget))
