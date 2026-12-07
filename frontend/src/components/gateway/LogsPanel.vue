<template>
  <div class="panel">
    <div class="panel-head">
      <div class="panel-intro">
        <h2>请求日志与审计</h2>
        <p>每次调用的状态码、Token 消耗、上游路由、工具调用、请求参数、风险明细与<strong>可视化调用链路</strong>全部入库，可搜索、筛选、展开查看。</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost sm" :disabled="loading" @click="refresh(1)">{{ loading ? '加载中…' : '刷新' }}</button>
        <button class="btn btn-danger sm" @click="onPurge">清理过期日志</button>
      </div>
    </div>

    <!-- 搜索筛选栏 -->
    <div class="filter-bar">
      <input v-model.trim="filters.keyword" class="field-input" placeholder="关键词（请求体/响应/密钥名）" @keyup.enter="reload" />
      <select v-model="filters.status" class="field-input" @change="reload">
        <option value="">全部状态</option>
        <option value="ok">成功</option>
        <option value="error">失败</option>
        <option value="blocked">阻断</option>
        <option value="cancelled">已取消</option>
        <option value="timeout">超时</option>
      </select>
      <select v-model="filters.risk_level" class="field-input" @change="reload">
        <option value="">全部风险</option>
        <option value="none">无风险</option>
        <option value="low">低</option>
        <option value="medium">中</option>
        <option value="high">高</option>
        <option value="critical">严重</option>
      </select>
      <select v-model="filters.role" class="field-input" @change="reload">
        <option value="">全部场景</option>
        <option v-for="(label, r) in ROLE_LABELS" :key="r" :value="r">{{ label }}</option>
      </select>
      <select v-model="filters.attribution" class="field-input" @change="reload">
        <option value="">全部归属</option>
        <option value="user">用户业务</option>
        <option value="system">真实系统</option>
        <option value="public">公共游客</option>
        <option value="unattributed">历史未归属</option>
      </select>
      <input v-model.trim="filters.model" class="field-input" placeholder="模型名" @keyup.enter="reload" />
      <select v-model="filters.key_id" class="field-input" @change="reload">
        <option value="">全部密钥</option>
        <option v-for="k in keyOptions" :key="k.id" :value="k.id">{{ k.name }}</option>
      </select>
      <select v-model="filters.channel_id" class="field-input" @change="reload">
        <option value="">全部规则</option>
        <option v-for="c in channelOptions" :key="c.id" :value="c.id">{{ c.name }}</option>
      </select>
      <button class="btn btn-primary sm" @click="reload">搜索</button>
      <button class="btn btn-ghost sm" @click="resetFilters">重置</button>
    </div>

    <p v-if="errorMsg" class="err-tip">{{ errorMsg }}</p>
    <div v-if="loading" class="mini-loading">加载日志中…</div>
    <div v-else-if="!logs.length" class="mini-empty">没有符合条件的日志记录。</div>

    <div v-else class="log-list">
      <div v-for="row in logs" :key="row.id" class="log-item">
        <div class="log-row" @click="toggleExpand(row)">
          <span class="risk-tag" :class="headBadge(row).cls">{{ headBadge(row).text }}</span>
          <span class="status-tag" :class="`st-${row.status}`">{{ statusLabel(row.status) }}</span>
          <span v-if="row.role" class="scene-tag" :title="`业务场景 role=${row.role}`">{{ roleLabel(row.role) }}</span>
          <span class="attr-tag" :class="`attr-${row.attribution || 'unattributed'}`"
                :title="attrTitle(row)">{{ attrLabel(row.attribution) }}<template v-if="row.user_id"> · {{ row.user_id.slice(0, 8) }}</template></span>
          <span class="log-code mono">{{ row.status_code || '-' }}</span>
          <span class="log-key">{{ row.key_name || '匿名' }}</span>
          <span class="log-model mono">{{ row.model_requested }}<template v-if="row.model_mapped && row.model_mapped !== row.model_requested"> → {{ row.model_mapped }}</template></span>
          <span class="log-channel">{{ row.channel_name || '-' }}</span>
          <span class="log-tokens">{{ formatNum(row.total_tokens) }} tok</span>
          <span class="log-latency">{{ row.latency_ms }}ms</span>
          <span v-if="row.retries" class="retry-pill">重试 {{ row.retries }}</span>
          <span v-if="row.audit_action" class="audit-pill">{{ auditLabel(row.audit_action) }}</span>
          <span class="log-time">{{ formatTime(row.created_at) }}</span>
          <span class="expand-caret">{{ expanded === row.id ? '▾' : '▸' }}</span>
        </div>

        <!-- 展开明细 -->
        <div v-if="expanded === row.id" class="log-detail">
          <div v-if="detailLoading" class="mini-loading">加载明细中…</div>
          <p v-else-if="detailError" class="err-tip">{{ detailError }}</p>
          <template v-else-if="detail">
            <!-- 可视化调用链路 -->
            <div class="detail-block">
              <h4 class="detail-title">🔗 可视化调用链路</h4>
              <TraceFlow :steps="detail.trace_steps || []" />
            </div>

            <!-- 风险详情面板 -->
            <div v-if="detail.risks?.length" class="detail-block risk-block">
              <h4 class="detail-title">
                ⚠️ 安全审计命中
                <span class="risk-tag" :class="`risk-${detail.risk_level}`">{{ riskLabel(detail.risk_level) }} · {{ detail.risk_score }} 分</span>
                <span v-if="detail.audit_action" class="audit-pill">{{ auditLabel(detail.audit_action) }}</span>
              </h4>
              <div class="risk-findings">
                <div v-for="(f, i) in detail.risks" :key="i" class="finding" :class="`sev-${f.severity}`">
                  <div class="finding-head">
                    <span class="sev-dot"></span>
                    <strong>{{ f.rule_name }}</strong>
                    <span class="finding-cat">{{ f.category_label }}</span>
                    <span class="finding-sev">{{ sevLabel(f.severity) }}</span>
                  </div>
                  <div class="finding-match mono">{{ f.matched }}</div>
                </div>
              </div>
            </div>

            <!-- 上游路由 + 工具调用 -->
            <div class="detail-grid">
              <div class="detail-block">
                <h4 class="detail-title">上游路由</h4>
                <div class="kv"><span>业务场景</span><strong>{{ detail.role ? roleLabel(detail.role) : '-' }}<template v-if="detail.role">（role={{ detail.role }}）</template></strong></div>
                <div class="kv"><span>规则</span><strong>{{ detail.channel_name || '-' }}</strong></div>
                <div class="kv"><span>URL</span><code class="mono">{{ detail.upstream_url || '-' }}</code></div>
                <div class="kv"><span>流式</span><strong>{{ detail.stream ? '是' : '否' }}</strong></div>
                <div class="kv"><span>客户端 IP</span><strong>{{ detail.client_ip || '-' }}</strong></div>
                <div class="kv"><span>调用归属</span><strong>
                  <span class="attr-tag" :class="`attr-${detail.attribution || 'unattributed'}`">{{ attrLabel(detail.attribution) }}</span>
                  <template v-if="detail.user_id"> 用户 {{ detail.user_id }}</template>
                  <template v-if="detail.billing_user_id && detail.billing_user_id !== detail.user_id">（计费 {{ detail.billing_user_id }}）</template>
                </strong></div>
                <div class="kv"><span>归属来源</span><strong>{{ attrSourceLabel(detail.attribution_source) }}</strong></div>
                <div v-if="detail.trace_id" class="kv"><span>Trace</span><code class="mono">{{ detail.trace_id }}</code></div>
                <div class="kv"><span>Token</span><strong>{{ detail.prompt_tokens }} + {{ detail.completion_tokens }} = {{ detail.total_tokens }}</strong></div>
                <div v-if="detail.error" class="kv err"><span>错误</span><strong>{{ detail.error }}</strong></div>
              </div>
              <div class="detail-block">
                <h4 class="detail-title">工具调用</h4>
                <div v-if="detail.tool_calls?.length" class="tool-list">
                  <span v-for="(t, i) in detail.tool_calls" :key="i" class="tool-chip mono">{{ typeof t === 'string' ? t : (t.name || JSON.stringify(t)) }}</span>
                </div>
                <div v-else class="detail-none">本次调用未触发工具</div>
              </div>
            </div>

            <!-- 请求参数 -->
            <div class="detail-block">
              <h4 class="detail-title">请求参数</h4>
              <pre class="code-block">{{ prettyBody(detail.request_body) }}</pre>
            </div>
            <!-- 响应预览 -->
            <div class="detail-block">
              <h4 class="detail-title">响应预览</h4>
              <pre class="code-block">{{ prettyBody(detail.response_preview) }}</pre>
            </div>
          </template>
        </div>
      </div>

      <!-- 分页 -->
      <div class="pager">
        <button class="btn btn-ghost sm" :disabled="page <= 1" @click="goPage(page - 1)">上一页</button>
        <span class="pager-info">第 {{ page }} / {{ totalPages }} 页 · 共 {{ total }} 条</span>
        <button class="btn btn-ghost sm" :disabled="page >= totalPages" @click="goPage(page + 1)">下一页</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onActivated, onDeactivated, onUnmounted, inject } from 'vue'
