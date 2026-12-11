import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AiConfigPanel } from '../src/components/settings/AiConfigPanel';
import { userAiApi } from '../src/lib/user-ai';

vi.mock('../src/lib/user-ai', () => ({
  userAiApi: {
    list: vi.fn(),
    create: vi.fn(),
    remove: vi.fn(),
    test: vi.fn(),
  },
}));

vi.mock('../src/lib/studio', () => ({
  describeError: (error: unknown) =>
    (error as { message?: string })?.message || '请求失败，请重试',
}));

const api = vi.mocked(userAiApi);

const emptyStatus = { configured: false, configs: [], max_configs: 4 };
const configuredStatus = {
  configured: true,
  configs: [
    {
      id: 1,
      name: '模型1',
      base_url: 'https://api.example/v1',
      model: 'demo-model',
      api_key_masked: 'sk-****abcd',
    },
  ],
  max_configs: 4,
};

async function fillDraft() {
  await userEvent.type(screen.getByLabelText('Base URL'), 'https://api.example/v1');
  await userEvent.type(screen.getByLabelText('API Key'), 'sk-1234567890abcd');
  await userEvent.type(screen.getByLabelText('模型名称'), 'demo-model');
}

describe('AiConfigPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.list.mockResolvedValue(emptyStatus);
  });

  it('添加后显示已启用的自选接入与掩码密钥', async () => {
    api.create.mockResolvedValue({ ...configuredStatus, message: '已添加自选模型。' });

    render(<AiConfigPanel />);
    await screen.findByText(/尚未添加 API Key/);
    await fillDraft();
    await userEvent.click(screen.getByRole('button', { name: '添加' }));

    await waitFor(() => expect(screen.getByText('sk-****abcd')).toBeInTheDocument());
    expect(screen.getByText('已添加自选模型。')).toBeInTheDocument();
    expect(api.create).toHaveBeenCalledWith({
      name: '',
      base_url: 'https://api.example/v1',
      api_key: 'sk-1234567890abcd',
      model: 'demo-model',
    });
  });

  it('连通性失败时展示可定位的中文提示', async () => {
    api.test.mockResolvedValue({
      ok: false,
      message: 'API Key 无效或已过期（401），请重新填写。',
      status_code: 401,
    });

    render(<AiConfigPanel />);
    await screen.findByText(/尚未添加 API Key/);
    await fillDraft();
    await userEvent.click(screen.getByRole('button', { name: '测试连通性' }));

    expect(
      await screen.findByText('API Key 无效或已过期（401），请重新填写。')
    ).toBeInTheDocument();
    expect(api.test).toHaveBeenCalledWith({
      base_url: 'https://api.example/v1',
      api_key: 'sk-1234567890abcd',
      model: 'demo-model',
    });
  });

  it('删除配置后回到空态', async () => {
    api.list.mockResolvedValue(configuredStatus);
    api.remove.mockResolvedValue({ ...emptyStatus, message: '已删除该模型配置。' });

    render(<AiConfigPanel />);
    await screen.findByText('sk-****abcd');
    await userEvent.click(screen.getByRole('button', { name: '删除' }));

    await waitFor(() => expect(screen.getByText(/尚未添加 API Key/)).toBeInTheDocument());
    expect(screen.getByText('已删除该模型配置。')).toBeInTheDocument();
    expect(api.remove).toHaveBeenCalledWith(1);
  });

  it('添加失败时提示后端 message', async () => {
    api.create.mockRejectedValue(new Error('Base URL 必须以 http:// 或 https:// 开头'));

    render(<AiConfigPanel />);
    await screen.findByText(/尚未添加 API Key/);
    await fillDraft();
    await userEvent.click(screen.getByRole('button', { name: '添加' }));

    expect(
      await screen.findByText('Base URL 必须以 http:// 或 https:// 开头')
    ).toBeInTheDocument();
  });
});
