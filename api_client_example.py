#!/usr/bin/env python3
"""
PathPilot API 客户端使用示例
"""

import asyncio
import json
import httpx
from datetime import datetime

class PathPilotAPIClient:
    """PathPilot API 客户端"""
    
    def __init__(self, base_url: str = "http://127.0.0.1:8090"):
        self.base_url = base_url
        self.session_id = None
    
    async def health_check(self):
        """检查服务状态"""
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{self.base_url}/api/v1/health")
            return response.json()
    
    async def get_models(self):
        """获取可用模型列表"""
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{self.base_url}/api/v1/models")
            return response.json()
    
    async def create_session(self):
        """创建新会话"""
        async with httpx.AsyncClient() as client:
            response = await client.post(f"{self.base_url}/api/v1/sessions", json={})
            data = response.json()
            if data.get('success'):
                self.session_id = data['data']['session_id']
                return data
            return data
    
    async def get_session(self):
        """获取会话信息"""
        if not self.session_id:
            return {"error": "没有活动会话"}
        
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{self.base_url}/api/v1/sessions/{self.session_id}")
            return response.json()
    
    async def chat(self, query: str, model: str = "gpt-3.5-turbo", stream: bool = True):
        """发送聊天消息"""
        if not self.session_id:
            return {"error": "没有活动会话"}
        
        chat_request = {
            "query": query,
            "model": model,
            "stream": stream
        }
        
        if stream:
            # 流式响应
            async with httpx.AsyncClient() as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/api/v1/sessions/{self.session_id}/chat",
                    json=chat_request
                ) as response:
                    if response.status_code == 200:
                        async for line in response.aiter_lines():
                            if line.startswith("data: "):
                                try:
                                    data = json.loads(line[6:])
                                    yield data
                                except json.JSONDecodeError:
                                    pass
                    else:
                        yield {"error": f"HTTP {response.status_code}"}
        else:
            # 普通响应
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.base_url}/api/v1/sessions/{self.session_id}/chat",
                    json=chat_request
                )
                return response.json()
    
    async def delete_session(self):
        """删除会话"""
        if not self.session_id:
            return {"error": "没有活动会话"}
        
        async with httpx.AsyncClient() as client:
            response = await client.delete(f"{self.base_url}/api/v1/sessions/{self.session_id}")
            self.session_id = None
            return response.json()


async def demo_basic_usage():
    """基本使用演示"""
    print("=== PathPilot API 客户端演示 ===")
    print(f"时间: {datetime.now()}")
    print()
    
    client = PathPilotAPIClient()
    
    # 1. 健康检查
    print("1. 检查服务状态...")
    health = await client.health_check()
    print(f"   状态: {'正常' if health.get('success') else '异常'}")
    print()
    
    # 2. 获取模型列表
    print("2. 获取可用模型...")
    models = await client.get_models()
    if models.get('success'):
        model_list = models['data']
        print(f"   可用模型数量: {len(model_list)}")
        for model in model_list[:3]:  # 只显示前3个
            print(f"   - {model['name']} ({model['provider']})")
    print()
    
    # 3. 创建会话
    print("3. 创建会话...")
    session = await client.create_session()
    if session.get('success'):
        print(f"   会话ID: {client.session_id}")
    else:
        print(f"   创建失败: {session}")
        return
    print()
    
    # 4. 发送聊天消息
    print("4. 发送聊天消息...")
    query = "你好，请简单介绍一下你自己"
    print(f"   查询: {query}")
    print("   响应:")
    
    try:
        async for message in client.chat(query, stream=True):
            if message.get('type') == 'message':
                content = message.get('data', {}).get('content', '')
                if content:
                    print(f"   {content}", end='', flush=True)
            elif message.get('type') == 'error':
                print(f"\n   错误: {message.get('data', {}).get('content', '')}")
                break
            elif message.get('type') == 'end_of_stream':
                print()
                break
    except Exception as e:
        print(f"   聊天失败: {e}")
    print()
    
    # 5. 获取会话信息
    print("5. 获取会话信息...")
    session_info = await client.get_session()
    if session_info.get('success'):
        data = session_info['data']
        print(f"   历史消息数: {data['history_length']}")
        print(f"   最后消息: {data['last_message_summary']}")
    print()
    
    # 6. 删除会话
    print("6. 删除会话...")
    delete_result = await client.delete_session()
    if delete_result.get('success'):
        print("   会话已删除")
    else:
        print(f"   删除失败: {delete_result}")
    print()
    
    print("=== 演示完成 ===")


async def demo_streaming_chat():
    """流式聊天演示"""
    print("=== 流式聊天演示 ===")
    
    client = PathPilotAPIClient()
    
    # 创建会话
    session = await client.create_session()
    if not session.get('success'):
        print(f"创建会话失败: {session}")
        return
    
    print(f"会话已创建: {client.session_id}")
    print("开始流式聊天 (输入 'quit' 退出):")
    print()
    
    try:
        while True:
            query = input("你: ").strip()
            if query.lower() == 'quit':
                break
            
            if not query:
                continue
            
            print("助手: ", end='', flush=True)
            
            async for message in client.chat(query, stream=True):
                if message.get('type') == 'message':
                    content = message.get('data', {}).get('content', '')
                    if content:
                        print(content, end='', flush=True)
                elif message.get('type') == 'error':
                    print(f"\n错误: {message.get('data', {}).get('content', '')}")
                    break
                elif message.get('type') == 'end_of_stream':
                    print()
                    break
            
            print()
    
    except KeyboardInterrupt:
        print("\n聊天已结束")
    finally:
        # 清理会话
        await client.delete_session()
        print("会话已清理")


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1 and sys.argv[1] == "chat":
        # 交互式聊天模式
        asyncio.run(demo_streaming_chat())
    else:
        # 基本演示模式
        asyncio.run(demo_basic_usage())


