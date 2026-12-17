# Run on a clean Windows account. Only packages installed by this check may be removed.
param([string]$Version, [switch]$Upgrade)
$ErrorActionPreference = 'Stop'
if (!$Version) { $Version = & "$PSScriptRoot\..\.venv\Scripts\python.exe" "$PSScriptRoot\identity.py" }
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "Missing Kitewake release version" }
$installer = New-Object -ComObject WindowsInstaller.Installer
$family = '{984766B9-87FA-46E2-BCEF-C607EE1FA670}'
$programs = [Environment]::GetFolderPath('Programs')
$app = "$env:LOCALAPPDATA\Kitewake"
$link = Join-Path $programs 'Kitewake.lnk'
$oldApp = "$env:LOCALAPPDATA\FreefallDesktop"
$oldLink = Join-Path $programs 'Freefall Desktop.lnk'
$msi = (Resolve-Path -LiteralPath "$PSScriptRoot\..\dist\Kitewake-$Version-x64.msi").Path

function Get-RelatedProducts {
    # PowerShell 7 does not expose these indexed COM properties as normal methods.
    $items = $installer.GetType().InvokeMember('RelatedProducts', 'GetProperty', $null, $installer, @($family))
    $count = $items.GetType().InvokeMember('Count', 'GetProperty', $null, $items, $null)
    for ($i = 0; $i -lt $count; $i++) {
        $items.GetType().InvokeMember('Item', 'GetProperty', $null, $items, @($i))
    }
}

function Test-InstallMarker([string]$key) {
    $path = "HKCU:\Software\$key"
    return (Test-Path -LiteralPath $path) -and ('Start' -in (Get-Item -LiteralPath $path).GetValueNames())
}

function Assert-CleanAccount {
    if ((Get-RelatedProducts) -or (Test-InstallMarker 'Kitewake') -or (Test-InstallMarker 'FreefallWindows') -or
        (Test-Path -LiteralPath $app) -or (Test-Path -LiteralPath $link) -or
        (Test-Path -LiteralPath $oldApp) -or (Test-Path -LiteralPath $oldLink)) {
        throw 'Check requires an account without Kitewake or Freefall Desktop installed.'
    }
}

function Invoke-PackageCheck([string]$action, [string]$package) {
    $status = Start-Process msiexec.exe -ArgumentList "$action ""$package"" /qn /norestart" -WindowStyle Hidden -Wait -PassThru
    if ($status.ExitCode) { throw "msiexec $action failed with $($status.ExitCode)" }
}

function Install-TestPackage([string]$path) {
    $db = $installer.OpenDatabase($path, 0)
    $view = $db.OpenView('SELECT Property, Value FROM Property')
    $view.Execute()
    $properties = @{}
    while ($row = $view.Fetch()) { $properties[$row.StringData(1)] = $row.StringData(2) }
    $view.Close()
    $code = $properties.ProductCode
    if ($properties.UpgradeCode -ne $family -or !$code -or $code -in @(Get-RelatedProducts)) {
        throw "Unexpected or already installed MSI product in $path"
    }
    Invoke-PackageCheck '/i' $path
    $created.Push($code)
    if ($code -notin @(Get-RelatedProducts)) { throw "Missing MSI registration for $path" }
}

Assert-CleanAccount
$created = [System.Collections.Generic.Stack[string]]::new()
try {
    if ($Upgrade) {
        $previous = (Resolve-Path -LiteralPath "$PSScriptRoot\..\dist\Freefall-Desktop-0.4.0-x64.msi").Path
        Install-TestPackage $previous
        if (!(Test-Path -LiteralPath "$oldApp\Freefall.exe") -or !(Test-Path -LiteralPath $oldLink)) {
            throw 'Previous desktop package did not install correctly.'
        }
    }
    Install-TestPackage $msi
    if (@(Get-RelatedProducts).Count -ne 1 -or (Test-Path -LiteralPath "$oldApp\Freefall.exe") -or
        (Test-Path -LiteralPath $oldLink) -or (Test-InstallMarker 'FreefallWindows')) {
        throw 'Previous desktop installation was not replaced.'
    }
    if (!(Test-Path -LiteralPath $link) -or !(Test-InstallMarker 'Kitewake')) { throw 'Missing Start menu registration.' }
    $target = (New-Object -ComObject WScript.Shell).CreateShortcut($link).TargetPath
    if ($target -ne "$app\Kitewake.exe") { throw "Wrong shortcut target $target" }
    $info = (Get-Item -LiteralPath $target).VersionInfo
    if ($info.ProductName -ne 'Kitewake' -or "$($info.ProductMajorPart).$($info.ProductMinorPart).$($info.ProductBuildPart)" -ne $Version) {
        throw 'Unexpected product name or version in Kitewake.exe.'
    }
    foreach ($file in 'CREDITS.md', 'LICENSE.txt') {
        if (!(Select-String -LiteralPath "$app\$file" -SimpleMatch 'Freefall contributors' -Quiet)) {
            throw "Missing Freefall attribution in $file"
        }
    }
    $test = Start-Process $target -ArgumentList '--self-test' -WindowStyle Hidden -PassThru -WorkingDirectory $env:TEMP
    if (!$test.WaitForExit(45000)) { $test.Kill(); throw 'Installed demo timed out' }
    if ($test.ExitCode) { throw "Installed demo failed ($($test.ExitCode))" }
} finally {
    foreach ($code in $created) {
        if ($code -in @(Get-RelatedProducts)) { Invoke-PackageCheck '/x' $code }
    }
}
Assert-CleanAccount
Write-Output 'Kitewake installation, credits, shortcut, demo and removal passed.'
