"""WhatsApp Web dentro de la app (como el Centro de Operaciones de
RecomotorTools). Pedido por el usuario el 07/11/2026: «WhatsappWeb també potser
ajuda bastant».

Es la web oficial (https://web.whatsapp.com) en un navegador incrustado (Qt
WebEngine): no se automatiza nada, se usa igual que en Chrome. La sesión
(vincular el dispositivo con el QR) se guarda en
``%APPDATA%\\RecomotorAHK\\whatsapp_web\\`` para no tener que escanear cada vez.

Ojo: ``VOTools.spec`` excluye hoy Qt WebEngine para que el .exe pese menos. El
módulo «Chats» aún no va en el instalador; antes de repartirlo hay que quitar
QtWebEngineCore/Widgets de ``excludes``.
"""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src.lib.credencials import appdata_dir
from vo_tools.ui.components import Button

URL = "https://web.whatsapp.com/"
CARPETA = "whatsapp_web"


def disponible() -> bool:
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
    except ImportError:
        return False
    return True


class WhatsAppWeb(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        if not disponible():
            aviso = QLabel("Esta versión de VOTools no lleva el navegador incrustado. "
                           "Abre WhatsApp Web en Chrome.", objectName="TextoSuave")
            aviso.setWordWrap(True)
            lay.addWidget(aviso)
            lay.addStretch(1)
            return

        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView

        ruta = appdata_dir() / CARPETA
        ruta.mkdir(parents=True, exist_ok=True)
        # Perfil con nombre = cookies y almacenamiento en disco (sesión persistente).
        self.perfil = QWebEngineProfile(CARPETA, self)
        self.perfil.setPersistentStoragePath(str(ruta / "datos"))
        self.perfil.setCachePath(str(ruta / "cache"))
        self.perfil.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        # WhatsApp Web solo admite navegadores conocidos: se presenta como Chrome
        # (es Chromium de verdad, la versión que trae Qt).
        agente = self.perfil.httpUserAgent()
        if "QtWebEngine" in agente:
            self.perfil.setHttpUserAgent(" ".join(p for p in agente.split()
                                                  if not p.startswith("QtWebEngine")))

        barra = QHBoxLayout()
        barra.addWidget(QLabel("La primera vez, vincula el dispositivo con el QR desde el "
                               "móvil de la empresa.", objectName="TextoSuave"), 1)
        barra.addWidget(Button("Recargar", "secundario", lambda: self.vista.reload()))
        lay.addLayout(barra)

        self.vista = QWebEngineView(self)
        self.vista.setPage(QWebEnginePage(self.perfil, self.vista))
        self.vista.setUrl(QUrl(URL))
        lay.addWidget(self.vista, 1)
