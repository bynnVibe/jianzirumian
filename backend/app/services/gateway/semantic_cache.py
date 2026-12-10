"""
见字如面 - 网关层受控答案缓存唯一引擎。

业务层签发时效、上下文与证据合同，网关验证并绑定实际模型和上游。
只读写个人域 v2 表；旧条目、联网／工具／动态回答不参与复用。
有效期从生成时计算，命中仅增加热度，不延长新鲜度。
"""
import asyncio
import json
import logging
import math
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from app.config import settings
from app.core import db
from app.services import cache_policy

logger = logging.getLogger("jianziruyang.gateway.semantic_cache")

# 公共域条目的哨兵属主：与任何真实 user_id 不冲突，UNIQUE(user_id, question_norm) 天然全局去重
PUBLIC_USER = "__public__"

# 个人数据信号：命中即强制 personal（安全网，避免把个性化答案误判为公共共享）
_PERSONAL_SIGNAL_RE = re.compile(
    r"我的|根据我|我上次|给我|替我|帮我|我为何|我最近|我自己|本人|我这种|适合我|我的记录|我的档案"
)


def semantic_cache_enabled() -> bool:
    """生效的语义缓存开关：系统设置页 > .env 默认"""
    from app.services.config_manager import runtime_config
    value = runtime_config.get("semantic_cache_enabled")
    return bool(settings.SEMANTIC_CACHE_ENABLED) if value is None else bool(value)


# 兼容别名（旧调用点/测试用 enabled 语义）
enabled = semantic_cache_enabled


def effective_threshold() -> float:
    """生效的候选召回阈值：运行时覆盖 > .env 默认；clamp 0.5-0.99。

    相似度达到阈值仍须通过等价验证，不代表可以直接复用答案。
    """
    from app.services.config_manager import runtime_config
    value = runtime_config.get("semantic_cache_threshold")
    raw = settings.SEMANTIC_CACHE_THRESHOLD if value is None else value
    try:
        t = float(raw)
    except (TypeError, ValueError):
        t = float(settings.SEMANTIC_CACHE_THRESHOLD)
    return min(0.99, max(0.5, t))


def normalize_question(text: str) -> str:
    """归一化提问文本，用于 UNIQUE(user_id, question_norm) 精确去重。"""
    return cache_policy.normalize_question(text)


def _vector_valid(vec) -> bool:
    return (isinstance(vec, list) and bool(vec)
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vec)
            and 0 < sum(v * v for v in vec) < float("inf"))


def _cosine(a: List[float], b: List[float]) -> float:
    """余弦相似度（纯函数）；维度不一致或零向量返回 0.0。"""
    if not _vector_valid(a) or not _vector_valid(b) or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def match_best(query_vec: List[float], entries: List[dict], threshold: float) -> Optional[dict]:
    """在候选条目中找出相似度最高且 ≥ 阈值者（纯函数，可离线测试）。"""
    best, best_score = None, 0.0
    for e in entries:
        score = _cosine(query_vec, e.get("embedding") or [])
        if score >= threshold and score > best_score:
            best, best_score = e, score
    if best is None:
        return None
    out = dict(best)
    out["score"] = round(best_score, 4)
    return out


def key_score(entry: dict, raw_vec: List[float], rw_vec: List[float]) -> float:
    """双键最大相似度：原始问↔原始问、归一化↔归一化、归一化↔原始问交叉。"""
    scores = []
    emb = entry.get("embedding") or []
    remb = entry.get("query_embedding") or []
    if raw_vec and emb:
        scores.append(_cosine(raw_vec, emb))
    if rw_vec:
        if remb:
            scores.append(_cosine(rw_vec, remb))
        if emb:
            scores.append(_cosine(rw_vec, emb))
    if raw_vec and remb:
        scores.append(_cosine(raw_vec, remb))
    return max(scores) if scores else 0.0


def match_multi(entries: List[dict], raw_vec: List[float], rw_vec: List[float]) -> tuple:
    """双键匹配：返回 (最佳条目带 score, 全局最高分)；无候选时 (None, 0.0)。"""
    best, best_score = None, 0.0
    for e in entries:
        s = key_score(e, raw_vec, rw_vec)
        if s > best_score:
            best, best_score = e, s
    if best is None:
        return None, 0.0
    return dict(best, score=round(best_score, 4)), best_score


async def _confirm(hit: dict, question: str, user_id: str) -> bool:
    """相似度仅用于召回；非原问精确命中必须确认等价，不确定即未命中。"""
    try:
        return (cache_policy.constraints_match(question, hit["question"])
                and await cache_policy.equivalent(question, hit["question"], user_id))
    except Exception:
        return False


