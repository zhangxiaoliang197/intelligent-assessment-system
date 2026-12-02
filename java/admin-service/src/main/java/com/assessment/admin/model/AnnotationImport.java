package com.assessment.admin.model;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.LocalDateTime;

/**
 * 翻译导入批次记录。
 *
 * <p>定位与作用：记录每次 Excel 导入的文件、匹配统计与报告，用于追溯与按批次回滚；
 * 仅保存统计与未匹配清单，不保存原始单元格数据。</p>
 */
@Entity
@Table(name = "ass_annotation_import")
public class AnnotationImport {

    @Id
    @Column(length = 32)
    private String id;

    @Column(length = 255)
    private String filename;

    @Column(name = "file_sha256", length = 64)
    private String fileSha256;

    @Column(name = "parsed_rows")
    private Integer parsedRows;

    @Column(name = "matched_tables")
    private Integer matchedTables;

    @Column(name = "matched_fields")
    private Integer matchedFields;

    @Column(name = "unmatched_tables")
    private Integer unmatchedTables;

    @Column(name = "unmatched_fields")
    private Integer unmatchedFields;

    /** 未匹配与歧义明细（JSON 文本） */
    @Column(name = "report_json", columnDefinition = "text")
    private String reportJson;

    @Column(length = 64)
    private String operator;

    @Column(name = "create_time")
    private LocalDateTime createTime;

    public String getId() {
        return id;
    }

    public void setId(String id) {
        this.id = id;
    }

    public String getFilename() {
        return filename;
    }

    public void setFilename(String filename) {
        this.filename = filename;
    }

    public String getFileSha256() {
        return fileSha256;
    }

    public void setFileSha256(String fileSha256) {
        this.fileSha256 = fileSha256;
    }

    public Integer getParsedRows() {
        return parsedRows;
    }

    public void setParsedRows(Integer parsedRows) {
        this.parsedRows = parsedRows;
    }

    public Integer getMatchedTables() {
        return matchedTables;
    }

    public void setMatchedTables(Integer matchedTables) {
        this.matchedTables = matchedTables;
    }

    public Integer getMatchedFields() {
        return matchedFields;
    }

    public void setMatchedFields(Integer matchedFields) {
        this.matchedFields = matchedFields;
    }

    public Integer getUnmatchedTables() {
        return unmatchedTables;
    }

    public void setUnmatchedTables(Integer unmatchedTables) {
        this.unmatchedTables = unmatchedTables;
    }

    public Integer getUnmatchedFields() {
        return unmatchedFields;
    }

    public void setUnmatchedFields(Integer unmatchedFields) {
        this.unmatchedFields = unmatchedFields;
    }

    public String getReportJson() {
        return reportJson;
    }

    public void setReportJson(String reportJson) {
        this.reportJson = reportJson;
    }

    public String getOperator() {
        return operator;
    }

    public void setOperator(String operator) {
        this.operator = operator;
    }

    public LocalDateTime getCreateTime() {
        return createTime;
    }

    public void setCreateTime(LocalDateTime createTime) {
        this.createTime = createTime;
    }
}
