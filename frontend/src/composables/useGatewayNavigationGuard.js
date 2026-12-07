import { reactive, onMounted, onBeforeUnmount } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { resolveNav } from '../utils/gatewayNavigation.js'

/**
 * 模型网关专用导航守卫。
 *
 * 与通用 useUnsavedLeaveGuard 的差异（计划第五节）：
 *  - 同路由 query 更新（onBeforeRouteUpdate）也在提交前拦截，不只是离页；
 *  - 同模块子项切换保留配置/弹窗草稿，不弹确认；跨模块或离开网关才弹；
 *  - 保存失败或保存后仍 dirty 一律留页，弹窗展示具体失败来源，可重试/丢弃/留下；
 *  - “不保留”调用各源 discard 按真实基线还原，不依赖 KeepAlive 卸载；
 *  - 一次性明文（secret）离开前需“已保存并离开 / 留下”，获准离开立即清值；
 *  - 未提交处置备注（note）切模块保留，仅在退出整个网关前提供“丢弃 / 留下”，
 *    绝不随“保存配置”自动处置事件；
 *  - 写操作中（writing 锁）禁止导航；单一待决流程，重复导航直接取消本次请求。
 *
 * 核心逻辑 createGatewayGuardCore 不依赖 Vue/Router，可独立单测；
 * useGatewayNavigationGuard 仅做路由钩子、beforeunload 与响应式接线。
 */

const KIND_ORDER = ['config', 'secret', 'modal', 'note']

/**
 * @param {Object} state 响应式状态容器（测试可传普通对象）：
 *   { prompt: null|{kind,intent,sources,error}, saving:boolean, writing:boolean }
 */
