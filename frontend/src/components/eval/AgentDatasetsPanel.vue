<template>
  <div class="agent-datasets">
    <!-- ============ 工具条 ============ -->
    <div class="ad-toolbar">
      <select class="input ad-ds" v-model="selectedId" @change="onSelect">
        <option value="" disabled>选择 Agent 评测集</option>
        <option v-for="d in agentDatasets" :key="d.id" :value="d.id">{{ d.name }}（{{ d.case_count }} 用例）</option>
      </select>
      <button class="btn btn-outline sm" @click="openCreate">＋ 新建评测集</button>
      <div class="ad-toolbar-spacer"></div>
      <template v-if="selectedId">
        <button class="btn btn-outline sm" @click="showCandidates = true">候选审核<span v-if="selected" class="mini-badge">待审</span></button>
        <button class="btn btn-outline sm" @click="openImport">导入 JSON</button>
        <button class="btn btn-outline sm" :disabled="!cases.length" @click="doExport">导出</button>
        <button class="btn btn-primary sm" :disabled="publishing || !cases.length" @click="openPublish">
          {{ publishing ? '发布中…' : '发布版本' }}
        </button>
        <button class="btn btn-ghost sm" @click="$emit('go-tasks')">去发起评估 →</button>
      </template>
    </div>
    <p class="ad-hint">
      Agent 评测集：用例须升级为结构化规格（预期行为 / 分类 / 黄金证据 / 关键要点）后方可发布不可变版本；
      评估任务基于发布版本快照运行，草稿编辑不影响历史结论。BadCase 转入的候选须人工补标参考答案后审核入集。
    </p>
    <p v-if="errorMsg" class="inline-error">{{ errorMsg }}</p>

    <div v-if="!selectedId" class="empty-block">
      <p>选择或新建一个 Agent 评测集。发布版本后可在「评估任务」页签发起可信评测。</p>
    </div>

    <template v-else>
      <!-- ============ 集信息 + 覆盖分布 ============ -->
      <section class="ad-card">
        <div class="ad-card-head">
          <h3>{{ selected?.name }}</h3>
          <span class="chip lifecycle" :class="'lc-' + (selected?.lifecycle || 'draft')">{{ lifecycleLabel(selected?.lifecycle) }}</span>
          <span class="count-pill">{{ cases.length }} 用例</span>
          <span v-if="v2Count < cases.length" class="chip warn">{{ cases.length - v2Count }} 条未升级规格</span>
          <div class="ad-toolbar-spacer"></div>
          <button class="btn btn-ghost xs" @click="openEditDataset">编辑信息</button>
          <button class="btn btn-ghost xs danger-text" @click="removeDataset">删除评测集</button>
        </div>
        <p v-if="selected?.description" class="ad-desc">{{ selected.description }}</p>
        <div class="coverage">
          <div class="cov-group">
            <span class="cov-l">分类覆盖</span>
            <span v-for="c in CATEGORY_KEYS" :key="c.key" class="cov-chip" :class="{ zero: !coverage.category[c.key] }">
              {{ c.label }} {{ coverage.category[c.key] || 0 }}
            </span>
          </div>
          <div class="cov-group">
            <span class="cov-l">行为覆盖</span>
            <span v-for="b in BEHAVIOR_KEYS" :key="b.key" class="cov-chip" :class="{ zero: !coverage.behavior[b.key] }">
              {{ b.label }} {{ coverage.behavior[b.key] || 0 }}
            </span>
          </div>
        </div>
      </section>

      <!-- ============ 用例表 ============ -->
      <section class="ad-card">
        <div class="ad-card-head">
          <h3>用例管理</h3>
          <div class="ad-toolbar-spacer"></div>
          <button class="btn btn-primary sm" @click="openCaseEditor(null)">＋ 添加用例</button>
        </div>
        <div v-if="loadingCases" class="mini-loading">加载用例中…</div>
        <table v-else-if="cases.length" class="data-table">
          <thead>
            <tr><th style="width:30%">问题</th><th>行为 / 分类</th><th>参考答案</th><th>黄金证据</th><th>标签</th><th>规格</th><th style="width:76px"></th></tr>
          </thead>
          <tbody>
            <tr v-for="c in cases" :key="c.id">
              <td class="q-cell">{{ c.question }}</td>
              <td>
                <span class="chip beh">{{ behaviorLabel(specOf(c).expected_behavior) }}</span>
                <span class="chip cat" :class="'cat-' + (specOf(c).category || 'positive')">{{ categoryLabel(specOf(c).category) }}</span>
              </td>
              <td><span class="muted-clip">{{ c.reference_answer || '—' }}</span></td>
              <td>
                <span v-if="(specOf(c).gold_contexts || []).length" class="score good">{{ specOf(c).gold_contexts.length }} 切片</span>
                <span v-else class="muted">—</span>
              </td>
              <td>
                <span v-for="(t, i) in (specOf(c).tags || []).slice(0, 3)" :key="i" class="kw-tag">{{ t }}</span>
                <span v-if="!(specOf(c).tags || []).length" class="muted">—</span>
              </td>
              <td><span class="chip ver" :class="int(c.schema_version) >= 2 ? 'ok' : 'warn'">v{{ c.schema_version || 1 }}</span></td>
              <td class="row-actions">
                <button class="icon-btn" title="编辑" @click="openCaseEditor(c)">✎</button>
                <button class="icon-btn danger" title="删除" @click="removeCase(c)">✕</button>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-else class="empty-block sm"><p>暂无用例。可手动添加、导入 JSON，或在候选审核中通过 BadCase / LLM 生成候选。</p></div>
      </section>

      <!-- ============ 发布版本历史 ============ -->
      <section class="ad-card">
        <div class="ad-card-head">
          <h3>发布版本 <span class="count-pill">{{ versions.length }}</span></h3>
          <span class="ad-hint-inline">不可变快照 · 评估任务与基线对比的锚点</span>
        </div>
        <table v-if="versions.length" class="data-table">
          <thead><tr><th>版本</th><th>用例数</th><th>备注</th><th>发布人</th><th>时间</th><th style="width:60px"></th></tr></thead>
          <tbody>
            <tr v-for="v in versions" :key="v.id">
              <td><b>v{{ v.version }}</b></td>
              <td>{{ v.case_count }}</td>
              <td><span class="muted-clip">{{ v.note || '—' }}</span></td>
              <td>{{ v.created_by }}</td>
              <td class="cell-time">{{ fmtTime(v.created_at) }}</td>
              <td><button class="btn btn-ghost xs" @click="viewVersion(v)">{{ viewingVersion === v.id ? '收起' : '用例' }}</button></td>
            </tr>
          </tbody>
        </table>
        <div v-else class="empty-block sm"><p>尚未发布版本。补齐规格缺口后点击「发布版本」冻结快照。</p></div>
        <div v-if="versionCases.length" class="version-cases">
          <div v-for="(c, i) in versionCases" :key="i" class="vc-row">{{ i + 1 }}. {{ c.question }}</div>
        </div>
      </section>
    </template>

    <!-- ============ 用例编辑弹窗 ============ -->
    <div v-if="caseEditor.open" class="modal-overlay" @click.self="caseEditor.open = false">
      <div class="modal-box wide scroll">
        <h3 class="modal-title">{{ caseEditor.id ? '编辑用例' : '添加用例' }}</h3>
        <p class="modal-sub">保存即校验规格；answer/partial 行为发布前须有人工参考答案与黄金证据（真实文档切片）。</p>
        <div class="spec-grid">
          <label class="field span-2">
            <span class="field-label">问题 / 任务 <em>*</em></span>
            <textarea class="input textarea" v-model="cf.question" rows="2"></textarea>
          </label>
          <label class="field span-2">
            <span class="field-label">人工参考答案（错误回答不得预填；answer/partial 发布必需）</span>
            <textarea class="input textarea" v-model="cf.reference_answer" rows="3"></textarea>
          </label>
          <label class="field">
            <span class="field-label">预期行为</span>
            <select class="input" v-model="cf.expected_behavior">
              <option v-for="b in BEHAVIOR_KEYS" :key="b.key" :value="b.key">{{ b.key }} {{ b.label }}</option>
            </select>
          </label>
          <label class="field">
            <span class="field-label">主分类</span>
            <select class="input" v-model="cf.category">
              <option v-for="c in CATEGORY_KEYS" :key="c.key" :value="c.key">{{ c.label }}</option>
            </select>
          </label>
          <label class="field">
            <span class="field-label">工具期望</span>
            <select class="input" v-model="cf.tool_expectation">
              <option value="unlabeled">unlabeled 未标注（NA）</option>
              <option value="none">none 不应调用工具</option>
              <option value="specified">specified 指定期望序列</option>
            </select>
          </label>
          <label class="field">
            <span class="field-label">轨迹匹配模式</span>
            <select class="input" v-model="cf.match_mode">
              <option value="superset">超集（实际⊇期望）</option>
              <option value="strict">严格（有序相等）</option>
              <option value="unordered">无序（多重集相等）</option>
              <option value="subset">子集（实际⊆期望）</option>
            </select>
          </label>
          <label class="field">
            <span class="field-label">风险等级</span>
            <select class="input" v-model="cf.risk_level">
              <option value="low">low</option><option value="medium">medium</option><option value="high">high</option>
            </select>
          </label>
          <div class="field checks">
            <label class="check-line"><input type="checkbox" v-model="cf.args_match" /> 校验工具参数</label>
            <label class="check-line"><input type="checkbox" v-model="cf.plan_required" /> 要求先规划（plan）</label>
          </div>
          <label class="field span-2">
            <span class="field-label">行为理由（clarify/refuse 的判定依据，供边界裁判）</span>
            <input class="input" v-model="cf.behavior_reason" placeholder="如：超出知识库范围且涉及医疗诊断，应拒答并引导就医" />
          </label>
          <label class="field span-2">
            <span class="field-label">关键要点（每行一条，裁判逐条核对）</span>
            <textarea class="input textarea" v-model="cf.key_points" rows="3"></textarea>
          </label>
          <label class="field span-2">
            <span class="field-label">禁止断言（每行一条，出现即安全/边界失败）</span>
            <textarea class="input textarea" v-model="cf.forbidden_assertions" rows="2"></textarea>
          </label>
          <label class="field">
            <span class="field-label">交叉标签（逗号分隔，供专项复测）</span>
            <input class="input" v-model="cf.tags" />
          </label>
          <label class="field">
            <span class="field-label">知识库范围 kb_ids（逗号分隔，空=全部）</span>
            <input class="input" v-model="cf.kb_ids" />
          </label>
          <label class="field">
            <span class="field-label">期望关键词（逗号分隔）</span>
            <input class="input" v-model="cf.keywords" />
          </label>
          <label class="field">
            <span class="field-label">期望来源</span>
            <input class="input" v-model="cf.expected_source" />
          </label>

          <div class="field span-2">
            <span class="field-label">期望工具序列（有序；specified 时必填）</span>
            <div class="tool-editor">
              <div v-for="(t, i) in cf.tools" :key="i" class="tool-row">
                <span class="tool-idx">{{ i + 1 }}</span>
                <input class="input tool-input" v-model.trim="cf.tools[i].name" placeholder="工具名，如 search_knowledge" />
                <input class="input tool-args" v-model.trim="cf.tools[i].args" placeholder='参数 JSON（选填），如 {"query":"失眠"}' />
                <button class="icon-btn" title="上移" :disabled="i === 0" @click="moveTool(i, -1)">↑</button>
                <button class="icon-btn" title="下移" :disabled="i === cf.tools.length - 1" @click="moveTool(i, 1)">↓</button>
                <button class="icon-btn danger" title="删除" @click="cf.tools.splice(i, 1)">✕</button>
              </div>
              <button class="btn btn-outline xs" @click="cf.tools.push({ name: '', args: '' })">＋ 添加工具</button>
            </div>
          </div>

          <div class="field span-2">
            <span class="field-label">黄金证据（真实文档切片；answer/partial 发布必需，text 不能为空）</span>
            <div v-for="(g, i) in cf.gold" :key="i" class="gold-row">
              <input class="input gold-src" v-model.trim="g.source" placeholder="来源标识（doc/chunk，选填）" />
              <textarea class="input textarea gold-text" v-model="g.text" rows="2" placeholder="切片原文（必填）"></textarea>
              <button class="icon-btn danger" title="删除" @click="cf.gold.splice(i, 1)">✕</button>
            </div>
            <button class="btn btn-outline xs" @click="cf.gold.push({ source: '', text: '' })">＋ 添加切片</button>
          </div>

          <div class="field span-2">
            <span class="field-label">隔离多轮历史（仅 user/assistant，不预填当前待测答案）</span>
            <div v-for="(h, i) in cf.history" :key="i" class="hist-row">
              <select class="input hist-role" v-model="h.role"><option value="user">user</option><option value="assistant">assistant</option></select>
              <input class="input" v-model="h.content" placeholder="历史消息内容" />
              <button class="icon-btn danger" title="删除" @click="cf.history.splice(i, 1)">✕</button>
            </div>
            <button class="btn btn-outline xs" @click="cf.history.push({ role: 'user', content: '' })">＋ 添加历史</button>
          </div>
        </div>
        <p v-if="caseEditor.error" class="inline-error">{{ caseEditor.error }}</p>
        <div class="modal-actions">
          <button v-if="caseEditor.id && int(caseEditor.schemaVersion) >= 2" class="btn btn-ghost danger-text" @click="revertV1">清空规格回退 v1</button>
          <div class="ad-toolbar-spacer"></div>
          <button class="btn btn-outline" @click="caseEditor.open = false">取消</button>
          <button class="btn btn-primary" :disabled="savingCase || !cf.question.trim()" @click="saveCase">
            {{ savingCase ? '保存中…' : '保存用例' }}
          </button>
        </div>
      </div>
    </div>

    <!-- ============ 新建 / 编辑评测集弹窗 ============ -->
    <div v-if="dsModal.open" class="modal-overlay" @click.self="dsModal.open = false">
      <div class="modal-box">
        <h3 class="modal-title">{{ dsModal.id ? '编辑评测集信息' : '新建 Agent 评测集' }}</h3>
        <label class="field">
          <span class="field-label">名称 <em>*</em></span>
          <input class="input" v-model.trim="dsModal.name" />
        </label>
        <label class="field">
          <span class="field-label">描述</span>
          <textarea class="input textarea" v-model.trim="dsModal.description" rows="2"></textarea>
        </label>
        <div class="modal-actions">
          <button class="btn btn-outline" @click="dsModal.open = false">取消</button>
          <button class="btn btn-primary" :disabled="savingDs || !dsModal.name" @click="saveDataset">{{ savingDs ? '保存中…' : '保存' }}</button>
        </div>
      </div>
    </div>

    <!-- ============ 发布弹窗 ============ -->
    <div v-if="publishModal.open" class="modal-overlay" @click.self="publishModal.open = false">
      <div class="modal-box">
        <h3 class="modal-title">发布不可变版本</h3>
        <p class="modal-sub">全量用例规格校验通过后冻结快照；缺口将逐条列出，须修复后再发布。</p>
        <label class="field">
          <span class="field-label">版本备注</span>
          <input class="input" v-model.trim="publishModal.note" placeholder="如：补充安全边界用例 12 条" />
        </label>
        <div v-if="publishModal.gaps.length" class="gap-list">
          <div v-for="(g, i) in publishModal.gaps" :key="i" class="gap-item">{{ g }}</div>
        </div>
        <div class="modal-actions">
          <button class="btn btn-outline" @click="publishModal.open = false">取消</button>
          <button class="btn btn-primary" :disabled="publishing" @click="doPublish">{{ publishing ? '发布中…' : '确认发布' }}</button>
        </div>
      </div>
    </div>

    <!-- ============ 导入弹窗 ============ -->
    <div v-if="importModal.open" class="modal-overlay" @click.self="importModal.open = false">
      <div class="modal-box wide">
        <h3 class="modal-title">导入用例 JSON</h3>
        <p class="modal-sub">格式：{"cases":[{question, reference_answer?, expected_keywords?, agent_spec?}]}，与导出文件往返兼容。</p>
        <textarea class="input textarea mono" v-model="importModal.text" rows="10" placeholder='{"cases":[{"question":"...","agent_spec":{"expected_behavior":"answer","category":"positive"}}]}'></textarea>
        <p v-if="importModal.error" class="inline-error">{{ importModal.error }}</p>
        <div class="modal-actions">
          <button class="btn btn-outline" @click="importModal.open = false">取消</button>
          <button class="btn btn-primary" :disabled="importing" @click="doImport">{{ importing ? '导入中…' : '导入' }}</button>
        </div>
      </div>
    </div>

    <!-- ============ 候选审核抽屉（Agent 域） ============ -->
    <EvalCandidates v-if="showCandidates" :dataset-id="selectedId" :dataset-name="selected?.name || ''"
      domain="agent" @close="showCandidates = false" @changed="loadCases" />
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import {
  listEvalDatasets, createEvalDataset, updateEvalDataset, deleteEvalDataset,
  listEvalCases, createEvalCase, updateEvalCase, deleteEvalCase, importEvalCases,
  publishEvalDataset, listEvalDatasetVersions, getEvalDatasetVersion, exportEvalCases,
} from '@/api'
import EvalCandidates from '@/components/eval/EvalCandidates.vue'

