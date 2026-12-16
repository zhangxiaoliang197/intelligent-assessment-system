package com.assessment.admin.repository;

import com.assessment.admin.model.ChatSession;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

/**
 * 聊天会话 Repository。
 */
public interface ChatSessionRepository extends JpaRepository<ChatSession, String> {

    List<ChatSession> findByUserIdAndTypeOrderByLastActiveAtDesc(String userId, String type);

    List<ChatSession> findByUserIdOrderByLastActiveAtDesc(String userId);

    /** 按用户与类型分页查询会话（排序由 Pageable 指定）。 */
    Page<ChatSession> findByUserIdAndType(String userId, String type, Pageable pageable);

    /** 按用户分页查询会话（不限类型）。 */
    Page<ChatSession> findByUserId(String userId, Pageable pageable);

    /** 按类型分页查询会话（不限用户）。 */
    Page<ChatSession> findByType(String type, Pageable pageable);
}
