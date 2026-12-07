"""
见字如面 - RAG 测试集构建流水线（候选池 + 人工审核）

两条候选来源，产出统一落 eval_case_candidates(status=pending)，人工审核通过后才
进入 eval_cases（不直入，保证测试集质量）：
- generate_from_kb：LLM 基于知识库内容生成用例（扩展输出 expected_source）；
- mine_from_logs：游标后线上问答日志配对（use_knowledge=1、答非空），新增配对
  达量（LOG_MINING_MIN_PAIRS）才触发 LLM 提取期望信号，reference_answer 取真实回答。

设计要点：
- 后台周期任务（lifespan 启停），游标存 runtime_config，重启不重复挖掘；
- 自动构建（run_auto_round）：周期任务每轮按运行时配置决定跑哪些来源，
  开关/间隔改动无需重启即生效；同一时刻只允许一轮在跑（asyncio.Lock）；
- 候选去重：同评测集内问题归一化去重（含已入集用例），日志来源按 message_id
  全局去重（含已拒绝候选，避免反复重提）；
- LLM 辅助路径静默降级：日志挖掘的关键词/来源提取失败仍保留问答对候选；
- 原始文本落库不改写，API 返回前经 redact_log_text 脱敏（单一事实源）。
"""
import asyncio
import json
import logging
import time
import uuid
from datetime import datetime
from typing import List, Optional

from app.config import settings
from app.core import db

logger = logging.getLogger("jianziruyang.testset_builder")

_PERIODIC_TASK: Optional[asyncio.Task] = None
_CURSOR_KEY = "testset_mining_cursor"
_STATUS_KEY = "testset_auto_build_status"
_MINING_DATASET_NAME = "日志挖掘候选集"
_AUTO_DATASET_NAME = "自动生成候选集"
# 单批扫描消息数 / 单轮扫描上限（控制 LLM 成本，剩余日志下轮继续）
_MINING_BATCH = 30
_SCAN_CAP = 300
# 周期任务心跳：开关/间隔改动最多 30s 内被感知
_TICK_SECONDS = 30
# 轮次互斥锁（按事件循环惰性创建，测试中多个 asyncio.run 各自独立）
_ROUND_LOCK: Optional[asyncio.Lock] = None
_ROUND_LOCK_LOOP = None

_KB_GEN_PROMPT = (
    "你是「RAG 评估出题专家」。请基于给定的知识库内容，生成用于检索增强问答评估的用例，"
    "只输出一个 JSON 对象，不要输出任何解释、不要用代码块包裹。格式：\n"
    '{"cases": [{"question": "用户问题", "reference_answer": "基于内容的参考答案",'
    ' "expected_keywords": ["答案应命中的关键词，2-4 个"],'
    ' "expected_source": "答案出处的文档/词条标题（取自内容中的标题）"}]}\n'
    "要求：问题覆盖内容中的不同主题，答案严格忠于内容，关键词取自参考答案，"
    "expected_source 必须是内容中真实出现的标题。"
)

_LOG_EXTRACT_PROMPT = (
    "你是「RAG 评估标注专家」。给定一条线上真实问答（问题 + 助手回答 + 检索来源标题），"
    "请提取用于离线回归评测的期望信号，只输出一个 JSON 对象，不要输出任何解释、"
    "不要用代码块包裹。格式：\n"
    '{"expected_keywords": ["回答中应命中的关键词，2-4 个"],'
    ' "expected_source": "最相关的来源标题（没有则空字符串）"}\n'
    "要求：关键词取自回答本身；expected_source 只能从给定来源标题中选择。"
)


def _now() -> str:
    return datetime.now().isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


def _clean_keywords(value) -> str:
    """关键词列表规范化为 JSON 串（去空白/去重/限量，与 eval_cases 口径一致）。"""
    items = []
    for k in value if isinstance(value, list) else []:
        k = str(k).strip()
        if k and k not in items:
            items.append(k)
    return json.dumps(items[:6], ensure_ascii=False)


def _norm_question(question: str) -> str:
    """问题去重键：去全部空白 + 小写（「怎么 泡 枸杞?」与「怎么泡枸杞？」视为同题）。"""
    return "".join(str(question or "").lower().split())


