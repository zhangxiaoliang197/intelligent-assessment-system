package com.assessment.admin.service;

import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;

import javax.xml.parsers.DocumentBuilderFactory;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * 零依赖 xlsx 读取器（JDK 自带 ZIP + DOM）。
 *
 * <p>定位与作用：解析内网导出的"数据字典"Excel（多 sheet、多表块并排、双层表头、合并单元格），
 * 供注解翻译导入使用。刻意不引入 Apache POI：本机与内网构建环境不一定能拉到该依赖，
 * 一旦缺包会直接导致镜像打包失败；而 xlsx 本质是 ZIP + XML，JDK 自带能力足够读取。</p>
 *
 * <p>限制：只读单元格缓存值，不计算公式；不支持 .xls（旧二进制格式）与宏（.xlsm）。</p>
 */
public final class XlsxReader {

    /** 单个 sheet 最大读取行数，防止异常文件把内存打满 */
    private static final int MAX_ROWS_PER_SHEET = 20000;
    /** 压缩包解压后总大小上限（50MB） */
    private static final long MAX_TOTAL_BYTES = 50L * 1024 * 1024;
    private static final String REL_NS =
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships";

    private XlsxReader() {
    }

    /**
     * 一个 sheet 的读取结果。
     *
     * <p>rows 下标为 0 基行号，只保留非空单元格；merges 为合并区域 [r1,c1,r2,c2]（0 基）。</p>
     */
    public static final class SheetData {
        private final String name;
        private final List<Map<Integer, String>> rows;
        private final List<int[]> merges;

        SheetData(String name, List<Map<Integer, String>> rows, List<int[]> merges) {
            this.name = name;
            this.rows = rows;
            this.merges = merges;
        }

        public String getName() {
            return name;
        }

        public int rowCount() {
            return rows.size();
        }

        /** 该行出现过的列号集合（只含非空单元格）。 */
        public java.util.Set<Integer> columnsInRow(int row) {
            if (row < 0 || row >= rows.size()) {
                return java.util.Collections.emptySet();
            }
            return rows.get(row).keySet();
        }

        /** 全表出现过的最大列号；空表返回 -1。 */
        public int maxColumn() {
            int max = -1;
            for (Map<Integer, String> row : rows) {
                for (Integer col : row.keySet()) {
                    if (col != null && col > max) {
                        max = col;
                    }
                }
            }
            return max;
        }

        /** 取单元格文本；越界或空单元格返回空串。 */
        public String cell(int row, int col) {
            if (row < 0 || row >= rows.size()) {
                return "";
            }
            String value = rows.get(row).get(col);
            return value == null ? "" : value;
        }

        /** 该单元格是否是某个合并区域的"延续格"（不是左上角）。 */
        public boolean isMergeContinuation(int row, int col) {
            int[] range = mergeAt(row, col);
            return range != null && col > range[1];
        }

        /** 命中合并区域时返回 [r1,c1,r2,c2]，否则 null。 */
        public int[] mergeAt(int row, int col) {
            for (int[] range : merges) {
                if (row >= range[0] && row <= range[2] && col >= range[1] && col <= range[3]) {
                    return range;
                }
            }
            return null;
        }
    }

    /**
     * 读取整个工作簿。
     *
     * @param input xlsx 文件流（调用方负责关闭）
     * @return 按工作簿顺序排列的 sheet 列表
     * @throws IOException 非 xlsx 或压缩包损坏时抛出
     */
    public static List<SheetData> read(InputStream input) throws IOException {
        Map<String, byte[]> parts = unzip(input);
        List<String> shared = readSharedStrings(parts.get("xl/sharedStrings.xml"));

        Map<String, String> rels = parseRelationships(parts.get("xl/_rels/workbook.xml.rels"));
        List<String[]> sheetRefs = new ArrayList<>();
        Document workbook = parse(parts.get("xl/workbook.xml"));
        if (workbook != null) {
            NodeList sheets = workbook.getElementsByTagNameNS("*", "sheet");
            for (int i = 0; i < sheets.getLength(); i++) {
                Element sheet = (Element) sheets.item(i);
                String sheetName = sheet.getAttribute("name");
                String rid = sheet.getAttributeNS(REL_NS, "id");
                if (rid == null || rid.isBlank()) {
                    rid = sheet.getAttribute("r:id");
                }
                String target = rels.get(rid);
                if (target != null && !target.isBlank()) {
                    sheetRefs.add(new String[]{sheetName, resolveTarget(target)});
                }
            }
        }
        // 兜底：workbook.xml 缺失或解析失败时，按文件名顺序读取 worksheets
        if (sheetRefs.isEmpty()) {
            List<String> names = new ArrayList<>();
            for (String key : parts.keySet()) {
                if (key.startsWith("xl/worksheets/") && key.endsWith(".xml")) {
                    names.add(key);
                }
            }
            Collections.sort(names);
            for (String name : names) {
                sheetRefs.add(new String[]{"Sheet", name});
            }
        }

        List<SheetData> result = new ArrayList<>();
        for (String[] ref : sheetRefs) {
            byte[] xml = parts.get(ref[1]);
            if (xml == null) {
                continue;
            }
            SheetData data = parseSheet(ref[0], xml, shared);
            if (data != null) {
                result.add(data);
            }
        }
        return result;
    }

