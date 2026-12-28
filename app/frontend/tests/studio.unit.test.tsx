import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import type { ComponentProps } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ArtifactEditor } from '../src/components/studio/ArtifactEditor';
import { AcceptanceFailurePanel } from '../src/components/studio/AcceptanceFailurePanel';
import { ArtifactPreview } from '../src/components/studio/ArtifactPreview';
import { ContractEditorDialog } from '../src/components/studio/ContractEditorDialog';
import { ConversationStream } from '../src/components/studio/ConversationStream';
import { PlanCard } from '../src/components/studio/PlanCard';
import { PlaceholderPanel } from '../src/components/studio/PlaceholderPanel';
import { ProjectRail } from '../src/components/studio/ProjectRail';
import { RequirementComposer } from '../src/components/studio/RequirementComposer';
import { VersionHistoryDialog } from '../src/components/studio/VersionHistoryDialog';
import { injectPreviewStorageShim } from '../src/lib/previewSandbox';
import { StudioOperation } from '../src/lib/studio-operation';
import {
  describeContractPatchError,
  ModelOption,
  PlanPayload,
  ProjectSummary,
  readAcceptanceFailure,
  studioApi,
  StudioMessage,
  VersionDetail,
  VersionSummary,
  type AcceptanceFailure,
  type AcceptanceReport,
  type AcceptanceRepair,
  type ContractRevision,
} from '../src/lib/studio';

// jsdom 没有 CodeMirror 需要的布局能力；单元测试只验证受控属性与回调，不渲染真实编辑器
vi.mock('@uiw/react-codemirror', () => ({
  EditorView: { lineWrapping: {} },
  default: ({
    value,
    onChange,
    readOnly,
    editable,
  }: {
    value: string;
    onChange?: (value: string) => void;
    readOnly?: boolean;
    editable?: boolean;
  }) => (
    <textarea
      data-testid="code-mirror"
      aria-label="源码内容"
      value={value}
      readOnly={readOnly ?? editable === false}
      onChange={(event) => onChange?.(event.target.value)}
    />
  ),
}));

const project: ProjectSummary = {
  id: 101,
  name: '演示项目',
  current_version: 2,
  current_version_tag: 'v2',
  version_count: 2,
};
const draftProject: ProjectSummary = { id: 102, name: '草稿项目', version_count: 0 };
const plan: PlanPayload = {
  summary: '演示计划一',
  stack: ['HTML'],
  steps: [{ title: '显示演示', detail: '使用预置页面' }],
  files: [{ path: 'index.html', purpose: '固定预览' }],
};
const models: ModelOption[] = [{ key: 'balanced', model: 'mock-fixed-v1', label: '模拟', hint: '' }];
const html = '<html><body>固定中文</body></html>';

/** 与产品一致：外部动作统一由 onAction / onCopy 串行执行器包装 */
const runAction = async (action: () => Promise<void>) => {
  await action();
};

function railProps(overrides: Partial<ComponentProps<typeof ProjectRail>> = {}) {
  const base: ComponentProps<typeof ProjectRail> = {
    projects: [project],
    activeId: 101,
    loading: false,
    busy: false,
    activeNav: 'studio',
    onSelect: vi.fn(),
    onCreate: vi.fn(),
    onDelete: vi.fn(),
    onNavigate: vi.fn(),
  };
  return { ...base, ...overrides } as ComponentProps<typeof ProjectRail>;
}

function previewProps(overrides: Partial<ComponentProps<typeof ArtifactPreview>> = {}) {
  const base: ComponentProps<typeof ArtifactPreview> = {
    html: null,
    title: '演示',
    busy: false,
    stageLabel: '',
    versions: [],
    activeVersion: null,
    onRestore: vi.fn(),
    restoring: false,
    onAction: runAction,
  };
  return { ...base, ...overrides } as ComponentProps<typeof ArtifactPreview>;
}

/** 受控输入外壳：让输入、快捷键、示例提示、配置切换都能真实触发 */
function ComposerHarness({
  onSubmit,
  onProfileChange,
  busy = false,
  disabled = false,
  suggestions = [],
  models: modelList = models,
  initialValue = '',
  changeIntent = 'auto',
  onChangeIntent,
  showChangeIntent = false,
}: {
  onSubmit: () => void;
  onProfileChange?: (profile: string) => void;
  busy?: boolean;
  disabled?: boolean;
  suggestions?: string[];
  models?: ModelOption[];
  initialValue?: string;
  changeIntent?: 'auto' | 'feature' | 'revision';
  onChangeIntent?: (intent: 'auto' | 'feature' | 'revision') => void;
  showChangeIntent?: boolean;
}) {
  const [value, setValue] = useState(initialValue);
  const [profile, setProfile] = useState(modelList[0]?.key ?? '');

  return (
    <RequirementComposer
      value={value}
      onChange={setValue}
      onSubmit={onSubmit}
      busy={busy}
      disabled={disabled}
      placeholder="需求"
      models={modelList}
      profile={profile}
      onProfileChange={(next) => {
        setProfile(next);
        onProfileChange?.(next);
      }}
      suggestions={suggestions}
      changeIntent={changeIntent}
      onChangeIntent={onChangeIntent}
      showChangeIntent={showChangeIntent}
    />
  );
}

const message = (overrides: Partial<StudioMessage> = {}): StudioMessage => ({
  id: 1,
  role: 'assistant',
  content: '消息',
  meta: {},
  created_at: 'invalid',
  ...overrides,
});

beforeEach(() => {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    writable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  });
});

describe('导航', () => {
  it('导航-单元-01：主导航名称与无登录入口', async () => {
    const user = userEvent.setup();
    const props = railProps();
    render(<ProjectRail {...props} />);

    for (const name of ['工作台', '部署与分享', 'Cloud 后端']) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument();
    }
    expect(screen.queryByText(/登录/)).toBeNull();
    expect(screen.getByRole('button', { name: '工作台' })).toHaveAttribute('aria-current', 'page');

    await user.click(screen.getByRole('button', { name: '部署与分享' }));
    expect(props.onNavigate).toHaveBeenCalledWith('deploy');
    expect(props.onNavigate).toHaveBeenCalledTimes(1);
  });

  it('导航-单元-02：占位页面与返回意图', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter
        initialEntries={['/deploy']}
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
      >
        <Routes>
          <Route
            path="/deploy"
            element={
              <PlaceholderPanel
                eyebrow="部署"
                title="部署"
                description="说明"
                planned={[{ title: '尚未开放', detail: '无业务写入' }]}
              />
            }
          />
          <Route path="/" element={<div>工作台首页</div>} />
        </Routes>
      </MemoryRouter>
    );

    expect(screen.getByText('尚未构建')).toBeInTheDocument();
    expect(screen.getByText('尚未开放')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '返回工作台' }));
    expect(screen.getByText('工作台首页')).toBeInTheDocument();
  });

  it('导航-单元-03：执行中导航全部禁用', () => {
    const props = railProps({ busy: true });
    render(<ProjectRail {...props} />);

    for (const name of ['工作台', '部署与分享', 'Cloud 后端', '设置', '新建项目']) {
      expect(screen.getByRole('button', { name })).toBeDisabled();
    }
    expect(screen.getByRole('button', { name: '删除项目 演示项目' })).toBeDisabled();
    expect(screen.getByText('演示项目').closest('button')).toBeDisabled();

    // 七个可交互控件（4 导航 + 新建 + 项目 + 删除）全部禁用
    expect(screen.getAllByRole('button').filter((node) => node.hasAttribute('disabled'))).toHaveLength(
      7
    );
  });
});

