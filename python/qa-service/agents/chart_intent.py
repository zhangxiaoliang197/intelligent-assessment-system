"""图表意图识别：判断问题是否要求可视化，并解析用户点名的图表类型。

两个工作流（langgraph_workflow / react_workflow）共用，避免规则分叉。
"""
from __future__ import annotations

from typing import Any

CHART_WORDS = (
    "柱状图", "柱形图", "柱型图", "条形图", "饼图", "饼状图", "环形图",
    "折线图", "趋势图", "曲线图", "雷达图", "雷达对比", "图表", "可视化", "画个图", "画图",
)


def wants_chart(question: str) -> bool:
    text = str(question or "")
    return any(word in text for word in CHART_WORDS)


def explicit_viz_type(question: str) -> str:
    """解析用户点名的图表类型；未点名返回空串。

    注意：只用"雷达图/雷达对比"等完整词匹配，不用裸"雷达"，
    避免"雷达站""雷达兵"等军事实体名被误判为图表意图。
    """
    text = str(question or "")
    if any(w in text for w in ("雷达图", "雷达对比")):
        return "radar"
    if any(w in text for w in ("饼图", "饼状图", "环形图")):
        return "pie"
    if any(w in text for w in ("折线", "趋势", "走势", "曲线")):
        return "line"
    if any(w in text for w in ("柱状", "柱形", "柱型", "条形", "柱")):
        return "bar"
    return ""


def ensure_chart_fields(config: dict | None, rows: list, viz_type: str) -> dict[str, Any]:
    """强制图表类型时补齐 xAxis/yAxis，避免前端拿不到字段名。"""
    result = dict(config or {})
    if rows and isinstance(rows[0], dict):
        keys = list(rows[0].keys())
        numeric = [
            key for key in keys
            if all(
                isinstance(r.get(key), (int, float))
                or str(r.get(key, "")).replace(".", "", 1).isdigit()
                for r in rows[:5]
            )
        ]
        result.setdefault("xAxis", keys[0])
        if not result.get("yAxis"):
            result["yAxis"] = numeric[:2] or keys[1:2]
    result["vizType"] = viz_type
    result.setdefault("chartTitle", "结果可视化")
    return result
