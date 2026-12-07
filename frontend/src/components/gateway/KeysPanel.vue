<template>
  <div class="panel">
    <!-- ============ 子项：密钥与配额 ============ -->
    <template v-if="section === 'list'">
      <div class="panel-head">
        <div class="panel-intro">
          <h2>访问密钥 · 配额（下游鉴权）</h2>
          <p>
            为每个下游用户 / 应用生成独立的本地访问密钥（<code>sk-jzrm-...</code>），可设置 Token 与请求次数配额、限定可访问模型。
            本页密钥仅供<strong>调用方接入本网关</strong>使用；上游厂商密钥在「上游管理」处维护，两者方向不同、互不通用。
            <strong>明文密钥仅在创建时展示一次</strong>，请及时复制保存。
          </p>
        </div>
        <button class="btn btn-primary" @click="openCreate">+ 生成密钥</button>
      </div>

      <p v-if="errorMsg" class="err-tip">{{ errorMsg }}</p>
      <div v-if="loading" class="mini-loading">加载密钥中…</div>
      <div v-else-if="!keys.length" class="mini-empty">还没有密钥。生成一个下游访问密钥以开始调用网关。</div>

      <div v-else class="table-scroll">
      <table class="key-table">
        <thead>
          <tr>
            <th>名称</th><th>类型</th><th>密钥前缀</th><th class="num">Token 用量</th><th class="num">请求用量</th>
            <th>每用户日限额 / 流控</th><th>可访问模型</th><th>状态</th><th>最近使用</th><th class="ops">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="k in keys" :key="k.id">
            <td class="k-name">
              {{ k.name }}
              <div v-if="k.key_type === 'user' && k.bound_users?.length" class="bound-users">
                绑定 {{ k.bound_users.length }} 人：{{ boundNames(k.bound_users) }}
              </div>
            </td>
            <td><span class="type-pill" :class="`tp-${k.key_type}`">{{ k.key_type_label || typeLabel(k.key_type) }}</span></td>
            <td class="mono k-prefix">{{ k.key_prefix }}…</td>
            <td class="num">
              <div class="quota-cell">
                <span>{{ formatNum(k.token_used) }}<template v-if="k.token_quota"> / {{ formatNum(k.token_quota) }}</template></span>
                <div v-if="k.token_quota" class="quota-bar"><div class="quota-fill" :style="{ width: pct(k.token_used, k.token_quota) + '%' }"></div></div>
              </div>
            </td>
            <td class="num">
              <div class="quota-cell">
                <span>{{ formatNum(k.request_count) }}<template v-if="k.request_quota"> / {{ formatNum(k.request_quota) }}</template></span>
                <div v-if="k.request_quota" class="quota-bar"><div class="quota-fill" :style="{ width: pct(k.request_count, k.request_quota) + '%' }"></div></div>
              </div>
            </td>
            <td class="limits-cell">
              <template v-if="k.key_type === 'public'">
                <div v-if="k.daily_token_limit">日 {{ formatNum(k.daily_token_limit) }} Token/人</div>
                <div v-if="k.daily_request_limit">日 {{ formatNum(k.daily_request_limit) }} 次/人</div>
              </template>
              <div v-if="k.rate_per_minute" class="rate-line">{{ k.rate_per_minute }} 次/分</div>
              <span v-if="!k.daily_token_limit && !k.daily_request_limit && !k.rate_per_minute" class="wild">不限</span>
            </td>
            <td>
              <span v-if="!k.allowed_models?.length" class="wild">不限</span>
              <span v-else class="model-chips"><span v-for="m in k.allowed_models" :key="m" class="model-chip">{{ m }}</span></span>
            </td>
            <td>
              <span v-if="k.expired" class="state-pill st-expired">已过期</span>
              <span v-else-if="!k.enabled" class="state-pill st-disabled">已禁用</span>
              <span v-else class="state-pill st-active">启用</span>
            </td>
            <td class="k-time">{{ k.last_used_at ? formatTime(k.last_used_at) : '从未使用' }}</td>
            <td class="ops">
              <button class="icon-btn" @click="openEdit(k)">编辑</button>
              <button class="icon-btn" @click="onReset(k)">重置用量</button>
              <button class="icon-btn" @click="onToggle(k)">{{ k.enabled ? '禁用' : '启用' }}</button>
              <button class="icon-btn danger" @click="onDelete(k)">删除</button>
            </td>
          </tr>
        </tbody>
      </table>
      </div>
    </template>

    <!-- ============ 子项：系统内部密钥（只取内部元数据，不捆绑密钥列表） ============ -->
    <template v-else-if="section === 'internal'">
      <div class="internal-key-card">
        <div class="ik-head">
          <h3>🔧 系统内部调用密钥 · 配置过程</h3>
          <button class="btn btn-ghost sm" :disabled="rotating" @click="onRotateInternal">{{ rotating ? '轮换中…' : '轮换密钥' }}</button>
        </div>
        <ol class="ik-steps">
          <li><strong>自动创建</strong>：业务模块（聊天回答/意图改写/记忆抽取等）首次经网关出网时，<code>keys.ensure_internal_key()</code> 自动生成名为「系统内部调用」的密钥（无限配额、不限模型），无需手工配置；</li>
          <li><strong>存储位置</strong>：明文存于 <code>gateway_settings</code> 表的 <code>internal_key</code> 字段（SQLite，本地信任边界，与上游 api_key 同级）；下方密钥表仅存哈希与前缀；</li>
          <li><strong>携带方式</strong>：每次出网自动以 <code>Authorization: Bearer &lt;内部密钥&gt;</code> 访问本网关 <code>/v1/chat/completions</code>，日志审计中密钥名即「系统内部调用」，业务场景见展开链路的 role；</li>
          <li><strong>自愈与轮换</strong>：密钥行被删除/禁用时下次出网自动重建；点「轮换密钥」生成新密钥并使旧密钥立即失效（新明文仅展示一次）。</li>
        </ol>
        <p v-if="internalError" class="err-tip">{{ internalError }}</p>
        <div v-if="internalLoading" class="mini-loading">加载内部密钥元数据中…</div>
        <div v-else-if="internalMeta.configured" class="ik-meta">
          当前：前缀 <code class="mono">{{ internalMeta.prefix }}…</code>
          · 状态 <strong :class="internalMeta.enabled ? 'ok' : 'bad'">{{ internalMeta.enabled ? '启用' : '已禁用（下次出网自动重建）' }}</strong>
          · 创建 {{ internalMeta.created_at ? formatTime(internalMeta.created_at) : '-' }}
          · 已用 {{ formatNum(internalMeta.request_count) }} 次 / {{ formatNum(internalMeta.token_used) }} Token
        </div>
        <div v-else class="ik-meta">当前：尚未生成（业务模块首次出网时自动创建并回显于此）</div>
      </div>
    </template>

    <!-- 表单弹窗 -->
    <div v-if="showModal" class="modal-mask">
      <div class="modal">
        <div class="modal-head">
          <h3 class="modal-title">{{ editing ? '编辑密钥' : '生成密钥' }}</h3>
          <button class="modal-close" title="关闭" @click="closeModal">×</button>
        </div>
        <div class="form-grid">
          <label class="field span-2">
            <span class="field-label">密钥名称 *（下游用户/应用标识）</span>
            <input v-model.trim="form.name" class="field-input" placeholder="如 张三的桌面客户端" />
          </label>

          <!-- 密钥类型：创建时选择；编辑时不可改（类型决定配额语义） -->
          <div class="field span-2">
            <span class="field-label">密钥类型 *</span>
            <div v-if="!editing" class="type-choose">
              <label class="type-opt" :class="{ active: form.key_type === 'public' }">
                <input type="radio" value="public" v-model="form.key_type" />
                <span class="to-body"><strong>公共密钥</strong><em>全体未分配用户密钥的用户共用；按「每用户」设每日限额与流控</em></span>
              </label>
              <label class="type-opt" :class="{ active: form.key_type === 'user' }">
                <input type="radio" value="user" v-model="form.key_type" />
                <span class="to-body"><strong>用户密钥</strong><em>强制绑定 1 个或多个用户；可设 Token 配额与流控策略</em></span>
              </label>
            </div>
            <div v-else class="type-fixed">当前类型：<span class="type-pill" :class="`tp-${form.key_type}`">{{ typeLabel(form.key_type) }}</span>（类型创建后不可修改）</div>
          </div>

          <!-- 用户密钥：强制绑定用户 -->
          <div v-if="form.key_type === 'user'" class="field span-2">
            <span class="field-label">绑定用户 *（至少 1 个，可多选）</span>
            <div v-if="usersError" class="reg-hint err">{{ usersError }}</div>
            <div v-else-if="!users.length" class="reg-hint">暂无可选用户</div>
            <div v-else class="check-list">
              <label v-for="u in users" :key="u.id" class="check-item">
                <input type="checkbox" :value="String(u.id)" v-model="form.bound_users" />
                <span>{{ u.username }}</span>
                <em>{{ u.role }}</em>
              </label>
            </div>
          </div>

          <label class="field">
            <span class="field-label">Token 软限额（0 = 不限）</span>
            <input v-model.number="form.token_quota" type="number" min="0" class="field-input" />
          </label>
          <label class="field">
            <span class="field-label">请求次数配额（0 = 不限）</span>
            <input v-model.number="form.request_quota" type="number" min="0" class="field-input" />
          </label>

          <!-- 公共密钥：每用户每日限额 -->
          <template v-if="form.key_type === 'public'">
            <label class="field">
              <span class="field-label">每用户每日 Token 限额（0 = 不限）</span>
              <input v-model.number="form.daily_token_limit" type="number" min="0" class="field-input" />
            </label>
            <label class="field">
              <span class="field-label">每用户每日请求限额（0 = 不限）</span>
              <input v-model.number="form.daily_request_limit" type="number" min="0" class="field-input" />
            </label>
          </template>
          <label class="field span-2">
            <span class="field-label">每分钟流控（单密钥请求数上限，0 = 不限）</span>
            <input v-model.number="form.rate_per_minute" type="number" min="0" class="field-input" />
          </label>

          <label class="field span-2">
            <span class="field-label">可访问模型（逗号分隔，留空 = 不限）</span>
            <input v-model.trim="form.modelsText" class="field-input mono" placeholder="gpt-4o-mini, gpt-3.5-turbo" list="gw-model-list" />
            <datalist id="gw-model-list">
              <option v-for="m in models" :key="m" :value="m" />
            </datalist>
          </label>
          <label class="field span-2">
            <span class="field-label">过期时间（留空 = 永不过期）</span>
            <input v-model="form.expires_at" type="datetime-local" class="field-input" />
          </label>
        </div>
        <p class="field-label">Token 为调用后计量，并发与单次响应可能超额，不是硬费用上限。请求次数在进入上游前认领一次，失败不退，渠道重试不重复扣。<strong>公共密钥</strong>额度按「每用户每日」计，用尽提示联系管理员；<strong>用户密钥</strong>配额用尽自动降级公共密钥，不阻断使用。</p>
        <p v-if="formError" class="err-tip">{{ formError }}</p>
        <div class="modal-actions">
          <button class="btn btn-ghost" @click="closeModal">取消</button>
          <button class="btn btn-primary" :disabled="saving" @click="onSave">{{ saving ? '保存中…' : '保存' }}</button>
        </div>
      </div>
    </div>

    <!-- 明文密钥展示（仅一次） -->
    <div v-if="newPlainKey" class="modal-mask">
      <div class="modal">
        <div class="modal-head">
          <h3 class="modal-title">🔑 密钥已生成</h3>
          <button class="modal-close" title="关闭" @click="confirmSavedKey">×</button>
        </div>
        <p class="plain-warn">这是该密钥的<strong>唯一一次</strong>明文展示，数据库仅保存哈希值。请立即复制并妥善保管：</p>
        <div class="plain-key-box">
          <code class="plain-key mono">{{ newPlainKey }}</code>
          <button class="btn btn-ghost sm" @click="copyKey">{{ copied ? '已复制 ✓' : '复制' }}</button>
        </div>
        <p class="plain-hint">
          下游调用示例：<code>curl {{ origin }}/v1/chat/completions -H "Authorization: Bearer &lt;KEY&gt;" -d '{{ '{"model":"gpt-4o-mini","messages":[{"role":"user","content":"hi"}]}' }}'</code>
        </p>
        <div class="modal-actions">
          <button class="btn btn-primary" @click="confirmSavedKey">我已保存</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onActivated, onDeactivated, onUnmounted, inject, watch } from 'vue'
