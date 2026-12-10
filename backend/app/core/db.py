"""
见字如面 - SQLite 存储层
统一管理用户、会话、上传记录、收藏、知识库、反馈、用量统计的持久化
"""
import json
import logging
import sqlite3
import threading
import time
from datetime import datetime
from contextlib import contextmanager
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger("jianziruyang.db")

# SQLite 数据库存放在 backend 项目内部：backend/data/app.db
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
DB_PATH = BACKEND_DIR / "data" / "app.db"

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None


def get_conn() -> sqlite3.Connection:
    """获取全局 SQLite 连接（懒初始化，WAL 模式）"""
    global _conn
    first_init = False
    with _lock:
        if _conn is None:
            DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=30)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA busy_timeout=30000")
                deadline = time.monotonic() + 30
                while True:
                    try:
                        conn.execute("PRAGMA journal_mode=WAL")
                        break
                    except sqlite3.OperationalError as exc:
                        # 模式切换的锁升级可能直接返回 BUSY，不经过 busy_timeout。
                        code = getattr(exc, "sqlite_errorcode", 0) & 0xff
                        if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or time.monotonic() >= deadline:
                            raise
                        time.sleep(min(0.05, max(0, deadline - time.monotonic())))
                conn.execute("PRAGMA foreign_keys=ON")
                init_db(conn)
            except BaseException:
                conn.rollback()
                conn.close()
                raise
            _conn = conn
            first_init = True
        conn = _conn
    if first_init:
        # 静态记忆三层种子化（锁外执行：seed 经 base_dir→get_conn 会重入 _lock）
        try:
            from app.services import memory_store
            memory_store.seed_static()
        except Exception:
            pass
    return conn


