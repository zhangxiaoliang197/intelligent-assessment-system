"""Planner —— 规划智能体（function-calling 产出页面大纲与取数计划）。

输出 emit_page_plan：
- intent: data_page / general（非数据问题直答，不产页面）
- subQuestions：并行取数单元（aggregate 聚合 / detail 明细 + 地理形态）
- sections：页面区块大纲（kpi/chart/map/text/table/filters/timeline）

LLM 失败最多 3 次；最终失败时用确定性最小计划兜底。
"""
import json
import logging
from typing import Any, Dict, List, Optional

import config
from llm_client import call_llm_with_tools
from agent import prompts
from agent import dimension_graph
from agent import domain_profile
from agent import profiler
from agent.field_resolver import find_time_field

logger = logging.getLogger("ipage-service")

# 技能需求 entityKind → profiler 画像实体大类（注解缺失时的二级来源）
# 只做"能不能用"的保守映射：画像给的 facility 可当 base/ground_facility，反之不成立。
_NEED_PROFILE_KINDS: Dict[str, frozenset] = {
    "air": frozenset({"platform_air", "platform"}),
    "ground_facility": frozenset({"facility", "platform_ground"}),
    "base": frozenset({"facility"}),
    "unit": frozenset({"unit"}),
    "person": frozenset({"person"}),
    "organization": frozenset({"organization"}),
    "task": frozenset({"task"}),
    "area": frozenset({"area"}),
    "resource": frozenset({"resource"}),
    # 第 7 批：对齐 2525 符号集的实体大类（画像侧仍用内部大类，仅做保守映射）
    "sea_surface": frozenset({"platform_sea"}),
    "sea_subsurface": frozenset({"platform_sea"}),
    "land_unit": frozenset({"unit", "platform_ground"}),
    "land_equipment": frozenset({"platform_ground", "facility"}),
    "installation": frozenset({"facility"}),
    "space": frozenset({"platform"}),
    "sensor": frozenset({"sensor", "facility"}),
    "event": frozenset({"event"}),
}

EMIT_PAGE_PLAN_TOOL = {
    "type": "function",
    "function": {
        "name": "emit_page_plan",
        "description": "提交交互页面规划：意图识别、取数子问题与页面区块大纲。",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["intent", "subQuestions", "sections"],
            "properties": {
                "intent": {
                    "type": "string",
                    "enum": ["data_page", "general"],
                    "description": "data_page=需要查数据并生成页面；general=闲聊/通用问答/概念解释",
                },
                "directAnswer": {
                    "type": "string",
                    "description": "intent=general 时的中文直接回答；data_page 时省略",
                },
                "title": {
                    "type": "string",
                    "description": "页面标题（不超过 25 字），data_page 时必填",
                },
                "subQuestions": {
                    "type": "array",
                    "maxItems": 6,
                    "description": "取数子问题，data_page 时 1-5 个",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "datasetId", "question", "mode"],
                        "properties": {
                            "id": {"type": "string", "description": "子问题 ID，如 q1/q2"},
                            "datasetId": {"type": "string", "description": "必须来自数据集目录"},
                            "question": {"type": "string", "description": "本子问题要回答的事实，聚焦可量化内容"},
                            "mode": {
                                "type": "string", "enum": ["aggregate", "detail", "timeseries"],
                                "description": "aggregate=聚合统计供静态图表；detail=逐行明细供地图/表格；timeseries=按时间桶预聚合，供页面时间轴联动的图表",
                            },
                            "geo": {
                                "type": "string",
                                "enum": ["none", "points", "tracks", "circles"],
                                "description": "地理形态：无坐标 none；单位/事件位置 points（基地/阵地/威胁/目标/事件，运行时自动符号化）；逐点航迹 tracks（含实体编号/序号/时间）；装备能力范围圈 circles；timeseries 必须为 none",
                            },
                            "geoGroups": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "可选：只取数据集中哪些实体组的坐标/属性（填数据集目录「实体分组」里的组键，如 [\"killer\"]）；用户未限定某一组时不要填（缺省展示全部）",
                            },
                            "timeField": {
                                "type": "string",
                                "description": "mode=timeseries 时可选：用于分桶的时间列（必须是该数据集真实列）；缺省由系统按注解/列名自动识别",
                            },
                            "bucket": {
                                "type": "string",
                                "enum": ["auto", "minute", "5minute", "15minute", "hour", "day"],
                                "description": "mode=timeseries 时的目标桶宽；auto 由系统按实际时间跨度收敛",
                            },
                            "groupBy": {
                                "type": "array", "maxItems": 3,
                                "items": {"type": "string"},
                                "description": "mode=timeseries 时可选：分组列（真实字段名），用于多条曲线/分类对比",
                            },
                            "metric": {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {
                                    "agg": {"type": "string", "enum": ["count", "sum", "avg", "max", "min"]},
                                    "column": {"type": "string", "description": "agg=sum/avg/max/min 时的数值列"},
                                },
                                "description": "mode=timeseries 的聚合方式，缺省 count",
                            },
                            "filters": {
                                "type": "object",
                                "description": "可选过滤条件，key=真实字段名；区间用 {gte,lte}",
                            },
                        },
                    },
                },
                "sections": {
                    "type": "array",
                    "maxItems": 10,
                    "description": "页面区块（按展示顺序），data_page 时 3-8 个",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "kind", "title"],
                        "properties": {
                            "id": {"type": "string", "description": "区块 ID，如 s1/s2"},
                            "kind": {
                                "type": "string",
                                "enum": ["kpi", "chart", "map", "text", "table", "filters", "timeline"],
                            },
                            "title": {"type": "string", "description": "区块标题（text 区可写『分析结论』）"},
                            "purpose": {"type": "string", "description": "该区想说明什么/展示什么"},
                            "ref": {"type": "string", "description": "关联的 subQuestion id（chart/map/table/kpi 建议填写）"},
                        },
                    },
                },
                "interactions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "期望的交互，如：阵营筛选联动、航迹选择、时间轴回放",
                },
            },
        },
    },
}


