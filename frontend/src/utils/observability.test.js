import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { parse, compileScript } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import MarkdownIt from 'markdown-it'
import * as contextTokens from './contextTokens.js'
import * as observabilityNavigation from './observabilityNavigation.js'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
const exists = (path) => existsSync(new URL(path, import.meta.url))
const observation = read('../views/ObservabilityView.vue')
const business = {
  days: 7, retention_days: 30,
  overview: { total: 4, completed: 3, succeeded: 2, failed: 1, processing: 1, cancelled: 0, completion_rate: 2 / 3, avg_response_seconds: 2.5 },
  daily: [{ day: '2026-10-30', total: 4, succeeded: 2, failed: 1 }],
  by_activity: [{ activity: '智能问答', total: 4, succeeded: 2, completion_rate: 2 / 3, avg_response_seconds: 2.5 }],
}

// 编译真实组件，以模拟 API 和挂载钩子执行逻辑，再用 Vue 渲染；不依赖浏览器或网络。
// query 为进入页面时的地址参数（三分区导航以 ?tab=&section= 为权威）。
async function observationHarness(canOps = false, fail = false, query = {}, authExtra = {}) {
  const calls = []
  const pushes = []
  const replaces = []
  let mounted, activated
  const route = Vue.reactive({ query: { ...query } })
  // push/replace 都以「新对象」替换 query，模拟真实路由并触发 watch(() => route.query)
  const router = {
    push: (to) => { pushes.push(to); route.query = { ...to.query } },
    replace: (to) => { replaces.push(to); route.query = { ...to.query } },
  }
  const data = {
    getMyObservabilityMetrics: business,
    getObservabilityMetrics: {
      overview: { total: 0, success_rate: 0, errors: 0, avg_latency_ms: 0, p95_latency_ms: 0, prompt_tokens: 0, completion_tokens: 0, avg_tokens_per_request: 0, llm_calls: 0, tool_calls: 0, token_overuse: false, token_warn_threshold: 0 },
      daily: [], by_agent: [], by_tool: [],
      golden_signals: { rate_per_day: 0, error_rate: 0, duration: { avg_ms: 0, p95_ms: 0 }, saturation: { avg_tokens_per_request: 0, overuse: false, utilization: 0 } },
      token_comparison: { current_avg: 0, previous_avg: 0, delta_pct: 0, trend: 'flat' },
    },
    getObservabilityTraces: { items: [], total: 0 },
    getObservabilityTrace: {}, getObservabilityTraceLogs: {},
    // 按 Tab 按需加载后新增的面板数据源（null 表示面板隐藏，不阻断渲染）
    getObsMonitor: {
      quality: { likes: 0, dislikes: 0, skill_reviews: { high: 0 }, online_eval: { avg_geval: null, samples: 0, low_count: 0 }, regression: null },
      security: { events_total: 0, pending: 0, unacked_alerts: 0, high: 0, critical: 0, tool_blocked: 0 },
      business: { counts: { sessions: 0, messages: 0, active_users: 0, uploads: 0, knowledge_bases: 0 } },
    },
    getSkillReviews: { summary: { total: 0, rejected: 0, high_risk: 0, unsupported: 0 }, items: [] },
    getToolRoutingMetrics: null, getSedimentSuggestions: null,
    getObsToolChains: { items: [] },
    getMyContextOverview: null, getMyContextSessions: { sessions: [] },
  }
  const api = Object.fromEntries(Object.entries(data).map(([name, value]) => [name, async (...args) => {
    calls.push([name, ...args])
    if (fail) throw new Error('private-tool-agent-error')
    return { data: value }
  }]))
  const { descriptor, errors } = parse(observation)
  assert.deepEqual(errors, [])
  const compiled = compileScript(descriptor, { id: 'obs-test', inlineTemplate: true, genDefaultAs: '__component' })
  const code = compiled.content.replace(/import\s+\{([^}]+)\}\s+from\s+['"]([^'"]+)['"];?/g, (_, names, source) => {
    return `const { ${names.replace(/\bas\b/g, ':')} } = modules[${JSON.stringify(source)}];`
  }).replace(/import\s+([A-Za-z_$][\w$]*)\s+from\s+['"]([^'"]+)['"];?/g, (_, name, source) => {
    // 子组件（ObsDashboard/ObsLogs 等）默认导入：以空渲染桩替代，聚焦父视图逻辑
    return `const ${name} = (modules[${JSON.stringify(source)}] || {}).default;`
  })
  const component = new Function('modules', `${code}\nreturn __component;`)({
    vue: { ...Vue, onMounted: (fn) => { mounted = fn }, onActivated: (fn) => { activated = fn } },
    '@/stores/auth': { useAuthStore: () => ({ canOps, ...authExtra }) }, '@/api': api,
    // 上下文 Token 展示口径：用真实纯函数模块（span Token / 压缩标记 / 128K 量纲）
    '@/utils/contextTokens': contextTokens,
    // 三分区导航契约：用真实模块，菜单/默认子项/needs/旧链接兼容都由它推导
    '@/utils/observabilityNavigation': observabilityNavigation,
    // 查询缓存测试桩：直通 fetcher（不缓存），聚焦视图加载分支断言
    '@/stores/queryCache': { useQueryCacheStore: () => ({ versions: {}, cachedGet: (r, p, fetcher) => fetcher() }), TTL_MONITOR: 30000 },
    'vue-router': { useRoute: () => route, useRouter: () => router },
    // 自加载子组件以可断言文本桩替代：父视图只负责挂载/隐藏，不代它们取数
    '@/components/observability/ObsDashboard.vue': { default: { name: 'ObsDashboard', props: ['section', 'metrics', 'monitor', 'loading', 'rangeLabel'], render() { return Vue.h('p', `DASH-${this.section}`) } } },
    '@/components/observability/ObsLogs.vue': { default: { name: 'ObsLogs', render: () => Vue.h('p', 'LOGS-PANEL') } },
    '@/components/observability/ObsAlerts.vue': { default: { name: 'ObsAlerts', render: () => Vue.h('p', 'ALERTS-PANEL') } },
    '@/components/observability/ObsCachePanel.vue': { default: { name: 'ObsCachePanel', render: () => Vue.h('p', 'CACHE-PANEL') } },
  })
  const render = component.setup({}, { expose() {} })
  await mounted()
  // onMounted 回调未 await loadSection：刷一轮事件循环确保首次加载与 URL 规范化完成
  const flush = () => new Promise((resolve) => setImmediate(resolve))
  await flush()
  return {
    calls,
    pushes,
    replaces,
    route,
    flush,
    // KeepAlive 回页钩子（首次激活由 onMounted 负责，之后每次回页重验当前子项）
    activate: async () => { activated(); await flush() },
    // 外部地址变化（浏览器前进/后退、其他页面深链）
    setQuery: async (next) => { route.query = { ...next }; await flush() },
    // SSR 会保留模板注释（含技术词汇），断言前剥离，仅校验用户可见内容
    html: async () => (await renderToString(Vue.createSSRApp({ render }))).replace(/<!--[\s\S]*?-->/g, ''),
    nodes: () => render({}, []),
    button: (text) => findNode(render({}, []), (node) => node.type === 'button' && typeof node.children === 'string' && node.children.trim() === text),
    click: async (text) => {
      const node = findNode(render({}, []), (n) => n.type === 'button' && typeof n.children === 'string' && n.children.trim() === text)
      assert.ok(node, `未找到按钮：${text}`)
      node.props.onClick()
      await flush()
    },
  }
}

