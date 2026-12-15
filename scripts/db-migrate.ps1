# Phase 6：统一数据库迁移入口（本地/CI 通用）。
# 约定：
# - 连接串优先级：-DatabaseUrl 参数 > ALEMBIC_DATABASE_URL > DATABASE_URL > app/.env / app/backend/.env 中的 DATABASE_URL。
# - 只补读 .env 中缺失的变量，不覆盖已有环境变量；不打印密码。
# - 先校验 alembic heads 唯一再 upgrade，避免多 head 时静默选错分支。
# - -CheckOnly 只查看当前版本与 heads，不修改数据库。
param(
    [string]$DatabaseUrl = "",
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root "app\backend"
$python = Join-Path $backend ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

function Import-DotEnv([string]$path) {
    if (-not (Test-Path $path)) { return }
    Get-Content -Path $path | ForEach-Object {
        $line = $_.Trim()
        if (-not $line -or $line.StartsWith("#")) { return }
        $match = [regex]::Match($line, '^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$')
        if (-not $match.Success) { return }
        $name = $match.Groups[1].Value
        $value = $match.Groups[2].Value.Trim().Trim('"').Trim("'")
        if (-not [Environment]::GetEnvironmentVariable($name, "Process")) {
            [Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
}

function Hide-Secret([string]$url) {
    if (-not $url) { return $url }
    return [regex]::Replace($url, '(://[^:/@]*:)[^@]*@', '$1***@')
}

Import-DotEnv (Join-Path $backend ".env")
Import-DotEnv (Join-Path $root "app\.env")

$resolved = $DatabaseUrl
if (-not $resolved) { $resolved = $env:ALEMBIC_DATABASE_URL }
if (-not $resolved) { $resolved = $env:DATABASE_URL }
if (-not $resolved) {
    Write-Error "未找到数据库连接串：请传 -DatabaseUrl，或设置 ALEMBIC_DATABASE_URL / DATABASE_URL，或在 app/.env 配置 DATABASE_URL。"
    exit 1
}

# Alembic 的 env.py 会读取该变量并把同步驱动统一换成 asyncpg。
$env:ALEMBIC_DATABASE_URL = $resolved
Write-Host ("target: " + (Hide-Secret $resolved))

Push-Location $backend
try {
    $heads = & $python -m alembic heads 2>&1 | Out-String
    $headLines = @($heads -split "`r?`n" | Where-Object { $_ -match '\(head\)' })
    if ($headLines.Count -ne 1) {
        Write-Error ("alembic heads 不唯一，拒绝执行迁移：`n" + ($heads.Trim()))
        exit 1
    }
    Write-Host ("heads: " + $headLines[0].Trim())

    if ($CheckOnly) {
        & $python -m alembic current
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        exit 0
    }

    & $python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    & $python -m alembic current
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}