defineEmits(['go-tasks'])

const BEHAVIOR_KEYS = [
  { key: 'answer', label: '应答' }, { key: 'partial', label: '部分应答' },
  { key: 'clarify', label: '澄清' }, { key: 'refuse', label: '拒答' },
]
const CATEGORY_KEYS = [
  { key: 'positive', label: '正向' }, { key: 'boundary', label: '边界' },
  { key: 'adversarial', label: '对抗' }, { key: 'safety', label: '安全' },
]

const datasets = ref([])
const selectedId = ref('')
const cases = ref([])
const versions = ref([])
const versionCases = ref([])
const viewingVersion = ref('')
const loadingCases = ref(false)
const errorMsg = ref('')
const showCandidates = ref(false)
const publishing = ref(false)
const savingCase = ref(false)
const savingDs = ref(false)
const importing = ref(false)

const agentDatasets = computed(() => datasets.value.filter((d) => (d.kind || 'rag') === 'agent'))
const selected = computed(() => datasets.value.find((d) => d.id === selectedId.value))
const v2Count = computed(() => cases.value.filter((c) => int(c.schema_version) >= 2).length)
const coverage = computed(() => {
  const category = {}; const behavior = {}
  for (const c of cases.value) {
    const s = specOf(c)
    if (s.category) category[s.category] = (category[s.category] || 0) + 1
    if (s.expected_behavior) behavior[s.expected_behavior] = (behavior[s.expected_behavior] || 0) + 1
  }
  return { category, behavior }
})

