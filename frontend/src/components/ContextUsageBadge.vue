<template>
  <div class="ctx-badge-wrap">
    <!-- 缩略态：迷你环形水位 + 百分比，点击展开明细弹层 -->
    <button
      class="ctx-badge"
      :class="levelClass"
      :title="badgeTitle"
      @click.stop="toggle"
    >
      <svg viewBox="0 0 36 36" class="ctx-ring" aria-hidden="true">
        <circle cx="18" cy="18" r="14" fill="none" stroke="currentColor" stroke-opacity="0.16" stroke-width="5" />
        <circle
          cx="18" cy="18" r="14" fill="none" stroke="currentColor" stroke-width="5"
          stroke-linecap="round" :stroke-dasharray="dashArray" transform="rotate(-90 18 18)"
        />
      </svg>
      <span class="ctx-pct">{{ pctText }}</span>
    </button>

    <!-- 明细弹层：只放上下文组成——总占比 + 分段堆叠条 + 非零段占窗口比例 + 压缩余量 -->
    <div v-if="open" class="ctx-pop" @click.stop>
      <div class="ctx-pop-head">
        <span>上下文组成</span>
        <button class="ctx-pop-close" title="关闭" @click="open = false">×</button>
      </div>
      <template v-if="usage.has_data">
        <div class="ctx-pop-main">
          <strong class="ctx-pop-pct">{{ pctText }}</strong>
          <span class="ctx-pop-used">已使用 {{ fmtK(usage.total_tokens) }} / {{ fmtK(usage.context_window) }}</span>
        </div>
        <div class="ctx-pop-bar">
          <i
            v-for="seg in visibleSegments"
            :key="seg.segment"
            :style="{ width: barWidth(seg), background: segColor(seg.segment) }"
          />
          <b
            v-for="tick in ticks"
            :key="tick.key"
            class="ctx-tick"
            :class="tick.key"
            :style="{ left: tick.left }"
            :title="tick.title"
          />
        </div>
        <div class="ctx-pop-ticks" :title="ticks.map((t) => t.title).join('；')">
          {{ ticks.map((t) => t.label).join(' · ') }}
        </div>
        <div class="ctx-pop-legend">
          <div v-for="seg in visibleSegments" :key="seg.segment" class="ctx-legend-row">
            <i class="ctx-dot" :style="{ background: segColor(seg.segment) }" />
            <span class="ctx-legend-label">{{ seg.label }}</span>
            <span class="ctx-legend-tok">{{ fmtK(seg.tokens) }}</span>
            <span class="ctx-legend-pct">{{ windowPct(seg) }}</span>
          </div>
          <p v-if="!visibleSegments.length" class="ctx-pop-empty">本轮各段占用均不足 1 token</p>
        </div>
        <div class="ctx-pop-meta">
          <div class="ctx-meta-row">
            <span>距自动压缩（{{ fmtK(thresholds.auto) }}）</span>
            <strong>{{ headroomText }}</strong>
          </div>
        </div>
        <p v-if="generating" class="ctx-pop-note">本轮生成中，结束后自动更新</p>
      </template>
      <p v-else class="ctx-pop-empty">暂无上下文记录<br>发起一次问答后即可看到各段占用占比</p>
    </div>
  </div>
</template>

<script setup>
// 对话窗口上下文用量缩略图：默认浓缩为输入框旁的环形水位徽章，
// 点击展开明细弹层（总占比 / 分段堆叠条 / 非零段占窗口比例 / 距自动压缩余量）。
// 数据源：GET /chat/sessions/{id}/context-usage（最近一次真实请求的 segment 构成，
// 与管理员/个人面板同口径：按最终生成调用真实 prompt_tokens 分摊）。
// 刷新时机由本组件自持：done 事件到达即刷新（后端此时已 flush 本轮 segment），
// 生成结束（含停止/出错，无 done）再兜底刷新一次。
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { getSessionContextUsage } from '@/api'
import { useChatStore } from '@/stores/chat'
import {
  DEFAULT_THRESHOLDS, mergeThresholds, buildTicks,
  headroomText as headroomTextOf, fmtTok as fmtK,
} from '@/utils/contextTokens'

