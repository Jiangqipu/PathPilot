#!/bin/bash

# PathPilot Worktree 同步脚本
# 功能：一键同步所有 worktree 到远程仓库
# 使用场景：
#   - 下班前执行（推送所有改动）
#   - 开始工作前执行（拉取最新改动）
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
BASE_DIR="${HOME}/projects/pathpilot"
MAIN_DIR="${BASE_DIR}/main"
WORKTREES=("${MAIN_DIR}" "${BASE_DIR}/pp-cdx" "${BASE_DIR}/pp-cc")
BRANCHES=("main" "pp-cdx" "pp-cc")
WORKTREE_NAMES=("main (主分支)" "pp-cdx (Codex)" "pp-cc (Claude Code)")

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

# 检查网络连接
check_network() {
    print_step "检查网络连接"

    # 检查 GitHub
    if git ls-remote git@github.com:realyn/PathPilot.git HEAD &>/dev/null; then
        print_success "GitHub 连接正常"
    else
        print_error "无法连接到 GitHub"
        return 1
    fi

    # 检查 mcp2
    if ssh -o ConnectTimeout=5 mcp2 "exit" 2>/dev/null; then
        print_success "mcp2 服务器连接正常"
    else
        print_warning "无法连接到 mcp2 服务器（将跳过）"
        MCP2_AVAILABLE=false
    fi
}

# 检查 worktree 状态
check_worktree_status() {
    local worktree=$1
    local name=$2

    if [ ! -d "$worktree" ]; then
        print_error "Worktree 不存在: $worktree"
        return 1
    fi

    cd "$worktree"

    # 检查未提交的改动
    if ! git diff-index --quiet HEAD -- 2>/dev/null; then
        print_warning "$name 有未提交的改动"
        return 2
    fi

    # 检查未暂存的文件
    if [ -n "$(git status --porcelain)" ]; then
        print_warning "$name 有未跟踪或未暂存的文件"
        return 2
    fi

    return 0
}

# 显示所有 worktree 状态
show_all_status() {
    print_header "Worktree 状态概览"

    for i in "${!WORKTREES[@]}"; do
        local worktree="${WORKTREES[$i]}"
        local branch="${BRANCHES[$i]}"
        local name="${WORKTREE_NAMES[$i]}"

        echo -e "${CYAN}━━━ $name ━━━${NC}"

        if [ ! -d "$worktree" ]; then
            print_error "目录不存在: $worktree"
            continue
        fi

        cd "$worktree"

        # 当前分支
        current_branch=$(git branch --show-current)
        echo -e "分支: ${GREEN}$current_branch${NC}"

        # 未提交的改动
        if git diff-index --quiet HEAD -- 2>/dev/null; then
            echo -e "工作区: ${GREEN}干净${NC}"
        else
            echo -e "工作区: ${YELLOW}有未提交的改动${NC}"
            git status --short | head -5
        fi

        # 与远程的差异
        git fetch origin "$branch" 2>/dev/null || true
        local ahead=$(git rev-list --count origin/$branch..HEAD 2>/dev/null || echo "0")
        local behind=$(git rev-list --count HEAD..origin/$branch 2>/dev/null || echo "0")

        if [ "$ahead" -gt 0 ]; then
            echo -e "领先远程: ${YELLOW}$ahead 个提交${NC}"
        fi
        if [ "$behind" -gt 0 ]; then
            echo -e "落后远程: ${YELLOW}$behind 个提交${NC}"
        fi
        if [ "$ahead" -eq 0 ] && [ "$behind" -eq 0 ]; then
            echo -e "与远程: ${GREEN}同步${NC}"
        fi

        echo
    done
}

# 拉取模式：从远程拉取最新改动
pull_mode() {
    print_header "拉取模式：获取最新改动"

    local has_errors=false

    for i in "${!WORKTREES[@]}"; do
        local worktree="${WORKTREES[$i]}"
        local branch="${BRANCHES[$i]}"
        local name="${WORKTREE_NAMES[$i]}"

        print_step "处理: $name"

        if [ ! -d "$worktree" ]; then
            print_error "目录不存在: $worktree"
            has_errors=true
            continue
        fi

        cd "$worktree"

        # 检查是否有未提交的改动
        if ! git diff-index --quiet HEAD -- 2>/dev/null || [ -n "$(git status --porcelain)" ]; then
            print_error "有未提交的改动，请先处理"
            git status --short
            has_errors=true
            continue
        fi

        # 拉取最新改动
        print_info "拉取 $branch 分支..."
        if git pull origin "$branch"; then
            print_success "拉取成功"
        else
            print_error "拉取失败"
            has_errors=true
        fi
    done

    if [ "$has_errors" = true ]; then
        print_error "部分 worktree 同步失败"
        return 1
    else
        print_success "所有 worktree 已更新到最新版本"
    fi
}

