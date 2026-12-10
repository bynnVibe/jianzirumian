<template>
  <aside class="sidebar" :class="{ 'sidebar-open': open }">
    <!-- 移动端关闭按钮 -->
    <button class="sidebar-close-btn" @click="$emit('close')" aria-label="关闭菜单">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="20" height="20">
        <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
      </svg>
    </button>

    <!-- 品牌区域 -->
    <div class="brand">
      <div class="brand-icon">
        <svg class="leaf-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 19l7-7 3 3-7 7-3-3z"/>
          <path d="M18 13l-1.5-7.5L2 2l3.5 14.5L13 18l5-5z"/>
          <path d="M2 2l7.586 7.586"/>
          <circle cx="11" cy="11" r="2"/>
        </svg>
      </div>
      <div>
        <h1 class="brand-title">见字如面</h1>
        <p class="brand-subtitle">手写笔记知识库</p>
      </div>
    </div>

    <!-- 操作按钮 -->
    <div class="actions" v-if="!auth.isOps">
      <button class="btn-new-chat" @click="handleNewChat">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon">
          <line x1="12" y1="5" x2="12" y2="19"/>
          <line x1="5" y1="12" x2="19" y2="12"/>
        </svg>
        新对话
      </button>
    </div>

    <!-- 配置与管理的入口 -->
    <div class="actions config-actions">
      <!-- 知识库（整合 管理/收藏/百科 三入口，进入知识库控制台；运维角色不可见） -->
      <router-link v-if="!auth.isOps" to="/kb" class="btn-upload" :class="{ active: isKnowledgeHub }" @click="handleNavClick" @mouseenter="preloadPath('/kb')">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon">
          <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>
        </svg>
        知识库
      </router-link>

      <!-- Skill 配置：管理自己的技能并决定是否应用（运维角色不可见） -->
      <router-link v-if="auth.isAuthenticated && !auth.isOps" to="/skills" class="btn-upload" :class="{ active: route.name === 'Skills' }" @click="handleNavClick" @mouseenter="preloadPath('/skills')">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon">
          <path d="M13 2L4.5 12.5H11L10 22l8.5-10.5H12L13 2z"/>
        </svg>
        Skill 配置
      </router-link>

      <!-- 工具治理已迁入系统管理控制台（/admin/tools，仅管理员/运维可见） -->

      <router-link v-if="auth.isAuthenticated && !auth.canOps" to="/observability" class="btn-upload" :class="{ active: route.name === 'MyObservability' }" @click="handleNavClick" @mouseenter="preloadPath('/observability')">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon">
          <path d="M3 3v18h18"/><path d="M7 14l4-4 4 3 6-8"/>
        </svg>
        可观测性
      </router-link>

      <!-- 系统管理（管理员/运维可见）：进入独立管理控制台，收纳系统设置/用户管理/CI-CD/模型网关/回归评测/可观测性 -->
      <router-link
        v-if="auth.canOps"
        to="/admin"
        class="btn-upload"
        :class="{ active: isAdminConsole }"
        @click="handleNavClick"
        @mouseenter="preloadPath('/admin/gateway'); preloadPath('/admin/observability')"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon">
          <circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/>
        </svg>
        系统管理
      </router-link>
    </div>

    <!-- 聊天历史（运维角色不展示对话历史） -->
    <div class="history-section" v-if="!auth.isOps">
      <div class="section-header">
        <span class="section-title">对话历史</span>
        <span class="session-count" v-if="sessions.length">{{ sessions.length }}</span>
      </div>

      <div class="history-list" v-if="sessions.length > 0">
        <div
          v-for="group in groupedSessions"
          :key="group.key"
          class="history-group"
        >
          <div class="history-group-header" @click="toggleGroup(group.key)">
            <span class="group-title">{{ group.label }}</span>
            <span class="group-count">{{ group.sessions.length }}</span>
            <span class="group-arrow" :class="{ collapsed: collapsedGroups.has(group.key) }">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14">
                <polyline points="6 9 12 15 18 9"/>
              </svg>
            </span>
          </div>
          <div v-if="!collapsedGroups.has(group.key)" class="history-group-items">
            <div
              v-for="session in group.sessions"
              :key="session.session_id"
              class="history-item"
              :class="{ active: session.session_id === currentSessionId }"
              @click="handleSwitchSession(session.session_id)"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="chat-icon">
                <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>
              </svg>
              <span class="item-title">{{ session.title }}</span>
              <button
                class="btn-delete btn-compact"
                @click.stop="handleCompactSession(session.session_id)"
                title="压缩历史（生成结构化摘要，节省上下文）"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14">
                  <polyline points="4 14 10 14 10 20"/>
                  <polyline points="20 10 14 10 14 4"/>
                  <line x1="14" y1="10" x2="21" y2="3"/>
                  <line x1="3" y1="21" x2="10" y2="14"/>
                </svg>
              </button>
              <button
                class="btn-delete btn-note"
                @click.stop="openNoteModal(session.session_id)"
                title="会话笔记（查看/编辑结构化摘要，编辑后自动压缩不再覆盖）"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14">
                  <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/>
                  <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>
                </svg>
              </button>
              <button
                class="btn-delete"
                @click.stop="handleDeleteSession(session.session_id)"
                title="删除对话"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14">
                  <polyline points="3 6 5 6 21 6"/>
                  <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>
                </svg>
              </button>
            </div>
          </div>
        </div>
      </div>

      <div class="empty-history" v-else>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" class="empty-icon">
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>
        </svg>
        <p>暂无对话记录</p>
        <p class="empty-hint">开始新对话吧</p>
      </div>
    </div>

    <!-- 底部：用户信息 + 登出 -->
    <div class="sidebar-footer">
      <div class="user-info" v-if="auth.isAuthenticated">
        <div class="user-avatar">{{ auth.username.charAt(0).toUpperCase() }}</div>
        <div class="user-meta user-meta-clickable" @click="toggleUserMenu" title="个人中心">
          <span class="user-name">{{ auth.username }}</span>
          <span class="user-role">{{ auth.isAdmin ? '管理员' : (auth.isOps ? '运维' : '普通用户') }}</span>
        </div>
        <button class="btn-logout" @click="handleLogout" title="退出登录">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="16" height="16">
            <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/>
            <polyline points="16 17 21 12 16 7"/>
            <line x1="21" y1="12" x2="9" y2="12"/>
          </svg>
        </button>
      </div>

      <!-- 游客模式提示 -->
      <div class="guest-banner" v-if="auth.isGuest">
        <div class="guest-banner-icon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" width="20" height="20">
            <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/>
            <circle cx="12" cy="7" r="4"/>
          </svg>
        </div>
        <div class="guest-banner-text">
          <span class="guest-banner-title">游客模式</span>
          <span class="guest-banner-hint">登录解锁更多功能</span>
        </div>
        <button class="btn-guest-login" @click="handleGuestLogin">登录</button>
      </div>

      <!-- 用户悬浮菜单 -->
      <div v-if="showUserMenu" class="user-menu">
        <button class="user-menu-item" @click="openProfileModal">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="15" height="15">
            <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/>
            <circle cx="12" cy="7" r="4"/>
          </svg>
          修改个人信息
        </button>
        <button class="user-menu-item" @click="openUsageModal">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="15" height="15">
            <line x1="18" y1="20" x2="18" y2="10"/>
            <line x1="12" y1="20" x2="12" y2="4"/>
            <line x1="6" y1="20" x2="6" y2="14"/>
          </svg>
          查看使用情况
        </button>
        <button class="user-menu-item" @click="openMemoryModal">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="15" height="15">
            <path d="M12 2a7 7 0 0 0-7 7c0 2.4 1.2 4.5 3 5.7V17a2 2 0 0 0 2 2h4a2 2 0 0 0 2-2v-2.3c1.8-1.2 3-3.3 3-5.7a7 7 0 0 0-7-7z"/>
            <line x1="10" y1="22" x2="14" y2="22"/>
          </svg>
          我的记忆
        </button>
        <button class="user-menu-item" @click="openInstructionModal">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="15" height="15">
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
            <polyline points="14 2 14 8 20 8"/>
            <line x1="8" y1="13" x2="16" y2="13"/>
            <line x1="8" y1="17" x2="13" y2="17"/>
          </svg>
          我的指令
        </button>
        <button class="user-menu-item" @click="openCacheModal">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="15" height="15">
            <path d="M13 2L3 14h7l-1 8 10-12h-7l1-8z"/>
          </svg>
          语义缓存
          <span v-if="cacheStats.count" class="user-menu-badge">{{ cacheStats.count }}</span>
        </button>
      </div>
    </div>

    <!-- 修改个人信息弹窗 -->
    <div v-if="showProfileModal" class="modal-overlay" @click.self="showProfileModal = false">
      <div class="modal-box">
        <h3 class="modal-title">修改个人信息</h3>
        <div class="form-field">
          <label class="form-label">用户名</label>
          <input class="form-input" v-model.trim="profileForm.username" placeholder="至少 2 个字符" />
        </div>
        <div class="form-field">
          <label class="form-label">联系方式</label>
          <input class="form-input" v-model.trim="profileForm.contact" placeholder="手机号 / 邮箱" />
        </div>
        <div class="form-divider">修改密码（选填）</div>
        <div class="form-field">
          <label class="form-label">原密码</label>
          <input class="form-input" type="password" v-model="profileForm.oldPassword" placeholder="修改密码时必填" />
        </div>
        <div class="form-field">
          <label class="form-label">新密码</label>
          <input class="form-input" type="password" v-model="profileForm.newPassword" placeholder="至少 6 位" />
        </div>
        <div class="form-field">
          <label class="form-label">确认新密码</label>
          <input class="form-input" type="password" v-model="profileForm.confirmPassword" placeholder="再次输入新密码" />
        </div>
        <p v-if="profileError" class="modal-error">{{ profileError }}</p>
        <div class="modal-actions">
          <button class="modal-btn modal-btn-cancel" @click="showProfileModal = false">取消</button>
          <button class="modal-btn modal-btn-confirm" :disabled="profileSaving" @click="saveProfile">
            {{ profileSaving ? '保存中...' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 我的记忆弹窗 -->
    <div v-if="showMemoryModal" class="modal-overlay" @click.self="showMemoryModal = false">
      <div class="modal-box memory-box">
        <h3 class="modal-title">我的记忆</h3>
        <div class="memory-tabs">
          <button class="memory-tab" :class="{ active: memoryTab === 'user' }" @click="switchMemoryTab('user')">用户记忆</button>
          <button class="memory-tab" :class="{ active: memoryTab === 'agent' }" @click="switchMemoryTab('agent')">助手记忆</button>
          <button class="memory-tab" :class="{ active: memoryTab === 'layers' }" @click="switchMemoryTab('layers')">记忆文件</button>
        </div>
        <template v-if="memoryTab === 'user'">
          <p class="memory-desc">
            记忆用于跨会话个性化回答（如饮食偏好、健康目标）。密码、证件号等敏感信息不会被记录，你可随时编辑或删除。
          </p>
          <div v-if="recallStats && recallStats.enabled" class="memory-recall-stats">
            <div class="mrs-row">
              <span>近 {{ recallStats.days }} 天对话 {{ recallStats.total_turns }} 轮</span>
              <span>记忆召回率 {{ pct(recallStats.memory.recall_rate) }}</span>
              <span>技能应用率 {{ pct(recallStats.skill.apply_rate) }}</span>
            </div>
            <div class="mrs-row mrs-effect">
              <span>记忆：召回时点赞 {{ rate(recallStats.memory.like_rate_with) }} / 未召回 {{ rate(recallStats.memory.like_rate_without) }}</span>
              <span>技能：应用时点赞 {{ rate(recallStats.skill.like_rate_with) }} / 未应用 {{ rate(recallStats.skill.like_rate_without) }}</span>
            </div>
          </div>
          <!-- 自动抽取运行状态：让「暂无记忆」可解释（未运行 / 跑了判空 / 模型失败 / 正常产出） -->
          <div v-if="extractStatus && extractStatus.enabled" class="memory-extract-status" :class="'ex-' + extractTone">
            <div class="mes-row">
              <span class="mes-dot"></span>
              <span>自动抽取近 {{ extractStatus.days }} 天运行 {{ extractStatus.runs }} 次 · 写入 {{ extractStatus.writes }} 条</span>
              <button class="mes-refresh" :disabled="extractLoading" @click="loadExtractStatus">
                {{ extractLoading ? '刷新中' : '刷新' }}
              </button>
            </div>
            <div v-if="extractStatus.last_detail" class="mes-detail">
              最近：{{ extractStatus.last_detail }}
              <span v-if="extractStatus.last_run_at"> · {{ shortTime(extractStatus.last_run_at) }}</span>
            </div>
            <div class="mes-hint">{{ extractHint }}</div>
          </div>
        </template>
        <template v-else-if="memoryTab === 'agent'">
          <p class="memory-desc">
            助手记忆按助手分域隔离（如知识助手常分析的文档主题、分析风格偏好），不与用户个人记忆混用。敏感信息同样不会被记录。
          </p>
          <div class="memory-agent-select">
            <label class="form-label">助手域</label>
            <select class="form-input" v-model="agentKey" @change="loadMemories">
              <option v-for="a in agentOptions" :key="a.value" :value="a.value">{{ a.label }}</option>
            </select>
          </div>
        </template>
        <template v-else>
          <p class="memory-desc">
            记忆以 Markdown 文件持久记录（参考 Claude Code 设计）：静态记忆为全局规矩（User 输出约定 / Project 系统规则 / Local 检索约束），静态加载每轮全量注入；动态加载含 MEMORY.md 索引全量注入 + findRelevantMemories 按需检索。动态记忆分会话短期（transcript.jsonl 黑匣子 / summary 摘要 / task_state 进度内存对象）与跨会话长期（user/feedback/project/reference 四类型 + MEMORY.md 索引）。Session Memory/extractMemories/AutoDream 统一走网关 memory_agent 业务路由。个人指令与 KB 叠加层按权限编辑；数据库仅作查询镜像。
          </p>
          <div class="memory-agent-select">
            <label class="form-label">项目（知识库）</label>
            <select class="form-input" v-model="layerKbId" @change="loadMemoryLayers">
              <option value="">未选择（Project / Local 层不加载）</option>
              <option v-for="kb in layerKbOptions" :key="kb.id" :value="kb.id">{{ kb.name }}</option>
            </select>
          </div>
          <div v-if="layersLoading" class="usage-loading">加载中...</div>
          <p v-else-if="layersError" class="modal-error">{{ layersError }}</p>
          <template v-else-if="layersData">
            <div class="layer-chips">
              <span v-for="l in layersData.layers" :key="l.layer" class="layer-chip" :class="{ on: l.exists }"
                    :title="l.path ? '文件：memory/' + l.path : '尚未落盘'">
                {{ l.label }} · {{ l.chars }} 字
              </span>
            </div>
            <div class="layer-editor">
              <div class="layer-editor-head">
                <select class="form-input memory-type-select" v-model="layerEditKey" @change="onLayerEditKeyChange">
                  <option v-for="k in layerEditOptions" :key="k.value" :value="k.value">{{ k.label }}</option>
                </select>
                <span class="memory-meta">{{ layerWritable(layerEditKey) ? '可编辑' : '只读（无该层编辑权限）' }}</span>
              </div>
              <textarea
                class="form-input instruction-input"
                v-model="layerEditContent"
                rows="6"
                :disabled="!layerWritable(layerEditKey)"
                :maxlength="layerMaxChars(layerEditKey)"
                placeholder="该层暂无内容。静态层仅管理员可编辑；个人叠加层按权限直接编辑 Markdown 正文；长期记忆请在「用户记忆」页签经记忆增删改演进。"
              ></textarea>
              <div class="instruction-count">{{ layerEditContent.length }} / {{ layerMaxChars(layerEditKey) }}</div>
              <p v-if="layerSaveError" class="modal-error">{{ layerSaveError }}</p>
              <p v-if="layerSaved" class="modal-success">已保存，Markdown 文件与查询镜像同步更新。</p>
              <div v-if="layerWritable(layerEditKey)" class="memory-edit-actions">
                <button class="modal-btn modal-btn-confirm" :disabled="layerSaving" @click="saveMemoryLayer">
                  {{ layerSaving ? '保存中...' : '保存该层' }}
                </button>
              </div>
            </div>
            <div class="layer-auto">
              <p class="memory-desc">长期记忆文件视图：每条记忆一个独立 .md（memories/）+ MEMORY.md 索引（格式 `- [memories/文件](memories/文件) — 描述`），随记忆增删改自动重建；AutoDream 定期整理。</p>
              <pre v-if="layersData.auto.index" class="layer-md">{{ layersData.auto.index }}</pre>
              <ul v-if="layersData.auto.files.length" class="memory-list">
                <li v-for="f in layersData.auto.files" :key="f.name" class="memory-item">
                  <span class="memory-type" :class="'mt-' + (f.meta.memory_type || 'user')">{{ memoryTypeLabel(f.meta.memory_type) }}</span>
                  <span class="memory-content" :title="f.content">{{ f.name }} — {{ f.content }}</span>
                  <span class="memory-meta">{{ f.chars }} 字</span>
                </li>
              </ul>
              <p v-else class="memory-empty">暂无长期记忆文件。对话中出现的偏好与事实会自动抽取落盘。</p>
            </div>
            <div class="layer-auto">
              <p class="memory-desc">短期记忆文件视图（按会话隔离）：transcript.jsonl 只读黑匣子（JSONL 追加式流水账）/ summary.md Session Memory 摘要 / task_state 任务进度（会话进行中为内存对象，会话结束落盘 task_state.md）。选择本人会话查看。</p>
              <div class="memory-agent-select">
                <label class="form-label">会话</label>
                <select class="form-input" v-model="sessionFilesId" @change="loadSessionFiles">
                  <option value="">未选择</option>
                  <option v-for="s in sessions" :key="s.session_id" :value="s.session_id">{{ s.title || s.session_id }}</option>
                </select>
              </div>
              <div v-if="sessionFilesLoading" class="usage-loading">加载中...</div>
              <p v-else-if="sessionFilesError" class="modal-error">{{ sessionFilesError }}</p>
              <template v-else-if="sessionFilesData && sessionFilesId">
                <div class="layer-chips">
                  <span v-for="m in sessionFilesData.overview?.modules || []" :key="m.file" class="layer-chip" :class="{ on: m.exists }"
                        :title="sessionFilesData.overview?.dir ? '目录：memory/' + sessionFilesData.overview.dir : ''">
                    {{ m.label }} · {{ m.chars }} 字{{ m.in_memory ? ' · 内存中' : '' }}
                  </span>
                </div>
                <div v-for="m in sessionFilesData.overview?.modules || []" :key="'sf-' + m.file" class="session-file-block">
                  <p class="memory-meta">{{ m.file }}</p>
                  <pre v-if="sessionFilesData.contents?.[m.file]" class="layer-md">{{ sessionFilesData.contents[m.file] }}</pre>
                  <p v-else class="memory-empty">尚未落盘（对话持久化或触发摘要/进度更新后生成）。</p>
                </div>
              </template>
            </div>
          </template>
        </template>
        <template v-if="memoryTab !== 'layers'">
        <div class="memory-add">
          <input
            class="form-input"
            v-model.trim="memoryNewContent"
            :placeholder="memoryTab === 'user' ? '主动记一条，如：记住我对海鲜过敏' : '主动记一条助手偏好，如：分析文档时先给结论再给依据'"
            @keyup.enter="submitMemoryAdd"
          />
          <button class="modal-btn modal-btn-confirm" :disabled="memorySaving" @click="submitMemoryAdd">记住</button>
        </div>
        <p v-if="memoryError" class="modal-error">{{ memoryError }}</p>
        <div v-if="memoryLoading" class="usage-loading">加载中...</div>
        <div v-else-if="!currentMemories.length" class="memory-empty">{{ memoryEmptyText }}</div>
        <ul v-else class="memory-list">
          <li v-for="m in currentMemories" :key="m.id" class="memory-item">
            <template v-if="memoryEditingId === m.id">
              <textarea class="form-input memory-edit-input" v-model.trim="memoryEditContent" rows="2"></textarea>
              <div class="memory-edit-actions">
                <select class="form-input memory-type-select" v-model="memoryEditType">
                  <option v-for="t in memoryTypeOptions" :key="t.value" :value="t.value">{{ t.label }}</option>
                </select>
                <button class="modal-btn modal-btn-cancel" @click="memoryEditingId = ''">取消</button>
                <button class="modal-btn modal-btn-confirm" :disabled="memorySaving" @click="submitMemoryEdit(m)">保存</button>
              </div>
            </template>
            <template v-else>
              <span class="memory-type" :class="'mt-' + (m.memory_type || 'user')">{{ memoryTypeLabel(m.memory_type) }}</span>
              <span class="memory-content" :title="m.content">{{ m.content }}</span>
              <span class="memory-meta">{{ Math.round((m.importance ?? 0.5) * 100) }}%</span>
              <span class="memory-meta" title="置信度（反复确认递增，上限 5）">置信 {{ Math.round(m.confidence ?? 1) }}</span>
              <span class="memory-meta" title="最近使用">{{ memoryUsedText(m) }}</span>
              <span class="memory-item-actions">
                <button class="btn-delete" title="编辑" @click="startMemoryEdit(m)">编辑</button>
                <button class="btn-delete" title="删除" @click="submitMemoryDelete(m)">删除</button>
              </span>
            </template>
          </li>
        </ul>
        </template>
        <div class="modal-actions">
          <button class="modal-btn modal-btn-cancel" @click="showMemoryModal = false">关闭</button>
        </div>
      </div>
    </div>

    <!-- 我的指令弹窗（个人叠加层 User，类比 CLAUDE.md User 层） -->
    <div v-if="showInstructionModal" class="modal-overlay" @click.self="showInstructionModal = false">
      <div class="modal-box">
        <h3 class="modal-title">我的指令</h3>
        <p class="memory-desc">
          预写你的个人规则（如回答风格、固定偏好），助手每次回答都会遵循，优先级高于系统默认约定。密码、证件号等敏感信息不会被保存。
        </p>
        <div class="form-field">
          <textarea
            class="form-input instruction-input"
            v-model="instructionContent"
            rows="6"
            :maxlength="instructionMaxChars"
            placeholder="例如：回答先给结论再给依据；涉及用药请提醒我咨询医生；语气简洁专业。"
          ></textarea>
          <div class="instruction-count">{{ instructionContent.length }} / {{ instructionMaxChars }}</div>
        </div>
        <p v-if="instructionError" class="modal-error">{{ instructionError }}</p>
        <p v-if="instructionSaved" class="modal-success">已保存，将在后续对话中生效。</p>
        <div class="modal-actions">
          <button class="modal-btn modal-btn-cancel" @click="showInstructionModal = false">取消</button>
          <button class="modal-btn modal-btn-confirm" :disabled="instructionSaving" @click="saveInstruction">
            {{ instructionSaving ? '保存中...' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 会话笔记弹窗（短期记忆 Session Memory 显性化：查看/编辑结构化摘要） -->
    <div v-if="showNoteModal" class="modal-overlay" @click.self="showNoteModal = false">
      <div class="modal-box">
        <h3 class="modal-title">会话笔记</h3>
        <p class="memory-desc">
          系统把较早对话压缩为结构化摘要（意图/结论/约束/未决/下一步 + 用户消息枚举/知识来源/当前工作/错误与纠正），持久于短期记忆 summary.md，重新打开会话时据此续接上下文。你可编辑保存；编辑后自动压缩不再覆盖你的笔记。
        </p>
        <p v-if="noteEditedByUser" class="modal-success">用户已编辑，自动压缩不再覆盖。</p>
        <div class="form-field">
          <textarea
            class="form-input instruction-input"
            v-model="noteContent"
            rows="8"
            :maxlength="noteMaxChars"
            placeholder="暂无摘要。会话较短时系统尚未压缩；你可在此手动填写笔记，保存后自动压缩将不再覆盖。"
          ></textarea>
          <div class="instruction-count">{{ noteContent.length }} / {{ noteMaxChars }}</div>
        </div>
        <p v-if="noteError" class="modal-error">{{ noteError }}</p>
        <p v-if="noteSaved" class="modal-success">已保存。</p>
        <div class="modal-actions">
          <button class="modal-btn modal-btn-cancel" @click="showNoteModal = false">取消</button>
          <button class="modal-btn modal-btn-confirm" :disabled="noteSaving" @click="saveNote">
            {{ noteSaving ? '保存中...' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 语义缓存弹窗（自对话主页面收拢至此） -->
    <div v-if="showCacheModal" class="modal-overlay" @click.self="showCacheModal = false">
      <div class="modal-box cache-box">
        <div class="cache-head">
          <div class="cache-head-text">
            <h3 class="modal-title">语义缓存（网关层）</h3>
            <p class="cache-desc">仅个人域复用静态答案，硬期限最多 24 小时，命中不续期。知识检索照常执行，网关完成鉴权、选路与配额检查后，核对完整上下文、来源及模型身份。非原问精确命中均需等价验证，高相似度不免检；多轮仅允许完整请求精确复用。知识、权限、配置或索引变化会使旧缓存失效。联网、动态问题、工具任务、任务续跑和强制刷新不复用最终答案。开关统一在系统设置。</p>
          </div>
          <div class="sc-global-status">
            <span class="sc-status-chip" :class="cacheStats.enabled ? 'on' : 'off'">{{ cacheStats.enabled ? '全局开启' : '已关闭' }}</span>
            <button v-if="auth.isAdmin" class="sc-mini-btn" @click="goToCacheSettings">去系统设置</button>
          </div>
        </div>
        <div class="sc-stats">
          <span class="sc-stat">相似度阈值 <b>{{ cacheStats.threshold }}</b></span>
          <span class="sc-stat">个人条目 <b>{{ cacheStats.count }}</b></span>
          <span class="sc-stat">公共共享 <b>未开放</b></span>
          <span class="sc-stat">本人累计命中 <b>{{ cacheStats.total_hits }}</b></span>
          <span class="sc-spacer"></span>
          <button class="sc-mini-btn" :disabled="cacheLoading" @click="loadCache()">刷新</button>
          <button class="sc-mini-btn danger" :disabled="cacheLoading || !cacheStats.count" @click="onClearCache">清空个人</button>
        </div>
        <div class="sc-scope-tabs">
          <button v-for="t in [{k:'all',l:'全部个人条目'}]" :key="t.k"
                  class="sc-scope-tab" :class="{ active: cacheScopeFilter === t.k }"
                  :disabled="cacheLoading" @click="onScopeFilter(t.k)">{{ t.l }}</button>
        </div>
        <div v-if="cacheMessage" class="sc-message" :class="cacheMessageType">{{ cacheMessage }}</div>
        <div class="sc-list">
          <div v-if="cacheLoading" class="sc-empty">加载中…</div>
          <div v-else-if="!cacheEntries.length" class="sc-empty">暂无符合条件的缓存。只有静态性、上下文、证据及模型合同校验通过才会保存；未配置签名密钥时安全旁路。</div>
          <div v-for="e in cacheEntries" :key="e.id" class="sc-item">
            <div class="sc-item-main">
              <div class="sc-q">
                <span class="sc-tag" :class="e.scope === 'public' ? 'tag-public' : 'tag-personal'"
                      :title="e.scope === 'public' ? '公共域：所有用户相似问题均可命中复用' : '个人域：仅本人可见'">{{ e.scope === 'public' ? '公共' : '个人' }}</span>
                <span v-if="e.is_realtime" class="sc-tag tag-rt" title="实时类：短 TTL，过期即失效避免陈旧数据">实时</span>
                {{ e.question }}
              </div>
              <div class="sc-a">{{ e.answer }}</div>
              <div class="sc-meta">
                <span class="sc-ttl">{{ e.cache_kind === 'knowledge_semantic' ? '知识证据校验' : '完整请求精确复用' }}</span>
                <span>生成于 {{ fmtExpiry(e.created_at) }}</span>
                <span v-if="e.evidence_hash" :title="e.evidence_hash">证据 {{ e.evidence_hash.slice(0, 10) }}</span>
                <span class="sc-exp" :title="'过期时间'">{{ e.invalid_reason === 'legacy_policy' ? '旧政策已停用' : e.expired ? '已过期' : e.invalid_reason ? '依赖已失效' : '至 ' + fmtExpiry(e.expires_at) }}</span>
              </div>
            </div>
            <div class="sc-item-side">
              <span class="sc-hits" :title="'该缓存已被命中次数'">命中 {{ e.hit_count || 0 }}</span>
              <button class="sc-del" :disabled="e.scope === 'public'"
                      :title="e.scope === 'public' ? '公共域条目不允许个人删除' : '删除该缓存条目'" @click="onDeleteEntry(e)">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="13" height="13">
                  <polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/>
                </svg>
              </button>
            </div>
          </div>
        </div>
        <div class="modal-actions">
          <button class="modal-btn modal-btn-cancel" @click="showCacheModal = false">关闭</button>
        </div>
      </div>
    </div>

    <!-- 使用看板弹窗 -->
    <div v-if="showUsageModal" class="modal-overlay" @click.self="showUsageModal = false">
      <div class="modal-box usage-box">
        <div class="usage-header">
          <h3 class="modal-title">使用看板</h3>
          <div class="usage-days">
            <button
              v-for="d in [7, 30, 90]"
              :key="d"
              class="usage-day-btn"
              :class="{ active: usageDays === d }"
              @click="loadUsage(d)"
            >近{{ d }}天</button>
          </div>
        </div>

        <div v-if="usageLoading" class="usage-loading">加载中...</div>
        <p v-else-if="usageError" class="modal-error">{{ usageError }}</p>
        <template v-else-if="usageData">
          <div class="usage-scroll">
            <!-- 总量卡片 -->
            <div class="usage-cards">
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.total_query_count }}</span>
                <span class="usage-card-label">提问次数</span>
              </div>
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.total_knowledge_count }}</span>
                <span class="usage-card-label">知识库检索</span>
              </div>
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.total_web_search_count }}</span>
                <span class="usage-card-label">联网搜索</span>
              </div>
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.total_upload_count }}</span>
                <span class="usage-card-label">知识库上传</span>
              </div>
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.total_tokens }}</span>
                <span class="usage-card-label">Token 消耗</span>
              </div>
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.active_days }}</span>
                <span class="usage-card-label">活跃天数</span>
              </div>
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.session_count }}</span>
                <span class="usage-card-label">对话会话</span>
              </div>
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.bookmark_count }}</span>
                <span class="usage-card-label">知识收藏</span>
              </div>
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.kb_count }}</span>
                <span class="usage-card-label">个人知识库</span>
              </div>
              <div class="usage-card">
                <span class="usage-card-num">{{ usageData.like_count }} / {{ usageData.dislike_count }}</span>
                <span class="usage-card-label">点赞 / 点踩</span>
              </div>
            </div>

            <!-- 每日提问频率趋势 -->
            <div class="usage-section-title">每日提问频率（近{{ usageDays }}天）</div>
            <div class="usage-chart" v-if="usageData.daily.length">
              <div
                v-for="(row, idx) in usageData.daily"
                :key="row.day"
                class="chart-col"
                :title="chartTooltip(row)"
              >
                <div class="chart-bar" :style="{ height: barHeight(row.query_count) + '%' }"></div>
                <span v-if="showChartLabel(idx)" class="chart-label">{{ formatChartDay(row.day) }}</span>
              </div>
            </div>
            <div v-else class="chart-empty">暂无使用记录</div>

            <!-- 每日明细 -->
            <div class="usage-section-title" v-if="usageData.daily.length">每日明细</div>
            <table class="usage-table" v-if="usageData.daily.length">
              <thead>
                <tr>
                  <th>日期</th>
                  <th>提问</th>
                  <th>知识库检索</th>
                  <th>联网搜索</th>
                  <th>上传</th>
                  <th>Token</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in reversedDaily" :key="row.day">
                  <td>{{ formatChartDay(row.day) }}</td>
                  <td>{{ row.query_count }}</td>
                  <td>{{ row.knowledge_count }}</td>
                  <td>{{ row.web_search_count }}</td>
                  <td>{{ row.upload_count }}</td>
                  <td>{{ row.tokens }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </div>
    </div>

    <!-- 退出登录确认弹窗 -->
    <div v-if="showLogoutConfirm" class="logout-confirm-overlay" @click.self="showLogoutConfirm = false">
      <div class="logout-confirm-box">
        <h3 class="logout-confirm-title">退出登录</h3>
        <p class="logout-confirm-desc">确定要退出当前账号吗？</p>
        <div class="logout-confirm-actions">
          <button class="logout-btn logout-btn-cancel" @click="showLogoutConfirm = false">取消</button>
          <button class="logout-btn logout-btn-confirm" @click="confirmLogout">确认退出</button>
        </div>
      </div>
    </div>
  </aside>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useChatStore } from '@/stores/chat'
