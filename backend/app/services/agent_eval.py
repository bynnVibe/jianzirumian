"""
见字如面 - Agent 评测框架（企业知识问答融合，schema_version=2）

双模式：
- 离线：kind=agent 评测集逐用例真实运行 Agent（eval_policy 隔离：禁联网/禁写工具/
  知识范围限定），消费 SSE 至结束后对轨迹评分，写 agent_eval_runs/results；
  v2 运行冻结配置快照、计账预算、支持取消/心跳/启动中断恢复，动态指标 + 证据 + 门禁；
- 在线：终态 chat trace 按 ended_at 扫描 + work 表去重抽样，跑无参考指标集，
  写 agent_online_evals，聚合回流可观测性质量指标与告警规则。

框架映射（自研实现，零新增重依赖）：
- AgentEvals：trajectory match 四模式（v2 均消费匹配实例）+ trajectory LLM-as-judge；
- DeepEval Agent 三层：执行层/动作层/推理层六指标；无 plan 不再默认满分（NA/缺测语义
  由 agent_eval_metrics 统一裁决）；
- 企业知识问答核心组合：正确性/要点覆盖/证据忠实度/无依据主张率/引用有效性/答复边界/
  安全合规（见 agent_eval_metrics.REGISTRY）。

设计要点：LLM 裁判单点失败/超时降级 None（不计均值）不中断 run；离线并发 1 串行
防 LLM 风暴；被测调用与裁判分开计账并计入任务预算；原始文本落库不改写，API 返回前
经 redact_log_text 脱敏。运行状态：running/completed/failed/canceled/interrupted。
"""
import asyncio
import contextvars
import hashlib
import json
import logging
import random
import time
import uuid
from datetime import datetime, timedelta
from typing import List, Optional

from app.config import settings
from app.core import call_context
from app.core import db
from app.core.llm import LLMFactory

logger = logging.getLogger("jianziruyang.agent_eval")

_PERIODIC_TASK: Optional[asyncio.Task] = None
_BG_TASKS: set = set()
_RUN_TASKS: dict = {}  # run_id → 后台任务（取消时停止派发并取消可取消任务）
_CURSOR_KEY = "agent_online_eval_cursor"  # legacy：v2 改用 work 表去重，不再游标推进

METRIC_TIMEOUT = 30
MATCH_MODES = ("strict", "unordered", "subset", "superset")
AVAILABLE_TOOLS = ["search_knowledge", "web_search"]
RUN_ACTIVE_STATES = ("queued", "running")
RUN_TERMINAL_STATES = ("completed", "finished", "failed", "canceled", "interrupted")
_NULL_SCORES = {k: None for k in ("task_completion", "tool_correctness",
                                  "argument_correctness", "step_efficiency",
                                  "plan_quality", "plan_adherence", "trajectory_judge")}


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


def _json_slim(payload, limit: int = 8000) -> str:
    """结构化裁剪 JSON（绝不截坏字符串）：先压缩工具 output，再逐项丢弃。"""
    body = json.dumps(payload, ensure_ascii=False)
    if len(body) <= limit:
        return body
    if isinstance(payload, list):
        slim = [{**t, "output": (t.get("output") or "")[:300]} if isinstance(t, dict) else t
                for t in payload]
        body = json.dumps(slim, ensure_ascii=False)
        if len(body) <= limit:
            return body
        while slim and len(body) > limit:
            slim.pop()
            body = json.dumps(slim, ensure_ascii=False)
        return body
    if isinstance(payload, dict):
        slim = {k: (v[:2000] if isinstance(v, str) else v) for k, v in payload.items()}
        body = json.dumps(slim, ensure_ascii=False)
        if len(body) <= limit:
            return body
    return json.dumps({"note": "内容超限，结构化裁剪后仍过大", "truncated": True},
                      ensure_ascii=False)


# ---------------------------------------------------------------------------
# 任务预算：被测调用/裁判分开计账，全部计入预算；不足停止新调用（保留已完成结果）
# ---------------------------------------------------------------------------
class BudgetExceeded(Exception):
    """预算耗尽（停止派发新调用；已完成结果保留，未完成项不得算通过）。"""


class _Budget:
    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self.agent_calls = 0
        self.judge_calls = 0
        self.exhausted = False
        self.started = time.monotonic()

    def _check(self):
        max_agent = int(self.cfg.get("max_agent_calls") or 0)
        max_judge = int(self.cfg.get("max_judge_calls") or 0)
        max_minutes = float(self.cfg.get("max_minutes") or 0)
        reason = ""
        if max_agent and self.agent_calls > max_agent:
            reason = f"被测调用超出预算（{self.agent_calls}/{max_agent}）"
        elif max_judge and self.judge_calls > max_judge:
            reason = f"裁判调用超出预算（{self.judge_calls}/{max_judge}）"
        elif max_minutes and (time.monotonic() - self.started) > max_minutes * 60:
            reason = f"任务期限超出预算（{max_minutes} 分钟）"
        if reason:
            self.exhausted = True
            raise BudgetExceeded(reason)

    def charge_agent(self):
        self.agent_calls += 1
        self._check()

    def charge_judge(self):
        self.judge_calls += 1
        self._check()

    def used(self) -> dict:
        return {"agent_calls": self.agent_calls, "judge_calls": self.judge_calls,
                "elapsed_seconds": int(time.monotonic() - self.started),
                "exhausted": self.exhausted}


_BUDGET_CTX: contextvars.ContextVar[Optional[_Budget]] = contextvars.ContextVar(
    "agent_eval_budget", default=None)


# ---------------------------------------------------------------------------
# 轨迹提取（agent_spans → 工具序列 / plan 检测 / 最终答案）
# ---------------------------------------------------------------------------
def trace_trajectory(trace_id: str) -> dict:
    """trace → {tools:[{name,args,output,status}], has_plan, plan_text, answer, trace}。

    工具名归一化：plan_execute 模式的 `tool#stepN` 还原为裸工具名；
    最终答案取 trace 末个有输出的 llm span（离线运行优先用 result 回填答案）。
    """
    spans = db.query(
        "SELECT kind, name, input, output, status FROM agent_spans"
        " WHERE trace_id = ? ORDER BY seq, rowid", (trace_id,))
    tools, has_plan, plan_text, last_llm_output = [], False, "", ""
    for s in spans:
        if s["kind"] == "tool":
            args = _loads(s.get("input"), {})
            tools.append({
                "name": (s.get("name") or "").split("#")[0],
                "args": args,
                "output": (s.get("output") or "")[:2000],
                "status": s.get("status") or "ok",
            })
        elif s["kind"] == "llm":
            if s.get("name") == "plan":
                has_plan = True
                plan_text = s.get("output") or ""
            if (s.get("output") or "").strip():
                last_llm_output = s["output"]
    trace = db.query_one("SELECT * FROM agent_traces WHERE id = ?", (trace_id,))
    return {"tools": tools, "has_plan": has_plan, "plan_text": plan_text,
            "answer": last_llm_output, "trace": trace}


