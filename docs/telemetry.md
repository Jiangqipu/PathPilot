# LangGraph 遥测指标说明

本节说明当前导出的本地遥测结构，以及后续接入 LangGraph Studio/SDK 的参考流程。

## 写入位置

- 文件：`logs/telemetry.json`
- 结构：包含 `tool_usage`、`runs`、`plan_trace`、`plan_critic` 四个顶级节点

## 字段详解

### plan_critic

- `conversation_id`：对话标识
- `timestamp`：UTC 时间戳（ISO8601）
- `detail`：Plan Critic 给出的调整信息
  - `plan_changed`/`concurrency_changed`
  - `max_parallel`：并发上限调整 `{"previous":8,"current":8}`
  - `promoted`/`deferred`：优先级调整的工具列表
- `notes`：LLM 给出的提示
  - `signature`：用于节流的计划签名
  - `pending_tools`、`failed_tools`

### model_decisions

- `conversation_id`：对话标识
- `timestamp`：UTC 时间戳（ISO8601）
- `detail`：
  - `applied`：是否触发模型切换
  - `previous` / `current`：切换前后模型名称
  - `reason`：切换说明（规则命中、默认回退等）
  - `category` / `features`：对应意图分类与特征，便于后续分析

### runs / plan_trace / tool_usage

与之前版本一致，用于追踪计划上下文与工具表现。

## SDK 上传模式

- 配置文件：`config/langgraph_sdk.json`
  - `enabled`：是否启用上传（默认 `false`）
  - `mode`：`http`（默认）或 `store`
  - `api_key_env`：读取 API Key 的环境变量名
  - `endpoint`：HTTP 上传地址（沿用旧逻辑，`mode=http` 时生效）
  - `url`：LangGraph SDK 基础地址（`mode=store` 时使用，默认取 `endpoint` 去掉 `/telemetry` 尾巴）
  - `namespace`：写入 LangGraph Store 的命名空间，默认 `["pathpilot","telemetry"]`
  - `index_fields`：需要建立检索索引的字段，默认 `["event.type","event.conversation_id"]`
  - `environment`：可选的环境标识（如 `dev` / `prod`），会随事件一并写入
  - `timeout`：HTTP/SDK 请求超时秒数
- `TelemetryRecorder` 会根据配置自动选择：
  - `mode=http`：延续旧版逻辑，直接向 `endpoint` 发送 JSON 事件
  - `mode=store`：使用 `langgraph_sdk` 的 `store.put_item` 将事件落入 LangGraph Studio，可在浏览器端检索与可视化
- 上传失败不会中断主流程，会自动降级为本地文件写入。

## 使用建议

1. 本地调试阶段保持 `enabled=false`，仅利用 `telemetry.json` 做离线分析。
2. 上线时设置 `LANGGRAPH_SDK_API_KEY`，将 `enabled=true`，并根据部署环境选择 `mode`（Studio 推荐使用 `store`）。
3. 若无需上传，可删除或忽略 `config/langgraph_sdk.json`，系统会自动 fallback。