# 推送模式：推送本地改动到远程
push_mode() {
    print_header "推送模式：上传本地改动"

    local has_errors=false
    local has_changes=false

    for i in "${!WORKTREES[@]}"; do
        local worktree="${WORKTREES[$i]}"
        local branch="${BRANCHES[$i]}"
        local name="${WORKTREE_NAMES[$i]}"

        print_step "处理: $name"

        if [ ! -d "$worktree" ]; then
            print_error "目录不存在: $worktree"
            has_errors=true
            continue
        fi

        cd "$worktree"

        # 检查是否有未提交的改动
        if ! git diff-index --quiet HEAD -- 2>/dev/null; then
            print_warning "有未暂存的改动"
            git status --short
            read -p "是否提交这些改动？(y/N) " -n 1 -r
            echo
            if [[ $REPLY =~ ^[Yy]$ ]]; then
                git add -A
                read -p "请输入提交信息: " commit_msg
                git commit -m "$commit_msg"
                has_changes=true
            else
                print_info "跳过提交"
                continue
            fi
        fi

        # 检查是否有未推送的提交
        git fetch origin "$branch" 2>/dev/null || true
        local ahead=$(git rev-list --count origin/$branch..HEAD 2>/dev/null || echo "1")

        if [ "$ahead" -gt 0 ]; then
            print_info "推送 $ahead 个提交到 origin/$branch..."
            if git push origin "$branch"; then
                print_success "推送成功"
                has_changes=true

                # 同时推送到 mcp2（如果可用）
                if [ "${MCP2_AVAILABLE}" != "false" ]; then
                    print_info "同步到 mcp2..."
                    git push mcp2 "$branch" 2>/dev/null || print_warning "mcp2 推送失败（已忽略）"
                fi
            else
                print_error "推送失败"
                has_errors=true
            fi
        else
            print_info "没有需要推送的提交"
        fi
    done

    if [ "$has_errors" = true ]; then
        print_error "部分 worktree 推送失败"
        return 1
    elif [ "$has_changes" = true ]; then
        print_success "所有改动已推送到远程"
    else
        print_info "没有需要推送的改动"
    fi
}

# 完整同步模式：先拉取，再推送
sync_mode() {
    print_header "完整同步：拉取 + 推送"

    pull_mode
    echo
    push_mode
}

# 显示帮助信息
show_help() {
    cat << EOF
${GREEN}PathPilot Worktree 同步脚本${NC}

${YELLOW}用法:${NC}
  $0 [命令]

${YELLOW}命令:${NC}
  ${CYAN}pull${NC}      从远程拉取最新改动（上班/到家后使用）
  ${CYAN}push${NC}      推送本地改动到远程（下班前使用）
  ${CYAN}sync${NC}      完整同步（拉取 + 推送）
  ${CYAN}status${NC}    显示所有 worktree 状态
  ${CYAN}help${NC}      显示此帮助信息

${YELLOW}典型使用场景:${NC}
  ${GREEN}下班前（家里）:${NC}
    $0 push

  ${GREEN}到单位后:${NC}
    $0 pull

  ${GREEN}下班前（单位）:${NC}
    $0 push

  ${GREEN}回家后:${NC}
    $0 pull

${YELLOW}注意事项:${NC}
  • 推送前会检查未提交的改动
  • 拉取前会检查工作区是否干净
  • 如有冲突需手动解决

EOF
}

# 主函数
main() {
    local mode="${1:-status}"

    # 检查主目录
    if [ ! -d "$MAIN_DIR" ]; then
        print_error "主项目目录不存在: $MAIN_DIR"
        print_info "请先运行迁移脚本: ~/migrate-to-pathpilot.sh"
        exit 1
    fi

    # mcp2 默认可用
    MCP2_AVAILABLE=true

    case "$mode" in
        pull)
            check_network
            pull_mode
            ;;
        push)
            check_network
            push_mode
            ;;
        sync)
            check_network
            sync_mode
            ;;
        status)
            show_all_status
            ;;
        help|--help|-h)
            show_help
            ;;
        *)
            print_error "未知命令: $mode"
            echo
            show_help
            exit 1
            ;;
    esac
}

# 运行
main "$@"
