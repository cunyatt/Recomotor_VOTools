"""Pantalla «Chats» sin red: filtros, orden, borradores y que «Enviar» pide
confirmación y no envía si se dice que no."""

from datetime import datetime, timedelta, timezone

import pytest

from recomotor_conectors.chats import cache as ch
from recomotor_conectors.chats.modelo import ENTRANTE, SALIENTE, Conversacion, Mensaje
from vo_tools import edicion, modules
from vo_tools.chats import widget as w

T0 = datetime(2026, 11, 7, 10, 0, tzinfo=timezone.utc)


def _c(plat, id_, minutos, direccion, cliente="Cliente", texto="hola"):
    # WhatsApp: el cliente ha escrito hace poco (ventana de 24 h abierta).
    extra = ({"ultimo_entrante": datetime.now(timezone.utc).isoformat()}
             if plat == "respondio" else {})
    return Conversacion(plat, id_, cliente, referencia="+34600", fecha_ultimo=T0 + timedelta(
        minutes=minutos), ultima_direccion=direccion, ultimo_texto=texto,
        url_portal="https://example.invalid/x", extra=extra)


CONVS = [_c("ebay", "1", 1, SALIENTE, "Hans"), _c("respondio", "2", 2, ENTRANTE, "Ana"),
         _c("respondio", "3", 3, SALIENTE, "Pau", "envío"), _c("ebay", "4", 0, ENTRANTE, "Jo")]


def test_filtrar_por_plataforma_estado_y_texto():
    # Las respondidas («1» de eBay, «3» de WhatsApp) no salen salvo la abierta.
    assert [c.id_externo for c in w.filtrar(CONVS, w.TODAS, w.TODAS)] == ["2", "4"]
    assert [c.id_externo for c in w.filtrar(CONVS, "eBay", w.TODAS)] == ["4"]
    assert [c.id_externo for c in w.filtrar(CONVS, w.TODAS, w.PENDIENTES)] == ["2", "4"]
    assert [c.id_externo for c in w.filtrar(CONVS, "WhatsApp", w.RESPONDIDAS,
                                            mantener="respondio:3")] == ["3"]
    assert [c.id_externo for c in w.filtrar(CONVS, w.TODAS, w.TODAS, "ENVÍO",
                                            mantener="respondio:3")] == ["3"]


def test_ebay_respondida_desaparece_salvo_la_abierta():
    assert [c.id_externo for c in w.filtrar(CONVS, "eBay", w.TODAS, mantener="ebay:1")] == [
        "4", "1"]
    # WhatsApp también (usuario 08/11/2026): respondida = fuera, salvo la abierta.
    assert w.oculta(CONVS[0]) and w.oculta(CONVS[2])
    assert not w.oculta(CONVS[2], mantener="respondio:3")


@pytest.fixture(autouse=True)
def _medios_en_tmp(monkeypatch, tmp_path):
    from recomotor_conectors.chats import medios, traduccion
    monkeypatch.setattr(medios, "appdata_dir", lambda: tmp_path)
    monkeypatch.setattr(traduccion, "appdata_dir", lambda: tmp_path)   # sin clave de DeepL
    from recomotor_conectors.correo import gmail
    monkeypatch.setattr(gmail, "appdata_dir", lambda: tmp_path)   # sin Google real


def test_html_de_adjuntos(tmp_path):
    from recomotor_conectors.chats.modelo import Adjunto
    foto = tmp_path / "f.jpg"
    foto.write_bytes(b"x")
    m = Mensaje("1", ENTRANTE, "", T0, adjuntos=[
        Adjunto("imagen", "https://cdn/f", local=str(foto)), Adjunto("imagen", "https://cdn/g"),
        Adjunto("video", "https://cdn/v.mp4"), Adjunto("audio", "https://cdn/a.ogg"),
        Adjunto("archivo", "https://cdn/x.pdf", "factura <1>.pdf")])
    html = w.html_hilo([m])
    assert "<img src='file:///" in html and "href='https://cdn/f'" in html   # miniatura + clic
    assert "Ver imagen" in html                                              # sin descargar
    assert "Reproducir vídeo" in html and "Escuchar audio" in html
    assert "factura &lt;1&gt;.pdf" in html


def test_botones_de_gestion_solo_en_whatsapp(pantalla, monkeypatch):
    monkeypatch.setattr(w, "run_in_thread", lambda *a, **k: None)
    pantalla.tabla.selectRow(0)                     # respondio:2
    assert not pantalla.caja_asignar.isHidden() and pantalla.btn_cerrar.isEnabled()
    pantalla.tabla.selectRow(1)                     # ebay:4
    assert pantalla.caja_asignar.isHidden() and pantalla.btn_cerrar.isHidden()


