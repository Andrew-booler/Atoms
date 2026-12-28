"""Phase 7：安全扫描纯函数（无网络、无磁盘、无数据库依赖）。

三个入口都可单独调用，返回可 JSON 序列化的结构化报告：

- ``scan_html``：生成产物的外链资源、外部脚本、``javascript:`` 协议、
  内联事件、内联脚本、iframe/object、外部表单、CSP 等风险；
- ``scan_secrets``：硬编码密钥/凭据、私钥、带密码的连接串；
- ``evaluate_sandbox_policy``：对实际 ``docker run`` 参数做隔离与出站检查。

门禁口径：``high`` / ``critical`` 默认阻断，``medium`` / ``low`` 只提示。
报告只保留截断证据，密钥类证据做掩码，不把完整敏感值写回调用方。
"""
import html as html_module
import os
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Sequence, Tuple

SEVERITY_CRITICAL = "critical"
SEVERITY_HIGH = "high"
SEVERITY_MEDIUM = "medium"
SEVERITY_LOW = "low"
_SEVERITY_RANK = {
    SEVERITY_CRITICAL: 4,
    SEVERITY_HIGH: 3,
    SEVERITY_MEDIUM: 2,
    SEVERITY_LOW: 1,
}
BLOCKING_SEVERITIES = frozenset({SEVERITY_CRITICAL, SEVERITY_HIGH})

_MAX_EVIDENCE = 120
_MAX_SECRET_EVIDENCE = 48

#: URL 类属性；用于 javascript: / data: 协议与外部地址判定。
_URL_ATTRS = frozenset(
    {"href", "src", "action", "formaction", "data", "poster", "xlink:href", "srcset"}
)

#: 会加载外部资源（不是普通超链接）的标签与属性。
_RESOURCE_ATTRS = {
    "link": ("href",),
    "img": ("src",),
    "source": ("src",),
    "video": ("src", "poster"),
    "audio": ("src", "poster"),
    "input": ("src",),
}

_RESOURCE_LINK_RELS = frozenset(
    {
        "stylesheet",
        "icon",
        "shortcut",
        "apple-touch-icon",
        "preload",
        "modulepreload",
        "prefetch",
        "dns-prefetch",
        "manifest",
    }
)

_DANGEROUS_DATA_PREFIXES = (
    "data:text/html",
    "data:application/xhtml",
    "data:application/javascript",
    "data:text/javascript",
)

_JS_DANGEROUS_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("eval", re.compile(r"\beval\s*\(")),
    ("new Function", re.compile(r"\bnew\s+Function\s*\(")),
    ("document.write", re.compile(r"\bdocument\.(?:write|writeln)\s*\(")),
)


