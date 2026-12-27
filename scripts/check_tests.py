#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Atoms 2.0 测试映射与覆盖率检查（只读）。

实现四条规则：
  missing   缺镜像测试：非豁免生产模块没有对应 ``test_`` 镜像文件。
  orphan    孤儿测试：``test_`` 文件没有对应生产模块。
  changed   改了生产但没改镜像测试（只提示，永远不阻断）。
  coverage  覆盖率低于基线。

模式：
  - 报告模式（默认）：全部发现按「警告」输出，退出码 0。
  - 强制模式（``--enforce``）：``--enforce-rules`` 列出的规则按「错误」输出，
    命中即退出码 1；未列出的规则仍按「警告」。
  - 默认不强制任何规则，避免 1.x 平铺结构上线即全红；结构迁移完成后逐步放开。

用法：
  python scripts/check_tests.py [选项]

关键选项：
  --src-root          生产代码根目录（默认 app/backend）
  --tests-root        测试根目录（默认 app/backend/tests）
  --categories        测试分类子目录（默认 unit,integration,e2e）
  --mirror-categories 参与一一对应镜像的分类（默认 unit）
  --exempt            豁免清单 JSON（默认 app/backend/tests/exemptions.json）
  --baseline          覆盖率基线 JSON（默认 app/backend/coverage_baseline.json）
  --coverage          实测覆盖率 JSON（缺省则跳过 coverage 规则）
  --changed-files     改动文件清单（每行一个路径；用于 changed 规则）
  --changed-base      git diff 基准（默认 HEAD，取 ``git diff --name-only`` 结果）
  --src-exclude       生产扫描排除 glob，逗号分隔
  --enforce           进入强制模式
  --enforce-rules     强制规则列表，逗号分隔（默认 missing,orphan,coverage）
  --enforce-prefixes  强制范围收窄：逗号分隔的模块前缀（相对 src 根）。
                      仅匹配前缀的模块参与强制，其余仍按警告；为空则不限范围。
                      用于「新模块先强制、1.x 遗留先只警告」的渐进收编。

