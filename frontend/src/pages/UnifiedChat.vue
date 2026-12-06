<template>
  <Layout>
    <div class="unified-wrap">
      <!-- 左侧：历史记录 -->
      <aside class="history-side">
        <div class="history-head">
          <span class="history-title">历史记录</span>
          <el-button class="new-btn" type="primary" size="small" @click="newSession">
            <el-icon><Plus /></el-icon> 新会话
          </el-button>
        </div>
        <div class="history-list custom-scroll">
          <div
            v-for="item in historyList"
            :key="item.id"
            :class="['history-item', { active: item.id === sessionId }]"
            @click="loadHistory(item)"
          >
            <el-icon><Document /></el-icon>
            <div class="history-content">
              <span class="history-item-title">{{ item.title }}</span>
              <span class="history-item-time">{{ item.time }}</span>
            </div>
            <el-button class="history-del" text size="small" type="danger" @click.stop="removeHistory(item.id)">
              <el-icon><Delete /></el-icon>
            </el-button>
          </div>
          <div v-if="!historyList.length" class="history-empty">暂无历史记录</div>
        </div>
      </aside>

      <!-- 右侧：对话区 -->
      <div class="unified-chat">
        <div class="chat-scroll custom-scroll" ref="scrollRef">
          <div v-if="!messages.length" class="welcome">
            <div class="welcome-icon"><el-icon :size="34"><ChatDotRound /></el-icon></div>
            <p class="welcome-title">统一智能问答</p>
            <p class="welcome-sub">一个问题，自动识别场景：知识问答、指标分析、评估分析</p>
            <div class="welcome-tags">
              <span class="tag">知识问答 · RAG</span>
              <span class="tag">指标分析 · 指标体系</span>
              <span class="tag">评估分析 · 数据/效能/制空权</span>
            </div>
          </div>

          <div v-for="(m, i) in messages" :key="i" :class="['msg', m.role]">
            <div class="avatar">
              <el-avatar v-if="m.role === 'user'" :size="36">我</el-avatar>
              <AssistantAvatar v-else />
            </div>
            <div class="bubble">
              <template v-if="m.role === 'user'">{{ m.content }}</template>
              <template v-else>
                <div v-if="m.scene" class="scene-tag">
                  <el-tag size="small" :type="sceneType(m.scene)" effect="light">{{ sceneLabel(m.scene) }}</el-tag>
                </div>
                <div v-if="m.content" class="answer" v-html="renderMarkdown(m.content)"></div>
                <div v-if="m.references && m.references.length" class="refs">
                  <div class="refs-title">参考资料</div>
                  <div v-for="ref in m.references" :key="ref.index" class="ref-item">[{{ ref.index }}] {{ ref.title }}</div>
                </div>
                <div v-if="m.rows && m.rows.length" class="result-table">
                  <el-table :data="m.rows" size="small" border max-height="300">
                    <el-table-column v-for="col in m.columns" :key="col" :prop="col" :label="col" min-width="110" show-overflow-tooltip />
                  </el-table>
                </div>
                <div v-if="m.steps && m.steps.length" class="steps">
                  <div v-for="s in m.steps" :key="s.step" class="step">
                    <span :class="['step-dot', s.status === 'completed' ? 'ok' : s.status === 'error' ? 'err' : '']"></span>
                    <span class="step-text">{{ s.description }}</span>
                  </div>
                </div>
                <div v-if="m.loading" class="loading">分析中...</div>
              </template>
            </div>
          </div>
        </div>

        <div class="composer">
          <el-input
            v-model="input"
            type="textarea"
            :rows="2"
            placeholder="输入问题，例如：制空权对比 / 什么是战备完好率 / 构建红方作战评估指标体系"
            @keydown.enter.exact.prevent="submit"
          />
          <el-button type="primary" :loading="loading" :disabled="!input.trim()" @click="submit">
            <el-icon><Promotion /></el-icon> 发送
          </el-button>
        </div>
      </div>
    </div>
  </Layout>
</template>

<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ChatDotRound, Promotion, Plus, Document, Delete } from '@element-plus/icons-vue'
import Layout from '@/components/Layout.vue'
import AssistantAvatar from '@/components/AssistantAvatar.vue'
import { renderMarkdown } from '@/utils/markdown'

