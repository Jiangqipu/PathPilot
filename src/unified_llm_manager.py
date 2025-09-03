import os
import sys
import json
from typing import Dict, Any, Optional, List
from dataclasses import dataclass
from openai import AsyncOpenAI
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
        # *** 最终调整：移除 Qwen Plus ***
        model_configs = [
            ModelInfo("gpt-4o", "GPT-4o", "openai", "gpt-4o"),
            ModelInfo("gpt-4o-mini", "GPT-4o Mini", "openai", "gpt-4o-mini"),
            ModelInfo("deepseek-chat", "DeepSeek Chat", "deepseek", "deepseek-chat"),
        ]
        for model in model_configs:
            if self._check_model_availability(model):
                model.available = True; self.available_models.append(model)
        self.available_models.sort(key=lambda x: (x.name != "gpt-4o", x.name))
        self._initialize_clients()
    
    def _check_model_availability(self, model: ModelInfo) -> bool:
        # *** 最终调整：移除 Qwen 的检查 ***
        return (model.provider == "openai" and bool(LLMConfig.OPENAI_API_KEY)) or \
               (model.provider == "deepseek" and bool(LLMConfig.DEEPSEEK_API_KEY))

    def _initialize_clients(self):
        # *** 最终调整：移除 Qwen 的客户端初始化 ***
        if LLMConfig.OPENAI_API_KEY: self.clients['openai'] = AsyncOpenAI(api_key=LLMConfig.OPENAI_API_KEY, base_url=LLMConfig.OPENAI_BASE_URL)
        if LLMConfig.DEEPSEEK_API_KEY: self.clients['deepseek'] = AsyncOpenAI(api_key=LLMConfig.DEEPSEEK_API_KEY, base_url=LLMConfig.DEEPSEEK_BASE_URL)

    def get_current_model(self) -> Optional[ModelInfo]:
        return self.current_model
    
    def display_model_menu(self) -> Optional[str]:
        print("\n🤖 可用的AI模型:")
        
        model_map = {i + 1: model for i, model in enumerate(self.available_models)}

        # *** 最终调整：将 DeepSeek Chat 设置为新的默认推荐 ***
        default_choice = 1 # Fallback default
        for i, model in model_map.items():
             if model.name == "deepseek-chat": 
                 default_choice = i
                 break
        
        for i, model in model_map.items():
            default_mark = " (默认推荐)" if i == default_choice else ""
            print(f"  {i}. {model.display_name}{default_mark}")
        
        while True:
            try:
                choice_str = input(f"请选择模型 (1-{len(self.available_models)}, 默认:{default_choice}): ").strip() or str(default_choice)
                choice_num = int(choice_str)
                model = model_map.get(choice_num)
                if model:
                    self.current_model = model
                    print(f"✅ 切换到模型: {model.display_name}")
                    return model.name
                else:
                     print(f"❌ 无效选择，请输入 1 到 {len(self.available_models)} 之间的数字。")
            except (ValueError, IndexError):
                print("❌ 无效输入，请输入一个数字。")

    def _format_messages_for_api(self, messages: List[BaseMessage]) -> List[Dict[str, Any]]:
        formatted = []
        for msg in messages:
            if isinstance(msg, HumanMessage): formatted.append({"role": "user", "content": msg.content})
            elif isinstance(msg, AIMessage):
                content_dict = {"role": "assistant", "content": msg.content or None}
                tool_calls_list = []
                if hasattr(msg, 'tool_calls') and msg.tool_calls:
                    for tc in msg.tool_calls:
                        if isinstance(tc, dict):
                            call_id, call_name, call_args = tc.get('id'), tc.get('name'), tc.get('args')
                        else:
                            call_id, call_name, call_args = tc.id, tc.name, tc.args
                        tool_calls_list.append({"type": "function", "id": call_id, "function": {"name": call_name, "arguments": json.dumps(call_args)}})
                if tool_calls_list:
                    content_dict["tool_calls"] = tool_calls_list
                # 只有在内容不为空或有工具调用的情况下才添加消息
                if content_dict["content"] is not None or "tool_calls" in content_dict:
                    formatted.append(content_dict)
            elif isinstance(msg, ToolMessage):
                formatted.append({"role": "tool", "content": msg.content, "tool_call_id": msg.tool_call_id, "name": msg.name})
        return formatted
    
    async def tool_router_completion(self, messages: List[BaseMessage], **kwargs) -> AIMessage:
        if not self.current_model: raise ValueError("未设置当前模型")
        
        provider = self.current_model.provider
        formatted_messages = self._format_messages_for_api(messages)
        
        try:
            client = self.clients.get(provider)
            if not client: raise ValueError(f"客户端 for {provider} 未初始化")

            response = await client.chat.completions.create(model=self.current_model.model_id, messages=formatted_messages, **kwargs)
            response_message = response.choices[0].message
            tool_calls = []
            if response_message.tool_calls:
                for tc in response_message.tool_calls:
                    # 确保 args 是一个字典
                    args = tc.function.arguments
                    try:
                        parsed_args = json.loads(args)
                    except json.JSONDecodeError:
                        parsed_args = {"raw_string": args} # 备用处理
                    tool_calls.append(ToolCall(name=tc.function.name, args=parsed_args, id=tc.id))
            return AIMessage(content=response_message.content or "", tool_calls=tool_calls, id=response.id)
        except Exception as e:
            print(f"  -> ❌ {provider} API 在工具路由时失败: {e}")
            return AIMessage(content=f"抱歉，调用 {provider} 模型时出错: {e}")
