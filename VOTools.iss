; Instalador de VOTools (Inno Setup 7; también compila con el 6).
; Antes: COMPILAR_APP.bat (genera dist\VOTools\). Después abrir este fichero en
; Inno Setup y Compile -> Output\VOTools_Setup.exe. Ver EMPAQUETADO_VOTools.md.
; La versión tiene que coincidir con vo_tools/__init__.py (__version__).

#define AppName "VOTools"
#define AppVersion "2.3.13"

[Setup]
AppId={{73B7C415-589D-4914-AB7C-5505BF554FB5}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Recomotor
; Por usuario, sin pedir permisos de administrador.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
OutputDir=Output
OutputBaseFilename=VOTools_Setup
SetupIconFile=assets\votools.ico
UninstallDisplayIcon={app}\VOTools.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
; Siempre deja un registro («Setup Log ….txt» en %TEMP%) para saber por qué ha
; fallado una actualización silenciosa.
SetupLogging=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "escritorio"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"

[InstallDelete]
; Al instalar encima de una versión anterior, no dejar librerías viejas.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\VOTools\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\VOTools.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\VOTools.exe"; Tasks: escritorio

[Run]
Filename: "{app}\VOTools.exe"; Description: "Abrir VOTools"; Flags: nowait postinstall skipifsilent
; Actualización desde la app (/SILENT): volver a abrirla al acabar.
Filename: "{app}\VOTools.exe"; Flags: nowait; Check: WizardSilent

[Code]
// Al actualizar desde la app, el instalador arranca mientras VOTools todavía se
// está cerrando (hilos, procesos de QtWebEngine). Si encuentra un fichero de
// _internal en uso, en modo silencioso aborta y lo deshace todo sin avisar
// (pasó de 1.7.0 a 2.1.1 el 08/11/2026). Antes de copiar nada: esperar hasta 20 s
// a que se cierren los procesos que corren desde {app} y, si siguen, cerrarlos.
function EsperarVOToolsCerrado(Dir: String): Boolean;
var
  Script: String;
  Codigo: Integer;
begin
  StringChangeEx(Dir, '''', '''''', True);
  Script :=
    '$d = ''' + AddBackslash(Dir) + ''';' +
    '$f = { Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($d, [StringComparison]::OrdinalIgnoreCase) } };' +
    '$t = (Get-Date).AddSeconds(20);' +
    'while ((& $f) -and (Get-Date) -lt $t) { Start-Sleep -Milliseconds 500 };' +
    '& $f | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue };' +
    'Start-Sleep -Seconds 1;' +
    'if (& $f) { exit 1 } else { exit 0 }';
  Log('Esperando a que VOTools se cierre en ' + Dir);
  Result := Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' + Script + '"',
    '', SW_HIDE, ewWaitUntilTerminated, Codigo) and (Codigo = 0);
  Log('Resultado de la espera: ' + IntToStr(Codigo));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if DirExists(ExpandConstant('{app}')) and not EsperarVOToolsCerrado(ExpandConstant('{app}')) then
    Result := 'VOTools sigue abierto. Ciérralo y vuelve a ejecutar la actualización.';
end;
