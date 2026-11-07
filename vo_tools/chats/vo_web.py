"""VentaOnline dentro de la pantalla «Chats» (pedido por el usuario 07/11/2026):
al pulsar el nombre de un cliente de WhatsApp se abre Presupuestos y se busca su
teléfono.

Visto de verdad 07/11/2026 en VO: la lista es ``/presupuestos/1``; su buscador es
``input[name="searcher"]`` y NO lee la dirección (``?search=`` no hace nada).
Rellenarlo con el «setter» nativo + evento ``input`` + Intro hace la búsqueda.

Navegador incrustado (Qt WebEngine) con sesión guardada en
``%APPDATA%\\RecomotorAHK\\vo_web\\``: la primera vez hay que entrar en VO; la
búsqueda pendiente se hace sola al volver de la pantalla de entrada.
"""

from __future__ import annotations

import json

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src.lib.credencials import appdata_dir
from vo_tools.chats.whatsapp_web import disponible
from vo_tools.ui.components import Button

BASE = "https://ventaonline.recomotor.com"
URL_PRESUPUESTOS = f"{BASE}/presupuestos/1"
CARPETA = "vo_web"


def script_busqueda(texto: str) -> str:
    """JS que espera al buscador de VO (la página se monta después de cargar) y
    busca ``texto``. Prueba durante ~20 s."""
    valor = json.dumps(texto)
    return f"""
(function () {{
  var intentos = 0;
  var t = setInterval(function () {{
    var i = document.querySelector('input[name="searcher"]');
    if (!i) {{ if (++intentos > 80) clearInterval(t); return; }}
    clearInterval(t);
    var set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    set.call(i, {valor});
    i.dispatchEvent(new Event('input', {{bubbles: true}}));
    ['keydown', 'keypress', 'keyup'].forEach(function (tipo) {{
      i.dispatchEvent(new KeyboardEvent(tipo, {{key: 'Enter', code: 'Enter', keyCode: 13,
                                                which: 13, bubbles: true}}));
    }});
  }}, 250);
}})();
"""


class VOWeb(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.pendiente = ""          # teléfono a buscar en cuanto cargue Presupuestos
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        if not disponible():
            aviso = QLabel("Esta versión de VOTools no lleva el navegador incrustado.",
                           objectName="TextoSuave")
            lay.addWidget(aviso)
            lay.addStretch(1)
            self.vista = None
            return

        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView

        ruta = appdata_dir() / CARPETA
        ruta.mkdir(parents=True, exist_ok=True)
        self.perfil = QWebEngineProfile(CARPETA, self)
        self.perfil.setPersistentStoragePath(str(ruta / "datos"))
        self.perfil.setCachePath(str(ruta / "cache"))
        self.perfil.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)

        barra = QHBoxLayout()
        barra.addWidget(QLabel("La primera vez, entra con tu usuario de VO.",
                               objectName="TextoSuave"), 1)
        barra.addWidget(Button("Presupuestos", "secundario",
                               lambda: self.vista.setUrl(QUrl(URL_PRESUPUESTOS))))
        lay.addLayout(barra)
        self.vista = QWebEngineView(self)
        self.vista.setPage(QWebEnginePage(self.perfil, self.vista))
        self.vista.loadFinished.connect(self._cargada)
        lay.addWidget(self.vista, 1)

    def buscar_presupuestos(self, texto: str) -> None:
        self.pendiente = texto
        if self.vista is not None:
            self.vista.setUrl(QUrl(URL_PRESUPUESTOS))

    def _cargada(self, ok: bool) -> None:
        if not ok or not self.pendiente or self.vista is None:
            return
        url = self.vista.url().toString()
        if not url.startswith(BASE):          # pantalla de entrada de VO: esperar
            return
        if "/presupuestos" not in url:        # tras entrar, VO vuelve a otra página
            self.vista.setUrl(QUrl(URL_PRESUPUESTOS))
            return
        self.vista.page().runJavaScript(script_busqueda(self.pendiente))
        self.pendiente = ""
