$appDir = Join-Path $env:APPDATA 'RecomotorAHK'
if (-not (Test-Path -LiteralPath $appDir)) { New-Item -ItemType Directory -Path $appDir -Force | Out-Null }
$credPath = Join-Path $appDir 'cred_actualizaciones.json'

Write-Host "=== Token de actualizaciones de VOTools (GitHub) ==="
Write-Host ""
Write-Host "Token fine-grained de SOLO LECTURA (Contents: Read-only) del repo"
Write-Host "cunyatt/VOTools-releases. Ira cifrado dentro del instalador."
Write-Host "Pega el token (no se mostrara):"
$tokenSecure = Read-Host -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($tokenSecure)
try {
    $token = [Runtime.InteropServices.Marshal]::PtrToStringAuto($ptr)
} finally {
    if ($ptr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}
if ([string]::IsNullOrWhiteSpace($token)) { throw "El token no puede estar vacio." }

$data = @{ token = $token.Trim() } | ConvertTo-Json

[System.IO.File]::WriteAllText($credPath, $data, [System.Text.UTF8Encoding]::new($false))

Write-Host ""
Write-Host "Token de actualizaciones guardado correctamente en $credPath"