import { useAuthStore } from '@/stores/auth'
import { preloadPath } from '@/utils/routePreload'
import { healthCheck, updateProfile, getMyUsageStats, compactSession, listMyMemories, createMyMemory, updateMyMemory, deleteMyMemory, getModuleRecall, getMemoryExtractStatus, getSemanticCache, clearSemanticCache, deleteSemanticCacheEntry, getMyInstructions, saveMyInstructions, listMyAgentMemories, createMyAgentMemory, updateMyAgentMemory, deleteMyAgentMemory, getSessionNote, updateSessionNote, getMyMemoryLayers, updateMyMemoryLayer, updateStaticMemoryLayer, getMySessionMemoryFiles, listKnowledgeBases } from '@/api'

const props = defineProps({
  open: { type: Boolean, default: false },
})
const emit = defineEmits(['close'])

const router = useRouter()
const route = useRoute()
const store = useChatStore()
const auth = useAuthStore()
const isConnected = ref(false)

const sessions = computed(() => store.sessions)
const currentSessionId = computed(() => store.currentSessionId)
const collapsedGroups = ref(new Set())

// 按日期分组：今天 / 昨天 / 具体日期（在同一年内省略年份）
const groupedSessions = computed(() => {
  const groups = []
  const map = new Map()

  for (const session of sessions.value) {
    const d = new Date(session.updated_at || session.created_at)
    if (Number.isNaN(d.getTime())) continue
    const key = formatDateKey(d)
    if (!map.has(key)) {
      map.set(key, {
        key,
        label: formatGroupLabel(d),
        sessions: [],
        date: d,
      })
      groups.push(map.get(key))
    }
    map.get(key).sessions.push(session)
  }

  // 日期降序
  groups.sort((a, b) => b.date - a.date)
  return groups
})