describe('项目', () => {
  it('项目-单元-01：空项目页面', () => {
    render(<ProjectRail {...railProps({ projects: [] })} />);
    expect(screen.getByText(/还没有项目/)).toBeInTheDocument();
  });

  it('项目-单元-02：加载及列表摘要', async () => {
    const user = userEvent.setup();
    const loading = railProps({ loading: true });
    const view = render(<ProjectRail {...loading} />);
    expect(view.container.querySelectorAll('.animate-pulse')).toHaveLength(3);

    const props = railProps();
    view.rerender(<ProjectRail {...props} />);

    expect(screen.getByText('演示项目')).toBeInTheDocument();
    expect(screen.getByText('v2 · 2 个版本')).toBeInTheDocument();

    await user.click(screen.getByText('演示项目'));
    expect(props.onSelect).toHaveBeenCalledWith(project);
  });

  it('项目-单元-03：删除意图绑定名称且执行中禁用', async () => {
    const user = userEvent.setup();
    const busy = railProps({ busy: true });
    const view = render(<ProjectRail {...busy} />);

    const removeButton = screen.getByRole('button', { name: '删除项目 演示项目' });
    expect(removeButton).toBeDisabled();
    expect(busy.onDelete).not.toHaveBeenCalled();
    view.unmount();

    const idle = railProps({ projects: [project, draftProject] });
    render(<ProjectRail {...idle} />);
    expect(screen.getByText('草稿')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '删除项目 演示项目' }));
    expect(idle.onDelete).toHaveBeenCalledWith(project);
  });
});

describe('输入', () => {
  it('输入-单元-01：空白不可提交，有效输入可提交', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(<ComposerHarness onSubmit={onSubmit} initialValue="   " />);

    const submit = screen.getByRole('button', { name: '生成计划' });
    expect(submit).toBeDisabled();

    const box = screen.getByLabelText('描述你想要的应用');
    await user.click(box);
    await user.keyboard('{Control>}{Enter}{/Control}');
    expect(onSubmit).not.toHaveBeenCalled();

    await user.clear(box);
    await user.type(box, '记录饮水');
    expect(submit).toBeEnabled();

    await user.click(box);
    await user.keyboard('{Control>}{Enter}{/Control}');
    expect(onSubmit).toHaveBeenCalledTimes(1);

    await user.click(submit);
    expect(onSubmit).toHaveBeenCalledTimes(2);
  });

  it('输入-单元-02：四提示及执行中不可操作', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    const busyView = render(
      <ComposerHarness
        onSubmit={onSubmit}
        busy
        disabled
        suggestions={['甲', '乙', '丙', '丁']}
      />
    );

    for (const item of ['甲', '乙', '丙', '丁']) {
      expect(screen.getByRole('button', { name: item })).toBeDisabled();
    }
    expect(screen.getByRole('button', { name: '生成中' })).toBeDisabled();
    expect(screen.getByLabelText('描述你想要的应用')).toBeDisabled();
    expect(screen.getByLabelText('输出配置')).toBeDisabled();
    busyView.unmount();

    render(<ComposerHarness onSubmit={onSubmit} suggestions={['记录饮水']} />);
    await user.click(screen.getByRole('button', { name: '记录饮水' }));
    expect(screen.getByLabelText('描述你想要的应用')).toHaveValue('记录饮水');
    expect(screen.getByRole('button', { name: '生成计划' })).toBeEnabled();
  });

  it('输入-单元-03：配置空态与多行emoji保留', async () => {
    const user = userEvent.setup();
    const onProfileChange = vi.fn();
    const emptyModels = render(<ComposerHarness onSubmit={vi.fn()} models={[]} initialValue={'中文\n😀'} />);

    expect(screen.getByLabelText('输出配置')).toBeDisabled();
    expect(screen.getByLabelText('描述你想要的应用')).toHaveValue('中文\n😀');
    emptyModels.unmount();

    const twoModels: ModelOption[] = [
      ...models,
      { key: 'quality', model: 'mock-fixed-v2', label: '精细', hint: '' },
    ];
    render(
      <ComposerHarness
        onSubmit={vi.fn()}
        models={twoModels}
        initialValue={'中文\n😀'}
        onProfileChange={onProfileChange}
      />
    );
    expect(screen.getByLabelText('描述你想要的应用')).toHaveValue('中文\n😀');
    await user.selectOptions(screen.getByLabelText('输出配置'), 'quality');
    expect(onProfileChange).toHaveBeenCalledWith('quality');
  });

  it('输入-单元-04：有版本时提供变更类型选择', async () => {
    const user = userEvent.setup();
    const onChangeIntent = vi.fn();
    render(
      <ComposerHarness
        onSubmit={vi.fn()}
        showChangeIntent
        onChangeIntent={onChangeIntent}
      />
    );

    const select = screen.getByLabelText('变更类型');
    expect(select).toHaveValue('auto');
    expect(screen.getByRole('option', { name: '自动判断' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: '新增功能' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: '修改当前成品' })).toBeInTheDocument();

    await user.selectOptions(select, 'revision');
    expect(onChangeIntent).toHaveBeenCalledWith('revision');
  });
});