def _entry_valid(e: dict, user_id: str, cur_revs: dict, conn=None) -> bool:
    """完整版本与来源依赖同时成立；未知依赖和旧政策不读。"""
    return bool(e.get("policy_version") == cache_policy.VERSION and e.get("snapshot_id")
                and not e.get("corrupt") and e.get("scope") == "personal" and not e.get("is_realtime")
                and isinstance(e["sources"], list) and isinstance(e["deps"], dict)
                and e["revisions"] == cur_revs
                and cache_policy.digest(e["sources"]) == e["evidence_hash"]
                and cache_policy.deps_valid(e["deps"], e["sources"], user_id, conn))


# ---------------------------------------------------------------------------
# 兼容入口与固定硬 TTL
# ---------------------------------------------------------------------------

def resolve_scope(llm_scope: str, query: str, *, uses_relevant_memory: bool = False,
                  uses_personal_kb: bool = False) -> str:
    """旧调用兼容：答案缓存始终为个人域，不接受模型授予公共共享。"""
    return "personal"


def compute_ttl_seconds(is_realtime: bool, hit_count: int) -> int:
    """静态答案最长 24 小时硬期限；实时不缓存，热度不影响期限。"""
    return 0 if is_realtime else min(86400, max(1, settings.ANSWER_CACHE_TTL_SECONDS))


def _expires_at(is_realtime: bool, hit_count: int) -> str:
    """计算新条目的硬过期时间戳（ISO），不用于命中续期。"""
    ttl = compute_ttl_seconds(is_realtime, hit_count)
    return (datetime.now() + timedelta(seconds=ttl)).isoformat()


def _is_expired(expires_at: str) -> bool:
    """按 ISO 时间判断过期；空串或非法期限一律视为过期。"""
    if not expires_at:
        return True
    try:
        expiry = datetime.fromisoformat(expires_at)
        now = datetime.now(expiry.tzinfo) if expiry.tzinfo else datetime.now()
        return expiry <= now
    except (ValueError, TypeError):
        return True


def ttl_label(is_realtime: bool, hit_count: int) -> str:
    """供面板展示的 TTL 档位中文标签。"""
    return "实时问题不缓存答案" if is_realtime else f"硬期限 {compute_ttl_seconds(False, 0) / 3600:g} 小时（命中不续期）"


async def _embed(text: str) -> List[float]:
    """经模型网关（role=embed）计算提问向量；同步 HTTP 放线程池，失败返回 []。"""
    try:
        from app.core.embeddings import EmbeddingFactory
        client = EmbeddingFactory.create_for_role("embed")
        configured = db.query("SELECT id FROM gateway_upstreams WHERE category='embedding' AND enabled=1")
        if configured and (len(configured) != 1 or str(getattr(client, "openai_api_base", "")).rstrip("/")
                           != settings.GATEWAY_INTERNAL_URL.rstrip("/")):
            return []
        vec = await asyncio.to_thread(client.embed_query, normalize_question(text))
        vec = list(vec)
        return vec if _vector_valid(vec) else []
    except Exception as e:
        logger.warning("[网关语义缓存] embedding 失败，跳过: %s", e)
        return []


def _valid_user(user_id: str) -> bool:
    return bool(user_id) and user_id not in ("", "guest")


def _parse_row(row: dict) -> dict:
    """DB 行 → 内存条目（解析 sources/embedding JSON，附带域/实时/过期字段）。"""
    parsed, corrupt = {}, False
    for key, kind in (("embedding", list), ("sources", list), ("revisions", dict),
                      ("query_embedding", list), ("deps", dict)):
        try:
            value = json.loads(row[key])
            if not isinstance(value, kind):
                raise ValueError("快照字段类型不符")
            parsed[key] = value
        except (ValueError, TypeError, KeyError):
            parsed[key], corrupt = kind(), True
    emb, srcs, revs, qemb, deps = (parsed[k] for k in ("embedding", "sources", "revisions", "query_embedding", "deps"))
    return {
        "id": row.get("id"), "corrupt": corrupt,
        "question": row.get("question"),
        "answer": row.get("answer"),
        "sources": srcs,
        "embedding": emb,
        "search_query": row.get("search_query") or "",
        "query_embedding": qemb,
        "skills_hash": row.get("skills_hash") or "",
        "deps": deps,
        "hit_count": row.get("hit_count", 0),
        "scope": row.get("scope") or "personal",
        "is_realtime": bool(row.get("is_realtime")),
        "expires_at": row.get("expires_at") or "",
        "expired": _is_expired(row.get("expires_at") or ""),
        "ttl_label": ttl_label(bool(row.get("is_realtime")), row.get("hit_count", 0)),
        "created_at": row.get("created_at"),
        "last_used_at": row.get("last_used_at"),
        "cache_kind": row.get("cache_kind", ""),
        "evidence_hash": row.get("evidence_hash", ""),
        "revisions": revs,
        "model": row.get("model", ""),
        "profile_hash": row.get("profile_hash", ""),
        "policy_version": row.get("policy_version", 0),
        "snapshot_id": row.get("snapshot_id", ""),
        "context_hash": row.get("context_hash", ""),
        "request_hash": row.get("request_hash", ""),
        "kb_scope": row.get("kb_scope", "{}"),
        "embedding_identity": row.get("embedding_identity", ""),
    }


