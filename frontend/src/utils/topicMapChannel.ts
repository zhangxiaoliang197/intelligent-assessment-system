/**
 * 文件定位：专题定制主页面与独立专题地图页之间的跨标签通信工具。
 * 作用：封装 BroadcastChannel（不支持时降级 localStorage + storage 事件）的消息发布/订阅，
 *       统一地图块精简 payload，供主页面与地图页双向同步图层状态。
 */

export const TOPIC_MAP_CHANNEL = 'topic-map-sync'

export type TopicMapMessageType = 'map-state' | 'map-clear'

export interface TopicMapMessage {
  type: TopicMapMessageType
  source: 'main' | 'map'
  convId: string
  /** 历史专题/分享页地图页绑定专题 id 时使用；与 convId 二选一，用于区分会话与专题作用域 */
  topicId?: string
  seq: number
  ts: number
  /** 合并后的地图块（已去除顶层平铺要素，只保留 layers 等结构） */
  mapBlock?: any | null
}

type MessageHandler = (message: TopicMapMessage) => void

// 全局递增序号：取毫秒时间戳 * 1000 加本地计数，保证不同标签页之间也可比较先后
let localSeq = 0
function nextSeq(): number {
  localSeq = (localSeq + 1) % 1000
  return Date.now() * 1000 + localSeq
}

function hasBroadcastChannel(): boolean {
  return typeof BroadcastChannel !== 'undefined'
}

/**
 * 精简地图块用于跨标签传输：顶层 geoPoints/routes/areas/circles 是各层平铺副本，
 * 只保留 id/title/layers/dataHash 等字段，避免多图层时 payload 体积翻倍。
 * 通过 JSON 深拷贝剥离 Vue 响应式 Proxy，否则 BroadcastChannel 结构化克隆会抛 DataCloneError。
 */
export function slimMapBlockForSync(block: any): any | null {
  if (!block || typeof block !== 'object' || String(block.type || '') !== 'map') return null
  const plain = JSON.parse(JSON.stringify(block))
  const { geoPoints, routes, areas, circles, ...rest } = plain
  return {
    ...rest,
    layers: Array.isArray(plain.layers) ? plain.layers : []
  }
}

function writeLocalMessage(message: TopicMapMessage) {
  try {
    const key = `${TOPIC_MAP_CHANNEL}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
    localStorage.setItem(key, JSON.stringify(message))
    // storage 事件在其它标签页同步触发，短暂延迟后清理避免残留
    setTimeout(() => localStorage.removeItem(key), 500)
  } catch {
    // localStorage 不可用（隐私模式/配额已满）时静默忽略，不影响页面主流程
  }
}

/** 发布跨标签消息；BroadcastChannel 不可用或发送失败时降级写入 localStorage 触发 storage 事件。 */
export function publishTopicMapMessage(
  payload: Pick<TopicMapMessage, 'type' | 'source' | 'convId' | 'mapBlock' | 'topicId'>
): TopicMapMessage {
  const message: TopicMapMessage = {
    ...payload,
    mapBlock: payload.mapBlock ? slimMapBlockForSync(payload.mapBlock) : payload.mapBlock,
    seq: nextSeq(),
    ts: Date.now()
  }
  if (hasBroadcastChannel()) {
    try {
      const channel = new BroadcastChannel(TOPIC_MAP_CHANNEL)
      channel.postMessage(message)
      setTimeout(() => channel.close(), 120)
      return message
    } catch (e) {
      console.warn('[专题地图] BroadcastChannel 发送失败，降级为 localStorage 同步:', e)
    }
  }
  writeLocalMessage(message)
  return message
}

/** 订阅跨标签消息，返回取消订阅函数。 */
export function subscribeTopicMapMessages(handler: MessageHandler): () => void {
  if (hasBroadcastChannel()) {
    const channel = new BroadcastChannel(TOPIC_MAP_CHANNEL)
    channel.onmessage = (event: MessageEvent) => {
      const data = event.data
      if (data && typeof data === 'object' && (data.convId || data.topicId)) handler(data as TopicMapMessage)
    }
    return () => channel.close()
  }
  const onStorage = (event: StorageEvent) => {
    if (!event.key || !event.key.startsWith(`${TOPIC_MAP_CHANNEL}-`) || !event.newValue) return
    try {
      const data = JSON.parse(event.newValue)
      if (data && typeof data === 'object' && (data.convId || data.topicId)) handler(data as TopicMapMessage)
    } catch {
      // 非法消息忽略
    }
  }
  window.addEventListener('storage', onStorage)
  return () => window.removeEventListener('storage', onStorage)
}