describe('计划', () => {
  it('计划-单元-01：计划字段及确认状态', async () => {
    const user = userEvent.setup();
    const onApprove = vi.fn();
    const view = render(
      <PlanCard
        plan={plan}
        state="pending"
        onApprove={onApprove}
        onRevise={vi.fn()}
        onCopy={runAction}
      />
    );

    for (const text of ['演示计划一', '显示演示', '使用预置页面', 'index.html', '固定预览']) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    expect(screen.getByText('待确认')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '确认执行' }));
    expect(onApprove).toHaveBeenCalledTimes(1);

    view.rerender(<PlanCard plan={plan} state="done" onCopy={runAction} />);
    expect(screen.queryByText('确认执行')).toBeNull();
    expect(screen.getByText('已执行')).toBeInTheDocument();
  });

  it('计划-单元-02：调整按钮禁用不发调用', async () => {
    const user = userEvent.setup();
    const onRevise = vi.fn();
    const onApprove = vi.fn();
    render(
      <PlanCard
        plan={plan}
        state="pending"
        approveDisabled
        onApprove={onApprove}
        onRevise={onRevise}
        onCopy={runAction}
      />
    );

    expect(screen.getByRole('button', { name: '确认执行' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '调整需求' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '复制计划' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: '调整需求' }));
    await user.click(screen.getByRole('button', { name: '确认执行' }));
    expect(onRevise).not.toHaveBeenCalled();
    expect(onApprove).not.toHaveBeenCalled();
  });

  it('计划-单元-03：复制按钮与成功前无假提示', async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      writable: true,
      value: { writeText },
    });
    const onCopy = vi.fn(runAction);

    const view = render(<PlanCard plan={plan} state="pending" onCopy={onCopy} />);
    expect(screen.queryByText('已复制')).toBeNull();

    await user.click(screen.getByRole('button', { name: '复制计划' }));
    await waitFor(() => expect(screen.getByText('已复制')).toBeInTheDocument());

    expect(onCopy).toHaveBeenCalledTimes(1);
    const copied = writeText.mock.calls[0][0] as string;
    expect(copied).toContain('演示计划一');
    expect(copied).toContain('1. 显示演示 — 使用预置页面');
    expect(copied).toContain('index.html — 固定预览');
    view.unmount();

    // 剪贴板拒绝时不得出现“已复制”，错误交回串行执行器
    const errors: string[] = [];
    const failingClipboard = vi.fn().mockRejectedValue(new Error('denied'));
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      writable: true,
      value: { writeText: failingClipboard },
    });
    render(
      <PlanCard
        plan={plan}
        state="pending"
        onCopy={async (action) => {
          try {
            await action();
          } catch (error) {
            errors.push((error as Error).message);
          }
        }}
      />
    );
    await user.click(screen.getByRole('button', { name: '复制计划' }));
    await waitFor(() => expect(errors.length).toBe(1));
    expect(errors[0]).toContain('复制计划失败');
    expect(screen.queryByText('已复制')).toBeNull();
  });
});

