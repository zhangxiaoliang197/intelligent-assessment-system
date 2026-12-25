package com.assessment.admin.controller;

import com.assessment.admin.model.DatabaseConfig;
import com.assessment.admin.model.Dataset;
import com.assessment.admin.model.Driver;
import com.assessment.admin.model.FieldAnnotation;
import com.assessment.admin.model.Indicator;
import com.assessment.admin.model.LlmConfig;
import com.assessment.admin.model.MapServiceConfig;
import com.assessment.admin.repository.DatabaseConfigRepository;
import com.assessment.admin.repository.DatasetRepository;
import com.assessment.admin.repository.DriverRepository;
import com.assessment.admin.repository.FieldAnnotationRepository;
import com.assessment.admin.repository.IndicatorRepository;
import com.assessment.admin.repository.LlmConfigRepository;
import com.assessment.admin.repository.MapServiceConfigRepository;
import com.assessment.admin.service.SqlExecutionService;
import com.assessment.admin.service.DriverJarResolver;
import com.assessment.admin.service.LlmChatClient;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.File;
import java.io.IOException;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.*;


@RestController
@RequestMapping("/api/admin")
public class AdminController {

    private static final Logger logger = LoggerFactory.getLogger(AdminController.class);

    @Autowired
    private DatabaseConfigRepository dbConfigRepo;

    @Autowired
    private IndicatorRepository indicatorRepo;

    @Autowired
    private DatasetRepository datasetRepo;

    @Autowired
    private LlmConfigRepository llmConfigRepo;

    @Autowired
    private FieldAnnotationRepository fieldAnnotationRepo;

    @Autowired
    private DriverRepository driverRepo;

    @Autowired
    private MapServiceConfigRepository mapConfigRepo;

    @Autowired
    private SqlExecutionService sqlExecutionService;

    @Autowired
    private com.assessment.admin.service.IndicatorSpecService indicatorSpecService;

    @Autowired
    private com.assessment.admin.service.SemanticCatalogService semanticCatalogService;

    @Autowired
    private com.assessment.admin.service.SemanticSchemaValidator semanticSchemaValidator;

    @Autowired
    private com.assessment.admin.service.IpPageCacheInvalidator ipPageCacheInvalidator;

    @Autowired
    private com.assessment.admin.service.AnnotationValidator annotationValidator;

    @Autowired
    private com.assessment.admin.service.AnnotationDraftService annotationDraftService;

    /** 注解界面的列画像采样（取值范围/数据示例，只读展示）。 */
    @Autowired
    private com.assessment.admin.service.ColumnProfileService columnProfileService;

    /** Excel 导入的字段翻译：仅用于 LLM 元数据兜底，不覆盖人工注解。 */
    @Autowired
    private com.assessment.admin.repository.TextTranslationRepository textTranslationRepo;

    @Autowired
    private DriverJarResolver driverJarResolver;

    @Value("${db.type:mysql}")
    private String dbType;

    @Value("${driver.storage-path:drivers}")
    private String driverStoragePath;

    // 驱动预设（驱动名称 → 驱动类 + URL模板）
    private static final Map<String, String[]> DRIVER_PRESETS = new LinkedHashMap<>();
    static {
        DRIVER_PRESETS.put("MySQL", new String[]{
                "com.mysql.cj.jdbc.Driver",
                "jdbc:mysql://{host}:{port}/{database}?useSSL=false&serverTimezone=Asia/Shanghai&connectionCollation=utf8mb4_unicode_ci&sessionVariables=character_set_client=utf8mb4,character_set_connection=utf8mb4,character_set_results=utf8mb4"
        });
        DRIVER_PRESETS.put("PostgreSQL", new String[]{
                "org.postgresql.Driver",
                "jdbc:postgresql://{host}:{port}/{database}"
        });
        DRIVER_PRESETS.put("Oracle", new String[]{
                "oracle.jdbc.OracleDriver",
                "jdbc:oracle:thin:@//{host}:{port}/{database}"
        });
        DRIVER_PRESETS.put("达梦数据库V8", new String[]{
                "dm.jdbc.driver.DmDriver",
                "jdbc:dm://{host}:{port}/{database}"
        });
        DRIVER_PRESETS.put("SQL Server", new String[]{
                "com.microsoft.sqlserver.jdbc.SQLServerDriver",
                "jdbc:sqlserver://{host}:{port};databaseName={database}"
        });
    }

    // ==================== 通用 ====================
    @GetMapping("/health")
    public ResponseEntity<Map<String, Object>> health() {
        return ResponseEntity.ok(Map.of("status", "healthy", "service", "admin-service", "db", dbType));
    }

    @GetMapping("/info")
    public ResponseEntity<Map<String, Object>> getInfo() {
        return ResponseEntity.ok(Map.of("service", "admin-service", "version", "3.0.0",
                "description", "基础管理系统 - MySQL持久化 + 真实JDBC连接"));
    }

    // ==================== 数据库配置管理（MySQL持久化 + 真实JDBC连接） ====================
    @GetMapping("/database/list")
    public ResponseEntity<Map<String, Object>> listDatabases() {
        List<DatabaseConfig> all = dbConfigRepo.findAll();
        List<Map<String, Object>> list = new ArrayList<>();
        for (DatabaseConfig db : all) {
            Map<String, Object> m = new HashMap<>();
            m.put("id", db.getId());
            m.put("name", db.getName());
            m.put("type", db.getType());
            m.put("host", db.getHost());
            m.put("port", db.getPort());
            m.put("database", db.getDbName());
            m.put("username", db.getUsername());
            m.put("password", "******");
            m.put("status", db.getStatus());
            m.put("dbVersion", db.getDbVersion());
            m.put("latency", db.getLatency());
            m.put("errorMsg", db.getErrorMsg());
            m.put("createTime", db.getCreateTime() != null ? db.getCreateTime().toString() : "");
            list.add(m);
        }
        return ResponseEntity.ok(Map.of("success", true, "total", list.size(), "databases", list));
    }

    @PostMapping("/database")
    public ResponseEntity<Map<String, Object>> addDatabase(@RequestBody Map<String, Object> body) {
        DatabaseConfig db = new DatabaseConfig();
        db.setId("db_" + UUID.randomUUID().toString().substring(0, 8));
        db.setName((String) body.getOrDefault("name", ""));
        db.setType((String) body.getOrDefault("type", "MySQL"));
        db.setHost((String) body.getOrDefault("host", "localhost"));
        db.setPort(getInt(body, "port", 3306));
        db.setDbName((String) body.getOrDefault("database", ""));
        db.setUsername((String) body.getOrDefault("username", ""));
        db.setPassword((String) body.getOrDefault("password", ""));
        db.setStatus("未连接");
        dbConfigRepo.save(db);
        return ResponseEntity.ok(Map.of("success", true, "message", "数据库配置已保存", "id", db.getId()));
    }

    @PutMapping("/database/{dbId}")
    public ResponseEntity<Map<String, Object>> updateDatabase(@PathVariable String dbId,
                                                               @RequestBody Map<String, Object> body) {
        Optional<DatabaseConfig> opt = dbConfigRepo.findById(dbId);
        if (opt.isEmpty()) return ResponseEntity.notFound().build();
        DatabaseConfig db = opt.get();
        if (body.containsKey("name")) db.setName((String) body.get("name"));
        if (body.containsKey("type")) db.setType((String) body.get("type"));
        if (body.containsKey("host")) db.setHost((String) body.get("host"));
        if (body.containsKey("port")) db.setPort(getInt(body, "port", db.getPort()));
        if (body.containsKey("database")) db.setDbName((String) body.get("database"));
        if (body.containsKey("username")) db.setUsername((String) body.get("username"));
        if (body.containsKey("password")) db.setPassword((String) body.get("password"));
        db.setStatus("未连接");
        dbConfigRepo.save(db);
        return ResponseEntity.ok(Map.of("success", true, "message", "数据库配置已更新"));
    }

    /**
     * 删除数据库配置。
     *
     * 若仍有数据集引用该数据源则拒绝删除：数据集只保存 databaseId，数据源被删后这些数据集
     * 会变成"数据源缺失"（无法取数、无法校验注解），只能靠人工改指回来。
     */
    @DeleteMapping("/database/{dbId}")
    public ResponseEntity<Map<String, Object>> deleteDatabase(@PathVariable String dbId) {
        List<Dataset> referencing = datasetRepo.findByDatabaseId(dbId);
        if (!referencing.isEmpty()) {
            Map<String, Object> fail = new LinkedHashMap<>();
            fail.put("success", false);
            fail.put("message", "该数据源仍被 " + referencing.size()
                    + " 个数据集引用，请先删除这些数据集或改指到其它数据源后再删除");
            fail.put("datasetCount", referencing.size());
            fail.put("datasets", referencing.stream()
                    .map(ds -> ds.getName() != null && !ds.getName().isBlank()
                            ? ds.getName() : ds.getTableName())
                    .filter(Objects::nonNull)
                    .limit(10)
                    .toList());
            return ResponseEntity.badRequest().body(fail);
        }
        dbConfigRepo.deleteById(dbId);
        return ResponseEntity.ok(Map.of("success", true, "message", "数据库配置已删除"));
    }

    @PostMapping("/database/{dbId}/test")
    public ResponseEntity<Map<String, Object>> testConnection(@PathVariable String dbId) {
        Optional<DatabaseConfig> opt = dbConfigRepo.findById(dbId);
        if (opt.isEmpty()) return ResponseEntity.notFound().build();
        DatabaseConfig db = opt.get();

        Driver driver = findDriverByType(db.getType());
        if (driver == null) {
            db.setStatus("失败");
            db.setErrorMsg("未找到匹配的数据库驱动: " + db.getType());
            dbConfigRepo.save(db);
            return ResponseEntity.ok(Map.of("success", false, "message", "未找到驱动"));
        }

        String url = (driver.getUrlTemplate() != null ? driver.getUrlTemplate() : "")
                .replace("{host}", db.getHost())
                .replace("{port}", String.valueOf(db.getPort()))
                .replace("{database}", db.getDbName());

        long start = System.currentTimeMillis();
        try {
            try (Connection conn = getJdbcConnection(driver, url, db.getUsername(), db.getPassword())) {
                long elapsed = System.currentTimeMillis() - start;
                String version = "unknown";
                try (Statement stmt = conn.createStatement();
                     ResultSet rs = stmt.executeQuery(getVersionQuery(driver.getName()))) {
                    if (rs.next()) version = rs.getString(1);
                } catch (Exception ignored) {}

                db.setStatus("已连接");
                db.setDbVersion(version);
                db.setLatency(elapsed + "ms");
                db.setErrorMsg(null);
                dbConfigRepo.save(db);
                return ResponseEntity.ok(Map.of(
                        "success", true, "message", "连接成功 (" + elapsed + "ms)",
                        "dbVersion", version, "latency", elapsed + "ms"
                ));
            }
        } catch (Exception e) {
            db.setStatus("失败");
            db.setErrorMsg(e.getClass().getSimpleName() + ": " + e.getMessage());
            dbConfigRepo.save(db);
            return ResponseEntity.ok(Map.of(
                    "success", false, "message", "连接失败: " + e.getMessage(),
                    "error", e.getClass().getSimpleName() + ": " + e.getMessage()
            ));
        }
    }

    // ==================== 驱动管理（MySQL持久化 + JAR文件上传） ====================
    @GetMapping("/driver/list")
    public ResponseEntity<Map<String, Object>> listDrivers() {
        List<Driver> all = driverRepo.findAll();
        List<Map<String, Object>> list = new ArrayList<>();
        for (Driver d : all) {
            Map<String, Object> m = new HashMap<>();
            m.put("id", d.getId());
            m.put("name", d.getName());
            m.put("driverClass", d.getDriverClass());
            m.put("urlTemplate", d.getUrlTemplate());
            m.put("jarFileName", d.getJarFileName());
            m.put("hasJar", d.getJarFilePath() != null && !d.getJarFilePath().isEmpty());
            m.put("createTime", d.getCreateTime() != null ? d.getCreateTime().toString() : "");
            list.add(m);
        }
        return ResponseEntity.ok(Map.of("success", true, "total", list.size(), "drivers", list));
    }

