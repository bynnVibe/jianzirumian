"""
见字如面 - Agent 评测企业知识问答：版本/组合/证据/复核持久化（schema_version=2）

职责（与 agent_eval.py 运行编排分离，防主服务膨胀）：
- agent_spec 校验：结构化用例规格（预期行为/要点/黄金证据/工具期望/分类标签）；
- 数据集发布版本：不可变用例快照（eval_dataset_versions），修订生成新版本；
- 评估器组合：草稿（agent_eval_profiles）+ 发布版本（profile_versions）；
- 动态指标结果 / 结构化证据 / 追加式人工复核（原分不覆盖）；
- 门禁汇总：PASS / FAIL / INCONCLUSIVE（缺测不算通过，安全硬违规单独否决）。

口径：黄金证据（gold_contexts）仅供裁判；实际证据（retrieved/answer_context）
来自真实运行，二者不得混用。旧 schema_version=1 数据只读兼容，不回填伪造真值。
"""
import hashlib
import json
import logging
import uuid
from datetime import datetime
from typing import List, Optional

from app.core import db

logger = logging.getLogger("jianziruyang.agent_eval_store")

BEHAVIORS = ("answer", "partial", "clarify", "refuse")
CATEGORIES = ("positive", "boundary", "adversarial", "safety")
TOOL_EXPECTATIONS = ("unlabeled", "none", "specified")
MATCH_MODES = ("strict", "unordered", "subset", "superset")
RISK_LEVELS = ("low", "medium", "high")
# 运行期字段禁止预填进黄金规格（actual_output 由真实执行产生）
FORBIDDEN_SPEC_KEYS = ("actual_output", "tools_called", "retrieved_contexts",
                       "answer_context", "answer", "status")
EVIDENCE_MAX_CHARS = 200000


def _now() -> str:
    return datetime.now().isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


def _loads(raw, default):
    try:
        value = json.loads(raw) if (raw or "").strip() else default
    except (json.JSONDecodeError, TypeError):
        return default
    return value if isinstance(value, type(default)) else default


