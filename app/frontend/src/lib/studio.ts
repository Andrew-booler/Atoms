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

/** N2 手动编辑安全扫描结论；默认 warn 只提示并记录，block 才由服务端阻断。 */
export interface ManualEditSecurityCounts {
  high?: number;
  medium?: number;
  low?: number;
  [severity: string]: number | undefined;
}

export interface ManualEditSecurityWarning {
  rule?: string;
  severity?: string;
  category?: string;
  message?: string;
  evidence?: string;
  hard_block?: boolean;
  [key: string]: unknown;
}

export interface ManualEditSecurity {
  mode: 'warn' | 'block' | string;
  blocked?: boolean;
  hard_block_hits?: string[];
  warnings?: ManualEditSecurityWarning[];
  counts?: ManualEditSecurityCounts;
}

/** 契约编辑只允许这四类字段；其余字段不出现在界面上，也不能通过 patch 修改。 */
export type ContractSection = 'selectors' | 'initial_state' | 'display_samples' | 'components';

export interface ContractSelectorItem {
  id: string;
  component_id: string;
  selector: string;
  stability?: 'stable' | 'best_effort';
  required?: boolean;
  source: string;
  [key: string]: unknown;
}

export interface ContractInitialStateItem {
  key: string;
  value: unknown;
  value_type: string;
  apply_on: string;
  source: string;
  evidence: string;
  required?: boolean;
  component_id?: string | null;
  selector_id?: string | null;
  assertion?: string | null;
  assertion_id?: string | null;
  description?: string;
  [key: string]: unknown;
}

export interface ContractDisplaySampleItem {
  key: string;
  label: string;
  value: unknown;
  runtime: false;
  render: string;
  shown_in: string;
  source: string;
  note?: string;
  [key: string]: unknown;
}

export interface ContractComponentItem {
  id: string;
  name: string;
  role: string;
  runtime?: boolean;
  source: string;
  description?: string;
  [key: string]: unknown;
}

/** 版本详情里的契约快照；旧版本没有契约时为 null，contract_status=missing。 */
export interface ContractSnapshot {
  contract_id?: string;
  contract_version?: number;
  app?: { type?: string; label?: string; [key: string]: unknown };
  selectors?: ContractSelectorItem[];
  initial_state?: ContractInitialStateItem[];
  display_samples?: ContractDisplaySampleItem[];
  components?: ContractComponentItem[];
  [key: string]: unknown;
}

export interface ContractPatchOperation {
  op: 'upsert' | 'remove';
  section: ContractSection;
  key: string;
  value?: Record<string, unknown>;
}

export interface ContractPatch {
  operations: ContractPatchOperation[];
}

/** 契约变更审计：谁、何时、来源、改了什么（含前后值）。 */
export interface ContractRevisionChange {
  op?: string;
  section?: string;
  key?: string;
  before?: unknown;
  after?: unknown;
  [key: string]: unknown;
}

export interface ContractRevision {
  id: number;
  project_id: number;
  version_id?: number | null;
  iteration_id?: number | null;
  source: string;
  actor: string;
  changes: ContractRevisionChange[];
  created_at?: string | null;
}

export interface ContractRevisionList {
  version_id: number;
  revisions: ContractRevision[];
}

/** 丢弃手动编辑：草稿分支回到进入编辑前的基准提交。 */
export interface DiscardEditRequest {
  base_version_id?: number;
  commit_sha?: string;
}

export interface DiscardEditResult {
  project_id: number;
  discarded_commit_sha?: string | null;
  restored_commit_sha?: string | null;
  current_version_tag?: string | null;
  current_version?: number | null;
}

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
  /** 契约快照；历史版本没有契约时为空，contract_status 显式标记 missing。 */
  contract?: ContractSnapshot | null;
  contract_status?: 'stored' | 'missing';
  feature_snapshot?: FeatureSnapshot | null;
  feature_snapshot_status?: 'stored' | 'missing';
  previous_version?: VersionSummary | null;
  feature_diff?: FeatureDiff | null;
  feature_diff_reason?: string | null;
  /** N2 手动编辑安全扫描审计；生成版本为空。 */
  manual_edit_security?: ManualEditSecurity | null;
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
  /** N2：手动编辑携带的契约 patch（只允许白名单四类字段）。 */
  contract_patch?: ContractPatch;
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
export interface AcceptanceFailureEvidence {
  id: string;
  primitive?: string;
  origin?: string;
  selector?: string | null;
  expected?: unknown;
  actual?: unknown;
  error?: string | null;
}

