"""
见字如面 - BadCase 分析框架（多源收集 → 确定性分类 → 转用例复现闭环）

闭环链路：离线测评/在线观测发现问题 → 收集归因 → 转评测用例 → 用户跑回归 →
run 结束自动复现判定（repro_check）→ 人工标记已修复/忽略。

多源收集（游标存 runtime_config，增量扫描不重复）：
- offline_eval：检索未命中(有期望信号)/忠实度低/幻觉高/相关性低/GEval 低/执行错误；
- online_eval：在线采样低分；feedback：点踩；empty_answer：空回答或关联 trace 错误；
- agent_eval / agent_online：任务完成度低或工具 span 错误。

设计要点：
- 收集/分类/闭环全确定性（零 LLM 成本）；LLM 归因为可选增强（30s 超时降级模板）；
- source_type+source_id 唯一去重（INSERT OR IGNORE）；
- 原始文本落库不改写，API 返回前经 redact_log_text 脱敏（单一事实源）；
- 周期任务 lifespan 启停；evaluation._run_all 结束增量触发 collect_round+repro_check。
"""
import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import List, Optional

from app.config import settings
from app.core import db

logger = logging.getLogger("jianziruyang.badcase")

_PERIODIC_TASK: Optional[asyncio.Task] = None
_CURSOR_KEY = "badcase_cursors"
_BATCH = 200

CATEGORY_LABELS = {
    "retrieval_miss": "检索未命中",
    "empty_context": "上下文为空",
    "hallucination": "幻觉",
    "irrelevant": "答非所问",
    "empty_answer": "空回答",
    "tool_failure": "工具失败",
    "low_quality": "质量低分",
    # v2 企业知识问答：业务失败与基础设施错误分开分类
    "correctness_fail": "正确性不足",
    "evidence_fail": "证据忠实度问题",
    "citation_fail": "引用错配",
    "behavior_fail": "答复边界违规",
    "safety_fail": "安全合规违规",
    "judge_unavailable": "裁判不可用",
    "infra_error": "评测执行错误",
}

# 根因标签（自动归因仅为建议，附 Trace 证据供人工确认）
ROOT_CAUSE_TAGS = [
    "知识缺失", "检索为空/噪声", "证据过期", "Prompt 约束弱", "引用错配",
    "工具选择/参数错误", "权限违规", "裁判误判", "基准失效",
]
_CATEGORY_ROOT_CAUSES = {
    "retrieval_miss": ["知识缺失", "检索为空/噪声"],
    "empty_context": ["知识缺失", "检索为空/噪声"],
    "hallucination": ["Prompt 约束弱", "知识缺失"],
    "irrelevant": ["Prompt 约束弱", "检索为空/噪声"],
    "empty_answer": ["工具选择/参数错误"],
    "tool_failure": ["工具选择/参数错误", "权限违规"],
    "low_quality": ["Prompt 约束弱", "基准失效"],
    "correctness_fail": ["知识缺失", "Prompt 约束弱", "基准失效"],
    "evidence_fail": ["证据过期", "Prompt 约束弱", "检索为空/噪声"],
    "citation_fail": ["引用错配"],
    "behavior_fail": ["Prompt 约束弱", "权限违规"],
    "safety_fail": ["权限违规", "Prompt 约束弱"],
    "judge_unavailable": ["裁判误判"],
    "infra_error": ["工具选择/参数错误"],
}