# ---------------------------------------------------------------------------
# 命中查找 / 写入（网关代理调用）
# ---------------------------------------------------------------------------

def _eligible(user_id: str, contract: dict, fingerprint: str, conn=None) -> bool:
    return bool(semantic_cache_enabled() and _valid_user(user_id) and user_id != PUBLIC_USER
                and contract and fingerprint
                and contract.get("decision", {}).get("kind") in ("knowledge_semantic", "model_exact")
                and cache_policy.contract_current(contract, user_id, conn))


def _matches_contract(entry: dict, contract: dict) -> bool:
    # 语义复用不比较本轮有序证据（同义问句检索排序微差不应 miss）；
    # 条目自身证据的合法性由 _entry_valid 的快照/依赖核验独立保证。
    keys = ("context_hash", "embedding_identity", "profile_hash", "skills_hash")
    exact = entry["cache_kind"] == "model_exact"
    return (all(entry.get(k) == contract.get(k) for k in keys)
            and entry["cache_kind"] == contract["decision"]["kind"]
            and entry["kb_scope"] == cache_policy.canonical(contract["kb_scope"])
            and (not exact or (entry["request_hash"] == contract["request_hash"]
                               and entry["evidence_hash"] == contract.get("evidence_hash"))))


async def lookup(user_id: str, question: str, threshold: Optional[float] = None,
                 *, scope: str = "personal", is_realtime: bool = False,
                 contract: Optional[dict] = None, fingerprint: str = "") -> Optional[dict]:
    """只有验证过的新版合同参与个人域查询；命中不续期。"""
    hit, _ = await lookup_with_reason(
        user_id, question, threshold, scope=scope, is_realtime=is_realtime,
        contract=contract, fingerprint=fingerprint)
    return hit


async def lookup_with_reason(user_id: str, question: str, threshold: Optional[float] = None,
                             *, scope: str = "personal", is_realtime: bool = False,
                             contract: Optional[dict] = None, fingerprint: str = "") -> tuple:
    """lookup 同口径，额外返回 miss 原因码（供链路追踪显性化未命中归因）。"""
    if is_realtime or scope != "personal" or not _eligible(user_id, contract, fingerprint):
        return None, "ineligible"
    if len(question.strip()) < settings.SEMANTIC_CACHE_MIN_QUESTION_CHARS:
        return None, "question_too_short"
    if normalize_question(question) != normalize_question(contract["query"]):
        return None, "question_mismatch"
    rows = db.query("SELECT * FROM semantic_cache_v2 WHERE user_id=? AND fingerprint=? AND policy_version=?",
                    (user_id, fingerprint, cache_policy.VERSION))
    parsed = [_parse_row(r) for r in rows]
    entries = [e for e in parsed
               if not e["expired"] and _entry_valid(e, user_id, contract["revisions"])
               and _matches_contract(e, contract)]
    if not entries:
        return None, _entries_miss_reason(parsed, user_id, contract)
    hit = next((dict(e, score=1.0) for e in entries
                if normalize_question(e["question"]) == normalize_question(question)), None)
    if not hit and contract["decision"]["kind"] == "knowledge_semantic":
        raw_vec, rw_vec = await _embed_pair(question, contract.get("search_query") or "")
        candidates = [e for e in entries if cache_policy.constraints_match(question, e["question"])]
        if not candidates:
            return None, "no_candidates"
        cand, best_score = match_multi(candidates, raw_vec, rw_vec)
        thr = float(threshold) if threshold is not None else effective_threshold()
        if not cand or best_score < thr:
            return None, "below_threshold"
        if not await _confirm(cand, question, user_id):
            return None, "equivalence_failed"
        hit = cand
    if not hit:
        return None, "no_exact_match"
    now = datetime.now(timezone.utc).isoformat()
    # 验证器等待期间可能发生覆盖、删除、撤权；复核与计数处于同一短事务。
    with db.transaction() as conn:
        if not _eligible(user_id, contract, fingerprint, conn):
            return None, "recheck_failed"
        row = conn.execute("SELECT * FROM semantic_cache_v2 WHERE id=? AND user_id=? AND fingerprint=?",
                           (hit["id"], user_id, fingerprint)).fetchone()
        current = _parse_row(dict(row)) if row else None
        if (not current or current["snapshot_id"] != hit["snapshot_id"] or current["expired"]
                or not _entry_valid(current, user_id, contract["revisions"], conn)
                or not _matches_contract(current, contract) or current["answer"] != hit["answer"]):
            return None, "recheck_failed"
        conn.execute("UPDATE semantic_cache_v2 SET hit_count=hit_count+1,last_used_at=? WHERE id=?",
                     (now, hit["id"]))
    return dict(current, score=hit["score"], hit_count=current["hit_count"] + 1, last_used_at=now), ""