const props = defineProps({
  sessionId: { type: String, default: '' },
})

// 语义段配色（与弹层堆叠条/图例圆点共用）
const SEG_COLORS = {
  system: '#6366f1',
  memory: '#8b5cf6',
  memory_profile: '#a78bfa',
  memory_relevant: '#c4b5fd',
  skills: '#f472b6',
  history: '#f59e0b',
  summary: '#fbbf24',
  knowledge: '#10b981',
  search: '#ec4899',
  tool: '#14b8a6',
  tool_results: '#0ea5e9',
}

// 四层压缩阈值刻度（K=1000，与后端 context_window.thresholds() 同口径，见 utils/contextTokens）
const EMPTY = {
  has_data: false, segments: [], total_tokens: 0, context_window: 128000, used_pct: 0,
  thresholds: { ...DEFAULT_THRESHOLDS }, tool_result_tokens: 0,
  last_compact: '', auto_fail_streak: 0, headroom_to_auto: 95000,
}

const usage = ref({ ...EMPTY })
const open = ref(false)
const store = useChatStore()

const CIRC = 2 * Math.PI * 14

const thresholds = computed(() => mergeThresholds(usage.value.thresholds))
// 三条刻度：微压缩进入 20K / 自动压缩 95K / 兜底压缩 119K（按窗口比例定位）
const ticks = computed(() => buildTicks(usage.value.context_window, usage.value.thresholds))
const headroomText = computed(() => headroomTextOf(usage.value.headroom_to_auto))
// 只展示真正占用窗口的段：零值段（未启用知识检索/联网/记忆等）不进图例与堆叠条，
// 避免十几行 0.0% 淹没实际组成
const visibleSegments = computed(() =>
  (usage.value.segments || []).filter((s) => Number(s.tokens) > 0),
)
const generating = computed(() => store.isGenerating)

const pctText = computed(() => (usage.value.has_data ? `${usage.value.used_pct}%` : '--'))
const dashArray = computed(() => {
  const ratio = Math.max(0, Math.min(1, (usage.value.used_pct || 0) / 100))
  return `${CIRC * ratio} ${CIRC}`
})
// 水位分级配色：<60% 常态 / 60-85% 偏紧 / ≥85% 告急
const levelClass = computed(() => {
  if (!usage.value.has_data) return 'idle'
  if (usage.value.used_pct >= 85) return 'danger'
  if (usage.value.used_pct >= 60) return 'warn'
  return 'ok'
})
const badgeTitle = computed(() =>
  usage.value.has_data ? `上下文用量 ${usage.value.used_pct}%（点击看明细）` : '上下文用量（暂无记录）',
)

function segColor(segment) {
  return SEG_COLORS[segment] || '#9ca3af'
}
function windowPct(seg) {
  const w = usage.value.context_window || 1
  return `${((seg.tokens / w) * 100).toFixed(1)}%`
}
function barWidth(seg) {
  const w = usage.value.context_window || 1
  return `${Math.min(100, (seg.tokens / w) * 100)}%`
}

let loading = false
async function load() {
  if (!props.sessionId) {
    usage.value = { ...EMPTY }
    return
  }
  if (loading) return
  loading = true
  const sid = props.sessionId
  try {
    const res = await getSessionContextUsage(sid)
    // 期间切了会话则丢弃本次结果，避免把上一个会话的水位画到当前窗口
    if (sid === props.sessionId) usage.value = { ...EMPTY, ...(res.data || {}) }
  } catch (e) {
    // 用量展示属辅助信息：拉取失败保持空概览，不打断输入区
    if (sid === props.sessionId) usage.value = { ...EMPTY }
  } finally {
    loading = false
  }
}

function toggle() {
  open.value = !open.value
}
function onDocClick() {
  open.value = false
}

