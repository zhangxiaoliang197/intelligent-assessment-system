# 定位：达梦演示数据源（MOCK_COMBAT）的 SQL 一键同步工具。
# 作用：达梦演示库结构或数据变化后，运行本脚本重新导出两个脚本，供 git 提交，避免"改了库没同步脚本"。
#   05-dameng-mock-combat-schema.sql   建表脚本（20 张表的表结构、主键、索引、注释）
#   06-dameng-mock-combat-data.sql     演示数据脚本（全部业务表的 INSERT 语句）
# 用法：
#   powershell -ExecutionPolicy Bypass -File sql/red-blue-case/export-dameng-sql.ps1
#   powershell -ExecutionPolicy Bypass -File sql/red-blue-case/export-dameng-sql.ps1 -DbHost 127.0.0.1 -Port 5236
# 连接参数：参数 > 环境变量（DM_HOST/DM_PORT/DM_DB/DM_USER/DM_PASSWORD/DM_SCHEMA）> 默认值。
# 前置：本机有 JDK 11+（java 在 PATH 中）与达梦 JDBC 驱动 drivers/DmJdbcDriver11.jar。

[CmdletBinding()]
param(
    [string]$DbHost = "",
    [int]$Port = 0,
    [string]$DbName = "",
    [string]$User = "",
    [string]$Password = "",
    [string]$Schema = ""
)

$ErrorActionPreference = "Stop"
$OutDir = $PSScriptRoot

# ── 连接参数：参数 > 环境变量 > 默认值 ──
if (-not $DbHost) { $DbHost = if ($env:DM_HOST) { $env:DM_HOST } else { "127.0.0.1" } }
if (-not $Port) { $Port = if ($env:DM_PORT) { [int]$env:DM_PORT } else { 5236 } }
if (-not $User) { $User = if ($env:DM_USER) { $env:DM_USER } else { "MOCK_COMBAT" } }
if (-not $DbName) { $DbName = if ($env:DM_DB) { $env:DM_DB } else { $User } }
if (-not $Schema) { $Schema = if ($env:DM_SCHEMA) { $env:DM_SCHEMA } else { $User } }
if (-not $Password) { $Password = $env:DM_PASSWORD }
if (-not $Password) {
    $sec = Read-Host "请输入达梦密码（$User@$DbHost`:$Port）" -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $Password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

# ── 定位 java 与达梦 JDBC 驱动（相对脚本路径，禁止硬编码绝对路径）──
$javaCmd = Get-Command java -ErrorAction SilentlyContinue
if (-not $javaCmd) {
    throw "未找到 java，请安装 JDK 11+ 并加入 PATH。"
}
$javacExe = Join-Path (Split-Path $javaCmd.Source) "javac.exe"
if (-not (Test-Path $javacExe)) {
    throw "未找到 javac，请安装 JDK 11+（而非仅 JRE）。"
}
$driverJar = Join-Path $OutDir "..\..\drivers\DmJdbcDriver11.jar"
if (-not (Test-Path $driverJar)) {
    throw "未找到达梦 JDBC 驱动：$driverJar"
}
$exporter = Join-Path $OutDir "tools\DmExportSql.java"
if (-not (Test-Path $exporter)) {
    throw "未找到导出器：$exporter"
}

$stamp = Get-Date -Format "yyyy-MM-dd HH:mm"
$schemaOut = Join-Path $OutDir "05-dameng-mock-combat-schema.sql"
$dataOut = Join-Path $OutDir "06-dameng-mock-combat-data.sql"

# ── 编译并调用 Java 导出器（显式 UTF-8 编码，避免 Windows 默认 GBK 导致中文乱码）──
$classDir = Join-Path $env:TEMP ("dmexport_" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $classDir | Out-Null
try {
    & $javacExe -encoding UTF-8 -cp $driverJar -d $classDir $exporter
    if ($LASTEXITCODE -ne 0) {
        throw "导出器编译失败（退出码 $LASTEXITCODE）"
    }
    $cp = $classDir + [IO.Path]::PathSeparator + $driverJar
    & $javaCmd.Source "-Dfile.encoding=UTF-8" -cp $cp DmExportSql $DbHost $Port $DbName $User $Password $Schema $schemaOut $dataOut $stamp
    if ($LASTEXITCODE -ne 0) {
        throw "达梦演示库导出失败（退出码 $LASTEXITCODE）"
    }
} finally {
    Remove-Item -Recurse -Force $classDir -ErrorAction SilentlyContinue
}

Write-Host ""
Write-Host "已同步达梦演示库 SQL 脚本：" -ForegroundColor Green
Write-Host "  05-dameng-mock-combat-schema.sql  建表脚本（schema $Schema）"
Write-Host "  06-dameng-mock-combat-data.sql    数据脚本（schema $Schema）"
Write-Host "输出目录：$OutDir"