def _entries_miss_reason(parsed: list, user_id: str, contract: dict) -> str:
    """同指纹存在条目但全部被过滤时的归因：过期/依赖失效/合同约束不符。"""
    if not parsed:
        return "no_entries"
    bad = parsed[0]
    if bad["expired"]:
        return "expired"
    if not _entry_valid(bad, user_id, contract["revisions"]):
        return "dependency_invalid"
    return "contract_mismatch"


async def lookup_ticket(user_id: str, question: str, *, contract: dict, fingerprint: str,
                        threshold: Optional[float] = None) -> Optional[dict]:
    """检索前 ticket 查找：无需本轮证据，条目用自带 deps/revisions 自核验。

    仅限 knowledge_semantic 个人域条目；文档改/删、撤权、索引重建会使
    _entry_valid/ticket_current 核验失败 → 自动 miss 回落完整流水线。
    命中不续期；复核与计数同一短事务（与 lookup 同口径）。
    """
    hit, _ = await lookup_ticket_with_reason(
        user_id, question, contract=contract, fingerprint=fingerprint, threshold=threshold)
    return hit


async def lookup_ticket_with_reason(user_id: str, question: str, *, contract: dict, fingerprint: str,
                                    threshold: Optional[float] = None) -> tuple:
    """lookup_ticket 同口径，额外返回 miss 原因码（供链路追踪显性化归因）。"""
    if not semantic_cache_enabled():
        return None, "cache_disabled"
    if not (_valid_user(user_id) and user_id != PUBLIC_USER and contract and fingerprint
            and contract.get("decision", {}).get("kind") == "knowledge_semantic"):
        return None, "ineligible"
    if not cache_policy.ticket_current(contract, user_id):
        return None, "ticket_stale"
    if len(question.strip()) < settings.SEMANTIC_CACHE_MIN_QUESTION_CHARS:
        return None, "question_too_short"
    if normalize_question(question) != normalize_question(contract["query"]):
        return None, "question_mismatch"
    rows = db.query(
        "SELECT * FROM semantic_cache_v2 WHERE user_id=? AND fingerprint=? AND policy_version=?"
        " AND cache_kind='knowledge_semantic'",
        (user_id, fingerprint, cache_policy.VERSION))
    parsed = [_parse_row(r) for r in rows]
    entries = [e for e in parsed
               if not e["expired"] and _entry_valid(e, user_id, contract["revisions"])
               and _matches_contract(e, contract)]
    if not entries:
        return None, _entries_miss_reason(parsed, user_id, contract)
    hit = next((dict(e, score=1.0) for e in entries
                if normalize_question(e["question"]) == normalize_question(question)), None)
    if not hit:
        raw_vec, rw_vec = await _embed_pair(question, contract.get("search_query") or "")
        candidates = [e for e in entries if cache_policy.constraints_match(question, e["question"])]
        if not candidates:
            return None, "no_candidates"
        cand, best_score = match_multi(candidates, raw_vec, rw_vec)
        thr = float(threshold) if threshold is not None else effective_threshold()
        if not cand or best_score < thr:
            return None, "below_threshold"
        if not await _confirm(cand, question, user_id):
            return None, "equivalence_failed"
        hit = cand
    now = datetime.now(timezone.utc).isoformat()
    # 验证器等待期间可能发生覆盖、删除、撤权；复核与计数处于同一短事务。
    with db.transaction() as conn:
        if not cache_policy.ticket_current(contract, user_id, conn):
            return None, "recheck_failed"
        row = conn.execute("SELECT * FROM semantic_cache_v2 WHERE id=? AND user_id=? AND fingerprint=?",
                           (hit["id"], user_id, fingerprint)).fetchone()
        current = _parse_row(dict(row)) if row else None
        if (not current or current["snapshot_id"] != hit["snapshot_id"] or current["expired"]
                or not _entry_valid(current, user_id, contract["revisions"], conn)
                or not _matches_contract(current, contract) or current["answer"] != hit["answer"]):
            return None, "recheck_failed"
        conn.execute("UPDATE semantic_cache_v2 SET hit_count=hit_count+1,last_used_at=? WHERE id=?",
                     (now, hit["id"]))
    return dict(current, score=hit["score"], hit_count=current["hit_count"] + 1, last_used_at=now), ""


