from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass
class SessionContext:
    """轻量封装会话上下文，集中处理重置与绑定逻辑。

    内部仍使用 dict 以兼容现有依赖，通过 ``bind`` 可将外部状态
    回写至统一对象，避免在各节点中直接 new dict。
    """

    data: Dict[str, Any] = field(default_factory=lambda: {"geo_cache": {}, "station_codes": {}})

    def reset(self) -> Dict[str, Any]:
        """重置上下文为干净结构并返回可变字典引用。"""
        self.data = {"geo_cache": {}, "station_codes": {}}
        return self.data

    def bind(self, payload: Any) -> Dict[str, Any]:
        """绑定外部提供的上下文字典，自动兜底关键键。"""
        if isinstance(payload, dict):
            payload.setdefault("geo_cache", {})
            payload.setdefault("station_codes", {})
            self.data = payload
        else:
            # 不可用输入时退回初始结构
            self.reset()
        return self.data

    def unwrap(self) -> Dict[str, Any]:
        """返回底层可变字典，供节点直接读写。"""
        return self.data
