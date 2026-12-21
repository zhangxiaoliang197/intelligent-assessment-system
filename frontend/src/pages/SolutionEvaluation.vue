<template>
  <Layout>
    <div class="solution-container">
      <!-- 左侧边栏 -->
      <div class="sidebar">
        <div class="sidebar-section">
          <div class="sidebar-section-header">
            <h3 class="sidebar-title">导航</h3>
            <el-button class="new-session-btn" type="primary" @click="newSession">
              <el-icon><Plus /></el-icon> 新会话
            </el-button>
          </div>
          <div class="nav-item" @click="goTo('/knowledge')">
            <el-icon><Collection /></el-icon>
            <span>知识库</span>
          </div>
          <div class="nav-item" @click="goTo('/ontology')">
            <el-icon><Box /></el-icon>
            <span>本体</span>
          </div>
          <div class="nav-item" @click="openSkillLibrary">
            <el-icon><MagicStick /></el-icon>
            <span>Skills 编排</span>
          </div>
        </div>
        <div class="sidebar-section">
          <h3 class="sidebar-title">历史记录</h3>
          <div class="history-list custom-scroll">
            <div
              v-for="item in filteredHistoryList"
              :key="item.id"
              :class="['history-item', { active: item.id === sessionId }]"
            >
              <div class="history-item-main" @click="loadHistory(item)">
                <el-icon><Document /></el-icon>
                <div class="history-item-content">
                  <span class="history-item-title">{{ item.title }}</span>
                  <span class="history-item-time">{{ item.time }}</span>
                </div>
              </div>
              <el-button class="history-delete-btn" size="small" text type="danger" @click.stop="deleteHistory(item.id)">
                <el-icon><Delete /></el-icon>
              </el-button>
            </div>
          </div>
          <div class="search-bar history-search">
            <el-input
              v-model="searchQuery"
              placeholder="搜索历史记录..."
              :prefix-icon="Search"
              clearable
            />
          </div>
        </div>
      </div>

      <!-- 主内容区 -->
      <div class="main-content">
        <!-- 顶部栏 -->
        <div class="top-bar">
          <div class="skill-selector">
            <span class="label">Skill：</span>
            <el-select
              v-model="selectedSkillId"
              clearable
              filterable
              placeholder="请选择 Skill（可搜索内置或自定义 Skill）"
              size="small"
              style="width: 280px"
              @change="onSkillChange"
            >
              <el-option-group label="系统内置 Skills">
                <el-option
                  v-for="skill in builtInSkills"
                  :key="skill.id"
                  :label="skill.name"
                  :value="skill.id"
                >
                  <div class="skill-option">
                    <span>{{ skill.name }}</span>
                    <span>{{ skill.steps.length }} 步</span>
                  </div>
                </el-option>
              </el-option-group>
              <el-option-group v-if="customSkills.length" label="自定义 Skills">
                <el-option
                  v-for="skill in customSkills"
                  :key="skill.id"
                  :label="skill.name"
                  :value="skill.id"
                >
                  <div class="skill-option">
                    <span>{{ skill.name }}</span>
                    <span>自定义 · {{ skill.steps.length }} 步</span>
                  </div>
                </el-option>
              </el-option-group>
            </el-select>
            <el-button size="small" plain @click="openSkillLibrary">
              <el-icon><Grid /></el-icon>
              Skills 库
            </el-button>
            <!-- 多轮评估产物 → 态势页面：入口固定在顶部，选择在弹窗内完成 -->
            <el-button
              size="small"
              type="primary"
              plain
              :icon="MapLocation"
              :disabled="!hasArtifactRounds || situationSheetLoading"
              :title="situationEntryTitle"
              @click="situationDialogVisible = true"
            >
              生成态势页面
            </el-button>
          </div>
          <div class="data-source-selector">
            <span class="label">数据源：</span>
            <el-select v-model="selectedDataSourceId" placeholder="选择数据源" size="small" style="width: 200px" @change="onDataSourceChange">
              <el-option
                v-for="ds in dataSources"
                :key="ds.id"
                :label="ds.status === 'available' ? ds.name : `${ds.name}（不可用）`"
                :value="ds.id"
                :disabled="ds.status !== 'available'"
              />
            </el-select>
            <el-button size="small" type="primary" @click="showDataSourceDialog">
              <el-icon><Setting /></el-icon>
              配置
            </el-button>
          </div>
        </div>

        <div
          v-if="!selectedSkillId && skillRecommendations.length"
          class="skill-recommendation-bar"
          :aria-busy="recommendationLoading"
        >
          <div class="recommendation-heading">
            <el-icon><MagicStick /></el-icon>
            <span>智能推荐</span>
            <small>已结合问题相关度与当前数据源完整度排序</small>
          </div>
          <div class="recommendation-items">
            <span v-if="recommendationLoading" class="recommendation-loading">
              <el-icon><Loading class="is-loading" /></el-icon> 正在匹配
            </span>
            <button
              v-for="skill in skillRecommendations"
              :key="skill.id"
              type="button"
              class="recommendation-item"
              @click="selectRecommendedSkill(skill)"
            >
              <strong>{{ skill.name }}</strong>
              <span v-if="skill.availability">
                {{ skill.availability.runtimeSelectable && !skill.availability.complete
                  ? '按当前数据源真实表结构动态适配'
                  : `数据完整度 ${skill.availability.matchedSteps}/${skill.availability.totalSteps}` }}
              </span>
              <span v-else>{{ skill.recommendationReason || '问题场景匹配' }}</span>
            </button>
          </div>
        </div>

        <div v-if="selectedSkill" class="skill-plan-bar">
          <div class="skill-plan-title">
            <el-icon><MagicStick /></el-icon>
            <strong>{{ selectedSkill.name }}</strong>
            <el-tag size="small" effect="plain">{{ selectedSkill.category }}</el-tag>
            <el-tag v-if="selectedSkill.source === 'custom'" size="small" type="warning" effect="light">自定义</el-tag>
          </div>
          <div class="skill-plan-flow">
            <template v-for="(step, index) in selectedSkill.steps" :key="step.id">
              <span class="skill-plan-step">{{ index + 1 }}. {{ step.name }}</span>
              <el-icon v-if="index < selectedSkill.steps.length - 1" class="skill-plan-arrow"><ArrowRight /></el-icon>
            </template>
            <el-icon class="skill-plan-arrow"><ArrowRight /></el-icon>
            <span class="skill-plan-step output">生成结论</span>
          </div>
          <el-button
            class="skill-markdown-button"
            size="small"
            plain
            :icon="Document"
            @click="skillMarkdownVisible = true"
          >
            SKILL.md
          </el-button>
        </div>

        <!-- 内容区 -->
        <div class="content-area">
          <!-- 左侧：用户交互区 -->
          <div class="chat-panel">
            <div class="chat-area custom-scroll" ref="chatArea">
              <!-- 初始推荐问题 -->
              <div v-if="messages.length === 0 && !showSituationTask" class="empty-state">
                <div class="tags-section">
                  <div class="suggest-cards">
                      <div
                        v-for="(item, index) in displaySuggestions"
                        :key="index"
                        class="suggest-card"
                        :style="{ '--card-color': item.color }"
                        @click="selectQuestion(item.text)"
                      >
                        <div class="suggest-icon">
                          <el-icon :size="20">
                            <component :is="item.icon" />
                          </el-icon>
                        </div>
                        <div class="suggest-content">
                          <div class="suggest-title">{{ item.text }}</div>
                          <div class="suggest-desc">{{ item.desc }}</div>
                        </div>
                        <el-icon class="suggest-arrow"><ArrowRight /></el-icon>
                      </div>
                    </div>
                </div>
              </div>
              
              <!-- 消息列表 -->
              <div v-else class="message-list">
                <div
                  v-for="(msg, index) in messages"
                  :key="index"
                  :class="['message', msg.role]"
                >
                  <div class="message-avatar">
                    <el-avatar v-if="msg.role === 'user'" :size="40">我</el-avatar>
                    <AssistantAvatar v-else />
                  </div>
                  <div class="message-content">
                    <!-- AI 等待态：与智能问答保持一致 -->
                    <div v-if="msg.querying && !msg.content && !msg.result" class="message-loading">分析中...</div>
                    <!-- 结果展示区（SQL + 数据表格）放在建议前面 -->
                    <div v-if="msg.result && msg.result.type !== 'clarification'" class="result-section">
                      <div v-if="msg.result.transformSpec" class="transform-badge">
                        <el-tag size="small" type="info" effect="plain">基于上一轮结果</el-tag>
                        <span v-if="msg.result.basedOnQuestion">原始问题：{{ msg.result.basedOnQuestion }}</span>
                      </div>
                      <div v-if="msg.result.type === 'skill'" class="skill-result">
                        <div class="skill-result-header">
                          <div>
                            <div class="skill-result-eyebrow">SKILL 执行结果</div>
                            <h5>{{ msg.result.skill?.name || '评估 Skill' }}</h5>
                          </div>
                          <div class="skill-result-stats">
                            <el-tag
                              :type="getSkillOverallType(msg.result.skillExecution?.overallStatus)"
                              effect="light"
                            >
                              {{ getSkillOverallText(msg.result.skillExecution?.overallStatus) }} ·
                              {{ msg.result.skillExecution?.completedSteps || 0 }}/{{ msg.result.skillExecution?.totalSteps || 0 }} 步
                            </el-tag>
                            <span v-if="msg.result.skillExecution?.durationMs" class="duration-text">
                              {{ formatDuration(msg.result.skillExecution.durationMs) }}
                            </span>
                          </div>
                        </div>

                        <div
                          v-if="msg.result.chartConfig && msg.result.rawResults?.length"
                          class="chart-section skill-chart-section"
                        >
                          <div class="chart-header">
                            <h6>{{ msg.result.chartConfig.chartTitle || 'Skill 数据可视化' }}</h6>
                            <el-radio-group v-model="chartViewMode" size="small">
                              <el-radio-button value="chart">图表</el-radio-button>
                              <el-radio-button value="table">表格</el-radio-button>
                            </el-radio-group>
                          </div>
                          <div v-show="chartViewMode === 'chart'" class="chart-container">
                            <v-chart
                              :option="buildChartOption(msg.result.chartConfig, msg.result.rawResults)"
                              style="height: 360px"
                              autoresize
                            />
                          </div>
                          <div v-show="chartViewMode === 'table'" class="data-section">
                            <el-table
                              :data="msg.result.rawResults"
                              style="width: 100%"
                              size="small"
                              max-height="400"
                              border
                              stripe
                            >
                              <el-table-column
                                v-for="column in Object.keys(msg.result.rawResults[0] || {})"
                                :key="column"
                                :prop="column"
                                :label="column"
                                min-width="120"
                                show-overflow-tooltip
                              />
                            </el-table>
                          </div>
                        </div>

                        <div class="skill-query-list">
                          <div
                            v-for="queryResult in msg.result.queryResults || []"
                            :key="queryResult.stepId"
                            :class="['skill-query-card', queryResult.status]"
                          >
                            <div class="skill-query-header">
                              <div class="skill-query-title">
                                <span class="skill-sequence">{{ queryResult.sequence }}</span>
                                <div>
                                  <strong>{{ queryResult.stepName }}</strong>
                                  <p>{{ queryResult.instruction }}</p>
                                </div>
                              </div>
                              <el-tag :type="getResultStatusType(queryResult.status)" size="small">
                                {{ getResultStatusText(queryResult.status) }}
                              </el-tag>
                            </div>
                            <div v-if="queryResult.datasetName" class="skill-query-meta">
                              <span>数据集：{{ queryResult.datasetName }}</span>
                              <span v-if="queryResult.tableName">表：{{ queryResult.tableName }}</span>
                              <span>
                                结果：{{ queryResult.totalRows || 0 }}{{ queryResult.queryTruncated ? '+' : '' }} 行
                                <template v-if="queryResult.queryTruncated">（数据库结果已截断）</template>
                                <template v-if="queryResult.displayTruncated">（仅展示前 20 行）</template>
                              </span>
                            </div>
                            <div v-if="queryResult.error" class="skill-query-error">{{ queryResult.error }}</div>
                            <el-collapse v-if="queryResult.sql || (queryResult.rows && queryResult.rows.length)" class="skill-query-details">
                              <el-collapse-item title="查看 SQL 与查询数据" :name="queryResult.stepId">
                                <pre v-if="queryResult.sql" class="sql-code">{{ queryResult.sql }}</pre>
                                <el-table
                                  v-if="queryResult.rows && queryResult.rows.length"
                                  :data="queryResult.rows"
                                  size="small"
                                  border
                                  stripe
                                  max-height="320"
                                >
                                  <el-table-column
                                    v-for="column in queryResult.columns?.length ? queryResult.columns : Object.keys(queryResult.rows[0])"
                                    :key="column"
                                    :prop="column"
                                    :label="column"
                                    min-width="120"
                                    show-overflow-tooltip
                                  />
                                </el-table>
                              </el-collapse-item>
                            </el-collapse>
                          </div>
                        </div>
                        <div class="summary-section skill-summary">
                          <h6>综合评估结论</h6>
                          <div class="markdown-body" v-html="renderMarkdown(msg.result.final_answer)"></div>
                        </div>
                      </div>

                      <div v-if="msg.result.type === 'air_superiority'" class="air-superiority-result">
                        <div class="result-header">
                          <h5>制空权分析结果<span v-if="msg.result.region"> - {{ msg.result.region }}</span></h5>
                        </div>
                        <div v-for="(qr, idx) in msg.result.results" :key="idx" class="query-result-item">
                          <p class="query-result-title">{{ qr.group }} - {{ qr.label }}</p>
                          <div v-if="qr.sql" class="result-block">
                            <p class="block-label">SQL语句</p>
                            <p style="white-space: pre-wrap;">{{ qr.sql }}</p>
                          </div>
                          <div v-if="qr.rows && qr.rows.length > 0" class="result-block">
                            <p class="block-label">数据结果</p>
                            <p style="white-space: pre-wrap;">{{ formatRowsAsText(qr.columns, qr.rows) }}</p>
                          </div>
                          <p v-if="!qr.sql && (!qr.rows || qr.rows.length === 0)" class="no-data">暂无数据</p>
                          <div v-if="qr.insight" class="result-block">
                            <p class="block-label">分析洞察</p>
                            <p>{{ qr.insight }}</p>
                          </div>
                        </div>
                        <div v-if="msg.result.need_conclusion && msg.result.final_answer" class="summary-section">
                          <h6>综合评估</h6>
                          <div class="markdown-body" v-html="renderMarkdown(msg.result.final_answer)"></div>
                        </div>
                      </div>

                      <div v-if="msg.result.type === 'combat_effectiveness'" class="combat-result">
                        <div class="result-header">
                          <h5>作战效能评估结果</h5>
                        </div>
                        <div v-for="(r, idx) in msg.result.results" :key="idx" class="query-result-item">
                          <p class="query-result-title">{{ r.group }} - {{ r.label }}</p>
                          <div v-if="r.sql" class="result-block">
                            <p class="block-label">SQL语句</p>
                            <p style="white-space: pre-wrap;">{{ r.sql }}</p>
                          </div>
                          <div v-if="r.rows && r.rows.length > 0" class="result-block">
                            <p class="block-label">数据结果</p>
                            <p style="white-space: pre-wrap;">{{ formatRowsAsText(r.columns, r.rows) }}</p>
                          </div>
                          <p v-if="!r.sql && (!r.rows || r.rows.length === 0)" class="no-data">暂无数据</p>
                          <div v-if="r.insight" class="result-block">
                            <p class="block-label">分析洞察</p>
                            <p>{{ r.insight }}</p>
                          </div>
                        </div>
                        <div v-if="msg.result.need_conclusion && msg.result.final_answer" class="summary-section">
                          <h6>综合评估</h6>
                          <div class="markdown-body" v-html="renderMarkdown(msg.result.final_answer)"></div>
                        </div>
                      </div>
                      
                      <div v-if="msg.result.type === 'indicator_calculation'" class="indicator-result">
                        <div class="result-header">
                          <h5>指标计算结果</h5>
                        </div>
                        <div class="sql-section">
                          <h6>生成的SQL</h6>
                          <pre class="sql-code">{{ msg.result.generatedSql }}</pre>
                        </div>
                        <div v-if="msg.result.queryResult" class="data-section">
                          <h6>查询结果</h6>
                          <el-table :data="msg.result.queryResult.sampleData" style="width: 100%" size="small">
                            <el-table-column
                              v-for="(_value, key) in msg.result.queryResult.sampleData[0]"
                              :key="key"
                              :prop="String(key)"
                              :label="msg.result.queryResult.columns ? msg.result.queryResult.columns[Object.keys(msg.result.queryResult.sampleData[0]).indexOf(String(key))] : String(key)"
                            />
                          </el-table>
                        </div>
                        <div v-if="msg.result.statistics" class="statistics-section">
                          <h6>统计汇总</h6>
                          <div class="stats-grid">
                            <div class="stat-item">
                              <span class="stat-label">总任务数</span>
                              <span class="stat-value">{{ msg.result.statistics.totalMissions }}</span>
                            </div>
                            <div class="stat-item">
                              <span class="stat-label">成功数</span>
                              <span class="stat-value">{{ msg.result.statistics.totalSuccess }}</span>
                            </div>
                            <div class="stat-item highlight">
                              <span class="stat-label">总成功率</span>
                              <span class="stat-value">{{ msg.result.statistics.overallRate }}</span>
                            </div>
                          </div>
                        </div>
                      </div>
                      
                      <div v-if="msg.result.type === 'general' || msg.result.type === 'data_query'" class="general-result">
                        <!-- 执行的SQL -->
                        <div v-if="msg.result.generatedSql" class="sql-section">
                          <h6>生成的SQL</h6>
                          <pre class="sql-code">{{ msg.result.generatedSql }}</pre>
                        </div>
                        <!-- 图表可视化（仅当 chartConfig 有效时显示） -->
                        <div v-if="msg.result.chartConfig && msg.result.chartConfig.vizType !== 'table' && msg.result.rawResults && msg.result.rawResults.length > 0" class="chart-section">
                          <div class="chart-header">
                            <h6>{{ msg.result.chartConfig.chartTitle || '数据可视化' }}</h6>
                            <el-radio-group v-model="chartViewMode" size="small">
                              <el-radio-button value="chart">图表</el-radio-button>
                              <el-radio-button value="table">表格</el-radio-button>
                            </el-radio-group>
                          </div>
                          <div v-show="chartViewMode === 'chart'" class="chart-container">
                            <v-chart :option="buildChartOption(msg.result.chartConfig, msg.result.rawResults)" style="height: 360px" autoresize />
                          </div>
                          <div v-show="chartViewMode === 'table'" class="data-section">
                            <el-table :data="msg.result.rawResults" style="width: 100%" size="small" max-height="400" border stripe>
                              <el-table-column
                                v-for="col in Object.keys(msg.result.rawResults[0] || {})"
                                :key="col"
                                :prop="col"
                                :label="col"
                                min-width="100"
                                show-overflow-tooltip
                              />
                            </el-table>
                          </div>
                        </div>
                        <!-- 数据表格（无图表时） -->
                        <div v-else-if="msg.result.rawResults && msg.result.rawResults.length > 0" class="data-section">
                          <h6>查询结果（共 {{ msg.result.totalRows || msg.result.rawResults.length }} 行）</h6>
                          <el-table :data="msg.result.rawResults" style="width: 100%" size="small" max-height="400" border stripe>
                            <el-table-column
                              v-for="col in Object.keys(msg.result.rawResults[0] || {})"
                              :key="col"
                              :prop="col"
                              :label="col"
                              min-width="100"
                              show-overflow-tooltip
                            />
                          </el-table>
                        </div>
                        <!-- 数据为空提示 -->
                        <div v-if="msg.result.rawResults && msg.result.rawResults.length === 0" class="data-empty">
                          查询执行成功，但未返回数据
                        </div>
                        <!-- 结论（仅 need_conclusion=true 时显示） -->
                        <div v-if="msg.result.need_conclusion && msg.result.final_answer" class="summary-section">
                          <h6>评估结论</h6>
                          <div class="markdown-body" v-html="renderMarkdown(msg.result.final_answer)"></div>
                        </div>
                      </div>
                      
                      <div v-if="msg.result.knowledgeReference && msg.result.knowledgeReference.length > 0" class="references-section">
                        <h6>参考资料</h6>
                        <ul>
                          <li v-for="(ref, idx) in msg.result.knowledgeReference" :key="idx">{{ ref }}</li>
                        </ul>
                      </div>
                      <div
                        v-if="msg.role === 'assistant' && msg.result.rawResults && msg.result.rawResults.length"
                        class="result-quick-actions"
                      >
                        <span class="quick-actions-label">继续操作</span>
                        <el-button size="small" round @click="quickTransform(msg, '用柱状图展示以上数据')">柱状图</el-button>
                        <el-button size="small" round @click="quickTransform(msg, '用折线图展示以上数据')">折线图</el-button>
                        <el-button size="small" round @click="quickTransform(msg, '用表格展示以上数据')">表格</el-button>
                        <el-button size="small" round @click="quickTransform(msg, '只看红方')">只看红方</el-button>
                        <el-button size="small" round @click="quickTransform(msg, '前 10 条')">前 10 条</el-button>
                      </div>
                    </div>
                    <!-- 失败原因与恢复动作：重试 / 澄清 / 去配置 -->
                    <div v-if="msg.errorInfo" class="evaluation-error-card">
                      <div class="evaluation-error-head">
                        <el-tag size="small" :type="errorTagType(msg.errorInfo)">
                          {{ errorCategoryLabel(msg.errorInfo) }}
                        </el-tag>
                        <strong>{{ msg.errorInfo.message }}</strong>
                      </div>
                      <p v-if="msg.errorInfo.hint" class="evaluation-error-hint">{{ msg.errorInfo.hint }}</p>
                      <div class="evaluation-error-actions">
                        <el-button
                          v-if="msg.errorInfo.action === 'retry' || msg.errorInfo.recoverable"
                          type="primary"
                          size="small"
                          @click="retryMessage(msg)"
                        >
                          重试
                        </el-button>
                        <el-button
                          v-else-if="msg.errorInfo.action === 'clarify'"
                          type="primary"
                          size="small"
                          @click="retryMessage(msg)"
                        >
                          已补充，重新发送
                        </el-button>
                        <el-button
                          v-if="msg.errorInfo.action === 'fix_config'"
                          size="small"
                          @click="goTo('/admin')"
                        >
                          去配置
                        </el-button>
                        <el-button
                          v-if="msg.errorInfo.detail"
                          size="small"
                          text
                          @click="msg.showErrorDetail = !msg.showErrorDetail"
                        >
                          {{ msg.showErrorDetail ? '收起详情' : '展开详情' }}
                        </el-button>
                      </div>
                      <pre v-if="msg.showErrorDetail" class="evaluation-error-detail">{{ msg.errorInfo.detail }}</pre>
                    </div>
                    <!-- MCP 参数补充：路由匹配到 MCP 工具但缺少必填参数时展示 -->
                    <div
                      v-if="msg.result?.type === 'clarification' && msg.result.clarification"
                      class="mcp-clarify"
                    >
                      <div class="mcp-clarify-title">
                        {{ msg.result.clarification.kind === 'mcp_arguments' ? '需要补充 MCP 参数' : '需要补充信息' }}
                      </div>
                      <div class="mcp-clarify-question">{{ msg.result.final_answer }}</div>
                      <div
                        v-for="field in msg.result.clarification.fields"
                        :key="field.name"
                        class="mcp-clarify-field"
                      >
                        <label>{{ field.label || field.name }}</label>
                        <el-date-picker
                          v-if="field.name === 'timeRanges'"
                          v-model="msg.clarifyValues[field.name]"
                          type="datetimerange"
                          value-format="YYYY-MM-DD HH:mm:ss"
                          range-separator="至"
                          start-placeholder="开始时间"
                          end-placeholder="结束时间"
                          style="width: 100%"
                        />
                        <el-select
                          v-else-if="field.options && field.options.length"
                          v-model="msg.clarifyValues[field.name]"
                          :placeholder="field.description || '请选择'"
                          style="width: 100%"
                        >
                          <el-option
                            v-for="option in field.options"
                            :key="typeof option === 'string' ? option : option.value"
                            :label="typeof option === 'string' ? option : option.label"
                            :value="typeof option === 'string' ? option : option.value"
                          />
                        </el-select>
                        <el-input
                          v-else
                          v-model="msg.clarifyValues[field.name]"
                          :placeholder="field.type === 'array' ? '多个值用逗号分隔' : (field.description || '请输入')"
                        />
                      </div>
                      <el-button type="primary" size="small" @click="submitMcpClarification(msg)">
                        提交并继续
                      </el-button>
                    </div>
                    <!-- 分析建议（2-3条） -->
                    <div v-if="msg.content" class="message-text markdown-body" v-html="renderMarkdown(msg.content)"></div>

                    <!-- 结果后的推荐追问：先出结果，再跳转动态本体展示 -->
                    <FollowupAnalysis
                      v-if="msg.role === 'assistant' && msg.result && followupContextOf(msg)"
                      :question="msg.question || followupContextOf(msg)?.question || ''"
                      :ontology-id="followupContextOf(msg)?.ontologyId || ''"
                      :side="followupContextOf(msg)?.side || 'red'"
                      :profile="followupContextOf(msg)?.profile || 'v1.2'"
                      :metric-keys="followupContextOf(msg)?.metricKeys || []"
                      :metric-options="followupContextOf(msg)?.metricOptions || []"
                      :dimensions="followupContextOf(msg)?.dimensions || {}"
                      @answer="onFollowupAnswer(msg, $event)"
                    />

                    <!-- 溯源 / 归因的对话式回答：先回答结果，再提供跳转动态本体 -->
                    <FollowupAnswer
                      v-if="msg.followup"
                      :mode="msg.followup.mode"
                      :detail="msg.followup.detail"
                      @jump="jumpToOntologyGraph(msg.followup)"
                    />

                    <!-- 路由自动调用 MCP 的结果展示 -->
                    <div
                      v-if="msg.role === 'assistant' && msg.result && (msg.result.mcpResult || msg.result.mcpText)"
                      class="mcp-answer"
                    >
                      <div class="mcp-answer-head">
                        <el-tag size="small" type="success" effect="light">{{ msg.result.mcpTool || 'MCP 工具' }}</el-tag>
                        <span class="mcp-answer-desc">{{ msg.result.mcpDescription || '评估路由自动调用' }}</span>
                      </div>
                      <McpResultView :data="msg.result.mcpResult" :text="msg.result.mcpText || ''" />
                    </div>

                    <!-- 地图显示提示 -->
                    <div v-if="msg.showMapPrompt" class="map-prompt">
                      <div class="map-prompt-text">
                        <span>检测到回复中包含地理信息，是否在地图上显示？</span>
                      </div>
                      <div class="map-prompt-actions">
                        <el-button size="small" type="primary" @click="msg.showMap = true; msg.showMapPrompt = false">显示地图</el-button>
                        <el-button size="small" @click="msg.showMapPrompt = false">不显示</el-button>
                      </div>
                    </div>
                    <GeoMap
                      v-if="msg.showMap && (msg.geoPoints && msg.geoPoints.length > 0 || msg.routes && msg.routes.length > 0 || msg.areas && msg.areas.length > 0 || msg.circles && msg.circles.length > 0)"
                      :points="msg.geoPoints || []"
                      :routes="msg.routes || []"
                      :areas="msg.areas || []"
                      :circles="msg.circles || []"
                    />
                  </div>
                </div>
                <!-- 评估分析 → 态势页面生成回执：跨模块导航后仍保留 -->
                <div v-if="showSituationTask" class="message assistant">
                  <div class="message-avatar">
                    <AssistantAvatar />
                  </div>
                  <div class="message-content">
                    <div class="situation-status-card" :class="situationTask?.status">
                      <template v-if="situationTask && situationTask.status === 'generating'">
                        <el-icon class="is-loading"><Loading /></el-icon>
                        <span>正在生成态势页面{{ situationTask.title ? `：${situationTask.title}` : '' }}…</span>
                      </template>
                      <template v-else-if="situationTask && situationTask.status === 'ready'">
                        <el-icon color="#059669"><CircleCheck /></el-icon>
                        <span>态势页面已生成：{{ situationTask.title || '未命名页面' }}</span>
                        <el-button type="primary" size="small" @click="openSituationPage(situationTask.pageId)">
                          <el-icon><FullScreen /></el-icon>打开态势页面
                        </el-button>
                      </template>
                      <template v-else>
                        <el-icon color="#dc2626"><WarningFilled /></el-icon>
                        <span>{{ situationTask?.error || '态势页面生成失败' }}</span>
                      </template>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
          <!-- 执行过程侧边栏 -->
          <div v-if="showExecutionPanel" class="execution-panel" :style="{ width: executionPanelWidth + 'px' }">
            <div class="resize-handle" @mousedown="startResize"></div>
            <div class="panel-header">
              <div class="panel-title-wrap">
                <span>系统执行过程</span>
                <el-tag v-if="activeExecutionSkillName" size="small" effect="plain">{{ activeExecutionSkillName }}</el-tag>
              </div>
              <el-icon class="panel-close" @click="showExecutionPanel = false" title="收起"><Close /></el-icon>
            </div>
            <div v-if="executionSteps.length" class="execution-progress">
              <div class="execution-progress-meta">
                <span>{{ completedExecutionCount }}/{{ executionSteps.length }} 个节点已完成</span>
                <span>{{ executionProgress }}%</span>
              </div>
              <el-progress :percentage="executionProgress" :show-text="false" :stroke-width="5" />
            </div>
            <div class="execution-content custom-scroll">
              <div v-if="executionSteps.length === 0 && !analyzing" class="empty-execution">
                <el-icon :size="32" color="#d1d5db"><Cpu /></el-icon>
                <p>暂无执行步骤</p>
              </div>
              <div v-else class="steps-list">
                <div
                  v-for="step in executionSteps"
                  :key="step.step"
                  :class="['inline-step', getStepStatusClass(step.status), { 'harness-step': step.harness }]"
                >
                  <div class="inline-step-header">
                    <span class="inline-step-icon">
                      <el-icon v-if="step.status === 'completed'"><CircleCheck /></el-icon>
                      <el-icon v-else-if="step.status === 'in_progress'"><Loading class="is-loading" /></el-icon>
                      <el-icon v-else-if="step.status === 'error'"><CircleClose /></el-icon>
                      <el-icon v-else><Clock /></el-icon>
                    </span>
                    <span class="inline-step-title">{{ formatStepTitle(step) }}</span>
                  </div>
                  <div v-if="step.harness" class="harness-feedback-line">
                    <el-tag :type="step.status === 'error' ? 'danger' : step.warning ? 'warning' : 'success'" size="small" effect="light">
                      {{ step.status === 'error' ? '自检未通过' : step.warning ? '需关注' : '自检通过' }}
                    </el-tag>
                  </div>
                  <div v-if="step.phase === 'dataset'" class="inline-step-meta">
                    <el-tag size="small" effect="plain">数据集 {{ step.sequence }}/{{ step.total }}</el-tag>
                    <span v-if="step.datasetName">{{ step.datasetName }}</span>
                    <span v-if="step.durationMs">{{ formatDuration(step.durationMs) }}</span>
                  </div>
                  <div class="inline-step-detail">{{ step.detail }}</div>
                  <details v-if="step.thinking" class="inline-step-thinking">
                    <summary>查看执行详情</summary>
                    <pre>{{ step.thinking }}</pre>
                  </details>
                </div>
              </div>
            </div>
          </div>
          <!-- 收起状态下的展开按钮：仅在发起过任务后出现，首页保持干净 -->
          <div
            v-else-if="executionSteps.length || analyzing"
            class="execution-panel-toggle"
            @click="showExecutionPanel = true"
            title="展开系统执行过程"
          >
            <el-icon><ArrowRight /></el-icon>
            <span class="toggle-text">执行过程</span>
          </div>
        </div>

        <!-- 底部输入区 -->
        <div class="input-area">
          <div class="input-wrapper">
            <el-input
              v-model="inputMessage"
              type="textarea"
              :rows="3"
              :placeholder="inputPlaceholder"
              @keydown="sendMessageOnEnter($event, sendMessage)"
            />
            <div class="input-actions">
              <el-tooltip :content="isListening ? '停止录音' : '语音输入'" placement="top">
                <el-button
                  circle
                  :type="isListening ? 'danger' : 'default'"
                  :icon="Microphone"
                  @click="toggleSpeech"
                />
              </el-tooltip>
              <el-button v-if="analyzing" type="danger" plain @click="stopAnalysis">
                <el-icon><CircleClose /></el-icon>
                取消运行
              </el-button>
              <el-button v-else type="primary" @click="sendMessage">
                <el-icon><Promotion /></el-icon>
                发送
              </el-button>
            </div>
          </div>
          
          <!-- 四模块切换卡片 -->
          <ToolSwitchBar />
        </div>
      </div>

      <!-- 数据源配置对话框 -->
      <el-dialog v-model="dataSourceDialogVisible" title="数据源配置" width="600px">
        <div class="data-source-list">
          <div
            v-for="ds in dataSources"
            :key="ds.id"
            :class="['ds-item', { active: ds.id === selectedDataSourceId }]"
            @click="selectDataSource(ds)"
          >
            <div class="ds-name">{{ ds.name }}</div>
            <div class="ds-meta">
              <el-tag size="small">{{ ds.type }}</el-tag>
              <el-tag :type="ds.status === 'available' ? 'success' : 'info'" size="small">
                {{ ds.status === 'available' ? '可用' : '不可用' }}
              </el-tag>
            </div>
          </div>
        </div>
        <template #footer>
          <el-button @click="dataSourceDialogVisible = false">取消</el-button>
          <el-button type="primary" @click="confirmDataSource">确定</el-button>
        </template>
      </el-dialog>

      <el-drawer
        v-model="skillLibraryVisible"
        title="评估 Skills 库"
        direction="rtl"
        size="min(1120px, 96vw)"
        class="skill-library-drawer"
      >
        <SkillsLibrary
          v-if="skillLibraryVisible"
          :data-source-id="selectedDataSourceId || ''"
          @select="selectSkillFromLibrary"
          @loaded="syncSkillsFromLibrary"
          @deleted="onSkillDeleted"
        />
      </el-drawer>
      <SkillMarkdownDialog
        v-model="skillMarkdownVisible"
        :skill="selectedSkill"
        @saved="handleSkillMarkdownSaved"
      />
      <!-- 多轮评估产物选择：确认后由 onGenerateSituation 发起生成 -->
      <SituationArtifactDialog
        v-model="situationDialogVisible"
        :rounds="artifactRounds"
        :loading="situationSheetLoading"
        @confirm="onGenerateSituation"
      />

    </div>
  </Layout>
