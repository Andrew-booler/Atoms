import { client } from './api';
import type { BuildEvent } from './build-stream';
import type { ModelNarrative } from './narrative';

export type Stage = 'plan' | 'outline' | 'artifact';

/** 构建终端：一次构建的事件集合（刷新后可回看）。 */
export interface BuildStartResponse {
  build_id: string;
}

export interface BuildEventsResponse {
  build_id?: string | null;
  events: BuildEvent[];
}

const withBuildId = (url: string, buildId?: string) =>
  buildId ? `${url}?build_id=${encodeURIComponent(buildId)}` : url;

export interface ModelOption {
  key: string;
  model: string;
  label: string;
  hint: string;
  /** 档位绑定的供应商（真实 AI 模式下发；模拟输出为空）。 */
  provider?: string;
  provider_label?: string;
  /** 面向上展示的模型名，如 GLM-4.7-Flash。 */
  model_label?: string;
}

export interface ModelsResponse {
  profiles: ModelOption[];
  default_profile: string;
  /** 多 Agent 开关：打开时提交需求前先走问题卡澄清。 */
  multi_agent_enabled?: boolean;
}

export interface ProjectSummary {
  id: number;
  name: string;
  description?: string | null;
  status?: string | null;
  /** 当前指针指向的版本行号（仅内部排序与定位，不作为用户可见版本号）。 */
  current_version?: number | null;
  /** 当前指针指向版本的 tag（v1、v5）；当前指向草稿时为空。 */
  current_version_tag?: string | null;
  preview_ready?: boolean | null;
  version_count: number;
  updated_at?: string | null;
}

export interface PlanStep {
  title: string;
  detail: string;
}

export interface PlanFile {
  path: string;
  purpose: string;
}

export interface PlanPayload {
  summary: string;
  stack: string[];
  steps: PlanStep[];
  files: PlanFile[];
}

export interface MessageMeta {
  plan?: PlanPayload;
  model?: string;
  requirement?: string;
  approved?: boolean;
  version_id?: number;
  title?: string;
  sections?: string[];
  interactions?: string[];
  base_version_id?: number | null;
  iteration_id?: number;
  generation_mode?: string;
  revision_note?: string | null;
  /** 问题卡：待回答的问题与是否已补充。 */
  questions?: AgentQuestion[];
  answered?: boolean;
  /** 模型自然语言说明（思考正文或结构化字段提取），只含自然语言。 */
  narrative?: ModelNarrative;
}

export interface StudioMessage {
  id: number;
  role: 'user' | 'assistant' | 'system';
  kind?: string | null;
  content: string;
  meta: MessageMeta;
  created_at?: string | null;
}

export interface VersionSummary {
  id: number;
  /** 内部草稿行号（动作序），只用于排序与定位；用户可见版本标识只认 tag。 */
  internal_version_no?: number | null;
  label?: string | null;
  created_at?: string | null;
  /** Phase 19：最近一次行为验收结论；为空表示未验收或验收未启用。 */
  acceptance_status?: AcceptanceStatus | null;
  /** 版本 tag（v1、v5）；为空表示这条记录仍是草稿，尚未“存为版本”。 */
  tag?: string | null;
  /** 变更类型（initial/revision/feature/manual_edit）；旧版本可能为空。 */
  change_kind?: GenerationMode | null;
  /** 该版本提交是否为当前指针的祖先（即是否在当前主线上）；旁支为 false。 */
  on_mainline?: boolean;
}

/** 草稿层的一条提交：每次用户动作一次提交，不占版本号、不共用版本编号。 */
export interface DraftCommit {
  sha: string;
  parent_sha?: string | null;
  committed_at?: string | null;
  /** 该提交是否为当前指针的祖先（即是否在当前主线上）；旁支为 false。 */
  on_mainline: boolean;
}

export interface VersionList {
  project_id: number;
  versions: VersionSummary[];
}

