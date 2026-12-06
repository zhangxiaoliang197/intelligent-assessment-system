package com.assessment.admin.model;

import jakarta.persistence.*;
import java.time.LocalDateTime;

/**
 * MCP 工具结构：一个可通过 HTTP 调用的 MCP 工具及其语义描述。
 * 语义描述（功能描述、应用场景、输入输出）供评估分析时的 LLM 匹配与调用使用。
 */
@Entity
@Table(name = "ass_mcp_tool")
public class McpTool {

    @Id
    @Column(length = 32)
    private String id;

    /** 工具名称（MCP tool name） */
    @Column(length = 200, nullable = false)
    private String name;

    /** MCP server 的 HTTP 地址 */
    @Column(name = "server_url", length = 500, nullable = false)
    private String serverUrl;

    /** 功能描述：这个工具做什么 */
    @Column(columnDefinition = "text")
    private String description;

    /** 应用场景：什么时候适合调用这个工具 */
    @Column(columnDefinition = "text")
    private String scenario;

    /** 输入参数 JSON Schema */
    @Column(name = "input_schema", columnDefinition = "text")
    private String inputSchema;

    /** 输出结构 JSON Schema */
    @Column(name = "output_schema", columnDefinition = "text")
    private String outputSchema;

    /** 分类标签 */
    @Column(length = 100)
    private String category;

    /** 是否启用 */
    private Boolean enabled = true;

    @Column(name = "create_time")
    private LocalDateTime createTime;

    @Column(name = "update_time")
    private LocalDateTime updateTime;

    @PrePersist
    protected void onCreate() {
        createTime = LocalDateTime.now();
        updateTime = LocalDateTime.now();
    }

    @PreUpdate
    protected void onUpdate() {
        updateTime = LocalDateTime.now();
    }

    public McpTool() {}

    public String getId() { return id; }
    public void setId(String id) { this.id = id; }
    public String getName() { return name; }
    public void setName(String name) { this.name = name; }
    public String getServerUrl() { return serverUrl; }
    public void setServerUrl(String serverUrl) { this.serverUrl = serverUrl; }
    public String getDescription() { return description; }
    public void setDescription(String description) { this.description = description; }
    public String getScenario() { return scenario; }
    public void setScenario(String scenario) { this.scenario = scenario; }
    public String getInputSchema() { return inputSchema; }
    public void setInputSchema(String inputSchema) { this.inputSchema = inputSchema; }
    public String getOutputSchema() { return outputSchema; }
    public void setOutputSchema(String outputSchema) { this.outputSchema = outputSchema; }
    public String getCategory() { return category; }
    public void setCategory(String category) { this.category = category; }
    public Boolean getEnabled() { return enabled; }
    public void setEnabled(Boolean enabled) { this.enabled = enabled; }
    public LocalDateTime getCreateTime() { return createTime; }
    public void setCreateTime(LocalDateTime createTime) { this.createTime = createTime; }
    public LocalDateTime getUpdateTime() { return updateTime; }
    public void setUpdateTime(LocalDateTime updateTime) { this.updateTime = updateTime; }
}
