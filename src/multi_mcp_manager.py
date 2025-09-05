import asyncio
import os
import json
from typing import Dict, Any, List
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from contextlib import AsyncExitStack
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse # 核心修复点 1：使用正确的库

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
        """从 JSON 文件加载 MCP 服务器配置并处理环境变量。"""
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'mcp_servers.json')
        if not os.path.exists(config_path):
            print(f"❌ 严重错误：找不到 MCP 配置文件 -> {config_path}")
            return {}
        
        with open(config_path, 'r', encoding='utf-8') as f:
            raw_configs = json.load(f)
        
        processed_configs = {}
        for cfg in raw_configs:
            server_name = cfg['name']
            
            # 核心修复点 2：修正 URL 加载逻辑
            # 优先从环境变量获取 URL，如果环境变量不存在或为空，则回退到 default_url
            url = os.getenv(cfg.get('url_env_var', '')) or cfg.get('default_url')

            if not url:
                print(f"⚠️ 警告：服务器 '{server_name}' 的 URL 在 JSON 配置和环境变量中均未找到，将跳过。")
                continue
            
            api_key_env_var = cfg.get('api_key_env_var')
            api_key = os.getenv(api_key_env_var) if api_key_env_var else None
            
            if api_key and "key=" not in url:
                try:
                    url_parts = list(urlparse(url))
                    query = dict(parse_qsl(url_parts[4]))
                    # 假设所有带 key 的服务都叫 'key'，这对于高德是正确的
                    query['key'] = api_key
                    url_parts[4] = urlencode(query)
                    url = urlunparse(url_parts)
                except Exception as e:
                    print(f"⚠️ 警告：为 {server_name} 添加 API Key 到 URL 时出错: {e}")

            processed_configs[server_name] = {
                "url": url,
                "description": cfg.get('description', server_name),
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
            # 移除 URL 中的敏感信息，只打印域名部分
            parsed_url = urlparse(config['url'])
            print(f"     URL: {parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path}")
            
            read, write, _ = await exit_stack.enter_async_context(streamablehttp_client(config['url']))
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

    async def call_tool(self, server_name: str, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if server_name not in self.connected_servers:
            return {"success": False, "error": f"服务器 '{server_name}' 未连接"}
        try:
            response = await self.clients[server_name].call_tool(tool_name, arguments)
            
            content = response.content
            final_content = content

            if isinstance(content, list) and len(content) > 0 and hasattr(content[0], 'text'):
                unwrapped_text = content[0].text
                try:
                    final_content = json.loads(unwrapped_text)
                except (json.JSONDecodeError, TypeError):
                    final_content = unwrapped_text
            
            return {"success": True, "result": final_content, "error": None}
            
        except Exception as e:
            return {"success": False, "error": str(e), "result": None}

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

