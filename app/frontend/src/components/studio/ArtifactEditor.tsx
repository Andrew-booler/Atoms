import { html } from '@codemirror/lang-html';
import CodeMirror, { EditorView } from '@uiw/react-codemirror';
import { ArrowLeft, Save, WrapText } from 'lucide-react';
import { useMemo, useState } from 'react';
import { cn } from '@/lib/utils';

interface ArtifactEditorProps {
  initialHtml: string;
  busy: boolean;
  /** 生成中查看源码：复用同一编辑器，只读且禁用保存。 */
  readOnly?: boolean;
  onSave: (html: string, note: string) => void;
  onCancel: () => void;
}

export function ArtifactEditor({ initialHtml, busy, readOnly, onSave, onCancel }: ArtifactEditorProps) {
  const [value, setValue] = useState(initialHtml);
  const [note, setNote] = useState('');
  const [wrap, setWrap] = useState(false);
  const locked = readOnly ?? busy;
  const changed = value !== initialHtml;
  const canSave = value.trim().length > 0 && !locked;
  const extensions = useMemo(
    () => (wrap ? [html(), EditorView.lineWrapping] : [html()]),
    [wrap]
  );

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
        <button
          type="button"
          onClick={() => onSave(value, note)}
          disabled={!canSave}
          title={locked ? '生成中，暂不可保存' : undefined}
          className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md bg-brand px-2.5 text-[12px] font-medium text-white transition-colors hover:bg-[#A93A0A] disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Save className="h-3.5 w-3.5" strokeWidth={1.9} />
          保存并预览
        </button>
      </header>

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
          {locked ? '只读' : changed ? '有未保存修改' : '无改动'} ·{' '}
          {Math.round(new TextEncoder().encode(value).length / 1024)} KB
        </span>
        <span className="mono hidden shrink-0 text-[10.5px] text-ink-faint sm:inline">
          行号旁箭头可折叠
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