// 监听会话变化，默认折叠超过 10 天的日期组
watch(
  sessions,
  (list) => {
    const now = new Date()
    now.setHours(0, 0, 0, 0)
    const next = new Set(collapsedGroups.value)
    for (const session of list) {
      const d = new Date(session.updated_at || session.created_at)
      if (Number.isNaN(d.getTime())) continue
      const dayStart = new Date(d)
      dayStart.setHours(0, 0, 0, 0)
      const diffDays = Math.floor((now - dayStart) / (1000 * 60 * 60 * 24))
      const key = formatDateKey(d)
      if (diffDays > 10) {
        next.add(key)
      }
    }
    collapsedGroups.value = next
  },
  { immediate: true }
)

function formatDateKey(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function formatGroupLabel(d) {
  const now = new Date()
  now.setHours(0, 0, 0, 0)
  const dayStart = new Date(d)
  dayStart.setHours(0, 0, 0, 0)
  const diff = Math.floor((now - dayStart) / (1000 * 60 * 60 * 24))
  if (diff === 0) return '今天'
  if (diff === 1) return '昨天'
  if (diff < 7) return `前 ${diff} 天`
  if (d.getFullYear() === now.getFullYear()) {
    return `${String(d.getMonth() + 1).padStart(2, '0')}月${String(d.getDate()).padStart(2, '0')}日`
  }
  return `${d.getFullYear()}年${String(d.getMonth() + 1).padStart(2, '0')}月${String(d.getDate()).padStart(2, '0')}日`
}

function toggleGroup(key) {
  const next = new Set(collapsedGroups.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  collapsedGroups.value = next
}

const isKnowledgeHub = computed(() => route.path.startsWith('/kb'))
// 系统管理控制台（/admin/*）入口高亮
const isAdminConsole = computed(() => route.path.startsWith('/admin'))

onMounted(async () => {
  // 仅已登录用户加载会话列表（游客/未登录不发起请求，避免 401 触发跳转）
  if (auth.isAuthenticated) {
    await store.loadSessions()
  }
  try {
    await healthCheck()
    isConnected.value = true
  } catch {
    isConnected.value = false
  }
})

async function handleNewChat() {
  emit('close')
  await store.newSession()
  router.push('/chat')
}

function handleNavClick() {
  emit('close')
}

function handleSwitchSession(sessionId) {
  emit('close')
  store.switchToSession(sessionId)
  router.push(`/chat/${sessionId}`)
}

async function handleDeleteSession(sessionId) {
  emit('close')
  await store.removeSession(sessionId)
  if (store.currentSessionId) {
    router.push(`/chat/${store.currentSessionId}`)
  } else {
    router.push('/chat')
  }
}

// 手动压缩会话历史（/compact 等价物）：可填压缩侧重点，成功后提示统计
async function handleCompactSession(sessionId) {
  const focus = window.prompt('压缩该会话的较早历史为结构化摘要（可选填侧重点，留空使用默认策略）：', '')
  if (focus === null) return
  try {
    const res = await compactSession(sessionId, focus.trim())
    const d = res?.data || res
    window.alert(`压缩完成：覆盖 ${d.covered_messages} 条历史消息，${d.before_chars} 字 → ${d.after_chars} 字。原始消息仍完整保留在会话记录中。`)
  } catch (e) {
    window.alert(e?.response?.data?.detail || e?.message || '压缩失败，请稍后重试')
  }
}

const showLogoutConfirm = ref(false)

function handleLogout() {
  emit('close')
  showLogoutConfirm.value = true
}

async function confirmLogout() {
  showLogoutConfirm.value = false
  await auth.logout()
  router.push('/login')
}

function handleGuestLogin() {
  emit('close')
  router.push('/login')
}

// ============================================
// 用户悬浮菜单
// ============================================
const showUserMenu = ref(false)

function toggleUserMenu() {
  showUserMenu.value = !showUserMenu.value
}

function onGlobalClick(e) {
  // 点击菜单外部时关闭
  if (showUserMenu.value && !e.target.closest('.user-menu') && !e.target.closest('.user-meta-clickable')) {
    showUserMenu.value = false
  }
}

onMounted(() => {
  document.addEventListener('click', onGlobalClick)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onGlobalClick)
})

// ============================================
// 我的记忆（/memory 等价物：浏览/编辑/删除/主动写入）
// ============================================
const showMemoryModal = ref(false)
const memories = ref([])
const memoryLoading = ref(false)
const memorySaving = ref(false)
const memoryError = ref('')
const recallStats = ref(null)
const memoryNewContent = ref('')
const memoryEditingId = ref('')
const memoryEditContent = ref('')
const memoryEditType = ref('user')
// 记忆页签：user（用户长期记忆）/ agent（助手分域记忆）/ layers（记忆 Markdown 文件视图）
const memoryTab = ref('user')
const agentKey = ref('wiki_assistant')
const agentMemories = ref([])
const agentOptions = [
  { value: 'wiki_assistant', label: '知识助手' },
  { value: 'chat', label: '聊天助手' },
]
const currentMemories = computed(() => (memoryTab.value === 'agent' ? agentMemories.value : memories.value))

function switchMemoryTab(tab) {
  if (memoryTab.value === tab) return
  memoryTab.value = tab
  memoryEditingId.value = ''
  memoryNewContent.value = ''
  memoryError.value = ''
  if (tab === 'layers') {
    loadMemoryLayers()
    loadLayerKbOptions()
  } else {
    loadMemories()
  }
}
const memoryTypeOptions = [
  { value: 'user', label: '用户信息' },
  { value: 'feedback', label: '反馈纠正' },
  { value: 'project', label: '项目目标' },
  { value: 'reference', label: '参考索引' },
]

function memoryTypeLabel(t) {
  return memoryTypeOptions.find((o) => o.value === (t || 'user'))?.label || '用户信息'
}

function memoryUsedText(m) {
  if (!m.last_used_at) return '未使用'
  const days = Math.floor((Date.now() - new Date(m.last_used_at).getTime()) / 86400000)
  if (!Number.isFinite(days)) return '未使用'
  if (days <= 0) return '今日用过'
  return `${days} 天前用过`
}

function pct(v) {
  return v == null ? '-' : `${Math.round(v * 100)}%`
}

function rate(v) {
  return v == null ? '暂无反馈' : `${Math.round(v * 100)}%`
}

async function loadModuleRecall() {
  try {
    const res = await getModuleRecall(30)
    recallStats.value = res?.data || null
  } catch (e) {
    recallStats.value = null
  }
}

// 自动抽取运行状态（近 7 天）：区分「未运行 / 跑了无产出 / 模型失败 / 正常产出」，
// 避免用户看到「暂无记忆 + 召回率 0%」时无法判断链路是否在工作。
const extractStatus = ref(null)
const extractLoading = ref(false)

const _EXTRACT_REASON_LABELS = {
  produced: '模型正常产出',
  empty: '模型判定本轮无长期价值内容',
  llm_error: '抽取模型调用失败',
  llm_unavailable: '抽取模型角色未绑定可用上游',
  parse_error: '模型输出无法解析',
  manual_mutex: '刚手动写入，本轮自动抽取按主副互斥跳过',
  filtered: '候选被查重/敏感词门禁拦下',
}

function extractReasonLabel(r) {
  return _EXTRACT_REASON_LABELS[r] || r || '无产出'
}

function shortTime(iso) {
  return String(iso || '').slice(5, 16).replace('T', ' ')
}

const extractTone = computed(() => {
  const s = extractStatus.value
  if (!s || !s.enabled) return 'idle'
  if (['llm_error', 'llm_unavailable', 'parse_error'].includes(s.last_reason)) return 'bad'
  if (!s.runs) return 'idle'
  return s.writes > 0 ? 'ok' : 'warn'
})

const extractHint = computed(() => {
  const s = extractStatus.value
  if (!s || !s.enabled) return ''
  if (!s.runs) return '尚未运行过自动抽取：完成一轮对话后会在后台抽取；也可在上方输入「记住：…」立即写入。'
  switch (s.last_reason) {
    case 'llm_unavailable':
      return '记忆代理角色（memory_agent）未绑定可用上游，请在网关角色路由中绑定；显式「记住：…」不受影响。'
    case 'llm_error':
      return '最近一次抽取调用失败（网关/上游异常），可在可观测性查看网关日志；显式「记住：…」仍会落库。'
    case 'parse_error':
      return '最近一次模型输出无法解析为 JSON，已忽略；显式指令通道不受影响。'
    case 'manual_mutex':
      return '刚手动写入记忆，本轮自动抽取按主副互斥跳过（避免重复写），下一轮对话恢复。'
    case 'empty':
      return '抽取已运行但本轮无值得长期保存的内容（一次性查询不入库）。直接说「记住：我对海鲜过敏」必定记录。'
    default:
      return s.writes > 0
        ? '抽取正常产出，记忆已写入并在下方列出。'
        : '抽取有候选但被查重/敏感词门禁拦下或已达单轮上限，可在下方手动补充。'
  }
})

const memoryEmptyText = computed(() => {
  if (memoryTab.value === 'agent') {
    return '暂无助手记忆。可在上方主动写入，或在对应助手对话中沉淀分析偏好。'
  }
  const s = extractStatus.value
  if (!s || !s.enabled) return '暂无记忆。对话中出现的偏好与事实会自动记录，也可在上方主动写入。'
  if (!s.runs) {
    return '暂无记忆：自动抽取尚未运行过。完成一轮对话后会在后台抽取；也可在上方输入「记住：我对海鲜过敏」立即写入。'
  }
  if (s.writes > 0) {
    return '暂无记忆：近期写入的记忆可能已被删除或超上限遗忘（低重要度 + 长期未用优先清理），可在上方重新写入。'
  }
  return `暂无记忆：自动抽取已运行 ${s.runs} 次但未产出（${extractReasonLabel(s.last_reason)}）。一次性查询不会入库；直接说「记住：…」必定记录。`
})

async function loadExtractStatus() {
  extractLoading.value = true
  try {
    const res = await getMemoryExtractStatus(7)
    extractStatus.value = res?.data || null
  } catch (e) {
    extractStatus.value = null
  } finally {
    extractLoading.value = false
  }
}

async function loadMemories() {
  memoryLoading.value = true
  memoryError.value = ''
  try {
    if (memoryTab.value === 'agent') {
      const res = await listMyAgentMemories(agentKey.value)
      agentMemories.value = res?.data?.memories || []
    } else {
      const res = await listMyMemories()
      memories.value = res?.data?.memories || []
    }
  } catch (e) {
    memoryError.value = e?.response?.data?.detail || e?.message || '加载记忆失败'
  } finally {
    memoryLoading.value = false
  }
}

function openMemoryModal() {
  showUserMenu.value = false
  showMemoryModal.value = true
  memoryTab.value = 'user'
  memoryNewContent.value = ''
  memoryEditingId.value = ''
  loadMemories()
  loadModuleRecall()
  loadExtractStatus()
}

async function submitMemoryAdd() {
  if (!memoryNewContent.value || memorySaving.value) return
  memorySaving.value = true
  memoryError.value = ''
  try {
    if (memoryTab.value === 'agent') {
      await createMyAgentMemory(agentKey.value, memoryNewContent.value)
    } else {
      await createMyMemory(memoryNewContent.value)
    }
    memoryNewContent.value = ''
    await loadMemories()
    if (memoryTab.value === 'user') loadExtractStatus()
  } catch (e) {
    memoryError.value = e?.response?.data?.detail || e?.message || '写入记忆失败'
  } finally {
    memorySaving.value = false
  }
}

function startMemoryEdit(m) {
  memoryEditingId.value = m.id
  memoryEditContent.value = m.content
  memoryEditType.value = m.memory_type || 'fact'
  memoryError.value = ''
}

async function submitMemoryEdit(m) {
  if (!memoryEditContent.value || memorySaving.value) return
  memorySaving.value = true
  memoryError.value = ''
  try {
    if (memoryTab.value === 'agent') {
      await updateMyAgentMemory(agentKey.value, m.id, { content: memoryEditContent.value, memory_type: memoryEditType.value })
    } else {
      await updateMyMemory(m.id, { content: memoryEditContent.value, memory_type: memoryEditType.value })
    }
    memoryEditingId.value = ''
    await loadMemories()
  } catch (e) {
    memoryError.value = e?.response?.data?.detail || e?.message || '保存失败'
  } finally {
    memorySaving.value = false
  }
}

async function submitMemoryDelete(m) {
  if (!window.confirm('确定删除这条记忆？删除后不可恢复。')) return
  memorySaving.value = true
  memoryError.value = ''
  try {
    if (memoryTab.value === 'agent') {
      await deleteMyAgentMemory(agentKey.value, m.id)
    } else {
      await deleteMyMemory(m.id)
    }
    await loadMemories()
  } catch (e) {
    memoryError.value = e?.response?.data?.detail || e?.message || '删除失败'
  } finally {
    memorySaving.value = false
  }
}

// ============================================
// 记忆 Markdown 文件视图（静态三层全局规矩 + 个人叠加层 + 长期记忆文件）
// ============================================
const layersData = ref(null)
const layersLoading = ref(false)
const layersError = ref('')
const layerKbId = ref('')
const layerKbOptions = ref([])
const layerEditKey = ref('static_user')
const layerEditContent = ref('')
const layerSaving = ref(false)
const layerSaved = ref(false)
const layerSaveError = ref('')
const layerEditOptions = [
  { value: 'static_user', label: '静态·User（输出约定）' },
  { value: 'static_project', label: '静态·Project（系统规则）' },
  { value: 'static_local', label: '静态·Local（检索约束）' },
  { value: 'user', label: '个人指令 User' },
  { value: 'project', label: 'KB 共享 Project' },
  { value: 'local', label: '本人私有 Local' },
]

function isStaticLayer(key) {
  return String(key || '').startsWith('static_')
}

function layerWritable(key) {
  if (!layersData.value) return false
  if (isStaticLayer(key)) return !!layersData.value.static_writable
  return !!layersData.value.writable?.[key]
}

function layerMaxChars(key) {
  if (key === 'user') return 500
  return layersData.value?.max_write_chars || 4000
}

function layerContent(key) {
  if (!layersData.value) return ''
  if (isStaticLayer(key)) return layersData.value.static?.[key.slice(7)] || ''
  return layersData.value.contents?.[key] || ''
}

async function loadLayerKbOptions() {
  if (layerKbOptions.value.length) return
  try {
    const res = await listKnowledgeBases()
    layerKbOptions.value = res?.data?.bases || []
  } catch (e) {
    layerKbOptions.value = []
  }
}

async function loadMemoryLayers() {
  layersLoading.value = true
  layersError.value = ''
  layerSaved.value = false
  layerSaveError.value = ''
  try {
    const res = await getMyMemoryLayers(layerKbId.value)
    layersData.value = res?.data || null
    layerEditContent.value = layerContent(layerEditKey.value)
  } catch (e) {
    layersError.value = e?.response?.data?.detail || e?.message || '加载记忆文件失败'
    layersData.value = null
  } finally {
    layersLoading.value = false
  }
}

function onLayerEditKeyChange() {
  layerSaved.value = false
  layerSaveError.value = ''
  layerEditContent.value = layerContent(layerEditKey.value)
}

async function saveMemoryLayer() {
  if (layerSaving.value || !layerWritable(layerEditKey.value)) return
  layerSaving.value = true
  layerSaved.value = false
  layerSaveError.value = ''
  try {
    const key = layerEditKey.value
    const res = isStaticLayer(key)
      ? await updateStaticMemoryLayer(key.slice(7), layerEditContent.value)
      : await updateMyMemoryLayer(key, layerEditContent.value, layerKbId.value)
    layerEditContent.value = res?.data?.content ?? layerEditContent.value
    layerSaved.value = true
    // 保存后刷新层概览（字符量/落盘状态/镜像同步结果）
    const overview = await getMyMemoryLayers(layerKbId.value)
    layersData.value = overview?.data || layersData.value
  } catch (e) {
    layerSaveError.value = e?.response?.data?.detail || e?.message || '保存记忆层失败'
  } finally {
    layerSaving.value = false
  }
}

// 短期记忆文件视图（本人会话限定：transcript/summary/task_state 概览与正文）
const sessionFilesId = ref('')
const sessionFilesData = ref(null)
const sessionFilesLoading = ref(false)
const sessionFilesError = ref('')

async function loadSessionFiles() {
  sessionFilesError.value = ''
  sessionFilesData.value = null
  if (!sessionFilesId.value) return
  sessionFilesLoading.value = true
  try {
    const res = await getMySessionMemoryFiles(sessionFilesId.value)
    sessionFilesData.value = res?.data || null
  } catch (e) {
    sessionFilesError.value = e?.response?.data?.detail || e?.message || '加载短期记忆文件失败'
  } finally {
    sessionFilesLoading.value = false
  }
}

// ============================================
// 我的指令（个人叠加层 User，类比 CLAUDE.md User 层：预写静态规则，优先级高于系统默认）
// ============================================
const showInstructionModal = ref(false)
const instructionContent = ref('')
const instructionMaxChars = ref(500)
const instructionSaving = ref(false)
const instructionError = ref('')
const instructionSaved = ref(false)

async function openInstructionModal() {
  showUserMenu.value = false
  showInstructionModal.value = true
  instructionError.value = ''
  instructionSaved.value = false
  try {
    const res = await getMyInstructions()
    instructionContent.value = res?.data?.content || ''
    instructionMaxChars.value = res?.data?.max_chars || 500
  } catch (e) {
    instructionError.value = e?.response?.data?.detail || e?.message || '加载指令失败'
  }
}

async function saveInstruction() {
  if (instructionSaving.value) return
  instructionSaving.value = true
  instructionError.value = ''
  instructionSaved.value = false
  try {
    const res = await saveMyInstructions(instructionContent.value)
    instructionContent.value = res?.data?.content ?? instructionContent.value
    instructionSaved.value = true
  } catch (e) {
    instructionError.value = e?.response?.data?.detail || e?.message || '保存指令失败'
  } finally {
    instructionSaving.value = false
  }
}

// ============================================
// 会话笔记（短期记忆 Session Memory 显性化：查看/编辑结构化摘要）
// ============================================
const showNoteModal = ref(false)
const noteSessionId = ref('')
const noteContent = ref('')
const noteMaxChars = ref(2000)
const noteEditedByUser = ref(false)
const noteSaving = ref(false)
const noteError = ref('')
const noteSaved = ref(false)

async function openNoteModal(sessionId) {
  noteSessionId.value = sessionId
  showNoteModal.value = true
  noteError.value = ''
  noteSaved.value = false
  noteContent.value = ''
  noteEditedByUser.value = false
  try {
    const res = await getSessionNote(sessionId)
    const d = res?.data || {}
    noteContent.value = d.note || ''
    noteEditedByUser.value = !!d.edited_by_user
  } catch (e) {
    noteError.value = e?.response?.data?.detail || e?.message || '加载会话笔记失败'
  }
}

async function saveNote() {
  if (noteSaving.value || !noteSessionId.value) return
  noteSaving.value = true
  noteError.value = ''
  noteSaved.value = false
  try {
    const res = await updateSessionNote(noteSessionId.value, noteContent.value)
    const d = res?.data || {}
    noteContent.value = d.note ?? noteContent.value
    noteEditedByUser.value = !!d.edited_by_user
    noteSaved.value = true
  } catch (e) {
    noteError.value = e?.response?.data?.detail || e?.message || '保存会话笔记失败'
  } finally {
    noteSaving.value = false
  }
}

// ============================================
// 语义缓存（自对话主页面收拢至左下角用户菜单）
// ============================================
const showCacheModal = ref(false)
const cacheLoading = ref(false)
const cacheStats = ref({ enabled: false, threshold: 0.95, count: 0, total_hits: 0, public_count: 0, public_hits: 0, ttl: null })
const cacheEntries = ref([])
const cacheScopeFilter = ref('all') // all|personal|public（公共域全体共享，个人域仅本人）
const cacheMessage = ref('')
const cacheMessageType = ref('info')

async function loadCache() {
  if (auth.isGuest) return
  cacheLoading.value = true
  try {
    const res = await getSemanticCache(50, cacheScopeFilter.value)
    const d = res.data || {}
    cacheStats.value = {
      enabled: !!d.enabled,
      threshold: Number(d.threshold) || 0.9,
      count: d.count ?? 0,
      total_hits: d.total_hits ?? 0,
      public_count: d.public_count ?? 0,
      public_hits: d.public_hits ?? 0,
      ttl: d.ttl || null,
    }
    cacheEntries.value = d.entries || []
  } catch (e) {
    cacheMessage.value = '加载语义缓存失败：' + (e?.response?.data?.detail || e?.message)
    cacheMessageType.value = 'error'
  } finally {
    cacheLoading.value = false
  }
}

function onScopeFilter(scope) {
  cacheScopeFilter.value = scope
  loadCache()
}

// 过期时间友好展示（本地时区，精到分钟）
function fmtExpiry(iso) {
  if (!iso) return '不过期'
  try {
    const dt = new Date(iso)
    if (Number.isNaN(dt.getTime())) return '不过期'
    const p = (n) => String(n).padStart(2, '0')
    return `${dt.getMonth() + 1}/${dt.getDate()} ${p(dt.getHours())}:${p(dt.getMinutes())}`
  } catch {
    return '不过期'
  }
}

function openCacheModal() {
  showUserMenu.value = false
  showCacheModal.value = true
  cacheMessage.value = ''
  loadCache()
}

// 开关已收拢到系统设置（管理员），此处只读展示 + 跳转
function goToCacheSettings() {
  showCacheModal.value = false
  router.push('/admin/settings')
}

async function onClearCache() {
  if (!cacheStats.value.count) return
  if (!window.confirm('确定清空当前用户的全部语义缓存？')) return
  try {
    const res = await clearSemanticCache()
    cacheMessage.value = res.data?.message || '已清空'
    cacheMessageType.value = 'success'
    await loadCache()
  } catch (e) {
    cacheMessage.value = '清空失败：' + (e?.response?.data?.detail || e?.message)
    cacheMessageType.value = 'error'
  }
}

async function onDeleteEntry(entry) {
  if (entry.scope === 'public') {
    cacheMessage.value = '公共域缓存为全体用户共享，不支持个人删除'
    cacheMessageType.value = 'info'
    return
  }
  try {
    await deleteSemanticCacheEntry(entry.id)
    cacheEntries.value = cacheEntries.value.filter((e) => e.id !== entry.id)
    cacheStats.value = { ...cacheStats.value, count: Math.max(0, cacheStats.value.count - 1) }
  } catch (e) {
    cacheMessage.value = '删除失败：' + (e?.response?.data?.detail || e?.message)
    cacheMessageType.value = 'error'
  }
}

// 登录用户挂载时预拉一次缓存计数，供用户菜单徽章展示
onMounted(() => {
  if (auth.isAuthenticated && !auth.isGuest) loadCache()
})

// ============================================
// 修改个人信息
// ============================================
const showProfileModal = ref(false)
const profileSaving = ref(false)
const profileError = ref('')
const profileForm = ref({
  username: '',
  contact: '',
  oldPassword: '',
  newPassword: '',
  confirmPassword: '',
})

function openProfileModal() {
  showUserMenu.value = false
  profileForm.value = {
    username: auth.user?.username || '',
    contact: auth.user?.contact || '',
    oldPassword: '',
    newPassword: '',
    confirmPassword: '',
  }
  profileError.value = ''
  showProfileModal.value = true
}

async function saveProfile() {
  const f = profileForm.value
  profileError.value = ''
  if (f.newPassword || f.oldPassword) {
    if (!f.oldPassword) {
      profileError.value = '请输入原密码'
      return
    }
    if (!f.newPassword || f.newPassword.length < 6) {
      profileError.value = '新密码至少 6 位'
      return
    }
    if (f.newPassword !== f.confirmPassword) {
      profileError.value = '两次输入的新密码不一致'
      return
    }
  }
  const payload = { username: f.username, contact: f.contact }
  if (f.newPassword) {
    payload.old_password = f.oldPassword
    payload.new_password = f.newPassword
  }
  profileSaving.value = true
  try {
    const res = await updateProfile(payload)
    if (res.data.success) {
      // 同步更新本地用户信息
      auth.user = res.data.user
      localStorage.setItem('auth_user', JSON.stringify(res.data.user))
      showProfileModal.value = false
    }
  } catch (err) {
    profileError.value = err.response?.data?.detail || err.message || '保存失败'
  } finally {
    profileSaving.value = false
  }
}

// ============================================
// 使用看板
// ============================================
const showUsageModal = ref(false)
const usageLoading = ref(false)
const usageError = ref('')
const usageData = ref(null)
const usageDays = ref(30)

const reversedDaily = computed(() => [...(usageData.value?.daily || [])].reverse())

async function loadUsage(days) {
  usageDays.value = days
  usageLoading.value = true
  usageError.value = ''
  try {
    const res = await getMyUsageStats(days)
    usageData.value = res.data
  } catch (err) {
    usageError.value = err.response?.data?.detail || '加载失败，请稍后重试'
  } finally {
    usageLoading.value = false
  }
}

function openUsageModal() {
  showUserMenu.value = false
  showUsageModal.value = true
  loadUsage(usageDays.value)
}

function formatChartDay(day) {
  // 'YYYY-MM-DD' -> 'MM-DD'
  return day ? day.slice(5) : ''
}

function showChartLabel(idx) {
  // 天数较多时隔段显示日期标签，避免重叠
  if (usageDays.value <= 14) return true
  if (usageDays.value <= 31) return idx % 3 === 0
  return idx % 7 === 0
}

function barHeight(count) {
  const max = Math.max(1, ...(usageData.value?.daily || []).map((r) => r.query_count))
  if (!count) return 3
  return Math.max(6, Math.round((count / max) * 100))
}

function chartTooltip(row) {
  return `${row.day}：提问 ${row.query_count} 次、知识库检索 ${row.knowledge_count} 次、联网搜索 ${row.web_search_count} 次、上传 ${row.upload_count} 次`
}
</script>

<style scoped>
.sidebar {
  position: fixed;
  left: 0;
  top: 0;
  width: var(--sidebar-width);
  height: 100vh;
  background: var(--color-sidebar);
  border-right: 1px solid var(--color-border);
  display: flex;
  flex-direction: column;
  z-index: 10;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 20px 16px;
  border-bottom: 1px solid var(--color-border);
}

.brand-icon {
  width: 36px;
  height: 36px;
  background: linear-gradient(135deg, #c98a4b, #e9bc7d);
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
}

.leaf-icon {
  width: 22px;
  height: 22px;
}

.brand-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--color-text);
  line-height: 1.2;
}

