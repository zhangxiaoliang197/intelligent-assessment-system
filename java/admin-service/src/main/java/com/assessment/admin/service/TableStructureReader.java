package com.assessment.admin.service;

import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * 表结构读取器（JDBC 元数据 + 空结果集兜底）。
 *
 * <p>定位与作用：统一解决"库能连上但读不到列"的问题。达梦/Oracle 未加引号的标识符按大写存储，
 * 而数据集里常存小写表名；视图在部分驱动的 getTables 中也不出现。原实现只按表名原样调用
 * {@code getColumns}，大小写或 schema 稍有不一致就返回 0 列，前端误报"请检查数据库连接"。</p>
 *
 * <p>读取顺序：schema/大小写组合枚举 → JDBC 元数据；仍为空 → {@code SELECT * FROM 表 WHERE 1=0}
 * 用 ResultSetMetaData 兜底（视图、跨 schema、大小写都能覆盖）。</p>
 */
public final class TableStructureReader {

    /** 仅允许普通标识符进入兜底 SQL，避免任何注入面。 */
    private static final Pattern SAFE_PART = Pattern.compile("[\\p{L}\\p{N}_$#]+");

    private TableStructureReader() {
    }

    /**
     * 读取表的列结构。
     *
     * @param conn         已建立的连接
     * @param rawTableName 表名，可带 schema 前缀（如 SYSDBA.V_COMPANY_OPERATING）
     * @return 列信息列表（columnName/dataType/isNullable/isPrimaryKey/comment），读不到返回空列表
     */
    public static List<Map<String, Object>> read(Connection conn, String rawTableName) {
        if (conn == null || rawTableName == null || rawTableName.isBlank()) {
            return List.of();
        }
        String[] split = split(rawTableName);
        String schemaHint = split[0];
        String table = split[1];
        if (table.isBlank()) {
            return List.of();
        }
        List<Map<String, Object>> fromMetadata = readViaMetadata(conn, schemaHint, table);
        if (!fromMetadata.isEmpty()) {
            return fromMetadata;
        }
        return readViaEmptyQuery(conn, schemaHint, table);
    }

    /** 只取列名，供语义目录/AI 草稿使用。 */
    public static List<String> readColumnNames(Connection conn, String rawTableName) {
        List<String> names = new ArrayList<>();
        for (Map<String, Object> column : read(conn, rawTableName)) {
            Object name = column.get("columnName");
            if (name != null && !name.toString().isBlank()) {
                names.add(name.toString());
            }
        }
        return names;
    }

    // ─────────────────────────────────────────────────────────────
    // 元数据路径
    // ─────────────────────────────────────────────────────────────

    private static List<Map<String, Object>> readViaMetadata(Connection conn, String schemaHint, String table) {
        DatabaseMetaData metadata;
        String currentCatalog = null;
        String currentSchema = null;
        try {
            metadata = conn.getMetaData();
        } catch (SQLException e) {
            return List.of();
        }
        try {
            currentCatalog = conn.getCatalog();
        } catch (SQLException ignored) {
            // 部分驱动不支持 catalog，保持 null
        }
        try {
            currentSchema = conn.getSchema();
        } catch (SQLException | AbstractMethodError ignored) {
            // 老驱动未实现 getSchema
        }

        Set<String> catalogs = new LinkedHashSet<>();
        if (currentCatalog != null && !currentCatalog.isBlank()) {
            catalogs.add(currentCatalog);
        }
        catalogs.add(null);

        Set<String> schemas = new LinkedHashSet<>();
        if (schemaHint != null && !schemaHint.isBlank()) {
            schemas.add(schemaHint);
        }
        if (currentSchema != null && !currentSchema.isBlank()) {
            schemas.add(currentSchema);
        }
        schemas.add(null);

        for (String catalog : catalogs) {
            for (String schema : schemas) {
                for (String name : caseVariants(table)) {
                    List<Map<String, Object>> columns = readColumnsByMetadata(metadata, catalog, schema, name);
                    if (!columns.isEmpty()) {
                        return columns;
                    }
                }
            }
        }
        return List.of();
    }

