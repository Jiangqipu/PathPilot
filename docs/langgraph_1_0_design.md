# LangGraph 1.0 架构重构设计

更新时间：2025-10-25  
作者：Codex CLI

## 1. 设计目标

- 充分利用 LangGraph 1.0 命令化执行、并行 Supervisor、动态配置与 Checkpoint 能力。  
- 将现有串行循环逻辑改造为子图驱动的图状编排，提高并发效率与可维护性。  
- 消除硬编码和预置映射，使 LLM 能基于结构化 schema 自适应决策。  
- 为长流程提供断点恢复与可视化观测能力，支撑 AGENTS.md 中的三维指标评估。

## 1.1 LangGraph 0.6 vs 1.0 能力矩阵

| 能力 | LangGraph 0.6 | LangGraph 1.0 (当前分支) | PathPilot 应用方式 |
| ---- | -------------- | ------------------------ | ------------------- |
| 命令化工具接口 | 需手写 prompt 与函数映射 | `Command`/`InputSchema` 原生支持，自动参数校验 | `config/tool_commands.json` + `ToolArgumentBinder`，LLM 直接消费 schema，杜绝硬编码 |
| 并行执行模型 | 线性循环 + 手动并发 | `Supervisor` + 子图编排，并发上限可调 | `ParallelDomainOrchestrator` + `PlanCritic` 协同，动态调整 `max_parallel_tools` |
| Checkpoint 能力 | 实验性，需要自管状态 | Checkpoint 3.0，提供恢复/回放 API | `CheckpointManager` 挂载 SQLite/Postgres Saver，长流程不中断 |
| 配置热更新 | 仅初始化读取 | `ConfigLoader` + Overrides 支持运行时刷新 | `langgraph_overrides.json` 热加载阶段标签、并发参数 |
| Telemetry & SDK | 基础日志 | 原生 Telemetry + SDK 上传 | `TelemetryRecorder` + `scripts/eval_langgraph.py` 输出并发、失败率、工具排名 |
| 策略调度 | 基于 prompt 的启发式 | 计划分析 + Critic 协作 | `PlanManager` 结构化计划 + `PlanCritic` 做并发/优先级调整 |

## 2. 子图与并行架构

### 2.1 子图划分

| 子图名称 | 涉及工具 | 主要职责 | 触发条件 |
|----------|----------|----------|----------|
| `geo_subgraph` | `amap.maps_geo`, `amap.maps_text_search`, `amap.maps_regeocode` | 解析、验证地点坐标，提供回退与可信度标注 | 计划项出现地址/POI 解析类任务 |
| `transit_subgraph` | `amap.maps_direction_transit_integrated`, `amap.maps_direction_driving`, `amap.maps_direction_bicycling` | 生成交通规划，支持多模式选择 | 计划中存在路线规划需求 |
| `tickets_subgraph` | `12306.*` | 查询车站编码、余票等，整合乘车建议 | 交通模式涉及铁路/票务 |
| `weather_subgraph` | `amap.maps_weather`, `amap.maps_geo`(验证) | 获取并校验天气数据 | 计划出现天气信息需求 |
| `hotel_subgraph` | `amap.maps_text_search`, `amap.maps_search_detail` | 搜索、筛选住宿信息，提供并行详情补全 | 计划中存在住宿查询 |

### 2.2 编排模式

- 主图 `StateGraph` 负责：意图分析 -> 计划生成 -> Supervisor 调度 -> Router -> Executor -> Validator -> StagnationCheck -> 输出。  
- 在 `subgraph_orchestrator_node` 中，改用 LangGraph 1.0 的 `Supervisor`：
  - 每个子图作为 `CompiledStateGraph` 实例注册。
  - 根据计划项元数据并发触发子图执行，聚合结果回写 `session_ctx` 与 `plan`。
  - 通过 `asyncio.TaskGroup` + Supervisor 的 `agate_state` 获取进度，实现细粒度监控。
- `tool_runtime_coordinator` 仅承担运行时策略和并行验证，实际工具批量执行逻辑下沉到子图内部。

### 2.3 状态流转

- 引入新的 `AgentState` 字段：
  - `pending_subgraphs: list[str]`
  - `subgraph_results: dict`
  - `checkpoint_token: str | None`
- 子图执行结束后写入 `subgraph_results`，Plan Manager 根据新结果更新计划状态。

## 3. 命令化工具协议

- 每个 MCP 工具定义对应的 `Command` 节点：
  - 使用 LangGraph `command` 装饰器或等效工厂，说明参数 schema / return type。
  - 通过 `config/tool_commands/*.json` 管理描述、多语言别名、示例。  
- Router 阶段向 LLM 提供结构化工具列表（含示例、必填参数），避免硬编码 `TOOL_ACTION_NAMES`。  
- `executor_node` 改造为解析 `Command` 返回体并统一写入 Telemetry，保留 `parallel_bundle` 验证。

## 4. 持久化与恢复策略

- 引入 `src/persistence/checkpoint_manager.py`：
  - 负责初始化 `langgraph.checkpoint.sqlite`/`postgres` Saver（根据 `config/checkpoint.json`）。
  - 提供 `save_state(state: AgentState)` 与 `load_state(run_id)` 接口。
- 主图运行时：
  - 在 router -> executor 前保存 checkpoint，包含 `AgentState`、`plan`、`session_ctx`、`subgraph_results`。
  - 若检测到异常或用户恢复请求，通过 `CheckpointManager` 复写 `AgentState` 后继续 `runner.ainvoke`。
- 将敏感字段在持久化前过滤（如 token、用户信息），遵循隐私要求。

## 5. 配置与热加载

- 扩展 `config/langgraph_overrides.json`：支持并发上限、计划阈值、阶段标签、命令别名、模型策略等。  
- 新增 `ConfigLoader`：监听文件变更或接收命令触发刷新，内部采用读写锁保证一致性。
- 与 `LangGraphApp` 结合，实现 `with_config` 重新装配 runner（不重启进程即可生效）。

## 6. 测试策略

- 每完成关键里程碑（子图重构、命令化、checkpoint、plan critic、SDK 集成），使用 `../venv-lg1` 按 AGENTS.md 流程执行 5 个场景回归，并在 `logs/test_sessions/` 保存输出。  
- 后续在任务7中补充自动化脚本，连接 LangGraph CLI / Studio 做性能比较（并发耗时、计划重排次数、恢复成功率）。

## 7. 实施阶段划分

1. **阶段A（P0）**：子图 Supervisor + 命令化 + Checkpoint 骨架（当前迭代重点）。
2. **阶段B（P1）**：Plan Critic 与 SDK 遥测，完善配置热加载。
3. **阶段C（P2）**：自动化评估与模型策略可视化。

以上设计在后续开发中可根据反馈持续修正。
