# PathPilot 项目管理脚本

本目录包含 PathPilot 项目的管理和部署脚本。

## 📁 脚本说明

### 1. sync-worktrees.sh - 日常同步脚本 ⭐

**用途**：日常开发时同步三个 worktree 的代码

**使用场景**：
- 每天开始工作前拉取最新代码
- 工作结束后推送改动
- 检查工作区状态

**使用方法**：
```bash
# 推荐：在 HOME 创建符号链接
ln -sf ~/projects/pathpilot/scripts/sync-worktrees.sh ~/sync-worktrees.sh

# 查看状态
~/sync-worktrees.sh status

# 拉取更新
~/sync-worktrees.sh pull

# 推送改动
~/sync-worktrees.sh push

# 完整同步（先拉取后推送）
~/sync-worktrees.sh sync
```

**特点**：
- 自动同步 main、pp-cdx、pp-cc 三个分支
- 同时推送到 GitHub (origin) 和 mcp2 服务器
- 彩色输出，清晰显示同步状态

---

### 2. setup-office-computer.sh - 单位电脑初始化脚本 🏢

**用途**：在单位电脑上首次部署项目环境

**使用时机**：
- 第一次在单位电脑设置项目
- 重装系统后重新配置
- 需要清理旧环境重新开始

**使用方法**：
```bash
# 下载脚本（从 GitHub 或家里电脑复制）
curl -O https://raw.githubusercontent.com/realyn/PathPilot/main/scripts/setup-office-computer.sh
# 或
scp 家里电脑:~/projects/pathpilot/scripts/setup-office-computer.sh ~/

# 运行脚本
bash ~/setup-office-computer.sh
```

**功能**：
1. 检测并清理旧的项目目录（包括 ~/Projects/PathPilot）
2. 从 GitHub 克隆最新代码到 ~/projects/pathpilot
3. 创建 pp-cdx 和 pp-cc worktree
4. 创建共享的 Python 虚拟环境
5. 安装项目依赖
6. 配置同步脚本
7. 配置 Git 用户信息
8. 测试环境

**注意事项**：
- 会删除旧的 ~/Projects/PathPilot 目录（需确认）
- 需要 GitHub SSH 密钥配置
- 可选择是否配置 mcp2 远程仓库

---

### 3. setup-mcp2-server.sh - mcp2 服务器初始化脚本 🖥️

**用途**：在 mcp2 服务器上配置可执行的项目环境

**使用时机**：
- 第一次在 mcp2 上部署项目
- mcp2 服务器重装后重新配置

**使用方法**：
```bash
# 在本地电脑运行（会通过 SSH 操作 mcp2）
~/projects/pathpilot/scripts/setup-mcp2-server.sh
```

**功能**：
1. 检查 mcp2 的 SSH 连接和 Python 环境
2. 克隆项目到 mcp2:~/projects/pathpilot
3. 创建 main、pp-cdx、pp-cc worktree
4. 创建共享的 Python 虚拟环境
5. 安装项目依赖
6. 创建便捷运行脚本（run-main.sh, run-cdx.sh, run-cc.sh）
7. 创建配置文件模板（.env）

**mcp2 上的项目结构**：
```
~/projects/pathpilot/
├── venv/          # 共享虚拟环境
├── main/          # main 分支
├── pp-cdx/        # pp-cdx 分支
├── pp-cc/         # pp-cc 分支
├── run-main.sh    # 运行脚本
├── run-cdx.sh
└── run-cc.sh
```

---

### 4. migrate-to-pathpilot.sh - 迁移脚本（已完成）✅

**用途**：从 iCloud 迁移到 Git worktree 结构（一次性脚本）

**状态**：已在家里电脑完成迁移，无需再次运行

**功能**：
1. 将原 iCloud 上的三个独立项目合并为 Git worktree 结构
2. 创建 GitHub 远程仓库
3. 配置三个分支：main、pp-cdx、pp-cc
4. 创建共享虚拟环境

**历史意义**：
- 记录了项目从 iCloud 到 Git 的迁移过程
- 作为参考，了解当前项目结构的来源

---

## 🔄 典型工作流程

### 家里电脑每日工作流

**早上开始工作**：
```bash
~/sync-worktrees.sh pull      # 拉取最新代码
cd ~/projects/pathpilot/pp-cdx
source ../venv/bin/activate
python src/main.py
```

**晚上结束工作**：
```bash
~/sync-worktrees.sh status    # 检查状态
~/sync-worktrees.sh push      # 推送改动
```

### 单位电脑每日工作流

**早上开始工作**：
```bash
~/sync-worktrees.sh pull      # 拉取在家的改动
cd ~/projects/pathpilot/pp-cc
source ../venv/bin/activate
python src/main.py
```

**晚上结束工作**：
```bash
~/sync-worktrees.sh push      # 推送改动
```

### mcp2 服务器运行

**SSH 登录**：
```bash
ssh mcp2
```