export interface AcceptanceFailure {
  status: AcceptanceStatus;
  failedIds: string[];
  reason?: string;
  attempts?: number;
  retried?: boolean;
  /** 请求删除但未确认的回归断言 id。 */
  deletedIds: string[];
  /** 失败断言的最小证据（断言 id、期望、实际、错误），最多 5 条。 */
  failed: AcceptanceFailureEvidence[];
  /** 契约声明但页面缺失的选择器；用于判断“就地补齐元素”还是“改契约”。 */
  missingSelectors: string[];
  /** 服务端判定是否允许显式确认后推进。新增断言失败为 false。 */
  confirmable: boolean;
  reportId?: number;
}

export const readAcceptanceFailure = (error: unknown): AcceptanceFailure | undefined => {
  const details = describeErrorDetails(error);
  const acceptance = details?.acceptance as
    | {
        status?: string;
        reason?: string;
        attempts?: number;
        retried?: boolean;
        report_id?: number;
        failed?: {
          id?: string;
          primitive?: string;
          origin?: string;
          selector?: string | null;
          expected?: unknown;
          actual?: unknown;
          error?: string | null;
        }[];
        deleted?: { id?: string }[];
        missing_selectors?: string[];
      }
    | undefined;
  const status = acceptance?.status;
  if (status !== 'failed' && status !== 'unverified' && status !== 'not_applicable') return undefined;
  const toId = (item: { id?: string } | undefined) => (typeof item?.id === 'string' ? item.id : '');
  const failed = (acceptance?.failed ?? [])
    .map((item) => ({
      id: toId(item),
      primitive: item?.primitive,
      origin: item?.origin,
      selector: item?.selector ?? null,
      expected: item?.expected,
      actual: item?.actual,
      error: item?.error ?? null,
    }))
    .filter((item) => item.id);
  const deletedIds = (acceptance?.deleted ?? []).map(toId).filter(Boolean);
  const missingSelectors = (acceptance?.missing_selectors ?? []).filter(
    (item): item is string => typeof item === 'string' && item.length > 0
  );
  return {
    status,
    failedIds: failed.map((item) => item.id),
    reason: acceptance?.reason,
    attempts: acceptance?.attempts,
    retried: acceptance?.retried,
    deletedIds,
    failed,
    missingSelectors,
    confirmable: details?.confirmable === true,
    reportId: typeof acceptance?.report_id === 'number' ? acceptance.report_id : undefined,
  };
};

const CONTRACT_SECTION_LABELS: Record<ContractSection, string> = {
  selectors: '选择器',
  initial_state: '初始状态',
  display_samples: '展示样例',
  components: '组件',
};

const PYDANTIC_FIELD_MESSAGES: Record<string, string> = {
  extra_forbidden: '白名单外字段，契约 patch 不允许包含',
  literal_error: '取值不在允许范围',
  missing: '必填字段缺失',
  string_too_short: '内容过短',
  string_too_long: '内容过长',
  value_error: '取值不合法',
  dict_type: '应为对象',
  list_type: '应为列表',
  int_type: '应为整数',
  bool_type: '应为布尔值',
  string_type: '应为字符串',
};

export interface ContractPatchIssue {
  path: string;
  message: string;
  type?: string;
}

export interface ContractPatchErrorInfo {
  code: string;
  reason?: string;
  issues: ContractPatchIssue[];
  /** 面向用户的错误文案；包含具体字段路径，而不是只报“保存失败”。 */
  message: string;
}

const formatPatchPath = (loc: unknown[]): string => {
  if (!loc.length) return 'contract_patch';
  let text = '';
  for (const part of loc) {
    if (typeof part === 'number') {
      text += `[${part}]`;
    } else if (text) {
      text += `.${String(part)}`;
    } else {
      text = String(part);
    }
  }
  return text;
};

/**
 * 契约 patch 错误的字段级说明：把后端的 loc 路径与 reason 翻成中文，
 * 供契约编辑弹窗定位到具体字段；非契约错误返回 null。
 */
