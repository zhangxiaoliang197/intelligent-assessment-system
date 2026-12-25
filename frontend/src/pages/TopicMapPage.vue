<template>
  <div class="topic-map-page">
    <!-- 全屏 Leaflet 地图：初始默认底图与视野；打开后自动恢复当前会话已有图层 -->
    <div class="topic-map-stage">
      <GeoMap
        :points="[]"
        :routes="[]"
        :areas="[]"
        :circles="[]"
        :layers="mapLayers"
        :density="mapDensity"
        :compact="true"
        :show-header="false"
        :show-table="false"
        :auto-fit="true"
        :readonly="true"
        :legend-default-expanded="true"
        @layer-trace="openLayerTrace"
      />
    </div>

    <!-- 数据可溯源标志：悬浮在地图右上角 -->
    <el-tooltip placement="left" :content="traceTooltip" :show-after="200">
      <button
        type="button"
        class="map-trace-badge"
        :class="{ 'is-empty': !mapLayers.length }"
        aria-label="数据可溯源"
        @click="openTrace"
      >
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <ellipse cx="12" cy="5" rx="7.5" ry="3" />
          <path d="M4.5 5v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3V5" />
          <path d="M4.5 11v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3v-6" />
        </svg>
        <span>数据可溯源</span>
      </button>
    </el-tooltip>

    <!-- 图层数据表与 SQL 溯源弹窗（复用现有下钻弹窗） -->
    <BlockDetailDialog
      v-model="detailVisible"
      :block="traceBlock"
      :conversation-id="isTopicMode ? '' : convId"
      :topic-id="isTopicMode ? topicId : ''"
      :initial-layer-id="traceLayerId"
      @saved="onTraceSaved"
    />
  </div>
</template>

<script setup lang="ts">
/**
 * 文件定位：专题定制独立全屏地图页面（/topic/map?convId=xxx 或 /topic/map?topicId=xxx）。
 * 作用：全屏展示默认底图并自动恢复当前会话或历史专题已有地图图层；通过跨标签通道接收主页面地图提问/修订更新；
 *       每个图层独立显隐、独立图例与数据库溯源符号，右上角提供全图数据可溯源标志；
 *       自身负责地图块定时刷新并回传主页面，页面固定铺满且不出现滚动条。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import GeoMap from '@/components/GeoMap.vue'
import BlockDetailDialog from '@/components/evaluation/BlockDetailDialog.vue'
import { useTopicAutoRefresh } from '@/composables/useTopicAutoRefresh'
import api from '@/services/api'
import {
  publishTopicMapMessage,
  subscribeTopicMapMessages,
  type TopicMapMessage,
} from '@/utils/topicMapChannel'

const route = useRoute()
const convId = String(route.query.convId || '').trim()
const topicId = String(route.query.topicId || '').trim()
// 历史专题/分享页模式以 topicId 绑定；会话模式沿用 convId
const isTopicMode = !!topicId
const bindId = isTopicMode ? topicId : convId

const mapBlock = ref<any>(null)
const databaseName = ref('')
const lastSeq = ref(0)
// 已应用实时消息的计数：拉取 /map 期间若收到更新的实时消息，以实时消息为准丢弃本次拉取
let receivedLiveCount = 0
// 地图页自愈兜底：通道消息丢失/被过滤时，定时与切回前台主动拉取权威地图块
const MAP_PULL_INTERVAL_MS = Math.max(
  5000,
  Number((import.meta as any).env?.VITE_TOPIC_MAP_PULL_INTERVAL_MS || 15000)
)
let mapPullTimer: ReturnType<typeof setInterval> | null = null
let mapPullInFlight = false

/** 图层圆要素结构归一：兼容 center 对象与平铺 lng/lat 两种来源字段。 */
function normalizeCircles(circles: any): any[] {
  if (!Array.isArray(circles)) return []
  return circles
    .map(c => {
      if (!c) return null
      const center = c.center && typeof c.center.lng === 'number'
        ? c.center
        : (typeof c.lng === 'number' && typeof c.lat === 'number' ? { lng: c.lng, lat: c.lat } : null)
      if (!center) return null
      return {
        ...c,
        center,
        radiusKm: Number(c.radiusKm ?? c.radius_km ?? (c.radius ? c.radius / 1000 : 100))
      }
    })
    .filter(Boolean)
}