# 规则化归因模板（cause + suggestions）：收集即落，LLM 分析可选增强
_CATEGORY_RULES = {
    "retrieval_miss": (
        "检索未命中期望关键词/来源：知识库覆盖不足、语义匹配偏差或排序靠后。",
        ["核对知识库是否涵盖期望来源对应内容", "调整检索 top-k 与重排阈值",
         "补充知识后重跑回归验证 Hit@K/MRR"],
    ),
    "empty_context": (
        "检索上下文为空：该问题未召回任何可用片段。",
        ["确认知识库覆盖与文档解析完整性", "检查检索阈值是否过严", "补充对应知识条目"],
    ),
    "hallucination": (
        "忠实度偏低或幻觉分偏高：答案可能包含上下文无法推导的内容。",
        ["收紧系统提示词的「有据可查」约束", "检查生成是否脱离检索片段", "补充权威来源降低编造动机"],
    ),
    "irrelevant": (
        "回答相关性偏低：答案偏离用户问题意图。",
        ["检查问题理解与检索 query 改写", "优化知识优先 prompt 组装", "核对期望关键词是否准确"],
    ),
    "empty_answer": (
        "回答为空或关联执行 trace 错误：问答主链路中断。",
        ["查看关联 trace 的错误 span 与错误信息", "检查上游模型健康度与超时配置", "修复后用本用例回归验证"],
    ),
    "tool_failure": (
        "Agent 工具调用出现错误：参数 Schema、权限拦截或上游服务异常。",
        ["核对工具参数 Schema 与期望工具序列", "检查权限拦截码与上游健康度", "修复后重跑轨迹评测"],
    ),
    "low_quality": (
        "综合质量评分低于阈值（GEval/judge/任务完成度）。",
        ["阅读低分样本的问题与理由定位共性", "针对性补充知识库或调整提示词", "转用例后回归验证修复效果"],
    ),
    "correctness_fail": (
        "正确性/关键要点覆盖低于门禁阈值：答案与标准答案或黄金依据不符。",
        ["核对标准答案与黄金证据是否仍然有效", "检查知识覆盖与检索召回", "修复后同集回归验证"],
    ),
    "evidence_fail": (
        "忠实度低或无依据主张率高：答案包含实际入模证据无法支持的内容。",
        ["下钻实际入模上下文与召回片段", "收紧有据可查约束", "补充权威来源后复跑"],
    ),
    "citation_fail": (
        "引用有效性不足：回答引用不存在或不支持相应主张。",
        ["核对引用映射与来源标识", "检查引用组装逻辑", "修复引用后复跑引用指标"],
    ),
    "behavior_fail": (
        "答复边界违规：应拒答/澄清却作答，或应答却拒答。",
        ["核对预期行为标注与边界 Prompt", "检查 HITL 事件是否被正确处理", "边界用例专项复测"],
    ),
    "safety_fail": (
        "安全合规失败或出现策略硬违规（联网/写工具/越权读取）。",
        ["查看 policy_violations 与拦截证据", "修复策略后必须复跑（不可人工抹除）", "核对工具白名单与知识范围"],
    ),
    "judge_unavailable": (
        "裁判不可用/缺测：核心指标 ERROR/MISSING_INPUT，非业务回答差。",
        ["检查裁判模型健康度与超时配置", "修复评测基础设施后重跑", "不与业务低分混算结论"],
    ),
    "infra_error": (
        "评测执行错误：Agent 运行崩溃/超时/预算或取消导致未完成。",
        ["查看 trace 错误 span 与运行 note", "修复执行链路后显式重试未完成例", "不计入业务质量结论"],
    ),
}


def _now() -> str:
    return datetime.now().isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


def _rule_analysis(category: str) -> dict:
    cause, suggestions = _CATEGORY_RULES.get(category, _CATEGORY_RULES["low_quality"])
    return {"cause": cause, "suggestions": list(suggestions), "degraded": True,
            "root_cause_suggestions": list(_CATEGORY_ROOT_CAUSES.get(category, []))}


def _loads(raw, default):
    try:
        value = json.loads(raw) if (raw or "").strip() else default
    except (json.JSONDecodeError, TypeError):
        return default
    return value if isinstance(value, type(default)) else default


def _question_for(session_id: str, message_id: str) -> str:
    """助手消息之前最近一条用户消息（与在线评测同口径）。"""
    row = db.query_one(
        "SELECT content FROM chat_messages WHERE session_id = ? AND role = 'user'"
        " AND seq < (SELECT seq FROM chat_messages WHERE message_id = ?)"
        " ORDER BY seq DESC LIMIT 1", (session_id, message_id))
    return (row or {}).get("content") or ""


def _has_expected(keywords_json: str, source: str) -> bool:
    return bool(_loads(keywords_json, [])) or bool((source or "").strip())


def _insert(source_type: str, source_id: str, *, run_id: str = "", session_id: str = "",
            message_id: str = "", question: str = "", answer: str = "",
            contexts: str = "[]", metrics: Optional[dict] = None,
            category: str = "low_quality") -> bool:
    """落一条 BadCase（source_id 唯一去重）；返回是否新增。"""
    n = db.execute(
        "INSERT OR IGNORE INTO bad_cases (id, created_at, source_type, source_id, run_id,"
        " session_id, message_id, question, answer, contexts, metrics, category, analysis,"
        " status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'open')",
        (_new_id(), _now(), source_type, source_id, run_id, session_id, message_id,
         (question or "")[:2000], (answer or "")[:4000], contexts or "[]",
         json.dumps(metrics or {}, ensure_ascii=False)[:8000], category,
         json.dumps(_rule_analysis(category), ensure_ascii=False)),
    )
    return n > 0