async function suggestionsHarness(overrides = {}) {
  let mounted, unmounted
  const calls = []
  const draft = { id: 'draft-1', name: '待确认天气能力', status: 'pending', session_id: 's1', message_id: 'm1' }
  const defaults = {
    listSkills: async () => ({ data: { skills: [] } }),
    listPersonalSuggestions: async () => ({ data: { suggestions: [{ id: 'mine', count: 3, label: '当前天气查询', sample_query: '<script>我的天气</script>' }], drafts: [] } }),
    markPersonalSuggestionsSeen: async () => ({ data: { ids: ['mine'] } }),
    acceptPersonalSuggestion: async () => ({ data: { draft } }),
    dismissPersonalSuggestion: async () => ({ data: {} }),
    ...overrides,
  }
  const api = Object.fromEntries(Object.entries(defaults).map(([name, fn]) => [name, async (...args) => {
    calls.push([name, ...args])
    return fn(...args)
  }]))
  const { descriptor, errors } = parse(read('../views/SkillsView.vue'))
  assert.deepEqual(errors, [])
  const compiled = compileScript(descriptor, { id: 'suggestions-test', inlineTemplate: true, genDefaultAs: '__component' })
  const code = compiled.content.replace(/import\s+\{([^}]+)\}\s+from\s+['"]([^'"]+)['"];?/g, (_, names, source) =>
    `const { ${names.replace(/\bas\b/g, ':')} } = modules[${JSON.stringify(source)}];`
  ).replace(/import\s+([A-Za-z_$][\w$]*)\s+from\s+['"]([^'"]+)['"];?/g, (_, name, source) =>
    `const ${name} = modules[${JSON.stringify(source)}].default;`
  )
  const component = new Function('modules', `${code}\nreturn __component;`)({
    vue: { ...Vue, onMounted: fn => { mounted = fn }, onUnmounted: fn => { unmounted = fn }, onActivated: () => {} },
    'vue-router': { useRouter: () => ({ push() {} }) }, 'markdown-it': { default: MarkdownIt }, '@/api': api,
    '@/stores/queryCache': { useQueryCacheStore: () => ({ versions: {}, cachedGet: (r, p, fetcher) => fetcher() }), TTL_MONITOR: 30000 },
    '@/components/SkillDraftCard.vue': { default: { props: ['draft'], render() { return Vue.h('p', `${this.draft.name}:${this.draft.status}`) } } },
  })
  const render = component.setup({}, { expose() {} })
  await mounted()
  return { calls, draft, unmount: () => unmounted(),
    html: () => renderToString(Vue.createSSRApp({ render })),
    button: text => findNode(render({}, []), node => node.type === 'button' && typeof node.children === 'string' && node.children.trim() === text),
  }
}