/** 将地图块转为 GeoMap 的 layers 结构；无 layers 时兼容旧平铺字段作为单层展示。 */
const mapLayers = computed(() => {
  const block = mapBlock.value
  if (!block) return []
  const rawLayers = Array.isArray(block.layers) ? block.layers : []
  if (!rawLayers.length) {
    const flatPoints = Array.isArray(block.geoPoints) ? block.geoPoints : []
    const flatRoutes = Array.isArray(block.routes) ? block.routes : []
    const flatAreas = Array.isArray(block.areas) ? block.areas : []
    const flatCircles = normalizeCircles(block.circles)
    if (!flatPoints.length && !flatRoutes.length && !flatAreas.length && !flatCircles.length) return []
    return [{
      id: String(block.id || 'layer-0'),
      name: String(block.title || '图层1'),
      color: '#2563eb',
      points: flatPoints,
      routes: flatRoutes,
      areas: flatAreas,
      circles: flatCircles,
      stale: !!block.stale,
      truncated: !!block.truncated,
      refreshError: String(block.refreshError || ''),
      rowCount: Number(block.rowCount || flatPoints.length || 0),
      refreshedAt: String(block.refreshedAt || ''),
    }]
  }
  return rawLayers.map((layer: any, idx: number) => ({
    id: String(layer?.id || `layer-${idx}`),
    name: String(layer?.name || layer?.title || `图层${idx + 1}`),
    color: String(layer?.color || ''),
    points: Array.isArray(layer?.geoPoints) ? layer.geoPoints : [],
    routes: Array.isArray(layer?.routes) ? layer.routes : [],
    areas: Array.isArray(layer?.areas) ? layer.areas : [],
    circles: normalizeCircles(layer?.circles),
    stale: !!layer?.stale,
    truncated: !!layer?.truncated,
    refreshError: String(layer?.refreshError || ''),
    rowCount: Number(layer?.rowCount || 0),
    refreshedAt: String(layer?.refreshedAt || ''),
  }))
})

/** 按点位数量与坐标重合度决定是否启用聚合，避免大量重复点位叠在地图上。 */
const mapDensity = computed(() => {
  const pts = mapLayers.value.flatMap((layer: any) => layer.points || [])
  if (!pts.length) return 'normal'
  const unique = new Set(pts.map((p: any) => `${Number(p.lat).toFixed(4)},${Number(p.lng).toFixed(4)}`)).size
  if (pts.length > 120 || (pts.length > 30 && unique < pts.length / 3)) return 'cluster'
  return 'normal'
})

function latestRefreshedAt(): string {
  const layers = mapLayers.value
  const times = layers.map((l: any) => String(l?.refreshedAt || '')).filter(Boolean)
  const blockTime = String(mapBlock.value?.refreshedAt || '')
  if (blockTime) times.push(blockTime)
  return times.sort().pop() || ''
}

const traceTooltip = computed(() => {
  const layerCount = mapLayers.value.length
  if (!layerCount) return '当前为默认底图，暂无地图图层；提问地图相关内容后将在此展示可溯源图层'
  const source = databaseName.value || '业务数据库'
  const refreshed = latestRefreshedAt()
  return `数据来源：${source}｜图层 ${layerCount} 个${refreshed ? `｜最近刷新：${refreshed.replace('T', ' ')}` : ''}；点击查看数据表与 SQL`
})

/** 判断两个地图块是否等价，避免同一状态重复刷新 Leaflet 图层。
 *  签名不包含 refreshedAt 等时间戳字段：定时拉取只更新时间戳时不应触发整图重绘。
 */
function isSameMapBlock(next: any, prev: any): boolean {
  if (!next && !prev) return true
  if (!next || !prev) return false
  if (String(next.id || '') !== String(prev.id || '')) return false
  if (String(next.dataHash || '') !== String(prev.dataHash || '')) return false
  const signature = (block: any) => JSON.stringify(
    (Array.isArray(block.layers) ? block.layers : []).map((layer: any) => {
      const points = layer?.geoPoints || []
      const first = points[0] || {}
      const last = points[points.length - 1] || {}
      return {
        id: layer?.id,
        stale: !!layer?.stale,
        refreshError: layer?.refreshError || '',
        pointCount: points.length,
        routeCount: (layer?.routes || []).length,
        areaCount: (layer?.areas || []).length,
        circleCount: (layer?.circles || []).length,
        color: layer?.color || '',
        name: layer?.name || '',
        truncated: !!layer?.truncated,
        // 首末点坐标指纹：数量不变但数据变化时也能感知
        firstPoint: `${first.lng},${first.lat}`,
        lastPoint: `${last.lng},${last.lat}`,
      }
    })
  )
  return signature(next) === signature(prev)
}

