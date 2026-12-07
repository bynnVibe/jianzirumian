<template>
  <div class="gateway-view">
    <!-- 顶部标题栏（不随详情滚动） -->
    <header class="gw-header">
      <div class="header-inner">
        <div class="header-title">
          <span class="header-eyebrow">LLM Local Gateway · 模型网关</span>
          <h1>模型网关</h1>
          <p class="header-sub">
            对下游统一暴露 OpenAI 兼容协议（<code>/v1/chat/completions</code>），凭本地密钥鉴权，屏蔽真实上游 Key。
            内置密钥配额、优先级+权重负载均衡与故障切换、全量请求日志审计，以及风险检测安全审计中心。
          </p>
        </div>
        <div class="header-actions">
          <!-- scan 子项隐藏通用刷新，仅保留面板内显式扫描按钮 -->
          <button v-if="!(gwTab === 'security' && gwSection === 'scan')" class="btn btn-ghost" :disabled="dashLoading" @click="refreshCurrent">
            {{ dashLoading ? '加载中…' : '刷新当前项' }}
          </button>
        </div>
      </div>
      <!-- ============ 区域1：功能模块（单行可横滚） ============ -->
      <nav class="gw-tabs" aria-label="模型网关模块">
        <button
          v-for="m in GW_MODULES"
          :key="m.key"
          class="gw-tab"
          :class="{ active: gwTab === m.key }"
          :aria-current="gwTab === m.key ? 'page' : undefined"
          @click="selectModule(m.key)"
        >{{ m.label }}</button>
      </nav>
    </header>

    <div class="gw-workspace">
      <!-- ============ 区域2：当前模块的子项 ============ -->
      <nav class="gw-subnav" aria-label="模块子项">
        <button
          v-for="s in currentSections"
          :key="s.key"
          class="gw-subitem"
          :class="{ active: gwSection === s.key }"
          :aria-current="gwSection === s.key ? 'page' : undefined"
          @click="selectSection(s.key)"
        >{{ s.label }}</button>
      </nav>

      <!-- ============ 区域3：只呈现选中子项的详情 ============ -->
      <div class="gw-detail" ref="detailEl">
        <div class="detail-head">
          <span class="detail-crumb">{{ detailTitle }}</span>
          <div class="days-switch" v-if="showRange">
            <button
              v-for="d in [7, 14, 30]"
              :key="d"
              class="day-btn"
              :class="{ active: statDays === d }"
              :disabled="dashLoading"
              @click="changeDays(d)"
            >近{{ d }}天</button>
          </div>
        </div>
        <p v-if="errorMsg" class="inline-error">
          {{ errorMsg }}
          <button class="btn btn-ghost sm" :disabled="dashLoading" @click="refreshCurrent">重试</button>
        </p>

        <!-- ============ 仪表盘：父视图管理，五子项互斥呈现 ============ -->
        <template v-if="gwTab === 'dashboard'">
          <p v-if="dashLoading && !dashReady" class="mini-loading" role="status">正在加载{{ detailTitle }}…</p>

          <!-- 运行概览 -->
          <div v-if="gwSection === 'overview'" class="stat-grid">
            <div class="stat-card">
              <span class="stat-label">上游</span>
              <span class="stat-value">{{ overview.upstream_count || 0 }}</span>
              <span class="stat-sub">启用 {{ overview.upstream_enabled || 0 }} 个</span>
            </div>
            <div class="stat-card">
              <span class="stat-label">路由规则</span>
              <span class="stat-value">{{ overview.rule_count || 0 }}</span>
              <span class="stat-sub">启用 {{ overview.rule_enabled || 0 }} 条</span>
            </div>
            <div class="stat-card">
              <span class="stat-label">本地密钥</span>
              <span class="stat-value">{{ overview.key_count || 0 }}</span>
              <span class="stat-sub">启用 {{ overview.key_enabled || 0 }} 个</span>
            </div>
            <div class="stat-card">
              <span class="stat-label">近 {{ statDays }} 天调用</span>
              <span class="stat-value">{{ stats.overview?.total || 0 }}</span>
              <span class="stat-sub">
                成功 {{ stats.overview?.ok || 0 }} · 失败 {{ stats.overview?.errors || 0 }} · 阻断 {{ stats.overview?.blocked || 0 }}
              </span>
            </div>
            <div class="stat-card">
              <span class="stat-label">成功率</span>
              <span class="stat-value">{{ ((stats.overview?.success_rate || 0) * 100).toFixed(1) }}%</span>
              <span class="stat-sub">平均延迟 {{ stats.overview?.avg_latency_ms || 0 }} ms</span>
            </div>
            <div class="stat-card">
              <span class="stat-label">Token 消耗</span>
              <span class="stat-value">{{ formatNum(stats.overview?.tokens || 0) }}</span>
              <span class="stat-sub">命中风险 {{ stats.overview?.risky || 0 }} 次</span>
            </div>
            <div class="stat-card">
              <span class="stat-label">上游健康</span>
              <span class="stat-value health-mini">
                <i class="h-dot h-healthy" :title="`健康 ${overview.upstream_health?.healthy || 0}`"></i>
                <i class="h-dot h-degraded" :title="`降级 ${overview.upstream_health?.degraded || 0}`"></i>
                <i class="h-dot h-down" :title="`熔断 ${overview.upstream_health?.down || 0}`"></i>
              </span>
              <span class="stat-sub">
                健康 {{ overview.upstream_health?.healthy || 0 }} · 降级 {{ overview.upstream_health?.degraded || 0 }} · 熔断 {{ overview.upstream_health?.down || 0 }}
              </span>
            </div>
          </div>

          <!-- 调用趋势 -->
          <div v-else-if="gwSection === 'trend'" class="card">
            <div class="card-head"><h3 class="card-title">每日调用趋势（近 {{ statDays }} 天）</h3></div>
            <div v-if="stats.daily?.length" class="trend-chart">
              <div v-for="d in stats.daily" :key="d.day" class="trend-col">
                <div class="trend-bars">
                  <div class="bar bar-ok" :style="{ height: barH(d.ok) + 'px' }" :title="`成功 ${d.ok}`"></div>
                  <div class="bar bar-err" :style="{ height: barH(d.errors) + 'px' }" :title="`失败 ${d.errors}`"></div>
                  <div class="bar bar-blk" :style="{ height: barH(d.blocked) + 'px' }" :title="`阻断 ${d.blocked}`"></div>
                </div>
                <span class="trend-day">{{ d.day.slice(5) }}</span>
              </div>
            </div>
            <div v-else class="mini-empty">暂无调用数据</div>
          </div>

          <!-- 规则与密钥用量 -->
          <div v-else-if="gwSection === 'traffic'" class="dash-cols">
            <div class="card">
              <h3 class="card-title">规则调用分布</h3>
              <table v-if="stats.by_channel?.length" class="mini-table">
                <thead>
                  <tr><th>规则</th><th class="num">调用</th><th class="num">成功率</th><th class="num">Token</th><th class="num">均延迟</th></tr>
                </thead>
                <tbody>
                  <tr v-for="c in stats.by_channel" :key="c.name">
                    <td>{{ c.name }}</td>
                    <td class="num">{{ c.total }}</td>
                    <td class="num">{{ c.total ? Math.round((c.ok / c.total) * 100) : 0 }}%</td>
                    <td class="num">{{ formatNum(c.tokens) }}</td>
                    <td class="num">{{ Math.round(c.avg_latency) }}ms</td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="mini-empty">暂无数据</div>
            </div>
            <div class="card">
              <h3 class="card-title">Top 调用密钥</h3>
              <table v-if="stats.top_keys?.length" class="mini-table">
                <thead>
                  <tr><th>密钥</th><th class="num">调用</th><th class="num">Token</th><th class="num">风险</th></tr>
                </thead>
                <tbody>
                  <tr v-for="k in stats.top_keys" :key="k.name">
                    <td>{{ k.name }}</td>
                    <td class="num">{{ k.total }}</td>
                    <td class="num">{{ formatNum(k.tokens) }}</td>
                    <td class="num"><span v-if="k.risky" class="risk-tag risk-high">{{ k.risky }}</span><span v-else>0</span></td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="mini-empty">暂无数据</div>
            </div>
          </div>

          <!-- 调用归属 -->
          <div v-else-if="gwSection === 'attribution'" class="dash-cols">
            <div class="card">
              <h3 class="card-title">调用归属分布</h3>
              <table v-if="stats.by_attribution?.length" class="mini-table">
                <thead>
                  <tr><th>归属</th><th class="num">调用</th><th class="num">Token</th><th class="num">占比</th></tr>
                </thead>
                <tbody>
                  <tr v-for="a in attrRows" :key="a.category">
                    <td><span class="attr-tag" :class="`attr-${a.category}`">{{ attrLabel(a.category) }}</span></td>
                    <td class="num">{{ a.total }}</td>
                    <td class="num">{{ formatNum(a.tokens) }}</td>
                    <td class="num">{{ attrPct(a.tokens) }}%</td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="mini-empty">暂无数据</div>
              <p class="attr-note">用户业务=归属到绑定密钥的发起用户；真实系统=内部密钥；公共游客=公共密钥无用户；历史未归属=存量无证据日志。</p>
            </div>
            <div class="card">
              <h3 class="card-title">Top 用户用量</h3>
              <table v-if="stats.by_user?.length" class="mini-table">
                <thead>
                  <tr><th>用户</th><th class="num">调用</th><th class="num">Token</th></tr>
                </thead>
                <tbody>
                  <tr v-for="u in stats.by_user" :key="u.user_id">
                    <td>{{ u.username || u.user_id.slice(0, 12) }}</td>
                    <td class="num">{{ u.total }}</td>
                    <td class="num">{{ formatNum(u.tokens) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="mini-empty">暂无归属到用户的调用</div>
            </div>
          </div>

          <!-- 风险概况 -->
          <template v-else-if="gwSection === 'risks'">
            <div class="card">
              <h3 class="card-title">风险等级分布（近 {{ statDays }} 天）</h3>
              <div v-if="stats.by_risk?.length" class="risk-dist">
                <div v-for="r in stats.by_risk" :key="r.level" class="risk-row">
                  <span class="risk-tag" :class="`risk-${r.level}`">{{ riskLabel(r.level) }}</span>
                  <div class="risk-bar-wrap">
                    <div class="risk-bar" :class="`risk-${r.level}`" :style="{ width: riskPct(r.total) + '%' }"></div>
                  </div>
                  <span class="risk-count">{{ r.total }}</span>
                </div>
              </div>
              <div v-else class="mini-empty">暂无风险记录</div>
            </div>
            <div class="card">
              <div class="card-head">
                <h3 class="card-title">近期高危/严重调用样本</h3>
                <button class="btn btn-ghost sm" @click="goSection('logs', 'query')">查看全部日志 →</button>
              </div>
              <p class="attr-note">以下为接口返回的最近最多 8 条高危/严重样本，不受所选天数影响，也非严格全局时间排序，不代表全部风险记录。</p>
              <div v-if="overview.recent_risks?.length" class="risk-list">
                <div v-for="r in overview.recent_risks" :key="r.id" class="risk-item">
                  <span class="risk-tag" :class="`risk-${r.risk_level}`">{{ riskLabel(r.risk_level) }}</span>
                  <span class="risk-item-main">
                    <strong>{{ r.key_name || '匿名' }}</strong> · {{ r.model_requested }}
                    <span v-if="r.audit_action" class="audit-pill">{{ auditLabel(r.audit_action) }}</span>
                  </span>
                  <span class="risk-item-time">{{ formatTime(r.created_at) }}</span>
                </div>
              </div>
              <div v-else class="mini-empty">近期无风险调用 🎉</div>
            </div>
          </template>
        </template>

        <!-- ============ 七个自加载面板：惰性挂载 + 按模块 KeepAlive，受控 section ============ -->
        <KeepAlive v-else>
          <UpstreamsPanel v-if="gwTab === 'upstreams'" ref="upstreamsRef" :section="gwSection" />
          <RulesPanel v-else-if="gwTab === 'rules'" ref="rulesRef" :section="gwSection" />
          <RoleRoutesPanel v-else-if="gwTab === 'routes'" ref="routesRef" :section="gwSection" />
          <KeysPanel v-else-if="gwTab === 'keys'" ref="keysRef" :section="gwSection" />
          <TokenPanel v-else-if="gwTab === 'tokens'" ref="tokensRef" :section="gwSection" />
          <LogsPanel v-else-if="gwTab === 'logs'" ref="logsRef" :section="gwSection" />
          <SecurityPanel v-else-if="gwTab === 'security'" ref="securityRef" :section="gwSection" :event="currentEvent" />
        </KeepAlive>
      </div>
    </div>

    <!-- ============ 草稿/敏感值导航守卫弹窗（单一待决流程） ============ -->
    <div v-if="guard.state.prompt" class="modal-overlay">
      <div class="modal-box">
        <h3 class="modal-title">{{ promptTitle }}</h3>
        <p class="modal-desc">{{ promptDesc }}</p>
        <ul v-if="guard.state.prompt.sources.length" class="modal-sources">
          <li v-for="s in guard.state.prompt.sources" :key="s.id">{{ s.label }}</li>
        </ul>
        <p v-if="guard.state.prompt.error" class="modal-error">{{ guard.state.prompt.error }}</p>
        <div class="modal-actions">
          <template v-if="guard.state.prompt.kind === 'config'">
            <button class="btn btn-primary" :disabled="guard.state.saving" @click="guard.choose('save')">
              <span v-if="guard.state.saving" class="spinner-xs"></span>
              {{ guard.state.saving ? '保存中...' : (guard.state.prompt.intent === 'refresh' ? '保存后刷新' : '保存后离开') }}
            </button>
            <button class="btn btn-outline" :disabled="guard.state.saving" @click="guard.choose('discard')">
              {{ guard.state.prompt.intent === 'refresh' ? '丢弃并刷新' : '不保留直接离开' }}
            </button>
            <button class="btn btn-outline" :disabled="guard.state.saving" @click="guard.choose('stay')">
              {{ guard.state.prompt.intent === 'refresh' ? '取消' : '留在本页' }}
            </button>
          </template>
          <template v-else-if="guard.state.prompt.kind === 'secret'">
            <button class="btn btn-primary" @click="guard.choose('saved-leave')">已保存并离开</button>
            <button class="btn btn-outline" @click="guard.choose('stay')">留下</button>
          </template>
          <template v-else>
            <button class="btn btn-primary" @click="guard.choose('discard')">丢弃</button>
            <button class="btn btn-outline" @click="guard.choose('stay')">留下</button>
          </template>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onActivated, watch, provide } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getGatewayOverview, getGatewayStats } from '@/api'
