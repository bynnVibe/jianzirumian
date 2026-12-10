<template>
  <section class="panel cache-panel">
    <div class="panel-head">
      <span class="panel-title">
        语义缓存监控（命中率 / 时延与 Token 对比 / 节省 / 空间占用）
        <span class="cache-state" :class="data?.enabled ? 'on' : 'off'">{{ data?.enabled ? '缓存已启用' : '缓存未启用' }}</span>
      </span>
      <div class="cache-head-actions">
        <div class="range-switch" role="group" aria-label="缓存统计区间">
          <button v-for="d in [7, 30]" :key="d" class="range-btn" :class="{ active: days === d }" :disabled="loading" @click="setDays(d)">{{ d }}天</button>
        </div>
        <button class="btn btn-ghost sm" :disabled="loading" @click="load(true)">{{ loading ? '加载中…' : '刷新' }}</button>
      </div>
    </div>
    <p class="cache-sub">
      政策 v{{ data?.policy_version || 3 }} 仅复用通过完整上下文和证据校验的个人答案，知识检索仍执行。命中率按符合条件的请求去重；命中不续期。尚无配对基线，净节省待评测；向量与等价验证仍可能消耗 Token。详情已脱敏。
    </p>
    <p v-if="errorMsg" class="inline-error">{{ errorMsg }}</p>
    <div v-if="loading && !data" class="empty-hint">加载缓存监控中…</div>

    <template v-if="data">
      <!-- 总览卡 -->
      <div class="cards cache-cards">
        <div class="metric-card">
          <span class="metric-num" :class="{ good: data.overview.hit_rate >= 0.3 }">{{ (data.overview.hit_rate * 100).toFixed(1) }}%</span>
          <span class="metric-label">命中率（{{ data.overview.hits }} 命中 / {{ data.overview.requests }} 次查找）</span>
        </div>
        <div class="metric-card">
          <span class="metric-num good">{{ fmtDuration(data.overview.saved_time_ms) }}</span>
          <span class="metric-label">净节省时间（需配对评测）</span>
        </div>
        <div class="metric-card">
          <span class="metric-num good">{{ formatNum(data.overview.saved_tokens) }}</span>
          <span class="metric-label">净节省 Token（需计入辅助调用）</span>
        </div>
        <div class="metric-card">
          <span class="metric-num">{{ data.space.mb }} MB</span>
          <span class="metric-label">UTF-8 载荷（不含页与索引 · {{ data.space.entries }} 条 · 公共 {{ data.space.public_entries }} / 个人 {{ data.space.personal_entries }} · 过期 {{ data.space.expired_entries }}）</span>
        </div>
      </div>

      <p class="cache-sub">旁路 {{ data.overview.bypasses || 0 }} 次（{{ ((data.overview.bypass_rate || 0) * 100).toFixed(1) }}%） · 公共答案共享未开放</p>
      <details v-if="data.reasons?.length" class="cache-sub">
        <summary>查看旁路／失效原因</summary>
        <p v-for="r in data.reasons" :key="r.outcome + r.reason">{{ reasonLabel(r.reason) }}：{{ r.count }} 次</p>
      </details>
      <!-- 命中 vs 未命中对比 -->
      <div class="cache-block-title">命中 vs 未命中（近 {{ data.days }} 天）</div>
      <table class="obs-table">
        <thead>
          <tr><th>口径</th><th>平均响应时间</th><th>花费 Token</th><th>样本数</th></tr>
        </thead>
        <tbody>
          <tr>
            <td><span class="hit-tag hit">缓存命中</span></td>
            <td>{{ data.comparison.hit_avg_latency_ms }} ms（查找开销）</td>
            <td>回答生成 0；辅助调用另计</td>
            <td>{{ data.overview.hits }}</td>
          </tr>
          <tr>
            <td><span class="hit-tag miss">未命中 · 真实出网</span></td>
            <td>{{ formatNum(data.comparison.miss_avg_latency_ms) }} ms（端到端）</td>
            <td>{{ formatNum(data.comparison.miss_avg_tokens) }} /请求</td>
            <td>{{ data.comparison.miss_samples }}</td>
          </tr>
        </tbody>
      </table>

      <!-- 每日趋势 -->
      <div class="cache-block-title">每日请求命中率</div>
      <div class="trend-chart" v-if="data.daily.length">
        <div v-for="row in data.daily" :key="row.day" class="trend-col"
          :title="`${row.day} · 命中率 ${(row.hit_rate * 100).toFixed(1)}%（${row.hits} 命中 / ${row.misses} 未命中）· 净节省待配对评测`">
          <div class="trend-bar-wrap">
            <div class="trend-bar cache-bar" :style="{ height: rateBarH(row.hit_rate) + '%' }"></div>
          </div>
          <span class="trend-label">{{ row.day.slice(5) }}</span>
          <span class="trend-rate">{{ (row.hit_rate * 100).toFixed(0) }}%</span>
        </div>
      </div>
      <p v-else class="empty-hint">暂无缓存事件（启用语义缓存并发起问答后开始记录）</p>

      <!-- 语义详情 -->
      <div class="cache-block-title">缓存语义详情（按命中次数 Top {{ data.entries.length }} · 点击展开答案摘要）</div>
      <table v-if="data.entries.length" class="obs-table cache-entries">
        <thead>
          <tr><th>问题（脱敏摘要）</th><th>命中次数</th><th>归属</th><th>TTL 档</th><th>状态</th><th>最近使用</th></tr>
        </thead>
        <tbody>
          <template v-for="e in data.entries" :key="e.id">
            <tr class="entry-row" @click="toggle(e.id)">
              <td class="entry-q"><span class="entry-caret" :class="{ open: expanded.has(e.id) }">▸</span>{{ e.question }}</td>
              <td>{{ e.hit_count }}</td>
              <td>{{ e.scope === 'public' ? '公共' : '个人' }}</td>
              <td>{{ e.ttl_label }}</td>
              <td><span class="entry-state" :class="e.invalid_reason || e.expired ? 'expired' : 'active'">{{ e.invalid_reason ? reasonLabel(e.invalid_reason) : e.expired ? '已过期' : '待请求核验' }}</span></td>
              <td>{{ e.last_used_at || '-' }}</td>
            </tr>
            <tr v-if="expanded.has(e.id)" class="entry-drill">
              <td colspan="6"><p class="entry-answer">{{ e.answer || '（无答案摘要）' }}</p>
                              <p class="cache-sub">{{ e.cache_kind === 'knowledge_semantic' ? '知识语义复用' : '完整请求精确复用' }} · {{ e.model }}<br>生成：{{ e.created_at }} · 到期：{{ e.expires_at }}<br>证据版本：{{ e.evidence_hash }}</p>
                            </td>
            </tr>
          </template>
        </tbody>
      </table>
      <p v-else class="empty-hint">暂无缓存条目</p>
    </template>
  </section>
