"""
API 数据模型定义
使用 Pydantic 定义请求和响应的数据结构
"""

from typing import Dict, List, Optional, Any, Union
from pydantic import BaseModel, Field
from datetime import datetime


class BaseResponse(BaseModel):
    """基础响应模型"""
    success: bool = Field(description="请求是否成功")
    message: str = Field(description="响应消息")
    timestamp: datetime = Field(default_factory=datetime.now, description="响应时间戳")


class ErrorResponse(BaseResponse):
    """错误响应模型"""
    success: bool = Field(default=False, description="请求失败")
    error_code: str = Field(description="错误代码")
    details: Optional[Dict[str, Any]] = Field(default=None, description="错误详情")


class ModelInfo(BaseModel):
    """模型信息模型"""
    name: str = Field(description="模型名称")
    display_name: str = Field(description="显示名称")
    provider: str = Field(description="提供商")
    description: Optional[str] = Field(default=None, description="模型描述")
    max_tokens: Optional[int] = Field(default=None, description="最大令牌数")
    temperature: Optional[float] = Field(default=None, description="温度参数")


class SessionInfo(BaseModel):
    """会话信息模型"""
    session_id: str = Field(description="会话ID")
    created_at: datetime = Field(description="创建时间")
    last_activity: datetime = Field(description="最后活动时间")
    history_length: int = Field(description="历史消息数量")
    last_message_summary: Optional[str] = Field(default=None, description="最后一条消息摘要")


class CreateSessionRequest(BaseModel):
    """创建会话请求模型"""
    pass  # 目前不需要额外参数


class CreateSessionResponse(BaseResponse):
    """创建会话响应模型"""
    success: bool = Field(default=True, description="请求成功")
    data: SessionInfo = Field(description="会话信息")


class GetSessionResponse(BaseResponse):
    """获取会话响应模型"""
    success: bool = Field(default=True, description="请求成功")
    data: SessionInfo = Field(description="会话信息")


class ChatMessage(BaseModel):
    """聊天消息模型"""
    role: str = Field(description="消息角色", pattern="^(user|assistant|system)$")
    content: str = Field(description="消息内容")
    timestamp: datetime = Field(default_factory=datetime.now, description="消息时间戳")


class ChatRequest(BaseModel):
    """聊天请求模型"""
    query: str = Field(description="用户查询", min_length=1, max_length=10000)
    model: str = Field(description="使用的模型名称")
    stream: bool = Field(default=True, description="是否使用流式响应")
    session_context: Optional[Dict[str, Any]] = Field(default=None, description="会话上下文")


class ChatResponse(BaseResponse):
    """聊天响应模型（非流式）"""
    success: bool = Field(default=True, description="请求成功")
    data: Dict[str, Any] = Field(description="聊天响应数据")


class StreamMessage(BaseModel):
    """流式消息模型"""
    type: str = Field(description="消息类型")
    data: Dict[str, Any] = Field(description="消息数据")
    timestamp: datetime = Field(default_factory=datetime.now, description="消息时间戳")


class GetModelsResponse(BaseResponse):
    """获取模型列表响应模型"""
    success: bool = Field(default=True, description="请求成功")
    data: List[ModelInfo] = Field(description="模型列表")


class HealthCheckResponse(BaseResponse):
    """健康检查响应模型"""
    success: bool = Field(default=True, description="服务正常")
    data: Dict[str, Any] = Field(description="服务状态信息")