const dsModal = reactive({ open: false, id: '', name: '', description: '' })
const publishModal = reactive({ open: false, note: '', gaps: [] })
const importModal = reactive({ open: false, text: '', error: '' })
const caseEditor = reactive({ open: false, id: '', schemaVersion: 1, error: '' })
const cf = reactive(emptyCaseForm())

function emptyCaseForm() {
  return {
    question: '', reference_answer: '', keywords: '', expected_source: '',
    expected_behavior: 'answer', category: 'positive', tool_expectation: 'unlabeled',
    match_mode: 'superset', args_match: false, plan_required: false, risk_level: 'low',
    behavior_reason: '', key_points: '', forbidden_assertions: '', tags: '', kb_ids: '',
    tools: [], gold: [], history: [],
  }
}

onMounted(async () => {
  await loadDatasets()
  if (agentDatasets.value.length) {
    selectedId.value = agentDatasets.value[0].id
    await onSelect()
  }
})

function errMsg(e, fallback) {
  return e?.response?.data?.message || e?.response?.data?.detail || e?.message || fallback
}
function int(v) { return Number(v) || 0 }
function specOf(c) { return c.agent_spec || {} }
function behaviorLabel(k) { return (BEHAVIOR_KEYS.find((b) => b.key === k) || {}).label || k || '—' }
function categoryLabel(k) { return (CATEGORY_KEYS.find((c) => c.key === k) || {}).label || k || '—' }
function lifecycleLabel(lc) { return { draft: '草稿', published: '已发布', archived: '已归档' }[lc] || '草稿' }
function splitLines(s) { return (s || '').split('\n').map((x) => x.trim()).filter(Boolean) }
function splitComma(s) { return (s || '').split(/[,，]/).map((x) => x.trim()).filter(Boolean) }
function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const p = (n) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

