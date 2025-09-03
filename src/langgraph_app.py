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

# ==============================================================================
# 1. 状态增强 (State Augmentation) - 保持不变
# ==============================================================================
class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    last_tool_signature: str | None
    consecutive_failures: int

# ==============================================================================
# LangGraphApp 类 - 核心修复与重构
# ==============================================================================
class LangGraphApp:
    def __init__(self, llm_manager: UnifiedLLMManager, mcp_manager: MultiMCPManager, max_consecutive_failures: int = 3):
        self.llm_manager = llm_manager
        self.mcp_manager = mcp_manager
        self.max_consecutive_failures = max_consecutive_failures
        self.graph = self._build_graph()

    # ==============================================================================
    # 2. 图的布线 (Graph Wiring) - 保持不变
    # ==============================================================================
    def _build_graph(self):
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
        """健壮地从消息中提取tool_calls，并统一返回为字典列表。"""
        raw_tool_calls = getattr(msg, 'tool_calls', []) or getattr(msg, 'additional_kwargs', {}).get('tool_calls', [])
        if not raw_tool_calls: return []
        if isinstance(raw_tool_calls[0], dict): return raw_tool_calls
        return [tc.dict() for tc in raw_tool_calls]

    def _create_tool_signature(self, tool_name: str, tool_args: Dict) -> str:
        sorted_args_str = json.dumps(tool_args, sort_keys=True)
        return f"{tool_name}|{sorted_args_str}"

    # --- 图的决策函数 (Conditional Edges) ---
    def should_continue(self, state: AgentState) -> str:
        print("\n--- [Graph 决策] ---")
        if self._get_tool_calls_from_message(state['messages'][-1]):
            print("  -> 决策: 检测到工具调用请求，流程将继续 (continue)")
            return "continue"
        else:
            print("  -> 决策: 未检测到工具调用，流程将结束 (end)")
            return "end"

    def check_for_stagnation(self, state: AgentState) -> str:
        print("\n--- [循环健康检查] ---")
        failures = state.get('consecutive_failures', 0)
        if failures >= self.max_consecutive_failures:
            print(f"  -> 决策: 检测到停滞！同一个工具连续失败 {failures} 次。流程将强制结束 (stagnate)")
            return "stagnate"
        else:
            print(f"  -> 决策: 未检测到停滞 (连续失败: {failures})。流程将继续 (continue)")
            return "continue"

    # ==============================================================================
    # 3. 逻辑节点 (Logic Nodes) - 核心修复
    # ==============================================================================
    async def stagnation_check_node(self, state: AgentState) -> Dict[str, Any]:
        """
        [已重构] 健壮地检查上一步所有工具调用的结果，并更新停滞计数器。
        """
        last_ai_message_idx = -1
        for i in range(len(state['messages']) - 1, -1, -1):
            if isinstance(state['messages'][i], AIMessage):
                last_ai_message_idx = i
                break
        
        if last_ai_message_idx == -1: return {}

        ai_message = state['messages'][last_ai_message_idx]
        tool_messages = state['messages'][last_ai_message_idx + 1:]

        if not tool_messages or not all(isinstance(m, ToolMessage) for m in tool_messages): return {}

        last_signature = state.get('last_tool_signature')
        consecutive_failures = state.get('consecutive_failures', 0)
        
        batch_had_success = False
        first_failure_signature = None
        
        for tool_msg in tool_messages:
            try:
                result = json.loads(tool_msg.content)
                is_failure = result.get("success") is False or (isinstance(result.get("result"), str) and ("失败" in result.get("result") or "error" in result.get("result").lower()))
                
                if not is_failure:
                    batch_had_success = True
                    break
                elif not first_failure_signature:
                    tool_calls = self._get_tool_calls_from_message(ai_message)
                    original_call = next((tc for tc in tool_calls if tc.get('id') == tool_msg.tool_call_id), None)
                    if original_call:
                        tool_name = original_call.get('name')
                        tool_args = original_call.get('args', {})
                        first_failure_signature = self._create_tool_signature(tool_name, tool_args)
            except Exception:
                if not first_failure_signature:
                    first_failure_signature = self._create_tool_signature(tool_msg.name, {"error": "unparseable_response"})
        
        if batch_had_success:
            print("  -> [停滞检测]: 批处理中至少有一个工具调用成功，重置失败计数器。")
            return {"last_tool_signature": None, "consecutive_failures": 0}
        else:
            if first_failure_signature and first_failure_signature == last_signature:
                new_failures = consecutive_failures + 1
                print(f"  -> [停滞检测]: 检测到连续失败。签名: {first_failure_signature}, 次数: {new_failures}")
                return {"consecutive_failures": new_failures}
            else:
                print(f"  -> [停滞检测]: 检测到新的失败。签名: {first_failure_signature}, 次数: 1")
                return {"last_tool_signature": first_failure_signature, "consecutive_failures": 1}

    async def llm_router_node(self, state: AgentState) -> Dict[str, List[BaseMessage]]:
        print("\n--- 🤔 [路由节点] ---")
        print(f"  -> 输入: {len(state['messages'])} 条历史消息")
        tools_for_llm = [{
            "type": "function",
            "function": {"name": f"{server}__{tool_name}", "description": info.get("description"), "parameters": info.get("schema")}
        } for server, tool_dict in self.mcp_manager.tools_cache.items() for tool_name, info in tool_dict.items()]
        
        response = await self.llm_manager.tool_router_completion(messages=state['messages'], tools=tools_for_llm)
        
        tool_calls = self._get_tool_calls_from_message(response)
        if tool_calls:
            # [已修复] 从正确的 'name' 字段获取工具名
            tool_names = [tc.get('name', 'unknown_tool').replace("__", ".") for tc in tool_calls]
            print(f"  <- AI 决策: 调用工具 -> [{', '.join(tool_names)}]")
        else:
            print("  <- AI 决策: 直接生成最终回答")
        return {"messages": [response]}

    async def tool_executor_node(self, state: AgentState) -> Dict[str, List[ToolMessage]]:
        print("\n--- 🛠️ [执行节点] ---")
        last_message = state['messages'][-1]
        tool_call_results = []
        tool_calls = self._get_tool_calls_from_message(last_message)
        
        for tool_call in tool_calls:
            # [已修复] 直接从已统一的字典格式中获取 'name' 和 'args'
            tool_id = tool_call.get('id')
            tool_name_full = tool_call.get('name')
            tool_args = tool_call.get('args', {})

            if not tool_name_full: continue

            server_name, tool_name = tool_name_full.split("__")
            print(f"  -> 正在调用: {server_name}.{tool_name}")
            print(f"     参数: {tool_args}")
            
            result = await self.mcp_manager.call_tool(server_name, tool_name, tool_args)
            result_content = json.dumps(result, ensure_ascii=False)
            print(f"  <- 工具返回: {result_content}")
            
            tool_call_results.append(ToolMessage(content=result_content, tool_call_id=tool_id, name=tool_name_full))
        return {"messages": tool_call_results}

    # ==============================================================================
    # 4. 运行入口 - 保持不变
    # ==============================================================================
    async def run(self, user_query: str) -> Dict[str, Any]:
        initial_state: AgentState = {
            "messages": [HumanMessage(content=user_query)],
            "last_tool_signature": None,
            "consecutive_failures": 0
        }
        
        print(f"\n{'='*50}\n🚀 开始处理查询: {user_query}")
        
        final_state = await self.graph.ainvoke(initial_state, {"recursion_limit": 50})

        final_response_content = "处理已结束。"
        last_message = final_state["messages"][-1]
        
        if final_state.get('consecutive_failures', 0) >= self.max_consecutive_failures:
            signature = final_state.get('last_tool_signature', 'unknown_tool|{}')
            tool_name = signature.split('|')[0].replace('__', '.')
            final_response_content = (
                f"抱歉，我在处理您的请求时遇到了一个无法解决的障碍。\n"
                f"具体来说，我在反复尝试使用工具 '{tool_name}' 时持续遇到失败。\n"
                "这可能是一个暂时的网络问题或输入地址无法识别。请您稍后重试或尝试换一种问法。"
            )
        elif isinstance(last_message, AIMessage):
            final_response_content = last_message.content if last_message.content else "任务已完成，但无最终文本回复。"

        tools_used = list(set([msg.name.replace("__", ".") for msg in final_state["messages"] if isinstance(msg, ToolMessage)]))
        
        return {
            "query": user_query,
            "llm_provider": self.llm_manager.get_current_model().name,
            "tools_used": tools_used,
            "response": final_response_content,
        }
