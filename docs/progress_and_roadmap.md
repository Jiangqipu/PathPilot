# LangGraph 项目进展与路线图（可复用说明）

- 更新时间：2025-10-07 21:27:47
- 当前分支：feature/domain-subgraphs
- 当前提交：bd7bd67
- 运行入口：`python src/main.py`（需先 `source venv/bin/activate`）

---

## 一、项目概览
- 项目目标：基于 LangGraph 构建图状工作流，统一接入 MCP 工具（高德地图/12306/等），支持出行、酒店、天气等多域复合任务，提供可观测、可扩展、可配置的执行框架。
- 当前架构：
  - 分层：意图/槽位分析 → 域子图规划（Domain Subgraphs）→ 模型选择 → 执行器（并行/回退/并联验证）→ 结果汇总与日志。
  - 配置：`config/plan_types.json`、`config/domains.json`、`config/tool_runtime_policy.json`。
  - 遥测：`logs/telemetry.json` 聚合运行/计划/工具使用快照。

---

## 二、当前进展（按建议 P1–P6）

### P1 子图化 + context_resolver 节点
- 子图化（已完成，等价重构阶段）：
  - 代码位置：`src/domains/*/subgraph.py`（geo/routing/transit/hotel/tickets/weather），统一实现 `PlanProvider`，由 `src/domain_planner.py` 加载并产出计划。
  - 集成点：`src/langgraph_app.py: intent_analysis_node` 在初始计划后追加子图计划，并输出“域规划”日志与遥测。
  - 日志标识：`--- 🧭 [域规划] ---  命中子图: ...`（如未出现，多为旧版本运行/日志截断，详见第六节“验证与诊断”）。
- context_resolver（未完成）：
  - 目标：统一补全/归一槽位（城市名去“市”、指代继承、县级市→地级市映射、最近一次地理/车站缓存继承）。
  - 计划：新增 `src/context_resolver.py`，在 `_build_graph()` 中插入 `intent_analysis → context_resolver → model_selection`。
  - 影响：显著提升上下文连续性与缺参鲁棒性（必须项，优先级最高）。

### P2 计划编译器（依赖+批次执行）与澄清问句机制（预检缺参）
- 现状：已具备并行去重、冷却/重复策略与并联验证；尚未提供“计划依赖编译”和“缺参前置澄清”。
- 计划：
  - 计划编译：在执行前构建 DAG，按依赖批次执行，减少无效调用与竞态。
  - 预检澄清：当核心槽位缺失（如目的地城市/日期/站点）时，插入澄清问句而非盲目调用。
- 重要性：中高（强烈推荐，次于 P1）。

### P3 配置热加载与 `intent_rules.json`
- 现状：`plan_types.json` 已外置；`intent_rules.json`（如 transit 触发词、POI 后缀）尚未落地。
- 计划：新增 `config/intent_rules.json`，子图读取该配置；热加载可选（开发模式）。
- 重要性：中（提升可配置与运营效率）。

### P4 事件化可观测 & 统一摘要回注
- 现状：`src/telemetry.py` 已记录 `runs/plan_trace/tool_usage` 至 `logs/telemetry.json`，并新增 `record_domain_plans`（记录命中子图与产生项）。
- 待办：
  - 轻量 JSONL 事件流（节点进入/退出、计划增删 diff、tool_call→ToolMessage 映射）。
  - 长结果摘要回注（如路线/车票）以减少上下文膨胀。
- 重要性：中（排障与复盘价值大）。

### P5 电路熔断与跨会话缓存
- 现状：存在“重复调用冷却/去重/并联验证”，但非真正的熔断；`session_context` 保留会话级缓存，暂无跨会话持久化。
- 计划：
  - 熔断：按服务/错误类型探测连续失败，短期禁用对应 server/tool。
  - 缓存：持久化常用城市→地铁/站点/POI、常见日期→车次热度滑窗。
- 重要性：中（稳定性/性能显著收益）。

### P6 ToolNameResolver（可配置开关，按需启用）
- 现状：未实现。工具名/参数全量来自 MCP server schema。
- 计划：
  - 通过规则将自然语言/别名映射到真实 tool 名（如 `高德·周边` → `amap__maps_around_search`）。
  - 默认关闭，仅当用户场景需要时启用（避免误触）。
- 重要性：中低（易用性增强）。

---

## 三、关键修复与改进（已落地）
- MCP/12306 兼容
  - 回退参数键修正：`stationNames`（避免 `get-station-code-by-names` 参数校验失败）。
  - 字符串错误归一化：将模糊字符串错误规范为结构化失败（如 `RESOURCE_NOT_FOUND`）。
