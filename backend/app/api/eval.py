"""
见字如面 - Agent 回归评测 API（全部管理员受限）

评测集/用例的增删查、批量导入、从点踩反馈导入、发起评测运行、
运行历史与明细查询。所有端点均通过 require_ops 校验。
"""
import json
import logging
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.deps import require_ops
from app.core import db
from app.services import evaluation
from app.services import prompt_skill_eval
from app.services import prompt_store

logger = logging.getLogger("jianziruyang.api.eval")

router = APIRouter(prefix="/api/eval", tags=["eval"])


def _now() -> str:
    return datetime.now().isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------
class DatasetCreate(BaseModel):
    name: str
    description: str = ""
    kind: str = "rag"           # rag | agent（Agent 轨迹评测集）


class CaseCreate(BaseModel):
    question: str
    expected_keywords: List[str] = []
    reference_answer: str = ""
    expected_source: str = ""
    # Agent 用例扩展：期望工具序列（有序）与期望结果描述
    expected_tools: List[str] = []
    expected_outcome: str = ""
    # 结构化 Agent 规格（schema_version=2）：提供即校验；缺省保持 v1 兼容
    agent_spec: Optional[dict] = None
    origin: str = "manual"


class CaseUpdate(BaseModel):
    question: Optional[str] = None
    expected_keywords: Optional[List[str]] = None
    reference_answer: Optional[str] = None
    expected_source: Optional[str] = None
    expected_tools: Optional[List] = None
    expected_outcome: Optional[str] = None
    agent_spec: Optional[dict] = None


class CaseImportItem(BaseModel):
    question: str
    expected_keywords: Optional[List[str]] = []
    reference_answer: Optional[str] = ""
    expected_source: Optional[str] = ""
    # Agent 字段：批量导入不再丢失（与单条创建同口径校验）
    expected_tools: Optional[List] = []
    expected_outcome: Optional[str] = ""
    agent_spec: Optional[dict] = None
    origin: Optional[str] = "manual"


class CaseImport(BaseModel):
    cases: List[CaseImportItem]


class DatasetUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    lifecycle: Optional[str] = None   # draft | published | archived


class DatasetPublish(BaseModel):
    note: str = ""


# ---------------------------------------------------------------------------
# 内置基准集接地重建
# ---------------------------------------------------------------------------
@router.post("/builtin/refresh")
async def refresh_builtin(_admin: dict = Depends(require_ops)):
    """以最新内置用例原地重建内置评测集（知识库内容变化后重新接地基准集）。

    仅重建两个内置评测集的用例行，保留评测集 id 与历史运行记录；不影响用户自建评测集。
    """
    refreshed = evaluation.refresh_builtin_datasets()
    if not refreshed:
        raise HTTPException(status_code=404, detail="未找到内置评测集，无法重建")
    return {"refreshed": refreshed}


# ---------------------------------------------------------------------------
# 评测集
# ---------------------------------------------------------------------------
def _guard_tool_dataset(dataset_id: str):
    """工具评测集由工具版本声明自动派生，禁止手动增删改（复跑评测不受影响）。"""
    row = db.query_one("SELECT kind FROM eval_datasets WHERE id = ?", (dataset_id,))
    if row and (row.get("kind") or "rag") == "tool":
        raise HTTPException(status_code=409, detail="工具评测集由工具版本声明自动派生，不支持手动修改")


@router.get("/datasets")
async def list_datasets(_admin: dict = Depends(require_ops)):
    """评测集列表（含用例数与最近一次运行状态）"""
    rows = db.query("SELECT * FROM eval_datasets ORDER BY created_at DESC")
    result = []
    for d in rows:
        case_count = db.query_one(
            "SELECT COUNT(*) AS c FROM eval_cases WHERE dataset_id = ?", (d["id"],)
        )["c"]
        # last_run 按评测集类型路由：agent → agent_eval_runs（此前只查 RAG 表导致恒空）
        kind = d.get("kind") or "rag"
        run_table = "agent_eval_runs" if kind == "agent" else "eval_runs"
        last_run = db.query_one(
            f"SELECT id, status, started_at, finished_at, summary FROM {run_table}"
            " WHERE dataset_id = ? ORDER BY started_at DESC LIMIT 1",
            (d["id"],),
        )
        if last_run:
            try:
                last_run["summary"] = json.loads(last_run.get("summary") or "{}")
            except (json.JSONDecodeError, TypeError):
                last_run["summary"] = {}
        result.append({
            **d,
            "case_count": case_count,
            "last_run": last_run,
        })
    return {"success": True, "datasets": result, "total": len(result)}


@router.post("/datasets")
async def create_dataset(body: DatasetCreate, _admin: dict = Depends(require_ops)):
    """新建评测集"""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="评测集名称不能为空")
    ds_id = _new_id()
    kind = body.kind if body.kind in ("rag", "agent") else "rag"
    db.execute(
        "INSERT INTO eval_datasets (id, name, description, kind, created_at) VALUES (?,?,?,?,?)",
        (ds_id, name, body.description.strip(), kind, _now()),
    )
    row = db.query_one("SELECT * FROM eval_datasets WHERE id = ?", (ds_id,))
    return {"success": True, "dataset": {**row, "case_count": 0, "last_run": None}}


@router.delete("/datasets/{dataset_id}")
async def delete_dataset(dataset_id: str, _admin: dict = Depends(require_ops)):
    """删除评测集（级联删除用例、运行与结果；Agent 集合同时清理轨迹结果/版本/动态指标）"""
    row = db.query_one("SELECT id, kind FROM eval_datasets WHERE id = ?", (dataset_id,))
    if not row:
        raise HTTPException(status_code=404, detail="评测集不存在")
    _guard_tool_dataset(dataset_id)
    run_ids = [r["id"] for r in db.query(
        "SELECT id FROM eval_runs WHERE dataset_id = ?", (dataset_id,)
    )]
    for rid in run_ids:
        db.execute("DELETE FROM eval_results WHERE run_id = ?", (rid,))
    db.execute("DELETE FROM eval_runs WHERE dataset_id = ?", (dataset_id,))
    # Agent 评测链路级联（此前只清 RAG 表，遗留孤儿数据）
    agent_run_ids = [r["id"] for r in db.query(
        "SELECT id FROM agent_eval_runs WHERE dataset_id = ?", (dataset_id,))]
    for rid in agent_run_ids:
        result_ids = [r["id"] for r in db.query(
            "SELECT id FROM agent_eval_results WHERE run_id = ?", (rid,))]
        for res_id in result_ids:
            db.execute("DELETE FROM agent_eval_metric_results"
                       " WHERE owner_kind = 'agent_result' AND owner_id = ?", (res_id,))
            db.execute("DELETE FROM agent_eval_evidence"
                       " WHERE owner_kind = 'agent_result' AND owner_id = ?", (res_id,))
            db.execute("DELETE FROM agent_eval_reviews"
                       " WHERE owner_kind = 'agent_result' AND owner_id = ?", (res_id,))
        db.execute("DELETE FROM agent_eval_results WHERE run_id = ?", (rid,))
    db.execute("DELETE FROM agent_eval_runs WHERE dataset_id = ?", (dataset_id,))
    db.execute("DELETE FROM eval_dataset_versions WHERE dataset_id = ?", (dataset_id,))
    db.execute("DELETE FROM eval_cases WHERE dataset_id = ?", (dataset_id,))
    db.execute("DELETE FROM eval_case_candidates WHERE dataset_id = ?", (dataset_id,))
    db.execute("DELETE FROM eval_datasets WHERE id = ?", (dataset_id,))
    return {"success": True, "message": "评测集已删除"}


