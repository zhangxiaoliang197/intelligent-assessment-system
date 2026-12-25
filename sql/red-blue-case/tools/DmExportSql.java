// 定位：达梦演示数据源（MOCK_COMBAT）的建表与数据 SQL 导出工具。
// 作用：读取指定达梦 schema 下全部业务表的结构、主键、索引、注释与数据，
//       生成可在达梦数据库上直接执行的建表脚本和数据脚本，用于复现演示数据数据库。
// 用法：由 export-dameng-sql.ps1 调用，参数顺序：
//       <host> <port> <dbName> <user> <password> <schema> <schemaOut> <dataOut> <stamp>
// 说明：需要 JDK 11+（单文件源码运行）与达梦 JDBC 驱动 drivers/DmJdbcDriver11.jar。

import java.io.BufferedWriter;
import java.io.FileOutputStream;
import java.io.OutputStreamWriter;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.sql.Clob;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.sql.SQLException;
import java.sql.Statement;
import java.sql.Timestamp;
import java.sql.Types;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.List;

/**
 * 达梦 MOCK_COMBAT 演示库导出器。
 */
public class DmExportSql {

    /** 每批 INSERT 合并的行数，避免单条语句过长 */
    private static final int BATCH_ROWS = 100;

    public static void main(String[] args) throws Exception {
        if (args.length < 9) {
            System.err.println("参数不足：需要 host port dbName user password schema schemaOut dataOut stamp");
            System.exit(1);
        }
        String host = args[0];
        String port = args[1];
        String dbName = args[2];
        String user = args[3];
        String password = args[4];
        String schema = args[5].toUpperCase();
        String schemaOut = args[6];
        String dataOut = args[7];
        String stamp = args[8];

        String url = "jdbc:dm://" + host + ":" + port + "/" + dbName;
        try (Connection conn = DriverManager.getConnection(url, user, password)) {
            List<String> tables = listTables(conn, schema);
            if (tables.isEmpty()) {
                throw new IllegalStateException("schema " + schema + " 下没有业务表");
            }
            long totalRows = writeSchema(conn, schema, tables, schemaOut, stamp);
            long dataRows = writeData(conn, schema, tables, dataOut, stamp);
            System.out.println("导出完成：表 " + tables.size() + " 张，数据 " + dataRows + " 行，结构脚本 " + totalRows + " 字节");
        }
    }