</template>

<script setup lang="ts">
import { computed, reactive, ref, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { useSpeechRecognition } from '@/composables/useSpeechRecognition'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Collection,
  Box,
  Document,
  Setting,
  Promotion,
  CircleCheck,
  CircleClose,
  Clock,
  Loading,
  Cpu,
  Grid,
  MagicStick,
  Plus,
  Delete,
  Search,
  ArrowRight,
  Microphone,
  MapLocation,
  FullScreen,
  WarningFilled
} from '@element-plus/icons-vue'
import Layout from '@/components/Layout.vue'
import AssistantAvatar from '@/components/AssistantAvatar.vue'
import ToolSwitchBar from '@/components/ToolSwitchBar.vue'
import SkillsLibrary from '@/pages/SkillsLibrary.vue'
import SkillMarkdownDialog from '@/components/evaluation/SkillMarkdownDialog.vue'
import SituationArtifactDialog from '@/components/evaluation/SituationArtifactDialog.vue'
import FollowupAnalysis from '@/components/evaluation/FollowupAnalysis.vue'
import FollowupAnswer from '@/components/evaluation/FollowupAnswer.vue'
import McpResultView from '@/components/evaluation/McpResultView.vue'
import GeoMap from '@/components/GeoMap.vue'
import { processMapData, extractGeoFromResults } from '@/composables/useMapPrompt'
import { stripMapAnnotationBlock } from '@/utils/mapAnnotationParser'
import { renderMarkdown } from '@/utils/markdown'
import {
  hasUsableArtifacts,
  type EvaluationArtifactPayload,
  type EvaluationArtifactRound,
} from '@/utils/evaluationArtifacts'
import { useInteractiveStore } from '@/stores/interactive'
import api from '@/services/api'
import {
  cancelSkillExecution,
  listEvaluationSkills,
  preflightEvaluationSkill,
  recommendEvaluationSkills
} from '@/services/evaluationSkills'
import type { EvaluationSkill } from '@/types/evaluationSkill'
import { sendMessageOnEnter } from '@/utils/messageInput'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, PieChart, LineChart, RadarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent, TitleComponent } from 'echarts/components'
use([CanvasRenderer, BarChart, PieChart, LineChart, RadarChart, GridComponent, TooltipComponent, LegendComponent, TitleComponent] as any)

