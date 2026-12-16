"""Phase 18 范围 5：Outline 增量补丁与 HTML 分节替换的确定性逻辑。

本模块只做解析、校验与应用，不调用模型；所有失败都以异常返回，由路由决定
是否回退整份生成。稳定标记格式：

    <!-- atoms:section id=hero -->
    <section>...</section>
    <!-- /atoms:section -->
"""
import copy
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from services.studio_validation import validate_artifact_html

MARKER_START = "<!-- atoms:section id={key} -->"
MARKER_END = "<!-- /atoms:section -->"
MAX_PATCH_SECTIONS = 4
MARKER_INSTRUCTION = (
    "产物 HTML 的每个顶层区块必须用稳定注释包裹："
    "`<!-- atoms:section id=稳定键 -->` 开始，`<!-- /atoms:section -->` 结束；"
    "id 在同一产物内唯一，只使用字母、数字、下划线、短横线或中文。"
)

_START_RE = re.compile(
    r"<!--\s*atoms:section\s+id=\"?([A-Za-z0-9_\-\u4e00-\u9fff]+)\"?\s*-->"
)
_END_RE = re.compile(r"<!--\s*/atoms:section\s*-->")
_BLOCK_RE = re.compile(
    r"<!--\s*atoms:section\s+id=\"?([A-Za-z0-9_\-\u4e00-\u9fff]+)\"?\s*-->"
    r"(.*?)"
    r"<!--\s*/atoms:section\s*-->",
    re.DOTALL,
)
_REMOVAL_WORDS = ("删除", "移除", "去掉", "删掉", "不要", "取消", "remove", "delete")

#: 布局/动画类诉求通常落在 <style>/<script>，不在任何 HTML 区块内，
#: 分节替换只能原样返回，必须改为整页重做。
_LAYOUT_WORDS = (
    "对齐", "偏移", "位置", "动画", "挤", "重叠", "左上", "右下",
    "布局", "间距", "尺寸", "错位", "居中", "缩放", "宽高",
    "align", "offset", "animation", "overlap", "layout", "spacing",
)
_WHITESPACE_RUN_RE = re.compile(r"\s+")
_TAG_SPLIT_RE = re.compile(r"(<[^>]*>)")


class OutlinePatchError(ValueError):
    """Outline 补丁解析、校验或应用失败。"""


class SectionMarkerError(ValueError):
    """HTML 稳定标记缺失、嵌套或结构损坏。"""


class SectionPatchError(ValueError):
    """分节替换无法安全应用。"""


@dataclass
class MarkedSection:
    key: str
    start: int
    end: int
    block: str
    inner: str


def parse_marked_sections(html: str) -> List[MarkedSection]:
    """解析带 atoms:section 标记的区块；缺失、嵌套或 id 重复均抛错。"""
    source = html or ""
    starts = list(_START_RE.finditer(source))
    ends = list(_END_RE.finditer(source))
    if not starts or not ends:
        raise SectionMarkerError("missing_markers")
    if len(starts) != len(ends):
        raise SectionMarkerError("unbalanced_markers")

    sections: List[MarkedSection] = []
    for match in _BLOCK_RE.finditer(source):
        key = match.group(1)
        sections.append(
            MarkedSection(
                key=key,
                start=match.start(),
                end=match.end(),
                block=match.group(0),
                inner=match.group(2),
            )
        )
    if len(sections) != len(starts):
        raise SectionMarkerError("nested_or_malformed_markers")
    keys = [section.key for section in sections]
    if len(keys) != len(set(keys)):
        raise SectionMarkerError("duplicate_section_id")
    return sections


def has_valid_section_markers(html: str) -> bool:
    try:
        parse_marked_sections(html)
    except SectionMarkerError:
        return False
    return True


_ID_ATTR_RE = re.compile(r"""\bid\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_ELEMENT_ID_RE = re.compile(
    r"""\bid\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", re.IGNORECASE
)
_SECTION_TAG_RE = re.compile(r"<(/?)(section)\b[^>]*>", re.IGNORECASE)
_HEADING_RE = re.compile(r"<h[1-3][^>]*>(.*?)</h[1-3]>", re.IGNORECASE | re.DOTALL)
_MAIN_RE = re.compile(r"<main\b[^>]*>.*?</main>", re.IGNORECASE | re.DOTALL)
_BODY_RE = re.compile(r"(<body\b[^>]*>)(.*?)(</body>)", re.IGNORECASE | re.DOTALL)


