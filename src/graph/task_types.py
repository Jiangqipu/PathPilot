from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional, Sequence, List, TYPE_CHECKING

if TYPE_CHECKING:
    from src.multi_mcp_manager import MultiMCPManager
    from src.plan_manager import PlanManager
    from src.tool_runtime_coordinator import ToolRuntimeCoordinator


class DomainTaskResult:
    __slots__ = ("name", "status", "tool", "args", "payload", "metadata", "logs", "session_patch")

    def __init__(
        self,
        name: str,
        status: str,
        tool: Optional[str],
        args: Optional[Dict[str, Any]],
        payload: Optional[Dict[str, Any]],
        metadata: Optional[Dict[str, Any]],
        logs: Optional[Sequence[str]] = None,
        session_patch: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.name = name
        self.status = status
        self.tool = tool
        self.args = args or {}
        self.payload = payload or {}
        self.metadata = metadata or {}
        self.logs = list(logs or [])
        self.session_patch = session_patch or {}


@dataclass
class TaskBuildContext:
    name: str
    analysis: Dict[str, Any]
    session_ctx: Dict[str, Any]
    plan_snapshot: List[Dict[str, Any]]
    static_config: Dict[str, Any]
    runtime_config: Dict[str, Any]
    mcp_manager: "MultiMCPManager"
    tool_runtime: "ToolRuntimeCoordinator"
    plan_manager: "PlanManager"


TaskCoroutine = Awaitable[DomainTaskResult]
TaskBuilder = Callable[[TaskBuildContext], Optional[TaskCoroutine]]