.brand-subtitle {
  font-size: 11px;
  color: var(--color-text-secondary);
}

.actions {
  padding: 12px 12px 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.config-actions {
  border-bottom: 1px solid var(--color-border);
  padding-bottom: 12px;
  margin-bottom: 0;
}

.btn-new-chat,
.btn-upload {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.2s;
  text-decoration: none;
  color: var(--color-text);
  border: 1px solid var(--color-border);
  background: white;
}

.btn-new-chat:hover,
.btn-upload:hover {
  background: var(--color-primary-light);
  border-color: var(--color-primary);
}

.btn-upload.active {
  background: var(--color-primary-light);
  border-color: var(--color-primary);
  color: var(--color-primary);
}

.btn-icon {
  width: 16px;
  height: 16px;
}

.history-section {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 8px 0;
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 16px;
}

.section-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.session-count {
  font-size: 11px;
  color: var(--color-text-secondary);
  background: #ede6dc;
  padding: 1px 6px;
  border-radius: 8px;
}

.history-list {
  flex: 1;
  overflow-y: auto;
  padding: 0 8px;
}

.history-group {
  margin-bottom: 6px;
}

.history-group-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.15s;
  user-select: none;
}

.history-group-header:hover {
  background: #ede6dc;
}

.group-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  flex: 1;
}

