# LangGraph 最新版本特性与 PathPilot 升级要点

更新时间：2025-10-27  
参考版本：LangGraph `1.0.1`（当前项目锁定版本），对比旧版 `0.6.x`

## 1. LangGraph 1.0 关键特性速览

1. **Command / InputSchema 命令化接口**  
   - 官方提供结构化工具协议，支持参数校验、类型约束与自动补全。  
   - LLM 可直接阅读 schema 生成参数，摆脱 `prompt + 硬编码` 组合拳。

2. **Supervisor 并发调度**  
   - 子图（Subgraph）可在同一轮内并行执行，动态调整最大并发度。  
   - 支持按领域拆分（Geo / Transit / Tickets / Hotel 等），辅以优先级和失败重试策略。

3. **Checkpoint 3.0**  
   - 提供异步 Saver（SQLite / Postgres），支持会话状态回放、断点续跑、加密存储。  
   - 官方 API 简化了状态序列化与恢复流程。

4. **Config Overrides 热加载**  
   - 允许运行时更新阶段标签、并行上限、策略阈值等关键参数。  
   - 配合 `ConfigLoader` 可实现毫秒级刷新，无需重启进程。

5. **Telemetry / SDK 集成**  
   - 内置事件上报协议（工具调用、计划审校、并发批次等）。  
   - 与 LangGraph Studio 打通后，可视化每轮执行轨迹与性能指标。

6. **Plan Critic & Parallel Bundle 支持**  
   - 通过 `parallel_bundle` 在一次调用中并行完成主任务 + 验证任务。  
   - Plan Critic 子图可审校执行计划，动态调整优先级和并发批次。

7. **可组合的子图生态**  
   - `StateGraph` 子图可以注册、复用、组合，形成领域级积木。  
   - 支持嵌套 Supervisor，让复杂任务按领域模块化裁剪。

## 2. 与 LangGraph 0.6 的核心差异

| 能力维度 | 0.6 版本现状 | 1.0 优势 | 对 PathPilot 的意义 |
| --- | --- | --- | --- |
| 工具协议 | 以 prompt + 手写映射为主 | Command/InputSchema 原生支持 | 彻底去硬编码，LLM 能基于 schema 自主决策 |
| 并发模型 | 手工 `asyncio` 控制 | Supervisor + 子图自动并发 | 并行执行 Geo/Transit/Hotel，显著压缩耗时 |
| 持久化 | 实验性、需自己封装 | Checkpoint 3.0 官方方案 | 长流程（行程规划）可断点续跑、回放 |
| 配置管理 | 启动时加载静态配置 | Overrides 热加载 | 运行中调整并发阈值、模型策略、Plan Critic 权重 |
| 遥测 | 仅日志或自建上报 | SDK + Studio 集成 | 数据看板化，支撑 AGENTS.md 的指标体系 |
| 调度策略 | 线性链式或比较器模式 | Plan Critic、Parallel Bundle | 自动重排计划、并行验证、减少失败重试 |
| 生态扩展 | 子图能力弱 | 子图注册 + Supervisor | 可扩展更多领域（天气、门票、住宿）且保持复用 |

## 3. PathPilot 当前落地情况

| 1.0 特性 | 当前实现 | 待强化点 |
| --- | --- | --- |
| Command / InputSchema | ✅ `tool_runtime_coordinator` 解析 `config/tool_commands/*.json`，LLM 直接消费 schema | 持续完善 schema（参数范围、示例），减少回退 prompt |
| Supervisor 并发 | ✅ `ParallelDomainOrchestrator` 并行调度 Geo / Transit / Tickets / Hotel 子图 | Transit 子图触发条件需补充（目前部分场景仍由计划直接拉起） |
| Checkpoint 3.0 | ✅ `CheckpointManager` 封装 SQLite Saver，支持中断恢复 | 建议新增恢复路径回放与敏感字段脱敏策略 |
| Config 热加载 | ✅ `ConfigLoader` + `langgraph_overrides.json` 支持 runtime 更新 | 将并发上限、Plan Critic 权重、detail top_n 等参数全面接入 |
| Telemetry | ✅ `logs/telemetry.json` 记录工具调用指标 | 下一步对接 LangGraph SDK，上报 plan_critic / concurrency 指标 |
| Plan Critic | ✅ 子图审校优先级、失败任务提升/延后 | 丰富审校策略：结合工具成功率、并发耗时自适应调整 |
| Subgraph 体系 | ✅ Geo / Transit / Hotel 等模块化执行 | 增补 Weather / Tickets 子图的互斥条件与缓存复用能力 |

## 4. 优化方向与可行动任务

1. **Transit 子图触发条件补齐**  
   - 目前部分跨城公交由 LLM 计划直接触发，未经过 `build_transit_task`。  
   - 行动：扩展 `_should_run_subgraph` 判定逻辑，结合 `analysis.features` 和 `plan` 的失败结果重试策略。

2. **跨城提示统一入口**  
   - 新增的跨城守卫已经在 `LangGraphApp._execute_single_tool` 注入 `transit_notes`，需要汇总到最终答案。  
   - 行动：补充日志说明，并在 `docs/优化说明.md` 增加使用指引。

3. **Detail 批量去重与缓存一致性**  
   - `PlanManager` 引入参数归一化（`id`/`poiId`/`poiid`），避免 detail 计划重复。  
   - 行动：记录 canonical 化策略，复核其他工具是否存在别名问题。

4. **Telemetry → Studio**  
   - 结合 `scripts/eval_langgraph.py` 输出的并发指标，对接 SDK，生成可视化仪表盘。  
   - 行动：落地上传管线与匿名化处理，满足 AGENTS.md 中的三维评分闭环。

5. **LangGraph 生态升级路线图**  
   - 0.6 → 1.0 已完成；建议跟进即将发布的 1.1（预计包含 Inspector、Streaming Plan Critic 等）。  
   - 行动：建立版本监控机制（每周检查 `pip index versions langgraph`），评估是否需要小版本升级。

## 5. 结论

- PathPilot 已全面切换至 LangGraph 1.0.1，核心能力（命令化、并发、Checkpoint、热配置）均已落地。  
- 重点优化围绕“跨城守卫提示一致化”“PlanManager 参数归一化”“自治调度补强”。  
- 下一轮工作应聚焦：
  1. Transit 子图补齐触发条件与失败收敛策略；
  2. 遥测接入官方 SDK，形成可视化指标闭环；
  3. 扩展 Command Schema，减少 LLM 提示内的硬编码残留。

> 若需对比更详尽的架构迁移，请参考 `docs/langgraph_1_0_design.md` 及 `docs/performance_comparison.md`。
