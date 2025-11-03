import asyncio
import os
import json
import time
from typing import Dict, Any, List
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from contextlib import AsyncExitStack
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse

load_dotenv()

class MultiMCPManager:
    """管理多个MCP服务器连接 (纯网络客户端模式)"""
    
    def __init__(self):
        self.clients: Dict[str, ClientSession] = {}
        self.exit_stacks: Dict[str, AsyncExitStack] = {}
        self.tools_cache: Dict[str, Dict[str, Any]] = {}
        self.connected_servers: List[str] = []
        self.servers_config = self._load_mcp_servers_config()

    def _load_mcp_servers_config(self) -> Dict[str, Dict[str, Any]]:
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'mcp_servers.json')
        if not os.path.exists(config_path):
            print(f"❌ 严重错误：找不到 MCP 配置文件 -> {config_path}")
            return {}
        with open(config_path, 'r', encoding='utf-8') as f:
            raw_configs = json.load(f)
        processed_configs = {}
        for cfg in raw_configs:
            server_name = cfg['name']
            url = os.getenv(cfg.get('url_env_var', '')) or cfg.get('default_url')
            if not url:
                print(f"⚠️ 警告：服务器 '{server_name}' 的 URL 在 JSON 配置和环境变量中均未找到，将跳过。")
                continue
            api_key_env_var = cfg.get('api_key_env_var')
            api_key = os.getenv(api_key_env_var) if api_key_env_var else None
            
            # 检查是否需要Header认证（通过配置中的auth_header字段，或服务器名称判断）
            use_header_auth = cfg.get('auth_header', False) or server_name == 'ctrip'
            
            # 如果使用Header认证，不在URL中添加key；否则保持原有逻辑
            if api_key and not use_header_auth and "key=" not in url:
                try:
                    url_parts = list(urlparse(url))
                    query = dict(parse_qsl(url_parts[4]))
                    query['key'] = api_key
                    url_parts[4] = urlencode(query)
                    url = urlunparse(url_parts)
                except Exception as e:
                    print(f"⚠️ 警告：为 {server_name} 添加 API Key 到 URL 时出错: {e}")
            
            processed_configs[server_name] = {
                "url": url, 
                "description": cfg.get('description', server_name),
                "api_key": api_key if use_header_auth else None  # 只在需要Header认证时保存API Key
            }
            if api_key_env_var and not api_key:
                print(f"⚠️ 警告：未在 .env 文件中找到 {api_key_env_var} 用于 {server_name} 服务。")
        return processed_configs

    async def connect_server(self, server_name: str) -> bool:
        if server_name in self.connected_servers: return True
        config = self.servers_config.get(server_name)
        if not config or not config.get("url"): 
            print(f"  -> ❌ 服务器 '{server_name}' 配置不完整或不存在，无法连接。")
            return False
        exit_stack = AsyncExitStack()
        try:
            print(f"  -> 正在连接 {config['description']}...")
            parsed_url = urlparse(config['url'])
            print(f"     URL: {parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path}")
            
            # 如果配置中有API Key，使用Header认证
            api_key = config.get('api_key')
            headers = None
            if api_key:
                # API Key可能已经包含Bearer前缀，如果已经包含则直接使用，否则添加
                auth_value = api_key if api_key.startswith('Bearer ') else f'Bearer {api_key}'
                headers = {
                    'Authorization': auth_value
                }
                # 只显示前缀部分，隐藏实际token（最多显示前20个字符）
                masked_token = (auth_value[:20] + '***') if len(auth_value) > 20 else '***'
                print(f"     使用 Header 认证（Authorization: {masked_token}）")
            
            # streamablehttp_client 支持 headers 参数
            read, write, _ = await exit_stack.enter_async_context(
                streamablehttp_client(config['url'], headers=headers)
            )
            
            session = await exit_stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            self.exit_stacks[server_name] = exit_stack
            self.clients[server_name] = session
            await self._cache_server_tools(server_name)
            self.connected_servers.append(server_name)
            print(f"  -> ✅ 成功连接到 {config['description']}")
            return True
        except Exception as e:
            print(f"  -> ❌ 连接 {config['description']} 失败: {e}")
            await exit_stack.aclose()
            return False

    async def connect_all(self):
        print("🔌 正在初始化MCP服务器连接...")
        if not self.servers_config:
            print("  -> ❌ MCP 服务器配置为空，无法进行连接。")
            return
        results = {name: await self.connect_server(name) for name in self.servers_config.keys()}
        print(f"📊 MCP连接汇总: 成功 {sum(results.values())}/{len(results)} 个服务器")
        print("✅ MCP服务器初始化完成\n")

    async def _cache_server_tools(self, server_name: str):
        session = self.clients[server_name]
        tools = await session.list_tools()
        self.tools_cache[server_name] = {t.name: {'name': t.name, 'description': t.description, 'schema': t.inputSchema} for t in tools.tools}

    # --- 核心修改点: 重构 call_tool 以提供结构化错误 ---
    async def call_tool(self, server_name: str, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        timestamp = time.time()
        if server_name not in self.connected_servers:
            return {
                "success": False,
                "error_type": "UNAVAILABLE_SERVICE",
                "error_details": f"服务器 {server_name} 未连接或初始化失败。",
                "timestamp": timestamp,
                "response_time": None,
                "server": server_name,
                "tool": tool_name,
            }

        start = time.perf_counter()
        try:
            response = await self.clients[server_name].call_tool(tool_name, arguments)
            duration = round(time.perf_counter() - start, 4)
            content = response.content
            final_content = content

            if isinstance(content, list) and len(content) > 0 and hasattr(content[0], "text"):
                unwrapped_text = content[0].text
                try:
                    final_content = json.loads(unwrapped_text)
                except (json.JSONDecodeError, TypeError):
                    final_content = unwrapped_text

            if isinstance(final_content, str):
                if "API 调用失败" in final_content or "ENGINE_RESPONSE_DATA_ERROR" in final_content:
                    return {
                        "success": False,
                        "error_type": "API_FAILURE",
                        "error_details": final_content,
                        "timestamp": timestamp,
                        "response_time": duration,
                        "server": server_name,
                        "tool": tool_name,
                    }
                # Normalize common string error patterns to structured failure
                low = final_content.strip().lower()
                if low.startswith('error:') or 'not found' in low:
                    return {
                        "success": False,
                        "error_type": "RESOURCE_NOT_FOUND",
                        "error_details": final_content,
                        "timestamp": timestamp,
                        "response_time": duration,
                        "server": server_name,
                        "tool": tool_name,
                    }
                if "不能为空" in final_content:
                    return {
                        "success": False,
                        "error_type": "INVALID_PARAMETERS",
                        "error_details": final_content,
                        "suggestion": "请检查并补全所有必填参数。",
                        "timestamp": timestamp,
                        "response_time": duration,
                        "server": server_name,
                        "tool": tool_name,
                    }

            if isinstance(final_content, dict) and final_content.get("error") and "未检索到" in final_content["error"]:
                return {
                    "success": False,
                    "error_type": "RESOURCE_NOT_FOUND",
                    "error_details": final_content["error"],
                    "suggestion": "尝试使用更宽泛的查询工具或检查名称是否正确。",
                    "timestamp": timestamp,
                    "response_time": duration,
                    "server": server_name,
                    "tool": tool_name,
                }

            return {
                "success": True,
                "result": final_content,
                "timestamp": timestamp,
                "response_time": duration,
                "server": server_name,
                "tool": tool_name,
            }

        except Exception as e:
            duration = round(time.perf_counter() - start, 4)
            error_str = str(e).lower()
            if "timeout" in error_str:
                error_type = "NETWORK_ERROR"
            elif "parameter" in error_str or "argument" in error_str:
                error_type = "INVALID_PARAMETERS"
            else:
                error_type = "UNKNOWN_EXECUTION_ERROR"
            return {
                "success": False,
                "error_type": error_type,
                "error_details": str(e),
                "timestamp": timestamp,
                "response_time": duration,
                "server": server_name,
                "tool": tool_name,
            }

    async def disconnect_all(self):
        print("\n🔌 正在有序地断开所有MCP连接...")
        server_names = list(self.exit_stacks.keys())
        for server_name in server_names:
            stack = self.exit_stacks.get(server_name)
            if stack:
                print(f"  -> 正在关闭 {self.servers_config.get(server_name, {}).get('description', server_name)}...")
                try:
                    await stack.aclose()
                except Exception: pass
        self.clients.clear()
        self.exit_stacks.clear()
        self.connected_servers.clear()
