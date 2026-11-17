"""Opisto «Para preparar» → Preparado / Cancelado, sin red.

``fixtures/opisto_para_preparar.xml``: GetCommandesById real del pedido
32663424 (04/11/2026, API 3.11.2.0) con datos personales y secretos tapados.
Los cambios esperados salen de la captura mitmproxy de Opisto Connect.
"""

import copy
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import recomotor_conectors.marketplaces.opisto.client as oc
from vo_tools.lote import ESTADO_ERROR, ESTADO_NO_VERIFICADO, ESTADO_OK
from vo_tools.opisto import service as s

FIXTURE = Path(__file__).parent / "fixtures" / "opisto_para_preparar.xml"
NIL = f"{{{oc._NS_XSI}}}nil"


@pytest.fixture
def pedido():
    return ET.fromstring(FIXTURE.read_text(encoding="utf-8"))


def _expediciones(root):
    wrap = oc._hijo(oc._hijo(root, "Expeditions"), "items")
    return oc._hijo(wrap, "_items"), oc._texto(oc._hijo(wrap, "_size"))


def test_cancelado_como_la_captura(pedido):
    original = ET.tostring(pedido)
    mut = oc.mutar_commande_estado_preparacion(pedido, oc.ESTADO_CANCELADO)
    assert oc.statut_livraison(mut) == "Canceled"
    assert oc._texto(oc._hijo(mut, "FraisContreRemb")) == "17"
    assert oc._texto(oc._hijo(mut, "MailPret")) != "true"  # Cancelado no toca MailPret
    assert _expediciones(mut)[1] == "0"
    assert ET.tostring(pedido) == original  # nunca se muta el original


def test_preparado_como_la_captura(pedido):
    mut = oc.mutar_commande_estado_preparacion(pedido, oc.ESTADO_PREPARADO)
    assert oc.statut_livraison(mut) == "Prepared"
    assert oc._texto(oc._hijo(mut, "MailPret")) == "true"
    assert oc._texto(oc._hijo(mut, "FraisContreRemb")) == "17"
    items, size = _expediciones(mut)
    assert size == "1"
    assert [h.get(NIL) for h in items] == [None, "true", "true", "true"]
    assert items.get(f"{{{oc._NS_Z}}}Size") == "4" and len(list(items[0])) == 0
    assert b"Prepared" in oc.construir_peticion_alter_commande(mut)


def test_solo_desde_para_preparar(pedido):
    ya = oc.mutar_commande_estado_preparacion(pedido, oc.ESTADO_PREPARADO)
    with pytest.raises(oc.PedidoNoParaPrepararError):
        oc.mutar_commande_estado_preparacion(ya, oc.ESTADO_CANCELADO)
    with pytest.raises(ValueError):
        oc.mutar_commande_estado_preparacion(pedido, "Send")


def test_sin_frais_contre_remb_no_se_manda(pedido):
    sin = copy.deepcopy(pedido)
    for el in sin.iter():
        if oc._local(el.tag) == "FraisContreRemboursement":
            el.text = ""
    with pytest.raises(oc.AlterCommandeInseguroError):
        oc.mutar_commande_estado_preparacion(sin, oc.ESTADO_CANCELADO)


def test_email_preparado_mismos_argumentos_que_la_captura(pedido):
    d = oc.datos_email_preparado(pedido)
    # Particular, sin Titre → «Nom Prenom»; con empresa: «Titre Nom Prenom» (captura).
    assert d == {"email": "cliente@example.com", "nombre": "DUPONT JEAN",
                 "fecha": "03/11/2026", "idioma": 1}
    empresa = copy.deepcopy(pedido)
    titre = oc._hijo(oc._hijo(empresa, "Client"), "Titre")
    if titre is None:
        titre = ET.SubElement(oc._hijo(empresa, "Client"), oc._clark("Titre"))
    titre.text = "GARAGE TEST"
    d = oc.datos_email_preparado(empresa)
    assert d["nombre"] == "GARAGE TEST DUPONT JEAN"
    arg = oc._xml_argumentos_email_preparado(d["email"], d["nombre"], 32663424, d["fecha"], 1)
    # Captura real (pedido 32676889), con los valores del cliente sustituidos.
    real = (
        '<a:anyType z:Id="3" z:Type="System.String" z:Assembly="0">cliente@example.com</a:anyType>'
        '<a:anyType z:Id="4" z:Type="System.String" z:Assembly="0">GARAGE TEST DUPONT JEAN</a:anyType>'
        '<a:anyType z:Id="5" z:Type="System.Int32" z:Assembly="0">32663424</a:anyType>'
        '<a:anyType z:Id="6" z:Type="System.String" z:Assembly="0">03/11/2026</a:anyType>'
        '<a:anyType z:Id="7" z:Type="System.String" z:Assembly="0"> est maintenant prête, elle '
        'sera envoyée prochainement.\n</a:anyType>'
        '<a:anyType z:Id="8" z:Type="System.String" z:Assembly="0"/>'
        '<a:anyType z:Ref="8" i:nil="true"/><a:anyType z:Ref="8" i:nil="true"/>'
        '<a:anyType z:Id="9" z:Type="System.Boolean" z:Assembly="0">false</a:anyType>'
        '<a:anyType z:Id="10" z:Type="System.Boolean" z:Assembly="0">true</a:anyType>'
        '<a:anyType z:Ref="8" i:nil="true"/>'
        '<a:anyType z:Id="11" z:Type="System.Int32" z:Assembly="0">1</a:anyType>')
    assert arg == real