const router = useRouter()
const route = useRoute()
const interactiveStore = useInteractiveStore()

// ── 语音识别 ──
const { isListening, isSupported: speechSupported, start: startSpeech, stop: stopSpeech } = useSpeechRecognition()

const toggleSpeech = () => {
  if (isListening.value) {
    const text = stopSpeech()
    if (text.trim()) inputMessage.value = (inputMessage.value + ' ' + text).trim()
  } else {
    if (!speechSupported.value) {
      ElMessage.warning('当前浏览器不支持语音识别，请使用 Chrome 或 Edge')
      return
    }
    startSpeech()
  }
}

// localStorage 持久化 key（仅保留 session_id）
const LS_SESSION_ID = 'solution_session_id'

// 状态
const inputMessage = ref('')
const analyzing = ref(false)
const messages = ref<Array<any>>([])
const historyList = ref<Array<any>>([])
const searchQuery = ref('')
const filteredHistoryList = computed(() => {
  if (!searchQuery.value.trim()) return historyList.value
  return historyList.value.filter(item =>
    item.title.toLowerCase().includes(searchQuery.value.toLowerCase())
  )
})
const sessionMessages = ref<Record<string, Array<any>>>({})
const sessionId = ref(localStorage.getItem(LS_SESSION_ID) || '')
let _newSessionPending = false  // 防止新会话创建期间发送消息到旧会话

console.log('[SolutionEvaluation] component loaded')

/**
 * 判断结果卡中是否已经渲染了综合结论。
 *
 * 结果卡里的结论与正文（msg.content）取自同一份 final_answer，
 * 两者同时展示会让同一个问题返回两段内容相同、仅样式不同的结论。
 */
function resultCardHasConclusion(result: any): boolean {
  if (!result) return false
  // Skill 结果卡固定渲染综合评估结论
  if (result.type === 'skill') return true
  // 其余结果卡仅在需要结论且存在文案时渲染结论区
  if (['air_superiority', 'combat_effectiveness', 'general', 'data_query'].includes(result.type)) {
    return Boolean(result.need_conclusion && result.final_answer)
  }
  return false
}

const dataSources = ref<Array<any>>([])
const selectedDataSourceId = ref<string | null>(null)
const selectedDataSourceName = ref<string>('')
const evaluationSkills = ref<EvaluationSkill[]>([])
const selectedSkillId = ref<string>('')
const skillLibraryVisible = ref(false)
const skillMarkdownVisible = ref(false)
const dataSourceDialogVisible = ref(false)
// 执行过程默认收起，发起任务后再自动展开
const showExecutionPanel = ref(false)
const chartViewMode = ref('chart')
const executionPanelWidth = ref(460)
const isResizing = ref(false)
const executionSteps = ref<Array<any>>([])
const skillRecommendations = ref<EvaluationSkill[]>([])
const recommendationLoading = ref(false)
const activeRunId = ref('')
let skillCatalogRequestSequence = 0
let recommendationRequestSequence = 0
let recommendationTimer: ReturnType<typeof setTimeout> | null = null
let recommendationAbortController: AbortController | null = null
let activeAbortController: AbortController | null = null
let cancelRequested = false

// ── 评估产物 → 态势页面 ──
// 顶部按钮打开多轮产物选择弹窗，选中内容统一合并为一次生成请求
const situationDialogVisible = ref(false)
// 态势页面生成任务存放在全局 store 中，离开评估页再返回仍能恢复
const situationTask = computed(() => interactiveStore.situationTask)
const showSituationTask = computed(
  () => !!situationTask.value && situationTask.value.evaluationSessionId === sessionId.value,
)
const situationSheetLoading = computed(
  () => situationTask.value?.status === 'generating',
)

/**
 * 当前会话的多轮评估产物（按 assistant 消息出现顺序编号）。
 * 历史会话恢复后同样适用：服务端 turns 已带回 result / question / skillId / databaseId。
 */
const artifactRounds = computed<EvaluationArtifactRound[]>(() => {
  const rounds: EvaluationArtifactRound[] = []
  messages.value.forEach((msg: any) => {
    if (msg?.role !== 'assistant' || !msg?.result) return
    const skillName = String(
      msg.result?.skill?.name
      || evaluationSkills.value.find(skill => skill.id === msg.skillId)?.name
      || ''
    )
    rounds.push({
      roundIndex: rounds.length + 1,
      question: String(msg.question || ''),
      context: {
        question: String(msg.question || ''),
        dataSourceId: String(msg.databaseId || ''),
        dataSourceName: String(msg.databaseName || ''),
        sourceSessionId: sessionId.value,
        skillId: String(msg.skillId || ''),
        skillName,
      },
      result: msg.result,
    })
  })
  return rounds
})

/** 是否至少有一轮存在可用产物，决定顶部入口是否可点 */
const hasArtifactRounds = computed(
  () => artifactRounds.value.some(round => hasUsableArtifacts(round.result)),
)

/** 顶部入口按钮的悬停提示 */
const situationEntryTitle = computed(() => {
  if (situationSheetLoading.value) return '已有态势页面正在生成，请稍候'
  if (!hasArtifactRounds.value) return '当前会话还没有可用于态势页面的评估产物'
  return '从多轮评估产物中选择内容生成态势页面'
})

/** 打开已生成的态势页面（点击卡片按钮才跳转） */
function openSituationPage(pid?: string) {
  if (!pid) return
  router.push({ path: '/interactive', query: { pageId: pid } })
}

/**
 * 确认生成：清空 ipage 旧会话上下文 → 发起生成。
 * 不自动跳转；任务状态记录在全局 store 中，离开评估页再返回仍能恢复回执。
 */
