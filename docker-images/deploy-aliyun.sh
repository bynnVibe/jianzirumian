#!/bin/bash
# ============================================
# 见字如面 - 阿里云 Docker 部署助手
# ============================================
# 用法：
#   bash scripts/deploy-aliyun.sh build     # 本地构建镜像
#   bash scripts/deploy-aliyun.sh save      # 导出镜像为 tar 文件
#   bash scripts/deploy-aliyun.sh upload    # 上传到阿里云服务器
#   bash scripts/deploy-aliyun.sh all       # 构建 + 导出 + 上传（一键）
# ============================================
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT_NAME="jianzirumian"

# ============ 配置项（按需修改）============
# 阿里云服务器信息（修改方式详见 README「修改目标 ECS 与上传目录」小节）：
#   方式一：直接修改下方默认值（长期生效）；
#   方式二：环境变量临时覆盖，不改文件，例如：
#     REMOTE_HOST=47.xx.xx.xx REMOTE_USER=root REMOTE_DIR=/opt/jianziruyang \
#       bash scripts/deploy-aliyun.sh upload
REMOTE_USER="${REMOTE_USER:-root}"
REMOTE_HOST="${REMOTE_HOST:-8.134.99.236}"
REMOTE_DIR="${REMOTE_DIR:-/opt/jianziruyang}"

# 镜像标签
BACKEND_IMAGE="${PROJECT_NAME}-backend:latest"
FRONTEND_IMAGE="${PROJECT_NAME}-frontend:latest"
RENDERER_IMAGE="${PROJECT_NAME}-renderer:latest"

# 隔离浏览器渲染兜底镜像开关（默认关闭，保持现有部署行为不变）：
# 需要动态页面（公众号/知乎）浏览器兜底时：
#   ENABLE_RENDERER=1 bash scripts/deploy-aliyun.sh build
# 启用后还需在服务器 backend/.env 设 URL_RENDERER_ENABLED=true 并以 --profile renderer 启动。
ENABLE_RENDERER="${ENABLE_RENDERER:-0}"

# 导出目录
EXPORT_DIR="${PROJECT_DIR}/docker-images"

# 基础镜像源覆盖（Dockerfile 默认走 DaoCloud 代理；如该源失效可换源重建）：
#   REGISTRY=docker.io/library/ bash scripts/deploy-aliyun.sh build
REGISTRY_BUILD_ARG=""
if [ -n "${REGISTRY:-}" ]; then
    REGISTRY_BUILD_ARG="--build-arg REGISTRY=${REGISTRY}"
fi

# PyPI 源覆盖（后端镜像依赖安装默认走阿里云镜像；境外机器可切官方源）：
#   PIP_INDEX_URL=https://pypi.org/simple bash scripts/deploy-aliyun.sh build
PIP_INDEX_BUILD_ARG=""
if [ -n "${PIP_INDEX_URL:-}" ]; then
    PIP_INDEX_BUILD_ARG="--build-arg PIP_INDEX_URL=${PIP_INDEX_URL}"
fi

# 后端镜像瘦身开关（默认开启）：不装 torch / sentence-transformers / LibreOffice，
# 实测镜像从 2.27GB 降到 574MB（导出 tar.gz 从 ~745MB 降到 ~206MB），
# 前提：.env 中 RERANKER_PROVIDER 使用远端提供商（如 dashscope），
# Word 预览自动降级为 mammoth 渲染。
# 需要本地重排序 + 原始排版 PDF 预览时：
#   SLIM=0 bash scripts/deploy-aliyun.sh build
SLIM="${SLIM:-1}"
SLIM_BUILD_ARG="--build-arg SLIM=${SLIM}"

# 颜色
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

log()  { echo -e "${GREEN}[✓]${NC} $1"; }
info() { echo -e "${BLUE}[i]${NC} $1"; }
warn() { echo -e "${YELLOW}[!]${NC} $1"; }
err()  { echo -e "${RED}[✗]${NC} $1"; }

# ============ 辅助函数 ============

