import sys
import os
import json
from typing import List, Dict, Any, TypedDict, Annotated
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, BaseMessage

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager

class AgentState(TypedDict):
    messages: Annotated[list, add_messages]

class LangGraphApp:
    def __init__(self, llm_manager: UnifiedLLMManager, mcp_manager: MultiMCPManager):
        self.llm_manager = llm_manager
        self.mcp_manager = mcp_manager
        self.graph = self._build_graph()

    def _build_graph(self):
        workflow = StateGraph(AgentState)
        workflow.add_node("llm_router", self.llm_router_node)
        workflow.add_node("tool_executor", self.tool_executor_node)
        workflow.set_entry_point("llm_router")
        workflow.add_edge("tool_executor", "llm_router")
        workflow.add_conditional_edges("llm_router", self.should_continue, {"continue": "tool_executor", "end": END})
        return workflow.compile()

    def _get_tool_calls_from_message(self, msg: BaseMessage) -> List[Any]:
        """一个健壮的函数，用于从任何消息中提取 tool_calls 列表（保证返回列表）"""
        if hasattr(msg, 'tool_calls') and msg.tool_calls:
            return msg.tool_calls
        if hasattr(msg, 'additional_kwargs') and "tool_calls" in msg.additional_kwargs:
            return msg.additional_kwargs["tool_calls"]
        return []

    def should_continue(self, state: AgentState) -> str:
        """决策：是继续调用工具，还是结束并回答"""
        print("\n--- [Graph 决策] ---")
        last_message = state['messages'][-1]
        if self._get_tool_calls_from_message(last_message):
            print("  -> 决策: 检测到工具调用请求，流程将继续 (continue)")
            return "continue"
        else:
            print("  -> 决策: 未检测到工具调用，流程将结束 (end)")
            return "end"

    async def llm_router_node(self, state: AgentState) -> AgentState:
        """Agent 的“大脑”：在每一轮对话中，根据现有信息，决定下一步是调用工具，还是直接回答"""
        print("\n--- 🤔 [路由节点] ---")
        print(f"  -> 输入: {len(state['messages'])} 条历史消息")
        
        tools_for_llm = []
        for server, tool_dict in self.mcp_manager.tools_cache.items():
            for tool_name, tool_info in tool_dict.items():
                tools_for_llm.append({
                    "type": "function",
                    "function": {"name": f"{server}__{tool_name}", "description": tool_info.get("description"), "parameters": tool_info.get("schema")}
                })
        
        response = await self.llm_manager.tool_router_completion(messages=state['messages'], tools=tools_for_llm)
        
        tool_calls = self._get_tool_calls_from_message(response)
        if tool_calls:
            tool_names = []
            for tc in tool_calls:
                # 健壮地处理对象或字典
                name = tc.name if hasattr(tc, 'name') else (tc.get('name') or (tc.get('function', {}) if isinstance(tc.get('function'), dict) else {}).get('name', 'unknown_tool'))
                tool_names.append(name.replace("__", "."))
            print(f"  <- AI 决策: 调用工具 -> [{', '.join(tool_names)}]")
        else:
            print("  <- AI 决策: 直接生成最终回答")
            
        return {"messages": [response]}

    async def tool_executor_node(self, state: AgentState) -> AgentState:
        """工具执行器：忠实地执行 LLM 在上一轮请求的所有工具"""
        print("\n--- 🛠️ [执行节点] ---")
        last_message = state['messages'][-1]
        tool_call_results = []
        
        tool_calls = self._get_tool_calls_from_message(last_message)

        for tool_call in tool_calls:
            # *** 终极修复：健壮地处理对象或字典 ***
            tool_id = tool_call.id if hasattr(tool_call, 'id') else tool_call.get('id')
            
            # 关键：从这里开始，我们只处理字典格式，因为这是 LangGraph 在循环中传递的格式
            if isinstance(tool_call, dict):
                # DeepSeek/OpenAI v1+ API 响应格式
                if 'function' in tool_call and isinstance(tool_call['function'], dict):
                    tool_name_full = tool_call['function'].get('name')
                    tool_args_raw = tool_call['function'].get('arguments', '{}')
                # LangChain ToolCall 对象的字典格式
                else:
                    tool_name_full = tool_call.get('name')
                    tool_args_raw = tool_call.get('args', {})
            else: # 备用，处理第一轮的对象格式
                tool_name_full = tool_call.name
                tool_args_raw = tool_call.args
            
            if not tool_name_full:
                print("  -> ⚠️ 警告：检测到一个空的工具调用请求，已跳过。")
                continue

            # 确保 tool_args 是一个字典
            tool_args = json.loads(tool_args_raw) if isinstance(tool_args_raw, str) else tool_args_raw

            server_name, tool_name = tool_name_full.split("__")
            
            print(f"  -> 正在调用: {server_name}.{tool_name}")
            print(f"     参数: {tool_args}")
            
            result = await self.mcp_manager.call_tool(server_name, tool_name, tool_args)
            result_content = json.dumps(result, ensure_ascii=False)
            
            print(f"  <- 工具返回: {result_content}")
            
            tool_call_results.append(
                ToolMessage(content=result_content, tool_call_id=tool_id, name=tool_name_full)
            )
        return {"messages": tool_call_results}

    async def run(self, user_query: str) -> Dict[str, Any]:
        """*** 终极修复：使用 ainvoke 来获取完整的最终状态，并增加日志 ***"""
        initial_state: AgentState = {"messages": [HumanMessage(content=user_query)]}
        
        print(f"\n{'='*50}\n🚀 开始处理查询: {user_query}")
        
        final_state = await self.graph.ainvoke(initial_state, {"recursion_limit": 25})

        final_response = final_state["messages"][-1].content
        
        tools_used = []
        for msg in final_state["messages"]:
            if isinstance(msg, ToolMessage):
                name = msg.name if hasattr(msg, 'name') else 'unknown_tool'
                tools_used.append(name.replace("__", "."))
        
        return {
            "query": user_query,
            "llm_provider": self.llm_manager.get_current_model().name,
            "tools_used": list(set(tools_used)),
            "response": final_response,
        }