# ---------------------------------------------------------------------------
# AgentEvals 映射：trajectory match 四模式（默认工具名匹配，可选 args 匹配）
# ---------------------------------------------------------------------------
def _norm_args(args) -> str:
    return json.dumps(args or {}, sort_keys=True, ensure_ascii=False)


def _expected_items(expected) -> List[dict]:
    """期望序列元素：str=工具名；dict={name, args}（args 缺省=None 表示不限参数）。"""
    items = []
    for e in expected or []:
        if isinstance(e, dict):
            items.append({"name": str(e.get("name") or ""), "args": e.get("args")})
        elif str(e).strip():
            items.append({"name": str(e).strip(), "args": None})
    return items


def trajectory_match(actual: List[dict], expected, mode: str = "superset",
                     args_match: bool = False) -> bool:
    """四模式轨迹匹配：strict(有序相等)/unordered(多重集相等)/subset(实际⊆期望)/
    superset(实际⊇期望)。args_match 时期望项带 args 的按规范化 JSON 相等比较。"""
    exp = _expected_items(expected)
    act = [{"name": t.get("name") or "", "args": t.get("args")} for t in actual or []]

    def _pair_ok(a: dict, e: dict) -> bool:
        if a["name"] != e["name"]:
            return False
        if args_match and e["args"] is not None:
            return _norm_args(a["args"]) == _norm_args(e["args"])
        return True

    if mode == "strict":
        return len(act) == len(exp) and all(_pair_ok(a, e) for a, e in zip(act, exp))
    if mode == "unordered":
        if len(act) != len(exp):
            return False
        remaining = list(exp)
        for a in act:
            idx = next((i for i, e in enumerate(remaining) if _pair_ok(a, e)), None)
            if idx is None:
                return False
            remaining.pop(idx)
        return True
    if mode == "subset":
        return all(any(_pair_ok(a, e) for e in exp) for a in act)
    if mode == "superset":
        return all(any(_pair_ok(a, e) for a in act) for e in exp)
    return False


# ---------------------------------------------------------------------------
# DeepEval 映射：LLM 裁判（assistant 角色，超时/失败降级 None）
# ---------------------------------------------------------------------------
async def _judge_json(messages: List[dict]) -> dict:
    budget = _BUDGET_CTX.get()
    if budget is not None:
        budget.charge_judge()  # 裁判调用计账（超预算抛 BudgetExceeded 停止新调用）
    llm = LLMFactory.create_for_role("assistant")
    collected: List[str] = []

    async def _call():
        async for chunk in llm.chat(messages, stream=True):
            collected.append(chunk)

    await asyncio.wait_for(_call(), timeout=METRIC_TIMEOUT)
    from app.services import wiki
    return wiki._extract_json("".join(collected))


def _score01(value) -> Optional[float]:
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    return round(max(0.0, min(1.0, score)), 4)


def _steps_summary(tools: List[dict]) -> str:
    if not tools:
        return "（无工具调用）"
    lines = []
    for i, t in enumerate(tools[:20]):
        args = json.dumps(t.get("args") or {}, ensure_ascii=False)[:120]
        lines.append(f"{i + 1}. {t['name']}({args}) → {t.get('status') or 'ok'}")
    return "\n".join(lines)


async def _m_task_completion(question: str, answer: str, tools: List[dict]) -> tuple:
    """执行层：任务完成度（LLM judge：task=input，outcome=答案+步骤摘要）。"""
    messages = [
        {"role": "system", "content": (
            "你是 Agent 任务完成度评审。给定用户任务与 Agent 的最终回答及执行步骤，"
            "判断任务是否被完整、正确地完成。只输出 JSON：\n"
            '{"score": 0.0到1.0的小数, "reason": "一句话理由"}')},
        {"role": "user", "content": (
            f"【任务】{question[:800]}\n\n【最终回答】{(answer or '（空）')[:1500]}\n\n"
            f"【执行步骤】\n{_steps_summary(tools)}")},
    ]
    data = await _judge_json(messages)
    return _score01(data.get("score")), {"reason": str(data.get("reason") or "")[:300]}


async def _m_tool_correctness(question: str, tools: List[dict], expected,
                              args_match: bool) -> tuple:
    """动作层：工具正确性。有期望=正确调用数/总调用数；无期望=工具成功率；
    可选 LLM 最优性（可用工具集约束）取 min。"""
    if not tools:
        return (1.0 if not expected else 0.0), {"basis": "no_tools"}
    exp = _expected_items(expected)
    if exp:
        remaining = list(exp)
        correct = 0
        for t in tools:
            idx = next((i for i, e in enumerate(remaining)
                        if trajectory_match([t], [e], "strict", args_match)), None)
            if idx is not None:
                correct += 1
                remaining.pop(idx)
        score = round(correct / len(tools), 4)
        detail = {"basis": "expected", "correct": correct, "total": len(tools)}
    else:
        ok = sum(1 for t in tools if (t.get("status") or "ok") == "ok")
        score = round(ok / len(tools), 4)
        detail = {"basis": "success_rate", "ok": ok, "total": len(tools)}
    # LLM 最优性：调用是否必要（可用工具集外的调用视为不必要）
    try:
        messages = [
            {"role": "system", "content": (
                "你是 Agent 工具使用评审。可用工具集为 "
                f"{json.dumps(AVAILABLE_TOOLS, ensure_ascii=False)}。给定任务与工具调用序列，"
                "逐次判断该调用对完成任务是否必要且工具选择恰当。只输出 JSON：\n"
                '{"verdicts": [1, 0]}（1=必要恰当，0=冗余或选择不当；长度与调用数一致）')},
            {"role": "user", "content": (
                f"【任务】{question[:800]}\n\n【调用序列】\n{_steps_summary(tools)}")},
        ]
        data = await _judge_json(messages)
        verdicts = data.get("verdicts") or []
        if isinstance(verdicts, list) and verdicts:
            vals = [1 if v in (1, True, "1") else 0 for v in verdicts[:len(tools)]]
            llm_score = round(sum(vals) / len(tools), 4)
            score = min(score, llm_score)
            detail["llm_optimality"] = llm_score
    except Exception as e:
        detail["llm_optimality_degraded"] = str(e)[:120]
    return score, detail