import { useQueryCacheStore, TTL_MONITOR } from '@/stores/queryCache'
import {
  queryGatewayLogs, getGatewayLog, purgeGatewayLogs,
  listGatewayKeys, listGatewayRoutingRules,
} from '@/api'
import TraceFlow from './TraceFlow.vue'
import { roleLabel, ROLE_LABELS } from '@/utils/roleLabels'

const props = defineProps({ section: { type: String, default: 'query' } })
const PAGE_SIZE = 30
const logs = ref([])
const total = ref(0)
const page = ref(1)
const loading = ref(true)
const errorMsg = ref('')
const expanded = ref(null)
const detail = ref(null)
const detailLoading = ref(false)
const detailError = ref('')
const keyOptions = ref([])
const channelOptions = ref([])
let active = true
let loadSeq = 0
let detailSeq = 0

const filters = reactive({ keyword: '', status: '', risk_level: '', role: '', attribution: '', model: '', key_id: '', channel_id: '' })
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))

const RISK_LABELS = { none: '无风险', low: '低', medium: '中', high: '高', critical: '严重' }
const STATUS_LABELS = { ok: '成功', error: '失败', blocked: '阻断', cancelled: '已取消', timeout: '超时' }
const AUDIT_LABELS = { warn: '警告', mask: '已脱敏', block: '已阻断', '': '审计' }
const SEV_LABELS = { low: '低危', medium: '中危', high: '高危', critical: '严重' }
// 归属四分类：用户业务/真实系统/公共游客/历史未归属（不再笼统「系统内部调用」）
const ATTR_LABELS = { user: '用户业务', system: '真实系统', public: '公共游客', unattributed: '历史未归属' }
const ATTR_SOURCE_LABELS = {
  signed_context: '签名调用上下文', key_binding: '密钥绑定用户', legacy_hint: '旧链路提示（未验签）',
  signature_invalid: '验签失败（不信任声明用户）', system_internal: '系统内部密钥', public_shared: '公共密钥共享',
}
function attrLabel(a) { return ATTR_LABELS[a] || ATTR_LABELS.unattributed }
function attrSourceLabel(s) { return ATTR_SOURCE_LABELS[s] || (s || '无归属证据（存量历史日志）') }
function attrTitle(row) {
  return `归属来源：${attrSourceLabel(row.attribution_source)}${row.user_id ? `；发起用户 ${row.user_id}` : ''}`
}
function riskLabel(l) { return RISK_LABELS[l] || l }
function statusLabel(s) { return STATUS_LABELS[s] || s }
// 行头徽标：命中安全风险 → 风险等级；否则调用失败 → 「调用异常」；正常才显示「无风险」（修复失败却标无风险的逻辑矛盾）
function headBadge(row) {
  if (row.risk_level && row.risk_level !== 'none') return { cls: `risk-${row.risk_level}`, text: riskLabel(row.risk_level) }
  if (row.status !== 'ok') return { cls: 'risk-abnormal', text: '调用异常' }
  return { cls: 'risk-none', text: '无风险' }
}
function auditLabel(a) { return AUDIT_LABELS[a] || a }
function sevLabel(s) { return SEV_LABELS[s] || s }
function formatNum(n) { return (n || 0).toLocaleString('en-US') }
function formatTime(iso) {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`
}
function prettyBody(raw) {
  if (!raw) return '（空）'
  try { return JSON.stringify(JSON.parse(raw), null, 2) } catch { return raw }
}

const queryCache = useQueryCacheStore()

// 日志列表经统一查询缓存（仅内存层，原始日志不落持久缓存）
// 刷新保留已应用筛选与当前页；参数快照 + 序号 + 激活检查防旧响应覆盖
async function load(force = 0) {
  const seq = ++loadSeq
  const params = {
    ...filters, limit: PAGE_SIZE, offset: (page.value - 1) * PAGE_SIZE,
  }
  loading.value = true
  errorMsg.value = ''
  try {
    const data = await queryCache.cachedGet('usage', { kind: 'logs', ...params },
      async () => (await queryGatewayLogs(params)).data,
      { ttl: TTL_MONITOR, force: !!force,
        onRevalidate: (d) => { if (seq === loadSeq && active) applyLogs(d) } })
    if (seq === loadSeq && active) applyLogs(data)
  } catch (e) {
    if (seq === loadSeq && active) errorMsg.value = e.response?.data?.detail || '加载日志失败'
  } finally {
    if (seq === loadSeq && active) loading.value = false
  }
}
function applyLogs(d) {
  logs.value = d.items || []
  total.value = d.total || 0
  // 数据减少导致页码越界时回合法页并重拉
  if (page.value > totalPages.value) {
    page.value = totalPages.value
    expanded.value = null; detail.value = null
    load(1)
  }
}
function reload() { page.value = 1; expanded.value = null; detail.value = null; detailSeq++; load() }
function resetFilters() {
  Object.assign(filters, { keyword: '', status: '', risk_level: '', role: '', attribution: '', model: '', key_id: '', channel_id: '' })
  reload()
}
function goPage(p) { page.value = p; expanded.value = null; detail.value = null; detailSeq++; load() }

// 详情显式展开才请求：独立目标 ID + 序号，A/B 快速切换不串条
async function toggleExpand(row) {
  if (expanded.value === row.id) { expanded.value = null; detail.value = null; detailSeq++; return }
  const seq = ++detailSeq
  const targetId = row.id
  expanded.value = row.id
  detail.value = null
  detailError.value = ''
  detailLoading.value = true
  try {
    const res = await getGatewayLog(targetId)
    if (seq !== detailSeq || !active || expanded.value !== targetId) return
    detail.value = res.data.log
  } catch (e) {
    if (seq === detailSeq && active && expanded.value === targetId) detailError.value = e.response?.data?.detail || '加载明细失败'
  } finally {
    if (seq === detailSeq && active && expanded.value === targetId) detailLoading.value = false
  }
}

const gwSetWriting = inject('gwSetWriting', null)
function setWriting(v) { if (gwSetWriting) gwSetWriting(v) }

async function onPurge() {
  if (!confirm('确认按保留天数清理过期日志？此操作不可撤销。')) return
  setWriting(true)
  try {
    const res = await purgeGatewayLogs()
    alert(`已清理 ${res.data.deleted || 0} 条过期日志`)
    queryCache.invalidate('usage'); queryCache.invalidate('gateway')
    await load(1)
  } catch (e) {
    errorMsg.value = e.response?.data?.detail || '清理失败'
  } finally {
    setWriting(false)
  }
}

async function loadOptions() {
  try {
    const data = await queryCache.cachedGet('gateway', { kind: 'log-options' },
      async () => {
        const [kRes, cRes] = await Promise.all([listGatewayKeys(), listGatewayRoutingRules()])
        return { keys: kRes.data.keys || [], rules: cRes.data.rules || [] }
      },
      { onRevalidate: applyOptions })
    applyOptions(data)
  } catch (e) { /* 选项加载失败不阻断日志展示 */ }
}
function applyOptions(data) {
  keyOptions.value = data.keys || []
  channelOptions.value = (data.rules || []).map((r) => ({ id: r.id, name: r.model_pattern }))
}

async function refresh(force = 0) { return load(force === 1 ? 1 : 0) }
defineExpose({ refresh })

onMounted(() => { loadOptions(); load() })
// 重新激活保留筛选与页码，交给 queryCache 判断 TTL/版本
onActivated(() => { active = true; load(0) })
onDeactivated(() => { active = false; loadSeq++; detailSeq++; expanded.value = null; detail.value = null })
onUnmounted(() => { active = false; loadSeq++; detailSeq++ })
</script>

<style scoped>
.panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 16px; flex-wrap: wrap; }
.panel-intro h2 { font-size: 16px; font-weight: 700; margin-bottom: 4px; }
.panel-intro p { font-size: 12.5px; color: var(--color-text-secondary); line-height: 1.6; max-width: 760px; }
.head-actions { display: flex; gap: 8px; }
.mono { font-family: 'SFMono-Regular', Consolas, monospace; }

.filter-bar { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; align-items: center; }
.filter-bar .field-input { padding: 7px 10px; font-size: 12.5px; }
.filter-bar input.field-input { min-width: 180px; flex: 1; }
.field-input { border: 1px solid var(--color-border); border-radius: 8px; background: #fff; color: var(--color-text); outline: none; }
.field-input:focus { border-color: var(--color-primary); }

.log-list { display: flex; flex-direction: column; gap: 8px; }
.log-item { background: #fffdfb; border: 1px solid var(--color-border); border-radius: 10px; overflow: hidden; }
.log-row { display: flex; align-items: center; gap: 10px; padding: 11px 14px; cursor: pointer; font-size: 12.5px; flex-wrap: wrap; }
.log-row:hover { background: #faf6f0; }
.risk-tag { font-size: 10.5px; font-weight: 700; padding: 2px 8px; border-radius: 8px; white-space: nowrap; }
.risk-none { background: #eee9e2; color: #8a7e72; }
.risk-low { background: #e8f0fb; color: #3a6ea5; }
.risk-medium { background: #fdf0d9; color: #b8802a; }
.risk-high { background: #fbe7d9; color: #c1622a; }
.risk-critical { background: #fbe4e3; color: #c0392b; }
.risk-abnormal { background: #fbe4e3; color: #c0392b; border: 1px dashed #e0a49e; }
.scene-tag { font-size: 10.5px; font-weight: 600; padding: 2px 8px; border-radius: 8px; background: #eef2f7; color: #4a6fa5; white-space: nowrap; }
.attr-tag { font-size: 10.5px; font-weight: 600; padding: 2px 8px; border-radius: 8px; white-space: nowrap; }
.attr-user { background: #e4f4e8; color: #3d8b52; }
.attr-system { background: #eef2f7; color: #4a6fa5; }
.attr-public { background: #fdf0d9; color: #b8802a; }
.attr-unattributed { background: #eee9e2; color: #8a7e72; }
.status-tag { font-size: 10.5px; font-weight: 700; padding: 2px 8px; border-radius: 8px; }
.st-ok { background: #e4f4e8; color: #3d8b52; }
.st-error { background: #fbe4e3; color: #c0392b; }
.st-blocked { background: #f3e6f7; color: #8e44ad; }
.st-cancelled { background: #edf0f2; color: #637080; }
.st-timeout { background: #fff1dc; color: #986513; }
.log-code { color: var(--color-text-secondary); font-size: 11.5px; min-width: 26px; }
.log-key { font-weight: 600; }
.log-model { color: var(--color-text-secondary); font-size: 11.5px; }
.log-channel { color: var(--color-text-secondary); font-size: 11.5px; }
.log-tokens, .log-latency { color: var(--color-text-secondary); font-size: 11.5px; }
.retry-pill { font-size: 10.5px; font-weight: 700; padding: 1px 7px; border-radius: 8px; background: #fdf0d9; color: #b8802a; }
.audit-pill { font-size: 10.5px; font-weight: 700; padding: 1px 7px; border-radius: 8px; background: #f4ece0; color: #b8802a; }
.log-time { margin-left: auto; color: var(--color-text-secondary); font-size: 11px; white-space: nowrap; }
.expand-caret { color: var(--color-text-secondary); font-size: 12px; }

.log-detail { border-top: 1px solid var(--color-border); padding: 16px 18px; background: #fdfbf7; display: flex; flex-direction: column; gap: 16px; }
.detail-block { }
.detail-title { font-size: 12.5px; font-weight: 700; margin-bottom: 8px; display: flex; align-items: center; gap: 8px; }
.detail-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
@media (max-width: 760px) { .detail-grid { grid-template-columns: 1fr; } }
.kv { display: flex; gap: 8px; font-size: 12px; margin-bottom: 5px; }
.kv span { color: var(--color-text-secondary); min-width: 68px; }
.kv code { word-break: break-all; color: var(--color-text); }
.kv.err strong { color: #c0392b; }
.detail-none { font-size: 12px; color: var(--color-text-secondary); font-style: italic; }
.tool-list { display: flex; gap: 6px; flex-wrap: wrap; }
.tool-chip { background: #eef2f7; color: #4a6fa5; padding: 2px 8px; border-radius: 7px; font-size: 11px; }

.risk-block { background: #fdf6f2; border: 1px solid #f0dcd0; border-radius: 10px; padding: 12px 14px; }
.risk-findings { display: flex; flex-direction: column; gap: 8px; }
.finding { border-left: 3px solid var(--color-border); padding: 6px 10px; background: #fff; border-radius: 0 6px 6px 0; }
.finding.sev-low { border-left-color: #6a9fd8; }
.finding.sev-medium { border-left-color: #e0a92e; }
.finding.sev-high { border-left-color: #d97b3f; }
.finding.sev-critical { border-left-color: #d9534f; }
.finding-head { display: flex; align-items: center; gap: 8px; font-size: 12px; flex-wrap: wrap; }
.sev-dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
.finding-cat { font-size: 10.5px; color: var(--color-text-secondary); background: #f4efe8; padding: 1px 7px; border-radius: 7px; }
.finding-sev { font-size: 10.5px; font-weight: 700; margin-left: auto; }
.finding-match { margin-top: 5px; font-size: 11.5px; color: #a83226; word-break: break-all; background: #fbeceb; padding: 4px 8px; border-radius: 5px; }

.code-block { margin: 0; padding: 10px 12px; background: #2d2a24; color: #e8e0d4; font-family: 'SFMono-Regular', Consolas, monospace; font-size: 11.5px; line-height: 1.6; max-height: 260px; overflow: auto; white-space: pre-wrap; word-break: break-all; border-radius: 8px; }

.pager { display: flex; align-items: center; justify-content: center; gap: 16px; margin-top: 16px; }
.pager-info { font-size: 12.5px; color: var(--color-text-secondary); }

.btn { padding: 8px 16px; border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer; border: 1px solid transparent; transition: all 0.15s; white-space: nowrap; }
.btn:disabled { opacity: 0.5; cursor: not-allowed; }
.btn.sm { padding: 5px 12px; font-size: 12px; }
.btn-primary { background: var(--color-primary); color: #fff; }
.btn-primary:hover:not(:disabled) { background: #b87a3f; }
.btn-danger { background: #fbe4e3; color: #c0392b; border-color: #f0c9c6; }
.btn-danger:hover:not(:disabled) { background: #f6d3d0; }
.btn-ghost { background: transparent; border-color: var(--color-border); color: var(--color-text); }
.btn-ghost:hover:not(:disabled) { border-color: var(--color-primary); color: var(--color-primary); }
.err-tip { color: #d9534f; font-size: 12.5px; margin-bottom: 10px; }
.mini-loading, .mini-empty { color: var(--color-text-secondary); font-size: 13px; padding: 32px; text-align: center; }
</style>