def _clip(value: str, limit: int = _MAX_EVIDENCE) -> str:
    """压缩空白并截断证据，避免把整段 HTML 或密钥写进报告。"""
    text = re.sub(r"\s+", " ", value or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _finding(
    rule: str, severity: str, category: str, message: str, evidence: str = ""
) -> Dict[str, Any]:
    return {
        "rule": rule,
        "severity": severity,
        "category": category,
        "message": message,
        "evidence": _clip(evidence),
    }


def _finalize(findings: List[Dict[str, Any]], summary: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    """统一排序、计数与门禁判定；高危发现即 ``blocked=True``。"""
    ordered = sorted(
        findings,
        key=lambda item: (-_SEVERITY_RANK[item["severity"]], item["rule"]),
    )
    counts = {severity: 0 for severity in _SEVERITY_RANK}
    for item in ordered:
        counts[item["severity"]] += 1
    report: Dict[str, Any] = {
        "status": "passed" if not ordered else "findings",
        "blocked": any(item["severity"] in BLOCKING_SEVERITIES for item in ordered),
        "counts": counts,
        "findings": ordered,
        "summary": summary,
    }
    report.update(extra)
    return report


def _normalize_url(value: str) -> str:
    """解码实体、去掉空白与控制字符，规避 ``java\\tscript:`` 之类绕过。"""
    unescaped = html_module.unescape(value or "")
    return re.sub(r"[\s\x00-\x1f]", "", unescaped).lower()


def _is_external(value: str) -> bool:
    normalized = _normalize_url(value)
    return normalized.startswith(("http://", "https://", "//"))


def _is_javascript_url(value: str) -> bool:
    normalized = _normalize_url(value)
    return normalized.startswith(("javascript:", "vbscript:"))


def _is_dangerous_data_url(value: str) -> bool:
    normalized = _normalize_url(value)
    return normalized.startswith(_DANGEROUS_DATA_PREFIXES)


def _attr(attrs: Sequence[Tuple[str, Optional[str]]], name: str) -> str:
    for key, value in attrs:
        if key == name:
            return value or ""
    return ""


def _srcset_urls(value: str) -> List[str]:
    urls: List[str] = []
    for candidate in (value or "").split(","):
        piece = candidate.strip().split(" ")[0] if candidate.strip() else ""
        if piece:
            urls.append(piece)
    return urls


class _HtmlScanner(HTMLParser):
    """基于标准库 HTMLParser 的确定性扫描器；畸形 HTML 也能给出部分结果。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.findings: List[Dict[str, Any]] = []
        self._seen: set[Tuple[str, str]] = set()
        self.summary: Dict[str, Any] = {
            "external_resources": False,
            "external_scripts": False,
            "javascript_urls": False,
            "inline_event_handlers": False,
            "inline_scripts": False,
            "embedded_elements": False,
            "external_form_actions": False,
            "missing_csp": False,
            "uses_eval": False,
        }
        self._script_buffer: List[str] = []
        self._style_buffer: List[str] = []
        self._in_script = False
        self._in_style = False
        self._csp: Optional[str] = None

    def _add(
        self,
        rule: str,
        severity: str,
        category: str,
        message: str,
        evidence: str,
        flag: Optional[str] = None,
    ) -> None:
        key = (rule, _clip(evidence))
        if key in self._seen:
            return
        self._seen.add(key)
        self.findings.append(_finding(rule, severity, category, message, evidence))
        if flag:
            self.summary[flag] = True

    def handle_starttag(self, tag: str, attrs: Sequence[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        if tag == "script":
            src = _attr(attrs, "src")
            if src:
                if _is_external(src):
                    self._add(
                        "external_script",
                        SEVERITY_HIGH,
                        "xss",
                        "页面从外部地址加载脚本，存在供应链与 XSS 风险。",
                        f"<script src={src}>",
                        "external_scripts",
                    )
            else:
                self._in_script = True
                self._script_buffer = []
                self._add(
                    "inline_script",
                    SEVERITY_MEDIUM,
                    "xss",
                    "页面包含内联脚本；缺少严格 CSP 时会放大 XSS 影响。",
                    "<script>…</script>",
                    "inline_scripts",
                )

        if tag == "style":
            self._in_style = True
            self._style_buffer = []

        if tag == "link":
            rel = _attr(attrs, "rel").lower()
            rel_tokens = set(rel.split())
            href = _attr(attrs, "href")
            if href and (rel_tokens & _RESOURCE_LINK_RELS):
                if _is_external(href):
                    self._add(
                        "external_resource",
                        SEVERITY_MEDIUM,
                        "external",
                        "页面引用外部样式/字体/图标等资源，可能泄露访问信息或受第三方控制。",
                        f"<link rel={rel} href={href}>",
                        "external_resources",
                    )

        if tag in {"iframe", "frame"}:
            src = _attr(attrs, "src")
            message = "页面嵌入 iframe，可加载第三方内容或绕过同源边界。"
            if src and _is_external(src):
                message = "页面嵌入外部 iframe，第三方内容可访问用户会话或诱导交互。"
            self._add(
                "embedded_frame",
                SEVERITY_HIGH,
                "xss",
                message,
                f"<{tag} src={src}>" if src else f"<{tag}>",
                "embedded_elements",
            )

        if tag in {"object", "embed"}:
            source = _attr(attrs, "data") if tag == "object" else _attr(attrs, "src")
            self._add(
                "embedded_object",
                SEVERITY_HIGH,
                "xss",
                "页面使用 object/embed 嵌入外部内容，可能执行插件或脚本。",
                f"<{tag} source={source}>" if source else f"<{tag}>",
                "embedded_elements",
            )

        if tag == "form":
            action = _attr(attrs, "action")
            if action and _is_external(action):
                self._add(
                    "external_form_action",
                    SEVERITY_HIGH,
                    "data_exposure",
                    "表单把用户输入提交到外部地址，存在数据外泄风险。",
                    f"<form action={action}>",
                    "external_form_actions",
                )

        if tag == "base":
            href = _attr(attrs, "href")
            if href and _is_external(href):
                self._add(
                    "external_base",
                    SEVERITY_HIGH,
                    "external",
                    "页面 base 指向外部地址，会改变所有相对资源与链接的解析结果。",
                    f"<base href={href}>",
                )

        if tag == "meta" and _attr(attrs, "http-equiv").lower() == "content-security-policy":
            self._csp = _attr(attrs, "content")

        if tag == "meta" and _attr(attrs, "http-equiv").lower() == "refresh":
            content = _attr(attrs, "content")
            match = re.search(r"url\s*=\s*(.+)", content, re.IGNORECASE)
            if match and _is_external(match.group(1)):
                self._add(
                    "external_meta_refresh",
                    SEVERITY_MEDIUM,
                    "external",
                    "页面通过 meta refresh 跳转到外部地址。",
                    f"<meta http-equiv=refresh content={content}>",
                    "external_resources",
                )

        self._inspect_attributes(tag, attrs)
        self._inspect_resources(tag, attrs)

    def _inspect_attributes(
        self, tag: str, attrs: Sequence[Tuple[str, Optional[str]]]
    ) -> None:
        for name, raw_value in attrs:
            name = name.lower()
            value = raw_value or ""
            if name.startswith("on") and len(name) > 2:
                self._add(
                    "inline_event_handler",
                    SEVERITY_HIGH,
                    "xss",
                    "页面使用 on* 内联事件处理器，无法被严格 CSP 拦截。",
                    f"{name}={value}",
                    "inline_event_handlers",
                )
                continue

            if name == "style":
                external = re.search(
                    r"url\s*\(\s*['\"]?((?:https?:)?//[^)'\"]+)", value, re.IGNORECASE
                )
                if external:
                    self._add(
                        "external_style_url",
                        SEVERITY_MEDIUM,
                        "external",
                        "内联样式引用外部资源。",
                        f"style=…{external.group(1)}",
                        "external_resources",
                    )

            if name not in _URL_ATTRS:
                continue
            if _is_javascript_url(value):
                self._add(
                    "javascript_url",
                    SEVERITY_HIGH,
                    "xss",
                    "URL 使用 javascript: 协议，可直接执行脚本。",
                    f"{name}={value}",
                    "javascript_urls",
                )
            if _is_dangerous_data_url(value):
                self._add(
                    "dangerous_data_url",
                    SEVERITY_HIGH,
                    "xss",
                    "URL 使用可执行的数据协议（data:text/html 等）。",
                    f"{name}={value}",
                    "javascript_urls",
                )

        if tag == "a":
            href = _attr(attrs, "href")
            target = _attr(attrs, "target").lower()
            rel = _attr(attrs, "rel").lower()
            if (
                target == "_blank"
                and _is_external(href)
                and not ({"noopener", "noreferrer"} & set(rel.split()))
            ):
                self._add(
                    "unsafe_target_blank",
                    SEVERITY_LOW,
                    "external",
                    "外部链接以 _blank 打开但未设置 rel=noopener/noreferrer。",
                    f"<a href={href} target=_blank>",
                )

    def _inspect_resources(self, tag: str, attrs: Sequence[Tuple[str, Optional[str]]]) -> None:
        if tag in {"iframe", "frame", "object", "embed"}:
            return
        if tag == "input" and _attr(attrs, "type").lower() != "image":
            return

        for attr_name in _RESOURCE_ATTRS.get(tag, ()):
            value = _attr(attrs, attr_name)
            if value and _is_external(value):
                self._add(
                    "external_resource",
                    SEVERITY_MEDIUM,
                    "external",
                    "页面加载外部资源，可能泄露访问信息或受第三方控制。",
                    f"<{tag} {attr_name}={value}>",
                    "external_resources",
                )

        srcset = _attr(attrs, "srcset")
        for url in _srcset_urls(srcset):
            if _is_external(url):
                self._add(
                    "external_resource",
                    SEVERITY_MEDIUM,
                    "external",
                    "页面加载外部响应式图片资源。",
                    f"<{tag} srcset={url}>",
                    "external_resources",
                )

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._script_buffer.append(data)
        elif self._in_style:
            self._style_buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_script:
            self._in_script = False
            self._inspect_script("".join(self._script_buffer))
            self._script_buffer = []
        elif tag.lower() == "style" and self._in_style:
            self._in_style = False
            self._inspect_style("".join(self._style_buffer))
            self._style_buffer = []

    def _inspect_script(self, content: str) -> None:
        for label, pattern in _JS_DANGEROUS_PATTERNS:
            match = pattern.search(content)
            if match:
                self._add(
                    "dangerous_js_api",
                    SEVERITY_HIGH,
                    "xss",
                    "内联脚本使用可执行字符串的 API，容易把不可信输入当作代码。",
                    f"{label}: {match.group(0)}",
                    "uses_eval",
                )

    def _inspect_style(self, content: str) -> None:
        match = re.search(
            r"@import\s+(?:url\s*\(\s*)?['\"]?((?:https?:)?//[^)'\";]+)",
            content,
            re.IGNORECASE,
        )
        if match:
            self._add(
                "external_style_import",
                SEVERITY_MEDIUM,
                "external",
                "样式表通过 @import 加载外部资源。",
                f"@import {match.group(1)}",
                "external_resources",
            )

    def finish(self) -> List[Dict[str, Any]]:
        if self._in_script and self._script_buffer:
            self._inspect_script("".join(self._script_buffer))
            self._in_script = False
        if self._in_style and self._style_buffer:
            self._inspect_style("".join(self._style_buffer))
            self._in_style = False

        csp = self._csp
        if csp is None:
            self._add(
                "missing_csp",
                SEVERITY_MEDIUM,
                "csp",
                "页面未声明 Content-Security-Policy，缺少脚本来源与内联执行约束。",
                "<meta http-equiv=Content-Security-Policy> 缺失",
                "missing_csp",
            )
        else:
            lowered = csp.lower()
            if "'unsafe-inline'" in lowered:
                self._add(
                    "csp_unsafe_inline",
                    SEVERITY_MEDIUM,
                    "csp",
                    "CSP 允许 unsafe-inline，内联脚本与事件处理器仍可执行。",
                    "CSP: 'unsafe-inline'",
                )
            if "'unsafe-eval'" in lowered:
                self._add(
                    "csp_unsafe_eval",
                    SEVERITY_MEDIUM,
                    "csp",
                    "CSP 允许 unsafe-eval，字符串动态执行未被限制。",
                    "CSP: 'unsafe-eval'",
                )
            if re.search(r"script-src[^;]*\*", lowered):
                self._add(
                    "csp_wildcard_script",
                    SEVERITY_HIGH,
                    "csp",
                    "CSP 的 script-src 使用通配符，任何来源的脚本都可加载。",
                    "CSP: script-src *",
                )
        return self.findings


def scan_html(html: str) -> Dict[str, Any]:
    """扫描一段 HTML，返回结构化风险报告；不依赖网络与外部服务。"""
    scanner = _HtmlScanner()
    try:
        scanner.feed(html or "")
        scanner.close()
    except Exception:  # noqa: BLE001 - 畸形输入也要给出已收集结果
        pass
    return _finalize(scanner.finish(), scanner.summary)


_SECRET_RULES: Tuple[Tuple[str, str, re.Pattern[str], str], ...] = (
    (
        "private_key",
        SEVERITY_CRITICAL,
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
        "发现私钥内容，必须立即移除并轮换。",
    ),
    (
        "aws_access_key",
        SEVERITY_HIGH,
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "发现疑似 AWS Access Key。",
    ),
    (
        "provider_api_key",
        SEVERITY_HIGH,
        re.compile(r"\b(?:sk|ark)-[A-Za-z0-9_-]{16,}"),
        "发现疑似大模型供应商 API Key。",
    ),
    (
        "github_token",
        SEVERITY_HIGH,
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
        "发现疑似 GitHub Token。",
    ),
    (
        "slack_token",
        SEVERITY_HIGH,
        re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
        "发现疑似 Slack Token。",
    ),
    (
        "google_api_key",
        SEVERITY_HIGH,
        re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
        "发现疑似 Google API Key。",
    ),
    (
        "credential_assignment",
        SEVERITY_HIGH,
        re.compile(
            r"(?i)\b(api[_-]?key|secret[_-]?key|client[_-]?secret|access[_-]?token|"
            r"auth[_-]?token|password|passwd)\b\s*[:=]\s*[\"'][^\"'\s]{8,}"
        ),
        "发现硬编码凭据赋值。",
    ),
    (
        "credential_url",
        SEVERITY_HIGH,
        re.compile(r"(?i)\b(?:postgresql|mysql|mongodb|redis)(?:\+\w+)?://[^\s:@/]+:[^\s@/]+@"),
        "发现包含明文密码的数据库/缓存连接串。",
    ),
    (
        "bearer_token",
        SEVERITY_HIGH,
        re.compile(r"(?i)\bAuthorization\s*[:=]\s*Bearer\s+[A-Za-z0-9._\-]{16,}"),
        "发现硬编码 Bearer Token。",
    ),
)

_PLACEHOLDER_MARKERS = (
    "example",
    "placeholder",
    "your_",
    "your-",
    "xxxx",
    "***",
    "...",
    "changeme",
    "dummy",
    "redacted",
    "已隐藏",
    "<",
    "{{",
    "${",
)

_COMMENT_PREFIXES = ("#", "//", "/*", "*", "<!--", "--")


def _mask_secret(value: str) -> str:
    """密钥证据只保留少量字符，避免扫描报告二次泄露。"""
    text = _clip(value, _MAX_SECRET_EVIDENCE)
    if len(text) <= 8:
        return "****"
    return f"{text[:4]}****{text[-4:]}"


def scan_secrets(
    text: str, *, source: str = "", ignore_comment_lines: bool = False
) -> Dict[str, Any]:
    """扫描文本中的硬编码凭据；``ignore_comment_lines`` 供仓库源码门禁使用。"""
    findings: List[Dict[str, Any]] = []
    matched_rules: set[str] = set()
    seen: set[Tuple[str, int]] = set()

    for line_no, line in enumerate((text or "").splitlines(), start=1):
        if "security-scan: allow" in line:
            continue
        stripped = line.strip()
        if ignore_comment_lines and stripped.startswith(_COMMENT_PREFIXES):
            continue
        for rule, severity, pattern, message in _SECRET_RULES:
            match = pattern.search(line)
            if not match:
                continue
            if rule == "credential_assignment" and any(
                marker in match.group(0).lower() for marker in _PLACEHOLDER_MARKERS
            ):
                continue
            key = (rule, line_no)
            if key in seen:
                continue
            seen.add(key)
            matched_rules.add(rule)
            evidence = f"第 {line_no} 行：{_mask_secret(match.group(0))}"
            findings.append(
                {
                    "rule": rule,
                    "severity": severity,
                    "category": "secret",
                    "message": message,
                    "evidence": evidence,
                    "line": line_no,
                    "source": source,
                }
            )

    summary = {"matched_rules": sorted(matched_rules), "lines": len(seen)}
    return _finalize(findings, summary, source=source)


def scan_artifact(html: str, *, source: str = "") -> Dict[str, Any]:
    """产物级扫描：HTML 风险 + 文本中的硬编码密钥，合并成一份门禁报告。"""
    html_report = scan_html(html)
    secret_report = scan_secrets(html, source=source)
    summary = dict(html_report["summary"])
    summary["secrets"] = bool(secret_report["findings"])
    findings = html_report["findings"] + secret_report["findings"]
    return _finalize(findings, summary, source=source)


# ---------- 手动编辑安全扫描（ADR-0048 分级） ----------

MANUAL_EDIT_SECURITY_MODE_ENV = "STUDIO_MANUAL_EDIT_SECURITY_MODE"
MODE_WARN = "warn"
MODE_BLOCK = "block"
#: 三类硬阻断：一旦得逞即造成不可逆的数据/凭据泄露。
HARD_BLOCK_CATEGORIES = frozenset(
    {"path_traversal", "internal_address", "credential_exfiltration"}
)

_ATTR_URL_RE = re.compile(
    r"""(?is)\b(?:href|src|action|formaction|data|poster|xlink:href|srcset)\s*=\s*(?:"([^"]*)"|'([^']*)')"""
)
_CSS_URL_RE = re.compile(r"""(?is)url\s*\(\s*['"]?([^)'"\s]+)""")
_PATH_TRAVERSAL_RE = re.compile(
    r"""(?i)(?:^|[\\/])\.\.(?:[\\/]|$)|%2e%2e(?:%2f|/)|^file:|^[a-z]:[\\/]"""
)
_INTERNAL_HOST_RE = re.compile(
    r"""(?i)^(?:https?|wss?|ftp)://(?:localhost|127(?:\.\d{1,3}){3}|0\.0\.0\.0|"""
    r"""10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|"""
    r"""172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|169\.254(?:\.\d{1,3}){2}|"""
    r"""\[::1\]|::1)(?::\d+)?(?:[/?#]|$)"""
)
_FORM_RE = re.compile(
    r"""(?is)<form\b[^>]*\baction\s*=\s*(?P<quote>['"])(?P<url>.*?)(?P=quote)[^>]*>(?P<body>.*?)</form>"""
)
_SENSITIVE_INPUT_RE = re.compile(
    r"""(?is)<input\b[^>]*(?:type\s*=\s*['"]?(?:password|hidden)['"]?[^>]*|"""
    r"""name\s*=\s*['"][^'"]*(?:token|secret|key|password|credential)[^'"]*['"][^>]*)"""
)
_SCRIPT_RE = re.compile(r"""(?is)<script\b[^>]*>(?P<body>.*?)</script>""")
_CREDENTIAL_READ_RE = re.compile(
    r"""(?is)\b(?:document\.cookie|localStorage|sessionStorage)\b"""
)
_OUTBOUND_RE = re.compile(
    r"""(?is)\b(?:fetch|XMLHttpRequest|sendBeacon)\s*\([^)]*(?:https?:)?//[^)'"\s]+"""
)


