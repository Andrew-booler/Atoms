"""Studio 接口的 Pydantic 传输对象，只放路由间传递的数据形状，不承载业务逻辑。"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class ModelOption(BaseModel):
    key: str
    model: str
    label: str
    hint: str
    # 档位绑定信息（真实 AI 模式下填写；模拟输出模式下为空）。
    provider: str = ""
    provider_label: str = ""
    model_label: str = ""


class ModelsResponse(BaseModel):
    profiles: List[ModelOption]
    default_profile: str
    #: 多 Agent 开关状态：前端据此决定是否走问题卡澄清流程（默认关闭）。
    multi_agent_enabled: bool = False


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""


class ProjectSummary(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    status: Optional[str] = None
    #: 当前指针指向的版本行号（仅内部排序用，不作为用户可见版本号）。
    current_version: Optional[int] = None
    #: 当前指针指向版本的 tag（v1、v5）；指向未存为版本的草稿时为空。
    current_version_tag: Optional[str] = None
    preview_ready: Optional[bool] = None
    version_count: int = 0
    updated_at: Optional[datetime] = None


class MessageOut(BaseModel):
    id: int
    role: str
    kind: Optional[str] = None
    content: str
    meta: Dict[str, Any] = {}
    created_at: Optional[datetime] = None


class MessageCreate(BaseModel):
    role: str = Field(pattern="^(user|assistant|system)$")
    kind: str = "requirement"
    content: str
    meta: Dict[str, Any] = {}


class VersionSummary(BaseModel):
    id: int
    #: 内部草稿行号（动作序），只用于排序；用户可见版本标识只认 tag。
    internal_version_no: Optional[int] = None
    label: Optional[str] = None
    created_at: Optional[datetime] = None
    #: Phase 19：最近一次行为验收结论；为空表示验收未启用或尚未验收。
    acceptance_status: Optional[str] = None
    #: 2.0 版本层：只有显式“存为版本”才有的不可变 tag；未存为版本时为空（仍是草稿）。
    tag: Optional[str] = None
    #: 变更类型（initial/revision/feature/manual_edit）；旧版本可能为空。
    change_kind: Optional[str] = None
    #: 该版本提交是否为当前指针的祖先（即是否在当前主线上）；旁支为 False。
    on_mainline: bool = False


class DraftCommitOut(BaseModel):
    """草稿层的一条提交：每次用户动作一次提交，不占版本号。"""

    sha: str
    parent_sha: Optional[str] = None
    committed_at: Optional[str] = None
    #: 该提交是否为当前指针的祖先（即是否在当前主线上）；旁支为 False。
    on_mainline: bool = False


class DraftListResponse(BaseModel):
    project_id: int
    drafts: List[DraftCommitOut] = []


class VersionListResponse(BaseModel):
    """版本卡列表：只含已显式“存为版本”的 tag；草稿仍走 /drafts。"""

    project_id: int
    versions: List[VersionSummary] = []


class WorkspaceReconcileOut(BaseModel):
    """对账结果：只报告与登记审计，不删除、不改写任何 tag/提交。"""

    project_id: int
    tags_checked: int = 0
    orphan_tags: List[str] = []
    dangling_version_ids: List[int] = []
    tag_drift_version_ids: List[int] = []
    tag_rewritten: List[str] = []
    audited: int = 0
    issues: int = 0


class VersionDetail(VersionSummary):
    project_id: int
    plan_summary: Optional[str] = None
    #: 2.0：正文以 Git 仓库为权威；快照缺失/损坏时为 None，前端显式处理空值。
    artifact_html: Optional[str] = None
    # Phase 18 范围 7：版本详情只读字段；旧版本没有对应记录时显式为空。
    generation_mode: Optional[str] = None
    fallback_reason: Optional[str] = None
    requirement: Optional[str] = None
    revision_note: Optional[str] = None
    outline: Optional[Dict[str, Any]] = None
    #: 契约快照；历史版本没有契约时为空，status 显式标记 missing。
    contract: Optional[Dict[str, Any]] = None
    contract_status: str = "missing"
    feature_snapshot: Optional[Dict[str, Any]] = None
    #: stored=有落库快照；missing=历史版本没有快照，不临时推导或调用模型。
    feature_snapshot_status: str = "missing"
    previous_version: Optional[VersionSummary] = None
    feature_diff: Optional[Dict[str, Any]] = None
    #: no_previous_version / current_snapshot_missing / previous_snapshot_missing。
    feature_diff_reason: Optional[str] = None
    #: N2 手动编辑安全扫描审计：mode/blocked/warnings；生成版本为空。
    manual_edit_security: Optional[Dict[str, Any]] = None


class VersionBackfillResponse(BaseModel):
    project_id: int
    scanned: int
    created: int
    skipped: int


class ProjectDetail(BaseModel):
    project: ProjectSummary
    messages: List[MessageOut]
    versions: List[VersionSummary]
    current_artifact: Optional[str] = None


class PlanRequest(BaseModel):
    requirement: str = Field(min_length=1)
    profile: Optional[str] = None
    #: Phase 18：计划阶段预建 Iteration 时使用；有父版本即按 feature 归类。
    base_version_id: Optional[int] = None
    #: 变更类型；旧客户端可能继续传 generation_mode，路由层做兼容。
    change_kind: Optional[str] = None
    generation_mode: Optional[str] = None


class PlanPayload(BaseModel):
    summary: str
    stack: List[str] = []
    steps: List[Dict[str, str]] = []
    files: List[Dict[str, str]] = []
    #: 产物契约草稿；旧客户端/旧计划没有该字段时为空，下游按缺失处理。
    contract: Optional[Dict[str, Any]] = None


class PlanResponse(BaseModel):
    plan: PlanPayload
    message: MessageOut
    model: str
    #: Phase 18：关联的变更单；旧接口未创建时为 None。
    iteration_id: Optional[int] = None


class AgentQuestion(BaseModel):
    """问题卡中的一个问题；options 为空表示自由文本作答。"""

    id: str
    prompt: str
    options: List[str] = []


class QuestionAskRequest(BaseModel):
    requirement: str = Field(min_length=1)
    profile: Optional[str] = None


class QuestionAskResponse(BaseModel):
    questions: List[AgentQuestion] = []
    #: 未追问时为 None；追问时写入一条 kind=question 的助手消息。
    message: Optional[MessageOut] = None
    model: str = ""
    #: Phase 5 checkpoint：问题步骤归属的变更单（开关关闭时为 None）。
    iteration_id: Optional[int] = None


class QuestionAnswerItem(BaseModel):
    id: str = Field(min_length=1)
    answer: str = Field(min_length=1)


class QuestionAnswerRequest(BaseModel):
    answers: List[QuestionAnswerItem]


class QuestionAnswerResponse(BaseModel):
    #: 已拼接补充信息的需求文本，前端原样提交给既有计划接口。
    requirement: str
    message: MessageOut


class OutlineRequest(BaseModel):
    requirement: str = Field(min_length=1)
    plan_summary: str = ""
    profile: Optional[str] = None
    iteration_id: Optional[int] = None
    base_version_id: Optional[int] = None
    #: 变更类型：revision 时尝试基于父 Outline 做增量补丁。
    change_kind: Optional[str] = None
    #: 旧字段兼容；值属于变更类型时按 change_kind 处理。
    generation_mode: Optional[str] = None
    #: 用户已确认「允许整页重做」：revision 增量补丁失败后由此显式走全量。
    allow_full_rebuild: bool = False


class OutlinePayload(BaseModel):
    title: str
    sections: List[Dict[str, Any]] = []
    #: Phase 18 范围 6：版本级功能契约，用于覆盖检查与快照。
    features: List[str] = []
    interactions: List[str] = []
    seed_data: List[str] = []
    #: 产物契约：运行初始状态与展示样例的分界；计划阶段回填。
    contract: Optional[Dict[str, Any]] = None


class OutlineResponse(BaseModel):
    outline: OutlinePayload
    model: str
    iteration_id: Optional[int] = None
    #: 生成方式：full / outline_patch / fallback。
    generation_mode: str = "full"
    #: 兼容旧字段；新客户端读取 generation_mode。
    outline_mode: Optional[str] = None
    fallback_reason: Optional[str] = None


class ArtifactRequest(BaseModel):
    requirement: str = Field(min_length=1)
    plan_summary: str = ""
    outline: OutlinePayload
    #: 页面结构阶段回填的契约；为空时由服务端按需求/父版本补建。
    contract: Optional[Dict[str, Any]] = None
    profile: Optional[str] = None
    base_version_id: Optional[int] = None
    revision_note: Optional[str] = None
    #: Phase 18：复用计划阶段预建的 Iteration；为空时新建。
    iteration_id: Optional[int] = None
    #: 变更类型；为空时按 base_version_id / revision_note 自动判定。
    change_kind: Optional[str] = None
    #: 生成方式；为空时由服务端根据父版本与 Outline 自动选择。
    generation_mode: Optional[str] = None
    #: /outline 返回的 full / outline_patch / fallback；决定 artifact 是否尝试分节替换。
    outline_mode: Optional[str] = None
    #: 用户已确认本次移除未在需求中说明的旧功能，允许发布新版本。
    confirm_feature_removal: bool = False
    #: Phase 19：验收未执行或无可执行断言时，用户显式确认后允许发布（仍不记为通过）。
    confirm_acceptance: bool = False
    #: Phase 19 第二批：请求删除父版本已验收的回归断言；必须先显式确认。
    remove_assertion_ids: List[str] = Field(default_factory=list, max_length=20)
    confirm_assertion_removal: bool = False


class EditArtifactRequest(BaseModel):
    html: str = Field(min_length=1)
    note: str = Field(default="", max_length=200)
    #: Phase 19：同上，验收未执行时的显式确认。
    confirm_acceptance: bool = False
    #: N2：手动编辑携带的契约 patch（只允许白名单字段，见设计 §8 D3）。
    #: 用原始字典接收，由服务层统一校验，保证非法字段返回明确错误码。
    contract_patch: Optional[Dict[str, Any]] = None


class DiscardEditRequest(BaseModel):
    """丢弃手动编辑：回到进入编辑前的内容，不在主线留残留提交。"""

    #: 进入编辑时加载的版本；与 commit_sha 至少给一个。
    base_version_id: Optional[int] = None
    #: 或者直接给进入编辑前的提交 sha。
    commit_sha: Optional[str] = Field(default=None, max_length=64)


class DiscardEditOut(BaseModel):
    project_id: int
    #: 被丢弃的草稿提交（若有）；回到目标提交后不再位于主线。
    discarded_commit_sha: Optional[str] = None
    restored_commit_sha: Optional[str] = None
    #: 回到的版本 tag；为 None 表示回到未存为版本的草稿或空内容。
    current_version_tag: Optional[str] = None
    current_version: Optional[int] = None


class ContractRevisionOut(BaseModel):
    id: int
    project_id: int
    version_id: Optional[int] = None
    iteration_id: Optional[int] = None
    #: manual_edit / generation
    source: str
    #: user / generator
    actor: str
    changes: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: Optional[datetime] = None


class ContractRevisionListOut(BaseModel):
    version_id: int
    revisions: List[ContractRevisionOut] = Field(default_factory=list)


class ChangeRequest(BaseModel):
    """Phase 18 统一变更入口：生成新版本或手动保存编辑结果。"""

    requirement: str = Field(min_length=1)
    plan_summary: str = ""
    outline: Optional[OutlinePayload] = None
    #: 变更契约；为空时由服务端按需求/父版本补建。
    contract: Optional[Dict[str, Any]] = None
    profile: Optional[str] = None
    base_version_id: Optional[int] = None
    revision_note: Optional[str] = None
    #: 计划阶段已预建的变更单；为空时新建。
    iteration_id: Optional[int] = None
    #: 手动编辑时直接提交完整 HTML；非空即视为 manual_edit。
    html: Optional[str] = None
    note: str = Field(default="", max_length=200)
    #: 变更类型：initial / revision / feature / manual_edit；为空时按规则自动判定。
    change_kind: Optional[str] = None
    #: 生成方式：full / section_patch / fallback；为空时自动选择。
    generation_mode: Optional[str] = None
    #: /outline 返回的 full / outline_patch / fallback；决定 artifact 是否尝试分节替换。
    outline_mode: Optional[str] = None
    #: 用户已确认本次移除未在需求中说明的旧功能，允许发布新版本。
    confirm_feature_removal: bool = False
    #: Phase 19：验收未执行或无可执行断言时，用户显式确认后允许发布（仍不记为通过）。
    confirm_acceptance: bool = False
    #: Phase 19 第二批：请求删除父版本已验收的回归断言；必须先显式确认。
    remove_assertion_ids: List[str] = Field(default_factory=list, max_length=20)
    confirm_assertion_removal: bool = False
    #: N2：手动编辑携带的契约 patch；生成路径不允许使用（只允许 manual_edit）。
    #: 用原始字典接收，由服务层统一校验，保证非法字段返回明确错误码。
    contract_patch: Optional[Dict[str, Any]] = None


class BuildResponse(BaseModel):
    project: ProjectSummary
    version: VersionSummary
    message: MessageOut
    outline_title: str
    artifact_html: str
    preview_url: Optional[str] = None
    #: Phase 18：本次变更对应的 Iteration id，旧版本或无变更单时为空。
    iteration_id: Optional[int] = None
    #: full / section_patch / fallback。
    generation_mode: Optional[str] = None
    fallback_reason: Optional[str] = None


class ExecutionResponse(BaseModel):
    id: int
    version_id: int
    status: str
    preview_url: str
    started_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None


class RestoreRequest(BaseModel):
    version_id: int


class BuildStartResponse(BaseModel):
    build_id: str


class BuildEventOut(BaseModel):
    seq: int
    type: str
    stage: Optional[str] = None
    message: Optional[str] = None
    data: Dict[str, Any] = {}
    created_at: Optional[datetime] = None


class BuildEventsResponse(BaseModel):
    build_id: Optional[str] = None
    events: List[BuildEventOut] = []


class AgentHandoffOut(BaseModel):
    id: int
    run_id: str
    seq: int
    from_role: Optional[str] = None
    to_role: Optional[str] = None
    stage: str
    status: str
    payload: Dict[str, Any] = {}
    error_code: Optional[str] = None
    duration_ms: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class AgentHandoffsResponse(BaseModel):
    handoffs: List[AgentHandoffOut] = []


class ToolDescriptorOut(BaseModel):
    name: str
    description: str
    source: str
    permission: str
    project_scoped: bool
    operation: str = "read"
    available: bool = True


class ToolsResponse(BaseModel):
    tools: List[ToolDescriptorOut] = []


class ToolRunRequest(BaseModel):
    input: Dict[str, Any] = {}
    confirm: bool = False


class ToolRunResponse(BaseModel):
    name: str
    output: Dict[str, Any] = {}
    duration_ms: int


# ---------- Phase 11：工作区上下文与知识条目 ----------
class ProjectContextOut(BaseModel):
    project_id: int
    system_prompt: str = ""
    #: 是否会在生成时注入（读开关 APP_PROJECT_CONTEXT_ENABLED，仅表示能力状态）。
    enabled: bool = False
    knowledge_count: int = 0
    #: 与 services.project_context.MAX_PROMPT_CHARS 一致，便于前端提示。
    prompt_char_limit: int = 1000
    updated_at: Optional[datetime] = None


class ProjectContextUpdate(BaseModel):
    system_prompt: str = Field(default="", max_length=1000)


class KnowledgeEntryOut(BaseModel):
    id: int
    title: str = ""
    content: str
    created_at: Optional[datetime] = None


class KnowledgeEntryCreate(BaseModel):
    title: str = Field(default="", max_length=120)
    content: str = Field(min_length=1, max_length=2000)


class KnowledgeListResponse(BaseModel):
    entries: List[KnowledgeEntryOut] = []
    count: int = 0


# ---------- Phase 12：任务队列 ----------
class TaskEnqueueRequest(BaseModel):
    #: plan / outline / artifact；编辑产物不进入队列（可能携带完整 HTML）。
    kind: str = Field(pattern="^(plan|outline|artifact)$")
    payload: Dict[str, Any] = {}


class TaskReorderRequest(BaseModel):
    position: int = Field(ge=0)


class TaskQueueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    kind: str
    status: str
    paused: bool = False
    position: int = 0
    enqueued_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    error_reason: Optional[str] = None
    error_message: Optional[str] = None
    result: Dict[str, Any] = {}


class TaskQueueListResponse(BaseModel):
    enabled: bool = False
    tasks: List[TaskQueueOut] = []


class CheckpointStepOut(BaseModel):
    """单个阶段步骤：只含状态与恢复摘要，不返回产物 HTML。"""

    id: int
    stage: str
    status: str
    attempt: int = 1
    error_code: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class CheckpointOut(BaseModel):
    iteration_id: int
    #: 恢复起点：None 表示已全部完成；开关关闭时路由直接 404。
    resume_stage: Optional[str] = None
    steps: List[CheckpointStepOut] = []


class CheckpointResumeResponse(BaseModel):
    iteration_id: int
    #: False 表示幂等短路（已完成，未重复执行阶段或创建版本）。
    resumed: bool = False
    stage: Optional[str] = None
    status: Optional[str] = None
    version_id: Optional[int] = None