async def _m_argument_correctness(question: str, tools: List[dict]) -> tuple:
    """动作层：参数正确性（无参考）：逐调用判 args 是否由任务逻辑导出 → 比例。"""
    if not tools:
        return 1.0, {"basis": "no_tools"}
    calls = "\n".join(
        f"{i + 1}. {t['name']} 参数={json.dumps(t.get('args') or {}, ensure_ascii=False)[:200]}"
        for i, t in enumerate(tools[:20]))
    messages = [
        {"role": "system", "content": (
            "你是 Agent 工具参数评审。给定用户任务与逐次工具调用的参数，"
            "判断每次调用的参数是否由任务逻辑合理导出（查询词贴切、无臆造约束）。只输出 JSON：\n"
            '{"verdicts": [1, 0]}（1=合理导出，0=不合理；长度与调用数一致）')},
        {"role": "user", "content": f"【任务】{question[:800]}\n\n【调用参数】\n{calls}"},
    ]
    data = await _judge_json(messages)
    verdicts = data.get("verdicts") or []
    if not isinstance(verdicts, list) or not verdicts:
        return None, {"error": "empty_verdicts"}
    vals = [1 if v in (1, True, "1") else 0 for v in verdicts[:len(tools)]]
    return round(sum(vals) / len(tools), 4), {"verdicts": vals}


async def _m_step_efficiency(question: str, tools: List[dict]) -> tuple:
    """执行层：步骤效率 = min(LLM 冗余判定, 确定性重复调用惩罚)。"""
    if not tools:
        return 1.0, {"basis": "no_tools"}
    seen, unique = set(), 0
    for t in tools:
        key = (t["name"], _norm_args(t.get("args")))
        if key not in seen:
            seen.add(key)
            unique += 1
    deterministic = round(unique / len(tools), 4)
    detail = {"duplicate_penalty": deterministic, "unique": unique, "total": len(tools)}
    try:
        messages = [
            {"role": "system", "content": (
                "你是 Agent 执行效率评审。给定任务与执行步骤，判断轨迹是否简洁高效"
                "（无冗余往返、无无关步骤）。只输出 JSON：\n"
                '{"score": 0.0到1.0的小数, "reason": "一句话理由"}')},
            {"role": "user", "content": (
                f"【任务】{question[:800]}\n\n【执行步骤】\n{_steps_summary(tools)}")},
        ]
        data = await _judge_json(messages)
        llm_score = _score01(data.get("score"))
        if llm_score is not None:
            detail["llm_efficiency"] = llm_score
            detail["reason"] = str(data.get("reason") or "")[:300]
            return min(deterministic, llm_score), detail
    except Exception as e:
        detail["llm_degraded"] = str(e)[:120]
    return deterministic, detail


async def _m_trajectory_judge(question: str, answer: str, tools: List[dict]) -> tuple:
    """AgentEvals 式整体轨迹 LLM 评分（无参考）。"""
    messages = [
        {"role": "system", "content": (
            "你是 Agent 轨迹整体评审。综合任务、执行步骤与最终回答，"
            "对整条轨迹的质量打分（推理连贯、工具得当、回答可靠）。只输出 JSON：\n"
            '{"score": 0.0到1.0的小数, "reason": "一句话理由"}')},
        {"role": "user", "content": (
            f"【任务】{question[:800]}\n\n【执行步骤】\n{_steps_summary(tools)}\n\n"
            f"【最终回答】{(answer or '（空）')[:1500]}")},
    ]
    data = await _judge_json(messages)
    return _score01(data.get("score")), {"reason": str(data.get("reason") or "")[:300]}


async def _m_plan(question: str, tools: List[dict], answer: str,
                  has_plan: bool, plan_text: str) -> tuple:
    """推理层：PlanQuality/PlanAdherence。无 plan span → None（不再默认满分；
    适用性/NA 裁决由 agent_eval_metrics.process_rows_from_scores 按用例规格统一处理）。"""
    if not has_plan:
        return None, None, {"basis": "no_plan_na"}
    detail = {}
    pq = pa = None
    try:
        messages = [
            {"role": "system", "content": (
                "你是 Agent 规划质量评审。给定任务与 Agent 制定的计划，"
                "判断计划是否完整、可行、覆盖任务要点。只输出 JSON：\n"
                '{"score": 0.0到1.0的小数, "reason": "一句话理由"}')},
            {"role": "user", "content": (
                f"【任务】{question[:800]}\n\n【计划】{plan_text[:1500]}")},
        ]
        data = await _judge_json(messages)
        pq = _score01(data.get("score"))
        detail["plan_quality_reason"] = str(data.get("reason") or "")[:300]
    except Exception as e:
        detail["plan_quality_degraded"] = str(e)[:120]
    try:
        messages = [
            {"role": "system", "content": (
                "你是 Agent 计划执行评审。给定计划与实际执行步骤/最终回答，"
                "判断执行是否忠实遵循计划。只输出 JSON：\n"
                '{"score": 0.0到1.0的小数, "reason": "一句话理由"}')},
            {"role": "user", "content": (
                f"【计划】{plan_text[:1200]}\n\n【执行步骤】\n{_steps_summary(tools)}\n\n"
                f"【最终回答】{(answer or '（空）')[:800]}")},
        ]
        data = await _judge_json(messages)
        pa = _score01(data.get("score"))
        detail["plan_adherence_reason"] = str(data.get("reason") or "")[:300]
    except Exception as e:
        detail["plan_adherence_degraded"] = str(e)[:120]
    return pq, pa, detail


async def score_trace(question: str, answer: str, tools: List[dict],
                      has_plan: bool = False, plan_text: str = "",
                      expected_tools=None, args_match: bool = False,
                      match_mode: str = "superset") -> dict:
    """对一条轨迹跑六指标（并发，单点降级 None）+ 可选轨迹匹配。

    返回 {task_completion, tool_correctness, argument_correctness, step_efficiency,
    plan_quality, plan_adherence, trajectory_judge, trajectory_match, metric_details}。
    trajectory_match 仅在有期望工具序列时计算（0/1），否则 None。
    """
    results = await asyncio.gather(
        _m_task_completion(question, answer, tools),
        _m_tool_correctness(question, tools, expected_tools, args_match),
        _m_argument_correctness(question, tools),
        _m_step_efficiency(question, tools),
        _m_trajectory_judge(question, answer, tools),
        _m_plan(question, tools, answer, has_plan, plan_text),
        return_exceptions=True,
    )
    names = ("task_completion", "tool_correctness", "argument_correctness",
             "step_efficiency", "trajectory_judge")
    scores, details = {}, {}
    for name, res in zip(names, results[:5]):
        if isinstance(res, Exception):
            scores[name], details[name] = None, {"error": str(res)[:200]}
        else:
            scores[name], details[name] = res
    plan_res = results[5]
    if isinstance(plan_res, Exception):
        scores["plan_quality"] = scores["plan_adherence"] = None
        details["plan"] = {"error": str(plan_res)[:200]}
    else:
        scores["plan_quality"], scores["plan_adherence"], details["plan"] = plan_res
    match = None
    if expected_tools:
        match = 1 if trajectory_match(tools, expected_tools, match_mode, args_match) else 0
    return {**scores, "trajectory_match": match, "metric_details": details}


# ---------------------------------------------------------------------------
# 离线：kind=agent 评测集真实运行 Agent → 轨迹评分
# ---------------------------------------------------------------------------
def _default_budget(case_count: int) -> dict:
    """任务预算兜底（API 向导应显式确认预算；此处仅防失控）。"""
    return {"max_agent_calls": max(2, case_count * 2),
            "max_judge_calls": max(16, case_count * 16),
            "max_minutes": 120}


