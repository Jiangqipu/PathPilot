#!/bin/bash

# PathPilot 项目 mcp2 服务器初始化脚本
# 功能：在 mcp2 上创建可执行的项目环境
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

# 配置
MCP2_HOST="mcp2"
MCP2_BASE_DIR="projects/pathpilot"
MCP2_MAIN_DIR="${MCP2_BASE_DIR}/main"
GITHUB_REPO="git@github.com:realyn/PathPilot.git"

# 检查 SSH 连接
check_ssh_connection() {
    print_step "检查 mcp2 服务器连接"

    if ssh -o ConnectTimeout=5 ${MCP2_HOST} "exit" 2>/dev/null; then
        print_success "mcp2 连接正常"
    else
        print_error "无法连接到 mcp2 服务器"
        exit 1
    fi
}

# 检查 Python 环境
check_python_env() {
    print_step "检查 mcp2 上的 Python 环境"

    PYTHON_VERSION=$(ssh ${MCP2_HOST} "python3 --version 2>&1" || echo "未安装")

    if [[ "$PYTHON_VERSION" == *"Python 3"* ]]; then
        print_success "Python 环境: $PYTHON_VERSION"
    else
        print_error "mcp2 上未安装 Python 3"
        exit 1
    fi
}

# 检查现有项目
check_existing_project() {
    print_step "检查现有项目"

    if ssh ${MCP2_HOST} "[ -d ~/${MCP2_BASE_DIR} ]"; then
        print_warning "mcp2 上已存在 ${MCP2_BASE_DIR} 目录"
        read -p "是否删除并重新创建？(y/N) " -n 1 -r
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            ssh ${MCP2_HOST} "rm -rf ~/${MCP2_BASE_DIR}"
            print_info "已删除旧目录"
        else
            print_info "保留现有目录，退出"
            exit 0
        fi
    fi

    print_success "检查完成"
}

# 克隆项目到 mcp2
clone_project_to_mcp2() {
    print_step "克隆项目到 mcp2"

    print_info "从 GitHub 克隆到 mcp2..."
    ssh ${MCP2_HOST} "mkdir -p ${MCP2_BASE_DIR} && git clone ${GITHUB_REPO} ${MCP2_MAIN_DIR}"

    print_success "项目克隆完成"
}

# 创建 worktree
create_worktrees_on_mcp2() {
    print_step "在 mcp2 上创建 worktree"

    print_info "创建 pp-cdx worktree..."
    ssh ${MCP2_HOST} "cd ${MCP2_MAIN_DIR} && git worktree add ../${MCP2_BASE_DIR}/pp-cdx pp-cdx"

    print_info "创建 pp-cc worktree..."
    ssh ${MCP2_HOST} "cd ${MCP2_MAIN_DIR} && git worktree add ../${MCP2_BASE_DIR}/pp-cc pp-cc"

    print_success "Worktree 创建完成"
}

# 创建共享的 venv
create_shared_venv() {
    print_step "创建共享的 Python 虚拟环境"

    print_info "在 ${MCP2_BASE_DIR} 目录创建 venv..."
    ssh ${MCP2_HOST} "cd ${MCP2_BASE_DIR} && python3 -m venv venv"

    print_success "虚拟环境创建完成"
}

# 安装依赖
install_dependencies() {
    print_step "安装项目依赖"

    print_info "检查 requirements.txt..."

    # 从 main 分支安装依赖
    ssh ${MCP2_HOST} << 'ENDSSH'
cd ~/projects/pathpilot/main

if [ -f "requirements.txt" ]; then
    echo "找到 requirements.txt，开始安装..."
    ../venv/bin/pip install --upgrade pip
    ../venv/bin/pip install -r requirements.txt
else
    echo "警告: 未找到 requirements.txt"
fi
ENDSSH

    print_success "依赖安装完成"
}

# 创建配置文件模板
create_config_template() {
    print_step "创建配置文件"

    print_info "复制环境变量模板..."

    ssh ${MCP2_HOST} << 'ENDSSH'
cd ~/projects/pathpilot/main

# 如果存在 .env.example，复制为 .env
if [ -f ".env.example" ]; then
    if [ ! -f ".env" ]; then
        cp .env.example .env
        echo "已创建 .env 文件（从 .env.example）"
    fi
fi

# 同样处理其他 worktree
cd ~/projects/pathpilot/pp-cdx
if [ -f ".env.example" ]; then
    if [ ! -f ".env" ]; then
        cp .env.example .env
        echo "pp-cdx: 已创建 .env 文件"
    fi
fi

cd ~/projects/pathpilot/pp-cc
if [ -f ".env.example" ]; then
    if [ ! -f ".env" ]; then
        cp .env.example .env
        echo "pp-cc: 已创建 .env 文件"
    fi
fi
ENDSSH

    print_success "配置文件创建完成"
}

