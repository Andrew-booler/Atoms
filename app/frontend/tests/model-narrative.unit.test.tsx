import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { ModelNarrative } from '../src/components/studio/ModelNarrative';
import { ConversationStream } from '../src/components/studio/ConversationStream';
import { CODE_PLACEHOLDER, narrativePreview, sanitizeNarrative } from '../src/lib/narrative';
import type { PlanPayload, StudioMessage } from '../src/lib/studio';

/** 受控 provider 的三种返回：纯自然语言 / 自然语言 + 代码块 / 整页 HTML。 */
const PURE_NATURAL_LANGUAGE =
  '先确认数据结构，再实现列表与表单；交互保持克制，只保留核心动作。';

const NATURAL_LANGUAGE_WITH_CODE = [
  '先搭出页面骨架，再补交互。',
  '```html',
  '<section><h1>饮水记录</h1><button id="add">喝一杯</button></section>',
  '<script>document.getElementById("add").onclick = () => {};</script>',
  '```',
  '最后检查移动端单列布局。',
].join('\n');

const FULL_HTML_PAGE = [
  '<!DOCTYPE html>',
  '<html lang="zh-CN">',
  '<head><meta charset="UTF-8"><style>body{font-family:system-ui}</style></head>',
  '<body><h1>饮水记录</h1><script>console.log(1)</script></body>',
  '</html>',
].join('\n');

const plan: PlanPayload = {
  summary: '演示计划一',
  stack: ['HTML'],
  steps: [{ title: '显示演示', detail: '使用预置页面' }],
  files: [{ path: 'index.html', purpose: '固定预览' }],
};

const runCopy = async (action: () => Promise<void>) => {
  await action();
};

const message = (overrides: Partial<StudioMessage> = {}): StudioMessage => ({
  id: 1,
  role: 'assistant',
  content: '消息',
  meta: {},
  created_at: 'invalid',
  ...overrides,
});

function streamProps(
  messages: StudioMessage[],
  overrides: Partial<ComponentProps<typeof ConversationStream>> = {}
): ComponentProps<typeof ConversationStream> {
  return {
    messages,
    planState: 'pending',
    onApprove: vi.fn(),
    onRevise: vi.fn(),
    onCopy: runCopy,
    busy: false,
    ...overrides,
  };
}

describe('模型说明-清洗', () => {
  it('模型说明-单元-01：纯自然语言原样保留', () => {
    const cleaned = sanitizeNarrative(PURE_NATURAL_LANGUAGE);
    expect(cleaned.text).toBe(PURE_NATURAL_LANGUAGE);
    expect(cleaned.hadCode).toBe(false);
    expect(narrativePreview(cleaned.text)).toBe(cleaned.text);
  });

  it('模型说明-单元-02：代码块被去掉，自然语言保留', () => {
    const cleaned = sanitizeNarrative(NATURAL_LANGUAGE_WITH_CODE);
    expect(cleaned.hadCode).toBe(true);
    expect(cleaned.text).toContain('先搭出页面骨架');
    expect(cleaned.text).toContain('最后检查移动端单列布局');
    expect(cleaned.text).not.toContain('<section');
    expect(cleaned.text).not.toContain('document.getElementById');
    expect(cleaned.text).not.toContain('```');
  });

  it('模型说明-单元-03：整页 HTML 只剩占位，不返回正文', () => {
    const cleaned = sanitizeNarrative(FULL_HTML_PAGE);
    expect(cleaned.text).toBe('');
    expect(cleaned.hadCode).toBe(true);
  });

  it('模型说明-单元-04：JSON 外层与敏感信息不进入对话', () => {
    const cleaned = sanitizeNarrative(
      [
        '这次分两步执行。',
        '{',
        '  "summary": "演示计划",',
        '  "steps": []',
        '}',
        '密钥写在 C:\\Users\\demo\\secret.txt，api_key=plain-secret 不要外传。',
      ].join('\n')
    );
    expect(cleaned.text).toContain('这次分两步执行。');
    expect(cleaned.text).not.toContain('"summary"');
    expect(cleaned.text).not.toContain('plain-secret');
    expect(cleaned.text).not.toContain('C:\\Users');
  });

  it('模型说明-单元-05：超长内容折叠预览带省略号', () => {
    const long = Array.from({ length: 20 }, (_, index) => `第${index + 1}行说明`).join('\n');
    const preview = narrativePreview(long);
    expect(preview.endsWith('…')).toBe(true);
    expect(preview.split('\n').length).toBeLessThanOrEqual(8);
    expect(preview).not.toContain('第20行说明');
  });
});

