import { useCallback, useEffect, useState } from 'react';
import { describeError, studioApi, type CheckpointInfo } from '@/lib/studio';

const MAX_ROUNDS = 5;

const STAGE_LABELS: Record<string, string> = {
  plan: '计划',
  outline: '页面结构',
  artifact: '产物',
};

const stageLabel = (stage?: string | null) => (stage ? STAGE_LABELS[stage] ?? stage : '未完成步骤');

/** 404 表示 checkpoint 关闭、越权或数据不存在：入口直接隐藏，不展示错误。 */
const isNotFound = (error: unknown): boolean => {
  const err = error as {
    status?: number;
    code?: string;
    data?: { code?: string };
    response?: { status?: number; data?: { code?: string } };
  };
  return (
    err?.response?.status === 404 ||
    err?.status === 404 ||
    err?.code === 'RESOURCE_NOT_FOUND' ||
    err?.data?.code === 'RESOURCE_NOT_FOUND' ||
    err?.response?.data?.code === 'RESOURCE_NOT_FOUND'
  );
};

interface CheckpointResumeProps {
  projectId?: number | null;
  iterationId?: number | null;
  disabled?: boolean;
  onCompleted?: (versionId?: number) => void | Promise<void>;
}

/**
 * Phase 5 checkpoint 恢复入口：有可恢复步骤时显示「继续生成」。
 *
 * 后端单次 resume 只推进一个阶段，这里按阶段循环直到 `resumed=false`；
 * 404（开关关闭/越权）隐藏入口，其他错误展示在入口内。
 */
export function CheckpointResume({
  projectId,
  iterationId,
  disabled = false,
  onCompleted,
}: CheckpointResumeProps) {
  const [info, setInfo] = useState<CheckpointInfo | null>(null);
  const [running, setRunning] = useState(false);
  const [currentStage, setCurrentStage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hidden, setHidden] = useState(true);

  useEffect(() => {
    let alive = true;
    setInfo(null);
    setHidden(true);
    setError(null);
    setCurrentStage(null);
    setRunning(false);
    if (projectId == null || iterationId == null) {
      return () => {
        alive = false;
      };
    }
    void (async () => {
      try {
        const next = await studioApi.getCheckpoint(projectId, iterationId);
        if (!alive) return;
        setInfo(next);
        setHidden(!next.resume_stage);
      } catch (err) {
        if (!alive) return;
        if (isNotFound(err)) {
          setHidden(true);
          return;
        }
        setHidden(false);
        setError(describeError(err));
      }
    })();
    return () => {
      alive = false;
    };
  }, [projectId, iterationId]);

  const handleResume = useCallback(async () => {
    if (projectId == null || iterationId == null || running) return;
    setRunning(true);
    setError(null);
    try {
      let versionId: number | null = null;
      for (let round = 0; round < MAX_ROUNDS; round += 1) {
        const result = await studioApi.resumeCheckpoint(projectId, iterationId);
        if (result.stage) setCurrentStage(result.stage);
        versionId = result.version_id ?? versionId;
        if (!result.resumed) break;
        if (round === MAX_ROUNDS - 1) {
          throw new Error('恢复未在预期轮次内完成，请稍后重试。');
        }
      }
      await onCompleted?.(versionId ?? undefined);
      const next = await studioApi.getCheckpoint(projectId, iterationId);
      setInfo(next);
      setHidden(!next.resume_stage);
      setCurrentStage(null);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setRunning(false);
    }
  }, [iterationId, onCompleted, projectId, running]);

  if (hidden) return null;

  const displayStage = currentStage ?? info?.resume_stage;
  return (
    <div data-testid="checkpoint-resume" className="border-t border-line bg-canvas px-4 py-2">
      <div className="mx-auto flex w-full max-w-[720px] items-center gap-2">
        <p className="min-w-0 flex-1 text-[12px] text-ink-soft">
          {running ? '正在恢复' : '上次生成未完成，可从'}「{stageLabel(displayStage)}」
          {running ? '继续…' : '继续。'}
          {error ? (
            <span role="alert" className="ml-1 text-[#B42318]">
              {error}
            </span>
          ) : null}
        </p>
        <button
          type="button"
          onClick={() => void handleResume()}
          disabled={running || disabled}
          className="inline-flex h-9 shrink-0 items-center rounded-md bg-brand px-3 text-[12.5px] font-medium text-white transition-colors hover:bg-[#A93A0A] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {running ? '恢复中…' : '继续生成'}
        </button>
      </div>
    </div>
  );
}