.group-count {
  font-size: 11px;
  color: var(--color-text-secondary);
  background: #ede6dc;
  padding: 1px 6px;
  border-radius: 8px;
}

.group-arrow {
  display: flex;
  align-items: center;
  color: var(--color-text-secondary);
  transition: transform 0.2s;
}

.group-arrow.collapsed {
  transform: rotate(-90deg);
}

.history-group-items {
  padding-left: 4px;
}

.history-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 10px;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.2s;
  margin-bottom: 2px;
  position: relative;
}

.history-item:hover {
  background: #ede6dc;
}

.history-item.active {
  background: var(--color-primary-light);
  border: 1px solid #e9bc7d;
}

.chat-icon {
  width: 16px;
  height: 16px;
  color: var(--color-text-secondary);
  flex-shrink: 0;
}

.item-title {
  font-size: 13px;
  color: var(--color-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}

.btn-delete {
  opacity: 0;
  width: 24px;
  height: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--color-text-secondary);
  flex-shrink: 0;
  transition: all 0.2s;
}

.history-item:hover .btn-delete {
  opacity: 1;
}

.btn-delete:hover {
  background: #f9eddb;
  color: #c98a4b;
}

.btn-compact:hover {
  background: #e7eef9;
  color: #4b7cc9;
}

/* ---- 我的记忆弹窗 ---- */
.memory-box {
  width: min(560px, 92vw);
  max-height: 80vh;
  overflow-y: auto;
}

