<template>
  <div class="agent-profiles">
    <div class="ap-toolbar">
      <p class="ap-hint">
        评估器组合声明指标、评分方向、阈值与裁判配置。<b>核心组合</b>回答「对不对 / 有没有编造 / 能否溯源 / 该不该回答」；
        过程 / 检索组合按需互补。组合<b>发布后不可原地改变</b>，修订需再发布新版本。
      </p>
      <button class="btn btn-primary sm" @click="openCreate">＋ 新建组合</button>
      <button class="btn btn-ghost sm" :disabled="loading" @click="loadAll">刷新</button>
    </div>
    <p v-if="errorMsg" class="inline-error">{{ errorMsg }}</p>

    <!-- 注册表 + 三套模板 -->
    <section class="ap-card">
      <div class="ap-card-head"><h3>指标注册表与组合模板</h3></div>
      <div class="tpl-row">
        <div v-for="tpl in templates" :key="tpl.key" class="tpl-card">
          <span class="tpl-name">{{ tpl.label }}</span>
          <span class="tpl-desc">{{ tpl.desc }}</span>
          <div class="tpl-metrics">
            <span v-for="m in tpl.metrics" :key="m" class="metric-chip" :title="metricTitle(m)">
              {{ metricLabel(m) }}<em v-if="registry[m] && registry[m].direction === 'lower'">↓</em>
            </span>
          </div>
          <button class="btn btn-outline xs" @click="useTemplate(tpl)">以此新建</button>
        </div>
      </div>
      <details class="registry-details">
        <summary>展开全部指标（方向 / 阈值 / 必测）</summary>
        <table class="data-table">
          <thead><tr><th>指标</th><th>层</th><th>方向</th><th>默认阈值</th><th>必测</th></tr></thead>
          <tbody>
            <tr v-for="(meta, key) in registry" :key="key">
              <td>{{ meta.label }} <span class="muted">{{ key }}</span></td>
              <td>{{ layerLabel(meta.layer) }}</td>
              <td>{{ meta.direction === 'lower' ? '越低越好 ↓' : '越高越好 ↑' }}</td>
              <td>{{ meta.threshold }}</td>
              <td>{{ meta.required ? '是' : '否' }}</td>
            </tr>
          </tbody>
        </table>
      </details>
    </section>

    <!-- 组合列表 -->
    <section class="ap-card">
      <div class="ap-card-head"><h3>我的组合 <span class="count-pill">{{ profiles.length }}</span></h3></div>
      <div v-if="loading && !profiles.length" class="mini-loading">加载中…</div>
      <div v-else-if="!profiles.length" class="empty-block sm"><p>还没有组合，从上方模板新建</p></div>
      <div v-else class="profile-list">
        <div v-for="p in profiles" :key="p.id" class="profile-card">
          <div class="pc-head">
            <span class="pc-name">{{ p.name }}</span>
            <span class="status-pill sm" :class="p.status">{{ p.status === 'published' ? '已发布' : '草稿' }}</span>
            <span class="pc-actions">
              <button class="icon-btn" title="编辑" @click="openEdit(p)">✎</button>
              <button class="icon-btn" title="发布新版本" @click="publish(p)">⬆</button>
              <button class="icon-btn danger" title="删除" @click="remove(p)">✕</button>
            </span>
          </div>
          <p class="pc-desc">{{ p.description || '暂无描述' }}</p>
          <div class="pc-metrics">
            <span v-for="m in (p.config.metrics || [])" :key="m" class="metric-chip">{{ metricLabel(m) }}</span>
          </div>
          <div class="pc-foot">
            <span class="muted">裁判：{{ p.config.judge_model || '默认路由' }}</span>
            <span v-if="p.versions && p.versions.length" class="muted">
              版本 v{{ p.versions[0].version }}（共 {{ p.versions.length }}）
            </span>
            <span v-else class="muted">未发布</span>
          </div>
        </div>
      </div>
    </section>

    <!-- 新建/编辑弹窗 -->
    <div v-if="showForm" class="modal-overlay" @click.self="showForm = false">
      <div class="modal-box wide">
        <h3 class="modal-title">{{ editingId ? '编辑组合' : '新建组合' }}</h3>
        <label class="field"><span class="field-label">名称 <em>*</em></span>
          <input class="input" v-model.trim="form.name" placeholder="如：企业知识问答核心组合" /></label>
        <label class="field"><span class="field-label">描述</span>
          <textarea class="input textarea" v-model.trim="form.description" rows="2"></textarea></label>
        <div class="field">
          <span class="field-label">选择指标（至少一个；未知指标将被拒绝）</span>
          <div class="metric-picker">
            <label v-for="(meta, key) in registry" :key="key" class="mp-item" :class="{ on: form.metrics.includes(key) }">
              <input type="checkbox" :value="key" v-model="form.metrics" />
              <span>{{ meta.label }}<em v-if="meta.direction === 'lower'">↓</em></span>
            </label>
          </div>
        </div>
        <div class="form-row">
          <label class="field"><span class="field-label">裁判模型（留空=默认路由）</span>
            <input class="input" v-model.trim="form.judge_model" placeholder="如：gpt-4o-mini" /></label>
        </div>
        <label class="field"><span class="field-label">GEval 业务准则（可选）</span>
          <textarea class="input textarea" v-model.trim="form.geval_criteria" rows="2"></textarea></label>
        <p v-if="formError" class="inline-error">{{ formError }}</p>
        <div class="modal-actions">
          <button class="btn btn-outline" @click="showForm = false">取消</button>
          <button class="btn btn-primary" :disabled="saving || !form.name || !form.metrics.length" @click="save">
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import {
  getAgentMetricRegistry, listAgentProfiles, createAgentProfile,
  updateAgentProfile, deleteAgentProfile, publishAgentProfile,
} from '@/api'

