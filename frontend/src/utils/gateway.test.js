import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import * as gatewayNavigation from './gatewayNavigation.js'
import * as roleLabels from './roleLabels.js'
import { createGatewayGuardCore } from '../composables/useGatewayNavigationGuard.js'

// 模型网关三分区集成测试：编译真实 SFC（GatewayView + 五个关键面板），
// 以模拟 API/路由/缓存执行真实 setup 逻辑并 SSR 渲染断言，不依赖浏览器或网络。
// 守卫核心与 Vue 接线均编译真实源码，仅桩接路由钩子与 window。

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
const flush = () => new Promise((resolve) => setImmediate(resolve))

// 面板 setup 顶层读取 window.location.origin；守卫注册 beforeunload；写操作使用 confirm/alert
globalThis.window = { location: { origin: 'http://gw.test' }, addEventListener() {}, removeEventListener() {} }
globalThis.confirm = () => true
globalThis.alert = () => {}

function transformImports(code) {
  return code
    .replace(/import\s+\{([^}]+)\}\s+from\s+['"]([^'"]+)['"];?/g, (_, names, source) =>
      `const { ${names.replace(/\bas\b/g, ':')} } = modules[${JSON.stringify(source)}];`)
    .replace(/import\s+([A-Za-z_$][\w$]*)\s+from\s+['"]([^'"]+)['"];?/g, (_, name, source) =>
      `const ${name} = (modules[${JSON.stringify(source)}] || {}).default;`)
}

function findNode(node, predicate) {
  if (!node || typeof node !== 'object') return undefined
  if (predicate(node)) return node
  for (const child of Array.isArray(node.children) ? node.children : []) {
    const match = findNode(child, predicate)
    if (match) return match
  }
}
function nodeText(node) {
  if (!node || typeof node !== 'object') return ''
  if (node.type === Vue.Comment) return '' // 跳过 v-if 占位注释，避免污染按钮文本匹配
  if (typeof node.children === 'string') return node.children
  if (Array.isArray(node.children)) return node.children.map(nodeText).join('')
  return ''
}
function findButton(root, text) {
  return findNode(root, (n) => n.type === 'button' && nodeText(n).trim() === text)
}

// 直通缓存桩：记录资源/参数/force 与失效调用，聚焦加载分支与写后定向失效断言
function makeCacheStub(cacheCalls, invalidated) {
  return {
    versions: {},
    cachedGet: (resource, params, fetcher, opts = {}) => {
      cacheCalls.push([resource, params, !!opts.force])
      return fetcher()
    },
    invalidate: (resource) => invalidated.push(resource),
  }
}

function wrapApi(api, calls) {
  return Object.fromEntries(Object.entries(api).map(([name, fn]) => [name, async (...args) => {
    calls.push([name, ...args])
    return fn(...args)
  }]))
}