function setMapBlock(next: any) {
  if (isSameMapBlock(next, mapBlock.value)) return
  mapBlock.value = next || null
}

/** 地图页自身刷新结果应用：只更新地图块，并回传主页面保持本地隐藏块最新。 */
function applyRefreshResult(res: any) {
  if (!mapBlock.value) return
  const entries = Array.isArray(res?.blocks) ? res.blocks : []
  const entry = entries.find((item: any) => String(item?.id || '') === String(mapBlock.value?.id || ''))
  if (entry?.block) {
    setMapBlock(entry.block)
    publishMapState()
  }
  // 逐层过期/失败状态已包含在返回的地图块 layers 中；整块错误不覆盖旧数据
}

useTopicAutoRefresh({
  fetcher: (blockIds, knownHashes) => {
    if (isTopicMode) {
      return api.post(
        `/topic/${topicId}/refresh`,
        { blockIds, knownHashes },
        { timeout: 120000 }
      )
    }
    if (!convId) return Promise.resolve({ blocks: [], errors: [] })
    return api.post(
      `/topic/conversations/${convId}/refresh`,
      { blockIds, knownHashes },
      { timeout: 120000 }
    )
  },
  getBlocks: () => (mapBlock.value ? [mapBlock.value] : []),
  applyResult: applyRefreshResult,
})

function publishMapState() {
  if (!bindId || !mapBlock.value) return
  if (isTopicMode) {
    publishTopicMapMessage({
      type: 'map-state',
      source: 'map',
      convId: '',
      topicId,
      mapBlock: mapBlock.value,
    })
    return
  }
  publishTopicMapMessage({
    type: 'map-state',
    source: 'map',
    convId,
    mapBlock: mapBlock.value,
  })
}

/** 处理通道消息：校验会话/专题作用域、丢弃乱序消息，按类型更新或清空图层。 */
function applyChannelMessage(message: TopicMapMessage) {
  if (!message) return
  if (isTopicMode) {
    if (String(message.topicId || '') !== topicId) return
  } else if (String(message.convId || '') !== convId) {
    return
  }
  const seq = Number(message.seq || 0)
  if (seq && seq < lastSeq.value) return
  if (seq) lastSeq.value = seq
  receivedLiveCount += 1
  if (message.type === 'map-clear') {
    mapBlock.value = null
    return
  }
  if (message.type === 'map-state') {
    setMapBlock(message.mapBlock || null)
  }
}

/**
 * 拉取当前会话或历史专题的权威地图块并应用。
 *
 * 通道推送保证低延迟，本函数保证最终一致：打开页面时恢复、定时轮询、
 * 切回前台/窗口聚焦时都会调用；拉取期间若收到更新的实时消息则以实时消息为准。
 */
async function pullLatestMap(options: { initial?: boolean } = {}) {
  if (!bindId || mapPullInFlight) return
  mapPullInFlight = true
  const liveMark = receivedLiveCount
  try {
    const url = isTopicMode
      ? `/topic/${topicId}/map`
      : `/topic/conversations/${convId}/map`
    const res: any = await api.get(url)
    const data = res?.data || {}
    if (data.databaseName) databaseName.value = String(data.databaseName || '')
    if (receivedLiveCount !== liveMark) return
    setMapBlock(data.mapBlock || null)
  } catch (e: any) {
    if (options.initial) {
      // 会话/专题不存在或网络异常时仍保留默认底图，不阻塞页面展示
      console.warn('[专题地图] 恢复地图图层失败:', e?.serverMessage || e?.message || e)
    }
  } finally {
    mapPullInFlight = false
  }
}

function startMapPullTimer() {
  if (mapPullTimer) clearInterval(mapPullTimer)
  mapPullTimer = setInterval(() => {
    if (document.visibilityState === 'hidden') return
    pullLatestMap()
  }, MAP_PULL_INTERVAL_MS)
}

function stopMapPullTimer() {
  if (mapPullTimer) {
    clearInterval(mapPullTimer)
    mapPullTimer = null
  }
}

