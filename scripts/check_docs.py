#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Atoms 2.0 文档一致性检查（只读）。

按 docs/README.md、docs/状态/当前状态.md、docs/工程规范/命名规范.md、
docs/决策记录/README.md 中已定的规则，对 docs/ 下的 Markdown 文档做最小集
一致性检查。只报告，不修改任何文件。

检查项（规则编号）：
  LINK    相对链接可解析（目标文件存在），锚点能在目标文件的标题里找到
  REF     被引用的编号（RQ/ADR/BUG/TEST）存在对应对象
  DUP     同类编号不重复指向不同对象
  INDEX   docs 下除归档外的文档都能从 docs/README.md 索引到达（索引里无多余条目
          由 LINK 规则覆盖，即索引指向不存在的文件会作为死链报出）
  HEADER  文档头部「用途/状态/更新日期/维护者」四字段齐全

排除项：
  - docs/archive/：历史快照，允许死链，不参与任何检查（可被链接，但不扫描）。
  - docs/状态/验证记录/：使用自有记录格式（见 验证记录/README.md），不参与 HEADER。

用法：
  python scripts/check_docs.py [docs_dir] [--strict]

  docs_dir  文档根目录，默认当前目录下的 docs/。
  --strict  问题按「错误」级别标注（供将来把规则设为阻断门禁）；默认按「警告」。

