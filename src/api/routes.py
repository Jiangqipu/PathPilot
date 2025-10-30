"""
API 路由定义
定义标准化的 RESTful API 端点
"""

import asyncio
import json
import uuid
from datetime import datetime
from typing import Dict, List, Optional, Any
from cachetools import TTLCache
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import StreamingResponse

from ..unified_llm_manager import UnifiedLLMManager
from ..multi_mcp_manager import MultiMCPManager
from ..langgraph_app import LangGraphApp
from .models import (
    CreateSessionRequest, CreateSessionResponse, GetSessionResponse,
    ChatRequest, ChatResponse, GetModelsResponse, HealthCheckResponse,
    SessionInfo, ModelInfo, StreamMessage
)
from .responses import (
    success_response, error_response, created_response, not_found_response,
    bad_request_response, stream_response
)
from .exceptions import (
    SessionNotFoundError, InvalidModelError
)

# 创建 API 路由器
router = APIRouter(prefix="/api/v1", tags=["PathPilot API"])

# 全局管理器（将在应用启动时初始化）
llm_manager: Optional[UnifiedLLMManager] = None
mcp_manager: Optional[MultiMCPManager] = None
session_apps: Optional[TTLCache[str, LangGraphApp]] = None
session_queues: Optional[TTLCache[str, asyncio.Queue]] = None


def get_managers():
    """获取全局管理器依赖"""
    if not llm_manager or not mcp_manager or not session_apps or not session_queues:
        raise HTTPException(status_code=503, detail="服务未初始化")
    return llm_manager, mcp_manager, session_apps, session_queues


@router.get("/health", response_model=HealthCheckResponse)
async def health_check():
    """健康检查端点"""
    try:
        llm_mgr, mcp_mgr, _, _ = get_managers()
        
        # 检查 LLM 管理器状态
        llm_status = {
            "available_models": len(llm_mgr.available_models),
            "current_model": llm_mgr.current_model.name if llm_mgr.current_model else None
        }
        
        # 检查 MCP 管理器状态
        mcp_status = {
            "connected_servers": len(mcp_mgr.connected_servers),
            "total_servers": len(mcp_mgr.servers_config),
            "server_names": list(mcp_mgr.connected_servers.keys())
        }
        
        return success_response(
            data={
                "llm_manager": llm_status,
                "mcp_manager": mcp_status,
                "status": "healthy"
            },
            message="服务运行正常"
        )
    except Exception as e:
        return error_response(
            message="健康检查失败",
            error_code="HEALTH_CHECK_FAILED",
            status_code=503,
            details={"error": str(e)}
        )


@router.get("/models", response_model=GetModelsResponse)
async def get_models():
    """获取可用模型列表"""
    try:
        llm_mgr, _, _, _ = get_managers()
        
        models = []
        for model in llm_mgr.available_models:
            models.append(ModelInfo(
                name=model.name,
                display_name=model.display_name,
                provider=model.provider,
                description=model.description,
                max_tokens=model.max_tokens,
                temperature=model.temperature
            ))
        
        return success_response(
            data=models,
            message="模型列表获取成功"
        )
    except Exception as e:
        return error_response(
            message="获取模型列表失败",
            error_code="GET_MODELS_FAILED",
            status_code=500,
            details={"error": str(e)}
        )


@router.post("/sessions", response_model=CreateSessionResponse)
async def create_session(request: CreateSessionRequest):
    """创建新会话"""
    try:
        _, _, session_apps_dict, session_queues_dict = get_managers()
        
        session_id = str(uuid.uuid4())
        session_apps_dict[session_id] = LangGraphApp(
            llm_manager, mcp_manager, max_consecutive_failures=4
        )
        session_queues_dict[session_id] = asyncio.Queue()
        
        session_info = SessionInfo(
            session_id=session_id,
            created_at=datetime.now(),
            last_activity=datetime.now(),
            history_length=0,
            last_message_summary=None
        )
        
        return created_response(
            data=session_info,
            message="会话创建成功"
        )
    except Exception as e:
        return error_response(
            message="创建会话失败",
            error_code="CREATE_SESSION_FAILED",
            status_code=500,
            details={"error": str(e)}
        )


