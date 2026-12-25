# 定位：红蓝对抗案例库（物理库 airpower_assessment）+ 元数据库配置的 SQL 一键同步工具。
# 作用：数据库结构或数据变化后，运行本脚本重新导出四个脚本，供 git 提交，避免"改了库没同步脚本"。
#   01-schema.sql                 建库脚本（22 张表结构）
#   02-data-airpower.sql          案例表数据（airpower_*）
#   03-data-mock-situation.sql    态势演示表数据（mock_*）
#   04-data-admin-config.sql      元数据库 assessment 的元数据迁移脚本（建库建表 + 数据集/指标/注解/同义词/MCP/数据源）
# 用法：
#   powershell -ExecutionPolicy Bypass -File sql/red-blue-case/export-sql.ps1
#   powershell -ExecutionPolicy Bypass -File sql/red-blue-case/export-sql.ps1 -UseDocker -Container assessment-mysql
# 连接参数：参数 > 环境变量（MYSQL_HOST/PORT/USER/PASSWORD、AIRPOWER_DB_NAME）> 默认值。
# 说明：本机没有 mysql/mysqldump 客户端时自动改用 Docker（容器内执行 mysqldump，输出重定向到宿主文件）。

[CmdletBinding()]
param(
    [string]$DbHost = "",
    [int]$Port = 0,
    [string]$User = "",
    [string]$Password = "",
    [string]$DbName = "",
    [string]$AdminDbName = "assessment",
    [switch]$UseDocker,
    [string]$Container = "assessment-mysql"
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

# ── 定位 mysql / mysqldump；找不到就走 Docker ──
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
    throw "未找到 $Name.exe"
}

$useDockerMode = [bool]$UseDocker
$mysqlExe = $null
$dumpExe = $null
if (-not $useDockerMode) {
    try {
        $mysqlExe = Find-MySqlTool "mysql"
        $dumpExe = Find-MySqlTool "mysqldump"
    } catch {
        $useDockerMode = $true
    }
}
if ($useDockerMode) {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw "本机没有 mysql 客户端，也没有 docker，无法导出。请安装 MySQL 客户端或 Docker。"
    }
    Write-Host "使用 Docker 容器 $Container 执行 mysqldump" -ForegroundColor Cyan
}

$commonArgs = @("--host=$DbHost", "--port=$Port", "--user=$User", "--password=$Password", "--default-character-set=utf8mb4")

# ── 统一查询入口 ──
function Invoke-Query([string]$Sql, [string]$Database) {
    # 原生命令会往 stderr 打警告（如 "Using a password ..."），不能当成致命错误
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
    if ($useDockerMode) {
        $out = & docker exec $Container mysql "-u$User" "-p$Password" --default-character-set=utf8mb4 -N -B -e $Sql $Database 2>$null
    } else {
        $out = & $mysqlExe @commonArgs --skip-column-names --batch --execute=$Sql $Database 2>$null
    }
    if ($LASTEXITCODE -ne 0) { throw "查询失败（数据库 $Database）：$Sql" }
    return @($out | Where-Object { $_ -ne $null -and $_ -ne "" })
    } finally { $ErrorActionPreference = $prev }
}

