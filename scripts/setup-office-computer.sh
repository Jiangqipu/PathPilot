#!/bin/bash

# PathPilot 项目初始化脚本（单位电脑）
# 功能：在单位电脑上从 GitHub 克隆项目并创建 worktree 结构
# 前提：家里电脑已完成迁移并推送到 GitHub
# 作者：Claude Code
# 日期：2025-10-19

set -e

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m'

# 配置
GITHUB_REPO="git@github.com:realyn/PathPilot.git"
MCP2_REPO="mcp2:~/pathpilot.git"
BASE_DIR="${HOME}/projects/pathpilot"
MAIN_DIR="${BASE_DIR}/main"

# 打印函数
print_header() {
    echo -e "\n${CYAN}╔════════════════════════════════════════════════════════════╗${NC}"
    echo -e "${CYAN}║${NC}  ${GREEN}$1${NC}"
    echo -e "${CYAN}╚════════════════════════════════════════════════════════════╝${NC}\n"
}

print_step() {
    echo -e "\n${BLUE}==>${NC} ${GREEN}$1${NC}"
}

print_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

print_success() {
    echo -e "${GREEN}[✓]${NC} $1"
}

# 检查并清理旧目录
check_and_cleanup_old() {
    print_step "检查旧目录"

    local old_dirs=("${HOME}/Projects/PathPilot" "${HOME}/Projects/pathpilot")
    local found_old=false

    for old_dir in "${old_dirs[@]}"; do
        if [ -d "$old_dir" ]; then
            print_warning "发现旧目录: $old_dir"
            found_old=true
        fi
    done

    if [ "$found_old" = true ]; then
        echo
        print_warning "检测到旧的项目目录，建议删除后重新初始化"
        print_info "旧目录可能使用的是过时的路径结构"
        echo
        read -p "是否删除所有旧目录？(y/N) " -n 1 -r
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            for old_dir in "${old_dirs[@]}"; do
                if [ -d "$old_dir" ]; then
                    print_info "删除: $old_dir"
                    rm -rf "$old_dir"
                fi
            done
            # 也清理可能存在的大小写混合目录
            [ -d "${HOME}/Projects" ] && rmdir "${HOME}/Projects" 2>/dev/null || true
            print_success "旧目录已清理"
        else
            print_error "请手动处理旧目录后再运行此脚本"
            exit 1
        fi
    fi

    # 检查目标目录
    if [ -d "${BASE_DIR}" ]; then
        print_warning "目标目录已存在: ${BASE_DIR}"
        read -p "是否删除并重新初始化？(y/N) " -n 1 -r
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            rm -rf "${BASE_DIR}"
            print_success "已删除现有目录"
        else
            print_info "已取消"
            exit 0
        fi
    fi

    print_success "目录检查完成"
}

# 检查网络连接
check_network() {
    print_step "检查网络连接"

    # 检查 GitHub
    print_info "检查 GitHub 连接..."
    if git ls-remote "${GITHUB_REPO}" HEAD &>/dev/null; then
        print_success "GitHub 连接正常"
    else
        print_error "无法连接到 GitHub"
        print_info "请检查："
        print_info "  1. 网络连接"
        print_info "  2. SSH 密钥配置"
        print_info "  3. 仓库地址是否正确"
        exit 1
    fi

    # 检查 mcp2
    print_info "检查 mcp2 服务器连接..."
    if ssh -o ConnectTimeout=5 mcp2 "exit" 2>/dev/null; then
        print_success "mcp2 服务器连接正常"
        MCP2_AVAILABLE=true
    else
        print_warning "无法连接到 mcp2 服务器（将跳过）"
        MCP2_AVAILABLE=false
    fi
}

# 创建 projects 目录
create_projects_dir() {
    print_step "创建 projects 目录"
    mkdir -p "${BASE_DIR}"
    print_success "创建完成: ${BASE_DIR}"
}

