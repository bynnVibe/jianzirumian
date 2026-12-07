<template>
  <div class="agent-online">
    <!-- ============ 工具条：窗口 + 刷新 ============ -->
    <div class="ao-toolbar">
      <select v-model.number="days" class="input ao-days" @change="load(true)">
        <option :value="7">近 7 天</option>
        <option :value="14">近 14 天</option>
        <option :value="30">近 30 天</option>
      </select>
      <button class="btn btn-outline sm" :disabled="loading" @click="load(true)">刷新</button>
      <span class="ao-note">
        在线模式：后台按 {{ config ? (config.sample_rate * 100).toFixed(0) + '%' : '—' }} 采样率对已结束的 chat Agent 轨迹自动评测（单轮上限 {{ config?.max_per_round ?? '—' }} 条），
        无参考过程指标评分，质量均分回流可观测性并参与告警。列表/总数/聚合共用同一时间窗。共 {{ total }} 条样本，文本已脱敏。
      </span>
    </div>

    <!-- ============ 采样配置（服务端真实口径） ============ -->
    <section class="ao-card">
      <div class="ao-card-head">
        <h3>采样配置</h3>
        <span class="ao-card-sub">展示与执行同一口径；重新启用从当前时间生效，不回扫历史产生费用</span>
      </div>
      <div v-if="config" class="config-row">
        <label class="check-line">
          <input type="checkbox" v-model="cfgForm.enabled" /> 启用在线采样
        </label>
        <label class="field cfg-field">
          <span class="field-label">采样率（0~1）</span>
          <input class="input" type="number" step="0.05" min="0" max="1" v-model.number="cfgForm.sampleRate" />
        </label>
        <label class="field cfg-field">
          <span class="field-label">单轮上限（1~50）</span>
          <input class="input" type="number" min="1" max="50" v-model.number="cfgForm.maxPerRound" />
        </label>
        <span class="cfg-meta">轮询间隔 {{ config.interval_seconds }}s<span v-if="config.since"> · 启用生效自 {{ config.since.slice(0, 16) }}</span></span>
        <button class="btn btn-primary sm" :disabled="savingConfig" @click="saveConfig">{{ savingConfig ? '保存中…' : '保存配置' }}</button>
      </div>
      <div v-else class="mini-loading">加载配置中…</div>
      <p class="cfg-note">在线无人工标准：正确性 / 标准召回等参考类指标记 NA，不声称完成；仅过程与安全类指标可评，不与离线黄金集通过率混算。</p>
    </section>

    <!-- ============ 聚合卡 ============ -->
    <div v-if="agg" class="monitor-metrics">
      <div class="monitor-metric"><span class="mm-value">{{ agg.samples }}</span><span class="mm-label">窗口样本数</span></div>
      <div class="monitor-metric"><span class="mm-value" :class="scoreCls(agg.avg_task_completion)">{{ pct(agg.avg_task_completion) }}</span><span class="mm-label">平均任务完成</span></div>
      <div class="monitor-metric"><span class="mm-value" :class="scoreCls(agg.avg_tool_correctness)">{{ pct(agg.avg_tool_correctness) }}</span><span class="mm-label">平均工具正确</span></div>
      <div class="monitor-metric"><span class="mm-value" :class="scoreCls(agg.avg_step_efficiency)">{{ pct(agg.avg_step_efficiency) }}</span><span class="mm-label">平均步骤效率</span></div>
      <div class="monitor-metric"><span class="mm-value" :class="scoreCls(agg.avg_trajectory_judge)">{{ pct(agg.avg_trajectory_judge) }}</span><span class="mm-label">平均轨迹评分</span></div>
      <div class="monitor-metric"><span class="mm-value" :class="agg.low_count ? 'bad' : ''">{{ agg.low_count }}</span><span class="mm-label">低分样本（&lt;60%）</span></div>
    </div>

    <p v-if="errorMsg" class="inline-error">{{ errorMsg }}</p>

    <!-- ============ 手动单 trace 评测入口 ============ -->
    <section class="ao-card">
      <div class="ao-card-head">
        <h3>手动 trace 评测</h3>
        <span class="ao-card-sub">粘贴一条 Agent trace ID，可附期望工具序列做轨迹匹配（无参考六指标始终评估）</span>
      </div>
      <div class="manual-form">
        <label class="field span-2">
          <span class="field-label">Trace ID <em>*</em></span>
          <input class="input" v-model.trim="manualForm.traceId" placeholder="如：trc_xxxxxxxx（可观测性 → Agent 轨迹列表复制）" />
        </label>
        <label class="field span-2">
          <span class="field-label">期望工具序列（逗号分隔，有序；留空=不校验匹配）</span>
          <input class="input" v-model.trim="manualForm.tools" placeholder="如：search_knowledge, web_search" />
        </label>
        <label class="field">
          <span class="field-label">匹配模式</span>
          <select class="input" v-model="manualForm.matchMode">
            <option v-for="m in MATCH_MODES" :key="m.key" :value="m.key">{{ m.label }}</option>
          </select>
        </label>
        <label class="field ao-args-field">
          <span class="field-label">参数匹配</span>
          <span class="ao-args"><input type="checkbox" v-model="manualForm.argsMatch" /> 比较调用参数</span>
        </label>
        <div class="manual-foot">
          <button class="btn btn-primary sm" :disabled="evaluating || !manualForm.traceId" @click="doEvaluate">
            {{ evaluating ? '评测中…' : '评测该 trace' }}
          </button>
        </div>
      </div>

      <div v-if="manualResult" class="manual-result">
        <div class="mr-head">
          <span class="mr-title">评测结果</span>
          <span class="mono-id">{{ shortId(manualResult.trace_id) }}</span>
          <span v-if="manualResult.trajectory_match != null" class="chip match" :class="manualResult.trajectory_match ? 'ok' : 'bad'">
            {{ manualResult.trajectory_match ? '匹配通过' : '匹配失败' }}
          </span>
          <span class="status-pill sm" :class="manualResult.status === 'ok' ? 'finished' : 'failed'">{{ manualResult.status === 'ok' ? '成功' : '错误' }}</span>
        </div>
        <div class="rc-scores">
          <span v-for="m in METRICS" :key="m.key" class="rc-score" :title="m.layer">
            <em>{{ m.label }}</em>
            <b :class="scoreCls(manualResult[m.key])">{{ pct(manualResult[m.key]) }}</b>
          </span>
        </div>
        <ul v-if="reasonLines(manualResult).length" class="reason-list">
          <li v-for="(r, i) in reasonLines(manualResult)" :key="i"><b>{{ r.label }}：</b>{{ r.text }}</li>
        </ul>
      </div>
    </section>

    <!-- ============ 在线评测明细 ============ -->
    <div v-if="loading && !items.length" class="mini-loading">加载在线 Agent 评测中…</div>
    <div v-else-if="!items.length" class="empty-block">
      <p>暂无在线 Agent 评测样本。发起 Agent 对话后后台会自动采样评测，稍后刷新即可查看；也可用上方手动入口评测指定 trace。</p>
    </div>
    <table v-else class="data-table ao-table">
      <thead>
        <tr>
          <th>时间</th><th>Trace</th><th style="width:30%">输入（脱敏）</th>
          <th>任务完成</th><th>工具正确</th><th>步骤效率</th><th>轨迹评分</th><th>门禁</th><th>状态</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="row in items" :key="row.id">
          <tr class="ao-row" @click="toggleExpand(row.id)">
            <td class="cell-time"><span class="exp-caret" :class="{ open: expanded.has(row.id) }">▸</span>{{ row.created_at }}</td>
            <td><span class="mono-id">{{ shortId(row.trace_id) }}</span></td>
            <td class="q-cell">{{ row.input || '(空)' }}</td>
            <td><span class="score" :class="scoreCls(row.task_completion)">{{ pct(row.task_completion) }}</span></td>
            <td><span class="score" :class="scoreCls(row.tool_correctness)">{{ pct(row.tool_correctness) }}</span></td>
            <td><span class="score" :class="scoreCls(row.step_efficiency)">{{ pct(row.step_efficiency) }}</span></td>
            <td><span class="score" :class="scoreCls(row.trajectory_judge)">{{ pct(row.trajectory_judge) }}</span></td>
            <td><span v-if="row.gate" class="gate-chip" :class="gateCls(row.gate.verdict)">{{ row.gate.verdict }}</span><span v-else class="muted">—</span></td>
            <td><span class="status-pill sm" :class="row.status === 'ok' ? 'finished' : 'failed'">{{ row.status === 'ok' ? '成功' : '跳过/错误' }}</span></td>
          </tr>
          <tr v-if="expanded.has(row.id)" class="expand-row">
            <td colspan="9">
              <div class="expand-inner">
                <div class="d-block">
                  <span class="d-title">工具序列（{{ (row.tools_called || []).length }}）</span>
                  <div v-if="row.tools_called && row.tools_called.length" class="tool-seq">
                    <span v-for="(t, i) in row.tools_called" :key="i" class="tool-chip" :class="{ err: t.status === 'error' }" :title="toolArgs(t)">
                      {{ i + 1 }}. {{ t.name }}
                    </span>
                  </div>
                  <span v-else class="muted">无工具调用</span>
                </div>
                <div class="d-block">
                  <span class="d-title">回答摘要（脱敏）</span>
                  <div class="answer-box">{{ row.answer || '(空)' }}</div>
                </div>
                <div v-if="row.metrics && row.metrics.length" class="d-block">
                  <span class="d-title">动态指标（自动分 + 人工校准双口径；NA=在线不可评）</span>
                  <table class="metric-table">
                    <thead><tr><th>指标</th><th>自动分</th><th>校准分</th><th>状态</th><th style="width:52px"></th></tr></thead>
                    <tbody>
                      <tr v-for="m in row.metrics" :key="m.metric">
                        <td :title="m.detail?.reason || ''">{{ metricLabel(m.metric) }}</td>
                        <td><span class="score" :class="scoreCls(m.score)">{{ fmtScore(m.score) }}</span></td>
                        <td>
                          <span class="score" :class="scoreCls(m.calibrated_score)">{{ fmtScore(m.calibrated_score) }}</span>
                          <span v-if="m.reviewed" class="reviewed-mark" :title="m.review_reason">人工</span>
                        </td>
                        <td><span class="state-chip" :class="'ms-' + m.state">{{ m.state }}</span></td>
                        <td><button v-if="m.state === 'OK'" class="btn btn-ghost xs" @click="openReview(row, m)">复核</button></td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <div v-if="row.evidence && row.evidence.length" class="d-block">
                  <span class="d-title">结构化证据（受限/完整标识）</span>
                  <details v-for="ev in row.evidence" :key="ev.id" class="evidence-item">
                    <summary>{{ ev.kind }}<span v-if="ev.truncated" class="trunc-mark">受限 · 已裁剪</span><span v-else class="full-mark">完整</span></summary>
                    <pre class="evidence-json">{{ JSON.stringify(ev.payload, null, 2) }}</pre>
                  </details>
                </div>
                <div v-if="row.reviews && row.reviews.length" class="d-block">
                  <span class="d-title">人工复核记录（追加式，不覆盖首次结果）</span>
                  <div v-for="rv in row.reviews" :key="rv.id" class="review-line">
                    <b>{{ metricLabel(rv.metric) }}</b> {{ fmtScore(rv.old_score) }} → {{ fmtScore(rv.new_score) }}
                    <span class="muted">· {{ rv.reviewer }} · {{ rv.created_at }}</span>
                    <div class="review-reason">{{ rv.reason }}</div>
                  </div>
                </div>
                <div class="d-block">
                  <span class="d-title">兼容六指标（旧固定列）</span>
                  <div class="rc-scores">
                    <span v-for="m in METRICS" :key="m.key" class="rc-score" :title="m.layer">
                      <em>{{ m.label }}</em>
                      <b :class="scoreCls(row[m.key])">{{ pct(row[m.key]) }}</b>
                    </span>
                  </div>
                </div>
                <div v-if="reasonLines(row).length" class="d-block">
                  <span class="d-title">评分理由</span>
                  <ul class="reason-list">
                    <li v-for="(r, i) in reasonLines(row)" :key="i"><b>{{ r.label }}：</b>{{ r.text }}</li>
                  </ul>
                </div>
                <div class="d-block">
                  <button class="btn btn-ghost xs" @click="prefillManual(row)">用此 trace 做手动评测（附期望）</button>
                </div>
              </div>
            </td>
          </tr>
        </template>
      </tbody>
    </table>

    <div v-if="total > items.length || offset > 0" class="ao-pager">
      <button class="btn btn-outline sm" :disabled="offset <= 0 || loading" @click="page(-1)">上一页</button>
      <span class="ao-page-text">{{ offset + 1 }}–{{ Math.min(offset + items.length, total) }} / {{ total }}</span>
      <button class="btn btn-outline sm" :disabled="offset + items.length >= total || loading" @click="page(1)">下一页</button>
    </div>

    <!-- ============ 人工复核弹窗 ============ -->
    <div v-if="reviewModal.open" class="modal-overlay" @click.self="reviewModal.open = false">
      <div class="modal-box">
        <h3 class="modal-title">人工复核 · {{ metricLabel(reviewModal.metric) }}</h3>
        <p class="modal-sub">自动分 {{ fmtScore(reviewModal.oldScore) }}。复核为追加记录，不覆盖首次在线结果；缺测/错误指标不可改分。</p>
        <label class="field">
          <span class="field-label">校准分（0~1）<em>*</em></span>
          <input class="input" type="number" step="0.01" min="0" max="1" v-model.number="reviewModal.score" />
        </label>
        <label class="field">
          <span class="field-label">理由 <em>*</em></span>
          <textarea class="input textarea" v-model="reviewModal.reason" rows="3"></textarea>
        </label>
        <p v-if="reviewModal.error" class="inline-error">{{ reviewModal.error }}</p>
        <div class="modal-actions">
          <button class="btn btn-outline" @click="reviewModal.open = false">取消</button>
          <button class="btn btn-primary" :disabled="reviewSaving" @click="submitReview">{{ reviewSaving ? '提交中…' : '提交复核' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import {
  getAgentOnlineEval, evaluateAgentTrace, getAgentOnlineConfig, updateAgentOnlineConfig,
  addAgentReview, getAgentMetricRegistry,
} from '@/api'

const MATCH_MODES = [
  { key: 'superset', label: '超集（实际⊇期望）' },
  { key: 'strict', label: '严格（有序相等）' },
  { key: 'unordered', label: '无序（多重集相等）' },
  { key: 'subset', label: '子集（实际⊆期望）' },
]
const METRICS = [
  { key: 'task_completion', label: '任务完成', layer: '执行层 TaskCompletion' },
  { key: 'step_efficiency', label: '步骤效率', layer: '执行层 StepEfficiency' },
  { key: 'tool_correctness', label: '工具正确', layer: '动作层 ToolCorrectness' },
  { key: 'argument_correctness', label: '参数正确', layer: '动作层 ArgumentCorrectness' },
  { key: 'plan_quality', label: '规划质量', layer: '推理层 PlanQuality' },
  { key: 'plan_adherence', label: '规划遵循', layer: '推理层 PlanAdherence' },
  { key: 'trajectory_judge', label: '轨迹评分', layer: 'AgentEvals 整体轨迹 judge' },
]
const PAGE_SIZE = 50

const days = ref(7)
const agg = ref(null)
const items = ref([])
const total = ref(0)
const offset = ref(0)
const loading = ref(false)
const errorMsg = ref('')
const expanded = ref(new Set())

const config = ref(null)
const cfgForm = reactive({ enabled: true, sampleRate: 0.1, maxPerRound: 5 })
const savingConfig = ref(false)
const registry = ref({})
const reviewModal = reactive({ open: false, ownerId: '', metric: '', oldScore: null, score: null, reason: '', error: '' })
const reviewSaving = ref(false)

const manualForm = reactive({ traceId: '', tools: '', matchMode: 'superset', argsMatch: false })
const manualResult = ref(null)
const evaluating = ref(false)

onMounted(async () => {
  load(true)
  try {
    const [cfgRes, regRes] = await Promise.all([getAgentOnlineConfig(), getAgentMetricRegistry()])
    config.value = cfgRes.data.config || null
    if (config.value) {
      cfgForm.enabled = !!config.value.enabled
      cfgForm.sampleRate = config.value.sample_rate
      cfgForm.maxPerRound = config.value.max_per_round
    }
    registry.value = regRes.data.registry || {}
  } catch (e) { errorMsg.value = errMsg(e, '加载采样配置失败') }
})

async function saveConfig() {
  savingConfig.value = true
  errorMsg.value = ''
  try {
    const res = await updateAgentOnlineConfig({
      enabled: cfgForm.enabled, sampleRate: cfgForm.sampleRate, maxPerRound: cfgForm.maxPerRound,
    })
    config.value = res.data.config || null
  } catch (e) { errorMsg.value = errMsg(e, '保存配置失败') }
  finally { savingConfig.value = false }
}

function metricLabel(key) { return registry.value[key]?.label || key }
function fmtScore(v) { return v == null ? '—' : Number(v).toFixed(2) }
function gateCls(v) { return { PASS: 'good', FAIL: 'bad', INCONCLUSIVE: 'mid' }[v] || 'na' }

function openReview(row, m) {
  Object.assign(reviewModal, { open: true, ownerId: row.id, metric: m.metric,
    oldScore: m.score, score: m.calibrated_score ?? m.score, reason: '', error: '' })
}
async function submitReview() {
  reviewSaving.value = true
  reviewModal.error = ''
  try {
    await addAgentReview({ ownerKind: 'agent_online', ownerId: reviewModal.ownerId,
      metric: reviewModal.metric, newScore: reviewModal.score, reason: reviewModal.reason })
    reviewModal.open = false
    await load()
  } catch (e) { reviewModal.error = errMsg(e, '复核提交失败') }
  finally { reviewSaving.value = false }
}

function errMsg(e, fallback) {
  return e?.response?.data?.message || e?.response?.data?.detail || e?.message || fallback
}

async function load(reset = false) {
  if (reset) { offset.value = 0; expanded.value = new Set() }
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await getAgentOnlineEval(days.value, PAGE_SIZE, offset.value)
    agg.value = res.data.aggregate || null
    items.value = res.data.items || []
    total.value = res.data.total || 0
  } catch (e) {
    errorMsg.value = errMsg(e, '加载在线 Agent 评测失败')
  } finally {
    loading.value = false
  }
}

function page(dir) {
  const next = offset.value + dir * PAGE_SIZE
  if (next < 0 || next >= total.value) return
  offset.value = next
  load()
}

function toggleExpand(id) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function prefillManual(row) {
  manualForm.traceId = row.trace_id || ''
  manualResult.value = null
  errorMsg.value = ''
}

async function doEvaluate() {
  evaluating.value = true
  errorMsg.value = ''
  manualResult.value = null
  try {
    const tools = manualForm.tools.split(/[,，]/).map((s) => s.trim()).filter(Boolean)
    const res = await evaluateAgentTrace(manualForm.traceId, {
      expectedTools: tools.length ? tools : undefined,
      matchMode: manualForm.matchMode,
      argsMatch: manualForm.argsMatch,
    })
    manualResult.value = res.data
    await load(true)
  } catch (e) {
    errorMsg.value = errMsg(e, '手动 trace 评测失败')
  } finally {
    evaluating.value = false
  }
}

function toolArgs(t) { return t?.args ? JSON.stringify(t.args) : '' }
function shortId(id) { return id ? String(id).slice(0, 12) : '' }

function reasonLines(row) {
  const md = row?.metric_details || {}
  const out = []
  if (md.task_completion?.reason) out.push({ label: '任务完成', text: md.task_completion.reason })
  if (md.trajectory_judge?.reason) out.push({ label: '轨迹评分', text: md.trajectory_judge.reason })
  if (md.plan?.plan_quality_reason) out.push({ label: '规划质量', text: md.plan.plan_quality_reason })
  if (md.plan?.plan_adherence_reason) out.push({ label: '规划遵循', text: md.plan.plan_adherence_reason })
  if (md.plan?.basis === 'no_plan_default') out.push({ label: '规划', text: '轨迹无 plan 步骤，按 DeepEval 默认记 1' })
  if (md.step_efficiency?.duplicate_penalty != null) out.push({ label: '步骤效率', text: `重复调用惩罚系数 ${md.step_efficiency.duplicate_penalty}` })
  return out
}

function pct(v) { return v == null ? '—' : (v * 100).toFixed(0) + '%' }
function scoreCls(v) {
  if (v == null) return 'na'
  if (v >= 0.8) return 'good'
  if (v >= 0.5) return 'mid'
  return 'low'
}
</script>

<style scoped>
.agent-online { display: flex; flex-direction: column; gap: 14px; }
.ao-toolbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.ao-days { width: 130px; flex: none; }
.ao-note { font-size: 12px; color: var(--color-text-secondary); line-height: 1.55; flex: 1; min-width: 240px; }

.inline-error { background: #fdecea; border: 1px solid #f5c6c0; color: #c0392b; font-size: 12.5px; padding: 9px 13px; border-radius: 10px; }
.mini-loading { padding: 26px; text-align: center; color: var(--color-text-secondary); font-size: 12.5px; }
.empty-block { border: 1px dashed var(--color-border); border-radius: 14px; padding: 36px 16px; text-align: center; color: var(--color-text-secondary); font-size: 12.5px; line-height: 1.6; background: rgba(255,255,255,0.5); }
.muted { color: #b9ad9e; }
.mono-id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; color: var(--color-text-secondary); }

.monitor-metrics { display: flex; gap: 8px; flex-wrap: wrap; }
.monitor-metric { background: #faf7f2; border-radius: 9px; padding: 8px 12px; min-width: 84px; display: flex; flex-direction: column; align-items: center; gap: 1px; }
.mm-value { font-size: 15px; font-weight: 700; font-variant-numeric: tabular-nums; }
.mm-value.bad, .mm-value.low { color: #c0392b; }
.mm-value.good { color: #2e7d46; }
.mm-value.mid { color: #b5822a; }
.mm-value.na { color: var(--color-text-secondary); }
.mm-label { font-size: 10.5px; color: var(--color-text-secondary); }

.ao-card { background: #fff; border: 1px solid var(--color-border); border-radius: 14px; padding: 16px 18px; }
.ao-card-head { display: flex; align-items: baseline; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
.ao-card-head h3 { font-size: 14px; font-weight: 700; margin: 0; }
.ao-card-sub { font-size: 11.5px; color: var(--color-text-secondary); }
.manual-form { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field.span-2 { grid-column: span 2; }
.field-label { font-size: 11.5px; font-weight: 600; color: var(--color-text-secondary); }
.field-label em { color: #c0392b; font-style: normal; }
.ao-args-field { justify-content: flex-start; }
.ao-args { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; cursor: pointer; color: var(--color-text); padding: 9px 0; }
.ao-args input { accent-color: var(--color-primary); }
.manual-foot { grid-column: span 2; display: flex; justify-content: flex-end; }

.manual-result { margin-top: 14px; padding-top: 14px; border-top: 1px dashed var(--color-border); display: flex; flex-direction: column; gap: 10px; }
.mr-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mr-title { font-size: 13px; font-weight: 700; }
.chip.match { font-size: 11px; font-weight: 600; padding: 2px 9px; border-radius: 6px; white-space: nowrap; }
.chip.match.ok { background: #e6f4ea; color: #2e7d46; }
.chip.match.bad { background: #fdecea; color: #c0392b; }

.data-table { width: 100%; border-collapse: collapse; font-size: 12.5px; background: #fff; border: 1px solid var(--color-border); border-radius: 12px; overflow: hidden; }
.data-table th, .data-table td { padding: 9px 10px; text-align: left; border-bottom: 1px solid var(--color-border); vertical-align: top; }
.data-table th { font-weight: 600; color: var(--color-text-secondary); white-space: nowrap; background: rgba(0,0,0,0.03); }
.data-table tbody tr:last-child td { border-bottom: none; }
.ao-row { cursor: pointer; }
.ao-row:hover { background: #fdfaf5; }
.q-cell { line-height: 1.5; }
.cell-time { white-space: nowrap; color: var(--color-text-secondary); }
.exp-caret { display: inline-block; margin-right: 5px; color: var(--color-primary); transition: transform 0.15s; font-size: 11px; }
.exp-caret.open { transform: rotate(90deg); }
.expand-row td { background: #fbf8f3; padding: 0; }
.expand-inner { display: flex; flex-direction: column; gap: 12px; padding: 14px 16px; }
.d-block { display: flex; flex-direction: column; gap: 6px; }
.d-title { font-size: 11px; font-weight: 700; color: var(--color-text-secondary); }
.tool-seq { display: flex; flex-wrap: wrap; gap: 4px; }
.tool-chip { background: #e3edfd; color: #1d4ed8; font-size: 11px; font-weight: 600; padding: 2px 9px; border-radius: 6px; }
.tool-chip.err { background: #fdecea; color: #c0392b; }
.answer-box { background: #fff; border: 1px solid var(--color-border); border-radius: 8px; padding: 9px 11px; font-size: 12.5px; line-height: 1.6; white-space: pre-wrap; max-height: 200px; overflow-y: auto; }
.reason-list { margin: 0; padding-left: 16px; display: flex; flex-direction: column; gap: 4px; font-size: 12px; line-height: 1.55; }

.rc-scores { display: flex; gap: 10px; flex-wrap: wrap; }
.rc-score { display: inline-flex; align-items: center; gap: 4px; font-size: 11.5px; }
.rc-score em { font-style: normal; color: var(--color-text-secondary); }
.rc-score b { font-variant-numeric: tabular-nums; }
.rc-score b.good { color: #2e7d46; }
.rc-score b.mid { color: #b5822a; }
.rc-score b.low { color: #c0392b; }
.rc-score b.na { color: var(--color-text-secondary); font-weight: 500; }
.score { font-weight: 700; font-variant-numeric: tabular-nums; }
.score.good { color: #2e7d46; }
.score.mid { color: #b5822a; }
.score.low { color: #c0392b; }
.score.na { color: var(--color-text-secondary); font-weight: 500; }
.status-pill { font-size: 11px; font-weight: 700; padding: 3px 10px; border-radius: 20px; white-space: nowrap; background: #ede6dc; color: var(--color-text-secondary); }
.status-pill.sm { padding: 2px 8px; }
.status-pill.finished { background: #e6f4ea; color: #2e7d46; }
.status-pill.failed { background: #fdecea; color: #c0392b; }

.ao-pager { display: flex; align-items: center; justify-content: center; gap: 12px; }
.ao-page-text { font-size: 12px; color: var(--color-text-secondary); font-variant-numeric: tabular-nums; }

/* ---- 采样配置 ---- */
.config-row { display: flex; align-items: flex-end; gap: 14px; flex-wrap: wrap; }
.check-line { display: inline-flex; align-items: center; gap: 5px; font-size: 12.5px; cursor: pointer; padding-bottom: 9px; }
.check-line input { accent-color: var(--color-primary); }
.cfg-field { width: 130px; }
.cfg-meta { font-size: 11.5px; color: var(--color-text-secondary); padding-bottom: 9px; }
.cfg-note { margin: 10px 0 0; font-size: 11.5px; color: var(--color-text-secondary); line-height: 1.55; }

/* ---- 门禁 / 动态指标 / 证据 / 复核 ---- */
.gate-chip { font-size: 11px; font-weight: 700; padding: 2px 9px; border-radius: 6px; white-space: nowrap; }
.gate-chip.good { background: #e6f4ea; color: #2e7d46; }
.gate-chip.bad { background: #fdecea; color: #c0392b; }
.gate-chip.mid { background: #fdf0d8; color: #b5822a; }
.gate-chip.na { background: #ede6dc; color: var(--color-text-secondary); }
.metric-table { width: 100%; border-collapse: collapse; font-size: 12px; background: #fff; border: 1px solid var(--color-border); border-radius: 8px; }
.metric-table th, .metric-table td { padding: 5px 8px; text-align: left; border-bottom: 1px solid var(--color-border); }
.metric-table th { font-weight: 600; color: var(--color-text-secondary); font-size: 11px; background: rgba(0,0,0,0.02); }
.metric-table tbody tr:last-child td { border-bottom: none; }
.state-chip { font-size: 10.5px; font-weight: 700; padding: 1px 7px; border-radius: 6px; background: #ede6dc; color: var(--color-text-secondary); }
.state-chip.ms-OK { background: #e6f4ea; color: #2e7d46; }
.state-chip.ms-NA { background: #f0e7da; color: #8a6d4b; }
.state-chip.ms-ERROR, .state-chip.ms-MISSING_INPUT { background: #fdecea; color: #c0392b; }
.reviewed-mark { font-size: 10px; background: #e3edfd; color: #1d4ed8; border-radius: 5px; padding: 0 5px; margin-left: 4px; }
.evidence-item { border: 1px solid var(--color-border); border-radius: 8px; padding: 6px 10px; font-size: 12px; background: #fff; }
.evidence-item summary { cursor: pointer; font-weight: 600; color: var(--color-text-secondary); }
.trunc-mark { font-size: 10px; background: #fdf0d8; color: #b5822a; border-radius: 5px; padding: 0 5px; margin-left: 6px; }
.full-mark { font-size: 10px; background: #e6f4ea; color: #2e7d46; border-radius: 5px; padding: 0 5px; margin-left: 6px; }
.evidence-json { margin: 6px 0 0; font-size: 11px; line-height: 1.5; max-height: 240px; overflow: auto; background: #faf7f2; border-radius: 6px; padding: 8px; white-space: pre-wrap; word-break: break-all; }
.review-line { font-size: 12px; line-height: 1.55; border-left: 3px solid #e3edfd; padding-left: 9px; }
.review-reason { color: var(--color-text-secondary); font-size: 11.5px; }

/* ---- 复核弹窗 ---- */
.modal-overlay { position: fixed; inset: 0; background: rgba(45,42,36,0.4); display: flex; align-items: center; justify-content: center; z-index: 110; }
.modal-box { width: 440px; max-width: 92vw; background: #fff; border-radius: 16px; padding: 22px 24px; box-shadow: 0 16px 48px rgba(0,0,0,0.2); display: flex; flex-direction: column; gap: 12px; }
.modal-title { font-size: 16px; font-weight: 700; margin: 0; }
.modal-sub { margin: -4px 0 0; font-size: 12px; color: var(--color-text-secondary); line-height: 1.55; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 4px; }
.textarea { resize: vertical; line-height: 1.55; }

.input { width: 100%; padding: 9px 11px; font-size: 13px; border: 1px solid var(--color-border); border-radius: 9px; background: #fffdfa; color: var(--color-text); outline: none; font-family: inherit; box-sizing: border-box; }
.input:focus { border-color: var(--color-primary); background: #fff; }
select.input { appearance: auto; background: #fff; }

.btn { display: inline-flex; align-items: center; gap: 6px; border: 1px solid transparent; cursor: pointer; border-radius: 9px; font-weight: 600; font-size: 13px; padding: 9px 16px; transition: all 0.16s; font-family: inherit; }
.btn.sm { padding: 6px 12px; font-size: 12.5px; }
.btn.xs { padding: 4px 10px; font-size: 11.5px; }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
.btn-primary { background: linear-gradient(135deg, #c98a4b, #d9a76a); color: #fff; }
.btn-primary:hover:not(:disabled) { background: linear-gradient(135deg, #b0763c, #cf9a55); }
.btn-outline { background: #fff; border-color: var(--color-border); color: var(--color-text-secondary); }
.btn-outline:hover:not(:disabled) { border-color: var(--color-primary); color: var(--color-primary); }
.btn-ghost { background: transparent; color: var(--color-text-secondary); }
.btn-ghost:hover:not(:disabled) { background: #f3ece2; color: var(--color-primary); }

@media (max-width: 768px) {
  .manual-form { grid-template-columns: 1fr; }
  .field.span-2, .manual-foot { grid-column: span 1; }
}
</style>