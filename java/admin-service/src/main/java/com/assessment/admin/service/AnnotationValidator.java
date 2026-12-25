package com.assessment.admin.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * 注解校验器：把"结构一致性"与"值域一致性"两类校验从页面生成期左移到保存期。
 *
 * 分层设计（见 {@code .trae/documents/ipage-注解校验左移方案.md}）：
 * 1. ① 格式校验由 {@link SemanticSchemaValidator} 负责（保存前调用，不合格拒绝保存）；
 * 2. ② **结构一致性**由本类负责：注解引用的列必须真实存在、几何列成对、同角色不重复、
 *    状态规范值必须在运行时段内 —— 不查业务库（表结构由调用方传入），不合格**拒绝保存**；
 * 3. ③ **值域一致性**由本类负责：只对配置了 {@code values} 的列做受限采样比对，
 *    结果**仅告警不阻断**（业务数据是活的，今天通过不代表明天仍通过）。
 *
 * 校验口径以"页面服务（Python）真正消费的键"为准：本类拒绝的注解，运行期一定会被静默忽略，
 * 因此拒绝保存比放任保存更安全。运行期只保留零成本兜底（注解列缺失回落 + 值域漂移告警）。
 */
@Service
public class AnnotationValidator {

    private static final Logger logger = LoggerFactory.getLogger(AnnotationValidator.class);

    /** 运行时状态规范键（与 ipage field_resolver.STATUS_KEYS、page-kit STATUS_STYLES 三方对齐）。 */
    public static final Set<String> STATUS_KEYS =
            Set.of("destroyed", "miss", "critical", "heavy", "light");

    /**
     * 必须唯一的字段角色：同一张表重复声明会让后者静默失效。
     *
     * <p>目前仅 {@code seq} 仍是行级定位槽位（一行一个点序号，重复会导致排序歧义）。</p>
     *
     * <p>time 与 radius 刻意不在其中：一张表有多个时间列（发布时间、结束时间、报告时间）
     * 或多个半径列（探测半径、打击半径）是正常建模，运行期按列顺序取第一个作为事件时间，
     * 半径则全部参与绘制。</p>
     *
     * <p>lng/lat 也不在其中：允许一张表声明多组成对坐标（如起点/终点），由
     * {@link #checkCoordinateRoles} 校验“数量相等且可按列名前缀唯一配对”，
     * 运行期按配对结果生成多坐标组（见 {@code field_resolver.role_coord_pairs}）。</p>
     */
    private static final List<String> STRICT_ROLES = List.of("seq");

    /**
     * 允许多列声明的实体属性角色：同类属性可归属不同实体（如攻击方高度 / 被攻击方高度）。
     *
     * <p>多列时必须能用限定键（显式 {@code qualifier} 或列名前缀推导）唯一区分，
     * 由 {@link #checkRoleConflicts} 校验，详见
     * {@code .trae/documents/数据集注解-多实例属性角色方案-2026.12.23.md}。</p>
     */
    private static final List<String> MULTI_ROLES = List.of(
            "altitude", "speed", "heading", "status");

    /** 字段角色 → 限定键推导词表（任意角色都可按实体前缀归属实体组，长词在前）。 */
    private static final Map<String, List<String>> ROLE_QUALIFIER_TOKENS = Map.ofEntries(
            Map.entry("altitude", List.of("altitude", "height", "alt", "高度", "海拔")),
            Map.entry("speed", List.of("velocity", "speed", "spd", "速度", "速率", "航速")),
            Map.entry("heading", List.of("heading", "course", "hdg", "航向", "朝向")),
            Map.entry("status", List.of("hit_result", "hitresult", "status", "state", "damage",
                    "状态", "结果", "受损", "毁伤")),
            Map.entry("id", List.of("identifier", "id", "编号", "编码", "代码", "标识")),
            Map.entry("name", List.of("callsign", "name", "呼号", "名称", "姓名")),
            Map.entry("faction", List.of("faction", "camp", "side", "阵营", "归属", "隶属")),
            Map.entry("radius", List.of("radius", "range", "半径", "范围")));

    /** 经纬度列名中的坐标词（与 Python 侧 dimension_graph.coord_role_key 保持一致）。 */
    private static final List<String> LNG_TOKENS =
            List.of("longitude", "lng", "lon", "经度", "东经");
    private static final List<String> LAT_TOKENS =
            List.of("latitude", "lat", "纬度", "北纬");
    /** 角色坐标组排序提示：起点语义在前、终点语义在后（与 Python order_coord_pairs 对齐）。 */
    private static final List<String> COORD_START_HINTS =
            List.of("origin", "start", "from", "src", "source", "begin", "起点", "始发", "出发", "源");
    private static final List<String> COORD_END_HINTS =
            List.of("dest", "destination", "end", "to", "target", "终点", "到达", "目的");

    /** 阵营规范值：命中这些值才吃语义色，其余由调色板稳定分配。 */
    private static final Set<String> FACTION_CANONICAL = Set.of("蓝方", "红方", "blue", "red");

