"""Pestaña «Pieza» de la pantalla Chats (usuario 08/11/2026): al pulsar el «ID …» de
la pieza en la cabecera (Opisto), su ficha del ERP pintada aquí, como la pestaña
«Presupuestos», en lugar de abrir el ERP en el navegador (sin botones que abran
webs: usuario 08/11/2026). Solo lectura."""

from __future__ import annotations

import html
from pathlib import Path

import httpx
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QTextBrowser, QVBoxLayout, QWidget

import src.crm.vo_client as vc
from recomotor_conectors.chats import medios
from src.crm import vo_presupuestos as vp
from src.marketplaces.erp import client as erp
from vo_tools.errores import describir_error
from vo_tools.ui import theme
from vo_tools.ui.components import Button, InfoBar
from vo_tools.workers import run_in_thread

ANCHO_FOTO = 180
MAX_FOTOS = 12


class PiezaNoEncontradaError(RuntimeError):
    pass


def carpeta_fotos(id_pieza: str) -> Path:
    return medios.appdata_dir() / "chats_erp" / id_pieza   # la misma que «Fotos del ERP»


def cargar(id_pieza: str) -> dict:
    """{pieza: ficha del ERP, fotos: [(url, ruta local o "")]}; las fotos se bajan una
    vez (mismo nombre que «Fotos del ERP», así se reaprovechan)."""
    with httpx.Client(timeout=60) as cli:
        pieza = erp.pieza_completa(vc.SesionVO(), cli, id_pieza)
        if pieza is None:
            raise PiezaNoEncontradaError(f"El ERP no tiene la pieza con ID {id_pieza}.")
        carpeta = carpeta_fotos(id_pieza)
        fotos = []
        for i, url in enumerate(erp.imagenes_de(pieza)[:MAX_FOTOS], 1):
            destino = carpeta / f"{id_pieza}_{i}{Path(url.split('?')[0]).suffix or '.jpg'}"
            if not destino.exists():
                try:
                    r = cli.get(url)
                    if r.status_code == 200 and r.content:
                        carpeta.mkdir(parents=True, exist_ok=True)
                        destino.write_bytes(r.content)
                except httpx.HTTPError:
                    pass
            fotos.append((url, str(destino) if destino.exists() else ""))
    return {"pieza": pieza, "fotos": fotos}


def _euros(valor) -> str:
    try:
        texto = f"{float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return f"{texto} €"
    except (TypeError, ValueError):
        return ""


def filas(pieza: dict) -> list[tuple[str, str]]:
    """(etiqueta, valor) de la ficha; lo vacío no sale."""
    v = pieza.get("vehiculo") or {}
    refs = " · ".join(str(x) for x in (pieza.get("referencia"), pieza.get("referencia2"),
                                         pieza.get("referencia3")) if x)
    vehiculo = " ".join(str(x) for x in (v.get("marca_string"), v.get("modelo_string"),
                                           v.get("version")) if x)
    km = v.get("km")
    estado = pieza.get("estado_id")
    salida = [
        ("ID", str(pieza.get("id_referencia_plataforma") or "")),
        ("Estado", erp.NOMBRES_ESTADO.get(estado, f"estado {estado}") if estado else ""),
        ("Referencia", refs),
        ("Ubicación", str(pieza.get("ubicacion_string") or pieza.get("ubicacion") or "").strip()),
        ("Precio (sin IVA)", _euros(pieza.get("precio_venta"))),
        ("PVP (con IVA)", _euros(pieza.get("pvp"))),
        ("Garantía", vp.garantia_pieza({}, {"tipo_pieza_id": pieza.get("tipo_pieza_id")})),
        ("Vehículo", vehiculo),
        ("Matrícula", str(v.get("matricula") or "")),
        ("Bastidor", str(v.get("bastidor") or "")),
        ("Kilómetros", f"{int(km):,} km".replace(",", ".") if isinstance(km, (int, float))
         and km else ""),
        ("Entrada", str(pieza.get("fecha_entrada") or "")),
        ("Observaciones", str(pieza.get("observaciones") or "")),
    ]
    return [(k, x) for k, x in salida if x]


