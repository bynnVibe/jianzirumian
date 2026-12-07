/**
 * Agent 可观测性三分区导航契约（区域1 模块 / 区域2 子项 / 区域3 单项详情）。
 *
 * - URL `?tab=<模块>&section=<子项>` 是当前选择的权威，菜单与详情都由它推导；
 * - needs 声明该子项需要父视图加载的资源键（空数组=子组件自加载，父视图不取数）；
 * - range 声明该子项是否适用全局「今日/近7天/近30天」，不适用者用自己的局部口径；
 * - 旧深链 `?tab=metrics&focus=alerts` 在没有合法 section 时落到告警子项。
 */
export const OBS_MODULES = [
  {
    key: 'dashboard',
    label: 'DashBoard',
    sections: [
      { key: 'cards', label: '指标概览', needs: ['metrics', 'monitor'], range: true },
      { key: 'trend', label: '对话趋势', needs: [], range: false },
      { key: 'business', label: '业务概况', needs: ['monitor'], range: true },
      { key: 'quality-security', label: '质量与安全概况', needs: ['monitor'], range: true },
      { key: 'resources', label: '模型调用资源', needs: ['metrics'], range: true },
    ],
  },
  {
    key: 'logs',
    label: '日志记录',
    sections: [
      { key: 'query', label: '日志查询', needs: [], range: false },
    ],
  },
  {
    key: 'metrics',
    label: '指标监控',
    sections: [
      { key: 'alerts', label: '实时告警分析', needs: [], range: false },
      { key: 'performance', label: '性能指标', needs: ['metrics'], range: true },
      { key: 'quality', label: '质量指标', needs: ['monitor', 'sediment'], range: true },
      { key: 'security', label: '安全指标', needs: ['monitor', 'reviews'], range: true },
      { key: 'business', label: '业务指标', needs: ['monitor'], range: false },
      { key: 'governance', label: '记忆与上下文治理', needs: ['monitor'], range: true },
      { key: 'cache', label: '语义缓存', needs: [], range: false },
      { key: 'my-context', label: '我的上下文与记忆', needs: ['myContext'], range: true },
    ],
  },
  {
    key: 'traces',
    label: '链路追踪',
    sections: [
      { key: 'chat', label: '请求追踪', needs: ['traces'], range: false },
      { key: 'routing', label: '工具路由分析', needs: ['routing'], range: true },
      { key: 'tools', label: '工具调用链', needs: ['chains'], range: true },
      { key: 'sessions', label: '对话维度视图', needs: ['mySessions'], range: true },
    ],
  },
]

export const DEFAULT_MODULE = 'dashboard'
export const DEFAULT_SECTIONS = { dashboard: 'cards', logs: 'query', metrics: 'alerts', traces: 'chat' }

export function moduleOf(tab) {
  return OBS_MODULES.find((m) => m.key === tab) || null
}

export function sectionOf(tab, section) {
  return moduleOf(tab)?.sections.find((s) => s.key === section) || null
}

export function defaultSection(tab) {
  return DEFAULT_SECTIONS[tab] || DEFAULT_SECTIONS[DEFAULT_MODULE]
}

/**
 * 解析 URL 查询为合法导航；非法模块回退 DashBoard，非法子项回退所属模块默认项。
 * exact=false 表示调用方应使用 replace 规范化地址（不产生多余历史记录）。
 */
export function resolveNav(query = {}) {
  const tab = moduleOf(query.tab) ? query.tab : DEFAULT_MODULE
  let section = query.section
  if (!sectionOf(tab, section)) {
    section = tab === 'metrics' && query.focus === 'alerts' ? 'alerts' : defaultSection(tab)
  }
  return { tab, section, exact: query.tab === tab && query.section === section }
}

/** 规范化后的查询参数（丢弃 focus 等一次性定位参数） */
export function navQuery(tab, section) {
  return { tab, section }
}

/** 该子项需要父视图加载的资源键；未知组合返回空数组（不发请求） */
export function sectionNeeds(tab, section) {
  return sectionOf(tab, section)?.needs || []
}

/** 该子项是否适用全局时间范围切换 */
export function rangeApplicable(tab, section) {
  return sectionOf(tab, section)?.range === true
}

/** 区域3 标题：模块 / 子项 */
export function sectionTitle(tab, section) {
  const mod = moduleOf(tab)
  const sec = sectionOf(tab, section)
  if (!mod || !sec) return ''
  return `${mod.label} / ${sec.label}`
}