def test_adjuntar_imagenes_solo_en_ebay_y_se_envian(pantalla, monkeypatch, tmp_path):
    llamadas = []
    monkeypatch.setattr(w, "run_in_thread", lambda *a, **k: llamadas.append((a[0].__name__, k)))
    pantalla.tabla.selectRow(0)                                  # WhatsApp sin Drive
    assert not pantalla.btn_adjuntar.isHidden() and not pantalla.btn_adjuntar.isEnabled()
    assert "Drive" in pantalla.btn_adjuntar.toolTip()
    pantalla.tabla.selectRow(1)                                  # ebay:4
    assert not pantalla.btn_adjuntar.isHidden()
    rutas = [str(tmp_path / f"{i}.jpg") for i in range(7)]
    monkeypatch.setattr(w.QFileDialog, "getOpenFileNames", lambda *a, **k: (rutas, ""))
    pantalla.elegir_adjuntos()
    assert pantalla.adjuntos["ebay:4"] == rutas[:5]               # máximo 5
    assert "5 archivo(s)" in pantalla.lbl_adjuntos.text()
    pantalla._hilo_cargado("ebay:4", (None, [Mensaje("m1", ENTRANTE, "Hola", T0)]))
    pantalla.respuesta.setPlainText("Te mando fotos")
    monkeypatch.setattr(w.components, "confirmar", lambda *a: True)
    pantalla.enviar()
    nombre, kwargs = llamadas[-1]
    assert nombre == "enviar" and kwargs["adjuntos"] == rutas[:5]
    pantalla.quitar_adjuntos()
    assert "ebay:4" not in pantalla.adjuntos and pantalla.lbl_adjuntos.isHidden()
    # Solo imágenes, sin texto: también se puede enviar.
    pantalla._enviando = False
    pantalla.respuesta.clear()
    assert not pantalla.btn_enviar.isEnabled()
    pantalla.elegir_adjuntos()
    assert pantalla.btn_enviar.isEnabled()
    pantalla.enviar()
    nombre, kwargs = llamadas[-1]
    assert nombre == "enviar" and kwargs["adjuntos"] == rutas[:5]


def test_cerrar_pide_confirmacion(pantalla, monkeypatch):
    llamadas = []
    monkeypatch.setattr(w, "run_in_thread", lambda *a, **k: llamadas.append(a[0].__name__))
    pantalla.tabla.selectRow(0)
    monkeypatch.setattr(w.components, "confirmar", lambda *a: False)
    pantalla.cerrar_conversacion()
    assert "cerrar" not in llamadas
    monkeypatch.setattr(w.components, "confirmar", lambda *a: True)
    pantalla.cerrar_conversacion()
    assert llamadas[-1] == "cerrar"


def test_fila_y_html_escapan():
    datos, tono = w.fila(_c("ebay", "1", 0, ENTRANTE, texto="a" * 100))
    assert datos[0] == "eBay" and datos[4] == "Pendiente" and tono == "aviso"
    assert datos[2].endswith("…") and len(datos[2]) == 70
    html = w.html_hilo([Mensaje("1", ENTRANTE, "<b>hola</b>\nadiós", T0)])
    assert "&lt;b&gt;" in html and "<br>" in html


def test_modulo_registrado_y_en_el_instalador():
    m = modules.buscar("chats")
    assert m.migrado and m.icon_name == "mensaje"
    assert "chats" not in edicion.MODULOS_FUERA_DEL_INSTALADOR


def _ajustes(tmp_path, **valores):
    from PySide6.QtCore import QSettings
    a = QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat)
    for k, v in valores.items():
        a.setValue(f"chats/{k}", v)
    return a


@pytest.fixture
def pantalla(qapp, tmp_path):
    import copy
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones(copy.deepcopy(CONVS))   # cada prueba, sus propias copias
    p = w.ChatsWidget(cache=cache, auto=False,
                      ajustes=_ajustes(tmp_path, orden_v2=w.ORDEN_PENDIENTES,
                                       equipo=w.EQUIPO_TODOS))
    yield p
    p.close()


def _conv_equipo(id_, minutos, direccion, equipo="", asignado="", plat="respondio"):
    c = _c(plat, id_, minutos, direccion)
    c.extra = {k: v for k, v in (("equipo", equipo), ("asignado", asignado)) if v}
    return c


def test_orden_por_ultimo_mensaje_en_los_dos_sentidos():
    ids = lambda o: [c.id_externo for c in w.filtrar(CONVS, w.TODAS, w.TODAS, orden=o,
                                                     mantener="ebay:1")]
    assert ids(w.ORDEN_RECIENTES) == ["2", "1", "4"]
    assert ids(w.ORDEN_ANTIGUOS) == ["4", "1", "2"]
    assert ids(w.ORDEN_PENDIENTES) == ["2", "4", "1"]


def test_filtro_de_equipo_solo_afecta_a_whatsapp():
    convs = [_conv_equipo("1", 0, ENTRANTE, "Atención Cliente VO", "Gerard"),
             _conv_equipo("2", 1, ENTRANTE, "Recambios", "Pau"),
             _conv_equipo("3", 2, ENTRANTE),                      # sin asignar
             _conv_equipo("4", 3, ENTRANTE, plat="ebay")]         # eBay: sin equipos
    ids = lambda e: sorted(c.id_externo for c in w.filtrar(convs, w.TODAS, w.TODAS, equipo=e))
    assert ids(w.EQUIPO_TODOS) == ["1", "2", "3", "4"]
    assert ids("Atención Cliente VO") == ["1", "4"]
    assert ids(w.SIN_ASIGNAR) == ["3", "4"]
    assert w.equipos(convs) == ["Atención Cliente VO", "Recambios"]