# ── 统一导出入口：mysqldump 输出直接重定向到文件 ──
function Invoke-Dump([string]$Database, [string[]]$Extra, [string[]]$Tables, [string]$Target) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
    if (Test-Path $Target) { Remove-Item $Target -Force }
    if ($useDockerMode) {
        $tablePart = if ($Tables.Count -gt 0) { " " + ($Tables -join " ") } else { "" }
        $cmd = "docker exec $Container mysqldump -u$User -p$Password --default-character-set=utf8mb4 " +
               ($Extra -join " ") + " $Database" + $tablePart + " > `"$Target`""
        & cmd /c $cmd 2>$null | Out-Null
    } else {
        $dumpArgs = @($commonArgs) + $Extra + @($Database) + $Tables
        & $dumpExe @dumpArgs "--result-file=$Target" 2>$null | Out-Null
    }
    if ($LASTEXITCODE -ne 0) { throw "导出失败（数据库 $Database）：$($Extra -join ' ')" }
    if (-not (Test-Path $Target) -or (Get-Item $Target).Length -eq 0) {
        throw "导出结果为空：$Target"
    }
    } finally { $ErrorActionPreference = $prev }
}

# ── 读取表清单并分组 ──
$allTables = Invoke-Query "SELECT table_name FROM information_schema.tables WHERE table_schema='$DbName' AND table_type='BASE TABLE' ORDER BY table_name" "information_schema"
if (-not $allTables) { throw "数据库 $DbName 中没有表，请确认库名与连接参数。" }
$caseTables = @($allTables | Where-Object { $_ -like "airpower_*" })
$demoTables = @($allTables | Where-Object { $_ -notlike "airpower_*" })

# 元数据库只导出配置类表，含密钥的 ass_llm_config 与会话类表一律不导出
$adminCandidates = @(
    "ass_database_config", "ass_driver", "ass_dataset", "ass_indicator",
    "ass_field_annotation", "ass_field_synonym", "ass_mcp_tool", "ass_map_service_config"
)
$adminTables = @()
foreach ($t in $adminCandidates) {
    $hit = Invoke-Query "SELECT table_name FROM information_schema.tables WHERE table_schema='$AdminDbName' AND table_name='$t'"
    if ($hit) { $adminTables += $t }
}

$stamp = Get-Date -Format "yyyy-MM-dd HH:mm"
$headers = @{
    "01-schema.sql"              = @(
        "-- 定位：红蓝对抗案例库（物理库 $DbName）的完整建库脚本，含 $($allTables.Count) 张表的表结构与注释。",
        "-- 作用：在空 MySQL 实例上重建业务库；不含业务数据，不涉及系统元数据库 $AdminDbName。",
        "-- 执行顺序：01-schema.sql → 02-data-airpower.sql → 03-data-mock-situation.sql",
        "-- 生成时间：$stamp（由 export-sql.ps1 从当前库导出，排序规则统一为 utf8mb4_0900_ai_ci）。"
    )
    "02-data-airpower.sql"       = @(
        "-- 定位：红蓝对抗案例库中的案例业务表数据（$($caseTables.Count) 张：案例/基地/日度事实/雷达保障）。",
        "-- 作用：配合 01-schema.sql 恢复案例数据；执行前需先执行 01-schema.sql。",
        "-- 生成时间：$stamp。"
    )
    "03-data-mock-situation.sql" = @(
        "-- 定位：红蓝对抗案例库中的态势演示表数据（$($demoTables.Count) 张：机型/飞机/航迹/任务/侦察/打击/战损/舰船/雷达/目标/威胁）。",
        "-- 作用：配合 01-schema.sql 恢复态势演示数据；执行前需先执行 01-schema.sql。",
        "-- 生成时间：$stamp。"
    )
    "04-data-admin-config.sql"   = @(
        "-- 定位：系统元数据库（$AdminDbName）的元数据迁移脚本：$($adminTables.Count) 张配置表的建库建表 + 全量数据（数据源/驱动/数据集/指标/字段注解/语义同义词/MCP 工具/地图服务）。",
        "-- 作用：让新环境开箱即用地看到当前库内的全部数据集、指标、字段语义与 MCP 工具（数量在下方动态统计后回填）。",
        "-- 用法：在目标 MySQL 上直接执行本文件即可自动建库建表并写入数据，无需先启动 admin-service。",
        "-- 注意：会 DROP 并重建上述配置表，覆盖目标库同名表的现有配置；ass_llm_config（含大模型密钥）与 ass_chat_* 会话数据不在导出范围。",
        "-- 前置：演示业务库需先执行 01-schema.sql → 02-data-airpower.sql → 03-data-mock-situation.sql 恢复，数据源指向的物理表才能查到数据。",
        "-- 生成时间：$stamp。"
    )
}

# ── 元库配置动态统计（避免头注释写死数量过时）：统计结果回填第 2 行 ──
$dsCount = 0; $indCount = 0; $faCount = 0; $mcpCount = 0
foreach ($stat in @(
    @{ Var = "dsCount";  Sql = "SELECT COUNT(*) FROM ass_dataset" },
    @{ Var = "indCount"; Sql = "SELECT COUNT(*) FROM ass_indicator" },
    @{ Var = "faCount";  Sql = "SELECT COUNT(*) FROM ass_field_annotation" },
    @{ Var = "mcpCount"; Sql = "SELECT COUNT(*) FROM ass_mcp_tool" }
)) {
    try {
        $val = Invoke-Query $stat.Sql $AdminDbName
        Set-Variable -Name $stat.Var -Value ([int]($val | Select-Object -First 1))
    } catch { }
}
$headers["04-data-admin-config.sql"][1] = "-- 作用：让新环境开箱即用地看到 $dsCount 个数据集、$indCount 个指标、$faCount 个字段语义与 $mcpCount 个 MCP 工具。"

# 写出 SQL：拼装头注释 + 统一 LF + UTF-8 无 BOM
function Write-SqlFile([string]$Source, [string]$Target, [string[]]$Header) {
    $body = [IO.File]::ReadAllText($Source, [Text.Encoding]::UTF8)
    $body = $body -replace "`r`n", "`n" -replace "`r", "`n"
    $text = (($Header -join "`n") + "`n`n" + $body) -replace "`r`n", "`n"
    [IO.File]::WriteAllText($Target, $text, (New-Object Text.UTF8Encoding($false)))
}

