import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 30000,
  headers: {
    'Content-Type': 'application/json',
  },
})

// 请求拦截器：自动注入 auth token
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('auth_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// 响应拦截器：401 时清除 token 并跳转登录页
api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      // 游客模式下不跳转，只标记错误
      const isGuest = localStorage.getItem('guest_mode') === 'true' && !localStorage.getItem('auth_token')
      if (isGuest) {
        return Promise.reject(error)
      }
      localStorage.removeItem('auth_token')
      localStorage.removeItem('auth_user')
      // 用 pathname 而非 hash（项目使用 createWebHistory 模式）
      if (window.location.pathname !== '/login' && window.location.pathname !== '/register') {
        window.location.href = '/login'
      }
    }
    return Promise.reject(error)
  }
)

/**
 * 构造受保护图片的访问 URL
 * 后端图片接口需登录，而 <img> 无法携带 Authorization 头，故附加 token 查询参数
 */
export function getImageUrl(imagePath) {
  if (!imagePath) return ''
  const filename = imagePath.split('/').pop()
  const token = localStorage.getItem('auth_token')
  return `/uploads/${encodeURIComponent(filename)}${token ? `?token=${encodeURIComponent(token)}` : ''}`
}

/**
 * 构造聊天附件原文件访问 URL（游客可用，无需 token；文件名为不可猜测的 UUID）
 */
export const createUrlImport = (url) => api.post('/knowledge/url-imports', { url })
export const listUrlImports = () => api.get('/knowledge/url-imports')
export const getUrlImport = (id) => api.get(`/knowledge/url-imports/${encodeURIComponent(id)}`)
export const saveUrlImport = (id, body) => api.patch(`/knowledge/url-imports/${encodeURIComponent(id)}`, body)
export const retryUrlImport = (id, revision) => api.post(`/knowledge/url-imports/${encodeURIComponent(id)}/retry`, { expected_revision: revision })
export const confirmUrlImport = (id, revision, kbId) => api.post(`/knowledge/url-imports/${encodeURIComponent(id)}/confirm`, { revision, kb_id: kbId })
export const deleteUrlImport = (id) => api.delete(`/knowledge/url-imports/${encodeURIComponent(id)}`)
export const getUrlSnapshot = (path) => api.get(`/uploads/${encodeURIComponent(path.split('/').pop())}`, { baseURL: '/', responseType: 'text' })

export function getAttachmentFileUrl(fileId) {
  if (!fileId) return ''
  return `/api/chat/attachment/${encodeURIComponent(fileId)}`
}

// ============================================
// 聊天 API
// ============================================

/**
 * 发送消息 (SSE 流式)
 * @returns {EventSource} 或使用 fetch 手动处理流
 */
export function sendChatMessage(params, signal) {
  const headers = { 'Content-Type': 'application/json' }
  const token = localStorage.getItem('auth_token')
  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  }
  return fetch('/api/chat/send', {
    signal,
    method: 'POST',
    headers,
    body: JSON.stringify(params),
  })
}

/**
 * 发送带附件的消息 (SSE 流式, multipart/form-data)
 * @param {object} params { session_id, query, use_knowledge, use_search, llm_provider, kb_id }
 * @param {File[]} files 拖入/选择的附件文件（图片/Word/PDF）
 */
export function sendChatMessageWithFiles(params, files, signal) {
  const headers = {}
  const token = localStorage.getItem('auth_token')
  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  }
  const form = new FormData()
  form.append('message', params.query || '')
  form.append('session_id', params.session_id || '')
  form.append('use_knowledge', String(!!params.use_knowledge))
  form.append('use_search', String(!!params.use_search))
  form.append('llm_provider', params.llm_provider || '')
  form.append('kb_id', params.kb_id || '')
  form.append('rule_id', params.rule_id || '')
  form.append('model', params.model || '')
  form.append('skip_search_prompt', String(!!params.skip_search_prompt))
  form.append('force_refresh', String(!!params.force_refresh))
  form.append('command', params.command || '')
  form.append('reuse_retrieval', String(!!params.reuse_retrieval))
  for (const file of files || []) {
    form.append('files', file)
  }
  return fetch('/api/chat/send-with-files', {
    signal,
    method: 'POST',
    headers,
    body: form,
  })
}

/**
 * 获取聊天历史
 */
export const getChatAction = (id, signal) => api.get(`/chat/actions/${id}`, { signal })
export const confirmChatAction = (id, kbId) => api.post(`/chat/actions/${id}/confirm`, { kb_id: kbId })
export const cancelChatAction = (id) => api.post(`/chat/actions/${id}/cancel`)

// 聊天沉淀 Skill 草稿确认（确认后系统自动导入个人 Skill 配置）
export const getSkillDraft = (id, signal) => api.get(`/skills/drafts/${id}`, { signal })
export const confirmSkillDraft = (id, expectedHash, allowSameName = false, dependencyHash = '') => api.post(`/skills/drafts/${id}/confirm`, {
  expected_hash: expectedHash, allow_same_name: allowSameName, expected_dependency_hash: dependencyHash,
})
export const bindSkillDependency = (id, body) => api.put(`/skills/drafts/${encodeURIComponent(id)}/dependencies`, body)
export const discoverSkillDependency = (id, body, signal) => api.post(`/skills/drafts/${encodeURIComponent(id)}/dependencies/discover`, body, { signal, timeout: 90000 })
export const cancelSkillDraft = (id) => api.post(`/skills/drafts/${id}/cancel`)
export const downloadSkillDraft = (id, expectedHash) => api.get(`/skills/drafts/${id}/download`, {
  params: { expected_hash: expectedHash }, responseType: 'blob',
})
export const getSkillDraftResource = (id, path, expectedHash, signal) => api.get(`/skills/drafts/${id}/resource`, {
  params: { path, expected_hash: expectedHash }, signal,
})

// 个人工具：凭据仅走独立表单；确认包含只读样例测试。
export const listPersonalTools = () => api.get('/personal-tools')
export const getPersonalTool = (id) => api.get(`/personal-tools/${encodeURIComponent(id)}`)
export const getToolDraft = (id) => api.get(`/personal-tools/drafts/${encodeURIComponent(id)}`)
export const confirmToolDraft = (id, expectedHash, acceptTerms = false, allowSameName = false) => api.post(
  `/personal-tools/drafts/${encodeURIComponent(id)}/confirm`,
  { expected_hash: expectedHash, accept_terms: acceptTerms, allow_same_name: allowSameName }, { timeout: 130000 }
)
export const cancelToolDraft = (id) => api.post(`/personal-tools/drafts/${encodeURIComponent(id)}/cancel`)
export const configurePersonalTool = (id, body) => api.patch(`/personal-tools/${encodeURIComponent(id)}`, body)
export const setPersonalToolCredential = (id, value) => api.put(`/personal-tools/${encodeURIComponent(id)}/credential`, { value })
export const testPersonalTool = (id) => api.post(`/personal-tools/${encodeURIComponent(id)}/test`, {}, { timeout: 130000 })
export const listPersonalToolExecutions = (id) => api.get(`/personal-tools/${encodeURIComponent(id)}/executions`)
export const cancelPersonalToolExecution = (id) => api.post(`/personal-tools/executions/${encodeURIComponent(id)}/cancel`, {}, { timeout: 40000 })
export const listPersonalToolReviews = () => api.get('/personal-tools/reviews')
export const approvePersonalTool = (id, ownerId, expectedHash, profileHash = '') => api.post(`/personal-tools/${encodeURIComponent(id)}/approve`, {
  owner_id: ownerId, expected_hash: expectedHash, expected_profile_hash: profileHash, verified_read_only: true,
})

// 工具治理中心：安装后的监控／评测／审批／配置统一入口（系统管理 /admin/tools 页，仅管理员/运维）
export const getToolGovernanceOverview = () => api.get('/tool-governance/overview')
export const getToolGovernanceRegistry = () => api.get('/tool-governance/registry')
export const getToolMonitoring = (id) => api.get(`/tool-governance/tools/${encodeURIComponent(id)}/monitoring`)
export const governanceTestTool = (id) => api.post(`/tool-governance/tools/${encodeURIComponent(id)}/test`, {}, { timeout: 130000 })
export const governanceRunWorkflow = (id) => api.post(`/tool-governance/tools/${encodeURIComponent(id)}/workflow`, {}, { timeout: 150000 })
export const governanceReevalTool = (id) => api.post(`/tool-governance/tools/${encodeURIComponent(id)}/reeval`, {}, { timeout: 60000 })
export const governanceConfigureTool = (id, body) => api.patch(`/tool-governance/tools/${encodeURIComponent(id)}`, body)
export const governanceSetCredential = (id, value) => api.put(`/tool-governance/tools/${encodeURIComponent(id)}/credential`, { value })
export const governanceApproveTool = (id, ownerId, expectedHash, profileHash = '') => api.post(`/tool-governance/tools/${encodeURIComponent(id)}/approve`, {
  owner_id: ownerId, expected_hash: expectedHash, expected_profile_hash: profileHash, verified_read_only: true,
})
export const governanceCancelExecution = (id) => api.post(`/tool-governance/executions/${encodeURIComponent(id)}/cancel`, {}, { timeout: 40000 })

export function getChatHistory(sessionId) {
  return api.get(`/chat/history/${sessionId}`)
}

/**
 * 对话窗口上下文用量：最近一次真实请求各语义段 token 构成（缩略图+明细弹层数据源）
 */