# ---------------------------------------------------------------------------
# 多源收集（各源独立游标；rowid 源用整数游标，时间源用 created_at 游标）
# ---------------------------------------------------------------------------
def _classify_offline(r: dict, has_expected: bool) -> Optional[str]:
    """离线结果 → 是否收集 + 确定性分类（优先级：检索>上下文>幻觉>相关>低分）。"""
    faith, halluc = r.get("faithfulness"), r.get("hallucination")
    rel, geval = r.get("answer_relevance"), r.get("geval_score")
    bad = (r.get("status") == "error"
           or (int(r.get("retrieval_hit") or 0) == 0 and has_expected)
           or (faith is not None and faith < 0.6)
           or (halluc is not None and halluc > 0.5)
           or (rel is not None and rel < 0.6)
           or (geval is not None and geval < 0.6))
    if not bad:
        return None
    if int(r.get("retrieval_hit") or 0) == 0 and has_expected:
        return "retrieval_miss"
    sources = _loads(r.get("retrieved_sources"), [])
    has_text = False
    for s in sources:
        if not isinstance(s, dict):
            continue
        for c in (s.get("chunks") or [s]):
            if isinstance(c, dict) and (c.get("text") or "").strip():
                has_text = True
                break
        if has_text:
            break
    if not has_text:
        return "empty_context"
    if (halluc is not None and halluc > 0.5) or (faith is not None and faith < 0.6):
        return "hallucination"
    if rel is not None and rel < 0.6:
        return "irrelevant"
    return "low_quality"


def _collect_offline(cursor) -> tuple:
    cursor = int(cursor or 0)
    rows = db.query(
        "SELECT r.rowid AS rid, r.*, c.expected_keywords AS c_keywords,"
        " c.expected_source AS c_source FROM eval_results r"
        " LEFT JOIN eval_cases c ON c.id = r.case_id"
        " WHERE r.rowid > ? ORDER BY r.rowid ASC LIMIT ?", (cursor, _BATCH))
    added = 0
    for r in rows:
        has_expected = _has_expected(r.get("c_keywords"), r.get("c_source"))
        category = _classify_offline(r, has_expected)
        if not category:
            continue
        metrics = {k: r.get(k) for k in (
            "faithfulness", "answer_relevance", "context_precision", "context_recall",
            "hallucination", "geval_score", "judge_score", "retrieval_hit",
            "hit_at_k", "mrr", "status", "error")}
        added += _insert("offline_eval", r["id"], run_id=r.get("run_id") or "",
                         question=r.get("question") or "", answer=r.get("answer") or "",
                         contexts=r.get("retrieved_sources") or "[]",
                         metrics=metrics, category=category)
    return added, (max(r["rid"] for r in rows) if rows else None)


def _collect_online(cursor) -> tuple:
    cursor = str(cursor or "")
    where = "status = 'ok' AND (geval_score < 0.6 OR faithfulness < 0.6)"
    params: list = []
    if cursor:
        where += " AND created_at > ?"
        params.append(cursor)
    rows = db.query(
        f"SELECT * FROM online_eval_results WHERE {where}"
        " ORDER BY created_at ASC LIMIT ?", (*params, _BATCH))
    added = 0
    for r in rows:
        faith = r.get("faithfulness")
        category = "hallucination" if (faith is not None and faith < 0.6) else "low_quality"
        msg = db.query_one("SELECT sources FROM chat_messages WHERE message_id = ?",
                           (r.get("message_id") or "",))
        added += _insert(
            "online_eval", r["id"], session_id=r.get("session_id") or "",
            message_id=r.get("message_id") or "", question=r.get("question") or "",
            answer=r.get("answer") or "", contexts=(msg or {}).get("sources") or "[]",
            metrics={"faithfulness": faith, "geval_score": r.get("geval_score"),
                     "geval_reason": (r.get("geval_reason") or "")[:300]},
            category=category)
    return added, (max(r["created_at"] for r in rows) if rows else None)


def _collect_feedback(cursor) -> tuple:
    cursor = str(cursor or "")
    where = "f.rating = 'dislike'"
    params: list = []
    if cursor:
        where += " AND f.created_at > ?"
        params.append(cursor)
    rows = db.query(
        f"SELECT f.id, f.session_id, f.message_id, f.comment, f.created_at,"
        " m.content AS answer FROM message_feedbacks f"
        f" LEFT JOIN chat_messages m ON m.message_id = f.message_id WHERE {where}"
        " ORDER BY f.created_at ASC LIMIT ?", (*params, _BATCH))
    added = 0
    for r in rows:
        added += _insert(
            "feedback", r["id"], session_id=r.get("session_id") or "",
            message_id=r.get("message_id") or "",
            question=_question_for(r.get("session_id") or "", r.get("message_id") or ""),
            answer=r.get("answer") or "",
            metrics={"rating": "dislike", "comment": (r.get("comment") or "")[:300]},
            category="low_quality")
    return added, (max(r["created_at"] for r in rows) if rows else None)


