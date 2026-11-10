"""Presupuestos de VO del cliente (sin red): mensaje predefinido idéntico al de VO,
garantías y la pestaña de Chats."""

from src.crm import vo_presupuestos as vp

P = {"id": 80180, "numero": "PVO-2627869", "fecha": "2026-08-14", "total": 85.2,
     "total_envio": 2, "total_iva": 105.51, "expirado": 0, "es_venta": False,
     "checkout_id": "UFZPLTI2Mjc4Njk=",
     "piezas": [{"nombre": "intercooler BMW X5 (E70)", "tipo_garantia_id": 4,
                 "id_referencia_plataforma": 331342}]}

# Texto que copió VO de verdad (07/11/2026) al pulsar el número del presupuesto.
REAL = ("El presupuesto *PVO-2627869*, tiene un precio de 85.2€  + 2.00€ de transporte + IVA "
        "= *105.51€ en TOTAL*. Para ver los detalles del presupuesto *y para realizar el "
        "pedido*, entra en el siguiente enlace: https://checkout.ventaonline.recomotor.com/"
        "checkout/UFZPLTI2Mjc4Njk=. Por favor, no olvides revisar las condiciones antes de "
        "hacer la compra. La pieza intercooler BMW X5 (E70), tiene una garantía de 2 años. "
        "Le ha atendido *Marc*.")


def test_mensaje_identico_al_de_vo():
    assert vp.mensaje_predefinido(P, "marc") == REAL


def test_garantias_como_la_web():
    uno = [{"nombre": "A", "tipo_garantia_id": 3}]
    assert vp.texto_garantia(uno) == "La pieza A, tiene una garantía de 1 año"
    dos = uno + [{"nombre": "B", "tipo_garantia_id": 4}, {"nombre": "C", "tipo_garantia_id": 1}]
    assert vp.texto_garantia(dos) == "Las piezas A, B, tienen una garantía de 1 y 2 años."
    assert vp.texto_garantia([{"nombre": "Centralita", "tipo_garantia_id": 1}]) == vp.SIN_GARANTIA


def test_urls_estado_y_numeros():
    assert vp.url_presupuesto(P) == "https://ventaonline.recomotor.com/presupuesto/80180"
    assert vp.url_checkout(P).endswith("/checkout/UFZPLTI2Mjc4Njk=")
    assert vp.url_checkout({}) == ""
    assert vp.estado(P) == "Activo" and vp.estado({"expirado": 1}) == "Caducado"
    assert vp.estado({"es_venta": True, "expirado": 1}) == "Venta"
    assert vp.numero_js(85.2) == "85.2" and vp.numero_js(85.0) == "85"