def _question_index(dataset_id: str) -> set:
    """该评测集已占用的问题键（待审/已通过候选 + 已入集用例；已拒绝的不占用）。"""
    keys = set()
    for sql in (
        "SELECT question FROM eval_case_candidates WHERE dataset_id = ? AND status != 'rejected'",
        "SELECT question FROM eval_cases WHERE dataset_id = ?",
    ):
        for r in db.query(sql, (dataset_id,)):
            k = _norm_question(r.get("question"))
            if k:
                keys.add(k)
    return keys


def _mined_message_ids() -> set:
    """已被挖掘过的助手消息 id（跨评测集、含已拒绝，避免同一条日志反复进候选池）。"""
    ids = set()
    for r in db.query("SELECT source_ref FROM eval_case_candidates WHERE origin = 'log_mining'"):
        try:
            ref = json.loads(r.get("source_ref") or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        mid = (ref or {}).get("message_id") if isinstance(ref, dict) else None
        if mid:
            ids.add(str(mid))
    return ids


def _insert_candidate(dataset_id: str, kb_id: str, origin: str, question: str,
                      reference_answer: str, expected_keywords, expected_source: str,
                      source_ref: dict, user_id: str, seen: Optional[set] = None) -> Optional[dict]:
    """写入一条 pending 候选；传入 seen 时按问题键去重，重复返回 None（不写库）。"""
    key = _norm_question(question)
    if seen is not None:
        if key in seen:
            return None
        seen.add(key)
    cid = _new_id()
    db.execute(
        "INSERT INTO eval_case_candidates (id, dataset_id, kb_id, origin, question,"
        " reference_answer, expected_keywords, expected_source, source_ref, status,"
        " created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?, 'pending', ?, ?)",
        (cid, dataset_id, kb_id, origin, question[:500],
         (reference_answer or "").strip()[:2000],
         _clean_keywords(expected_keywords), (expected_source or "").strip()[:200],
         json.dumps(source_ref or {}, ensure_ascii=False), user_id, _now()),
    )
    return {"id": cid, "dataset_id": dataset_id, "origin": origin, "question": question[:500]}


# ---------------------------------------------------------------------------
# 来源一：LLM 基于知识库生成（产出候选，不直入评测集）
# ---------------------------------------------------------------------------
async def generate_from_kb(dataset_id: str, kb_id: str, count: int, user: dict) -> dict:
    """基于知识库内容 LLM 生成候选用例（pending，待人工审核入集）。"""
    from app.services import wiki
    from app.services.kb_content import build_kb_context

    if not db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
        raise ValueError("评测集不存在")
    kb = db.query_one("SELECT id, name FROM knowledge_bases WHERE id = ?", (kb_id,))
    if not kb:
        raise ValueError("知识库不存在")
    count = max(1, min(20, int(count or 5)))
    seen = _question_index(dataset_id)
    context = build_kb_context(kb_id, 8000)
    if not context.strip():
        raise ValueError("知识库暂无内容，无法自动生成评估用例")
    messages = [
        {"role": "system", "content": _KB_GEN_PROMPT},
        {"role": "user",
         "content": f"【知识库】{kb['name']}\n\n【内容】\n{context}\n\n请生成 {count} 个用例。"},
    ]
    raw = await wiki._llm_complete(messages)
    data = wiki._extract_json(raw)
    items = data.get("cases") or []
    created = []
    user_id = (user or {}).get("id") or (user or {}).get("username") or ""
    duplicated = 0
    for item in items[:count]:
        if not isinstance(item, dict) or not (item.get("question") or "").strip():
            continue
        row = _insert_candidate(
            dataset_id, kb_id, "llm_gen", item["question"].strip(),
            item.get("reference_answer") or "", item.get("expected_keywords") or [],
            item.get("expected_source") or "",
            {"kb_id": kb_id, "kb_name": kb["name"]}, user_id, seen=seen,
        )
        if row is None:
            duplicated += 1
            continue
        created.append(row)
    if not created:
        raise ValueError("LLM 未产出新用例（返回为空或问题与已有用例重复），请重试或更换知识库")
    logger.info("[测试集构建] KB=%s 生成候选 %d 条，去重跳过 %d 条（dataset=%s）",
                kb_id, len(created), duplicated, dataset_id)
    return {"created": len(created), "duplicated": duplicated, "candidates": created}


# ---------------------------------------------------------------------------
# 来源二：线上日志挖掘（达量触发，游标推进）
# ---------------------------------------------------------------------------
def _source_titles(sources_json: str) -> List[str]:
    """从消息 sources JSON 提取来源标题（expected_source 候选池）。"""
    try:
        sources = json.loads(sources_json or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    titles = []
    for s in sources if isinstance(sources, list) else []:
        if not isinstance(s, dict):
            continue
        for t in (s.get("document_title"), s.get("wiki_title"), s.get("kb_name")):
            t = (t or "").strip()
            if t and t not in titles:
                titles.append(t)
        for c in s.get("chunks") or []:
            if isinstance(c, dict):
                t = (c.get("wiki_title") or "").strip()
                if t and t not in titles:
                    titles.append(t)
    return titles[:6]


# 中断回答的占位文案（chat.py 停止生成时追写），不能当参考答案入集
_INTERRUPT_MARKER = "[生成已中断"
_LOG_WHERE = (
    "role = 'assistant' AND use_knowledge = 1 AND content != ''"
    " AND COALESCE(interrupted, 0) = 0"
    f" AND content NOT LIKE '%{_INTERRUPT_MARKER}%'"
)


def _log_batch(cursor: str, batch: int) -> List[dict]:
    """游标后一批可用助手消息（知识问答、非空、未中断）。"""
    where = _LOG_WHERE
    params: list = []
    if cursor:
        where += " AND created_at > ?"
        params.append(cursor)
    return db.query(
        f"SELECT message_id, session_id, content, sources, created_at FROM chat_messages"
        f" WHERE {where} ORDER BY created_at ASC LIMIT ?", (*params, batch))


def _pairs_from_msgs(msgs: List[dict]) -> List[dict]:
    """助手消息 + 紧邻的上一条用户问 → 问答配对（无用户问的丢弃）。"""
    pairs = []
    for m in msgs:
        q = db.query_one(
            "SELECT content FROM chat_messages WHERE session_id = ? AND role = 'user'"
            " AND seq < (SELECT seq FROM chat_messages WHERE message_id = ?)"
            " ORDER BY seq DESC LIMIT 1",
            (m["session_id"], m["message_id"]))
        question = ((q or {}).get("content") or "").strip()
        if not question:
            continue
        pairs.append({
            "message_id": m["message_id"], "session_id": m["session_id"],
            "question": question, "answer": m["content"],
            "titles": _source_titles(m.get("sources") or "[]"),
            "created_at": m["created_at"],
        })
    return pairs


def _scan_log_pairs(cursor: str, want: int, batch: int = _MINING_BATCH) -> dict:
    """从游标向后按批扫描，累计有效配对直到达量或日志扫尽（上限 _SCAN_CAP 条）。

    只扫固定首批时，若首批有效配对不足阈值就永不推进游标，首批之后的日志永远
    扫不到（死区）。故扫描游标逐批推进，但持久游标仅在达量产出后推进（未达量时
    不推进，等日志积累后重扫，不丢配对）。
    """
    pairs: List[dict] = []
    scanned = 0
    scan_cursor = cursor
    while scanned < _SCAN_CAP:
        msgs = _log_batch(scan_cursor, batch)
        if not msgs:
            break
        scanned += len(msgs)
        scan_cursor = max(m.get("created_at") or "" for m in msgs)
        pairs.extend(_pairs_from_msgs(msgs))
        if len(pairs) >= want or len(msgs) < batch:
            break
    return {"pairs": pairs, "scanned": scanned, "last_created_at": scan_cursor}


def _ensure_named_dataset(dataset_id: Optional[str], name: str, description: str) -> str:
    """指定数据集则校验存在；缺省创建/复用同名候选集 (kind=rag)。"""
    if dataset_id:
        if not db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
            raise ValueError("评测集不存在")
        return dataset_id
    row = db.query_one(
        "SELECT id FROM eval_datasets WHERE name = ? AND kind = 'rag'", (name,))
    if row:
        return row["id"]
    ds_id = _new_id()
    db.execute(
        "INSERT INTO eval_datasets (id, name, description, kind, created_at)"
        " VALUES (?,?,?,?,?)", (ds_id, name, description, "rag", _now()))
    return ds_id


def _ensure_mining_dataset(dataset_id: Optional[str]) -> str:
    return _ensure_named_dataset(
        dataset_id, _MINING_DATASET_NAME,
        "线上问答日志自动挖掘的候选测试集（人工审核后入集）")


async def _extract_log_signals(pair: dict) -> dict:
    """LLM 从真实问答提取期望关键词/来源；失败静默降级为空信号。"""
    from app.services import wiki
    titles = pair.get("titles") or []
    messages = [
        {"role": "system", "content": _LOG_EXTRACT_PROMPT},
        {"role": "user", "content": (
            f"【问题】{pair['question'][:500]}\n\n【回答】{pair['answer'][:1500]}\n\n"
            f"【来源标题】{json.dumps(titles, ensure_ascii=False) if titles else '（无）'}")},
    ]
    try:
        raw = await asyncio.wait_for(wiki._llm_complete(messages), timeout=30)
        data = wiki._extract_json(raw)
        source = str(data.get("expected_source") or "").strip()
        # 来源只能取自真实标题（防 LLM 编造）
        if source and titles and source not in titles:
            source = next((t for t in titles if source in t or t in source), "")
        return {"expected_keywords": data.get("expected_keywords") or [],
                "expected_source": source}
    except Exception as e:
        logger.warning("[测试集构建] 日志期望信号提取失败（降级空信号）msg=%s: %s",
                       pair.get("message_id"), e)
        return {"expected_keywords": [], "expected_source": ""}


def _round_lock() -> asyncio.Lock:
    """当前事件循环的轮次锁（跨循环重建，避免绑定已关闭的 loop）。"""
    global _ROUND_LOCK, _ROUND_LOCK_LOOP
    loop = asyncio.get_running_loop()
    if _ROUND_LOCK is None or _ROUND_LOCK_LOOP is not loop:
        _ROUND_LOCK = asyncio.Lock()
        _ROUND_LOCK_LOOP = loop
    return _ROUND_LOCK


def _min_pairs() -> int:
    return max(1, int(getattr(settings, "LOG_MINING_MIN_PAIRS", 20)))


async def mine_from_logs(dataset_id: Optional[str] = None) -> dict:
    """挖掘一轮线上日志候选（周期任务与手动触发共用入口）。

    新增配对不足 LOG_MINING_MIN_PAIRS 时不触发（游标不推进，等待积累）；
    达量后逐对提取期望信号写候选，游标推进到本轮扫过的最大 created_at。
    已有一轮在跑时直接返回 busy（不排队，避免周期任务与手动触发堆叠、游标竞态）。
    """
    lock = _round_lock()
    if lock.locked():
        return {"triggered": False, "busy": True, "pairs": 0, "created": 0,
                "min_pairs": _min_pairs()}
    async with lock:
        return await _mine_locked(dataset_id)


async def _mine_locked(dataset_id: Optional[str]) -> dict:
    from app.services.config_manager import runtime_config

    if dataset_id and not db.query_one(
            "SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
        raise ValueError("评测集不存在")
    cursor = str(runtime_config.get(_CURSOR_KEY) or "")
    min_pairs = _min_pairs()
    scan = await asyncio.to_thread(_scan_log_pairs, cursor, min_pairs)
    pairs = scan["pairs"]
    if len(pairs) < min_pairs:
        return {"triggered": False, "pairs": len(pairs), "min_pairs": min_pairs,
                "created": 0, "scanned": scan["scanned"]}
    ds_id = _ensure_mining_dataset(dataset_id)
    seen = _question_index(ds_id)
    mined = _mined_message_ids()
    created, skipped = 0, 0
    for pair in pairs:
        # 去重前置到 LLM 提取之前，重复配对不花推理成本
        if pair["message_id"] in mined or _norm_question(pair["question"]) in seen:
            skipped += 1
            continue
        signals = await _extract_log_signals(pair)
        row = _insert_candidate(
            ds_id, "", "log_mining", pair["question"], pair["answer"],
            signals["expected_keywords"], signals["expected_source"],
            {"message_id": pair["message_id"], "session_id": pair["session_id"],
             "titles": pair.get("titles") or []}, "system", seen=seen,
        )
        if row is None:
            skipped += 1
            continue
        created += 1
    new_cursor = scan["last_created_at"]
    if new_cursor > cursor:
        runtime_config.set(_CURSOR_KEY, new_cursor)
    logger.info("[测试集构建] 日志挖掘 %d 对 → 候选 %d 条，去重跳过 %d 条（dataset=%s）",
                len(pairs), created, skipped, ds_id)
    return {"triggered": True, "pairs": len(pairs), "created": created,
            "skipped": skipped, "scanned": scan["scanned"], "dataset_id": ds_id}


# ---------------------------------------------------------------------------
# 候选审核（通过后入 eval_cases，origin 继承）
# ---------------------------------------------------------------------------
def _candidate_to_dict(row: dict, redact: bool = True) -> dict:
    from app.core.log_setup import redact_log_text
    d = dict(row)
    try:
        d["expected_keywords"] = json.loads(d.get("expected_keywords") or "[]")
    except (json.JSONDecodeError, TypeError):
        d["expected_keywords"] = []
    try:
        d["source_ref"] = json.loads(d.get("source_ref") or "{}")
    except (json.JSONDecodeError, TypeError):
        d["source_ref"] = {}
    try:
        d["agent_spec"] = json.loads(d.get("agent_spec") or "{}")
    except (json.JSONDecodeError, TypeError):
        d["agent_spec"] = {}
    if redact:
        d["question"] = redact_log_text(d.get("question") or "")
        d["reference_answer"] = redact_log_text(d.get("reference_answer") or "")
    return d


def list_candidates(dataset_id: str = "", status: str = "",
                    limit: int = 50, offset: int = 0) -> dict:
    """候选列表（分页 + 状态计数；返回前脱敏，原始落库不改写）。"""
    where, params = "1=1", []
    if dataset_id:
        where += " AND dataset_id = ?"
        params.append(dataset_id)
    if status:
        where += " AND status = ?"
        params.append(status)
    total = int((db.query_one(
        f"SELECT COUNT(*) AS n FROM eval_case_candidates WHERE {where}", tuple(params)
    ) or {}).get("n") or 0)
    rows = db.query(
        f"SELECT * FROM eval_case_candidates WHERE {where}"
        " ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (*params, max(1, min(200, limit)), max(0, offset)))
    counts = {r["status"]: r["n"] for r in db.query(
        "SELECT status, COUNT(*) AS n FROM eval_case_candidates GROUP BY status")}
    return {"items": [_candidate_to_dict(r) for r in rows], "total": total,
            "pending_count": int(counts.get("pending") or 0)}


def approve_candidate(candidate_id: str, user: dict, edits: Optional[dict] = None) -> dict:
    """审核通过：可编辑字段后写入 eval_cases（origin 继承），候选标记 approved。"""
    row = db.query_one("SELECT * FROM eval_case_candidates WHERE id = ?", (candidate_id,))
    if not row:
        raise ValueError("候选不存在")
    if row["status"] != "pending":
        raise ValueError("候选已审核，不能重复操作")
    if not db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (row["dataset_id"],)):
        raise ValueError("候选所属评测集已删除")
    edits = edits or {}
    question = str(edits.get("question") or row["question"]).strip()
    if not question:
        raise ValueError("用例问题不能为空")
    reference = str(edits.get("reference_answer")
                    if edits.get("reference_answer") is not None
                    else row["reference_answer"])
    keywords = edits.get("expected_keywords")
    keywords_json = (_clean_keywords(keywords) if keywords is not None
                     else row["expected_keywords"])
    source = str(edits.get("expected_source")
                 if edits.get("expected_source") is not None
                 else row["expected_source"])
    # Agent 结构化规格：审核时可编辑/补标；提供即校验并升级 schema_version=2
    spec_raw = edits.get("agent_spec")
    if spec_raw is None:
        try:
            spec_raw = json.loads(row.get("agent_spec") or "{}")
        except (json.JSONDecodeError, TypeError):
            spec_raw = {}
    spec_json, schema_version, tools_json = "{}", 1, "[]"
    if isinstance(spec_raw, dict) and spec_raw:
        from app.services import agent_eval_store
        spec = agent_eval_store.validate_agent_spec(spec_raw, question, reference)
        spec_json = json.dumps(spec, ensure_ascii=False)
        schema_version = 2
        tools_json = json.dumps(spec.get("expected_tools") or [], ensure_ascii=False)
    case_id = _new_id()
    db.execute(
        "INSERT INTO eval_cases (id, dataset_id, question, expected_keywords,"
        " reference_answer, expected_source, origin, created_at,"
        " agent_spec, schema_version, expected_tools)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (case_id, row["dataset_id"], question[:500], keywords_json,
         reference[:2000], source[:200], row["origin"], _now(),
         spec_json, schema_version, tools_json),
    )
    user_id = (user or {}).get("id") or (user or {}).get("username") or ""
    db.execute(
        "UPDATE eval_case_candidates SET status = 'approved', review_note = ?,"
        " reviewed_at = ?, reviewed_by = ? WHERE id = ?",
        (str(edits.get("review_note") or "")[:500], _now(), user_id, candidate_id),
    )
    # BadCase 来源候选审核入集后回填 case_id，建立修复验证闭环（失败不阻断审核）
    if row["origin"] == "badcase":
        try:
            ref = json.loads(row.get("source_ref") or "{}")
            if isinstance(ref, dict) and ref.get("badcase_id"):
                from app.services import badcase
                badcase.link_approved_case(ref["badcase_id"], case_id)
        except (json.JSONDecodeError, TypeError, ValueError) as e:
            logger.warning("[测试集构建] BadCase 闭环回填失败 candidate=%s: %s", candidate_id, e)
    return {"case_id": case_id, "dataset_id": row["dataset_id"], "origin": row["origin"]}


def reject_candidate(candidate_id: str, user: dict, note: str = "") -> dict:
    """审核拒绝（不入集，保留记录可追溯）。"""
    row = db.query_one("SELECT id, status FROM eval_case_candidates WHERE id = ?", (candidate_id,))
    if not row:
        raise ValueError("候选不存在")
    if row["status"] != "pending":
        raise ValueError("候选已审核，不能重复操作")
    user_id = (user or {}).get("id") or (user or {}).get("username") or ""
    db.execute(
        "UPDATE eval_case_candidates SET status = 'rejected', review_note = ?,"
        " reviewed_at = ?, reviewed_by = ? WHERE id = ?",
        ((note or "")[:500], _now(), user_id, candidate_id),
    )
    return {"id": candidate_id, "status": "rejected"}


def batch_approve(candidate_ids: List[str], user: dict) -> dict:
    """批量通过（仅处理 pending；逐条隔离，单条失败不影响其余）。"""
    approved, skipped = 0, 0
    for cid in candidate_ids or []:
        try:
            approve_candidate(cid, user)
            approved += 1
        except ValueError:
            skipped += 1
    return {"approved": approved, "skipped": skipped}


# ---------------------------------------------------------------------------
# 自动构建配置 + 周期任务（lifespan 启停；测试环境不启动，显式调用 run_auto_round）
# ---------------------------------------------------------------------------
def mining_enabled() -> bool:
    """日志挖掘生效开关：运行时覆盖 > .env 默认"""
    from app.services.config_manager import runtime_config
    value = runtime_config.get("testset_mining_enabled")
    default = bool(getattr(settings, "TESTSET_MINING_ENABLED", True))
    return default if value is None else bool(value)


def _cfg_int(value, default: int, low: int, high: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(low, min(high, n))


def auto_config() -> dict:
    """自动构建生效配置（运行时覆盖 > .env 默认）。

    两个来源各自开关：mining_enabled 兼容存量键 testset_mining_enabled；
    kb_gen_enabled 默认关（需先选知识库，避免未配置就烧 LLM）。
    """
    from app.services.config_manager import runtime_config
    return {
        "mining_enabled": mining_enabled(),
        "kb_gen_enabled": bool(runtime_config.get("testset_auto_gen_enabled") or False),
        "kb_id": str(runtime_config.get("testset_auto_gen_kb_id") or ""),
        "dataset_id": str(runtime_config.get("testset_auto_gen_dataset_id") or ""),
        "count": _cfg_int(runtime_config.get("testset_auto_gen_count"), 5, 1, 20),
        "interval_seconds": _cfg_int(
            runtime_config.get("testset_auto_interval_seconds"),
            int(getattr(settings, "TESTSET_MINING_INTERVAL_SECONDS", 3600)), 60, 86400),
        "min_pairs": _min_pairs(),
        "actor_user_id": str(runtime_config.get("testset_auto_actor") or ""),
    }


def auto_enabled() -> bool:
    cfg = auto_config()
    return bool(cfg["mining_enabled"] or cfg["kb_gen_enabled"])


def save_auto_config(payload: dict, user: dict) -> dict:
    """保存自动构建配置（运维页入口）；启用 KB 生成时必选存在的知识库。"""
    from app.services.config_manager import runtime_config
    p = payload or {}
    kb_gen = bool(p.get("kb_gen_enabled"))
    kb_id = str(p.get("kb_id") or "").strip()
    dataset_id = str(p.get("dataset_id") or "").strip()
    if kb_gen:
        if not kb_id:
            raise ValueError("启用知识库自动生成前请先选择知识库")
        if not db.query_one("SELECT id FROM knowledge_bases WHERE id = ?", (kb_id,)):
            raise ValueError("知识库不存在")
    if dataset_id and not db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
        raise ValueError("评测集不存在")
    runtime_config.set("testset_mining_enabled", bool(p.get("mining_enabled")))
    runtime_config.set("testset_auto_gen_enabled", kb_gen)
    runtime_config.set("testset_auto_gen_kb_id", kb_id)
    runtime_config.set("testset_auto_gen_dataset_id", dataset_id)
    runtime_config.set("testset_auto_gen_count",
                       _cfg_int(p.get("count"), 5, 1, 20))
    runtime_config.set("testset_auto_interval_seconds",
                       _cfg_int(p.get("interval_seconds"),
                                int(getattr(settings, "TESTSET_MINING_INTERVAL_SECONDS", 3600)),
                                60, 86400))
    # 周期任务无请求上下文，LLM 出网归属保存配置的管理员（与在线评测同口径）
    runtime_config.set("testset_auto_actor",
                       str((user or {}).get("id") or (user or {}).get("username") or ""))
    logger.info("[测试集构建] 自动构建配置已更新：mining=%s kb_gen=%s kb=%s interval=%ds",
                bool(p.get("mining_enabled")), kb_gen, kb_id,
                auto_config()["interval_seconds"])
    return auto_config()


def auto_status() -> dict:
    """自动构建运行状态（上次运行/结果/待审数/积压配对数）。"""
    from app.services.config_manager import runtime_config
    st = runtime_config.get(_STATUS_KEY) or {}
    if not isinstance(st, dict):
        st = {}
    cursor = str(runtime_config.get(_CURSOR_KEY) or "")
    where = _LOG_WHERE + (" AND created_at > ?" if cursor else "")
    params = (cursor,) if cursor else ()
    backlog = int((db.query_one(
        f"SELECT COUNT(*) AS n FROM chat_messages WHERE {where}", params) or {}).get("n") or 0)
    pending = int((db.query_one(
        "SELECT COUNT(*) AS n FROM eval_case_candidates WHERE status = 'pending'") or {})
        .get("n") or 0)
    try:
        running = _round_lock().locked()
    except RuntimeError:
        running = False
    return {
        "last_run_at": st.get("last_run_at") or "",
        "last_result": st.get("result") or {},
        "error": st.get("error") or "",
        "backlog_pairs": backlog,
        "pending_count": pending,
        "running": running,
        "periodic_alive": bool(_PERIODIC_TASK and not _PERIODIC_TASK.done()),
    }


def _write_status(result: dict, error: str = "") -> None:
    from app.services.config_manager import runtime_config
    runtime_config.set(_STATUS_KEY, {
        "last_run_at": _now(), "result": result or {}, "error": error or ""})


async def run_auto_round() -> dict:
    """自动构建一轮：按生效配置跑日志挖掘 / KB 生成，两来源失败互相隔离。

    每轮重读配置（而不是启动时快照），因此运行时开关/间隔改动无需重启即生效。
    产出仍全部落 pending 候选池，不直入评测集。
    """
    from app.core import call_context

    cfg = auto_config()
    if not (cfg["mining_enabled"] or cfg["kb_gen_enabled"]):
        return {"enabled": False, "mining": None, "kb_gen": None}
    result = {"enabled": True, "mining": None, "kb_gen": None}
    errors = []
    if cfg["mining_enabled"]:
        try:
            result["mining"] = await mine_from_logs()
        except Exception as e:
            logger.warning("[测试集构建] 自动日志挖掘异常: %s", e)
            errors.append(f"日志挖掘：{e}")
    if cfg["kb_gen_enabled"]:
        if not cfg["kb_id"]:
            errors.append("知识库自动生成：未选择知识库")
        else:
            try:
                ds_id = _ensure_named_dataset(
                    cfg["dataset_id"], _AUTO_DATASET_NAME,
                    "LLM 基于知识库自动生成的候选测试集（人工审核后入集）")
                token = call_context.activate(
                    actor_user_id=cfg["actor_user_id"], origin="background",
                    job_id="testset_auto_build")
                try:
                    gen = await generate_from_kb(
                        ds_id, cfg["kb_id"], cfg["count"], {"id": cfg["actor_user_id"]})
                finally:
                    call_context.deactivate(token)
                result["kb_gen"] = {"created": gen.get("created", 0),
                                    "duplicated": gen.get("duplicated", 0),
                                    "dataset_id": ds_id}
            except Exception as e:
                logger.warning("[测试集构建] 自动 KB 生成异常: %s", e)
                errors.append(f"知识库自动生成：{e}")
    _write_status(result, "；".join(errors))
    logger.info("[测试集构建] 自动构建一轮完成：%s", json.dumps(result, ensure_ascii=False))
    return result


async def _periodic_loop():
    """心跳式调度：每 _TICK_SECONDS 重读一次配置，到点且任一来源启用才跑一轮。"""
    next_run = time.monotonic() + auto_config()["interval_seconds"]
    while True:
        await asyncio.sleep(_TICK_SECONDS)
        cfg = auto_config()
        now = time.monotonic()
        # 间隔调小时立即收敛，不必等满一个旧周期
        next_run = min(next_run, now + cfg["interval_seconds"])
        if now < next_run:
            continue
        if not (cfg["mining_enabled"] or cfg["kb_gen_enabled"]):
            continue        # 停用期间不推进到点时刻：重新启用后一个心跳内即跑
        next_run = now + cfg["interval_seconds"]
        try:
            await run_auto_round()
        except Exception as e:
            logger.warning("[测试集构建] 周期自动构建异常（下轮重试）: %s", e)


def start_periodic() -> None:
    """无条件启动调度循环：启用与否由每轮重读配置决定。

    旧实现在启动时判一次开关：关闭态启动后即使页面重新启用也永不生效（死开关）。
    """
    global _PERIODIC_TASK
    if _PERIODIC_TASK and not _PERIODIC_TASK.done():
        return
    try:
        _PERIODIC_TASK = asyncio.create_task(_periodic_loop())
        cfg = auto_config()
        logger.info("[测试集构建] 自动构建周期任务已启动（间隔 %ds，挖掘=%s，KB 生成=%s，达量阈值 %d 对）",
                    cfg["interval_seconds"], cfg["mining_enabled"],
                    cfg["kb_gen_enabled"], cfg["min_pairs"])
    except RuntimeError:
        logger.warning("[测试集构建] 无运行中的事件循环，周期任务未启动")


async def stop_periodic() -> None:
    global _PERIODIC_TASK
    if _PERIODIC_TASK and not _PERIODIC_TASK.done():
        _PERIODIC_TASK.cancel()
        try:
            await _PERIODIC_TASK
        except (asyncio.CancelledError, Exception):
            pass
    _PERIODIC_TASK = None