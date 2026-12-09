# 启动模拟 MCP 服务（默认 10300）
# 优先使用模块内虚拟环境，其次使用 PATH 上的 python
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$candidates = @(
  (Join-Path $PSScriptRoot '.venv\Scripts\python.exe'),
  (Join-Path $PSScriptRoot 'venv\Scripts\python.exe')
)
$py = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if (-not $cmd) { throw '未找到 python，请先安装 Python 3.10+ 或执行 pip install -r requirements.txt' }
  $py = $cmd.Source
}

if (-not $env:PORT) { $env:PORT = '10300' }

# 依赖自检：缺包时给出明确指引，而不是抛 ModuleNotFoundError
& $py -c "import fastapi, uvicorn" 2>$null
if ($LASTEXITCODE -ne 0) {
  throw "当前 python 缺少依赖（$py）。请执行： `"$py`" -m pip install -r requirements.txt"
}

Write-Host "启动 mock-defense-mcp :$env:PORT （python: $py）" -ForegroundColor Cyan
& $py main.py
