"""Correos de pedidos cancelados de Ovoko y B-Parts (cuenta ventaonline).

Muestras reales (tests/fixtures/correo_*.eml, 09/10 y 03/11/2026):

- Ovoko, etiqueta «pedidos-ovoko-cancelacions»: de ``saas@ovoko.es``,
  asunto «Pedido cancelado ID 9801938», cuerpo «Pedido cancelado por el
  comprador #9801938» + nombre de la pieza (``p.category``). Todo correo
  de la etiqueta es una cancelación.
- B-Parts, etiqueta «pedidos-b-parts-faq's»: de ``logistics@b-parts.com``
  (Intercom), asunto «#3480216 Piloto trasero izquierdo - KIA …». En la
  etiqueta hay más preguntas: solo cuenta si el cuerpo dice «cancelación»
  (regla del usuario 04/11/2026). Se contesta en el mismo hilo, con copia a
  los demás destinatarios de Recomotor (comercial@).

- RecambioFácil, etiqueta «Pedidos Recambio Facil/Anul·lacions Pedidos»: de
  ``automat@recambiofacil.com``, asunto «<CLIENTE> ha solicitado anular un
  Pedido - 5040651», cuerpo con el motivo y una tabla «ud. / Referencia /
  <id pieza> - <NOMBRE>» (una fila por pieza). Todo correo es anulación.

El número es el ``codigo_pedido`` de la venta en VO y del pedido en Almacén
(comprobado con RF 5040651 → VO-2630595, plataforma 3).
"""

from __future__ import annotations

import email
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

from bs4 import BeautifulSoup

OVOKO = "ovoko"
BPARTS = "bparts"
RF = "rf"
NOMBRES = {OVOKO: "Ovoko", BPARTS: "B-Parts", RF: "RecambioFácil"}
ETIQUETAS = {OVOKO: "pedidos-ovoko-cancelacions", BPARTS: "pedidos-b-parts-faq's",
             RF: "pedidos-recambio-facil-anul·lacions-pedidos"}
NUESTRA_CUENTA = "ventaonline@recomotor.com"

_RE_OVOKO_ASUNTO = re.compile(r"Pedido cancelado ID\s*(\d+)", re.I)
_RE_OVOKO_CUERPO = re.compile(r"#\s*(\d{5,})")
# ovoko.fr (real 07/11/2026): asunto «Orden 10154639 fue cancelado», cuerpo
# «Orden ID 10154639 … RMT2788334 - Plage arrière couvre-bagages 68.64 EUR».
_RE_OVOKO_FR_ASUNTO = re.compile(r"Orden\s+(\d{5,})\s+fue\s+cancelad", re.I)
_RE_OVOKO_FR_CUERPO = re.compile(r"Orden\s+ID\s*(\d{5,})", re.I)
_RE_OVOKO_FR_PIEZA = re.compile(r"\b[A-Z]{2,}\d+\s+-\s+(.+?)\s+\d+(?:[.,]\d+)?\s*EUR")
_RE_BPARTS_ASUNTO = re.compile(r"^(?:\s*(?:re|rv|fwd?)\s*:\s*)*#\s*(\d+)\s*(.*)$", re.I)
_RE_RF_ASUNTO = re.compile(r"anular un Pedido\s*-\s*(\d+)", re.I)
_RE_RF_CUERPO = re.compile(r"siguiente pedido\s+(\d+)", re.I)
_RE_RF_MOTIVO = re.compile(r"por el siguiente motivo:\s*(.+?)\s*PEDIDO ANULADO", re.I | re.S)
_RE_RF_PIEZA = re.compile(r"^\s*(\S+)\s*-\s*(.+)$")

TEXTO_CANCELADO = ("Buenos días,\n\nPedido cancelado, en breve subimos la nota de crédito "
                   "a la plataforma.\n\nUn saludo")
# Preguntas de B-Parts «¿está listo para ser recogido?» (textos del usuario 04/11/2026).
TEXTO_PENDIENTE_RECOGIDA = ("Buenos días,\n\nEl pedido está preparado y pendiente de recogida. "
                            "En cuanto lo recoja el transportista subiremos el manifiesto a la "
                            "plataforma.\n\nUn saludo")