import { useQueryCacheStore } from '@/stores/queryCache'
import {
  listGatewayKeys, createGatewayKey, updateGatewayKey,
  deleteGatewayKey, resetGatewayKey,
  getGatewayInternalKey, rotateGatewayInternalKey, listUsers,
} from '@/api'

const props = defineProps({ section: { type: String, default: 'list' } })
const keys = ref([])
const models = ref([])
const users = ref([])
const usersError = ref('')
const loading = ref(true)
const errorMsg = ref('')
const origin = window.location.origin
// 系统内部出网密钥配置现状（不含明文）；独立加载，不与密钥列表捆绑
const internalMeta = ref({ configured: false, prefix: '', enabled: false, created_at: '', request_count: 0, token_used: 0 })
const internalLoading = ref(false)
const internalError = ref('')
const rotating = ref(false)
let active = true
let loadSeq = 0
let internalSeq = 0

const showModal = ref(false)
const editing = ref(null)
const saving = ref(false)
const formError = ref('')
const newPlainKey = ref('')
const copied = ref(false)
const form = reactive({
  name: '', key_type: 'public', bound_users: [],
  token_quota: 0, request_quota: 0,
  daily_token_limit: 0, daily_request_limit: 0, rate_per_minute: 0,
  modelsText: '', expires_at: '',
})