import { useQueryCacheStore, TTL_MONITOR } from '@/stores/queryCache'
import { useGatewayNavigationGuard } from '@/composables/useGatewayNavigationGuard'
import {
  GW_MODULES, moduleOf, sectionOf, defaultSection, resolveNav, navQuery,
  sectionNeeds, rangeApplicable, sectionTitle,
} from '@/utils/gatewayNavigation'
import UpstreamsPanel from '@/components/gateway/UpstreamsPanel.vue'
import RulesPanel from '@/components/gateway/RulesPanel.vue'
import RoleRoutesPanel from '@/components/gateway/RoleRoutesPanel.vue'
import KeysPanel from '@/components/gateway/KeysPanel.vue'
import TokenPanel from '@/components/gateway/TokenPanel.vue'
import LogsPanel from '@/components/gateway/LogsPanel.vue'
import SecurityPanel from '@/components/gateway/SecurityPanel.vue'

const route = useRoute()
const router = useRouter()
const queryCache = useQueryCacheStore()

// ---- 三分区导航：URL(?tab=&section=) 是当前选择的权威 ----
const initialNav = resolveNav(route.query)
const gwTab = ref(initialNav.tab)
const gwSection = ref(initialNav.section)
const currentEvent = ref(initialNav.event)
// 模块 → 本实例最后使用的子项（点击模块时恢复；直接 URL 缺失/非法仍回默认项）
const lastSection = reactive({ [initialNav.tab]: initialNav.section })
const currentSections = computed(() => moduleOf(gwTab.value)?.sections || [])
const detailTitle = computed(() => sectionTitle(gwTab.value, gwSection.value))
const showRange = computed(() => rangeApplicable(gwTab.value, gwSection.value))
const detailEl = ref(null)

