# 单位电脑初始化指南 🏢

**目标**：明天在单位电脑上快速配置 PathPilot 项目

---

## 📋 前提条件

在开始之前，确认：
- [x] 单位电脑已配置 GitHub SSH 密钥
- [x] 可以访问 GitHub 仓库 `git@github.com:realyn/PathPilot.git`
- [x] （可选）可以 SSH 连接到 mcp2 服务器

---

## 🚀 快速开始（推荐方式）

### 方式 1：从 GitHub 下载脚本（最简单）✅

```bash
# 1. 下载初始化脚本
curl -o ~/setup-office-computer.sh https://raw.githubusercontent.com/realyn/PathPilot/main/scripts/setup-office-computer.sh

# 2. 运行脚本
bash ~/setup-office-computer.sh
```

**就这么简单！** 脚本会自动完成所有配置。

---

### 方式 2：手动克隆后运行脚本

如果上面的方式无法访问 raw.githubusercontent.com：

```bash
# 1. 手动克隆项目
mkdir -p ~/projects
git clone git@github.com:realyn/PathPilot.git ~/projects/pathpilot-temp

# 2. 运行脚本
bash ~/projects/pathpilot-temp/scripts/setup-office-computer.sh

# 3. 清理临时目录
rm -rf ~/projects/pathpilot-temp
```

---

## 📝 脚本执行流程

脚本会自动完成以下步骤：

1. **检测旧目录** ✅
   - 检查是否存在 `~/Projects/PathPilot`（旧路径）
   - 询问是否删除（建议删除）

2. **检查网络连接** 🌐
   - 测试 GitHub 连接
   - 测试 mcp2 服务器连接（可选）

3. **克隆项目** 📦
   - 从 GitHub 克隆最新代码到 `~/projects/pathpilot/main`
   - 验证所有分支（main, pp-cdx, pp-cc）

4. **创建 worktree** 🔀
   - 创建 `~/projects/pathpilot/pp-cdx`（Codex 开发）
   - 创建 `~/projects/pathpilot/pp-cc`（Claude Code 开发）

5. **配置 Python 环境** 🐍
   - 创建共享虚拟环境 `~/projects/pathpilot/venv`
   - 安装项目依赖（从 requirements.txt）

6. **配置同步脚本** 🔄
   - 创建 `~/sync-worktrees.sh` 符号链接
   - 配置 Git 用户信息（如需要）

7. **测试环境** ✨
   - 验证 Python 版本
   - 测试代码同步功能

---

## ⚠️ 重要提示

### 关于旧目录

如果单位电脑存在旧的 `~/Projects/PathPilot` 目录：

**建议：删除旧目录** ✅
- 旧目录使用的是过时的路径结构
- iCloud 上的文件可能不是最新的
- 删除后从 GitHub 克隆可以获得最新代码

**不删除的风险**：
- 可能使用过时的代码
- 路径不一致导致混乱
- 与其他电脑同步困难

### 关于 mcp2 配置

脚本会询问是否配置 mcp2 远程仓库：

- **能连接 mcp2**：建议配置，可以双重备份
- **不能连接**：跳过即可，不影响使用

---

## ✅ 初始化完成后

### 验证安装

```bash
# 1. 检查目录结构
ls -la ~/projects/pathpilot/

# 应该看到：
# main/      - 主分支
# pp-cdx/    - Codex 开发分支
# pp-cc/     - Claude Code 开发分支
# venv/      - 共享虚拟环境
# scripts/   - 管理脚本

# 2. 检查 worktree
cd ~/projects/pathpilot/main
git worktree list

# 应该看到三个 worktree

# 3. 检查 Python 环境
../venv/bin/python --version

# 应该看到 Python 3.x

# 4. 测试同步脚本
~/sync-worktrees.sh status
```

### 开始工作

**使用 Codex 开发**：
```bash
cd ~/projects/pathpilot/pp-cdx
source ../venv/bin/activate
python src/main.py
```

**使用 Claude Code 开发**：
```bash
cd ~/projects/pathpilot/pp-cc
source ../venv/bin/activate
python src/main.py
```

---

## 📚 日常使用

### 每天开始工作前

```bash
# 拉取最新代码
~/sync-worktrees.sh pull
```

### 每天结束工作后

```bash
# 检查状态
~/sync-worktrees.sh status

# 推送改动
~/sync-worktrees.sh push
```

---

## 🆘 遇到问题？

### 问题 1：GitHub SSH 连接失败

**错误**：`Permission denied (publickey)`

**解决**：
```bash
# 检查 SSH 密钥
ls -la ~/.ssh/

# 如果没有密钥，生成新密钥
ssh-keygen -t ed25519 -C "your_email@example.com"

# 添加到 GitHub
cat ~/.ssh/id_ed25519.pub
# 复制输出，添加到 GitHub Settings > SSH Keys
```

### 问题 2：Python 版本不对

**错误**：找不到 Python 3.12

**解决**：
```bash
# 使用系统 Python 3
# 脚本会自动检测并使用可用的 Python 版本
python3 --version

# 如果需要安装 Python 3.12
brew install python@3.12  # macOS
```

### 问题 3：依赖安装失败

**解决**：
```bash
# 手动安装依赖
cd ~/projects/pathpilot/main
../venv/bin/pip install --upgrade pip
../venv/bin/pip install -r requirements.txt
```

### 问题 4：worktree 创建失败

**解决**：
```bash
# 清理并重新创建
cd ~/projects/pathpilot/main
git worktree remove ../pp-cdx
git worktree remove ../pp-cc
git worktree add ../pp-cdx pp-cdx
git worktree add ../pp-cc pp-cc
```

---

## 📖 更多信息

详细文档请参考：
- `~/projects/pathpilot/scripts/README.md` - 脚本详细说明
- `~/projects/pathpilot/main/AGENTS.md` - 项目开发规范
- `~/projects/pathpilot/pp-cdx/AGENTS.md` - Codex 开发说明
- `~/projects/pathpilot/pp-cc/AGENTS.md` - Claude Code 开发说明

---

## 🎯 明天的行动清单

- [ ] 运行 `setup-office-computer.sh`
- [ ] 验证环境配置
- [ ] 拉取最新代码 `~/sync-worktrees.sh pull`
- [ ] 开始工作
- [ ] 工作结束后推送 `~/sync-worktrees.sh push`

---

**祝工作顺利！** 🎉

如有任何问题，请参考本指南或查看 scripts/README.md。