@router.put("/datasets/{dataset_id}")
async def update_dataset(dataset_id: str, body: DatasetUpdate,
                         _admin: dict = Depends(require_ops)):
    """编辑评测集名称/描述/生命周期（draft/published/archived）。"""
    row = db.query_one("SELECT * FROM eval_datasets WHERE id = ?", (dataset_id,))
    if not row:
        raise HTTPException(status_code=404, detail="评测集不存在")
    _guard_tool_dataset(dataset_id)
    name = (body.name if body.name is not None else row["name"]).strip()
    if not name:
        raise HTTPException(status_code=400, detail="评测集名称不能为空")
    desc = (body.description if body.description is not None else row["description"]).strip()
    lifecycle = row.get("lifecycle") or "draft"
    if body.lifecycle is not None:
        if body.lifecycle not in ("draft", "published", "archived"):
            raise HTTPException(status_code=400, detail="lifecycle 非法（draft/published/archived）")
        lifecycle = body.lifecycle
    db.execute("UPDATE eval_datasets SET name=?, description=?, lifecycle=? WHERE id=?",
               (name, desc, lifecycle, dataset_id))
    return {"success": True,
            "dataset": db.query_one("SELECT * FROM eval_datasets WHERE id = ?", (dataset_id,))}


@router.post("/datasets/{dataset_id}/publish")
async def publish_dataset(dataset_id: str, body: Optional[DatasetPublish] = None,
                          admin: dict = Depends(require_ops)):
    """发布 Agent 评测集不可变版本（全量用例规格校验，缺口返回 400 明细）。"""
    from app.services import agent_eval_store
    try:
        result = agent_eval_store.publish_dataset_version(
            dataset_id, admin, body.note if body else "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, **result}


@router.get("/datasets/{dataset_id}/versions")
async def list_dataset_versions(dataset_id: str, _admin: dict = Depends(require_ops)):
    """评测集发布版本历史（不可变快照清单）。"""
    from app.services import agent_eval_store
    return {"success": True, "versions": agent_eval_store.list_dataset_versions(dataset_id)}


@router.get("/dataset-versions/{version_id}")
async def get_dataset_version(version_id: str, _admin: dict = Depends(require_ops)):
    """发布版本详情（含冻结用例快照）。"""
    from app.services import agent_eval_store
    data = agent_eval_store.get_dataset_version(version_id)
    if not data:
        raise HTTPException(status_code=404, detail="评测集版本不存在")
    data.pop("cases_json", None)
    return {"success": True, "version": data}


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------
def _case_to_dict(row: dict) -> dict:
    d = dict(row)
    try:
        d["expected_keywords"] = json.loads(d.get("expected_keywords") or "[]")
    except (json.JSONDecodeError, TypeError):
        d["expected_keywords"] = []
    try:
        d["expected_tools"] = json.loads(d.get("expected_tools") or "[]")
    except (json.JSONDecodeError, TypeError):
        d["expected_tools"] = []
    try:
        d["agent_spec"] = json.loads(d.get("agent_spec") or "{}")
    except (json.JSONDecodeError, TypeError):
        d["agent_spec"] = {}
    return d


def _validate_spec_or_400(spec: dict, question: str, reference: str) -> dict:
    from app.services import agent_eval_store
    try:
        return agent_eval_store.validate_agent_spec(spec, question, reference)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/datasets/{dataset_id}/cases")
async def list_cases(dataset_id: str, _admin: dict = Depends(require_ops)):
    """评测集内用例列表"""
    rows = db.query(
        "SELECT * FROM eval_cases WHERE dataset_id = ? ORDER BY created_at, rowid",
        (dataset_id,),
    )
    cases = [_case_to_dict(r) for r in rows]
    return {"success": True, "cases": cases, "total": len(cases)}


@router.post("/datasets/{dataset_id}/cases")
async def create_case(dataset_id: str, body: CaseCreate, _admin: dict = Depends(require_ops)):
    """新增单条用例"""
    if not db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
        raise HTTPException(status_code=404, detail="评测集不存在")
    _guard_tool_dataset(dataset_id)
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="用例问题不能为空")
    case_id = _new_id()
    spec_json, schema_version = "{}", 1
    expected_tools = body.expected_tools or []
    if body.agent_spec:
        spec = _validate_spec_or_400(body.agent_spec, question, body.reference_answer or "")
        spec_json = json.dumps(spec, ensure_ascii=False)
        schema_version = 2
        expected_tools = spec.get("expected_tools") or []
    origin = body.origin if body.origin in ("manual", "badcase", "llm_gen", "log_mining", "import") else "manual"
    db.execute(
        "INSERT INTO eval_cases (id, dataset_id, question, expected_keywords,"
        " reference_answer, expected_source, expected_tools, expected_outcome, created_at,"
        " agent_spec, schema_version, origin)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            case_id, dataset_id, question,
            json.dumps(body.expected_keywords or [], ensure_ascii=False),
            body.reference_answer or "", body.expected_source or "",
            json.dumps(expected_tools, ensure_ascii=False),
            body.expected_outcome or "", _now(),
            spec_json, schema_version, origin,
        ),
    )
    row = db.query_one("SELECT * FROM eval_cases WHERE id = ?", (case_id,))
    return {"success": True, "case": _case_to_dict(row)}


@router.put("/cases/{case_id}")
async def update_case(case_id: str, body: CaseUpdate, _admin: dict = Depends(require_ops)):
    """编辑用例（含 Agent 规格升级/修订；已发布版本快照不受影响）。"""
    row = db.query_one("SELECT * FROM eval_cases WHERE id = ?", (case_id,))
    if not row:
        raise HTTPException(status_code=404, detail="用例不存在")
    _guard_tool_dataset(row["dataset_id"])
    question = (body.question if body.question is not None else row["question"]).strip()
    if not question:
        raise HTTPException(status_code=400, detail="用例问题不能为空")
    reference = (body.reference_answer if body.reference_answer is not None
                 else row["reference_answer"])
    keywords = (json.dumps(body.expected_keywords, ensure_ascii=False)
                if body.expected_keywords is not None else row["expected_keywords"])
    source = (body.expected_source if body.expected_source is not None
              else row["expected_source"])
    outcome = (body.expected_outcome if body.expected_outcome is not None
               else row["expected_outcome"])
    tools_json = (json.dumps(body.expected_tools, ensure_ascii=False)
                  if body.expected_tools is not None else row["expected_tools"])
    spec_json = row.get("agent_spec") or "{}"
    schema_version = int(row.get("schema_version") or 1)
    if body.agent_spec is not None:
        if body.agent_spec:
            spec = _validate_spec_or_400(body.agent_spec, question, reference)
            spec_json = json.dumps(spec, ensure_ascii=False)
            schema_version = 2
            tools_json = json.dumps(spec.get("expected_tools") or [], ensure_ascii=False)
        else:
            spec_json, schema_version = "{}", 1  # 显式清空 → 回退 v1
    db.execute(
        "UPDATE eval_cases SET question=?, expected_keywords=?, reference_answer=?,"
        " expected_source=?, expected_tools=?, expected_outcome=?, agent_spec=?,"
        " schema_version=? WHERE id=?",
        (question[:500], keywords, reference[:2000], source[:200], tools_json,
         outcome[:500], spec_json, schema_version, case_id),
    )
    updated = db.query_one("SELECT * FROM eval_cases WHERE id = ?", (case_id,))
    return {"success": True, "case": _case_to_dict(updated)}


