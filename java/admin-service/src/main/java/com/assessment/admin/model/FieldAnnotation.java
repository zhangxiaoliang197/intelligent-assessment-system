package com.assessment.admin.model;

import jakarta.persistence.*;
import java.time.LocalDateTime;

@Entity
@Table(name = "ass_field_annotation")
public class FieldAnnotation {

    @Id
    @Column(length = 32)
    private String id;

    @Column(name = "dataset_id", length = 32, nullable = false)
    private String datasetId;

    @Column(name = "table_name", length = 200, nullable = false)
    private String tableName;

    @Column(name = "column_name", length = 200, nullable = false)
    private String columnName;

    @Column(name = "column_type", length = 100)
    private String columnType;

    @Column(name = "is_primary_key")
    private Boolean isPrimaryKey;

    @Column(name = "is_nullable")
    private Boolean isNullable;

    @Column(name = "column_comment", length = 500)
    private String columnComment;

    @Column(name = "annotation", columnDefinition = "text")
    private String annotation;

    @Column(name = "business_meaning", columnDefinition = "text")
    private String businessMeaning;

    /**
     * 字段含义的来源标记：manual（人工编辑）/ excel（翻译表导入）/ ai（大模型补充）/ 空（未知）。
     * 仅用于界面展示与审计，不参与运行期语义判定。
     */
    @Column(name = "meaning_source", length = 16)
    private String meaningSource;

    @Column(name = "data_category", length = 100)
    private String dataCategory;

    /** 取值范围（人工覆盖值；为空表示使用实时采样结果展示）。 */
    @Column(name = "value_range", columnDefinition = "text")
    private String valueRange;

    /** 数据示例（人工覆盖值；为空表示使用实时采样结果展示）。 */
    @Column(name = "data_sample", columnDefinition = "text")
    private String dataSample;

    /**
     * 单元格级来源 JSON：记录含义/身份/符号/备注/值映射/取值范围/数据示例分别由
     * ai、manual 或 excel 填写，供界面还原“来源”与审计，不参与运行期语义判定。
     */
    @Column(name = "provenance_json", columnDefinition = "text")
    private String provenanceJson;

    /**
     * 字段级领域语义（JSON 文本）。
     *
     * 格式见 resources/semantic-schema.json 的 fieldSemantic；
     * 与 businessMeaning（自由文本，给人/LLM 读）分离，本列只放机器可读的确定性语义。
     * 空串或 NULL 表示未配置，消费侧回退到 businessMeaning 的正则解析。
     */
    @Column(name = "semantic_json", columnDefinition = "text")
    private String semanticJson;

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

    // Getters and Setters
    public String getId() { return id; }
    public void setId(String id) { this.id = id; }
    public String getDatasetId() { return datasetId; }
    public void setDatasetId(String datasetId) { this.datasetId = datasetId; }
    public String getTableName() { return tableName; }
    public void setTableName(String tableName) { this.tableName = tableName; }
    public String getColumnName() { return columnName; }
    public void setColumnName(String columnName) { this.columnName = columnName; }
    public String getColumnType() { return columnType; }
    public void setColumnType(String columnType) { this.columnType = columnType; }
    public Boolean getIsPrimaryKey() { return isPrimaryKey; }
    public void setIsPrimaryKey(Boolean isPrimaryKey) { this.isPrimaryKey = isPrimaryKey; }
    public Boolean getIsNullable() { return isNullable; }
    public void setIsNullable(Boolean isNullable) { this.isNullable = isNullable; }
    public String getColumnComment() { return columnComment; }
    public void setColumnComment(String columnComment) { this.columnComment = columnComment; }
    public String getAnnotation() { return annotation; }
    public void setAnnotation(String annotation) { this.annotation = annotation; }
    public String getBusinessMeaning() { return businessMeaning; }
    public void setBusinessMeaning(String businessMeaning) { this.businessMeaning = businessMeaning; }
    public String getMeaningSource() { return meaningSource; }
    public void setMeaningSource(String meaningSource) { this.meaningSource = meaningSource; }
    public String getDataCategory() { return dataCategory; }
    public void setDataCategory(String dataCategory) { this.dataCategory = dataCategory; }
    public String getValueRange() { return valueRange; }
    public void setValueRange(String valueRange) { this.valueRange = valueRange; }
    public String getDataSample() { return dataSample; }
    public void setDataSample(String dataSample) { this.dataSample = dataSample; }
    public String getProvenanceJson() { return provenanceJson; }
    public void setProvenanceJson(String provenanceJson) { this.provenanceJson = provenanceJson; }
    public String getSemanticJson() { return semanticJson; }
    public void setSemanticJson(String semanticJson) { this.semanticJson = semanticJson; }
    public LocalDateTime getCreateTime() { return createTime; }
    public void setCreateTime(LocalDateTime createTime) { this.createTime = createTime; }
    public LocalDateTime getUpdateTime() { return updateTime; }
    public void setUpdateTime(LocalDateTime updateTime) { this.updateTime = updateTime; }
}