# 克隆项目
clone_project() {
    print_step "克隆项目"

    print_info "从 GitHub 克隆最新代码..."
    print_info "仓库: ${GITHUB_REPO}"
    print_info "目标: ${MAIN_DIR}"

    if git clone "${GITHUB_REPO}" "${MAIN_DIR}"; then
        print_success "克隆成功"
    else
        print_error "克隆失败"
        exit 1
    fi

    cd "${MAIN_DIR}"

    # 检查分支
    print_info "检查分支..."
    git fetch --all

    local branches=$(git branch -r | grep -E 'origin/(main|pp-cdx|pp-cc)' | wc -l)
    if [ "$branches" -lt 3 ]; then
        print_error "远程分支不完整"
        print_info "需要的分支: main, pp-cdx, pp-cc"
        print_info "当前分支:"
        git branch -r | grep 'origin/'
        exit 1
    fi

    print_success "所有分支都已就绪"
}

# 配置远程仓库
configure_remotes() {
    print_step "配置远程仓库"
    cd "${MAIN_DIR}"

    # origin 已经在克隆时配置

    # 添加 mcp2（如果可用）
    if [ "${MCP2_AVAILABLE}" = true ]; then
        print_info "添加 mcp2 远程仓库..."
        git remote add mcp2 "${MCP2_REPO}"
        print_success "mcp2 配置完成"
    fi

    print_success "远程仓库配置完成"
    git remote -v
}

# 创建 worktree
create_worktrees() {
    print_step "创建 worktree"
    cd "${MAIN_DIR}"

    # 创建 pp-cdx worktree
    print_info "创建 pp-cdx worktree (Codex 开发)..."
    if git worktree add "${BASE_DIR}/pp-cdx" pp-cdx; then
        print_success "pp-cdx 创建成功"
    else
        print_error "pp-cdx 创建失败"
        exit 1
    fi

    # 创建 pp-cc worktree
    print_info "创建 pp-cc worktree (Claude Code 开发)..."
    if git worktree add "${BASE_DIR}/pp-cc" pp-cc; then
        print_success "pp-cc 创建成功"
    else
        print_error "pp-cc 创建失败"
        exit 1
    fi

    print_success "所有 worktree 创建完成"
    git worktree list
}

# 创建共享 venv
create_shared_venv() {
    print_step "创建共享 Python 虚拟环境"

    # 检查 Python 版本
    if command -v python3.12 &>/dev/null; then
        PYTHON_CMD="python3.12"
        print_info "使用 Python 3.12"
    elif command -v python3 &>/dev/null; then
        PYTHON_CMD="python3"
        print_info "使用系统 Python 3"
    else
        print_error "未找到 Python 3"
        exit 1
    fi

    print_info "在 ${BASE_DIR} 创建 venv..."
    cd "${BASE_DIR}"
    $PYTHON_CMD -m venv venv

    print_success "虚拟环境创建完成"
}

# 安装依赖
install_dependencies() {
    print_step "安装项目依赖"

    cd "${MAIN_DIR}"

    if [ -f "requirements.txt" ]; then
        print_info "找到 requirements.txt，开始安装..."
        ../venv/bin/pip install --upgrade pip
        ../venv/bin/pip install -r requirements.txt
        print_success "依赖安装完成"
    else
        print_warning "未找到 requirements.txt，跳过依赖安装"
    fi
}

# 下载同步脚本
setup_sync_script() {
    print_step "配置同步脚本"

    local scripts_dir="${BASE_DIR}/scripts"

    # 从 GitHub 获取脚本
    print_info "从仓库复制同步脚本..."

    if [ -f "${scripts_dir}/sync-worktrees.sh" ]; then
        # 创建符号链接到 HOME
        ln -sf "${scripts_dir}/sync-worktrees.sh" "${HOME}/sync-worktrees.sh"
        chmod +x "${scripts_dir}/sync-worktrees.sh"
        print_success "同步脚本已配置"
        print_info "脚本位置: ${scripts_dir}/sync-worktrees.sh"
        print_info "快捷方式: ~/sync-worktrees.sh"
    else
        print_warning "未找到同步脚本"
        print_info "可以从家里电脑复制："
        print_info "  scp 家里电脑:~/projects/pathpilot/scripts/sync-worktrees.sh ${scripts_dir}/"
    fi
}

