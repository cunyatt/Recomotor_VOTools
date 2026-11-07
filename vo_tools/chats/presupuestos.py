"""Pestaña «Presupuestos» de la pantalla Chats (pedido por el usuario 07/11/2026, en
lugar de VO dentro de un navegador): al pulsar el nombre de un cliente de WhatsApp
se listan sus presupuestos de VO (por teléfono) con las acciones de la web:
abrir en el navegador, descargar el PDF, copiar el enlace del checkout,
reactivar y copiar el mensaje predefinido (idéntico al que copia VO).
"""

from __future__ import annotations

import webbrowser
from pathlib import Path

import httpx
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

import src.crm.vo_client as vc
from src.crm import vo_presupuestos as vp
from vo_tools.errores import describir_error
from vo_tools.ui import components
from vo_tools.ui.components import Button, DataTable, InfoBar
from vo_tools.workers import run_in_thread

COLUMNAS = ("Nº", "Fecha", "Pieza(s)", "Total IVA", "Estado")
_TONO = {"Activo": "ok", "Caducado": "aviso", "Venta": "neutro"}


def _con_vo(funcion, *args):
    with httpx.Client(timeout=60) as cli:
        return funcion(vc.SesionVO(), cli, *args)


def buscar(telefono: str) -> list[dict]:
    return _con_vo(vp.buscar_por_telefono, telefono)


def descargar(presupuesto_id, destino: str) -> str:
    Path(destino).write_bytes(_con_vo(vp.pdf, presupuesto_id))
    return destino


def reactivar(presupuesto_id) -> None:
    _con_vo(vp.reactivar, presupuesto_id)


def usuario_vo() -> str:
    """«Le ha atendido»: el usuario de VO de este PC (como la web: el conectado)."""
    try:
        return vc.cargar_credenciales().username
    except Exception:  # noqa: BLE001
        return ""


def fila(p: dict) -> tuple[list[str], str]:
    piezas = ", ".join(str(x.get("nombre") or "") for x in p.get("piezas") or [])
    estado = vp.estado(p)
    return ([str(p.get("numero") or ""), str(p.get("fecha") or ""), piezas,
             f"{vp.numero_js(p.get('total_iva'))} €", estado], _TONO.get(estado, "neutro"))


class PresupuestosWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.presupuestos: list[dict] = []
        self.telefono = ""
        self.clave_conv = ""      # conversación de WhatsApp a la que se envía
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        cab = QHBoxLayout()
        self.titulo = QLabel("Pulsa el nombre de un cliente de WhatsApp para ver sus "
                             "presupuestos.", objectName="CardTitulo")
        cab.addWidget(self.titulo, 1)
        cab.addWidget(Button("Actualizar", "secundario", lambda: self.buscar(self.telefono)))
        lay.addLayout(cab)
        self.info = InfoBar()
        lay.addWidget(self.info)
        self.tabla = DataTable(COLUMNAS, columna_tono=4, columna_destacada=0)
        self.tabla.itemSelectionChanged.connect(self._botones)
        lay.addWidget(self.tabla, 1)
        acciones = QHBoxLayout()
        self.btn_abrir = Button("Abrir en el navegador", "secundario", lambda: self.abrir())
        self.btn_pdf = Button("Descargar PDF", "secundario", lambda: self.descargar_pdf())
        self.btn_checkout = Button("Copiar enlace del checkout", "secundario",
                                   lambda: self.copiar_checkout())
        self.btn_reactivar = Button("Reactivar", "secundario", lambda: self.reactivar())
        self.btn_mensaje = Button("Copiar mensaje", "secundario", lambda: self.copiar_mensaje())
        # 1) disponible + km + garantía, 2) fotos del ERP, 3) mensaje (07/11/2026).
        self.btn_enviar = Button("Enviar último presupuesto", "primario",
                                 lambda: self.enviar_ultimo())
        for b in (self.btn_abrir, self.btn_pdf, self.btn_checkout, self.btn_reactivar):
            acciones.addWidget(b)
        acciones.addStretch(1)
        acciones.addWidget(self.btn_mensaje)
        acciones.addWidget(self.btn_enviar)
        lay.addLayout(acciones)
        self._botones()

    # --- Buscar -------------------------------------------------------------------
    def buscar(self, telefono: str, cliente: str = "", clave_conv: str = "") -> None:
        if not telefono:
            return
        if clave_conv:
            self.clave_conv = clave_conv
        self.telefono = telefono
        self.titulo.setText(f"Presupuestos de {cliente or telefono} ({telefono})")
        self.info.mostrar("Buscando en VO…", "info")
        run_in_thread(buscar, telefono, on_ok=self._pintar, on_error=self._fallo)

    def _pintar(self, presupuestos: list[dict]) -> None:
        self.presupuestos = presupuestos
        filas = [fila(p) for p in presupuestos]
        self.tabla.set_filas([f for f, _ in filas], [t for _, t in filas],
                             [str(p.get("id")) for p in presupuestos])
        if presupuestos:
            self.tabla.selectRow(0)
            self.info.mostrar(f"{len(presupuestos)} presupuesto(s).", "ok")
        else:
            self.info.mostrar("Este teléfono no tiene presupuestos en VO.", "aviso")
        self._botones()

    def _fallo(self, exc: BaseException) -> None:
        self.info.mostrar(describir_error(exc), "error")

    # --- Selección y acciones -------------------------------------------------------
    def seleccionado(self) -> dict | None:
        filas = self.tabla.selectionModel().selectedRows()
        if not filas:
            return None
        clave = self.tabla.clave_de_fila(filas[0].row())
        return next((p for p in self.presupuestos if str(p.get("id")) == clave), None)

    def _botones(self) -> None:
        p = self.seleccionado()
        for b in (self.btn_abrir, self.btn_pdf, self.btn_mensaje):
            b.setEnabled(p is not None)
        self.btn_checkout.setEnabled(bool(p and p.get("checkout_id")))
        self.btn_reactivar.setEnabled(bool(p and not p.get("es_venta")))
        self.btn_enviar.setEnabled(bool(self.presupuestos and self.clave_conv))

    def abrir(self) -> None:
        p = self.seleccionado()
        if p:
            webbrowser.open(vp.url_presupuesto(p))

    def copiar_checkout(self) -> None:
        p = self.seleccionado()
        if p and vp.url_checkout(p):
            QApplication.clipboard().setText(vp.url_checkout(p))
            self.info.mostrar("Enlace del checkout copiado.", "ok")

    def copiar_mensaje(self) -> None:
        p = self.seleccionado()
        if p:
            QApplication.clipboard().setText(vp.mensaje_predefinido(p, usuario_vo()))
            self.info.mostrar(f"Mensaje de {p.get('numero')} copiado.", "ok")

    def descargar_pdf(self) -> None:
        p = self.seleccionado()
        if not p:
            return
        destino, _ = QFileDialog.getSaveFileName(self, "Guardar presupuesto",
                                                 f"{p.get('numero')}.pdf", "PDF (*.pdf)")
        if destino:
            run_in_thread(descargar, p.get("id"), destino,
                          on_ok=lambda d: self.info.mostrar(f"Guardado en {d}", "ok"),
                          on_error=self._fallo)

    def reactivar(self) -> None:
        p = self.seleccionado()
        if not p or not components.confirmar(
                self, "Reactivar presupuesto",
                f"Se reactivará {p.get('numero')} en VO (vuelve a estar vigente)."):
            return
        run_in_thread(reactivar, p.get("id"),
                      on_ok=lambda _r: self.buscar(self.telefono), on_error=self._fallo)

    def enviar_ultimo(self) -> None:
        from vo_tools.chats import service
        p = vp.ultimo(self.presupuestos)
        if not p or not self.clave_conv:
            return
        self.btn_enviar.setEnabled(False)
        self.info.mostrar(f"Enviando {p.get('numero')}…", "info")
        run_in_thread(service.enviar_presupuesto, self.clave_conv, p, usuario_vo(),
                      on_ok=lambda texto: (self.info.mostrar(texto, "ok"), self._botones()),
                      on_error=lambda e: (self._fallo(e), self._botones()))
