import { AlertCircle, ShieldAlert } from 'lucide-react';
import { useEffect, useState } from 'react';
import {
  describeConfirmationError,
  toolConfirmationsApi,
  type ToolConfirmationItem,
} from '@/lib/tool-confirmations';
import { describeError, studioApi } from '@/lib/studio';

const STATUS_LABELS: Record<string, string> = {
  pending: '待确认',
  executing: '执行中',
  succeeded: '已执行',
  rejected: '已拒绝',
  failed: '执行失败',
  expired: '已过期',
};

const STAGE_LABELS: Record<string, string> = {
  plan: '计划',
  outline: '页面结构',
  artifact: '产物',
};

/** 单次 resume 只推进一个阶段，最多循环这么多轮，避免无限请求。 */
const MAX_RESUME_ROUNDS = 5;

const stageLabel = (stage?: string | null) =>
  stage ? STAGE_LABELS[stage] ?? stage : '未完成步骤';

const formatValue = (value: unknown): string => {
  if (value == null) return 'null';
  const text = typeof value === 'string' ? value : JSON.stringify(value) ?? String(value);
  return text.length > 40 ? `${text.slice(0, 40)}…` : text;
};

const previewArguments = (args: Record<string, unknown>): string => {
  const parts = Object.entries(args).map(([key, value]) => `${key}=${formatValue(value)}`);
  if (!parts.length) return '无参数';
  const text = parts.join(' · ');
  return text.length > 120 ? `${text.slice(0, 120)}…` : text;
};

const formatDeadline = (raw?: string | null): string => {
  if (!raw) return '';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
};

interface ToolConfirmationCardProps {
  projectId?: number | null;
  iterationId?: number | null;
  /** 项目详情刷新后递增，用于重新拉取待确认记录。 */
  refreshKey?: number;
  disabled?: boolean;
  onDecided?: (item: ToolConfirmationItem) => void | Promise<void>;
  /** 继续生成完成后回调（通常用于刷新项目详情）。 */
  onResumed?: () => void | Promise<void>;
}

/**
 * Phase 6 写工具确认卡：只展示待确认记录，必须由用户逐条确认。
 *
 * 不做自动批准、不支持批量；确认/拒绝后移除该条并展示后端结果摘要。
 * 执行状态未知（409 executing_unknown 或 5xx）时提示人工核对，不提供重试。
 */
