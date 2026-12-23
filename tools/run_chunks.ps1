# tools\run_chunks.ps1 -Lists <list1>,<list2>,... [-Provider GO2] [-Zl 16] [-Python <exe>]
#                      [-RefetchBefore YYYY-MM-DD[THH:MM]]
#                      [-RebuildSince YYYY-MM-DDTHH:MM] [-MinFreeGB 300] [-NewRebuild]
#
# -RebuildSince: the rebuild's start, passed to Ortho4XP as O4_REBUILD_SINCE:
# a tile whose DSF is older is still to be built, and the meshes next to it
# are kept for its masks. Before each chunk the drive of the Tiles folder
# must have -MinFreeGB free, else nothing more is started.
# A large rebuild in chunks, one tile list after another. Per chunk:
#   0. with -RefetchBefore: tools\refetch_textures.py <list> --before D
#      --apply: every texture made before D goes (DDS and cached JPG), so
#      step 3 fetches and converts them all with the current imagery
#      settings; a chunk started again keeps what it fetched already
#   1. tools\batch_run.py <list>      steps 1-3 and the overlays
#   2. tools\tile_lint.py on its tiles (fan hubs, density, UVs, pools, ...)
#   3. tools\unused_textures.py       dry run: what the new DSFs no longer use
# It stops before the next chunk when the batch did not end normally, a
# tile failed, Ortho4XP's own tile check warned or tile_lint flagged a
# tile: something to look at before building more. Logs:
# <list without .txt>.<step>.log next to each list, and a summary in
# run_chunks.summary.log next to the first list.
# Nothing runs while another Ortho4XP run is active.
param(
    [Parameter(Mandatory = $true)][string[]]$Lists,
    [string]$Provider = 'GO2',
    [int]$Zl = 16,
    [string]$Python = '',
    [string]$RefetchBefore = '',
    [string]$RebuildSince = '',
    [int]$MinFreeGB = 300,
    [switch]$NewRebuild
)
$root = Split-Path $PSScriptRoot -Parent
if (-not $Python) {
    $Python = Join-Path $root 'venv\Scripts\python.exe'
    if (-not (Test-Path $Python)) { $Python = 'python' }
}
$tiles = Join-Path $root 'Tiles'
$summary = Join-Path (Split-Path (Resolve-Path $Lists[0]).Path -Parent) 'run_chunks.summary.log'
function Say($m) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $m"
    $line | Add-Content $summary
    Write-Host $line
}
# -RebuildSince and -RefetchBefore are saved in run_chunks.state.txt next
# to the summary log at first use and read back by every later call: a
# chunk started again without them (after a stop) would keep no rim meshes
# and fetch no textures again (review 2026-12-23, R1). A value that differs
# from the saved one is refused; -NewRebuild starts over. Delete the file
# when the rebuild is done.
$state = Join-Path (Split-Path $summary -Parent) 'run_chunks.state.txt'
$saved = @{}
if ((Test-Path $state) -and -not $NewRebuild) {
    foreach ($l in Get-Content $state) { if ($l -match '^(\w+)=(.*)$') { $saved[$Matches[1]] = $Matches[2] } }
}
foreach ($k in 'RebuildSince', 'RefetchBefore') {
    $v = Get-Variable $k -ValueOnly
    if ($v) {
        if ($saved[$k] -and $saved[$k] -ne $v) {
            Write-Host "ERROR: -$k $v differs from $($saved[$k]) saved in $state (-NewRebuild to start over)"; exit 1
        }
        $saved[$k] = $v
    } elseif ($saved[$k]) {
        Set-Variable $k $saved[$k]
    }
}
if ($RebuildSince -or $RefetchBefore) {
    @("RebuildSince=$RebuildSince", "RefetchBefore=$RefetchBefore") | Set-Content $state -Encoding ascii
    Say "rebuild settings (saved in $state): RebuildSince=$RebuildSince RefetchBefore=$RefetchBefore"
}
if ($RebuildSince) { $env:O4_REBUILD_SINCE = $RebuildSince }
function Busy {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match 'Ortho4XP\.py|batch_run\.py|tile_lint\.py' }
}
function Run($argList, $log) {
    # python's own exit code; its output to the log only
    $p = Start-Process -FilePath $Python -ArgumentList $argList -WorkingDirectory $root `
        -WindowStyle Hidden -PassThru -Wait -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    return $p.ExitCode
}
foreach ($list in $Lists) {
    $list = (Resolve-Path $list).Path
    $base = $list -replace '\.txt$', ''
    $b = Busy
    if ($b) { Say "another run is active (PIDs $($b.ProcessId -join ',')): $list NOT started"; exit 1 }
    $drive = Get-PSDrive ((Split-Path $tiles -Qualifier).TrimEnd(":"))
    $free = [math]::Floor($drive.Free / 1GB)
    if ($free -lt $MinFreeGB) { Say "only $free GB free on $($drive.Name): (minimum $MinFreeGB): $list NOT started"; exit 1 }
    Say "chunk $list : start"
    if ($RefetchBefore) {
        $rc = Run @('-u', "`"$PSScriptRoot\refetch_textures.py`"", "`"$list`"", '--before', $RefetchBefore, '--apply') "$base.refetch.log"
        if ($rc -ne 0) { Say "  refetch failed (exit $rc), see $base.refetch.log: STOP"; exit 1 }
        Say "  refetch: $(Get-Content "$base.refetch.log" -Tail 1)"
    }
    $null = Run @('-u', "`"$PSScriptRoot\batch_run.py`"", "`"$list`"", '--provider', $Provider, '--zl', $Zl) "$base.batch.log"
    $ended = Select-String -Path "$base.batch.log" -Pattern 'build_tile_list returned' -Quiet
    $res = Select-String -Path "$base.batch.log" -Pattern 'Tiles built: (\d+), (?:skipped \(open sea\): \d+, )?failed: (\d+)' | Select-Object -Last 1
    if (-not $ended -or -not $res) { Say "  batch did not end normally, see $base.batch.log: STOP"; exit 1 }
    $failed = [int]$res.Matches[0].Groups[2].Value
    Say "  batch: $($res.Line.Trim())"
    $chk = Select-String -Path "$base.batch.log" -Pattern 'Tile check warnings: (\d+)' | Select-Object -Last 1
    if ($chk) { Say "  Ortho4XP $($chk.Line.Trim())" }
    $rc = Run @('-u', "`"$PSScriptRoot\tile_lint.py`"", "`"$tiles`"", '--list', "`"$list`"", '--json', "`"$base.lint.jsonl`"") "$base.lint.log"
    Say "  lint: $(Get-Content "$base.lint.log" -Tail 1)"
    $null = Run @('-u', "`"$PSScriptRoot\unused_textures.py`"", "`"$tiles`"", "`"$list`"") "$base.unused.log"
    Say "  unused (dry run): $(Get-Content "$base.unused.log" -Tail 1)"
    if ($failed -gt 0) { Say "  $failed tile(s) failed: STOP before the next chunk"; exit 1 }
    if ($chk) { Say "  Ortho4XP's tile check warned, see $base.batch.log: STOP before the next chunk"; exit 1 }
    if ($rc -ne 0) { Say "  tile_lint flagged tiles, see $base.lint.log: STOP before the next chunk"; exit 1 }
    Say "chunk $list : done, clean"
}
Say "all chunks done"