    /** 单次保存最多采样的列数（对齐 DataHub 的 sample-values 上限思路）。 */
    private static final int MAX_SAMPLE_COLUMNS = 20;
    /** 单列采样最多保留的取值个数（高基数列自然截断）。 */
    private static final int MAX_SAMPLE_VALUES = 200;

    /** 安全标识符：与 ipage 侧一致，避免采样 SQL 拼接特殊字符。 */
    private static final Pattern SAFE_IDENT =
            Pattern.compile("^[A-Za-z_\\u4e00-\\u9fa5][A-Za-z0-9_$\\u4e00-\\u9fa5]*$");

    private final ObjectMapper mapper = new ObjectMapper();
    private final SqlExecutionService sqlExecutionService;

    @Value("${annotation.sample-check-enabled:true}")
    private boolean sampleCheckEnabled = true;

    /** 允许注入 null（单测场景）：为 null 时跳过值域采样，只做结构校验。 */
    @Autowired
    public AnnotationValidator(SqlExecutionService sqlExecutionService) {
        this.sqlExecutionService = sqlExecutionService;
    }

    // ──────────────────────────────────────────────────────────────────
    // 数据载体
    // ──────────────────────────────────────────────────────────────────

    /** 一条字段语义：列名 + semantic_json 原文。 */
    public static final class FieldSemantic {
        private final String column;
        private final String semanticJson;

        public FieldSemantic(String column, String semanticJson) {
            this.column = column == null ? "" : column.trim();
            this.semanticJson = semanticJson;
        }

        public String getColumn() { return column; }
        public String getSemanticJson() { return semanticJson; }
    }

    /** 校验结果：errors 非空表示拒绝保存；warnings 为可强制保存的提示。 */
    public static final class Result {
        private final List<String> errors = new ArrayList<>();
        private final List<String> warnings = new ArrayList<>();
        private boolean sampled;
        private boolean structureChecked;
        private String structureFingerprint = "";

        public List<String> getErrors() { return errors; }
        public List<String> getWarnings() { return warnings; }
        public boolean isSampled() { return sampled; }
        public boolean isStructureChecked() { return structureChecked; }
        public String getStructureFingerprint() { return structureFingerprint; }
        public boolean isRejected() { return !errors.isEmpty(); }
    }

    // ──────────────────────────────────────────────────────────────────
    // 主入口
    // ──────────────────────────────────────────────────────────────────

    /**
     * 校验一批注解（数据集级 + 字段级）。
     *
     * @param tableName        物理表名（用于结构指纹与采样 SQL）
     * @param tableColumns     物理表结构（来自 {@code readTableColumns}，每项含 columnName/dataType/comment）
     * @param datasetSemantic  数据集级 semantic_json（可为 null）
     * @param fields           字段级语义列表（保存场景为本次提交的全量；单字段更新场景为合并后的全量）
     * @param datasetId        数据集 ID；为空或为 null 时跳过值域采样
     * @return 校验结果（errors / warnings / 指纹）
     */
    public Result validate(String tableName, List<Map<String, Object>> tableColumns,
                           String datasetSemantic, List<FieldSemantic> fields,
                           String datasetId) {
        return validate(tableName, tableColumns, datasetSemantic, fields, datasetId, true);
    }

    /**
     * 校验重载：{@code checkCoordinatePairing=false} 仅用于“单字段草稿逐条审核”，
     * 此时成对字段可能只落库了一半，暂不判定坐标角色数量/配对，由最终整表状态校验兜底。
     */
    public Result validate(String tableName, List<Map<String, Object>> tableColumns,
                           String datasetSemantic, List<FieldSemantic> fields,
                           String datasetId, boolean checkCoordinatePairing) {
        Result result = new Result();
        List<FieldSemantic> items = fields == null ? List.of() : fields;
        Map<String, String> columnIndex = indexColumns(tableColumns);

        if (columnIndex.isEmpty()) {
            result.warnings.add("未能读取表结构，已跳过结构一致性校验（仅完成格式校验）");
        } else {
            result.structureChecked = true;
            result.structureFingerprint = fingerprint(tableName, tableColumns);
            checkFieldColumns(items, columnIndex, result);
            checkDatasetReferences(datasetSemantic, columnIndex, result);
            checkRoleConflicts(items, datasetSemantic, result);
            if (checkCoordinatePairing) {
                checkCoordinateRoles(items, result);
            }
            checkStatusValues(items, result);
            checkFieldValueMaps(items, result);
            checkDatasetConsistency(datasetSemantic, items, result);
        }

        if (datasetId != null && !datasetId.isBlank() && sampleCheckEnabled) {
            sampleValueDomains(datasetId, tableName, items, columnIndex, result);
        } else if (datasetId != null && !datasetId.isBlank()) {
            result.warnings.add("值域采样校验已关闭（annotation.sample-check-enabled=false）");
        }
        return result;
    }

    /** 结构指纹：表名 + 列名/类型/注释的摘要，用于"注解是否过期"判定。 */
    public String fingerprint(String tableName, List<Map<String, Object>> tableColumns) {
        StringBuilder sb = new StringBuilder(tableName == null ? "" : tableName.trim());
        if (tableColumns != null) {
            List<String> parts = new ArrayList<>();
            for (Map<String, Object> column : tableColumns) {
                parts.add(text(column.get("columnName")) + "|"
                        + text(column.get("dataType")) + "|"
                        + text(column.get("comment")));
            }
            parts.sort(String::compareTo);
            sb.append('|').append(String.join(";", parts));
        }
        return sha256(sb.toString());
    }

