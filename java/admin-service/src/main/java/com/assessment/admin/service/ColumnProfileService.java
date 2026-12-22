/*
 * 定位与作用：数据集注解弹窗“取值范围 / 数据示例”列的只读采样服务，只供 admin 注解接口调用。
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
 * 定位与作用：为数据集注解界面提供“取值范围 / 数据示例”的只读采样。
 *
 * <p>采样结果仅用于界面展示，不写入字段注解；用户手工修改后的覆盖值由
 * {@code ass_field_annotation.value_range / data_sample} 单独保存。
 * 查询全部通过 {@link SqlExecutionService} 的只读通道执行，并限制列数、单列取值数与缓存时长，
 * 避免宽表/大表打开注解弹窗时压垮业务库。</p>
 */
@Service
public class ColumnProfileService {

    private static final Logger logger = LoggerFactory.getLogger(ColumnProfileService.class);

    /** 安全标识符：与 SqlExecutionService 同口径，避免采样 SQL 拼接特殊字符。 */
    private static final Pattern SAFE_IDENT =
            Pattern.compile("^[A-Za-z_\\u4e00-\\u9fa5][A-Za-z0-9_$\\u4e00-\\u9fa5]*$");
    private static final Pattern SAFE_TABLE =
            Pattern.compile("^[A-Za-z_\\u4e00-\\u9fa5][A-Za-z0-9_$\\u4e00-\\u9fa5]*(\\.[A-Za-z_\\u4e00-\\u9fa5][A-Za-z0-9_$\\u4e00-\\u9fa5]*){0,2}$");

    private static final long CACHE_TTL_MS = 5L * 60 * 1000;
    private static final int CACHE_MAX = 100;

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

    private final Map<String, CachedProfile> cache = new ConcurrentHashMap<>();

    private static final class CachedProfile {
        final Map<String, Object> profiles;
        final long at;

        CachedProfile(Map<String, Object> profiles, long at) {
            this.profiles = profiles;
            this.at = at;
        }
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
        if (tableName.isEmpty() || !SAFE_TABLE.matcher(tableName).matches()) {
            return result;
        }
        if (ds.getDatabaseId() == null || ds.getDatabaseId().isBlank()) {
            return result;
        }
        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(ds.getDatabaseId());
        if (optDb.isEmpty()) {
            return result;
        }

        String cacheKey = datasetId + "|" + tableName + "|" + columns.size()
                + "|" + Math.max(1, sampleValues);
        CachedProfile cached = cache.get(cacheKey);
        if (cached != null && System.currentTimeMillis() - cached.at < CACHE_TTL_MS) {
            result.put("profiles", cached.profiles);
            return result;
        }

        String style = sqlExecutionService.quoteStyle(optDb.get());
        String quotedTable = sqlExecutionService.quoteQualified(style, tableName);
        Set<String> sensitive = new LinkedHashSet<>();
        for (String item : Objects.toString(ds.getSensitiveColumns(), "").split(",")) {
            if (!item.isBlank()) {
                sensitive.add(item.trim().toLowerCase(Locale.ROOT));
            }
        }

        Map<String, Object> profiles = new LinkedHashMap<>();
        int processed = 0;
        Set<String> skipped = new LinkedHashSet<>();
        int limit = Math.max(1, sampleValues);
        for (Map<String, Object> column : columns) {
            if (column == null) {
                continue;
            }
            String columnName = Objects.toString(column.get("columnName"), "").trim();
            if (columnName.isEmpty()) {
                continue;
            }
            if (processed >= Math.max(1, maxColumns)) {
                skipped.add(columnName);
                continue;
            }
            String lower = columnName.toLowerCase(Locale.ROOT);
            if (!SAFE_IDENT.matcher(columnName).matches() || sensitive.contains(lower)) {
                skipped.add(columnName);
                continue;
            }
            processed++;
            try {
                Map<String, Object> item = profileColumn(ds.getId(), quotedTable, style,
                        columnName, Objects.toString(column.get("dataType"), ""), limit);
                if (item != null) {
                    profiles.put(columnName, item);
                }
            } catch (Exception e) {
                logger.debug("列画像采样跳过 dataset={} column={}: {}", ds.getId(), columnName, e.getMessage());
            }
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

    /** 采样单列：取值样例 + 数值/时间列的最小最大值。 */
    private Map<String, Object> profileColumn(String datasetId, String quotedTable, String style,
                                              String columnName, String dataType, int limit) {
        String quotedColumn = sqlExecutionService.quoteIdentifier(style, columnName);
        String sampleSql = "SELECT " + quotedColumn + " AS sample_value, COUNT(*) AS sample_count"
                + " FROM " + quotedTable
                + " WHERE " + quotedColumn + " IS NOT NULL"
                + " GROUP BY " + quotedColumn
                + " ORDER BY sample_count DESC";
        Map<String, Object> samplePayload = sqlExecutionService.executeSql(datasetId, sampleSql, limit);
        List<String> samples = new ArrayList<>();
        boolean truncated = false;
        if (samplePayload != null && Boolean.TRUE.equals(samplePayload.get("success"))) {
            truncated = Boolean.TRUE.equals(samplePayload.get("truncated"));
            if (samplePayload.get("rows") instanceof List<?> rows) {
                for (Object row : rows) {
                    if (!(row instanceof Map<?, ?> map)) {
                        continue;
                    }
                    Object value = valueIgnoreCase(map, "sample_value");
                    if (value != null && !value.toString().isBlank()) {
                        samples.add(value.toString());
                    }
                }
            }
        }

        String range = "";
        if (isOrderedType(dataType)) {
            String rangeSql = "SELECT MIN(" + quotedColumn + ") AS min_value, MAX(" + quotedColumn
                    + ") AS max_value FROM " + quotedTable;
            Map<String, Object> rangePayload = sqlExecutionService.executeSql(datasetId, rangeSql, 1);
            if (rangePayload != null && Boolean.TRUE.equals(rangePayload.get("success"))
                    && rangePayload.get("rows") instanceof List<?> rows && !rows.isEmpty()
                    && rows.get(0) instanceof Map<?, ?> row) {
                String min = Objects.toString(valueIgnoreCase(row, "min_value"), "").trim();
                String max = Objects.toString(valueIgnoreCase(row, "max_value"), "").trim();
                if (!min.isEmpty() || !max.isEmpty()) {
                    range = min + " ~ " + max;
                }
            }
        } else if (!samples.isEmpty()) {
            range = String.join("、", samples) + (truncated ? " 等" : "");
        }

        Map<String, Object> profile = new LinkedHashMap<>();
        profile.put("range", range);
        profile.put("samples", samples);
        profile.put("truncated", truncated);
        return profile;
    }

    /** 是否为可比较大小的数值/时间类型（只有这类列才有“最小~最大”的取值范围）。 */
    private boolean isOrderedType(String dataType) {
        String low = Objects.toString(dataType, "").toLowerCase(Locale.ROOT);
        // 按完整类型词匹配，避免 point/linestring 等几何类型被 "int" 误命中
        return low.matches(".*\\b(bigint|smallint|tinyint|mediumint|int|integer|int2|int4|int8"
                + "|number|numeric|decimal|dec|float|double|real|date|datetime|timestamp|time|year)\\b.*");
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
