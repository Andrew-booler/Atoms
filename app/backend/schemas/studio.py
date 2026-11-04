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


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""


class ProjectSummary(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    status: Optional[str] = None
    current_version: Optional[int] = None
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
    version_no: int
    label: Optional[str] = None
    created_at: Optional[datetime] = None


class VersionDetail(VersionSummary):
    project_id: int
    plan_summary: Optional[str] = None
    artifact_html: str


class ProjectDetail(BaseModel):
    project: ProjectSummary
    messages: List[MessageOut]
    versions: List[VersionSummary]
    current_artifact: Optional[str] = None


class PlanRequest(BaseModel):
    requirement: str = Field(min_length=1)
    profile: Optional[str] = None


class PlanPayload(BaseModel):
    summary: str
    stack: List[str] = []
    steps: List[Dict[str, str]] = []
    files: List[Dict[str, str]] = []


class PlanResponse(BaseModel):
    plan: PlanPayload
    message: MessageOut
    model: str


class OutlineRequest(BaseModel):
    requirement: str = Field(min_length=1)
    plan_summary: str = ""
    profile: Optional[str] = None


class OutlinePayload(BaseModel):
    title: str
    sections: List[Dict[str, Any]] = []
    interactions: List[str] = []
    seed_data: List[str] = []


class OutlineResponse(BaseModel):
    outline: OutlinePayload
    model: str


class ArtifactRequest(BaseModel):
    requirement: str = Field(min_length=1)
    plan_summary: str = ""
    outline: OutlinePayload
    profile: Optional[str] = None
    base_version_id: Optional[int] = None
    revision_note: Optional[str] = None


class EditArtifactRequest(BaseModel):
    html: str = Field(min_length=1)
    note: str = Field(default="", max_length=200)


class BuildResponse(BaseModel):
    project: ProjectSummary
    version: VersionSummary
    message: MessageOut
    outline_title: str
    artifact_html: str
    preview_url: Optional[str] = None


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