def manual_edit_security_mode() -> str:
    """默认 warn（只警告并记录）；``STUDIO_MANUAL_EDIT_SECURITY_MODE=block`` 才阻断。"""
    raw = (os.environ.get(MANUAL_EDIT_SECURITY_MODE_ENV) or "").strip().lower()
    return MODE_BLOCK if raw == MODE_BLOCK else MODE_WARN


def _is_absolute_url(value: str) -> bool:
    normalized = _normalize_url(value)
    return normalized.startswith(("http://", "https://", "//"))


def _hard_finding(rule: str, category: str, message: str, evidence: str) -> Dict[str, Any]:
    return {
        "rule": rule,
        "severity": SEVERITY_HIGH,
        "category": category,
        "message": message,
        "evidence": _clip(evidence),
        "hard_block": True,
    }


def _hard_hits(html: str) -> List[Dict[str, Any]]:
    """检测三类硬阻断：路径越界、内网/本机敏感地址、明显外发凭据。"""
    text = html or ""
    hits: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str]] = set()

    def add(rule: str, category: str, message: str, evidence: str) -> None:
        key = (rule, _clip(evidence))
        if key in seen:
            return
        seen.add(key)
        hits.append(_hard_finding(rule, category, message, evidence))

    urls: List[str] = []
    for match in _ATTR_URL_RE.finditer(text):
        urls.append(match.group(1) or match.group(2) or "")
    for match in _CSS_URL_RE.finditer(text):
        urls.append(match.group(1) or "")
    for url in urls:
        if _PATH_TRAVERSAL_RE.search(url):
            add(
                "path_traversal",
                "path_traversal",
                "资源地址试图越出工作区目录（路径穿越或本地文件协议）。",
                url,
            )
        if _INTERNAL_HOST_RE.search(url) or _normalize_url(url).startswith(
            ("//localhost", "//127.", "//10.", "//192.168.")
        ):
            add(
                "internal_address",
                "internal_address",
                "页面访问本机或内网敏感地址，可能被用于探测内网服务。",
                url,
            )

    for match in _FORM_RE.finditer(text):
        action = match.group("url") or ""
        body = match.group("body") or ""
        if _is_absolute_url(action) and _SENSITIVE_INPUT_RE.search(body):
            add(
                "credential_exfiltration",
                "credential_exfiltration",
                "表单把密码/凭据类输入提交到外部地址，存在明显外发凭据风险。",
                f"<form action={action}>",
            )

    for match in _SCRIPT_RE.finditer(text):
        body = match.group("body") or ""
        if _CREDENTIAL_READ_RE.search(body) and _OUTBOUND_RE.search(body):
            add(
                "credential_exfiltration",
                "credential_exfiltration",
                "脚本读取 Cookie/本地存储并发送到外部地址，存在明显外发凭据风险。",
                "<script>…document.cookie/localStorage + 外部请求…</script>",
            )
    return hits


