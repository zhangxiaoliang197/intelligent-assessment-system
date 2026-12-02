package com.assessment.admin.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.InputStream;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 符号目录：从 classpath 的 {@code semantic-schema.json} 读取符号键与实体大类约束。
 *
 * <p>定位：Java 侧唯一的符号/实体大类词表来源，避免 {@link AnnotationValidator}
 * 与 {@link AnnotationDraftService} 各写一份常量导致"schema 已扩展、校验与提示词没跟上"。
 * Python 侧对应 {@code agent/semantic_vocab.py}，前端渲染对应 {@code page-kit.js} 的
 * {@code SIT_SHAPES}，三方由仓库内契约测试比对。</p>
 *
 * <p>schema 不可读时目录为空：调用方（校验器）跳过符号一致性告警，（提示词）回退旧词表，
 * 不阻断服务启动。</p>
 */
public final class SymbolCatalog {

    private static final Logger logger = LoggerFactory.getLogger(SymbolCatalog.class);
    private static final String SCHEMA_RESOURCE = "semantic-schema.json";

    /** schema 不可用时的兜底符号词表（仅保证提示词可读，不参与校验）。 */
    private static final String LEGACY_SYMBOL_HINT =
            "fighter/awacs/recon/bomber/base/sam/radar/coastal/flag/depot/fuel/anchor/runway/tower/"
                    + "boom/cross/magnifier/ring/dot";

    private static final SymbolCatalog INSTANCE = new SymbolCatalog();

    private final List<String> symbolKeys;
    private final Map<String, Set<String>> symbolEntityKinds;
    private final Map<String, String> groupLabels;
    private final List<String> entityKinds;

    private SymbolCatalog() {
        List<String> keys = new ArrayList<>();
        Map<String, Set<String>> kindsBySymbol = new LinkedHashMap<>();
        Map<String, String> groups = new LinkedHashMap<>();
        List<String> entityKindList = new ArrayList<>();
        try (InputStream in = SymbolCatalog.class.getClassLoader()
                .getResourceAsStream(SCHEMA_RESOURCE)) {
            if (in == null) {
                logger.warn("符号目录不可用：classpath 下未找到 {}", SCHEMA_RESOURCE);
            } else {
                JsonNode defs = new ObjectMapper().readTree(in).path("$defs");
                defs.path("entityKind").path("enum").forEach(node -> entityKindList.add(node.asText()));
                defs.path("symbol").path("enum").forEach(node -> keys.add(node.asText()));
                JsonNode meta = defs.path("symbolMeta");
                meta.path("groups").fields().forEachRemaining(entry ->
                        groups.put(entry.getKey(), entry.getValue().asText()));
                meta.path("symbols").fields().forEachRemaining(entry -> {
                    Set<String> kinds = new LinkedHashSet<>();
                    entry.getValue().path("entityKinds").forEach(node -> kinds.add(node.asText()));
                    kindsBySymbol.put(entry.getKey(), kinds);
                });
            }
        } catch (Exception e) {
            logger.warn("读取符号目录失败，符号一致性校验将跳过: {}", e.getMessage());
        }
        this.symbolKeys = List.copyOf(keys);
        this.symbolEntityKinds = Map.copyOf(kindsBySymbol);
        this.groupLabels = Map.copyOf(groups);
        this.entityKinds = List.copyOf(entityKindList);
    }

    /** 全部符号键（顺序与 schema enum 一致）。 */
    public static List<String> keys() {
        return INSTANCE.symbolKeys;
    }

    /** 符号键提示串（写进 LLM 提示词）。 */
    public static String hint() {
        return INSTANCE.symbolKeys.isEmpty() ? LEGACY_SYMBOL_HINT
                : String.join("/", INSTANCE.symbolKeys);
    }

    /** 实体大类提示串（写进 LLM 提示词）。 */
    public static String entityKindHint() {
        return String.join("|", INSTANCE.entityKinds);
    }

    /** 符号适用的实体大类；未知符号或未声明时返回空集合（表示不限制）。 */
    public static Set<String> entityKindsOf(String symbol) {
        if (symbol == null || symbol.isBlank()) {
            return Set.of();
        }
        Set<String> kinds = INSTANCE.symbolEntityKinds.get(symbol.trim());
        return kinds == null ? Set.of() : kinds;
    }

    /** 分组键 → 中文名（供注解界面分组展示；当前由前端静态目录消费，此处保留一致性出口）。 */
    public static Map<String, String> groupLabels() {
        return INSTANCE.groupLabels;
    }
}
