import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { invoke, resumeCheckpoint } = vi.hoisted(() => ({
  invoke: vi.fn(),
  resumeCheckpoint: vi.fn(),
}));

vi.mock('../src/lib/api', () => ({
  client: { apiCall: { invoke } },
}));

vi.mock('../src/lib/studio', () => ({
  describeError: (error: unknown) =>
    error instanceof Error ? error.message : '请求失败，请重试',
  studioApi: { resumeCheckpoint },
}));

import { ToolConfirmationCard } from '../src/components/studio/ToolConfirmationCard';
import { describeConfirmationError } from '../src/lib/tool-confirmations';

const pendingItem = {
  id: 11,
  project_id: 7,
  iteration_id: 31,
  alias: 'mcp__demo__write_row',
  server: 'demo',
  tool: 'write_row',
  status: 'pending' as const,
  risk: '该工具会修改外部系统数据，执行前请核对参数与影响范围。',
  arguments: { table: 'rows', count: 1 },
  error_code: null,
  created_at: '2026-12-15T02:00:00+00:00',
  expires_at: '2026-12-15T02:30:00+00:00',
  decided_at: null,
};

const listResponse = { data: { enabled: true, items: [pendingItem] } };

const approvedWithResume = {
  data: {
    item: { ...pendingItem, status: 'succeeded' },
    message: '已确认并执行。',
    resume_available: true,
    stage: 'outline',
  },
};

/** 加载出待确认记录并点击确认执行，返回后卡片应已进入“已执行”状态。 */
async function approveAndWait() {
  await screen.findByText('mcp__demo__write_row');
  await userEvent.click(screen.getByRole('button', { name: '确认执行' }));
}