def _available_dataset_ids(meta: Dict[str, Any]) -> set:
    """从 /export/for-llm 元数据收集可用数据集 ID。"""
    if not isinstance(meta, dict) or not meta.get("success"):
        return set()
    schemas = (meta.get("data", {}) or {}).get("schemas", []) or []
    ids = set()
    for schema in schemas:
        ds_id = str((schema or {}).get("datasetId") or (schema or {}).get("id") or "").strip()
        if ds_id:
            ids.add(ds_id)
    return ids


def _geo_capable_ids(meta: Dict[str, Any]) -> set:
    """具备坐标能力的数据集（能力画像优先，注解/列名启发式兜底）。"""
    if not isinstance(meta, dict) or not meta.get("success"):
        return set()
    schemas = (meta.get("data", {}) or {}).get("schemas", []) or []
    by_id = ((meta.get("_profiles") or {}).get("byId") or {}) if isinstance(meta, dict) else {}
    capable = set()
    for schema in schemas:
        ds_id = str((schema or {}).get("datasetId") or (schema or {}).get("id") or "").strip()
        if not ds_id:
            continue
        profile = by_id.get(ds_id)
        if isinstance(profile, dict):
            geo = (profile.get("capabilities") or {}).get("geo") or {}
            if geo.get("lng") and geo.get("lat") \
                    and str(geo.get("coordType") or "geographic") != "projected":
                capable.add(ds_id)
                continue
        if _dataset_geo_capable(schema):
            capable.add(ds_id)
    return capable


def _dataset_geo_capable(schema: Dict[str, Any]) -> bool:
    """单个数据集是否具备成对经纬度字段（注解 geometry/role 优先，其次列名）。"""
    if any(dimension_graph.annotated_geo_pair(schema)):
        return True
    return dimension_graph.column_name_geo_capable(schema)


def _time_capable_ids(meta: Dict[str, Any]) -> set:
    """可做时间桶聚合的数据集（能力画像优先，时间列识别兜底）。

    口径与取数侧 field_resolver.find_time_field 一致（事件/记录时间优先，
    排除服役/成立/创建等档案日期），保证"规划能过 = 取数能分桶"。
    """
    if not isinstance(meta, dict) or not meta.get("success"):
        return set()
    schemas = (meta.get("data", {}) or {}).get("schemas", []) or []
    by_id = ((meta.get("_profiles") or {}).get("byId") or {}) if isinstance(meta, dict) else {}
    capable = set()
    for schema in schemas:
        ds_id = str((schema or {}).get("datasetId") or (schema or {}).get("id") or "").strip()
        if not ds_id:
            continue
        profile = by_id.get(ds_id)
        if isinstance(profile, dict):
            if ((profile.get("capabilities") or {}).get("time") or {}).get("column"):
                capable.add(ds_id)
                continue
        columns = [str((f or {}).get("column") or "") for f in (schema.get("fields") or [])]
        if find_time_field(columns):
            capable.add(ds_id)
    return capable


