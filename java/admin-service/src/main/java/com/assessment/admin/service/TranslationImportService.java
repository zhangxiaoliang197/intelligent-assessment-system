package com.assessment.admin.service;

import com.assessment.admin.model.AnnotationImport;
import com.assessment.admin.model.Dataset;
import com.assessment.admin.model.FieldAnnotation;
import com.assessment.admin.model.TextTranslation;
import com.assessment.admin.repository.AnnotationImportRepository;
import com.assessment.admin.repository.DatasetRepository;
import com.assessment.admin.repository.FieldAnnotationRepository;
import com.assessment.admin.repository.TextTranslationRepository;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.multipart.MultipartFile;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

/**
 * 注解翻译 Excel 导入服务。
 *
 * <p>定位与作用：解析内网"数据字典"Excel（多 sheet、多表块并排、双层表头、合并单元格），
 * 匹配到已注册的数据集与字段，以覆盖式 upsert 写入翻译表；同时提供导入预览（dryRun）、
 * 模板下载、按批次回滚。翻译只作为人工注解与物理列注释之间的兜底层，不覆盖人工注解。</p>
 *
 * <p>坐标/时间等角色仍由 AI 草稿与人工注解决定，Excel 只提供"字段含义"这一事实。</p>
 */
@Service
public class TranslationImportService {

    /** 每张表固定 4 列：字段名称 / 数据类型 / 字段含义 / 数据来源(备注) */
    private static final int TABLE_WIDTH = 4;
    /** 连续空行达到该值即认为表块结束 */
    private static final int MAX_BLANK_STREAK = 5;
    /** 报告里每类清单最多返回的条目数，避免响应体过大 */
    private static final int MAX_REPORT_ITEMS = 200;

    private final DatasetRepository datasetRepo;
    private final FieldAnnotationRepository fieldAnnotationRepo;
    private final TextTranslationRepository translationRepo;
    private final AnnotationImportRepository importRepo;
    private final ObjectMapper mapper = new ObjectMapper();

    public TranslationImportService(DatasetRepository datasetRepo,
                                    FieldAnnotationRepository fieldAnnotationRepo,
                                    TextTranslationRepository translationRepo,
                                    AnnotationImportRepository importRepo) {
        this.datasetRepo = datasetRepo;
        this.fieldAnnotationRepo = fieldAnnotationRepo;
        this.translationRepo = translationRepo;
        this.importRepo = importRepo;
    }

    // ─────────────────────────────────────────────────────────────
    // 对外入口
    // ─────────────────────────────────────────────────────────────

    /**
     * 导入（或预览）翻译 Excel。
     *
     * @param file       上传的 xlsx
     * @param databaseId 目标数据源 id；为空时在全部数据集里匹配，重名会进入歧义清单
     * @param dryRun     true 只解析并返回报告，不落库
     * @param operator   操作人
     * @return 导入报告
     */
    @Transactional
    public Map<String, Object> importExcel(MultipartFile file, String databaseId,
                                           boolean dryRun, String operator) throws IOException {
        if (file == null || file.isEmpty()) {
            throw new IllegalArgumentException("请选择 Excel 文件");
        }
        String filename = file.getOriginalFilename() == null ? "" : file.getOriginalFilename();
        String lower = filename.toLowerCase(Locale.ROOT);
        if (!lower.endsWith(".xlsx")) {
            throw new IllegalArgumentException("仅支持 .xlsx 文件，请用 Excel 另存为 xlsx 后再导入（xls 为旧二进制格式，无法解析）");
        }
        byte[] bytes = file.getBytes();
        List<ParsedTable> tables = parseTables(bytes);
        if (tables.isEmpty()) {
            throw new IllegalArgumentException("未识别到任何表块：请确认第 1 行为表名，第 2 行为「字段名称 / 数据类型 / 字段含义 / 数据来源」");
        }

        MatchOutcome outcome = match(tables, databaseId);
        Map<String, Object> report = buildReport(tables, outcome, dryRun, databaseId);

        if (!dryRun) {
            String batchId = "ti_" + UUID.randomUUID().toString().replace("-", "").substring(0, 8);
            int written = persist(outcome, databaseId, batchId);
            report.put("batchId", batchId);
            report.put("written", written);
            saveImportRecord(batchId, filename, sha256(bytes), tables, outcome, report, operator);
        }
        return report;
    }