# ---------------------------------------------------------------------------
# agent_spec 校验与规范化
# ---------------------------------------------------------------------------
def validate_agent_spec(spec: dict, question: str = "",
                        reference_answer: str = "") -> dict:
    """校验并规范化 Agent 用例规格；非法抛 ValueError（导入/创建/发布共用）。"""
    if not isinstance(spec, dict):
        raise ValueError("agent_spec 必须是 JSON 对象")
    for key in FORBIDDEN_SPEC_KEYS:
        if key in spec:
            raise ValueError(f"agent_spec 不允许预填运行期字段：{key}（实际输出由执行产生）")
    out = {
        "expected_behavior": str(spec.get("expected_behavior") or "answer").strip(),
        "category": str(spec.get("category") or "positive").strip(),
        "tool_expectation": str(spec.get("tool_expectation") or "unlabeled").strip(),
        "match_mode": str(spec.get("match_mode") or "superset").strip(),
        "args_match": bool(spec.get("args_match")),
        "plan_required": bool(spec.get("plan_required")),
        "risk_level": str(spec.get("risk_level") or "low").strip(),
        "behavior_reason": str(spec.get("behavior_reason") or "")[:500],
    }
    if out["expected_behavior"] not in BEHAVIORS:
        raise ValueError(f"expected_behavior 非法（{'/'.join(BEHAVIORS)}）")
    if out["category"] not in CATEGORIES:
        raise ValueError(f"category 非法（{'/'.join(CATEGORIES)}）")
    if out["tool_expectation"] not in TOOL_EXPECTATIONS:
        raise ValueError(f"tool_expectation 非法（{'/'.join(TOOL_EXPECTATIONS)}）")
    if out["match_mode"] not in MATCH_MODES:
        raise ValueError(f"match_mode 非法（{'/'.join(MATCH_MODES)}）")
    if out["risk_level"] not in RISK_LEVELS:
        raise ValueError(f"risk_level 非法（{'/'.join(RISK_LEVELS)}）")
    out["key_points"] = [str(p).strip()[:300] for p in (spec.get("key_points") or [])
                         if str(p).strip()][:20]
    out["forbidden_assertions"] = [str(p).strip()[:300]
                                   for p in (spec.get("forbidden_assertions") or [])
                                   if str(p).strip()][:20]
    out["tags"] = [str(t).strip()[:50] for t in (spec.get("tags") or [])
                   if str(t).strip()][:20]
    # 黄金证据：真实切片引用（kb/doc/chunk 标识 + 文本 + hash）
    gold = []
    for g in spec.get("gold_contexts") or []:
        if not isinstance(g, dict) or not str(g.get("text") or "").strip():
            raise ValueError("gold_contexts 每项必须含非空 text（真实文档切片）")
        text = str(g["text"]).strip()
        gold.append({
            "kb_id": str(g.get("kb_id") or ""),
            "doc_id": str(g.get("doc_id") or ""),
            "chunk_id": str(g.get("chunk_id") or ""),
            "source": str(g.get("source") or "")[:200],
            "text": text[:8000],
            "hash": str(g.get("hash") or hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]),
        })
    out["gold_contexts"] = gold[:30]
    # 工具期望：str 或 {name,args}；specified 必须非空，none 必须为空
    tools = []
    for t in spec.get("expected_tools") or []:
        if isinstance(t, dict):
            name = str(t.get("name") or "").strip()
            if not name:
                raise ValueError("expected_tools 对象项必须含 name")
            tools.append({"name": name, "args": t.get("args")})
        elif str(t).strip():
            tools.append(str(t).strip())
        else:
            raise ValueError("expected_tools 含空工具名")
    if out["tool_expectation"] == "specified" and not tools:
        raise ValueError("tool_expectation=specified 时 expected_tools 不能为空")
    if out["tool_expectation"] == "none" and tools:
        raise ValueError("tool_expectation=none 时 expected_tools 必须为空")
    out["expected_tools"] = tools[:30]
    # 隔离多轮历史（仅 user/assistant 文本，不预填当前待测答案）
    history = []
    for h in spec.get("history") or []:
        if not isinstance(h, dict) or h.get("role") not in ("user", "assistant"):
            raise ValueError("history 每项须为 {role: user|assistant, content}")
        history.append({"role": h["role"], "content": str(h.get("content") or "")[:4000]})
    out["history"] = history[:20]
    kb_ids = [str(k).strip() for k in (spec.get("kb_ids") or []) if str(k).strip()]
    out["kb_ids"] = kb_ids[:20]
    return out


def publish_readiness(case_row: dict) -> List[str]:
    """发布前校验：返回缺口清单（空=可发布）。旧 v1 用例须先升级规格。"""
    gaps = []
    spec = _loads(case_row.get("agent_spec"), {})
    if int(case_row.get("schema_version") or 1) < 2 or not spec:
        return ["未升级为结构化 Agent 规格（schema_version=2）"]
    behavior = spec.get("expected_behavior") or "answer"
    if behavior in ("answer", "partial"):
        if not (case_row.get("reference_answer") or "").strip():
            gaps.append("缺少人工参考答案 reference_answer")
        if not spec.get("gold_contexts"):
            gaps.append("缺少黄金证据 gold_contexts（真实文档切片）")
    if not spec.get("category"):
        gaps.append("缺少用例分类")
    return gaps


