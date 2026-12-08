# 启动模拟 MCP 服务（默认 10300）
$ErrorActionPreference = 'Stop'
$py = 'D:\zxl\venvs\mock-mcp\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "venv 不存在：$py，请先创建并安装 requirements.txt" }

Set-Location $PSScriptRoot
if (-not $env:PORT) { $env:PORT = '10300' }
Write-Host "启动 mock-defense-mcp :$env:PORT ..." -ForegroundColor Cyan
& $py main.py