    /** 查询 schema 下的全部用户表 */
    private static List<String> listTables(Connection conn, String schema) throws SQLException {
        List<String> tables = new ArrayList<>();
        String sql = "SELECT TABLE_NAME FROM ALL_TABLES WHERE OWNER = ? ORDER BY TABLE_NAME";
        try (PreparedStatement ps = conn.prepareStatement(sql)) {
            ps.setString(1, schema);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    tables.add(rs.getString(1));
                }
            }
        }
        return tables;
    }

    /** 写出结构脚本：表结构 + 注释 + 索引 */
    private static long writeSchema(Connection conn, String schema, List<String> tables,
                                    String out, String stamp) throws Exception {
        try (BufferedWriter w = newWriter(out)) {
            w.write("-- 定位：达梦演示数据源（schema " + schema + "）的建表脚本，含 "
                    + tables.size() + " 张表的表结构、主键、索引与注释。\n");
            w.write("-- 作用：在空达梦库上重建演示数据源 MOCK_COMBAT 的结构；不含业务数据。\n");
            w.write("-- 前置：使用具有该 schema 建表权限的账号执行（如 " + schema + " 或 SYSDBA）。\n");
            w.write("-- 执行顺序：05-dameng-mock-combat-schema.sql → 06-dameng-mock-combat-data.sql\n");
            w.write("-- 导入方式：运行同目录 import-dameng-sql.ps1 一键导入，或用 DIsql 依次执行本脚本与数据脚本。\n");
            w.write("-- 注意：本脚本含 DROP TABLE IF EXISTS，重建会先删除同名表，请勿对生产库执行。\n");
            w.write("-- 生成时间：" + stamp + "（由 export-dameng-sql.ps1 从当前库导出）。\n");
            w.write("-- 说明：脚本已去除 schema 前缀，执行前请先切换到目标 schema（如 SET SCHEMA " + schema + ";）。\n\n");
            w.write("SET SCHEMA " + schema + ";\n\n");

            for (String table : tables) {
                String ddl = getDdl(conn, "TABLE", table, schema);
                w.write("-- ── 表 " + table + " ──\n");
                w.write("DROP TABLE IF EXISTS \"" + table + "\" CASCADE;\n");
                w.write(stripSchema(ddl, schema));
                if (!ddl.endsWith("\n")) {
                    w.write("\n");
                }
                w.write("\n");

                // 表注释
                String tableComment = queryString(conn,
                        "SELECT COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER = ? AND TABLE_NAME = ?",
                        schema, table);
                if (tableComment != null && !tableComment.isEmpty()) {
                    w.write("COMMENT ON TABLE \"" + table + "\" IS '" + escape(tableComment) + "';\n");
                }
                // 字段注释
                String colSql = "SELECT COLUMN_NAME, COMMENTS FROM ALL_COL_COMMENTS "
                        + "WHERE OWNER = ? AND TABLE_NAME = ? AND COMMENTS IS NOT NULL ORDER BY COLUMN_NAME";
                try (PreparedStatement ps = conn.prepareStatement(colSql)) {
                    ps.setString(1, schema);
                    ps.setString(2, table);
                    try (ResultSet rs = ps.executeQuery()) {
                        while (rs.next()) {
                            w.write("COMMENT ON COLUMN \"" + table + "\".\"" + rs.getString(1)
                                    + "\" IS '" + escape(rs.getString(2)) + "';\n");
                        }
                    }
                }
                // 自定义索引（排除主键/唯一约束自动生成的索引）
                // 仅导出用户自建索引（GENERATED='N'），系统自动生成的主键/聚簇索引不导出
                String idxSql = "SELECT INDEX_NAME FROM ALL_INDEXES i WHERE i.OWNER = ? AND i.TABLE_NAME = ? "
                        + "AND i.GENERATED = 'N' "
                        + "AND NOT EXISTS (SELECT 1 FROM ALL_CONSTRAINTS c WHERE c.OWNER = i.OWNER "
                        + "AND c.INDEX_NAME = i.INDEX_NAME AND c.CONSTRAINT_TYPE IN ('P','U')) "
                        + "ORDER BY INDEX_NAME";
                try (PreparedStatement ps = conn.prepareStatement(idxSql)) {
                    ps.setString(1, schema);
                    ps.setString(2, table);
                    try (ResultSet rs = ps.executeQuery()) {
                        while (rs.next()) {
                            String idxName = rs.getString(1);
                            String idxDdl = getDdl(conn, "INDEX", idxName, schema);
                            w.write(stripSchema(idxDdl, schema));
                            if (!idxDdl.endsWith("\n")) {
                                w.write("\n");
                            }
                        }
                    }
                }
                w.write("\n");
            }
        }
        return new java.io.File(out).length();
    }

    /** 写出数据脚本：每张表合并批量 INSERT */
    private static long writeData(Connection conn, String schema, List<String> tables,
                                  String out, String stamp) throws Exception {
        long total = 0;
        SimpleDateFormat sdf = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss");
        try (BufferedWriter w = newWriter(out)) {
            w.write("-- 定位：达梦演示数据源（schema " + schema + "）的业务数据脚本。\n");
            w.write("-- 作用：配合 05-dameng-mock-combat-schema.sql 恢复演示数据；执行前需先执行结构脚本。\n");
            w.write("-- 导入方式：运行同目录 import-dameng-sql.ps1 一键导入，或用 DIsql 执行（需先执行结构脚本）。\n");
            w.write("-- 生成时间：" + stamp + "（由 export-dameng-sql.ps1 从当前库导出）。\n\n");
            w.write("SET SCHEMA " + schema + ";\n\n");

            for (String table : tables) {
                long rows = 0;
                StringBuilder batch = new StringBuilder();
                int batchCount = 0;
                String select = "SELECT * FROM \"" + schema + "\".\"" + table + "\"";
                try (Statement st = conn.createStatement();
                     ResultSet rs = st.executeQuery(select)) {
                    ResultSetMetaData md = rs.getMetaData();
                    int n = md.getColumnCount();
                    StringBuilder cols = new StringBuilder();
                    for (int i = 1; i <= n; i++) {
                        if (i > 1) {
                            cols.append(", ");
                        }
                        cols.append('"').append(md.getColumnLabel(i)).append('"');
                    }
                    String insertHead = "INSERT INTO \"" + table + "\" (" + cols + ") VALUES ";
                    while (rs.next()) {
                        StringBuilder vals = new StringBuilder();
                        vals.append('(');
                        for (int i = 1; i <= n; i++) {
                            if (i > 1) {
                                vals.append(", ");
                            }
                            vals.append(formatValue(rs, i, md.getColumnType(i), sdf));
                        }
                        vals.append(')');
                        if (batchCount > 0) {
                            batch.append(",\n");
                        }
                        batch.append(vals);
                        batchCount++;
                        rows++;
                        if (batchCount >= BATCH_ROWS) {
                            w.write("-- " + table + " 第 " + (rows - batchCount + 1) + "~" + rows + " 行\n");
                            w.write(insertHead + batch.toString() + ";\n");
                            batch.setLength(0);
                            batchCount = 0;
                        }
                    }
                    if (batchCount > 0) {
                        w.write("-- " + table + " 第 " + (rows - batchCount + 1) + "~" + rows + " 行\n");
                        w.write(insertHead + batch.toString() + ";\n");
                    }
                }
                if (rows == 0) {
                    w.write("-- 表 " + table + " 无数据\n");
                }
                w.write("-- 表 " + table + " 共 " + rows + " 行\n\n");
                total += rows;
            }
            w.write("COMMIT;\n");
        }
        return total;
    }

    /** 格式化单元格值为达梦 SQL 字面量 */
    private static String formatValue(ResultSet rs, int index, int type, SimpleDateFormat sdf) throws SQLException {
        Object obj = rs.getObject(index);
        if (obj == null) {
            return "NULL";
        }
        switch (type) {
            case Types.INTEGER:
            case Types.BIGINT:
            case Types.SMALLINT:
            case Types.TINYINT:
                return rs.getLong(index) + "";
            case Types.DECIMAL:
            case Types.NUMERIC:
                BigDecimal bd = rs.getBigDecimal(index);
                return bd == null ? "NULL" : bd.toPlainString();
            case Types.TIMESTAMP:
            case Types.TIMESTAMP_WITH_TIMEZONE:
            case Types.DATE:
            case Types.TIME: {
                Timestamp ts = rs.getTimestamp(index);
                if (ts == null) {
                    return "NULL";
                }
                String base = sdf.format(ts);
                int nanos = ts.getNanos();
                if (nanos > 0) {
                    base = base + String.format(".%06d", nanos / 1000);
                }
                return "TIMESTAMP '" + base + "'";
            }
            default:
                return "'" + escape(rs.getString(index)) + "'";
        }
    }

    /** 读取 DBMS_METADATA 生成的 DDL 文本 */
    private static String getDdl(Connection conn, String type, String name, String schema) throws SQLException {
        String sql = "SELECT DBMS_METADATA.GET_DDL(?, ?, ?) FROM DUAL";
        try (PreparedStatement ps = conn.prepareStatement(sql)) {
            ps.setString(1, type);
            ps.setString(2, name);
            ps.setString(3, schema);
            try (ResultSet rs = ps.executeQuery()) {
                if (rs.next()) {
                    Clob clob = rs.getClob(1);
                    if (clob != null) {
                        String text = clob.getSubString(1, (int) clob.length());
                        return text.replace("\r\n", "\n").replace("\r", "\n").trim() + "\n";
                    }
                }
            }
        }
        throw new IllegalStateException("无法获取 DDL：" + type + " " + schema + "." + name);
    }

    /** 去除 DDL 中的 schema 前缀，便于导入任意同名 schema */
    private static String stripSchema(String ddl, String schema) {
        return ddl.replace("\"" + schema + "\".", "").replace(schema + ".", "");
    }

    /** 执行单值字符串查询 */
    private static String queryString(Connection conn, String sql, String p1, String p2) throws SQLException {
        try (PreparedStatement ps = conn.prepareStatement(sql)) {
            ps.setString(1, p1);
            ps.setString(2, p2);
            try (ResultSet rs = ps.executeQuery()) {
                if (rs.next()) {
                    return rs.getString(1);
                }
            }
        }
        return null;
    }

    /** 转义 SQL 单引号 */
    private static String escape(String s) {
        return s == null ? "" : s.replace("'", "''");
    }

    /** 创建 UTF-8 无 BOM、LF 换行的写出器 */
    private static BufferedWriter newWriter(String path) throws Exception {
        return new BufferedWriter(new OutputStreamWriter(new FileOutputStream(path), StandardCharsets.UTF_8));
    }
}
