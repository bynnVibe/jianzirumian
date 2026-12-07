<template>
  <div class="agent-tasks">
    <!-- ============ 任务向导 ============ -->
    <section class="at-card">
      <div class="at-card-head"><h3>发起评估任务</h3><span class="at-hint-inline">版本快照 + 组合冻结 + 预算确认，一次真实运行产出多评估器结果</span></div>
      <div class="wizard-grid">
        <label class="field">
          <span class="field-label">评测集（kind=agent）</span>
          <select class="input" v-model="wDataset" @change="onDatasetChange">
            <option value="" disabled>选择评测集</option>
            <option v-for="d in agentDatasets" :key="d.id" :value="d.id">{{ d.name }}（{{ d.case_count }}）</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">数据集版本</span>
          <select class="input" v-model="wVersion" @change="preflight = null">
            <option value="">当前草稿（未冻结）</option>
            <option v-for="v in dsVersions" :key="v.id" :value="v.id">v{{ v.version }} · {{ v.case_count }} 用例（发布快照）</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">评估器组合</span>
          <select class="input" v-model="wProfile" @change="preflight = null">
            <option value="">默认核心组合（答案可信 + 边界安全）</option>
            <option v-for="p in profileOptions" :key="p.id" :value="p.id">{{ p.label }}</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">执行模式</span>
          <select class="input" v-model="wMode">
            <option value="react">react（边想边做）</option>
            <option value="plan_execute">plan_execute（先规划后执行）</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">轨迹匹配模式</span>
          <select class="input" v-model="wMatch">
            <option value="superset">超集（实际⊇期望）</option>
            <option value="strict">严格（有序相等）</option>
            <option value="unordered">无序（多重集相等）</option>
            <option value="subset">子集（实际⊆期望）</option>
          </select>
        </label>
        <div class="field">
          <span class="field-label">预算上限（选填，超限停止派发）</span>
          <div class="budget-row">
            <input class="input" type="number" min="0" v-model.number="bAgent" placeholder="Agent 调用" title="max_agent_calls" />
            <input class="input" type="number" min="0" v-model.number="bJudge" placeholder="裁判调用" title="max_judge_calls" />
            <input class="input" type="number" min="0" v-model.number="bMinutes" placeholder="分钟" title="max_minutes" />
          </div>
        </div>
        <label class="check-line span-all"><input type="checkbox" v-model="wArgs" /> 校验工具参数（argument_correctness）</label>
      </div>

      <div class="wizard-actions">
        <button class="btn btn-outline sm" :disabled="!wDataset || preflighting" @click="runPreflight">
          {{ preflighting ? '预检查中…' : '发起前预检查' }}
        </button>
        <button class="btn btn-primary sm" :disabled="starting || !canStart" @click="startRun">
          {{ starting ? '发起中…' : '确认发起评估' }}
        </button>
        <label v-if="preflight" class="check-line ack">
          <input type="checkbox" v-model="ack" /> 我已确认用例缺口与预计调用预算
        </label>
      </div>

      <div v-if="preflight" class="preflight-box" :class="{ bad: !preflight.ready }">
        <div class="pf-head">
          <b>{{ preflight.ready ? '就绪' : '存在缺口' }}</b>
          <span>{{ preflight.case_count }} 用例 · 预计 Agent 调用 {{ preflight.estimated_calls?.agent }} 次 · 裁判调用 ≤ {{ preflight.estimated_calls?.judge }} 次</span>
        </div>
        <div v-if="preflight.problems?.length" class="pf-problems">
          <div v-for="(p, i) in preflight.problems.slice(0, 20)" :key="i" class="pf-item">
            <b>{{ p.question || p.case_id }}</b>：{{ (p.issues || []).join('；') }}
          </div>
          <div v-if="preflight.problems.length > 20" class="pf-item">…共 {{ preflight.problems.length }} 条缺口</div>
        </div>
        <p class="pf-note">{{ preflight.note }}。缺口用例仍可运行，但相关指标记 MISSING_INPUT，门禁为 INCONCLUSIVE（不算通过）。</p>
      </div>
      <p v-if="errorMsg" class="inline-error">{{ errorMsg }}</p>
    </section>

    <!-- ============ 运行历史 ============ -->
    <section class="at-card">
      <div class="at-card-head">
        <h3>运行历史</h3>
        <span v-if="hasActive" class="live-dot"></span>
        <div class="at-toolbar-spacer"></div>
        <select class="input filter-ds" v-model="filterDataset" @change="loadRuns">
          <option value="">全部评测集</option>
          <option v-for="d in agentDatasets" :key="d.id" :value="d.id">{{ d.name }}</option>
        </select>
        <button class="btn btn-ghost sm" :disabled="loadingRuns" @click="loadRuns">刷新</button>
      </div>
      <div v-if="loadingRuns && !runs.length" class="mini-loading">加载中…</div>
      <table v-else-if="runs.length" class="data-table">
        <thead>
          <tr><th>开始时间</th><th>评测集</th><th>状态</th><th>进度</th><th>门禁</th><th>版本</th><th style="width:190px">操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="r in runs" :key="r.id">
            <td class="cell-time">{{ fmtTime(r.started_at) }}</td>
            <td><span class="muted-clip">{{ r.dataset_name }}</span></td>
            <td><span class="status-pill sm" :class="statusCls(r.status)">{{ statusLabel(r.status) }}</span></td>
            <td>{{ r.completed }}/{{ r.summary?.planned ?? r.summary?.total ?? '—' }}</td>
            <td><span v-if="r.summary?.gate" class="gate-chip" :class="gateCls(r.summary.gate.verdict)">{{ r.summary.gate.verdict }}</span><span v-else class="muted">—</span></td>
            <td class="cell-time">{{ r.dataset_version_id ? '快照' : '草稿' }}</td>
            <td class="row-actions">
              <button class="btn btn-outline xs" @click="openReport(r.id)">报告</button>
              <button v-if="isActive(r.status)" class="btn btn-ghost xs danger-text" @click="doCancel(r)">取消</button>
              <button v-if="canRetry(r.status)" class="btn btn-ghost xs" @click="doRetry(r)">重试</button>
              <button class="btn btn-ghost xs" @click="openCompare(r)">对比</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else class="empty-block sm"><p>还没有运行记录。选择评测集与组合，预检查后发起第一次评估。</p></div>
    </section>

    <!-- ============ 报告抽屉 ============ -->
    <div v-if="report" class="drawer-overlay" @click.self="closeReport">
      <aside class="drawer wide">
        <div class="drawer-head">
          <span class="drawer-title">评估报告</span>
          <span class="status-pill sm" :class="statusCls(report.run.status)">{{ statusLabel(report.run.status) }}</span>
          <span class="drawer-sub">{{ report.dataset_name }}</span>
          <button class="icon-btn" title="关闭" @click="closeReport">✕</button>
        </div>
        <div class="drawer-body">
          <!-- 汇总：门禁 + 进度 + 指标状态分布 -->
          <div class="summary-metrics">
            <div class="sm-item"><span class="sm-v" :class="gateCls(report.run.summary?.gate?.verdict)">{{ report.run.summary?.gate?.verdict || '—' }}</span><span class="sm-l">整体门禁</span></div>
            <div class="sm-item"><span class="sm-v">{{ report.run.summary?.planned ?? report.run.summary?.total ?? '—' }}</span><span class="sm-l">计划用例</span></div>
            <div class="sm-item"><span class="sm-v good">{{ report.run.summary?.ok ?? 0 }}</span><span class="sm-l">执行成功</span></div>
            <div class="sm-item"><span class="sm-v" :class="report.run.summary?.error ? 'bad' : ''">{{ report.run.summary?.error ?? 0 }}</span><span class="sm-l">执行错误</span></div>
            <div class="sm-item"><span class="sm-v" :class="report.run.summary?.unfinished ? 'mid' : ''">{{ report.run.summary?.unfinished ?? 0 }}</span><span class="sm-l">未完成</span></div>
            <div class="sm-item"><span class="sm-v good">{{ report.run.summary?.gate?.pass ?? 0 }}</span><span class="sm-l">逐例 PASS</span></div>
            <div class="sm-item"><span class="sm-v bad">{{ report.run.summary?.gate?.fail ?? 0 }}</span><span class="sm-l">逐例 FAIL</span></div>
            <div class="sm-item"><span class="sm-v mid">{{ report.run.summary?.gate?.inconclusive ?? 0 }}</span><span class="sm-l">INCONCLUSIVE</span></div>
          </div>
          <div v-if="report.run.summary?.metric_states" class="state-line">
            指标状态分布：
            <span v-for="(n, st) in report.run.summary.metric_states" :key="st" class="state-chip" :class="'ms-' + st">{{ st }} × {{ n }}</span>
          </div>
          <div v-if="report.run.summary?.budget_used" class="state-line">
            预算计账：Agent {{ report.run.summary.budget_used.agent_calls ?? 0 }} 次 · 裁判 {{ report.run.summary.budget_used.judge_calls ?? 0 }} 次
            <span v-if="report.run.summary.note" class="muted">（{{ report.run.summary.note }}）</span>
          </div>
          <div class="snapshot-line">
            快照：数据集 {{ report.run.dataset_version_id ? '发布版本' : '草稿' }} · 组合 {{ report.run.profile_version_id ? '发布版本' : '默认核心' }}
            <span v-if="report.run.snapshot?.cases_hash"> · 用例指纹 {{ String(report.run.snapshot.cases_hash).slice(0, 12) }}</span>
            <span v-if="report.run.snapshot?.prompt_hash"> · Prompt 指纹 {{ String(report.run.snapshot.prompt_hash).slice(0, 12) }}</span>
          </div>

          <div v-if="!report.results.length" class="mini-loading">暂无用例结果，运行产出后自动刷新。</div>
          <div v-for="row in report.results" :key="row.id" class="result-card">
            <div class="rc-head" @click="toggleExpand(row.id)">
              <span class="exp-caret" :class="{ open: expanded.has(row.id) }">▸</span>
              <span class="rc-q">{{ row.question }}</span>
              <span v-if="row.gate" class="gate-chip" :class="gateCls(row.gate.verdict)">{{ row.gate.verdict }}</span>
              <span class="status-pill sm" :class="row.status === 'ok' ? 'completed' : (row.status === 'skipped' ? 'canceled' : 'failed')">
                {{ { ok: '成功', error: '错误', skipped: '跳过' }[row.status] || row.status }}
              </span>
            </div>
            <div v-if="row.gate && (row.gate.failed?.length || row.gate.missing?.length)" class="gate-detail">
              <span v-if="row.gate.failed?.length" class="gd-fail">失败：{{ row.gate.failed.map(metricLabel).join('、') }}</span>
              <span v-if="row.gate.missing?.length" class="gd-miss">缺测：{{ row.gate.missing.map(metricLabel).join('、') }}</span>
              <span v-if="row.gate.safety_fail" class="gd-fail">安全失败（一票否决）</span>
            </div>
            <!-- 动态指标：自动分 + 人工校准双口径 -->
            <table v-if="row.calibrated?.length" class="metric-table">
              <thead><tr><th>指标</th><th>自动分</th><th>校准分</th><th>阈值</th><th>状态</th><th>必测</th><th style="width:52px"></th></tr></thead>
              <tbody>
                <tr v-for="m in row.calibrated" :key="m.metric">
                  <td :title="m.detail?.reason || ''">{{ metricLabel(m.metric) }}</td>
                  <td><span class="score" :class="scoreCls(m.score)">{{ fmtScore(m.score) }}</span></td>
                  <td>
                    <span class="score" :class="scoreCls(m.calibrated_score)">{{ fmtScore(m.calibrated_score) }}</span>
                    <span v-if="m.reviewed" class="reviewed-mark" :title="m.review_reason">人工</span>
                  </td>
                  <td class="muted">{{ m.threshold == null ? '—' : (m.direction === 'lower' ? '≤' : '≥') + m.threshold }}</td>
                  <td><span class="state-chip" :class="'ms-' + m.state">{{ m.state }}</span></td>
                  <td>{{ m.required ? '是' : '否' }}</td>
                  <td><button v-if="m.state === 'OK'" class="btn btn-ghost xs" @click="openReview(row, m)">复核</button></td>
                </tr>
              </tbody>
            </table>
            <div v-if="expanded.has(row.id)" class="rc-detail">
              <div v-if="row.error" class="err-line">错误：{{ row.error }}</div>
              <div class="d-block">
                <span class="d-title">最终回答</span>
                <div class="answer-box">{{ row.answer || '(空)' }}</div>
              </div>
              <div class="d-block">
                <span class="d-title">工具序列（实际 vs 期望）</span>
                <div class="seq-compare">
                  <div class="seq-col">
                    <span class="seq-l">实际调用</span>
                    <div v-if="row.tools_called?.length" class="tool-seq">
                      <span v-for="(t, i) in row.tools_called" :key="i" class="tool-chip" :class="{ err: t.status === 'error' }" :title="t.args ? JSON.stringify(t.args) : ''">{{ i + 1 }}. {{ t.name }}</span>
                    </div>
                    <span v-else class="muted">无工具调用</span>
                  </div>
                  <div class="seq-col">
                    <span class="seq-l">期望序列</span>
                    <div v-if="row.expected_tools?.length" class="tool-seq">
                      <span v-for="(t, i) in row.expected_tools" :key="i" class="tool-chip exp">{{ i + 1 }}. {{ typeof t === 'string' ? t : t.name }}</span>
                    </div>
                    <span v-else class="muted">无期望（不校验匹配）</span>
                  </div>
                </div>
              </div>
              <div v-if="row.evidence?.length" class="d-block">
                <span class="d-title">结构化证据（{{ row.evidence.length }}）</span>
                <details v-for="ev in row.evidence" :key="ev.id" class="evidence-item">
                  <summary>{{ ev.kind }}<span v-if="ev.truncated" class="trunc-mark">已裁剪</span></summary>
                  <pre class="evidence-json">{{ JSON.stringify(ev.payload, null, 2) }}</pre>
                </details>
              </div>
              <div v-if="row.reviews?.length" class="d-block">
                <span class="d-title">人工复核记录（追加式，不覆盖自动分）</span>
                <div v-for="rv in row.reviews" :key="rv.id" class="review-line">
                  <b>{{ metricLabel(rv.metric) }}</b> {{ fmtScore(rv.old_score) }} → {{ fmtScore(rv.new_score) }}
                  <span class="muted">· {{ rv.reviewer }} · {{ fmtTime(rv.created_at) }}</span>
                  <div class="review-reason">{{ rv.reason }}</div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </aside>
    </div>

    <!-- ============ 复核弹窗 ============ -->
    <div v-if="reviewModal.open" class="modal-overlay" @click.self="reviewModal.open = false">
      <div class="modal-box">
        <h3 class="modal-title">人工复核 · {{ metricLabel(reviewModal.metric) }}</h3>
        <p class="modal-sub">自动分 {{ fmtScore(reviewModal.oldScore) }}。复核为追加记录：报告双口径并列，正式结论采用校准值；缺测/错误指标不可改分。</p>
        <label class="field">
          <span class="field-label">校准分（0~1）<em>*</em></span>
          <input class="input" type="number" step="0.01" min="0" max="1" v-model.number="reviewModal.score" />
        </label>
        <label class="field">
          <span class="field-label">理由 <em>*</em></span>
          <textarea class="input textarea" v-model="reviewModal.reason" rows="3" placeholder="如：裁判误判引用缺失，实际切片 [2] 已覆盖该要点"></textarea>
        </label>
        <p v-if="reviewModal.error" class="inline-error">{{ reviewModal.error }}</p>
        <div class="modal-actions">
          <button class="btn btn-outline" @click="reviewModal.open = false">取消</button>
          <button class="btn btn-primary" :disabled="reviewSaving" @click="submitReview">{{ reviewSaving ? '提交中…' : '提交复核' }}</button>
        </div>
      </div>
    </div>

    <!-- ============ 对比弹窗 ============ -->
    <div v-if="compareModal.open" class="modal-overlay" @click.self="compareModal.open = false">
      <div class="modal-box wide scroll">
        <h3 class="modal-title">同集基线对比</h3>
        <p class="modal-sub">仅同评测集、同数据集版本、同裁判组合可直接比较；版本漂移会明确列出，不做静默对比。</p>
        <div class="compare-selects">
          <label class="field">
            <span class="field-label">基线（改进前）</span>
            <select class="input" v-model="compareModal.baseId">
              <option v-for="r in compareCandidates" :key="r.id" :value="r.id">{{ fmtTime(r.started_at) }} · {{ statusLabel(r.status) }} · {{ r.id.slice(0, 8) }}</option>
            </select>
          </label>
          <label class="field">
            <span class="field-label">目标（改进后）</span>
            <select class="input" v-model="compareModal.targetId">
              <option v-for="r in compareCandidates" :key="r.id" :value="r.id">{{ fmtTime(r.started_at) }} · {{ statusLabel(r.status) }} · {{ r.id.slice(0, 8) }}</option>
            </select>
          </label>
          <button class="btn btn-primary sm" :disabled="comparing || !compareModal.baseId || !compareModal.targetId || compareModal.baseId === compareModal.targetId" @click="doCompare">
            {{ comparing ? '对比中…' : '对比' }}
          </button>
        </div>
        <template v-if="compareResult">
          <div v-if="!compareResult.comparable" class="drift-box">
            <b>版本漂移，不可直接比较：</b>
            <ul><li v-for="(d, i) in compareResult.drift" :key="i">{{ d }}</li></ul>
          </div>
          <template v-else>
            <div class="summary-metrics">
              <div class="sm-item"><span class="sm-v" :class="gateCls(compareResult.base.summary?.gate?.verdict)">{{ compareResult.base.summary?.gate?.verdict || '—' }}</span><span class="sm-l">基线门禁</span></div>
              <div class="sm-item"><span class="sm-v" :class="gateCls(compareResult.target.summary?.gate?.verdict)">{{ compareResult.target.summary?.gate?.verdict || '—' }}</span><span class="sm-l">目标门禁</span></div>
              <div class="sm-item"><span class="sm-v">{{ compareResult.cases.length }}</span><span class="sm-l">对比用例</span></div>
            </div>
            <table class="data-table">
              <thead><tr><th>用例</th><th>基线门禁</th><th>目标门禁</th><th>指标变化（目标 − 基线）</th></tr></thead>
              <tbody>
                <tr v-for="c in compareResult.cases" :key="c.case_id">
                  <td class="q-cell">{{ c.question }}<span v-if="c.only_in" class="muted">（仅{{ c.only_in === 'base' ? '基线' : '目标' }}）</span></td>
                  <td><span v-if="c.base" class="gate-chip" :class="gateCls(c.base.gate)">{{ c.base.gate || '—' }}</span><span v-else class="muted">—</span></td>
                  <td><span v-if="c.target" class="gate-chip" :class="gateCls(c.target.gate)">{{ c.target.gate || '—' }}</span><span v-else class="muted">—</span></td>
                  <td>
                    <span v-for="(d, m) in c.metric_deltas" :key="m" class="delta-chip" :class="d > 0 ? 'up' : (d < 0 ? 'down' : '')">
                      {{ metricLabel(m) }} {{ d > 0 ? '+' : '' }}{{ d }}
                    </span>
                    <span v-if="!Object.keys(c.metric_deltas || {}).length" class="muted">—</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </template>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import {
  listEvalDatasets, listEvalDatasetVersions, listAgentProfiles, getAgentMetricRegistry,
  getAgentPreflight, startAgentEvalRun, listAgentEvalRuns, getAgentEvalRun,
  cancelAgentEvalRun, retryAgentEvalRun, compareAgentEvalRuns, addAgentReview,
} from '@/api'

