$ErrorActionPreference = "Stop"
$compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$assembly = Get-ChildItem "$env:WINDIR\Microsoft.NET\assembly\GAC_MSIL\System.Speech" -Recurse -Filter System.Speech.dll | Select-Object -First 1
if (!$assembly) { throw "Install .NET Framework 4.8 with System.Speech." }
$out = Join-Path $PSScriptRoot '..\clients\target\release'
New-Item -Force -ItemType Directory $out | Out-Null
& $compiler /nologo /optimize+ /target:exe /platform:x64 "/reference:$($assembly.FullName)" "/out:$out\KitewakeSpeech.exe" "$PSScriptRoot\Speech.cs"
if ($LASTEXITCODE) { throw 'Speech compilation failed' }