    // ──────────────────────────────────────────────────────────────────
    // ② 结构一致性规则
    // ──────────────────────────────────────────────────────────────────

    /** R1：字段注解的列必须存在于表结构中。 */
    private void checkFieldColumns(List<FieldSemantic> fields, Map<String, String> columnIndex,
                                  Result result) {
        for (FieldSemantic field : fields) {
            if (field.getColumn().isEmpty()) {
                result.errors.add("存在缺少列名的字段注解");
                continue;
            }
            if (!columnIndex.containsKey(key(field.getColumn()))) {
                result.errors.add("字段 " + field.getColumn() + "：该列在表结构中不存在，注解不会生效");
            }
        }
    }

    /** R2/R3/R4/R5：数据集级语义引用的列必须存在。 */
    private void checkDatasetReferences(String datasetSemantic, Map<String, String> columnIndex,
                                        Result result) {
        JsonNode node = parse(datasetSemantic);
        if (node == null) {
            if (datasetSemantic != null && !datasetSemantic.isBlank()) {
                result.warnings.add("数据集级语义不是合法 JSON，已跳过其结构校验");
            }
            return;
        }
        JsonNode geometry = node.get("geometry");
        if (geometry != null && geometry.isObject()) {
            requireColumn(geometry.get("lngColumn"), "geometry.lngColumn", columnIndex, result);
            requireColumn(geometry.get("latColumn"), "geometry.latColumn", columnIndex, result);
            requireColumn(geometry.get("radiusColumn"), "geometry.radiusColumn", columnIndex, result);
        }
        JsonNode groupKey = node.get("trackGroupKey");
        if (groupKey != null && groupKey.isArray()) {
            for (JsonNode item : groupKey) {
                requireColumn(item, "trackGroupKey", columnIndex, result);
            }
        }
        JsonNode coordPairs = node.get("coordPairs");
        if (coordPairs != null && coordPairs.isArray()) {
            for (JsonNode pair : coordPairs) {
                if (pair == null || !pair.isObject()) {
                    continue;
                }
                requireColumn(pair.get("lngColumn"), "coordPairs.lngColumn", columnIndex, result);
                requireColumn(pair.get("latColumn"), "coordPairs.latColumn", columnIndex, result);
            }
        }
        JsonNode pathSpec = node.get("pathSpec");
        if (pathSpec != null && pathSpec.isObject()) {
            requireColumn(pathSpec.get("column"), "pathSpec.column", columnIndex, result);
        }
        requireColumn(node.get("eventTimeColumn"), "eventTimeColumn", columnIndex, result);
    }

    private void requireColumn(JsonNode value, String label, Map<String, String> columnIndex,
                              Result result) {
        if (value == null || value.isNull()) {
            return;
        }
        String column = value.asText("");
        if (column.isBlank()) {
            return;
        }
        if (!columnIndex.containsKey(key(column))) {
            result.errors.add(label + " 引用的列 " + column + " 在表结构中不存在");
        }
    }

