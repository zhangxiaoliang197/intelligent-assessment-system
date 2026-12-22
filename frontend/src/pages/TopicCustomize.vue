<template>
  <Layout>
    <div class="topic-customize">
      <!-- 左侧：交互对话 -->
      <aside class="topic-side">
        <div class="side-head">
          <div class="side-title">
            <el-icon color="#0C84F0"><DataAnalysis /></el-icon>
            <span>专题定制</span>
          </div>
          <div class="side-actions">
            <!-- 数据源选择：与其他模块一致，必须选择可用数据源 -->
            <span class="ds-label">数据源：</span>
            <el-select
              v-model="selectedDataSourceId"
              size="small"
              placeholder="选择数据源"
              class="ds-select"
              @change="onDataSourceChange"
            >
              <el-option
                v-for="ds in dataSources"
                :key="ds.id"
                :label="ds.status === 'available' ? ds.name : `${ds.name}（不可用）`"
                :value="ds.id"
                :disabled="ds.status !== 'available'"
              />
            </el-select>
            <el-button size="small" @click="openHistory">历史专题</el-button>
            <el-button size="small" type="primary" :loading="savingTopic" :disabled="!boardBlocks.length" @click="saveTopic">保存专题</el-button>
          </div>
        </div>

        <!-- 会话切换：新建 / 选择历史对话 -->
        <div class="side-convs">
          <el-select
            v-model="currentConvId"
            size="small"
            placeholder="选择对话"
            class="conv-select"
            @change="switchConversation"
          >
            <el-option
              v-for="c in conversations"
              :key="c.id"
              :label="c.title || '新对话'"
              :value="c.id"
            />
          </el-select>
          <el-button size="small" type="primary" plain @click="newConversation">新建对话</el-button>
          <el-button
            size="small"
            text
            :disabled="!currentConvId"
            @click="removeConversation"
          >删除</el-button>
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
            <!-- 澄清交互：可点选候选选项，点选后拼接原问题发送 -->
            <div v-if="m.clarify?.options?.length" class="clarify-options">
              <button
                v-for="opt in m.clarify.options"
                :key="opt.value"
                class="clarify-chip"
                :disabled="!!clarifyAnswered[i] || generating"
                @click="answerClarify(i, opt)"
              >{{ opt.label }}</button>
            </div>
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
            :disabled="!selectedDataSourceId"
            :placeholder="selectedDataSourceId ? '例如：展示红方各基地战备完好率柱状图' : '请先选择可用数据源'"
            @keydown.enter.exact.prevent="submit"
          />
          <el-button type="primary" :loading="generating" :disabled="!input.trim() || !selectedDataSourceId" @click="submit">生成</el-button>
        </div>

        <!-- 五模块统一切换栏：位于左侧输入框下方文档流内，不遮挡右侧看板 -->
        <div class="topic-switch-bar">
          <ToolSwitchBar />
        </div>
      </aside>

      <!-- 右侧：实时预览 dashboard -->
      <main class="topic-main">
        <div class="main-head">
          <div class="main-title-wrap">
            <span class="main-title">{{ topicTitle || '可视化预览' }}</span>
            <!-- 地图入口：标题（新建会话时显示「新对话」）右侧紧邻地图符号，点击打开全新全屏地图页 -->
            <el-button
              class="map-entry-btn"
              size="small"
              text
              :disabled="!canOpenMap"
              :title="mapEntryTitle"
              aria-label="打开专题地图"
              @click="openTopicMap"
            >
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <path d="M9 4 3 6v14l6-2 6 2 6-2V4l-6 2-6-2Z" />
                <path d="M9 4v14" />
                <path d="M15 6v14" />
              </svg>
            </el-button>
          </div>
          <div class="main-head-right">
            <span v-if="lastUpdated" class="main-meta">更新于 {{ lastUpdated }}</span>
            <el-button size="small" :loading="refreshing" :disabled="!boardBlocks.length" @click="refreshNow">刷新</el-button>
            <span class="main-meta">{{ boardBlocks.length }} 个板块</span>
          </div>
        </div>
        <TopicBoard
          :blocks="boardBlocks"
          :highlight-id="highlightBlockId"
          :show-source="false"
          :normalize-half-width="hasHiddenMapBlock"
          @remove="removeBlock"
          @update="onBlockUpdate"
          @layout-change="onLayoutChange"
          @open-detail="openBlockDetail"
          @filter-change="onBlockFilterChange"
        />
      </main>
    </div>

    <!-- 卡片数据表与 SQL 下钻弹窗 -->
    <BlockDetailDialog
      v-model="detailVisible"
      :block="detailBlock"
      :conversation-id="currentConvId"
      :topic-id="currentTopicId"
      @saved="onBlockDetailSaved"
    />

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
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { DataAnalysis } from '@element-plus/icons-vue'
import Layout from '@/components/Layout.vue'
import ToolSwitchBar from '@/components/ToolSwitchBar.vue'
import TopicBoard from '@/components/evaluation/TopicBoard.vue'
import BlockDetailDialog from '@/components/evaluation/BlockDetailDialog.vue'
import { useTopicAutoRefresh } from '@/composables/useTopicAutoRefresh'
import api from '@/services/api'
import { publishTopicMapMessage, subscribeTopicMapMessages, type TopicMapMessage } from '@/utils/topicMapChannel'
import { openTopicMapWindow } from '@/utils/topicMapWindow'