def _dataset_roles(schema: Dict[str, Any]) -> set:
    """数据集内字段级语义注解声明的角色集合（seq/time/radius 等）。"""
    roles = set()
    fields = (schema or {}).get("fields") or (schema or {}).get("columns") or []
    for f in fields:
        if not isinstance(f, dict):
            continue
        role = str(dimension_graph.parse_semantic(f.get("semanticJson")).get("role") or "").strip()
        if role:
            roles.add(role)
    return roles


def resolve_skill_datasets(meta: Dict[str, Any], skill: Any) -> tuple:
    """把技能的实体语义槽位确定性解析成真实数据集（零 LLM）。

    技能只声明「需要哪类实体、什么形态」，数据集归属由数据源注解 ``entityKind`` 决定 ——
    因此技能换数据源不失效。解析不到的需求**不丢弃**：保留需求描述并标记 resolved=False，
    交由规划阶段按数据集目录自行选表；同时计入 unresolved 供页面提示。
    技能也可省略 entityKind，表示不限定实体语义、直接按目录选表。

    Args:
        meta: /export/for-llm 元数据
        skill: skill_catalog.Skill 对象（可为 None）

    Returns:
        (needs, unresolved)：needs 覆盖全部需求，已解析项带 datasetId 且 resolved=True，
        未解析项 datasetId 为空、resolved=False；unresolved 为可读中文原因列表。
    """
    needs: List[Dict[str, Any]] = []
    unresolved: List[str] = []
    if skill is None:
        return needs, unresolved

    schemas = []
    if isinstance(meta, dict) and meta.get("success"):
        schemas = (meta.get("data", {}) or {}).get("schemas", []) or []
        # 画像优先复用入口已构建的结果；未构建时只做零查询的静态画像（失败不阻断）
        try:
            profiler.ensure_profiles(meta)
        except Exception as exc:
            logger.warning("技能需求解析：能力画像构建失败，仅按注解匹配: %s", exc)

    profiles = ((meta.get("_profiles") or {}).get("byId") or {}) \
        if isinstance(meta, dict) else {}
    catalog = []
    for schema in schemas:
        if not isinstance(schema, dict):
            continue
        ds_id = str(schema.get("datasetId") or schema.get("id") or "").strip()
        if not ds_id:
            continue
        semantic = dimension_graph.parse_semantic(schema.get("semanticJson"))
        profile = profiles.get(ds_id) if isinstance(profiles.get(ds_id), dict) else {}
        catalog.append({
            "datasetId": ds_id,
            "datasetName": str(schema.get("name") or schema.get("tableName") or ds_id),
            "entityKind": str(semantic.get("entityKind") or ""),
            # 画像实体大类：注解缺失时作为需求匹配的二级来源
            "profileKind": str(((profile.get("capabilities") or {}).get("entity") or {})
                               .get("kind") or ""),
            "geoCapable": _dataset_geo_capable(schema),
            "roles": _dataset_roles(schema),
        })

    for need in (getattr(skill, "needs", None) or []):
        if not need.entity_kind:
            # 不限定实体语义：交给规划阶段按目录选表（事件/任务这类语义无法用实体大类表达）
            needs.append({
                "entityKind": "", "mode": need.mode, "geo": need.geo,
                "question": need.question, "datasetId": "", "datasetName": "",
                "resolved": False, "reason": "未限定实体语义，按目录选表",
            })
            continue
        # 一级：注解精确命中；二级：注解缺失/为 other 时按画像实体大类兜底
        match_source = "annotation"
        candidates = [item for item in catalog if item["entityKind"] == need.entity_kind]
        if not candidates and need.entity_kind in _NEED_PROFILE_KINDS:
            allowed_kinds = _NEED_PROFILE_KINDS[need.entity_kind]
            candidates = [item for item in catalog
                          if item["entityKind"] in ("", "other")
                          and item["profileKind"] in allowed_kinds]
            match_source = "profile"
        candidates = [item for item in candidates
                      if need.geo == "none" or item["geoCapable"]]
        if not candidates:
            reason = (f"entityKind={need.entity_kind}"
                      + (f" 且需具备坐标（geo={need.geo}）" if need.geo != "none" else "")
                      + " 没有匹配的数据集")
            unresolved.append(reason)
            # 未解析的需求不丢弃：保留需求描述，交由规划阶段按目录选表 ——
            # 直接丢弃会让技能真正想表达的数据意图彻底丢失。
            needs.append({
                "entityKind": need.entity_kind, "mode": need.mode, "geo": need.geo,
                "question": need.question, "datasetId": "", "datasetName": "",
                "resolved": False, "reason": reason,
            })
            continue
        # 确定性排序：地理形态所需的字段角色命中数多者优先，其余按目录顺序
        wanted = {"tracks": {"seq", "time"}, "circles": {"radius"}}.get(need.geo, set())
        candidates.sort(key=lambda item: len(wanted & item["roles"]), reverse=True)
        chosen = candidates[0]
        needs.append({
            "entityKind": need.entity_kind,
            "mode": need.mode,
            "geo": need.geo,
            "question": need.question,
            "datasetId": chosen["datasetId"],
            "datasetName": chosen["datasetName"],
            "resolved": True,
            "reason": "按能力画像匹配" if match_source == "profile" else "",
            "matchSource": match_source,
        })
    return needs, unresolved


