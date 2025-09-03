import os
import sys
import json
from typing import Dict, Any, Optional, List
from dataclasses import dataclass
from openai import AsyncOpenAI
import dashscope
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, BaseMessage
from langchain_core.messages.tool import ToolCall
import re

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.llm_config import LLMConfig

@dataclass
class ModelInfo:
    name: str; display_name: str; provider: str; model_id: str; available: bool = False

class UnifiedLLMManager:
    def __init__(self):
        self.clients: Dict[str, Any] = {}
        self.current_model: Optional[ModelInfo] = None
        self.available_models: List[ModelInfo] = []
        self._initialize_models()
    
    def _initialize_models(self):
        model_configs = [
            ModelInfo("gpt-4o", "GPT-4o", "openai", "gpt-4o"),
            ModelInfo("gpt-4o-mini", "GPT-4o Mini", "openai", "gpt-4o-mini"),
            ModelInfo("qwen-plus", "Qwen Plus", "qwen", "qwen-plus"),
            ModelInfo("deepseek-chat", "DeepSeek Chat", "deepseek", "deepseek-chat"),
        ]
        for model in model_configs:
            if self._check_model_availability(model):
                model.available = True; self.available_models.append(model)
        self.available_models.sort(key=lambda x: (x.name != "gpt-4o", x.name))
        self._initialize_clients()
    
    def _check_model_availability(self, model: ModelInfo) -> bool:
        return (model.provider == "openai" and bool(LLMConfig.OPENAI_API_KEY)) or \
               (model.provider == "qwen" and bool(LLMConfig.DASHSCOPE_API_KEY)) or \
               (model.provider == "deepseek" and bool(LLMConfig.DEEPSEEK_API_KEY))

    def _initialize_clients(self):
        if LLMConfig.OPENAI_API_KEY: self.clients['openai'] = AsyncOpenAI(api_key=LLMConfig.OPENAI_API_KEY, base_url=LLMConfig.OPENAI_BASE_URL)
        if LLMConfig.DASHSCOPE_API_KEY: dashscope.api_key = LLMConfig.DASHSCOPE_API_KEY; self.clients['qwen'] = True
        if LLMConfig.DEEPSEEK_API_KEY: self.clients['deepseek'] = AsyncOpenAI(api_key=LLMConfig.DEEPSEEK_API_KEY, base_url=LLMConfig.DEEPSEEK_BASE_URL)

    def get_current_model(self) -> Optional[ModelInfo]:
        return self.current_model
    
    def display_model_menu(self) -> Optional[str]:
        print("\n🤖 可用的AI模型 (强烈推荐使用在工具调用方面表现最佳的 GPT-4o):")
        for i, model in enumerate(self.available_models, 1):
            default_mark = " (默认推荐)" if model.name == "gpt-4o" else ""
            print(f"{i}. {model.display_name}{default_mark}")
        default_choice = 1; i = 1
        for m in self.available_models:
            if m.name == "gpt-4o": default_choice = i; break
            i += 1
        while True:
            try:
                choice_str = input(f"请选择模型 (1-{len(self.available_models)}, 默认:{default_choice}): ").strip() or str(default_choice)
                model = self.available_models[int(choice_str) - 1]
                self.current_model = model; print(f"✅ 切换到模型: {model.display_name}"); return model.name
            except (ValueError, IndexError): print("❌ 请输入有效的数字")

    def _format_messages_for_api(self, messages: List[BaseMessage]) -> List[Dict[str, Any]]:
        formatted = []
        for msg in messages:
            if isinstance(msg, HumanMessage):
                formatted.append({"role": "user", "content": msg.content})
            elif isinstance(msg, AIMessage):
                content_dict = {"role": "assistant", "content": msg.content or ""}
                
                # *** 终极修复：“百毒不侵”的类型检查 ***
                tool_calls_list = []
                # LangGraph 可能会将 ToolCall 对象序列化为字典，我们必须处理这两种情况
                if hasattr(msg, 'tool_calls') and msg.tool_calls:
                    for tc in msg.tool_calls:
                        if isinstance(tc, dict): # 如果是字典
                            call_id = tc.get('id')
                            call_name = tc.get('name')
                            call_args = tc.get('args')
                        else: # 如果是 ToolCall 对象
                            call_id = tc.id
                            call_name = tc.name
                            call_args = tc.args
                        
                        tool_calls_list.append({
                            "type": "function",
                            "id": call_id,
                            "function": {
                                "name": call_name,
                                "arguments": json.dumps(call_args)
                            }
                        })
                
                if tool_calls_list:
                    content_dict["tool_calls"] = tool_calls_list
                
                formatted.append(content_dict)
            elif isinstance(msg, ToolMessage):
                formatted.append({"role": "tool", "content": msg.content, "tool_call_id": msg.tool_call_id})
        return formatted

    async def tool_router_completion(self, messages: List[BaseMessage], **kwargs) -> AIMessage:
        if not self.current_model: raise ValueError("未设置当前模型")
        
        provider = self.current_model.provider
        formatted_messages = self._format_messages_for_api(messages)
        
        try:
            if provider == "openai" or provider == "deepseek":
                client = self.clients.get(provider)
                response = await client.chat.completions.create(model=self.current_model.model_id, messages=formatted_messages, **kwargs)
                response_message = response.choices[0].message
                tool_calls = []
                if response_message.tool_calls:
                    for tc in response_message.tool_calls:
                        tool_calls.append(ToolCall(name=tc.function.name, args=json.loads(tc.function.arguments), id=tc.id))
                return AIMessage(content=response_message.content or "", tool_calls=tool_calls, id=response.id)

            elif provider == "qwen":
                tools = kwargs.pop("tools", [])
                qwen_tools = [t["function"] for t in tools if t["type"] == "function"]
                response = dashscope.Generation.call(model=self.current_model.model_id, messages=formatted_messages, tools=qwen_tools, result_format="message", **kwargs)
                if response and hasattr(response, 'output') and response.output and response.output.choices:
                    qwen_choice = response.output.choices[0]
                    tool_calls = []
                    if hasattr(qwen_choice.message, 'tool_calls') and qwen_choice.message.tool_calls:
                         for tc in qwen_choice.message.tool_calls:
                              tool_calls.append(ToolCall(name=tc.function.name, args=json.loads(tc.function.arguments), id=tc.id))
                    return AIMessage(content=qwen_choice.message.content or "", tool_calls=tool_calls)
            
            return AIMessage(content="抱歉，模型未能生成有效的工具调用响应。")
        except Exception as e:
            print(f"  -> ❌ {provider} API 在工具路由时失败: {e}")
            return AIMessage(content=f"抱歉，调用 {provider} 模型时出错: {e}")