const route = useRoute()
const router = useRouter()

const input = ref('')
const generating = ref(false)
// 首轮专题标题最大字符数（与后端 TOPIC_TITLE_MAX_CHARS 展示口径一致，避免过长标题）
const TOPIC_TITLE_MAX_CHARS = 40
// 用户保存专题时自定义名称的最大字符数（后端接口上限 200）
const TOPIC_SAVE_TITLE_MAX_CHARS = 100
// 专题长耗时接口（提问生成/刷新/筛选切换）单独放宽超时：意图路由走大模型可能超过 30 秒，
// 全局 30 秒超时会前端报错但后端仍成功落库，造成"报错却有结果"的错位体验
const TOPIC_API_TIMEOUT_MS = 120000
const blocks = ref<any[]>([])
const messages = ref<Array<{
  role: 'user' | 'assistant'
  content: string
  // 澄清交互：assistant 消息可携带结构化问题与候选选项，前端渲染可点选 chips
  clarify?: { question: string; options: Array<{ label: string; value: string }> }
}>>([])
// 已点选的澄清选项（消息下标 -> true），防止重复提交
const clarifyAnswered = ref<Record<number, boolean>>({})
const topicTitle = ref('')
// 保存专题请求进行中：禁用按钮避免重复提交产生多条专题
const savingTopic = ref(false)
const chatArea = ref<HTMLElement | null>(null)
const currentTopicId = ref('')
// 是否处于历史专题查看模式：决定自动刷新请求打向专题接口还是会话接口
const viewingTopic = ref(false)
const historyVisible = ref(false)
const topics = ref<any[]>([])
const conversations = ref<any[]>([])
const currentConvId = ref('')
const dataSources = ref<Array<any>>([])
const selectedDataSourceId = ref('')
const selectedDataSourceName = ref('')
// 右侧看板只展示非地图卡片；地图块独立到全新标签页地图页展示，仍保留在 blocks 中用于同步与恢复
const boardBlocks = computed(() => blocks.value.filter((b: any) => b && String(b.type || '') !== 'map'))
const hasHiddenMapBlock = computed(() => blocks.value.some((b: any) => b && String(b.type || '') === 'map'))
const canOpenMap = computed(() => {
  if (viewingTopic.value) return !!currentTopicId.value
  return !!currentConvId.value
})
const mapEntryTitle = computed(() => {
  if (viewingTopic.value) return currentTopicId.value ? '打开专题地图（新标签页）' : '请先打开一个历史专题'
  if (!currentConvId.value) return '请先进入一个对话'
  return '打开专题地图（新标签页）'
})
// 本轮被原地更新的卡片 id：用于触发高亮与滚动定位反馈
const highlightBlockId = ref('')
let highlightTimer: ReturnType<typeof setTimeout> | null = null

/** 高亮并定位被原地更新的卡片，短时间后自动取消高亮。 */
function flashUpdatedBlock(blockId: string, scroll = true) {
  highlightBlockId.value = blockId
  if (highlightTimer) clearTimeout(highlightTimer)
  highlightTimer = setTimeout(() => { highlightBlockId.value = '' }, 1900)
  if (!scroll) return
  nextTick(() => {
    const el = document.querySelector(`.topic-block[data-block-id="${blockId}"]`) as HTMLElement | null
    el?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  })
}

/** 打开独立全屏地图页（全新浏览器标签页），按当前会话或历史专题 id 绑定并自动恢复已有图层。 */
function openTopicMap() {
  if (!canOpenMap.value) {
    ElMessage.warning(mapEntryTitle.value)
    return
  }
  const query = viewingTopic.value && currentTopicId.value
    ? { topicId: currentTopicId.value }
    : { convId: currentConvId.value }
  const href = router.resolve({ name: 'TopicMap', query }).href
  const opened = openTopicMapWindow(href, String(query.topicId || query.convId || ''))
  if (!opened) {
    ElMessage.warning('浏览器拦截了新窗口，请允许本站弹出窗口后重试')
  }
}