def _validate_skill_constraints(sections: List[Any], kinds: List[str],
                                skill_context: Dict[str, Any] = None) -> Optional[str]:
    """校验技能声明的硬性约束；未套用技能时恒为通过（不影响自由规划）。

    只补通用校验覆盖不到的部分（区块类型齐备性）；「地图 ref 必须声明 geo」
    已由上面的通用校验统一处理。
    """
    if not isinstance(skill_context, dict) or not skill_context.get("applied"):
        return None
    skill = skill_context.get("skill")
    if skill is None:
        return None
    for kind in (getattr(skill, "required_sections", None) or []):
        if kind not in kinds:
            return f"技能「{skill.name}」要求页面必须包含 {kind} 区块"
    if (getattr(skill, "map_modes", None) or []) and "map" not in kinds:
        return f"技能「{skill.name}」要求包含地图区块（{'/'.join(skill.map_modes)}）"
    return None


def _validate(plan: Dict[str, Any], available: set, geo_capable: set,
              skill_context: Dict[str, Any] = None,
              time_capable: set = None) -> Optional[str]:
    """校验规划，返回错误原因；None 表示通过。"""
    if not isinstance(plan, dict):
        return "工具参数不是对象"
    intent = str(plan.get("intent") or "").strip()
    if intent not in ("data_page", "general"):
        return "intent 必须是 data_page 或 general"
    if intent == "general":
        if not str(plan.get("directAnswer") or "").strip():
            return "intent=general 时 directAnswer 不能为空"
        return None

    sub_questions = plan.get("subQuestions")
    if not isinstance(sub_questions, list) or not sub_questions:
        return "data_page 至少需要 1 个 subQuestion"
    if len(sub_questions) > 6:
        return "subQuestions 不能超过 6 个"

    q_ids = set()
    geo_q_ids = set()
    ts_q_ids = set()
    time_capable = time_capable or set()
    for idx, sq in enumerate(sub_questions):
        if not isinstance(sq, dict):
            return f"subQuestions[{idx}] 不是对象"
        qid = str(sq.get("id") or "").strip()
        if not qid:
            return f"subQuestions[{idx}].id 为空"
        if qid in q_ids:
            return f"subQuestion id 重复: {qid}"
        q_ids.add(qid)
        ds_id = str(sq.get("datasetId") or "").strip()
        if not ds_id:
            return f"subQuestions[{idx}].datasetId 为空"
        if available and ds_id not in available:
            return f"subQuestions[{idx}].datasetId={ds_id} 不在可用数据集目录中"
        mode = str(sq.get("mode") or "aggregate").strip()
        if mode not in ("aggregate", "detail", "timeseries"):
            return f"subQuestions[{idx}].mode 必须是 aggregate / detail / timeseries"
        geo = str(sq.get("geo") or "none").strip()
        if geo not in ("none", "points", "tracks", "circles"):
            return f"subQuestions[{idx}].geo 非法"
        if mode == "timeseries":
            # 时序子问题只产出时间桶聚合表，不参与地图几何渲染
            if geo != "none":
                return f"subQuestions[{idx}] mode=timeseries 时 geo 必须为 none"
            if available and ds_id not in time_capable:
                return (f"subQuestions[{idx}].datasetId={ds_id} 无可识别的态势时间列，"
                        f"不能规划 timeseries（请改用 aggregate/detail）")
            ts_q_ids.add(qid)
        if geo != "none":
            if available and ds_id not in geo_capable:
                return f"subQuestions[{idx}].datasetId={ds_id} 无成对经纬度字段，不能规划 {geo}"
            geo_q_ids.add(qid)

    sections = plan.get("sections")
    if not isinstance(sections, list) or len(sections) < 3:
        return "data_page 页面区块至少 3 个（建议 kpi + 2 个以上图表 + 结论）"
    kinds = [str(s.get("kind") if isinstance(s, dict) else "") for s in sections]
    if "chart" not in kinds and "map" not in kinds:
        return "页面至少要包含一个 chart 或 map 可视化区块"
    if "text" not in kinds:
        return "页面必须包含一个 text 分析结论区块"
    if ts_q_ids and "timeline" not in kinds:
        return "存在 timeseries 子问题时必须包含 timeline 区块（否则图表不会随页面时间轴联动）"
    sec_ids = set()
    for idx, sec in enumerate(sections):
        if not isinstance(sec, dict):
            return f"sections[{idx}] 不是对象"
        sid = str(sec.get("id") or "").strip()
        if not sid or sid in sec_ids:
            return f"sections[{idx}].id 为空或重复"
        sec_ids.add(sid)
        kind = str(sec.get("kind") or "")
        if kind not in ("kpi", "chart", "map", "text", "table", "filters", "timeline"):
            return f"sections[{idx}].kind 非法: {kind}"
        ref = str(sec.get("ref") or "").strip()
        if ref and ref not in q_ids:
            return f"sections[{idx}].ref={ref} 未命中任何 subQuestion"
        if kind == "map" and ref and ref not in geo_q_ids:
            return f"sections[{idx}] 地图区块引用的 {ref} 未声明 geo 形态"
        if kind == "timeline" and ref and ref not in (ts_q_ids | geo_q_ids):
            return f"sections[{idx}] timeline 区块只能引用 timeseries 或地理子问题"
    return _validate_skill_constraints(sections, kinds, skill_context)


