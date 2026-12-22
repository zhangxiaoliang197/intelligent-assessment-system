<template>
  <Layout>
    <div class="topic-view">
      <div class="view-head">
        <div class="view-title-wrap">
          <el-button text :icon="ArrowLeft" class="view-back" @click="goBack">返回</el-button>
          <h2 class="view-title">{{ topic?.title || '专题' }}</h2>
          <!-- 地图入口：与专题定制页一致的地图符号，点击打开该历史专题的地图页并复用已打开页面 -->
          <el-button
            class="map-entry-btn"
            size="small"
            text
            :disabled="!topic"
            title="打开专题地图（新标签页）"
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
        <div class="view-meta">
          <span v-if="lastUpdated" class="view-meta-text">更新于 {{ lastUpdated }}</span>
          <el-button size="small" :loading="refreshing" :disabled="!boardBlocks.length" @click="refreshNow">刷新</el-button>
          <span class="view-meta-text">{{ boardBlocks.length }} 个板块</span>
        </div>
      </div>
      <div v-loading="loading" class="view-body">
        <TopicBoard
          :blocks="boardBlocks"
          :theme="topic?.theme || 'light'"
          :show-source="false"
          readonly
          @open-detail="openBlockDetail"
        />
      </div>
    </div>

    <!-- 卡片数据表与 SQL 下钻弹窗（分享页也可编辑保存） -->
    <BlockDetailDialog
      v-model="detailVisible"
      :block="detailBlock"
      :topic-id="String(route.params.id || '')"
      @saved="onBlockDetailSaved"
    />
  </Layout>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft } from '@element-plus/icons-vue'
import Layout from '@/components/Layout.vue'
import TopicBoard from '@/components/evaluation/TopicBoard.vue'
import BlockDetailDialog from '@/components/evaluation/BlockDetailDialog.vue'
import { useTopicAutoRefresh } from '@/composables/useTopicAutoRefresh'
import api from '@/services/api'
import { openTopicMapWindow } from '@/utils/topicMapWindow'

const route = useRoute()
const router = useRouter()

const topic = ref<any>(null)
const loading = ref(true)
const detailVisible = ref(false)
const detailBlock = ref<any>(null)
// 看板只统计与刷新非地图板块，地图块由专题地图页独立加载与刷新
const boardBlocks = computed(() => (
  (topic.value?.blocks || []).filter((b: any) => b && String(b.type || '') !== 'map')
))

/** 打开该历史专题的地图页（无地图块的旧专题显示默认底图），已打开时聚焦复用。 */
function openTopicMap() {
  const id = String(route.params.id || '').trim()
  if (!id) return
  const href = router.resolve({ name: 'TopicMap', query: { topicId: id } }).href
  const opened = openTopicMapWindow(href, id)
  if (!opened) {
    ElMessage.warning('浏览器拦截了新窗口，请允许本站弹出窗口后重试')
  }
}

/** 打开卡片数据表与 SQL 下钻弹窗。 */
function openBlockDetail(block: any) {
  if (!block?.id) return
  detailBlock.value = block
  detailVisible.value = true
}

/** SQL 保存成功后替换专题中的同 id 卡片，保留画布布局。 */
function onBlockDetailSaved(updated: any) {
  if (!updated?.id || !topic.value) return
  const blocks = Array.isArray(topic.value.blocks) ? topic.value.blocks : []
  topic.value.blocks = blocks.map((b: any) => (
    String(b.id) === String(updated.id)
      ? { ...updated, layout: updated.layout || b.layout }
      : b
  ))
}

function applyRefreshResult(res: any) {
  if (!topic.value) return
  const entries = Array.isArray(res?.blocks) ? res.blocks : []
  const errors = Array.isArray(res?.errors) ? res.errors : []
  const entryMap = new Map<string, any>()
  for (const item of entries) entryMap.set(String(item?.id), item)
  const errorMap = new Map<string, any>()
  for (const item of errors) errorMap.set(String(item?.id), item)
  const blocks = Array.isArray(topic.value.blocks) ? topic.value.blocks : []
  topic.value.blocks = blocks.map((b: any) => {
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
  fetcher: (blockIds, knownHashes) =>
    // 板块刷新含 SQL 执行与可能的重试，放宽超时避免全局 30 秒限制误报
    api.post(`/topic/${route.params.id}/refresh`, { blockIds, knownHashes }, { timeout: 120000 }),
  getBlocks: () => boardBlocks.value,
  applyResult: applyRefreshResult
})

onMounted(async () => {
  const id = route.params.id as string
  if (!id) { loading.value = false; return }
  try {
    const res: any = await api.get(`/topic/${id}`)
    topic.value = res?.data || null
    nextTick(() => refreshNow())
  } catch {
    ElMessage.warning('专题不存在或已删除')
  } finally {
    loading.value = false
  }
})

const goBack = () => router.push('/topic-customize')
</script>

<style scoped>
/* 与专题定制页保持一致：整页背景图 + 透明看板，分享页与历史专题原视图观感一致 */
.topic-view {
  height: 100%;
  display: flex;
  flex-direction: column;
  padding: 16px;
  background: #E7EDFA url('/topic-customize-bg.png') center bottom / cover no-repeat;
}
.view-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 12px; }
.view-title-wrap { display: flex; align-items: center; gap: 8px; min-width: 0; }
.view-back { flex-shrink: 0; }
.view-title {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: #24303C;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 标题前蓝色双箭头装饰，与专题定制页标题风格一致 */
.view-title::before { content: '»'; color: #0C84F0; font-weight: 700; letter-spacing: -1px; }
.map-entry-btn { flex-shrink: 0; width: 26px; height: 26px; padding: 0; color: #0C6CA8; border: 1px solid #CFE3FA; border-radius: 7px; background: #F7FBFF; }
.map-entry-btn:hover:not(.is-disabled) { color: #0C84F0; border-color: #6CCCFC; background: #EEF7FF; }
.map-entry-btn.is-disabled { color: #B7C3D2; border-color: #E2ECF7; background: #F7FAFF; cursor: not-allowed; }
.view-meta { display: flex; align-items: center; gap: 8px; font-size: 12px; color: #8C9AAE; }
.view-meta-text { font-size: 12px; color: #8C9AAE; }
.view-body { flex: 1; min-height: 0; }
/* 看板去掉自带底色与网格，直接透出专题定制整页背景图 */
.topic-view :deep(.topic-board.theme-light) { background: transparent; }
</style>