def final_event(user_id: str, request_id: str) -> dict:
    """回读某请求的最终缓存事件（hit/outcome/reason/score），供业务侧链路归因。

    网关与业务同进程同库；探针事件 stage='probe' 不在此口径内。
    """
    if not user_id or not request_id:
        return {}
    try:
        row = db.query_one(
            "SELECT hit, outcome, reason, score, latency_ms FROM semantic_cache_events"
            " WHERE user_id=? AND request_id=? AND stage='final' ORDER BY created_at DESC LIMIT 1",
            (user_id, request_id))
        return dict(row) if row else {}
    except Exception:
        return {}


async def _embed_pair(question: str, rewrite: str) -> tuple:
    """原始问与归一化改写并行 embedding；改写与原文相同或为空时复用/置空。"""
    q = (question or "").strip()
    rw = (rewrite or "").strip()
    if not rw or rw == q:
        vec = await _embed(q)
        return vec, (vec if rw == q and rw else [])
    raw_vec, rw_vec = await asyncio.gather(_embed(q), _embed(rw))
    return raw_vec, rw_vec


async def probe(user_id: str, question: str, *, profile_hash: str = "",
                skills_hash: str = "", search_query: str = "") -> Optional[dict]:
    """旧调用兼容：没有完整请求合同的检索前捷径永久旁路。"""
    return None


async def store(user_id: str, question: str, answer: str, sources: Optional[List[dict]] = None,
                *, scope: str = "personal", is_realtime: bool = False,
                contract: Optional[dict] = None, fingerprint: str = "", upstream_id: str = "") -> bool:
    """正常完整答案原子写入 v2；无合同的旧调用不能复活旧缓存。"""
    if is_realtime or scope != "personal" or not _eligible(user_id, contract, fingerprint):
        return False
    q, a = question.strip(), answer.strip()
    if normalize_question(q) != normalize_question(contract["query"]):
        return False
    if len(q) < settings.SEMANTIC_CACHE_MIN_QUESTION_CHARS or len(a) < settings.SEMANTIC_CACHE_MIN_ANSWER_CHARS:
        return False
    from app.services.capability_gap import answer_indicates_failure
    if answer_indicates_failure(a):
        return False
    references = [int(n) for n in re.findall(r"\[来源\s*(\d+)\]", a)]
    if any(n < 1 or n > len(contract["sources"]) for n in references):
        return False
    try:
        kind = contract["decision"]["kind"]
        rw = (contract.get("search_query") or "").strip()
        if kind == "knowledge_semantic":
            raw_vec, rw_vec = await _embed_pair(q, rw)
            if not _vector_valid(raw_vec) or (rw_vec and (not _vector_valid(rw_vec) or len(rw_vec) != len(raw_vec))):
                return False
        else:
            raw_vec, rw_vec = [], []
        now = datetime.now(timezone.utc)
        ttl = min(compute_ttl_seconds(False, 0), int(contract["decision"]["ttl_seconds"]))
        if ttl <= 0:
            return False
        snapshot = {
            "id": str(uuid.uuid4()), "user_id": user_id, "question": q, "question_norm": normalize_question(q),
            "answer": a, "sources": cache_policy.canonical(contract["sources"]),
            "embedding": cache_policy.canonical(raw_vec), "cache_kind": kind, "fingerprint": fingerprint,
            "evidence_hash": contract["evidence_hash"], "revisions": cache_policy.canonical(contract["revisions"]),
            "model": contract["model"], "upstream_id": upstream_id, "profile_hash": contract.get("profile_hash", ""),
            "expires_at": (now + timedelta(seconds=ttl)).isoformat(), "created_at": now.isoformat(),
            "last_used_at": now.isoformat(), "search_query": rw if kind == "knowledge_semantic" else "",
            "query_embedding": cache_policy.canonical(rw_vec), "skills_hash": contract.get("skills_hash", ""),
            "deps": cache_policy.canonical(contract["deps"]), "policy_version": cache_policy.VERSION,
            "context_hash": contract["context_hash"], "request_hash": contract["request_hash"],
            "kb_scope": cache_policy.canonical(contract["kb_scope"]),
            "embedding_identity": contract["embedding_identity"], "snapshot_id": str(uuid.uuid4()),
            "hit_count": 0, "scope": "personal", "is_realtime": 0,
        }
        columns = list(snapshot)
        updates = [k for k in columns if k not in ("id", "user_id", "fingerprint", "question_norm")]
        with db.transaction() as conn:
            if not _eligible(user_id, contract, fingerprint, conn):
                return False
            conn.execute(
                f"INSERT INTO semantic_cache_v2 ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)}) "
                "ON CONFLICT(user_id,fingerprint,question_norm) DO UPDATE SET "
                + ','.join(f"{k}=excluded.{k}" for k in updates), tuple(snapshot.values()))
        _trim(user_id)
        return True
    except Exception as e:
        logger.warning("[网关语义缓存] v2 写入失败: %s", e)
        return False


