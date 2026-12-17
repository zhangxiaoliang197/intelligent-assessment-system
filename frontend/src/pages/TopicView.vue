<template>
  <Layout>
    <div class="topic-view">
      <div class="view-head">
        <div class="view-title-wrap">
          <el-button text :icon="ArrowLeft" @click="goBack">返回</el-button>
          <h2 class="view-title">{{ topic?.title || '专题' }}</h2>
          <el-tag v-if="topic" size="small" effect="plain">{{ topic.blocks?.length || 0 }} 个板块</el-tag>
        </div>
        <div class="view-meta">
          <span v-if="topic?.databaseName">数据来源：{{ topic.databaseName }}（实时自动刷新）</span>
          <span v-else-if="topic">历史快照（未记录数据来源）</span>
          <span v-if="lastUpdated">更新于 {{ lastUpdated }}</span>
          <el-button size="small" :loading="refreshing" :disabled="!topic?.blocks?.length" @click="refreshNow">刷新</el-button>
          <span v-if="topic?.createdAt">创建于 {{ topic.createdAt }}</span>
        </div>
      </div>
      <div v-loading="loading" class="view-body">
        <TopicBoard
          :blocks="topic?.blocks || []"
          :theme="topic?.theme || 'light'"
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
import { nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft } from '@element-plus/icons-vue'
import Layout from '@/components/Layout.vue'
import TopicBoard from '@/components/evaluation/TopicBoard.vue'
import BlockDetailDialog from '@/components/evaluation/BlockDetailDialog.vue'
import { useTopicAutoRefresh } from '@/composables/useTopicAutoRefresh'
import api from '@/services/api'

const route = useRoute()
const router = useRouter()

const topic = ref<any>(null)
const loading = ref(true)
const detailVisible = ref(false)
const detailBlock = ref<any>(null)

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
  getBlocks: () => topic.value?.blocks || [],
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
.topic-view { height: 100%; display: flex; flex-direction: column; padding: 16px 24px; }
.view-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.view-title-wrap { display: flex; align-items: center; gap: 10px; min-width: 0; }
.view-title { margin: 0; font-size: 18px; font-weight: 600; color: #111827; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.view-meta { display: flex; align-items: center; gap: 10px; font-size: 12px; color: #94a3b8; }
.view-body { flex: 1; min-height: 0; }
</style>