export function ToolConfirmationCard({
  projectId,
  iterationId,
  refreshKey = 0,
  disabled = false,
  onDecided,
  onResumed,
}: ToolConfirmationCardProps) {
  const [items, setItems] = useState<ToolConfirmationItem[]>([]);
  const [enabled, setEnabled] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  //: approve 后如需继续生成，记录目标 Iteration 与阶段；用户点击才真正恢复。
  const [resume, setResume] = useState<{
    projectId: number;
    iterationId: number;
    stage: string | null;
  } | null>(null);
  const [resuming, setResuming] = useState(false);
  const [resumeStage, setResumeStage] = useState<string | null>(null);
  const [resumeError, setResumeError] = useState('');

  useEffect(() => {
    setResume(null);
    setResumeError('');
    setResumeStage(null);
  }, [projectId]);

  useEffect(() => {
    let alive = true;
    if (projectId == null) {
      setItems([]);
      setEnabled(false);
      return () => {
        alive = false;
      };
    }
    setLoading(true);
    toolConfirmationsApi
      .list({ projectId, iterationId, status: 'pending' })
      .then((data) => {
        if (!alive) return;
        setEnabled(data.enabled !== false);
        setItems(data.items ?? []);
      })
      .catch((err) => {
        if (!alive) return;
        setEnabled(false);
        setItems([]);
        setError(describeConfirmationError(err));
      })
      .finally(() => {
        if (!alive) return;
        setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [iterationId, projectId, refreshKey]);

  async function decide(item: ToolConfirmationItem, action: 'approve' | 'reject') {
    if (busyId != null || disabled) return;
    setBusyId(item.id);
    setNotice('');
    setError('');
    try {
      const result =
        action === 'approve'
          ? await toolConfirmationsApi.approve(item.id)
          : await toolConfirmationsApi.reject(item.id);
      setItems((previous) => previous.filter((row) => row.id !== item.id));
      setNotice(
        result.message ||
          (action === 'approve' ? '已确认并执行。' : '已拒绝该操作，不会执行。')
      );
      if (
        action === 'approve' &&
        result.resume_available &&
        result.item.project_id != null &&
        result.item.iteration_id != null
      ) {
        setResumeError('');
        setResumeStage(null);
        setResume({
          projectId: result.item.project_id,
          iterationId: result.item.iteration_id,
          stage: result.stage ?? null,
        });
      }
      await onDecided?.(result.item);
    } catch (err) {
      // 失败时保留该条记录：执行状态未知的条目需要用户自己核对，不能隐藏。
      setError(describeConfirmationError(err));
    } finally {
      setBusyId(null);
    }
  }

  async function startResume() {
    if (!resume || resuming) return;
    setResuming(true);
    setResumeError('');
    try {
      for (let round = 0; round < MAX_RESUME_ROUNDS; round += 1) {
        const result = await studioApi.resumeCheckpoint(resume.projectId, resume.iterationId);
        if (result.resumed) {
          if (result.stage) setResumeStage(result.stage);
          if (round === MAX_RESUME_ROUNDS - 1) {
            throw new Error('恢复未在预期轮次内完成，请稍后重试。');
          }
          continue;
        }
        setNotice('已继续生成，项目内容已刷新。');
        setResume(null);
        setResumeStage(null);
        await onResumed?.();
        return;
      }
    } catch (err) {
      setResumeError(describeError(err));
    } finally {
      setResuming(false);
    }
  }

  if (projectId == null) return null;
  if (!enabled || (items.length === 0 && !notice && !error && !resume && !resumeError)) {
    return null;
  }

  return (
    <section
      data-testid="tool-confirmation-card"
      aria-label="待确认写操作"
      className="border-t border-line bg-canvas px-4 py-2"
    >
      <div className="mx-auto w-full max-w-[720px] space-y-2">
        {items.length > 0 && (
          <>
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-3.5 w-3.5 text-brand" strokeWidth={2} />
              <span className="mono text-[10.5px] uppercase tracking-[0.09em] text-ink-faint">
                待确认写操作
              </span>
              <span className="rounded-[3px] border border-line px-1.5 py-0.5 text-[10.5px] font-medium text-ink-soft">
                {items.length}
              </span>
              {loading && <span className="text-[10.5px] text-ink-faint">刷新中…</span>}
            </div>

            <ul className="space-y-2" aria-label="待确认写操作列表">
              {items.map((item) => {
                const pending = item.status === 'pending';
                const busy = busyId === item.id;
                return (
                  <li
                    key={item.id}
                    className="rounded-md border border-line bg-paper px-3 py-2"
                    data-testid={`tool-confirmation-${item.id}`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="mono text-[12.5px] font-medium text-ink">{item.alias}</span>
                      <span className="rounded-[3px] border border-line px-1.5 py-0.5 text-[10.5px] text-ink-soft">
                        {STATUS_LABELS[item.status] ?? item.status}
                      </span>
                      <span className="text-[10.5px] text-ink-faint">
                        {item.server} · {item.tool}
                      </span>
                    </div>
                    <p className="mono mt-1 break-words text-[11.5px] leading-[1.6] text-ink-soft">
                      {previewArguments(item.arguments)}
                    </p>
                    <p className="mt-1 text-[11.5px] leading-[1.6] text-ink-faint">
                      {item.risk}
                      {item.expires_at ? ` · 过期时间 ${formatDeadline(item.expires_at)}` : ''}
                    </p>
                    <div className="mt-2 flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => void decide(item, 'approve')}
                        disabled={!pending || busy || disabled || busyId != null}
                        className="inline-flex h-8 items-center rounded-md bg-brand px-3 text-[12px] font-medium text-white transition-colors hover:bg-[#A93A0A] disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {busy ? '处理中…' : '确认执行'}
                      </button>
                      <button
                        type="button"
                        onClick={() => void decide(item, 'reject')}
                        disabled={!pending || busy || disabled || busyId != null}
                        className="inline-flex h-8 items-center rounded-md border border-line px-3 text-[12px] font-medium text-ink-soft transition-colors hover:bg-canvas disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        拒绝
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          </>
        )}

        {resume && (
          <div
            data-testid="tool-confirmation-resume"
            className="rounded-md border border-line bg-paper px-3 py-2"
          >
            <p className="text-[12px] leading-[1.6] text-ink-soft">
              {resuming
                ? `正在从「${stageLabel(resumeStage ?? resume.stage)}」继续生成…`
                : `写工具已执行完成，可从「${stageLabel(resume.stage)}」继续生成。`}
            </p>
            <div className="mt-2">
              <button
                type="button"
                onClick={() => void startResume()}
                disabled={resuming || disabled}
                className="inline-flex h-8 items-center rounded-md bg-brand px-3 text-[12px] font-medium text-white transition-colors hover:bg-[#A93A0A] disabled:cursor-not-allowed disabled:opacity-50"
              >
                {resuming ? '继续生成中…' : '继续生成'}
              </button>
            </div>
            {resumeError && (
              <p role="alert" className="mt-2 text-[12px] text-err">
                {resumeError}
              </p>
            )}
          </div>
        )}

        {notice && (
          <p
            role="status"
            className="rounded-md border border-brand/30 bg-brand-soft px-3 py-2 text-[12px] text-brand-ink"
          >
            {notice}
          </p>
        )}
        {error && (
          <p
            role="alert"
            className="flex items-start gap-2 rounded-md border border-err/30 bg-err/5 px-3 py-2 text-[12px] text-err"
          >
            <AlertCircle className="mt-[2px] h-3 w-3 shrink-0" strokeWidth={2} />
            <span className="min-w-0">{error}</span>
          </p>
        )}
      </div>
    </section>
  );
}
