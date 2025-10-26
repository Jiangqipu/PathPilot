# 配置中心热加载说明

## ConfigLoader 概览
- 入口：`from src.configuration import get_config_loader`
- 注册示例：`loader.register("langgraph_overrides", Path(...), refresh_interval=2.0, default={})`
- 自动检测文件修改时间，按需重新加载；也可通过 `loader.refresh(name)` 强制刷新
- `get(name)` 返回深拷贝，避免共享引用产生副作用

## LangGraphApp 集成
- 应用启动时注册 `langgraph_overrides.json`
- `_maybe_refresh_overrides()` 在 `intent_analysis_node` 和 `subgraph_orchestrator_node` 中被调用，确保运行期变更能即时生效
- 采用基线快照（阶段标签、Plan 类型映射、工具别名等）来避免配置移除时残留旧值
- 覆盖只影响配置驱动字段，执行参数仍由 LangGraph 调度策略和 Plan Critic 动态调整

## 使用建议
1. 保持配置小而精，避免在 JSON 文件中写入硬编码映射；如需扩展，请利用 schema 或动态推理结果。
2. 删除某项配置后，基线会自动恢复默认；若需显式禁用，可设定字段为 `null`。
3. 域优先级可通过 `domains.default_priority` 与 `domains.overrides` 覆盖；例如：

```json
{
  "domains": {
    "default_priority": {
      "hotel": 90,
      "transit": 95
    },
    "overrides": {
      "hotel": {"priority": 95, "enabled": true}
    }
  },
  "model_policy": {
    "fallback": {
      "travel_itinerary": "deepseek-reasoner"
    }
  }
}
```

LangGraph 会在每轮 `intent_analysis` / `subgraph_orchestrator` 前自动刷新，Plan Critic 的并发/权重调整也会基于最新配置执行。
4. Plan Critic 可通过 `execution.plan_critic_enabled` 快速开关，通过 `plan_critic` 节点调整 `max_parallel_ceiling`、`priority_boost` 与 `llm_temperature`；例如：

```json
{
  "execution": {
    "plan_critic_enabled": false
  },
  "plan_critic": {
    "enabled": true,
    "max_parallel_ceiling": 5,
    "priority_boost": 1.6,
    "llm_temperature": 0.15
  }
}
```

5. 与遥测结合：可在 `TelemetryRecorder` 中追加当前配置快照，用于排查运行状态。
6. 模型策略可通过 `model_policy.rules` 配置；例如将含 `transit` 特征的 `travel_itinerary` 切换到 `deepseek-reasoner`：

```json
{
  "model_policy": {
    "rules": [
      {
        "category": "travel_itinerary",
        "features": ["transit"],
        "model": "deepseek-reasoner",
        "reason": "跨城出行启用推理模型"
      }
    ]
  }
}
```

`model_selection_node` 会在切换时输出 `[模型路由]` 日志，并将决策写入遥测 `model_decisions`。

## 常见问题
- **刷新频率**：默认 2 秒，可通过 `refresh_interval` 调整；对实时性要求高的配置可设置更小值。
- **异常处理**：解析失败或文件不存在时会回退到默认值，不会影响主流程。
- **多文件场景**：可以注册多个名称；建议统一在模块初始化阶段注册，避免运行时重复注册。