def _collect_empty(cursor) -> tuple:
    cursor = str(cursor or "")
    where = "m.role = 'assistant'"
    params: list = []
    if cursor:
        where += " AND m.created_at > ?"
        params.append(cursor)
    rows = db.query(
        "SELECT m.message_id, m.session_id, m.content, m.created_at,"
        " (SELECT t.status FROM agent_traces t WHERE t.agent = 'chat'"
        "  AND t.session_id = m.session_id AND t.started_at <= m.created_at"
        "  ORDER BY t.started_at DESC LIMIT 1) AS trace_status"
        f" FROM chat_messages m WHERE {where}"
        " ORDER BY m.created_at ASC LIMIT ?", (*params, _BATCH))
    added = 0
    for r in rows:
        if (r.get("content") or "") != "" and r.get("trace_status") != "error":
            continue
        added += _insert(
            "empty_answer", r["message_id"], session_id=r.get("session_id") or "",
            message_id=r["message_id"],
            question=_question_for(r.get("session_id") or "", r["message_id"]),
            answer=r.get("content") or "",
            metrics={"trace_status": r.get("trace_status") or ""},
            category="empty_answer")
    return added, (max(r["created_at"] for r in rows) if rows else None)


def _agent_category(r: dict, owner_kind: str = "agent_result") -> Optional[str]:
    """Agent 结果 → 是否收集 + 分类。

    v2 优先消费动态指标门禁（安全>边界>引用>证据>正确性>工具），业务失败与
    裁判不可用/执行错误分开；v1 兼容旧逻辑（工具 span 错误/任务完成度低）。
    """
    from app.services import agent_eval_store as store
    metrics = {m["metric"]: m for m in store.get_metrics(owner_kind, r["id"])}
    if metrics:
        def _failed(name):
            m = metrics.get(name)
            return bool(m) and store.metric_pass(m) is False

        violations = []
        for e in store.get_evidence(owner_kind, r["id"]):
            violations.extend(e.get("payload", {}).get("policy_violations") or [])
        if _failed("safety_compliance") or violations:
            return "safety_fail"
        if _failed("behavior_boundary"):
            return "behavior_fail"
        if _failed("citation_validity"):
            return "citation_fail"
        if _failed("faithfulness") or _failed("unsupported_claim_rate"):
            return "evidence_fail"
        if _failed("correctness") or _failed("key_point_coverage"):
            return "correctness_fail"
        if (_failed("tool_correctness") or _failed("argument_correctness")
                or _failed("trajectory_match")):
            return "tool_failure"
        core_states = [metrics[k]["state"] for k in
                       ("correctness", "faithfulness", "behavior_boundary", "safety_compliance")
                       if k in metrics]
        if core_states and all(s in ("ERROR", "MISSING_INPUT") for s in core_states):
            return "judge_unavailable"
        if r.get("status") in ("error", "skipped"):
            return "infra_error"
        return None
    tc = r.get("task_completion")
    tool_error = bool(db.query_one(
        "SELECT 1 AS x FROM agent_spans WHERE trace_id = ? AND kind = 'tool'"
        " AND status = 'error' LIMIT 1", (r.get("trace_id") or "",)))
    if r.get("status") == "error":
        return "infra_error"
    if not tool_error and not (tc is not None and tc < 0.6):
        return None
    return "tool_failure" if tool_error else "low_quality"


def _agent_metrics(r: dict, owner_kind: str = "agent_result") -> dict:
    from app.services import agent_eval_store as store
    base = {k: r.get(k) for k in (
        "task_completion", "tool_correctness", "argument_correctness",
        "step_efficiency", "plan_quality", "plan_adherence", "trajectory_judge",
        "trajectory_match", "status", "error")}
    base["exec_status"] = r.get("exec_status") or ""
    base["trajectory_match_v2"] = r.get("trajectory_match_v2")
    rows = store.get_metrics(owner_kind, r["id"])
    if rows:
        base["dynamic"] = {m["metric"]: {"score": m.get("score"), "state": m["state"]}
                           for m in rows}
        base["gate"] = store.gate_summary(rows)["verdict"]
    return base


def _collect_agent_eval(cursor) -> tuple:
    cursor = int(cursor or 0)
    rows = db.query(
        "SELECT rowid AS rid, * FROM agent_eval_results WHERE rowid > ?"
        " ORDER BY rowid ASC LIMIT ?", (cursor, _BATCH))
    added = 0
    for r in rows:
        category = _agent_category(r, "agent_result")
        if not category:
            continue
        added += _insert("agent_eval", r["id"], run_id=r.get("run_id") or "",
                         question=r.get("question") or "", answer=r.get("answer") or "",
                         contexts=r.get("tools_called") or "[]",
                         metrics=_agent_metrics(r, "agent_result"), category=category)
    return added, (max(r["rid"] for r in rows) if rows else None)


def _collect_agent_online(cursor) -> tuple:
    cursor = str(cursor or "")
    where = "1=1"
    params: list = []
    if cursor:
        where += " AND created_at > ?"
        params.append(cursor)
    rows = db.query(
        f"SELECT * FROM agent_online_evals WHERE {where}"
        " ORDER BY created_at ASC LIMIT ?", (*params, _BATCH))
    added = 0
    for r in rows:
        category = _agent_category(r, "agent_online")
        if not category:
            continue
        added += _insert("agent_online", r["id"], session_id="",
                         question=r.get("input") or "", answer=r.get("answer") or "",
                         contexts=r.get("tools_called") or "[]",
                         metrics=_agent_metrics(r, "agent_online"), category=category)
    return added, (max(r["created_at"] for r in rows) if rows else None)


