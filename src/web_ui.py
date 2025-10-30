import asyncio
import json
import uuid
from typing import Dict, List, Optional
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
from cachetools import TTLCache

from .unified_llm_manager import UnifiedLLMManager
from .multi_mcp_manager import MultiMCPManager
from .langgraph_app import LangGraphApp
from .session_logger import SessionLogger

# 导入新的 API 模块
from .api.routes import router as api_router, initialize_api_managers
from .api.models import ChatRequest
from .api.exceptions import (
    pathpilot_exception_handler,
    http_exception_handler,
    validation_exception_handler,
    general_exception_handler
)

# --- 应用设置 ---
app = FastAPI(
    title="PathPilot API",
    description="基于 LangGraph 的智能路径规划服务",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc"
)

# 静态文件服务
app.mount("/static", StaticFiles(directory="static"), name="static")

# CORS 中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3100",
        "http://127.0.0.1:3100",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册异常处理器
app.add_exception_handler(Exception, general_exception_handler)
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(ValueError, validation_exception_handler)

# 注册 API 路由
app.include_router(api_router)

# --- 全局管理器和状态 ---
print("正在初始化全局管理器...")
llm_manager = UnifiedLLMManager()
mcp_manager = MultiMCPManager()
session_logger = SessionLogger()

# --- 核心修改点: 使用 TTLCache 替换全局字典 ---
# 会话将在不活跃 1 小时 (3600 秒) 后自动被移除。
# maxsize=1024 表示最多可以同时管理 1024 个会话。
session_apps: TTLCache[str, LangGraphApp] = TTLCache(maxsize=1024, ttl=3600)
session_queues: TTLCache[str, asyncio.Queue] = TTLCache(maxsize=1024, ttl=3600)

# 初始化 API 管理器
initialize_api_managers(llm_manager, mcp_manager, session_apps, session_queues, session_logger)

# --- 兼容性端点（向后兼容） ---
# 注意：新的标准化 API 端点位于 /api/v1/ 路径下
# 建议使用新的 API 端点以获得更好的错误处理和响应格式

@app.get("/", response_class=HTMLResponse)
async def get_index():
    """主页 - 返回静态 HTML 页面"""
    with open("static/index.html", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())

@app.get("/models")
async def get_models_legacy():
    """获取模型列表（兼容性端点）"""
    return {"models": [model.dict() for model in llm_manager.available_models]}

@app.post("/new_session")
async def new_session_legacy():
    """创建新会话（兼容性端点）"""
    session_id = str(uuid.uuid4())
    session_apps[session_id] = LangGraphApp(llm_manager, mcp_manager, max_consecutive_failures=4)
    session_queues[session_id] = asyncio.Queue()
    
    # 记录会话创建日志
    session_logger.log_session_created(session_id)
    
    print(f"新会话已创建: {session_id} (1小时后过期)")
    return {"session_id": session_id}

@app.api_route("/session_state/{session_id}", methods=["GET", "POST"])
async def get_session_state_legacy(session_id: str):
    """获取会话状态（兼容性端点，支持 GET 和 POST）"""
    if session_id not in session_apps: 
        return {"error": "无效或已过期的会话"}
    app_instance = session_apps[session_id]
    history = app_instance.conversation_history
    last_message_summary = ""
    if history:
        last_message = history[-1]
        last_message_summary = f"{type(last_message).__name__}: {str(last_message.content)[:50]}..."
    return {"session_id": session_id, "history_length": len(history), "last_message_summary": last_message_summary}

@app.delete("/session/{session_id}")
async def delete_session_legacy(session_id: str):
    """删除会话（兼容性端点）"""
    if session_id not in session_apps:
        return {"error": "会话不存在或已过期"}
    
    # 记录会话删除日志
    session_logger.log_session_deleted(session_id, "manual")
    
    # 删除会话相关数据
    if session_id in session_apps:
        del session_apps[session_id]
    if session_id in session_queues:
        del session_queues[session_id]
    
    print(f"会话已删除: {session_id}")
    return {"message": "会话删除成功", "session_id": session_id}

@app.post("/stream/{session_id}")
async def stream_chat_legacy(session_id: str, chat_request: ChatRequest, request: Request):
    """流式聊天（兼容性端点，仅支持 POST）"""
    if session_id not in session_apps or session_id not in session_queues:
        async def error_generator(): 
            yield f"data: {json.dumps({'type': 'error', 'data': '无效或已过期的会话ID。请开启一个新会话。'})}\n\n"
        return StreamingResponse(error_generator(), media_type="text/event-stream")

    # 访问缓存会刷新该会话的 TTL 计时器
    app_instance = session_apps[session_id]
    queue = session_queues[session_id]
    
    # 从请求体中获取参数
    query = chat_request.query
    model = chat_request.model
    
    # 记录用户输入
    session_logger.log_user_input(session_id, query, model)
    
    llm_manager.set_model_by_name(model)
    print(f"会话 {session_id} 的任务已开始: '{query}'")

    async def run_langgraph_in_background():
        try:
            # 我们现在直接将 update_queue 传递给 run 方法
            await app_instance.run(query, update_queue=queue)
        except Exception as e:
            error_message = f"发生错误: {str(e)}"
            await queue.put({"type": "error", "data": error_message})
            
            # 记录错误日志
            session_logger.log_session_error(session_id, str(e), "langgraph_execution")
            
            import traceback
            traceback.print_exc() # 同时在服务器控制台打印完整的错误信息
        finally:
            await queue.put({"type": "end_of_stream"})

    async def event_generator():
        task = asyncio.create_task(run_langgraph_in_background())
        accumulated_response = ""  # 累积响应内容
        
        while True:
            try:
                if await request.is_disconnected():
                    print(f"客户端已断开连接 (会话: {session_id})。")
                    task.cancel()
                    break
                
                update = await queue.get()
                
                if update.get("type") == "end_of_stream":
                    # 记录完整的模型输出
                    if accumulated_response.strip():
                        session_logger.log_model_output(
                            session_id, 
                            accumulated_response.strip(), 
                            model, 
                            "stream"
                        )
                    break
                
                # 累积响应内容
                if update.get("type") == "message" and update.get("data"):
                    content = update.get("data", "")
                    if isinstance(content, str):
                        accumulated_response += content
                
                yield f"data: {json.dumps(update)}\n\n"
                
            except asyncio.CancelledError:
                print(f"任务已取消 (会话: {session_id})。")
                break
            
    return StreamingResponse(event_generator(), media_type="text/event-stream")

async def startup_event():
    print("正在连接到 MCP 服务器...")
    await mcp_manager.connect_all()
    if mcp_manager.connected_servers:
        print("MCP 服务器已连接。")
    else:
        print("警告：没有任何 MCP 服务器连接成功。工具调用功能将不可用。")

app.add_event_handler("startup", startup_event)

if __name__ == "__main__":
    print("请在浏览器中访问 http://127.0.0.1:8090")
    uvicorn.run("src.web_ui:app", host="0.0.0.0", port=8090, reload=False)
