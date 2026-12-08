"""工具注册表与统一事件协议测试。

文件定位：qa-service 的单元测试，覆盖 P0 阶段新增的
agents/tool_registry.py 与 agents/event_protocol.py。

作用：
    校验内置能力登记完整、元数据合法、只读白名单生效，以及统一事件协议与现有
    流式下发格式兼容，防止后续接入 Agent 循环时出现协议不一致。
"""
import json
import os
import sys
import unittest

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from agents import event_protocol, tool_registry  # noqa: E402


# P0 首批登记的内置能力
EXPECTED_TOOLS = {
    "knowledge_qa",
    "metric_query",
    "indicator_query",
    "data_query",
    "ontology_trace",
    "ontology_attribution",
    "mcp_call",
    "skill_run",
}

# 对外返回必须包含的字段（camelCase 与前端约定一致）
PUBLIC_KEYS = {
    "name",
    "displayName",
    "description",
    "scenario",
    "category",
    "inputSchema",
    "outputSchema",
    "readOnly",
    "timeoutSeconds",
    "costLevel",
    "source",
}


class ToolRegistryTest(unittest.TestCase):
    """工具注册表行为测试。"""

    def test_builtin_tools_registered(self):
        """内置能力应全部登记，名称不重复。"""
        names = {item["name"] for item in tool_registry.list_tools()}
        self.assertEqual(EXPECTED_TOOLS, names)

    def test_required_fields_present(self):
        """对外结构字段齐全，且不暴露内部执行路径。"""
        for item in tool_registry.list_tools():
            self.assertEqual(PUBLIC_KEYS, set(item.keys()))
            self.assertNotIn("handlerRef", item)
            self.assertNotIn("handler", item)

    def test_read_only_policy(self):
        """查询类能力必须只读；外部 MCP 工具默认禁止循环直接调用。"""
        self.assertFalse(tool_registry.get_tool("mcp_call").read_only)
        for name in EXPECTED_TOOLS - {"mcp_call"}:
            self.assertTrue(tool_registry.get_tool(name).read_only, name)

        read_only_tools = tool_registry.list_tools(read_only_only=True)
        self.assertEqual(len(EXPECTED_TOOLS) - 1, len(read_only_tools))

    def test_filter_by_category_and_source(self):
        """分类与来源过滤应返回预期子集。"""
        ontology = tool_registry.list_tools(category="ontology")
        self.assertEqual({"ontology_trace", "ontology_attribution"},
                         {item["name"] for item in ontology})

        mcp_tools = tool_registry.list_tools(source="mcp")
        self.assertEqual({"mcp_call"}, {item["name"] for item in mcp_tools})

    def test_catalog_entry_for_llm(self):
        """给大模型的能力清单应是精简结构。"""
        catalog = tool_registry.tool_catalog(read_only_only=True)
        self.assertEqual(len(EXPECTED_TOOLS) - 1, len(catalog))
        for entry in catalog:
            self.assertEqual({"name", "description", "scenario", "inputSchema"},
                             set(entry.keys()))

    def test_duplicate_registration_rejected(self):
        """同名能力不允许重复登记。"""
        spec = tool_registry.get_tool("knowledge_qa")
        with self.assertRaises(ValueError):
            tool_registry.register_tool(spec)

    def test_invalid_spec_rejected(self):
        """缺少执行入口的能力不允许登记。"""
        spec = tool_registry.ToolSpec(
            name="broken_tool",
            display_name="错误示例",
            description="缺少执行入口",
            scenario="测试",
            category="test",
            handler_ref="",
        )
        with self.assertRaises(ValueError):
            tool_registry.register_tool(spec)

    def test_resolve_handler(self):
        """执行入口应能按需解析为可调用对象。"""
        spec = tool_registry.ToolSpec(
            name="test_echo",
            display_name="测试回显",
            description="仅用于测试",
            scenario="仅用于测试",
            category="test",
            handler_ref="json:dumps",
        )
        tool_registry.register_tool(spec)
        try:
            handler = tool_registry.resolve_handler("test_echo")
            self.assertTrue(callable(handler))
            self.assertEqual('{"a": 1}', handler({"a": 1}))
        finally:
            tool_registry.unregister_tool("test_echo")

    def test_resolve_unknown_handler(self):
        """未登记能力解析执行入口应报错。"""
        with self.assertRaises(KeyError):
            tool_registry.resolve_handler("not_exists_tool")


class EventProtocolTest(unittest.TestCase):
    """统一事件协议测试。"""

    def test_step_event_contract(self):
        """步骤事件应带协议版本并保留会话标识。"""
        event = event_protocol.step_event(
            {"step": 1, "description": "智能编排", "status": "completed"},
            session_id="abc123",
        )
        self.assertEqual("step", event["type"])
        self.assertEqual(event_protocol.SCHEMA_VERSION, event["schemaVersion"])
        self.assertEqual("abc123", event["session_id"])
        self.assertEqual(1, event["step"]["step"])

    def test_result_and_error_event(self):
        """结果与错误事件应保持现有字段名。"""
        result_event = event_protocol.result_event(
            {"final_answer": "完成"}, "完成", session_id="s1")
        self.assertEqual("result", result_event["type"])
        self.assertEqual("完成", result_event["final_answer"])

        error_event = event_protocol.error_event("系统异常", session_id="s1")
        self.assertEqual("error", error_event["type"])
        self.assertEqual("系统异常", error_event["message"])

    def test_normalize_legacy_events(self):
        """历史事件补充分类，且不改写原有字段。"""
        legacy_step = {"type": "skill", "step": {"step": 1}}
        normalized = event_protocol.normalize_event(legacy_step)
        self.assertEqual("step", normalized["kind"])
        self.assertEqual("skill", normalized["type"])
        self.assertEqual({"step": 1}, normalized["step"])
        self.assertEqual(event_protocol.SCHEMA_VERSION, normalized["schemaVersion"])

        self.assertEqual("result", event_protocol.canonical_kind("final"))
        self.assertEqual("error", event_protocol.canonical_kind("ERROR"))
        self.assertEqual("other", event_protocol.canonical_kind("unknown_type"))

    def test_encode_event_as_ndjson(self):
        """序列化结果应为一整行且中文不转义。"""
        line = event_protocol.encode_event(
            event_protocol.step_event({"description": "数据探索"}))
        self.assertTrue(line.endswith("\n"))
        self.assertIn("数据探索", line)
        self.assertEqual(1, len(line.strip().splitlines()))
        self.assertEqual("step", json.loads(line)["type"])

    def test_make_event_rejects_unknown_kind(self):
        """非规范事件类型应直接拒绝，避免协议被稀释。"""
        with self.assertRaises(ValueError):
            event_protocol.make_event("custom_kind")


if __name__ == "__main__":
    unittest.main()
