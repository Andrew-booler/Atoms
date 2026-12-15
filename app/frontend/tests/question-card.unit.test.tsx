import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { QuestionCard } from '../src/components/studio/QuestionCard';

const questions = [
  { id: 'audience', prompt: '这个原型主要给谁使用？', options: ['个人', '团队'] },
  { id: 'scope', prompt: '首版必须包含哪些核心功能？', options: [] },
];

describe('问题卡', () => {
  it('未回答全部问题前不可提交，提交后回传问答映射', async () => {
    const onSubmit = vi.fn();
    render(<QuestionCard questions={questions} onSubmit={onSubmit} />);

    const submit = screen.getByRole('button', { name: '提交补充信息' });
    expect(submit).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: '个人' }));
    await userEvent.type(screen.getByLabelText('首版必须包含哪些核心功能？'), '记录饮水');

    expect(submit).toBeEnabled();
    await userEvent.click(submit);
    expect(onSubmit).toHaveBeenCalledWith({ audience: '个人', scope: '记录饮水' });
  });

  it('禁用时选项、输入框与提交按钮都不可用', () => {
    render(<QuestionCard questions={questions} disabled onSubmit={vi.fn()} />);

    expect(screen.getByRole('button', { name: '个人' })).toBeDisabled();
    expect(screen.getByLabelText('首版必须包含哪些核心功能？')).toBeDisabled();
    expect(screen.getByRole('button', { name: '提交补充信息' })).toBeDisabled();
  });
});
