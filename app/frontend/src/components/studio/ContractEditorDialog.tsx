import { Loader2, Plus, Trash2, X } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import {
  contractSectionLabel,
  describeError,
  studioApi,
  type ContractPatch,
  type ContractPatchOperation,
  type ContractRevision,
  type ContractSection,
  type ContractSnapshot,
  type VersionDetail,
} from '@/lib/studio';

type ContractItem = Record<string, unknown>;

const SECTION_ORDER: ContractSection[] = [
  'initial_state',
  'selectors',
  'components',
  'display_samples',
];

const SECTION_HINTS: Record<ContractSection, string> = {
  initial_state: '运行时初始值；改值等同于修改成品行为，提交后写入契约审计。',
  selectors: '验收与预览的定位依据；选择器变更可能影响行为断言。',
  components: '组件身份与角色；只改名称、角色与说明，不改应用类型。',
  display_samples: '仅展示样例，不参与运行；runtime 固定为 false。',
};

const KEY_FIELDS: Record<ContractSection, string> = {
  selectors: 'id',
  initial_state: 'key',
  display_samples: 'key',
  components: 'id',
};

const ROLE_OPTIONS = ['board', 'score', 'control', 'status', 'dialog', 'list', 'form', 'text', 'other'];
const VALUE_TYPES = ['int', 'float', 'bool', 'string', 'enum', 'list', 'object'];
const APPLY_ON_OPTIONS = ['launch', 'restart', 'launch_and_restart'];
const RENDER_OPTIONS = ['static_label', 'placeholder', 'demo_panel'];
const STABILITY_OPTIONS = ['stable', 'best_effort'];

const itemKey = (section: ContractSection, item: ContractItem): string =>
  String(item[KEY_FIELDS[section]] ?? '');

const cloneItems = (value: unknown): ContractItem[] =>
  Array.isArray(value) ? value.map((item) => ({ ...(item as ContractItem) })) : [];

const compact = (value: unknown): string => {
  if (value == null) return '空';
  if (typeof value === 'string') return value;
  try {
    const text = JSON.stringify(value);
    return text.length > 160 ? `${text.slice(0, 157)}…` : text;
  } catch {
    return String(value);
  }
};

const formatDateTime = (raw?: string | null): string => {
  if (!raw) return '时间未记录';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return '时间未记录';
  return date.toLocaleString('zh-CN');
};

const REVISION_SOURCE_LABELS: Record<string, string> = {
  manual_edit: '手动编辑',
  generation: '生成',
};

const REVISION_ACTOR_LABELS: Record<string, string> = {
  user: '用户',
  generator: '生成器',
};

const REVISION_OP_LABELS: Record<string, string> = {
  add: '新增',
  update: '修改',
  remove: '删除',
  upsert: '写入',
};

