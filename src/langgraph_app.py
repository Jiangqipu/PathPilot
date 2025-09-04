import sys
import os
import json
import hashlib
from typing import List, Dict, Any, TypedDict, Annotated
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, BaseMessage

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager

# 状态定义保持不变
class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    last_tool_signature: str | None
    consecutive_failures: int
    message_count_at_last_router: int

# ==============================================================================
# LangGraphApp 类 - 输出优化
# ==============================================================================
class LangGraphApp:
    def __init__(self, llm_manager: UnifiedLLMManager, mcp_manager: MultiMCPManager, max_consecutive_failures: int = 3):
        self.llm_manager = llm_manager
        self.mcp_manager = mcp_manager
        self.max_consecutive_failures = max_consecutive_failures
        self.graph = self._build_graph()
        self.conversation_history: List[BaseMessage] = []

    def clear_history(self):
        self.conversation_history = []
        print("\n✨ 已清空对话历史，让我们开始一段全新的对话吧！\n")

    def _build_graph(self):
        # 图的布线保持不变
        workflow = StateGraph(AgentState)
        workflow.add_node("llm_router", self.llm_router_node)
        workflow.add_node("tool_executor", self.tool_executor_node)
        workflow.add_node("stagnation_check", self.stagnation_check_node)
        workflow.set_entry_point("llm_router")
        workflow.add_conditional_edges("llm_router", self.should_continue, {"continue": "tool_executor", "end": END})
        workflow.add_edge("tool_executor", "stagnation_check")
        workflow.add_conditional_edges("stagnation_check", self.check_for_stagnation, {"continue": "llm_router", "stagnate": END})
        return workflow.compile()

    # --- 辅助函数 ---
    def _get_tool_calls_from_message(self, msg: BaseMessage) -> List[Dict]:
        raw_tool_calls = getattr(msg, 'tool_calls', []) or getattr(msg, 'additional_kwargs', {}).get('tool_calls', [])
        if not raw_tool_calls: return []
        if isinstance(raw_tool_calls[0], dict): return raw_tool_calls
        return [tc.dict() for tc in raw_tool_calls]

    def _create_tool_signature(self, tool_name: str, tool_args: Dict) -> str:
        sorted_args_str = json.dumps(tool_args, sort_keys=True)
        return f"{tool_name}|{sorted_args_str}"

    def _summarize_message_for_log(self, msg: BaseMessage) -> str:
        if isinstance(msg, HumanMessage): return f"  -> 👤 Human: {msg.content[:100]}{'...' if len(msg.content) > 100 else ''}"
        elif isinstance(msg, AIMessage):
            tool_calls = self._get_tool_calls_from_message(msg)
            if tool_calls:
                tool_names = [tc.get('name', 'unknown').replace('__', '.') for tc in tool_calls]
                return f"  -> 🤖 AI -> 🛠️  Requesting Tools: [{', '.join(tool_names)}]"
            else: return f"  -> 🤖 AI: {msg.content[:100]}{'...' if len(msg.content) > 100 else ''}"
        elif isinstance(msg, ToolMessage):
            content_str, first_line = str(msg.content), ""
            if content_str: first_line = content_str.split('\\n')[0].split('\n')[0]
            summary = f"{first_line[:120]}{'...' if len(first_line) > 120 else ''}"
            return f"  -> 🛠️  Tool Return ({msg.name.replace('__', '.')[:30]}): {summary}"
        return "  -> ❔ Unknown Message"

    # --- 图的决策函数 (Conditional Edges) ---
    def should_continue(self, state: AgentState) -> str:
        """[已优化] 移除冗余日志，成为一个安静的决策者。"""
        if self._get_tool_calls_from_message(state['messages'][-1]):
            return "continue"
        else:
            return "end"

    def check_for_stagnation(self, state: AgentState) -> str:
        """[已优化] 只在出现连续失败时才打印健康检查日志。"""
        failures = state.get('consecutive_failures', 0)
        if failures > 0:
            print(f"\n--- 🚦 [循环健康检查] ---")
            if failures >= self.max_consecutive_failures:
                print(f"  -> 决策: 停滞！连续失败达到 {failures} 次上限。流程将强制结束。")
                return "stagnate"
            else:
                print(f"  -> 决策: 未停滞 (连续失败: {failures})。流程将继续。")
        return "continue"

    # --- 逻辑节点 (Logic Nodes) ---
    async def stagnation_check_node(self, state: AgentState) -> Dict[str, Any]:
        """[已优化] 使用图标来表示停滞检测结果。"""
        last_ai_message_idx = -1
        for i in range(len(state['messages']) - 1, -1, -1):
            if isinstance(state['messages'][i], AIMessage) and self._get_tool_calls_from_message(state['messages'][i]): last_ai_message_idx = i; break
        if last_ai_message_idx == -1: return {}
        ai_message, tool_messages = state['messages'][last_ai_message_idx], state['messages'][last_ai_message_idx + 1:]
        if not tool_messages or not all(isinstance(m, ToolMessage) for m in tool_messages): return {}
        last_signature, consecutive_failures = state.get('last_tool_signature'), state.get('consecutive_failures', 0)
        batch_had_success, first_failure_signature = False, None
        for tool_msg in tool_messages:
            try:
                result = json.loads(tool_msg.content)
                is_failure = result.get("success") is False or (isinstance(result.get("result"), str) and ("失败" in result.get("result") or "error" in result.get("result").lower()))
                if not is_failure: batch_had_success = True; break
                elif not first_failure_signature:
                    tool_calls = self._get_tool_calls_from_message(ai_message)
                    original_call = next((tc for tc in tool_calls if tc.get('id') == tool_msg.tool_call_id), None)
                    if original_call: first_failure_signature = self._create_tool_signature(original_call.get('name'), original_call.get('args', {}))
            except Exception:
                if not first_failure_signature: first_failure_signature = self._create_tool_signature(tool_msg.name, {"error": "unparseable_response"})
        if batch_had_success:
            print("  -> [停滞检测] ✅ 成功，重置失败计数器。")
            return {"last_tool_signature": None, "consecutive_failures": 0}
        else:
            if first_failure_signature and first_failure_signature == last_signature:
                new_failures = consecutive_failures + 1
                print(f"  -> [停滞检测] ⚠️ 连续失败。签名: {first_failure_signature}, 次数: {new_failures}")
                return {"consecutive_failures": new_failures}
            else:
                print(f"  -> [停滞检测] ⚠️ 新的失败。签名: {first_failure_signature}, 次数: 1")
                return {"last_tool_signature": first_failure_signature, "consecutive_failures": 1}

    async def llm_router_node(self, state: AgentState) -> Dict[str, Any]:
        """[已优化] 节点图标更新，并将决策日志合并于此。"""
        print("\n--- 🧠 [路由节点] ---")
        last_count = state.get('message_count_at_last_router', 0)
        new_messages = state['messages'][last_count:]
        print(f"  -> 输入: {len(new_messages)} 条新消息 (共 {len(state['messages'])} 条)")
        for msg in new_messages: print(self._summarize_message_for_log(msg))
        tools_for_llm = [{"type": "function", "function": {"name": f"{server}__{tool_name}", "description": info.get("description"), "parameters": info.get("schema")}} for server, tool_dict in self.mcp_manager.tools_cache.items() for tool_name, info in tool_dict.items()]
        response = await self.llm_manager.tool_router_completion(messages=state['messages'], tools=tools_for_llm)
        tool_calls = self._get_tool_calls_from_message(response)
        if tool_calls:
            tool_names = [tc.get('name', 'unknown_tool').replace("__", ".") for tc in tool_calls]
            print(f"  <- 决策: 调用工具 -> [{', '.join(tool_names)}]")
        else: print("  <- 决策: 直接生成最终回答")
        return {"messages": [response], "message_count_at_last_router": len(state['messages'])}

    async def tool_executor_node(self, state: AgentState) -> Dict[str, List[ToolMessage]]:
        # 节点图标保持不变
        print("\n--- 🛠️  [执行节点] ---")
        last_message = state['messages'][-1]
        tool_call_results = []
        tool_calls = self._get_tool_calls_from_message(last_message)
        for tool_call in tool_calls:
            tool_id, tool_name_full, tool_args = tool_call.get('id'), tool_call.get('name'), tool_call.get('args', {})
            if not tool_name_full: continue
            server_name, tool_name = tool_name_full.split("__")
            print(f"  -> 正在调用: {server_name}.{tool_name}")
            print(f"     参数: {tool_args}")
            result = await self.mcp_manager.call_tool(server_name, tool_name, tool_args)
            result_content = json.dumps(result, ensure_ascii=False)
            print(f"  <- 工具返回: {result_content}")
            tool_call_results.append(ToolMessage(content=result_content, tool_call_id=tool_id, name=tool_name_full))
        return {"messages": tool_call_results}

    async def run(self, user_query: str) -> Dict[str, Any]:
        # 该方法逻辑保持不变
        self.conversation_history.append(HumanMessage(content=user_query))
        graph_input_state: AgentState = {"messages": self.conversation_history, "last_tool_signature": None, "consecutive_failures": 0, "message_count_at_last_router": len(self.conversation_history) - 1}
        print(f"\n{'='*50}\n🚀 开始处理查询: {user_query}")
        final_state = await self.graph.ainvoke(graph_input_state, {"recursion_limit": 50})
        self.conversation_history = final_state["messages"]
        final_response_content = "处理已结束。"
        last_message = final_state["messages"][-1]
        if final_state.get('consecutive_failures', 0) >= self.max_consecutive_failures:
            signature = final_state.get('last_tool_signature', 'unknown_tool|{}')
            tool_name = signature.split('|')[0].replace('__', '.')
            final_response_content = (f"抱歉，我在处理您的请求时遇到了一个无法解决的障碍。\n具体来说，我在反复尝试使用工具 '{tool_name}' 时持续遇到失败。\n这可能是一个暂时的网络问题或输入地址无法识别。请您稍后重试或尝试换一种问法。")
        elif isinstance(last_message, AIMessage):
            final_response_content = last_message.content if last_message.content else "任务已完成，但无最终文本回复。"
        tools_used = list(set([msg.name.replace("__", ".") for msg in final_state["messages"] if isinstance(msg, ToolMessage)]))
        return {"query": user_query, "llm_provider": self.llm_manager.get_current_model().name, "tools_used": tools_used, "response": final_response_content}
