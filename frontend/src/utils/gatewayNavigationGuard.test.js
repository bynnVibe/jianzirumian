import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createGatewayGuardCore } from '../composables/useGatewayNavigationGuard.js'

function makeState() {
  return { prompt: null, saving: false, writing: false }
}

function makeSource(over = {}) {
  const src = {
    id: over.id || 'src',
    scope: over.scope || 'routes',
    kind: over.kind || 'config',
    label: over.label || over.id || 'src',
    dirty: over.dirty !== false,
    saved: 0,
    discarded: 0,
    saveImpl: over.saveImpl || null,
  }
  src.isDirty = () => src.dirty
  src.save = async () => {
    src.saved += 1
    if (src.saveImpl) return src.saveImpl(src)
    src.dirty = false
  }
  src.discard = () => { src.discarded += 1; src.dirty = false }
  return src
}

const flush = () => new Promise((r) => setTimeout(r, 0))

test('同模块子项切换不弹确认，配置草稿保留', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const src = makeSource({ scope: 'security' })
  core.register(src)
  const ok = await core.requestNavigate('security')
  assert.equal(ok, true)
  assert.equal(state.prompt, null)
  assert.equal(src.dirty, true)
  assert.equal(src.discarded, 0)
})

test('跨模块拦截配置：保存成功后放行并推进基线', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const src = makeSource({ scope: 'routes', label: '角色绑定' })
  core.register(src)
  const p = core.requestNavigate('keys')
  assert.equal(state.prompt.kind, 'config')
  assert.equal(state.prompt.intent, 'navigate')
  assert.deepEqual(state.prompt.sources.map((s) => s.id), ['src'])
  core.choose('save')
  assert.equal(await p, true)
  assert.equal(src.saved, 1)
  assert.equal(src.dirty, false)
  assert.equal(state.prompt, null)
})

test('保存失败留页：弹窗展示具体来源，可重试或丢弃', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const src = makeSource({
    scope: 'security', label: '安全配置',
    saveImpl: (s) => { if (s.saved < 2) throw new Error('boom'); s.dirty = false },
  })
  core.register(src)
  const p = core.requestNavigate('logs')
  core.choose('save')
  await flush()
  // 首次失败：仍未放行，弹窗保留并标注来源
  assert.ok(state.prompt)
  assert.match(state.prompt.error, /安全配置/)
  assert.equal(src.dirty, true)
  // 重试成功
  core.choose('save')
  assert.equal(await p, true)
  assert.equal(src.saved, 2)
})

test('保存后仍 dirty 视为失败留页；discard 按基线真正还原', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const src = makeSource({ scope: 'routes', saveImpl: () => { /* 不推进基线 */ } })
  core.register(src)
  const p = core.requestNavigate('keys')
  core.choose('save')
  await flush()
  assert.ok(state.prompt)
  assert.match(state.prompt.error, /src/)
  core.choose('discard')
  assert.equal(await p, true)
  assert.equal(src.discarded, 1)
  assert.equal(src.dirty, false)
})

test('部分保存成功：成功行推进基线，失败行保持 dirty 并提示', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const okSrc = makeSource({ id: 'ok', scope: 'routes', label: '成功源' })
  const badSrc = makeSource({ id: 'bad', scope: 'routes', label: '失败源', saveImpl: () => { throw new Error('x') } })
  core.register(okSrc)
  core.register(badSrc)
  const p = core.requestNavigate('keys')
  core.choose('save')
  await flush()
  assert.equal(okSrc.dirty, false)
  assert.equal(badSrc.dirty, true)
  assert.ok(state.prompt)
  assert.match(state.prompt.error, /失败源/)
  assert.doesNotMatch(state.prompt.error, /成功源/)
  core.choose('stay')
  assert.equal(await p, false)
})

test('留在本页：不保存不还原，草稿原样保留', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const src = makeSource({ scope: 'routes' })
  core.register(src)
  const p = core.requestNavigate('keys')
  core.choose('stay')
  assert.equal(await p, false)
  assert.equal(src.dirty, true)
  assert.equal(src.saved, 0)
  assert.equal(src.discarded, 0)
})

test('处置备注：切模块保留，仅退出网关前拦截，且不随保存配置自动处置', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const note = makeSource({ id: 'note', scope: 'security', kind: 'note', label: '处置备注' })
  core.register(note)
  // 切模块：备注不拦截（此时无其他脏源）
  assert.equal(await core.requestNavigate('logs'), true)
  assert.equal(note.dirty, true)
  // 退出网关：先处理配置，再处理备注（两步独立弹窗）
  const cfg = makeSource({ id: 'cfg', scope: 'security', label: '安全配置' })
  core.register(cfg)
  const p = core.requestNavigate(null)
  assert.equal(state.prompt.kind, 'config')
  core.choose('save')
  await flush()
  assert.equal(cfg.dirty, false)
  assert.equal(note.dirty, true, '保存配置不得自动处置事件备注')
  assert.ok(state.prompt)
  assert.equal(state.prompt.kind, 'note')
  core.choose('discard')
  assert.equal(await p, true)
  assert.equal(note.discarded, 1)
})