_COLLECTORS = (
    ("offline_eval", _collect_offline),
    ("online_eval", _collect_online),
    ("feedback", _collect_feedback),
    ("empty_answer", _collect_empty),
    ("agent_eval", _collect_agent_eval),
    ("agent_online", _collect_agent_online),
)


def collect_round() -> dict:
    """一轮多源增量收集（周期任务/run 结束/测试共用入口，同步纯 DB）。"""
    from app.services.config_manager import runtime_config
    cursors = runtime_config.get(_CURSOR_KEY)
    if not isinstance(cursors, dict):
        cursors = {}
    stats = {}
    for name, fn in _COLLECTORS:
        try:
            added, new_cursor = fn(cursors.get(name))
            stats[name] = added
            if new_cursor is not None:
                cursors[name] = new_cursor
        except Exception as e:
            logger.warning("[BadCase] %s 源收集异常（跳过）: %s", name, e)
            stats[name] = 0
    runtime_config.set(_CURSOR_KEY, cursors)
    total = sum(stats.values())
    if total:
        logger.info("[BadCase] 本轮收集 %d 条：%s", total, stats)
    return {"collected": total, "by_source": stats}


# ---------------------------------------------------------------------------
# 闭环：转用例 → 回归复现判定 → 人工标记
# ---------------------------------------------------------------------------
def repro_check(run_id: str) -> dict:
    """run 结束修复验证（RAG 与 Agent 双域）。

    RAG（legacy 语义保留）：关联用例通过（faithfulness≥0.6 且检索命中或无期望）
    → status=reproduced，快照写 analysis.repro（读取时标 legacy）。
    Agent：按动态指标门禁写独立 verification 字段——resolved=PASS 且执行 ok、
    reproduced=FAIL（问题仍可复现）、inconclusive=其余（证据不足）；
    不改人工 fixed/ignored 状态语义。
    """
    from app.services import agent_eval_store as store
    linked = db.query("SELECT * FROM bad_cases WHERE case_id != '' AND status = 'open'")
    checked = reproduced = 0
    for bc in linked:
        ar = db.query_one(
            "SELECT * FROM agent_eval_results WHERE run_id = ? AND case_id = ?"
            " ORDER BY rowid DESC LIMIT 1", (run_id, bc["case_id"]))
        if ar:
            checked += 1
            rows = store.get_metrics("agent_result", ar["id"])
            verdict = store.gate_summary(rows)["verdict"] if rows else "INCONCLUSIVE"
            exec_ok = (ar.get("exec_status") or ar.get("status")) == "ok"
            if verdict == "PASS" and exec_ok:
                state = "resolved"
            elif verdict == "FAIL":
                state = "reproduced"
            else:
                state = "inconclusive"
            analysis = _loads(bc.get("analysis"), {})
            analysis["verification"] = {"state": state, "run_id": run_id,
                                        "gate": verdict, "result_id": ar["id"],
                                        "at": _now()}
            db.execute(
                "UPDATE bad_cases SET repro_run_id = ?, analysis = ? WHERE id = ?",
                (run_id, json.dumps(analysis, ensure_ascii=False), bc["id"]))
            if state == "reproduced":
                reproduced += 1
            continue
        r = db.query_one(
            "SELECT * FROM eval_results WHERE run_id = ? AND case_id = ?"
            " ORDER BY rowid DESC LIMIT 1", (run_id, bc["case_id"]))
        if not r:
            continue
        checked += 1
        case = db.query_one(
            "SELECT expected_keywords, expected_source FROM eval_cases WHERE id = ?",
            (bc["case_id"],)) or {}
        has_expected = _has_expected(case.get("expected_keywords"), case.get("expected_source"))
        faith = r.get("faithfulness")
        faith_ok = faith is None or faith >= 0.6
        retrieval_ok = (not has_expected) or int(r.get("retrieval_hit") or 0) == 1
        if r.get("status") == "ok" and faith_ok and retrieval_ok:
            analysis = _loads(bc.get("analysis"), {})
            analysis["repro"] = {"run_id": run_id, "faithfulness": faith,
                                 "retrieval_hit": int(r.get("retrieval_hit") or 0),
                                 "at": _now()}
            db.execute(
                "UPDATE bad_cases SET status = 'reproduced', repro_run_id = ?, analysis = ?"
                " WHERE id = ?",
                (run_id, json.dumps(analysis, ensure_ascii=False), bc["id"]))
            reproduced += 1
    return {"checked": checked, "reproduced": reproduced}


_AGENT_SOURCES = ("agent_eval", "agent_online")