export function createGatewayGuardCore(state) {
  const sources = new Map()
  let resolvePending = null

  function register(src) {
    if (!src || !src.id) return
    sources.set(src.id, {
      id: src.id,
      scope: src.scope || '',
      kind: src.kind || 'config',
      label: src.label || src.id,
      isDirty: typeof src.isDirty === 'function' ? src.isDirty : () => false,
      save: typeof src.save === 'function' ? src.save : null,
      discard: typeof src.discard === 'function' ? src.discard : null,
    })
  }

  function unregister(id) {
    sources.delete(id)
  }

  function dirtySources(scope) {
    const list = []
    for (const src of sources.values()) {
      if (scope !== undefined && src.scope !== scope) continue
      let dirty = false
      try { dirty = !!src.isDirty() } catch { dirty = false }
      if (dirty) list.push(src)
    }
    return list
  }

  /** 导航拦截源：config/secret/modal 离开所属模块即拦截；note 仅在退出网关时拦截 */
  function blockingForNavigate(toScope) {
    return dirtySources().filter((src) => {
      if (src.kind === 'note') return toScope === null
      return src.scope !== toScope
    })
  }

  function topKind(list) {
    for (const kind of KIND_ORDER) {
      if (list.some((s) => s.kind === kind)) return kind
    }
    return null
  }

  function openPrompt(kind, intent, list) {
    state.prompt = {
      kind,
      intent,
      sources: list.map((s) => ({ id: s.id, label: s.label, scope: s.scope, kind: s.kind })),
      error: '',
    }
    return new Promise((resolve) => { resolvePending = resolve })
  }

  /** 用户选择：save/discard/stay（config）、saved-leave/stay（secret）、discard/stay（modal/note） */
  function choose(choice) {
    const r = resolvePending
    resolvePending = null
    if (r) r(choice)
  }

  function setWriting(v) {
    state.writing = !!v
  }

  /** beforeunload 判定：任何脏源或在途写操作都触发原生提示 */
  function hasBlocking() {
    return state.writing || dirtySources().length > 0
  }

  async function runSave(list) {
    state.saving = true
    state.writing = true
    const failed = []
    try {
      for (const src of list) {
        if (typeof src.save !== 'function') { failed.push(src.label); continue }
        try {
          await src.save()
          // 保存后仍 dirty 视为未成功推进基线
          if (src.isDirty()) failed.push(src.label)
        } catch {
          failed.push(src.label)
        }
      }
    } finally {
      state.saving = false
      state.writing = false
    }
    return failed
  }

  function runDiscard(list) {
    for (const src of list) {
      if (typeof src.discard === 'function') {
        try { src.discard() } catch { /* 还原失败不阻断导航决策 */ }
      }
    }
  }

  /**
   * 导航请求。toScope=目标模块 key；null=离开网关。
   * 返回 true 放行 / false 留下。写操作中或已有待决弹窗时直接取消本次请求。
   */
  async function requestNavigate(toScope) {
    if (state.writing || resolvePending) return false
    for (;;) {
      const blocking = blockingForNavigate(toScope)
      if (!blocking.length) return true
      const kind = topKind(blocking)
      const kindSources = blocking.filter((s) => s.kind === kind)
      let saveError = ''
      for (;;) {
        const pendingChoice = openPrompt(kind, 'navigate', blocking)
        // 上一轮保存失败的具体来源随新弹窗一并展示（须在 await 前同步回填）
        if (saveError && state.prompt) state.prompt.error = saveError
        const choice = await pendingChoice
        if (choice === 'stay') { state.prompt = null; return false }
        if (choice === 'save' && kind === 'config') {
          const failed = await runSave(kindSources)
          if (failed.length) {
            // 保存失败/仍 dirty：留页，弹窗展示具体来源，等待重试或丢弃
            saveError = `以下来源保存失败或仍有未保存改动：${failed.join('、')}`
            continue
          }
          break
        }
        if (choice === 'saved-leave' && kind === 'secret') { runDiscard(kindSources); break }
        if (choice === 'discard') { runDiscard(kindSources); break }
        // 未知选择按留下处理
        state.prompt = null
        return false
      }
      state.prompt = null
      // 继续检查剩余类别（如配置处理完后仍有未提交备注）
    }
  }

  /**
   * 刷新请求。scope=当前模块；仅该模块的 dirty 配置需要“保存后刷新/丢弃并刷新/取消”，
   * 纯事件/只读资源刷新（无 dirty 配置）直接放行，不动草稿。
   */
  async function requestRefresh(scope) {
    if (state.writing || resolvePending) return false
    const blocking = dirtySources(scope).filter((s) => s.kind === 'config')
    if (!blocking.length) return true
    let saveError = ''
    for (;;) {
      const pendingChoice = openPrompt('config', 'refresh', blocking)
      if (saveError && state.prompt) state.prompt.error = saveError
      const choice = await pendingChoice
      if (choice === 'stay' || choice === 'cancel') { state.prompt = null; return false }
      if (choice === 'save') {
        const failed = await runSave(blocking)
        if (failed.length) {
          saveError = `以下来源保存失败或仍有未保存改动：${failed.join('、')}`
          continue
        }
        state.prompt = null
        return true
      }
      if (choice === 'discard') { runDiscard(blocking); state.prompt = null; return true }
      state.prompt = null
      return false
    }
  }

  /** 组件卸载/切换身份时取消待决弹窗，避免孤儿 promise */
  function dispose() {
    choose('stay')
    state.prompt = null
    sources.clear()
  }

  return {
    register, unregister, dirtySources, choose, setWriting,
    hasBlocking, requestNavigate, requestRefresh, dispose,
  }
}

/**
 * Vue 接线：在 GatewayView setup 中调用。
 * @param {Object} [opts]
 * @param {Function} [opts.isActive=()=>true] 是否处于网关上下文
 */
export function useGatewayNavigationGuard(opts = {}) {
  const active = typeof opts.isActive === 'function' ? opts.isActive : () => true
  const state = reactive({ prompt: null, saving: false, writing: false })
  const core = createGatewayGuardCore(state)

  // 同路由深链/前进后退/模块子项点击：提交前拦截
  onBeforeRouteUpdate((to) => {
    if (!active()) return true
    return core.requestNavigate(resolveNav(to.query).tab)
  })
  // 离开网关：note 也在此拦截
  onBeforeRouteLeave(() => {
    if (!active()) return true
    return core.requestNavigate(null)
  })

  function onBeforeUnload(e) {
    if (active() && core.hasBlocking()) {
      e.preventDefault()
      e.returnValue = ''
    }
  }
  onMounted(() => window.addEventListener('beforeunload', onBeforeUnload))
  onBeforeUnmount(() => {
    window.removeEventListener('beforeunload', onBeforeUnload)
    core.dispose()
  })

  return {
    state,
    register: core.register,
    unregister: core.unregister,
    dirtySources: core.dirtySources,
    choose: core.choose,
    setWriting: core.setWriting,
    confirmRefresh: core.requestRefresh,
    confirmNavigate: core.requestNavigate,
  }
}