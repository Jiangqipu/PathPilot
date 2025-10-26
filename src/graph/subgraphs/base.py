from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.graph import StateGraph, END

from src.graph.task_types import DomainTaskResult, TaskBuildContext, TaskCoroutine, TaskBuilder


class TaskSubgraphState(TypedDict, total=False):
    context: TaskBuildContext
    task_coroutine: TaskCoroutine
    task_result: DomainTaskResult
    logs: List[str]
    skip_reason: str


@dataclass(slots=True)
class TaskSubgraphOutput:
    name: str
    result: Optional[DomainTaskResult]
    logs: List[str]
    skipped: bool = False
    skip_reason: Optional[str] = None


class TaskSubgraphRunner:
    """Wrap TaskBuilder as a LangGraph subgraph for unified execution flow."""

    def __init__(self, name: str, builder: TaskBuilder) -> None:
        self._name = name
        self._builder = builder
        self._graph = self._build_graph()

    async def run(self, context: TaskBuildContext) -> TaskSubgraphOutput:
        initial_state: TaskSubgraphState = {
            "context": context,
            "logs": [],
        }
        final_state: TaskSubgraphState = await self._graph.ainvoke(
            initial_state,
            config={"configurable": {"subgraph": self._name}},
        )

        logs = list(final_state.get("logs") or [])
        skip_reason = final_state.get("skip_reason")
        result = final_state.get("task_result")

        return TaskSubgraphOutput(
            name=self._name,
            result=result,
            logs=logs,
            skipped=skip_reason is not None and result is None,
            skip_reason=skip_reason,
        )

    def _build_graph(self):
        graph = StateGraph(TaskSubgraphState)

        graph.add_node("prepare", self._prepare_node)
        graph.add_conditional_edges(
            "prepare",
            self._route_after_prepare,
            {"execute": "execute", "skip": "skip"},
        )

        graph.add_node("execute", self._execute_node)
        graph.add_edge("execute", END)

        graph.add_node("skip", self._skip_node)
        graph.add_edge("skip", END)

        graph.set_entry_point("prepare")
        return graph.compile()

    async def _prepare_node(self, state: TaskSubgraphState, _: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        context = state.get("context")
        logs = list(state.get("logs") or [])
        if context is None:
            logs.append(f"  -> 子图[{self._name}] 缺少执行上下文，跳过")
            return {"logs": logs, "skip_reason": "missing_context"}

        try:
            task_coroutine = self._builder(context)
        except Exception as exc:  # pragma: no cover
            logs.append(f"  -> 构建任务失败: {exc!r}")
            failure = DomainTaskResult(
                name=context.name,
                status="failed",
                tool=None,
                args=None,
                payload={"success": False, "error": str(exc)},
                metadata={"subgraph": self._name},
                logs=[f"构建任务失败: {exc!r}"],
            )
            return {
                "task_result": failure,
                "logs": logs,
            }

        if task_coroutine is None:
            logs.append(f"  -> 子图[{self._name}] 条件不满足，跳过执行")
            return {"logs": logs, "skip_reason": "builder_returned_none"}

        return {
            "task_coroutine": task_coroutine,
            "logs": logs,
        }

    def _route_after_prepare(self, state: TaskSubgraphState) -> str:
        if state.get("skip_reason") is not None:
            return "skip"
        return "execute"

    async def _execute_node(self, state: TaskSubgraphState, _: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        logs = list(state.get("logs") or [])
        task_coroutine = state.get("task_coroutine")
        if task_coroutine is None:
            return {"logs": logs}

        result = await task_coroutine
        logs.extend(list(result.logs or []))
        return {
            "task_result": result,
            "logs": logs,
        }

    async def _skip_node(self, state: TaskSubgraphState, _: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return {
            "logs": list(state.get("logs") or []),
            "skip_reason": state.get("skip_reason"),
        }


__all__ = ["TaskSubgraphRunner", "TaskSubgraphOutput"]
