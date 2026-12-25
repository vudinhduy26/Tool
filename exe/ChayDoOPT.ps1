# Chi doc OPT Tui B, khong mua, khong huy.
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',"`"$PSCommandPath`""
    exit
}
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Set-Location -LiteralPath $PSScriptRoot
if (Get-Process -Name 'TNGH-Tool' -ErrorAction SilentlyContinue) { Write-Host 'Hay dong TNGH-Tool dang mo roi chay lai.'; Read-Host 'Enter de thoat'; exit }
$games = @(Get-Process -Name xajh -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 })
if ($games.Count -eq 0) { Write-Host 'Khong thay game dang mo.'; Read-Host 'Enter de thoat'; exit }
$i = 0
if ($games.Count -gt 1) {
    for ($k = 0; $k -lt $games.Count; $k++) { Write-Host ("{0}. PID {1}  {2}" -f ($k + 1), $games[$k].Id, $games[$k].MainWindowTitle) }
    $n = 0
    if (-not [int]::TryParse((Read-Host 'Chon so thu tu'), [ref]$n) -or $n -lt 1 -or $n -gt $games.Count) { Write-Host 'So khong dung, dung lai.'; Read-Host 'Enter de thoat'; exit }
    $i = $n - 1
}
$game = $games[$i]
Write-Host ("Dang do: PID {0}  {1}" -f $game.Id, $game.MainWindowTitle)
Write-Host 'Dua chuot ra ngoai cua so game va cho toi da khoang 3 phut...'
$p = Start-Process -FilePath (Join-Path $PSScriptRoot 'TNGH-Tool.exe') -ArgumentList '--do-bo-nho', "$($game.Id)" -PassThru -Wait
Write-Host "Xong, ma ket thuc $($p.ExitCode)."
Read-Host 'Enter de dong'