def scan_manual_edit(html: str, *, mode: Optional[str] = None) -> Dict[str, Any]:
    """手动编辑专用安全扫描：默认 warn，命中只警告并记录；block 模式只阻断三类。

    返回 ``mode/blocked/hard_block_hits/warnings/counts``。``blocked`` 仅在
    block 模式且命中三类硬阻断时为 True；其余规则永远只警告。
    """
    active_mode = (mode or manual_edit_security_mode()).strip().lower()
    if active_mode not in (MODE_WARN, MODE_BLOCK):
        active_mode = MODE_WARN
    generic = scan_artifact(html or "", source="manual_edit")
    warnings: List[Dict[str, Any]] = []
    for item in generic.get("findings") or []:
        warnings.append({**item, "hard_block": False, "category": item.get("category", "")})
    hits = _hard_hits(html or "")
    warning_keys = {(item.get("rule"), item.get("evidence")) for item in warnings}
    for item in hits:
        key = (item.get("rule"), item.get("evidence"))
        if key not in warning_keys:
            warnings.append(item)
            warning_keys.add(key)
    hard_block_hits = sorted({item["rule"] for item in hits})
    blocked = active_mode == MODE_BLOCK and bool(hard_block_hits)
    counts: Dict[str, int] = {}
    for item in warnings:
        severity = str(item.get("severity") or SEVERITY_LOW)
        counts[severity] = counts.get(severity, 0) + 1
    return {
        "mode": active_mode,
        "blocked": blocked,
        "hard_block_hits": hard_block_hits,
        "warnings": warnings,
        "counts": counts,
        "summary": (
            "手动编辑安全扫描命中硬阻断，已拒绝提交。"
            if blocked
            else (
                f"手动编辑安全扫描有 {len(warnings)} 条提示（{active_mode} 模式，已记录）。"
                if warnings
                else "手动编辑安全扫描无提示。"
            )
        ),
    }


