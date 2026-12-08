import { test, expect } from '@playwright/test'
import { createServer, type Server } from 'node:http'
import { readFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { extname, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const dist = fileURLToPath(new URL('../dist', import.meta.url))
const lanHost = 'assessment-docker.test'
const testId = 'ont_maintenance_test'
const turtle = `
@prefix ex: <https://example.org/maintenance#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
ex:Task a owl:Class .
ex:Inspection a owl:Class ; rdfs:subClassOf ex:Task .
ex:check a ex:Inspection ; rdfs:label "设备巡检"@zh .
`
const shapes = `
@prefix ex: <https://example.org/maintenance#> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
ex:LabelShape a sh:NodeShape ; sh:targetClass ex:Inspection ;
  sh:property [ sh:path rdfs:label ; sh:minCount 1 ] .
`
const types: Record<string, string> = {
  '.html': 'text/html; charset=utf-8', '.js': 'application/javascript', '.mjs': 'application/javascript',
  '.css': 'text/css', '.wasm': 'application/wasm', '.n3': 'text/n3', '.svg': 'image/svg+xml',
}

test.use({ launchOptions: { args: [`--host-resolver-rules=MAP ${lanHost} 127.0.0.1`, '--no-proxy-server'] } })
test.skip(!existsSync(resolve(dist, 'ontosphere/index.html')), '先执行 npm run build，生成待打包的前端产物')
test.setTimeout(90000)

let server: Server
let port: number

test.beforeAll(async () => {
  server = createServer(async (request, response) => {
    const { pathname } = new URL(request.url || '/', 'http://127.0.0.1')
    response.setHeader('Cross-Origin-Opener-Policy', 'same-origin')
    response.setHeader('Cross-Origin-Embedder-Policy', 'credentialless')
    if (pathname === `/api/ontology/${testId}/workbench/editor` || pathname === '/api/ontology/examples/wargame/turns/0') {
      response.setHeader('Content-Type', 'application/json')
      response.end(JSON.stringify({ success: true, data: {
        id: testId, name: '设备维护本体', is_demo: true, turtle, triple_count: 5, shapes, turns: [],
      } }))
      return
    }
    const relativeFile = pathname === `/ontology/${testId}` ? 'index.html'
      : pathname === '/ontosphere/' ? 'ontosphere/index.html' : pathname.slice(1)
    const file = resolve(dist, relativeFile)
    if (!file.startsWith(dist + sep)) {
      response.writeHead(404).end()
      return
    }
    try {
      const content = await readFile(file)
      response.writeHead(200, { 'Content-Type': types[extname(file)] || 'application/octet-stream' }).end(content)
    } catch {
      response.writeHead(404).end()
    }
  })
  await new Promise<void>((done, fail) => {
    server.once('error', fail)
    server.listen(0, '127.0.0.1', done)
  })
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('测试静态服务未就绪')
  port = address.port
})

test.afterAll(async () => {
  if (server) {
    server.closeAllConnections()
    await new Promise<void>((done) => server.close(() => done()))
  }
})

for (const mode of [
  { host: lanHost, secure: false, button: '规则推理', completed: '规则推理已完成', consistent: null },
  { host: '127.0.0.1', secure: true, button: 'OWL 推理', completed: 'OWL 推理已完成', consistent: true },
]) {
  test(`生产前端：${mode.button}真实推导并通过约束验证`, async ({ page }) => {
    await page.goto(`http://${mode.host}:${port}/ontology/${testId}`)
    await expect(page.locator('.loading-cover')).toHaveCount(0, { timeout: 40000 })
    const frame = page.frames().find(item => item.url().includes('/ontosphere/'))!
    expect(await frame.evaluate(() => ({ secure: isSecureContext, isolated: crossOriginIsolated })))
      .toEqual({ secure: mode.secure, isolated: mode.secure })

    if (!mode.secure) await expect(page.getByText(/兼容模式：当前使用规则推理/)).toBeVisible()
    await page.getByRole('button', { name: mode.button, exact: true }).click()
    await expect(page.getByText(mode.completed, { exact: false })).toBeVisible({ timeout: 30000 })
    const query = await frame.evaluate(() => (window as any).__mcpTools.queryGraph({
      sparql: 'ASK WHERE { GRAPH <urn:vg:inferred> { <https://example.org/maintenance#check> a <https://example.org/maintenance#Task> } }',
    }))
    expect(query.success, query.error).toBe(true)
    expect(query.data.boolean).toBe(true)

    const direct = await frame.evaluate(() => (window as any).__mcpTools.runReasoning({ reasonerBackend: 'konclude' }))
    expect(direct.success, direct.error).toBe(true)
    expect(direct.data.isConsistent).toBe(mode.consistent)
    if (!mode.secure) await expect(frame.getByText('未执行完整一致性检查', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: '约束验证', exact: true }).click()
    await expect(page.getByRole('dialog', { name: 'SHACL 验证通过' })).toBeVisible()
  })
}