TEXTO_PREPARANDO = ("Buenos días,\n\nEstamos preparando el pedido. En cuanto lo recoja el "
                    "transportista subiremos el manifiesto a la plataforma.\n\nUn saludo")
TEXTO_RECOGIDO = ("Buenos días,\n\nEl pedido ya ha sido recogido y el manifiesto está subido a "
                  "la plataforma.\n\nUn saludo")
TEXTO_YA_RECOGIDO = ("Buenos días,\n\nNo es posible anular el pedido porque ya ha sido "
                     "recogido de nuestras instalaciones.\n\nUn saludo")


@dataclass
class CorreoCancelacion:
    plataforma: str
    pedido: str                   # "" si no se ha podido leer
    asunto: str
    fecha: datetime | None
    remitente: str
    pieza: str = ""
    motivo: str = ""
    piezas_rf: list[tuple[str, str]] = field(default_factory=list)  # (id pieza, nombre)
    es_cancelacion: bool = True
    es_consulta_recogida: bool = False   # B-Parts: «¿está listo para ser recogido?»
    gmail_id: str = ""
    thread_id: str = ""
    fecha_interna: int = 0        # internalDate de Gmail (ms): para ver si ya contestamos
    message_id: str = ""          # cabecera Message-ID (para responder en el hilo)
    referencias: str = ""
    responder_a: str = ""
    copia: list[str] = field(default_factory=list)

    @property
    def nombre_plataforma(self) -> str:
        return NOMBRES.get(self.plataforma, self.plataforma)


def leer_mensaje(raw: bytes) -> EmailMessage:
    return email.message_from_bytes(raw, policy=policy.default)


def _sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto)
                   if not unicodedata.combining(c)).lower()


def _texto(msg: EmailMessage) -> str:
    parte = msg.get_body(("plain",))
    if parte is not None:
        return parte.get_content()
    parte = msg.get_body(("html",))
    return BeautifulSoup(parte.get_content(), "html.parser").get_text(" ") if parte else ""


def _html(msg: EmailMessage) -> str:
    parte = msg.get_body(("html",))
    return parte.get_content() if parte is not None else ""


def menciona_cancelacion(texto: str) -> bool:
    return "cancelacion" in _sin_acentos(texto)


def menciona_recogida(texto: str) -> bool:
    t = _sin_acentos(texto)
    return "recogido" in t or "recogida" in t


def _fecha(msg: EmailMessage) -> datetime | None:
    try:
        return parsedate_to_datetime(str(msg["Date"]))
    except (TypeError, ValueError):
        return None


def _direcciones(*cabeceras) -> list[str]:
    return [d.lower() for _, d in getaddresses([str(c) for c in cabeceras if c]) if d]