// ---- 真实面板 harness：非 inlineTemplate 编译以直接访问 setup 状态，另编译模板渲染 ----
async function panelHarness(file, { props: propsInit = {}, api = {}, provide = {} } = {}) {
  const calls = []
  const cacheCalls = []
  const invalidated = []
  const pushes = []
  const { descriptor, errors } = parse(read(file))
  assert.deepEqual(errors, [])
  const compiled = compileScript(descriptor, { id: 'gw-panel-test', genDefaultAs: '__component' })
  let mounted, activated, deactivated, unmounted
  const vueMod = {
    ...Vue,
    onMounted: (fn) => { mounted = fn },
    onActivated: (fn) => { activated = fn },
    onDeactivated: (fn) => { deactivated = fn },
    onUnmounted: (fn) => { unmounted = fn },
  }
  const modules = {
    vue: vueMod,
    'vue-router': { useRouter: () => ({ push: (to) => pushes.push(to), currentRoute: { value: { query: {} } } }) },
    '@/api': wrapApi(api, calls),
    '@/stores/queryCache': { useQueryCacheStore: () => makeCacheStub(cacheCalls, invalidated), TTL_MONITOR: 30000 },
    '@/utils/roleLabels': roleLabels,
    './TraceFlow.vue': { default: { name: 'TraceFlow', render: () => Vue.h('div', 'TRACE-FLOW') } },
  }
  const component = new Function('modules', `${transformImports(compiled.content)}\nreturn __component;`)(modules)
  const props = Vue.reactive({ ...propsInit })
  let exposed = {}
  // 应用级 provide 支持面板 inject（守卫源注册/写锁）
  const app = Vue.createApp({})
  for (const [key, value] of Object.entries(provide)) app.provide(key, value)
  const bindings = app.runWithContext(() => component.setup(props, { expose: (e) => { exposed = e } }))

  // 面板模板在 v-if/v-else 分支间有装饰注释，独立编译时剥离以保证分支相邻判定（仅测试编译，不改源文件）
  const tplSource = descriptor.template.content.replace(/<!--[\s\S]*?-->/g, '')
  const tpl = compileTemplate({ source: tplSource, id: 'gw-panel-test', filename: file })
  assert.deepEqual(tpl.errors, [])
  const renderCode = tpl.code
    .replace(/import\s+\{([^}]+)\}\s+from\s+['"]vue['"];?/g, (_, names) => `const { ${names.replace(/\bas\b/g, ':')} } = Vue;`)
    .replace(/export\s+function\s+render/, 'function render')
  const render = new Function('Vue', `${renderCode}\nreturn render;`)(Vue)
  // 无 bindingMetadata 的模板全部经 _ctx 访问：从 setup bindings 解包，props 兜底
  const ctx = new Proxy({}, {
    get: (_, key) => (key in bindings ? Vue.unref(bindings[key]) : props[key]),
    set: (_, key, value) => {
      const b = bindings[key]
      if (Vue.isRef(b)) b.value = value
      else bindings[key] = value
      return true
    },
    has: () => true,
  })

  if (mounted) await mounted()
  await flush()
  return {
    calls, cacheCalls, invalidated, pushes, bindings, exposed, props, flush,
    html: async () => (await renderToString(Vue.createSSRApp({ render: () => render(ctx, []) }))).replace(/<!--[\s\S]*?-->/g, ''),
    setSection: async (section) => { props.section = section; await flush() },
    activate: async () => { if (activated) activated(); await flush() },
    deactivate: () => { if (deactivated) deactivated() },
    unmount: () => { if (unmounted) unmounted() },
    button: (text) => findButton(render(ctx, []), text),
  }
}

// ---- GatewayView harness：inlineTemplate + 面板桩 + 真实守卫接线（桩路由钩子） ----
const PANEL_FILES = {
  upstreams: '@/components/gateway/UpstreamsPanel.vue',
  rules: '@/components/gateway/RulesPanel.vue',
  routes: '@/components/gateway/RoleRoutesPanel.vue',
  keys: '@/components/gateway/KeysPanel.vue',
  tokens: '@/components/gateway/TokenPanel.vue',
  logs: '@/components/gateway/LogsPanel.vue',
  security: '@/components/gateway/SecurityPanel.vue',
}

async function gatewayHarness(query = {}) {
  const calls = []
  const cacheCalls = []
  const invalidated = []
  const pushes = []
  const replaces = []
  const refreshCalls = []
  const mountedHooks = []
  let activated, updateGuard, leaveGuard, guardApi
  const route = Vue.reactive({ query: { ...query } })
  const router = {
    // push 先经同路由更新守卫（草稿拦截），放行后才提交 query，模拟真实路由语义
    push: async (to) => {
      pushes.push(to)
      const ok = updateGuard ? await updateGuard({ query: { ...to.query } }) : true
      if (ok !== false) route.query = { ...to.query }
    },
    replace: (to) => { replaces.push(to); route.query = { ...to.query } },
    currentRoute: route,
  }
  const api = wrapApi({
    getGatewayOverview: () => ({ data: { upstream_count: 3, upstream_enabled: 2, rule_count: 1, rule_enabled: 1, key_count: 2, key_enabled: 2, upstream_health: { healthy: 2, degraded: 1, down: 0 }, recent_risks: [] } }),
    getGatewayStats: (days) => ({ data: { overview: { total: 10, ok: 9, errors: 1, blocked: 0, success_rate: 0.9, avg_latency_ms: 120, tokens: 5000, risky: 1 }, daily: [{ day: '2026-12-01', ok: 9, errors: 1, blocked: 0 }], by_channel: [], by_model: [], by_risk: [], top_keys: [], by_attribution: [], by_user: [] } }),
  }, calls)

  // 编译真实守卫源码：核心逻辑 + Vue 接线均为真实代码，仅桩接路由钩子与生命周期
  const guardCode = transformImports(read('../composables/useGatewayNavigationGuard.js')).replace(/\bexport\s+/g, '')
  const guardModule = new Function('modules', `${guardCode}\nreturn { useGatewayNavigationGuard };`)({
    vue: { ...Vue, onMounted: (fn) => mountedHooks.push(fn), onBeforeUnmount: () => {} },
    'vue-router': { onBeforeRouteUpdate: (fn) => { updateGuard = fn }, onBeforeRouteLeave: (fn) => { leaveGuard = fn } },
    '../utils/gatewayNavigation.js': gatewayNavigation,
  })
  const wrappedGuard = { useGatewayNavigationGuard: (opts) => { guardApi = guardModule.useGatewayNavigationGuard(opts); return guardApi } }

  const panelStubs = Object.fromEntries(Object.entries(PANEL_FILES).map(([name, path]) => [path, {
    default: {
      name, props: ['section', 'event'],
      setup(props, { expose }) {
        expose({ refresh: (force) => refreshCalls.push([name, force]) })
        return () => Vue.h('p', `PANEL-${name}-${props.section}${props.event ? `-${props.event}` : ''}`)
      },
    },
  }]))

  const { descriptor, errors } = parse(read('../views/GatewayView.vue'))
  assert.deepEqual(errors, [])
  const compiled = compileScript(descriptor, { id: 'gw-view-test', inlineTemplate: true, genDefaultAs: '__component' })
  const component = new Function('modules', `${transformImports(compiled.content)}\nreturn __component;`)({
    vue: { ...Vue, provide: () => {}, onMounted: (fn) => mountedHooks.push(fn), onActivated: (fn) => { activated = fn } },
    'vue-router': { useRoute: () => route, useRouter: () => router },
    '@/api': api,
    '@/stores/queryCache': { useQueryCacheStore: () => makeCacheStub(cacheCalls, invalidated), TTL_MONITOR: 30000 },
    '@/composables/useGatewayNavigationGuard': wrappedGuard,
    '@/utils/gatewayNavigation': gatewayNavigation,
    ...panelStubs,
  })
  const render = component.setup({}, { expose() {} })
  for (const hook of mountedHooks) await hook()
  await flush()
  return {
    calls, cacheCalls, invalidated, pushes, replaces, refreshCalls, route, flush,
    guard: guardApi,
    html: async () => (await renderToString(Vue.createSSRApp({ render }))).replace(/<!--[\s\S]*?-->/g, ''),
    nodes: () => render({}, []),
    button: (text) => findButton(render({}, []), text),
    click: async (text) => {
      const node = findButton(render({}, []), text)
      assert.ok(node, `未找到按钮：${text}`)
      node.props.onClick()
      await flush()
    },
    setQuery: async (next) => { route.query = { ...next }; await flush() },
    activate: async () => { if (activated) activated(); await flush() },
    leave: () => (leaveGuard ? leaveGuard() : true),
  }
}

// ================= GatewayView：URL 权威 / 三分区 / 按需取数 =================

test('默认进入仪表盘运行概览，replace 规范化且只拉 overview+stats', async () => {
  const view = await gatewayHarness()
  assert.deepEqual(view.replaces, [{ query: { tab: 'dashboard', section: 'overview' } }])
  assert.deepEqual(view.pushes, [])
  assert.deepEqual(view.calls.map(([name]) => name), ['getGatewayOverview', 'getGatewayStats'])
  const html = await view.html()
  assert.match(html, /仪表盘 \/ 运行概览/)
  for (const label of ['运行概览', '调用趋势', '规则与密钥用量', '调用归属', '风险概况']) assert.ok(html.includes(label), label)
  assert.doesNotMatch(html, /PANEL-/)
  assert.ok(view.button('近30天'))
})

test('仪表盘子项按 needs 取数：趋势只拉 stats，风险拉 stats+overview', async () => {
  const trend = await gatewayHarness({ tab: 'dashboard', section: 'trend' })
  assert.deepEqual(trend.replaces, [])
  assert.deepEqual(trend.calls.map(([name]) => name), ['getGatewayStats'])
  assert.match(await trend.html(), /每日调用趋势/)
  const risks = await gatewayHarness({ tab: 'dashboard', section: 'risks' })
  assert.deepEqual(risks.calls.map(([name]) => name), ['getGatewayStats', 'getGatewayOverview'])
  assert.match(await risks.html(), /查看全部日志/)
})

test('区域1 选模块、区域2 选子项、区域3 互斥呈现，模块记忆恢复上次子项', async () => {
  const view = await gatewayHarness()
  await view.click('Token 分析')
  assert.deepEqual(view.pushes.at(-1), { query: { tab: 'tokens', section: 'overview' } })
  assert.match(await view.html(), /PANEL-tokens-overview/)
  assert.doesNotMatch(await view.html(), /PANEL-security|运行概览/)
  const before = view.calls.length
  await view.click('Agent 上下文构成')
  assert.match(await view.html(), /PANEL-tokens-context/)
  assert.equal(view.calls.length, before) // 面板自加载，父视图不代取数
  await view.click('仪表盘')
  assert.match(await view.html(), /仪表盘 \/ 运行概览/)
  await view.click('Token 分析')
  assert.deepEqual(view.pushes.at(-1), { query: { tab: 'tokens', section: 'context' } })
  assert.match(await view.html(), /PANEL-tokens-context/)
})

test('旧 event 深链强制 security/events 且优先于冲突 section，非 security 移除 event', async () => {
  const legacy = await gatewayHarness({ tab: 'security', event: 'ev1' })
  assert.deepEqual(legacy.replaces, [{ query: { tab: 'security', section: 'events', event: 'ev1' } }])
  assert.match(await legacy.html(), /PANEL-security-events-ev1/)
  const conflict = await gatewayHarness({ tab: 'security', section: 'mode', event: 'ev1' })
  assert.deepEqual(conflict.replaces, [{ query: { tab: 'security', section: 'events', event: 'ev1' } }])
  const other = await gatewayHarness({ tab: 'logs', section: 'query', event: 'ev1' })
  assert.deepEqual(other.replaces, [{ query: { tab: 'logs', section: 'query' } }])
  assert.match(await other.html(), /PANEL-logs-query/)
})

test('非法 tab/section 与数组/null 规范化到默认组合，保留无关 query', async () => {
  const invalid = await gatewayHarness({ tab: 'nope', section: 'zzz' })
  assert.deepEqual(invalid.replaces, [{ query: { tab: 'dashboard', section: 'overview' } }])
  const arr = await gatewayHarness({ tab: ['tokens'], section: null })
  assert.deepEqual(arr.replaces, [{ query: { tab: 'dashboard', section: 'overview' } }])
  const partial = await gatewayHarness({ tab: 'tokens', section: 'zzz' })
  assert.deepEqual(partial.replaces, [{ query: { tab: 'tokens', section: 'overview' } }])
  const keep = await gatewayHarness({ tab: 'tokens', section: 'models', foo: 'bar' })
  assert.deepEqual(keep.replaces, [])
  await keep.click('仪表盘')
  assert.deepEqual(keep.pushes.at(-1), { query: { foo: 'bar', tab: 'dashboard', section: 'overview' } })
})

test('直接 URL 非法 section 回模块默认项而非点击记忆，外部地址变化驱动三分区', async () => {
  const view = await gatewayHarness({ tab: 'tokens', section: 'context' })
  await view.setQuery({ tab: 'tokens', section: 'zzz' })
  assert.deepEqual(view.replaces.at(-1), { query: { tab: 'tokens', section: 'overview' } })
  await view.setQuery({ tab: 'logs', section: 'query' })
  assert.match(await view.html(), /PANEL-logs-query/)
})

test('「刷新当前项」仪表盘 force 重取 needs，面板走自身刷新，scan 隐藏通用刷新', async () => {
  const view = await gatewayHarness()
  await view.click('刷新当前项')
  assert.ok(view.cacheCalls.slice(-2).every(([, , force]) => force === true))
  // 面板自身刷新入口由真实面板测试覆盖（SSR 不填充模板 ref）；此处校验刷新按钮按子项显隐
  const tokens = await gatewayHarness({ tab: 'tokens', section: 'overview' })
  assert.ok(tokens.button('刷新当前项'))
  const scan = await gatewayHarness({ tab: 'security', section: 'scan' })
  assert.equal(scan.button('刷新当前项'), undefined)
  const events = await gatewayHarness({ tab: 'security', section: 'events' })
  assert.ok(events.button('刷新当前项'))
})

test('KeepAlive 回页首次不重复取数，再次回页重验当前子项', async () => {
  const view = await gatewayHarness()
  const before = view.calls.length
  await view.activate()
  assert.equal(view.calls.length, before)
  await view.activate()
  assert.equal(view.calls.length, before + 2)
})

// ================= GatewayView：草稿/敏感值导航守卫 =================

function registerConfig(view, { dirty = true, save, discard } = {}) {
  let isDirty = dirty
  const src = {
    id: 'security-config', scope: 'security', kind: 'config', label: '安全配置（模式/检测/规则/名单）',
    isDirty: () => isDirty,
    save: save || (async () => { isDirty = false }),
    discard: discard || (() => { isDirty = false }),
  }
  view.guard.register(src)
  return { setDirty: (v) => { isDirty = v }, getDirty: () => isDirty }
}

test('dirty 配置跨模块弹窗：留在本页不导航，不保留按基线还原后导航', async () => {
  const view = await gatewayHarness({ tab: 'security', section: 'mode' })
  let discarded = false
  // 真实面板 discard 会按基线还原使 isDirty 转 false，此处模拟该语义
  const cfg = registerConfig(view, { discard: () => { discarded = true; cfg.setDirty(false) } })
  await view.click('仪表盘')
  assert.match(await view.html(), /配置未保存/)
  assert.equal(view.route.query.tab, 'security') // 守卫取消，URL/内容不提前更新
  await view.click('留在本页')
  assert.equal(view.route.query.tab, 'security')
  assert.equal(cfg.getDirty(), true)
  await view.click('仪表盘')
  await view.click('不保留直接离开')
  assert.equal(discarded, true)
  assert.equal(view.route.query.tab, 'dashboard')
  assert.match(await view.html(), /仪表盘 \/ 运行概览/)
})

test('dirty 配置保存失败留页并展示来源，保存成功才放行', async () => {
  const view = await gatewayHarness({ tab: 'security', section: 'mode' })
  let attempts = 0
  const cfg = registerConfig(view, { save: async () => { attempts += 1; if (attempts === 1) throw new Error('boom'); cfg.setDirty(false) } })
  await view.click('仪表盘')
  await view.click('保存后离开')
  assert.match(await view.html(), /以下来源保存失败或仍有未保存改动/)
  assert.match(await view.html(), /安全配置/)
  assert.equal(view.route.query.tab, 'security')
  await view.click('保存后离开') // 重试成功并推进基线
  assert.equal(view.route.query.tab, 'dashboard')
})

test('同模块子项切换保留草稿不弹窗，写操作中禁止导航', async () => {
  const view = await gatewayHarness({ tab: 'security', section: 'mode' })
  registerConfig(view)
  await view.click('黑白名单')
  assert.equal(view.guard.state.prompt, null)
  assert.equal(view.route.query.section, 'lists')
  assert.match(await view.html(), /PANEL-security-lists/)
  view.guard.setWriting(true)
  await view.click('仪表盘')
  assert.equal(view.route.query.tab, 'security')
  assert.equal(view.guard.state.prompt, null)
  view.guard.setWriting(false)
})

test('dirty 配置刷新弹窗：取消保留草稿，丢弃并刷新还原草稿后放行', async () => {
  const view = await gatewayHarness({ tab: 'security', section: 'mode' })
  const cfg = registerConfig(view)
  await view.click('刷新当前项')
  assert.match(await view.html(), /保存后刷新/)
  await view.click('取消')
  assert.equal(view.guard.state.prompt, null)
  assert.equal(cfg.getDirty(), true) // 取消不动草稿
  await view.click('刷新当前项')
  await view.click('丢弃并刷新')
  assert.equal(view.guard.state.prompt, null)
  assert.equal(cfg.getDirty(), false) // 丢弃按基线还原后放行刷新（面板刷新入口由真实面板测试覆盖）
})

test('未提交备注仅退出网关拦截，切模块保留；一次性明文离开需确认', async () => {
  const view = await gatewayHarness({ tab: 'security', section: 'events' })
  let note = '待提交备注'
  view.guard.register({ id: 'security-notes', scope: 'security', kind: 'note', label: '未提交的事件处置备注', isDirty: () => !!note, discard: () => { note = '' } })
  await view.click('仪表盘')
  assert.equal(view.guard.state.prompt, null) // note 不拦截切模块
  assert.equal(view.route.query.tab, 'dashboard')
  const pending = view.leave()
  await flush()
  assert.match(await view.html(), /处置备注未提交/)
  view.guard.choose('discard')
  assert.equal(await pending, true)
  assert.equal(note, '')

  const keys = await gatewayHarness({ tab: 'keys', section: 'list' })
  let plain = 'sk-***'
  keys.guard.register({ id: 'key-plain', scope: 'keys', kind: 'secret', label: '未确认保存的一次性明文密钥', isDirty: () => !!plain, discard: () => { plain = '' } })
  await keys.click('仪表盘')
  assert.match(await keys.html(), /一次性密钥尚未确认保存/)
  await keys.click('留下')
  assert.equal(keys.route.query.tab, 'keys')
  await keys.click('仪表盘')
  await keys.click('已保存并离开')
  assert.equal(plain, '')
  assert.equal(keys.route.query.tab, 'dashboard')
})

// ================= TokenPanel：按子项取数 / 钻取竞态 / 刷新 =================

const tokenApi = {
  getGatewayTokenAnalysis: () => ({ data: { gateway: { overview: { total: 5, tokens: 1000 }, daily: [], by_key: [], by_model: [{ name: 'm1', total: 5, tokens: 1000 }], by_channel: [], by_role: [] }, agent: { overview: {}, token_comparison: null, segment_breakdown: [] }, keys_quota: [] } }),
  getContextExplorer: () => ({ data: { sessions: [], traces: [], dates: [], compare: null, session_id: '', selected_trace_id: '' } }),
  getGatewayTokenRequests: () => ({ data: { requests: [], count: 0, tokens: 0 } }),
}

test('Token 统计子项只拉合并统计，context latest 只拉 Explorer 且隐藏统计窗口', async () => {
  const overview = await panelHarness('../components/gateway/TokenPanel.vue', { props: { section: 'overview' }, api: tokenApi })
  assert.deepEqual(overview.calls.map(([name]) => name), ['getGatewayTokenAnalysis'])
  assert.deepEqual(overview.calls[0].slice(1), [7, 'days'])
  assert.equal(overview.bindings.showDaysControl.value, true)
  const context = await panelHarness('../components/gateway/TokenPanel.vue', { props: { section: 'context' }, api: tokenApi })
  assert.deepEqual(context.calls.map(([name]) => name), ['getContextExplorer'])
  assert.equal(context.bindings.showDaysControl.value, false)
})

test('Token 切子项关闭钻取并作废旧请求，window 模式按需补拉合并统计', async () => {
  let resolveDrill
  const view = await panelHarness('../components/gateway/TokenPanel.vue', {
    props: { section: 'models' },
    api: { ...tokenApi, getGatewayTokenRequests: () => new Promise((r) => { resolveDrill = r }) },
  })
  view.bindings.openDrill('model', 'm1')
  assert.equal(view.bindings.drill.visible, true)
  await view.setSection('channels')
  assert.equal(view.bindings.drill.visible, false)
  resolveDrill({ data: { requests: [{ id: 'late' }], count: 1, tokens: 1 } })
  await flush()
  assert.deepEqual(view.bindings.drill.requests, []) // 迟到钻取响应不回填

  const ctx = await panelHarness('../components/gateway/TokenPanel.vue', { props: { section: 'context' }, api: tokenApi })
  ctx.bindings.switchCtxMode('window')
  await flush()
  assert.ok(ctx.calls.map(([name]) => name).includes('getGatewayTokenAnalysis'))
  assert.equal(ctx.bindings.showDaysControl.value, true)
})

test('Token 统一刷新入口：统计项刷合并统计，context latest/history 刷 Explorer', async () => {
  const stats = await panelHarness('../components/gateway/TokenPanel.vue', { props: { section: 'overview' }, api: tokenApi })
  await stats.exposed.refresh(1)
  assert.equal(stats.calls.filter(([name]) => name === 'getGatewayTokenAnalysis').length, 2)
  const ctx = await panelHarness('../components/gateway/TokenPanel.vue', { props: { section: 'context' }, api: tokenApi })
  await ctx.exposed.refresh(1)
  assert.equal(ctx.calls.filter(([name]) => name === 'getContextExplorer').length, 2)
  assert.equal(ctx.calls.filter(([name]) => name === 'getGatewayTokenAnalysis').length, 0)
})

// ================= KeysPanel：同屏加载 / 明文生命周期 =================

const keysApi = {
  listGatewayKeys: () => ({ data: { keys: [{ id: 'k1', name: 'demo', key_type: 'public', enabled: true, token_quota: 0, request_quota: 0, bound_users: [] }], models: [] } }),
  listUsers: () => ({ data: { users: [{ id: 1, username: 'alice' }] } }),
  getGatewayInternalKey: () => ({ data: { meta: { configured: true, prefix: 'sk-int', enabled: true, created_at: '', request_count: 0, token_used: 0 } } }),
  createGatewayKey: () => ({ data: { key: { key: 'sk-***' } } }),
  updateGatewayKey: () => ({ data: {} }),
  deleteGatewayKey: () => ({ data: {} }),
  resetGatewayKey: () => ({ data: {} }),
  rotateGatewayInternalKey: () => ({ data: { key: { key: 'sk-***' } } }),
}

test('密钥单模块同屏：列表+内部元数据并行加载，首次激活不重复取数', async () => {
  const view = await panelHarness('../components/gateway/KeysPanel.vue', { props: { section: 'list' }, api: keysApi })
  assert.deepEqual(view.calls.map(([name]) => name).sort(), ['getGatewayInternalKey', 'listGatewayKeys', 'listUsers'])
  assert.equal(view.bindings.loading.value, false)
  assert.equal(view.bindings.internalLoading.value, false)
  assert.equal(view.bindings.internalMeta.value.configured, true)
  const html = await view.html()
  assert.ok(html.includes('生成密钥') && html.includes('系统内部调用密钥') && html.includes('轮换密钥'))
  // KeepAlive 首次激活不重复取数；再次激活才重验两项
  const before = view.calls.length
  await view.activate()
  assert.equal(view.calls.length, before)
  await view.activate()
  assert.equal(view.calls.length, before + 2)
  assert.equal(view.bindings.loading.value, false)
  assert.equal(view.bindings.internalLoading.value, false)
})

test('一次性明文：创建在途时停用面板，迟到响应不重现明文', async () => {
  let resolveCreate
  const view = await panelHarness('../components/gateway/KeysPanel.vue', {
    props: { section: 'list' },
    api: { ...keysApi, createGatewayKey: () => new Promise((r) => { resolveCreate = r }) },
  })
  view.bindings.form.name = 'demo'
  const saving = view.bindings.onSave()
  view.deactivate()
  resolveCreate({ data: { key: { key: 'sk-***' } } })
  await saving
  await flush()
  assert.equal(view.bindings.newPlainKey.value, '')
})

test('一次性明文：secret 源拦截离开，确认保存即清空，停用再次清值', async () => {
  const core = Vue.reactive({ prompt: null, saving: false, writing: false })
  const guard = createGatewayGuardCore(core)
  const view = await panelHarness('../components/gateway/KeysPanel.vue', {
    props: { section: 'list' },
    api: keysApi,
    provide: { gwRegisterSource: guard.register, gwUnregisterSource: guard.unregister, gwSetWriting: guard.setWriting },
  })
  await view.bindings.onSave()
  assert.equal(view.bindings.newPlainKey.value, 'sk-***')
  assert.equal(guard.hasBlocking(), true)
  const pending = guard.requestNavigate(null)
  await flush()
  assert.equal(core.prompt.kind, 'secret')
  guard.choose('saved-leave')
  assert.equal(await pending, true)
  assert.equal(view.bindings.newPlainKey.value, '')
  // 停用再次清值
  view.bindings.newPlainKey.value = 'sk-***'
  view.deactivate()
  assert.equal(view.bindings.newPlainKey.value, '')
})

// ================= SecurityPanel：独立加载 / 基线 / 深链 / 保存范围 =================

const securityApi = {
  getGatewaySettings: () => ({ data: { settings: { audit_mode: 'audit', retry_count: 2, log_retention_days: 30, disabled_rules: [], blacklist: [], whitelist: [], unicode_detection: 1, tool_cmd_detection: 1, outbound_detection: 1, security_alert_min_severity: 'medium' } } }),
  getGatewayRules: () => ({ data: { rules: [{ id: 'r1', category: 'injection' }], category_labels: { injection: '注入' } } }),
  listGatewaySecurityEvents: () => ({ data: { events: [{ id: 'ev1', status: 'pending', severity: 'high' }], pending: 1, unacked_alerts: 0, resolutions: [], resolution_labels: {} } }),
  getGatewaySecurityEvent: (id) => ({ data: { event: { id, status: 'pending', severity: 'high' } } }),
  saveGatewaySettings: (payload) => ({ data: { settings: payload } }),
  gatewayScanPreview: () => ({ data: { risk_level: 'none' } }),
  suggestGatewaySecurityEvent: () => ({ data: { event: {} } }),
  resolveGatewaySecurityEvent: () => ({ data: { event: {} } }),
  reopenGatewaySecurityEvent: () => ({ data: { event: {} } }),
  deleteGatewaySecurityEvent: () => ({ data: {} }),
}

test('安全 events 只拉事件，mode 拉设置并建立基线，rules 加内置规则，scan 零请求', async () => {
  const events = await panelHarness('../components/gateway/SecurityPanel.vue', { props: { section: 'events' }, api: securityApi })
  assert.deepEqual(events.calls.map(([name]) => name), ['listGatewaySecurityEvents'])
  const mode = await panelHarness('../components/gateway/SecurityPanel.vue', { props: { section: 'mode' }, api: securityApi })
  assert.deepEqual(mode.calls.map(([name]) => name), ['getGatewaySettings'])
  assert.ok(mode.bindings.configBaseline.value)
  const rules = await panelHarness('../components/gateway/SecurityPanel.vue', { props: { section: 'rules' }, api: securityApi })
  assert.deepEqual(rules.calls.map(([name]) => name).sort(), ['getGatewayRules', 'getGatewaySettings'])
  const scan = await panelHarness('../components/gateway/SecurityPanel.vue', { props: { section: 'scan' }, api: securityApi })
  assert.deepEqual(scan.calls, [])
  await scan.exposed.refresh(1)
  assert.deepEqual(scan.calls, [])
})

test('安全配置草稿：discard 按真实基线还原，自动重验不覆盖 dirty，保存推进基线并定向失效', async () => {
  const view = await panelHarness('../components/gateway/SecurityPanel.vue', { props: { section: 'mode' }, api: securityApi })
  view.bindings.settings.audit_mode = 'block'
  assert.equal(view.bindings.configDirty(), true)
  // 自动重验（再次 loadSettings）不得覆盖 dirty 草稿
  await view.bindings.loadSettings(0)
  assert.equal(view.bindings.settings.audit_mode, 'block')
  // discard 还原到最近成功基线
  view.bindings.discardConfig()
  assert.equal(view.bindings.settings.audit_mode, 'audit')
  assert.equal(view.bindings.configDirty(), false)
  // 保存提交全部白名单字段，成功后推进基线、失效 gateway/alerts
  view.bindings.settings.audit_mode = 'warn'
  await view.bindings.onSave()
  const saveCall = view.calls.find(([name]) => name === 'saveGatewaySettings')
  assert.ok(saveCall)
  assert.equal(saveCall[1].audit_mode, 'warn')
  assert.ok('unicode_detection' in saveCall[1] && 'disabled_rules' in saveCall[1])
  assert.equal(view.bindings.configDirty(), false)
  assert.ok(view.invalidated.includes('gateway') && view.invalidated.includes('alerts'))
})

test('安全事件深链：目标不在列表按 ID 补取展开，404 明确提示', async () => {
  const ok = await panelHarness('../components/gateway/SecurityPanel.vue', { props: { section: 'events', event: 'ev-x' }, api: securityApi })
  assert.ok(ok.bindings.events.value.some((e) => e.id === 'ev-x'))
  assert.ok(ok.bindings.expanded.value.has('ev-x'))
  const missing = await panelHarness('../components/gateway/SecurityPanel.vue', {
    props: { section: 'events', event: 'ev-x' },
    api: { ...securityApi, getGatewaySecurityEvent: () => { const e = new Error('gone'); e.response = { status: 404 }; throw e } },
  })
  assert.match(missing.bindings.deepLinkError.value, /不存在或已被删除/)
})

test('安全处置备注草稿：未提交标记 dirty，discard 清空，不随保存配置自动处置', async () => {
  const view = await panelHarness('../components/gateway/SecurityPanel.vue', { props: { section: 'events' }, api: securityApi })
  view.bindings.resolveForm.ev1 = { resolution: 'investigated', note: '待提交备注' }
  assert.equal(view.bindings.notesDirty(), true)
  view.bindings.discardNotes()
  assert.equal(view.bindings.notesDirty(), false)
  assert.equal(view.bindings.resolveForm.ev1.note, '')
})

// ================= LogsPanel：详情竞态 / 页码回退 / 清理失效 =================

const logsApi = {
  queryGatewayLogs: () => ({ data: { items: [{ id: 'L1', status: 'ok', risk_level: 'none' }, { id: 'L2', status: 'ok', risk_level: 'none' }], total: 2 } }),
  getGatewayLog: (id) => ({ data: { log: { id, request_body: '{}' } } }),
  purgeGatewayLogs: () => ({ data: { deleted: 3 } }),
  listGatewayKeys: () => ({ data: { keys: [] } }),
  listGatewayRoutingRules: () => ({ data: { rules: [] } }),
}

test('日志详情 A/B 快速切换不串条，迟到响应被目标 ID+序号丢弃', async () => {
  const resolvers = {}
  const view = await panelHarness('../components/gateway/LogsPanel.vue', {
    props: { section: 'query' },
    api: { ...logsApi, getGatewayLog: (id) => new Promise((r) => { resolvers[id] = r }) },
  })
  view.bindings.toggleExpand({ id: 'L1' })
  view.bindings.toggleExpand({ id: 'L2' })
  resolvers.L2({ data: { log: { id: 'L2' } } })
  resolvers.L1({ data: { log: { id: 'L1' } } })
  await flush()
  assert.equal(view.bindings.expanded.value, 'L2')
  assert.equal(view.bindings.detail.value.id, 'L2')
})

test('日志数据减少页码越界回合法页并重拉，清理过期日志定向失效 usage/gateway', async () => {
  const view = await panelHarness('../components/gateway/LogsPanel.vue', { props: { section: 'query' }, api: logsApi })
  view.bindings.page.value = 3
  await view.exposed.refresh(1)
  await flush()
  assert.equal(view.bindings.page.value, 1)
  assert.ok(view.calls.filter(([name]) => name === 'queryGatewayLogs').length >= 3)
  await view.bindings.onPurge()
  assert.ok(view.invalidated.includes('usage') && view.invalidated.includes('gateway'))
})

// ================= RoleRoutesPanel：部分保存 / 默认模型独立 / discard =================

const routesApi = {
  listGatewayRoleRoutes: () => ({ data: { roles: ['chat_answer', 'embed'], routes: [{ role: 'chat_answer', rule_id: '', model_name: 'm-old' }] } }),
  listGatewayRoutingRules: () => ({ data: { rules: [{ id: 'rule1', enabled: true, upstreams: ['u1'] }], upstreams: [{ id: 'u1', category: 'llm', models: ['m-old', 'm-new'] }], models: ['m-old', 'm-new'] } }),
  getGatewaySettings: () => ({ data: { settings: { default_model: 'm-old' } } }),
  upsertGatewayRoleRoute: () => ({ data: {} }),
  deleteGatewayRoleRoute: () => ({ data: {} }),
  saveGatewaySettings: () => ({ data: {} }),
}

test('角色多行部分保存：成功行推进基线，失败行保持 dirty 并提示', async () => {
  const view = await panelHarness('../components/gateway/RoleRoutesPanel.vue', {
    props: { section: 'bindings' },
    api: { ...routesApi, upsertGatewayRoleRoute: (role) => { if (role === 'embed') throw new Error('boom'); return { data: {} } } },
  })
  const [rowA, rowB] = view.bindings.rows.value
  rowA.model_name = 'm-new'
  rowB.model_name = 'm-new'
  await view.bindings.onSaveAll()
  assert.match(view.bindings.errorMsg.value, /部分角色保存失败/)
  assert.equal(rowA._orig_model, 'm-new')
  assert.equal(view.bindings.rowDirty(rowA), false)
  assert.equal(view.bindings.rowDirty(rowB), true)
  assert.ok(view.invalidated.includes('gateway'))
})

test('默认模型独立保存不重置角色草稿，discard 按基线还原行与默认模型', async () => {
  const view = await panelHarness('../components/gateway/RoleRoutesPanel.vue', { props: { section: 'bindings' }, api: routesApi })
  const [rowA] = view.bindings.rows.value
  rowA.model_name = 'm-new'
  view.bindings.defaultModel.value = 'm-other'
  await view.bindings.saveDefault()
  assert.equal(view.bindings.savedDefault.value, 'm-other')
  assert.equal(view.bindings.rowDirty(rowA), true) // 默认模型保存不动角色草稿
  view.bindings.discard()
  // discard 重建行对象，需读取最新行（旧引用已失效）
  const [restored] = view.bindings.rows.value
  assert.equal(restored.model_name, 'm-old')
  assert.equal(view.bindings.defaultModel.value, 'm-other')
  assert.equal(view.bindings.isDirty(), false)
})

test('KeepAlive 首次激活不重验：加载态正常解除，角色表与默认模型同屏呈现', async () => {
  const view = await panelHarness('../components/gateway/RoleRoutesPanel.vue', { props: { section: 'bindings' }, api: routesApi })
  // 模拟 KeepAlive 首次挂载后紧随的 activated（旧实现会推进 loadSeq 导致 loading 永不复位）
  await view.activate()
  assert.equal(view.bindings.loading.value, false)
  assert.equal(view.bindings.rows.value.length, 2)
  const html = await view.html()
  assert.ok(html.includes('加载路由中…') === false)
  assert.ok(html.includes('保存全部') && html.includes('网关默认模型') && html.includes('保存默认模型'))
  // 再次激活才重验，且不覆盖 dirty 草稿
  view.bindings.rows.value[0].model_name = 'm-new'
  await view.activate()
  assert.equal(view.bindings.rows.value[0].model_name, 'm-new')
  assert.equal(view.bindings.loading.value, false)
})

test('业务路由旧 default-model 深链回退单模块默认项，子导航不再拆分两子项', async () => {
  const view = await gatewayHarness({ tab: 'routes', section: 'default-model' })
  assert.deepEqual(view.replaces, [{ query: { tab: 'routes', section: 'bindings' } }])
  const html = await view.html()
  assert.match(html, /业务路由 \/ 路由配置/)
  assert.ok(html.includes('路由配置'))
  assert.ok(!html.includes('角色绑定') && !html.includes('网关默认模型')) // 子导航不再出现两个子项
})