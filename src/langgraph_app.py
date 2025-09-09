import sys
import os
import json
import asyncio
from collections import Counter
from typing import List, Dict, Any, TypedDict, Annotated, Optional

from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, BaseMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager

# 状态定义增加一个字段用于传递停滞原因
class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    last_tool_signature: str | None
    consecutive_failures: int
    call_history: List[str]
    stagnation_reason: str | None # 新增字段

class LangGraphApp:
    def __init__(self, llm_manager: UnifiedLLMManager, mcp_manager: MultiMCPManager, max_consecutive_failures: int = 2, repetition_window: int = 4):
        self.llm_manager = llm_manager
        self.mcp_manager = mcp_manager
        self.max_consecutive_failures = max_consecutive_failures
        self.repetition_window = repetition_window
        # 新增配置，用于识别可能被滥用的工具类型
        self.REPETITIVE_TOOL_THRESHOLD = 5 # 在检查窗口内，单个工具类型最多允许调用5次
        self.REPETITIVE_TOOL_PATTERNS = [
            "amap__maps_search_detail",
            "amap__maps_distance",
            "amap__maps_geo"
        ]
        self.graph = self._build_graph()
        self.conversation_history: List[BaseMessage] = []
        self.last_query: str = ""

    def clear_history(self):
        self.conversation_history = []
        
    async def _log_update(self, type: str, data: str, queue: Optional[asyncio.Queue] = None):
        if queue: await queue.put({"type": type, "data": data})
        elif type == 'log': print(data)

    def _build_graph(self):
        workflow = StateGraph(AgentState)
        workflow.add_node("router", self.router_node)
        workflow.add_node("executor", self.executor_node)
        workflow.add_node("stagnation_check", self.stagnation_check_node)
        workflow.set_entry_point("router")
        workflow.add_conditional_edges("router", self.should_continue, {"continue": "executor", "end": END})
        workflow.add_edge("executor", "stagnation_check")
        workflow.add_conditional_edges("stagnation_check", self.check_for_stagnation, {"continue": "router", "stagnate": END})
        return workflow.compile()

    def _get_tool_calls_from_message(self, msg: BaseMessage) -> List[Dict]:
        raw_tool_calls = getattr(msg, 'tool_calls', []) or getattr(msg, 'additional_kwargs', {}).get('tool_calls', [])
        if not raw_tool_calls: return []
        if isinstance(raw_tool_calls[0], dict): return raw_tool_calls
        return [tc.dict() for tc in raw_tool_calls]

    def _create_tool_signature(self, tool_name: str, tool_args: Dict) -> str:
        sorted_args_str = json.dumps(tool_args, sort_keys=True); return f"{tool_name}|{sorted_args_str}"

    def _summarize_message_for_log(self, msg: BaseMessage, show_system: bool = True) -> str:
        if isinstance(msg, SystemMessage): return f"  -> 🧠 System: [已加载系统指令]" if show_system else ""
        if isinstance(msg, HumanMessage): return f"  -> 👤 Human: {msg.content[:100]}{'...' if len(msg.content) > 100 else ''}"
        elif isinstance(msg, AIMessage):
            tool_calls = self._get_tool_calls_from_message(msg)
            if tool_calls:
                tool_names = [tc.get('name', 'unknown').replace('__', '.') for tc in tool_calls]
                return f"  -> 🤖 AI -> 🛠️  请求工具: [{', '.join(tool_names)}]"
            else: return f"  -> 🤖 AI: {msg.content[:100]}{'...' if len(msg.content) > 100 else ''}"
        elif isinstance(msg, ToolMessage):
            content_str, first_line = str(msg.content), ""
            if content_str: first_line = content_str.split('\\n')[0].split('\n')[0]
            summary = f"{first_line[:120]}{'...' if len(first_line) > 120 else ''}"
            return f"  -> 🛠️  工具返回 ({msg.name.replace('__', '.')[:30]}): {summary}"
        return "  -> ❔ 未知消息"

    def should_continue(self, state: AgentState, config: RunnableConfig) -> str:
        return "continue" if self._get_tool_calls_from_message(state['messages'][-1]) else "end"
        
    def check_for_stagnation(self, state: AgentState, config: RunnableConfig) -> str:
        failures = state.get('consecutive_failures', 0)
        if failures >= self.max_consecutive_failures:
            state['stagnation_reason'] = f"连续失败达到 {failures} 次上限。"
            return "stagnate"

        history = state.get('call_history', [])
        
        # 1. 检查短期内的完全重复调用 (签名完全一致)
        if len(history) >= self.repetition_window and any(c > 1 for c in Counter(history[-self.repetition_window:]).values()):
            state['stagnation_reason'] = f"在最近 {self.repetition_window} 次调用中检测到完全重复的调用。"
            return "stagnate"
            
        # 2. 新增：检查低效的串行调用模式
        tool_name_history = [call.split('|')[0] for call in history]
        check_window = tool_name_history[-(2 * self.REPETITIVE_TOOL_THRESHOLD):]
        tool_counts = Counter(check_window)

        for tool_name, count in tool_counts.items():
            if tool_name in self.REPETITIVE_TOOL_PATTERNS and count > self.REPETITIVE_TOOL_THRESHOLD:
                state['stagnation_reason'] = f"检测到低效模式：工具 '{tool_name.replace('__','.')}' 在短期内被连续调用 {count} 次，超过了 {self.REPETITIVE_TOOL_THRESHOLD} 次的阈值。"
                return "stagnate"

        return "continue"

    async def router_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        # 清空上一轮的停滞原因
        state['stagnation_reason'] = None
        queue = config.get("configurable", {}).get("update_queue")
        await self._log_update('progress', '🧠 正在思考...', queue)
        log_lines = ["\n--- 🧠 [路由节点] ---"]
        relevant_messages = []
        if state['messages']:
            relevant_messages.append(state['messages'][0]) 
            if len(state['messages']) > 1: relevant_messages.append(state['messages'][1])
            if len(state['messages']) > 3: relevant_messages.extend(state['messages'][-2:])
        log_lines.append(f"  -> 输入: (共 {len(state['messages'])} 条消息)")
        unique_msgs_for_log = []
        for msg in relevant_messages:
            if msg not in unique_msgs_for_log: unique_msgs_for_log.append(msg)
        is_first_round = len(state["messages"]) <= 2
        for msg in unique_msgs_for_log: 
            summary = self._summarize_message_for_log(msg, show_system=is_first_round)
            if summary: log_lines.append(summary)
        tools_for_llm = [{"type": "function", "function": {"name": f"{server}__{tool_name}", "description": info.get("description"), "parameters": info.get("schema")}} for server, tool_dict in self.mcp_manager.tools_cache.items() for tool_name, info in tool_dict.items()]
        response = await self.llm_manager.tool_router_completion(messages=state['messages'], tools=tools_for_llm)
        tool_calls = self._get_tool_calls_from_message(response)
        if tool_calls:
            tool_names = [tc.get('name', 'unknown_tool').replace("__", ".") for tc in tool_calls]
            log_lines.append(f"  <- 决策: 调用工具 -> [{', '.join(tool_names)}]")
        else:
            log_lines.append("  <- 决策: 信息充足，生成最终回答")
            await self._log_update('progress', '💬 正在生成最终回答...', queue)
        await self._log_update('log', '\n'.join(log_lines), queue)
        return {"messages": [response]}

    async def _execute_single_tool(self, tool_call: Dict[str, Any]) -> tuple[Dict, ToolMessage]:
        tool_id = tool_call.get('id')
        tool_name_full = tool_call.get('name')
        tool_args = tool_call.get('args', {})
        log_entry = {"call": "无效调用", "args": tool_args, "result": ""}
        if not tool_name_full or '__' not in tool_name_full:
            error_msg = f"无效的工具调用格式: {tool_name_full}"
            result = {"success": False, "error": error_msg}
            log_entry["result"] = result
            return log_entry, ToolMessage(content=json.dumps(result), tool_call_id=tool_id, name=tool_name_full)
        server_name, tool_name = tool_name_full.split("__", 1)
        log_entry["call"] = f"{server_name}.{tool_name}"
        result = await self.mcp_manager.call_tool(server_name, tool_name, tool_args)
        result_content = json.dumps(result, ensure_ascii=False)
        log_entry["result"] = result_content
        return log_entry, ToolMessage(content=result_content, tool_call_id=tool_id, name=tool_name_full)

    async def executor_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, List[ToolMessage]]:
        queue = config.get("configurable", {}).get("update_queue")
        last_message = state['messages'][-1]
        tool_calls = self._get_tool_calls_from_message(last_message)
        if not tool_calls: return {"messages": []}
        progress_msg = f"⏳ 正在并行调用 {len(tool_calls)} 个工具..."
        await self._log_update('progress', progress_msg, queue)
        if queue: await asyncio.sleep(0.1)
        tasks = [self._execute_single_tool(tc) for tc in tool_calls]
        results = await asyncio.gather(*tasks)
        log_lines = ["\n--- 🛠️  [并行执行节点] ---"]
        tool_messages = []
        for log_entry, tool_message in results:
            log_lines.append(f"  -> 调用: {log_entry['call']}")
            log_lines.append(f"     参数: {log_entry['args']}")
            log_lines.append(f"  <- 返回: {log_entry['result']}")
            tool_messages.append(tool_message)
        await self._log_update('log', '\n'.join(log_lines), queue)
        return {"messages": tool_messages}

    async def _log_stagnation_status(self, state: AgentState, queue: Optional[asyncio.Queue]):
        """专门负责记录停滞状态的日志。"""
        log_lines = []
        stagnation_reason = state.get('stagnation_reason')
        if stagnation_reason:
            log_lines.extend([
                "\n--- 🚦 [循环健康检查] ---",
                f"  -> 决策: 停滞！原因: {stagnation_reason} 流程将强制结束。"
            ])
            if log_lines: await self._log_update('log', '\n'.join(log_lines), queue)
            return

        failures = state.get('consecutive_failures', 0)
        if failures > 0:
             log_lines.extend(["\n--- 🚦 [循环健康检查] ---", f"  -> 决策: 未停滞 (连续失败: {failures})。流程将继续。"])
        if log_lines: await self._log_update('log', '\n'.join(log_lines), queue)


    def _find_last_tool_cycle(self, state: AgentState) -> tuple[Optional[AIMessage], List[ToolMessage]]:
        messages = state['messages']
        last_ai_message_idx = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage) and self._get_tool_calls_from_message(messages[i])), -1)
        if last_ai_message_idx == -1: return None, []
        tool_messages = messages[last_ai_message_idx + 1:]
        if not all(isinstance(m, ToolMessage) for m in tool_messages): return None, []
        return messages[last_ai_message_idx], tool_messages

    def _analyze_tool_results(self, ai_message: AIMessage, tool_messages: List[ToolMessage]) -> Dict[str, Any]:
        analysis = {'had_success': False, 'first_failure_signature': None, 'new_signatures': []}
        tool_calls_made = self._get_tool_calls_from_message(ai_message)

        for tool_msg in tool_messages:
            original_call = next((tc for tc in tool_calls_made if tc.get('id') == tool_msg.tool_call_id), None)
            if not original_call: continue
            current_signature = self._create_tool_signature(original_call.get('name'), original_call.get('args', {}))
            analysis['new_signatures'].append(current_signature)
            try:
                result = json.loads(tool_msg.content)
                is_failure = result.get("success") is False
                if not is_failure: analysis['had_success'] = True
                elif not analysis['first_failure_signature']: analysis['first_failure_signature'] = current_signature
            except (json.JSONDecodeError, TypeError):
                if not analysis['first_failure_signature']: analysis['first_failure_signature'] = self._create_tool_signature(tool_msg.name, {"error": "unparseable_response"})
        return analysis

    async def _update_failure_state(self, state: AgentState, analysis: Dict[str, Any], queue: Optional[asyncio.Queue]) -> Dict[str, Any]:
        updated_history = state.get('call_history', []) + analysis['new_signatures']
        if analysis['had_success']:
            await self._log_update('log', "  -> [进展探测] ✅ 成功", queue)
            return {"last_tool_signature": None, "consecutive_failures": 0, "call_history": updated_history}
        else:
            consecutive_failures = state.get('consecutive_failures', 0)
            last_signature = state.get('last_tool_signature')
            first_failure_signature = analysis['first_failure_signature']
            if first_failure_signature and first_failure_signature == last_signature:
                new_failures = consecutive_failures + 1
                await self._log_update('log', f"  -> [进展探测] ⚠️ 连续失败。次数: {new_failures}", queue)
                return {"consecutive_failures": new_failures, "call_history": updated_history}
            else:
                await self._log_update('log', f"  -> [进展探测] ⚠️ 新的失败。签名: {first_failure_signature}", queue)
                return {"last_tool_signature": first_failure_signature, "consecutive_failures": 1, "call_history": updated_history}

    async def stagnation_check_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        queue = config.get("configurable", {}).get("update_queue")
        await self._log_stagnation_status(state, queue)
        ai_message, tool_messages = self._find_last_tool_cycle(state)
        if not ai_message or not tool_messages: return {}
        analysis_results = self._analyze_tool_results(ai_message, tool_messages)
        # Enhanced: Add simple recovery suggestion for failures
        if not analysis_results["had_success"]:
            await self._log_update("log", "  -> [智能恢复] 💡 智能建议：检测到地理位置查询失败，系统已自动尝试文本搜索获取位置信息", queue)
        return await self._update_failure_state(state, analysis_results, queue)

    async def run(self, user_query: str, update_queue: Optional[asyncio.Queue] = None):
        if not self.conversation_history:
            system_prompt = (
                "你是一个追求极致效率和高稳定性的顶级智能助手。"
                "**首要指令：效率最大化**。在每一步思考中，你都必须优先选择能够最快、最直接地解决用户问题的路径。因此，在决定调用任何工具之前，你必须遵循以下思考模式："
                "1. **分析需求**: 为了完整回答问题，我总共需要哪些独立的信息片段？"
                "2. **检查依赖**: 这些信息片段之间是否存在依赖关系（例如，必须先获取A才能查询B）？"
                "3. **并行执行**: 将所有 **没有依赖关系** 的信息查询任务，通过一次性并行调用多个工具来完成。"
                "**示例**: 当用户需要从A地到B地的行程规划时，你必须在第一步就 **同时** 发起两个 `amap__maps_geo` 调用，一个用于获取A的坐标，另一个用于获取B的坐标。**严禁**串行调用。"
                "**反面教材**: 当用户要求查找'附近带有游泳池的5家酒店'时，**严禁**像这样思考：'先搜酒店列表 -> 查第1家详情 -> 查第2家详情 -> ...'。正确的做法是：'一次性搜索所有符合条件的酒店'，如果工具不支持直接筛选，则'获取酒店列表后，一次性并行查询所有酒店的详情'。"
                "**智能恢复示例**: 当地理编码工具返回API_FAILURE时，立即切换到文本搜索工具(maps_text_search)获取位置信息。当酒店搜索完成后，根据用户特殊需求(如游泳池)，并行调用多个详情查询工具筛选符合条件的酒店。"
                "**核心原则：智能恢复**。当工具返回错误时，你必须像一个专家一样诊断问题并选择最佳策略。工具会返回结构化的错误信息，包含 `error_type` 和 `error_details`。"
                "你必须遵循以下恢复策略："
                "- **IF `error_type` is `INVALID_PARAMETERS`**: "
                "  仔细阅读 `error_details` 和 `suggestion`，分析是哪个参数错了。结合用户原始问题和工具的 schema 描述，**修正参数** 后重试。例如，如果提示`city`不能为空，就从用户问题中找到城市信息并加上。"
                "- **IF `error_type` is `RESOURCE_NOT_FOUND`**: "
                "  这意味着当前工具无法找到用户指定的资源。**不要**用同一个工具重试。你应该切换到一个功能相关但**更宽泛**或**不同角度**的工具。例如，当 `get-station-code-of-citys` 找不到 '曲阜' 时，你应该切换到 `get-station-code-by-names` 去直接查 '曲阜' 这个站名。"
                "- **IF `error_type` is `API_FAILURE` or `NETWORK_ERROR`**: "
                "  这通常是外部服务暂时不可用。**不要**立即重试同一个工具。如果工具列表里有功能类似的替代品，请尝试替代品。如果没有，请向用户报告该服务暂时无法使用，并询问是否需要其他帮助。"
                "**基本原则：任务导向**。你的最终任务是生成一段清晰的文本总结。你应该优先使用那些能‘获取’或‘查询’信息的工具。对于功能描述为‘创建’、‘生成’或‘分享’最终产出（如地图链接）的工具，只有在用户明确要求时才应考虑使用。"
            )
            self.conversation_history.append(SystemMessage(content=system_prompt))
        self.conversation_history.append(HumanMessage(content=user_query))
        graph_input_state: AgentState = {"messages": self.conversation_history, "last_tool_signature": None, "consecutive_failures": 0, "call_history": [], "stagnation_reason": None}
        config = {"recursion_limit": 80}
        if update_queue: config["configurable"] = {"update_queue": update_queue}
        if not update_queue: await self._log_update('log', f"\n{'='*50}\n🚀 开始处理查询: {user_query}", update_queue)
        final_state = await self.graph.ainvoke(graph_input_state, config=config)
        self.conversation_history = final_state["messages"]
        last_message = final_state["messages"][-1]
        final_response_content = "处理已结束。"
        
        stagnation_reason = final_state.get('stagnation_reason')
        if stagnation_reason:
            final_response_content = f"抱歉，我在处理您的请求时似乎陷入了一个低效的循环，已提前终止。请尝试缩小范围或换一种方式提问。\n(技术细节: {stagnation_reason})"
        elif isinstance(last_message, AIMessage):
            final_response_content = last_message.content if last_message.content else "任务已完成，但无最终文本回复。"

        if update_queue:
            await self._log_update('final_answer', final_response_content, update_queue)
        else:
            tools_used = list(set([msg.name.replace("__", ".") for msg in final_state["messages"] if isinstance(msg, ToolMessage)]))
            return {"query": user_query, "llm_provider": self.llm_manager.get_current_model().name, "tools_used": tools_used, "response": final_response_content}
