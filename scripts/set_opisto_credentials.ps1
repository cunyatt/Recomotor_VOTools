$appDir = Join-Path $env:APPDATA 'RecomotorAHK'
if (-not (Test-Path -LiteralPath $appDir)) { New-Item -ItemType Directory -Path $appDir -Force | Out-Null }
$credPath = Join-Path $appDir 'cred_opisto.json'

Write-Host "=== Credenciales de Opisto Connect (cuenta compartida) ==="
Write-Host ""

$login = Read-Host "Usuario Opisto (el nombre de cuenta, no un email)"
if ([string]::IsNullOrWhiteSpace($login)) { throw "El usuario no puede estar vacio." }

Write-Host "Introduce la contrasena Opisto Connect (no se mostrara):"
$passwordSecure = Read-Host -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($passwordSecure)
try {
    $password = [Runtime.InteropServices.Marshal]::PtrToStringAuto($ptr)
} finally {
    if ($ptr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}
if ([string]::IsNullOrWhiteSpace($password)) { throw "La contrasena no puede estar vacia." }

$casseIdDefecto = '6245'
$casseId = Read-Host "Id de cuenta (CasseId) en Opisto [$casseIdDefecto]"
if ([string]::IsNullOrWhiteSpace($casseId)) { $casseId = $casseIdDefecto }

Write-Host ""
Write-Host "=== Credenciales API REST opisto.pro (marcar pedidos enviados) ==="
Write-Host ""

$restSecretId = Read-Host "Secret ID (rest_secret_id)"
if ([string]::IsNullOrWhiteSpace($restSecretId)) { throw "El Secret ID no puede estar vacio." }

$restUsername = Read-Host "Usuario REST (rest_username, ej: desguaces-vinaros)"
if ([string]::IsNullOrWhiteSpace($restUsername)) { throw "El usuario REST no puede estar vacio." }

Write-Host "Introduce la contrasena REST (no se mostrara):"
$restPassSecure = Read-Host -AsSecureString
$ptr2 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($restPassSecure)
try {
    $restPassword = [Runtime.InteropServices.Marshal]::PtrToStringAuto($ptr2)
} finally {
    if ($ptr2 -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr2) }
}
if ([string]::IsNullOrWhiteSpace($restPassword)) { throw "La contrasena REST no puede estar vacia." }

$data = @{
    login          = $login
    password       = $password
    casse_id       = $casseId
    rest_secret_id = $restSecretId
    rest_username  = $restUsername
    rest_password  = $restPassword
} | ConvertTo-Json

[System.IO.File]::WriteAllText($credPath, $data, [System.Text.UTF8Encoding]::new($false))

foreach ($nombre in @('opisto_session.json', 'opisto_vo_facturas_session.json')) {
    $sessPath = Join-Path $appDir $nombre
    if (Test-Path -LiteralPath $sessPath) { Remove-Item -LiteralPath $sessPath -Force }
}

Write-Host ""
Write-Host "Credenciales de Opisto guardadas correctamente en $credPath"