def test_equipo_y_orden_se_recuerdan(qapp, tmp_path):
    convs = [_conv_equipo("1", 0, ENTRANTE, "Recambios", "Pau"),
             _conv_equipo("2", 1, ENTRANTE, "Logistica", "Ana")]
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones(convs)
    ajustes = _ajustes(tmp_path)
    p = w.ChatsWidget(cache=cache, auto=False, ajustes=ajustes)
    assert p.f_orden.currentText() == w.ORDEN_ANTIGUOS       # por defecto: viejo → nuevo
    assert p.f_equipo.currentText() == "Recambios"           # por defecto
    # Con «Todas» el equipo no cuenta (ni se ve); solo con «WhatsApp».
    assert p.tabla.rowCount() == 2 and p.f_equipo.isHidden()
    p.f_plataforma.setCurrentText(w.nombre_plataforma("respondio"))
    assert p.tabla.rowCount() == 1 and not p.f_equipo.isHidden()
    p.f_orden.setCurrentText(w.ORDEN_RECIENTES)
    p.close()
    otra = w.ChatsWidget(cache=cache, auto=False, ajustes=ajustes)
    assert otra.f_equipo.currentText() == "Recambios"
    assert otra.f_orden.currentText() == w.ORDEN_RECIENTES
    otra.close()


def test_pantalla_pinta_pendientes_primero_y_resumen(pantalla):
    assert pantalla.tabla.rowCount() == 2            # las respondidas no salen
    assert pantalla.tabla.clave_de_fila(0) == "respondio:2"
    assert pantalla.resumen.text() == "2 pendiente(s) · 2 en total"
    pantalla.f_estado.setCurrentText(w.PENDIENTES)
    assert pantalla.tabla.rowCount() == 2
    assert not pantalla.timer.isActive()


def test_borrador_por_conversacion_y_enviar_sin_confirmacion(pantalla, monkeypatch):
    llamadas = []
    monkeypatch.setattr(w, "run_in_thread", lambda *a, **k: llamadas.append(a[0].__name__))
    pantalla.tabla.selectRow(0)
    # WhatsApp: también los agentes, para el desplegable «Asignado a» (una sola vez).
    assert pantalla.actual == "respondio:2" and sorted(llamadas) == ["agentes", "cargar_hilo"]
    pantalla.respuesta.setPlainText("borrador para Ana")
    pantalla.tabla.selectRow(1)
    assert pantalla.respuesta.toPlainText() == ""
    pantalla.tabla.selectRow(0)
    assert pantalla.respuesta.toPlainText() == "borrador para Ana"
    # Sin hilo cargado no se puede enviar.
    assert not pantalla.btn_enviar.isEnabled()
    pantalla._hilo_cargado("respondio:2", (None, [Mensaje("m1", ENTRANTE, "Hola", T0)]))
    assert pantalla.btn_enviar.isEnabled() and pantalla.visto_hasta == "m1"
    # Sin diálogo (decisión del usuario 07/11/2026): Intro envía directamente.
    def nunca(*_a):
        raise AssertionError("no debe pedir confirmación")
    monkeypatch.setattr(w.components, "confirmar", nunca)
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    salto = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    pantalla.respuesta.keyPressEvent(salto)              # Mayús+Intro: salto de línea
    assert chr(10) in pantalla.respuesta.toPlainText() and "enviar" not in llamadas
    intro = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    pantalla.respuesta.keyPressEvent(intro)              # Intro: envía
    assert llamadas[-1] == "enviar" and not pantalla.btn_enviar.isEnabled()


def test_ebay_respondida_se_va_al_cambiar_de_conversacion(pantalla, monkeypatch):
    monkeypatch.setattr(w, "run_in_thread", lambda *a, **k: None)
    pantalla.tabla.selectRow(1)                      # ebay:4, pendiente
    assert pantalla.actual == "ebay:4"
    pantalla.cache.conversacion("ebay:4").ultima_direccion = SALIENTE   # respondida
    pantalla.conversaciones = list(pantalla.cache.conversaciones)
    pantalla._pintar_lista()
    assert "ebay:4" in [c.clave for c in pantalla.visibles]   # abierta: se queda
    pantalla.tabla.selectRow(0)
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert "ebay:4" not in [c.clave for c in pantalla.visibles]


def test_whatsapp_web_se_crea_solo_al_abrir_su_pestana(pantalla, monkeypatch):
    import vo_tools.chats.whatsapp_web as ww
    from PySide6.QtWidgets import QLabel

    creados = []

    class Falso(QLabel):
        def __init__(self):
            super().__init__("falso")
            creados.append(self)

    monkeypatch.setattr(ww, "WhatsAppWeb", Falso)
    assert pantalla.whatsapp_web is None
    pantalla.pestanas.setCurrentIndex(1)
    assert len(creados) == 1 and pantalla.pestanas.widget(1) is creados[0]
    assert pantalla.pestanas.currentIndex() == 1
    pantalla.pestanas.setCurrentIndex(0)
    pantalla.pestanas.setCurrentIndex(1)
    assert len(creados) == 1


