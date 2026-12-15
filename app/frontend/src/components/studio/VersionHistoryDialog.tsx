import { Loader2, RotateCcw, X } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import {
  describeError,
  studioApi,
  type FeatureEntry,
  type VersionDetail,
  type VersionSummary,
} from '@/lib/studio';

const CHANGE_KIND_LABELS: Record<string, string> = {
  initial: '初始生成',
  revision: '修改当前成品',
  feature: '新增功能',
  manual_edit: '手动编辑',
};

const GENERATION_LABELS: Record<string, string> = {
  full: '整份生成',
  outline_patch: 'Outline 增量补丁',
  section_patch: '分节替换',
  fallback: '回退整份生成',
};

const DIFF_REASON_LABELS: Record<string, string> = {
  no_previous_version: '这是第一个版本，没有可对比的上一版。',
  current_snapshot_missing: '当前版本没有已保存的功能快照，无法对比。',
  previous_snapshot_missing: '上一版没有已保存的功能快照，无法对比。',
};

const featureLabel = (entry: FeatureEntry) => entry.label || entry.key || '未命名功能';

function EntryList({ entries }: { entries: FeatureEntry[] }) {
  if (!entries.length) return <p className="text-[12px] text-ink-faint">无</p>;
  return (
    <div className="flex flex-wrap gap-1.5">
      {entries.map((entry, index) => (
        <span
          key={`${entry.key ?? entry.label ?? 'feature'}-${index}`}
          className="rounded border border-line bg-paper px-1.5 py-0.5 text-[11.5px] text-ink-soft"
        >
          {featureLabel(entry)}
        </span>
      ))}
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-[11px] font-medium text-ink-faint">{label}</dt>
      <dd className="mt-1 text-[12.5px] leading-[1.6] text-ink">{children}</dd>
    </div>
  );
}

interface VersionHistoryDialogProps {
  open: boolean;
  projectId: number;
  versions: VersionSummary[];
  activeVersion?: number | null;
  busy?: boolean;
  onClose: () => void;
  onRestore: (version: VersionSummary) => void;
  /** 测试或复用场景可注入读取器；默认走 studioApi。 */
  loadDetail?: (versionId: number, projectId: number) => Promise<VersionDetail>;
}