describe('构建', () => {
  it('构建-单元-01：串行阶段与禁止第二动作', async () => {
    let finish!: () => void;
    const busy: boolean[] = [];
    const calls: string[] = [];
    const operation = new StudioOperation(
      (value) => busy.push(value),
      () => {},
      String
    );

    const first = operation.run(async () => {
      calls.push('结构');
      await new Promise<void>((resolve) => {
        finish = resolve;
      });
      calls.push('产物');
    });
    await operation.run(async () => {
      calls.push('第二动作');
    });

    expect(calls).toEqual(['结构']);
    expect(operation.busy).toBe(true);

    finish();
    await first;
    expect(calls).toEqual(['结构', '产物']);
    expect(busy).toEqual([true, false]);
    expect(operation.canRetry).toBe(false);
  });

  it('构建-单元-02：失败释放与重试真实调用', async () => {
    let count = 0;
    const errors: (string | null)[] = [];
    const operation = new StudioOperation(
      () => {},
      (value) => errors.push(value),
      String
    );

    await operation.run(async () => {
      if (++count === 1) throw new Error('失败');
    });
    expect(operation.busy).toBe(false);
    expect(operation.canRetry).toBe(true);

    await operation.retry();
    expect(count).toBe(2);
    expect(operation.canRetry).toBe(false);
    expect(errors.some((item) => item?.includes('失败'))).toBe(true);
  });

  it('构建-单元-03：消息错误与无效时间', async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    render(
      <ConversationStream
        messages={[message()]}
        planState="pending"
        onApprove={vi.fn()}
        onRevise={vi.fn()}
        onCopy={runAction}
        onRetry={onRetry}
        busy={false}
        error="保存失败"
      />
    );

    expect(screen.getByText('消息')).toBeInTheDocument();
    expect(screen.queryByText('NaN')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent('保存失败');

    await user.click(screen.getByRole('button', { name: '重试' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe('预览', () => {
  it('预览-单元-01：空态及两种宽度', async () => {
    const user = userEvent.setup();
    const props = previewProps({ html });
    const view = render(<ArtifactPreview {...props} />);

    expect(screen.getByRole('button', { name: '桌面视图' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: '移动视图' }));
    expect(screen.getByRole('button', { name: '移动视图' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTitle('演示 预览').parentElement?.className).toContain('max-w-[390px]');

    await user.click(screen.getByRole('button', { name: '桌面视图' }));
    expect(screen.getByRole('button', { name: '桌面视图' })).toHaveAttribute('aria-pressed', 'true');

    view.rerender(<ArtifactPreview {...previewProps()} />);
    expect(screen.getByText('预览区还是空的')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重新加载预览' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '在新标签页打开' })).toBeDisabled();
    view.unmount();
  });

  it('预览-单元-02：执行中禁止刷新与外开', async () => {
    const user = userEvent.setup();
    const errors: string[] = [];
    const createObjectURL = vi.fn(() => 'blob:mock-url');
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      writable: true,
      value: createObjectURL,
    });
    Object.defineProperty(URL, 'revokeObjectURL', {
      configurable: true,
      writable: true,
      value: revokeObjectURL,
    });
    const openSpy = vi.spyOn(window, 'open').mockReturnValue({ opener: null } as unknown as Window);

    const onEdit = vi.fn();
    const busyView = render(
      <ArtifactPreview
        {...previewProps({ html, busy: true, stageLabel: '正在构建产物', onEdit })}
      />
    );
    expect(screen.getByRole('button', { name: '重新加载预览' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '在新标签页打开' })).toBeDisabled();
    // 生成中仍允许查看：预览宽度与源码入口保持可用
    expect(screen.getByRole('button', { name: '移动视图' })).toBeEnabled();
    expect(screen.getByRole('button', { name: '查看源码' })).toBeEnabled();
    expect(screen.getByText('正在构建产物')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '移动视图' }));
    expect(screen.getByRole('button', { name: '移动视图' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: '查看源码' }));
    expect(onEdit).toHaveBeenCalledTimes(1);

    const frame = screen.getByTitle('演示 预览');
    expect(frame).toHaveAttribute('tabindex', '-1');
    expect(frame.className).toContain('pointer-events-none');
    busyView.unmount();

    render(
      <ArtifactPreview
        {...previewProps({
          html,
          onAction: async (action) => {
            try {
              await action();
            } catch (error) {
              errors.push((error as Error).message);
            }
          },
        })}
      />
    );
    await user.click(screen.getByRole('button', { name: '在新标签页打开' }));
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(openSpy).toHaveBeenCalledWith('blob:mock-url', '_blank');
    expect(errors).toHaveLength(0);

    openSpy.mockReturnValue(null as unknown as Window);
    await user.click(screen.getByRole('button', { name: '在新标签页打开' }));
    expect(errors[0]).toContain('外开页面被浏览器阻止');
  });

  it('预览-单元-03：iframe传入完整文档、沙箱与存储垫片', async () => {
    const user = userEvent.setup();
    render(<ArtifactPreview {...previewProps({ html })} />);

    const frame = screen.getByTitle('演示 预览');
    const srcdoc = frame.getAttribute('srcdoc') ?? '';
    expect(srcdoc).toContain('atoms:preview-storage-shim');
    expect(srcdoc).toContain('<body>固定中文</body></html>');
    expect(srcdoc).toBe(injectPreviewStorageShim(html));
    expect(frame).toHaveAttribute('sandbox', 'allow-scripts allow-forms allow-modals allow-popups');
    // 不能通过 allow-same-origin 让预览拿到父页面同源权限。
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin');
    expect(screen.getByText(/\/preview · 演示/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '重新加载预览' }));
    expect(screen.getByTitle('演示 预览')).toBeInTheDocument();
  });
});

describe('版本', () => {
  const versions: VersionSummary[] = [
    { id: 202, internal_version_no: 2, tag: 'v2', label: '加夜间模式', change_kind: 'feature', on_mainline: true },
    { id: 201, internal_version_no: 1, tag: 'v1', label: '第一版', change_kind: 'initial', on_mainline: true },
  ];
  const detail: VersionDetail = {
    id: 202,
    project_id: 101,
    internal_version_no: 2,
    tag: 'v2',
    label: '加夜间模式',
    artifact_html: html,
    change_kind: 'feature',
    generation_mode: 'full',
    fallback_reason: null,
    requirement: '新增夜间模式',
    revision_note: null,
    plan_summary: '做一个饮水追踪器',
    outline: { title: '饮水', sections: [{ name: '首页', blocks: [] }], interactions: [], seed_data: [] },
    feature_snapshot: {
      version: 1,
      source: 'outline.features',
      features: [
        { key: 'drink', label: '记录饮水量' },
        { key: 'night', label: '夜间模式' },
      ],
    },
    feature_snapshot_status: 'stored',
    previous_version: { id: 201, internal_version_no: 1, tag: 'v1', label: '第一版' },
    feature_diff: {
      previous_version_id: 201,
      previous_version_tag: 'v1',
      added: [{ key: 'night', label: '夜间模式' }],
      removed: [{ key: 'export', label: '导出报表' }],
      kept_count: 1,
      renamed: [],
    },
    feature_diff_reason: null,
    on_mainline: true,
  };

  it('版本-单元-01：标签与记录id分离', () => {
    render(<ArtifactPreview {...previewProps({ html, currentVersion: versions[0], activeVersion: 2, versions })} />);

    const select = screen.getByLabelText('选择版本') as HTMLSelectElement;
    expect(select).toHaveValue('v2');
    expect(select.options).toHaveLength(2);
    expect(select.options[0].text).toContain('v2 · 当前');
    expect(select.options[1].text).toContain('v1');
    expect(select.textContent).not.toContain('202');
  });

  it('版本-单元-02：无版本不显示选择器及执行中禁用', async () => {
    const user = userEvent.setup();
    const empty = render(<ArtifactPreview {...previewProps({ html })} />);
    expect(screen.queryByLabelText('选择版本')).toBeNull();
    empty.unmount();

    const onRestore = vi.fn();
    const view = render(
      <ArtifactPreview {...previewProps({ html, busy: true, versions, currentVersion: versions[1], onRestore })} />
    );
    expect(screen.getByLabelText('选择版本')).toBeDisabled();
    view.rerender(<ArtifactPreview {...previewProps({ html, versions, currentVersion: versions[1], onRestore })} />);

    await user.selectOptions(screen.getByLabelText('选择版本'), 'v2');
    expect(onRestore).toHaveBeenCalledWith(versions[0]);
  });

  it('版本-单元-03：部分成功读取重试不重复恢复替身', async () => {
    let restored = false;
    let writes = 0;
    let reads = 0;
    const operation = new StudioOperation(
      () => {},
      () => {},
      String
    );

    await operation.run(async () => {
      if (!restored) {
        writes++;
        restored = true;
      }
      if (++reads === 1) throw new Error('读取失败');
    });
    await operation.retry();

    expect(writes).toBe(1);
    expect(reads).toBe(2);
  });

  it('版本-单元-04：详情展示功能快照与相对上一版的差异', async () => {
    const loadDetail = vi.fn().mockResolvedValue(detail);
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={loadDetail}
        loadAcceptance={vi.fn().mockResolvedValue([])}
      />
    );

    expect(await screen.findByText('新增功能')).toBeInTheDocument();
    expect(loadDetail).toHaveBeenCalledWith(202, 101);
    expect(screen.getAllByText('夜间模式').length).toBeGreaterThan(0);
    expect(screen.getByText('导出报表')).toBeInTheDocument();
    expect(screen.getByText('保留 1 项；对比基准 v1。')).toBeInTheDocument();
  });

  it('版本-单元-05：无快照和无 Outline 时显式说明原因', async () => {
    const missing: VersionDetail = {
      ...detail,
      feature_snapshot: null,
      feature_snapshot_status: 'missing',
      feature_diff: null,
      feature_diff_reason: 'current_snapshot_missing',
      outline: null,
      requirement: null,
    };
    const loadDetail = vi.fn().mockResolvedValue(missing);
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={loadDetail}
        loadAcceptance={vi.fn().mockResolvedValue([])}
      />
    );

    expect(await screen.findByText('该版本没有已保存的功能快照；不做补算。')).toBeInTheDocument();
    expect(screen.getByText('该版本未关联变更单，未保存需求原文。')).toBeInTheDocument();
    expect(screen.getByText('该版本未保存 Outline。')).toBeInTheDocument();
    expect(screen.getByText('当前版本没有已保存的功能快照，无法对比。')).toBeInTheDocument();
  });

  it('版本-单元-06：详情内可恢复非当前版本', async () => {
    const user = userEvent.setup();
    const onRestore = vi.fn();
    const loadDetail = vi.fn().mockResolvedValue(detail);
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={null}
        onClose={vi.fn()}
        onRestore={onRestore}
        loadDetail={loadDetail}
        loadAcceptance={vi.fn().mockResolvedValue([])}
      />
    );

    await screen.findAllByText(/加夜间模式/);
    await user.click(screen.getByRole('button', { name: '恢复此版本' }));
    expect(onRestore).toHaveBeenCalledWith({
      id: 202,
      internal_version_no: 2,
      label: '加夜间模式',
      created_at: undefined,
      acceptance_status: undefined,
      tag: 'v2',
      change_kind: 'feature',
      on_mainline: true,
    });
  });

  it('版本-单元-07：展示验收报告状态、重试轮次与最小证据', async () => {
    const report: AcceptanceReport = {
      id: 9,
      project_id: 101,
      version_id: 202,
      status: 'failed',
      attempt: 2,
      retry_of_report_id: 8,
      assertions: [{ id: 'score_expected', primitive: 'text_value', target: '#score' }],
      results: [
        {
          assertion_id: 'score_expected',
          primitive: 'text_value',
          origin: 'new',
          passed: false,
          selector: '#score',
          expected: '100',
          actual: '0',
          error: 'number_mismatch',
        },
        {
          assertion_id: 'tiles_initial',
          primitive: 'initial_state',
          origin: 'regression',
          passed: true,
          selector: '.tile',
        },
      ],
      deleted_assertions: [{ id: 'restart_resets', reason: '用户请求删除回归断言' }],
      runner: 'playwright',
      duration_ms: 1200,
      created_at: null,
    };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(detail)}
        loadAcceptance={vi.fn().mockResolvedValue([report])}
      />
    );

    expect(await screen.findByText('验收失败')).toBeInTheDocument();
    expect(screen.getByText(/第 2 次/)).toBeInTheDocument();
    expect(screen.getByText('score_expected')).toBeInTheDocument();
    expect(screen.getByText(/期望 100；实际 0；错误 number_mismatch/)).toBeInTheDocument();
    expect(screen.getByText(/已确认删除回归断言：restart_resets/)).toBeInTheDocument();
    expect(screen.queryByText(/<html/i)).toBeNull();
    // 新增断言失败是阻断态，不提供确认入口。
    expect(screen.queryByRole('button', { name: '确认一次并推进' })).toBeNull();
  });

  it('版本-单元-08：failed 版本提供保留、手动修复与带风险发布入口', async () => {
    const user = userEvent.setup();
    const onManualFix = vi.fn();
    const onRiskPublished = vi.fn();
    const decision = vi.spyOn(studioApi, 'acceptanceDecision').mockResolvedValue({
      id: 1,
      action: 'risk_publish',
      version_id: 202,
      version_tag: 'v2',
      project_current_version_tag: 'v2',
    });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const report: AcceptanceReport = {
      id: 9,
      project_id: 101,
      version_id: 202,
      status: 'failed',
      attempt: 1,
      retry_of_report_id: null,
      assertions: [],
      results: [
        {
          assertion_id: 'score_expected',
          primitive: 'text_value',
          origin: 'new',
          passed: false,
          selector: '#score',
          expected: '100',
          actual: '0',
          error: 'number_mismatch',
        },
      ],
      deleted_assertions: [],
      runner: 'playwright',
      duration_ms: 800,
      created_at: null,
    };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        onRiskPublished={onRiskPublished}
        onManualFix={onManualFix}
        loadDetail={vi.fn().mockResolvedValue(detail)}
        loadAcceptance={vi.fn().mockResolvedValue([report])}
      />
    );

    expect(await screen.findByText('验收失败')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '手动修复' }));
    expect(onManualFix).toHaveBeenCalledWith(detail);

    await user.click(screen.getByRole('button', { name: '带风险发布' }));
    await waitFor(() =>
      expect(decision).toHaveBeenCalledWith(101, 202, {
        action: 'risk_publish',
        confirm: true,
        reason: '版本详情中确认带风险发布',
        report_id: 9,
      })
    );
    await waitFor(() => expect(onRiskPublished).toHaveBeenCalled());
  });

  it('版本-单元-09：通过的验收报告展示逐条断言与重试轮次', async () => {
    const report: AcceptanceReport = {
      id: 12,
      project_id: 101,
      version_id: 202,
      status: 'passed',
      attempt: 2,
      retry_of_report_id: 11,
      assertions: [{ id: 'tiles_initial', primitive: 'initial_state', target: '.tile' }],
      results: [
        {
          assertion_id: 'tiles_initial',
          primitive: 'initial_state',
          origin: 'new',
          passed: true,
          selector: '.tile',
        },
      ],
      deleted_assertions: [],
      runner: 'playwright',
      duration_ms: 900,
      created_at: null,
    };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(detail)}
        loadAcceptance={vi.fn().mockResolvedValue([report])}
      />
    );

    expect(await screen.findByText('验收通过')).toBeInTheDocument();
    expect(screen.getByText('tiles_initial')).toBeInTheDocument();
    expect(screen.getByText(/第 2 次（重试自报告 #11）/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '带风险发布' })).toBeNull();
  });

  it('版本-单元-10：未验证报告显示未执行断言，不显示通过', async () => {
    const report: AcceptanceReport = {
      id: 13,
      project_id: 101,
      version_id: 202,
      status: 'unverified',
      attempt: 1,
      retry_of_report_id: null,
      assertions: [{ id: 'score_initial', primitive: 'initial_state', target: '#score' }],
      results: [],
      deleted_assertions: [],
      runner: 'playwright',
      duration_ms: 40,
      created_at: null,
    };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(detail)}
        loadAcceptance={vi.fn().mockResolvedValue([report])}
      />
    );

    expect((await screen.findAllByText('未验收')).length).toBeGreaterThan(0);
    expect(screen.getByText(/本次没有执行断言/)).toBeInTheDocument();
    expect(screen.queryByText('验收通过')).toBeNull();
    // 非手动编辑的未验证版本没有确认入口（确认接口只对手动编辑开放）。
    expect(screen.queryByRole('button', { name: '确认一次并推进' })).toBeNull();
  });

  it('版本-单元-11：预览区提供版本详情入口', async () => {
    const user = userEvent.setup();
    const onShowVersions = vi.fn();
    render(<ArtifactPreview {...previewProps({ html, versions, onShowVersions })} />);

    await user.click(screen.getByLabelText('版本详情'));
    expect(onShowVersions).toHaveBeenCalledTimes(1);
  });

  it('版本-单元-12：展示定向修复尝试与失败原因', async () => {
    const report: AcceptanceReport = {
      id: 8,
      project_id: 101,
      version_id: 202,
      status: 'failed',
      attempt: 1,
      retry_of_report_id: null,
      assertions: [],
      results: [],
      deleted_assertions: [],
      runner: 'playwright',
      duration_ms: 20,
      created_at: null,
    };
    const repair: AcceptanceRepair = {
      id: 21,
      project_id: 101,
      version_id: 202,
      iteration_id: 7,
      base_report_id: 8,
      round: 1,
      target: 'script',
      status: 'invalid_patch',
      plan: {
        target: 'script',
        reason: 'behavior_failed',
        failed_assertion_ids: ['counter_after_click'],
      },
      result_report_id: null,
      reason: 'patch_invalid',
      created_at: null,
    };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(detail)}
        loadAcceptance={vi.fn().mockResolvedValue([report])}
        loadRepairs={vi.fn().mockResolvedValue([repair])}
      />
    );

    expect(await screen.findByText('定向修复尝试')).toBeInTheDocument();
    expect(screen.getByText(/第 1 轮 · 脚本块/)).toBeInTheDocument();
    expect(screen.getByText('补丁非法')).toBeInTheDocument();
    expect(screen.getByText(/原因 patch_invalid/)).toBeInTheDocument();
    expect(screen.getByText(/失败断言 counter_after_click/)).toBeInTheDocument();
  });

  it('版本-单元-13：展示修复计划与每轮结果', async () => {
    const report: AcceptanceReport = {
      id: 9,
      project_id: 101,
      version_id: 202,
      status: 'failed',
      attempt: 1,
      retry_of_report_id: null,
      assertions: [],
      results: [],
      deleted_assertions: [],
      runner: 'playwright',
      duration_ms: 20,
      created_at: null,
    };
    const repair: AcceptanceRepair = {
      id: 22,
      project_id: 101,
      version_id: 202,
      iteration_id: 7,
      base_report_id: 9,
      round: 2,
      target: 'section',
      status: 'failed',
      plan: {
        target: 'section',
        reason: 'section_failed',
        allowed_scope: '只允许修改受影响 HTML 区块内部',
        section_key: 'board',
        block_index: 1,
        failed_assertion_ids: ['tiles_inside_board'],
        failed_evidence: [
          {
            id: 'tiles_inside_board',
            selector: '.tile',
            expected: 'inside',
            actual: '[420]',
            error: 'geometry_mismatch',
          },
        ],
      },
      result_report_id: 10,
      reason: 'assertion_failed',
      created_at: null,
    };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(detail)}
        loadAcceptance={vi.fn().mockResolvedValue([report])}
        loadRepairs={vi.fn().mockResolvedValue([repair])}
      />
    );

    expect(await screen.findByText(/第 2 轮 · HTML 区块/)).toBeInTheDocument();
    expect(screen.getByText('复验失败')).toBeInTheDocument();
    expect(screen.getByText(/区块 board/)).toBeInTheDocument();
    expect(screen.getByText(/块索引 1/)).toBeInTheDocument();
    expect(screen.getByText(/计划原因 section_failed/)).toBeInTheDocument();
    expect(screen.getByText(/允许范围 只允许修改受影响 HTML 区块内部/)).toBeInTheDocument();
    expect(screen.getByText(/期望 inside；实际 \[420\]；错误 geometry_mismatch/)).toBeInTheDocument();
  });

  it('版本-单元-14：删除回归断言需显式点击与二次确认', async () => {
    const user = userEvent.setup();
    const onRemove = vi.fn().mockResolvedValue(undefined);
    const report: AcceptanceReport = {
      id: 11,
      project_id: 101,
      version_id: 202,
      status: 'failed',
      attempt: 2,
      retry_of_report_id: 10,
      assertions: [],
      results: [
        {
          assertion_id: 'tiles_count',
          primitive: 'initial_state',
          origin: 'regression',
          passed: false,
          selector: '.tile',
          expected: '2',
          actual: '1',
          error: 'count_mismatch',
        },
      ],
      deleted_assertions: [],
      runner: 'playwright',
      duration_ms: 30,
      created_at: null,
    };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(detail)}
        loadAcceptance={vi.fn().mockResolvedValue([report])}
        onRemoveRegressionAssertions={onRemove}
      />
    );

    const entry = await screen.findByRole('button', { name: '删除失败的回归断言' });
    await user.click(entry);
    expect(onRemove).not.toHaveBeenCalled();
    expect(await screen.findByText(/即将从本次回归集删除：tiles_count/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '确认删除并重新验收' }));
    expect(onRemove).toHaveBeenCalledWith(detail, ['tiles_count']);
  });

  it('版本-单元-15：版本与草稿分段展示且不共用编号', async () => {
    const drafts = [
      { sha: 'abcdef1234567890', parent_sha: null, committed_at: '2026-12-28T10:00:00Z', on_mainline: true },
    ];
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        drafts={drafts}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(detail)}
        loadAcceptance={vi.fn().mockResolvedValue([])}
      />
    );

    expect(await screen.findByText('版本（2）')).toBeInTheDocument();
    expect(screen.getByText('草稿（1）')).toBeInTheDocument();
    // 草稿只显示提交摘要，不参与版本编号。
    expect(screen.getByText('abcdef1')).toBeInTheDocument();
    expect(screen.queryByText('v3')).toBeNull();
    expect(screen.getByText(/每次生成或编辑提交留在这里/)).toBeInTheDocument();
  });

  it('版本-单元-16：存为版本按钮反映当前有无可存内容', async () => {
    const user = userEvent.setup();
    const onSaveVersion = vi.fn();
    const draftVersion: VersionSummary = { id: 303, internal_version_no: 3, tag: null, label: '未存草稿' };
    const view = render(
      <ArtifactPreview
        {...previewProps({ html, versions, currentVersion: draftVersion, onSaveVersion })}
      />
    );

    const save = screen.getByRole('button', { name: '存为版本' });
    expect(save).toBeEnabled();
    expect(screen.getByLabelText('选择版本')).toHaveValue('');
    expect(screen.getByText('草稿（未存为版本）')).toBeInTheDocument();
    await user.click(save);
    expect(onSaveVersion).toHaveBeenCalledTimes(1);

    view.rerender(
      <ArtifactPreview
        {...previewProps({ html, versions, currentVersion: versions[0], onSaveVersion })}
      />
    );
    expect(screen.getByRole('button', { name: '存为版本' })).toBeDisabled();
    expect(screen.getByLabelText('选择版本')).toHaveValue('v2');
  });

  it('版本-单元-17：内部行号只出现在技术信息折叠区', async () => {
    const technical: VersionDetail = { ...detail, internal_version_no: 42, tag: 'v5' };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(technical)}
        loadAcceptance={vi.fn().mockResolvedValue([])}
      />
    );

    expect(await screen.findByText('v5 · 加夜间模式')).toBeInTheDocument();
    expect(screen.getByText('技术信息（仅排查用）')).toBeInTheDocument();
    expect(screen.getByText('内部行号（仅内部排序，仅供排查）')).toBeInTheDocument();
    // 主界面不出现内部行号，只在折叠的技术信息里。
    expect(screen.queryByText('v42')).toBeNull();
    expect(screen.getByText('42')).toBeInTheDocument();
  });

  it('版本-单元-18：手动编辑未验证时说明确认含义并调用一次确认接口', async () => {
    const user = userEvent.setup();
    const manualDetail: VersionDetail = { ...detail, change_kind: 'manual_edit' };
    const confirm = vi.spyOn(studioApi, 'confirmUnverified').mockResolvedValue({
      id: 7,
      action: 'confirm_unverified',
      version_id: 202,
      version_tag: null,
      project_current_version_tag: null,
    });
    const report: AcceptanceReport = {
      id: 21,
      project_id: 101,
      version_id: 202,
      status: 'unverified',
      attempt: 1,
      retry_of_report_id: null,
      assertions: [{ id: 'tiles_initial', primitive: 'initial_state', target: '.tile' }],
      results: [
        {
          assertion_id: 'tiles_initial',
          primitive: 'initial_state',
          origin: 'regression',
          passed: false,
          selector: '.tile',
          expected: '2',
          actual: '1',
          error: 'count_mismatch',
        },
      ],
      deleted_assertions: [],
      runner: 'playwright',
      duration_ms: 30,
      created_at: null,
    };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(manualDetail)}
        loadAcceptance={vi.fn().mockResolvedValue([report])}
      />
    );

    expect(await screen.findByText('未验证 · 可确认一次')).toBeInTheDocument();
    expect(
      screen.getByText(/不会把结果标为验收通过，也不会自动存为版本/)
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '确认一次并推进' }));
    await waitFor(() =>
      expect(confirm).toHaveBeenCalledWith(101, 202, {
        confirm: true,
        reason: '版本详情中确认继承断言未通过，推进当前指针',
      })
    );
  });

  it('版本-单元-19：安全扫描 warn 只提示且不使用红色阻断样式', async () => {
    const warned: VersionDetail = {
      ...detail,
      change_kind: 'manual_edit',
      manual_edit_security: {
        mode: 'warn',
        blocked: false,
        hard_block_hits: ['internal_address'],
        warnings: [
          { rule: 'missing_csp', severity: 'low', message: '页面缺少内容安全策略。', evidence: '<head>' },
        ],
        counts: { low: 1 },
      },
    };
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(warned)}
        loadAcceptance={vi.fn().mockResolvedValue([])}
      />
    );

    const label = await screen.findByText('安全扫描提示（不阻断）');
    expect(screen.getByText(/页面缺少内容安全策略/)).toBeInTheDocument();
    expect(label.closest('.border-amber-200')).not.toBeNull();
    expect(label.closest('.border-red-200')).toBeNull();
  });

  it('版本-单元-20：展示契约变更历史的前后值', async () => {
    const withContract: VersionDetail = {
      ...detail,
      change_kind: 'manual_edit',
      contract: { contract_id: 'contract-1' },
      contract_status: 'stored',
    };
    const revisions: ContractRevision[] = [
      {
        id: 5,
        project_id: 101,
        version_id: 202,
        iteration_id: 7,
        source: 'manual_edit',
        actor: 'user',
        changes: [
          {
            op: 'update',
            section: 'initial_state',
            key: 'tiles.count',
            before: { value: 2 },
            after: { value: 4 },
          },
        ],
        created_at: '2026-12-29T10:00:00Z',
      },
    ];
    render(
      <VersionHistoryDialog
        open
        projectId={101}
        versions={versions}
        currentVersionId={202}
        onClose={vi.fn()}
        onRestore={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(withContract)}
        loadAcceptance={vi.fn().mockResolvedValue([])}
        loadContractRevisions={vi.fn().mockResolvedValue(revisions)}
      />
    );

    expect(await screen.findByText('契约变更历史')).toBeInTheDocument();
    expect(await screen.findByText(/修改 初始状态 · tiles\.count/)).toBeInTheDocument();
    expect(screen.getByText(/\{"value":2\} → \{"value":4\}/)).toBeInTheDocument();
  });
});