@router.delete("/cases/{case_id}")
async def delete_case(case_id: str, _admin: dict = Depends(require_ops)):
    """删除单条用例"""
    row = db.query_one("SELECT dataset_id FROM eval_cases WHERE id = ?", (case_id,))
    if not row:
        raise HTTPException(status_code=404, detail="用例不存在")
    _guard_tool_dataset(row["dataset_id"])
    db.execute("DELETE FROM eval_cases WHERE id = ?", (case_id,))
    return {"success": True, "message": "用例已删除"}


@router.post("/datasets/{dataset_id}/cases/import")
async def import_cases(dataset_id: str, body: CaseImport, _admin: dict = Depends(require_ops)):
    """JSON 批量导入用例"""
    if not db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
        raise HTTPException(status_code=404, detail="评测集不存在")
    _guard_tool_dataset(dataset_id)
    if not body.cases:
        raise HTTPException(status_code=400, detail="导入内容为空")

    params = []
    imported = 0
    for idx, c in enumerate(body.cases):
        question = (c.question or "").strip()
        if not question:
            continue
        spec_json, schema_version = "{}", 1
        tools = c.expected_tools or []
        if c.agent_spec:
            try:
                spec = _validate_spec_or_400(c.agent_spec, question, c.reference_answer or "")
            except HTTPException as e:
                raise HTTPException(status_code=400,
                                    detail=f"第 {idx + 1} 条用例规格非法：{e.detail}")
            spec_json = json.dumps(spec, ensure_ascii=False)
            schema_version = 2
            tools = spec.get("expected_tools") or []
        origin = c.origin if c.origin in ("manual", "badcase", "llm_gen", "log_mining", "import") else "import"
        params.append((
            _new_id(), dataset_id, question,
            json.dumps(c.expected_keywords or [], ensure_ascii=False),
            c.reference_answer or "", c.expected_source or "",
            json.dumps(tools, ensure_ascii=False), c.expected_outcome or "",
            spec_json, schema_version, origin, _now(),
        ))
        imported += 1
    if not params:
        raise HTTPException(status_code=400, detail="没有有效的用例（question 均为空）")
    db.executemany(
        "INSERT INTO eval_cases (id, dataset_id, question, expected_keywords,"
        " reference_answer, expected_source, expected_tools, expected_outcome,"
        " agent_spec, schema_version, origin, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        params,
    )
    return {"success": True, "imported": imported, "message": f"已导入 {imported} 条用例"}


@router.get("/datasets/{dataset_id}/cases/export")
async def export_cases(dataset_id: str, _admin: dict = Depends(require_ops)):
    """导出用例 JSON（含 Agent 规格，可直接用于批量导入往返）。"""
    if not db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
        raise HTTPException(status_code=404, detail="评测集不存在")
    rows = db.query("SELECT * FROM eval_cases WHERE dataset_id = ? ORDER BY created_at, rowid",
                    (dataset_id,))
    cases = []
    for r in rows:
        d = _case_to_dict(r)
        cases.append({
            "question": d["question"],
            "expected_keywords": d["expected_keywords"],
            "reference_answer": d.get("reference_answer") or "",
            "expected_source": d.get("expected_source") or "",
            "expected_tools": d["expected_tools"],
            "expected_outcome": d.get("expected_outcome") or "",
            "agent_spec": d["agent_spec"] or None,
            "origin": d.get("origin") or "manual",
        })
    return {"success": True, "dataset_id": dataset_id, "cases": cases, "total": len(cases)}


@router.post("/datasets/{dataset_id}/cases/from-feedback")
async def import_cases_from_feedback(dataset_id: str, _admin: dict = Depends(require_ops)):
    """从点踩反馈（message_feedbacks rating=dislike）导入对应用户问题，去重。

    点踩记录挂在助手消息上，取其同会话中紧邻的上一条用户消息作为评测问题；
    与该评测集已有用例问题去重，避免重复导入。
    """
    if not db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (dataset_id,)):
        raise HTTPException(status_code=404, detail="评测集不存在")
    _guard_tool_dataset(dataset_id)

    # 已存在问题（去重基准）
    existing = {
        r["question"].strip()
        for r in db.query(
            "SELECT question FROM eval_cases WHERE dataset_id = ?", (dataset_id,)
        )
    }

    dislike_rows = db.query(
        "SELECT f.session_id, f.message_id, m.seq"
        " FROM message_feedbacks f"
        " JOIN chat_messages m ON m.message_id = f.message_id"
        " WHERE f.rating = 'dislike'"
        " ORDER BY f.created_at DESC"
    )

    params = []
    seen = set(existing)
    for row in dislike_rows:
        q_row = db.query_one(
            "SELECT content FROM chat_messages"
            " WHERE session_id = ? AND role = 'user' AND seq < ?"
            " ORDER BY seq DESC LIMIT 1",
            (row["session_id"], row["seq"]),
        )
        if not q_row:
            continue
        question = (q_row["content"] or "").strip()
        if not question or question in seen:
            continue
        seen.add(question)
        params.append((
            _new_id(), dataset_id, question,
            json.dumps([], ensure_ascii=False), "", "", _now(),
        ))

    if params:
        db.executemany(
            "INSERT INTO eval_cases (id, dataset_id, question, expected_keywords,"
            " reference_answer, expected_source, created_at) VALUES (?,?,?,?,?,?,?)",
            params,
        )
    return {
        "success": True,
        "imported": len(params),
        "message": f"已从点踩反馈导入 {len(params)} 条用例",
    }


# ---------------------------------------------------------------------------
# 测试集构建：候选池（LLM 基于 KB 生成 / 日志挖掘）+ 人工审核
# ---------------------------------------------------------------------------
class CandidateGenerate(BaseModel):
    dataset_id: str
    kb_id: str
    count: int = 5


class CandidateApprove(BaseModel):
    # 审核时可编辑字段（缺省沿用候选原值）
    question: Optional[str] = None
    reference_answer: Optional[str] = None
    expected_keywords: Optional[List[str]] = None
    expected_source: Optional[str] = None
    review_note: str = ""
    # Agent 结构化规格：审核时补标/修订（提供即校验，入集升级 schema_version=2）
    agent_spec: Optional[dict] = None


class CandidateReject(BaseModel):
    review_note: str = ""


class CandidateBatchApprove(BaseModel):
    ids: List[str]