check_docker() {
    if ! command -v docker &> /dev/null; then
        err "Docker 未安装，请先安装 Docker Desktop"
        exit 1
    fi
    info "Docker 版本: $(docker --version)"
}

# build/save/upload/all 只能在开发机（源码仓库）执行：服务器部署包不含源码与 Dockerfile，
# 在 ECS 上跑 build 会得到 buildkit 的 "open Dockerfile.backend: no such file" 裸报错。
require_source_repo() {
    if [ ! -f "$PROJECT_DIR/Dockerfile.backend" ] || [ ! -f "$PROJECT_DIR/Dockerfile.frontend" ]; then
        err "当前目录不是源码仓库（缺少 Dockerfile.backend / Dockerfile.frontend）。"
        err "build / save / upload / all 只能在开发机执行；服务器端请改用："
        err "  bash deploy-aliyun.sh server-load     # 加载部署包内镜像"
        err "  bash deploy-aliyun.sh server-start    # 首次启动"
        err "  bash deploy-aliyun.sh server-update   # 加载新镜像并更新"
        exit 1
    fi
}

cmd_build() {
    check_docker
    require_source_repo

    echo ""
    info "=========================================="
    info "  构建 Docker 镜像"
    info "=========================================="
    echo ""

    cd "$PROJECT_DIR"

    # 构建后端镜像（SLIM=1 瘦身模式默认开启，导出包体积大幅缩小）
    if [ "$SLIM" = "1" ]; then
        info "构建后端镜像（瘦身模式：不含本地重排序 / LibreOffice）..."
    else
        info "构建后端镜像（全量模式：含本地重排序 / LibreOffice）..."
    fi
    docker build \
        -t "$BACKEND_IMAGE" \
        -f Dockerfile.backend \
        --platform linux/amd64 \
        $REGISTRY_BUILD_ARG \
        $PIP_INDEX_BUILD_ARG \
        $SLIM_BUILD_ARG \
        .
    log "后端镜像构建完成: $BACKEND_IMAGE"

    # 构建前端镜像
    info "构建前端镜像..."
    docker build \
        -t "$FRONTEND_IMAGE" \
        -f Dockerfile.frontend \
        --platform linux/amd64 \
        $REGISTRY_BUILD_ARG \
        .
    log "前端镜像构建完成: $FRONTEND_IMAGE"

    # 构建隔离渲染兜底镜像（仅在 ENABLE_RENDERER=1 时）
    if [ "$ENABLE_RENDERER" = "1" ]; then
        info "构建渲染兜底镜像（Playwright Chromium）..."
        docker build \
            -t "$RENDERER_IMAGE" \
            -f renderer/Dockerfile \
            --platform linux/amd64 \
            $REGISTRY_BUILD_ARG \
            $PIP_INDEX_BUILD_ARG \
            .
        log "渲染兜底镜像构建完成: $RENDERER_IMAGE"
    fi

    echo ""
    log "镜像列表："
    docker images --format "table {{.Repository}}\t{{.Tag}}\t{{.Size}}" | grep "$PROJECT_NAME"
}