function handleMapVisibility() {
  if (document.visibilityState === 'hidden') {
    stopMapPullTimer()
  } else {
    startMapPullTimer()
    pullLatestMap()
  }
}

function handleMapFocus() {
  if (document.visibilityState !== 'hidden') pullLatestMap()
}

const detailVisible = ref(false)
const traceLayerId = ref('')

const traceBlock = computed(() => {
  if (!mapBlock.value) return null
  // 补全展示标题，供 BlockDetailDialog 标题栏使用
  return { ...mapBlock.value, title: mapBlock.value.title || '专题地图' }
})

function openLayerTrace(layerId: string) {
  if (!mapBlock.value) return
  traceLayerId.value = String(layerId || '')
  detailVisible.value = true
}

function openTrace() {
  if (!mapBlock.value || !mapLayers.value.length) {
    ElMessage.info('当前为默认底图，暂无地图图层可溯源')
    return
  }
  traceLayerId.value = String(mapLayers.value[0]?.id || mapBlock.value.layers?.[0]?.id || '')
  detailVisible.value = true
}

function onTraceSaved(updated: any) {
  if (!updated || !updated.id) return
  if (String(updated.type || '') === 'map') {
    setMapBlock(updated)
    publishMapState()
  }
}

let unsubscribe: (() => void) | null = null

onMounted(() => {
  document.documentElement.classList.add('topic-map-mode')
  document.body.classList.add('topic-map-mode')
  unsubscribe = subscribeTopicMapMessages(applyChannelMessage)
  pullLatestMap({ initial: true })
  startMapPullTimer()
  document.addEventListener('visibilitychange', handleMapVisibility)
  window.addEventListener('focus', handleMapFocus)
})

onBeforeUnmount(() => {
  document.documentElement.classList.remove('topic-map-mode')
  document.body.classList.remove('topic-map-mode')
  stopMapPullTimer()
  document.removeEventListener('visibilitychange', handleMapVisibility)
  window.removeEventListener('focus', handleMapFocus)
  if (unsubscribe) unsubscribe()
})
</script>

<style scoped>
/* 全屏页面：固定铺满视口，禁止页面级上下/左右滚动条 */
.topic-map-page {
  position: fixed;
  inset: 0;
  width: 100vw;
  height: 100vh;
  overflow: hidden;
  background: #dbe7f5;
  z-index: 1000;
}
.topic-map-stage {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  overflow: hidden;
}
.topic-map-stage :deep(.geo-map-container),
.topic-map-stage :deep(.geo-map-container.is-compact) {
  width: 100%;
  height: 100%;
  max-width: none;
  margin: 0;
  border: none;
  border-radius: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.topic-map-stage :deep(.geo-map-content) {
  flex: 1;
  min-height: 0;
  height: 100%;
}
.topic-map-stage :deep(.leaflet-container) {
  width: 100%;
  height: 100%;
  background: #dbe7f5;
}
/* 图层面板贴近左上角缩放控件下方，限定最大高度只在面板内部滚动 */
.topic-map-stage :deep(.geo-layer-sidebar) {
  top: 84px;
  left: 10px;
  z-index: 1100;
}
.topic-map-stage :deep(.geo-layer-list) {
  max-height: calc(100vh - 180px);
}

/* 右上角数据可溯源标志 */
.map-trace-badge {
  position: absolute;
  top: 14px;
  right: 16px;
  z-index: 1200;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border: 1px solid #cfe3fa;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.95);
  color: #0c6ca8;
  font-size: 12.5px;
  font-weight: 600;
  box-shadow: 0 3px 12px rgba(20, 80, 150, 0.16);
  cursor: pointer;
  backdrop-filter: blur(6px);
  -webkit-backdrop-filter: blur(6px);
  transition: background 0.15s, border-color 0.15s, color 0.15s;
}
.map-trace-badge:hover {
  background: #eef7ff;
  border-color: #6cccfc;
  color: #0c6ca8;
}
.map-trace-badge.is-empty {
  color: #5b6b7f;
  border-color: #dbe7f5;
  background: rgba(255, 255, 255, 0.86);
}
</style>

<style>
/* 地图页挂载期间锁定页面滚动（非 scoped，作用于 html/body），卸载时由组件移除类名 */
html.topic-map-mode,
body.topic-map-mode {
  overflow: hidden !important;
  height: 100% !important;
  margin: 0 !important;
  padding: 0 !important;
  max-width: 100vw !important;
}
</style>
