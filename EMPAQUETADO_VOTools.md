# Empaquetado de VOTools

Cómo compilar, repartir y actualizar la app de escritorio. Misma receta que
RecomotorTools: PyInstaller para el `.exe` e Inno Setup para el instalador.

## Qué hace falta (solo en el PC que compila)

- Python 3 con `pip install -r requirements-dev.txt` (lo hace el `.bat`). Incluye el repo
  privado `cunyatt/recomotor-conectors` (conectores de chat): hace falta git y acceso a
  GitHub con esa cuenta, o tenerlo al lado y
  `pip install -e ../recomotor-conectors --config-settings editable_mode=compat`
  (sin `compat`, PyInstaller no ve el paquete y el `.exe` falla al arrancar).
  Los compañeros que usan `VOTools_Setup.exe` no necesitan nada: va dentro del `.exe`.
  En GitHub Actions lo instala el secreto `CONECTORES_TOKEN` (solo lectura).
- [Inno Setup 7](https://jrsoftware.org/isdl.php) (el instalador x64 recomendado; el 6
  también sirve) para generar el instalador. Sin él se genera igualmente el `.exe` en
  `dist\VOTools\`.
- Las credenciales **compartidas** guardadas en este PC (`set_Credenciales_*.bat`):
  Opisto, Ecooparts, RicambiPro, FranceCasse, PRO (Neryus/UWP) y Ovoko. Las que
  falten no irán en el instalador y el `.bat` lo avisa.

## Publicar una versión (automático)

Ya no hace falta compilar en el PC. Al fusionar en `main` un PR que suba
`__version__` (y `AppVersion` del `.iss`), GitHub Actions
(`.github/workflows/release.yml`) pasa las pruebas, compila el `.exe` y el
instalador y lo publica como release `vX.Y.Z` en el repo privado
`cunyatt/VOTools-releases`. También se puede lanzar a mano: **Actions →
Publicar versión → Run workflow** (si esa versión ya está publicada, no hace nada).

Cada VOTools instalado mira al arrancar si hay una release más nueva; si la
hay, pregunta, la descarga, se instala en silencio y se vuelve a abrir. También
desde el menú del avatar → **Buscar actualizaciones**.

### Preparación (una sola vez)

1. Crear el repo **privado** `cunyatt/VOTools-releases` marcando *Add a README*
   (una release necesita al menos un commit). Solo guarda instaladores.
2. Crear dos tokens *fine-grained* en GitHub (Settings → Developer settings →
   Fine-grained tokens), los dos con acceso **solo** a `VOTools-releases`:
   - **Lectura** (Contents: Read-only): lo usa la app de cada compañero. Guardarlo
     con `set_Credenciales_Actualizaciones.bat`.
   - **Escritura** (Contents: Read and write): lo usa GitHub Actions. Guardarlo en
     el repo `Recomotor_VOTools` → Settings → Secrets and variables → Actions →
     secreto `RELEASES_TOKEN`.
3. Ejecutar `SUBIR_CREDENCIALES_GITHUB.bat`: cifra las credenciales compartidas de
   este PC (con el token de lectura) y las sube como secreto `CREDENCIALES_BIN_B64`.
   Repetirlo solo si cambia alguna cuenta compartida o caduca el token de lectura.

Si el token de lectura caduca, los compañeros no verán versiones nuevas (la app
sigue funcionando): crear otro, repetir el paso 3 y publicar una versión nueva,
que habrá que instalar a mano esa vez.

## Compilar una versión a mano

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
