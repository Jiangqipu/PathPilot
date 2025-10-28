# LangGraph 1.0 升级与架构优化任务清单

创建时间：2025-10-25  
迭代负责人：Codex CLI

## 总体目标

围绕 LangGraph 1.0 新特性（命令化执行、动态配置、持久化、并行监督、生态工具），重构现有应用的图结构与运行时策略，全面提升 LangGraph 契合度、管线泛化性与 LLM 灵活性，杜绝硬编码和静态映射。

---

## 优先级 P0

### ✅ 任务1：并行子图重构与 Supervisor 编排
- **涉及文件**：`src/langgraph_app.py`、`src/graph/domain_orchestrator.py`、`src/graph/subgraphs/*.py`（新增）
- **目标**：将 Geo / Transit / Hotel / Weather 等域逻辑重构为可复用子图，使用 LangGraph 1.0 的并行调度与 Supervisor 能力，替换当前循环式执行，显著提升并发度与可维护性。
- **风险点**：状态合并与依赖顺序需重新设计，注意避免数据覆盖和死循环。

### ✅ 任务2：命令化工具协议与去硬编码
- **涉及文件**：`src/langgraph_app.py`、`src/tool_runtime_coordinator.py`、`config/tool_commands/*.json`（新增）
- **目标**：采用 LangGraph `Command` / `InputSchema` 描述工具能力，将 `TOOL_ACTION_NAMES` 等文案迁移到配置，确保 LLM 通过结构化 schema 自动生成参数，彻底摆脱硬编码提示。
- **风险点**：工具 schema 变更需兼容现有 MCP 输入，需完善校验与回退策略。

### ✅ 任务3：Checkpoint 3.0 持久化接入
- **涉及文件**：`src/langgraph_app.py`、`src/main.py`、`src/persistence/checkpoint_manager.py`（新增）、`config/checkpoint.json`
- **目标**：集成 `langgraph-checkpoint` 3.0，实现 AgentState / session / progress 的断点续跑、回放与加密存储，保障长任务稳定性。
- **风险点**：自定义对象的序列化与回滚流程需详细测试。

### ✅ 任务9：城市归一化策略统一与别名缓存
- **涉及文件**：`src/tool_runtime_coordinator.py`、`src/langgraph_app.py`
- **目标**：用 LangGraph 1.0 提供的会话态共享能力统一城市归一化逻辑，清理 `_sanitize_city` 旧实现，落地 `normalize_city_value` + alias 缓存，避免硬编码映射。
- **风险点**：需确保历史会话中的城市别名仍能回放，注意 Session Context 写入格式兼容旧数据。

### ✅ 任务10：Tool Runtime 城市归一化单元测试
- **涉及文件**：`tests/test_tool_runtime_resilience.py`、`tests/test_tool_runtime_normalization.py`（新增）
- **目标**：覆盖中文/英文/别名场景，验证 `normalize_city_value` 的缓存、软匹配与 Session 回写逻辑，确保 LangGraph 并行节点共享同一城市上下文。
- **风险点**：测试中需避免重新引入硬编码映射，可通过参数化和伪造 session context 实现。

### ✅ 任务11：并发调度增强（动态优先级）
- **涉及文件**：`src/graph/domain_orchestrator.py`、`config/langgraph_overrides.json`、`tests/test_parallel_domain_orchestrator.py`
- **目标**：结合工具失败率与 Plan Critic 反馈调整并发批次与优先级，并支持 overrides 热更新。
- **风险点**：实时调整需防止任务震荡，注意与现有条件化逻辑兼容。

### ✅ 任务12：城市归一化遥测指标
- **涉及文件**：`src/tool_runtime_coordinator.py`、`src/telemetry.py`、`tests/test_telemetry.py`
- **目标**：写入城市别名时同步遥测事件，并通过 LangGraph SDK 上报命中率/错误分布。
- **风险点**：遥测写入频繁，需控制性能与日志规模。

### ✅ 任务13：Plan Critic 提示与日志优化
- **涉及文件**：`src/langgraph_app.py`、`config/domains.json`、`config/langgraph_overrides.json`、相关测试
- **目标**：引入归一化城市与并发上下文，丰富 Plan Critic 提示并支持热更新开关。
- **风险点**：提示调整可能影响 LLM 行为，需要端到端验证。

### ✅ 任务14：自动化回归脚本
- **涉及文件**：`scripts/eval_langgraph.py`（或新增脚本）、CI/测试配置
- **目标**：解析 AGENTS.md 的五个标准问题，形成自动断言并纳入本地/CI 流程。
- **风险点**：外部 MCP 返回波动需引入录制或容错机制。

---

## 优先级 P1

### ✅ 任务4：Plan Critic 子图与 LLM 自适应调度
- **涉及文件**：`src/graph/critics/plan_critic.py`（新增）、`src/langgraph_app.py`
- **目标**：构建 Plan Critic 子图，依据执行轨迹自动调整计划优先级与并发批次，充分利用 `parallel_bundle` 与 `with_config` 提供的反馈，强化 LLM 主动纠偏能力。
- **最新进展**：抽离 PlanCritic 评估为独立节点，重构 `subgraph_orchestrator` 输出，使并发调度与计划排序在图层中完成，恢复与 LangGraph 1.0 节点化设计的一致性。
- **风险点**：增加 LLM 回合可能延长响应时间，需要设定超时与切换门限。

