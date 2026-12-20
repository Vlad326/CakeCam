# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0
$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$iscc = @(
    "$env:ProgramFiles\Inno Setup 7\ISCC.exe"
    "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe"
    "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe"
    (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (!$iscc) { throw 'Inno Setup 7 is required.' }
Push-Location $PSScriptRoot
try {
    New-Item -ItemType Directory -Force -Path '..\build\installer' | Out-Null
    & $compiler /nologo /r:System.Drawing.dll /out:..\build\installer\Cards.exe Cards.cs
    if ($LASTEXITCODE) { throw 'Card renderer compilation failed.' }
    & ..\build\installer\Cards.exe ..\build\installer
    if ($LASTEXITCODE) { throw 'Card rendering failed.' }
    & $compiler /nologo /target:winexe /platform:x64 /optimize+ /win32icon:..\assets\CakeCam.ico /out:..\build\installer\CakeCam.exe Launcher.cs
    if ($LASTEXITCODE) { throw 'Launcher compilation failed.' }
    & $iscc /Qp CakeCam.iss
    if ($LASTEXITCODE) { throw 'Setup compilation failed.' }
} finally {
    Pop-Location
}