test('个人建议只领展示窗口，接受后仅呈现草稿并转义问题', async () => {
  const view = await suggestionsHarness()
  assert.deepEqual(view.calls.map(([name]) => name), ['listSkills', 'listPersonalSuggestions', 'markPersonalSuggestionsSeen'])
  let html = await view.html()
  assert.match(html, /仅本人可见|7 天内不重复/)
  assert.match(html, /&lt;script&gt;我的天气&lt;\/script&gt;/)
  await view.button('查找资料并生成草稿').props.onClick()
  html = await view.html()
  assert.match(html, /待确认天气能力:pending/)
  assert.equal(view.button('查找资料并生成草稿'), undefined)
  assert.deepEqual(view.calls.map(([name]) => name), ['listSkills', 'listPersonalSuggestions', 'markPersonalSuggestionsSeen', 'acceptPersonalSuggestion'])
  view.unmount()
})

test('个人建议刷新恢复草稿但不重放发现，忽略后移除提示', async () => {
  const view = await suggestionsHarness()
  await view.button('忽略 7 天').props.onClick()
  assert.equal(view.button('忽略 7 天'), undefined)
  assert.equal(view.calls.at(-1)[0], 'dismissPersonalSuggestion')
  view.unmount()
  const restored = await suggestionsHarness({ listPersonalSuggestions: async () => ({ data: { suggestions: [], drafts: [{ id: 'old', name: '原轮次草稿', status: 'pending' }] } }) })
  assert.match(await restored.html(), /原轮次草稿:pending/)
  assert.deepEqual(restored.calls.map(([name]) => name), ['listSkills', 'listPersonalSuggestions'])
  restored.unmount()
})

test('切换页面取消建议发现且忽略迟到响应', async () => {
  let complete, signal
  const view = await suggestionsHarness({ acceptPersonalSuggestion: (id, s) => { signal = s; return new Promise(resolve => { complete = resolve }) } })
  const pending = view.button('查找资料并生成草稿').props.onClick()
  view.unmount()
  assert.equal(signal.aborted, true)
  complete({ data: { draft: view.draft } })
  await pending
  assert.doesNotMatch(await view.html(), /待确认天气能力:pending/)
})