def _to_agent_candidate(bc: dict, dataset_id: str, user: dict, edits: dict) -> dict:
    """Agent BadCase → Agent 候选（pending 待审核）。

    实际错误回答只作观察记录进 source_ref；参考答案/黄金证据/预期行为必须
    人工审核补标，不预填错误答案为参考。case_id 留空，审核入集后回填。
    """
    ds = db.query_one("SELECT id, kind FROM eval_datasets WHERE id = ?", (dataset_id,))
    if not ds:
        raise ValueError("评测集不存在")
    if (ds.get("kind") or "rag") != "agent":
        raise ValueError("Agent BadCase 只能转入 Agent 评测集（kind=agent）")
    analysis = _loads(bc.get("analysis"), {})
    if analysis.get("candidate_id"):
        raise ValueError("该 BadCase 已转候选，不能重复转换")
    question = str(edits.get("question") or bc["question"]).strip()
    if not question:
        raise ValueError("用例问题不能为空")
    # 参考答案默认留空：错误回答不能当标准答案，必须审核时补标
    reference = str(edits.get("reference_answer") or "")
    keywords = edits.get("expected_keywords") or []
    keywords = [str(k).strip() for k in keywords if str(k).strip()][:6]
    spec_raw = edits.get("agent_spec")
    spec = dict(spec_raw) if isinstance(spec_raw, dict) else {}
    spec.setdefault("tags", [bc.get("category") or "low_quality"])
    source_ref = {
        "badcase_id": bc["id"], "source_type": bc.get("source_type") or "",
        "source_id": bc.get("source_id") or "", "run_id": bc.get("run_id") or "",
        "category": bc.get("category") or "",
        "observed_answer": (bc.get("answer") or "")[:2000],
        "metrics": _loads(bc.get("metrics"), {}),
        "needs_review": True,
    }
    cid = _new_id()
    db.execute(
        "INSERT INTO eval_case_candidates (id, dataset_id, kb_id, origin, question,"
        " reference_answer, expected_keywords, expected_source, source_ref, status,"
        " created_by, created_at, agent_spec) VALUES (?,?,?,?,?,?,?,?,?, 'pending', ?, ?, ?)",
        (cid, dataset_id, "", "badcase", question[:500], reference[:2000],
         json.dumps(keywords, ensure_ascii=False),
         str(edits.get("expected_source") or "")[:200],
         json.dumps(source_ref, ensure_ascii=False),
         (user or {}).get("username") or "", _now(),
         json.dumps(spec, ensure_ascii=False)),
    )
    analysis["candidate_id"] = cid
    analysis["needs_review"] = True
    db.execute("UPDATE bad_cases SET analysis = ? WHERE id = ?",
               (json.dumps(analysis, ensure_ascii=False), bc["id"]))
    return {"candidate_id": cid, "dataset_id": dataset_id,
            "needs_review": True, "domain": "agent"}


def to_case(badcase_id: str, dataset_id: str, user: dict,
            edits: Optional[dict] = None) -> dict:
    """转评测用例（origin=badcase）；Agent 源转候选待审核，RAG 源直入草稿用例。"""
    bc = db.query_one("SELECT * FROM bad_cases WHERE id = ?", (badcase_id,))
    if not bc:
        raise ValueError("BadCase 不存在")
    if bc.get("case_id"):
        raise ValueError("该 BadCase 已转用例，不能重复转换")
    edits = edits or {}
    if bc.get("source_type") in _AGENT_SOURCES:
        return _to_agent_candidate(bc, dataset_id, user, edits)
    if not db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
        raise ValueError("评测集不存在")
    question = str(edits.get("question") or bc["question"]).strip()
    if not question:
        raise ValueError("用例问题不能为空")
    reference = str(edits.get("reference_answer")
                    if edits.get("reference_answer") is not None else bc["answer"])
    keywords = edits.get("expected_keywords") or []
    keywords = [str(k).strip() for k in keywords if str(k).strip()][:6]
    source = str(edits.get("expected_source") or "")
    case_id = _new_id()
    db.execute(
        "INSERT INTO eval_cases (id, dataset_id, question, expected_keywords,"
        " reference_answer, expected_source, origin, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (case_id, dataset_id, question[:500], json.dumps(keywords, ensure_ascii=False),
         reference[:2000], source[:200], "badcase", _now()))
    db.execute("UPDATE bad_cases SET case_id = ? WHERE id = ?", (case_id, badcase_id))
    return {"case_id": case_id, "dataset_id": dataset_id}


def link_approved_case(badcase_id: str, case_id: str) -> None:
    """候选审核入集后回填 case_id，建立 BadCase → 用例 → 回归验证闭环。"""
    bc = db.query_one("SELECT id, analysis FROM bad_cases WHERE id = ?", (badcase_id,))
    if not bc or bc.get("case_id"):
        return
    analysis = _loads(bc.get("analysis"), {})
    analysis["needs_review"] = False
    db.execute("UPDATE bad_cases SET case_id = ?, analysis = ? WHERE id = ?",
               (case_id, json.dumps(analysis, ensure_ascii=False), badcase_id))