# 测试项目运行
test_project() {
    print_step "测试项目环境"

    print_info "验证 Python 环境..."
    ssh ${MCP2_HOST} "cd ${MCP2_MAIN_DIR} && ../venv/bin/python --version"

    print_info "检查已安装的包..."
    ssh ${MCP2_HOST} "cd ${MCP2_MAIN_DIR} && ../venv/bin/pip list | head -10"

    print_success "环境验证完成"
}

# 显示项目结构
show_project_structure() {
    print_step "mcp2 项目结构"

    ssh ${MCP2_HOST} "cd ${MCP2_BASE_DIR} && pwd && ls -la"

    print_info "Worktree 列表:"
    ssh ${MCP2_HOST} "cd ${MCP2_MAIN_DIR} && git worktree list"
}

# 创建运行脚本
create_run_scripts() {
    print_step "创建便捷运行脚本"

    ssh ${MCP2_HOST} << 'ENDSSH'
# 创建 main 分支运行脚本
cat > ~/projects/pathpilot/run-main.sh << 'EOF'
#!/bin/bash
cd ~/projects/pathpilot/main
../venv/bin/python "$@"
EOF
chmod +x ~/projects/pathpilot/run-main.sh

# 创建 pp-cdx 运行脚本
cat > ~/projects/pathpilot/run-cdx.sh << 'EOF'
#!/bin/bash
cd ~/projects/pathpilot/pp-cdx
../venv/bin/python "$@"
EOF
chmod +x ~/projects/pathpilot/run-cdx.sh

# 创建 pp-cc 运行脚本
cat > ~/projects/pathpilot/run-cc.sh << 'EOF'
#!/bin/bash
cd ~/projects/pathpilot/pp-cc
../venv/bin/python "$@"
EOF
chmod +x ~/projects/pathpilot/run-cc.sh

echo "运行脚本已创建"
ENDSSH

    print_success "运行脚本创建完成"
}

# 显示使用说明
show_usage() {
    print_header "mcp2 服务器配置完成！"

    echo -e "${GREEN}项目结构：${NC}"
    echo "  ~/projects/pathpilot/"
    echo "    ├── venv/          # 共享的 Python 虚拟环境"
    echo "    ├── main/          # main 分支"
    echo "    ├── pp-cdx/        # pp-cdx 分支"
    echo "    ├── pp-cc/         # pp-cc 分支"
    echo "    ├── run-main.sh    # main 分支运行脚本"
    echo "    ├── run-cdx.sh     # pp-cdx 运行脚本"
    echo "    └── run-cc.sh      # pp-cc 运行脚本"
    echo

    echo -e "${GREEN}如何使用：${NC}"
    echo
    echo -e "${YELLOW}1. SSH 登录到 mcp2：${NC}"
    echo "   ssh mcp2"
    echo
    echo -e "${YELLOW}2. 运行项目（三种方式）：${NC}"
    echo
    echo "   ${CYAN}# 方式 1: 使用便捷脚本${NC}"
    echo "   ~/projects/pathpilot/run-cdx.sh debug_main.py"
    echo "   ~/projects/pathpilot/run-cc.sh debug_main.py"
    echo "   ~/projects/pathpilot/run-main.sh your_script.py"
    echo
    echo "   ${CYAN}# 方式 2: 激活虚拟环境后运行${NC}"
    echo "   cd ~/projects/pathpilot/pp-cdx"
    echo "   source ../venv/bin/activate"
    echo "   python debug_main.py"
    echo
    echo "   ${CYAN}# 方式 3: 直接使用 venv 中的 python${NC}"
    echo "   cd ~/projects/pathpilot/pp-cdx"
    echo "   ../venv/bin/python debug_main.py"
    echo

    echo -e "${YELLOW}3. 同步代码：${NC}"
    echo "   cd ~/projects/pathpilot/main"
    echo "   git pull origin main       # 拉取 main 分支"
    echo "   cd ~/projects/pathpilot/pp-cdx"
    echo "   git pull origin pp-cdx     # 拉取 pp-cdx 分支"
    echo

    echo -e "${YELLOW}4. 安装新依赖：${NC}"
    echo "   ~/projects/pathpilot/venv/bin/pip install 包名"
    echo

    echo -e "${CYAN}═══════════════════════════════════════════════════════════${NC}"
}

# 主函数
main() {
    print_header "PathPilot 项目 mcp2 服务器初始化"

    echo -e "${YELLOW}此脚本将在 mcp2 上：${NC}"
    echo "  1. 克隆 PathPilot 项目"
    echo "  2. 创建 worktree (main, pp-cdx, pp-cc)"
    echo "  3. 创建共享的 Python 虚拟环境"
    echo "  4. 安装项目依赖"
    echo "  5. 创建便捷运行脚本"
    echo

    read -p "确认开始初始化？(y/N) " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        print_info "已取消"
        exit 0
    fi

    check_ssh_connection
    check_python_env
    check_existing_project
    clone_project_to_mcp2
    create_worktrees_on_mcp2
    create_shared_venv
    install_dependencies
    create_config_template
    create_run_scripts
    test_project
    show_project_structure
    show_usage
}

# 运行主函数
main "$@"
