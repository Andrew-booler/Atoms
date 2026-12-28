import { html } from '@codemirror/lang-html';
import CodeMirror, { EditorView } from '@uiw/react-codemirror';
import { ArrowLeft, FileCog, Save, Trash2, WrapText } from 'lucide-react';
import { useMemo, useState } from 'react';
import { cn } from '@/lib/utils';

interface ArtifactEditorProps {
  initialHtml: string;
  busy: boolean;
  /** 生成中查看源码：复用同一编辑器，只读且禁用保存。 */
  readOnly?: boolean;
  onSave: (html: string, note: string) => void;
  onCancel: () => void;
  /** N2：丢弃本次编辑，回到进入编辑前的状态（由调用方二次确认后调用）。 */
  onDiscard?: () => void;
  /** 进入编辑前的状态标签（tag 或“草稿”），只用于丢弃确认文案。 */
  discardTargetLabel?: string;
  /** N2：契约编辑入口；只有手动编辑时提供。 */
  onOpenContract?: () => void;
  /** 待随本次提交应用的契约改动数量。 */
  contractChangeCount?: number;
  /** 服务端返回的契约字段级错误。 */
  contractError?: string | null;
}

export function ArtifactEditor({
  initialHtml,
  busy,
  readOnly,
  onSave,
  onCancel,
  onDiscard,
  discardTargetLabel,
  onOpenContract,
  contractChangeCount = 0,
  contractError,
}: ArtifactEditorProps) {
  const [value, setValue] = useState(initialHtml);
  const [note, setNote] = useState('');
  const [wrap, setWrap] = useState(false);
  const locked = readOnly ?? busy;
  const changed = value !== initialHtml;
  const canSave = value.trim().length > 0 && !locked;
  const canDiscard = Boolean(onDiscard) && !locked;
  const extensions = useMemo(
    () => (wrap ? [html(), EditorView.lineWrapping] : [html()]),
    [wrap]
  );

  const discard = () => {
    if (!onDiscard || locked) return;
    const target = discardTargetLabel ? `（${discardTargetLabel}）` : '';
    const text = `丢弃会回到进入编辑前的状态${target}，本次未提交的源码与契约改动不会保留。确认丢弃？`;
    if (typeof window === 'undefined' || typeof window.confirm !== 'function') return;
    if (window.confirm(text)) onDiscard();
  };

  return (
    <section
      className="flex h-full min-h-0 min-w-0 w-full flex-col overflow-hidden bg-canvas"
      aria-label="代码编辑器"
    >
      <header className="flex min-h-14 shrink-0 flex-wrap items-center gap-2 border-b border-line bg-canvas px-3 py-2">
        <button
          type="button"
          onClick={onCancel}
          aria-label="返回预览"
          className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md border border-line-strong bg-paper px-2.5 text-[12px] text-ink-soft transition-colors hover:text-ink"
        >
          <ArrowLeft className="h-3.5 w-3.5" strokeWidth={1.9} />
          返回预览
        </button>
        <span className="mono hidden min-w-0 truncate text-[11.5px] text-ink-faint sm:block">
          /edit · 源码编辑
        </span>
        {locked ? (
          <span className="mono min-w-0 flex-1 truncate text-[11px] text-ink-faint">
            {busy ? '生成中，暂不可编辑（只读查看）' : '只读模式，暂不可编辑'}
          </span>
        ) : (
          <input
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="备注（可选）"
            aria-label="编辑备注"
            className="mono h-7 min-w-0 flex-1 basis-[140px] rounded-md border border-line-strong bg-paper px-2 text-[11px] text-ink-soft outline-none transition-colors focus:border-ink-faint"
          />
        )}
        {onOpenContract ? (
          <button
            type="button"
            onClick={onOpenContract}
            disabled={locked}
            aria-label="编辑契约"
            title="只允许修改选择器、初始状态、展示样例与组件"
            className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md border border-line-strong bg-paper px-2.5 text-[12px] text-ink-soft transition-colors hover:text-ink disabled:opacity-50"
          >
            <FileCog className="h-3.5 w-3.5" strokeWidth={1.9} />
            契约{contractChangeCount > 0 ? `（${contractChangeCount}）` : ''}
          </button>
        ) : null}
        {onDiscard ? (
          <button
            type="button"
            onClick={discard}
            disabled={!canDiscard}
            aria-label="丢弃编辑"
            title="回到进入编辑前的状态"
            className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md border border-line-strong bg-paper px-2.5 text-[12px] text-ink-soft transition-colors hover:border-red-300 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Trash2 className="h-3.5 w-3.5" strokeWidth={1.9} />
            丢弃
          </button>
        ) : null}
        <button
          type="button"
          onClick={() => onSave(value, note)}
          disabled={!canSave}
          aria-label="提交"
          title={locked ? '生成中，暂不可保存' : '提交为草稿；是否存为版本由你决定'}
          className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md bg-brand px-2.5 text-[12px] font-medium text-white transition-colors hover:bg-[#A93A0A] disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Save className="h-3.5 w-3.5" strokeWidth={1.9} />
          提交
        </button>
      </header>

      {contractError ? (
        <p role="alert" className="shrink-0 border-b border-red-200 bg-red-50 px-3 py-1.5 text-[11.5px] leading-[1.6] text-red-600">
          {contractError}
        </p>
      ) : null}

      <div className="artifact-code relative min-h-0 min-w-0 flex-1 basis-0 overflow-hidden">
        <CodeMirror
          className="h-full w-full"
          value={value}
          onChange={(val) => { if (!locked) setValue(val); }}
          height="100%"
          maxWidth="100%"
          theme="light"
          editable={!locked}
          extensions={extensions}
          basicSetup={{
            lineNumbers: true,
            foldGutter: true,
            autocompletion: true,
            highlightActiveLine: !locked,
          }}
        />
      </div>

      <footer className="flex h-9 shrink-0 items-center gap-2 border-t border-line px-3">
        <span className="mono min-w-0 flex-1 truncate text-[10.5px] text-ink-faint">
          {locked ? '只读' : changed ? '有未提交修改' : '无改动'} ·{' '}
          {Math.round(new TextEncoder().encode(value).length / 1024)} KB
        </span>
        <span className="hidden shrink-0 text-[10.5px] text-ink-faint sm:inline">
          提交先落草稿；是否存为版本仍由你决定
        </span>
        <button
          type="button"
          aria-label="自动换行"
          aria-pressed={wrap}
          onClick={() => setWrap((previous) => !previous)}
          title="长行自动换行；关闭后长行在编辑器内横向滚动"
          className={cn(
            'mono inline-flex h-6 shrink-0 items-center gap-1 rounded border px-1.5 text-[10.5px] transition-colors',
            wrap
              ? 'border-brand bg-brand-soft text-brand-ink'
              : 'border-line-strong bg-paper text-ink-faint hover:text-ink'
          )}
        >
          <WrapText className="h-3 w-3" strokeWidth={1.9} />
          换行
        </button>
      </footer>
    </section>
  );
}