export interface DraftList {
  project_id: number;
  drafts: DraftCommit[];
}

export type AcceptanceStatus = 'passed' | 'failed' | 'unverified' | 'not_applicable';

/** 验收报告里的断言与逐条结果；只含最小证据，不含 HTML 与截图。 */
export interface AcceptanceAssertionRecord {
  id: string;
  source_quote?: string;
  primitive?: string;
  target?: string;
  origin?: 'new' | 'regression';
}

export interface AcceptanceResultRecord {
  assertion_id: string;
  primitive?: string;
  origin?: string;
  passed: boolean;
  selector?: string | null;
  expected?: unknown;
  actual?: unknown;
  duration_ms?: number;
  error?: string | null;
}

export interface AcceptanceDeletedAssertion {
  id: string;
  primitive?: string;
  target?: string;
  source_quote?: string;
  reason?: string;
}

export interface AcceptanceReport {
  id: number;
  project_id: number;
  version_id?: number | null;
  iteration_id?: number | null;
  status: AcceptanceStatus;
  /** 1 为首轮，2 为失败证据重试；Phase 20 定向修复会继续递增。 */
  attempt: number;
  retry_of_report_id?: number | null;
  assertions: AcceptanceAssertionRecord[];
  results: AcceptanceResultRecord[];
  deleted_assertions: AcceptanceDeletedAssertion[];
  runner?: string;
  duration_ms?: number;
  created_at?: string | null;
}

/** Phase 20：一次定向修复尝试的审计记录；不含 HTML。 */
export interface AcceptanceRepair {
  id: number;
  project_id: number;
  version_id?: number | null;
  iteration_id?: number | null;
  base_report_id?: number | null;
  round: number;
  target: 'style' | 'script' | 'section' | 'page' | string;
  status: string;
  plan: {
    target?: string;
    reason?: string;
    allowed_scope?: string;
    failed_assertion_ids?: string[];
    selectors?: string[];
    section_key?: string;
    block_index?: number;
    block_id?: string;
    block_reason?: string;
    failed_evidence?: Array<{
      id?: string;
      selector?: string | null;
      expected?: unknown;
      actual?: unknown;
      error?: string | null;
    }>;
  };
  result_report_id?: number | null;
  reason?: string | null;
  created_at?: string | null;
}

export interface AcceptanceReportList {
  reports: AcceptanceReport[];
  repairs?: AcceptanceRepair[];
}

export type AcceptanceDecisionAction = 'keep' | 'manual_fix' | 'risk_publish';

export interface AcceptanceDecision {
  id: number;
  action: AcceptanceDecisionAction;
  version_id: number;
  /** 对外只给版本 tag；未存为版本时为 null（草稿）。 */
  version_tag?: string | null;
  /** 当前指针指向版本的 tag；指向草稿时为空。 */
  project_current_version_tag?: string | null;
  created_at?: string | null;
}

export interface FeatureEntry {
  key?: string;
  label?: string;
  source?: string;
}

export interface FeatureDiff {
  previous_version_id: number;
  /** 对比基准的版本 tag；草稿为空。 */
  previous_version_tag?: string | null;
  added: FeatureEntry[];
  removed: FeatureEntry[];
  kept_count: number;
  renamed: { key?: string; from?: string; to?: string }[];
}

export interface FeatureSnapshot {
  version?: number;
  source?: string;
  title?: string;
  features?: FeatureEntry[];
}

export interface VersionDetail extends VersionSummary {
  project_id: number;
  plan_summary?: string | null;
  /** 2.0：正文以 Git 仓库为权威；快照缺失/损坏时为 null，前端需处理空值。 */
  artifact_html?: string | null;
  change_kind?: GenerationMode | null;
  generation_mode?: 'full' | 'outline_patch' | 'section_patch' | 'fallback' | null;
  fallback_reason?: string | null;
  requirement?: string | null;
  revision_note?: string | null;
  outline?: OutlinePayload | null;
  feature_snapshot?: FeatureSnapshot | null;
  feature_snapshot_status?: 'stored' | 'missing';
  previous_version?: VersionSummary | null;
  feature_diff?: FeatureDiff | null;
  feature_diff_reason?: string | null;
}

