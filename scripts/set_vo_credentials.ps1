$appDir = Join-Path $env:APPDATA 'RecomotorAHK'
if (-not (Test-Path -LiteralPath $appDir)) { New-Item -ItemType Directory -Path $appDir -Force | Out-Null }
$credPath = Join-Path $appDir 'cred.json'

if (Test-Path -LiteralPath $credPath) {
    Write-Host "Ya existe un login de VentaOnline/CRM guardado en este ordenador"
    Write-Host "($credPath) -- probablemente de RecomotorTools, si ya lo usas aqui."
    $resp = Read-Host "Quieres sobrescribirlo con uno nuevo? (S/N) [N]"
    if ($resp -notmatch '^[sS]') {
        Write-Host "No se ha cambiado nada. Ya puedes usar el menu normalmente."
        exit 0
    }
}

Write-Host "=== Credenciales de VentaOnline / CRM ==="
Write-Host ""

$username = Read-Host "Usuario de VentaOnline (tu email de recomotor.com)"
if ([string]::IsNullOrWhiteSpace($username)) { throw "El usuario no puede estar vacio." }

Write-Host "Introduce la contrasena (no se mostrara):"
$passwordSecure = Read-Host -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($passwordSecure)
try {
    $password = [Runtime.InteropServices.Marshal]::PtrToStringAuto($ptr)
} finally {
    if ($ptr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}
if ([string]::IsNullOrWhiteSpace($password)) { throw "La contrasena no puede estar vacia." }

$data = @{
    username = $username
    password = $password
} | ConvertTo-Json

[System.IO.File]::WriteAllText($credPath, $data, [System.Text.UTF8Encoding]::new($false))

$tokenCache = Join-Path $appDir 'vo_facturas_token_cache.json'
if (Test-Path -LiteralPath $tokenCache) { Remove-Item -LiteralPath $tokenCache -Force }

Write-Host ""
Write-Host "Credenciales de VentaOnline guardadas correctamente en $credPath"