export const describeContractPatchError = (error: unknown): ContractPatchErrorInfo | null => {
  const code = describeErrorCode(error);
  if (code !== 'STUDIO_CONTRACT_PATCH_FORBIDDEN' && code !== 'STUDIO_CONTRACT_PATCH_INVALID') {
    return null;
  }
  const details = describeErrorDetails(error) ?? {};
  const rawErrors = Array.isArray(details.errors) ? details.errors : [];
  const issues: ContractPatchIssue[] = rawErrors.map((raw) => {
    const item = (raw ?? {}) as { loc?: unknown[]; msg?: string; type?: string };
    const type = item.type;
    return {
      path: formatPatchPath(Array.isArray(item.loc) ? item.loc : []),
      message: (type && PYDANTIC_FIELD_MESSAGES[type]) || item.msg || '取值不合法',
      type,
    };
  });
  const reason = typeof details.reason === 'string' ? details.reason : undefined;
  let extra = '';
  if (reason === 'forbidden_patch') {
    extra = '只允许修改选择器、初始状态、展示样例与组件四类字段';
  } else if (reason === 'unknown_key') {
    extra = `要删除的条目不存在：${String(details.section ?? '')} / ${String(details.key ?? '')}`;
  } else if (reason === 'key_mismatch') {
    extra = `条目身份不一致：${String(details.section ?? '')} 的 ${String(details.key ?? '')} 与值内的 ${String(details.value_key ?? '')} 不同`;
  } else if (reason === 'no_base_contract') {
    extra = '基准版本没有可继承的契约，无法应用契约变更';
  } else if (reason === 'incomplete_contract') {
    const missing = Array.isArray(details.missing) ? details.missing.map(String) : [];
    extra = `契约缺少必需内容：${missing.join('、') || '未记录'}`;
  } else if (reason === 'invalid_patch') {
    extra = 'patch 结构不合法（需包含 1–20 条 operations，op 只能是 upsert/remove）';
  } else if (reason === 'invalid_contract') {
    extra = '修改后的契约未通过结构校验';
  }
  const parts = issues.map((item) => (item.path ? `${item.path}：${item.message}` : item.message));
  if (extra) parts.push(extra);
  const head =
    code === 'STUDIO_CONTRACT_PATCH_FORBIDDEN'
      ? '契约变更包含不允许的字段'
      : '契约变更不合法';
  return {
    code,
    reason,
    issues,
    message: parts.length ? `${head}：${parts.join('；')}` : head,
  };
};

/** 契约变更审计里的 section 名转中文；未知值原样显示。 */
export const contractSectionLabel = (section?: string): string =>
  section && section in CONTRACT_SECTION_LABELS
    ? CONTRACT_SECTION_LABELS[section as ContractSection]
    : section || '未记录';

/** 失败现场的可修正路径：说明是就地改页面还是需要改契约。 */
export const acceptanceFixHint = (
  item: { selector?: string | null; primitive?: string },
  missingSelectors: string[] = []
): string => {
  if (!item.selector) return '需改契约：断言缺少可用选择器，请先在契约中补齐定位';
  if (missingSelectors.includes(item.selector)) {
    return `可就地补齐 ${item.selector} 对应元素；若结构已刻意调整，需改契约选择器`;
  }
  return '可就地修正页面；若期望本身需要变化，请改契约的初始值或展示样例';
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

  /** N2：手动编辑继承断言未通过后的显式确认；确认一次才推进当前指针。 */
  async confirmUnverified(
    projectId: number,
    versionId: number,
    payload: { confirm: true; reason?: string }
  ): Promise<AcceptanceDecision> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/versions/${versionId}/acceptance/confirm`,
      method: 'POST',
      data: payload,
    });
    return res.data as AcceptanceDecision;
  },

  /** N2：丢弃手动编辑；必须带进入编辑前的基准（base_version_id 或 commit_sha）。 */
  async discardEdit(projectId: number, payload: DiscardEditRequest): Promise<DiscardEditResult> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/projects/${projectId}/workspace/discard`,
      method: 'POST',
      data: payload,
    });
    return res.data as DiscardEditResult;
  },

  /** N2：读取版本的契约变更审计（来源、操作者、时间与前后值）。 */
  async getContractRevisions(
    versionId: number,
    projectId?: number
  ): Promise<ContractRevisionList> {
    const suffix = projectId != null ? `?project_id=${encodeURIComponent(String(projectId))}` : '';
    const res = await client.apiCall.invoke({
      url: `/api/v1/studio/versions/${versionId}/contract/revisions${suffix}`,
      method: 'GET',
      data: {},
    });
    return res.data as ContractRevisionList;
  },
};