watch(() => props.sessionId, () => {
  open.value = false
  load()
}, { immediate: true })
// 本轮回答落定即刷新：done 到达时后端已按真实 prompt_tokens flush 过 segment，
// 不必等 end_trace（它要等后台摘要/记忆任务收尾，会让徽章滞后一轮）
watch(() => store.pendingDone, (d) => {
  if (d && (!d.session_id || d.session_id === props.sessionId)) load()
})
// 兜底：停止/出错轮次没有 done，生成结束后仍刷新一次
watch(() => store.isGenerating, (v) => {
  if (!v) load()
})
watch(open, (v) => {
  if (v) document.addEventListener('click', onDocClick)
  else document.removeEventListener('click', onDocClick)
})
onBeforeUnmount(() => document.removeEventListener('click', onDocClick))

defineExpose({ refresh: load })
</script>

<style scoped>
.ctx-badge-wrap {
  position: relative;
  display: inline-flex;
}
.ctx-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: 1px solid var(--color-border);
  background: #fff;
  border-radius: 999px;
  padding: 3px 10px 3px 5px;
  cursor: pointer;
  color: var(--color-primary);
  transition: box-shadow 0.15s, border-color 0.15s;
}
.ctx-badge:hover {
  border-color: var(--color-primary);
  box-shadow: 0 2px 8px rgba(201, 138, 75, 0.15);
}
.ctx-badge.warn { color: #b4620a; }
.ctx-badge.danger { color: #c0392b; }
.ctx-badge.idle { color: var(--color-text-secondary); }
.ctx-ring { width: 18px; height: 18px; display: block; }
.ctx-pct {
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.ctx-pop {
  position: absolute;
  bottom: calc(100% + 8px);
  right: 0;
  width: 300px;
  background: #fff;
  border: 1px solid var(--color-border);
  border-radius: 12px;
  box-shadow: 0 8px 28px rgba(45, 42, 36, 0.12);
  padding: 14px 16px 12px;
  z-index: 40;
}
.ctx-pop-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text);
  margin-bottom: 10px;
}
.ctx-pop-close {
  border: none;
  background: none;
  cursor: pointer;
  color: var(--color-text-secondary);
  font-size: 16px;
  line-height: 1;
  padding: 2px 6px;
  border-radius: 4px;
}
.ctx-pop-close:hover {
  background: var(--color-primary-light);
  color: var(--color-primary);
}
.ctx-pop-main {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 8px;
}
.ctx-pop-pct {
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.01em;
}
.ctx-pop-used {
  font-size: 12px;
  color: var(--color-text-secondary);
}
.ctx-pop-bar {
  display: flex;
  height: 8px;
  border-radius: 4px;
  background: #ede6dc;
  overflow: hidden;
  margin-bottom: 6px;
  position: relative;
}
.ctx-pop-bar i { display: block; height: 100%; }
.ctx-tick {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  margin-left: -1px;
  border-radius: 1px;
  background: #6b7280;
  opacity: 0.85;
}
.ctx-tick.auto { background: #b4620a; }
.ctx-tick.full { background: #c0392b; }
.ctx-pop-ticks {
  font-size: 11px;
  color: var(--color-text-secondary);
  margin-bottom: 10px;
}
.ctx-pop-meta {
  border-top: 1px dashed var(--color-border);
  padding-top: 9px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ctx-meta-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--color-text-secondary);
}
.ctx-meta-row strong {
  color: var(--color-text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  text-align: right;
}
.ctx-pop-legend {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-bottom: 10px;
}
.ctx-legend-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
}
.ctx-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: none;
}
.ctx-legend-label {
  color: var(--color-text);
  flex: 1;
}
.ctx-legend-tok {
  color: var(--color-text);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
}
.ctx-legend-pct {
  color: var(--color-text-secondary);
  font-variant-numeric: tabular-nums;
  min-width: 44px;
  text-align: right;
}
.ctx-pop-note {
  margin: 8px 0 0;
  font-size: 11px;
  color: var(--color-text-secondary);
  text-align: center;
}
.ctx-pop-empty {
  font-size: 12.5px;
  color: var(--color-text-secondary);
  text-align: center;
  line-height: 1.7;
  margin: 4px 0 8px;
}
</style>