def _marker_key(raw: str, fallback: str) -> str:
    key = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "-", raw or "").strip("-")
    return key or fallback


def _dedupe_key(key: str, used: set) -> str:
    candidate = key
    index = 2
    while candidate in used:
        candidate = f"{key}-{index}"
        index += 1
    used.add(candidate)
    return candidate


def _wrap_blocks(html: str, spans: List[Tuple[int, int, str]]) -> str:
    used: set = set()
    replacements = []
    for index, (start, end, block) in enumerate(spans, start=1):
        opening = block[: block.find(">") + 1]
        match = _ID_ATTR_RE.search(opening)
        heading = _HEADING_RE.search(block)
        fallback = f"section-{index}"
        raw_key = match.group(1) if match else (heading.group(1) if heading else fallback)
        key = _dedupe_key(_marker_key(raw_key, fallback), used)
        replacement = (
            f"{MARKER_START.format(key=key)}\n{block}\n{MARKER_END}"
        )
        replacements.append((start, end, replacement))
    result = html
    for start, end, replacement in sorted(replacements, key=lambda item: item[0], reverse=True):
        result = result[:start] + replacement + result[end:]
    return result


def ensure_section_markers(html: str) -> str:
    """历史旧版本懒适配：按顶层 section/main/body 确定性补稳定标记。

    只在 revision 需要分节替换时调用；无法安全识别结构时抛 SectionMarkerError，
    由调用方回退整份生成。
    """
    if has_valid_section_markers(html):
        return html

    starts: List[int] = []
    spans: List[Tuple[int, int, str]] = []
    depth = 0
    for match in _SECTION_TAG_RE.finditer(html):
        if match.group(1):
            if depth:
                depth -= 1
                if depth == 0 and starts:
                    start = starts.pop()
                    spans.append((start, match.end(), html[start:match.end()]))
            continue
        if depth == 0:
            starts.append(match.start())
        depth += 1
    if depth != 0 or starts:
        raise SectionMarkerError("unbalanced_legacy_sections")

    if spans:
        result = _wrap_blocks(html, spans)
    else:
        main = _MAIN_RE.search(html)
        if main:
            result = _wrap_blocks(html, [(main.start(), main.end(), main.group(0))])
        else:
            body = _BODY_RE.search(html)
            if not body:
                raise SectionMarkerError("legacy_structure_unknown")
            block = body.group(2)
            if not block.strip():
                raise SectionMarkerError("legacy_body_empty")
            wrapped = f"{MARKER_START.format(key='main')}\n{block}\n{MARKER_END}"
            result = html[: body.start(2)] + wrapped + html[body.end(2) :]

    try:
        parse_marked_sections(result)
        validate_artifact_html(result)
    except (SectionMarkerError, ValueError) as exc:
        raise SectionMarkerError("legacy_marker_injection_failed") from exc
    return result


def section_key(section: Dict[str, Any], index: int) -> str:
    """优先使用显式 key，否则从 name 推导；中英文都保留为标记 id。"""
    raw = str(section.get("key") or "").strip()
    if not raw:
        raw = str(section.get("name") or "").strip()
    key = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "-", raw).strip("-")
    return key or f"section-{index}"


def ensure_outline_keys(outline: Dict[str, Any]) -> Dict[str, Any]:
    """复制 Outline 并为每个 section 补齐稳定 key，重复 key 自动追加序号。"""
    result = copy.deepcopy(outline or {})
    seen: Dict[str, int] = {}
    sections: List[Dict[str, Any]] = []
    for index, section in enumerate(result.get("sections") or [], start=1):
        if not isinstance(section, dict):
            continue
        item = copy.deepcopy(section)
        key = section_key(item, index)
        if key in seen:
            seen[key] += 1
            key = f"{key}-{seen[key]}"
        else:
            seen[key] = 1
        item["key"] = key
        sections.append(item)
    result["sections"] = sections
    return result