function SectionFields({
  section,
  item,
  readOnlyKey,
  onChange,
  onValueText,
  valueText,
  valueError,
}: {
  section: ContractSection;
  item: ContractItem;
  readOnlyKey: boolean;
  onChange: (patch: ContractItem) => void;
  onValueText: (text: string) => void;
  valueText?: string;
  valueError?: string;
}) {
  const text = (field: string) => String(item[field] ?? '');
  const checkbox = (field: string, fallback = true) => (item[field] ?? fallback) === true;
  const select = (field: string, options: string[], fallback = '') => (
    <select
      aria-label={`${KEY_FIELDS[section]} ${text(KEY_FIELDS[section])} ${field}`}
      value={text(field) || fallback}
      onChange={(event) => onChange({ [field]: event.target.value })}
      className="h-7 rounded border border-line-strong bg-paper px-1 text-[11.5px] text-ink-soft outline-none focus:border-ink-faint"
    >
      {options.map((option) => (
        <option key={option} value={option}>
          {option}
        </option>
      ))}
    </select>
  );
  const input = (field: string, label: string, options?: { readOnly?: boolean; placeholder?: string }) => (
    <label className="flex min-w-[140px] flex-1 flex-col gap-0.5 text-[10.5px] text-ink-faint">
      {label}
      <input
        aria-label={`${section} ${text(KEY_FIELDS[section])} ${field}`}
        value={text(field)}
        readOnly={options?.readOnly}
        placeholder={options?.placeholder}
        onChange={(event) => onChange({ [field]: event.target.value })}
        className={`mono h-7 rounded border border-line-strong bg-paper px-1.5 text-[11.5px] text-ink outline-none focus:border-ink-faint ${
          options?.readOnly ? 'opacity-60' : ''
        }`}
      />
    </label>
  );

  if (section === 'initial_state') {
    return (
      <div className="space-y-1.5">
        <div className="flex flex-wrap gap-1.5">
          {input('key', 'key（创建后不可改）', { readOnly: readOnlyKey })}
          {input('value_type', 'value_type（只读）', { readOnly: true })}
          <label className="flex flex-col gap-0.5 text-[10.5px] text-ink-faint">
            apply_on
            {select('apply_on', APPLY_ON_OPTIONS, 'launch')}
          </label>
          <label className="flex items-center gap-1 pt-4 text-[11px] text-ink-soft">
            <input
              type="checkbox"
              aria-label={`${section} ${text('key')} required`}
              checked={checkbox('required')}
              onChange={(event) => onChange({ required: event.target.checked })}
            />
            required
          </label>
        </div>
        <label className="block text-[10.5px] text-ink-faint">
          value（JSON）
          <textarea
            aria-label={`${section} ${text('key')} value`}
            value={valueText ?? compact(item.value)}
            onChange={(event) => onValueText(event.target.value)}
            rows={2}
            className="mono mt-0.5 w-full rounded border border-line-strong bg-paper px-1.5 py-1 text-[11.5px] text-ink outline-none focus:border-ink-faint"
          />
        </label>
        {valueError ? <p className="text-[11px] text-red-600">{valueError}</p> : null}
        <div className="flex flex-wrap gap-1.5">
          {input('evidence', '证据说明（必填）')}
          {input('selector_id', 'selector_id（可空）')}
          {input('assertion_id', 'assertion_id（可空）')}
        </div>
      </div>
    );
  }

  if (section === 'selectors') {
    return (
      <div className="space-y-1.5">
        <div className="flex flex-wrap gap-1.5">
          {input('id', 'id（创建后不可改）', { readOnly: readOnlyKey })}
          {input('component_id', 'component_id')}
          {input('selector', 'selector', { placeholder: '#target' })}
          <label className="flex flex-col gap-0.5 text-[10.5px] text-ink-faint">
            stability
            {select('stability', STABILITY_OPTIONS, 'stable')}
          </label>
          <label className="flex items-center gap-1 pt-4 text-[11px] text-ink-soft">
            <input
              type="checkbox"
              aria-label={`${section} ${text('id')} required`}
              checked={checkbox('required')}
              onChange={(event) => onChange({ required: event.target.checked })}
            />
            required
          </label>
        </div>
      </div>
    );
  }

  if (section === 'components') {
    return (
      <div className="space-y-1.5">
        <div className="flex flex-wrap gap-1.5">
          {input('id', 'id（创建后不可改）', { readOnly: readOnlyKey })}
          {input('name', 'name')}
          <label className="flex flex-col gap-0.5 text-[10.5px] text-ink-faint">
            role
            {select('role', ROLE_OPTIONS, 'other')}
          </label>
          <label className="flex items-center gap-1 pt-4 text-[11px] text-ink-soft">
            <input
              type="checkbox"
              aria-label={`${section} ${text('id')} runtime`}
              checked={checkbox('runtime')}
              onChange={(event) => onChange({ runtime: event.target.checked })}
            />
            runtime
          </label>
        </div>
        <div className="flex flex-wrap gap-1.5">{input('description', 'description（可空）')}</div>
      </div>
    );
  }

  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap gap-1.5">
        {input('key', 'key（创建后不可改）', { readOnly: readOnlyKey })}
        {input('label', 'label')}
        <label className="flex flex-col gap-0.5 text-[10.5px] text-ink-faint">
          render
          {select('render', RENDER_OPTIONS, 'static_label')}
        </label>
        {input('shown_in', 'shown_in')}
      </div>
      <label className="block text-[10.5px] text-ink-faint">
        value（JSON）
        <textarea
          aria-label={`${section} ${text('key')} value`}
          value={valueText ?? compact(item.value)}
          onChange={(event) => onValueText(event.target.value)}
          rows={2}
          className="mono mt-0.5 w-full rounded border border-line-strong bg-paper px-1.5 py-1 text-[11.5px] text-ink outline-none focus:border-ink-faint"
        />
      </label>
      {valueError ? <p className="text-[11px] text-red-600">{valueError}</p> : null}
      {input('note', 'note（可空）')}
    </div>
  );
}

