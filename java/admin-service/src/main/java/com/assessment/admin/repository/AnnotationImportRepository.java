package com.assessment.admin.repository;

import com.assessment.admin.model.AnnotationImport;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;

/**
 * 翻译导入批次仓储。
 *
 * <p>定位与作用：记录并查询每次 Excel 导入的统计与报告，支持按时间倒序展示导入历史。</p>
 */
public interface AnnotationImportRepository extends JpaRepository<AnnotationImport, String> {

    List<AnnotationImport> findTop50ByOrderByCreateTimeDesc();
}
