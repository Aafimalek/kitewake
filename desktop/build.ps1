param([ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version, [switch]$PortableOnly)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot '..')
function Invoke-BuildStep {
    $program, $parameters = $args
    $parameters = @($parameters)
    & $program @parameters
    if ($LASTEXITCODE) { throw "$program failed with $LASTEXITCODE" }
}
$python = "$PWD\.venv\Scripts\python.exe"
if (!$Version) { $Version = & $python desktop/identity.py }
if (!$Version) { throw "Missing Kitewake release version" }
Invoke-BuildStep cargo build --locked --manifest-path clients/Cargo.toml -p freefall-windows --bin freefall-worker --release
& "$PSScriptRoot\compile-speech.ps1"
New-Item -ItemType Directory -Force build | Out-Null
Invoke-BuildStep $python desktop/identity.py build/version.txt $Version
Copy-Item "clients/target/release/freefall-worker.exe" "build/KitewakeWorker.exe" -Force
Invoke-BuildStep $python -c "import sys;sys.path.insert(0,'desktop');from widgets import icon;from PySide6.QtWidgets import QApplication;app=QApplication([]);assert icon().pixmap(128,128).save('build/Kitewake.ico')"
Invoke-BuildStep $python -m PyInstaller --noconfirm --windowed --onedir --distpath "$PWD\dist\$Version" --name Kitewake --version-file "$PWD\build\version.txt" --specpath build `
    --icon "$PWD\build\Kitewake.ico" --collect-submodules freefall.providers --collect-submodules freefall.live `
    --collect-submodules freefall.decide --collect-data freefall --collect-data _sounddevice_data `
    --collect-data onnx_asr --copy-metadata onnx-asr --copy-metadata onnxruntime --copy-metadata numpy `
    --add-binary "$PWD\build\KitewakeWorker.exe;." `
    --add-binary "$PWD\clients\target\release\KitewakeSpeech.exe;." desktop/main.py
$stage = "$PWD\dist\$Version\Kitewake"
Copy-Item CREDITS.md $stage
Copy-Item LICENSE "$stage\LICENSE.txt"
Copy-Item desktop/licenses $stage -Recurse -Force
Invoke-BuildStep $python desktop/notices.py $stage
$test = Start-Process "$stage\Kitewake.exe" -ArgumentList '--self-test' -WindowStyle Hidden -PassThru
if (!$test.WaitForExit(45000)) { $test.Kill(); throw 'Frozen demo timeout' }
if ($test.ExitCode) { throw "Frozen demo failed ($($test.ExitCode))" }
$base = "$PWD\dist\Kitewake-$Version-x64"
Invoke-BuildStep tar.exe -a -cf "$base.zip" -C "dist/$Version" Kitewake
if (!$PortableOnly) {
    $wix = "$PWD\.tools\wix\wix.exe"
    if (!(Test-Path $wix)) { Invoke-BuildStep dotnet tool install wix --tool-path .tools/wix --version 5.0.2 }
    Invoke-BuildStep $wix build desktop/Kitewake.wxs -arch x64 -d "Stage=$stage" -d "Version=$Version" -o "$base.msi" -pdbtype none
}
Get-ChildItem "$base.*" | Get-FileHash | ForEach-Object {
    $_.Hash.ToLowerInvariant() + "  " + (Split-Path $_.Path -Leaf)
} | Set-Content -Encoding ascii dist/SHA256SUMS.txt