    @PostMapping("/driver/upload")
    public ResponseEntity<Map<String, Object>> uploadDriver(
            @RequestParam("file") MultipartFile file,
            @RequestParam("name") String name,
            @RequestParam("type") String type) {
        if (file.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("请选择JAR文件"));
        }
        if (name == null || name.trim().isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("请输入驱动名称"));
        }
        if (type == null || type.trim().isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("请选择数据库类型"));
        }

        // 从预设获取驱动类和URL模板
        String[] preset = DRIVER_PRESETS.get(type);
        if (preset == null) {
            return ResponseEntity.badRequest().body(errorMap("不支持的数据库类型: " + type));
        }

        // 确保存储目录存在
        Path storageDir = Paths.get(driverStoragePath);
        try {
            Files.createDirectories(storageDir);
        } catch (IOException e) {
            return ResponseEntity.ok(errorMap("创建存储目录失败: " + e.getMessage()));
        }

        // 保存 JAR 文件
        String originalName = file.getOriginalFilename();
        String fileName = "driver_" + UUID.randomUUID().toString().substring(0, 8) + "_" + originalName;
        Path targetPath = storageDir.resolve(fileName);
        try {
            file.transferTo(targetPath.toFile());
        } catch (IOException e) {
            return ResponseEntity.ok(errorMap("JAR文件保存失败: " + e.getMessage()));
        }

        // 创建新驱动记录（同一种数据库可以有多个版本）
        Driver driver = new Driver();
        driver.setId("driver_" + UUID.randomUUID().toString().substring(0, 8));
        driver.setName(name.trim());
        driver.setDriverClass(preset[0]);
        driver.setUrlTemplate(preset[1]);
        driver.setJarFileName(originalName);
        driver.setJarFilePath(targetPath.toAbsolutePath().toString());
        driverRepo.save(driver);

        return ResponseEntity.ok(Map.of(
                "success", true, "message", "驱动上传成功",
                "id", driver.getId(), "jarFileName", originalName
        ));
    }

    @DeleteMapping("/driver/{driverId}")
    public ResponseEntity<Map<String, Object>> deleteDriver(@PathVariable String driverId) {
        Optional<Driver> opt = driverRepo.findById(driverId);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("驱动不存在"));
        }
        Driver driver = opt.get();

        // 删除 JAR 文件
        if (driver.getJarFilePath() != null) {
            try {
                Files.deleteIfExists(Paths.get(driver.getJarFilePath()));
            } catch (IOException ignored) {}
        }

        driverRepo.deleteById(driverId);
        return ResponseEntity.ok(Map.of("success", true, "message", "驱动已删除"));
    }

    /**
     * 根据 DatabaseConfig.type 查找 Driver（先按名称，再按ID）
     */
    private Driver findDriverByType(String type) {
        if (type == null || type.isEmpty()) return null;
        // 按ID查找
        Optional<Driver> opt = driverRepo.findById(type);
        if (opt.isPresent()) return opt.get();
        // 按名称查找（向后兼容）
        List<Driver> all = driverRepo.findAll();
        for (Driver d : all) {
            if (type.equals(d.getName())) return d;
        }
        return null;
    }

    /**
     * 通过 JDBC 连接数据库（统一使用 URLClassLoader 加载 JAR 驱动）
     */
    private Connection getJdbcConnection(Driver driver, String url, String username, String password) throws Exception {
        // 精确路径失效时按驱动类通配匹配，并把新路径回写数据库（自愈历史脏数据）
        DriverJarResolver.ResolvedJar resolved = driverJarResolver.resolveAndHeal(driver);
        File jarFile = resolved.file();

        URLClassLoader classLoader = new URLClassLoader(
                new URL[]{jarFile.toURI().toURL()},
                Thread.currentThread().getContextClassLoader()
        );
        Class<?> driverCls = Class.forName(driver.getDriverClass(), true, classLoader);
        java.sql.Driver jdbcDriver = (java.sql.Driver) driverCls.getDeclaredConstructor().newInstance();
        Properties props = new Properties();
        props.setProperty("user", username);
        props.setProperty("password", password);
        return jdbcDriver.connect(url, props);
    }

    // ==================== 数据库表查询 ====================
    @GetMapping("/database/{dbId}/tables")
    public ResponseEntity<Map<String, Object>> listDatabaseTables(
            @PathVariable String dbId,
            @RequestParam(defaultValue = "false") boolean includeColumns) {
        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(dbId);
        if (optDb.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("数据库配置不存在"));
        }
        DatabaseConfig dbConfig = optDb.get();

        Driver driver = findDriverByType(dbConfig.getType());
        if (driver == null) {
            return ResponseEntity.badRequest().body(errorMap("不支持的数据库类型: " + dbConfig.getType()));
        }

        String jdbcUrl = (driver.getUrlTemplate() != null ? driver.getUrlTemplate() : "")
                .replace("{host}", dbConfig.getHost())
                .replace("{port}", String.valueOf(dbConfig.getPort()))
                .replace("{database}", dbConfig.getDbName());

        try {
            try (Connection conn = getJdbcConnection(driver, jdbcUrl, dbConfig.getUsername(), dbConfig.getPassword())) {
                DatabaseMetaData metadata = conn.getMetaData();
                String catalog = safeCatalog(conn);
                String schema = safeSchema(conn);
                List<Map<String, Object>> tables = new ArrayList<>();
                Set<String> seen = new HashSet<>();
                appendMetadataTables(metadata, catalog, schema, tables, seen);
                // 某些旧 JDBC 驱动不会正确实现 Connection#getSchema。仅在首轮
                // 为空时放宽 schema，再由去重和系统 schema 过滤保证目录可用。
                if (tables.isEmpty() && schema != null) {
                    appendMetadataTables(metadata, catalog, null, tables, seen);
                }
                if (tables.isEmpty()) {
                    appendMetadataTables(metadata, null, null, tables, seen);
                }
                // 兜底：Oracle/达梦 JDBC 元数据接口兼容性问题，改用直接 SQL 查询 user_tables
                if (tables.isEmpty() && isOracleLike(driver)) {
                    logger.info("触发Oracle/达梦兜底查询: driverClass={}", driver.getDriverClass());
                    appendTablesViaSql(conn, tables, seen);
                    logger.info("Oracle/达梦兜底查询结果: {} 张表", tables.size());
                }
                tables.sort(Comparator.comparing(item -> String.valueOf(item.get("tableName")), String.CASE_INSENSITIVE_ORDER));
                if (includeColumns) {
                    for (Map<String, Object> table : tables) {
                        try {
                            String tableCatalog = String.valueOf(table.getOrDefault("catalogName", ""));
                            String tableSchema = String.valueOf(table.getOrDefault("schemaName", ""));
                            List<Map<String, Object>> columns = readMetadataColumns(
                                    metadata,
                                    tableCatalog.isBlank() ? null : tableCatalog,
                                    tableSchema.isBlank() ? null : tableSchema,
                                    String.valueOf(table.get("tableName")));
                            table.put("columns", columns);
                            table.put("columnCount", columns.size());
                        } catch (SQLException metadataError) {
                            table.put("columns", List.of());
                            table.put("columnCount", 0);
                            table.put("metadataError", metadataError.getMessage());
                        }
                    }
                }
                Map<String, Object> response = new LinkedHashMap<>();
                response.put("success", true);
                response.put("tables", tables);
                response.put("total", tables.size());
                if (tables.isEmpty()) {
                    response.put("hint", "该数据库中未发现用户表，请确认当前账号有对应 schema 的查询权限");
                }
                // ── 诊断信息 ──
                Map<String, Object> diag = new LinkedHashMap<>();
                diag.put("driverName", driver.getName());
                diag.put("driverClass", driver.getDriverClass());
                diag.put("connectionCatalog", catalog);
                diag.put("connectionSchema", schema);
                diag.put("oracleFallbackTriggered", isOracleLike(driver));
                response.put("_diag", diag);
                logger.info("表列表查询完成: db={}, driver={}, catalog={}, schema={}, 结果={}张表, oracle兜底={}",
                        dbConfig.getName(), driver.getName(), catalog, schema, tables.size(), isOracleLike(driver));
                appendDatabaseProfile(response, dbConfig, metadata);
                return ResponseEntity.ok(response);
            }
        } catch (Exception e) {
            return ResponseEntity.ok(Map.of("success", false, "message", "读取数据表失败: " + e.getMessage()));
        }
    }

    // ==================== 数据库表列查询（支持多数据库） ====================
    @GetMapping("/database/{dbId}/table/{tableName}/columns")
    public ResponseEntity<Map<String, Object>> getTableColumns(
            @PathVariable String dbId,
            @PathVariable String tableName) {
        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(dbId);
        if (optDb.isEmpty()) {
            return ResponseEntity.badRequest()
                    .body(Map.of("success", false, "message", "数据库配置不存在"));
        }
        return readTableColumns(optDb.get(), tableName);
    }

    /**
     * 直接读取所选数据源中的物理表结构，不要求事先创建 Dataset 记录。
     * Skill 运行时通过这个入口按当前数据库的真实元数据选择表。
     */
    @GetMapping("/database/{dbId}/table-structure")
    public ResponseEntity<Map<String, Object>> getDatabaseTableStructure(
            @PathVariable String dbId,
            @RequestParam String tableName) {
        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(dbId);
        if (optDb.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据库配置不存在"));
        }
        return readTableColumns(optDb.get(), tableName);
    }

    // ==================== 数据集管理（MySQL持久化） ====================
    @GetMapping("/dataset/list")
    public ResponseEntity<Map<String, Object>> listDatasets() {
        List<Dataset> all = datasetRepo.findAll();
        List<Map<String, Object>> list = new ArrayList<>();
        for (Dataset ds : all) {
            Map<String, Object> m = new HashMap<>();
            m.put("id", ds.getId());
            m.put("name", ds.getName());
            m.put("description", ds.getDescription());
            m.put("databaseId", ds.getDatabaseId());
            m.put("tableName", ds.getTableName());
            m.put("sql", ds.getSqlText());
            m.put("schemaVersion", ds.getSchemaVersion() != null ? ds.getSchemaVersion() : 1);
            m.put("sensitiveColumns", splitCsv(ds.getSensitiveColumns()));
            // 数据集级领域语义（前端据此回填语义编辑对话框）
            m.put("semanticJson", ds.getSemanticJson());
            // 注解校验状态（前端据此显示"未校验/已校验时间"，并提供手动校验入口）
            m.put("annotationValidatedAt",
                    ds.getAnnotationValidatedAt() != null ? ds.getAnnotationValidatedAt().toString() : "");
            m.put("annotationStructureFingerprint",
                    ds.getAnnotationStructureFingerprint() != null
                            ? ds.getAnnotationStructureFingerprint() : "");
            m.put("records", ds.getRecords());
            m.put("lastExecuted", ds.getLastExecuted() != null ? ds.getLastExecuted().toString() : "");
            m.put("createTime", ds.getCreateTime() != null ? ds.getCreateTime().toString() : "");
            list.add(m);
        }
        return ResponseEntity.ok(Map.of("success", true, "total", list.size(), "datasets", list));
    }

    private List<String> splitCsv(String csv) {
        if (csv == null || csv.isBlank()) return List.of();
        List<String> result = new ArrayList<>();
        for (String value : csv.split(",")) {
            if (!value.isBlank()) result.add(value.trim());
        }
        return result;
    }

    @PostMapping("/dataset")
    public ResponseEntity<Map<String, Object>> createDataset(@RequestBody Map<String, Object> body) {
        Dataset ds = new Dataset();
        ds.setId("ds_" + UUID.randomUUID().toString().substring(0, 8));
        ds.setName((String) body.getOrDefault("name", ""));
        ds.setDescription((String) body.getOrDefault("description", ""));
        ds.setDatabaseId((String) body.getOrDefault("databaseId", ""));
        ds.setTableName((String) body.getOrDefault("tableName", ""));
        ds.setSqlText((String) body.getOrDefault("sql", ""));
        ds.setAllowedUserIds((String) body.getOrDefault("allowedUserIds", ""));
        ds.setAllowedTeamIds((String) body.getOrDefault("allowedTeamIds", ""));
        ds.setAllowedColumns((String) body.getOrDefault("allowedColumns", ""));
        ds.setSensitiveColumns((String) body.getOrDefault("sensitiveColumns", ""));
        ds.setSchemaVersion(1);
        // 注册时统计物理表记录数写入 records；统计失败保持 0，不阻断注册
        Integer records = sqlExecutionService.countDatasetRows(ds);
        ds.setRecords(records != null ? records : 0);
        datasetRepo.save(ds);
        // 注册闭环：无注解时按物理表结构预生成字段注解初稿（失败不阻塞注册）
        prefillFieldAnnotations(ds);
        return ResponseEntity.ok(Map.of("success", true, "message", "数据集已保存", "id", ds.getId()));
    }

    @GetMapping("/dataset/{datasetId}")
    public ResponseEntity<Map<String, Object>> getDataset(@PathVariable String datasetId) {
        Optional<Dataset> opt = datasetRepo.findById(datasetId);
        if (opt.isEmpty()) return ResponseEntity.notFound().build();
        return ResponseEntity.ok(Map.of("success", true, "data", opt.get()));
    }

    @PutMapping("/dataset/{datasetId}")
    public ResponseEntity<Map<String, Object>> updateDataset(@PathVariable String datasetId,
                                                              @RequestBody Map<String, Object> body) {
        Optional<Dataset> opt = datasetRepo.findById(datasetId);
        if (opt.isEmpty()) return ResponseEntity.notFound().build();
        Dataset ds = opt.get();
        if (body.containsKey("name")) ds.setName((String) body.get("name"));
        if (body.containsKey("description")) ds.setDescription((String) body.get("description"));
        if (body.containsKey("databaseId")) ds.setDatabaseId((String) body.get("databaseId"));
        if (body.containsKey("tableName")) ds.setTableName((String) body.get("tableName"));
        if (body.containsKey("sql")) ds.setSqlText((String) body.get("sql"));
        if (body.containsKey("allowedUserIds")) ds.setAllowedUserIds((String) body.get("allowedUserIds"));
        if (body.containsKey("allowedTeamIds")) ds.setAllowedTeamIds((String) body.get("allowedTeamIds"));
        if (body.containsKey("allowedColumns")) ds.setAllowedColumns((String) body.get("allowedColumns"));
        if (body.containsKey("sensitiveColumns")) ds.setSensitiveColumns((String) body.get("sensitiveColumns"));
        ds.setSchemaVersion((ds.getSchemaVersion() != null ? ds.getSchemaVersion() : 1) + 1);
        // 编辑时重新统计物理表记录数；统计失败重置为 0，避免展示过期值
        Integer records = sqlExecutionService.countDatasetRows(ds);
        ds.setRecords(records != null ? records : 0);
        datasetRepo.save(ds);
        return ResponseEntity.ok(Map.of("success", true, "message", "数据集已更新"));
    }

    @DeleteMapping("/dataset/{datasetId}")
    public ResponseEntity<Map<String, Object>> deleteDataset(@PathVariable String datasetId) {
        datasetRepo.deleteById(datasetId);
        return ResponseEntity.ok(Map.of("success", true, "message", "数据集已删除"));
    }

    /**
     * 管理员兼容查询入口。始终使用服务端数据集字段投影，忽略自定义 SQL，
     * 不允许未配置字段白名单的数据集回退为全字段查询。
     */
    @GetMapping("/dataset/{datasetId}/data")
    public ResponseEntity<Map<String, Object>> getDatasetData(
            @PathVariable String datasetId,
            @RequestParam(value = "limit", defaultValue = "200") int limit) {
        // Compatibility endpoint remains administrator-only at the perimeter and uses the
        // exact same server-owned projection as the runtime query API. Caller SQL and
        // SELECT * fallbacks are deliberately ignored.
        return ResponseEntity.ok(sqlExecutionService.queryDataset(datasetId, limit));
    }

    // ==================== 指标管理（MySQL持久化） ====================

    @GetMapping("/indicator/list")
    public ResponseEntity<Map<String, Object>> listIndicators(
            @RequestParam(required = false) String databaseId) {
        // 支持按数据源过滤：databaseId 非空时，通过 database_id → datasets → indicators 关联链
        // 只返回该数据源绑定的指标；为空时返回全部（向后兼容）
        List<Indicator> all;
        if (databaseId != null && !databaseId.isEmpty()) {
            List<Dataset> datasets = datasetRepo.findByDatabaseId(databaseId);
            List<String> datasetIds = new ArrayList<>();
            for (Dataset ds : datasets) {
                if (ds.getId() != null) {
                    datasetIds.add(ds.getId());
                }
            }
            all = datasetIds.isEmpty()
                    ? List.of()
                    : indicatorRepo.findByDatasetIdIn(datasetIds);
        } else {
            all = indicatorRepo.findAll();
        }
        return ResponseEntity.ok(Map.of("success", true, "total", all.size(), "indicators", all));
    }

    @PostMapping("/indicator")
    public ResponseEntity<Map<String, Object>> createIndicator(@RequestBody Map<String, Object> body) {
        Indicator ind = new Indicator();
        ind.setId("ind_" + UUID.randomUUID().toString().substring(0, 8));
        ind.setName((String) body.getOrDefault("name", ""));
        ind.setCategory((String) body.getOrDefault("category", ""));
        ind.setFormula((String) body.getOrDefault("formula", ""));
        ind.setDescription((String) body.getOrDefault("description", ""));
        if (body.containsKey("weight") && body.get("weight") != null) {
            Object w = body.get("weight");
            ind.setWeight(w instanceof Double ? (Double) w : Double.valueOf(String.valueOf(w)));
        }
        indicatorRepo.save(ind);
        return ResponseEntity.ok(Map.of("success", true, "message", "指标已保存", "id", ind.getId()));
    }

    @GetMapping("/indicator/{indicatorId}")
    public ResponseEntity<Map<String, Object>> getIndicator(@PathVariable String indicatorId) {
        Optional<Indicator> opt = indicatorRepo.findById(indicatorId);
        if (opt.isEmpty()) return ResponseEntity.notFound().build();
        return ResponseEntity.ok(Map.of("success", true, "data", opt.get()));
    }

    @PutMapping("/indicator/{indicatorId}")
    public ResponseEntity<Map<String, Object>> updateIndicator(@PathVariable String indicatorId,
                                                                @RequestBody Map<String, Object> body) {
        Optional<Indicator> opt = indicatorRepo.findById(indicatorId);
        if (opt.isEmpty()) return ResponseEntity.notFound().build();
        Indicator ind = opt.get();
        if (body.containsKey("name")) ind.setName((String) body.get("name"));
        if (body.containsKey("category")) ind.setCategory((String) body.get("category"));
        if (body.containsKey("formula")) ind.setFormula((String) body.get("formula"));
        if (body.containsKey("description")) ind.setDescription((String) body.get("description"));
        if (body.containsKey("weight") && body.get("weight") != null) {
            Object w = body.get("weight");
            ind.setWeight(w instanceof Double ? (Double) w : Double.valueOf(String.valueOf(w)));
        }
        indicatorRepo.save(ind);
        return ResponseEntity.ok(Map.of("success", true, "message", "指标已更新"));
    }

    @DeleteMapping("/indicator/{indicatorId}")
    public ResponseEntity<Map<String, Object>> deleteIndicator(@PathVariable String indicatorId) {
        indicatorRepo.deleteById(indicatorId);
        return ResponseEntity.ok(Map.of("success", true, "message", "指标已删除"));
    }

    // ==================== 大模型配置 多配置管理 ====================

    /** 列出所有大模型配置 */
    @GetMapping("/config/llm/list")
    public ResponseEntity<Map<String, Object>> listLlmConfigs() {
        List<LlmConfig> configs = llmConfigRepo.findAll();
        if (configs.isEmpty()) {
            // Read endpoints stay side-effect free. Return a safe unsaved template so an
            // unauthenticated compatibility read cannot mutate configuration state.
            LlmConfig defaultCfg = new LlmConfig();
            defaultCfg.setId("llm_default");
            defaultCfg.setName("DeepSeek 默认");
            defaultCfg.setType("deepseek");
            defaultCfg.setApiUrl("https://api.deepseek.com/v1");
            defaultCfg.setApiKey("");
            defaultCfg.setModel("deepseek-chat");
            defaultCfg.setTemperature(0.7);
            defaultCfg.setMaxTokens(2000);
            defaultCfg.setTopP(0.9);
            defaultCfg.setIsActive(false);
            configs = List.of(defaultCfg);
        }
        List<Map<String, Object>> safeConfigs = new ArrayList<>();
        for (LlmConfig config : configs) safeConfigs.add(toSafeLlmConfig(config));
        return ResponseEntity.ok()
                .header("Cache-Control", "no-store")
                .body(Map.of("success", true, "configs", safeConfigs, "total", safeConfigs.size()));
    }

    /** 保存/创建大模型配置 */
    @PostMapping("/config/llm")
    public ResponseEntity<Map<String, Object>> createLlmConfig(@RequestBody Map<String, Object> body) {
        LlmConfig config = new LlmConfig();
        config.setId("llm_" + System.currentTimeMillis());
        config.setName((String) body.getOrDefault("name", ""));
        config.setType((String) body.getOrDefault("type", "deepseek"));
        config.setApiUrl((String) body.getOrDefault("apiUrl", ""));
        config.setApiKey((String) body.getOrDefault("apiKey", ""));
        config.setModel((String) body.getOrDefault("model", ""));
        config.setTemperature(parseDouble(body.get("temperature"), 0.7));
        config.setMaxTokens(parseInt(body.get("maxTokens"), 2000));
        config.setTopP(parseDouble(body.get("topP"), 0.9));
        config.setContextWindow(parseInt(body.get("contextWindow"), 16384));
        config.setIsActive(false);
        llmConfigRepo.save(config);
        return ResponseEntity.ok(Map.of("success", true, "id", config.getId(), "message", "大模型配置已保存"));
    }

    /** 更新大模型配置 */
    @PutMapping("/config/llm/{id}")
    public ResponseEntity<Map<String, Object>> updateLlmConfig(
            @PathVariable String id, @RequestBody Map<String, Object> body) {
        Optional<LlmConfig> opt = llmConfigRepo.findById(id);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("配置不存在"));
        }
        LlmConfig config = opt.get();
        if (body.containsKey("name")) config.setName((String) body.get("name"));
        if (body.containsKey("type")) config.setType((String) body.get("type"));
        if (body.containsKey("apiUrl")) config.setApiUrl((String) body.get("apiUrl"));
        if (body.containsKey("apiKey")) {
            String apiKey = (String) body.get("apiKey");
            // The masked sentinel returned to browsers never overwrites the stored secret.
            if (apiKey != null && !apiKey.isBlank() && !apiKey.matches("\\*+")) config.setApiKey(apiKey);
        }
        if (body.containsKey("model")) config.setModel((String) body.get("model"));
        if (body.containsKey("temperature")) config.setTemperature(parseDouble(body.get("temperature"), config.getTemperature()));
        if (body.containsKey("maxTokens")) config.setMaxTokens(parseInt(body.get("maxTokens"), config.getMaxTokens()));
        if (body.containsKey("topP")) config.setTopP(parseDouble(body.get("topP"), config.getTopP()));
        if (body.containsKey("contextWindow")) config.setContextWindow(parseInt(body.get("contextWindow"), config.getContextWindow()));
        llmConfigRepo.save(config);
        return ResponseEntity.ok(Map.of("success", true, "message", "配置已更新"));
    }

    /** 删除大模型配置 */
    @DeleteMapping("/config/llm/{id}")
    public ResponseEntity<Map<String, Object>> deleteLlmConfig(@PathVariable String id) {
        Optional<LlmConfig> opt = llmConfigRepo.findById(id);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("配置不存在"));
        }
        llmConfigRepo.delete(opt.get());
        return ResponseEntity.ok(Map.of("success", true, "message", "配置已删除"));
    }

    /** 激活某个大模型配置（同时停用其他配置） */
    @PutMapping("/config/llm/{id}/activate")
    public ResponseEntity<Map<String, Object>> activateLlmConfig(@PathVariable String id) {
        Optional<LlmConfig> opt = llmConfigRepo.findById(id);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("配置不存在"));
        }
        LlmConfig config = opt.get();
        // 先将所有配置置为非活跃
        llmConfigRepo.findAll().forEach(c -> {
            c.setIsActive(false);
            llmConfigRepo.save(c);
        });
        // 激活目标配置
        config.setIsActive(true);
        llmConfigRepo.save(config);
        return ResponseEntity.ok(Map.of("success", true, "message", "已切换至: " + config.getName(), "activeId", id));
    }

    /** 获取当前活跃的大模型配置（供 QA 服务调用） */
    @GetMapping("/config/llm/active")
    public ResponseEntity<Map<String, Object>> getActiveLlmConfig() {
        return llmConfigRepo.findAll().stream()
                .filter(c -> c.getIsActive() != null && c.getIsActive())
                .findFirst()
                .map(config -> ResponseEntity.ok(Map.of(
                        "success", true,
                        "data", Map.of(
                                "type", config.getType(),
                                "apiUrl", config.getApiUrl(),
                                "apiKey", "",
                                "hasApiKey", config.getApiKey() != null && !config.getApiKey().isBlank(),
                                "model", config.getModel(),
                                "temperature", config.getTemperature() != null ? config.getTemperature() : 0.7,
                                "maxTokens", config.getMaxTokens() != null ? config.getMaxTokens() : 2000,
                                "topP", config.getTopP() != null ? config.getTopP() : 0.9,
                                "contextWindow", config.getContextWindow() != null ? config.getContextWindow() : 16384
                        )
                )))
                .orElse(ResponseEntity.ok(Map.of(
                        "success", false,
                        "message", "无活跃配置",
                        "data", Map.of(
                                "type", "deepseek",
                                "apiUrl", "https://api.deepseek.com/v1",
                                "apiKey", "",
                                "model", "deepseek-chat",
                                "temperature", 0.7,
                                "maxTokens", 2000,
                                "topP", 0.9,
                                "contextWindow", 16384
                        )
                )));
    }

    /** 测试大模型 API 连接 */
    @PostMapping("/config/llm/{id}/test")
    public ResponseEntity<Map<String, Object>> testLlmConnection(@PathVariable String id) {
        Optional<LlmConfig> opt = llmConfigRepo.findById(id);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("配置不存在"));
        }

        LlmConfig config = opt.get();
        String baseUrl = config.getApiUrl();
        if (baseUrl == null || baseUrl.isBlank()) {
            return ResponseEntity.ok(Map.of("success", false, "message", "API 地址为空"));
        }

        // 标准化 API URL：去掉尾部斜杠，缺少协议头时 URI.create 会抛出难以理解的原生异常，这里直接给出可执行的提示
        String rawUrl = baseUrl.trim().replaceAll("/+$", "");
        if (!rawUrl.startsWith("http://") && !rawUrl.startsWith("https://")) {
            return ResponseEntity.ok(Map.of(
                "success", false,
                "message", "API 地址必须以 http:// 或 https:// 开头，例如 http://192.168.100.128:25809/v1（使用英文半角冒号）"
            ));
        }
        // 与 LlmChatClient 同一口径：末尾已是版本段（/v1、/v4 等）只补 /chat/completions，
        // 避免智谱的 /v4 被拼成 /v4/v1/chat/completions 而返回 404
        String url = LlmChatClient.normalizeChatUrl(rawUrl);

        long start = System.currentTimeMillis();
        try {
            // 构建标准 OpenAI 兼容测试请求体：字段保持完整。
            // 内网网关（FastAPI/pydantic）常把 stream/temperature 声明为必填字段，
            // 精简请求体会被直接判 400 且无法定位缺失项；max_tokens 取 16 避免部分网关
            // 对过小的输出上限做校验。
            String modelName = config.getModel() != null && !config.getModel().isBlank()
                ? config.getModel() : "gpt-3.5-turbo";
            String requestBody = String.format(
                "{\"model\":\"%s\",\"messages\":[{\"role\":\"system\",\"content\":\"你是连通性检测助手\"},"
                    + "{\"role\":\"user\",\"content\":\"ping\"}],"
                    + "\"temperature\":0.7,\"top_p\":0.9,\"max_tokens\":16,\"stream\":false}",
                modelName.replace("\\", "\\\\").replace("\"", "\\\"")
            );

            java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder()
                .uri(java.net.URI.create(url))
                .header("Content-Type", "application/json; charset=UTF-8")
                .header("Accept", "application/json")
                .header("Authorization", "Bearer " + (config.getApiKey() != null ? config.getApiKey() : ""))
                .POST(java.net.http.HttpRequest.BodyPublishers.ofString(requestBody))
                .timeout(java.time.Duration.ofSeconds(15))
                .build();

            // 必须显式使用 HTTP/1.1：JDK 默认 HTTP/2 会对明文地址发起 h2c 升级请求，
            // 部分内网网关/vLLM 前置代理对升级请求处理不完整，表现为服务端收到 body=None，
            // 直接把请求判成 400。Python 服务用 urllib（HTTP/1.1）调用同一地址则正常。
            java.net.http.HttpClient client = java.net.http.HttpClient.newBuilder()
                .version(java.net.http.HttpClient.Version.HTTP_1_1)
                .connectTimeout(java.time.Duration.ofSeconds(10))
                .build();

            java.net.http.HttpResponse<String> response = client.send(request,
                java.net.http.HttpResponse.BodyHandlers.ofString());

            long elapsed = System.currentTimeMillis() - start;
            int statusCode = response.statusCode();

            if (statusCode >= 200 && statusCode < 300) {
                return ResponseEntity.ok(Map.of(
                    "success", true,
                    "message", "连接成功，API 正常响应 (" + elapsed + "ms)",
                    "latency", elapsed + "ms",
                    "statusCode", statusCode
                ));
            } else {
                // 保留网关返回的完整校验明细（pydantic 的 loc 会指出具体缺失/非法字段），
                // 仅在超长时截断，避免前端提示不可读
                String respBody = response.body();
                if (respBody != null && respBody.length() > 2000) {
                    respBody = respBody.substring(0, 2000) + "...";
                }
                return ResponseEntity.ok(Map.of(
                    "success", false,
                    "message", "API 返回错误 (" + statusCode + ") — " + (respBody != null ? respBody : ""),
                    "statusCode", statusCode,
                    "latency", elapsed + "ms"
                ));
            }

        } catch (Exception e) {
            long elapsed = System.currentTimeMillis() - start;
            String errorMsg = e.getMessage();
            String errorType = e.getClass().getSimpleName();

            if (errorMsg != null && (errorMsg.toLowerCase().contains("timeout") || errorMsg.contains("timed out"))) {
                return ResponseEntity.ok(Map.of(
                    "success", false,
                    "message", "连接超时 (" + elapsed + "ms)，请检查 API 地址是否正确",
                    "error", errorType + ": " + errorMsg
                ));
            }

            return ResponseEntity.ok(Map.of(
                "success", false,
                "message", "测试失败: " + (errorMsg != null ? errorMsg : errorType),
                "error", errorType + ": " + (errorMsg != null ? errorMsg : "")
            ));
        }
    }

    private double parseDouble(Object val, double defaultVal) {
        if (val == null) return defaultVal;
        return val instanceof Double ? (Double) val : Double.parseDouble(String.valueOf(val));
    }
    private int parseInt(Object val, int defaultVal) {
        if (val == null) return defaultVal;
        return val instanceof Integer ? (Integer) val : Integer.parseInt(String.valueOf(val));
    }
    private Map<String, Object> errorMap(String message) {
        Map<String, Object> map = new java.util.HashMap<>();
        map.put("success", false);
        map.put("message", message);
        return map;
    }

    private Map<String, Object> toSafeLlmConfig(LlmConfig config) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("id", config.getId());
        result.put("name", config.getName());
        result.put("type", config.getType());
        result.put("apiUrl", config.getApiUrl());
        result.put("apiKey", "");
        result.put("hasApiKey", config.getApiKey() != null && !config.getApiKey().isBlank());
        result.put("model", config.getModel());
        result.put("temperature", config.getTemperature());
        result.put("maxTokens", config.getMaxTokens());
        result.put("topP", config.getTopP());
        result.put("isActive", config.getIsActive());
        result.put("createTime", config.getCreateTime() == null ? "" : config.getCreateTime().toString());
        result.put("updateTime", config.getUpdateTime() == null ? "" : config.getUpdateTime().toString());
        return result;
    }

    // ==================== 数据表结构读取 ====================
    @PostMapping("/dataset/{datasetId}/read-structure")
    public ResponseEntity<Map<String, Object>> readTableStructure(
            @PathVariable String datasetId,
            @RequestBody Map<String, String> body) {
        Optional<Dataset> optDs = datasetRepo.findById(datasetId);
        if (optDs.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据集不存在"));
        }
        Dataset ds = optDs.get();
        if (ds.getDatabaseId() == null) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据集未关联数据库"));
        }

        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(ds.getDatabaseId());
        if (optDb.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "关联的数据库配置不存在"));
        }

        String tableName = body.getOrDefault("tableName", "");
        if (!isSafeMetadataTableName(tableName)) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "表名为空或包含不支持的字符"));
        }
        tableName = tableName.trim();

        // Save tableName to dataset
        ds.setTableName(tableName);
        datasetRepo.save(ds);

        return readTableColumns(optDb.get(), tableName);
    }

    @GetMapping("/dataset/{datasetId}/structure")
    public ResponseEntity<Map<String, Object>> getTableStructure(@PathVariable String datasetId) {
        Optional<Dataset> optDs = datasetRepo.findById(datasetId);
        if (optDs.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据集不存在"));
        }
        Dataset ds = optDs.get();
        if (ds.getTableName() == null || ds.getDatabaseId() == null) {
            return ResponseEntity.ok(Map.of("success", true, "columns", List.of(), "message", "未读取表结构"));
        }

        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(ds.getDatabaseId());
        if (optDb.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据库配置不存在"));
        }

        return readTableColumns(optDb.get(), ds.getTableName());
    }

    /**
     * 读取数据集的列画像（取值范围 + 数据示例），用于注解界面展示。
     *
     * <p>只读采样，不落库；读不到或单列失败时返回空画像，不阻断注解流程。</p>
     */
    @GetMapping("/dataset/{datasetId}/column-profile")
    public ResponseEntity<Map<String, Object>> getColumnProfile(@PathVariable String datasetId) {
        Optional<Dataset> optDs = datasetRepo.findById(datasetId);
        if (optDs.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据集不存在"));
        }
        Dataset ds = optDs.get();
        List<Map<String, Object>> columns = readStructureColumns(ds);
        return ResponseEntity.ok(columnProfileService.profile(datasetId, columns));
    }

    private ResponseEntity<Map<String, Object>> readTableColumns(DatabaseConfig dbConfig, String tableName) {
        if (!isSafeMetadataTableName(tableName)) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据集表名为空或包含不支持的字符"));
        }
        tableName = tableName.trim();
        Driver driver = findDriverByType(dbConfig.getType());
        if (driver == null) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "不支持的数据库类型: " + dbConfig.getType()));
        }

        String jdbcUrl = (driver.getUrlTemplate() != null ? driver.getUrlTemplate() : "")
                .replace("{host}", dbConfig.getHost())
                .replace("{port}", String.valueOf(dbConfig.getPort()))
                .replace("{database}", dbConfig.getDbName());

        try {
            try (Connection conn = getJdbcConnection(driver, jdbcUrl, dbConfig.getUsername(), dbConfig.getPassword())) {
                DatabaseMetaData metadata = conn.getMetaData();
                // 统一走表结构读取器：自动枚举 schema 与大小写，元数据为空时用空结果集兜底
                // （达梦/Oracle 的视图与小写表名靠这个才能读到列）。
                List<Map<String, Object>> columns = com.assessment.admin.service.TableStructureReader
                        .read(conn, tableName);

                Map<String, Object> response = new LinkedHashMap<>();
                response.put("success", true);
                response.put("tableName", tableName);
                response.put("columns", columns);
                response.put("count", columns.size());
                if (columns.isEmpty()) {
                    response.put("message", "未能读取表结构：已尝试 schema、大小写与空结果集三种方式，"
                            + "请确认表名/视图名正确，且当前账号对该对象有查询权限");
                }
                appendDatabaseProfile(response, dbConfig, metadata);
                return ResponseEntity.ok(response);
            }
        } catch (Exception e) {
            return ResponseEntity.ok(Map.of("success", false, "message", "读取表结构失败: " + e.getMessage()));
        }
    }

    private List<Map<String, Object>> readMetadataColumns(
            DatabaseMetaData metadata, String catalog, String schema, String tableName) throws SQLException {
        Set<String> primaryKeys = new HashSet<>();
        try {
            try (ResultSet rs = metadata.getPrimaryKeys(catalog, schema, tableName)) {
                while (rs.next()) {
                    String columnName = rs.getString("COLUMN_NAME");
                    if (columnName != null) primaryKeys.add(columnName.toLowerCase(Locale.ROOT));
                }
            }
        } catch (SQLException ignored) {
            // 部分旧 JDBC 驱动不支持主键元数据；仍返回字段，主键标记默认为 false。
        }

        List<Map<String, Object>> columns = new ArrayList<>();
        try (ResultSet rs = metadata.getColumns(catalog, schema, tableName, "%")) {
            while (rs.next()) {
                String columnName = rs.getString("COLUMN_NAME");
                Map<String, Object> column = new LinkedHashMap<>();
                column.put("columnName", columnName);
                column.put("dataType", Objects.toString(rs.getString("TYPE_NAME"), ""));
                column.put("isNullable", rs.getInt("NULLABLE") != DatabaseMetaData.columnNoNulls);
                column.put("isPrimaryKey", columnName != null && primaryKeys.contains(columnName.toLowerCase(Locale.ROOT)));
                column.put("comment", Objects.toString(rs.getString("REMARKS"), ""));
                column.put("ordinalPosition", rs.getInt("ORDINAL_POSITION"));
                columns.add(column);
            }
        }
        columns.sort(Comparator.comparingInt(item -> ((Number) item.get("ordinalPosition")).intValue()));
        columns.forEach(item -> item.remove("ordinalPosition"));
        return columns;
    }

    private void appendMetadataTables(
            DatabaseMetaData metadata,
            String catalog,
            String schema,
            List<Map<String, Object>> tables,
            Set<String> seen) throws SQLException {
        Set<String> systemSchemas = Set.of(
                "information_schema", "pg_catalog", "sys", "mysql", "performance_schema",
                // Oracle 系统 schema
                "system", "ctxsys", "mdsys", "xdb", "wmsys", "outln", "dbsnmp",
                "appqossys", "oracle_ocm", "dvsys", "lbacsys", "gsmadmin_internal",
                "sysman", "aux_stats$", "dip", "oem_monitor", "remotesys",
                // 达梦 系统 schema
                "sysdba", "sysauditor", "syssso",
                // SQL Server 系统 schema
                "sysadmin"
        );
        int rawCount = 0;
        try (ResultSet rs = metadata.getTables(catalog, schema, "%", new String[]{"TABLE", "VIEW"})) {
            while (rs.next()) {
                rawCount++;
                String tableName = rs.getString("TABLE_NAME");
                String schemaName = Objects.toString(rs.getString("TABLE_SCHEM"), "");
                if (tableName == null
                        || tableName.isBlank()
                        || systemSchemas.contains(schemaName.toLowerCase(Locale.ROOT))
                        || !seen.add(tableName.toLowerCase(Locale.ROOT))) {
                    continue;
                }
                Map<String, Object> table = new LinkedHashMap<>();
                table.put("tableName", tableName);
                table.put("schemaName", schemaName);
                table.put("catalogName", Objects.toString(rs.getString("TABLE_CAT"), ""));
                // 读取表注释（JDBC getTables() 第5列 REMARKS），供 Python 侧表选择语义匹配使用
                table.put("tableComment", Objects.toString(rs.getString("REMARKS"), ""));
                tables.add(table);
            }
        }
        if (rawCount > 0) {
            logger.info("JDBC元数据: catalog={}, schema={}, 原始={}张, 保留={}张",
                    catalog, schema, rawCount, tables.size());
        }
    }

    private String safeCatalog(Connection connection) {
        try {
            return connection.getCatalog();
        } catch (SQLException ignored) {
            return null;
        }
    }

    private String safeSchema(Connection connection) {
        try {
            return connection.getSchema();
        } catch (SQLException | AbstractMethodError ignored) {
            return null;
        }
    }

    /**
     * Attach both the configured driver type and the JDBC driver's actual
     * database product information. SQL generation uses the actual product
     * first, so a custom driver id does not accidentally select the wrong
     * dialect.
     */
    private void appendDatabaseProfile(
            Map<String, Object> target,
            DatabaseConfig dbConfig,
            DatabaseMetaData metadata) {
        target.put("databaseType", Objects.toString(dbConfig.getType(), ""));
        try {
            target.put("databaseProductName", Objects.toString(metadata.getDatabaseProductName(), ""));
        } catch (SQLException ignored) {
            target.put("databaseProductName", "");
        }
        try {
            target.put("databaseProductVersion", Objects.toString(metadata.getDatabaseProductVersion(), ""));
        } catch (SQLException ignored) {
            target.put("databaseProductVersion", "");
        }
        try {
            target.put("identifierQuoteString", Objects.toString(metadata.getIdentifierQuoteString(), "").trim());
        } catch (SQLException ignored) {
            target.put("identifierQuoteString", "");
        }
    }

    private boolean isSafeMetadataTableName(String tableName) {
        return tableName != null
                && !tableName.trim().isEmpty()
                && tableName.length() <= 256
                && tableName.matches("[\\p{L}\\p{N}_$# .-]+");
    }

    /**
     * 判断是否为 Oracle / 达梦 类数据库（使用 user_tables 兜底查询）
     * 通过 JDBC 驱动类名判断，比 Driver.name 更可靠
     */
    private boolean isOracleLike(Driver driver) {
        if (driver == null) return false;
        String cls = driver.getDriverClass();
        return cls != null && (cls.contains("oracle") || cls.contains("dm.jdbc"));
    }

    /**
     * 通过直接 SQL 查询 user_tables 获取当前用户拥有的表（兜底方案）
     * Oracle/达梦 JDBC 驱动的 getTables() 在某些版本中可能返回空，此方法作为补充。
     */
    private void appendTablesViaSql(Connection conn, List<Map<String, Object>> tables, Set<String> seen) {
        try (Statement stmt = conn.createStatement();
             ResultSet rs = stmt.executeQuery(
                     "SELECT t.table_name, COALESCE(c.comments, '') AS table_comment " +
                     "FROM user_tables t LEFT JOIN user_tab_comments c " +
                     "ON t.table_name = c.table_name ORDER BY t.table_name")) {
            while (rs.next()) {
                String tableName = rs.getString(1);
                if (tableName == null || tableName.isBlank() || !seen.add(tableName.toLowerCase(Locale.ROOT))) {
                    continue;
                }
                Map<String, Object> table = new LinkedHashMap<>();
                table.put("tableName", tableName);
                table.put("schemaName", "");
                table.put("catalogName", "");
                table.put("tableComment", Objects.toString(rs.getString(2), ""));
                tables.add(table);
            }
        } catch (SQLException e) {
            logger.warn("user_tables 兜底查询失败: {}", e.getMessage());
            // 尝试 all_tables（用户可能有跨 schema 访问权限）
            try (Statement stmt2 = conn.createStatement();
                 ResultSet rs2 = stmt2.executeQuery("SELECT table_name FROM all_tables ORDER BY table_name")) {
                while (rs2.next()) {
                    String tableName = rs2.getString(1);
                    if (tableName == null || tableName.isBlank() || !seen.add(tableName.toLowerCase(Locale.ROOT))) {
                        continue;
                    }
                    Map<String, Object> table = new LinkedHashMap<>();
                    table.put("tableName", tableName);
                    table.put("schemaName", "");
                    table.put("catalogName", "");
                    table.put("tableComment", "");
                    tables.add(table);
                }
            } catch (SQLException e2) {
                logger.warn("all_tables 兜底查询也失败: {}", e2.getMessage());
            }
        }
        // 视图同样要补齐：财务/业务库常以 v_ 开头的视图对外提供数据
        appendViewsViaSql(conn, tables, seen);
    }

    /** 达梦/Oracle 兜底：补视图（user_views → all_views）。 */
    private void appendViewsViaSql(Connection conn, List<Map<String, Object>> tables, Set<String> seen) {
        try (Statement stmt = conn.createStatement();
             ResultSet rs = stmt.executeQuery("SELECT view_name FROM user_views ORDER BY view_name")) {
            appendViewRows(rs, "", tables, seen, 1);
        } catch (SQLException e) {
            logger.warn("user_views 兜底查询失败: {}", e.getMessage());
            try (Statement stmt = conn.createStatement();
                 ResultSet rs = stmt.executeQuery(
                         "SELECT owner, view_name FROM all_views ORDER BY owner, view_name")) {
                appendViewRows(rs, null, tables, seen, 2);
            } catch (SQLException e2) {
                logger.warn("all_views 兜底查询也失败: {}", e2.getMessage());
            }
        }
    }

    private void appendViewRows(ResultSet rs, String fixedSchema,
                                List<Map<String, Object>> tables, Set<String> seen,
                                int nameColumn) throws SQLException {
        while (rs.next()) {
            String schema = fixedSchema == null ? Objects.toString(rs.getString(1), "") : fixedSchema;
            String name = rs.getString(nameColumn);
            if (name == null || name.isBlank() || !seen.add(name.toLowerCase(Locale.ROOT))) {
                continue;
            }
            Map<String, Object> table = new LinkedHashMap<>();
            table.put("tableName", name);
            table.put("schemaName", schema);
            table.put("catalogName", "");
            table.put("tableComment", "");
            table.put("objectType", "VIEW");
            tables.add(table);
        }
    }

    // ==================== 字段标注 ====================
    @GetMapping("/dataset/{datasetId}/fields")
    public ResponseEntity<Map<String, Object>> getFields(@PathVariable String datasetId) {
        List<FieldAnnotation> fields = fieldAnnotationRepo.findByDatasetId(datasetId);
        return ResponseEntity.ok(Map.of("success", true, "fields", fields, "total", fields.size()));
    }

    /**
     * 读取数据集物理表结构的列（best-effort）。
     *
     * 注解结构校验需要真实列清单；读不到（未关联数据库/库不可达）时返回空列表，
     * 由校验器降级为"跳过结构校验"，绝不因读结构失败而拒绝保存注解。
     */
    private List<Map<String, Object>> readStructureColumns(Dataset ds) {
        if (ds.getTableName() == null || ds.getTableName().isBlank() || ds.getDatabaseId() == null) {
            return List.of();
        }
        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(ds.getDatabaseId());
        if (optDb.isEmpty()) {
            return List.of();
        }
        try {
            ResponseEntity<Map<String, Object>> resp = readTableColumns(optDb.get(), ds.getTableName());
            Map<String, Object> body = resp.getBody();
            if (body == null || !Boolean.TRUE.equals(body.get("success"))) {
                return List.of();
            }
            if (!(body.get("columns") instanceof List<?> list)) {
                return List.of();
            }
            List<Map<String, Object>> columns = new ArrayList<>();
            for (Object item : list) {
                if (item instanceof Map<?, ?> map) {
                    @SuppressWarnings("unchecked")
                    Map<String, Object> cast = (Map<String, Object>) map;
                    columns.add(cast);
                }
            }
            return columns;
        } catch (Exception e) {
            logger.warn("读取表结构失败 dataset={}: {}", ds.getId(), e.getMessage());
            return List.of();
        }
    }

    /** 已落库的字段注解 → 校验器入参。 */
    private List<com.assessment.admin.service.AnnotationValidator.FieldSemantic> toFieldSemantics(
            List<FieldAnnotation> fields) {
        List<com.assessment.admin.service.AnnotationValidator.FieldSemantic> out = new ArrayList<>();
        if (fields == null) {
            return out;
        }
        for (FieldAnnotation fa : fields) {
            out.add(new com.assessment.admin.service.AnnotationValidator.FieldSemantic(
                    fa.getColumnName(), fa.getSemanticJson()));
        }
        return out;
    }

    /** 注解校验失败时的统一拒绝响应。 */
    private ResponseEntity<Map<String, Object>> rejectByAnnotations(
            com.assessment.admin.service.AnnotationValidator.Result check) {
        Map<String, Object> fail = new LinkedHashMap<>();
        fail.put("success", false);
        fail.put("message", "语义注解结构校验未通过，已拒绝保存（共 "
                + check.getErrors().size() + " 处）");
        fail.put("errors", check.getErrors());
        fail.put("warnings", check.getWarnings());
        return ResponseEntity.badRequest().body(fail);
    }

    @PostMapping("/dataset/{datasetId}/fields")
    public ResponseEntity<Map<String, Object>> saveFieldAnnotations(
            @PathVariable String datasetId,
            @RequestBody List<Map<String, Object>> body) {
        Optional<Dataset> optDs = datasetRepo.findById(datasetId);
        if (optDs.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据集不存在"));
        }
        Dataset ds = optDs.get();

        // 语义格式校验前置：不合格直接拒绝，避免"保存成功但消费侧解析不出"的静默降级
        List<String> errors = new ArrayList<>();
        if (!semanticSchemaValidator.isAvailable()) {
            errors.add("语义格式校验不可用（" + semanticSchemaValidator.getUnavailableReason()
                    + "），已拒绝保存以免写入无法校验的注解");
        } else {
            for (Map<String, Object> item : body) {
                String column = Objects.toString(item.get("columnName"), "");
                List<String> fieldErrors = semanticSchemaValidator.validateField(
                        Objects.toString(item.get("semanticJson"), null));
                for (String err : fieldErrors) {
                    errors.add("字段 " + column + "：" + err);
                }
            }
        }
        if (!errors.isEmpty()) {
            Map<String, Object> fail = new LinkedHashMap<>();
            fail.put("success", false);
            fail.put("message", "语义注解格式校验未通过，已拒绝保存（共 " + errors.size() + " 处）");
            fail.put("errors", errors);
            return ResponseEntity.badRequest().body(fail);
        }

        // 结构一致性校验（拒绝保存）+ 值域采样（仅告警）：把重量级校验从页面生成期左移到保存期
        List<com.assessment.admin.service.AnnotationValidator.FieldSemantic> fieldSemantics = new ArrayList<>();
        for (Map<String, Object> item : body) {
            fieldSemantics.add(new com.assessment.admin.service.AnnotationValidator.FieldSemantic(
                    Objects.toString(item.get("columnName"), ""),
                    Objects.toString(item.get("semanticJson"), null)));
        }
        com.assessment.admin.service.AnnotationValidator.Result check = annotationValidator.validate(
                ds.getTableName(), readStructureColumns(ds), ds.getSemanticJson(),
                fieldSemantics, ds.getId());
        if (check.isRejected()) {
            return rejectByAnnotations(check);
        }

        // Delete existing annotations for this dataset
        fieldAnnotationRepo.deleteByDatasetId(datasetId);

        // Save new annotations
        for (Map<String, Object> item : body) {
            FieldAnnotation fa = new FieldAnnotation();
            fa.setId("fa_" + UUID.randomUUID().toString().substring(0, 8));
            fa.setDatasetId(datasetId);
            fa.setTableName(ds.getTableName());
            fa.setColumnName((String) item.get("columnName"));
            fa.setColumnType((String) item.get("columnType"));
            fa.setIsPrimaryKey(item.get("isPrimaryKey") instanceof Boolean ? (Boolean) item.get("isPrimaryKey") : false);
            fa.setIsNullable(item.get("isNullable") instanceof Boolean ? (Boolean) item.get("isNullable") : false);
            fa.setColumnComment((String) item.get("columnComment"));
            fa.setAnnotation((String) item.get("annotation"));
            fa.setBusinessMeaning((String) item.get("businessMeaning"));
            fa.setMeaningSource(normalizeMeaningSource(item.get("meaningSource"),
                    (String) item.get("businessMeaning"), item.containsKey("meaningSource")));
            fa.setDataCategory((String) item.get("dataCategory"));
            fa.setValueRange(Objects.toString(item.get("valueRange"), ""));
            fa.setDataSample(Objects.toString(item.get("dataSample"), ""));
            fa.setProvenanceJson(Objects.toString(item.get("provenanceJson"), ""));
            fa.setSemanticJson(Objects.toString(item.get("semanticJson"), null));
            fieldAnnotationRepo.save(fa);
        }
        // 字段角色已落库：若数据集级四项为空，用角色自动补齐（不覆盖已有值）
        autoFillDatasetSemantic(ds, fieldAnnotationRepo.findByDatasetId(datasetId));

        // 注解已落库，通知 ipage 失效其进程内缓存（未配置 ipage 时跳过）
        List<String> warnings = new ArrayList<>();
        warnings.addAll(check.getWarnings());
        String invalidateError = ipPageCacheInvalidator.invalidate(
                ds.getDatabaseId(), Collections.singletonList(ds.getTableName()));
        if (invalidateError != null) {
            warnings.add(invalidateError);
        }

        // 记录校验通过的时间与结构指纹（供"注解是否过期"判定与页面提示）
        if (check.isStructureChecked()) {
            ds.setAnnotationValidatedAt(java.time.LocalDateTime.now());
            ds.setAnnotationStructureFingerprint(check.getStructureFingerprint());
            datasetRepo.save(ds);
        }

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("success", true);
        result.put("message", "标注已保存");
        result.put("total", body.size());
        result.put("warnings", warnings);
        result.put("sampled", check.isSampled());
        return ResponseEntity.ok(result);
    }

    /**
     * 保存数据集级领域语义（entityKind / 航迹拆分键 / 事件时间列 / 几何列）。
     *
     * 请求体：{@code {"semanticJson": "{...}"}}，空串表示清除语义。
     * 校验不通过直接拒绝；保存成功后同样触发 ipage 缓存失效。
     */
    @PutMapping("/dataset/{datasetId}/semantic")
    public ResponseEntity<Map<String, Object>> saveDatasetSemantic(
            @PathVariable String datasetId,
            @RequestBody Map<String, Object> body) {
        Optional<Dataset> optDs = datasetRepo.findById(datasetId);
        if (optDs.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据集不存在"));
        }
        Dataset ds = optDs.get();
        String semantic = Objects.toString(body.get("semanticJson"), null);

        if (!semanticSchemaValidator.isAvailable()) {
            Map<String, Object> fail = new LinkedHashMap<>();
            fail.put("success", false);
            fail.put("message", "语义格式校验不可用（" + semanticSchemaValidator.getUnavailableReason()
                    + "），已拒绝保存以免写入无法校验的注解");
            return ResponseEntity.badRequest().body(fail);
        }
        List<String> errors = semanticSchemaValidator.validateDataset(semantic);
        if (!errors.isEmpty()) {
            Map<String, Object> fail = new LinkedHashMap<>();
            fail.put("success", false);
            fail.put("message", "数据集级语义格式校验未通过，已拒绝保存（共 " + errors.size() + " 处）");
            fail.put("errors", errors);
            return ResponseEntity.badRequest().body(fail);
        }

        // 结构一致性校验：数据集级语义引用的列必须真实存在（值域采样在此不做，
        // 采样只发生在"整表字段注解保存"与"手动校验"两个入口，避免重复查库）
        com.assessment.admin.service.AnnotationValidator.Result check = annotationValidator.validate(
                ds.getTableName(), readStructureColumns(ds), semantic,
                toFieldSemantics(fieldAnnotationRepo.findByDatasetId(datasetId)), null);
        if (check.isRejected()) {
            return rejectByAnnotations(check);
        }

        ds.setSemanticJson(semantic == null || semantic.isBlank() ? null : semantic);
        // 前端保存数据集语义后，按最新字段身份同步派生键（时间列/主坐标/拆分键），
        // 避免隐藏项残留旧值覆盖字段身份修改。
        autoFillDatasetSemantic(ds, fieldAnnotationRepo.findByDatasetId(datasetId));
        if (check.isStructureChecked()) {
            ds.setAnnotationValidatedAt(java.time.LocalDateTime.now());
            ds.setAnnotationStructureFingerprint(check.getStructureFingerprint());
        }
        datasetRepo.save(ds);

        List<String> warnings = new ArrayList<>();
        warnings.addAll(check.getWarnings());
        String invalidateError = ipPageCacheInvalidator.invalidate(
                ds.getDatabaseId(), Collections.singletonList(ds.getTableName()));
        if (invalidateError != null) {
            warnings.add(invalidateError);
        }
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("success", true);
        result.put("message", "数据集级语义已保存");
        result.put("warnings", warnings);
        return ResponseEntity.ok(result);
    }

    /**
     * 手动校验注解（不落库）：返回结构错误、值域告警、结构指纹与"注解是否过期"。
     *
     * 用于管理端"校验注解"按钮：改过表结构后可随时复核，无需重新保存注解。
     */
    @PostMapping("/dataset/{datasetId}/annotations/validate")
    public ResponseEntity<Map<String, Object>> validateAnnotations(@PathVariable String datasetId) {
        Optional<Dataset> optDs = datasetRepo.findById(datasetId);
        if (optDs.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据集不存在"));
        }
        Dataset ds = optDs.get();
        com.assessment.admin.service.AnnotationValidator.Result check = annotationValidator.validate(
                ds.getTableName(), readStructureColumns(ds), ds.getSemanticJson(),
                toFieldSemantics(fieldAnnotationRepo.findByDatasetId(datasetId)), ds.getId());

        java.time.LocalDateTime validatedAt = ds.getAnnotationValidatedAt();
        String stored = ds.getAnnotationStructureFingerprint();
        boolean expired = check.isStructureChecked() && stored != null && !stored.isBlank()
                && !stored.equals(check.getStructureFingerprint());

        Map<String, Object> body = new LinkedHashMap<>();
        body.put("success", true);
        body.put("errors", check.getErrors());
        body.put("warnings", check.getWarnings());
        body.put("structureChecked", check.isStructureChecked());
        body.put("sampled", check.isSampled());
        body.put("structureFingerprint", check.getStructureFingerprint());
        body.put("validatedAt", validatedAt == null ? "" : validatedAt.toString());
        body.put("expired", expired);
        if (check.isRejected()) {
            body.put("message", "注解存在 " + check.getErrors().size() + " 处结构问题，请修正后重新保存");
        } else if (expired) {
            body.put("message", "注解结构校验通过，但表结构自上次校验后已变化，建议复核注解");
        } else if (check.getWarnings().isEmpty()) {
            body.put("message", "注解校验通过");
        } else {
            body.put("message", "注解校验通过，存在 " + check.getWarnings().size() + " 条提示");
        }
        return ResponseEntity.ok(body);
    }

    // ==================== 语义注解草稿（LLM 生成 + 人工审核） ====================

    /**
     * 生成注解草稿（不落正式注解）。
     *
     * 需要 {@code annotation.draft.enabled=true}；草稿经格式/结构/值域三层校验后入审核队列，
     * 未通过审核前对页面生成完全不可见。
     */
    @PostMapping("/dataset/{datasetId}/annotations/draft/generate")
    public ResponseEntity<Map<String, Object>> generateAnnotationDraft(
            @PathVariable String datasetId,
            @RequestHeader(value = "X-User-Id", required = false) String userId) {
        try {
            Map<String, Object> data = annotationDraftService.generate(datasetId, actorOf(userId));
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("success", true);
            body.put("message", "已生成 " + data.get("total") + " 条注解草稿，请审核后生效");
            body.putAll(data);
            return ResponseEntity.ok(body);
        } catch (IllegalStateException e) {
            return ResponseEntity.badRequest().body(errorMap(e.getMessage()));
        } catch (Exception e) {
            logger.error("生成注解草稿失败 dataset={}: {}", datasetId, e.getMessage(), e);
            return ResponseEntity.badRequest().body(errorMap("生成注解草稿失败：" + e.getMessage()));
        }
    }

    /** 草稿列表（默认只返回待审 draft）。 */
    @GetMapping("/dataset/{datasetId}/annotations/drafts")
    public ResponseEntity<Map<String, Object>> listAnnotationDrafts(
            @PathVariable String datasetId,
            @RequestParam(value = "status", required = false, defaultValue = "draft") String status) {
        List<com.assessment.admin.model.AnnotationDraft> drafts =
                annotationDraftService.list(datasetId, status);
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("success", true);
        body.put("total", drafts.size());
        body.put("items", drafts);
        return ResponseEntity.ok(body);
    }

    /** 草稿统计（列表页角标用）。 */
    @GetMapping("/dataset/{datasetId}/annotations/drafts/summary")
    public ResponseEntity<Map<String, Object>> annotationDraftSummary(@PathVariable String datasetId) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("success", true);
        body.putAll(annotationDraftService.summary(datasetId));
        return ResponseEntity.ok(body);
    }

    /** 人工修改草稿内容（改完重新跑三层校验）。 */
    @PutMapping("/annotations/draft/{draftId}")
    public ResponseEntity<Map<String, Object>> updateAnnotationDraft(
            @PathVariable String draftId,
            @RequestBody Map<String, Object> body,
            @RequestHeader(value = "X-User-Id", required = false) String userId) {
        try {
            String draftJson = Objects.toString(body.get("draftJson"), "");
            com.assessment.admin.model.AnnotationDraft saved =
                    annotationDraftService.updateDraft(draftId, draftJson, actorOf(userId));
            Map<String, Object> result = new LinkedHashMap<>();
            result.put("success", true);
            result.put("message", "草稿已更新并重新校验");
            result.put("item", saved);
            return ResponseEntity.ok(result);
        } catch (IllegalStateException e) {
            return ResponseEntity.badRequest().body(errorMap(e.getMessage()));
        }
    }

    /**
     * 通过单条草稿（写入正式注解并触发缓存失效）。
     *
     * 请求体可选 {@code {"force": true, "remark": "理由"}}：当草稿存在硬错误（如值域未覆盖）
     * 但人工确认取值合法时，可带理由强制通过；整批通过不接受带硬错误的条目。
     */
    @PostMapping("/annotations/draft/{draftId}/approve")
    public ResponseEntity<Map<String, Object>> approveAnnotationDraft(
            @PathVariable String draftId,
            @RequestBody(required = false) Map<String, Object> body,
            @RequestHeader(value = "X-User-Id", required = false) String userId) {
        try {
            boolean force = body != null && Boolean.TRUE.equals(body.get("force"));
            String remark = body == null ? "" : Objects.toString(body.get("remark"), "");
            return ResponseEntity.ok(annotationDraftService.approve(draftId, actorOf(userId), force, remark));
        } catch (IllegalStateException e) {
            return ResponseEntity.badRequest().body(errorMap(e.getMessage()));
        } catch (Exception e) {
            logger.error("草稿生效失败 draft={}: {}", draftId, e.getMessage(), e);
            return ResponseEntity.badRequest().body(errorMap("草稿生效失败：" + e.getMessage()));
        }
    }

    /** 驳回单条草稿（可附意见，供"按意见重生成"使用）。 */
    @PostMapping("/annotations/draft/{draftId}/reject")
    public ResponseEntity<Map<String, Object>> rejectAnnotationDraft(
            @PathVariable String draftId,
            @RequestBody(required = false) Map<String, Object> body,
            @RequestHeader(value = "X-User-Id", required = false) String userId) {
        try {
            String remark = body == null ? "" : Objects.toString(body.get("remark"), "");
            return ResponseEntity.ok(annotationDraftService.reject(draftId, remark, actorOf(userId)));
        } catch (IllegalStateException e) {
            return ResponseEntity.badRequest().body(errorMap(e.getMessage()));
        }
    }

    /** 按驳回意见重生成单条草稿。 */
    @PostMapping("/annotations/draft/{draftId}/regenerate")
    public ResponseEntity<Map<String, Object>> regenerateAnnotationDraft(
            @PathVariable String draftId,
            @RequestHeader(value = "X-User-Id", required = false) String userId) {
        try {
            com.assessment.admin.model.AnnotationDraft created =
                    annotationDraftService.regenerate(draftId, actorOf(userId));
            Map<String, Object> result = new LinkedHashMap<>();
            result.put("success", true);
            result.put("message", "已按驳回意见重新生成草稿");
            result.put("item", created);
            return ResponseEntity.ok(result);
        } catch (IllegalStateException e) {
            return ResponseEntity.badRequest().body(errorMap(e.getMessage()));
        } catch (Exception e) {
            logger.error("草稿重生成失败 draft={}: {}", draftId, e.getMessage(), e);
            return ResponseEntity.badRequest().body(errorMap("草稿重生成失败：" + e.getMessage()));
        }
    }

    /** 整批通过（跳过带硬错误的条目，例如值域编造）。 */
    @PostMapping("/annotations/drafts/batch/{batchId}/approve")
    public ResponseEntity<Map<String, Object>> approveAnnotationDraftBatch(
            @PathVariable String batchId,
            @RequestHeader(value = "X-User-Id", required = false) String userId) {
        try {
            return ResponseEntity.ok(annotationDraftService.approveBatch(batchId, actorOf(userId)));
        } catch (Exception e) {
            return ResponseEntity.badRequest().body(errorMap("整批通过失败：" + e.getMessage()));
        }
    }

    /** 整批驳回。 */
    @PostMapping("/annotations/drafts/batch/{batchId}/reject")
    public ResponseEntity<Map<String, Object>> rejectAnnotationDraftBatch(
            @PathVariable String batchId,
            @RequestBody(required = false) Map<String, Object> body,
            @RequestHeader(value = "X-User-Id", required = false) String userId) {
        try {
            String remark = body == null ? "" : Objects.toString(body.get("remark"), "");
            return ResponseEntity.ok(annotationDraftService.rejectBatch(batchId, remark, actorOf(userId)));
        } catch (Exception e) {
            return ResponseEntity.badRequest().body(errorMap("整批驳回失败：" + e.getMessage()));
        }
    }

    /** 丢弃整批草稿。 */
    @DeleteMapping("/annotations/drafts/batch/{batchId}")
    public ResponseEntity<Map<String, Object>> discardAnnotationDraftBatch(@PathVariable String batchId) {
        int removed = annotationDraftService.discardBatch(batchId);
        return ResponseEntity.ok(Map.of("success", true, "removed", removed,
                "message", "已丢弃 " + removed + " 条草稿"));
    }

    /** 审核人标识：优先取网关注入的用户 ID，缺省记为 admin。 */
    private String actorOf(String userId) {
        String actor = Objects.toString(userId, "").trim();
        return actor.isEmpty() ? "admin" : actor;
    }

    @PutMapping("/dataset/{datasetId}/fields/{fieldId}")
    public ResponseEntity<Map<String, Object>> updateFieldAnnotation(
            @PathVariable String datasetId,
            @PathVariable String fieldId,
            @RequestBody Map<String, Object> body) {
        Optional<FieldAnnotation> opt = fieldAnnotationRepo.findById(fieldId);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "标注不存在"));
        }
        FieldAnnotation fa = opt.get();
        if (body.containsKey("annotation")) fa.setAnnotation((String) body.get("annotation"));
        if (body.containsKey("businessMeaning")) fa.setBusinessMeaning((String) body.get("businessMeaning"));
        if (body.containsKey("dataCategory")) fa.setDataCategory((String) body.get("dataCategory"));
        if (body.containsKey("valueRange")) fa.setValueRange(Objects.toString(body.get("valueRange"), ""));
        if (body.containsKey("dataSample")) fa.setDataSample(Objects.toString(body.get("dataSample"), ""));
        if (body.containsKey("provenanceJson")) fa.setProvenanceJson(Objects.toString(body.get("provenanceJson"), ""));
        if (body.containsKey("semanticJson")) {
            String semantic = Objects.toString(body.get("semanticJson"), null);
            if (!semanticSchemaValidator.isAvailable()) {
                return ResponseEntity.badRequest().body(Map.of("success", false,
                        "message", "语义格式校验不可用（" + semanticSchemaValidator.getUnavailableReason()
                                + "），已拒绝保存"));
            }
            List<String> errors = semanticSchemaValidator.validateField(semantic);
            if (!errors.isEmpty()) {
                Map<String, Object> fail = new LinkedHashMap<>();
                fail.put("success", false);
                fail.put("message", "语义注解格式校验未通过，已拒绝保存");
                fail.put("errors", errors);
                return ResponseEntity.badRequest().body(fail);
            }
            fa.setSemanticJson(semantic);
        }

        // 结构一致性校验：以"更新该字段后的全表注解"为准（重复 role 等冲突必须整体判定）
        Optional<Dataset> optDs = datasetRepo.findById(datasetId);
        if (optDs.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "数据集不存在"));
        }
        Dataset ds = optDs.get();
        List<com.assessment.admin.service.AnnotationValidator.FieldSemantic> merged = new ArrayList<>();
        for (FieldAnnotation item : fieldAnnotationRepo.findByDatasetId(datasetId)) {
            String semanticJson = item.getId().equals(fieldId)
                    ? fa.getSemanticJson() : item.getSemanticJson();
            merged.add(new com.assessment.admin.service.AnnotationValidator.FieldSemantic(
                    item.getColumnName(), semanticJson));
        }
        com.assessment.admin.service.AnnotationValidator.Result check = annotationValidator.validate(
                ds.getTableName(), readStructureColumns(ds), ds.getSemanticJson(), merged, null);
        if (check.isRejected()) {
            return rejectByAnnotations(check);
        }
        fieldAnnotationRepo.save(fa);
        // 单字段更新同样触发数据集级语义自动补齐
        autoFillDatasetSemantic(ds, fieldAnnotationRepo.findByDatasetId(datasetId));

        List<String> warnings = new ArrayList<>();
        warnings.addAll(check.getWarnings());
        String invalidateError = ipPageCacheInvalidator.invalidate(
                ds.getDatabaseId(), Collections.singletonList(ds.getTableName()));
        if (invalidateError != null) {
            warnings.add(invalidateError);
        }
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("success", true);
        result.put("message", "标注已更新");
        result.put("warnings", warnings);
        return ResponseEntity.ok(result);
    }

    // ==================== 指标关联 ====================
    @PostMapping("/indicator/{indicatorId}/link-dataset")
    public ResponseEntity<Map<String, Object>> linkDataset(
            @PathVariable String indicatorId,
            @RequestBody Map<String, Object> body) {
        Optional<Indicator> opt = indicatorRepo.findById(indicatorId);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "指标不存在"));
        }
        Indicator ind = opt.get();
        String datasetId = (String) body.get("datasetId");
        String fieldMapping = body.get("fieldMapping") != null ? body.get("fieldMapping").toString() : null;
        String calculationMethod = (String) body.get("calculationMethod");

        ind.setDatasetId(datasetId);
        ind.setFieldMapping(fieldMapping);
        ind.setCalculationMethod(calculationMethod);
        indicatorRepo.save(ind);

        return ResponseEntity.ok(Map.of("success", true, "message", "关联已保存"));
    }

    @GetMapping("/indicator/{indicatorId}/linkage")
    public ResponseEntity<Map<String, Object>> getLinkage(@PathVariable String indicatorId) {
        Optional<Indicator> opt = indicatorRepo.findById(indicatorId);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "指标不存在"));
        }
        Indicator ind = opt.get();
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("datasetId", ind.getDatasetId());
        result.put("fieldMapping", ind.getFieldMapping());
        result.put("calculationMethod", ind.getCalculationMethod());

        if (ind.getDatasetId() != null) {
            List<FieldAnnotation> fields = fieldAnnotationRepo.findByDatasetId(ind.getDatasetId());
            result.put("linkedFields", fields);
            Optional<Dataset> ds = datasetRepo.findById(ind.getDatasetId());
            ds.ifPresent(d -> result.put("datasetName", d.getName()));
        }

        return ResponseEntity.ok(Map.of("success", true, "data", result));
    }

    // ==================== Indicator Spec ====================

    /** Save indicator spec with binding-status write-back. */
    @PostMapping("/indicator/{indicatorId}/spec")
    public ResponseEntity<Map<String, Object>> saveIndicatorSpec(
            @PathVariable String indicatorId,
            @RequestBody Map<String, Object> body) {
        Object spec = body.get("indicatorSpec");
        String specJson = spec == null ? null : String.valueOf(spec);
        Map<String, Object> result = indicatorSpecService.saveAndValidate(indicatorId, specJson);
        return Boolean.TRUE.equals(result.get("success"))
                ? ResponseEntity.ok(result)
                : ResponseEntity.badRequest().body(result);
    }

    /** Validate spec only, no persistence. */
    @PostMapping("/indicator/spec/validate")
    public ResponseEntity<Map<String, Object>> validateIndicatorSpec(
            @RequestBody Map<String, Object> body) {
        Object spec = body.get("indicatorSpec");
        String specJson = spec == null ? null : String.valueOf(spec);
        Map<String, Object> specMap;
        try {
            specMap = new com.fasterxml.jackson.databind.ObjectMapper()
                    .readValue(specJson, Map.class);
        } catch (Exception e) {
            return ResponseEntity.badRequest().body(Map.of(
                    "success", false, "message", "indicatorSpec is not valid JSON: " + e.getMessage()));
        }
        return ResponseEntity.ok(indicatorSpecService.validateSpec(specMap));
    }

    /** Dry-run: read-only probe of each source table referenced by the spec. */
    @PostMapping("/indicator/{indicatorId}/dry-run")
    public ResponseEntity<Map<String, Object>> dryRunIndicatorSpec(
            @PathVariable String indicatorId) {
        Map<String, Object> result = indicatorSpecService.dryRun(indicatorId);
        return Boolean.TRUE.equals(result.get("success"))
                ? ResponseEntity.ok(result)
                : ResponseEntity.badRequest().body(result);
    }

    // ==================== Semantic Catalog ====================

    /** Rebuild catalog from field annotations + manual synonyms. */
    @PostMapping("/catalog/rebuild")
    public ResponseEntity<Map<String, Object>> rebuildCatalog(
            @RequestBody(required = false) Map<String, Object> body) {
        String databaseId = body == null ? null : (String) body.get("databaseId");
        return ResponseEntity.ok(semanticCatalogService.rebuildCatalog(databaseId));
    }

    /** Concept -> candidate column search. */
    @GetMapping("/catalog/search")
    public ResponseEntity<Map<String, Object>> searchCatalog(
            @RequestParam("term") String term,
            @RequestParam(value = "databaseId", required = false) String databaseId,
            @RequestParam(value = "limit", defaultValue = "10") int limit) {
        List<Map<String, Object>> items = semanticCatalogService.searchConcept(term, databaseId, limit);
        return ResponseEntity.ok(Map.of("success", true, "term", term, "items", items));
    }

    /** Full catalog for a database (tables + columns + annotations + key mappings). */
    @GetMapping("/catalog/database")
    public ResponseEntity<Map<String, Object>> catalogForDatabase(
            @RequestParam(value = "databaseId", required = false) String databaseId) {
        return ResponseEntity.ok(semanticCatalogService.catalogForDatabase(databaseId));
    }

    /** Manual synonym upsert. */
    @PostMapping("/catalog/synonym")
    public ResponseEntity<Map<String, Object>> upsertSynonym(@RequestBody Map<String, Object> body) {
        Map<String, Object> result = semanticCatalogService.upsertSynonym(body);
        return Boolean.TRUE.equals(result.get("success"))
                ? ResponseEntity.ok(result)
                : ResponseEntity.badRequest().body(result);
    }

    /** 语义目录维护页：列出同义词条目（支持按数据源/关键字过滤）。 */
    @GetMapping("/catalog/synonyms")
    public ResponseEntity<Map<String, Object>> listSynonyms(
            @RequestParam(value = "databaseId", required = false) String databaseId,
            @RequestParam(value = "keyword", required = false) String keyword,
            @RequestParam(value = "limit", defaultValue = "200") int limit) {
        return ResponseEntity.ok(semanticCatalogService.listSynonyms(databaseId, keyword, limit));
    }

    /** 删除同义词条目。 */
    @DeleteMapping("/catalog/synonym/{id}")
    public ResponseEntity<Map<String, Object>> deleteSynonym(@PathVariable String id) {
        Map<String, Object> result = semanticCatalogService.deleteSynonym(id);
        return Boolean.TRUE.equals(result.get("success"))
                ? ResponseEntity.ok(result)
                : ResponseEntity.badRequest().body(result);
    }

    /** Update dataset key mappings (join keys). */
    @PostMapping("/dataset/{datasetId}/key-mappings")
    public ResponseEntity<Map<String, Object>> saveKeyMappings(
            @PathVariable String datasetId,
            @RequestBody Map<String, Object> body) {
        Optional<Dataset> opt = datasetRepo.findById(datasetId);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("success", false, "message", "dataset not found"));
        }
        Dataset ds = opt.get();
        Object km = body.get("keyMappings");
        ds.setKeyMappings(km == null ? null : String.valueOf(km));
        datasetRepo.save(ds);
        return ResponseEntity.ok(Map.of("success", true, "message", "key mappings saved"));
    }

    // ==================== LLM 学习数据导出 ====================
    @GetMapping("/export/for-llm")
    public ResponseEntity<Map<String, Object>> exportForLlm(
            @RequestParam(value = "databaseId", required = false) String databaseId) {
        // databaseId 非空时仅导出该数据源的数据集与指标；为空时导出全量（向后兼容）
        boolean filterByDb = databaseId != null && !databaseId.isEmpty();
        List<Dataset> datasets = filterByDb
                ? datasetRepo.findByDatabaseId(databaseId)
                : datasetRepo.findAll();
        // 该数据源下允许的数据集 ID 集合，用于指标过滤
        java.util.Set<String> allowedDatasetIds = new java.util.HashSet<>();
        for (Dataset ds : datasets) {
            allowedDatasetIds.add(ds.getId());
        }

        List<Map<String, Object>> schemas = new ArrayList<>();
        // 数据集所属数据源的数据库类型：Python 侧据此为每个数据集选择 SQL 方言，
        // 避免多数据源混合时全部回退到元数据库的 MySQL 方言。
        Map<String, String> databaseTypes = new java.util.HashMap<>();
        // 数据源画像：类型 + JDBC URL 模板（不含账号密码），供 ipage 在 databaseType
        // 为自定义驱动名时反推 SQL 方言，避免"识别不了就默认 MySQL"导致换库语法错误。
        Map<String, Map<String, Object>> databaseProfiles = new LinkedHashMap<>();
        for (DatabaseConfig cfg : dbConfigRepo.findAll()) {
            databaseTypes.put(cfg.getId(), Objects.toString(cfg.getType(), ""));
            Map<String, Object> profile = new LinkedHashMap<>();
            profile.put("type", Objects.toString(cfg.getType(), ""));
            Driver driver = findDriverByType(cfg.getType());
            profile.put("urlTemplate", driver == null
                    ? "" : Objects.toString(driver.getUrlTemplate(), ""));
            databaseProfiles.put(cfg.getId(), profile);
        }
        for (Dataset ds : datasets) {
            if (ds.getTableName() == null) continue;
            // 字段列表：人工注解优先，未标注时降级读物理表结构，保证"注册即可见"
            List<Map<String, Object>> fieldList = buildExportFields(ds);
            if (fieldList.isEmpty()) continue;

            Map<String, Object> schema = new LinkedHashMap<>();
            schema.put("datasetId", ds.getId());
            schema.put("datasetName", ds.getName());
            schema.put("tableName", ds.getTableName());
            schema.put("description", ds.getDescription());
            schema.put("databaseId", ds.getDatabaseId());
            schema.put("databaseType", databaseTypes.getOrDefault(
                    Objects.toString(ds.getDatabaseId(), ""), ""));
            // 数据集级领域语义（原样透传，解析错误由消费侧按实体大类兜底）
            schema.put("semanticJson", ds.getSemanticJson());
            // 注解校验状态（只读信息：生成期不做指纹比对，页面提示用）
            schema.put("annotationValidatedAt",
                    ds.getAnnotationValidatedAt() != null ? ds.getAnnotationValidatedAt().toString() : "");
            schema.put("annotationStructureFingerprint",
                    ds.getAnnotationStructureFingerprint() != null
                            ? ds.getAnnotationStructureFingerprint() : "");
            schema.put("fields", fieldList);
            schemas.add(schema);
        }

        List<Map<String, Object>> indicatorConfigs = new ArrayList<>();
        List<Indicator> indicators = indicatorRepo.findAll();
        for (Indicator ind : indicators) {
            // 按数据源过滤：指标的 datasetId 必须属于该数据源
            if (filterByDb) {
                String indDsId = ind.getDatasetId();
                if (indDsId == null || !allowedDatasetIds.contains(indDsId)) continue;
            }
            Map<String, Object> ic = new LinkedHashMap<>();
            ic.put("name", ind.getName());
            ic.put("category", ind.getCategory());
            ic.put("formula", ind.getFormula());
            ic.put("description", ind.getDescription());
            ic.put("weight", ind.getWeight());
            ic.put("calculationMethod", ind.getCalculationMethod());
            ic.put("fieldMapping", ind.getFieldMapping());

            if (ind.getDatasetId() != null) {
                Optional<Dataset> ds = datasetRepo.findById(ind.getDatasetId());
                ds.ifPresent(d -> ic.put("linkedDataset", d.getName()));
                List<FieldAnnotation> fields = fieldAnnotationRepo.findByDatasetId(ind.getDatasetId());
                ic.put("linkedFieldsCount", fields.size());
            }
            indicatorConfigs.add(ic);
        }

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("schemas", schemas);
        result.put("indicators", indicatorConfigs);
        // 语义注解格式规范随元数据下发：Python 侧据此复用同一份 schema 校验，避免两端各存一份漂移
        result.put("semanticSchema", semanticSchemaValidator.rawSchema());
        // 目标库方言：ipage 生成"时间桶聚合 SQL"时按方言选择日期截断函数
        // （mysql=DATE_FORMAT / postgresql=to_char / h2=FORMATDATETIME），避免跨库语法不兼容
        result.put("dbType", dbType);
        // 每个数据源的方言线索：ipage 优先用数据集级 databaseType，缺失时用这里的
        // type/urlTemplate 识别（PG/达梦/Oracle/SQL Server 等不再被误判为 MySQL）。
        result.put("databaseProfiles", databaseProfiles);
        result.put("exportTime", java.time.LocalDateTime.now().toString());

        return ResponseEntity.ok(Map.of("success", true, "data", result));
    }

    /**
     * 构建 LLM 元数据导出的字段列表（注解优先，物理结构降级）。
     *
     * 设计口径：
     * 1. 字段注解是管理员人工校准的语义层，存在时直接使用（不做列过滤，标注即授权可见）；
     * 2. 未标注的数据集降级读取物理表结构（列 COMMENT 兜底语义），保证"注册即可见"，
     *    避免因漏配注解导致 LLM 侧数据集元数据为空（历史缺陷：无注解即静默跳过）；
     * 3. 降级路径按 allowedColumns 白名单过滤、排除 sensitiveColumns（口径对齐
     *    SqlExecutionService.queryDataset 的取数投影），白名单未配置时导出全部列并排除敏感列；
     * 4. 注解与物理结构均不可得时返回空列表，由调用方跳过该数据集并留有告警日志；
     * 5. 字段级领域语义（semantic_json）随字段一并导出，消费侧优先使用；降级路径该列为空串。
     */
    private List<Map<String, Object>> buildExportFields(Dataset ds) {
        Map<String, String> translations = loadFieldTranslations(ds);
        // 1) 人工注解优先
        List<FieldAnnotation> annotated = fieldAnnotationRepo.findByDatasetId(ds.getId());
        if (!annotated.isEmpty()) {
            List<Map<String, Object>> fieldList = new ArrayList<>();
            for (FieldAnnotation f : annotated) {
                String translated = translations.getOrDefault(
                        Objects.toString(f.getColumnName(), "").toLowerCase(Locale.ROOT), "");
                Map<String, Object> fd = new LinkedHashMap<>();
                fd.put("column", f.getColumnName());
                fd.put("type", f.getColumnType());
                // 物理注释缺失时用 Excel 翻译补齐，便于 LLM 理解字段含义
                fd.put("comment", firstNonBlank(f.getColumnComment(), translated));
                fd.put("annotation", f.getAnnotation());
                fd.put("businessMeaning", firstNonBlank(f.getBusinessMeaning(), translated));
                fd.put("category", f.getDataCategory());
                fd.put("isPrimaryKey", f.getIsPrimaryKey());
                // 字段级领域语义（结构化，消费侧优先使用；空表示回退到 businessMeaning 解析）
                fd.put("semanticJson", f.getSemanticJson());
                fieldList.add(fd);
            }
            return fieldList;
        }

        // 2) 降级：读物理表结构
        if (ds.getDatabaseId() == null || ds.getDatabaseId().isBlank()) {
            logger.warn("导出 LLM 元数据：数据集 {}（{}）既无字段注解也未关联数据库，已跳过",
                    ds.getId(), ds.getTableName());
            return List.of();
        }
        Optional<DatabaseConfig> optDb = dbConfigRepo.findById(ds.getDatabaseId());
        if (optDb.isEmpty()) {
            logger.warn("导出 LLM 元数据：数据集 {}（{}）关联的数据库配置 {} 不存在，已跳过",
                    ds.getId(), ds.getTableName(), ds.getDatabaseId());
            return List.of();
        }
        ResponseEntity<Map<String, Object>> resp = readTableColumns(optDb.get(), ds.getTableName());
        Map<String, Object> body = resp.getBody();
        if (body == null || !Boolean.TRUE.equals(body.get("success"))) {
            logger.warn("导出 LLM 元数据：数据集 {}（{}）读取物理表结构失败: {}，已跳过",
                    ds.getId(), ds.getTableName(), body == null ? "无响应" : body.get("message"));
            return List.of();
        }

        // 白名单/敏感列过滤（大小写不敏感；白名单未配置时不设列级限制）
        Set<String> allowed = new HashSet<>();
        for (String item : splitCsv(ds.getAllowedColumns())) {
            allowed.add(item.toLowerCase(Locale.ROOT));
        }
        Set<String> sensitive = new HashSet<>();
        for (String item : splitCsv(ds.getSensitiveColumns())) {
            sensitive.add(item.toLowerCase(Locale.ROOT));
        }

        List<Map<String, Object>> columns = body.get("columns") instanceof List<?> raw
                ? raw.stream().filter(Objects::nonNull).map(item -> (Map<String, Object>) item).toList()
                : List.of();
        List<Map<String, Object>> fieldList = new ArrayList<>();
        for (Map<String, Object> c : columns) {
            String columnName = Objects.toString(c.get("columnName"), "");
            if (columnName.isEmpty()) continue;
            String lower = columnName.toLowerCase(Locale.ROOT);
            if (!allowed.isEmpty() && !allowed.contains(lower)) continue;
            if (sensitive.contains(lower)) continue;
            String comment = Objects.toString(c.get("comment"), "");
            // 物理列注释为空或与列名重复时，用 Excel 翻译兜底
            String translated = translations.getOrDefault(lower, "");
            String meaning = firstNonBlank(comment, translated);
            Map<String, Object> fd = new LinkedHashMap<>();
            fd.put("column", columnName);
            fd.put("type", Objects.toString(c.get("dataType"), ""));
            fd.put("comment", meaning);
            fd.put("annotation", "");
            fd.put("businessMeaning", meaning);
            fd.put("category", "");
            fd.put("isPrimaryKey", Boolean.TRUE.equals(c.get("isPrimaryKey")));
            fd.put("semanticJson", "");
            fieldList.add(fd);
        }
        if (fieldList.isEmpty()) {
            logger.warn("导出 LLM 元数据：数据集 {}（{}）按 allowedColumns/sensitiveColumns 过滤后无可见字段，已跳过",
                    ds.getId(), ds.getTableName());
            return List.of();
        }
        logger.info("导出 LLM 元数据：数据集 {}（{}）无字段注解，降级导出物理表结构 {} 个字段",
                ds.getId(), ds.getTableName(), fieldList.size());
        return fieldList;
    }

    /**
     * 读取 Excel 导入的字段翻译（列名小写 → 中文含义）。
     *
     * <p>只作为元数据导出的兜底层：人工注解与物理注释优先，翻译仅在两者缺失时补齐，
     * 避免覆盖人工确认过的语义。</p>
     */
    private Map<String, String> loadFieldTranslations(Dataset ds) {
        Map<String, String> map = new LinkedHashMap<>();
        if (ds.getDatabaseId() == null || ds.getDatabaseId().isBlank()
                || ds.getTableName() == null || ds.getTableName().isBlank()) {
            return map;
        }
        try {
            for (com.assessment.admin.model.TextTranslation item
                    : textTranslationRepo.findByDatabaseIdAndTableName(ds.getDatabaseId(), ds.getTableName())) {
                if (item.getColumnName() != null && !item.getColumnName().isBlank()
                        && item.getText() != null && !item.getText().isBlank()) {
                    map.put(item.getColumnName().toLowerCase(Locale.ROOT), item.getText());
                }
            }
        } catch (Exception e) {
            logger.warn("读取字段翻译失败 dataset={}: {}", ds.getId(), e.getMessage());
        }
        return map;
    }

    /** 返回第一个非空白字符串；都为空时返回空串。 */
    private String firstNonBlank(String first, String second) {
        if (first != null && !first.isBlank()) {
            return first;
        }
        return second == null ? "" : second;
    }

    /**
     * 归一化字段来源：只接受 manual / excel / ai / 空。
     *
     * <p>显式传入空串时保留“未标注”（来源为空的旧字段升级后仍显示未标注）；
     * 未传该字段的旧调用方沿用历史口径：有含义按 manual，无含义留空。</p>
     */
    private String normalizeMeaningSource(Object raw, String meaning, boolean provided) {
        String value = Objects.toString(raw, "").trim().toLowerCase(Locale.ROOT);
        if ("manual".equals(value) || "excel".equals(value) || "ai".equals(value)) {
            return value;
        }
        if (provided) {
            return "";
        }
        return meaning == null || meaning.isBlank() ? "" : "manual";
    }

    /** 兼容旧签名：调用方未显式传入来源时按历史口径推断。 */
    private String normalizeMeaningSource(Object raw, String meaning) {
        return normalizeMeaningSource(raw, meaning, false);
    }

    /**
     * 用字段角色自动补齐并同步数据集级语义（不覆盖仍有效的人工配置）。
     *
     * <p>补齐：`role=lng/lat` → geometry，`role=time` → eventTimeColumn，
     * `role=id`（或 name）→ trackGroupKey，`role=radius` → geometry.radiusColumn。
     * 同步：当已配置的派生列角色仍有效时保留（保护多坐标组人工指定的主坐标对）；
     * 当角色被改成其它身份（角色非空且不再匹配）时，按新角色重新推导或清空，
     * 避免旧配置继续优先生效导致“字段身份改了但页面不生效”。</p>
     *
     * <p>角色为空的历史数据视为未声明，不主动清除其人工配置。补齐结果先过语义
     * schema 校验，不合法则跳过，绝不写入半成品。</p>
     */
    private void autoFillDatasetSemantic(Dataset ds, List<FieldAnnotation> fields) {
        if (ds == null || fields == null || fields.isEmpty()) {
            return;
        }
        com.fasterxml.jackson.databind.ObjectMapper mapper = new com.fasterxml.jackson.databind.ObjectMapper();
        Map<String, String> roleColumn = new LinkedHashMap<>();
        Map<String, String> roleByColumn = new LinkedHashMap<>();
        List<String> lngCols = new ArrayList<>();
        List<String> latCols = new ArrayList<>();
        for (FieldAnnotation fa : fields) {
            String role = "";
            try {
                com.fasterxml.jackson.databind.JsonNode node = fa.getSemanticJson() == null
                        ? null : mapper.readTree(fa.getSemanticJson());
                role = node == null ? "" : node.path("role").asText("").trim();
            } catch (Exception ignored) {
                // 单个字段解析失败不影响其它字段
            }
            if (role.isEmpty() || fa.getColumnName() == null) {
                continue;
            }
            roleByColumn.put(fa.getColumnName().toLowerCase(Locale.ROOT), role);
            // lng/lat 允许多组：先全部收集，再按列名前缀配对取主坐标对
            if ("lng".equals(role)) {
                lngCols.add(fa.getColumnName());
                continue;
            }
            if ("lat".equals(role)) {
                latCols.add(fa.getColumnName());
                continue;
            }
            if (!roleColumn.containsKey(role)) {
                roleColumn.put(role, fa.getColumnName());
            }
        }
        String lng = null;
        String lat = null;
        if (!lngCols.isEmpty() && !latCols.isEmpty()) {
            com.assessment.admin.service.AnnotationValidator.CoordRolePairing pairing =
                    com.assessment.admin.service.AnnotationValidator.pairCoordinateRoles(lngCols, latCols);
            if (pairing.isComplete() && !pairing.getPairs().isEmpty()) {
                List<String[]> pairs = pairing.getPairs();
                com.assessment.admin.service.AnnotationValidator.orderCoordinatePairs(pairs);
                lng = pairs.get(0)[1];
                lat = pairs.get(0)[2];
            } else {
                logger.warn("字段角色 lng/lat 无法唯一配对，跳过自动补齐坐标 dataset={}（lng={}，lat={}）",
                        ds.getId(), String.join("、", lngCols), String.join("、", latCols));
            }
        } else if (lngCols.size() == 1 && latCols.isEmpty()) {
            lng = lngCols.get(0);
        } else if (latCols.size() == 1 && lngCols.isEmpty()) {
            lat = latCols.get(0);
        }
        String time = roleColumn.get("time");
        String group = roleColumn.containsKey("id") ? roleColumn.get("id") : roleColumn.get("name");
        String radius = roleColumn.get("radius");
        // 只要表里存在任意字段角色，就视为已进入“角色驱动”模式；此时派生键引用的列
        // 若角色为空或不再匹配，同样视为失效（支持用户把身份改成“其它/未设置”）。
        // 表内完全没有角色时保留历史人工配置，不误清老数据。
        boolean roleDriven = !roleByColumn.isEmpty();

        com.fasterxml.jackson.databind.node.ObjectNode root;
        try {
            String raw = ds.getSemanticJson();
            com.fasterxml.jackson.databind.JsonNode parsed =
                    (raw == null || raw.isBlank()) ? null : mapper.readTree(raw);
            root = parsed != null && parsed.isObject()
                    ? (com.fasterxml.jackson.databind.node.ObjectNode) parsed
                    : mapper.createObjectNode();
        } catch (Exception e) {
            root = mapper.createObjectNode();
        }

        boolean changed = false;

        // ── 坐标：保留仍有效的当前主坐标对；角色被改成其它身份时重新推导或清除 ──
        boolean hasGeometry = root.has("geometry") && root.get("geometry").isObject();
        if (hasGeometry) {
            com.fasterxml.jackson.databind.node.ObjectNode geometry =
                    (com.fasterxml.jackson.databind.node.ObjectNode) root.get("geometry");
            String curLng = geometry.path("lngColumn").asText("");
            String curLat = geometry.path("latColumn").asText("");
            String curLngRole = roleOfColumn(roleByColumn, curLng);
            String curLatRole = roleOfColumn(roleByColumn, curLat);
            boolean lngContradicts = !curLng.isEmpty() && roleDriven && !"lng".equals(curLngRole);
            boolean latContradicts = !curLat.isEmpty() && roleDriven && !"lat".equals(curLatRole);
            if (lngContradicts || latContradicts || curLng.isEmpty() || curLat.isEmpty()) {
                if (lng != null && lat != null) {
                    geometry.put("lngColumn", lng);
                    geometry.put("latColumn", lat);
                } else {
                    root.remove("geometry");
                }
                changed = true;
            } else {
                String curRadius = geometry.path("radiusColumn").asText("");
                String curRadiusRole = roleOfColumn(roleByColumn, curRadius);
                if (!curRadius.isEmpty() && roleDriven && !"radius".equals(curRadiusRole)) {
                    if (radius != null) {
                        geometry.put("radiusColumn", radius);
                    } else {
                        geometry.remove("radiusColumn");
                    }
                    changed = true;
                } else if (curRadius.isEmpty() && radius != null) {
                    geometry.put("radiusColumn", radius);
                    changed = true;
                }
            }
        } else if (lng != null && lat != null) {
            com.fasterxml.jackson.databind.node.ObjectNode geometry = root.putObject("geometry");
            geometry.put("lngColumn", lng);
            geometry.put("latColumn", lat);
            if (radius != null) {
                geometry.put("radiusColumn", radius);
            }
            changed = true;
        }

        // ── 事件时间列 ──
        String curTime = root.path("eventTimeColumn").asText("").trim();
        if (!curTime.isEmpty()) {
            String curTimeRole = roleOfColumn(roleByColumn, curTime);
            if (roleDriven && !"time".equals(curTimeRole)) {
                if (time != null) {
                    root.put("eventTimeColumn", time);
                } else {
                    root.remove("eventTimeColumn");
                }
                changed = true;
            }
        } else if (time != null) {
            root.put("eventTimeColumn", time);
            changed = true;
        }

        // ── 航迹拆分键 ──
        boolean hasGroup = root.has("trackGroupKey")
                && root.get("trackGroupKey").isArray()
                && !root.get("trackGroupKey").isEmpty();
        if (hasGroup) {
            String curGroup = root.get("trackGroupKey").get(0).asText("");
            String curGroupRole = roleOfColumn(roleByColumn, curGroup);
            boolean groupContradicts = roleDriven
                    && !"id".equals(curGroupRole) && !"name".equals(curGroupRole);
            if (groupContradicts) {
                if (group != null) {
                    com.fasterxml.jackson.databind.node.ArrayNode arr = root.putArray("trackGroupKey");
                    arr.add(group);
                } else {
                    root.remove("trackGroupKey");
                }
                changed = true;
            }
        } else if (group != null) {
            com.fasterxml.jackson.databind.node.ArrayNode arr = root.putArray("trackGroupKey");
            arr.add(group);
            changed = true;
        }

        if (!changed) {
            return;
        }

        String merged = root.toString();
        try {
            List<String> errors = semanticSchemaValidator.validateDataset(merged);
            if (!errors.isEmpty()) {
                logger.warn("自动补齐数据集语义未通过校验，已跳过 dataset={}: {}", ds.getId(), errors);
                return;
            }
        } catch (Exception e) {
            logger.warn("自动补齐数据集语义校验异常，已跳过 dataset={}: {}", ds.getId(), e.getMessage());
            return;
        }
        ds.setSemanticJson(merged);
        datasetRepo.save(ds);
        logger.info("已按字段角色同步数据集语义 dataset={}（坐标={}/{}，时间={}，分组={}）",
                ds.getId(), lng, lat, time, group);
    }

    /** 取字段角色（列名大小写不敏感；未声明或列不在表内返回空串）。 */
    private String roleOfColumn(Map<String, String> roleByColumn, String column) {
        if (column == null || column.isBlank()) {
            return "";
        }
        return roleByColumn.getOrDefault(column.trim().toLowerCase(Locale.ROOT), "");
    }

    /**
     * 为缺失含义或缺失角色的字段生成 AI 建议（只读，不落库）。
     *
     * <p>只针对"人工注解与 Excel 翻译都为空"或"已有含义但未选角色"的字段；已有值一律不覆盖。
     * 已有人工/Excel 含义会作为上下文传给模型，辅助其推断字段角色。
     * 前端异步调用，不阻塞注解弹窗打开。</p>
     */
    @PostMapping("/dataset/{datasetId}/meaning-suggest")
    public ResponseEntity<Map<String, Object>> suggestFieldMeanings(
            @PathVariable String datasetId,
            @RequestBody(required = false) Map<String, Object> body) {
        try {
            List<String> columns = new ArrayList<>();
            Object raw = body == null ? null : body.get("columns");
            if (raw instanceof List<?> list) {
                for (Object item : list) {
                    if (item != null && !String.valueOf(item).isBlank()) {
                        columns.add(String.valueOf(item));
                    }
                }
            }
            boolean force = body != null && Boolean.TRUE.equals(body.get("force"));
            return ResponseEntity.ok(annotationDraftService.suggestMeanings(datasetId, columns, force));
        } catch (IllegalStateException e) {
            return ResponseEntity.ok(Map.of("success", false, "message", e.getMessage()));
        } catch (Exception e) {
            return ResponseEntity.ok(Map.of("success", false, "message", "AI 补充失败: " + e.getMessage()));
        }
    }

    /**
     * 数据集级描述 + 语义注解 AI 建议（只读，不落库）。
     *
     * <p>注解弹窗首次打开时自动补全"数据集描述"和"数据集级语义注解"的缺失项；
     * 前端只填充空值，不覆盖人工已填内容。</p>
     */
    @PostMapping("/dataset/{datasetId}/dataset-suggest")
    public ResponseEntity<Map<String, Object>> suggestDataset(@PathVariable String datasetId) {
        try {
            return ResponseEntity.ok(annotationDraftService.suggestDataset(datasetId));
        } catch (IllegalStateException e) {
            return ResponseEntity.ok(Map.of("success", false, "message", e.getMessage()));
        } catch (Exception e) {
            return ResponseEntity.ok(Map.of("success", false, "message", "AI 建议失败: " + e.getMessage()));
        }
    }

    /**
     * 数据集注册闭环：未标注的数据集自动从物理表结构预生成字段注解初稿
     * （列名/类型/主键/可空/COMMENT），管理员后续在字段标注页校准业务含义。
     * 已有注解时不覆盖（保护人工标注）；读取失败仅告警，不阻塞注册流程。
     */
    private void prefillFieldAnnotations(Dataset ds) {
        if (ds.getTableName() == null || ds.getTableName().isBlank()
                || ds.getDatabaseId() == null || ds.getDatabaseId().isBlank()) {
            return;
        }
        if (!fieldAnnotationRepo.findByDatasetId(ds.getId()).isEmpty()) {
            return;
        }
        try {
            Optional<DatabaseConfig> optDb = dbConfigRepo.findById(ds.getDatabaseId());
            if (optDb.isEmpty()) {
                logger.warn("数据集 {} 预生成字段注解失败：数据库配置 {} 不存在", ds.getId(), ds.getDatabaseId());
                return;
            }
            ResponseEntity<Map<String, Object>> resp = readTableColumns(optDb.get(), ds.getTableName());
            Map<String, Object> body = resp.getBody();
            if (body == null || !Boolean.TRUE.equals(body.get("success"))) {
                logger.warn("数据集 {}（{}）预生成字段注解失败: {}",
                        ds.getId(), ds.getTableName(), body == null ? "无响应" : body.get("message"));
                return;
            }
            List<Map<String, Object>> columns = body.get("columns") instanceof List<?> raw
                    ? raw.stream().filter(Objects::nonNull).map(item -> (Map<String, Object>) item).toList()
                    : List.of();
            for (Map<String, Object> c : columns) {
                String columnName = Objects.toString(c.get("columnName"), "");
                if (columnName.isEmpty()) continue;
                FieldAnnotation fa = new FieldAnnotation();
                fa.setId("fa_" + UUID.randomUUID().toString().substring(0, 8));
                fa.setDatasetId(ds.getId());
                fa.setTableName(ds.getTableName());
                fa.setColumnName(columnName);
                fa.setColumnType(Objects.toString(c.get("dataType"), ""));
                fa.setIsPrimaryKey(Boolean.TRUE.equals(c.get("isPrimaryKey")));
                fa.setIsNullable(Boolean.TRUE.equals(c.get("isNullable")));
                String comment = Objects.toString(c.get("comment"), "");
                fa.setColumnComment(comment);
                fa.setBusinessMeaning(comment);
                // 结构化语义草稿：按列名猜"有明确消费者的角色"，只填空不覆盖（人工可改）
                fa.setSemanticJson(draftFieldSemantic(columnName));
                fieldAnnotationRepo.save(fa);
            }
            logger.info("数据集 {}（{}）已按物理表结构预生成 {} 个字段注解初稿，可在管理后台校准业务含义",
                    ds.getId(), ds.getTableName(), columns.size());
        } catch (Exception e) {
            // 预生成是增强步骤，失败不阻塞注册
            logger.warn("数据集 {}（{}）预生成字段注解异常: {}", ds.getId(), ds.getTableName(), e.getMessage());
        }
    }

    /**
     * 按列名猜测字段角色，产出 {@code semanticJson} 草稿（人工可改，仅填空不覆盖）。
     *
     * 口径与 ipage 运行期的列名启发式**完全一致**（同样的优先级、同样的档案日期排除词），
     * 目的是把"隐式命中"显式化为可编辑注解：猜中的列从此走结构化路径，猜不中仍由启发式兜底。
     * 只产出**有确定性消费者**的角色，不猜 {@code values}（值域必须人工确认，编造枚举有害）。
     *
     * @param columnName 物理列名
     * @return 形如 {@code {"role":"lng"}} 的 JSON；无法判定时返回 null
     */
    private String draftFieldSemantic(String columnName) {
        String low = Objects.toString(columnName, "").toLowerCase(Locale.ROOT);
        if (low.isEmpty()) {
            return null;
        }
        String role = null;
        // 坐标
        if (low.endsWith("_lng") || low.endsWith("_lon")
                || low.equals("lng") || low.equals("lon") || low.equals("longitude")) {
            role = "lng";
        } else if (low.endsWith("_lat") || low.equals("lat") || low.equals("latitude")) {
            role = "lat";
        } else if (low.contains("seq")) {
            role = "seq";
        } else if (isEventTimeColumn(low)) {
            role = "time";
        } else if (low.contains("radius")) {
            role = "radius";
        } else if (low.contains("hit_result") || low.contains("status") || low.contains("severity")) {
            role = "status";
        } else if (low.contains("altitude") || low.contains("alt_")) {
            role = "altitude";
        } else if (low.contains("speed")) {
            role = "speed";
        } else if (low.contains("heading")) {
            role = "heading";
        }
        return role == null ? null : "{\"role\":\"" + role + "\"}";
    }

    /**
     * 是否像"态势事件时间"列（与 ipage 的 {@code find_time_field} 口径一致）。
     *
     * 服役/成立/创建等档案日期列**必须排除**：它们若被当作事件时间，会把地图时间轴拉到数年前。
     */
    private boolean isEventTimeColumn(String lowColumn) {
        // 档案/管理类日期关键词（与 Python 侧 NON_EVENT_TIME_KEYS 对齐）
        for (String archive : List.of("commission", "found", "establish", "birth",
                "create", "update", "valid")) {
            if (lowColumn.contains(archive)) {
                return false;
            }
        }
        if (lowColumn.equals("time") || lowColumn.endsWith("_time")) {
            return true;
        }
        for (String candidate : List.of("record_time", "event_time", "recon_time",
                "destroyed_time", "occur_time", "detect_time", "strike_time", "damage_time")) {
            if (lowColumn.contains(candidate)) {
                return true;
            }
        }
        return lowColumn.contains("date");
    }

    // ==================== 地图服务配置管理 ====================

    /** 列出所有地图服务配置 */
    @GetMapping("/config/map/list")
    public ResponseEntity<Map<String, Object>> listMapConfigs() {
        List<MapServiceConfig> all = mapConfigRepo.findAll();
        List<Map<String, Object>> list = new ArrayList<>();
        for (MapServiceConfig mc : all) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", mc.getId());
            m.put("name", mc.getName());
            m.put("type", mc.getType());
            m.put("baseUrl", mc.getBaseUrl());
            m.put("isActive", mc.getIsActive());
            m.put("createTime", mc.getCreateTime() != null ? mc.getCreateTime().toString() : "");
            list.add(m);
        }
        return ResponseEntity.ok(Map.of("success", true, "configs", list, "total", list.size()));
    }

    /** 创建地图服务配置 */
    @PostMapping("/config/map")
    public ResponseEntity<Map<String, Object>> createMapConfig(@RequestBody Map<String, Object> body) {
        MapServiceConfig config = new MapServiceConfig();
        config.setId("map_" + UUID.randomUUID().toString().substring(0, 8));
        config.setName((String) body.getOrDefault("name", ""));
        config.setType((String) body.getOrDefault("type", "geowebcache"));
        config.setBaseUrl((String) body.getOrDefault("baseUrl", ""));
        config.setIsActive(false);
        mapConfigRepo.save(config);
        return ResponseEntity.ok(Map.of("success", true, "message", "地图服务配置已保存", "id", config.getId()));
    }

    /** 更新地图服务配置 */
    @PutMapping("/config/map/{id}")
    public ResponseEntity<Map<String, Object>> updateMapConfig(
            @PathVariable String id, @RequestBody Map<String, Object> body) {
        Optional<MapServiceConfig> opt = mapConfigRepo.findById(id);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("配置不存在"));
        }
        MapServiceConfig config = opt.get();
        if (body.containsKey("name")) config.setName((String) body.get("name"));
        if (body.containsKey("type")) config.setType((String) body.get("type"));
        if (body.containsKey("baseUrl")) config.setBaseUrl((String) body.get("baseUrl"));
        mapConfigRepo.save(config);
        return ResponseEntity.ok(Map.of("success", true, "message", "配置已更新"));
    }

    /** 删除地图服务配置 */
    @DeleteMapping("/config/map/{id}")
    public ResponseEntity<Map<String, Object>> deleteMapConfig(@PathVariable String id) {
        Optional<MapServiceConfig> opt = mapConfigRepo.findById(id);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("配置不存在"));
        }
        mapConfigRepo.delete(opt.get());
        return ResponseEntity.ok(Map.of("success", true, "message", "配置已删除"));
    }

    /** 激活某个地图服务配置（同时停用其他配置） */
    @PutMapping("/config/map/{id}/activate")
    public ResponseEntity<Map<String, Object>> activateMapConfig(@PathVariable String id) {
        Optional<MapServiceConfig> opt = mapConfigRepo.findById(id);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("配置不存在"));
        }
        MapServiceConfig config = opt.get();
        mapConfigRepo.findAll().forEach(c -> {
            c.setIsActive(false);
            mapConfigRepo.save(c);
        });
        config.setIsActive(true);
        mapConfigRepo.save(config);
        return ResponseEntity.ok(Map.of("success", true, "message", "已切换至: " + config.getName(), "activeId", id));
    }

    /** 获取当前活跃的地图服务配置（供前端 GeoMap 组件调用） */
    @GetMapping("/config/map/active")
    public ResponseEntity<Map<String, Object>> getActiveMapConfig() {
        MapServiceConfig active = mapConfigRepo.findAll().stream()
                .filter(c -> c.getIsActive() != null && c.getIsActive())
                .findFirst()
                .orElse(null);

        if (active == null) {
            return ResponseEntity.ok(Map.of("success", false, "message", "无活跃地图服务配置"));
        }

        Map<String, Object> data = new LinkedHashMap<>();
        data.put("id", active.getId());
        data.put("name", active.getName());
        data.put("type", active.getType());
        data.put("baseUrl", active.getBaseUrl());
        return ResponseEntity.ok(Map.of("success", true, "data", data));
    }

    /**
     * 探测地图服务连通性（仅针对绝对地址，由 admin-service 直接请求）。
     *
     * 同源前缀（如 /geowebcache、/amap-tiles）的真实链路是
     * 浏览器 → nginx/vite → 上游瓦片服务，admin-service 不在链路上，
     * 因此这类配置返回提示，由前端按真实链路探测。
     *
     * @param id 地图服务配置 ID
     * @return 成功标记、中文原因、实际请求地址、状态码、内容类型、字节数与耗时
     */
    @PostMapping("/config/map/{id}/probe")
    public ResponseEntity<Map<String, Object>> probeMapConfig(@PathVariable String id) {
        Optional<MapServiceConfig> opt = mapConfigRepo.findById(id);
        if (opt.isEmpty()) {
            return ResponseEntity.badRequest().body(errorMap("配置不存在"));
        }
        MapServiceConfig config = opt.get();
        String baseUrl = config.getBaseUrl() == null ? "" : config.getBaseUrl().trim();
        if (baseUrl.isEmpty()) {
            return ResponseEntity.ok(Map.of(
                "success", false,
                "code", "empty",
                "message", "地图服务地址为空：请填写同源前缀（如 /geowebcache）或绝对地址（如 http://10.0.0.8:9090/geowebcache）"
            ));
        }
        if (!baseUrl.startsWith("http://") && !baseUrl.startsWith("https://")) {
            return ResponseEntity.ok(Map.of(
                "success", false,
                "code", "same-origin",
                "message", "该配置是前端同源前缀（" + baseUrl + "），实际链路由浏览器经 nginx/vite 转发，请在配置列表点击「测试」由前端探测"
            ));
        }

        List<String> probeUrls = buildProbeTileUrls(config.getType(), baseUrl);
        // 与 Python 调用保持一致：显式 HTTP/1.1，避免 h2c 升级请求被网关丢弃
        java.net.http.HttpClient client = java.net.http.HttpClient.newBuilder()
                .version(java.net.http.HttpClient.Version.HTTP_1_1)
                .connectTimeout(java.time.Duration.ofSeconds(5))
                .build();

        String lastMessage = "未执行探测";
        String usedUrl = probeUrls.isEmpty() ? baseUrl : probeUrls.get(0);
        int statusCode = 0;
        String contentType = "";
        int bytes = 0;
        long elapsed = 0;

        for (String probeUrl : probeUrls) {
            usedUrl = probeUrl;
            long start = System.currentTimeMillis();
            try {
                java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder()
                        .uri(java.net.URI.create(probeUrl))
                        .header("Accept", "image/*")
                        .GET()
                        .timeout(java.time.Duration.ofSeconds(8))
                        .build();
                java.net.http.HttpResponse<byte[]> response = client.send(request,
                        java.net.http.HttpResponse.BodyHandlers.ofByteArray());
                elapsed = System.currentTimeMillis() - start;
                statusCode = response.statusCode();
                contentType = response.headers().firstValue("Content-Type").orElse("");
                byte[] bodyBytes = response.body();
                bytes = bodyBytes == null ? 0 : bodyBytes.length;
                String bodySnippet = snippet(bodyBytes);

                boolean isImage = contentType.toLowerCase(Locale.ROOT).startsWith("image/");
                if (statusCode >= 200 && statusCode < 300 && isImage && bytes > 0) {
                    return ResponseEntity.ok(Map.of(
                        "success", true,
                        "message", "瓦片检测通过：HTTP " + statusCode + "，" + contentType + "，"
                                + bytes + " 字节，" + elapsed + "ms",
                        "url", probeUrl,
                        "statusCode", statusCode,
                        "contentType", contentType,
                        "bytes", bytes,
                        "latency", elapsed + "ms"
                    ));
                }
                lastMessage = describeTileProbeFailure(statusCode, contentType, bytes, bodySnippet);
            } catch (Exception e) {
                elapsed = System.currentTimeMillis() - start;
                lastMessage = describeTileProbeFailure(e);
            }
        }

        return ResponseEntity.ok(Map.of(
            "success", false,
            "message", lastMessage,
            "url", usedUrl,
            "statusCode", statusCode,
            "contentType", contentType,
            "bytes", bytes,
            "latency", elapsed + "ms"
        ));
    }

    /**
     * 生成探测用的真实瓦片地址：选取中国区域、通常有数据的层级与行列。
     *
     * @param type    地图服务类型
     * @param baseUrl 绝对地址
     * @return 候选探测地址（依次尝试，任一命中即视为连通）
     */
    private List<String> buildProbeTileUrls(String type, String baseUrl) {
        String base = baseUrl.trim().replaceAll("/+$", "");
        List<String> urls = new ArrayList<>();
        if ("geowebcache".equalsIgnoreCase(type)) {
            // TMS 端点 y 轴自下而上，这里的 y 已按 2^z-1-y 翻转
            urls.add(base + "/service/tms/1.0.0/esri1@EPSG:3857_esri1@png/5/26/19.png");
            urls.add(base + "/service/tms/1.0.0/esri1@EPSG:3857_esri1@png/3/6/4.png");
        } else if ("amap".equalsIgnoreCase(type)) {
            urls.add(base + "/vec/3/6/3.png");
            urls.add(base + "/vec/4/13/6.png");
        } else if (base.contains("{z}") || base.contains("{x}")) {
            urls.add(base.replace("{-y}", "3").replace("{z}", "3").replace("{x}", "6").replace("{y}", "3"));
            urls.add(base.replace("{-y}", "6").replace("{z}", "4").replace("{x}", "13").replace("{y}", "6"));
        } else {
            urls.add(base + "/3/6/3.png");
            urls.add(base + "/4/13/6.png");
        }
        return urls;
    }

    /**
     * 把 HTTP 响应判定为可读的中文失败原因。
     *
     * @param statusCode  HTTP 状态码
     * @param contentType 响应内容类型
     * @param bytes       响应字节数
     * @param bodySnippet 上游响应正文摘要（用于说明具体原因）
     * @return 中文原因
     */
    private String describeTileProbeFailure(int statusCode, String contentType, int bytes, String bodySnippet) {
        String detail = bodySnippet == null || bodySnippet.isEmpty() ? "" : "（上游返回：" + bodySnippet + "）";
        if (statusCode == 400) {
            return "请求被上游拒绝（HTTP 400）：瓦片地址、图层名或网格集不正确" + detail;
        }
        if (statusCode == 401 || statusCode == 403) {
            return "上游拒绝访问（HTTP " + statusCode + "）：瓦片服务需要鉴权，或未放行当前来源 IP" + detail;
        }
        if (statusCode == 404) {
            return "上游可达但瓦片不存在（HTTP 404）：图层名或网格集不匹配，或该层级/行列无数据";
        }
        if (statusCode >= 500) {
            return "地图服务异常（HTTP " + statusCode + "）：瓦片服务未启动，或反向代理目标地址配置错误";
        }
        if (statusCode >= 300 && statusCode < 400) {
            return "地址发生重定向（HTTP " + statusCode + "）：请直接填写最终可访问的瓦片服务地址";
        }
        if (statusCode >= 200 && statusCode < 300) {
            if (!contentType.toLowerCase(Locale.ROOT).startsWith("image/")) {
                return "返回内容不是图片（" + (contentType.isEmpty() ? "无 Content-Type" : contentType)
                        + "）：代理指到了错误页或登录页" + detail;
            }
            if (bytes <= 0) {
                return "瓦片响应为空（0 字节）：瓦片服务异常，或该层级/行列没有数据";
            }
        }
        return "瓦片检测失败（HTTP " + statusCode + "）：响应不符合瓦片格式" + detail;
    }

    /**
     * 截取上游响应正文作为错误提示摘要：去掉 HTML 标签并压缩空白，避免提示不可读。
     *
     * @param body 响应字节
     * @return 摘要文本（最多 120 字）
     */
    private String snippet(byte[] body) {
        if (body == null || body.length == 0) {
            return "";
        }
        String text = new String(body, java.nio.charset.StandardCharsets.UTF_8)
                .replaceAll("<[^>]+>", " ")
                .replaceAll("\\s+", " ")
                .trim();
        return text.length() <= 120 ? text : text.substring(0, 120) + "...";
    }

    /**
     * 把网络异常转换成可读的中文失败原因。
     *
     * @param e 探测过程中抛出的异常
     * @return 中文原因
     */
    private String describeTileProbeFailure(Exception e) {
        if (e instanceof java.net.http.HttpConnectTimeoutException) {
            return "连接超时：目标主机端口不通，或被防火墙/安全组拦截";
        }
        if (e instanceof java.net.http.HttpTimeoutException) {
            return "读取超时：瓦片服务响应超过 8 秒，可能存在性能问题";
        }
        if (e instanceof java.net.ConnectException) {
            return "连接被拒绝：瓦片服务未启动、端口不正确，或被防火墙拦截";
        }
        if (e instanceof java.net.UnknownHostException) {
            return "域名无法解析：请检查主机名是否正确，或改用 IP 地址";
        }
        if (e instanceof java.net.NoRouteToHostException) {
            return "网络不可达：当前服务器到瓦片服务之间没有路由，请检查网段与防火墙";
        }
        if (e instanceof javax.net.ssl.SSLException) {
            return "HTTPS 握手失败：证书无效或自签名，或该地址实际不是 HTTPS 服务";
        }
        String detail = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
        String lower = detail.toLowerCase(Locale.ROOT);
        if (lower.contains("connection refused")) {
            return "连接被拒绝：瓦片服务未启动、端口不正确，或被防火墙拦截";
        }
        if (lower.contains("timed out") || lower.contains("timeout")) {
            return "连接超时：目标主机端口不通，或被防火墙/安全组拦截";
        }
        return "请求异常（" + e.getClass().getSimpleName() + "）：" + detail;
    }

    // ==================== 辅助方法 ====================
    private int getInt(Map<String, Object> map, String key, int defaultVal) {
        Object v = map.get(key);
        if (v == null) return defaultVal;
        if (v instanceof Integer) return (Integer) v;
        return Integer.parseInt(String.valueOf(v));
    }

    private String getVersionQuery(String driverName) {
        if (driverName == null) return "SELECT 1";
        switch (driverName) {
            case "MySQL": return "SELECT VERSION()";
            case "PostgreSQL": return "SELECT version()";
            case "Oracle": return "SELECT * FROM v$version WHERE ROWNUM = 1";
            case "达梦数据库V8": return "SELECT SVR_VERSION FROM V$INSTANCE";
            case "SQL Server": return "SELECT @@VERSION";
            default: return "SELECT 1";
        }
    }
}