def _trim(owner_id: str):
    """容量裁剪：某属主条目超出 MAX_ENTRIES 时按 last_used_at 淘汰最久未使用者。"""
    try:
        cap = int(getattr(settings, "SEMANTIC_CACHE_MAX_ENTRIES", 200))
        if cap <= 0:
            return
        n = db.query_one(
            "SELECT COUNT(*) AS n FROM semantic_cache_v2 WHERE user_id = ?", (owner_id,)
        )
        total = int((n or {}).get("n", 0))
        if total <= cap:
            return
        stale = db.query(
            "SELECT id FROM semantic_cache_v2 WHERE user_id = ? ORDER BY last_used_at ASC LIMIT ?",
            (owner_id, total - cap),
        )
        for r in stale:
            db.execute("DELETE FROM semantic_cache_v2 WHERE id = ? AND user_id = ?",
                       (r["id"], owner_id))
    except Exception as e:
        logger.warning("[网关语义缓存] 容量裁剪失败: %s", e)


def purge_expired() -> int:
    """惰性清理：删除所有已过期条目（面板刷新/定时任务可调用）；返回删除条数。"""
    try:
        now = datetime.now(timezone.utc).isoformat()
        return int(db.execute(
            "DELETE FROM semantic_cache_v2 WHERE expires_at != '' AND expires_at <= ?", (now,)
        ) or 0)
    except Exception as e:
        logger.warning("[网关语义缓存] 过期清理失败: %s", e)
        return 0


# ---------------------------------------------------------------------------
# 面板管理（api/chat.py 语义缓存面板）
# ---------------------------------------------------------------------------

def list_entries(user_id: str, limit: int = 50, *, include_public: bool = True) -> List[dict]:
    """列出缓存条目（本人个人域 + 可选公共域，按最近使用倒序，不含 embedding）。"""
    cols = "*"
    rows: List[dict] = []
    if _valid_user(user_id):
        rows += db.query(
            f"SELECT {cols} FROM semantic_cache_v2 WHERE user_id = ? ORDER BY last_used_at DESC LIMIT ?",
            (user_id, int(limit)),
        )
    # v2 不开放跨用户公共答案；兼容参数仅保留调用签名。
    out = []
    seen = set()
    for r in rows:
        e = _parse_row(r)
        if e["id"] in seen:
            continue
        seen.add(e["id"])
        e["invalid_reason"] = _invalid_reason(r, user_id)
        for key in ("embedding", "query_embedding", "deps", "kb_scope", "revisions"):
            e.pop(key, None)
        out.append(e)
    out.sort(key=lambda x: x.get("last_used_at") or "", reverse=True)
    return out[: int(limit)]


def _invalid_reason(row: dict, user_id: str) -> str:
    if row.get("policy_version") != cache_policy.VERSION:
        return "legacy_policy"
    entry = _parse_row(row)
    if entry["expired"]:
        return "expired"
    try:
        if not _entry_valid(entry, user_id, cache_policy.revisions()):
            return "dependency_changed"
        if entry["cache_kind"] == "knowledge_semantic" and entry["embedding_identity"] != cache_policy.embedding_identity():
            return "dependency_changed"
    except Exception:
        return "dependency_unverifiable"
    return ""


def count(user_id: str) -> int:
    """当前用户个人域缓存条目数。"""
    if not _valid_user(user_id):
        return 0
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM semantic_cache_v2 WHERE user_id = ?", (user_id,)
    )
    return int((row or {}).get("n", 0))


def delete_entry(user_id: str, entry_id: str) -> bool:
    """删除当前用户个人域的单条缓存；返回是否删除（公共域条目不允许普通用户删除）。"""
    if not _valid_user(user_id) or not entry_id:
        return False
    try:
        n = db.execute(
            "DELETE FROM semantic_cache_v2 WHERE id = ? AND user_id = ?", (entry_id, user_id)
        )
        return bool(n)
    except Exception as e:
        logger.warning("[网关语义缓存] 删除条目失败: %s", e)
        return False


def clear(user_id: str) -> int:
    """清空当前用户个人域的全部缓存；返回删除条数（不影响公共域）。"""
    if not _valid_user(user_id):
        return 0
    try:
        return int(db.execute("DELETE FROM semantic_cache_v2 WHERE user_id = ?", (user_id,)) or 0)
    except Exception as e:
        logger.warning("[网关语义缓存] 清空失败: %s", e)
        return 0


# ---------------------------------------------------------------------------
# 监控埋点与聚合（可观测性业务指标：命中率/节省/空间/语义详情）
# ---------------------------------------------------------------------------