interface Msg {
  role: 'user' | 'assistant'
  content: string
  scene?: string
  references?: Array<{ index: number; title: string }>
  rows?: any[]
  columns?: string[]
  steps?: any[]
  loading?: boolean
}

const LS_SESSION_ID = 'unified_session_id'

const input = ref('')
const loading = ref(false)
const messages = ref<Msg[]>([])
const scrollRef = ref<HTMLElement | null>(null)
const route = useRoute()
const sessionId = ref(localStorage.getItem(LS_SESSION_ID) || '')
const historyList = ref<Array<{ id: string; title: string; time: string }>>([])

const sceneLabel = (scene: string) => ({
  knowledge_qa: '知识问答',
  indicator_analysis: '指标分析',
  evaluation: '评估分析',
  general_chat: '通用问答'
} as Record<string, string>)[scene] || scene

const sceneType = (scene: string) => {
  if (scene === 'evaluation') return 'warning'
  if (scene === 'indicator_analysis') return 'primary'
  return 'info'
}

const persistSession = () => {
  if (sessionId.value) localStorage.setItem(LS_SESSION_ID, sessionId.value)
  else localStorage.removeItem(LS_SESSION_ID)
}

const scrollBottom = () => {
  nextTick(() => scrollRef.value?.scrollTo({ top: scrollRef.value.scrollHeight, behavior: 'smooth' }))
}

const loadHistoryList = async () => {
  try {
    const res = await fetch('/api/unified/history')
    const data = await res.json()
    historyList.value = data.history || []
  } catch { /* 忽略 */ }
}

const newSession = async () => {
  try {
    const res = await fetch('/api/unified/session/new', { method: 'POST' })
    const data = await res.json()
    sessionId.value = data.session_id || ''
    messages.value = []
    persistSession()
  } catch { /* 忽略 */ }
}

const loadHistory = async (item: { id: string }) => {
  try {
    const res = await fetch(`/api/unified/session/${item.id}`)
    const data = await res.json()
    if (data.success && data.session) {
      sessionId.value = item.id
      messages.value = []
      for (const turn of data.session.turns || []) {
        if (turn.question) messages.value.push({ role: 'user', content: turn.question })
        messages.value.push({ role: 'assistant', content: turn.answer || '', scene: turn.scene || 'general_chat' })
      }
      persistSession()
      scrollBottom()
    }
  } catch {
    ElMessage.warning('历史会话加载失败')
  }
}

const removeHistory = async (id: string) => {
  try {
    await fetch(`/api/unified/session/${id}`, { method: 'DELETE' })
    if (sessionId.value === id) {
      sessionId.value = ''
      messages.value = []
      persistSession()
    }
    loadHistoryList()
  } catch {
    ElMessage.warning('删除失败')
  }
}

async function submit() {
  const q = input.value.trim()
  if (!q || loading.value) return
  input.value = ''
  messages.value.push({ role: 'user', content: q })
  const aiMsg: Msg = { role: 'assistant', content: '', loading: true }
  messages.value.push(aiMsg)
  loading.value = true
  scrollBottom()

  try {
    const response = await fetch('/api/unified/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: q, sessionId: sessionId.value || undefined })
    })
    if (!response.ok || !response.body) {
      aiMsg.content = `请求失败（HTTP ${response.status}）`
      aiMsg.loading = false
      return
    }

    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    const refs: Array<{ index: number; title: string }> = []
    const steps: any[] = []
    let rows: any[] = []
    let columns: string[] = []
    let finalAnswer = ''

    const apply = () => {
      aiMsg.references = refs
      aiMsg.steps = steps
      aiMsg.rows = rows
      aiMsg.columns = columns
      aiMsg.content = finalAnswer
    }

    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let idx
      while ((idx = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, idx).trim()
        buffer = buffer.slice(idx + 1)
        if (!line) continue
        let obj: any = null
        if (line.startsWith('data:')) {
          const payload = line.slice(5).trim()
          if (!payload || payload === '[DONE]') continue
          try { obj = JSON.parse(payload) } catch { continue }
        } else {
          try { obj = JSON.parse(line) } catch { continue }
        }
        if (!obj) continue

        const type = obj.type
        if (obj.sessionId) sessionId.value = obj.sessionId
        if (obj.scene) aiMsg.scene = obj.scene
        if (obj.references) refs.push(...obj.references)
        if (type === 'delta' && obj.content) finalAnswer += obj.content
        if (type === 'step' && obj.step) {
          const s = obj.step
          const exists = steps.findIndex(x => x.step === s.step)
          if (exists >= 0) steps[exists] = s; else steps.push(s)
        }
        if (type === 'result' && obj.result) {
          const r = obj.result
          if (r.final_answer) finalAnswer = r.final_answer
          if (Array.isArray(r.rawResults)) { rows = r.rawResults; columns = r.columns || Object.keys(rows[0] || {}) }
          if (obj.final_answer) finalAnswer = obj.final_answer
        }
        apply()
      }
    }
    if (!finalAnswer) finalAnswer = '已完成分析（未返回文本结论）'
    apply()
  } catch (e: any) {
    aiMsg.content = e?.message || '请求失败'
  } finally {
    aiMsg.loading = false
    loading.value = false
    apply()
    persistSession()
    loadHistoryList()
    scrollBottom()
  }
}

