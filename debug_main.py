#!/usr/bin/env python3
import asyncio
import sys
import os
import signal
import traceback

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from src.langgraph_app import LangGraphApp
from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager

async def main():
    print("=== 调试主程序启动过程 ===")
    
    llm_manager = None
    mcp_manager = None
    
    try:
        print("\n1. 初始化LLM管理器...")
        llm_manager = UnifiedLLMManager()
        print(f"✅ LLM管理器初始化成功，可用模型: {len(llm_manager.available_models)}")
        
        print("\n2. 初始化MCP管理器...")
        mcp_manager = MultiMCPManager()
        await mcp_manager.connect_all()
        print(f"✅ MCP管理器初始化成功，已连接服务器: {len(mcp_manager.connected_servers)}")
        
        if not mcp_manager.connected_servers:
            print("❌ 没有任何 MCP 服务连接成功，程序无法运行。")
            return
        
        print("\n3. 创建LangGraph应用...")
        app = LangGraphApp(llm_manager, mcp_manager)
        print("✅ LangGraph应用创建成功")
        
        print("\n4. 显示模型选择菜单...")
        selected_model = llm_manager.display_model_menu()
        print(f"✅ 模型选择结果: {selected_model}")
        
        if not selected_model:
            print("❌ 没有选择模型，程序退出")
            return
        
        print(f"\n🚀 启动智能助手，使用模型: {llm_manager.get_current_model().display_name}")
        
        # 简单测试一次查询
        print("\n5. 测试查询处理...")
        result = await app.run("测试查询")
        print(f"✅ 查询处理成功: {result.get('response', '无响应')[:100]}...")
        
    except Exception as e:
        print(f"❌ 主程序异常: {e}")
        traceback.print_exc()
    finally:
        print("\n👋 清理资源...")
        if mcp_manager:
            await mcp_manager.disconnect_all()
        await asyncio.sleep(0.5)
        print("✅ 程序退出")

if __name__ == "__main__":
    asyncio.run(main())