async function onGenerateSituation(payload: EvaluationArtifactPayload) {
  if (situationSheetLoading.value) return
  if (interactiveStore.status === 'generating') {
    ElMessage.info('已有态势页面正在生成，请稍候')
    return
  }
  situationDialogVisible.value = false
  interactiveStore.startSituationTask({
    evaluationSessionId: sessionId.value,
    title: payload.title || '态势页面',
  })
  scrollToBottom()
  try {
    // 丢弃上一轮 ipage 状态（不删除服务端旧任务），确保本次生成独立页面
    interactiveStore.resetRound()
    interactiveStore.messages.splice(0)
    interactiveStore.sessionId = ''
    await interactiveStore.generate(
      payload.question || '基于评估分析结果生成态势页面',
      {
        source: 'evaluation',
        dataSourceId: payload.dataSourceId,
        artifacts: payload,
      },
    )
    // store 内部已在 POST 返回和 SSE 结束时同步任务；这里兜底处理同步失败
    const task = interactiveStore.situationTask
    if (!task) return
    if (interactiveStore.pageId && !task.pageId) {
      interactiveStore.updateSituationTask({ pageId: interactiveStore.pageId })
    }
    if (interactiveStore.status === 'failed') {
      interactiveStore.updateSituationTask({
        status: 'failed',
        error: interactiveStore.errorMsg || '态势页面生成失败',
      })
    } else if (!interactiveStore.pageId) {
      interactiveStore.updateSituationTask({
        status: 'failed',
        error: '未获取到态势页面 ID，请稍后重试',
      })
    }
  } catch (error: any) {
    interactiveStore.updateSituationTask({
      status: 'failed',
      error: error?.serverMessage || error?.message || '态势页面生成请求失败',
    })
  }
}

const selectedSkill = computed(() =>
  evaluationSkills.value.find(skill => skill.id === selectedSkillId.value) || null
)

const builtInSkills = computed(() =>
  evaluationSkills.value.filter(skill => skill.source === 'builtin')
)

const customSkills = computed(() =>
  evaluationSkills.value.filter(skill => skill.source === 'custom')
)

const activeExecutionSkillName = computed(() => {
  const tracedSkill = executionSteps.value.find(step => step.skillName)?.skillName
  return tracedSkill || selectedSkill.value?.name || ''
})

const completedExecutionCount = computed(() =>
  executionSteps.value.filter(step => step.status === 'completed').length
)

const executionProgress = computed(() => {
  if (!executionSteps.value.length) return 0
  const explicitProgress = executionSteps.value
    .map(step => Number(step.progress) || 0)
    .filter(progress => progress > 0)
  if (explicitProgress.length) return Math.min(100, Math.max(...explicitProgress))
  return Math.round((completedExecutionCount.value / executionSteps.value.length) * 100)
})

// 拖拽调整面板宽度
const startResize = (e: MouseEvent) => {
  isResizing.value = true
  const startX = e.clientX
  const startWidth = executionPanelWidth.value
  const onMouseMove = (ev: MouseEvent) => {
    if (!isResizing.value) return
    const delta = startX - ev.clientX
    executionPanelWidth.value = Math.min(700, Math.max(300, startWidth + delta))
  }
  const onMouseUp = () => {
    isResizing.value = false
    document.removeEventListener('mousemove', onMouseMove)
    document.removeEventListener('mouseup', onMouseUp)
    document.body.style.cursor = ''
    document.body.style.userSelect = ''
  }
  document.addEventListener('mousemove', onMouseMove)
  document.addEventListener('mouseup', onMouseUp)
  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
}

// 持久化辅助函数（仅保存 session_id）
const persistState = () => {
  localStorage.setItem(LS_SESSION_ID, sessionId.value)
}

// 制空权与装备杀伤链分析示例
const airSuperiorityExamples = [
  {
    text: '分析A区域的红蓝双方制空权优势对比',
    desc: '区域空中优势对比分析',
    icon: 'Aim',
    color: '#3b82f6'
  },
  {
    text: '评估B区域的空中优势情况',
    desc: '区域制空能力评估',
    icon: 'Guide',
    color: '#ef4444'
  },
  {
    text: '查询J-20的杀伤链事件明细',
    desc: '按装备查询杀伤链事件明细',
    icon: 'DataAnalysis',
    color: '#8b5cf6'
  }
]

// 指标计算示例
const indicatorExamples = [
  {
    text: '计算本月任务完成率指标',
    desc: '任务完成率统计分析',
    icon: 'DataAnalysis',
    color: '#10b981'
  },
  {
    text: '查询各区域作战效能指标',
    desc: '区域效能指标分布查询',
    icon: 'Histogram',
    color: '#f59e0b'
  },
  {
    text: '统计武器系统作战成功率',
    desc: '武器系统效能统计',
    icon: 'Coin',
    color: '#ec4899'
  }
]

const allSuggestions = [
  ...airSuperiorityExamples,
  ...indicatorExamples
]

const displaySuggestions = computed(() => {
  if (!selectedSkill.value?.recommendedQuestions?.length) return allSuggestions
  const colors = ['#2563eb', '#7c3aed', '#0891b2']
  return selectedSkill.value.recommendedQuestions.map((text, index) => ({
    text,
    desc: `使用「${selectedSkill.value?.name}」按既定数据集顺序执行`,
    icon: 'MagicStick',
    color: colors[index % colors.length]
  }))
})

const inputPlaceholder = computed(() => selectedSkill.value
  ? `输入要交给「${selectedSkill.value.name}」的评估需求...`
  : '输入您的评估需求，如：分析XXX区域的红蓝双方制空权优势对比...'
)

// 导航
const goTo = (path: string) => {
  router.push(path)
}

// 选择推荐问题
const selectQuestion = (question: string) => {
  inputMessage.value = question
  sendMessage()
}

// 选择数据源
const selectDataSource = (ds: any) => {
  selectedDataSourceId.value = ds.id
  selectedDataSourceName.value = ds.name || ''
}

const refreshSkillsForDataSource = async (dataSourceId: string, notify = false) => {
  if (!dataSourceId) return
  const requestSequence = ++skillCatalogRequestSequence
  try {
    const catalog = await listEvaluationSkills({ dataSourceId })
    if (requestSequence !== skillCatalogRequestSequence) return
    evaluationSkills.value = catalog.skills
    if (selectedSkillId.value && !catalog.skills.some(skill => skill.id === selectedSkillId.value)) {
      selectedSkillId.value = ''
      executionSteps.value = []
      return
    }
    const activeSkill = catalog.skills.find(skill => skill.id === selectedSkillId.value)
    const availability = activeSkill?.availability
    if (notify && availability?.totalSteps && !availability.complete) {
      if (availability.runtimeSelectable) {
        ElMessage.info(`「${activeSkill?.name}」将根据当前数据源的真实表结构动态适配`)
      } else {
        ElMessage.warning(
          `「${activeSkill?.name}」在当前数据源仅匹配 ${availability.matchedSteps}/${availability.totalSteps} 个步骤，请在 Skills 库中检查数据集绑定`
        )
      }
    }
  } catch (error: any) {
    if (requestSequence !== skillCatalogRequestSequence) return
    ElMessage.warning(error?.serverMessage || '切换数据源后未能刷新 Skill 可用性')
  }
}

// 下拉框切换数据源时同步名称和 Skill 数据集适用性
const onDataSourceChange = (val: string) => {
  const found = dataSources.value.find((ds: any) => ds.id === val)
  selectedDataSourceName.value = found?.name || ''
  refreshSkillsForDataSource(val, true)
}

const onSkillChange = (skillId: string) => {
  executionSteps.value = []
  invalidateSkillRecommendations()
  if (skillId) {
    const skill = evaluationSkills.value.find(item => item.id === skillId)
    if (skill) ElMessage.success(`已选择 Skill：${skill.name}`)
  }
}

const invalidateSkillRecommendations = (clearResults = true) => {
  recommendationRequestSequence += 1
  if (recommendationTimer) {
    clearTimeout(recommendationTimer)
    recommendationTimer = null
  }
  recommendationAbortController?.abort()
  recommendationAbortController = null
  recommendationLoading.value = false
  if (clearResults) skillRecommendations.value = []
  return recommendationRequestSequence
}

const isRecommendationCancellation = (error: unknown) => {
  const candidate = error as { code?: string; name?: string }
  return candidate?.code === 'ERR_CANCELED'
    || candidate?.name === 'CanceledError'
    || candidate?.name === 'AbortError'
}

const loadSkillRecommendations = async (
  query: string,
  dataSourceId: string,
  requestSequence: number
) => {
  const normalized = query.trim()
  if (
    normalized.length < 2
    || selectedSkillId.value
    || analyzing.value
    || requestSequence !== recommendationRequestSequence
  ) return

  const controller = new AbortController()
  recommendationAbortController = controller
  recommendationLoading.value = true
  try {
    const recommendations = await recommendEvaluationSkills({
      query: normalized,
      limit: 3,
      dataSourceId: dataSourceId || undefined,
      signal: controller.signal
    })
    if (
      requestSequence !== recommendationRequestSequence
      || controller.signal.aborted
      || inputMessage.value.trim() !== normalized
      || (selectedDataSourceId.value || '') !== dataSourceId
      || selectedSkillId.value
      || analyzing.value
    ) return
    skillRecommendations.value = recommendations
  } catch (error) {
    if (requestSequence === recommendationRequestSequence) {
      skillRecommendations.value = []
      if (!isRecommendationCancellation(error)) {
        console.warn('Skill recommendation failed:', error)
      }
    }
  } finally {
    if (requestSequence === recommendationRequestSequence) {
      recommendationLoading.value = false
      if (recommendationAbortController === controller) {
        recommendationAbortController = null
      }
    }
  }
}

const selectRecommendedSkill = (skill: EvaluationSkill) => {
  invalidateSkillRecommendations()
  if (!evaluationSkills.value.some(item => item.id === skill.id)) {
    evaluationSkills.value.push(skill)
  }
  selectedSkillId.value = skill.id
  executionSteps.value = []
  const availability = skill.availability
  ElMessage.success(
    availability?.runtimeSelectable && !availability.complete
      ? `已采用推荐 Skill：${skill.name}（运行时按当前数据源动态适配）`
      : availability?.totalSteps
      ? `已采用推荐 Skill：${skill.name}（数据完整度 ${availability.matchedSteps}/${availability.totalSteps}）`
      : `已采用推荐 Skill：${skill.name}`
  )
}

watch(
  [inputMessage, selectedDataSourceId, selectedSkillId, analyzing],
  ([query, dataSourceId, skillId, isAnalyzing]) => {
    const requestSequence = invalidateSkillRecommendations()
    const normalized = query.trim()
    if (normalized.length < 2 || skillId || isAnalyzing) return
    recommendationTimer = setTimeout(() => {
      recommendationTimer = null
      loadSkillRecommendations(normalized, dataSourceId || '', requestSequence)
    }, 450)
  }
)

onBeforeUnmount(() => {
  invalidateSkillRecommendations()
})

const openSkillLibrary = () => {
  skillLibraryVisible.value = true
}

const selectSkillFromLibrary = (skill: EvaluationSkill) => {
  if (!evaluationSkills.value.some(item => item.id === skill.id)) {
    evaluationSkills.value.push(skill)
  }
  selectedSkillId.value = skill.id
  skillLibraryVisible.value = false
  if (!inputMessage.value.trim() && skill.recommendedQuestions[0]) {
    inputMessage.value = skill.recommendedQuestions[0]
  }
  onSkillChange(skill.id)
}

const syncSkillsFromLibrary = (skills: EvaluationSkill[]) => {
  evaluationSkills.value = skills
  if (selectedSkillId.value && !skills.some(skill => skill.id === selectedSkillId.value)) {
    selectedSkillId.value = ''
    executionSteps.value = []
  }
}

const handleSkillMarkdownSaved = async (skillId: string) => {
  if (selectedDataSourceId.value) {
    await refreshSkillsForDataSource(selectedDataSourceId.value)
    return
  }
  try {
    const catalog = await listEvaluationSkills()
    evaluationSkills.value = catalog.skills
    if (!catalog.skills.some(skill => skill.id === skillId)) {
      selectedSkillId.value = ''
      skillMarkdownVisible.value = false
    }
  } catch (error: any) {
    ElMessage.warning(error?.serverMessage || 'SKILL.md 已保存，但技能列表刷新失败')
  }
}

const onSkillDeleted = (skillId: string) => {
  if (selectedSkillId.value !== skillId) return
  selectedSkillId.value = ''
  executionSteps.value = []
}

const confirmDataSource = () => {
  dataSourceDialogVisible.value = false
  ElMessage.success('数据源已更新')
  if (selectedDataSourceId.value) {
    refreshSkillsForDataSource(selectedDataSourceId.value, true)
  }
}

const showDataSourceDialog = () => {
  dataSourceDialogVisible.value = true
}

// 获取步骤状态类名
const getStepStatusClass = (status: string) => {
  const statusMap: Record<string, string> = {
    'completed': 'completed',
    'in_progress': 'in-progress',
    'pending': 'pending',
    'error': 'error',
    'skipped': 'skipped'
  }
  return statusMap[status] || 'pending'
}

const formatStepTitle = (step: any) => {
  if (step.harness) return step.description
  if (step.phase === 'dataset') {
    return `Skill ${step.sequence}/${step.total} · ${step.description}`
  }
  if (step.phase) return step.description
  return `步骤 ${step.step}: ${step.description}`
}

const formatDuration = (durationMs: number) => {
  if (!durationMs) return ''
  if (durationMs < 1000) return `${durationMs} ms`
  return `${(durationMs / 1000).toFixed(durationMs < 10000 ? 1 : 0)} 秒`
}

const getResultStatusType = (status: string) => {
  const types: Record<string, 'success' | 'warning' | 'danger' | 'info'> = {
    completed: 'success',
    skipped: 'warning',
    error: 'danger'
  }
  return types[status] || 'info'
}

const getResultStatusText = (status: string) => {
  const labels: Record<string, string> = {
    completed: '查询完成',
    skipped: '已跳过',
    error: '执行失败'
  }
  return labels[status] || status
}

const getSkillOverallType = (status: string) => {
  const types: Record<string, 'success' | 'warning' | 'danger' | 'info'> = {
    completed: 'success',
    partial: 'warning',
    error: 'danger'
  }
  return types[status] || 'info'
}

const getSkillOverallText = (status: string) => {
  const labels: Record<string, string> = {
    completed: '全部完成',
    partial: '部分完成',
    error: '执行失败'
  }
  return labels[status] || '执行结束'
}

// 将 rows 统一转为二维数组格式（兼容对象/{col:val} 和数组/[val] 两种后端返回）
const normalizeRows = (columns: any[], rows: any[]): any[][] => {
  if (!rows || rows.length === 0) return []
  const first = rows[0]
  // 首行是数组 → 已经是二维数组格式
  if (Array.isArray(first)) return rows
  // 首行是对象 → 按 columns 顺序提取值转为数组
  return rows.map((r: any) => columns.map((col: string) => r[col]))
}

