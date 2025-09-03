import asyncio
import os
import json
from typing import Dict, Any, List
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from contextlib import AsyncExitStack

load_dotenv()

class MultiMCPManager:
    """管理多个MCP服务器连接 (纯网络客户端模式)"""
    
    def __init__(self):
        self.clients: Dict[str, ClientSession] = {}
        self.exit_stacks: Dict[str, AsyncExitStack] = {}
        self.tools_cache: Dict[str, Dict[str, Any]] = {}
        self.connected_servers: List[str] = []
        
        amap_key = os.getenv("AMAP_API_KEY")
        if not amap_key: print("⚠️ 警告：未在 .env 文件中找到 AMAP_API_KEY。")

        self.servers_config = {
            "amap": { "url": f"https://mcp.amap.com/mcp?key={amap_key}", "description": "高德地图 MCP 云端服务" },
            "12306": { "url": "http://localhost:3001/mcp", "description": "12306 MCP 本地服务" }
        }

    async def connect_server(self, server_name: str) -> bool:
        if server_name in self.connected_servers: return True
        config = self.servers_config.get(server_name)
        if not config or not config.get("url"): return False
        
        exit_stack = AsyncExitStack()
        try:
            print(f"  -> 正在连接 {config['description']} at {config['url']}...")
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
        results = {name: await self.connect_server(name) for name in self.servers_config}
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
            
            # *** 关键修复：“数据净化层” ***
            content = response.content
            final_content = content # 默认值

            # 检查并解包 TextContent
            if isinstance(content, list) and len(content) > 0 and hasattr(content[0], 'text'):
                unwrapped_text = content[0].text
                # 再次检查解包后的文本是否是 JSON 字符串
                try:
                    final_content = json.loads(unwrapped_text)
                except (json.JSONDecodeError, TypeError):
                    final_content = unwrapped_text # 如果不是JSON，就使用纯文本
            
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
