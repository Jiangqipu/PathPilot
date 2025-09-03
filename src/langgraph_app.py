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

# --- 一个最简单的、符合 LangGraph 最佳实践的状态 ---
class AgentState(TypedDict):
    messages: Annotated[list, add_messages]

class LangGraphApp:
    def __init__(self, llm_manager: UnifiedLLMManager, mcp_manager: MultiMCPManager):
        self.llm_manager = llm_manager
        self.mcp_manager = mcp_manager
        self.graph = self._build_graph()

    def _build_graph(self):
        workflow = StateGraph(AgentState)
        
        # 定义新的、只有两个核心节点的图
        workflow.add_node("llm_router", self.llm_router_node)
        workflow.add_node("tool_executor", self.tool_executor_node)

        workflow.set_entry_point("llm_router")
        
        # *** 关键的循环逻辑：执行完工具后，必须回到路由器，让 AI 重新思考 ***
        workflow.add_edge("tool_executor", "llm_router")
        
        # 路由器在每一轮都会决策：是继续调用工具，还是结束
        workflow.add_conditional_edges(
            "llm_router",
            self.should_continue,
            {"continue": "tool_executor", "end": END}
        )
        
        return workflow.compile()

    def should_continue(self, state: AgentState) -> str:
        """决策：AI 在上一轮的响应中，是否请求调用工具？"""
        last_message = state['messages'][-1]
        if hasattr(last_message, 'tool_calls') and last_message.tool_calls:
            return "continue"
        else:
            return "end"

    async def llm_router_node(self, state: AgentState) -> AgentState:
        """Agent 的“大脑”：在每一轮对话中，根据现有信息，决定下一步是调用工具，还是直接回答"""
        print("\n--- 🤔 进入智能路由节点 (LLM Router) ---")
        
        # 将我们所有的 MCP 工具，转换成 LLM 能够理解的“函数调用”格式
        tools_for_llm = []
        for server, tool_dict in self.mcp_manager.tools_cache.items():
            for tool_name, tool_info in tool_dict.items():
                tools_for_llm.append({
                    "type": "function",
                    "function": {
                        "name": f"{server}__{tool_name}", # 用双下划线连接，防止混淆
                        "description": tool_info.get("description"),
                        "parameters": tool_info.get("schema")
                    }
                })

        # 调用 LLM，让它根据当前的对话历史，自主决定下一步
        response = await self.llm_manager.tool_router_completion(
            messages=state['messages'],
            tools=tools_for_llm
        )
        
        # 将 LLM 的响应（可能包含工具调用请求，也可能是一个最终答案）添加到消息历史中
        return {"messages": [response]}

    async def tool_executor_node(self, state: AgentState) -> AgentState:
        """工具执行器：忠实地执行 LLM 在上一轮请求的所有工具"""
        print("\n--- 🛠️ 进入工具执行节点 ---")
        last_message = state['messages'][-1]
        
        tool_call_results = []
        for tool_call in last_message.tool_calls:
            tool_name_full = tool_call["name"]
            tool_args = tool_call["args"]
            server_name, tool_name = tool_name_full.split("__")
            
            print(f"  -> 正在调用工具: {server_name}.{tool_name} with {tool_args}")
            
            result = await self.mcp_manager.call_tool(server_name, tool_name, tool_args)
            result_content = json.dumps(result, ensure_ascii=False)
            
            # 将每个工具的执行结果，都格式化成一个 ToolMessage
            tool_call_results.append(
                ToolMessage(content=result_content, tool_call_id=tool_call["id"], name=tool_name_full)
            )
        
        return {"messages": tool_call_results}

    async def run(self, user_query: str) -> Dict[str, Any]:
        """运行新的、最终版的 Agent"""
        initial_state: AgentState = {"messages": [HumanMessage(content=user_query)]}
        final_state = None
        
        # astream 让我们能观察到图的每一步执行过程
        async for event in self.graph.astream(initial_state, {"recursion_limit": 25}):
            for node_name, values in event.items():
                print(f"--- 节点 '{node_name}' 已执行 ---")
            final_state = list(event.values())[0]

        # 最终的回答在最后一条消息中
        final_response = final_state["messages"][-1].content
        tools_used = [msg.name.replace("__", ".") for msg in final_state["messages"] if isinstance(msg, ToolMessage)]
        
        return {
            "query": user_query,
            "llm_provider": self.llm_manager.get_current_model().name,
            "tools_used": list(set(tools_used)),
            "response": final_response,
        }