    /**
     * R6 / R6.2：角色唯一性校验。
     *
     * <p>R6：行级唯一角色（{@code seq}）只能声明一次，重复直接拒绝。</p>
     * <p>R6.2：态势属性角色（altitude/speed/heading/status）允许重复，
     * 但多列时每个字段必须能得到非空且两两不同的限定键（显式 qualifier 优先，
     * 其次列名前缀推导）；无法区分则拒绝保存。</p>
     * <p>R6.3：其它角色（id/name/faction/radius/dimension/measure/time 等）同样可用 qualifier
     * 区分实体归属；为兼容存量注解，默认不强制填 qualifier，但两个字段声明了相同的
     * 非空限定键时拒绝保存（避免归属冲突）。</p>
     */
    private void checkRoleConflicts(List<FieldSemantic> fields, String datasetSemantic,
                                    Result result) {
        Map<String, List<String>> strictByRole = new LinkedHashMap<>();
        Map<String, List<FieldSemantic>> multiByRole = new LinkedHashMap<>();
        Map<String, List<FieldSemantic>> otherByRole = new LinkedHashMap<>();
        for (FieldSemantic field : fields) {
            JsonNode node = parse(field.getSemanticJson());
            if (node == null) {
                continue;
            }
            String role = node.path("role").asText("");
            if (role.isBlank()) {
                continue;
            }
            if (STRICT_ROLES.contains(role)) {
                strictByRole.computeIfAbsent(role, k -> new ArrayList<>()).add(field.getColumn());
            } else if (MULTI_ROLES.contains(role)) {
                multiByRole.computeIfAbsent(role, k -> new ArrayList<>()).add(field);
            } else if (!"lng".equals(role) && !"lat".equals(role)) {
                otherByRole.computeIfAbsent(role, k -> new ArrayList<>()).add(field);
            }
        }
        for (Map.Entry<String, List<String>> entry : strictByRole.entrySet()) {
            if (entry.getValue().size() > 1) {
                result.errors.add("角色 " + entry.getKey() + " 被多个字段声明（"
                        + String.join("、", entry.getValue())
                        + "），运行期只会取第一个，请只保留一个");
            }
        }
        Set<String> coordGroups = coordinateGroupNames(fields, datasetSemantic);
        for (Map.Entry<String, List<FieldSemantic>> entry : multiByRole.entrySet()) {
            List<FieldSemantic> list = entry.getValue();
            if (list.size() <= 1) {
                continue;
            }
            String role = entry.getKey();
            List<String> columns = new ArrayList<>();
            Map<String, List<String>> byQualifier = new LinkedHashMap<>();
            boolean missingQualifier = false;
            for (FieldSemantic field : list) {
                columns.add(field.getColumn());
                JsonNode node = parse(field.getSemanticJson());
                String explicit = normalizeQualifier(
                        node == null ? "" : node.path("qualifier").asText(""));
                String key = explicit.isEmpty() ? deriveQualifier(role, field.getColumn()) : explicit;
                if (key == null || key.isEmpty()) {
                    missingQualifier = true;
                } else if (!missingQualifier) {
                    byQualifier.computeIfAbsent(key, k -> new ArrayList<>()).add(field.getColumn());
                }
            }
            if (missingQualifier) {
                result.errors.add("角色 " + role + " 被多个字段声明（" + String.join("、", columns)
                        + "），无法区分各自归属；请使用带实体前缀的列名（如 KILLER_ALT/VICTIM_ALT），"
                        + "或在字段语义中填写 qualifier 区分键");
                continue;
            }
            for (Map.Entry<String, List<String>> item : byQualifier.entrySet()) {
                if (item.getValue().size() > 1) {
                    result.errors.add("角色 " + role + " 的区分键 " + item.getKey()
                            + " 被多个字段声明（" + String.join("、", item.getValue())
                            + "），请确保每个字段的区分键唯一");
                }
            }
            boolean matched = byQualifier.keySet().stream().anyMatch(coordGroups::contains);
            if (!matched) {
                result.warnings.add("角色 " + role + " 的多个字段（" + String.join("、", columns)
                        + "）均未匹配到坐标组" + (coordGroups.isEmpty() ? ""
                        : "（" + String.join("、", new TreeSet<>(coordGroups)) + "）")
                        + "，运行期主值取第一个，其余保留在属性中");
            }
        }
        // R6.3：其它角色允许多列（兼容存量），但非空限定键（显式或前缀推导）不可冲突
        for (Map.Entry<String, List<FieldSemantic>> entry : otherByRole.entrySet()) {
            List<FieldSemantic> list = entry.getValue();
            if (list.size() <= 1) {
                continue;
            }
            String role = entry.getKey();
            Map<String, List<String>> byQualifier = new LinkedHashMap<>();
            for (FieldSemantic field : list) {
                JsonNode node = parse(field.getSemanticJson());
                String explicit = normalizeQualifier(
                        node == null ? "" : node.path("qualifier").asText(""));
                String key = explicit.isEmpty() ? deriveQualifier(role, field.getColumn()) : explicit;
                if (key != null && !key.isEmpty()) {
                    byQualifier.computeIfAbsent(key, k -> new ArrayList<>()).add(field.getColumn());
                }
            }
            for (Map.Entry<String, List<String>> item : byQualifier.entrySet()) {
                if (item.getValue().size() > 1) {
                    result.errors.add("角色 " + role + " 的区分键 " + item.getKey()
                            + " 被多个字段声明（" + String.join("、", item.getValue())
                            + "），请确保每个字段的区分键唯一");
                }
            }
        }
    }

    /** 归一化限定键：小写并去掉分隔符，保证与 Python 侧比较口径一致。 */
    public static String normalizeQualifier(String value) {
        if (value == null) {
            return "";
        }
        return value.trim().toLowerCase(Locale.ROOT).replaceAll("[\\s_\\-]+", "");
    }

    /** 从列名去掉角色词后推导限定键；无法识别角色词时返回 null。 */
    public static String deriveQualifier(String role, String column) {
        List<String> tokens = ROLE_QUALIFIER_TOKENS.get(role == null ? "" : role.trim());
        String low = column == null ? "" : column.trim().toLowerCase(Locale.ROOT);
        if (tokens == null || low.isEmpty()) {
            return null;
        }
        String key = null;
        for (String token : tokens) {
            int idx = low.indexOf(token);
            if (idx >= 0) {
                key = low.substring(0, idx) + low.substring(idx + token.length());
                break;
            }
        }
        if (key == null) {
            return null;
        }
        return key.replaceAll("[\\s_\\-]+", "");
    }

