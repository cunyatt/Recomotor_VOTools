$appDir = Join-Path $env:APPDATA 'RecomotorAHK'
if (-not (Test-Path -LiteralPath $appDir)) { New-Item -ItemType Directory -Path $appDir -Force | Out-Null }
$credPath = Join-Path $appDir 'cred_ovoko.json'

Write-Host "=== Credenciales de Ovoko (api.rrr.lt) ==="
Write-Host ""

$username = Read-Host "Username de Ovoko"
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

$userToken = Read-Host "user_token de Ovoko"
if ([string]::IsNullOrWhiteSpace($userToken)) { throw "El user_token no puede estar vacio." }

$data = @{
    username   = $username
    password   = $password
    user_token = $userToken
} | ConvertTo-Json

[System.IO.File]::WriteAllText($credPath, $data, [System.Text.UTF8Encoding]::new($false))

Write-Host ""
Write-Host "Credenciales de Ovoko guardadas correctamente en $credPath"