export function getSessionContextUsage(sessionId) {
  return api.get(`/chat/sessions/${encodeURIComponent(sessionId)}/context-usage`)
}

/**
 * 清空聊天历史
 */
export function clearChatHistory(sessionId) {
  return api.delete(`/chat/history/${sessionId}`)
}

/**
 * 停止生成：通知后端取消会话生成任务（前端 abort 仅断开 SSE，后端重试需显式取消）
 */
export function stopChatGeneration(sessionId) {
  return api.post(`/chat/stop/${encodeURIComponent(sessionId)}`)
}

/**
 * 创建新会话
 */
export function createSession() {
  return api.post('/chat/sessions')
}

/**
 * 获取会话列表
 */
export function listSessions() {
  return api.get('/chat/sessions')
}

/**
 * 删除会话
 */
export function deleteSession(sessionId) {
  return api.delete(`/chat/sessions/${sessionId}`)
}

/**
 * 切换会话
 */
export function switchSession(sessionId) {
  return api.post(`/chat/sessions/${sessionId}/switch`)
}

/**
 * 手动压缩会话历史（/compact 等价物）：focus 为可选压缩侧重点
 */
export function compactSession(sessionId, focus = '') {
  return api.post(`/chat/sessions/${sessionId}/compact`, { focus })
}

/**
 * 会话笔记（短期记忆 Session Memory 显性化）：查看 / 编辑结构化摘要
 * 编辑后 edited_by_user=1，自动压缩不再覆盖（用户笔记优先）
 */
export function getSessionNote(sessionId) {
  return api.get(`/chat/sessions/${encodeURIComponent(sessionId)}/note`)
}

export function updateSessionNote(sessionId, note) {
  return api.put(`/chat/sessions/${encodeURIComponent(sessionId)}/note`, { note })
}

/**
 * 我的记忆：列表 / 主动写入 / 编辑 / 删除（个人中心「我的记忆」块）
 */
export function listMyMemories() {
  return api.get('/me/memories')
}

export function createMyMemory(content, memoryType = '', importance = null) {
  return api.post('/me/memories', { content, memory_type: memoryType, importance })
}

export function updateMyMemory(memoryId, { content = '', memory_type: memoryType = '', importance = null } = {}) {
  return api.put(`/me/memories/${encodeURIComponent(memoryId)}`, { content, memory_type: memoryType, importance })
}

export function deleteMyMemory(memoryId) {
  return api.delete(`/me/memories/${encodeURIComponent(memoryId)}`)
}

/**
 * 我的指令（个人叠加层 User，类比 CLAUDE.md User 层）：读取 / 保存（每用户一条，敏感词拒绝）
 */
export function getMyInstructions() {
  return api.get('/me/instructions')
}

export function saveMyInstructions(content) {
  return api.put('/me/instructions', { content })
}

/**
 * 助手分域记忆（助手域隔离）：按 agent 域隔离的列表 / 写入 / 编辑 / 删除
 */
export function listMyAgentMemories(agent = 'wiki_assistant') {
  return api.get('/me/agent-memories', { params: { agent } })
}

export function createMyAgentMemory(agent, content, memoryType = '', importance = null) {
  return api.post('/me/agent-memories', { agent, content, memory_type: memoryType, importance })
}

export function updateMyAgentMemory(agent, memoryId, { content = '', memory_type: memoryType = '', importance = null } = {}) {
  return api.put(`/me/agent-memories/${encodeURIComponent(memoryId)}`, { agent, content, memory_type: memoryType, importance })
}

export function deleteMyAgentMemory(agent, memoryId) {
  return api.delete(`/me/agent-memories/${encodeURIComponent(memoryId)}`, { params: { agent } })
}

/**
 * 记忆/技能召回使用与效果度量（近 N 天召回率 + 召回/未召回点赞率对照）
 */
export function getModuleRecall(days = 30) {
  return api.get('/me/module-recall', { params: { days } })
}

/**
 * 记忆自动抽取运行状态（近 N 天）：运行次数 / 写入条数 / 最近明细与无产出原因，
 * 供「我的记忆」空态解释（未运行 / 跑了判空 / 模型失败 / 正常产出）
 */
export function getMemoryExtractStatus(days = 7) {
  return api.get('/me/memory/extract-status', { params: { days } })
}

/**
 * Skill 配置：列表 / 新建 / 编辑（含开关） / 删除
 * kind: prompt（对话提示注入） | playbook（链接抓取策略）；内置技能仅可开关
 */
export function listSkills() {
  return api.get('/skills')
}

export const listPersonalSuggestions = (signal) => api.get('/skills/suggestions', { signal })
export const markPersonalSuggestionsSeen = (ids, signal) => api.post('/skills/suggestions/seen', { ids }, { signal })
export const acceptPersonalSuggestion = (id, signal) => api.post(`/skills/suggestions/${encodeURIComponent(id)}/accept`, {}, { signal, timeout: 200000 })
export const dismissPersonalSuggestion = (id, signal) => api.post(`/skills/suggestions/${encodeURIComponent(id)}/dismiss`, {}, { signal })
export const confirmBusinessAcceptance = (id, body, signal) => api.post(`/skills/suggestions/${encodeURIComponent(id)}/acceptance`, body, { signal })

export function createSkill({ name, kind = 'prompt', content = '', description = '', enabled = true, scope = null, visibility = 'personal' }) {
  return api.post('/skills', { name, kind, content, description, enabled, scope, visibility })
}

/**
 * 技能市场相似 Skill 搜索（沉淀编辑界面用）：并发查询多个主流市场
 */
export function searchSkillMarket(q, limit = 6) {
  return api.get('/skills/market/search', { params: { q, limit }, timeout: 20000 })
}

export function updateSkill(skillId, { name = null, description = null, content = null, enabled = null } = {}) {
  return api.put(`/skills/${encodeURIComponent(skillId)}`, { name, description, content, enabled })
}

export function deleteSkill(skillId) {
  return api.delete(`/skills/${encodeURIComponent(skillId)}`)
}

/**
 * Skill 文档（渐进式/懒加载）：
 * - getSkillDoc：L2 激活，拉取 SKILL.md 主体 + 可用 references 列表（不含正文）
 * - getSkillDocRef：L3 执行，按 path 单独拉取某一篇扩展参考文档
 */
export function getSkillDoc(skillId) {
  return api.get(`/skills/${encodeURIComponent(skillId)}/doc`)
}

export function getSkillDocRef(skillId, path) {
  return api.get(`/skills/${encodeURIComponent(skillId)}/doc/ref`, { params: { path } })
}

/**
 * 提交回答反馈（点赞/点踩 + 备注）
 */
export function submitFeedback({ sessionId, messageId, rating, comment = '' }) {
  return api.post('/chat/feedback', {
    session_id: sessionId,
    message_id: messageId,
    rating,
    comment,
  })
}

// ============================================
// 知识库 API
// ============================================

/**
 * 上传图片并处理
 */
export function uploadImage(file, ocrProvider, visibility = 'public', kbId = '', overrideText = '', title = '') {
  const formData = new FormData()
  formData.append('file', file)
  if (ocrProvider) {
    formData.append('ocr_provider', ocrProvider)
  }
  formData.append('visibility', visibility)
  if (kbId) {
    formData.append('kb_id', kbId)
  }
  if (overrideText) {
    formData.append('override_text', overrideText)
  }
  if (title) {
    formData.append('title', title)
  }
  return api.post('/knowledge/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,
  })
}

/**
 * 批量上传图片
 */
export function uploadImages(files, ocrProvider, visibility = 'public', kbId = '', title = '') {
  const formData = new FormData()
  files.forEach((file) => formData.append('files', file))
  if (ocrProvider) {
    formData.append('ocr_provider', ocrProvider)
  }
  formData.append('visibility', visibility)
  if (kbId) {
    formData.append('kb_id', kbId)
  }
  if (title) {
    formData.append('title', title)
  }
  return api.post('/knowledge/upload/batch', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,
  })
}

/**
 * 上传 Word/PDF 文档
 */
export function uploadDocument(file, docType, visibility = 'public', kbId = '', title = '') {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('doc_type', docType)
  formData.append('visibility', visibility)
  if (kbId) {
    formData.append('kb_id', kbId)
  }
  if (title) {
    formData.append('title', title)
  }
  return api.post('/knowledge/upload/document', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,
  })
}

/**
 * 预览 Word/PDF 文档分页内容（不入库）
 */
export function previewDocument(file, docType) {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('doc_type', docType)
  return api.post('/knowledge/preview-document', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,
  })
}

/**
 * 保存用户确认的文档页面到知识库
 */
export function saveDocumentPages(payload) {
  return api.post('/knowledge/save-document-pages', payload, {
    timeout: 300000,
  })
}

/**
 * 流式保存文档页面到知识库，SSE 逐页回传实时进度。
 * onEvent(ev) 事件：save_start / page_saved / page_error / save_done
 */
export async function saveDocumentPagesStream(payload, onEvent) {
  const token = localStorage.getItem('auth_token')
  const resp = await fetch('/api/knowledge/save-document-pages-stream', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
  })
  if (!resp.ok) {
    let detail = ''
    try {
      detail = (await resp.json()).detail || ''
    } catch (e) {
      /* 忽略解析失败 */
    }
    throw new Error(detail || `HTTP ${resp.status}`)
  }

  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let idx
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, idx)
      buf = buf.slice(idx + 2)
      const line = chunk.split('\n').find((l) => l.startsWith('data: '))
      if (!line) continue
      try {
        onEvent && onEvent(JSON.parse(line.slice(6)))
      } catch (e) {
        /* 忽略单条事件解析失败 */
      }
    }
  }
}