test('一次性明文：离开模块需“已保存并离开”，获准离开立即清值', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const secret = makeSource({ id: 'plain', scope: 'keys', kind: 'secret', label: '新密钥明文' })
  core.register(secret)
  // 同模块切换不拦截（面板自身在停用时清值）
  assert.equal(await core.requestNavigate('keys'), true)
  const p = core.requestNavigate('tokens')
  assert.equal(state.prompt.kind, 'secret')
  core.choose('stay')
  assert.equal(await p, false)
  assert.equal(secret.dirty, true)
  const p2 = core.requestNavigate('tokens')
  core.choose('saved-leave')
  assert.equal(await p2, true)
  assert.equal(secret.discarded, 1)
  assert.equal(secret.dirty, false)
})

test('编辑弹窗草稿：跨模块/离页提供丢弃或留下，不自动执行写操作', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const modal = makeSource({ id: 'edit', scope: 'upstreams', kind: 'modal', label: '上游编辑' })
  core.register(modal)
  const p = core.requestNavigate('rules')
  assert.equal(state.prompt.kind, 'modal')
  core.choose('discard')
  assert.equal(await p, true)
  assert.equal(modal.saved, 0, '导航不得自动创建/保存')
  assert.equal(modal.discarded, 1)
})

test('单一待决：重复导航取消本次请求，不复用确认放行其他目标', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  core.register(makeSource({ scope: 'routes' }))
  const first = core.requestNavigate('keys')
  assert.ok(state.prompt)
  const second = core.requestNavigate('logs')
  assert.equal(await second, false, '待决期间重复导航直接取消')
  assert.ok(state.prompt, '首个弹窗仍在等待')
  core.choose('stay')
  assert.equal(await first, false)
  // 首个取消后，新目标需重新确认，不能复用之前的选择
  const third = core.requestNavigate('logs')
  assert.ok(state.prompt)
  core.choose('discard')
  assert.equal(await third, true)
})

test('写操作锁：在途写禁止导航与刷新', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  core.setWriting(true)
  assert.equal(await core.requestNavigate('keys'), false)
  assert.equal(await core.requestRefresh('routes'), false)
  assert.equal(core.hasBlocking(), true)
  core.setWriting(false)
  assert.equal(await core.requestNavigate('keys'), true)
})

test('刷新 dirty 配置：保存后刷新 / 丢弃并刷新 / 取消', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const src = makeSource({ scope: 'security' })
  core.register(src)
  // 取消
  const p1 = core.requestRefresh('security')
  assert.equal(state.prompt.intent, 'refresh')
  core.choose('stay')
  assert.equal(await p1, false)
  assert.equal(src.dirty, true)
  // 丢弃并刷新
  const p2 = core.requestRefresh('security')
  core.choose('discard')
  assert.equal(await p2, true)
  assert.equal(src.discarded, 1)
  // 保存后刷新
  src.dirty = true
  const p3 = core.requestRefresh('security')
  core.choose('save')
  assert.equal(await p3, true)
  assert.equal(src.saved, 1)
})

test('只读刷新不动配置：无 dirty 配置直接放行，其他模块草稿不受影响', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  const src = makeSource({ scope: 'routes' })
  core.register(src)
  assert.equal(await core.requestRefresh('security'), true)
  assert.equal(state.prompt, null)
  assert.equal(src.dirty, true)
})

test('beforeunload 判定覆盖脏源与在途写；注销后不再拦截', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  assert.equal(core.hasBlocking(), false)
  const src = makeSource({ scope: 'keys', kind: 'secret' })
  core.register(src)
  assert.equal(core.hasBlocking(), true)
  core.unregister('src')
  assert.equal(core.hasBlocking(), false)
  assert.equal(await core.requestNavigate(null), true)
})

test('多类别优先级：config 先于 secret/modal/note 依次处理', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  core.register(makeSource({ id: 'n', scope: 'security', kind: 'note' }))
  core.register(makeSource({ id: 'm', scope: 'security', kind: 'modal' }))
  core.register(makeSource({ id: 's', scope: 'security', kind: 'secret' }))
  core.register(makeSource({ id: 'c', scope: 'security', kind: 'config' }))
  const p = core.requestNavigate(null)
  assert.equal(state.prompt.kind, 'config')
  core.choose('discard')
  await flush()
  assert.equal(state.prompt.kind, 'secret')
  core.choose('saved-leave')
  await flush()
  assert.equal(state.prompt.kind, 'modal')
  core.choose('discard')
  await flush()
  assert.equal(state.prompt.kind, 'note')
  core.choose('discard')
  assert.equal(await p, true)
})

test('dispose 取消待决弹窗并清空登记源', async () => {
  const state = makeState()
  const core = createGatewayGuardCore(state)
  core.register(makeSource({ scope: 'routes' }))
  const p = core.requestNavigate('keys')
  core.dispose()
  assert.equal(await p, false)
  assert.equal(state.prompt, null)
  assert.equal(core.hasBlocking(), false)
})