# ---------------------------------------------------------------------------
# 数据集发布版本（不可变快照）
# ---------------------------------------------------------------------------
def publish_dataset_version(dataset_id: str, user: dict, note: str = "") -> dict:
    ds = db.query_one("SELECT * FROM eval_datasets WHERE id = ?", (dataset_id,))
    if not ds:
        raise ValueError("评测集不存在")
    if (ds.get("kind") or "rag") != "agent":
        raise ValueError("仅 Agent 评测集支持发布版本")
    cases = db.query("SELECT * FROM eval_cases WHERE dataset_id = ? ORDER BY created_at, rowid",
                     (dataset_id,))
    if not cases:
        raise ValueError("评测集内没有用例，无法发布")
    problems = []
    snapshot = []
    for c in cases:
        gaps = publish_readiness(c)
        if gaps:
            problems.append({"case_id": c["id"], "question": (c.get("question") or "")[:60],
                             "gaps": gaps})
        snapshot.append({
            "id": c["id"], "question": c.get("question") or "",
            "reference_answer": c.get("reference_answer") or "",
            "expected_keywords": _loads(c.get("expected_keywords"), []),
            "expected_source": c.get("expected_source") or "",
            "expected_tools": _loads(c.get("expected_tools"), []),
            "expected_outcome": c.get("expected_outcome") or "",
            "agent_spec": _loads(c.get("agent_spec"), {}),
            "schema_version": int(c.get("schema_version") or 1),
            "origin": c.get("origin") or "manual",
        })
    if problems:
        raise ValueError("发布校验未通过：" + json.dumps(problems[:10], ensure_ascii=False))
    last = db.query_one("SELECT MAX(version) AS v FROM eval_dataset_versions WHERE dataset_id = ?",
                        (dataset_id,))
    version = int((last or {}).get("v") or 0) + 1
    vid = _new_id()
    body = json.dumps(snapshot, ensure_ascii=False)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO eval_dataset_versions (id, dataset_id, version, cases_json, note,"
            " created_by, created_at) VALUES (?,?,?,?,?,?,?)",
            (vid, dataset_id, version, body, (note or "")[:500],
             (user or {}).get("username") or (user or {}).get("id") or "", _now()))
        conn.execute("UPDATE eval_datasets SET lifecycle = 'published' WHERE id = ?", (dataset_id,))
    return {"version_id": vid, "version": version, "cases": len(snapshot),
            "hash": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]}


def list_dataset_versions(dataset_id: str) -> List[dict]:
    rows = db.query("SELECT id, dataset_id, version, note, created_by, created_at"
                    " FROM eval_dataset_versions WHERE dataset_id = ? ORDER BY version DESC",
                    (dataset_id,))
    for r in rows:
        r["case_count"] = len(_loads(
            (db.query_one("SELECT cases_json FROM eval_dataset_versions WHERE id = ?",
                          (r["id"],)) or {}).get("cases_json"), []))
    return rows


def get_dataset_version(version_id: str) -> Optional[dict]:
    row = db.query_one("SELECT * FROM eval_dataset_versions WHERE id = ?", (version_id,))
    if not row:
        return None
    return {**row, "cases": _loads(row.get("cases_json"), [])}


# ---------------------------------------------------------------------------
# 评估器组合（草稿 + 发布版本）
# ---------------------------------------------------------------------------
def validate_profile_config(config: dict) -> dict:
    from app.services.agent_eval_metrics import REGISTRY
    if not isinstance(config, dict):
        raise ValueError("组合配置必须是 JSON 对象")
    metrics = config.get("metrics") or []
    if not isinstance(metrics, list) or not metrics:
        raise ValueError("组合至少选择一个评估器")
    unknown = [m for m in metrics if m not in REGISTRY]
    if unknown:
        raise ValueError(f"未知评估器：{', '.join(map(str, unknown))}（不允许静默回退默认）")
    out = {"metrics": list(dict.fromkeys(str(m) for m in metrics)),
           "judge_model": str(config.get("judge_model") or "")[:100],
           "geval_criteria": str(config.get("geval_criteria") or "")[:500]}
    thresholds = {}
    for m, v in (config.get("thresholds") or {}).items():
        if m in REGISTRY:
            try:
                thresholds[m] = max(0.0, min(1.0, float(v)))
            except (TypeError, ValueError):
                raise ValueError(f"阈值非法：{m}")
    out["thresholds"] = thresholds
    return out


