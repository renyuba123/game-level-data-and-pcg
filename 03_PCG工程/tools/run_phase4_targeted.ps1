param(
    [string]$Python = '',
    [switch]$Screen
)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot
if (!$Python) { $Python = Join-Path $project 'evolution\.venv\Scripts\python.exe' }
$Python = (Resolve-Path -LiteralPath $Python).Path

function Invoke-Pcg {
    param([Parameter(ValueFromRemainingArguments)] [string[]]$Arguments)
    & $Python -X utf8 -B @Arguments
    if ($LASTEXITCODE -ne 0) { throw "PCG command failed ($LASTEXITCODE)" }
}

function Read-Config {
    param([string]$Arm)
    $path = Join-Path $project ('configs\shell_targeted_g4_{0}_v1.json' -f $Arm)
    $config = Get-Content -LiteralPath $path -Raw -Encoding utf8 | ConvertFrom-Json
    @{
        Config = $path
        Run = Join-Path $config.output_root $config.run_id
        ArchiveRoot = $config.output_root
    }
}

function Complete-Through {
    param([hashtable]$Arm, [string]$Section, [int]$Through)
    $generation = Join-Path $Arm.Run ('{0}\generation_{1:00}.json' -f $Section, $Through)
    if (Test-Path -LiteralPath $generation) { return }
    $arguments = @('-m','full_pcg','experiment','--config',$Arm.Config,'--through',"$Through")
    if (Test-Path -LiteralPath (Join-Path $Arm.Run 'registration.json')) { $arguments += '--resume' }
    Invoke-Pcg @arguments
}

Push-Location $project
try {
    $b0 = Read-Config 'b0'
    $b1 = Read-Config 'b1'
    $c = Read-Config 'c'
    $diagnostics = Join-Path (Split-Path $b0.ArchiveRoot) 'diagnostics\phase4_targeted_startup_v1'
    $comparison = Join-Path $diagnostics 'g4_comparison.json'
    if ($Screen -and (Test-Path -LiteralPath $comparison)) {
        Get-Content -LiteralPath $comparison -Raw -Encoding utf8
        return
    }
    Complete-Through $b0 'genetic' 0
    Complete-Through $b1 'genetic' 0
    Complete-Through $b1 'genetic' 2
    if (!(Test-Path -LiteralPath (Join-Path $b1.Run 'genetic\generation_04.json'))) {
        Invoke-Pcg -m full_pcg verify --run $b1.Run --workers 2
        $rows = foreach ($gen in 1,2) {
            $path = Join-Path $b1.Run ('genetic\generation_{0:00}.json' -f $gen)
            $generation = Get-Content -LiteralPath $path -Raw -Encoding utf8 | ConvertFrom-Json
            $targeted = @($generation.requests | Where-Object { $_.targeting })
            $complete = @($targeted | Where-Object { $_.targeting.chosen -and $_.status -eq 'COMPLETE_DRAFT' })
            if ($targeted.Count -ne 4 -or @($targeted | Where-Object {$_.parents.Count -ne 1}).Count -ne 0) {
                throw "G$gen did not record the required targeted allocation and single-parent lineage"
            }
            [pscustomobject]@{
                generation = $gen
                proposed = $targeted.Count
                evaluated = $complete.Count
                topology_changes = @($generation.requests | Where-Object { $_.topology_changed -and $_.status -ne 'INVALID' }).Count
            }
        }
        $passed = ($rows | Measure-Object evaluated -Sum).Sum -ge 1 -and
                  ($rows | Measure-Object topology_changes -Sum).Sum -ge 1
        [pscustomobject]@{passed=$passed; rows=$rows; official_requests=0} |
            ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $b1.Run 'targeted_smoke.json') -Encoding utf8
        if (!$passed) { throw 'G0–G2 did not verify a scored directed edit and a real topology change' }
    }
    if ($Screen) {
        Complete-Through $b0 'genetic' 4
        Complete-Through $b1 'genetic' 4
        Complete-Through $c 'random' 4
        foreach ($arm in $b0,$b1,$c) {
            Invoke-Pcg -m full_pcg verify --run $arm.Run --workers 2
        }
        Invoke-Pcg -m full_pcg.viewer.targeted_comparison --b0 $b0.Run --b1 $b1.Run --c $c.Run --output $comparison
    }
} finally {
    Pop-Location
}
