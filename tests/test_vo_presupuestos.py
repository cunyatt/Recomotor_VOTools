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
    w.close()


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
    assert vp.ultimo([{"created_at": "2026-01-01", "id": 1},
                      {"created_at": "2026-05-01", "id": 2}])["id"] == 2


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

    from src.chats import cache as ch
    from src.chats.modelo import SALIENTE, Capacidades, Conversacion, Mensaje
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
