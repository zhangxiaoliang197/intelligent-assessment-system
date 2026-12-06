<template>
  <Layout>
    <div class="topic-customize">
      <!-- 左侧：交互对话 -->
      <aside class="topic-side">
        <div class="side-head">
          <div class="side-title">
            <el-icon color="#8b5cf6"><DataAnalysis /></el-icon>
            <span>专题定制</span>
          </div>
          <div class="side-actions">
            <el-button size="small" @click="openHistory">历史专题</el-button>
            <el-button size="small" type="primary" :disabled="!blocks.length" @click="saveTopic">保存专题</el-button>
          </div>
        </div>

        <div class="chat-area custom-scroll" ref="chatArea">
          <div v-if="!messages.length" class="chat-welcome">
            <p class="welcome-title">用对话定制你的可视化分析界面</p>
            <p class="welcome-sub">逐个告诉我要展示什么，例如：</p>
            <div class="welcome-examples">
              <button v-for="ex in examples" :key="ex" class="example-chip" @click="quickAsk(ex)">{{ ex }}</button>
            </div>
          </div>

          <div v-for="(m, i) in messages" :key="i" :class="['msg', m.role]">
            <div class="msg-bubble">{{ m.content }}</div>
          </div>

          <div v-if="generating" class="msg assistant">
            <div class="msg-bubble loading">生成中...</div>
          </div>
        </div>

        <div class="composer">
          <el-input
            v-model="input"
            type="textarea"
            :rows="2"
            placeholder="例如：展示红方各基地战备完好率柱状图"
            @keydown.enter.exact.prevent="submit"
          />
          <el-button type="primary" :loading="generating" :disabled="!input.trim()" @click="submit">生成</el-button>
        </div>
      </aside>

      <!-- 右侧：实时预览 dashboard -->
      <main class="topic-main">
        <div class="main-head">
          <span class="main-title">{{ topicTitle || '可视化预览' }}</span>
          <span class="main-meta">{{ blocks.length }} 个板块</span>
        </div>
        <TopicBoard :blocks="blocks" @remove="removeBlock" />
      </main>
    </div>

    <!-- 历史专题抽屉 -->
    <el-drawer v-model="historyVisible" title="历史专题" size="360px" append-to-body>
      <div v-if="!topics.length" class="history-empty">暂无保存的专题</div>
      <div v-else class="history-list">
        <div v-for="t in topics" :key="t.id" class="history-item">
          <div class="history-main" @click="openTopic(t)">
            <div class="history-title">{{ t.title }}</div>
            <div class="history-meta">{{ t.blockCount }} 个板块 · {{ t.createdAt }}</div>
          </div>
          <div class="history-actions">
            <el-button link size="small" type="primary" @click="copyShareLink(t)">分享</el-button>
            <el-button link size="small" type="danger" @click="removeTopic(t)">删除</el-button>
          </div>
        </div>
      </div>
    </el-drawer>
  </Layout>
</template>

<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { DataAnalysis } from '@element-plus/icons-vue'
import Layout from '@/components/Layout.vue'
import TopicBoard from '@/components/evaluation/TopicBoard.vue'
import api from '@/services/api'

const route = useRoute()
const router = useRouter()

const input = ref('')
const generating = ref(false)
const blocks = ref<any[]>([])
const messages = ref<Array<{ role: 'user' | 'assistant'; content: string }>>([])
const topicTitle = ref('')
const chatArea = ref<HTMLElement | null>(null)
const currentTopicId = ref('')
const historyVisible = ref(false)
const topics = ref<any[]>([])

const examples = [
  '展示红蓝双方制空权指数对比柱状图',
  '展示红方各基地战备完好率',
  '展示红方各基地任务完成率表格',
  '展示蓝方出动架次',
  '展示红方各基地雷达保障时长'
]

const scrollChat = () => {
  nextTick(() => { chatArea.value?.scrollTo({ top: chatArea.value.scrollHeight, behavior: 'smooth' }) })
}

async function submit() {
  const q = input.value.trim()
  if (!q || generating.value) return
  messages.value.push({ role: 'user', content: q })
  input.value = ''
  scrollChat()
  generating.value = true
  try {
    const res: any = await api.post('/topic/generate', { query: q, title: topicTitle.value || q })
    const block = res?.block
    if (block) {
      blocks.value.push(block)
      messages.value.push({ role: 'assistant', content: `已生成板块：${block.title}` })
      if (!topicTitle.value) topicTitle.value = q.slice(0, 20)
    } else {
      messages.value.push({ role: 'assistant', content: '未识别到可生成的内容，换个说法试试' })
    }
  } catch (e: any) {
    messages.value.push({ role: 'assistant', content: e?.serverMessage || '生成失败' })
  } finally {
    generating.value = false
    scrollChat()
  }
}

function quickAsk(q: string) {
  input.value = q
  submit()
}

function removeBlock(id: string) {
  blocks.value = blocks.value.filter(b => b.id !== id)
}

