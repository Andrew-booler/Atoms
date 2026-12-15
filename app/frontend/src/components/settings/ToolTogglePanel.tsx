import { useEffect, useState } from 'react';
import { describeError } from '@/lib/studio';
import { userToolsApi, UserToolSettings } from '@/lib/user-tools';

/** 设置页「工具」区块：按用户启停只读内置工具；框架关闭时整块隐藏。 */
export function ToolTogglePanel() {
  const [status, setStatus] = useState<UserToolSettings | null>(null);
  const [draft, setDraft] = useState<Record<string, boolean>>({});
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    userToolsApi
      .list()
      .then((data) => {
        if (cancelled) return;
        setStatus(data);
        setDraft(Object.fromEntries(data.tools.map((tool) => [tool.key, tool.enabled])));
      })
      .catch((err) => {
        if (!cancelled) setError(describeError(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (loading) return null;
  if (!status?.framework_enabled) return null;

  const tools = status.tools;

  const toggle = (key: string) =>
    setDraft((prev) => ({ ...prev, [key]: !prev[key] }));

  async function handleSave() {
    setError('');
    setNotice('');
    setSaving(true);
    try {
      const saved = await userToolsApi.update(
        tools.map((tool) => ({ key: tool.key, enabled: draft[tool.key] ?? true }))
      );
      setStatus(saved);
      setDraft(Object.fromEntries(saved.tools.map((tool) => [tool.key, tool.enabled])));
      setNotice(saved.message || '工具开关已保存。');
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="rounded-[10px] border border-line bg-paper" aria-label="工具">
      <div className="flex items-center justify-between border-b border-line bg-canvas px-4 py-2.5">
        <span className="mono text-[10.5px] uppercase tracking-[0.09em] text-ink-faint">
          工具
        </span>
        <span className="rounded-[3px] border border-line px-1.5 py-0.5 text-[10.5px] font-medium text-ink-soft">
          仅只读工具
        </span>
      </div>

      <div className="space-y-3 px-4 py-4">
        <p className="text-[12.5px] leading-[1.6] text-ink-soft">
          关闭后，Agent 在生成时不会发现也不会调用该工具；仅影响你自己的调用，
          不改变其他用户与部署级配置。
        </p>

        {tools.length === 0 ? (
          <p className="rounded-md border border-line bg-canvas px-3 py-2 text-[12px] text-ink-faint">
            当前没有可开关的工具。
          </p>
        ) : (
          <ul className="space-y-2" aria-label="可开关工具">
            {tools.map((tool) => {
              const checked = draft[tool.key] ?? tool.enabled;
              return (
                <li
                  key={tool.key}
                  className="flex items-start gap-3 rounded-md border border-line bg-canvas px-3 py-2"
                >
                  <input
                    id={`tool-toggle-${tool.key}`}
                    type="checkbox"
                    className="mt-0.5 h-3.5 w-3.5 accent-brand"
                    checked={checked}
                    disabled={saving}
                    onChange={() => toggle(tool.key)}
                  />
                  <label htmlFor={`tool-toggle-${tool.key}`} className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="mono text-[12.5px] font-medium text-ink">{tool.name}</span>
                      <span className="rounded-[3px] border border-line px-1.5 py-0.5 text-[10.5px] text-ink-soft">
                        {tool.operation === 'read' ? '只读' : '写操作'}
                      </span>
                      {tool.project_scoped && (
                        <span className="text-[10.5px] text-ink-faint">项目级</span>
                      )}
                    </span>
                    <span className="mt-1 block text-[12px] leading-[1.6] text-ink-soft">
                      {tool.description}
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        )}

        <div className="flex items-center gap-2 pt-1">
          <button
            type="button"
            disabled={saving || tools.length === 0}
            onClick={handleSave}
            className="inline-flex h-8 items-center rounded-md bg-brand px-3 text-[12.5px] font-medium text-white transition-opacity disabled:opacity-60"
          >
            {saving ? '保存中…' : '保存工具开关'}
          </button>
        </div>

        {notice && (
          <p className="rounded-md border border-brand/30 bg-brand-soft px-3 py-2 text-[12.5px] text-brand-ink" role="status">
            {notice}
          </p>
        )}
        {error && (
          <p className="rounded-md border border-err/30 bg-err/5 px-3 py-2 text-[12.5px] text-err" role="alert">
            {error}
          </p>
        )}
      </div>
    </section>
  );
}