退出码：0 = 全部通过（无问题）；1 = 存在至少一个问题。
"""

import argparse
import os
import posixpath
import re
import sys
from collections import defaultdict, deque

PREFIXES = ("RQ", "ADR", "BUG", "TEST")
HEADER_FIELDS = ("用途", "状态", "更新日期", "维护者")
ROOT_INDEX = "README.md"
EXCLUDED_HEADER_DIR = "状态/验证记录"

NUM_RE = re.compile(r"\b(RQ|ADR|BUG|TEST)-(\d{4})\b")
LINK_RE = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)\)")
ADR_FILE_RE = re.compile(r"^(.*/)?(RQ|ADR|BUG|TEST)-(\d{4})-[^/]+\.md$")


def read_text(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def rel_to_abs(docs_root, rel):
    return os.path.join(docs_root, *rel.split("/"))


def iter_md_files(docs_root):
    """遍历 docs 下所有 .md 文件（排除 archive/），返回 (相对路径, 绝对路径)。"""
    for dirpath, dirnames, filenames in os.walk(docs_root):
        if "archive" in dirnames:
            dirnames.remove("archive")
        rel_dir = os.path.relpath(dirpath, docs_root)
        if rel_dir == ".":
            rel_dir = ""
        rel_dir = rel_dir.replace("\\", "/")
        for fn in sorted(filenames):
            if not fn.endswith(".md"):
                continue
            rel = (rel_dir + "/" + fn) if rel_dir else fn
            yield rel, os.path.join(dirpath, fn)


def slugify(heading):
    """按 GitHub 风格由标题文本生成锚点 slug。"""
    s = heading.lower()
    s = re.sub(r"`([^`]*)`", r"\1", s)                 # 行内代码
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)          # 图片
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)      # 链接
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)            # 加粗
    s = re.sub(r"\*([^*]+)\*", r"\1", s)                # 斜体
    s = re.sub(r"[^\w\s-]", "", s, flags=re.UNICODE)    # 去标点（保留汉字/字母/数字）
    s = re.sub(r"\s+", "-", s)                          # 空白转连字符
    return s.strip("-")


def resolve_link(cur_rel, url):
    """解析相对链接，返回 (target_rel 或 None, fragment 或 None)。

    target_rel 为 None 表示该链接不属于文档内相对 .md 链接（如外链/绝对路径/非 .md）。
    """
    if "://" in url or url.startswith("mailto:"):
        return None, None
    path, _sep, frag = url.partition("#")
    if not path:
        return cur_rel, frag or None
    if not path.endswith(".md"):
        return None, None
    cur_dir = posixpath.dirname(cur_rel)
    target = posixpath.normpath(posixpath.join(cur_dir, path))
    return target, frag or None


def parse_file(text):
    """解析单个文档，返回 (slugs 集合, links 列表, numbers 列表)。"""
    slugs = set()
    links = []   # (行号, url)
    numbers = []  # (行号, 前缀, 编号)
    in_fence = False
    for lineno, raw in enumerate(text.split("\n"), 1):
        stripped = raw.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^(#{1,6})\s+(.*?)\s*$", raw)
        if m:
            slugs.add(slugify(m.group(2)))
            continue
        code_stripped = re.sub(r"`[^`]*`", "", raw)
        for lm in LINK_RE.finditer(code_stripped):
            if lm.group(1):  # 图片
                continue
            links.append((lineno, lm.group(3)))
        for nm in NUM_RE.finditer(raw):
            numbers.append((lineno, nm.group(1), nm.group(2)))
    return slugs, links, numbers


def check_header(rel, text):
    """返回缺失的四字段列表（文档头部，位于首个二级标题之前，最多扫 30 行）。"""
    if rel.startswith(EXCLUDED_HEADER_DIR + "/"):
        return []
    fields = set()
    for lineno, raw in enumerate(text.split("\n"), 1):
        if lineno > 30 or re.match(r"^##\s", raw):
            break
        m = re.match(r"^\s*-\s*([^\s：:]+)\s*[：:]\s*(.*)$", raw)
        if m:
            fields.add(m.group(1).strip())
    return [f for f in HEADER_FIELDS if f not in fields]


def parse_index_ids(text):
    """从 初始清单 表格行提取 ADR 编号（第一列）。"""
    ids = []
    for raw in text.split("\n"):
        m = re.match(r"^\|\s*(ADR)-(\d{4})\s*\|", raw)
        if m:
            ids.append((m.group(1), m.group(2)))
    return ids


def collect_defined_numbers(files, texts):
    """返回已定义编号集合 {(前缀, 编号), ...}（来自文件名与 初始清单 表格）。"""
    defined = set()
    for rel in files:
        m = ADR_FILE_RE.match(rel)
        if m:
            defined.add((m.group(2), m.group(3)))
    idx_rel = "决策记录/初始清单.md"
    if idx_rel in texts:
        defined.update(parse_index_ids(texts[idx_rel]))
    return defined


def main(argv=None):
    ap = argparse.ArgumentParser(description="Atoms 2.0 文档一致性检查（只读）")
    ap.add_argument("docs_dir", nargs="?", default="docs", help="文档根目录，默认 docs/")
    ap.add_argument("--strict", action="store_true",
                    help="问题按「错误」级别标注（供将来设阻断门禁）")
    args = ap.parse_args(argv)

    docs_root = os.path.abspath(args.docs_dir)
    if not os.path.isdir(docs_root):
        print(f"[错误] 文档目录不存在：{docs_root}")
        return 1

    files = {}
    texts = {}
    slugs = {}
    links = {}
    numbers = {}
    header_missing = {}

    for rel, abs_path in iter_md_files(docs_root):
        text = read_text(abs_path)
        files[rel] = abs_path
        texts[rel] = text
        slugs[rel], links[rel], numbers[rel] = parse_file(text)
        header_missing[rel] = check_header(rel, text)

    findings = []  # (rel, line, rule, message)

    # C1 LINK / ANCHOR
    for rel in sorted(files):
        for lineno, url in links[rel]:
            target, frag = resolve_link(rel, url)
            if target is None:
                continue
            if not os.path.isfile(rel_to_abs(docs_root, target)):
                findings.append((rel, lineno, "LINK", f"链接目标文件不存在：{url}"))
                continue
            if frag and target in slugs and frag not in slugs[target]:
                findings.append((rel, lineno, "ANCHOR",
                                 f"锚点不存在：{url}（目标 {target} 无标题 #{frag}）"))

    # C2 REF
    defined = collect_defined_numbers(files, texts)
    for rel in sorted(files):
        for lineno, prefix, num in numbers[rel]:
            if (prefix, num) not in defined:
                findings.append((rel, lineno, "REF",
                                 f"引用的编号 {prefix}-{num} 不存在对应对象"))

    # C3 DUP
    file_defs = defaultdict(list)
    for rel in files:
        m = ADR_FILE_RE.match(rel)
        if m:
            file_defs[(m.group(2), m.group(3))].append(rel)
    for (prefix, num), rels in sorted(file_defs.items()):
        if len(set(rels)) > 1:
            findings.append((sorted(rels)[0], 1, "DUP",
                             f"编号 {prefix}-{num} 重复：被多个文件定义（{', '.join(sorted(rels))}）"))
    idx_rel = "决策记录/初始清单.md"
    if idx_rel in texts:
        seen = {}
        for prefix, num in parse_index_ids(texts[idx_rel]):
            key = (prefix, num)
            if key in seen:
                findings.append((idx_rel, 1, "DUP", f"编号 {prefix}-{num} 在清单中重复"))
            seen[key] = True

    # C4 INDEX（缺项，从 ROOT_INDEX 可达性）
    reachable = {ROOT_INDEX}
    queue = deque([ROOT_INDEX])
    while queue:
        cur = queue.popleft()
        for _lineno, url in links.get(cur, []):
            target, _frag = resolve_link(cur, url)
            if target is None or target in reachable or target not in files:
                continue
            reachable.add(target)
            queue.append(target)
    for rel in sorted(files):
        if rel not in reachable:
            findings.append((rel, 1, "INDEX", "未登记到索引：从 docs/README.md 不可达"))

    # C5 HEADER
    for rel in sorted(files):
        missing = header_missing[rel]
        if missing:
            findings.append((rel, 1, "HEADER", f"头部缺少字段：{', '.join(missing)}"))

    # 输出
    level = "错误" if args.strict else "警告"
    findings.sort()
    for rel, lineno, rule, msg in findings:
        print(f"{rel}:{lineno}: [{rule}] {msg}")

    by_rule = defaultdict(int)
    for _rel, _lineno, rule, _msg in findings:
        by_rule[rule] += 1

    total = len(findings)
    if total == 0:
        print("检查通过：未发现问题。")
        return 0
    summary = "，".join(f"{r}: {by_rule[r]}" for r in sorted(by_rule))
    print(f"\n共 {total} 个问题（{summary}）")
    print(f"级别：{level}（{'阻断' if args.strict else '警告'}）。退出码 {1 if total else 0}。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