def test_html_comentario_con_menciones():
    from recomotor_conectors.chats.modelo import COMENTARIO
    m = Mensaje("c-1", COMENTARIO, "Mira <esto> {{@user.7}} y {{@user.9}}", T0, autor="Ana")
    html = w.html_hilo([m], {"7": "Gerard Palau"})
    assert "Comentario interno" in html and "@Gerard Palau" in html and "@usuario" in html
    assert "&lt;esto&gt;" in html and "{{@user" not in html


def test_modo_comentario_y_menciones(pantalla, monkeypatch):
    """Como respond.io (07/11/2026): «Añadir comentario» bajo la caja y «@» con la
    lista de agentes; al elegir, @Nombre → {{@user.ID}} al enviar."""
    llamadas = []
    monkeypatch.setattr(w, "run_in_thread",
                        lambda f, *a, **k: llamadas.append((f.__name__, a, k)))
    pantalla.tabla.selectRow(0)                                   # WhatsApp
    pantalla._hilo_cargado("respondio:2", (None, [Mensaje("m1", ENTRANTE, "Hola", T0)]))
    assert not pantalla.chk_comentario.isHidden()
    assert pantalla.chk_comentario.text() == "📝 Añadir comentario"
    pantalla._agentes_cargados([("7", "Gerard Palau", "Recambios"), ("8", "Ana Puig", "")])
    pantalla.chk_comentario.setChecked(True)
    assert pantalla.btn_enviar.text() == "Comentar"
    assert pantalla.chk_comentario.text() == "✕ Salir del comentario"
    assert pantalla.respuesta.menciones_activas and "@" in pantalla.respuesta.placeholderText()
    assert pantalla.chk_traducir.isHidden() and pantalla.btn_adjuntar.isHidden()
    caja = pantalla.respuesta
    caja.setPlainText("Mira esto @Ger")
    cursor = caja.textCursor()
    cursor.movePosition(cursor.MoveOperation.End)
    caja.setTextCursor(cursor)
    assert caja._prefijo_mencion() == "Ger"
    caja._insertar_mencion("Gerard Palau")                       # elegido en el desplegable
    assert caja.toPlainText() == "Mira esto @Gerard Palau "
    assert pantalla.menciones["respondio:2"] == {"@Gerard Palau": "7"}
    pantalla.enviar()
    nombre, args, _k = llamadas[-1]
    assert nombre == "comentar" and args == ("respondio:2", "Mira esto {{@user.7}}")
    # Salir del modo comentario: vuelve a «Enviar».
    pantalla._enviando = False
    pantalla.chk_comentario.setChecked(False)
    assert pantalla.btn_enviar.text() == "Enviar" and not caja.menciones_activas
    # eBay no tiene comentarios.
    pantalla.tabla.selectRow(1)
    assert pantalla.chk_comentario.isHidden() and pantalla.btn_enviar.text() == "Enviar"


def test_telefono_se_copia_y_el_nombre_abre_vo(pantalla, monkeypatch):
    monkeypatch.setattr(w, "run_in_thread", lambda *a, **k: None)
    conv = pantalla.cache.conversacion("respondio:2")
    conv.referencia = "+34680873140"
    pantalla.tabla.selectRow(0)
    assert "href='vo:'" in pantalla.titulo.text() and "href='tel:'" in pantalla.detalle.text()
    pantalla._enlace_cabecera("tel:")
    from PySide6.QtWidgets import QApplication
    assert QApplication.clipboard().text() == "+34680873140"
    # El nombre abre la pestaña «Presupuestos» y busca el teléfono (sin +34).
    import vo_tools.chats.presupuestos as vp_w
    from PySide6.QtWidgets import QLabel

    buscados = []

    class PresFalso(QLabel):
        def __init__(self):
            super().__init__("p")

        def buscar(self, texto, cliente="", clave="", correo=""):
            buscados.append((texto, clave))

    monkeypatch.setattr(vp_w, "PresupuestosWidget", PresFalso)
    pantalla._enlace_cabecera("vo:")
    assert pantalla.pestanas.currentIndex() == 2
    assert isinstance(pantalla.pestanas.widget(2), PresFalso)
    assert buscados[-1] == ("680873140", "respondio:2")
    assert not hasattr(w, "webbrowser")                 # Chats ya no abre webs
    # eBay: sin teléfono, sin enlaces.
    pantalla.tabla.selectRow(1)
    assert "href=" not in pantalla.titulo.text()


def test_telefono_en_formato_de_vo():
    assert w.telefono_vo("+34 680 87 31 40") == "680873140"
    assert w.telefono_vo("+351913329932") == "+351913329932"
    assert w.telefono_vo("351913329932") == "+351913329932"
    c = Conversacion("respondio", "1", "Ana", referencia="ana@x.com")
    assert w.telefono_de(c) == "" and w.telefono_de(None) == ""