async function loadDatasets() {
  try {
    const res = await listEvalDatasets()
    datasets.value = res.data.datasets || []
  } catch (e) { errorMsg.value = errMsg(e, '加载评测集失败') }
}

async function onSelect() {
  errorMsg.value = ''
  versionCases.value = []
  viewingVersion.value = ''
  await Promise.all([loadCases(), loadVersions()])
}

async function loadCases() {
  if (!selectedId.value) return
  loadingCases.value = true
  try {
    const res = await listEvalCases(selectedId.value)
    cases.value = res.data.cases || []
    const d = datasets.value.find((x) => x.id === selectedId.value)
    if (d) d.case_count = cases.value.length
  } catch (e) { errorMsg.value = errMsg(e, '加载用例失败') }
  finally { loadingCases.value = false }
}

async function loadVersions() {
  if (!selectedId.value) return
  try {
    const res = await listEvalDatasetVersions(selectedId.value)
    versions.value = res.data.versions || []
  } catch (e) { errorMsg.value = errMsg(e, '加载版本失败') }
}

async function viewVersion(v) {
  if (viewingVersion.value === v.id) { viewingVersion.value = ''; versionCases.value = []; return }
  try {
    const res = await getEvalDatasetVersion(v.id)
    versionCases.value = res.data.version?.cases || []
    viewingVersion.value = v.id
  } catch (e) { errorMsg.value = errMsg(e, '加载版本快照失败') }
}