**运行项目**：
```bash
# 方式 1: 使用便捷脚本
~/projects/pathpilot/run-cdx.sh src/main.py

# 方式 2: 激活环境后运行
cd ~/projects/pathpilot/pp-cdx
source ../venv/bin/activate
python src/main.py

# 方式 3: 直接使用 venv
cd ~/projects/pathpilot/pp-cdx
../venv/bin/python src/main.py
```

**同步代码**：
```bash
cd ~/projects/pathpilot/main
git pull origin main
cd ~/projects/pathpilot/pp-cdx
git pull origin pp-cdx
```

---

## 🏗️ 项目目录结构

```
~/projects/pathpilot/
├── main/              # main 分支 - 主 worktree
│   ├── .git/         # Git 仓库（真实目录）
│   ├── src/
│   ├── AGENTS.md
│   └── ...
├── pp-cdx/           # pp-cdx 分支 - Codex 开发
│   ├── .git          # Git worktree 链接
│   ├── src/
│   ├── AGENTS.md
│   └── ...
├── pp-cc/            # pp-cc 分支 - Claude Code 开发
│   ├── .git          # Git worktree 链接
│   ├── src/
│   ├── AGENTS.md
│   └── ...
├── venv/             # 共享 Python 虚拟环境
│   ├── bin/
│   ├── lib/
│   └── ...
└── scripts/          # 管理脚本（本目录）
    ├── sync-worktrees.sh
    ├── setup-office-computer.sh
    ├── setup-mcp2-server.sh
    ├── migrate-to-pathpilot.sh
    └── README.md
```

---

## ⚙️ 远程仓库配置

### 家里电脑 / 单位电脑

```bash
cd ~/projects/pathpilot/main
git remote -v
```

输出：
```
origin  git@github.com:realyn/PathPilot.git (fetch)
origin  git@github.com:realyn/PathPilot.git (push)
mcp2    mcp2:~/pathpilot.git (fetch)
mcp2    mcp2:~/pathpilot.git (push)
```

### mcp2 服务器

mcp2 上通常只配置 origin（GitHub），不需要自己的裸仓库。

---

## 🆘 常见问题

### Q1: 如何在单位电脑首次配置？

**A**: 使用 `setup-office-computer.sh`：
```bash
# 下载脚本
curl -O https://raw.githubusercontent.com/realyn/PathPilot/main/scripts/setup-office-computer.sh

# 运行
bash setup-office-computer.sh
```

### Q2: 如何确保单位电脑和家里电脑代码同步？

**A**: 每天使用 sync-worktrees.sh：
- 开始工作前：`~/sync-worktrees.sh pull`
- 结束工作后：`~/sync-worktrees.sh push`

### Q3: 如果 mcp2 服务器需要重新配置？

**A**: 运行 `setup-mcp2-server.sh`：
```bash
~/projects/pathpilot/scripts/setup-mcp2-server.sh
```

### Q4: 如何添加新的项目依赖？

**A**: 在共享 venv 中安装：
```bash
cd ~/projects/pathpilot/main
../venv/bin/pip install 新包名
../venv/bin/pip freeze > requirements.txt
git add requirements.txt
git commit -m "依赖: 添加新包"
~/sync-worktrees.sh push
```

### Q5: 旧的 ~/Projects/PathPilot 目录怎么办？

**A**: `setup-office-computer.sh` 会自动检测并清理。手动清理：
```bash
rm -rf ~/Projects/PathPilot
rm -rf ~/Projects  # 如果目录为空
```

---

## 📝 维护说明

### 脚本更新流程

当脚本需要更新时：

1. 在 `~/projects/pathpilot/scripts/` 中修改脚本
2. 提交到 Git：
   ```bash
   cd ~/projects/pathpilot/main
   git add scripts/
   git commit -m "脚本: 更新 XXX 功能"
   ~/sync-worktrees.sh push
   ```
3. 单位电脑同步：
   ```bash
   ~/sync-worktrees.sh pull
   # 如果有符号链接，会自动更新
   ```

### 创建符号链接（推荐）

为了方便使用，建议在 HOME 创建符号链接：

```bash
ln -sf ~/projects/pathpilot/scripts/sync-worktrees.sh ~/sync-worktrees.sh
```

这样可以直接使用 `~/sync-worktrees.sh` 而不用记住完整路径。

---

## 🎯 最佳实践

1. **每天开始工作前先拉取**：避免代码冲突
2. **每天结束工作后推送**：保持代码同步
3. **使用 status 检查状态**：推送前确认改动
4. **定期更新脚本**：保持最新功能
5. **遇到问题先看 README**：大部分问题都有解答

---

## 📧 联系方式

如有问题，请查看：
- AGENTS.md - 项目开发规范
- GitHub Issues - 问题追踪

---

**最后更新**: 2025-10-19
**版本**: 1.0
**作者**: Claude Code
