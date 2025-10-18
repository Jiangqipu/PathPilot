# 任务清单 - 阶段性进度可视化

创建时间：2025-10-17  
预计完成：2025-10-24

## 总体目标
为 LangGraph 应用提供面向 Web 的阶段性进度播报能力，通过结构化事件汇总生成可读提示，替代原始日志直接暴露，提升用户感知体验。

## 任务列表

### 高优先级
- [ ] 任务1：梳理现有日志与节点事件，定义可配置的阶段模型  
  - 涉及文件：`src/langgraph_app.py`、`src/tool_runtime_coordinator.py`、`config/tool_runtime_policy.json`  
  - 预期效果：形成阶段枚举、状态转换规则及对应描述字段，可被下游消费。
- [ ] 任务2：实现 ProgressReporter，缓存阶段信息并对外发布推送接口  
  - 涉及文件：`src/progress_reporter.py`（新增）、`src/langgraph_app.py`  
  - 预期效果：支持 CLI/WebSocket/HTTP hook 订阅阶段事件，避免输出原始日志。

### 中优先级
- [ ] 任务3：扩展会话状态，记录阶段进度与关键提示  
  - 涉及文件：`src/state.py`（或等效状态模型）、`src/langgraph_app.py`  
  - 预期效果：允许在多轮会话中追踪进度，支持用户查询“当前进展”。
- [ ] 任务4：前端展示方案原型（文档或静态资源）  
  - 涉及文件：`docs/progress_ui.md`（新增） / `static/`  
  - 预期效果：提供阶段时间线/进度条设计稿，指导 Web 端接入。

### 低优先级
- [ ] 任务5：为阶段事件接入 LLM 摘要能力  
  - 涉及文件：`src/unified_llm_manager.py`、`src/progress_reporter.py`  
  - 预期效果：可配置地生成自然语言阶段播报，仍保留结构化核心数据。

## 完成记录
- [ ] （待补充）

---

# 任务清单（2025-10-14）

## 优先级 P0
1. **Geo 校验放宽与去硬编码**  
   - 涉及文件：`src/tool_runtime_coordinator.py`  
   - 目标：允许同一地级市/关联行政区的 POI 通过校验，并将匹配逻辑配置化，避免硬编码城市名单。
2. **Geo Fallback 结果写入与质量标注优化**  
   - 涉及文件：`src/tool_runtime_coordinator.py`、`src/slot_filler.py`  
   - 目标：为结构化过滤/LLM 兜底的结果设置可信度、来源标识和置信度阈值，并确保 session 上下文仅持久化高可信坐标。

## 优先级 P1
3. **补充 Geo 兜底单元测试**  
   - 涉及文件：`tests/test_geo_fallback.py`（新增）  
   - 目标：覆盖城市不完全匹配但名称/地址命中的场景，验证不会重复触发警告。
