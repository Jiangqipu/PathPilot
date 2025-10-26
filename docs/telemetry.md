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

### runs / plan_trace / tool_usage

与之前版本一致，用于追踪计划上下文与工具表现。

## SDK 上传

- 配置文件：`config/langgraph_sdk.json`
  - `enabled`：是否启用上传（默认 false）
  - `api_key_env`：读取 API Key 的环境变量名
  - `endpoint`：遥测上传地址
  - `timeout`：HTTP 请求超时秒数
- `TelemetryRecorder` 自动根据该配置决定是否调用 `httpx` 提交事件；上传失败不会影响主流程。

## 使用建议

1. 本地调试阶段保持 `enabled=false`，仅利用 `telemetry.json` 做离线分析。
2. 切换到线上环境时，在系统启动前设置 `LANGGRAPH_SDK_API_KEY` 并将配置改为 `enabled=true`。
3. 无需上传的场景可直接忽略 `config/langgraph_sdk.json`，系统会 fallback 到本地写入模式。
