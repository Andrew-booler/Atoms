import { AlertTriangle, FileCog, PencilLine, X } from 'lucide-react';
import {
  acceptanceFixHint,
  type AcceptanceFailure,
} from '@/lib/studio';

const REASON_LABELS: Record<string, string> = {
  assertion_failed: '本次改动触发了行为断言失败',
  manual_edit_regression_failed: '继承自父版本的行为断言未通过',
  assertions_not_applicable: '契约声明的选择器在页面上找不到',
  not_applicable: '本次没有可执行的行为断言',
  preview_unavailable: '预览或验收环境不可用',
  playwright_not_installed: '验收执行器未安装，无法执行行为断言',
  runner_unavailable: '验收执行器不可用',
  assertion_removal: '本次改动会删除父版本已验收的回归断言',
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

interface AcceptanceFailurePanelProps {
  failure: AcceptanceFailure;
  onDismiss: () => void;
  /** 回到源码编辑器就地修正。 */
  onEdit?: () => void;
  /** 打开契约编辑，修改期望或选择器。 */
  onOpenContract?: () => void;
  /** 未验证时的一次确认入口（只有 confirmable 为 true 才显示）。 */
  onConfirm?: () => void;
  confirming?: boolean;
  confirmError?: string | null;
  /** 打开版本详情；未验证/失败现场都可作为补充排查入口。 */
  onOpenVersions?: () => void;
}

/**
 * 失败现场：断言、期望与实际、修正路径。
 * 新增断言失败（failed）不给确认入口；未验证确认前说明含义，确认只推进指针。
 */
export function AcceptanceFailurePanel({
  failure,
  onDismiss,
  onEdit,
  onOpenContract,
  onConfirm,
  confirming = false,
  confirmError,
  onOpenVersions,
}: AcceptanceFailurePanelProps) {
  const failed = failure.status === 'failed';
  const unverified = failure.status === 'unverified';
  const tone = failed
    ? 'border-red-200 bg-red-50'
    : unverified
    ? 'border-amber-200 bg-amber-50'
    : 'border-line bg-paper';
  const titleTone = failed ? 'text-red-700' : unverified ? 'text-amber-800' : 'text-ink';
  const title = failed
    ? '失败阻断：行为验收未通过'
    : unverified
    ? '未验证：可确认一次后推进'
    : '不适用：本次没有可执行行为';
  const canConfirm = unverified && failure.confirmable && Boolean(onConfirm);

  return (
    <section aria-label="验收失败现场" className={`border-t px-4 py-2 ${tone}`}>
      <div className="mx-auto w-full max-w-[720px] space-y-1.5">
        <div className="flex items-center gap-1.5">
          <AlertTriangle className={`h-3.5 w-3.5 ${titleTone}`} strokeWidth={1.9} />
          <h3 className={`text-[12px] font-semibold ${titleTone}`}>{title}</h3>
          <button
            type="button"
            aria-label="关闭验收失败现场"
            onClick={onDismiss}
            className="ml-auto flex h-6 w-6 items-center justify-center rounded text-ink-faint hover:bg-white/60 hover:text-ink"
          >
            <X className="h-3.5 w-3.5" strokeWidth={1.8} />
          </button>
        </div>
        <p className="text-[11.5px] leading-[1.6] text-ink-soft">
          {REASON_LABELS[failure.reason ?? ''] ?? (failure.reason ? `原因 ${failure.reason}` : '验收未通过')}
          。版本已作为草稿保留，项目当前指针未推进。
          {failed ? '新增断言失败不提供确认入口，请修正后重新提交。' : ''}
          {unverified ? '确认只表示接受结果并推进指针，不代表验收通过。' : ''}
          {failure.attempts && failure.attempts > 1 ? `（已尝试 ${failure.attempts} 次）` : ''}
        </p>
        {failure.failed.length ? (
          <ul className="space-y-1">
            {failure.failed.map((item) => (
              <li key={item.id} className="rounded border border-line bg-white/70 px-2 py-1.5 text-[11.5px]">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="mono font-medium text-ink">{item.id}</span>
                  {item.primitive ? <span className="text-ink-faint">{item.primitive}</span> : null}
                  <span className="text-ink-faint">{item.origin === 'regression' ? '回归' : '新增'}</span>
                  {item.selector ? <span className="mono text-ink-faint">{item.selector}</span> : null}
                </div>
                <p className="mt-0.5 text-ink-soft">
                  期望 {evidenceText(item.expected)}；实际 {evidenceText(item.actual)}
                  {item.error ? `；错误 ${item.error}` : ''}
                </p>
                <p className="mt-0.5 text-ink-faint">
                  修正路径：{acceptanceFixHint(item, failure.missingSelectors)}
                </p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[11.5px] text-ink-soft">本次没有逐条失败证据（可能未执行断言）。</p>
        )}
        {failure.missingSelectors.length ? (
          <p className="text-[11.5px] text-ink-soft">
            契约声明但页面缺失的选择器：{failure.missingSelectors.join('、')}。
          </p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          {onEdit ? (
            <button
              type="button"
              onClick={onEdit}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-line bg-white px-2 text-[11.5px] text-ink-soft transition-colors hover:text-ink"
            >
              <PencilLine className="h-3 w-3" strokeWidth={1.8} />
              回到编辑修正
            </button>
          ) : null}
          {onOpenContract ? (
            <button
              type="button"
              onClick={onOpenContract}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-line bg-white px-2 text-[11.5px] text-ink-soft transition-colors hover:text-ink"
            >
              <FileCog className="h-3 w-3" strokeWidth={1.8} />
              修改契约
            </button>
          ) : null}
          {unverified && onOpenVersions ? (
            <button
              type="button"
              onClick={onOpenVersions}
              className="inline-flex h-7 items-center rounded-md border border-amber-300 bg-white px-2 text-[11.5px] text-amber-800 transition-colors hover:bg-amber-100"
            >
              查看版本详情
            </button>
          ) : null}
          {canConfirm ? (
            <button
              type="button"
              disabled={confirming}
              onClick={onConfirm}
              className="inline-flex h-7 items-center rounded-md bg-amber-600 px-2 text-[11.5px] font-medium text-white transition-opacity disabled:opacity-40"
            >
              {confirming ? '正在确认…' : '确认一次并推进'}
            </button>
          ) : null}
        </div>
        {canConfirm ? (
          <p className="text-[11px] leading-[1.6] text-amber-800">
            确认只代表你接受这些继承断言未通过的结果，并推进项目当前指针、写入决策审计；
            不会标记为验收通过，也不会自动存为版本。
          </p>
        ) : null}
        {confirmError ? <p className="text-[11.5px] text-red-600">{confirmError}</p> : null}
      </div>
    </section>
  );
}