def init_db(conn: sqlite3.Connection):
    """建表（幂等）"""
    conn.executescript(
        """
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chat_pending_actions (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            message_id TEXT NOT NULL,
            file_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_path TEXT NOT NULL,
            file_hash TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            kind TEXT NOT NULL,
            kb_id TEXT NOT NULL DEFAULT '',
            visibility TEXT NOT NULL DEFAULT 'private',
            status TEXT NOT NULL DEFAULT 'pending',
            result TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            UNIQUE(session_id, message_id, file_id)
        );
        CREATE INDEX IF NOT EXISTS idx_chat_actions_session
            ON chat_pending_actions(session_id, message_id);
        CREATE TABLE IF NOT EXISTS skill_drafts (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            session_id TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            skill_id TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_skill_drafts_session
            ON skill_drafts(session_id, owner_id);
        CREATE TABLE IF NOT EXISTS users (
            id            TEXT PRIMARY KEY,
            username      TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            salt          TEXT NOT NULL,
            hash_algo     TEXT NOT NULL DEFAULT 'pbkdf2',
            contact       TEXT NOT NULL DEFAULT '',
            role          TEXT NOT NULL DEFAULT 'user',
            is_active     INTEGER NOT NULL DEFAULT 1,
            created_at    REAL NOT NULL,
            updated_at    REAL NOT NULL,
            last_login_at REAL
        );

        CREATE TABLE IF NOT EXISTS chat_sessions (
            session_id TEXT PRIMARY KEY,
            user_id    TEXT NOT NULL DEFAULT '',
            title      TEXT NOT NULL DEFAULT '新对话',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chat_messages (
            message_id     TEXT PRIMARY KEY,
            session_id     TEXT NOT NULL,
            seq            INTEGER NOT NULL,
            role           TEXT NOT NULL,
            content        TEXT NOT NULL,
            sources        TEXT NOT NULL DEFAULT '[]',
            search_results TEXT NOT NULL DEFAULT '[]',
            use_knowledge  INTEGER NOT NULL DEFAULT 0,
            use_search     INTEGER NOT NULL DEFAULT 0,
            is_realtime    INTEGER NOT NULL DEFAULT 0,
            attachments    TEXT NOT NULL DEFAULT '[]',
            created_at     TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_session ON chat_messages(session_id, seq);

        CREATE TABLE IF NOT EXISTS upload_records (
            id               TEXT PRIMARY KEY,
            filename         TEXT NOT NULL,
            title            TEXT NOT NULL DEFAULT '',
            image_path       TEXT NOT NULL,
            ocr_text         TEXT NOT NULL DEFAULT '',
            ocr_provider     TEXT NOT NULL DEFAULT 'local',
            chunk_count      INTEGER NOT NULL DEFAULT 0,
            doc_ids          TEXT NOT NULL DEFAULT '[]',
            visibility       TEXT NOT NULL DEFAULT 'public',
            owner_id         TEXT NOT NULL DEFAULT '',
            source_type      TEXT NOT NULL DEFAULT 'image',
            pages            TEXT NOT NULL DEFAULT '[]',
            pdf_preview_path TEXT,
            created_at       TEXT NOT NULL,
            updated_at       TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS bookmarks (
            id          TEXT PRIMARY KEY,
            user_id     TEXT NOT NULL,
            title       TEXT NOT NULL,
            tags        TEXT NOT NULL DEFAULT '[]',
            content     TEXT NOT NULL DEFAULT '',
            source_type TEXT NOT NULL DEFAULT 'knowledge',
            source_info TEXT NOT NULL DEFAULT '{}',
            created_at  REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_bookmarks_user ON bookmarks(user_id);

        CREATE TABLE IF NOT EXISTS knowledge_bases (
            id         TEXT PRIMARY KEY,
            name       TEXT NOT NULL,
            topic      TEXT NOT NULL DEFAULT '其他',
            visibility TEXT NOT NULL DEFAULT 'public',
            owner_id   TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS message_feedbacks (
            id         TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            message_id TEXT NOT NULL,
            user_id    TEXT NOT NULL DEFAULT '',
            rating     TEXT NOT NULL,
            comment    TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_feedback_message
            ON message_feedbacks(message_id, user_id);

        CREATE TABLE IF NOT EXISTS usage_daily (
            user_id         TEXT NOT NULL,
            day             TEXT NOT NULL,
            query_count     INTEGER NOT NULL DEFAULT 0,
            prompt_chars    INTEGER NOT NULL DEFAULT 0,
            completion_chars INTEGER NOT NULL DEFAULT 0,
            UNIQUE(user_id, day)
        );

        CREATE TABLE IF NOT EXISTS auth_sessions (
            token_hash   TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            expires_at   REAL NOT NULL,
            created_at   REAL NOT NULL,
            last_seen_at REAL NOT NULL,
            user_agent   TEXT NOT NULL DEFAULT '',
            ip           TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id);
        CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires ON auth_sessions(expires_at);

        CREATE TABLE IF NOT EXISTS guest_usage (
            ip_hash    TEXT NOT NULL,
            day        TEXT NOT NULL,
            count      INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(ip_hash, day)
        );

        CREATE TABLE IF NOT EXISTS user_memories (
            id                TEXT PRIMARY KEY,
            user_id           TEXT NOT NULL,
            memory_type       TEXT NOT NULL DEFAULT 'fact',
            content           TEXT NOT NULL,
            keywords          TEXT NOT NULL DEFAULT '[]',
            source_session_id TEXT NOT NULL DEFAULT '',
            source_message_id TEXT NOT NULL DEFAULT '',
            importance        REAL NOT NULL DEFAULT 0.5,
            confidence        REAL NOT NULL DEFAULT 1,
            created_at        TEXT NOT NULL,
            updated_at        TEXT NOT NULL,
            last_used_at      TEXT,
            file_path         TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_user_memories_user ON user_memories(user_id, updated_at);

        CREATE TABLE IF NOT EXISTS user_instructions (
            id         TEXT PRIMARY KEY,
            user_id    TEXT NOT NULL UNIQUE,
            content    TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS agent_memories (
            id                TEXT PRIMARY KEY,
            user_id           TEXT NOT NULL,
            agent_key         TEXT NOT NULL,
            memory_type       TEXT NOT NULL DEFAULT 'fact',
            content           TEXT NOT NULL,
            keywords          TEXT NOT NULL DEFAULT '[]',
            importance        REAL NOT NULL DEFAULT 0.5,
            confidence        REAL NOT NULL DEFAULT 1,
            source_session_id TEXT NOT NULL DEFAULT '',
            created_at        TEXT NOT NULL,
            updated_at        TEXT NOT NULL,
            last_used_at      TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_agent_memories_scope ON agent_memories(user_id, agent_key, updated_at);

        CREATE TABLE IF NOT EXISTS turn_module_usage (
            id                TEXT PRIMARY KEY,
            message_id        TEXT NOT NULL,
            session_id        TEXT NOT NULL DEFAULT '',
            user_id           TEXT NOT NULL,
            memory_profile_n  INTEGER NOT NULL DEFAULT 0,
            memory_relevant_n INTEGER NOT NULL DEFAULT 0,
            skill_chars       INTEGER NOT NULL DEFAULT 0,
            memory_chars      INTEGER NOT NULL DEFAULT 0,
            created_at        TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_turn_module_user ON turn_module_usage(user_id, created_at);

        CREATE TABLE IF NOT EXISTS user_skills (
            id          TEXT PRIMARY KEY,
            owner_id    TEXT NOT NULL,
            name        TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            kind        TEXT NOT NULL DEFAULT 'prompt',
            scope       TEXT NOT NULL DEFAULT 'chat',
            content     TEXT NOT NULL DEFAULT '',
            enabled     INTEGER NOT NULL DEFAULT 1,
            builtin     INTEGER NOT NULL DEFAULT 0,
            visibility  TEXT NOT NULL DEFAULT 'personal',
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_user_skills_owner ON user_skills(owner_id, updated_at);

        CREATE TABLE IF NOT EXISTS skill_review_logs (
            id              TEXT PRIMARY KEY,
            user_id         TEXT NOT NULL,
            username        TEXT NOT NULL DEFAULT '',
            action          TEXT NOT NULL DEFAULT 'create',
            skill_name      TEXT NOT NULL DEFAULT '',
            kind            TEXT NOT NULL DEFAULT '',
            scope           TEXT NOT NULL DEFAULT '',
            verdict         TEXT NOT NULL DEFAULT 'pass',
            risk            TEXT NOT NULL DEFAULT '',
            reasons         TEXT NOT NULL DEFAULT '[]',
            content_excerpt TEXT NOT NULL DEFAULT '',
            created_at      TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_skill_review_logs_created ON skill_review_logs(created_at);

        CREATE TABLE IF NOT EXISTS chat_session_summaries (
            session_id               TEXT PRIMARY KEY,
            user_id                  TEXT NOT NULL,
            summary                  TEXT NOT NULL,
            covered_until_message_id TEXT NOT NULL DEFAULT '',
            token_estimate           INTEGER NOT NULL DEFAULT 0,
            edited_by_user           INTEGER NOT NULL DEFAULT 0,
            created_at               TEXT NOT NULL,
            updated_at               TEXT NOT NULL,
            compact_kind             TEXT NOT NULL DEFAULT 'session_memory',
            before_tokens            INTEGER NOT NULL DEFAULT 0,
            fail_streak              INTEGER NOT NULL DEFAULT 0,
            ctx_tokens_at_update     INTEGER NOT NULL DEFAULT 0,
            boundary_message_id      TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS memory_write_events (
            id          TEXT PRIMARY KEY,
            user_id     TEXT NOT NULL DEFAULT '',
            action      TEXT NOT NULL,
            layer       TEXT NOT NULL DEFAULT '',
            memory_type TEXT NOT NULL DEFAULT '',
            detail      TEXT NOT NULL DEFAULT '',
            created_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_memory_write_events_user ON memory_write_events(user_id, created_at);

        CREATE TABLE IF NOT EXISTS context_compact_events (
            id            TEXT PRIMARY KEY,
            session_id    TEXT NOT NULL DEFAULT '',
            user_id       TEXT NOT NULL DEFAULT '',
            kind          TEXT NOT NULL,
            before_tokens INTEGER NOT NULL DEFAULT 0,
            after_tokens  INTEGER NOT NULL DEFAULT 0,
            detail        TEXT NOT NULL DEFAULT '',
            created_at    TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_context_compact_events_session ON context_compact_events(session_id, created_at);

        CREATE TABLE IF NOT EXISTS chat_checkpoints (
            id              TEXT PRIMARY KEY,
            session_id      TEXT NOT NULL,
            user_id         TEXT NOT NULL,
            query           TEXT NOT NULL DEFAULT '',
            partial_answer  TEXT NOT NULL DEFAULT '',
            sources         TEXT NOT NULL DEFAULT '[]',
            search_results  TEXT NOT NULL DEFAULT '[]',
            user_message_id TEXT NOT NULL DEFAULT '',
            status          TEXT NOT NULL DEFAULT 'pending',
            created_at      TEXT NOT NULL,
            updated_at      TEXT NOT NULL,
            expires_at      TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_chat_checkpoints_session ON chat_checkpoints(session_id, status);

        -- 检索快照复用：同一会话同一问题在「开启联网后重发」等场景下，
        -- 直接复用上一轮知识检索的原始命中/来源/上下文与步骤说明，避免重复检索与重排。
        -- query_key: 归一化问题的 SHA256；expires_at: TTL 到期时间（过期即失效回落正常检索）
        CREATE TABLE IF NOT EXISTS chat_retrieval_snapshots (
            id           TEXT PRIMARY KEY,
            session_id   TEXT NOT NULL,
            user_id      TEXT NOT NULL,
            query_key    TEXT NOT NULL,
            query        TEXT NOT NULL DEFAULT '',
            mode         TEXT NOT NULL DEFAULT '',
            kb_results   TEXT NOT NULL DEFAULT '[]',
            sources      TEXT NOT NULL DEFAULT '[]',
            context_text TEXT NOT NULL DEFAULT '',
            steps        TEXT NOT NULL DEFAULT '[]',
            created_at   TEXT NOT NULL,
            updated_at   TEXT NOT NULL,
            expires_at   TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_retrieval_snapshots_key
            ON chat_retrieval_snapshots(session_id, user_id, query_key);

        -- 待授权计划：Plan&Execute 规划出含联网搜索的步骤但用户未开联网时，
        -- 先下发授权询问卡并暂停；用户授权/拒绝后重发同一问题，直接续跑该计划，
        -- 不重新规划（省一次规划 LLM 调用）。取走即删除，TTL 与检索快照同口径。
        CREATE TABLE IF NOT EXISTS chat_pending_plans (
            id           TEXT PRIMARY KEY,
            session_id   TEXT NOT NULL,
            user_id      TEXT NOT NULL,
            query_key    TEXT NOT NULL,
            query        TEXT NOT NULL DEFAULT '',
            mode         TEXT NOT NULL DEFAULT '',
            steps        TEXT NOT NULL DEFAULT '[]',
            created_at   TEXT NOT NULL,
            expires_at   TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_pending_plans_key
            ON chat_pending_plans(session_id, user_id, query_key);

        CREATE TABLE IF NOT EXISTS tool_calls (
            id          TEXT PRIMARY KEY,
            session_id  TEXT NOT NULL,
            message_id  TEXT NOT NULL,
            user_id     TEXT NOT NULL DEFAULT '',
            tool_name   TEXT NOT NULL,
            input_json  TEXT NOT NULL DEFAULT '{}',
            output_json TEXT NOT NULL DEFAULT '{}',
            status      TEXT NOT NULL DEFAULT 'success',
            created_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id, created_at);

        -- llm-wiki 知识编译层：把原始资料编译成结构化百科卡片/综合报告
        -- page_type: source(单来源知识卡片) | digest(跨素材综合报告)
        -- source_hash: 原始资料文本 SHA256，用于增量编译（未变更跳过）
        -- analysis:    两步思维链 Step1 产出的结构化分析 JSON（实体/论点/关联/矛盾）
        CREATE TABLE IF NOT EXISTS wiki_pages (
            id          TEXT PRIMARY KEY,
            page_type   TEXT NOT NULL DEFAULT 'source',
            title       TEXT NOT NULL,
            content     TEXT NOT NULL DEFAULT '',
            kb_id       TEXT NOT NULL DEFAULT '',
            visibility  TEXT NOT NULL DEFAULT 'public',
            owner_id    TEXT NOT NULL DEFAULT '',
            source_image TEXT NOT NULL DEFAULT '',
            source_refs TEXT NOT NULL DEFAULT '[]',
            doc_ids     TEXT NOT NULL DEFAULT '[]',
            source_hash TEXT NOT NULL DEFAULT '',
            analysis    TEXT NOT NULL DEFAULT '{}',
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_wiki_pages_kb ON wiki_pages(kb_id);
        CREATE INDEX IF NOT EXISTS idx_wiki_pages_source ON wiki_pages(source_image);

        -- llm-wiki 持久化编译队列：串行处理防止并发 LLM 调用，重启后自动恢复未完成任务，
        -- 失败任务自动重试（最多 WIKI_COMPILE_MAX_ATTEMPTS 次）。
        -- status: pending(排队) | processing(处理中) | done(完成) | skipped(哈希未变跳过) | failed(重试耗尽)
        CREATE TABLE IF NOT EXISTS wiki_compile_queue (
            id           TEXT PRIMARY KEY,
            source_image TEXT NOT NULL DEFAULT '',
            source_hash  TEXT NOT NULL DEFAULT '',
            payload      TEXT NOT NULL DEFAULT '{}',
            status       TEXT NOT NULL DEFAULT 'pending',
            attempts     INTEGER NOT NULL DEFAULT 0,
            error        TEXT NOT NULL DEFAULT '',
            created_at   TEXT NOT NULL,
            updated_at   TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_wiki_queue_status ON wiki_compile_queue(status, created_at);
        CREATE INDEX IF NOT EXISTS idx_wiki_queue_source ON wiki_compile_queue(source_image);

        -- 知识助手 Agent 提议的百科页面编辑（human-in-the-loop）：Agent 不直接改库，
        -- 而是生成待确认编辑，由用户在助手中确认后 apply_edit 才真正落库/重索引/镜像。
        -- status: pending(待确认) | approved(已批准并应用) | rejected(已驳回)
        CREATE TABLE IF NOT EXISTS wiki_pending_edits (
            id          TEXT PRIMARY KEY,
            page_id     TEXT NOT NULL,
            page_title  TEXT NOT NULL DEFAULT '',
            old_content TEXT NOT NULL DEFAULT '',
            new_content TEXT NOT NULL DEFAULT '',
            reason      TEXT NOT NULL DEFAULT '',
            status      TEXT NOT NULL DEFAULT 'pending',
            created_by  TEXT NOT NULL DEFAULT '',
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_wiki_pending_status ON wiki_pending_edits(status, created_at);
        CREATE INDEX IF NOT EXISTS idx_wiki_pending_page ON wiki_pending_edits(page_id);

        -- 知识助手历史会话：按用户持久化问答，供面板回看与多轮上下文。
        CREATE TABLE IF NOT EXISTS assistant_sessions (
            id          TEXT PRIMARY KEY,
            user_id     TEXT NOT NULL DEFAULT '',
            title       TEXT NOT NULL DEFAULT '',
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_assistant_sessions_user ON assistant_sessions(user_id, updated_at);

        -- 知识助手消息：role(user/assistant) + meta(JSON: thoughts/tools/clarify/edit/error/stopped)。
        CREATE TABLE IF NOT EXISTS assistant_messages (
            id          TEXT PRIMARY KEY,
            session_id  TEXT NOT NULL,
            seq         INTEGER NOT NULL,
            role        TEXT NOT NULL,
            content     TEXT NOT NULL DEFAULT '',
            meta        TEXT NOT NULL DEFAULT '{}',
            created_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_assistant_messages_session ON assistant_messages(session_id, seq);

        -- 知识库上传流水线：文件上传后先后台解析，用户确认后再入库。
        -- status: pending(排队中) | parsing(解析中) | done(解析完成待入库) | error(解析失败)
        CREATE TABLE IF NOT EXISTS pending_uploads (
            id               TEXT PRIMARY KEY,
            filename         TEXT NOT NULL,
            source_type      TEXT NOT NULL DEFAULT 'image',
            file_path        TEXT NOT NULL,
            status           TEXT NOT NULL DEFAULT 'pending',
            phase            TEXT NOT NULL DEFAULT 'parse',
            parsed_text      TEXT NOT NULL DEFAULT '',
            pages            TEXT NOT NULL DEFAULT '[]',
            pdf_preview_path TEXT,
            ocr_provider     TEXT NOT NULL DEFAULT '',
            error            TEXT NOT NULL DEFAULT '',
            owner_id         TEXT NOT NULL DEFAULT '',
            ingest_kb_id     TEXT NOT NULL DEFAULT '',
            ingest_title     TEXT NOT NULL DEFAULT '',
            created_at       TEXT NOT NULL,
            updated_at       TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_pending_owner ON pending_uploads(owner_id, created_at);

        CREATE TABLE IF NOT EXISTS url_imports (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            source_url TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            parsed_text TEXT NOT NULL DEFAULT '',
            original_title TEXT NOT NULL DEFAULT '',
            original_text TEXT NOT NULL DEFAULT '',
            metadata TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'pending',
            phase TEXT NOT NULL DEFAULT 'parse',
            revision INTEGER NOT NULL DEFAULT 1,
            kb_id TEXT NOT NULL DEFAULT '',
            file_path TEXT NOT NULL DEFAULT '',
            result TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            error_code TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_url_import_owner ON url_imports(owner_id, created_at);

        -- Agent 回归评测模块：评测集 → 用例 → 运行 → 逐用例结果
        CREATE TABLE IF NOT EXISTS eval_datasets (
            id          TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            created_at  TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS eval_cases (
            id               TEXT PRIMARY KEY,
            dataset_id       TEXT NOT NULL,
            question         TEXT NOT NULL,
            expected_keywords TEXT NOT NULL DEFAULT '[]',
            reference_answer TEXT NOT NULL DEFAULT '',
            expected_source  TEXT NOT NULL DEFAULT '',
            created_at       TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_eval_cases_dataset ON eval_cases(dataset_id);

        -- status: running(执行中) | finished(完成) | failed(整体失败) | interrupted(重启中断)
        CREATE TABLE IF NOT EXISTS eval_runs (
            id          TEXT PRIMARY KEY,
            dataset_id  TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'running',
            started_at  TEXT NOT NULL,
            finished_at TEXT,
            summary     TEXT NOT NULL DEFAULT '{}',
            created_by  TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_eval_runs_dataset ON eval_runs(dataset_id, started_at);

        CREATE TABLE IF NOT EXISTS eval_results (
            id                TEXT PRIMARY KEY,
            run_id            TEXT NOT NULL,
            case_id           TEXT NOT NULL,
            question          TEXT NOT NULL DEFAULT '',
            answer            TEXT NOT NULL DEFAULT '',
            retrieved_sources TEXT NOT NULL DEFAULT '[]',
            retrieval_hit     INTEGER NOT NULL DEFAULT 0,
            faithfulness_pass INTEGER NOT NULL DEFAULT 0,
            faithfulness      REAL,
            answer_relevance  REAL,
            context_precision REAL,
            context_recall    REAL,
            metric_details    TEXT NOT NULL DEFAULT '{}',
            judge_score       REAL,
            judge_reason      TEXT NOT NULL DEFAULT '',
            latency_ms        INTEGER NOT NULL DEFAULT 0,
            status            TEXT NOT NULL DEFAULT 'ok',
            error             TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_eval_results_run ON eval_results(run_id);

        -- 评估器：基于已有评测集构建的评测工作流（名称 + 绑定评测集），页内发起运行并查看结果
        CREATE TABLE IF NOT EXISTS eval_evaluators (
            id          TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            dataset_id  TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            created_by  TEXT NOT NULL DEFAULT '',
            created_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_eval_evaluators_dataset ON eval_evaluators(dataset_id);

        -- 知识库详情：知识图谱（llm-wiki 聚合 + 手动维护），data 为 {nodes, edges} JSON
        CREATE TABLE IF NOT EXISTS kb_graphs (
            kb_id      TEXT PRIMARY KEY,
            data       TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL
        );

        -- 知识库详情：思维导图缓存（LLM 生成的层级树 JSON + 内容哈希增量判断）
        CREATE TABLE IF NOT EXISTS kb_mindmaps (
            kb_id       TEXT PRIMARY KEY,
            data        TEXT NOT NULL DEFAULT '{}',
            source_hash TEXT NOT NULL DEFAULT '',
            updated_at  TEXT NOT NULL
        );

        -- 知识图谱节点向量（重建索引时后台预计算；语义搜索仅向量化查询词，
        -- 避免请求期内全量 embed 串行往返导致超时）
        CREATE TABLE IF NOT EXISTS kb_graph_vectors (
            kb_id      TEXT NOT NULL,
            node_id    TEXT NOT NULL,
            text_hash  TEXT NOT NULL DEFAULT '',
            vec        TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (kb_id, node_id)
        );

        -- 知识库详情：按 KB 的 RAG 评估用例/运行/结果
        CREATE TABLE IF NOT EXISTS kb_eval_cases (
            id                TEXT PRIMARY KEY,
            kb_id             TEXT NOT NULL,
            question          TEXT NOT NULL,
            reference_answer  TEXT NOT NULL DEFAULT '',
            expected_keywords TEXT NOT NULL DEFAULT '[]',
            created_by        TEXT NOT NULL DEFAULT '',
            created_at        TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_kb_eval_cases_kb ON kb_eval_cases(kb_id);

        CREATE TABLE IF NOT EXISTS kb_eval_runs (
            id          TEXT PRIMARY KEY,
            kb_id       TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'running',
            summary     TEXT NOT NULL DEFAULT '{}',
            created_by  TEXT NOT NULL DEFAULT '',
            started_at  TEXT NOT NULL,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_kb_eval_runs_kb ON kb_eval_runs(kb_id, started_at);

        CREATE TABLE IF NOT EXISTS kb_eval_results (
            id                TEXT PRIMARY KEY,
            run_id            TEXT NOT NULL,
            case_id           TEXT NOT NULL,
            question          TEXT NOT NULL DEFAULT '',
            answer            TEXT NOT NULL DEFAULT '',
            contexts          TEXT NOT NULL DEFAULT '[]',
            retrieval_hit     INTEGER NOT NULL DEFAULT 0,
            faithfulness      REAL,
            answer_relevance  REAL,
            context_precision REAL,
            context_recall    REAL,
            judge_score       REAL,
            judge_reason      TEXT NOT NULL DEFAULT '',
            latency_ms        INTEGER NOT NULL DEFAULT 0,
            status            TEXT NOT NULL DEFAULT 'ok',
            error             TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_kb_eval_results_run ON kb_eval_results(run_id);

        -- Agent 可观测性（Tracing 主表）：一次用户请求 / 一次 Agent 运行 = 一条 trace。
        -- status: running(进行中) | ok(成功) | error(失败)；结束时由 span 聚合回写调用数与 token 数。
        CREATE TABLE IF NOT EXISTS agent_traces (
            id                TEXT PRIMARY KEY,
            agent             TEXT NOT NULL DEFAULT '',
            user_id           TEXT NOT NULL DEFAULT '',
            input             TEXT NOT NULL DEFAULT '',
            status            TEXT NOT NULL DEFAULT 'running',
            error             TEXT NOT NULL DEFAULT '',
            llm_calls         INTEGER NOT NULL DEFAULT 0,
            tool_calls        INTEGER NOT NULL DEFAULT 0,
            prompt_tokens     INTEGER NOT NULL DEFAULT 0,
            completion_tokens INTEGER NOT NULL DEFAULT 0,
            latency_ms        INTEGER NOT NULL DEFAULT 0,
            started_at        TEXT NOT NULL,
            ended_at          TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_agent_traces_started ON agent_traces(started_at);
        CREATE INDEX IF NOT EXISTS idx_agent_traces_agent ON agent_traces(agent, started_at);

        -- Agent 可观测性（Tracing 明细表）：trace 内每一步 = 一条 span。
        -- kind: llm(LLM 调用，input/output 存完整 prompt 与 response) | tool(工具调用) | step(流程步骤)
        CREATE TABLE IF NOT EXISTS agent_spans (
            id                TEXT PRIMARY KEY,
            trace_id          TEXT NOT NULL,
            seq               INTEGER NOT NULL DEFAULT 0,
            kind              TEXT NOT NULL DEFAULT '',
            name              TEXT NOT NULL DEFAULT '',
            input             TEXT NOT NULL DEFAULT '',
            output            TEXT NOT NULL DEFAULT '',
            status            TEXT NOT NULL DEFAULT 'ok',
            error             TEXT NOT NULL DEFAULT '',
            prompt_tokens     INTEGER NOT NULL DEFAULT 0,
            completion_tokens INTEGER NOT NULL DEFAULT 0,
            cached_tokens     INTEGER NOT NULL DEFAULT 0,
            latency_ms        INTEGER NOT NULL DEFAULT 0,
            started_at        TEXT NOT NULL,
            ended_at          TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_agent_spans_trace ON agent_spans(trace_id, seq);

        -- 可观测性 DashBoard：按用户持久化选中的指标卡（cards 为 JSON 数组）
        CREATE TABLE IF NOT EXISTS obs_dashboard_prefs (
            user_id    TEXT PRIMARY KEY,
            cards      TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_spans_started ON agent_spans(started_at);

        -- Agent 可观测性（segment 级 Token 度量）：一次请求组装 LLM 上下文时，按语义段
        -- （system/memory/history/knowledge/search/tool）分别估算并沉淀 token 占用，
        -- 供管理员定位“Token 大户”与量化优化效果（GET /api/observability/metrics 的 segment_breakdown）。
        -- 与 agent_spans 分开存储：span 的 token 仅计 LLM 调用真实/估算用量，segment 只作上下文构成分析，避免重复计入 trace 总量。
        CREATE TABLE IF NOT EXISTS agent_token_segments (
            id          TEXT PRIMARY KEY,
            trace_id    TEXT NOT NULL DEFAULT '',
            agent       TEXT NOT NULL DEFAULT '',
            segment     TEXT NOT NULL DEFAULT '',
            tokens      INTEGER NOT NULL DEFAULT 0,
            chars       INTEGER NOT NULL DEFAULT 0,
            created_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_token_segments_started ON agent_token_segments(created_at);
        CREATE INDEX IF NOT EXISTS idx_token_segments_seg ON agent_token_segments(segment, created_at);

        -- 上下文四层压缩 · 工具结果账本（会话级）：每个工具结果一行，跨轮留在会话窗口内。
        -- storage: inline(原文在上下文) | offloaded(超大已落盘，上下文仅预览+路径)。
        -- state: live(在窗口) | dedup_ref(去重引用，指向 ref_id) | cleared(微压缩/压缩已清除占位)。
        -- reproducible: 1=可重现（微压缩可清除，可重新调用/回读）；0=不可重现（草稿/HITL/副作用，永不清除）。
        CREATE TABLE IF NOT EXISTS session_tool_results (
            id            TEXT PRIMARY KEY,
            session_id    TEXT NOT NULL,
            user_id       TEXT NOT NULL DEFAULT '',
            message_id    TEXT NOT NULL DEFAULT '',
            turn_seq      INTEGER NOT NULL DEFAULT 0,
            seq           INTEGER NOT NULL DEFAULT 0,
            tool_name     TEXT NOT NULL DEFAULT '',
            args_json     TEXT NOT NULL DEFAULT '{}',
            args_sig      TEXT NOT NULL DEFAULT '',
            content_hash  TEXT NOT NULL DEFAULT '',
            tokens        INTEGER NOT NULL DEFAULT 0,
            raw_tokens    INTEGER NOT NULL DEFAULT 0,
            reproducible  INTEGER NOT NULL DEFAULT 0,
            storage       TEXT NOT NULL DEFAULT 'inline',
            path          TEXT NOT NULL DEFAULT '',
            preview       TEXT NOT NULL DEFAULT '',
            content       TEXT NOT NULL DEFAULT '',
            state         TEXT NOT NULL DEFAULT 'live',
            ref_id        TEXT NOT NULL DEFAULT '',
            created_at    TEXT NOT NULL,
            cleared_at    TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_tool_results_session ON session_tool_results(session_id, seq);
        CREATE INDEX IF NOT EXISTS idx_tool_results_hash ON session_tool_results(session_id, content_hash);

        -- 上下文四层压缩 · 会话窗口状态（一会话一行）：真实水位/工具结果占用/摘要后工具计数/
        -- Auto 连续失败计数/最近压缩类型。替代模块内 dict，进程重启不丢；只按 session_id 存取。
        CREATE TABLE IF NOT EXISTS session_context_state (
            session_id              TEXT PRIMARY KEY,
            user_id                 TEXT NOT NULL DEFAULT '',
            ctx_tokens              INTEGER NOT NULL DEFAULT 0,
            tool_result_tokens      INTEGER NOT NULL DEFAULT 0,
            tool_calls_since_summary INTEGER NOT NULL DEFAULT 0,
            auto_fail_streak        INTEGER NOT NULL DEFAULT 0,
            last_compact_kind       TEXT NOT NULL DEFAULT '',
            last_compact_at         TEXT NOT NULL DEFAULT '',
            updated_at              TEXT NOT NULL DEFAULT ''
        );

        -- Tool Routing 调用链分析（工具治理可观测性）：一次工具调用 = 一条记录。
        -- 由 tools.invoke.invoke_tool 在「约束钩子 → 执行」全链路落库，聚合出五项核心指标：
        --   参数合法率(schema_valid) / 任务成功率(success) / 工具 Schema Token(schema_tokens)
        --   / 端到端延迟(latency_ms) / 越权暴露率(permission_ok=0 即越权被拦截)。
        -- status: ok(执行成功) | error(执行失败) | blocked(被调用前约束钩子拦截，未执行)
        CREATE TABLE IF NOT EXISTS tool_routing (
            id            TEXT PRIMARY KEY,
            trace_id      TEXT NOT NULL DEFAULT '',
            session_id    TEXT NOT NULL DEFAULT '',
            user_id       TEXT NOT NULL DEFAULT '',
            tool_name     TEXT NOT NULL,
            namespace     TEXT NOT NULL DEFAULT '',
            routed_by     TEXT NOT NULL DEFAULT '',
            args_json     TEXT NOT NULL DEFAULT '{}',
            risk_level    TEXT NOT NULL DEFAULT 'low',
            schema_valid  INTEGER NOT NULL DEFAULT 1,
            permission_ok INTEGER NOT NULL DEFAULT 1,
            risk_blocked  INTEGER NOT NULL DEFAULT 0,
            rate_limited  INTEGER NOT NULL DEFAULT 0,
            allowed       INTEGER NOT NULL DEFAULT 1,
            blocked_code  TEXT NOT NULL DEFAULT '',
            status        TEXT NOT NULL DEFAULT 'ok',
            success       INTEGER NOT NULL DEFAULT 1,
            schema_tokens INTEGER NOT NULL DEFAULT 0,
            latency_ms    INTEGER NOT NULL DEFAULT 0,
            error         TEXT NOT NULL DEFAULT '',
            created_at    TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tool_routing_created ON tool_routing(created_at);
        CREATE INDEX IF NOT EXISTS idx_tool_routing_tool ON tool_routing(tool_name, created_at);
        CREATE INDEX IF NOT EXISTS idx_tool_routing_trace ON tool_routing(trace_id);

        -- 能力缺口（Capability Gap）：系统无合适工具/能力解决用户问题时留痕（需求5/6）。
        -- scenario 为归一化场景键（如 realtime_weather）；proposed_json 存候选 CLI/URL 方案；
        -- chosen 存用户 HITL 选定的方案 id；status: pending(待选)/executed(已执行)/sedimented(已沉淀)。
        -- 同 scenario 累计次数达阈值即在可观测性提示「沉淀为 skill/工具」（系统可进化性）。
        CREATE TABLE IF NOT EXISTS capability_gaps (
            id            TEXT PRIMARY KEY,
            session_id    TEXT NOT NULL DEFAULT '',
            user_id       TEXT NOT NULL DEFAULT '',
            trace_id      TEXT NOT NULL DEFAULT '',
            query         TEXT NOT NULL DEFAULT '',
            scenario      TEXT NOT NULL DEFAULT '',
            context_json  TEXT NOT NULL DEFAULT '{}',
            proposed_json TEXT NOT NULL DEFAULT '[]',
            chosen        TEXT NOT NULL DEFAULT '',
            status        TEXT NOT NULL DEFAULT 'pending',
            executions    INTEGER NOT NULL DEFAULT 0,
            last_result   TEXT NOT NULL DEFAULT '',
            created_at    TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cap_gaps_created ON capability_gaps(created_at);
        CREATE INDEX IF NOT EXISTS idx_cap_gaps_scenario ON capability_gaps(scenario, created_at);

        -- CI/CD 流水线（运维角色）：一次流水线运行 = 一条 pipeline_run，每个阶段 = 一条 pipeline_stage。
        -- 阶段固定六段：commit(代码提交) → unit_test(单元测试) → eval_regression(评估回归/EDD)
        --   → build_image(构建镜像) → canary(灰度发布) → full(全量上线)。
        -- run.status: running | finished(全部通过) | failed(某阶段失败并阻断) | aborted(人工中止)
        CREATE TABLE IF NOT EXISTS pipeline_runs (
            id            TEXT PRIMARY KEY,
            trigger       TEXT NOT NULL DEFAULT 'manual',
            git_ref       TEXT NOT NULL DEFAULT '',
            status        TEXT NOT NULL DEFAULT 'running',
            current_stage TEXT NOT NULL DEFAULT '',
            edd_score     REAL,
            edd_threshold REAL NOT NULL DEFAULT 0.85,
            summary       TEXT NOT NULL DEFAULT '{}',
            created_by    TEXT NOT NULL DEFAULT '',
            created_by_name TEXT NOT NULL DEFAULT '',
            started_at    TEXT NOT NULL,
            finished_at   TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_pipeline_runs_started ON pipeline_runs(started_at);

        -- stage.status: pending | running | passed | failed | skipped | aborted
        CREATE TABLE IF NOT EXISTS pipeline_stages (
            id          TEXT PRIMARY KEY,
            run_id      TEXT NOT NULL,
            seq         INTEGER NOT NULL,
            name        TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'pending',
            log         TEXT NOT NULL DEFAULT '',
            detail      TEXT NOT NULL DEFAULT '{}',
            started_at  TEXT,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_pipeline_stages_run ON pipeline_stages(run_id, seq);

        -- 流水线全局配置（单行 id='default'）：EDD 阈值/评测集、各阶段开关与自定义命令
        CREATE TABLE IF NOT EXISTS pipeline_settings (
            id              TEXT PRIMARY KEY,
            edd_threshold   REAL NOT NULL DEFAULT 0.85,
            edd_dataset_id  TEXT NOT NULL DEFAULT '',
            run_unit_test   INTEGER NOT NULL DEFAULT 1,
            run_build_image INTEGER NOT NULL DEFAULT 0,
            build_cmd       TEXT NOT NULL DEFAULT '',
            canary_cmd      TEXT NOT NULL DEFAULT '',
            full_cmd        TEXT NOT NULL DEFAULT '',
            updated_at      TEXT NOT NULL
        );

        -- =====================================================================
        -- 模型网关（LLM Local Gateway）：统一上游模型配置与负载、本地密钥分发、
        -- 请求日志与安全审计。参考 WaLiAPI 设计。
        -- =====================================================================

        -- 上游渠道：protocol(openai|anthropic|ollama) + base_url + api_key + 模型清单/映射；
        -- 按 priority(越大越优先) + weight(同级内按权重随机) 选路，失败自动切换其他渠道。
        -- health: healthy(健康) | degraded(连续失败降级) | down(熔断)
        CREATE TABLE IF NOT EXISTS gateway_channels (
            id            TEXT PRIMARY KEY,
            name          TEXT NOT NULL,
            protocol      TEXT NOT NULL DEFAULT 'openai',
            base_url      TEXT NOT NULL DEFAULT '',
            api_key       TEXT NOT NULL DEFAULT '',
            models        TEXT NOT NULL DEFAULT '[]',
            model_mapping TEXT NOT NULL DEFAULT '{}',
            priority      INTEGER NOT NULL DEFAULT 0,
            weight        INTEGER NOT NULL DEFAULT 1,
            enabled       INTEGER NOT NULL DEFAULT 1,
            health        TEXT NOT NULL DEFAULT 'healthy',
            fail_count    INTEGER NOT NULL DEFAULT 0,
            success_count INTEGER NOT NULL DEFAULT 0,
            last_error    TEXT NOT NULL DEFAULT '',
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_gateway_channels_enabled ON gateway_channels(enabled, priority);

        -- 本地访问密钥：为每个下游用户/应用生成独立密钥并设配额，真实上游 Key 不外发。
        -- 仅存 key_hash(sha256) 与 key_prefix(便于识别)，明文只在创建时返回一次。
        CREATE TABLE IF NOT EXISTS gateway_keys (
            id             TEXT PRIMARY KEY,
            name           TEXT NOT NULL,
            key_prefix     TEXT NOT NULL DEFAULT '',
            key_hash       TEXT NOT NULL,
            token_quota    INTEGER NOT NULL DEFAULT 0,
            token_used     INTEGER NOT NULL DEFAULT 0,
            request_quota  INTEGER NOT NULL DEFAULT 0,
            request_count  INTEGER NOT NULL DEFAULT 0,
            allowed_models TEXT NOT NULL DEFAULT '[]',
            enabled        INTEGER NOT NULL DEFAULT 1,
            expires_at     TEXT,
            created_by     TEXT NOT NULL DEFAULT '',
            created_at     TEXT NOT NULL,
            last_used_at   TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_gateway_keys_hash ON gateway_keys(key_hash);

        -- 请求日志与审计：状态码/Token/上游路由/工具调用/请求参数全部入库，
        -- 附带风险明细(risks JSON)、审计动作(audit_action) 与可视化调用链路(trace_steps JSON)。
        -- status: ok | error | blocked；risk_level: none|low|medium|high|critical
        CREATE TABLE IF NOT EXISTS gateway_logs (
            id                TEXT PRIMARY KEY,
            key_id            TEXT NOT NULL DEFAULT '',
            key_name          TEXT NOT NULL DEFAULT '',
            model_requested   TEXT NOT NULL DEFAULT '',
            model_mapped      TEXT NOT NULL DEFAULT '',
            channel_id        TEXT NOT NULL DEFAULT '',
            channel_name      TEXT NOT NULL DEFAULT '',
            upstream_url      TEXT NOT NULL DEFAULT '',
            stream            INTEGER NOT NULL DEFAULT 0,
            status_code       INTEGER NOT NULL DEFAULT 0,
            status            TEXT NOT NULL DEFAULT 'ok',
            prompt_tokens     INTEGER NOT NULL DEFAULT 0,
            completion_tokens INTEGER NOT NULL DEFAULT 0,
            cached_tokens     INTEGER NOT NULL DEFAULT 0,
            total_tokens      INTEGER NOT NULL DEFAULT 0,
            latency_ms        INTEGER NOT NULL DEFAULT 0,
            retries           INTEGER NOT NULL DEFAULT 0,
            tool_calls        TEXT NOT NULL DEFAULT '[]',
            request_body      TEXT NOT NULL DEFAULT '',
            response_preview  TEXT NOT NULL DEFAULT '',
            risk_level        TEXT NOT NULL DEFAULT 'none',
            risk_score        INTEGER NOT NULL DEFAULT 0,
            risks             TEXT NOT NULL DEFAULT '[]',
            audit_action      TEXT NOT NULL DEFAULT '',
            trace_steps       TEXT NOT NULL DEFAULT '[]',
            client_ip         TEXT NOT NULL DEFAULT '',
            error             TEXT NOT NULL DEFAULT '',
            role              TEXT NOT NULL DEFAULT '',
            created_at        TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_gateway_logs_created ON gateway_logs(created_at);
        CREATE INDEX IF NOT EXISTS idx_gateway_logs_key ON gateway_logs(key_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_gateway_logs_risk ON gateway_logs(risk_level, created_at);

        -- 网关全局配置（单行 id='default'）：审计模式/检测开关/内置规则停用/自定义黑白名单/重试
        -- audit_mode: audit(只审计) | warn(警告) | mask(脱敏) | block(阻断)
        CREATE TABLE IF NOT EXISTS gateway_settings (
            id                 TEXT PRIMARY KEY,
            audit_mode         TEXT NOT NULL DEFAULT 'audit',
            unicode_detection  INTEGER NOT NULL DEFAULT 1,
            tool_cmd_detection INTEGER NOT NULL DEFAULT 1,
            outbound_detection INTEGER NOT NULL DEFAULT 1,
            retry_count        INTEGER NOT NULL DEFAULT 2,
            disabled_rules     TEXT NOT NULL DEFAULT '[]',
            blacklist          TEXT NOT NULL DEFAULT '[]',
            whitelist          TEXT NOT NULL DEFAULT '[]',
            log_retention_days INTEGER NOT NULL DEFAULT 30,
            updated_at         TEXT NOT NULL
        );

        -- 模型注册表：网关“最终调用的模型”清单（渠道 models 字段引用本表 key）。
        -- source: standard(手动配置的固定上游模型) | openrouter_free(OpenRouter 免费模型，运行时拉取列表)
        CREATE TABLE IF NOT EXISTS gateway_models (
            id           TEXT PRIMARY KEY,
            key          TEXT NOT NULL,
            display_name TEXT NOT NULL DEFAULT '',
            protocol     TEXT NOT NULL DEFAULT 'openai',
            base_url     TEXT NOT NULL DEFAULT '',
            api_key      TEXT NOT NULL DEFAULT '',
            model_id     TEXT NOT NULL DEFAULT '',
            source       TEXT NOT NULL DEFAULT 'standard',
            enabled      INTEGER NOT NULL DEFAULT 1,
            created_at   TEXT NOT NULL,
            updated_at   TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_gateway_models_key ON gateway_models(key);

        -- 业务流→模型路由：为不同业务角色(chat_answer/assistant/intent_rewrite/...)指定渠道+模型。
        -- 未配置的 role 回退到默认渠道 + 注册表默认模型。
        CREATE TABLE IF NOT EXISTS gateway_role_routes (
            id         TEXT PRIMARY KEY,
            role       TEXT NOT NULL,
            channel_id TEXT NOT NULL DEFAULT '',
            model_key  TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_gateway_role_routes_role ON gateway_role_routes(role);

        -- 上游端点（厂商地址 + 密钥）：一处维护、模型下拉复用；网关出网连接配置的唯一归属。
        -- 渠道不再保存连接配置（存量行仅作兼容回退），密钥·配额页管的是下游访问密钥。
        CREATE TABLE IF NOT EXISTS gateway_upstreams (
            id         TEXT PRIMARY KEY,
            name       TEXT NOT NULL,
            protocol   TEXT NOT NULL DEFAULT 'openai',
            base_url   TEXT NOT NULL DEFAULT '',
            api_key    TEXT NOT NULL DEFAULT '',
            remark     TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    version = 'production_ab_v1'
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
        _migrate(conn)
        from app.core.metric_counters import initialize
        initialize(conn)
        conn.execute("INSERT INTO schema_migrations(version,applied_at) VALUES (?,?)",
                     (version, datetime.now().isoformat()))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='production_ab_v2'").fetchone():
        columns = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")}
        if "interrupted" not in columns:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN interrupted INTEGER NOT NULL DEFAULT 0")
        conn.execute("INSERT INTO schema_migrations VALUES ('production_ab_v2',?)", (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='url_import_v1'").fetchone():
        columns = {r[1] for r in conn.execute("PRAGMA table_info(upload_records)")}
        if "source_metadata" not in columns:
            conn.execute("ALTER TABLE upload_records ADD COLUMN source_metadata TEXT NOT NULL DEFAULT '{}'")
        if "url_import_id" not in columns:
            conn.execute("ALTER TABLE upload_records ADD COLUMN url_import_id TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_record_url_import ON upload_records(url_import_id)")
        conn.execute("INSERT INTO schema_migrations VALUES ('url_import_v1',?)", (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_routing_v1'").fetchone():
        columns = {r[1] for r in conn.execute("PRAGMA table_info(gateway_channels)")}
        # lb_strategy: round_robin|weighted|random|priority（默认 weighted，保留存量 A-Res 行为）
        if "lb_strategy" not in columns:
            conn.execute("ALTER TABLE gateway_channels ADD COLUMN lb_strategy TEXT NOT NULL DEFAULT 'weighted'")
        # is_default: 全局唯一默认渠道（用户未指定渠道时绑定）
        if "is_default" not in columns:
            conn.execute("ALTER TABLE gateway_channels ADD COLUMN is_default INTEGER NOT NULL DEFAULT 0")
        # allowed_users: JSON 用户 id 列表（空=全员可用）
        if "allowed_users" not in columns:
            conn.execute("ALTER TABLE gateway_channels ADD COLUMN allowed_users TEXT NOT NULL DEFAULT '[]'")
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_routing_v1',?)", (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_upstreams_v1'").fetchone():
        conn.execute(
            "CREATE TABLE IF NOT EXISTS gateway_upstreams ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, protocol TEXT NOT NULL DEFAULT 'openai',"
            "base_url TEXT NOT NULL DEFAULT '', api_key TEXT NOT NULL DEFAULT '',"
            "remark TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        mcols = {r[1] for r in conn.execute("PRAGMA table_info(gateway_models)")}
        if "upstream_id" not in mcols:
            conn.execute("ALTER TABLE gateway_models ADD COLUMN upstream_id TEXT NOT NULL DEFAULT ''")
        # 存量回填：模型行旧内联连接配置按 (protocol+base_url+api_key) 归并为上游端点，行内联配置清零
        import uuid as _uuid
        seen: dict = {}
        legacy = conn.execute(
            "SELECT id, protocol, base_url, api_key FROM gateway_models WHERE base_url <> ''").fetchall()
        for r in legacy:
            sig = ((r[1] or "openai"), (r[2] or "").rstrip("/"), r[3] or "")
            if sig not in seen:
                uid = str(_uuid.uuid4())
                host = sig[1].split("//")[-1].split("/")[0] or "upstream"
                conn.execute(
                    "INSERT INTO gateway_upstreams (id, name, protocol, base_url, api_key, remark,"
                    " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    (uid, host, sig[0], sig[1], sig[2], "存量模型配置自动归并",
                     datetime.now().isoformat(), datetime.now().isoformat()),
                )
                seen[sig] = uid
            conn.execute(
                "UPDATE gateway_models SET upstream_id=?, protocol='openai', base_url='', api_key=''"
                " WHERE id=?",
                (seen[sig], r[0]),
            )
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_upstreams_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_upstreams_v2'").fetchone():
        # 归并遗留内联 Key：未绑端点但自带内联 Key 的 openrouter_free 模型归并为上游端点（官方地址），
        # 连接配置完全收敛到上游端点，模型界面仅下拉绑定（否则遗留 Key 可见但无处修改）
        import uuid as _uuid2
        seen2: dict = {}
        legacy2 = conn.execute(
            "SELECT id, api_key FROM gateway_models WHERE upstream_id='' AND api_key <> ''"
            " AND source='openrouter_free'").fetchall()
        for r in legacy2:
            key = r[1] or ""
            if key not in seen2:
                uid = str(_uuid2.uuid4())
                conn.execute(
                    "INSERT INTO gateway_upstreams (id, name, protocol, base_url, api_key, remark,"
                    " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    (uid, f"openrouter.ai（legacy 密钥 {key[-4:]}）", "openai",
                     "https://openrouter.ai/api/v1", key, "遗留模型内联 Key 自动归并",
                     datetime.now().isoformat(), datetime.now().isoformat()),
                )
                seen2[key] = uid
            conn.execute("UPDATE gateway_models SET upstream_id=?, api_key='' WHERE id=?",
                         (seen2[key], r[0]))
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_upstreams_v2',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_rules_v1'").fetchone():
        # ---- 上游管理（璇玑式）：上游自身持有模型清单/成本层级/权重/健康度/延迟 ----
        import json as _json
        import uuid as _uuid3
        now = datetime.now().isoformat()
        ucols = {r[1] for r in conn.execute("PRAGMA table_info(gateway_upstreams)")}
        for col, ddl in (
                ("tier", "TEXT NOT NULL DEFAULT 'paid'"),
                ("models", "TEXT NOT NULL DEFAULT '[]'"),
                ("weight", "INTEGER NOT NULL DEFAULT 100"),
                ("enabled", "INTEGER NOT NULL DEFAULT 1"),
                ("health", "TEXT NOT NULL DEFAULT 'healthy'"),
                ("fail_count", "INTEGER NOT NULL DEFAULT 0"),
                ("success_count", "INTEGER NOT NULL DEFAULT 0"),
                ("last_error", "TEXT NOT NULL DEFAULT ''"),
                ("latency_ms", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in ucols:
                conn.execute(f"ALTER TABLE gateway_upstreams ADD COLUMN {col} {ddl}")
        # 存量回填：注册表模型并入其上游（模型清单/成本层级），注册表随后退役
        for u in conn.execute("SELECT id FROM gateway_upstreams").fetchall():
            rows = conn.execute(
                "SELECT model_id, key, source FROM gateway_models WHERE upstream_id=?",
                (u[0],)).fetchall()
            if rows:
                names = [r[0] or r[1] for r in rows]
                tier = "free" if any(r[2] == "openrouter_free" for r in rows) else "paid"
                conn.execute("UPDATE gateway_upstreams SET models=?, tier=? WHERE id=?",
                             (_json.dumps(names, ensure_ascii=False), tier, u[0]))
        orphans = conn.execute(
            "SELECT model_id, key FROM gateway_models WHERE upstream_id=''").fetchall()
        if orphans:
            conn.execute(
                "INSERT INTO gateway_upstreams (id, name, protocol, base_url, api_key, remark,"
                " tier, models, weight, enabled, health, fail_count, success_count, last_error,"
                " latency_ms, created_at, updated_at)"
                " VALUES (?,?,?,?,?,'注册表未绑模型自动归并','free',?,100,1,'healthy',0,0,'',0,?,?)",
                (str(_uuid3.uuid4()), "openrouter-free（系统回退）", "openai", "", "",
                 _json.dumps([r[0] or r[1] for r in orphans], ensure_ascii=False), now, now))
        # ---- 路由规则：模型模式（支持通配符）→ 上游列表 + 负载均衡策略 ----
        conn.execute(
            "CREATE TABLE IF NOT EXISTS gateway_rules ("
            "id TEXT PRIMARY KEY, model_pattern TEXT NOT NULL,"
            " upstreams TEXT NOT NULL DEFAULT '[]', lb_strategy TEXT NOT NULL DEFAULT 'weighted',"
            " priority INTEGER NOT NULL DEFAULT 0, is_default INTEGER NOT NULL DEFAULT 0,"
            " allowed_users TEXT NOT NULL DEFAULT '[]', enabled INTEGER NOT NULL DEFAULT 1,"
            " created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
        all_ups = [r[0] for r in conn.execute("SELECT id FROM gateway_upstreams").fetchall()]
        up_by_model = {}
        for r in conn.execute("SELECT key, model_id, upstream_id FROM gateway_models").fetchall():
            up_by_model[r[0]] = r[2]
            if r[1]:
                up_by_model[r[1]] = r[2]
        ch_map = {}
        for ch in conn.execute(
                "SELECT id, models, model_mapping, lb_strategy, priority, is_default,"
                " allowed_users, enabled FROM gateway_channels").fetchall():
            patterns = [str(m) for m in (_json.loads(ch[1] or "[]") or [])]
            patterns += [str(k) for k in (_json.loads(ch[2] or "{}") or {})]
            patterns = list(dict.fromkeys(patterns))
            if not patterns:
                patterns = ["*"]
            first = ""
            for p in patterns:
                ups = [up_by_model[p]] if (p != "*" and up_by_model.get(p)) else list(all_ups)
                if not ups:
                    continue
                rid = str(_uuid3.uuid4())
                conn.execute(
                    "INSERT INTO gateway_rules (id, model_pattern, upstreams, lb_strategy,"
                    " priority, is_default, allowed_users, enabled, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (rid, p, _json.dumps(ups, ensure_ascii=False), ch[3] or "weighted",
                     int(ch[4] or 0), int(ch[5] or 0), ch[6] or "[]", int(ch[7] or 0), now, now))
                first = first or rid
            if ch[0]:
                ch_map[ch[0]] = first
        if not conn.execute("SELECT COUNT(*) FROM gateway_rules").fetchone()[0] and all_ups:
            # 无存量渠道时种子默认兜底规则，保证迁移后网关即可用
            conn.execute(
                "INSERT INTO gateway_rules (id, model_pattern, upstreams, lb_strategy, priority,"
                " is_default, allowed_users, enabled, created_at, updated_at)"
                " VALUES (?,'*',?,'weighted',0,1,'[]',1,?,?)",
                (str(_uuid3.uuid4()), _json.dumps(all_ups, ensure_ascii=False), now, now))
        # ---- 业务路由：channel_id→rule_id、model_key→model_name（值同步映射） ----
        rcols = {r[1] for r in conn.execute("PRAGMA table_info(gateway_role_routes)")}
        if "channel_id" in rcols:
            conn.execute("ALTER TABLE gateway_role_routes RENAME COLUMN channel_id TO rule_id")
        if "model_key" in rcols:
            conn.execute("ALTER TABLE gateway_role_routes RENAME COLUMN model_key TO model_name")
        for rt in conn.execute("SELECT role, rule_id, model_name FROM gateway_role_routes").fetchall():
            mrow = conn.execute("SELECT model_id FROM gateway_models WHERE key=?", (rt[2],)).fetchone() \
                if rt[2] else None
            conn.execute("UPDATE gateway_role_routes SET rule_id=?, model_name=? WHERE role=?",
                         (ch_map.get(rt[1], ""), (mrow[0] if mrow else rt[2]), rt[0]))
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_rules_v1',?)", (now,))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_settings_v2'").fetchone():
        # 网关默认模型（业务路由未指定模型名时的兜底模型）+ 系统内部出网密钥明文
        # （系统各模块经网关 /v1 出网所用，本地信任边界内保存，与上游 api_key 同级）
        scols = {r[1] for r in conn.execute("PRAGMA table_info(gateway_settings)")}
        if "default_model" not in scols:
            conn.execute("ALTER TABLE gateway_settings ADD COLUMN default_model TEXT NOT NULL DEFAULT ''")
        if "internal_key" not in scols:
            conn.execute("ALTER TABLE gateway_settings ADD COLUMN internal_key TEXT NOT NULL DEFAULT ''")
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_settings_v2',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_logs_v2'").fetchone():
        # 业务场景（role）：审计页展示链路发起方（记忆抽取/意图改写/聊天回答…）
        lcols = {r[1] for r in conn.execute("PRAGMA table_info(gateway_logs)")}
        if "role" not in lcols:
            conn.execute("ALTER TABLE gateway_logs ADD COLUMN role TEXT NOT NULL DEFAULT ''")
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_logs_v2',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_upstream_category_v1'").fetchone():
        # 上游分类：llm(默认) | ocr | embedding | rerank。多模态上游（OCR/Embedding/ReRank）
        # 收纳进网关后，业务路由按 role→category 过滤候选上游，防 LLM 规则误选 embedding 上游。
        uccols = {r[1] for r in conn.execute("PRAGMA table_info(gateway_upstreams)")}
        if "category" not in uccols:
            conn.execute("ALTER TABLE gateway_upstreams ADD COLUMN category TEXT NOT NULL DEFAULT 'llm'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_gateway_upstreams_category"
                     " ON gateway_upstreams(category)")
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_upstream_category_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='ctx_session_v1'").fetchone():
        # trace 关联对话窗口：agent_traces 增加 session_id，使上下文构成可按会话聚合
        # （聊天页「上下文用量」缩略图/弹层的数据源）；存量 trace 空值=未关联。
        tcols = {r[1] for r in conn.execute("PRAGMA table_info(agent_traces)")}
        if "session_id" not in tcols:
            conn.execute("ALTER TABLE agent_traces ADD COLUMN session_id TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_traces_session"
                     " ON agent_traces(session_id, started_at)")
        conn.execute("INSERT INTO schema_migrations VALUES ('ctx_session_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='ingest_dedup_v1'").fetchone():
        # 重复入库校验：来源指纹表（文件=内容 sha256，链接=规范化 URL sha256）。
        # UNIQUE(fingerprint, kb_id)：同一知识库内相同来源只入库一次，入口即拦截；
        # 跨知识库仍可分别入库（同一份公共资料归入不同主题库是合法场景）。
        # record_id 关联 upload_records，来源删除时据此注销，保证删除后可重新入库。
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ingest_fingerprints (
                id          TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                kind        TEXT NOT NULL DEFAULT 'file',
                kb_id       TEXT NOT NULL DEFAULT '',
                source_type TEXT NOT NULL DEFAULT '',
                title       TEXT NOT NULL DEFAULT '',
                owner_id    TEXT NOT NULL DEFAULT '',
                record_id   TEXT NOT NULL DEFAULT '',
                source_ref  TEXT NOT NULL DEFAULT '',
                created_at  TEXT NOT NULL
            );
            """
        )
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_ingest_fp_kb"
                     " ON ingest_fingerprints(fingerprint, kb_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ingest_fp_record"
                     " ON ingest_fingerprints(record_id)")
        conn.execute("INSERT INTO schema_migrations VALUES ('ingest_dedup_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='wiki_topic_digest_v1'").fetchone():
        # 对话/检索历史沉淀（llm-wiki 路径A）：记录已从高频主题综合出的私人 digest 词条，
        # UNIQUE(user_id, topic_hash) 防止同一用户的同一主题被重复编译；hits 记录沉淀时命中次数，
        # page_id 关联 wiki_pages，词条删除后可据 topic_hash 清理或允许重新沉淀。
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wiki_topic_digest_log (
                id         TEXT PRIMARY KEY,
                user_id    TEXT NOT NULL,
                topic      TEXT NOT NULL,
                topic_hash TEXT NOT NULL,
                page_id    TEXT NOT NULL DEFAULT '',
                hits       INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_topic_digest_user_hash"
                     " ON wiki_topic_digest_log(user_id, topic_hash)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_topic_digest_page"
                     " ON wiki_topic_digest_log(page_id)")
        conn.execute("INSERT INTO schema_migrations VALUES ('wiki_topic_digest_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='semantic_cache_v1'").fetchone():
        # 主问答语义缓存：按用户存储历史问答的问题向量，相似问题命中时直接回复缓存内容、
        # 绕过检索/生成。embedding 以 JSON 数组存（per-user 条目量小，内存余弦匹配即可）；
        # UNIQUE(user_id, question_norm) 避免同一用户重复归一化问题重复入库。
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS semantic_cache (
                id             TEXT PRIMARY KEY,
                user_id        TEXT NOT NULL,
                question       TEXT NOT NULL,
                question_norm  TEXT NOT NULL,
                answer         TEXT NOT NULL,
                sources        TEXT NOT NULL DEFAULT '[]',
                embedding      TEXT NOT NULL DEFAULT '[]',
                hit_count      INTEGER NOT NULL DEFAULT 0,
                scope          TEXT NOT NULL DEFAULT 'personal',
                is_realtime    INTEGER NOT NULL DEFAULT 0,
                expires_at     TEXT NOT NULL DEFAULT '',
                created_at     TEXT NOT NULL,
                last_used_at   TEXT NOT NULL
            );
            """
        )
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_semantic_cache_user_norm"
                     " ON semantic_cache(user_id, question_norm)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_semantic_cache_user_used"
                     " ON semantic_cache(user_id, last_used_at)")
        conn.execute("INSERT INTO schema_migrations VALUES ('semantic_cache_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='semantic_cache_v2'").fetchone():
        # 语义缓存整改（需求1/2）：增加「公共/个人」域、「实时/非实时」标签与阶梯过期时间。
        # scope='public' 的条目以哨兵 user_id='__public__' 存储 → 全体用户共享复用；
        # scope='personal' 仍按真实 user_id 隔离。expires_at 为空串=旧数据不过期（向后兼容），
        # 新写入按「实时 2h / 非实时冷3天·常命中7天·热点30天」阶梯计算并落 expires_at。
        scols = {r[1] for r in conn.execute("PRAGMA table_info(semantic_cache)")}
        if "scope" not in scols:
            conn.execute("ALTER TABLE semantic_cache ADD COLUMN scope TEXT NOT NULL DEFAULT 'personal'")
        if "is_realtime" not in scols:
            conn.execute("ALTER TABLE semantic_cache ADD COLUMN is_realtime INTEGER NOT NULL DEFAULT 0")
        if "expires_at" not in scols:
            conn.execute("ALTER TABLE semantic_cache ADD COLUMN expires_at TEXT NOT NULL DEFAULT ''")
        # 公共域按 question_norm 全局去重、按 scope 检索的辅助索引
        conn.execute("CREATE INDEX IF NOT EXISTS idx_semantic_cache_scope"
                     " ON semantic_cache(scope, last_used_at)")
        conn.execute("INSERT INTO schema_migrations VALUES ('semantic_cache_v2',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='prompt_skill_eval_v1'").fetchone():
        # Prompt/Skill 评测与上线：
        # - prompt_versions：系统提示词版本库，status=published 的版本被 chat 主流程实际采用（「上线」落地）；
        #   同一时刻至多一个 published，发布新版本时旧 published 归档为 archived。
        # - prompt_skill_evals：一次评测 = 一行，target_type=prompt|skill；沉淀静态断言(assertions)、
        #   Rubric 多维打分(rubric)、可选 A/B 行为对比(ab)、LLM 优化建议(suggestion)与上线状态。
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS prompt_versions (
                id          TEXT PRIMARY KEY,
                name        TEXT NOT NULL DEFAULT '',
                content     TEXT NOT NULL,
                status      TEXT NOT NULL DEFAULT 'draft',
                note        TEXT NOT NULL DEFAULT '',
                created_by  TEXT NOT NULL DEFAULT '',
                created_at  TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_prompt_versions_status"
                     " ON prompt_versions(status, updated_at)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS prompt_skill_evals (
                id            TEXT PRIMARY KEY,
                target_type   TEXT NOT NULL,
                target_id     TEXT NOT NULL DEFAULT '',
                target_name   TEXT NOT NULL DEFAULT '',
                owner_id      TEXT NOT NULL DEFAULT '',
                status        TEXT NOT NULL DEFAULT 'running',
                baseline_text TEXT NOT NULL DEFAULT '',
                assertions    TEXT NOT NULL DEFAULT '[]',
                rubric        TEXT NOT NULL DEFAULT '{}',
                overall_score REAL,
                suggestion    TEXT NOT NULL DEFAULT '{}',
                ab            TEXT NOT NULL DEFAULT '{}',
                published     INTEGER NOT NULL DEFAULT 0,
                error         TEXT NOT NULL DEFAULT '',
                created_by    TEXT NOT NULL DEFAULT '',
                created_at    TEXT NOT NULL,
                finished_at   TEXT
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_prompt_skill_evals_target"
                     " ON prompt_skill_evals(target_type, target_id, created_at)")
        conn.execute("INSERT INTO schema_migrations VALUES ('prompt_skill_eval_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_keys_v2'").fetchone():
        # 密钥体系分层：key_type=internal(系统内部调用)|public(公共密钥)|user(用户密钥)。
        # - 公共密钥：全体未分配用户密钥的用户共用，按「每用户」设每日 Token/请求限额
        #   （daily_token_limit/daily_request_limit）与每分钟流控（rate_per_minute）；
        # - 用户密钥：bound_users JSON 强制绑定 1..n 个用户，沿用 token_quota/request_quota
        #   总配额并可设每分钟流控；
        # - gateway_key_usage：按 (key_id, user_id, day) 计量，供公共密钥每日限额与
        #   用户「我的配额」展示；gateway_settings.outbound_keys 保存 {key_id: 明文}
        #   映射（本地信任边界），系统出网时按用户解析自动携带。
        kcols = {r[1] for r in conn.execute("PRAGMA table_info(gateway_keys)")}
        if "key_type" not in kcols:
            conn.execute("ALTER TABLE gateway_keys ADD COLUMN key_type TEXT NOT NULL DEFAULT 'user'")
        if "bound_users" not in kcols:
            conn.execute("ALTER TABLE gateway_keys ADD COLUMN bound_users TEXT NOT NULL DEFAULT '[]'")
        if "daily_token_limit" not in kcols:
            conn.execute("ALTER TABLE gateway_keys ADD COLUMN daily_token_limit INTEGER NOT NULL DEFAULT 0")
        if "daily_request_limit" not in kcols:
            conn.execute("ALTER TABLE gateway_keys ADD COLUMN daily_request_limit INTEGER NOT NULL DEFAULT 0")
        if "rate_per_minute" not in kcols:
            conn.execute("ALTER TABLE gateway_keys ADD COLUMN rate_per_minute INTEGER NOT NULL DEFAULT 0")
        # 存量「系统内部调用」密钥行归为 internal
        conn.execute("UPDATE gateway_keys SET key_type='internal' WHERE name='系统内部调用'")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS gateway_key_usage (
                key_id     TEXT NOT NULL,
                user_id    TEXT NOT NULL DEFAULT '',
                day        TEXT NOT NULL,
                tokens     INTEGER NOT NULL DEFAULT 0,
                requests   INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (key_id, user_id, day)
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_gateway_key_usage_user"
                     " ON gateway_key_usage(user_id, day)")
        scols2 = {r[1] for r in conn.execute("PRAGMA table_info(gateway_settings)")}
        if "outbound_keys" not in scols2:
            conn.execute("ALTER TABLE gateway_settings ADD COLUMN outbound_keys TEXT NOT NULL DEFAULT '{}'")
        if "security_alert_min_severity" not in scols2:
            conn.execute("ALTER TABLE gateway_settings ADD COLUMN security_alert_min_severity"
                         " TEXT NOT NULL DEFAULT 'medium'")
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_keys_v2',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_rules_pb_v1'").fetchone():
        # 主备路由策略：lb_strategy=primary_backup 时，primary_upstream 为主路由，
        # upstreams 列表中其余为备路由；主路由连续失败达 failover_threshold 次
        # （gateway_upstreams.fail_count）后，网关自动把后续请求切换到备用路由。
        rcols = {r[1] for r in conn.execute("PRAGMA table_info(gateway_rules)")}
        if "primary_upstream" not in rcols:
            conn.execute("ALTER TABLE gateway_rules ADD COLUMN primary_upstream TEXT NOT NULL DEFAULT ''")
        if "failover_threshold" not in rcols:
            conn.execute("ALTER TABLE gateway_rules ADD COLUMN failover_threshold INTEGER NOT NULL DEFAULT 3")
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_rules_pb_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_security_events_v1'").fetchone():
        # 安全审计风险事件闭环：代理链路命中风险即落一条事件（关联 gateway_logs），
        # 安全审计中心轮询未确认事件弹窗告警；处理策略建议由模型生成（suggestion），
        # 运维处理后记录 status/resolution/resolved_by/resolved_at/resolved_note 留痕。
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS gateway_security_events (
                id           TEXT PRIMARY KEY,
                log_id       TEXT NOT NULL DEFAULT '',
                created_at   TEXT NOT NULL,
                client_ip    TEXT NOT NULL DEFAULT '',
                user_id      TEXT NOT NULL DEFAULT '',
                role         TEXT NOT NULL DEFAULT '',
                model        TEXT NOT NULL DEFAULT '',
                key_name     TEXT NOT NULL DEFAULT '',
                risk_level   TEXT NOT NULL DEFAULT 'none',
                risk_score   INTEGER NOT NULL DEFAULT 0,
                findings     TEXT NOT NULL DEFAULT '[]',
                audit_action TEXT NOT NULL DEFAULT '',
                status       TEXT NOT NULL DEFAULT 'pending',
                acked        INTEGER NOT NULL DEFAULT 0,
                suggestion   TEXT NOT NULL DEFAULT '',
                suggested_at TEXT NOT NULL DEFAULT '',
                resolution   TEXT NOT NULL DEFAULT '',
                resolved_by  TEXT NOT NULL DEFAULT '',
                resolved_at  TEXT NOT NULL DEFAULT '',
                resolved_note TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_gateway_sec_events_status"
                     " ON gateway_security_events(status, created_at)")
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_security_events_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='kb_graph_vectors_v1'").fetchone():
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kb_graph_vectors (
                kb_id      TEXT NOT NULL,
                node_id    TEXT NOT NULL,
                text_hash  TEXT NOT NULL DEFAULT '',
                vec        TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (kb_id, node_id)
            );
            """
        )
        gcols = {r[1] for r in conn.execute("PRAGMA table_info(capability_gaps)")}
        if "followup_text" not in gcols:
            conn.execute("ALTER TABLE capability_gaps ADD COLUMN followup_text TEXT NOT NULL DEFAULT ''")
        conn.execute("INSERT INTO schema_migrations VALUES ('kb_graph_vectors_v1',?)",
                     (datetime.now().isoformat(),))

    # 技能公共/个人可见性（沉淀建议同意后编辑归属）；存量默认 personal。
    # 独立版本门控：production_ab_v1 早已应用，_migrate 不再对存量库执行，故须单独补列。
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='skill_visibility_v1'").fetchone():
        skill_cols = {r[1] for r in conn.execute("PRAGMA table_info(user_skills)")}
        if "visibility" not in skill_cols:
            conn.execute("ALTER TABLE user_skills ADD COLUMN visibility TEXT NOT NULL DEFAULT 'personal'")
            logger.info("user_skills 补加列: visibility")
        conn.execute("INSERT INTO schema_migrations VALUES ('skill_visibility_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='agent_process_v1'").fetchone():
        # Agent 过程快照（plan/thoughts/tools）随助手消息落库，刷新后灰色过程区可回看。
        # 独立版本门控：production_ab_v1 早已应用，_migrate 不再对存量库执行，故须单独补列。
        msg_cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")}
        if "agent_process" not in msg_cols:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN agent_process TEXT NOT NULL DEFAULT ''")
            logger.info("chat_messages 补加列: agent_process")
        conn.execute("INSERT INTO schema_migrations VALUES ('agent_process_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='prefix_cache_v1'").fetchone():
        # 前缀缓存可观测：agent_spans / gateway_logs 补 cached_tokens（上游命中前缀缓存的
        # prompt token 数，OpenAI prompt_tokens_details.cached_tokens / Anthropic cache_read_input_tokens），
        # 用于量化 Prompt 分区整改的缓存命中收益；存量行默认 0。
        for table in ("agent_spans", "gateway_logs"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if "cached_tokens" not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN cached_tokens INTEGER NOT NULL DEFAULT 0")
                logger.info("%s 补加列: cached_tokens", table)
        conn.execute("INSERT INTO schema_migrations VALUES ('prefix_cache_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='history_budget_v1'").fetchone():
        # 历史窗口预算整改：chat_messages 补 is_realtime（写时打标，读时投影对实时类
        # 答案下一轮即衰减，不等空闲衰减）；存量行默认 0（不衰减，优雅降级）。
        cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")}
        if "is_realtime" not in cols:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN is_realtime INTEGER NOT NULL DEFAULT 0")
            logger.info("chat_messages 补加列: is_realtime")
        conn.execute("INSERT INTO schema_migrations VALUES ('history_budget_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='pending_ingest_v1'").fetchone():
        # 后台入库：phase 区分解析/入库两阶段错误；ingest_kb_id/ingest_title 落库
        # 入库参数，重启后 recover 可按行恢复后台入库，不丢任务。
        cols = {r[1] for r in conn.execute("PRAGMA table_info(pending_uploads)")}
        if "phase" not in cols:
            conn.execute("ALTER TABLE pending_uploads ADD COLUMN phase TEXT NOT NULL DEFAULT 'parse'")
        if "ingest_kb_id" not in cols:
            conn.execute("ALTER TABLE pending_uploads ADD COLUMN ingest_kb_id TEXT NOT NULL DEFAULT ''")
        if "ingest_title" not in cols:
            conn.execute("ALTER TABLE pending_uploads ADD COLUMN ingest_title TEXT NOT NULL DEFAULT ''")
        conn.execute("INSERT INTO schema_migrations VALUES ('pending_ingest_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='memory_five_layer_v1'").fetchone():
        # 五层记忆架构（借鉴 Claude Code）：L1 用户指令表、L4 Agent 分域记忆表；
        # L2 用户记忆补置信度列（查重命中递增，召回评分因子）；
        # L3 会话摘要补用户编辑标记（编辑过的会话笔记不被自动压缩覆盖）。
        conn.execute(
            "CREATE TABLE IF NOT EXISTS user_instructions ("
            "id TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE,"
            " content TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS agent_memories ("
            "id TEXT PRIMARY KEY, user_id TEXT NOT NULL, agent_key TEXT NOT NULL,"
            " memory_type TEXT NOT NULL DEFAULT 'fact', content TEXT NOT NULL,"
            " keywords TEXT NOT NULL DEFAULT '[]', importance REAL NOT NULL DEFAULT 0.5,"
            " confidence REAL NOT NULL DEFAULT 1, source_session_id TEXT NOT NULL DEFAULT '',"
            " created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_used_at TEXT)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_memories_scope"
                     " ON agent_memories(user_id, agent_key, updated_at)")
        mem_cols = {r[1] for r in conn.execute("PRAGMA table_info(user_memories)")}
        if "confidence" not in mem_cols:
            conn.execute("ALTER TABLE user_memories ADD COLUMN confidence REAL NOT NULL DEFAULT 1")
            logger.info("user_memories 补加列: confidence")
        sum_cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_session_summaries)")}
        if "edited_by_user" not in sum_cols:
            conn.execute("ALTER TABLE chat_session_summaries ADD COLUMN edited_by_user INTEGER NOT NULL DEFAULT 0")
            logger.info("chat_session_summaries 补加列: edited_by_user")
        conn.execute("INSERT INTO schema_migrations VALUES ('memory_five_layer_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='obs_deepeval_v1'").fetchone():
        # 可观测性 × DeepEval 整合整改：
        # - obs_alerts：质量/性能告警事件（后台实时分析引擎产出，含归因证据与原因分析/优化建议）；
        # - semantic_cache_events：语义缓存命中/未命中事件埋点（命中率/时延/Token 对比/节省量口径）；
        # - online_eval_results：在线采样评测结果（线上真实问答抽样跑 DeepEval 风格指标）；
        # - eval_results 补 hallucination/geval 列；eval_evaluators 补 metrics 配置列（空=默认 Ragas 四指标）。
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS obs_alerts (
                id          TEXT PRIMARY KEY,
                type        TEXT NOT NULL,
                metric      TEXT NOT NULL,
                severity    TEXT NOT NULL DEFAULT 'warning',
                status      TEXT NOT NULL DEFAULT 'open',
                fingerprint TEXT NOT NULL,
                value       REAL NOT NULL DEFAULT 0,
                threshold   REAL NOT NULL DEFAULT 0,
                window      TEXT NOT NULL DEFAULT '',
                evidence    TEXT NOT NULL DEFAULT '{}',
                analysis    TEXT NOT NULL DEFAULT '{}',
                analyzed_at TEXT NOT NULL DEFAULT '',
                created_at  TEXT NOT NULL,
                acked_at    TEXT NOT NULL DEFAULT '',
                resolved_at TEXT NOT NULL DEFAULT '',
                resolved_by TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_obs_alerts_status"
                     " ON obs_alerts(status, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_obs_alerts_fp"
                     " ON obs_alerts(fingerprint, status)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS semantic_cache_events (
                id           TEXT PRIMARY KEY,
                created_at   TEXT NOT NULL,
                user_id      TEXT NOT NULL DEFAULT '',
                scope        TEXT NOT NULL DEFAULT 'personal',
                hit          INTEGER NOT NULL DEFAULT 0,
                entry_id     TEXT NOT NULL DEFAULT '',
                score        REAL NOT NULL DEFAULT 0,
                latency_ms   INTEGER NOT NULL DEFAULT 0,
                est_tokens   INTEGER NOT NULL DEFAULT 0,
                saved_tokens INTEGER NOT NULL DEFAULT 0,
                question     TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sc_events_created"
                     " ON semantic_cache_events(created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sc_events_hit"
                     " ON semantic_cache_events(hit, created_at)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS online_eval_results (
                id             TEXT PRIMARY KEY,
                created_at     TEXT NOT NULL,
                session_id     TEXT NOT NULL DEFAULT '',
                message_id     TEXT NOT NULL DEFAULT '',
                user_id        TEXT NOT NULL DEFAULT '',
                question       TEXT NOT NULL DEFAULT '',
                answer         TEXT NOT NULL DEFAULT '',
                context_chars  INTEGER NOT NULL DEFAULT 0,
                faithfulness   REAL,
                geval_score    REAL,
                geval_reason   TEXT NOT NULL DEFAULT '',
                metric_details TEXT NOT NULL DEFAULT '{}',
                status         TEXT NOT NULL DEFAULT 'ok',
                error          TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_online_eval_created"
                     " ON online_eval_results(created_at)")
        eval_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_results)")}
        for col, ddl in (
            ("hallucination", "REAL"),
            ("geval_score", "REAL"),
            ("geval_reason", "TEXT NOT NULL DEFAULT ''"),
        ):
            if col not in eval_cols:
                conn.execute(f"ALTER TABLE eval_results ADD COLUMN {col} {ddl}")
        ev_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_evaluators)")}
        if "metrics" not in ev_cols:
            conn.execute("ALTER TABLE eval_evaluators ADD COLUMN metrics TEXT NOT NULL DEFAULT ''")
        conn.execute("INSERT INTO schema_migrations VALUES ('obs_deepeval_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='eval_upgrade_v1'").fetchone():
        # 评测体系升级（RAG 离线/在线 + BadCase 闭环 + Agent 评测框架）：
        # - eval_datasets.kind 区分 rag|agent；eval_cases 补期望工具序列/期望结果/来源；
        # - eval_evaluators.hit_k 为 Hit@K 的 K 参数；eval_results 补排名指标 hit_at_k/mrr/first_hit_rank；
        # - eval_case_candidates：测试集构建候选池（LLM 基于知识库生成/日志挖掘 → 人工审核入集）；
        # - bad_cases：BadCase 分析框架（多源收集/确定性分类/转用例复现闭环）；
        # - agent_eval_runs/agent_eval_results：离线 Agent 轨迹评测（真实运行 Agent 产出 trace 后评分）；
        # - agent_online_evals：在线 trace 采样评测（无参考 Agent 指标）。
        ds_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_datasets)")}
        if "kind" not in ds_cols:
            conn.execute("ALTER TABLE eval_datasets ADD COLUMN kind TEXT NOT NULL DEFAULT 'rag'")
        case_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_cases)")}
        for col, ddl in (
            ("expected_tools", "TEXT NOT NULL DEFAULT '[]'"),
            ("expected_outcome", "TEXT NOT NULL DEFAULT ''"),
            ("origin", "TEXT NOT NULL DEFAULT 'manual'"),
        ):
            if col not in case_cols:
                conn.execute(f"ALTER TABLE eval_cases ADD COLUMN {col} {ddl}")
        ev_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_evaluators)")}
        if "hit_k" not in ev_cols:
            conn.execute("ALTER TABLE eval_evaluators ADD COLUMN hit_k INTEGER NOT NULL DEFAULT 5")
        res_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_results)")}
        for col, ddl in (
            ("hit_at_k", "INTEGER NOT NULL DEFAULT 0"),
            ("mrr", "REAL"),
            ("first_hit_rank", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in res_cols:
                conn.execute(f"ALTER TABLE eval_results ADD COLUMN {col} {ddl}")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS eval_case_candidates (
                id                TEXT PRIMARY KEY,
                dataset_id        TEXT NOT NULL,
                kb_id             TEXT NOT NULL DEFAULT '',
                origin            TEXT NOT NULL DEFAULT 'llm_gen',
                question          TEXT NOT NULL,
                reference_answer  TEXT NOT NULL DEFAULT '',
                expected_keywords TEXT NOT NULL DEFAULT '[]',
                expected_source   TEXT NOT NULL DEFAULT '',
                source_ref        TEXT NOT NULL DEFAULT '{}',
                status            TEXT NOT NULL DEFAULT 'pending',
                review_note       TEXT NOT NULL DEFAULT '',
                created_by        TEXT NOT NULL DEFAULT '',
                created_at        TEXT NOT NULL,
                reviewed_at       TEXT NOT NULL DEFAULT '',
                reviewed_by       TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_eval_candidates_ds"
                     " ON eval_case_candidates(dataset_id, status, created_at)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bad_cases (
                id          TEXT PRIMARY KEY,
                created_at  TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_id   TEXT NOT NULL UNIQUE,
                run_id      TEXT NOT NULL DEFAULT '',
                session_id  TEXT NOT NULL DEFAULT '',
                message_id  TEXT NOT NULL DEFAULT '',
                question    TEXT NOT NULL DEFAULT '',
                answer      TEXT NOT NULL DEFAULT '',
                contexts    TEXT NOT NULL DEFAULT '[]',
                metrics     TEXT NOT NULL DEFAULT '{}',
                category    TEXT NOT NULL DEFAULT 'low_quality',
                analysis    TEXT NOT NULL DEFAULT '{}',
                status      TEXT NOT NULL DEFAULT 'open',
                case_id     TEXT NOT NULL DEFAULT '',
                repro_run_id TEXT NOT NULL DEFAULT '',
                note        TEXT NOT NULL DEFAULT '',
                resolved_at TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_bad_cases_status"
                     " ON bad_cases(status, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_bad_cases_category"
                     " ON bad_cases(category, created_at)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_eval_runs (
                id          TEXT PRIMARY KEY,
                dataset_id  TEXT NOT NULL,
                status      TEXT NOT NULL DEFAULT 'running',
                summary     TEXT NOT NULL DEFAULT '{}',
                created_by  TEXT NOT NULL DEFAULT '',
                started_at  TEXT NOT NULL,
                finished_at TEXT
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_eval_runs_ds"
                     " ON agent_eval_runs(dataset_id, started_at)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_eval_results (
                id                 TEXT PRIMARY KEY,
                run_id             TEXT NOT NULL,
                case_id            TEXT NOT NULL,
                question           TEXT NOT NULL DEFAULT '',
                trace_id           TEXT NOT NULL DEFAULT '',
                answer             TEXT NOT NULL DEFAULT '',
                tools_called       TEXT NOT NULL DEFAULT '[]',
                expected_tools     TEXT NOT NULL DEFAULT '[]',
                match_mode         TEXT NOT NULL DEFAULT 'superset',
                trajectory_match   INTEGER NOT NULL DEFAULT 0,
                task_completion    REAL,
                tool_correctness   REAL,
                argument_correctness REAL,
                step_efficiency    REAL,
                plan_quality       REAL,
                plan_adherence     REAL,
                trajectory_judge   REAL,
                metric_details     TEXT NOT NULL DEFAULT '{}',
                latency_ms         INTEGER NOT NULL DEFAULT 0,
                status             TEXT NOT NULL DEFAULT 'ok',
                error              TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_eval_results_run"
                     " ON agent_eval_results(run_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_online_evals (
                id                 TEXT PRIMARY KEY,
                created_at         TEXT NOT NULL,
                trace_id           TEXT NOT NULL DEFAULT '',
                agent              TEXT NOT NULL DEFAULT '',
                user_id            TEXT NOT NULL DEFAULT '',
                input              TEXT NOT NULL DEFAULT '',
                answer             TEXT NOT NULL DEFAULT '',
                tools_called       TEXT NOT NULL DEFAULT '[]',
                task_completion    REAL,
                tool_correctness   REAL,
                argument_correctness REAL,
                step_efficiency    REAL,
                plan_quality       REAL,
                plan_adherence     REAL,
                trajectory_judge   REAL,
                metric_details     TEXT NOT NULL DEFAULT '{}',
                status             TEXT NOT NULL DEFAULT 'ok',
                error              TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_online_created"
                     " ON agent_online_evals(created_at)")
        conn.execute("INSERT INTO schema_migrations VALUES ('eval_upgrade_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_outbound_heal_v1'").fetchone():
        # 存量自愈：enabled 的 user/public 密钥若明文未登记 outbound_keys（旧链路创建/
        # 数据迁移丢失），重新签发并登记，保证「绑定用户密钥必不走公共密钥」。
        import hashlib as _hl
        import secrets as _sec
        srow = conn.execute("SELECT outbound_keys FROM gateway_settings WHERE id='default'").fetchone()
        try:
            outbound = json.loads((srow[0] if srow else "") or "{}")
        except (json.JSONDecodeError, TypeError):
            outbound = {}
        if not isinstance(outbound, dict):
            outbound = {}
        healed = 0
        for kr in conn.execute(
                "SELECT id, key_type FROM gateway_keys WHERE enabled=1 AND key_type IN ('user','public')").fetchall():
            if kr[0] in outbound and outbound[kr[0]]:
                continue
            plain = "sk-jzrm-" + _sec.token_urlsafe(32)
            conn.execute("UPDATE gateway_keys SET key_prefix=?, key_hash=? WHERE id=?",
                         (plain[:14], _hl.sha256(plain.encode("utf-8")).hexdigest(), kr[0]))
            outbound[kr[0]] = plain
            healed += 1
        if healed:
            if srow:
                conn.execute("UPDATE gateway_settings SET outbound_keys=? WHERE id='default'",
                             (json.dumps(outbound, ensure_ascii=False),))
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO gateway_settings (id, outbound_keys, updated_at)"
                    " VALUES ('default',?,?)",
                    (json.dumps(outbound, ensure_ascii=False), datetime.now().isoformat()))
            logger.warning("gateway_outbound_heal: 重签登记 %d 个缺失明文的出网密钥", healed)
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_outbound_heal_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='gateway_circuit_v1'").fetchone():
        # 上游熔断：连续失败≥5 次置 health='circuit_open'，记录熔断开启时间供冷却半开探测。
        ucols = {r[1] for r in conn.execute("PRAGMA table_info(gateway_upstreams)")}
        if "circuit_opened_at" not in ucols:
            conn.execute("ALTER TABLE gateway_upstreams ADD COLUMN circuit_opened_at TEXT NOT NULL DEFAULT ''")
        conn.execute("INSERT INTO schema_migrations VALUES ('gateway_circuit_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='kb_eval_groups_v1'").fetchone():
        # KB 评测用例组：生成用例按组归属，评估按组选择；存量用例归入「默认用例组」。
        # 注意：逐条 execute（不用 executescript，避免隐式提交破坏 init_db 的 BEGIN IMMEDIATE 串行化）。
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kb_eval_groups (
                id         TEXT PRIMARY KEY,
                kb_id      TEXT NOT NULL,
                name       TEXT NOT NULL,
                note       TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kb_eval_groups_kb ON kb_eval_groups(kb_id)")
        ccols = {r[1] for r in conn.execute("PRAGMA table_info(kb_eval_cases)")}
        if "group_id" not in ccols:
            conn.execute("ALTER TABLE kb_eval_cases ADD COLUMN group_id TEXT NOT NULL DEFAULT ''")
        rcols = {r[1] for r in conn.execute("PRAGMA table_info(kb_eval_runs)")}
        if "group_id" not in rcols:
            conn.execute("ALTER TABLE kb_eval_runs ADD COLUMN group_id TEXT NOT NULL DEFAULT ''")
        if "group_name" not in rcols:
            conn.execute("ALTER TABLE kb_eval_runs ADD COLUMN group_name TEXT NOT NULL DEFAULT ''")
        import uuid as _uuid
        for kb_row in conn.execute(
                "SELECT DISTINCT kb_id FROM kb_eval_cases WHERE group_id=''").fetchall():
            gid = str(_uuid.uuid4())
            conn.execute(
                "INSERT INTO kb_eval_groups (id, kb_id, name, note, created_by, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (gid, kb_row[0], "默认用例组", "存量用例自动归组", "system", datetime.now().isoformat()),
            )
            conn.execute("UPDATE kb_eval_cases SET group_id=? WHERE kb_id=? AND group_id=''",
                         (gid, kb_row[0]))
        conn.execute("INSERT INTO schema_migrations VALUES ('kb_eval_groups_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='kb_eval_source_v1'").fetchone():
        # KB 评测用例补「期望来源」列（生成用例标注来源文档标题）。
        ccols = {r[1] for r in conn.execute("PRAGMA table_info(kb_eval_cases)")}
        if "expected_source" not in ccols:
            conn.execute("ALTER TABLE kb_eval_cases ADD COLUMN expected_source TEXT NOT NULL DEFAULT ''")
        conn.execute("INSERT INTO schema_migrations VALUES ('kb_eval_source_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='kb_summary_v1'").fetchone():
        # 知识总结（book-to-skill 融合）：每文档一份结构化摘要，后台任务状态机。
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kb_doc_summaries (
                id         TEXT PRIMARY KEY,
                kb_id      TEXT NOT NULL,
                record_id  TEXT NOT NULL,
                title      TEXT NOT NULL DEFAULT '',
                owner_id   TEXT NOT NULL DEFAULT '',
                status     TEXT NOT NULL DEFAULT 'pending',
                structure  TEXT NOT NULL DEFAULT '{}',
                error      TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_kb_doc_summaries_record ON kb_doc_summaries(record_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kb_doc_summaries_kb ON kb_doc_summaries(kb_id)")
        conn.execute("INSERT INTO schema_migrations VALUES ('kb_summary_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='semcache_isolation_v1'").fetchone():
        # 语义缓存按用户隔离修复：隔离前的公共域条目可能包含他人个人知识库的答案
        # （跨用户信息泄露），无法回溯甄别属主，一次性清空公共池；修复后公共域仅接收
        # 未触碰个人知识库的回答，个人域按 user_id 隔离且命中优先本人。
        conn.execute("DELETE FROM semantic_cache WHERE user_id = '__public__'")
        conn.execute("INSERT INTO schema_migrations VALUES ('semcache_isolation_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='memory_markdown_v1'").fetchone():
        # 五层记忆 Markdown 化（Claude Code 存储分级，剔除 Team 层）：
        # - user_memories 补 file_path 列（AutoMem topic 文件镜像路径）；
        # - chat_session_summaries 补 compact_kind/before_tokens/fail_streak
        #   （三级压缩链边界标记、压缩前 token 与连续失败熔断计数）；
        # - 存量记忆/指令/助手记忆导出为 markdown 文件（文件为持久记录，DB 为查询镜像）。
        # 注意：此处处于 init_db 期间（全局 _conn 未赋值且 _lock 已持有），
        # 迁移必须直接用传入 conn，不得经 db.query/get_conn（会死锁）。
        mem_cols = {r[1] for r in conn.execute("PRAGMA table_info(user_memories)")}
        if "file_path" not in mem_cols:
            conn.execute("ALTER TABLE user_memories ADD COLUMN file_path TEXT NOT NULL DEFAULT ''")
            logger.info("user_memories 补加列: file_path")
        sum_cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_session_summaries)")}
        for col, ddl in (("compact_kind", "TEXT NOT NULL DEFAULT 'session_memory'"),
                         ("before_tokens", "INTEGER NOT NULL DEFAULT 0"),
                         ("fail_streak", "INTEGER NOT NULL DEFAULT 0")):
            if col not in sum_cols:
                conn.execute(f"ALTER TABLE chat_session_summaries ADD COLUMN {col} {ddl}")
                logger.info("chat_session_summaries 补加列: %s", col)
        from app.services import memory_store
        memory_store.migrate_from_conn(conn)
        conn.execute("INSERT INTO schema_migrations VALUES ('memory_markdown_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='memory_markdown_v2'").fetchone():
        # v1 只将存量记忆导出为 topic 文件，未回填 user_memories.file_path 镜像列，
        # 导致五层文件视图/观测与 DB 镜像口径不一致；此处按文件存在性一次性回填。
        from app.services import memory_store
        memory_store.backfill_file_paths(conn)
        conn.execute("INSERT INTO schema_migrations VALUES ('memory_markdown_v2',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='memory_taxonomy_v3'").fetchone():
        # 记忆静态/动态双轨改造（参考 Claude Code，去掉 Managed/Team）：
        # - 静态三层 static/USER|PROJECT|LOCAL.md 全量加载（Managed 并入 Project）；
        # - 长期记忆四类型 user/feedback/project/reference，auto/ → memories/，
        #   MEMORY.md 索引上移 users/<uid>/；短期会话记忆 users/<uid>/sessions/<sid>/
        #   （transcript.md/summary.md/task_state.md）；摘要水位列 ctx_tokens_at_update。
        from app.services import memory_store
        memory_store.migrate_taxonomy_v3(conn)
        conn.execute("INSERT INTO schema_migrations VALUES ('memory_taxonomy_v3',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='memory_gateway_role_v1'").fetchone():
        # forked agent 网关业务路由统一：Session Memory/extractMemories/AutoDream 共用
        # memory_agent 角色（同一路由）。存量 session_summary/memory_extract 若有绑定，
        # 复制到 memory_agent（满足「要有对应配置」）；无绑定则留空回退默认规则。
        import uuid as _uuid_ma
        src = conn.execute(
            "SELECT rule_id, model_name FROM gateway_role_routes"
            " WHERE role IN ('session_summary','memory_extract')"
            " AND (rule_id != '' OR model_name != '')"
            " ORDER BY updated_at DESC LIMIT 1").fetchone()
        if src and not conn.execute(
                "SELECT 1 FROM gateway_role_routes WHERE role='memory_agent'").fetchone():
            conn.execute(
                "INSERT INTO gateway_role_routes (id, role, rule_id, model_name, updated_at)"
                " VALUES (?,?,?,?,?)",
                (str(_uuid_ma.uuid4()), "memory_agent", src[0], src[1],
                 datetime.now().isoformat()))
        conn.execute("INSERT INTO schema_migrations VALUES ('memory_gateway_role_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='context_compact_v2'").fetchone():
        # 上下文四层压缩改造（对齐 Claude Code，128K 会话窗口）：
        # - chat_session_summaries 补 boundary_message_id（压缩边界，与摘要覆盖点分离），
        #   存量回填为 covered_until_message_id（保持「已被摘要替换」现状不回退）；
        # - agent_spans 补 input_tokens/output_tokens（所有 span 估算口径）、ctx_tokens（窗口水位）、
        #   meta（落盘/去重/清除标记 JSON）；prompt/completion/cached_tokens 语义不变（仅 LLM span）；
        # - 压缩事件/摘要类型枚举迁移：auto→session_memory、window80→auto_compact。
        sum_cols2 = {r[1] for r in conn.execute("PRAGMA table_info(chat_session_summaries)")}
        if "boundary_message_id" not in sum_cols2:
            conn.execute("ALTER TABLE chat_session_summaries ADD COLUMN boundary_message_id TEXT NOT NULL DEFAULT ''")
            conn.execute("UPDATE chat_session_summaries SET boundary_message_id = covered_until_message_id"
                         " WHERE boundary_message_id = ''")
        span_cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_spans)")}
        for col, ddl in (("input_tokens", "INTEGER NOT NULL DEFAULT 0"),
                         ("output_tokens", "INTEGER NOT NULL DEFAULT 0"),
                         ("ctx_tokens", "INTEGER NOT NULL DEFAULT 0"),
                         ("meta", "TEXT NOT NULL DEFAULT '{}'")):
            if col not in span_cols:
                conn.execute(f"ALTER TABLE agent_spans ADD COLUMN {col} {ddl}")
        conn.execute("UPDATE context_compact_events SET kind='session_memory' WHERE kind='auto'")
        conn.execute("UPDATE context_compact_events SET kind='auto_compact' WHERE kind='window80'")
        conn.execute("UPDATE chat_session_summaries SET compact_kind='session_memory' WHERE compact_kind='auto'")
        conn.execute("UPDATE chat_session_summaries SET compact_kind='auto_compact' WHERE compact_kind='window80'")
        conn.execute("INSERT INTO schema_migrations VALUES ('context_compact_v2',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version='agent_eval_enterprise_v1'").fetchone():
        # Agent 评测企业知识问答融合（参考华为云评估实践四章）：
        # - eval_cases/candidates 补 agent_spec（schema_version=2 结构化规格）；
        # - eval_dataset_versions：发布不可变用例快照（黄金集版本化）；
        # - agent_eval_profiles / profile_versions：评估器组合草稿与发布版本；
        # - agent_eval_metric_results：动态指标结果（OK/NA/ERROR/MISSING_INPUT，
        #   分值可空，不再把未评估落 0）；agent_eval_evidence：结构化证据（不截坏 JSON）；
        # - agent_eval_reviews：追加式人工复核（原分不覆盖）；
        # - agent_eval_online_work：在线采样按 trace 去重（终态扫描，不漏晚结束 trace）；
        # - agent_eval_runs 补快照/预算/心跳/取消/基线列；旧列保留只作兼容（legacy）。
        ds_cols2 = {r[1] for r in conn.execute("PRAGMA table_info(eval_datasets)")}
        if "lifecycle" not in ds_cols2:
            conn.execute("ALTER TABLE eval_datasets ADD COLUMN lifecycle TEXT NOT NULL DEFAULT 'draft'")
        case_cols2 = {r[1] for r in conn.execute("PRAGMA table_info(eval_cases)")}
        for col, ddl in (("agent_spec", "TEXT NOT NULL DEFAULT '{}'"),
                         ("schema_version", "INTEGER NOT NULL DEFAULT 1")):
            if col not in case_cols2:
                conn.execute(f"ALTER TABLE eval_cases ADD COLUMN {col} {ddl}")
        cand_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_case_candidates)")}
        if "agent_spec" not in cand_cols:
            conn.execute("ALTER TABLE eval_case_candidates ADD COLUMN agent_spec TEXT NOT NULL DEFAULT '{}'")
        run_cols2 = {r[1] for r in conn.execute("PRAGMA table_info(agent_eval_runs)")}
        for col, ddl in (("schema_version", "INTEGER NOT NULL DEFAULT 1"),
                         ("snapshot", "TEXT NOT NULL DEFAULT '{}'"),
                         ("dataset_version_id", "TEXT NOT NULL DEFAULT ''"),
                         ("profile_version_id", "TEXT NOT NULL DEFAULT ''"),
                         ("budget", "TEXT NOT NULL DEFAULT '{}'"),
                         ("heartbeat_at", "TEXT NOT NULL DEFAULT ''"),
                         ("cancel_requested", "INTEGER NOT NULL DEFAULT 0"),
                         ("base_run_id", "TEXT NOT NULL DEFAULT ''")):
            if col not in run_cols2:
                conn.execute(f"ALTER TABLE agent_eval_runs ADD COLUMN {col} {ddl}")
        ares_cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_eval_results)")}
        for col, ddl in (("schema_version", "INTEGER NOT NULL DEFAULT 1"),
                         ("exec_status", "TEXT NOT NULL DEFAULT ''"),
                         ("spec_json", "TEXT NOT NULL DEFAULT '{}'"),
                         ("trajectory_match_v2", "INTEGER")):
            if col not in ares_cols:
                conn.execute(f"ALTER TABLE agent_eval_results ADD COLUMN {col} {ddl}")
        aon_cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_online_evals)")}
        if "schema_version" not in aon_cols:
            conn.execute("ALTER TABLE agent_online_evals ADD COLUMN schema_version INTEGER NOT NULL DEFAULT 1")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS eval_dataset_versions (
                id          TEXT PRIMARY KEY,
                dataset_id  TEXT NOT NULL,
                version     INTEGER NOT NULL,
                cases_json  TEXT NOT NULL DEFAULT '[]',
                note        TEXT NOT NULL DEFAULT '',
                created_by  TEXT NOT NULL DEFAULT '',
                created_at  TEXT NOT NULL,
                UNIQUE(dataset_id, version)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_eval_profiles (
                id          TEXT PRIMARY KEY,
                name        TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status      TEXT NOT NULL DEFAULT 'draft',
                config      TEXT NOT NULL DEFAULT '{}',
                created_by  TEXT NOT NULL DEFAULT '',
                created_at  TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_eval_profile_versions (
                id          TEXT PRIMARY KEY,
                profile_id  TEXT NOT NULL,
                version     INTEGER NOT NULL,
                config_json TEXT NOT NULL DEFAULT '{}',
                created_by  TEXT NOT NULL DEFAULT '',
                created_at  TEXT NOT NULL,
                UNIQUE(profile_id, version)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_eval_metric_results (
                id          TEXT PRIMARY KEY,
                owner_kind  TEXT NOT NULL,
                owner_id    TEXT NOT NULL,
                metric      TEXT NOT NULL,
                score       REAL,
                state       TEXT NOT NULL DEFAULT 'OK',
                direction   TEXT NOT NULL DEFAULT 'higher',
                threshold   REAL,
                required    INTEGER NOT NULL DEFAULT 0,
                detail      TEXT NOT NULL DEFAULT '{}',
                created_at  TEXT NOT NULL,
                UNIQUE(owner_kind, owner_id, metric)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_metric_owner"
                     " ON agent_eval_metric_results(owner_kind, owner_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_eval_evidence (
                id          TEXT PRIMARY KEY,
                owner_kind  TEXT NOT NULL,
                owner_id    TEXT NOT NULL,
                kind        TEXT NOT NULL,
                payload     TEXT NOT NULL DEFAULT '{}',
                truncated   INTEGER NOT NULL DEFAULT 0,
                created_at  TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_evidence_owner"
                     " ON agent_eval_evidence(owner_kind, owner_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_eval_reviews (
                id          TEXT PRIMARY KEY,
                owner_kind  TEXT NOT NULL,
                owner_id    TEXT NOT NULL,
                metric      TEXT NOT NULL,
                old_score   REAL,
                new_score   REAL,
                reason      TEXT NOT NULL DEFAULT '',
                reviewer    TEXT NOT NULL DEFAULT '',
                created_at  TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_reviews_owner"
                     " ON agent_eval_reviews(owner_kind, owner_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_eval_online_work (
                trace_id     TEXT PRIMARY KEY,
                state        TEXT NOT NULL DEFAULT 'skipped',
                eval_id      TEXT NOT NULL DEFAULT '',
                processed_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_online_work_state"
                     " ON agent_eval_online_work(state, processed_at)")
        conn.execute("INSERT INTO schema_migrations VALUES ('agent_eval_enterprise_v1',?)",
                     (datetime.now().isoformat(),))
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version = 'prompt_skill_agent_link_v1'").fetchone():
        # Prompt·Skill 快速 A/B 与完整 Agent 回归区分：记录关联的基线/候选真实运行，
        # 静态评估与检索→生成 A/B 不代替 Agent 回归结论。
        ps_cols = {r[1] for r in conn.execute("PRAGMA table_info(prompt_skill_evals)")}
        for col in ("baseline_run_id", "candidate_run_id"):
            if col not in ps_cols:
                conn.execute(f"ALTER TABLE prompt_skill_evals ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        conn.execute("INSERT INTO schema_migrations VALUES ('prompt_skill_agent_link_v1',?)",
                     (datetime.now().isoformat(),))
    from app.core.cache_schema import migrate as migrate_cache
    migrate_cache(conn)
    from app.core.cache_schema import migrate_profile as migrate_cache_profile
    migrate_cache_profile(conn)
    from app.core.cache_schema import migrate_v3 as migrate_cache_v3
    migrate_cache_v3(conn)
    from app.core.cache_schema import migrate_v4 as migrate_cache_v4
    migrate_cache_v4(conn)
    from app.core.cache_schema import backfill_ingest_links
    backfill_ingest_links(conn)
    from app.core.skill_schema import migrate as migrate_skills
    migrate_skills(conn)
    from app.core.gateway_tool_schema import migrate as migrate_gateway_tools
    migrate_gateway_tools(conn)
    from app.core.personal_tool_schema import migrate as migrate_personal_tools
    migrate_personal_tools(conn)
    from app.core.attribution_schema import migrate as migrate_attribution
    migrate_attribution(conn)
    conn.commit()


def _migrate(conn: sqlite3.Connection):
    """对存量数据库补加新列（幂等）"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(usage_daily)")}
    for col in ("knowledge_count", "web_search_count", "upload_count"):
        if col not in cols:
            conn.execute(
                f"ALTER TABLE usage_daily ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0"
            )
            logger.info("usage_daily 补加列: %s", col)

    # 聊天消息附件元数据（[{file_id, filename, kind}] JSON），用于历史回显与新页预览
    msg_cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")}
    if "attachments" not in msg_cols:
        conn.execute(
            "ALTER TABLE chat_messages ADD COLUMN attachments TEXT NOT NULL DEFAULT '[]'"
        )
        logger.info("chat_messages 补加列: attachments")
    if "agent_process" not in msg_cols:
        conn.execute(
            "ALTER TABLE chat_messages ADD COLUMN agent_process TEXT NOT NULL DEFAULT ''"
        )
        logger.info("chat_messages 补加列: agent_process")
    if "is_realtime" not in msg_cols:
        conn.execute(
            "ALTER TABLE chat_messages ADD COLUMN is_realtime INTEGER NOT NULL DEFAULT 0"
        )
        logger.info("chat_messages 补加列: is_realtime")

    # 上传记录自定义标题（用于知识库管理搜索与展示）
    upload_cols = {r[1] for r in conn.execute("PRAGMA table_info(upload_records)")}
    if "title" not in upload_cols:
        conn.execute(
            "ALTER TABLE upload_records ADD COLUMN title TEXT NOT NULL DEFAULT ''"
        )
        logger.info("upload_records 补加列: title")

    # CI/CD 流水线：运行记录补加发起人用户名（历史列表显性展示，存量数据按 created_by 回查）
    run_cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_runs)")}
    if "created_by_name" not in run_cols:
        conn.execute(
            "ALTER TABLE pipeline_runs ADD COLUMN created_by_name TEXT NOT NULL DEFAULT ''"
        )
        logger.info("pipeline_runs 补加列: created_by_name")

    # llm-wiki：wiki_pages 补加 source_hash（增量编译）与 analysis（两步思维链分析结果）
    wiki_cols = {r[1] for r in conn.execute("PRAGMA table_info(wiki_pages)")}
    if "source_hash" not in wiki_cols:
        conn.execute(
            "ALTER TABLE wiki_pages ADD COLUMN source_hash TEXT NOT NULL DEFAULT ''"
        )
        logger.info("wiki_pages 补加列: source_hash")
    if "analysis" not in wiki_cols:
        conn.execute(
            "ALTER TABLE wiki_pages ADD COLUMN analysis TEXT NOT NULL DEFAULT '{}'"
        )
        logger.info("wiki_pages 补加列: analysis")

    # 回归评测 Ragas 化：eval_results 补加四项指标列与判定明细列（幂等）
    eval_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_results)")}
    for col, ddl in (
        ("faithfulness", "REAL"),
        ("answer_relevance", "REAL"),
        ("context_precision", "REAL"),
        ("context_recall", "REAL"),
        ("metric_details", "TEXT NOT NULL DEFAULT '{}'"),
    ):
        if col not in eval_cols:
            conn.execute(f"ALTER TABLE eval_results ADD COLUMN {col} {ddl}")
            logger.info("eval_results 补加列: %s", col)

    # DeepEval 风格扩展：eval_results 补 hallucination/geval 列；评估器补 metrics 配置列（幂等）
    for col, ddl in (
        ("hallucination", "REAL"),
        ("geval_score", "REAL"),
        ("geval_reason", "TEXT NOT NULL DEFAULT ''"),
    ):
        if col not in eval_cols:
            conn.execute(f"ALTER TABLE eval_results ADD COLUMN {col} {ddl}")
            logger.info("eval_results 补加列: %s", col)
    evaluator_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_evaluators)")}
    if "metrics" not in evaluator_cols:
        conn.execute("ALTER TABLE eval_evaluators ADD COLUMN metrics TEXT NOT NULL DEFAULT ''")
        logger.info("eval_evaluators 补加列: metrics")

    # 运行状态恢复只允许持有独占锁的 Agent 在启动时执行。
    # CI/CD 流水线：仅初始化默认配置行。
    try:
        row = conn.execute("SELECT id FROM pipeline_settings WHERE id = 'default'").fetchone()
        if not row:
            conn.execute(
                "INSERT OR IGNORE INTO pipeline_settings (id, edd_threshold, edd_dataset_id, run_unit_test,"
                " run_build_image, build_cmd, canary_cmd, full_cmd, updated_at)"
                " VALUES ('default', 0.85, '', 1, 0, '', '', '', ?)",
                (datetime.now().isoformat(),),
            )
            logger.info("pipeline_settings 初始化默认配置行")
    except sqlite3.OperationalError:
        pass

    # 模型网关：确保默认配置行存在（审计模式 audit、重试 2 次、日志保留 30 天）
    try:
        row = conn.execute("SELECT id FROM gateway_settings WHERE id = 'default'").fetchone()
        if not row:
            conn.execute(
                "INSERT OR IGNORE INTO gateway_settings (id, audit_mode, unicode_detection, tool_cmd_detection,"
                " outbound_detection, retry_count, disabled_rules, blacklist, whitelist,"
                " log_retention_days, updated_at)"
                " VALUES ('default', 'audit', 1, 1, 1, 2, '[]', '[]', '[]', 30, ?)",
                (datetime.now().isoformat(),),
            )
            logger.info("gateway_settings 初始化默认配置行")
    except sqlite3.OperationalError:
        pass


@contextmanager
def transaction():
    """跨进程串行写事务；事务内仅使用返回连接，避免再次取得全局锁。"""
    conn = get_conn()
    with _lock:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def query(sql: str, params: tuple = ()) -> List[dict]:
    """执行查询，返回 dict 列表"""
    conn = get_conn()
    with _lock:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def query_one(sql: str, params: tuple = ()) -> Optional[dict]:
    """执行查询，返回单行 dict 或 None"""
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple = ()) -> int:
    """执行写操作并提交，返回受影响行数"""
    conn = get_conn()
    with _lock:
        cur = conn.execute(sql, params)
        conn.commit()
    return cur.rowcount


def executemany(sql: str, seq_params: list) -> None:
    """批量执行写操作并提交"""
    conn = get_conn()
    with _lock:
        conn.executemany(sql, seq_params)
        conn.commit()
