"""产物契约：随变更单传递的结构化约束，不承载生成逻辑。

契约把“运行时初始状态”和“仅展示样例”分成两个字段，核心字段带来源
（用户明确 / 领域默认 / 模型推导）。本模块只定义数据形状与最小一致性校验；
应用类型识别、领域模板和断言推导见 ``services.artifact_contract``。
"""
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from schemas.acceptance import AcceptanceAssertion

Source = Literal["user_explicit", "domain_default", "model_inferred"]
RuntimeKind = Literal["interactive", "static", "mixed"]
ApplyOn = Literal["launch", "restart", "launch_and_restart"]
ValueType = Literal["int", "float", "bool", "string", "enum", "list", "object"]
RenderMode = Literal["static_label", "placeholder", "demo_panel"]


class ContractApp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=80)
    runtime_kind: RuntimeKind = "interactive"
    source: Source
    confidence: Literal["high", "medium", "low"] = "medium"


class ContractInvariant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,63}$")
    statement: str = Field(min_length=1, max_length=200)
    #: 机器可读的不变量类型；验收引擎只认这些原语，不认应用名。
    kind: Literal["grid", "containment", "value", "state", "persistence"] = "state"
    component_id: Optional[str] = Field(default=None, max_length=64)
    selector_id: Optional[str] = Field(default=None, max_length=64)
    #: grid: rows/cols；containment: container_selector_id；其它原语按需扩展。
    params: Dict[str, Any] = Field(default_factory=dict)
    source: Source
    evidence: str = Field(min_length=1, max_length=240)


class InitialStateEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,63}$")
    value: Any
    value_type: ValueType
    apply_on: ApplyOn
    source: Source
    evidence: str = Field(min_length=1, max_length=240)
    required: bool = True
    #: 可选的验收定位信息；没有定位信息就不猜测，不生成断言。
    component_id: Optional[str] = Field(default=None, max_length=64)
    selector_id: Optional[str] = Field(default=None, max_length=64)
    assertion: Optional[Literal["count", "value", "text_value", "presence"]] = None
    assertion_id: Optional[str] = Field(
        default=None, pattern=r"^[a-z][a-z0-9_-]{0,31}$"
    )
    description: str = Field(default="", max_length=120)


class DisplaySample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,63}$")
    label: str = Field(min_length=1, max_length=80)
    value: Any
    runtime: Literal[False]
    render: RenderMode
    shown_in: str = Field(min_length=1, max_length=64)
    source: Source
    note: str = Field(default="", max_length=160)


class ContractComponent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    name: str = Field(min_length=1, max_length=80)
    role: Literal[
        "board", "score", "control", "status", "dialog", "list", "form", "text", "other"
    ]
    runtime: bool = True
    source: Source
    description: str = Field(default="", max_length=120)


class ContractSelector(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,63}$")
    component_id: str = Field(min_length=1, max_length=64)
    selector: str = Field(min_length=1, max_length=200)
    stability: Literal["stable", "best_effort"] = "stable"
    #: 稳定选择器默认必须在产物中存在；可选组件显式设 false。
    required: bool = True
    source: Source


class ContractFeature(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,63}$")
    statement: str = Field(min_length=1, max_length=200)
    source: Source
    acceptance_ids: List[str] = Field(default_factory=list, max_length=8)


class ContractStorageKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=120)
    purpose: str = Field(min_length=1, max_length=120)
    scope: Literal["local", "session"] = "local"
    on_missing: Literal["zero", "empty", "preserve", "prompt"] = "zero"
    #: 可选：刷新后校验的展示选择器与期望值；缺省表示只声明存储键，不生成断言。
    selector_id: Optional[str] = Field(default=None, max_length=64)
    assertion: Optional[Literal["value", "text_value", "count"]] = None
    expected: Optional[Any] = None
    source: Source


class ContractEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,63}$")
    #: restart/move 可被通用验收引擎识别；action 只作为说明。
    kind: Literal["restart", "move", "action", "persistence"] = "action"
    trigger: str = Field(min_length=1, max_length=160)
    target: str = Field(min_length=1, max_length=64)
    handler: str = Field(min_length=1, max_length=200)
    depends_on: List[str] = Field(default_factory=list, max_length=8)
    #: move: selector_id/container_selector_id/keys；其它动作按需扩展。
    params: Dict[str, Any] = Field(default_factory=dict)
    source: Source


