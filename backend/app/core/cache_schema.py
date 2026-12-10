"""受控答案缓存独立迁移；不读取或搬运旧答案。"""
import uuid
from datetime import datetime


def migrate(conn):
    version = "answer_cache_v2"
    if conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
        return
    conn.execute("""CREATE TABLE semantic_cache_v2 (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL, question TEXT NOT NULL,
        question_norm TEXT NOT NULL, answer TEXT NOT NULL, sources TEXT NOT NULL DEFAULT '[]',
        embedding TEXT NOT NULL DEFAULT '[]', hit_count INTEGER NOT NULL DEFAULT 0,
        scope TEXT NOT NULL DEFAULT 'personal', is_realtime INTEGER NOT NULL DEFAULT 0,
        cache_kind TEXT NOT NULL, fingerprint TEXT NOT NULL, evidence_hash TEXT NOT NULL,
        revisions TEXT NOT NULL, model TEXT NOT NULL, upstream_id TEXT NOT NULL,
        expires_at TEXT NOT NULL, created_at TEXT NOT NULL, last_used_at TEXT NOT NULL,
        UNIQUE(user_id, fingerprint, question_norm))""")
    conn.execute("CREATE INDEX idx_cache_v2_lookup ON semantic_cache_v2(user_id, fingerprint)")
    conn.execute("CREATE TABLE cache_revisions (kind TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0)")
    for kind in ("knowledge", "permissions", "context"):
        conn.execute("INSERT INTO cache_revisions(kind) VALUES (?)", (kind,))
    # 固定表名白名单；跨进程写入亦触发版本变更，不依赖应用层是否记得失效。
    tables = {
        "upload_records": ("knowledge", None),
        "knowledge_bases": ("knowledge", None),
        "wiki_pages": ("knowledge", None),
        "users": ("permissions", "role,is_active"),
        "user_skills": ("context", "content,enabled"),
        "user_instructions": ("context", "content"),
        "user_memories": ("context", "content"),
        "agent_memories": ("context", "content"),
    }
    for table, (kind, columns) in tables.items():
        for event in ("INSERT", "UPDATE", "DELETE"):
            update = f"UPDATE OF {columns}" if event == "UPDATE" and columns else event
            conn.execute(f"""CREATE TRIGGER cache_revision_{table}_{event.lower()}
                AFTER {update} ON {table} BEGIN
                UPDATE cache_revisions SET revision=revision+1 WHERE kind='{kind}'; END""")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(semantic_cache_events)")}
    for name, definition in {
        "outcome": "TEXT NOT NULL DEFAULT 'legacy'",
        "reason": "TEXT NOT NULL DEFAULT ''",
        "validation_ms": "INTEGER NOT NULL DEFAULT 0",
    }.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE semantic_cache_events ADD COLUMN {name} {definition}")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")}
    if "cache_info" not in cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN cache_info TEXT NOT NULL DEFAULT '{}'")
    conn.execute("INSERT INTO schema_migrations VALUES (?,?)", (version, datetime.now().isoformat()))


def migrate_profile(conn):
    """整改2：常驻画像与缓存复用解耦。

    1) semantic_cache_v2 增加 profile_hash：同用户画像稳定时允许复用，
       画像变更后旧条目不再命中（探针与指纹均校验）。
    2) 移除 user_memories 上的 context 版本触发器：每轮对话后台记忆抽取/
       checkpoint 留痕都会写 user_memories，旧触发器使全体用户缓存条目
       在下一轮即失效（高相似重复提问永远不命中）。个性化安全改由
       查询相关记忆门禁 + profile_hash 精确保证，不再依赖粗粒度全局版本。
    """
    version = "semcache_profile_v1"
    if conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
        return
    cols = {r[1] for r in conn.execute("PRAGMA table_info(semantic_cache_v2)")}
    if "profile_hash" not in cols:
        conn.execute("ALTER TABLE semantic_cache_v2 ADD COLUMN profile_hash TEXT NOT NULL DEFAULT ''")
    for event in ("insert", "update", "delete"):
        conn.execute(f"DROP TRIGGER IF EXISTS cache_revision_user_memories_{event}")
    conn.execute("INSERT INTO schema_migrations VALUES (?,?)", (version, datetime.now().isoformat()))


def migrate_v3(conn):
    """语义缓存 v3：归一化双键匹配 + 文档级依赖失效 + 用户稳定上下文哈希。

    1) search_query/query_embedding：意图改写后的归一化查询及其向量，
       与原始问题向量组成双键匹配（同义改述在归一化键上相似度显著更高）。
    2) deps：写入时来源文档的版本指纹（upload_records.updated_at /
       wiki_pages.updated_at+source_hash / 知识库可见性快照）。读侧仅当
       被引用文档自身变更/删除/权限变化时失效，取代全局 knowledge 版本
       与 FAISS 文件 mtime 耦合（任意上传不再清空全部缓存）。
    3) skills_hash：用户 Skills+指令的稳定上下文哈希，取代「有 Skills
       就整体旁路探针」的过严门禁（与 profile_hash 同理）。
    """
    version = "semcache_v3"
    if conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
        return
    cols = {r[1] for r in conn.execute("PRAGMA table_info(semantic_cache_v2)")}
    for name, definition in {
        "search_query": "TEXT NOT NULL DEFAULT ''",
        "query_embedding": "TEXT NOT NULL DEFAULT '[]'",
        "skills_hash": "TEXT NOT NULL DEFAULT ''",
        "deps": "TEXT NOT NULL DEFAULT '{}'",
    }.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE semantic_cache_v2 ADD COLUMN {name} {definition}")
    conn.execute("INSERT INTO schema_migrations VALUES (?,?)", (version, datetime.now().isoformat()))


