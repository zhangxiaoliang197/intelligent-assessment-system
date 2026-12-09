import { expect, test } from '@playwright/test'

test('点击查看直接显示 Markdown 正文并保留文档信息', async ({ page }) => {
  const row = {
    id: 'kb_maintenance', title: '设备维护指南', filename: '维护指南.md', file_type: 'Markdown文档',
    status: '已完成', category: '设备维护', chunk_count: 2, tags: ['巡检'],
  }
  await page.route('**/api/knowledge/list?*', route => route.fulfill({
    json: { success: true, total: 1, items: [row] },
  }))
  await page.route('**/api/knowledge/stats', route => route.fulfill({
    json: { success: true, data: { total_documents: 1 } },
  }))
  await page.route('**/api/knowledge/kb_maintenance/preview', route => route.fulfill({
    json: { success: true, data: {
      content: '# 每日巡检\n\n- 检查设备状态\n\n![外部图片](https://example.invalid/pixel.png)\n\n[阅读链接](https://example.invalid/)',
      format: 'markdown', source: 'original', truncated: false,
    } },
  }))
  await page.goto('/knowledge')
  await page.getByRole('row', { name: /设备维护指南/ }).getByRole('button', { name: '查看' }).click()
  const dialog = page.getByRole('dialog', { name: '设备维护指南' })
  await expect(dialog.getByRole('heading', { name: '每日巡检' })).toBeVisible()
  await expect(dialog.getByText('检查设备状态')).toBeVisible()
  await expect(dialog.locator('.preview-article img, .preview-article a[href]')).toHaveCount(0)
  await dialog.getByRole('tab', { name: '文档信息' }).click()
  await expect(dialog.getByText('维护指南.md', { exact: true })).toBeVisible()
})
