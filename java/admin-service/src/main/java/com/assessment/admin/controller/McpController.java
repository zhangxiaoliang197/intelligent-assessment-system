package com.assessment.admin.controller;

import com.assessment.admin.model.McpTool;
import com.assessment.admin.repository.McpToolRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.*;

/**
 * MCP 结构管理：管理可通过 HTTP 调用的 MCP 工具及其语义描述。
 * 语义描述（功能描述、应用场景、输入输出）供评估分析时的 LLM 匹配与调用使用。
 */
@RestController
@RequestMapping("/api/admin/mcp")
public class McpController {

    @Autowired
    private McpToolRepository mcpToolRepository;

    /** 列出所有 MCP 工具（含禁用，供后台管理页） */
    @GetMapping("/list")
    public ResponseEntity<Map<String, Object>> listTools() {
        List<McpTool> tools = mcpToolRepository.findAll();
        return ResponseEntity.ok(Map.of("success", true, "total", tools.size(), "tools", tools));
    }

    /** 列出已启用的 MCP 工具（供 qa-service 匹配与调用） */
    @GetMapping("/enabled")
    public ResponseEntity<Map<String, Object>> listEnabledTools() {
        List<McpTool> tools = mcpToolRepository.findByEnabledTrue();
        return ResponseEntity.ok(Map.of("success", true, "total", tools.size(), "tools", tools));
    }

    @PostMapping
    public ResponseEntity<Map<String, Object>> createTool(@RequestBody Map<String, Object> body) {
        McpTool tool = new McpTool();
        tool.setId("mcp_" + UUID.randomUUID().toString().substring(0, 8));
        tool.setName((String) body.getOrDefault("name", ""));
        tool.setServerUrl((String) body.getOrDefault("serverUrl", ""));
        tool.setDescription((String) body.getOrDefault("description", ""));
        tool.setScenario((String) body.getOrDefault("scenario", ""));
        tool.setInputSchema((String) body.getOrDefault("inputSchema", ""));
        tool.setOutputSchema((String) body.getOrDefault("outputSchema", ""));
        tool.setCategory((String) body.getOrDefault("category", ""));
        if (body.containsKey("enabled") && body.get("enabled") != null) {
            tool.setEnabled(Boolean.valueOf(String.valueOf(body.get("enabled"))));
        }
        mcpToolRepository.save(tool);
        return ResponseEntity.ok(Map.of("success", true, "message", "MCP 工具已保存", "id", tool.getId()));
    }

    @GetMapping("/{toolId}")
    public ResponseEntity<Map<String, Object>> getTool(@PathVariable String toolId) {
        Optional<McpTool> opt = mcpToolRepository.findById(toolId);
        if (opt.isEmpty()) return ResponseEntity.notFound().build();
        return ResponseEntity.ok(Map.of("success", true, "data", opt.get()));
    }

    @PutMapping("/{toolId}")
    public ResponseEntity<Map<String, Object>> updateTool(@PathVariable String toolId,
                                                          @RequestBody Map<String, Object> body) {
        Optional<McpTool> opt = mcpToolRepository.findById(toolId);
        if (opt.isEmpty()) return ResponseEntity.notFound().build();
        McpTool tool = opt.get();
        if (body.containsKey("name")) tool.setName((String) body.get("name"));
        if (body.containsKey("serverUrl")) tool.setServerUrl((String) body.get("serverUrl"));
        if (body.containsKey("description")) tool.setDescription((String) body.get("description"));
        if (body.containsKey("scenario")) tool.setScenario((String) body.get("scenario"));
        if (body.containsKey("inputSchema")) tool.setInputSchema((String) body.get("inputSchema"));
        if (body.containsKey("outputSchema")) tool.setOutputSchema((String) body.get("outputSchema"));
        if (body.containsKey("category")) tool.setCategory((String) body.get("category"));
        if (body.containsKey("enabled") && body.get("enabled") != null) {
            tool.setEnabled(Boolean.valueOf(String.valueOf(body.get("enabled"))));
        }
        mcpToolRepository.save(tool);
        return ResponseEntity.ok(Map.of("success", true, "message", "MCP 工具已更新"));
    }

    @DeleteMapping("/{toolId}")
    public ResponseEntity<Map<String, Object>> deleteTool(@PathVariable String toolId) {
        mcpToolRepository.deleteById(toolId);
        return ResponseEntity.ok(Map.of("success", true, "message", "MCP 工具已删除"));
    }
}