/** 把当前会话地图块（或空状态）推送到同源地图标签页。 */
function publishCurrentMapState() {
  if (!currentConvId.value) return
  const mapBlock = blocks.value.find((b: any) => b && String(b.type || '') === 'map') || null
  publishTopicMapMessage({
    type: 'map-state',
    source: 'main',
    convId: currentConvId.value,
    mapBlock,
  })
}

/** 通知指定会话的地图页清空图层回到默认地图。 */
function publishMapClear(convId: string) {
  if (!convId) return
  publishTopicMapMessage({ type: 'map-clear', source: 'main', convId })
}

/** 当前查看范围：历史专题模式或会话模式；用于给刷新请求打标并丢弃过期响应。 */
function currentScope() {
    if (viewingTopic.value && currentTopicId.value) return `topic:${currentTopicId.value}`
    if (currentConvId.value) return `conv:${currentConvId.value}`
    return ''
}

/** 应用刷新接口返回结果：更新变化板块、保留失败板块旧数据并标记状态。 */
function applyRefreshResult(res: any) {
    // 响应返回时查看范围已切换（如会话切到专题），丢弃旧请求结果避免覆盖新数据
    if (!res?.__scope || res.__scope !== currentScope()) return
    const entries = Array.isArray(res?.blocks) ? res.blocks : []
    const errors = Array.isArray(res?.errors) ? res.errors : []
    const entryMap = new Map<string, any>()
    for (const item of entries) entryMap.set(String(item?.id), item)
    const errorMap = new Map<string, any>()
    for (const item of errors) errorMap.set(String(item?.id), item)
    blocks.value = blocks.value.map((b: any) => {
        const entry = entryMap.get(String(b.id))
        const err = errorMap.get(String(b.id))
        if (entry?.block) return { ...entry.block, layout: entry.block.layout || b.layout }
        if (entry?.refreshable === false) {
            return { ...b, stale: true, refreshError: entry.message || '该板块为旧版快照，请重新生成' }
        }
        if (entry?.unchanged) {
            return { ...b, refreshedAt: entry.refreshedAt || b.refreshedAt, stale: false, refreshError: '' }
        }
        if (err) {
            return { ...b, stale: true, refreshError: err.message || '刷新失败' }
        }
        return b
    })
}

const { refreshNow, lastUpdated, refreshing } = useTopicAutoRefresh({
    fetcher: (blockIds, knownHashes) => {
        // 历史专题模式调用专题刷新接口，会话模式调用会话刷新接口，避免请求落到无关会话
        if (viewingTopic.value && currentTopicId.value) {
            const scope = `topic:${currentTopicId.value}`
            return api.post(`/topic/${currentTopicId.value}/refresh`, { blockIds, knownHashes }, { timeout: TOPIC_API_TIMEOUT_MS })
                .then((res: any) => ({ ...(res || {}), __scope: scope }))
        }
        if (!currentConvId.value) return Promise.resolve({ blocks: [], errors: [], __scope: '' })
        const scope = `conv:${currentConvId.value}`
        return api.post(`/topic/conversations/${currentConvId.value}/refresh`, { blockIds, knownHashes }, { timeout: TOPIC_API_TIMEOUT_MS })
            .then((res: any) => ({ ...(res || {}), __scope: scope }))
    },
    // 地图块刷新由独立地图页负责，主页面只刷新右侧看板非地图卡片
    getBlocks: () => boardBlocks.value,
    applyResult: applyRefreshResult,
})

const detailVisible = ref(false)
const detailBlock = ref<any>(null)

/** 打开卡片数据表与 SQL 下钻弹窗。 */
function openBlockDetail(block: any) {
    if (!block?.id) return
    detailBlock.value = block
    detailVisible.value = true
}

/** SQL 保存成功后用后端返回的新卡片替换画布中的同 id 卡片，保留画布布局。 */
function onBlockDetailSaved(updated: any) {
    if (!updated?.id) return
    blocks.value = blocks.value.map((b: any) => (
        String(b.id) === String(updated.id)
            ? { ...updated, layout: updated.layout || b.layout }
            : b
    ))
}