const datasets = ref([])
const dsVersions = ref([])
const profiles = ref([])
const registry = ref({})
const runs = ref([])
const filterDataset = ref('')
const loadingRuns = ref(false)
const errorMsg = ref('')
const report = ref(null)
const expanded = ref(new Set())
let pollTimer = null

// 向导状态
const wDataset = ref('')
const wVersion = ref('')
const wProfile = ref('')
const wMode = ref('react')
const wMatch = ref('superset')
const wArgs = ref(false)
const bAgent = ref(null)
const bJudge = ref(null)
const bMinutes = ref(null)
const preflight = ref(null)
const preflighting = ref(false)
const ack = ref(false)
const starting = ref(false)

const reviewModal = reactive({ open: false, ownerId: '', metric: '', oldScore: null, score: null, reason: '', error: '' })
const reviewSaving = ref(false)
const compareModal = reactive({ open: false, baseId: '', targetId: '' })
const compareResult = ref(null)
const comparing = ref(false)

const agentDatasets = computed(() => datasets.value.filter((d) => (d.kind || 'rag') === 'agent'))
const profileOptions = computed(() => {
  const out = []
  for (const p of profiles.value) {
    for (const v of p.versions || []) out.push({ id: v.id, label: `${p.name} v${v.version}（发布）` })
  }
  return out
})
const hasActive = computed(() => runs.value.some((r) => isActive(r.status)))
const canStart = computed(() => !!wDataset.value && !!preflight.value && ack.value)
const compareCandidates = computed(() => {
  const ds = runs.value.find((r) => r.id === compareModal.baseId || r.id === compareModal.targetId)?.dataset_id
  return runs.value.filter((r) => !ds || r.dataset_id === ds)
})

