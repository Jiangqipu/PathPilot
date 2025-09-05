import sys
import os
import json
import hashlib
import asyncio
from collections import Counter
from typing import List, Dict, Any, TypedDict, Annotated, Optional
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse # 新增导入

from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, BaseMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager

# 状态定义
class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    last_tool_signature: str | None
    consecutive_failures: int
    call_history: List[str]

# ==============================================================================
# LangGraphApp 类 - 最终版
# ==============================================================================
class LangGraphApp:
    def __init__(self, llm_manager: UnifiedLLMManager, mcp_manager: MultiMCPManager, max_consecutive_failures: int = 2, repetition_window: int = 4):
        self.llm_manager = llm_manager
        self.mcp_manager = mcp_manager
        self.max_consecutive_failures = max_consecutive_failures
        self.repetition_window = repetition_window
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

    # --- 辅助函数 ---
    def _get_tool_calls_from_message(self, msg: BaseMessage) -> List[Dict]:
        raw_tool_calls = getattr(msg, 'tool_calls', []) or getattr(msg, 'additional_kwargs', {}).get('tool_calls', [])
        if not raw_tool_calls: return []
        if isinstance(raw_tool_calls[0], dict): return raw_tool_calls
        return [tc.dict() for tc in raw_tool_calls]

    def _create_tool_signature(self, tool_name_full: str, tool_args: Dict) -> str: # <-- 核心修改点 1
        sorted_args_str = json.dumps(tool_args, sort_keys=True)
        return f"{tool_name_full}|{sorted_args_str}"

    def _summarize_message_for_log(self, msg: BaseMessage) -> str:
        if isinstance(msg, SystemMessage): return f"  -> 🧠 System: {msg.content[:100]}{'...' if len(msg.content) > 100 else ''}"
        if isinstance(msg, HumanMessage): return f"  -> 👤 Human: {msg.content[:100]}{'...' if len(msg.content) > 100 else ''}"
        elif isinstance(msg, AIMessage):
            tool_calls = self._get_tool_calls_from_message(msg)
            if tool_calls:
                # 使用完整的工具名称进行日志记录
                tool_names = [tc.get('name', 'unknown').replace('__', '.') for tc in tool_calls] # <-- 核心修改点 2
                return f"  -> 🤖 AI -> 🛠️  Requesting Tools: [{', '.join(tool_names)}]"
            else: return f"  -> 🤖 AI: {msg.content[:100]}{'...' if len(msg.content) > 100 else ''}"
        elif isinstance(msg, ToolMessage):
            content_str, first_line = str(msg.content), ""
            if content_str: first_line = content_str.split('\\n')[0].split('\n')[0]
            summary = f"{first_line[:120]}{'...' if len(first_line) > 120 else ''}"
            # 使用完整的工具名称进行日志记录
            return f"  -> 🛠️  Tool Return ({msg.name.replace('__', '.')[:30]}): {summary}" # <-- 核心修改点 3
        return "  -> ❔ Unknown Message"

    # --- 决策函数 ---
    def should_continue(self, state: AgentState, config: RunnableConfig) -> str:
        return "continue" if self._get_tool_calls_from_message(state['messages'][-1]) else "end"
        
    def check_for_stagnation(self, state: AgentState, config: RunnableConfig) -> str:
        failures = state.get('consecutive_failures', 0)
        if failures >= self.max_consecutive_failures: return "stagnate"
        history = state.get('call_history', [])
        # 检查重复调用，使用完整的工具签名
        if len(history) >= self.repetition_window and any(c > 1 for c in Counter(history[-self.repetition_window:]).values()): # <-- 核心修改点 4
            return "stagnate"
        return "continue"

    # --- 逻辑节点 ---
    async def router_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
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
        for msg in unique_msgs_for_log: log_lines.append(self._summarize_message_for_log(msg))
        
        # 构建提供给 LLM 的工具列表，保持原有的 server__tool_name 格式
        tools_for_llm = []
        for server, tool_dict in self.mcp_manager.tools_cache.items():
            for tool_name, info in tool_dict.items():
                tools_for_llm.append({
                    "type": "function", 
                    "function": {
                        "name": f"{server}__{tool_name}", # LLM 期望的格式
                        "description": info.get("description"), 
                        "parameters": info.get("schema")
                    }
                })
        
        response = await self.llm_manager.tool_router_completion(messages=state['messages'], tools=tools_for_llm)
        tool_calls = self._get_tool_calls_from_message(response)
        if tool_calls:
            # 日志中使用易读的格式
            tool_names = [tc.get('name', 'unknown_tool').replace("__", ".") for tc in tool_calls]
            log_lines.append(f"  <- 决策: 调用工具 -> [{', '.join(tool_names)}]")
        else:
            log_lines.append("  <- 决策: 信息充足，生成最终回答")
            await self._log_update('progress', '💬 正在生成最终回答...', queue)
        await self._log_update('log', '\n'.join(log_lines), queue)
        return {"messages": [response]}

    async def executor_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, List[ToolMessage]]:
        queue = config.get("configurable", {}).get("update_queue")
        log_lines = ["\n--- 🛠️  [执行节点] ---"]
        last_message = state['messages'][-1]
        tool_call_results = []
        tool_calls = self._get_tool_calls_from_message(last_message)
        for i, tool_call in enumerate(tool_calls):
            tool_id, tool_name_full, tool_args = tool_call.get('id'), tool_call.get('name'), tool_call.get('args', {})
            if not tool_name_full or '__' not in tool_name_full: # 确保工具名称包含服务器前缀
                log_lines.append(f"  -> ❌ 无效工具调用格式: {tool_name_full}")
                tool_call_results.append(ToolMessage(content=json.dumps({"success": False, "error": "Invalid tool call format"}), tool_call_id=tool_id, name=tool_name_full))
                continue

            server_name, tool_name = tool_name_full.split("__", 1) # 只分割一次
            
            progress_msg = f"⏳ 正在调用: {server_name}.{tool_name} ({i+1}/{len(tool_calls)})..."
            await self._log_update('progress', progress_msg, queue)
            # 核心修复点：给UI一点呼吸的时间
            if queue: await asyncio.sleep(0.1)

            log_lines.append(f"  -> 正在调用: {server_name}.{tool_name}")
            log_lines.append(f"     参数: {tool_args}")
            result = await self.mcp_manager.call_tool(server_name, tool_name, tool_args)
            result_content = json.dumps(result, ensure_ascii=False)
            log_lines.append(f"  <- 工具返回: {result_content}")
            tool_call_results.append(ToolMessage(content=result_content, tool_call_id=tool_id, name=tool_name_full))
        await self._log_update('log', '\n'.join(log_lines), queue)
        return {"messages": tool_call_results}

    async def stagnation_check_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        queue = config.get("configurable", {}).get("update_queue")
        failures = state.get('consecutive_failures', 0)
        log_lines = []
        if failures >= self.max_consecutive_failures:
            log_lines.extend(["\n--- 🚦 [循环健康检查] ---", f"  -> 决策: 停滞！连续失败达到 {failures} 次上限。流程将强制结束。"])
        else:
            history = state.get('call_history', [])
            if len(history) >= self.repetition_window and any(c > 1 for c in Counter(history[-self.repetition_window:]).values()):
                log_lines.extend(["\n--- 🚦 [循环健康检查] ---", f"  -> 决策: 停滞！在最近 {self.repetition_window} 次调用中检测到重复行为。流程将强制结束。"])
            elif failures > 0:
                log_lines.extend(["\n--- 🚦 [循环健康检查] ---", f"  -> 决策: 未停滞 (连续失败: {failures})。流程将继续。"])
        if log_lines: await self._log_update('log', '\n'.join(log_lines), queue)
        
        last_ai_message_idx = next((i for i in range(len(state['messages']) - 1, -1, -1) if isinstance(state['messages'][i], AIMessage) and self._get_tool_calls_from_message(state['messages'][i])), -1)
        if last_ai_message_idx == -1: 
            return {"consecutive_failures": state.get('consecutive_failures', 0), "last_tool_signature": state.get('last_tool_signature'), "call_history": state.get('call_history', [])} # 返回当前状态，避免无工具调用时报错
        
        ai_message, tool_messages = state['messages'][last_ai_message_idx], state['messages'][last_ai_message_idx + 1:]
        
        # 确保只有在有ToolMessage时才进行后续处理
        if not tool_messages or not all(isinstance(m, ToolMessage) for m in tool_messages): 
            return {"consecutive_failures": state.get('consecutive_failures', 0), "last_tool_signature": state.get('last_tool_signature'), "call_history": state.get('call_history', [])}

        last_signature, call_history = state.get('last_tool_signature'), state.get('call_history', [])
        batch_had_success, first_failure_signature, new_signatures = False, None, []
        tool_calls_made = self._get_tool_calls_from_message(ai_message)
        
        for tool_msg in tool_messages:
            original_call = next((tc for tc in tool_calls_made if tc.get('id') == tool_msg.tool_call_id), None)
            if not original_call: continue
            
            # 使用完整的工具名称和参数创建签名
            current_signature = self._create_tool_signature(original_call.get('name'), original_call.get('args', {})) # <-- 核心修改点 5
            new_signatures.append(current_signature)
            
            try:
                result = json.loads(tool_msg.content)
                is_failure = result.get("success") is False or (isinstance(result.get("result"), str) and ("失败" in result.get("result") or "error" in result.get("result").lower()))
                if not is_failure: batch_had_success = True
                elif not first_failure_signature: first_failure_signature = current_signature
            except Exception: # 如果工具返回内容无法解析为JSON
                is_failure = True
                if not first_failure_signature: 
                    # 使用工具的全名和内容作为签名的一部分
                    first_failure_signature = self._create_tool_signature(tool_msg.name, {"error_response": tool_msg.content[:50]}) # <-- 核心修改点 6
                
        updated_history = call_history + new_signatures
        
        if batch_had_success:
            await self._log_update('log', "  -> [进展探测] ✅ 成功", queue)
            return {"last_tool_signature": None, "consecutive_failures": 0, "call_history": updated_history}
        else:
            consecutive_failures = state.get('consecutive_failures', 0)
            if first_failure_signature and first_failure_signature == last_signature:
                new_failures = consecutive_failures + 1
                await self._log_update('log', f"  -> [进展探测] ⚠️ 连续失败。次数: {new_failures}", queue)
                return {"consecutive_failures": new_failures, "call_history": updated_history}
            else:
                await self._log_update('log', f"  -> [进展探测] ⚠️ 新的失败。签名: {first_failure_signature}", queue)
                return {"last_tool_signature": first_failure_signature, "consecutive_failures": 1, "call_history": updated_history}

    async def run(self, user_query: str, update_queue: Optional[asyncio.Queue] = None):
        if not self.conversation_history:
            system_prompt = (
                "你是一个顶级的智能助手，任务是精确完整地回答用户问题。"
                "核心原则1：当一个用于获取特定信息的工具（如地理编码）失败时，你应该主动分析工具列表，并切换到一个功能相似但更宽泛的工具（如文本或关键词搜索）来达成同样的目标。"
                "核心原则2：你的最终任务是生成一段清晰的文本总结。你应该优先使用那些能‘获取’或‘查询’信息的工具。对于那些功能描述为‘创建’、‘生成’或‘分享’最终产出（如地图链接）的工具，只有在用户明确要求时才应考虑使用。"
            )
            self.conversation_history.append(SystemMessage(content=system_prompt))
        self.conversation_history.append(HumanMessage(content=user_query))
        graph_input_state: AgentState = {"messages": self.conversation_history, "last_tool_signature": None, "consecutive_failures": 0, "call_history": []}
        config = {"recursion_limit": 50}
        if update_queue: config["configurable"] = {"update_queue": update_queue}
        if not update_queue: await self._log_update('log', f"\n{'='*50}\n🚀 开始处理查询: {user_query}", update_queue)
        final_state = await self.graph.ainvoke(graph_input_state, config=config)
        self.conversation_history = final_state["messages"]
        last_message = final_state["messages"][-1]
        final_response_content = "处理已结束。"
        if final_state.get('__end__') == 'stagnate':
             final_response_content = "抱歉，我在处理请求时遇到了障碍，已提前终止。请尝试换一种方式提问。"
        elif isinstance(last_message, AIMessage):
            final_response_content = last_message.content if last_message.content else "任务已完成，但无最终文本回复。"
        if update_queue:
            await self._log_update('final_answer', final_response_content, update_queue)
        else:
            tools_used = list(set([msg.name.replace("__", ".") for msg in final_state["messages"] if isinstance(msg, ToolMessage)]))
            return {"query": user_query, "llm_provider": self.llm_manager.get_current_model().name, "tools_used": tools_used, "response": final_response_content}

