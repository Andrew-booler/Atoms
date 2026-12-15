import { client } from './api';

/** 写工具确认状态：executing 表示执行已开始但结果未知，只能人工核对。 */
export type ConfirmationStatus =
  | 'pending'
  | 'executing'
  | 'succeeded'
  | 'rejected'
  | 'failed'
  | 'expired';

/** 单条确认摘要：参数已脱敏，不含参数原文与执行结果。 */
export interface ToolConfirmationItem {
  id: number;
  /** 归属上下文：approve 后据此继续生成。 */
  project_id?: number | null;
  iteration_id?: number | null;
  alias: string;
  server: string;
  tool: string;
  status: ConfirmationStatus;
  risk: string;
  arguments: Record<string, unknown>;
  error_code?: string | null;
  created_at?: string | null;
  expires_at?: string | null;
  decided_at?: string | null;
}

export interface ToolConfirmationList {
  /** 写工具开关：关闭时后端直接返回空列表。 */
  enabled: boolean;
  items: ToolConfirmationItem[];
}

export interface ToolConfirmationAction {
  item: ToolConfirmationItem;
  message?: string | null;
  /** approve 后是否可继续生成；checkpoint 关闭或缺失上下文时为 false。 */
  resume_available?: boolean;
  /** 可继续的阶段：plan / outline / artifact。 */
  stage?: string | null;
}

export interface ToolConfirmationQuery {
  projectId?: number | null;
  iterationId?: number | null;
  status?: ConfirmationStatus | null;
}

/** 执行状态未知时的固定提示：绝不引导用户重试，避免重复写外部系统。 */
export const UNKNOWN_EXECUTION_MESSAGE = '执行状态未知，请人工核对，不会重复执行。';

interface ErrorBody {
  code?: string;
  message?: string;
  details?: Record<string, unknown>;
}

const errorBody = (error: unknown): ErrorBody | undefined => {
  const err = error as {
    data?: ErrorBody;
    response?: { data?: ErrorBody };
  };
  return err?.data ?? err?.response?.data;
};

const errorStatus = (error: unknown): number | undefined => {
  const err = error as { status?: number; response?: { status?: number } };
  return err?.status ?? err?.response?.status;
};

/**
 * 确认接口的错误文案：409 按 details.reason 区分，5xx 一律视为执行状态未知。
 * 5xx 时写操作可能已到达外部系统，因此不能提示「重试」。
 */
export function describeConfirmationError(error: unknown): string {
  const body = errorBody(error);
  const reason = body?.details?.reason;
  const status = errorStatus(error);
  if (reason === 'executing_unknown') return UNKNOWN_EXECUTION_MESSAGE;
  if (reason === 'expired') return '该确认已过期，请重新发起操作。';
  if (reason === 'params_changed') return '参数已变化，请重新发起操作。';
  if (status != null && status >= 500) return UNKNOWN_EXECUTION_MESSAGE;
  if (status === 404) return '确认记录不存在或无权访问。';
  if (typeof reason === 'string' && reason) return '该确认已处理，不能重复操作。';
  return body?.message || (error as { message?: string })?.message || '请求失败，请重试。';
}

const buildQuery = (query?: ToolConfirmationQuery): string => {
  const params = new URLSearchParams();
  if (query?.projectId != null) params.set('project_id', String(query.projectId));
  if (query?.iterationId != null) params.set('iteration_id', String(query.iterationId));
  if (query?.status) params.set('status', query.status);
  const text = params.toString();
  return text ? `?${text}` : '';
};

export const toolConfirmationsApi = {
  /** 只读取当前用户自己的确认摘要；默认由调用方传入 status 过滤。 */
  async list(query?: ToolConfirmationQuery): Promise<ToolConfirmationList> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/tool-confirmations${buildQuery(query)}`,
      method: 'GET',
      data: {},
    });
    return res.data as ToolConfirmationList;
  },

  /** 确认并执行一次；过期/已决策/执行中返回 409。 */
  async approve(id: number): Promise<ToolConfirmationAction> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/tool-confirmations/${id}/approve`,
      method: 'POST',
      data: {},
      options: { timeout: 120_000 },
    });
    return res.data as ToolConfirmationAction;
  },

  /** 拒绝该操作，只改状态不执行。 */
  async reject(id: number): Promise<ToolConfirmationAction> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/tool-confirmations/${id}/reject`,
      method: 'POST',
      data: {},
    });
    return res.data as ToolConfirmationAction;
  },
};
