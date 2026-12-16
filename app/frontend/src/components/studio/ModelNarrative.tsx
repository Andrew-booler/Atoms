import { ChevronDown, ChevronUp, Sparkles } from 'lucide-react';
import { useState } from 'react';
import { cn } from '@/lib/utils';
import {
  CODE_PLACEHOLDER,
  narrativeLabel,
  narrativePreview,
  sanitizeNarrative,
  type ModelNarrative as ModelNarrativePayload,
} from '@/lib/narrative';

interface ModelNarrativeProps {
  narrative?: ModelNarrativePayload | null;
  className?: string;
}

/**
 * 对话里的模型自然语言说明：只显示自然语言，代码不回显。
 *
 * - 有思考正文：标题「模型思考」；只有结构化字段：标题「模型说明」。
 * - 超过 8 行或 600 字默认折叠，提供展开/收起。
 * - 清洗后只剩代码时显示占位摘要，不展示正文。
 */
export function ModelNarrative({ narrative, className }: ModelNarrativeProps) {
  const [expanded, setExpanded] = useState(false);
  const { text, hadCode } = sanitizeNarrative(narrative?.text);
  if (!text && !hadCode) return null;

  const preview = narrativePreview(text);
  const collapsed = !expanded && preview !== text;

  return (
    <div
      className={cn('mb-2 rounded-[8px] border border-line bg-canvas px-3 py-2', className)}
      data-testid="model-narrative"
    >
      <div className="flex items-center gap-1.5">
        <Sparkles className="h-3 w-3 shrink-0 text-ink-faint" strokeWidth={2} />
        <span className="mono text-[10px] uppercase tracking-[0.09em] text-ink-faint">
          {narrativeLabel(narrative)}
        </span>
        {collapsed && (
          <button
            type="button"
            onClick={() => setExpanded((value) => !value)}
            aria-expanded={expanded}
            className="mono ml-auto inline-flex items-center gap-0.5 text-[10.5px] text-ink-faint transition-colors hover:text-ink"
          >
            <ChevronDown className="h-3 w-3" strokeWidth={2} />
            展开
          </button>
        )}
        {expanded && (
          <button
            type="button"
            onClick={() => setExpanded(() => false)}
            aria-expanded={expanded}
            className="mono ml-auto inline-flex items-center gap-0.5 text-[10.5px] text-ink-faint transition-colors hover:text-ink"
          >
            <ChevronUp className="h-3 w-3" strokeWidth={2} />
            收起
          </button>
        )}
      </div>

      {text ? (
        <p className="mt-1 whitespace-pre-wrap break-words text-[12.5px] leading-[1.6] text-ink-soft">
          {collapsed ? preview : text}
        </p>
      ) : (
        <p className="mono mt-1 text-[11.5px] leading-[1.55] text-ink-faint">{CODE_PLACEHOLDER}</p>
      )}

      {narrative?.truncated && expanded && (
        <p className="mono mt-1 text-[10px] text-ink-faint">说明过长，已按上限截断</p>
      )}
    </div>
  );
}