def test_ecooparts_fotos_del_erp_se_adjuntan(qapp, tmp_path, monkeypatch):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    anuncio = _c("ecooparts", "9", 5, ENTRANTE, "Marc")
    anuncio.referencia = "1044107 - Modulo electronico OPEL"
    pedido = _c("ecooparts", "8", 1, ENTRANTE, "Luis")
    pedido.referencia = "EP11965062659"
    cache.poner_conversaciones([anuncio, pedido])
    p = w.ChatsWidget(cache=cache, auto=False, ajustes=_ajustes(
        tmp_path, orden_v2=w.ORDEN_PENDIENTES, equipo=w.EQUIPO_TODOS))
    llamadas = []
    monkeypatch.setattr(w, "run_in_thread", lambda f, *a, **k: llamadas.append((f.__name__, a, k)))
    p.tabla.selectRow(0)                                             # el anuncio (más nuevo)
    assert p._conv_actual().id_externo == "9"
    assert not p.btn_fotos_erp.isHidden() and p.btn_fotos_erp.isEnabled()
    assert not p.btn_adjuntar.isHidden() and p.btn_adjuntar.isEnabled()
    p.adjuntar_fotos_erp()
    nombre, args, kwargs = llamadas[-1]
    assert nombre == "fotos_erp" and args == ("1044107",)
    fotos = [str(tmp_path / f"1044107_{i}.jpg") for i in (1, 2, 3)]
    kwargs["on_ok"](fotos)
    assert p.adjuntos["ecooparts:9"] == fotos and "3 archivo(s)" in p.lbl_adjuntos.text()
    p.tabla.selectRow(1)                                             # «EP…» = pedido
    assert p.btn_fotos_erp.isHidden()
    p.close()


def test_ecooparts_como_ebay_y_archivar(qapp, tmp_path, monkeypatch):
    respondida = _c("ecooparts", "7", 2, SALIENTE, "Eva")
    pendiente = _c("ecooparts", "6", 1, ENTRANTE, "Luis")
    pendiente.referencia = "EP11965062659"
    assert w.oculta(respondida) and not w.oculta(pendiente)
    assert w.busqueda_vo(pendiente) == "EP11965062659" and w.busqueda_vo(respondida) == ""
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([respondida, pendiente])
    p = w.ChatsWidget(cache=cache, auto=False, ajustes=_ajustes(
        tmp_path, orden_v2=w.ORDEN_PENDIENTES, equipo=w.EQUIPO_TODOS))
    assert p.tabla.rowCount() == 1                                   # la respondida no sale
    llamadas = []
    monkeypatch.setattr(w, "run_in_thread", lambda f, *a, **k: llamadas.append((f.__name__, a, k)))
    p.tabla.selectRow(0)
    assert p.btn_cerrar.text() == "Archivar" and not p.btn_cerrar.isHidden()
    assert p.caja_asignar.isHidden()
    monkeypatch.setattr(w.components, "confirmar", lambda *a: False)
    p.cerrar_conversacion()
    assert all(n != "cerrar" for n, *_ in llamadas)                  # dijo que no
    monkeypatch.setattr(w.components, "confirmar", lambda *a: True)
    p.cerrar_conversacion()
    assert llamadas[-1][0] == "cerrar" and llamadas[-1][1] == ("ecooparts:6",)
    p.close()


# --- eBay: factura por correo (08/11/2026) -----------------------------------------

def test_factura_ebay_por_correo_con_el_pdf_de_vo(monkeypatch):
    from vo_tools.chats import presupuestos as pr
    from recomotor_conectors.correo import gmail
    enviados = []

    class GmailFalso:
        def firma(self, cli):
            return "<b>Recomotor</b>"

        def enviar(self, cli, msg):
            enviados.append(msg)

    monkeypatch.setattr(gmail, "SesionGmail", GmailFalso)
    monkeypatch.setattr(pr, "_con_vo", lambda f, *a: ("VO-2628898.pdf", b"%PDF-1.4 x"))
    p = {"numero": "PVO-2635073", "es_venta": True,
         "_venta": {"codigo_pedido": "11-15317-90214"}}
    assert pr.enviar_factura_correo(p, " rechnung@trave-kontor.de ") == (
        "Factura VO-2628898 enviada a rechnung@trave-kontor.de.")
    msg = enviados[0]
    assert msg["To"] == "rechnung@trave-kontor.de"
    assert msg["Subject"] == "Factura VO-2628898 - pedido eBay 11-15317-90214"
    adjunto = next(msg.iter_attachments())
    assert adjunto.get_filename() == "VO-2628898.pdf"
    assert adjunto.get_content() == b"%PDF-1.4 x"
    assert "Please find attached invoice VO-2628898" in msg.get_body(("plain",)).get_content()
    with pytest.raises(ValueError, match="no parece"):
        pr.enviar_factura_correo(p, "rechnung@trave-kontor .de")
    assert len(enviados) == 1