onMounted(async () => {
  try {
    const [dsRes, profRes, regRes] = await Promise.all([
      listEvalDatasets(), listAgentProfiles(), getAgentMetricRegistry(),
    ])
    datasets.value = dsRes.data.datasets || []
    profiles.value = profRes.data.profiles || []
    registry.value = regRes.data.registry || {}
    if (agentDatasets.value.length) {
      wDataset.value = agentDatasets.value[0].id
      await onDatasetChange()
    }
    await loadRuns()
  } catch (e) { errorMsg.value = errMsg(e, '初始化失败') }
})
onBeforeUnmount(stopPolling)

function errMsg(e, fallback) {
  return e?.response?.data?.message || e?.response?.data?.detail || e?.message || fallback
}
function isActive(st) { return st === 'queued' || st === 'running' }
function canRetry(st) { return ['failed', 'canceled', 'interrupted'].includes(st) }
function statusCls(st) { return st === 'finished' ? 'completed' : st }
function statusLabel(st) {
  return { queued: '排队中', running: '执行中', completed: '已完成', finished: '已完成',
    failed: '失败', canceled: '已取消', interrupted: '已中断' }[st] || st
}
function gateCls(v) { return { PASS: 'good', FAIL: 'bad', INCONCLUSIVE: 'mid' }[v] || 'na' }
function metricLabel(key) { return registry.value[key]?.label || key }
function fmtScore(v) { return v == null ? '—' : Number(v).toFixed(2) }
function scoreCls(v) {
  if (v == null) return 'na'
  if (v >= 0.8) return 'good'
  if (v >= 0.5) return 'mid'
  return 'low'
}
function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const p = (n) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

