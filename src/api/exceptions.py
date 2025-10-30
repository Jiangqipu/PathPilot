"""
API 异常处理
定义自定义异常类和全局异常处理器
"""

from typing import Optional, Dict, Any
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
import traceback
import logging

logger = logging.getLogger(__name__)


class PathPilotAPIException(Exception):
    """PathPilot API 基础异常类"""
    
    def __init__(
        self, 
        message: str, 
        error_code: str = "INTERNAL_ERROR",
        status_code: int = 500,
        details: Optional[Dict[str, Any]] = None
    ):
        self.message = message
        self.error_code = error_code
        self.status_code = status_code
        self.details = details or {}
        super().__init__(self.message)


class SessionNotFoundError(PathPilotAPIException):
    """会话未找到异常"""
    
    def __init__(self, session_id: str):
        super().__init__(
            message=f"会话 {session_id} 不存在或已过期",
            error_code="SESSION_NOT_FOUND",
            status_code=404,
            details={"session_id": session_id}
        )


class InvalidModelError(PathPilotAPIException):
    """无效模型异常"""
    
    def __init__(self, model_name: str):
        super().__init__(
            message=f"模型 {model_name} 不存在或不可用",
            error_code="INVALID_MODEL",
            status_code=400,
            details={"model_name": model_name}
        )


class MCPConnectionError(PathPilotAPIException):
    """MCP 连接异常"""
    
    def __init__(self, server_name: str):
        super().__init__(
            message=f"MCP 服务器 {server_name} 连接失败",
            error_code="MCP_CONNECTION_ERROR",
            status_code=503,
            details={"server_name": server_name}
        )


class ValidationError(PathPilotAPIException):
    """参数验证异常"""
    
    def __init__(self, field: str, message: str):
        super().__init__(
            message=f"参数验证失败: {field} - {message}",
            error_code="VALIDATION_ERROR",
            status_code=400,
            details={"field": field, "validation_message": message}
        )


async def pathpilot_exception_handler(request: Request, exc: PathPilotAPIException) -> JSONResponse:
    """PathPilot 自定义异常处理器"""
    logger.error(f"PathPilot API 异常: {exc.error_code} - {exc.message}")
    
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "message": exc.message,
            "error_code": exc.error_code,
            "details": exc.details,
            "timestamp": exc.timestamp if hasattr(exc, 'timestamp') else None
        }
    )


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """HTTP 异常处理器"""
    logger.error(f"HTTP 异常: {exc.status_code} - {exc.detail}")
    
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "message": str(exc.detail),
            "error_code": "HTTP_ERROR",
            "details": {"status_code": exc.status_code},
            "timestamp": None
        }
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """请求验证异常处理器"""
    logger.error(f"请求验证失败: {exc.errors()}")
    
    return JSONResponse(
        status_code=422,
        content={
            "success": False,
            "message": "请求参数验证失败",
            "error_code": "VALIDATION_ERROR",
            "details": {
                "validation_errors": exc.errors(),
                "body": exc.body
            },
            "timestamp": None
        }
    )


async def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """通用异常处理器"""
    logger.error(f"未处理的异常: {type(exc).__name__} - {str(exc)}")
    logger.error(f"异常堆栈: {traceback.format_exc()}")
    
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "message": "服务器内部错误",
            "error_code": "INTERNAL_SERVER_ERROR",
            "details": {
                "exception_type": type(exc).__name__,
                "exception_message": str(exc)
            },
            "timestamp": None
        }
    )


