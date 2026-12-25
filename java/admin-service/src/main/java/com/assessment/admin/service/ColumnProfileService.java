/*
 * 定位与作用：数据集注解“取值范围 / 数据示例”及 AI 注解取值的统一只读采样服务。
 */
package com.assessment.admin.service;

import com.assessment.admin.model.DatabaseConfig;
import com.assessment.admin.model.Dataset;
import com.assessment.admin.repository.DatabaseConfigRepository;
import com.assessment.admin.repository.DatasetRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Pattern;

/**
 * 定位与作用：数据集注解弹窗“取值范围 / 数据示例”列的只读采样，同时为 AI 含义补充提供取值样例。
 *
 * <p>采样结果仅用于展示与 AI 提示，不写入字段注解；用户手工修改后的覆盖值由
 * {@code ass_field_annotation.value_range / data_sample} 单独保存。</p>
 *
 * <p>性能设计：不再逐列执行 GROUP BY 全表聚合，而是用一条带投影的受限行查询
 * （JDBC setMaxRows，跨库兼容）读取少量样本，在 Java 内统计去重样例；数值/时间列的
 * 最小/最大值合并为一条聚合查询。超长文本会截断，二进制/大对象/几何类型直接跳过。</p>
 */
@Service
public class ColumnProfileService {

    private static final Logger logger = LoggerFactory.getLogger(ColumnProfileService.class);

    /** 安全标识符：与 SqlExecutionService 同口径，避免采样 SQL 拼接特殊字符。 */
    private static final Pattern SAFE_IDENT =
            Pattern.compile("^[A-Za-z_\\u4e00-\\u9fa5][A-Za-z0-9_$\\u4e00-\\u9fa5]*$");
    private static final Pattern SAFE_TABLE =
            Pattern.compile("^[A-Za-z_\\u4e00-\\u9fa5][A-Za-z0-9_$\\u4e00-\\u9fa5]*(\\.[A-Za-z_\\u4e00-\\u9fa5][A-Za-z0-9_$\\u4e00-\\u9fa5]*){0,2}$");

    /** 可比较大小的数值/时间类型（按完整类型词匹配，避免 point/linestring 等几何类型被 int 误命中）。 */
    private static final Pattern ORDERED_TYPE = Pattern.compile(
            ".*\\b(bigint|smallint|tinyint|mediumint|int|integer|int2|int4|int8"
                    + "|number|numeric|decimal|dec|float|double|real|date|datetime|timestamp|time|year)\\b.*");

    /** 不参与采样的二进制/大对象/几何类型，避免读取并把超大内容带进响应。 */
    private static final Pattern UNSUPPORTED_TYPE = Pattern.compile(
            ".*\\b(binary|varbinary|blob|tinyblob|mediumblob|longblob|bytea|raw|image|clob|nclob"
                    + "|geometry|geography|point|linestring|polygon|multipoint|multilinestring"
                    + "|multipolygon|geometrycollection|wkb)\\b.*");

    private static final long CACHE_TTL_MS = 5L * 60 * 1000;
    private static final int CACHE_MAX = 100;
    /** 单列最多统计的不同取值个数，防止高基数列占用过多内存。 */
    private static final int MAX_DISTINCT_PER_COLUMN = 200;

    @Autowired
    private DatasetRepository datasetRepo;

    @Autowired
    private DatabaseConfigRepository dbConfigRepo;

    @Autowired
    private SqlExecutionService sqlExecutionService;

    /** 单次画像最多覆盖的列数。 */
    @Value("${annotation.profile.max-columns:60}")
    private int maxColumns = 60;

    /** 单列最多返回的取值样例数。 */
    @Value("${annotation.profile.samples:8}")
    private int sampleValues = 8;

    /** 单次采样最多读取的行数（按行限流，不再做全表 GROUP BY）。 */
    @Value("${annotation.profile.sample-rows:200}")
    private int sampleRows = 200;