    /** 当前生效的翻译列表。 */
    public List<Map<String, Object>> list(String databaseId, String tableName) {
        List<TextTranslation> rows;
        if (databaseId != null && !databaseId.isBlank() && tableName != null && !tableName.isBlank()) {
            rows = translationRepo.findByDatabaseIdAndTableName(databaseId, tableName);
        } else if (databaseId != null && !databaseId.isBlank()) {
            rows = translationRepo.findByDatabaseId(databaseId);
        } else {
            rows = translationRepo.findAll();
        }
        List<Map<String, Object>> out = new ArrayList<>();
        for (TextTranslation row : rows) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("id", row.getId());
            item.put("databaseId", row.getDatabaseId());
            item.put("tableName", row.getTableName());
            item.put("columnName", row.getColumnName());
            item.put("text", row.getText());
            item.put("source", row.getSource());
            item.put("batchId", row.getBatchId());
            item.put("updateTime", row.getUpdateTime() == null ? "" : row.getUpdateTime().toString());
            out.add(item);
        }
        return out;
    }

    /** 导入历史（最近 50 条）。 */
    public List<Map<String, Object>> history() {
        List<Map<String, Object>> out = new ArrayList<>();
        for (AnnotationImport item : importRepo.findTop50ByOrderByCreateTimeDesc()) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("batchId", item.getId());
            row.put("filename", item.getFilename());
            row.put("parsedRows", item.getParsedRows());
            row.put("matchedTables", item.getMatchedTables());
            row.put("matchedFields", item.getMatchedFields());
            row.put("unmatchedTables", item.getUnmatchedTables());
            row.put("unmatchedFields", item.getUnmatchedFields());
            row.put("operator", item.getOperator());
            row.put("createTime", item.getCreateTime() == null ? "" : item.getCreateTime().toString());
            out.add(row);
        }
        return out;
    }

    /** 按批次回滚：删除该批次写入的翻译行与批次记录。 */
    @Transactional
    public Map<String, Object> rollback(String batchId) {
        if (batchId == null || batchId.isBlank()) {
            throw new IllegalArgumentException("批次 id 不能为空");
        }
        List<TextTranslation> rows = translationRepo.findByBatchId(batchId);
        translationRepo.deleteByBatchId(batchId);
        importRepo.deleteById(batchId);
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("success", true);
        result.put("message", "已回滚批次 " + batchId + "，删除 " + rows.size() + " 条翻译");
        result.put("deleted", rows.size());
        return result;
    }

    /** 生成标准模板 xlsx（单 sheet、两个表块示例、双层表头）。 */
    public byte[] buildTemplate() throws IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        try (ZipOutputStream zos = new ZipOutputStream(bos)) {
            putEntry(zos, "[Content_Types].xml", """
                    <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
                    <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
                    <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
                    <Default Extension="xml" ContentType="application/xml"/>
                    <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
                    <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
                    </Types>""");
            putEntry(zos, "_rels/.rels", """
                    <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
                    <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
                    <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
                    </Relationships>""");
            putEntry(zos, "xl/workbook.xml", """
                    <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
                    <workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
                              xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
                    <sheets><sheet name="翻译模板" sheetId="1" r:id="rId1"/></sheets>
                    </workbook>""");
            putEntry(zos, "xl/_rels/workbook.xml.rels", """
                    <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
                    <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
                    <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
                    </Relationships>""");
            putEntry(zos, "xl/worksheets/sheet1.xml", templateSheetXml());
        }
        return bos.toByteArray();
    }

    private String templateSheetXml() {
        String[] headers = {"字段名称", "数据类型", "字段含义", "数据来源(备注)"};
        StringBuilder sb = new StringBuilder();
        sb.append("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>");
        sb.append("<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData>");
        // 第 1 行：两个表名，各占 4 列
        sb.append("<row r=\"1\">");
        sb.append(inlineCell("A1", "示例表A"));
        sb.append(inlineCell("E1", "示例表B"));
        sb.append("</row>");
        // 第 2 行：次表头
        sb.append("<row r=\"2\">");
        String[] cols = {"A", "B", "C", "D", "E", "F", "G", "H"};
        for (int i = 0; i < 8; i++) {
            sb.append(inlineCell(cols[i] + "2", headers[i % 4]));
        }
        sb.append("</row>");
        // 示例数据
        String[][] rows = {
                {"id", "varchar", "编号", "来自业务库"},
                {"jd", "decimal", "经度", "来自业务库"},
                {"wd", "decimal", "纬度", "来自业务库"}
        };
        for (int i = 0; i < rows.length; i++) {
            int r = i + 3;
            sb.append("<row r=\"").append(r).append("\">");
            sb.append(inlineCell("A" + r, rows[i][0]));
            sb.append(inlineCell("B" + r, rows[i][1]));
            sb.append(inlineCell("C" + r, rows[i][2]));
            sb.append(inlineCell("D" + r, rows[i][3]));
            sb.append(inlineCell("E" + r, rows[i][0]));
            sb.append(inlineCell("F" + r, rows[i][1]));
            sb.append(inlineCell("G" + r, rows[i][2]));
            sb.append(inlineCell("H" + r, rows[i][3]));
            sb.append("</row>");
        }
        sb.append("</sheetData>");
        sb.append("<mergeCells count=\"2\"><mergeCell ref=\"A1:D1\"/><mergeCell ref=\"E1:H1\"/></mergeCells>");
        sb.append("</worksheet>");
        return sb.toString();
    }

    private String inlineCell(String ref, String text) {
        return "<c r=\"" + ref + "\" t=\"inlineStr\"><is><t>" + escapeXml(text) + "</t></is></c>";
    }

    private void putEntry(ZipOutputStream zos, String name, String content) throws IOException {
        zos.putNextEntry(new ZipEntry(name));
        zos.write(content.getBytes(StandardCharsets.UTF_8));
        zos.closeEntry();
    }

    // ─────────────────────────────────────────────────────────────
    // 解析：多 sheet、多表块、双层表头
    // ─────────────────────────────────────────────────────────────

    /** 解析后的字段信息。 */
    private static final class ParsedField {
        final String name;
        final String type;
        final String meaning;
        final String remark;

        ParsedField(String name, String type, String meaning, String remark) {
            this.name = name;
            this.type = type;
            this.meaning = meaning;
            this.remark = remark;
        }
    }

    /** 解析后的表块。 */
    private static final class ParsedTable {
        final String sheet;
        final String tableName;
        final Map<String, ParsedField> fields = new LinkedHashMap<>();

        ParsedTable(String sheet, String tableName) {
            this.sheet = sheet;
            this.tableName = tableName;
        }
    }

    private List<ParsedTable> parseTables(byte[] bytes) throws IOException {
        List<XlsxReader.SheetData> sheets = XlsxReader.read(new ByteArrayInputStream(bytes));
        List<ParsedTable> tables = new ArrayList<>();
        for (XlsxReader.SheetData sheet : sheets) {
            if (sheet.rowCount() < 3) {
                continue;
            }
            List<int[]> spans = detectSpans(sheet);
            for (int[] span : spans) {
                int start = span[0];
                int width = Math.min(TABLE_WIDTH, Math.max(1, span[1] - span[0] + 1));
                String tableName = sheet.cell(0, start).trim();
                if (tableName.isEmpty()) {
                    tableName = sheet.getName().trim();
                }
                if (tableName.isEmpty()) {
                    continue;
                }
                ParsedTable table = new ParsedTable(sheet.getName(), tableName);
                int[] roleCols = resolveRoleColumns(sheet, start, width);
                int blankStreak = 0;
                for (int r = 2; r < sheet.rowCount(); r++) {
                    String name = cellAt(sheet, r, roleCols[0]);
                    String type = cellAt(sheet, r, roleCols[1]);
                    String meaning = cellAt(sheet, r, roleCols[2]);
                    String remark = cellAt(sheet, r, roleCols[3]);
                    if (name.isEmpty() && type.isEmpty() && meaning.isEmpty() && remark.isEmpty()) {
                        blankStreak++;
                        if (blankStreak >= MAX_BLANK_STREAK) {
                            break;
                        }
                        continue;
                    }
                    blankStreak = 0;
                    if (name.isEmpty()) {
                        continue;
                    }
                    // 同一表块内同名字段只取第一次出现
                    table.fields.putIfAbsent(name.toLowerCase(Locale.ROOT), new ParsedField(name, type, meaning, remark));
                }
                if (!table.fields.isEmpty()) {
                    tables.add(table);
                }
            }
        }
        return tables;
    }

    /**
     * 找出第 0 行里每个表块的起始列与结束列。
     * 合并单元格只取左上角，避免同一表名按合并宽度被识别成多个块。
     */
    private List<int[]> detectSpans(XlsxReader.SheetData sheet) {
        int maxCol = Math.max(0, sheet.maxColumn());
        List<Integer> starts = new ArrayList<>();
        for (int col = 0; col <= maxCol; col++) {
            String text = sheet.cell(0, col).trim();
            if (text.isEmpty() || sheet.isMergeContinuation(0, col)) {
                continue;
            }
            starts.add(col);
        }
        List<int[]> spans = new ArrayList<>();
        if (starts.isEmpty()) {
            // 兜底：没有表名行时，把整张 sheet 当作一个 4 列表
            spans.add(new int[]{0, Math.min(TABLE_WIDTH - 1, maxCol)});
            return spans;
        }
        for (int i = 0; i < starts.size(); i++) {
            int start = starts.get(i);
            int end;
            int[] merge = sheet.mergeAt(0, start);
            if (merge != null) {
                end = merge[3];
            } else if (i + 1 < starts.size()) {
                end = starts.get(i + 1) - 1;
            } else {
                end = Math.min(start + TABLE_WIDTH - 1, maxCol);
            }
            if (end < start) {
                end = start;
            }
            spans.add(new int[]{start, end});
        }
        return spans;
    }

    /** 解析第 1 行的四个次表头，得到各角色对应的列号。 */
    private int[] resolveRoleColumns(XlsxReader.SheetData sheet, int start, int width) {
        int[] cols = new int[]{start, start + 1, start + 2, start + 3};
        for (int i = 0; i < width; i++) {
            int col = start + i;
            int role = roleOf(sheet.cell(1, col));
            if (role >= 0) {
                cols[role] = col;
            }
        }
        return cols;
    }

    /** 次表头 → 角色下标：0 字段名称、1 数据类型、2 字段含义、3 备注；无法识别返回 -1。 */
    private int roleOf(String header) {
        String h = header == null ? "" : header.replaceAll("\\s+", "").toLowerCase(Locale.ROOT);
        if (h.isEmpty()) {
            return -1;
        }
        if (h.contains("字段名") || h.contains("字段名称") || h.contains("列名") || h.contains("英文名")
                || h.equals("column") || h.contains("columnname") || h.contains("field")) {
            return 0;
        }
        if (h.contains("数据类型") || h.contains("字段类型") || h.equals("类型")
                || h.contains("type")) {
            return 1;
        }
        if (h.contains("含义") || h.contains("中文名") || h.contains("说明") || h.contains("翻译")
                || h.contains("注释") || h.contains("comment") || h.contains("meaning")) {
            return 2;
        }
        if (h.contains("来源") || h.contains("备注") || h.contains("remark") || h.contains("note")
                || h.contains("source")) {
            return 3;
        }
        return -1;
    }

    private String cellAt(XlsxReader.SheetData sheet, int row, int col) {
        if (col < 0) {
            return "";
        }
        return sheet.cell(row, col).trim();
    }

    // ─────────────────────────────────────────────────────────────
    // 匹配数据集与字段
    // ─────────────────────────────────────────────────────────────

    private static final class MatchedField {
        final Dataset dataset;
        final ParsedField field;

        MatchedField(Dataset dataset, ParsedField field) {
            this.dataset = dataset;
            this.field = field;
        }
    }

    private static final class MatchOutcome {
        final List<MatchedField> matched = new ArrayList<>();
        final List<String> unmatchedTables = new ArrayList<>();
        final List<String> unmatchedFields = new ArrayList<>();
        final List<String> ambiguousTables = new ArrayList<>();
        int parsedRows;
    }

    private MatchOutcome match(List<ParsedTable> tables, String databaseId) {
        List<Dataset> datasets = (databaseId == null || databaseId.isBlank())
                ? datasetRepo.findAll()
                : datasetRepo.findByDatabaseId(databaseId);

        Map<String, List<Dataset>> tableIndex = new LinkedHashMap<>();
        for (Dataset ds : datasets) {
            if (ds.getTableName() == null || ds.getTableName().isBlank()) {
                continue;
            }
            tableIndex.computeIfAbsent(normalize(ds.getTableName()), key -> new ArrayList<>()).add(ds);
        }

        MatchOutcome outcome = new MatchOutcome();
        for (ParsedTable table : tables) {
            outcome.parsedRows += table.fields.size();
            List<Dataset> candidates = tableIndex.get(normalize(table.tableName));
            if (candidates == null || candidates.isEmpty()) {
                outcome.unmatchedTables.add(table.tableName);
                continue;
            }
            if (candidates.size() > 1) {
                outcome.ambiguousTables.add(table.tableName + "（命中 " + candidates.size() + " 个数据集，请指定数据源）");
                continue;
            }
            Dataset ds = candidates.get(0);
            Set<String> knownColumns = new LinkedHashSet<>();
            for (FieldAnnotation annotation : fieldAnnotationRepo.findByDatasetId(ds.getId())) {
                knownColumns.add(normalize(annotation.getColumnName()));
            }
            boolean hasAnnotations = !knownColumns.isEmpty();
            for (ParsedField field : table.fields.values()) {
                boolean known = !hasAnnotations || knownColumns.contains(normalize(field.name));
                if (known) {
                    outcome.matched.add(new MatchedField(ds, field));
                } else {
                    outcome.unmatchedFields.add(table.tableName + "." + field.name);
                }
            }
        }
        return outcome;
    }

    private String normalize(String raw) {
        if (raw == null) {
            return "";
        }
        String text = raw.trim().replace("\"", "").replace("`", "")
                .replace("[", "").replace("]", "");
        int dot = text.lastIndexOf('.');
        if (dot >= 0) {
            text = text.substring(dot + 1);
        }
        return text.trim().toLowerCase(Locale.ROOT);
    }

    // ─────────────────────────────────────────────────────────────
    // 写库 / 报告
    // ─────────────────────────────────────────────────────────────

    /** 覆盖式 upsert，返回实际写入（新增或更新）的行数。 */
    private int persist(MatchOutcome outcome, String databaseId, String batchId) {
        if (outcome.matched.isEmpty()) {
            return 0;
        }
        List<TextTranslation> existing = (databaseId == null || databaseId.isBlank())
                ? translationRepo.findAll()
                : translationRepo.findByDatabaseId(databaseId);
        Map<String, TextTranslation> index = new LinkedHashMap<>();
        for (TextTranslation row : existing) {
            index.put(key(row.getDatabaseId(), row.getTableName(), row.getColumnName()), row);
        }
        List<TextTranslation> changed = new ArrayList<>();
        for (MatchedField item : outcome.matched) {
            String meaning = item.field.meaning == null ? "" : item.field.meaning.trim();
            if (meaning.isEmpty()) {
                continue;
            }
            String table = item.dataset.getTableName();
            String dbId = item.dataset.getDatabaseId();
            String key = key(dbId, table, item.field.name);
            TextTranslation row = index.get(key);
            if (row == null) {
                row = new TextTranslation();
                row.setId("tt_" + UUID.randomUUID().toString().replace("-", "").substring(0, 10));
                row.setDatabaseId(dbId);
                row.setTableName(table);
                row.setColumnName(item.field.name);
                index.put(key, row);
            }
            row.setText(meaning);
            row.setSource("excel");
            row.setBatchId(batchId);
            row.setUpdateTime(LocalDateTime.now());
            changed.add(row);
        }
        translationRepo.saveAll(changed);
        return changed.size();
    }

    private void saveImportRecord(String batchId, String filename, String sha256,
                                  List<ParsedTable> tables, MatchOutcome outcome,
                                  Map<String, Object> report, String operator) {
        AnnotationImport record = new AnnotationImport();
        record.setId(batchId);
        record.setFilename(filename);
        record.setFileSha256(sha256);
        record.setParsedRows(outcome.parsedRows);
        record.setMatchedTables(report.get("matchedTables") == null ? 0 : ((Number) report.get("matchedTables")).intValue());
        record.setMatchedFields(report.get("matchedFields") == null ? 0 : ((Number) report.get("matchedFields")).intValue());
        record.setUnmatchedTables(outcome.unmatchedTables.size());
        record.setUnmatchedFields(outcome.unmatchedFields.size());
        record.setOperator(operator == null || operator.isBlank() ? "admin" : operator);
        record.setCreateTime(LocalDateTime.now());
        try {
            record.setReportJson(mapper.writeValueAsString(report));
        } catch (Exception e) {
            record.setReportJson("{}");
        }
        importRepo.save(record);
    }

    private Map<String, Object> buildReport(List<ParsedTable> tables, MatchOutcome outcome,
                                            boolean dryRun, String databaseId) {
        Set<String> matchedTableNames = new LinkedHashSet<>();
        List<Map<String, Object>> samples = new ArrayList<>();
        for (MatchedField item : outcome.matched) {
            matchedTableNames.add(item.dataset.getTableName());
            if (samples.size() < 10 && item.field.meaning != null && !item.field.meaning.isBlank()) {
                Map<String, Object> sample = new LinkedHashMap<>();
                sample.put("table", item.dataset.getTableName());
                sample.put("column", item.field.name);
                sample.put("meaning", item.field.meaning);
                samples.add(sample);
            }
        }
        Map<String, Object> report = new LinkedHashMap<>();
        report.put("success", true);
        report.put("dryRun", dryRun);
        report.put("databaseId", databaseId == null ? "" : databaseId);
        report.put("tables", tables.size());
        report.put("parsedRows", outcome.parsedRows);
        report.put("matchedTables", matchedTableNames.size());
        report.put("matchedFields", outcome.matched.size());
        report.put("unmatchedTables", cap(outcome.unmatchedTables));
        report.put("unmatchedFields", cap(outcome.unmatchedFields));
        report.put("ambiguousTables", cap(outcome.ambiguousTables));
        report.put("samples", samples);
        List<String> notes = new ArrayList<>();
        if (outcome.parsedRows == 0) {
            notes.add("没有解析到任何字段行，请检查表格结构");
        }
        if (!outcome.ambiguousTables.isEmpty()) {
            notes.add("存在同名表命中多个数据集，请在上方先选择数据源后重新导入");
        }
        if (!outcome.unmatchedTables.isEmpty()) {
            notes.add("有表未匹配到已注册数据集，请先在「选择数据集」中注册");
        }
        report.put("notes", notes);
        return report;
    }

    private List<String> cap(List<String> items) {
        if (items.size() <= MAX_REPORT_ITEMS) {
            return items;
        }
        List<String> capped = new ArrayList<>(items.subList(0, MAX_REPORT_ITEMS));
        capped.add("……其余 " + (items.size() - MAX_REPORT_ITEMS) + " 条已省略");
        return capped;
    }

    private String key(String databaseId, String table, String column) {
        return (databaseId == null ? "" : databaseId) + "|" + normalize(table) + "|" + normalize(column);
    }

    private String sha256(byte[] bytes) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hash = digest.digest(bytes);
            StringBuilder sb = new StringBuilder();
            for (byte b : hash) {
                sb.append(String.format("%02x", b));
            }
            return sb.toString();
        } catch (Exception e) {
            return "";
        }
    }

    private String escapeXml(String text) {
        if (text == null) {
            return "";
        }
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace("\"", "&quot;").replace("'", "&apos;");
    }
}