.memory-desc {
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.6;
  margin: 4px 0 10px;
}
.memory-tabs {
  display: flex;
  gap: 6px;
  margin: 2px 0 10px;
  border-bottom: 1px solid var(--color-border, rgba(0, 0, 0, 0.08));
}
.memory-tab {
  padding: 6px 12px;
  font-size: 13px;
  cursor: pointer;
  background: none;
  border: none;
  border-bottom: 2px solid transparent;
  color: var(--color-text-secondary);
  transition: all 0.15s;
}
.memory-tab.active {
  color: var(--color-primary, #2563eb);
  border-bottom-color: var(--color-primary, #2563eb);
  font-weight: 600;
}
.memory-agent-select {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 10px;
}
.memory-agent-select .form-label {
  margin: 0;
  white-space: nowrap;
}
.memory-agent-select .form-input {
  width: auto;
  flex: 0 0 auto;
  padding: 4px 8px;
}
.memory-recall-stats {
  background: var(--color-bg-soft, rgba(0, 0, 0, 0.03));
  border-radius: 8px;
  padding: 8px 10px;
  margin: 0 0 10px;
  font-size: 12px;
  color: var(--color-text-secondary);
}
.memory-recall-stats .mrs-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
}
.memory-recall-stats .mrs-effect {
  margin-top: 4px;
  opacity: 0.85;
}

/* 自动抽取运行状态条：左侧色条区分 正常/无产出/失败/未运行 */
.memory-extract-status {
  background: var(--color-bg-soft, rgba(0, 0, 0, 0.03));
  border: 1px solid var(--color-border, rgba(0, 0, 0, 0.1));
  border-left: 3px solid #8a8f98;
  border-radius: 8px;
  padding: 8px 10px;
  margin: 0 0 10px;
  font-size: 12px;
  color: var(--color-text-secondary);
}
.memory-extract-status .mes-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
}
.memory-extract-status .mes-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
  flex: none;
}
.memory-extract-status .mes-refresh {
  margin-left: auto;
  padding: 1px 9px;
  font-size: 11px;
  color: inherit;
  background: transparent;
  border: 1px solid var(--color-border, rgba(0, 0, 0, 0.18));
  border-radius: 999px;
  cursor: pointer;
}
.memory-extract-status .mes-refresh:hover:not(:disabled) {
  border-color: var(--color-primary, #c98a4b);
  color: var(--color-primary, #c98a4b);
}
.memory-extract-status .mes-refresh:disabled { opacity: 0.6; cursor: default; }
.memory-extract-status .mes-detail { margin-top: 4px; opacity: 0.85; word-break: break-all; }
.memory-extract-status .mes-hint { margin-top: 4px; line-height: 1.55; }
.memory-extract-status.ex-ok { border-left-color: #2e9e5b; }
.memory-extract-status.ex-warn { border-left-color: #d99100; }
.memory-extract-status.ex-bad { border-left-color: #d9534f; }
.memory-extract-status.ex-idle { border-left-color: #8a8f98; }

.memory-add {
  display: flex;
  gap: 8px;
  margin-bottom: 8px;
}

.memory-add .form-input {
  flex: 1;
}

.memory-empty {
  font-size: 13px;
  color: var(--color-text-secondary);
  padding: 18px 0;
  text-align: center;
}

/* 静态/动态 Markdown 记忆文件视图 */
.layer-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0 0 12px;
}
.layer-chip {
  font-size: 12px;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px dashed var(--color-border, rgba(0, 0, 0, 0.18));
  color: var(--color-text-secondary);
  background: transparent;
}
.layer-chip.on {
  border-style: solid;
  color: var(--color-text, inherit);
  background: var(--color-bg-soft, rgba(0, 0, 0, 0.03));
}
.layer-editor {
  margin: 0 0 14px;
}
.layer-editor-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
}
.layer-editor-head .memory-type-select {
  width: auto;
  flex: 0 0 auto;
}
.layer-auto {
  border-top: 1px dashed var(--color-border, rgba(0, 0, 0, 0.15));
  padding-top: 10px;
}
.layer-md {
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  background: var(--color-bg-soft, rgba(0, 0, 0, 0.03));
  border: 1px solid var(--color-border, rgba(0, 0, 0, 0.1));
  border-radius: 8px;
  padding: 8px 10px;
  margin: 0 0 10px;
  max-height: 160px;
  overflow-y: auto;
}

.session-file-block { margin-top: 8px; }
.session-file-block .memory-meta { display: block; margin-bottom: 4px; }
.session-file-block .layer-md { max-height: 220px; }

.memory-list {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 46vh;
  overflow-y: auto;
}

.memory-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 4px;
  border-bottom: 1px solid #efe8dd;
  font-size: 13px;
}

.memory-type {
  flex-shrink: 0;
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: #eee7db;
  color: #7a6a55;
}

.memory-type.mt-user { background: #e7f1e9; color: #4b7d54; }
.memory-type.mt-project { background: #e7eef9; color: #4b6e9d; }
.memory-type.mt-reference { background: #f0eaf7; color: #7d5a9d; }
.memory-type.mt-feedback { background: #f9ecec; color: #9d5a4b; }
/* 旧类型徽标（存量数据兼容） */
.memory-type.mt-preference { background: #e7f1e9; color: #4b7d54; }
.memory-type.mt-goal { background: #e7eef9; color: #4b6e9d; }

.memory-content {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--color-text);
}

.memory-meta {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--color-text-secondary);
}

.memory-item-actions {
  display: flex;
  gap: 4px;
  flex-shrink: 0;
}

.memory-item-actions .btn-delete {
  opacity: 1;
  width: auto;
  height: 22px;
  padding: 0 6px;
  font-size: 12px;
}

.memory-item .memory-edit-input {
  width: 100%;
  resize: vertical;
}

.memory-edit-actions {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 6px;
}

.memory-type-select {
  width: auto;
  padding: 4px 8px;
}

.empty-history {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 40px 20px;
  color: var(--color-text-secondary);
}

.empty-icon {
  width: 32px;
  height: 32px;
  margin-bottom: 8px;
  opacity: 0.4;
}

.empty-history p {
  font-size: 13px;
}

.empty-hint {
  font-size: 12px !important;
  margin-top: 4px;
  opacity: 0.6;
}

/* ---- 底部用户信息 ---- */
.sidebar-footer {
  border-top: 1px solid var(--color-border);
  flex-shrink: 0;
  position: relative;
}

.user-info {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
}

.user-avatar {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: linear-gradient(135deg, #c98a4b, #e9bc7d);
  color: white;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  font-weight: 700;
  flex-shrink: 0;
}

.user-meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.user-meta-clickable {
  cursor: pointer;
  border-radius: 8px;
  padding: 2px 6px;
  margin-left: -6px;
  transition: background 0.15s;
}

.user-meta-clickable:hover {
  background: #ede6dc;
}

.user-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.user-role {
  font-size: 11px;
  color: var(--color-text-secondary);
}

.btn-logout {
  width: 30px;
  height: 30px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  border-radius: 8px;
  cursor: pointer;
  color: var(--color-text-secondary);
  transition: all 0.2s;
  flex-shrink: 0;
}

.btn-logout:hover {
  background: #fce4ec;
  color: #c62828;
}

/* ---- 游客模式提示 ---- */
.guest-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 16px;
  background: linear-gradient(135deg, #faf8f5, #f3efe9);
  border-top: 1px solid var(--color-border);
}

.guest-banner-icon {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: #ede6dc;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #8c7e6e;
  flex-shrink: 0;
}

.guest-banner-text {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.guest-banner-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text);
}

.guest-banner-hint {
  font-size: 11px;
  color: var(--color-text-secondary);
}

.btn-guest-login {
  padding: 6px 12px;
  background: linear-gradient(135deg, #c98a4b, #d9a76a);
  color: white;
  border: none;
  border-radius: 8px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.2s;
  flex-shrink: 0;
}

.btn-guest-login:hover {
  background: linear-gradient(135deg, #b0763c, #cf9a55);
}

/* ---- 移动端关闭按钮 ---- */
.sidebar-close-btn {
  display: none;
  position: absolute;
  top: 12px;
  right: 12px;
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 8px;
  background: transparent;
  cursor: pointer;
  color: var(--color-text-secondary);
  align-items: center;
  justify-content: center;
  transition: all 0.2s;
  z-index: 1;
}

.sidebar-close-btn:hover {
  background: #ede6dc;
  color: var(--color-text);
}

/* ---- 移动端抽屉动画 ---- */
@media (max-width: 768px) {
  .sidebar {
    transform: translateX(-100%);
    transition: transform 0.28s cubic-bezier(0.4, 0, 0.2, 1);
    z-index: 20;
  }

  .sidebar.sidebar-open {
    transform: translateX(0);
  }

  .sidebar-close-btn {
    display: flex;
  }
}
/* ---- 退出登录确认弹窗 ---- */
.logout-confirm-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 100;
}

.logout-confirm-box {
  width: 320px;
  max-width: 90vw;
  background: var(--color-bg, #fff);
  border-radius: 14px;
  padding: 22px 24px;
  box-shadow: 0 12px 40px rgba(0, 0, 0, 0.18);
}

.logout-confirm-title {
  margin: 0 0 8px;
  font-size: 16px;
  font-weight: 600;
  color: var(--color-text-primary, #333);
}

.logout-confirm-desc {
  margin: 0 0 18px;
  font-size: 13px;
  color: var(--color-text-secondary, #888);
}

.logout-confirm-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.logout-btn {
  padding: 7px 16px;
  font-size: 13px;
  border-radius: 8px;
  cursor: pointer;
  border: 1px solid transparent;
  transition: all 0.15s;
}

.logout-btn-cancel {
  background: transparent;
  border-color: var(--color-border, #e0d8cc);
  color: var(--color-text-secondary, #666);
}

.logout-btn-cancel:hover {
  background: rgba(0, 0, 0, 0.04);
}

.logout-btn-confirm {
  background: #c62828;
  color: #fff;
}

.logout-btn-confirm:hover {
  background: #b71c1c;
}

/* ---- 用户悬浮菜单 ---- */
.user-menu {
  position: absolute;
  left: 12px;
  right: 12px;
  bottom: calc(100% + 6px);
  background: #fff;
  border: 1px solid var(--color-border);
  border-radius: 10px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
  padding: 4px;
  z-index: 30;
}

.user-menu-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 9px 12px;
  border: none;
  background: transparent;
  border-radius: 8px;
  font-size: 13px;
  color: var(--color-text);
  cursor: pointer;
  transition: background 0.15s;
}

.user-menu-item:hover {
  background: var(--color-primary-light, #faf3e8);
  color: var(--color-primary, #c56d23);
}

.user-menu-badge {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 9px;
  background: var(--color-primary, #c98a4b);
  color: #fff;
  font-size: 11px;
  font-weight: 600;
}

/* ---- 语义缓存弹窗 ---- */
.cache-box {
  width: min(560px, 92vw);
}

.cache-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.cache-head-text {
  flex: 1;
  min-width: 0;
}

.cache-head .modal-title {
  margin-bottom: 4px;
}

.cache-desc {
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.5;
  margin: 0;
}

.sc-global-status { display: flex; flex-direction: column; align-items: flex-end; gap: 6px; flex-shrink: 0; margin-top: 2px; }
.sc-status-chip { padding: 2px 10px; border-radius: 12px; font-size: 12px; font-weight: 600; }
.sc-status-chip.on { background: #eaf6ec; color: #2e7d32; }
.sc-status-chip.off { background: #f1ece4; color: var(--color-text-secondary); }
.sc-stats { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 12px 0; font-size: 12px; color: var(--color-text-secondary); }
.sc-stat b { color: var(--color-primary, #c56d23); font-weight: 700; }
.sc-spacer { flex: 1; }
.sc-mini-btn { padding: 3px 12px; border: 1px solid var(--color-border); border-radius: 14px; background: #fff; color: var(--color-text); font-size: 12px; cursor: pointer; }
.sc-mini-btn:hover:not(:disabled) { border-color: var(--color-primary); color: var(--color-primary); }
.sc-mini-btn.danger:hover:not(:disabled) { border-color: #c0392b; color: #c0392b; }
.sc-mini-btn:disabled { opacity: .5; cursor: not-allowed; }
.sc-message { padding: 6px 10px; border-radius: 8px; font-size: 12px; margin-bottom: 8px; }
.sc-message.success { background: #eaf6ec; color: #2e7d32; }
.sc-message.info { background: #fdf3e0; color: #8a6d3b; }
.sc-message.error { background: #fdecea; color: #c0392b; }
.sc-list { max-height: 46vh; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.sc-empty { padding: 16px; text-align: center; font-size: 12px; color: var(--color-text-secondary); }
.sc-item { display: flex; align-items: flex-start; gap: 10px; padding: 10px 12px; background: #fff; border: 1px solid var(--color-border); border-radius: 10px; }
.sc-item-main { flex: 1; min-width: 0; }
.sc-q { font-size: 13px; font-weight: 600; color: var(--color-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sc-a { font-size: 12px; color: var(--color-text-secondary); line-height: 1.5; margin-top: 3px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.sc-item-side { display: flex; flex-direction: column; align-items: flex-end; gap: 6px; flex-shrink: 0; }
.sc-hits { font-size: 11px; color: var(--color-text-secondary); background: #f4ede1; border-radius: 8px; padding: 1px 7px; }
.sc-del { display: inline-flex; padding: 3px; border: none; background: transparent; color: var(--color-text-secondary); cursor: pointer; border-radius: 6px; }
.sc-del:hover { color: #c0392b; background: #fdecea; }
.sc-del:disabled { opacity: 0.35; cursor: not-allowed; }
.sc-del:disabled:hover { color: var(--color-text-secondary); background: transparent; }
/* 域筛选标签 */
.sc-scope-tabs { display: flex; gap: 6px; margin-bottom: 10px; }
.sc-scope-tab { padding: 3px 12px; font-size: 12px; border: 1px solid var(--color-border); background: #fff; color: var(--color-text-secondary); border-radius: 999px; cursor: pointer; }
.sc-scope-tab.active { background: var(--color-primary, #c98a4b); border-color: var(--color-primary, #c98a4b); color: #fff; font-weight: 600; }
.sc-scope-tab:disabled { opacity: 0.5; cursor: not-allowed; }
/* 条目标签与元信息 */
.sc-tag { display: inline-block; font-size: 10px; font-weight: 600; line-height: 1.6; padding: 0 6px; border-radius: 6px; margin-right: 5px; vertical-align: middle; }
.tag-public { background: #e6f4ea; color: #2e7d4f; }
.tag-personal { background: #eaf9fb; color: #2b7a8c; }
.tag-rt { background: #fdeede; color: #b9762a; }
.sc-meta { display: flex; gap: 10px; margin-top: 5px; font-size: 11px; color: var(--color-text-secondary); }
.sc-ttl { background: #f4ede1; border-radius: 8px; padding: 1px 7px; }
.sc-exp { opacity: 0.85; }

/* ---- 通用弹窗 ---- */
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 100;
}

.modal-box {
  width: 400px;
  max-width: 92vw;
  max-height: 86vh;
  overflow-y: auto;
  background: var(--color-bg, #fff);
  border-radius: 14px;
  padding: 22px 24px;
  box-shadow: 0 12px 40px rgba(0, 0, 0, 0.18);
}

.modal-title {
  margin: 0 0 16px;
  font-size: 16px;
  font-weight: 600;
  color: var(--color-text, #333);
}

.form-field {
  margin-bottom: 12px;
}

.form-label {
  display: block;
  font-size: 12px;
  color: var(--color-text-secondary, #888);
  margin-bottom: 4px;
}

.form-input {
  width: 100%;
  padding: 8px 10px;
  font-size: 13px;
  border: 1px solid var(--color-border, #e0d8cc);
  border-radius: 8px;
  background: #fff;
  color: var(--color-text, #333);
  outline: none;
  transition: border-color 0.15s;
  box-sizing: border-box;
}

.form-input:focus {
  border-color: var(--color-primary, #c98a4b);
}

.form-divider {
  font-size: 12px;
  color: var(--color-text-secondary, #999);
  border-top: 1px dashed var(--color-border, #e0d8cc);
  padding-top: 10px;
  margin: 14px 0 10px;
}

.modal-error {
  color: #c62828;
  font-size: 12px;
  margin: 0 0 10px;
}

.modal-success {
  color: #2e7d32;
  font-size: 12px;
  margin: 0 0 10px;
}

.instruction-input {
  width: 100%;
  resize: vertical;
  min-height: 120px;
  line-height: 1.6;
  font-family: inherit;
}

.instruction-count {
  text-align: right;
  font-size: 11px;
  color: var(--color-text-secondary);
  margin-top: 4px;
}

.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 4px;
}

.modal-btn {
  padding: 7px 16px;
  font-size: 13px;
  border-radius: 8px;
  cursor: pointer;
  border: 1px solid transparent;
  transition: all 0.15s;
}

.modal-btn-cancel {
  background: transparent;
  border-color: var(--color-border, #e0d8cc);
  color: var(--color-text-secondary, #666);
}

.modal-btn-cancel:hover {
  background: rgba(0, 0, 0, 0.04);
}

.modal-btn-confirm {
  background: linear-gradient(135deg, #c98a4b, #d9a76a);
  color: #fff;
}

.modal-btn-confirm:hover {
  background: linear-gradient(135deg, #b0763c, #cf9a55);
}

.modal-btn-confirm:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

/* ---- 使用看板 ---- */
.usage-box {
  width: 640px;
}

.usage-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.usage-header .modal-title {
  margin-bottom: 0;
}

.usage-days {
  display: flex;
  gap: 4px;
}

.usage-day-btn {
  padding: 4px 10px;
  font-size: 12px;
  border: 1px solid var(--color-border, #e0d8cc);
  background: #fff;
  border-radius: 6px;
  cursor: pointer;
  color: var(--color-text-secondary, #666);
  transition: all 0.15s;
}

.usage-day-btn.active {
  background: var(--color-primary-light, #faf3e8);
  border-color: var(--color-primary, #c98a4b);
  color: var(--color-primary, #c56d23);
}

.usage-loading {
  padding: 40px 0;
  text-align: center;
  color: var(--color-text-secondary, #888);
  font-size: 13px;
}

.usage-scroll {
  margin-top: 16px;
}

.usage-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(105px, 1fr));
  gap: 8px;
}

.usage-card {
  background: linear-gradient(135deg, #faf8f5, #f3efe9);
  border: 1px solid var(--color-border, #eee);
  border-radius: 10px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.usage-card-num {
  font-size: 18px;
  font-weight: 700;
  color: var(--color-primary, #c56d23);
}

.usage-card-label {
  font-size: 11px;
  color: var(--color-text-secondary, #888);
}

.usage-section-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary, #888);
  margin: 16px 0 8px;
}

.usage-chart {
  display: flex;
  align-items: flex-end;
  gap: 4px;
  height: 140px;
  padding: 8px 4px 20px;
  border-bottom: 1px solid var(--color-border, #e0d8cc);
  margin-bottom: 16px;
}

.chart-col {
  flex: 1;
  min-width: 10px;
  height: 100%;
  position: relative;
  display: flex;
  align-items: flex-end;
  justify-content: center;
}

.chart-bar {
  width: 70%;
  max-width: 18px;
  background: linear-gradient(180deg, #d9a76a, #c98a4b);
  border-radius: 3px 3px 0 0;
  transition: height 0.3s;
}

.chart-label {
  font-size: 9px;
  color: var(--color-text-secondary, #999);
  position: absolute;
  bottom: -16px;
  left: 50%;
  transform: translateX(-50%);
  white-space: nowrap;
}

.chart-empty {
  padding: 24px 0;
  text-align: center;
  font-size: 12px;
  color: var(--color-text-secondary, #999);
}

.usage-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.usage-table th,
.usage-table td {
  padding: 6px 8px;
  text-align: center;
  border-bottom: 1px solid var(--color-border, #eee);
  color: var(--color-text, #333);
}

.usage-table th {
  color: var(--color-text-secondary, #888);
  font-weight: 600;
}

@media (max-width: 768px) {
  .usage-box {
    width: 92vw;
  }
}
</style>