describe('模型说明-对话展示', () => {
  it('模型说明-单元-06：纯自然语言显示为模型思考且无折叠', () => {
    render(
      <ConversationStream
        {...streamProps([
          message({
            id: 11,
            kind: 'build',
            content: '已生成「饮水记录」的可运行版本 v1。',
            meta: { narrative: { source: 'reasoning', text: PURE_NATURAL_LANGUAGE } },
          }),
        ])}
      />
    );

    expect(screen.getByText('模型思考')).toBeInTheDocument();
    expect(screen.getByText(PURE_NATURAL_LANGUAGE)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '展开' })).toBeNull();
    // 既有构建消息正文仍在
    expect(screen.getByText('已生成「饮水记录」的可运行版本 v1。')).toBeInTheDocument();
  });

  it('模型说明-单元-07：自然语言加代码块时只显示自然语言', () => {
    render(
      <ConversationStream
        {...streamProps([
          message({
            id: 12,
            kind: 'build',
            content: '已生成「饮水记录」的可运行版本 v1。',
            meta: { narrative: { source: 'reasoning', text: NATURAL_LANGUAGE_WITH_CODE } },
          }),
        ])}
      />
    );

    const block = screen.getByTestId('model-narrative');
    expect(block).toHaveTextContent('先搭出页面骨架，再补交互。');
    expect(block).toHaveTextContent('最后检查移动端单列布局。');
    expect(block).not.toHaveTextContent('<section>');
    expect(block).not.toHaveTextContent('getElementById');
    expect(block).not.toHaveTextContent('```');
  });

  it('模型说明-单元-08：整页 HTML 只显示占位摘要', () => {
    render(
      <ConversationStream
        {...streamProps([
          message({
            id: 13,
            kind: 'build',
            content: '已生成「饮水记录」的可运行版本 v1。',
            meta: { narrative: { source: 'reasoning', text: FULL_HTML_PAGE } },
          }),
        ])}
      />
    );

    expect(screen.getByText(CODE_PLACEHOLDER)).toBeInTheDocument();
    expect(screen.queryByText(/<!DOCTYPE/)).toBeNull();
    expect(screen.queryByText(/console\.log/)).toBeNull();
  });

  it('模型说明-单元-09：长内容默认折叠且可展开收起', async () => {
    const user = userEvent.setup();
    const long = Array.from({ length: 12 }, (_, index) => `第${index + 1}行说明`).join('\n');

    render(<ModelNarrative narrative={{ source: 'reasoning', text: long }} />);

    expect(screen.queryByText(/第12行说明/)).toBeNull();
    const expand = screen.getByRole('button', { name: '展开' });
    expect(expand).toHaveAttribute('aria-expanded', 'false');

    await user.click(expand);
    expect(screen.getByText(/第12行说明/)).toBeInTheDocument();

    const collapse = screen.getByRole('button', { name: '收起' });
    expect(collapse).toHaveAttribute('aria-expanded', 'true');
    await user.click(collapse);
    expect(screen.queryByText(/第12行说明/)).toBeNull();
  });

  it('模型说明-单元-10：结构化字段回退显示为模型说明', () => {
    render(
      <ModelNarrative
        narrative={{ source: 'outline', text: '本次实现：记录饮水量；查看当日进度。' }}
      />
    );
    expect(screen.getByText('模型说明')).toBeInTheDocument();
    expect(screen.getByText('本次实现：记录饮水量；查看当日进度。')).toBeInTheDocument();
  });
});

describe('模型说明-兼容既有对话', () => {
  it('模型说明-单元-11：计划卡、构建消息、错误提示与重试均不受影响', async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();

    render(
      <ConversationStream
        {...streamProps(
          [
            message({ id: 21, role: 'user', kind: 'requirement', content: '做个饮水记录' }),
            message({
              id: 22,
              kind: 'plan',
              content: '演示计划一',
              meta: {
                plan,
                requirement: '做个饮水记录',
                approved: false,
                narrative: { source: 'reasoning', text: PURE_NATURAL_LANGUAGE },
              },
            }),
            message({
              id: 23,
              kind: 'build',
              content: '已生成「饮水记录」的可运行版本 v1。',
              meta: {
                sections: ['今日进度'],
                interactions: ['新增记录后列表立即更新'],
                narrative: { source: 'outline', text: '本次实现：记录饮水量。' },
              },
            }),
          ],
          { error: '保存失败', onRetry }
        )}
      />
    );

    // 计划卡字段与确认按钮仍在
    expect(screen.getByText('演示计划一')).toBeInTheDocument();
    expect(screen.getByText('显示演示')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '确认执行' })).toBeEnabled();
    // 构建消息的区块与交互仍在
    expect(screen.getByText('今日进度')).toBeInTheDocument();
    expect(screen.getByText('新增记录后列表立即更新')).toBeInTheDocument();
    // 两处说明各自渲染一次，不重复堆叠关键句
    expect(screen.getAllByText(PURE_NATURAL_LANGUAGE)).toHaveLength(1);
    expect(screen.getByText('本次实现：记录饮水量。')).toBeInTheDocument();
    // 错误提示与重试保持可用
    expect(screen.getByRole('alert')).toHaveTextContent('保存失败');
    await user.click(screen.getByRole('button', { name: '重试' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('模型说明-单元-12：无 narrative 的历史消息渲染不变', () => {
    render(<ConversationStream {...streamProps([message({ id: 31, content: '历史消息' })])} />);
    expect(screen.getByText('历史消息')).toBeInTheDocument();
    expect(screen.queryByTestId('model-narrative')).toBeNull();
  });
});