退出码：0 = 通过；1 = 强制规则命中（仅 --enforce 时可能为 1）。
"""

import argparse
import fnmatch
import json
import os
import posixpath
import subprocess
import sys

RULES = ("missing", "orphan", "changed", "coverage")
DEFAULT_ENFORCE = ("missing", "orphan", "coverage")


def to_posix(rel):
    return rel.replace(os.sep, "/")


def iter_py(root, exclude_globs):
    """遍历 root 下所有 .py，返回相对路径列表（posix），跳过 __init__ 与排除项。"""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            if fn == "__init__.py":
                continue
            rel = to_posix(os.path.relpath(os.path.join(dirpath, fn), root))
            if any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(rel, g + "/*")
                   for g in exclude_globs):
                continue
            out.append(rel)
    return out


def load_json(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (ValueError, OSError):
        return None


def exempt_match(rel, exempt):
    """rel 是否命中豁免清单（键为 glob 或目录前缀）。"""
    if not exempt:
        return False
    for pattern in exempt:
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(rel, pattern + "/*"):
            return True
        if rel.startswith(pattern.rstrip("/") + "/"):
            return True
    return False


def module_rel(py_rel):
    """core/calc.py -> core/calc（模块键，不含 .py）。"""
    return py_rel[:-3] if py_rel.endswith(".py") else py_rel


def in_scope(rel, prefixes):
    """rel 是否命中任一前缀（前缀可为目录或文件前缀）。空前缀视为不限范围。"""
    if not prefixes:
        return True
    return any(rel == p or rel.startswith(p + "/") for p in prefixes)


def mirror_test_rel(module_rel, category):
    """core/calc + unit -> unit/core/test_calc.py。"""
    d, name = posixpath.split(module_rel)
    return posixpath.join(category, d, "test_" + name + ".py")


def prod_rel_from_test(test_rel, category):
    """unit/core/test_calc.py -> core/calc（相对 src 的 .py 路径）。"""
    prefix = category + "/"
    if not test_rel.startswith(prefix):
        return None
    sub = test_rel[len(prefix):]
    d, name = posixpath.split(sub)
    if not name.startswith("test_") or not name.endswith(".py"):
        return None
    mod = name[len("test_"):-len(".py")]
    return posixpath.join(d, mod + ".py")


def normalize_coverage(data, src_root):
    """把 coverage.py 的 json 输出（{"files": {...}}）归一成 {rel: {lines, branches}}。

    百分比按文件计；无分支的文件视为分支覆盖 100%（没有可遗漏的分支）。
    """
    if not isinstance(data, dict) or "files" not in data:
        return data
    out = {}
    for path, info in data.get("files", {}).items():
        s = info.get("summary", {}) if isinstance(info, dict) else {}
        lines = s.get("percent_covered")
        nb = s.get("num_branches", 0)
        cb = s.get("covered_branches", 0)
        branches = round(cb * 100.0 / nb, 1) if nb else 100.0
        p = path.replace("\\", "/")
        if os.path.isabs(p) or (len(p) > 1 and p[1] == ":"):
            rel = to_posix(os.path.relpath(os.path.abspath(p), src_root))
        else:
            # coverage.py 的路径相对其运行目录（= src_root），直接使用
            rel = p
        if rel.startswith(".."):
            continue
        out[rel] = {"lines": lines, "branches": branches}
    return out


def git_changed(base):
    try:
        out = subprocess.run(
            ["git", "diff", "--name-only", base],
            capture_output=True, text=True, check=True,
        )
        return [to_posix(l.strip()) for l in out.stdout.splitlines() if l.strip()]
    except Exception:
        return []


def main(argv=None):
    ap = argparse.ArgumentParser(description="Atoms 2.0 测试映射与覆盖率检查（只读）")
    ap.add_argument("--src-root", default="app/backend")
    ap.add_argument("--tests-root", default="app/backend/tests")
    ap.add_argument("--categories", default="unit,integration,e2e")
    ap.add_argument("--mirror-categories", default="unit")
    ap.add_argument("--exempt", default="app/backend/tests/exemptions.json")
    ap.add_argument("--baseline", default="app/backend/coverage_baseline.json")
    ap.add_argument("--coverage", default=None)
    ap.add_argument("--changed-files", default=None)
    ap.add_argument("--changed-base", default="HEAD")
    ap.add_argument("--src-exclude", default=".venv,alembic,lambda_handler.py,data_models,tests,testing")
    ap.add_argument("--enforce", action="store_true")
    ap.add_argument("--enforce-rules", default=None)
    ap.add_argument("--enforce-prefixes", default=None)
    args = ap.parse_args(argv)

    src_root = os.path.abspath(args.src_root)
    tests_root = os.path.abspath(args.tests_root)
    categories = [c for c in args.categories.split(",") if c]
    mirror_categories = [c for c in args.mirror_categories.split(",") if c]
    exclude_globs = [g for g in args.src_exclude.split(",") if g]
    enforce_rules = (args.enforce_rules or ",".join(DEFAULT_ENFORCE)).split(",")
    enforce_rules = [r for r in enforce_rules if r in RULES]
    enforce_prefixes = [p for p in (args.enforce_prefixes or "").split(",") if p]

    findings = []  # (rule, message, is_enforced)

    if not os.path.isdir(src_root):
        print(f"[错误] 生产根目录不存在：{src_root}")
        return 1

    prod_files = set(iter_py(src_root, exclude_globs))
    prod_modules = {module_rel(r) for r in prod_files}

    exempt = load_json(args.exempt) or {}
    if isinstance(exempt, list):
        exempt = {k: "" for k in exempt}

    # 收集镜像分类下的测试文件
    test_files = {}  # module_rel -> test_rel（每个模块仅记录首个镜像测试）
    if os.path.isdir(tests_root):
        for c in mirror_categories:
            cat_dir = os.path.join(tests_root, c)
            if not os.path.isdir(cat_dir):
                continue
            for rel in iter_py(cat_dir, []):
                # test_rel 形如 unit/core/test_calc.py（相对 tests_root）
                test_rel = posixpath.join(c, rel)
                prod_rel = prod_rel_from_test(test_rel, c)
                if prod_rel is None:
                    continue  # 非 test_ 前缀（conftest 等夹具）不参与镜像
                key = module_rel(prod_rel)
                test_files.setdefault(key, test_rel)
                if key not in prod_modules:
                    findings.append(("orphan",
                                     f"孤儿测试：{test_rel} 没有对应生产模块 {prod_rel}",
                                     "orphan" in enforce_rules and in_scope(prod_rel, enforce_prefixes)))

    # 缺镜像测试
    for prod_rel in sorted(prod_files):
        key = module_rel(prod_rel)
        if exempt_match(prod_rel, exempt):
            continue
        if key in test_files:
            continue
        expected = mirror_test_rel(key, mirror_categories[0] if mirror_categories else "unit")
        findings.append(("missing",
                         f"缺镜像测试：生产模块 {prod_rel} 缺少 {expected}",
                         "missing" in enforce_rules and in_scope(prod_rel, enforce_prefixes)))

    # 改了生产但没改镜像测试（只提示）
    changed = []
    if args.changed_files and os.path.isfile(args.changed_files):
        with open(args.changed_files, "r", encoding="utf-8") as f:
            changed = [to_posix(l.strip()) for l in f if l.strip()]
    else:
        changed = git_changed(args.changed_base)
    changed_set = set(changed)
    for prod_rel in sorted(prod_files):
        if prod_rel not in changed_set:
            continue
        if exempt_match(prod_rel, exempt):
            continue
        key = module_rel(prod_rel)
        expected = mirror_test_rel(key, mirror_categories[0] if mirror_categories else "unit")
        if expected not in changed_set:
            findings.append(("changed",
                             f"改了生产 {prod_rel} 但未改镜像测试 {expected}",
                             False))  # changed 永远只提示

    # 覆盖率低于基线
    baseline = load_json(args.baseline)
    coverage = load_json(args.coverage)
    if coverage is not None:
        coverage = normalize_coverage(coverage, src_root)
    if baseline and coverage is not None:
        for rel, mins in sorted(baseline.items()):
            if not isinstance(mins, dict):
                continue
            got = coverage.get(rel)
            if not isinstance(got, dict):
                findings.append(("coverage",
                                 f"覆盖率数据缺失：{rel}（基线 {mins}）",
                                 "coverage" in enforce_rules))
                continue
            for metric in ("lines", "branches"):
                b = mins.get(metric)
                g = got.get(metric)
                if not isinstance(b, (int, float)):
                    continue
                if not isinstance(g, (int, float)):
                    findings.append(("coverage",
                                     f"覆盖率数据缺失：{rel} {metric}（基线 {b}）",
                                     "coverage" in enforce_rules))
                elif g < b:
                    findings.append(("coverage",
                                     f"覆盖率低于基线：{rel} {metric}={g} < {b}",
                                     "coverage" in enforce_rules))

    findings.sort(key=lambda x: (x[0], x[1]))
    for rule, msg, enforced in findings:
        level = "错误" if (args.enforce and enforced) else "警告"
        print(f"[{rule}] {level}: {msg}")

    total = len(findings)
    enforced_hits = sum(1 for _r, _m, e in findings if args.enforce and e)
    if total == 0:
        print("检查通过：未发现问题。")
        return 0
    print(f"\n共 {total} 个发现（强制命中 {enforced_hits}）。")
    print(f"模式：{'强制' if args.enforce else '报告'}；强制规则：{','.join(enforce_rules) or '（无）'}。")
    return 1 if (args.enforce and enforced_hits) else 0


if __name__ == "__main__":
    sys.exit(main())