// 行列数据转可读文本
const formatRowsAsText = (columns: any[], rows: any[]) => {
  if (!columns || !rows || rows.length === 0) return ''
  const arr = normalizeRows(columns, rows)
  const lines = arr.map((row: any) => columns.map((col, i) => `${col}=${row[i]}`).join('，'))
  return lines.map((line, i) => `${i + 1}. ${line}`).join('\n')
}

// 根据 chartConfig + 全量 rawResults 构建 ECharts option
const buildChartOption = (chartConfig: any, rawResults: any[]): any => {
  if (!chartConfig || !rawResults || rawResults.length === 0) return undefined
  let vizType = chartConfig.vizType || 'bar'
  const xAxisField = chartConfig.xAxis || Object.keys(rawResults[0])[0]
  const yAxisFields = chartConfig.yAxis && chartConfig.yAxis.length > 0
    ? chartConfig.yAxis
    : Object.keys(rawResults[0]).slice(1)

  if (vizType === 'table') return undefined

  const categories = rawResults.map((r: any) => String(r[xAxisField] ?? ''))

  // 雷达图：yAxis 数值列作雷达维度，每一行作一个系列；数值维度不足 2 个时降级柱状图
  if (vizType === 'radar') {
    const radarFields = yAxisFields.filter((field: string) =>
      rawResults.some((r: any) => r[field] !== null && r[field] !== undefined && !isNaN(Number(r[field])))
    )
    if (radarFields.length < 2) {
      vizType = 'bar'
    } else {
      return {
        title: { text: chartConfig.chartTitle || '', left: 'center', textStyle: { fontSize: 14 } },
        tooltip: { trigger: 'item' },
        legend: { data: categories, top: 30 },
        radar: {
          indicator: radarFields.map((field: string) => ({ name: field })),
          radius: '60%',
          center: ['50%', '55%'],
          axisName: { fontSize: 11.5 }
        },
        series: [{
          type: 'radar',
          data: rawResults.map((r: any) => ({
            name: String(r[xAxisField] ?? ''),
            value: radarFields.map((field: string) => Number(r[field]) || 0)
          })),
          areaStyle: { opacity: 0.15 }
        }]
      }
    }
  }

  if (vizType === 'pie') {
    const firstY = yAxisFields[0]
    return {
      title: { text: chartConfig.chartTitle || '', left: 'center', textStyle: { fontSize: 14 } },
      tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
      legend: { orient: 'vertical', left: 'left', top: 30 },
      series: [{
        type: 'pie',
        radius: ['40%', '65%'],
        center: ['55%', '55%'],
        data: rawResults.map((r: any) => ({
          name: String(r[xAxisField] ?? ''),
          value: Number(r[firstY]) || 0
        })),
        itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 }
      }]
    }
  }

  // 柱状图 / 折线图
  const series = yAxisFields.map((field: string) => ({
    name: field,
    type: vizType,
    data: rawResults.map((r: any) => Number(r[field]) || 0),
    barMaxWidth: 40,
    smooth: vizType === 'line'
  }))

  return {
    title: { text: chartConfig.chartTitle || '', left: 'center', textStyle: { fontSize: 14 } },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { data: yAxisFields, top: 30 },
    grid: { left: '3%', right: '4%', bottom: '3%', top: 60, containLabel: true },
    xAxis: { type: 'category', data: categories, axisLabel: { rotate: categories.length > 6 ? 30 : 0 } },
    yAxis: { type: 'value' },
    series
  }
}

// 发送消息 - 使用 fetch API 实现流式读取
const stopAnalysis = async () => {
  if (!analyzing.value) return
  cancelRequested = true
  const runId = activeRunId.value
  if (runId) {
    try {
      const result = await cancelSkillExecution(runId)
      ElMessage.info(result.message || '已提交取消请求')
    } catch (error: any) {
      ElMessage.warning(error?.serverMessage || '服务端取消请求未确认，正在断开当前连接')
    }
  }
  activeAbortController?.abort()
}

// 追问所需的评估口径：优先用本轮确认结果；历史会话从 result.ontology 还原
const followupContextOf = (msg: any) => {
  const literal = msg?.ontologyContext
  if (literal?.metricKeys?.length) {
    return { ...literal, ontologyId: literal.ontologyId || msg?.ontologyId || '' }
  }
  const onto = msg?.result?.ontology
  if (!onto?.id || !(onto.metricKeys || []).length) return null
  const names = String(onto.metricName || '').split(/[、,，]/).filter(Boolean)
  const metricOptions = (onto.metricKeys || []).map((key: string, index: number) => ({
    key,
    name: names[index] || key
  }))
  return {
    question: msg?.question || '',
    ontologyId: onto.id,
    metricKeys: onto.metricKeys,
    metricOptions,
    dimensions: onto.dimensions || {},
    profile: onto.profile || 'v1.2',
    side: onto.side || 'red'
  }
}

// 溯源 / 归因：把结果作为一条新的 assistant 消息追加到对话里，先回答再给跳转
const onFollowupAnswer = (sourceMsg: any, payload: any) => {
  const context = followupContextOf(sourceMsg) || {}
  const answerMessage: any = reactive({
    role: 'assistant',
    content: '',
    querying: false,
    result: null,
    followup: {
      mode: payload.mode,
      detail: payload.detail,
      question: sourceMsg?.question || context.question || '',
      ontologyId: context.ontologyId || sourceMsg?.ontologyId || '',
      dimensions: context.dimensions || {}
    }
  })
  messages.value.push(answerMessage)
  setTimeout(() => scrollToBottom(), 60)
}

// 跳转动态本体：把本次关注节点/关系写入 sessionStorage，由图谱页高亮展示
const jumpToOntologyGraph = (followup: any) => {
  const detail = followup?.detail
  const mode = followup?.mode
  if (!detail || !mode || !followup?.ontologyId) return
  const title = mode === 'trace'
    ? `数据溯源 · ${detail.metric?.name || ''}`
    : '归因分析 · 制空权指数'
  const payload = {
    ontologyId: followup.ontologyId,
    mode,
    title,
    question: followup.question || '',
    nodeIds: detail.nodeIds || [],
    edgePairs: detail.edgePairs || [],
    focusTypes: detail.focusTypes || [],
    detail,
    dimensions: followup.dimensions || {}
  }
  try {
    sessionStorage.setItem('ontology-focus', JSON.stringify(payload))
  } catch {
    ElMessage.error('无法保存图谱高亮数据')
    return
  }
  router.push(`/ontology-graph/${followup.ontologyId}?mode=${mode}`)
}

const runSend = async (query: string, clarificationPayload?: any) => {
  if (_newSessionPending) {
    ElMessage.warning('正在创建新会话，请稍候')
    return
  }
  if (!query) {
    ElMessage.warning('请输入评估需求')
    return
  }
  if (selectedSkillId.value && !selectedDataSourceId.value) {
    ElMessage.warning('调用 Skill 前请先选择数据源')
    return
  }

  if (selectedSkillId.value && selectedDataSourceId.value) {
    try {
      const preflight = await preflightEvaluationSkill(
        selectedSkillId.value,
        selectedDataSourceId.value
      )
      if (!preflight.runnable) {
        const matched = preflight.availability?.matchedSteps || 0
        const total = preflight.availability?.totalSteps || selectedSkill.value?.steps.length || 0
        if (!matched) {
          ElMessage.error('运行前检查未找到任何可执行数据集，请先在 Skills 库修复绑定')
          return
        }
        try {
          await ElMessageBox.confirm(
            `运行前检查仅有 ${matched}/${total} 个步骤准备就绪，是否继续执行并明确标注缺失证据？`,
            'Skill 部分可用',
            {
              confirmButtonText: '继续运行',
              cancelButtonText: '返回检查',
              type: 'warning'
            }
          )
        } catch {
          return
        }
      }
    } catch (error: any) {
      ElMessage.error(error?.serverMessage || '运行前检查失败，请检查数据源状态')
      return
    }
  }

  // 新一轮评估开始：清理已完成的态势页面回执；仍在生成中的任务保留
  if (interactiveStore.situationTask?.status !== 'generating') {
    interactiveStore.clearSituationTask()
  }
  invalidateSkillRecommendations()
  inputMessage.value = ''
  // 口径确认前不展开「系统执行过程」，确认后才真正发起计算
  showExecutionPanel.value = false
  cancelRequested = false
  activeRunId.value = ''
  executionSteps.value = []
  
  // 添加用户消息
  messages.value.push({
    role: 'user',
    content: clarificationPayload?.summary || query
  })
  
  // 添加AI等待消息
  // 必须用 reactive 包装后再入数组：流式过程中会直接给这个对象赋值（result/content 等），
  // 若入数组的是原始对象，赋值不会触发数组元素代理的依赖更新，
  // 依赖 messages 的 computed（如多轮态势产物 artifactRounds）会一直停留在旧值，
  // 表现为「两轮对话时生成态势页面只出现第一轮」。
  const aiMessage: any = reactive({
    role: 'assistant',
    content: '',
    querying: false,
    result: null,
    executionSteps: [] as any[],
    skillId: selectedSkillId.value,
    databaseId: selectedDataSourceId.value || '',
    databaseName: selectedDataSourceName.value,
    question: query,
    clarifyValues: {} as Record<string, any>,
    errorInfo: null as any,
    showErrorDetail: false
  })
  messages.value.push(aiMessage)

  analyzing.value = true
  aiMessage.querying = true
  showExecutionPanel.value = true
  
  try {
    // 使用 fetch API 进行流式请求
    activeAbortController = new AbortController()
    const token = localStorage.getItem('token')
    const requestHeaders: Record<string, string> = {
      'Content-Type': 'application/json',
      'X-User-Id': localStorage.getItem('skill_user_id') || 'local-admin',
      'X-User-Role': localStorage.getItem('skill_user_role') || 'admin'
    }
    const teamIds = localStorage.getItem('skill_team_ids')
    if (teamIds) requestHeaders['X-Team-Ids'] = teamIds
    if (token) requestHeaders.Authorization = `Bearer ${token}`
    const response = await fetch('/api/evaluation/analyze/stream', {
      method: 'POST',
      headers: requestHeaders,
      signal: activeAbortController.signal,
      body: JSON.stringify({
        query: query,
        session_id: sessionId.value || undefined,
        dataSourceId: selectedDataSourceId.value || '',
        database_name: selectedDataSourceName.value,
        skillId: selectedSkillId.value || null,
        clarification: clarificationPayload?.clarification || undefined
      })
    })
    
    if (!response.ok) {
      const errorBody = await response.json().catch(() => ({}))
      throw new Error(errorBody.detail || `请求失败（HTTP ${response.status}）`)
    }
    
    // 获取 reader
    const reader = response.body?.getReader()
    if (!reader) {
      throw new Error('无法获取响应流')
    }
    
    const decoder = new TextDecoder()
    let buffer = ''

    const persistCompletedRun = (incomingSessionId: string) => {
      // 后端返回的 session_id 是实际落库的 ID（已规范化为 32 位），以它为准，
      // 避免本地存着带连字符的旧 ID 与历史记录列表中的 ID 不一致。
      sessionId.value = incomingSessionId
      aiMessage.executionSteps = executionSteps.value.map(step => ({ ...step }))
      // 路由可能自动执行 Skill：优先记录实际执行的 Skill，而不是用户未选择时的空值
      const executedSkillId = String(
        aiMessage.result?.executedSkillId || selectedSkillId.value || ''
      )
      aiMessage.skillId = executedSkillId
      aiMessage.databaseId = selectedDataSourceId.value || ''
      aiMessage.databaseName = selectedDataSourceName.value
      sessionMessages.value[incomingSessionId] = JSON.parse(JSON.stringify(messages.value))
      saveHistory(incomingSessionId, query, executedSkillId)
      persistState()
    }

    const handleStreamData = (data: any) => {
      if (data.runId) activeRunId.value = data.runId
      if (data.type === 'step') {
        const step = data.step
        const existingIndex = executionSteps.value.findIndex(item => item.step === step.step)
        if (existingIndex >= 0) {
          executionSteps.value.splice(existingIndex, 1, step)
        } else {
          executionSteps.value.push(step)
        }
        aiMessage.executionSteps = executionSteps.value.map(item => ({ ...item }))
        // 等待态由 querying 驱动，流式步骤期间不再写入占位文案
        scrollExecutionPanelToBottom()
        return
      }

      if (data.type === 'result') {
        const result = data.result || {}
        aiMessage.querying = false
        aiMessage.errorInfo = null
        const answerText = result.final_answer || result.summary || result.answer || '分析完成'
        // 结果卡已经包含综合结论时，正文不再重复显示同一段内容。
        aiMessage.content = result.need_conclusion === false || resultCardHasConclusion(result)
          ? ''
          : stripMapAnnotationBlock(answerText)
        aiMessage.result = result
        // MCP 参数补充：为每个必填字段准备表单值
        if (result.type === 'clarification') {
          aiMessage.clarifyValues = {}
          for (const field of result.clarification?.fields || []) {
            aiMessage.clarifyValues[field.name] = field.name === 'timeRanges' ? [] : ''
          }
        }
        // 提取坐标并设置地图状态
        // 来源1: result.map_annotations（后端直接生成，优先级最高）
        // 来源2: final_answer 文本中的 map_annotations/DMS格式坐标（兼容旧版）
        const mapAnnotationsRaw = result.map_annotations || ''
        const textMapData = processMapData(mapAnnotationsRaw || answerText, query)
        // 来源3: rawResults 中的坐标（仅在 map_annotations 未提供时使用，避免重复）
        const resultGeoPoints = (textMapData.hasAnnotations || mapAnnotationsRaw) ? [] : extractGeoFromResults(result)
        // 合并：文本提取的坐标 + 数据库查询结果
        const allGeoPoints = textMapData.geoPoints.slice()
        for (const pt of resultGeoPoints) {
          allGeoPoints.push(pt)
        }
        // 综合判断：任一方有数据 + 用户未明确要求 → 弹出提示
        const hasData = allGeoPoints.length > 0 || textMapData.routes.length > 0 || textMapData.areas.length > 0 || textMapData.circles.length > 0
        if (hasData) {
          if (textMapData.showMap) {
            aiMessage.geoPoints = allGeoPoints
            aiMessage.routes = textMapData.routes
            aiMessage.areas = textMapData.areas
            aiMessage.circles = textMapData.circles
            aiMessage.showMap = true
            aiMessage.showMapPrompt = false
          } else {
            aiMessage.geoPoints = allGeoPoints
            aiMessage.routes = textMapData.routes
            aiMessage.areas = textMapData.areas
            aiMessage.circles = textMapData.circles
            aiMessage.showMap = false
            aiMessage.showMapPrompt = true
          }
        } else {
          aiMessage.geoPoints = []
          aiMessage.routes = []
          aiMessage.areas = []
          aiMessage.circles = []
          aiMessage.showMap = false
          aiMessage.showMapPrompt = false
        }
        if (data.session_id) persistCompletedRun(data.session_id)
        return
      }

      if (data.type === 'error') {
        const message = data.message || data.content || '评估流程执行失败'
        aiMessage.querying = false
        aiMessage.content = ''
        aiMessage.errorInfo = data
        aiMessage.executionSteps = executionSteps.value.map(item => ({ ...item }))
        ElMessage.error(message)
      }
    }

    const processStreamLine = (rawLine: string) => {
      const trimmed = rawLine.trim()
      if (!trimmed || trimmed.startsWith(':')) return
      const payload = trimmed.startsWith('data:') ? trimmed.slice(5).trim() : trimmed
      if (!payload || payload === '[DONE]') return
      try {
        handleStreamData(JSON.parse(payload))
      } catch (error) {
        console.error('Parse error:', error, payload)
      }
    }
    
    // 持续读取流
    while (true) {
      const { done, value } = await reader.read()
      
      if (done) {
        break
      }
      
      // 解码数据
      buffer += decoder.decode(value, { stream: true })
      
      // 按行分割处理
      const lines = buffer.split('\n')
      buffer = lines.pop() || '' // 保留未完成的行
      
      for (const line of lines) processStreamLine(line)
    }
    buffer += decoder.decode()
    if (buffer.trim()) processStreamLine(buffer)
  } catch (error) {
    console.error('Evaluation error:', error)
    if (cancelRequested || (error as Error).name === 'AbortError') {
      aiMessage.content = '本次 Skill 运行已取消。'
      aiMessage.executionSteps = executionSteps.value.map(item => ({ ...item }))
    } else {
      const message = (error as Error).message || '请求失败'
      aiMessage.content = ''
      aiMessage.errorInfo = {
        code: 'NETWORK_ERROR',
        category: 'internal',
        message: `分析失败：${message}`,
        hint: '请检查网络连接后重试。',
        detail: message,
        recoverable: true,
        action: 'retry'
      }
      ElMessage.error('分析失败：' + message)
    }
  } finally {
    aiMessage.querying = false
    analyzing.value = false
    activeAbortController = null
    activeRunId.value = ''
    cancelRequested = false
    // 结果内容在消息末尾，收尾后滚到最新；入口已固定到顶部，无需等待入口出现。
    setTimeout(() => scrollToBottom(), 120)
  }
}

