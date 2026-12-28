"""Phase 6 第二块：生成链路里的只读工具上下文。

三阶段（plan/outline/artifact）在 ``APP_TOOL_FRAMEWORK_ENABLED`` 打开时会先调用
``project_overview``，把项目摘要注入 provider 的 ``tools_context`` 参数。

- 开关关闭：本模块不执行任何工具，返回空结果，provider 参数与旧版一致。
- 工具失败（超时、执行异常、项目不存在等）：只记录日志并返回错误码，绝不阻断
  生成；多 Agent 打开时由编排器写一条 failed 交接记录用于审计。
"""
import logging
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from core import error_codes
from core.exceptions import AppError
from services import tool_executor

logger = logging.getLogger(__name__)

CONTEXT_TOOL_NAME = "project_overview"


@dataclass(frozen=True)
class ToolContextResult:
    """一次工具上下文采集的结果；error_code 非空表示已降级为无工具上下文。"""

    text: Optional[str] = None
    error_code: Optional[str] = None
    reason: Optional[str] = None
    tool: str = CONTEXT_TOOL_NAME


class GenerationToolContext:
    """绑定一次生成请求的只读工具采集器。"""

    def __init__(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        project_id: int,
        run_id: Optional[str] = None,
    ):
        self.db = db
        self.user_id = user_id
        self.project_id = project_id
        self.run_id = run_id

    async def collect(self, stage: str) -> ToolContextResult:
        if not tool_executor.is_tool_framework_enabled():
            return ToolContextResult()

        try:
            result = await tool_executor.execute_tool(
                CONTEXT_TOOL_NAME,
                context=tool_executor.ToolContext(
                    db=self.db,
                    user_id=self.user_id,
                    project_id=self.project_id,
                    run_id=self.run_id,
                ),
                permissions=tool_executor.permissions_for_user(None),
                for_generation=True,
            )
        except AppError as exc:
            logger.warning(
                "生成阶段读取工具失败，已降级为无工具上下文：stage=%s code=%s",
                stage,
                exc.code,
            )
            return ToolContextResult(
                error_code=exc.code, reason=exc.message, tool=CONTEXT_TOOL_NAME
            )
        except Exception as exc:  # noqa: BLE001 - 工具失败绝不阻断生成
            logger.warning(
                "生成阶段读取工具异常，已降级为无工具上下文：stage=%s", stage, exc_info=True
            )
            return ToolContextResult(
                error_code=error_codes.TOOL_EXECUTION_FAILED,
                reason=type(exc).__name__,
                tool=CONTEXT_TOOL_NAME,
            )

        output = result.output
        #: 版本只认已存为版本（有 tag）；草稿单列，并注明当前内容类型，避免误判页面停在最后一次确认。
        text = (
            f"项目上下文：名称={output.get('name', '')}；"
            f"状态={output.get('status', '')}；"
            f"当前版本={output.get('current_version_tag') or '无（草稿）'}；"
            f"当前内容类型={output.get('current_version_kind', 'none')}；"
            f"已存为版本数={output.get('saved_version_count', 0)}；"
            f"未确认草稿数={output.get('draft_count', 0)}；"
            f"描述={str(output.get('description') or '')[:120]}"
        )
        return ToolContextResult(text=text, tool=CONTEXT_TOOL_NAME)