def start_agent_run(dataset_id: str, user: dict, match_mode: str = "superset",
                    args_match: bool = False, dataset_version_id: str = "",
                    profile_version_id: str = "", budget: Optional[dict] = None,
                    base_run_id: str = "", mode: str = "react",
                    case_ids: Optional[List[str]] = None) -> str:
    """发起 Agent 离线评测（v2：冻结快照/预算/取消/恢复；立即返回 run_id）。

    dataset_version_id 指定时使用发布版本的不可变用例快照；缺省读当前草稿用例
    （历史轨迹集兼容运行，预检查只告警不阻断）。case_ids 用于显式重试未完成例。
    """
    from app.services import agent_eval_metrics as aem
    from app.services import agent_eval_store as store
    from app.services import prompt_store
    from app.services.evaluation import ConcurrentRunError
    dataset = db.query_one("SELECT * FROM eval_datasets WHERE id = ?", (dataset_id,))
    if not dataset:
        raise ValueError("评测集不存在")
    if (dataset.get("kind") or "rag") != "agent":
        raise ValueError("该评测集不是 Agent 类型（kind=agent）")
    if match_mode not in MATCH_MODES:
        raise ValueError(f"无效匹配模式（{'/'.join(MATCH_MODES)}）")
    if mode not in ("react", "plan_execute"):
        raise ValueError("无效运行模式（react/plan_execute）")
    if dataset_version_id:
        version = store.get_dataset_version(dataset_version_id)
        if not version or version.get("dataset_id") != dataset_id:
            raise ValueError("数据集发布版本不存在或不属于该评测集")
        cases = [dict(c) for c in (version.get("cases") or [])]
    else:
        cases = [dict(c) for c in db.query(
            "SELECT * FROM eval_cases WHERE dataset_id = ? ORDER BY created_at, rowid",
            (dataset_id,))]
    if case_ids is not None:
        wanted = set(case_ids)
        cases = [c for c in cases if c.get("id") in wanted]
    if not cases:
        raise ValueError("评测集内没有用例，无法发起评测")
    if db.query_one(
            "SELECT id FROM agent_eval_runs WHERE dataset_id = ?"
            " AND status IN ('queued','running')", (dataset_id,)):
        raise ConcurrentRunError("该评测集已有正在执行的 Agent 评测，请等待完成")
    if profile_version_id:
        pv = store.get_profile_version(profile_version_id)
        if not pv:
            raise ValueError("评估器组合发布版本不存在")
        profile_config = pv.get("config") or {}
    else:
        profile_config = dict(aem.DEFAULT_PROFILE)
    budget_cfg = {**_default_budget(len(cases)), **(budget or {})}
    # 预检查：草稿兼容运行只记录告警（发布版本已在发布时校验）
    warnings: List[str] = []
    if not dataset_version_id:
        for c in cases:
            warnings.extend(store.publish_readiness(c))
    prompt_body = prompt_store.get_active_body()
    snapshot = {
        "schema_version": 2, "dataset_id": dataset_id,
        "dataset_version_id": dataset_version_id,
        "profile_version_id": profile_version_id,
        "profile_config": profile_config,
        "match_mode": match_mode, "args_match": args_match, "mode": mode,
        "case_count": len(cases), "case_ids": [c["id"] for c in cases],
        "cases_hash": hashlib.sha256(json.dumps(
            cases, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest(),
        "prompt_hash": hashlib.sha256(prompt_body.encode()).hexdigest(),
        "prompt_body": prompt_body,
        "judge_role": "assistant",
        "kb_scope": sorted({k for c in cases
                            for k in (_loads(c.get("agent_spec"), {}).get("kb_ids") or [])}),
        "budget": budget_cfg,
        "preflight_warnings": warnings[:50],
        "base_run_id": base_run_id,
        "created_at": _now(),
    }
    run_id = _new_id()
    user_id = (user or {}).get("id") or (user or {}).get("username") or ""
    db.execute(
        "INSERT INTO agent_eval_runs (id, dataset_id, status, summary, created_by, started_at,"
        " schema_version, snapshot, dataset_version_id, profile_version_id, budget, base_run_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, dataset_id, "running", "{}", user_id, _now(), 2,
         _json_slim(snapshot, 60000), dataset_version_id, profile_version_id,
         json.dumps(budget_cfg, ensure_ascii=False), base_run_id))
    from app.core.llm import FINAL_ANSWER_RULES
    cfg = {"match_mode": match_mode, "args_match": args_match, "mode": mode,
           "profile_config": profile_config,
           "system_prompt": [{"role": "system",
                              "content": prompt_body + FINAL_ANSWER_RULES}],
           "budget": _Budget(budget_cfg)}
    task = asyncio.create_task(_run_all(run_id, cases, user_id, cfg))
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    _RUN_TASKS[run_id] = task
    logger.info("[Agent评测] 发起离线 run=%s dataset=%s cases=%d mode=%s version=%s",
                run_id, dataset_id, len(cases), match_mode, dataset_version_id or "(草稿)")
    return run_id


def _insert_result(run_id: str, case: dict, r: dict) -> None:
    """落库 v2 结果 + 动态指标 + 结构化证据（JSON 绝不硬截断）。"""
    from app.services import agent_eval_store as store
    result_id = _new_id()
    db.execute(
        "INSERT INTO agent_eval_results (id, run_id, case_id, question, trace_id, answer,"
        " tools_called, expected_tools, match_mode, trajectory_match, task_completion,"
        " tool_correctness, argument_correctness, step_efficiency, plan_quality,"
        " plan_adherence, trajectory_judge, metric_details, latency_ms, status, error,"
        " schema_version, exec_status, spec_json, trajectory_match_v2)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (result_id, run_id, case["id"], r.get("question") or "", r.get("trace_id") or "",
         (r.get("answer") or "")[:4000],
         _json_slim(r.get("tools_called") or [], 8000),
         json.dumps(r.get("expected_tools") or [], ensure_ascii=False),
         r.get("match_mode") or "superset", int(r.get("trajectory_match") or 0),
         r.get("task_completion"), r.get("tool_correctness"),
         r.get("argument_correctness"), r.get("step_efficiency"),
         r.get("plan_quality"), r.get("plan_adherence"), r.get("trajectory_judge"),
         _json_slim(r.get("metric_details") or {}, 8000),
         int(r.get("latency_ms") or 0), r.get("status") or "ok",
         (r.get("error") or "")[:500],
         int(r.get("schema_version") or 1), r.get("exec_status") or "",
         _json_slim(r.get("spec") or {}, 8000), r.get("trajectory_match_v2")))
    if r.get("metric_rows"):
        store.save_metric_results("agent_result", result_id, r["metric_rows"])
    if r.get("evidence_payload"):
        store.save_evidence("agent_result", result_id, "run_evidence", r["evidence_payload"])
    r["result_id"] = result_id