def test_email_solo_en_el_idioma_capturado(pedido):
    otro = copy.deepcopy(pedido)
    oc._hijo(oc._hijo(otro, "Client"), "LanguageId").text = "3"

    class Sesion:
        def llamar(self, *a):
            pytest.fail("no debía mandar el email")

    with pytest.raises(ValueError, match="idioma 3"):
        oc.enviar_email_preparado(Sesion(), None, otro, 1)


# --- Servicio -------------------------------------------------------------------

def _ped(id_, statut="Commande"):
    return oc.PedidoLigero(id=id_, cliente="C", num_order="", total="1", fecha="",
                           statut=statut, statut_livraison="ToPrepare")


@pytest.fixture
def opisto_falso(monkeypatch, pedido):
    m = {"escrituras": [], "final": {}, "factura": ("ok", "Subida")}
    monkeypatch.setattr(oc, "SesionOpisto", lambda: object())
    monkeypatch.setattr(s, "_casse_id", lambda sesion: 1)

    def get_commande(sesion, cli, order_id, casse):
        r = copy.deepcopy(pedido)
        if order_id in m["final"]:
            oc._hijo(r, "StatutLivraison").text = m["final"][order_id]
        return r

    monkeypatch.setattr(oc, "get_commande", get_commande)
    # API 3.12: el valor sale de GetCasseForLoggedUser (sin red en las pruebas).
    monkeypatch.setattr(oc, "get_frais_contre_remboursement", lambda sesion, cli: "17")

    def alter(sesion, cli, mut):
        m["escrituras"].append(("alter", oc.statut_livraison(mut)))
        m["final"].setdefault(int(m["actual"]), oc.statut_livraison(mut))
        return 0

    monkeypatch.setattr(oc, "alter_commande", alter)
    monkeypatch.setattr(oc, "liberar_commande_silencioso", lambda *a: None)
    monkeypatch.setattr(oc, "enviar_email_preparado",
                        lambda sesion, cli, root, oid: m["escrituras"].append(("email", oid)))

    def factura(sesion, cli, casse, pid, log=None):
        m["escrituras"].append(("factura", pid))
        return m["factura"]

    monkeypatch.setattr(s.sf, "_subir_factura_pedido", factura)

    m["reembolso"] = None   # None = va bien; si no, la excepción que lanza

    def reembolsar(sesion, cli, oid, casse, log=None):
        if m["reembolso"] is not None:
            raise m["reembolso"]
        m["escrituras"].append(("reembolso", oid))
        return {"abono": 900, "importe": 454.17, "hecho": []}

    monkeypatch.setattr(s.rb, "reembolsar_pieza_faltante", reembolsar)
    return m


def test_clasificar_para_preparar(monkeypatch):
    pedidos = [_ped("1"), _ped("2"), _ped("3", "CommandeTraitee"), _ped("4")]
    ventas = {"1": {"numero": "VO-1", "cancelada": False},
              "2": {"numero": "VO-2", "cancelada": True},
              "3": {"numero": "VO-3", "cancelada": True}}
    monkeypatch.setattr(oc, "SesionOpisto", lambda: object())
    monkeypatch.setattr(s, "_casse_id", lambda sesion: 1)
    monkeypatch.setattr(s.vc, "SesionVO", lambda: object())
    monkeypatch.setattr(oc, "listar_para_preparar", lambda *a: pedidos)
    monkeypatch.setattr(s, "_venta_vo", lambda sv, cli, pid: ventas.get(pid))
    monkeypatch.setattr(s.vc, "es_venta_cancelada", lambda v: v["cancelada"])
    monkeypatch.setattr(oc, "get_commande", lambda *a: object())
    monkeypatch.setattr(oc, "liberar_commande_silencioso", lambda *a: None)
    monkeypatch.setattr(s.rb, "importe_cobrado", lambda c: 454.17)
    r = s.clasificar_para_preparar()
    assert [c.reembolso for c in r] == [None, 454.17, 454.17, None]
    assert "reembolso 454.17 €" in r[1].aviso
    assert [(c.pedido.id, c.modo, c.venta, c.factura_pendiente) for c in r] == [
        ("1", "preparar", "VO-1", False), ("2", "cancelar", "VO-2", True),
        ("3", "cancelar", "VO-3", False), ("4", "revisar", "", False)]


def _procesar(m, clasifs):
    resultados = []
    for c in clasifs:
        m["actual"] = c.pedido.id
        resultados += s.procesar_para_preparar([c], confirmado=True)
    return resultados


