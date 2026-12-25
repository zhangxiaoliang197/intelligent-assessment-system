"""实体组过滤解析 —— 把用户问题里的“某一方/某个分组”解析为实体组 key。

定位与作用：
- 输入：用户原始问题 + `semantic_view`（含 groups 的 key/label/aliases）；
- 输出：命中的实体组 key 列表（用于 researcher 只整形该组坐标/属性）；
- 规则保守：只有问题文本明确包含某个组的标签或别名才命中，未命中返回空（展示全部），
  不做猜词、不含业务硬编码；
- 该函数是 Planner 显式 `geoGroups` 的确定性兜底，Planner 已给出时以 Planner 为准。
"""
import re
from typing import Any, Dict, List, Optional, Tuple

# 泛化分析词：即使恰好等于组别名也不触发过滤（避免“位置/轨迹/态势”等词误伤）
_STOP_GROUP_ALIASES = {
    "态势", "情况", "数据", "分析", "统计", "最近", "当前", "分布", "趋势", "整体",
    "总体", "概览", "概况", "报告", "查询", "展示", "显示", "相关", "信息", "详情",
    "明细", "记录", "活动", "任务", "事件", "时间", "区域", "位置", "范围", "能力",
    "效果", "综合", "如何", "什么", "哪些", "多少", "数量", "指标", "对比", "汇总",
    "轨迹", "航迹", "目标", "单位", "实体", "分组", "属性", "坐标", "经度", "纬度",
}


def _normalize_text(value: Any) -> str:
    """归一化匹配文本：小写、去空白。"""
    return re.sub(r"\s+", "", str(value or "").strip().lower())


def _usable_alias(alias: str) -> bool:
    """判断别名是否可作为候选匹配词。"""
    text = str(alias or "").strip()
    if not text or len(text) < 2:
        return False
    if text in _STOP_GROUP_ALIASES:
        return False
    if text.isdigit():
        return False
    return True


def _occurrences(query_low: str, token: str) -> List[Tuple[int, int]]:
    """返回 token 在归一化问题文本中的所有出现区间 [start, end)。"""
    spans: List[Tuple[int, int]] = []
    if not token:
        return spans
    start = 0
    while True:
        idx = query_low.find(token, start)
        if idx < 0:
            break
        spans.append((idx, idx + len(token)))
        start = idx + 1
    return spans


def resolve_group_filter(query: str, view: Optional[Dict[str, Any]]
                         ) -> Tuple[List[str], List[Dict[str, Any]]]:
    """从问题解析命中的实体组。

    Returns:
        (group_keys, hits_desc)
        group_keys 为空表示未指定（展示全部组）；hits_desc 用于日志与页面说明。
    """
    if not query or not isinstance(view, dict):
        return [], []
    groups = [g for g in (view.get("groups") or []) if isinstance(g, dict)]
    if len(groups) <= 1:
        return [], []
    query_low = _normalize_text(query)
    if not query_low:
        return [], []
    # 预先收集所有组的候选别名及其出现区间，用于抑制“攻击方”误命中“被攻击方”内部的情况
    candidates: List[Dict[str, Any]] = []
    for group in groups:
        key = str(group.get("key") or "").strip()
        if not key:
            continue
        raw_aliases = [group.get("key"), group.get("label"), *(group.get("aliases") or [])]
        seen = set()
        for alias in raw_aliases:
            if not _usable_alias(alias):
                continue
            norm = _normalize_text(alias)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            spans = _occurrences(query_low, norm)
            if spans:
                candidates.append({
                    "groupKey": key,
                    "groupLabel": str(group.get("label") or key),
                    "alias": str(alias),
                    "norm": norm,
                    "spans": spans,
                })
    keys: List[str] = []
    hits: List[Dict[str, Any]] = []
    for group in groups:
        key = str(group.get("key") or "").strip()
        if not key:
            continue
        matched_terms: List[str] = []
        for item in candidates:
            if item["groupKey"] != key:
                continue
            # 该出现是否完全被“其它组的更长别名”覆盖；被覆盖则忽略（如 被攻击方 里的 攻击方）
            uncovered = False
            for start, end in item["spans"]:
                covered = False
                for other in candidates:
                    if other["groupKey"] == key:
                        continue
                    if len(other["norm"]) <= len(item["norm"]):
                        continue
                    for o_start, o_end in other["spans"]:
                        if o_start <= start and end <= o_end:
                            covered = True
                            break
                    if covered:
                        break
                if not covered:
                    uncovered = True
                    break
            if uncovered and item["alias"] not in matched_terms:
                matched_terms.append(item["alias"])
        if matched_terms:
            keys.append(key)
            hits.append({
                "groupKey": key,
                "groupLabel": str(group.get("label") or key),
                "terms": matched_terms,
            })
    return keys, hits
