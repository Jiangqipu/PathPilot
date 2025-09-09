from abc import ABC, abstractmethod
from typing import Dict, Any, Optional, List
import asyncio

class BasePlugin(ABC):
    """插件基类定义"""
    
    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.enabled = self.config.get('enabled', True)
        
    @abstractmethod
    def get_name(self) -> str:
        """返回插件名称"""
        pass
        
    @abstractmethod
    async def initialize(self) -> bool:
        """初始化插件，返回是否成功"""
        pass
        
    @abstractmethod
    async def cleanup(self):
        """清理插件资源"""
        pass
        
    def is_enabled(self) -> bool:
        """检查插件是否启用"""
        return self.enabled