    /** 收集坐标组名（字段角色配对组名 + geometry + coordPairs），用于软告警比对。 */
    private Set<String> coordinateGroupNames(List<FieldSemantic> fields, String datasetSemantic) {
        Set<String> names = new LinkedHashSet<>();
        List<String> lngCols = new ArrayList<>();
        List<String> latCols = new ArrayList<>();
        for (FieldSemantic field : fields) {
            JsonNode node = parse(field.getSemanticJson());
            if (node == null) {
                continue;
            }
            String role = node.path("role").asText("");
            if ("lng".equals(role)) {
                lngCols.add(field.getColumn());
            } else if ("lat".equals(role)) {
                latCols.add(field.getColumn());
            }
        }
        if (!lngCols.isEmpty() && lngCols.size() == latCols.size()) {
            for (String[] pair : pairCoordinateRoles(lngCols, latCols).getPairs()) {
                if (pair[0] != null && !pair[0].isEmpty()) {
                    names.add(pair[0]);
                }
            }
        }
        JsonNode ds = parse(datasetSemantic);
        if (ds != null) {
            JsonNode geometry = ds.get("geometry");
            if (geometry != null && geometry.isObject()) {
                String key = coordRoleKey(geometry.path("lngColumn").asText(""), false);
                if (key != null && !key.isEmpty()) {
                    names.add(key);
                }
            }
            JsonNode coordPairs = ds.get("coordPairs");
            if (coordPairs != null && coordPairs.isArray()) {
                for (JsonNode pair : coordPairs) {
                    if (pair == null || !pair.isObject()) {
                        continue;
                    }
                    String name = normalizeQualifier(pair.path("name").asText(""));
                    if (!name.isEmpty()) {
                        names.add(name);
                    }
                    String key = coordRoleKey(pair.path("lngColumn").asText(""), false);
                    if (key != null && !key.isEmpty()) {
                        names.add(key);
                    }
                }
            }
        }
        return names;
    }

    /** 角色坐标配对结果：pairs 每项为 {组名, lng列, lat列}；unmatched 为无法配对的列。 */
    public static final class CoordRolePairing {
        private final List<String[]> pairs = new ArrayList<>();
        private final List<String> unmatchedLng = new ArrayList<>();
        private final List<String> unmatchedLat = new ArrayList<>();

        public List<String[]> getPairs() { return pairs; }
        public List<String> getUnmatchedLng() { return unmatchedLng; }
        public List<String> getUnmatchedLat() { return unmatchedLat; }
        public boolean isComplete() { return unmatchedLng.isEmpty() && unmatchedLat.isEmpty(); }
    }

    /**
     * 把列名归一成坐标组前缀键（去掉经纬度词与分隔符）；无法识别返回 null。
     *
     * <p>与 Python 侧 {@code dimension_graph.coord_role_key} 同一口径：
     * {@code origin_lng/origin_lat → origin}、{@code 起点经度/起点纬度 → 起点}、
     * {@code start_x/start_y → start}。</p>
     */
    public static String coordRoleKey(String column, boolean lat) {
        String low = column == null ? "" : column.trim().toLowerCase(Locale.ROOT);
        if (low.isEmpty()) {
            return null;
        }
        String key = null;
        for (String token : lat ? LAT_TOKENS : LNG_TOKENS) {
            int idx = low.indexOf(token);
            if (idx >= 0) {
                key = low.substring(0, idx) + low.substring(idx + token.length());
                break;
            }
        }
        if (key == null) {
            String suffix = lat ? "_y" : "_x";
            if (low.endsWith(suffix)) {
                key = low.substring(0, low.length() - suffix.length());
            }
        }
        if (key == null) {
            return null;
        }
        return key.replaceAll("[\\s_\\-]+", "");
    }

    /**
     * 按列名前缀把 role=lng / role=lat 配成坐标组（与 Python 侧同一算法）。
     *
     * <p>规则：前缀键下唯一一对优先；剩余若只有一对则直接配对；
     * 其余剩余项交给调用方处理（保存期拒绝、运行期告警忽略）。</p>
     */
    public static CoordRolePairing pairCoordinateRoles(List<String> lngColumns,
                                                       List<String> latColumns) {
        List<String> lngList = cleanColumns(lngColumns);
        List<String> latList = cleanColumns(latColumns);
        Map<String, List<String>> latByKey = new LinkedHashMap<>();
        for (String column : latList) {
            String key = coordRoleKey(column, true);
            if (key != null) {
                latByKey.computeIfAbsent(key, k -> new ArrayList<>()).add(column);
            }
        }
        Map<String, Integer> lngKeyCounts = new LinkedHashMap<>();
        for (String column : lngList) {
            String key = coordRoleKey(column, false);
            if (key != null) {
                lngKeyCounts.merge(key, 1, Integer::sum);
            }
        }
        CoordRolePairing pairing = new CoordRolePairing();
        List<String> usedLat = new ArrayList<>();
        List<String> remainingLng = new ArrayList<>();
        List<String> remainingKeys = new ArrayList<>();
        for (String column : lngList) {
            String key = coordRoleKey(column, false);
            List<String> candidates = new ArrayList<>();
            if (key != null) {
                for (String latCol : latByKey.getOrDefault(key, List.of())) {
                    if (!usedLat.contains(latCol)) {
                        candidates.add(latCol);
                    }
                }
            }
            if (key != null && Integer.valueOf(1).equals(lngKeyCounts.get(key))
                    && candidates.size() == 1) {
                usedLat.add(candidates.get(0));
                pairing.pairs.add(new String[]{key, column, candidates.get(0)});
            } else {
                remainingLng.add(column);
                remainingKeys.add(key);
            }
        }
        List<String> remainingLat = new ArrayList<>();
        for (String column : latList) {
            if (!usedLat.contains(column)) {
                remainingLat.add(column);
            }
        }
        if (remainingLng.size() == 1 && remainingLat.size() == 1) {
            String key = remainingKeys.get(0);
            pairing.pairs.add(new String[]{key == null ? "" : key,
                    remainingLng.get(0), remainingLat.get(0)});
            remainingLng = new ArrayList<>();
            remainingLat = new ArrayList<>();
        }
        pairing.unmatchedLng.addAll(remainingLng);
        pairing.unmatchedLat.addAll(remainingLat);
        return pairing;
    }