    // ─────────────────────────────────────────────────────────────
    // 压缩包与 XML 基础
    // ─────────────────────────────────────────────────────────────

    private static Map<String, byte[]> unzip(InputStream input) throws IOException {
        Map<String, byte[]> parts = new LinkedHashMap<>();
        long total = 0;
        try (ZipInputStream zis = new ZipInputStream(input)) {
            ZipEntry entry;
            while ((entry = zis.getNextEntry()) != null) {
                if (entry.isDirectory()) {
                    continue;
                }
                byte[] bytes = zis.readAllBytes();
                total += bytes.length;
                if (total > MAX_TOTAL_BYTES) {
                    throw new IOException("文件解压后超过 50MB，已拒绝解析");
                }
                parts.put(entry.getName(), bytes);
            }
        }
        if (parts.isEmpty()) {
            throw new IOException("不是有效的 xlsx 文件（压缩包为空）");
        }
        return parts;
    }

    private static Document parse(byte[] xml) {
        if (xml == null || xml.length == 0) {
            return null;
        }
        try {
            DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
            factory.setNamespaceAware(true);
            // 关闭 DTD 与外部实体，避免 XXE
            factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
            factory.setFeature("http://xml.org/sax/features/external-general-entities", false);
            factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
            factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
            factory.setXIncludeAware(false);
            factory.setExpandEntityReferences(false);
            return factory.newDocumentBuilder().parse(new ByteArrayInputStream(xml));
        } catch (Exception e) {
            return null;
        }
    }

    /** 解析 workbook.xml.rels：rId → 目标路径。 */
    private static Map<String, String> parseRelationships(byte[] xml) {
        Map<String, String> map = new LinkedHashMap<>();
        Document doc = parse(xml);
        if (doc == null) {
            return map;
        }
        NodeList list = doc.getElementsByTagNameNS("*", "Relationship");
        for (int i = 0; i < list.getLength(); i++) {
            Element item = (Element) list.item(i);
            String id = item.getAttribute("Id");
            String target = item.getAttribute("Target");
            if (!id.isBlank() && !target.isBlank()) {
                map.put(id, target);
            }
        }
        return map;
    }

    /** 把关系里的相对路径解析成压缩包内的绝对路径。 */
    private static String resolveTarget(String target) {
        String path = target.replace('\\', '/');
        if (path.startsWith("/")) {
            path = path.substring(1);
        } else if (!path.startsWith("xl/")) {
            path = "xl/" + path;
        }
        return path;
    }

    /** 读取共享字符串表：每个 si 内所有 t 文本拼接。 */
    private static List<String> readSharedStrings(byte[] xml) {
        List<String> list = new ArrayList<>();
        Document doc = parse(xml);
        if (doc == null) {
            return list;
        }
        NodeList items = doc.getElementsByTagNameNS("*", "si");
        for (int i = 0; i < items.getLength(); i++) {
            list.add(collectText(items.item(i)));
        }
        return list;
    }

    /** 递归拼接节点下所有 t 标签文本（兼容富文本分段）。 */
    private static String collectText(Node node) {
        if (node == null) {
            return "";
        }
        if (node.getNodeType() == Node.TEXT_NODE) {
            return node.getNodeValue() == null ? "" : node.getNodeValue();
        }
        StringBuilder sb = new StringBuilder();
        NodeList children = node.getChildNodes();
        for (int i = 0; i < children.getLength(); i++) {
            sb.append(collectText(children.item(i)));
        }
        return sb.toString();
    }

    // ─────────────────────────────────────────────────────────────
    // Sheet 解析
    // ─────────────────────────────────────────────────────────────

