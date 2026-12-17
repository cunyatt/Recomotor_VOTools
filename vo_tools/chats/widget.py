"""Pantalla «Chats»: todas las conversaciones con clientes en una bandeja.

Izquierda, la lista (pendientes primero) con filtros por plataforma y estado;
derecha, el hilo y la respuesta. Se actualiza sola cada
``service.INTERVALO_MINUTOS`` (5, decisión del usuario 07/11/2026) mientras la
app está abierta.

Nunca se envía nada sin pulsar «Enviar» y confirmar. Lo escrito se guarda como
borrador por conversación mientras se cambia de una a otra.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QRect, QSettings, QSize, QStringListModel, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QCompleter,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from recomotor_conectors.chats.cache import CacheChats
from src.ia import agente_config, sugerir as ia_sugerir
from recomotor_conectors.chats import traduccion
from recomotor_conectors.chats.modelo import (
    ARCHIVO,
    AUDIO,
    COMENTARIO,
    ENTRANTE,
    IMAGEN,
    VIDEO,
    Adjunto,
    Conversacion,
    Mensaje,
    ordenar,
)
from vo_tools import APP_NOMBRE
from vo_tools.chats import asignar, service
from vo_tools.errores import describir_error
from vo_tools.ui import components, theme
from vo_tools.ui.components import Button, DataTable, InfoBar, cabecera_modulo
from vo_tools.workers import run_in_thread

TODAS = "Todas"
PENDIENTES = "Pendientes de responder"
RESPONDIDAS = "Respondidas"
# Equipo de respond.io (el del agente asignado). eBay no tiene equipos: siempre se ve.
EQUIPO_TODOS = "Todos los equipos"
SIN_ASIGNAR = "Sin asignar"
EQUIPO_POR_DEFECTO = "Recambios"   # decisión del usuario 07/11/2026
# Equipos de respond.io que salen en el filtro aunque no tengan conversaciones
# asignadas todavía («Comercial», creado el 08/11/2026).
EQUIPOS_RESPONDIO = ("Comercial", "Recambios")
# Orden (pedido por el usuario 07/11/2026): por el último mensaje, recibido o enviado.
ORDEN_PENDIENTES = "Pendientes primero"
ORDEN_RECIENTES = "Más recientes primero"
ORDEN_ANTIGUOS = "Más antiguos primero"
ORDENES = (ORDEN_ANTIGUOS, ORDEN_RECIENTES, ORDEN_PENDIENTES)
ORDEN_POR_DEFECTO = ORDEN_ANTIGUOS   # usuario 08/11/2026: lo contestado baja al final
_CLAVE_EQUIPO = "chats/equipo"
# Clave nueva: la anterior ya guardaba «Más recientes primero» en todos los PC al
# tocar cualquier filtro, y así el nuevo orden por defecto llega a todos una vez.
_CLAVE_ORDEN = "chats/orden_v2"
_NOMBRE_PLATAFORMA = {"respondio": "WhatsApp", "ebay": "eBay", "ecooparts": "Ecooparts",
                      "ovoko": "Ovoko", "recambiofacil": "Recambiofacil",
                      "opisto": "Opisto", "francecasse": "FranceCasse"}
COLUMNAS = ("Plataforma", "Cliente", "Último mensaje", "Fecha", "Estado", "Asignado")


def nombre_plataforma(clave: str) -> str:
    return _NOMBRE_PLATAFORMA.get(clave, clave)


def _hora(fecha: datetime | None) -> str:
    if fecha is None:
        return ""
    local = fecha.astimezone()
    hoy = datetime.now().astimezone().date()
    return local.strftime("%H:%M") if local.date() == hoy else local.strftime("%d/%m %H:%M")


def _del_equipo(c: Conversacion, equipo: str) -> bool:
    if equipo == EQUIPO_TODOS or c.plataforma != "respondio":
        return True
    if equipo == SIN_ASIGNAR:
        return not c.extra.get("asignado")
    return c.extra.get("equipo") == equipo


def equipos(convs: list[Conversacion]) -> list[str]:
    return sorted({str(c.extra["equipo"]) for c in convs if c.extra.get("equipo")})


def ordenar_por(convs: list[Conversacion], orden: str) -> list[Conversacion]:
    if orden == ORDEN_PENDIENTES:
        return ordenar(convs)
    minimo = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(convs, key=lambda c: c.fecha_ultimo or minimo,
                  reverse=orden != ORDEN_ANTIGUOS)


SOLO_PENDIENTES = ("ebay", "ecooparts", "ovoko", "recambiofacil", "opisto", "francecasse",
                   "respondio")


def oculta(c: Conversacion, mantener: str | None = None) -> bool:
    """Las ya respondidas desaparecen (decisión del usuario 07/11/2026; todas las
    plataformas desde el 08/11/2026); si el cliente vuelve a escribir, vuelve a salir
    como pendiente. La que está abierta (``mantener``) se queda hasta cambiar de
    conversación. Un comentario interno no cuenta como respuesta.

    WhatsApp, como la bandeja de respond.io (usuario 09/11/2026): las abiertas que
    tienen a alguien asignado se ven siempre, aunque ya estén respondidas; solo se
    esconden las respondidas sin asignar."""
    if c.plataforma not in SOLO_PENDIENTES or c.pendiente or c.clave == mantener:
        return False
    return not (c.plataforma == "respondio" and c.extra.get("asignado"))


def filtrar(convs: list[Conversacion], plataforma: str, estado: str, texto: str = "",
            equipo: str = EQUIPO_TODOS, orden: str = ORDEN_PENDIENTES,
            mantener: str | None = None) -> list[Conversacion]:
    texto = texto.strip().lower()
    salida = []
    for c in convs:
        if oculta(c, mantener):
            continue
        if plataforma != TODAS and nombre_plataforma(c.plataforma) != plataforma:
            continue
        if estado == PENDIENTES and not c.pendiente:
            continue
        if estado == RESPONDIDAS and c.pendiente:
            continue
        if not _del_equipo(c, equipo):
            continue
        if texto and texto not in " ".join((c.cliente, c.referencia, c.ultimo_texto)).lower():
            continue
        salida.append(c)
    return ordenar_por(salida, orden)


def fila(c: Conversacion) -> tuple[list[str], str]:
    estado, tono = ("Pendiente", "aviso") if c.pendiente else ("Respondida", "ok")
    if not c.ultima_direccion:
        estado, tono = "—", "neutro"
    resumen = " ".join((c.ultimo_texto or "").split())
    if c.plataforma == "respondio" and c.ultima_direccion:
        # Como respond.io: flecha de quién habló el último (↙ cliente, ↗ nosotros).
        resumen = ("↙ " if c.pendiente else "↗ ") + resumen
    if len(resumen) > 70:
        resumen = resumen[:69] + "…"
    cliente = c.cliente if len(c.cliente) <= 28 else c.cliente[:27] + "…"
    asignado = str(c.extra.get("asignado") or "") if c.plataforma == "respondio" else ""
    return [nombre_plataforma(c.plataforma), cliente, resumen, _hora(c.fecha_ultimo), estado,
            asignado], tono


# Columnas de la tabla; en la lista estrecha solo se ve «Cliente» y el delegado
# pinta las demás dentro de ella.
(_COL_PLATAFORMA, _COL_CLIENTE, _COL_TEXTO, _COL_FECHA, _COL_ESTADO,
 _COL_ASIGNADO) = range(len(COLUMNAS))


def nombre_corto(nombre: str) -> str:
    """«Marc Cuñat Llanes» → «Marc C.» (la etiqueta del asignado en la lista)."""
    partes = nombre.split()
    if len(partes) < 2:
        return nombre
    return f"{partes[0]} {partes[1][0]}."


class _DelegadoConversacion(QStyledItemDelegate):
    """Fila de la lista en dos líneas (diseño de tres columnas, usuario 08/11/2026):
    punto si está pendiente + cliente + hora arriba; «Plataforma · último mensaje»
    abajo. Las demás columnas siguen en la tabla (ocultas): de ahí lee los datos."""

    ALTO = 60

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 — nombre de Qt
        return QSize(option.rect.width(), self.ALTO)

    def paint(self, painter: QPainter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        estilo = opt.widget.style() if opt.widget else QApplication.style()
        estilo.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        def dato(col: int) -> str:
            return str(index.siblingAtColumn(col).data(Qt.ItemDataRole.UserRole) or "")

        r = option.rect.adjusted(14, 9, -12, -9)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fuerte = QFont(option.font)
        fuerte.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(fuerte)
        suave = QFont(option.font)
        suave.setPointSizeF(max(theme.pt(8), option.font.pointSizeF() - 1))
        fms = QFontMetrics(suave)
        arriba = QRect(r.left(), r.top(), r.width(), fm.height())
        if dato(_COL_ESTADO) == "Pendiente":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color("aviso"))
            painter.drawEllipse(arriba.left(), arriba.center().y() - 3, 7, 7)
            arriba.setLeft(arriba.left() + 14)
        hora = dato(_COL_FECHA)
        ancho_hora = fms.horizontalAdvance(hora) + 8
        painter.setFont(fuerte)
        painter.setPen(theme.color("texto"))
        painter.drawText(arriba.adjusted(0, 0, -ancho_hora, 0),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         fm.elidedText(dato(_COL_CLIENTE), Qt.TextElideMode.ElideRight,
                                       max(0, arriba.width() - ancho_hora)))
        painter.setFont(suave)
        painter.setPen(theme.color("texto_suave"))
        painter.drawText(arriba, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         hora)
        abajo = QRect(r.left(), r.bottom() - fms.height() + 1, r.width(), fms.height())
        asignado = nombre_corto(dato(_COL_ASIGNADO))
        if asignado:
            # A quién está asignada (WhatsApp), a la derecha como el avatar de respond.io.
            ancho = fms.horizontalAdvance(asignado) + 12
            chip = QRect(abajo.right() - ancho + 1, abajo.top() - 1, ancho, abajo.height() + 2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color("seleccion"))
            painter.drawRoundedRect(chip, 6, 6)
            painter.setPen(theme.color("destacado"))
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, asignado)
            painter.setPen(theme.color("texto_suave"))
            abajo.setRight(chip.left() - 6)
        segunda = " · ".join(x for x in (dato(_COL_PLATAFORMA), dato(_COL_TEXTO)) if x)
        painter.drawText(abajo, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         fms.elidedText(segunda, Qt.TextElideMode.ElideRight, abajo.width()))
        painter.restore()


_ETIQUETA = {VIDEO: "▶ Reproducir vídeo", AUDIO: "🔊 Escuchar audio",
             IMAGEN: "🖼 Ver imagen", ARCHIVO: "📎 Abrir archivo"}
ANCHO_MINIATURA = 220


# Presupuestos de VO (pedido 07/11/2026). Visto de verdad: la lista es
# /presupuestos/1 y su buscador NO lee la dirección (``?search=`` no hace nada), así
# que se abre la lista y el teléfono va al portapapeles para pegarlo en el buscador.
URL_VO_PRESUPUESTOS = "https://ventaonline.recomotor.com/presupuestos/1"


def id_pieza_de(conv: Conversacion | None) -> str:
    """ID de la pieza en el ERP: Opisto lo da como ``GalaxyId``; FranceCasse, en las
    consultas, como «N.º de referencia interno de la pieza» (los dos comprobados con
    el ERP)."""
    if conv and conv.plataforma == "opisto":
        return str(conv.extra.get("galaxy_id") or "")
    if conv and conv.plataforma == "francecasse":
        return str(conv.extra.get("id_pieza") or "")
    return ""


def telefono_de(conv: Conversacion | None) -> str:
    """Teléfono del cliente (WhatsApp guarda el teléfono en ``referencia``)."""
    if not conv or conv.plataforma != "respondio":
        return ""
    ref = (conv.referencia or "").strip()
    return ref if ref.lstrip("+").replace(" ", "").isdigit() else ""


def _cif_cache_path() -> Path:
    from src.lib.credencials import appdata_dir
    return appdata_dir() / "rf_cif_cache.json"


def cif_de(conv: Conversacion | None) -> str:
    """CIF guardado para esta conversación de Recambiofacil."""
    if not conv or conv.plataforma != "recambiofacil":
        return ""
    import json
    try:
        datos = json.loads(_cif_cache_path().read_text(encoding="utf-8"))
        return str(datos.get(conv.id_externo) or "")
    except (OSError, ValueError):
        return ""


def guardar_cif_rf(conv_id: str, cif: str) -> None:
    import json
    path = _cif_cache_path()
    try:
        datos = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        datos = {}
    datos[conv_id] = cif
    path.write_text(json.dumps(datos), encoding="utf-8")


def busqueda_vo(conv: Conversacion | None) -> str:
    """Con qué se buscan sus presupuestos en VO: teléfono (WhatsApp), pedido
    «EP…» (Ecooparts) o CIF (Recambiofacil)."""
    telefono = telefono_de(conv)
    if telefono:
        return telefono_vo(telefono)
    if conv and conv.plataforma == "ecooparts":
        from src.crm.vo_presupuestos import RE_PEDIDO_ECOOPARTS
        ref = (conv.referencia or "").strip()
        return ref if RE_PEDIDO_ECOOPARTS.match(ref) else ""
    if conv and conv.plataforma == "recambiofacil":
        return cif_de(conv)
    if conv and conv.plataforma == "ebay" and conv.extra.get("anuncio"):
        return service.PREFIJO_PEDIDO_EBAY + conv.clave   # su pedido → venta de VO
    return ""


def telefono_vo(telefono: str) -> str:
    """Como los guarda VO (visto en su lista): los españoles sin prefijo
    («648584135»), los demás con él («+351913329932»)."""
    numero = telefono.replace(" ", "")
    sin_mas = numero.lstrip("+")
    if sin_mas.startswith("34") and len(sin_mas) == 11:
        return sin_mas[2:]
    return numero if numero.startswith("+") else f"+{sin_mas}"


def html_adjunto(a: Adjunto) -> str:
    """Imagen descargada = miniatura (clic: tamaño completo); vídeo, audio y el resto =
    enlace que abre el navegador / reproductor del PC."""
    url = html.escape(a.url, quote=True)
    if a.tipo == IMAGEN and a.local and Path(a.local).exists():
        src = html.escape(QUrl.fromLocalFile(a.local).toString(), quote=True)
        return f"<a href='{url}'><img src='{src}' width='{ANCHO_MINIATURA}'></a>"
    nombre = f" ({html.escape(a.nombre)})" if a.nombre and a.tipo == ARCHIVO else ""
    return f"<a href='{url}'>{_ETIQUETA.get(a.tipo, _ETIQUETA[ARCHIVO])}{nombre}</a>"


_MENCION = re.compile(r"\{\{@user\.(\d+)\}\}")


def con_nombres(texto: str, nombres: dict[str, str] | None) -> str:
    """``{{@user.ID}}`` (menciones de respond.io) → ``@Nombre``."""
    return _MENCION.sub(lambda m: "@" + ((nombres or {}).get(m.group(1)) or "usuario"), texto)


def html_hilo(mensajes: list[Mensaje], nombres: dict[str, str] | None = None) -> str:
    """Burbujas sencillas: cliente a la izquierda, nosotros a la derecha y los
    comentarios internos en el centro (en otro color)."""
    suave = theme.color("texto_suave").name()
    if not mensajes:
        return f"<p style='color:{suave}'>Sin mensajes.</p>"
    partes = []
    for m in mensajes:
        if m.direccion == COMENTARIO:
            fondo = theme.color("aviso_fondo").name()
            texto = html.escape(con_nombres(m.texto, nombres)).replace(chr(10), "<br>")
            partes.append(
                f"<table width='100%' cellspacing='0' cellpadding='0'><tr><td align='right'>"
                f"<table cellpadding='8' style='background:{fondo}; margin:4px 0'><tr><td>"
                f"<span style='color:{suave}; font-size:11px'>📝 Comentario interno · "
                f"{html.escape(m.autor or 'Equipo')} · {_hora(m.fecha)}</span><br>{texto}"
                f"</td></tr></table></td></tr></table>")
            continue
        nuestro = m.direccion != ENTRANTE
        fondo = theme.color("ok_fondo" if nuestro else "superficie_alt").name()
        alinear = "right" if nuestro else "left"
        quien = html.escape(m.autor or ("Nosotros" if nuestro else "Cliente"))
        cuerpo = [html.escape(m.texto).replace(chr(10), "<br>")] if m.texto else []
        if m.traduccion and m.idioma in traduccion.NOMBRES:
            etiqueta = (f"🌐 {traduccion.nombre(m.idioma)} → castellano" if not nuestro
                        else "🌐 Escrito en castellano")
            cuerpo.append(f"<span style='color:{suave}'>{etiqueta}:</span> "
                          f"<i>{html.escape(m.traduccion).replace(chr(10), '<br>')}</i>")
        cuerpo += [html_adjunto(a) for a in m.adjuntos]
        partes.append(
            f"<table width='100%' cellspacing='0' cellpadding='0'><tr><td align='{alinear}'>"
            f"<table cellpadding='8' style='background:{fondo}; margin:4px 0'><tr><td>"
            f"<span style='color:{suave}; font-size:11px'>{quien} · {_hora(m.fecha)}</span>"
            f"<br>{'<br>'.join(cuerpo)}</td></tr></table></td></tr></table>")
    return "".join(partes)


class CajaRespuesta(QPlainTextEdit):
    """Intro envía; Mayús+Intro (o Ctrl+Intro) hace salto de línea (pedido por el
    usuario 07/11/2026, como en WhatsApp). En modo comentario, «@» abre la lista de
    agentes con búsqueda (como respond.io) y al elegir inserta «@Nombre»."""

    mencion_elegida = Signal(str)

    def __init__(self, al_enviar, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._al_enviar = al_enviar
        self.menciones_activas = False
        self._inicio_mencion = -1
        self._modelo = QStringListModel([], self)
        self.completer = QCompleter(self._modelo, self)
        self.completer.setWidget(self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.completer.activated.connect(self._insertar_mencion)

    def poner_nombres(self, nombres: list[str]) -> None:
        self._modelo.setStringList(nombres)

    def _insertar_mencion(self, nombre: str) -> None:
        if self._inicio_mencion < 0:
            return
        cursor = self.textCursor()
        fin_texto = cursor.position()
        cursor.setPosition(self._inicio_mencion)
        cursor.setPosition(fin_texto, cursor.MoveMode.KeepAnchor)
        cursor.insertText(f"@{nombre} ")
        self.setTextCursor(cursor)
        self._inicio_mencion = -1
        self.mencion_elegida.emit(nombre)

    def _prefijo_mencion(self) -> str | None:
        """Lo escrito desde el último «@» de la línea (None si no se está mencionando)."""
        cursor = self.textCursor()
        linea = cursor.block().text()[:cursor.positionInBlock()]
        at = linea.rfind("@")
        if at < 0 or len(linea) - at > 40:
            return None
        self._inicio_mencion = cursor.block().position() + at
        return linea[at + 1:]

    def keyPressEvent(self, evento) -> None:  # noqa: N802 — nombre de Qt
        popup = self.completer.popup()
        if popup.isVisible() and evento.key() in (
                Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape, Qt.Key.Key_Tab,
                Qt.Key.Key_Backtab):
            evento.ignore()      # lo gestiona el desplegable
            return
        intro = evento.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        modificado = evento.modifiers() & (Qt.KeyboardModifier.ShiftModifier
                                           | Qt.KeyboardModifier.ControlModifier)
        if intro and not modificado:
            self._al_enviar()
            return
        if intro:
            self.insertPlainText(chr(10))
            return
        super().keyPressEvent(evento)
        self._actualizar_menciones()

    def _actualizar_menciones(self) -> None:
        prefijo = self._prefijo_mencion() if self.menciones_activas else None
        if prefijo is None or not self._modelo.stringList():
            self.completer.popup().hide()
            return
        self.completer.setCompletionPrefix(prefijo)
        rect = self.cursorRect()
        rect.setWidth(260)
        self.completer.complete(rect)


class ChatsWidget(QWidget):
    def __init__(self, parent: QWidget | None = None, *, cache: CacheChats | None = None,
                 auto: bool = True, ajustes: QSettings | None = None) -> None:
        super().__init__(parent)
        self.cache = cache or CacheChats()
        # Equipo y orden elegidos se recuerdan en este PC.
        self.ajustes = ajustes or QSettings("RecomotorAHK", APP_NOMBRE)
        self.conversaciones: list[Conversacion] = ordenar(self.cache.conversaciones)
        self.visibles: list[Conversacion] = []
        self.actual: str | None = None          # clave de la conversación abierta
        self.mensajes: list[Mensaje] = []
        self.visto_hasta = ""
        self.borradores: dict[str, str] = {}
        self.adjuntos: dict[str, list[str]] = {}   # imágenes por enviar, por conversación
        self._actualizando = False
        self._enviando = False
        # Asistente de respuestas (fase 2, usuario 08/11/2026).
        self._sugiriendo = False
        self._sugerencias: dict[str, ia_sugerir.Sugerencia] = {}   # conversación → borrador
        self._por_registrar: dict[str, str] = {}                   # conversación → enviado
        self._gestionando = False
        self._negociacion_id = ""
        self.nombres_agentes: dict[str, str] = {}          # id → nombre (respond.io)
        self._agentes: list[tuple[str, str, str]] | None = None
        self.menciones: dict[str, dict[str, str]] = {}     # conversación → {"@Nombre": id}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        self.btn_actualizar = Button("Actualizar", "secundario", lambda: self.actualizar())
        lay.addWidget(cabecera_modulo(
            "Chats", "Conversaciones con clientes de todas las plataformas en un solo "
                     "sitio. Se actualiza cada 5 minutos.", [self.btn_actualizar]))

        # Pestañas: la bandeja y WhatsApp Web (este se crea al abrirlo por primera vez).
        self.pestanas = QTabWidget()
        bandeja = QWidget()
        blay = QVBoxLayout(bandeja)
        blay.setContentsMargins(0, 8, 0, 0)
        self.pestanas.addTab(bandeja, "Bandeja")
        self.whatsapp_web: QWidget | None = None
        self.pestanas.addTab(QWidget(), "WhatsApp Web")
        # Presupuestos de VO del cliente (07/11/2026): se crea al abrirla o al pulsar un nombre.
        self.presupuestos: QWidget | None = None
        self.pestanas.addTab(QWidget(), "Presupuestos")
        # Ficha del ERP de la pieza de la conversación (08/11/2026): al pulsar «ID …».
        self.pieza: QWidget | None = None
        self.pestanas.addTab(QWidget(), "Pieza")
        self.pestanas.currentChanged.connect(self._pestana)
        lay.addWidget(self.pestanas, 1)

        filtros = QHBoxLayout()
        self.f_plataforma = QComboBox()
        self.f_plataforma.addItems([TODAS, *(_NOMBRE_PLATAFORMA.values())])
        self.f_estado = QComboBox()
        self.f_estado.addItems([TODAS, PENDIENTES, RESPONDIDAS])
        self.f_equipo = QComboBox()
        self.f_equipo.setToolTip("Equipo de respond.io del agente asignado (solo con "
                                 "«WhatsApp» elegido en plataforma)")
        self._poner_equipos(str(self.ajustes.value(_CLAVE_EQUIPO, EQUIPO_POR_DEFECTO)))
        self.f_orden = QComboBox()
        self.f_orden.addItems(ORDENES)
        guardado = str(self.ajustes.value(_CLAVE_ORDEN, ORDEN_POR_DEFECTO))
        self.f_orden.setCurrentText(guardado if guardado in ORDENES else ORDEN_POR_DEFECTO)
        self.f_texto = QLineEdit()
        self.f_texto.setPlaceholderText("Buscar cliente, teléfono, anuncio o texto")
        for w in (self.f_plataforma, self.f_estado, self.f_equipo, self.f_orden):
            w.currentIndexChanged.connect(self._filtros_cambiados)
            # Su ancho natural, pero se pueden estrechar si falta sitio: con «Pendientes
            # de responder» y compañía la fila de filtros sola ya pedía más de 1280 px.
            # Al abrirlos se lee todo.
            w.setMinimumWidth(110)
        self.f_texto.textChanged.connect(self._pintar_lista)
        filtros.addWidget(self.f_plataforma)
        filtros.addWidget(self.f_estado)
        filtros.addWidget(self.f_equipo)
        filtros.addWidget(self.f_orden)
        self.f_texto.setMinimumWidth(180)
        filtros.addWidget(self.f_texto, 1)
        blay.addLayout(filtros)

        self.info = InfoBar()
        blay.addWidget(self.info)

        # Tres columnas (propuesta B, usuario 08/11/2026): lista estrecha, conversación
        # en medio y, a la derecha, el contexto (datos, oferta y acciones). Antes todas
        # las acciones iban en una fila bajo la respuesta y, con una oferta de eBay a la
        # vista, la ventana pedía ~1750 px de ancho.
        partir = QSplitter(Qt.Orientation.Horizontal)
        partir.setChildrenCollapsible(False)
        self.tabla = DataTable(COLUMNAS, columna_tono=4, columna_destacada=1)
        self.tabla.itemSelectionChanged.connect(self._seleccion)
        cab = self.tabla.horizontalHeader()
        cab.setVisible(False)
        cab.setStretchLastSection(False)
        for col in range(len(COLUMNAS)):
            self.tabla.setColumnHidden(col, col != _COL_CLIENTE)
        cab.setSectionResizeMode(_COL_CLIENTE, QHeaderView.ResizeMode.Stretch)
        self._delegado_lista = _DelegadoConversacion(self.tabla)
        self.tabla.setItemDelegateForColumn(_COL_CLIENTE, self._delegado_lista)
        self.tabla.verticalHeader().setDefaultSectionSize(_DelegadoConversacion.ALTO)
        self.tabla.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tabla.setMinimumWidth(200)
        # Recuento encima de la lista (no en la fila de filtros: con el de equipo a la
        # vista dejaba el buscador en «Bus…»).
        lista = QWidget()
        llay = QVBoxLayout(lista)
        llay.setContentsMargins(0, 0, 0, 0)
        llay.setSpacing(4)
        self.resumen = QLabel("", objectName="TextoSuave")
        llay.addWidget(self.resumen)
        llay.addWidget(self.tabla, 1)
        partir.addWidget(lista)

        # --- Conversación (centro) ---
        centro = QWidget()
        clay = QVBoxLayout(centro)
        clay.setContentsMargins(12, 0, 12, 0)
        self.titulo = QLabel("Elige una conversación", objectName="CardTitulo")
        self.titulo.setTextFormat(Qt.TextFormat.RichText)
        self.titulo.linkActivated.connect(self._enlace_cabecera)
        self.titulo.setWordWrap(True)
        clay.addWidget(self.titulo)
        self.hilo = QTextBrowser()
        # Imágenes: visor de VOTools (usuario 08/11/2026); lo demás, con su programa.
        self.hilo.setOpenLinks(False)
        self.hilo.anchorClicked.connect(self._clic_hilo)
        # Al abrir o al llegar mensajes, abajo del todo (lo último). Las miniaturas
        # alargan el hilo después de pintarlo: mientras no se toque la barra, se sigue
        # al final (usuario 08/11/2026: abría arriba del todo).
        self._seguir_final = False
        barra = self.hilo.verticalScrollBar()
        barra.rangeChanged.connect(self._rango_hilo)
        barra.actionTriggered.connect(self._barra_tocada)
        clay.addWidget(self.hilo, 1)
        # WhatsApp con más de 24 h sin mensaje del cliente: solo plantilla (09/11/2026).
        self.lbl_ventana = QLabel("", objectName="TextoSuave")
        self.lbl_ventana.setWordWrap(True)
        self.lbl_ventana.setStyleSheet(
            f"QLabel {{ background: {theme.color('aviso_fondo').name()}; "
            f"color: {theme.color('aviso').name()}; border-radius: 6px; padding: 6px 10px; }}")
        self.lbl_ventana.setVisible(False)
        clay.addWidget(self.lbl_ventana)
        self.respuesta = CajaRespuesta(lambda: self.enviar())
        self.respuesta.setPlaceholderText("Escribe la respuesta. Intro envía; "
                                          "Mayús+Intro, salto de línea.")
        self.respuesta.setFixedHeight(110)
        self.respuesta.textChanged.connect(self._texto_cambiado)
        clay.addWidget(self.respuesta)
        self.respuesta.mencion_elegida.connect(self._mencion_elegida)
        fila_adj = QHBoxLayout()
        # Borrador del asistente (solo si el admin lo ha activado): va a la caja y una
        # persona lo revisa antes de enviar.
        self.btn_sugerir = Button("✨ Sugerir respuesta", "secundario",
                                  lambda: self.sugerir_respuesta())
        self.btn_sugerir.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        fila_adj.addWidget(self.btn_sugerir, 0, Qt.AlignmentFlag.AlignLeft)
        self.lbl_adjuntos = QLabel("", objectName="TextoSuave")
        self.lbl_adjuntos.setWordWrap(True)
        self.btn_quitar_adjuntos = Button("Quitar", "secundario", lambda: self.quitar_adjuntos())
        fila_adj.addWidget(self.lbl_adjuntos, 1)
        fila_adj.addWidget(self.btn_quitar_adjuntos)
        # DeepL: lo escrito en castellano se envía en el idioma del cliente (07/11/2026).
        # Encima de los botones, no a su lado: así la columna central cabe en 1280 px.
        self.chk_traducir = QCheckBox("Traducir")
        self.chk_traducir.setChecked(True)
        fila_adj.addWidget(self.chk_traducir)
        clay.addLayout(fila_adj)
        # Bajo la caja solo lo de escribir: comentario, adjuntar y enviar.
        escribir = QHBoxLayout()
        # respond.io: «Añadir comentario» bajo la caja (como en su web, 07/11/2026).
        self.chk_comentario = Button("📝 Añadir comentario", "secundario")
        self.chk_comentario.setCheckable(True)
        self.chk_comentario.toggled.connect(lambda _v: self._botones())
        escribir.addWidget(self.chk_comentario)
        # eBay: imágenes (pedido 07/11/2026); WhatsApp cuando haya dónde alojarlas.
        self.btn_adjuntar = Button("Adjuntar…", "secundario",
                                   lambda: self.elegir_adjuntos())
        escribir.addWidget(self.btn_adjuntar)
        escribir.addStretch(1)
        # respond.io: comentario interno con menciones (pedido 07/11/2026).
        self.btn_enviar = Button("Enviar", "primario", lambda: self.enviar())
        escribir.addWidget(self.btn_enviar)
        clay.addLayout(escribir)
        partir.addWidget(centro)

        # --- Contexto (derecha): datos, oferta y acciones, uno debajo de otro ---
        self.contexto = QFrame(objectName="StatCard")
        self.contexto.setMinimumWidth(220)
        self.contexto.setMaximumWidth(320)
        xlay = QVBoxLayout(self.contexto)
        xlay.setContentsMargins(14, 12, 14, 12)
        xlay.setSpacing(8)
        xlay.addWidget(QLabel("Conversación", objectName="Etiqueta"))
        self.detalle = QLabel("", objectName="TextoSuave")
        self.detalle.setTextFormat(Qt.TextFormat.RichText)
        self.detalle.linkActivated.connect(self._enlace_cabecera)
        self.detalle.setWordWrap(True)
        xlay.addWidget(self.detalle)
        # Oferta del comprador (eBay): caja amarilla, solo con una negociación abierta.
        self.caja_oferta = QFrame(objectName="InfoBar")
        self.caja_oferta.setProperty("tono", "aviso")
        olay = QVBoxLayout(self.caja_oferta)
        olay.setContentsMargins(12, 10, 12, 10)
        olay.setSpacing(6)
        olay.addWidget(QLabel("Oferta del comprador"))
        self.btn_aceptar_oferta = Button("✅ Aceptar oferta", "primario",
                                         lambda: self.responder_oferta("accept"))
        self.btn_rechazar_oferta = Button("❌ Rechazar oferta", "secundario",
                                          lambda: self.responder_oferta("reject"))
        self.btn_contraoferta = Button("💶 Contraoferta…", "secundario",
                                       lambda: self.responder_oferta("counter"))
        for btn in (self.btn_aceptar_oferta, self.btn_rechazar_oferta, self.btn_contraoferta):
            olay.addWidget(btn)
        self.caja_oferta.hide()
        xlay.addWidget(self.caja_oferta)
        xlay.addSpacing(4)
        # respond.io: asignar con un desplegable (usuario 08/11/2026; antes un botón
        # «Asignar…» que abría una ventana). Elegir a alguien pide confirmación.
        self.caja_asignar = QWidget()
        alay = QVBoxLayout(self.caja_asignar)
        alay.setContentsMargins(0, 0, 0, 4)
        alay.setSpacing(4)
        alay.addWidget(QLabel("Asignado a", objectName="Etiqueta"))
        self.cmb_asignar = QComboBox()
        self.cmb_asignar.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_asignar.setMinimumContentsLength(12)
        self.cmb_asignar.view().setMinimumWidth(240)
        self.cmb_asignar.setMaxVisibleItems(14)
        self.cmb_asignar.activated.connect(self._asignar_elegido)
        alay.addWidget(self.cmb_asignar)
        self.btn_disponibilitat_rf = Button("🔍 Disponibilitat peça", "secundario",
                                            lambda: self.consultar_disponibilitat_rf())
        # Ecooparts: fotos del ERP de la pieza del anuncio, como adjuntos (07/11/2026).
        self.btn_fotos_erp = Button("📷 Fotos del ERP", "secundario",
                                    lambda: self.adjuntar_fotos_erp())
        self.btn_cerrar = Button("Cerrar conversación", "secundario",
                                 lambda: self.cerrar_conversacion())
        xlay.addWidget(self.caja_asignar)
        for btn in (self.btn_disponibilitat_rf, self.btn_fotos_erp, self.btn_cerrar):
            xlay.addWidget(btn)
        xlay.addStretch(1)
        partir.addWidget(self.contexto)
        partir.setStretchFactor(0, 2)
        partir.setStretchFactor(1, 5)
        partir.setStretchFactor(2, 0)
        partir.setSizes([300, 640, 250])
        blay.addWidget(partir, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(service.INTERVALO_MINUTOS * 60 * 1000)
        self.timer.timeout.connect(self.actualizar)
        self._pintar_lista()
        self._botones()
        if auto:
            self.timer.start()
            QTimer.singleShot(0, self.actualizar)

    # --- Pestañas y tema ---------------------------------------------------------
    def _poner_pestana(self, indice: int, w: QWidget, titulo: str) -> None:
        self.pestanas.blockSignals(True)
        self.pestanas.removeTab(indice)
        self.pestanas.insertTab(indice, w, titulo)
        self.pestanas.setCurrentIndex(indice)
        self.pestanas.blockSignals(False)

    def _pestana(self, indice: int) -> None:
        if indice == 1 and self.whatsapp_web is None:
            from vo_tools.chats.whatsapp_web import WhatsAppWeb
            self.whatsapp_web = WhatsAppWeb()
            self._poner_pestana(1, self.whatsapp_web, "WhatsApp Web")
        elif indice == 2:
            self._abrir_presupuestos()
        elif indice == 3:
            self._abrir_pieza()

    def _abrir_presupuestos(self):
        """La pestaña «Presupuestos» (creada la primera vez) y la deja delante."""
        if self.presupuestos is None:
            from vo_tools.chats.presupuestos import PresupuestosWidget
            self.presupuestos = PresupuestosWidget()
            self._poner_pestana(2, self.presupuestos, "Presupuestos")
        else:
            self.pestanas.setCurrentIndex(2)
        return self.presupuestos

    def _pintar_hilo(self, mensajes: list[Mensaje], al_final: bool = True) -> None:
        barra = self.hilo.verticalScrollBar()
        posicion = barra.value()
        self._seguir_final = al_final
        self.hilo.setHtml(html_hilo(mensajes, self.nombres_agentes))
        barra.setValue(barra.maximum() if al_final else posicion)
        if al_final:
            QTimer.singleShot(0, lambda: self._rango_hilo(0, barra.maximum()))

    def _rango_hilo(self, _minimo: int, maximo: int) -> None:
        if self._seguir_final:
            self.hilo.verticalScrollBar().setValue(maximo)

    def _barra_tocada(self, _accion: int) -> None:
        self._seguir_final = False        # quien atiende sube a leer: no se le mueve

    def imagenes_hilo(self) -> list:
        """Adjuntos de imagen del hilo ya descargados (los que se ven en miniatura)."""
        return [a for m in self.mensajes for a in m.adjuntos
                if a.tipo == IMAGEN and a.local and Path(a.local).is_file()]

    def _clic_hilo(self, url: QUrl) -> None:
        imagenes = self.imagenes_hilo()
        for i, a in enumerate(imagenes):
            if QUrl(a.url) == url:
                from vo_tools.ui.visor import mostrar_imagenes
                mostrar_imagenes(self, [x.local for x in imagenes], i, "Imagen del chat")
                return
        QDesktopServices.openUrl(url)          # vídeo, audio, archivos, enlaces del texto

    def _abrir_pieza(self):
        """La pestaña «Pieza» (creada la primera vez) y la deja delante."""
        if self.pieza is None:
            from vo_tools.chats.pieza import PiezaWidget
            self.pieza = PiezaWidget()
            self._poner_pestana(3, self.pieza, "Pieza")
        else:
            self.pestanas.setCurrentIndex(3)
        return self.pieza

    def al_cambiar_tema(self) -> None:
        """El hilo lleva colores del tema en su HTML: se vuelve a pintar."""
        if self.pieza is not None:
            self.pieza.al_cambiar_tema()
        if self.actual is not None:
            self._pintar_hilo(self.mensajes or self.cache.mensajes.get(self.actual, []),
                              al_final=self._seguir_final)

    # --- Lista ----------------------------------------------------------------
    def _poner_equipos(self, elegido: str) -> None:
        """Opciones del filtro de equipo: los que salen en las conversaciones (y el
        guardado, aunque ahora no tenga ninguna)."""
        nombres = sorted({*equipos(self.conversaciones), *EQUIPOS_RESPONDIO,
                          *(eq for _id, _n, eq in (self._agentes or []) if eq)})
        if elegido not in (EQUIPO_TODOS, SIN_ASIGNAR, *nombres):
            nombres = sorted([*nombres, elegido])
        self.f_equipo.blockSignals(True)
        self.f_equipo.clear()
        self.f_equipo.addItems([EQUIPO_TODOS, *nombres, SIN_ASIGNAR])
        self.f_equipo.setCurrentText(elegido)
        self.f_equipo.blockSignals(False)

    def _filtros_cambiados(self) -> None:
        self.ajustes.setValue(_CLAVE_EQUIPO, self.f_equipo.currentText())
        self.ajustes.setValue(_CLAVE_ORDEN, self.f_orden.currentText())
        self._pintar_lista()

    def equipo_activo(self) -> str:
        """El filtro de equipo solo cuenta con «WhatsApp» elegido (usuario 08/11/2026);
        con las demás plataformas o «Todas» se ven todos los equipos."""
        solo_whatsapp = self.f_plataforma.currentText() == nombre_plataforma("respondio")
        # Solo se ve con «WhatsApp»: con lo demás no filtra nada (usuario 08/11/2026).
        self.f_equipo.setVisible(solo_whatsapp)
        return self.f_equipo.currentText() if solo_whatsapp else EQUIPO_TODOS

    def _pintar_lista(self) -> None:
        self.visibles = filtrar(self.conversaciones, self.f_plataforma.currentText(),
                                self.f_estado.currentText(), self.f_texto.text(),
                                self.equipo_activo(), self.f_orden.currentText(),
                                mantener=self.actual)
        filas = [fila(c) for c in self.visibles]
        self.tabla.blockSignals(True)
        self.tabla.set_filas([f for f, _ in filas], [t for _, t in filas],
                             [c.clave for c in self.visibles])
        for r in range(self.tabla.rowCount()):
            if self.tabla.clave_de_fila(r) == self.actual:
                self.tabla.selectRow(r)
        self.tabla.blockSignals(False)
        vivas = [c for c in self.conversaciones if not oculta(c)]
        pendientes = sum(1 for c in vivas if c.pendiente)
        self.resumen.setText(f"{pendientes} pendiente(s) · {len(vivas)} en total")

    def actualizar(self) -> None:
        if self._actualizando:
            return
        self._actualizando = True
        self.btn_actualizar.setEnabled(False)
        self.btn_actualizar.setText("Actualizando…")
        run_in_thread(service.actualizar, self.cache, on_ok=self._actualizado,
                      on_error=self._fallo_actualizar)

    def _fin_actualizar(self) -> None:
        self._actualizando = False
        self.btn_actualizar.setEnabled(True)
        self.btn_actualizar.setText("Actualizar")

    def _actualizado(self, r: service.ResultadoActualizacion) -> None:
        self._fin_actualizar()
        self.conversaciones = r.conversaciones
        self._poner_equipos(self.f_equipo.currentText())
        self._pintar_lista()
        avisos = [f"{k}: {v}" for k, v in r.errores.items()]
        if r.sin_configurar:
            avisos.append("Sin configurar en este PC: " + ", ".join(r.sin_configurar)
                          + " (avatar → «Contraseñas…»).")
        hora = datetime.now().strftime("%H:%M")
        if avisos:
            self.info.mostrar(f"Actualizado a las {hora}. " + " · ".join(avisos),
                              "error" if r.errores else "aviso")
        else:
            self.info.mostrar(f"Actualizado a las {hora}.", "ok")

    def _fallo_actualizar(self, exc: BaseException) -> None:
        self._fin_actualizar()
        self.info.mostrar(describir_error(exc), "error")

    # --- Hilo -----------------------------------------------------------------
    def _conv_actual(self) -> Conversacion | None:
        return self.cache.conversacion(self.actual) if self.actual else None

    def _seleccion(self) -> None:
        filas = self.tabla.selectionModel().selectedRows()
        clave = self.tabla.clave_de_fila(filas[0].row()) if filas else None
        if clave == self.actual:
            return
        anterior = self._conv_actual()
        if self.actual is not None:
            self.borradores[self.actual] = self.respuesta.toPlainText()
        self.actual = clave
        if anterior is not None and oculta(anterior):
            # La de eBay recién respondida se va al cambiar de conversación.
            QTimer.singleShot(0, self._pintar_lista)
        self.mensajes, self.visto_hasta = [], ""
        conv = self._conv_actual()
        self.respuesta.blockSignals(True)
        self.respuesta.setPlainText(self.borradores.get(clave or "", ""))
        self.respuesta.blockSignals(False)
        self.chk_traducir.setChecked(True)   # cada conversación empieza traduciendo
        self.chk_comentario.setChecked(False)
        if conv is None:
            self.titulo.setText("Elige una conversación")
            self.detalle.setText("")
            self.hilo.clear()
            self._botones()
            return
        self._pintar_cabecera(conv)
        guardados = self.cache.mensajes.get(conv.clave, [])
        if guardados:
            self._pintar_hilo(guardados)
        else:
            self.hilo.setHtml("Cargando mensajes…")
        self._botones()
        run_in_thread(service.cargar_hilo, conv.clave, self.cache,
                      on_ok=lambda r, k=conv.clave: self._hilo_cargado(k, r),
                      on_error=lambda e, k=conv.clave: self._fallo_hilo(k, e))

    def _pintar_cabecera(self, conv: Conversacion) -> None:
        """Nombre (clic: VO, presupuestos de ese teléfono o pedido «EP…») y teléfono
        (clic: copiar). Solo WhatsApp tiene teléfono."""
        telefono = telefono_de(conv)
        nombre = html.escape(conv.cliente)
        if busqueda_vo(conv) or conv.plataforma == "recambiofacil":
            nombre = f"<a href='vo:'>{nombre}</a>"
        self.titulo.setText(f"{nombre} · {nombre_plataforma(conv.plataforma)}")
        partes = []
        id_pieza = id_pieza_de(conv)
        if id_pieza:
            partes.append(f"<a href='erp:'>ID {html.escape(id_pieza)}</a>")
        referencia = conv.referencia or ""
        if id_pieza and referencia.startswith(f"ID {id_pieza}"):
            # El ID ya sale como enlace: no repetirlo (Opisto y FranceCasse lo llevan).
            referencia = referencia[len(f"ID {id_pieza}"):].lstrip(" ·")
        if referencia:
            ref = html.escape(referencia)
            partes.append(f"<a href='tel:'>{ref}</a>" if telefono else ref)
        if conv.estado_plataforma:
            partes.append(html.escape(conv.estado_plataforma))
        # A quién está asignada ya lo dice el desplegable «Asignado a»; aquí, su equipo.
        if conv.extra.get("asignado") and conv.extra.get("equipo"):
            partes.append(html.escape(f"Equipo {conv.extra['equipo']}"))
        self.detalle.setText("  ·  ".join(partes))
        self._poner_asignar()

    def _enlace_cabecera(self, enlace: str) -> None:
        conv = self._conv_actual()
        telefono = telefono_de(conv)
        if enlace.startswith("tel:") and telefono:
            QApplication.clipboard().setText(telefono)
            self.info.mostrar(f"Teléfono {telefono} copiado.", "ok")
        elif enlace.startswith("erp:") and id_pieza_de(conv):
            # Pestaña «Pieza»: su ficha del ERP pintada aquí (usuario 08/11/2026).
            self._abrir_pieza().mostrar(id_pieza_de(conv))
        elif enlace.startswith("vo:"):
            # Pestaña «Presupuestos»: los del cliente en VO, con sus acciones.
            busqueda = busqueda_vo(conv)
            if not busqueda and conv and conv.plataforma == "recambiofacil":
                cif, ok = QInputDialog.getText(
                    self, "CIF del cliente",
                    f"Introduce el CIF/NIF de {conv.cliente}:")
                if not ok or not cif.strip():
                    return
                cif = cif.strip().upper()
                guardar_cif_rf(conv.id_externo, cif)
                busqueda = cif
            if busqueda:
                self._abrir_presupuestos().buscar(
                    busqueda, conv.cliente, conv.clave,
                    correo=service.correo_en_mensajes(self.mensajes)
                    if conv.plataforma == "ebay" else "")

    def _hilo_cargado(self, clave: str, resultado) -> None:
        if clave != self.actual:
            return
        _conv, mensajes = resultado
        self.mensajes = mensajes
        self.visto_hasta = service.ultimo_id(mensajes)
        self._negociacion_id = service.oferta_activa(_conv, mensajes)
        self._pintar_hilo(mensajes)
        if _conv is not None and _conv.extra.get("error_traduccion"):
            self.info.mostrar(f"Sin traducción: {_conv.extra['error_traduccion']}", "aviso")
        # Nombres de los agentes para las menciones y el desplegable de asignar (una vez).
        self._cargar_agentes()
        self._botones()

    def _fallo_hilo(self, clave: str, exc: BaseException) -> None:
        if clave == self.actual:
            self.info.mostrar(describir_error(exc), "error")

    # --- Asignar / cerrar (respond.io) ----------------------------------------
    def _poner_asignar(self) -> None:
        """Opciones del desplegable, en el orden del menú de respond.io: el asignado
        actual (o «Sin asignar»), «Desasignar», los agentes sin equipo y cada equipo
        con su cabecera (no se puede elegir)."""
        conv = self._conv_actual()
        cmb = self.cmb_asignar
        cmb.blockSignals(True)
        cmb.clear()
        if not service.gestionable(conv):
            cmb.blockSignals(False)
            return
        actual = str(conv.extra.get("asignado") or "")
        if not actual:
            cmb.addItem(SIN_ASIGNAR, (asignar.ACTUAL, None))
        filas = asignar.filas(self._agentes or [], actual)
        if actual and not self._agentes:
            filas = [(asignar.ACTUAL, actual, None)]
        for tipo, texto, agente in filas:
            cmb.addItem(texto if tipo != asignar.AGENTE else f"   {texto}", (tipo, agente))
            if tipo == asignar.EQUIPO:
                item = cmb.model().item(cmb.count() - 1)
                item.setEnabled(False)
                fuente = item.font()
                fuente.setBold(True)
                item.setFont(fuente)
        if not self._agentes:
            cmb.addItem("Cargando agentes…", (asignar.EQUIPO, None))
            cmb.model().item(cmb.count() - 1).setEnabled(False)
            self._cargar_agentes()
        cmb.setCurrentIndex(0)
        cmb.blockSignals(False)

    def _cargar_agentes(self) -> None:
        if self._agentes is None and service.gestionable(self._conv_actual()):
            self._agentes = []
            run_in_thread(service.agentes, "respondio", on_ok=self._agentes_cargados,
                          on_error=lambda _e: setattr(self, "_agentes", None))

    def _asignar_elegido(self, indice: int) -> None:
        conv = self._conv_actual()
        tipo, agente = self.cmb_asignar.itemData(indice) or (asignar.ACTUAL, None)
        if conv is None or self._gestionando or tipo not in (asignar.QUITAR, asignar.AGENTE):
            self._poner_asignar()
            return
        texto = f"a {agente[1]}" if agente else "a nadie (quitar el asignado)"
        if not components.confirmar(self, "Asignar conversación",
                                    f"Se asignará {conv.cliente} {texto} en respond.io."):
            self._poner_asignar()
            return
        self._gestionando = True
        self._botones()
        run_in_thread(service.asignar, conv.clave, agente, confirmado=True, cache=self.cache,
                      on_ok=lambda c: self._gestion_hecha(f"Asignada {texto}."),
                      on_error=self._fallo_gestion)

    def cerrar_conversacion(self) -> None:
        conv = self._conv_actual()
        archivar = service.archivable(conv)
        if not (service.gestionable(conv) or archivar) or self._gestionando:
            return
        if archivar and conv.plataforma == "opisto":
            titulo, texto = ("Cerrar consulta",
                             f"Se cerrará la consulta de {conv.cliente} en Opisto y "
                             "saldrá de la bandeja.")
        elif archivar:
            titulo, texto = ("Archivar conversación",
                             f"Se archivará la conversación con {conv.cliente} en "
                             f"{nombre_plataforma(conv.plataforma)} y saldrá de la bandeja.")
        else:
            titulo, texto = ("Cerrar conversación",
                             f"Se cerrará la conversación con {conv.cliente} en respond.io y "
                             "saldrá de la bandeja.")
        if not components.confirmar(self, titulo, texto):
            return
        self._gestionando = True
        self._botones()
        run_in_thread(service.cerrar, conv.clave, confirmado=True, cache=self.cache,
                      on_ok=lambda _r: self._gestion_hecha(
                          "Conversación archivada." if archivar else "Conversación cerrada.",
                          cerrada=True),
                      on_error=self._fallo_gestion)

    def _gestion_hecha(self, texto: str, cerrada: bool = False) -> None:
        self._gestionando = False
        self.conversaciones = ordenar(self.cache.conversaciones)
        if cerrada:
            self.actual = None
            self.mensajes, self.visto_hasta = [], ""
            self.titulo.setText("Elige una conversación")
            self.detalle.setText("")
            self.hilo.clear()
        self._poner_equipos(self.f_equipo.currentText())
        self._pintar_lista()
        conv = self._conv_actual()
        if conv is not None:
            self._pintar_cabecera(conv)
        self._botones()
        self.info.mostrar(texto, "ok")

    def _fallo_gestion(self, exc: BaseException) -> None:
        self._gestionando = False
        self._poner_asignar()
        self._botones()
        self.info.mostrar(f"No se ha podido: {describir_error(exc)}", "error")

    # --- Ofertes de preu (Ovoko) -----------------------------------------------
    def responder_oferta(self, accion: str) -> None:
        conv = self._conv_actual()
        if not self._negociacion_id or self._gestionando:
            return
        nid = self._negociacion_id
        # Preu de l'oferta del missatge que porta el negotiation_id
        precio = next((m.texto for m in reversed(self.mensajes)
                       if m.original.get("negotiation_id") == nid), "")
        if accion == "counter":
            precio_str, ok = QInputDialog.getText(
                self, "Contraoferta",
                f"Precio de la contraoferta ({service.moneda_oferta(self.mensajes, nid)}):"
                f"\n\n{precio}",
                text="")
            if not ok or not precio_str.strip():
                return
            try:
                precio_eur = float(precio_str.replace(",", "."))
                if precio_eur <= 0:
                    raise ValueError
            except ValueError:
                self.info.mostrar("Precio no válido.", "error")
                return
            self._gestionando = True
            self._botones()
            run_in_thread(service.enviar_contraoferta, conv.clave, precio_eur, confirmado=True,
                          negotiation_id=nid, cache=self.cache,
                          on_ok=lambda msg: self._oferta_respondida(msg),
                          on_error=self._fallo_gestion)
            return
        if accion == "accept":
            if not components.confirmar(self, "Aceptar oferta",
                                        f"¿Aceptar esta oferta?\n\n{precio}"):
                return
        self._gestionando = True
        self._botones()
        run_in_thread(service.responder_oferta, conv.clave, nid, accion, confirmado=True,
                      cache=self.cache,
                      on_ok=lambda msg: self._oferta_respondida(msg),
                      on_error=self._fallo_gestion)

    def _oferta_respondida(self, mensaje: str) -> None:
        self._negociacion_id = ""
        self._gestion_hecha(mensaje)

    # --- Responder ------------------------------------------------------------
    def _texto_cambiado(self) -> None:
        if self.actual is not None:
            self.borradores[self.actual] = self.respuesta.toPlainText()
        self._botones()

    def _botones(self) -> None:
        conv = self._conv_actual()
        gestionable = service.gestionable(conv)
        archivable = service.archivable(conv)
        self.caja_asignar.setVisible(gestionable)
        self.cmb_asignar.setEnabled(gestionable and not self._gestionando)
        self.btn_cerrar.setVisible(gestionable or archivable)
        self.btn_cerrar.setEnabled((gestionable or archivable) and not self._gestionando)
        self.btn_cerrar.setText("Cerrar consulta" if conv and conv.plataforma == "opisto"
                                else "Archivar" if archivable else "Cerrar conversación")
        hay_oferta = bool(self._negociacion_id and not self._gestionando)
        for btn in (self.btn_aceptar_oferta, self.btn_rechazar_oferta, self.btn_contraoferta):
            btn.setVisible(bool(self._negociacion_id))
            btn.setEnabled(hay_oferta)
        self.caja_oferta.setVisible(bool(self._negociacion_id))
        hay_codigo_rf = bool(conv and conv.plataforma == "recambiofacil"
                             and conv.extra.get("codigo_interno"))
        self.btn_disponibilitat_rf.setVisible(hay_codigo_rf)
        self.btn_disponibilitat_rf.setEnabled(hay_codigo_rf and not self._enviando)
        hay_algo = bool(self.respuesta.toPlainText().strip() or (
            service.admite_adjuntos(conv) and self._adjuntos_actuales()))
        listo = bool(conv and self.mensajes and hay_algo and not self._enviando)
        self.btn_enviar.setEnabled(listo)
        comentando = self._comentando()
        self.chk_comentario.setVisible(gestionable)
        self.chk_comentario.setText("✕ Salir del comentario" if comentando
                                    else "📝 Añadir comentario")
        plantilla = service.ventana_cerrada(conv) and not comentando
        self.lbl_ventana.setVisible(plantilla)
        if plantilla:
            self.lbl_ventana.setText(
                "⏱ Más de 24 h sin mensaje del cliente: solo plantilla. Se enviará "
                "«Hola, <tu texto> · Equipo Recomotor.» en una línea, sin archivos.")
        self.btn_enviar.setText("Comentar" if comentando
                                else "Enviar plantilla" if plantilla else "Enviar")
        self.respuesta.menciones_activas = comentando
        self.respuesta.setPlaceholderText(
            "Usa @ para mencionar a alguien. Los comentarios solo los ve tu equipo."
            if comentando else
            "Ventana de 24 h cerrada: escribe el texto de la plantilla y pulsa Intro."
            if plantilla else "Escribe la respuesta. Intro envía; Mayús+Intro, salto de línea.")
        if comentando:
            self.respuesta.setStyleSheet(
                f"QPlainTextEdit {{ border: 1px solid {theme.color('aviso').name()}; "
                f"background: {theme.color('aviso_fondo').name()}; }}")
        else:
            self.respuesta.setStyleSheet("")
        traducir = service.hay_que_traducir(conv) and not comentando
        self.chk_traducir.setVisible(traducir)
        self.btn_sugerir.setVisible(bool(conv) and not comentando
                                    and agente_config.disponible())
        self.btn_sugerir.setEnabled(bool(self.mensajes) and not self._sugiriendo
                                    and not self._enviando)
        self.btn_sugerir.setText("Pensando…" if self._sugiriendo else "✨ Sugerir respuesta")
        if traducir:
            self.chk_traducir.setText(
                f"Enviar en {traduccion.nombre(str(conv.extra.get('idioma') or ''))}")
        adjuntar = service.admite_adjuntos(conv)
        # WhatsApp sin permiso de Drive: se ve, desactivado, y explica qué falta.
        self.btn_adjuntar.setVisible(bool(conv and conv.plataforma in
                                          service.ADJUNTOS_ENVIABLES) and not comentando)
        self.btn_adjuntar.setEnabled(adjuntar and not self._enviando)
        self.btn_adjuntar.setToolTip(
            "" if adjuntar else
            "Con la ventana de 24 h cerrada WhatsApp no deja enviar archivos."
            if service.ventana_cerrada(conv) and service.drive.disponible() else
            "Para enviar archivos por WhatsApp, en «Correos» pulsa «Conectar Gmail» otra "
            "vez y acepta Google Drive.")
        pieza = service.id_pieza_erp(conv)
        self.btn_fotos_erp.setVisible(bool(pieza) and not comentando)
        self.btn_fotos_erp.setEnabled(bool(pieza) and adjuntar and not self._enviando)
        self.btn_fotos_erp.setToolTip(f"Adjunta las fotos de la pieza {pieza} del ERP"
                                      if pieza else "")
        self._pintar_adjuntos()

    # --- Imágenes para enviar (eBay) -------------------------------------------
    def _adjuntos_actuales(self) -> list[str]:
        return self.adjuntos.get(self.actual or "", [])

    def _pintar_adjuntos(self) -> None:
        rutas = self._adjuntos_actuales()
        self.lbl_adjuntos.setText(
            f"📎 {len(rutas)} archivo(s): " + ", ".join(Path(r).name for r in rutas)
            if rutas else "")
        self.lbl_adjuntos.setVisible(bool(rutas))
        self.btn_quitar_adjuntos.setVisible(bool(rutas))

    def elegir_adjuntos(self) -> None:
        if self.actual is None:
            return
        conv = self._conv_actual()
        filtro = service.FILTRO_ARCHIVOS.get(conv.plataforma if conv else "", "")
        rutas, _ = QFileDialog.getOpenFileNames(self, "Archivos para enviar", "", filtro)
        if rutas:
            self._anadir_adjuntos(rutas)

    def _anadir_adjuntos(self, rutas: list[str], clave: str | None = None) -> None:
        clave = clave or self.actual
        if not clave:
            return
        conv = next((c for c in self.conversaciones if c.clave == clave), None)
        maximo = service.max_adjuntos(conv)
        previas = self.adjuntos.get(clave, [])
        nuevas = [r for r in rutas if r not in previas]
        if len(previas) + len(nuevas) > maximo:
            self.info.mostrar(f"Como mucho {maximo} archivos por mensaje.", "aviso")
        self.adjuntos[clave] = (previas + nuevas)[:maximo]
        self._botones()

    def adjuntar_fotos_erp(self) -> None:
        conv = self._conv_actual()
        pieza = service.id_pieza_erp(conv)
        if not pieza:
            return
        clave = conv.clave
        self.btn_fotos_erp.setEnabled(False)
        self.info.mostrar(f"Bajando las fotos de la pieza {pieza} del ERP…", "info")

        def listo(rutas: list[str]) -> None:
            self._anadir_adjuntos(rutas, clave)
            self.info.mostrar(f"{len(rutas)} foto(s) del ERP adjuntadas: revisa y pulsa "
                              "«Enviar».", "ok")

        def fallo(exc: BaseException) -> None:
            self.info.mostrar(describir_error(exc), "error")
            self._botones()

        run_in_thread(service.fotos_erp, pieza, on_ok=listo, on_error=fallo)

    def consultar_disponibilitat_rf(self) -> None:
        conv = self._conv_actual()
        if not conv:
            return
        clave = conv.clave
        self.btn_disponibilitat_rf.setEnabled(False)
        self.info.mostrar("Consultando disponibilidad en el ERP…", "info")

        def listo(result: dict) -> None:
            if result["disponible"]:
                if result["texto"]:
                    self.respuesta.setPlainText(result["texto"])
                imagenes = result.get("imagenes") or []
                if imagenes:
                    self._anadir_adjuntos(imagenes, clave)
                self.info.mostrar(
                    f"Pieza disponible: {result['nombre']}."
                    + (f" {len(imagenes)} foto(s) adjuntadas." if imagenes else ""),
                    "ok")
            else:
                self.info.mostrar(
                    f"Pieza NO disponible: {result['nombre']} "
                    f"(estado: {result['estado']}).", "aviso")
            self._botones()

        def fallo(exc: BaseException) -> None:
            self.info.mostrar(describir_error(exc), "error")
            self._botones()

        run_in_thread(service.consultar_disponibilidad_rf, clave,
                      on_ok=listo, on_error=fallo)

    def quitar_adjuntos(self) -> None:
        self.adjuntos.pop(self.actual or "", None)
        self._botones()

    def _traducir_activo(self, conv: Conversacion | None) -> bool:
        return bool(service.hay_que_traducir(conv) and self.chk_traducir.isChecked())

    def _comentando(self) -> bool:
        return bool(self.chk_comentario.isChecked()
                    and service.gestionable(self._conv_actual()))

    def texto_comentario(self, texto: str) -> str:
        """«@Nombre» elegidos con «Mencionar…» → ``{{@user.ID}}`` (respond.io)."""
        for etiqueta, uid in sorted(self.menciones.get(self.actual or "", {}).items(),
                                    key=lambda x: -len(x[0])):
            texto = texto.replace(etiqueta, f"{{{{@user.{uid}}}}}")
        return texto

    def _mencion_elegida(self, nombre: str) -> None:
        if self.actual is None:
            return
        uid = next((i for i, n, _e in (self._agentes or []) if n == nombre), None)
        if uid:
            self.menciones.setdefault(self.actual, {})[f"@{nombre}"] = uid

    def _agentes_cargados(self, agentes: list[tuple[str, str, str]]) -> None:
        self._agentes = agentes
        self.nombres_agentes = {uid: nombre for uid, nombre, _ in agentes}
        self.respuesta.poner_nombres([nombre for _uid, nombre, _eq in agentes])
        self._poner_equipos(self.f_equipo.currentText())
        self._poner_asignar()
        if self.actual is not None:
            self._pintar_hilo(self.mensajes or self.cache.mensajes.get(self.actual, []),
                              al_final=self._seguir_final)

    def _comentar(self, conv: Conversacion, texto: str) -> None:
        self._enviando = True
        self._botones()
        run_in_thread(service.comentar, conv.clave, self.texto_comentario(texto),
                      cache=self.cache,
                      on_ok=lambda m, k=conv.clave: self._comentado(k),
                      on_error=lambda e, k=conv.clave: self._fallo_envio(k, e))

    def _comentado(self, clave: str) -> None:
        self._enviando = False
        self.borradores.pop(clave, None)
        self.menciones.pop(clave, None)
        if clave == self.actual:
            self.respuesta.blockSignals(True)
            self.respuesta.clear()
            self.respuesta.blockSignals(False)
            self.mensajes = self.cache.mensajes.get(clave, [])
            self._pintar_hilo(self.mensajes)
        self._botones()
        self.info.mostrar("Comentario añadido.", "ok")

    def enviar(self, forzar: bool = False) -> None:
        conv = self._conv_actual()
        texto = self.respuesta.toPlainText().strip()
        if conv is not None and texto and self._comentando() and not self._enviando:
            self._comentar(conv, texto)
            return
        rutas = self._adjuntos_actuales() if service.admite_adjuntos(conv) else []
        if conv is None or not (texto or rutas) or self._enviando:
            return
        if texto and self._traducir_activo(conv):
            # Primero la traducción (en segundo plano); luego se confirma viendo las dos.
            self._enviando = True
            self._botones()
            idioma = str(conv.extra.get("idioma") or "")
            run_in_thread(service.traducir_salida, texto, idioma,
                          on_ok=lambda t, k=conv.clave: self._confirmar_y_enviar(
                              k, t, texto, rutas, forzar),
                          on_error=lambda e, k=conv.clave: self._fallo_envio(k, e))
            return
        self._confirmar_y_enviar(conv.clave, texto, "", rutas, forzar)

    def _confirmar_y_enviar(self, clave: str, texto: str, original: str, rutas: list[str],
                            forzar: bool) -> None:
        """``texto`` = lo que recibirá el cliente; ``original`` = lo escrito en
        castellano si ``texto`` es su traducción. Sin diálogo de confirmación
        (decisión del usuario 07/11/2026): pulsar «Enviar» o Intro ya es la orden."""
        self._enviando = False
        conv = self.cache.conversacion(clave)
        if conv is None or clave != self.actual:
            self._botones()
            return
        self._enviando = True
        self._botones()
        self._por_registrar[clave] = original or texto      # en castellano
        run_in_thread(service.enviar, clave, texto, confirmado=True,
                      visto_hasta=self.visto_hasta, forzar=forzar, adjuntos=list(rutas),
                      original=original, cache=self.cache,
                      on_ok=lambda m, k=clave: self._enviado(k, m),
                      on_error=lambda e, k=clave: self._fallo_envio(k, e))

    def _enviado(self, clave: str, _mensaje: Mensaje) -> None:
        self._enviando = False
        self._registrar_sugerencia(clave)
        self.borradores.pop(clave, None)
        self.adjuntos.pop(clave, None)
        self.conversaciones = ordenar(self.cache.conversaciones)
        if clave == self.actual:
            self.respuesta.blockSignals(True)
            self.respuesta.clear()
            self.respuesta.blockSignals(False)
            self.mensajes = self.cache.mensajes.get(clave, [])
            self.visto_hasta = service.ultimo_id(self.mensajes)
            self._pintar_hilo(self.mensajes)
        self._pintar_lista()
        self._botones()
        self.info.mostrar("Mensaje enviado.", "ok")

    # --- Asistente de respuestas ------------------------------------------------
    def sugerir_respuesta(self) -> None:
        conv = self._conv_actual()
        if conv is None or not self.mensajes or self._sugiriendo:
            return
        if self.respuesta.toPlainText().strip() and not components.confirmar(
                self, "Sugerir respuesta", "¿Cambiar lo que has escrito por el borrador "
                "del asistente?"):
            return
        self._sugiriendo = True
        self._botones()
        run_in_thread(ia_sugerir.sugerir, conv, list(self.mensajes),
                      on_ok=lambda s, k=conv.clave: self._sugerida(k, s),
                      on_error=self._fallo_sugerir)

    def _sugerida(self, clave: str, sug: ia_sugerir.Sugerencia) -> None:
        self._sugiriendo = False
        self._botones()
        if clave != self.actual:
            return
        self._sugerencias[clave] = sug
        self.respuesta.setPlainText(sug.texto)
        self.respuesta.setFocus()
        if sug.pasar_a_persona:
            self.info.mostrar("El asistente cree que esto lo tiene que llevar una persona"
                              + (f": {sug.motivo}" if sug.motivo else "."), "aviso")
        else:
            parecidos = f" con {sug.ejemplos} respuestas parecidas" if sug.ejemplos else ""
            self.info.mostrar(f"Borrador del asistente{parecidos}. Revísalo antes de enviar.",
                              "info")

    def _fallo_sugerir(self, exc: BaseException) -> None:
        self._sugiriendo = False
        self._botones()
        self.info.mostrar(str(exc) if isinstance(exc, ia_sugerir.SugerirError)
                          else describir_error(exc), "error")

    def _registrar_sugerencia(self, clave: str) -> None:
        """Si se pidió un borrador, guarda qué se envió al final (para medir)."""
        enviado = self._por_registrar.pop(clave, "")
        sug = self._sugerencias.pop(clave, None)
        conv = self.cache.conversacion(clave)
        if sug is None or conv is None or not enviado:
            return
        try:
            ia_sugerir.registrar_envio(sug, conv, self.cache.mensajes.get(clave, []), enviado)
        except Exception:  # noqa: BLE001 — la medida nunca frena el chat
            pass

    def _fallo_envio(self, clave: str, exc: BaseException) -> None:
        self._enviando = False
        self._botones()
        if isinstance(exc, service.YaRespondidaError) and clave == self.actual:
            self.mensajes = self.cache.mensajes.get(clave, [])
            self._pintar_hilo(self.mensajes)
            if components.confirmar(self, "Ya han respondido",
                                    f"{exc}\n\n¿Enviar tu mensaje igualmente?"):
                self.visto_hasta = service.ultimo_id(self.mensajes)
                self.enviar(forzar=True)
            return
        texto = str(exc) if isinstance(exc, (service.ChatsError, ValueError)) else \
            describir_error(exc)
        self.info.mostrar(f"No se ha enviado: {texto}", "error")