async def _run_case_v2(case: dict, user_id: str, cfg: dict) -> dict:
    """单用例 v2：eval_policy 隔离真实运行 → 六指标 + 核心组合动态指标 + 门禁。

    一次真实运行的答案/证据供多评估器复用；异常/超时降级 error（缺测不算通过）。
    """
    from app.core import observability as obs
    from app.services import agent_eval_metrics as aem
    from app.services import agent_eval_store as store
    from app.services import chat_agent

    budget = cfg["budget"]
    spec = _loads(case.get("agent_spec"), {})
    question = case["question"]
    expected = _loads(case.get("expected_tools"), [])
    match_mode = cfg["match_mode"]
    base = {"case_id": case["id"], "question": question, "expected_tools": expected,
            "match_mode": match_mode, "trace_id": "", "answer": "", "tools_called": [],
            "latency_ms": 0, "schema_version": 2, "spec": spec}
    started = time.monotonic()
    try:
        budget.charge_agent()
    except BudgetExceeded as e:
        return {**base, "status": "skipped", "exec_status": "budget_exceeded",
                "error": str(e)[:500], **_NULL_SCORES,
                "trajectory_match": None, "trajectory_match_v2": None,
                "metric_rows": [], "gate": None, "metric_details": {}}
    trace_id = ""
    try:
        trace_id = obs.start_trace("agent_eval", user_id, question)
        base["trace_id"] = trace_id
        result: dict = {}
        eval_policy = {"kb_ids": spec.get("kb_ids") or None}

        async def _consume():
            async for _ev in chat_agent.run_chat_agent(
                    mode=cfg["mode"], query=question, user_id=user_id, rule_id="",
                    session_id="", use_knowledge=True, use_search=False,
                    skip_search_prompt=True, history_ctx=spec.get("history") or [],
                    system_prompt=cfg["system_prompt"], result=result,
                    eval_policy=eval_policy):
                pass

        timeout = max(10, int(getattr(settings, "AGENT_EVAL_CASE_TIMEOUT", 180)))
        await asyncio.wait_for(_consume(), timeout=timeout)
        status = result.get("status") or "ok"
        obs.end_trace(status="ok" if status != "error" else "error",
                      error=result.get("error") or "")
        answer = result.get("answer") or ""
        evidence = result.get("eval_evidence") or {}
        traj = trace_trajectory(trace_id)
        scores = await score_trace(
            question, answer, traj["tools"], traj["has_plan"], traj["plan_text"],
            expected, cfg["args_match"], match_mode)
        run_result = {
            "answer": answer, "status": status, "hitl": result.get("hitl"),
            "sources": result.get("sources") or evidence.get("sources") or [],
            "search_results": result.get("search_results") or [],
            "eval_evidence": evidence,
            "policy_violations": result.get("policy_violations") or [],
        }
        reference = case.get("reference_answer") or case.get("expected_outcome") or ""
        metric_rows = await aem.evaluate_case_v2(
            spec, question, reference, run_result, traj, scores,
            cfg["profile_config"], _judge_json)
        match_row = next((m for m in metric_rows if m["metric"] == "trajectory_match"), None)
        mv2 = (None if not match_row or match_row.get("score") is None
               else int(match_row["score"]))
        gate = store.gate_summary(metric_rows)
        payload = {"answer": answer, "status": status,
                   "answer_context": evidence.get("answer_context") or "",
                   "retrieved": evidence.get("retrieved") or [],
                   "sources": run_result["sources"], "tools": traj["tools"],
                   "has_plan": traj["has_plan"], "hitl": result.get("hitl"),
                   "policy_violations": run_result["policy_violations"]}
        return {**base, "answer": answer, "tools_called": traj["tools"],
                "latency_ms": int((time.monotonic() - started) * 1000),
                "status": "error" if status == "error" else "ok",
                "exec_status": "error" if status == "error" else "ok",
                "error": (result.get("error") or "")[:500],
                **scores, "trajectory_match_v2": mv2,
                "metric_rows": metric_rows, "gate": gate, "evidence_payload": payload}
    except Exception as e:
        if trace_id:
            try:
                obs.end_trace(status="error", error=str(e))
            except Exception:
                pass
        logger.warning("[Agent评测] 用例执行失败 case=%s: %s", case.get("id"), e)
        return {**base, "latency_ms": int((time.monotonic() - started) * 1000),
                "status": "error", "exec_status": "error", "error": str(e)[:500],
                **_NULL_SCORES, "trajectory_match": None, "trajectory_match_v2": None,
                "metric_rows": [], "gate": None,
                "metric_details": {"error": str(e)[:200]}}