// ---- 网关专用导航守卫（同路由更新 + 离页 + beforeunload）----
const guard = useGatewayNavigationGuard()
provide('gwRegisterSource', guard.register)
provide('gwUnregisterSource', guard.unregister)
provide('gwSetWriting', guard.setWriting)
// 兼容旧注册键（面板在 g4 迁移到 gwRegisterSource）
provide('gwRegisterDirty', guard.register)
provide('gwUnregisterDirty', guard.unregister)

const promptTitle = computed(() => {
  const p = guard.state.prompt
  if (!p) return ''
  if (p.kind === 'secret') return '一次性密钥尚未确认保存'
  if (p.kind === 'note') return '处置备注未提交'
  if (p.kind === 'modal') return '编辑内容未保存'
  return p.intent === 'refresh' ? '配置未保存，刷新将覆盖草稿' : '配置未保存'
})
const promptDesc = computed(() => {
  const p = guard.state.prompt
  if (!p) return ''
  if (p.kind === 'secret') return '离开后明文将被清空且无法再次查看。请确认已复制保存后再离开。'
  if (p.kind === 'note') return '退出网关将丢弃未提交的处置备注（不会自动处置事件）。'
  if (p.kind === 'modal') return '离开将丢弃当前编辑内容，不会自动创建或保存。'
  return p.intent === 'refresh'
    ? '以下配置已有改动但尚未保存，刷新会用服务器数据覆盖草稿。'
    : '以下配置已有改动但尚未保存，是否保留配置后离开？'
})