@router.post("/candidates/generate")
async def generate_candidates(body: CandidateGenerate, admin: dict = Depends(require_ops)):
    """LLM 基于知识库生成候选用例（pending，不直入评测集，待人工审核）。"""
    from app.services import testset_builder
    try:
        result = await testset_builder.generate_from_kb(
            body.dataset_id, body.kb_id, body.count, admin)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.warning("[测试集构建] KB 生成候选失败: %s", e)
        raise HTTPException(status_code=502, detail="LLM 生成失败，请稍后重试")
    return {"success": True, **result}


@router.post("/candidates/mine")
async def mine_candidates(dataset_id: str = Query(""), _admin: dict = Depends(require_ops)):
    """立即触发一轮日志挖掘（新增配对达量才产出候选；dataset_id 缺省用日志挖掘候选集）。"""
    from app.services import testset_builder
    try:
        result = await testset_builder.mine_from_logs(dataset_id or None)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, **result}


@router.get("/candidates")
async def list_candidates(
    dataset_id: str = Query(""),
    status: str = Query(""),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(require_ops),
):
    """候选列表（分页 + 状态过滤 + pending 计数；返回前脱敏）。"""
    from app.services import testset_builder
    return {"success": True,
            **testset_builder.list_candidates(dataset_id, status, limit, offset)}


@router.post("/candidates/{candidate_id}/approve")
async def approve_candidate(candidate_id: str, body: Optional[CandidateApprove] = None,
                            admin: dict = Depends(require_ops)):
    """审核通过：可编辑字段后入 eval_cases（origin 继承候选来源）。"""
    from app.services import testset_builder
    try:
        result = testset_builder.approve_candidate(
            candidate_id, admin, body.model_dump(exclude_none=True) if body else None)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, **result}


@router.post("/candidates/{candidate_id}/reject")
async def reject_candidate(candidate_id: str, body: Optional[CandidateReject] = None,
                           admin: dict = Depends(require_ops)):
    """审核拒绝（保留记录可追溯）。"""
    from app.services import testset_builder
    try:
        result = testset_builder.reject_candidate(
            candidate_id, admin, body.review_note if body else "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, **result}


@router.post("/candidates/batch-approve")
async def batch_approve_candidates(body: CandidateBatchApprove, admin: dict = Depends(require_ops)):
    """批量通过（仅处理 pending，逐条隔离）。"""
    from app.services import testset_builder
    return {"success": True, **testset_builder.batch_approve(body.ids, admin)}


# ---------------------------------------------------------------------------
# 自动构建：周期任务配置（日志挖掘 / LLM 基于知识库生成）+ 运行状态
# ---------------------------------------------------------------------------
class AutoBuildConfig(BaseModel):
    mining_enabled: bool = True
    kb_gen_enabled: bool = False
    kb_id: str = ""
    dataset_id: str = ""        # KB 生成目标评测集（缺省用「自动生成候选集」）
    count: int = 5
    interval_seconds: int = 3600


@router.get("/auto-build")
async def get_auto_build(_admin: dict = Depends(require_ops)):
    """自动构建生效配置 + 运行状态（上次运行/待审数/积压配对数）。"""
    from app.services import testset_builder
    return {"success": True, "config": testset_builder.auto_config(),
            "status": testset_builder.auto_status()}


@router.post("/auto-build")
async def save_auto_build(body: AutoBuildConfig, admin: dict = Depends(require_ops)):
    """保存自动构建配置（下一轮心跳即生效，无需重启）。"""
    from app.services import testset_builder
    try:
        cfg = testset_builder.save_auto_config(body.model_dump(), admin)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "config": cfg, "status": testset_builder.auto_status()}


@router.post("/auto-build/run")
async def run_auto_build(_admin: dict = Depends(require_ops)):
    """立即跑一轮自动构建（与周期任务同一入口，产出仍进待审池）。"""
    from app.services import testset_builder
    result = await testset_builder.run_auto_round()
    return {"success": True, "result": result, "status": testset_builder.auto_status()}


# ---------------------------------------------------------------------------
# BadCase 分析框架（多源收集 / 归因 / 转用例闭环 / 标记）
# ---------------------------------------------------------------------------
class BadCaseToCase(BaseModel):
    dataset_id: str
    question: Optional[str] = None
    reference_answer: Optional[str] = None
    expected_keywords: Optional[List[str]] = None
    expected_source: Optional[str] = None
    agent_spec: Optional[dict] = None   # Agent 源转候选时的结构化规格（审核可再编辑）


class BadCaseRetest(BaseModel):
    tags: List[str]
    dataset_id: str = ""


class BadCaseMark(BaseModel):
    status: str                 # fixed | ignored | open
    note: str = ""


@router.get("/badcases")
async def list_badcases(
    status: str = Query(""),
    category: str = Query(""),
    source_type: str = Query(""),
    domain: str = Query(""),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(require_ops),
):
    """BadCase 列表（过滤+分页+分类/状态计数；返回前脱敏；domain 区分 RAG/Agent）。"""
    from app.services import badcase
    return {"success": True,
            **badcase.list_badcases(status, category, source_type, limit, offset, domain)}


@router.post("/badcases/{badcase_id}/analyze")
async def analyze_badcase(badcase_id: str, _admin: dict = Depends(require_ops)):
    """LLM 归因增强（超时/失败降级规则化模板，不阻断）。"""
    from app.services import badcase
    try:
        analysis = await badcase.analyze(badcase_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"success": True, "analysis": analysis}


@router.post("/badcases/{badcase_id}/to-case")
async def badcase_to_case(badcase_id: str, body: BadCaseToCase,
                          admin: dict = Depends(require_ops)):
    """转评测用例：RAG 源直入草稿用例；Agent 源转候选待审核（参考答案必须补标）。"""
    from app.services import badcase
    try:
        result = badcase.to_case(badcase_id, body.dataset_id, admin,
                                 body.model_dump(exclude_none=True, exclude={"dataset_id"}))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, **result}


@router.post("/badcases/retest-by-tags")
async def badcase_retest_by_tags(body: BadCaseRetest, admin: dict = Depends(require_ops)):
    """按标签专项复测：复制匹配用例快照到新草稿集并发起 Agent 运行（不改原发布集）。"""
    from app.services import badcase
    try:
        result = await badcase.retest_by_tags(body.tags, admin, body.dataset_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, **result}


@router.post("/badcases/{badcase_id}/mark")
async def mark_badcase(badcase_id: str, body: BadCaseMark,
                       admin: dict = Depends(require_ops)):
    """人工标记已修复/忽略/重新打开。"""
    from app.services import badcase
    try:
        result = badcase.mark(badcase_id, body.status, admin, body.note)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, **result}


# ---------------------------------------------------------------------------
# 运行
# ---------------------------------------------------------------------------
class RunCreate(BaseModel):
    # 可选：经评估器发起时携带其 id，按评估器的 DeepEval 风格指标配置执行；
    # 缺省保持 Ragas 四指标（存量行为不变）。
    evaluator_id: str = ""


@router.post("/datasets/{dataset_id}/runs")
async def start_run(dataset_id: str, body: Optional[RunCreate] = None,
                    admin: dict = Depends(require_ops)):
    """发起评测运行（后台逐用例执行，立即返回 run_id）"""
    evaluator_id = (body.evaluator_id if body else "") or ""
    metrics, criteria = evaluation.evaluator_metric_config(evaluator_id)
    try:
        run_id = evaluation.start_run(
            dataset_id, admin, metrics=metrics, geval_criteria=criteria,
            hit_k=evaluation.evaluator_hit_k(evaluator_id))
    except evaluation.ConcurrentRunError as e:
        # 并发保护：统一 code/message 结构 + 409
        return JSONResponse(
            status_code=409,
            content={"code": "eval_run_in_progress", "message": str(e)},
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "run_id": run_id, "status": "running"}


