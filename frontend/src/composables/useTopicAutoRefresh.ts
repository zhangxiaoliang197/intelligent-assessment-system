/**
 * 文件定位：专题定制板块自动刷新调度组合式函数。
 * 作用：负责定时轮询、页面可见性感知、窗口聚焦刷新、并发去重、过期响应丢弃，
 *       为专题定制预览页与只读分享页提供统一的自动刷新能力。
 */
import { onBeforeUnmount, onMounted, ref } from 'vue'

type BlockLike = {
    id?: string
    dataHash?: string
    querySpec?: Record<string, any>
}

type RefreshFetcher = (
    blockIds: string[],
    knownHashes: Record<string, string>
) => Promise<any>

const DEFAULT_INTERVAL = Math.max(
    5000,
    Number((import.meta as any).env?.VITE_TOPIC_REFRESH_INTERVAL_MS || 15000)
)

export function useTopicAutoRefresh(options: {
    fetcher: RefreshFetcher
    getBlocks: () => BlockLike[]
    applyResult: (res: any) => void
    intervalMs?: number
}) {
    const intervalMs = Math.max(5000, Number(options.intervalMs || DEFAULT_INTERVAL))
    const lastUpdated = ref('')
    const refreshing = ref(false)
    const refreshError = ref('')

    let timer: ReturnType<typeof setInterval> | null = null
    let inFlight = false
    let pending = false
    let requestSeq = 0
    let disposed = false

    function stopTimer() {
        if (timer) {
            clearInterval(timer)
            timer = null
        }
    }

    function startTimer() {
        stopTimer()
        if (disposed) return
        timer = setInterval(() => {
            if (document.visibilityState === 'hidden') return
            refreshNow()
        }, intervalMs)
    }

    async function refreshNow() {
        if (disposed) return
        if (inFlight) {
            // 切换会话/专题时正在进行的请求可能已过期，标记待补一次刷新，避免新视图漏刷
            pending = true
            return
        }
        const blocks = (options.getBlocks() || []).filter(
            b => b && b.id && b.querySpec
        )
        if (!blocks.length) return
        const blockIds = blocks.map(b => String(b.id))
        const knownHashes: Record<string, string> = {}
        for (const b of blocks) {
            if (b.dataHash) knownHashes[String(b.id)] = String(b.dataHash)
        }
        inFlight = true
        refreshing.value = true
        const seq = ++requestSeq
        try {
            const res = await options.fetcher(blockIds, knownHashes)
            if (seq !== requestSeq || disposed) return
            options.applyResult(res || {})
            lastUpdated.value = res?.serverTime || new Date().toLocaleTimeString('zh-CN', { hour12: false })
            refreshError.value = ''
        } catch (e: any) {
            if (seq !== requestSeq || disposed) return
            refreshError.value = e?.serverMessage || e?.message || '自动刷新失败'
        } finally {
            if (seq === requestSeq) {
                inFlight = false
                refreshing.value = false
            }
            if (pending && !disposed) {
                pending = false
                refreshNow()
            }
        }
    }

    function handleVisibility() {
        if (document.visibilityState === 'hidden') {
            stopTimer()
        } else {
            startTimer()
            refreshNow()
        }
    }

    function handleFocus() {
        if (document.visibilityState !== 'hidden') refreshNow()
    }

    onMounted(() => {
        startTimer()
        refreshNow()
        document.addEventListener('visibilitychange', handleVisibility)
        window.addEventListener('focus', handleFocus)
    })

    onBeforeUnmount(() => {
        disposed = true
        stopTimer()
        document.removeEventListener('visibilitychange', handleVisibility)
        window.removeEventListener('focus', handleFocus)
    })

    return {
        refreshNow,
        lastUpdated,
        refreshing,
        refreshError,
        intervalMs
    }
}