def test_presupuestos_ebay_solo_factura_por_correo(qapp):
    from vo_tools.chats import presupuestos as pr
    w = pr.PresupuestosWidget()
    w.clave_conv = "ebay:redhornbull|198242281547"
    w._pintar([{"id": 1, "numero": "PVO-2635073", "es_venta": True, "piezas": [],
                "_venta": {"codigo_pedido": "11-15317-90214"}}])
    assert not w.btn_correo.isHidden() and w.btn_correo.isEnabled()
    assert w.btn_factura.isHidden() and w.btn_enviar.isHidden() and w.btn_pdf.isHidden()
    assert "11-15317-90214" in w.titulo.text()
    w.clave_conv = "respondio:1"
    w._botones()
    assert w.btn_correo.isHidden() and not w.btn_factura.isHidden()


def test_opisto_id_de_la_pieza_abre_su_ficha_del_erp_en_la_pestana_pieza(pantalla,
                                                                         monkeypatch):
    from vo_tools.chats import pieza as pz
    from vo_tools.chats import widget as wmod
    conv = Conversacion("opisto", "45796772", "Jean Dupont", referencia="ID 560557 · Cardán",
                        extra={"galaxy_id": "560557"})
    assert wmod.id_pieza_de(conv) == "560557"
    assert wmod.id_pieza_de(Conversacion("ebay", "a|1", "a")) == ""
    ficha = {"pieza": {"id_referencia_plataforma": 560557,
                       "nombre": "TRANSMISION DELANTERA DERECHA", "referencia": "MR110335",
                       "estado_id": 4, "ubicacion_string": "EST10 M05 A06 H01",
                       "precio_venta": "112.00", "pvp": "135.52", "tipo_pieza_id": 476,
                       "vehiculo": {"marca_string": "MITSUBISHI", "modelo_string": "GALLOPER",
                                    "version": "2.5 TD", "matricula": "X1", "km": 199802}},
             "fotos": [("https://s3/x.jpg", "")]}

    def sincrono(fn, *args, on_ok=None, on_error=None, **kw):
        on_ok(fn(*args))

    monkeypatch.setattr(pz, "run_in_thread", sincrono)
    monkeypatch.setattr(pz, "cargar", lambda i: ficha)
    w = pantalla
    monkeypatch.setattr(w, "_conv_actual", lambda: conv)
    w._pintar_cabecera(conv)
    assert "<a href='erp:'>ID 560557</a>" in w.detalle.text()
    w._enlace_cabecera("erp:")
    assert w.pestanas.currentIndex() == 3 and w.pieza.id_pieza == "560557"
    texto = w.pieza.ficha.toPlainText()
    for trozo in ("TRANSMISION DELANTERA DERECHA", "Almacenada", "MR110335",
                  "EST10 M05 A06 H01", "112,00 €", "135,52 €", "199.802 km", "Foto 1"):
        assert trozo in texto
    assert not hasattr(w, "btn_portal")                        # sin botones que abran webs
    assert [k for k, _ in pz.filas({"nombre": "x"})] == []      # lo vacío no sale


def test_francecasse_id_de_pieza_archivar_y_solo_pendientes(pantalla, monkeypatch):
    from vo_tools.chats import widget as wmod
    conv = Conversacion("francecasse", "33483", "Etienne A", referencia="ID 125365 · Consulta",
                        extra={"id_pieza": "125365"})
    assert wmod.id_pieza_de(conv) == "125365"
    assert wmod.nombre_plataforma("francecasse") == "FranceCasse"
    assert wmod.oculta(conv)                                     # respondida: fuera
    w = pantalla
    monkeypatch.setattr(w, "_conv_actual", lambda: conv)
    w._pintar_cabecera(conv)
    assert "<a href='erp:'>ID 125365</a>" in w.detalle.text()
    assert w.detalle.text().count("ID 125365") == 1                # sin repetir el ID
    w._botones()
    assert w.btn_cerrar.text() == "Archivar" and not w.btn_cerrar.isHidden()
    # Un archivo por mensaje (usuario 08/11/2026: «No puc adjuntar desde VOTools»).
    from vo_tools.chats import service as srv
    assert srv.admite_adjuntos(conv) and srv.max_adjuntos(conv) == 1
    assert not w.btn_adjuntar.isHidden() and w.btn_adjuntar.isEnabled()


def test_francecasse_respondida_sale_al_cambiar_y_dice_respondida(pantalla, monkeypatch):
    """Usuario 08/11/2026: con respuesta nuestra, desaparece al pasar a otra."""
    from datetime import datetime, timezone
    from recomotor_conectors.chats.modelo import ENTRANTE, SALIENTE, Mensaje
    from vo_tools.chats import service as srv
    t = datetime(2026, 11, 8, 14, 0, tzinfo=timezone.utc)
    a = Conversacion("francecasse", "1", "Ana", fecha_ultimo=t, ultima_direccion=ENTRANTE,
                     estado_plataforma="Sin leer")
    b = Conversacion("francecasse", "2", "Luc", fecha_ultimo=t, ultima_direccion=ENTRANTE,
                     estado_plataforma="Sin leer")
    srv._resumir(a, [Mensaje("fc-1", ENTRANTE, "hola", t),
                     Mensaje("fc-2", SALIENTE, "buenos días", t.replace(minute=5))])
    assert not a.pendiente and a.estado_plataforma == "Respondida"
    w = pantalla
    w.conversaciones = [a, b]
    w.actual = a.clave
    w._pintar_lista()
    assert {c.id_externo for c in w.visibles} == {"1", "2"}     # la abierta se queda
    w.actual = b.clave
    w._pintar_lista()
    assert [c.id_externo for c in w.visibles] == ["2"]          # al cambiar, fuera