describe('编辑', () => {
  it('编辑-单元-01：可编辑、保存与返回预览', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    const onCancel = vi.fn();
    render(
      <ArtifactEditor initialHtml={html} busy={false} onSave={onSave} onCancel={onCancel} />
    );

    const editor = screen.getByLabelText('源码内容');
    expect(editor).not.toHaveAttribute('readonly');
    expect(screen.getByRole('button', { name: '提交' })).toBeEnabled();

    await user.clear(editor);
    await user.type(editor, '新源码');
    await user.type(screen.getByLabelText('编辑备注'), '说明');
    await user.click(screen.getByRole('button', { name: '自动换行' }));
    expect(screen.getByRole('button', { name: '自动换行' })).toHaveAttribute('aria-pressed', 'true');

    await user.click(screen.getByRole('button', { name: '提交' }));
    expect(onSave).toHaveBeenCalledWith('新源码', '说明');

    await user.click(screen.getByRole('button', { name: '返回预览' }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('编辑-单元-02：生成中只读、不可保存并说明原因', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    const onCancel = vi.fn();
    const view = render(
      <ArtifactEditor initialHtml={html} busy readOnly onSave={onSave} onCancel={onCancel} />
    );

    expect(screen.getByText('生成中，暂不可编辑（只读查看）')).toBeInTheDocument();
    expect(screen.getByLabelText('源码内容')).toHaveAttribute('readonly');
    expect(screen.queryByLabelText('编辑备注')).toBeNull();
    expect(screen.getByRole('button', { name: '提交' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '提交' })).toHaveAttribute(
      'title',
      '生成中，暂不可保存'
    );
    expect(onSave).not.toHaveBeenCalled();

    // 只读时也要能返回预览，不能被生成状态困住
    await user.click(screen.getByRole('button', { name: '返回预览' }));
    expect(onCancel).toHaveBeenCalledTimes(1);

    // 生成结束后恢复可编辑
    view.rerender(
      <ArtifactEditor
        initialHtml={html}
        busy={false}
        readOnly={false}
        onSave={onSave}
        onCancel={onCancel}
      />
    );
    expect(screen.queryByText('生成中，暂不可编辑（只读查看）')).toBeNull();
    expect(screen.getByLabelText('源码内容')).not.toHaveAttribute('readonly');
    expect(screen.getByRole('button', { name: '提交' })).toBeEnabled();
  });

  it('编辑-单元-03：提交与丢弃两个动作，丢弃说明回到进入前状态', async () => {
    const user = userEvent.setup();
    const onDiscard = vi.fn();
    const onOpenContract = vi.fn();
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false);
    render(
      <ArtifactEditor
        initialHtml={html}
        busy={false}
        onSave={vi.fn()}
        onCancel={vi.fn()}
        onDiscard={onDiscard}
        discardTargetLabel="v2"
        onOpenContract={onOpenContract}
        contractChangeCount={2}
      />
    );

    expect(screen.getByRole('button', { name: '提交' })).toBeEnabled();
    expect(screen.getByRole('button', { name: '编辑契约' })).toHaveTextContent('契约（2）');

    await user.click(screen.getByRole('button', { name: '丢弃编辑' }));
    expect(onDiscard).not.toHaveBeenCalled();
    expect(confirmSpy).toHaveBeenCalledWith(
      '丢弃会回到进入编辑前的状态（v2），本次未提交的源码与契约改动不会保留。确认丢弃？'
    );

    confirmSpy.mockReturnValue(true);
    await user.click(screen.getByRole('button', { name: '丢弃编辑' }));
    expect(onDiscard).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: '编辑契约' }));
    expect(onOpenContract).toHaveBeenCalledTimes(1);
  });

  it('编辑-单元-04：契约字段错误在编辑器内可读', () => {
    render(
      <ArtifactEditor
        initialHtml={html}
        busy={false}
        onSave={vi.fn()}
        onCancel={vi.fn()}
        contractError="契约变更包含不允许的字段：operations[0].section：白名单外字段，契约 patch 不允许包含"
      />
    );
    expect(screen.getByRole('alert')).toHaveTextContent('operations[0].section');
    expect(screen.getByText(/提交先落草稿；是否存为版本仍由你决定/)).toBeInTheDocument();
  });
});