test('取消发现可用，加载失败不泄露内部错误', async () => {
  const view = await suggestionsHarness({ acceptPersonalSuggestion: (id, signal) => new Promise((resolve, reject) => {
    signal.addEventListener('abort', () => reject(new Error('internal-discovery-error')), { once: true })
  }) })
  const pending = view.button('查找资料并生成草稿').props.onClick()
  view.button('取消发现').props.onClick()
  await pending
  assert.match(await view.html(), /已停止等待，未自动安装/)
  view.unmount()
  const failed = await suggestionsHarness({ listPersonalSuggestions: async () => { throw new Error('internal-discovery-error') } })
  assert.match(await failed.html(), /个人建议加载失败/)
  assert.doesNotMatch(await failed.html(), /internal-discovery-error/)
  failed.unmount()
})

test('建议 API 只对发现放宽超时且传递取消信号', async () => {
  const source = read('../api/index.js')
  const declaration = source.match(/export const acceptPersonalSuggestion = [^\n]+/)[0].replace('export ', '')
  const calls = []
  const accept = new Function('api', `${declaration}; return acceptPersonalSuggestion;`)({ post: (...args) => calls.push(args) })
  const signal = new AbortController().signal
  accept('a/b', signal)
  assert.equal(calls[0][0], '/skills/suggestions/a%2Fb/accept')
  assert.equal(calls[0][2].timeout, 200000)
  assert.equal(calls[0][2].signal, signal)
  assert.match(source, /timeout: 30000/)
  assert.doesNotMatch(observation, /s\.sample_query|openSedimentDialog|submitSediment/)
})

function findNode(node, predicate) {
  if (!node || typeof node !== 'object') return undefined
  if (predicate(node)) return node
  for (const child of Array.isArray(node.children) ? node.children : []) {
    const match = findNode(child, predicate)
    if (match) return match
  }
}

test('普通用户只请求个人指标，渲染结果不包含技术视图', async () => {
  const view = await observationHarness()
  assert.deepEqual(view.calls, [['getMyObservabilityMetrics', 7, 'days']])
  const html = await view.html()
  for (const text of ['我的使用概览', '使用次数', '服务完成率', '66.7%', '2.5 秒', '智能问答']) assert.ok(html.includes(text))
  // SSR 会保留模板注释（含技术词汇），断言前剥离，仅校验用户可见内容
  assert.doesNotMatch(html.replace(/<!--[\s\S]*?-->/g, ''), /Agent|Token|工具调用|请求追踪|LLM|PROMPT|RESPONSE/)
  const refresh = findNode(view.nodes(), (node) => node.type === 'button' && typeof node.children === 'string' && node.children.trim() === '刷新')
  assert.ok(refresh)
  await refresh.props.onClick()
  assert.deepEqual(view.calls, [['getMyObservabilityMetrics', 7, 'days'], ['getMyObservabilityMetrics', 7, 'days']])
})

