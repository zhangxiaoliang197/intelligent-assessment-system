package com.assessment.admin.controller;

import com.assessment.admin.service.TranslationImportService;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 注解翻译 Excel 导入接口。
 *
 * <p>定位与作用：给管理后台提供"上传数据字典 Excel → 预览匹配报告 → 确认入库 → 按批次回滚"
 * 的完整入口；接口本身不访问外网，文件解析全部在 admin-service 本地完成。</p>
 */
@RestController
@RequestMapping("/api/admin/annotation")
public class AnnotationTranslationController {

    private final TranslationImportService service;

    public AnnotationTranslationController(TranslationImportService service) {
        this.service = service;
    }

    /**
     * 导入（或预览）翻译 Excel。
     *
     * @param file       上传的 xlsx
     * @param databaseId 目标数据源 id（建议必选，避免跨库同名表歧义）
     * @param dryRun     true 只解析并返回报告，不落库
     */
    @PostMapping("/translation/import")
    public ResponseEntity<Map<String, Object>> importExcel(
            @RequestParam("file") MultipartFile file,
            @RequestParam(value = "databaseId", required = false) String databaseId,
            @RequestParam(value = "dryRun", defaultValue = "false") boolean dryRun) {
        try {
            return ResponseEntity.ok(service.importExcel(file, databaseId, dryRun, "admin"));
        } catch (IllegalArgumentException e) {
            return ResponseEntity.badRequest().body(error(e.getMessage()));
        } catch (Exception e) {
            return ResponseEntity.ok(error("导入失败: " + e.getMessage()));
        }
    }

    /** 下载标准模板（xlsx）。 */
    @GetMapping("/translation/template")
    public ResponseEntity<byte[]> template() {
        try {
            byte[] bytes = service.buildTemplate();
            HttpHeaders headers = new HttpHeaders();
            headers.setContentType(MediaType.parseMediaType(
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"));
            headers.set(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"translation-template.xlsx\"");
            return new ResponseEntity<>(bytes, headers, org.springframework.http.HttpStatus.OK);
        } catch (Exception e) {
            return ResponseEntity.internalServerError().build();
        }
    }

    /** 查询当前生效的翻译。 */
    @GetMapping("/translation/list")
    public ResponseEntity<Map<String, Object>> list(
            @RequestParam(value = "databaseId", required = false) String databaseId,
            @RequestParam(value = "tableName", required = false) String tableName) {
        List<Map<String, Object>> items = service.list(databaseId, tableName);
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("success", true);
        result.put("total", items.size());
        result.put("items", items);
        return ResponseEntity.ok(result);
    }

    /** 导入历史。 */
    @GetMapping("/import/list")
    public ResponseEntity<Map<String, Object>> history() {
        List<Map<String, Object>> items = service.history();
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("success", true);
        result.put("total", items.size());
        result.put("items", items);
        return ResponseEntity.ok(result);
    }

    /** 按批次回滚。 */
    @DeleteMapping("/translation/batch/{batchId}")
    public ResponseEntity<Map<String, Object>> rollback(@PathVariable String batchId) {
        try {
            return ResponseEntity.ok(service.rollback(batchId));
        } catch (IllegalArgumentException e) {
            return ResponseEntity.badRequest().body(error(e.getMessage()));
        } catch (Exception e) {
            return ResponseEntity.ok(error("回滚失败: " + e.getMessage()));
        }
    }

    private Map<String, Object> error(String message) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("success", false);
        map.put("message", message == null ? "未知错误" : message);
        return map;
    }
}
