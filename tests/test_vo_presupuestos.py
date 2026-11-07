"""Presupuestos de VO del cliente (sin red): mensaje predefinido idéntico al de VO,
garantías y la pestaña de Chats."""

from src.crm import vo_presupuestos as vp

P = {"id": 80180, "numero": "PVO-2627869", "fecha": "2026-08-14", "total": 85.2,
     "total_envio": 2, "total_iva": 105.51, "expirado": 0, "es_venta": False,
     "checkout_id": "UFZPLTI2Mjc4Njk=",
     "piezas": [{"nombre": "intercooler BMW X5 (E70)", "tipo_garantia_id": 4}]}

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