/** 卡片右上角切换图表类型：由后端校验数据兼容性并持久化，成功后替换同 id 卡片。 */
async function onBlockUpdate(payload: { id: string; patch: Record<string, any> }) {
    const template = String(payload?.patch?.type || '').trim()
    if (!payload?.id || !template) return
    const locator: Record<string, any> = { blockId: payload.id, template }
    if (viewingTopic.value && currentTopicId.value) {
        locator.topicId = currentTopicId.value
    } else if (currentConvId.value) {
        locator.conversationId = currentConvId.value
    } else {
        ElMessage.warning('当前页面无法保存图表类型')
        return
    }
    try {
        const res: any = await api.post('/topic/blocks/template', locator, { timeout: TOPIC_API_TIMEOUT_MS })
        const updated = res?.data?.block
        if (!updated?.id) {
            ElMessage.warning('图表类型切换失败')
            return
        }
        blocks.value = blocks.value.map((b: any) => (
            String(b.id) === String(updated.id)
                ? { ...updated, layout: updated.layout || b.layout }
                : b
        ))
        flashUpdatedBlock(String(updated.id), String(updated.type || '') !== 'map')
    } catch (e: any) {
        ElMessage.warning(e?.serverMessage || e?.message || '图表类型切换失败')
    }
}

let layoutSaveTimer: ReturnType<typeof setTimeout> | null = null

/** 保存最新画布布局：会话写入 extraData，已保存专题写入专题 JSON，页面刷新后不回弹。 */
async function persistLayout(layouts: Record<string, { x: number; y: number; w: number; h: number }>) {
    try {
        if (currentConvId.value) {
            await api.put(`/topic/conversations/${currentConvId.value}/layout`, { layouts })
        }
        if (currentTopicId.value) {
            await api.put(`/topic/${currentTopicId.value}/layout`, { layouts })
        }
    } catch { /* 布局保存失败不阻塞交互，下次拖动会再次保存 */ }
}

/** 拖动/缩放结束后同步布局到 block.layout 并延迟持久化。 */
function onLayoutChange(layout: Array<{ i: string; x: number; y: number; w: number; h: number }>) {
    const layoutMap = new Map<string, { x: number; y: number; w: number; h: number }>()
    const layouts: Record<string, { x: number; y: number; w: number; h: number }> = {}
    for (const l of layout || []) {
        const id = String(l.i)
        const item = { x: Number(l.x), y: Number(l.y), w: Number(l.w), h: Number(l.h) }
        layoutMap.set(id, item)
        layouts[id] = item
    }
    blocks.value = blocks.value.map((b: any) => {
        // 地图卡片固定右半屏不参与布局持久化
        if (b.type === 'map') return b
        const l = layoutMap.get(String(b.id))
        return l ? { ...b, layout: l } : b
    })
    if (layoutSaveTimer) clearTimeout(layoutSaveTimer)
    layoutSaveTimer = setTimeout(() => { persistLayout(layouts) }, 400)
}

let mapChannelUnsubscribe: (() => void) | null = null

/** 接收地图页刷新/保存 SQL 后回传的最新地图块，保持主页面隐藏地图块与专题保存内容一致。 */
function onMapChannelMessage(message: TopicMapMessage) {
    if (!message || message.source !== 'map') return
    if (message.type !== 'map-state' || !message.mapBlock) return
    const matchesConv = !!currentConvId.value && String(message.convId || '') === currentConvId.value
    const matchesTopic = viewingTopic.value
        && !!currentTopicId.value
        && String(message.topicId || '') === currentTopicId.value
    if (!matchesConv && !matchesTopic) return
    const nextBlock = message.mapBlock
    const idx = blocks.value.findIndex((b: any) => b && String(b.type || '') === 'map')
    if (idx >= 0) {
        blocks.value.splice(idx, 1, { ...nextBlock, layout: nextBlock.layout || blocks.value[idx].layout })
    } else {
        blocks.value.push(nextBlock)
    }
}

onMounted(() => {
    mapChannelUnsubscribe = subscribeTopicMapMessages(onMapChannelMessage)
})

onBeforeUnmount(() => {
    if (layoutSaveTimer) clearTimeout(layoutSaveTimer)
    if (highlightTimer) clearTimeout(highlightTimer)
    if (mapChannelUnsubscribe) {
        mapChannelUnsubscribe()
        mapChannelUnsubscribe = null
    }
})

async function loadDataSources() {
    try {
        const res: any = await api.get('/evaluation/data-sources')
        const list = res?.dataSources || res?.data?.dataSources || []
        dataSources.value = Array.isArray(list) ? list : []
        if (!selectedDataSourceId.value) {
            const first = dataSources.value.find((d: any) => d.status === 'available')
            if (first) {
                selectedDataSourceId.value = first.id
                selectedDataSourceName.value = first.name || ''
            }
        }
    } catch {
        dataSources.value = []
    }
}

function onDataSourceChange(id: string) {
    const ds = dataSources.value.find((d: any) => d.id === id)
    if (!ds) return
    selectedDataSourceId.value = id
    selectedDataSourceName.value = ds.name || ''
    ElMessage.success('数据源已切换，仅对后续生成的板块生效')
}

