import { Loader2, RotateCcw, ShieldAlert, Trash2, X } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import {
  acceptanceFixHint,
  contractSectionLabel,
  describeError,
  studioApi,
  type AcceptanceRepair,
  type AcceptanceReport,
  type AcceptanceResultRecord,
  type ContractRevision,
  type DraftCommit,
  type FeatureEntry,
  type ManualEditSecurity,
  type VersionDetail,
  type VersionSummary,
} from '@/lib/studio';

const ACCEPTANCE_LABELS: Record<string, string> = {
  passed: '验收通过',
  failed: '验收失败',
  unverified: '未验收',
  not_applicable: '无可执行行为',
};

/** 验收结论的分类口径：失败阻断、未验证可确认、不适用。 */
const ACCEPTANCE_KIND_LABELS: Record<string, string> = {
  failed: '失败 · 阻断推进',
  unverified: '未验证 · 可确认一次',
  not_applicable: '不适用 · 不能在此推进',
};

const acceptanceTone = (status?: string | null) => {
  if (status === 'passed') return 'border-emerald-200 bg-emerald-50 text-emerald-700';
  if (status === 'failed') return 'border-red-200 bg-red-50 text-red-600';
  if (status === 'not_applicable') return 'border-line bg-paper text-ink-soft';
  return 'border-amber-200 bg-amber-50 text-amber-700';
};

const REPAIR_TARGET_LABELS: Record<string, string> = {
  style: '样式块',
  script: '脚本块',
  section: 'HTML 区块',
  page: '整页',
};

const REPAIR_STATUS_LABELS: Record<string, string> = {
  planned: '已计划',
  applied: '已应用',
  generation_failed: '补丁生成失败',
  invalid_patch: '补丁非法',
  apply_failed: '应用失败',
  no_preview: '预览不可用',
  passed: '复验通过',
  failed: '复验失败',
  unverified: '复验未执行',
  skipped: '未定向',
};

const repairTone = (status: string) => {
  if (status === 'passed') return 'text-emerald-600';
  if (status === 'failed') return 'text-red-600';
  return 'text-amber-700';
};

const formatDateTime = (raw?: string | null): string => {
  if (!raw) return '时间未记录';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return '时间未记录';
  return date.toLocaleString('zh-CN');
};

const MAINLINE_LABELS: Record<'main' | 'aside', string> = {
  main: '当前主线',
  aside: '旁支',
};

const evidenceText = (value: unknown): string => {
  if (value == null || value === '') return '未记录';
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
};

function AcceptanceRow({ result }: { result: AcceptanceResultRecord }) {
  return (
    <li className="rounded border border-line bg-paper px-2 py-1.5 text-[11.5px]">
      <div className="flex items-center gap-1.5">
        <span className={result.passed ? 'font-medium text-emerald-600' : 'font-medium text-red-600'}>
          {result.passed ? '通过' : '失败'}
        </span>
        <span className="mono text-ink">{result.assertion_id}</span>
        {result.primitive ? <span className="text-ink-faint">{result.primitive}</span> : null}
        {result.origin === 'regression' ? (
          <span className="text-ink-faint">回归</span>
        ) : null}
        {result.selector ? <span className="mono text-ink-faint">{result.selector}</span> : null}
      </div>
      {!result.passed ? (
        <>
          <p className="mt-1 text-ink-soft">
            期望 {evidenceText(result.expected)}；实际 {evidenceText(result.actual)}
            {result.error ? `；错误 ${result.error}` : ''}
          </p>
          <p className="mt-0.5 text-ink-faint">修正路径：{acceptanceFixHint(result)}</p>
        </>
      ) : null}
    </li>
  );
}

const SECURITY_SEVERITY_LABELS: Record<string, string> = {
  high: '高',
  medium: '中',
  low: '低',
};