interface ContractEditorDialogProps {
  open: boolean;
  projectId: number;
  /** 进入编辑前的基准版本；契约 patch 以它的契约为父。 */
  versionId: number | null;
  busy?: boolean;
  /** 上次提交时服务端返回的契约错误；按字段路径展示。 */
  error?: string | null;
  onClose: () => void;
  onApply: (patch: ContractPatch) => void;
  /** 测试或复用场景可注入读取器；默认走 studioApi。 */
  loadDetail?: (versionId: number, projectId: number) => Promise<VersionDetail>;
  loadRevisions?: (versionId: number, projectId: number) => Promise<ContractRevision[]>;
}

export function ContractEditorDialog({
  open,
  projectId,
  versionId,
  busy = false,
  error,
  onClose,
  onApply,
  loadDetail,
  loadRevisions,
}: ContractEditorDialogProps) {
  const [detail, setDetail] = useState<VersionDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [revisions, setRevisions] = useState<ContractRevision[]>([]);
  const [revisionsError, setRevisionsError] = useState<string | null>(null);
  const [section, setSection] = useState<ContractSection>('initial_state');
  const [original, setOriginal] = useState<Record<ContractSection, ContractItem[]>>({
    selectors: [],
    initial_state: [],
    display_samples: [],
    components: [],
  });
  const [draft, setDraft] = useState<Record<ContractSection, ContractItem[]>>({
    selectors: [],
    initial_state: [],
    display_samples: [],
    components: [],
  });
  const [valueTexts, setValueTexts] = useState<Record<string, string>>({});
  const [valueErrors, setValueErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || versionId == null) return;
    let cancelled = false;
    const load = loadDetail ?? ((id: number, pid: number) => studioApi.getVersion(id, pid));
    setLoading(true);
    setLoadError(null);
    setDetail(null);
    setRevisions([]);
    setRevisionsError(null);
    setSection('initial_state');
    setFormError(null);
    void load(versionId, projectId)
      .then((value) => {
        if (cancelled) return;
        setDetail(value);
        const contract: ContractSnapshot = value.contract ?? {};
        const next = {
          selectors: cloneItems(contract.selectors),
          initial_state: cloneItems(contract.initial_state),
          display_samples: cloneItems(contract.display_samples),
          components: cloneItems(contract.components),
        };
        setOriginal(next);
        setDraft({
          selectors: cloneItems(next.selectors),
          initial_state: cloneItems(next.initial_state),
          display_samples: cloneItems(next.display_samples),
          components: cloneItems(next.components),
        });
        const texts: Record<string, string> = {};
        for (const key of SECTION_ORDER) {
          for (const item of next[key]) {
            const identity = itemKey(key, item);
            texts[`${key}:${identity}`] = JSON.stringify(item.value ?? null, null, 2) ?? 'null';
          }
        }
        setValueTexts(texts);
        setValueErrors({});
      })
      .catch((failure) => { if (!cancelled) setLoadError(describeError(failure)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    const loadRevisionList =
      loadRevisions ?? ((id: number, pid: number) => studioApi.getContractRevisions(id, pid));
    void loadRevisionList(versionId, projectId)
      .then((value) => { if (!cancelled) setRevisions(value); })
      .catch((failure) => { if (!cancelled) setRevisionsError(describeError(failure)); });
    return () => { cancelled = true; };
  }, [open, versionId, projectId, loadDetail, loadRevisions]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  const changes = useMemo(() => {
    const operations: ContractPatchOperation[] = [];
    for (const key of SECTION_ORDER) {
      const before = new Map(original[key].map((item) => [itemKey(key, item), item]));
      const after = new Map(draft[key].map((item) => [itemKey(key, item), item]));
      for (const [identity, item] of after) {
        const previous = before.get(identity);
        if (!previous || JSON.stringify(previous) !== JSON.stringify(item)) {
          operations.push({ op: 'upsert', section: key, key: identity, value: item });
        }
      }
      for (const identity of before.keys()) {
        if (!after.has(identity)) operations.push({ op: 'remove', section: key, key: identity });
      }
    }
    return operations;
  }, [draft, original]);

  if (!open) return null;

  const contract = detail?.contract ?? null;
  const hasContract = Boolean(contract);

  const updateItem = (target: ContractSection, identity: string, patch: ContractItem) => {
    setDraft((previous) => ({
      ...previous,
      [target]: previous[target].map((item) =>
        itemKey(target, item) === identity ? { ...item, ...patch } : item
      ),
    }));
  };

  const updateValueText = (target: ContractSection, identity: string, text: string) => {
    const field = `${target}:${identity}`;
    setValueTexts((previous) => ({ ...previous, [field]: text }));
    try {
      const parsed = JSON.parse(text);
      setValueErrors((previous) => {
        const next = { ...previous };
        delete next[field];
        return next;
      });
      updateItem(target, identity, { value: parsed });
    } catch {
      setValueErrors((previous) => ({ ...previous, [field]: 'value 不是合法 JSON' }));
    }
  };

  const removeItem = (target: ContractSection, identity: string) => {
    setDraft((previous) => ({
      ...previous,
      [target]: previous[target].filter((item) => itemKey(target, item) !== identity),
    }));
  };

  const addItem = (target: ContractSection) => {
    const existing = new Set(draft[target].map((item) => itemKey(target, item)));
    let index = 1;
    const nextIdentity = (prefix: string) => {
      let candidate = `${prefix}_${index}`;
      while (existing.has(candidate)) {
        index += 1;
        candidate = `${prefix}_${index}`;
      }
      index += 1;
      return candidate;
    };
    const item: ContractItem =
      target === 'initial_state'
        ? {
            key: nextIdentity('state'),
            value: 0,
            value_type: 'int',
            apply_on: 'launch',
            source: 'user_explicit',
            evidence: '手动编辑修改',
            required: true,
          }
        : target === 'selectors'
        ? {
            id: nextIdentity('selector'),
            component_id: String(draft.components[0]?.id ?? ''),
            selector: '',
            stability: 'stable',
            required: true,
            source: 'user_explicit',
          }
        : target === 'components'
        ? {
            id: nextIdentity('component'),
            name: '新组件',
            role: 'other',
            runtime: true,
            source: 'user_explicit',
            description: '',
          }
        : {
            key: nextIdentity('sample'),
            label: '展示样例',
            value: '',
            runtime: false,
            render: 'static_label',
            shown_in: '手动编辑',
            source: 'user_explicit',
            note: '',
          };
    setDraft((previous) => ({ ...previous, [target]: [...previous[target], item] }));
    if ('value' in item) {
      const identity = itemKey(target, item);
      setValueTexts((previous) => ({
        ...previous,
        [`${target}:${identity}`]: JSON.stringify(item.value ?? null, null, 2) ?? 'null',
      }));
    }
  };

  const apply = () => {
    if (!changes.length) {
      setFormError('还没有任何契约改动。');
      return;
    }
    if (Object.keys(valueErrors).length) {
      setFormError('有 value 不是合法 JSON，请先修正再应用。');
      return;
    }
    const blank = draft.selectors.find((item) => !String(item.selector ?? '').trim());
    if (blank) {
      setFormError(`选择器 ${itemKey('selectors', blank) || '未命名'} 的 selector 不能为空。`);
      return;
    }
    const blankEvidence = draft.initial_state.find((item) => !String(item.evidence ?? '').trim());
    if (blankEvidence) {
      setFormError(`初始状态 ${itemKey('initial_state', blankEvidence)} 的证据说明不能为空。`);
      return;
    }
    setFormError(null);
    onApply({ operations: changes });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-3"
      onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-label="契约编辑"
        className="flex h-[min(720px,94vh)] w-full max-w-4xl flex-col overflow-hidden rounded-lg border border-line bg-canvas shadow-xl"
      >
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-3">
          <h2 className="text-[13px] font-semibold text-ink">契约编辑</h2>
          <span className="text-[11px] text-ink-faint">
            只允许选择器、初始状态、展示样例、组件四类字段
          </span>
          <button
            type="button"
            aria-label="关闭契约编辑"
            onClick={onClose}
            className="ml-auto flex h-7 w-7 items-center justify-center rounded-md text-ink-faint transition-colors hover:bg-paper hover:text-ink"
          >
            <X className="h-4 w-4" strokeWidth={1.8} />
          </button>
        </header>

        <div className="flex min-h-0 flex-1 flex-col md:flex-row">
          <div className="studio-scroll min-h-0 flex-1 overflow-auto p-3">
            {loading && (
              <div className="flex items-center gap-2 text-[12.5px] text-ink-soft">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> 正在读取契约…
              </div>
            )}
            {loadError && !loading && (
              <p className="rounded border border-red-200 bg-red-50 px-3 py-2 text-[12.5px] text-red-600">
                读取失败：{loadError}
              </p>
            )}
            {!loading && !loadError && detail && !hasContract && (
              <p className="rounded border border-line bg-paper px-3 py-2 text-[12.5px] text-ink-soft">
                该版本没有已保存的契约，无法编辑；请先生成带契约的版本后再手动编辑。
              </p>
            )}
            {!loading && !loadError && detail && hasContract && (
              <div className="space-y-3">
                <p className="text-[11.5px] leading-[1.6] text-ink-faint">
                  应用类型、不变量、事件与验收断言不在此处修改；应用后随本次手动编辑一起提交。
                  身份键（key / id）创建后不可改，需要改名请删除后新增。
                </p>
                {error ? (
                  <p className="rounded border border-red-200 bg-red-50 px-2.5 py-2 text-[11.5px] text-red-600">
                    {error}
                  </p>
                ) : null}
                <div role="tablist" aria-label="契约字段分组" className="flex flex-wrap gap-1">
                  {SECTION_ORDER.map((key) => (
                    <button
                      key={key}
                      type="button"
                      role="tab"
                      aria-selected={section === key}
                      onClick={() => setSection(key)}
                      className={`rounded-md border px-2 py-1 text-[11.5px] transition-colors ${
                        section === key
                          ? 'border-brand bg-brand-soft text-brand-ink'
                          : 'border-line bg-paper text-ink-soft hover:text-ink'
                      }`}
                    >
                      {contractSectionLabel(key)}（{draft[key].length}）
                    </button>
                  ))}
                </div>
                <p className="text-[11px] text-ink-faint">{SECTION_HINTS[section]}</p>
                <div className="space-y-2">
                  {draft[section].map((item) => {
                    const identity = itemKey(section, item);
                    const field = `${section}:${identity}`;
                    return (
                      <div key={`${section}-${identity}`} className="rounded border border-line bg-paper p-2">
                        <div className="mb-1 flex items-center gap-2">
                          <span className="mono text-[11px] text-ink-faint">{KEY_FIELDS[section]}</span>
                          <span className="mono min-w-0 flex-1 truncate text-[11.5px] text-ink">{identity || '未命名'}</span>
                          <button
                            type="button"
                            aria-label={`删除 ${contractSectionLabel(section)} ${identity}`}
                            onClick={() => removeItem(section, identity)}
                            className="inline-flex h-6 items-center gap-1 rounded border border-line px-1.5 text-[10.5px] text-ink-faint transition-colors hover:text-red-600"
                          >
                            <Trash2 className="h-3 w-3" strokeWidth={1.8} />
                            删除
                          </button>
                        </div>
                        <SectionFields
                          section={section}
                          item={item}
                          readOnlyKey={original[section].some((before) => itemKey(section, before) === identity)}
                          onChange={(patch) => updateItem(section, identity, patch)}
                          onValueText={(text) => updateValueText(section, identity, text)}
                          valueText={valueTexts[field]}
                          valueError={valueErrors[field]}
                        />
                      </div>
                    );
                  })}
                  {!draft[section].length ? (
                    <p className="text-[11.5px] text-ink-faint">这一类还没有条目。</p>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => addItem(section)}
                    className="inline-flex h-7 items-center gap-1 rounded-md border border-line bg-paper px-2 text-[11.5px] text-ink-soft transition-colors hover:text-ink"
                  >
                    <Plus className="h-3 w-3" strokeWidth={1.9} />
                    新增{contractSectionLabel(section)}
                  </button>
                </div>
                {formError ? <p className="text-[11.5px] text-red-600">{formError}</p> : null}
              </div>
            )}
          </div>

          <aside className="studio-scroll max-h-56 shrink-0 overflow-auto border-t border-line p-3 md:max-h-none md:w-[280px] md:border-l md:border-t-0">
            <p className="text-[11px] font-medium text-ink-faint">契约变更历史</p>
            {revisionsError ? (
              <p className="mt-1 text-[11px] text-red-600">读取失败：{revisionsError}</p>
            ) : revisions.length ? (
              <ul className="mt-1.5 space-y-1.5">
                {revisions.map((revision) => (
                  <li key={revision.id} className="rounded border border-line bg-paper px-2 py-1.5 text-[11px]">
                    <p className="mono text-ink-faint">
                      {formatDateTime(revision.created_at)} ·{' '}
                      {REVISION_SOURCE_LABELS[revision.source] ?? revision.source} ·{' '}
                      {REVISION_ACTOR_LABELS[revision.actor] ?? revision.actor}
                    </p>
                    <ul className="mt-1 space-y-0.5 text-ink-soft">
                      {revision.changes.map((change, index) => (
                        <li key={`${revision.id}-${index}`}>
                          {REVISION_OP_LABELS[change.op ?? ''] ?? change.op ?? '变更'}{' '}
                          {contractSectionLabel(change.section)} · {change.key ?? '未记录'}
                          {change.op === 'update' || change.op === 'upsert' ? (
                            <span className="block text-ink-faint">
                              {compact(change.before)} → {compact(change.after)}
                            </span>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-[11px] text-ink-faint">该版本还没有契约变更记录。</p>
            )}
          </aside>
        </div>

        <footer className="flex h-12 shrink-0 items-center gap-2 border-t border-line px-3">
          <span className="text-[11px] text-ink-faint">
            {changes.length ? `待提交 ${changes.length} 处契约改动` : '尚无契约改动'}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="ml-auto inline-flex h-8 items-center rounded-md border border-line px-3 text-[12px] text-ink-soft transition-colors hover:bg-paper"
          >
            取消
          </button>
          <button
            type="button"
            onClick={apply}
            disabled={busy || !hasContract || !changes.length}
            className="inline-flex h-8 items-center rounded-md bg-brand px-3 text-[12px] font-medium text-white transition-opacity disabled:opacity-40"
          >
            应用契约改动
          </button>
        </footer>
      </section>
    </div>
  );
}