export interface ProjectDetail {
  project: ProjectSummary;
  messages: StudioMessage[];
  versions: VersionSummary[];
  current_artifact?: string | null;
}

export interface OutlinePayload {
  title: string;
  sections: { name: string; blocks: string[]; key?: string }[];
  /** Phase 18 范围 6：版本级功能契约；旧数据可能缺失。 */
  features?: string[];
  interactions: string[];
  seed_data: string[];
}

export interface PlanResponse {
  plan: PlanPayload;
  message: StudioMessage;
  model: string;
  iteration_id?: number | null;
}

export interface AgentQuestion {
  id: string;
  prompt: string;
  options: string[];
}

export interface QuestionAskResponse {
  questions: AgentQuestion[];
  message?: StudioMessage | null;
  model?: string;
}

export interface QuestionAnswerResponse {
  /** 已拼接补充信息的需求文本，可直接提交给既有计划接口。 */
  requirement: string;
  message: StudioMessage;
}

export interface CheckpointStep {
  id: number;
  stage: string;
  status: string;
  attempt: number;
  error_code?: string | null;
  payload?: Record<string, unknown> | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface CheckpointInfo {
  iteration_id: number;
  resume_stage: string | null;
  steps: CheckpointStep[];
}

export interface CheckpointResumeResult {
  iteration_id: number;
  resumed: boolean;
  stage?: string | null;
  status?: string | null;
  version_id?: number | null;
}

export interface OutlineResponse {
  outline: OutlinePayload;
  model: string;
  iteration_id?: number | null;
  generation_mode?: 'full' | 'outline_patch' | 'fallback';
  /** 兼容旧字段；新代码优先读取 generation_mode。 */
  outline_mode?: 'full' | 'outline_patch' | 'fallback';
  fallback_reason?: string | null;
}

export interface BuildResponse {
  project: ProjectSummary;
  version: VersionSummary;
  message: StudioMessage;
  outline_title: string;
  artifact_html: string;
  preview_url?: string | null;
  iteration_id?: number | null;
  artifact_generation_mode?: 'full' | 'section_patch' | 'fallback' | null;
  generation_mode?: 'full' | 'section_patch' | 'fallback' | null;
  fallback_reason?: string | null;
}

export type GenerationMode = 'initial' | 'revision' | 'feature' | 'manual_edit';

export interface ChangePayload {
  requirement: string;
  plan_summary?: string;
  outline?: OutlinePayload;
  profile?: string;
  base_version_id?: number;
  revision_note?: string;
  /** 计划阶段预建的变更单，产物阶段复用以保证一次提交只有一条 Iteration。 */
  iteration_id?: number;
  /** 手动编辑时提交完整 HTML；非空即按 manual_edit 处理。 */
  html?: string;
  note?: string;
  change_kind?: GenerationMode;
  generation_mode?: 'full' | 'section_patch' | 'fallback';
  /** /outline 的生成路径；fallback 时产物阶段可决定是否整份回退。 */
  outline_mode?: 'full' | 'outline_patch' | 'fallback';
  /** 用户已确认移除未在需求中说明的旧功能，允许发布。 */
  confirm_feature_removal?: boolean;
  /** Phase 19：验收未执行或无可执行断言时，用户确认后允许发布（仍不记为通过）。 */
  confirm_acceptance?: boolean;
  /** Phase 19 第二批：删除父版本回归断言的显式确认与目标断言 id。 */
  confirm_assertion_removal?: boolean;
  remove_assertion_ids?: string[];
}

export interface ApiErrorBody {
  code?: string;
  message?: string;
  details?: Record<string, unknown>;
}

const getErrorBody = (error: unknown): ApiErrorBody | undefined => {
  const err = error as {
    data?: ApiErrorBody;
    response?: { data?: ApiErrorBody & { detail?: string }; message?: string };
    message?: string;
  };
  return err?.data ?? err?.response?.data;
};

/** 统一错误展示：优先使用后端 ErrorResponse.message，兼容旧版 detail。 */
const getErrorDetail = (error: unknown): string => {
  const body = getErrorBody(error);
  const err = error as { message?: string };
  return body?.message || (body as { detail?: string } | undefined)?.detail || err?.message || '请求失败，请重试';
};

export const describeError = getErrorDetail;

/** 需要按错误码分支时使用（如权限、限流）。 */
export const describeErrorCode = (error: unknown): string | undefined => getErrorBody(error)?.code;

/** 需要读取结构化 details 时使用（如 409 待确认的 pending 类型）。 */
export const describeErrorDetails = (
  error: unknown
): Record<string, unknown> | undefined => getErrorBody(error)?.details;

/** 修改类需求需要用户确认时后端返回的 pending 结构。 */
export interface PendingConfirmation {
  type: 'full_rebuild' | 'feature_removal';
  reason?: string;
  removed?: string[];
}

/** 从 409 错误体里取出待确认信息；其他错误返回 undefined。 */
export const readPendingConfirmation = (error: unknown): PendingConfirmation | undefined => {
  if (describeErrorCode(error) !== 'STUDIO_CHANGE_NEEDS_CONFIRMATION') return undefined;
  const pending = describeErrorDetails(error)?.pending as PendingConfirmation | undefined;
  return pending?.type ? pending : undefined;
};

/** Phase 19：验收被阻断时的最小信息；failed 不可确认，unverified/not_applicable 可确认。 */
export interface AcceptanceFailure {
  status: AcceptanceStatus;
  failedIds: string[];
  reason?: string;
  attempts?: number;
  retried?: boolean;
  /** 请求删除但未确认的回归断言 id。 */
  deletedIds: string[];
}

export const readAcceptanceFailure = (error: unknown): AcceptanceFailure | undefined => {
  const details = describeErrorDetails(error);
  const acceptance = details?.acceptance as
    | {
        status?: string;
        reason?: string;
        attempts?: number;
        retried?: boolean;
        failed?: { id?: string }[];
        deleted?: { id?: string }[];
      }
    | undefined;
  const status = acceptance?.status;
  if (status !== 'failed' && status !== 'unverified' && status !== 'not_applicable') return undefined;
  const failedIds = (acceptance?.failed ?? [])
    .map(item => (typeof item?.id === 'string' ? item.id : ''))
    .filter(Boolean);
  const deletedIds = (acceptance?.deleted ?? [])
    .map(item => (typeof item?.id === 'string' ? item.id : ''))
    .filter(Boolean);
  return {
    status,
    failedIds,
    reason: acceptance?.reason,
    attempts: acceptance?.attempts,
    retried: acceptance?.retried,
    deletedIds,
  };
};

export const studioApi = {
  async models(): Promise<ModelsResponse> {
    const res = await client.apiCall.invoke({
      url: '/api/v1/studio/models',
      method: 'GET',
      data: {},
    });
    return res.data as ModelsResponse;
  },

  async listProjects(): Promise<ProjectSummary[]> {
    const res = await client.apiCall.invoke({
      url: '/api/v1/studio/projects',
      method: 'GET',
      data: {},
    });
    return res.data as ProjectSummary[];
  },

  async createProject(name: string, description = ''): Promise<ProjectSummary> {
    const res = await client.apiCall.invoke({
      url: '/api/v1/studio/projects',
      method: 'POST',
      data: { name, description },
    });
    return res.data as ProjectSummary;
  },

  async deleteProject(projectId: number): Promise<void> {
    await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}`,
      method: 'DELETE',
      data: {},
    });
  },

  async getProject(projectId: number): Promise<ProjectDetail> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}`,
      method: 'GET',
      data: {},
    });
    return res.data as ProjectDetail;
  },

  async appendMessage(
    projectId: number,
    payload: { role: string; kind?: string; content: string }
  ): Promise<StudioMessage> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/messages`,
      method: 'POST',
      data: payload,
    });
    return res.data as StudioMessage;
  },

  async plan(
    projectId: number,
    requirement: string,
    profile?: string,
    buildId?: string,
    change?: { base_version_id?: number; change_kind?: GenerationMode }
  ): Promise<PlanResponse> {
    const res = await client.apiCall.invoke({
      url: `${withBuildId(`/api/v1/studio/projects/${projectId}/plan`, buildId)}${buildId ? '&final=true' : ''}`,
      method: 'POST',
      data: { requirement, profile, ...change },
      options: { timeout: 600_000 },
    });
    return res.data as PlanResponse;
  },

  /** Phase 5 问题卡：开关打开时由计划角色追问；关闭时后端直接返回空列表。 */
  async askQuestions(projectId: number, requirement: string, profile?: string): Promise<QuestionAskResponse> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/questions`,
      method: 'POST',
      data: { requirement, profile },
    });
    return res.data as QuestionAskResponse;
  },

  async answerQuestion(
    projectId: number,
    messageId: number,
    answers: { id: string; answer: string }[]
  ): Promise<QuestionAnswerResponse> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/questions/${messageId}/answer`,
      method: 'POST',
      data: { answers },
    });
    return res.data as QuestionAnswerResponse;
  },

  /** Phase 5 checkpoint：开关关闭或越权时后端返回 404，前端据此隐藏入口。 */
  async getCheckpoint(projectId: number, iterationId: number): Promise<CheckpointInfo> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/checkpoints/${iterationId}`,
      method: 'GET',
      data: {},
    });
    return res.data as CheckpointInfo;
  },

  /** 单次恢复只推进一个阶段；调用方循环直到 `resumed=false`。 */
  async resumeCheckpoint(projectId: number, iterationId: number): Promise<CheckpointResumeResult> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/checkpoints/${iterationId}/resume`,
      method: 'POST',
      data: {},
      options: { timeout: 600_000 },
    });
    return res.data as CheckpointResumeResult;
  },

  async outline(
    projectId: number,
    requirement: string,
    planSummary: string,
    profile?: string,
    buildId?: string,
    iterationId?: number,
    baseVersionId?: number,
    generationMode?: GenerationMode,
    allowFullRebuild?: boolean
  ): Promise<OutlineResponse> {
    const res = await client.apiCall.invoke({
      url: withBuildId(`/api/v1/studio/projects/${projectId}/outline`, buildId),
      method: 'POST',
      data: {
        requirement,
        plan_summary: planSummary,
        profile,
        iteration_id: iterationId,
        base_version_id: baseVersionId,
        change_kind: generationMode,
        allow_full_rebuild: allowFullRebuild ?? false,
      },
      options: { timeout: 600_000 },
    });
    return res.data as OutlineResponse;
  },

  async artifact(
    projectId: number,
    payload: {
      requirement: string;
      plan_summary: string;
      outline: OutlinePayload;
      profile?: string;
      base_version_id?: number;
      revision_note?: string;
      change_kind?: GenerationMode;
      generation_mode?: 'full' | 'section_patch' | 'fallback';
      outline_mode?: 'full' | 'outline_patch' | 'fallback';
    },
    buildId?: string
  ): Promise<BuildResponse> {
    const res = await client.apiCall.invoke({
      url: withBuildId(`/api/v1/studio/projects/${projectId}/artifact`, buildId),
      method: 'POST',
      data: payload,
      options: { timeout: 600_000 },
    });
    return res.data as BuildResponse;
  },

  /** Phase 18：主输入框、修改意见与手动编辑共用的统一变更入口。 */
  async change(
    projectId: number,
    payload: ChangePayload,
    buildId?: string
  ): Promise<BuildResponse> {
    const res = await client.apiCall.invoke({
      url: withBuildId(`/api/v1/studio/projects/${projectId}/changes`, buildId),
      method: 'POST',
      data: payload,
      options: { timeout: 600_000 },
    });
    return res.data as BuildResponse;
  },

  async editArtifact(
    projectId: number,
    payload: { html: string; note?: string },
    buildId?: string
  ): Promise<BuildResponse> {
    const res = await client.apiCall.invoke({
      url: withBuildId(`/api/v1/studio/projects/${projectId}/artifact/edit`, buildId),
      method: 'POST',
      data: payload,
      options: { timeout: 600_000 },
    });
    return res.data as BuildResponse;
  },

  /** 为一次完整的 plan→outline→artifact 构建开启终端会话。 */
  async startBuild(projectId: number): Promise<BuildStartResponse> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/builds`,
      method: 'POST',
      data: {},
    });
    return res.data as BuildStartResponse;
  },

  /** 刷新页面后回看最近一次构建记录（无记录时 events 为空）。 */
  async latestBuild(projectId: number): Promise<BuildEventsResponse> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/builds/latest`,
      method: 'GET',
      data: {},
    });
    return res.data as BuildEventsResponse;
  },

  async getVersion(versionId: number, projectId?: number): Promise<VersionDetail> {
    const suffix = projectId != null ? `?project_id=${encodeURIComponent(String(projectId))}` : '';
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/versions/${versionId}${suffix}`,
      method: 'GET',
      data: {},
    });
    return res.data as VersionDetail;
  },

  /** 版本卡列表：只含已显式“存为版本”的 tag；草稿走 listDrafts。 */
  async listVersions(projectId: number, limit = 100): Promise<VersionList> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/versions?limit=${limit}`,
      method: 'GET',
      data: {},
    });
    return res.data as VersionList;
  },

  /** 草稿层列表：草稿分支上的提交（新→旧）；与版本列表分开取、不共用编号。 */
  async listDrafts(projectId: number, limit = 50): Promise<DraftList> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/drafts?limit=${limit}`,
      method: 'GET',
      data: {},
    });
    return res.data as DraftList;
  },

  /** 显式“存为版本”：把某个草稿提交打成不可变 tag；重复调用幂等复用。 */
  async saveVersion(versionId: number, projectId?: number): Promise<VersionSummary> {
    const suffix = projectId != null ? `?project_id=${encodeURIComponent(String(projectId))}` : '';
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/versions/${versionId}/save${suffix}`,
      method: 'POST',
      data: {},
    });
    return res.data as VersionSummary;
  },

  async restore(projectId: number, versionId: number): Promise<ProjectSummary> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/restore`,
      method: 'POST',
      data: { version_id: versionId },
    });
    return res.data as ProjectSummary;
  },

  /** Phase 19：读取版本的验收报告（含重试轮次与删除断言审计）。 */
  async getAcceptanceReports(
    projectId: number,
    versionId: number,
    limit = 20
  ): Promise<AcceptanceReportList> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/versions/${versionId}/acceptance?limit=${limit}`,
      method: 'GET',
      data: {},
    });
    return res.data as AcceptanceReportList;
  },

  /** Phase 19：验收失败终态决策；risk_publish 必须显式 confirm。 */
  async acceptanceDecision(
    projectId: number,
    versionId: number,
    payload: {
      action: AcceptanceDecisionAction;
      reason?: string;
      confirm?: boolean;
      report_id?: number;
    }
  ): Promise<AcceptanceDecision> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/versions/${versionId}/acceptance/decision`,
      method: 'POST',
      data: payload,
    });
    return res.data as AcceptanceDecision;
  },
};