cmd_save() {
    check_docker
    require_source_repo

    echo ""
    info "=========================================="
    info "  导出镜像为 tar 文件"
    info "=========================================="
    echo ""

    # 检查镜像是否存在
    if ! docker image inspect "$BACKEND_IMAGE" &>/dev/null; then
        err "后端镜像不存在，请先执行: bash scripts/deploy-aliyun.sh build"
        exit 1
    fi
    if ! docker image inspect "$FRONTEND_IMAGE" &>/dev/null; then
        err "前端镜像不存在，请先执行: bash scripts/deploy-aliyun.sh build"
        exit 1
    fi

    mkdir -p "$EXPORT_DIR"

    info "导出后端镜像..."
    docker save "$BACKEND_IMAGE" | gzip > "$EXPORT_DIR/${PROJECT_NAME}-backend.tar.gz"
    log "已导出: $EXPORT_DIR/${PROJECT_NAME}-backend.tar.gz ($(du -h "$EXPORT_DIR/${PROJECT_NAME}-backend.tar.gz" | cut -f1))"

    info "导出前端镜像..."
    docker save "$FRONTEND_IMAGE" | gzip > "$EXPORT_DIR/${PROJECT_NAME}-frontend.tar.gz"
    log "已导出: $EXPORT_DIR/${PROJECT_NAME}-frontend.tar.gz ($(du -h "$EXPORT_DIR/${PROJECT_NAME}-frontend.tar.gz" | cut -f1))"

    # 导出渲染兜底镜像（仅在 ENABLE_RENDERER=1 且镜像存在时）
    if [ "$ENABLE_RENDERER" = "1" ]; then
        if ! docker image inspect "$RENDERER_IMAGE" &>/dev/null; then
            err "渲染兜底镜像不存在，请先执行: ENABLE_RENDERER=1 bash scripts/deploy-aliyun.sh build"
            exit 1
        fi
        info "导出渲染兜底镜像..."
        docker save "$RENDERER_IMAGE" | gzip > "$EXPORT_DIR/${PROJECT_NAME}-renderer.tar.gz"
        log "已导出: $EXPORT_DIR/${PROJECT_NAME}-renderer.tar.gz ($(du -h "$EXPORT_DIR/${PROJECT_NAME}-renderer.tar.gz" | cut -f1))"
    fi

    # 只同步受控配置，不读取真实环境文件或删除部署目录。
    python3 "$PROJECT_DIR/scripts/sync_deploy.py"
    python3 "$PROJECT_DIR/scripts/sync_deploy.py" --check

    echo ""
    log "所有文件已导出到: $EXPORT_DIR/"
    ls -lh "$EXPORT_DIR/"
    echo ""

    info "打包所有文件为单个压缩包..."
    cd "$PROJECT_DIR"
    # COPYFILE_DISABLE=1：禁止 macOS bsdtar 写入 AppleDouble/扩展属性，
    # 避免 Linux 服务器解压时报 "Ignoring unknown extended header keyword `LIBARCHIVE.xattr...'"
    # --exclude：避免把上一次生成的部署包也打进新包（会导致包体积翻倍膨胀）
    COPYFILE_DISABLE=1 tar czf "${PROJECT_NAME}-deploy.tar.gz" \
        --exclude="${PROJECT_NAME}-deploy.tar.gz" \
        -C "$EXPORT_DIR" \
        .
    mv "${PROJECT_NAME}-deploy.tar.gz" "$EXPORT_DIR/"
    log "部署包: $EXPORT_DIR/${PROJECT_NAME}-deploy.tar.gz ($(du -h "$EXPORT_DIR/${PROJECT_NAME}-deploy.tar.gz" | cut -f1))"
}