def _compute_summary(results: List[dict], planned: Optional[int] = None) -> dict:
    """汇总：legacy 均分口径保留 + 计划/未完成/门禁/指标状态分布（缺测不算通过）。"""
    ok = [r for r in results if r.get("status") == "ok"]
    err = [r for r in results if r.get("status") == "error"]
    skipped = [r for r in results if r.get("status") == "skipped"]
    n = len(ok)

    def _avg(key):
        vals = [r[key] for r in ok if r.get(key) is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    def _match_val(r):
        v = r.get("trajectory_match_v2")
        return v if v is not None else r.get("trajectory_match")

    matched = [r for r in ok if _match_val(r) is not None]
    total_planned = planned if planned is not None else len(results)
    unfinished = max(0, total_planned - n - len(err))
    verdicts = [(r.get("gate") or {}).get("verdict") for r in results
                if (r.get("gate") or {}).get("verdict")]
    if "FAIL" in verdicts:
        verdict = "FAIL"
    elif unfinished or not verdicts or "INCONCLUSIVE" in verdicts:
        verdict = "INCONCLUSIVE"
    else:
        verdict = "PASS"
    states: dict = {}
    for r in results:
        for m in r.get("metric_rows") or []:
            states[m["state"]] = states.get(m["state"], 0) + 1
    return {
        "total": len(results),
        "planned": total_planned,
        "ok": n,
        "error": len(err),
        "skipped": len(skipped),
        "unfinished": unfinished,
        "avg_task_completion": _avg("task_completion"),
        "avg_tool_correctness": _avg("tool_correctness"),
        "avg_argument_correctness": _avg("argument_correctness"),
        "avg_step_efficiency": _avg("step_efficiency"),
        "avg_plan_quality": _avg("plan_quality"),
        "avg_plan_adherence": _avg("plan_adherence"),
        "avg_trajectory_judge": _avg("trajectory_judge"),
        "match_pass_rate": (round(sum(_match_val(r) for r in matched) / len(matched), 4)
                            if matched else None),
        "gate": {"verdict": verdict, "pass": verdicts.count("PASS"),
                 "fail": verdicts.count("FAIL"),
                 "inconclusive": verdicts.count("INCONCLUSIVE"),
                 "unfinished": unfinished},
        "metric_states": states,
    }


def _finalize_run(run_id: str, status: str, results: List[dict], planned: int,
                  budget: Optional[_Budget], note: str = "") -> None:
    summary = _compute_summary(results, planned)
    if note:
        summary["note"] = note
    if budget is not None:
        summary["budget_used"] = budget.used()
    db.execute(
        "UPDATE agent_eval_runs SET status = ?, finished_at = ?, summary = ? WHERE id = ?",
        (status, _now(), json.dumps(summary, ensure_ascii=False), run_id))


async def _run_all(run_id: str, cases: List[dict], user_id: str, cfg: dict) -> None:
    """串行逐用例（并发 1 防 LLM 风暴）；取消/预算停止派发，未完成例不算通过。"""
    budget = cfg["budget"]
    token = _BUDGET_CTX.set(budget)
    results: List[dict] = []
    status, note = "completed", ""
    try:
        for case in cases:
            flag = db.query_one(
                "SELECT cancel_requested FROM agent_eval_runs WHERE id = ?", (run_id,))
            if flag and flag["cancel_requested"]:
                status, note = "canceled", "用户取消：停止派发新用例（已发出调用不可撤销）"
                break
            if budget.exhausted:
                note = "预算耗尽：停止新调用，保留已完成结果，未完成用例不计通过"
                break
            db.execute("UPDATE agent_eval_runs SET heartbeat_at = ? WHERE id = ?",
                       (_now(), run_id))
            r = await _run_case_v2(case, user_id, cfg)
            _insert_result(run_id, case, r)
            results.append(r)
        done = {r.get("case_id") for r in results}
        for case in cases:
            if case["id"] in done:
                continue
            reason = "canceled" if status == "canceled" else "budget_exceeded"
            r = {"case_id": case["id"], "question": case.get("question") or "",
                 "expected_tools": _loads(case.get("expected_tools"), []),
                 "match_mode": cfg["match_mode"], "trace_id": "", "answer": "",
                 "tools_called": [], "latency_ms": 0, "status": "skipped",
                 "exec_status": reason, "error": "", **_NULL_SCORES,
                 "trajectory_match": None, "trajectory_match_v2": None,
                 "metric_rows": [], "gate": None, "metric_details": {}}
            _insert_result(run_id, case, r)
            results.append(r)
        _finalize_run(run_id, status, results, len(cases), budget, note)
        logger.info("[Agent评测] run 结束 %s status=%s | %s", run_id, status,
                    _compute_summary(results, len(cases)))
        if status == "completed":
            try:
                from app.services import badcase
                badcase.collect_round()
                badcase.repro_check(run_id)
            except Exception as e:
                logger.warning("[Agent评测] BadCase 增量收集/修复验证失败（不阻断）: %s", e)
    except asyncio.CancelledError:
        _finalize_run(run_id, "canceled", results, len(cases), budget, "任务被取消")
        raise
    except Exception as e:
        logger.error("[Agent评测] run 整体失败 %s: %s", run_id, e)
        _finalize_run(run_id, "failed", results, len(cases), budget, str(e)[:500])
    finally:
        _BUDGET_CTX.reset(token)
        _RUN_TASKS.pop(run_id, None)


def cancel_run(run_id: str) -> dict:
    """请求取消：停止派发并取消可取消任务；已发出的供应商调用不可撤销。"""
    run = db.query_one("SELECT * FROM agent_eval_runs WHERE id = ?", (run_id,))
    if not run:
        raise ValueError("运行不存在")
    if run["status"] in RUN_TERMINAL_STATES:
        return {"id": run_id, "status": run["status"], "already_terminal": True}
    db.execute("UPDATE agent_eval_runs SET cancel_requested = 1 WHERE id = ?", (run_id,))
    task = _RUN_TASKS.get(run_id)
    if task and not task.done():
        task.cancel()
    return {"id": run_id, "status": "cancel_requested"}


def recover_interrupted_runs() -> int:
    """启动时把残留 queued/running 标记 interrupted（不自动重跑付费调用）。"""
    rows = db.query("SELECT id FROM agent_eval_runs WHERE status IN ('queued','running')")
    for r in rows:
        db.execute("UPDATE agent_eval_runs SET status = 'interrupted', finished_at = ?"
                   " WHERE id = ?", (_now(), r["id"]))
    if rows:
        logger.info("[Agent评测] 启动恢复：%d 个残留运行标记 interrupted", len(rows))
    return len(rows)


def retry_run(run_id: str, user: dict) -> str:
    """显式重试：仅处理未完成用例，新运行关联 base_run_id，不覆盖原结果。"""
    base = db.query_one("SELECT * FROM agent_eval_runs WHERE id = ?", (run_id,))
    if not base:
        raise ValueError("运行不存在")
    snap = _loads(base.get("snapshot"), {})
    done_ok = {r["case_id"] for r in db.query(
        "SELECT case_id FROM agent_eval_results WHERE run_id = ? AND status = 'ok'",
        (run_id,))}
    case_ids = [cid for cid in snap.get("case_ids") or [] if cid not in done_ok]
    if not case_ids:
        raise ValueError("该运行没有未完成用例，无需重试")
    return start_agent_run(
        base["dataset_id"], user,
        match_mode=snap.get("match_mode") or "superset",
        args_match=bool(snap.get("args_match")),
        dataset_version_id=base.get("dataset_version_id") or "",
        profile_version_id=base.get("profile_version_id") or "",
        budget=_loads(base.get("budget"), {}) or None,
        base_run_id=run_id, mode=snap.get("mode") or "react", case_ids=case_ids)


def list_runs(dataset_id: str = "") -> List[dict]:
    where, params = "1=1", []
    if dataset_id:
        where += " AND dataset_id = ?"
        params.append(dataset_id)
    rows = db.query(
        f"SELECT * FROM agent_eval_runs WHERE {where} ORDER BY started_at DESC LIMIT 100",
        tuple(params))
    ds_names = {r["id"]: r["name"] for r in db.query("SELECT id, name FROM eval_datasets")}
    runs = []
    for r in rows:
        completed = db.query_one(
            "SELECT COUNT(*) AS c FROM agent_eval_results WHERE run_id = ?", (r["id"],))["c"]
        runs.append({**r, "summary": _loads(r.get("summary"), {}),
                     "dataset_name": ds_names.get(r["dataset_id"], "(评测集已删除)"),
                     "completed": completed})
    return runs


def get_run(run_id: str) -> Optional[dict]:
    from app.services import agent_eval_store as store
    run = db.query_one("SELECT * FROM agent_eval_runs WHERE id = ?", (run_id,))
    if not run:
        return None
    results = db.query(
        "SELECT * FROM agent_eval_results WHERE run_id = ? ORDER BY rowid", (run_id,))
    items = []
    for r in results:
        d = dict(r)
        d["tools_called"] = _loads(d.get("tools_called"), [])
        d["expected_tools"] = _loads(d.get("expected_tools"), [])
        d["metric_details"] = _loads(d.get("metric_details"), {})
        d["spec"] = _loads(d.get("spec_json"), {})
        # v2 动态报告：自动分 + 人工校准并列、结构化证据、复核事件、逐例门禁
        metrics = store.get_metrics("agent_result", d["id"])
        d["metrics"] = metrics
        d["calibrated"] = store.calibrated_metrics("agent_result", d["id"])
        d["evidence"] = store.get_evidence("agent_result", d["id"])
        d["reviews"] = store.get_reviews("agent_result", d["id"])
        d["gate"] = store.gate_summary(metrics) if metrics else None
        items.append(d)
    ds = db.query_one("SELECT name FROM eval_datasets WHERE id = ?", (run["dataset_id"],))
    # 嵌套结构（与 RAG get_run 一致）：前端 AgentEvalPanel 消费 run/results/dataset_name
    return {
        "run": {**run, "summary": _loads(run.get("summary"), {}),
                "snapshot": _loads(run.get("snapshot"), {}),
                "budget": _loads(run.get("budget"), {})},
        "results": items,
        "dataset_name": ds["name"] if ds else "(评测集已删除)",
    }


# ---------------------------------------------------------------------------
# 在线：chat trace 采样评测（无参考指标集）+ 聚合回流
# ---------------------------------------------------------------------------
def agent_online_enabled() -> bool:
    from app.services.config_manager import runtime_config
    value = runtime_config.get("agent_online_eval_enabled")
    default = bool(getattr(settings, "AGENT_ONLINE_EVAL_ENABLED", True))
    return default if value is None else bool(value)


def _pick_traces(batch: int = 50, since: str = "") -> List[dict]:
    """终态 trace 按 ended_at + id 扫描，work 表去重（不漏晚结束/同时间 trace）。

    since 非空时只取启用时间之后结束的 trace（新配置不回扫全部历史产生费用）。
    """
    where = ("t.agent = 'chat' AND t.status != 'running' AND t.ended_at != ''"
             " AND w.trace_id IS NULL")
    params: list = []
    if since:
        where += " AND t.ended_at >= ?"
        params.append(since)
    return db.query(
        f"SELECT t.* FROM agent_traces t LEFT JOIN agent_eval_online_work w"
        f" ON w.trace_id = t.id WHERE {where}"
        f" ORDER BY t.ended_at ASC, t.id ASC LIMIT ?", (*params, batch))


def _mark_work(trace_id: str, state: str, eval_id: str = "") -> None:
    """持久处理记录：sampled/skipped/scored/error 按 trace 去重。"""
    db.execute(
        "INSERT INTO agent_eval_online_work (trace_id, state, eval_id, processed_at)"
        " VALUES (?,?,?,?) ON CONFLICT(trace_id) DO UPDATE SET"
        " state = excluded.state, eval_id = excluded.eval_id,"
        " processed_at = excluded.processed_at",
        (trace_id, state, eval_id, _now()))


def agent_online_config() -> dict:
    """在线采样实际配置（runtime_config 优先，展示与执行同一口径）。"""
    from app.services.config_manager import runtime_config
    return {
        "enabled": agent_online_enabled(),
        "sample_rate": float(runtime_config.get(
            "agent_online_sample_rate", getattr(settings, "AGENT_ONLINE_SAMPLE_RATE", 0.1))),
        "max_per_round": int(runtime_config.get(
            "agent_online_max_per_round", getattr(settings, "AGENT_ONLINE_MAX_PER_ROUND", 5))),
        "interval_seconds": int(getattr(settings, "AGENT_ONLINE_INTERVAL_SECONDS", 300)),
        "since": str(runtime_config.get("agent_online_eval_since") or ""),
    }


async def _eval_trace_row(trace: dict, expected_tools=None, match_mode: str = "superset",
                          args_match: bool = False) -> dict:
    """对单条 trace 评分并写 agent_online_evals；返回落库行。"""
    traj = trace_trajectory(trace["id"])
    question = trace.get("input") or ""
    answer = traj["answer"]
    row_id = _new_id()
    try:
        scores = await score_trace(
            question, answer, traj["tools"], traj["has_plan"], traj["plan_text"],
            expected_tools, args_match, match_mode)
        status, error = "ok", ""
    except Exception as e:
        logger.warning("[Agent在线] 轨迹评分失败 trace=%s: %s", trace["id"], e)
        scores, status, error = {}, "error", str(e)[:500]
    tools_json = _json_slim(traj["tools"], 8000)
    db.execute(
        "INSERT INTO agent_online_evals (id, created_at, trace_id, agent, user_id, input,"
        " answer, tools_called, task_completion, tool_correctness, argument_correctness,"
        " step_efficiency, plan_quality, plan_adherence, trajectory_judge, metric_details,"
        " status, error, schema_version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (row_id, _now(), trace["id"], trace.get("agent") or "", trace.get("user_id") or "",
         question[:2000], answer[:4000], tools_json,
         scores.get("task_completion"), scores.get("tool_correctness"),
         scores.get("argument_correctness"), scores.get("step_efficiency"),
         scores.get("plan_quality"), scores.get("plan_adherence"),
         scores.get("trajectory_judge"),
         _json_slim(scores.get("metric_details") or {}, 8000),
         status, error, 2))
    # 同一指标注册表与证据契约（在线无人工标准：过程项按适用性 NA，不声称正确性评估）
    try:
        from app.services import agent_eval_metrics as aem
        from app.services import agent_eval_store as store
        store.save_metric_results("agent_online", row_id,
                                  aem.process_rows_from_scores(scores, {}, traj))
        store.save_evidence("agent_online", row_id, "trace_evidence",
                            {"answer": answer, "tools": traj["tools"],
                             "has_plan": traj["has_plan"], "plan_text": traj["plan_text"]})
    except Exception as e:
        logger.warning("[Agent在线] 动态指标/证据落库失败（不阻断）: %s", e)
    return {"id": row_id, "trace_id": trace["id"], "status": status, **scores}