def _fallback_plan(meta: Dict[str, Any], query: str) -> Dict[str, Any]:
    """Planner 彻底失败时的确定性最小计划（取第一个可用数据集）。"""
    schemas = (meta.get("data", {}) or {}).get("schemas", []) if isinstance(meta, dict) else []
    ds_id, ds_name = "", ""
    geo = "none"
    if schemas:
        first = schemas[0] or {}
        ds_id = str(first.get("datasetId") or first.get("id") or "")
        ds_name = str(first.get("datasetName") or first.get("name")
                      or first.get("tableName") or ds_id)
        geo_capable = _geo_capable_ids(meta)
        geo = "points" if ds_id in geo_capable else "none"
    sections = [
        {"id": "s1", "kind": "kpi", "title": "核心指标", "ref": "q1"},
        {"id": "s2", "kind": "chart", "title": f"{ds_name or '数据'}统计", "ref": "q1"},
        {"id": "s3", "kind": "text", "title": "分析结论", "ref": "q1"},
    ]
    if geo != "none":
        sections.insert(2, {"id": "s-map", "kind": "map", "title": "空间分布", "ref": "q1"})
    return {
        "intent": "data_page",
        "title": query[:25] or "态势交互页面",
        "subQuestions": [{
            "id": "q1", "datasetId": ds_id, "question": query,
            "mode": "detail" if geo != "none" else "aggregate", "geo": geo,
        }],
        "sections": sections,
        "interactions": [],
        "_fallback": True,
    }