def test_pestana_presupuestos(qapp, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from vo_tools.chats import presupuestos as pw
    llamadas = []
    monkeypatch.setattr(pw, "run_in_thread", lambda f, *a, **k: llamadas.append((f.__name__, a)))
    monkeypatch.setattr(pw, "usuario_vo", lambda: "marc")
    w = pw.PresupuestosWidget()
    w.buscar("680873140", "Marc")
    assert llamadas[-1] == ("buscar", ("680873140",))
    w._pintar([P, {**P, "id": 1, "numero": "PVO-1", "expirado": 1, "checkout_id": ""}])
    assert w.tabla.rowCount() == 2 and w.seleccionado()["id"] == 80180
    w.copiar_mensaje()
    assert QApplication.clipboard().text() == REAL
    w.copiar_checkout()
    assert QApplication.clipboard().text().endswith("/checkout/UFZPLTI2Mjc4Njk=")
    w.tabla.selectRow(1)
    assert not w.btn_checkout.isEnabled() and w.btn_reactivar.isEnabled()
    monkeypatch.setattr(pw.components, "confirmar", lambda *a: True)
    w.reactivar()
    assert llamadas[-1] == ("reactivar", (1,))
    # Sin chat de WhatsApp no se puede enviar nada al cliente.
    assert not (w.btn_enviar.isEnabled() or w.btn_pdf.isEnabled() or w.btn_factura.isEnabled())
    w.buscar("680873140", "Marc", "respondio:1")
    w._pintar([P, {**P, "id": 1, "numero": "PVO-1", "es_venta": True}])
    # Se envía el SELECCIONADO, no el último; la factura solo si es venta.
    assert w.btn_enviar.isEnabled() and w.btn_pdf.isEnabled() and not w.btn_factura.isEnabled()
    w.tabla.selectRow(1)
    assert w.btn_factura.isEnabled()
    w.enviar()
    assert llamadas[-1] == ("enviar_presupuesto", ("respondio:1", w.seleccionado(), "marc"))
    assert not w.btn_enviar.isEnabled()                    # mientras se envía
    w._enviado("ok")
    w.btn_pdf.click()
    assert llamadas[-1][0] == "enviar_pdf_presupuesto" and llamadas[-1][1][1]["id"] == 1
    w._enviado("ok")
    w.btn_factura.click()
    assert llamadas[-1][0] == "enviar_pdf_factura"
    w.close()


def test_factura_busca_la_venta_del_presupuesto_y_da_su_url(monkeypatch):
    import pytest

    vendido = {**P, "es_venta": True}
    ventas = {"data": {"ventas": [{"presupuesto_id": 999, "factura_id": 1},
                                  {"presupuesto_id": 80180, "factura_id": 77,
                                   "numero": "VO-2625045"}]}}
    monkeypatch.setattr(vp.vc, "buscar_ventas_por_pedido", lambda s, c, q: ventas)
    monkeypatch.setattr(vp.vc, "generar_pdf_factura",
                        lambda s, c, fid: {"url": f"https://s3/{fid}/VO-2625045.pdf?X-Amz=1"})
    monkeypatch.setattr(vp.vc, "extraer_url_pdf", lambda r: r["url"])
    assert vp.url_factura(None, None, vendido) == (
        "VO-2625045", "https://s3/77/VO-2625045.pdf?X-Amz=1")
    with pytest.raises(vp.PresupuestosError, match="no tiene factura"):
        vp.url_factura(None, None, P)                      # no vendido


def test_pdf_de_vo_con_salto_antes_de_la_cabecera():
    # VO pone «\n» antes de %PDF: WhatsApp lo descartaba. Misma longitud tras arreglarlo.
    malo = b"\n%PDF-1.7\n1 0 obj\nxref 40707\n%%EOF"
    bueno = vp.cabecera_al_principio(malo)
    assert bueno.startswith(b"%PDF-1.7\n") and len(bueno) == len(malo)
    assert bueno.endswith(b"1 0 obj\nxref 40707\n%%EOF")
    assert vp.cabecera_al_principio(b"%PDF-1.4\nx") == b"%PDF-1.4\nx"


def test_enviar_factura_por_url(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone

    import httpx

    from recomotor_conectors.chats import cache as ch
    from recomotor_conectors.chats import respondio as rio
    from recomotor_conectors.chats.modelo import Conversacion
    from vo_tools.chats import service
    enviados = []

    def manejar(req):
        if req.url.path.endswith("/channels"):   # ventana de 24 h abierta
            ahora = int(datetime.now(timezone.utc).timestamp())
            return httpx.Response(200, json={"items": [{"lastIncomingMessageTime": ahora}]})
        enviados.append(req)
        return httpx.Response(200, json={"contactId": 1, "messageId": 2})

    real = httpx.Client
    monkeypatch.setattr(service.httpx, "Client",
                        lambda **k: real(transport=httpx.MockTransport(manejar)))
    T = datetime(2026, 11, 7, tzinfo=timezone.utc)
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([Conversacion("respondio", "5", "Marc", fecha_ultimo=T)])
    texto = service.enviar_archivo_url("respondio:5", "https://s3/VO-1.pdf?f=1", "VO-1.pdf",
                                       cache=cache, lista=[rio.ConectorRespondio(("tok", "1"))])
    cuerpo = json.loads(enviados[0].content)
    assert enviados[0].url.path.endswith("/contact/id:5/message")
    assert cuerpo == {"message": {"type": "attachment",
                                  "attachment": {"type": "file", "url": "https://s3/VO-1.pdf?f=1"}}}
    assert "VO-1.pdf" in texto


def test_enviar_pdf_como_archivo_y_borra_el_temporal(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from recomotor_conectors.chats import cache as ch
    from recomotor_conectors.chats.modelo import SALIENTE, Capacidades, Conversacion, Mensaje
    from vo_tools.chats import service
    monkeypatch.setattr(service.drive, "disponible", lambda: True)
    T = datetime(2026, 11, 7, tzinfo=timezone.utc)
    vistos = []

    class Rio:
        clave, nombre = "respondio", "WhatsApp"
        capacidades = Capacidades(True, True, "api", adjuntos=("archivo",))

        def responder(self, cli, conv, texto, adjuntos=None):
            ruta = adjuntos[0]
            vistos.append((texto, ruta.name, ruta.read_bytes(), ruta))
            return Mensaje("local-1", SALIENTE, texto, T)

    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([Conversacion("respondio", "1", "Marc", fecha_ultimo=T,
                                             extra={"ultimo_entrante": datetime.now(timezone.utc).isoformat()})])
    aviso = vp.texto_pdf_presupuesto({"numero": "PVO-1"})
    assert aviso == "Le pasamos el PDF del presupuesto *PVO-1*."
    texto = service.enviar_pdf("respondio:1", "Presupuesto PVO-1.pdf", b"%PDF-1", aviso,
                               cache=cache, lista=[Rio()])
    assert vistos[0][:3] == (aviso, "Presupuesto PVO-1.pdf", b"%PDF-1")
    assert not vistos[0][3].exists() and "PVO-1" in texto


def test_texto_disponible_y_garantia_mecanica():
    intercooler = {"nombre": "intercooler", "tipo_garantia_id": 4, "tipo_pieza_id": 399,
                   "id_referencia_plataforma": 1}
    motor = {"nombre": "MOTOR COMPLETO", "tipo_garantia_id": 4, "tipo_pieza_id": 406,
             "id_referencia_plataforma": 2}
    assert vp.texto_disponible({"piezas": [intercooler]},
                               {"1": {"km": 144544, "tipo_pieza_id": 214}}) == (
        "Hola, tenemos disponible la pieza *intercooler*. Garantía: 2 años.")
    assert vp.texto_disponible({"piezas": [motor]}, {"2": {"km": 144544}}) == (
        "Hola, tenemos disponible la pieza *MOTOR COMPLETO*. Kilometraje: 144.544 km. "
        "Garantía: 2 años o 40.000 km.")


def test_mecanica_por_tipo_de_pieza_no_por_nombre():
    # Un «soporte motor» no es mecánico aunque el nombre lleve «motor».
    assert not vp.es_mecanica({"nombre": "soporte motor", "tipo_pieza_id": 12})
    # Caja transfer de VO y diferencial trasero de VO.
    assert vp.es_mecanica({"nombre": "x", "tipo_pieza_id": 1764})
    assert vp.es_mecanica({"nombre": "x", "tipo_pieza_id": "60"})
    # Motor eléctrico: solo tiene tipo en el ERP.
    assert vp.es_mecanica({"nombre": "motor", "tipo_pieza_id": None}, {"tipo_pieza_id": 308})
    assert vp.garantia_pieza({"tipo_pieza_id": 999}, {"tipo_pieza_id": 97}) == "2 años o 40.000 km"
    assert vp.garantia_pieza({"tipo_pieza_id": 999, "tipo_garantia_id": 3}) == "1 año"


def test_enviar_presupuesto_en_orden(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from recomotor_conectors.chats import cache as ch
    from recomotor_conectors.chats.modelo import SALIENTE, Capacidades, Conversacion, Mensaje
    from src.marketplaces.erp import client as erp
    from vo_tools.chats import service
    monkeypatch.setattr(erp, "ficha_por_id", lambda s, c, ref: {
        "imagenes": ["https://prometeo-erp.s3.amazonaws.com/prod/imgs/a.jpeg"], "km": 1000,
        "tipo_pieza_id": 214})
    monkeypatch.setattr("src.crm.vo_client.SesionVO", lambda: object())
    orden = []
    T = datetime(2026, 11, 7, tzinfo=timezone.utc)

    class Rio:
        clave, nombre = "respondio", "WhatsApp"
        capacidades = Capacidades(True, True, "api")

        def responder(self, cli, conv, texto):
            orden.append(("texto", texto[:20]))
            return Mensaje(f"local-{len(orden)}", SALIENTE, texto, T)

        def enviar_imagenes_url(self, cli, conv, urls):
            orden.append(("fotos", len(urls)))
            return len(urls)

    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([Conversacion("respondio", "1", "Marc", fecha_ultimo=T)])
    texto = service.enviar_presupuesto("respondio:1", P, "marc", cache=cache, lista=[Rio()])
    assert orden == [("texto", "Hola, tenemos dispon"), ("fotos", 1), ("texto", "El presupuesto *PVO-")]
    assert "PVO-2627869" in texto and "1 foto" in texto
