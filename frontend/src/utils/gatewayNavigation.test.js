import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  GW_MODULES,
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
} from './gatewayNavigation.js'

test('菜单完整：8 模块 27 子项，键唯一，默认项存在于所属模块', () => {
  const moduleKeys = GW_MODULES.map((m) => m.key)
  assert.deepEqual(moduleKeys, ['dashboard', 'upstreams', 'rules', 'routes', 'keys', 'tokens', 'logs', 'security'])
  assert.equal(new Set(moduleKeys).size, moduleKeys.length)
  let total = 0
  for (const mod of GW_MODULES) {
    assert.ok(mod.label)
    const keys = mod.sections.map((s) => s.key)
    assert.equal(new Set(keys).size, keys.length, `${mod.key} 子项键重复`)
    assert.ok(keys.includes(DEFAULT_SECTIONS[mod.key]), `${mod.key} 缺少默认子项`)
    for (const sec of mod.sections) {
      assert.ok(sec.label)
      assert.ok(Array.isArray(sec.needs))
      assert.equal(typeof sec.range, 'boolean')
      assert.equal(defaultSection(mod.key), DEFAULT_SECTIONS[mod.key])
      total += 1
    }
  }
  assert.equal(total, 27)
  assert.equal(DEFAULT_MODULE, 'dashboard')
  // 业务路由合并为单模块：角色绑定与默认模型同屏，旧 default-model 深链回退默认项
  assert.deepEqual(moduleOf('routes').sections.map((s) => s.key), ['bindings'])
  assert.deepEqual(resolveNav({ tab: 'routes', section: 'default-model' }), { tab: 'routes', section: 'bindings', event: '', exact: false })
  // 密钥·配额合并为单模块：密钥列表与内部密钥同屏，旧 internal 深链回退默认项
  assert.deepEqual(moduleOf('keys').sections.map((s) => s.key), ['list'])
  assert.deepEqual(resolveNav({ tab: 'keys', section: 'internal' }), { tab: 'keys', section: 'list', event: '', exact: false })
})

test('无参数进入默认仪表盘运行概览，且需要规范化地址', () => {
  assert.deepEqual(resolveNav({}), { tab: 'dashboard', section: 'overview', event: '', exact: false })
  assert.deepEqual(resolveNav(), { tab: 'dashboard', section: 'overview', event: '', exact: false })
  assert.deepEqual(resolveNav({ tab: 'dashboard' }), { tab: 'dashboard', section: 'overview', event: '', exact: false })
})

test('全部 27 个合法组合原样解析并标记 exact', () => {
  for (const mod of GW_MODULES) {
    for (const sec of mod.sections) {
      const nav = resolveNav({ tab: mod.key, section: sec.key })
      assert.deepEqual(nav, { tab: mod.key, section: sec.key, event: '', exact: true })
      assert.equal(sectionTitle(mod.key, sec.key), `${mod.label} / ${sec.label}`)
      assert.ok(sectionOf(mod.key, sec.key))
      assert.ok(moduleOf(mod.key))
    }
  }
})

test('非法模块回退仪表盘，非法子项回退所属模块默认项', () => {
  assert.deepEqual(resolveNav({ tab: 'hacker', section: 'overview' }), { tab: 'dashboard', section: 'overview', event: '', exact: false })
  assert.deepEqual(resolveNav({ tab: 'tokens', section: 'nope' }), { tab: 'tokens', section: 'overview', event: '', exact: false })
  // 子项属于别的模块时同样视为非法，不跨模块串内容
  assert.deepEqual(resolveNav({ tab: 'keys', section: 'llm' }), { tab: 'keys', section: 'list', event: '', exact: false })
  assert.deepEqual(resolveNav({ tab: 'security', section: 'query' }), { tab: 'security', section: 'events', event: '', exact: false })
  assert.equal(sectionOf('keys', 'llm'), null)
  assert.equal(moduleOf('nope'), null)
  assert.equal(sectionTitle('nope', 'overview'), '')
})