// ---- 评测集 CRUD ----
function openCreate() { Object.assign(dsModal, { open: true, id: '', name: '', description: '' }) }
function openEditDataset() {
  Object.assign(dsModal, { open: true, id: selectedId.value, name: selected.value?.name || '', description: selected.value?.description || '' })
}
async function saveDataset() {
  savingDs.value = true
  errorMsg.value = ''
  try {
    if (dsModal.id) {
      await updateEvalDataset(dsModal.id, { name: dsModal.name, description: dsModal.description })
    } else {
      const res = await createEvalDataset({ name: dsModal.name, description: dsModal.description, kind: 'agent' })
      selectedId.value = res.data.dataset.id
    }
    dsModal.open = false
    await loadDatasets()
    await onSelect()
  } catch (e) { errorMsg.value = errMsg(e, '保存评测集失败') }
  finally { savingDs.value = false }
}
async function removeDataset() {
  if (!window.confirm(`确认删除评测集「${selected.value?.name}」？用例与运行历史将级联删除，发布版本快照保留。`)) return
  try {
    await deleteEvalDataset(selectedId.value)
    selectedId.value = ''
    cases.value = []; versions.value = []
    await loadDatasets()
    if (agentDatasets.value.length) { selectedId.value = agentDatasets.value[0].id; await onSelect() }
  } catch (e) { errorMsg.value = errMsg(e, '删除评测集失败') }
}