// 滚动聊天区域到底部（仅用于发送消息等非流式场景）
const scrollToBottom = () => {
  nextTick(() => {
    const chatArea = document.querySelector('.chat-area') as HTMLElement
    if (chatArea) {
      chatArea.scrollTop = chatArea.scrollHeight
    }
  })
}

// 模板与键盘事件使用的无参入口；MCP 参数补充时走 runSend(原问题, clarificationPayload)
const sendMessage = async () => {
  await runSend(inputMessage.value.trim())
}

// ── 错误卡片：类别标签与恢复动作 ──
const errorCategoryLabel = (info: any) => {
  const map: Record<string, string> = {
    input_required: '需要补充信息',
    planning_transport: '大模型调用失败',
    planning_invalid: '执行计划校验失败',
    capability_unavailable: '能力不可用',
    execution_retryable: '执行失败',
    data_empty: '未查询到数据',
    quality_gate: '结果质量提示',
    internal: '系统内部错误'
  }
  return map[info?.category] || '分析失败'
}

const errorTagType = (info: any) => {
  if (info?.action === 'fix_config') return 'warning'
  if (info?.category === 'internal') return 'danger'
  return 'info'
}

const retryMessage = (msg: any) => {
  const question = String(msg?.question || '').trim()
  if (!question) {
    ElMessage.warning('无法确定重试的问题，请重新输入')
    return
  }
  runSend(question)
}

const quickTransform = (msg: any, instruction: string) => {
  if (!sessionId.value) {
    ElMessage.warning('当前会话尚未建立，请先提问获取数据')
    return
  }
  if (!msg?.result?.rawResults?.length) {
    ElMessage.warning('上一轮结果没有可操作的数据')
    return
  }
  runSend(instruction)
}

const submitMcpClarification = (msg: any) => {
  const clarification = msg.result?.clarification
  if (!clarification) return
  // 非 MCP 澄清（缺数据源、缺上一轮结果等）：补充后直接重发原问题
  if (clarification.kind && clarification.kind !== 'mcp_arguments') {
    const original = clarification.originalQuestion || msg.question || ''
    runSend(original)
    return
  }
  const args: Record<string, any> = {}
  for (const field of clarification.fields || []) {
    const raw = msg.clarifyValues?.[field.name]
    if (field.name === 'timeRanges') {
      if (!Array.isArray(raw) || raw.length !== 2) {
        ElMessage.warning('请选择完整的开始与结束时间')
        return
      }
      args[field.name] = [{ startTime: raw[0], stopTime: raw[1] }]
    } else if (field.type === 'array' || field.name === 'equipmentNames') {
      const list = String(raw || '')
        .split(/[,，]/)
        .map((item: string) => item.trim())
        .filter(Boolean)
      if (!list.length) {
        ElMessage.warning(`请填写${field.label || field.name}`)
        return
      }
      args[field.name] = list
    } else {
      const value = typeof raw === 'string' ? raw.trim() : raw
      if (value === '' || value === null || value === undefined) {
        ElMessage.warning(`请填写${field.label || field.name}`)
        return
      }
      args[field.name] = value
    }
  }
  const summary = '补充参数：' + Object.entries(args)
    .map(([key, value]) => `${key}=${typeof value === 'object' ? JSON.stringify(value) : value}`)
    .join('，')
  runSend(clarification.originalQuestion || msg.question || '', {
    summary,
    clarification: {
      plan: clarification.plan,
      toolId: clarification.toolId,
      arguments: args
    }
  })
}

// 滚动右侧执行过程面板到底部（流式执行期间跟随步骤输出，不影响聊天窗口）
const scrollExecutionPanelToBottom = () => {
  nextTick(() => {
    const execContent = document.querySelector('.execution-content') as HTMLElement
    if (execContent) {
      execContent.scrollTop = execContent.scrollHeight
    }
  })
}

// 新消息落盘时滚动到最新；执行步骤流式输出期间不滚动聊天窗口，完全交给用户手动滑动
watch(() => messages.value.length, () => scrollToBottom())
watch(() => executionSteps.value.length, () => scrollExecutionPanelToBottom())

const restoreSessionContext = (item: any = {}) => {
  const lastAssistantMessage = [...messages.value].reverse().find(message => message.role === 'assistant')
  executionSteps.value = lastAssistantMessage?.executionSteps
    ? [...lastAssistantMessage.executionSteps]
    : []
  const autoSkillId = lastAssistantMessage?.result?.routePlan?.executedSkillId || ''
  // 路由自动执行的 Skill 只用于历史展示，不回填成下一次请求的显式 Skill，
  // 否则后续问题会被强制走固定 Skill，绕过意图路由。
  const restoredSkillId = autoSkillId
    ? ''
    : (lastAssistantMessage?.skillId || item.skillId || item.skill_id || '')
  selectedSkillId.value = restoredSkillId
    && (evaluationSkills.value.length === 0
      || evaluationSkills.value.some(skill => skill.id === restoredSkillId))
    ? restoredSkillId
    : ''

  const databaseId = lastAssistantMessage?.databaseId || lastAssistantMessage?.result?.database_used || ''
  if (databaseId) {
    const source = dataSources.value.find(sourceItem => sourceItem.id === databaseId)
    if (dataSources.value.length && (!source || source.status !== 'available')) {
      return
    }
    selectedDataSourceId.value = databaseId
    selectedDataSourceName.value = source?.name || lastAssistantMessage?.databaseName || ''
  }
}

// 服务端保存的是完整结果；本地快照只作为离线兜底，避免裁剪数据遮蔽完整历史。
const loadHistory = async (item: any) => {
  try {
    let restoredMessages: Array<any> | undefined
    try {
      const response = await api.get<any>(`/evaluation/session/${encodeURIComponent(item.id)}`)
      const session = response.session || {}
      const turns = Array.isArray(session.turns) && session.turns.length
        ? session.turns
        : [session]

      const serverMessages = turns.flatMap((turn: any) => {
        const result = turn.result && Object.keys(turn.result).length ? turn.result : null
        const answerText = turn.final_answer || result?.final_answer || result?.summary || result?.answer || '分析完成'
        const skillId = turn.skill_id || session.skill_id || item.skillId || item.skill_id || ''
        const databaseId = turn.database_id || session.database_id || result?.database_used || ''
        const databaseName = turn.database_name || session.database_name || ''
        return [
          { role: 'user', content: turn.question || item.title || '' },
          {
            role: 'assistant',
            content: result?.need_conclusion === false || resultCardHasConclusion(result) ? '' : answerText,
            result,
            executionSteps: Array.isArray(turn.steps) ? turn.steps : [],
            skillId,
            databaseId,
            databaseName,
            question: turn.question || item.title || ''
          }
        ]
      })
      restoredMessages = serverMessages
      sessionMessages.value[item.id] = serverMessages
      item.serverBacked = true
    } catch (serverError) {
      restoredMessages = sessionMessages.value[item.id]
      if (!restoredMessages) throw serverError
      console.warn('Using local evaluation history snapshot:', serverError)
    }

    if (!restoredMessages) throw new Error('会话没有可恢复的消息内容')
    // 恢复历史消息中的地图状态
    restoredMessages.forEach((msg: any) => {
      // 从服务端加载时 msg 没有地图数据，从 result 中重新提取
      if (msg.result && (!msg.geoPoints || msg.geoPoints.length === 0 || !msg.routes || msg.routes.length === 0)) {
        // 优先用 result.map_annotations（后端直接生成），兼容旧版从 final_answer 文本解析
        const mapAnnotationsRaw = msg.result.map_annotations || ''
        const mapData = processMapData(mapAnnotationsRaw || msg.result.final_answer || msg.result.summary || msg.result.answer || '', msg.result.question || '')
        const resultGeoPoints = (mapData.hasAnnotations || mapAnnotationsRaw) ? [] : extractGeoFromResults(msg.result)
        msg.geoPoints = [...mapData.geoPoints, ...resultGeoPoints]
        msg.routes = mapData.routes
        msg.areas = mapData.areas
        msg.circles = mapData.circles
      }
      if (msg.geoPoints && msg.geoPoints.length > 0 || msg.routes && msg.routes.length > 0 || msg.areas && msg.areas.length > 0 || msg.circles && msg.circles.length > 0) {
        msg.showMap = true
        msg.showMapPrompt = false
      }
    })
    messages.value = [...restoredMessages]
    sessionId.value = item.id
    restoreSessionContext(item)
    persistState()
    ElMessage.success('已加载历史记录')
  } catch (error) {
    console.error('Load evaluation history failed:', error)
    ElMessage.warning('该历史会话暂时无法从服务端恢复')
  }
}

const newSession = async () => {
  // 立即中止可能正在运行的请求并清空状态
  stopAnalysis()
  _newSessionPending = true
  // 新会话不再展示上一会话的态势页面生成回执
  if (interactiveStore.situationTask?.status !== 'generating') {
    interactiveStore.clearSituationTask()
  }
  sessionId.value = ''
  messages.value = []
  executionSteps.value = []
  persistState()

  // 向后端请求全新会话 ID，确保不会复用旧会话
  try {
    const res = await fetch('/api/evaluation/session/new', { method: 'POST' })
    const data = await res.json()
    if (data.success && data.session_id) {
      sessionId.value = data.session_id
    }
  } catch { /* sessionId 保持空值，发送时后端会自行生成 */ }

  _newSessionPending = false
  persistState()
  ElMessage.success('已创建新会话')
}

const deleteHistory = async (id: string) => {
  let serverSynced = true
  try {
    await api.delete(`/evaluation/session/${encodeURIComponent(id)}`)
  } catch (error) {
    serverSynced = false
    console.warn('Delete evaluation history from server failed:', error)
  }
  delete sessionMessages.value[id]
  historyList.value = historyList.value.filter(item => item.id !== id)
  if (sessionId.value === id) {
    sessionId.value = ''
    messages.value = []
    executionSteps.value = []
  }
  persistState()
  if (serverSynced) ElMessage.success('已删除会话')
  else ElMessage.warning('本地会话已删除，服务端暂时未同步')
}

const saveHistory = (id: string, question: string, skillId = '') => {
  const exists = historyList.value.find(item => item.id === id)
  if (!exists) {
    historyList.value.unshift({
      id: id,
      title: question.length > 20 ? question.substring(0, 20) + '...' : question,
      time: new Date().toLocaleString(),
      skillId,
      serverBacked: true
    })
  } else {
    exists.title = question.length > 20 ? question.substring(0, 20) + '...' : question
    exists.time = new Date().toLocaleString()
    exists.skillId = skillId
    exists.serverBacked = true
    const index = historyList.value.indexOf(exists)
    if (index > 0) {
      historyList.value.splice(index, 1)
      historyList.value.unshift(exists)
    }
  }
  persistState()
}

// 初始化数据
const initData = async () => {
  const [dsResp, skillsCatalog, historyResp] = await Promise.all([
    api.get<any>('/evaluation/data-sources').catch(error => {
      console.error('Load evaluation data sources failed:', error)
      return null
    }),
    listEvaluationSkills().catch(error => {
      console.error('Load evaluation Skills failed:', error)
      return null
    }),
    api.get<any>('/evaluation/history').catch(error => {
      console.error('Load evaluation history failed:', error)
      return null
    })
  ])

  if (dsResp?.dataSources) {
    dataSources.value = dsResp.dataSources
    if (dataSources.value.length > 0) {
      const preferredSource = dataSources.value.find(
        (source: any) => source.status === 'available' && source.dbName === 'demo_business'
      ) || dataSources.value.find((source: any) => source.status === 'available')
      if (preferredSource) {
        selectedDataSourceId.value = preferredSource.id
        selectedDataSourceName.value = preferredSource.name || ''
      }
    }
  }
  if (skillsCatalog?.skills) evaluationSkills.value = skillsCatalog.skills
  if (selectedDataSourceId.value) {
    await refreshSkillsForDataSource(selectedDataSourceId.value)
  }

  if (historyResp?.history) {
    const serverHistory = historyResp.history.map((item: any) => ({
      ...item,
      skillId: item.skillId || item.skill_id || '',
      serverBacked: true
    }))
    const serverIds = new Set(serverHistory.map((item: any) => item.id))
    historyList.value = [
      ...serverHistory,
      ...historyList.value.filter(item => !serverIds.has(item.id))
    ].slice(0, 50)
    persistState()
  }

  if (!dsResp || !skillsCatalog) {
    ElMessage.warning('部分数据加载失败，请检查服务是否启动')
  }
}

