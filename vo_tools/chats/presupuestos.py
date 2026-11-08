"""Pestaña «Presupuestos» de la pantalla Chats (pedido por el usuario 07/11/2026, en
lugar de VO dentro de un navegador): al pulsar el nombre de un cliente de WhatsApp
se listan sus presupuestos de VO (por teléfono) con las acciones de la web:
abrir en el navegador, copiar el enlace del checkout, reactivar y copiar el
mensaje predefinido (idéntico al que copia VO). Al cliente se le envía el
presupuesto seleccionado (texto + fotos + mensaje) y los PDF del presupuesto y de
su factura (cambio pedido el 07/11/2026). eBay (08/11/2026): la venta se busca por
el pedido del comprador en el anuncio y la factura se manda por correo a la
dirección que dio en el chat.
"""

from __future__ import annotations

import webbrowser

import httpx
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QInputDialog,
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


def buscar(texto: str) -> list[dict]:
    """Teléfono (WhatsApp), pedido «EP…» (Ecooparts) o la conversación de eBay
    (``PREFIJO_PEDIDO_EBAY`` + clave: su pedido se pide a eBay)."""
    from vo_tools.chats import service
    if texto.startswith(service.PREFIJO_PEDIDO_EBAY):
        pedido = service.pedido_ebay(texto.removeprefix(service.PREFIJO_PEDIDO_EBAY))
        return _con_vo(vp.buscar_por_pedido, pedido)
    return _con_vo(vp.buscar, texto)


def texto_correo_factura(codigo: str, pedido: str) -> tuple[str, str]:
    """(asunto, texto). En castellano e inglés: los compradores de eBay son de toda Europa."""
    de_pedido = f" de su pedido de eBay {pedido}" if pedido else ""
    for_order = f" for your eBay order {pedido}" if pedido else ""
    return (f"Factura {codigo}" + (f" - pedido eBay {pedido}" if pedido else ""),
            f"Buenos días,\n\nLe adjuntamos la factura {codigo}{de_pedido}.\n\n"
            f"Please find attached invoice {codigo}{for_order}.\n\n"
            f"Un saludo / Kind regards")


def enviar_factura_correo(p: dict, correo: str) -> str:
    """La factura de VO en PDF, desde ventaonline@recomotor.com (Gmail de VOTools)."""
    from src.correo import cancelaciones as cx
    from src.correo import gmail
    from vo_tools.chats import service
    correo = (correo or "").strip()
    if not service.RE_CORREO_VALIDO.match(correo):
        raise ValueError(f"«{correo}» no parece un correo válido.")
    nombre, contenido = _con_vo(vp.pdf_factura, p)
    codigo = nombre.removesuffix(".pdf")
    pedido = str((p.get("_venta") or {}).get("codigo_pedido") or "")
    asunto, texto = texto_correo_factura(codigo, pedido)
    sg = gmail.SesionGmail()
    with httpx.Client(timeout=60) as cli:
        msg = cx.mensaje_nuevo(correo, asunto, texto, sg.firma(cli))
        msg.add_attachment(contenido, maintype="application", subtype="pdf", filename=nombre)
        sg.enviar(cli, msg)
    return f"Factura {codigo} enviada a {correo}."


def enviar_pdf_presupuesto(clave_conv: str, p: dict) -> str:
    from vo_tools.chats import service
    return service.enviar_pdf(clave_conv, f"Presupuesto {p.get('numero')}.pdf",
                              _con_vo(vp.pdf, p.get("id")), vp.texto_pdf_presupuesto(p))


def enviar_pdf_factura(clave_conv: str, p: dict) -> str:
    """WhatsApp: la URL de VO tal cual (así llega como «VO-….pdf»). Ecooparts:
    se baja y se sube como un adjunto más."""
    from vo_tools.chats import service
    if es_whatsapp(clave_conv):
        codigo, url = _con_vo(vp.url_factura, p)
        return service.enviar_archivo_url(clave_conv, url, f"{codigo}.pdf")
    nombre, contenido = _con_vo(vp.pdf_factura, p)
    return service.enviar_pdf(clave_conv, nombre, contenido)


def es_whatsapp(clave_conv: str) -> bool:
    return clave_conv.startswith("respondio:")


def es_ebay(clave_conv: str) -> bool:
    return clave_conv.startswith("ebay:")