def _flag_values(argv: Sequence[str], *names: str) -> List[str]:
    """兼容 ``--flag=value`` 与 ``--flag value`` 两种写法。"""
    values: List[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        for name in names:
            if token == name and index + 1 < len(argv):
                values.append(argv[index + 1])
                index += 1
                break
            if token.startswith(f"{name}="):
                values.append(token.split("=", 1)[1])
                break
        index += 1
    return values


def _has_flag(argv: Sequence[str], name: str) -> bool:
    return any(token == name or token.startswith(f"{name}=") for token in argv)


def _publish_host(spec: str) -> str:
    spec = spec.strip()
    if spec.startswith("[") and "]" in spec:
        return spec[1 : spec.index("]")]
    parts = spec.split(":")
    # Docker 简写 "8080:80" 不指定主机，等价于绑定全部地址。
    return parts[0] if len(parts) >= 3 else ""


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def evaluate_sandbox_policy(arguments: Sequence[str]) -> Dict[str, Any]:
    """检查实际 ``docker run`` 参数，给出隔离控制项与出站风险。"""
    argv = list(arguments or [])
    findings: List[Dict[str, Any]] = []

    read_only = _has_flag(argv, "--read-only")
    cap_drop_all = any(value.upper() == "ALL" for value in _flag_values(argv, "--cap-drop"))
    security_opts = [value.lower() for value in _flag_values(argv, "--security-opt")]
    no_new_privileges = any("no-new-privileges" in value for value in security_opts)
    network_mode = (_flag_values(argv, "--network") or ["default"])[0].lower()

    cpus = (_flag_values(argv, "--cpus") or [""])[0]
    memory = (_flag_values(argv, "--memory") or [""])[0]
    pids = (_flag_values(argv, "--pids-limit") or [""])[0]
    try:
        cpu_ok = float(cpus) > 0
    except ValueError:
        cpu_ok = False
    try:
        pids_ok = int(pids) > 0
    except ValueError:
        pids_ok = False
    memory_ok = bool(memory and memory.strip())

    publish_values = _flag_values(argv, "-p", "--publish")
    loopback_only = bool(publish_values) and all(
        _publish_host(value) in _LOOPBACK_HOSTS for value in publish_values
    )

    readonly_mounts = any(token.endswith(":ro") for token in argv)
    tmpfs_values = [value for value in _flag_values(argv, "--tmpfs")]
    tmpfs_noexec = any("noexec" in value for value in tmpfs_values)
    auto_remove = _has_flag(argv, "--rm")
    privileged = _has_flag(argv, "--privileged")
    docker_socket = any("/var/run/docker.sock" in token for token in argv)
    cap_added = bool(_flag_values(argv, "--cap-add"))
    seccomp_unconfined = any("seccomp=unconfined" in value for value in security_opts)

    controls = {
        "read_only_rootfs": read_only,
        "cap_drop_all": cap_drop_all,
        "no_new_privileges": no_new_privileges,
        "resource_limits": cpu_ok and memory_ok and pids_ok,
        "loopback_only_port": loopback_only,
        "readonly_mounts": readonly_mounts,
        "tmpfs_noexec": tmpfs_noexec,
        "auto_remove": auto_remove,
        "network_none": network_mode == "none",
        "privileged": privileged,
        "docker_socket_mount": docker_socket,
        "added_capabilities": cap_added,
    }

    if not read_only:
        findings.append(
            _finding(
                "sandbox_missing_readonly_rootfs",
                SEVERITY_HIGH,
                "sandbox",
                "容器根文件系统未只读挂载，运行期可写入并持久化篡改。",
                "--read-only 缺失",
            )
        )
    if not cap_drop_all:
        findings.append(
            _finding(
                "sandbox_missing_cap_drop",
                SEVERITY_HIGH,
                "sandbox",
                "容器未丢弃全部 Linux capability。",
                "--cap-drop=ALL 缺失",
            )
        )
    if not no_new_privileges:
        findings.append(
            _finding(
                "sandbox_missing_no_new_privileges",
                SEVERITY_HIGH,
                "sandbox",
                "容器允许提权（未设置 no-new-privileges）。",
                "--security-opt=no-new-privileges 缺失",
            )
        )
    if not controls["resource_limits"]:
        missing = [
            name
            for name, ok in (("--cpus", cpu_ok), ("--memory", memory_ok), ("--pids-limit", pids_ok))
            if not ok
        ]
        findings.append(
            _finding(
                "sandbox_missing_resource_limits",
                SEVERITY_HIGH,
                "sandbox",
                "容器缺少 CPU/内存/PID 资源限制，可能拖垮宿主。",
                "、".join(missing) + " 缺失或非法",
            )
        )
    if not loopback_only:
        findings.append(
            _finding(
                "sandbox_port_not_loopback",
                SEVERITY_HIGH,
                "sandbox",
                "预览端口未仅绑定 127.0.0.1，可能暴露到局域网或公网。",
                "-p " + ("、".join(publish_values) or "缺失"),
            )
        )
    if not readonly_mounts:
        findings.append(
            _finding(
                "sandbox_missing_readonly_mount",
                SEVERITY_HIGH,
                "sandbox",
                "工作区或配置未以只读方式挂载。",
                ":ro 挂载缺失",
            )
        )
    if not tmpfs_noexec:
        findings.append(
            _finding(
                "sandbox_tmpfs_not_noexec",
                SEVERITY_MEDIUM,
                "sandbox",
                "临时目录未禁止执行，落盘的可执行文件可被运行。",
                "--tmpfs …:noexec 缺失",
            )
        )
    if not auto_remove:
        findings.append(
            _finding(
                "sandbox_missing_auto_remove",
                SEVERITY_LOW,
                "sandbox",
                "容器未设置 --rm，异常退出后可能残留。",
                "--rm 缺失",
            )
        )
    if network_mode in {"host", "container"}:
        findings.append(
            _finding(
                "sandbox_host_network",
                SEVERITY_CRITICAL,
                "sandbox",
                "容器使用宿主/共享网络命名空间，隔离边界失效。",
                f"--network={network_mode}",
            )
        )
    elif network_mode not in {"none"}:
        findings.append(
            _finding(
                "sandbox_outbound_network",
                SEVERITY_MEDIUM,
                "sandbox",
                "静态预览容器具备出站网络能力，可访问外网或宿主可达的内网地址。",
                f"--network={network_mode}",
            )
        )
    if privileged:
        findings.append(
            _finding(
                "sandbox_privileged",
                SEVERITY_CRITICAL,
                "sandbox",
                "容器以 privileged 模式运行，等同于宿主权限。",
                "--privileged",
            )
        )
    if docker_socket:
        findings.append(
            _finding(
                "sandbox_docker_socket",
                SEVERITY_CRITICAL,
                "sandbox",
                "容器挂载了 Docker socket，可直接控制宿主容器。",
                "/var/run/docker.sock",
            )
        )
    if cap_added:
        findings.append(
            _finding(
                "sandbox_added_capabilities",
                SEVERITY_HIGH,
                "sandbox",
                "在丢弃全部 capability 后重新授予了额外权限。",
                "--cap-add",
            )
        )
    if seccomp_unconfined:
        findings.append(
            _finding(
                "sandbox_seccomp_unconfined",
                SEVERITY_HIGH,
                "sandbox",
                "容器禁用 seccomp 限制。",
                "seccomp=unconfined",
            )
        )

    return _finalize(
        findings,
        {"controls": controls},
        controls=controls,
        network_mode=network_mode,
    )
