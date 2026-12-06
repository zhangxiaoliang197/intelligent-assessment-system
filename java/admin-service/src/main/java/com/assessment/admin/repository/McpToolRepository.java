package com.assessment.admin.repository;

import com.assessment.admin.model.McpTool;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface McpToolRepository extends JpaRepository<McpTool, String> {
    List<McpTool> findByEnabledTrue();
    List<McpTool> findByCategory(String category);
}