- Geo 城市参数一致性：并联验证前强制城市归一，降低歧义。
- 执行器一致性：保证每个 `tool_call` 都有 1:1 对应的 `ToolMessage`（防止 LLM API 400）。
- 计划类型配置：`config/plan_types.json` 下沉，展示/标签均配置化。
- 子图域规划：`DomainPlanner` 装配与命中日志输出；移除执行器阶段的 `post_geo` 补充，转由子图生成。

---

## 四、是否符合 LangGraph 理念与泛化性评估
- 图状工作流：通过“域子图 + 计划合并 + 执行器”体现 LangGraph 的节点/边组合思想；后续计划编译器将进一步明确依赖与批次。
- 可扩展性：新增域只需实现 `PlanProvider` 接口，配置在 `config/domains.json` 即可接入，符合“插件化、弱耦合”。
- 泛化性：子图产出为抽象的工具调用计划（含 `metadata`），避免业务硬编码，支持不同 MCP 工具替换与裁剪。
- 可观测性：事件/遥测分层设计，既便于开发排障，也利于上线后数据回流。

---

## 五、下一阶段路线图（两周节奏）

### 里程碑 M1（优先级：高）
- 引入 `context_resolver` 节点：`src/context_resolver.py`，`_build_graph()` 接入。
- 外置 `config/intent_rules.json`，迁移 transit 触发词与 POI 后缀读取。
- 日志对齐：确保“🧭 域规划”段落在分析阶段必定输出（非截断）。
- 验收：跑通两条用例（天气多轮、复杂出行）且上下文/缺参鲁棒。

### 里程碑 M2（优先级：中高）
- 计划编译器：依赖收集 + 批次执行（DAG）；
- 澄清问句机制：缺参前置澄清（不盲打工具）。
- 事件 JSONL：节点进出、计划增删 diff、tool 映射；摘要回注可配置。

### 里程碑 M3（优先级：中）
- 熔断：连续失败短禁用 server/tool；
- 跨会话缓存：热点城市/站点/POI/车次的轻量持久化；
- ToolNameResolver（默认关闭，配置启用）。

---

## 六、验证与诊断
- 运行命令：
  - `cd ~/langgraph && source venv/bin/activate && python src/main.py`
- 核心日志期望：
  - 分析阶段应出现：`--- 🧭 [域规划] ---  命中子图: geo(...), routing(...), ...`
  - 并行执行：`--- 🛠️  [并行执行节点] ---` 下包含主/验证查询与整合摘要。
- 若“域规划”未出现：
  1) 确认分支：`feature/domain-subgraphs`；
  2) 确认配置：`config/domains.json` 中相关子图 `enabled: true`；
  3) 确认集成：`src/langgraph_app.py: intent_analysis_node` 存在 `DomainPlanner.plan(...)` 与日志输出；
  4) 检查日志是否被 UI 截断。

---

## 七、用例与指标（回归）
- 用例1：
  - Q1：`郑州明天的天气如何`
  - Q2：`信阳呢`（应继承上下文城市/意图，或由 context_resolver 自动补全）
  - Reset：`new`
- 用例2：
  - `帮我规划本周五从河南日报报业大厦到曲阜三孔景区附近的有游泳池的酒店的行程`
  - 指标：上下文连续、任务分解合理、状态管理正常、错误恢复优雅。

---

## 八、必须程度评估（回答“是否必须、作用多大”）
- P1 子图化 + context_resolver：必须。对可维护性/鲁棒性/扩展性收益最大；context_resolver 直接解决多轮/缺参/归一问题。
- P2 计划编译 + 澄清问句：强烈推荐。能显著降低无效调用与错误路径，尤其在复杂任务上提升成功率与成本。
- P3 intent_rules + 热加载：推荐（中）。便于运营调整与快速试错。
- P4 事件化 + 摘要回注：推荐（中）。对排障与长链路体验提升明显。
- P5 熔断 + 跨会话缓存：推荐（中）。稳定性与性能收益可观。
- P6 ToolNameResolver：可选（中低）。提升易用性，默认关闭以避免误映射。

---

## 九、关键文件参考
- `src/domain_planner.py:1`（域子图装配器）
- `src/domains/base/subgraph.py:1`（PlanProvider 接口）
- `src/langgraph_app.py:226` 附近（意图分析集成域规划与日志）
- `src/langgraph_app.py:1132` 附近（执行器 ToolMessage 重放一致性）
- `src/tool_runtime_coordinator.py:1`（运行时策略/并联验证/回退）
- `src/telemetry.py:1`（遥测记录与域规划记录）
- 配置：`config/domains.json:1`、`config/plan_types.json:1`、`config/tool_runtime_policy.json:1`

---

## 十、后续提交规范
- 语言：中文。
- 模板：
  - `类型: 简短描述`\n\n`- 详细说明（可选）`
- 类型：`功能/修复/重构/优化/文档/测试`。
- 节奏：按节点性/阶段性合并提交，避免纯格式微调的频繁提交。