const examples = [
  '展示红蓝双方制空权指数对比柱状图',
  '用文字总结红蓝双方制空权对比',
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
  await sendQuestion(q)
}

/** 点选澄清选项：把原问题与所选值拼接成新问题发送 */
async function answerClarify(msgIndex: number, opt: { label: string; value: string }) {
  if (clarifyAnswered.value[msgIndex] || generating.value) return
  // 原问题取该条澄清消息之前最近的一条用户消息
  let origin = ''
  for (let i = msgIndex - 1; i >= 0; i--) {
    if (messages.value[i]?.role === 'user') { origin = messages.value[i].content; break }
  }
  clarifyAnswered.value[msgIndex] = true
  const value = String(opt.value || opt.label || '').trim()
  const question = origin ? `${origin}，${value}` : value
  await sendQuestion(question)
}

async function sendQuestion(q: string) {
  if (!q || generating.value) return
  if (!selectedDataSourceId.value) {
    ElMessage.warning('请先选择可用数据源')
    return
  }
  if (!currentConvId.value) await newConversation()
  if (!currentConvId.value) return

  messages.value.push({ role: 'user', content: q })
  input.value = ''
  scrollChat()
  generating.value = true
  try {
    const res: any = await api.post(`/topic/conversations/${currentConvId.value}/ask`, {
      query: q,
      databaseId: selectedDataSourceId.value,
      databaseName: selectedDataSourceName.value
    }, { timeout: TOPIC_API_TIMEOUT_MS })
    const block = res?.block
    if (block) {
      // 右侧仅展示动态看板板块；文本类回复（寒暄/澄清/失败提示）只进入左侧对话
      const isDashboardBlock = block.type !== 'text'
      if (isDashboardBlock) {
        // 返回的板块 id 已存在（地图追加图层）时替换原卡片，不再新增卡片
        const existIdx = blocks.value.findIndex((b: any) => String(b.id) === String(block.id))
        if (existIdx >= 0) {
          const oldBlock = blocks.value[existIdx]
          blocks.value.splice(existIdx, 1, { ...block, layout: block.layout || oldBlock.layout })
          // 原地更新已有卡片后高亮提示，地图块不在主看板内无需滚动定位
          flashUpdatedBlock(String(block.id), oldBlock.type !== 'map' && block.type !== 'map')
        } else {
          blocks.value.push(block)
        }
        // 地图提问/修订：更新隐藏地图块后立即推送到独立地图页
        if (String(block.type || '') === 'map') {
          publishCurrentMapState()
        }
        if (!topicTitle.value) {
          // 优先使用后端路由纠正后的标题或卡片标题，其次原始问题，按配置长度截断
          const titleSource = String(res?.intent?.displayTitle || block.title || q || '').trim()
          topicTitle.value = titleSource.length > TOPIC_TITLE_MAX_CHARS
            ? `${titleSource.slice(0, TOPIC_TITLE_MAX_CHARS)}…`
            : titleSource
        }
      }
      // 澄清意图：气泡下渲染可点选的候选选项 chips
      const clarify = res?.clarify && res.clarify.question
        ? {
            question: String(res.clarify.question),
            options: Array.isArray(res.clarify.options) ? res.clarify.options : [],
          }
        : undefined
      messages.value.push({ role: 'assistant', content: res?.reply || block.text || `已生成板块：${block.title}`, clarify })
    } else {
      messages.value.push({ role: 'assistant', content: '未识别到可生成的内容，换个说法试试' })
    }
    await loadConversations()
  } catch (e: any) {
    // 前端超时但后端可能仍在处理并落库：提示用户稍候查看卡片而非笼统报错
    const isTimeout = e?.code === 'ECONNABORTED' || /timeout/i.test(String(e?.message || ''))
    messages.value.push({
      role: 'assistant',
      content: isTimeout
        ? '本轮生成耗时较长（大模型响应慢），请求已转为后台继续处理：稍后右侧出现新卡片即为生成成功，可刷新页面查看，也可以重试。'
        : (e?.serverMessage || '生成失败')
    })
  } finally {
    generating.value = false
    scrollChat()
  }
}