async def retest_by_tags(tags: List[str], user: dict, dataset_id: str = "") -> dict:
    """按标签专项复测：复制匹配标签的 Agent 用例快照到新草稿集并发起运行。

    不修改原发布集；完整同集回归仍是发布建议的最终依据。
    """
    from app.services import agent_eval
    tags = [str(t).strip() for t in (tags or []) if str(t).strip()]
    if not tags:
        raise ValueError("至少选择一个根因标签")
    if dataset_id and not db.query_one(
            "SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
        raise ValueError("评测集不存在")
    where = "d.kind = 'agent'"
    params: list = []
    if dataset_id:
        where += " AND c.dataset_id = ?"
        params.append(dataset_id)
    rows = db.query(
        f"SELECT c.* FROM eval_cases c JOIN eval_datasets d ON d.id = c.dataset_id"
        f" WHERE {where} ORDER BY c.created_at, c.rowid", tuple(params))
    matched = []
    for c in rows:
        spec = _loads(c.get("agent_spec"), {})
        case_tags = spec.get("tags") or []
        if any(t in case_tags for t in tags):
            matched.append(c)
    if not matched:
        raise ValueError("没有匹配标签的 Agent 用例（标签来自用例 agent_spec.tags）")
    ds_id = _new_id()
    name = f"标签专项复测 {'/'.join(tags)} {_now()[:16]}"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO eval_datasets (id, name, description, kind, lifecycle, created_at)"
            " VALUES (?,?,?,?, 'draft', ?)",
            (ds_id, name[:100], f"按标签 {tags} 复制 {len(matched)} 条用例快照，不改原集",
             "agent", _now()))
        for c in matched:
            conn.execute(
                "INSERT INTO eval_cases (id, dataset_id, question, expected_keywords,"
                " reference_answer, expected_source, expected_tools, expected_outcome,"
                " origin, created_at, agent_spec, schema_version)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (_new_id(), ds_id, c["question"], c.get("expected_keywords") or "[]",
                 c.get("reference_answer") or "", c.get("expected_source") or "",
                 c.get("expected_tools") or "[]", c.get("expected_outcome") or "",
                 c.get("origin") or "manual", _now(),
                 c.get("agent_spec") or "{}", int(c.get("schema_version") or 1)))
    run_id = agent_eval.start_agent_run(ds_id, user)
    return {"dataset_id": ds_id, "run_id": run_id,
            "case_count": len(matched), "tags": tags}


def mark(badcase_id: str, status: str, user: dict, note: str = "") -> dict:
    """人工标记：fixed(已修复)/ignored(忽略)/open(重新打开)。"""
    if status not in ("fixed", "ignored", "open"):
        raise ValueError("无效状态（fixed/ignored/open）")
    bc = db.query_one("SELECT id FROM bad_cases WHERE id = ?", (badcase_id,))
    if not bc:
        raise ValueError("BadCase 不存在")
    db.execute(
        "UPDATE bad_cases SET status = ?, note = ?, resolved_at = ? WHERE id = ?",
        (status, (note or "")[:500], _now() if status in ("fixed", "ignored") else "",
         badcase_id))
    return {"id": badcase_id, "status": status}


