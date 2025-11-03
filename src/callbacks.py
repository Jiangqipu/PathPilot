import asyncio
from typing import Dict, Any, List, Optional
from uuid import UUID
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import BaseMessage, SystemMessage, HumanMessage
from langchain_core.outputs import LLMResult

# 核心修改点 1: 更新 TOOL_HUMAN_NAMES 的键，使用 'server__tool_name' 的完整格式
# 这使得我们可以为来自不同服务器的同名工具提供不同的用户友好名称
TOOL_HUMAN_NAMES = {
    "12306__get-current-date": "获取当前日期",
    "12306__get-station-code-of-citys": "查询城市火车站代码",
    "12306__get-stations-code-in-city": "查询城市所有火车站",
    "12306__get-station-code-by-names": "查询具体火车站代码",
    "12306__get-tickets": "查询火车票",
    "amap__maps_weather": "查询天气",
    "amap__maps_geo": "解析地理位置",
    "amap__maps_text_search": "进行地理位置搜索",
    "amap__maps_around_search": "搜索周边地点",
    "amap__maps_search_detail": "获取地点详情",
    "amap__maps_direction_driving": "规划驾车路线",
    "amap__maps_direction_transit_integrated": "规划公共交通路线",
    "ctrip__document_search": "查询住宿标准",
    "ctrip__hotel_search": "搜索酒店信息"
}

class StreamingWebCallbackHandler(AsyncCallbackHandler):
    """一个专门用于将LangGraph事件流式传输到Web UI的回调处理器。"""
    def __init__(self, queue: asyncio.Queue):
        self.queue = queue

    async def on_chain_start(self, serialized: Dict, inputs: Dict, **kwargs) -> None:
        if serialized.get("name") == "router":
             await self.queue.put({"type": "progress", "data": "🧠 正在思考..."})

    async def on_tool_start(self, serialized: Dict, input_str: str, **kwargs: Any) -> None:
        # 核心修改点 2: 正确处理完整的工具名称
        tool_name_full = serialized.get("name", "unknown_tool")
        # 从字典中查找用户友好的名称，如果找不到，则将 'amap__maps_weather' 格式化为 'amap.maps_weather' 作为备用
        human_readable_name = TOOL_HUMAN_NAMES.get(tool_name_full, tool_name_full.replace('__', '.'))
        await self.queue.put({"type": "progress", "data": f"⏳ 正在 {human_readable_name}..."})

class ConsoleCallbackHandler(AsyncCallbackHandler):
    """
    一个有状态的、用于在控制台清晰打印日志的回调处理器。
    注意：在当前 bfbb7c2 版本中，大部分日志逻辑已移至 LangGraphApp 内部节点，
    此类可能未被激活，但保持其正确性以备将来调试之用。
    """
    def __init__(self):
        self.is_first_turn = True

    def _summarize_message_for_log(self, msg: BaseMessage) -> str:
        if isinstance(msg, SystemMessage): return f"  -> 🧠 System: {str(msg.content)[:80]}..."
        if isinstance(msg, HumanMessage): return f"  -> 👤 Human: {str(msg.content)[:80]}..."
        return f"  -> 💬 当前输入: {str(msg.content)[:80]}..."

    async def on_chain_start(self, serialized: Dict, inputs: Dict, **kwargs) -> None:
        if serialized.get("name") == "LangGraph":
            return
        if serialized.get("name") == "router":
            print("\n" + "="*50)
            print("--- 🧠 [路由节点] ---")
            messages = inputs.get('messages', [])
            if self.is_first_turn and messages:
                print(self._summarize_message_for_log(messages[0]))
                self.is_first_turn = False
            if len(messages) > 1:
                print(self._summarize_message_for_log(messages[-1]))

    async def on_chain_end(self, outputs: Dict, **kwargs) -> None:
        if kwargs.get('name') == 'router':
            messages = outputs.get('messages', [])
            if messages and hasattr(messages[-1], 'tool_calls') and messages[-1].tool_calls:
                tool_calls = getattr(messages[-1], 'tool_calls', [])
                # 核心修改点 3: 正确处理 tool_calls (可能是 dict 或 ToolCall 对象)
                if tool_calls and isinstance(tool_calls[0], dict):
                     tool_names = [tc.get('name', 'unknown').replace('__', '.') for tc in tool_calls]
                else: # 假定是 ToolCall 对象
                     tool_names = [tc.name.replace('__', '.') for tc in tool_calls]
                print(f"  <- 决策: 调用工具 -> [{', '.join(tool_names)}]")
            else:
                print(f"  <- 决策: 信息充足，生成最终回答")

    async def on_tool_start(self, serialized: Dict, input_str: str, **kwargs: Any) -> None:
        # 核心修改点 4: 格式化完整的工具名称用于日志
        tool_name_full = serialized.get("name", "unknown")
        tool_name_readable = tool_name_full.replace("__", ".")
        print("\n--- 🛠️  [执行节点] ---")
        print(f"  -> 正在调用: {tool_name_readable}")
        print(f"     参数: {input_str}")

    async def on_tool_end(self, output: str, **kwargs) -> None:
        tool_name_full = kwargs.get("name", "unknown")
        tool_name_readable = tool_name_full.replace("__", ".")
        # 截断过长的输出以保持日志清晰
        summary = f"{output[:200]}{'...' if len(output) > 200 else ''}"
        print(f"  <- 工具返回 ({tool_name_readable}): {summary}")