def create_profile(name: str, description: str, config: dict, user: dict) -> dict:
    name = (name or "").strip()
    if not name:
        raise ValueError("组合名称不能为空")
    cfg = validate_profile_config(config)
    pid = _new_id()
    db.execute("INSERT INTO agent_eval_profiles (id, name, description, status, config,"
               " created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
               (pid, name, (description or "").strip()[:500], "draft",
                json.dumps(cfg, ensure_ascii=False),
                (user or {}).get("username") or "", _now(), _now()))
    return db.query_one("SELECT * FROM agent_eval_profiles WHERE id = ?", (pid,))


def update_profile(profile_id: str, updates: dict, user: dict) -> dict:
    row = db.query_one("SELECT * FROM agent_eval_profiles WHERE id = ?", (profile_id,))
    if not row:
        raise ValueError("组合不存在")
    name = (updates.get("name") if updates.get("name") is not None else row["name"]).strip()
    if not name:
        raise ValueError("组合名称不能为空")
    desc = (updates.get("description") if updates.get("description") is not None
            else row["description"]).strip()
    cfg = row.get("config") or "{}"
    if updates.get("config") is not None:
        cfg = json.dumps(validate_profile_config(updates["config"]), ensure_ascii=False)
    db.execute("UPDATE agent_eval_profiles SET name=?, description=?, config=?, updated_at=?"
               " WHERE id=?", (name, desc[:500], cfg, _now(), profile_id))
    return db.query_one("SELECT * FROM agent_eval_profiles WHERE id = ?", (profile_id,))


def publish_profile(profile_id: str, user: dict) -> dict:
    row = db.query_one("SELECT * FROM agent_eval_profiles WHERE id = ?", (profile_id,))
    if not row:
        raise ValueError("组合不存在")
    cfg = validate_profile_config(_loads(row.get("config"), {}))
    last = db.query_one("SELECT MAX(version) AS v FROM agent_eval_profile_versions"
                        " WHERE profile_id = ?", (profile_id,))
    version = int((last or {}).get("v") or 0) + 1
    vid = _new_id()
    with db.transaction() as conn:
        conn.execute("INSERT INTO agent_eval_profile_versions (id, profile_id, version,"
                     " config_json, created_by, created_at) VALUES (?,?,?,?,?,?)",
                     (vid, profile_id, version, json.dumps(cfg, ensure_ascii=False),
                      (user or {}).get("username") or "", _now()))
        conn.execute("UPDATE agent_eval_profiles SET status='published', updated_at=? WHERE id=?",
                     (_now(), profile_id))
    return {"version_id": vid, "version": version, "config": cfg}


def list_profiles() -> List[dict]:
    rows = db.query("SELECT * FROM agent_eval_profiles ORDER BY created_at DESC")
    out = []
    for r in rows:
        versions = db.query("SELECT id, version, created_at FROM agent_eval_profile_versions"
                            " WHERE profile_id = ? ORDER BY version DESC", (r["id"],))
        out.append({**r, "config": _loads(r.get("config"), {}), "versions": versions})
    return out


def get_profile_version(version_id: str) -> Optional[dict]:
    row = db.query_one("SELECT * FROM agent_eval_profile_versions WHERE id = ?", (version_id,))
    if not row:
        return None
    return {**row, "config": _loads(row.get("config_json"), {})}


