import { FormEvent, useEffect, useState } from 'react';
import { describeError } from '@/lib/studio';
import {
  AiConfigInput,
  AiConfigStatus,
  AiTestDraft,
  AiTestResult,
  userAiApi,
} from '@/lib/user-ai';

const inputClass =
  'mt-1 w-full rounded-md border border-line bg-canvas px-3 py-2 text-[13px] text-ink outline-none transition-colors focus:border-brand';

const emptyForm: AiConfigInput = { name: '', base_url: '', api_key: '', model: '' };

/** 设置页「AI 接入」区块：最多添加 4 个 API Key，并测试连通性。 */
export function AiConfigPanel() {
  const [status, setStatus] = useState<AiConfigStatus>({
    configured: false,
    configs: [],
    max_configs: 4,
  });
  const [form, setForm] = useState<AiConfigInput>(emptyForm);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [testResult, setTestResult] = useState<AiTestResult | null>(null);
  const [pending, setPending] = useState<'load' | 'create' | 'test' | null>('load');
  const [deletingId, setDeletingId] = useState<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    userAiApi
      .list()
      .then((data) => {
        if (!cancelled) setStatus(data);
      })
      .catch((err) => {
        if (!cancelled) setError(describeError(err));
      })
      .finally(() => {
        if (!cancelled) setPending(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const update = (key: keyof AiConfigInput, value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const atLimit = status.configs.length >= status.max_configs;
  const draftReady = Boolean(form.base_url.trim() && form.api_key.trim() && form.model.trim());

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError('');
    setNotice('');
    setTestResult(null);
    setPending('create');
    try {
      const saved = await userAiApi.create({
        name: form.name.trim(),
        base_url: form.base_url.trim(),
        api_key: form.api_key.trim(),
        model: form.model.trim(),
      });
      setStatus(saved);
      setForm(emptyForm);
      setNotice(saved.message || '已添加自选模型。');
    } catch (err) {
      setError(describeError(err));
    } finally {
      setPending(null);
    }
  }

  async function handleDelete(configId: number) {
    setError('');
    setNotice('');
    setTestResult(null);
    setDeletingId(configId);
    try {
      const saved = await userAiApi.remove(configId);
      setStatus(saved);
      setNotice(saved.message || '已删除该模型配置。');
    } catch (err) {
      setError(describeError(err));
    } finally {
      setDeletingId(null);
    }
  }

  async function handleTest() {
    setError('');
    setNotice('');
    const draft: AiTestDraft | undefined = draftReady
      ? {
          base_url: form.base_url.trim(),
          api_key: form.api_key.trim(),
          model: form.model.trim(),
        }
      : status.configs[0]
        ? { config_id: status.configs[0].id }
        : undefined;
    if (!draft) {
      setError('请先填写完整的 Base URL、API Key 和模型名称。');
      return;
    }
    setPending('test');
    try {
      setTestResult(await userAiApi.test(draft));
    } catch (err) {
      setError(describeError(err));
    } finally {
      setPending(null);
    }
  }

  const busy = pending !== null || deletingId !== null;

  return (
    <section className="rounded-[10px] border border-line bg-paper" aria-label="AI 接入">
      <div className="flex items-center justify-between border-b border-line bg-canvas px-4 py-2.5">
        <span className="mono text-[10.5px] uppercase tracking-[0.09em] text-ink-faint">
          AI 接入
        </span>
        <span
          className="rounded-[3px] border border-line px-1.5 py-0.5 text-[10.5px] font-medium text-ink-soft"
          data-testid="ai-config-count"
        >
          已添加 {status.configs.length}/{status.max_configs}
        </span>
      </div>

      <div className="space-y-4 px-4 py-4">
        <p className="text-[12.5px] leading-[1.6] text-ink-soft">
          必须添加你自己的 OpenAI 兼容 API Key 才能生成。添加后，模型选项数量与 API Key 数量一致，
          所有生成调用只使用你配置的服务。
        </p>

        {status.configs.length === 0 ? (
          <div className="rounded-md border border-line bg-canvas px-3 py-2 text-[12px] text-ink-faint">
            尚未添加 API Key；在此之前输入框不可用，只能查看已有项目。
          </div>
        ) : (
          <ul className="space-y-2" aria-label="已添加的 API Key">
            {status.configs.map((item) => (
              <li
                key={item.id}
                className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-line bg-canvas px-3 py-2"
              >
                <span className="text-[13px] font-medium text-ink">{item.name}</span>
                <span className="mono text-[11px] text-ink-soft">{item.model}</span>
                <span className="mono text-[11px] text-ink-faint">{item.api_key_masked}</span>
                <span className="w-full truncate mono text-[11px] text-ink-faint">{item.base_url}</span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => handleDelete(item.id)}
                  className="ml-auto inline-flex h-7 items-center rounded-md px-2 text-[12px] font-medium text-err transition-colors hover:bg-err/5 disabled:opacity-60"
                >
                  {deletingId === item.id ? '删除中…' : '删除'}
                </button>
              </li>
            ))}
          </ul>
        )}

        {atLimit ? (
          <p className="rounded-md border border-line bg-canvas px-3 py-2 text-[12px] text-ink-faint">
            已达到 {status.max_configs} 个上限，如需新增请先删除一个。
          </p>
        ) : (
          <form className="space-y-3" onSubmit={handleCreate}>
            <p className="text-[12.5px] font-medium text-ink">添加 API Key</p>

            <label className="block text-[12.5px] text-ink-soft">
              选项名称（可选）
              <input
                className={inputClass}
                value={form.name}
                onChange={(event) => update('name', event.target.value)}
                placeholder={`留空自动命名为 模型${status.configs.length + 1}`}
                maxLength={80}
                aria-label="选项名称"
              />
            </label>

            <label className="block text-[12.5px] text-ink-soft">
              Base URL
              <input
                className={inputClass}
                value={form.base_url}
                onChange={(event) => update('base_url', event.target.value)}
                placeholder="https://api.example.com/v1"
                required
                aria-label="Base URL"
              />
            </label>

            <label className="block text-[12.5px] text-ink-soft">
              API Key
              <input
                className={inputClass}
                value={form.api_key}
                onChange={(event) => update('api_key', event.target.value)}
                placeholder="sk-..."
                required
                autoComplete="off"
                type="password"
                aria-label="API Key"
              />
            </label>

            <label className="block text-[12.5px] text-ink-soft">
              模型名称
              <input
                className={inputClass}
                value={form.model}
                onChange={(event) => update('model', event.target.value)}
                placeholder="qwen3.8-flash"
                required
                aria-label="模型名称"
              />
            </label>

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                type="submit"
                disabled={busy}
                className="inline-flex h-8 items-center rounded-md bg-brand px-3 text-[12.5px] font-medium text-white transition-opacity disabled:opacity-60"
              >
                {pending === 'create' ? '保存中…' : '添加'}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={handleTest}
                className="inline-flex h-8 items-center rounded-md border border-line-strong bg-transparent px-3 text-[12.5px] font-medium text-ink transition-colors hover:border-ink-faint disabled:opacity-60"
              >
                {pending === 'test' ? '测试中…' : '测试连通性'}
              </button>
            </div>
          </form>
        )}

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
        {testResult && (
          <p
            className={
              testResult.ok
                ? 'rounded-md border border-brand/30 bg-brand-soft px-3 py-2 text-[12.5px] text-brand-ink'
                : 'rounded-md border border-err/30 bg-err/5 px-3 py-2 text-[12.5px] text-err'
            }
            role="status"
          >
            {testResult.message}
            {testResult.latency_ms != null && testResult.ok
              ? `（耗时 ${testResult.latency_ms} ms）`
              : ''}
          </p>
        )}
      </div>
    </section>
  );
}