onMounted(() => {
  loadHistoryList()
  const q = route.query.q as string
  if (q) {
    input.value = q
    nextTick(() => submit())
  }
})
</script>

<style scoped>
.unified-wrap { display: flex; height: 100%; }
.history-side { flex: 0 0 240px; display: flex; flex-direction: column; border-right: 1px solid #e5e7eb; background: #fff; }
.history-head { display: flex; align-items: center; justify-content: space-between; padding: 12px 14px; border-bottom: 1px solid #eef2f6; }
.history-title { font-size: 13px; font-weight: 600; color: #111827; }
.history-list { flex: 1; min-height: 0; overflow-y: auto; padding: 8px; }
.history-item { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 8px; cursor: pointer; }
.history-item:hover { background: #f8fafc; }
.history-item.active { background: #eef2ff; }
.history-content { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.history-item-title { font-size: 13px; color: #111827; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.history-item-time { font-size: 11px; color: #94a3b8; }
.history-del { opacity: 0; }
.history-item:hover .history-del { opacity: 1; }
.history-empty { padding: 24px 0; text-align: center; color: #94a3b8; font-size: 12px; }
.unified-chat { flex: 1; min-width: 0; display: flex; flex-direction: column; max-width: 860px; margin: 0 auto; }
.chat-scroll { flex: 1; min-height: 0; overflow-y: auto; padding: 24px 20px; }
.welcome { display: flex; flex-direction: column; align-items: center; gap: 10px; padding-top: 60px; color: #64748b; }
.welcome-icon { color: #8b5cf6; }
.welcome-title { font-size: 20px; font-weight: 600; color: #111827; margin: 0; }
.welcome-sub { font-size: 13px; margin: 0; }
.welcome-tags { display: flex; gap: 8px; flex-wrap: wrap; justify-content: center; }
.tag { padding: 4px 10px; border-radius: 999px; background: #f1f5f9; color: #64748b; font-size: 12px; }
.msg { display: flex; gap: 10px; margin-bottom: 20px; }
.msg.user { flex-direction: row-reverse; }
.bubble { max-width: 82%; min-width: 0; }
.msg.user .bubble { background: #8b5cf6; color: #fff; padding: 10px 14px; border-radius: 12px 12px 2px 12px; white-space: pre-wrap; word-break: break-word; }
.msg.assistant .bubble { padding: 4px 0; }
.scene-tag { margin-bottom: 8px; }
.answer { line-height: 1.8; color: #111827; word-break: break-word; }
.refs { margin-top: 10px; padding: 10px 12px; background: #f8fafc; border-radius: 8px; font-size: 12px; color: #64748b; }
.refs-title { font-weight: 600; margin-bottom: 4px; color: #374151; }
.ref-item { line-height: 1.7; }
.result-table { margin-top: 10px; }
.steps { margin-top: 8px; display: flex; flex-direction: column; gap: 6px; }
.step { display: flex; align-items: center; gap: 8px; font-size: 12px; color: #64748b; }
.step-dot { width: 8px; height: 8px; border-radius: 50%; background: #cbd5e1; flex-shrink: 0; }
.step-dot.ok { background: #10b981; }
.step-dot.err { background: #ef4444; }
.loading { color: #94a3b8; font-size: 13px; }
.composer { display: flex; gap: 10px; padding: 16px 20px; border-top: 1px solid #eef2f6; }
.composer .el-input { flex: 1; }
</style>
