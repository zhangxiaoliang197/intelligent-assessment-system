package com.assessment.admin.repository;

import com.assessment.admin.model.TextTranslation;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.transaction.annotation.Transactional;
import java.util.List;

/**
 * 字段/表中文翻译仓储。
 *
 * <p>定位与作用：供翻译导入服务做覆盖式 upsert、按批次回滚，以及 AI 草稿与元数据导出做兜底查询。</p>
 */
public interface TextTranslationRepository extends JpaRepository<TextTranslation, String> {

    List<TextTranslation> findByDatabaseId(String databaseId);

    List<TextTranslation> findByDatabaseIdAndTableName(String databaseId, String tableName);

    List<TextTranslation> findByBatchId(String batchId);

    @Transactional
    void deleteByBatchId(String batchId);
}