/**
 * 为已有 Word 条目生成原始排版 PDF 预览（按需转换）
 */
export function convertWordPdf(sourceImage) {
  return api.post('/knowledge/convert-word-pdf', { source_image: sourceImage }, {
    timeout: 300000,
  })
}

/**
 * 预览 OCR 结果
 */
export function previewOCR(file, ocrProvider) {
  const formData = new FormData()
  formData.append('file', file)
  if (ocrProvider) {
    formData.append('ocr_provider', ocrProvider)
  }
  return api.post('/knowledge/preview-ocr', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,
  })
}

// ============================================
// 知识库上传流水线：统一上传 → 后台解析 → 确认入库
// ============================================

/**
 * 统一文件上传（图片/Word/PDF 同一入口），XHR 实时上报上传进度。
 * 上传成功后后端自动后台解析，不立即入库。
 * @param {File} file
 * @param {string} ocrProvider 图片 OCR 引擎（仅图片生效）
 * @param {function} onProgress 进度回调 (0-100)
 * @returns {Promise<object>} 响应 data：{ success, item }
 */
export function uploadPendingFile(file, ocrProvider = '', onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/knowledge/pending/upload')
    const token = localStorage.getItem('auth_token')
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) {
        onProgress(Math.round((e.loaded / e.total) * 100))
      }
    }
    xhr.onload = () => {
      let data = null
      try {
        data = JSON.parse(xhr.responseText)
      } catch (e) {
        /* 忽略解析失败 */
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve({ data })
      } else {
        const err = new Error(data?.detail || `上传失败 HTTP ${xhr.status}`)
        err.response = { data, status: xhr.status }
        reject(err)
      }
    }
    xhr.onerror = () => reject(new Error('网络异常，上传失败'))
    const form = new FormData()
    form.append('file', file)
    if (ocrProvider) form.append('ocr_provider', ocrProvider)
    xhr.send(form)
  })
}

/**
 * 待处理文件列表（含解析状态）
 */
export function listPendingUploads() {
  return api.get('/knowledge/pending')
}

/**
 * 待处理文件详情（含解析全文/分页）
 */
export function getPendingUpload(itemId) {
  return api.get(`/knowledge/pending/${itemId}`)
}

/**
 * 保存解析结果编辑（入库前检查修正）
 */
export function updatePendingUpload(itemId, payload) {
  return api.put(`/knowledge/pending/${itemId}`, payload)
}

/**
 * 确认入库：写入知识库 + 后台编译 llm-wiki 卡片
 */
export function ingestPendingUpload(itemId, payload) {
  return api.post(`/knowledge/pending/${itemId}/ingest`, payload || {}, {
    timeout: 300000,
  })
}

/**
 * 解析失败后重新解析
 */
export function retryPendingParse(itemId) {
  return api.post(`/knowledge/pending/${itemId}/retry`)
}

/**
 * 删除待入库文件（连同磁盘文件）
 */
export function deletePendingUpload(itemId) {
  return api.delete(`/knowledge/pending/${itemId}`)
}

/**
 * 入库历史列表（仅本人成功入库记录），按入库时间倒序
 * @param {number} limit 每页条数（默认 50）
 * @param {number} offset 偏移量
 */
export function listIngestHistory(limit = 50, offset = 0) {
  return api.get('/knowledge/ingest-history', { params: { limit, offset } })
}

/**
 * 入库历史详情：某条记录的解析文档内容（文本片段，含页码）
 * @param {string} recordId
 */
export function getIngestHistoryContent(recordId) {
  return api.get(`/knowledge/ingest-history/${encodeURIComponent(recordId)}/content`)
}


/**
 * 获取知识库统计
 */
export function getKnowledgeStats() {
  return api.get('/knowledge/stats')
}

/**
 * 清空知识库
 */
export function clearKnowledge() {
  return api.delete('/knowledge/clear')
}

/**
 * 获取当前用户可见的主题知识库列表（含预设主题）
 */
export function listKnowledgeBases() {
  return api.get('/knowledge/bases')
}

/**
 * 创建主题知识库
 */
export function createKnowledgeBase({ name, topic, visibility }) {
  return api.post('/knowledge/bases', { name, topic, visibility })
}

/**
 * 删除知识库（及其全部条目）
 */
export function deleteKnowledgeBase(kbId) {
  return api.delete(`/knowledge/bases/${kbId}`)
}

/**
 * 修改知识库名称/主题
 */
export function updateKnowledgeBase(kbId, { name, topic }) {
  return api.patch(`/knowledge/bases/${kbId}`, { name, topic })
}

// ============================================
// 知识库详情 API（文档/思维导图/知识图谱/RAG 评估）
// ============================================

/**
 * 知识库文档表格（按来源去重，含大小/分块/状态）
 */
export function listKbDocuments(kbId, q = '') {
  return api.get(`/knowledge/bases/${kbId}/documents`, { params: q ? { q } : {} })
}

export function getKbMindmap(kbId, docPath = '') {
  return api.get(`/knowledge/bases/${kbId}/mindmap`, { params: docPath ? { doc_path: docPath } : {} })
}

export function rebuildKbMindmap(kbId, docPath = '') {
  return api.post(`/knowledge/bases/${kbId}/mindmap/rebuild`, null, { params: docPath ? { doc_path: docPath } : {} })
}

export function getKbGraph(kbId, docPath = '') {
  return api.get(`/knowledge/bases/${kbId}/graph`, { params: docPath ? { doc_path: docPath } : {} })
}

export function rebuildKbGraph(kbId, docPath = '') {
  return api.post(`/knowledge/bases/${kbId}/graph/rebuild`, null, { params: docPath ? { doc_path: docPath } : {} })
}

export function clearKbGraph(kbId) {
  return api.delete(`/knowledge/bases/${kbId}/graph`)
}

export function addKbGraphNode(kbId, { name, type, note }) {
  return api.post(`/knowledge/bases/${kbId}/graph/nodes`, { name, type, note })
}

export function deleteKbGraphNode(kbId, nodeId) {
  return api.delete(`/knowledge/bases/${kbId}/graph/nodes/${nodeId}`)
}

export function addKbGraphEdge(kbId, { source, target, label }) {
  return api.post(`/knowledge/bases/${kbId}/graph/edges`, { source, target, label })
}

export function deleteKbGraphEdge(kbId, edgeId) {
  return api.delete(`/knowledge/bases/${kbId}/graph/edges/${edgeId}`)
}

export function importKbGraphJsonl(kbId, jsonl) {
  return api.post(`/knowledge/bases/${kbId}/graph/import`, { jsonl })
}

export function searchKbGraphSemantic(kbId, q, topN = 10, threshold = 0.5) {
  return api.get(`/knowledge/bases/${kbId}/graph/semantic`, {
    params: { q, top_n: topN, threshold },
  })
}

// 图谱节点溯源：点击引用查看对应文档/百科页详细内容（需求3）
export function getKbGraphSourceContent(kbId, { title = '', path = '' } = {}) {
  return api.get(`/knowledge/bases/${kbId}/graph/source-content`, {
    params: { title, path },
  })
}

export function listKbEvalCases(kbId, groupId = '') {
  return api.get(`/knowledge/bases/${kbId}/eval/cases`, { params: { group_id: groupId } })
}

export function addKbEvalCase(kbId, { question, referenceAnswer = '', expectedKeywords = [], expectedSource = '', groupId = '' }) {
  return api.post(`/knowledge/bases/${kbId}/eval/cases`, {
    question,
    reference_answer: referenceAnswer,
    expected_keywords: expectedKeywords,
    expected_source: expectedSource,
    group_id: groupId,
  })
}

export function deleteKbEvalCase(kbId, caseId) {
  return api.delete(`/knowledge/bases/${kbId}/eval/cases/${caseId}`)
}

export function generateKbEvalCases(kbId, { count = 5, groupName = '', groupNote = '' } = {}) {
  return api.post(`/knowledge/bases/${kbId}/eval/cases/generate`, {
    count, group_name: groupName, group_note: groupNote,
  })
}

// 用例组 CRUD（自动生成成组、自命名备注、选组评估）
export function listKbEvalGroups(kbId) {
  return api.get(`/knowledge/bases/${kbId}/eval/groups`)
}

export function createKbEvalGroup(kbId, { name, note = '' }) {
  return api.post(`/knowledge/bases/${kbId}/eval/groups`, { name, note })
}

export function updateKbEvalGroup(kbId, groupId, { name = null, note = null } = {}) {
  return api.patch(`/knowledge/bases/${kbId}/eval/groups/${groupId}`, { name, note })
}

export function deleteKbEvalGroup(kbId, groupId) {
  return api.delete(`/knowledge/bases/${kbId}/eval/groups/${groupId}`)
}

export function startKbEvalRun(kbId, groupId = '') {
  return api.post(`/knowledge/bases/${kbId}/eval/runs`, { group_id: groupId })
}

export function listKbEvalRuns(kbId) {
  return api.get(`/knowledge/bases/${kbId}/eval/runs`)
}

export function getKbEvalRun(kbId, runId) {
  return api.get(`/knowledge/bases/${kbId}/eval/runs/${runId}`)
}

// 知识总结（book-to-skill 融合内置技能）
export function listKbSummaries(kbId) {
  return api.get(`/knowledge/bases/${kbId}/summaries`)
}

