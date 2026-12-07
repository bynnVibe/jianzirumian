/**
 * 模型网关三分区导航契约（区域1 模块 / 区域2 子项 / 区域3 单项详情）。
 *
 * - URL `?tab=<模块>&section=<子项>` 是当前选择的权威，菜单与详情都由它推导；
 * - needs 声明该子项需要父视图（GatewayView）加载的资源键（空数组=子面板自加载）；
 * - range 声明该子项是否适用全局统计窗口（近 7/14/30 天）；仪表盘由父视图持有窗口，
 *   Token 分析由面板自持窗口，context 的 latest/history 用自身日期/会话口径故不适用；
 * - 旧深链 `?tab=security&event=<id>` 强制进入 security/events，优先于冲突 section；
 *   非 security 模块的 event 一律忽略（由调用方在规范化时移除）。
 */
export const GW_MODULES = [
  {
    key: 'dashboard',
    label: '仪表盘',
    sections: [
      { key: 'overview', label: '运行概览', needs: ['overview', 'stats'], range: true },
      { key: 'trend', label: '调用趋势', needs: ['stats'], range: true },
      { key: 'traffic', label: '规则与密钥用量', needs: ['stats'], range: true },
      { key: 'attribution', label: '调用归属', needs: ['stats'], range: true },
      { key: 'risks', label: '风险概况', needs: ['stats', 'overview'], range: true },
    ],
  },
  {
    key: 'upstreams',
    label: '上游管理',
    sections: [
      { key: 'llm', label: 'LLM 语言模型', needs: [], range: false },
      { key: 'ocr', label: 'OCR 识别模型', needs: [], range: false },
      { key: 'embedding', label: 'Embedding 向量模型', needs: [], range: false },
      { key: 'rerank', label: 'Rerank 重排模型', needs: [], range: false },
    ],
  },
  {
    key: 'rules',
    label: '路由规则',
    sections: [
      { key: 'list', label: '规则列表', needs: [], range: false },
    ],
  },
  {
    key: 'routes',
    label: '业务路由',
    sections: [
      { key: 'bindings', label: '角色绑定', needs: [], range: false },
      { key: 'default-model', label: '网关默认模型', needs: [], range: false },
    ],
  },
  {
    key: 'keys',
    label: '密钥 · 配额',
    sections: [
      { key: 'list', label: '密钥与配额', needs: [], range: false },
      { key: 'internal', label: '系统内部密钥', needs: [], range: false },
    ],
  },
  {
    key: 'tokens',
    label: 'Token 分析',
    sections: [
      { key: 'overview', label: '用量概览', needs: [], range: true },
      { key: 'trend', label: '每日消耗', needs: [], range: true },
      { key: 'keys', label: '密钥用量与配额', needs: [], range: true },
      { key: 'models', label: '模型用量', needs: [], range: true },
      { key: 'channels', label: '渠道用量', needs: [], range: true },
      { key: 'roles', label: '业务路由用量', needs: [], range: true },
      { key: 'baseline', label: '历史基线', needs: [], range: true },
      { key: 'context', label: 'Agent 上下文构成', needs: [], range: false },
    ],
  },
  {
    key: 'logs',
    label: '日志 · 审计',
    sections: [
      { key: 'query', label: '日志查询', needs: [], range: false },
    ],
  },
  {
    key: 'security',
    label: '安全审计中心',
    sections: [
      { key: 'events', label: '风险事件', needs: [], range: false },
      { key: 'mode', label: '审计模式', needs: [], range: false },
      { key: 'detection', label: '检测与网关行为', needs: [], range: false },
      { key: 'rules', label: '内置规则', needs: [], range: false },
      { key: 'lists', label: '黑白名单', needs: [], range: false },
      { key: 'scan', label: '扫描试跑', needs: [], range: false },
    ],
  },
]

export const DEFAULT_MODULE = 'dashboard'
export const DEFAULT_SECTIONS = {
  dashboard: 'overview',
  upstreams: 'llm',
  rules: 'list',
  routes: 'bindings',
  keys: 'list',
  tokens: 'overview',
  logs: 'query',
  security: 'events',
}

export function moduleOf(tab) {
  return GW_MODULES.find((m) => m.key === tab) || null
}

export function sectionOf(tab, section) {
  return moduleOf(tab)?.sections.find((s) => s.key === section) || null
}

export function defaultSection(tab) {
  return DEFAULT_SECTIONS[tab] || DEFAULT_SECTIONS[DEFAULT_MODULE]
}

/** 仅接受非空字符串作为合法参数值；数组/null/对象等非预期值按非法处理 */
function str(v) {
  return typeof v === 'string' && v ? v : ''
}

/**
 * 解析 URL 查询为合法导航；非法模块回退仪表盘，非法子项回退所属模块默认项。
 * 旧 event 深链仅在 tab=security 时生效并强制落到 events（优先于冲突 section）。
 * exact=false 表示调用方应使用 replace 规范化地址（不产生多余历史记录）。
 * 返回的 event 为空串表示本次导航不携带事件定位。
 */
export function resolveNav(query = {}) {
  const q = query || {}
  const rawTab = str(q.tab)
  const tab = moduleOf(rawTab) ? rawTab : DEFAULT_MODULE
  const event = tab === 'security' ? str(q.event) : ''
  let section = str(q.section)
  if (event) {
    // 有效 event 强制进入风险事件子项，优先于冲突/非法 section
    section = 'events'
  } else if (!sectionOf(tab, section)) {
    section = defaultSection(tab)
  }
  return { tab, section, event, exact: rawTab === tab && str(q.section) === section }
}

/** 规范化后的查询参数（event 由调用方按 security/events 决定是否保留） */
export function navQuery(tab, section) {
  return { tab, section }
}

/** 该子项需要父视图加载的资源键；未知组合返回空数组（不发请求） */
export function sectionNeeds(tab, section) {
  return sectionOf(tab, section)?.needs || []
}

/** 该子项是否适用全局统计窗口（近 7/14/30 天） */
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