test('运维三分区：区域1 选模块、区域2 选子项、区域3 只呈现该项并按 needs 取数', async () => {
  const view = await observationHarness(true)
  // 默认 DashBoard / 指标概览：只拉指标与监控聚合，不再全量 Promise.all
  assert.deepEqual(view.calls.map(([name]) => name), ['getObservabilityMetrics', 'getObsMonitor'])
  // 地址缺参数：用 replace 规范化，不产生多余历史记录
  assert.deepEqual(view.replaces, [{ query: { tab: 'dashboard', section: 'cards' } }])
  assert.deepEqual(view.pushes, [])
  let html = await view.html()
  assert.match(html, /Agent 可观测性/)
  assert.match(html, /DashBoard \/ 指标概览/)
  assert.match(html, /DASH-cards/)
  assert.doesNotMatch(html, /我的使用概览|业务功能使用情况/)
  // 区域2 只列当前模块的子项，不混入其他模块
  for (const label of ['指标概览', '对话趋势', '业务概况', '质量与安全概况', '模型调用资源']) assert.ok(html.includes(label), label)
  assert.doesNotMatch(html, /实时告警分析|日志查询|工具路由分析/)
  // 区域1 四个模块入口保留
  for (const label of ['DashBoard', '日志记录', '指标监控', '链路追踪']) assert.ok(view.button(label), label)

  await view.click('指标监控')
  html = await view.html()
  assert.match(html, /指标监控 \/ 实时告警分析/)
  assert.match(html, /ALERTS-PANEL/)
  assert.doesNotMatch(html, /Token 消耗|DASH-/)
  // 告警面板自加载：父视图不代它取数
  assert.deepEqual(view.calls.map(([name]) => name), ['getObservabilityMetrics', 'getObsMonitor'])
  assert.deepEqual(view.pushes.at(-1), { query: { tab: 'metrics', section: 'alerts' } })
  // 不适用全局区间的子项不显示「今日/近7天/近30天」
  assert.equal(view.button('近30天'), undefined)

  await view.click('性能指标')
  html = await view.html()
  assert.match(html, /Token 消耗/)
  assert.doesNotMatch(html, /网关安全事件|ALERTS-PANEL/)
  assert.ok(view.button('近30天'))
  assert.deepEqual(view.calls.at(-1), ['getObservabilityMetrics', 7, 'days', 0])

  await view.click('安全指标')
  html = await view.html()
  assert.match(html, /网关安全事件/)
  assert.match(html, /Skill 安全预审/)
  assert.doesNotMatch(html, /Token 消耗/)
  assert.ok(view.calls.map(([name]) => name).includes('getSkillReviews'))

  await view.click('链路追踪')
  html = await view.html()
  assert.match(html, /链路追踪 \/ 请求追踪/)
  assert.match(html, /请求追踪（Traces）/)
  let names = view.calls.map(([name]) => name)
  assert.ok(names.includes('getObservabilityTraces'))
  // 未进入「工具调用链 / 工具路由分析」子项前不预取
  assert.ok(!names.includes('getObsToolChains'))
  assert.ok(!names.includes('getToolRoutingMetrics'))
  await view.click('工具调用链')
  assert.ok(view.calls.map(([name]) => name).includes('getObsToolChains'))
  await view.click('工具路由分析')
  names = view.calls.map(([name]) => name)
  assert.ok(names.includes('getToolRoutingMetrics'))
  assert.match(await view.html(), /链路追踪 \/ 工具路由分析/)

  // 切回模块恢复该模块上次使用的子项
  await view.click('DashBoard')
  assert.match(await view.html(), /DASH-cards/)
  assert.deepEqual(view.pushes.at(-1), { query: { tab: 'dashboard', section: 'cards' } })
  // 日志记录由 ObsLogs 自加载，父视图不取数
  const before = view.calls.length
  await view.click('日志记录')
  assert.match(await view.html(), /LOGS-PANEL/)
  assert.equal(view.calls.length, before)
})

test('旧告警深链与非法参数规范化到合法子项，合法深链直达且只取所需资源', async () => {
  const legacy = await observationHarness(true, false, { tab: 'metrics', focus: 'alerts' })
  assert.deepEqual(legacy.calls, [])
  assert.deepEqual(legacy.replaces, [{ query: { tab: 'metrics', section: 'alerts' } }])
  assert.deepEqual(legacy.pushes, [])
  assert.deepEqual(legacy.route.query, { tab: 'metrics', section: 'alerts' })
  assert.match(await legacy.html(), /ALERTS-PANEL/)

  const invalid = await observationHarness(true, false, { tab: 'nope', section: 'zzz' })
  assert.deepEqual(invalid.replaces, [{ query: { tab: 'dashboard', section: 'cards' } }])
  assert.deepEqual(invalid.calls.map(([name]) => name), ['getObservabilityMetrics', 'getObsMonitor'])

  const partial = await observationHarness(true, false, { tab: 'metrics', section: 'nope' })
  assert.deepEqual(partial.replaces, [{ query: { tab: 'metrics', section: 'alerts' } }])

  const deep = await observationHarness(true, false, { tab: 'traces', section: 'tools' })
  assert.deepEqual(deep.replaces, [])
  assert.deepEqual(deep.pushes, [])
  assert.deepEqual(deep.calls.map(([name]) => name), ['getObsToolChains'])
  assert.match(await deep.html(), /链路追踪 \/ 工具调用链/)
})