cmd_upload() {
    require_source_repo
    echo ""
    info "=========================================="
    info "  上传部署包到阿里云服务器"
    info "=========================================="
    echo ""

    DEPLOY_PACKAGE="$EXPORT_DIR/${PROJECT_NAME}-deploy.tar.gz"

    if [ ! -f "$DEPLOY_PACKAGE" ]; then
        err "部署包不存在，请先执行: bash scripts/deploy-aliyun.sh save"
        exit 1
    fi

    if [ "$REMOTE_HOST" = "your-server-ip" ]; then
        err "请先配置服务器信息："
        err "  编辑脚本顶部 REMOTE_HOST、REMOTE_USER、REMOTE_DIR 变量"
        err "  或环境变量覆盖: REMOTE_HOST=<IP> REMOTE_USER=<用户> REMOTE_DIR=<目录> bash scripts/deploy-aliyun.sh upload"
        err "  或手动执行: scp $DEPLOY_PACKAGE root@your-server-ip:/opt/"
        exit 1
    fi

    info "上传到 ${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/"
    # 单过程上传：SSH 连接复用（ControlMaster），密码/验证只输入一次，
    # 主包与辅助文件共用同一条已认证连接，避免大文件传完后二次弹密码超时失败。
    CTRL_DIR="$(mktemp -d "${TMPDIR:-/tmp}/jzrm-ssh-XXXXXX")"
    CTRL_SOCK="$CTRL_DIR/cm.sock"
    SSH_MUX=(-o ControlPath="$CTRL_SOCK" -o StrictHostKeyChecking=accept-new)
    cleanup_mux() {
        ssh -O exit -o ControlPath="$CTRL_SOCK" "${REMOTE_USER}@${REMOTE_HOST}" 2>/dev/null || true
        rm -rf "$CTRL_DIR"
    }
    trap cleanup_mux EXIT

    info "建立 SSH 主连接（仅需一次密码/验证，后续上传复用）..."
    ssh "${SSH_MUX[@]}" -o ConnectTimeout=10 -o ControlMaster=yes -o ControlPersist=yes \
        -fN "${REMOTE_USER}@${REMOTE_HOST}" || {
        err "SSH 连接失败，请检查："
        err "  1. 服务器地址: ${REMOTE_HOST}"
        err "  2. 用户名: ${REMOTE_USER}"
        err "  3. 安全组是否开放 22 端口"
        err "  4. 是否已配置 SSH 密钥登录"
        exit 1
    }
    ssh "${SSH_MUX[@]}" -o ConnectTimeout=5 "${REMOTE_USER}@${REMOTE_HOST}" "mkdir -p ${REMOTE_DIR}/scripts" || {
        err "远程目录创建失败: ${REMOTE_DIR}/scripts"
        exit 1
    }

    info "上传部署包 + 部署辅助文件（同一连接、单过程完成，大文件可能需要几分钟）..."
    scp "${SSH_MUX[@]}" "$DEPLOY_PACKAGE" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/"
    scp "${SSH_MUX[@]}" "$PROJECT_DIR/scripts/deploy-aliyun.sh" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/scripts/"
    # server_runtime() 在脚本同目录找 deploy_runtime.py；scripts/ 副本也须带上，否则服务器侧
    # bash scripts/deploy-aliyun.sh server-* 会报「缺少部署保护程序」。
    scp "${SSH_MUX[@]}" "$PROJECT_DIR/scripts/deploy_runtime.py" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/scripts/"
    log "上传完成（部署包与辅助文件已在同一过程传完）"

    echo ""
    warn "=========================================="
    warn "  上传完成！请在服务器上执行以下命令："
    warn "=========================================="
    echo ""
    echo "  ssh ${REMOTE_USER}@${REMOTE_HOST}"
    echo "  cd ${REMOTE_DIR}"
    echo "  # 已有部署先独立备份旧 Compose/env/挂载配置，再解包"
    echo "  tar xzf ${PROJECT_NAME}-deploy.tar.gz"
    echo "  bash deploy-aliyun.sh server-load"
    echo ""
}

cmd_all() {
    cmd_build
    cmd_save
    cmd_upload
}

# ============ 服务器端命令 ============

cmd_server_load() {
    echo ""
    info "=========================================="
    info "  在服务器上加载 Docker 镜像"
    info "=========================================="
    echo ""

    check_docker

    # 加载镜像
    info "加载后端镜像..."
    gunzip -c "${PROJECT_NAME}-backend.tar.gz" | docker load
    log "后端镜像加载完成"

    info "加载前端镜像..."
    gunzip -c "${PROJECT_NAME}-frontend.tar.gz" | docker load
    log "前端镜像加载完成"

    # 加载渲染兜底镜像（仅当部署包内含该产物时）
    if [ -f "${PROJECT_NAME}-renderer.tar.gz" ]; then
        info "加载渲染兜底镜像..."
        gunzip -c "${PROJECT_NAME}-renderer.tar.gz" | docker load
        log "渲染兜底镜像加载完成"
    fi

    echo ""
    docker images --format "table {{.Repository}}\t{{.Tag}}\t{{.Size}}" | grep "$PROJECT_NAME"
}

server_runtime() {
    local helper
    helper="$(dirname "$0")/deploy_runtime.py"
    if [ ! -f "$helper" ]; then
        err "缺少部署保护程序 deploy_runtime.py，请使用完整部署包"
        exit 1
    fi
    python3 "$helper" "$@"
}

cmd_server_start() {
    server_runtime start "$@"
}