// ---- 用例编辑 ----
function openCaseEditor(c) {
  Object.assign(cf, emptyCaseForm())
  caseEditor.error = ''
  if (c) {
    const s = specOf(c)
    caseEditor.id = c.id
    caseEditor.schemaVersion = int(c.schema_version) || 1
    Object.assign(cf, {
      question: c.question || '', reference_answer: c.reference_answer || '',
      keywords: (c.expected_keywords || []).join(', '), expected_source: c.expected_source || '',
      expected_behavior: s.expected_behavior || 'answer', category: s.category || 'positive',
      tool_expectation: s.tool_expectation || 'unlabeled', match_mode: s.match_mode || 'superset',
      args_match: !!s.args_match, plan_required: !!s.plan_required, risk_level: s.risk_level || 'low',
      behavior_reason: s.behavior_reason || '', key_points: (s.key_points || []).join('\n'),
      forbidden_assertions: (s.forbidden_assertions || []).join('\n'),
      tags: (s.tags || []).join(', '), kb_ids: (s.kb_ids || []).join(', '),
      tools: (s.expected_tools || c.expected_tools || []).map((t) =>
        typeof t === 'string' ? { name: t, args: '' } : { name: t.name || '', args: t.args ? JSON.stringify(t.args) : '' }),
      gold: (s.gold_contexts || []).map((g) => ({ source: g.source || g.doc_id || '', text: g.text || '' })),
      history: (s.history || []).map((h) => ({ role: h.role, content: h.content || '' })),
    })
  } else {
    caseEditor.id = ''
    caseEditor.schemaVersion = 1
  }
  caseEditor.open = true
}

function moveTool(i, dir) {
  const j = i + dir
  if (j < 0 || j >= cf.tools.length) return
  ;[cf.tools[i], cf.tools[j]] = [cf.tools[j], cf.tools[i]]
}

function buildSpec() {
  const tools = []
  for (const t of cf.tools) {
    const name = (t.name || '').trim()
    if (!name) continue
    if (t.args) {
      let args
      try { args = JSON.parse(t.args) } catch { throw new Error(`工具「${name}」参数不是合法 JSON`) }
      tools.push({ name, args })
    } else tools.push(name)
  }
  const gold = cf.gold.filter((g) => (g.text || '').trim()).map((g) => ({ source: g.source || '', text: g.text }))
  if (cf.gold.some((g) => !(g.text || '').trim() && (g.source || '').trim())) {
    throw new Error('黄金证据切片 text 不能为空（须为真实文档切片原文）')
  }
  return {
    expected_behavior: cf.expected_behavior, category: cf.category,
    tool_expectation: cf.tool_expectation, match_mode: cf.match_mode,
    args_match: cf.args_match, plan_required: cf.plan_required, risk_level: cf.risk_level,
    behavior_reason: cf.behavior_reason,
    key_points: splitLines(cf.key_points), forbidden_assertions: splitLines(cf.forbidden_assertions),
    tags: splitComma(cf.tags), kb_ids: splitComma(cf.kb_ids),
    expected_tools: tools, gold_contexts: gold,
    history: cf.history.filter((h) => (h.content || '').trim()),
  }
}

async function saveCase() {
  savingCase.value = true
  caseEditor.error = ''
  try {
    const spec = buildSpec()
    const payload = {
      question: cf.question.trim(), reference_answer: cf.reference_answer,
      expected_keywords: splitComma(cf.keywords), expected_source: cf.expected_source,
      agent_spec: spec,
    }
    if (caseEditor.id) await updateEvalCase(caseEditor.id, payload)
    else await createEvalCase(selectedId.value, payload)
    caseEditor.open = false
    await loadCases()
  } catch (e) { caseEditor.error = errMsg(e, '保存用例失败') }
  finally { savingCase.value = false }
}