    /** 按“起点语义在前、终点语义在后、其余按组名”排序角色坐标组（与 Python 对齐）。 */
    public static void orderCoordinatePairs(List<String[]> pairs) {
        pairs.sort((a, b) -> {
            String nameA = a[0] == null ? "" : a[0];
            String nameB = b[0] == null ? "" : b[0];
            int hintA = hintRank(nameA);
            int hintB = hintRank(nameB);
            if (hintA != hintB) {
                return Integer.compare(hintA, hintB);
            }
            return nameA.compareTo(nameB);
        });
    }

    private static int hintRank(String name) {
        for (int i = 0; i < COORD_START_HINTS.size(); i++) {
            if (name.contains(COORD_START_HINTS.get(i))) {
                return i;
            }
        }
        for (int i = 0; i < COORD_END_HINTS.size(); i++) {
            if (name.contains(COORD_END_HINTS.get(i))) {
                return 100 + i;
            }
        }
        return 1000;
    }

    private static List<String> cleanColumns(List<String> columns) {
        List<String> out = new ArrayList<>();
        if (columns == null) {
            return out;
        }
        for (String column : columns) {
            if (column != null && !column.trim().isEmpty()) {
                out.add(column.trim());
            }
        }
        return out;
    }

    /**
     * R6.1：lng/lat 允许多组，但必须成对且能唯一配对。
     *
     * <p>单个 lng/lat 的历史用法不受影响；声明多组时数量必须相等、按列名前缀可配对，
     * 否则运行期会静默丢列，因此拒绝保存并给出明确修正提示。</p>
     */
    private void checkCoordinateRoles(List<FieldSemantic> fields, Result result) {
        List<String> lngCols = new ArrayList<>();
        List<String> latCols = new ArrayList<>();
        for (FieldSemantic field : fields) {
            JsonNode node = parse(field.getSemanticJson());
            if (node == null) {
                continue;
            }
            String role = node.path("role").asText("");
            if ("lng".equals(role)) {
                lngCols.add(field.getColumn());
            } else if ("lat".equals(role)) {
                latCols.add(field.getColumn());
            }
        }
        if (lngCols.size() <= 1 && latCols.size() <= 1) {
            return;
        }
        if (lngCols.size() != latCols.size()) {
            result.errors.add("坐标角色不成对：role=lng 有 " + lngCols.size() + " 个（"
                    + String.join("、", lngCols) + "），role=lat 有 " + latCols.size() + " 个（"
                    + String.join("、", latCols)
                    + "），数量不一致无法两两配对，未配对的列运行期不会被使用，请补齐或删减");
            return;
        }
        CoordRolePairing pairing = pairCoordinateRoles(lngCols, latCols);
        if (!pairing.isComplete()) {
            result.errors.add("坐标角色无法按列名前缀配对（未配对 lng："
                    + (pairing.getUnmatchedLng().isEmpty()
                        ? "无" : String.join("、", pairing.getUnmatchedLng()))
                    + "；lat："
                    + (pairing.getUnmatchedLat().isEmpty()
                        ? "无" : String.join("、", pairing.getUnmatchedLat()))
                    + "），请使用相同前缀命名（如 origin_lng/origin_lat、dest_lng/dest_lat）");
            return;
        }
        for (String[] pair : pairing.getPairs()) {
            String lngKey = coordRoleKey(pair[1], false);
            String latKey = coordRoleKey(pair[2], true);
            if (lngKey != null && latKey != null
                    && !lngKey.isEmpty() && !latKey.isEmpty() && !lngKey.equals(latKey)) {
                result.warnings.add("坐标列 " + pair[1] + " 与 " + pair[2]
                        + " 的列名前缀不一致，已按剩余唯一一对配对，请确认经纬度是否成对");
            }
        }
    }

    /** R7：status 角色的 values 规范值必须落在运行时段内。 */
    private void checkStatusValues(List<FieldSemantic> fields, Result result) {
        for (FieldSemantic field : fields) {
            JsonNode node = parse(field.getSemanticJson());
            if (node == null || !"status".equals(node.path("role").asText(""))) {
                continue;
            }
            for (String canonical : valueMap(node.get("values")).values()) {
                if (!STATUS_KEYS.contains(canonical)) {
                    result.errors.add("字段 " + field.getColumn() + "：状态规范值 " + canonical
                            + " 不在运行时段内（可选 " + String.join("/", new TreeSet<>(STATUS_KEYS))
                            + "），该映射不会生效");
                }
            }
        }
    }

