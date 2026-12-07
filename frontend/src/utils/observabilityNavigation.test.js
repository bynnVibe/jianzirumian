import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  OBS_MODULES,
  DEFAULT_MODULE,
  DEFAULT_SECTIONS,
  moduleOf,
  sectionOf,
  defaultSection,
  resolveNav,
  navQuery,
  sectionNeeds,
  rangeApplicable,
  sectionTitle,
} from './observabilityNavigation.js'

test('菜单完整：模块/子项键唯一，默认项存在于所属模块', () => {
  const moduleKeys = OBS_MODULES.map((m) => m.key)
  assert.deepEqual(moduleKeys, ['dashboard', 'logs', 'metrics', 'traces'])
  assert.equal(new Set(moduleKeys).size, moduleKeys.length)
  for (const mod of OBS_MODULES) {
    assert.ok(mod.label)
    const keys = mod.sections.map((s) => s.key)
    assert.equal(new Set(keys).size, keys.length, `${mod.key} 子项键重复`)
    assert.ok(keys.includes(DEFAULT_SECTIONS[mod.key]), `${mod.key} 缺少默认子项`)
    for (const sec of mod.sections) {
      assert.ok(sec.label)
      assert.ok(Array.isArray(sec.needs))
      assert.equal(typeof sec.range, 'boolean')
      assert.equal(defaultSection(mod.key), DEFAULT_SECTIONS[mod.key])
    }
  }
  assert.equal(DEFAULT_MODULE, 'dashboard')
})

test('无参数进入默认 DashBoard 指标概览，且需要规范化地址', () => {
  assert.deepEqual(resolveNav({}), { tab: 'dashboard', section: 'cards', exact: false })
  assert.deepEqual(resolveNav(), { tab: 'dashboard', section: 'cards', exact: false })
  assert.deepEqual(resolveNav({ tab: 'dashboard' }), { tab: 'dashboard', section: 'cards', exact: false })
})

test('全部合法组合原样解析并标记 exact', () => {
  for (const mod of OBS_MODULES) {
    for (const sec of mod.sections) {
      const nav = resolveNav({ tab: mod.key, section: sec.key })
      assert.deepEqual(nav, { tab: mod.key, section: sec.key, exact: true })
      assert.equal(sectionTitle(mod.key, sec.key), `${mod.label} / ${sec.label}`)
      assert.ok(sectionOf(mod.key, sec.key))
      assert.ok(moduleOf(mod.key))
    }
  }
})

test('非法模块回退 DashBoard，非法子项回退所属模块默认项', () => {
  assert.deepEqual(resolveNav({ tab: 'hacker', section: 'cards' }), { tab: 'dashboard', section: 'cards', exact: false })
  assert.deepEqual(resolveNav({ tab: 'metrics', section: 'nope' }), { tab: 'metrics', section: 'alerts', exact: false })
  // 子项属于别的模块时同样视为非法，不跨模块串内容
  assert.deepEqual(resolveNav({ tab: 'metrics', section: 'chat' }), { tab: 'metrics', section: 'alerts', exact: false })
  assert.deepEqual(resolveNav({ tab: 'traces', section: 'performance' }), { tab: 'traces', section: 'chat', exact: false })
  assert.deepEqual(resolveNav({ tab: 'logs', section: 'alerts' }), { tab: 'logs', section: 'query', exact: false })
  assert.equal(sectionOf('metrics', 'chat'), null)
  assert.equal(moduleOf('nope'), null)
  assert.equal(sectionTitle('nope', 'cards'), '')
})

test('旧深链 focus=alerts 仅在无合法 section 时生效', () => {
  assert.deepEqual(resolveNav({ tab: 'metrics', focus: 'alerts' }), { tab: 'metrics', section: 'alerts', exact: false })
  // 合法 section 优先，旧参数不再把用户拽回告警
  assert.deepEqual(resolveNav({ tab: 'metrics', section: 'performance', focus: 'alerts' }),
    { tab: 'metrics', section: 'performance', exact: true })
  // 非法 section + 旧参数：仍落到告警
  assert.deepEqual(resolveNav({ tab: 'metrics', section: 'bad', focus: 'alerts' }),
    { tab: 'metrics', section: 'alerts', exact: false })
  // 其他模块不受 focus 影响
  assert.deepEqual(resolveNav({ tab: 'dashboard', focus: 'alerts' }), { tab: 'dashboard', section: 'cards', exact: false })
  assert.deepEqual(navQuery('metrics', 'alerts'), { tab: 'metrics', section: 'alerts' })
})

test('资源需求映射覆盖每个子项，且只取该项真实所需', () => {
  for (const mod of OBS_MODULES) {
    for (const sec of mod.sections) {
      assert.deepEqual(sectionNeeds(mod.key, sec.key), sec.needs)
    }
  }
  assert.deepEqual(sectionNeeds('dashboard', 'cards'), ['metrics', 'monitor'])
  assert.deepEqual(sectionNeeds('dashboard', 'resources'), ['metrics'])
  assert.deepEqual(sectionNeeds('dashboard', 'business'), ['monitor'])
  assert.deepEqual(sectionNeeds('metrics', 'performance'), ['metrics'])
  assert.deepEqual(sectionNeeds('metrics', 'quality'), ['monitor', 'sediment'])
  assert.deepEqual(sectionNeeds('metrics', 'security'), ['monitor', 'reviews'])
  assert.deepEqual(sectionNeeds('metrics', 'governance'), ['monitor'])
  assert.deepEqual(sectionNeeds('metrics', 'my-context'), ['myContext'])
  assert.deepEqual(sectionNeeds('traces', 'chat'), ['traces'])
  // 直接进入工具路由分析也要显式取数（原实现漏加载）
  assert.deepEqual(sectionNeeds('traces', 'routing'), ['routing'])
  assert.deepEqual(sectionNeeds('traces', 'tools'), ['chains'])
  assert.deepEqual(sectionNeeds('traces', 'sessions'), ['mySessions'])
  // 自加载组件：父视图不取数
  for (const [tab, sec] of [['logs', 'query'], ['metrics', 'alerts'], ['metrics', 'cache'], ['dashboard', 'trend']]) {
    assert.deepEqual(sectionNeeds(tab, sec), [])
  }
  assert.deepEqual(sectionNeeds('nope', 'cards'), [])
})

test('时间范围只在真实支持区间的子项显示', () => {
  for (const [tab, sec] of [['metrics', 'alerts'], ['traces', 'chat'], ['logs', 'query'],
    ['metrics', 'cache'], ['dashboard', 'trend'], ['metrics', 'business']]) {
    assert.equal(rangeApplicable(tab, sec), false, `${tab}/${sec} 不应显示全局区间`)
  }
  for (const [tab, sec] of [['dashboard', 'cards'], ['metrics', 'performance'], ['metrics', 'quality'],
    ['metrics', 'security'], ['metrics', 'governance'], ['metrics', 'my-context'],
    ['traces', 'routing'], ['traces', 'tools'], ['traces', 'sessions']]) {
    assert.equal(rangeApplicable(tab, sec), true, `${tab}/${sec} 应显示全局区间`)
  }
  assert.equal(rangeApplicable('nope', 'cards'), false)
})