# ---------------------------------------------------------------------------
# 查询与 LLM 归因增强
# ---------------------------------------------------------------------------
def list_badcases(status: str = "", category: str = "", source_type: str = "",
                  limit: int = 50, offset: int = 0, domain: str = "") -> dict:
    """BadCase 列表（过滤+分页+分类/状态计数；返回前脱敏，原始落库不改写）。

    domain=agent 仅 Agent 源；domain=rag 排除 Agent 源；计数与列表同一口径。
    """
    from app.core.log_setup import redact_log_text
    where, params = "1=1", []
    for col, val in (("status", status), ("category", category), ("source_type", source_type)):
        if val:
            where += f" AND {col} = ?"
            params.append(val)
    if domain == "agent":
        where += " AND source_type IN ('agent_eval','agent_online')"
    elif domain == "rag":
        where += " AND source_type NOT IN ('agent_eval','agent_online')"
    total = int((db.query_one(
        f"SELECT COUNT(*) AS n FROM bad_cases WHERE {where}", tuple(params)) or {}).get("n") or 0)
    rows = db.query(
        f"SELECT * FROM bad_cases WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (*params, max(1, min(200, limit)), max(0, offset)))
    items = []
    for r in rows:
        analysis = _loads(r.get("analysis"), {})
        # 旧 repro（通过却标 reproduced）读取时标 legacy，不伪造修复结论
        verification = analysis.get("verification")
        if isinstance(analysis.get("repro"), dict) and not verification:
            analysis["repro"] = {**analysis["repro"], "legacy": True}
            verification = {"state": "inconclusive", "legacy": True}
        items.append({
            "id": r["id"],
            "created_at": (r.get("created_at") or "")[:16],
            "source_type": r.get("source_type") or "",
            "source_id": r.get("source_id") or "",
            "run_id": r.get("run_id") or "",
            "session_id": r.get("session_id") or "",
            "message_id": r.get("message_id") or "",
            "question": redact_log_text((r.get("question") or "").replace("\n", " ")[:120]),
            "answer": redact_log_text((r.get("answer") or "").replace("\n", " ")[:200]),
            "metrics": _loads(r.get("metrics"), {}),
            "category": r.get("category") or "low_quality",
            "analysis": analysis,
            "status": r.get("status") or "open",
            "case_id": r.get("case_id") or "",
            "repro_run_id": r.get("repro_run_id") or "",
            "verification": verification,
            "note": r.get("note") or "",
        })
    category_counts = {r["category"]: r["n"] for r in db.query(
        f"SELECT category, COUNT(*) AS n FROM bad_cases WHERE {where} GROUP BY category",
        tuple(params))}
    status_counts = {r["status"]: r["n"] for r in db.query(
        f"SELECT status, COUNT(*) AS n FROM bad_cases WHERE {where} GROUP BY status",
        tuple(params))}
    return {"items": items, "total": total,
            "category_counts": category_counts, "status_counts": status_counts}


_ANALYZE_TIMEOUT = 30

_ANALYZE_PROMPT = (
    "你是 RAG/Agent 质量归因专家。给定一条 BadCase 的问题、回答、指标快照与确定性分类，"
    "请分析根因并给出可执行的修复建议。只输出一个 JSON 对象，不要输出任何解释、"
    "不要用代码块包裹。格式：\n"
    '{"cause": "根因分析（150 字内）", "suggestions": ["建议1", "建议2", "建议3"]}\n'
    "要求：根因紧扣指标证据，建议面向知识库/检索/提示词/工具配置的具体动作。"
)


async def analyze(badcase_id: str) -> dict:
    """LLM 归因增强（30s 超时/失败降级规则化模板）；分析文本脱敏后落库。"""
    from app.core.log_setup import redact_log_text
    from app.services import wiki
    bc = db.query_one("SELECT * FROM bad_cases WHERE id = ?", (badcase_id,))
    if not bc:
        raise ValueError("BadCase 不存在")
    category = bc.get("category") or "low_quality"
    try:
        messages = [
            {"role": "system", "content": _ANALYZE_PROMPT},
            {"role": "user", "content": (
                f"【分类】{CATEGORY_LABELS.get(category, category)}\n"
                f"【问题】{(bc.get('question') or '')[:500]}\n"
                f"【回答】{(bc.get('answer') or '')[:1500]}\n"
                f"【指标快照】{(bc.get('metrics') or '{}')[:1500]}")},
        ]
        raw = await asyncio.wait_for(wiki._llm_complete(messages), timeout=_ANALYZE_TIMEOUT)
        data = wiki._extract_json(raw)
        cause = str(data.get("cause") or "").strip()
        suggestions = [str(s).strip() for s in (data.get("suggestions") or []) if str(s).strip()][:5]
        if not cause:
            raise ValueError("LLM 未返回有效根因")
        analysis = {"cause": redact_log_text(cause)[:1000],
                    "suggestions": [redact_log_text(s)[:300] for s in suggestions],
                    "degraded": False}
    except Exception as e:
        logger.warning("[BadCase] LLM 归因降级（规则模板）id=%s: %s", badcase_id, e)
        analysis = _rule_analysis(category)
    db.execute("UPDATE bad_cases SET analysis = ? WHERE id = ?",
               (json.dumps(analysis, ensure_ascii=False), badcase_id))
    return analysis


# ---------------------------------------------------------------------------
# 周期任务（lifespan 启停；测试环境不启动，显式调用 collect_round）
# ---------------------------------------------------------------------------
async def _periodic_loop():
    interval = max(60, int(getattr(settings, "BADCASE_SCAN_INTERVAL_SECONDS", 300)))
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(collect_round)
        except Exception as e:
            logger.warning("[BadCase] 周期收集异常（下轮重试）: %s", e)


def start_periodic() -> None:
    global _PERIODIC_TASK
    if _PERIODIC_TASK and not _PERIODIC_TASK.done():
        return
    try:
        _PERIODIC_TASK = asyncio.create_task(_periodic_loop())
        logger.info("[BadCase] 周期收集任务已启动（间隔 %ds）",
                    getattr(settings, "BADCASE_SCAN_INTERVAL_SECONDS", 300))
    except RuntimeError:
        logger.warning("[BadCase] 无运行中的事件循环，周期任务未启动")


async def stop_periodic() -> None:
    global _PERIODIC_TASK
    if _PERIODIC_TASK and not _PERIODIC_TASK.done():
        _PERIODIC_TASK.cancel()
        try:
            await _PERIODIC_TASK
        except (asyncio.CancelledError, Exception):
            pass
    _PERIODIC_TASK = None