def record_event(*, user_id: str = "", scope: str = "personal", hit: bool,
                 entry_id: str = "", score: Optional[float] = None,
                 latency_ms: int = 0, est_tokens: int = 0, saved_tokens: int = 0,
                 question: str = "", outcome: str = "", reason: str = "",
                 validation_ms: int = 0, request_id: str = "", gateway_log_id: str = "",
                 stage: str = "final") -> Optional[str]:
    """记录一次缓存命中/未命中事件（失败静默不阻断主链路）。

    返回事件 id：miss 事件供上游成功后按真实 usage 补记 est_tokens。
    """
    try:
        from app.core.log_setup import redact_log_text
        eid = str(uuid.uuid4())
        db.execute(
            "INSERT INTO semantic_cache_events (id, created_at, user_id, scope, hit,"
            " entry_id, score, latency_ms, est_tokens, saved_tokens, question,outcome,reason,validation_ms,"
            " policy_version,request_id,gateway_log_id,stage,attempt_count)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)"
            " ON CONFLICT(user_id,request_id) WHERE stage='final' AND request_id<>'' DO UPDATE SET"
            " hit=excluded.hit,outcome=excluded.outcome,reason=excluded.reason,entry_id=excluded.entry_id,"
            " score=excluded.score,latency_ms=semantic_cache_events.latency_ms+excluded.latency_ms,"
            " validation_ms=semantic_cache_events.validation_ms+excluded.validation_ms,"
            " gateway_log_id=excluded.gateway_log_id,est_tokens=excluded.est_tokens,saved_tokens=excluded.saved_tokens,"
            " attempt_count=semantic_cache_events.attempt_count+1",
            (eid, datetime.now().isoformat(), user_id or "", "personal",
             1 if hit else 0, entry_id or "", float(score) if score is not None else 0.0,
             int(latency_ms or 0), int(est_tokens or 0), int(saved_tokens or 0),
             redact_log_text((question or "")[:120]), outcome or ("hit" if hit else "miss"),
             reason, int(validation_ms or 0), cache_policy.VERSION, request_id or "", gateway_log_id or "", stage))
        if request_id and stage == "final":
            row = db.query_one("SELECT id FROM semantic_cache_events WHERE user_id=? AND request_id=? AND stage='final'",
                               (user_id or "", request_id))
            return row["id"] if row else None
        return eid
    except Exception as e:
        logger.warning("[网关语义缓存] 监控事件记录失败: %s", e)
        return None


def update_event_tokens(event_id: str, est_tokens: int) -> None:
    """上游成功后按本次真实 usage 补记 miss 事件的 est_tokens（失败静默）。"""
    if not event_id:
        return
    try:
        db.execute("UPDATE semantic_cache_events SET est_tokens = ? WHERE id = ?",
                   (int(est_tokens or 0), event_id))
    except Exception as e:
        logger.warning("[网关语义缓存] 事件 Token 补记失败: %s", e)