def es_rf(clave_conv: str) -> bool:
    return clave_conv.startswith("recambiofacil:")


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
        self.correo = ""          # eBay: el correo que dio el cliente en el chat
        self.cliente = ""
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
        self.btn_checkout = Button("Copiar enlace del checkout", "secundario",
                                   lambda: self.copiar_checkout())
        self.btn_reactivar = Button("Reactivar", "secundario", lambda: self.reactivar())
        self.btn_mensaje = Button("Copiar mensaje", "secundario", lambda: self.copiar_mensaje())
        # Al cliente (07/11/2026): el presupuesto seleccionado = 1) disponible + km +
        # garantía, 2) fotos del ERP, 3) mensaje; y los PDF del presupuesto / factura.
        self._enviando = False
        self.btn_pdf = Button("PDF Presupuesto", "secundario",
                              lambda: self._enviar_pdf(enviar_pdf_presupuesto))
        self.btn_factura = Button("PDF Factura", "secundario",
                                  lambda: self._enviar_pdf(enviar_pdf_factura))
        self.btn_enviar = Button("Enviar presupuesto", "primario", lambda: self.enviar())
        self.btn_correo = Button("Factura por correo", "primario", lambda: self.factura_correo())
        for b in (self.btn_abrir, self.btn_checkout, self.btn_reactivar, self.btn_mensaje):
            acciones.addWidget(b)
        acciones.addStretch(1)
        for b in (self.btn_pdf, self.btn_factura, self.btn_enviar, self.btn_correo):
            acciones.addWidget(b)
        lay.addLayout(acciones)
        self._botones()

    # --- Buscar -------------------------------------------------------------------
    def buscar(self, telefono: str, cliente: str = "", clave_conv: str = "",
               correo: str = "") -> None:
        """``telefono`` = teléfono (WhatsApp), pedido «EP…» (Ecooparts) o la
        conversación de eBay (su pedido)."""
        from vo_tools.chats import service
        if not telefono:
            return
        if clave_conv:
            self.clave_conv = clave_conv
            self.correo = correo
            self.cliente = cliente
        self.telefono = telefono
        donde = ("pedido de eBay" if telefono.startswith(service.PREFIJO_PEDIDO_EBAY)
                 else telefono)
        self.titulo.setText(f"Presupuestos de {cliente or self.cliente or donde} ({donde})")
        self.info.mostrar("Buscando en VO…", "info")
        run_in_thread(buscar, telefono, on_ok=self._pintar, on_error=self._fallo)

    def _pintar(self, presupuestos: list[dict]) -> None:
        self.presupuestos = presupuestos
        filas = [fila(p) for p in presupuestos]
        self.tabla.set_filas([f for f, _ in filas], [t for _, t in filas],
                             [str(p.get("id")) for p in presupuestos])
        pedido = next((str(p["_venta"].get("codigo_pedido")) for p in presupuestos
                       if (p.get("_venta") or {}).get("codigo_pedido")), "")
        if pedido and es_ebay(self.clave_conv):
            self.titulo.setText(f"Presupuestos de {self.cliente or pedido} "
                                f"(pedido de eBay {pedido})")
        if presupuestos:
            self.tabla.selectRow(0)
            self.info.mostrar(f"{len(presupuestos)} presupuesto(s).", "ok")
        elif es_ebay(self.clave_conv):
            self.info.mostrar("No hay ninguna venta en VO con el pedido de eBay.", "aviso")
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
        for b in (self.btn_abrir, self.btn_mensaje):
            b.setEnabled(p is not None)
        self.btn_checkout.setEnabled(bool(p and p.get("checkout_id")))
        self.btn_reactivar.setEnabled(bool(p and not p.get("es_venta")))
        al_cliente = bool(p and self.clave_conv and not self._enviando)
        # Ecooparts: solo la factura. RF: PDF presupuesto y factura. WhatsApp: todo.
        whatsapp = es_whatsapp(self.clave_conv)
        rf = es_rf(self.clave_conv)
        ebay = es_ebay(self.clave_conv)
        self.btn_enviar.setVisible(whatsapp or not self.clave_conv)
        self.btn_pdf.setVisible(whatsapp or rf or not self.clave_conv)
        # eBay: su chat solo admite imágenes → la factura va por correo.
        self.btn_factura.setVisible(not ebay)
        self.btn_correo.setVisible(ebay)
        self.btn_correo.setEnabled(bool(al_cliente and ebay and p.get("es_venta")))
        self.btn_enviar.setEnabled(al_cliente and whatsapp)
        self.btn_pdf.setEnabled(al_cliente and (whatsapp or rf))
        self.btn_factura.setEnabled(bool(al_cliente and (whatsapp or rf) and p.get("es_venta")))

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

    def reactivar(self) -> None:
        p = self.seleccionado()
        if not p or not components.confirmar(
                self, "Reactivar presupuesto",
                f"Se reactivará {p.get('numero')} en VO (vuelve a estar vigente)."):
            return
        run_in_thread(reactivar, p.get("id"),
                      on_ok=lambda _r: self.buscar(self.telefono), on_error=self._fallo)

    # --- Envíos al cliente -------------------------------------------------------------
    def _lanzar(self, texto: str, funcion, *args) -> None:
        self._enviando = True
        self._botones()
        self.info.mostrar(texto, "info")
        run_in_thread(funcion, *args, on_ok=self._enviado, on_error=self._no_enviado)

    def _enviado(self, texto: str) -> None:
        self._enviando = False
        self.info.mostrar(texto, "ok")
        self._botones()

    def _no_enviado(self, exc: BaseException) -> None:
        self._enviando = False
        self._fallo(exc)
        self._botones()

    def enviar(self) -> None:
        from vo_tools.chats import service
        p = self.seleccionado()
        if p and self.clave_conv:
            self._lanzar(f"Enviando {p.get('numero')}…", service.enviar_presupuesto,
                         self.clave_conv, p, usuario_vo())

    def _enviar_pdf(self, funcion) -> None:
        p = self.seleccionado()
        if p and self.clave_conv:
            self._lanzar(f"Enviando el PDF de {p.get('numero')}…", funcion, self.clave_conv, p)

    def factura_correo(self) -> None:
        p = self.seleccionado()
        if not p or not es_ebay(self.clave_conv):
            return
        correo, ok = QInputDialog.getText(
            self, "Factura por correo",
            f"Se enviará la factura de {p.get('numero')} desde ventaonline@recomotor.com a:",
            text=self.correo)
        if ok and correo.strip():
            self.correo = correo.strip()
            self._lanzar(f"Enviando la factura de {p.get('numero')} a {self.correo}…",
                         enviar_factura_correo, p, self.correo)
