# Use only with a clean Windows account. Never upgrade or remove an existing install.
param([string]$Version = '0.3.1')
$ErrorActionPreference = 'Stop'
$msi = (Resolve-Path "$PSScriptRoot\..\dist\Freefall-Desktop-$Version-x64.msi").Path
$app = "$env:LOCALAPPDATA\FreefallDesktop"
$link = Join-Path ([Environment]::GetFolderPath('Programs')) 'Freefall Desktop.lnk'
if ((Test-Path $app) -or (Test-Path $link) -or (Get-ItemProperty HKCU:\Software\FreefallWindows -Name Start -ErrorAction SilentlyContinue)) {
    throw 'Check requires an account without Freefall Desktop installed.'
}
function Invoke-PackageCheck([string]$action) {
    $status = Start-Process msiexec.exe -ArgumentList "$action ""$msi"" /qn /norestart" -WindowStyle Hidden -Wait -PassThru
    if ($status.ExitCode) { throw "msiexec $action failed with $($status.ExitCode)" }
}
Invoke-PackageCheck '/i'
try {
    if (!(Test-Path $link)) { throw "Missing Start menu shortcut" }
    $target = (New-Object -ComObject WScript.Shell).CreateShortcut($link).TargetPath
    if ($target -ne "$app\Freefall.exe") { throw "Wrong shortcut target $target" }
    $test = Start-Process $target -ArgumentList '--self-test' -WindowStyle Hidden -PassThru -WorkingDirectory $env:TEMP
    if (!$test.WaitForExit(45000)) { $test.Kill(); throw 'Installed demo timed out' }
    if ($test.ExitCode) { throw "Installed demo failed ($($test.ExitCode))" }
} finally {
    Invoke-PackageCheck '/x'
}
if ((Test-Path $link) -or (Test-Path "$app\Freefall.exe")) { throw 'Incomplete removal' }
Write-Output 'Installed desktop demo, shortcut and removal passed.'
