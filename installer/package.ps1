param(
    [string]$Compiler = ".build\compiler\ISCC.exe",
    [string]$CRT
)
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\.."
if (!$CRT) {
    $CRT = (Get-Item "C:\Program Files (x86)\Microsoft Visual Studio\2022\*\VC\Redist\MSVC\*\x64\Microsoft.VC143.CRT" |
        Sort-Object FullName -Descending | Select-Object -First 1).FullName
}
if (!$CRT -or !(Test-Path "$CRT\msvcp140.dll")) { throw 'Missing Visual Studio x64 redistributable directory' }
$root = ".build\stage\dist\TNGHOffline\_internal"
Copy-Item "$CRT\*.dll" $root
$models = "$root\rapidocr\models"
foreach ($name in 'PP-OCRv6_det_small.onnx','PP-OCRv6_rec_small.onnx','ch_PP-OCRv5_det_mobile.onnx') {
    if (Test-Path "$models\$name") { Remove-Item -LiteralPath "$models\$name" }
}
foreach ($name in 'latin_PP-OCRv5_rec_mobile.onnx','ch_PP-OCRv4_det_mobile.onnx') {
    if (!(Test-Path "$models\$name")) { throw "Missing $name" }
}
$blocked = Get-ChildItem $root -Recurse -File | Where-Object {
    $_.Name -match '^(.*frida.*|.*\.log|.*\.png|config\.json|game_target\.json|window_layout\.json|.*_config\.json)$'
}
if ($blocked) { throw "Unexpected files $blocked" }
& $Compiler -q installer\setup.iss
if ($LASTEXITCODE) { throw 'Inno Setup failed' }
Get-FileHash .build\Setup.exe