@router.get("/sessions/{session_id}", response_model=GetSessionResponse)
async def get_session(session_id: str):
    """获取会话信息"""
    try:
        _, _, session_apps_dict, _ = get_managers()
        
        if session_id not in session_apps_dict:
            raise SessionNotFoundError(session_id)
        
        app_instance = session_apps_dict[session_id]
        history = app_instance.conversation_history
        
        last_message_summary = None
        if history:
            last_message = history[-1]
            last_message_summary = f"{type(last_message).__name__}: {str(last_message.content)[:50]}..."
        
        session_info = SessionInfo(
            session_id=session_id,
            created_at=datetime.now(),  # 这里应该从会话创建时记录
            last_activity=datetime.now(),
            history_length=len(history),
            last_message_summary=last_message_summary
        )
        
        return success_response(
            data=session_info,
            message="会话信息获取成功"
        )
    except SessionNotFoundError:
        return not_found_response("会话不存在或已过期")
    except Exception as e:
        return error_response(
            message="获取会话信息失败",
            error_code="GET_SESSION_FAILED",
            status_code=500,
            details={"error": str(e)}
        )


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    """删除会话"""
    try:
        _, _, session_apps_dict, session_queues_dict = get_managers()
        
        if session_id not in session_apps_dict:
            raise SessionNotFoundError(session_id)
        
        # 删除会话相关数据
        if session_id in session_apps_dict:
            del session_apps_dict[session_id]
        if session_id in session_queues_dict:
            del session_queues_dict[session_id]
        
        return success_response(
            message="会话删除成功"
        )
    except SessionNotFoundError:
        return not_found_response("会话不存在或已过期")
    except Exception as e:
        return error_response(
            message="删除会话失败",
            error_code="DELETE_SESSION_FAILED",
            status_code=500,
            details={"error": str(e)}
        )


@router.post("/sessions/{session_id}/chat")
async def chat_with_session(
    session_id: str,
    request: ChatRequest,
    http_request: Request
):
    """与会话进行聊天（流式响应）"""
    try:
        llm_mgr, _, session_apps_dict, session_queues_dict = get_managers()
        
        if session_id not in session_apps_dict or session_id not in session_queues_dict:
            raise SessionNotFoundError(session_id)
        
        # 验证模型
        available_models = [model.name for model in llm_mgr.available_models]
        if request.model not in available_models:
            raise InvalidModelError(request.model)
        
        # 获取会话实例
        app_instance = session_apps_dict[session_id]
        queue = session_queues_dict[session_id]
        
        # 设置模型
        llm_mgr.set_model_by_name(request.model)
        
        # 如果不需要流式响应，返回普通响应
        if not request.stream:
            try:
                result = await app_instance.run(request.query)
                return success_response(
                    data={"result": result},
                    message="聊天完成"
                )
            except Exception as e:
                return error_response(
                    message="聊天处理失败",
                    error_code="CHAT_PROCESSING_FAILED",
                    status_code=500,
                    details={"error": str(e)}
                )
        
        # 流式响应
        async def run_langgraph_in_background():
            try:
                await app_instance.run(request.query, update_queue=queue)
            except Exception as e:
                error_message = f"发生错误: {str(e)}"
                await queue.put({"type": "error", "data": error_message})
            finally:
                await queue.put({"type": "end_of_stream"})
        
        async def event_generator():
            task = asyncio.create_task(run_langgraph_in_background())
            while True:
                try:
                    if await http_request.is_disconnected():
                        task.cancel()
                        break
                    
                    update = await queue.get()
                    
                    if update.get("type") == "end_of_stream":
                        break
                    
                    # 创建流式消息
                    stream_msg = StreamMessage(
                        type=update.get("type", "message"),
                        data=update.get("data", {}),
                        timestamp=datetime.now()
                    )
                    
                    yield f"data: {stream_msg.json()}\n\n"
                    
                except asyncio.CancelledError:
                    break
        
        return stream_response(event_generator())
        
    except SessionNotFoundError:
        return not_found_response("会话不存在或已过期")
    except InvalidModelError:
        return bad_request_response("指定的模型不存在或不可用")
    except Exception as e:
        return error_response(
            message="聊天处理失败",
            error_code="CHAT_FAILED",
            status_code=500,
            details={"error": str(e)}
        )


def initialize_api_managers(
    llm_mgr: UnifiedLLMManager,
    mcp_mgr: MultiMCPManager,
    session_apps_dict: TTLCache[str, LangGraphApp],
    session_queues_dict: TTLCache[str, asyncio.Queue]
):
    """初始化 API 管理器（由主应用调用）"""
    global llm_manager, mcp_manager, session_apps, session_queues
    llm_manager = llm_mgr
    mcp_manager = mcp_mgr
    session_apps = session_apps_dict
    session_queues = session_queues_dict
    print("API 管理器初始化完成")
