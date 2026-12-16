/**
 * 模型自然语言说明（思考/设计说明）的前端边界。
 *
 * 后端已把 provider 的思考正文写进消息 `meta.narrative`；这里做同规则的二次清洗：
 * 代码块、整页 HTML、JSON 外层与疑似密钥/绝对路径不允许进入对话。
 * 后端清洗保证落库内容干净，前端清洗保证历史数据与异常数据也不会漏代码。
 */

export type NarrativeSource = 'reasoning' | 'plan' | 'outline';

/** 与后端 `services/model_narrative.py` 的 meta 形状保持一致。 */
export interface ModelNarrative {
  source?: NarrativeSource;
  text?: string;
  /** 后端是否按字符上限截断过原文。 */
  truncated?: boolean;
}

/** 超过该行数或字符数时默认折叠。 */
export const NARRATIVE_COLLAPSE_LINES = 8;
export const NARRATIVE_COLLAPSE_CHARS = 600;

/** 只有代码、没有自然语言时的占位摘要。 */
export const CODE_PLACEHOLDER = '已生成项目代码（代码内容不在对话中展示）';

const FENCE_RE = /```[^\n]*\n?[\s\S]*?(?:```|$)/g;
const HTML_DOC_RE = /(?:<!doctype[^>]*>\s*)?<html\b[\s\S]*?(?:<\/html\s*>|$)/gi;
const SCRIPT_STYLE_RE = /<(script|style)\b[\s\S]*?<\/\1\s*>/gi;

/** 单行代码/标记/JSON 片段：命中整行即丢弃。 */
const CODE_LINE_RES: RegExp[] = [
  /^\s*<\/?[a-zA-Z][a-zA-Z0-9-]*(\s[^>]*)?>.*$/,
  /^\s*[\[\]{}]\s*[,;]?\s*$/,
  /^\s*"[^"]{1,60}"\s*:\s*\S.*$/,
  /^\s*(function|const|let|var|class|import|export|def|async)\s+\S.*$/,
  /^\s*(@media|@import|\.[\w-]+\s*\{|#[\w-]+\s*\{).*$/,
];

/** 敏感信息：密钥、令牌、绝对路径。 */
const SECRET_RES: [RegExp, string][] = [
  [/sk-[A-Za-z0-9_-]{8,}/g, '[已隐藏]'],
  [/\bBearer\s+[A-Za-z0-9._-]+/gi, 'Bearer [已隐藏]'],
  [/\b(api[_-]?key|secret|token|password)\b\s*[:=]\s*\S+/gi, '$1=[已隐藏]'],
  [/[A-Za-z]:\\[^\s"'<>，。；;、]+/g, '[路径已省略]'],
  [/(?<![\w/])\/(?:home|Users|root|var|etc|opt)\/[^\s"'<>，。；;、]+/g, '[路径已省略]'],
];

export interface SanitizedNarrative {
  text: string;
  /** 原文含代码/标记/JSON：即使清洗后为空也说明「只返回了代码」。 */
  hadCode: boolean;
  truncated: boolean;
}

function normalizeLines(text: string): string {
  const lines = text.split('\n').map((line) => line.trimEnd());
  const collapsed: string[] = [];
  for (const line of lines) {
    if (!line.trim() && (collapsed.length === 0 || !collapsed[collapsed.length - 1].trim())) {
      continue;
    }
    collapsed.push(line);
  }
  return collapsed.join('\n').trim();
}

function truncate(text: string): { text: string; truncated: boolean } {
  if (text.length <= NARRATIVE_COLLAPSE_CHARS) return { text, truncated: false };
  const window = text.slice(0, NARRATIVE_COLLAPSE_CHARS);
  const cut = Math.max(window.lastIndexOf('\n'), window.lastIndexOf(' '));
  const end = cut < NARRATIVE_COLLAPSE_CHARS / 2 ? NARRATIVE_COLLAPSE_CHARS : cut;
  return { text: `${window.slice(0, end).trimEnd()}…`, truncated: true };
}

export function sanitizeNarrative(raw?: string | null): SanitizedNarrative {
  const source = (raw ?? '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  if (!source.trim()) return { text: '', hadCode: false, truncated: false };

  let stripped = source;
  for (const pattern of [FENCE_RE, HTML_DOC_RE, SCRIPT_STYLE_RE]) {
    stripped = stripped.replace(pattern, '\n');
  }
  let hadCode = stripped !== source;

  const kept = stripped.split('\n').filter((line) => {
    if (CODE_LINE_RES.some((pattern) => pattern.test(line))) {
      hadCode = true;
      return false;
    }
    return true;
  });

  let text = normalizeLines(kept.join('\n'));
  for (const [pattern, replacement] of SECRET_RES) {
    text = text.replace(pattern, replacement);
  }
  const result = truncate(text);
  return { text: result.text, hadCode, truncated: result.truncated };
}

/** 折叠时展示的预览：最多 8 行 / 600 字，被裁剪时补省略号。 */
export function narrativePreview(text: string): string {
  if (!text) return '';
  const byLines = text.split('\n').slice(0, NARRATIVE_COLLAPSE_LINES).join('\n');
  const clipped =
    byLines.length > NARRATIVE_COLLAPSE_CHARS
      ? byLines.slice(0, NARRATIVE_COLLAPSE_CHARS)
      : byLines;
  return clipped === text ? text : `${clipped.trimEnd()}…`;
}

/** 展示用标题：真实思考叫「模型思考」，结构化字段叫「模型说明」。 */
export function narrativeLabel(narrative?: ModelNarrative | null): string {
  return narrative?.source === 'reasoning' ? '模型思考' : '模型说明';
}