    /** 单个样例值最大长度，超出截断并加省略号。 */
    @Value("${annotation.profile.max-value-length:120}")
    private int maxValueLength = 120;

    private final Map<String, CachedProfile> cache = new ConcurrentHashMap<>();

    private static final class CachedProfile {
        final Map<String, Object> profiles;
        final long at;

        CachedProfile(Map<String, Object> profiles, long at) {
            this.profiles = profiles;
            this.at = at;
        }
    }

    /** 列元信息（列名 + 数据类型）。 */
    private static final class ColumnMeta {
        final String name;
        final String dataType;

        ColumnMeta(String name, String dataType) {
            this.name = name;
            this.dataType = dataType == null ? "" : dataType;
        }
    }

    /** 一次投影查询得到的各列样例。 */
    private static final class SampleSnapshot {
        final Map<String, List<String>> samples = new LinkedHashMap<>();
        final Map<String, Boolean> truncated = new LinkedHashMap<>();
    }

    /**
     * 采样数据集各字段的取值范围与数据示例。
     *
     * @param datasetId 数据集 ID
     * @param columns   表结构列（每项含 columnName/dataType）
     * @return {@code {success, profiles:{列名:{range, samples, truncated}}, skipped}}
     */
    public Map<String, Object> profile(String datasetId, List<Map<String, Object>> columns) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("success", true);
        result.put("profiles", new LinkedHashMap<String, Object>());
        if (datasetId == null || datasetId.isBlank() || columns == null || columns.isEmpty()) {
            return result;
        }
        Optional<Dataset> optDs = datasetRepo.findById(datasetId);
        if (optDs.isEmpty()) {
            result.put("success", false);
            result.put("message", "数据集不存在");
            return result;
        }
        Dataset ds = optDs.get();
        String tableName = Objects.toString(ds.getTableName(), "").trim();
        if (tableName.isEmpty() || !SAFE_TABLE.matcher(tableName).matches()
                || ds.getDatabaseId() == null || ds.getDatabaseId().isBlank()) {
            return result;
        }
        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(ds.getDatabaseId());
        if (optDb.isEmpty()) {
            return result;
        }

        Set<String> sensitive = sensitiveColumns(ds);
        Set<String> skipped = new LinkedHashSet<>();
        List<ColumnMeta> metas = filterColumns(columns, sensitive, maxColumns, skipped);
        if (metas.isEmpty()) {
            if (!skipped.isEmpty()) {
                result.put("skipped", new ArrayList<>(skipped));
            }
            return result;
        }

        String cacheKey = datasetId + "|" + ds.getDatabaseId() + "|" + tableName + "|"
                + Objects.toString(ds.getSensitiveColumns(), "") + "|" + metaSignature(metas) + "|"
                + Math.max(1, sampleValues) + "|" + Math.max(1, sampleRows) + "|" + Math.max(8, maxValueLength);
        CachedProfile cached = cache.get(cacheKey);
        if (cached != null && System.currentTimeMillis() - cached.at < CACHE_TTL_MS) {
            result.put("profiles", cached.profiles);
            if (!skipped.isEmpty()) {
                result.put("skipped", new ArrayList<>(skipped));
            }
            return result;
        }

        String style = sqlExecutionService.quoteStyle(optDb.get());
        String quotedTable = sqlExecutionService.quoteQualified(style, tableName);
        int limit = Math.max(1, sampleValues);
        SampleSnapshot snapshot = sampleProjection(ds.getId(), quotedTable, style, metas,
                Math.max(20, sampleRows), limit);
        Map<String, String[]> ranges = queryRanges(ds.getId(), quotedTable, style, metas);