export function getKbSummary(kbId, summaryId) {
  return api.get(`/knowledge/bases/${kbId}/summaries/${summaryId}`)
}

export function generateKbSummaries(kbId, { recordId = '', force = false } = {}) {
  return api.post(`/knowledge/bases/${kbId}/summaries/generate`, { record_id: recordId, force })
}

export function getKbSummaryJobStatus(kbId) {
  return api.get(`/knowledge/bases/${kbId}/summaries/job_status`)
}

// ============================================
// 上传记录 API
// ============================================

/**
 * 获取上传记录列表
 */
export function getUploadRecords(limit = 50, offset = 0) {
  return api.get('/knowledge/records', { params: { limit, offset } })
}

/**
 * 获取单条上传记录
 */
export function getUploadRecord(recordId) {
  return api.get(`/knowledge/records/${recordId}`)
}

/**
 * 更新上传记录的 OCR 文本
 */
export function updateUploadRecord(recordId, ocrText) {
  return api.put(`/knowledge/records/${recordId}`, { ocr_text: ocrText })
}

/**
 * 删除上传记录
 */
export function deleteUploadRecord(recordId) {
  return api.delete(`/knowledge/records/${recordId}`)
}

/**
 * 润色 OCR 文本（用 LLM 调整语序）
 */
export function polishOCR(ocrText) {
  return api.post('/knowledge/polish-ocr', { ocr_text: ocrText })
}

/**
 * 获取知识库条目列表（按来源图片分组）
 * @param {string} q 按标题/文件名搜索关键字
 * @param {string} kbId 仅返回指定知识库的条目
 */
export function getKnowledgeEntries(q = '', kbId = '') {
  const params = {}
  if (q) params.q = q
  if (kbId) params.kb_id = kbId
  return api.get('/knowledge/entries', { params })
}

/**
 * 按来源图片删除知识库条目
 */
export function deleteKnowledgeEntriesBySource(sourceImage) {
  return api.delete('/knowledge/entries/by-source', { params: { source_image: sourceImage } })
}

/**
 * 移动知识文档（同来源全部条目）到目标知识库
 */
export function moveSourceToKb(sourceImage, targetKbId) {
  return api.post('/knowledge/entries/move-source', {
    source_image: sourceImage,
    target_kb_id: targetKbId,
  })
}

/**
 * 在知识库中搜索检索（kbId 非空时限定单个知识库）
 */
export function searchKnowledge(query, topK = 5, kbId = '') {
  return api.post('/knowledge/search', { query, top_k: topK, kb_id: kbId })
}

/**
 * 批量上传图片（SSE 流式进度）
 * 返回 fetch Response，需自行处理 EventSource 流
 */
export function uploadImagesBatch(files, ocrProvider, visibility = 'public', kbId = '') {
  const formData = new FormData()
  files.forEach((file) => formData.append('files', file))
  if (ocrProvider) {
    formData.append('ocr_provider', ocrProvider)
  }
  formData.append('visibility', visibility)
  if (kbId) {
    formData.append('kb_id', kbId)
  }
  const headers = {}
  const token = localStorage.getItem('auth_token')
  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  }
  return fetch('/api/knowledge/upload/batch', {
    method: 'POST',
    headers,
    body: formData,
  })
}

// ============================================
// 配置 & 健康
// ============================================

/**
 * 获取完整系统配置
 */
export function getSystemConfig() {
  return api.get('/config')
}

/**
 * 获取公开配置（无需登录）：注册开关 + 游客免费次数
 */
export function getPublicConfig() {
  return api.get('/config/public')
}

/**
 * 切换运行时提供商
 */
export function switchProvider(providerType, value) {
  return api.post('/config/provider', { provider_type: providerType, value })
}

/**
 * 保存提供商参数（管理员），同步为系统默认配置
 */
export function saveProviderSettings(category, provider, values) {
  return api.post('/config/provider-settings', { category, provider, values })
}

/**
 * 开启/关闭用户注册功能
 */
export function toggleRegistration(enabled) {
  return api.post('/config/registration', { enabled })
}

/**
 * 设定游客免费访问次数（仅管理员）
 */
export function setGuestLimit(limit) {
  return api.post('/config/guest-limit', { limit })
}

/**
 * 搜索 OpenRouter 免费模型列表
 * @param {string} search 搜索关键词
 * @param {boolean} refresh 是否强制刷新
 */
export function getOpenRouterModels(search = '', refresh = false) {
  return api.get('/config/openrouter-models', { params: { search, refresh }, timeout: 60000 })
}

/**
 * 将 OpenRouter 免费模型应用为系统 LLM
 */
export function applyOpenRouterModel(model, apiKey = '') {
  return api.post('/config/openrouter-apply', { model, api_key: apiKey })
}

/**
 * 保存知识助手专用模型配置（与问答界面模型分离）
 * @param {{enabled:boolean, provider:string, base_url:string, model:string, api_key:string}} cfg
 */
export function saveAssistantLLM(cfg) {
  return api.post('/config/assistant-llm', cfg)
}

/**
 * 测试知识助手专用模型连接（使用已保存配置）
 */
export function testAssistantLLMConnection() {
  return api.post('/config/test-assistant-llm', {}, { timeout: 60000 })
}

// ============================================
// 知识收藏 API
// ============================================

/**
 * 创建收藏
 */
export function createBookmark({ title, tags, content, sourceType, sourceInfo }) {
  return api.post('/bookmarks', { title, tags, content, source_type: sourceType, source_info: sourceInfo })
}

/**
 * 获取当前用户的收藏列表
 */
export function listBookmarks() {
  return api.get('/bookmarks')
}

/**
 * 删除收藏
 */
export function deleteBookmark(bookmarkId) {
  return api.delete(`/bookmarks/${bookmarkId}`)
}

/**
 * 测试 LLM 连接
 */
export function testLLMConnection(provider, model = '') {
  return api.post('/config/test-llm', { provider_type: 'llm', provider, model })
}

/**
 * 测试搜索连接
 */
export function testSearchConnection(provider) {
  return api.post('/config/test-search', { provider_type: 'search', provider })
}

/**
 * 测试 OCR 配置
 */
export function testOCRConnection(provider) {
  return api.post('/config/test-ocr', { provider_type: 'ocr', provider })
}

/**
 * 测试 Embedding 连接
 */
export function testEmbeddingConnection() {
  return api.post('/config/test-embedding', { provider_type: 'embedding', provider: '' })
}

/**
 * 保存 Redis 文件缓存配置（url 留空 = 回退 .env 默认）
 */
export function saveRedisConfig(payload) {
  return api.post('/config/redis', payload)
}

/**
 * 测试 Redis 连接（不传 url 则测当前生效配置）
 */
export function testRedisConnection(url = '') {
  return api.post('/config/test-redis', { url })
}

/**
 * 测试 Rerank 配置（本地模型 / DashScope API）
 */
export function testRerankConnection(provider) {
  return api.post('/config/test-rerank', { provider_type: 'rerank', provider })
}

// ============================================
// llm-wiki 知识百科 API
// ============================================

/**
 * 知识编译状态（开关/已编译页面数）
 */
export function getWikiStatus() {
  return api.get('/wiki/status')
}

/**
 * 百科页面列表（可按知识库/类型过滤）
 */
export function getWikiPages(params = {}) {
  return api.get('/wiki/pages', { params })
}

/**
 * 百科页面详情（完整 Markdown）
 */
export function getWikiPage(pageId) {
  return api.get(`/wiki/pages/${encodeURIComponent(pageId)}`)
}

/**
 * 删除百科页面（含其向量条目）
 */
export function deleteWikiPage(pageId) {
  return api.delete(`/wiki/pages/${encodeURIComponent(pageId)}`)
}

/**
 * digest 工作流：跨素材深度综合生成持久化百科条目（LLM 耗时长，单独放宽超时）
 */
export function generateWikiDigest(query) {
  return api.post('/wiki/digest', { query }, { timeout: 300000 })
}

/**
 * 存量资料批量补编译（管理员，后台调度）
 */
export function recompileWikiAll() {
  return api.post('/wiki/recompile-all')
}

// ============================================
// 对话/检索历史沉淀（llm-wiki 路径A：高频主题 → 私人综合词条）
// ============================================

/**
 * 对话沉淀预览：已沉淀私人词条 + 归纳出的高频候选主题
 * refresh=true 时调 LLM 归纳（稍慢），单独放宽超时
 */
export function getConversationTopics(refresh = true) {
  return api.get('/wiki/conversation/topics', { params: { refresh }, timeout: 120000 })
}

/**
 * 手动触发对话沉淀：把当前用户高频提问主题综合成私人 digest 词条（LLM 耗时长）
 */
export function compileConversationTopics() {
  return api.post('/wiki/conversation/compile', {}, { timeout: 300000 })
}

// ============================================
// 主问答语义缓存 API（开关由系统设置统一管理，开启后对所有用户生效）
// ============================================

/**
 * 语义缓存面板（构建在网关层）：开关/阈值/本人+公共条目数/累计命中 + 缓存列表
 * @param {number} limit 返回条目上限
 * @param {string} scope all|personal|public 过滤展示域
 */
export function getSemanticCache(limit = 50, scope = 'all') {
  return api.get('/chat/cache', { params: { limit, scope } })
}

/**
 * 开/关语义缓存（运行时覆盖）
 */
export function toggleSemanticCache(enabled) {
  return api.post('/chat/cache/toggle', { enabled })
}

/**
 * 清空当前用户的全部语义缓存
 */
