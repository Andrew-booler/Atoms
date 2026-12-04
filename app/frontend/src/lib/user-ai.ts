import { client } from './api';

/** 单条用户自选 AI 配置：密钥始终以掩码返回。 */
export interface AiConfigItem {
  id: number;
  name: string;
  base_url: string;
  model: string;
  api_key_masked: string;
  updated_at?: string | null;
}

/** 用户自选 AI 接入状态：一个用户最多 4 条配置。 */
export interface AiConfigStatus {
  configured: boolean;
  configs: AiConfigItem[];
  max_configs: number;
  message?: string | null;
}

export interface AiConfigInput {
  /** 选项名；留空时服务端按已有数量生成「模型N」。 */
  name?: string;
  base_url: string;
  api_key: string;
  model: string;
}

export interface AiTestDraft {
  config_id?: number;
  base_url?: string;
  api_key?: string;
  model?: string;
}

export interface AiTestResult {
  ok: boolean;
  message: string;
  status_code?: number | null;
  latency_ms?: number | null;
}

export const userAiApi = {
  async list(): Promise<AiConfigStatus> {
    const res = await client.apiCall.invoke({
      url: '/api/v1/user/ai-config',
      method: 'GET',
      data: {},
    });
    return res.data as AiConfigStatus;
  },

  async create(input: AiConfigInput): Promise<AiConfigStatus> {
    const res = await client.apiCall.invoke({
      url: '/api/v1/user/ai-config',
      method: 'POST',
      data: { ...input, name: input.name ?? '' },
    });
    return res.data as AiConfigStatus;
  },

  async remove(configId: number): Promise<AiConfigStatus> {
    const res = await client.apiCall.invoke({
      url: `/api/v1/user/ai-config/${configId}`,
      method: 'DELETE',
      data: {},
    });
    return res.data as AiConfigStatus;
  },

  async test(draft?: AiTestDraft): Promise<AiTestResult> {
    const res = await client.apiCall.invoke({
      url: '/api/v1/user/ai-config/test',
      method: 'POST',
      data: draft ?? {},
    });
    return res.data as AiTestResult;
  },
};