        Map<String, Object> profiles = new LinkedHashMap<>();
        for (ColumnMeta meta : metas) {
            List<String> samples = snapshot.samples.getOrDefault(meta.name, List.of());
            boolean truncated = Boolean.TRUE.equals(snapshot.truncated.get(meta.name));
            String range = "";
            if (isOrderedType(meta.dataType)) {
                String[] minMax = ranges.get(meta.name);
                if (minMax != null && (!minMax[0].isEmpty() || !minMax[1].isEmpty())) {
                    range = minMax[0] + " ~ " + minMax[1];
                }
            } else if (!samples.isEmpty()) {
                range = String.join("、", samples) + (truncated ? " 等" : "");
            }
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("range", range);
            item.put("samples", samples);
            item.put("truncated", truncated);
            profiles.put(meta.name, item);
        }
        result.put("profiles", profiles);
        if (!skipped.isEmpty()) {
            result.put("skipped", new ArrayList<>(skipped));
        }
        if (cache.size() > CACHE_MAX) {
            cache.clear();
        }
        cache.put(cacheKey, new CachedProfile(profiles, System.currentTimeMillis()));
        return result;
    }

    /**
     * 供 AI 注释补充复用的取值采样：一次投影查询返回各列样例。
     *
     * @param ds         数据集
     * @param columns    待采样列名
     * @param dataTypes  列类型（可为空；用于跳过二进制/几何列和截断）
     * @param maxCols    最多采样列数
     * @param perColumn  单列最多返回取值数
     * @param notes      采样提示（超出列数限制时追加）
     * @return 列名 → 样例值列表
     */
    public Map<String, List<String>> sampleValues(Dataset ds, List<String> columns,
                                                  Map<String, String> dataTypes,
                                                  int maxCols, int perColumn, List<String> notes) {
        Map<String, List<String>> out = new LinkedHashMap<>();
        if (ds == null || columns == null || columns.isEmpty()) {
            return out;
        }
        String tableName = Objects.toString(ds.getTableName(), "").trim();
        if (tableName.isEmpty() || !SAFE_TABLE.matcher(tableName).matches()
                || ds.getDatabaseId() == null || ds.getDatabaseId().isBlank()) {
            return out;
        }
        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(ds.getDatabaseId());
        if (optDb.isEmpty()) {
            return out;
        }
        Set<String> sensitive = sensitiveColumns(ds);
        List<Map<String, Object>> rawColumns = new ArrayList<>();
        for (String column : columns) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("columnName", column);
            item.put("dataType", dataTypes == null ? "" : dataTypes.getOrDefault(column, ""));
            rawColumns.add(item);
        }
        Set<String> skipped = new LinkedHashSet<>();
        List<ColumnMeta> metas = filterColumns(rawColumns, sensitive,
                Math.max(1, Math.min(maxCols, maxColumns)), skipped);
        if (metas.isEmpty()) {
            return out;
        }
        String style = sqlExecutionService.quoteStyle(optDb.get());
        String quotedTable = sqlExecutionService.quoteQualified(style, tableName);
        SampleSnapshot snapshot = sampleProjection(ds.getId(), quotedTable, style, metas,
                Math.max(20, sampleRows), Math.max(5, perColumn));
        for (ColumnMeta meta : metas) {
            List<String> samples = snapshot.samples.get(meta.name);
            if (samples != null && !samples.isEmpty()) {
                out.put(meta.name, samples);
            }
        }
        return out;
    }

    // ── 采样实现 ──

    /** 一条投影查询读取受限行样本，在内存中统计每列高频样例并截断。 */
    private SampleSnapshot sampleProjection(String datasetId, String quotedTable, String style,
                                            List<ColumnMeta> metas, int rowLimit, int perColumnLimit) {
        SampleSnapshot snapshot = new SampleSnapshot();
        if (metas.isEmpty()) {
            return snapshot;
        }
        StringBuilder sql = new StringBuilder("SELECT ");
        for (int i = 0; i < metas.size(); i++) {
            if (i > 0) {
                sql.append(", ");
            }
            sql.append(sqlExecutionService.quoteIdentifier(style, metas.get(i).name));
        }
        sql.append(" FROM ").append(quotedTable);

        Map<String, Map<String, Integer>> counters = new LinkedHashMap<>();
        Map<String, Boolean> capped = new LinkedHashMap<>();
        for (ColumnMeta meta : metas) {
            counters.put(meta.name, new LinkedHashMap<>());
            capped.put(meta.name, false);
        }
        try {
            Map<String, Object> payload = sqlExecutionService.executeSql(datasetId, sql.toString(), rowLimit);
            if (payload != null && Boolean.TRUE.equals(payload.get("success"))
                    && payload.get("rows") instanceof List<?> rows) {
                for (Object rowObj : rows) {
                    if (!(rowObj instanceof Map<?, ?> row)) {
                        continue;
                    }
                    for (ColumnMeta meta : metas) {
                        Object value = valueByColumn(row, meta.name);
                        String text = normalizeSampleValue(value);
                        if (text.isEmpty()) {
                            continue;
                        }
                        Map<String, Integer> counter = counters.get(meta.name);
                        if (counter.containsKey(text)) {
                            counter.merge(text, 1, Integer::sum);
                        } else if (counter.size() < MAX_DISTINCT_PER_COLUMN) {
                            counter.put(text, 1);
                        } else {
                            capped.put(meta.name, true);
                        }
                    }
                }
            }
        } catch (Exception e) {
            logger.debug("列画像投影采样失败 dataset={}: {}", datasetId, e.getMessage());
        }
        for (ColumnMeta meta : metas) {
            Map<String, Integer> counter = counters.get(meta.name);
            List<Map.Entry<String, Integer>> entries = new ArrayList<>(counter.entrySet());
            entries.sort(Comparator.<Map.Entry<String, Integer>>comparingInt(Map.Entry::getValue)
                    .reversed());
            List<String> samples = new ArrayList<>();
            for (Map.Entry<String, Integer> entry : entries) {
                if (samples.size() >= perColumnLimit) {
                    break;
                }
                samples.add(entry.getKey());
            }
            snapshot.samples.put(meta.name, samples);
            snapshot.truncated.put(meta.name, entries.size() > perColumnLimit || capped.get(meta.name));
        }
        return snapshot;
    }

    /** 所有数值/时间列的 MIN/MAX 合并为一条查询；失败则返回空（界面显示空范围）。 */
    private Map<String, String[]> queryRanges(String datasetId, String quotedTable, String style,
                                              List<ColumnMeta> metas) {
        Map<String, String[]> ranges = new LinkedHashMap<>();
        List<ColumnMeta> ordered = new ArrayList<>();
        for (ColumnMeta meta : metas) {
            if (isOrderedType(meta.dataType)) {
                ordered.add(meta);
            }
        }
        if (ordered.isEmpty()) {
            return ranges;
        }
        StringBuilder sql = new StringBuilder("SELECT ");
        for (int i = 0; i < ordered.size(); i++) {
            if (i > 0) {
                sql.append(", ");
            }
            String quoted = sqlExecutionService.quoteIdentifier(style, ordered.get(i).name);
            sql.append("MIN(").append(quoted).append(") AS min_").append(i)
                    .append(", MAX(").append(quoted).append(") AS max_").append(i);
        }
        sql.append(" FROM ").append(quotedTable);
        try {
            Map<String, Object> payload = sqlExecutionService.executeSql(datasetId, sql.toString(), 1);
            if (payload == null || !Boolean.TRUE.equals(payload.get("success"))
                    || !(payload.get("rows") instanceof List<?> rows) || rows.isEmpty()
                    || !(rows.get(0) instanceof Map<?, ?> row)) {
                return ranges;
            }
            for (int i = 0; i < ordered.size(); i++) {
                String min = Objects.toString(valueIgnoreCase(row, "min_" + i), "").trim();
                String max = Objects.toString(valueIgnoreCase(row, "max_" + i), "").trim();
                if (!min.isEmpty() || !max.isEmpty()) {
                    ranges.put(ordered.get(i).name, new String[]{min, max});
                }
            }
        } catch (Exception e) {
            logger.debug("列画像范围采样失败 dataset={}: {}", datasetId, e.getMessage());
        }
        return ranges;
    }

    // ── 列过滤与工具 ──

    /** 过滤敏感列、非法标识符、不支持的二进制/大对象/几何列，并限制列数。 */
    private List<ColumnMeta> filterColumns(List<Map<String, Object>> columns, Set<String> sensitive,
                                           int limit, Set<String> skipped) {
        List<ColumnMeta> metas = new ArrayList<>();
        for (Map<String, Object> column : columns) {
            if (column == null) {
                continue;
            }
            String columnName = Objects.toString(column.get("columnName"), "").trim();
            if (columnName.isEmpty()) {
                continue;
            }
            if (metas.size() >= Math.max(1, limit)) {
                skipped.add(columnName);
                continue;
            }
            String dataType = Objects.toString(column.get("dataType"), "");
            String lower = columnName.toLowerCase(Locale.ROOT);
            if (!SAFE_IDENT.matcher(columnName).matches() || sensitive.contains(lower)
                    || isUnsupportedType(dataType)) {
                skipped.add(columnName);
                continue;
            }
            metas.add(new ColumnMeta(columnName, dataType));
        }
        return metas;
    }

    /** 解析数据集的敏感列集合（逗号分隔，大小写不敏感）。 */
    private Set<String> sensitiveColumns(Dataset ds) {
        Set<String> sensitive = new LinkedHashSet<>();
        for (String item : Objects.toString(ds.getSensitiveColumns(), "").split(",")) {
            if (!item.isBlank()) {
                sensitive.add(item.trim().toLowerCase(Locale.ROOT));
            }
        }
        return sensitive;
    }

    private String metaSignature(List<ColumnMeta> metas) {
        StringBuilder sb = new StringBuilder();
        for (ColumnMeta meta : metas) {
            sb.append(meta.name).append(':').append(meta.dataType).append(';');
        }
        return sb.toString();
    }

    /** 是否为可比较大小的数值/时间类型（只有这类列才有“最小~最大”的取值范围）。 */
    private boolean isOrderedType(String dataType) {
        String low = Objects.toString(dataType, "").toLowerCase(Locale.ROOT);
        return ORDERED_TYPE.matcher(low).matches();
    }

    /** 是否为不采样的二进制/大对象/几何类型。 */
    private boolean isUnsupportedType(String dataType) {
        String low = Objects.toString(dataType, "").toLowerCase(Locale.ROOT);
        return UNSUPPORTED_TYPE.matcher(low).matches();
    }

    /** 样例值清洗：去除换行与多余空白，超长截断。 */
    private String normalizeSampleValue(Object value) {
        if (value == null) {
            return "";
        }
        String text = value.toString().replaceAll("\\s+", " ").trim();
        if (text.isEmpty()) {
            return "";
        }
        int maxLen = Math.max(8, maxValueLength);
        return text.length() > maxLen ? text.substring(0, maxLen) + "…" : text;
    }

    /** 按列名取值（不同数据库返回的列标签大小写不一致）。 */
    private Object valueByColumn(Map<?, ?> row, String columnName) {
        Object value = valueIgnoreCase(row, columnName);
        if (value != null) {
            return value;
        }
        // 兜底：部分驱动带引号返回列标签
        for (Map.Entry<?, ?> entry : row.entrySet()) {
            if (entry.getKey() == null) {
                continue;
            }
            String key = entry.getKey().toString().replace("\"", "").replace("`", "");
            if (columnName.equalsIgnoreCase(key)) {
                return entry.getValue();
            }
        }
        return null;
    }

    /** 按别名取值（不同数据库返回的列别名大小写不一致）。 */
    private Object valueIgnoreCase(Map<?, ?> row, String alias) {
        for (Map.Entry<?, ?> entry : row.entrySet()) {
            if (entry.getKey() != null && alias.equalsIgnoreCase(entry.getKey().toString())) {
                return entry.getValue();
            }
        }
        return null;
    }
}