    /** W2/W3：值映射自检（key==value、阵营规范值过多）。 */
    private void checkFieldValueMaps(List<FieldSemantic> fields, Result result) {
        for (FieldSemantic field : fields) {
            JsonNode node = parse(field.getSemanticJson());
            if (node == null) {
                continue;
            }
            Map<String, String> values = valueMap(node.get("values"));
            for (Map.Entry<String, String> entry : values.entrySet()) {
                if (entry.getKey().equals(entry.getValue())) {
                    result.warnings.add("字段 " + field.getColumn() + "：值映射 " + entry.getKey()
                            + " → " + entry.getValue() + " 与原始值相同，该映射无实际作用");
                }
            }
            if (isFactionLike(field.getColumn(), values)) {
                Set<String> canonical = new LinkedHashSet<>(values.values());
                boolean semanticColored = canonical.stream().anyMatch(FACTION_CANONICAL::contains);
                if (!semanticColored && canonical.size() > 8) {
                    result.warnings.add("字段 " + field.getColumn() + "：阵营规范值有 "
                            + canonical.size() + " 个且都不在 蓝方/红方/blue/red 内，"
                            + "超出语义色范围，颜色将由调色板分配");
                }
            }
        }
    }

    /** W1/W4/W5：数据集级语义与字段注解的口径一致性。 */
    private void checkDatasetConsistency(String datasetSemantic, List<FieldSemantic> fields,
                                         Result result) {
        JsonNode node = parse(datasetSemantic);
        boolean hasDatasetSemantic = node != null && node.size() > 0;
        boolean hasFieldSemantic = false;
        for (FieldSemantic field : fields) {
            JsonNode fieldNode = parse(field.getSemanticJson());
            if (fieldNode != null && fieldNode.size() > 0) {
                hasFieldSemantic = true;
                break;
            }
        }
        if (!hasDatasetSemantic && !hasFieldSemantic) {
            result.warnings.add("该数据集未配置任何语义注解，将回退列名启发式；"
                    + "字段命名不符合约定时地图/航迹可能降级");
            return;
        }
        if (!hasDatasetSemantic) {
            return;
        }
        // W1：声明了 geometry 但没有任何字段声明 lng/lat 角色
        if (node.has("geometry") && node.get("geometry").isObject()) {
            boolean rolePair = fields.stream().anyMatch(field -> {
                JsonNode fieldNode = parse(field.getSemanticJson());
                if (fieldNode == null) {
                    return false;
                }
                String role = fieldNode.path("role").asText("");
                return "lng".equals(role) || "lat".equals(role);
            });
            if (!rolePair) {
                result.warnings.add("数据集级声明了 geometry，但没有任何字段标注 role=lng/lat，"
                        + "两处口径不一致（运行期以 geometry 为准）");
            }
        }
        // W5：符号与实体大类语义一致性（符号适用范围来自 semantic-schema.json 的 symbolMeta，
        // 不再在代码里维护"地面符号清单"；通用形状 entityKinds 为空表示不限制）
        String entityKind = node.path("entityKind").asText("");
        String symbolDefault = node.path("symbolDefault").asText("");
        if (!entityKind.isEmpty() && !symbolDefault.isEmpty()) {
            Set<String> allowedKinds = SymbolCatalog.entityKindsOf(symbolDefault);
            if (!allowedKinds.isEmpty() && !allowedKinds.contains(entityKind)) {
                result.warnings.add("entityKind=" + entityKind + " 与 symbolDefault=" + symbolDefault
                        + " 语义不匹配，该符号适用于 " + String.join("/", allowedKinds));
            }
        }
    }

    // ──────────────────────────────────────────────────────────────────
    // ③ 值域采样（受限、仅告警、库不可达则跳过）
    // ──────────────────────────────────────────────────────────────────

    private void sampleValueDomains(String datasetId, String tableName, List<FieldSemantic> fields,
                                    Map<String, String> columnIndex, Result result) {
        if (sqlExecutionService == null) {
            return;
        }
        if (tableName == null || !SAFE_IDENT.matcher(tableName.trim()).matches()) {
            result.warnings.add("表名缺失或包含特殊字符，已跳过值域采样校验");
            return;
        }
        String table = tableName.trim();
        int sampledColumns = 0;
        boolean skippedForLimit = false;
        for (FieldSemantic field : fields) {
            JsonNode fieldNode = parse(field.getSemanticJson());
            Map<String, String> values = valueMap(fieldNode == null ? null : fieldNode.get("values"));
            if (values.isEmpty()) {
                continue;
            }
            if (!columnIndex.containsKey(key(field.getColumn()))) {
                continue;   // 列不存在已由 R1 拒绝，无需采样
            }
            if (sampledColumns >= MAX_SAMPLE_COLUMNS) {
                skippedForLimit = true;
                continue;
            }
            if (!SAFE_IDENT.matcher(field.getColumn()).matches()) {
                result.warnings.add("字段 " + field.getColumn()
                        + "：列名包含特殊字符，已跳过该列的值域采样校验");
                continue;
            }
            sampledColumns++;
            sampleOneColumn(datasetId, table, field.getColumn(), values.keySet(), result);
        }
        if (skippedForLimit) {
            result.warnings.add("本次保存的值域采样只覆盖前 " + MAX_SAMPLE_COLUMNS
                    + " 个带值映射的列，其余列未校验");
        }
    }