cmd_server_status() {
    echo ""
    info "服务状态："
    docker compose --env-file backend/.env ps

    echo ""
    info "资源占用："
    docker stats --no-stream --format "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.NetIO}}"
}

cmd_server_logs() {
    docker compose --env-file backend/.env logs --tail=50 -f
}

cmd_server_stop() {
    docker compose --env-file backend/.env stop
    log "服务已停止"
}

cmd_server_restart() {
    server_runtime preflight
    docker compose --env-file backend/.env restart
    log "服务已重启"
}

cmd_server_update() {
    server_runtime update "$@"
}

# ============ 帮助 ============

cmd_help() {
    echo ""
    echo "见字如面 - 阿里云部署助手"
    echo ""
    echo "本地操作（在开发机上执行）："
    echo ""
    echo "  bash scripts/deploy-aliyun.sh build        # 构建 Docker 镜像（amd64 架构）"
    echo "  bash scripts/deploy-aliyun.sh save         # 导出镜像为 tar.gz 部署包"
    echo "  bash scripts/deploy-aliyun.sh upload       # 上传部署包到阿里云"
    echo "  bash scripts/deploy-aliyun.sh all          # 构建 → 导出 → 上传（一键）"
    echo ""
    echo "服务器操作（在阿里云 ECS 上执行）："
    echo ""
    echo "  bash deploy-aliyun.sh server-load            # 加载 Docker 镜像"
    echo "  bash deploy-aliyun.sh server-start           # 预检后启动或应用配置"
    echo "  bash deploy-aliyun.sh server-status          # 查看服务状态"
    echo "  bash deploy-aliyun.sh server-logs            # 查看实时日志"
    echo "  bash deploy-aliyun.sh server-stop            # 停止服务"
    echo "  bash deploy-aliyun.sh server-restart         # 重启，不更新容器环境"
    echo "  bash deploy-aliyun.sh server-update          # 拒绝旧 backend 拓扑，预检后更新"
    echo "  bash deploy-aliyun.sh server-preflight       # 只读预检"
    echo "  bash deploy-aliyun.sh server-migrate-backend --old-compose /备份/docker-compose.yml --old-env /备份/backend.env --bundle /备份/rollback --dry-run"
    echo "  # 去掉 --dry-run 才执行停写、快照、升级；不能使用已覆盖的旧配置"
    echo "  bash deploy-aliyun.sh server-rollback --bundle /备份/rollback --confirm-overwrite-new-data"
    echo ""
    echo "首次部署的完整流程："
    echo ""
    echo "  # 1. 在本地开发机"
    echo "  bash scripts/deploy-aliyun.sh all"
    echo ""
    echo "  # 2. SSH 登录服务器后"
    echo "  cd /opt/jianziruyang"
    echo "  # 已有部署必须先备份旧配置，不能直接覆盖后迁移"
    echo "  tar xzf jianzirumian-deploy.tar.gz"
    echo "  bash deploy-aliyun.sh server-load"
    echo "  # 首次部署手工创建 backend/.env，配置强密码和模型参数"
    echo "  bash deploy-aliyun.sh server-start"
    echo ""
}

# ============ 命令行分发 ============

case "${1:-help}" in
    build)          cmd_build ;;
    save)           cmd_save ;;
    upload)         cmd_upload ;;
    all)            cmd_all ;;
    server-load)    cmd_server_load ;;
    server-start)   shift; cmd_server_start "$@" ;;
    server-status)  cmd_server_status ;;
    server-logs)    cmd_server_logs ;;
    server-stop)    cmd_server_stop ;;
    server-restart) cmd_server_restart ;;
    server-update)  shift; cmd_server_update "$@" ;;
    server-preflight) shift; server_runtime preflight "$@" ;;
    server-migrate-backend) shift; server_runtime migrate-backend "$@" ;;
    server-rollback) shift; server_runtime rollback "$@" ;;
    help|--help|-h) cmd_help ;;
    *)
        err "未知命令: $1"
        echo "可用命令: build, save, upload, all"
        echo "          server-load, server-start, server-status, server-logs"
        echo "          server-stop, server-restart, server-update"
        exit 1
        ;;
esac