def html_pieza(datos: dict) -> str:
    pieza = datos.get("pieza") or {}
    suave = theme.color("texto_suave").name()
    tabla = "".join(
        f"<tr><td style='color:{suave}; padding:3px 14px 3px 0'>{html.escape(k)}</td>"
        f"<td style='padding:3px 0'>{html.escape(x).replace(chr(10), '<br>')}</td></tr>"
        for k, x in filas(pieza))
    fotos = "".join(
        f"<a href='{html.escape(url, quote=True)}'>"
        f"<img src='{QUrl.fromLocalFile(ruta).toString()}' width='{ANCHO_FOTO}'></a>&nbsp;"
        if ruta else f"<a href='{html.escape(url, quote=True)}'>🖼 Foto {i}</a>&nbsp; "
        for i, (url, ruta) in enumerate(datos.get("fotos") or [], 1))
    sin_fotos = f"<p style='color:{suave}'>Sin fotos en el ERP.</p>"
    return (f"<h3>{html.escape(str(pieza.get('nombre') or 'Pieza'))}</h3>"
            f"<table cellspacing='0'>{tabla}</table><p>{fotos or sin_fotos}</p>")


class PiezaWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.id_pieza = ""
        self.datos: dict | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        cab = QHBoxLayout()
        self.titulo = QLabel("Pulsa el «ID …» de una pieza en la cabecera del chat.",
                             objectName="CardTitulo")
        cab.addWidget(self.titulo, 1)
        self.btn_actualizar = Button("Actualizar", "secundario", lambda: self.mostrar(self.id_pieza))
        cab.addWidget(self.btn_actualizar)
        lay.addLayout(cab)
        self.info = InfoBar()
        lay.addWidget(self.info)
        self.ficha = QTextBrowser()
        self.ficha.setOpenLinks(False)          # las fotos se amplían en el visor de VOTools
        self.ficha.anchorClicked.connect(self._clic_foto)
        lay.addWidget(self.ficha, 1)
        self._botones()

    def _botones(self) -> None:
        self.btn_actualizar.setEnabled(bool(self.id_pieza))

    def mostrar(self, id_pieza: str, contexto: str = "") -> None:
        if not id_pieza:
            return
        self.id_pieza = id_pieza
        self.titulo.setText(f"Pieza {id_pieza}" + (f" · {contexto}" if contexto else ""))
        self.info.mostrar("Buscando en el ERP…", "info")
        self._botones()
        run_in_thread(cargar, id_pieza, on_ok=lambda d, i=id_pieza: self._pintar(i, d),
                      on_error=self._fallo)

    def _pintar(self, id_pieza: str, datos: dict) -> None:
        if id_pieza != self.id_pieza:
            return                                  # llegó tarde: ya se pidió otra
        self.datos = datos
        self.ficha.setHtml(html_pieza(datos))
        nombre = (datos.get("pieza") or {}).get("nombre") or ""
        self.titulo.setText(f"Pieza {id_pieza}" + (f" · {nombre}" if nombre else ""))
        self.info.mostrar(f"{len(datos.get('fotos') or [])} foto(s).", "ok")

    def _fallo(self, exc: BaseException) -> None:
        self.info.mostrar(describir_error(exc), "error")

    def _clic_foto(self, url: QUrl) -> None:
        fotos = [(u, r) for u, r in (self.datos or {}).get("fotos") or [] if r and Path(r).is_file()]
        for i, (u, _r) in enumerate(fotos):
            if QUrl(u) == url:
                from vo_tools.ui.visor import mostrar_imagenes
                mostrar_imagenes(self, [r for _u, r in fotos], i, f"Pieza {self.id_pieza}")
                return
        QDesktopServices.openUrl(url)          # foto que no se pudo bajar

    def al_cambiar_tema(self) -> None:
        if self.datos:
            self.ficha.setHtml(html_pieza(self.datos))
