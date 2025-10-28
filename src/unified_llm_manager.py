import os
import sys
import json
from typing import Dict, Any, Optional, List
from dataclasses import dataclass, asdict
from openai import AsyncOpenAI
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, BaseMessage
from langchain_core.messages.tool import ToolCall
import dashscope
import re

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.llm_config import LLMConfig

@dataclass
class ModelInfo:
    name: str; display_name: str; provider: str; model_id: str; available: bool = False
    def dict(self): return asdict(self)

class UnifiedLLMManager:
    def __init__(self):
        self.clients: Dict[str, Any] = {}
        self.current_model: Optional[ModelInfo] = None
        self.available_models: List[ModelInfo] = []
        self.token_usage: Dict[str, int] = {"prompt": 0, "completion": 0, "total": 0}
        self._initialize_models()
    
    def _initialize_models(self):
        model_configs = [
            ModelInfo("gpt-4o", "GPT-4o", "openai", "gpt-4o"),
            ModelInfo("gpt-4o-mini", "GPT-4o Mini", "openai", "gpt-4o-mini"),
            ModelInfo("qwen-plus", "Qwen Plus", "qwen", "qwen-plus"),
            ModelInfo("deepseek-chat", "DeepSeek Chat", "deepseek", "deepseek-chat"),
            ModelInfo("deepseek-reasoner", "DeepSeek Reasoner", "deepseek", "deepseek-reasoner"),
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


    def auto_select_default_model(self, preferred: str = "deepseek-chat") -> Optional[ModelInfo]:
        if self.current_model:
            return self.current_model
        if not self.available_models:
            return None
        target = next((m for m in self.available_models if m.name == preferred and m.available), None)
        if not target:
            target = next((m for m in self.available_models if m.available), None)
        if target:
            self.current_model = target
        return self.current_model

    def _initialize_clients(self):
        if LLMConfig.OPENAI_API_KEY: self.clients['openai'] = AsyncOpenAI(api_key=LLMConfig.OPENAI_API_KEY, base_url=LLMConfig.OPENAI_BASE_URL)
        if LLMConfig.DASHSCOPE_API_KEY: dashscope.api_key = LLMConfig.DASHSCOPE_API_KEY; self.clients['qwen'] = True
        if LLMConfig.DEEPSEEK_API_KEY: self.clients['deepseek'] = AsyncOpenAI(api_key=LLMConfig.DEEPSEEK_API_KEY, base_url=LLMConfig.DEEPSEEK_BASE_URL)

    def get_current_model(self) -> Optional[ModelInfo]:
        return self.current_model

    def get_token_usage(self) -> Dict[str, int]:
        return dict(self.token_usage)

    def _record_usage(self, usage: Any) -> None:
        if not usage:
            return
        if hasattr(usage, "model_dump"):
            usage = usage.model_dump()
        if hasattr(usage, "dict"):
            usage = usage.dict()
        prompt = None
        completion = None
        total = None
        if isinstance(usage, dict):
            prompt = usage.get("prompt_tokens")
            completion = usage.get("completion_tokens")
            total = usage.get("total_tokens")
            if completion is None:
                completion = usage.get("output_tokens")
            if prompt is None:
                prompt = usage.get("input_tokens")
        else:
            prompt = getattr(usage, "prompt_tokens", None)
            completion = getattr(usage, "completion_tokens", None)
            total = getattr(usage, "total_tokens", None)
            if completion is None:
                completion = getattr(usage, "output_tokens", None)
            if prompt is None:
                prompt = getattr(usage, "input_tokens", None)

        prompt = int(prompt or 0)
        completion = int(completion or 0)
        if total is not None:
            try:
                total = int(total)
            except (TypeError, ValueError):
                total = None
        if total is None:
            total = prompt + completion
        self.token_usage["prompt"] += prompt
        self.token_usage["completion"] += completion
        self.token_usage["total"] += total

    def _record_usage_from_response(self, response: Any) -> None:
        if response is None:
            return
        usage = getattr(response, "usage", None)
        if usage is None and isinstance(response, dict):
            usage = response.get("usage")
        if usage is None:
            return
        self._record_usage(usage)
    
    def set_model_by_name(self, name: str):
        if name in {"", "auto", "default"}:
            model = self.auto_select_default_model()
            if model:
                print(f"✅ Model switched to: {model.display_name}")
            else:
                print("⚠️ No available model could be selected automatically.")
            return
        model = next((m for m in self.available_models if m.name == name), None)
        if model:
            self.current_model = model
            print(f"✅ Model switched to: {model.display_name}")
        else:
            print(f"❌ Model '{name}' not found. Will try automatic selection.")
            fallback = self.auto_select_default_model()
            if fallback:
                print(f"▶️ Fallback to {fallback.display_name}")
            
    def display_model_menu(self) -> Optional[str]:
        print("\n🤖 可用的AI模型:")
        model_map = {i + 1: model for i, model in enumerate(self.available_models)}
        default_choice = 1
        for i, model in model_map.items():
             if model.name == "deepseek-chat": default_choice = i; break
        for i, model in model_map.items():
            default_mark = " (默认推荐)" if i == default_choice else ""
            print(f"  {i}. {model.display_name}{default_mark}")
        while True:
            try:
                choice_str = input(f"请选择模型 (1-{len(self.available_models)}, 默认:{default_choice}): ").strip() or str(default_choice)
                choice_num = int(choice_str)
                model = model_map.get(choice_num)
                if model:
                    self.current_model = model; return model.name
                else: print(f"❌ 无效选择，请输入 1 到 {len(self.available_models)} 之间的数字。")
            except (ValueError, IndexError): print("❌ 无效输入，请输入一个数字。")

    async def structured_intent_completion(self, *, query: str, session: Optional[Dict[str, Any]], prompt_config: Dict[str, Any], history: Optional[List[Any]] = None) -> Optional[Dict[str, Any]]:
        if not self.current_model:
            self.auto_select_default_model()
        if not self.current_model:
            return None
        prompt_cfg = prompt_config or {}
        system_prompt = prompt_cfg.get('system')
        user_template = prompt_cfg.get('user_template') or "Query: {{query}}\nSession: {{session_summary}}\nRespond with JSON."
        session_summary = self._summarize_session(session)
        user_content = user_template.replace('{{query}}', query).replace('{{session_summary}}', session_summary)
        messages: List[Dict[str, Any]] = []
        if system_prompt:
            messages.append({'role': 'system', 'content': system_prompt})
        if history:
            summary = self._summarize_history(history)
            if summary:
                messages.append({'role': 'system', 'content': summary})
        messages.append({'role': 'user', 'content': user_content})
        provider = self.current_model.provider
        temperature = prompt_cfg.get('temperature', 0)
        try:
            if provider in {'openai', 'deepseek'}:
                client = self.clients.get(provider)
                if not client:
                    return None
                response = await client.chat.completions.create(
                    model=self.current_model.model_id,
                    messages=messages,
                    temperature=temperature,
                )
                self._record_usage_from_response(response)
                content = response.choices[0].message.content or ''
            elif provider == 'qwen':
                response = dashscope.Generation.call(
                    model=self.current_model.model_id,
                    messages=messages,
                    result_format='message',
                    temperature=temperature,
                )
                self._record_usage_from_response(response)
                if not (response and getattr(response, 'output', None) and response.output.choices):
                    return None
                content = response.output.choices[0].message.content or ''
            else:
                return None
        except Exception as exc:
            print(f"❌ structured_intent_completion error: {exc}")
            return None
        return self._extract_json_payload(content)

    async def structured_decision(self, system_prompt: str, user_content: str, temperature: float = 0.0) -> Optional[Dict[str, Any]]:
        if not self.current_model:
            self.auto_select_default_model()
        if not self.current_model:
            return None
        provider = self.current_model.provider
        messages = []
        if system_prompt:
            messages.append({'role': 'system', 'content': system_prompt})
        messages.append({'role': 'user', 'content': user_content})
        try:
            if provider in {'openai', 'deepseek'}:
                client = self.clients.get(provider)
                if not client:
                    return None
                response = await client.chat.completions.create(
                    model=self.current_model.model_id,
                    messages=messages,
                    temperature=temperature,
                )
                self._record_usage_from_response(response)
                content = response.choices[0].message.content or ''
            elif provider == 'qwen':
                response = dashscope.Generation.call(
                    model=self.current_model.model_id,
                    messages=messages,
                    result_format='message',
                    temperature=temperature,
                )
                self._record_usage_from_response(response)
                if not (response and getattr(response, 'output', None) and response.output.choices):
                    return None
                content = response.output.choices[0].message.content or ''
            else:
                return None
        except Exception as exc:
            print(f"❌ structured_decision error: {exc}")
            return None
        return self._extract_json_payload(content)


    def _summarize_history(self, history: Optional[List[Any]]) -> str:
        if not history:
            return ''
        snippets: List[str] = []
        for msg in history[-4:]:
            content = getattr(msg, 'content', None)
            if isinstance(content, str) and content.strip():
                snippets.append(content.strip()[:80])
        if not snippets:
            return ''
        return '最近对话摘要: ' + ' | '.join(snippets)

    def _summarize_session(self, session: Optional[Dict[str, Any]]) -> str:
        if not isinstance(session, dict):
            return '{}'
        summary: Dict[str, Any] = {}
        last_weather = session.get('last_weather_city')
        if last_weather:
            summary['last_weather_city'] = last_weather
        geo = session.get('geo_cache') if isinstance(session.get('geo_cache'), dict) else None
        if isinstance(geo, dict):
            geo_summary: Dict[str, Any] = {}
            for key in ('origin', 'destination'):
                entry = geo.get(key)
                if isinstance(entry, dict):
                    geo_summary[key] = {k: entry.get(k) for k in ('city', 'name', 'location') if entry.get(k)}
            if geo_summary:
                summary['geo'] = geo_summary
        station_codes = session.get('station_codes')
        if isinstance(station_codes, dict) and station_codes:
            summary['station_codes'] = list(sorted(station_codes.keys()))[:4]
        try:
            return json.dumps(summary, ensure_ascii=False)
        except Exception:
            return '{}'

    def _extract_json_payload(self, text: str) -> Optional[Dict[str, Any]]:
        if not text:
            return None
        candidate = text.strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        match = re.search(r'\{.*\}', candidate, re.DOTALL)
        if match:
            snippet = match.group(0)
            try:
                parsed = json.loads(snippet)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return None
        return None

    def _format_messages_for_api(self, messages: List[BaseMessage]) -> List[Dict[str, Any]]:
        """[已修复] 健壮地处理 tool_calls，无论其为对象还是字典。"""
        formatted = []
        for msg in messages:
            if isinstance(msg, HumanMessage): formatted.append({"role": "user", "content": msg.content})
            elif isinstance(msg, AIMessage):
                content_dict = {"role": "assistant", "content": msg.content or None}
                
                raw_tool_calls = getattr(msg, 'tool_calls', []) or getattr(msg, 'additional_kwargs', {}).get('tool_calls', [])
                
                if raw_tool_calls:
                    tool_calls_list = []
                    for tc in raw_tool_calls:
                        # 核心修复点：智能判断 tc 类型
                        if isinstance(tc, dict):
                            # Handle dictionary case
                            tool_id = tc.get('id')
                            tool_name = tc.get('name')
                            tool_args = tc.get('args', {})
                        else:
                            # Handle ToolCall object case
                            tool_id = tc.id
                            tool_name = tc.name
                            tool_args = tc.args
                        
                        args_str = json.dumps(tool_args) if isinstance(tool_args, dict) else str(tool_args)
                        tool_calls_list.append({"type": "function", "id": tool_id, "function": {"name": tool_name, "arguments": args_str}})
                    
                    content_dict["tool_calls"] = tool_calls_list

                if content_dict["content"] is not None or "tool_calls" in content_dict:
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
                self._record_usage_from_response(response)
                response_message = response.choices[0].message
                tool_calls = []
                if response_message.tool_calls:
                    for tc in response_message.tool_calls:
                        try: parsed_args = json.loads(tc.function.arguments)
                        except json.JSONDecodeError: parsed_args = {"raw_string": tc.function.arguments}
                        tool_calls.append(ToolCall(name=tc.function.name, args=parsed_args, id=tc.id))
                return AIMessage(content=response_message.content or "", tool_calls=tool_calls)

            elif provider == "qwen":
                tools = kwargs.pop("tools", [])
                qwen_tools = [t["function"] for t in tools if t["type"] == "function"]
                response = dashscope.Generation.call(model=self.current_model.model_id, messages=formatted_messages, tools=qwen_tools, result_format="message", **kwargs)
                self._record_usage_from_response(response)
                if response and hasattr(response, 'output') and response.output and response.output.choices:
                    qwen_choice = response.output.choices[0]
                    tool_calls = []
                    if hasattr(qwen_choice.message, 'tool_calls') and qwen_choice.message.tool_calls:
                         for tc in qwen_choice.message.tool_calls:
                              tool_calls.append(ToolCall(name=tc.function.name, args=json.loads(tc.function.arguments), id=tc.id))
                    return AIMessage(content=qwen_choice.message.content or "", tool_calls=tool_calls)
            
            return AIMessage(content="抱歉，模型未能生成有效的工具调用响应。")
        except Exception as e:
            print(f"❌ {provider} API error: {e}")
            return AIMessage(content=f"抱歉，调用 {provider} 模型时出错: {e}")