</template>

<script setup>
import { ref, onMounted, onActivated } from 'vue'
import { getObsCacheMonitor } from '@/api'
import { TTL_MONITOR } from '@/stores/queryCache'

// 缓存监控有自己的 7/30 天口径，不复用页面全局区间
const days = ref(7)
const data = ref(null)
const loading = ref(false)
const errorMsg = ref('')
const expanded = ref(new Set())
let loadedAt = 0
let requestId = 0

function reasonLabel(reason) {
  return ({ force_refresh: '用户强制刷新', web_search_enabled: '联网模式', dynamic_query: '动态问题', dependency_changed: '依赖变化', permission_changed: '权限变化', expired: '有效期已过', signing_not_configured: '未配置签名密钥', invalid_contract: '无有效合同', conversation_context: '多轮上下文', personalized_context: '个性化上下文', freshness_unverified: '时效尚未验证', tool_execution: '实际工具执行', disabled: '缓存已关闭', legacy_policy: '旧政策已停用', dependency_unverifiable: '依赖不可验证', cache_error: '缓存故障降级' })[reason] || reason
}
function formatNum(n) { return n == null ? '待评测' : Math.round(n).toLocaleString('en-US') }
function fmtDuration(ms) {
  if (ms == null) return '待评测'
  const s = Math.round((ms || 0) / 1000)
  if (s < 60) return `${s} 秒`
  if (s < 3600) return `${(s / 60).toFixed(1)} 分钟`
  return `${(s / 3600).toFixed(1)} 小时`
}
function rateBarH(rate) { return Math.max(4, Math.round((rate || 0) * 100)) }
function toggle(id) {
  const s = new Set(expanded.value)
  if (s.has(id)) s.delete(id); else s.add(id)
  expanded.value = s
}

async function load(refresh = false) {
  const d = days.value
  const id = ++requestId
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await getObsCacheMonitor(d, refresh ? 1 : 0)
    if (id !== requestId) return
    data.value = res.data
    loadedAt = Date.now()
  } catch (e) {
    if (id === requestId) errorMsg.value = e.response?.data?.detail || '加载缓存监控失败'
  } finally {
    if (id === requestId) loading.value = false
  }
}

function setDays(d) {
  if (days.value === d) return
  days.value = d
  load()
}