// 缺失/非法参数与旧 event 深链用 replace 规范化，不产生多余历史记录；保留无关 query
function syncUrl(replace = false) {
  const { event, ...rest } = route.query
  const next = { ...rest, ...navQuery(gwTab.value, gwSection.value) }
  if (gwTab.value === 'security' && gwSection.value === 'events' && currentEvent.value) next.event = currentEvent.value
  if (next.tab === route.query.tab && next.section === route.query.section && (next.event || '') === (route.query.event || '')) return
  router[replace ? 'replace' : 'push']({ query: next })
}

// 路由成功提交后才同步内容/模块记忆/事件（守卫取消时不提前更新）
function applyRouteQuery() {
  const nav = resolveNav(route.query)
  gwTab.value = nav.tab
  gwSection.value = nav.section
  currentEvent.value = nav.event
  lastSection[nav.tab] = nav.section
  if (!nav.exact || (route.query.event || '') !== nav.event) syncUrl(true)
}
watch(() => route.query, applyRouteQuery)

// 点击只 push 目标 URL；守卫在 onBeforeRouteUpdate 拦截，成功后由 applyRouteQuery 落地
function goSection(tab, section) {
  const next = sectionOf(tab, section) ? section : defaultSection(tab)
  if (tab === gwTab.value && next === gwSection.value) return
  const { event, ...rest } = route.query
  const q = { ...rest, ...navQuery(tab, next) }
  if (tab === 'security' && next === 'events' && currentEvent.value) q.event = currentEvent.value
  router.push({ query: q })
}
function selectModule(tab) {
  goSection(tab, lastSection[tab] || defaultSection(tab))
}
function selectSection(section) {
  goSection(gwTab.value, section)
}

