import asyncio
import json
import sys
import os
import signal

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.langgraph_app import LangGraphApp
from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager

async def main_loop(app: LangGraphApp):
    """[优化版] 修复了EOF错误处理，支持管道输入和交互模式。"""
    while True:
        try:
            # 动态生成输入提示，告知用户当前对话状态
            if app.conversation_history:
                prompt_text = "🗣️  [继续对话中] 请输入您的问题 (或 'new' 开启新对话): "
            else:
                prompt_text = "🗣️  请输入您的问题: "

            user_query = await asyncio.to_thread(input, prompt_text)
            user_query = user_query.strip()
            
            if user_query.lower() in ['quit', 'exit', '退出', 'q']:
                break
            
            # 清空历史记录的指令
            if user_query.lower() in ['new', 'clear', '重置', '新对话']:
                await app.clear_history()
                continue

            if not user_query:
                continue
            
            print(f"\n{'='*50}")
            result = await app.run(user_query)
            print(f"\n🎯 查询结果:\n  📝 问题: {result.get('query')}\n  🤖 LLM: {result.get('llm_provider')}\n  🔧 使用工具: {', '.join(result.get('tools_used', []))}\n  💬 回答:\n{result.get('response')}")
            progress = result.get("progress") if isinstance(result, dict) else None
            events = progress.get("events") if isinstance(progress, dict) else None
            if events:
                print(f"\n{'='*50}\n📊 阶段进度总览")
                if hasattr(app, "reset_progress_log_context"):
                    app.reset_progress_log_context()
                sorted_events = sorted(
                    events,
                    key=lambda evt: (
                        evt.get("order")
                        if isinstance(evt.get("order"), (int, float))
                        else 0
                    ),
                )
                for evt in sorted_events:
                    message = app._format_progress_event_message(evt) if hasattr(app, "_format_progress_event_message") else None
                    if message:
                        print(f"  {message}")
                print(f"{'='*50}")
            token_usage = result.get("token_usage") if isinstance(result, dict) else None
            if isinstance(token_usage, dict) and token_usage.get("total"):
                print(
                    f"  🔢 Token: prompt {token_usage.get('prompt', 0)} / "
                    f"completion {token_usage.get('completion', 0)} / total {token_usage.get('total', 0)}"
                )
            print(f"{'='*50}\n")
            
        except (KeyboardInterrupt, asyncio.CancelledError):
            break
        except EOFError:
            print(f"\n⚠️  检测到输入流结束，程序退出。")
            break
        except Exception as e:
            import traceback
            print("\n❌ 初始化或运行失败:", e)
            traceback.print_exc()
async def main():
        print("=== LangGraph + 高德MCP + 12306MCP 智能助手 ===")
        
        llm_manager = None
        mcp_manager = None
        app: LangGraphApp | None = None
        
        try:
            llm_manager = UnifiedLLMManager()
            mcp_manager = MultiMCPManager()
            await mcp_manager.connect_all()
            
            if not mcp_manager.connected_servers:
                print("\n❌ 没有任何 MCP 服务连接成功，程序无法运行。")
                return
    
            app = LangGraphApp(llm_manager, mcp_manager, max_consecutive_failures=4)
    
            default_model = llm_manager.auto_select_default_model("deepseek-chat")
            if not default_model:
                print("\n⚠️ 未找到可用的语言模型，将启用本地计划路由（无模型）。")
            model_obj = llm_manager.get_current_model()
            model_name = model_obj.display_name if model_obj else "Local Planner"
            print(f"\n🚀 启动智能助手，使用模型: {model_name}")
    
            await main_loop(app)
    
        except Exception as e:
            import traceback
            print("\n❌ 初始化或运行失败:", e)
            traceback.print_exc()
        finally:
            print("\n👋 再见！正在清理所有资源...")
            if app is not None:
                await app.shutdown()
            if mcp_manager:
                await mcp_manager.disconnect_all()
            await asyncio.sleep(0.5)

if __name__ == "__main__":
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    main_task = loop.create_task(main())

    if sys.platform != "win32":
        try:
            loop.add_signal_handler(signal.SIGINT, main_task.cancel)
            loop.add_signal_handler(signal.SIGTERM, main_task.cancel)
        except NotImplementedError:
            pass

    try:
        loop.run_until_complete(main_task)
    except asyncio.CancelledError:
        pass
    finally:
        print("✅ 程序已退出")