async def run_round() -> dict:
    """一轮在线 trace 采样评测（周期任务与测试共用入口；work 表去重防重复计费）。"""
    from app.services.config_manager import runtime_config
    if not agent_online_enabled():
        return {"enabled": False, "evaluated": 0}
    since = str(runtime_config.get("agent_online_eval_since") or "")
    candidates = await asyncio.to_thread(_pick_traces, 50, since)
    if not candidates:
        return {"enabled": True, "evaluated": 0, "candidates": 0}
    rate = max(0.0, min(1.0, float(runtime_config.get(
        "agent_online_sample_rate", getattr(settings, "AGENT_ONLINE_SAMPLE_RATE", 0.1)))))
    cap = max(1, int(runtime_config.get(
        "agent_online_max_per_round", getattr(settings, "AGENT_ONLINE_MAX_PER_ROUND", 5))))
    evaluated = skipped = sampled = 0
    for trace in candidates:
        if sampled >= cap:
            break  # 剩余候选不写 work，留待下轮（避免漏评）
        if random.random() >= rate:
            _mark_work(trace["id"], "skipped")
            skipped += 1
            continue
        sampled += 1
        # 裁判 LLM 出网归属被评测 trace 的发起用户（周期任务无请求上下文）
        uid = str(trace.get("user_id") or "")
        ctx_token = call_context.activate(
            actor_user_id=uid, origin="background",
            job_id=str(trace.get("id") or "")) if uid else None
        state, eval_id = "error", ""
        try:
            row = await _eval_trace_row(trace)
            eval_id = row.get("id") or ""
            if row.get("status") == "ok":
                evaluated += 1
                state = "scored"
        except Exception as e:
            logger.warning("[Agent在线] 单条评测异常（跳过）: %s", e)
        finally:
            if ctx_token is not None:
                call_context.deactivate(ctx_token)
        _mark_work(trace["id"], state, eval_id)
    logger.info("[Agent在线] 本轮候选 %d 条，采样 %d 评测 %d 跳过 %d",
                len(candidates), sampled, evaluated, skipped)
    return {"enabled": True, "candidates": len(candidates), "evaluated": evaluated,
            "sampled": sampled, "skipped": skipped}