describe('ToolConfirmationCard', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resumeCheckpoint.mockReset();
    invoke.mockResolvedValue(listResponse);
  });

  it('显示待确认记录与数量，且不会自动批准', async () => {
    render(<ToolConfirmationCard projectId={7} iterationId={31} />);

    expect(await screen.findByText('mcp__demo__write_row')).toBeInTheDocument();
    expect(screen.getByText('待确认')).toBeInTheDocument();
    expect(screen.getByText('table=rows · count=1')).toBeInTheDocument();
    expect(screen.getByText(/该工具会修改外部系统数据/)).toBeInTheDocument();
    expect(invoke).toHaveBeenCalledTimes(1);
    expect(invoke).toHaveBeenCalledWith({
      url: '/api/v1/tool-confirmations?project_id=7&iteration_id=31&status=pending',
      method: 'GET',
      data: {},
    });
    expect(screen.getByRole('button', { name: '确认执行' })).toBeEnabled();
  });

  it('确认执行后调用批准接口并展示结果摘要', async () => {
    invoke
      .mockResolvedValueOnce(listResponse)
      .mockResolvedValueOnce({
        data: { item: { ...pendingItem, status: 'succeeded' }, message: '已确认并执行。' },
      });

    render(<ToolConfirmationCard projectId={7} />);
    await approveAndWait();

    await waitFor(() =>
      expect(invoke).toHaveBeenLastCalledWith(
        expect.objectContaining({
          url: '/api/v1/tool-confirmations/11/approve',
          method: 'POST',
        })
      )
    );
    expect(await screen.findByText('已确认并执行。')).toBeInTheDocument();
    expect(screen.queryByText('mcp__demo__write_row')).toBeNull();
    expect(screen.queryByRole('button', { name: '继续生成' })).toBeNull();
  });

  it('拒绝只调用拒绝接口且不执行', async () => {
    invoke
      .mockResolvedValueOnce(listResponse)
      .mockResolvedValueOnce({
        data: { item: { ...pendingItem, status: 'rejected' }, message: '已拒绝该操作，不会执行。' },
      });

    render(<ToolConfirmationCard projectId={7} />);
    await screen.findByText('mcp__demo__write_row');
    await userEvent.click(screen.getByRole('button', { name: '拒绝' }));

    await waitFor(() =>
      expect(invoke).toHaveBeenLastCalledWith(
        expect.objectContaining({
          url: '/api/v1/tool-confirmations/11/reject',
          method: 'POST',
        })
      )
    );
    expect(await screen.findByText('已拒绝该操作，不会执行。')).toBeInTheDocument();
    expect(invoke).toHaveBeenCalledTimes(2);
    expect(resumeCheckpoint).not.toHaveBeenCalled();
  });

  it('approve 返回可恢复阶段时显示继续生成，且不自动触发', async () => {
    invoke.mockResolvedValueOnce(listResponse).mockResolvedValueOnce(approvedWithResume);

    render(<ToolConfirmationCard projectId={7} />);
    expect(screen.queryByRole('button', { name: '继续生成' })).toBeNull();

    await approveAndWait();

    const button = await screen.findByRole('button', { name: '继续生成' });
    expect(screen.getByTestId('tool-confirmation-resume').textContent).toContain('页面结构');
    expect(button).toBeEnabled();
    expect(resumeCheckpoint).not.toHaveBeenCalled();
  });

  it('点击继续生成后按阶段循环恢复，完成后隐藏按钮并刷新项目', async () => {
    resumeCheckpoint
      .mockResolvedValueOnce({ iteration_id: 31, resumed: true, stage: 'outline', status: 'completed' })
      .mockResolvedValueOnce({ iteration_id: 31, resumed: true, stage: 'artifact', status: 'completed' })
      .mockResolvedValueOnce({
        iteration_id: 31,
        resumed: false,
        stage: 'artifact',
        status: 'completed',
        version_id: 12,
      });
    invoke.mockResolvedValueOnce(listResponse).mockResolvedValueOnce(approvedWithResume);
    const onResumed = vi.fn();

    render(<ToolConfirmationCard projectId={7} onResumed={onResumed} />);
    await approveAndWait();
    await userEvent.click(await screen.findByRole('button', { name: '继续生成' }));

    await waitFor(() => expect(onResumed).toHaveBeenCalledTimes(1));
    expect(resumeCheckpoint).toHaveBeenCalledTimes(3);
    expect(resumeCheckpoint).toHaveBeenNthCalledWith(1, 7, 31);
    await waitFor(() => expect(screen.queryByTestId('tool-confirmation-resume')).toBeNull());
    expect(await screen.findByText('已继续生成，项目内容已刷新。')).toBeInTheDocument();
  });

  it('继续生成失败时展示原因并允许重试', async () => {
    resumeCheckpoint.mockRejectedValue(new Error('生成失败，请稍后重试'));
    invoke.mockResolvedValueOnce(listResponse).mockResolvedValueOnce(approvedWithResume);

    render(<ToolConfirmationCard projectId={7} />);
    await approveAndWait();
    await userEvent.click(await screen.findByRole('button', { name: '继续生成' }));

    expect(await screen.findByText('生成失败，请稍后重试')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '继续生成' })).toBeEnabled();
  });

  it('没有待确认记录时整块隐藏', async () => {
    invoke.mockResolvedValue({ data: { enabled: true, items: [] } });

    render(<ToolConfirmationCard projectId={7} />);

    await waitFor(() => expect(invoke).toHaveBeenCalled());
    expect(screen.queryByTestId('tool-confirmation-card')).toBeNull();
  });

  it('写工具开关关闭时隐藏', async () => {
    invoke.mockResolvedValue({ data: { enabled: false, items: [] } });

    render(<ToolConfirmationCard projectId={7} />);

    await waitFor(() => expect(invoke).toHaveBeenCalled());
    expect(screen.queryByTestId('tool-confirmation-card')).toBeNull();
  });

  it('执行状态未知时提示人工核对并保留该条记录', async () => {
    invoke.mockResolvedValueOnce(listResponse).mockRejectedValueOnce({
      status: 409,
      data: {
        code: 'TOOL_CONFIRMATION_REQUIRED',
        message: '该操作已有执行记录，执行状态未知，需要人工核对后再处理，不会重复执行。',
        details: { reason: 'executing_unknown' },
      },
    });

    render(<ToolConfirmationCard projectId={7} />);
    await approveAndWait();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      '执行状态未知，请人工核对，不会重复执行。'
    );
    expect(screen.getByText('mcp__demo__write_row')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '确认执行' })).toBeEnabled();
  });

  it('错误文案按 reason 与状态码映射', () => {
    expect(
      describeConfirmationError({ status: 409, data: { details: { reason: 'expired' } } })
    ).toBe('该确认已过期，请重新发起操作。');
    expect(describeConfirmationError({ response: { status: 502 } })).toBe(
      '执行状态未知，请人工核对，不会重复执行。'
    );
    expect(describeConfirmationError({ data: { message: '确认记录不存在。' } })).toBe(
      '确认记录不存在。'
    );
  });
});