/** 交互式筛选切换（行不含筛选列时）：按新取值调后端重查并原地更新卡片 */
async function onBlockFilterChange(payload: { blockId: string; field: string; value: string }) {
  if (!currentConvId.value || viewingTopic.value) return
  try {
    const res: any = await api.post(`/topic/conversations/${currentConvId.value}/refresh`, {
      blockIds: [payload.blockId],
      knownHashes: {},
      filterField: payload.field,
      filterValue: payload.value
    }, { timeout: TOPIC_API_TIMEOUT_MS })
    const errors = res?.errors || []
    if (errors.length) {
      ElMessage.warning(errors[0]?.message || '筛选切换失败，已保留当前数据')
      return
    }
    const entry = (res?.blocks || []).find((x: any) => x && !x.unchanged && x.block)
    if (entry?.block) {
      const existIdx = blocks.value.findIndex((b: any) => String(b.id) === String(payload.blockId))
      if (existIdx >= 0) {
        const oldBlock = blocks.value[existIdx]
        blocks.value.splice(existIdx, 1, { ...entry.block, layout: entry.block.layout || oldBlock.layout })
      }
    }
  } catch (e: any) {
    ElMessage.warning(e?.serverMessage || '筛选切换失败，已保留当前数据')
  }
}

async function loadConversations() {
  try {
    // 按后端 total 循环加载全部分页（带上限保护），避免只显示前 50 条
    const size = 50
    let page = 1
    let total = 0
    const all: any[] = []
    for (let i = 0; i < 20; i++) {
      const res: any = await api.get(`/topic/conversations?page=${page}&size=${size}`)
      const items = Array.isArray(res?.items) ? res.items : []
      total = Number(res?.total || items.length || 0)
      all.push(...items)
      if (!items.length || all.length >= total) break
      page += 1
    }
    conversations.value = all
    if (total > all.length) {
      // 超出安全上限时保留已加载部分
      console.warn(`[专题定制] 会话列表仅加载前 ${all.length}/${total} 条`)
    }
  } catch { /* 忽略：会话列表不可用不阻塞主流程 */ }
}

async function newConversation() {
  try {
    const res: any = await api.post('/topic/conversations', {
      title: '',
      databaseId: selectedDataSourceId.value,
      databaseName: selectedDataSourceName.value
    })
    const conv = res?.data
    if (conv?.id) {
      currentTopicId.value = ''
      viewingTopic.value = false
      currentConvId.value = conv.id
      messages.value = []
      blocks.value = []
      topicTitle.value = ''
      await loadConversations()
    }
  } catch (e: any) {
    ElMessage.error(e?.serverMessage || '新建对话失败')
  }
}

async function switchConversation(id: string) {
  if (!id) return
  try {
    const res: any = await api.get(`/topic/conversations/${id}`)
    const data = res?.data
    if (!data) return
    // 切回会话模式时清空历史专题绑定，避免刷新请求继续打到专题接口
    currentTopicId.value = ''
    viewingTopic.value = false
    currentConvId.value = id
    topicTitle.value = data.title || ''
    // 兼容旧会话/旧专题：过滤掉历史遗留的文本类 block，右侧只保留动态看板板块
    blocks.value = (data.blocks || []).filter((b: any) => b && b.type !== 'text')
    messages.value = (data.messages || [])
      .filter((m: any) => m && (m.role === 'user' || m.role === 'assistant'))
      .map((m: any) => ({ role: m.role, content: m.content }))
    if (data.databaseId) {
      selectedDataSourceId.value = data.databaseId
      selectedDataSourceName.value = data.databaseName || ''
    }
    scrollChat()
    // 已打开的同会话地图页同步当前已有图层（新开地图页由接口自行恢复）
    if (hasHiddenMapBlock.value) publishCurrentMapState()
    nextTick(() => refreshNow())
  } catch {
    ElMessage.warning('对话加载失败')
  }
}

async function removeConversation() {
  if (!currentConvId.value) return
  try {
    await ElMessageBox.confirm('确定删除当前对话及其全部消息吗？', '提示', { type: 'warning' })
  } catch (e) {
    return // 用户取消
  }
  const removedConvId = currentConvId.value
  try {
    await api.delete(`/topic/conversations/${removedConvId}`)
    publishMapClear(removedConvId)
    ElMessage.success('对话已删除')
    currentConvId.value = ''
    messages.value = []
    blocks.value = []
    topicTitle.value = ''
    await loadConversations()
    if (conversations.value.length) {
      await switchConversation(conversations.value[0].id)
    } else {
      await newConversation()
    }
  } catch (e: any) {
    ElMessage.error(e?.serverMessage || '删除失败')
  }
}

function quickAsk(q: string) {
  input.value = q
  submit()
}

/** 删除卡片：会话模式先调用后端持久化隐藏，成功后再移除本地卡片，避免编号漂移或刷新复活 */
async function removeBlock(id: string) {
  if (!id) return
  if (currentConvId.value && !viewingTopic.value) {
    try {
      await api.delete(`/topic/conversations/${currentConvId.value}/blocks/${id}`)
    } catch (e: any) {
      ElMessage.error(e?.serverMessage || '删除卡片失败，请稍后重试')
      return
    }
  }
  blocks.value = blocks.value.filter(b => String(b.id) !== String(id))
}