export function VersionHistoryDialog({
  open,
  projectId,
  versions,
  activeVersion,
  busy = false,
  onClose,
  onRestore,
  loadDetail,
}: VersionHistoryDialogProps) {
  const activeId = useMemo(
    () => versions.find((item) => item.version_no === activeVersion)?.id ?? versions[0]?.id ?? null,
    [versions, activeVersion]
  );
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<VersionDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setSelectedId(activeId);
    setDetail(null);
    setError(null);
  }, [open, activeId]);

  useEffect(() => {
    if (!open || selectedId == null) return;
    let cancelled = false;
    const load = loadDetail ?? ((id: number, pid: number) => studioApi.getVersion(id, pid));
    setLoading(true);
    setError(null);
    setDetail(null);
    void load(selectedId, projectId)
      .then((value) => { if (!cancelled) setDetail(value); })
      .catch((failure) => { if (!cancelled) setError(describeError(failure)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open, selectedId, projectId, loadDetail]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const snapshot = detail?.feature_snapshot ?? null;
  const snapshotMissing = detail?.feature_snapshot_status === 'missing' || !snapshot;
  const diff = detail?.feature_diff ?? null;
  const diffReason = detail?.feature_diff_reason ?? null;
  const isActive = detail != null && detail.version_no === activeVersion;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-3"
      onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-label="版本详情"
        className="flex h-[min(680px,92vh)] w-full max-w-4xl flex-col overflow-hidden rounded-lg border border-line bg-canvas shadow-xl"
      >
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-3">
          <h2 className="text-[13px] font-semibold text-ink">版本详情</h2>
          <span className="mono text-[11px] text-ink-faint">
            {versions.length} 个版本
          </span>
          <button
            type="button"
            aria-label="关闭版本详情"
            onClick={onClose}
            className="ml-auto flex h-7 w-7 items-center justify-center rounded-md text-ink-faint transition-colors hover:bg-paper hover:text-ink"
          >
            <X className="h-4 w-4" strokeWidth={1.8} />
          </button>
        </header>

        <div className="flex min-h-0 flex-1 flex-col md:flex-row">
          <nav aria-label="版本列表" className="studio-scroll max-h-40 shrink-0 overflow-auto border-b border-line md:max-h-none md:w-[180px] md:border-b-0 md:border-r">
            {versions.map((version) => (
              <button
                key={version.id}
                type="button"
                onClick={() => setSelectedId(version.id)}
                aria-current={version.id === selectedId ? 'true' : undefined}
                className={`block w-full border-b border-line/60 px-3 py-2 text-left transition-colors last:border-b-0 ${
                  version.id === selectedId ? 'bg-brand-soft text-brand-ink' : 'text-ink-soft hover:bg-paper'
                }`}
              >
                <span className="mono block text-[11.5px]">v{version.version_no}</span>
                <span className="mt-0.5 block truncate text-[11.5px]">
                  {version.label || '未命名版本'}
                  {version.version_no === activeVersion ? ' · 当前' : ''}
                </span>
              </button>
            ))}
          </nav>

          <div className="studio-scroll min-h-0 flex-1 overflow-auto p-4">
            {loading && (
              <div className="flex items-center gap-2 text-[12.5px] text-ink-soft">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> 正在读取版本详情…
              </div>
            )}
            {error && !loading && (
              <p className="rounded border border-red-200 bg-red-50 px-3 py-2 text-[12.5px] text-red-600">
                读取失败：{error}
              </p>
            )}
            {!loading && !error && detail && (
              <div className="space-y-4">
                <div>
                  <p className="text-[14px] font-semibold text-ink">
                    v{detail.version_no} · {detail.label || '未命名版本'}
                  </p>
                  <p className="mono mt-1 text-[11px] text-ink-faint">
                    {detail.created_at ? new Date(detail.created_at).toLocaleString('zh-CN') : '创建时间未记录'}
                  </p>
                </div>

                <dl className="grid gap-3 sm:grid-cols-2">
                  <Field label="变更类型">
                    {detail.change_kind ? (CHANGE_KIND_LABELS[detail.change_kind] ?? detail.change_kind) : '未记录（历史版本）'}
                  </Field>
                  <Field label="生成方式">
                    {detail.generation_mode ? (GENERATION_LABELS[detail.generation_mode] ?? detail.generation_mode) : '未记录（历史版本）'}
                  </Field>
                  <Field label="回退原因">
                    {detail.fallback_reason || '无'}
                  </Field>
                  <Field label="上一版">
                    {detail.previous_version
                      ? `v${detail.previous_version.version_no}${detail.previous_version.label ? ` · ${detail.previous_version.label}` : ''}`
                      : '无'}
                  </Field>
                </dl>

                <Field label="需求原文">
                  {detail.requirement || '该版本未关联变更单，未保存需求原文。'}
                </Field>
                <Field label="修改意见">
                  {detail.revision_note || '无'}
                </Field>
                <Field label="计划摘要">
                  {detail.plan_summary || '该版本未保存计划摘要。'}
                </Field>

                <Field label="Outline">
                  {detail.outline ? (
                    <div>
                      <p>标题：{detail.outline.title || '未命名'}</p>
                      <p className="mt-1 text-ink-soft">
                        区块：{detail.outline.sections.length
                          ? detail.outline.sections.map((section) => section.name).join('、')
                          : '无'}
                      </p>
                    </div>
                  ) : '该版本未保存 Outline。'}
                </Field>

                <Field label="功能快照">
                  {snapshotMissing ? (
                    <span className="text-ink-soft">该版本没有已保存的功能快照；不做补算。</span>
                  ) : (
                    <EntryList entries={snapshot?.features ?? []} />
                  )}
                </Field>

                <Field label="相对上一版的功能差异">
                  {diff ? (
                    <div className="space-y-2">
                      <div>
                        <p className="mb-1 text-[11px] text-ink-faint">新增</p>
                        <EntryList entries={diff.added} />
                      </div>
                      <div>
                        <p className="mb-1 text-[11px] text-ink-faint">移除</p>
                        <EntryList entries={diff.removed} />
                      </div>
                      <div>
                        <p className="mb-1 text-[11px] text-ink-faint">改名</p>
                        {diff.renamed.length ? (
                          <ul className="space-y-0.5 text-[12px] text-ink-soft">
                            {diff.renamed.map((item, index) => (
                              <li key={`${item.key ?? 'rename'}-${index}`}>
                                {item.from || '未命名'} → {item.to || '未命名'}
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <p className="text-[12px] text-ink-faint">无</p>
                        )}
                      </div>
                      <p className="text-[11.5px] text-ink-faint">
                        保留 {diff.kept_count} 项；对比基准 v{diff.previous_version_no}。
                      </p>
                    </div>
                  ) : (
                    <span className="text-ink-soft">
                      {diffReason ? (DIFF_REASON_LABELS[diffReason] ?? `无法对比：${diffReason}`) : '无差异数据。'}
                    </span>
                  )}
                </Field>
              </div>
            )}
          </div>
        </div>

        <footer className="flex h-12 shrink-0 items-center gap-2 border-t border-line px-3">
          {isActive ? (
            <span className="text-[11.5px] text-ink-faint">这已是当前版本</span>
          ) : (
            <span className="text-[11.5px] text-ink-faint">恢复会把该版本写回项目当前页。</span>
          )}
          <button
            type="button"
            disabled={!detail || loading || busy || isActive}
            onClick={() => {
              if (detail && !isActive) onRestore({
                id: detail.id,
                version_no: detail.version_no,
                label: detail.label,
                created_at: detail.created_at,
              });
            }}
            className="ml-auto inline-flex h-8 items-center gap-1.5 rounded-md bg-brand px-3 text-[12px] font-medium text-white transition-opacity disabled:opacity-40"
          >
            <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.9} />
            恢复此版本
          </button>
        </footer>
      </section>
    </div>
  );
}
