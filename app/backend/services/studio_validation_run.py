"""单次真实验证的运行容器：一个验证只建一个项目、每个阶段只成功调用一次。"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict, Optional

from services import ai_usage


class ValidationRun:
    def __init__(self, *, budget_tokens: int = 20_000):
        self.budget_tokens = max(0, int(budget_tokens))
        self.project_id: Optional[int] = None
        self._stage_results: Dict[str, Any] = {}
        self._in_progress: set[str] = set()
        ai_usage.start_budget(self.budget_tokens)

    async def ensure_project(self, factory: Callable[[], Awaitable[int]]) -> int:
        """第一次创建项目；后续调用直接复用，避免脚本/重试重复建项目。"""
        if self.project_id is None:
            self.project_id = int(await factory())
        return self.project_id

    async def run_stage(
        self,
        stage: str,
        factory: Callable[[], Awaitable[Any]],
    ) -> Any:
        """每个阶段只成功执行一次；重复调用返回缓存，不重复消耗 token。"""
        if stage in self._stage_results:
            return self._stage_results[stage]
        if stage in self._in_progress:
            raise RuntimeError(f"stage already running: {stage}")
        self._in_progress.add(stage)
        try:
            result = await factory()
        finally:
            self._in_progress.discard(stage)
        self._stage_results[stage] = result
        return result

    def budget(self) -> Dict[str, Any]:
        return ai_usage.budget_snapshot()

    def close(self) -> None:
        ai_usage.reset_budget()
