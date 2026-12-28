"""Phase 19：行为验收断言与结果的传输对象。

断言原语是闭集：新增原语必须先改本文档与对应测试。所有模型
``extra="forbid"``，模型补全的未知字段会被 Pydantic 直接拒绝。
"""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

Primitive = Literal[
    "initial_state",
    "count",
    "text_value",
    "attribute",
    "post_interaction",
    "geometry",
    "persistence",
    "no_errors",
]

CheckKind = Literal["count", "text", "number", "attribute", "geometry", "no_errors"]

PRIMITIVES: tuple[str, ...] = (
    "initial_state",
    "count",
    "text_value",
    "attribute",
    "post_interaction",
    "geometry",
    "persistence",
    "no_errors",
)

#: 每个原语允许使用的判定类型；闭集之外不执行。
_ALLOWED_CHECKS: Dict[str, set] = {
    "initial_state": {"count", "text", "number", "attribute"},
    "count": {"count"},
    "text_value": {"text", "number"},
    "attribute": {"attribute"},
    "post_interaction": {"count", "text", "number", "attribute", "geometry", "no_errors"},
    "geometry": {"geometry"},
    "persistence": {"count", "text", "number", "attribute"},
    "no_errors": {"no_errors"},
}


class AcceptanceAction(BaseModel):
    """执行断言前的交互步骤；只允许闭集动作。"""

    model_config = ConfigDict(extra="forbid")

    type: Literal["click", "key", "wait"]
    selector: Optional[str] = Field(default=None, max_length=200)
    key: Optional[str] = Field(default=None, max_length=40)
    millis: Optional[int] = Field(default=None, ge=0, le=5000)

    @model_validator(mode="after")
    def _check_required_fields(self) -> "AcceptanceAction":
        if self.type == "click" and not self.selector:
            raise ValueError("click 动作必须提供 selector")
        if self.type == "key" and not self.key:
            raise ValueError("key 动作必须提供 key")
        if self.type == "wait" and self.millis is None:
            raise ValueError("wait 动作必须提供 millis")
        return self


class AcceptanceCheck(BaseModel):
    """单条判定；一条断言可包含多个判定（如开局同时校验数量与分数）。"""

    model_config = ConfigDict(extra="forbid")

    kind: CheckKind
    selector: Optional[str] = Field(default=None, max_length=200)
    equals: Optional[Union[str, int, float, bool]] = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    attribute: Optional[str] = Field(default=None, max_length=80)
    container: Optional[str] = Field(default=None, max_length=200)
    relation: Optional[Literal["inside", "no_overlap"]] = None
    tolerance: float = Field(default=0, ge=0, le=1000)

    @model_validator(mode="after")
    def _check_required_fields(self) -> "AcceptanceCheck":
        if self.kind in {"count", "text", "number", "attribute", "geometry"} and not self.selector:
            if not (self.kind == "geometry" and self.container):
                raise ValueError(f"{self.kind} 判定必须提供 selector")
        if self.kind == "attribute" and not self.attribute:
            raise ValueError("attribute 判定必须提供 attribute 名称")
        if self.kind == "geometry":
            if not self.container or not self.relation:
                raise ValueError("geometry 判定必须提供 container 与 relation")
        if self.kind == "number" and self.equals is None and self.minimum is None and self.maximum is None:
            raise ValueError("number 判定必须提供 equals/minimum/maximum 之一")
        return self


class AcceptanceExpectation(BaseModel):
    """断言的可执行部分：可选前置动作、是否刷新、判定列表。"""

    model_config = ConfigDict(extra="forbid")

    steps: List[AcceptanceAction] = Field(default_factory=list, max_length=8)
    reload: bool = False
    checks: List[AcceptanceCheck] = Field(min_length=1, max_length=5)