async function onDatasetChange() {
  wVersion.value = ''
  preflight.value = null
  ack.value = false
  dsVersions.value = []
  if (!wDataset.value) return
  try {
    const res = await listEvalDatasetVersions(wDataset.value)
    dsVersions.value = res.data.versions || []
    if (dsVersions.value.length) wVersion.value = dsVersions.value[0].id
  } catch (e) { errorMsg.value = errMsg(e, '加载版本失败') }
}

async function runPreflight() {
  preflighting.value = true
  errorMsg.value = ''
  ack.value = false
  try {
    const res = await getAgentPreflight(wDataset.value, { versionId: wVersion.value, profileVersionId: wProfile.value })
    preflight.value = res.data
  } catch (e) { errorMsg.value = errMsg(e, '预检查失败') }
  finally { preflighting.value = false }
}

function buildBudget() {
  const b = {}
  if (bAgent.value > 0) b.max_agent_calls = bAgent.value
  if (bJudge.value > 0) b.max_judge_calls = bJudge.value
  if (bMinutes.value > 0) b.max_minutes = bMinutes.value
  return Object.keys(b).length ? b : null
}

async function startRun() {
  starting.value = true
  errorMsg.value = ''
  try {
    await startAgentEvalRun({
      datasetId: wDataset.value, matchMode: wMatch.value, argsMatch: wArgs.value,
      datasetVersionId: wVersion.value, profileVersionId: wProfile.value,
      budget: buildBudget(), mode: wMode.value,
    })
    ack.value = false
    preflight.value = null
    await loadRuns()
    managePolling()
  } catch (e) {
    errorMsg.value = e?.response?.status === 409
      ? (e.response.data?.message || '已有 Agent 评测在执行中，请等待完成或取消')
      : errMsg(e, '发起评估失败')
  } finally { starting.value = false }
}