def test_el_chat_abre_las_imagenes_en_el_visor_y_lo_demas_fuera(pantalla, monkeypatch, tmp_path):
    from recomotor_conectors.chats.modelo import ARCHIVO, ENTRANTE, IMAGEN, Adjunto, Mensaje
    from datetime import datetime, timezone
    from vo_tools.chats import widget as wmod
    from vo_tools.ui import visor as vs
    from tests.test_visor import _foto
    from PySide6.QtCore import QUrl
    abiertos, externos = [], []
    monkeypatch.setattr(vs, "mostrar_imagenes", lambda p, r, i, t: abiertos.append((r, i)))
    monkeypatch.setattr(wmod.QDesktopServices, "openUrl", externos.append)
    uno, dos = _foto(tmp_path, "1.png", 50, 50), _foto(tmp_path, "2.png", 50, 50)
    pantalla.mensajes = [Mensaje("1", ENTRANTE, "", datetime.now(timezone.utc), adjuntos=[
        Adjunto(IMAGEN, "https://x/1.jpg", "1.jpg", local=uno),
        Adjunto(IMAGEN, "https://x/2.jpg", "2.jpg", local=dos),
        Adjunto(ARCHIVO, "https://x/f.pdf", "f.pdf")])]
    pantalla._clic_hilo(QUrl("https://x/2.jpg"))
    assert abiertos == [([uno, dos], 1)]
    pantalla._clic_hilo(QUrl("https://x/f.pdf"))
    assert externos == [QUrl("https://x/f.pdf")]


def test_al_abrir_una_conversacion_se_ve_lo_ultimo(pantalla, monkeypatch):
    """Usuario 08/11/2026: abría arriba del todo; tiene que estar abajo del todo."""
    monkeypatch.setattr(w, "run_in_thread", lambda *a, **k: None)
    pantalla.resize(900, 500)
    pantalla.show()
    largos = [Mensaje(str(i), ENTRANTE if i % 2 else SALIENTE, f"mensaje {i} " * 30,
                      T0 + timedelta(minutes=i)) for i in range(60)]
    pantalla.cache.mensajes["respondio:2"] = largos
    fila = next(r for r in range(pantalla.tabla.rowCount())
                if pantalla.tabla.clave_de_fila(r) == "respondio:2")
    pantalla.tabla.selectRow(fila)
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    barra = pantalla.hilo.verticalScrollBar()
    assert barra.maximum() > 0 and barra.value() == barra.maximum()
    # Si quien atiende sube a leer, un repintado no le baja de golpe.
    barra.triggerAction(barra.SliderAction.SliderToMinimum)
    pantalla.al_cambiar_tema()
    QApplication.processEvents()
    assert barra.value() < barra.maximum()


def test_whatsapp_contestado_baja_al_final(qapp, tmp_path, monkeypatch):
    """Orden por defecto viejo → nuevo: al contestar, la conversación pasa abajo."""
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([_c("respondio", "1", 1, ENTRANTE, "Ana"),
                                _c("respondio", "2", 2, ENTRANTE, "Pau"),
                                _c("respondio", "3", 3, ENTRANTE, "Jo")])
    p = w.ChatsWidget(cache=cache, auto=False, ajustes=_ajustes(tmp_path, equipo=w.EQUIPO_TODOS))
    assert [p.tabla.clave_de_fila(r) for r in range(3)] == [
        "respondio:1", "respondio:2", "respondio:3"]
    conv = cache.conversacion("respondio:1")
    p.actual = "respondio:1"                          # se contesta la abierta
    conv.fecha_ultimo, conv.ultima_direccion = T0 + timedelta(hours=1), SALIENTE   # contestada
    p._enviado("respondio:1", Mensaje("x", SALIENTE, "ok", conv.fecha_ultimo))
    assert p.tabla.clave_de_fila(2) == "respondio:1"
    p.actual = "respondio:2"                          # al pasar a otra, desaparece
    p._pintar_lista()
    assert p.tabla.rowCount() == 2 and "respondio:1" not in [
        p.tabla.clave_de_fila(r) for r in range(2)]
    p.close()