def _section_map(outline: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {section["key"]: section for section in ensure_outline_keys(outline)["sections"]}


_NORM_MATCH_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")


def _match_token(value: Any) -> str:
    """归一化 key/名称用于目标匹配：忽略大小写、空白与标点。"""
    return _NORM_MATCH_RE.sub("", str(value or "").strip().lower())


def _section_match_tokens(section: Dict[str, Any]) -> set:
    tokens = set()
    for field in ("key", "name", "title"):
        token = _match_token(section.get(field))
        if token:
            tokens.add(token)
    return tokens


def resolve_update_key(
    parent: Dict[str, Dict[str, Any]], raw: Dict[str, Any]
) -> Tuple[Optional[str], Optional[str]]:
    """把找不到的 update key 映射到父区块；只在唯一匹配时返回 (key, 匹配方式)。

    匹配顺序：归一化 key → 归一化名称/标题 → 操作 section 的归一化名称/标题。
    多个父区块命中同一名称时视为歧义，不做猜测。
    """
    raw_key = _match_token(raw.get("key"))
    if raw_key:
        candidates = [
            key for key, section in parent.items() if raw_key in _section_match_tokens(section)
        ]
        if len(candidates) == 1:
            return candidates[0], "normalized_key"
    section = raw.get("section")
    if isinstance(section, dict):
        for field in ("name", "title"):
            needle = _match_token(section.get(field))
            if not needle:
                continue
            candidates = [
                key for key, item in parent.items() if needle in _section_match_tokens(item)
            ]
            if len(candidates) == 1:
                return candidates[0], f"section_{field}"
    return None, None


def _removal_requested(requirement: str, key: str, name: str) -> bool:
    text = (requirement or "").lower()
    if not any(word.lower() in text for word in _REMOVAL_WORDS):
        return False
    return key.lower() in text or (name and name.lower() in text)


def validate_outline_patch(
    parent_outline: Dict[str, Any],
    payload: Any,
    requirement: str,
    *,
    audit: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """校验模型返回的 add/update/remove 操作；不合法时抛 OutlinePatchError。

    ``audit`` 非空时，每次名称/key 映射都会立即追加进去；即使后续操作校验失败，
    路由仍能把已经发生的映射写入 manifest 或日志。
    """
    raw_operations = payload.get("operations") if isinstance(payload, dict) else payload
    if not isinstance(raw_operations, list) or not raw_operations:
        raise OutlinePatchError("operations_required")

    parent = _section_map(parent_outline)
    seen: set = set()
    operations: List[Dict[str, Any]] = []
    for raw in raw_operations:
        if not isinstance(raw, dict):
            raise OutlinePatchError("operation_not_object")
        op = str(raw.get("op") or "").strip().lower()
        original_key = str(raw.get("key") or "").strip()
        key = original_key
        key_mapping: Optional[Dict[str, str]] = None
        if op not in {"add", "update", "remove"}:
            raise OutlinePatchError("unsupported_operation")
        if not key:
            raise OutlinePatchError("operation_key_required")
        if op == "update" and key not in parent:
            # 模型偶尔把 key 写成区块名称；唯一命中父区块时映射过去，不静默丢弃。
            mapped, matched_by = resolve_update_key(parent, raw)
            if mapped:
                key_mapping = {
                    "from": original_key,
                    "to": mapped,
                    "matched_by": matched_by or "",
                }
                if audit is not None:
                    audit.append(key_mapping)
                key = mapped
        if key in seen:
            raise OutlinePatchError("duplicate_operation_key")
        seen.add(key)

        if op == "add":
            if key in parent:
                raise OutlinePatchError("add_key_exists")
            section = raw.get("section")
            if not isinstance(section, dict) or not str(section.get("name") or "").strip():
                raise OutlinePatchError("add_section_required")
        elif op == "update":
            if key not in parent:
                raise OutlinePatchError("update_key_missing")
            section = raw.get("section")
            if not isinstance(section, dict) or not str(section.get("name") or "").strip():
                raise OutlinePatchError("update_section_required")
        else:
            if key not in parent:
                raise OutlinePatchError("remove_key_missing")
            if not _removal_requested(requirement, key, str(parent[key].get("name") or "")):
                raise OutlinePatchError("remove_not_explicit")
            section = None

        operations.append(
            {
                "op": op,
                "key": key,
                "section": copy.deepcopy(section) if section is not None else None,
                "reason": str(raw.get("reason") or "").strip(),
                "key_mapping": key_mapping,
            }
        )
    return operations


def apply_outline_patch(
    parent_outline: Dict[str, Any],
    operations: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """把已校验的补丁确定性应用到父 Outline，保留未受影响区块。"""
    result = ensure_outline_keys(parent_outline)
    sections = result["sections"]
    index_by_key = {section["key"]: index for index, section in enumerate(sections)}
    for operation in operations:
        op = operation["op"]
        key = operation["key"]
        if op == "add":
            section = copy.deepcopy(operation["section"] or {})
            section["key"] = key
            sections.append(section)
            index_by_key[key] = len(sections) - 1
        elif op == "update":
            if key not in index_by_key:
                raise OutlinePatchError("update_key_missing")
            section = copy.deepcopy(operation["section"] or {})
            section["key"] = key
            sections[index_by_key[key]] = section
        else:
            if key not in index_by_key:
                raise OutlinePatchError("remove_key_missing")
            del sections[index_by_key[key]]
            index_by_key = {item["key"]: index for index, item in enumerate(sections)}
    if not sections:
        raise OutlinePatchError("outline_empty_after_patch")
    result["sections"] = sections
    return result


def diff_outline(parent_outline: Dict[str, Any], current_outline: Dict[str, Any]) -> List[Dict[str, Any]]:
    """比较父/当前 Outline，生成 add/update/remove 操作。"""
    parent = _section_map(parent_outline)
    current = _section_map(current_outline)
    operations: List[Dict[str, Any]] = []
    for key, section in current.items():
        if key not in parent:
            operations.append({"op": "add", "key": key, "section": section, "reason": "outline diff"})
        elif json.dumps(parent[key], ensure_ascii=False, sort_keys=True) != json.dumps(
            section, ensure_ascii=False, sort_keys=True
        ):
            operations.append({"op": "update", "key": key, "section": section, "reason": "outline diff"})
    for key, section in parent.items():
        if key not in current:
            operations.append({"op": "remove", "key": key, "section": section, "reason": "outline diff"})
    return operations


def requires_full_rebuild(*texts: Any) -> bool:
    """需求是否属于布局/动画类；这类修改不能只靠 HTML 区块补丁完成。"""
    lowered = " ".join(str(text or "") for text in texts).lower()
    return any(word in lowered for word in _LAYOUT_WORDS)


def normalize_html(html: str) -> str:
    """忽略无意义空白的归一化，只用于判断内容是否真的发生变化。

    标签原样保留；文本节点折叠空白并去掉首尾空白，空白-only 文本节点丢弃。
    这样重排缩进、换行不会被视为修改，而正文内容的增删改仍可识别。
    """
    parts = []
    for token in _TAG_SPLIT_RE.split(html or ""):
        if not token:
            continue
        if token.startswith("<"):
            parts.append(token)
            continue
        text = _WHITESPACE_RUN_RE.sub(" ", token).strip()
        if text:
            parts.append(text)
    return "".join(parts)


def is_unchanged_html(parent_html: str, result_html: str) -> bool:
    """补丁结果与父 HTML 规范化后相同，说明模型没有产生任何实际修改。"""
    return normalize_html(parent_html) == normalize_html(result_html)


def parse_section_fragments(raw: str) -> Dict[str, str]:
    """解析模型返回的替换块；只允许标记块和空白，其他文本视为污染。"""
    text = (raw or "").strip()
    fence = re.search(r"```(?:html)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    sections = parse_marked_sections(text)
    residue = _BLOCK_RE.sub("", text).strip()
    if residue:
        raise SectionPatchError("fragment_contains_extra_text")
    return {section.key: section.block for section in sections}


def extract_design_tokens(html: str) -> str:
    """从父产物提取必要设计令牌，避免整页样式重发。"""
    blocks = re.findall(r":root\s*\{([^}]*)\}", html or "", re.DOTALL)
    if not blocks:
        return ""
    text = "\n".join(f":root {{{block.strip()}}}" for block in blocks)
    return text[:2000]


_REFERENCE_PATTERNS = (
    r"""href\s*=\s*["']#\s*{id}(?![\w-])""",
    r"""getElementById\(\s*["']{id}["']\s*\)""",
    r"""querySelector(?:All)?\(\s*["']#\s*{id}(?![\w-])""",
    r"""\$\(\s*["']#\s*{id}(?![\w-])""",
    r"""aria-controls\s*=\s*["']{id}["']""",
    r"""data-(?:target|bs-target)\s*=\s*["']#\s*{id}(?![\w-])""",
)


def removed_element_ids(parent_html: str, operations: Sequence[Dict[str, Any]]) -> set:
    """收集被删除标记块自身及其内部元素的 id，供悬空引用检查。"""
    parent_map = {section.key: section for section in parse_marked_sections(parent_html)}
    ids: set = set()
    for operation in operations:
        if operation.get("op") != "remove":
            continue
        section = parent_map.get(str(operation.get("key") or ""))
        if section is None:
            continue
        ids.add(section.key)
        for match in _ELEMENT_ID_RE.finditer(section.block):
            ids.add(match.group(1) or match.group(2))
    return ids


def find_dangling_references(html: str, ids: Iterable[str]) -> set:
    """查找删除后仍指向被删 id 的导航、aria、data-target 或 JS 选择器。"""
    found: set = set()
    for element_id in ids:
        escaped = re.escape(element_id)
        for pattern in _REFERENCE_PATTERNS:
            if re.search(pattern.format(id=escaped), html, re.IGNORECASE):
                found.add(element_id)
                break
    return found


def apply_section_patch(
    parent_html: str,
    fragments: Dict[str, str],
    operations: Sequence[Dict[str, Any]],
) -> str:
    """把替换块确定性应用到父 HTML；任一结构校验失败即抛错。"""
    parent_sections = parse_marked_sections(parent_html)
    parent_map = {section.key: section for section in parent_sections}
    if len(parent_map) != len(parent_sections):
        raise SectionPatchError("duplicate_parent_section")

    expected_keys = set()
    remove_keys = set()
    for operation in operations:
        op = operation["op"]
        key = operation["key"]
        if op == "remove":
            if key not in parent_map:
                raise SectionPatchError("remove_key_missing")
            remove_keys.add(key)
            expected_keys.add(key)
        elif op == "update":
            if key not in parent_map or key not in fragments:
                raise SectionPatchError("update_fragment_missing")
            expected_keys.add(key)
        elif op == "add":
            if key in parent_map or key not in fragments:
                raise SectionPatchError("add_fragment_missing")
            expected_keys.add(key)
        else:
            raise SectionPatchError("unsupported_operation")
    unexpected = set(fragments) - expected_keys
    if unexpected:
        raise SectionPatchError("unexpected_fragment")

    replacements: List[Tuple[int, int, str]] = []
    for section in parent_sections:
        if section.key in remove_keys:
            replacements.append((section.start, section.end, ""))
        elif section.key in fragments:
            replacements.append((section.start, section.end, fragments[section.key]))

    added = "".join(
        fragments[operation["key"]]
        for operation in operations
        if operation["op"] == "add" and operation["key"] in fragments
    )
    if added:
        anchor = "</main>" if "</main>" in parent_html.lower() else "</body>"
        position = parent_html.lower().rfind(anchor)
        if position < 0:
            raise SectionPatchError("insert_anchor_missing")
        replacements.append((position, position, added))

    result = parent_html
    for start, end, replacement in sorted(replacements, key=lambda item: item[0], reverse=True):
        result = result[:start] + replacement + result[end:]

    try:
        validate_artifact_html(result)
    except ValueError as exc:
        raise SectionPatchError("patched_html_invalid") from exc

    try:
        result_sections = parse_marked_sections(result)
    except SectionMarkerError as exc:
        # 补丁结果丢了标记或标记不平衡：按补丁失败处理，绝不能当成合法产物
        # 进入功能覆盖检查（否则会被解读为大量功能被移除）。
        raise SectionPatchError(f"patched_markers_invalid:{exc}") from exc
    result_map = {section.key: section for section in result_sections}
    for key in remove_keys:
        if key in result_map:
            raise SectionPatchError("remove_not_applied")
    for operation in operations:
        key = operation["key"]
        if operation["op"] in {"add", "update"} and key not in result_map:
            raise SectionPatchError("replacement_not_applied")
    unaffected = set(parent_map) - remove_keys - set(fragments)
    for key in unaffected:
        if key not in result_map or result_map[key].block != parent_map[key].block:
            raise SectionPatchError("unaffected_section_changed")
    dangling = find_dangling_references(result, removed_element_ids(parent_html, operations))
    if dangling:
        raise SectionPatchError("dangling_references:" + ",".join(sorted(dangling)))
    return result
