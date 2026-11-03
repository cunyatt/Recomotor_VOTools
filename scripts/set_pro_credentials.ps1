$appDir = Join-Path $env:APPDATA 'RecomotorAHK'
if (-not (Test-Path -LiteralPath $appDir)) { New-Item -ItemType Directory -Path $appDir -Force | Out-Null }
$credPath = Join-Path $appDir 'cred_pro.json'

Write-Host "=== Token de la plataforma PRO (pro.mbrev.es) ==="
Write-Host ""

$token = Read-Host "Token de PRO (va a la URL, p.ex. /id/<token>/...)"
if ([string]::IsNullOrWhiteSpace($token)) { throw "El token no puede estar vacio." }

$data = @{
    token = $token
} | ConvertTo-Json

[System.IO.File]::WriteAllText($credPath, $data, [System.Text.UTF8Encoding]::new($false))

Write-Host ""
Write-Host "Token de PRO guardado correctamente en $credPath"