const registry = ref({})
const core = ref([])
const process = ref([])
const retrieval = ref([])
const profiles = ref([])
const loading = ref(false)
const errorMsg = ref('')

const templates = computed(() => [
  { key: 'core', label: '企业知识问答核心组合', metrics: core.value,
    desc: '默认。正确性 / 要点 / 忠实度 / 引用 / 边界 / 安全。' },
  { key: 'process', label: 'Agent 过程组合', metrics: process.value,
    desc: '任务完成 / 工具 / 参数 / 轨迹 / 步骤效率 / 规划。' },
  { key: 'retrieval', label: '检索诊断组合', metrics: retrieval.value,
    desc: '上下文精确率 / 召回率 / 黄金片段命中（归因用）。' },
])

function metricLabel(m) { return registry.value[m]?.label || m }
function metricTitle(m) {
  const meta = registry.value[m]
  return meta ? `${meta.label} · ${meta.direction === 'lower' ? '越低越好' : '越高越好'} · 阈值 ${meta.threshold}` : m
}
function layerLabel(l) { return { result: '结果', process: '过程', safety: '安全', retrieval: '检索' }[l] || l }
function errMsg(e, fb) { return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fb }

async function loadAll() {
  loading.value = true
  errorMsg.value = ''
  try {
    const [reg, prof] = await Promise.all([getAgentMetricRegistry(), listAgentProfiles()])
    registry.value = reg.data.registry || {}
    core.value = reg.data.core || []
    process.value = reg.data.process || []
    retrieval.value = reg.data.retrieval || []
    profiles.value = prof.data.profiles || []
  } catch (e) {
    errorMsg.value = errMsg(e, '加载组合失败')
  } finally {
    loading.value = false
  }
}
onMounted(loadAll)

// ---- 表单 ----
const showForm = ref(false)
const editingId = ref('')
const saving = ref(false)
const formError = ref('')
const form = reactive({ name: '', description: '', metrics: [], judge_model: '', geval_criteria: '' })

function resetForm() {
  form.name = ''; form.description = ''; form.metrics = []
  form.judge_model = ''; form.geval_criteria = ''; formError.value = ''
}
function openCreate() { editingId.value = ''; resetForm(); showForm.value = true }
function useTemplate(tpl) {
  editingId.value = ''; resetForm()
  form.name = tpl.label; form.metrics = [...tpl.metrics]
  showForm.value = true
}
function openEdit(p) {
  editingId.value = p.id
  form.name = p.name; form.description = p.description || ''
  form.metrics = [...(p.config.metrics || [])]
  form.judge_model = p.config.judge_model || ''
  form.geval_criteria = p.config.geval_criteria || ''
  formError.value = ''; showForm.value = true
}
async function save() {
  saving.value = true; formError.value = ''
  const config = { metrics: form.metrics, judge_model: form.judge_model, geval_criteria: form.geval_criteria }
  try {
    if (editingId.value) {
      await updateAgentProfile(editingId.value, { name: form.name, description: form.description, config })
    } else {
      await createAgentProfile({ name: form.name, description: form.description, config })
    }
    showForm.value = false
    await loadAll()
  } catch (e) {
    formError.value = errMsg(e, '保存失败')
  } finally {
    saving.value = false
  }
}
async function publish(p) {
  if (!window.confirm(`发布「${p.name}」为新版本？发布后不可原地修改。`)) return
  try {
    await publishAgentProfile(p.id)
    await loadAll()
  } catch (e) { errorMsg.value = errMsg(e, '发布失败') }
}
async function remove(p) {
  if (!window.confirm(`确认删除组合「${p.name}」？已被任务引用的组合不能删除。`)) return
  try {
    await deleteAgentProfile(p.id)
    await loadAll()
  } catch (e) { errorMsg.value = errMsg(e, '删除失败') }
}
</script>