def migrate_v4(conn):
    """独立版本门控：旧条目留存但不升级为新政策，不搬运或猜测缺失快照。"""
    version = "answer_cache_v4"
    if conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
        return
    additions = {
        "semantic_cache_v2": {
            "policy_version": "INTEGER NOT NULL DEFAULT 0",
            "context_hash": "TEXT NOT NULL DEFAULT ''",
            "request_hash": "TEXT NOT NULL DEFAULT ''",
            "kb_scope": "TEXT NOT NULL DEFAULT '{}'",
            "embedding_identity": "TEXT NOT NULL DEFAULT ''",
            "snapshot_id": "TEXT NOT NULL DEFAULT ''",
        },
        "semantic_cache_events": {
            "policy_version": "INTEGER NOT NULL DEFAULT 0",
            "request_id": "TEXT NOT NULL DEFAULT ''",
            "gateway_log_id": "TEXT NOT NULL DEFAULT ''",
            "stage": "TEXT NOT NULL DEFAULT 'legacy'",
            "attempt_count": "INTEGER NOT NULL DEFAULT 0",
        },
    }
    for table, columns in additions.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, definition in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    # 文档归库关系变化同样影响可见语料集合；覆盖直接 SQL 与多进程更新。
    for event in ("INSERT", "UPDATE", "DELETE"):
        conn.execute(f"CREATE TRIGGER cache_revision_ingest_fingerprints_{event.lower()} "
                     f"AFTER {event} ON ingest_fingerprints BEGIN "
                     "UPDATE cache_revisions SET revision=revision+1 WHERE kind='knowledge'; END")
    conn.execute("CREATE UNIQUE INDEX idx_cache_final_request ON semantic_cache_events(user_id,request_id) "
                 "WHERE stage='final' AND request_id<>''")
    conn.execute("CREATE INDEX idx_cache_policy_lookup ON semantic_cache_v2(user_id,policy_version,fingerprint)")
    conn.execute("INSERT INTO schema_migrations VALUES (?,?)", (version, datetime.now().isoformat()))


def backfill_ingest_links(conn):
    """历史归库关系回填：旧文档入库早于 ingest_fingerprints 机制，权威 JOIN 缺行
    导致缓存依赖核验永远失败（dependency_unverifiable，既不写也不读）。

    以向量索引 docstore 元数据（source_image→kb_id）为历史归库证据补登记；
    指纹优先文件内容 sha256，文件缺失用 legacy 占位（kind 标记）。无索引证据的
    记录保持 fail-closed 不猜测；索引不可读时不记录迁移，下次启动重试。
    v2：兼容 pickle 直接存 plain dict（{id: Document}）的 docstore 形态——
    v1 只认 InMemoryDocstore 对象的 _docs/_dict，plain dict 时两者皆 None
    导致回填 0 行却消费了版本号。
    """
    version = "ingest_links_backfill_v2"
    if conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
        return
    missing = [dict(r) for r in conn.execute(
        "SELECT u.id,u.filename,u.image_path,u.owner_id,u.source_type FROM upload_records u "
        "WHERE NOT EXISTS (SELECT 1 FROM ingest_fingerprints f WHERE f.record_id=u.id)").fetchall()]
    from pathlib import Path
    from app.config import settings
    index = Path(settings.VECTOR_STORE_PATH) / "index.pkl"
    if missing and index.is_file():
        try:
            import pickle
            with open(index, "rb") as f:
                loaded = pickle.load(f)
            docstore = loaded[0] if isinstance(loaded, tuple) else loaded
            # 兼容三种形态：plain dict / 旧版 InMemoryDocstore._docs / 新版 ._dict
            if isinstance(docstore, dict):
                docs = docstore
            else:
                docs = getattr(docstore, "_docs", None) or getattr(docstore, "_dict", None) or {}
            kbs_by_source = {}
            for doc in docs.values():
                meta = getattr(doc, "metadata", None)
                if meta is None and isinstance(doc, dict):
                    meta = doc
                meta = meta or {}
                src, kb = meta.get("source_image"), meta.get("kb_id")
                if src and kb:
                    kbs_by_source.setdefault(src, set()).add(kb)
        except Exception:
            return  # 索引不可读：不记录迁移，下次启动重试
        import hashlib
        for rec in missing:
            kbs = kbs_by_source.get(rec["image_path"] or "")
            if not kbs:
                continue  # 无历史归库证据：保持 fail-closed，不猜测
            fp = ""
            try:
                h = hashlib.sha256()
                with open(rec["image_path"], "rb") as f:
                    for chunk in iter(lambda: f.read(1024 * 1024), b""):
                        h.update(chunk)
                fp = h.hexdigest()
            except OSError:
                fp = ""
            for kb in sorted(kbs):
                conn.execute(
                    "INSERT OR IGNORE INTO ingest_fingerprints "
                    "(id,fingerprint,kind,kb_id,source_type,title,owner_id,record_id,source_ref,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (str(uuid.uuid4()), fp or f"legacy:{rec['id']}:{kb}",
                     "file" if fp else "legacy_backfill", kb, rec["source_type"] or "",
                     rec["filename"] or "", rec["owner_id"] or "", rec["id"],
                     rec["image_path"] or "", datetime.now().isoformat()))
    conn.execute("INSERT INTO schema_migrations VALUES (?,?)", (version, datetime.now().isoformat()))