    private static SheetData parseSheet(String name, byte[] xml, List<String> shared) {
        Document doc = parse(xml);
        if (doc == null) {
            return null;
        }
        List<Map<Integer, String>> rows = new ArrayList<>();
        int maxRow = -1;

        NodeList rowNodes = doc.getElementsByTagNameNS("*", "row");
        for (int i = 0; i < rowNodes.getLength(); i++) {
            if (rows.size() >= MAX_ROWS_PER_SHEET) {
                break;
            }
            Element row = (Element) rowNodes.item(i);
            int rowIndex = parseInt(row.getAttribute("r"), rows.size() + 1) - 1;
            if (rowIndex < 0) {
                rowIndex = rows.size();
            }
            Map<Integer, String> cells = new LinkedHashMap<>();
            NodeList cellNodes = row.getElementsByTagNameNS("*", "c");
            for (int j = 0; j < cellNodes.getLength(); j++) {
                Element cell = (Element) cellNodes.item(j);
                int col = colIndex(cell.getAttribute("r"));
                String text = cellText(cell, shared);
                if (text != null && !text.isEmpty()) {
                    cells.put(col, text);
                }
            }
            while (rows.size() <= rowIndex) {
                rows.add(new LinkedHashMap<>());
            }
            rows.set(rowIndex, cells);
            maxRow = Math.max(maxRow, rowIndex);
        }
        if (maxRow < 0) {
            return new SheetData(name, rows, new ArrayList<>());
        }
        // 去掉尾部空行
        while (rows.size() > maxRow + 1) {
            rows.remove(rows.size() - 1);
        }

        List<int[]> merges = new ArrayList<>();
        NodeList mergeNodes = doc.getElementsByTagNameNS("*", "mergeCell");
        for (int i = 0; i < mergeNodes.getLength(); i++) {
            Element merge = (Element) mergeNodes.item(i);
            String ref = merge.getAttribute("ref");
            int[] range = parseRange(ref);
            if (range != null) {
                merges.add(range);
            }
        }
        return new SheetData(name, rows, merges);
    }

    /** 读取单元格文本，兼容共享字符串、内联字符串、布尔与数值。 */
    private static String cellText(Element cell, List<String> shared) {
        String type = cell.getAttribute("t");
        if ("inlineStr".equals(type)) {
            NodeList inline = cell.getElementsByTagNameNS("*", "is");
            return inline.getLength() > 0 ? collectText(inline.item(0)) : "";
        }
        String raw = "";
        NodeList values = cell.getElementsByTagNameNS("*", "v");
        if (values.getLength() > 0) {
            raw = values.item(0).getTextContent();
        }
        if ("s".equals(type)) {
            int index = parseInt(raw, -1);
            if (index >= 0 && index < shared.size()) {
                return shared.get(index);
            }
            return "";
        }
        if ("b".equals(type)) {
            return "1".equals(raw == null ? "" : raw.trim()) ? "TRUE" : "FALSE";
        }
        return raw == null ? "" : raw;
    }

    /** A1 → 0 基列号。 */
    private static int colIndex(String ref) {
        if (ref == null || ref.isEmpty()) {
            return 0;
        }
        int col = 0;
        int i = 0;
        while (i < ref.length() && Character.isLetter(ref.charAt(i))) {
            col = col * 26 + (Character.toUpperCase(ref.charAt(i)) - 'A' + 1);
            i++;
        }
        return Math.max(0, col - 1);
    }

    /** 解析 "A1:D1" 为 0 基 [r1,c1,r2,c2]。 */
    private static int[] parseRange(String ref) {
        if (ref == null || !ref.contains(":")) {
            return null;
        }
        String[] parts = ref.split(":");
        if (parts.length != 2) {
            return null;
        }
        int r1 = rowIndex(parts[0]);
        int c1 = colIndex(parts[0]);
        int r2 = rowIndex(parts[1]);
        int c2 = colIndex(parts[1]);
        return new int[]{Math.min(r1, r2), Math.min(c1, c2), Math.max(r1, r2), Math.max(c1, c2)};
    }

    /** A1 → 0 基行号。 */
    private static int rowIndex(String ref) {
        if (ref == null) {
            return 0;
        }
        int i = 0;
        while (i < ref.length() && Character.isLetter(ref.charAt(i))) {
            i++;
        }
        return Math.max(0, parseInt(ref.substring(i), 1) - 1);
    }

    private static int parseInt(String text, int defaultValue) {
        try {
            return Integer.parseInt(text == null ? "" : text.trim());
        } catch (NumberFormatException e) {
            return defaultValue;
        }
    }
}