def test_tres_columnas_acciones_en_el_panel_de_contexto(pantalla):
    """Propuesta B (usuario 08/11/2026): las acciones van en el panel de la derecha y
    bajo la caja solo queda lo de escribir. Antes iban todas en una fila y, con una
    oferta de eBay a la vista, la ventana pedía ~1750 px de ancho (ahora ~1250 px;
    medido a mano: en offscreen las letras no miden lo mismo que en Windows)."""
    p = pantalla
    assert p.caja_oferta.isHidden()                       # sin negociación, sin caja
    for b in (p.cmb_asignar, p.btn_cerrar, p.btn_aceptar_oferta, p.btn_rechazar_oferta,
              p.btn_contraoferta, p.btn_disponibilitat_rf, p.btn_fotos_erp):
        assert p.contexto.isAncestorOf(b)
    for b in (p.btn_enviar, p.btn_adjuntar, p.chk_comentario, p.chk_traducir):
        assert not p.contexto.isAncestorOf(b)
    assert p.contexto.isAncestorOf(p.detalle)
    # Lista estrecha: solo la columna del cliente, en dos líneas pintadas a mano.
    assert [c for c in range(p.tabla.columnCount()) if not p.tabla.isColumnHidden(c)] == [1]
    p._negociacion_id = "n1"
    p._botones()
    assert not p.caja_oferta.isHidden()


def test_asignar_con_desplegable_y_equipo_comercial(pantalla, monkeypatch):
    """Usuario 08/11/2026: «Asignado a» es un desplegable (antes «Asignar…» abría una
    ventana) y el equipo «Comercial» sale en el filtro aunque no tenga conversaciones."""
    llamadas = []
    monkeypatch.setattr(w, "run_in_thread", lambda f, *a, **k: llamadas.append((f.__name__, a)))
    p = pantalla
    p.tabla.selectRow(0)                                       # respondio:2, sin asignar
    p._agentes_cargados([("8", "Ana Puig", ""), ("9", "Joan", "Comercial"),
                         ("7", "Gerard Palau", "Recambios")])
    cmb = p.cmb_asignar
    textos = [cmb.itemText(i).strip() for i in range(cmb.count())]
    assert textos == ["Sin asignar", "Ana Puig", "Comercial", "Joan", "Recambios", "Gerard Palau"]
    assert not cmb.model().item(2).isEnabled()                 # cabecera de equipo
    assert "Comercial" in [p.f_equipo.itemText(i) for i in range(p.f_equipo.count())]

    monkeypatch.setattr(w.components, "confirmar", lambda *a: False)
    cmb.setCurrentIndex(3)
    cmb.activated.emit(3)                                      # Joan, pero dice que no
    assert all(n != "asignar" for n, _a in llamadas) and cmb.currentIndex() == 0

    monkeypatch.setattr(w.components, "confirmar", lambda *a: True)
    cmb.activated.emit(3)
    assert ("asignar", ("respondio:2", ("9", "Joan", "Comercial"))) in llamadas


def test_whatsapp_asignada_se_ve_aunque_este_respondida():
    """Como la bandeja de respond.io (usuario 09/11/2026)."""
    asignada = _c("respondio", "5", 5, SALIENTE, "Eva")
    asignada.extra["asignado"] = "Gerard Palau"
    sin_asignar = _c("respondio", "6", 6, SALIENTE, "Luis")
    assert not w.oculta(asignada) and w.oculta(sin_asignar)
    ebay = _c("ebay", "7", 7, SALIENTE, "Hans")
    ebay.extra["asignado"] = "X"
    assert w.oculta(ebay)                                           # solo WhatsApp
    datos, tono = w.fila(asignada)
    assert datos[2] == "↗ hola" and datos[5] == "Gerard Palau" and tono == "ok"
    assert w.fila(_c("respondio", "8", 8, ENTRANTE))[0][2] == "↙ hola"
    assert w.fila(ebay)[0][2] == "hola" and w.fila(ebay)[0][5] == ""
    assert w.nombre_corto("Marc Cuñat Llanes") == "Marc C." and w.nombre_corto("Ana") == "Ana"


def test_ventana_cerrada_avisa_y_envia_plantilla(pantalla, monkeypatch):
    llamadas = []
    monkeypatch.setattr(w, "run_in_thread",
                        lambda f, *a, **k: llamadas.append((f.__name__, a, k)))
    conv = pantalla.cache.conversacion("respondio:2")
    conv.extra["ultimo_entrante"] = (datetime.now(timezone.utc)
                                     - timedelta(hours=30)).isoformat()
    pantalla.tabla.selectRow(0)
    pantalla._hilo_cargado("respondio:2", (None, [Mensaje("m1", ENTRANTE, "Hola", T0)]))
    assert not pantalla.lbl_ventana.isHidden() and "24 h" in pantalla.lbl_ventana.text()
    assert pantalla.btn_enviar.text() == "Enviar plantilla"
    assert not pantalla.btn_adjuntar.isEnabled()
    pantalla.chk_comentario.setChecked(True)                        # comentar sí se puede
    assert pantalla.lbl_ventana.isHidden() and pantalla.btn_enviar.text() == "Comentar"
    pantalla.chk_comentario.setChecked(False)
    conv.extra["ultimo_entrante"] = datetime.now(timezone.utc).isoformat()
    pantalla._botones()
    assert pantalla.lbl_ventana.isHidden() and pantalla.btn_enviar.text() == "Enviar"
