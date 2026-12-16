package com.assessment.admin.repository;

import com.assessment.admin.model.ChatMessage;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;

/**
 * 聊天消息 Repository。
 */
public interface ChatMessageRepository extends JpaRepository<ChatMessage, String> {

    List<ChatMessage> findBySessionIdOrderBySequenceNumAsc(String sessionId);

    List<ChatMessage> findBySessionIdOrderBySequenceNumDesc(String sessionId);

    int countBySessionId(String sessionId);

    void deleteBySessionId(String sessionId);

    /** 查询会话当前最大消息序号，无消息时返回 -1，供批量事务落库分配连续序号。 */
    @Query("select coalesce(max(m.sequenceNum), -1) from ChatMessage m where m.sessionId = :sessionId")
    int findMaxSequenceNum(@Param("sessionId") String sessionId);
}