function SecurityNotice({ security }: { security: ManualEditSecurity }) {
  const warnings = security.warnings ?? [];
  const mode = String(security.mode || 'warn');
  const blocked = security.blocked === true;
  const tone = blocked
    ? 'border-red-200 bg-red-50 text-red-600'
    : 'border-amber-200 bg-amber-50 text-amber-800';
  return (
    <div className={`rounded border px-2 py-1.5 text-[11.5px] ${tone}`}>
      <div className="flex flex-wrap items-center gap-1.5">
        <ShieldAlert className="h-3.5 w-3.5" strokeWidth={1.8} />
        <span className="font-medium">
          {blocked ? '安全扫描已阻断' : mode === 'block' ? '安全扫描（阻断开关已开启）' : '安全扫描提示（不阻断）'}
        </span>
        <span className="text-[11px] opacity-80">
          {warnings.length ? `提示 ${warnings.length} 项` : '未发现可疑内容'}
        </span>
        {Object.entries(security.counts ?? {}).map(([severity, count]) =>
          count ? (
            <span key={severity} className="text-[11px] opacity-80">
              {SECURITY_SEVERITY_LABELS[severity] ?? severity} {count}
            </span>
          ) : null
        )}
      </div>
      {warnings.length ? (
        <ul className="mt-1 space-y-0.5">
          {warnings.slice(0, 5).map((warning, index) => (
            <li key={`${warning.rule ?? 'finding'}-${index}`}>
              {warning.message || warning.rule || '未记录规则'}
              {warning.evidence ? (
                <span className="mono ml-1 text-[10.5px] opacity-70">{warning.evidence}</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {warnings.length > 5 ? (
        <p className="mt-0.5 text-[10.5px] opacity-70">其余 {warnings.length - 5} 项见版本审计。</p>
      ) : null}
    </div>
  );
}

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
  /** 只含已显式“存为版本”的 tag；草稿单独走 drafts。 */
  versions: VersionSummary[];
  /** 草稿分支上的提交；与版本列表分段展示，不共用编号。 */
  drafts?: DraftCommit[];
  /** 当前指针指向的版本行 id；用于标记“当前”和判断是否可恢复。 */
  currentVersionId?: number | null;
  busy?: boolean;
  onClose: () => void;
  onRestore: (version: VersionSummary) => void;
  /** 带风险发布成功后刷新项目与版本列表。 */
  onRiskPublished?: () => void;
  /** 把失败版本带入编辑器手动修复。 */
  onManualFix?: (detail: VersionDetail) => void;
  /** 测试或复用场景可注入读取器；默认走 studioApi。 */
  loadDetail?: (versionId: number, projectId: number) => Promise<VersionDetail>;
  /** 测试或复用场景可注入验收报告读取器。 */
  loadAcceptance?: (versionId: number, projectId: number) => Promise<AcceptanceReport[]>;
  /** Phase 20：测试或复用场景可注入定向修复审计读取器。 */
  loadRepairs?: (versionId: number, projectId: number) => Promise<AcceptanceRepair[]>;
  /** N2：契约变更历史读取器；只有版本确有契约时才读取。 */
  loadContractRevisions?: (versionId: number, projectId: number) => Promise<ContractRevision[]>;
  /** 未验证确认推进成功后刷新项目与版本列表。 */
  onUnverifiedConfirmed?: () => void;
  /** Phase 20：显式删除失败回归断言并重新提交验收（需二次确认）。 */
  onRemoveRegressionAssertions?: (detail: VersionDetail, assertionIds: string[]) => Promise<void> | void;
}

export function VersionHistoryDialog({
  open,
  projectId,
  versions,
  drafts = [],
  currentVersionId,
  busy = false,
  onClose,
  onRestore,
  onRiskPublished,
  onManualFix,
  loadDetail,
  loadAcceptance,
  loadRepairs,
  loadContractRevisions,
  onUnverifiedConfirmed,
  onRemoveRegressionAssertions,
}: VersionHistoryDialogProps) {
  const activeId = useMemo(
    () => currentVersionId ?? versions[0]?.id ?? null,
    [versions, currentVersionId]
  );
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<VersionDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reports, setReports] = useState<AcceptanceReport[]>([]);
  const [repairs, setRepairs] = useState<AcceptanceRepair[]>([]);
  const [reportsError, setReportsError] = useState<string | null>(null);
  const [repairsError, setRepairsError] = useState<string | null>(null);
  const [decisionBusy, setDecisionBusy] = useState(false);
  const [decisionError, setDecisionError] = useState<string | null>(null);
  const [pendingRemovalIds, setPendingRemovalIds] = useState<string[] | null>(null);
  const [removalBusy, setRemovalBusy] = useState(false);
  const [removalError, setRemovalError] = useState<string | null>(null);
  const [contractRevisions, setContractRevisions] = useState<ContractRevision[]>([]);
  const [contractRevisionsError, setContractRevisionsError] = useState<string | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [decisionTick, setDecisionTick] = useState(0);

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
    if (!open || selectedId == null) return;
    let cancelled = false;
    setReports([]);
    setRepairs([]);
    setReportsError(null);
    setRepairsError(null);
    setDecisionError(null);
    setPendingRemovalIds(null);
    setRemovalError(null);
    setConfirmError(null);

    // 生产环境一次读取报告与定向修复审计；测试可分别注入读取器。
    if (!loadAcceptance && !loadRepairs) {
      void studioApi
        .getAcceptanceReports(projectId, selectedId)
        .then((value) => {
          if (cancelled) return;
          setReports(value.reports);
          setRepairs(value.repairs ?? []);
        })
        .catch((failure) => {
          if (!cancelled) setReportsError(describeError(failure));
        });
      return () => { cancelled = true; };
    }
    if (loadAcceptance) {
      void loadAcceptance(selectedId, projectId)
        .then((value) => { if (!cancelled) setReports(value); })
        .catch((failure) => { if (!cancelled) setReportsError(describeError(failure)); });
    }
    if (loadRepairs) {
      void loadRepairs(selectedId, projectId)
        .then((value) => { if (!cancelled) setRepairs(value); })
        .catch((failure) => { if (!cancelled) setRepairsError(describeError(failure)); });
    }
    return () => { cancelled = true; };
  }, [open, selectedId, projectId, loadAcceptance, loadRepairs, decisionTick]);

  // 契约变更历史只在版本确有契约时读取；旧版本没有契约就没有审计可查。
  useEffect(() => {
    const hasContract = detail?.contract_status === 'stored' || Boolean(detail?.contract);
    if (!open || selectedId == null || !hasContract) {
      setContractRevisions([]);
      setContractRevisionsError(null);
      return;
    }
    let cancelled = false;
    const load =
      loadContractRevisions ??
      ((id: number, pid: number) => studioApi.getContractRevisions(id, pid));
    setContractRevisionsError(null);
    void load(selectedId, projectId)
      .then((value) => { if (!cancelled) setContractRevisions(value); })
      .catch((failure) => { if (!cancelled) setContractRevisionsError(describeError(failure)); });
    return () => { cancelled = true; };
  }, [open, selectedId, projectId, detail?.contract, detail?.contract_status, loadContractRevisions]);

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
  const isActive = detail != null && detail.id === currentVersionId;
  const latestReport = reports[0] ?? null;
  const failedRegressionIds = latestReport
    ? Array.from(
        new Set(
          latestReport.results
            .filter((result) => !result.passed && result.origin === 'regression')
            .map((result) => result.assertion_id)
            .filter(Boolean)
        )
      )
    : [];

  const confirmRemoveRegression = () => {
    if (!detail || !pendingRemovalIds?.length || !onRemoveRegressionAssertions || removalBusy) return;
    setRemovalBusy(true);
    setRemovalError(null);
    void Promise.resolve(onRemoveRegressionAssertions(detail, pendingRemovalIds))
      .then(() => { setPendingRemovalIds(null); })
      .catch((failure) => { setRemovalError(describeError(failure)); })
      .finally(() => { setRemovalBusy(false); });
  };

  const riskPublish = () => {
    if (!detail || !latestReport || decisionBusy) return;
    const confirmText =
      '该版本未通过行为验收。带风险发布只会把项目当前版本切到它，并写入审计记录。确认继续？';
    if (typeof window === 'undefined' || typeof window.confirm !== 'function') return;
    if (!window.confirm(confirmText)) return;
    setDecisionBusy(true);
    setDecisionError(null);
    void studioApi
      .acceptanceDecision(projectId, detail.id, {
        action: 'risk_publish',
        confirm: true,
        reason: '版本详情中确认带风险发布',
        report_id: latestReport.id,
      })
      .then(() => { onRiskPublished?.(); })
      .catch((failure) => { setDecisionError(describeError(failure)); })
      .finally(() => { setDecisionBusy(false); });
  };

  const keepVersion = () => {
    if (!detail || decisionBusy) return;
    setDecisionBusy(true);
    setDecisionError(null);
    void studioApi
      .acceptanceDecision(projectId, detail.id, {
        action: 'keep',
        reason: '版本详情中保留原版本',
        report_id: latestReport?.id,
      })
      .then(() => { onClose(); })
      .catch((failure) => { setDecisionError(describeError(failure)); })
      .finally(() => { setDecisionBusy(false); });
  };

  // N2：手动编辑继承断言未通过时，确认一次才推进指针；不等于验收通过。
  const confirmUnverified = () => {
    if (!detail || confirmBusy || latestReport?.status !== 'unverified') return;
    setConfirmBusy(true);
    setConfirmError(null);
    void studioApi
      .confirmUnverified(projectId, detail.id, {
        confirm: true,
        reason: '版本详情中确认继承断言未通过，推进当前指针',
      })
      .then(() => {
        setDecisionTick((tick) => tick + 1);
        onUnverifiedConfirmed?.();
      })
      .catch((failure) => { setConfirmError(describeError(failure)); })
      .finally(() => { setConfirmBusy(false); });
  };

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
            {versions.length} 个版本 · {drafts.length} 份草稿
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
          <nav aria-label="版本与草稿列表" className="studio-scroll max-h-48 shrink-0 overflow-auto border-b border-line md:max-h-none md:w-[200px] md:border-b-0 md:border-r">
            <section aria-label="版本列表">
              <p className="sticky top-0 border-b border-line/60 bg-canvas px-3 py-1.5 text-[10.5px] font-medium text-ink-faint">
                版本（{versions.length}）
              </p>
              {versions.length ? versions.map((version) => (
                <button
                  key={version.id}
                  type="button"
                  onClick={() => setSelectedId(version.id)}
                  aria-current={version.id === selectedId ? 'true' : undefined}
                  className={`block w-full border-b border-line/60 px-3 py-2 text-left transition-colors last:border-b-0 ${
                    version.id === selectedId ? 'bg-brand-soft text-brand-ink' : 'text-ink-soft hover:bg-paper'
                  }`}
                >
                  <span className="flex items-center gap-1.5">
                    <span className="mono text-[11.5px] font-medium">{version.tag ?? '未存为版本'}</span>
                    {version.id === currentVersionId ? (
                      <span className="rounded bg-brand-soft px-1 text-[10px] text-brand-ink">当前</span>
                    ) : null}
                    <span className={`rounded border px-1 text-[10px] ${version.on_mainline === false ? 'border-amber-200 bg-amber-50 text-amber-700' : 'border-line text-ink-faint'}`}>
                      {version.on_mainline === false ? MAINLINE_LABELS.aside : MAINLINE_LABELS.main}
                    </span>
                  </span>
                  <span className="mt-0.5 block truncate text-[11.5px]">
                    {version.label || '未命名版本'}
                    {version.change_kind ? ` · ${CHANGE_KIND_LABELS[version.change_kind] ?? version.change_kind}` : ''}
                  </span>
                  <span className="mono mt-0.5 block truncate text-[10.5px] text-ink-faint">
                    {formatDateTime(version.created_at)} ·{' '}
                    {version.acceptance_status ? (ACCEPTANCE_LABELS[version.acceptance_status] ?? version.acceptance_status) : '未验收'}
                  </span>
                </button>
              )) : (
                <p className="px-3 py-2 text-[11.5px] text-ink-faint">还没有存为版本的记录。</p>
              )}
            </section>
            <section aria-label="草稿列表" className="border-t border-line">
              <p className="sticky top-0 border-b border-line/60 bg-canvas px-3 py-1.5 text-[10.5px] font-medium text-ink-faint">
                草稿（{drafts.length}）
              </p>
              <p className="px-3 pt-1.5 text-[10.5px] leading-[1.5] text-ink-faint">
                每次生成或编辑提交留在这里，不占版本号。
              </p>
              {drafts.length ? drafts.map((draft) => (
                <div key={draft.sha} className="border-b border-line/60 px-3 py-1.5 last:border-b-0">
                  <span className="mono block truncate text-[11.5px] text-ink-soft">{draft.sha.slice(0, 7)}</span>
                  <span className="mono mt-0.5 block truncate text-[10.5px] text-ink-faint">
                    {formatDateTime(draft.committed_at)} · {draft.on_mainline ? '当前主线' : '旁支'}
                  </span>
                </div>
              )) : (
                <p className="px-3 py-2 text-[11.5px] text-ink-faint">还没有草稿提交。</p>
              )}
            </section>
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
                    {detail.tag ?? '草稿'} · {detail.label || '未命名版本'}
                  </p>
                  <p className="mono mt-1 text-[11px] text-ink-faint">
                    {formatDateTime(detail.created_at)}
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
                      ? `${detail.previous_version.tag ?? '草稿'}${detail.previous_version.label ? ` · ${detail.previous_version.label}` : ''}`
                      : '无'}
                  </Field>
                  <Field label="位置">
                    {detail.on_mainline === false ? '旁支（不在当前主线上，仍可恢复）' : '当前主线'}
                  </Field>
                  <Field label="验收状态">
                    {detail.acceptance_status
                      ? (ACCEPTANCE_LABELS[detail.acceptance_status] ?? detail.acceptance_status)
                      : '未验收'}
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
                        保留 {diff.kept_count} 项；对比基准 {diff.previous_version_tag ?? '草稿'}。
                      </p>
                    </div>
                  ) : (
                    <span className="text-ink-soft">
                      {diffReason ? (DIFF_REASON_LABELS[diffReason] ?? `无法对比：${diffReason}`) : '无差异数据。'}
                    </span>
                  )}
                </Field>

                <Field label="行为验收">
                  {reportsError ? (
                    <span className="text-red-600">读取失败：{reportsError}</span>
                  ) : !latestReport ? (
                    <span className="text-ink-soft">该版本没有验收报告（验收未启用或历史版本）。</span>
                  ) : (
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className={`rounded border px-1.5 py-0.5 text-[11px] ${acceptanceTone(latestReport.status)}`}>
                          {ACCEPTANCE_LABELS[latestReport.status] ?? latestReport.status}
                        </span>
                        <span className={`rounded border px-1.5 py-0.5 text-[11px] ${acceptanceTone(latestReport.status)}`}>
                          {ACCEPTANCE_KIND_LABELS[latestReport.status] ?? latestReport.status}
                        </span>
                        <span className="text-[11px] text-ink-faint">
                          第 {latestReport.attempt} 次
                          {latestReport.retry_of_report_id
                            ? `（重试自报告 #${latestReport.retry_of_report_id}）`
                            : ''}
                        </span>
                        <span className="text-[11px] text-ink-faint">
                          执行器 {latestReport.runner || '未记录'} · {latestReport.duration_ms ?? 0}ms
                        </span>
                      </div>
                      {latestReport.status === 'failed' ? (
                        <p className="text-[11.5px] leading-[1.6] text-ink-soft">
                          新增断言失败会阻断推进；该版本作为草稿保留，不提供确认入口。
                          可按下面的修正路径就地改源码，或按需修改契约后重新提交。
                        </p>
                      ) : latestReport.status === 'unverified' ? (
                        <p className="text-[11.5px] leading-[1.6] text-ink-soft">
                          未验证表示这次验收没有拿到通过结论（例如继承断言回归或验收环境不可用）。
                          确认一次只代表你接受该结果并推进项目当前指针，会写入决策审计；
                          不会标记为验收通过，也不会自动存为版本。
                        </p>
                      ) : latestReport.status === 'not_applicable' ? (
                        <p className="text-[11.5px] leading-[1.6] text-ink-soft">
                          不适用表示本次没有可执行的行为断言，不能在这里确认推进；
                          如需带风险保存，请在手动编辑提交时显式确认。
                        </p>
                      ) : null}
                      {latestReport.results.length ? (
                        <ul className="space-y-1">
                          {latestReport.results.map((result, index) => (
                            <AcceptanceRow
                              key={`${result.assertion_id}-${index}`}
                              result={result}
                            />
                          ))}
                        </ul>
                      ) : (
                        <p className="text-[11.5px] text-ink-soft">
                          本次没有执行断言（没有可执行行为或验收环境不可用）。
                        </p>
                      )}
                      {latestReport.deleted_assertions.length ? (
                        <p className="text-[11.5px] text-ink-soft">
                          已确认删除回归断言：
                          {latestReport.deleted_assertions.map((item) => item.id).join('、')}
                        </p>
                      ) : null}
                      {reports.length > 1 ? (
                        <p className="text-[11px] text-ink-faint">
                          共 {reports.length} 份报告，上面展示最近一次。
                        </p>
                      ) : null}
                      {repairsError ? (
                        <p className="text-[11px] text-red-600">修复记录读取失败：{repairsError}</p>
                      ) : null}
                      {repairs.length ? (
                        <div className="space-y-1 pt-1">
                          <p className="text-[11px] font-medium text-ink-faint">定向修复尝试</p>
                          <ul className="space-y-1">
                            {repairs.map((item) => (
                              <li
                                key={item.id}
                                className="rounded border border-line bg-paper px-2 py-1 text-[11px]"
                              >
                                <span className="mono text-ink">
                                  第 {item.round} 轮 · {REPAIR_TARGET_LABELS[item.target] ?? item.target}
                                </span>
                                <span className={`ml-1.5 font-medium ${repairTone(item.status)}`}>
                                  {REPAIR_STATUS_LABELS[item.status] ?? item.status}
                                </span>
                                {item.reason ? (
                                  <span className="ml-1.5 text-ink-faint">原因 {item.reason}</span>
                                ) : null}
                                {item.result_report_id ? (
                                  <span className="ml-1.5 text-ink-faint">
                                    报告 #{item.result_report_id}
                                  </span>
                                ) : null}
                                {item.plan?.failed_assertion_ids?.length ? (
                                  <span className="ml-1.5 text-ink-faint">
                                    失败断言 {item.plan.failed_assertion_ids.join('、')}
                                  </span>
                                ) : null}
                                {item.plan?.section_key ? (
                                  <span className="ml-1.5 text-ink-faint">
                                    区块 {item.plan.section_key}
                                  </span>
                                ) : null}
                                {item.plan?.block_index != null ? (
                                  <span className="ml-1.5 text-ink-faint">
                                    块索引 {item.plan.block_index}
                                  </span>
                                ) : null}
                                {item.plan?.reason ? (
                                  <p className="mt-0.5 text-ink-faint">计划原因 {item.plan.reason}</p>
                                ) : null}
                                {item.plan?.allowed_scope ? (
                                  <p className="mt-0.5 text-ink-faint">允许范围 {item.plan.allowed_scope}</p>
                                ) : null}
                                {item.plan?.failed_evidence?.length ? (
                                  <ul className="mt-1 space-y-0.5 text-ink-soft">
                                    {item.plan.failed_evidence.map((evidence, index) => (
                                      <li key={`${item.id}-evidence-${index}`}>
                                        {evidence.id || '未记录'} · {evidence.selector || '无选择器'}：
                                        期望 {evidenceText(evidence.expected)}；实际 {evidenceText(evidence.actual)}
                                        {evidence.error ? `；错误 ${evidence.error}` : ''}
                                      </li>
                                    ))}
                                  </ul>
                                ) : null}
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                      {latestReport.status === 'unverified' && detail?.change_kind === 'manual_edit' ? (
                        <div className="rounded border border-amber-300 bg-amber-50 px-2 py-2 text-[11.5px] text-amber-800">
                          <p className="leading-[1.6]">
                            确认一次只代表你接受这些继承断言未通过的结果，并推进项目当前指针、
                            写入决策审计；不会把结果标为验收通过，也不会自动存为版本。
                          </p>
                          <button
                            type="button"
                            disabled={confirmBusy}
                            onClick={confirmUnverified}
                            className="mt-1.5 inline-flex h-7 items-center rounded-md bg-amber-600 px-2 text-[11.5px] font-medium text-white disabled:opacity-40"
                          >
                            {confirmBusy ? '正在确认…' : '确认一次并推进'}
                          </button>
                          {confirmError ? (
                            <p className="mt-1 text-red-600">{confirmError}</p>
                          ) : null}
                        </div>
                      ) : null}
                      {latestReport.status === 'failed' ? (
                        <div className="flex flex-wrap items-center gap-2 pt-1">
                          {failedRegressionIds.length && onRemoveRegressionAssertions ? (
                            <button
                              type="button"
                              disabled={decisionBusy || removalBusy}
                              onClick={() => setPendingRemovalIds(failedRegressionIds)}
                              className="inline-flex h-7 items-center gap-1 rounded-md border border-amber-300 bg-amber-50 px-2 text-[11.5px] text-amber-700 transition-colors hover:bg-amber-100 disabled:opacity-40"
                            >
                              <Trash2 className="h-3 w-3" strokeWidth={1.8} />
                              删除失败的回归断言
                            </button>
                          ) : null}
                          <button
                            type="button"
                            disabled={decisionBusy}
                            onClick={keepVersion}
                            className="inline-flex h-7 items-center rounded-md border border-line px-2 text-[11.5px] text-ink-soft transition-colors hover:bg-paper disabled:opacity-40"
                          >
                            保留原版本
                          </button>
                          {onManualFix ? (
                            <button
                              type="button"
                              disabled={decisionBusy || !detail}
                              onClick={() => { if (detail) onManualFix(detail); }}
                              className="inline-flex h-7 items-center rounded-md border border-line px-2 text-[11.5px] text-ink-soft transition-colors hover:bg-paper disabled:opacity-40"
                            >
                              手动修复
                            </button>
                          ) : null}
                          <button
                            type="button"
                            disabled={decisionBusy || !onRiskPublished}
                            onClick={riskPublish}
                            className="inline-flex h-7 items-center rounded-md border border-amber-300 bg-amber-50 px-2 text-[11.5px] text-amber-700 transition-colors hover:bg-amber-100 disabled:opacity-40"
                          >
                            带风险发布
                          </button>
                        </div>
                      ) : null}
                      {decisionError ? (
                        <p className="text-[11.5px] text-red-600">{decisionError}</p>
                      ) : null}
                      {pendingRemovalIds?.length ? (
                        <div className="rounded border border-amber-300 bg-amber-50 px-2 py-2 text-[11.5px] text-amber-800">
                          <p>
                            即将从本次回归集删除：{pendingRemovalIds.join('、')}。
                            仅当本次需求确实改变了这些行为时才继续；删除会写入验收报告。
                          </p>
                          <div className="mt-1.5 flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              disabled={removalBusy}
                              onClick={() => setPendingRemovalIds(null)}
                              className="inline-flex h-7 items-center rounded-md border border-amber-300 bg-white px-2 text-[11.5px] text-amber-700 disabled:opacity-40"
                            >
                              取消
                            </button>
                            <button
                              type="button"
                              disabled={removalBusy}
                              onClick={confirmRemoveRegression}
                              className="inline-flex h-7 items-center rounded-md bg-amber-600 px-2 text-[11.5px] font-medium text-white disabled:opacity-40"
                            >
                              {removalBusy ? '正在重新验收…' : '确认删除并重新验收'}
                            </button>
                          </div>
                          {removalError ? (
                            <p className="mt-1 text-red-600">{removalError}</p>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  )}
                </Field>

                <Field label="安全扫描">
                  {detail.manual_edit_security ? (
                    <SecurityNotice security={detail.manual_edit_security} />
                  ) : (
                    <span className="text-ink-soft">该版本没有手动编辑安全扫描记录（生成版本或历史版本）。</span>
                  )}
                </Field>

                <Field label="契约变更历史">
                  {contractRevisionsError ? (
                    <span className="text-red-600">读取失败：{contractRevisionsError}</span>
                  ) : contractRevisions.length ? (
                    <ul className="space-y-1">
                      {contractRevisions.map((revision) => (
                        <li key={revision.id} className="rounded border border-line bg-paper px-2 py-1.5 text-[11.5px]">
                          <p className="mono text-ink-faint">
                            {formatDateTime(revision.created_at)} ·{' '}
                            {revision.source === 'manual_edit' ? '手动编辑' : revision.source === 'generation' ? '生成' : revision.source} ·{' '}
                            {revision.actor === 'user' ? '用户' : revision.actor === 'generator' ? '生成器' : revision.actor}
                          </p>
                          <ul className="mt-0.5 space-y-0.5 text-ink-soft">
                            {revision.changes.map((change, index) => (
                              <li key={`${revision.id}-${index}`}>
                                {change.op === 'add' ? '新增' : change.op === 'remove' ? '删除' : change.op === 'upsert' ? '写入' : '修改'}{' '}
                                {contractSectionLabel(change.section)} · {change.key ?? '未记录'}
                                {change.op !== 'remove' && change.op !== 'add' ? (
                                  <span className="block break-all text-[10.5px] text-ink-faint">
                                    {evidenceText(change.before)} → {evidenceText(change.after)}
                                  </span>
                                ) : null}
                              </li>
                            ))}
                          </ul>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <span className="text-ink-soft">该版本没有契约变更记录。</span>
                  )}
                </Field>

                <details className="rounded border border-line bg-paper px-3 py-2">
                  <summary className="cursor-pointer text-[11.5px] font-medium text-ink-faint">
                    技术信息（仅排查用）
                  </summary>
                  <dl className="mt-2 grid gap-1.5 text-[11.5px] text-ink-soft">
                    <div className="flex gap-2">
                      <dt className="shrink-0 text-ink-faint">版本标识</dt>
                      <dd className="mono">{detail.tag ?? '无（草稿，尚未存为版本）'}</dd>
                    </div>
                    <div className="flex gap-2">
                      <dt className="shrink-0 text-ink-faint">内部行号（仅内部排序，仅供排查）</dt>
                      <dd className="mono">{detail.internal_version_no ?? '未记录'}</dd>
                    </div>
                    <div className="flex gap-2">
                      <dt className="shrink-0 text-ink-faint">版本记录 id</dt>
                      <dd className="mono">{detail.id}</dd>
                    </div>
                  </dl>
                </details>
              </div>
            )}
          </div>
        </div>

        <footer className="flex h-12 shrink-0 items-center gap-2 border-t border-line px-3">
          {isActive ? (
            <span className="text-[11.5px] text-ink-faint">这已是当前内容</span>
          ) : (
            <span className="text-[11.5px] text-ink-faint">
              恢复只切换项目内容与指针，并记录恢复前的指针；之后可再恢复回去。
            </span>
          )}
          <button
            type="button"
            disabled={!detail || loading || busy || isActive}
            onClick={() => {
              if (detail && !isActive) onRestore({
                id: detail.id,
                internal_version_no: detail.internal_version_no,
                label: detail.label,
                created_at: detail.created_at,
                acceptance_status: detail.acceptance_status,
                tag: detail.tag,
                change_kind: detail.change_kind,
                on_mainline: detail.on_mainline,
              });
            }}
            className="ml-auto inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md bg-brand px-3 text-[12px] font-medium text-white transition-opacity disabled:opacity-40"
          >
            <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.9} />
            恢复此版本
          </button>
        </footer>
      </section>
    </div>
  );
}