onMounted(async () => {
  await initData()
  // 恢复上次会话（从服务端加载，如果 sessionId 在历史列表中）
  if (sessionId.value && historyList.value.some((h: any) => h.id === sessionId.value)) {
    try {
      await loadHistory({ id: sessionId.value })
    } catch (e) {
      console.warn('Failed to restore evaluation session:', e)
    }
  }
  if (messages.value.length) restoreSessionContext()

  const routeSkillId = typeof route.query.skillId === 'string' ? route.query.skillId : ''
  if (routeSkillId && evaluationSkills.value.some(skill => skill.id === routeSkillId)) {
    selectedSkillId.value = routeSkillId
  }
  const routePrompt = typeof route.query.prompt === 'string' ? route.query.prompt : ''
  if (routePrompt && !inputMessage.value) inputMessage.value = routePrompt
  // 从其他模块返回时滚到最新，确保底部的态势页面生成回执可见
  await nextTick()
  if (messages.value.length || showSituationTask.value) scrollToBottom()
})
</script>

<style scoped>
.solution-container {
  display: flex;
  height: 100%;
  background: transparent;
}

.sidebar {
  width: 260px;
  flex-shrink: 0;
  padding: 16px 12px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.sidebar-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 0;
}

.sidebar-section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 0;
  padding: 0 8px;
}

.sidebar-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-muted);
  letter-spacing: 0.5px;
  margin-bottom: 0;
}

.new-session-btn {
  height: 32px !important;
  font-size: 13px !important;
  font-weight: 500 !important;
  padding: 0 12px !important;
  border-radius: 8px !important;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.2s;
  color: var(--text-secondary);
  font-size: 14px;
  font-weight: 500;
}

.nav-item:hover {
  background: rgba(0, 0, 0, 0.04);
  color: var(--text-primary);
}

.history-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: none;
}

.history-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.2s;
  color: var(--text-secondary);
}

.history-item:hover {
  background: rgba(0, 0, 0, 0.04);
  color: var(--text-primary);
}

.history-item.active {
  background: rgba(59, 130, 246, 0.08);
  color: var(--primary-600);
  border: none;
}

.history-item-main {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1;
  min-width: 0;
}

.history-item .el-icon {
  font-size: 16px;
  flex-shrink: 0;
  color: var(--text-muted);
}

.history-item.active .el-icon {
  color: var(--primary-500);
}

.history-delete-btn {
  opacity: 0;
  transition: opacity 0.2s;
  flex-shrink: 0;
}

.history-item:hover .history-delete-btn {
  opacity: 1;
}

.history-item-content {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.history-item-title {
  font-size: 13px;
  font-weight: 500;
  color: inherit;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.history-item-time {
  font-size: 11px;
  color: var(--text-muted);
}

.main-content {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow: hidden;
  gap: 0;
  background: var(--bg-card);
  border-left: none;
  border-right: none;
  border-radius: 0;
  box-shadow: none;
}

.top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  padding: 14px 24px;
  border-bottom: none;
  background: transparent;
  flex-shrink: 0;
}

.skill-selector,
.data-source-selector {
  display: flex;
  align-items: center;
  gap: 10px;
}

.skill-option {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  width: 100%;
}

.skill-option span:last-child {
  color: var(--text-muted);
  font-size: 12px;
}

.skill-recommendation-bar {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 10px 24px;
  border-top: 1px solid rgba(14, 165, 233, 0.1);
  border-bottom: 1px solid rgba(14, 165, 233, 0.16);
  background: linear-gradient(90deg, rgba(14, 165, 233, 0.07), rgba(99, 102, 241, 0.04));
  flex-shrink: 0;
}

.recommendation-heading,
.recommendation-items,
.recommendation-item,
.recommendation-loading {
  display: flex;
  align-items: center;
}

.recommendation-heading {
  gap: 7px;
  color: #0369a1;
  white-space: nowrap;
}

.recommendation-heading small {
  color: var(--text-muted);
  font-size: 11px;
}

.recommendation-items {
  gap: 8px;
  min-width: 0;
  overflow-x: auto;
}

.recommendation-item {
  gap: 8px;
  padding: 6px 10px;
  border: 1px solid rgba(14, 165, 233, 0.2);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.9);
  color: var(--text-secondary);
  cursor: pointer;
  white-space: nowrap;
}

.recommendation-item:hover {
  border-color: #0ea5e9;
  color: #0369a1;
}

.recommendation-item span,
.recommendation-loading {
  color: var(--text-muted);
  font-size: 11px;
}

.recommendation-loading { gap: 5px; }

.skill-plan-bar {
  display: flex;
  align-items: center;
  gap: 18px;
  padding: 10px 24px;
  background: linear-gradient(90deg, rgba(37, 99, 235, 0.06), rgba(124, 58, 237, 0.04));
  border-top: 1px solid rgba(59, 130, 246, 0.08);
  border-bottom: 1px solid rgba(59, 130, 246, 0.12);
  flex-shrink: 0;
  overflow: hidden;
}

.skill-plan-title {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--primary-700);
  white-space: nowrap;
  font-size: 13px;
}

.skill-plan-flow {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  overflow-x: auto;
  padding-bottom: 2px;
}

.skill-markdown-button {
  margin-left: auto;
  flex-shrink: 0;
}

.skill-plan-step {
  padding: 4px 8px;
  border-radius: 999px;
  background: white;
  border: 1px solid rgba(59, 130, 246, 0.18);
  color: var(--text-secondary);
  font-size: 12px;
  white-space: nowrap;
}

.skill-plan-step.output {
  color: #6d28d9;
  border-color: rgba(124, 58, 237, 0.25);
}

.skill-plan-arrow {
  color: var(--text-muted);
  font-size: 12px;
  flex-shrink: 0;
}

.label {
  font-size: 13px;
  color: var(--text-secondary);
  font-weight: 500;
}

.content-area {
  flex: 1;
  display: flex;
  overflow: hidden;
  gap: 0;
}

.chat-panel {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  border-right: none;
  padding: 0;
  gap: 0;
}

.chat-area {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 24px 20px;
}

.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: flex-start;
  padding-top: 80px;
  height: 100%;
  color: var(--text-muted);
  gap: 0;
}

.empty-state > .el-icon {
  color: var(--gray-200) !important;
}

.empty-state p {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}

.tags-section {
  margin-top: 0;
  width: 100%;
  max-width: 720px;
  padding: 0 20px;
}

.tag-group {
  margin-bottom: 0;
}

.tag-group h4 {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-tertiary);
  margin-bottom: 16px;
  text-align: center;
  letter-spacing: 0.5px;
}

.suggest-cards {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 12px;
}

.suggest-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 16px;
  background: var(--gray-50);
  border: 1px solid var(--border-light);
  border-radius: 12px;
  cursor: pointer;
  transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
  position: relative;
  overflow: hidden;
}

.suggest-card::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: var(--card-color);
  opacity: 0;
  transition: opacity 0.2s;
}

.suggest-card:hover {
  background: white;
  border-color: color-mix(in srgb, var(--card-color) 30%, white);
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.06);
}

.suggest-card:hover::before {
  opacity: 1;
}

.suggest-icon {
  flex-shrink: 0;
  width: 40px;
  height: 40px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--card-color) 12%, white);
  color: var(--card-color);
  transition: all 0.2s;
}

.suggest-card:hover .suggest-icon {
  background: var(--card-color);
  color: white;
  transform: scale(1.05);
}

.suggest-content {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.suggest-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.4;
  transition: color 0.2s;
}

.suggest-card:hover .suggest-title {
  color: var(--card-color);
}

.suggest-desc {
  font-size: 11px;
  color: var(--text-muted);
  line-height: 1.4;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.suggest-arrow {
  flex-shrink: 0;
  font-size: 14px;
  color: var(--text-muted);
  opacity: 0;
  transform: translateX(-4px);
  transition: all 0.2s;
}

.suggest-card:hover .suggest-arrow {
  opacity: 1;
  transform: translateX(0);
  color: var(--card-color);
}

.message-list {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 1.5rem;
}

.message {
  display: flex;
  min-width: 0;
  gap: 1rem;
}

.message.user {
  flex-direction: row-reverse;
}

.message-content {
  min-width: 0;
  max-width: 90%;
  overflow-wrap: anywhere;
}

.mcp-answer {
  min-width: 0;
  max-width: 100%;
  margin: 8px 0;
  padding: 12px;
  border: 1px solid #d1fae5;
  border-radius: 10px;
  background: #f0fdf4;
}
.mcp-answer-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.mcp-answer-desc {
  font-size: 12px;
  color: #6b7280;
}

.mcp-clarify {
  margin: 8px 0;
  padding: 12px;
  border: 1px solid #fde68a;
  border-radius: 10px;
  background: #fffbeb;
}
.mcp-clarify-title {
  font-weight: 600;
  color: #92400e;
  margin-bottom: 6px;
}
.mcp-clarify-question {
  font-size: 13px;
  color: #78350f;
  margin-bottom: 10px;
}
.mcp-clarify-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 10px;
}
.mcp-clarify-field label {
  font-size: 12px;
  color: #92400e;
}

.message-text {
  padding: 1rem;
  border-radius: 0.75rem;
  line-height: 1.8;
  font-size: 1.05rem;
}

.message.user .message-text {
  background: #409eff;
  color: white;
}

.message.assistant .message-text {
  background: transparent;
  border: none;
  color: var(--text-primary);
  padding: 0;
}

/* AI 等待态：与智能问答保持一致（文字 + 蓝色呼吸圆点） */
.message-loading {
  padding: 12px 0;
  color: var(--text-muted);
  font-size: 14px;
  display: flex;
  align-items: center;
  gap: 8px;
}
.message-loading::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--primary-500);
  animation: loading-pulse 1.2s ease-in-out infinite;
}
@keyframes loading-pulse {
  0%, 100% { opacity: 0.3; }
  50% { opacity: 1; }
}

/* ── 地图显示提示 ── */
.map-prompt {
  margin-top: 12px;
  padding: 12px 16px;
  background: #f0f7ff;
  border: 1px solid #d0e5ff;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.map-prompt-text {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #374151;
  font-size: 14px;
}

.map-prompt-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.assistant .message-text strong {
  color: #374151;
  font-weight: 600;
}

.result-section {
  margin-top: 1rem;
  padding: 1rem;
  background: #f8fafc;
  border-radius: 0.5rem;
}

.skill-result-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 14px;
  margin-bottom: 14px;
  border-bottom: 1px solid #dbeafe;
}

.skill-result-eyebrow {
  color: var(--primary-600);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
  margin-bottom: 3px;
}

.skill-result-header h5 {
  margin: 0;
  color: #1f2937;
  font-size: 17px;
}

.skill-result-stats,
.skill-query-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.duration-text {
  color: var(--text-muted);
  font-size: 12px;
}

.skill-query-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.skill-query-card {
  background: white;
  border: 1px solid #e5e7eb;
  border-left: 3px solid #94a3b8;
  border-radius: 8px;
  padding: 12px;
}