export function clearSemanticCache() {
  return api.delete('/chat/cache')
}

/**
 * 删除当前用户的单条语义缓存
 */
export function deleteSemanticCacheEntry(entryId) {
  return api.delete(`/chat/cache/${entryId}`)
}

/**
 * 系统设置：保存语义缓存全局配置（管理员；enabled 开启后对所有用户生效，threshold 0.5~0.99）
 */
export function saveSemanticCacheConfig(payload) {
  return api.post('/config/semantic-cache', payload)
}

/**
 * 中断任务 checkpoint：查询会话待处理的「是否继续」任务
 */
export function listCheckpoints(sessionId) {
  return api.get('/chat/checkpoints', { params: { session_id: sessionId } })
}

/**
 * 中断任务 checkpoint：不继续 → 软删除（缓存保留 48h，记忆/日志留痕可检索）
 */
export function abandonCheckpoint(checkpointId) {
  return api.post(`/chat/checkpoints/${checkpointId}/abandon`)
}

// ============================================
// 知识助手 Agent API（侧栏问答 + 人工确认编辑）
// ============================================

/**
 * 知识助手问答（SSE 流式）。
 * payload: { message, page_id, page_title, route_name, route_label, page_state, user_actions, history, session_id }
 * onEvent(ev) 事件：session / status / thought / tool / clarify / token / confirm / done / error
 */
export async function assistantChat(payload, onEvent, signal) {
  const token = localStorage.getItem('auth_token')
  const resp = await fetch('/api/wiki/assistant/chat', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
    signal,
  })
  if (!resp.ok) {
    let detail = ''
    try {
      detail = (await resp.json()).detail || ''
    } catch (e) {
      /* 忽略解析失败 */
    }
    throw new Error(detail || `HTTP ${resp.status}`)
  }
  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let idx
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, idx)
      buf = buf.slice(idx + 2)
      const line = chunk.split('\n').find((l) => l.startsWith('data: '))
      if (!line) continue
      try {
        onEvent && onEvent(JSON.parse(line.slice(6)))
      } catch (e) {
        /* 忽略单条事件解析失败 */
      }
    }
  }
}

/**
 * 待确认编辑列表（可按 page_id 过滤）
 */
export function listAssistantEdits(pageId = '') {
  return api.get('/wiki/assistant/edits', { params: pageId ? { page_id: pageId } : {} })
}

/**
 * 确认并应用 Agent 提议的编辑（含向量重索引，放宽超时）
 */
export function approveAssistantEdit(editId) {
  return api.post(`/wiki/assistant/edits/${encodeURIComponent(editId)}/approve`, {}, { timeout: 120000 })
}

/**
 * 驳回 Agent 提议的编辑
 */
export function rejectAssistantEdit(editId) {
  return api.post(`/wiki/assistant/edits/${encodeURIComponent(editId)}/reject`)
}

/**
 * 历史助手会话列表（按最近更新倒序）
 */
export function listAssistantSessions() {
  return api.get('/wiki/assistant/sessions')
}

/**
 * 历史会话消息（含 meta，供回放思考/工具/追问/编辑卡）
 */
export function getAssistantSessionMessages(sessionId) {
  return api.get(`/wiki/assistant/sessions/${encodeURIComponent(sessionId)}/messages`)
}

/**
 * 删除历史会话（仅本人）
 */
export function deleteAssistantSession(sessionId) {
  return api.delete(`/wiki/assistant/sessions/${encodeURIComponent(sessionId)}`)
}

// ============================================
// Agent 可观测性 API（仅管理员）
// ============================================

/**
 * Agent 聚合指标：Token 消耗 / 响应延迟 / 成功率 / 工具调用次数 + 黄金信号
 * @param {number} days 统计窗口天数（默认 7）
 * @param {string} range 时间范围：days=近 N 天 / today=仅今天
 */
export function getObservabilityMetrics(days = 7, range = 'days', refresh = 0) {
  return api.get('/observability/metrics', { params: { days, range, refresh } })
}

/**
 * Tool Routing 调用链分析（仅 ops/admin）：参数合法率 / 任务成功率 / Schema Token /
 * 端到端延迟 / 越权暴露率 + 按工具/命名空间聚合 + 拦截事件明细
 * @param {number} days 统计窗口天数（默认 7）
 * @param {string} range 时间范围：days / today
 */
export function getToolRoutingMetrics(days = 7, range = 'days', refresh = 0) {
  return api.get('/observability/tool-routing', { params: { days, range, refresh } })
}

/** 标准化工具注册表快照（仅 ops/admin）：命名空间/标签/场景/参数 Schema/权限/风险等级/可用状态。 */
export function getToolRegistry() {
  return api.get('/observability/tool-registry')
}

/** 当前登录用户的业务概览，不含任何技术追踪数据。range: days / today */
export function getMyObservabilityMetrics(days = 7, range = 'days') {
  return api.get('/observability/my-metrics', { params: { days, range } })
}

/** 当前登录用户的「上下文窗口 + 记忆模块」使用概览。range: days / today */
export function getMyContextOverview(days = 7, range = 'days') {
  return api.get('/observability/my-context', { params: { days, range } })
}

/** 按对话窗口下钻的上下文构成：个人面板总集口径的会话级子集切片。range: days / today */
export function getMyContextSessions(days = 7, limit = 20, range = 'days') {
  return api.get('/observability/my-context/sessions', { params: { days, limit, range } })
}

/** 记忆概览钻取：kind=all/profile/retrieved/never_used/importance/type:<t> */
export function getMyMemoryDrill(kind = 'all') {
  return api.get('/observability/my-context/memory-drill', { params: { kind } })
}

/**
 * 记忆 Markdown 文件视图（静态/动态双轨，对齐 Claude Code 设计）：
 * 层概览 + 静态三层正文 + 个人叠加层 + 长期记忆文件视图；静态层仅管理员可编辑（长期记忆经记忆 CRUD 演进）
 */
export function getMyMemoryLayers(kbId = '') {
  return api.get('/me/memory/layers', { params: { kb_id: kbId } })
}

export function updateMyMemoryLayer(layer, content, kbId = '') {
  return api.put(`/me/memory/layers/${layer}`, { content, kb_id: kbId })
}

/** 编辑全局静态记忆层（user/project/local，仅管理员） */
export function updateStaticMemoryLayer(layer, content) {
  return api.put(`/me/memory/static/${layer}`, { content })
}

/** 短期记忆文件视图（本人会话限定）：transcript.jsonl/summary/task_state 概览与正文 */
export function getMySessionMemoryFiles(sessionId) {
  return api.get('/me/memory/session-files', { params: { session_id: sessionId } })
}

/** 个人可观测性钻取：Compaction 压缩链事件流 + 会话摘要边界标记 / 记忆写路径事件 */
export function getMyCompactDrill(limit = 30) {
  return api.get('/observability/my-context/compact-drill', { params: { limit } })
}

export function getMyMemoryEvents(limit = 30) {
  return api.get('/observability/my-context/memory-events', { params: { limit } })
}

/**
 * 单个对话的统一可观测视图（需求2）：会话内 traces + 上下文段构成 + 调用链 + 会话/用户记忆
 * @param {string} sessionId 会话 id
 * @param {object} params { day: 'YYYY-MM-DD' 按天筛选, trace_id: 选中某次请求 }
 */
export function getSessionObservability(sessionId, params = {}) {
  return api.get(`/observability/sessions/${encodeURIComponent(sessionId)}`, { params })
}

/**
 * 能力缺口沉淀建议（需求6，仅 ops/admin）：频繁场景提示沉淀为 skill/工具
 */
export function getSedimentSuggestions(days = 30, threshold = 3) {
  return api.get('/observability/sediment-suggestions', { params: { days, threshold } })
}

/**
 * Agent trace 列表（一次用户请求 = 一条 trace）
 * @param {object} params { agent, status, limit, offset }
 */
export function getObservabilityTraces(params = {}) {
  return api.get('/observability/traces', { params })
}

/**
 * trace 全链路详情：所有步骤 span（llm span 含完整 prompt 与 response）
 */
export function getObservabilityTrace(traceId) {
  return api.get(`/observability/traces/${encodeURIComponent(traceId)}`)
}

export function getObservabilityTraceLogs(traceId, params = {}) {
  return api.get(`/observability/traces/${encodeURIComponent(traceId)}/logs`, { params })
}

/**
 * 指标监控四方面聚合：质量 / 安全 / 业务（性能方面复用 /observability/metrics）
 * @param {number} days @param {string} range 'days' | 'today'
 */
export function getObsMonitor(days = 7, range = 'days', refresh = 0) {
  return api.get('/observability/monitor', { params: { days, range, refresh } })
}

// ---- 告警实时分析（质量/性能越限 → 归因证据 + 原因分析/优化建议）----

/** 告警列表：status='' 全部 | open | acked | resolved；返回 {alerts,total,unacked} */
export function getObsAlerts(params = {}) {
  return api.get('/observability/alerts', { params })
}

/** 确认告警（open → acked） */
export function ackObsAlert(alertId) {
  return api.post(`/observability/alerts/${encodeURIComponent(alertId)}/ack`)
}

/** 处置告警（→ resolved，记录处置人） */
export function resolveObsAlert(alertId) {
  return api.post(`/observability/alerts/${encodeURIComponent(alertId)}/resolve`)
}

/** 强制重跑原因分析（证据 + LLM 建议刷新） */
export function reanalyzeObsAlert(alertId) {
  return api.post(`/observability/alerts/${encodeURIComponent(alertId)}/reanalyze`)
}