describe('契约编辑', () => {
  const contractDetail: VersionDetail = {
    id: 202,
    project_id: 101,
    internal_version_no: 2,
    tag: 'v2',
    label: '加夜间模式',
    contract_status: 'stored',
    contract: {
      contract_id: 'contract-1',
      app: { type: 'game.2048', label: '2048' },
      initial_state: [
        {
          key: 'score',
          value: 0,
          value_type: 'int',
          apply_on: 'launch',
          source: 'user_explicit',
          evidence: '初始分数为 0',
          required: true,
        },
      ],
      selectors: [{ id: 'score_board', component_id: 'score', selector: '#score', source: 'user_explicit' }],
      components: [{ id: 'score', name: '分数', role: 'score', runtime: true, source: 'user_explicit' }],
      display_samples: [],
    },
  };

  it('契约-单元-01：只暴露四类字段并按字段生成 patch', async () => {
    const user = userEvent.setup();
    const onApply = vi.fn();
    const revisions: ContractRevision[] = [
      {
        id: 5,
        project_id: 101,
        version_id: 202,
        iteration_id: 7,
        source: 'manual_edit',
        actor: 'user',
        changes: [{ op: 'update', section: 'initial_state', key: 'score', before: { value: 0 }, after: { value: 9 } }],
        created_at: '2026-12-29T10:00:00Z',
      },
    ];
    render(
      <ContractEditorDialog
        open
        projectId={101}
        versionId={202}
        onClose={vi.fn()}
        onApply={onApply}
        loadDetail={vi.fn().mockResolvedValue(contractDetail)}
        loadRevisions={vi.fn().mockResolvedValue(revisions)}
      />
    );

    const tabs = await screen.findAllByRole('tab');
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      '初始状态（1）',
      '选择器（1）',
      '组件（1）',
      '展示样例（0）',
    ]);
    expect(screen.queryByRole('tab', { name: /不变量/ })).toBeNull();

    const value = await screen.findByLabelText('initial_state score value');
    await user.clear(value);
    await user.type(value, '100');
    await user.click(screen.getByRole('button', { name: '应用契约改动' }));

    expect(onApply).toHaveBeenCalledTimes(1);
    expect(onApply.mock.calls[0][0]).toEqual({
      operations: [
        {
          op: 'upsert',
          section: 'initial_state',
          key: 'score',
          value: expect.objectContaining({ key: 'score', value: 100, evidence: '初始分数为 0' }),
        },
      ],
    });
  });

  it('契约-单元-02：非法 JSON 阻止应用并提示字段', async () => {
    const user = userEvent.setup();
    const onApply = vi.fn();
    render(
      <ContractEditorDialog
        open
        projectId={101}
        versionId={202}
        onClose={vi.fn()}
        onApply={onApply}
        loadDetail={vi.fn().mockResolvedValue(contractDetail)}
        loadRevisions={vi.fn().mockResolvedValue([])}
      />
    );

    const value = await screen.findByLabelText('initial_state score value');
    await user.clear(value);
    await user.type(value, 'bad');
    expect(screen.getByText('value 不是合法 JSON')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '应用契约改动' })).toBeDisabled();
    expect(onApply).not.toHaveBeenCalled();
  });

  it('契约-单元-03：显示契约变更历史', async () => {
    const revisions: ContractRevision[] = [
      {
        id: 6,
        project_id: 101,
        version_id: 202,
        iteration_id: 7,
        source: 'manual_edit',
        actor: 'user',
        changes: [{ op: 'update', section: 'initial_state', key: 'score', before: { value: 0 }, after: { value: 9 } }],
        created_at: '2026-12-29T10:00:00Z',
      },
    ];
    render(
      <ContractEditorDialog
        open
        projectId={101}
        versionId={202}
        onClose={vi.fn()}
        onApply={vi.fn()}
        loadDetail={vi.fn().mockResolvedValue(contractDetail)}
        loadRevisions={vi.fn().mockResolvedValue(revisions)}
      />
    );
    expect(await screen.findByText('契约变更历史')).toBeInTheDocument();
    expect(await screen.findByText(/修改 初始状态 · score/)).toBeInTheDocument();
  });
});

