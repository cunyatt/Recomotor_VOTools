$appDir = Join-Path $env:APPDATA 'RecomotorAHK'
if (-not (Test-Path -LiteralPath $appDir)) { New-Item -ItemType Directory -Path $appDir -Force | Out-Null }
$credPath = Join-Path $appDir 'cred_francecasse.json'

Write-Host "=== Credenciales de FranceCasse (boutique.francecasse.fr / pro.francecasse.fr) ==="
Write-Host ""

$email = Read-Host "Email de FranceCasse"
if ([string]::IsNullOrWhiteSpace($email)) { throw "El email no puede estar vacio." }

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
    email = $email
    password = $password
} | ConvertTo-Json

[System.IO.File]::WriteAllText($credPath, $data, [System.Text.UTF8Encoding]::new($false))

$sessPath = Join-Path $appDir 'francecasse_session.json'
if (Test-Path -LiteralPath $sessPath) { Remove-Item -LiteralPath $sessPath -Force }

Write-Host ""
Write-Host "Credenciales de FranceCasse guardadas correctamente en $credPath"
