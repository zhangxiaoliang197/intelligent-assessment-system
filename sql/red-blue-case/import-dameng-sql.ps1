# 定位：达梦演示数据源（MOCK_COMBAT）的一键导入工具。
# 作用：按顺序执行 05-dameng-mock-combat-schema.sql 与 06-dameng-mock-combat-data.sql，
#       在目标达梦库上重建演示数据源（20 张表 + 约 1.3 万行数据）。
# 用法：
#   powershell -ExecutionPolicy Bypass -File sql/red-blue-case/import-dameng-sql.ps1
#   powershell -ExecutionPolicy Bypass -File sql/red-blue-case/import-dameng-sql.ps1 -DbHost 127.0.0.1 -Port 5236
# 连接参数：参数 > 环境变量（DM_HOST/DM_PORT/DM_DB/DM_USER/DM_PASSWORD）> 默认值。
# 注意：目标 schema（默认 MOCK_COMBAT）需已存在且有建表权限；结构脚本含 DROP TABLE IF EXISTS，会重建同名表。
# 前置：本机有 JDK 11+（java/javac 在 PATH 中）与达梦 JDBC 驱动 drivers/DmJdbcDriver11.jar。

[CmdletBinding()]
param(
    [string]$DbHost = "",
    [int]$Port = 0,
    [string]$DbName = "",
    [string]$User = "",
    [string]$Password = ""
)

$ErrorActionPreference = "Stop"
$SqlDir = $PSScriptRoot

# ── 连接参数：参数 > 环境变量 > 默认值 ──
if (-not $DbHost) { $DbHost = if ($env:DM_HOST) { $env:DM_HOST } else { "127.0.0.1" } }
if (-not $Port) { $Port = if ($env:DM_PORT) { [int]$env:DM_PORT } else { 5236 } }
if (-not $User) { $User = if ($env:DM_USER) { $env:DM_USER } else { "MOCK_COMBAT" } }
if (-not $DbName) { $DbName = if ($env:DM_DB) { $env:DM_DB } else { $User } }
if (-not $Password) { $Password = $env:DM_PASSWORD }
if (-not $Password) {
    $sec = Read-Host "请输入达梦密码（$User@$DbHost`:$Port）" -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $Password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

# ── 定位 java/javac 与达梦 JDBC 驱动（相对脚本路径，禁止硬编码绝对路径）──
$javaCmd = Get-Command java -ErrorAction SilentlyContinue
if (-not $javaCmd) {
    throw "未找到 java，请安装 JDK 11+ 并加入 PATH。"
}
$javacExe = Join-Path (Split-Path $javaCmd.Source) "javac.exe"
if (-not (Test-Path $javacExe)) {
    throw "未找到 javac，请安装 JDK 11+（而非仅 JRE）。"
}
$driverJar = Join-Path $SqlDir "..\..\drivers\DmJdbcDriver11.jar"
if (-not (Test-Path $driverJar)) {
    throw "未找到达梦 JDBC 驱动：$driverJar"
}
$importer = Join-Path $SqlDir "tools\DmImportSql.java"
if (-not (Test-Path $importer)) {
    throw "未找到导入器：$importer"
}
$schemaFile = Join-Path $SqlDir "05-dameng-mock-combat-schema.sql"
$dataFile = Join-Path $SqlDir "06-dameng-mock-combat-data.sql"
foreach ($f in @($schemaFile, $dataFile)) {
    if (-not (Test-Path $f) -or (Get-Item $f).Length -eq 0) {
        throw "缺少 SQL 脚本：$f"
    }
}

# ── 编译并调用 Java 导入器 ──
$classDir = Join-Path $env:TEMP ("dmimport_" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $classDir | Out-Null
try {
    & $javacExe -encoding UTF-8 -cp $driverJar -d $classDir $importer
    if ($LASTEXITCODE -ne 0) {
        throw "导入器编译失败（退出码 $LASTEXITCODE）"
    }
    $cp = $classDir + [IO.Path]::PathSeparator + $driverJar
    & $javaCmd.Source "-Dfile.encoding=UTF-8" -cp $cp DmImportSql $DbHost $Port $DbName $User $Password $schemaFile $dataFile
    if ($LASTEXITCODE -ne 0) {
        throw "达梦演示库导入失败（退出码 $LASTEXITCODE）"
    }
} finally {
    Remove-Item -Recurse -Force $classDir -ErrorAction SilentlyContinue
}

Write-Host ""
Write-Host "达梦演示数据源导入完成：$User@$DbHost`:$Port（schema 由脚本内 SET SCHEMA 指定）。" -ForegroundColor Green