test('数组/null/对象等非预期参数值按非法处理', () => {
  assert.deepEqual(resolveNav({ tab: ['tokens'], section: 'models' }), { tab: 'dashboard', section: 'overview', event: '', exact: false })
  assert.deepEqual(resolveNav({ tab: 'tokens', section: ['models'] }), { tab: 'tokens', section: 'overview', event: '', exact: false })
  assert.deepEqual(resolveNav({ tab: null, section: null }), { tab: 'dashboard', section: 'overview', event: '', exact: false })
  assert.deepEqual(resolveNav({ tab: 'security', event: ['e1'] }), { tab: 'security', section: 'events', event: '', exact: false })
  assert.deepEqual(resolveNav(null), { tab: 'dashboard', section: 'overview', event: '', exact: false })
})

test('旧 event 深链仅在 security 生效并强制 events，优先于冲突 section', () => {
  assert.deepEqual(resolveNav({ tab: 'security', event: 'e1' }), { tab: 'security', section: 'events', event: 'e1', exact: false })
  assert.deepEqual(resolveNav({ tab: 'security', section: 'events', event: 'e1' }), { tab: 'security', section: 'events', event: 'e1', exact: true })
  // 冲突 section 被 event 覆盖，且需规范化
  assert.deepEqual(resolveNav({ tab: 'security', section: 'mode', event: 'e1' }), { tab: 'security', section: 'events', event: 'e1', exact: false })
  // 非 security 模块忽略 event
  assert.deepEqual(resolveNav({ tab: 'tokens', section: 'models', event: 'e1' }), { tab: 'tokens', section: 'models', event: '', exact: true })
  assert.deepEqual(resolveNav({ tab: 'dashboard', event: 'e1' }), { tab: 'dashboard', section: 'overview', event: '', exact: false })
  assert.deepEqual(navQuery('security', 'events'), { tab: 'security', section: 'events' })
})

test('资源需求映射：仪表盘按子项取数，其余面板自加载', () => {
  for (const mod of GW_MODULES) {
    for (const sec of mod.sections) {
      assert.deepEqual(sectionNeeds(mod.key, sec.key), sec.needs)
    }
  }
  assert.deepEqual(sectionNeeds('dashboard', 'overview'), ['overview', 'stats'])
  assert.deepEqual(sectionNeeds('dashboard', 'trend'), ['stats'])
  assert.deepEqual(sectionNeeds('dashboard', 'traffic'), ['stats'])
  assert.deepEqual(sectionNeeds('dashboard', 'attribution'), ['stats'])
  assert.deepEqual(sectionNeeds('dashboard', 'risks'), ['stats', 'overview'])
  // 七个面板均自加载，父视图不代取数
  for (const tab of ['upstreams', 'rules', 'routes', 'keys', 'tokens', 'logs', 'security']) {
    for (const sec of moduleOf(tab).sections) {
      assert.deepEqual(sectionNeeds(tab, sec.key), [], `${tab}/${sec.key} 应自加载`)
    }
  }
  assert.deepEqual(sectionNeeds('nope', 'overview'), [])
})

test('统计窗口只在真实支持区间的子项适用', () => {
  for (const sec of moduleOf('dashboard').sections) {
    assert.equal(rangeApplicable('dashboard', sec.key), true, `dashboard/${sec.key} 应适用窗口`)
  }
  for (const key of ['overview', 'trend', 'keys', 'models', 'channels', 'roles', 'baseline']) {
    assert.equal(rangeApplicable('tokens', key), true, `tokens/${key} 应适用窗口`)
  }
  // context 的 latest/history 用自身日期/会话口径
  assert.equal(rangeApplicable('tokens', 'context'), false)
  for (const tab of ['upstreams', 'rules', 'routes', 'keys', 'logs', 'security']) {
    for (const sec of moduleOf(tab).sections) {
      assert.equal(rangeApplicable(tab, sec.key), false, `${tab}/${sec.key} 不应适用窗口`)
    }
  }
  assert.equal(rangeApplicable('nope', 'overview'), false)
})