@router.get("/runs")
async def list_runs(
    dataset_id: str = Query(""),
    _admin: dict = Depends(require_ops),
):
    """运行历史（含 summary 与已完成用例进度计数）。

    dataset_id 为空时返回全部评测集的运行（实验页签），附 dataset_name。
    """
    if dataset_id:
        rows = db.query(
            "SELECT * FROM eval_runs WHERE dataset_id = ? ORDER BY started_at DESC",
            (dataset_id,),
        )
    else:
        rows = db.query("SELECT * FROM eval_runs ORDER BY started_at DESC LIMIT 200")
    ds_names = {r["id"]: r["name"] for r in db.query("SELECT id, name FROM eval_datasets")}
    case_totals: dict = {}
    runs = []
    for r in rows:
        ds_id = r["dataset_id"]
        if ds_id not in case_totals:
            case_totals[ds_id] = db.query_one(
                "SELECT COUNT(*) AS c FROM eval_cases WHERE dataset_id = ?", (ds_id,)
            )["c"]
        completed = db.query_one(
            "SELECT COUNT(*) AS c FROM eval_results WHERE run_id = ?", (r["id"],)
        )["c"]
        try:
            summary = json.loads(r.get("summary") or "{}")
        except (json.JSONDecodeError, TypeError):
            summary = {}
        runs.append({
            "id": r["id"],
            "dataset_id": ds_id,
            "dataset_name": ds_names.get(ds_id, "(评测集已删除)"),
            "status": r["status"],
            "started_at": r["started_at"],
            "finished_at": r["finished_at"],
            "created_by": r["created_by"],
            "summary": summary,
            "completed": completed,
            "total": case_totals[ds_id],
        })
    return {"success": True, "runs": runs, "total": len(runs)}


@router.get("/runs/{run_id}")
async def get_run(run_id: str, _admin: dict = Depends(require_ops)):
    """运行详情（run + 聚合 summary + 逐用例结果明细 + 上一次 finished run 环比）"""
    run = db.query_one("SELECT * FROM eval_runs WHERE id = ?", (run_id,))
    if not run:
        raise HTTPException(status_code=404, detail="评测运行不存在")
    try:
        summary = json.loads(run.get("summary") or "{}")
    except (json.JSONDecodeError, TypeError):
        summary = {}

    result_rows = db.query(
        "SELECT * FROM eval_results WHERE run_id = ? ORDER BY rowid", (run_id,)
    )
    results = []
    for r in result_rows:
        d = dict(r)
        try:
            d["retrieved_sources"] = json.loads(d.get("retrieved_sources") or "[]")
        except (json.JSONDecodeError, TypeError):
            d["retrieved_sources"] = []
        try:
            d["metric_details"] = json.loads(d.get("metric_details") or "{}")
        except (json.JSONDecodeError, TypeError):
            d["metric_details"] = {}
        results.append(d)

    # 环比基准：本 run 之前、同评测集最近一次 finished run
    prev = db.query_one(
        "SELECT id, summary FROM eval_runs"
        " WHERE dataset_id = ? AND status = 'finished' AND started_at < ?"
        " ORDER BY started_at DESC LIMIT 1",
        (run["dataset_id"], run["started_at"]),
    )
    prev_summary = {}
    if prev:
        try:
            prev_summary = json.loads(prev.get("summary") or "{}")
        except (json.JSONDecodeError, TypeError):
            prev_summary = {}

    return {
        "success": True,
        "run": {
            "id": run["id"],
            "dataset_id": run["dataset_id"],
            "status": run["status"],
            "started_at": run["started_at"],
            "finished_at": run["finished_at"],
            "created_by": run["created_by"],
            "summary": summary,
        },
        "results": results,
        "prev_run_id": prev["id"] if prev else None,
        "prev_summary": prev_summary,
    }


# ---------------------------------------------------------------------------
# 评估器（基于已有评测集构建的评测工作流）
# ---------------------------------------------------------------------------
class EvaluatorCreate(BaseModel):
    name: str
    dataset_id: str
    description: str = ""
    # DeepEval 风格指标配置：空=默认 Ragas 四指标；可选 hallucination/geval 等
    metrics: Optional[List[str]] = None
    geval_criteria: str = ""
    hit_k: int = 5              # 检索层 Hit@K 的 K（排名指标窗口）


def _metric_config_json(metrics: Optional[List[str]], criteria: str) -> str:
    """评估器指标配置序列化（空配置存空串=默认 Ragas 四指标，兼容存量）。"""
    from app.services.deepeval_metrics import ALL_METRICS
    names = [str(m).strip() for m in (metrics or []) if str(m).strip() in ALL_METRICS]
    if not names and not (criteria or "").strip():
        return ""
    return json.dumps({"metrics": names, "geval_criteria": (criteria or "").strip()[:500]},
                      ensure_ascii=False)


def _parse_metric_config(raw: str) -> dict:
    """评估器 metrics 列 → 前端展示结构 {metrics: [...], geval_criteria: str}。"""
    try:
        cfg = json.loads(raw) if (raw or "").strip() else {}
    except (json.JSONDecodeError, TypeError):
        cfg = {}
    if isinstance(cfg, list):
        cfg = {"metrics": cfg}
    if not isinstance(cfg, dict):
        cfg = {}
    return {"metrics": cfg.get("metrics") or [], "geval_criteria": cfg.get("geval_criteria") or ""}


@router.get("/evaluators")
async def list_evaluators(_admin: dict = Depends(require_ops)):
    """评估器列表（绑定评测集名称/用例数 + 运行次数与最近一次运行 + 指标配置）"""
    rows = db.query("SELECT * FROM eval_evaluators ORDER BY created_at DESC")
    result = []
    for e in rows:
        ds = db.query_one("SELECT id, name FROM eval_datasets WHERE id = ?", (e["dataset_id"],))
        case_count = db.query_one(
            "SELECT COUNT(*) AS c FROM eval_cases WHERE dataset_id = ?", (e["dataset_id"],)
        )["c"]
        run_count = db.query_one(
            "SELECT COUNT(*) AS c FROM eval_runs WHERE dataset_id = ?", (e["dataset_id"],)
        )["c"]
        last_run = db.query_one(
            "SELECT id, status, started_at, finished_at, summary FROM eval_runs"
            " WHERE dataset_id = ? ORDER BY started_at DESC LIMIT 1",
            (e["dataset_id"],),
        )
        result.append({
            **e,
            "metric_config": _parse_metric_config(e.get("metrics") or ""),
            "dataset_name": ds["name"] if ds else "(评测集已删除)",
            "dataset_exists": bool(ds),
            "case_count": case_count,
            "run_count": run_count,
            "last_run": last_run,
        })
    return {"success": True, "evaluators": result, "total": len(result)}