test('外部地址变化驱动三分区，KeepAlive 回页重验当前子项', async () => {
  const view = await observationHarness(true)
  const initial = view.calls.length
  await view.setQuery({ tab: 'metrics', section: 'cache' })
  assert.match(await view.html(), /CACHE-PANEL/)
  assert.equal(view.calls.length, initial)
  await view.setQuery({ tab: 'metrics', section: 'performance' })
  assert.match(await view.html(), /Token 消耗/)
  assert.deepEqual(view.calls.at(-1), ['getObservabilityMetrics', 7, 'days', 0])
  const before = view.calls.length
  await view.activate() // 首次激活由 onMounted 负责，不重复取数
  assert.equal(view.calls.length, before)
  await view.activate() // 再次回页：重验当前子项（新鲜度由 queryCache 决定）
  assert.equal(view.calls.length, before + 1)
})

test('「刷新当前项」只强制重取当前子项，自加载面板走组件自身刷新', async () => {
  const view = await observationHarness(true, false, { tab: 'metrics', section: 'performance' })
  assert.deepEqual(view.calls.map(([name]) => name), ['getObservabilityMetrics'])
  await view.click('刷新当前项')
  assert.deepEqual(view.calls.at(-1), ['getObservabilityMetrics', 7, 'days', 1])
  const alerts = await observationHarness(true, false, { tab: 'metrics', section: 'alerts' })
  await alerts.click('刷新当前项')
  assert.deepEqual(alerts.calls, [])
})

test('运维切换时间区间只重取当前子项所需资源', async () => {
  const view = await observationHarness(true, false, { tab: 'metrics', section: 'performance' })
  await view.click('近30天')
  assert.deepEqual(view.calls.at(-1), ['getObservabilityMetrics', 30, 'days', 1])
  await view.click('今日')
  // 「今日」由 range 决定口径，days 保留上次选择（切回「近7天」会显式重置）
  assert.deepEqual(view.calls.at(-1), ['getObservabilityMetrics', 30, 'today', 1])
  assert.match(await view.html(), /黄金信号（今日/)
  await view.click('近7天')
  assert.deepEqual(view.calls.at(-1), ['getObservabilityMetrics', 7, 'days', 1])
})

test('运维「我的上下文与记忆」「对话维度视图」子项复用个人模板且只取本人数据', async () => {
  const auth = { isAuthenticated: true, isGuest: false }
  const ctx = await observationHarness(true, false, { tab: 'metrics', section: 'my-context' }, auth)
  assert.deepEqual(ctx.calls.map(([name]) => name), ['getMyContextOverview'])
  const sessions = await observationHarness(true, false, { tab: 'traces', section: 'sessions' }, auth)
  assert.deepEqual(sessions.calls.map(([name]) => name), ['getMyContextSessions'])
  assert.match(await sessions.html(), /对话维度统一视图/)
  // 其他子项不渲染个人上下文/对话面板
  const perf = await observationHarness(true, false, { tab: 'metrics', section: 'performance' }, auth)
  assert.doesNotMatch(await perf.html(), /我的上下文窗口与记忆概览|对话维度统一视图/)
})

test('普通用户加载失败不显示技术错误原文', async () => {
  const view = await observationHarness(false, true)
  const html = await view.html()
  assert.match(html, /个人使用概览加载失败，请稍后刷新重试/)
  assert.doesNotMatch(html, /private-tool-agent-error/)
})

test('普通用户切换到近30天仍只调用个人统计接口', async () => {
  const view = await observationHarness()
  const button = findNode(view.nodes(), (node) => node.type === 'button' && node.children === '近30天')
  assert.ok(button)
  button.props.onClick()
  await new Promise((resolve) => setImmediate(resolve))
  assert.deepEqual(view.calls, [['getMyObservabilityMetrics', 7, 'days'], ['getMyObservabilityMetrics', 30, 'days']])
})