    private void sampleOneColumn(String datasetId, String table, String column,
                                 Set<String> declared, Result result) {
        String sql = "SELECT " + column + " AS dim_value, COUNT(*) AS cnt FROM " + table
                + " GROUP BY " + column + " ORDER BY cnt DESC";
        Map<String, Object> payload;
        try {
            payload = sqlExecutionService.executeSql(datasetId, sql);
        } catch (Exception e) {
            logger.warn("值域采样异常 table={} column={}: {}", table, column, e.getMessage());
            result.warnings.add("字段 " + column + "：值域采样失败（" + e.getClass().getSimpleName()
                    + "），本次未校验该列");
            return;
        }
        if (payload == null || !Boolean.TRUE.equals(payload.get("success"))) {
            // 业务库不可达/无权限等：跳过即可，绝不因此拒绝保存
            String message = payload == null ? "无响应" : text(payload.get("message"));
            logger.warn("值域采样失败 table={} column={} message={}", table, column, message);
            result.warnings.add("字段 " + column + "：未能采样真实取值（" + abbreviate(message)
                    + "），本次未校验该列");
            return;
        }
        result.sampled = true;
        Set<String> actual = new LinkedHashSet<>();
        Object rows = payload.get("rows");
        if (rows instanceof List<?> list) {
            for (Object item : list) {
                if (!(item instanceof Map<?, ?> row)) {
                    continue;
                }
                Object value = row.get("dim_value");
                if (value != null && !value.toString().isBlank()) {
                    actual.add(value.toString());
                    if (actual.size() >= MAX_SAMPLE_VALUES) {
                        break;
                    }
                }
            }
        }
        Set<String> missing = new TreeSet<>(declared);
        missing.removeAll(actual);
        Set<String> extra = new TreeSet<>(actual);
        extra.removeAll(declared);
        if (!missing.isEmpty()) {
            result.warnings.add("字段 " + column + "：注解声明但真实数据中未出现的取值 —— "
                    + join(abbreviateAll(missing)) + "（可能是拼写错误或该枚举尚未启用）");
        }
        if (!extra.isEmpty()) {
            result.warnings.add("字段 " + column + "：真实数据出现但注解未声明的取值 —— "
                    + join(abbreviateAll(extra)) + "（建议补充注解，否则该取值不会参与语义判定）");
        }
    }

    // ──────────────────────────────────────────────────────────────────
    // 小工具
    // ──────────────────────────────────────────────────────────────────

    private Map<String, String> indexColumns(List<Map<String, Object>> tableColumns) {
        Map<String, String> index = new LinkedHashMap<>();
        if (tableColumns == null) {
            return index;
        }
        for (Map<String, Object> column : tableColumns) {
            if (column == null) {
                continue;
            }
            String name = text(column.get("columnName"));
            if (!name.isBlank()) {
                index.put(key(name), name);
            }
        }
        return index;
    }

    private JsonNode parse(String semanticJson) {
        if (semanticJson == null || semanticJson.isBlank()) {
            return null;
        }
        try {
            JsonNode node = mapper.readTree(semanticJson);
            return node != null && node.isObject() ? node : null;
        } catch (Exception e) {
            return null;
        }
    }

    private Map<String, String> valueMap(JsonNode values) {
        Map<String, String> map = new LinkedHashMap<>();
        if (values == null || !values.isObject()) {
            return map;
        }
        values.fields().forEachRemaining(entry ->
                map.put(entry.getKey(), entry.getValue().asText("")));
        return map;
    }

    /** 该字段是否是"阵营类"（列名带阵营线索，且配了值映射）。 */
    private boolean isFactionLike(String column, Map<String, String> values) {
        if (values.isEmpty()) {
            return false;
        }
        String low = column.toLowerCase(Locale.ROOT);
        return low.contains("faction") || low.contains("camp") || low.contains("side")
                || low.contains("阵营") || low.contains("归属");
    }

    private static String key(String column) {
        return column == null ? "" : column.trim().toLowerCase(Locale.ROOT);
    }

    private static String text(Object value) {
        return value == null ? "" : value.toString();
    }

    private String abbreviate(String message) {
        String text = message == null ? "" : message;
        return text.length() <= 80 ? text : text.substring(0, 80) + "…";
    }

    private static List<String> abbreviateAll(Set<String> values) {
        List<String> out = new ArrayList<>();
        int count = 0;
        for (String value : values) {
            out.add(value);
            if (++count >= 5) {
                break;
            }
        }
        if (values.size() > out.size()) {
            out.add("等 " + values.size() + " 个");
        }
        return out;
    }

    private static String join(List<String> items) {
        return String.join("、", items);
    }

    private static String sha256(String text) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] bytes = digest.digest(text.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder();
            for (byte b : bytes) {
                sb.append(String.format("%02x", b));
            }
            return sb.toString();
        } catch (Exception e) {
            return "";
        }
    }
}