### ✅ 任务5：LangGraph Studio / SDK 遥测集成
- **涉及文件**：`src/progress_reporter.py`、`src/telemetry.py`、`config/langgraph_sdk.json`（新增）
- **目标**：接入官方 SDK 与 Studio，将阶段事件、并发指标、Plan Critic 结果推送到可视化平台，支持 AGENTS.md 中的三维评分与并发度评估。
- **目前进度**：完成 `TelemetryRecorder` SDK 模式，支持 `mode=store` 通过 LangGraph SDK `store.put_item` 上传事件，并扩展配置项（namespace/index/environment）。本地仍保留 `http` fallback。
- **风险点**：需处理网络访问限制与数据脱敏。
- **下一步**：规划指标字段（plan_critic 并发调整、工具批次耗时）并补充 SDK 上传脚手架。

### ✅ 任务6：配置中心热加载
- **涉及文件**：`src/config/config_loader.py`（新增）、`config/langgraph_overrides.json`
- **目标**：统一管理递归深度、并发上限、工具别名、模型策略等参数，支持运行期间热更新，进一步降低硬编码风险。
- **风险点**：配置刷新需原子化，避免图运行时读到不一致状态。
- **目前进度**：`ConfigLoader` 已支持 LangGraphApp 运行期刷新；本次扩展包含 `execution.plan_critic_enabled`、`plan_critic.max_parallel_ceiling/priority_boost/llm_temperature` 等参数，Plan Critic 可动态启停与调节，并发上限仍可实时更新。

---

## 优先级 P2

### 任务7：自动化评估与回归脚本
- **涉及文件**：`scripts/eval_langgraph.py`（新增）、`tests/test_end_to_end.py`
- **目标**：结合 LangGraph CLI/Studio 构建自动化测试，覆盖并发效率、Plan Critic 成效、Checkpoint 恢复等指标，形成持续交付保障。
- **风险点**：外部 MCP 依赖需提供 Mock 或回放数据。
- **目前进度**：已实现 CLI 版 `scripts/eval_langgraph.py`，支持 `--top/--output/--json` 输出工具指标与 Plan Critic 并发信息，待对接端到端脚本。

### ✅ 任务8：模型策略可视化与多模型路由
- **涉及文件**：`src/model_policy.py`、`config/model_strategy.json`
- **目标**：记录并可视化模型切换逻辑，结合命令化提示与状态上下文，进一步发挥 LLM 灵活性。
- **目前进度**：`model_policy` 支持规则驱动的模型选择、热加载覆盖以及遥测记录（新增 `model_decisions` 事件），`model_selection_node` 会在切换时产生日志提醒。
- **风险点**：需协调模型成本与响应时延。

---

## 进度记录
- [x] 任务1
- [x] 任务2
- [x] 任务3
- [x] 任务4 - 完成时间：2025-10-28 14:26
  - 实际修改：拆分 Plan Critic 节点，复用新子图对计划并发与优先级做后置调优，保持遥测与进度日志一致。
  - 遇到的问题：需同步更新 `subgraph_orchestrator` 的返回结构以避免重复写入会话态。
- [x] 任务5
- [x] 任务6
- [x] 任务7
- [x] 任务8
- [x] 任务9 - 完成时间：2025-10-27
  - 实际修改：统一 `normalize_city_value` 别名缓存并接入会话态共享
  - 遇到的问题：兼容旧 session 别名格式需额外迁移逻辑
- [x] 任务10 - 完成时间：2025-10-27
  - 实际修改：新增城市归一化单元测试，覆盖多语言及别名回写
  - 遇到的问题：需避免硬编码测试数据，改为参数化生成
- [x] 任务11 - 完成时间：2025-10-27
  - 实际修改：并发调度增强，结合 Plan Critic 反馈动态调整批次
  - 遇到的问题：调度策略与 overrides 热加载需校验冲突场景
- [x] 任务12 - 完成时间：2025-10-28 08:41
  - 实际修改：新增城市归一化遥测记录与 SDK 事件上报，补充历史截断
  - 遇到的问题：控制高频别名写入，确保重复回写不会产生噪声
- [x] 任务13 - 完成时间：2025-10-28 09:05
  - 实际修改：Plan Critic 引入城市归一化与并发上下文提示，增加上下文日志与配置化 system_prompt
  - 遇到的问题：需同步更新覆盖逻辑及测试，确保 session 并发基线与提示热更新兼容
- [x] 任务14 - 完成时间：2025-10-28 13:42
  - 实际修改：新增 `scripts/run_e2e_suite.py` 自动执行 AGENTS 标准场景并断言关键输出与 Token 统计
  - 遇到的问题：真实 MCP 响应耗时较长，整套用例执行约 4 分钟

---

> 本清单随迭代持续更新。如任务优先级或内容有调整，请在下一次提交前同步维护。
