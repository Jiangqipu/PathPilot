"""
标准响应格式
提供统一的 API 响应包装器
"""

from typing import Any, Dict, Optional, Union
from datetime import datetime
from fastapi.responses import JSONResponse, StreamingResponse
from .models import BaseResponse, ErrorResponse


def success_response(
    data: Any = None,
    message: str = "请求成功",
    status_code: int = 200
) -> JSONResponse:
    """成功响应包装器"""
    response_data = {
        "success": True,
        "message": message,
        "timestamp": datetime.now().isoformat(),
    }
    
    if data is not None:
        response_data["data"] = data
    
    return JSONResponse(
        status_code=status_code,
        content=response_data
    )


def error_response(
    message: str = "请求失败",
    error_code: str = "UNKNOWN_ERROR",
    status_code: int = 400,
    details: Optional[Dict[str, Any]] = None
) -> JSONResponse:
    """错误响应包装器"""
    response_data = {
        "success": False,
        "message": message,
        "error_code": error_code,
        "details": details or {},
        "timestamp": datetime.now().isoformat(),
    }
    
    return JSONResponse(
        status_code=status_code,
        content=response_data
    )


def created_response(
    data: Any = None,
    message: str = "资源创建成功"
) -> JSONResponse:
    """创建成功响应包装器"""
    return success_response(data=data, message=message, status_code=201)


def not_found_response(
    message: str = "资源未找到",
    error_code: str = "NOT_FOUND"
) -> JSONResponse:
    """未找到响应包装器"""
    return error_response(
        message=message,
        error_code=error_code,
        status_code=404
    )


def bad_request_response(
    message: str = "请求参数错误",
    error_code: str = "BAD_REQUEST",
    details: Optional[Dict[str, Any]] = None
) -> JSONResponse:
    """错误请求响应包装器"""
    return error_response(
        message=message,
        error_code=error_code,
        status_code=400,
        details=details
    )


def internal_error_response(
    message: str = "服务器内部错误",
    error_code: str = "INTERNAL_ERROR",
    details: Optional[Dict[str, Any]] = None
) -> JSONResponse:
    """内部错误响应包装器"""
    return error_response(
        message=message,
        error_code=error_code,
        status_code=500,
        details=details
    )


def service_unavailable_response(
    message: str = "服务暂时不可用",
    error_code: str = "SERVICE_UNAVAILABLE",
    details: Optional[Dict[str, Any]] = None
) -> JSONResponse:
    """服务不可用响应包装器"""
    return error_response(
        message=message,
        error_code=error_code,
        status_code=503,
        details=details
    )


def stream_response(
    generator,
    media_type: str = "text/event-stream"
) -> StreamingResponse:
    """流式响应包装器"""
    return StreamingResponse(
        generator,
        media_type=media_type,
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"  # 禁用 Nginx 缓冲
        }
    )