.skill-query-card.completed { border-left-color: #22c55e; }
.skill-query-card.skipped { border-left-color: #f59e0b; }
.skill-query-card.error { border-left-color: #ef4444; }

.skill-query-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.skill-query-title {
  display: flex;
  gap: 10px;
  min-width: 0;
}

.skill-sequence {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  flex-shrink: 0;
  border-radius: 50%;
  background: #eff6ff;
  color: #2563eb;
  font-weight: 700;
  font-size: 12px;
}

.skill-query-title strong {
  color: #1f2937;
  font-size: 14px;
}

.skill-query-title p {
  margin: 3px 0 0;
  color: #6b7280;
  font-size: 12px;
  line-height: 1.5;
}

.skill-query-meta {
  margin: 10px 0 0 34px;
  color: #64748b;
  font-size: 12px;
}

.skill-query-error {
  margin: 10px 0 0 34px;
  padding: 8px 10px;
  background: #fef2f2;
  border-radius: 6px;
  color: #b91c1c;
  font-size: 12px;
}

.skill-query-details {
  margin: 8px 0 0 34px;
  border-top: none;
  border-bottom: none;
}

.skill-summary {
  margin-top: 14px;
}

.result-header {
  margin-bottom: 1rem;
  padding-bottom: 0.5rem;
  border-bottom: 2px solid #409eff;
}

.result-header h5 {
  margin: 0;
  color: #374151;
}

.query-result-item {
  margin-bottom: 1rem;
  padding: 0.75rem;
  background: white;
  border-radius: 0.5rem;
  border: 1px solid #e5e7eb;
}

.query-result-title {
  font-size: 14px;
  font-weight: 600;
  color: #1f2937;
  margin-bottom: 0.5rem;
}

.query-result-insight {
  font-size: 13px;
  color: #6b7280;
  line-height: 1.6;
  margin-bottom: 0.75rem;
  padding: 0.5rem 0.75rem;
  background: #f0f9ff;
  border-radius: 6px;
  border-left: 3px solid #409eff;
}

.summary-section {
  margin-top: 0.5rem;
  padding: 1rem;
  background: linear-gradient(135deg, #f0f9ff, #e0f2fe);
  border-radius: 0.5rem;
  border: 1px solid #bae6fd;
}

.summary-section h6 {
  margin: 0 0 0.5rem;
  color: #0369a1;
  font-size: 14px;
}

/* 结论区 Markdown 渲染：复用全局 markdown-body，并按浅蓝卡片基调收敛配色与间距 */
.summary-section .markdown-body {
  color: #075985;
  font-size: 14px;
  line-height: 1.8;
}

/* v-html 注入的节点不带 scoped 属性，内部元素样式必须走 :deep() */
.summary-section :deep(.markdown-body > *:first-child) {
  margin-top: 0;
}

.summary-section :deep(.markdown-body > *:last-child) {
  margin-bottom: 0;
}

.summary-section :deep(.markdown-body p) {
  margin: 8px 0;
  color: #075985;
  line-height: 1.8;
  font-size: 14px;
}

.summary-section :deep(.markdown-body h2),
.summary-section :deep(.markdown-body h3) {
  margin: 12px 0 8px;
  padding: 0;
  border: none;
  color: #0369a1;
  font-size: 15px;
  font-weight: 600;
}

.summary-section :deep(.markdown-body strong) {
  color: #0c4a6e;
}

.summary-section :deep(.markdown-body ul),
.summary-section :deep(.markdown-body ol) {
  margin: 8px 0;
  padding-left: 20px;
}

.summary-section :deep(.markdown-body li) {
  margin: 4px 0;
}

.summary-section :deep(.markdown-body table) {
  width: 100%;
  margin: 10px 0;
  border-collapse: collapse;
  font-size: 13px;
  background: #fff;
}

.summary-section :deep(.markdown-body th),
.summary-section :deep(.markdown-body td) {
  padding: 6px 10px;
  border: 1px solid #bae6fd;
  text-align: left;
}

.summary-section :deep(.markdown-body thead th) {
  background: #e0f2fe;
  color: #0369a1;
  font-weight: 600;
}

.summary-section :deep(.markdown-body blockquote) {
  margin: 10px 0;
  padding: 6px 12px;
  border-left: 3px solid #38bdf8;
  background: #f0f9ff;
  color: #075985;
}

.summary-section :deep(.markdown-body blockquote p) {
  margin: 2px 0;
}

.summary-section :deep(.markdown-body code) {
  padding: 1px 5px;
  font-size: 13px;
  background: #e0f2fe;
  border: 1px solid #bae6fd;
  border-radius: 3px;
  color: #0369a1;
}

.summary-section :deep(.markdown-body pre) {
  margin: 10px 0;
  padding: 10px 12px;
  background: #f0f9ff;
  border: 1px solid #bae6fd;
  border-radius: 4px;
  overflow-x: auto;
}

.summary-section :deep(.markdown-body pre code) {
  padding: 0;
  background: none;
  border: none;
}

.no-data {
  text-align: center;
  padding: 1.5rem;
  color: #9ca3af;
  font-size: 13px;
}

.air-superiority-result .score-display {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 2rem;
  margin: 1.5rem 0;
}

.air-superiority-result .team {
  text-align: center;
}

.air-superiority-result .team.red .team-score {
  background: linear-gradient(135deg, #fef2f2, #fee2e2);
  color: #dc2626;
  border: 2px solid #fecaca;
}

.air-superiority-result .team.blue .team-score {
  background: linear-gradient(135deg, #eff6ff, #dbeafe);
  color: #2563eb;
  border: 2px solid #bfdbfe;
}

.air-superiority-result .team-name {
  font-size: 1.2rem;
  font-weight: 600;
  margin-bottom: 0.5rem;
}

.air-superiority-result .team-score {
  font-size: 3rem;
  font-weight: 700;
  width: 120px;
  height: 120px;
  line-height: 120px;
  border-radius: 50%;
}

.air-superiority-result .vs {
  font-size: 1.5rem;
  color: #64748b;
  font-weight: 600;
}

.air-superiority-result .advantage-banner {
  text-align: center;
  padding: 1rem;
  background: linear-gradient(135deg, #10b981 0%, #059669 100%);
  color: white;
  border-radius: 0.5rem;
  font-size: 1.2rem;
  font-weight: 600;
  margin-bottom: 1rem;
}

.air-superiority-result .advantage-banner .winner {
  margin-right: 0.5rem;
}

.air-superiority-result .analysis-details {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 1rem;
  margin-bottom: 1rem;
}

.air-superiority-result .detail-section,
.air-superiority-result .recommendations {
  background: white;
  padding: 1rem;
  border-radius: 0.5rem;
}

.air-superiority-result .detail-section h6,
.air-superiority-result .recommendations h6 {
  margin: 0 0 0.5rem;
  color: #374151;
}

.air-superiority-result .detail-section ul {
  list-style: disc;
  padding-left: 1.5rem;
  margin: 0;
  color: #64748b;
}

.air-superiority-result .recommendations {
  grid-column: 1 / -1;
}

.air-superiority-result .recommendations p {
  margin: 0;
  color: #64748b;
}

.air-superiority-result .factors-section h6,
.indicator-result .sql-section h6,
.indicator-result .data-section h6,
.indicator-result .statistics-section h6,
.references-section h6 {
  margin: 1rem 0 0.5rem;
  color: #374151;
}

.indicator-result .sql-code,
.general-result .sql-code {
  max-width: 100%;
  background: #1f2937;
  color: #e5e7eb;
  padding: 1rem;
  border-radius: 0.5rem;
  overflow-x: auto;
  white-space: pre-wrap;
  word-break: break-all;
  font-family: 'Courier New', monospace;
  font-size: 0.9rem;
  line-height: 1.6;
}

.general-result {
  min-width: 0;
  max-width: 100%;
}

.general-result .sql-section h6,
.general-result .data-section h6 {
  margin: 1rem 0 0.5rem;
  color: #374151;
}

.indicator-result .statistics-section {
  background: white;
  padding: 1rem;
  border-radius: 0.5rem;
}

.indicator-result .stats-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 1rem;
}

.indicator-result .stat-item {
  text-align: center;
  padding: 1rem;
  background: #f8fafc;
  border-radius: 0.5rem;
}

.indicator-result .stat-item.highlight {
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: white;
}

.indicator-result .stat-label {
  display: block;
  font-size: 0.85rem;
  margin-bottom: 0.5rem;
}

.indicator-result .stat-value {
  display: block;
  font-size: 1.5rem;
  font-weight: 700;
}

.references-section ul {
  list-style: disc;
  padding-left: 1.5rem;
  color: #64748b;
}

/* 多轮评估产物选择改由顶部弹窗完成 */

/* 评估产物生成态势页面：底部生成中/完成回执 */
.situation-status-card {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 10px;
  padding: 12px 14px;
  border: 1px solid #dbeafe;
  border-radius: 10px;
  background: #f8fbff;
  font-size: 13px;
  color: var(--text-primary);
}
.situation-status-card.ready { border-color: #a7f3d0; background: #f0fdf4; }
.situation-status-card.failed { border-color: #fecaca; background: #fef2f2; color: #b91c1c; }
.situation-status-card .el-button { margin-left: auto; }

.execution-panel-toggle {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  width: 32px;
  flex-shrink: 0;
  background: #fafafa;
  border-left: 1px solid #e2e8f0;
  border-right: 1px solid #e2e8f0;
  cursor: pointer;
  color: #9ca3af;
  transition: background 0.2s, color 0.2s;
  writing-mode: vertical-rl;
}
.execution-panel-toggle .el-icon {
  writing-mode: horizontal-tb;
  font-size: 16px;
}
.execution-panel-toggle .toggle-text {
  font-size: 13px;
  letter-spacing: 2px;
  user-select: none;
}
.execution-panel-toggle:hover {
  background: #f0f7ff;
  color: #409eff;
}

.execution-panel {
  min-width: 300px;
  max-width: 700px;
  background: #fafafa;
  display: flex;
  flex-direction: column;
  border-left: 1px solid #e2e8f0;
  flex-shrink: 0;
  position: relative;
}
.resize-handle {
  position: absolute;
  top: 0;
  left: -4px;
  width: 8px;
  height: 100%;
  cursor: col-resize;
  z-index: 10;
  background: transparent;
  transition: background 0.2s;
}
.resize-handle:hover,
.resize-handle:active {
  background: rgba(64, 158, 255, 0.35);
}
.panel-header {
  padding: 12px 16px;
  border-bottom: 1px solid #e2e8f0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
  font-size: 14px;
  color: #1f2937;
  background: #fff;
}
.panel-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.panel-title-wrap .el-tag {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.execution-progress {
  padding: 10px 14px;
  background: #fff;
  border-bottom: 1px solid #eef2f7;
}
.execution-progress-meta {
  display: flex;
  justify-content: space-between;
  margin-bottom: 6px;
  color: #64748b;
  font-size: 11px;
}
.panel-close {
  cursor: pointer;
  color: #9ca3af;
}
.panel-close:hover {
  color: #374151;
}
.execution-content {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
}
.empty-execution {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: #9ca3af;
  gap: 8px;
  font-size: 13px;
}

/* 内联执行步骤样式 */
.execution-inline {
  margin-bottom: 12px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  overflow: hidden;
  background: #f9fafb;
}
.inline-step {
  padding: 8px 12px;
  border-bottom: 1px solid #f0f0f0;
  font-size: 13px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  word-break: break-word;
  overflow-wrap: break-word;
}
.inline-step:last-child {
  border-bottom: none;
}
.inline-step-header {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.inline-step-icon {
  display: flex;
  align-items: center;
  flex-shrink: 0;
  margin-top: 1px;
}
.inline-step-title {
  font-weight: 500;
  color: #1f2937;
  flex: 1;
  min-width: 0;
}
.inline-step-detail {
  color: #6b7280;
  font-size: 12px;
  padding-left: 24px;
}
.inline-step.harness-step {
  margin-left: 18px;
  border-left: 2px solid #e5e7eb;
  background: #fafbfc;
  padding-left: 14px;
}
.inline-step.harness-step.completed {
  border-left-color: #34d399;
  background: #f0fdf4;
}
.inline-step.harness-step.error {
  border-left-color: #f87171;
  background: #fef2f2;
}
.harness-feedback-line {
  display: flex;
  align-items: center;
  gap: 6px;
  padding-left: 24px;
}
.inline-step-thinking {
  margin-top: 4px;
  padding: 8px 10px;
  background: #f3f4f6;
  border-radius: 4px;
  font-size: 12px;
  color: #6b7280;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 300px;
  overflow-y: auto;
}
.inline-step-thinking summary {
  cursor: pointer;
  color: #475569;
  font-weight: 500;
}
.inline-step-thinking pre {
  margin: 8px 0 0;
  font: inherit;
  white-space: pre-wrap;
}
.inline-step-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-left: 24px;
  color: #64748b;
  font-size: 11px;
}
.inline-step.in-progress .inline-step-icon {
  color: #409eff;
}
.inline-step.completed .inline-step-icon {
  color: #67c23a;
}
.inline-step.error .inline-step-icon {
  color: #f56c6c;
}
.inline-step.skipped .inline-step-icon {
  color: #e6a23c;
}

.input-area {
  flex-shrink: 0;
  padding: 16px 40px 24px;
  background: linear-gradient(to top, var(--bg-card) 60%, transparent);
  border: none;
  display: flex;
  flex-direction: column;
  gap: 0;
}

.input-wrapper {
  position: relative;
  max-width: 1000px;
  margin: 0 auto;
  width: 100%;
}

.input-wrapper :deep(.el-textarea__inner) {
  border-radius: 16px !important;
  border-color: var(--border-normal) !important;
  padding: 16px 100px 16px 20px !important;
  font-size: 15px !important;
  line-height: 1.6 !important;
  transition: all 0.2s !important;
  background: var(--gray-50) !important;
  resize: none;
}

.input-wrapper :deep(.el-textarea__inner:hover) {
  border-color: var(--primary-400) !important;
  background: white !important;
}

.input-wrapper :deep(.el-textarea__inner:focus) {
  border-color: var(--primary-500) !important;
  background: white !important;
  box-shadow: 0 0 0 4px rgba(59, 130, 246, 0.1) !important;
}

.input-actions {
  position: absolute;
  bottom: 14px;
  right: 16px;
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  align-items: center;
}

.attachment-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  padding: 4px 16px 0;
  max-width: 1000px;
  margin: 0 auto;
}

.input-actions .el-button {
  height: 38px;
  padding: 0 22px;
  border-radius: 10px;
  font-weight: 500;
}

.data-source-list {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.ds-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 1rem;
  border: 1px solid #e2e8f0;
  border-radius: 0.5rem;
  cursor: pointer;
  transition: all 0.2s;
}

.ds-item:hover {
  border-color: #409eff;
}

.ds-item.active {
  border-color: #409eff;
  background: #eff6ff;
}

.ds-name {
  font-weight: 600;
  color: #374151;
}

.ds-meta {
  display: flex;
  gap: 0.5rem;
}

.is-loading {
  animation: rotating 2s linear infinite;
}

@keyframes rotating {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

/* 图表可视化区域 */
.chart-section {
  min-width: 0;
  max-width: 100%;
  background: #fff;
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
  border: 1px solid #e5e7eb;
}
.chart-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}
.chart-header h6 {
  margin: 0;
  font-size: 14px;
  color: #374151;
}
.chart-container {
  width: 100%;
  max-width: 100%;
  min-width: 0;
  overflow: hidden;
  min-height: 360px;
}

@media (max-width: 1100px) {
  .sidebar {
    display: none;
  }

  .content-area {
    position: relative;
  }

  .execution-panel {
    position: absolute;
    inset: 0 0 0 auto;
    z-index: 20;
    box-shadow: -12px 0 30px rgba(15, 23, 42, 0.12);
  }
}

/* ── 结果变换与错误恢复 ── */
.transform-badge {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.result-quick-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--el-border-color-lighter);
}

.quick-actions-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.evaluation-error-card {
  margin-top: 12px;
  padding: 14px 16px;
  border: 1px solid var(--el-color-danger-light-7);
  border-radius: 10px;
  background: var(--el-color-danger-light-9);
}

.evaluation-error-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}

.evaluation-error-head strong {
  font-size: 14px;
  line-height: 1.5;
  color: var(--el-text-color-primary);
}

.evaluation-error-hint {
  margin: 0 0 10px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.evaluation-error-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.evaluation-error-detail {
  margin: 10px 0 0;
  padding: 10px;
  max-height: 220px;
  overflow: auto;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  background: var(--el-fill-color-light);
  border-radius: 8px;
  color: var(--el-text-color-secondary);
}

@media (max-width: 760px) {
  .top-bar {
    align-items: stretch;
    padding: 10px 12px;
  }

  .skill-selector,
  .data-source-selector {
    width: 100%;
    flex-wrap: wrap;
  }

  .skill-selector :deep(.el-select),
  .data-source-selector :deep(.el-select) {
    flex: 1;
    min-width: 180px;
  }

  .skill-plan-bar {
    align-items: flex-start;
    flex-direction: column;
    gap: 8px;
    padding: 9px 12px;
  }

  .execution-panel {
    width: min(92vw, 460px) !important;
    min-width: 0;
  }

  .input-area {
    padding: 12px 12px 18px;
  }

  .chat-area {
    padding: 16px 10px;
  }
}
</style>
