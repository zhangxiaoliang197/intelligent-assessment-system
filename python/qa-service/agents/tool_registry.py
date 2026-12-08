"""工具注册表。

文件定位：qa-service 的 agents 层基础模块，位于评估分析入口与各能力实现之间。

作用：
    集中登记系统内所有可被 Agent 调度的分析能力（内置能力、Skill、外部 MCP 工具）的
    元数据，作为后续「受限全局 Agent 循环」唯一的能力目录。
    本模块只描述能力，不执行能力；执行函数通过 handler_ref 延迟解析，避免循环依赖。
    当前阶段（P0）只登记不接入路由，现有评估分析行为保持不变。
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any, Callable

# 能力来源白名单：内置能力 / Skill 编排 / 外部 MCP
VALID_SOURCES = ("internal", "skill", "mcp")

# 成本等级白名单：用于 Agent 循环做预算与优先级判断
VALID_COST_LEVELS = ("low", "medium", "high")

# 供多数工具复用的空参数结构
_EMPTY_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}


@dataclass(frozen=True)
class ToolSpec:
    """一个可被 Agent 调度的能力描述。

    该结构只承载元数据，不持有真实执行状态，便于序列化、缓存与前端展示。
    """

    name: str
    display_name: str
    description: str
    scenario: str
    category: str
    input_schema: dict[str, Any] = field(default_factory=lambda: dict(_EMPTY_SCHEMA))
    output_schema: dict[str, Any] = field(default_factory=lambda: dict(_EMPTY_SCHEMA))
    read_only: bool = True
    timeout_seconds: int = 60
    cost_level: str = "low"
    source: str = "internal"
    handler_ref: str = ""

    def validate(self) -> None:
        """校验元数据完整性，避免半成品能力被登记进注册表。

        Raises:
            ValueError: 任一必填元数据缺失或取值非法时抛出。
        """
        if not str(self.name or "").strip():
            raise ValueError("工具 name 不能为空")
        for attr in ("display_name", "description", "scenario", "category"):
            if not str(getattr(self, attr) or "").strip():
                raise ValueError(f"工具 {self.name} 缺少 {attr}")
        if self.source not in VALID_SOURCES:
            raise ValueError(f"工具 {self.name} 的 source 非法: {self.source}")
        if self.cost_level not in VALID_COST_LEVELS:
            raise ValueError(f"工具 {self.name} 的 cost_level 非法: {self.cost_level}")
        if self.timeout_seconds <= 0:
            raise ValueError(f"工具 {self.name} 的 timeout_seconds 必须大于 0")
        if ":" not in str(self.handler_ref or ""):
            raise ValueError(f"工具 {self.name} 的 handler_ref 必须为 '模块:函数' 格式")
        if not isinstance(self.input_schema, dict) or not isinstance(self.output_schema, dict):
            raise ValueError(f"工具 {self.name} 的 input_schema/output_schema 必须是字典")

    def to_public_dict(self) -> dict[str, Any]:
        """转为对外返回结构。

        说明：刻意不输出 handler_ref，避免把内部模块路径暴露给前端或大模型。
        """
        return {
            "name": self.name,
            "displayName": self.display_name,
            "description": self.description,
            "scenario": self.scenario,
            "category": self.category,
            "inputSchema": self.input_schema,
            "outputSchema": self.output_schema,
            "readOnly": self.read_only,
            "timeoutSeconds": self.timeout_seconds,
            "costLevel": self.cost_level,
            "source": self.source,
        }

    def to_catalog_entry(self) -> dict[str, Any]:
        """转为给大模型挑选用的精简清单。"""
        return {
            "name": self.name,
            "description": self.description,
            "scenario": self.scenario,
            "inputSchema": self.input_schema,
        }


# 全局注册表：name -> ToolSpec，进程内唯一
_TOOL_SPECS: dict[str, ToolSpec] = {}
_BUILTINS_LOADED = False


def register_tool(spec: ToolSpec) -> ToolSpec:
    """登记一个能力。

    Args:
        spec: 能力元数据。

    Returns:
        登记成功后的能力元数据。

    Raises:
        ValueError: 元数据非法或名称重复时抛出。
    """
    spec.validate()
    if spec.name in _TOOL_SPECS:
        raise ValueError(f"工具重复登记: {spec.name}")
    _TOOL_SPECS[spec.name] = spec
    return spec


def unregister_tool(name: str) -> None:
    """移除登记，主要供测试与后续热插拔使用。"""
    _TOOL_SPECS.pop(name, None)


def get_tool(name: str) -> ToolSpec | None:
    """按名称读取能力元数据，未登记返回 None。"""
    _ensure_builtins()
    return _TOOL_SPECS.get(name)


def list_tools(
    *,
    read_only_only: bool = False,
    category: str = "",
    source: str = "",
) -> list[dict[str, Any]]:
    """列出已登记能力（按名称排序）。

    Args:
        read_only_only: 为 True 时只返回只读能力，供 Agent 循环做安全白名单。
        category: 按分类过滤，空串表示不过滤。
        source: 按来源过滤（internal/skill/mcp），空串表示不过滤。

    Returns:
        能力元数据字典列表。
    """
    _ensure_builtins()
    result: list[dict[str, Any]] = []
    for spec in sorted(_TOOL_SPECS.values(), key=lambda item: item.name):
        if read_only_only and not spec.read_only:
            continue
        if category and spec.category != category:
            continue
        if source and spec.source != source:
            continue
        result.append(spec.to_public_dict())
    return result


def tool_catalog(*, read_only_only: bool = False) -> list[dict[str, Any]]:
    """生成给大模型使用的精简能力清单。"""
    _ensure_builtins()
    entries: list[dict[str, Any]] = []
    for spec in sorted(_TOOL_SPECS.values(), key=lambda item: item.name):
        if read_only_only and not spec.read_only:
            continue
        entries.append(spec.to_catalog_entry())
    return entries


def resolve_handler(name: str) -> Callable[..., Any]:
    """延迟解析能力的执行函数。

    说明：注册表本身不导入任何业务模块，只有真正调用时才解析，避免模块级循环依赖
    与启动时加载全部能力带来的开销。

    Args:
        name: 能力名称。

    Returns:
        可调用的执行函数。

    Raises:
        KeyError: 能力未登记。
        AttributeError: 执行函数不存在或不可调用。
    """
    _ensure_builtins()
    spec = _TOOL_SPECS.get(name)
    if spec is None:
        raise KeyError(f"未登记的工具: {name}")
    module_name, _, attr_name = spec.handler_ref.partition(":")
    module = importlib.import_module(module_name)
    handler = getattr(module, attr_name, None)
    if not callable(handler):
        raise AttributeError(f"工具 {name} 的执行函数不可调用: {spec.handler_ref}")
    return handler


def _ensure_builtins() -> None:
    """首次访问时装载内置能力，保证重复导入不会重复登记。"""
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    _BUILTINS_LOADED = True
    for spec in _build_builtin_specs():
        spec.validate()
        if spec.name not in _TOOL_SPECS:
            _TOOL_SPECS[spec.name] = spec


def _build_builtin_specs() -> list[ToolSpec]:
    """构造内置能力清单。

    说明：handler_ref 指向现有实现，内部逻辑不做任何改造；P1 阶段再统一适配调用签名。
    """
    return [
        ToolSpec(
            name="knowledge_qa",
            display_name="知识问答",
            description="基于知识库检索并生成带引用的回答，不查询业务数据库。",
            scenario="询问概念、定义、含义、原理，或与数据源无关的通用问题。",
            category="knowledge",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "用户问题"},
                    "topK": {"type": "integer", "description": "检索文档数量", "default": 5},
                },
                "required": ["query"],
            },
            output_schema={
                "type": "object",
                "properties": {
                    "references": {"type": "array", "description": "引用资料列表"},
                    "answer": {"type": "string", "description": "回答正文"},
                },
            },
            read_only=True,
            timeout_seconds=60,
            cost_level="low",
            source="internal",
            handler_ref="unified_api:_rag_qa",
        ),
        ToolSpec(
            name="metric_query",
            display_name="本体指标计算",
            description="按动态本体定义的指标口径与维度，在案例数据上计算指标结果。",
            scenario="问题命中本体指标口径，需要保证计算方式与业务定义一致时使用。",
            category="metric",
            input_schema={
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "ontologyId": {"type": "string"},
                    "metricKeys": {"type": "array", "items": {"type": "string"}},
                    "dimensions": {"type": "object"},
                },
                "required": ["question"],
            },
            output_schema={
                "type": "object",
                "properties": {
                    "steps": {"type": "array"},
                    "result": {"type": "object"},
                },
            },
            read_only=True,
            timeout_seconds=60,
            cost_level="low",
            source="internal",
            handler_ref="evaluation_metric_query:try_answer_metric_question",
        ),
        ToolSpec(
            name="indicator_query",
            display_name="指标口径查询",
            description="在用户确认指标口径后，复用数据探索、表选择、SQL 生成与执行管线完成指标计算。",
            scenario="已明确指标定义与来源表，需要按口径执行查询时使用。",
            category="indicator",
            input_schema={
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "databaseId": {"type": "string"},
                    "indicatorDefs": {"type": "array"},
                    "selectedIndicatorNames": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["question", "databaseId"],
            },
            output_schema={"type": "object"},
            read_only=True,
            timeout_seconds=300,
            cost_level="medium",
            source="internal",
            handler_ref="agents.indicator_query:run_indicator_query",
        ),
        ToolSpec(
            name="data_query",
            display_name="通用数据查询",
            description="自主探索数据库结构后生成并执行只读 SQL，返回原始数据与结论。",
            scenario="用户要求统计、对比、列出具体数据，且没有命中固定指标口径时使用。",
            category="data",
            input_schema={
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "databaseId": {"type": "string"},
                    "attachmentText": {"type": "string"},
                },
                "required": ["question", "databaseId"],
            },
            output_schema={"type": "object"},
            read_only=True,
            timeout_seconds=300,
            cost_level="medium",
            source="internal",
            handler_ref="agents.react_workflow:run_react_workflow",
        ),
        ToolSpec(
            name="ontology_trace",
            display_name="数据溯源",
            description="展示指标结果对应的本体口径、计算公式与数据来源。",
            scenario="用户追问某个结果是怎么算出来的、数据从哪里来时使用。",
            category="ontology",
            input_schema={
                "type": "object",
                "properties": {
                    "ontologyId": {"type": "string"},
                    "question": {"type": "string"},
                    "metricKey": {"type": "string"},
                    "side": {"type": "string"},
                    "profile": {"type": "string"},
                    "dimensions": {"type": "object"},
                },
                "required": ["ontologyId", "question"],
            },
            output_schema={"type": "object"},
            read_only=True,
            timeout_seconds=30,
            cost_level="low",
            source="internal",
            handler_ref="ontology_semantic:trace",
        ),
        ToolSpec(
            name="ontology_attribution",
            display_name="归因分析",
            description="基于动态本体推理分析结果背后的原因链路。",
            scenario="用户询问为什么会出现该结果、主要影响因素是什么时使用。",
            category="ontology",
            input_schema={
                "type": "object",
                "properties": {
                    "ontologyId": {"type": "string"},
                    "question": {"type": "string"},
                    "metricKey": {"type": "string"},
                    "side": {"type": "string"},
                    "profile": {"type": "string"},
                    "dimensions": {"type": "object"},
                },
                "required": ["ontologyId", "question"],
            },
            output_schema={"type": "object"},
            read_only=True,
            timeout_seconds=60,
            cost_level="low",
            source="internal",
            handler_ref="ontology_semantic:attribution",
        ),
        ToolSpec(
            name="mcp_call",
            display_name="外部 MCP 工具",
            description="按问题匹配并调用后台登记的 HTTP MCP 工具，返回结构化结果。",
            scenario="需要气象、地理边界等外部系统数据时使用。",
            category="external",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "toolId": {"type": "string"},
                    "arguments": {"type": "object"},
                },
                "required": ["query"],
            },
            output_schema={
                "type": "object",
                "properties": {
                    "tool": {"type": "object"},
                    "result": {"type": "object"},
                },
            },
            # 外部工具是否只读无法由本系统保证，默认禁止 Agent 循环直接调用
            read_only=False,
            timeout_seconds=30,
            cost_level="medium",
            source="mcp",
            handler_ref="mcp_client:call_mcp_tool",
        ),
        ToolSpec(
            name="skill_run",
            display_name="Skill 编排执行",
            description="执行已发布或私有的 Skill，按步骤编排完成多数据集分析。",
            scenario="用户选择了 Skill，或问题与某个已发布 Skill 的分析场景一致时使用。",
            category="skill",
            input_schema={
                "type": "object",
                "properties": {
                    "skillId": {"type": "string"},
                    "question": {"type": "string"},
                    "databaseId": {"type": "string"},
                },
                "required": ["skillId", "question"],
            },
            output_schema={"type": "object"},
            read_only=True,
            timeout_seconds=600,
            cost_level="high",
            source="skill",
            handler_ref="agents.skill_runner:run_skill_workflow",
        ),
    ]
