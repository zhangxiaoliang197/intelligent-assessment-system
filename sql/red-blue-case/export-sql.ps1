# 定位：红蓝对抗案例库（物理库 airpower_assessment）SQL 脚本的一键同步工具。
# 作用：任何人在数据库里改了结构或数据后，运行本脚本即可把当前库重新导出为
#       01-schema.sql / 02-data-airpower.sql / 03-data-mock-situation.sql 三个脚本，
#       供 git 提交；避免"改了库却没同步脚本"导致其他人重建环境时数据不一致。
# 用法：powershell -ExecutionPolicy Bypass -File sql/red-blue-case/export-sql.ps1
# 连接参数：优先取环境变量 MYSQL_HOST / MYSQL_PORT / MYSQL_USER / MYSQL_PASSWORD，
#           库名取 AIRPOWER_DB_NAME（默认 airpower_assessment）；密码未提供时交互输入。

[CmdletBinding()]
param(
    [string]$DbHost = "",
    [int]$Port = 0,
    [string]$User = "",
    [string]$Password = "",
    [string]$DbName = ""
)

$ErrorActionPreference = "Stop"
$OutDir = $PSScriptRoot

# ── 连接参数：参数 > 环境变量 > 默认值 ──
if (-not $DbHost) { $DbHost = if ($env:MYSQL_HOST) { $env:MYSQL_HOST } else { "127.0.0.1" } }
if (-not $Port) { $Port = if ($env:MYSQL_PORT) { [int]$env:MYSQL_PORT } else { 3306 } }
if (-not $User) { $User = if ($env:MYSQL_USER) { $env:MYSQL_USER } else { "root" } }
if (-not $DbName) { $DbName = if ($env:AIRPOWER_DB_NAME) { $env:AIRPOWER_DB_NAME } else { "airpower_assessment" } }
if (-not $Password) { $Password = $env:MYSQL_PASSWORD }
if (-not $Password) {
    $sec = Read-Host "请输入 MySQL 密码（$User@$DbHost`:$Port）" -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $Password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

# ── 定位 mysql / mysqldump（PATH 找不到时自动扫描 MySQL 安装目录） ──
function Find-MySqlTool([string]$Name) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $roots = @()
    if ($env:ProgramFiles) { $roots += (Join-Path $env:ProgramFiles "MySQL") }
    if (${env:ProgramFiles(x86)}) { $roots += (Join-Path ${env:ProgramFiles(x86)} "MySQL") }
    foreach ($root in $roots) {
        if (-not (Test-Path $root)) { continue }
        $hit = Get-ChildItem -Path $root -Filter "$Name.exe" -Recurse -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    throw "未找到 $Name.exe，请安装 MySQL 客户端或将 MySQL bin 目录加入 PATH。"
}

$mysqlExe = Find-MySqlTool "mysql"
$dumpExe = Find-MySqlTool "mysqldump"
$commonArgs = @("--host=$DbHost", "--port=$Port", "--user=$User", "--password=$Password", "--default-character-set=utf8mb4")

# ── 读取当前库的表并按命名分组（airpower_* 归案例数据，其余归态势演示数据） ──
$tableSql = "SELECT table_name FROM information_schema.tables WHERE table_schema='$DbName' AND table_type='BASE TABLE' ORDER BY table_name"
$allTables = @(& $mysqlExe @commonArgs --skip-column-names --batch --execute=$tableSql)
if ($LASTEXITCODE -ne 0) { throw "查询表清单失败（退出码 $LASTEXITCODE），请检查连接参数与库名 $DbName。" }
if (-not $allTables) { throw "数据库 $DbName 中没有表，请确认库名与连接参数。" }
$caseTables = @($allTables | Where-Object { $_ -like "airpower_*" })
$demoTables = @($allTables | Where-Object { $_ -notlike "airpower_*" })

$stamp = Get-Date -Format "yyyy-MM-dd HH:mm"
$headers = @{
    "01-schema.sql"              = @(
        "-- 定位：红蓝对抗案例库（物理库 $DbName）的完整建库脚本，含 $($allTables.Count) 张表的表结构与注释。",
        "-- 作用：在空 MySQL 实例上重建业务库；不含业务数据，不涉及系统元数据库 assessment。",
        "-- 执行顺序：01-schema.sql → 02-data-airpower.sql → 03-data-mock-situation.sql",
        "-- 生成时间：$stamp（由 export-sql.ps1 从当前库导出，排序规则统一为 utf8mb4_0900_ai_ci）。"
    )
    "02-data-airpower.sql"       = @(
        "-- 定位：红蓝对抗案例库中的红蓝对抗业务表数据（$($caseTables.Count) 张，含基地/案例/日度事实/雷达保障等）。",
        "-- 作用：配合 01-schema.sql 恢复案例数据；执行前需先执行 01-schema.sql。",
        "-- 生成时间：$stamp。"
    )
    "03-data-mock-situation.sql" = @(
        "-- 定位：红蓝对抗案例库中的态势演示表数据（$($demoTables.Count) 张，原 mock_situation 库已并入本库）。",
        "-- 作用：配合 01-schema.sql 恢复态势演示数据（飞机/机型/航迹/事件/目标/范围圈等）；执行前需先执行 01-schema.sql。",
        "-- 生成时间：$stamp。"
    )
}

# 写出 SQL：拼装头注释 + 统一 LF + UTF-8 无 BOM
function Write-SqlFile([string]$source, [string]$target, [string[]]$header) {
    $body = [IO.File]::ReadAllText($source, [Text.Encoding]::UTF8)
    $body = $body -replace "`r`n", "`n" -replace "`r", "`n"
    $text = (($header -join "`n") + "`n`n" + $body) -replace "`r`n", "`n"
    [IO.File]::WriteAllText($target, $text, (New-Object Text.UTF8Encoding($false)))
}

$tmp = Join-Path $env:TEMP ("rbc_export_" + [Guid]::NewGuid().ToString("N"))

try {
    # 结构：整库表结构
    $tmpSchema = "$tmp.schema.sql"
    & $dumpExe @commonArgs --single-transaction --routines --no-data --databases $DbName --result-file="$tmpSchema"
    if ($LASTEXITCODE -ne 0) { throw "导出表结构失败（退出码 $LASTEXITCODE）。" }
    Write-SqlFile $tmpSchema (Join-Path $OutDir "01-schema.sql") $headers["01-schema.sql"]

    # 数据：案例表
    $tmpCase = "$tmp.case.sql"
    if ($caseTables.Count -gt 0) {
        & $dumpExe @commonArgs --single-transaction --no-create-info --complete-insert --skip-triggers $DbName @caseTables --result-file="$tmpCase"
        if ($LASTEXITCODE -ne 0) { throw "导出案例表数据失败（退出码 $LASTEXITCODE）。" }
    } else {
        Set-Content -Path $tmpCase -Value "-- 当前库没有 airpower_* 表" -Encoding UTF8
    }
    Write-SqlFile $tmpCase (Join-Path $OutDir "02-data-airpower.sql") $headers["02-data-airpower.sql"]

    # 数据：态势演示表
    $tmpDemo = "$tmp.demo.sql"
    if ($demoTables.Count -gt 0) {
        & $dumpExe @commonArgs --single-transaction --no-create-info --complete-insert --skip-triggers $DbName @demoTables --result-file="$tmpDemo"
        if ($LASTEXITCODE -ne 0) { throw "导出态势演示表数据失败（退出码 $LASTEXITCODE）。" }
    } else {
        Set-Content -Path $tmpDemo -Value "-- 当前库没有态势演示表" -Encoding UTF8
    }
    Write-SqlFile $tmpDemo (Join-Path $OutDir "03-data-mock-situation.sql") $headers["03-data-mock-situation.sql"]
}
finally {
    Remove-Item "$tmp.*" -Force -ErrorAction SilentlyContinue
}

# ── 输出摘要 ──
Write-Host ""
Write-Host "已从 $DbName 同步 SQL 脚本（表 $($allTables.Count) 张：案例 $($caseTables.Count) / 演示 $($demoTables.Count)）：" -ForegroundColor Green
Get-ChildItem -Path $OutDir -Filter "0*.sql" | ForEach-Object {
    Write-Host ("  {0}  {1:N0} 字节" -f $_.Name, $_.Length)
}
Write-Host ""
Write-Host "下一步：把 sql/red-blue-case 下的改动一起提交（该目录必须纳入 git，不得加入 .gitignore）。" -ForegroundColor Yellow
Write-Host "结构变更后还需重启 admin-service 与 interactive-page-service，使其重新读取元数据。" -ForegroundColor Yellow