<style scoped>
.agent-profiles { display: flex; flex-direction: column; gap: 14px; }
.ap-toolbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ap-hint { flex: 1; min-width: 240px; font-size: 12px; color: var(--color-text-secondary); line-height: 1.6; margin: 0; }
.ap-hint b { color: var(--color-text); }
.ap-card { background: #fff; border: 1px solid var(--color-border); border-radius: 14px; padding: 16px 18px; }
.ap-card-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.ap-card-head h3 { font-size: 14px; font-weight: 700; margin: 0; }
.count-pill { font-size: 11px; background: #ede6dc; color: var(--color-text-secondary); padding: 1px 8px; border-radius: 8px; }
.inline-error { background: #fdecea; border: 1px solid #f5c6c0; color: #c0392b; font-size: 12.5px; padding: 9px 13px; border-radius: 10px; }
.mini-loading { padding: 22px; text-align: center; color: var(--color-text-secondary); font-size: 12.5px; }
.empty-block { border: 1px dashed var(--color-border); border-radius: 14px; padding: 22px 16px; text-align: center; color: var(--color-text-secondary); font-size: 12.5px; }
.muted { color: #b9ad9e; font-size: 11.5px; }

.tpl-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
.tpl-card { border: 1px solid var(--color-border); border-radius: 12px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; background: #fffdfa; }
.tpl-name { font-size: 13px; font-weight: 700; }
.tpl-desc { font-size: 11.5px; color: var(--color-text-secondary); line-height: 1.5; }
.tpl-metrics { display: flex; flex-wrap: wrap; gap: 4px; }
.metric-chip { background: #e3edfd; color: #1d4ed8; font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 6px; }
.metric-chip em { font-style: normal; color: #c0392b; }
.registry-details { margin-top: 12px; }
.registry-details summary { cursor: pointer; font-size: 12px; color: var(--color-primary); font-weight: 600; }

.profile-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }
.profile-card { border: 1px solid var(--color-border); border-radius: 12px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.pc-head { display: flex; align-items: center; gap: 8px; }
.pc-name { font-size: 13px; font-weight: 700; flex: 1; }
.pc-actions { display: flex; gap: 2px; }
.pc-desc { font-size: 11.5px; color: var(--color-text-secondary); margin: 0; line-height: 1.5; }
.pc-metrics { display: flex; flex-wrap: wrap; gap: 4px; }
.pc-foot { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; }

.data-table { width: 100%; border-collapse: collapse; font-size: 12.5px; margin-top: 10px; }
.data-table th, .data-table td { padding: 8px 10px; text-align: left; border-bottom: 1px solid var(--color-border); }
.data-table th { font-weight: 600; color: var(--color-text-secondary); background: rgba(0,0,0,0.02); }

.status-pill { font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 20px; background: #ede6dc; color: var(--color-text-secondary); }
.status-pill.published { background: #e6f4ea; color: #2e7d46; }
.status-pill.draft { background: #fdf0d8; color: #b5822a; }

.modal-overlay { position: fixed; inset: 0; background: rgba(45,42,36,0.4); display: flex; align-items: center; justify-content: center; z-index: 110; }
.modal-box { width: 440px; max-width: 92vw; max-height: 90vh; overflow-y: auto; background: #fff; border-radius: 16px; padding: 22px 24px; box-shadow: 0 16px 48px rgba(0,0,0,0.2); display: flex; flex-direction: column; gap: 12px; }
.modal-box.wide { width: 560px; }
.modal-title { font-size: 16px; font-weight: 700; margin: 0; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 4px; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field-label { font-size: 11.5px; font-weight: 600; color: var(--color-text-secondary); }
.field-label em { color: #c0392b; font-style: normal; }
.form-row { display: flex; gap: 12px; }
.form-row .field { flex: 1; }
.metric-picker { display: flex; flex-wrap: wrap; gap: 6px; }
.mp-item { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; border: 1px solid var(--color-border); border-radius: 8px; padding: 4px 9px; cursor: pointer; }
.mp-item.on { border-color: var(--color-primary); background: #fdf6ec; }
.mp-item input { accent-color: var(--color-primary); }
.mp-item em { font-style: normal; color: #c0392b; }

.input { width: 100%; padding: 9px 11px; font-size: 13px; border: 1px solid var(--color-border); border-radius: 9px; background: #fffdfa; color: var(--color-text); outline: none; font-family: inherit; box-sizing: border-box; }
.input:focus { border-color: var(--color-primary); background: #fff; }
.textarea { resize: vertical; line-height: 1.55; }
.btn { display: inline-flex; align-items: center; gap: 6px; border: 1px solid transparent; cursor: pointer; border-radius: 9px; font-weight: 600; font-size: 13px; padding: 9px 16px; transition: all 0.16s; font-family: inherit; }
.btn.sm { padding: 6px 12px; font-size: 12.5px; }
.btn.xs { padding: 4px 10px; font-size: 11.5px; }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
.btn-primary { background: linear-gradient(135deg, #c98a4b, #d9a76a); color: #fff; }
.btn-outline { background: #fff; border-color: var(--color-border); color: var(--color-text-secondary); }
.btn-outline:hover:not(:disabled) { border-color: var(--color-primary); color: var(--color-primary); }
.btn-ghost { background: transparent; color: var(--color-text-secondary); }
.icon-btn { width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center; border: none; background: transparent; border-radius: 7px; cursor: pointer; color: var(--color-text-secondary); font-size: 13px; }
.icon-btn:hover:not(:disabled) { background: #f0e7da; color: var(--color-primary); }
.icon-btn.danger:hover:not(:disabled) { background: #fdecea; color: #c0392b; }
</style>