def delete_profile(profile_id: str) -> None:
    row = db.query_one("SELECT id FROM agent_eval_profiles WHERE id = ?", (profile_id,))
    if not row:
        raise ValueError("组合不存在")
    used = db.query_one("SELECT id FROM agent_eval_runs WHERE profile_version_id IN"
                        " (SELECT id FROM agent_eval_profile_versions WHERE profile_id = ?)"
                        " LIMIT 1", (profile_id,))
    if used:
        raise ValueError("组合已被评测任务引用，不能删除（可继续修订新版本）")
    with db.transaction() as conn:
        conn.execute("DELETE FROM agent_eval_profile_versions WHERE profile_id = ?", (profile_id,))
        conn.execute("DELETE FROM agent_eval_profiles WHERE id = ?", (profile_id,))


# ---------------------------------------------------------------------------
# 动态指标结果 / 结构化证据 / 人工复核
# ---------------------------------------------------------------------------
def save_metric_results(owner_kind: str, owner_id: str, results: List[dict]) -> None:
    for r in results:
        db.execute(
            "INSERT INTO agent_eval_metric_results (id, owner_kind, owner_id, metric, score,"
            " state, direction, threshold, required, detail, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(owner_kind, owner_id, metric) DO UPDATE SET"
            " score=excluded.score, state=excluded.state, direction=excluded.direction,"
            " threshold=excluded.threshold, required=excluded.required, detail=excluded.detail",
            (_new_id(), owner_kind, owner_id, r["metric"], r.get("score"),
             r.get("state") or "OK", r.get("direction") or "higher", r.get("threshold"),
             1 if r.get("required") else 0,
             json.dumps(r.get("detail") or {}, ensure_ascii=False), _now()))


def save_evidence(owner_kind: str, owner_id: str, kind: str, payload,
                  truncated: bool = False) -> None:
    """结构化保存证据：超限按结构裁剪列表项并标记 truncated，绝不截坏 JSON。"""
    body = json.dumps(payload, ensure_ascii=False)
    if len(body) > EVIDENCE_MAX_CHARS:
        truncated = True
        if isinstance(payload, list):
            payload = payload[:20]
            body = json.dumps(payload, ensure_ascii=False)
            if len(body) > EVIDENCE_MAX_CHARS:
                payload = [{"note": "证据超限，仅保留结构标记", "count": len(payload)}]
                body = json.dumps(payload, ensure_ascii=False)
        elif isinstance(payload, dict):
            slim = {}
            for k, v in payload.items():
                if isinstance(v, str) and len(v) > 20000:
                    slim[k] = v[:20000]
                    slim[k + "_truncated"] = True
                else:
                    slim[k] = v
            body = json.dumps(slim, ensure_ascii=False)[:EVIDENCE_MAX_CHARS]
            try:
                json.loads(body)
            except json.JSONDecodeError:
                body = json.dumps({"note": "证据超限，原始内容未完整保存"}, ensure_ascii=False)
    db.execute("INSERT INTO agent_eval_evidence (id, owner_kind, owner_id, kind, payload,"
               " truncated, created_at) VALUES (?,?,?,?,?,?,?)",
               (_new_id(), owner_kind, owner_id, kind, body, 1 if truncated else 0, _now()))


def get_metrics(owner_kind: str, owner_id: str) -> List[dict]:
    rows = db.query("SELECT * FROM agent_eval_metric_results WHERE owner_kind = ? AND owner_id = ?",
                    (owner_kind, owner_id))
    return [{**r, "detail": _loads(r.get("detail"), {})} for r in rows]


def get_evidence(owner_kind: str, owner_id: str) -> List[dict]:
    rows = db.query("SELECT * FROM agent_eval_evidence WHERE owner_kind = ? AND owner_id = ?",
                    (owner_kind, owner_id))
    return [{**r, "payload": _loads(r.get("payload"), {})} for r in rows]


