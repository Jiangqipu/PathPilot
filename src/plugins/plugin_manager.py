from typing import Dict, List, Optional, Any
import asyncio
from .base_plugin import BasePlugin
from .memory_plugin import MemoryPlugin
from .reflection_plugin import ReflectionPlugin

class PluginManager:
    """插件管理器：管理所有可选插件"""
    
    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.plugins: Dict[str, BasePlugin] = {}
        self._initialize_plugins()
        
    def _initialize_plugins(self):
        """根据配置初始化插件"""
        # 内存插件配置
        memory_config = self.config.get('memory', {})
        self.plugins['memory'] = MemoryPlugin(memory_config)
        
        # 反思插件配置
        reflection_config = self.config.get('reflection', {})
        self.plugins['reflection'] = ReflectionPlugin(reflection_config)
        
    async def initialize_all(self) -> Dict[str, bool]:
        """初始化所有插件"""
        results = {}
        for name, plugin in self.plugins.items():
            try:
                results[name] = await plugin.initialize()
            except Exception as e:
                print(f插件 {name} 初始化失败: {e})
                results[name] = False
        return results
        
    async def cleanup_all(self):
        """清理所有插件"""
        for plugin in self.plugins.values():
            try:
                await plugin.cleanup()
            except Exception as e:
                print(f插件清理失败: {e})
                
    def get_plugin(self, name: str) -> Optional[BasePlugin]:
        """获取指定插件"""
        return self.plugins.get(name)
        
    def is_plugin_enabled(self, name: str) -> bool:
        """检查插件是否启用"""
        plugin = self.plugins.get(name)
        return plugin.is_enabled() if plugin else False
        
    def get_enabled_plugins(self) -> List[str]:
        """获取所有启用的插件名称"""
        return [name for name, plugin in self.plugins.items() if plugin.is_enabled()]