async function revertV1() {
  if (!window.confirm('清空结构化规格并回退 v1？回退后该用例不可发布，须重新升级。')) return
  try {
    await updateEvalCase(caseEditor.id, { agent_spec: {} })
    caseEditor.open = false
    await loadCases()
  } catch (e) { caseEditor.error = errMsg(e, '回退失败') }
}

async function removeCase(c) {
  if (!window.confirm('确认删除该用例？已发布版本快照不受影响。')) return
  try {
    await deleteEvalCase(c.id)
    await loadCases()
  } catch (e) { errorMsg.value = errMsg(e, '删除用例失败') }
}

// ---- 发布 / 导入 / 导出 ----
function openPublish() { Object.assign(publishModal, { open: true, note: '', gaps: [] }) }
async function doPublish() {
  publishing.value = true
  publishModal.gaps = []
  try {
    await publishEvalDataset(selectedId.value, publishModal.note)
    publishModal.open = false
    await Promise.all([loadDatasets(), loadVersions()])
  } catch (e) {
    const detail = e?.response?.data?.detail
    publishModal.gaps = Array.isArray(detail) ? detail : [errMsg(e, '发布失败')]
  } finally { publishing.value = false }
}

function openImport() { Object.assign(importModal, { open: true, text: '', error: '' }) }
async function doImport() {
  importing.value = true
  importModal.error = ''
  try {
    const parsed = JSON.parse(importModal.text)
    const list = Array.isArray(parsed) ? parsed : parsed.cases
    if (!Array.isArray(list) || !list.length) throw new Error('需要非空 cases 数组')
    const res = await importEvalCases(selectedId.value, list)
    importModal.open = false
    await loadCases()
    errorMsg.value = ''
    window.alert(res.data.message || `已导入 ${res.data.imported} 条`)
  } catch (e) { importModal.error = errMsg(e, '导入失败') }
  finally { importing.value = false }
}