    private static List<Map<String, Object>> readColumnsByMetadata(DatabaseMetaData metadata,
                                                                   String catalog, String schema, String table) {
        Set<String> primaryKeys = new HashSet<>();
        try (ResultSet rs = metadata.getPrimaryKeys(catalog, schema, table)) {
            while (rs.next()) {
                String name = rs.getString("COLUMN_NAME");
                if (name != null) {
                    primaryKeys.add(name.toLowerCase(Locale.ROOT));
                }
            }
        } catch (SQLException ignored) {
            // 部分驱动不支持主键元数据；仍继续读列
        }

        List<Map<String, Object>> columns = new ArrayList<>();
        try (ResultSet rs = metadata.getColumns(catalog, schema, table, "%")) {
            while (rs.next()) {
                String columnName = rs.getString("COLUMN_NAME");
                Map<String, Object> column = new LinkedHashMap<>();
                column.put("columnName", columnName);
                column.put("dataType", Objects.toString(rs.getString("TYPE_NAME"), ""));
                column.put("isNullable", rs.getInt("NULLABLE") != DatabaseMetaData.columnNoNulls);
                column.put("isPrimaryKey",
                        columnName != null && primaryKeys.contains(columnName.toLowerCase(Locale.ROOT)));
                column.put("comment", Objects.toString(rs.getString("REMARKS"), ""));
                column.put("ordinalPosition", rs.getInt("ORDINAL_POSITION"));
                columns.add(column);
            }
        } catch (SQLException e) {
            return List.of();
        }
        columns.sort(Comparator.comparingInt(item -> ((Number) item.get("ordinalPosition")).intValue()));
        columns.forEach(item -> item.remove("ordinalPosition"));
        return columns;
    }

    // ─────────────────────────────────────────────────────────────
    // 空结果集兜底（视图 / 大小写 / 跨 schema）
    // ─────────────────────────────────────────────────────────────

    private static List<Map<String, Object>> readViaEmptyQuery(Connection conn, String schemaHint, String table) {
        if (!SAFE_PART.matcher(table).matches()) {
            return List.of();
        }
        if (schemaHint != null && !schemaHint.isBlank() && !SAFE_PART.matcher(schemaHint).matches()) {
            return List.of();
        }
        Set<String> schemas = new LinkedHashSet<>();
        if (schemaHint != null && !schemaHint.isBlank()) {
            schemas.add(schemaHint);
        }
        try {
            String current = conn.getSchema();
            if (current != null && !current.isBlank()) {
                schemas.add(current);
            }
        } catch (SQLException | AbstractMethodError ignored) {
            // 忽略
        }
        schemas.add("");

        for (String schema : schemas) {
            for (String name : caseVariants(table)) {
                String target = schema.isBlank() ? name : schema + "." + name;
                List<Map<String, Object>> columns = readShape(conn, target);
                if (!columns.isEmpty()) {
                    return columns;
                }
            }
        }
        return List.of();
    }

    private static List<Map<String, Object>> readShape(Connection conn, String target) {
        String sql = "SELECT * FROM " + target + " WHERE 1=0";
        try (Statement stmt = conn.createStatement()) {
            stmt.setQueryTimeout(10);
            try (ResultSet rs = stmt.executeQuery(sql)) {
                ResultSetMetaData meta = rs.getMetaData();
                List<Map<String, Object>> columns = new ArrayList<>();
                for (int i = 1; i <= meta.getColumnCount(); i++) {
                    Map<String, Object> column = new LinkedHashMap<>();
                    String label = meta.getColumnLabel(i);
                    column.put("columnName", label == null || label.isBlank() ? meta.getColumnName(i) : label);
                    column.put("dataType", Objects.toString(meta.getColumnTypeName(i), ""));
                    column.put("isNullable", meta.isNullable(i) != ResultSetMetaData.columnNoNulls);
                    column.put("isPrimaryKey", false);
                    column.put("comment", "");
                    columns.add(column);
                }
                return columns;
            }
        } catch (SQLException e) {
            return List.of();
        }
    }

    // ─────────────────────────────────────────────────────────────
    // 工具
    // ─────────────────────────────────────────────────────────────

    /** 去引号并按最后一个点拆成 (schema, table)。 */
    private static String[] split(String raw) {
        String text = raw.trim().replace("\"", "").replace("`", "")
                .replace("[", "").replace("]", "").trim();
        int dot = text.lastIndexOf('.');
        if (dot > 0 && dot < text.length() - 1) {
            return new String[]{text.substring(0, dot).trim(), text.substring(dot + 1).trim()};
        }
        return new String[]{"", text};
    }

    /** 表名大小写候选：原样 → 大写 → 小写。 */
    private static List<String> caseVariants(String table) {
        Set<String> variants = new LinkedHashSet<>();
        variants.add(table);
        variants.add(table.toUpperCase(Locale.ROOT));
        variants.add(table.toLowerCase(Locale.ROOT));
        return new ArrayList<>(variants);
    }
}
