# Run from any working directory on the Windows machine holding the checkout.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputDirectory,
    [ValidateRange(0, 2147483647)][int]$WaitSeconds = 86400,
    [ValidateRange(0, 3600)][int]$IntervalSeconds = 19,
    [switch]$IncludeBaseline
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Project Python interpreter missing at $python"
}

Push-Location -LiteralPath $root
try {
    $folder = [System.IO.Path]::GetFullPath($OutputDirectory, $root)
    [System.IO.Directory]::CreateDirectory($folder) | Out-Null
    # A second scheduled launch must not spend quota while the first is asleep.
    $lockPath = Join-Path $folder '.benchmark-running'
    $lock = [System.IO.FileStream]::new(
        $lockPath, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite,
        [System.IO.FileShare]::None, 4096, [System.IO.FileOptions]::DeleteOnClose
    )
    try {
        $arguments = @('benchmark/run_paired.py', $folder, '--wait-seconds', $WaitSeconds,
                       '--interval', $IntervalSeconds)
        if (-not $IncludeBaseline) { $arguments += '--current-only' }
        & $python @arguments
        $result = $LASTEXITCODE
    } finally {
        $lock.Dispose()
    }
} finally {
    Pop-Location
}
exit $result