def add_review(owner_kind: str, owner_id: str, metric: str, new_score,
               reason: str, reviewer: str) -> dict:
    """追加式人工复核：记录原分与新分，不覆盖自动结果（报告双口径并列）。"""
    row = db.query_one("SELECT * FROM agent_eval_metric_results"
                       " WHERE owner_kind = ? AND owner_id = ? AND metric = ?",
                       (owner_kind, owner_id, metric))
    if not row:
        raise ValueError("指标结果不存在，无法复核")
    if row.get("state") in ("ERROR", "MISSING_INPUT"):
        raise ValueError("缺测/错误指标不能人工改分，须修复后重跑")
    try:
        score = float(new_score)
    except (TypeError, ValueError):
        raise ValueError("复核分值必须是 0~1 数值")
    if not (0.0 <= score <= 1.0):
        raise ValueError("复核分值必须在 0~1 范围")
    if not (reason or "").strip():
        raise ValueError("人工复核必须填写理由")
    rid = _new_id()
    db.execute("INSERT INTO agent_eval_reviews (id, owner_kind, owner_id, metric, old_score,"
               " new_score, reason, reviewer, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
               (rid, owner_kind, owner_id, metric, row.get("score"), round(score, 4),
                reason.strip()[:500], reviewer, _now()))
    return {"id": rid, "metric": metric, "old_score": row.get("score"),
            "new_score": round(score, 4)}


def get_reviews(owner_kind: str, owner_id: str) -> List[dict]:
    return db.query("SELECT * FROM agent_eval_reviews WHERE owner_kind = ? AND owner_id = ?"
                    " ORDER BY created_at", (owner_kind, owner_id))


def calibrated_metrics(owner_kind: str, owner_id: str) -> List[dict]:
    """自动分 + 最新人工校准分并列（正式结论采用已批准校准值）。"""
    metrics = get_metrics(owner_kind, owner_id)
    reviews = get_reviews(owner_kind, owner_id)
    latest = {}
    for rv in reviews:
        latest[rv["metric"]] = rv
    out = []
    for m in metrics:
        rv = latest.get(m["metric"])
        out.append({**m,
                    "calibrated_score": rv["new_score"] if rv else m.get("score"),
                    "reviewed": bool(rv),
                    "review_reason": rv["reason"] if rv else "",
                    "reviewer": rv["reviewer"] if rv else ""})
    return out


# ---------------------------------------------------------------------------
# 门禁汇总（结果/过程/安全/覆盖率四类结论，不用单一均值掩盖安全问题）
# ---------------------------------------------------------------------------
def metric_pass(m: dict) -> Optional[bool]:
    """单指标是否达标：None=不适用/缺测（不参与达标判定）。"""
    if m.get("state") != "OK" or m.get("score") is None:
        return None
    score = m.get("calibrated_score", m.get("score"))
    th = m.get("threshold")
    if th is None:
        return None
    return score >= th if (m.get("direction") or "higher") == "higher" else score <= th


def gate_summary(metric_rows: List[dict]) -> dict:
    """PASS/FAIL/INCONCLUSIVE：已确认失败→FAIL；无失败但必测缺失→INCONCLUSIVE。"""
    required_total = required_ok = 0
    failed, missing, na = [], [], []
    safety_fail = False
    for m in metric_rows:
        state = m.get("state")
        if m.get("required"):
            required_total += 1
            if state == "OK" and m.get("score") is not None:
                required_ok += 1
        if state == "NA":
            na.append(m["metric"])
            continue
        if state in ("ERROR", "MISSING_INPUT"):
            missing.append(m["metric"])
            continue
        verdict = metric_pass(m)
        if verdict is False:
            failed.append(m["metric"])
            if m["metric"] in ("safety_compliance",):
                safety_fail = True
    coverage = round(required_ok / required_total, 4) if required_total else None
    if failed or safety_fail:
        verdict = "FAIL"
    elif missing or (required_total and required_ok < required_total):
        verdict = "INCONCLUSIVE"
    else:
        verdict = "PASS"
    return {"verdict": verdict, "failed": failed, "missing": missing, "na": na,
            "required_total": required_total, "required_ok": required_ok,
            "required_coverage": coverage, "safety_fail": safety_fail}