onMounted(() => load())
// KeepAlive 回页：超过有效期才重验，保留当前区间与展开状态
onActivated(() => {
  if (loadedAt && Date.now() - loadedAt > TTL_MONITOR) load()
})
defineExpose({ load })
</script>

<style scoped>
.panel { background: #fffdfb; border: 1px solid var(--color-border); border-radius: 12px; padding: 18px 20px; box-shadow: 0 1px 3px rgba(120,90,50,0.04); margin-bottom: 18px; }
.panel-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 8px; }
.panel-title { font-size: 14.5px; font-weight: 700; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.cache-state { font-size: 10.5px; font-weight: 700; padding: 2px 8px; border-radius: 8px; }
.cache-state.on { background: #e4f4e8; color: #3d8b52; }
.cache-state.off { background: #eee9e2; color: #8a7e72; }
.cache-sub { font-size: 11.5px; color: var(--color-text-secondary); line-height: 1.6; margin: 0 0 12px; }
.cache-head-actions { display: flex; align-items: center; gap: 8px; }
.range-switch { display: flex; border: 1px solid var(--color-border); border-radius: 8px; overflow: hidden; }
.range-btn { padding: 5px 10px; font-size: 12px; border: none; background: #fff; color: var(--color-text-secondary); cursor: pointer; }
.range-btn.active { background: var(--color-primary-light); color: var(--color-primary); font-weight: 600; }
.range-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.inline-error { color: #d9534f; font-size: 12.5px; margin: 6px 0; }
.empty-hint { color: var(--color-text-secondary); font-size: 12.5px; padding: 14px 0; text-align: center; }

.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin-bottom: 14px; }
.metric-card { background: #faf6f0; border: 1px solid var(--color-border); border-radius: 10px; padding: 14px 16px; display: flex; flex-direction: column; gap: 4px; }
.metric-num { font-size: 22px; font-weight: 700; }
.metric-num.good { color: #3d8b52; }
.metric-label { font-size: 11px; color: var(--color-text-secondary); line-height: 1.5; }

.cache-block-title { font-size: 12px; font-weight: 700; margin: 14px 0 8px; }
.obs-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.obs-table th, .obs-table td { padding: 7px 8px; text-align: left; border-bottom: 1px solid var(--color-border); white-space: nowrap; }
.obs-table th { color: var(--color-text-secondary); font-weight: 600; }
.hit-tag { font-size: 10.5px; font-weight: 700; padding: 2px 8px; border-radius: 8px; }
.hit-tag.hit { background: #e4f4e8; color: #3d8b52; }
.hit-tag.miss { background: #fdf0d9; color: #b8802a; }

.trend-chart { display: flex; align-items: flex-end; gap: 8px; height: 130px; padding-top: 8px; overflow-x: auto; }
.trend-col { display: flex; flex-direction: column; align-items: center; gap: 4px; flex: 1; min-width: 34px; height: 100%; justify-content: flex-end; }
.trend-bar-wrap { width: 100%; height: 84px; display: flex; align-items: flex-end; justify-content: center; }
.trend-bar { width: 60%; max-width: 26px; border-radius: 4px 4px 0 0; transition: height 0.3s; }
.cache-bar { background: linear-gradient(180deg, #7fc98f, #4a9d5f); }
.trend-label { font-size: 10px; color: var(--color-text-secondary); }
.trend-rate { font-size: 10px; font-weight: 700; color: #3d8b52; }

.cache-entries .entry-row { cursor: pointer; }
.cache-entries .entry-row:hover { background: var(--color-primary-light); }
.entry-q { max-width: 420px; overflow: hidden; text-overflow: ellipsis; }
.entry-caret { display: inline-block; color: var(--color-primary); font-size: 11px; margin-right: 5px; transition: transform 0.15s ease; }
.entry-caret.open { transform: rotate(90deg); }
.entry-state { font-size: 10.5px; font-weight: 700; padding: 2px 8px; border-radius: 8px; }
.entry-state.active { background: #e4f4e8; color: #3d8b52; }
.entry-state.expired { background: #eee9e2; color: #8a7e72; }
.entry-drill > td { background: #fbf7ef; padding: 8px 12px; white-space: normal; }
.entry-answer { margin: 0; font-size: 11.5px; line-height: 1.7; color: var(--color-text); word-break: break-all; }

.btn { padding: 8px 16px; border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer; border: 1px solid transparent; transition: all 0.15s; white-space: nowrap; }
.btn:disabled { opacity: 0.5; cursor: not-allowed; }
.btn.sm { padding: 5px 12px; font-size: 12px; }
.btn-ghost { background: transparent; border-color: var(--color-border); color: var(--color-text); }
.btn-ghost:hover:not(:disabled) { border-color: var(--color-primary); color: var(--color-primary); }
</style>