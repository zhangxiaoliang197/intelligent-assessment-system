/**
 * 文件定位：专题定制主页面与历史专题分享页打开独立专题地图页的窗口管理工具。
 * 作用：按会话/专题绑定标识复用已打开的地图标签页并聚焦，未打开时才新建标签页，
 *       避免每次点击地图符号都重复创建新的浏览器页面。
 */

// 当前页面打开过的地图窗口引用（key 为窗口名）
const openedWindows = new Map<string, Window>()

/** 按绑定标识构造稳定的窗口名：同名窗口在浏览器内唯一，跨标签页也能复用已打开页面。 */
function mapWindowName(bindKey: string): string {
  const safe = String(bindKey || '').replace(/[^a-zA-Z0-9_-]/g, '') || 'default'
  return `topic-map-window-${safe}`
}

/**
 * 打开或聚焦专题地图页。
 *
 * Args:
 *   href: 地图页路由地址（含 convId 或 topicId 参数）。
 *   bindKey: 绑定标识（会话 id 或专题 id），用于生成稳定的窗口名。
 *
 * Returns:
 *   地图页窗口引用；被浏览器拦截时返回 null。
 */
export function openTopicMapWindow(href: string, bindKey: string): Window | null {
  const name = mapWindowName(bindKey)
  const existing = openedWindows.get(name)
  if (existing && !existing.closed) {
    try {
      const target = new URL(href, window.location.origin).href
      // 目标地址与已打开页不同时才跳转，相同时仅聚焦，避免重复刷新地图页
      if (existing.location.href !== target) {
        existing.location.href = href
      }
      existing.focus()
      return existing
    } catch {
      openedWindows.delete(name)
    }
  }
  const opened = window.open(href, name)
  if (opened) openedWindows.set(name, opened)
  return opened
}