@router.post("/evaluators")
async def create_evaluator(body: EvaluatorCreate, admin: dict = Depends(require_ops)):
    """基于已有评测集创建评估器（评测工作流，可配置 DeepEval 风格指标集）"""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="评估器名称不能为空")
    ds = db.query_one("SELECT id FROM eval_datasets WHERE id = ?", (body.dataset_id,))
    if not ds:
        raise HTTPException(status_code=404, detail="绑定的评测集不存在")
    ev_id = _new_id()
    db.execute(
        "INSERT INTO eval_evaluators (id, name, dataset_id, description, created_by, created_at, metrics, hit_k)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (ev_id, name, body.dataset_id, body.description.strip(), admin.get("username", ""), _now(),
         _metric_config_json(body.metrics, body.geval_criteria), max(1, min(50, int(body.hit_k or 5)))),
    )
    row = db.query_one("SELECT * FROM eval_evaluators WHERE id = ?", (ev_id,))
    return {"success": True, "evaluator": row}


class EvaluatorUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    metrics: Optional[List[str]] = None
    geval_criteria: Optional[str] = None
    hit_k: Optional[int] = None


@router.put("/evaluators/{evaluator_id}")
async def update_evaluator(evaluator_id: str, body: EvaluatorUpdate, _admin: dict = Depends(require_ops)):
    """编辑评估器名称/描述/指标配置（绑定评测集不可变更）"""
    row = db.query_one("SELECT * FROM eval_evaluators WHERE id = ?", (evaluator_id,))
    if not row:
        raise HTTPException(status_code=404, detail="评估器不存在")
    name = (body.name if body.name is not None else row["name"]).strip()
    if not name:
        raise HTTPException(status_code=400, detail="评估器名称不能为空")
    description = (body.description if body.description is not None else row["description"]).strip()
    if body.metrics is not None or body.geval_criteria is not None:
        cur = _parse_metric_config(row.get("metrics") or "")
        metrics = body.metrics if body.metrics is not None else cur["metrics"]
        criteria = body.geval_criteria if body.geval_criteria is not None else cur["geval_criteria"]
        config_json = _metric_config_json(metrics, criteria)
    else:
        config_json = row.get("metrics") or ""
    hit_k = (max(1, min(50, int(body.hit_k))) if body.hit_k is not None
             else int(row.get("hit_k") or 5))
    db.execute(
        "UPDATE eval_evaluators SET name = ?, description = ?, metrics = ?, hit_k = ? WHERE id = ?",
        (name, description, config_json, hit_k, evaluator_id),
    )
    updated = db.query_one("SELECT * FROM eval_evaluators WHERE id = ?", (evaluator_id,))
    return {"success": True, "evaluator": updated}


@router.delete("/evaluators/{evaluator_id}")
async def delete_evaluator(evaluator_id: str, _admin: dict = Depends(require_ops)):
    """删除评估器（不影响评测集与运行历史）"""
    row = db.query_one("SELECT id FROM eval_evaluators WHERE id = ?", (evaluator_id,))
    if not row:
        raise HTTPException(status_code=404, detail="评估器不存在")
    db.execute("DELETE FROM eval_evaluators WHERE id = ?", (evaluator_id,))
    return {"success": True}


# ---------------------------------------------------------------------------
# Agent 轨迹评测（离线真实运行 + 在线 trace 采样 + 手动单 trace）
# ---------------------------------------------------------------------------
class AgentRunCreate(BaseModel):
    dataset_id: str
    match_mode: str = "superset"    # strict | unordered | subset | superset
    args_match: bool = False
    dataset_version_id: str = ""    # 发布版本快照（缺省=当前草稿，历史轨迹集兼容运行）
    profile_version_id: str = ""    # 评估器组合发布版本（缺省=核心组合默认）
    budget: Optional[dict] = None   # {max_agent_calls, max_judge_calls, max_minutes}
    mode: str = "react"             # react | plan_execute


class AgentTraceEvaluate(BaseModel):
    expected_tools: Optional[List] = None   # 工具名序列或 {name, args} 对象序列
    match_mode: str = "superset"
    args_match: bool = False


@router.post("/agent/runs")
async def start_agent_run(body: AgentRunCreate, admin: dict = Depends(require_ops)):
    """发起 Agent 离线评测（v2：版本快照/组合/预算冻结，立即返回 run_id）。"""
    from app.services import agent_eval
    try:
        run_id = agent_eval.start_agent_run(
            body.dataset_id, admin, body.match_mode, body.args_match,
            dataset_version_id=body.dataset_version_id,
            profile_version_id=body.profile_version_id,
            budget=body.budget, mode=body.mode)
    except evaluation.ConcurrentRunError as e:
        return JSONResponse(status_code=409,
                            content={"code": "agent_eval_in_progress", "message": str(e)})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "run_id": run_id, "status": "running"}


@router.post("/agent/runs/{run_id}/cancel")
async def cancel_agent_run(run_id: str, _admin: dict = Depends(require_ops)):
    """请求取消：停止派发并取消可取消任务；已发出的供应商调用不可撤销。"""
    from app.services import agent_eval
    try:
        return {"success": True, **agent_eval.cancel_run(run_id)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/agent/runs/{run_id}/retry")
async def retry_agent_run(run_id: str, admin: dict = Depends(require_ops)):
    """显式重试：仅未完成用例，新运行关联基线，不覆盖原结果。"""
    from app.services import agent_eval
    try:
        new_id = agent_eval.retry_run(run_id, admin)
    except evaluation.ConcurrentRunError as e:
        return JSONResponse(status_code=409,
                            content={"code": "agent_eval_in_progress", "message": str(e)})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "run_id": new_id, "base_run_id": run_id, "status": "running"}


@router.get("/agent/runs")
async def list_agent_runs(dataset_id: str = Query(""), _admin: dict = Depends(require_ops)):
    """Agent 评测运行历史（含 summary 与进度计数）。"""
    from app.services import agent_eval
    runs = agent_eval.list_runs(dataset_id)
    return {"success": True, "runs": runs, "total": len(runs)}


