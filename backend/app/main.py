"""
见字如面 - FastAPI 主入口
"""
import asyncio
import logging
import os
import sys
import time
from pathlib import Path

# 确保项目根目录在路径中
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

# -------- JSON → SQLite 一次性迁移（在 lifespan 获得写者锁后执行） --------
from app.core.migrate_json_to_sqlite import run_migration
from app.core.agent_runtime import runtime, readiness
from app.core.trusted_proxy import TrustedProxyMiddleware

from app.api.deps import require_admin
from app.core.embeddings import embedding_error_message
from app.api import chat as chat_api
from app.api import config_api
from app.api import knowledge as knowledge_api
from app.api import kb_insights as kb_insights_api
from app.api import url_imports as url_imports_api
from app.api import auth_api
from app.api import bookmark_api
from app.api import wiki as wiki_api
from app.api import eval as eval_api
from app.api import observability as observability_api
from app.api import pipeline as pipeline_api
from app.api import gateway as gateway_api
from app.api import gateway_proxy as gateway_proxy_api
from app.api import me as me_api
from app.api import instructions as instructions_api
from app.api import sync as sync_api
from app.api import skills as skills_api
from app.api import personal_tools as personal_tools_api
from app.api import tool_governance as tool_governance_api
from app.api import capability as capability_api
from app.services import auth as auth_service
from app.config import settings
from app.core.log_setup import setup_logging, current_username
from app.core.vector_store import vector_store
from app.core import metrics_export
from app.services.config_manager import runtime_config

# -------- 日志配置 --------
# 控制台 + backend/log/YYYY-MM-DD.log 双输出，每条日志时间前带当前用户名
setup_logging(debug=settings.DEBUG)
logger = logging.getLogger("jianziruyang")


