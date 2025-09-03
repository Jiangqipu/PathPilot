import asyncio
import sys
import os
import signal

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.langgraph_app import LangGraphApp
from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager

async def main_loop(app: LangGraphApp):
    while True:
        try:
            user_query = await asyncio.to_thread(input, "🗣️  请输入您的问题: ")
            user_query = user_query.strip()
            
            if user_query.lower() in ['quit', 'exit', '退出', 'q']: break
            if not user_query: continue
            
            print(f"\n{'='*50}")
            result = await app.run(user_query)
            print(f"\n🎯 查询结果:\n  📝 问题: {result.get('query')}\n  🤖 LLM: {result.get('llm_provider')}\n  🔧 使用工具: {', '.join(result.get('tools_used', []))}\n  💬 回答:\n{result.get('response')}")
            print(f"{'='*50}\n")
            
        except (KeyboardInterrupt, asyncio.CancelledError): break
        except Exception as e: print(f"❌ 处理过程中出现错误: {e}")

async def main():
    print("=== LangGraph + 高德MCP + 12306MCP 智能助手 ===")
    
    llm_manager = None
    mcp_manager = None
    
    try:
        llm_manager = UnifiedLLMManager()
        mcp_manager = MultiMCPManager()
        await mcp_manager.connect_all()
        
        if not mcp_manager.connected_servers:
            print("\n❌ 没有任何 MCP 服务连接成功，程序无法运行。")
            return

        app = LangGraphApp(llm_manager, mcp_manager)
        
        selected_model = llm_manager.display_model_menu()
        if not selected_model: return
        
        print(f"\n🚀 启动智能助手，使用模型: {llm_manager.get_current_model().display_name}")
        
        await main_loop(app)

    finally:
        print("\n👋 再见！正在清理所有资源...")
        if mcp_manager: await mcp_manager.disconnect_all()
        await asyncio.sleep(0.5)

if __name__ == "__main__":
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    main_task = loop.create_task(main())

    if sys.platform != "win32":
        try:
            loop.add_signal_handler(signal.SIGINT, main_task.cancel)
            loop.add_signal_handler(signal.SIGTERM, main_task.cancel)
        except NotImplementedError: pass

    try:
        loop.run_until_complete(main_task)
    except asyncio.CancelledError: pass
    finally:
        print("✅ 程序已优雅地退出。")