test('个人路由按角色分流且不放宽管理控制台权限', async () => {
  let guard, routes, auth
  const source = read('../router/index.js').replace(/^import .*$/gm, '').replace('export default router', '')
  new Function('createRouter', 'createWebHistory', 'useAuthStore', 'AdminConsoleLayout', 'localStorage', source)(
    (options) => { routes = options.routes; return { beforeEach: (fn) => { guard = fn } } },
    () => ({}), () => auth, {}, { getItem: () => null },
  )
  const personal = routes.find((route) => route.path === '/observability')
  const consoleRoute = routes.find((route) => route.path === '/admin')
  const technical = consoleRoute.children.find((route) => route.name === 'Observability')
  assert.equal(personal.name, 'MyObservability')
  assert.equal(personal.meta.requiresAuth, true)
  assert.equal(personal.meta.allowGuest, undefined)
  for (const role of ['user', 'admin', 'ops', 'guest']) {
    auth = { isAuthenticated: role !== 'guest', isGuest: role === 'guest', isOps: role === 'ops', isAdmin: role === 'admin', canOps: ['admin', 'ops'].includes(role) }
    let target
    await guard({ ...personal, fullPath: personal.path }, {}, (value) => { target = value })
    assert.equal(target?.name, role === 'guest' ? 'Login' : role === 'user' ? undefined : 'Observability')
    await guard({ ...technical, meta: { ...consoleRoute.meta, ...technical.meta }, fullPath: '/admin/observability' }, {}, (value) => { target = value })
    assert.equal(target?.name, role === 'guest' ? 'Login' : role === 'user' ? 'Chat' : undefined)
  }
})

test('登录页帮助入口共用不换行容器，样例在新标签打开', () => {
  const { descriptor, errors } = parse(read('../views/LoginView.vue'))
  assert.deepEqual(errors, [])
  const nav = descriptor.template.content.match(/<nav class="auth-help-links"[\s\S]*?<\/nav>/)?.[0]
  assert.ok(nav)
  assert.match(nav, /to="\/guide"/)
  assert.match(nav, /href="\/系统样例.html" target="_blank" rel="noopener"/)
  assert.equal((nav.match(/class="guest-icon"/g) || []).length, 2)
  assert.match(descriptor.styles[0].content, /\.auth-help-links\s*\{[^}]*display: flex;[^}]*flex-wrap: nowrap;/)
})

test('静态样例可用（本地有根副本时校验两份一致），网关导航和可观测性角色切换脚本可执行', () => {
  const html = read('../../public/系统样例.html')
  // 根目录 系统样例.html 仅本地保留、不入公开仓库；存在时才校验与 public 副本字节一致
  if (exists('../../../系统样例.html')) assert.equal(html, read('../../../系统样例.html'))
  assert.match(html, /均为模拟数据/)
  assert.match(html, /id="demo-obs-technical" hidden/)
  const nodes = new Map()
  function node(id) {
    if (!nodes.has(id)) {
      const classes = new Set()
      nodes.set(id, { querySelector: () => null, classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) } })
    }
    return nodes.get(id)
  }
  for (const [, id] of html.matchAll(/id="([^"]+)"/g)) node(id)
  const views = [...nodes].filter(([id]) => id.startsWith('view-')).map(([, value]) => value)
  const buttons = ['business', 'technical'].map((mode) => ({ dataset: { obsMode: mode }, setAttribute(name, value) { this[name] = value } }))
  const context = {
    document: {
      addEventListener() {},
      getElementById: (id) => nodes.get(id),
      querySelector: () => null,
      querySelectorAll: (selector) => selector === '.view' ? views : selector === '[data-obs-mode]' ? buttons : [],
    },
  }
  runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], context)
  for (const page of ['gateway', 'observability']) {
    assert.ok(html.includes(`data-view="${page}"`))
    assert.ok(html.includes(`onclick="switchView('${page}', this)"`))
    context.switchView(page, null)
    assert.equal(node(`view-${page}`).classList.contains('active'), true)
    assert.equal(views.filter((view) => view.classList.contains('active')).length, 1)
  }
  for (const mode of ['technical', 'business']) {
    context.setObservationMode(mode)
    assert.equal(node('demo-obs-business').hidden, mode !== 'business')
    assert.equal(node('demo-obs-technical').hidden, mode !== 'technical')
    assert.equal(buttons.find((button) => button.dataset.obsMode === mode)['aria-pressed'], 'true')
  }
})