/** 手动触发一次告警扫描（后台周期任务之外的即时入口） */
export function scanObsAlerts() {
  return api.post('/observability/alerts/scan')
}

/** 在线采样评测：近窗口聚合 + 明细（DeepEval 风格质量回流） */
export function getObsOnlineEval(days = 7, limit = 50, offset = 0) {
  return api.get('/observability/online-eval', { params: { days, limit, offset } })
}

/** 语义缓存监控：命中率/命中 vs 未命中对比/节省/空间/趋势/语义详情 */
export function getObsCacheMonitor(days = 7, refresh = 0) {
  return api.get('/observability/cache-monitor', { params: { days, refresh } })
}

/**
 * 工具调用链路：按 trace 聚合的工具 span 序列
 */
export function getObsToolChains(days = 7, range = 'days', limit = 50, refresh = 0) {
  return api.get('/observability/tool-chains', { params: { days, range, limit, refresh } })
}

/**
 * 日志记录模块：可选日期与用户列表
 */
export function getObsLogsMeta() {
  return api.get('/observability/logs/meta')
}

/**
 * 日志记录模块：单日系统日志查询（按用户/级别/关键词过滤）
 * @param {object} params { date, user, level, q, limit, offset }
 */
export function getObsLogs(params = {}) {
  return api.get('/observability/logs', { params })
}

/**
 * DashBoard 偏好：当前用户选中的指标卡（空数组=未保存，前端用默认集）
 */
export function getObsDashboard() {
  return api.get('/observability/dashboard')
}

export function saveObsDashboard(cards) {
  return api.put('/observability/dashboard', { cards })
}

/**
 * 指标数字钻取：会话总数 42 → 42 条会话明细（通用列定义 + 行 + 总数）
 * @param {string} type sessions|messages|active_users|uploads|kbs|wiki|memories|feedbacks|eval_runs|sec_events|tool_calls|tool_blocked|traces
 */
export function getObsDrill(type, limit = 200, days = 7, range = 'days', page = 1, pageSize = 20, metric = '') {
  return api.get('/observability/drill', { params: { type, limit, days, range, page, page_size: pageSize, metric } })
}

/**
 * Skill 预审记录（仅 ops/admin）：汇总 + 明细列表，拒绝行为重点暴露
 */
export function getSkillReviews(limit = 30) {
  return api.get('/observability/skill-reviews', { params: { limit } })
}

/**
 * 链接正文「内容润色」：先按 Skill 配置（scope=polish）做确定性清洗，
 * 去角标/噪声行/多余空格，保留段落顺序与自然段，不新增内容；
 * 传入 direction（润色方向）时再走网关 content_polish 角色做一次 LLM 改写。
 */
export function cleanArticle(text, direction = '') {
  return api.post('/knowledge/clean-article', { text, direction })
}


/**
 * 获取知识编译配置
 */
export function getWikiConfig() {
  return api.get('/wiki/config')
}

/**
 * 保存知识编译配置（仅管理员）
 */
export function saveWikiConfig(payload) {
  return api.post('/wiki/config', payload)
}

/**
 * 健康检查
 */
export function healthCheck() {
  return api.get('/health')
}

// ============================================
// 认证 API
// ============================================

/**
 * 用户注册
 */
export function registerUser(username, password, contact) {
  return api.post('/auth/register', { username, password, contact })
}

/**
 * 用户登录
 */
export function loginUser(username, password) {
  return api.post('/auth/login', { username, password })
}

/**
 * 用户登出
 */
export function logoutUser() {
  return api.post('/auth/logout')
}

/**
 * 忘记密码：凭「用户名 + 注册联系方式」验证身份后重置密码（免登录）
 */
export function forgotPassword(username, contact, newPassword) {
  return api.post('/auth/forgot-password', {
    username,
    contact,
    new_password: newPassword,
  })
}

/**
 * 获取当前登录用户信息
 */
export function getCurrentUser() {
  return api.get('/auth/me')
}

/**
 * 修改当前登录用户的个人信息（用户名/联系方式/密码）
 */
export function updateProfile(data) {
  return api.put('/auth/me', data)
}

/**
 * 当前用户个人使用看板（近 N 天）
 */
export function getMyUsageStats(days = 30) {
  return api.get('/auth/me/stats', { params: { days } })
}

/**
 * 获取所有用户列表（管理员）
 */
export function listUsers() {
  return api.get('/auth/users')
}

/**
 * 启用/禁用用户（管理员）
 */
export function setUserActive(userId, isActive) {
  return api.put(`/auth/users/${userId}/active`, { is_active: isActive })
}

/**
 * 修改用户角色（管理员）：role 取值 user / admin / ops
 */
export function setUserRole(userId, role) {
  return api.put(`/auth/users/${userId}/role`, { role })
}

/**
 * 删除用户（管理员）
 */
export function deleteUser(userId) {
  return api.delete(`/auth/users/${userId}`)
}

/**
 * 用户统计看板汇总（管理员）
 */
export function getUsersStats() {
  return api.get('/auth/users/stats')
}

/**
 * 单个用户统计详情（管理员）：每日趋势 + 点踩问题清单
 */
export function getUserStatsDetail(userId) {
  return api.get(`/auth/users/${userId}/stats`)
}

// ============================================
// Agent 回归评测 API（管理员）
// ============================================

/** 评测集列表（含用例数与最近运行） */
export function listEvalDatasets() {
  return api.get('/eval/datasets')
}

/** 新建评测集（kind: rag | agent，Agent 轨迹评测集用 agent） */
export function createEvalDataset({ name, description = '', kind = 'rag' }) {
  return api.post('/eval/datasets', { name, description, kind })
}

/** 删除评测集（级联删除用例/运行/结果） */
export function deleteEvalDataset(datasetId) {
  return api.delete(`/eval/datasets/${datasetId}`)
}

/** 评测集内用例列表 */
export function listEvalCases(datasetId) {
  return api.get(`/eval/datasets/${datasetId}/cases`)
}

/** 新增单条用例 */
export function createEvalCase(datasetId, payload) {
  return api.post(`/eval/datasets/${datasetId}/cases`, payload)
}

/** 删除单条用例 */
export function deleteEvalCase(caseId) {
  return api.delete(`/eval/cases/${caseId}`)
}

/** JSON 批量导入用例：cases=[{question, expected_keywords?, reference_answer?, expected_source?}] */
export function importEvalCases(datasetId, cases) {
  return api.post(`/eval/datasets/${datasetId}/cases/import`, { cases })
}

/** 从点踩反馈导入用例（去重） */
export function importEvalCasesFromFeedback(datasetId) {
  return api.post(`/eval/datasets/${datasetId}/cases/from-feedback`)
}

/** 发起评测运行，返回 { run_id, status }；经评估器发起时携带其指标配置 */
export function startEvalRun(datasetId, evaluatorId = '') {
  return api.post(`/eval/datasets/${datasetId}/runs`, evaluatorId ? { evaluator_id: evaluatorId } : {})
}

/** 运行历史（含 summary 与进度计数） */
export function listEvalRuns(datasetId) {
  return api.get('/eval/runs', { params: { dataset_id: datasetId } })
}

/** 全部评测集的运行历史（实验页签） */
export function listAllEvalRuns() {
  return api.get('/eval/runs')
}

/** 运行详情（run + 结果明细 + 上一次 finished run 环比） */
export function getEvalRun(runId) {
  return api.get(`/eval/runs/${runId}`)
}

// ---- 评估器（基于已有评测集构建的评测工作流）----

/** 评估器列表（绑定评测集名称/用例数 + 运行次数与最近运行） */
export function listEvalEvaluators() {
  return api.get('/eval/evaluators')
}

/** 基于已有评测集创建评估器（metrics 空=默认 Ragas 四指标；可选 hallucination/geval；hitK=Hit@K 的 K） */
export function createEvalEvaluator({ name, datasetId, description = '', metrics = [], gevalCriteria = '', hitK = 5 }) {
  return api.post('/eval/evaluators', {
    name, dataset_id: datasetId, description, metrics, geval_criteria: gevalCriteria, hit_k: hitK,
  })
}

/** 编辑评估器名称/描述/指标配置/Hit@K */
export function updateEvalEvaluator(evaluatorId, { name, description, metrics, gevalCriteria, hitK }) {
  const payload = {}
  if (name !== undefined) payload.name = name
  if (description !== undefined) payload.description = description
  if (metrics !== undefined) payload.metrics = metrics
  if (gevalCriteria !== undefined) payload.geval_criteria = gevalCriteria
  if (hitK !== undefined) payload.hit_k = hitK
  return api.put(`/eval/evaluators/${evaluatorId}`, payload)
}

/** 删除评估器（不影响评测集与运行历史） */
export function deleteEvalEvaluator(evaluatorId) {
  return api.delete(`/eval/evaluators/${evaluatorId}`)
}

// ---- 测试集构建：候选池（LLM 基于 KB 生成 / 日志挖掘）+ 人工审核 ----

/** LLM 基于知识库生成候选用例（pending，待人工审核，不直入评测集） */
export function generateEvalCandidates({ datasetId, kbId, count = 5 }) {
  return api.post('/eval/candidates/generate', { dataset_id: datasetId, kb_id: kbId, count })
}

/** 立即触发一轮日志挖掘（新增配对达量才产出候选；datasetId 缺省用日志挖掘候选集） */
export function mineEvalCandidates(datasetId = '') {
  return api.post('/eval/candidates/mine', null, { params: { dataset_id: datasetId } })
}