$tmp = Join-Path $env:TEMP ("rbc_export_" + [Guid]::NewGuid().ToString("N"))

try {
    # 01 结构
    $tmpSchema = "$tmp.schema.sql"
    Invoke-Dump $DbName @("--single-transaction", "--routines", "--no-data", "--databases") @() $tmpSchema
    Write-SqlFile $tmpSchema (Join-Path $OutDir "01-schema.sql") $headers["01-schema.sql"]

    # 02 案例数据
    $tmpCase = "$tmp.case.sql"
    if ($caseTables.Count -gt 0) {
        Invoke-Dump $DbName @("--single-transaction", "--no-create-info", "--complete-insert", "--skip-triggers") $caseTables $tmpCase
    } else {
        Set-Content -Path $tmpCase -Value "-- 当前库没有 airpower_* 表" -Encoding UTF8
    }
    Write-SqlFile $tmpCase (Join-Path $OutDir "02-data-airpower.sql") $headers["02-data-airpower.sql"]

    # 03 态势演示数据
    $tmpDemo = "$tmp.demo.sql"
    if ($demoTables.Count -gt 0) {
        Invoke-Dump $DbName @("--single-transaction", "--no-create-info", "--complete-insert", "--skip-triggers") $demoTables $tmpDemo
    } else {
        Set-Content -Path $tmpDemo -Value "-- 当前库没有态势演示表" -Encoding UTF8
    }
    Write-SqlFile $tmpDemo (Join-Path $OutDir "03-data-mock-situation.sql") $headers["03-data-mock-situation.sql"]

    # 04 元数据库配置：自包含迁移脚本（建库 + 建表 + 数据），可直接在空 MySQL 上执行
    $tmpAdmin = "$tmp.admin.sql"
    if ($adminTables.Count -gt 0) {
        $tmpAdminSchema = "$tmp.admin.schema.sql"
        $tmpAdminData = "$tmp.admin.data.sql"
        Invoke-Dump $AdminDbName @("--single-transaction", "--routines", "--no-data", "--skip-triggers") $adminTables $tmpAdminSchema
        Invoke-Dump $AdminDbName @("--single-transaction", "--no-create-info", "--complete-insert", "--skip-triggers") $adminTables $tmpAdminData
        $schemaText = ([IO.File]::ReadAllText($tmpAdminSchema, [Text.Encoding]::UTF8)) -replace "`r`n", "`n" -replace "`r", "`n"
        $dataText = ([IO.File]::ReadAllText($tmpAdminData, [Text.Encoding]::UTF8)) -replace "`r`n", "`n" -replace "`r", "`n"
        # mysqldump 不带 --databases 时不会输出建库与 USE 语句，这里手动补上
        $dbPrelude = @(
            "CREATE DATABASE IF NOT EXISTS ``$AdminDbName`` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;",
            "USE ``$AdminDbName``;",
            ""
        ) -join "`n"
        $combined = $dbPrelude + "`n" + $schemaText.TrimEnd() + "`n`n" + $dataText.TrimEnd() + "`n"
        [IO.File]::WriteAllText($tmpAdmin, $combined, (New-Object Text.UTF8Encoding($false)))
    } else {
        Set-Content -Path $tmpAdmin -Value "-- 元数据库 $AdminDbName 中没有可导出的配置表" -Encoding UTF8
    }
    Write-SqlFile $tmpAdmin (Join-Path $OutDir "04-data-admin-config.sql") $headers["04-data-admin-config.sql"]
}
finally {
    Remove-Item "$tmp.*" -Force -ErrorAction SilentlyContinue
}

# ── 输出摘要 ──
Write-Host ""
Write-Host "已同步 SQL 脚本：" -ForegroundColor Green
Write-Host "  01-schema.sql              表结构 $($allTables.Count) 张"
Write-Host "  02-data-airpower.sql       案例数据 $($caseTables.Count) 张"
Write-Host "  03-data-mock-situation.sql 演示数据 $($demoTables.Count) 张"
Write-Host "  04-data-admin-config.sql   元库配置 $($adminTables.Count) 张：$($adminTables -join ', ')"
Write-Host "输出目录：$OutDir"