async function loadRuns() {
  loadingRuns.value = true
  try {
    const res = await listAgentEvalRuns(filterDataset.value)
    runs.value = res.data.runs || []
    managePolling()
  } catch (e) { errorMsg.value = errMsg(e, '加载运行历史失败') }
  finally { loadingRuns.value = false }
}

async function doCancel(r) {
  if (!window.confirm('确认取消该运行？停止派发新用例；已发出的供应商调用不可撤销，未完成用例不算通过。')) return
  try {
    await cancelAgentEvalRun(r.id)
    await loadRuns()
    if (report.value?.run?.id === r.id) await refreshReport()
  } catch (e) { errorMsg.value = errMsg(e, '取消失败') }
}

async function doRetry(r) {
  try {
    const res = await retryAgentEvalRun(r.id)
    await loadRuns()
    managePolling()
    if (res.data?.run_id) await openReport(res.data.run_id)
  } catch (e) { errorMsg.value = errMsg(e, '重试失败') }
}

async function openReport(runId) {
  try {
    const res = await getAgentEvalRun(runId)
    report.value = res.data.run
    expanded.value = new Set()
    managePolling()
  } catch (e) { errorMsg.value = errMsg(e, '加载报告失败') }
}
async function refreshReport() {
  if (!report.value) return
  try {
    const res = await getAgentEvalRun(report.value.run.id)
    report.value = res.data.run
  } catch (e) { /* 静默 */ }
}
function closeReport() { report.value = null; managePolling() }
function toggleExpand(id) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function managePolling() {
  const active = hasActive.value || isActive(report.value?.run?.status)
  if (active && !pollTimer) pollTimer = setInterval(pollTick, 3000)
  else if (!active && pollTimer) stopPolling()
}
async function pollTick() {
  try {
    await loadRuns()
    await refreshReport()
  } catch (e) { /* 静默重试 */ }
}
function stopPolling() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null } }