@router.get("/agent/runs/compare")
async def compare_agent_runs(base_id: str = Query(...), target_id: str = Query(...),
                             _admin: dict = Depends(require_ops)):
    """同集基线对比：逐例差异 + 版本漂移检测（漂移时拒绝静默直接比较）。"""
    from app.services import agent_eval
    base = agent_eval.get_run(base_id)
    target = agent_eval.get_run(target_id)
    if not base or not target:
        raise HTTPException(status_code=404, detail="对比运行不存在")
    b_run, t_run = base["run"], target["run"]
    bs = b_run.get("snapshot") or {}
    ts = t_run.get("snapshot") or {}
    drift = []
    if b_run["dataset_id"] != t_run["dataset_id"]:
        drift.append("评测集不同")
    if (b_run.get("dataset_version_id") or "") != (t_run.get("dataset_version_id") or ""):
        drift.append("数据集版本不同（草稿与发布或不同发布版本不可直接比较）")
    if bs.get("cases_hash") and ts.get("cases_hash") and bs["cases_hash"] != ts["cases_hash"]:
        drift.append("用例内容指纹不同")
    if bs.get("prompt_hash") and ts.get("prompt_hash") and bs["prompt_hash"] != ts["prompt_hash"]:
        drift.append("被测 Prompt 不同（实验变量，报告需明确变化项）")
    judge_mixed = (b_run.get("profile_version_id") or "") != (t_run.get("profile_version_id") or "")
    if judge_mixed:
        drift.append("评估器组合/裁判版本不同（须同版裁判复评两边后再比较）")
    b_map = {r["case_id"]: r for r in base["results"]}
    t_map = {r["case_id"]: r for r in target["results"]}

    def _slim(r):
        if not r:
            return None
        return {"status": r.get("status"), "exec_status": r.get("exec_status"),
                "answer": (r.get("answer") or "")[:500],
                "gate": (r.get("gate") or {}).get("verdict"),
                "metrics": {m["metric"]: m.get("score") for m in r.get("metrics") or []}}

    cases = []
    for cid in dict.fromkeys(list(b_map) + list(t_map)):
        b, t = b_map.get(cid), t_map.get(cid)
        bm = {m["metric"]: m.get("score") for m in (b or {}).get("metrics") or []}
        tm = {m["metric"]: m.get("score") for m in (t or {}).get("metrics") or []}
        deltas = {m: round(tm[m] - bm[m], 4) for m in sorted(set(bm) & set(tm))
                  if bm[m] is not None and tm[m] is not None}
        cases.append({"case_id": cid, "question": (t or b).get("question") or "",
                      "base": _slim(b), "target": _slim(t), "metric_deltas": deltas,
                      "only_in": "" if b and t else ("base" if b else "target")})
    return {"success": True, "comparable": not drift, "drift": drift,
            "base": {"id": base_id, "status": b_run["status"], "summary": b_run["summary"]},
            "target": {"id": target_id, "status": t_run["status"], "summary": t_run["summary"]},
            "cases": cases}


@router.get("/agent/runs/{run_id}")
async def get_agent_run(run_id: str, _admin: dict = Depends(require_ops)):
    """Agent 评测详情（run + summary + 逐用例轨迹与六指标）。"""
    from app.services import agent_eval
    data = agent_eval.get_run(run_id)
    if not data:
        raise HTTPException(status_code=404, detail="Agent 评测运行不存在")
    return {"success": True, "run": data}


@router.get("/agent/online")
async def list_agent_online(
    days: int = Query(7, ge=1, le=90),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(require_ops),
):
    """在线 Agent 评测：近窗口聚合 + 明细（返回前脱敏）。"""
    from app.services import agent_eval
    agg = agent_eval.aggregate(days)
    listing = agent_eval.list_online(limit, offset, days)
    return {"success": True, "aggregate": agg, **listing}


@router.post("/agent/traces/{trace_id}/evaluate")
async def evaluate_agent_trace(trace_id: str, body: Optional[AgentTraceEvaluate] = None,
                               _admin: dict = Depends(require_ops)):
    """手动单 trace 评测（可附期望工具序列与匹配模式）。"""
    from app.services import agent_eval
    body = body or AgentTraceEvaluate()
    try:
        result = await agent_eval.evaluate_trace(
            trace_id, body.expected_tools, body.match_mode, body.args_match)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, **result}


@router.get("/agent/datasets/{dataset_id}/preflight")
async def agent_preflight(dataset_id: str, version_id: str = Query(""),
                          profile_version_id: str = Query(""),
                          _admin: dict = Depends(require_ops)):
    """任务发起前预检查：字段/证据就绪问题 + 预计调用数（预算确认依据）。"""
    from app.services import agent_eval_metrics as aem
    from app.services import agent_eval_store as store
    ds = db.query_one("SELECT * FROM eval_datasets WHERE id = ?", (dataset_id,))
    if not ds:
        raise HTTPException(status_code=404, detail="评测集不存在")
    if (ds.get("kind") or "rag") != "agent":
        raise HTTPException(status_code=400, detail="该评测集不是 Agent 类型")
    if version_id:
        version = store.get_dataset_version(version_id)
        if not version or version.get("dataset_id") != dataset_id:
            raise HTTPException(status_code=400, detail="发布版本不存在或不属于该评测集")
        cases = version.get("cases") or []
    else:
        cases = [dict(c) for c in db.query(
            "SELECT * FROM eval_cases WHERE dataset_id = ? ORDER BY created_at, rowid",
            (dataset_id,))]
    problems = []
    for c in cases:
        issues = store.publish_readiness(c)
        if issues:
            problems.append({"case_id": c.get("id"), "question": c.get("question") or "",
                             "issues": issues})
    if profile_version_id:
        pv = store.get_profile_version(profile_version_id)
        if not pv:
            raise HTTPException(status_code=400, detail="评估器组合发布版本不存在")
        profile_config = pv.get("config") or {}
    else:
        profile_config = aem.DEFAULT_PROFILE
    selected = set(profile_config.get("metrics") or [])
    # 裁判调用估算（correctness/要点一次裁判产两指标；规划两项各一次）
    judge_metrics = {"correctness", "behavior_boundary", "safety_compliance",
                     "task_completion", "tool_correctness", "argument_correctness",
                     "step_efficiency", "trajectory_judge", "plan_quality",
                     "plan_adherence", "contextual_precision", "contextual_recall"}
    per_case = len(selected & judge_metrics)
    return {"success": True, "case_count": len(cases), "ready": not problems,
            "problems": problems, "profile_metrics": sorted(selected),
            "estimated_calls": {"agent": len(cases), "judge": len(cases) * per_case},
            "note": "估算为裁判调用上限口径；实际以运行预算计账为准"}


@router.get("/agent/metrics")
async def agent_metric_registry(_admin: dict = Depends(require_ops)):
    """评估器注册表（输入要求/方向/阈值/必测）+ 三套组合模板。"""
    from app.services import agent_eval_metrics as aem
    return {"success": True, "registry": aem.REGISTRY,
            "core": aem.CORE_METRICS, "process": aem.PROCESS_METRICS,
            "retrieval": aem.RETRIEVAL_METRICS, "default_profile": aem.DEFAULT_PROFILE}


class AgentProfileCreate(BaseModel):
    name: str
    description: str = ""
    config: dict


class AgentProfileUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    config: Optional[dict] = None


@router.get("/agent/profiles")
async def list_agent_profiles(_admin: dict = Depends(require_ops)):
    from app.services import agent_eval_store as store
    return {"success": True, "profiles": store.list_profiles()}


@router.post("/agent/profiles")
async def create_agent_profile(body: AgentProfileCreate, admin: dict = Depends(require_ops)):
    from app.services import agent_eval_store as store
    try:
        row = store.create_profile(body.name, body.description, body.config, admin)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "profile": {**row, "config": json.loads(row["config"] or "{}")}}


@router.put("/agent/profiles/{profile_id}")
async def update_agent_profile(profile_id: str, body: AgentProfileUpdate,
                               admin: dict = Depends(require_ops)):
    from app.services import agent_eval_store as store
    try:
        row = store.update_profile(profile_id, body.model_dump(exclude_none=True), admin)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "profile": {**row, "config": json.loads(row["config"] or "{}")}}


@router.delete("/agent/profiles/{profile_id}")
async def delete_agent_profile(profile_id: str, _admin: dict = Depends(require_ops)):
    from app.services import agent_eval_store as store
    try:
        store.delete_profile(profile_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True}


