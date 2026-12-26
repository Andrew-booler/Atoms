# 安装 docs 一致性检查为 pre-commit hook（可选，需用户明确同意后手动运行）。
# 本脚本只做两件事：1) 生成 .pre-commit-config.yaml；2) 运行 pre-commit install。
# 不提交、不推送、不改动任何文档。
# 依赖：需先安装 pre-commit（pip install pre-commit）。

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot

$config = @'
repos:
  - repo: local
    hooks:
      - id: check-docs
        name: docs 一致性检查
        entry: python scripts/check_docs.py docs --strict
        language: system
        files: ^docs/.*\.md$
        pass_filenames: false
'@

Set-Content -Path (Join-Path $repoRoot ".pre-commit-config.yaml") -Value $config -Encoding UTF8
Write-Host "已生成 .pre-commit-config.yaml"

if (Get-Command pre-commit -ErrorAction SilentlyContinue) {
    pre-commit install
    Write-Host "pre-commit hook 已安装。"
} else {
    Write-Host "未检测到 pre-commit，请先执行：pip install pre-commit，然后重跑本脚本。"
}
