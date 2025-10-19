#!/bin/bash

# PathPilot 项目迁移脚本（家里电脑）
# 功能：从 iCloud 复制项目到 ~/Projects，不修改原项目
# 作者：Claude Code
# 日期：2025-10-19

set -e  # 遇到错误立即退出

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 打印函数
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
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

# 配置变量
ICLOUD_PROJECT="/Users/yn/Documents/site/others/langgraph-project"
ICLOUD_MAIN="${ICLOUD_PROJECT}/langgraph-project"
NEW_BASE="${HOME}/projects/pathpilot"
NEW_MAIN="${NEW_BASE}/main"
MCP2_REPO="pathpilot.git"
GITHUB_REPO="git@github.com:realyn/PathPilot.git"

# 检查 iCloud 项目是否存在
check_source_exists() {
    print_step "检查源项目"
    if [ ! -d "${ICLOUD_MAIN}/.git" ]; then
        print_error "源项目不存在: ${ICLOUD_MAIN}"
        exit 1
    fi
    print_success "源项目存在: ${ICLOUD_MAIN}"
}

# 检查目标目录
check_destination() {
    print_step "检查目标目录"
    if [ -d "${NEW_MAIN}" ]; then
        print_error "目标目录已存在: ${NEW_MAIN}"
        print_info "请先删除或重命名该目录"
        exit 1
    fi
    print_success "目标目录可用"
}

# 创建 Projects 目录
create_projects_dir() {
    print_step "创建 Projects 目录"
    mkdir -p "${NEW_BASE}"
    print_success "创建完成: ${NEW_BASE}"
}

# 在 mcp2 上创建裸仓库
create_mcp2_repo() {
    print_step "在 mcp2 服务器上创建新仓库"

    # 检查是否已存在
    if ssh mcp2 "[ -d ~/${MCP2_REPO} ]"; then
        print_warning "mcp2 上已存在 ${MCP2_REPO}"
        read -p "是否删除并重新创建？(y/N) " -n 1 -r
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            ssh mcp2 "rm -rf ~/${MCP2_REPO}"
            print_info "已删除旧仓库"
        else
            print_info "保留现有仓库"
            return
        fi
    fi

    ssh mcp2 "git init --bare ~/${MCP2_REPO}"
    print_success "mcp2 仓库创建成功: mcp2:~/${MCP2_REPO}"
}

# 克隆项目到新位置
clone_project() {
    print_step "克隆项目到新位置"
    print_info "源: ${ICLOUD_MAIN}"
    print_info "目标: ${NEW_MAIN}"

    # 使用 git clone 以确保完整的 git 历史
    git clone "${ICLOUD_MAIN}" "${NEW_MAIN}"

    print_success "项目克隆完成"
}

# 配置远程仓库
configure_remotes() {
    print_step "配置远程仓库"
    cd "${NEW_MAIN}"

    # 删除原有的远程配置
    git remote remove origin 2>/dev/null || true
    git remote remove central 2>/dev/null || true
    git remote remove github 2>/dev/null || true

    # 添加新的远程仓库
    git remote add origin "${GITHUB_REPO}"
    git remote add mcp2 "mcp2:~/${MCP2_REPO}"

    print_success "远程仓库配置完成"
    git remote -v
}

# 创建新分支（从现有分支重命名）
create_new_branches() {
    print_step "创建新分支"
    cd "${NEW_MAIN}"

    # 获取所有分支
    git fetch --all 2>/dev/null || true

    # 创建 pp-cdx 分支（从 lg-main）
    if git show-ref --verify --quiet refs/heads/lg-main || git show-ref --verify --quiet refs/remotes/origin/lg-main; then
        print_info "创建 pp-cdx 分支（基于 lg-main）"
        git checkout -b pp-cdx lg-main 2>/dev/null || git checkout -b pp-cdx origin/lg-main 2>/dev/null || true
    else
        print_warning "lg-main 分支不存在，从 main 创建 pp-cdx"
        git checkout -b pp-cdx main
    fi

    # 创建 pp-cc 分支（从 rf-main）
    if git show-ref --verify --quiet refs/heads/rf-main || git show-ref --verify --quiet refs/remotes/origin/rf-main; then
        print_info "创建 pp-cc 分支（基于 rf-main）"
        git checkout -b pp-cc rf-main 2>/dev/null || git checkout -b pp-cc origin/rf-main 2>/dev/null || true
    else
        print_warning "rf-main 分支不存在，从 main 创建 pp-cc"
        git checkout -b pp-cc main
    fi

    # 切回 main 分支
    git checkout main

    print_success "新分支创建完成"
    git branch -l
}

# 推送所有内容到远程
push_to_remotes() {
    print_step "推送到远程仓库"
    cd "${NEW_MAIN}"

    print_info "推送到 mcp2..."
    git push -u mcp2 main
    git push mcp2 pp-cdx
    git push mcp2 pp-cc

    print_info "推送到 GitHub..."
    git push -u origin main
    git push origin pp-cdx
    git push origin pp-cc

    # 推送所有标签
    git push mcp2 --tags 2>/dev/null || true
    git push origin --tags 2>/dev/null || true

    print_success "推送完成"
}

# 创建 worktree
create_worktrees() {
    print_step "创建 worktree"
    cd "${NEW_MAIN}"

    # 创建 pp-cdx worktree
    print_info "创建 pp-cdx worktree"
    git worktree add "${NEW_BASE}/pp-cdx" pp-cdx

    # 创建 pp-cc worktree
    print_info "创建 pp-cc worktree"
    git worktree add "${NEW_BASE}/pp-cc" pp-cc

    print_success "Worktree 创建完成"
    git worktree list
}

# 显示最终结果
show_result() {
    print_step "迁移完成！"
    echo
    echo -e "${GREEN}项目结构：${NC}"
    echo "  ~/Projects/PathPilot/"
    echo "    ├── main/      (main 分支 - 主 worktree)"
    echo "    ├── pp-cdx/    (pp-cdx 分支 - Codex 开发)"
    echo "    └── pp-cc/     (pp-cc 分支 - Claude Code 开发)"
    echo
    echo -e "${GREEN}远程仓库：${NC}"
    echo "  origin: ${GITHUB_REPO}"
    echo "  mcp2:   mcp2:~/${MCP2_REPO}"
    echo
    echo -e "${GREEN}原项目：${NC}"
    echo "  ${ICLOUD_MAIN} (完全未修改)"
    echo
    echo -e "${YELLOW}下一步：${NC}"
    echo "  1. 测试新项目: cd ${NEW_MAIN}"
    echo "  2. 使用同步脚本: ~/sync-worktrees.sh"
    echo "  3. 在单位电脑上运行初始化脚本"
}

# 主函数
main() {
    echo -e "${GREEN}"
    echo "╔════════════════════════════════════════════════════════════╗"
    echo "║         PathPilot 项目迁移脚本（家里电脑）                ║"
    echo "║                                                            ║"
    echo "║  此脚本将从 iCloud 复制项目到 ~/Projects                  ║"
    echo "║  原项目保持完全不变                                        ║"
    echo "╚════════════════════════════════════════════════════════════╝"
    echo -e "${NC}"

    read -p "确认开始迁移？(y/N) " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        print_info "已取消"
        exit 0
    fi

    check_source_exists
    check_destination
    create_projects_dir
    create_mcp2_repo
    clone_project
    configure_remotes
    create_new_branches
    push_to_remotes
    create_worktrees
    show_result
}

# 运行主函数
main "$@"