def analizar(plataforma: str, raw: bytes, *, gmail_id: str = "",
             thread_id: str = "") -> CorreoCancelacion:
    msg = leer_mensaje(raw)
    asunto = " ".join(str(msg["Subject"] or "").split())
    remitente = parseaddr(str(msg["From"] or ""))[1].lower()
    c = CorreoCancelacion(
        plataforma=plataforma, pedido="", asunto=asunto, fecha=_fecha(msg),
        remitente=remitente, gmail_id=gmail_id, thread_id=thread_id,
        message_id=str(msg["Message-ID"] or "").strip(),
        referencias=" ".join(str(msg["References"] or "").split()),
        responder_a=(parseaddr(str(msg["Reply-To"] or ""))[1] or remitente).lower())
    c.copia = [d for d in _direcciones(msg["To"], msg["Cc"])
               if d != NUESTRA_CUENTA and d != c.responder_a]
    if plataforma == OVOKO:
        texto = " ".join(_texto(msg).split())
        m = (_RE_OVOKO_ASUNTO.search(asunto) or _RE_OVOKO_FR_ASUNTO.search(asunto)
             or _RE_OVOKO_CUERPO.search(texto) or _RE_OVOKO_FR_CUERPO.search(texto))
        c.pedido = m.group(1) if m else ""
        categoria = BeautifulSoup(_html(msg), "html.parser").select_one("p.category")
        if categoria:
            c.pieza = categoria.get_text(strip=True)
        else:
            m = _RE_OVOKO_FR_PIEZA.search(texto)
            c.pieza = m.group(1).strip() if m else ""
    elif plataforma == BPARTS:
        m = _RE_BPARTS_ASUNTO.match(asunto)
        if m:
            c.pedido, c.pieza = m.group(1), m.group(2).strip()
        else:  # también llega como «B-Parts - Order #3391509» (real, 04/11/2026)
            m = _RE_OVOKO_CUERPO.search(asunto)
            c.pedido = m.group(1) if m else ""
        texto = _texto(msg)
        c.es_cancelacion = menciona_cancelacion(texto)
        c.es_consulta_recogida = not c.es_cancelacion and menciona_recogida(texto)
    elif plataforma == RF:
        html = BeautifulSoup(_html(msg), "html.parser")
        texto = " ".join(html.get_text(" ").split()) or " ".join(_texto(msg).split())
        m = _RE_RF_ASUNTO.search(asunto) or _RE_RF_CUERPO.search(texto)
        c.pedido = m.group(1) if m else ""
        m = _RE_RF_MOTIVO.search(texto)
        c.motivo = m.group(1).strip() if m else ""
        for tr in html.find_all("tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td", recursive=False)]
            if len(tds) == 3 and tds[0].isdigit():
                m = _RE_RF_PIEZA.match(tds[2])
                if m:
                    c.piezas_rf.append((m.group(1), m.group(2).strip()))
        c.pieza = " · ".join(n for _, n in c.piezas_rf)
    else:
        raise ValueError(f"Plataforma desconocida: {plataforma}")
    if remitente == NUESTRA_CUENTA:  # nuestra propia respuesta dentro de la etiqueta
        c.es_cancelacion = c.es_consulta_recogida = False
    return c


def respuesta(original: CorreoCancelacion, texto: str, firma_html: str = "") -> EmailMessage:
    """Respuesta en el mismo hilo (Re: asunto, In-Reply-To/References)."""
    msg = EmailMessage()
    msg["From"] = NUESTRA_CUENTA
    msg["To"] = original.responder_a
    if original.copia:
        msg["Cc"] = ", ".join(original.copia)
    asunto = original.asunto
    msg["Subject"] = asunto if asunto.lower().startswith("re:") else f"Re: {asunto}"
    if original.message_id:
        msg["In-Reply-To"] = original.message_id
        msg["References"] = " ".join(x for x in (original.referencias, original.message_id) if x)
    msg.set_content(texto)
    html = "<br>".join(_escapar(linea) for linea in texto.split("\n"))
    if firma_html:
        html += "<br><br>" + firma_html
    msg.add_alternative(f'<div dir="ltr">{html}</div>', subtype="html")
    return msg


# --- Ovoko / RF: el pedido ya se lo llevó la agencia (decisión del usuario 04/11/2026) ---
# A estas plataformas no se les contesta en el hilo (sus correos son
# automáticos): se les escribe un correo nuevo a su dirección de contacto.
CONTACTO = {OVOKO: "help@rrr.lt", RF: "transporte@recambiofacil.com"}


def asunto_informacion(pedido: str) -> str:
    return f"Información sobre el pedido {pedido}"


def texto_informacion_recogido(pedido: str) -> str:
    return (f"Buenos días,\n\nNo es posible cancelar el pedido {pedido} porque la agencia de "
            f"transporte ya lo ha recogido de nuestras instalaciones.\n\nUn saludo")


def mensaje_nuevo(destino: str, asunto: str, texto: str, firma_html: str = "") -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = NUESTRA_CUENTA
    msg["To"] = destino
    msg["Subject"] = asunto
    msg.set_content(texto)
    html = "<br>".join(_escapar(linea) for linea in texto.split("\n"))
    if firma_html:
        html += "<br><br>" + firma_html
    msg.add_alternative(f'<div dir="ltr">{html}</div>', subtype="html")
    return msg


def _escapar(texto: str) -> str:
    return texto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