describe('契约错误与失败现场', () => {
  it('契约-单元-04：越界字段错误按 loc 落到具体字段', () => {
    const error = {
      data: {
        code: 'STUDIO_CONTRACT_PATCH_FORBIDDEN',
        message: '契约 patch 含不允许修改的字段',
        details: {
          reason: 'forbidden_patch',
          errors: [
            {
              type: 'extra_forbidden',
              loc: ['operations', 0, 'section'],
              msg: 'Extra inputs are not permitted',
            },
          ],
        },
      },
    };
    const info = describeContractPatchError(error);
    expect(info?.message).toContain('operations[0].section');
    expect(info?.message).toContain('白名单外字段');
    expect(info?.issues).toHaveLength(1);
    expect(describeContractPatchError({ data: { code: 'OTHER' } })).toBeNull();
  });

  it('契约-单元-05：读取验收阻断证据与可确认标记', () => {
    const failure = readAcceptanceFailure({
      data: {
        code: 'STUDIO_ACCEPTANCE_FAILED',
        details: {
          confirmable: false,
          acceptance: {
            status: 'failed',
            reason: 'assertion_failed',
            attempts: 2,
            report_id: 9,
            failed: [
              {
                id: 'score_expected',
                primitive: 'text_value',
                origin: 'new',
                selector: '#score',
                expected: '100',
                actual: '0',
                error: 'number_mismatch',
              },
            ],
            missing_selectors: ['#missing'],
          },
        },
      },
    });
    expect(failure?.status).toBe('failed');
    expect(failure?.confirmable).toBe(false);
    expect(failure?.failedIds).toEqual(['score_expected']);
    expect(failure?.failed[0]).toMatchObject({ expected: '100', actual: '0' });
    expect(failure?.missingSelectors).toEqual(['#missing']);
    expect(failure?.reportId).toBe(9);
  });

  it('验收失败-单元-01：失败现场展示断言、期望实际与修正路径', () => {
    const failure: AcceptanceFailure = {
      status: 'failed',
      failedIds: ['score_expected'],
      reason: 'assertion_failed',
      attempts: 1,
      retried: false,
      deletedIds: [],
      failed: [
        {
          id: 'score_expected',
          primitive: 'text_value',
          origin: 'new',
          selector: '#score',
          expected: '100',
          actual: '0',
          error: 'number_mismatch',
        },
      ],
      missingSelectors: [],
      confirmable: false,
      reportId: 9,
    };
    render(
      <AcceptanceFailurePanel
        failure={failure}
        onDismiss={vi.fn()}
        onEdit={vi.fn()}
        onOpenContract={vi.fn()}
      />
    );

    expect(screen.getByText('失败阻断：行为验收未通过')).toBeInTheDocument();
    expect(screen.getByText('score_expected')).toBeInTheDocument();
    expect(screen.getByText(/期望 100；实际 0；错误 number_mismatch/)).toBeInTheDocument();
    expect(screen.getByText(/可就地修正页面/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '确认一次并推进' })).toBeNull();
  });

  it('验收失败-单元-02：未验证可确认并说明确认含义', async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const failure: AcceptanceFailure = {
      status: 'unverified',
      failedIds: ['tiles_initial'],
      reason: 'manual_edit_regression_failed',
      attempts: 1,
      retried: false,
      deletedIds: [],
      failed: [
        {
          id: 'tiles_initial',
          primitive: 'initial_state',
          origin: 'regression',
          selector: '.tile',
          expected: '2',
          actual: '1',
          error: 'count_mismatch',
        },
      ],
      missingSelectors: [],
      confirmable: true,
      reportId: 10,
    };
    render(
      <AcceptanceFailurePanel
        failure={failure}
        onDismiss={vi.fn()}
        onConfirm={onConfirm}
        confirmError="确认失败示例"
      />
    );

    expect(screen.getByText('未验证：可确认一次后推进')).toBeInTheDocument();
    expect(
      screen.getByText(/不会标记为验收通过，也不会自动存为版本/)
    ).toBeInTheDocument();
    expect(screen.getByText('确认失败示例')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '确认一次并推进' }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});