class ContractDependency(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["library", "api", "asset"]
    name: str = Field(min_length=1, max_length=120)
    required: bool = False
    source: Source


class ContractProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement_digest: str = Field(min_length=8, max_length=80)
    requirement_quote: str = Field(min_length=1, max_length=400)
    created_by: Literal["rules", "rules+template", "model", "legacy_derived"]
    base_contract_id: Optional[str] = Field(default=None, max_length=64)


class ContractOpenQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    question: str = Field(min_length=1, max_length=200)
    blocking: bool = False
    default_if_unanswered: str = Field(default="", max_length=120)


class ContractPatchOperation(BaseModel):
    """手动编辑允许的单条契约变更；section 是白名单闭集。"""

    model_config = ConfigDict(extra="forbid")

    op: Literal["upsert", "remove"]
    section: Literal["selectors", "initial_state", "display_samples", "components"]
    key: str = Field(min_length=1, max_length=64)
    #: upsert 必填；remove 不允许携带，避免“删除时顺手改了别的东西”。
    value: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def _check_value(self) -> "ContractPatchOperation":
        if self.op == "upsert" and self.value is None:
            raise ValueError("upsert 必须提供 value")
        if self.op == "remove" and self.value is not None:
            raise ValueError("remove 不允许提供 value")
        return self


class ContractPatch(BaseModel):
    """契约 patch：只允许选择器、初始值、展示样例与组件增删。"""

    model_config = ConfigDict(extra="forbid")

    operations: List[ContractPatchOperation] = Field(min_length=1, max_length=20)


class ArtifactContract(BaseModel):
    """一份完整的契约快照；计划阶段允许 components/features 暂为空。"""

    model_config = ConfigDict(extra="forbid")

    contract_version: int = Field(default=1, ge=1, le=1)
    contract_id: str = Field(min_length=1, max_length=64)
    base_version_id: Optional[int] = None
    app: ContractApp
    invariants: List[ContractInvariant] = Field(default_factory=list, max_length=8)
    initial_state: List[InitialStateEntry] = Field(default_factory=list, max_length=24)
    display_samples: List[DisplaySample] = Field(default_factory=list, max_length=8)
    components: List[ContractComponent] = Field(default_factory=list, max_length=20)
    features: List[ContractFeature] = Field(default_factory=list, max_length=12)
    selectors: List[ContractSelector] = Field(default_factory=list, max_length=30)
    storage_keys: List[ContractStorageKey] = Field(default_factory=list, max_length=5)
    events: List[ContractEvent] = Field(default_factory=list, max_length=12)
    dependencies: List[ContractDependency] = Field(default_factory=list, max_length=8)
    acceptance: List[AcceptanceAssertion] = Field(default_factory=list, max_length=8)
    open_questions: List[ContractOpenQuestion] = Field(default_factory=list, max_length=6)
    provenance: ContractProvenance
    truncated: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_contract(self) -> "ArtifactContract":
        state_keys = [item.key for item in self.initial_state]
        if len(state_keys) != len(set(state_keys)):
            raise ValueError("initial_state 的 key 必须唯一")
        sample_keys = [item.key for item in self.display_samples]
        if len(sample_keys) != len(set(sample_keys)):
            raise ValueError("display_samples 的 key 必须唯一")
        if set(state_keys) & set(sample_keys):
            raise ValueError("展示样例不能与初始状态共用 key")
        component_ids = [item.id for item in self.components]
        if len(component_ids) != len(set(component_ids)):
            raise ValueError("components 的 id 必须唯一")
        selector_ids = [item.id for item in self.selectors]
        if len(selector_ids) != len(set(selector_ids)):
            raise ValueError("selectors 的 id 必须唯一")
        selectors = [item.selector for item in self.selectors]
        if len(selectors) != len(set(selectors)):
            raise ValueError("同一个 CSS 选择器不能绑定多个语义目标")
        known_components = set(component_ids)
        for selector in self.selectors:
            if known_components and selector.component_id not in known_components:
                raise ValueError(f"选择器 {selector.id} 指向不存在的组件 {selector.component_id}")
        for sample in self.display_samples:
            if sample.runtime is not False:
                raise ValueError("display_samples 必须 runtime=false")
        if self.app.type == "game.2048" and not self.initial_state:
            raise ValueError("2048 契约缺少 initial_state")
        return self

    def state_value(self, key: str, default: Any = None) -> Any:
        for item in self.initial_state:
            if item.key == key:
                return item.value
        return default

    def state_entry(self, key: str) -> Optional[InitialStateEntry]:
        return next((item for item in self.initial_state if item.key == key), None)

    def selector(self, selector_id: str, default: str = "") -> str:
        for item in self.selectors:
            if item.id == selector_id:
                return item.selector
        return default

    def to_payload(self) -> Dict[str, Any]:
        return self.model_dump(mode="json")