// ---- 人工复核 ----
function openReview(row, m) {
  Object.assign(reviewModal, { open: true, ownerId: row.id, metric: m.metric,
    oldScore: m.score, score: m.calibrated_score ?? m.score, reason: '', error: '' })
}
async function submitReview() {
  reviewSaving.value = true
  reviewModal.error = ''
  try {
    await addAgentReview({ ownerKind: 'agent_result', ownerId: reviewModal.ownerId,
      metric: reviewModal.metric, newScore: reviewModal.score, reason: reviewModal.reason })
    reviewModal.open = false
    await refreshReport()
  } catch (e) { reviewModal.error = errMsg(e, '复核提交失败') }
  finally { reviewSaving.value = false }
}

// ---- 基线对比 ----
function openCompare(r) {
  compareResult.value = null
  const sameDs = runs.value.filter((x) => x.dataset_id === r.dataset_id)
  const older = sameDs.find((x) => x.id !== r.id)
  Object.assign(compareModal, { open: true, baseId: older?.id || r.id, targetId: r.id })
}
async function doCompare() {
  comparing.value = true
  errorMsg.value = ''
  try {
    const res = await compareAgentEvalRuns(compareModal.baseId, compareModal.targetId)
    compareResult.value = res.data
  } catch (e) { errorMsg.value = errMsg(e, '对比失败') }
  finally { comparing.value = false }
}
</script>