function formatNum(n) { return (n || 0).toLocaleString('en-US') }
function pct(used, quota) { return quota ? Math.min(100, Math.round((used / quota) * 100)) : 0 }
function typeLabel(t) { return { internal: '系统内部', public: '公共密钥', user: '用户密钥' }[t] || t }
function boundNames(ids) {
  const byId = Object.fromEntries(users.value.map((u) => [String(u.id), u.username]))
  const names = (ids || []).map((id) => byId[String(id)] || id)
  return names.length > 3 ? `${names.slice(0, 3).join('、')} 等 ${names.length} 人` : names.join('、')
}
function formatTime(iso) {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

const queryCache = useQueryCacheStore()

function applyKeys(data) {
  keys.value = data.keys || []
  models.value = data.models || []
}

// 密钥列表：只取密钥列表（绑定人名所需用户数据另由 loadUsers 提供）
async function loadKeys(force = 0) {
  const seq = ++loadSeq
  loading.value = true
  errorMsg.value = ''
  try {
    const data = await queryCache.cachedGet('gateway', { kind: 'keys' },
      async () => (await listGatewayKeys()).data,
      { force: !!force, onRevalidate: (d) => { if (seq === loadSeq && active) applyKeys(d) } })
    if (seq === loadSeq && active) applyKeys(data)
  } catch (e) {
    if (seq === loadSeq && active) errorMsg.value = e.response?.data?.detail || '加载密钥失败'
  } finally {
    if (seq === loadSeq && active) loading.value = false
  }
}

// 内部密钥元数据：独立接口，进入 internal 子项才加载
async function loadInternal(force = 0) {
  const seq = ++internalSeq
  internalLoading.value = true
  internalError.value = ''
  try {
    const data = await queryCache.cachedGet('gateway', { kind: 'internal-key' },
      async () => (await getGatewayInternalKey()).data,
      { force: !!force, onRevalidate: (d) => { if (seq === internalSeq && active) internalMeta.value = d.meta || internalMeta.value } })
    if (seq === internalSeq && active) internalMeta.value = data.meta || internalMeta.value
  } catch (e) {
    if (seq === internalSeq && active) internalError.value = e.response?.data?.detail || '加载内部密钥元数据失败'
  } finally {
    if (seq === internalSeq && active) internalLoading.value = false
  }
}

async function loadUsers() {
  usersError.value = ''
  try {
    const data = await queryCache.cachedGet('users', { kind: 'list' },
      async () => (await listUsers()).data,
      { onRevalidate: (d) => { users.value = d.users || d || [] } })
    users.value = data.users || data || []
  } catch (e) {
    usersError.value = e.response?.data?.detail || '用户列表加载失败，绑定选项暂不可用（已有绑定不受影响）'
  }
}

async function onRotateInternal() {
  if (!confirm('确认轮换系统内部出网密钥？旧密钥将立即失效，业务模块下次出网自动改用新密钥。')) return
  rotating.value = true
  errorMsg.value = ''
  setWriting(true)
  try {
    const res = await rotateGatewayInternalKey()
    // 停用/卸载后迟到的轮换响应不得重现一次性明文
    if (active) {
      newPlainKey.value = res.data.key?.key || ''
      plainGeneration++
      copied.value = false
    }
    queryCache.invalidate('gateway'); queryCache.invalidate('usage')
    await loadInternal(1)
  } catch (e) {
    internalError.value = e.response?.data?.detail || '轮换失败'
  } finally {
    rotating.value = false
    setWriting(false)
  }
}

// 弹窗草稿基线
const formBaseline = ref('')
function formDirty() { return showModal.value && JSON.stringify(form) !== formBaseline.value }
function openCreate() {
  editing.value = null
  Object.assign(form, {
    name: '', key_type: 'public', bound_users: [],
    token_quota: 0, request_quota: 0,
    daily_token_limit: 0, daily_request_limit: 0, rate_per_minute: 0,
    modelsText: '', expires_at: '',
  })
  formError.value = ''; formBaseline.value = JSON.stringify(form); showModal.value = true
  loadUsers()
}
function openEdit(k) {
  editing.value = k.id
  Object.assign(form, {
    name: k.name, key_type: k.key_type || 'user', bound_users: [...(k.bound_users || [])].map(String),
    token_quota: k.token_quota, request_quota: k.request_quota,
    daily_token_limit: k.daily_token_limit || 0, daily_request_limit: k.daily_request_limit || 0,
    rate_per_minute: k.rate_per_minute || 0,
    modelsText: (k.allowed_models || []).join(', '),
    expires_at: k.expires_at ? k.expires_at.slice(0, 16) : '',
  })
  formError.value = ''; formBaseline.value = JSON.stringify(form); showModal.value = true
  loadUsers()
}
function closeModal() {
  if (formDirty() && !confirm('编辑内容未保存，确认丢弃改动并关闭？')) return
  showModal.value = false
}
// 一次性明文：确认保存即清空；代次失效防止迟到响应重现
let plainGeneration = 0
function confirmSavedKey() { newPlainKey.value = ''; copied.value = false }

async function onSave() {
  formError.value = ''
  const modelsList = form.modelsText.split(',').map((s) => s.trim()).filter(Boolean)
  const expires = form.expires_at ? new Date(form.expires_at).toISOString() : null
  if (!editing.value && form.key_type === 'user' && !form.bound_users.length) {
    formError.value = '用户密钥必须绑定至少 1 个用户'
    return
  }
  const payload = {
    name: form.name, token_quota: Number(form.token_quota) || 0,
    request_quota: Number(form.request_quota) || 0, allowed_models: modelsList, expires_at: expires,
    bound_users: [...form.bound_users],
    daily_token_limit: Number(form.daily_token_limit) || 0,
    daily_request_limit: Number(form.daily_request_limit) || 0,
    rate_per_minute: Number(form.rate_per_minute) || 0,
  }
  saving.value = true
  setWriting(true)
  try {
    if (editing.value) {
      await updateGatewayKey(editing.value, payload)
    } else {
      payload.key_type = form.key_type
      const res = await createGatewayKey(payload)
      // 停用/卸载后迟到的创建响应不得重现一次性明文
      if (active) {
        newPlainKey.value = res.data.key?.key || ''
        plainGeneration++
        copied.value = false
      }
    }
    showModal.value = false
    queryCache.invalidate('gateway')
    await loadKeys(1)
  } catch (e) {
    formError.value = e.response?.data?.detail || '保存失败'
  } finally {
    saving.value = false
    setWriting(false)
  }
}

async function copyKey() {
  try { await navigator.clipboard.writeText(newPlainKey.value); copied.value = true }
  catch { copied.value = false }
}
async function onReset(k) {
  if (!confirm(`确认重置「${k.name}」的 Token 与请求用量？`)) return
  setWriting(true)
  try { await resetGatewayKey(k.id); queryCache.invalidate('gateway'); queryCache.invalidate('usage'); await loadKeys(1) }
  catch (e) { errorMsg.value = e.response?.data?.detail || '重置失败' }
  finally { setWriting(false) }
}
async function onToggle(k) {
  setWriting(true)
  try { await updateGatewayKey(k.id, { enabled: !k.enabled }); queryCache.invalidate('gateway'); await loadKeys(1) }
  catch (e) { errorMsg.value = e.response?.data?.detail || '操作失败' }
  finally { setWriting(false) }
}
async function onDelete(k) {
  if (!confirm(`确认删除密钥「${k.name}」？删除后该密钥立即失效。`)) return
  setWriting(true)
  try { await deleteGatewayKey(k.id); queryCache.invalidate('gateway'); queryCache.invalidate('usage'); await loadKeys(1) }
  catch (e) { errorMsg.value = e.response?.data?.detail || '删除失败' }
  finally { setWriting(false) }
}

// ---- 守卫源：表单弹窗草稿（modal）+ 未确认的一次性明文（secret） ----
const gwRegisterSource = inject('gwRegisterSource', null)
const gwUnregisterSource = inject('gwUnregisterSource', null)
const gwSetWriting = inject('gwSetWriting', null)
function setWriting(v) { if (gwSetWriting) gwSetWriting(v) }
function discardForm() { showModal.value = false }

// 按当前子项取数：list 只拉密钥列表，internal 只拉内部密钥元数据
function loadCurrent(force = 0) { return props.section === 'internal' ? loadInternal(force) : loadKeys(force) }
async function refresh(force = 0) { return loadCurrent(force === 1 ? 1 : 0) }
defineExpose({ refresh })

watch(() => props.section, () => { errorMsg.value = ''; internalError.value = ''; loadCurrent(0) })

onMounted(() => {
  loadCurrent()
  loadUsers()
  if (gwRegisterSource) {
    gwRegisterSource({ id: 'key-form', scope: 'keys', kind: 'modal', label: '密钥编辑弹窗', isDirty: formDirty, discard: discardForm })
    gwRegisterSource({ id: 'key-plain', scope: 'keys', kind: 'secret', label: '未确认保存的一次性明文密钥', isDirty: () => !!newPlainKey.value, discard: confirmSavedKey })
  }
})
onActivated(() => { active = true; loadCurrent(0) })
// 停用即清空一次性明文，迟到响应不得重现；序号推进丢弃在途响应
onDeactivated(() => { active = false; loadSeq++; internalSeq++; newPlainKey.value = ''; copied.value = false })
onUnmounted(() => {
  newPlainKey.value = ''; copied.value = false
  if (gwUnregisterSource) { gwUnregisterSource('key-form'); gwUnregisterSource('key-plain') }
})
</script>

<style scoped>
.panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 16px; flex-wrap: wrap; }
.panel-intro h2 { font-size: 16px; font-weight: 700; margin-bottom: 4px; }
.panel-intro p { font-size: 12.5px; color: var(--color-text-secondary); line-height: 1.6; max-width: 760px; }
.panel-intro code { background: #f4ece0; padding: 1px 5px; border-radius: 4px; font-size: 11.5px; }
.mono { font-family: 'SFMono-Regular', Consolas, monospace; }
.table-scroll { overflow-x: auto; }

.key-table { width: 100%; border-collapse: collapse; font-size: 12.5px; background: #fffdfb; border: 1px solid var(--color-border); border-radius: 12px; overflow: hidden; }
.key-table th { text-align: left; padding: 10px; color: var(--color-text-secondary); font-weight: 600; border-bottom: 1px solid var(--color-border); font-size: 11.5px; background: #faf6f0; }
.key-table td { padding: 11px 10px; border-bottom: 1px solid #f4efe8; vertical-align: middle; }
.key-table tbody tr:hover { background: #faf6f0; }
.key-table .num { text-align: right; }
.key-table th.num { text-align: right; }
.k-name { font-weight: 600; }
.k-prefix { color: var(--color-text-secondary); font-size: 11.5px; }
.k-time { color: var(--color-text-secondary); font-size: 11.5px; white-space: nowrap; }
.ops { display: flex; gap: 8px; justify-content: flex-end; flex-wrap: wrap; }

.quota-cell { display: flex; flex-direction: column; align-items: flex-end; gap: 3px; }
.quota-bar { width: 62px; height: 5px; background: #f0e9df; border-radius: 3px; overflow: hidden; }
.quota-fill { height: 100%; background: var(--color-primary); border-radius: 3px; }
.wild { color: var(--color-text-secondary); font-style: italic; }
.model-chips { display: flex; gap: 4px; flex-wrap: wrap; }
.model-chip { background: var(--color-primary-light); color: #a5703a; padding: 1px 7px; border-radius: 7px; font-size: 10.5px; }
.state-pill { font-size: 10.5px; font-weight: 700; padding: 2px 8px; border-radius: 8px; }
.st-active { background: #e4f4e8; color: #3d8b52; }
.st-disabled { background: #eee9e2; color: #8a7e72; }
.st-expired { background: #fbe4e3; color: #c0392b; }

/* 密钥类型徽标 */
.type-pill { font-size: 10.5px; font-weight: 700; padding: 2px 8px; border-radius: 8px; white-space: nowrap; }
.tp-internal { background: #eef2f7; color: #5a6b7d; }
.tp-public { background: var(--color-primary-light); color: #a5703a; }
.tp-user { background: #f0e8fb; color: #7a4aa5; }
/* 名称下方绑定用户摘要 */
.bound-users { font-size: 11px; font-weight: 400; color: var(--color-text-secondary); margin-top: 3px; line-height: 1.5; }
/* 每用户日限额 / 流控列 */
.limits-cell { font-size: 11.5px; color: var(--color-text); line-height: 1.6; }
.limits-cell .rate-line { color: var(--color-text-secondary); }

/* 表单：密钥类型单选卡片 */
.type-choose { display: flex; flex-direction: column; gap: 8px; }
.type-opt { display: flex; align-items: flex-start; gap: 8px; border: 1px solid var(--color-border); border-radius: 10px; padding: 10px 12px; cursor: pointer; background: #fff; }
.type-opt.active { border-color: var(--color-primary); background: #fdf8f2; }
.type-opt input { margin-top: 3px; cursor: pointer; }
.to-body { display: flex; flex-direction: column; gap: 2px; }
.to-body strong { font-size: 12.5px; }
.to-body em { font-style: normal; font-size: 11.5px; color: var(--color-text-secondary); line-height: 1.5; }
.type-fixed { font-size: 12.5px; color: var(--color-text-secondary); }

/* 绑定用户多选（复用 RulesPanel 样式模式） */
.reg-hint { font-size: 12px; color: #b8802a; background: #fdf0d9; padding: 8px 10px; border-radius: 6px; }
.reg-hint.err { color: #c0392b; background: #fbe4e3; }
.check-list { display: flex; flex-wrap: wrap; gap: 6px; max-height: 180px; overflow-y: auto; border: 1px solid var(--color-border); border-radius: 8px; padding: 8px; background: #fff; }
.check-item { display: flex; align-items: center; gap: 5px; font-size: 12px; padding: 3px 8px; border-radius: 6px; background: #f7f2ea; cursor: pointer; }
.check-item em { font-style: normal; color: var(--color-text-secondary); font-size: 11px; }
.check-item input { cursor: pointer; }


.icon-btn { background: transparent; border: none; color: var(--color-text-secondary); cursor: pointer; font-size: 12px; padding: 2px 4px; }
.icon-btn:hover { color: var(--color-primary); }
.icon-btn.danger:hover { color: #c0392b; }

.modal-mask { position: fixed; inset: 0; background: rgba(45,42,36,0.35); display: flex; align-items: center; justify-content: center; z-index: 100; padding: 20px; }
.modal { background: #fffdfb; border-radius: 14px; padding: 22px 24px; width: 100%; max-width: 520px; max-height: 88vh; overflow-y: auto; box-shadow: 0 8px 30px rgba(0,0,0,0.18); }
.modal-title { font-size: 16px; font-weight: 700; margin-bottom: 0; }
.modal-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 16px; }
.modal-close { background: none; border: none; font-size: 22px; line-height: 1; cursor: pointer; color: var(--color-text-secondary); padding: 0 4px; }
.modal-close:hover { color: var(--color-primary); }
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px 18px; }
.form-grid .span-2 { grid-column: span 2; }
.field { display: flex; flex-direction: column; gap: 6px; }
.field-label { font-size: 12px; color: var(--color-text-secondary); font-weight: 600; }
.field-input { padding: 8px 11px; border: 1px solid var(--color-border); border-radius: 8px; font-size: 13px; background: #fff; color: var(--color-text); outline: none; }
.field-input:focus { border-color: var(--color-primary); }
.modal-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 20px; }

.plain-warn { font-size: 12.5px; color: var(--color-text-secondary); line-height: 1.6; margin-bottom: 12px; }
.plain-key-box { display: flex; align-items: center; gap: 10px; background: #faf6f0; border: 1px dashed var(--color-primary); border-radius: 10px; padding: 12px 14px; }
.plain-key { flex: 1; font-size: 12.5px; word-break: break-all; color: var(--color-text); }
.plain-hint { font-size: 11.5px; color: var(--color-text-secondary); margin-top: 14px; line-height: 1.7; }
.plain-hint code { background: #f4ece0; padding: 1px 5px; border-radius: 4px; word-break: break-all; }

.btn { padding: 8px 16px; border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer; border: 1px solid transparent; transition: all 0.15s; white-space: nowrap; }
.btn:disabled { opacity: 0.5; cursor: not-allowed; }
.btn.sm { padding: 5px 12px; font-size: 12px; }
.btn-primary { background: var(--color-primary); color: #fff; }
.btn-primary:hover:not(:disabled) { background: #b87a3f; }
.btn-ghost { background: transparent; border-color: var(--color-border); color: var(--color-text); }
.btn-ghost:hover:not(:disabled) { border-color: var(--color-primary); color: var(--color-primary); }
.err-tip { color: #d9534f; font-size: 12.5px; margin-bottom: 10px; }
.mini-loading, .mini-empty { color: var(--color-text-secondary); font-size: 13px; padding: 32px; text-align: center; }

/* 系统内部出网密钥：配置过程显性化卡片 */
.internal-key-card { background: #faf6ef; border: 1px dashed var(--color-primary); border-radius: 12px; padding: 14px 16px; margin-bottom: 16px; }
.ik-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 8px; }
.ik-head h3 { font-size: 13.5px; font-weight: 700; margin: 0; }
.ik-steps { margin: 0 0 8px 18px; padding: 0; font-size: 12px; color: var(--color-text-secondary); line-height: 1.75; }
.ik-steps li { margin-bottom: 3px; }
.ik-steps strong { color: var(--color-text); }
.ik-steps code { background: #f4ece0; padding: 1px 5px; border-radius: 4px; font-size: 11px; }
.ik-meta { font-size: 11.5px; color: var(--color-text-secondary); border-top: 1px dashed #e4d9c8; padding-top: 8px; line-height: 1.7; }
.ik-meta code { background: #f4ece0; padding: 1px 5px; border-radius: 4px; font-size: 11px; }
.ik-meta .ok { color: #3d8b52; }
.ik-meta .bad { color: #c0392b; }
</style>