def test_cancelar_sube_antes_la_factura_y_luego_reembolsa(opisto_falso):
    r = _procesar(opisto_falso, [s.ClasifParaPreparar(_ped("32663424"), "cancelar", "VO-1", True)])
    assert opisto_falso["escrituras"] == [("factura", "32663424"), ("alter", "Canceled"),
                                          ("reembolso", 32663424)]
    assert r[0].estado == ESTADO_OK and "factura subida" in r[0].detalle
    assert "reembolsados 454.17 € (abono 900)" in r[0].detalle


def test_reembolso_no_soportado_queda_cancelado_y_avisa(opisto_falso):
    opisto_falso["reembolso"] = s.rb.ReembolsoNoSoportadoError("El pedido tiene 2 piezas.")
    r = _procesar(opisto_falso, [s.ClasifParaPreparar(_ped("32663424"), "cancelar", "VO-1")])
    assert ("alter", "Canceled") in opisto_falso["escrituras"]
    assert r[0].estado == ESTADO_NO_VERIFICADO
    assert "Reembolso NO hecho" in r[0].detalle and "a mano" in r[0].detalle


def test_reembolso_a_medias_es_error_y_dice_lo_hecho(opisto_falso):
    opisto_falso["reembolso"] = s.rb.ReembolsoIncompletoError(
        "Líneas del abono: timeout", ["Abono 900 creado", "Reembolso MangoPay 454.17 €"])
    r = _procesar(opisto_falso, [s.ClasifParaPreparar(_ped("32663424"), "cancelar", "VO-1")])
    assert r[0].estado == ESTADO_ERROR
    assert "A MEDIAS" in r[0].detalle and "Reembolso MangoPay 454.17 €" in r[0].detalle
    assert "no lo repitas" in r[0].detalle


def test_si_opisto_no_confirma_el_cancelado_no_se_reembolsa(opisto_falso):
    opisto_falso["final"][32663424] = "ToPrepare"
    r = _procesar(opisto_falso, [s.ClasifParaPreparar(_ped("32663424"), "cancelar", "VO-1")])
    assert r[0].estado == ESTADO_NO_VERIFICADO
    assert not any(e[0] == "reembolso" for e in opisto_falso["escrituras"])


def test_si_falla_la_factura_no_se_cancela(opisto_falso):
    opisto_falso["factura"] = ("fallo", "Sin factura en VO.")
    r = _procesar(opisto_falso, [s.ClasifParaPreparar(_ped("32663424"), "cancelar", "VO-1", True)])
    assert opisto_falso["escrituras"] == [("factura", "32663424")]
    assert r[0].estado == ESTADO_ERROR and "No se ha cancelado" in r[0].detalle


def test_preparar_marca_y_luego_avisa_al_cliente(opisto_falso):
    r = _procesar(opisto_falso, [s.ClasifParaPreparar(_ped("32663424"), "preparar", "VO-1")])
    assert opisto_falso["escrituras"] == [("alter", "Prepared"), ("email", 32663424)]  # sin reembolso
    assert r[0].estado == ESTADO_OK and "email enviado" in r[0].detalle


def test_si_opisto_no_confirma_no_se_avisa(opisto_falso):
    opisto_falso["final"][32663424] = "ToPrepare"
    r = _procesar(opisto_falso, [s.ClasifParaPreparar(_ped("32663424"), "preparar", "VO-1")])
    assert r[0].estado == ESTADO_NO_VERIFICADO
    assert ("email", 32663424) not in opisto_falso["escrituras"]


def test_pantalla_para_preparar(qapp):
    from vo_tools.opisto.widget import OpistoPrepararWidget
    w = OpistoPrepararWidget()
    clasifs = [s.ClasifParaPreparar(_ped("1"), "preparar", "VO-1"),
               s.ClasifParaPreparar(_ped("2"), "cancelar", "VO-2", True),
               s.ClasifParaPreparar(_ped("3", "CommandeTraitee"), "cancelar", "VO-3"),
               s.ClasifParaPreparar(_ped("4"), "revisar")]
    w._al_clasificar(clasifs)
    lotes = dict(w.lotes(w.pendientes_de_procesar()))
    assert [c.pedido.id for c in lotes["PREPARADO"]] == ["1"]
    assert [c.pedido.id for c in lotes["CANCELADO"]] == ["2", "3"]
    assert [w.tabla.valor(i, 4) for i in range(4)] == ["Pendiente", "Se subirá", "Subida",
                                                        "Pendiente"]
    assert "email" in w.aviso_confirmacion("PREPARADO")
    assert "factura" in w.aviso_confirmacion("CANCELADO")
    assert "REEMBOLSA" in w.aviso_confirmacion("CANCELADO")
    c = s.ClasifParaPreparar(_ped("2"), "cancelar", "VO-2", True, 454.17)
    assert "(+ reembolso 454.17 €)" in w.linea_confirmacion(c)