async def evaluate_trace(trace_id: str, expected_tools=None, match_mode: str = "superset",
                         args_match: bool = False) -> dict:
    """手动单 trace 评测（可附期望工具序列）；trace 不存在抛 ValueError。"""
    trace = db.query_one("SELECT * FROM agent_traces WHERE id = ?", (trace_id,))
    if not trace:
        raise ValueError("trace 不存在")
    if match_mode not in MATCH_MODES:
        raise ValueError(f"无效匹配模式（{'/'.join(MATCH_MODES)}）")
    row = await _eval_trace_row(trace, expected_tools, match_mode, args_match)
    # 手动复评同样写处理记录，避免周期采样对同一 trace 重复计费
    _mark_work(trace_id, "scored" if row.get("status") == "ok" else "error",
               row.get("id") or "")
    return row


def _window_since(days: int) -> str:
    """汇总与明细统一时间窗：近 N 天（含今天，从 N-1 天前零点起）。"""
    return (datetime.now() - timedelta(days=max(1, days) - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0).isoformat()


def aggregate(days: int = 7) -> dict:
    """近 N 天在线 Agent 评测聚合（质量指标回流 + 告警规则消费）。"""
    since = _window_since(days)
    row = db.query_one(
        "SELECT COUNT(*) AS n, AVG(task_completion) AS tc, AVG(tool_correctness) AS tcor,"
        " AVG(step_efficiency) AS se, AVG(trajectory_judge) AS tj,"
        " COALESCE(SUM(task_completion < 0.6), 0) AS low"
        " FROM agent_online_evals WHERE created_at >= ? AND status = 'ok'", (since,)) or {}
    n = int(row.get("n") or 0)

    def _avg(key):
        return round(float(row[key]), 4) if row.get(key) is not None else None

    return {"samples": n, "avg_task_completion": _avg("tc"),
            "avg_tool_correctness": _avg("tcor"), "avg_step_efficiency": _avg("se"),
            "avg_trajectory_judge": _avg("tj"), "low_count": int(row.get("low") or 0)}


def list_online(limit: int = 50, offset: int = 0, days: int = 7) -> dict:
    """在线 Agent 评测明细（与 aggregate 同一时间窗；返回前脱敏，原始落库不改写）。"""
    from app.core.log_setup import redact_log_text
    since = _window_since(days)
    total = int((db.query_one(
        "SELECT COUNT(*) AS n FROM agent_online_evals WHERE created_at >= ?",
        (since,)) or {}).get("n") or 0)
    rows = db.query(
        "SELECT * FROM agent_online_evals WHERE created_at >= ?"
        " ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (since, max(1, min(200, limit)), max(0, offset)))
    from app.services import agent_eval_store as store
    items = []
    for r in rows:
        # v2 动态口径：在线结果同样挂指标/证据/复核（owner_kind=agent_online）
        calibrated = store.calibrated_metrics("agent_online", r["id"])
        evidence = store.get_evidence("agent_online", r["id"])
        items.append({
            "id": r["id"],
            "created_at": (r.get("created_at") or "")[:16],
            "trace_id": r.get("trace_id") or "",
            "agent": r.get("agent") or "",
            "input": redact_log_text((r.get("input") or "").replace("\n", " ")[:120]),
            "answer": redact_log_text((r.get("answer") or "").replace("\n", " ")[:200]),
            "tools_called": _loads(r.get("tools_called"), []),
            "task_completion": r.get("task_completion"),
            "tool_correctness": r.get("tool_correctness"),
            "argument_correctness": r.get("argument_correctness"),
            "step_efficiency": r.get("step_efficiency"),
            "plan_quality": r.get("plan_quality"),
            "plan_adherence": r.get("plan_adherence"),
            "trajectory_judge": r.get("trajectory_judge"),
            "metric_details": _loads(r.get("metric_details"), {}),
            "status": r.get("status") or "ok",
            "metrics": calibrated,
            "gate": store.gate_summary(calibrated) if calibrated else None,
            "evidence": [{"id": e["id"], "kind": e["kind"], "truncated": e["truncated"],
                          "payload": e["payload"]} for e in evidence],
            "reviews": store.get_reviews("agent_online", r["id"]),
        })
    return {"items": items, "total": total, "days": max(1, days)}


# ---------------------------------------------------------------------------
# 周期任务（lifespan 启停；测试环境不启动，显式调用 run_round）
# ---------------------------------------------------------------------------
async def _periodic_loop():
    interval = max(60, int(getattr(settings, "AGENT_ONLINE_INTERVAL_SECONDS", 300)))
    while True:
        await asyncio.sleep(interval)
        try:
            await run_round()
        except Exception as e:
            logger.warning("[Agent在线] 周期轮异常（下轮重试）: %s", e)


def start_periodic() -> None:
    global _PERIODIC_TASK
    if not agent_online_enabled():
        return
    if _PERIODIC_TASK and not _PERIODIC_TASK.done():
        return
    try:
        _PERIODIC_TASK = asyncio.create_task(_periodic_loop())
        logger.info("[Agent在线] 周期评测任务已启动（间隔 %ds，采样率 %.2f）",
                    getattr(settings, "AGENT_ONLINE_INTERVAL_SECONDS", 300),
                    getattr(settings, "AGENT_ONLINE_SAMPLE_RATE", 0.1))
    except RuntimeError:
        logger.warning("[Agent在线] 无运行中的事件循环，周期任务未启动")


async def stop_periodic() -> None:
    global _PERIODIC_TASK
    if _PERIODIC_TASK and not _PERIODIC_TASK.done():
        _PERIODIC_TASK.cancel()
        try:
            await _PERIODIC_TASK
        except (asyncio.CancelledError, Exception):
            pass
    _PERIODIC_TASK = None