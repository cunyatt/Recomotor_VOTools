# Empaquetado de VOTools

Cómo compilar, repartir y actualizar la app de escritorio. Misma receta que
RecomotorTools: PyInstaller para el `.exe` e Inno Setup para el instalador.

## Qué hace falta (solo en el PC que compila)

- Python 3 con `pip install -r requirements-dev.txt` (lo hace el `.bat`).
- [Inno Setup 7](https://jrsoftware.org/isdl.php) (el instalador x64 recomendado; el 6
  también sirve) para generar el instalador. Sin él se genera igualmente el `.exe` en
  `dist\VOTools\`.
- Las credenciales **compartidas** guardadas en este PC (`set_Credenciales_*.bat`):
  Opisto, Ecooparts, RicambiPro, FranceCasse, PRO (Neryus/UWP) y Ovoko. Las que
  falten no irán en el instalador y el `.bat` lo avisa.

## Compilar una versión

1. Subir la versión **en los dos sitios a la vez** (hay una prueba que lo vigila):
   - `vo_tools/__init__.py` → `__version__`
   - `VOTools.iss` → `#define AppVersion`
2. Ejecutar `COMPILAR_APP.bat`. En orden:
   1. instala dependencias,
   2. pasa las pruebas (si alguna falla, se para),
   3. cifra las credenciales compartidas en `assets\credenciales.bin`,
   4. genera `dist\VOTools\VOTools.exe` con PyInstaller,
   5. comprueba que el `.exe` arranca (`VOTools.exe --comprobar`),
   6. si encuentra Inno Setup, genera `Output\VOTools_Setup.exe`.
3. Si no tenías Inno Setup: abrir `VOTools.iss` en Inno Setup → **Compile**.

## Repartir

Se reparte un único fichero: `Output\VOTools_Setup.exe`.

- Se instala por usuario en `%LOCALAPPDATA%\Programs\VOTools` (no pide permisos de
  administrador) y crea el acceso en el menú Inicio (y en el escritorio, si se marca).
- Se instala encima de la versión anterior sin desinstalar.
- La primera vez cada compañero escribe **su** usuario y contraseña del CRM; se
  validan contra el login de Recomotor y se guardan en `%APPDATA%\RecomotorAHK\cred.json`.
  Si ya usa RecomotorTools en ese PC, ese login ya existe y no se le pregunta.
- Las credenciales compartidas se copian a `%APPDATA%\RecomotorAHK\` solo si faltan,
  o todas si el instalador trae un paquete más nuevo que el último restaurado.

## Seguridad del paquete de credenciales

`assets\credenciales.bin` va cifrado (AES-256-GCM), pero la clave está dentro de la
app: evita contraseñas en claro en el instalador, **no** aguanta a quien descompile
el `.exe`. Solo deben ir cuentas de empresa que se puedan dar a cualquiera que tenga
el instalador. El login personal (`cred.json`) nunca va dentro.

`assets\credenciales.bin`, `build\`, `dist\` y `Output\` están en `.gitignore`: no se
suben nunca al repositorio.

## Qué módulos salen

Todos los de `vo_tools/modules.py`. Para dejar uno fuera del instalador de los
compañeros, añadir su clave a `MODULOS_FUERA_DEL_INSTALADOR` en `vo_tools/edicion.py`:
el `.exe` lo oculta del menú; en desarrollo (`python -m vo_tools`) se sigue viendo.

## Desarrollo sin instalador

- App: `python -m vo_tools` (o `Iniciar_App.bat`).
- Menú de consola de siempre: `Iniciar.bat` (`Instalar.bat` + `set_Credenciales_*.bat`).
- Icono: `python scripts/generar_icono.py` regenera `assets\votools.ico`.