async function saveTopic() {
  // 保存专题携带非文本板块（含独立地图页的隐藏地图块），保证历史专题与分享页可恢复地图图层
  if (!boardBlocks.value.length || savingTopic.value) return
  // 保存前让用户自定义专题名称，取消则不保存
  let customTitle = ''
  try {
    const { value } = await ElMessageBox.prompt('请输入专题名称', '保存专题', {
      confirmButtonText: '保存',
      cancelButtonText: '取消',
      inputValue: topicTitle.value || '未命名专题',
      inputPlaceholder: '请输入专题名称',
      inputValidator: (val: string) => {
        const text = String(val || '').trim()
        if (!text) return '专题名称不能为空'
        if (text.length > TOPIC_SAVE_TITLE_MAX_CHARS) return `专题名称不能超过 ${TOPIC_SAVE_TITLE_MAX_CHARS} 个字符`
        return true
      }
    })
    customTitle = String(value || '').trim()
  } catch {
    return // 用户取消保存
  }
  if (!customTitle) return
  savingTopic.value = true
  try {
    let blocksToSave = blocks.value.filter((b: any) => b && String(b.type || '') !== 'text')
    // 历史专题再次保存：取回专题最新地图块合并，避免覆盖地图页刚完成的刷新或 SQL 修改
    if (viewingTopic.value && currentTopicId.value) {
      try {
        const mapRes: any = await api.get(`/topic/${currentTopicId.value}/map`)
        const latestMap = mapRes?.data?.mapBlock
        if (latestMap) {
          blocksToSave = blocksToSave.filter((b: any) => String(b.type || '') !== 'map')
          blocksToSave.push(latestMap)
        }
      } catch { /* 取最新地图失败时沿用本地地图块，不阻塞专题保存 */ }
    }
    const res: any = await api.post('/topic/save', {
      id: currentTopicId.value || '',
      title: customTitle,
      databaseId: selectedDataSourceId.value,
      databaseName: selectedDataSourceName.value,
      blocks: blocksToSave
    })
    const id = res?.id
    if (id) {
      currentTopicId.value = id
      // 同步页面上显示的专题名称，重命名已保存专题后标题立即更新
      topicTitle.value = customTitle
      await loadTopics()
      historyVisible.value = false
      const url = `${location.origin}/topic/view/${id}`
      ElMessage.success({ message: `专题已保存，共享链接：${url}`, duration: 8000, showClose: true })
    }
  } catch (e: any) {
    ElMessage.error(e?.serverMessage || '保存失败')
  } finally {
    savingTopic.value = false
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
      viewingTopic.value = false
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
      // 进入历史专题查看模式：清空会话绑定与对话记录，刷新改为调用专题接口
      viewingTopic.value = true
      currentConvId.value = ''
      messages.value = []
      topicTitle.value = data.title || ''
      // 兼容旧会话/旧专题：过滤掉历史遗留的文本类 block，右侧只保留动态看板板块
      blocks.value = (data.blocks || []).filter((b: any) => b && b.type !== 'text')
      if (data.databaseId) {
        selectedDataSourceId.value = data.databaseId
        selectedDataSourceName.value = data.databaseName || ''
      }
      nextTick(() => refreshNow())
    }
  } catch {
    ElMessage.warning('专题不存在或加载失败')
  }
}

onMounted(async () => {
  loadTopics()
  await loadDataSources()
  await loadConversations()
  if (conversations.value.length) {
    await switchConversation(conversations.value[0].id)
  } else {
    await newConversation()
  }
  const id = route.query.id as string
  if (id) loadTopic(id)
})
</script>