@router.post("/agent/profiles/{profile_id}/publish")
async def publish_agent_profile(profile_id: str, admin: dict = Depends(require_ops)):
    """组合发布后不可原地改变；修订需再发布新版本。"""
    from app.services import agent_eval_store as store
    try:
        return {"success": True, **store.publish_profile(profile_id, admin)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/agent/profile-versions/{version_id}")
async def get_agent_profile_version(version_id: str, _admin: dict = Depends(require_ops)):
    from app.services import agent_eval_store as store
    row = store.get_profile_version(version_id)
    if not row:
        raise HTTPException(status_code=404, detail="组合版本不存在")
    return {"success": True, "version": row}


class AgentReviewCreate(BaseModel):
    owner_kind: str = "agent_result"   # agent_result | agent_online
    owner_id: str
    metric: str
    new_score: float
    reason: str


@router.post("/agent/reviews")
async def add_agent_review(body: AgentReviewCreate, admin: dict = Depends(require_ops)):
    """追加式人工复核：记录原分/新分/理由/人员，不覆盖自动结果。"""
    from app.services import agent_eval_store as store
    if body.owner_kind not in ("agent_result", "agent_online"):
        raise HTTPException(status_code=400, detail="无效复核对象类型")
    try:
        review = store.add_review(body.owner_kind, body.owner_id, body.metric,
                                  body.new_score, body.reason,
                                  admin.get("username") or admin.get("id") or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "review": review}


class AgentOnlineConfigUpdate(BaseModel):
    enabled: Optional[bool] = None
    sample_rate: Optional[float] = None
    max_per_round: Optional[int] = None


@router.get("/agent/online/config")
async def get_agent_online_config(_admin: dict = Depends(require_ops)):
    from app.services import agent_eval
    return {"success": True, "config": agent_eval.agent_online_config()}


@router.put("/agent/online/config")
async def update_agent_online_config(body: AgentOnlineConfigUpdate,
                                     _admin: dict = Depends(require_ops)):
    """在线采样配置（展示与执行同一口径）；重新启用从当前时间生效，不回扫历史。"""
    from app.services import agent_eval
    from app.services.config_manager import runtime_config
    prev_enabled = agent_eval.agent_online_enabled()
    if body.enabled is not None:
        runtime_config.set("agent_online_eval_enabled", bool(body.enabled))
        if body.enabled and not prev_enabled:
            runtime_config.set("agent_online_eval_since", _now())
    if body.sample_rate is not None:
        if not 0.0 <= body.sample_rate <= 1.0:
            raise HTTPException(status_code=400, detail="采样率必须在 0~1 范围")
        runtime_config.set("agent_online_sample_rate", float(body.sample_rate))
    if body.max_per_round is not None:
        if not 1 <= body.max_per_round <= 50:
            raise HTTPException(status_code=400, detail="单轮上限必须在 1~50 范围")
        runtime_config.set("agent_online_max_per_round", int(body.max_per_round))
    return {"success": True, "config": agent_eval.agent_online_config()}


# ---------------------------------------------------------------------------
# Prompt / Skill 专项评测（静态断言 + Rubric 打分 + A/B + 优化上线）
# ---------------------------------------------------------------------------
class PromptSkillEvalCreate(BaseModel):
    target_type: str            # prompt | skill
    target_id: str = ""         # skill 时为技能 id；prompt 固定 system_prompt
    baseline_run_id: str = ""   # 关联完整 Agent 回归基线运行（快速 A/B 不代替回归结论）
    candidate_run_id: str = ""  # 关联候选实验运行


class PromptSkillABCreate(BaseModel):
    dataset_id: str


class PromptSkillPublish(BaseModel):
    content: Optional[str] = None   # 缺省用建议 optimized 文本；可在建议基础上二次编辑后上线


@router.get("/prompt-skill/targets")
async def list_prompt_skill_targets(admin: dict = Depends(require_ops)):
    """可评测目标：系统提示词（当前生效）+ 当前管理员的用户技能。"""
    owner_id = admin.get("id") or ""
    return {"success": True, "targets": prompt_skill_eval.list_targets(owner_id)}


@router.get("/prompt-skill/prompt-versions")
async def list_prompt_versions(_admin: dict = Depends(require_ops)):
    """系统提示词版本历史与当前生效版本（「上线」记录）。"""
    return {
        "success": True,
        "active": prompt_store.get_active_version(),
        "default_body": prompt_store.DEFAULT_BODY,
        "versions": prompt_store.list_versions(),
    }


@router.post("/prompt-skill/evaluate")
async def create_prompt_skill_eval(body: PromptSkillEvalCreate, admin: dict = Depends(require_ops)):
    """发起 Prompt/Skill 评测（后台执行断言 + Rubric 打分 + 优化建议，立即返回 eval_id）。"""
    owner_id = admin.get("id") or ""
    try:
        eval_id = prompt_skill_eval.start_evaluation(
            body.target_type, body.target_id, owner_id, admin,
            baseline_run_id=body.baseline_run_id, candidate_run_id=body.candidate_run_id
        )
    except prompt_skill_eval.ConcurrentEvalError as e:
        return JSONResponse(status_code=409,
                            content={"code": "prompt_eval_in_progress", "message": str(e)})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "eval_id": eval_id, "status": "running"}


@router.get("/prompt-skill/evals")
async def list_prompt_skill_evals(
    target_type: str = Query(""),
    target_id: str = Query(""),
    limit: int = Query(30, ge=1, le=100),
    _admin: dict = Depends(require_ops),
):
    """Prompt/Skill 评测历史（概要，不含长文本正文）。"""
    return {"success": True, **prompt_skill_eval.list_evals(target_type, target_id, limit)}


@router.get("/prompt-skill/evals/{eval_id}")
async def get_prompt_skill_eval(eval_id: str, _admin: dict = Depends(require_ops)):
    """评测详情：断言 + Rubric 各维度 + 优化建议 + A/B 结果 + 上线状态。"""
    data = prompt_skill_eval.get_eval(eval_id)
    if not data:
        raise HTTPException(status_code=404, detail="评测记录不存在")
    return {"success": True, "eval": data}


@router.post("/prompt-skill/evals/{eval_id}/ab")
async def start_prompt_skill_ab(eval_id: str, body: PromptSkillABCreate,
                                admin: dict = Depends(require_ops)):
    """对优化候选发起 A/B 行为对比（在真实问答链路上 pairwise 裁判，后台执行）。"""
    try:
        result = prompt_skill_eval.start_ab(eval_id, body.dataset_id, admin)
    except prompt_skill_eval.ConcurrentEvalError as e:
        return JSONResponse(status_code=409,
                            content={"code": "prompt_eval_in_progress", "message": str(e)})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, **result}


@router.post("/prompt-skill/evals/{eval_id}/publish")
async def publish_prompt_skill(eval_id: str, body: PromptSkillPublish,
                               admin: dict = Depends(require_ops)):
    """上线：Prompt 发布为新版本（chat 即刻采用）；Skill 更新内容（重跑安全预审）。"""
    result = prompt_skill_eval.publish(eval_id, admin, body.content)
    if result.get("error"):
        return JSONResponse(status_code=400, content={"success": False, **result})
    return {"success": True, **result}