# 配置 Git 用户信息
configure_git_user() {
    print_step "配置 Git 用户信息"

    cd "${MAIN_DIR}"

    # 检查全局配置
    local global_name=$(git config --global user.name 2>/dev/null || echo "")
    local global_email=$(git config --global user.email 2>/dev/null || echo "")

    if [ -n "$global_name" ] && [ -n "$global_email" ]; then
        print_success "已使用全局 Git 配置:"
        print_info "  Name:  $global_name"
        print_info "  Email: $global_email"
        return
    fi

    # 询问是否配置
    read -p "是否配置此项目的 Git 用户信息？(y/N) " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        read -p "请输入用户名: " username
        read -p "请输入邮箱: " email

        git config user.name "$username"
        git config user.email "$email"

        print_success "Git 用户信息已配置"
    else
        print_info "已跳过 Git 用户配置"
    fi
}

# 测试环境
test_environment() {
    print_step "测试环境"

    print_info "验证 Python 环境..."
    cd "${MAIN_DIR}"
    ../venv/bin/python --version

    print_info "测试同步功能..."
    if git pull origin main; then
        print_success "同步测试成功"
    else
        print_warning "同步测试失败（可能已是最新）"
    fi
}

# 显示完成信息
show_completion() {
    print_header "初始化完成！"

    echo -e "${GREEN}项目结构：${NC}"
    echo "  ~/projects/pathpilot/"
    echo "    ├── main/          (main 分支 - 主 worktree)"
    echo "    ├── pp-cdx/        (pp-cdx 分支 - Codex 开发)"
    echo "    ├── pp-cc/         (pp-cc 分支 - Claude Code 开发)"
    echo "    ├── venv/          (共享虚拟环境)"
    echo "    └── scripts/       (管理脚本)"
    echo

    echo -e "${GREEN}远程仓库：${NC}"
    echo "  origin: ${GITHUB_REPO}"
    if [ "${MCP2_AVAILABLE}" = true ]; then
        echo "  mcp2:   ${MCP2_REPO}"
    fi
    echo

    echo -e "${GREEN}Worktree 列表：${NC}"
    cd "${MAIN_DIR}" && git worktree list
    echo

    echo -e "${YELLOW}快速开始：${NC}"
    echo
    echo -e "  ${CYAN}# 使用 Codex 开发${NC}"
    echo "  cd ~/projects/pathpilot/pp-cdx"
    echo "  source ../venv/bin/activate"
    echo "  python src/main.py"
    echo
    echo -e "  ${CYAN}# 使用 Claude Code 开发${NC}"
    echo "  cd ~/projects/pathpilot/pp-cc"
    echo "  source ../venv/bin/activate"
    echo "  python src/main.py"
    echo
    echo -e "  ${CYAN}# 同步代码${NC}"
    echo "  ~/sync-worktrees.sh status    # 查看状态"
    echo "  ~/sync-worktrees.sh pull      # 拉取更新"
    echo "  ~/sync-worktrees.sh push      # 推送改动"
    echo

    echo -e "${CYAN}═══════════════════════════════════════════════════════════${NC}"
}

# 主函数
main() {
    print_header "PathPilot 项目初始化（单位电脑）"

    echo -e "${YELLOW}此脚本将：${NC}"
    echo "  1. 清理旧的项目目录（如果存在）"
    echo "  2. 从 GitHub 克隆最新代码到 ~/projects/pathpilot"
    echo "  3. 创建 pp-cdx 和 pp-cc worktree"
    echo "  4. 配置共享的 Python 虚拟环境"
    echo "  5. 安装项目依赖"
    echo "  6. 配置同步脚本"
    echo

    read -p "确认开始初始化？(y/N) " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        print_info "已取消"
        exit 0
    fi

    check_and_cleanup_old
    check_network
    create_projects_dir
    clone_project
    configure_remotes
    create_worktrees
    create_shared_venv
    install_dependencies
    setup_sync_script
    configure_git_user
    test_environment
    show_completion
}

# 运行
main "$@"