/** 候选列表（分页 + 状态过滤 + pending 计数；返回前脱敏） */
export function listEvalCandidates(params = {}) {
  return api.get('/eval/candidates', { params })
}

/** 审核通过：可编辑字段后入评测集（origin 继承候选来源） */
export function approveEvalCandidate(candidateId, edits = {}) {
  return api.post(`/eval/candidates/${candidateId}/approve`, edits)
}

/** 审核拒绝（保留记录可追溯） */
export function rejectEvalCandidate(candidateId, reviewNote = '') {
  return api.post(`/eval/candidates/${candidateId}/reject`, { review_note: reviewNote })
}

/** 批量通过（仅处理 pending，逐条隔离） */
export function batchApproveEvalCandidates(ids) {
  return api.post('/eval/candidates/batch-approve', { ids })
}

/** 自动构建配置 + 运行状态（周期任务：日志挖掘 / LLM 基于知识库生成） */
export function getEvalAutoBuild() {
  return api.get('/eval/auto-build')
}

/** 保存自动构建配置（下一轮心跳即生效，无需重启） */
export function saveEvalAutoBuild({ miningEnabled, kbGenEnabled, kbId, datasetId, count, intervalSeconds }) {
  return api.post('/eval/auto-build', {
    mining_enabled: !!miningEnabled,
    kb_gen_enabled: !!kbGenEnabled,
    kb_id: kbId || '',
    dataset_id: datasetId || '',
    count: count || 5,
    interval_seconds: intervalSeconds || 3600,
  })
}

/** 立即跑一轮自动构建（与周期任务同一入口，产出仍进待审池） */
export function runEvalAutoBuild() {
  return api.post('/eval/auto-build/run')
}

// ---- BadCase 分析框架（多源收集 / 归因 / 转用例闭环 / 标记）----

/** BadCase 列表（status/category/source_type 过滤 + 分页 + 分类/状态计数；脱敏） */
export function listEvalBadCases(params = {}) {
  return api.get('/eval/badcases', { params })
}

/** LLM 归因增强（超时/失败降级规则化模板，不阻断） */
export function analyzeEvalBadCase(badcaseId) {
  return api.post(`/eval/badcases/${badcaseId}/analyze`)
}

/** 转评测用例：RAG 源直入草稿用例；Agent 源转候选待审核（参考答案必须补标） */
export function evalBadCaseToCase(badcaseId, { datasetId, question, referenceAnswer, expectedKeywords, expectedSource, agentSpec }) {
  const payload = { dataset_id: datasetId }
  if (question !== undefined) payload.question = question
  if (referenceAnswer !== undefined) payload.reference_answer = referenceAnswer
  if (expectedKeywords !== undefined) payload.expected_keywords = expectedKeywords
  if (expectedSource !== undefined) payload.expected_source = expectedSource
  if (agentSpec !== undefined) payload.agent_spec = agentSpec
  return api.post(`/eval/badcases/${badcaseId}/to-case`, payload)
}

/** 人工标记已修复/忽略/重新打开（status: fixed | ignored | open） */
export function markEvalBadCase(badcaseId, status, note = '') {
  return api.post(`/eval/badcases/${badcaseId}/mark`, { status, note })
}

// ---- Agent 轨迹评测（离线真实运行 + 在线 trace 采样 + 手动单 trace）----

/** 发起 Agent 离线评测（v2：版本快照/组合/预算冻结，立即返回 run_id） */
export function startAgentEvalRun({ datasetId, matchMode = 'superset', argsMatch = false,
  datasetVersionId = '', profileVersionId = '', budget = null, mode = 'react' }) {
  const payload = { dataset_id: datasetId, match_mode: matchMode, args_match: argsMatch, mode }
  if (datasetVersionId) payload.dataset_version_id = datasetVersionId
  if (profileVersionId) payload.profile_version_id = profileVersionId
  if (budget) payload.budget = budget
  return api.post('/eval/agent/runs', payload)
}

/** Agent 评测运行历史（含 summary 与进度计数） */
export function listAgentEvalRuns(datasetId = '') {
  return api.get('/eval/agent/runs', { params: { dataset_id: datasetId } })
}

/** Agent 评测详情（run + summary + 逐用例动态指标/证据/复核/门禁） */
export function getAgentEvalRun(runId) {
  return api.get(`/eval/agent/runs/${runId}`)
}

/** 请求取消运行（停止派发；已发出供应商调用不可撤销） */
export function cancelAgentEvalRun(runId) {
  return api.post(`/eval/agent/runs/${runId}/cancel`)
}

/** 显式重试未完成用例（新运行关联基线，不覆盖原结果） */
export function retryAgentEvalRun(runId) {
  return api.post(`/eval/agent/runs/${runId}/retry`)
}

/** 同集基线对比（逐例差异 + 版本漂移检测） */
export function compareAgentEvalRuns(baseId, targetId) {
  return api.get('/eval/agent/runs/compare', { params: { base_id: baseId, target_id: targetId } })
}

/** 任务发起前预检查（字段/证据就绪 + 预计调用数） */
export function getAgentPreflight(datasetId, { versionId = '', profileVersionId = '' } = {}) {
  return api.get(`/eval/agent/datasets/${datasetId}/preflight`,
    { params: { version_id: versionId, profile_version_id: profileVersionId } })
}

/** 评估器注册表 + 三套组合模板 */
export function getAgentMetricRegistry() {
  return api.get('/eval/agent/metrics')
}

// ---- Agent 评估器组合（草稿 CRUD + 发布不可变版本）----
export function listAgentProfiles() {
  return api.get('/eval/agent/profiles')
}
export function createAgentProfile({ name, description = '', config }) {
  return api.post('/eval/agent/profiles', { name, description, config })
}
export function updateAgentProfile(profileId, { name, description, config }) {
  const payload = {}
  if (name !== undefined) payload.name = name
  if (description !== undefined) payload.description = description
  if (config !== undefined) payload.config = config
  return api.put(`/eval/agent/profiles/${profileId}`, payload)
}
export function deleteAgentProfile(profileId) {
  return api.delete(`/eval/agent/profiles/${profileId}`)
}
export function publishAgentProfile(profileId) {
  return api.post(`/eval/agent/profiles/${profileId}/publish`)
}
export function getAgentProfileVersion(versionId) {
  return api.get(`/eval/agent/profile-versions/${versionId}`)
}

/** 追加式人工复核（记录原分/新分/理由，不覆盖自动结果） */
export function addAgentReview({ ownerKind = 'agent_result', ownerId, metric, newScore, reason }) {
  return api.post('/eval/agent/reviews',
    { owner_kind: ownerKind, owner_id: ownerId, metric, new_score: newScore, reason })
}

// ---- Agent 评测集版本化（发布不可变快照 + 用例编辑/导出）----
export function updateEvalDataset(datasetId, { name, description, lifecycle }) {
  const payload = {}
  if (name !== undefined) payload.name = name
  if (description !== undefined) payload.description = description
  if (lifecycle !== undefined) payload.lifecycle = lifecycle
  return api.put(`/eval/datasets/${datasetId}`, payload)
}
export function publishEvalDataset(datasetId, note = '') {
  return api.post(`/eval/datasets/${datasetId}/publish`, { note })
}
export function listEvalDatasetVersions(datasetId) {
  return api.get(`/eval/datasets/${datasetId}/versions`)
}
export function getEvalDatasetVersion(versionId) {
  return api.get(`/eval/dataset-versions/${versionId}`)
}
export function updateEvalCase(caseId, payload) {
  return api.put(`/eval/cases/${caseId}`, payload)
}
export function exportEvalCases(datasetId) {
  return api.get(`/eval/datasets/${datasetId}/cases/export`)
}

/** 在线 Agent 评测：近窗口聚合 + 明细（返回前脱敏） */
export function getAgentOnlineEval(days = 7, limit = 50, offset = 0) {
  return api.get('/eval/agent/online', { params: { days, limit, offset } })
}

/** 在线采样配置（展示与执行同一口径） */
export function getAgentOnlineConfig() {
  return api.get('/eval/agent/online/config')
}
export function updateAgentOnlineConfig({ enabled, sampleRate, maxPerRound }) {
  const payload = {}
  if (enabled !== undefined) payload.enabled = enabled
  if (sampleRate !== undefined) payload.sample_rate = sampleRate
  if (maxPerRound !== undefined) payload.max_per_round = maxPerRound
  return api.put('/eval/agent/online/config', payload)
}

/** 手动单 trace 评测（可附期望工具序列与匹配模式） */
export function evaluateAgentTrace(traceId, { expectedTools, matchMode = 'superset', argsMatch = false } = {}) {
  const payload = { match_mode: matchMode, args_match: argsMatch }
  if (expectedTools !== undefined) payload.expected_tools = expectedTools
  return api.post(`/eval/agent/traces/${encodeURIComponent(traceId)}/evaluate`, payload)
}

/** BadCase 按标签专项复测（复制匹配用例快照到新草稿集并发起运行，不改原发布集） */
export function retestBadCasesByTags(tags, datasetId = '') {
  return api.post('/eval/badcases/retest-by-tags', { tags, dataset_id: datasetId })
}

// ---- Prompt / Skill 专项评测（静态断言 + Rubric 打分 + A/B + 优化上线）----

/** 可评测目标：系统提示词 + 当前管理员的用户技能 */
export function listPromptSkillTargets() {
  return api.get('/eval/prompt-skill/targets')
}

