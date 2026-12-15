import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ToolTogglePanel } from '../src/components/settings/ToolTogglePanel';
import { userToolsApi } from '../src/lib/user-tools';

vi.mock('../src/lib/user-tools', () => ({
  userToolsApi: {
    list: vi.fn(),
    update: vi.fn(),
  },
}));

vi.mock('../src/lib/studio', () => ({
  describeError: (error: unknown) =>
    (error as { message?: string })?.message || '请求失败，请重试',
}));

const api = vi.mocked(userToolsApi);

const enabledStatus = {
  framework_enabled: true,
  tools: [
    {
      key: 'project_overview',
      name: 'project_overview',
      description: '项目概览摘要',
      operation: 'read',
      project_scoped: true,
      enabled: true,
    },
    {
      key: 'security_scan',
      name: 'security_scan',
      description: '安全扫描',
      operation: 'read',
      project_scoped: true,
      enabled: false,
    },
  ],
};

describe('ToolTogglePanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.list.mockResolvedValue(enabledStatus);
  });

  it('显示只读工具与当前启用状态', async () => {
    render(<ToolTogglePanel />);

    expect(await screen.findByText('project_overview')).toBeInTheDocument();
    expect(screen.getByText('安全扫描')).toBeInTheDocument();
    expect(screen.getAllByText('只读')).toHaveLength(2);
    expect(screen.getByRole('checkbox', { name: /project_overview/ })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: /security_scan/ })).not.toBeChecked();
  });

  it('保存后回写启用状态并展示提示', async () => {
    api.update.mockResolvedValue({
      framework_enabled: true,
      tools: enabledStatus.tools.map((tool) => ({ ...tool, enabled: false })),
      message: '工具开关已保存。',
    });

    render(<ToolTogglePanel />);
    await screen.findByText('project_overview');
    await userEvent.click(screen.getByRole('checkbox', { name: /project_overview/ }));
    await userEvent.click(screen.getByRole('button', { name: '保存工具开关' }));

    await waitFor(() =>
      expect(api.update).toHaveBeenCalledWith([
        { key: 'project_overview', enabled: false },
        { key: 'security_scan', enabled: false },
      ])
    );
    expect(await screen.findByText('工具开关已保存。')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /project_overview/ })).not.toBeChecked();
  });

  it('框架关闭时整块隐藏', async () => {
    api.list.mockResolvedValue({ framework_enabled: false, tools: [] });

    render(<ToolTogglePanel />);

    await waitFor(() => expect(api.list).toHaveBeenCalled());
    expect(screen.queryByRole('region', { name: '工具' })).toBeNull();
  });

  it('保存失败时提示后端 message', async () => {
    api.update.mockRejectedValue(new Error('工具不存在或尚未启用。'));

    render(<ToolTogglePanel />);
    await screen.findByText('project_overview');
    await userEvent.click(screen.getByRole('button', { name: '保存工具开关' }));

    expect(await screen.findByText('工具不存在或尚未启用。')).toBeInTheDocument();
  });
});
