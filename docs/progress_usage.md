# 阶段性进度播报使用说明

## 功能概述
系统在每次执行 `LangGraphApp.run` 时，会自动捕捉核心阶段（意图分析、计划准备、工具执行、验证、生成回答等），并生成结构化的进度事件，便于在 Web 端或 CLI 显示用户友好的任务进展。

## 交付方式
- **返回结果中的快照**：`run` 的返回字典增加 `progress` 字段，包含 `meta` 和按顺序排列的 `events`。
- **实时推送**：若调用 `run` 时传入 `update_queue`，队列会收到类型为 `progress_event` 的消息，内容为 JSON 字符串，可用于实时更新前端。

## 快速体验
```bash
source venv/bin/activate
python - <<'PY'
import asyncio, json
from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager
from src.langgraph_app import LangGraphApp

async def main():
    llm = UnifiedLLMManager()
    llm.auto_select_default_model("deepseek-chat")
    mcp = MultiMCPManager()
    await mcp.connect_all()
    app = LangGraphApp(llm, mcp)
    queue = asyncio.Queue()
    task = asyncio.create_task(app.run(
        "从河南日报报业大厦到郑州东站的行程（公交出行），并说明报业大厦的具体位置和郑州东站的具体坐标",
        update_queue=queue,
    ))
    while True:
        item = await queue.get()
        ty = item.get("type")
        if ty == "progress_event":
            evt = json.loads(item["data"])
            print(f"[进度] #{evt['order']} {evt['label']} -> {evt['summary']}")
        elif ty == "final_answer":
            print("\n===== 最终回答 =====")
            print(item["data"])
            break
    await task
    await mcp.disconnect_all()

asyncio.run(main())
PY
```

运行后可在终端看到阶段顺序与摘要，并最终输出完整回答。

## 数据结构
每条事件包含：
- `stage`：阶段 ID（例如 `tool_execution`）
- `label`：展示用名称（例如 “工具执行”）
- `status`：阶段状态（`in_progress` / `completed` 等）
- `summary`：简明说明
- `detail`：可选的附加信息（字典）
- `order`：事件序号
- `timestamp`：触发时间戳

## 定制方式
默认阶段配置位于 `config/progress_config.json`，可按需增删阶段或修改显示名。新增阶段后，在对应节点调用 `_record_progress_event` 即可。