class Planner:
    """页面规划智能体。"""

    def __init__(self, meta: Dict[str, Any], skill_context: Dict[str, Any] = None):
        self.meta = meta
        self.skill_context = skill_context if isinstance(skill_context, dict) else None
        # 能力画像：入口已构建时直接复用，未构建时只做零查询的静态画像
        profiler.ensure_profiles(meta)
        self.available = _available_dataset_ids(meta)
        self.geo_capable = _geo_capable_ids(meta)
        self.time_capable = _time_capable_ids(meta)

    def plan(self, query: str, parent_query: str = "",
             parent_plan: Dict[str, Any] = None) -> Dict[str, Any]:
        """调用 LLM 产出页面计划；失败 3 次后确定性兜底。

        Args:
            query: 用户问题（修订场景即修改意见）
            parent_query: 上文问题（首次生成时的承接上下文）
            parent_plan: 修订场景的父页面规划；传入即走「延续式」规划 ——
                已有子问题必须原样沿用，只为新需求追加子问题

        Returns:
            规划字典；intent=general 时含 directAnswer。
        """
        # 无任何已注册可用数据集：直接给出中文说明，不消耗 LLM 调用
        if not self.available:
            return {
                "intent": "general",
                "directAnswer": "当前没有已注册并可用于分析的数据集（可能数据集尚未配置字段注解），"
                                "无法生成交互页面。请先在基础管理系统中注册数据集后再试。",
            }
        catalog = prompts.format_meta_catalog(self.meta)
        # 领域简报：让规划叙事跟随数据源领域（非军事库不再被要求硬凑阵营）
        domain_brief = domain_profile.build_brief(self.meta, query)
        if isinstance(parent_plan, dict) and (parent_plan.get("subQuestions")):
            messages = prompts.build_replan_messages(query, catalog, parent_plan,
                                                      self.skill_context,
                                                      domain_brief=domain_brief)
        else:
            messages = prompts.build_plan_messages(query, catalog, parent_query,
                                                   self.skill_context,
                                                   domain_brief=domain_brief)
        last_error = ""
        for attempt in range(1, 4):
            try:
                result = call_llm_with_tools(
                    messages=messages,
                    tools=[EMIT_PAGE_PLAN_TOOL],
                    tool_choice={"type": "function", "function": {"name": "emit_page_plan"}},
                    temperature=0.2,
                    max_tokens=min(config.LLM_MAX_TOKENS, 6000),
                    thinking_type=config.IPAGE_STRUCT_THINKING,
                )
            except Exception as exc:
                last_error = str(exc)[:200]
                logger.warning("Planner 第 %s 次调用异常: %s", attempt, last_error)
                messages = messages + [{
                    "role": "user",
                    "content": f"上一次调用失败：{last_error}。请重新调用 emit_page_plan 工具。",
                }]
                continue

            tc = next((t for t in result.get("tool_calls", [])
                       if t.get("name") == "emit_page_plan"), None)
            if tc is None:
                last_error = "未调用 emit_page_plan"
                messages = messages + [{
                    "role": "user", "content": "必须调用 emit_page_plan 工具提交规划。",
                }]
                continue
            args = tc.get("arguments")
            if not isinstance(args, dict):
                last_error = "arguments 为空或 JSON 解析失败"
                messages = messages + [
                    {"role": "assistant", "content": result.get("content") or "",
                     "tool_calls": [{
                         "id": tc.get("id", ""), "type": "function",
                         "function": {"name": "emit_page_plan",
                                      "arguments": json.dumps(args, ensure_ascii=False)
                                      if isinstance(args, dict) else "{}"},
                     }]},
                    {"role": "tool", "tool_call_id": tc.get("id", ""),
                     "content": "arguments 无效，请填写完整 JSON 重新调用。"},
                ]
                continue
            err = _validate(args, self.available, self.geo_capable,
                            self.skill_context, self.time_capable)
            if err:
                last_error = err
                logger.warning("Planner 第 %s 次校验失败: %s", attempt, err)
                messages = messages + [{
                    "role": "user",
                    "content": f"规划校验失败：{err}。请修正后重新调用 emit_page_plan。",
                }]
                continue

            if not args.get("title"):
                args["title"] = query[:25]
            args.pop("_fallback", None)
            logger.info("Planner 成功（第 %s 次）: subQuestions=%s sections=%s",
                        attempt, len(args.get("subQuestions", [])), len(args.get("sections", [])))
            return args

        logger.warning("Planner 3 次均失败，启用确定性兜底: %s", last_error)
        if not self.available:
            return {"intent": "general",
                    "directAnswer": "当前没有已注册可用于分析的数据集，无法生成交互页面。请先在数据管理中注册数据集。",
                    "_planner_error": last_error}
        fallback = _fallback_plan(self.meta, query)
        fallback["_planner_error"] = last_error
        return fallback