// ---- 仪表盘数据（父视图管理 overview/stats）----
const statDays = ref(7)
const dashLoading = ref(false)
const dashReady = ref(false)
const errorMsg = ref('')
const overview = reactive({ upstream_health: {}, recent_risks: [] })
const stats = reactive({ overview: {}, daily: [], by_channel: [], by_model: [], by_risk: [], top_keys: [], by_attribution: [], by_user: [] })

const RISK_LABELS = { none: '无风险', low: '低', medium: '中', high: '高', critical: '严重' }
const AUDIT_LABELS = { warn: '警告', mask: '已脱敏', block: '已阻断', '': '审计' }
const ATTR_LABELS = { user: '用户业务', system: '真实系统', public: '公共游客', unattributed: '历史未归属' }
const ATTR_ORDER = ['user', 'system', 'public', 'unattributed']
function riskLabel(l) { return RISK_LABELS[l] || l }
function auditLabel(a) { return AUDIT_LABELS[a] || a }
function attrLabel(a) { return ATTR_LABELS[a] || a }
const attrRows = computed(() => {
  const map = Object.fromEntries((stats.by_attribution || []).map((r) => [r.category, r]))
  return ATTR_ORDER.map((c) => map[c] || { category: c, total: 0, tokens: 0 })
})
function attrPct(tokens) {
  const sum = (stats.by_attribution || []).reduce((s, r) => s + (r.tokens || 0), 0)
  return sum ? Math.round(((tokens || 0) / sum) * 100) : 0
}
function formatNum(n) { return (n || 0).toLocaleString('en-US') }
function formatTime(iso) {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
function maxDaily() { return Math.max(1, ...(stats.daily || []).map((d) => (d.ok || 0) + (d.errors || 0) + (d.blocked || 0))) }
function barH(v) { return Math.round(((v || 0) / maxDaily()) * 90) }
function maxRisk() { return Math.max(1, ...(stats.by_risk || []).map((r) => r.total || 0)) }
function riskPct(v) { return Math.round(((v || 0) / maxRisk()) * 100) }

let dashSeq = 0
function daysSig() { return `${statDays.value}` }
async function loadOverview(refresh = 0) {
  const seq = dashSeq
  const data = await queryCache.cachedGet('gateway', { kind: 'overview' },
    async () => (await getGatewayOverview()).data,
    { ttl: TTL_MONITOR, force: refresh === 1, onRevalidate: (d) => { if (seq === dashSeq) Object.assign(overview, d) } })
  if (seq === dashSeq) Object.assign(overview, data)
}
async function loadStats(refresh = 0) {
  const seq = dashSeq
  const sig = daysSig()
  const days = statDays.value
  const data = await queryCache.cachedGet('usage', { kind: 'gw-stats', days },
    async () => (await getGatewayStats(days)).data,
    { ttl: TTL_MONITOR, force: refresh === 1, onRevalidate: (d) => { if (seq === dashSeq && sig === daysSig()) Object.assign(stats, d) } })
  if (seq === dashSeq && sig === daysSig()) Object.assign(stats, data)
}
const SECTION_LOADERS = { overview: loadOverview, stats: loadStats }

// 按子项 needs 取数（仅仪表盘有 needs；七面板自加载）；新鲜度交给 queryCache
async function loadSection(refresh = 0) {
  const seq = ++dashSeq
  dashLoading.value = true
  errorMsg.value = ''
  try {
    const needs = sectionNeeds(gwTab.value, gwSection.value)
    await Promise.all(needs.map((key) => SECTION_LOADERS[key]?.(refresh)))
  } catch (err) {
    if (seq === dashSeq) errorMsg.value = err.response?.data?.detail || err.message || '加载失败'
  } finally {
    if (seq === dashSeq) { dashLoading.value = false; dashReady.value = true }
  }
}

function changeDays(d) {
  if (statDays.value === d) return
  statDays.value = d
  loadSection(0).catch(() => {})
}

// 子项切换：详情置顶 + 按需取数（守卫成功后 refs 才变化，故此处不会在取消时触发）
watch([gwTab, gwSection], () => {
  dashReady.value = false
  if (detailEl.value) detailEl.value.scrollTop = 0
  if (gwTab.value === 'dashboard') loadSection(0).catch(() => {})
})

// 面板刷新入口映射
const upstreamsRef = ref(null)
const rulesRef = ref(null)
const routesRef = ref(null)
const keysRef = ref(null)
const tokensRef = ref(null)
const logsRef = ref(null)
const securityRef = ref(null)
const panelRefs = {
  upstreams: upstreamsRef, rules: rulesRef, routes: routesRef, keys: keysRef,
  tokens: tokensRef, logs: logsRef, security: securityRef,
}
// 含配置草稿的子项：刷新前需走「保存后刷新/丢弃并刷新/取消」
const CONFIG_SECTIONS = { routes: ['bindings', 'default-model'], security: ['mode', 'detection', 'rules', 'lists'] }

async function refreshCurrent() {
  if (dashLoading.value) return
  if (gwTab.value === 'dashboard') return loadSection(1)
  if (CONFIG_SECTIONS[gwTab.value]?.includes(gwSection.value)) {
    const ok = await guard.confirmRefresh(gwTab.value)
    if (!ok) return
  }
  // 顶部刷新对当前子项显式 force，TTL 内也必须重取
  return panelRefs[gwTab.value]?.value?.refresh?.(1)
}

// KeepAlive 回页：重验当前子项（缓存新鲜直接命中）；首次激活由 onMounted 负责
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) { activatedOnce = true; return }
  if (gwTab.value === 'dashboard') loadSection(0).catch(() => {})
  else panelRefs[gwTab.value]?.value?.refresh?.(0)
})

