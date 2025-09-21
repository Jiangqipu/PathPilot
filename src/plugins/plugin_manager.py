from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Any, Type

from .base_plugin import BasePlugin
from .memory_plugin import MemoryPlugin
from .reflection_plugin import ReflectionPlugin


class PluginManager:
    """Central manager for optional plugins."""

    DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "plugins_config.json"

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        # config may be passed as {"memory": {...}} or omitted to load from file
        self.config: Dict[str, Any] = self._load_config(config)
        self.plugins: Dict[str, BasePlugin] = {}
        self._initialize_plugins()

    def _load_config(self, inline_config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if inline_config:
            return inline_config.get("plugins", inline_config)

        path = self.DEFAULT_CONFIG_PATH
        if not path.exists():
            return {}

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"插件配置解析失败: {exc}")
            return {}

        if isinstance(data, dict):
            plugins_section = data.get("plugins", data)
            if isinstance(plugins_section, dict):
                return plugins_section
        return {}

    def _initialize_plugins(self) -> None:
        """Create plugin instances based on config, even if disabled."""
        available_plugins: Dict[str, Type[BasePlugin]] = {
            "memory": MemoryPlugin,
            "reflection": ReflectionPlugin,
        }

        for name, plugin_cls in available_plugins.items():
            plugin_config = self.config.get(name, {})
            try:
                self.plugins[name] = plugin_cls(plugin_config)
            except Exception as exc:
                print(f"插件 {name} 实例化失败: {exc}")

    async def initialize_all(self) -> Dict[str, bool]:
        """Initialise all enabled plugins and report status."""
        results: Dict[str, bool] = {}
        for name, plugin in self.plugins.items():
            if not plugin.is_enabled():
                results[name] = False
                continue
            try:
                results[name] = await plugin.initialize()
            except Exception as exc:
                print(f"插件 {name} 初始化失败: {exc}")
                results[name] = False
        return results

    async def cleanup_all(self) -> None:
        """Clean up all plugins."""
        for name, plugin in self.plugins.items():
            try:
                await plugin.cleanup()
            except Exception as exc:
                print(f"插件 {name} 清理失败: {exc}")

    def get_plugin(self, name: str) -> Optional[BasePlugin]:
        """Return plugin instance or None."""
        return self.plugins.get(name)

    def is_plugin_enabled(self, name: str) -> bool:
        """Check whether a plugin is enabled."""
        plugin = self.plugins.get(name)
        return plugin.is_enabled() if plugin else False

    def get_enabled_plugins(self) -> List[str]:
        """List the names of enabled plugins."""
        return [name for name, plugin in self.plugins.items() if plugin.is_enabled()]