async function saveTopic() {
  if (!blocks.value.length) return
  try {
    const res: any = await api.post('/topic/save', {
      id: currentTopicId.value || '',
      title: topicTitle.value || '未命名专题',
      blocks: blocks.value
    })
    const id = res?.id
    if (id) {
      currentTopicId.value = id
      await loadTopics()
      historyVisible.value = false
      const url = `${location.origin}/topic/view/${id}`
      ElMessage.success({ message: `专题已保存，共享链接：${url}`, duration: 8000, showClose: true })
    }
  } catch (e: any) {
    ElMessage.error(e?.serverMessage || '保存失败')
  }
}

async function loadTopics() {
  try {
    const res: any = await api.get('/topic/list')
    topics.value = res?.topics || []
  } catch { /* 忽略 */ }
}

function openHistory() {
  loadTopics()
  historyVisible.value = true
}

async function openTopic(t: any) {
  historyVisible.value = false
  await loadTopic(t.id)
}

async function removeTopic(t: any) {
  try {
    await api.delete(`/topic/${t.id}`)
    ElMessage.success('专题已删除')
    if (currentTopicId.value === t.id) {
      currentTopicId.value = ''
      blocks.value = []
      messages.value = []
      topicTitle.value = ''
    }
    await loadTopics()
  } catch (e: any) {
    ElMessage.error(e?.serverMessage || '删除失败')
  }
}

function copyShareLink(t: any) {
  const url = `${location.origin}/topic/view/${t.id}`
  navigator.clipboard?.writeText(url).then(() => {
    ElMessage.success('共享链接已复制')
  }).catch(() => {
    ElMessage({ message: `共享链接：${url}`, duration: 8000, showClose: true })
  })
}

async function loadTopic(id: string) {
  try {
    const res: any = await api.get(`/topic/${id}`)
    const data = res?.data
    if (data) {
      currentTopicId.value = id
      topicTitle.value = data.title || ''
      blocks.value = data.blocks || []
    }
  } catch {
    ElMessage.warning('专题不存在或加载失败')
  }
}

onMounted(() => {
  loadTopics()
  const id = route.query.id as string
  if (id) loadTopic(id)
})
</script>

<style scoped>
.topic-customize { display: flex; height: 100%; min-height: 0; }
.topic-side { flex: 0 0 42%; min-width: 0; display: flex; flex-direction: column; border-right: 1px solid #e5e7eb; background: #fff; }
.side-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 12px 16px; border-bottom: 1px solid #eef2f6; }
.side-title { display: flex; align-items: center; gap: 8px; font-size: 15px; font-weight: 600; color: #111827; }
.chat-area { flex: 1; min-height: 0; overflow-y: auto; padding: 16px; }
.chat-welcome { display: flex; flex-direction: column; gap: 8px; }
.welcome-title { font-size: 15px; font-weight: 600; color: #111827; margin: 0; }
.welcome-sub { font-size: 12px; color: #6b7280; margin: 4px 0; }
.welcome-examples { display: flex; flex-direction: column; gap: 6px; }
.example-chip { text-align: left; padding: 8px 12px; border: 1px solid #e5e7eb; border-radius: 8px; background: #f8fafc; color: #374151; font-size: 13px; cursor: pointer; }
.example-chip:hover { border-color: #8b5cf6; background: #f5f3ff; }
.msg { display: flex; margin-bottom: 10px; }
.msg.user { justify-content: flex-end; }
.msg-bubble { max-width: 85%; padding: 8px 12px; border-radius: 10px; font-size: 13px; line-height: 1.6; white-space: pre-wrap; word-break: break-word; }
.msg.user .msg-bubble { background: #8b5cf6; color: #fff; border-top-right-radius: 2px; }
.msg.assistant .msg-bubble { background: #f1f5f9; color: #111827; border-top-left-radius: 2px; }
.msg-bubble.loading { color: #94a3b8; }
.composer { display: flex; gap: 8px; padding: 12px; border-top: 1px solid #eef2f6; }
.composer .el-input { flex: 1; }
.topic-main { flex: 1; min-width: 0; display: flex; flex-direction: column; padding: 16px; }
.main-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 12px; }
.main-title { font-size: 15px; font-weight: 600; color: #111827; }
.main-meta { font-size: 12px; color: #94a3b8; }
.history-empty { padding: 40px 0; text-align: center; color: #94a3b8; font-size: 13px; }
.history-list { display: flex; flex-direction: column; gap: 8px; }
.history-item { display: flex; align-items: center; gap: 8px; padding: 10px 12px; border: 1px solid #e5e7eb; border-radius: 10px; }
.history-main { flex: 1; min-width: 0; cursor: pointer; }
.history-title { font-size: 13px; font-weight: 600; color: #111827; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.history-meta { font-size: 12px; color: #94a3b8; margin-top: 3px; }
.history-actions { flex-shrink: 0; display: flex; flex-direction: column; }
</style>