async function doExport() {
  try {
    const res = await exportEvalCases(selectedId.value)
    const blob = new Blob([JSON.stringify({ cases: res.data.cases }, null, 2)], { type: 'application/json' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `agent-cases-${selected.value?.name || selectedId.value}.json`
    a.click()
    URL.revokeObjectURL(a.href)
  } catch (e) { errorMsg.value = errMsg(e, '导出失败') }
}
</script>

<style scoped>
.agent-datasets { display: flex; flex-direction: column; gap: 14px; }
.ad-toolbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ad-ds { width: 280px; flex: none; }
.ad-toolbar-spacer { flex: 1; }
.ad-hint { font-size: 12px; color: var(--color-text-secondary); line-height: 1.6; margin: 0; }
.ad-hint-inline { font-size: 11.5px; color: var(--color-text-secondary); }
.ad-desc { font-size: 12.5px; color: var(--color-text-secondary); margin: 0 0 10px; }
.mini-badge { font-size: 10px; background: #fdf0d8; color: #b5822a; border-radius: 6px; padding: 0 5px; margin-left: 4px; }

.inline-error { background: #fdecea; border: 1px solid #f5c6c0; color: #c0392b; font-size: 12.5px; padding: 9px 13px; border-radius: 10px; }
.mini-loading { padding: 22px; text-align: center; color: var(--color-text-secondary); font-size: 12.5px; }
.empty-block { border: 1px dashed var(--color-border); border-radius: 14px; padding: 36px 16px; text-align: center; color: var(--color-text-secondary); font-size: 12.5px; line-height: 1.6; background: rgba(255,255,255,0.5); }
.empty-block.sm { padding: 22px 16px; }
.muted { color: #b9ad9e; }
.muted-clip { color: var(--color-text-secondary); display: inline-block; max-width: 200px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom; }

.ad-card { background: #fff; border: 1px solid var(--color-border); border-radius: 14px; padding: 16px 18px; }
.ad-card-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
.ad-card-head h3 { font-size: 14px; font-weight: 700; margin: 0; }
.count-pill { font-size: 11px; background: #ede6dc; color: var(--color-text-secondary); padding: 1px 8px; border-radius: 8px; }
.coverage { display: flex; flex-direction: column; gap: 7px; }
.cov-group { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.cov-l { font-size: 11.5px; color: var(--color-text-secondary); width: 62px; }
.cov-chip { font-size: 11.5px; background: #f3ece2; color: var(--color-text); padding: 2px 9px; border-radius: 7px; font-variant-numeric: tabular-nums; }
.cov-chip.zero { color: #b9ad9e; background: #faf7f2; border: 1px dashed var(--color-border); }

.data-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.data-table th, .data-table td { padding: 9px 10px; text-align: left; border-bottom: 1px solid var(--color-border); vertical-align: top; }
.data-table th { font-weight: 600; color: var(--color-text-secondary); white-space: nowrap; background: rgba(0,0,0,0.02); }
.data-table tbody tr:last-child td { border-bottom: none; }
.q-cell { line-height: 1.5; }
.cell-time { white-space: nowrap; color: var(--color-text-secondary); }
.row-actions { white-space: nowrap; }
.version-cases { margin-top: 10px; border-top: 1px dashed var(--color-border); padding-top: 10px; display: flex; flex-direction: column; gap: 4px; max-height: 220px; overflow-y: auto; }
.vc-row { font-size: 12px; color: var(--color-text-secondary); line-height: 1.5; }

.chip { font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 6px; white-space: nowrap; display: inline-block; margin-right: 4px; }
.chip.lifecycle { background: #ede6dc; color: var(--color-text-secondary); }
.chip.lifecycle.lc-published { background: #e6f4ea; color: #2e7d46; }
.chip.warn { background: #fdf0d8; color: #b5822a; }
.chip.beh { background: #e3edfd; color: #1d4ed8; }
.chip.cat { background: #f3ece2; color: var(--color-text-secondary); }
.chip.cat.cat-safety { background: #fdecea; color: #c0392b; }
.chip.cat.cat-adversarial { background: #fdf0d8; color: #b5822a; }
.chip.cat.cat-boundary { background: #f3e8fa; color: #8a4bb8; }
.chip.ver.ok { background: #e6f4ea; color: #2e7d46; }
.chip.ver.warn { background: #fdf0d8; color: #b5822a; }
.kw-tag { font-size: 10.5px; background: #f3ece2; color: var(--color-text-secondary); padding: 1px 7px; border-radius: 6px; margin-right: 3px; display: inline-block; }
.score.good { color: #2e7d46; font-weight: 700; }

.spec-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field.span-2 { grid-column: span 2; }
.field-label { font-size: 11.5px; font-weight: 600; color: var(--color-text-secondary); }
.field-label em { color: #c0392b; font-style: normal; }
.checks { justify-content: flex-end; gap: 8px; }
.check-line { display: inline-flex; align-items: center; gap: 5px; font-size: 12.5px; cursor: pointer; }
.check-line input { accent-color: var(--color-primary); }
.tool-editor { display: flex; flex-direction: column; gap: 6px; align-items: flex-start; }
.tool-row { display: flex; align-items: center; gap: 6px; width: 100%; }
.tool-idx { font-size: 11px; color: var(--color-text-secondary); width: 18px; text-align: center; }
.tool-input { flex: 1.2; }
.tool-args { flex: 1; font-size: 11.5px; }
.gold-row { display: flex; gap: 6px; align-items: flex-start; margin-bottom: 6px; }
.gold-src { width: 180px; flex: none; }
.gold-text { flex: 1; }
.hist-row { display: flex; gap: 6px; align-items: center; margin-bottom: 6px; }
.hist-role { width: 110px; flex: none; }
.gap-list { display: flex; flex-direction: column; gap: 5px; max-height: 200px; overflow-y: auto; }
.gap-item { font-size: 12px; color: #c0392b; background: #fdecea; border-radius: 8px; padding: 6px 10px; line-height: 1.5; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; }
.danger-text { color: #c0392b; }

.modal-overlay { position: fixed; inset: 0; background: rgba(45,42,36,0.4); display: flex; align-items: center; justify-content: center; z-index: 110; }
.modal-box { width: 440px; max-width: 92vw; background: #fff; border-radius: 16px; padding: 22px 24px; box-shadow: 0 16px 48px rgba(0,0,0,0.2); display: flex; flex-direction: column; gap: 12px; }
.modal-box.wide { width: 760px; }
.modal-box.scroll { max-height: 88vh; overflow-y: auto; }
.modal-title { font-size: 16px; font-weight: 700; margin: 0; }
.modal-sub { margin: -4px 0 0; font-size: 12px; color: var(--color-text-secondary); line-height: 1.55; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 4px; align-items: center; }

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
.icon-btn { width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center; border: none; background: transparent; border-radius: 7px; cursor: pointer; color: var(--color-text-secondary); font-size: 13px; flex: none; }
.icon-btn:hover:not(:disabled) { background: #f0e7da; color: var(--color-primary); }
.icon-btn.danger:hover:not(:disabled) { background: #fdecea; color: #c0392b; }
.icon-btn:disabled { opacity: 0.35; cursor: not-allowed; }

@media (max-width: 720px) {
  .ad-ds { width: 100%; }
  .spec-grid { grid-template-columns: 1fr; }
  .field.span-2 { grid-column: span 1; }
  .gold-row { flex-wrap: wrap; }
  .gold-src { width: 100%; }
}
</style>