def monitor_stats(days: int = 7) -> dict:
    """当前政策按请求去重；仅关联缓存 miss 的网关日志，不以非配对均值冒充收益。

    空间为全部条目字段的 UTF-8 载荷字节，不含 SQLite 页与索引开销。
    """
    from app.core.log_setup import redact_log_text
    days = max(1, int(days or 7))
    since = (datetime.now() - timedelta(days=days - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0).isoformat()
    ev = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(hit), 0) AS hits,"
        " AVG(CASE WHEN hit = 1 THEN latency_ms END) AS hit_latency,"
        " COALESCE(SUM(saved_tokens), 0) AS saved_tokens"
        " FROM semantic_cache_events WHERE created_at >= ? AND outcome IN ('hit','miss')"
        " AND policy_version=? AND stage='final'", (since, cache_policy.VERSION)) or {}
    total_ev = int(ev.get("n") or 0)
    hits = int(ev.get("hits") or 0)
    hit_latency = float(ev.get("hit_latency") or 0)
    miss = db.query_one(
        "SELECT COUNT(*) AS n, AVG(g.latency_ms) AS latency, AVG(g.total_tokens) AS tokens"
        " FROM semantic_cache_events e JOIN gateway_logs g ON g.id=e.gateway_log_id"
        " WHERE e.created_at>=? AND e.policy_version=? AND e.stage='final' AND e.outcome='miss'"
        " AND g.status='ok' AND g.total_tokens>0", (since, cache_policy.VERSION)) or {}
    miss_latency = float(miss.get("latency") or 0)
    miss_tokens = float(miss.get("tokens") or 0)
    columns = [r["name"] for r in db.query("PRAGMA table_info(semantic_cache_v2)")]
    payload_size = "+".join(f"COALESCE(LENGTH(CAST({c} AS BLOB)),0)" for c in columns)
    space = db.query_one(f"SELECT COUNT(*) AS n, COALESCE(SUM({payload_size}),0) AS bytes FROM semantic_cache_v2") or {}
    pub = db.query_one(
        "SELECT COUNT(*) AS n FROM semantic_cache_v2 WHERE user_id = ?", (PUBLIC_USER,)) or {}
    expired = db.query_one(
        "SELECT COUNT(*) AS n FROM semantic_cache_v2 WHERE expires_at != '' AND expires_at <= ?",
        (datetime.now(timezone.utc).isoformat(),)) or {}
    daily_rows = db.query(
        "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS n, COALESCE(SUM(hit), 0) AS hits,"
        " COALESCE(SUM(saved_tokens), 0) AS saved_tokens FROM semantic_cache_events"
        " WHERE created_at >= ? AND outcome IN ('hit','miss') AND policy_version=? AND stage='final'"
        " GROUP BY day ORDER BY day", (since, cache_policy.VERSION))
    daily = [{"day": r["day"], "hits": int(r["hits"]), "misses": int(r["n"]) - int(r["hits"]),
              "hit_rate": round(int(r["hits"]) / int(r["n"]), 4) if r["n"] else 0.0,
              "saved_tokens": None} for r in daily_rows]
    entries = []
    for r in db.query(
            "SELECT * FROM semantic_cache_v2"
            " ORDER BY hit_count DESC, last_used_at DESC LIMIT 50"):
        entries.append({
            "id": r["id"],
            "question": redact_log_text((r.get("question") or "").replace("\n", " ")[:80]),
            "answer": redact_log_text((r.get("answer") or "").replace("\n", " ")[:160]),
            "hit_count": int(r.get("hit_count") or 0),
            "scope": r.get("scope") or "personal",
            "ttl_label": ttl_label(bool(r.get("is_realtime")), r.get("hit_count") or 0),
            "expired": _is_expired(r.get("expires_at") or ""),
            "last_used_at": (r.get("last_used_at") or "")[:16],
            "created_at": r.get("created_at"), "expires_at": r.get("expires_at"),
            "cache_kind": r.get("cache_kind"), "evidence_hash": r.get("evidence_hash"),
            "model": r.get("model"), "policy_version": r.get("policy_version"),
            "invalid_reason": _invalid_reason(r, r["user_id"]),
        })
    n_space = int(space.get("n") or 0)
    reasons = db.query("SELECT outcome,reason,COUNT(*) AS count FROM semantic_cache_events "
                       "WHERE created_at>=? AND policy_version=? AND stage='final' AND reason<>''"
                       " GROUP BY outcome,reason", (since, cache_policy.VERSION))
    bypasses = sum(r["count"] for r in reasons if r["outcome"] == "bypass")
    return {
        "policy_version": cache_policy.VERSION, "reasons": reasons,
        "days": days,
        "enabled": semantic_cache_enabled(),
        "overview": {
            "requests": total_ev, "hits": hits, "misses": total_ev - hits,
            "bypasses": bypasses, "bypass_rate": round(bypasses / max(1, total_ev + bypasses), 4),
            "savings_are_estimates": False, "savings_status": "unmeasured",
            "hit_rate": round(hits / total_ev, 4) if total_ev else 0.0,
            "saved_time_ms": None, "saved_tokens": None,
        },
        "comparison": {
            "hit_avg_latency_ms": round(hit_latency, 1),
            "miss_avg_latency_ms": round(miss_latency, 1),
            "hit_tokens": 0, "auxiliary_tokens": None,
            "miss_avg_tokens": round(miss_tokens, 1),
            "miss_samples": int(miss.get("n") or 0),
        },
        "space": {
            "entries": n_space,
            "bytes": int(space.get("bytes") or 0),
            "mb": round(int(space.get("bytes") or 0) / 1048576, 3),
            "public_entries": int(pub.get("n") or 0),
            "personal_entries": max(0, n_space - int(pub.get("n") or 0)),
            "expired_entries": int(expired.get("n") or 0),
        },
        "daily": daily,
        "entries": entries,
    }


def stats(user_id: str) -> dict:
    """语义缓存面板概览：开关/阈值/本人条目数/公共条目数/累计命中。"""
    own = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(hit_count), 0) AS hits"
        " FROM semantic_cache_v2 WHERE user_id = ?",
        (user_id,) if _valid_user(user_id) else ("__none__",),
    )
    pub = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(hit_count), 0) AS hits"
        " FROM semantic_cache_v2 WHERE user_id = ?",
        (PUBLIC_USER,),
    )
    valid = _valid_user(user_id)
    return {
        "enabled": semantic_cache_enabled(),
        "threshold": effective_threshold(),
        "policy_version": cache_policy.VERSION, "signing_ready": bool(cache_policy.signing_key()),
        "public_enabled": False, "probe_enabled": True,
        "hard_ttl_seconds": compute_ttl_seconds(False, 0),
        "count": int((own or {}).get("n", 0)) if valid else 0,
        "total_hits": int((own or {}).get("hits", 0)) if valid else 0,
        "public_count": int((pub or {}).get("n", 0)),
        "public_hits": int((pub or {}).get("hits", 0)),
        "ttl": {
            "realtime_hours": 0, "cold_days": 1, "warm_days": 1, "hot_days": 1,
            "sliding": False,
        },
    }