<style scoped>
.topic-customize {
  display: flex;
  height: 100%;
  min-height: 0;
  /* 背景图按展示区域比例等比缩放铺满整个区域（cover），无留白；定位偏下以保留地球主体，超出部分自然裁切 */
  background: #E7EDFA url('/topic-customize-bg.png') center bottom / cover no-repeat;
}
/* 五模块统一切换栏：位于左侧输入框下方文档流内，窄栏下紧凑排列并自动换行 */
.topic-switch-bar { flex-shrink: 0; padding: 0 12px 12px; }
.topic-switch-bar :deep(.tools-bar) { margin-bottom: 0; gap: 6px; }
.topic-switch-bar :deep(.tool-item) { padding: 5px 10px; }
.topic-switch-bar :deep(.tool-name) { font-size: 12px; }
.topic-side {
  flex: 0 0 42%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  border-right: 1px solid rgba(56, 128, 200, 0.14);
  /* 半透明白底让整页背景图在左侧对话区隐约透出，同时保证文字可读 */
  background: rgba(255, 255, 255, 0.82);
  backdrop-filter: blur(6px);
  -webkit-backdrop-filter: blur(6px);
}
.side-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 12px 16px; border-bottom: 1px solid #E8F0FA; }
.side-title { display: flex; align-items: center; gap: 8px; font-size: 15px; font-weight: 600; color: #24303C; flex-shrink: 0; }
.side-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex: 1; min-width: 0; }
.side-convs { display: flex; align-items: center; gap: 8px; padding: 8px 16px; border-bottom: 1px solid #E8F0FA; }
.ds-label { font-size: 12px; color: #5B6B7F; flex-shrink: 0; }
.ds-select { width: 140px; }
.conv-select { flex: 1; min-width: 0; }
.main-head-right { display: flex; align-items: center; gap: 8px; }
.chat-area { flex: 1; min-height: 0; overflow-y: auto; padding: 16px; }
.chat-welcome { display: flex; flex-direction: column; gap: 8px; }
.welcome-title { font-size: 15px; font-weight: 600; color: #24303C; margin: 0; }
.welcome-sub { font-size: 12px; color: #5B6B7F; margin: 4px 0; }
.welcome-examples { display: flex; flex-direction: column; gap: 6px; }
.example-chip { text-align: left; padding: 8px 12px; border: 1px solid #E2ECF7; border-radius: 8px; background: #F7FAFF; color: #44566C; font-size: 13px; cursor: pointer; }
.example-chip:hover { border-color: #6CCCFC; background: #EEF7FF; }
.msg { display: flex; margin-bottom: 10px; }
.msg.user { justify-content: flex-end; }
.msg-bubble { max-width: 85%; padding: 8px 12px; border-radius: 10px; font-size: 13px; line-height: 1.6; white-space: pre-wrap; word-break: break-word; }
.msg.user .msg-bubble { background: linear-gradient(135deg, #0C84F0, #0C6CA8); color: #fff; border-top-right-radius: 2px; }
.msg.assistant .msg-bubble { background: #F2F7FD; color: #24303C; border-top-left-radius: 2px; }
.msg-bubble.loading { color: #8C9AAE; }
/* 澄清交互：候选选项 chips */
.clarify-options { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; max-width: 85%; }
.clarify-chip { padding: 5px 12px; border: 1px solid #C5E1FA; border-radius: 999px; background: #EEF7FF; color: #0C6CA8; font-size: 12px; cursor: pointer; transition: background 0.15s; }
.clarify-chip:hover:not(:disabled) { background: #DFF0FF; border-color: #6CCCFC; }
.clarify-chip:disabled { opacity: 0.55; cursor: default; }
.composer { display: flex; gap: 8px; padding: 12px; border-top: 1px solid #E8F0FA; }
.composer .el-input { flex: 1; }
.topic-main { flex: 1; min-width: 0; display: flex; flex-direction: column; padding: 16px; background: transparent; }
/* 右侧看板去掉自带底色与网格，直接透出专题定制整页背景图 */
.topic-main :deep(.topic-board.theme-light) { background: transparent; }
.main-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 12px; }
.main-title-wrap { display: flex; align-items: center; gap: 8px; min-width: 0; }
.main-title { display: flex; align-items: center; gap: 6px; font-size: 15px; font-weight: 600; color: #24303C; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.map-entry-btn { width: 26px; height: 26px; padding: 0; color: #0C6CA8; border: 1px solid #CFE3FA; border-radius: 7px; background: #F7FBFF; }
.map-entry-btn:hover:not(.is-disabled) { color: #0C84F0; border-color: #6CCCFC; background: #EEF7FF; }
.map-entry-btn.is-disabled { color: #B7C3D2; border-color: #E2ECF7; background: #F7FAFF; cursor: not-allowed; }
/* 标题前蓝色双箭头装饰，对齐参考图卡片标题风格 */
.main-title::before { content: '»'; color: #0C84F0; font-weight: 700; letter-spacing: -1px; }
.main-meta { font-size: 12px; color: #8C9AAE; }
.history-empty { padding: 40px 0; text-align: center; color: #8C9AAE; font-size: 13px; }
.history-list { display: flex; flex-direction: column; gap: 8px; }
.history-item { display: flex; align-items: center; gap: 8px; padding: 10px 12px; border: 1px solid #E3EEF9; border-radius: 10px; background: #FFFFFF; }
.history-item:hover { background: #F7FBFF; border-color: #CFE3FA; }
.history-main { flex: 1; min-width: 0; cursor: pointer; }
.history-title { font-size: 13px; font-weight: 600; color: #24303C; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.history-meta { font-size: 12px; color: #8C9AAE; margin-top: 3px; }
.history-actions { flex-shrink: 0; display: flex; flex-direction: column; }
</style>
