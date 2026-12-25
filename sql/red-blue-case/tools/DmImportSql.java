// 定位：达梦演示数据源（MOCK_COMBAT）的 SQL 导入执行工具。
// 作用：按顺序执行 05-dameng-mock-combat-schema.sql、06-dameng-mock-combat-data.sql，
//       在达梦库上重建演示数据源；由 import-dameng-sql.ps1 调用。
// 用法：参数顺序 <host> <port> <dbName> <user> <password> <sqlFile1> [sqlFile2 ...]
// 说明：语句以分号切分，正确处理单引号字符串与 -- 行注释；需要达梦 JDBC 驱动 drivers/DmJdbcDriver11.jar。

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;

/**
 * 达梦 SQL 脚本执行器。
 */
public class DmImportSql {

    public static void main(String[] args) throws Exception {
        if (args.length < 6) {
            System.err.println("参数不足：需要 host port dbName user password sqlFile [sqlFile ...]");
            System.exit(1);
        }
        String host = args[0];
        String port = args[1];
        String dbName = args[2];
        String user = args[3];
        String password = args[4];
        String url = "jdbc:dm://" + host + ":" + port + "/" + dbName;
        try (Connection conn = DriverManager.getConnection(url, user, password)) {
            conn.setAutoCommit(true);
            long total = 0;
            for (int i = 5; i < args.length; i++) {
                long n = executeFile(conn, args[i]);
                System.out.println("已执行 " + args[i] + "，语句 " + n + " 条");
                total += n;
            }
            System.out.println("导入完成，共执行语句 " + total + " 条");
        }
    }

    /** 执行单个 SQL 文件，返回成功执行的语句数 */
    private static long executeFile(Connection conn, String file) throws IOException, SQLException {
        String sql = new String(Files.readAllBytes(Paths.get(file)), StandardCharsets.UTF_8)
                .replace("\r\n", "\n").replace("\r", "\n");
        StringBuilder stmt = new StringBuilder();
        boolean inQuote = false;
        long count = 0;
        int line = 1;
        int startLine = 1;
        try (Statement st = conn.createStatement()) {
            for (int i = 0; i < sql.length(); i++) {
                char c = sql.charAt(i);
                if (!inQuote) {
                    // 跳过 -- 行注释
                    if (c == '-' && i + 1 < sql.length() && sql.charAt(i + 1) == '-') {
                        int end = sql.indexOf('\n', i);
                        if (end < 0) {
                            break;
                        }
                        i = end;
                        line++;
                        continue;
                    }
                    if (c == '\n') {
                        line++;
                        stmt.append(c);
                        continue;
                    }
                    if (c == '\'') {
                        inQuote = true;
                        if (stmt.toString().trim().isEmpty()) {
                            startLine = line;
                        }
                        stmt.append(c);
                        continue;
                    }
                    if (c == ';') {
                        String one = stmt.toString().trim();
                        if (!one.isEmpty()) {
                            count++;
                            try {
                                st.execute(one);
                            } catch (SQLException e) {
                                String prefix = one.length() > 300 ? one.substring(0, 300) + "..." : one;
                                throw new SQLException("第 " + count + " 条语句执行失败（起始行约 " + startLine
                                        + "）：" + e.getMessage() + "\n语句：" + prefix, e);
                            }
                        }
                        stmt.setLength(0);
                        continue;
                    }
                    if (stmt.toString().trim().isEmpty()) {
                        startLine = line;
                    }
                    stmt.append(c);
                } else {
                    stmt.append(c);
                    if (c == '\n') {
                        line++;
                    }
                    if (c == '\'') {
                        // 处理 '' 转义
                        if (i + 1 < sql.length() && sql.charAt(i + 1) == '\'') {
                            stmt.append('\'');
                            i++;
                        } else {
                            inQuote = false;
                        }
                    }
                }
            }
            String last = stmt.toString().trim();
            if (!last.isEmpty()) {
                count++;
                st.execute(last);
            }
        }
        return count;
    }
}