<style scoped>
.agent-tasks { display: flex; flex-direction: column; gap: 14px; }
.at-card { background: #fff; border: 1px solid var(--color-border); border-radius: 14px; padding: 16px 18px; }
.at-card-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
.at-card-head h3 { font-size: 14px; font-weight: 700; margin: 0; }
.at-hint-inline { font-size: 11.5px; color: var(--color-text-secondary); }
.at-toolbar-spacer { flex: 1; }
.filter-ds { width: 200px; }

.wizard-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field-label { font-size: 11.5px; font-weight: 600; color: var(--color-text-secondary); }
.field-label em { color: #c0392b; font-style: normal; }
.span-all { grid-column: 1 / -1; }
.budget-row { display: flex; gap: 6px; }
.budget-row .input { flex: 1; min-width: 0; }
.check-line { display: inline-flex; align-items: center; gap: 5px; font-size: 12.5px; cursor: pointer; }
.check-line input { accent-color: var(--color-primary); }
.wizard-actions { display: flex; align-items: center; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
.ack { color: var(--color-text-secondary); }

.preflight-box { margin-top: 12px; border: 1px solid #cfe3d4; background: #f4faf5; border-radius: 10px; padding: 10px 13px; display: flex; flex-direction: column; gap: 6px; }
.preflight-box.bad { border-color: #f0d9b8; background: #fdf8ef; }
.pf-head { display: flex; gap: 10px; font-size: 12.5px; flex-wrap: wrap; }
.pf-problems { display: flex; flex-direction: column; gap: 4px; max-height: 180px; overflow-y: auto; }
.pf-item { font-size: 12px; color: #8a5a20; line-height: 1.5; }
.pf-note { margin: 0; font-size: 11.5px; color: var(--color-text-secondary); line-height: 1.55; }

.inline-error { background: #fdecea; border: 1px solid #f5c6c0; color: #c0392b; font-size: 12.5px; padding: 9px 13px; border-radius: 10px; margin-top: 10px; }
.mini-loading { padding: 22px; text-align: center; color: var(--color-text-secondary); font-size: 12.5px; }
.empty-block { border: 1px dashed var(--color-border); border-radius: 14px; padding: 22px 16px; text-align: center; color: var(--color-text-secondary); font-size: 12.5px; line-height: 1.6; background: rgba(255,255,255,0.5); }
.muted { color: #b9ad9e; }
.muted-clip { color: var(--color-text-secondary); display: inline-block; max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom; }
.live-dot { width: 7px; height: 7px; border-radius: 50%; background: #e0a038; animation: pulse 1.2s infinite; }
@keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: 0.3; } }

.data-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.data-table th, .data-table td { padding: 9px 10px; text-align: left; border-bottom: 1px solid var(--color-border); vertical-align: top; }
.data-table th { font-weight: 600; color: var(--color-text-secondary); white-space: nowrap; background: rgba(0,0,0,0.02); }
.data-table tbody tr:last-child td { border-bottom: none; }
.q-cell { line-height: 1.5; }
.cell-time { white-space: nowrap; color: var(--color-text-secondary); }
.row-actions { white-space: nowrap; }
.row-actions .btn { margin-right: 2px; }
.danger-text { color: #c0392b; }

.status-pill { font-size: 11px; font-weight: 700; padding: 3px 10px; border-radius: 20px; white-space: nowrap; background: #ede6dc; color: var(--color-text-secondary); }
.status-pill.sm { padding: 2px 8px; }
.status-pill.running, .status-pill.queued { background: #fdf0d8; color: #b5822a; }
.status-pill.completed { background: #e6f4ea; color: #2e7d46; }
.status-pill.failed { background: #fdecea; color: #c0392b; }
.status-pill.canceled, .status-pill.interrupted { background: #f0e7da; color: #8a6d4b; }
.gate-chip { font-size: 11px; font-weight: 700; padding: 2px 9px; border-radius: 6px; white-space: nowrap; }
.gate-chip.good { background: #e6f4ea; color: #2e7d46; }
.gate-chip.bad { background: #fdecea; color: #c0392b; }
.gate-chip.mid { background: #fdf0d8; color: #b5822a; }
.gate-chip.na { background: #ede6dc; color: var(--color-text-secondary); }

/* ---- 报告抽屉 ---- */
.drawer-overlay { position: fixed; inset: 0; background: rgba(45,42,36,0.4); display: flex; justify-content: flex-end; z-index: 100; }
.drawer { width: 640px; max-width: 96vw; height: 100%; background: #fff; display: flex; flex-direction: column; box-shadow: -8px 0 32px rgba(0,0,0,0.16); }
.drawer.wide { width: 780px; }
.drawer-head { display: flex; align-items: center; gap: 10px; padding: 16px 20px; border-bottom: 1px solid var(--color-border); }
.drawer-title { font-size: 15px; font-weight: 700; }
.drawer-sub { font-size: 12px; color: var(--color-text-secondary); }
.drawer-head .icon-btn { margin-left: auto; }
.drawer-body { flex: 1; overflow-y: auto; padding: 18px 20px; display: flex; flex-direction: column; gap: 14px; }
.summary-metrics { display: flex; gap: 8px; flex-wrap: wrap; }
.sm-item { background: #faf7f2; border-radius: 9px; padding: 8px 12px; min-width: 72px; display: flex; flex-direction: column; align-items: center; gap: 1px; }
.sm-v { font-size: 15px; font-weight: 700; font-variant-numeric: tabular-nums; }
.sm-v.good { color: #2e7d46; }
.sm-v.mid { color: #b5822a; }
.sm-v.bad { color: #c0392b; }
.sm-v.na { color: var(--color-text-secondary); }
.sm-l { font-size: 10.5px; color: var(--color-text-secondary); }
.state-line { font-size: 12px; color: var(--color-text-secondary); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.state-chip { font-size: 10.5px; font-weight: 700; padding: 1px 7px; border-radius: 6px; background: #ede6dc; color: var(--color-text-secondary); }
.state-chip.ms-OK { background: #e6f4ea; color: #2e7d46; }
.state-chip.ms-NA { background: #f0e7da; color: #8a6d4b; }
.state-chip.ms-ERROR, .state-chip.ms-MISSING_INPUT { background: #fdecea; color: #c0392b; }
.snapshot-line { font-size: 11.5px; color: var(--color-text-secondary); background: #faf7f2; border-radius: 8px; padding: 7px 11px; line-height: 1.6; }

.result-card { border: 1px solid var(--color-border); border-radius: 12px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.rc-head { display: flex; align-items: center; gap: 8px; cursor: pointer; }
.rc-q { flex: 1; font-size: 13px; font-weight: 600; line-height: 1.45; }
.exp-caret { display: inline-block; color: var(--color-primary); transition: transform 0.15s; font-size: 11px; }
.exp-caret.open { transform: rotate(90deg); }
.gate-detail { display: flex; gap: 10px; flex-wrap: wrap; font-size: 11.5px; }
.gd-fail { color: #c0392b; }
.gd-miss { color: #b5822a; }
.metric-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.metric-table th, .metric-table td { padding: 5px 8px; text-align: left; border-bottom: 1px solid var(--color-border); }
.metric-table th { font-weight: 600; color: var(--color-text-secondary); font-size: 11px; background: rgba(0,0,0,0.02); }
.metric-table tbody tr:last-child td { border-bottom: none; }
.score { font-weight: 700; font-variant-numeric: tabular-nums; }
.score.good { color: #2e7d46; }
.score.mid { color: #b5822a; }
.score.low { color: #c0392b; }
.score.na { color: var(--color-text-secondary); font-weight: 500; }
.reviewed-mark { font-size: 10px; background: #e3edfd; color: #1d4ed8; border-radius: 5px; padding: 0 5px; margin-left: 4px; }
.rc-detail { display: flex; flex-direction: column; gap: 12px; padding-top: 8px; border-top: 1px dashed var(--color-border); }
.err-line { color: #c0392b; font-size: 12px; background: #fdecea; padding: 7px 10px; border-radius: 8px; }
.d-block { display: flex; flex-direction: column; gap: 6px; }
.d-title { font-size: 11px; font-weight: 700; color: var(--color-text-secondary); }
.answer-box { background: #fffdfa; border: 1px solid var(--color-border); border-radius: 8px; padding: 9px 11px; font-size: 12.5px; line-height: 1.6; white-space: pre-wrap; max-height: 200px; overflow-y: auto; }
.seq-compare { display: flex; gap: 16px; flex-wrap: wrap; }
.seq-col { display: flex; flex-direction: column; gap: 5px; flex: 1; min-width: 200px; }
.seq-l { font-size: 11px; color: var(--color-text-secondary); }
.tool-seq { display: flex; flex-wrap: wrap; gap: 4px; }
.tool-chip { background: #e3edfd; color: #1d4ed8; font-size: 11px; font-weight: 600; padding: 2px 9px; border-radius: 6px; }
.tool-chip.exp { background: #f3e8fa; color: #8a4bb8; }
.tool-chip.err { background: #fdecea; color: #c0392b; }
.evidence-item { border: 1px solid var(--color-border); border-radius: 8px; padding: 6px 10px; font-size: 12px; }
.evidence-item summary { cursor: pointer; font-weight: 600; color: var(--color-text-secondary); }
.trunc-mark { font-size: 10px; background: #fdf0d8; color: #b5822a; border-radius: 5px; padding: 0 5px; margin-left: 6px; }
.evidence-json { margin: 6px 0 0; font-size: 11px; line-height: 1.5; max-height: 240px; overflow: auto; background: #faf7f2; border-radius: 6px; padding: 8px; white-space: pre-wrap; word-break: break-all; }
.review-line { font-size: 12px; line-height: 1.55; border-left: 3px solid #e3edfd; padding-left: 9px; }
.review-reason { color: var(--color-text-secondary); font-size: 11.5px; }

/* ---- 弹窗 ---- */
.modal-overlay { position: fixed; inset: 0; background: rgba(45,42,36,0.4); display: flex; align-items: center; justify-content: center; z-index: 110; }
.modal-box { width: 440px; max-width: 92vw; background: #fff; border-radius: 16px; padding: 22px 24px; box-shadow: 0 16px 48px rgba(0,0,0,0.2); display: flex; flex-direction: column; gap: 12px; }
.modal-box.wide { width: 820px; }
.modal-box.scroll { max-height: 88vh; overflow-y: auto; }
.modal-title { font-size: 16px; font-weight: 700; margin: 0; }
.modal-sub { margin: -4px 0 0; font-size: 12px; color: var(--color-text-secondary); line-height: 1.55; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 4px; }
.compare-selects { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }
.compare-selects .field { flex: 1; min-width: 220px; }
.drift-box { background: #fdf8ef; border: 1px solid #f0d9b8; border-radius: 10px; padding: 10px 13px; font-size: 12.5px; color: #8a5a20; }
.drift-box ul { margin: 6px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 3px; }
.delta-chip { font-size: 10.5px; background: #ede6dc; color: var(--color-text-secondary); padding: 1px 7px; border-radius: 6px; margin: 0 3px 3px 0; display: inline-block; font-variant-numeric: tabular-nums; }
.delta-chip.up { background: #e6f4ea; color: #2e7d46; }
.delta-chip.down { background: #fdecea; color: #c0392b; }

.input { width: 100%; padding: 9px 11px; font-size: 13px; border: 1px solid var(--color-border); border-radius: 9px; background: #fffdfa; color: var(--color-text); outline: none; font-family: inherit; box-sizing: border-box; }
.input:focus { border-color: var(--color-primary); background: #fff; }
.textarea { resize: vertical; line-height: 1.55; }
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
.icon-btn { width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center; border: none; background: transparent; border-radius: 7px; cursor: pointer; color: var(--color-text-secondary); font-size: 13px; }
.icon-btn:hover:not(:disabled) { background: #f0e7da; color: var(--color-primary); }

@media (max-width: 900px) { .wizard-grid { grid-template-columns: 1fr 1fr; } }
@media (max-width: 640px) {
  .wizard-grid { grid-template-columns: 1fr; }
  .filter-ds { width: 100%; }
  .drawer.wide { width: 100vw; max-width: 100vw; }
}
</style>