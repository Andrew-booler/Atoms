import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  getCheckpoint: vi.fn(),
  resumeCheckpoint: vi.fn(),
}));

vi.mock('../src/lib/studio', () => ({
  describeError: (error: unknown) =>
    error instanceof Error ? error.message : '请求失败，请重试',
  studioApi: {
    getCheckpoint: mocks.getCheckpoint,
    resumeCheckpoint: mocks.resumeCheckpoint,
  },
}));

import { CheckpointResume } from '../src/components/studio/CheckpointResume';

describe('checkpoint 恢复入口', () => {
  beforeEach(() => {
    mocks.getCheckpoint.mockReset();
    mocks.resumeCheckpoint.mockReset();
  });

  it('有可恢复步骤时显示入口，并按阶段循环恢复直到完成', async () => {
    mocks.getCheckpoint
      .mockResolvedValueOnce({ iteration_id: 3, resume_stage: 'plan', steps: [] })
      .mockResolvedValue({ iteration_id: 3, resume_stage: null, steps: [] });
    mocks.resumeCheckpoint
      .mockResolvedValueOnce({ iteration_id: 3, resumed: true, stage: 'plan', status: 'completed' })
      .mockResolvedValueOnce({ iteration_id: 3, resumed: true, stage: 'outline', status: 'completed' })
      .mockResolvedValueOnce({ iteration_id: 3, resumed: true, stage: 'artifact', status: 'completed' })
      .mockResolvedValueOnce({ iteration_id: 3, resumed: false, stage: 'artifact', status: 'completed', version_id: 9 });
    const onCompleted = vi.fn();

    render(<CheckpointResume projectId={1} iterationId={3} onCompleted={onCompleted} />);

    const button = await screen.findByRole('button', { name: '继续生成' });
    expect(screen.getByTestId('checkpoint-resume').textContent).toContain('计划');

    await userEvent.click(button);

    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(9));
    expect(mocks.resumeCheckpoint).toHaveBeenCalledTimes(4);
    await waitFor(() => expect(screen.queryByTestId('checkpoint-resume')).toBeNull());
  });

  it('接口 404（开关关闭或越权）时隐藏入口', async () => {
    mocks.getCheckpoint.mockRejectedValueOnce({ response: { status: 404 } });

    render(<CheckpointResume projectId={1} iterationId={3} />);

    await waitFor(() => expect(mocks.getCheckpoint).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('checkpoint-resume')).toBeNull();
  });

  it('恢复失败时展示错误并允许重试', async () => {
    mocks.getCheckpoint.mockResolvedValue({ iteration_id: 3, resume_stage: 'plan', steps: [] });
    mocks.resumeCheckpoint.mockRejectedValueOnce(new Error('生成失败，请稍后重试'));

    render(<CheckpointResume projectId={1} iterationId={3} />);

    await userEvent.click(await screen.findByRole('button', { name: '继续生成' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('生成失败，请稍后重试');
    expect(screen.getByRole('button', { name: '继续生成' })).toBeEnabled();
  });
});