class RequestLogMiddleware(BaseHTTPMiddleware):
    """记录所有 HTTP 请求的中间件"""

    async def dispatch(self, request: Request, call_next):
        start = time.time()
        # 注意：不读取请求体。读取 body 会把上传的大文件整包载入内存，
        # 且登录/注册等请求体中含明文密码，绝不能写入日志。
        logger.info(
            ">>> %s %s | client=%s | content-length=%s",
            request.method,
            request.url.path,
            request.client.host if request.client else "unknown",
            request.headers.get("content-length", "0"),
        )

        try:
            response = await call_next(request)
        except Exception as exc:
            elapsed = time.time() - start
            logger.error("XXX %s %s FAILED after %.3fs: %s",
                         request.method, request.url.path, elapsed, exc)
            raise

        elapsed = time.time() - start
        logger.info(
            "<<< %s %s -> %s | %.3fs",
            request.method,
            request.url.path,
            response.status_code,
            elapsed,
        )
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期"""
    runtime.acquire()
    # 线程池双池隔离：交互请求走显式限界的默认池，后台上传/编译重活走独立重活池，
    # 避免普通用户上传解析（CPU/GIL 密集）占满默认线程池拖慢管理员等其他账号的响应
    from app.core.heavy_executor import get_interactive_executor, shutdown as _heavy_shutdown
    asyncio.get_running_loop().set_default_executor(get_interactive_executor())
    for directory in (settings.UPLOAD_DIR, settings.KNOWLEDGE_DIR, settings.WIKI_DIR,
                      str(Path(settings.VECTOR_STORE_PATH).parent)):
        Path(directory).mkdir(parents=True, exist_ok=True)
    run_migration()
    runtime.recover()
    from app.services import personal_tools
    personal_tools.recover()
    # 只加载本地索引，不调用 Embedding；本地持久化损坏阻断启动。
    index_loaded = vector_store.initialize()
    if settings.EMBEDDING_STARTUP_PROBE:
        # 直连上游探测（不经同进程网关自调用，避免 lifespan 未受理入站请求而误报超时）
        await asyncio.to_thread(vector_store.startup_probe)
    # 存量向量归入默认公共知识库（依赖向量库元数据，不依赖 Embedding 服务）
    from app.services import kb as kb_service
    kb_service.patch_legacy_metadata()
    # 上传流水线：恢复重启前未完成解析的文件（后台多线程继续解析）
    try:
        from app.services.upload_pipeline import upload_pipeline
        upload_pipeline.recover()
        from app.services.url_imports import url_imports
        url_imports.recover()
    except Exception as e:
        logger.warning("上传流水线恢复失败: %s", e)
    # llm-wiki：初始化标准化知识库目录结构，并恢复重启前未完成的编译队列
    try:
        from app.services import wiki_store
        from app.services.wiki import wiki_service
        wiki_store.ensure_layout()
        wiki_store.backfill_raw()  # 存量原始素材按类别归档到 wiki/raw/（幂等）
        recovered = wiki_service.recover_queue()
        if recovered:
            logger.info("llm-wiki 编译队列恢复：%d 条待处理任务", recovered)
        # 对话/检索历史沉淀（路径A）：启动周期任务，从高频提问归纳私人综合词条
        from app.services import wiki_conversation
        wiki_conversation.start_periodic()
    except Exception as e:
        logger.warning("llm-wiki 初始化/队列恢复失败: %s", e)
    # Agent 可观测性：清理过期 trace/span（保留 30 天，防止完整 prompt 撑大数据库）
    try:
        from app.core import observability as obs
        obs.purge_old()
    except Exception as e:
        logger.warning("Agent 可观测性过期数据清理失败: %s", e)
    # 工具注册表：导入即注册全部工具（附件/知识/检索/CLI 封装），供 Tool Routing 统一治理
    try:
        from app.services.tools import bootstrap_registry
        tool_names = bootstrap_registry()
        logger.info("工具注册表初始化完成：%d 个工具 [%s]", len(tool_names), ", ".join(tool_names))
    except Exception as e:
        logger.warning("工具注册表初始化失败: %s", e)
    # 模型网关：清理过期请求日志（按配置的保留天数）
    try:
        from app.services.gateway import logs as gw_logs
        from app.services.gateway import settings as gw_settings
        gw_logs.purge_old(int(gw_settings.get_settings().get("log_retention_days") or 30))
    except Exception as e:
        logger.warning("模型网关过期日志清理失败: %s", e)
    # 资源变更同步：清理超出 24h 补发窗口的变更事件（版本表保留当前水位）
    try:
        from app.services import sync_events
        sync_events.purge_old()
    except Exception as e:
        logger.warning("资源变更事件清理失败: %s", e)
    # 模型网关：把系统设置里已配置的网络 OCR/Embedding/ReRank provider 幂等迁入网关上游
    # （「网关唯一来源」：多模态出网配置只存在于网关上游，存量配置不丢失）
    try:
        from app.services.gateway import upstreams as gw_upstreams
        gw_upstreams.seed_network_providers_from_settings()
    except Exception as e:
        logger.warning("模型网关多模态上游种子化失败: %s", e)
    # 回归评测：幂等预置内置评测集（问答回归基准 + Prompt/Skill A/B 行为对比），
    # 避免新环境下评测集为空导致回归与 A/B 无法发起
    try:
        from app.services import evaluation as eval_service
        eval_service.seed_builtin_datasets()
    except Exception as e:
        logger.warning("回归评测内置评测集种子化失败: %s", e)
    # 可观测性 × DeepEval 整合：告警实时分析引擎 + 在线采样评测周期任务
    try:
        from app.services import alert_analysis, online_eval
        alert_analysis.start_periodic()
        online_eval.start_periodic()
    except Exception as e:
        logger.warning("告警分析/在线评测周期任务启动失败: %s", e)
    # 评测体系升级：测试集日志挖掘周期任务（候选池达量触发，人工审核入集）
    try:
        from app.services import testset_builder
        testset_builder.start_periodic()
    except Exception as e:
        logger.warning("测试集日志挖掘周期任务启动失败: %s", e)
    # 评测体系升级：BadCase 多源周期收集（另在离线 run 结束时增量触发）
    try:
        from app.services import badcase
        badcase.start_periodic()
    except Exception as e:
        logger.warning("BadCase 周期收集任务启动失败: %s", e)
    # 评测体系升级：Agent 在线 trace 采样评测周期任务（无参考指标回流）
    try:
        from app.services import agent_eval
        agent_eval.recover_interrupted_runs()  # 残留运行标记 interrupted，不自动重跑付费调用
        agent_eval.start_periodic()
    except Exception as e:
        logger.warning("Agent 在线评测周期任务启动失败: %s", e)
    print(f"[见字如面] 服务启动完成")
    print(f"  - LLM: {runtime_config.llm_provider or settings.LLM_PROVIDER} (默认: {settings.LLM_PROVIDER})")
    print(f"  - OCR: {runtime_config.ocr_provider or settings.OCR_PROVIDER} (默认: {settings.OCR_PROVIDER})")
    print(f"  - 搜索: {runtime_config.search_provider or settings.SEARCH_PROVIDER} (默认: {settings.SEARCH_PROVIDER})")
    embedding = vector_store.embedding_status()
    mode = "本地服务" if embedding["mode"] == "local" else "远程 API"
    print(f"  - Embedding: {mode} / {embedding['provider']} / {embedding['model']}")
    print(f"  - Embedding 地址: {embedding['base_url']}")
    print(f"  - Embedding 状态: {embedding['message']}")
    print(f"  - 向量库: FAISS 本地存储，{'已加载索引' if index_loaded else '首次业务写入时创建'}（不代表本地 Embedding）")
    print(f"  - 上传目录: {settings.UPLOAD_DIR}")
    runtime.ready = True
    try:
        yield
    finally:
        # 进程关闭视为会话过程结束：在途 Task State 内存对象统一落盘 task_state.md
        try:
            from app.services import memory_store
            memory_store.flush_all_task_states()
        except Exception as e:
            logger.warning("Task State 关闭落盘失败: %s", e)
        runtime.stop()
        _heavy_shutdown()
        from app.services.url_imports import url_imports
        await url_imports.shutdown()
        try:
            from app.services import wiki_conversation
            await wiki_conversation.stop_periodic()
        except Exception as e:
            logger.warning("对话沉淀周期任务停止失败: %s", e)
        try:
            from app.services import alert_analysis, online_eval
            await alert_analysis.stop_periodic()
            await online_eval.stop_periodic()
        except Exception as e:
            logger.warning("告警分析/在线评测周期任务停止失败: %s", e)
        try:
            from app.services import testset_builder
            await testset_builder.stop_periodic()
        except Exception as e:
            logger.warning("测试集日志挖掘周期任务停止失败: %s", e)
        try:
            from app.services import badcase
            await badcase.stop_periodic()
        except Exception as e:
            logger.warning("BadCase 周期收集任务停止失败: %s", e)
        try:
            from app.services import agent_eval
            await agent_eval.stop_periodic()
        except Exception as e:
            logger.warning("Agent 在线评测周期任务停止失败: %s", e)
        print("[见字如面] 服务关闭")


app = FastAPI(
    title="见字如面",
    description="手写笔记知识库问答系统 - 将手写笔记转化为可检索的知识，智能问答",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS 配置 - 允许前端跨域访问
# 默认仅覆盖本地开发地址；部署环境的域名/IP 通过 CORS_ORIGINS 环境变量配置（逗号分隔）
_default_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]
_env_origins = os.getenv("CORS_ORIGINS", "")
if _env_origins:
    _extra_origins = [o.strip() for o in _env_origins.split(",") if o.strip()]
    _default_origins.extend(_extra_origins)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_default_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 请求日志中间件（放在 CORS 之后，优先记录）
app.add_middleware(RequestLogMiddleware)

# 注册路由
app.include_router(chat_api.router)
app.include_router(url_imports_api.router)
app.include_router(knowledge_api.router)
app.include_router(kb_insights_api.router)
app.include_router(config_api.router)
app.include_router(auth_api.router)
app.include_router(bookmark_api.router)
app.include_router(wiki_api.router)
app.include_router(eval_api.router)
app.include_router(observability_api.router)
app.include_router(pipeline_api.router)
app.include_router(gateway_api.router)
app.include_router(gateway_proxy_api.router)
app.include_router(me_api.router)
app.include_router(instructions_api.router)
app.include_router(sync_api.router)
app.include_router(skills_api.router)
app.include_router(personal_tools_api.router)
app.include_router(tool_governance_api.router)
app.include_router(capability_api.router)


# ---- 鉴权中间件：除 /api/auth/* 和 /api/health 外都需要登录 ----
class AuthMiddleware(BaseHTTPMiddleware):
    """验证所有 API 请求的登录态（白名单除外），支持游客访问"""

    # 不需要登录的路径前缀
    # /v1/ 为模型网关 OpenAI 兼容代理入口，凭网关本地密钥（sk-jzrm-...）自行鉴权，
    # 不使用站点登录态，故在白名单放行。
    # /metrics 为监控层 Prometheus 抓取入口，无敏感业务数据，放行。
    WHITELIST = ("/api/auth/", "/api/health", "/api/ready", "/v1/", "/metrics")
    # 图片类资源：<img> 标签无法携带 Authorization 头，允许通过 ?token= 鉴权
    IMAGE_PREFIXES = ("/api/knowledge/image", "/uploads")
    # 游客可访问的 API 路径前缀（无 token 时标记为游客，有 token 时正常验证）
    GUEST_ALLOWED_PATHS = (
        "/api/knowledge/records",
        "/api/knowledge/entries",
        "/api/knowledge/search",
        "/api/knowledge/bases",
        "/api/bookmarks",
        "/api/chat/send",
        "/api/chat/sessions",
        "/api/chat/attachment/",
        "/api/config/public",
    )

    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # 白名单放行
        if any(path.startswith(p) for p in self.WHITELIST):
            return await call_next(request)

        # 提取 token：优先 Authorization 头，图片资源允许查询参数
        auth_header = request.headers.get("Authorization", "")
        token = ""
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
        if not token and any(path.startswith(p) for p in self.IMAGE_PREFIXES):
            token = request.query_params.get("token", "")

        # 游客访问：无 token 但路径在游客白名单中
        is_guest = not token and any(path.startswith(p) for p in self.GUEST_ALLOWED_PATHS)
        request.state.is_guest = is_guest

        if not token:
            if is_guest:
                # 游客放行，标记 is_guest=True
                return await call_next(request)
            return JSONResponse(
                status_code=401,
                content={"detail": "未登录，请先登录"},
            )

        user = auth_service.get_session_user(token)
        if not user:
            return JSONResponse(
                status_code=401,
                content={"detail": "登录已过期，请重新登录"},
            )

        # 把当前用户名写入日志上下文（AuthMiddleware 是最外层中间件，
        # 后续请求日志/业务日志均能带上用户名）
        ctx_token = current_username.set(user.get("username") or "-")
        try:
            return await call_next(request)
        finally:
            current_username.reset(ctx_token)


# 鉴权中间件注册（在路由注册之后，类定义之后）
app.add_middleware(AuthMiddleware)
app.add_middleware(TrustedProxyMiddleware, trusted_hosts=settings.TRUSTED_PROXY_CIDRS)


@app.get("/api/health")
async def health_check():
    """健康检查"""
    embedding = vector_store.embedding_status()
    doc_count = vector_store.get_document_count()
    from app.core.file_cache import file_cache
    return {
        "status": "ok",
        "version": "1.0.0",
        "embedding": {"ok": "available", "error": "unavailable"}.get(embedding["status"], "unknown"),
        "embedding_model": embedding["model"],
        "embedding_mode": embedding["mode"],
        "embedding_dimension": embedding["dimension"],
        "knowledge_count": doc_count,
        "session_count": len(chat_api.chat_service.sessions) if hasattr(chat_api, 'chat_service') else 0,
        "file_cache": file_cache.status(),
    }


@app.get("/metrics")
async def prometheus_metrics():
    """Prometheus 指标抓取入口（监控层，层5）"""
    from fastapi.responses import Response
    return Response(
        content=metrics_export.render_prometheus("agent"),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/api/ready")
async def ready():
    result = readiness("agent")
    return JSONResponse(result, status_code=200 if result["status"] == "ready" else 503)


@app.post("/api/vector-store/retry")
async def retry_vector_store(_admin: dict = Depends(require_admin)):
    """重新探测当前业务模型；索引只读加载，不会清空或重建。"""
    try:
        result = await asyncio.to_thread(vector_store.probe_embeddings)
        return {"message": result["message"], "status": "ok" if result["available"] else "error"}
    except Exception as e:
        return {"message": embedding_error_message(e), "status": "error"}


# 提供上传文件访问（替代原 StaticFiles 挂载，接入 Redis 文件缓存）
@app.get("/uploads/{filename:path}")
async def serve_upload_file(filename: str, request: Request):
    """下发上传目录中的原始文件（图片/Word/PDF），带 Redis 缓存

    鉴权中间件已校验 token（支持 ?token= 查询参数），此处再解析出用户身份，
    用于公共/个人知识库文件的权限隔离与缓存键选择：
    - 公共库文件：所有用户共享同一份缓存
    - 个人库文件：仅属主/管理员可访问，缓存按属主隔离
    """
    from app.core.file_cache import serve_cached_file

    token = request.query_params.get("token", "")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    user = auth_service.get_session_user(token) if token else None
    if not user:
        return JSONResponse(status_code=401, content={"detail": "未登录，请先登录"})

    upload_dir = Path(settings.UPLOAD_DIR).resolve()
    file_path = (upload_dir / filename).resolve()
    # 路径穿越防护：解析后必须仍在上传目录内
    if upload_dir not in file_path.parents:
        return JSONResponse(status_code=400, content={"detail": "非法的文件路径"})

    response = await serve_cached_file(file_path, user)
    if response is None:
        return JSONResponse(status_code=404, content={"detail": "文件不存在"})
    return response


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        proxy_headers=False,
    )
