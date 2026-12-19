<#
.SYNOPSIS
  Snapshot what a crash check compares around an Unreal launch.

.DESCRIPTION
  Returns the last boot time, the newest Windows Error Reporting BlueScreen
  reports (Application log, event 1001) and, unless -NoGpu, one nvidia-smi
  line (GPU name, driver, utilisation, memory, temperature). Take one before
  and one after a launch and compare them with -Compare: a changed boot time
  or a new BlueScreen report means the machine went down, and nothing should
  be relaunched until a person has looked. Read-only: it starts, stops and
  changes nothing.

.EXAMPLE
  $before = & .\scripts\workstation_guard.ps1
  # ... one launch ...
  $after = & .\scripts\workstation_guard.ps1
  $check = & .\scripts\workstation_guard.ps1 -Compare -Before $before -After $after
#>
[CmdletBinding()]
param(
    [switch] $NoGpu,
    [switch] $Compare,
    $Before,
    $After
)

$ErrorActionPreference = 'Stop'

function Get-NewestBlueScreen($snapshot) {
    $ids = @($snapshot.bluescreens | ForEach-Object { [long]$_.record_id })
    if ($ids.Count -eq 0) { return 0 }
    return ($ids | Measure-Object -Maximum).Maximum
}

if ($Compare) {
    if (-not $Before -or -not $After) { throw '-Compare needs -Before and -After snapshots.' }
    $sameBoot = ($Before.boot_utc -eq $After.boot_utc)
    $newest = Get-NewestBlueScreen $After
    $noNewReport = ($newest -le (Get-NewestBlueScreen $Before))
    return [pscustomobject][ordered]@{
        clean = ($sameBoot -and $noNewReport)
        same_boot = $sameBoot
        no_new_bluescreen = $noNewReport
        boot_before_utc = $Before.boot_utc
        boot_after_utc = $After.boot_utc
        newest_bluescreen_before = (Get-NewestBlueScreen $Before)
        newest_bluescreen_after = $newest
    }
}

$os = Get-CimInstance Win32_OperatingSystem
$reports = @()
try {
    $reports = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'Windows Error Reporting'; Id = 1001 } -MaxEvents 300 -ErrorAction Stop |
        Where-Object { $_.Message -match 'BlueScreen' } |
        Select-Object -First 5 |
        ForEach-Object { [pscustomobject][ordered]@{ record_id = $_.RecordId; time_utc = $_.TimeCreated.ToUniversalTime().ToString('o') } })
} catch {
    if ($_.Exception.Message -notmatch 'No events were found') { throw }
}

$gpu = $null
if (-not $NoGpu) {
    $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($smi) {
        $previous = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            $line = & $smi.Source '--query-gpu=name,driver_version,utilization.gpu,memory.used,memory.total,temperature.gpu' '--format=csv,noheader,nounits' 2>$null | Select-Object -First 1
        } finally {
            $ErrorActionPreference = $previous
        }
        if ($line) {
            $parts = @($line -split ',' | ForEach-Object { $_.Trim() })
            if ($parts.Count -ge 6) {
                $gpu = [pscustomobject][ordered]@{
                    name = $parts[0]
                    driver = $parts[1]
                    utilization_percent = [double]$parts[2]
                    memory_used_mib = [double]$parts[3]
                    memory_total_mib = [double]$parts[4]
                    temperature_c = [double]$parts[5]
                }
            }
        }
    }
}

[pscustomobject][ordered]@{
    taken_utc = [DateTime]::UtcNow.ToString('o')
    boot_utc = $os.LastBootUpTime.ToUniversalTime().ToString('o')
    bluescreens = $reports
    gpu = $gpu
}