class AcceptanceAssertion(BaseModel):
    """一条可判定真假的断言；每条都必须带来源引用。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    source_quote: str = Field(min_length=1, max_length=200)
    primitive: Primitive
    target: str = Field(default="", max_length=200)
    expectation: AcceptanceExpectation
    tolerance: float = Field(default=0, ge=0, le=1000)
    #: new：本轮新增；regression：父版本已验收的回归断言。
    origin: Literal["new", "regression"] = "new"
    #: 目标选择器不存在时的处理；契约驱动断言默认记 not_applicable 而不是猜。
    missing_target: Literal["fail", "not_applicable"] = "fail"

    @model_validator(mode="after")
    def _check_primitive_contract(self) -> "AcceptanceAssertion":
        allowed = _ALLOWED_CHECKS[self.primitive]
        actual = {check.kind for check in self.expectation.checks}
        if not actual <= allowed:
            raise ValueError(f"{self.primitive} 不允许判定类型 {sorted(actual - allowed)}")
        if self.primitive == "post_interaction" and not self.expectation.steps:
            raise ValueError("post_interaction 必须提供至少一个交互步骤")
        if self.primitive not in {"post_interaction", "persistence"} and self.expectation.steps:
            raise ValueError(f"{self.primitive} 不允许交互步骤")
        if self.primitive == "persistence" and not self.expectation.reload:
            raise ValueError("persistence 必须 reload=True")
        if self.primitive != "persistence" and self.expectation.reload:
            raise ValueError(f"{self.primitive} 不允许 reload")
        return self


class AcceptanceResult(BaseModel):
    """逐条执行结果；只保留最小证据，不含 HTML 与截图。"""

    model_config = ConfigDict(extra="forbid")

    assertion_id: str
    primitive: str
    origin: str = "new"
    passed: bool
    not_applicable: bool = False
    selector: Optional[str] = None
    expected: Optional[Any] = None
    actual: Optional[Any] = None
    duration_ms: int = 0
    error: Optional[str] = None


class AcceptanceReportOut(BaseModel):
    """验收报告对外的只读结构：只含断言与最小证据，不含 HTML 与截图。"""

    id: int
    project_id: int
    version_id: Optional[int] = None
    iteration_id: Optional[int] = None
    status: str
    #: 报告执行时的产物内容指纹；与版本行 content_sha256 对不上即视为不匹配。
    content_sha256: Optional[str] = None
    #: 1 为首轮验收，2 为回注失败证据后的自动重试。
    attempt: int = 1
    retry_of_report_id: Optional[int] = None
    assertions: List[Dict[str, Any]] = Field(default_factory=list)
    results: List[Dict[str, Any]] = Field(default_factory=list)
    deleted_assertions: List[Dict[str, Any]] = Field(default_factory=list)
    runner: str = ""
    duration_ms: int = 0
    created_at: Optional[datetime] = None


class AcceptanceRepairPatch(BaseModel):
    """Phase 20：定向样式/脚本/区块补丁；只允许替换目标块内部内容。"""

    model_config = ConfigDict(extra="forbid")

    target: Literal["style", "script", "section"]
    content: str = Field(min_length=1, max_length=20000)
    section_key: Optional[str] = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _check_target_fields(self) -> "AcceptanceRepairPatch":
        if self.target == "section":
            if not (self.section_key or "").strip():
                raise ValueError("section_key_required")
        elif self.section_key is not None:
            raise ValueError("section_key_not_allowed")
        return self


class AcceptanceRepairOut(BaseModel):
    """一次定向修复尝试的审计记录；不保存父/子 HTML 正文。"""

    id: int
    project_id: int
    version_id: Optional[int] = None
    iteration_id: Optional[int] = None
    base_report_id: Optional[int] = None
    round: int = 1
    target: str
    status: str
    plan: Dict[str, Any] = Field(default_factory=dict)
    result_report_id: Optional[int] = None
    reason: Optional[str] = None
    created_at: Optional[datetime] = None


class AcceptanceReportListOut(BaseModel):
    reports: List[AcceptanceReportOut] = Field(default_factory=list)
    #: Phase 20：该版本的定向修复尝试（含补丁非法/应用失败等未产生报告的轮次）。
    repairs: List[AcceptanceRepairOut] = Field(default_factory=list)


class AcceptanceDecisionRequest(BaseModel):
    """验收失败后的终态决策；``risk_publish`` 必须显式 confirm 并写审计。"""

    action: Literal["keep", "manual_fix", "risk_publish", "confirm_unverified"]
    reason: str = Field(default="", max_length=200)
    confirm: bool = False
    report_id: Optional[int] = None


class AcceptanceDecisionOut(BaseModel):
    id: int
    action: str
    version_id: int
    #: 对外只给版本 tag；未存为版本时为 None（草稿），不回传内部行号。
    version_tag: Optional[str] = None
    #: 当前指针指向版本的 tag；指向草稿时为空。
    project_current_version_tag: Optional[str] = None
    created_at: Optional[datetime] = None


class UnverifiedConfirmRequest(BaseModel):
    """手动编辑继承断言失败后的显式确认：确认一次即可推进当前指针。"""

    confirm: bool = False
    reason: str = Field(default="", max_length=200)
