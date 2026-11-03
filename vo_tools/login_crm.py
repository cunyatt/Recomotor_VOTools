"""Login único del CRM en el primer arranque.

Si el PC no tiene ``%APPDATA%\\RecomotorAHK\\cred.json`` (el login personal de
VentaOnline/CRM, el mismo que usan RecomotorTools y ``set_Credenciales_VO.bat``),
la app lo pide una sola vez, lo valida contra Keycloak y lo guarda con el
mismo formato que el script de PowerShell. Si ya existe, no pregunta nada.
"""

from __future__ import annotations

import json

import httpx
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QVBoxLayout, QWidget

import src.crm.vo_client as vc
from vo_tools import APP_NOMBRE
from vo_tools.ui.components import Button, InfoBar
from vo_tools.workers import run_in_thread


class CredencialesInvalidasError(RuntimeError):
    """Keycloak ha rechazado el usuario o la contraseña."""


def necesita_login() -> bool:
    try:
        vc.cargar_credenciales()
    except vc.SinCredencialesVOError:
        return True
    except (json.JSONDecodeError, OSError):
        return True
    return False


def validar_credenciales(usuario: str, contrasena: str,
                         cli: httpx.Client | None = None) -> str:
    """Pide un token a Keycloak (client_id vo y, si no, crm). Devuelve el
    client_id que ha funcionado. No guarda nada."""
    propio = cli is None
    cli = cli or httpx.Client(timeout=30.0)
    try:
        ultimo = ""
        for cid in vc.VO_CLIENT_IDS:
            try:
                r = cli.post(vc.AUTH_URL, data={"grant_type": "password", "client_id": cid,
                                                "username": usuario, "password": contrasena},
                             headers={"Content-Type": "application/x-www-form-urlencoded"})
            except httpx.HTTPError as e:
                raise ConnectionError(f"No se ha podido conectar con el login: {e}") from e
            if r.status_code == 200 and r.json().get("access_token"):
                return cid
            ultimo = f"HTTP {r.status_code}"
        raise CredencialesInvalidasError(f"Usuario o contraseña incorrectos ({ultimo}).")
    finally:
        if propio:
            cli.close()


def guardar_credenciales(usuario: str, contrasena: str) -> None:
    """Mismo formato que scripts/set_vo_credentials.ps1 (JSON UTF-8 sin BOM) y
    borra la caché de token para que se use el login nuevo."""
    ruta = vc._cred_path()
    ruta.write_text(json.dumps({"username": usuario, "password": contrasena}),
                    encoding="utf-8")
    try:
        vc._token_cache_path().unlink(missing_ok=True)
    except OSError:
        pass


class DialogoLogin(QDialog):
    """Tarjeta «Entrar» del diseño Recomotor: usuario, contraseña y botón."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NOMBRE} — Entrar")
        self.setObjectName("Fondo")
        self.setMinimumWidth(380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(6)
        lay.addWidget(QLabel("Entrar", objectName="TituloModulo"))
        sub = QLabel("Tu usuario de VentaOnline / CRM. Se pide solo la primera vez.",
                     objectName="Subtitulo")
        sub.setWordWrap(True)
        lay.addWidget(sub)
        lay.addSpacing(12)

        lay.addWidget(QLabel("Usuario", objectName="Etiqueta"))
        self.usuario = QLineEdit()
        self.usuario.setPlaceholderText("nombre@recomotor.com")
        lay.addWidget(self.usuario)
        lay.addSpacing(6)
        lay.addWidget(QLabel("Contraseña", objectName="Etiqueta"))
        self.contrasena = QLineEdit()
        self.contrasena.setEchoMode(QLineEdit.EchoMode.Password)
        self.contrasena.returnPressed.connect(self.entrar)
        lay.addWidget(self.contrasena)
        lay.addSpacing(10)

        self.aviso = InfoBar()
        lay.addWidget(self.aviso)
        self.btn_entrar = Button("Entrar", "primario", self.entrar)
        lay.addWidget(self.btn_entrar)
        pie = QLabel("Si has perdido el acceso, pídelo a quien te dio la app.",
                     objectName="TextoSuave")
        pie.setWordWrap(True)
        pie.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addSpacing(6)
        lay.addWidget(pie)

    def entrar(self) -> None:
        usuario = self.usuario.text().strip()
        contrasena = self.contrasena.text()
        if not (usuario and contrasena):
            self.aviso.mostrar("Escribe el usuario y la contraseña.", "aviso")
            return
        self._ocupado(True)
        run_in_thread(validar_credenciales, usuario, contrasena,
                      on_ok=lambda _cid: self._ok(usuario, contrasena),
                      on_error=self._fallo)

    def _ok(self, usuario: str, contrasena: str) -> None:
        try:
            guardar_credenciales(usuario, contrasena)
        except OSError as e:
            self._fallo(e)
            return
        self.accept()

    def _fallo(self, exc: BaseException) -> None:
        self._ocupado(False)
        self.contrasena.clear()
        self.contrasena.setFocus()
        self.aviso.mostrar(str(exc), "error")

    def _ocupado(self, ocupado: bool) -> None:
        self.btn_entrar.setEnabled(not ocupado)
        self.btn_entrar.setText("Comprobando…" if ocupado else "Entrar")
        self.usuario.setEnabled(not ocupado)
        self.contrasena.setEnabled(not ocupado)
