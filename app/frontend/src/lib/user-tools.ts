import { client } from './api';

/** 可开关工具：本阶段只包含只读内置工具。 */
export interface UserToolItem {
  key: string;
  name: string;
  description: string;
  operation: string;
  project_scoped: boolean;
  enabled: boolean;
}

/** 用户级工具开关状态；框架关闭时 enabled 为 false 且 tools 为空。 */
export interface UserToolSettings {
  framework_enabled: boolean;
  tools: UserToolItem[];
  message?: string | null;
}

export interface UserToolToggle {
  key: string;
  enabled: boolean;
}

export const userToolsApi = {
  async list(): Promise<UserToolSettings> {
    const res = await client.apiCall.invoke({
      url: '/api/v1/user/tools',
      method: 'GET',
      data: {},
    });
    return res.data as UserToolSettings;
  },

  async update(tools: UserToolToggle[]): Promise<UserToolSettings> {
    const res = await client.apiCall.invoke({
      url: '/api/v1/user/tools',
      method: 'PUT',
      data: { tools },
    });
    return res.data as UserToolSettings;
  },
};