/** 系统提示词版本历史与当前生效版本 */
export function getPromptVersions() {
  return api.get('/eval/prompt-skill/prompt-versions')
}

/** 发起 Prompt/Skill 评测，返回 { eval_id, status }；可选关联完整 Agent 回归基线/候选运行 */
export function startPromptSkillEval(targetType, targetId, baselineRunId = '', candidateRunId = '') {
  return api.post('/eval/prompt-skill/evaluate', {
    target_type: targetType, target_id: targetId,
    baseline_run_id: baselineRunId, candidate_run_id: candidateRunId,
  })
}

/** Prompt/Skill 评测历史（概要） */
export function listPromptSkillEvals(params = {}) {
  return api.get('/eval/prompt-skill/evals', { params })
}

/** Prompt/Skill 评测详情 */
export function getPromptSkillEval(evalId) {
  return api.get(`/eval/prompt-skill/evals/${encodeURIComponent(evalId)}`)
}

/** 对优化候选发起 A/B 行为对比 */
export function startPromptSkillAB(evalId, datasetId) {
  return api.post(`/eval/prompt-skill/evals/${encodeURIComponent(evalId)}/ab`, { dataset_id: datasetId })
}

/** 上线：Prompt 发布新版本 / Skill 更新内容 */
export function publishPromptSkill(evalId, content = null) {
  return api.post(`/eval/prompt-skill/evals/${encodeURIComponent(evalId)}/publish`, { content })
}


// ============================================
// CI/CD 流水线 API（管理员 / 运维角色）
// ============================================

/** 流水线阶段元信息（流程图渲染用） */
export function getPipelineStages() {
  return api.get('/pipeline/stages')
}

/** 读取流水线配置（EDD 阈值/评测集/各阶段命令） */
export function getPipelineSettings() {
  return api.get('/pipeline/settings')
}

/** 保存流水线配置 */
export function savePipelineSettings(payload) {
  return api.put('/pipeline/settings', payload)
}

/** 发起一次流水线运行，返回 { run_id, status } */
export function startPipelineRun(gitRef = '', trigger = 'manual') {
  return api.post('/pipeline/runs', { git_ref: gitRef, trigger })
}

/** 流水线运行历史 */
export function listPipelineRuns(limit = 20) {
  return api.get('/pipeline/runs', { params: { limit } })
}

/** 流水线运行详情（六阶段状态 + 日志 + EDD 门控结果） */
export function getPipelineRun(runId) {
  return api.get(`/pipeline/runs/${encodeURIComponent(runId)}`)
}

/** 人工中止流水线运行 */
export function abortPipelineRun(runId) {
  return api.post(`/pipeline/runs/${encodeURIComponent(runId)}/abort`)
}

// ============================================
// 模型网关 API（LLM Local Gateway，管理员 / 运维角色）
// ============================================

/** 网关总览：渠道/密钥计数 + 近 7 天统计 + 最近风险日志 */
export function getGatewayOverview() {
  return api.get('/gateway/overview')
}

/** 网关调用统计（仪表盘） */
export function getGatewayStats(days = 7) {
  return api.get('/gateway/stats', { params: { days } })
}

/** Token 用量分析（两源合并）：网关日志/按密钥/配额水位 + Agent 段构成 */
export function getGatewayTokenAnalysis(days = 7, range = 'days') {
  return api.get('/gateway/token-analysis', { params: { days, range } })
}

/** Token 分析钻取：某模型/某渠道（路由规则）在时间窗内每次请求的 Token 明细 */
export function getGatewayTokenRequests(params) {
  return api.get('/gateway/token-requests', { params })
}

/** Agent 上下文构成 explorer：默认最新对话；历史对话按 date/session/trace 两级筛选查看 */
export function getContextExplorer({ date = '', sessionId = '', traceId = '' } = {}) {
  return api.get('/observability/context-explorer', { params: { date, session_id: sessionId, trace_id: traceId } })
}

// ---- 上游管理（协议 + Base URL + Key + 成本层级 + 模型清单 + 权重/健康/延迟）----
export function listGatewayUpstreams() {
  return api.get('/gateway/upstreams')
}
export function createGatewayUpstream(payload) {
  return api.post('/gateway/upstreams', payload)
}
export function updateGatewayUpstream(upstreamId, payload) {
  return api.put(`/gateway/upstreams/${encodeURIComponent(upstreamId)}`, payload)
}
export function deleteGatewayUpstream(upstreamId) {
  return api.delete(`/gateway/upstreams/${encodeURIComponent(upstreamId)}`)
}
export function cloneGatewayUpstream(upstreamId) {
  return api.post(`/gateway/upstreams/${encodeURIComponent(upstreamId)}/clone`)
}
export function testGatewayUpstream(upstreamId, model = '') {
  return api.post(`/gateway/upstreams/${encodeURIComponent(upstreamId)}/test`, { model })
}
export function resetGatewayUpstreamHealth(upstreamId) {
  return api.post(`/gateway/upstreams/${encodeURIComponent(upstreamId)}/reset-health`)
}
export function listOpenRouterFreeModels() {
  return api.get('/gateway/openrouter-free')
}

// ---- 路由规则（模型模式 → 上游列表 + 负载均衡策略）----
export function listGatewayRoutingRules() {
  return api.get('/gateway/routing-rules')
}
export function createGatewayRoutingRule(payload) {
  return api.post('/gateway/routing-rules', payload)
}
export function updateGatewayRoutingRule(ruleId, payload) {
  return api.put(`/gateway/routing-rules/${encodeURIComponent(ruleId)}`, payload)
}
export function deleteGatewayRoutingRule(ruleId) {
  return api.delete(`/gateway/routing-rules/${encodeURIComponent(ruleId)}`)
}

// ---- 密钥与配额 ----
export function listGatewayKeys() {
  return api.get('/gateway/keys')
}
export function createGatewayKey(payload) {
  return api.post('/gateway/keys', payload)
}
export function updateGatewayKey(keyId, payload) {
  return api.put(`/gateway/keys/${encodeURIComponent(keyId)}`, payload)
}
export function deleteGatewayKey(keyId) {
  return api.delete(`/gateway/keys/${encodeURIComponent(keyId)}`)
}
export function resetGatewayKey(keyId) {
  return api.post(`/gateway/keys/${encodeURIComponent(keyId)}/reset`)
}

// ---- 请求日志与审计 ----
export function queryGatewayLogs(params = {}) {
  return api.get('/gateway/logs', { params })
}
export function getGatewayLog(logId) {
  return api.get(`/gateway/logs/${encodeURIComponent(logId)}`)
}
export function purgeGatewayLogs() {
  return api.delete('/gateway/logs')
}

// ---- 安全审计中心 ----
export function getGatewayRules() {
  return api.get('/gateway/rules')
}
export function getGatewaySettings() {
  return api.get('/gateway/settings')
}
export function saveGatewaySettings(payload) {
  return api.put('/gateway/settings', payload)
}
export function gatewayScanPreview(text) {
  return api.post('/gateway/scan-preview', { text })
}

// ---- 安全审计中心：风险事件闭环（记录→弹窗→模型建议→处理留痕）----
export function listGatewaySecurityEvents(params = {}) {
  return api.get('/gateway/security-events', { params })
}
export function getGatewaySecurityEvent(eventId) {
  return api.get(`/gateway/security-events/${encodeURIComponent(eventId)}`)
}
export function ackGatewaySecurityEvents(eventIds = []) {
  return api.post('/gateway/security-events/ack', { event_ids: eventIds })
}
export function suggestGatewaySecurityEvent(eventId) {
  return api.post(`/gateway/security-events/${encodeURIComponent(eventId)}/suggest`)
}
export function resolveGatewaySecurityEvent(eventId, payload) {
  return api.post(`/gateway/security-events/${encodeURIComponent(eventId)}/resolve`, payload)
}
export function reopenGatewaySecurityEvent(eventId) {
  return api.post(`/gateway/security-events/${encodeURIComponent(eventId)}/reopen`)
}
export function deleteGatewaySecurityEvent(eventId) {
  return api.delete(`/gateway/security-events/${encodeURIComponent(eventId)}`)
}

// ---- 当前用户配额状态（聊天界面友好提示，普通登录用户可访问）----
export function getMyGatewayQuota() {
  return api.get('/gateway/my-quota')
}

// ---- （模型注册表与旧上游端点已退役：模型清单并入上游、连接配置归属上游）----

// ---- 业务路由（role → 规则 + 模型）----
export function listGatewayRoleRoutes() {
  return api.get('/gateway/role-routes')
}
export function upsertGatewayRoleRoute(role, payload) {
  return api.put(`/gateway/role-routes/${encodeURIComponent(role)}`, payload)
}
export function deleteGatewayRoleRoute(role) {
  return api.delete(`/gateway/role-routes/${encodeURIComponent(role)}`)
}

// ---- 当前用户可用规则（聊天页路由下拉，普通登录用户可访问）----
export function listMyGatewayRules(model = '') {
  return api.get('/gateway/my-rules', { params: { model } })
}

// ---- 聊天页模型下拉：匹配路由规则的上游模型清单（普通登录用户可访问）----
export function getMyChatModels() {
  return api.get('/gateway/my-chat-models')
}

// ---- 系统内部出网密钥：配置现状与轮换（管理员/运维）----
export function getGatewayInternalKey() {
  return api.get('/gateway/keys/internal')
}
export function rotateGatewayInternalKey() {
  return api.post('/gateway/keys/internal/rotate')
}

export default api

