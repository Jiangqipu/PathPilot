# LangGraph 智能出行助手项目概述

## 项目定位

本项目基于 LangGraph 构建图状工作流的智能助理，目标是在出行、交通与周边服务等多领域查询中，充分发挥 LLM 的推理与决策能力，并结合多种 MCP 服务完成信息整合。核心设计强调三大原则：

1. **LangGraph 图状思维**：所有功能拆分为可复用节点，通过有向图描述依赖与路由，形成状态驱动、支持并发的执行流程。
2. **管线泛化性**：以领域抽象与配置驱动替代硬编码逻辑，支持不同场景的灵活组合与扩展。
3. **LLM 深度参与**：让大语言模型承担意图识别、任务分解、参数补全与结果整合的核心角色。

## 核心模块

- `src/main.py`：命令行入口，负责初始化 LLM 与 MCP 管理器，启动交互式主循环。
- `src/langgraph_app.py`：应用核心，定义 `AgentState` 状态结构，搭建 LangGraph 状态机节点（意图分析、上下文解析、子图编排、模型挑选、执行器、校验器、停滞检测等），并与其他组件协同工作。
- `src/multi_mcp_manager.py`：统一维护多个 MCP 服务的连接、工具列表缓存及调用错误处理逻辑。
- `src/tool_runtime_coordinator.py`：协调工具调用策略、执行及结果整合。
- `src/domain_planner.py` 与 `src/graph/domain_orchestrator.py`：负责领域子图的计划生成与并行调度，依据 `config/domains.json` 与模板注册表调度不同功能域。
- `src/domain_template_registry.py`、`src/tool_strategy_registry.py`、`src/strategy_store.py` 等：实现模板渲染、工具策略与执行策略的集中管理。
- `src/slot_filler.py`、`src/context_resolver.py`、`src/batch_processing_enhancer.py`：辅助完成槽位填充、会话上下文解析与批量处理优化。
- `src/plugins/`：插件框架与默认插件，支持记忆、反思等增强能力。

## 工作流架构

1. **状态建模**：`AgentState` 聚合会话消息、计划、遥测、上下文缓存等信息，确保节点间通过状态传递共享数据。
2. **图节点**：
   - `intent_analysis`：使用 LLM 解析用户意图与任务结构。
   - `context_resolver`：结合历史会话与缓存补全缺失槽位。
   - `subgraph_orchestrator`：调用 `ParallelDomainOrchestrator` 执行可并发的领域任务，并更新计划与会话上下文。
   - `model_selection`、`router`、`executor`、`validator` 与 `stagnation_check`：完成模型选择、工具路由、调用执行、结果验证及停滞检测，确保流程自洽。
3. **并行执行**：`ParallelDomainOrchestrator` 根据配置构建任务并发执行，默认支持交通、车票等任务并行，提升吞吐效率。

## 配置与数据驱动

- `config/domains.json`：定义可用领域、优先级、子图实现路径以及并行任务配置。
- `config/domain_templates.json`：为各领域提供模板化计划片段，配合 LLM 结果生成最终计划。
- `config/tool_strategy.json`、`tool_binding_rules.json`、`tool_runtime_policy.json`：描述工具选择、参数绑定与运行策略。
- `config/mcp_servers.json`、`plugins_config.json`：声明 MCP 服务及插件启用情况。
- `config/intent_llm.json`、`intent_rules.json`：配置意图解析的阈值、提示词与规则兜底策略。

## 插件与扩展

项目通过 `PluginManager` 动态加载插件，目前包含记忆与反思插件，可在节点执行前后注入通用逻辑。配置可在不修改核心代码的前提下启用或调整插件行为。

## 测试与验证

- `tests/` 目录包含领域模板、回退策略、地理信息、并行调度、工具策略等单元测试。
- `tests/acceptance_smoke.sh` 提供基础冒烟脚本，用于快速验证关键路径。
- 遥测与日志组件 (`TelemetryRecorder`, `logs/`) 支持运行期监控与问题定位。

## 运行方式

1. 启动虚拟环境：`source venv/bin/activate`
2. 运行 CLI 主程序：`python src/main.py`
3. 可选 Web UI（FastAPI）：`python src/web_ui.py`，提供可视化会话与 SSE 流式输出。

## 扩展思路

- **新增领域**：实现 `PlanProvider` 子类并更新 `config/domains.json` 与模板注册表即可集成新的领域子图。
- **引入新工具**：通过 `tool_strategy_registry` 注册策略，配置绑定与运行策略，使 LLM 能自主调用。
- **强化 LLM 策略**：调整 `intent_llm.json`、`plan_manager.json` 等配置，或在 `ModelPolicy` 中扩展模型选择逻辑。
- **并发优化**：在 `config/domains.json` 中添加新的 `parallel_tasks` 项，或扩展 `ParallelDomainOrchestrator` 的任务构建器。

## 设计价值

- **高契合度的 LangGraph 架构**：节点职责清晰、状态传递明确、支持条件路由与并行执行。
- **高度泛化的管线能力**：通过配置与模板消除硬编码，便于跨场景复用。
- **LLM 驱动的智能决策**：LLM 融入意图解析、任务分解与工具调用全过程，提升复杂问题处理能力。
- **可持续演进**：插件、配置与模板体系让团队能够在不破坏核心结构的情况下快速扩展功能。