onMounted(() => {
  applyRouteQuery()
  if (gwTab.value === 'dashboard') loadSection(0)
})
</script>

<style scoped>
.gateway-view {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background:
    radial-gradient(1200px 400px at 100% -10%, #fbf1e2 0%, transparent 60%),
    var(--color-bg);
}

/* ---- 顶部（不随详情滚动） ---- */
.gw-header {
  flex-shrink: 0;
  border-bottom: 1px solid var(--color-border);
  background: rgba(254, 252, 249, 0.9);
  backdrop-filter: blur(8px);
  z-index: 20;
}
.header-inner { padding: 14px 32px 6px; max-width: 1240px; margin: 0 auto; display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.header-eyebrow { font-size: 11px; letter-spacing: 2.5px; text-transform: uppercase; color: var(--color-primary); font-weight: 700; }
.header-title h1 { font-size: 20px; font-weight: 700; margin: 2px 0 4px; letter-spacing: -0.3px; }
.header-sub { font-size: 12px; color: var(--color-text-secondary); max-width: 880px; line-height: 1.55; }
.header-sub code { background: #f4ece0; padding: 1px 5px; border-radius: 4px; font-size: 11.5px; }
.header-actions { flex-shrink: 0; padding-top: 4px; }

/* 区域1：单行可横滚 */
.gw-tabs { max-width: 1240px; margin: 0 auto; padding: 8px 32px 0; display: flex; gap: 4px; overflow-x: auto; scrollbar-width: thin; }
.gw-tab {
  padding: 9px 16px; font-size: 13px; font-weight: 600; cursor: pointer; white-space: nowrap;
  background: transparent; border: none; border-bottom: 2px solid transparent;
  color: var(--color-text-secondary); transition: all 0.15s; border-radius: 6px 6px 0 0;
}
.gw-tab:hover { color: var(--color-primary); background: rgba(201, 138, 75, 0.06); }
.gw-tab.active { color: var(--color-primary); border-bottom-color: var(--color-primary); }
.gw-tab:focus-visible { outline: 2px solid var(--color-primary); outline-offset: -2px; }

/* ---- 区域2/3 工作区 ---- */
.gw-workspace {
  flex: 1;
  min-height: 0;
  width: 100%;
  max-width: 1240px;
  margin: 0 auto;
  padding: 16px 32px 24px;
  box-sizing: border-box;
  display: grid;
  grid-template-columns: 192px minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  gap: 16px;
}
.gw-subnav {
  display: flex; flex-direction: column; gap: 4px;
  align-self: start; min-height: 0; max-height: 100%; overflow-y: auto;
  padding: 8px; box-sizing: border-box;
  background: var(--color-bg-soft, rgba(0, 0, 0, 0.02));
  border: 1px solid var(--color-border, #e5ddd0); border-radius: 12px;
}
.gw-subitem {
  border: none; border-left: 3px solid transparent; background: transparent;
  text-align: left; font-size: 13px; font-weight: 500; color: var(--color-text-soft, #6b5d4f);
  padding: 8px 10px; border-radius: 8px; cursor: pointer; transition: background 0.15s, color 0.15s;
}
.gw-subitem:hover { background: rgba(201, 138, 75, 0.08); color: var(--color-text, #3d3428); }
.gw-subitem.active { background: var(--color-primary-light, #f6e7d4); border-left-color: var(--color-accent, #c98a4b); color: var(--color-primary, #b4652a); font-weight: 700; }
.gw-subitem:focus-visible { outline: 2px solid var(--color-primary); outline-offset: -2px; }

.gw-detail { min-width: 0; min-height: 0; overflow-y: auto; display: flex; flex-direction: column; gap: 16px; padding-right: 4px; }
.gw-detail > * { flex-shrink: 0; }
.gw-detail .card, .gw-detail .stat-grid { overflow-x: auto; }

.detail-head {
  position: sticky; top: 0; z-index: 2;
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  padding: 2px 0 10px; background: var(--color-bg); border-bottom: 1px solid var(--color-border, #e5ddd0);
}
.detail-crumb { font-size: 13px; font-weight: 700; letter-spacing: 0.02em; color: var(--color-text, #3d3428); border-left: 3px solid var(--color-accent, #c98a4b); padding-left: 8px; }
.days-switch { display: flex; gap: 4px; }
.day-btn { padding: 5px 11px; font-size: 12px; font-weight: 600; border: 1px solid var(--color-border); background: #fff; color: var(--color-text-secondary); border-radius: 8px; cursor: pointer; }
.day-btn.active { background: var(--color-primary); border-color: var(--color-primary); color: #fff; }
.day-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.inline-error { display: flex; align-items: center; gap: 10px; font-size: 13px; color: #c0392b; background: #fbe4e3; border: 1px solid #f0c4c0; border-radius: 8px; padding: 8px 12px; }

/* ---- 概览卡片 ---- */
.stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; }
.stat-card { background: #fffdfb; border: 1px solid var(--color-border); border-radius: 12px; padding: 16px 18px; display: flex; flex-direction: column; gap: 4px; box-shadow: 0 1px 3px rgba(120, 90, 50, 0.04); }
.stat-label { font-size: 11.5px; color: var(--color-text-secondary); font-weight: 600; }
.stat-value { font-size: 26px; font-weight: 700; color: var(--color-text); line-height: 1.2; }
.stat-sub { font-size: 11.5px; color: var(--color-text-secondary); }
.health-mini { display: flex; gap: 8px; align-items: center; height: 32px; }
.h-dot { width: 14px; height: 14px; border-radius: 50%; display: inline-block; }
.h-healthy { background: #4a9d5f; }
.h-degraded { background: #e0a92e; }
.h-down { background: #d9534f; }

.dash-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }

/* ---- 卡片 ---- */
.card { background: #fffdfb; border: 1px solid var(--color-border); border-radius: 12px; padding: 18px 20px; box-shadow: 0 1px 3px rgba(120, 90, 50, 0.04); }
.card-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; gap: 10px; }
.card-title { font-size: 14.5px; font-weight: 700; margin-bottom: 10px; }
.card-head .card-title { margin-bottom: 0; }

/* ---- 趋势图 ---- */
.trend-chart { display: flex; align-items: flex-end; gap: 8px; height: 130px; padding-top: 8px; overflow-x: auto; }
.trend-col { display: flex; flex-direction: column; align-items: center; gap: 6px; flex: 1; min-width: 34px; }
.trend-bars { display: flex; align-items: flex-end; gap: 2px; height: 92px; }
.bar { width: 8px; border-radius: 3px 3px 0 0; min-height: 2px; }
.bar-ok { background: #4a9d5f; }
.bar-err { background: #e0a92e; }
.bar-blk { background: #d9534f; }
.trend-day { font-size: 10px; color: var(--color-text-secondary); white-space: nowrap; }

/* ---- 风险分布 ---- */
.risk-dist { display: flex; flex-direction: column; gap: 10px; }
.risk-row { display: flex; align-items: center; gap: 10px; }
.risk-bar-wrap { flex: 1; height: 10px; background: #f4efe8; border-radius: 5px; overflow: hidden; }
.risk-bar { height: 100%; border-radius: 5px; }
.risk-count { font-size: 12px; color: var(--color-text-secondary); min-width: 28px; text-align: right; }

/* ---- 风险/归属标签 ---- */
.risk-tag { font-size: 11px; font-weight: 700; padding: 2px 9px; border-radius: 10px; white-space: nowrap; }
.attr-tag { font-size: 10.5px; font-weight: 600; padding: 2px 8px; border-radius: 8px; white-space: nowrap; }
.attr-user { background: #e4f4e8; color: #3d8b52; }
.attr-system { background: #eef2f7; color: #4a6fa5; }
.attr-public { background: #fdf0d9; color: #b8802a; }
.attr-unattributed { background: #eee9e2; color: #8a7e72; }
.attr-note { font-size: 11px; color: var(--color-text-secondary); line-height: 1.6; margin-top: 8px; }
.risk-none { background: #eee9e2; color: #8a7e72; }
.risk-low { background: #e8f0fb; color: #3a6ea5; }
.risk-medium { background: #fdf0d9; color: #b8802a; }
.risk-high { background: #fbe7d9; color: #c1622a; }
.risk-critical { background: #fbe4e3; color: #c0392b; }
.risk-bar.risk-none { background: #c9c0b4; }
.risk-bar.risk-low { background: #6a9fd8; }
.risk-bar.risk-medium { background: #e0a92e; }
.risk-bar.risk-high { background: #d97b3f; }
.risk-bar.risk-critical { background: #d9534f; }
.audit-pill { font-size: 10.5px; font-weight: 700; padding: 1px 7px; border-radius: 8px; background: #f4ece0; color: #b8802a; margin-left: 6px; }

/* ---- 迷你表格 ---- */
.mini-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.mini-table th { text-align: left; padding: 7px 8px; color: var(--color-text-secondary); font-weight: 600; border-bottom: 1px solid var(--color-border); font-size: 11.5px; }
.mini-table td { padding: 8px; border-bottom: 1px solid #f4efe8; }
.mini-table .num { text-align: right; }
.mini-table th.num { text-align: right; }

/* ---- 最近风险列表 ---- */
.risk-list { display: flex; flex-direction: column; gap: 8px; }
.risk-item { display: flex; align-items: center; gap: 12px; padding: 9px 12px; border-radius: 8px; background: #faf6f0; }
.risk-item-main { flex: 1; font-size: 12.5px; color: var(--color-text); }
.risk-item-time { font-size: 11.5px; color: var(--color-text-secondary); }

/* ---- 通用 ---- */
.btn { padding: 8px 16px; border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer; border: 1px solid transparent; transition: all 0.15s; white-space: nowrap; }
.btn:disabled { opacity: 0.5; cursor: not-allowed; }
.btn.sm { padding: 5px 12px; font-size: 12px; }
.btn-ghost { background: transparent; border-color: var(--color-border); color: var(--color-text); }
.btn-ghost:hover:not(:disabled) { border-color: var(--color-primary); color: var(--color-primary); }
.btn-primary { background: var(--color-primary); color: #fff; border-color: var(--color-primary); }
.btn-primary:hover:not(:disabled) { background: #b0763c; }
.btn-outline { background: #fff; color: var(--color-text-secondary); border-color: var(--color-border); }
.btn-outline:hover:not(:disabled) { border-color: var(--color-primary); color: var(--color-primary); }
.mini-loading, .mini-empty { color: var(--color-text-secondary); font-size: 13px; padding: 24px 0; text-align: center; }

/* ---- 守卫弹窗 ---- */
.spinner-xs { display: inline-block; width: 12px; height: 12px; border: 2px solid rgba(0,0,0,0.1); border-top-color: #fff; border-radius: 50%; animation: gw-spin 0.7s linear infinite; vertical-align: -1px; margin-right: 4px; }
@keyframes gw-spin { to { transform: rotate(360deg); } }
.modal-overlay { position: fixed; inset: 0; background: rgba(0,0,0,0.4); display: flex; align-items: center; justify-content: center; z-index: 100; }
.modal-box { background: #fff; border-radius: 16px; padding: 28px; max-width: 440px; width: 90%; box-shadow: 0 8px 32px rgba(0,0,0,0.15); max-height: 86vh; overflow-y: auto; }
.modal-title { font-size: 17px; font-weight: 600; color: var(--color-text); margin-bottom: 12px; }
.modal-desc { font-size: 14px; color: var(--color-text-secondary); line-height: 1.6; margin-bottom: 12px; }
.modal-sources { margin: 0 0 12px; padding-left: 20px; font-size: 13px; color: var(--color-text); line-height: 1.8; }
.modal-error { font-size: 13px; color: #c0392b; background: #fbe4e3; border-radius: 8px; padding: 8px 12px; margin-bottom: 12px; line-height: 1.6; }
.modal-actions { display: flex; justify-content: flex-end; gap: 10px; flex-wrap: wrap; }

/* ---- 窄屏：区域2 变为区域1 下方横向可滚动子导航 ---- */
@media (max-width: 900px) {
  .dash-cols { grid-template-columns: 1fr; }
  .header-inner { padding: 12px 16px 6px; }
  .gw-tabs { padding: 8px 16px 0; max-width: 100%; }
  .gw-workspace {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr);
    padding: 12px 16px 20px;
    gap: 10px;
  }
  .gw-subnav { flex-direction: row; overflow-x: auto; overflow-y: hidden; align-self: stretch; max-height: none; }
  .gw-subitem { border-left: none; border-bottom: 3px solid transparent; white-space: nowrap; }
  .gw-subitem.active { border-left-color: transparent; border-bottom-color: var(--color-accent, #c98a4b); }
}
</style>