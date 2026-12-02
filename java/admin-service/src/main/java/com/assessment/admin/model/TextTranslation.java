package com.assessment.admin.model;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import java.time.LocalDateTime;

/**
 * 表/字段中文翻译（来源：内网 Excel 数据字典导入）。
 *
 * <p>定位与作用：存储人工维护的字段中文含义，作为"人工注解 > Excel 翻译 > 物理列注释 > 列名启发式"
 * 中的第二层兜底；只用于补齐 AI 注解输入与 LLM 元数据，不覆盖人工注解。
 * columnName 为空串表示该行是表级翻译。</p>
 */
@Entity
@Table(name = "ass_text_translation", indexes = {
        @Index(name = "idx_tt_db_table", columnList = "database_id,table_name"),
        @Index(name = "idx_tt_batch", columnList = "batch_id")
})
public class TextTranslation {

    @Id
    @Column(length = 32)
    private String id;

    @Column(name = "database_id", length = 32)
    private String databaseId;

    @Column(name = "table_name", length = 200, nullable = false)
    private String tableName;

    /** 字段名；空串表示表级翻译。 */
    @Column(name = "column_name", length = 200, nullable = false)
    private String columnName;

    @Column(columnDefinition = "text")
    private String text;

    /** 来源标记，当前固定 excel */
    @Column(length = 16)
    private String source;

    @Column(name = "batch_id", length = 32)
    private String batchId;

    @Column(name = "update_time")
    private LocalDateTime updateTime;

    public String getId() {
        return id;
    }

    public void setId(String id) {
        this.id = id;
    }

    public String getDatabaseId() {
        return databaseId;
    }

    public void setDatabaseId(String databaseId) {
        this.databaseId = databaseId;
    }

    public String getTableName() {
        return tableName;
    }

    public void setTableName(String tableName) {
        this.tableName = tableName;
    }

    public String getColumnName() {
        return columnName;
    }

    public void setColumnName(String columnName) {
        this.columnName = columnName;
    }

    public String getText() {
        return text;
    }

    public void setText(String text) {
        this.text = text;
    }

    public String getSource() {
        return source;
    }

    public void setSource(String source) {
        this.source = source;
    }

    public String getBatchId() {
        return batchId;
    }

    public void setBatchId(String batchId) {
        this.batchId = batchId;
    }

    public LocalDateTime getUpdateTime() {
        return updateTime;
    }

    public void setUpdateTime(LocalDateTime updateTime) {
        this.updateTime = updateTime;
    }
}
