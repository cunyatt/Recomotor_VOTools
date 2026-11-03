# Publicación y actualización automática (GitHub Actions + GitHub Releases)

Guía para montar en RecomotorTools lo mismo que ya funciona en VOTools
(`cunyatt/Recomotor_VOTools`, PR #7): **nadie vuelve a ejecutar `COMPILAR_APP.bat`**
para repartir una versión, y los compañeros se actualizan solos desde la app.

## Cómo funciona

1. Se fusiona en `main` un PR que sube `__version__` (y `AppVersion` del `.iss`).
2. GitHub Actions (runner Windows) pasa las pruebas, mete el paquete cifrado de
   credenciales desde un secreto, compila el `.exe` con PyInstaller, comprueba que
   arranca (`--comprobar`), genera el instalador con Inno Setup y lo publica como
   release `vX.Y.Z` en un **repo privado aparte que solo guarda instaladores**.
3. Cada app instalada, al arrancar (solo el `.exe`, no desde código), consulta la
   última release. Si es más nueva pregunta, descarga `..._Setup.exe`, lo lanza con
   `/SILENT` y se cierra; el instalador vuelve a abrir la app al acabar.
   También hay "Buscar actualizaciones" en el menú del avatar.

### Por qué un repo de releases aparte

El repo del código es privado: la app necesita un token para descargar. Ese token va
dentro del instalador (en el paquete cifrado de credenciales compartidas), y quien
descompile el `.exe` podría sacarlo. Con un repo solo de instaladores y un token de
**solo lectura limitado a ese repo**, lo peor que se puede hacer con él es bajar el
instalador, que ya tienen todos. El código queda fuera de su alcance.

## Preparación (una sola vez)

1. **Repo de releases**: https://github.com/new → nombre p.ej. `RecomotorTools-releases`,
   **Private**, marcar **Add a README file** (una release necesita al menos un commit).
2. **Token de lectura** (lo usa la app): https://github.com/settings/personal-access-tokens/new
   - Repository access → *Only select repositories* → el repo de releases.
   - Permissions → Repository permissions → **Contents: Read-only**.
   - Caducidad: la más lejana posible (si caduca, nadie recibe versiones nuevas;
     la app sigue funcionando).
   - Guardarlo en `%APPDATA%\RecomotorAHK\cred_actualizaciones.json` como
     `{"token": "github_pat_..."}` (en VOTools lo hace `set_Credenciales_Actualizaciones.bat`).
3. **Token de escritura** (lo usa Actions): igual pero **Contents: Read and write**.
   Guardarlo en el repo del código → Settings → Secrets and variables → Actions →
   secreto `RELEASES_TOKEN`.
4. **Secreto con el paquete de credenciales**: generar `assets/credenciales.bin`
   (con `cred_actualizaciones.json` incluido) y subirlo en base64:
   ```powershell
   python -m <paquete>.credenciales_bundle empaquetar
   [Convert]::ToBase64String([IO.File]::ReadAllBytes('assets\credenciales.bin')) | gh secret set CREDENCIALES_BIN_B64 --repo <owner>/<repo>
   ```
   Repetir solo si cambia una cuenta compartida o el token de lectura.
5. Primera publicación: Actions → *Publicar versión* → **Run workflow**.

## Cambios en el código

### 1. `credenciales_bundle.py`
Añadir `"cred_actualizaciones.json"` a `FICHEROS_COMPARTIDOS` (así el token viaja
cifrado en el instalador y se restaura en `%APPDATA%\RecomotorAHK\`).

### 2. Módulo nuevo `actualizador.py`
Ver `vo_tools/actualizador.py` en Recomotor_VOTools. Resumen:
- `buscar(actual)`: `GET https://api.github.com/repos/<releases>/releases/latest`
  con `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`,
  `X-GitHub-Api-Version: 2022-11-28`. Sin token → `None` (desarrollo). 404 → `None`
  (aún no hay releases). Compara versiones como tuplas de números.
  Busca el asset por nombre (`..._Setup.exe`) y devuelve su `url` de la API.
- `descargar(nueva)`: `GET` a la `url` del asset con `Accept: application/octet-stream`
  y `follow_redirects=True`. GitHub redirige a su almacén; httpx quita el
  `Authorization` al cambiar de dominio (tiene que ser así, o el almacén rechaza).
  Se escribe a `.part` y se renombra al acabar.
- `lanzar_instalador(ruta)`: `subprocess.Popen([ruta, "/SILENT", "/SUPPRESSMSGBOXES",
  "/NORESTART", "/CLOSEAPPLICATIONS"])` y luego la app hace `quit()`.

### 3. Ventana principal
- `buscar_actualizaciones(manual=False)` con `run_in_thread`. Automática: errores de
  red callados. Manual (menú): avisa "ya tienes la última" o el error.
- Si hay nueva: `confirmar(...)` → `QProgressDialog` → descargar → lanzar → `quit()`.
- En `app.py`, tras `ventana.show()`, solo si `getattr(sys, "frozen", False)` y no
  `--comprobar`: `QTimer.singleShot(2000, ventana.buscar_actualizaciones)`.

### 4. Instalador `.iss`
Que la app se reabra tras la instalación silenciosa:
```
[Run]
Filename: "{app}\App.exe"; Description: "Abrir App"; Flags: nowait postinstall skipifsilent
Filename: "{app}\App.exe"; Flags: nowait; Check: WizardSilent
```
El `AppId` no puede cambiar nunca (si no, se instala al lado en vez de encima).

### 5. Workflow `.github/workflows/release.yml`
Copiar el de Recomotor_VOTools y cambiar nombres (`vo_tools`, `VOTools.spec`,
`VOTools.iss`, `REPO_RELEASES`). Disparadores: `push` a `main` con
`paths: ["<paquete>/__init__.py"]` y `workflow_dispatch`. Pasos:
1. `actions/checkout@v4`, `actions/setup-python@v5` (misma versión de Python que en local).
2. Leer `__version__`; si `gh release view vX.Y.Z --repo <releases>` existe, no hacer nada.
3. `pip install -r requirements-dev.txt` y `pytest`.
4. Decodificar `CREDENCIALES_BIN_B64` a `assets/credenciales.bin` y comprobar que
   incluye `cred_actualizaciones.json` (si no, los compañeros no recibirían versiones).
5. PyInstaller, y `Start-Process ...exe --comprobar -Wait -PassThru` (ExitCode 0).
6. Inno Setup: buscar `ISCC.exe` en `C:\Program Files*\Inno Setup *`; si no está,
   `choco install innosetup -y`.
7. `gh release create vX.Y.Z Output/..._Setup.exe --repo <releases> --title ... --notes ...`
   con `GH_TOKEN: ${{ secrets.RELEASES_TOKEN }}`.

### 6. Pruebas recomendadas (sin red, `httpx.MockTransport`)
Comparación de versiones; sin token no consulta; 404 → nada; 401 → error;
misma/antigua versión o sin asset → nada; descarga sigue la redirección **sin**
mandar el token fuera; descarga fallida no deja instalador a medias; argumentos
`/SILENT`; el `.iss` contiene `Check: WizardSilent`; el token está en
`FICHEROS_COMPARTIDOS`.

## A partir de aquí

- Repartir versión = subir `__version__` y `AppVersion` en un PR y fusionarlo.
- Desarrollo diario: `git pull` y `python -m <paquete>`, sin compilar.
- La primera vez hay que instalar a mano la versión que ya trae el actualizador;
  desde entonces, todo solo.
